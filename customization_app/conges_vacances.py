"""Une demande de vacances peut consommer plusieurs attributions HRMS.

Une part est une Leave Application ordinaire, sur une seule attribution, avec au plus une demi-journée.
Seules les demandes partagées ont un identifiant commun. Les soldes et les écritures restent ceux de HRMS.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import uuid4

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from customization_app.deploiement import base_en_retard

VACANCES = "Congé (Vacances)"
REPORT = "Report Congé (Vacances) N-1 Valable jusqu'au 31 Mars"
TYPES = (REPORT, VACANCES)
CHAMP = "custom_groupe_conges"
DEMANDE = "Leave Application"
CHAMPS_PART = ("name", "leave_type", "from_date", "to_date", "total_leave_days")


@dataclass(frozen=True)
class Droit:
    type: str
    du: date
    au: date
    restants: float

    def priorite(self):
        return self.au, self.type != REPORT


def part(type_, du, au, demi, jours):
    return {"leave_type": type_, "from_date": str(du), "to_date": str(au), "half_day": int(bool(demi)),
            "half_day_date": str(demi) if demi else None, "jours": jours}


def repartir(du, au, demi, droits, feries=(), hors_feries=()):
    """Règle pure. Unités entières de 0,5 j, sans arrondir un reliquat de 0,25 vers le haut."""
    droits = sorted(droits, key=Droit.priorite)
    disponibles = [int(max(0, d.restants) * 2) for d in droits]
    parts = []
    precedent = None
    jours = manque = 0
    for i in range((au - du).days + 1):
        jour = du + timedelta(days=i)
        ouverts = [n for n, d in enumerate(droits) if d.du <= jour <= d.au]
        if jour in feries:
            types = {droits[n].type for n in ouverts} or {VACANCES}
            if types.issubset(hors_feries):
                continue
            ouverts = [n for n in ouverts if droits[n].type not in hors_feries]
        besoin = 1 if jour == demi else 2
        jours += besoin
        for n in ouverts:
            pris = min(besoin, disponibles[n])
            if not pris:
                continue
            # Même type sur deux années consécutives : c'est bien le droit qui change.
            if precedent != n or (pris == 1 and parts[-1]["half_day"]):
                parts.append(part(droits[n].type, jour, jour, None, 0))
            p = parts[-1]
            p["to_date"] = str(jour)
            p["jours"] += pris / 2
            if pris == 1:
                p.update(half_day=1, half_day_date=str(jour))
            precedent = n
            disponibles[n] -= pris
            besoin -= pris
            if not besoin:
                break
        manque += besoin
    return parts, jours / 2, manque / 2


def periode(from_date, to_date, half_day, half_day_date):
    du = getdate(from_date) if from_date else None
    au = getdate(to_date) if to_date else du
    if not du or not au or au < du:
        frappe.throw(_("Vérifiez les dates de début et de fin du congé."))
    demi = None
    if cint(half_day):
        demi = getdate(half_day_date) if half_day_date else du
        if not demi or not du <= demi <= au:
            frappe.throw(_("La demi-journée doit être comprise dans les dates du congé."))
    return du, au, demi


def disponible(solde):
    return max(0, flt(solde["remaining_leaves"]) - flt(solde["leaves_pending_approval"]))


def _droits(employe, du, au, details, envoi):
    from hrms.hr.doctype.leave_application.leave_application import get_leave_details

    allocations = frappe.get_all("Leave Allocation", fields=["leave_type", "from_date", "to_date"],
                                 filters={"employee": employe, "docstatus": 1, "leave_type": ["in", TYPES],
                                          "from_date": ["<=", au], "to_date": [">=", du]})
    lectures = {du: details}
    droits = []
    for a in allocations:
        debut, fin = getdate(a.from_date), getdate(a.to_date)
        jour = max(du, debut)
        if jour not in lectures:
            lectures[jour] = get_leave_details(employe, jour)
        solde = lectures[jour]["leave_allocation"].get(a.leave_type)
        if solde is None:
            continue
        if envoi:
            # Lecture courante sous verrou, même si la transaction avait déjà lu une ancienne
            # vue du grand livre avant qu'une autre demande soit enregistrée.
            filtres = {"employee": employe, "leave_type": a.leave_type, "docstatus": 0, "status": "Open",
                       "from_date": ["<=", fin], "to_date": [">=", debut]}
            ouvertes = frappe.db.get_values(DEMANDE, filtres, "total_leave_days", pluck=True, for_update=True)
            # Une demande approuvée entre les deux lectures a quitté les brouillons, mais son
            # débit n'est pas forcément visible dans le grand livre de cette transaction.
            attente = max(flt(solde["leaves_pending_approval"]), sum(map(flt, ouvertes)))
            solde = dict(solde, leaves_pending_approval=attente)
        droits.append(Droit(a.leave_type, debut, fin, disponible(solde)))
    return sorted(droits, key=Droit.priorite)


def _vacances(employe, du, au, demi, droits):
    from hrms.hr.doctype.leave_application.leave_application import get_number_of_leave_days
    from hrms.hr.utils import get_holiday_dates_for_employee

    types = {d.type for d in droits} or {VACANCES}
    hors_feries = {t for t in types if not frappe.db.get_value("Leave Type", t, "include_holiday")}
    feries = {getdate(j) for j in get_holiday_dates_for_employee(employe, du, au)} if hors_feries else set()
    if demi in feries and not any(d.du <= demi <= d.au and d.type not in hors_feries for d in droits):
        frappe.throw(_("La demi-journée choisie est fériée et ne compte pas comme congé."))
    parts, jours, manque = repartir(du, au, demi, droits, feries, hors_feries)
    # Contrôler le décompte dès l'aperçu, sans faire une requête par jour.
    for p in parts:
        n = get_number_of_leave_days(employe, p["leave_type"], getdate(p["from_date"]), getdate(p["to_date"]),
                                     p["half_day"], p["half_day_date"])
        if n != p["jours"]:
            frappe.throw(_("Le calendrier a changé. Vérifiez à nouveau les dates du congé."))
    return parts, jours, manque


def apercu(employe, du, au, demi, type_, *, envoi=False):
    """Lecture à la date du congé. Seul l'envoi verrouille, le temps de réserver les parts."""
    from hrms.hr.doctype.leave_application.leave_application import get_leave_details, get_number_of_leave_days
    from customization_app.conges_recuperations import TYPE_RECUP
    from customization_app.recuperation_jours import gardes

    if envoi:
        frappe.db.get_value("Employee", employe, "name", for_update=True)
    details = get_leave_details(employe, du)
    droits = _droits(employe, du, au, details, envoi and type_ in TYPES)
    types = []
    if droits:
        types.append({"type": VACANCES, "restants": sum(d.restants for d in droits), "sans_solde": 0,
                      "detail": [{"type": d.type, "restants": d.restants, "jusqu_au": str(d.au)} for d in droits]})
    for nom, solde in details["leave_allocation"].items():
        if nom not in TYPES and nom != TYPE_RECUP:
            types.append({"type": nom, "restants": disponible(solde), "sans_solde": 0, "detail": []})
    types.extend({"type": t, "restants": None, "sans_solde": 1, "detail": []} for t in details["lwps"])
    libres = len(gardes(employe))
    if libres:
        types.append({"type": TYPE_RECUP, "restants": libres, "sans_solde": 0, "detail": []})

    if type_ is None or type_ == "":
        type_ = types[0]["type"] if types else VACANCES
    choix = next((t for t in types if t["type"] == type_), None)
    if type_ in TYPES:
        parts, jours, manque = _vacances(employe, du, au, demi, droits)
    elif choix or type_ == TYPE_RECUP:
        jours = flt(get_number_of_leave_days(employe, type_, du, au, int(bool(demi)), demi))
        parts = [part(type_, du, au, demi, jours)]
        reste = choix["restants"] if choix else 0
        manque = 0 if reste is None else max(0, jours - reste)
        if manque and type_ != TYPE_RECUP and frappe.db.get_value("Leave Type", type_, "allow_negative"):
            manque = 0
    elif envoi:
        frappe.throw(_("Ce type de congé n’est pas ouvert à la date demandée."))
    else:
        # L'ancien choix n'est plus ouvert après un changement de date. Le formulaire
        # doit pouvoir proposer les nouveaux types puis redemander leur aperçu.
        return {"types": types, "jours": 0, "parts": [], "manque": 0, "message": None}
    if jours <= 0:
        frappe.throw(_("Aucun jour de congé à décompter sur cette période."))
    message = None
    if manque:
        message = _("Pour {0} jour(s) demandé(s), il vous manque {1} jour(s) sur cette période.").format(
            f"{jours:g}".replace(".", ","), f"{manque:g}".replace(".", ","))
    return {"types": types, "jours": jours, "parts": parts, "manque": manque, "message": message}


