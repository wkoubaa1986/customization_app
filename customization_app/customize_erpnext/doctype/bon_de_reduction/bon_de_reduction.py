"""Bon de réduction offert à un client (04/12/2026) : excuse pour un retard, relance d’entretien, fidélité…

Toute la logique vit dans `customization_app.bons_reduction` (création, plafonds, SMS, application sur la commande).
"""
from frappe.model.document import Document


class Bondereduction(Document):
    def before_insert(self):
        from customization_app import bons_reduction as B

        B.preparer_nouveau(self)

    def validate(self):
        from customization_app import bons_reduction as B

        B.controler(self)
