"""Config Prime — taux (ventes, main-d'œuvre), mode de calcul par employé, et depuis le 07/12/2026
les nouvelles règles des ventes : taux « nouveau client pro », retours déduits, prime annuelle par paliers.

Lue par customization_app.rapport_prime. Un employé absent de la table est en
mode « Ventes » ; « Exclu » le retire du rapport.
"""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt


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
        modes = {l.employee: l.mode for l in self.employes or []}
        sans_ventes = set()
        for p in self.paliers or []:
            nom = p.employee_name or p.employee
            if not 2023 <= cint(p.annee) <= 2100:
                frappe.throw(_("Palier de {0} : indiquez l'année à partir de laquelle il vaut (par exemple 2026).").format(nom))
            if modes.get(p.employee, "Ventes") not in ("Ventes", "Ventes + Main d'œuvre"):
                sans_ventes.add(nom)
            if flt(p.seuil) <= 0:
                frappe.throw(_("Palier de {0} : le seuil doit être un montant positif.").format(nom))
            if flt(p.taux) <= 0 or flt(p.taux) > 100:
                frappe.throw(_("Palier de {0} : le pourcentage doit être entre 0 et 100 %.").format(nom))
            cle = (p.employee, cint(p.annee), flt(p.seuil, 3))
            if cle in paliers:
                frappe.throw(_("{0} a deux paliers au même seuil ({1}) pour {2}.").format(
                    nom, frappe.format_value(p.seuil, {"fieldtype": "Float"}), cint(p.annee)))
            paliers.add(cle)
        if sans_ventes:
            # La prime annuelle se calcule sur les ventes : sans ventes comptées, ces paliers ne donneront rien.
            frappe.msgprint(_("Prime annuelle : {0} n'a pas de prime calculée sur les ventes (voir « Mode par employé ») ; "
                              "ses paliers resteront sans effet.").format(", ".join(sorted(sans_ventes))),
                            indicator="orange", alert=True)
