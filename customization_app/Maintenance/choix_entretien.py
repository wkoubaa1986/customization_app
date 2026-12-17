"""Choix du bureau pour une main-d’œuvre livrée dont l’appareil reste à confirmer."""
import json

import frappe
from frappe.utils import escape_html

from customization_app import relances_config as RC
from customization_app.Maintenance import appareils as AP, update_schedule as U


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
    quantites, _ = U.services_a_suivre(quantites, machines, so.delivery_date, U._client(so.customer), cfg, fams)
    parc = AP.parc(so.customer, so.delivery_date, fams, so.name, machines)
    offres = AP.options(parc, fams)
    try:
        choix = json.loads(so.custom_appareils_entretien or "{}")
    except (ValueError, TypeError):
        choix = None
    if not isinstance(choix, dict):
        frappe.throw("Les appareils enregistrés sur cette commande sont illisibles.")
    retenus, controles = AP.repartir(quantites, choix, parc, fams)
    lignes = []
    for service in sorted(controles):
        n = quantites[service]
        options = offres.get(service)
        if not options or n <= 0 or int(n) != n:
            frappe.throw("Vérifiez les quantités livrées et les échéanciers actifs de la commande.")
        lignes.append(dict(service=service, quantite=int(n), options=options))
    if not lignes:
        frappe.throw("Aucun appareil à choisir. Vérifiez le résultat du passage de nuit.")
    return frappe._dict(so=so, vente=vente, cfg=cfg, fams=fams, lignes=lignes, retenus=retenus)


@frappe.whitelist()
def proposer(commande):
    return _preparer(commande).lignes


def _verifier_visites(commande, affectations, fams):
    """Une visite commune répète la commande de l’osmoseur sur son accessoire."""
    prevues = {tuple(p) for paires in affectations.values() for p in paires}
    deja = frappe.db.sql("""
        select parent, item_code from `tabMaintenance Schedule Detail`
        where custom_sales_order=%s and actual_date is not null""", (commande,))
    for ms, code in set(deja) - prevues:
        if any(nom == ms for nom, _ in prevues):
            fiche = frappe.get_doc("Maintenance Schedule", ms)
            machine, lies = AP.ACC.liaison(fiche, fams)
            if code in lies and (ms, machine) in prevues:
                continue
            machine, filtres = U.porte_filtres_de_l_osmoseur(fiche, fams)
            if code in filtres and (ms, machine) in prevues:
                continue
        frappe.throw("Une visite est déjà enregistrée sur un autre appareil. Vérifiez les échéanciers.")


@frappe.whitelist(methods=["POST"])
def enregistrer(commande, choix):
    """Relire sous verrou. Le navigateur ne fournit ni client, ni quantité, ni date de visite."""
    dossier = _preparer(commande, ecrire=True)
    choix = frappe.parse_json(choix)
    if not isinstance(choix, dict) or set(choix) != {l["service"] for l in dossier.lignes}:
        frappe.throw("La commande a changé. Rechargez les appareils à choisir.")
    trace = []
    for ligne in dossier.lignes:
        service = ligne["service"]
        paires = choix[service]
        offres = [[o["ms"], o["code"]] for o in ligne["options"]]
        if (not isinstance(paires, list) or len(paires) != min(ligne["quantite"], len(offres))
                or any(p not in offres for p in paires) or len(set(map(tuple, paires))) != len(paires)):
            frappe.throw("Choisissez un appareil compatible et distinct par unité de main-d’œuvre.")
        trace.extend(f"{service} · {code} · {ms}" for ms, code in paires)
    # Une visite déjà soldée sur une commande mixte ne peut être réaffectée.
    affectations = {**dossier.retenus, **choix}
    _verifier_visites(dossier.so.name, affectations, dossier.fams)
    dossier.vente["custom_appareils_entretien"] = json.dumps(affectations)
    U.update_maintenance_schedule(dossier.vente, dossier.cfg, dossier.fams, creer=False)
    etat = dossier.vente.get("custom_suivi_entretien")
    if etat not in (AP.SOLDE, AP.QUANTITE):
        frappe.throw("Impossible de solder la visite. Vérifiez les livraisons et les visites ouvertes.")
    # Le commentaire Frappe conserve le compte connecté et l’heure de création.
    dossier.so.add_comment("Info", "🔧 Appareils choisis au bureau<br>" + "<br>".join(map(escape_html, trace)))
    return etat
