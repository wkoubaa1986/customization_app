"""Garde serveur des copies : gel, identité de session et accès navigateur temporaire."""
import hashlib
import json
import secrets

import frappe

from . import plan
from .service import DT, internal


def active():
    return bool((getattr(frappe.local, "conf", {}) or {}).get("articles_session_id"))


def lock():
    if not active() or frappe.flags.articles_session_lock:
        return
    result = frappe.db.sql("select GET_LOCK(%s, 30)", ("articles:" + frappe.local.site,))
    if not result or result[0][0] != 1:
        frappe.throw("La session est occupée. Réessayer dans quelques instants.")
    frappe.flags.articles_session_lock = True


def state():
    return frappe.db.get_value(DT, frappe.conf.articles_session_id, "etat")


def ensure_open():
    lock()
    if active() and state() != "Ouverte":
        frappe.throw("La session est figée pour revue ou publication. La reprendre depuis l'écran de revue.", frappe.PermissionError)


def ensure_catalogue_open():
    ensure_open()


def before_request():
    if not active():
        return
    isolate_http()
    path = frappe.request.path
    if path == "/api/method/customization_app.sessions_articles.sandbox.login" or path.startswith("/assets/"):
        return
    user = frappe.session.user
    members = json.loads(frappe.db.get_value(DT, frappe.conf.articles_session_id, "membres") or "[]")
    if user == "Guest" or user not in members:
        frappe.throw("Ouvrir cette copie depuis l'écran de session avec un compte autorisé.", frappe.PermissionError)
    if frappe.request.method not in {"GET", "HEAD", "OPTIONS"}:
        lock()


def before_job(**kwargs):
    if active():
        isolate_http()
        lock()
        if kwargs.get("method") in {"aquaworld_ia.documents_produit.traitement.executer",
                                   "customization_app.assistant_documents_produit.executer_lot"}:
            frappe.throw("Lancer le traitement depuis un outil Documents produit de la session.", frappe.PermissionError)


def isolate_http():
    import requests
    import httpx
    # Le SDK IA utilise HTTPX. La seule exception est le client privé construit
    # par le worker Documents produit, dont chaque destination est vérifiée.
    for cls in (httpx.Client, httpx.AsyncClient):
        send = cls.send
        if not getattr(send, "_articles_isolation", False):
            def guarded(client, *args, _send=send, **kwargs):
                if active() and not getattr(client, "_articles_document_client", False):
                    raise frappe.PermissionError("Appel externe désactivé dans la copie Articles.")
                return _send(client, *args, **kwargs)
            guarded._articles_isolation = True
            cls.send = guarded
    original = requests.sessions.Session.request
    if getattr(original, "_articles_isolation", False):
        return
    def request(self, method, url, *args, **kwargs):
        if active() and not (frappe.flags.articles_session_image and method.upper() in {"GET", "HEAD"}):
            frappe.throw("Appel externe désactivé dans la copie Articles.", frappe.PermissionError)
        return original(self, method, url, *args, **kwargs)
    request._articles_isolation = True
    requests.sessions.Session.request = request


