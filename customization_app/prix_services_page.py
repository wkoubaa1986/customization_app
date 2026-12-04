"""Page « Prix des services » (/app/prix-des-services, onglet « Relances, partenaires et réglages », 03/12/2026).

Sa demande : garder dans ERPNext l'équivalent de la page de saisie du 03/12/2026, pour réviser plus tard. Une page,
quatre parties : main d'œuvre par machine (installation, entretien, réparation), autres services, livraison et
déplacements (réglage « Règles de livraison » + prix du km), classement des appareils (avec leur photo).

Tout s'écrit là où ça vit déjà : prix dans la liste de référence (« Vente standard ») — les autres listes suivent
(prix_services) —, règles dans les réglages « Règles de livraison » / « Règles d'installation », classe sur l'article
(champ « Main d'œuvre comme »). Rien n'est gardé dans la page elle-même. Fonctions pures : `nombre`, `mediane`.
"""
from __future__ import annotations

import math
import statistics

import frappe
from frappe import _

from customization_app import frais_livraison as FL
from customization_app import installation_commande as IC
from customization_app import prix_services as PS

ROLES = {"Relances", "System Manager"}
LIVRAISON = "Regles Livraison"
# Réglages modifiables d'ici : carte → [(doctype, champ, libellé, unité, aide)].
REGLAGES = {
	"multi": [(IC.REGLAGE, "taux_reduction", "Réduction par appareil en plus", "%",
			   "même machine en plusieurs exemplaires, ou combinaison « une par appareil »")],
	"normal": [(LIVRAISON, "frais_normal", "Livraison", "DT", "sous le premier seuil"),
			   (LIVRAISON, "seuil_reduction", "Frais réduits à partir de", "DT", "total TTC des articles"),
			   (LIVRAISON, "frais_reduit", "Frais réduits", "DT", ""),
			   (LIVRAISON, "seuil_gratuite", "Gratuite à partir de", "DT", "total TTC des articles")],
	"lourd": [(LIVRAISON, "seuil_lourd_kg", "Lourd à partir de", "kg", "poids d’un article"),
			  (LIVRAISON, "lourd_forfait", "Forfait par article lourd", "DT", ""),
			  (LIVRAISON, "lourd_kg_inclus", "Kg compris dans le forfait", "kg", ""),
			  (LIVRAISON, "lourd_prix_kg_sup", "Par kg en plus", "DT/kg", "")],
	"volumineux": [(LIVRAISON, "volumineux_forfait", "Forfait volumineux", "DT", "+ km aller simple"),
				   (LIVRAISON, "plafond_km", "Plafond des frais km", "DT", "par commande, 0 = sans plafond")],
	# Clients pros, commandes et devis ERPNext (sa règle du 04/12/2026).
	"pro": [(LIVRAISON, "pro_forfait_grand_tunis", "Notre équipe, Grand Tunis", "DT", "+ km aller simple"),
			(LIVRAISON, "pro_forfait_ailleurs", "Notre équipe, ailleurs", "DT", "+ km aller simple"),
			(LIVRAISON, "pro_prix_colis", "Par Aramex, par colis", "DT", "sans réduction selon le montant")],
}
AUTORISES = {(r[0], r[1]) for lignes in REGLAGES.values() for r in lignes}


def _verifier():
	if not ROLES & set(frappe.get_roles()):
		frappe.throw(_("Réservé à l’onglet « Relances, partenaires et réglages »."), frappe.PermissionError)


def nombre(v) -> float:
	"""PURE. « 1 234,5 » → 1234.5 ; vide, illisible ou négatif → ValueError."""
	t = str(v if v is not None else "").replace(" ", "").replace("\xa0", "").replace(" ", "").replace(",", ".")
	n = float(t)  # ValueError si vide ou illisible
	if not math.isfinite(n) or n < 0:
		raise ValueError(t)
	return round(n, 3)


def mediane(valeurs) -> float | None:
	"""PURE."""
	v = [float(x) for x in valeurs if x is not None]
	return round(statistics.median(v), 3) if v else None


def _prix(codes) -> dict:
	if not codes:
		return {}
	return {r.item_code: float(r.price_list_rate or 0) for r in frappe.db.sql(
		"""select item_code, price_list_rate from `tabItem Price` where price_list = %s and selling = 1
		   and ifnull(customer, '') = '' and item_code in %s order by valid_from, modified""",
		(PS.liste_reference(), tuple(codes)), as_dict=True)}


