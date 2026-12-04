"""Calculatrice « Livraison et main d’œuvre » (04/12/2026, calculatrice_services) : champs de la commande ET du devis.

- La calculatrice (champ HTML) sous le tableau des articles ; la ville du chiffrage, choisie dans la calculatrice, qui
  passe AVANT l'adresse (chiffrer un autre lieu que l'adresse du client, ou un prospect sans adresse).
- Le devis reçoit les champs que la commande avait déjà (cases « calcul automatique », détail des calculs, marques des
  lignes posées par un calcul) : même calcul sur les deux.
- Les anciens champs visibles sous le tableau (cases et détails) sont CACHÉS : la calculatrice les montre et les règle.
- Les cases « calcul automatique » et les marques des lignes passent du devis à la commande (et d'une commande à sa
  copie) : un geste commercial fait sur le devis tient sur la commande, comme ses lignes.
- Le nombre de colis (client pro livré par Aramex, 04/12/2026) : saisi dans la calculatrice, passe du devis à la
  commande, repris par le bordereau Aramex.
"""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

MODULE = "Customize erpnext"


def _entete():
	return [
		{"fieldname": "custom_calculatrice_services", "fieldtype": "HTML", "label": "Livraison et main d’œuvre",
		 "insert_after": "items", "module": MODULE},
		{"fieldname": "custom_chiffrage_gouvernorat", "fieldtype": "Data", "label": "Gouvernorat du chiffrage",
		 "hidden": 1, "insert_after": "custom_calculatrice_services", "module": MODULE,
		 "description": "Gouvernorat choisi dans la calculatrice : avec la ville, passe avant l’adresse pour le calcul."},
		{"fieldname": "custom_chiffrage_ville", "fieldtype": "Data", "label": "Ville du chiffrage",
		 "hidden": 1, "insert_after": "custom_chiffrage_gouvernorat", "module": MODULE,
		 "description": "Ville choisie dans la calculatrice : passe avant l’adresse (km et zone de la table des villes)."},
		{"fieldname": "custom_nombre_colis", "fieldtype": "Int", "label": "Nombre de colis",
		 "hidden": 1, "no_copy": 0, "insert_after": "custom_chiffrage_ville", "module": MODULE,
		 "description": "Client pro livré par Aramex : prix par colis (réglage « Règles de livraison »). Saisi dans la "
						"calculatrice ; repris comme nombre de pièces du bordereau Aramex. Vide = 1."},
		{"fieldname": "custom_livraison_auto", "fieldtype": "Check", "label": "Livraison calculée automatiquement",
		 "default": "1", "hidden": 1, "no_copy": 0, "depends_on": "", "insert_after": "custom_nombre_colis",
		 "module": MODULE,
		 "description": "Décochée (montant de la livraison changé à la main) : le montant saisi est gardé (geste commercial)."},
		{"fieldname": "custom_livraison_calcul", "fieldtype": "Small Text", "label": "Calcul de la livraison",
		 "read_only": 1, "hidden": 1, "no_copy": 1, "depends_on": "", "insert_after": "custom_livraison_auto",
		 "module": MODULE},
		{"fieldname": "custom_livraison_montant", "fieldtype": "Currency", "label": "Livraison calculée",
		 "read_only": 1, "hidden": 1, "no_copy": 1, "insert_after": "custom_livraison_calcul", "module": MODULE},
		{"fieldname": "custom_livraison_km", "fieldtype": "Float", "label": "Km de livraison", "precision": "1",
		 "read_only": 1, "hidden": 1, "no_copy": 1, "insert_after": "custom_livraison_montant", "module": MODULE},
		{"fieldname": "custom_installation_auto", "fieldtype": "Check", "label": "Calcul automatique de l’installation",
		 "default": "1", "hidden": 1, "no_copy": 0, "depends_on": "", "insert_after": "custom_livraison_km",
		 "module": MODULE,
		 "description": "Décochée (main d’œuvre changée à la main) : la saisie est gardée (geste commercial)."},
		{"fieldname": "custom_installation_calcul", "fieldtype": "Small Text", "label": "Calcul de l’installation",
		 "read_only": 1, "hidden": 1, "no_copy": 1, "depends_on": "", "insert_after": "custom_installation_auto",
		 "module": MODULE},
	]


def _ligne():
	return [
		{"fieldname": "custom_ligne_livraison_auto", "fieldtype": "Check", "label": "Ligne posée par le calcul de livraison",
		 "read_only": 1, "hidden": 1, "no_copy": 0, "insert_after": "item_code", "module": MODULE},
		{"fieldname": "custom_ligne_installation_auto", "fieldtype": "Check",
		 "label": "Ligne posée par le calcul de l’installation", "read_only": 1, "hidden": 1, "no_copy": 0,
		 "insert_after": "custom_ligne_livraison_auto", "module": MODULE},
	]


def execute():
	create_custom_fields({
		"Sales Order": _entete(), "Quotation": _entete(),
		"Sales Order Item": _ligne(), "Quotation Item": _ligne(),
	}, ignore_validate=True)
	for dt in ("Sales Order", "Quotation", "Sales Order Item", "Quotation Item"):
		frappe.clear_cache(doctype=dt)