def lire(champs, **options):
    """Le champ n'existe pas encore entre la mise à jour du code et la migration."""
    try:
        return frappe.get_all(DEMANDE, fields=[*champs, CHAMP], **options)
    except (frappe.db.ProgrammingError, frappe.db.OperationalError) as e:
        if not base_en_retard(e):
            raise
        return frappe.get_all(DEMANDE, fields=champs, **options)


def _ordre(d):
    return str(d.from_date), str(d.to_date), str(d.get("creation") or ""), d.name


def regrouper(lignes):
    """Regrouper avant le tri passé/avenir et avant toute limite de lignes."""
    groupes = {}
    for d in lignes:
        cle = (d.get("employee"), d.get(CHAMP), None if d.get(CHAMP) else d.name)
        groupes.setdefault(cle, []).append(d)
    resultat = []
    for groupe in groupes.values():
        groupe.sort(key=_ordre)
        ligne = frappe._dict(groupe[0])
        ligne.pop(CHAMP, None)
        ligne.parts = [{k: d[k] for k in CHAMPS_PART} for d in groupe]
        if ligne.leave_type in TYPES:
            ligne.leave_type = VACANCES
        if len(groupe) > 1:
            ligne.to_date = groupe[-1].to_date
            ligne.total_leave_days = sum(flt(d.total_leave_days) for d in groupe)
            # Une moitié de chaque côté de la coupure représente une journée complète.
            demis = set()
            for d in groupe:
                if d.half_day and d.half_day_date:
                    demis ^= {d.half_day_date}
            ligne.half_day = int(bool(demis))
            ligne.half_day_date = next(iter(demis), None)
        resultat.append(ligne)
    return resultat


