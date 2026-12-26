"""État durable, autorisations et API de sessions. Aucune restauration en requête HTTP."""
from __future__ import annotations

import json
import secrets
import re
from contextlib import contextmanager
from contextvars import ContextVar

import frappe
from frappe.utils import get_url, now_datetime, escape_html

from . import plan, selection

DT = "Session Articles MCP"
VALIDATEUR = "Validateur Sessions Articles"
ROLES_REVUE = {"System Manager", VALIDATEUR}
TECHNIQUES = {"assistant.chatgpt@aquaworld.local", "articles.chatgpt@aquaworld.local", "Guest"}
TERMINES = {"Publiee", "Abandonnee"}
OUTILS_NON_TRANSFERABLES = {"creer_champ_article", "modifier_champ_article"}
_VIA_MCP = ContextVar("articles_via_mcp", default=False)
_ABANDON_APRES_VALIDATION = ("Demander à l’utilisateur de la publier, ou de l’abandonner lui-même "
                            "sur l’écran de revue.")
_ABANDON_MCP = "Ne jamais abandonner une session validée. " + _ABANDON_APRES_VALIDATION


def config():
    return (getattr(frappe.local, "conf", {}) or {}).get("articles_sessions") or {}


def enabled():
    return config().get("enabled") in (True, "1") and not frappe.conf.get("articles_session_id")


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
    if not can_review():
        frappe.only_for(("Assistant Articles", "Item Manager"))


def can_review():
    user = frappe.session.user
    return user not in TECHNIQUES and (user == "Administrator" or not ROLES_REVUE.isdisjoint(frappe.get_roles()))


def can_manage():
    user = frappe.session.user
    return user not in TECHNIQUES and (user == "Administrator" or "System Manager" in frappe.get_roles())


def reviewer():
    if not can_review():
        frappe.throw("La validation exige un utilisateur humain connecté à l'écran de revue.", frappe.PermissionError)


def load(session, lock=False):
    access()
    if not isinstance(session, str) or not re.fullmatch(r"AS-[a-f0-9]{24}", session):
        frappe.throw("Identifiant de session invalide.")
    doc = frappe.get_doc(DT, session, for_update=lock)
    members = json.loads(doc.membres or "[]")
    if frappe.session.user not in {doc.owner, *members} and not can_review():
        frappe.throw("Cette session appartient à un autre utilisateur.", frappe.PermissionError)
    return doc


def save(doc, **values):
    with internal():
        doc.update(values)
        doc.save(ignore_permissions=True)
    return doc


def _url_revue(session):
    return get_url("/sessions-articles?session=" + session)


def _approval_protected(doc):
    return doc.etat == "Approuvee" and (_VIA_MCP.get() or frappe.session.user in TECHNIQUES)


def view(doc, details=False):
    protected = _approval_protected(doc)
    result = {"session": doc.name, "titre": doc.titre, "etat": doc.etat, "source": doc.source_label,
              "compte_partage": doc.owner in TECHNIQUES and doc.owner != "Guest",
              "copie_du": str(doc.snapshot_at) if doc.snapshot_at else None, "revision": doc.revision,
              "review_hash": doc.review_hash, "valide_par": doc.approved_by,
              "url_revue": _url_revue(doc.name),
              "message": doc.last_error or None,
              "peut_valider": can_review() and not _VIA_MCP.get(),
              "peut_reprendre": bool(doc.site_session and doc.etat in {"En revue", "Approuvee"} and not protected),
              "peut_abandonner": doc.etat not in TERMINES and doc.etat != "Publication" and not protected,
              "peut_partager": (frappe.session.user == doc.owner or can_manage())
                               and doc.etat in {"Ouverte", "En revue", "Approuvee"}}
    if doc.site_session and doc.etat in TERMINES and can_manage():
        from .purge import retention, eligible
        result["peut_purger"] = eligible(doc, retention(config()), now_datetime())
    if doc.site_session and doc.etat not in {"Preparation", "Erreur", "Abandonnee"}:
        result["url_dev"] = get_url("/api/method/customization_app.sessions_articles.service.ouvrir_dev?session=" + doc.name)
    if doc.review_json:
        review = json.loads(doc.review_json)
        rows = review["choices"] if "choices" in review else selection.lines(review["plan"])
        result["nombre_modifications"] = len(rows) + len(plan.units(review["plan"]))
        result["annulation_de"] = review.get("inverse_of")
        if details:
            result["revue"] = review
            result["changements"] = rows
    if doc.result_json:
        result["publication"] = json.loads(doc.result_json)
    return result


