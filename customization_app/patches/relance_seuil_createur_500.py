"""Grosses commandes relancées par celui qui les a créées : le seuil passe à 500 DT (sa demande du 11/12/2026).

Constat du 11/12/2026 : en prod le seuil valait 0, donc la règle était ARRÊTÉE depuis sa mise en ligne. Le patch
`profils_initiaux_historique` enregistre « Config Prime » juste avant `relance_commandes_createur` ; l'enregistrement
écrit 0 dans le champ tout neuf, et `relance_commandes_createur` (« champ jamais enregistré seulement ») ne posait plus
ses 1 000 DT. Personne n'avait choisi ce 0.

Ici : 0, vide ou l'ancien 1 000 → 500 DT TTC livrés. Une autre valeur, choisie à la main par la direction, reste.
Les commandes confiées (Néjib → Salma, Wassim → Salma) sont déjà posées : on n'y touche pas.
"""

import frappe
from frappe.utils import flt

SEUIL = 500.0
A_REMPLACER = (0.0, 1000.0)


def execute():
    if not frappe.get_meta("Config Prime").has_field("seuil_commande_createur"):
        return
    actuel = frappe.db.get_single_value("Config Prime", "seuil_commande_createur")
    if actuel is None or flt(actuel) in A_REMPLACER:
        frappe.db.set_single_value("Config Prime", "seuil_commande_createur", SEUIL, update_modified=False)
        frappe.clear_cache(doctype="Config Prime")
