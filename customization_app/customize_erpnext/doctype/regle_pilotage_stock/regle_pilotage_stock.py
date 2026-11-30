"""Paramètres de suivi, sans génération automatique de demande ni mouvement de stock."""

from hashlib import sha256
import math

import frappe
from frappe import _
from frappe.model.document import Document


ROLE = "Pilotage stock achats"


class ReglePilotageStock(Document):
    def autoname(self):
        # La clé déterministe empêche aussi deux créations concurrentes du même couple.
        key = f"{self.item_code}\n{self.warehouse}".encode()
        self.name = "PS-" + sha256(key).hexdigest()[:24]

    def validate(self):
        if frappe.session.user != "Administrator" and ROLE not in frappe.get_roles():
            frappe.throw(_("Le pilotage stock et achats n’est pas ouvert à votre compte."), frappe.PermissionError)
        frappe.has_permission("Item", "write", doc=self.item_code, throw=True)
        frappe.has_permission("Warehouse", "read", doc=self.warehouse, throw=True)
        item = frappe.db.get_value("Item", self.item_code, ["disabled", "is_stock_item", "has_variants", "stock_uom"], as_dict=True)
        # Certaines bases d’osmoseurs sont à la fois modèles de variantes et composants
        # physiques de leurs bundles. is_stock_item fait foi, pas has_variants.
        if not item or item.disabled or not item.is_stock_item:
            frappe.throw(_("Choisissez un article actif suivi en stock, y compris une base stockée de variantes."))
        if frappe.db.exists("Product Bundle", {"new_item_code": self.item_code, "disabled": 0}):
            frappe.throw(_("Un parent de bundle ne doit pas recevoir une règle de stock physique."))
        warehouse = frappe.db.get_value("Warehouse", self.warehouse, ["disabled", "is_group", "company"], as_dict=True)
        if not warehouse or warehouse.disabled or warehouse.is_group:
            frappe.throw(_("Choisissez un entrepôt actif, hors groupe."))
        from customization_app.stock_entrepots import CONFIG, _societe

        if warehouse.company != _societe():
            frappe.throw(_("L’entrepôt doit appartenir à la société du tableau de bord."))
        defective = frappe.db.get_single_value(CONFIG, "entrepot_defectueux")
        if self.warehouse == defective:
            frappe.throw(_("Le stock défectueux ne fait pas partie du stock utilisable à approvisionner."))
        before = self.get_doc_before_save()
        if before and (before.item_code != self.item_code or before.warehouse != self.warehouse):
            frappe.throw(_("L’article et l’entrepôt d’une règle existante ne peuvent pas être changés."))
        whole = frappe.db.get_value("UOM", item.stock_uom, "must_be_whole_number")
        for field in ("minimum_qty", "target_qty", "safety_qty", "lead_time_days", "coverage_days"):
            raw = self.get(field)
            try:
                value = float(raw if raw is not None and raw != "" else (30 if field == "coverage_days" else 0))
            except (TypeError, ValueError):
                frappe.throw(_("{0} doit être un nombre positif ou nul.").format(self.meta.get_label(field)))
            if not math.isfinite(value) or value < 0:
                frappe.throw(_("{0} doit être un nombre fini positif ou nul.").format(self.meta.get_label(field)))
            if field in ("lead_time_days", "coverage_days"):
                if value != int(value) or value > 730 or (field == "coverage_days" and value < 1):
                    frappe.throw(_("Les jours doivent être entiers, jusqu’à 730 ; la couverture cible vaut au moins 1 jour."))
                self.set(field, int(value))
            else:
                if whole and value != int(value):
                    frappe.throw(_("Les quantités de cet article doivent être entières ({0}).").format(item.stock_uom))
                self.set(field, value)
        if self.target_qty < max(self.minimum_qty, self.safety_qty):
            frappe.throw(_("La quantité cible doit être au moins égale au seuil minimum et au stock de sécurité."))
        duplicate = frappe.db.exists("Regle Pilotage Stock", {"item_code": self.item_code, "warehouse": self.warehouse,
                                                              "name": ["!=", self.name or ""]})
        if duplicate:
            frappe.throw(_("Une règle existe déjà pour cet article dans cet entrepôt."), frappe.DuplicateEntryError)
