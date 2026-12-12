"""Une étiquette sur le Lead, sans créer ni modifier de groupe de clients."""
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from customization_app.etiquettes_prospect import CHAMP


def execute():
	create_custom_fields({
		"Lead": [{
			"fieldname": CHAMP,
			"fieldtype": "Data",
			"label": "Groupe du prospect",
			"insert_after": "industry",
			"module": "Customize erpnext",
			"no_copy": 1,
			"read_only": 1,
		}],
	})
