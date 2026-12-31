"""« Mes congés et ma paie » — l'écran RH du technicien sur son téléphone (décision utilisateur 10/11/2026).

L'application RH d'HRMS (/hrms) montre six liens rapides figés dans son code, en anglais, et on n'en
revient pas à l'écran du technicien. Ici : une page du Desk, dans la barre de navigation de l'écran
simplifié, qui ne fait que ce qu'on lui demande — ses soldes, demander un congé, suivre ses demandes,
ouvrir ses fiches de paie. Tout est calculé par HRMS (soldes, règles d'une demande) : l'écran ne
réinvente rien, il appelle `get_leave_details` et crée une Leave Application par part de la demande.
"""
from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import flt, nowdate

from customization_app.avance_salaire import pour_employe
from customization_app import conges_vacances as vacances
from customization_app.conges_recuperations import TYPE_RECUP, approbateur_de
from customization_app import recuperation_jours as recup

PAGE = "rh-technicien"
# Le format par défaut du Salary Slip (« Aqua World Fiche de paie » depuis le 24/11/2026, paie.py) : le même PDF
# que l'application RH et la page « Contrôle de la paie ».
FORMAT_FICHE = "Salary Slip Standard"


def _mon_employe():
    emp = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"},
                              ["name", "employee_name", "leave_approver", "holiday_list"], as_dict=True)
    if not emp:
        frappe.throw(_("Aucune fiche employé active n'est liée à votre compte."), frappe.PermissionError)
    return emp


def soldes(employe: str, date=None) -> list[dict]:
    """Les soldes par type de congé, selon HRMS : alloués, pris, en attente, restants."""
    from hrms.hr.doctype.leave_application.leave_application import get_leave_details
    d = get_leave_details(employe, date or nowdate())
    out = []
    for type_, v in (d.get("leave_allocation") or {}).items():
        out.append({"type": type_, "alloues": flt(v.get("total_leaves"), 1), "pris": flt(v.get("leaves_taken"), 1),
                    "en_attente": flt(v.get("leaves_pending_approval"), 2), "restants": vacances.disponible(v),
                    "sans_solde": 0})
    for type_ in d.get("lwps") or []:
        out.append({"type": type_, "alloues": None, "pris": None, "en_attente": None, "restants": None, "sans_solde": 1})
    return out


CHAMPS_EMPLOYE = ["name", "employee_name", "leave_approver", "holiday_list"]


def _employes_pour_apercu() -> list[dict] | None:
    """« Voir comme » (sa demande du 24/11/2026 : « comment je peux voir ce que les employés voient ») : réservé au
    rôle Responsable paie, qui voit déjà toutes les fiches de paie. None pour les autres."""
    from customization_app.paie import est_responsable
    if not est_responsable():
        return None
    return frappe.get_all("Employee", filters={"status": "Active", "user_id": ["is", "set"]},
                          fields=["name", "employee_name"], order_by="employee_name")


@frappe.whitelist()
def etat(employe=None) -> dict:
    employes = _employes_pour_apercu()
    if employe:
        # Aperçu en lecture seule de la page d'un employé : les mêmes données, calculées pour lui.
        if employes is None:
            frappe.throw(_("Réservé au responsable de la paie."), frappe.PermissionError)
        emp = frappe.db.get_value("Employee", employe, CHAMPS_EMPLOYE, as_dict=True)
        if not emp:
            frappe.throw(_("Employé introuvable."))
        return dict(_etat_de(emp), apercu=True, employes=employes)
    # Raccourci « Mes congés et ma paie » de l'espace HR (24/11/2026) : un compte sans fiche employé (direction,
    # comptes techniques) voit un message, pas une erreur.
    if not frappe.db.exists("Employee", {"user_id": frappe.session.user, "status": "Active"}):
        return {"sans_employe": True, "employes": employes}
    return dict(_etat_de(_mon_employe()), employes=employes)


