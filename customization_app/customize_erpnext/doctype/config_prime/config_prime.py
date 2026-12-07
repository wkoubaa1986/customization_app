"""Config Prime — taux (ventes, main-d'œuvre), mode de calcul par employé, et depuis le 07/12/2026
les nouvelles règles des ventes : taux « nouveau client pro », retours déduits, partage avec le vendeur du
client, et le barème de prime annuelle affecté à chaque employé (doctype « Bareme Prime Annuelle »).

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
        affectes = set()
        for p in self.paliers or []:
            nom = p.employee_name or p.employee
            if not 2023 <= cint(p.annee) <= 2100:
                frappe.throw(_("Barème de {0} : indiquez l'année à partir de laquelle il vaut (par exemple 2026).").format(nom))
            if (p.employee, cint(p.annee)) in affectes:
                frappe.throw(_("{0} a deux barèmes pour {1} : gardez-en un seul.").format(nom, cint(p.annee)))
            affectes.add((p.employee, cint(p.annee)))
            if modes.get(p.employee, "Ventes") not in ("Ventes", "Ventes + Main d'œuvre"):
                sans_ventes.add(nom)
        if sans_ventes:
            # La prime annuelle se calcule sur les ventes : sans ventes comptées, ce barème ne donnera rien.
            frappe.msgprint(_("Prime annuelle : {0} n'a pas de prime calculée sur les ventes (voir « Mode par employé ») ; "
                              "son barème restera sans effet.").format(", ".join(sorted(sans_ventes))),
                            indicator="orange", alert=True)
