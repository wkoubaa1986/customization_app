"""Le compte du MCP Articles lit et crée les formats de fiche (26/12/2026).

`Format Fiche` arrive avec aquaworld_ia ; les droits du rôle du compte sont posés à la main en production, donc un DocType
nouveau lui reste fermé : « formats_fiche » répondait PERMISSION_DENIED à la recette du DEV. Rejoué après chaque migration :
sans effet si le rôle ou le DocType manque, ou si les droits sont déjà là.
"""
import frappe

ROLE = "Medias Documents MCP"
DOCTYPE = "Format Fiche"
DROITS = ("read", "create")


def execute():
    if not frappe.db.exists("Role", ROLE) or not frappe.db.exists("DocType", DOCTYPE):
        return
    deja = frappe.db.get_value("Custom DocPerm", {"parent": DOCTYPE, "role": ROLE, "permlevel": 0, "if_owner": 0}, list(DROITS))
    if deja and all(deja):
        return
    from frappe.permissions import add_permission, update_permission_property
    if not deja:
        add_permission(DOCTYPE, ROLE, 0, ptype="read")
    for droit in DROITS:
        update_permission_property(DOCTYPE, ROLE, 0, droit, 1)
    frappe.clear_cache(doctype=DOCTYPE)
