"""Page publique /avis?c=<code> : après un entretien, le client dit s'il est content (logique : avis_entretien.py).
Sans connexion ; le code est celui du lien envoyé par SMS. « Content » mène à la fiche Google de la maison,
« Pas content » ouvre une case pour dire pourquoi et prévient les responsables."""

import frappe


def get_context(context):
    from customization_app import avis_entretien

    context.no_cache = 1
    context.code = (frappe.form_dict.get("c") or "").strip()
    context.etat = avis_entretien.etat_page(context.code)
    portail = frappe.db.get_singles_dict("Config Portail RDV") or {}
    context.tel_support = (portail.get("tel_support") or "").strip()
    return context
