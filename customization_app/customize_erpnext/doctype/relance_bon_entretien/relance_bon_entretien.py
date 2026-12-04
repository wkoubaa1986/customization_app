"""Le 3e SMS de relance d'entretien et son tirage au sort (04/12/2026) : une ligne par client rappelé, avec son groupe
(« Avec bon » / « Sans bon ») — la mémoire de l'essai 50 / 50 et la source du bilan.

Créé par `customization_app.relance_bon` (cron du matin) ; jamais saisi à la main.
"""
from frappe.model.document import Document


class RelanceBonEntretien(Document):
    pass
