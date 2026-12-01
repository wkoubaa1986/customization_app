"""Suivi d'activité : Wassim responsable, Nejib employé de l'équipe (01/12/2026).

Demande : « en calendrier ou suivi d'activité je ne vois pas Wassim ni Nejib pour ajouter des activités », puis
« Wassim est le responsable du suivi, Nejib juste un des employés ».

- Wassim n'avait pas de fiche Employé : on la crée, liée à son compte (genre Male, entrée le 01/08/2019, ses
  réponses). Date de naissance laissée vide à sa demande : ERPNext la demandera à la prochaine modification de la
  fiche. Pas de profil de paie.
- La fiche est liée à son compte APRÈS sa création, par une écriture directe. Liée dès l'insertion, ERPNext
  (`Employee.on_update`) ajouterait une autorisation « Employé = sa fiche » + « Société » sur son compte s'il
  fallait créer une autorisation utilisateur (il ne verrait plus que lui-même), et rejouerait `User.save()`, qui
  déclenche les scripts de synchronisation du Contact.
- Réglage « Config Suivi Activite » : Nejib ajouté (non responsable), Wassim ajouté et coché responsable.
  L'enregistrement aligne les rôles « Suivi Activité » / « Responsable Activité » ; un rôle qu'il retirerait à un
  compte absent de la liste lui est rendu (ce patch ajoute, il ne retire rien).
"""

import frappe
from frappe.utils import cint

WASSIM = "koubaawassim@gmail.com"
NEJIB = "aquaworld.servicing@gmail.com"
ROLES_SUIVI = ("Suivi Activité", "Responsable Activité")
CONFIG = "Config Suivi Activite"


def _fiche_wassim() -> str | None:
    emp = frappe.db.get_value("Employee", {"user_id": WASSIM}, "name")
    if emp or not frappe.db.exists("User", WASSIM):
        return emp
    from customization_app import sous_traitant as ST

    societe = ST._societe()
    valeurs = {
        "doctype": "Employee", "first_name": "Wassim", "last_name": "Koubaa", "employee_name": "Wassim Koubaa",
        "gender": "Male", "date_of_joining": "2019-08-01", "company": societe, "status": "Active",
        "create_user_permission": 0,
    }
    feries = frappe.db.get_value("Company", societe, "default_holiday_list")
    if feries:
        valeurs["holiday_list"] = feries
    if frappe.db.has_column("Employee", "custom_couleur"):
        from customization_app.arrivee_employe import couleur_libre
        valeurs["custom_couleur"] = couleur_libre()
    doc = frappe.get_doc(valeurs)
    doc.flags.ignore_permissions = True
    doc.flags.ignore_mandatory = True            # date de naissance laissée vide, à sa demande
    doc.insert()
    frappe.db.set_value("Employee", doc.name, "user_id", WASSIM, update_modified=False)
    return doc.name


def execute():
    if not frappe.db.exists("DocType", CONFIG):
        return
    wassim = _fiche_wassim()
    nejib = frappe.db.get_value("Employee", {"user_id": NEJIB, "status": "Active"}, "name")
    voulus = [(e, r) for e, r in ((nejib, 0), (wassim, 1)) if e]
    if not voulus:
        return

    avant = {u: set(frappe.get_all("Has Role", filters={"parent": u, "parenttype": "User", "role": ["in", ROLES_SUIVI]},
                                    pluck="role"))
             for u in frappe.get_all("Has Role", filters={"parenttype": "User", "role": ["in", ROLES_SUIVI]},
                                     pluck="parent", distinct=True)}
    cfg = frappe.get_doc(CONFIG)
    lignes = {r.employee: r for r in cfg.get("employes") or []}
    for emp, responsable in voulus:
        nom = frappe.db.get_value("Employee", emp, "employee_name")
        if emp in lignes:
            lignes[emp].responsable = responsable
        else:
            cfg.append("employes", {"employee": emp, "nom": nom, "responsable": responsable})
    cfg.flags.ignore_permissions = True
    cfg.save()

    for user, roles in avant.items():
        for role in roles:
            ligne = {"parent": user, "parenttype": "User", "parentfield": "roles", "role": role}
            if not frappe.db.exists("Has Role", ligne):
                frappe.get_doc({"doctype": "Has Role", **ligne}).db_insert()
                frappe.clear_cache(user=user)
    frappe.clear_cache()
