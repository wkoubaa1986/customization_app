"""Associer un modèle de commande aux ventes en contre-remboursement Aramex."""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from customization_app.aramex_stock import TERMES_ARAMEX


def execute():
    create_custom_fields({"Payment Terms Template": [{
        "fieldname": "custom_contre_remboursement_aramex", "fieldtype": "Check",
        "label": "Vente en contre-remboursement Aramex", "insert_after": "template_name",
        "description": "Pour les commandes utilisant ce modèle, le client paie Aramex à réception. Le délai de reversement du transporteur est exclu du suivi de ponctualité du client.",
        "read_only_depends_on": "eval:doc.name=='Livraison Aramex'",
        "default": "0", "in_standard_filter": 1,
    }]})
    if frappe.db.exists("Payment Terms Template", TERMES_ARAMEX):
        frappe.db.set_value("Payment Terms Template", TERMES_ARAMEX, "custom_contre_remboursement_aramex", 1)
