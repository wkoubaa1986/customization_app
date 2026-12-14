"""État durable, autorisations et API de sessions. Aucune restauration en requête HTTP."""
from __future__ import annotations

import json
import secrets
import re
from contextlib import contextmanager

import frappe
from frappe.utils import get_url, now_datetime

from . import plan

DT = "Session Articles MCP"
TECHNIQUES = {"assistant.chatgpt@aquaworld.local", "articles.chatgpt@aquaworld.local", "Guest"}
TERMINES = {"Publiee", "Abandonnee"}
OUTILS_NON_TRANSFERABLES = {"creer_champ_article", "modifier_champ_article"}


def config():
    return (getattr(frappe.local, "conf", {}) or {}).get("articles_sessions") or {}


def enabled():
    return bool(config().get("enabled") and not frappe.conf.get("articles_session_id"))


@contextmanager
def internal():
    previous = frappe.flags.articles_session_internal
    frappe.flags.articles_session_internal = True
    try:
        yield
    finally:
        frappe.flags.articles_session_internal = previous


def access():
    if not enabled():
        frappe.throw("Les sessions Articles ne sont pas configurées sur ce site.")
    if frappe.session.user == "Guest":
        frappe.throw("Authentification requise.", frappe.PermissionError)
    frappe.only_for(("Assistant Articles", "System Manager", "Item Manager"))


def reviewer():
    if frappe.session.user in TECHNIQUES:
        frappe.throw("La validation exige un utilisateur humain connecté à l'écran de revue.", frappe.PermissionError)
    frappe.only_for("System Manager")


def load(session, lock=False):
    access()
    if not isinstance(session, str) or not re.fullmatch(r"AS-[a-f0-9]{24}", session):
        frappe.throw("Identifiant de session invalide.")
    doc = frappe.get_doc(DT, session, for_update=lock)
    members = json.loads(doc.membres or "[]")
    if frappe.session.user not in {doc.owner, *members} and "System Manager" not in frappe.get_roles():
        frappe.throw("Cette session appartient à un autre utilisateur.", frappe.PermissionError)
    return doc


def save(doc, **values):
    with internal():
        doc.update(values)
        doc.save(ignore_permissions=True)
    return doc


def view(doc, details=False):
    result = {"session": doc.name, "titre": doc.titre, "etat": doc.etat, "source": doc.source_label,
              "copie_du": str(doc.snapshot_at) if doc.snapshot_at else None, "revision": doc.revision,
              "review_hash": doc.review_hash, "valide_par": doc.approved_by,
              "url_revue": get_url("/sessions-articles?session=" + doc.name),
              "message": doc.last_error or None,
              "peut_valider": frappe.session.user not in TECHNIQUES and "System Manager" in frappe.get_roles(),
              "peut_partager": frappe.session.user == doc.owner or "System Manager" in frappe.get_roles()}
    if doc.site_session and doc.etat not in {"Preparation", "Erreur", "Abandonnee"}:
        result["url_dev"] = get_url("/api/method/customization_app.sessions_articles.service.ouvrir_dev?session=" + doc.name)
    if doc.review_json:
        review = json.loads(doc.review_json)
        result["nombre_modifications"] = len(review["plan"]["operations"]) + len(review["plan"]["renames"])
        if details:
            result["revue"] = review
    if doc.result_json:
        result["publication"] = json.loads(doc.result_json)
    return result


@frappe.whitelist(methods=["POST"])
def ouvrir_session_articles(titre="Travail sur les articles", demande=None):
    """demande est une clé de reprise, jamais un identifiant implicite partagé."""
    access()
    cfg = config()
    if not cfg.get("source_site") or not cfg.get("db_admin_file") or not cfg.get("url_template"):
        frappe.throw("Configurer la source, le provisionnement et l'URL des sessions avant de les ouvrir.")
    if not isinstance(titre, str) or not 1 <= len(titre.strip()) <= 140:
        frappe.throw("Le titre doit contenir de 1 à 140 caractères.")
    if demande is not None and (not isinstance(demande, str) or not 1 <= len(demande) <= 100):
        frappe.throw("demande doit être une clé de reprise de 1 à 100 caractères.")
    key = plan.digest([frappe.session.user, demande]) if demande else None
    # Sérialiser les créations par utilisateur pour rendre les reprises idempotentes.
    frappe.db.get_value("User", frappe.session.user, "name", for_update=True)
    if key:
        old = frappe.db.get_value(DT, {"request_key": key}, "name")
        if old:
            return view(load(old))
    count = frappe.db.count(DT, {"owner": frappe.session.user, "etat": ["not in", list(TERMINES)]})
    if count >= int(cfg.get("max_sessions_per_user", 5)):
        frappe.throw("Fermer ou abandonner une session avant d'en créer une autre.")
    name = "AS-" + secrets.token_hex(12)
    with internal():
        doc = frappe.get_doc({"doctype": DT, "titre": titre.strip(), "etat": "Preparation",
                              "site_source": cfg["source_site"], "source_label": cfg.get("source_label", cfg["source_site"]),
                              "membres": "[]", "revision": 0, "request_key": key}).insert(ignore_permissions=True, set_name=name)
    frappe.enqueue("customization_app.sessions_articles.worker.preparer", session=name,
                   queue="long", timeout=7200, enqueue_after_commit=True)
    return view(doc)


