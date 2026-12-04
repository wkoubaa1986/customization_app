"""Trois clients au tarif « Technicien » rangés en « Individuel » (04/12/2026, sa décision : « rends leur groupe comme
leur tarif ») : leur groupe passe à « Technicien ». La règle de livraison des clients pros (frais_livraison.groupe_pro)
lit le GROUPE du client. Leur liste de prix ne change pas (elle est sur la fiche client).

Seulement si le client est encore en « Individuel » (un changement fait à la main en prod n'est pas écrasé) ; une trace
sur chaque fiche.
"""
import frappe

CLIENTS = ("Cheerif Walid", "Sté CHAUF NORD INC", "Société JELLALI FRERES")
AVANT, APRES = "Individuel", "Technicien"


def execute():
	if not frappe.db.exists("Customer Group", APRES):
		return
	for nom in CLIENTS:
		if frappe.db.get_value("Customer", nom, "customer_group") != AVANT:
			continue
		frappe.db.set_value("Customer", nom, "customer_group", APRES, update_modified=False)
		frappe.get_doc({
			"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Customer", "reference_name": nom,
			"content": "Groupe « {0} » → « {1} », comme son tarif (règle de livraison des clients pros, 04/12/2026).".format(
				AVANT, APRES),
		}).insert(ignore_permissions=True)
