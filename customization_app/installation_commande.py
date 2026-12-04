"""Main d'œuvre d'installation des commandes (ses règles du 03/12/2026, réglage « Règles d'installation »).

- Chaque machine (groupe d'article → ligne de la table « Machines ») a ses articles de main d'œuvre (installation M-I-…,
  entretien M-E-…, réparation M-R-…) ; le prix est celui de l'article dans ERPNext, jamais recopié ici.
- Classe d'un appareil (sa règle du 03/12/2026) : le champ « Main d'œuvre comme » de l'article (Domestique, Commercial,
  Industriel, Pas une machine) passe avant le groupe. Mini fontaine = domestique, grande = commercial ; osmoseur
  commercial à filtres 10" = domestique ; bi-osmose 10" = domestique, 20" = commercial, membranes 4021 et plus =
  industriel ; les pièces du groupe Fontaines ne sont pas des machines. Machine « Selon l'appareil » (fontaine,
  bi-osmose) sans classe sur l'article : à classer, saisie gardée.
- Une seule machine en N unités : la 1re au prix plein, chacune en plus avec la réduction (10 %).
- Plusieurs machines : la table « Combinaisons » dit « installation générale » (article M-I-G) ou « une par appareil,
  avec réduction » ; une combinaison absente = une par appareil avec réduction. Une par appareil avec réduction est
  plafonnée au prix de l'installation générale.
- Zone (zones_intervention) : secteurs 1 à 9 et zone partenaire sans km ; hors zone, + km ALLER-RETOUR (article F-km).
  Une machine non prévue dans la zone de l'adresse n'empêche pas le calcul (le magasin a décidé) : une alerte le dit.
- L'installation remplace la livraison : les lignes Livraison / km posées par le calcul de livraison sont retirées.

Hook Sales Order / Quotation `before_validate` (AVANT frais_livraison) : brouillon enregistré, au moins une ligne
d'installation (M-I-… ou l'article « installation générale »), commande saisie dans ERPNext (le portail force le calcul sur
une commande du site qu'il convertit en installation). Le devis suit le même calcul depuis le 04/12/2026 ; la calculatrice
sous le tableau des articles le montre en direct (`doc.flags.apercu_services`, calculatrice_services). Case « Calcul automatique de l'installation » décochée = saisie gardée.
Machine « sur devis », article manquant, aucune machine dans la commande : lignes gardées, la raison est écrite.

Le calcul (`calculer`) et la clé des combinaisons sont purs : tests/test_installation_commande.py.
"""
from __future__ import annotations

import re
from collections import OrderedDict

import frappe
from frappe import _

REGLAGE = "Regles Installation"
DOCTYPES = ("Sales Order", "Quotation")
CHAMP_AUTO = "custom_installation_auto"
CHAMP_CALCUL = "custom_installation_calcul"
CHAMP_LIGNE = "custom_ligne_installation_auto"
PREFIXE = "M-I-"
MODE_INSTALLATION, MODE_AUCUNE, MODE_DEVIS = "Installation", "Pas d'installation", "Sur devis"
MODE_SELON = "Selon l'appareil"
CHAMP_CLASSE = "custom_main_oeuvre_comme"
CLASSES = {"Domestique": "OD", "Commercial": "OC", "Industriel": "OI"}
PAS_MACHINE = "Pas une machine"
SERVICES = {"installation": "article_installation", "entretien": "article_entretien", "réparation": "article_reparation"}
# Les groupes dont les appareils se classent, et les choix proposés (page « Prix des services ») : (classe, bouton, aide).
CHOIX_CLASSES = {
	"Appareils commerciaux": [("Domestique", "Filtres 10\"", "prix domestique"),
							  ("Commercial", "Filtres 20\" et plus", "prix commercial")],
	"Bi-osmose": [("Domestique", "Filtres 10\"", "prix domestique"), ("Commercial", "Filtres 20\"", "prix commercial"),
				  ("Industriel", "Membranes 4021 et plus", "prix industriel")],
	"Fontaines": [("Domestique", "Mini", "prix domestique"), ("Commercial", "Grande", "prix commercial"),
				  (PAS_MACHINE, "Pièce", "pas de main d’œuvre")],
	"Filtres UV": [("Domestique", "Sur osmoseur (6 W)", "prix filtre UV sur osmoseur"),
				   ("", "Selon la commande (12 W)", "sur osmoseur avec un appareil domestique, sinon toute la maison"),
				   ("Commercial", "Toute la maison (16 W et plus)", "prix filtre UV toute la maison"),
				   (PAS_MACHINE, "Pièce", "pas de main d’œuvre")],
}
GENERALE, PAR_APPAREIL = "Installation générale", "Une par appareil, avec réduction"
# Combinaison « AD_IND + AUTRES » : ces machines-là, avec n'importe quels autres appareils (sa règle du 03/12/2026).
AUTRES = "AUTRES"
# Filtres UV (sa règle du 03/12/2026) : 6 W sur osmoseur = « UV » (30 DT) ; 16 W et plus = toute la maison, « UV_G »
# (150 DT) ; 12 W = « selon la commande » : 30 DT avec un appareil domestique (OD) dans la commande, sinon 150 DT.
UV, UV_GRAND, UV_SELON = "UV", "UV_G", "UV_SELON"
CLASSES_UV = {"Domestique": UV, "Commercial": UV_GRAND, "Industriel": UV_GRAND}

DEFAUT_CONDITIONS = ("Prix de main d’œuvre, pièces non comprises. L’installation comprend la pose de l’appareil et des "
					 "accessoires de son pack (robinet, réservoir, citerne…). L’arrivée et l’évacuation d’eau doivent être "
					 "prêtes ; nous n’ajoutons ni ne modifions de prise électrique. Autres travaux : sur devis, "
					 "envoyez-nous des photos.")

