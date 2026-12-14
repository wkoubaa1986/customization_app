import frappe
from frappe.model.document import Document


class GarantieProduit(Document):
    def validate(self):
        if bool(self.article) == bool(self.groupe):
            frappe.throw("Choisissez une seule cible de garantie, article ou groupe d’articles.")
