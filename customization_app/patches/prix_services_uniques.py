"""Main d'œuvre et livraison : un seul prix (sa règle du 03/12/2026, voir prix_services).

- Les deux contrats de maintenance encore actifs sont désactivés (sa décision : « pas pour le moment ») ; servis en
  2025 seulement, l'historique reste.
- Chaque article de la règle prend dans toutes les listes de vente le prix de « Vente standard » (au 03/12/2026 elles
  étaient déjà toutes alignées : rien ne devrait changer).
"""
import frappe

CONTRATS = ("C-M-F-PMF-5-25", "C-M-PMF-5-25")


def execute():
	from customization_app.prix_services import aligner_tout

	for code in CONTRATS:
		if frappe.db.exists("Item", code) and not frappe.db.get_value("Item", code, "disabled"):
			frappe.db.set_value("Item", code, "disabled", 1)
	changes = aligner_tout()
	if changes:
		print("prix_services_uniques : listes réalignées", changes)
	frappe.db.commit()
