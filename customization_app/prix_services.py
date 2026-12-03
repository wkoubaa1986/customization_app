"""Main d'œuvre et livraison : UN prix, le même dans toutes les listes de vente (sa règle du 03/12/2026).

On ne travaille que le prix de la liste de référence (« Vente standard », celle du réglage de vente) ; les autres
listes de vente actives le recopient à l'enregistrement. Refusés : un autre prix tapé dans une autre liste, un prix
réservé à un client, une promotion (Pricing Rule) qui viserait ces articles.

Périmètre : les articles des groupes GROUPES (et de leurs sous-groupes), sauf HORS_REGLE. PAS « Echange » (différences
de prix entre deux produits, un prix par liste) ni « Contrats de maintenance » (désactivés, « pas pour le moment »),
rangés eux aussi sous « Services & Interventions ». Le calcul de `a_corriger` est pur : tests/test_prix_services.py.
"""
from __future__ import annotations

import frappe
from frappe import _

GROUPES = ("Main d’œuvre", "Livraison")
# « Autre Divers » (A-D) : divers articles et accessoires de raccordement, au prix de gros proposé selon la liste (sa
# précision du 03/12/2026) — ce n'est pas de la main d'œuvre : il garde un prix par liste.
HORS_REGLE = {"A-D"}
TOLERANCE = 0.0005


def a_corriger(lignes: list, reference: str, listes) -> tuple:
	"""PURE. `lignes` : les prix de vente de l'article sans client, [{name, price_list, price_list_rate}].
	→ (prix de référence ou None, [(name, prix)] à corriger, [liste] où créer le prix). Rien à faire sans prix de
	référence."""
	refs = [l for l in lignes if l["price_list"] == reference]
	if not refs:
		return None, [], []
	prix = float(refs[0]["price_list_rate"] or 0)
	corriger, creer = [], []
	for liste in listes:
		if liste == reference:
			continue
		siennes = [l for l in lignes if l["price_list"] == liste]
		if not siennes:
			creer.append(liste)
		corriger += [(l["name"], prix) for l in siennes if abs(float(l["price_list_rate"] or 0) - prix) > TOLERANCE]
	return prix, corriger, creer


# ── Lectures ─────────────────────────────────────────────────────────────────

def liste_reference() -> str:
	return frappe.db.get_single_value("Selling Settings", "selling_price_list") or "Vente standard"


def listes_vente() -> list:
	return frappe.get_all("Price List", filters={"selling": 1, "enabled": 1}, pluck="name", order_by="name")


def _bornes(groupe):
	return frappe.db.get_value("Item Group", groupe, ["lft", "rgt"], as_dict=True)


def groupes_services() -> set:
	"""GROUPES et leurs sous-groupes."""
	memo = getattr(frappe.local, "_groupes_services", None)
	if memo is None:
		memo = set()
		for g in GROUPES:
			b = _bornes(g)
			if b:
				memo |= set(frappe.get_all("Item Group", filters={"lft": [">=", b.lft], "rgt": ["<=", b.rgt]}, pluck="name"))
		frappe.local._groupes_services = memo
	return memo


def est_service(item_code: str | None) -> bool:
	if not item_code or item_code in HORS_REGLE:
		return False
	return frappe.db.get_value("Item", item_code, "item_group") in groupes_services()


def _lignes(item_code: str) -> list:
	return frappe.db.sql(
		"""select name, price_list, price_list_rate from `tabItem Price`
		   where item_code = %s and selling = 1 and ifnull(customer, '') = '' order by valid_from desc, modified desc""",
		item_code, as_dict=True)


def _dt(v) -> str:
	return ("%.3f" % float(v or 0)).replace(".", ",")


# ── Item Price ───────────────────────────────────────────────────────────────

def verifier_prix(doc, method=None):
	"""Item Price (validate) : un prix de main d'œuvre / livraison se change dans la liste de référence seulement."""
	if not doc.selling or frappe.flags.prix_services_copie or not est_service(doc.item_code):
		return
	ref = liste_reference()
	if doc.customer:
		frappe.throw(_("{0} : la main d’œuvre et la livraison ont le même prix pour tous, pas de prix réservé à un "
					   "client.").format(doc.item_code))
	if doc.price_list == ref or doc.price_list not in listes_vente():
		return
	prix = next((float(l.price_list_rate or 0) for l in _lignes(doc.item_code) if l.price_list == ref), None)
	if prix is None:
		frappe.throw(_("{0} : saisissez le prix dans « {1} », les autres listes le recopient.").format(doc.item_code, ref))
	if abs(float(doc.price_list_rate or 0) - prix) > TOLERANCE:
		frappe.throw(_("{0} : la main d’œuvre et la livraison ont le même prix dans toutes les listes. Changez-le dans "
					   "« {1} » ({2} DT aujourd’hui), les autres listes suivent.").format(doc.item_code, ref, _dt(prix)))