def _suite_session(doc):
    if doc.etat == "Ouverte":
        return "Continuer le travail dans cette session en fournissant son identifiant."
    if doc.etat == "En revue":
        debut = "La reprendre avec reprendre_session_articles, attendre" if doc.site_session else "Attendre"
        return debut + " la validation humaine ou l’abandonner avec abandonner_session_articles."
    if doc.etat == "Approuvee":
        reprise = " Pour la corriger, il peut cliquer sur « Reprendre les modifications »." if doc.site_session else ""
        return _ABANDON_MCP + reprise
    if doc.etat == "Publication":
        return "Attendre le résultat de la publication et consulter voir_session_articles."
    return "Consulter voir_session_articles ou l’abandonner avec abandonner_session_articles."


def _filtre_actives(owner):
    return {"owner": owner, "etat": ["not in", sorted(TERMINES)]}


def _verifier_plafond(owner):
    from customization_app.assistant_editeur_articles import ErreurEdition

    limite = int(config().get("max_sessions_per_user", 1))
    # Lecture courante après l'attente du verrou User, même en REPEATABLE READ.
    actives = frappe.db.get_values(
        DT, _filtre_actives(owner),
        ["name", "titre", "etat", "site_session"], as_dict=True, order_by="creation desc", for_update=True)
    if len(actives) < limite:
        return
    sessions = [dict(session=d.name, titre=d.titre, etat=d.etat, url_revue=_url_revue(d.name),
                     action=_suite_session(d)) for d in actives]
    lignes = [f"Limite de sessions actives atteinte ({limite}). Aucune nouvelle copie créée."]
    lignes.append("Tout validateur Sessions Articles peut ouvrir le lien avec son propre compte ERPNext pour "
                  "terminer la revue et publier, ou abandonner avec accord avant la publication.")
    lignes.extend(f"{s['session']} · {s['titre']} ({s['etat']}) — {s['action']} {s['url_revue']}" for s in sessions)
    raise ErreurEdition("\n".join(lignes), code="ACTIVE_SESSION_LIMIT", limite=limite, sessions_actives=sessions)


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
        old = frappe.db.get_value(DT, {"request_key": key}, "name", for_update=True)
        if old:
            return view(load(old, lock=True))
    _verifier_plafond(frappe.session.user)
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
    if can_review():
        # Le compte partagé peut être bloqué par une vieille copie. Une ancienne
        # publication doit aussi rester accessible pour préparer son annulation.
        docs = frappe.get_all(DT, fields=["*"], order_by="creation desc")
        return sorted(map(view, docs), key=lambda row: row["etat"] in TERMINES)
    result = []
    # Une session ancienne peut encore occuper la place de l'utilisateur.
    actives = frappe.get_all(DT, filters=_filtre_actives(frappe.session.user), pluck="name", order_by="creation desc")
    recentes = frappe.get_all(DT, pluck="name", order_by="creation desc", limit_page_length=100)
    for name in dict.fromkeys(actives + recentes):
        try:
            result.append(view(load(name)))
        except frappe.PermissionError:
            pass
    return result


def call_worker(doc, operation, **args):
    from .worker import session_rpc
    return session_rpc(doc, operation, **args)


