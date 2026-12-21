"""« Relances faites par » ne doit cacher aucun client (21/12/2026).

Le champ est un lien vers Employé. Frappe applique alors les User Permission sur Employé à la fiche
client : un client affecté à Nejib disparaissait (liste, recherche, choix dans une commande) pour tous
ceux dont les permissions ne citent pas Nejib. Vu par Jamel sur « aqua service ». Le champ ne sert
qu’à dire qui relance : il ignore désormais ces permissions, comme « Partenaire ».
"""

import frappe

CHAMP = "Customer-custom_relance_par"


def execute():
    if not frappe.db.exists("Custom Field", CHAMP):
        return
    frappe.db.set_value("Custom Field", CHAMP, "ignore_user_permissions", 1)
    frappe.clear_cache(doctype="Customer")
