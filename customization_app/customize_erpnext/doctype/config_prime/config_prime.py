"""Config Prime — taux (ventes, main-d'œuvre), mode de calcul par employé, et depuis le 07/12/2026
les nouvelles règles des ventes : taux « nouveau client pro », retours déduits, prime annuelle par paliers.

Lue par customization_app.rapport_prime. Un employé absent de la table est en
mode « Ventes » ; « Exclu » le retire du rapport.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class ConfigPrime(Document):
    def validate(self):
        for champ in ("taux_vente", "taux_main_oeuvre", "taux_nouveau_client"):
            if flt(self.get(champ)) < 0 or flt(self.get(champ)) > 100:
                frappe.throw(_("Le taux {0} doit être entre 0 et 100 %.").format(_(self.meta.get_label(champ))))
        vus = set()
        for l in self.employes or []:
            if l.employee in vus:
                frappe.throw(_("L'employé {0} apparaît deux fois.").format(l.employee_name or l.employee))
            vus.add(l.employee)
        paliers = set()
        for p in self.paliers or []:
            nom = p.employee_name or p.employee
            if flt(p.seuil) <= 0:
                frappe.throw(_("Palier de {0} : le seuil doit être un montant positif.").format(nom))
            if flt(p.taux) <= 0 or flt(p.taux) > 100:
                frappe.throw(_("Palier de {0} : le pourcentage doit être entre 0 et 100 %.").format(nom))
            cle = (p.employee, flt(p.seuil, 3))
            if cle in paliers:
                frappe.throw(_("{0} a deux paliers au même seuil ({1}).").format(nom, frappe.format_value(p.seuil, {"fieldtype": "Float"})))
            paliers.add(cle)
