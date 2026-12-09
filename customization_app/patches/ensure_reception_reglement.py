"""Installer la traçabilité future des chèques/traites, sans reprise de données."""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    create_custom_fields(
        {
            "Payment Entry": [
                {
                    "fieldname": "custom_reception_reglement_le",
                    "fieldtype": "Date",
                    "label": "Réception du règlement le",
                    "insert_after": "reference_date",
                    "module": "Customize erpnext",
                    "read_only": 1,
                    "allow_on_submit": 0,
                    "no_copy": 0,
                    "description": "Date de création initiale du chèque ou de la traite reçue, "
                    "conservée lors de son encaissement. Vide si l'origine reste à vérifier.",
                },
                {
                    "fieldname": "custom_reception_reglement_origine",
                    "fieldtype": "Data",
                    "label": "Pièce d'origine de la réception",
                    "insert_after": "custom_reception_reglement_le",
                    "module": "Customize erpnext",
                    "read_only": 1,
                    "allow_on_submit": 0,
                    "no_copy": 0,
                    "description": "Nom de la pièce ayant transmis la date de réception ; "
                    "conservé même si cette pièce est supprimée par le cycle bancaire.",
                },
            ]
        },
        ignore_validate=True,
        update=True,
    )
    frappe.clear_cache(doctype="Payment Entry")