# Ses choix du 03/12/2026 (page « Main d'œuvre : tes choix »). Article vide = à créer (prix au pricing).
_S1_7 = "\n".join("Secteur %d" % i for i in range(1, 8))
DEFAUT_MACHINES = [
	{"code": "OD", "libelle": "Osmoseur domestique", "mode": MODE_INSTALLATION, "article_installation": "M-I-OD",
	 "article_entretien": "M-E-OD", "article_reparation": "M-R-OD", "partenaire": 1, "hors_zone": 0, "groupes": "RO domestique avec pompe\nRO domestique sans pompe\nRO flux direct"},
	{"code": "AD", "libelle": "Adoucisseur", "mode": MODE_INSTALLATION, "article_installation": "M-I-Ad",
	 "article_entretien": "M-E-Ad", "article_reparation": "M-R-Ad", "partenaire": 1, "hors_zone": 1, "groupes": "Adoucisseurs Domestiques\nAdoucisseurs Commerciaux"},
	{"code": "AD_IND", "libelle": "Adoucisseur industriel", "mode": MODE_INSTALLATION, "article_installation": "M-I-AdI",
	 "article_entretien": "M-E-AdI", "article_reparation": "M-R-AdI",
	 "partenaire": 1, "hors_zone": 1, "groupes": "Adoucisseurs Industriels"},
	{"code": "OC", "libelle": "Osmoseur commercial", "mode": MODE_INSTALLATION, "article_installation": "M-I-OC",
	 "article_entretien": "M-E-OC", "article_reparation": "M-R-OC", "partenaire": 1, "hors_zone": 1, "groupes": "Appareils commerciaux"},
	{"code": "OI", "libelle": "Osmoseur industriel", "mode": MODE_INSTALLATION, "article_installation": "M-I-OI",
	 "article_entretien": "M-E-OI", "article_reparation": "M-R-OI", "partenaire": 1, "hors_zone": 1, "groupes": "Osmoseurs Industriels"},
	{"code": "BIO", "libelle": "Bi-osmose", "mode": MODE_SELON, "article_installation": "",
	 "partenaire": 1, "hors_zone": 1, "groupes": "Bi-osmose"},
	{"code": "FONT", "libelle": "Fontaine", "mode": MODE_SELON, "article_installation": "",
	 "partenaire": 1, "hors_zone": 1, "groupes": "Fontaines"},
	{"code": "UV", "libelle": "Filtre UV sur osmoseur", "mode": MODE_INSTALLATION, "article_installation": "M-I-UV",
	 "article_entretien": "M-E-UV", "article_reparation": "M-R-UV",
	 "partenaire": 0, "hors_zone": 0, "secteurs": _S1_7, "groupes": "Filtres UV"},
	{"code": UV_GRAND, "libelle": "Filtre UV toute la maison", "mode": MODE_INSTALLATION, "article_installation": "M-I-UV-G",
	 "partenaire": 0, "hors_zone": 0, "secteurs": _S1_7, "groupes": "", "site_tableau": 0},
	{"code": "PF", "libelle": "Porte-filtre", "mode": MODE_INSTALLATION, "article_installation": "M-I-PF",
	 "article_entretien": "M-E-PF", "article_reparation": "M-R-PF", "partenaire": 1, "hors_zone": 0, "groupes": "Porte-filtres"},
	{"code": "VANNE", "libelle": "Vanne d’adoucisseur", "mode": MODE_AUCUNE, "article_installation": "",
	 "partenaire": 0, "hors_zone": 0, "groupes": "Vannes adoucisseurs automatiques\nVannes adoucisseurs manuelles"},
	{"code": "FRP", "libelle": "Bouteille FRP", "mode": MODE_DEVIS, "article_installation": "",
	 "partenaire": 0, "hors_zone": 0, "groupes": "Bouteilles FRP"},
]
DEFAUT_COMBINAISONS = [
	{"codes": "OD + PF", "mode": PAR_APPAREIL}, {"codes": "AD + PF", "mode": PAR_APPAREIL},
	{"codes": "AD + OD", "mode": PAR_APPAREIL}, {"codes": "OC + OD", "mode": PAR_APPAREIL},
	{"codes": "OC + PF", "mode": PAR_APPAREIL}, {"codes": "OI + PF", "mode": PAR_APPAREIL},
	{"codes": "AD + OD + PF", "mode": PAR_APPAREIL},
	{"codes": "AD + OC", "mode": PAR_APPAREIL}, {"codes": "AD + OC + PF", "mode": PAR_APPAREIL},
	# Sa règle du 03/12/2026 : installation générale = adoucisseur + osmoseur industriel, ou adoucisseur industriel avec
	# d'autres appareils.
	{"codes": "AD + OI + AUTRES", "mode": GENERALE}, {"codes": "AD_IND + AUTRES", "mode": GENERALE},
]


# ── Pur ──────────────────────────────────────────────────────────────────────

def _r(v) -> float:
	return round(float(v or 0) + 1e-9, 3)


def _dt(v) -> str:
	return ("%.3f" % _r(v)).replace(".", ",")


def _q(v) -> str:
	v = float(v or 0)
	return str(int(v)) if v == int(v) else ("%g" % v).replace(".", ",")


def liste(texte) -> list:
	out = []
	for morceau in re.split(r"[\n,]", texte or ""):
		m = morceau.strip()
		if m and m not in out:
			out.append(m)
	return out


def cle_combinaison(texte) -> tuple:
	"""« oc + PF », « PF+OC » → ("OC", "PF"). PURE."""
	return tuple(sorted({c.strip().upper() for c in re.split(r"[+,;]", texte or "") if c.strip()},
						key=lambda c: (c == AUTRES, c)))  # « AD + OI + AUTRES » : AUTRES toujours à la fin


def proposer_classe(groupe: str | None, nom: str | None, description: str | None = None) -> str | None:
	"""La classe de main d'œuvre qu'on peut déduire de l'article, ou None (à classer à la main). PURE.
	Fontaines : « mini » = domestique, une fontaine = commercial (une grande), le reste = pièce. Bi-osmose : membranes
	4021, 4040 ou 8040 = industriel ; 10" ou 20" ne se lit nulle part (à classer)."""
	texte = "%s %s" % (nom or "", re.sub(r"<[^>]+>", " ", description or ""))
	if re.match(r"\s*cr[ée]pine", nom or "", re.I):  # crépine de réservoir FRP : une pièce, quel que soit le groupe
		return PAS_MACHINE
	if groupe == "Fontaines":
		if re.search(r"\bmini\b", nom or "", re.I):
			return "Domestique"
		if re.match(r"\s*fontaine", nom or "", re.I):
			return "Commercial"
		return PAS_MACHINE
	if groupe == "Bi-osmose" and re.search(r"\b(4021|4040|8040)\b", texte):
		return "Industriel"
	return None


def choix_classes(groupe: str | None, r: dict | None = None) -> list:
	"""Les choix de classe d'un groupe : [(classe, bouton, aide)]. Les groupes de CHOIX_CLASSES ont les leurs ; tout
	autre groupe de machine : « Appareil » (classe vide = la machine du groupe) ou « Pièce » (pas de main d'œuvre)."""
	if groupe in CHOIX_CLASSES:
		return CHOIX_CLASSES[groupe]
	r = r or regles()
	m = r["machines"].get(r["groupes"].get(groupe)) if groupe else None
	if not m or m["mode"] == MODE_AUCUNE:
		return []
	aide = _("sur devis") if m["mode"] == MODE_DEVIS else _("prix {0}").format(m["libelle"].lower())
	return [("", _("Appareil"), aide), (PAS_MACHINE, _("Pièce"), _("pas de main d’œuvre"))]


def code_machine(groupe: str | None, classe: str | None, groupes: dict) -> str | None:
	"""Le code machine d'un article : sa classe d'abord (Domestique → OD…), sinon son groupe ; None si ce n'est pas une
	machine. PURE."""
	if classe == PAS_MACHINE:
		return None
	if groupes.get(groupe) == UV:  # filtres UV : leur classe choisit entre sur osmoseur, toute la maison, selon la commande
		return CLASSES_UV.get(classe or "", UV_SELON)
	return CLASSES.get(classe or "") or groupes.get(groupe)


def resoudre_uv(q: dict) -> dict:
	"""Filtre UV « selon la commande » (12 W) : sur osmoseur s'il y a un appareil domestique (OD) dans la commande, sinon
	toute la maison. PURE (modifie et rend q)."""
	n = q.pop(UV_SELON, 0)
	if n:
		cible = UV if q.get("OD") else UV_GRAND
		q[cible] = q.get(cible, 0.0) + n
	return q


def mode_avec_autres(codes, combinaisons: dict):
	"""Une combinaison « … + AUTRES » de la table : ses machines présentes, avec ou sans autres appareils ; la première
	de la table qui convient → (mode, clé), sinon (None, None). PURE."""
	pres = set(codes)
	for cle, mode in combinaisons.items():
		if AUTRES in cle and set(cle) - {AUTRES} <= pres:
			return mode, cle
	return None, None


