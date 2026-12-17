"""Regroupement manuel, hors patches.txt. execute() simule. Après relecture seulement,
execute(simuler=0) recalcule et applique dans la transaction de l’appelant.
"""
from __future__ import annotations

import frappe
from frappe.utils import add_days, getdate, nowdate

from customization_app import relances_config as RC
from customization_app.liste_appels import visite_couverte
from customization_app.Maintenance import accessoires as ACC
from customization_app.Maintenance import update_schedule as U
from customization_app.Maintenance.relance_maintenance_sms import choisir_relances
from customization_app.patches.echeanciers_sel_porte_membrane import ligne_vivante


def _visites(ms, code):
    return [r for r in ms.schedules if r.item_code == code]


def _etat(ms, code, jour, cfg):
    """Relances de ce calendrier, avant filtres client, jours ouvrés et plafonds."""
    visites = _visites(ms, code)
    sms1, sms2 = choisir_relances(visites, jour, cfg["delai_sms2_jours"], cfg["jours_entre_deux_appels"])
    ouvertes = ACC.ouvertes(ms, code)
    demandes = [f"SMS {n} du {d}" for n, choix in enumerate((sms1, sms2), 1) for d in choix.values()]
    derniere = max((getdate(r.actual_date) for r in visites if r.actual_date), default=None)
    if not derniere or derniere < add_days(jour, -cfg["jours_apres_intervention"]):
        appels = [r for r in ouvertes if getdate(r.scheduled_date) < jour and r.custom_sms_1 and r.custom_sms_2
                  and getdate(r.custom_sms_2) <= add_days(jour, -cfg["delai_apres_sms2_jours"])
                  and not r.custom_appelle and not visite_couverte(r, visites)]
        if appels:
            demandes.append(f"appel du {appels[0].scheduled_date}")
    prochain = "aucune visite ouverte"
    if ouvertes:
        echues = [r for r in ouvertes if getdate(r.scheduled_date) < jour]
        if not echues:
            prochain = "à venir"
        elif sms1 or sms2:
            prochain = "SMS 1" if sms1 else "SMS 2"
        elif echues[-1].custom_appelle:
            prochain = "déjà appelé"
        elif echues[-1].custom_sms_2:
            prochain = "appel après SMS 2"
        elif echues[-1].custom_sms_1:
            prochain = "attente SMS 2"
        else:
            prochain = "délai entre contacts"
    return {"fiche": ms.name, "article": code, "etape": prochain, "candidats": demandes,
            "faites": sorted(str(r.actual_date or "sans date") for r in visites
                             if r.actual_date or r.completion_status == "Fully Completed"),
            "ouvertes": [str(r.scheduled_date) for r in ouvertes],
            "marques": [{k: str(r.get(k)) for k in ("scheduled_date", *U.CHAMPS_RELANCE, "custom_sms_3") if r.get(k)}
                        for r in visites if any(r.get(k) for k in (*U.CHAMPS_RELANCE, "custom_sms_3"))]}


def _en_cours(client):
    lignes = frappe.db.sql("""
        select a.échéancier_dentretien as ech, a.detail_articles, a.resume_appel, a.a_été_appelé as appele,
               l.docstatus, l.type_liste, l.liste_2iéme_relance as r2
        from `tabAppelle Client` a join `tabListe Appelle Entretien` l on l.name=a.parent
        where a.client=%s and l.docstatus<2 and a.parenttype='Liste Appelle Entretien'""", (client,), as_dict=True)
    return [r for r in lignes if ligne_vivante(r)]


def _doute(source, cible, code, principal, parc, appels):
    if len(source.items) != 1 or any(r.item_code != code for r in source.schedules):
        return "fiche mixte"
    if sum(i["item_code"] == code for i in parc) > 1:
        return "article présent plusieurs fois"
    if any(r.ech == source.name or code in (r.detail_articles or "") for r in appels):
        return "liste d’appels encore en cours"
    item = source.items[0]
    if not item.start_date or item.serial_no or item.serial_and_batch_bundle:
        return "date absente ou numéro de série à contrôler"
    if not ACC.ouvertes(cible, principal):
        return "aucune visite ouverte sur l’osmoseur"
    if code == ACC.UV and item.sales_order:
        # La machine type de la famille UV est le 6 W même pour un achat de lampe 55 W.
        articles = frappe.db.sql_list("select item_code from `tabSales Order Item` where parent=%s", (item.sales_order,))
        if code not in articles and not ACC.PIECES_UV.intersection(articles):
            return "commande sans preuve de 6 W"
    return ""


