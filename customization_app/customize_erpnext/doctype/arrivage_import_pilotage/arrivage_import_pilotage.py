"""Confirmation logistique distincte de la cotation LCI et des mouvements ERP."""
import frappe
from frappe import _
from frappe.model.document import Document

from customization_app.pilotage_import_sources import _manage, source_key, validate_tracking


class ArrivageImportPilotage(Document):
    def autoname(self):
        _manage()
        self.name = "AIP-" + source_key(self.source_list, self.source_line, self.container_no)

    def validate(self):
        validate_tracking(self)

    def on_trash(self):
        _manage()

    def before_rename(self, old, new, merge=False):
        _manage()
        frappe.throw(_("L'identité d'un arrivage import est fixe."))
