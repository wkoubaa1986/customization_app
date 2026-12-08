"""Ligne de « Config Prime » : la grille du coefficient « avis clients » des techniciens (08/12/2026).

« À partir de X % de clients contents dans le mois → coefficient Y » ; la ligne la plus haute atteinte s'applique.
Lue par customization_app.rapport_prime."""

from frappe.model.document import Document


class ConfigPrimeCoefficientAvis(Document):
    pass
