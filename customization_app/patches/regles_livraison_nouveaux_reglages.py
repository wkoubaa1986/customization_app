"""Nouveaux réglages du 04/12/2026 ENREGISTRÉS dans « Regles Livraison » : lourds livrés par notre utilitaire (case,
gouvernorats) et clients pros (case, groupes, gouvernorats du forfait Grand Tunis, forfaits, prix du colis Aramex).

Un réglage unique (Single) déjà enregistré ne reçoit pas les valeurs par défaut de ses nouveaux champs : l'écran
montrait la case décochée et la liste vide (le calcul, lui, prenait les défauts du code), et un simple
« Enregistrer » sur l'écran aurait éteint la règle. On écrit donc les valeurs, seulement si elles n'y sont pas déjà
(une valeur posée à la main n'est jamais écrasée). Utilitaire : Grand Tunis + Nabeul et Bizerte ; pros : 20 DT + km
dans le Grand Tunis, 40 DT + km ailleurs, 10 DT le colis par Aramex — ses décisions du 04/12/2026.
"""
import frappe

REGLAGE = "Regles Livraison"
VALEURS = {
	"utilitaire_actif": 1, "utilitaire_gouvernorats": "Ariana\nBen Arous\nBizerte\nManouba\nNabeul\nTunis",
	"pro_actif": 1, "pro_groupes": "Compte Pro\nPro Grand Rayon\nQuincaillerie\nTechnicien",
	"pro_gouvernorats": "Ariana\nBen Arous\nManouba\nTunis",
	"pro_forfait_grand_tunis": 20, "pro_forfait_ailleurs": 40, "pro_prix_colis": 10,
}


def execute():
	if not frappe.db.exists("DocType", REGLAGE):
		return
	enregistre = frappe.db.get_singles_dict(REGLAGE)
	for champ, valeur in VALEURS.items():
		if enregistre.get(champ) in (None, ""):
			frappe.db.set_single_value(REGLAGE, champ, valeur)
	frappe.clear_document_cache(REGLAGE, REGLAGE)
