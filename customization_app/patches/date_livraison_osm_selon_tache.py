"""Réparation osmoseurs (10/12/2026) : un dossier « Livraison planifiée » prend la date de sa tâche de livraison.

Une tâche déplacée au calendrier ne changeait pas la date du dossier : OSM-2026-0018 (livraison repoussée du 09/12 au
12/12) sonnait « livraison prévue il y a 1 j, pas clôturée » dans la file de l'atelier. Le correctif suit la tâche à
chaque modification ; ce patch remet d'aplomb les dossiers déjà décalés. Ne touche que la date."""
import frappe
from frappe.utils import getdate


def execute():
    if not frappe.db.exists("DocType", "Machine Reparation"):
        return
    for r in frappe.db.sql("""
        SELECT m.name, m.date_livraison_prevue, t.starts_on
        FROM `tabMachine Reparation` m JOIN `tabTache de travail` t ON t.name = m.tache_livraison
        WHERE m.statut = 'Livraison planifiée' AND t.status NOT IN ('Completed', 'Cancelled') AND t.starts_on IS NOT NULL
    """, as_dict=True):
        if getdate(r.starts_on) != getdate(r.date_livraison_prevue):
            frappe.db.set_value("Machine Reparation", r.name, "date_livraison_prevue", getdate(r.starts_on),
                                update_modified=False)
