"""Calculatrice « Livraison et main d’œuvre » sous le tableau des articles — commande client ET devis (04/12/2026).

Sa demande : « le calcul se fait de la même façon sur devis et commande ; il se déclenche s'il y a un article M-I ou Liv ;
la calculatrice s'affiche en dessous du tableau d'articles ; elle applique le calcul en suivant les quantités de la commande
ou du devis selon les règles définies et l'adresse de livraison du client ; l'utilisateur a la main pour changer l'adresse
de livraison ou le montant de la livraison ou de la main d'œuvre (geste commercial) ».

AUCUNE règle ici : l'écran envoie le document tel qu'il est à l'écran (pas encore enregistré), le serveur joue sur une
COPIE les deux mêmes calculs que l'enregistrement — installation_commande puis frais_livraison, en mode aperçu
(`doc.flags.apercu_services`) — et rend :
  - `lignes` : ce qui change dans le tableau (lignes Liv / F-km / main d'œuvre d'installation mises à jour, ajoutées —
    complètes, comme si l'article avait été choisi —, retirées) ; l'écran les pose sans rien enregistrer ;
  - `entete` : le détail du calcul gardé sur le document ;
  - `resume` : ce que montre la calculatrice (lieu et zone, livraison, installation, montants calculés et posés).
L'enregistrement refait exactement le même calcul (filet de sécurité) : devis, commande et site restent alignés.

Le devis devenu commande garde ses lignes ET ses cases « calcul automatique » (un geste commercial du devis tient).
"""
from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import flt

from customization_app import frais_livraison as FL
from customization_app import installation_commande as IC

DOCTYPES = ("Sales Order", "Quotation")
AUTO_LIVRAISON = "custom_livraison_auto"
# Ce qui peut changer sur une ligne posée par un calcul.
CHAMPS_LIGNE = ("qty", "stock_qty", "price_list_rate", "discount_percentage", "discount_amount", "margin_type",
				"margin_rate_or_amount", "rate_with_margin", "rate", FL.CHAMP_LIGNE, IC.CHAMP_LIGNE,
				"custom_prix_avant_carte", "custom_prix_avec_carte")
CHAMPS_ENTETE = ("custom_livraison_calcul", "custom_livraison_montant", "custom_livraison_km", IC.CHAMP_CALCUL)
# Champs d'une ligne neuve qui ne partent pas à l'écran (l'écran donne les siens).
HORS_LIGNE = {"name", "parent", "parentfield", "parenttype", "idx", "docstatus", "doctype", "owner", "creation",
			  "modified", "modified_by", "__islocal", "__unsaved"}


def _r(v) -> float:
	return round(float(v or 0) + 1e-9, 3)


def _etat(l) -> tuple:
	return tuple((c, l.get(c)) for c in CHAMPS_LIGNE)


def _verifier_droit(d):
	if d.doctype not in DOCTYPES:
		frappe.throw(_("Calculatrice : commande client ou devis seulement."))
	if not frappe.has_permission(d.doctype, "create" if d.is_new() else "write"):
		frappe.throw(_("Pas d’autorisation sur ce document."), frappe.PermissionError)


def _completer(d, nouvelles):
	"""Une ligne posée par un calcul, complète comme si l'article avait été choisi à l'écran (désignation, unité,
	entrepôt, comptes…) : ERPNext le ferait à l'enregistrement ; l'écran en a besoin tout de suite. Les prix déjà posés
	ne sont pas touchés (ERPNext ne remplit que les champs vides)."""
	if not nouvelles:
		return
	toutes = d.items
	d.items = nouvelles
	try:
		d.set_missing_item_details()
	finally:
		d.items = toutes


def _partie(l, rl: dict, art_installation: set) -> str | None:
	if l.item_code == rl["article_livraison"] or (l.item_code == rl["article_km"] and l.get(FL.CHAMP_LIGNE)):
		return "livraison"
	if l.item_code in art_installation or (l.item_code == rl["article_km"] and l.get(IC.CHAMP_LIGNE)):
		return "installation"
	return None