def calculer(qtes: dict, machines: dict, combinaisons: dict, prix: dict, taux: float, article_generale: str | None) -> dict:
	"""La main d'œuvre d'installation. PURE.

	qtes {code: quantité de machines} ; machines {code: {libelle, mode, article_installation}} ;
	combinaisons {cle_combinaison: mode} ; prix {article: prix ou None} ; taux en % ; article_generale (M-I-G).
	→ {statut: ok | aucune | devis | article, lignes: [{article, qte, prix}], total, detail, mode}."""
	t = float(taux or 0) / 100
	pres = OrderedDict((c, float(q)) for c, q in sorted(qtes.items()) if float(q or 0) > 0 and c in machines
					   and machines[c].get("mode") != MODE_AUCUNE)
	lib = lambda c: machines[c].get("libelle") or c  # noqa: E731
	vide = {"lignes": [], "total": 0.0, "mode": None}
	if not pres:
		return {**vide, "statut": "aucune",
				"detail": _("Aucune machine à installer dans la commande : main d’œuvre saisie à la main gardée.")}
	classer = [lib(c) for c in pres if machines[c].get("mode") == MODE_SELON]
	if classer:
		return {**vide, "statut": "classer",
				"detail": _("{0} : appareil à classer (champ « Main d’œuvre comme » de l’article : domestique, commercial "
							"ou industriel). Saisie gardée.").format(", ".join(classer))}
	devis = [lib(c) for c in pres if machines[c].get("mode") == MODE_DEVIS]
	if devis:
		return {**vide, "statut": "devis",
				"detail": _("Installation sur devis ({0}) : main d’œuvre saisie à la main gardée.").format(", ".join(devis))}
	manque = [lib(c) for c in pres if not machines[c].get("article_installation")
			  or prix.get(machines[c]["article_installation"]) is None]
	if manque:
		return {**vide, "statut": "article",
				"detail": _("Pas encore d’article de main d’œuvre (ou pas de prix) pour : {0}. Saisie gardée.").format(", ".join(manque))}
	codes = tuple(pres)
	art = lambda c: machines[c]["article_installation"]  # noqa: E731
	pg = prix.get(article_generale) if article_generale else None
	noms = " + ".join(lib(c) + (" × %s" % _q(pres[c]) if pres[c] != 1 else "") for c in codes)

	def generale(raison):
		if pg is None:
			return {**vide, "statut": "article",
					"detail": _("{0} : installation générale, mais l’article {1} n’a pas de prix. Saisie gardée.").format(
						noms, article_generale or "—")}
		return {"statut": "ok", "mode": GENERALE, "lignes": [{"article": article_generale, "qte": 1.0, "prix": _r(pg)}],
				"total": _r(pg), "detail": _("{0} : installation générale {1} DT ({2}).").format(noms, _dt(pg), raison)}

	if len(codes) == 1:
		c = codes[0]
		n, p = pres[c], float(prix[art(c)])
		lignes = [{"article": art(c), "qte": 1.0, "prix": _r(p)}]
		if n > 1:
			lignes.append({"article": art(c), "qte": n - 1, "prix": _r(p * (1 - t))})
		total = _r(sum(l["qte"] * l["prix"] for l in lignes))
		detail = _("{0} : {1} DT").format(lib(c), _dt(p))
		if n > 1:
			detail += _(" + {0} × {1} DT (−{2} % par appareil en plus)").format(_q(n - 1), _dt(p * (1 - t)), _q(taux))
		return {"statut": "ok", "mode": "unique", "lignes": lignes, "total": total, "detail": detail + " = " + _dt(total) + " DT."}

	mode, raison = combinaisons.get(codes), _("combinaison de la table")
	if mode is None:
		mode, cle = mode_avec_autres(codes, combinaisons)
		if cle:
			raison = _("règle « {0} »").format(" + ".join(c if c != AUTRES else _("autres appareils") for c in cle))
	if mode == GENERALE:
		return generale(raison)
	lignes = [{"article": art(c), "qte": pres[c], "prix": _r(float(prix[art(c)]) * (1 - t))} for c in codes]
	brut = _r(sum(pres[c] * float(prix[art(c)]) for c in codes))
	total = _r(sum(l["qte"] * l["prix"] for l in lignes))
	if pg is not None and total > _r(pg) + 0.0005:
		return generale(_("une par appareil −{0} % = {1} DT, plafonnée au prix de l’installation générale").format(
			_q(taux), _dt(total)))
	detail = _("{0} : une main d’œuvre par appareil ({1} DT) − {2} % = {3} DT").format(noms, _dt(brut), _q(taux), _dt(total))
	if mode is None:
		detail += _(" (combinaison absente de la table : règle par défaut)")
	return {"statut": "ok", "mode": PAR_APPAREIL, "lignes": lignes, "total": total, "detail": detail + "."}


def alertes_zone(zone: dict, codes, machines: dict) -> list:
	"""Les machines non prévues dans la zone de l'adresse (le calcul se fait quand même). PURE."""
	from customization_app.zones_intervention import LIVRAISON_SEULE, PARTENAIRE, TECHNICIENS

	out = []
	for c in codes:
		m = machines.get(c) or {}
		lib = m.get("libelle") or c
		if zone.get("statut") == TECHNICIENS:
			permis = liste(m.get("secteurs"))
			if permis and zone.get("secteur") not in permis:
				out.append(_("{0} : installation prévue seulement en {1}.").format(lib, ", ".join(permis)))
		elif zone.get("statut") == PARTENAIRE and not int(m.get("partenaire") or 0):
			out.append(_("{0} : pas d’installation par le technicien partenaire.").format(lib))
		elif zone.get("statut") == LIVRAISON_SEULE and not int(m.get("hors_zone") or 0):
			out.append(_("{0} : pas d’installation hors zone.").format(lib))
	return out


def km_aller_retour(km_aller) -> int | None:
	from customization_app.frais_livraison import arrondir_km

	k = arrondir_km(km_aller)
	return None if k is None else 2 * k


def frais_deplacement(km_aller, prix_km: float, plafond: float = 0.0) -> tuple:
	"""Installation hors zone : km ALLER-RETOUR (aller arrondi au km le plus proche, × 2) au prix du km, frais plafonnés
	(« Règles de livraison », 0 = sans plafond) — même règle que la commande ERPNext (recalculer). → (km facturés,
	montant) ; (None, None) si la distance ou le prix du km manque. PURE."""
	from customization_app.frais_livraison import km_factures

	k = km_aller_retour(km_aller)
	if k is None or not prix_km:
		return None, None
	kf = km_factures(k, prix_km, plafond)
	return kf, _r(kf * float(prix_km))


# ── Réglage ──────────────────────────────────────────────────────────────────

def regles() -> dict:
	memo = getattr(frappe.local, "_regles_installation", None)
	if memo is not None:
		return memo
	d = frappe.get_cached_doc(REGLAGE)
	machines, groupes = OrderedDict(), {}
	for m in d.get("machines") or []:
		code = (m.code or "").strip().upper()
		if not code:
			continue
		machines[code] = {"code": code, "libelle": m.libelle or code, "mode": m.mode or MODE_INSTALLATION,
						  "article_installation": (m.article_installation or "").strip(),
						  "article_entretien": (m.get("article_entretien") or "").strip(),
						  "article_reparation": (m.get("article_reparation") or "").strip(), "partenaire": int(m.partenaire or 0),
						  "hors_zone": int(m.hors_zone or 0), "secteurs": m.secteurs or "", "groupes": liste(m.groupes),
						  "site_tableau": int(m.site_tableau if m.get("site_tableau") is not None else 1)}
		for g in machines[code]["groupes"]:
			groupes.setdefault(g, code)
	out = {"actif": int(d.get("actif_commandes") or 0), "taux": float(d.get("taux_reduction") or 0),
		   "article_generale": (d.get("article_generale") or "").strip() or None, "machines": machines, "groupes": groupes,
		   "combinaisons": {cle_combinaison(c.codes): c.mode for c in d.get("combinaisons") or [] if c.codes},
		   "publier": int(d.get("publier_tarifs") or 0), "conditions": d.get("conditions_site") or DEFAUT_CONDITIONS,
		   "delai_site": int(d.get("delai_site_jours") or 0) or None,
		   "texte_generale": " ".join((d.get("texte_generale_site") or "").split()) or None}
	frappe.local._regles_installation = out
	return out


