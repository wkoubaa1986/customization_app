"""Rendre le choix comptant disponible dans les accords de groupe et de client."""
from customization_app.patches.ensure_profils_paiement import execute as installer_profils


def execute():
    import frappe
    from customization_app.badges_client import PAIEMENTS
    from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
    from customization_app.profils_paiement import PROFILS
    installer_profils()
    create_custom_fields({"Sales Order": [
        {"fieldname": "custom_condition_paiement_commande", "label": "Condition particulière à cette commande",
         "fieldtype": "Select", "options": "\n" + "\n".join(p["nom"] for p in PROFILS.values()),
         "insert_after": "payment_terms_template", "no_copy": 1,
         "description": "Laisser vide pour appliquer l’accord client. Le choix du vendeur vaut pour cette commande uniquement."},
        {"fieldname": "custom_accord_paiement_valide", "label": "Accord appliqué à la validation",
         "fieldtype": "Small Text", "hidden": 1, "read_only": 1, "no_copy": 1,
         "insert_after": "custom_condition_paiement_commande"},
    ]})
    badge = frappe.db.get_value("Custom Field", {"dt": "Customer", "fieldname": "custom_badge_paiement"}, "name")
    if badge:
        doc = frappe.get_doc("Custom Field", badge)
        options = list(dict.fromkeys((doc.options or "").split("\n") + list(PAIEMENTS)))
        nouvelles = "\n".join(options)
        if nouvelles != doc.options:
            doc.options = nouvelles
            doc.save()
    frappe.clear_cache(doctype="Customer")
