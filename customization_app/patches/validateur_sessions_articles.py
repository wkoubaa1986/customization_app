"""La direction attribue ce rôle nominativement après migration."""
import frappe

from customization_app.sessions_articles.service import VALIDATEUR


def execute():
    if not frappe.db.exists("Role", VALIDATEUR):
        frappe.get_doc({"doctype": "Role", "role_name": VALIDATEUR, "desk_access": 0, "is_custom": 1}).insert()
