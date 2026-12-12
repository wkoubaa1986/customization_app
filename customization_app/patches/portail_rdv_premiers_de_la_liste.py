"""Portail de rendez-vous : le réglage « Quand ces techniciens sont complets » et la demi-journée promise (12/12/2026).

1. Le réglage est écrit EXPLICITEMENT (« Les premiers de la liste seulement », sa cible : Badis puis Mohamed Amine,
   personne d'autre) — un réglage unique dont la valeur par défaut n'a jamais été enregistrée se lit vide, et le
   premier enregistrement de l'écran y poserait ce qu'il veut.
2. Les rendez-vous À VENIR pris par l'app reçoivent leur demi-journée promise, lue sur leur heure actuelle : le
   portail les a posés dans la demi-journée choisie par le client. (Le texte « (matin) » du sujet ne fait pas foi :
   il n'est pas refait quand le client déplace son rendez-vous.) Les journées entières n'en reçoivent pas.

Rejouable : un réglage déjà choisi et une promesse déjà écrite ne sont pas touchés.
"""
import frappe


def execute():
    from customization_app import portail_rdv_planning as PL

    if not (frappe.db.get_singles_dict("Config Portail RDV") or {}).get("mode_plafond"):
        frappe.db.set_single_value("Config Portail RDV", "mode_plafond", PL.MODE_PREMIERS, update_modified=False)

    if not frappe.db.has_column(PL.DOCTYPE_TACHE, PL.CHAMP_PROMESSE):
        return
    a_venir = frappe.db.sql(
        f"""SELECT name, starts_on FROM `tab{PL.DOCTYPE_TACHE}`
            WHERE custom_reservation_app = 1 AND status = 'Open' AND starts_on >= CURDATE()
              AND IFNULL(`toute_la_journée`, 0) = 0 AND IFNULL(`{PL.CHAMP_PROMESSE}`, '') = ''""", as_dict=True)
    for t in a_venir:
        frappe.db.set_value(PL.DOCTYPE_TACHE, t.name, PL.CHAMP_PROMESSE, PL.promesse_de(t.starts_on),
                            update_modified=False)
