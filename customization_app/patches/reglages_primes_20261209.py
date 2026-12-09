"""Réglages des primes du dev recopiés en prod (ordre du propriétaire, 09/12/2026).

`reglages_primes_20261209.json` : l'export du dev à la même date — les barèmes annuels (tranches comprises), les champs
de Config Prime et ses tables de RÉGLAGE (barèmes affectés, modes de calcul, construction, écarts de stock,
coefficients des avis, renvois et politique de paiement). Les tables de SAISIE au fil de l'eau (machines retirées,
conteneurs, justifications de précision, retours comptés, accords de paiement) ne sont pas touchées : la prod garde
les siennes.

Avant d'écrire, l'état de prod est gardé en pièce jointe privée de Config Prime (retour arrière possible à la main).
Une ligne dont un lien manque en prod (employé, barème, groupe…) est sautée et notée dans le journal d'erreurs ; une
erreur n'arrête pas la migration : elle est notée dans le journal d'erreurs (« Réglages des primes »).
"""
import json
from pathlib import Path

import frappe
from frappe.model import no_value_fields

DONNEES = Path(__file__).with_name("reglages_primes_20261209.json")
CONFIG = "Config Prime"
BAREME = "Bareme Prime Annuelle"
TITRE_JOURNAL = "Réglages des primes (patch du 09/12/2026)"
POINT = "reglages_primes_20261209"


def execute():
    if not (frappe.db.exists("DocType", CONFIG) and frappe.db.exists("DocType", BAREME)):
        return
    data = json.loads(DONNEES.read_text(encoding="utf-8"))
    sautes = []
    frappe.db.savepoint(POINT)
    try:
        _garder_l_etat_de_prod()
        for b in data["baremes"]:
            _bareme(b)
        doc = frappe.get_doc(CONFIG)
        meta = frappe.get_meta(CONFIG)
        for champ, valeur in data["config"].items():
            f = meta.get_field(champ)
            if not f:
                continue
            if f.fieldtype == "Link" and valeur and not frappe.db.exists(f.options, valeur):
                sautes.append(f"{champ} = {valeur}")
                continue
            doc.set(champ, valeur)
        for table, lignes in data["tables"].items():
            f = meta.get_field(table)
            if not f:
                continue
            liens = [(c.fieldname, c.options) for c in frappe.get_meta(f.options).fields if c.fieldtype == "Link"]
            doc.set(table, [])
            for ligne in lignes:
                manque = [f"{c} = {ligne.get(c)}" for c, cible in liens
                          if ligne.get(c) and not frappe.db.exists(cible, ligne.get(c))]
                if manque:
                    sautes.append(f"{table} : {', '.join(manque)}")
                    continue
                doc.append(table, ligne)
        doc.save(ignore_permissions=True)
        frappe.clear_document_cache(CONFIG, CONFIG)
    except Exception:
        frappe.db.rollback(save_point=POINT)
        frappe.log_error(title=TITRE_JOURNAL, message=frappe.get_traceback())
        return
    if sautes:
        frappe.log_error(title=TITRE_JOURNAL + " : lignes sautées", message="\n".join(sautes))


def _bareme(b: dict):
    """Crée le barème ou remplace ses tranches et sa remarque (le nom est le titre)."""
    if frappe.db.exists(BAREME, b["name"]):
        doc = frappe.get_doc(BAREME, b["name"])
        doc.set("tranches", [])
    else:
        doc = frappe.new_doc(BAREME)
        doc.titre = b["titre"]
    doc.remarque = b.get("remarque")
    for t in b["tranches"]:
        doc.append("tranches", t)
    if doc.is_new():
        doc.insert(ignore_permissions=True)
    else:
        doc.save(ignore_permissions=True)


def _garder_l_etat_de_prod():
    doc = frappe.get_doc(CONFIG)
    meta = frappe.get_meta(CONFIG)
    etat = {"config": {f.fieldname: doc.get(f.fieldname) for f in meta.fields
                       if f.fieldtype not in no_value_fields and f.fieldtype not in ("Table", "Password")},
            "tables": {f.fieldname: [r.as_dict() for r in doc.get(f.fieldname)] for f in meta.fields
                       if f.fieldtype == "Table"},
            "baremes": [frappe.get_doc(BAREME, n).as_dict() for n in frappe.get_all(BAREME, pluck="name")]}
    frappe.get_doc({"doctype": "File", "file_name": "config_prime_avant_patch_20261209.json", "is_private": 1,
                    "attached_to_doctype": CONFIG, "attached_to_name": CONFIG,
                    "content": json.dumps(etat, ensure_ascii=False, indent=1, default=str)}).insert(ignore_permissions=True)
