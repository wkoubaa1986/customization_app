"""Installe les deux modèles de facture sans affecter de client ni modifier de facture."""
import frappe

from customization_app.patches.ensure_profils_paiement import execute as installer_champs
from customization_app.profils_paiement import MODELES_FACTURE, PROFILS


def execute():
    installer_champs()
    for profil, nom in MODELES_FACTURE.items():
        if frappe.db.exists("Payment Terms Template", nom):
            continue
        modele = frappe.new_doc("Payment Terms Template")
        modele.template_name = nom
        modele.append("terms", dict(invoice_portion=100, due_date_based_on="Day(s) after invoice date",
                                    credit_days=PROFILS[profil]["jours_banque"], mode_of_payment="Dette non payée"))
        modele.insert(ignore_permissions=True)
