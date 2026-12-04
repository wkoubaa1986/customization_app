"""Frais de livraison : UNE règle, réglée dans ERPNext (« Regles Livraison »), appliquée aux commandes saisies dans
ERPNext ET envoyée au site WooCommerce, qui l'applique à son panier (ses décisions du 03/12/2026 : ERPNext est la seule
source de vérité, le site ne fait que refléter).

LA RÈGLE — priorité volumineux > lourd > normal :
  1. Volumineux (au moins un article « Is Volumineux ») : forfait (40 DT) + km × prix de l'article des km (F-km,
     0,320 DT), une fois par commande. Km = aller simple du Magasin à l'adresse de livraison, arrondis au km.
  2. Lourd (pas de volumineux ; au moins un article de poids SEO ≥ 15 kg) : PAR UNITÉ lourde, 10 DT pour les 10
     premiers kg + 0,5 DT par kg au-delà. Les autres articles ne paient rien ; ni réduction ni gratuité.
     Livré par notre utilitaire (sa règle du 04/12/2026 : gouvernorats du réglage, Grand Tunis + Nabeul et Bizerte par défaut, dans la zone
     de nos techniciens) : le tarif des volumineux (forfait + km × prix du km) s'il est MOINS CHER — cas
     « lourd_utilitaire », mêmes lignes que le volumineux (Liv + F-km) ; sinon le tarif lourd, sans rien dire.
  3. Normal : moins de 150 DT → 10 DT ; de 150 à moins de 300 → 5 DT ; à partir de 300 → gratuite. Seuils comparés au
     total TTC des articles, livraison exclue, hors majoration carte (le prix « de base » de chaque ligne).
Tous les montants sont dans le réglage. L'installation (50 DT, site seulement) est gardée telle quelle pour l'instant.

COMMANDE ET DEVIS ERPNEXT (hook `before_validate`, à l'ENREGISTREMENT d'un brouillon — jamais à la validation : l'employé
voit le montant avant de valider ; le devis suit le même calcul depuis le 04/12/2026, et la calculatrice sous le tableau des
articles le montre EN DIRECT, sans enregistrer — `doc.flags.apercu_services`, calculatrice_services) :
  - seulement une commande LIVRÉE : termes « Livraison Aramex », « Livraison par notre équipe » cochée, ou une ligne
    de l'article de livraison (Liv) déjà présente. Une commande du site (woocommerce_id) garde le calcul du site ;
  - la ligne Liv porte le montant (posé comme la marge minimale : remise ou marge sur le prix de liste, qu'ERPNext ne
    défait pas) ; pour un volumineux, le forfait sur Liv et une ligne F-km de « km » unités ;
  - le calcul ne touche QU'À la ligne Liv et aux lignes F-km qu'il a posées lui-même (`custom_ligne_livraison_auto`) :
    F-km sert aussi à facturer le déplacement d'une installation (650 km, 450 km…), une telle ligne n'est jamais
    modifiée ni retirée ; sur un volumineux, des km saisis à la main sont gardés ;
  - « Livraison calculée automatiquement » décochée (l'écran la décoche quand on retape le prix de la livraison) :
    le montant saisi est gardé, le calcul reste affiché pour comparaison.

DISTANCE d'une commande : l'adresse de livraison localisée de façon sûre (Fiable / Validée, ou lien Google Maps)
mesurée par Google (Routes API, sans trafic, cache 30 jours, plafond du jour partagé avec les tournées) ; à défaut les
km de sa VILLE (table du réglage) ; à défaut, rien : les km se saisissent à la main.

SITE : le réglage, la table des villes (secteur + km) et les secteurs partent au site (POST /wp-json/aqua/v1/
delivery-config, clé WooCommerce du serveur) à chaque enregistrement et chaque nuit — seulement si l'envoi est coché
ET la synchro du serveur WooCommerce active (la copie de dev l'a toujours éteinte : elle ne touche jamais la boutique).
Essai depuis la copie de dev : site_config « aqua_site_essai » {url, key, secret} vise la STAGING seule (jamais un
serveur WooCommerce : activer sa synchro importerait les commandes de la staging) ; une adresse de boutique réelle est
refusée. « Livraison avec Installation » (50 DT) ne part plus : l'installation se réserve après l'achat (portail /rdv).

Les fonctions du haut sont pures (sans base ni `flt`, qui vaut 0 hors site) : tests/test_frais_livraison.py.
"""
from __future__ import annotations

import hashlib
import math

import frappe
from frappe import _

REGLAGE = "Regles Livraison"
TERMES_ARAMEX = "Livraison Aramex"
# Les termes de la livraison par notre équipe : notre livreur encaisse (comme le portail, portail_rdv_installation).
TERMES_EQUIPE = "A la livraison"
CHAMP_LIGNE = "custom_ligne_livraison_auto"
# Nombre de colis d'une commande pro livrée par Aramex (saisi dans la calculatrice ; repris par le bordereau Aramex).
CHAMP_COLIS = "custom_nombre_colis"
# Les documents calculés (le devis depuis le 04/12/2026) et la ville choisie quand le document n'a pas d'adresse.
DOCTYPES = ("Sales Order", "Quotation")
CHAMP_GOUVERNORAT, CHAMP_VILLE = "custom_chiffrage_gouvernorat", "custom_chiffrage_ville"
URL_ROUTES = "https://routes.googleapis.com/directions/v2:computeRoutes"
CACHE_KM = "frais_livraison:km:"
CACHE_KM_SECONDES = 30 * 24 * 3600
CHEMIN_SITE = "/wp-json/aqua/v1/delivery-config"
DEFAUTS = {
	"actif_commandes": 1,
	"article_livraison": "Liv",
	"article_km": "F-km",
	"liste_prix_site": "Vente standard",
	"frais_normal": 10.0,
	"seuil_reduction": 150.0,
	"frais_reduit": 5.0,
	"seuil_gratuite": 300.0,
	"seuil_lourd_kg": 15.0,
	"lourd_forfait": 10.0,
	"lourd_kg_inclus": 10.0,
	"lourd_prix_kg_sup": 0.5,
	"volumineux_forfait": 40.0,
	"installation_montant": 50.0,
	"plafond_km": 500.0,
	"utilitaire_actif": 1,
	"utilitaire_gouvernorats": "Ariana\nBen Arous\nBizerte\nManouba\nNabeul\nTunis",
	# Clients pros (sa règle du 04/12/2026), commandes et devis ERPNext seulement.
	"pro_actif": 1,
	"pro_groupes": "Compte Pro\nPro Grand Rayon\nQuincaillerie\nTechnicien",
	"pro_gouvernorats": "Ariana\nBen Arous\nManouba\nTunis",
	"pro_forfait_grand_tunis": 20.0,
	"pro_forfait_ailleurs": 40.0,
	"pro_prix_colis": 10.0,
}
# Les cas qui posent une ligne de km (F-km) à côté de la ligne Livraison.
AVEC_KM = ("volumineux", "lourd_utilitaire", "pro_equipe")