def recopier(doc, method=None):
	"""Item Price (on_update, création comprise) : le prix de référence part dans les autres listes de vente."""
	if (not doc.selling or doc.customer or frappe.flags.prix_services_copie or doc.price_list != liste_reference()
			or not est_service(doc.item_code)):
		return
	n = aligner_article(doc.item_code, uom=doc.uom)
	if n and not (frappe.flags.in_patch or frappe.flags.in_migrate or frappe.flags.in_import):
		frappe.msgprint(_("{0} : prix recopié dans {1} autre(s) liste(s).").format(doc.item_code, n), alert=True)


def aligner_article(item_code: str, uom: str | None = None) -> int:
	"""Les autres listes de vente prennent le prix de référence de l'article. → nombre de listes changées."""
	ref = liste_reference()
	prix, corriger, creer = a_corriger(_lignes(item_code), ref, listes_vente())
	if prix is None:
		return 0
	listes = set()
	frappe.flags.prix_services_copie = True
	try:
		for nom, p in corriger:
			d = frappe.get_doc("Item Price", nom)
			d.price_list_rate = p
			d.flags.ignore_permissions = True
			d.save()
			listes.add(d.price_list)
		for liste in creer:
			d = frappe.new_doc("Item Price")
			d.update({"item_code": item_code, "price_list": liste, "price_list_rate": prix, "selling": 1,
					  "uom": uom or frappe.db.get_value("Item", item_code, "stock_uom")})
			d.flags.ignore_permissions = True
			d.insert()
			listes.add(liste)
	finally:
		frappe.flags.prix_services_copie = False
	return len(listes)


def poser_prix_reference(item_code: str, prix: float) -> bool:
	"""Pose le prix de l'article dans la liste de référence (créé s'il manque) ; les autres listes suivent (recopier).
	→ True si changé."""
	liste = liste_reference()
	nom = frappe.db.get_value("Item Price", {"item_code": item_code, "price_list": liste, "selling": 1,
											 "customer": ["is", "not set"]}, "name")
	if nom:
		d = frappe.get_doc("Item Price", nom)
		if abs(float(d.price_list_rate or 0) - prix) <= TOLERANCE:
			return False
		d.price_list_rate = prix
	else:
		d = frappe.new_doc("Item Price")
		d.update({"item_code": item_code, "price_list": liste, "price_list_rate": prix, "selling": 1,
				  "uom": frappe.db.get_value("Item", item_code, "stock_uom")})
	d.flags.ignore_permissions = True
	d.save()
	return True


def aligner_tout() -> dict:
	"""Tous les articles de la règle (actifs) : {article: listes changées}, seulement ceux qui ont changé."""
	groupes = list(groupes_services())
	out = {}
	if not groupes:
		return out
	for code in frappe.get_all("Item", filters={"item_group": ["in", groupes], "disabled": 0}, pluck="name", order_by="name"):
		if code in HORS_REGLE:
			continue
		n = aligner_article(code)
		if n:
			out[code] = n
	return out


# ── Promotions ───────────────────────────────────────────────────────────────

def verifier_promotion(doc, method=None):
	"""Pricing Rule (validate) : pas de promotion qui toucherait la main d'œuvre ou la livraison. Un groupe qui CONTIENT
	les services (« Tous les Groupes d'Articles ») les toucherait aussi : ERPNext applique une règle de groupe à tous
	ses sous-groupes."""
	if not doc.selling or doc.disable:
		return
	visees = []
	if doc.apply_on == "Item Code":
		visees = [r.item_code for r in doc.get("items") or [] if est_service(r.item_code)]
	elif doc.apply_on == "Item Group":
		services = [b for b in (_bornes(g) for g in GROUPES) if b]
		for r in doc.get("item_groups") or []:
			b = _bornes(r.item_group) if r.item_group else None
			if r.item_group in groupes_services() or (b and any(b.lft <= s.lft and b.rgt >= s.rgt for s in services)):
				visees.append(r.item_group)
	if visees:
		frappe.throw(_("Pas de promotion sur la main d’œuvre ni sur la livraison : même prix pour tous. Retirez {0} "
					   "(choisissez des groupes de produits).").format(", ".join(visees)))
