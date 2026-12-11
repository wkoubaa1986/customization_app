"""Ajouter « Anomalie » aux valeurs du badge Paiement des clients (dette posée sur un client de comptoir)."""
from customization_app.patches import badges_paiement_tous_clients


def execute():
    # Même fusion que le patch d'origine : les valeurs présentes sont gardées, les nouvelles de PAIEMENTS ajoutées.
    badges_paiement_tous_clients.execute()