def est_installation(code: str | None, r: dict) -> bool:
	"""Une ligne gérée par ce calcul : l'article d'une machine ou l'installation générale. Les autres mains d'œuvre
	(M-I-Mit3 d'un mitigeur…) ne sont ni retirées ni déclencheuses."""
	return bool(code) and (code == r.get("article_generale")
						   or code in {m["article_installation"] for m in r["machines"].values() if m["article_installation"]})


def prix_des_articles(r: dict, liste_prix: str | None) -> dict:
	from customization_app.frais_livraison import prix_article, regles as regles_livraison

	codes = {m["article_installation"] for m in r["machines"].values() if m["article_installation"]}
	if r["article_generale"]:
		codes.add(r["article_generale"])
	# Main d'œuvre : un seul prix, celui de « Vente standard » (prix_services) — la liste de la commande en secours.
	listes = [x for x in (regles_livraison().get("liste_prix_site"), liste_prix) if x]
	out = {}
	for c in codes:
		p = None
		for l in listes:
			if frappe.db.exists("Item Price", {"item_code": c, "price_list": l, "selling": 1}):
				p = prix_article(c, l)
				break
		out[c] = p
	return out


def _infos_articles(codes) -> dict:
	"""{article: {name, item_group, classe}} ; une variante sans classe prend celle de son modèle (le champ, ajouté après
	coup, n'est pas dans les champs recopiés aux variantes)."""
	a_classe = frappe.get_meta("Item").has_field(CHAMP_CLASSE)
	champs = ["name", "item_group", "variant_of"] + ([CHAMP_CLASSE] if a_classe else [])
	infos = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", list(set(codes)) or [""]]}, fields=champs)}
	modeles = {i.variant_of for i in infos.values() if a_classe and i.variant_of and not i.get(CHAMP_CLASSE)}
	if modeles:
		classes = dict(frappe.get_all("Item", filters={"name": ["in", list(modeles)]}, fields=["name", CHAMP_CLASSE],
									  as_list=True))
		for i in infos.values():
			if i.variant_of in classes and not i.get(CHAMP_CLASSE):
				i[CHAMP_CLASSE] = classes[i.variant_of]
	return infos


def qtes_commande(doc, r: dict) -> dict:
	lignes = [l for l in (doc.get("items") or []) if l.item_code and not est_installation(l.item_code, r)]
	infos = _infos_articles([l.item_code for l in lignes])
	q = {}
	for l in lignes:
		i = infos.get(l.item_code) or {}
		code = code_machine(i.get("item_group"), i.get(CHAMP_CLASSE), r["groupes"])
		if code:
			q[code] = q.get(code, 0.0) + float(l.qty or 0)
	return resoudre_uv(q)


def article_main_oeuvre(item_code: str, service: str = "installation", r: dict | None = None) -> str | None:
	"""L'article de main d'œuvre d'un appareil pour un service (installation, entretien, réparation), selon sa classe
	ou son groupe ; None si ce n'est pas une machine ou si l'article manque (à créer)."""
	r = r or regles()
	i = _infos_articles([item_code]).get(item_code) or {}
	code = code_machine(i.get("item_group"), i.get(CHAMP_CLASSE), r["groupes"])
	if code == UV_SELON:  # 12 W hors commande : toute la maison
		code = UV_GRAND
	m = r["machines"].get(code) if code else None
	return (m or {}).get(SERVICES.get(service, "article_installation")) or None


# ── Commande ─────────────────────────────────────────────────────────────────

def _nouvelle_ligne(doc, code: str, qte: float):
	from frappe.utils import nowdate

	ligne = {"item_code": code, "qty": qte, CHAMP_LIGNE: 1}
	if frappe.get_meta(doc.doctype + " Item").has_field("delivery_date"):  # pas sur la ligne de devis
		ligne["delivery_date"] = next((l.delivery_date for l in doc.items if l.get("delivery_date")), None) \
			or doc.get("delivery_date") or nowdate()
	return doc.append("items", ligne)


def _retirer(doc, lignes) -> bool:
	if not lignes:
		return False
	ids = {id(l) for l in lignes}
	doc.items = [l for l in doc.items if id(l) not in ids]
	for i, l in enumerate(doc.items, 1):
		l.idx = i
	return True


def arrondir_installation(c: dict, frais_km: float = 0.0) -> dict:
	"""Main d'œuvre + km hors zone arrondis au dinar SUPÉRIEUR (sa règle du 04/12/2026, « l'arrondi partout »). L'écart
	va sur UNE unité de main d'œuvre (une ligne de quantité 1, détachée d'une ligne de plusieurs appareils au besoin) ;
	les km gardent quantité et prix. → `c` avec lignes et total arrondis (+ `exact`), ou `c` tel quel. PURE."""
	from customization_app.frais_livraison import arrondir_dinar

	if c.get("statut") != "ok" or not c.get("lignes"):
		return c
	exact = _r(float(c["total"]) + float(frais_km or 0))
	ecart = _r(arrondir_dinar(exact) - exact)
	if ecart <= 0.0005:
		return c
	lignes = [dict(l) for l in c["lignes"]]
	i = next((k for k, l in enumerate(lignes) if float(l["qte"]) == 1), None)
	if i is None:
		k = next((k for k, l in enumerate(lignes) if float(l["qte"]) > 1), None)
		if k is None:
			return c
		lignes[k] = {**lignes[k], "qte": float(lignes[k]["qte"]) - 1}
		lignes.insert(k, {**lignes[k], "qte": 1.0})
		i = k
	lignes[i] = {**lignes[i], "prix": _r(float(lignes[i]["prix"]) + ecart)}
	return {**c, "lignes": lignes, "total": _r(float(c["total"]) + ecart), "exact": exact}


def poser_lignes(doc, c: dict, km: int | None, prix_km: float, r: dict, article_km: str) -> bool:
	"""Met les lignes d'installation (et les km hors zone posés par ce calcul) d'accord avec `c`. → True si changé."""
	from customization_app import frais_livraison as FL

	change = False
	# L'installation remplace la livraison : les lignes posées par le calcul de livraison s'en vont.
	change |= _retirer(doc, [l for l in doc.items if l.get(FL.CHAMP_LIGNE)
							 and l.item_code in (FL.regles()["article_livraison"], article_km)])
	actuelles = [l for l in doc.items if est_installation(l.item_code, r)]
	voulu = sorted((l["article"], float(l["qte"]), _r(l["prix"])) for l in c["lignes"])
	etat = sorted((l.item_code, float(l.qty or 0), FL._prix_de_base_ligne(l)) for l in actuelles)
	if etat != voulu:
		restantes = list(actuelles)
		for a, q, p in [(l["article"], float(l["qte"]), _r(l["prix"])) for l in c["lignes"]]:
			l = next((x for x in restantes if x.item_code == a), None)
			if l is not None:
				restantes.remove(l)
			else:
				l = _nouvelle_ligne(doc, a, q)
			l.qty = q
			FL._poser_prix(doc, l, p)
			l.set(CHAMP_LIGNE, 1)
		_retirer(doc, restantes)
		change = True
	nos_km = [l for l in doc.items if l.item_code == article_km and l.get(CHAMP_LIGNE)]
	if km:
		l = nos_km[0] if nos_km else None
		neuve = l is None
		if neuve:
			l, change = _nouvelle_ligne(doc, article_km, km), True
		if neuve or float(l.qty or 0) != km or abs(FL._prix_de_base_ligne(l) - _r(prix_km)) > 0.0005:
			l.qty = km
			FL._poser_prix(doc, l, prix_km)
			change = True
		change |= _retirer(doc, nos_km[1:])
	else:
		change |= _retirer(doc, nos_km)
	return change


