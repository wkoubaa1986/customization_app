"""Ligne de « Config Prime » : une intervention suivie d'une réparation chez le même client, que la direction fait
compter QUAND MÊME dans la prime du technicien (la réparation portait sur autre chose, par exemple).

Lue par customization_app.rapport_prime (règle du retour, 08/12/2026)."""

from frappe.model.document import Document


class ConfigPrimeRetourCompte(Document):
    pass
