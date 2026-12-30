"""Congés 2027 et report de 2026 (demande de Wassim, 30/12/2026).

Son usage de chaque 1er janvier : 18 jours de « Congé (Vacances) » pour l'année, et ce qui reste de l'année passée sous
« Report Congé (Vacances) N-1 Valable jusqu'au 31 Mars », du 01/01 au 31/03. Hedi Ibidhii part le 31/01/2027 : 1,5 jour,
et son report s'arrête le même jour. Son départ n'est écrit nulle part ailleurs : aucune date n'est posée sur sa fiche.

Le reste de 2026 est relu ici, en prod, au 31/12/2026 (congés approuvés compris). Un droit déjà saisi à la main pour 2027
est laissé tel quel ; rejoué, le patch ne fait rien.
"""
import frappe
from frappe.utils import flt

VACANCES = "Congé (Vacances)"
REPORT = "Report Congé (Vacances) N-1 Valable jusqu'au 31 Mars"
DEBUT, FIN_2026 = "2027-01-01", "2026-12-31"
#: (fiche, début du nom attendu, jours de 2027, fin des congés de 2027, fin du report)
DROITS = [
    ("HR-EMP-00001", "sadok", 18, "2027-12-31", "2027-03-31"),
    ("HR-EMP-00002", "jamel", 18, "2027-12-31", "2027-03-31"),
    ("HR-EMP-00011", "salma", 18, "2027-12-31", "2027-03-31"),
    ("HR-EMP-00016", "mohamed amine", 18, "2027-12-31", "2027-03-31"),
    ("HR-EMP-00012", "hedi", 1.5, "2027-01-31", "2027-01-31"),
]


def execute():
    from hrms.hr.doctype.leave_application.leave_application import get_leave_balance_on

    for fiche, prenom, jours, fin, fin_report in DROITS:
        e = frappe.db.get_value("Employee", fiche, ["employee_name", "status"], as_dict=True)
        if not e or e.status != "Active" or not (e.employee_name or "").casefold().startswith(prenom):
            print(f"[conges_2027] {fiche} : fiche absente, inactive ou d'un autre nom, rien n'est attribué")
            continue
        reste = flt(get_leave_balance_on(fiche, VACANCES, FIN_2026), 2)
        attente = frappe.db.count("Leave Application", {"employee": fiche, "leave_type": VACANCES, "docstatus": 0,
                                                        "status": "Open", "from_date": ["<=", FIN_2026]})
        if attente:
            print(f"[conges_2027] {e.employee_name} : {attente} demande(s) de 2026 en attente, report à revoir après réponse")
        # Un refus d'HRMS sur une personne ne doit ni arrêter la migration du site, ni priver les autres.
        frappe.db.savepoint("conges_2027")
        try:
            _attribuer(fiche, e.employee_name, VACANCES, jours, fin, "Congés 2027")
            _attribuer(fiche, e.employee_name, REPORT, reste, fin_report, "Reste de 2026")
        except Exception:
            frappe.db.rollback(save_point="conges_2027")
            frappe.log_error(title=f"conges_2027 : {fiche} à saisir à la main", message=frappe.get_traceback())
            print(f"[conges_2027] {e.employee_name} : refusé, à saisir à la main (voir Error Log)")


def _attribuer(fiche, nom, type_conge, jours, fin, motif):
    if flt(jours) <= 0:
        print(f"[conges_2027] {nom} : {motif}, rien à reporter")
        return
    # Tout droit de ce type en 2027, même sur d'autres dates : une saisie à la main fait foi.
    deja = frappe.db.get_value("Leave Allocation", {"employee": fiche, "leave_type": type_conge, "docstatus": ["<", 2],
                                                    "from_date": ["<=", "2027-12-31"], "to_date": [">=", DEBUT]}, "name")
    if deja:
        print(f"[conges_2027] {nom} : {motif}, déjà saisi ({deja}), laissé tel quel")
        return
    doc = frappe.get_doc({"doctype": "Leave Allocation", "employee": fiche, "leave_type": type_conge,
                          "from_date": DEBUT, "to_date": fin, "new_leaves_allocated": flt(jours), "carry_forward": 0,
                          "description": f"{motif} : attribué à la demande de Wassim le 30/12/2026."})
    doc.flags.ignore_permissions = True
    doc.insert()
    doc.submit()
    print(f"[conges_2027] {nom} : {motif}, {flt(jours)} jour(s) jusqu'au {fin} ({doc.name})")
