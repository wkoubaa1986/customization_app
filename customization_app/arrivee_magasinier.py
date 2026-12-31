"""Nouveau magasinier (demande du 31/12/2026) : « c'est pour le poste de magasinier, donc si une autre personne vient
elle doit avoir les mêmes permissions que Hedi ».

UN BOUTON sur la liste des employés, à côté de « Nouveau technicien », pour une NOUVELLE personne ou pour un employé
DÉJÀ LÀ :
  - les droits du poste (`roles_du_poste`) : ceux que porte aujourd'hui le responsable principal du magasin, sinon la
    liste relevée sur le compte de Hedi (`ROLES_MAGASINIER`) — jamais un droit de direction ;
  - le réglage « Responsable principal du magasin » (Config Stock Entrepot) : c'est lui qui désigne le TITULAIRE, donc
    qui reçoit les sorties, les retours à vérifier et les relances (`sorties_magasin.magasinier_en_titre`) ;
  - pour une nouvelle personne : utilisateur, fiche Employé, congés, suivi d'activité, exclusion des tournées.

Ce qui reste à la direction, et que le journal rappelle : les primes (de l'argent, au nom de chacun) et la paie.
L'ancien titulaire garde ses droits : son départ passe par le bouton « Départ » de sa fiche. Il n'est pas prévenu par
le programme : c'est à la direction de le lui dire.
"""
from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint, getdate, nowdate

from customization_app import arrivee_employe as AE
from customization_app.sorties_magasin import ROLE_PRINCIPAL, magasinier_en_titre

ROLES = ("System Manager", "HR Manager")
#: les droits de Hedi ibidhii, relevés le 31/12/2026
ROLES_MAGASINIER = ("Employee", "Inventaire Magasin", "Item Manager", ROLE_PRINCIPAL, "Maintenance Manager",
                    "Pilotage stock achats", "POS Manager", "Purchase Manager", "Purchase Master Manager", "Raven User",
                    "Responsable magasin", "Sales Manager", "Sales User", "Stock Manager", "Stock User", "Suivi Activité",
                    "Validateur Sessions Articles")
#: jamais transmis avec le poste, même si le titulaire les porte (Wassim nommé par intérim, par exemple)
ROLES_DIRECTION = {"Administrator", "System Manager", "HR Manager", "HR User", "Congés RH", "Accounts Manager",
                   "Script Manager", "Workspace Manager", "Dashboard Manager", "Leave Approver", "Expense Approver"}
CONFIG = "Config Stock Entrepot"
CHAMP_TITULAIRE = "responsable_verification"
FONCTION = "Responsable achats et gestion des stocks"
REGLAGES = (
    ("Config Suivi Activite", "Config Suivi Activite Employe",
     lambda emp, user, p: {"employee": emp.name, "nom": emp.employee_name, "utilisateur": user, "responsable": 0}),
    # le magasinier ne fait pas de tournée
    ("Config Optimisation Tournees", "Config Optimisation Tournees Exclu", lambda emp, user, p: {"employe": emp.name}),
)


def choisir_roles(portes: list[str], existants: set[str]) -> list[str]:
    """Les droits du poste d'après ceux du titulaire. Un titulaire de la direction n'est pas un modèle. PURE."""
    modele = portes if ROLE_PRINCIPAL in portes and not ROLES_DIRECTION & set(portes) else ROLES_MAGASINIER
    return sorted(r for r in set(modele) if r in existants)


def roles_du_poste() -> list[str]:
    titulaire = magasinier_en_titre()
    portes = frappe.get_all("Has Role", filters={"parent": titulaire, "parenttype": "User"}, pluck="role") if titulaire else []
    existants = set(frappe.get_all("Role", filters={"disabled": 0}, pluck="name"))
    return choisir_roles(portes, existants)


def _titulaire() -> dict | None:
    user = magasinier_en_titre()
    if not user:
        return None
    emp = frappe.db.get_single_value(CONFIG, CHAMP_TITULAIRE)
    return {"employe": emp, "nom": frappe.db.get_value("Employee", emp, "employee_name"), "utilisateur": user}


@frappe.whitelist()
def options_magasinier() -> dict:
    """Ce que la fenêtre propose : le titulaire, les droits donnés, les employés actifs qui ont un compte."""
    frappe.only_for(ROLES)
    titulaire = _titulaire()
    employes = frappe.get_all("Employee", filters={"status": "Active", "user_id": ["is", "set"]},
                              fields=["name", "employee_name", "user_id"], order_by="employee_name")
    actifs = set(frappe.get_all("User", filters={"enabled": 1}, pluck="name"))
    return {"titulaire": titulaire, "roles": [{"role": r, "nom": _(r)} for r in roles_du_poste()],
            "approbateurs": AE.approbateurs_conges(),
            "approbateur_propose": frappe.db.get_value("Employee", titulaire["employe"], "leave_approver") if titulaire else None,
            "employes": [{"value": e.name, "label": e.employee_name} for e in employes
                         if e.user_id in actifs and not (titulaire and e.name == titulaire["employe"])]}