# ── Calcul (pur) ─────────────────────────────────────────────────────────────

def _r(v) -> float:
	return round(float(v or 0) + 0.0, 3)


def _dt(v) -> str:
	"""59.84 → « 59,840 » (affichage tunisien, millimes)."""
	return ("%.3f" % _r(v)).replace(".", ",")


def _kg(v) -> str:
	v = float(v or 0)
	return ("%d" % v) if v == int(v) else ("%.1f" % v).replace(".", ",")


def forcer_https(url: str) -> str:
	"""http:// → https:// sauf sur le poste de dev (localhost, *.localhost, 127.0.0.1). PURE."""
	from urllib.parse import urlsplit, urlunsplit

	p = urlsplit(url or "")
	hote = (p.hostname or "").lower()
	if p.scheme == "http" and hote and hote not in ("localhost", "127.0.0.1") and not hote.endswith(".localhost"):
		p = p._replace(scheme="https")
	return urlunsplit(p)


def url_publique(chemin: str) -> str:
	"""Adresse d'une page d'ERPNext donnée au site. Derrière le proxy de la prod, get_url() rend http:// (en requête comme
	en tâche de nuit) : le lien de rendez-vous, qui porte la clé de commande, ferait son premier passage en clair
	(signalé par la session du site le 03/12/2026, 23:50 UTC)."""
	return forcer_https(frappe.utils.get_url(chemin))


def arrondir_km(km) -> int | None:
	"""Km facturés : au km le plus proche (62,4 → 62 ; 62,5 → 63). None reste None."""
	return None if km is None else int(math.floor(float(km) + 0.5))


def km_factures(km, prix_km: float, plafond: float):
	"""Les km facturés : `km`, réduits pour que km × prix ne dépasse jamais `plafond` (DT ; 0 = sans plafond). Sa règle
	du 03/12/2026 : frais km plafonnés à 500 DT (livraison volumineux et installation hors zone). PURE."""
	if km is None:
		return None
	plafond, prix_km = _r(plafond), _r(prix_km)
	if plafond > 0 and prix_km > 0 and km * prix_km > plafond:
		return round(plafond / prix_km, 3)
	return km


def gouvernorats_utilitaire(r: dict) -> set:
	"""Les gouvernorats livrés par notre utilitaire (réglage, un par ligne), noms rapprochés. Vide si la règle est
	décochée. PURE."""
	from customization_app.sectorisation import normaliser_nom

	if not int(r.get("utilitaire_actif") or 0):
		return set()
	return {normaliser_nom(x) for x in (r.get("utilitaire_gouvernorats") or "").splitlines() if x.strip()}


def arrondir_dinar(v) -> float:
	"""Au dinar SUPÉRIEUR (sa règle du 04/12/2026) : 40,640 → 41 ; 17,500 → 18 ; 41,000 reste 41. PURE."""
	return float(math.ceil(_r(v) - 0.0005))


def calculer(articles: list, r: dict, km=None, prix_km: float = 0.0, utilitaire: bool = False, pro: dict | None = None) -> dict:
	"""Les frais d'une commande, ARRONDIS AU DINAR SUPÉRIEUR (sa règle du 04/12/2026), quel que soit le cas. PURE.

	Le choix lourd / utilitaire se fait sur les montants exacts ; seul le montant retenu est arrondi. L'écart va sur
	la ligne Livraison (`liv`) : les km gardent leur quantité et leur prix. Voir `_calculer_exact` pour les paramètres.
	→ comme `_calculer_exact`, plus `exact` (le montant avant l'arrondi) quand l'arrondi l'a changé."""
	c = _calculer_pro_exact(articles, r, pro, km=km, prix_km=prix_km) if pro else \
		_calculer_exact(articles, r, km=km, prix_km=prix_km, utilitaire=utilitaire)
	total = _r(c["total"])
	haut = arrondir_dinar(total)
	if haut - total > 0.0005:
		c = {**c, "liv": _r(c["liv"] + haut - total), "total": haut, "exact": total,
			 "detail": c["detail"] + " " + _("→ arrondi au dinar supérieur : {0} DT").format(_dt(haut))}
	return c


def _calculer_exact(articles: list, r: dict, km=None, prix_km: float = 0.0, utilitaire: bool = False) -> dict:
	"""Les frais d'une commande, au millime. PURE.

	`articles` : [{code, nom, qte, montant (TTC de base), poids (kg), volumineux}] — livraison et km exclus.
	`r` : le réglage (voir DEFAUTS). `km` : distance aller simple (None = inconnue). `prix_km` : prix d'un km.
	`utilitaire` : le lieu est livré par notre utilitaire (une commande lourde y paie le tarif des volumineux s'il est
	moins cher).
	→ {cas, liv (montant de la ligne Livraison), km (facturés ou None), prix_km, total, detail, ...}."""
	articles = [a for a in articles if float(a.get("qte") or 0) > 0]
	volumineux = [a for a in articles if a.get("volumineux")]
	if volumineux:
		forfait, km_f, prix_km = _r(r["volumineux_forfait"]), arrondir_km(km), _r(prix_km)
		km_fact = km_factures(km_f, prix_km, r.get("plafond_km") or 0)
		total = _r(forfait + (km_fact or 0) * prix_km)
		noms = ", ".join(a.get("nom") or a["code"] for a in volumineux[:3]) + ("…" if len(volumineux) > 3 else "")
		if km_f is None:
			detail = _("Volumineux ({0}) : {1} DT + km à saisir (distance introuvable : ajoutez une ligne {2} avec les km)"
					   ).format(noms, _dt(forfait), r["article_km"])
		elif km_fact != km_f:
			detail = _("Volumineux ({0}) : {1} DT + {2} km × {3} DT plafonnés à {4} DT ({5} km facturés) = {6} DT").format(
				noms, _dt(forfait), km_f, _dt(prix_km), _dt(r["plafond_km"]), ("%g" % km_fact).replace(".", ","),
				_dt(total))
		else:
			detail = _("Volumineux ({0}) : {1} DT + {2} km × {3} = {4} DT").format(
				noms, _dt(forfait), km_f, _dt(prix_km), _dt(total))
		return {"cas": "volumineux", "liv": forfait, "km": km_fact, "km_reels": km_f, "prix_km": prix_km, "total": total,
				"detail": detail}

	seuil = float(r["seuil_lourd_kg"] or 0)
	lourds = [a for a in articles if seuil > 0 and float(a.get("poids") or 0) >= seuil]
	if lourds:
		parts, total = [], 0.0
		for a in lourds:
			poids, qte = float(a["poids"]), float(a["qte"])
			unite = _r(float(r["lourd_forfait"]) + max(0.0, poids - float(r["lourd_kg_inclus"])) * float(r["lourd_prix_kg_sup"]))
			total += unite * qte
			parts.append(_("{0} × {1} ({2} kg) à {3}").format(_kg(qte), a.get("nom") or a["code"], _kg(poids), _dt(unite)))
		total = _r(total)
		detail = _("Lourd : {0} = {1} DT (les autres articles ne paient pas)").format(" + ".join(parts), _dt(total))
		if utilitaire and km is not None and _r(prix_km) > 0:
			forfait, km_f, prix_km = _r(r["volumineux_forfait"]), arrondir_km(km), _r(prix_km)
			km_fact = km_factures(km_f, prix_km, r.get("plafond_km") or 0)
			van = _r(forfait + km_fact * prix_km)
			if van < total - 0.0005:
				detail = _("Lourd : {0} = {1} DT → livré par notre utilitaire, moins cher : {2} DT + {3} km × {4} = {5} DT"
						   ).format(" + ".join(parts), _dt(total), _dt(forfait), ("%g" % km_fact).replace(".", ","),
									_dt(prix_km), _dt(van))
				return {"cas": "lourd_utilitaire", "liv": forfait, "km": km_fact, "km_reels": km_f, "prix_km": prix_km,
						"total": van, "detail": detail, "lourd": total}
		return {"cas": "lourd", "liv": total, "km": None, "prix_km": 0.0, "total": total, "detail": detail}

	base = _r(sum(float(a.get("montant") or 0) for a in articles))
	if base >= float(r["seuil_gratuite"]):
		liv, regle = 0.0, _("gratuite à partir de {0} DT").format(_dt(r["seuil_gratuite"]))
	elif base >= float(r["seuil_reduction"]):
		liv, regle = _r(r["frais_reduit"]), _("de {0} à {1} DT").format(_dt(r["seuil_reduction"]), _dt(r["seuil_gratuite"]))
	else:
		liv, regle = _r(r["frais_normal"]), _("moins de {0} DT").format(_dt(r["seuil_reduction"]))
	detail = _("Articles {0} DT TTC : livraison {1} DT ({2})").format(_dt(base), _dt(liv), regle)
	return {"cas": "normal", "liv": liv, "km": None, "prix_km": 0.0, "total": liv, "detail": detail, "base": base}