def recalculer(doc) -> dict:
	"""Calcule et pose l'installation sur `doc` (sans condition d'enregistrement : le hook et le portail l'appellent).
	→ le calcul, avec `detail` complet (zone, km, alertes)."""
	from customization_app import frais_livraison as FL
	from customization_app.zones_intervention import LIVRAISON_SEULE, zone_adresse, zone_ville

	r = regles()
	prix = prix_des_articles(r, doc.get("selling_price_list"))
	c = calculer(qtes_commande(doc, r), r["machines"], r["combinaisons"], prix, r["taux"], r["article_generale"])
	if c["statut"] == "classer":
		infos = _infos_articles([l.item_code for l in doc.items if l.item_code])
		selon = {k for k, m in r["machines"].items() if m["mode"] == MODE_SELON}
		a_classer = sorted({l.item_code for l in doc.items if l.item_code in infos and code_machine(
			infos[l.item_code].get("item_group"), infos[l.item_code].get(CHAMP_CLASSE), r["groupes"]) in selon})
		c = {**c, "detail": c["detail"] + " " + _("Articles : {0}.").format(", ".join(a_classer))}
	if c["statut"] != "ok":
		doc.set(CHAMP_CALCUL, c["detail"])
		return c
	adresse = FL.adresse_du_document(doc)
	# La ville choisie dans la calculatrice passe avant l'adresse (autre lieu, ou prospect sans adresse).
	choix = FL.ville_choisie(doc)
	zone = zone_ville(*choix) if choix else zone_adresse(adresse)
	codes = [k for k, v in qtes_commande(doc, r).items() if v > 0]
	article_km = FL.regles()["article_km"]
	km, prix_km, morceaux = None, 0.0, [c["detail"]]
	if zone["statut"] == LIVRAISON_SEULE:
		km_main = [l for l in doc.items if l.item_code == article_km and not l.get(CHAMP_LIGNE) and not l.get(FL.CHAMP_LIGNE)]
		if km_main:
			morceaux.append(_("Hors zone : km saisis à la main sur la ligne {0} ({1} km), gardés.").format(
				article_km, _q(sum(float(l.qty or 0) for l in km_main))))
		else:
			d = FL.km_document(doc)
			km_reels = km_aller_retour(d["km"]) if d else None
			prix_km = FL.prix_article(article_km, FL.regles()["liste_prix_site"]) or \
				FL.prix_article(article_km, doc.get("selling_price_list"))
			# Frais km plafonnés (réglage « Règles de livraison », 500 DT) : moins de km facturés.
			plafond = FL.regles().get("plafond_km") or 0
			km = FL.km_factures(km_reels, prix_km, plafond)
			if km:
				morceaux.append(_("Hors zone : + {0} km aller-retour × {1} DT = {2} DT ({3}).").format(
					km_reels, _dt(prix_km), _dt(km_reels * prix_km), d["source"]))
				if km != km_reels:
					morceaux.append(_("Frais km plafonnés à {0} DT : {1} km facturés au lieu de {2}.").format(
						_dt(plafond), _q(km), km_reels))
			else:
				morceaux.append(_("Hors zone : km aller-retour à saisir (adresse sans position ni ville connue)."))
	elif zone["statut"]:
		morceaux.append(_("Zone : {0}{1}.").format(zone["statut"], (" (" + zone["secteur"] + ")") if zone.get("secteur") and
												   zone["secteur"] != "Hors Secteur" else ""))
	morceaux += alertes_zone(zone, codes, r["machines"])
	arrondi = arrondir_installation(c, (km or 0) * prix_km)
	if arrondi is not c:
		c = arrondi
		morceaux.append(_("Arrondi au dinar supérieur : {0} DT (main d’œuvre{1}).").format(
			_dt(float(c["total"]) + (km or 0) * prix_km), _(" + km") if km else ""))
	detail = "\n".join(morceaux)
	c = {**c, "detail": detail, "km": km, "prix_km": prix_km, "zone": zone["statut"],
		 "alertes": alertes_zone(zone, codes, r["machines"])}
	if not int(doc.get(CHAMP_AUTO) if doc.get(CHAMP_AUTO) is not None else 1):
		doc.set(CHAMP_CALCUL, detail + "\n" + _("Calcul automatique décoché : la saisie est gardée."))
		return {**c, "change": False}
	c["change"] = poser_lignes(doc, c, km, prix_km, r, article_km)
	doc.set(CHAMP_CALCUL, detail)
	return c


def appliquer_sur_commande(doc, method=None):
	"""Hook Sales Order / Quotation `before_validate` (voir le module) ; aussi l'aperçu de la calculatrice
	(`doc.flags.apercu_services`, sans enregistrement ; `doc.flags.ajouter_installation` : l'installation demandée d'un
	bouton, sans ligne M-I-… encore). → le calcul, ou None quand l'installation ne s'applique pas."""
	if doc.doctype not in DOCTYPES or doc.docstatus != 0:
		return None
	force = bool(doc.flags.get("calcul_installation"))
	apercu = bool(doc.flags.get("apercu_services"))
	if not (force or apercu) and doc.get("_action") != "save":
		return None
	if frappe.flags.in_patch or frappe.flags.in_import or frappe.flags.in_migrate:
		return None
	if (doc.get("woocommerce_id") and not force) or not doc.meta.has_field(CHAMP_AUTO):
		return None
	if not frappe.db.exists("DocType", REGLAGE):
		return None
	r = regles()
	if not (force or r["actif"]) or not r["machines"]:
		return None
	if not (force or doc.flags.get("ajouter_installation")) and \
			not any(est_installation(l.item_code, r) for l in doc.get("items") or []):
		return None
	c = recalculer(doc)
	if c.get("change") and not frappe.flags.in_test and not apercu:
		frappe.msgprint(_("Installation recalculée — {0}").format(c["detail"].replace("\n", " ")), alert=True, indicator="blue")
	return c


# ── Le site ──────────────────────────────────────────────────────────────────

