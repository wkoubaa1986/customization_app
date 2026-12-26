"""Recette n° 57 depuis frappe-bench/sites, après rétablissement du rôle DEV.

ARTICLES_TEST_DB_ADMIN_FILE défini, lancer
../env/bin/python ../apps/customization_app/customization_app/tests/check_fiche_technique_mcp_dev.py

Seul le provisionnement crée une base durable, supprimée en sortie. Deux contextes
Frappe gardent chacun leur connexion pour annuler même la publication et les jobs.
"""
import base64
from contextlib import contextmanager
from contextvars import Context
import hashlib
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest.mock import patch

import frappe
from frappe.utils import cint
import httpx

from customization_app import configurer_medias_documents_dev as droits, mcp_articles as mcp
from customization_app.sessions_articles import copie_allegee, fournisseur, medias, provision, publication
from customization_app.sessions_articles import runner, sandbox, selection, service, worker
from customization_app.tests.check_unite_meme_session_dev import SITE, SITES, nettoyer

HOTE = "recette.invalid"


def reponse_ia(transport, request):
    """Interception avant le réseau, sous le compte appelant, y compris le journal de consommation."""
    fournisseur.verifier_requete(request, HOTE)
    assert frappe.session.user == droits.UTILISATEUR and frappe.flags.articles_document_job
    requete = json.loads(json.loads(request.content)["messages"][-1]["content"])
    assert requete["type_document"] == "Fiche technique"
    code = requete["contexte"]["article"]["name"]
    fiche = dict(titre="Fiche de recette", resume="Essai de rédaction locale.",
                 sections=[dict(titre="Utilisation", texte="Essai sans envoi externe.", source="Article " + code)],
                 caracteristiques=[], points_a_verifier=[])
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(fiche)}}],
                                     "usage": {"prompt_tokens": 1, "completion_tokens": 1}})


def verifier_droits():
    assert frappe.session.user == droits.UTILISATEUR
    assert frappe.db.get_value("User", droits.UTILISATEUR, "enabled")
    assert droits.ROLE in frappe.get_roles() and "System Manager" not in frappe.get_roles()
    for dt, permissions in droits.DROITS.items():
        for permission in permissions:
            assert frappe.has_permission(dt, permission), (dt, permission)


@contextmanager
def isoler_etape():
    # Le rollback d’un worker doit conserver le dossier ou la session pour relire son diagnostic.
    frappe.db.savepoint("avant_etape")
    rollback = frappe.db.rollback
    with patch.object(frappe.local.db, "rollback", side_effect=lambda: rollback(save_point="avant_etape")):
        yield


@contextmanager
def copie_neuve(session, cfg, cle):
    """Fixture du coordinateur sans lister ni verrouiller les autres sessions du compte."""
    site = provision.nom_site(session, cfg)
    assert not (SITES / site).exists() and not frappe.db.exists(service.DT, session)
    with service.internal():
        doc = frappe.get_doc(dict(doctype=service.DT, titre="Recette fiche technique MCP", etat="Preparation",
                                  site_source=SITE, source_label="DEV", membres="[]", revision=0)).insert(
                                      ignore_permissions=True, set_name=session)
    assert doc.owner == droits.UTILISATEUR
    contexte = Context()
    travaux = []

    def connecter():
        frappe.init(site=site, sites_path=str(SITES))
        assert frappe.local.site == site and frappe.conf.articles_session_id == session
        assert frappe.conf.articles_session_source == SITE and cint(frappe.conf.developer_mode)
        frappe.connect()
        frappe.flags.in_test = True
        frappe.set_user(droits.UTILISATEUR)
        verifier_droits()
        frappe.conf.articles_document_ai = dict(document_ai_host=HOTE, document_ai_key_file=str(cle))
        sandbox.isolate_http()

    def fermer():
        try:
            if getattr(frappe.local, "db", None):
                frappe.db.rollback()
        finally:
            frappe.destroy()

    def retenir(method, queue=None, timeout=None, enqueue_after_commit=False, job_id=None, **args):
        assert method not in (medias.LOT, medias.NATIF)
        if method == medias.WORKER:
            assert enqueue_after_commit and args["session"] == session and args["utilisateur"] == droits.UTILISATEUR
            travaux.append(args)

    def executer(operation, **args):
        with patch.object(frappe.local.db, "commit"), patch.object(frappe, "enqueue", retenir):
            if operation == "job":
                job, = travaux
                travaux.clear()
                assert job["traitement"] == args["traitement"] and job.get("action") == args["action"]
                assert job["token"] == args["token"]
                sandbox.before_job(method=medias.WORKER)
                with isoler_etape():
                    return medias.traiter(**job)
            if operation == "tool":
                assert args["user"] == droits.UTILISATEUR
            return runner.execute(dict(operation=operation, session=session, **args))

    def rpc(cible, operation, **args):
        assert cible.name == session and cible.site_session == site
        return contexte.run(executer, operation, **args)

    try:
        nouveau, date = provision.create(doc, cfg)
        assert nouveau == site
        service.save(doc, etat="Ouverte", site_session=site, snapshot_at=date)
        contexte.run(connecter)
        with patch.object(worker, "session_rpc", rpc):
            yield lambda **args: rpc(doc, "job", **args)
        assert not travaux
    finally:
        try:
            contexte.run(fermer)
        finally:
            try:
                frappe.db.rollback()
            finally:
                nettoyer(session, cfg)


