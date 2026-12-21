"""Champ « Relances faites par » sur la fiche client (sa demande du 07/12/2026).

Affecter un client à une personne pour ses relances de dette et de retenue à la source, depuis les
pages « Relance paiements » et « Retenue à la source ». Vide = la règle de « Config Prime », onglet
« Suivi des paiements » (le vendeur du client, sinon la personne réglée).
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    create_custom_fields(
        {
            "Customer": [
                {
                    "fieldname": "custom_relance_par",
                    "fieldtype": "Link",
                    "options": "Employee",
                    "label": "Relances faites par",
                    "insert_after": "sales_team",
                    "module": "Customize erpnext",
                    "no_copy": 1,
                    # Sans cela, un client affecté devient invisible pour quiconque a des User Permission
                    # sur Employé sans cette personne (Jamel et « aqua service », 21/12/2026).
                    "ignore_user_permissions": 1,
                    "description": "Dette et retenue à la source de ce client : la personne qui le relance. "
                    "Vide = la règle de « Config Prime » (son vendeur, sinon la personne réglée).",
                }
            ]
        },
        ignore_validate=True,
    )
    frappe.db.commit()