def _calculer_pro_exact(articles: list, r: dict, pro: dict, km=None, prix_km: float = 0.0) -> dict:
	"""Les frais d'un client PRO (sa règle du 04/12/2026), au millime. PURE.

	`pro` : {groupe, aramex (termes « Livraison Aramex »), colis (nombre saisi, 1 par défaut), grand_tunis (gouvernorat
	du forfait Grand Tunis), equipe_possible (lieu où notre utilitaire livre)}.
	- livrée par notre équipe : forfait (Grand Tunis / ailleurs) + km aller × prix du km, quel que soit le contenu ;
	- par Aramex : un volumineux → notre équipe ; un article lourd → tarif lourd, ou notre équipe si elle coûte moins
	  cher là où notre utilitaire livre ; sinon colis × prix du colis, sans réduction selon le montant.
	`bascule` : Aramex remplacé par notre équipe (les termes passent à « A la livraison », voir marquer_livraison_equipe)."""
	articles = [a for a in articles if float(a.get("qte") or 0) > 0]
	qui = _("Client pro ({0})").format(pro.get("groupe") or "")
	forfait = _r(r["pro_forfait_grand_tunis"] if pro.get("grand_tunis") else r["pro_forfait_ailleurs"])
	ou = _("Grand Tunis") if pro.get("grand_tunis") else _("hors Grand Tunis")

	def equipe(raison=None):
		km_f, p = arrondir_km(km), _r(prix_km)
		tete = qui + (", " + raison if raison else "") + ", " + _("livrée par notre équipe ({0})").format(ou)
		if km_f is None or p <= 0:
			return {"cas": "pro_equipe", "liv": forfait, "km": None, "km_reels": None, "prix_km": p, "total": forfait,
					"detail": tete + " : " + _("{0} DT + km à saisir (distance introuvable : ajoutez une ligne {1} avec "
											   "les km)").format(_dt(forfait), r["article_km"])}
		km_fact = km_factures(km_f, p, r.get("plafond_km") or 0)
		total = _r(forfait + km_fact * p)
		return {"cas": "pro_equipe", "liv": forfait, "km": km_fact, "km_reels": km_f, "prix_km": p, "total": total,
				"detail": tete + " : " + _("{0} DT + {1} km × {2} = {3} DT").format(
					_dt(forfait), ("%g" % km_fact).replace(".", ","), _dt(p), _dt(total))}

	if not pro.get("aramex"):
		return equipe()
	if any(a.get("volumineux") for a in articles):
		return {**equipe(_("volumineux : pas par Aramex")), "bascule": True}
	seuil = float(r["seuil_lourd_kg"] or 0)
	lourds = [a for a in articles if seuil > 0 and float(a.get("poids") or 0) >= seuil]
	if lourds:
		c = _calculer_exact(lourds, r)
		lourd = {**c, "detail": qui + _(", Aramex : ") + c["detail"]}
		if pro.get("equipe_possible") and km is not None and _r(prix_km) > 0:
			e = equipe(_("lourd : moins cher que par Aramex ({0} DT)").format(_dt(c["total"])))
			if e["total"] < c["total"] - 0.0005:
				return {**e, "bascule": True, "lourd": c["total"]}
		return lourd
	n = max(1, int(float(pro.get("colis") or 0)))
	total = _r(n * float(r["pro_prix_colis"]))
	return {"cas": "pro_colis", "liv": total, "km": None, "prix_km": 0.0, "total": total, "colis": n,
			"detail": _("{0}, Aramex : {1} colis × {2} DT = {3} DT (pas de réduction selon le montant : sa remise est "
						"dans ses prix)").format(qui, n, _dt(r["pro_prix_colis"]), _dt(total))}


def marquer_livraison_equipe(doc, apercu: bool = False) -> str | None:
	"""Le tarif de notre utilitaire est retenu : c'est NOTRE équipe qui livre, pas Aramex (sa décision du 04/12/2026).

	- la case « Livraison par notre équipe » est cochée (commande seulement) : badge « 🚚 livraison équipe » dans
	  « Commandes à traiter », créneau de livraison réservable sur le portail de rendez-vous ;
	- des termes « Livraison Aramex » passent à « A la livraison » (notre livreur encaisse ; un bordereau Aramex n'est
	  créé que sous les termes Aramex), avec un avertissement. L'échéancier repart du modèle « A la livraison ».
	En aperçu (calculatrice), les termes ne sont pas touchés : l'écran les change lui-même, par le champ, pour que
	l'échéancier et le bloc de paiement suivent comme à la main.
	→ l'avertissement quand les termes passent (ou sont à passer) à « A la livraison », sinon None."""
	if doc.meta.has_field("custom_livraison_equipe") and not int(doc.get("custom_livraison_equipe") or 0):
		doc.custom_livraison_equipe = 1
	if doc.get("payment_terms_template") != TERMES_ARAMEX or not frappe.db.exists("Payment Terms Template", TERMES_EQUIPE):
		return None
	message = _("Livrée par notre utilitaire, pas par Aramex : les termes « {0} » passent à « {1} » (notre livreur "
				"encaisse). Ne créez pas de bordereau Aramex pour cette commande.").format(TERMES_ARAMEX, TERMES_EQUIPE)
	if apercu:
		return message
	doc.payment_terms_template = TERMES_EQUIPE
	doc.payment_schedule = []
	doc.run_method("set_payment_schedule")
	return message