def appeler(outil, **arguments):
    assert frappe.session.user == droits.UTILISATEUR
    requete = {"method": "tools/call", "params": {"name": outil, "arguments": arguments}}
    reponse = mcp.M.traiter(requete, mcp._appeler, mcp.CATALOGUE)["result"]
    resultat = reponse["structuredContent"]
    assert not reponse["isError"], (outil, resultat["error_code"], resultat["message"])
    if outil == "telecharger_document_produit":
        pdf = base64.b64decode(reponse["content"][1]["resource"]["blob"], validate=True)
        assert pdf.startswith(b"%PDF-") and resultat["prive"] and resultat["statut"] == "Validé"
        assert hashlib.sha256(pdf).hexdigest() == resultat["sha256"]
        return resultat["sha256"]
    if outil in mcp.OUTILS_MEDIAS:
        assert resultat.get("session") == arguments.get("session")
        return resultat["resultat"]
    return resultat


def preparer(session, code, job):
    def outil(nom, **args):
        return appeler(nom, session=session, **args)

    valeurs = dict(consignes="Recette locale de la fiche.", sources=[], images=[], plans={})
    avant = outil("preparer_dossier_produit", code=code, valeurs=valeurs)
    assert not avant["applique"]
    dossier = outil("preparer_dossier_produit", code=code, valeurs=valeurs, appliquer=1,
                    modifie_le=avant["modifie_le"])["dossier"]
    assert outil("documents_produit", code=code)["dossiers"][0]["name"] == dossier
    detail = outil("documents_produit", dossier=dossier)
    assert detail["dossier"]["article"] == code and detail["peut_ecrire"]
    assert "sources_disponibles" in detail and "entetes" in detail

    def suivi(etat):
        ligne, = outil("suivre_documents_produit", dossiers=[dossier])["dossiers"]
        assert ligne["etat_traitement"] == etat, ligne["message_traitement"]
        return ligne["documents"]

    lot = dict(codes=[code], generer_pdf=1, forcer=1, ia_du_site=1)
    assert not outil("generer_fiches_techniques", **lot)["applique"]
    travail, = outil("generer_fiches_techniques", appliquer=1, **lot)["travaux"]
    assert travail["dossier"] == dossier and travail["etat"] == "En attente"
    suivi("En attente")
    job(traitement=medias.LOT, action=None, token=travail["token"])
    generations = {travail["token"]}
    brouillon = suivi("Terminé")[0]
    assert brouillon["statut"] == "Brouillon" and brouillon["pdf"]

    document = None
    for action in ("fiche", "pdf", "valider"):
        args = dict(dossier=dossier, action=action, document=document, ia_du_site=int(action == "fiche"))
        assert not outil("lancer_document_produit", **args)["applique"]
        lancement = outil("lancer_document_produit", appliquer=1, **args)
        suivi("En attente")
        job(traitement=medias.NATIF, action=action, token=lancement["token"])
        version = suivi("Terminé")[0]
        if action == "fiche":
            generations.add(lancement["token"])
            document = version["name"]
            assert document != brouillon["name"] and version["statut"] == "Brouillon"
        else:
            assert version["name"] == document and version["pdf"]
        lecture = outil("lire_document_produit", document=document)
        assert lecture["contenu"]["sections"] and not lecture["contenu"]["points_a_verifier"]
    assert lecture["doc"]["statut"] == "Validé"
    empreinte = outil("telecharger_document_produit", document=document)
    complet = outil("documents_produit", dossier=dossier)
    assert len(generations) == 2
    assert generations <= {r["generation"] for r in complet["couts_ia"]["historique"] if r["appels"] == 1}
    return dossier, document, empreinte, complet["contexte"]


