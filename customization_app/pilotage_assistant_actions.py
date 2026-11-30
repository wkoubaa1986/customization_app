"""Actions du guide pilotage : proposition, confirmation humaine, trace native.

Le modèle ne reçoit aucun moyen d'écriture. Une proposition conserve sur le
serveur les valeurs et versions relues, liées au site et à l'utilisateur. Le
clic de confirmation transmet uniquement son jeton ; la sauvegarde repasse par
les permissions et validations natives du suivi des conteneurs.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from hashlib import sha256
from html import escape
import re
import secrets
import time

import frappe
from frappe import _
from redis.exceptions import LockError

from customization_app import pilotage_import_containers as C
from customization_app import pilotage_import_sources as S


PROPOSAL_TTL = 600
RECEIPT_TTL = 86400
PREFIX = "pilotage-assistant-action:v1:"
LABELS = {
    "arrival_date": "Arrivée prévue au port",
    "available_date": "Disponibilité magasin",
    "warehouse": "Destination",
    "status": "État logistique",
    "included_in_analysis": "Inclure dans l’analyse",
}


def _error(message, exception=None):
    frappe.throw(_(message), exception or frappe.ValidationError)


def _assistant_access():
    from customization_app.stock_achats_assistant_access import is_allowed
    if not is_allowed(frappe.session.user):
        _error("Cet assistant n’est pas ouvert à votre compte.", frappe.PermissionError)


def _ensure_enabled():
    from customization_app.pilotage_assistant import _settings
    if not _settings()["enabled"]:
        _error("L’assistant pilotage est désactivé. Aucune modification n’a été enregistrée.")


def _token_key(token):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        _error("Cette confirmation est invalide ou a expiré. Préparez une nouvelle proposition.")
    return PREFIX + sha256(token.encode()).hexdigest()


def _marker(token):
    return "assistant-pilotage:" + sha256(token.encode()).hexdigest()


def _load(token):
    record = frappe.cache.get_value(_token_key(token), expires=True)
    if not isinstance(record, dict):
        _error("Cette confirmation a expiré. Préparez une nouvelle proposition.")
    if record.get("user") != frappe.session.user or record.get("site") != frappe.local.site:
        _error("Cette confirmation appartient à un autre utilisateur ou site.", frappe.PermissionError)
    return record


def _store(token, record, ttl):
    key = _token_key(token)
    frappe.cache.set_value(key, record, expires_in_sec=ttl)
    # RedisWrapper peut absorber une indisponibilité réseau : ne jamais
    # présenter de bouton de confirmation dont le serveur n'a rien conservé.
    saved = frappe.cache.get_value(key, expires=True)
    if saved != record:
        _error("La confirmation n’a pas pu être conservée. Réessayez dans un instant.")


def _normalise_changes(changes):
    if not isinstance(changes, dict) or not changes or set(changes) - set(LABELS):
        _error("Choisissez uniquement les dates, la destination, l’état ou l’inclusion du conteneur.")
    clean = {}
    for field, value in changes.items():
        if field in ("arrival_date", "available_date"):
            if value in (None, ""):
                clean[field] = None
                continue
            try:
                if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                    raise ValueError
                clean[field] = date.fromisoformat(value).isoformat()
            except (TypeError, ValueError):
                _error("Précisez une date complète et valide pour le conteneur.")
        elif field == "included_in_analysis":
            if type(value) not in (bool, int) or value not in (0, 1):
                _error("L’inclusion dans l’analyse doit être oui ou non.")
            clean[field] = bool(value)
        elif field == "status":
            if value not in C.STATUSES:
                _error("Choisissez un état de prévision : À confirmer, Confirmé, Expédié ou En douane.")
            clean[field] = value
        else:
            if value in (None, ""):
                clean[field] = None
            elif not isinstance(value, str) or len(value) > 140 or value != value.strip():
                _error("Choisissez le nom exact de l’entrepôt de destination.")
            else:
                clean[field] = value
    return clean


def _native_preview(current, values):
    if current.get("tracking_name"):
        doc = frappe.get_doc(C.DOCTYPE, current["tracking_name"])
        doc.check_permission("write")
    else:
        doc = frappe.new_doc(C.DOCTYPE)
        doc.update({"source_list": values["source_list"], "container_no": values["container_no"]})
        doc.name = C.container_name(values["source_list"], values["container_no"])
        doc.check_permission("create")
    doc.update({field: values[field] for field in C.EDITABLE})
    doc.source_version = values["source_version"]
    C.validate_container(doc)


def _display(value):
    if value is None or value == "":
        return "Non renseigné"
    if type(value) is bool:
        return "Oui" if value else "Non"
    return str(value)


def prepare_container_update(action):
    """Préparer sans enregistrer ; cette fonction n'est pas une API publique."""
    _assistant_access()
    S._manage()
    _ensure_enabled()
    if not isinstance(action, dict) or action.get("kind") != "update_container" or set(action) - {
        "kind", "source_list", "container_no", "changes"
    }:
        _error("Cette action n’est pas disponible dans l’assistant pilotage.")
    clean = _normalise_changes(action.get("changes"))
    current = C.get_import_container(action.get("source_list"), action.get("container_no"))
    values = {field: current.get(field) for field in C.EDITABLE}
    values.update(source_list=current["source_list"], container_no=current["container_no"],
                  modified=current.get("modified"), source_version=current["source_version"])
    values.update(clean)
    _native_preview(current, values)
    changes = [{"field": field, "label": LABELS[field], "before": current.get(field), "after": value}
               for field, value in clean.items() if current.get(field) != value]
    if not changes:
        _error("Le conteneur possède déjà ces valeurs ; aucune modification à confirmer.")
    token = secrets.token_urlsafe(32)
    summary = f"{current['source_list']} · Conteneur {current['container_no']}"
    if current.get("counts"):
        summary += f" · {current['counts']['total']} lots"
    if current.get("requires_revalidation"):
        summary += ". Le suivi du conteneur sera revalidé."
    proposal = {"kind": "update_container", "token": token,
        "source_list": current["source_list"], "container_no": current["container_no"],
        "summary": summary,
        "changes": changes, "expires_in": PROPOSAL_TTL}
    _store(token, {"site": frappe.local.site, "user": frappe.session.user,
        "expires_at": time.time() + PROPOSAL_TTL, "status": "pending", "values": values,
        "proposal": proposal}, PROPOSAL_TTL)
    return proposal