def est_livree(termes, equipe, codes, article_livraison) -> bool:
	"""Une commande à livrer : termes Aramex, livraison par notre équipe, ou ligne de livraison déjà posée. PURE."""
	return termes == TERMES_ARAMEX or bool(equipe) or article_livraison in set(codes or [])


# ── Réglage ──────────────────────────────────────────────────────────────────

def regles() -> dict:
	"""Le réglage tel qu'enregistré, chaque valeur absente remplacée par son défaut."""
	enregistre = frappe.db.get_singles_dict(REGLAGE, cast=True) if frappe.db.exists("DocType", REGLAGE) else {}
	r = dict(DEFAUTS)
	for k in DEFAUTS:
		v = enregistre.get(k)
		if v is not None and v != "":
			r[k] = v
	return r


def depot() -> tuple:
	from customization_app.tournee_optimisation import CONFIG, DEPOT_DEFAUT
	lat = frappe.db.get_single_value(CONFIG, "depot_latitude")
	lng = frappe.db.get_single_value(CONFIG, "depot_longitude")
	return (float(lat), float(lng)) if lat and lng else DEPOT_DEFAUT


def prix_article(code: str, liste: str | None) -> float:
	if not (code and liste):
		return 0.0
	return float(frappe.db.get_value("Item Price", {"item_code": code, "price_list": liste, "selling": 1},
									 "price_list_rate") or 0)


# ── Distances ────────────────────────────────────────────────────────────────

def distance_google(origine: tuple, destination, compter: bool = True) -> dict:
	"""Trajet routier (Google Routes, sans trafic : tarif « Essentials »). `destination` : (lat, lng) ou un texte
	(« Ariana ville, Ariana, Tunisie »). → {km (0,1), fin (lat, lng) ou None}. Cache 30 jours.
	`compter` : l'appel compte dans le plafond du jour des tournées (LimiteAtteinte au-delà)."""
	import requests

	from customization_app import tournee_google

	cible = destination if isinstance(destination, str) else "%.5f,%.5f" % tuple(destination)
	k = CACHE_KM + hashlib.sha1(("%.5f,%.5f>%s" % (origine[0], origine[1], cible)).encode()).hexdigest()
	deja = frappe.cache().get_value(k, expires=True)
	if deja:
		return deja
	cle = tournee_google.cle()
	if not cle:
		raise frappe.ValidationError(_("Clé Google non réglée (Config Optimisation Tournees)."))
	if compter:
		tournee_google._compter()
	dest = {"address": destination} if isinstance(destination, str) else \
		{"location": {"latLng": {"latitude": destination[0], "longitude": destination[1]}}}
	corps = {"origin": {"location": {"latLng": {"latitude": origine[0], "longitude": origine[1]}}},
			 "destination": dest, "travelMode": "DRIVE", "routingPreference": "TRAFFIC_UNAWARE", "regionCode": "TN"}
	rep = requests.post(URL_ROUTES, json=corps, timeout=12,
						headers={"X-Goog-Api-Key": cle, "X-Goog-FieldMask": "routes.distanceMeters,routes.legs.endLocation"})
	if rep.status_code != 200:
		raise frappe.ValidationError(_("Google a refusé le calcul ({0}) : {1}").format(rep.status_code, rep.text[:200]))
	route = (rep.json().get("routes") or [None])[0]
	if not route or not route.get("distanceMeters"):
		raise frappe.ValidationError(_("Google n'a trouvé aucun trajet vers {0}.").format(cible))
	fin = ((route.get("legs") or [{}])[-1].get("endLocation") or {}).get("latLng") or {}
	res = {"km": round(int(route["distanceMeters"]) / 1000.0, 1),
		   "fin": (fin.get("latitude"), fin.get("longitude")) if fin else None}
	frappe.cache().set_value(k, res, expires_in_sec=CACHE_KM_SECONDES)
	return res


def position_sure(a) -> tuple | None:
	"""La position d'une adresse si elle est sûre : Fiable / Validée, ou lue d'un lien Google Maps (pas d'un texte)."""
	from customization_app.geocodage_adresses import position

	p = position(a.get("custom_latitude"), a.get("custom_longitude"))
	if not p:
		return None
	statut, source = a.get("custom_geocode_statut") or "", a.get("custom_geocode_source") or ""
	if statut in ("Fiable", "Validée") or (not statut and source and not source.startswith("texte")):
		return p
	return None


def km_ville(gouvernorat: str | None, ville: str | None) -> float | None:
	"""Km de la ville (table du réglage), noms rapprochés comme la sectorisation des adresses."""
	from customization_app.sectorisation import normaliser_nom

	if not (gouvernorat and ville):
		return None
	g, v = normaliser_nom(gouvernorat), normaliser_nom(ville)
	for row in frappe.get_all("Regle Livraison Ville", filters={"parent": REGLAGE, "parenttype": REGLAGE},
							  fields=["gouvernorat", "ville", "km"]):
		if row.km and normaliser_nom(row.gouvernorat) == g and normaliser_nom(row.ville) == v:
			return float(row.km)
	return None


def km_adresse(nom: str | None) -> dict | None:
	"""Distance aller simple du Magasin à une adresse → {km, source} ou None (voir le module)."""
	if not nom:
		return None
	a = frappe.db.get_value("Address", nom, ["custom_latitude", "custom_longitude", "custom_geocode_statut",
											 "custom_geocode_source", "city", "state", "country"], as_dict=True)
	if not a:
		return None
	p = position_sure(a)
	if p:
		try:
			return {"km": distance_google(depot(), p)["km"], "source": _("adresse localisée, mesurée par Google")}
		except Exception as e:                  # plafond du jour, clé, réseau : la ville prend le relais
			frappe.log_error("Frais de livraison : distance Google", "%s : %s" % (nom, e))
	km = km_ville(a.state, a.city)
	if km is not None:
		return {"km": km, "source": _("km de la ville ({0}, {1})").format(a.city, a.state)}
	return None


def livre_par_utilitaire(doc, r: dict) -> bool:
	"""Le lieu de livraison (ville choisie dans la calculatrice, sinon l'adresse) est dans un gouvernorat livré par notre
	utilitaire ET dans la zone de nos techniciens (secteur)."""
	from customization_app.sectorisation import normaliser_nom
	from customization_app.zones_intervention import TECHNICIENS, zone_adresse, zone_ville

	gouv = gouvernorats_utilitaire(r)
	if not gouv:
		return False
	z = zone_document(doc)
	return z.get("statut") == TECHNICIENS and normaliser_nom(z.get("gouvernorat") or "") in gouv