def guard_document(doc, method=None, *args, **kwargs):
    if not active() or frappe.flags.articles_session_internal:
        return
    if doc.doctype in plan.DOCTYPES or doc.doctype == "File":
        ensure_catalogue_open()
        if (doc.doctype in {"Dossier Produit", "Document Produit"} or
                (doc.doctype == "File" and doc.attached_to_doctype in {"Dossier Produit", "Document Produit"})):
            from .fiches import copie_fermee
            if ((doc.doctype, doc.name) not in (frappe.flags.articles_withdraw_document, frappe.flags.articles_withdraw_field)
                    and copie_fermee()):
                frappe.throw("Les fiches se préparent sur la source publiée, hors copie.", frappe.PermissionError)
        if doc.doctype == "Dossier Produit" and doc.etat_traitement == "En attente" and doc.has_value_changed("token_traitement") and not frappe.flags.articles_document_tool:
            frappe.throw("Lancer le traitement depuis un outil Documents produit de la session.", frappe.PermissionError)
        if method == "on_trash" and frappe.flags.articles_withdraw_document != (doc.doctype, doc.name):
            frappe.throw("La suppression n'est pas transférable dans une session Articles. Désactiver l'article ou conserver la pièce jointe.")
        if doc.doctype == "File" and not doc.is_new():
            old = frappe.get_doc("File", doc.name)
            if doc.attached_to_field != old.attached_to_field:
                from customization_app.assistant_medias import est_photo_article
                retrait = frappe.flags.articles_withdraw_image_field == ("File", doc.name)
                champ_image = old.attached_to_field if retrait else doc.attached_to_field
                if (champ_image != "image" or not est_photo_article(old)
                        or plan.file_attachment(doc) != plan.file_attachment(old)):
                    frappe.throw("Seul le choix de l’image principale sur le même article est autorisé.")
            elif any(doc.get(k) != old.get(k) for k in ("file_url", "is_private", "attached_to_doctype", "attached_to_name")):
                frappe.throw("Ajouter une nouvelle pièce jointe au lieu de déplacer un fichier existant.")
    elif doc.doctype in {"Journal IA", "Observation Photo Produit"} and frappe.flags.articles_document_job:
        ensure_catalogue_open()
    elif doc.doctype == "Deleted Document" and frappe.flags.articles_withdraw_document:
        return
    elif doc.doctype not in {"Comment", "Version", "Activity Log", "Access Log", "Error Log", "User", "Sessions",
                           "Notification Log", "View Log", "Route History", "Web Page View", "ToDo"}:
        frappe.throw("Cette copie est réservée au catalogue Articles : " + doc.doctype, frappe.PermissionError)


def record_rename(doc, method, old, new, merge=False):
    if not active():
        return
    ensure_catalogue_open()
    if merge:
        frappe.throw("Les fusions ne sont pas autorisées dans une session Articles.")
    with internal():
        frappe.get_doc({"doctype": "Renommage Session Articles", "session_id": frappe.conf.articles_session_id,
                        "ancien_code": old, "nouveau_code": new}).insert(ignore_permissions=True)


def freeze(empreinte=None):
    lock()
    frappe.db.set_value(DT, frappe.conf.articles_session_id,
                        {"etat": "Approuvee" if empreinte else "En revue", "review_hash": empreinte})


def login_token(user):
    if not active() or not frappe.db.exists("User", user):
        frappe.throw("Cet utilisateur n'existe pas dans la copie. Créer une nouvelle session après son ajout à la source.")
    # Le coordinateur vérifie l'appartenance. Conserver les droits copiés de la source.
    frappe.db.set_value("User", user, "enabled", 1)
    members = json.loads(frappe.db.get_value(DT, frappe.conf.articles_session_id, "membres") or "[]")
    frappe.db.set_value(DT, frappe.conf.articles_session_id, "membres", json.dumps(sorted(set(members) | {user})))
    token = secrets.token_urlsafe(32)
    frappe.cache.set_value("articles-login:" + hashlib.sha256(token.encode()).hexdigest(), user, expires_in_sec=60)
    return {"token": token}


@frappe.whitelist(allow_guest=True, methods=["GET"])
def login(token):
    if not active() or not isinstance(token, str) or len(token) > 100:
        frappe.throw("Lien de connexion invalide.", frappe.PermissionError)
    key = "articles-login:" + hashlib.sha256(token.encode()).hexdigest()
    # GETDEL atomique : un lien ne peut pas être consommé deux fois.
    raw = frappe.cache.getdel(frappe.cache.make_key(key))
    if raw is None:
        frappe.throw("Lien expiré. Revenir à l'écran de session pour ouvrir le DEV.", frappe.PermissionError)
    import pickle
    user = pickle.loads(raw)
    frappe.local.login_manager.login_as(user)
    frappe.local.response.update(type="redirect", location="/app/item")
