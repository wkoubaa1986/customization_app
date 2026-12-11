"""Grille de paiement du dev recopiée en prod, une seule fois, AVANT le figement de l'historique.

Sa décision du 11/12/2026 : la prod prend les règles de groupe et les 48 accords clients relevés sur le dev, les mêmes
données que `profils_clients_20261211.json` (patch de Codex, réservé au dev). `profils_initiaux_historique`, déclaré
juste après dans patches.txt, fige alors chaque vente validée avec CETTE grille.

Un client absent est sauté et noté dans le journal des erreurs : la migration ne bloque jamais pour lui. Le dev n'est
pas touché : il a déjà reçu cette grille par `profils_clients_20261211`, et un réglage fait depuis y serait écrasé.
"""
import json
from pathlib import Path

import frappe
from frappe.utils import getdate

from customization_app.patches import profils_clients_20261211 as DEV
from customization_app.profils_paiement import PROFILS

TITRE = "Grille de paiement du dev recopiée en prod (11/12/2026)"


def donnees():
    return json.loads(Path(DEV.__file__).with_suffix(".json").read_text(encoding="utf-8"))


def appliquer(d=None):
    """Fusionne la grille dans Config Prime (règle par groupe, accord par client). Idempotent.
    → {"groupes": lignes changées, "accords": lignes changées, "absents": [clients inconnus du site]}"""
    d = d or donnees()
    frappe.db.sql("SELECT field FROM tabSingles WHERE doctype='Config Prime' FOR UPDATE")
    accords = d["accords_paiement"]
    clients = {c.name: c for c in frappe.get_all(
        "Customer", filters={"name": ["in", [r["customer"] for r in accords]]},
        fields=["name", "customer_name", "custom_generation_facture_mensuelle"],
    )}
    absents = sorted({r["customer"] for r in accords} - clients.keys())
    retenus = []
    for r in accords:
        client = clients.get(r["customer"])
        if not client:
            continue
        r = dict(r, customer_name=client.customer_name)
        for champ in ("accorde_le", "valable_jusqu_au"):
            if r.get(champ):
                r[champ] = getdate(r[champ])
        if PROFILS[r["profil_paiement"]].get("mensuel") and client.custom_generation_facture_mensuelle != "Oui":
            frappe.db.set_value("Customer", client.name, "custom_generation_facture_mensuelle", "Oui")
        retenus.append(r)

    cfg = frappe.get_doc("Config Prime")
    groupes = DEV._fusionner(cfg, "politique_paiement", "customer_group", d["politique_paiement"])
    nb_accords = DEV._fusionner(cfg, "accords_paiement", "customer", retenus)
    if groupes or nb_accords:
        cfg.save(ignore_permissions=True)
        frappe.clear_document_cache("Config Prime", "Config Prime")
    return {"groupes": groupes, "accords": nb_accords, "absents": absents}


def execute():
    if frappe.local.site == "mysite.localhost":
        return
    r = appliquer()
    if r["absents"]:
        frappe.log_error(title=TITRE, message="Accords non posés, clients absents : " + ", ".join(r["absents"]))
    print(f"{TITRE} : {r['groupes']} règle(s) de groupe et {r['accords']} accord(s) posés ; "
          f"{len(r['absents'])} client(s) absent(s).")
