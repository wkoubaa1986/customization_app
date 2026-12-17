"""Compléter uniquement les deux listes de Config Relances, sans réenregistrer le Single."""
import frappe

from customization_app import relances_config as RC

GROUPE = "Adoucisseurs Industriels"
PIECES = ("B-P-F", "RI-C-F", "C-F-Froid")


def completer(texte, valeurs):
    presents = RC.liste(texte)
    manquants = [v for v in valeurs if v not in presents]
    if manquants:
        return "\n".join(filter(None, [texte, *manquants]))


def execute():
    # Une table vide utilise DEFAUT_FAMILLES. Ne pas la remplacer par une seule famille.
    famille = frappe.db.get_value("Config Relances Famille", {
        "parenttype": RC.DOCTYPE, "parent": RC.DOCTYPE, "parentfield": "familles", "code": "ADOUCISSEUR",
    }, ["name", "groupes_machines"], as_dict=True)
    groupes = famille and completer(famille.groupes_machines, [GROUPE])
    if groupes:
        frappe.db.set_value("Config Relances Famille", famille.name, "groupes_machines", groupes)

    # Sur un Single neuf, la première ouverture doit encore charger TOUS les défauts du JSON.
    valeurs = dict(frappe.db.sql("select field, value from tabSingles where doctype = %s", (RC.DOCTYPE,)))
    if valeurs:
        pieces = completer(valeurs.get("pieces_indiquant_une_machine"), PIECES)
        if pieces:
            frappe.db.set_single_value(RC.DOCTYPE, "pieces_indiquant_une_machine", pieces)
        elif groupes:
            # Invalider aussi un formulaire ouvert avant l’ajout au tableau des familles.
            frappe.db.set_single_value(RC.DOCTYPE, "modified", frappe.utils.now(), update_modified=False)
    frappe.local._config_relances = None
