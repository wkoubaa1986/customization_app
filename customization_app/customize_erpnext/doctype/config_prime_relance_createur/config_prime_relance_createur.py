"""Ligne de « Config Prime » : les grosses commandes créées par un employé sont relancées par un autre (Néjib → Salma).

Lue par customization_app.relance_responsable (règle des commandes au-dessus du seuil, sa demande du 10/12/2026)."""

from frappe.model.document import Document


class ConfigPrimeRelanceCreateur(Document):
    pass
