"""Une dette de client passée en perte de non paiement par la direction (11/12/2026) : une ligne par dette.

Elle garde la décision — qui, quand, pourquoi — et surtout si la perte COMPTE ou NON dans le profil de paiement du
client. Écrite par `customization_app.perte_dette` (bouton « Passer en perte » de Relance paiements) ; jamais saisie
à la main. Le badge de paiement la lit par `perte_dette.decisions()`.
"""
from frappe.model.document import Document


class PerteDetteClient(Document):
    pass
