from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    create_custom_fields({"Sales Invoice": [{
        "fieldname": "custom_remise_retour",
        "label": "Remise de retour ou d’avoir (suivi automatique)",
        "fieldtype": "Small Text",
        "insert_after": "custom_ristourne_commandes",
        "hidden": 1,
        "read_only": 1,
        "no_copy": 1,
    }]})
