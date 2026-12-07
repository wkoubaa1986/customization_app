"""Note donnée à la main par la direction sur un comportement d'un employé, pour un trimestre
(1 à 5). Elle entre dans la toile d'araignée (customization_app.comportements) à côté des mesures
automatiques, et tient lieu de mesure quand le système n'en a pas (assiduité, par exemple)."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint


class NoteComportement(Document):
    def validate(self):
        if not 1 <= cint(self.note) <= 5:
            frappe.throw(_("La note va de 1 à 5."))
