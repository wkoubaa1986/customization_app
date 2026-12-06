"""SMS d'avis après un entretien (06/12/2026) : une ligne par SMS envoyé — le client, son entretien, le technicien, sa
réponse (« Content » / « Pas content »), son mot, et la suite donnée à un client mécontent.

Créé par `customization_app.avis_entretien` (cron du matin) ; jamais saisi à la main.
"""
from frappe.model.document import Document


class AvisEntretien(Document):
    pass
