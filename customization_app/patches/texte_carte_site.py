"""Phrase sous la carte des zones du site (sa demande du 03/12/2026 : « AquaWorld est en cours de développement de
partenariat ») : posée dans « Règles de livraison » seulement si le champ est vide ; il la change ou l'efface là."""
import frappe

TEXTE = "AquaWorld développe son réseau de techniciens partenaires : de nouvelles régions arrivent bientôt."


def execute():
	frappe.reload_doc("customize_erpnext", "doctype", "regles_livraison")
	if frappe.db.sql("""select value from `tabSingles` where doctype = 'Regles Livraison'
		and field = 'texte_carte_site' and ifnull(value, '') != ''"""):
		return
	frappe.db.set_single_value("Regles Livraison", "texte_carte_site", TEXTE)
	frappe.db.commit()
