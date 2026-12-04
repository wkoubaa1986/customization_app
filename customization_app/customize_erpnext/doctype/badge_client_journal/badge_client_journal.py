"""Journal des changements de badge d'un client (05/12/2026) : une ligne chaque fois que son badge Paiement ou
Entretien change — pour voir, par exemple, si un client « Coûteux » devient « À relancer » après un bon.

Créé par `customization_app.badges_client` (tâches de fond) ; jamais saisi à la main.
"""
from frappe.model.document import Document


class BadgeClientJournal(Document):
    pass
