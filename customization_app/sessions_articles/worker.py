"""Orchestration hors requête web. Chaque site s'exécute dans son propre processus Frappe."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

import frappe
from frappe.utils import now_datetime

from . import plan, selection
from .service import DT, config, save

PREFIX = "ARTICLES_RESULT:"


def bench():
    from frappe.utils import get_bench_path
    return Path(get_bench_path()).resolve()


def rpc(site, operation, *, bench_path=None, timeout=600, **args):
    root = Path(bench_path or bench()).resolve()
    payload = {"site": site, "operation": operation, **args}
    result = subprocess.run([str(root / "env/bin/python"), "-m", "customization_app.sessions_articles.runner"],
                            input=plan.canonical(payload), text=True, capture_output=True,
                            cwd=root / "sites", timeout=timeout, check=False)
    lines = [line[len(PREFIX):] for line in result.stdout.splitlines() if line.startswith(PREFIX)]
    if not lines:
        # Ni stderr ni arguments dans l'erreur affichée : ils peuvent contenir des données privées.
        raise RuntimeError("Le processus de session a échoué (code " + str(result.returncode) + ").")
    response = json.loads(lines[-1])
    if not response["ok"]:
        from customization_app.assistant_editeur_articles import ErreurEdition
        raise ErreurEdition(response["message"], code=response.get("error_code", "SESSION_ERROR"), **response.get("details", {}))
    return response["result"]


def session_rpc(doc, operation, **args):
    if not doc.site_session or not doc.site_session.startswith("articles-as-"):
        frappe.throw("La copie de session n'est pas prête.")
    return rpc(doc.site_session, operation, session=doc.name, **args)


def source_rpc(operation, **args):
    cfg = config()
    return rpc(cfg["source_site"], operation, bench_path=cfg.get("source_bench"), **args)


def preparer(session):
    from .provision import create
    doc = frappe.get_doc(DT, session)
    if doc.etat != "Preparation":
        return
    try:
        site, snapshot_at = create(doc, config())
        doc.reload()
        if doc.etat != "Preparation":
            rpc(site, "freeze", session=doc.name, review_hash="abandonnee")
            return
        save(doc, site_session=site, snapshot_at=snapshot_at, etat="Ouverte", last_error=None)
        frappe.db.commit()
    except Exception as exc:
        frappe.db.rollback()
        doc.reload()
        if doc.etat == "Preparation":
            save(doc, etat="Erreur", last_error="Préparation interrompue : " + _message(exc))
            frappe.db.commit()


def _message(exc):
    if getattr(exc, "mcp_detail", None):
        return exc.mcp_detail["message"]
    if isinstance(exc, (ValueError, frappe.ValidationError)):
        return str(exc)[:1000]
    return type(exc).__name__ + ". Consulter le diagnostic serveur ; aucune publication effectuée."


def publier(session):
    # Deux reprises peuvent viser le même reçu. Un seul worker conduit la transition locale.
    doc = frappe.get_doc(DT, session, for_update=True)
    if doc.etat != "Publication":
        return
    fingerprint = doc.review_hash
    source_called = False
    try:
        if not doc.approved_by or not doc.review_json:
            raise ValueError("Revue approuvée manquante.")
        review = json.loads(doc.review_json)
        if plan.review_hash(review) != doc.review_hash:
            raise ValueError("L'empreinte de la revue enregistrée ne correspond plus.")
        if config()["source_site"] != doc.site_source:
            raise ValueError("La source configurée a changé depuis l'ouverture de la session.")
        transfer = {}
        if not review.get("inverse_of"):
            current = session_rpc(doc, "review")
            if not selection.approved_content(current, review):
                raise ValueError("La copie diffère de la revue approuvée.")
            transfer["session_directory"] = str(bench() / "sites" / doc.site_session)
        source_called = True
        result = source_rpc("publish", session=doc.name, review=review, review_hash=doc.review_hash,
                            approved_by=doc.approved_by, **transfer)
        doc.reload()
        save(doc, etat="Publiee", result_json=plan.canonical(result), published_at=now_datetime(), last_error=None)
        frappe.db.commit()
    except Exception as exc:
        frappe.db.rollback()
        doc = frappe.get_doc(DT, session, for_update=True)
        if doc.etat != "Publication" or doc.review_hash != fingerprint:
            return
        # Une réponse perdue peut suivre un commit cible : le reçu cible rend la reprise idempotente.
        # Une réponse perdue interdit de rouvrir ou d'abandonner un lot peut-être déjà appliqué.
        # Seul un conflit explicitement retourné par la cible garantit l'absence de commit.
        definite_conflict = getattr(exc, "mcp_detail", {}).get("error_code") == "PUBLICATION_CONFLICT"
        uncertain = source_called and not definite_conflict
        save(doc, etat="Publication" if uncertain else "Approuvee",
             last_error="Publication à vérifier/reprendre : " + _message(exc))
        frappe.db.commit()


def recuperer_publications():
    """Reprise administrative des jobs interrompus, sans nouvelle approbation ni duplication."""
    frappe.only_for("System Manager")
    for name in frappe.get_all(DT, filters={"etat": "Publication"}, pluck="name"):
        frappe.enqueue("customization_app.sessions_articles.worker.publier", session=name,
                       queue="long", timeout=3600, enqueue_after_commit=True)
