"""Résumé du soir de l'optimisation des tournées : allumé explicitement (Wassim, 12/12/2026).

Un réglage unique à case cochée par défaut se lit 0 tant que personne n'a enregistré la fiche : la valeur est posée ici.
Le résumé n'applique rien ; il s'éteint dans « Config Optimisation Tournees » > Résumé du soir.
"""
import frappe


def execute():
	frappe.reload_doc("customize_erpnext", "doctype", "config_optimisation_tournees")
	frappe.db.set_single_value("Config Optimisation Tournees", "resume_soir", 1, update_modified=False)