def _receipt(record, audit_name, container, *, already_applied=False):
    values = record["values"]
    return {"status": "applied", "already_applied": already_applied,
        "source_list": values["source_list"], "container_no": values["container_no"],
        "tracking_name": container.get("tracking_name"), "audit_name": audit_name,
        "changes": record["proposal"]["changes"], "container": container,
        "message": ("Cette modification a déjà été enregistrée." if already_applied else
                    "Modification enregistrée après votre confirmation.")}


def _cached_receipt(token, record, receipt):
    updated = {**record, "status": "applied", "receipt": receipt}
    _store(token, updated, RECEIPT_TTL)


def _existing_audit(token, record):
    values = record["values"]
    return frappe.db.get_value("Comment", {
        "reference_doctype": C.DOCTYPE,
        "reference_name": C.container_name(values["source_list"], values["container_no"]),
        "comment_email": frappe.session.user,
        "subject": _marker(token),
        "comment_type": "Info",
    }, "name")


def _audit(token, record, container):
    doc = frappe.get_doc(C.DOCTYPE, container["tracking_name"])
    doc.check_permission("write")
    lines = "".join(
        "<li>" + escape(change["label"]) + " : " + escape(_display(change["before"])) +
        " → " + escape(_display(change["after"])) + "</li>"
        for change in record["proposal"]["changes"]
    )
    comment = doc.add_comment("Info", text=(
        "<p>Assistant pilotage — modification confirmée par " + escape(frappe.session.user) +
        ".</p><ul>" + lines + "</ul>"))
    comment.db_set("subject", _marker(token), update_modified=False)
    return comment.name


@frappe.whitelist(methods=["POST"])
def confirm_action(token):
    """Confirmer exactement la proposition stockée, une seule fois."""
    _assistant_access()
    S._manage()
    _ensure_enabled()
    key = _token_key(token)
    try:
        with frappe.cache.lock(frappe.cache.make_key(key + ":lock"), timeout=120, blocking_timeout=1):
            record = _load(token)
            if record.get("status") == "applied":
                receipt = deepcopy(record["receipt"])
                receipt.update(already_applied=True, message="Cette modification a déjà été enregistrée.")
                return receipt
            if record.get("status") != "pending":
                _error("Cette proposition a été annulée. Préparez une nouvelle proposition.")
            if time.time() >= record.get("expires_at", 0):
                _error("Cette confirmation a expiré. Préparez une nouvelle proposition.")
            values = record["values"]
            # Reprise après interruption entre commit SQL et écriture Redis :
            # la trace native permet de retrouver l'action sans la rejouer.
            audit_name = _existing_audit(token, record)
            if audit_name:
                container = C.get_import_container(values["source_list"], values["container_no"])
                receipt = _receipt(record, audit_name, container, already_applied=True)
                _cached_receipt(token, record, receipt)
                return receipt
            try:
                container = C.save_import_container(deepcopy(values))
                audit_name = _audit(token, record, container)
                # L'action et sa trace deviennent durables ensemble, avant
                # d'accuser réception ou de relâcher le verrou de confirmation.
                frappe.db.commit()
            except Exception:
                frappe.db.rollback()
                raise
            receipt = _receipt(record, audit_name, container)
            try:
                _cached_receipt(token, record, receipt)
            except Exception:
                # L'enregistrement SQL est déjà confirmé ; la prochaine
                # requête retrouvera sa trace durable si Redis est revenu.
                pass
            return receipt
    except LockError:
        _error("Cette confirmation est déjà en cours. Attendez un instant avant de réessayer.")


@frappe.whitelist(methods=["POST"])
def cancel_action(token):
    _assistant_access()
    S._access()
    key = _token_key(token)
    try:
        with frappe.cache.lock(frappe.cache.make_key(key + ":lock"), timeout=10, blocking_timeout=1):
            record = _load(token)
            if record.get("status") == "applied" or _existing_audit(token, record):
                _error("Cette modification est déjà enregistrée et ne peut pas être annulée par ce bouton.")
            _store(token, {**record, "status": "cancelled"}, PROPOSAL_TTL)
            return {"status": "cancelled", "message": "Proposition abandonnée ; aucune modification enregistrée."}
    except LockError:
        _error("Une confirmation est en cours. Attendez son résultat.")