@frappe.whitelist()
def voir_session_articles(session):
    return view(load(session), details=True)


@frappe.whitelist()
def mes_sessions_articles():
    access()
    result = []
    for name in frappe.get_all(DT, pluck="name", order_by="creation desc", limit_page_length=100):
        try:
            result.append(view(load(name)))
        except frappe.PermissionError:
            pass
    return result


def call_worker(doc, operation, **args):
    from .worker import session_rpc
    return session_rpc(doc, operation, **args)


@frappe.whitelist(methods=["POST"])
def preparer_revue_articles(session):
    doc = load(session, lock=True)
    if doc.etat not in {"Ouverte", "En revue"}:
        frappe.throw("La revue exige une session ouverte ou déjà en revue.")
    # Le même verrou système est utilisé par les écritures MCP et le Desk de la copie.
    result = call_worker(doc, "review")
    review = {"plan": result["plan"], "files": result.get("files", []), "snapshot_at": str(doc.snapshot_at), "source": doc.site_source}
    fingerprint = plan.digest(review)
    save(doc, etat="En revue", review_hash=fingerprint, review_json=plan.canonical(review),
         revision=(doc.revision or 0) + 1, approved_by=None, approved_at=None, last_error=None)
    return view(doc, details=True)


@frappe.whitelist(methods=["POST"])
def approuver(session, empreinte):
    reviewer()
    doc = load(session, lock=True)
    if doc.etat != "En revue" or not empreinte or empreinte != doc.review_hash:
        frappe.throw("La revue a changé. Relire le lot avant de le valider.")
    result = call_worker(doc, "review")
    review = json.loads(doc.review_json)
    if plan.digest([result["plan"], result.get("files", [])]) != plan.digest([review["plan"], review.get("files", [])]):
        frappe.throw("La copie a changé depuis la revue. Préparer une nouvelle revue.")
    call_worker(doc, "freeze", review_hash=doc.review_hash)
    save(doc, etat="Approuvee", approved_by=frappe.session.user, approved_at=now_datetime())
    return view(doc)


@frappe.whitelist(methods=["POST"])
def publier_session_articles(session, empreinte):
    doc = load(session, lock=True)
    if doc.etat == "Publiee" and empreinte == doc.review_hash:
        return view(doc)
    if doc.etat not in {"Approuvee", "Publication"} or not doc.approved_by or empreinte != doc.review_hash:
        frappe.throw("Publication refusée : une revue exacte doit avoir été approuvée par un validateur humain.", frappe.PermissionError)
    save(doc, etat="Publication", last_error=None)
    frappe.enqueue("customization_app.sessions_articles.worker.publier", session=doc.name,
                   queue="long", timeout=3600, enqueue_after_commit=True,
                   job_id="articles-publish-" + doc.name, deduplicate=True)
    return view(doc)


@frappe.whitelist(methods=["POST"])
def reprendre_session_articles(session):
    doc = load(session, lock=True)
    if doc.etat not in {"En revue", "Approuvee"}:
        frappe.throw("Reprise autorisée avant la publication seulement.")
    call_worker(doc, "unfreeze")
    save(doc, etat="Ouverte", approved_by=None, approved_at=None, review_hash=None, review_json=None)
    return view(doc)


@frappe.whitelist(methods=["POST"])
def abandonner_session_articles(session):
    doc = load(session, lock=True)
    if doc.etat == "Publication":
        frappe.throw("Attendre le résultat de la publication avant de fermer la session.")
    if doc.etat == "Publiee":
        frappe.throw("Cette session est déjà publiée.")
    if doc.site_session:
        call_worker(doc, "freeze", review_hash="abandonnee")
    save(doc, etat="Abandonnee")
    return view(doc)


