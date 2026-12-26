"""Jours de récupération : pris, ou annulés et gardés pour plus tard (demande de Wassim, 26/12/2026).

- Un jour posé et passé est PRIS : sa tâche passe au vert toute seule la nuit suivante (`verdir_passes`).
- L'employé qui ne le prend pas (ou ne l'a pas pris) demande son annulation dans « Mes congés et ma paie », avant le
  jour ou jusqu'à DELAI_APRES jours après. Nejib ou Wassim (rôle Congés RH) accepte ou refuse.
- Accepté : l'absence est annulée et le jour est GARDÉ. L'employé le reprend quand il veut par une demande de congé
  ordinaire, validée comme les autres.

LE CALENDRIER FAIT FOI : l'équipe échange ou déplace ces jours en modifiant la TÂCHE (toutes les récupérations 2026 de Sadok
et Jamel sont inversées par rapport à leurs absences HRMS, constaté le 26/12/2026). Le jour et la personne sont donc ceux de
la tâche ; l'absence HRMS n'est que le support, retrouvée par la présence (`custom_lien_in_calendrier`).

L'état tient sur la trace `Recuperation Acquise` de l'absence (`etat`, et `pour` : l'employé qui a demandé). Les jours gardés se comptent LÀ, pas dans le solde
HRMS : ce solde expire au 31/12, garde les crédits des règles supprimées (26 j. pour un employé parti) et serait consommé
par le prochain jour planifié. Le crédit HRMS est complété au moment où le jour gardé est redemandé.
"""
from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, formatdate, get_fullname, getdate, now_datetime, nowdate

from customization_app import conges_recuperations as C

DOCTYPE = "Recuperation Acquise"
ANNULATION, GARDEE, RESERVEE, UTILISEE = "Annulation demandée", "Gardée", "Redemandée", "Utilisée"
DELAI_APRES = 7          # jours après la date pendant lesquels l'employé peut encore dire « je ne l'ai pas pris »
PAGE = "/app/rh-technicien"
VERT = "#32CD32"

# Une tâche « Jour de récupération » x, son absence (présence a) et la trace t qui la suit.
JOUR_SQL = """FROM `tabRecuperation Acquise` t
              JOIN tabAttendance a ON a.leave_application IN (t.leave_application, t.utilisee_par) AND a.docstatus = 1
              JOIN `tabTache de travail` x ON x.name = a.custom_lien_in_calendrier AND x.status != 'Cancelled'"""


# ── Règles pures ───────────────────────────────────────────────────────────────────────────────────────────────────

def annulable(etat, date, jours, aujourd_hui) -> bool:
    """L'employé peut-il demander l'annulation de ce jour ?"""
    return (etat or "") in ("", UTILISEE) and flt(jours) == 1 and getdate(date) >= add_days(getdate(aujourd_hui), -DELAI_APRES)


def etat_apres_refus(utilisee_par) -> str:
    return UTILISEE if utilisee_par else ""


# ── Lecture ────────────────────────────────────────────────────────────────────────────────────────────────────────

def gardes(employe) -> list[str]:
    """Les jours gardés, prêts à être repris, du plus ancien au plus récent."""
    return frappe.get_all(DOCTYPE, filters={"pour": employe, "etat": GARDEE}, pluck="name", order_by="date_debut")


def gardes_par_employe() -> dict[str, int]:
    return {r.pour: cint(r.n) for r in frappe.db.sql(
        "SELECT pour, COUNT(*) n FROM `tabRecuperation Acquise` WHERE etat = %s GROUP BY pour", GARDEE, as_dict=True)}


def pour_employe(employe) -> dict:
    """Bloc « Mes récupérations » : les jours gardés, les derniers passés encore annulables, les deux prochains."""
    auj = getdate(nowdate())
    lignes = frappe.db.sql(f"""SELECT t.name, t.etat, t.pour, t.reponse, t.jours, DATE(x.starts_on) date {JOUR_SQL}
                               WHERE x.custom_choix_du_staff = %s AND x.starts_on >= %s ORDER BY x.starts_on LIMIT 12""",
                           (employe, add_days(auj, -DELAI_APRES)), as_dict=True)
    passes = [r for r in lignes if r.date < auj]
    a_venir = [r for r in lignes if r.date >= auj]
    # Une demande en attente reste visible même si elle porte sur un jour plus lointain que les deux prochains.
    out = passes + a_venir[:2] + [r for r in a_venir[2:] if r.etat == ANNULATION]
    return {"gardes": len(gardes(employe)),
            "jours": [{"name": r.name, "date": str(r.date), "passe": r.date < auj, "attente": r.etat == ANNULATION,
                       "reponse": (r.reponse or "") if r.pour == employe else "", "annulable": annulable(r.etat, r.date, r.jours, auj)} for r in out]}