def _etat_de(emp) -> dict:
    # Ordre (24/11/2026) : ses demandes en attente, puis les congés à venir (les plus proches d'abord), puis les
    # derniers passés. Trié du plus lointain au plus proche, l'écran commençait par les récupérations planifiées
    # jusqu'en 2028 et ne montrait plus ni l'attente ni le passé.
    champs = ["name", "leave_type", "from_date", "to_date", "total_leave_days", "status", "docstatus",
              "description", "half_day", "half_day_date", "creation"]
    base = {"employee": emp.name, "docstatus": ["<", 2]}
    aujourd = nowdate()
    demandes = vacances.regrouper(vacances.lire(champs, filters=base, order_by="from_date asc"))
    en_attente = [d for d in demandes if d.status == "Open"]
    a_venir = [d for d in demandes if d.status != "Open" and str(d.to_date) >= aujourd][:6]
    passees = [d for d in reversed(demandes) if d.status != "Open" and str(d.to_date) < aujourd][:6]
    for groupe, liste in (("attente", en_attente), ("avenir", a_venir), ("passe", passees)):
        for d in liste:
            d["groupe"] = groupe
    demandes = en_attente + a_venir + passees
    fiches = frappe.get_all("Salary Slip", filters={"employee": emp.name, "docstatus": 1},
                            fields=["name", "start_date", "end_date", "net_pay", "rounded_total", "gross_pay"],
                            order_by="start_date desc", limit_page_length=12)
    for f in fiches:
        f["net_pay"] = f.rounded_total or f.net_pay      # le net À PAYER, celui du virement et du PDF
    fmt = frappe.get_meta("Salary Slip").default_print_format or FORMAT_FICHE
    if not frappe.db.exists("Print Format", fmt):
        fmt = "Standard"
    for f in fiches:
        f["pdf"] = "/api/method/frappe.utils.print_format.download_pdf?doctype=Salary%%20Slip&name=%s&format=%s&no_letterhead=0" % (
            frappe.utils.quote(f["name"]), frappe.utils.quote(fmt))
    feries = []
    # Sans liste de fériés sur la fiche Employé, HRMS prend celle de la société pour compter les congés : la page fait
    # de même (Salma et Hedi ne voyaient aucun jour férié à venir, 24/11/2026).
    from erpnext.setup.doctype.employee.employee import get_holiday_list_for_employee
    liste_feries = emp.holiday_list or get_holiday_list_for_employee(emp.name, raise_exception=False)
    if liste_feries:
        feries = frappe.get_all("Holiday", filters={"parent": liste_feries, "holiday_date": [">=", nowdate()],
                                                    "weekly_off": 0}, fields=["holiday_date", "description"],
                                order_by="holiday_date", limit_page_length=5)
    return {"employe": emp.name, "nom": emp.employee_name,
            "approbateur": frappe.utils.get_fullname(emp.leave_approver) if emp.leave_approver else None,
            # Récupération : les jours gardés, pas le solde HRMS (crédité et débité jour par jour, il ne dit rien à l'employé).
            "soldes": [s for s in soldes(emp.name) if s["type"] != TYPE_RECUP], "recup": recup.pour_employe(emp.name), "type_recup": TYPE_RECUP,
            "avances": pour_employe(emp.name),
            "demandes": [dict(d, annulable=(d.docstatus == 0 and d.status == "Open")) for d in demandes],
            "fiches": fiches, "feries": [{"date": str(f.holiday_date), "libelle": f.description} for f in feries]}


@frappe.whitelist()
def apercu_demande(from_date, to_date=None, half_day=0, half_day_date=None, leave_type=None) -> dict:
    emp = _mon_employe()
    du, au, demi = vacances.periode(from_date, to_date, half_day, half_day_date)
    return vacances.apercu(emp.name, du, au, demi, leave_type)


@frappe.whitelist(methods=["POST"])
def demander_conge(leave_type, from_date, to_date=None, half_day=0, half_day_date=None, motif=None) -> dict:
    """Recalculer les parts à l'envoi, y compris si un ancien écran a choisi le report directement."""
    emp = _mon_employe()
    if not leave_type:
        frappe.throw(_("Choisissez le type de congé."))
    du, au, demi = vacances.periode(from_date, to_date, half_day, half_day_date)
    calcul = vacances.apercu(emp.name, du, au, demi, leave_type, envoi=True)
    if calcul["manque"]:
        frappe.throw(calcul["message"])
    groupe = vacances.nouveau_groupe(calcul["parts"])
    approbateur = emp.leave_approver or approbateur_de(emp.name)
    noms = []
    with vacances.operation(groupe):
        gardes = recup.preparer_demande(emp.name, du, au, half_day) if leave_type == TYPE_RECUP else []
        for p in calcul["parts"]:
            doc = frappe.get_doc({
                "doctype": "Leave Application", "employee": emp.name, "leave_type": p["leave_type"],
                "from_date": p["from_date"], "to_date": p["to_date"], "half_day": p["half_day"],
                "half_day_date": p["half_day_date"], "description": (motif or "").strip() or None,
                "status": "Open", "leave_approver": approbateur, "posting_date": nowdate(),
            })
            if groupe:
                doc.set(vacances.CHAMP, groupe)
            doc.insert()  # Droits de l'employé et contrôles HRMS sur chaque document.
            if flt(doc.total_leave_days) != p["jours"]:
                frappe.throw(_("Le décompte des jours a changé. Vérifiez à nouveau les dates."))
            noms.append(doc.name)
            p["name"] = doc.name
        recup.reserver(gardes, noms[0])
    return {"name": noms[0], "noms": noms, "jours": calcul["jours"], "statut": "Open", "parts": calcul["parts"]}


@frappe.whitelist(methods=["POST"])
def annuler_demande(name) -> dict:
    emp = _mon_employe()
    docs = vacances.documents(name, emp.name)
    for doc in docs:
        if doc.docstatus != 0 or doc.status != "Open":
            frappe.throw(_("Cette demande est déjà traitée ({0}) : voyez avec {1}.").format(_(doc.status), doc.leave_approver or _("votre responsable")))
    with vacances.operation(docs[0].get(vacances.CHAMP)):
        for doc in docs:
            doc.delete(ignore_permissions=True)  # Sa propre demande, encore ouverte.
    return {"name": docs[0].name, "supprimee": True}
