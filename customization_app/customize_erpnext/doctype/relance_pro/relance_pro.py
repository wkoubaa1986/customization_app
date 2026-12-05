"""Une relance automatique envoyée à un client pro (05/12/2026) : une ligne par message — la mémoire des envois (pas
deux messages trop rapprochés, pas deux fois le même) et la source du bilan (a-t-il recommandé ensuite ?).

Créé par `customization_app.relances_pro` (passage du matin) ; jamais saisi à la main.
"""
from frappe.model.document import Document


class RelancePro(Document):
    pass