def contenu_site() -> dict:
	"""Les machines installables pour le site (frais_livraison.contenu_site) : le site reconnaît une machine par la
	catégorie PRINCIPALE du produit (= son groupe d'article, catégorie posée par la synchro des articles). Les prix de
	main d'œuvre ne partent que si « Publier les tarifs » est coché. Hors zone (sa demande du 03/12/2026 nuit) :
	installation proposée au panier pour les machines « hors zone », avec les km aller-retour (cart.travel)."""
	from customization_app.frais_livraison import prix_article, regles as regles_livraison

	if not frappe.db.exists("DocType", REGLAGE):
		return {}
	r = regles()
	rl = regles_livraison()
	prix = prix_des_articles(r, rl.get("liste_prix_site"))
	# Entretien / réparation (sa demande du 03/12/2026 nuit) : affichés SEULEMENT dans le tableau de la page « Zones et
	# tarifs » (ni panier ni fiche produit) ; zones de nos techniciens et du partenaire — hors zone : installation seule.
	codes_er = {m.get(SERVICES[s]) for m in r["machines"].values() for s in ("entretien", "réparation") if m.get(SERVICES[s])}
	prix_er = dict(prix, **{c: (prix_article(c, rl.get("liste_prix_site")) or None) for c in codes_er})
	offre = offre_panier(r, prix, prix_article(rl["article_km"], rl["liste_prix_site"]) or 0.0,
						 rl.get("plafond_km") or 0.0) if r["publier"] else None
	classes_selon = {m["code"]: classes_des_groupes(m["groupes"]) for m in r["machines"].values() if m["mode"] == MODE_SELON}
	fourchettes = {k: fourchette(v, r, prix) for k, v in classes_selon.items()}
	# Hors zone : seulement les classes dont la machine se déplace (bi-osmose 10" = osmoseur domestique : non).
	fourchettes_hz = {k: fourchette(classes_hors_zone(v, r["machines"]), r, prix) for k, v in classes_selon.items()}
	generale = r["article_generale"]
	machines = []
	for m in r["machines"].values():
		if m["mode"] == MODE_AUCUNE:
			continue
		article = m["article_installation"]
		dispo = m["mode"] == MODE_INSTALLATION and bool(article) and prix.get(article) is not None
		etat = ("quote" if m["mode"] == MODE_DEVIS else "by_product" if m["mode"] == MODE_SELON
				else "available" if dispo else "not_yet")
		de, jusqu = fourchettes.get(m["code"], (None, None))
		machines.append({
			"code": m["code"], "label": m["libelle"],
			"installation": etat,
			"price": _r(prix[article]) if (dispo and r["publier"]) else None,
			# Page « Zones et tarifs » : ligne du tableau (dans l'ordre du réglage) ; « selon l'appareil » = fourchette
			# des prix des classes de ses produits (bi-osmose 50 à 500…).
			"table": bool(m["site_tableau"]),
			"partner_zone": bool(m["partenaire"]), "out_of_zone": bool(m["hors_zone"]),
			"sectors": liste(m["secteurs"]) or None,
			"categories": [{"item_group": g, "category_id": frappe.db.get_value("Item Group", g, "custom_woocommerce_id") or None}
						   for g in m["groupes"]],
		})
		# Absents (jamais null) hors fourchette : le site les veut numériques s'ils sont là.
		if de is not None and jusqu is not None and r["publier"]:
			machines[-1].update({"price_from": _r(de), "price_to": _r(jusqu)})
		de, jusqu = fourchettes_hz.get(m["code"], (None, None))
		if de is not None and jusqu is not None and r["publier"] and m["hors_zone"]:
			machines[-1].update({"out_of_zone_price_from": _r(de), "out_of_zone_price_to": _r(jusqu)})
		for service, cle in (("entretien", "maintenance"), ("réparation", "repair")):
			if not r["publier"]:
				break
			champ = SERVICES[service]
			if m["mode"] == MODE_SELON:
				de, jusqu = fourchette(classes_selon.get(m["code"]), r, prix_er, champ)
				if de is not None and jusqu is not None:
					machines[-1].update({cle + "_price_from": _r(de), cle + "_price_to": _r(jusqu)})
			elif m.get(champ) and prix_er.get(m[champ]) is not None:
				machines[-1][cle + "_price"] = _r(prix_er[m[champ]])
	return {"conditions": r["conditions"], "prices_published": bool(r["publier"]), "labour_only": True,
			"detection": "product_class_then_primary_category",
			"out_of_zone": {"services": ["installation"], "show_travel_price": bool(offre and offre.get("travel"))},
			# maintenance_price / repair_price (ou _from / _to) des machines : tableau de « Zones et tarifs » seulement.
			"maintenance_repair": {"zones": ["team", "partner"], "shown_on": "zones_page_table"},
			# Délai ANNONCÉ (sa règle du 03/12/2026 : techniciens et partenaire, au moins N jours ouvrés).
			"min_delay_working_days": r["delai_site"],
			"general": ({"label": "Installation générale", "text": r["texte_generale"],
						 "price": _r(prix.get(generale)) if (r["publier"] and prix.get(generale) is not None) else None}
						if (generale and r["texte_generale"]) else None),
			"machines": machines, "products": produits_classes(),
			# Panier du site : « Installation à domicile » à la place de la livraison (sa demande du 03/12/2026).
			"cart": offre}


# Paniers d'exemple calculés par ERPNext : le site rejoue son calcul dessus à l'import du paquet et n'offre
# l'installation que s'il retrouve les mêmes montants.
EXEMPLES_PANIER = ({"OD": 1}, {"OD": 2}, {"OD": 3}, {"OD": 1, "PF": 1}, {"AD": 1, "PF": 1}, {"AD": 1, "OD": 1, "PF": 1},
				   {"OC": 1, "PF": 2}, {"OC": 1, "OD": 1}, {"OI": 1, "OD": 1}, {"AD": 2, "PF": 2}, {"AD": 1, "OI": 1},
				   {"AD": 1, "OI": 1, "PF": 1}, {"AD_IND": 1, "OD": 1}, {"AD_IND": 2}, {"UV": 1, "OD": 1}, {"UV_G": 1},
				   {"FONT": 1})
# Hors zone : (machines, km ALLER de la ville). 800 km : plafond des frais km atteint.
EXEMPLES_DEPLACEMENT = (({"OI": 1}, 364.1), ({"AD": 1, "OI": 1}, 120.4), ({"OC": 1}, 62.5), ({"AD": 2}, 800))


def offre_panier(r: dict, prix: dict, prix_km: float = 0.0, plafond_km: float = 0.0) -> dict:
	"""Ce qu'il faut au site pour proposer « Installation à domicile (livraison comprise) » dans le panier, avec le
	MÊME calcul que la commande ERPNext (calculer) : réduction, combinaisons, installation générale, exemples. Hors zone
	(zone « none », sa demande du 03/12/2026 nuit) : seulement si chaque machine est « hors zone », + km aller-retour
	(frais_deplacement) ; sans prix du km, pas d'offre hors zone. PURE. Totaux (main d'œuvre + déplacement) arrondis au
	dinar supérieur (sa règle du 04/12/2026) : `rounding`."""
	from customization_app.frais_livraison import arrondir_dinar

	pg = prix.get(r["article_generale"]) if r["article_generale"] else None
	exemples = []
	for q in EXEMPLES_PANIER:
		if not all(c in r["machines"] for c in q):
			continue
		c = calculer(dict(q), r["machines"], r["combinaisons"], prix, r["taux"], r["article_generale"])
		if c["statut"] == "ok":
			exemples.append({"machines": dict(q), "total": arrondir_dinar(c["total"])})
	hors_zone = [k for k, m in r["machines"].items() if int(m.get("hors_zone") or 0)]
	deplacement = None
	if prix_km and hors_zone:
		deplacement = {"zone": "none", "machines": hors_zone, "per_km": _r(prix_km),
					   "distance": "round_trip_from_store", "km_rounding": "one_way_nearest_then_double",
					   "km_fee_max": _r(plafond_km) or None, "label": _("Déplacement"),
					   # Sa décision du 03/12/2026 nuit : ce client choisit son jour en ligne (portail, journée entière d'un
					   # technicien, à partir du délai d'installation). À afficher DÈS le choix dans le panier.
					   "online_booking": True,
					   "booking_text": _("Après votre commande, vous choisissez en ligne votre jour d’installation, à partir "
										 "de {0} jours ouvrés, selon nos disponibilités : un technicien vous est réservé "
										 "toute la journée.").format(r.get("delai_site") or 3),
					   "examples": []}
		for q, km in EXEMPLES_DEPLACEMENT:
			if not all(c in hors_zone for c in q):
				continue
			c = calculer(dict(q), r["machines"], r["combinaisons"], prix, r["taux"], r["article_generale"])
			kf, frais = frais_deplacement(km, prix_km, plafond_km)
			if c["statut"] == "ok" and kf:
				deplacement["examples"].append({"machines": dict(q), "km_one_way": km, "travel_km": kf,
												"travel_fee": frais, "labour": c["total"],
												"total": arrondir_dinar(c["total"] + frais)})
	return {
		"method_title": _("Installation à domicile (livraison comprise)"),
		"zones": ["team", "partner"] + (["none"] if deplacement else []),
		"travel": deplacement,
		"discount_percent": float(r["taux"] or 0),
		"general_price": _r(pg) if pg is not None else None,
		"combinations": [{"machines": [c for c in cle if c != AUTRES], "with_others": AUTRES in cle,
						  "mode": "general" if mode == GENERALE else "per_appliance"}
						 for cle, mode in r["combinaisons"].items()],
		"examples": exemples,
		# Le total retenu (main d'œuvre + déplacement) est arrondi au dinar supérieur, comme la livraison.
		"rounding": "up_to_dinar",
	}


