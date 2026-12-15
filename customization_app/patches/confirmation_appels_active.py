"""Initialiser la case du Single avant sa première sauvegarde, sans réactiver une liste décochée."""
import frappe


def execute():
    doctype = "Config Portail RDV"
    champ = "confirmation_appels_active"
    if frappe.db.get_singles_dict(doctype).get(champ) in (None, ""):
        frappe.db.set_single_value(doctype, champ, 1, update_modified=False)
