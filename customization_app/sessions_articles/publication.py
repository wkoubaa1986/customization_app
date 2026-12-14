"""Publication transactionnelle sur la source, sous les droits du validateur humain."""
from __future__ import annotations

import hashlib
import json
import copy
from pathlib import Path
from unittest.mock import patch

import frappe

from . import catalogue, plan
from .service import internal, TECHNIQUES

RECEIPT = "Publication Articles MCP"


def _fail(message, **details):
    from customization_app.assistant_editeur_articles import ErreurEdition
    raise ErreurEdition(message, code="PUBLICATION_CONFLICT", **details)


def _live(changes):
    signature, links = catalogue.schema()
    documents = {dt: {} for dt in plan.DOCTYPES}
    identities = {dt: {} for dt in plan.DOCTYPES}
    targets = {(o["doctype"], o["name"]) for o in changes["operations"]}
    targets |= {("Item", r[key]) for r in changes["renames"] for key in ("old", "new")}
    reverse = {r["new"]: r["old"] for r in changes["renames"]}
    for dt, name in sorted(targets):
        # Un article renommé dans le plan porte encore son ancien nom sur la source.
        names = {name, reverse.get(name, name)} if dt == "Item" else {name}
        for actual in sorted(names):
            exists = frappe.db.get_value(dt, actual, "name", for_update=True)
            if exists:
                doc = frappe.get_doc(dt, actual, for_update=True)
                documents[dt][doc.name] = catalogue.document(doc)
                identities[dt][doc.name] = str(doc.creation)
    return {"schema": signature, "links": links, "documents": documents, "identities": identities}


def _references(dt, values):
    if dt == "File" and values.get("attached_to_doctype") == "Item" and values.get("attached_to_name"):
        yield "Item", values["attached_to_name"]
    for df in frappe.get_meta(dt).fields:
        value = values.get(df.fieldname)
        if df.fieldtype == "Link" and value:
            yield df.options, value
        elif df.fieldtype in {"Table", "Table MultiSelect"}:
            for row in value or []:
                yield from _references(df.options, row)


def _ordered_creations(operations):
    pending = {(o["doctype"], o["name"]): o for o in operations if o["action"] == "create"}
    while pending:
        ready = [key for key, op in pending.items()
                 if not (set(_references(op["doctype"], op["after"])) - {key}) & pending.keys()]
        if not ready:
            _fail("Les nouveaux documents ont des dépendances circulaires. Séparer leur création et leurs liens.")
        for key in ready:
            yield pending.pop(key)


def _copy_files(args, created):
    source = Path(args["session_directory"]).resolve()
    marker = json.loads((source / "site_config.json").read_text())
    if marker.get("articles_session_id") != args["session"]:
        _fail("Le dossier des fichiers n'appartient pas à cette session.")
    root = Path(frappe.get_site_path()).resolve()
    for entry in args["review"].get("files", []):
        url = entry["url"]
        if not url.startswith(("/files/", "/private/files/")):
            _fail("URL de pièce jointe non locale.")
        relative = url.lstrip("/") if url.startswith("/private/") else "public" + url
        original, target = (source / relative).resolve(), (root / relative).resolve()
        if not original.is_relative_to(source) or not target.is_relative_to(root):
            _fail("Pièce jointe hors du site.")
        content = original.read_bytes()
        if len(content) != entry["size"] or hashlib.sha256(content).hexdigest() != entry["sha256"]:
            _fail("Une pièce jointe a changé depuis la validation.")
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() != entry["sha256"]:
                _fail("Un fichier différent occupe déjà cette URL sur la source : " + url)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("xb") as output:
            output.write(content)
        created.append((url, target))


def _set_values(doc, values):
    for key, value in values.items():
        if key == "name":
            continue
        df = doc.meta.get_field(key)
        if not df or df.fieldtype == "Password" or key in plan.IGNORE or key.startswith("_"):
            _fail("Champ interdit dans la publication : " + str(key))
        if df.permlevel and frappe.session.user != "Administrator" and df.permlevel not in doc.get_permlevel_access("write"):
            frappe.throw("Droit de champ manquant : " + key, frappe.PermissionError)
        # Frappe complète les lignes enfants en place : la revue approuvée doit rester immuable.
        doc.set(key, copy.deepcopy(value))


def _prepare_attachment(doc):
    if doc.is_remote_file:
        return
    # Le blob local est déjà vérifié et copié. Le support File du bench conserve
    # ainsi son URL sans réencoder l'image, renommer le fichier ou l'effacer au rollback.
    from frappe.core.doctype.file.utils import get_content_hash
    content = doc.get_content()
    doc.file_size = doc.check_max_file_size()
    doc.content_hash = get_content_hash(content)
    doc.flags.copy_from_existing_file = True


