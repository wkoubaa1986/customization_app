"""Badges de comportement des clients (05/12/2026, badges_client) : les champs de la fiche client, puis le premier calcul.

Quatre champs en lecture seule, écrits par les tâches de fond (jamais à la main) : « Badge Paiement » et « Badge
Entretien » (filtres de la liste des clients), leur phrase d'explication, et l'heure du dernier calcul. Le premier
calcul ne note rien au journal : 2 000 badges qui naissent d'un coup ne sont pas des changements.
"""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

MODULE = "Customize erpnext"


def execute():
	from customization_app import badges_client as BC

	create_custom_fields({"Customer": [
		{"fieldname": "custom_badge_paiement", "fieldtype": "Select", "label": "Badge Paiement",
		 "options": "\n" + "\n".join(BC.PAIEMENTS), "insert_after": "custom_sms_reveil_le", "read_only": 1, "no_copy": 1,
		 "in_standard_filter": 1, "in_list_view": 1, "module": MODULE, "translatable": 0,
		 "description": "Calculé tout seul : mauvais payeur, dette en cours, ou à surveiller. Vide = il paie bien."},
		{"fieldname": "custom_badge_paiement_detail", "fieldtype": "Small Text", "label": "Paiement : pourquoi",
		 "insert_after": "custom_badge_paiement", "read_only": 1, "no_copy": 1, "module": MODULE, "translatable": 0,
		 "depends_on": "eval:doc.custom_badge_paiement"},
		{"fieldname": "custom_badge_entretien", "fieldtype": "Select", "label": "Badge Entretien",
		 "options": "\n" + "\n".join(BC.ENTRETIENS), "insert_after": "custom_badge_paiement_detail", "read_only": 1,
		 "no_copy": 1, "in_standard_filter": 1, "in_list_view": 1, "module": MODULE, "translatable": 0,
		 "description": "Calculé chaque nuit d’après les relances, les entretiens payés et les rendez-vous annulés de 24 mois."},
		{"fieldname": "custom_badge_entretien_detail", "fieldtype": "Small Text", "label": "Entretien : pourquoi",
		 "insert_after": "custom_badge_entretien", "read_only": 1, "no_copy": 1, "module": MODULE, "translatable": 0,
		 "depends_on": "eval:doc.custom_badge_entretien"},
		{"fieldname": "custom_badges_le", "fieldtype": "Datetime", "label": "Badges calculés le",
		 "insert_after": "custom_badge_entretien_detail", "read_only": 1, "no_copy": 1, "hidden": 1, "module": MODULE},
	]}, ignore_validate=True)
	frappe.clear_cache(doctype="Customer")

	from customization_app import bons_reduction

	if not frappe.db.exists("DocType", BC.JOURNAL) or not frappe.db.exists("DocType", bons_reduction.CONFIG):
		return
	bons_reduction.poser_defauts()
	try:
		BC.recalculer_tout(journal=False)
	except Exception:
		# le premier calcul ne doit jamais bloquer un migrate : la tâche de nuit le refera
		frappe.log_error(title="Badges des clients : premier calcul en panne", message=frappe.get_traceback())