def _travail(employe, date) -> str:
    """Pour celui qui valide : l'employé a-t-il travaillé ce jour-là ?"""
    if getdate(date) > getdate(nowdate()):
        return _("jour à venir")
    n = frappe.db.count("Tache de travail", {"custom_choix_du_staff": employe, "status": "Completed",
                                             "starts_on": ["between", [f"{date} 00:00:00", f"{date} 23:59:59"]],
                                             "custom_type_dintervention": ["not in", [C.TYPE_TACHE_RECUP, C.TYPE_TACHE_CONGE]]})
    return _("{0} tâche(s) terminée(s) ce jour-là").format(n) if n else _("aucune tâche terminée ce jour-là")


def annulations_a_valider() -> list[dict]:
    """Au format des demandes de congé (conges_recuperations.demandes_a_valider), avec `annulation`."""
    return [{"name": r.name, "annulation": 1, "employee": r.pour, "employee_name": r.nom, "leave_type": _("Récupération non prise"),
             "from_date": str(r.date), "to_date": str(r.date), "total_leave_days": 1, "half_day": 0, "solde": None, "approbateur": None,
             "posting_date": str(getdate(r.demande_le)), "description": r.demande_motif or "", "travail": _travail(r.pour, r.date)}
            for r in frappe.db.sql(f"""SELECT t.name, t.pour, e.employee_name nom, t.demande_le, t.demande_motif, DATE(x.starts_on) date
                                       {JOUR_SQL} JOIN tabEmployee e ON e.name = t.pour WHERE t.etat = %s ORDER BY x.starts_on""",
                                   ANNULATION, as_dict=True)]


# ── Demande d'annulation par l'employé, réponse ────────────────────────────────────────────────────────────────────

def _lire(name):
    """La trace, verrouillée, et son jour au calendrier : {date, employe, conge}, None s'il n'y est plus."""
    t = frappe.get_doc(DOCTYPE, name, for_update=True)
    jour = frappe.db.sql(f"""SELECT DATE(x.starts_on) date, x.custom_choix_du_staff employe, a.leave_application conge
                             {JOUR_SQL} WHERE t.name = %s LIMIT 1""", name, as_dict=True)
    return t, jour[0] if jour else None


def _la_sienne(name):
    from customization_app.rh_technicien import _mon_employe
    t, jour = _lire(name)
    emp = _mon_employe()
    if not jour or jour.employe != emp.name:
        frappe.throw(_("Ce jour de récupération n’est pas le vôtre."), frappe.PermissionError)
    return t, jour, emp


def _prevenir(user, texte, lien, name):
    if not user or user == frappe.session.user or not frappe.db.get_value("User", user, "enabled"):
        return
    frappe.get_doc({"doctype": "Notification Log", "for_user": user, "type": "Alert", "subject": texte, "link": lien,
                    "from_user": frappe.session.user}).insert(ignore_permissions=True)
    frappe.get_doc({"doctype": "PWA Notification", "from_user": frappe.session.user, "to_user": user, "message": texte,
                    "reference_document_type": DOCTYPE, "reference_document_name": name}).insert(ignore_permissions=True)


def _ecrire(name, **valeurs):
    frappe.db.set_value(DOCTYPE, name, valeurs)
    C.signaler_changement(None)


@frappe.whitelist(methods=["POST"])
def demander_annulation(name, motif=None) -> dict:
    """« Je ne prends pas ce jour » / « Je ne l'ai pas pris »."""
    t, jour, emp = _la_sienne(name)
    if t.etat == ANNULATION:
        frappe.throw(_("Votre demande est déjà envoyée : attendez la réponse."))
    if not annulable(t.etat, jour.date, t.jours, nowdate()):
        frappe.throw(_("Ce jour ne peut plus être annulé ici : voyez avec {0}.").format(get_fullname(C.approbateur_de(emp.name))))
    _ecrire(name, etat=ANNULATION, pour=emp.name, demande_le=now_datetime(), demande_motif=(motif or "").strip()[:140], reponse="", traite_par=None, traite_le=None)
    _prevenir(C.approbateur_de(emp.name), _("🛌 {0} ne prend pas sa récupération du {1} : à valider").format(
        emp.employee_name, formatdate(jour.date)), "/app/conges-recuperations", name)
    return {"name": name}


@frappe.whitelist(methods=["POST"])
def retirer_annulation(name) -> dict:
    t = _la_sienne(name)[0]
    if t.etat != ANNULATION:
        frappe.throw(_("Cette demande est déjà traitée."))
    _ecrire(name, etat=etat_apres_refus(t.utilisee_par), demande_le=None, demande_motif="")
    return {"name": name}


