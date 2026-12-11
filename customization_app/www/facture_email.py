"""Page publique /facture-email?c=<code> : le client donne l'adresse e-mail où recevoir sa facture (logique :
facture_demandee.py). Sans connexion ; le code est celui du lien reçu par SMS."""

import frappe


def get_context(context):
    from customization_app import facture_demandee

    context.no_cache = 1
    context.code = (frappe.form_dict.get("c") or "").strip()
    context.etat = facture_demandee.etat_page(context.code)
    portail = frappe.db.get_singles_dict("Config Portail RDV") or {}
    context.tel_support = (portail.get("tel_support") or "").strip()
    return context