def _stats(codes) -> dict:
	"""Lignes des bons de livraison validés de l'année et prix médian facturé (ventes = BL validés)."""
	if not codes:
		return {}
	debut = "%s-01-01" % frappe.utils.getdate().year
	par = {}
	for code, rate in frappe.db.sql(
			"""select i.item_code, i.rate from `tabDelivery Note Item` i join `tabDelivery Note` d on d.name = i.parent
			   where d.docstatus = 1 and d.is_return = 0 and d.posting_date >= %s and i.item_code in %s""",
			(debut, tuple(codes))):
		par.setdefault(code, []).append(rate)
	return {c: {"n": len(v), "mediane": mediane(v)} for c, v in par.items()}


def _article(code, noms, prix, stats):
	if not code:
		return None
	return {"code": code, "nom": noms.get(code) or code, "existe": code in noms, "prix": prix.get(code),
			"n": (stats.get(code) or {}).get("n", 0), "mediane": (stats.get(code) or {}).get("mediane")}


@frappe.whitelist()
def donnees() -> dict:
	_verifier()
	frappe.local._regles_installation = None
	r = IC.regles()
	rl = frappe.get_single(LIVRAISON)
	groupes = list(PS.groupes_services())
	services = frappe.get_all("Item", filters={"item_group": ["in", groupes or [""]], "disabled": 0},
							  fields=["name", "item_name"], order_by="name")
	noms = {s.name: s.item_name for s in services}
	codes = [c for c in noms if c not in PS.HORS_REGLE]
	prix, stats = _prix(codes), _stats(codes)

	classes = {}  # code machine → classes d'appareils qui y vont
	for classe, code in IC.CLASSES.items():
		classes.setdefault(code, []).append(classe)
	machines, pris = [], set()
	for m in r["machines"].values():
		arts = [(lib, _article(m.get(IC.SERVICES[s]), noms, prix, stats)) for s, lib in
				(("installation", "Installation"), ("entretien", "Entretien"), ("réparation", "Réparation"))]
		pris |= {a["code"] for _l, a in arts if a}
		machines.append({"code": m["code"], "libelle": m["libelle"], "mode": m["mode"], "groupes": m["groupes"],
						 "secteurs": m["secteurs"], "classes": classes.get(m["code"], []),
						 "services": [{"libelle": lib, "article": a} for lib, a in arts]})
	if r["article_generale"]:
		pris.add(r["article_generale"])
	speciaux = {rl.article_livraison, rl.article_km}
	autres = [_article(c, noms, prix, stats) for c in codes if c not in pris and c not in speciaux]

	reglages = {carte: [{"doctype": d, "champ": c, "libelle": lib, "unite": u, "aide": aide,
						 "valeur": float(frappe.get_single(d).get(c) or 0)} for d, c, lib, u, aide in lignes]
				for carte, lignes in REGLAGES.items()}
	return {"liste": PS.liste_reference(), "annee": frappe.utils.getdate().year, "machines": machines,
			"generale": _article(r["article_generale"], noms, prix, stats), "autres": autres, "reglages": reglages,
			"km": _article(rl.article_km, noms, prix, stats), "appareils": appareils(r)}


