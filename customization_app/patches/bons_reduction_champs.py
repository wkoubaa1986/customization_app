"""Bons de réduction (04/12/2026, bons_reduction) : champs de la commande et premières personnes autorisées.

- Commande client : « Bon de réduction » (le bon posé sur la commande) et « Réduction du bon » (ce qu'il a retiré de la
  main d’œuvre d’entretien). Ni l'un ni l'autre ne passe à une copie de la commande.
- Réglage « Config Bons Reduction » : Wassim, Jamel et Salma peuvent offrir un bon (décision du 04/12/2026). La liste
  n'est posée que si elle est vide : un réglage déjà fait n'est jamais écrasé.
"""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

MODULE = "Customize erpnext"
PREMIERS = ("Wassim Koubaa", "Jamel Aloui", "Salma Ben Saïd")


def execute():
	create_custom_fields({"Sales Order": [
		{"fieldname": "custom_bon_de_reduction", "fieldtype": "Link", "options": "Bon de reduction",
		 "label": "Bon de réduction", "insert_after": "custom_calculatrice_services", "no_copy": 1, "module": MODULE,
		 "description": "Bon du client : retiré de la main d’œuvre d’entretien. Posé tout seul sur une nouvelle commande."},
		{"fieldname": "custom_bon_montant", "fieldtype": "Currency", "label": "Réduction du bon",
		 "insert_after": "custom_bon_de_reduction", "read_only": 1, "no_copy": 1, "module": MODULE,
		 "depends_on": "eval:doc.custom_bon_de_reduction"},
	]}, ignore_validate=True)
	frappe.clear_cache(doctype="Sales Order")

	if frappe.db.count("Config Bons Reduction Utilisateur", {"parent": "Config Bons Reduction"}):
		return
	utilisateurs = frappe.get_all("User", filters={"enabled": 1, "full_name": ["in", PREMIERS]}, pluck="name")
	if not utilisateurs:
		return
	cfg = frappe.get_single("Config Bons Reduction")
	for u in utilisateurs:
		cfg.append("utilisateurs", {"utilisateur": u})
	cfg.flags.ignore_permissions = True
	cfg.save()
