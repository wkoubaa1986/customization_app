import frappe
from frappe import _
from frappe.model.document import Document

from customization_app.pilotage_import_containers import container_name, validate_container
from customization_app.pilotage_import_sources import _manage


class ConteneurImportPilotage(Document):
    def autoname(self):
        _manage()
        self.name = container_name(self.source_list, self.container_no)

    def validate(self):
        validate_container(self)

    def on_trash(self):
        _manage()

    def before_rename(self, old, new, merge=False):
        _manage()
        frappe.throw(_("L’identité d’un suivi conteneur est fixe."))
