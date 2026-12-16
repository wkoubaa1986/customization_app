"""Congé de Sadok Bouziri du 07/12/2026 : « Congé Sans Solde » saisi par erreur au lieu d'un congé payé (16/12/2026).

Demande de Wassim : le corriger en congé payé (« Congé (Vacances) », 18 jours en 2026, 6 pris avant). Correction
à la manière d'ERPNext : la demande validée HR-LAP-2026-00167 est annulée puis modifiée (HR-LAP-2026-00167-1), même
jour, même valideur, déjà approuvée. HRMS refait la présence « En congé » du 07/12 ; l'absence du calendrier
d'équipe est recréée (conges_recuperations) ; la fiche de paie de décembre, encore en brouillon, ne compte plus de jour
sans solde (le net ne change pas : la paie ne retire que les absences saisies dans « Contrôle paie »).

Aucun e-mail à Sadok : c'est une correction de bureau, pas une nouvelle demande. Les avis de HRMS (« Leave Status
Notification » à l'annulation et à la validation) sont coupés pour ces deux pièces seulement : `mute_emails` ne fait
que retarder l'envoi, la file partirait ensuite. Le patch ne fait rien si la demande a été
changée à la main depuis (autre type, autre date, plus validée, déjà corrigée).
"""
import frappe
from frappe.utils import getdate

DEMANDE = "HR-LAP-2026-00167"
NOM = "Sadok Bouziri"
JOUR = "2026-12-07"
AVANT, APRES = "Congé Sans Solde", "Congé (Vacances)"


def execute():
    if frappe.db.exists("Leave Application", {"amended_from": DEMANDE, "docstatus": 1}):
        return                                                    # déjà corrigé
    la = frappe.db.get_value("Leave Application", DEMANDE, ["employee", "employee_name", "leave_type", "from_date",
                                                             "to_date", "status", "docstatus"], as_dict=True)
    if not la or la.employee_name != NOM or la.leave_type != AVANT or la.status != "Approved" or la.docstatus != 1 \
            or getdate(la.from_date) != getdate(JOUR) or getdate(la.to_date) != getdate(JOUR):
        print("conge_sadok_20261207_paye : demande absente ou changée à la main, rien à faire")
        return

    sans_avis = lambda *a, **k: None                              # noqa: E731
    ancienne = frappe.get_doc("Leave Application", DEMANDE)
    ancienne.notify_employee = sans_avis
    ancienne.flags.ignore_permissions = True
    ancienne.cancel()

    nouvelle = frappe.copy_doc(ancienne)
    nouvelle.amended_from = ancienne.name
    nouvelle.leave_type = APRES
    nouvelle.status = "Approved"
    nouvelle.description = ((ancienne.description or "").strip() + "\n" if ancienne.description else "") + \
        "Corrigé le 16/12/2026 : congé payé, et non sans solde (saisi par erreur)."
    nouvelle.notify_employee = sans_avis
    nouvelle.flags.ignore_permissions = True
    nouvelle.insert()
    nouvelle.submit()

    # La fiche de paie de décembre, encore en brouillon : HRMS garde le nombre de jours sans solde qu'elle avait (il ne
    # le relit qu'à la création) ; il n'y en a plus d'autre en décembre.
    fiche = frappe.db.get_value("Salary Slip", {"employee": la.employee, "start_date": "2026-12-01", "docstatus": 0})
    autre_lwp = frappe.db.sql(
        """SELECT 1 FROM `tabLeave Application` la JOIN `tabLeave Type` lt ON lt.name = la.leave_type
           WHERE la.employee = %s AND la.docstatus = 1 AND la.status = 'Approved' AND lt.is_lwp = 1
             AND la.to_date >= '2026-12-01' AND la.from_date <= '2026-12-31' LIMIT 1""", la.employee)
    if fiche and not autre_lwp:
        doc = frappe.get_doc("Salary Slip", fiche)
        doc.leave_without_pay = 0
        doc.flags.ignore_permissions = True
        doc.save()
    print("conge_sadok_20261207_paye :", DEMANDE, "→", nouvelle.name, "(%s)" % APRES)
