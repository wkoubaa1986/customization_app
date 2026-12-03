"""Classe de main d'œuvre des appareils (sa règle du 03/12/2026, voir installation_commande).

- Article : champ « Main d'œuvre comme » (Domestique, Commercial, Industriel, Pas une machine), après le groupe.
- Proposé là où ça se lit (seulement s'il est vide) : fontaines « mini » = domestique, autres fontaines = commercial,
  pièces du groupe Fontaines = pas une machine ; bi-osmose à membranes 4021 / 4040 / 8040 = industriel. Les osmoseurs
  commerciaux (10" = domestique, sinon commercial) et les bi-osmoses 10" / 20" restent à classer par lui : la taille
  des filtres n'est écrite nulle part.
- Réglage « Règles d'installation » : fontaine et bi-osmose en « Selon l'appareil » ; articles d'entretien et de
  réparation de chaque machine posés là où ils sont vides.
"""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

GROUPES_CLASSES = ("Fontaines", "Appareils commerciaux", "Bi-osmose")


def execute():
	from customization_app import installation_commande as IC

	create_custom_fields({"Item": [{
		"fieldname": IC.CHAMP_CLASSE, "fieldtype": "Select", "label": "Main d’œuvre comme",
		"options": "\n" + "\n".join(list(IC.CLASSES) + [IC.PAS_MACHINE]), "insert_after": "item_group",
		"module": "Customize erpnext", "translatable": 0,
		"depends_on": "eval:%s.includes(doc.item_group) || doc.%s" % (list(GROUPES_CLASSES), IC.CHAMP_CLASSE),
		"description": "Installation, entretien et réparation au prix de l’osmoseur domestique, commercial ou "
					   "industriel. Vide = selon le groupe de l’article.",
	}]}, ignore_validate=True)
	frappe.clear_cache(doctype="Item")

	for i in frappe.get_all("Item", filters={"item_group": ["in", ["Fontaines", "Bi-osmose"]]},
							fields=["name", "item_group", "item_name", "description", IC.CHAMP_CLASSE]):
		if i.get(IC.CHAMP_CLASSE):
			continue
		classe = IC.proposer_classe(i.item_group, i.item_name, i.description)
		if classe:
			frappe.db.set_value("Item", i.name, IC.CHAMP_CLASSE, classe, update_modified=False)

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
