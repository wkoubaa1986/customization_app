"""Ses règles du 03/12/2026 (soir) :
- filtre UV : 6 W sur osmoseur = 30 DT (M-I-UV) ; 16 W et plus = toute la maison, 150 DT (nouvel article M-I-UV-G,
  machine UV_G) ; 12 W = 30 DT avec un appareil domestique dans la commande, sinon 150 DT (classe vide = « selon la
  commande »). Les filtres UV reçoivent leur classe d'après leur puissance, seulement s'ils n'en ont pas.
- installation générale seulement pour adoucisseur + osmoseur industriel, ou adoucisseur industriel avec d'autres
  appareils (« AD + OI + AUTRES », « AD_IND + AUTRES ») ; les autres combinaisons : une par appareil, −10 %.
"""
import re

import frappe

ARTICLE_UV_G, NOM_UV_G, PRIX_UV_G = "M-I-UV-G", "Installation filtre UV toute la maison", 150
PAR_APPAREIL_DESORMAIS = ("OC + PF", "OI + PF", "AD + OD + PF", "AD + OC", "AD + OC + PF")
REMPLACEES = ("AD + OI", "AD + OI + PF")
NOUVELLES = ("AD + OI + AUTRES", "AD_IND + AUTRES")


def _classe_uv(nom):
	"""Lampe de rechange = pièce ; filtre : 6 W sur osmoseur, 12 W selon la commande (""), 16 W et plus toute la maison."""
	if re.search(r"\blamp", nom or "", re.I):
		return "Pas une machine"
	if not re.search(r"filtre", nom or "", re.I):
		return None
	m = re.search(r"(\d+)\s*w\b", nom or "", re.I)
	if not m:
		return None
	w = int(m.group(1))
	return "Domestique" if w <= 6 else "" if w <= 12 else "Commercial"


def execute():
	from customization_app import installation_commande as IC
	from customization_app.patches.prix_services_decembre_2026 import _creer_article
	from customization_app.prix_services import poser_prix_reference

	if not frappe.db.exists("DocType", IC.REGLAGE):
		return
	for dt in ("regle_installation_machine", "regle_installation_combinaison", "regles_installation"):
		frappe.reload_doc("customize_erpnext", "doctype", dt)

	if not frappe.db.exists("Item", ARTICLE_UV_G) and frappe.db.exists("Item", "M-I-Ad"):
		_creer_article(ARTICLE_UV_G, NOM_UV_G)
	if frappe.db.exists("Item", ARTICLE_UV_G):
		poser_prix_reference(ARTICLE_UV_G, float(PRIX_UV_G))

	d = frappe.get_single(IC.REGLAGE)
	lignes = {(m.code or "").strip().upper(): m for m in d.get("machines") or []}
	uv = lignes.get(IC.UV)
	if uv and uv.libelle == "Filtre UV":
		uv.libelle = "Filtre UV sur osmoseur"
	g = lignes.get(IC.UV_GRAND)
	if not g and uv:
		g = d.append("machines", {"code": IC.UV_GRAND, "libelle": "Filtre UV toute la maison", "mode": IC.MODE_INSTALLATION,
								  "partenaire": uv.partenaire, "hors_zone": uv.hors_zone, "secteurs": uv.secteurs,
								  "groupes": "", "site_tableau": 0})
		# juste après le filtre UV
		machines = [m for m in d.machines if m is not g]
		machines.insert(machines.index(uv) + 1, g)
		for i, m in enumerate(machines, 1):
			m.idx = i
		d.machines = machines
	if g and not g.article_installation and frappe.db.exists("Item", ARTICLE_UV_G):
		g.article_installation = ARTICLE_UV_G

	combis = {IC.cle_combinaison(c.codes): c for c in d.get("combinaisons") or []}
	for codes in PAR_APPAREIL_DESORMAIS:
		c = combis.get(IC.cle_combinaison(codes))
		if c and c.mode == IC.GENERALE:
			c.mode = IC.PAR_APPAREIL
	for codes in REMPLACEES:
		c = combis.get(IC.cle_combinaison(codes))
		if c and c.mode == IC.GENERALE:
			d.remove(c)
	for codes in NOUVELLES:
		c = combis.get(IC.cle_combinaison(codes))
		if not c:
			d.append("combinaisons", {"codes": codes, "mode": IC.GENERALE, "note": "Sa règle du 03/12/2026"})
		elif not c.note:  # déjà posée par le réglage initial (prod) : même note que sur le dev
			c.note = "Sa règle du 03/12/2026"
	d.flags.ignore_permissions = True
	d.save()

	# Classe des filtres UV d'après leur puissance (jamais une classe déjà posée).
	groupes_uv = [x for x in IC.liste(uv.groupes)] if uv else []
	for i in frappe.get_all("Item", filters={"item_group": ["in", groupes_uv or [""]], "variant_of": ["is", "not set"]},
							fields=["name", "item_name", IC.CHAMP_CLASSE + " as classe"]):
		classe = _classe_uv(i.item_name or i.name)
		if i.classe or not classe:
			continue
		for code in [i.name] + frappe.get_all("Item", filters={"variant_of": i.name}, pluck="name"):
			frappe.db.set_value("Item", code, IC.CHAMP_CLASSE, classe, update_modified=False)
		frappe.get_doc("Item", i.name).add_comment("Info", "Main d’œuvre comme : {0} (filtre UV, sa règle du 03/12/2026).".format(classe))
	frappe.local._regles_installation = None
	frappe.db.commit()
