"""Barème de précision de Hedi, applicable dès 2026."""
import frappe
from frappe.utils import cint

from customization_app.precision_stock import INDICATEUR


def execute():
    employee = "HR-EMP-00012"
    if frappe.db.get_value("Employee", employee, "employee_name") != "Hedi ibidhii":
        return
    config = frappe.get_doc("Config Prime")
    if not any(r.employee == employee and r.mode == "Stock & achats" for r in config.employes):
        return
    grilles = config.get("paliers_ecarts_stock") or []
    actuels = [r for r in grilles if r.employee == employee and cint(r.annee) == 2026]
    if actuels and all(r.indicateur == INDICATEUR for r in actuels):
        return
    for r in actuels:
        config.remove(r)
    for seuil, montant in ((1, 300), (2, 200), (4, 100)):
        ligne = next((r for r in grilles if r.employee == employee and not cint(r.annee)
                      and r.indicateur == "Manques physiques validés" and r.seuil == seuil and r.montant == montant), None)
        if ligne is None:
            ligne = config.append("paliers_ecarts_stock", dict(employee=employee, seuil=seuil, montant=montant))
        ligne.annee, ligne.indicateur = 2026, INDICATEUR
    config.save(ignore_permissions=True)
