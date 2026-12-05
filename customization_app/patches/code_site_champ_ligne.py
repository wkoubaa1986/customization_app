"""Code du site sur une commande saisie ici (05/12/2026, bons_reduction._appliquer_code_site) : chaque ligne de commande
garde son prix d'avant le code, pour que le pourcentage ne soit retiré qu'une fois et que le prix revienne si le code
est enlevé du brouillon. Champ caché, jamais copié."""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
	create_custom_fields({"Sales Order Item": [
		{"fieldname": "custom_prix_avant_code", "fieldtype": "Currency", "label": "Prix avant le code du site",
		 "insert_after": "rate", "hidden": 1, "read_only": 1, "no_copy": 1, "print_hide": 1, "module": "Customize erpnext"},
	]}, ignore_validate=True)
	frappe.clear_cache(doctype="Sales Order Item")