def publier(session, dossier, document, empreinte, contexte):
    revue = appeler("preparer_revue_articles", session=session)
    assert revue["etat"] == "En revue"
    operations = revue["revue"]["plan"]["operations"]
    assert {op["doctype"] for op in operations} <= {"File", "Dossier Produit", "Document Produit"}
    assert any(op["name"] == document and op["doctype"] == "Document Produit" for op in operations)
    assert any(f["sha256"] == empreinte for f in revue["revue"]["files"])
    try:
        service.approuver(session, revue["review_hash"])
    except frappe.PermissionError:
        pass
    else:
        raise AssertionError("Le compte technique a pu approuver la revue.")
    frappe.set_user("Administrator")
    service.approuver(session, revue["review_hash"])
    frappe.set_user(droits.UTILISATEUR)
    appeler("publier_session_articles", session=session, empreinte=revue["review_hash"])

    def source(operation, **args):
        assert frappe.local.site == SITE and operation in ("publish", "read_tool")
        return runner.execute(dict(operation=operation, **args))

    # Les fichiers de la publication sont écrits et relus hors des répertoires partagés.
    with TemporaryDirectory() as cible, patch.object(worker, "source_rpc", source):
        copie_allegee.copier_fichiers(SITES / SITE, Path(cible), set(selection.file_urls(contexte)))
        with patch.object(frappe.local, "site_path", cible):
            with isoler_etape():
                worker.publier(session)
            frappe.set_user(droits.UTILISATEUR)
            etat = appeler("voir_session_articles", session=session)
            assert etat["etat"] == "Publiee", etat["message"]
            assert frappe.db.exists(publication.RECEIPT, session)
            assert appeler("documents_produit", dossier=dossier)["dossier"]["name"] == dossier
            assert appeler("telecharger_document_produit", document=document) == empreinte


def main():
    if not __debug__ or Path.cwd().resolve() != SITES or worker.bench() != SITES.parent:
        raise ValueError("Lancer sans -O depuis frappe-bench/sites dans le DEV Aqua World.")
    cfg = dict(enabled=True, source_site=SITE, db_admin_file=os.environ["ARTICLES_TEST_DB_ADMIN_FILE"],
               url_template="http://{site}:8000")
    frappe.init(site=SITE, sites_path=str(SITES))
    try:
        if frappe.local.site != SITE or not cint(frappe.conf.developer_mode) or frappe.conf.articles_session_id:
            raise ValueError("Cette recette exige le site de développement de référence.")
        frappe.connect()
        frappe.flags.in_test = True
        frappe.conf.articles_sessions = cfg
        frappe.conf.articles_sessions_publication_enabled = True
        frappe.set_user(droits.UTILISATEUR)
        verifier_droits()
        session = "AS-" + secrets.token_hex(12)
        code = frappe.db.get_value("Item", "AP-P", "variant_of") or "AP-P"
        with TemporaryDirectory() as tmp, patch.object(frappe.local.db, "commit"), patch.object(frappe, "enqueue"), \
                patch.object(frappe, "sendmail"), patch.object(frappe, "log_error"), \
                patch.object(httpx.HTTPTransport, "handle_request", autospec=True, side_effect=reponse_ia) as appels:
            cle = Path(tmp) / "factice"
            cle.write_text("recette-locale")
            cle.chmod(0o600)
            dossiers = appeler("documents_produit", code=code)["dossiers"]
            if dossiers:
                assert appeler("documents_produit", dossier=dossiers[0]["name"])["dossier"]["article"] == code
            with copie_neuve(session, cfg, cle) as job:
                dossier, document, empreinte, contexte = preparer(session, code, job)
                assert not frappe.db.exists("Document Produit", document)
                publier(session, dossier, document, empreinte, contexte)
                assert appels.call_count == 2
            assert not frappe.db.exists(service.DT, session) and not frappe.db.exists(publication.RECEIPT, session)
            assert not frappe.db.exists("Document Produit", document)
            assert appeler("documents_produit", code=code)["dossiers"] == dossiers
    finally:
        if getattr(frappe.local, "db", None):
            frappe.db.rollback()
        frappe.destroy()
    print("OK · deux rédactions simulées, PDF privé, revue et publication annulées, copie supprimée.")


if __name__ == "__main__":
    main()