def _creer_personne(nom, email, mot_de_passe, telephone, date_entree, genre, date_naissance, leave_approver, conges_payes,
                    roles, journal):
    nom = " ".join((nom or "").split())
    email = (email or "").strip().lower()
    if not nom or not email or not mot_de_passe:
        frappe.throw(_("Nom, e-mail et mot de passe sont obligatoires."))
    if leave_approver and "Leave Approver" not in frappe.get_roles(leave_approver):
        frappe.throw(_("{0} n'a pas le rôle « Leave Approver » : il ne peut pas approuver les congés.").format(leave_approver))
    telephone = AE.controler_identite(nom, email, telephone)
    date_entree = getdate(date_entree or nowdate())
    prenom, reste = AE.decouper_nom(nom)
    user = frappe.get_doc({"doctype": "User", "email": email, "first_name": prenom, "last_name": reste,
                           "send_welcome_email": 0, "enabled": 1, "user_type": "System User",
                           "new_password": mot_de_passe, "mobile_no": telephone, "roles": [{"role": r} for r in roles]})
    user.flags.ignore_permissions = True
    user.insert()
    journal.append(_("utilisateur {0} créé avec les {1} droits du poste").format(email, len(roles)))

    from customization_app.sous_traitant import _societe
    societe = _societe()
    valeurs = {"doctype": "Employee", "first_name": prenom, "last_name": reste, "employee_name": nom,
               "gender": genre or "Male", "date_of_birth": date_naissance or "1990-01-01", "date_of_joining": date_entree,
               "company": societe, "status": "Active", "user_id": email, "cell_number": telephone, "create_user_permission": 1,
               "holiday_list": frappe.db.get_value("Company", societe, "default_holiday_list")}
    if frappe.db.exists("Designation", FONCTION):
        valeurs["designation"] = FONCTION
    if leave_approver and frappe.get_meta("Employee").has_field("leave_approver"):
        valeurs["leave_approver"] = leave_approver
    if frappe.db.has_column("Employee", "custom_couleur"):
        valeurs["custom_couleur"] = AE.couleur_libre()
    emp = frappe.get_doc(valeurs)
    emp.flags.ignore_permissions = True
    emp.insert()
    journal.append(_("fiche {0} créée").format(emp.name))
    AE.attribuer_conges(emp, date_entree, conges_payes, journal)
    return emp


def _completer_employe(employe, roles, journal):
    emp = frappe.get_doc("Employee", employe)
    if emp.status != "Active" or not emp.user_id or not cint(frappe.db.get_value("User", emp.user_id, "enabled")):
        frappe.throw(_("{0} n'a pas de compte actif : il ne peut pas tenir le magasin.").format(emp.employee_name))
    user = frappe.get_doc("User", emp.user_id)
    portes = {r.role for r in user.roles}
    manquants = [r for r in roles if r not in portes]
    if manquants:
        user.flags.ignore_permissions = True
        user.add_roles(*manquants)
        journal.append(_("droits ajoutés à son compte : {0}").format(", ".join(_(r) for r in manquants)))
    else:
        journal.append(_("son compte avait déjà tous les droits du poste"))
    if emp.get(AE.CHAMP_ECRAN):
        journal.append(_("⚠️ son téléphone est en « écran simplifié » (technicien) : à décocher sur sa fiche s'il ne fait "
                         "plus que le magasin"))
    return emp


def _nommer_titulaire(emp, journal):
    avant = frappe.db.get_single_value(CONFIG, CHAMP_TITULAIRE)
    if avant != emp.name:
        cfg = frappe.get_single(CONFIG)
        cfg.set(CHAMP_TITULAIRE, emp.name)
        cfg.flags.ignore_permissions = True
        cfg.save()
    if magasinier_en_titre() != emp.user_id:
        frappe.throw(_("Le réglage « Responsable principal du magasin » n'a pas été pris : rien n'est enregistré."))
    ancien = frappe.db.get_value("Employee", avant, "employee_name") if avant and avant != emp.name else None
    journal.append(_("responsable principal du magasin à la place de {0} : il reçoit les sorties et les retours à vérifier")
                   .format(ancien) if ancien else _("responsable principal du magasin"))


@frappe.whitelist(methods=["POST"])
def nommer_magasinier(employe=None, nom=None, email=None, mot_de_passe=None, telephone=None, date_entree=None, genre="Male",
                      date_naissance=None, leave_approver=None, conges_payes=None, titulaire=1) -> dict:
    """`employe` : quelqu'un déjà là ; sinon la personne est créée. `titulaire` : il prend le poste tout de suite.
    Rend {employe, nom, utilisateur, titulaire, journal}."""
    frappe.only_for(ROLES)
    journal: list[str] = []
    roles = roles_du_poste()
    if employe:
        emp = _completer_employe(employe, roles, journal)
    else:
        emp = _creer_personne(nom, email, mot_de_passe, telephone, date_entree, genre, date_naissance, leave_approver,
                              conges_payes, roles, journal)
        AE.poser_reglages(REGLAGES, emp, emp.user_id, {}, journal)
    if cint(titulaire):
        _nommer_titulaire(emp, journal)
    else:
        journal.append(_("il a les droits, mais le responsable principal du magasin ne change pas"))
    journal.append(_("à régler par la direction : ses primes (Config Prime)") if employe
                   else _("à régler par la direction : sa paie et ses primes (Config Prime)"))
    AE.tracer(emp.name, _("📦 Poste de magasinier donné par"), _("📦 Nouveau magasinier : {0}").format(emp.employee_name), journal)
    frappe.db.commit()
    return {"employe": emp.name, "nom": emp.employee_name, "utilisateur": emp.user_id, "titulaire": cint(titulaire),
            "journal": journal}
