"""Une facture demandée par un client après un entretien ou une réparation (11/12/2026) : une ligne par commande.

Elle dit où en est la facture — à faire, envoyée par e-mail, e-mail demandé par SMS, bloquée faute de matricule fiscal
ou de coordonnées — et ce qu'il reste à faire à la main. Créée par `customization_app.facture_demandee` (clôture de
tâche du technicien, reprise des dettes) ; jamais saisie à la main.
"""
from frappe.model.document import Document


class FactureDemandee(Document):
    pass
