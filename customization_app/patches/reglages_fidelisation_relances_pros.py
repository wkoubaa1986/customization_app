"""Réglages de la fidélisation et des relances des pros, posés en prod au premier migrate (05/12/2026).

Un champ ajouté à un réglage n'a pas de valeur en base tant que sa fiche n'a pas été enregistrée : l'écran l'affiche à
0, et le premier « Enregistrer » ferait de ce 0 la règle. Ce patch écrit donc les valeurs DÉCIDÉES (les défauts du
code) pour tout champ qui n'a pas encore de valeur — il n'écrase JAMAIS un réglage déjà fait.

« Config Bons Reduction » (bons_reduction.DEFAUTS) :
- envois automatiques à partir du 02/01/2027 ; « Offrir un bon » à la main ouvert tout de suite ;
- 3e SMS de relance d'entretien : ÉTEINT (il s'allume dans le réglage) ;
- bon de fidélité : 10 DT, 8 mois, clients « Fiable », Grand Tunis (Ariana, Ben Arous, Manouba, Tunis) ;
- offre du site des clients hors secteur : 10 %, 30 jours, 20 clients par jour ;
- campagne « jamais commandé » : 5 %, 30 jours, 100 clients par jour, nouveau code au plus tôt après 6 mois —
  PAS LANCÉE : elle ne part que par le bouton de la page « Bilan des bons ».
« Config Relances Pros » (relances_pro.DEFAUTS) :
- envois à partir du 02/01/2027, 30 jours entre deux messages, 20 par jour, les quatre groupes pros ;
- palier de ristourne (à 25 % près) et retard (30 jours au moins) sans remise ; jamais acheté et perdu : code de 5 %,
  30 jours, pas deux fois en moins de 6 mois.
Les textes des SMS restent ceux du code tant que « Config Modeles SMS » ne les remplace pas.

Idempotent ; une ligne dit ce qui a été posé.
"""
import frappe


def execute():
	from customization_app import bons_reduction, relances_pro

	bons = bons_reduction.poser_defauts()
	pros = relances_pro.poser_defauts()
	frappe.clear_cache(doctype=bons_reduction.CONFIG)
	frappe.clear_cache(doctype=relances_pro.CONFIG)
	cfg, cfg_pros = bons_reduction.reglages(), relances_pro.reglages()
	print("Réglages posés — bons : %d champ(s), relances pros : %d champ(s). Envois automatiques à partir du %s (bons) et du "
		  "%s (pros) ; campagne « jamais commandé » %s." % (
			  len(bons), len(pros), cfg.get("date_debut"), cfg_pros.get("date_debut"),
			  "lancée le %s" % cfg.get("campagne_lancee_le") if cfg.get("campagne_lancee_le") else "non lancée"))