_en_cours = ContextVar("groupe_conges", default=None)


@contextmanager
def operation(groupe=None):
    """Les appels internes (départ d'un employé notamment) peuvent intercepter l'erreur."""
    point = "conges_" + uuid4().hex
    frappe.db.savepoint(point)
    jeton = _en_cours.set(groupe)
    try:
        yield
    except Exception:
        frappe.db.rollback(save_point=point)
        raise
    else:
        frappe.db.release_savepoint(point)
    finally:
        _en_cours.reset(jeton)


def nouveau_groupe(parts):
    if len(parts) > 1:
        if not frappe.get_meta(DEMANDE).has_field(CHAMP):
            frappe.throw(_("Mise à jour des congés en cours. Réessayez dans quelques minutes."))
        return uuid4().hex


def documents(name, employe=None):
    """Verrouiller et contrôler toutes les parts avant la première écriture."""
    if not isinstance(name, str) or not name:
        frappe.throw(_("Demande introuvable."))
    doc = frappe.get_doc(DEMANDE, name, for_update=True)
    if employe and doc.employee != employe:
        frappe.throw(_("Cette demande n’est pas la vôtre."), frappe.PermissionError)
    groupe = doc.get(CHAMP)
    if not groupe:
        return [doc]
    noms = frappe.db.get_values(DEMANDE, {CHAMP: groupe}, "name", for_update=True, pluck=True)
    docs = [doc if n == name else frappe.get_doc(DEMANDE, n, for_update=True) for n in noms]
    if name not in noms or any(d.employee != doc.employee or d.leave_type not in TYPES for d in docs):
        frappe.throw(_("Les parts de cette demande sont incohérentes."), frappe.PermissionError)
    return sorted(docs, key=_ordre)


def verifier_groupe(doc, method=None):
    """Un champ caché ne suffit pas à empêcher de lier ou de traiter une part depuis le Desk."""
    groupe = doc.get(CHAMP)
    avant = doc.get_doc_before_save()
    if avant and (avant.get(CHAMP) or "") != (groupe or ""):
        frappe.throw(_("Le lien entre les parts d’un congé ne peut pas être modifié."))
    if not groupe or groupe == _en_cours.get():
        return
    if method == "before_cancel" and avant and all(
        doc.get(k) == avant.get(k) for k in ("employee", "leave_type", "from_date", "to_date", "half_day", "half_day_date")
    ):
        return  # Le formulaire standard annule les autres parts dans on_cancel.
    if method == "on_trash" and doc.docstatus == 2:
        return
    frappe.throw(_("Traitez la demande entière depuis Mes congés et ma paie ou Congés & récupérations."))


def annuler(name, employe=None):
    """Après contrôle d'accès par le responsable RH ou par la procédure de départ."""
    docs = documents(name, employe)
    with operation(docs[0].get(CHAMP)):
        for doc in docs:
            if doc.docstatus == 1:
                doc.flags.ignore_permissions = True
                doc.cancel()
            elif doc.docstatus == 0:
                doc.delete(ignore_permissions=True)
            else:
                frappe.throw(_("Cette absence est déjà annulée."))
    return [d.name for d in docs]


def annuler_autres_parts(doc, method=None):
    """Annulation depuis le formulaire HRMS, avec les droits de celui qui annule."""
    groupe = doc.get(CHAMP)
    if not groupe or _en_cours.get() == groupe:
        return
    with operation(groupe):
        for autre in documents(doc.name, doc.employee):
            if autre.name != doc.name and autre.docstatus != 2:
                autre.cancel()


def completer_presence(doc, method=None):
    """HRMS vient de réécrire en « Half Day / Present » la présence liée à la première moitié."""
    if not doc.get(CHAMP) or doc.status != "Approved" or not doc.half_day:
        return
    if frappe.db.exists(DEMANDE, {CHAMP: doc.get(CHAMP), "name": ["!=", doc.name], "employee": doc.employee,
                                  "docstatus": 1, "status": "Approved", "half_day": 1,
                                  "half_day_date": doc.half_day_date}):
        # Conserver le lien calendrier de la première moitié : le hook suivant réutilise la tâche.
        frappe.db.set_value("Attendance", {"employee": doc.employee, "attendance_date": doc.half_day_date,
                                           "leave_application": doc.name, "docstatus": 1},
                            {"status": "On Leave", "half_day_status": None, "modify_half_day_status": 0})
