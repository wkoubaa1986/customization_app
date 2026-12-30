"""Cibler la recherche verrouillée d'une clôture sur la caisse et le jour demandés."""
import frappe


def execute():
    # Non unique, une journée peut aussi porter une ancienne clôture annulée.
    frappe.db.add_index("Cloture Caisse", ["caisse", "date_cloture"])
