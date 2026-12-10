"""Ajouter le profil J+2 / J+7 aux choix, sans changer les accords existants."""
import frappe

from customization_app.accord_commande import CHAMP
from customization_app.patches.ensure_profils_paiement import execute as installer_profils
from customization_app.profils_paiement import PROFILS


def execute():
    installer_profils()
    nom_champ = frappe.db.get_value("Custom Field", {"dt": "Sales Order", "fieldname": CHAMP}, "name")
    if not nom_champ:
        frappe.throw("Le champ de condition de paiement des commandes doit être installé avant ce profil.")
    champ = frappe.get_doc("Custom Field", nom_champ)
    options = (champ.options or "").split("\n")
    nouveau = PROFILS["2_7"]["nom"]
    if nouveau not in options:
        comptant = PROFILS["comptant"]["nom"]
        position = options.index(comptant) + 1 if comptant in options else len(options)
        options.insert(position, nouveau)
        champ.options = "\n".join(options)
        champ.save()
    frappe.clear_cache(doctype="Sales Order")