def _lieu(d) -> dict:
	from customization_app.zones_intervention import zone_adresse, zone_ville

	adresse = FL.adresse_du_document(d)
	choix = FL.ville_choisie(d)
	if choix:
		# Une ville choisie dans la calculatrice passe avant l'adresse du client (`choisie` : à le dire à l'écran).
		g, v = choix
		return {"adresse": adresse, "gouvernorat": g, "ville": v, "texte": "%s, %s" % (v, g), "choisie": True,
				"zone": zone_ville(g, v)}
	if adresse:
		a = frappe.db.get_value("Address", adresse, ["address_title", "address_line1", "city", "state", "custom_state_s"],
								as_dict=True) or frappe._dict()
		gouv = a.get("custom_state_s") or a.get("state")
		return {"adresse": adresse, "texte": ", ".join(x for x in (a.get("city"), gouv) if x) or a.get("address_line1")
				or adresse, "rue": a.get("address_line1"), "zone": zone_adresse(adresse)}
	return {"adresse": None, "gouvernorat": d.get(FL.CHAMP_GOUVERNORAT), "ville": None, "texte": "", "zone": None}


def resume(d, inst: dict | None, liv: dict | None) -> dict:
	"""Ce que montre la calculatrice, d'après le document APRÈS les calculs."""
	rl, ri = FL.regles(), IC.regles()
	art_inst = {m["article_installation"] for m in ri["machines"].values() if m["article_installation"]}
	if ri["article_generale"]:
		art_inst.add(ri["article_generale"])
	pose = {"livraison": 0.0, "installation": 0.0}
	for l in d.items:
		p = _partie(l, rl, art_inst)
		if p:
			pose[p] += FL._prix_de_base_ligne(l) * flt(l.qty)
	out = {"lieu": _lieu(d), "livraison": None, "installation": None,
		   "codes": {"livraison": rl["article_livraison"], "km": rl["article_km"], "installation": sorted(art_inst)},
		   "regles": {"livraison": bool(int(rl["actif_commandes"] or 0)), "installation": bool(ri["actif"] and ri["machines"])},
		   "avec_installation": any((l.item_code or "").startswith("M-I-") for l in d.items),
		   # Un appareil que les règles d'installation connaissent (le bouton « Ajouter l'installation » n'apparaît que là).
		   "installables": any(q > 0 and (ri["machines"].get(code) or {}).get("mode") != IC.MODE_AUCUNE
							   for code, q in IC.qtes_commande(d, ri).items())}
	if not liv and pose["livraison"] > 0.0005:
		# Une ligne Livraison tapée à la main à côté d'une installation : gardée (seules les lignes posées par le calcul
		# s'en vont), comptée et montrée telle quelle.
		out["livraison_main"] = _r(pose["livraison"])
	if liv:
		eq = liv.get("equipe")
		alertes = []
		if eq:
			# Le tarif de notre utilitaire : notre équipe livre (frais_livraison.marquer_livraison_equipe).
			alertes.append(_("Livrée par notre équipe (notre utilitaire), pas par Aramex."))
			if eq.get("avertissement"):
				alertes.append(eq["avertissement"])
		out["livraison"] = {"cas": liv["cas"], "calcul": _r(liv["total"]), "pose": _r(pose["livraison"]),
							"detail": liv["detail"], "auto": bool(liv.get("auto")),
							"km": liv.get("km_reels") or liv.get("km"), "source_km": liv.get("source_km"),
							"equipe": eq, "alertes": alertes,
							# Client pro (sa règle du 04/12/2026) : groupe, Aramex ou notre équipe, nombre de colis.
							"pro": liv.get("pro"), "colis": liv.get("colis")}
	if liv:
		out["mode"] = mode_livraison(d, rl)
	if inst:
		km_frais = flt(inst.get("km")) * flt(inst.get("prix_km"))
		out["installation"] = {"statut": inst["statut"], "calcul": _r(flt(inst.get("total")) + km_frais),
							   "pose": _r(pose["installation"]), "detail": inst.get("detail") or "",
							   "auto": bool(int(d.get(IC.CHAMP_AUTO) if d.get(IC.CHAMP_AUTO) is not None else 1)),
							   "alertes": inst.get("alertes") or []}
	return out


