"""Paiements d'une commande facturée avec une remise de retour (31/12/2026).

La facture vaut moins que la commande : la part du paiement qui correspond à la remise reste sur la
commande. ERPNext refuse toute pièce sur une commande facturée à 100 %, donc refaire ce paiement
(retour, chèque impayé, dette encaissée) échouait avec « has already been fully paid » ou « is fully
billed ». Seules ces commandes sont acceptées, et jamais au-delà de leur total.
"""
import frappe
from erpnext.accounts.doctype.journal_entry.journal_entry import JournalEntry
from frappe.utils import flt
from hrms.overrides.employee_payment_entry import EmployeePaymentEntry

from customization_app.remise_retour import CHAMP


def acceptee(commande, montant):
    so = frappe.db.get_value("Sales Order", commande, ["docstatus", "status", "per_billed", "grand_total", "advance_paid"],
                             as_dict=True)
    return bool(so and so.docstatus == 1 and so.status != "Closed" and flt(so.per_billed) >= 99.99
                and flt(so.advance_paid) + flt(montant) <= flt(so.grand_total) + 0.005
                and frappe.db.sql(f"""SELECT 1 FROM `tabSales Invoice Item` i JOIN `tabSales Invoice` f ON f.name=i.parent
                    WHERE i.sales_order=%s AND f.docstatus=1 AND IFNULL(f.`{CHAMP}`,'')!='' LIMIT 1""", commande))


class PaymentEntryRemise(EmployeePaymentEntry):
    def validate_allocated_amount_with_latest_data(self):
        toutes, totaux = self.references, {}
        for r in toutes or []:
            if r.reference_doctype == "Sales Order":
                totaux[r.reference_name] = totaux.get(r.reference_name, 0) + flt(r.allocated_amount)
        gardees = {so for so, montant in totaux.items() if acceptee(so, montant)}
        if not gardees:
            return super().validate_allocated_amount_with_latest_data()
        self.references = [r for r in toutes if r.reference_doctype != "Sales Order" or r.reference_name not in gardees]
        try:
            super().validate_allocated_amount_with_latest_data()
        finally:
            self.references = toutes


class JournalEntryRemise(JournalEntry):
    def validate_orders(self):
        totaux = self.reference_totals
        self.reference_totals = {n: t for n, t in totaux.items()
                                 if self.reference_types[n] != "Sales Order" or not acceptee(n, t)}
        try:
            super().validate_orders()
        finally:
            self.reference_totals = totaux