def installation_depuis_site(doc, montant_site, methode: str | None = None, km=None) -> dict:
	"""Commande du site livrée avec « Installation à domicile » (appelé par la synchro woocommerce_fusion, avant
	l'insertion) : les lignes de main d'œuvre du calcul ERPNext, au montant payé sur le site (un écart est porté sur la
	première ligne et écrit dans « Calcul de l'installation ») ; règlement « A la livraison », livraison par notre
	équipe. Calcul impossible (appareil sur devis, à classer…) : une ligne d'installation générale au montant du site.
	Hors zone (`km` : km aller-retour facturés par le site, méta `_aqua_install_km`) : + une ligne de km (F-km) au prix
	du km ; l'écart éventuel reste sur la première ligne de main d'œuvre."""
	from customization_app import frais_livraison as FL

	r = regles()
	montant_site = _r(montant_site)
	# Même date, et même TYPE, que les lignes déjà posées : la synchro les date en texte (add_days d'une chaîne) ; une
	# date Python à côté fait planter validate_delivery_date d'ERPNext (max() entre date et str) — vu à l'import réel.
	date = next((l.delivery_date for l in doc.items if l.get("delivery_date")), None) or doc.get("delivery_date") \
		or frappe.utils.nowdate()
	km = _r(km) if km and float(km) > 0 else 0.0
	article_km = FL.regles()["article_km"] if km else None
	prix_km = (FL.prix_article(article_km, FL.regles()["liste_prix_site"]) or 0.0) if km else 0.0
	frais_km = _r(km * prix_km) if km and prix_km else 0.0
	if km and not (prix_km and frais_km < montant_site):
		km = frais_km = 0.0  # pas de prix du km (ou km plus chers que le tout) : tout reste sur la main d'œuvre
	c = calculer(qtes_commande(doc, r), r["machines"], r["combinaisons"], prix_des_articles(r, doc.get("selling_price_list")),
				 r["taux"], r["article_generale"]) if r["machines"] else {"statut": "aucune", "detail": ""}
	if c["statut"] == "ok":
		lignes = [dict(l) for l in c["lignes"]]
		attendu = _r(c["total"] + frais_km)
		ecart = _r(montant_site - attendu)
		detail = _("Commande du site, {0} : {1}").format(methode or _("installation à domicile"), c["detail"])
		if abs(ecart) >= 0.001:
			lignes[0]["prix"] = _r(lignes[0]["prix"] + ecart / float(lignes[0]["qte"] or 1))
			if abs(montant_site - FL.arrondir_dinar(attendu)) < 0.001:
				# Le site arrondit au dinar supérieur, comme ERPNext (04/12/2026) : pas un écart à vérifier.
				detail += " " + _("Arrondi au dinar supérieur : {0} DT.").format(_dt(montant_site))
			else:
				detail += " " + _("Montant payé sur le site gardé : {0} DT (calcul ERPNext {1} DT) — vérifier les prix du site.").format(
					_dt(montant_site), _dt(FL.arrondir_dinar(attendu)))
	else:
		lignes = [{"article": r["article_generale"] or "M-I-OD", "qte": 1.0, "prix": _r(montant_site - frais_km)}]
		detail = _("Commande du site, {0} : calcul impossible ({1}) — montant du site sur une seule ligne, à revoir.").format(
			methode or _("installation à domicile"), c.get("detail") or c["statut"])
	if km:
		lignes.append({"article": article_km, "qte": km, "prix": prix_km})
		detail += "\n" + _("Hors zone : + {0} km aller-retour × {1} DT = {2} DT (distance du site).").format(
			_q(km), _dt(prix_km), _dt(frais_km))
		detail += "\n" + _("Hors zone : le client choisit sa journée sur le portail de rendez-vous (journée entière d’un technicien).")
	for l in lignes:
		doc.append("items", {"item_code": l["article"], "qty": l["qte"], "rate": l["prix"], "delivery_date": date,
							 CHAMP_LIGNE: 1})
	if doc.meta.has_field(CHAMP_AUTO):
		doc.set(CHAMP_AUTO, 0)  # le montant payé sur le site fait foi : pas de recalcul aux enregistrements suivants
	if doc.meta.has_field(CHAMP_CALCUL):
		doc.set(CHAMP_CALCUL, detail)
	if doc.meta.has_field("custom_livraison_equipe"):
		doc.custom_livraison_equipe = 1
	return {"statut": c["statut"], "lignes": lignes, "detail": detail}


def fourchette(classes, r: dict, prix: dict, champ: str = "article_installation") -> tuple:
	"""(prix le plus bas, le plus haut) des classes données (Domestique / Commercial / Industriel), au prix du service
	(`champ` : article d'installation, d'entretien, de réparation) de la machine de chaque classe ; (None, None) si
	aucune n'a de prix."""
	valeurs = []
	for c in classes or ():
		m = r["machines"].get(CLASSES.get(c) or "")
		p = prix.get(m.get(champ)) if m and m.get(champ) else None
		if p is not None:
			valeurs.append(p)
	return (min(valeurs), max(valeurs)) if valeurs else (None, None)


def tarifs_par_service(liste_prix: str) -> dict:
	"""Les prix de main d'œuvre par appareil pour le portail de rendez-vous, les MÊMES que le site : {service: [{nom,
	prix}]}, service = « Installation », « Entretien », « Réparation ». Installation : les lignes du tableau du site,
	dans son ordre, puis l'installation générale ; « selon le modèle » (bi-osmose, fontaine) = fourchette « 50 à 500 ».
	Prix de la liste donnée (celle du site)."""
	from customization_app.frais_livraison import prix_article

	r = regles()
	if not r["machines"]:
		return {}
	codes = {m.get(c) for m in r["machines"].values() for c in SERVICES.values() if m.get(c)} | {r["article_generale"]}
	prix = {c: (prix_article(c, liste_prix) or None) for c in codes if c}
	classes = {k: classes_des_groupes(m["groupes"]) for k, m in r["machines"].items() if m["mode"] == MODE_SELON}
	out = {}
	for service, champ in (("Installation", "article_installation"), ("Entretien", "article_entretien"),
						   ("Réparation", "article_reparation")):
		lignes = []
		for k, m in r["machines"].items():
			if m["mode"] in (MODE_AUCUNE, MODE_DEVIS) or (champ == "article_installation" and not m["site_tableau"]):
				continue
			if m["mode"] == MODE_SELON:
				de, jusqu = fourchette(classes.get(k), r, prix, champ)
				if de is not None:
					lignes.append({"nom": m["libelle"], "prix": _nombre(de) if de == jusqu else
								   _("{0} à {1}").format(_nombre(de), _nombre(jusqu)), "min": de})
			elif prix.get(m.get(champ)):
				lignes.append({"nom": m["libelle"], "prix": _nombre(prix[m[champ]]), "min": prix[m[champ]]})
		if champ == "article_installation" and r["texte_generale"] and prix.get(r["article_generale"]):
			lignes.append({"nom": _("Installation générale"), "prix": _nombre(prix[r["article_generale"]]),
						   "min": prix[r["article_generale"]], "aide": r["texte_generale"]})
		out[service] = lignes
	return out


