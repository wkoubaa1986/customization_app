"""Ligne de « En renfort » d'une Tache de travail (08/12/2026) : un technicien qui accompagne le chef (Choix du Staff).

La tâche apparaît dans sa journée et dans sa colonne du calendrier ; la prime de main-d'œuvre se partage à parts
égales. Voir customization_app.renfort."""

from frappe.model.document import Document


class TacheRenfort(Document):
    pass