def mode_livraison(d, rl: dict) -> dict:
	"""Le choix « Livraison Aramex » / « Notre équipe » en tête de la calculatrice (sa demande du 04/12/2026), avec ce que
	chacun change au calcul, en clair. Aramex = termes « Livraison Aramex » ; notre équipe = tout autre terme (« A la
	livraison » quand on quitte Aramex : notre livreur encaisse)."""
	dt = FL._dt
	groupe = FL.groupe_pro(d, rl)
	if groupe:
		aramex = _("Aramex livre et encaisse : {0} DT par colis, sans réduction selon le montant ; un article lourd : "
				   "tarif lourd (ou notre équipe si elle coûte moins cher).").format(dt(rl["pro_prix_colis"]))
		equipe = _("Notre équipe livre et encaisse : {0} DT + km dans le Grand Tunis, {1} DT + km ailleurs, quel que soit "
				   "le contenu.").format(dt(rl["pro_forfait_grand_tunis"]), dt(rl["pro_forfait_ailleurs"]))
	else:
		aramex = _("Aramex livre et encaisse : {0} DT, {1} DT dès {2} DT d’articles, gratuite dès {3} DT ; lourds et "
				   "volumineux à part (notre utilitaire livre les lourds s’il coûte moins cher).").format(
			dt(rl["frais_normal"]), dt(rl["frais_reduit"]), dt(rl["seuil_reduction"]), dt(rl["seuil_gratuite"]))
		equipe = _("Notre équipe livre et encaisse : même tarif qu’avec Aramex.")
	return {"aramex": d.get("payment_terms_template") == FL.TERMES_ARAMEX, "pro": groupe,
			"termes_aramex": FL.TERMES_ARAMEX, "termes_equipe": FL.TERMES_EQUIPE,
			"texte_aramex": aramex, "texte_equipe": equipe}


@frappe.whitelist()
def calculer(doc, ajouter=None):
	"""Le calcul de la livraison et de l'installation du document tel qu'il est à l'écran (rien n'est enregistré).
	`ajouter` : « livraison » ou « installation », demandée d'un bouton de la calculatrice."""
	d = frappe.get_doc(frappe.parse_json(doc))
	_verifier_droit(d)
	if d.docstatus != 0:
		return {"lecture": True}
	if d.get("woocommerce_id"):
		return {"site": True}
	avant = {l.name: _etat(l) for l in d.items if l.name}
	d.flags.apercu_services = True
	if ajouter == "livraison":
		d.flags.ajouter_livraison = True
	elif ajouter == "installation":
		d.flags.ajouter_installation = True
	inst = IC.appliquer_sur_commande(d)
	liv = FL.appliquer_sur_commande(d)

	restantes = {l.name for l in d.items if l.name}
	retrait = [n for n in avant if n not in restantes]
	ajout = [l for l in d.items if not l.name or l.name not in avant]
	_completer(d, ajout)
	maj = []
	for l in d.items:
		if l.get("item_code") and (l in ajout or (l.name in avant and _etat(l) != avant[l.name])):
			l.stock_qty = flt(l.qty) * flt(l.get("conversion_factor") or 1)
		if l.name in avant and l not in ajout and _etat(l) != avant[l.name]:
			maj.append({"name": l.name, "champs": {c: l.get(c) for c in CHAMPS_LIGNE if l.meta.has_field(c)}})
	nouvelles = []
	for l in ajout:
		x = l.as_dict(convert_dates_to_str=True, no_nulls=True)
		nouvelles.append({k: v for k, v in x.items() if k not in HORS_LIGNE and not isinstance(v, list)})
	return {
		"change": bool(maj or nouvelles or retrait),
		"lignes": {"maj": maj, "ajout": nouvelles, "retrait": retrait},
		"entete": {c: d.get(c) for c in CHAMPS_ENTETE if d.meta.has_field(c)},
		"resume": resume(d, inst, liv),
	}


@frappe.whitelist()
def adresses(party_type, party):
	"""Les adresses du client (ou du prospect d'un devis) que l'utilisateur peut lire, adresse de livraison d'abord."""
	if not (party_type and party) or party_type not in ("Customer", "Lead", "Prospect"):
		return []
	noms = frappe.get_all("Dynamic Link", filters={"link_doctype": party_type, "link_name": party, "parenttype": "Address"},
						  pluck="parent")
	if not noms:
		return []
	return frappe.get_list("Address", filters={"name": ["in", noms], "disabled": 0},
						   fields=["name", "address_title", "address_line1", "city", "state", "custom_state_s",
								   "custom_secteur", "is_shipping_address", "is_primary_address"],
						   order_by="is_shipping_address desc, is_primary_address desc, modified desc", limit=50)


@frappe.whitelist()
def villes():
	"""Gouvernorats et villes de la table du réglage « Règles de livraison » (la même liste que le site)."""
	out = {}
	for x in frappe.get_all("Regle Livraison Ville", filters={"parent": FL.REGLAGE, "parenttype": FL.REGLAGE},
							fields=["gouvernorat", "ville"], order_by="gouvernorat asc, ville asc"):
		if x.gouvernorat and x.ville:
			out.setdefault(x.gouvernorat, []).append(x.ville)
	return out