def zone_document(doc) -> dict:
	"""{statut, secteur, gouvernorat} du lieu de livraison : la ville choisie dans la calculatrice, sinon l'adresse."""
	from customization_app.zones_intervention import zone_adresse, zone_ville

	choix = ville_choisie(doc)
	return zone_ville(*choix) if choix else zone_adresse(adresse_du_document(doc))


def groupe_pro(doc, r: dict) -> str | None:
	"""Le groupe du client quand c'est un client PRO du réglage (sa règle du 04/12/2026), sinon None. Le groupe est lu
	sur la fiche client (un devis à un prospect n'est jamais pro)."""
	if not int(r.get("pro_actif") or 0):
		return None
	if doc.doctype == "Quotation":
		client = doc.get("party_name") if doc.get("quotation_to") == "Customer" else None
	else:
		client = doc.get("customer")
	groupe = frappe.db.get_value("Customer", client, "customer_group") if client else None
	groupes = {x.strip() for x in (r.get("pro_groupes") or "").splitlines() if x.strip()}
	return groupe if groupe and groupe in groupes else None


def forfait_grand_tunis(gouvernorat: str | None, r: dict) -> bool:
	"""Le gouvernorat ouvre le forfait « Grand Tunis » des pros. PURE (hors normaliser_nom)."""
	from customization_app.sectorisation import normaliser_nom

	liste = {normaliser_nom(x) for x in (r.get("pro_gouvernorats") or "").splitlines() if x.strip()}
	return bool(gouvernorat) and normaliser_nom(gouvernorat) in liste


def adresse_du_document(doc) -> str | None:
	"""L'adresse de livraison d'une commande ou d'un devis (celle de facturation à défaut)."""
	return doc.get("shipping_address_name") or doc.get("customer_address") or None


def ville_choisie(doc) -> tuple | None:
	"""(gouvernorat, ville) choisis dans la calculatrice, ou None. Ils passent AVANT l'adresse : chiffrer un autre lieu
	que l'adresse du client, ou un prospect sans adresse (sa demande du 04/12/2026)."""
	g, v = doc.get(CHAMP_GOUVERNORAT), doc.get(CHAMP_VILLE)
	return (g, v) if g and v else None


def km_document(doc) -> dict | None:
	"""Distance aller simple pour une commande / un devis : la ville choisie dans la calculatrice s'il y en a une, sinon
	son adresse."""
	choix = ville_choisie(doc)
	if choix:
		km = km_ville(*choix)
		return {"km": km, "source": _("km de la ville ({0}, {1})").format(choix[1], choix[0])} if km is not None else None
	adresse = adresse_du_document(doc)
	return km_adresse(adresse) if adresse else None


# ── Commande ERPNext ─────────────────────────────────────────────────────────

def _articles(doc, r) -> list:
	from customization_app.majoration_carte import prix_de_base

	lignes = [l for l in (doc.get("items") or [])
			  if l.item_code and l.item_code not in (r["article_livraison"], r["article_km"])]
	infos = {i.name: i for i in frappe.get_all(
		"Item", filters={"name": ["in", list({l.item_code for l in lignes}) or [""]]},
		fields=["name", "custom_is_volumineux", "custom_seo_weight"])}
	sortie = []
	for l in lignes:
		i = infos.get(l.item_code) or frappe._dict()
		prix = prix_de_base(l.rate, l.get("custom_prix_avant_carte"), l.get("custom_prix_avec_carte"))
		if not float(prix or 0) and not float(l.price_list_rate or 0) and not l.get("is_free_item"):
			# Ligne jamais tarifée (commande créée par programme : ERPNext ne pose les prix qu'après ce hook).
			prix = prix_article(l.item_code, doc.get("selling_price_list"))
		# Quantité en unité de STOCK : le poids SEO est celui d'une unité de stock (ex. 25 « Kg » de silex = 1 sac).
		qte_stock = float(l.qty or 0) * (float(l.get("conversion_factor") or 0) or 1.0)
		sortie.append({"code": l.item_code, "nom": l.get("item_name") or l.item_code, "qte": qte_stock,
					   "montant": float(prix or 0) * float(l.qty or 0), "poids": float(i.get("custom_seo_weight") or 0),
					   "volumineux": bool(i.get("custom_is_volumineux"))})
	return sortie


def _prix_de_base_ligne(l) -> float:
	from customization_app.majoration_carte import prix_de_base
	return _r(prix_de_base(l.rate, l.get("custom_prix_avant_carte"), l.get("custom_prix_avec_carte")))


def _poser_prix(doc, l, prix: float):
	"""Pose `prix` sur une ligne de livraison d'une façon qu'ERPNext ne défait pas (marge_minimale._relever). La trace
	de la majoration carte est remise à zéro : la majoration repart de ce prix-là."""
	from customization_app.marge_minimale import _relever

	if not float(l.price_list_rate or 0):
		l.price_list_rate = prix_article(l.item_code, doc.get("selling_price_list"))
	_relever(l, _r(prix))
	for champ in ("custom_prix_avant_carte", "custom_prix_avec_carte"):
		if l.meta.has_field(champ):
			l.set(champ, 0)


def _nouvelle_ligne(doc, code: str, qte: float):
	"""La date de livraison est COPIÉE d'une autre ligne, telle quelle : l'écran envoie du texte, le serveur des dates,
	et ERPNext (`validate_delivery_date`) plante s'il doit comparer les deux."""
	from frappe.utils import nowdate

	ligne = {"item_code": code, "qty": qte, CHAMP_LIGNE: 1}
	if frappe.get_meta(doc.doctype + " Item").has_field("delivery_date"):  # pas sur la ligne de devis
		ligne["delivery_date"] = next((l.delivery_date for l in doc.items if l.get("delivery_date")), None) \
			or doc.get("delivery_date") or nowdate()
	return doc.append("items", ligne)


def poser_lignes(doc, c: dict, r: dict) -> bool:
	"""Met les lignes de livraison de la commande d'accord avec le calcul `c`. → True si quelque chose a changé."""
	code_liv, code_km = r["article_livraison"], r["article_km"]
	change = False
	livs = [l for l in doc.items if l.item_code == code_liv]
	# UNE ligne Livraison quand le calcul est automatique : une 2e, ajoutée par habitude alors que la calculatrice avait
	# déjà posé la sienne (termes Aramex : dès le premier article), ferait payer la livraison deux fois.
	liv, doublons = (livs[0], livs[1:]) if livs else (None, [])
	neuve = liv is None
	if neuve:
		liv, change = _nouvelle_ligne(doc, code_liv, 1), True
	# Une ligne neuve est TOUJOURS tarifée : sans prix, elle « vaut » 0 et une livraison gratuite passerait pour déjà
	# posée — ERPNext y mettrait ensuite le prix de liste (10 DT au premier enregistrement d'une commande gratuite).
	if neuve or float(liv.qty or 0) != 1 or abs(_prix_de_base_ligne(liv) - _r(c["liv"])) > 0.0005:
		liv.qty = 1
		_poser_prix(doc, liv, c["liv"])
		change = True
	liv.set(CHAMP_LIGNE, 1)

	nos_km = [l for l in doc.items if l.item_code == code_km and l.get(CHAMP_LIGNE)]
	km_main = [l for l in doc.items if l.item_code == code_km and not l.get(CHAMP_LIGNE)]
	a_retirer = []
	if c["cas"] in AVEC_KM and c.get("km") and not km_main:
		km_l = nos_km[0] if nos_km else None
		neuve = km_l is None
		if neuve:
			km_l, change = _nouvelle_ligne(doc, code_km, c["km"]), True
		if neuve or float(km_l.qty or 0) != c["km"] or abs(_prix_de_base_ligne(km_l) - _r(c["prix_km"])) > 0.0005:
			km_l.qty = c["km"]
			_poser_prix(doc, km_l, c["prix_km"])
			change = True
		a_retirer = nos_km[1:]
	else:
		a_retirer = nos_km
	a_retirer = list(a_retirer) + doublons
	if a_retirer:
		ids = {id(l) for l in a_retirer}
		doc.items = [l for l in doc.items if id(l) not in ids]
		for i, l in enumerate(doc.items, 1):
			l.idx = i
		change = True
	return change


