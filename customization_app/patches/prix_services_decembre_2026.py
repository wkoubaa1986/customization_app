"""Ses prix de main d'œuvre du 03/12/2026 (page « Prix de main d'œuvre et de livraison »), liste de référence « Vente
standard » ; les autres listes de vente prennent le même prix (prix_services).

- Prix changés : adoucisseur, osmoseur commercial (réparation), osmoseur industriel, porte-filtre (installation),
  installation générale, lavage adoucisseur.
- Nouveaux articles (sur le modèle de M-I-Ad : groupe « Main d’œuvre », Unité, TVA 19 %) : adoucisseur industriel et
  filtre UV, installation / entretien / réparation ; posés sur leur machine dans « Règles d'installation ».
- « Publier les tarifs » coché : le site affiche les prix d'INSTALLATION (sa décision, pas l'entretien ni la réparation).
"""
import frappe

PRIX = {"M-I-Ad": 150, "M-E-Ad": 50, "M-R-Ad": 100, "M-R-OC": 100, "M-I-OI": 500, "M-E-OI": 100, "M-R-OI": 250,
		"M-I-PF": 70, "M-I-G": 700, "Lav-Ad": 200}
NOUVEAUX = {
	"M-I-AdI": ("Installation Adoucisseur Industriel", 500), "M-E-AdI": ("Entretien Adoucisseur Industriel", 100),
	"M-R-AdI": ("Réparation Adoucisseur Industriel", 250),
	"M-I-UV": ("Installation Filtre UV", 30), "M-E-UV": ("Entretien Filtre UV", 15), "M-R-UV": ("Réparation Filtre UV", 20),
}
MACHINES = {"AD_IND": ("M-I-AdI", "M-E-AdI", "M-R-AdI"), "UV": ("M-I-UV", "M-E-UV", "M-R-UV")}
MODELE = "M-I-Ad"


def _creer_article(code, nom):
	m = frappe.get_doc("Item", MODELE)
	d = frappe.new_doc("Item")
	d.update({"item_code": code, "item_name": nom, "description": nom, "item_group": m.item_group,
			  "stock_uom": m.stock_uom, "is_stock_item": 0, "include_item_in_manufacturing": m.include_item_in_manufacturing,
			  "is_sales_item": 1, "is_purchase_item": m.is_purchase_item, "grant_commission": m.grant_commission})
	for t in m.get("taxes") or []:
		d.append("taxes", {"item_tax_template": t.item_tax_template, "tax_category": t.tax_category,
						   "valid_from": t.valid_from, "minimum_net_rate": t.minimum_net_rate,
						   "maximum_net_rate": t.maximum_net_rate})
	for x in m.get("item_defaults") or []:
		d.append("item_defaults", {"company": x.company, "default_warehouse": x.default_warehouse})
	d.flags.ignore_permissions = True
	d.insert()
	if d.name != code:  # série de nommage : on garde le code voulu
		frappe.rename_doc("Item", d.name, code, force=True)


def execute():
	from customization_app import installation_commande as IC
	from customization_app.prix_services import aligner_tout, poser_prix_reference

	if not frappe.db.exists("Item", MODELE):
		return
	for code, (nom, _p) in NOUVEAUX.items():
		if not frappe.db.exists("Item", code):
			_creer_article(code, nom)
	for code, prix in list(PRIX.items()) + [(c, p) for c, (_n, p) in NOUVEAUX.items()]:
		if frappe.db.exists("Item", code):
			poser_prix_reference(code, float(prix))  # on_update : prix_services.recopier aligne les autres listes

	if frappe.db.exists("DocType", IC.REGLAGE):
		d = frappe.get_single(IC.REGLAGE)
		for m in d.get("machines") or []:
			arts = MACHINES.get((m.code or "").strip().upper())
			if not arts:
				continue
			for champ, art in zip(("article_installation", "article_entretien", "article_reparation"), arts):
				if not m.get(champ):
					m.set(champ, art)
		# Sa décision (03/12/2026) : les prix d'installation s'affichent sur le site (installation seulement).
		d.publier_tarifs = 1
		d.flags.ignore_permissions = True
		d.save()
	aligner_tout()
	frappe.db.commit()
