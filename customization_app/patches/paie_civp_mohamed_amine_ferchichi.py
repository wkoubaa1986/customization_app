"""CIVP de Mohamed Amine Ferchichi : fiches de paie à partir du début du contrat (16/12/2026).

Embauché le 01/12/2026, la fiche Employé n'avait aucun réglage de paie. Wassim (16/12) : CIVP, 700 DT par mois, le
contrat a commencé le 04/12/2026 → profil CIVP, salaire 700 à partir du 04/12, fiches à partir du 04/12 (décembre au
prorata, en brouillon jusqu'à la fin du mois comme les autres).

Aucune donnée personnelle (CIN, compte bancaire, adresse) dans le code. Le patch ne touche à rien si la paie de la
fiche a été réglée à la main depuis (autre profil, autre salaire, autre date) : il le dit dans le journal de migration
et s'arrête.
"""
import frappe
from frappe.utils import flt, getdate

EMPLOYE = "HR-EMP-00016"
NOM = "MOHAMED AMINE FERCHICHI"
PROFIL = "CIVP"
BASE = 700
DEBUT_CONTRAT = "2026-12-04"


def execute():
    e = frappe.db.get_value("Employee", EMPLOYE, ["employee_name", "custom_paie_profil", "custom_paie_debut",
                                                   "custom_paie_base", "custom_paie_base_depuis"], as_dict=True)
    if not e or (e.employee_name or "").strip().upper() != NOM:
        print("paie_civp_mohamed_amine_ferchichi : fiche absente ou autre employé, rien à faire")
        return
    debut = getdate(e.custom_paie_debut) if e.custom_paie_debut else None
    if e.custom_paie_profil == PROFIL and flt(e.custom_paie_base, 3) == BASE and debut == getdate(DEBUT_CONTRAT):
        return                                                    # déjà fait
    if e.custom_paie_profil or flt(e.custom_paie_base) or debut or e.custom_paie_base_depuis:
        print("paie_civp_mohamed_amine_ferchichi : paie déjà réglée à la main (%s, %s, %s), rien à faire"
              % (e.custom_paie_profil, flt(e.custom_paie_base, 3), debut))
        return

    doc = frappe.get_doc("Employee", EMPLOYE)
    doc.custom_paie_profil = PROFIL
    doc.custom_paie_base = BASE
    doc.custom_paie_base_depuis = DEBUT_CONTRAT
    doc.custom_paie_debut = DEBUT_CONTRAT
    doc.flags.ignore_permissions = True
    # La sauvegarde pose l'affectation de salaire (paie.employe_on_update) ; les fiches sont créées tout de suite plutôt
    # que par la tâche mise en file (elle repassera sans rien changer).
    doc.save()
    from customization_app import paie
    print("paie_civp_mohamed_amine_ferchichi :", paie.generer(employe=EMPLOYE))