def appliquer_sur_commande(doc, method=None):
	"""Hook Sales Order / Quotation `before_validate` (voir le module) ; aussi l'aperçu de la calculatrice
	(`doc.flags.apercu_services`, sans enregistrement ; `doc.flags.ajouter_livraison` : la livraison demandée d'un
	bouton). → le calcul (avec `auto`, `detail` complet), ou None quand la livraison ne s'applique pas."""
	apercu = bool(doc.flags.get("apercu_services"))
	if doc.doctype not in DOCTYPES or doc.docstatus != 0 or (doc.get("_action") != "save" and not apercu):
		return None
	if frappe.flags.in_patch or frappe.flags.in_import or frappe.flags.in_migrate or doc.get("woocommerce_id"):
		return None
	if not doc.meta.has_field("custom_livraison_auto"):
		return None
	if any((l.item_code or "").startswith("M-I-") for l in doc.get("items") or []):
		return None  # L'installation remplace la livraison (installation_commande, 03/12/2026).
	r = regles()
	codes = [l.item_code for l in (doc.get("items") or [])]
	if not int(r["actif_commandes"] or 0) or not (doc.flags.get("ajouter_livraison") or est_livree(
			doc.get("payment_terms_template"), doc.get("custom_livraison_equipe"), codes, r["article_livraison"])):
		return None
	articles = _articles(doc, r)
	km_main = [l for l in doc.items if l.item_code == r["article_km"] and not l.get(CHAMP_LIGNE)]
	distance, prix_km = None, 0.0
	volumineux = any(a["volumineux"] and a["qte"] > 0 for a in articles)
	seuil = float(r["seuil_lourd_kg"] or 0)
	lourd = seuil > 0 and any(a["qte"] > 0 and float(a["poids"] or 0) >= seuil for a in articles)
	groupe, pro, utilitaire = groupe_pro(doc, r), None, False
	if groupe:
		# Client pro (sa règle du 04/12/2026) : notre équipe (forfait Grand Tunis / ailleurs + km), ou Aramex au colis.
		aramex = doc.get("payment_terms_template") == TERMES_ARAMEX
		pro = {"groupe": groupe, "aramex": aramex,
			   "colis": doc.get(CHAMP_COLIS) if doc.meta.has_field(CHAMP_COLIS) else 0,
			   "grand_tunis": forfait_grand_tunis(zone_document(doc).get("gouvernorat"), r),
			   "equipe_possible": aramex and lourd and not volumineux and not km_main and livre_par_utilitaire(doc, r)}
		besoin_km = not km_main and (not aramex or volumineux or pro["equipe_possible"])
	else:
		utilitaire = not volumineux and not km_main and lourd and livre_par_utilitaire(doc, r)
		besoin_km = (volumineux or utilitaire) and not km_main
	if besoin_km:
		distance = km_document(doc)
		# Le km a un seul prix, celui de « Vente standard » (prix_services) ; la liste de la commande en secours.
		prix_km = prix_article(r["article_km"], r["liste_prix_site"]) or \
			prix_article(r["article_km"], doc.get("selling_price_list"))
	c = calculer(articles, r, km=distance and distance["km"], prix_km=prix_km, utilitaire=utilitaire, pro=pro)
	detail = c["detail"] + (" — " + _("distance : {0}").format(distance["source"])
							if distance and c["cas"] in AVEC_KM else "")
	if c["cas"] in ("volumineux", "pro_equipe") and km_main:
		# Des km saisis à la main (livraison ou déplacement d'une installation) : gardés, on n'en ajoute pas.
		detail = _("{0} : {1} DT + km saisis à la main sur la ligne {2} ({3} km), gardés").format(
			_("Volumineux") if c["cas"] == "volumineux" else _("Client pro ({0}), notre équipe").format(groupe),
			_dt(c["liv"]), r["article_km"], _kg(sum(float(l.qty or 0) for l in km_main)))
	doc.custom_livraison_montant = c["total"]
	doc.custom_livraison_km = c.get("km_reels") or c.get("km") or 0
	c = {**c, "detail": detail, "auto": bool(int(doc.get("custom_livraison_auto") or 0)),
		 "source_km": distance["source"] if distance else None}
	if c["cas"] == "lourd_utilitaire" or c.get("bascule"):
		# Même après un geste sur le montant : c'est toujours notre équipe (notre utilitaire) qui livre.
		avertissement = marquer_livraison_equipe(doc, apercu)
		c["equipe"] = {"termes": TERMES_EQUIPE if avertissement else None, "avertissement": avertissement}
		if avertissement and not apercu and not frappe.flags.in_test:
			frappe.msgprint(avertissement, title=_("Livraison par notre équipe"), indicator="orange")
	if pro:
		c["pro"] = {"groupe": groupe, "aramex": pro["aramex"], "grand_tunis": pro["grand_tunis"]}
	if not c["auto"]:
		porte = _r(sum(float(l.rate or 0) * float(l.qty or 0) for l in doc.items
					   if l.item_code == r["article_livraison"] or (l.item_code == r["article_km"] and l.get(CHAMP_LIGNE))))
		doc.custom_livraison_calcul = detail + "\n" + _(
			"Calcul automatique décoché : le montant saisi ({0} DT) est gardé.").format(_dt(porte))
		return c
	change = poser_lignes(doc, c, r)
	doc.custom_livraison_calcul = detail
	if change and not frappe.flags.in_test and not apercu:
		frappe.msgprint(_("Livraison recalculée — {0}").format(detail), alert=True, indicator="blue")
	return {**c, "change": change}


# ── Le site ──────────────────────────────────────────────────────────────────

