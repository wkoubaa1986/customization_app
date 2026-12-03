"""Règles de livraison (03/12/2026) : champs de la commande, réglage initial et km des villes.

- Commande client : « Livraison calculée automatiquement » (cochée par défaut), le détail du calcul, et deux champs
  cachés (montant calculé, km) ; ligne de commande : la marque des lignes posées par le calcul (une ligne F-km saisie
  à la main — déplacement d'une installation — n'est jamais touchée).
- Le réglage reçoit ses valeurs par défaut et la table des villes (secteurs de la sectorisation) ; les km mesurés par
  Google sur le dev le 03/12/2026 (livraison_km_villes.json) y sont posés : la prod n'a rien à remesurer.
- L'envoi au site reste DÉCOCHÉ : il se coche quand le site sait recevoir les règles.
"""
import json
import os

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

COMMANDE_LIVREE = ("eval:doc.custom_livraison_calcul || doc.payment_terms_template == 'Livraison Aramex' "
                   "|| doc.custom_livraison_equipe")


def execute():
    create_custom_fields({
        "Sales Order": [
            {"fieldname": "custom_livraison_auto", "fieldtype": "Check", "label": "Livraison calculée automatiquement",
             "default": "1", "no_copy": 1, "insert_after": "items", "module": "Customize erpnext",
             "depends_on": COMMANDE_LIVREE,
             "description": "Décochée (ou prix de la livraison retapé) : le montant saisi est gardé (geste commercial)."},
            {"fieldname": "custom_livraison_calcul", "fieldtype": "Small Text", "label": "Calcul de la livraison",
             "read_only": 1, "no_copy": 1, "insert_after": "custom_livraison_auto", "module": "Customize erpnext",
             "depends_on": "eval:doc.custom_livraison_calcul"},
            {"fieldname": "custom_livraison_montant", "fieldtype": "Currency", "label": "Livraison calculée",
             "read_only": 1, "hidden": 1, "no_copy": 1, "insert_after": "custom_livraison_calcul",
             "module": "Customize erpnext"},
            {"fieldname": "custom_livraison_km", "fieldtype": "Float", "label": "Km de livraison", "precision": "1",
             "read_only": 1, "hidden": 1, "no_copy": 1, "insert_after": "custom_livraison_montant",
             "module": "Customize erpnext"},
        ],
        "Sales Order Item": [
            {"fieldname": "custom_ligne_livraison_auto", "fieldtype": "Check", "label": "Ligne posée par le calcul de livraison",
             "read_only": 1, "hidden": 1, "insert_after": "item_code", "module": "Customize erpnext"},
        ],
    }, ignore_validate=True)

    d = frappe.get_single("Regles Livraison")
    if not d.serveur_woocommerce:
        d.serveur_woocommerce = frappe.db.get_value("WooCommerce Server", {}, "name")
    d.envoi_actif = 0
    d.synchroniser_villes()
    chemin = os.path.join(os.path.dirname(os.path.dirname(__file__)), "livraison_km_villes.json")
    if os.path.exists(chemin):
        mesures = json.load(open(chemin, encoding="utf-8"))
        for v in d.villes:
            m = (mesures.get(v.gouvernorat) or {}).get(v.ville)
            if m and not v.km:
                v.update({"km": m["km"], "latitude": m.get("lat"), "longitude": m.get("lng"),
                          "source": m.get("source") or "Google", "mesure_le": m.get("mesure_le")})
    d.flags.ignore_permissions = True
    d.save()
    frappe.db.commit()
