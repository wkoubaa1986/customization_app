"""Récupérations de Sadok et Jamel : règles inversées à partir de janvier 2027 (décision de Wassim, 26/12/2026).

D'octobre à décembre l'équipe a échangé leurs jours au calendrier, sans toucher aux règles : au 1er janvier le calendrier
les suivait de nouveau et Jamel avait deux samedis de suite (26/12 et 02/01), Sadok trois semaines sans. Les jours déjà posés
par les règles à partir de janvier sont annulés puis reposés avec le bon point de départ. Décembre n'est pas touché.
Sans effet si les règles ne sont plus celles constatées ce jour-là.
"""
import frappe
from frappe.utils import getdate

DEBUT = "2027-01-01"
#        employé        (règle constatée, nouveau premier jour)
REGLES = {"HR-EMP-00001": ("Sadok Bouziri", "2026-10-03", "2027-01-02"),
          "HR-EMP-00002": ("Jamel Aloui", "2026-10-10", "2027-01-09")}


def execute():
    regles = {}
    for employe, (nom, avant, _apres) in REGLES.items():
        r = frappe.db.get_value("Regle Recuperation", employe, ["employee_name", "date_premiere", "actif", "periodicite_semaines"],
                                as_dict=True)
        if not r or r.employee_name != nom or not r.actif or r.periodicite_semaines != 2 or getdate(r.date_premiere) != getdate(avant):
            return
        regles[employe] = r
    from customization_app import conges_recuperations as C
    from hrms.hr.doctype.leave_application.leave_application import LeaveApplication

    # Une centaine de congés annulés puis reposés : HRMS enverrait un e-mail à chacun, pour chacun.
    avis, LeaveApplication.notify = LeaveApplication.notify, lambda self, args: None
    try:
        # Annuler les deux AVANT de reposer : leurs jours s'échangent.
        annules = {e: C.annuler_planifies(e, du=DEBUT) for e in regles}
        for employe, (nom, _avant, apres) in REGLES.items():
            frappe.db.set_value("Regle Recuperation", employe, {"date_premiere": apres, "derniere_planifiee": None})
            r = C._planifier_regle(frappe.get_doc("Regle Recuperation", employe))
            print(f"{nom} : {len(annules[employe])} jour(s) annulé(s), {len(r['poses'])} reposé(s) à partir du {apres}, sautés {r['sautes']}")
    finally:
        LeaveApplication.notify = avis
