"""Autres retenues de la fiche de paie : un motif par LIGNE, et non plus un seul par fiche (demande de Wassim, 26/12/2026,
quelques heures après la première version). Le motif déjà saisi passe sur sa ligne ; l'ancien champ est retiré."""
import frappe

from customization_app import paie

ANCIEN = "custom_motif_retenue"


def execute():
    paie._champs()
    if frappe.db.has_column("Salary Slip", ANCIEN):
        frappe.db.sql("""UPDATE `tabSalary Detail` d JOIN `tabSalary Slip` s ON s.name = d.parent
                         SET d.custom_motif = s.custom_motif_retenue
                         WHERE d.salary_component = %s AND IFNULL(d.custom_motif, '') = '' AND IFNULL(s.custom_motif_retenue, '') != ''""",
                      paie.AUTRE_RETENUE)
    frappe.delete_doc("Custom Field", "Salary Slip-" + ANCIEN, ignore_missing=True, force=True)
