"""Ligne de « Regles Installation » : la durée sur place d'une machine (08/12/2026).

La première ligne dont le groupe (et un motif, s'il y en a) correspond à l'article s'applique : les lignes précises
d'abord, la ligne « tout le groupe » ensuite. 420 min et plus = la journée entière. Lue par customization_app.duree_tache."""

from frappe.model.document import Document


class ReglesInstallationDuree(Document):
    pass
