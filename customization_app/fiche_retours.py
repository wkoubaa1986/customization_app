"""Retours en lecture seule sur la fiche et dans l’historique d’un client."""
from collections import defaultdict
from itertools import groupby
from operator import itemgetter

import frappe

from customization_app import avoir_retour
from customization_app.avoir_client import RECEIVABLE_ACCOUNT
from customization_app.zones_magasin import _societe


def _verdict(parts):
	"""Un BL peut concerner plusieurs commandes. Garder ensemble les suites d’un même retour."""
	# Un ancien avoir lié au BL seul figure dans chacune de ses parts chez Stock.
	# L’afficher une fois, même si ce BL couvrait plusieurs commandes.
	communs = [a for a in parts[0]["avoirs"] if not a["commande"]] if len(parts) > 1 else []
	dette = sum(a.get("dette_diminuee", 0) for a in communs)
	doublons = {"dette_diminuee": dette, "avoir": sum(a["montant"] for a in communs) - dette}
	suites = []
	for champ, phrase in (
		("dette_diminuee", "Dette diminuée de {}"),
		("avoir", "Avoir de {}"),
		("a_regler", "À régler · {}"),
		("attend", "Attend l’encaissement · {}"),
	):
		total = sum(r[champ] for r in parts) - (len(parts) - 1) * doublons.get(champ, 0)
		if total > avoir_retour.TOLERANCE:
			suites.append(phrase.format(avoir_retour.montant_lisible(total) + " DT"))
	for r in parts:
		if r["etat"] == "Avant le suivi":
			suites.append("Avant le suivi · règlement inconnu")
		elif r["etat"] == "Rien à rendre":
			raison = r["raison"]
			if raison == "Commande non payée":
				raison = "non payée"
			suites.append(f"Rien à rendre ({raison})" if raison else "Rien à rendre")
	return " · ".join(dict.fromkeys(suites))


def _par_bl(retours):
	"""Le lecteur Stock donne les parts successives de chaque BL, du plus ancien au plus récent."""
	lignes = []
	for nom, groupe in groupby(retours, key=itemgetter("name")):
		parts = list(groupe)
		lignes.append({
			"name": nom,
			"date": parts[0]["date"],
			"commandes": [r["commande"] for r in parts if r["commande"]],
			"articles": ", ".join(r["articles"] for r in parts if r["articles"]),
			"rendu": round(sum(r["rendu"] for r in parts), 3),
			"verdict": _verdict(parts),
		})
	return lignes[::-1]


def _non_payes(client, retours):
	"""Part des retours sans contrepartie dans les totaux de get_customer_info.

	Le « payé » de Stock ne suffit pas ici. La fiche compte aussi les dettes, titres
	en portefeuille, pertes, remises et avoirs utilisés. Une dette remplacée par une
	écriture reste donc couverte. Plafonner une seule fois par commande, même sur
	plusieurs BL, sans déduire un avoir déjà accordé pour les articles rendus.
	"""
	rendus, factures = defaultdict(float), defaultdict(set)
	ttc = {}
	for r in retours:
		nom = r["commande"]
		if not nom or r["raison"] == "Reprise d’échange" or r["rendu"] <= r["deja"]:
			continue
		ttc[nom] = r["ttc_commande"]
		# Si le BL annule exactement le TTC de la vente impayée, le timbre revient
		# avec elle. Pour un retour partiel, seuls les articles sont déduits.
		integral = r["plafond"] == ttc[nom] and r["raison"] in ("Commande non payée", "Colis refusé")
		rendus[nom] += (ttc[nom] if integral else r["rendu"]) - r["deja"]
		for f in r["factures"]:
			factures[f["name"]].add(nom)
	if not rendus:
		return 0.0

	documents = set(ttc) | set(factures)
	pieces = frappe.db.sql("""
		SELECT r.reference_name AS document, COALESCE(NULLIF(pe.custom_source_sales_order, ''), so.name) AS origine,
		       CASE WHEN r.parent IS NULL THEN pe.paid_amount ELSE r.allocated_amount END AS montant
		FROM `tabPayment Entry` pe LEFT JOIN `tabPayment Entry Reference` r ON r.parent=pe.name
		LEFT JOIN `tabSales Order` so ON so.name=pe.reference_no AND so.customer=pe.party AND so.company=pe.company
		WHERE pe.docstatus=1 AND pe.party_type='Customer' AND pe.party=%(client)s
		  AND ((r.reference_doctype IN ('Sales Order', 'Sales Invoice') AND r.reference_name IN %(docs)s)
		       OR (r.parent IS NULL AND (pe.custom_source_sales_order IN %(docs)s OR so.name IN %(docs)s)))
		UNION ALL
		SELECT a.reference_name, je.custom_source_sales_order, a.credit_in_account_currency
		FROM `tabJournal Entry` je JOIN `tabJournal Entry Account` a ON a.parent=je.name
		WHERE je.docstatus=1 AND a.party_type='Customer' AND a.party=%(client)s
		  AND a.account=%(compte)s AND a.credit_in_account_currency>0
		  AND a.reference_type IN ('Sales Order', 'Sales Invoice') AND a.reference_name IN %(docs)s
	""", {"client": client, "docs": tuple(documents), "compte": RECEIVABLE_ACCOUNT}, as_dict=True)
	couverts, sans_origine = defaultdict(float), defaultdict(float)
	for p in pieces:
		montant = float(p.montant or 0)
		if p.document in ttc:
			couverts[p.document] += montant
		elif p.origine:
			couverts[p.origine] += montant
		else:
			sans_origine[p.document] += montant

	# Sans vente d’origine sur une facture groupée, ne déduire que la part
	# certainement impayée. Un règlement de 100 peut couvrir l’une ou l’autre
	# de deux ventes rendues de 100, mais il n’en couvre jamais 200.
	possibles, commun = defaultdict(float), 0.0
	for facture, montant in sans_origine.items():
		noms = factures[facture]
		if len(noms) == 1:
			couverts[next(iter(noms))] += montant
		else:
			commun += montant
			for nom in noms:
				possibles[nom] += montant
	# Deux minima, l’un par commande et l’autre sur le total, sans inventer
	# une répartition entre les ventes de la même facture.
	par_vente = ensemble = 0.0
	for nom, rendu in rendus.items():
		reste = max(0, ttc[nom] - couverts[nom])
		par_vente += min(rendu, max(0, reste - possibles[nom]))
		ensemble += min(rendu, reste)
	return round(max(par_vente, ensemble - commun), 3)


def lire(client, *, avec_ecart=False):
	if not isinstance(client, str) or not client.strip():
		raise frappe.PermissionError
	frappe.has_permission("Customer", "read", doc=client, throw=True)
	try:
		retours, _ = avoir_retour.lire_retours(_societe(), client=client)
		lignes = _par_bl(retours)
	except Exception:
		return {"retours": [], "indisponible": True}
	resultat = {"retours": lignes, "total": round(sum(r["rendu"] for r in lignes), 3)}
	if avec_ecart:
		try:
			resultat["non_payes"] = _non_payes(client, retours)
		except Exception:
			resultat["indisponible"] = True
	return resultat


@frappe.whitelist()
def pour_fiche(client: str):
	return lire(client, avec_ecart=True)
