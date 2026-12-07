"""Barème de prime annuelle — un « type de palier » défini une fois, puis affecté à un ou plusieurs
employés dans « Config Prime » (sa demande du 07/12/2026 : « je veux un type palier tout seul que
j'affecte à un employé pour l'annuelle »).

Chaque ligne est une tranche de ventes HT de l'année : de, à, pourcentage. Lu par
customization_app.rapport_prime (`_config`)."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class BaremePrimeAnnuelle(Document):
    def validate(self):
        self.titre = (self.titre or "").strip()
        if not self.tranches:
            frappe.throw(_("Ajoutez au moins une tranche."))
        bornes = []
        for t in self.tranches:
            if flt(t.seuil) < 0 or (flt(t.plafond) and flt(t.plafond) <= flt(t.seuil)):
                frappe.throw(_("Ligne {0} : « À » doit être plus grand que « De ».").format(t.idx))
            if flt(t.taux) < 0 or flt(t.taux) > 100:
                frappe.throw(_("Ligne {0} : le pourcentage doit être entre 0 et 100 %.").format(t.idx))
            bornes.append((flt(t.seuil), flt(t.plafond) or None))
        bornes.sort(key=lambda b: b[0])
        montant = lambda v: frappe.format_value(v, {"fieldtype": "Float"})
        for (de, a), (suivant, _a) in zip(bornes, bornes[1:]):
            if de == suivant or (a and a > suivant):
                frappe.throw(_("La tranche qui commence à {0} chevauche celle qui commence à {1}.").format(
                    montant(de), montant(suivant)))

    def on_update(self):
        frappe.clear_cache(doctype="Config Prime")      # les primes relisent le barème tout de suite