def appareils(r=None) -> list:
	"""Les appareils à classer ou classés, groupe par groupe : modèles et articles simples (une variante suit son
	modèle), avec leur photo et ce qu'ils paient aujourd'hui."""
	r = r or IC.regles()
	if not frappe.get_meta("Item").has_field(IC.CHAMP_CLASSE):
		return []
	out = []
	autres = [g for g, code in r["groupes"].items() if g not in IC.CHOIX_CLASSES
			  and (r["machines"].get(code) or {}).get("mode") != IC.MODE_AUCUNE]
	ordre = {code: i for i, code in enumerate(r["machines"])}
	autres.sort(key=lambda g: (ordre.get(r["groupes"][g], 99), g))
	for groupe in list(IC.CHOIX_CLASSES) + autres:
		choix = IC.choix_classes(groupe, r)
		items = frappe.get_all("Item", filters={"item_group": groupe, "disabled": 0, "variant_of": ["is", "not set"]},
							   fields=["name", "item_name", "image", "has_variants", IC.CHAMP_CLASSE + " as classe"],
							   order_by="name")
		lignes = []
		for i in items:
			code = IC.code_machine(groupe, i.classe, r["groupes"])
			m = r["machines"].get(code) if code else None
			if not code:
				paie = _("pas de main d’œuvre")
			elif code == IC.UV_SELON:
				paie = _("selon la commande : {0} avec un appareil domestique, sinon {1}").format(
					*[(r["machines"].get(c) or {}).get("libelle", c).lower() for c in (IC.UV, IC.UV_GRAND)])
			elif m and m["mode"] == IC.MODE_SELON:
				paie = _("à classer")
			else:
				paie = _("prix {0}").format((m or {}).get("libelle", code).lower())
			lignes.append({"code": i.name, "nom": i.item_name, "image": i.image, "classe": i.classe or "",
						   "variantes": frappe.db.count("Item", {"variant_of": i.name, "disabled": 0}) if i.has_variants else 0,
						   "paie": paie, "a_classer": bool(m and m["mode"] == IC.MODE_SELON)})
		lignes.sort(key=lambda x: (not x["a_classer"], x["code"]))
		out.append({"groupe": groupe, "choix": [{"classe": c, "bouton": b, "aide": a} for c, b, a in choix],
					"appareils": lignes, "replie": groupe not in IC.CHOIX_CLASSES,
					"pieces": sum(1 for l in lignes if l["classe"] == IC.PAS_MACHINE)})
	return out


@frappe.whitelist(methods=["POST"])
def enregistrer_prix(item_code, prix) -> dict:
	_verifier()
	if not PS.est_service(item_code):
		frappe.throw(_("{0} n’est ni de la main d’œuvre ni de la livraison.").format(item_code))
	try:
		p = nombre(prix)
	except ValueError:
		frappe.throw(_("Prix illisible : {0}").format(prix))
	change = PS.poser_prix_reference(item_code, p)
	if change:
		FL.envoyer_bientot()  # le site suit sans attendre la nuit
	return {"prix": p, "change": change}


@frappe.whitelist(methods=["POST"])
def enregistrer_reglage(doctype, champ, valeur) -> dict:
	_verifier()
	if (doctype, champ) not in AUTORISES:
		frappe.throw(_("Réglage non modifiable ici."))
	try:
		v = nombre(valeur)
	except ValueError:
		frappe.throw(_("Valeur illisible : {0}").format(valeur))
	d = frappe.get_single(doctype)
	if abs(float(d.get(champ) or 0) - v) <= PS.TOLERANCE:
		return {"valeur": v, "change": False}
	d.set(champ, v)
	d.flags.ignore_permissions = True
	d.save()
	return {"valeur": v, "change": True}


@frappe.whitelist(methods=["POST"])
def enregistrer_classe(item_code, classe) -> dict:
	"""La classe de l'appareil et de ses variantes (une variante suit son modèle). Classe vide = effacée."""
	_verifier()
	groupe = frappe.db.get_value("Item", item_code, "item_group")
	choix = [c for c, _b, _a in IC.choix_classes(groupe)]
	classe = classe or ""
	if not choix or (classe and classe not in choix):
		frappe.throw(_("Classe impossible pour {0}.").format(item_code))
	codes = [item_code] + frappe.get_all("Item", filters={"variant_of": item_code}, pluck="name")
	for c in codes:
		# Sans toucher « modified » : la synchro WooCommerce renverrait l'article au site pour rien. Trace : le commentaire.
		frappe.db.set_value("Item", c, IC.CHAMP_CLASSE, classe, update_modified=False)
	frappe.get_doc("Item", item_code).add_comment(
		"Info", _("Main d’œuvre comme : {0} (page « Prix des services »){1}.").format(
			classe or _("effacé"), (_(", avec ses {0} variantes").format(len(codes) - 1)) if len(codes) > 1 else ""))
	frappe.local._regles_installation = None
	FL.envoyer_bientot()  # classe → prix d'installation au panier du site, sans attendre la nuit
	ligne = next((l for g in appareils() for l in g["appareils"] if l["code"] == item_code), None)
	return {"classe": classe, "paie": (ligne or {}).get("paie")}
