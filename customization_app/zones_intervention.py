"""Zones d'intervention (décision du 03/12/2026) : qui intervient où.

- secteur 1 à 9 (table des villes du réglage « Règles de livraison ») → nos techniciens, sans km ;
- gouvernorat couvert par un partenaire (Config Portail RDV, table « Partenaires par région ») → technicien partenaire,
  sans km ;
- ailleurs → livraison seulement (une installation y reste possible pour certaines machines, + km aller-retour :
  voir le réglage « Règles d'installation »).

Les fonctions du haut sont pures (sans site) : tests/test_installation_commande.py.
"""
from __future__ import annotations

HORS_SECTEUR = "Hors Secteur"
TECHNICIENS = "Nos techniciens"
PARTENAIRE = "Technicien partenaire"
LIVRAISON_SEULE = "Livraison seulement"
# Ce que reçoit le site (codes stables, le libellé reste celui d'ERPNext).
CODE_SITE = {TECHNICIENS: "team", PARTENAIRE: "partner", LIVRAISON_SEULE: "none"}


def statut(secteur: str | None, gouvernorat: str | None, partenaires: set) -> str:
	"""Le statut d'intervention d'une ville / d'une adresse. PURE."""
	if secteur and secteur != HORS_SECTEUR:
		return TECHNICIENS
	if gouvernorat and gouvernorat in (partenaires or set()):
		return PARTENAIRE
	return LIVRAISON_SEULE


def gouvernorats_partenaires() -> set:
	"""Les gouvernorats couverts par un partenaire du portail de rendez-vous (ligne avec un employé), en noms officiels."""
	import frappe

	from customization_app.sectorisation import gouvernorat_proche

	if not frappe.db.table_exists("Portail RDV Partenaire"):
		return set()
	out = set()
	for ligne in frappe.get_all("Portail RDV Partenaire", filters={"parent": "Config Portail RDV", "parenttype": "Config Portail RDV"},
								fields=["employe", "gouvernorats"]):
		if not ligne.employe:
			continue
		for g in (ligne.gouvernorats or "").split(","):
			if g.strip():
				out.add(gouvernorat_proche(g) or g.strip())
	return out


def delai_partenaire() -> int | None:
	"""Le délai (jours) du premier partenaire, pour l'affichage."""
	import frappe

	if not frappe.db.table_exists("Portail RDV Partenaire"):
		return None
	d = frappe.get_all("Portail RDV Partenaire", filters={"parent": "Config Portail RDV", "parenttype": "Config Portail RDV"},
					   fields=["delai_jours"], order_by="idx", limit=1)
	return int(d[0].delai_jours or 0) or None if d else None


def gouvernorat_adresse(a) -> str | None:
	return (a.get("custom_state_s") or a.get("state") or "").strip() or None if a else None


def zone_adresse(nom: str | None, partenaires: set | None = None) -> dict:
	"""{statut, secteur, gouvernorat} d'une adresse ; statut « Livraison seulement » sans adresse."""
	import frappe

	if not nom:
		return {"statut": LIVRAISON_SEULE, "secteur": None, "gouvernorat": None}
	a = frappe.db.get_value("Address", nom, ["custom_secteur", "custom_state_s", "state"], as_dict=True)
	if not a:
		return {"statut": LIVRAISON_SEULE, "secteur": None, "gouvernorat": None}
	g = gouvernorat_adresse(a)
	p = gouvernorats_partenaires() if partenaires is None else partenaires
	return {"statut": statut(a.custom_secteur, g, p), "secteur": a.custom_secteur, "gouvernorat": g}


def zone_ville(gouvernorat: str | None, ville: str | None, partenaires: set | None = None) -> dict:
	"""{statut, secteur, gouvernorat} d'une ville de la table du réglage « Règles de livraison » (elle fait foi pour les
	secteurs) : le chiffrage d'un devis ou d'une commande sans adresse (calculatrice_services, 04/12/2026)."""
	import frappe

	from customization_app.sectorisation import normaliser_nom

	if not (gouvernorat and ville):
		return {"statut": LIVRAISON_SEULE, "secteur": None, "gouvernorat": None}
	g, v = normaliser_nom(gouvernorat), normaliser_nom(ville)
	secteur = next((x.secteur for x in frappe.get_all(
		"Regle Livraison Ville", filters={"parent": "Regles Livraison", "parenttype": "Regles Livraison"},
		fields=["gouvernorat", "ville", "secteur"])
		if normaliser_nom(x.gouvernorat) == g and normaliser_nom(x.ville) == v), None)
	p = gouvernorats_partenaires() if partenaires is None else partenaires
	return {"statut": statut(secteur, gouvernorat, p), "secteur": secteur, "gouvernorat": gouvernorat}