def _protect_approval(doc, *, abandon=False):
    if _approval_protected(doc):
        action = _ABANDON_APRES_VALIDATION if abandon or not doc.site_session else (
            "Demander à l’utilisateur de la publier, ou de cliquer sur « Reprendre les modifications » "
            "sur l’écran de revue s’il veut la changer.")
        frappe.throw(f"La session est validée par {escape_html(doc.approved_by or 'un responsable')}. {action}",
                     frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def preparer_changement_unite(session, article, nouvelle_unite, facteur, motif):
    from .conversion_unites import request
    doc = load(session, lock=True)
    _protect_approval(doc)
    if doc.etat != "Ouverte":
        frappe.throw("Le changement d’unité exige une session ouverte.")
    req = request(article, nouvelle_unite, facteur, motif)
    return dict(session=session, environnement="SESSION DEV",
                changement_unite=call_worker(doc, "unit", demande=req, user=frappe.session.user))


@frappe.whitelist(methods=["POST"])
def preparer_revue_articles(session):
    doc = load(session, lock=True)
    if doc.etat not in {"Ouverte", "En revue"}:
        frappe.throw("La revue exige une session ouverte ou déjà en revue.")
    if not doc.site_session:
        frappe.throw("Revenir à la publication d’origine pour recalculer son annulation.")
    # Le même verrou système est utilisé par les écritures MCP et le Desk de la copie.
    result = call_worker(doc, "review")
    if doc.etat == "En revue" and doc.review_json and selection.approved_content(result, json.loads(doc.review_json)):
        return view(doc, details=True)
    review = {"plan": result["plan"], "files": result.get("files", []), "snapshot_at": str(doc.snapshot_at), "source": doc.site_source}
    fingerprint = plan.review_hash(review)
    save(doc, etat="En revue", review_hash=fingerprint, review_json=plan.canonical(review),
         revision=(doc.revision or 0) + 1, approved_by=None, approved_at=None, last_error=None)
    return view(doc, details=True)


def _unit_change(unit):
    return dict(id=plan.digest(unit), kind="unite", doctype="Item", name=unit["article"],
                before=unit["ancienne_unite"], after=unit["nouvelle_unite"])


@frappe.whitelist()
def voir_changements_session(session):
    doc = load(session, lock=True)
    review = None
    if doc.etat == "Ouverte":
        lines = call_worker(doc, "changes", user=frappe.session.user)
        if isinstance(lines, dict):
            review = lines
    elif doc.review_json:
        review = json.loads(doc.review_json)["plan"]
    else:
        frappe.throw("La session n’a pas encore de changements consultables.")
    if review is not None:
        lines = selection.lines(review)
    units = plan.units(review or {})
    result = dict(session=session, changements=[_unit_change(u) for u in units])
    if len(units) == 1:
        result["changement_unite"] = units[0]
    elif units:
        result["changements_unite"] = units
    for line in lines:
        summary = {k: v for k, v in line.items() if k not in {"before", "after"}}
        for key in ("before", "after"):
            if line["kind"] in {"field", "rename", "row"}:
                value = plan.canonical(line[key])
                summary[key] = value if len(value) <= 160 else value[:159] + "…"
        result["changements"].append(summary)
    return result


@frappe.whitelist(methods=["POST"])
def retirer_changement_session(session, changement):
    doc = load(session, lock=True)
    _protect_approval(doc)
    if doc.etat != "Ouverte":
        frappe.throw("Reprendre la session avant de retirer un changement de la copie.")
    return call_worker(doc, "withdraw", identifier=changement, user=frappe.session.user)


@frappe.whitelist(methods=["POST"])
def selectionner(session, empreinte, garder):
    doc = load(session, lock=True)
    if doc.etat != "En revue" or not empreinte or empreinte != doc.review_hash:
        frappe.throw("La revue a changé. Relire le lot avant de choisir.")
    old = json.loads(doc.review_json)
    ids = json.loads(garder) if isinstance(garder, str) else garder
    if old.get("inverse_of"):
        reviewer()
        current = _inverse_review(old["inverse_of"], old["original_hash"], doc.site_source)
    else:
        current = dict(call_worker(doc, "review"), source=doc.site_source, snapshot_at=str(doc.snapshot_at))
    if not selection.approved_content(current, old):
        frappe.throw("Le lot a changé. Préparer une nouvelle revue.")
    try:
        review = selection.with_choices(current, ids)
    except ValueError as exc:
        frappe.throw(escape_html(str(exc)))
    save(doc, review_hash=plan.review_hash(review), review_json=plan.canonical(review), revision=(doc.revision or 0) + 1)
    return view(doc, details=True)


def _inverse_review(original, fingerprint, source):
    from .worker import source_rpc
    if config().get("source_site") != source:
        frappe.throw("La source configurée a changé depuis la publication.")
    from customization_app.assistant_editeur_articles import ErreurEdition
    try:
        return source_rpc("inverse_review", session=original, original_hash=fingerprint, user=frappe.session.user)
    except ErreurEdition as exc:
        frappe.msgprint(escape_html(str(exc)))
        raise


@frappe.whitelist(methods=["POST"])
def preparer_annulation_publication(session):
    reviewer()
    frappe.db.get_value("User", frappe.session.user, "name", for_update=True)
    source = load(session, lock=True)
    if source.etat != "Publiee" or not source.result_json or json.loads(source.result_json).get("annulation_de"):
        frappe.throw("Choisir une publication d’origine terminée.")
    name = "AS-" + plan.digest(["annulation", session])[:24]
    old = load(name, lock=True) if frappe.db.get_value(DT, name, "name", for_update=True) else None
    if old and old.etat in {"Approuvee", "Publication", "Publiee"}:
        return view(old, details=True)
    # Le lot inverse a sa propre session, même s'il n'a pas de site de copie.
    if not old or old.etat == "Abandonnee":
        owner = old.owner if old else frappe.session.user
        if owner != frappe.session.user:
            frappe.db.get_value("User", owner, "name", for_update=True)
        _verifier_plafond(owner)
    review = _inverse_review(session, source.review_hash, source.site_source)
    if old and old.etat == "En revue" and selection.approved_content(review, json.loads(old.review_json)):
        return view(old, details=True)
    values = dict(etat="En revue", review_hash=plan.review_hash(review), review_json=plan.canonical(review),
                  approved_by=None, approved_at=None, last_error=None, revision=(old.revision if old else 0) + 1)
    if old:
        save(old, **values)
        return view(old, details=True)
    with internal():
        doc = frappe.get_doc(dict(doctype=DT, titre=("Annulation · " + source.titre)[:140], site_source=source.site_source,
                                  source_label=source.source_label, membres="[]", **values)).insert(ignore_permissions=True, set_name=name)
    return view(doc, details=True)


@frappe.whitelist(methods=["POST"])
def approuver(session, empreinte):
    if _VIA_MCP.get():
        frappe.throw("Valider le lot depuis l’écran de revue ERPNext.", frappe.PermissionError)
    reviewer()
    doc = load(session, lock=True)
    if doc.etat != "En revue" or not empreinte or empreinte != doc.review_hash:
        frappe.throw("La revue a changé. Relire le lot avant de le valider.")
    review = json.loads(doc.review_json)
    if review.get("inverse_of"):
        expected = _inverse_review(review["inverse_of"], review["original_hash"], doc.site_source)
        if not selection.approved_content(expected, review):
            frappe.throw("L’annulation a changé. La préparer à nouveau depuis la publication d’origine.")
    else:
        result = call_worker(doc, "review")
        if not selection.approved_content(result, review):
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
    _protect_approval(doc)
    if doc.etat not in {"En revue", "Approuvee"}:
        frappe.throw("Reprise autorisée avant la publication seulement.")
    if not doc.site_session:
        frappe.throw("Abandonner ce lot inverse puis le préparer depuis la publication d’origine.")
    call_worker(doc, "unfreeze")
    save(doc, etat="Ouverte", approved_by=None, approved_at=None, review_hash=None, review_json=None)
    return view(doc)


@frappe.whitelist(methods=["POST"])
def abandonner_session_articles(session):
    doc = load(session, lock=True)
    _protect_approval(doc, abandon=True)
    if doc.etat == "Abandonnee":
        return view(doc)
    if doc.etat == "Publication":
        frappe.throw("Attendre le résultat de la publication avant de fermer la session.")
    if doc.etat == "Publiee":
        frappe.throw("Cette session est déjà publiée.")
    if doc.site_session:
        call_worker(doc, "freeze", review_hash="abandonnee")
    site = doc.site_session
    if not site and doc.etat in {"Preparation", "Erreur"}:
        from .provision import site_interrompu
        site = site_interrompu(doc, config())
    save(doc, etat="Abandonnee", site_session=site)
    return view(doc)


@frappe.whitelist(methods=["POST"])
def partager(session, utilisateur):
    doc = load(session, lock=True)
    if frappe.session.user != doc.owner and not can_manage():
        frappe.throw("Seuls le propriétaire et un gestionnaire peuvent partager la session.", frappe.PermissionError)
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
    if not doc.site_session or doc.etat not in {"Ouverte", "En revue", "Approuvee", "Publiee"}:
        frappe.throw("La copie n'est pas disponible.")
    result = call_worker(doc, "login", user=frappe.session.user)
    url = config()["url_template"].format(site=doc.site_session).rstrip("/")
    frappe.local.response.update(type="redirect", location=url + "/api/method/customization_app.sessions_articles.sandbox.login?token=" + result["token"])


def _resultat(nom, resultat, session=None):
    if ((nom == "telecharger_document_produit" and "blob" in resultat)
            or (nom in {"voir_media_fiche", "apercu_fiche"} and "images_mcp" in resultat)):
        from .medias import fichier_mcp
        return fichier_mcp(resultat, session)
    if not session:
        return {"environnement": "Source publiée", "resultat": resultat}
    if nom == "detecter_erreurs_catalogue":
        for anomalie in resultat["anomalies"]:
            proposition = anomalie["proposition"]
            if isinstance(proposition, dict):
                proposition["arguments"]["session"] = session
    return {"session": session, "environnement": "Session " + session, "resultat": resultat}


def dispatch(nom, arguments):
    # Le MCP Articles accepte aussi une connexion ERPNext individuelle.
    # Distinguer l’appel de l’agent d’une action humaine sur l’écran de revue.
    token = _VIA_MCP.set(True)
    try:
        return _dispatch(nom, arguments)
    finally:
        _VIA_MCP.reset(token)


def _dispatch(nom, arguments):
    """Consultation publiée, fiche directe si activée ou travail dans la copie explicite."""
    from customization_app import mcp_chatgpt as M
    from customization_app import mcp_articles as R
    if nom in OUTILS:
        return M.executer(globals()[nom], arguments)
    from . import fiches
    if fiches.direct(nom):
        if "session" in arguments:
            frappe.throw("Omettez session. Cette fiche porte sur un article déjà publié.")
        if nom in fiches.ECRITURES:
            from .worker import source_rpc

            access()
            try:
                fiches.accord_ia(nom, arguments)
                modifier = fiches.modification(nom, arguments)
            except ValueError as exc:
                raise frappe.ValidationError(str(exc)) from exc
            actives = fiches.sessions_actives() if modifier and nom != "enregistrer_format_fiche" else {}
            return _resultat(nom, source_rpc("write_fiche", tool=nom, user=frappe.session.user,
                                              arguments=arguments, sessions_actives=actives))
        if nom in R.F.OUTILS_DIRECTS and nom in fiches.LECTURES:
            from .worker import source_rpc

            access()
            return _resultat(nom, source_rpc("read_tool", tool=nom, user=frappe.session.user, arguments=arguments))
    if nom not in R.OUTILS_COPIE:
        frappe.throw("Outil absent du catalogue Articles isolé.")
    writing = R.OUTILS_COPIE[nom][2]
    if not writing and "session" not in arguments:
        from .worker import source_rpc
        access()
        result = source_rpc("read_tool", tool=nom, user=frappe.session.user, arguments=arguments)
        return _resultat(nom, result)
    args = dict(arguments)
    session = args.pop("session", None)
    if not session:
        frappe.throw("Fournir un identifiant session valide. Consulter mes_sessions_articles avant toute ouverture.")
    doc = load(session, lock=True)
    if doc.etat not in {"Ouverte", "En revue", "Approuvee", "Publiee"}:
        return dict(view(doc), message="La session n'est pas prête. Consulter voir_session_articles.")
    if nom in OUTILS_NON_TRANSFERABLES:
        frappe.throw("Les changements de schéma nécessitent une migration distincte ; ils ne se publient pas dans un lot d'articles.")
    if writing and doc.etat != "Ouverte":
        _protect_approval(doc)
        frappe.throw("Cette session est en revue ou figée. Reprendre la session avant toute nouvelle modification.")
    result = call_worker(doc, "tool", tool=nom, arguments=args, user=frappe.session.user, writing=writing)
    return _resultat(nom, result, doc.name)


_S = ["string", "Identifiant exact de la session Articles"]
_SESSION_UNIQUE = ("Une seule session active par utilisateur. Appeler mes_sessions_articles avant d’en ouvrir une. "
                   "Ne jamais en ouvrir une seconde, même pendant la revue.")
OUTILS = {
    "preparer_changement_unite": ("Corriger l’unité de stock et les documents validés dans la même session que les autres corrections. "
        "Plusieurs articles sont possibles dans la même session. Pour remplacer une conversion, retirer d’abord celle de cet article. "
        "Utiliser le code actuel de l’article, même après renommage. Pour une unité mal saisie, facteur 1 conserve quantités, prix et coûts. "
        "Une autre unité de stock historique est convertie seulement si son facteur dans la table des unités de l’article vaut exactement 1. "
        "Pour passer de 100 g à 1 kg, facteur 10. Ne jamais deviner le facteur. En cas de doute, le demander à l’utilisateur. "
        "Présenter le stock, les tarifs, alertes et refus avant la revue humaine.",
        {"session": _S, "article": ["string", "Code article exact"], "nouvelle_unite": ["string", "Unité ERPNext existante"],
         "facteur": ["number", "Nombre d’anciennes unités pour une nouvelle"], "motif": ["string", "Motif de la correction"]},
        True, ["session", "article", "nouvelle_unite", "facteur", "motif"]),
    "ouvrir_session_articles": (_SESSION_UNIQUE + " Créer une copie isolée uniquement pour modifier le catalogue. "
        "Préparation en arrière-plan. Réutiliser la même clé demande en cas de nouvel essai.",
        {"titre": ["string", "Titre du travail"], "demande": ["string", "Clé de reprise unique à ce travail"]}, True, []),
    "mes_sessions_articles": ("Lister mes sessions, leurs états et leurs liens de revue. " + _SESSION_UNIQUE, {}, False, []),
    "voir_session_articles": ("Consulter l'état, la date de copie, les changements avant/après et le lien de revue de la session.", {"session": _S}, False, ["session"]),
    "voir_changements_session": ("Lister les changements de la copie avec leur identifiant.", {"session": _S}, False, ["session"]),
    "retirer_changement_session": ("Rétablir dans la copie ouverte la valeur de départ d’un changement.",
        {"session": _S, "changement": ["string", "Identifiant obtenu par voir_changements_session"]}, True, ["session", "changement"]),
    "preparer_annulation_publication": ("Préparer le lot inverse d’une publication pour sa revue humaine (validateur autorisé).",
        {"session": _S}, True, ["session"]),
    "preparer_revue_articles": ("Figer le lot à relire. La validation humaine se fait sur le lien de revue avec un compte ERPNext autorisé.", {"session": _S}, True, ["session"]),
    "publier_session_articles": ("Publier exactement une revue déjà approuvée par un humain. Contrôle des conflits et reprise idempotente côté cible.",
        {"session": _S, "empreinte": ["string", "review_hash de la revue approuvée"]}, True, ["session", "empreinte"]),
    "reprendre_session_articles": ("Rouvrir une session En revue. Après validation, seul un humain peut la reprendre "
        "sur l’écran de revue avec « Reprendre les modifications ».", {"session": _S}, True, ["session"]),
    "abandonner_session_articles": ("Fermer une session avant validation avec l’accord de l’utilisateur, sans publier. "
        "La copie est conservée pour audit. " + _ABANDON_MCP, {"session": _S}, True, ["session"]),
}

INSTRUCTIONS = f"""SESSIONS ARTICLES
{_SESSION_UNIQUE}
Pour une recherche ou une consultation du catalogue publié, omettre session. Ne créer aucune copie pour lire.
Pour lire les modifications en cours, fournir session. Préciser si le résultat vient de la source publiée ou de la copie.
Pour modifier le catalogue, utiliser la session Ouverte du travail en cours. Si elle est en préparation, attendre.
En revue, utiliser reprendre_session_articles pour la corriger ou attendre la validation humaine.
{_ABANDON_MCP}
Pour modifier une session approuvée, demander à l’utilisateur de cliquer sur « Reprendre les modifications » dans la revue.
Appeler preparer_changement_unite pour chaque article dans la même session. Une seule conversion par article à la fois.
Si elle concerne un autre travail, demander à l’utilisateur comment le terminer avant de poursuivre.
Uniquement pour les opérations dont le schéma exige session, en l’absence de session active, appeler ouvrir_session_articles et attendre l’état Ouverte.
Les modifications restent dans cette copie. Fournir le lien url_revue pour voir la copie et la liste avant/après.
voir_changements_session liste les identifiants ; retirer_changement_session remet une valeur à son état de départ dans la copie ouverte.
preparer_annulation_publication prépare un lot inverse pour une nouvelle validation humaine.
preparer_revue_articles fige un lot à relire. Seul un humain autorisé connecté à l'écran ERPNext peut l'approuver.
publier_session_articles exige l'empreinte de cette approbation et vérifie à nouveau les conflits sur la source.
Une copie n'est pas une synchronisation continue : toujours annoncer sa date et son environnement source.
"""
