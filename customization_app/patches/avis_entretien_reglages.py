"""SMS d'avis après entretien (06/12/2026, avis_entretien) : ce que la prod doit poser au migrate.

- Les réglages de la section « Avis après entretien » de « Config Bons Reduction » reçoivent leurs valeurs décidées
  (`poser_defauts`) : SMS le lendemain, départ le 02/01/2027, clients « Fiable » seulement pour commencer, lien de la
  fiche Google, pas deux SMS au même client en moins de 12 mois, 20 clients par jour au plus.
- « Qui est prévenu d'un client pas content » : Wassim, Nejib et Salma (sa décision du 06/12/2026). La liste n'est posée
  que si elle est vide : un réglage déjà fait n'est jamais écrasé.

Ce patch n'envoie rien : les SMS d'avis restent retenus par leur date. Idempotent ; une ligne dit ce qui a été fait.
"""
import frappe

PREVENUS = ("Wassim Koubaa", "Nejib Koubaa", "Salma Ben Saïd")
CHAMP = "avis_alertes"


def execute():
	from customization_app import bons_reduction as B

	for doctype in ("config_bons_reduction_utilisateur", "config_bons_reduction", "avis_entretien"):
		frappe.reload_doc("customize_erpnext", "doctype", doctype)

	poses = B.poser_defauts()
	ajoutes = []
	if not frappe.db.count("Config Bons Reduction Utilisateur", {"parent": B.CONFIG, "parentfield": CHAMP}):
		utilisateurs = frappe.get_all("User", filters={"enabled": 1, "full_name": ["in", PREVENUS]}, pluck="name")
		for rang, utilisateur in enumerate(utilisateurs, start=1):
			# écrit ligne à ligne : enregistrer tout le réglage rejouerait ses contrôles pour trois noms à ajouter
			frappe.get_doc({"doctype": "Config Bons Reduction Utilisateur", "parent": B.CONFIG, "parenttype": B.CONFIG,
							"parentfield": CHAMP, "idx": rang, "utilisateur": utilisateur}).db_insert()
			ajoutes.append(utilisateur)
	frappe.clear_cache(doctype=B.CONFIG)
	print("SMS d'avis après entretien — %d réglage(s) posé(s) ; prévenus d'un client pas content : %s." % (
		len(poses), ", ".join(ajoutes) or "liste déjà réglée, laissée telle quelle"))
