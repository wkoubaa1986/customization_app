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
        for champ in ("taux_vente", "taux_main_oeuvre", "taux_nouveau_client", "part_traite", "part_affecte"):
            if flt(self.get(champ)) < 0 or flt(self.get(champ)) > 100:
                frappe.throw(_("Le taux {0} doit être entre 0 et 100 %.").format(_(self.meta.get_label(champ))))
        if flt(self.get("part_traite")) + flt(self.get("part_affecte")) > 100:
            # Permis (c'est son choix), mais dit : la vente partagée coûte alors plus qu'une vente normale.
            frappe.msgprint(_("Client affecté à un autre vendeur : les deux parts font plus de 100 % de la commande ; "
                              "une vente partagée rapportera plus de prime qu'une vente normale."),
                            indicator="orange", alert=True)
        vus = set()
        for l in self.employes or []:
            if l.employee in vus:
                frappe.throw(_("L'employé {0} apparaît deux fois.").format(l.employee_name or l.employee))
            vus.add(l.employee)
        modes = {l.employee: l.mode for l in self.employes or []}
        sans_ventes = set()
        tranches = {}
        for p in self.paliers or []:
            nom = p.employee_name or p.employee
            if not 2023 <= cint(p.annee) <= 2100:
                frappe.throw(_("Tranche de {0} : indiquez l'année à partir de laquelle elle vaut (par exemple 2026).").format(nom))
            if modes.get(p.employee, "Ventes") not in ("Ventes", "Ventes + Main d'œuvre"):
                sans_ventes.add(nom)
            if flt(p.seuil) < 0 or (flt(p.plafond) and flt(p.plafond) <= flt(p.seuil)):
                frappe.throw(_("Tranche de {0} : « À » doit être plus grand que « De ».").format(nom))
            if flt(p.taux) < 0 or flt(p.taux) > 100:
                frappe.throw(_("Tranche de {0} : le pourcentage doit être entre 0 et 100 %.").format(nom))
            tranches.setdefault((p.employee, cint(p.annee), nom), []).append((flt(p.seuil), flt(p.plafond) or None))
        montant = lambda v: frappe.format_value(v, {"fieldtype": "Float"})
        for (_employe, annee, nom), bornes in tranches.items():
            bornes.sort(key=lambda b: b[0])
            for (de, a), (suivant, _a) in zip(bornes, bornes[1:]):
                if de == suivant or (a and a > suivant):
                    frappe.throw(_("{0}, {1} : la tranche qui commence à {2} chevauche celle qui commence à {3}.").format(
                        nom, annee, montant(de), montant(suivant)))
        if sans_ventes:
            # La prime annuelle se calcule sur les ventes : sans ventes comptées, ces tranches ne donneront rien.
            frappe.msgprint(_("Prime annuelle : {0} n'a pas de prime calculée sur les ventes (voir « Mode par employé ») ; "
                              "ses tranches resteront sans effet.").format(", ".join(sorted(sans_ventes))),
                            indicator="orange", alert=True)
