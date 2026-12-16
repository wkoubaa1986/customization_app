"""CIVP de Badis Nasri : fiches de paie à partir du début du contrat (16/12/2026).

La fiche avait été réglée le 30/11/2026 en CIVP, 700 DT, fiches à partir du 01/12, en attendant l'accord du bureau
de l'emploi. Le contrat CIVP enregistré (ANETI) commence le 27/11/2026 : les fiches partent du 27/11 (novembre au
prorata). Aucune date de fin de contrat n'est posée : Wassim la gère lui-même (16/12/2026).

Seule la date de début du contrat est écrite ici : aucune donnée personnelle (CIN, compte bancaire, adresse) dans le code.
Le patch ne touche à rien si la fiche a été changée à la main depuis (autre profil, autre date de début, autre
salaire) : il le dit dans le journal de migration et s'arrête.
"""
import frappe
from frappe.utils import flt, getdate

EMPLOYE = "HR-EMP-00014"
NOM = "Badis Nasri"
DEBUT_CONTRAT = "2026-11-27"
DEBUT_PROVISOIRE = "2026-12-01"   # posé le 30/11/2026, avant le contrat


def execute():
    e = frappe.db.get_value("Employee", EMPLOYE, ["employee_name", "custom_paie_profil", "custom_paie_debut",
                                                   "custom_paie_base", "custom_paie_base_depuis"], as_dict=True)
    if not e or e.employee_name != NOM or e.custom_paie_profil != "CIVP" or flt(e.custom_paie_base) <= 0:
        print("paie_civp_badis_nasri : fiche absente ou changée (profil / salaire), rien à faire")
        return
    debut = getdate(e.custom_paie_debut) if e.custom_paie_debut else None
    depuis = getdate(e.custom_paie_base_depuis) if e.custom_paie_base_depuis else None
    if debut == getdate(DEBUT_CONTRAT) and depuis == getdate(DEBUT_CONTRAT):
        return                                                    # déjà fait
    if debut not in (None, getdate(DEBUT_PROVISOIRE), getdate(DEBUT_CONTRAT)):
        print("paie_civp_badis_nasri : début des fiches changé à la main (%s), rien à faire" % debut)
        return

    doc = frappe.get_doc("Employee", EMPLOYE)
    doc.custom_paie_debut = DEBUT_CONTRAT
    if not doc.custom_paie_base_depuis or getdate(doc.custom_paie_base_depuis) == getdate(DEBUT_PROVISOIRE):
        doc.custom_paie_base_depuis = DEBUT_CONTRAT
    doc.flags.ignore_permissions = True
    # La sauvegarde pose l'affectation de salaire (paie.employe_on_update) ; les fiches sont créées tout de suite plutôt
    # que par la tâche mise en file (elle repassera sans rien changer).
    doc.save()
    from customization_app import paie
    print("paie_civp_badis_nasri :", paie.generer(employe=EMPLOYE))