def regles_en_clair(r: dict, prix: dict) -> list:
	"""Les règles de prix et de zone de la main d'œuvre, en phrases courtes, pour l'assistant du portail (il ne
	calcule rien : le montant exact d'une commande vient de l'écran). PURE."""
	out = [_("Prix de main d’œuvre seule, à régler au technicien ; les pièces sont facturées en plus.")]
	if r.get("taux"):
		t = _nombre(r["taux"])
		out.append(_("Le même appareil en plusieurs exemplaires : le premier plein prix, chacun des suivants −{0} %.").format(t))
		out.append(_("Plusieurs appareils différents installés ensemble : chacun à son prix, −{0} % sur le total, jamais "
					 "plus que l’installation générale.").format(t))
	pg = prix.get(r.get("article_generale"))
	if pg and r.get("texte_generale"):
		out.append(_("Installation générale ({0} DT) : {1}").format(_nombre(pg), r["texte_generale"]))
	m = r["machines"]
	p_uv = prix.get((m.get(UV) or {}).get("article_installation"))
	p_uvg = prix.get((m.get(UV_GRAND) or {}).get("article_installation"))
	if p_uv and p_uvg:
		out.append(_("Filtre UV : {0} DT sur un osmoseur domestique (6 W) ; {1} DT pour un filtre de toute la maison "
					 "(16 W et plus) ; 12 W : {0} DT avec un osmoseur domestique, sinon {1} DT.").format(
			_nombre(p_uv), _nombre(p_uvg)))
	if any(x["mode"] == MODE_SELON for x in m.values()):
		out.append(_("Bi-osmose et fontaine : le prix dépend du modèle (osmoseur domestique, commercial ou industriel)."))
	if r.get("delai_site"):
		out.append(_("Installation au plus tôt {0} jours ouvrés après la demande (samedi et dimanche non comptés), "
					 "avec nos techniciens comme avec le technicien partenaire.").format(r["delai_site"]))
	sans_partenaire = [x["libelle"] for x in m.values() if x["mode"] == MODE_INSTALLATION and not x.get("partenaire")]
	if sans_partenaire:
		out.append(_("Pas d’installation par le technicien partenaire pour : {0}.").format(", ".join(sans_partenaire)))
	limites = [x["libelle"] for x in m.values() if x["mode"] == MODE_INSTALLATION and liste(x.get("secteurs"))]
	if limites:
		out.append(_("Installé seulement dans une partie de la zone de nos techniciens : {0} (le portail le dit ; sinon, "
					 "appeler le magasin).").format(", ".join(limites)))
	return out


def appareils_de_la_commande(commande: str) -> list:
	"""Les appareils à installer d'une commande, en clair (« Osmoseur domestique × 2 »)."""
	r = regles()
	if not r["machines"]:
		return []
	q = qtes_commande(frappe.get_doc("Sales Order", commande), r)
	return [r["machines"][c]["libelle"] + (" × %s" % _q(n) if n != 1 else "") for c, n in q.items()
			if n > 0 and c in r["machines"]]


def _nombre(v) -> str:
	"""50.0 → « 50 », 7.5 → « 7,5 »."""
	return ("%.3f" % float(v)).rstrip("0").rstrip(".").replace(".", ",")


def zone_installation_refusee(commande: str, adresse: str | None) -> list:
	"""Les appareils de la commande qu'on n'installe pas à cette adresse (partenaire, secteurs permis), d'après les
	mêmes règles que la commande ERPNext (alertes_zone) : leurs libellés, [] = tout est installable."""
	from customization_app.zones_intervention import zone_adresse

	r = regles()
	if not r["machines"] or not commande:
		return []
	so = frappe.get_doc("Sales Order", commande)
	zone = zone_adresse(adresse)
	return [r["machines"][c]["libelle"] for c, q in qtes_commande(so, r).items()
			if q > 0 and c in r["machines"] and alertes_zone(zone, [c], r["machines"])]


def classes_hors_zone(classes, machines: dict) -> set:
	"""Les classes (Domestique / Commercial / Industriel) dont la machine s'installe hors zone. PURE."""
	return {c for c in classes or () if int((machines.get(CLASSES.get(c) or "") or {}).get("hors_zone") or 0)}


def classes_des_groupes(groupes) -> set:
	"""Les classes (« Main d'œuvre comme ») des articles actifs de ces groupes ; une variante sans classe prend celle de
	son modèle. « Pas une machine » et les articles non classés ne comptent pas."""
	if not groupes or not frappe.get_meta("Item").has_field(CHAMP_CLASSE):
		return set()
	lignes = frappe.db.sql(
		"""select distinct coalesce(nullif(i.{c}, ''), (select t.{c} from tabItem t where t.name = i.variant_of)) classe
		   from tabItem i where i.disabled = 0 and i.has_variants = 0 and i.item_group in %(g)s""".format(c=CHAMP_CLASSE),
		{"g": tuple(groupes)})
	return {l[0] for l in lignes if l[0] in CLASSES}


def produits_classes() -> list:
	"""Les produits dont la classe passe avant la catégorie (champ « Main d'œuvre comme ») : {sku, product_id, machine}
	— machine None = pas une machine (pièce) : le site n'y propose aucune installation."""
	if not frappe.get_meta("Item").has_field(CHAMP_CLASSE) or not frappe.db.table_exists("Item WooCommerce Server"):
		return []
	r = regles()
	uv = tuple(g for g, code in r["groupes"].items() if code == UV) or ("",)
	lignes = frappe.db.sql(
		"""select name, item_group, classe, wc from (
		     select i.name, i.item_group,
		       coalesce(nullif(i.{c}, ''), (select t.{c} from tabItem t where t.name = i.variant_of)) classe,
		       (select s.woocommerce_id from `tabItem WooCommerce Server` s
		        where s.parent = i.name and ifnull(s.woocommerce_id, '') != '' order by s.idx limit 1) wc
		     from tabItem i where i.disabled = 0) x
		   where ifnull(classe, '') != '' or item_group in %(uv)s order by name""".format(c=CHAMP_CLASSE),
		{"uv": uv}, as_dict=True)
	out = []
	for l in lignes:
		code = code_machine(l.item_group, l.classe, r["groupes"])
		# 12 W : le site ne voit pas le reste de la commande → prix « toute la maison » annoncé (jamais moins que facturé).
		ligne = {"sku": l.name, "product_id": l.wc or None, "machine": UV_GRAND if code == UV_SELON else code}
		if code == UV_SELON:  # panier : avec un osmoseur domestique, c'est le prix « sur osmoseur »
			ligne["machine_with_domestic"] = UV
		out.append(ligne)
	return out
