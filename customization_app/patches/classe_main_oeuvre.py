"""Classe de main d'œuvre des appareils (sa règle du 03/12/2026, voir installation_commande).

- Article : champ « Main d'œuvre comme » (Domestique, Commercial, Industriel, Pas une machine), après le groupe.
- Proposé là où ça se lit (seulement s'il est vide) : fontaines « mini » = domestique, autres fontaines = commercial,
  pièces du groupe Fontaines = pas une machine ; bi-osmose à membranes 4021 / 4040 / 8040 = industriel.
- Puis SES réponses (CHOIX, taille des filtres, écrite nulle part) : osmoseurs commerciaux 10" = domestique, sinon
  commercial ; bi-osmoses 10" = domestique, 20" = commercial.
- Réglage « Règles d'installation » : fontaine et bi-osmose en « Selon l'appareil » ; articles d'entretien et de
  réparation de chaque machine posés là où ils sont vides.
"""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

GROUPES_CLASSES = ("Fontaines", "Appareils commerciaux", "Bi-osmose")
# Ses réponses du 03/12/2026 (page « Prix de main d'œuvre et de livraison », taille des filtres) : elles priment.
CHOIX = {
	"AP-SM-5-200GPD": "Domestique", "AP-SM-5-300GPD": "Domestique", "AP-SM-5-400GPD": "Domestique",
	"AP-SM-5-600GPD": "Domestique", "AP-STDS-5-400GPD": "Commercial", "AP-STDS-5-800GPD": "Commercial",
	"AP-BF-TDS-5-800GPD": "Commercial", "AP-BF-TDS-5-1200GPD": "Commercial", "AP-BF-TDS2-5-1500GPD": "Commercial",
	"AP-SM-6-Bi2-75GPD": "Domestique", "AP-SM-6-Bi2-200GPD": "Commercial", "AP-SM-6-Bi2-300GPD": "Commercial",
	"AP-SM-6-Bi2-400GPD": "Commercial", "AP-SM-6-Bi2-600GPD": "Commercial",
	"FF-5-75GPD": "Commercial",  # grande fontaine, confirmé
	# Porte-filtres d'osmoseur domestique : achetés comme pièces de rechange (sa précision) — pas de main d'œuvre.
	"P-F-10'-O": "Pas une machine", "P-F-10'-T": "Pas une machine",
}


def execute():
	from customization_app import installation_commande as IC

	r = IC.regles() if frappe.db.exists("DocType", IC.REGLAGE) else {"groupes": {}, "machines": {}}
	groupes = sorted(set(GROUPES_CLASSES) | {g for g, c in r["groupes"].items()
											  if (r["machines"].get(c) or {}).get("mode") != IC.MODE_AUCUNE})
	create_custom_fields({"Item": [{
		"fieldname": IC.CHAMP_CLASSE, "fieldtype": "Select", "label": "Main d’œuvre comme",
		"options": "\n" + "\n".join(list(IC.CLASSES) + [IC.PAS_MACHINE]), "insert_after": "item_group",
		"module": "Customize erpnext", "translatable": 0,
		"depends_on": "eval:%s.includes(doc.item_group) || doc.%s" % (groupes, IC.CHAMP_CLASSE),
		"description": "Installation, entretien et réparation au prix de l’osmoseur domestique, commercial ou "
					   "industriel. « Pas une machine » : une pièce, sans main d’œuvre. Vide = selon le groupe de "
					   "l’article.",
	}]}, ignore_validate=True)
	frappe.clear_cache(doctype="Item")

	for i in frappe.get_all("Item", filters={"item_group": ["in", groupes or [""]]},
							fields=["name", "item_group", "item_name", "description", IC.CHAMP_CLASSE]):
		if i.get(IC.CHAMP_CLASSE):
			continue
		classe = IC.proposer_classe(i.item_group, i.item_name, i.description)
		if classe:
			frappe.db.set_value("Item", i.name, IC.CHAMP_CLASSE, classe, update_modified=False)
	for code, classe in CHOIX.items():
		if frappe.db.exists("Item", code):
			frappe.db.set_value("Item", code, IC.CHAMP_CLASSE, classe, update_modified=False)

	if frappe.db.exists("DocType", IC.REGLAGE):
		defauts = {m["code"]: m for m in IC.DEFAUT_MACHINES}
		d = frappe.get_single(IC.REGLAGE)
		for m in d.get("machines") or []:
			ref = defauts.get((m.code or "").strip().upper())
			if not ref:
				continue
			if ref["mode"] == IC.MODE_SELON and m.mode == IC.MODE_INSTALLATION and not m.article_installation:
				m.mode = IC.MODE_SELON
			for champ in ("article_entretien", "article_reparation"):
				if not m.get(champ) and ref.get(champ) and frappe.db.exists("Item", ref[champ]):
					m.set(champ, ref[champ])
		d.flags.ignore_permissions = True
		d.save()
	frappe.db.commit()
