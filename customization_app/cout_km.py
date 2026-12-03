"""Calculatrice « Coût du km » (page cout-du-km, onglet « Relances, partenaires et réglages », 03/12/2026).

Le coût réel d'un km de la voiture : amortissement, intérêts du crédit, carburant, entretien, assurance (et, si on le
veut, le temps du technicien au volant), comparé au prix facturé (article F-km, « Vente standard »). Une estimation :
le prix du km reste celui de l'article (sa décision du 03/12/2026 : 0,320 DT). Le calcul se fait à l'écran ; ici, les
valeurs saisies (gardées dans le réglage « Règles de livraison ») et les distances des villes.
"""
from __future__ import annotations

import json

import frappe
from frappe import _

REGLAGE = "Regles Livraison"
CHAMP = "calcul_cout_km"
ROLES = {"Relances", "System Manager"}
CLES = ("prix", "apport", "taux", "duree", "garde", "revente", "kman", "conso", "carbu", "litre", "entretien",
		"assurance", "salaire", "heures", "vitesse")


def _verifier():
	if not ROLES & set(frappe.get_roles()):
		frappe.throw(_("Réservé à l’onglet « Relances, partenaires et réglages »."), frappe.PermissionError)


def nettoyer(valeurs) -> dict:
	"""PURE. Garde les clés connues, en texte court."""
	if isinstance(valeurs, str):
		try:
			valeurs = json.loads(valeurs or "{}")
		except ValueError:
			valeurs = {}
	if not isinstance(valeurs, dict):
		return {}
	return {k: str(valeurs[k])[:20] for k in CLES if k in valeurs and valeurs[k] is not None}


@frappe.whitelist()
def donnees() -> dict:
	_verifier()
	from customization_app.frais_livraison import prix_article, regles

	r = regles()
	villes = frappe.db.sql(
		"""select gouvernorat g, ville v, km, secteur s from `tabRegle Livraison Ville`
		   where parent = %s and parenttype = %s and ifnull(km, 0) > 0 order by idx""", (REGLAGE, REGLAGE), as_dict=True)
	if frappe.get_meta(REGLAGE).has_field(CHAMP):
		enregistre = nettoyer(frappe.db.get_single_value(REGLAGE, CHAMP) or "{}")
	else:
		enregistre = {}
	return {"prix_km": prix_article(r["article_km"], r["liste_prix_site"]), "article_km": r["article_km"],
			"liste": r["liste_prix_site"], "plafond": float(r.get("plafond_km") or 0), "villes": villes,
			"valeurs": enregistre}


@frappe.whitelist(methods=["POST"])
def enregistrer(valeurs) -> dict:
	_verifier()
	v = nettoyer(valeurs)
	frappe.db.set_single_value(REGLAGE, CHAMP, json.dumps(v, ensure_ascii=False), update_modified=False)
	return {"ok": True}
