"""Recette n° 50 depuis frappe-bench/sites, ARTICLES_TEST_DB_ADMIN_FILE défini.

../env/bin/python ../apps/customization_app/customization_app/tests/check_unite_meme_session_dev.py

La copie utilise le provisionneur et les RPC réels. Le coordinateur, la source
DEV et les deux reçus partagent une transaction annulée, même en cas d'échec.
"""
import os
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.utils import cint

from customization_app.sessions_articles import plan, provision, publication, purge, service, unites, worker

SITE = "mysite.localhost"
SITES = Path("/workspace/development/frappe-bench/sites")
OLD, NEW, UNIT = "A-C-25kg", "A-C-S25", "Sac-25 Kg"


def source_dev(operation, **args):
    if operation == "inverse_review":
        return publication.inverse_review(**args)
    if operation != "publish":
        raise ValueError("Opération inattendue sur la source de recette.")
    return publication.publish(args)


def publier(revue):
    session, empreinte = revue["session"], revue["review_hash"]
    service.approuver(session, empreinte)
    debut = perf_counter()
    service.publier_session_articles(session, empreinte)
    worker.publier(session)
    etat = service.voir_session_articles(session)
    assert etat["etat"] == "Publiee", etat["message"]
    assert frappe.db.exists(publication.RECEIPT, session)
    return perf_counter() - debut


def valeurs(etat, groupe="rows"):
    return {dt: {name: {k: v for k, v in row.items() if k not in {"modified", "modified_by"}}
                 for name, row in records.items()} for dt, records in etat[groupe].items()}


def verifier(session, avant):
    from customization_app import mcp_articles

    def appliquer(outil, **args):
        arguments = dict(session=session, **args)
        apercu = mcp_articles._appeler(outil, arguments)["resultat"]
        mcp_articles._appeler(outil, dict(arguments, appliquer=1, modifie_le=apercu["modifie_le"]))

    appliquer("renommer_article", code=OLD, nouveau_code=NEW)
    nom = "Acide citrique – Sac de 25 kg"
    description = "Acide citrique vendu par sac de 25 kg."
    appliquer("editer_article", code=NEW, valeurs=dict(item_name=nom, description=description))
    unite = service.preparer_changement_unite(session, NEW, UNIT, 1, "Le prix saisi est celui du sac.")["changement_unite"]
    assert not unite["refus"] and not any("WooCommerce" in s for s in unite["alertes"])
    assert all(r["avant"] == r["apres"] for r in unite["prix"])
    lignes = service.voir_changements_session(session)["changements"]
    assert {r["kind"] for r in lignes} >= {"unite", "rename", "field"}
    assert frappe.db.exists("Item", OLD) and not frappe.db.exists("Item", NEW)
    revue = service.preparer_revue_articles(session)
    lot = revue["revue"]["plan"]
    assert lot["unites"][0] == unite and lot["renames"][0]["new"] == NEW
    assert {r.get("field") for r in revue["changements"]} >= {"item_name", "description"}
    assert not {"stock_uom", "uom", "uoms", "price_list_rate"} & {r.get("field") for r in revue["changements"]}
    publier(revue)
    apres = unites.snapshot(NEW, UNIT)
    assert valeurs(apres, "headers") == valeurs(avant, "headers")
    item = apres["rows"]["Item"][NEW]
    assert not frappe.db.exists("Item", OLD)
    assert (item["stock_uom"], item["item_name"], item["description"]) == (UNIT, nom, description)
    assert any(r["uom"] == UNIT and r["conversion_factor"] == "1" for r in apres["rows"][unites.conversion.UOMS].values())
    assert avant["rows"]["Item Price"]
    for dt, rows in avant["rows"].items():
        if dt == "Item":
            continue
        for key, row in rows.items():
            current = apres["rows"][dt][key]
            for field in ("qty", "stock_qty", "actual_qty", "rate", "valuation_rate", "price_list_rate", "stock_value", "amount"):
                assert row.get(field) == current.get(field), (dt, field)
            for field in ("stock_uom", "uom"):
                if row.get(field) == "Kg" and dt != unites.conversion.UOMS:
                    assert current[field] == UNIT, (dt, field)
    inverse = service.preparer_annulation_publication(session)
    assert not inverse["revue"]["obstacles"]
    publier(inverse)
    retour = unites.snapshot(OLD, UNIT)
    assert not frappe.db.exists("Item", NEW)
    assert valeurs(retour) == valeurs(avant), "Une valeur métier a changé après annulation."
    assert valeurs(retour, "headers") == valeurs(avant, "headers")
    return inverse["session"]


