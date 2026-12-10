"""Faire évoluer les accords de livraison et conserver les conditions des ventes validées."""
import json

import frappe

from customization_app import profils_paiement as profils
from customization_app.accord_commande import CHAMP, FIGE, condition_aramex
from customization_app.aramex_stock import TERMES_ARAMEX
from customization_app.politique_paiement import regle_du_client, regles


REMPLACEMENTS = {"30_100": "15_90", "15_100": "15_90", "15_45": "15_60", "15_60": "15_60"}


def remplacement(ligne):
    ancienne = ligne.get("profil_paiement") or f"{ligne.jours_dette}_{ligne.jours_echeance}"
    nouvelle = REMPLACEMENTS.get(ancienne)
    return nouvelle if nouvelle != ligne.get("profil_paiement") else None


def migrer_affectations():
    frappe.db.sql("SELECT field FROM tabSingles WHERE doctype='Config Prime' FOR UPDATE")
    cfg = frappe.get_doc("Config Prime")
    groupes = {l.customer_group or "": l for l in cfg.get("politique_paiement") or [] if remplacement(l)}
    clients = {l.customer: l for l in cfg.get("accords_paiement") or [] if remplacement(l)}
    if not groupes and not clients:
        return
    anciennes = regles()
    commandes = frappe.db.sql(f"""
        SELECT so.name, so.customer, c.customer_group, so.transaction_date, so.payment_terms_template,
               so.custom_retour_colis, so.{CHAMP} choix
        FROM `tabSales Order` so JOIN tabCustomer c ON c.name=so.customer
        WHERE so.docstatus=1 AND COALESCE(so.{FIGE}, '')=''
          AND (%(defaut)s OR c.customer_group IN %(groupes)s OR so.customer IN %(clients)s)
        FOR UPDATE
    """, {"defaut": "" in groupes, "groupes": tuple(groupes) or ("",), "clients": tuple(clients) or ("",)}, as_dict=True)
    catalogue = {p["nom"]: k for k, p in {**profils.ANCIENS_PROFILS, **profils.PROFILS}.items()}
    for so in commandes:
        ancienne = regle_du_client(anciennes, so.customer, so.customer_group, so.transaction_date)
        if so.payment_terms_template == TERMES_ARAMEX or so.custom_retour_colis:
            ancienne = condition_aramex()
        elif so.choix and so.choix in catalogue:
            ancienne = profils.appliquer_profil(dict(ancienne or {}, profil_paiement=catalogue[so.choix], accord_commande=True))
        elif ancienne and not ancienne.get("accord"):
            ancienne = dict(ancienne, groupe_avant_grille=True)
        frappe.db.set_value("Sales Order", so.name, FIGE, json.dumps(ancienne or {}, ensure_ascii=False), update_modified=False)
    for ligne in (*groupes.values(), *clients.values()):
        nouvelle = remplacement(ligne)
        ligne.profil_paiement = nouvelle
        ligne.jours_echeance = profils.PROFILS[nouvelle]["jours_banque"]
        # La colonne jours_dette conserve la base du plafond enregistrée avant migration.
    cfg.save(ignore_permissions=True)
    frappe.clear_document_cache("Config Prime", "Config Prime")


def execute():
    from customization_app.patches.modeles_paiement_facture import execute as installer_modeles
    from customization_app.patches.accords_paiement_commande import execute as installer_conditions
    installer_modeles()
    installer_conditions()
    migrer_affectations()
    for avant, apres in REMPLACEMENTS.items():
        if avant in profils.ANCIENS_PROFILS:
            frappe.db.sql(f"UPDATE `tabSales Order` SET {CHAMP}=%s WHERE docstatus=0 AND {CHAMP}=%s",
                          (profils.PROFILS[apres]["nom"], profils.ANCIENS_PROFILS[avant]["nom"]))
