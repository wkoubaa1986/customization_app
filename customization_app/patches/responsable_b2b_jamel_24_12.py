"""Décision de la direction du 24/12/2026 : Jamel est le responsable B2B — il voit l'onglet « Clients Pro »
(tableau de bord clients-b2b, plafonds des clients pros, relances pros en lecture).

Jusqu'ici le rôle « Responsable B2B » n'était donné à aucun employé (attribution laissée « à la main » par
ensure_onglet_clients_b2b). On passe par la fiche Employé, pas par une adresse écrite ici. La ligne du rôle est
posée telle quelle, sans réenregistrer le compte : un `save` rejouerait tous ses contrôles (mobile unique…) sur des
données anciennes et pourrait arrêter la migration pour une raison sans rapport. Rejouable.
"""
import frappe

ROLE = "Responsable B2B"
EMPLOYE = "HR-EMP-00002"  # Jamel Aloui


def execute():
    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1, "is_custom": 1}).insert(
            ignore_permissions=True)
    fiche = frappe.db.get_value("Employee", EMPLOYE, ["user_id", "status"], as_dict=True)
    compte = fiche and fiche.status == "Active" and fiche.user_id
    if not compte or not frappe.db.get_value("User", compte, "enabled"):
        return
    if frappe.db.exists("Has Role", {"parent": compte, "parenttype": "User", "role": ROLE}):
        return
    rang = (frappe.db.sql("select max(idx) from `tabHas Role` where parent=%s and parenttype='User'", compte)[0][0] or 0) + 1
    frappe.get_doc({
        "doctype": "Has Role", "parent": compte, "parenttype": "User", "parentfield": "roles",
        "role": ROLE, "idx": rang,
    }).db_insert()
    frappe.clear_cache(user=compte)