def nettoyer(session, cfg):
    # La session du coordinateur a été annulée. La base isolée porte encore
    # sa preuve d'appartenance, vérifiée par le mécanisme de purge normal.
    doc = SimpleNamespace(name=session, site_session=provision.nom_site(session, cfg), site_source=SITE)
    path = purge.cible(doc, SITES, SITE, SITE)
    if not path.exists():
        return
    intents = Path(frappe.get_site_path("private", "articles-purge"))
    with patch.object(service, "save"):
        purge.supprimer_copie(doc, cfg, SITES, SITE, intents, {frappe.conf.db_name})
    (intents / (session + ".json")).unlink(missing_ok=True)
    assert not path.exists()


def recette(numero, article, ancienne_unite, scenario, nouveau_code=None, autres=None):
    """Partager les garde-fous du DEV et le nettoyage entre les recettes d’unités."""
    if not __debug__ or Path.cwd().resolve() != SITES or worker.bench() != SITES.parent:
        raise ValueError("Lancer sans -O depuis frappe-bench/sites dans le DEV Aqua World.")
    cfg = dict(enabled=True, source_site=SITE, source_label=f"DEV recette {numero}", max_sessions_per_user=100,
               db_admin_file=os.environ["ARTICLES_TEST_DB_ADMIN_FILE"], url_template="http://{site}:8000")
    frappe.init(site=SITE, sites_path=str(SITES))
    session = None
    try:
        if frappe.local.site != SITE or not cint(frappe.conf.developer_mode) or frappe.conf.articles_session_id:
            raise ValueError("Cette recette exige le site de développement de référence.")
        frappe.connect()
        frappe.set_user("Administrator")
        frappe.flags.in_test = True
        frappe.conf.articles_sessions = cfg
        frappe.conf.articles_sessions_publication_enabled = True
        with patch.object(frappe.db, "commit", return_value=None), patch.object(frappe, "enqueue"), \
                patch.object(worker, "source_rpc", side_effect=source_dev):
            if ((nouveau_code and frappe.db.exists("Item", nouveau_code))
                    or frappe.db.get_value("Item", article, "stock_uom") != ancienne_unite):
                raise ValueError("L’article de départ ou le code cible ne permet pas cette recette.")
            if not frappe.db.exists("UOM", {"name": UNIT, "enabled": 1}):
                raise ValueError("L’unité Sac-25 Kg doit déjà être active sur le DEV.")
            cibles = autres() if autres else []
            session = service.ouvrir_session_articles(f"Recette n° {numero} · article en sac")["session"]
            worker.preparer(session)
            etat = service.voir_session_articles(session)
            assert etat["etat"] == "Ouverte", etat["message"]
            avant = unites.snapshot(article, UNIT)
            temoins = [unites.snapshot(code, cible) for code, cible in cibles]
            inverse = scenario(session, avant, *temoins)
            frappe.db.rollback()
            for ident in (session, inverse):
                assert not frappe.db.exists(service.DT, ident) and not frappe.db.exists(publication.RECEIPT, ident)
            assert plan.digest(unites.snapshot(article, UNIT)) == plan.digest(avant)
            for (code, cible), temoin in zip(cibles, temoins, strict=True):
                assert plan.digest(unites.snapshot(code, cible)) == plan.digest(temoin)
            if nouveau_code:
                assert not frappe.db.exists("Item", nouveau_code)
    finally:
        try:
            if getattr(frappe.local, "db", None):
                frappe.db.rollback()
                if session:
                    nettoyer(session, cfg)
        finally:
            frappe.destroy()


def main():
    recette(50, OLD, "Kg", verifier, nouveau_code=NEW)
    print("OK · renommage, description, unité, tarifs, publication et annulation. DEV rétabli et copie nettoyée.")


if __name__ == "__main__":
    main()