@frappe.whitelist(methods=["POST"])
def traiter_annulation(name, accord, motif=None) -> dict:
    """Nejib ou Wassim. Accepté : l'absence est annulée (sa tâche disparaît), le jour est gardé. Refusé : il compte."""
    C._verifier_acces()
    t, place = _lire(name)
    if t.etat != ANNULATION or not place:
        frappe.throw(_("Cette demande est déjà traitée."))
    user = frappe.db.get_value("Employee", t.pour, "user_id")
    if user and user == frappe.session.user:
        frappe.throw(_("Vous ne pouvez pas valider votre propre demande."), frappe.PermissionError)
    jour, motif = formatdate(place.date), (motif or "").strip()[:140]
    if cint(accord):
        doc = frappe.get_doc("Leave Application", place.conge)
        doc.flags.ignore_permissions = True
        doc.flags.recup_gardee = True          # lu par `absence_annulee` : la trace reste, avec le jour gardé
        doc.cancel()
        texte = _("✅ Récupération du {0} annulée : le jour est gardé, vous pourrez le demander plus tard.").format(jour)
    else:
        _ecrire(name, etat=etat_apres_refus(t.utilisee_par))
        texte = _("❌ Récupération du {0} : annulation refusée, le jour compte comme pris.").format(jour)
    _ecrire(name, reponse=motif, traite_par=frappe.session.user, traite_le=now_datetime())
    if not cint(accord):
        verdir_passes(t.pour)
    _prevenir(user, texte + (" — " + motif if motif else ""), PAGE, name)
    return {"name": name, "etat": frappe.db.get_value(DOCTYPE, name, "etat") or ""}


# ── Reprendre un jour gardé ────────────────────────────────────────────────────────────────────────────────────────

def _crediter(employe, du, au, jours):
    """Le solde HRMS doit couvrir la demande au moment où elle est posée."""
    manque = flt(jours) - flt(C._solde_avant(employe, C.TYPE_RECUP, du, au))
    if manque > 0:
        C._allocation_recup(employe, getdate(du).year, manque)


def preparer_demande(employe, du, au, demi) -> list[str]:
    """Avant une demande de l'employé : assez de jours gardés, et le crédit HRMS. Rend les traces à réserver."""
    from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days
    if cint(demi):
        frappe.throw(_("Un jour de récupération se prend en entier."))
    n = cint(get_number_of_leave_days(employe, C.TYPE_RECUP, du, au))
    libres = gardes(employe)
    if n > len(libres):
        frappe.throw(_("Vous avez {0} jour(s) de récupération gardé(s), la demande en compte {1}.").format(len(libres), n))
    _crediter(employe, du, au, n)
    return libres[:n]


def reserver(noms, conge, etat=RESERVEE):
    for nom in noms:
        frappe.db.set_value(DOCTYPE, nom, {"etat": etat, "utilisee_par": conge})


def _liberer(conge):
    for nom in frappe.get_all(DOCTYPE, filters={"utilisee_par": conge}, pluck="name"):
        frappe.db.set_value(DOCTYPE, nom, {"etat": GARDEE, "utilisee_par": None})


def demande_traitee(doc, method=None):
    """Leave Application on_submit : le jour redemandé est utilisé si la demande est approuvée, de nouveau gardé sinon."""
    if doc.leave_type != C.TYPE_RECUP:
        return
    if doc.status == "Approved":
        for nom in frappe.get_all(DOCTYPE, filters={"utilisee_par": doc.name, "etat": RESERVEE}, pluck="name"):
            frappe.db.set_value(DOCTYPE, nom, "etat", UTILISEE)
    else:
        _liberer(doc.name)


def demande_supprimee(doc, method=None):
    """Leave Application on_trash : la demande retirée rend les jours."""
    _liberer(doc.name)


def absence_annulee(doc):
    """Leave Application on_cancel. Un jour redemandé revient toujours aux jours gardés. Un jour posé par la règle ou à la
    main : gardé si c'est l'employé qui l'a annulé (accord donné), sinon sa trace disparaît avec lui, comme avant."""
    _liberer(doc.name)
    for nom in frappe.get_all(DOCTYPE, filters={"leave_application": doc.name, "etat": ["not in", [GARDEE, RESERVEE, UTILISEE]]}, pluck="name"):
        if doc.flags.get("recup_gardee"):
            frappe.db.set_value(DOCTYPE, nom, "etat", GARDEE)
        else:
            frappe.delete_doc(DOCTYPE, nom, ignore_permissions=True, force=True)


# ── Le vert ────────────────────────────────────────────────────────────────────────────────────────────────────────

def verdir_passes(employe=None) -> int:
    """Les jours de récupération passés sont pris : leur tâche est terminée, donc verte. Sauf une annulation en attente."""
    noms = frappe.db.sql_list("""
        SELECT x.name FROM `tabTache de travail` x
        WHERE x.custom_type_dintervention = %(type)s AND x.status = 'Open' AND x.starts_on < %(auj)s
          AND (%(emp)s IS NULL OR x.custom_choix_du_staff = %(emp)s)
          AND x.name NOT IN (SELECT a.custom_lien_in_calendrier FROM tabAttendance a
                             JOIN `tabRecuperation Acquise` t ON a.leave_application IN (t.leave_application, t.utilisee_par)
                             WHERE t.etat = %(attente)s AND a.docstatus = 1 AND a.custom_lien_in_calendrier IS NOT NULL)""",
        {"type": C.TYPE_TACHE_RECUP, "auj": nowdate(), "emp": employe, "attente": ANNULATION})
    for nom in noms:
        # Sans passer par l'enregistrement : aucune règle de clôture d'intervention ne s'applique à une absence.
        frappe.db.set_value("Tache de travail", nom, {"status": "Completed", "color": VERT}, update_modified=False)
    return len(noms)
