import frappe
from frappe.model.document import Document


class CentreInformation(Document):
    def validate(self):
        services = set()
        for contact in self.contacts:
            service = (contact.service or "").strip().casefold()
            if service in services:
                frappe.throw("Chaque service doit apparaître une seule fois dans les contacts.")
            services.add(service)
        for retour in self.retours:
            champ = {"Tout": None, "Article": "article", "Groupe d’articles": "groupe"}.get(retour.portee)
            for cible in ("article", "groupe"):
                if cible != champ:
                    retour.set(cible, None)
                elif not retour.get(cible):
                    frappe.throw("Précisez la cible de la règle de retour.")
