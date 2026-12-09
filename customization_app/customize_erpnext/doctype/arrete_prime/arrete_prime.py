import frappe
from frappe.model.document import Document


class ArretePrime(Document):
    def validate(self):
        from customization_app.arrete_prime import fin_periode
        fin_periode(self.annee, self.periode)
        action = getattr(frappe.local, "action_arrete_prime", None)
        if self.is_new():
            if action != "valider" or self.statut != "Validé":
                frappe.throw("Utilisez la validation depuis le module Primes.", frappe.PermissionError)
        else:
            old = self.get_doc_before_save()
            autorises = {"statut", "reouvert_le", "reouvert_par", "motif_reouverture", "modified", "modified_by"}
            if action != "reouvrir" or not old or old.statut != "Validé" or self.statut != "Réouvert":
                frappe.throw("Une validation conservée ne peut être modifiée directement.", frappe.PermissionError)
            for f in self.meta.fields:
                if f.fieldname not in autorises and self.get(f.fieldname) != old.get(f.fieldname):
                    frappe.throw("Le calcul validé et ses preuves doivent rester inchangés.", frappe.PermissionError)

    def on_trash(self):
        frappe.throw("Les validations de prime sont conservées dans l'historique.", frappe.PermissionError)
