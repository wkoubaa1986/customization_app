"""Silex en sac de 25 kg (04/12/2026, sa demande « corrige les articles mal notés, vois leur unité » ; « le sac de silex
est de 25 kg ») : Sil-Sac-25kg se vendait en « Kg » avec un facteur 1, donc « 1 Kg » sur la commande, le BL et la
facture voulait dire UN SAC. Son unité de stock et ses prix sont déjà en « Sac-25 Kg ».

- unité de vente → « Sac-25 Kg » (les commandes, devis et commandes du site partent dans la bonne unité, même prix) ;
- l'unité « Kg » de l'article → facteur 0,04 (25 kg = 1 sac) : vendre en kg reste possible et devient juste.

Les pièces déjà faites gardent leur unité et leur facteur (ils sont recopiés sur chaque ligne). Seulement si l'article
porte encore les valeurs fausses.
"""
import frappe

ARTICLE = "Sil-Sac-25kg"
UNITE = "Sac-25 Kg"


def execute():
	i = frappe.db.get_value("Item", ARTICLE, ["stock_uom", "sales_uom"], as_dict=True)
	if not i or i.stock_uom != UNITE:
		return
	if i.sales_uom in (None, "", "Kg"):
		frappe.db.set_value("Item", ARTICLE, "sales_uom", UNITE, update_modified=False)
	ligne = frappe.db.get_value("UOM Conversion Detail", {"parent": ARTICLE, "parenttype": "Item", "uom": "Kg"},
								["name", "conversion_factor"], as_dict=True)
	if ligne and abs(float(ligne.conversion_factor or 0) - 1) < 1e-9:
		frappe.db.set_value("UOM Conversion Detail", ligne.name, "conversion_factor", 0.04, update_modified=False)
	frappe.clear_document_cache("Item", ARTICLE)
