"""Reprendre en DEV les accords et les règles de groupe relevés le 11 décembre."""
import json
from pathlib import Path

import frappe
from frappe.modules.patch_handler import update_patch_log
from frappe.utils import getdate

from customization_app.profils_paiement import PROFILS


def execute():
    if frappe.local.site != "mysite.localhost":
        return

    # Ce marqueur appartient à la base DEV. Une copie de PROD peut déjà contenir
    # le Patch Log de la reprise historique sans avoir reçu les accords du DEV.
    frappe.db.sql("SELECT field FROM tabSingles WHERE doctype='Config Prime' FOR UPDATE")
    if frappe.db.exists("Patch Log", {"patch": __name__, "skipped": 0}):
        return

    donnees = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
    accords = donnees["accords_paiement"]
    clients = {c.name: c for c in frappe.get_all(
        "Customer", filters={"name": ["in", [r["customer"] for r in accords]]},
        fields=["name", "customer_name", "custom_generation_facture_mensuelle"],
    )}
    manquants = sorted({r["customer"] for r in accords} - clients.keys())
    if manquants:
        frappe.throw("Clients manquants pour reprendre les profils de paiement : " + ", ".join(manquants))

    cfg = frappe.get_doc("Config Prime")
    for r in accords:
        client = clients[r["customer"]]
        if PROFILS[r["profil_paiement"]].get("mensuel") and client.custom_generation_facture_mensuelle != "Oui":
            frappe.db.set_value("Customer", client.name, "custom_generation_facture_mensuelle", "Oui")
        r["customer_name"] = client.customer_name
        for champ in ("accorde_le", "valable_jusqu_au"):
            if r[champ]:
                r[champ] = getdate(r[champ])

    groupes_modifies = _fusionner(cfg, "politique_paiement", "customer_group", donnees["politique_paiement"])
    accords_modifies = _fusionner(cfg, "accords_paiement", "customer", accords)
    if groupes_modifies or accords_modifies:
        cfg.save(ignore_permissions=True)
    update_patch_log(__name__)


def _fusionner(cfg, table, cle, donnees):
    existants = {r.get(cle) or None: r for r in cfg.get(table)}
    modifies = 0
    for valeurs in donnees:
        ligne = existants.get(valeurs[cle])
        if ligne is None:
            cfg.append(table, valeurs)
        elif any(ligne.get(k) != v for k, v in valeurs.items()):
            ligne.update(valeurs)
        else:
            continue
        modifies += 1
    return modifies
