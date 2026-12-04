"""Poids faux qui rendaient deux articles « lourds » (04/12/2026, sa demande « corrige les articles mal notés, vois leur
unité ») : le poids SEO est celui d'UNE unité de vente.

- A-C « acid citrique » : vendu par « 100 Gram » (1,7 DT les 100 g) → 0,1 kg, et non 25,1 kg (10 unités coûtaient
  175,50 DT de livraison « lourde »).
- A-L-M « Antiscallant -1L » : vendu au litre → 1,1 kg, et non 25 kg.

Seulement si l'article porte encore le poids faux (une correction faite à la main en prod n'est pas écrasée).
"""
import frappe

CORRECTIONS = {"A-C": (25.1, 0.1), "A-L-M": (25.0, 1.1)}


def execute():
	for code, (faux, juste) in CORRECTIONS.items():
		actuel = frappe.db.get_value("Item", code, "custom_seo_weight")
		if actuel is not None and abs(float(actuel) - faux) < 0.01:
			frappe.db.set_value("Item", code, "custom_seo_weight", juste, update_modified=False)