def contenu_site() -> dict:
	"""Ce que le site reçoit : la règle de livraison, les secteurs, chaque ville (secteur, km, zone d'intervention, ouverture
	prévue), et les machines installables (installation_commande.contenu_site). Le site lit le poids et la classe
	« volumineux » de chaque produit, déjà synchronisés depuis ERPNext (SEO Weight → poids, Is Volumineux → classe), et
	reconnaît une machine par la catégorie PRINCIPALE du produit (= son groupe d'article ERPNext)."""
	from customization_app import zones_intervention as Z
	from customization_app.demandes_site import contact_pro
	from customization_app.installation_commande import contenu_site as contenu_installation
	from customization_app.sectorisation import table

	r = regles()
	d = frappe.get_single(REGLAGE)
	lignes = {(v.gouvernorat, v.ville): v for v in (d.get("villes") or [])}
	prix_km = prix_article(r["article_km"], r["liste_prix_site"])
	t = table()
	secteurs = sorted({s for villes in t.values() for s in villes.values()})
	partenaires = Z.gouvernorats_partenaires()
	config_rdv = frappe.get_single("Config Portail RDV") if frappe.db.exists("DocType", "Config Portail RDV") else {}

	def ville(g, v, s):
		l = lignes.get((g, v))
		km = l.km if l else None
		return {"sector": s, "km": arrondir_km(km) if km else None,
				"service": Z.CODE_SITE[Z.statut(s, g, partenaires)],
				"opening": str(l.ouverture_prevue) if l and l.ouverture_prevue else None}

	return {
		"version": int(d.get("version") or 0),
		"updated_at": str(d.get("modified") or ""),
		"currency": "TND",
		"tariff": {
			"priority": ["bulky", "heavy", "standard"],
			# Sa règle du 04/12/2026 : le montant de livraison retenu (quel que soit le cas) est arrondi au dinar
			# supérieur ; le choix lourd / utilitaire se fait AVANT l'arrondi, sur les montants exacts.
			"rounding": "up_to_dinar",
			"standard": {"fee": _r(r["frais_normal"]), "reduced_from": _r(r["seuil_reduction"]),
						 "reduced_fee": _r(r["frais_reduit"]), "free_from": _r(r["seuil_gratuite"]),
						 "basis": "items_total_incl_tax_excl_shipping"},
			"heavy": {"min_unit_weight_kg": float(r["seuil_lourd_kg"]), "base_fee": _r(r["lourd_forfait"]),
					  "included_kg": float(r["lourd_kg_inclus"]), "extra_per_kg": _r(r["lourd_prix_kg_sup"]),
					  "per_unit": True, "other_items_free": True,
					  # Sa règle du 04/12/2026 : livré par notre utilitaire (ces gouvernorats, villes de la zone « team »),
					  # le panier lourd paie le tarif « bulky » (forfait + km aller × prix du km) s'il est moins cher.
					  "van": {"governorates": sorted(x for x in (r.get("utilitaire_gouvernorats") or "").splitlines()
													  if x.strip()) if int(r.get("utilitaire_actif") or 0) else [],
							  "service": "team", "tariff": "bulky", "apply": "if_cheaper"}},
			"bulky": {"base_fee": _r(r["volumineux_forfait"]), "per_km": _r(prix_km), "km_rounding": "nearest",
					  "distance": "one_way_from_store", "km_fee_max": _r(r["plafond_km"]) or None},
		},
		# Liste seule : la zone d'intervention se lit par ville (locations[…].service) — la zone partenaire est hors secteur.
		"sectors": secteurs,
		"locations": {g: {v: ville(g, v, s) for v, s in villes.items()} for g, villes in t.items()},
		"service_area": {
			"team": {"label": Z.TECHNICIENS},
			"partner": {"label": Z.PARTENAIRE, "delay_days": Z.delai_partenaire()},
			"none": {"label": Z.LIVRAISON_SEULE},
		},
		"installation": contenu_installation(),
		"booking_url": url_publique("/rdv"),
		# Espace professionnel (fiche client B2B de booking_ristourne : connexion par code SMS) — bouton « Se connecter »
		# du bloc B2B de l'accueil du site (sa demande du 03/12/2026 nuit).
		"pro_url": url_publique("/client_login"),
		# Formulaires « Devenir client pro » et « Proposer ma candidature » (demandes_site) : tout arrive chez le
		# responsable technico-commercial.
		"prospect_url": url_publique("/devenir-client-pro"),
		"partner_url": url_publique("/candidature-partenaire"),
		# Sa décision (03/12/2026) : Salma, 25 511 119, pour appeler ET WhatsApp (« téléphone support » du portail) ;
		# les contacts du site suivront plus tard les responsabilités des employés (CRM).
		"contact": {"phone": ((config_rdv.get("tel_support") or config_rdv.get("tel_commercial")) or None) if config_rdv else None,
					"whatsapp": (config_rdv.get("whatsapp") or None) if config_rdv else None,
					# Pages Espace pro et Devenir partenaire (sa décision du 03/12/2026 nuit) : le responsable
					# technico-commercial, son numéro tel qu'il est dans sa fiche Employé (appel et WhatsApp).
					"pro": contact_pro()},
		# Phrase sous la carte des zones (« Règles de livraison », sa demande du 03/12/2026) ; None = rien d'affiché.
		"map_note": (d.get("texte_carte_site") or "").strip() or None,
	}


def _serveur_actif(nom: str | None):
	if not nom:
		return None, _("Aucun serveur WooCommerce choisi dans le réglage.")
	s = frappe.get_doc("WooCommerce Server", nom)
	if not int(s.get("enable_sync") or 0):
		return None, _("Synchro WooCommerce éteinte sur « {0} » (copie de dev ?) : rien n'est envoyé.").format(nom)
	if not (s.get("woocommerce_server_url") and s.get("api_consumer_key") and s.get("api_consumer_secret")):
		return None, _("Adresse ou clé du serveur « {0} » manquante.").format(nom)
	return s, None


def _cible(d):
	"""(url de base, (clé, secret), None) ou (None, None, refus)."""
	from urllib.parse import urlparse

	essai = frappe.conf.get("aqua_site_essai")
	if essai:
		url = (essai.get("url") or "").rstrip("/") if isinstance(essai, dict) else ""
		if not (url and essai.get("key") and essai.get("secret")):
			return None, None, _("site_config « aqua_site_essai » incomplet (url, key, secret).")
		hote = lambda u: (urlparse(u).hostname or "").lower().removeprefix("www.")  # noqa: E731
		# La boutique réelle = le serveur choisi dans ce réglage. Un « WooCommerce Server » de la staging sur le dev (pour
		# importer ses commandes d'essai, 03/12/2026) n'en est pas une ; sans serveur choisi, tous comptent.
		reel = d.get("serveur_woocommerce")
		reelles = {hote(u) for u in frappe.get_all("WooCommerce Server", filters={"name": reel} if reel else {},
												   pluck="woocommerce_server_url") if u}
		if hote(url) in reelles:
			return None, None, _("« aqua_site_essai » vise la boutique réelle ({0}) : refusé.").format(hote(url))
		return url, (essai["key"], essai["secret"]), None
	s, refus = _serveur_actif(d.get("serveur_woocommerce"))
	if refus:
		return None, None, refus
	return s.woocommerce_server_url.rstrip("/"), (s.api_consumer_key, s.api_consumer_secret), None


