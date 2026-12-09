"""Affectation 2026 de Hedi sur les BL valorisés à la sortie du Magasin et du Hall."""
import frappe
from frappe.utils import cint


def execute():
    employee = "HR-EMP-00012"
    if frappe.db.get_value("Employee", employee, "employee_name") != "Hedi ibidhii":
        return
    config = frappe.get_doc("Config Prime")
    if not any(e.employee == employee and e.mode == "Stock & achats" for e in config.employes):
        return
    if any(p.employee == employee and cint(p.annee) == 2026 for p in config.paliers):
        return
    titre = "Hedi 2026 - Volume des BL au coût de sortie"
    if not frappe.db.exists("Bareme Prime Annuelle", titre):
        bareme = frappe.new_doc("Bareme Prime Annuelle")
        bareme.titre = titre
        bareme.remarque = "Sorties sur BL validés du Magasin et du Hall, au prix de revient et retours déduits."
        for seuil, plafond, taux in [(0, 175000, 0.20), (175000, 350000, 0.25), (350000, None, 0.30)]:
            bareme.append("tranches", dict(seuil=seuil, plafond=plafond, taux=taux))
        bareme.insert(ignore_permissions=True)
    config.append("paliers", dict(employee=employee, annee=2026, bareme=titre, bl_au_cout_sortie=1))
    config.save(ignore_permissions=True)