@frappe.whitelist(methods=["POST"])
def partager(session, utilisateur):
    doc = load(session, lock=True)
    if frappe.session.user != doc.owner:
        reviewer()
    if doc.etat in TERMINES | {"Publication", "Preparation", "Erreur"}:
        frappe.throw("Le partage exige une session de travail disponible.")
    if not frappe.db.exists("User", {"name": utilisateur, "enabled": 1, "user_type": "System User"}):
        frappe.throw("Choisir un utilisateur ERPNext actif.")
    members = sorted(set(json.loads(doc.membres or "[]")) | {utilisateur})
    save(doc, membres=json.dumps(members))
    return view(doc)


@frappe.whitelist(methods=["GET"])
def ouvrir_dev(session):
    if frappe.session.user in TECHNIQUES:
        frappe.throw("Se connecter avec son compte ERPNext pour ouvrir la copie.", frappe.PermissionError)
    doc = load(session)
    if doc.etat not in {"Ouverte", "En revue", "Approuvee", "Publiee"}:
        frappe.throw("La copie n'est pas disponible.")
    result = call_worker(doc, "login", user=frappe.session.user)
    url = config()["url_template"].format(site=doc.site_session).rstrip("/")
    frappe.local.response.update(type="redirect", location=url + "/api/method/customization_app.sessions_articles.sandbox.login?token=" + result["token"])


def dispatch(nom, arguments):
    """Toutes les opérations du catalogue vont dans une copie explicitement choisie."""
    from customization_app import mcp_chatgpt as M
    if nom in OUTILS:
        return M.executer(globals()[nom], arguments)
    args = dict(arguments)
    session = args.pop("session", None)
    if not session:
        frappe.throw("Ouvrir une session avec ouvrir_session_articles, puis fournir son identifiant session à chaque outil. Aucune écriture effectuée.")
    doc = load(session, lock=True)
    if doc.etat not in {"Ouverte", "En revue", "Approuvee", "Publiee"}:
        return dict(view(doc), message="La session n'est pas prête. Consulter voir_session_articles.")
    from customization_app import mcp_articles as R
    if nom not in R.OUTILS_METIER:
        frappe.throw("Outil absent du catalogue Articles isolé.")
    if nom in OUTILS_NON_TRANSFERABLES:
        frappe.throw("Les changements de schéma nécessitent une migration distincte ; ils ne se publient pas dans un lot d'articles.")
    writing = R.OUTILS_METIER[nom][2]
    if writing and doc.etat != "Ouverte":
        frappe.throw("Cette session est en revue ou figée. Reprendre la session avant toute nouvelle modification.")
    result = call_worker(doc, "tool", tool=nom, arguments=args, user=frappe.session.user, writing=writing)
    return {"session": doc.name, "environnement": "SESSION DEV", "resultat": result}


_S = ["string", "Identifiant exact de la session Articles"]
OUTILS = {
    "ouvrir_session_articles": ("Créer une copie isolée fraîche de la source configurée. Préparation en arrière-plan. demande permet de reprendre le même appel sans créer de doublon.",
        {"titre": ["string", "Titre du travail"], "demande": ["string", "Clé de reprise unique à ce travail"]}, True, []),
    "mes_sessions_articles": ("Lister mes sessions de travail et leurs états.", {}, False, []),
    "voir_session_articles": ("Consulter l'état, la date de copie, les changements avant/après et le lien de revue de la session.", {"session": _S}, False, ["session"]),
    "preparer_revue_articles": ("Figer le lot à relire. La validation humaine se fait sur le lien de revue avec un compte ERPNext autorisé.", {"session": _S}, True, ["session"]),
    "publier_session_articles": ("Publier exactement une revue déjà approuvée par un humain. Contrôle des conflits et reprise idempotente côté cible.",
        {"session": _S, "empreinte": ["string", "review_hash de la revue approuvée"]}, True, ["session", "empreinte"]),
    "reprendre_session_articles": ("Rouvrir une session avant publication ; annule la validation précédente.", {"session": _S}, True, ["session"]),
    "abandonner_session_articles": ("Fermer une session sans publier ses modifications. La copie est conservée pour audit.", {"session": _S}, True, ["session"]),
}

INSTRUCTIONS = """SESSIONS ARTICLES : ouvrir une session par travail, puis attendre l'état Ouverte.
Chaque outil métier exige le paramètre session. Ne jamais omettre ou réutiliser l'identifiant d'un autre travail.
Les modifications restent dans cette copie. Fournir le lien url_revue pour voir la copie et la liste avant/après.
preparer_revue_articles fige un lot à relire. Seul un humain autorisé connecté à l'écran ERPNext peut l'approuver.
publier_session_articles exige l'empreinte de cette approbation et vérifie à nouveau les conflits sur la source.
Une copie n'est pas une synchronisation continue : toujours annoncer sa date et son environnement source.
"""
