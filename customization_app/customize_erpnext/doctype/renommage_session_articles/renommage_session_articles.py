import frappe
from frappe.model.document import Document


class RenommageSessionArticles(Document):
    def validate(self):
        if not frappe.flags.articles_session_internal:
            frappe.throw("Utiliser le parcours de sessions Articles.", frappe.PermissionError)
