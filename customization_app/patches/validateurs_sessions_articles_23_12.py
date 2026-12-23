"""Décision de la direction du 23/12/2026 : Sadok, Jamel et Hedi relisent et publient les sessions Articles
de tout compte (le ChatGPT partagé compris).

On passe par la fiche Employé, pas par une adresse écrite ici. La ligne du rôle est posée telle quelle, sans
réenregistrer le compte : un `save` rejouerait tous ses contrôles (mobile unique…) sur des données anciennes et
pourrait arrêter la migration pour une raison sans rapport. Rejouable : rien n'est ajouté deux fois.
"""
import frappe

from customization_app.sessions_articles.service import VALIDATEUR

EMPLOYES = ("HR-EMP-00001", "HR-EMP-00002", "HR-EMP-00012")  # Sadok Bouziri, Jamel Aloui, Hedi Ibidhi


def execute():
    if not frappe.db.exists("Role", VALIDATEUR):
        return
    for employe in EMPLOYES:
        fiche = frappe.db.get_value("Employee", employe, ["user_id", "status"], as_dict=True)
        compte = fiche and fiche.status == "Active" and fiche.user_id
        if not compte or not frappe.db.get_value("User", compte, "enabled"):
            continue
        if frappe.db.exists("Has Role", {"parent": compte, "parenttype": "User", "role": VALIDATEUR}):
            continue
        rang = (frappe.db.sql("select max(idx) from `tabHas Role` where parent=%s and parenttype='User'", compte)[0][0] or 0) + 1
        frappe.get_doc({
            "doctype": "Has Role", "parent": compte, "parenttype": "User", "parentfield": "roles",
            "role": VALIDATEUR, "idx": rang,
        }).db_insert()
        frappe.clear_cache(user=compte)
