"""Installe l’accès et le raccourci Stock, sans modifier les données d’approvisionnement."""

import json

import frappe


ROLE = "Pilotage stock achats"
PAGE = "pilotage-stock-achats"
LABEL = "Pilotage stock & achats"
USERS = ("koubaawassim@gmail.com", "hedi.ibidhi@gmail.com", "aquaworld.servicing@gmail.com")


def execute():
    new_role = not frappe.db.exists("Role", ROLE)
    if new_role:
        frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(ignore_permissions=True)
        # Attribution initiale seulement : une révocation manuelle ultérieure reste respectée.
        for user in USERS:
            if frappe.db.exists("User", {"name": user, "enabled": 1}):
                frappe.get_doc("User", user).add_roles(ROLE)
    if not frappe.db.exists("Page", PAGE) or not frappe.db.exists("Workspace", "Stock"):
        return
    workspace = frappe.get_doc("Workspace", "Stock")
    changed = False
    if not any(s.link_to == PAGE and s.type == "Page" for s in workspace.shortcuts or []):
        workspace.append("shortcuts", {"type": "Page", "label": LABEL, "link_to": PAGE, "color": "Blue"})
        changed = True
    blocks = json.loads(workspace.content or "[]")
    if not any(b.get("type") == "shortcut" and (b.get("data") or {}).get("shortcut_name") == LABEL for b in blocks):
        after = next((i for i, b in enumerate(blocks) if b.get("type") == "shortcut"
                      and (b.get("data") or {}).get("shortcut_name") == "Stock par entrepôt"), None)
        if after is None:
            indexes = [i for i, b in enumerate(blocks) if b.get("type") == "shortcut"]
            after = indexes[-1] if indexes else len(blocks) - 1
        blocks.insert(after + 1, {"id": "pilotageStockAchats", "type": "shortcut", "data": {"shortcut_name": LABEL, "col": 3}})
        workspace.content = json.dumps(blocks, ensure_ascii=False)
        changed = True
    if changed:
        # Le workspace appartient à ERPNext. Le patch conserve ses personnalisations en
        # base sans réexporter le fichier de l’application standard en mode développeur.
        developer_mode = frappe.conf.developer_mode
        try:
            frappe.conf.developer_mode = 0
            workspace.save(ignore_permissions=True)
        finally:
            frappe.conf.developer_mode = developer_mode
    frappe.clear_cache()
