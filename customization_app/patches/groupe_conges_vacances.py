"""Lier les parts d'une même demande de vacances sans modifier les demandes existantes."""
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from customization_app.conges_vacances import CHAMP, DEMANDE


def execute():
    create_custom_fields({DEMANDE: [{
        "fieldname": CHAMP,
        "label": "Groupe de congés",
        "fieldtype": "Data",
        "insert_after": "leave_type",
        "hidden": 1,
        "read_only": 1,
        "no_copy": 1,
        "search_index": 1,
    }]})
