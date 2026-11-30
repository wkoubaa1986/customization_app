import math

import frappe
from frappe.model.document import Document
from frappe.utils import cint, flt


class AssistantPilotageReglages(Document):
    def validate(self):
        self.model = "gpt-6-luna"
        budget = flt(self.monthly_budget_usd)
        if not math.isfinite(budget) or budget < 0.01 or budget > 100:
            frappe.throw("Le plafond mensuel doit être compris entre 0,01 et 100 USD.")
        if not 1 <= cint(self.hourly_limit) <= 200:
            frappe.throw("La limite horaire doit être comprise entre 1 et 200 questions.")
        if not 1 <= cint(self.daily_limit) <= 1000:
            frappe.throw("La limite journalière doit être comprise entre 1 et 1 000 questions.")
