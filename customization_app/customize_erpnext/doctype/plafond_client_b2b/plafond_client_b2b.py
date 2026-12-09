import frappe
from frappe.model.document import Document
from customization_app.plafonds_b2b import montant_decimal, PALIERS
from customization_app.clients_b2b import _guard

class PlafondClientB2B(Document):
    def validate(self):
        _guard()
        if frappe.db.get_value("Customer", self.customer, "customer_group") not in PALIERS:
            frappe.throw("Client hors des groupes B2B concernés.")
        old = self.get_doc_before_save()
        if old and old.customer != self.customer:
            frappe.throw("Le client d’un réglage existant ne peut pas changer.")
        try:
            montant_decimal(self.plafond_manuel)
        except ValueError as exc:
            frappe.throw(str(exc))
