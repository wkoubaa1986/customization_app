"""Mémoriser la dernière nuit avant le changement de règles, même après purge des journaux."""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from customization_app.Maintenance import appareils as AP, update_schedule as U
from customization_app.patches.relances_entretien import champ


def execute():
    if not frappe.db.get_default(U.CLE_ACTIVATION):
        frappe.db.set_default(U.CLE_ACTIVATION, str(U.derniere_nuit_avant_migration()))
    create_custom_fields({"Sales Order": [
        champ("custom_suivi_entretien", "Suivi entretien", "Select", "custom_appareils_entretien",
              options="\n".join(("", AP.CONTROLE, AP.QUANTITE, AP.SOLDE, AP.PIECES)),
              depends_on="eval:doc.custom_suivi_entretien", in_standard_filter=1),
    ]})