def _aligner(ms, code, machine, simulation, bilan, jour, cfg):
    """Ancienne vente commune : seulement les projections intactes issues de la même installation."""
    info = {"fiche": ms.name, "article": code}
    origine = _visites(ms, machine)
    filles = _visites(ms, code)
    if [v.scheduled_date for v in ACC.ouvertes(ms, code)] == [v.scheduled_date for v in ACC.ouvertes(ms, machine)]:
        bilan["deja_ensemble"].append(info)
        return
    items = [i for i in ms.items if i.item_code in (code, machine)]
    if (len(items) != 2 or not items[0].sales_order or items[0].sales_order != items[1].sales_order
            or items[0].start_date != items[1].start_date or len(origine) != len(filles) or not filles
            or any(v.actual_date or v.completion_status != "Pending" or v.custom_sales_order
                   or any(v.get(k) for k in (*U.CHAMPS_RELANCE, "custom_sms_3")) for v in filles)):
        bilan["a_controler"].append(dict(info, raison="calendriers distincts sur la même fiche"))
        return
    bilan["alignements"].append({"avant": _etat(ms, code, jour, cfg), "apres": _etat(ms, machine, jour, cfg)})
    if simulation:
        return
    for parent, fille in zip(origine, filles):
        for champ in ("scheduled_date", "actual_date", "completion_status", "custom_sales_order"):
            setattr(fille, champ, parent.get(champ))
    ms.flags.sans_recalage = True
    ms.save(ignore_permissions=True)
    U._commenter("Maintenance Schedule", ms.name, f"🗄️ Visites de {code} alignées sur {machine} le {U._jj(jour)}. "
                 "Une visite commune ne vaut pas remplacement de la lampe.")


def _regrouper(source, cible, machine, jour):
    item = source.items[0]
    code = item.item_code
    commande = item.sales_order
    source.flags.ignore_permissions = source.flags.ignore_links = True
    source.cancel()
    if commande and U._commande_deja_portee(commande):
        commande = None
    if not ACC.rattacher(cible, machine, item, item.start_date, commande):
        raise ValueError(f"{code} déjà sur {cible.name}")
    texte = (f"🗄️ Échéancier {source.name} annulé le {U._jj(jour)}. {code} suit désormais les visites "
             f"de {machine} sur {cible.name}. Les visites et relances passées restent consultables sur {source.name}.")
    for doc in (source, cible):
        U._commenter("Maintenance Schedule", doc.name, texte)
    U._commenter("Customer", source.customer, texte)


def execute(simuler=1, jour=None):
    """Sans écriture par défaut, sans envoi et sans validation de transaction interne."""
    simulation = str(simuler).strip() != "0"
    jour = getdate(jour or nowdate())
    cfg = RC.config()
    bilan = {"simulation": simulation, "jour": str(jour), "regroupements": [], "alignements": [],
             "a_controler": [], "deja_ensemble": []}
    clients = frappe.db.sql_list("""
        select distinct m.customer from `tabMaintenance Schedule` m
        join `tabMaintenance Schedule Item` i on i.parent=m.name
        where m.docstatus=1 and i.item_code in %s order by m.customer""", (tuple(ACC.ACCESSOIRES),))
    for client in clients:
        parc = ACC.parc(client, cfg["familles"])
        machine, motif = ACC.cible(parc)
        appels = _en_cours(client) if machine else []
        for i in parc:
            code, nom = i["item_code"], i["parent"]
            if code not in ACC.ACCESSOIRES:
                continue
            info = {"fiche": nom, "article": code}
            if motif:
                bilan["a_controler"].append(dict(info, raison=motif))
                continue
            destination, principal = machine["parent"], machine["item_code"]
            if nom == destination:
                _aligner(frappe.get_doc("Maintenance Schedule", nom), code, principal, simulation, bilan, jour, cfg)
                continue
            source = frappe.get_doc("Maintenance Schedule", nom)
            cible = frappe.get_doc("Maintenance Schedule", destination)
            doute = _doute(source, cible, code, principal, parc, appels)
            if doute:
                bilan["a_controler"].append(dict(info, raison=doute))
                continue
            avant = _etat(source, code, jour, cfg)
            osmo = _etat(cible, principal, jour, cfg)
            # La seule demande conservée vient de l’osmoseur. L’accessoire ne reçoit
            # aucune marque et ne participe plus au choix du SMS.
            avant_contacts = set(avant["candidats"]) | set(osmo["candidats"])
            apres_contacts = set(osmo["candidats"])
            bilan["regroupements"].append({
                "annulation": avant, "osmoseur_inchange": osmo, "pose": str(i["start_date"]),
                "visites_communes": osmo["ouvertes"], "relance_retiree": avant["etape"],
                "relances_redemarrees": sorted(apres_contacts - avant_contacts), "relance_conservee": osmo["etape"]})
            if not simulation:
                frappe.db.savepoint("regrouper_accessoire")
                try:
                    _regrouper(source, cible, principal, jour)
                except Exception:
                    frappe.db.rollback(save_point="regrouper_accessoire")
                    raise
    return bilan
