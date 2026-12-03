"""Règles d'installation (03/12/2026) : quelle main d'œuvre pour quelles machines, où, et comment se combinent plusieurs
machines. Le calcul : customization_app.installation_commande."""

import frappe
from frappe.model.document import Document


class ReglesInstallation(Document):
	def validate(self):
		from customization_app.installation_commande import AUTRES, cle_combinaison

		codes = set()
		for m in self.get("machines") or []:
			m.code = (m.code or "").strip().upper()
			if m.code in codes:
				frappe.throw(frappe._("Code machine en double : {0}").format(m.code))
			codes.add(m.code)
		vues = set()
		for c in self.get("combinaisons") or []:
			cle = cle_combinaison(c.codes)
			inconnus = [x for x in cle if x not in codes and x != AUTRES]
			if len(cle) < 2 or inconnus:
				frappe.throw(frappe._("Combinaison « {0} » : au moins deux codes de la table des machines{1}.").format(
					c.codes, (" (inconnu : " + ", ".join(inconnus) + ")") if inconnus else ""))
			if cle in vues:
				frappe.throw(frappe._("Combinaison en double : {0}").format(c.codes))
			vues.add(cle)
			c.codes = " + ".join(cle)

	def on_update(self):
		if frappe.db.get_single_value("Regles Livraison", "envoi_actif") and not frappe.flags.in_patch and not frappe.flags.in_migrate:
			frappe.enqueue("customization_app.frais_livraison.envoyer_au_site", queue="short",
						   enqueue_after_commit=True, job_id="frais_livraison_envoi", deduplicate=True)
