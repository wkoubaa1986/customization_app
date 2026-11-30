"""Accès au pilotage pour Sadok, Hedhi, Wassim et Néjib (30/11/2026).

Patch ponctuel : attribuer aussi le rôle lorsqu'il existe déjà. Les migrations
suivantes respectent les révocations manuelles. L'accès au chatbot est distinct.
"""

import frappe

from customization_app.patches.ensure_pilotage_stock_achats import ROLE


COMPTES = (
    "sadokaquaworld@gmail.com",
    "hedi.ibidhi@gmail.com",
    "koubaawassim@gmail.com",
    "aquaworld.servicing@gmail.com",
)


def execute():
    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(ignore_permissions=True)

    for user in COMPTES:
        if not frappe.db.exists("User", {"name": user, "enabled": 1, "user_type": "System User"}):
            continue
        role = {"parent": user, "parenttype": "User", "parentfield": "roles", "role": ROLE}
        if not frappe.db.exists("Has Role", role):
            # Ne pas rejouer User.save() : ses scripts de synchronisation Contact
            # ont des effets sans rapport avec cet ajout de droit (cf. attribuer_tableau_appels).
            frappe.get_doc({"doctype": "Has Role", **role}).insert(ignore_permissions=True)
        frappe.clear_cache(user=user)

    # Le hook ensure_pilotage_stock_achats pose le raccourci Stock après la
    # synchronisation des workspaces, sans réattribuer un rôle existant.
    frappe.clear_cache()
