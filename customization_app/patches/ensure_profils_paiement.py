"""Installer seulement les champs de profil ; ne changer aucune affectation."""
import frappe


def execute():
    for nom in ("config_prime_politique_paiement", "config_prime_accord_paiement"):
        frappe.reload_doc("customize_erpnext", "doctype", nom)
    for doctype in ("Config Prime Politique Paiement", "Config Prime Accord Paiement", "Config Prime"):
        frappe.clear_cache(doctype=doctype)
