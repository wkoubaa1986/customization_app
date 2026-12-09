import json

import frappe
from frappe.model.document import Document
from frappe.utils import cint


class DecisionPertePrime(Document):
    def validate(self):
        from customization_app.decision_perte_prime import CHOIX, _montant_fini, _verifier_droit, _verifier_montants_contexte
        _verifier_droit()
        if not self.is_new() or getattr(frappe.local, "action_decision_perte_prime", None) != "enregistrer":
            frappe.throw("Utilisez le bouton de décision du module Primes. L'historique ne peut pas être modifié.",
                         frappe.PermissionError)
        if self.decision not in CHOIX or not 2000 <= cint(self.annee) <= 2200:
            frappe.throw("Décision ou année invalide.")
        if self.decide_par != frappe.session.user or not self.decide_le:
            frappe.throw("L'auteur et la date sont fixés par le serveur.", frappe.PermissionError)
        try:
            contexte = json.loads(self.contexte_json or "")
        except (ValueError, TypeError):
            frappe.throw("Le contexte de décision doit être conservé.")
        if not isinstance(contexte, dict) or any(contexte.get(cle) != self.get(cle)
                                                for cle in ("employee", "commande", "source_empreinte")) \
                or cint(contexte.get("annee")) != cint(self.annee) \
                or contexte.get("empreinte") != self.demande_empreinte:
            frappe.throw("Le contexte conservé ne correspond pas à la décision.")
        _verifier_montants_contexte(contexte)
        choix = next((c for c in contexte.get("choix") or [] if c.get("code") == self.decision), None)
        if not choix or self.trimestre != contexte.get("trimestre") \
                or _montant_fini(self.deduction_montant, non_negatif=self.decision != "ht_moins_perte") != choix["deduction"] \
                or _montant_fini(self.base_annuelle_montant, non_negatif=True) != choix["base_annuelle"] \
                or _montant_fini(self.prime_cible_montant, non_negatif=True) != choix["prime_cible"]:
            frappe.throw("Les montants et le trimestre doivent correspondre à l'aperçu confirmé.")

    def on_trash(self):
        frappe.throw("Les décisions de perte sont conservées dans l'historique.", frappe.PermissionError)
