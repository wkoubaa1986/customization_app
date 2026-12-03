"""Règles de livraison : un seul réglage pour les commandes ERPNext et le site (customization_app.frais_livraison)."""

import frappe
from frappe.model.document import Document

# Ce que le site reçoit : un changement de l'un d'eux fait monter la version.
CHAMPS_ENVOYES = ("frais_normal", "seuil_reduction", "frais_reduit", "seuil_gratuite", "seuil_lourd_kg", "lourd_forfait",
                  "lourd_kg_inclus", "lourd_prix_kg_sup", "volumineux_forfait", "article_km", "article_livraison",
                  "liste_prix_site", "plafond_km", "texte_carte_site")


TEXTE_CARTE_MAX = 300


def _empreinte(doc) -> tuple:
	if not doc:
		return ()
	return (tuple(str(doc.get(c)) for c in CHAMPS_ENVOYES),
			tuple((v.gouvernorat, v.ville, v.secteur, v.km, str(v.ouverture_prevue or "")) for v in doc.get("villes") or []))


class ReglesLivraison(Document):
	def onload(self):
		self.poser_intervention()

	def validate(self):
		# Écrit par la calculatrice « Coût du km » seule (cout_km) : le formulaire, chargé avant, ne l'écrase pas.
		if self.meta.has_field("calcul_cout_km"):
			self.calcul_cout_km = frappe.db.get_single_value("Regles Livraison", "calcul_cout_km")
		self.verifier_texte_carte()
		self.synchroniser_villes()
		self.poser_intervention()
		if _empreinte(self) != _empreinte(self.get_doc_before_save()):
			self.version = (self.version or 0) + 1

	def verifier_texte_carte(self):
		"""Le site refuse le paquet entier au-delà de 300 caractères (sa validation, 03/12/2026) : refusé ici d'abord."""
		self.texte_carte_site = " ".join((self.get("texte_carte_site") or "").split())
		if len(self.texte_carte_site) > TEXTE_CARTE_MAX:
			frappe.throw(frappe._("« Phrase sous la carte du site » : {0} caractères au plus ({1} aujourd'hui).").format(
				TEXTE_CARTE_MAX, len(self.texte_carte_site)))

	def synchroniser_villes(self):
		"""La table des villes FAIT FOI pour les secteurs depuis le 03/12/2026 (sectorisation.table) : on n'y ajoute que
		les villes de la liste de départ (`sectorisation.VILLES_PAR_GOUVERNORAT`) qui manqueraient, avec leur secteur de
		départ. Un secteur changé à la main n'est jamais écrasé ; aucune ville n'est retirée. Les km restent."""
		from customization_app.sectorisation import VILLES_PAR_GOUVERNORAT

		presentes = {(v.gouvernorat, v.ville) for v in self.get("villes") or []}
		for g, villes in VILLES_PAR_GOUVERNORAT.items():
			for ville, secteur in villes.items():
				if (g, ville) not in presentes:
					self.append("villes", {"gouvernorat": g, "ville": ville, "secteur": secteur})
		for v in self.get("villes") or []:
			if v.km and not v.source:
				v.source = "Saisi à la main"

	def poser_intervention(self):
		from customization_app.zones_intervention import gouvernorats_partenaires, statut

		partenaires = gouvernorats_partenaires()
		for v in self.get("villes") or []:
			v.intervention = statut(v.secteur, v.gouvernorat, partenaires)

	def on_update(self):
		from customization_app import sectorisation

		sectorisation.vider_cache()
		self.resectoriser_adresses()
		if self.envoi_actif and not frappe.flags.in_patch and not frappe.flags.in_migrate:
			frappe.enqueue("customization_app.frais_livraison.envoyer_au_site", queue="short",
						   enqueue_after_commit=True, job_id="frais_livraison_envoi", deduplicate=True)

	def resectoriser_adresses(self):
		"""Une ville changée de secteur : ses adresses (Tunisie) suivent tout de suite. Les tâches déjà créées gardent
		leur secteur (il est copié de l'adresse à la création)."""
		avant = self.get_doc_before_save()
		if not avant:
			return
		anciens = {(v.gouvernorat, v.ville): v.secteur for v in avant.get("villes") or []}
		total = 0
		for v in self.get("villes") or []:
			ancien = anciens.get((v.gouvernorat, v.ville))
			if ancien is None or ancien == v.secteur or not v.secteur:
				continue
			frappe.db.sql(
				"""update `tabAddress` set custom_secteur = %(s)s
				   where country = 'Tunisia' and ifnull(custom_secteur, '') != %(s)s
				     and ((custom_state_s = %(g)s and custom_villes_s = %(v)s)
				          or (ifnull(custom_state_s, '') = '' and state = %(g)s and city = %(v)s))""",
				{"s": v.secteur, "g": v.gouvernorat, "v": v.ville})
			n = frappe.db.sql("select row_count()")[0][0]
			total += n or 0
			if not frappe.flags.in_patch:
				frappe.msgprint(frappe._("{0} ({1}) : {2} → {3}, {4} adresse(s) mises à jour.").format(
					v.ville, v.gouvernorat, ancien, v.secteur, n or 0), alert=True)
		return total
