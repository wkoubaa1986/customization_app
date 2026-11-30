"""Commande d'achat : champs du bouton « Achat sans facture » (30/11/2026, `achat_sans_facture.py`).

  · « Achat sans facture » (case, en lecture seule) : posée par le bouton, visible sur la commande ;
  · les réceptions que le bouton a fermées (caché) : « Remettre à facturer » ne rouvre que celles-là.
Idempotent. Aucune commande n'est marquée par ce patch.
"""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    create_custom_fields({"Purchase Order": [
        {"fieldname": "custom_achat_sans_facture", "label": "Achat sans facture", "fieldtype": "Check",
         "insert_after": "supplier", "read_only": 1, "no_copy": 1, "allow_on_submit": 1, "in_standard_filter": 1,
         "depends_on": "eval:doc.custom_achat_sans_facture",
         "description": "Aucune facture fournisseur n’est attendue : la commande et ses réceptions ne sont plus à facturer."},
        {"fieldname": "custom_sans_facture_recus", "label": "Réceptions fermées (achat sans facture)",
         "fieldtype": "Small Text", "insert_after": "custom_achat_sans_facture", "hidden": 1, "read_only": 1,
         "no_copy": 1, "allow_on_submit": 1},
    ]}, update=True)
    frappe.clear_cache(doctype="Purchase Order")
