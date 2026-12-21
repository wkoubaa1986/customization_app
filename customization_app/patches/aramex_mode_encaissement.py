"""Bordereau Aramex : le client paie le livreur en espèces, par chèque ou par traite (21/12/2026).

Le choix du dialogue de création s'imprime sous « Remarks » sur l'étiquette et reste sur la commande
dans `custom_aramex_mode_encaissement`. L'ancienne case « Chèque autorisé » ne s'affiche plus : elle
suit le choix (cochée pour « Chèque ») et ses deux commandes passées reprennent le mode « Chèque ».
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

CHAMP = "custom_aramex_mode_encaissement"
ANCIENNE_CASE = "Sales Order-custom_aramex_cheque_autorise"


def execute():
    create_custom_fields(
        {
            "Sales Order": [
                {
                    "fieldname": CHAMP,
                    "fieldtype": "Select",
                    "options": "\nEspèces\nChèque\nTraite",
                    "label": "Aramex : le client paie le livreur",
                    "no_copy": 1,
                    "read_only": 1,
                    "allow_on_submit": 1,
                    "depends_on": "eval:doc.%s" % CHAMP,
                    "insert_after": "custom_etiquette_aramex",
                    "module": "Customize erpnext",
                    "description": "Choisi à la création du bordereau ; imprimé sous « Remarks » sur l'étiquette.",
                },
            ]
        },
        ignore_validate=True,
    )
    if frappe.db.exists("Custom Field", ANCIENNE_CASE):
        frappe.db.set_value("Custom Field", ANCIENNE_CASE, "hidden", 1)
    if frappe.db.has_column("Sales Order", "custom_aramex_cheque_autorise"):
        frappe.db.sql(
            f"""update `tabSales Order` set `{CHAMP}` = 'Chèque'
                where custom_aramex_cheque_autorise = 1 and ifnull(`{CHAMP}`, '') = ''"""
        )
    frappe.clear_cache(doctype="Sales Order")
