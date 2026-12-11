"""Reprendre les ventes validées avec la première grille décidée par la direction."""
import json

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from customization_app import accord_commande as AC, politique_paiement as PP
from customization_app.badge_compte_pro import _liens_factures
from customization_app.credit_facture import PAR_NOM, PROFIL_INITIAL
from customization_app.profils_paiement import ANCIENS_PROFILS, MODELES_FACTURE, PROFILS, appliquer_profil


def accord_initial(commande, config, groupe, cod):
    enregistre = json.loads(commande.get(AC.FIGE) or "{}") or {}
    if enregistre.get("aramex"):
        return enregistre
    if cod or commande.custom_retour_colis or commande.payment_terms_template == AC.TERMES_ARAMEX:
        return AC.condition_aramex()
    if enregistre.get("accord_commande"):
        return enregistre
    choix = commande.get(AC.CHAMP)
    if choix:
        noms = {p["nom"]: cle for cle, p in {**ANCIENS_PROFILS, **PROFILS}.items()}
        return appliquer_profil(dict(profil_paiement=noms[choix], accord_commande=True))
    if enregistre.get("parametrage_initial"):
        return enregistre
    regle = PP.regle_du_client(config, commande.customer, groupe, commande.transaction_date)
    if not regle:
        return enregistre
    return dict({k: regle[k] for k in AC.CHAMPS_ACCORD_VALIDE if k in regle}, parametrage_initial=True)


def profil_sur_facture(facture, commandes, accords, config, groupe):
    if facture.payment_terms_template in (*PAR_NOM, AC.TERMES_ARAMEX, "Dette sur 3 fois", "3 fois par chèques"):
        return None
    if commandes:
        # Une facture groupée doit correspondre à un seul accord, sur toutes ses lignes.
        regles = [accords[c] for c in commandes]
    else:
        regles = [PP.regle_du_client(config, facture.customer, groupe, facture.posting_date) or {}]
    profils = {None if r.get("aramex") else r.get("profil_paiement") for r in regles}
    if len(profils) == 1:
        profil = profils.pop()
        if profil in MODELES_FACTURE:
            return profil
    return None


def reprendre(config):
    groupes = dict(frappe.db.sql("SELECT name, customer_group FROM tabCustomer"))
    cod = set(frappe.get_all("Suivi Aramex", filters={"cod": [">", 0]}, pluck="commande", distinct=True))
    commandes = frappe.db.sql(f"""
        SELECT name, customer, transaction_date, payment_terms_template, custom_retour_colis, {AC.FIGE}, {AC.CHAMP}
        FROM `tabSales Order` WHERE docstatus=1 ORDER BY name FOR UPDATE
    """, as_dict=True)
    accords, modifications = {}, {}
    for commande in commandes:
        regle = accord_initial(commande, config, groupes[commande.customer], commande.name in cod)
        accords[commande.name] = regle
        if regle != (json.loads(commande.get(AC.FIGE) or "{}") or {}):
            modifications[commande.name] = {AC.FIGE: json.dumps(regle, ensure_ascii=False)}
    if modifications:
        frappe.db.bulk_update("Sales Order", modifications, update_modified=False)

    factures = frappe.db.sql(f"""
        SELECT name, customer, posting_date, payment_terms_template
        FROM `tabSales Invoice` WHERE docstatus=1 AND is_return=0 AND is_pos=0 AND is_consolidated=0
        AND is_opening!='Yes' AND COALESCE({PROFIL_INITIAL},'')='' ORDER BY name FOR UPDATE
    """, as_dict=True)
    imputations = {}
    for i in range(0, len(factures), 250):
        lot = factures[i:i + 250]
        liens, incertaines = _liens_factures(lot)
        for facture in lot:
            if facture.name in incertaines:
                continue
            profil = profil_sur_facture(facture, liens.get(facture.name), accords, config, groupes[facture.customer])
            if profil:
                imputations[facture.name] = {PROFIL_INITIAL: profil}
    if imputations:
        frappe.db.bulk_update("Sales Invoice", imputations, update_modified=False)
    return len(modifications), len(imputations)


def execute():
    from customization_app.patches import profils_clients_20261211

    create_custom_fields({"Sales Invoice": [dict(fieldname=PROFIL_INITIAL, fieldtype="Data", read_only=1,
        no_copy=1, hidden=1, insert_after="payment_terms_template", label="Profil initial de suivi sur facture")]})
    profils_clients_20261211.execute()
    cfg = frappe.get_doc("Config Prime", "Config Prime", for_update=True)
    commandes, factures = reprendre(PP.regles(cfg))
    if commandes or factures:
        frappe.enqueue("customization_app.badges_client.recalculer_paiement", queue="long", timeout=3600,
                       enqueue_after_commit=True, job_id="badges-premier-parametrage", deduplicate=True)
    print(f"Premier paramétrage appliqué à {commandes} commandes et {factures} factures.")
