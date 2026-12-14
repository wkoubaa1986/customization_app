"""Installer le rôle de lecture et les cinq services. Seules deux affectations sont approuvées."""
import frappe

from customization_app.centre_information import CENTRE, ROLE
from customization_app.demandes_site import numero, responsable

PLANIFICATION = "Planification et SAV"
COMMERCIAL = "Commercial"
SERVICES = (PLANIFICATION, COMMERCIAL, "Support technique", "Osmoseur industriel", "Vente en gros")


def affectations():
    rdv = frappe.get_single("Config Portail RDV")
    support = "25511119"
    affectes = {}
    if support in {numero(rdv.tel_support), numero(rdv.whatsapp)}:
        employes = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "cell_number"])
        candidats = [e.name for e in employes if numero(e.cell_number) == support]
        if len(candidats) == 1:
            affectes[PLANIFICATION] = {"employe": candidats[0], "whatsapp": int(numero(rdv.whatsapp) == support)}
    commercial = responsable()
    if commercial and commercial["telephone"] == "51511918":
        affectes[COMMERCIAL] = {"employe": commercial["employe"], "whatsapp": 1}
    return affectes


def execute():
    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 0, "is_custom": 1}).insert()
    centre = frappe.get_single(CENTRE)
    existants = {(r.service or "").strip().casefold() for r in centre.contacts}
    manquants = [s for s in SERVICES if s.casefold() not in existants]
    if manquants:
        affectes = affectations()
        for service in manquants:
            centre.append("contacts", {"service": service, **affectes.get(service, {})})
        centre.save()