def envoyer_au_site(force: bool = False) -> dict:
	"""Envoie le réglage au site. Ne fait rien si l'envoi n'est pas coché (sauf `force`) ou si la synchro du serveur
	WooCommerce est éteinte. Le résultat est noté dans le réglage."""
	import requests
	from frappe.utils import now_datetime

	d = frappe.get_single(REGLAGE)
	if not (force or int(d.get("envoi_actif") or 0)):
		return {"envoye": False, "message": _("Envoi au site non coché.")}
	base, auth, refus = _cible(d)
	if refus:
		res = {"envoye": False, "message": refus}
	else:
		url = base + CHEMIN_SITE
		contenu = contenu_avec_version(d)
		try:
			rep = requests.post(url, json=contenu, timeout=30, auth=auth)
			ok = 200 <= rep.status_code < 300
			res = {"envoye": ok, "message": "%s %s" % (rep.status_code, rep.text[:300])}
		except Exception as e:
			res = {"envoye": False, "message": str(e)[:300]}
	frappe.db.set_single_value(REGLAGE, {"dernier_envoi": now_datetime(),
										 "dernier_envoi_resultat": ("✅ " if res["envoye"] else "⚠️ ") + res["message"]},
							   update_modified=False)
	return res


def empreinte_contenu(contenu: dict) -> str:
	"""Empreinte du contenu hors version / date : ce qui change pour le site. PURE."""
	import hashlib
	import json

	sans = {k: v for k, v in contenu.items() if k not in ("version", "updated_at")}
	return hashlib.sha256(json.dumps(sans, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def contenu_avec_version(d=None) -> dict:
	"""Le contenu du site ; la version monte si le contenu a changé depuis le dernier calcul (un prix d'article, une
	règle d'installation, un partenaire… ne passent pas par l'enregistrement du réglage)."""
	d = d or frappe.get_single(REGLAGE)
	contenu = contenu_site()
	e = empreinte_contenu(contenu)
	if d.meta.has_field("empreinte_contenu") and d.get("empreinte_contenu") != e:
		version = int(d.get("version") or 0) + (1 if d.get("empreinte_contenu") else 0)
		frappe.db.set_single_value(REGLAGE, {"version": version, "empreinte_contenu": e}, update_modified=False)
		contenu["version"] = version
	return contenu


def envoi_quotidien():
	"""Chaque nuit : les villes encore sans km sont mesurées (50 au plus), puis le réglage part au site."""
	try:
		mesurer_villes(limite=50)
	except Exception:
		frappe.log_error("Frais de livraison : mesure des villes")
	envoyer_au_site()


# ── Table des villes ─────────────────────────────────────────────────────────

def mesurer_villes(limite: int = 300, refaire: bool = False) -> dict:
	"""Km aller simple du Magasin à chaque ville de la table (Google, par le nom « ville, gouvernorat, Tunisie »).
	Seulement les villes sans km (toutes si `refaire`), jamais une ville saisie à la main. Ces appels ne comptent pas
	dans le plafond des tournées : c'est une mesure ponctuelle (287 villes)."""
	from frappe.utils import now_datetime

	from customization_app.geocodage_adresses import position

	d = frappe.get_single(REGLAGE)
	o, faites, erreurs, a_verifier = depot(), 0, [], []
	for v in d.get("villes") or []:
		if faites >= limite:
			break
		if v.source == "Saisi à la main" or (v.km and not refaire):
			continue
		try:
			m = distance_google(o, "%s, %s, Tunisie" % (v.ville, v.gouvernorat), compter=False)
		except Exception as e:
			erreurs.append("%s (%s) : %s" % (v.ville, v.gouvernorat, str(e)[:120]))
			continue
		faites += 1
		v.km, v.mesure_le = m["km"], now_datetime()
		v.latitude, v.longitude = (m["fin"] or (None, None))
		v.source = "Google" if m["fin"] and position(*m["fin"]) else "Google — à vérifier"
		if v.source != "Google":
			a_verifier.append("%s (%s)" % (v.ville, v.gouvernorat))
	if faites:
		d.flags.ignore_permissions = True
		d.save()
	return {"mesurees": faites, "erreurs": erreurs, "a_verifier": a_verifier,
			"restantes": sum(1 for v in d.get("villes") or [] if not v.km)}


# ── Écran du réglage ─────────────────────────────────────────────────────────

def _gerant():
	frappe.only_for(("System Manager",))


@frappe.whitelist()
def lancer_mesure_villes(refaire: int = 0):
	_gerant()
	frappe.enqueue("customization_app.frais_livraison.mesurer_villes", queue="long", timeout=1800,
				   refaire=bool(int(refaire or 0)), job_id="frais_livraison_mesure_villes", deduplicate=True)
	return _("Mesure lancée en tâche de fond : rechargez le réglage dans quelques minutes.")


@frappe.whitelist()
def apercu_site():
	_gerant()
	return contenu_site()


def envoyer_bientot():
	"""Un prix de main d'œuvre / livraison ou une classe d'appareil changé hors des deux réglages (page « Prix des
	services ») : le paquet part au site après la transaction, sans attendre la nuit (un seul envoi en file)."""
	if frappe.flags.in_patch or frappe.flags.in_migrate or frappe.flags.in_install:
		return
	if not frappe.db.get_single_value(REGLAGE, "envoi_actif"):
		return
	frappe.enqueue("customization_app.frais_livraison.envoyer_au_site", queue="short",
				   enqueue_after_commit=True, job_id="frais_livraison_envoi", deduplicate=True)


@frappe.whitelist()
def envoyer_maintenant():
	_gerant()
	return envoyer_au_site(force=True)


@frappe.whitelist()
def simuler(lignes, gouvernorat=None, ville=None):
	"""Essai depuis le réglage : [{item_code, qty}] + ville de livraison → le calcul, tel que le ferait une commande
	(prix de la liste du site, km de la ville)."""
	frappe.only_for(("System Manager", "Sales Manager", "Sales User"))
	lignes = frappe.parse_json(lignes) or []
	r = regles()
	codes = [l.get("item_code") for l in lignes if l.get("item_code")]
	infos = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", codes or [""]]},
											   fields=["name", "item_name", "custom_is_volumineux", "custom_seo_weight"])}
	articles = []
	for l in lignes:
		i = infos.get(l.get("item_code"))
		if not i:
			continue
		qte = float(l.get("qty") or 1)
		articles.append({"code": i.name, "nom": i.item_name, "qte": qte,
						 "montant": prix_article(i.name, r["liste_prix_site"]) * qte,
						 "poids": float(i.custom_seo_weight or 0), "volumineux": bool(i.custom_is_volumineux)})
	km = km_ville(gouvernorat, ville)
	return calculer(articles, r, km=km, prix_km=prix_article(r["article_km"], r["liste_prix_site"]))
