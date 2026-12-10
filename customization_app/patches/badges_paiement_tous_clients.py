"""Ajouter les deux états de paiement au champ existant des clients."""
import frappe

from customization_app.badges_client import DESCRIPTION_PAIEMENT, PAIEMENTS


def execute():
    nom = frappe.db.get_value("Custom Field", {"dt": "Customer", "fieldname": "custom_badge_paiement"}, "name")
    if nom:
        champ = frappe.get_doc("Custom Field", nom)
        options = "\n".join(dict.fromkeys(["", *(champ.options or "").splitlines(), *PAIEMENTS]))
        if champ.options != options or champ.description != DESCRIPTION_PAIEMENT:
            champ.options = options
            champ.description = DESCRIPTION_PAIEMENT
            champ.save()
            frappe.clear_cache(doctype="Customer")
