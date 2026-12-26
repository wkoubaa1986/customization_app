"""Lecture des médias du catalogue et préparation des Documents produit dans la copie."""
import base64
from contextlib import nullcontext
from unittest.mock import patch

import frappe

from customization_app import assistant_documents_produit as documents, assistant_medias as photos
from customization_app.mcp_fichiers import FichierMCP, ImagesMCP
from . import fournisseur, sandbox

LOT = "customization_app.assistant_documents_produit.executer_lot"
NATIF = "aquaworld_ia.documents_produit.traitement.executer"
WORKER = "customization_app.sessions_articles.medias.traiter"


def appeler(nom, arguments):
    from customization_app.mcp_chatgpt import executer
    frappe.only_for(("Assistant Articles", "Item Manager", "System Manager"))
    module = photos if nom in photos.OUTILS else documents
    if module.OUTILS[nom][2]:
        return _modifier(getattr(module, nom), arguments)
    result = executer(getattr(module, nom), arguments)
    if isinstance(result, ImagesMCP):
        return {"informations": result.informations,
                "images_mcp": [base64.b64encode(i).decode("ascii") for i in result.images]}
    if isinstance(result, FichierMCP):
        return {"informations": result.informations, "blob": base64.b64encode(result.contenu).decode("ascii")}
    return result


def _modifier(fonction, arguments):
    from customization_app.mcp_chatgpt import executer
    enqueue = frappe.enqueue

    def programmer(method, **kwargs):
        if method in {LOT, NATIF}:
            return enqueue(WORKER, traitement=method, session=frappe.conf.articles_session_id, **kwargs)
        return enqueue(method, **kwargs)

    previous = frappe.flags.articles_document_tool
    frappe.flags.articles_document_tool = True
    try:
        with patch.object(frappe, "enqueue", programmer):
            return executer(fonction, arguments)
    finally:
        frappe.flags.articles_document_tool = previous


def fichier_mcp(result, session):
    infos = dict(result["informations"], environnement="Source publiée")
    if session:
        infos.update(session=session, environnement="Session " + session)
    if "images_mcp" in result:
        return ImagesMCP(infos, tuple(base64.b64decode(i, validate=True) for i in result["images_mcp"]))
    return FichierMCP(base64.b64decode(result["blob"], validate=True), infos["nom_fichier"],
                      infos["uri"], infos["mime_type"], infos)


def traiter(traitement, session, **kwargs):
    if not sandbox.active() or session != frappe.conf.articles_session_id or traitement not in {NATIF, LOT}:
        raise ValueError("Traitement Documents produit hors de la copie attendue.")
    sandbox.ensure_catalogue_open()
    action = kwargs.get("action")
    ia = traitement == LOT or action in {"fiche", "manuel", "les_deux", "traduire", "photos", "variantes"}
    frappe.flags.articles_document_job = True
    try:
        from .fiches import copie_fermee
        if copie_fermee():
            raise ValueError("Écriture de fiche désactivée dans la copie.")
        with fournisseur.client_document(frappe.conf.get("articles_document_ai") or {}) if ia else nullcontext():
            return frappe.get_attr(traitement)(**kwargs)
    except Exception as exc:
        # Une erreur de configuration précède le suivi d'erreur du worker natif.
        frappe.db.rollback()
        name = kwargs.get("dossier") or kwargs.get("name")
        if frappe.db.get_value("Dossier Produit", name, "token_traitement") == kwargs["token"]:
            from aquaworld_ia.documents_produit.traitement import _progres
            outil = "generer_fiches_techniques" if traitement == LOT else "lancer_document_produit"
            message = f"{type(exc).__name__} · Traitement interrompu pendant « {outil} »."
            if ia:
                message += " Vérifier la configuration IA de la copie."
            _progres(name, kwargs["token"], message, 100, "Échec")
        raise
    finally:
        frappe.flags.articles_document_job = False
