"""Choix du bureau pour une main-d’œuvre livrée dont l’appareil reste à confirmer."""
import json

import frappe
from frappe.utils import escape_html, getdate

from customization_app import relances_config as RC
from customization_app.Maintenance import appareils as AP, update_schedule as U


def _type_non_suivi(service, so, client, cfg, fams):
    """Le bureau ne peut pas contourner les refus ou annulations qui interdisent une création de nuit."""
    famille = AP.services(fams)[service]
    article = (RC.famille(famille, fams) or {}).get("article_type")
    if not article or U.famille_machine_vendue(U._item(article), fams) != famille:
        return None
    if not U.is_customer_interested(client) and not U.devinette_pour_un_non([{"item_code": service}], cfg, fams):
        return None
    jour = so.delivery_date
    if (U.creation_permise(jour, U.clients_pas_de_systeme(jour).get(so.customer))
            and U.devinette_permise(jour, U.clients_echeancier_annule(jour).get(so.customer))):
        return article


def _preparer(commande, ecrire=False):
    if not frappe.has_permission("Liste Appelle Entretien", "submit", ignore_share_permissions=True):
        frappe.throw("La validation des listes d’appels est requise.", frappe.PermissionError)
    if not isinstance(commande, str) or not commande:
        frappe.throw("Commande manquante.")
    so = frappe.get_doc("Sales Order", commande, for_update=ecrire)
    so.check_permission("read")
    if so.docstatus != 1 or so.custom_suivi_entretien != AP.CONTROLE:
        frappe.throw("Cette commande n’est plus à contrôler. Rechargez-la.")

    cfg, fams, borne = RC.config(), RC.familles(), U.debut_suivi()
    ventes = U.commandes_a_traiter(cfg, so.delivery_date, so.delivery_date, commande=so.name, activation=borne)
    if not ventes or ventes[0]["livraison_creee_le"] < borne:
        frappe.throw("Seules les nouvelles commandes livrées sont concernées.")
    vente = ventes[0]
    codes = {i.item_code for i in so.items if U.est_main_oeuvre_entretien(i.item_code, fams)}
    livrees = AP.livrees(so.name, codes) if codes else {}
    quantites = {code: livrees.get(code, 0) for code in codes}
    machines = AP.ACC.parc(so.customer, fams)
    parc = AP.parc(so.customer, so.delivery_date, fams, so.name, machines)
    offres = AP.options(parc, fams)
    try:
        choix = json.loads(so.custom_appareils_entretien or "{}")
    except (ValueError, TypeError):
        choix = None
    if not isinstance(choix, dict):
        frappe.throw("Les appareils enregistrés sur cette commande sont illisibles.")
    client = U._client(so.customer)
    quantites, _ = U.services_a_suivre(quantites, machines, so.delivery_date, client, cfg, fams, parc=parc, choix=choix)
    retenus, _ = AP.repartir(quantites, choix, parc, fams)
    pris = {paire for paires in retenus.values() for paire in paires}
    familles = AP.services(fams)
    existantes = {i["famille"] for i in machines}
    lignes = []
    for service in sorted(quantites.keys() - retenus.keys()):
        n = quantites[service]
        options = [o for o in offres.get(service, ()) if (o["ms"], o["code"]) not in pris]
        famille = familles.get(service)
        if n == 1 and famille and famille not in existantes and AP.deja_equipe(machines, so.delivery_date):
            article = _type_non_suivi(service, so, client, cfg, fams)
            if article:
                options.append(dict(ms=None, code=article))
        if not options or n <= 0 or int(n) != n:
            frappe.throw("Vérifiez les quantités livrées et les échéanciers actifs de la commande.")
        minimum = min(int(n), len(options), len(parc.get(famille, ())) or int(n))
        lignes.append(dict(service=service, quantite=int(n), minimum=minimum, options=options))
    if not lignes:
        frappe.throw("Aucun appareil à choisir. Vérifiez le résultat du passage de nuit.")
    return frappe._dict(so=so, vente=vente, cfg=cfg, fams=fams, lignes=lignes, retenus=retenus)


@frappe.whitelist()
def proposer(commande):
    return _preparer(commande).lignes


