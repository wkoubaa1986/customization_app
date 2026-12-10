"""Grosses commandes relancées par celui qui les a créées (sa demande du 10/12/2026).

Pose une fois, dans « Config Prime » (onglet « Suivi des paiements ») :
- le seuil : 1 000 DT TTC livrés (champ jamais enregistré seulement : un seuil changé par la direction reste) ;
- les commandes confiées, si le tableau est vide : celles de Néjib → Salma (ses mots), celles de Wassim → Salma (« les
  clients de Néjib ou Wassim, c'est elle », 07/12/2026). Salma = la personne réglée pour les clients sans vendeur,
  sinon la fiche « Salma Ben Saïd ». Une fiche introuvable est sautée, sans erreur.
"""

import frappe

SEUIL = 1000.0
CREATEURS = ("Nejib Koubaa", "Wassim Koubaa")
SALMA = "Salma Ben Saïd"


def _actif(nom):
    return frappe.db.get_value("Employee", {"employee_name": nom, "status": "Active"}, "name")


def execute():
    # Patch [post_model_sync] : les DocTypes sont déjà synchronisés (pas de reload_doc, piège du developer_mode).
    meta = frappe.get_meta("Config Prime")
    if not meta.has_field("seuil_commande_createur"):
        return
    deja = set(frappe.db.sql_list("select field from `tabSingles` where doctype = 'Config Prime'"))
    if "seuil_commande_createur" not in deja:
        frappe.db.set_single_value("Config Prime", "seuil_commande_createur", SEUIL, update_modified=False)
    cfg = frappe.get_doc("Config Prime")
    if cfg.get("paiements_renvois_createurs"):
        return
    salma = cfg.get("paiements_defaut") or _actif(SALMA)
    if not salma:
        return
    for nom in CREATEURS:
        createur = _actif(nom)
        if createur and createur != salma:
            cfg.append("paiements_renvois_createurs", {"createur": createur, "employee": salma})
    if cfg.get("paiements_renvois_createurs"):
        cfg.flags.ignore_permissions = True
        cfg.flags.ignore_validate = True
        cfg.save()
    frappe.clear_cache(doctype="Config Prime")
