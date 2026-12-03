"""Règles d'installation (03/12/2026) : champs de la commande et réglage initial (ses choix de la page « Main d'œuvre :
tes choix »).

- Commande client : « Calcul automatique de l'installation » (cochée par défaut) et le détail du calcul, visibles dès
  qu'une ligne de main d'œuvre d'installation (M-I-…) est là ; ligne de commande : la marque des lignes posées par le
  calcul (une ligne F-km saisie à la main n'est jamais touchée).
- Le réglage reçoit ses machines, ses combinaisons, la réduction (10 %), l'installation générale (M-I-G) et le texte
  des conditions, seulement s'il est vide. Tarifs non publiés sur le site (à étudier avec lui).
"""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

AVEC_INSTALLATION = "eval:doc.custom_installation_calcul || (doc.items || []).some(l => (l.item_code || '').startsWith('M-I-'))"


def execute():
	from customization_app import installation_commande as IC

	create_custom_fields({
		"Sales Order": [
			{"fieldname": IC.CHAMP_AUTO, "fieldtype": "Check", "label": "Calcul automatique de l’installation",
			 "default": "1", "no_copy": 1, "insert_after": "custom_livraison_calcul", "module": "Customize erpnext",
			 "depends_on": AVEC_INSTALLATION,
			 "description": "Décochée (ou prix d’une installation retapé) : la main d’œuvre saisie est gardée."},
			{"fieldname": IC.CHAMP_CALCUL, "fieldtype": "Small Text", "label": "Calcul de l’installation",
			 "read_only": 1, "no_copy": 1, "insert_after": IC.CHAMP_AUTO, "module": "Customize erpnext",
			 "depends_on": "eval:doc.custom_installation_calcul"},
		],
		"Sales Order Item": [
			{"fieldname": IC.CHAMP_LIGNE, "fieldtype": "Check", "label": "Ligne posée par le calcul de l’installation",
			 "read_only": 1, "hidden": 1, "no_copy": 1, "insert_after": "custom_ligne_livraison_auto",
			 "module": "Customize erpnext"},
		],
	}, ignore_validate=True)

	d = frappe.get_single(IC.REGLAGE)
	if not d.get("machines"):
		for m in IC.DEFAUT_MACHINES:
			ligne = dict(m)
			# Articles créés par des patchs plus loin (AdI, UV…) : vides ici, sinon le lien refuse l'enregistrement.
			for champ in ("article_installation", "article_entretien", "article_reparation"):
				if ligne.get(champ) and not frappe.db.exists("Item", ligne[champ]):
					ligne[champ] = ""
			d.append("machines", ligne)
	if not d.get("combinaisons"):
		for c in IC.DEFAUT_COMBINAISONS:
			d.append("combinaisons", c)
	if not d.get("conditions_site"):
		d.conditions_site = IC.DEFAUT_CONDITIONS
	if not d.get("article_generale") and frappe.db.exists("Item", "M-I-G"):
		d.article_generale = "M-I-G"
	if d.get("taux_reduction") in (None, ""):
		d.taux_reduction = 10
	d.flags.ignore_permissions = True
	d.save()
	frappe.db.commit()

	# Frais km plafonnés à 500 DT (sa règle du 03/12/2026), dans le réglage de la livraison qui porte l'article des km.
	# get_single_value rend 0.0 pour une valeur absente : on regarde la ligne elle-même (0 voulu = sans plafond).
	if not frappe.db.sql("select 1 from `tabSingles` where doctype = 'Regles Livraison' and field = 'plafond_km'"
						 " and ifnull(value, '') != ''"):
		frappe.db.set_single_value("Regles Livraison", "plafond_km", 500)
		frappe.db.commit()