def _verifier_visites(vente, affectations, fams):
    """Une visite commune répète la commande de l’osmoseur sur son accessoire."""
    prevues = {tuple(p) for paires in affectations.values() for p in paires}
    deja = frappe.db.sql("""
        select parent, item_code, actual_date from `tabMaintenance Schedule Detail`
        where custom_sales_order=%s and actual_date is not null""", (vente["sales_order"],))
    jour = getdate(vente["delivery_date"])
    soldees = {(ms, code) for ms, code, date in deja if getdate(date) == jour} & prevues
    for ms, code, date in deja:
        if (ms, code) in prevues:
            continue
        if any(nom == ms for nom, _ in prevues):
            fiche = frappe.get_doc("Maintenance Schedule", ms)
            machine, lies = AP.ACC.liaison(fiche, fams)
            if code in lies and (ms, machine) in prevues:
                continue
            machine, filtres = U.porte_filtres_de_l_osmoseur(fiche, fams)
            if code in filtres and (ms, machine) in prevues:
                continue
        # Sur une commande partiellement traitée, la machine doit déjà avoir été
        # soldée le même jour. Un nouveau choix ne justifie pas une visite antérieure.
        elif getdate(date) == jour and any(U.pf_protege(U.famille_machine(U._item(c), fams), fams) for _, c in soldees):
            fiche = frappe.get_doc("Maintenance Schedule", ms)
            if (fiche.customer == vente["customer"] and fiche.docstatus == 1
                    and any(i.item_code == code and AP.installe(i, jour) for i in fiche.items)
                    and U.fiche_porte_filtres_seuls(fiche, fams)):
                continue
        frappe.throw("Une visite est déjà enregistrée sur un autre appareil. Vérifiez les échéanciers.")


@frappe.whitelist(methods=["POST"])
def enregistrer(commande, choix):
    """Relire sous verrou. Le navigateur ne fournit ni client, ni quantité, ni date de visite."""
    dossier = _preparer(commande, ecrire=True)
    choix = frappe.parse_json(choix)
    if not isinstance(choix, dict) or set(choix) != {l["service"] for l in dossier.lignes}:
        frappe.throw("La commande a changé. Rechargez les appareils à choisir.")
    trace, creations = [], {}
    vus = {paire for paires in dossier.retenus.values() for paire in paires}
    for ligne in dossier.lignes:
        service = ligne["service"]
        paires = choix[service]
        offres = [[o["ms"], o["code"]] for o in ligne["options"]]
        if (not isinstance(paires, list) or not ligne["minimum"] <= len(paires) <= min(ligne["quantite"], len(offres))
                or any(p not in offres for p in paires)):
            frappe.throw("Choisissez un appareil compatible et distinct par unité de main-d’œuvre.")
        for ms, code in paires:
            if (ms, code) in vus:
                frappe.throw("Choisissez un appareil différent par unité.")
            vus.add((ms, code))
            if ms is None:
                creations[service] = code
            else:
                trace.append(f"{service} · {code} · {ms}")
    # Une visite déjà soldée sur une commande mixte ne peut être réaffectée.
    affectations = {**dossier.retenus, **{s: p for s, p in choix.items() if s not in creations}}
    _verifier_visites(dossier.vente, affectations, dossier.fams)
    # Seul ce POST sous verrou autorise une fiche type en présence d’autres appareils.
    # Le marqueur du navigateur n’est jamais écrit sur la commande.
    for service, code in creations.items():
        famille = AP.services(dossier.fams)[service]
        ms = U.create_maintenance_from_consumable_guess(dossier.so.customer, famille, dossier.so.delivery_date,
                                                        dossier.so.name, dossier.cfg, dossier.fams)
        if not ms or ms.items[0].item_code != code:
            frappe.throw("Impossible de créer la machine type. Vérifiez le réglage de la famille.")
        affectations[service] = [(ms.name, code)]
        trace.append(f"{service} · appareil non suivi, création de {code} · {ms.name}")
    dossier.vente["custom_appareils_entretien"] = json.dumps(affectations)
    U.update_maintenance_schedule(dossier.vente, dossier.cfg, dossier.fams, creer=False)
    etat = dossier.vente.get("custom_suivi_entretien")
    if etat not in (AP.SOLDE, AP.QUANTITE):
        frappe.throw("Impossible de solder la visite. Vérifiez les livraisons et les visites ouvertes.")
    # Le commentaire Frappe conserve le compte connecté et l’heure de création.
    dossier.so.add_comment("Info", "🔧 Appareils choisis au bureau<br>" + "<br>".join(map(escape_html, trace)))
    return etat