def publish(args):
    if frappe.conf.get("articles_session_id") or not frappe.conf.get("articles_sessions_publication_enabled"):
        _fail("Cette cible n'autorise pas les publications de sessions Articles.")
    review = args["review"]
    if review["source"] != frappe.local.site or plan.digest(review) != args["review_hash"]:
        _fail("Source ou empreinte de revue incorrecte.")
    if args["approved_by"] in TECHNIQUES:
        frappe.throw("Validation humaine requise.", frappe.PermissionError)
    frappe.set_user(args["approved_by"])
    frappe.only_for("System Manager")
    if not frappe.db.get_value("User", frappe.session.user, "enabled"):
        frappe.throw("Le validateur n'est plus actif.", frappe.PermissionError)
    # Toutes les publications sont sérialisées ; les modifications ERP ordinaires sont protégées par les verrous de lignes.
    locked = frappe.db.sql("select GET_LOCK(%s, 30)", ("articles-publication:" + frappe.local.site,))[0][0]
    if locked != 1:
        _fail("Une autre publication est en cours. Réessayer.")
    try:
        receipt = frappe.db.get_value(RECEIPT, args["session"], ["review_hash", "result_json"], as_dict=True, for_update=True)
        if receipt:
            if receipt.review_hash != args["review_hash"]:
                _fail("Cette session a déjà publié un autre lot.")
            return dict(json.loads(receipt.result_json), deja_publie=True)
        changes = review["plan"]
        if any(o["doctype"] not in plan.DOCTYPES or o["action"] not in {"create", "update"} for o in changes["operations"]):
            _fail("Opération hors du catalogue autorisé.")
        if any(o["doctype"] == "File" and o["action"] != "create" for o in changes["operations"]):
            _fail("Une pièce jointe existante ne se déplace pas dans un lot. Ajouter une nouvelle pièce jointe.")
        conflicts = plan.conflicts(changes, _live(changes))
        if conflicts:
            _fail("La production a changé depuis la copie. Aucune modification appliquée ; reprendre le lot et résoudre les conflits.", conflits=conflicts)
        created_files = []
        try:
            _copy_files(args, created_files)
            # Un hook qui tente un commit intermédiaire doit faire échouer le lot, pas le publier partiellement.
            with patch.object(frappe.db, "commit", side_effect=RuntimeError("Commit intermédiaire interdit pendant la publication")):
                for rename in changes["renames"]:
                    frappe.rename_doc("Item", rename["old"], rename["new"], merge=False,
                                      show_alert=False, rebuild_search=False)
                for operation in list(_ordered_creations(changes["operations"])) + [o for o in changes["operations"] if o["action"] == "update"]:
                    dt, name = operation["doctype"], operation["name"]
                    new = operation["action"] == "create"
                    doc = frappe.new_doc(dt) if new else frappe.get_doc(dt, name, for_update=True)
                    doc.check_permission("create" if new else "write")
                    values = operation["after"] if new else {k: v["after"] for k, v in operation["changes"].items()}
                    _set_values(doc, values)
                    if dt == "File" and new:
                        _prepare_attachment(doc)
                    doc.insert(set_name=name) if new else doc.save()
                    doc.add_comment("Comment", text="Publication de la session Articles " + args["session"])
                # Vérifier aussi les effets des hooks sur les autres documents du lot.
                for operation in changes["operations"]:
                    actual = catalogue.document(frappe.get_doc(operation["doctype"], operation["name"]))
                    expected = operation.get("after") or {k: v["after"] for k, v in operation["changes"].items()}
                    # Les identifiants techniques des nouvelles lignes peuvent être normalisés par Frappe.
                    def content(value):
                        if isinstance(value, dict):
                            return {k: content(v) for k, v in value.items() if k != "name"}
                        if isinstance(value, list):
                            return [content(v) for v in value]
                        return value
                    different = [k for k, value in expected.items() if k != "name" and content(actual.get(k)) != content(value)]
                    if different:
                        _fail("Les validations natives produisent des valeurs différentes de la revue. Lot annulé.",
                              document=operation["name"], champs=different)
                # Les fichiers sont attachés après création des articles pour conserver les liens natifs.
                for operation in changes["operations"]:
                    if operation["doctype"] != "Item":
                        continue
                    item = frappe.get_doc("Item", operation["name"])
                    for df in item.meta.fields:
                        url = item.get(df.fieldname) if df.fieldtype in {"Attach", "Attach Image"} else None
                        if url and any(f["url"] == url for f in review.get("files", [])) and not frappe.db.exists("File", {"file_url": url, "attached_to_doctype": "Item", "attached_to_name": item.name}):
                            attachment = frappe.get_doc({"doctype": "File", "file_url": url, "file_name": Path(url).name,
                                            "is_private": int(url.startswith("/private/")), "attached_to_doctype": "Item",
                                            "attached_to_name": item.name})
                            _prepare_attachment(attachment)
                            attachment.insert()
                result = {"session": args["session"], "review_hash": args["review_hash"], "valide_par": frappe.session.user,
                          "documents": len(changes["operations"]), "renommages": len(changes["renames"]), "deja_publie": False}
                with internal():
                    frappe.get_doc({"doctype": RECEIPT, "session_id": args["session"], "review_hash": args["review_hash"],
                                    "approved_by": frappe.session.user, "result_json": plan.canonical(result)}).insert(ignore_permissions=True, set_name=args["session"])
            if changes["renames"]:
                frappe.enqueue("frappe.utils.global_search.rebuild_for_doctype", doctype="Item", enqueue_after_commit=True)
            # Le reçu et les modifications sont validés ensemble avant toute réponse au coordinateur.
            frappe.db.commit()
            return result
        except Exception:
            frappe.db.rollback()
            for url, path in created_files:
                if not frappe.db.exists("File", {"file_url": url}):
                    path.unlink(missing_ok=True)
            raise
    finally:
        frappe.db.sql("select RELEASE_LOCK(%s)", ("articles-publication:" + frappe.local.site,))
