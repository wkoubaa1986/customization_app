"""Pendant une mise en ligne, le nouveau code répond quelques secondes avant que la base soit migrée. Ce qui est appelé sur
TOUTES les pages (barres du haut) ne doit rien afficher dans cet intervalle : le 26/12/2026, la barre des avances a montré
une erreur « DocType Avance sur Salaire » à ceux qui changeaient de page à ce moment-là."""
import frappe


def base_en_retard(e) -> bool:
    """`e` vient-elle d'une table ou d'un champ pas encore créé ? Toute autre erreur reste une vraie erreur."""
    # Frappe lève aussi TableMissingError("DocType", <nom>) quand il ne trouve aucune colonne.
    return e.args[:1] == ("DocType",) or bool(frappe.db.is_missing_table_or_column(e))
