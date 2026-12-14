"""Point d'entrée de processus interne, jamais une méthode HTTP whitelisted."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys

import frappe

from . import catalogue, plan, sandbox
from .service import DT, internal


def directory():
    return Path(frappe.get_site_path("private", "articles-session"))


def sanitize(args):
    # Contrôler l'identité avant toute suppression : cette fonction ne touche qu'une copie neuve.
    if not sandbox.active() or frappe.conf.articles_session_id != args["session"]:
        raise ValueError("Le site cible n'est pas la copie attendue.")
    frappe.set_user("Administrator")
    for table in ("Sessions", "OAuth Bearer Token", "OAuth Authorization Code", "Email Queue",
                  DT, "Publication Articles MCP", "Renommage Session Articles"):
        if frappe.db.table_exists(table):
            frappe.db.sql("delete from `tab" + table + "`")
    frappe.db.sql("update tabUser set api_key=NULL, enabled=0 where name not in ('Administrator', 'Guest')")
    # Garder les hash de connexion des utilisateurs pour l'auth locale ; effacer TOUS les secrets d'intégration.
    frappe.db.sql("delete from __Auth where not (doctype='User' and fieldname='password')")
    frappe.db.sql("update tabSingles set value='0' where field in ('enable_sync','enabled','enable_scheduler','enable_outgoing') and doctype in ('WooCommerce Settings','System Settings','SMS Settings')")
    for table, field in (("Webhook", "enabled"), ("Email Account", "enable_outgoing"),
                         ("Email Account", "enable_incoming"), ("WooCommerce Server", "enable_sync")):
        if frappe.db.table_exists(table) and frappe.db.has_column(table, field):
            frappe.db.sql(f"update `tab{table}` set `{field}`=0")
    # Les anciens comptes de service copiés ne doivent pas garder de clé d'accès à cette copie.
    user = args["user"]
    if not frappe.db.exists("User", user):
        raise ValueError("Le propriétaire de la session n'existe pas dans la source.")
    frappe.db.set_value("User", user, "enabled", 1)
    with internal():
        frappe.get_doc({"doctype": DT, "titre": "Copie isolée", "etat": "Ouverte", "snapshot_at": args["snapshot_at"],
                        "site_session": frappe.local.site, "membres": "[]"}).insert(ignore_permissions=True, set_name=args["session"])
    # Un mot de passe administrateur aléatoire coupe la connexion au compte Admin copié.
    from frappe.utils.password import update_password
    import secrets
    update_password("Administrator", secrets.token_urlsafe(40), logout_all_sessions=True)
    frappe.db.commit()
    from .provision import write_json
    write_json(directory() / "base.json", catalogue.snapshot())
    frappe.clear_cache()
    return {"ready": True}


def review():
    sandbox.lock()
    base = json.loads((directory() / "base.json").read_text())
    current = catalogue.snapshot()
    events = [{"old": r.ancien_code, "new": r.nouveau_code} for r in frappe.get_all(
        "Renommage Session Articles", fields=["ancien_code", "nouveau_code"], order_by="creation asc, name asc")]
    changes = plan.build(base, current, events)
    # Figer sous le même verrou que les écritures avant de rendre le lot au coordinateur.
    if sandbox.state() == "Ouverte":
        sandbox.freeze()
    return {"plan": changes, "files": image_files(changes)}


def image_files(changes):
    """Fichiers référencés par les valeurs du lot ; empreinte vérifiée à la publication."""
    import hashlib
    urls = set()
    def walk(value):
        if isinstance(value, str) and value.startswith(("/files/", "/private/files/")):
            urls.add(value)
        elif isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
    for operation in changes["operations"]:
        walk(operation.get("after") or {k: v["after"] for k, v in operation.get("changes", {}).items()})
    root = Path(frappe.get_site_path()).resolve()
    result = []
    for url in sorted(urls):
        path = (root / (url.lstrip("/") if url.startswith("/private/") else "public" + url)).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise ValueError("Un fichier du lot est absent ou hors du site : " + url)
        result.append({"url": url, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "size": path.stat().st_size})
    return result


def execute(args):
    operation = args["operation"]
    if operation == "publish":
        from .publication import publish
        return publish(args)
    if not sandbox.active() or args.get("session") != frappe.conf.articles_session_id:
        raise ValueError("Mauvaise copie de session.")
    sandbox.isolate_http()
    if operation == "sanitize":
        return sanitize(args)
    sandbox.lock()
    frappe.set_user("Administrator")
    if operation == "status":
        return {"etat": sandbox.state(), "snapshot_at": frappe.conf.articles_session_snapshot_at}
    if operation == "review":
        return review()
    if operation == "freeze":
        sandbox.freeze(args.get("review_hash"))
        return {"frozen": True}
    if operation == "unfreeze":
        frappe.db.set_value(DT, args["session"], {"etat": "Ouverte", "review_hash": None})
        return {"frozen": False}
    if operation == "login":
        return sandbox.login_token(args["user"])
    if operation == "tool":
        from customization_app import mcp_articles as M
        if args["tool"] not in M.OUTILS_METIER:
            raise ValueError("Outil inconnu.")
        if M.OUTILS_METIER[args["tool"]][2]:
            sandbox.ensure_open()
        frappe.set_user(args["user"])
        frappe.flags.articles_session_image = args["tool"] == "image_article"
        return M._appeler_direct(args["tool"], args["arguments"])
    raise ValueError("Opération interne inconnue.")


def main():
    args = json.load(sys.stdin)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            frappe.init(site=args["site"], sites_path=".")
            frappe.connect()
            result = execute(args)
            frappe.db.commit()
        response = {"ok": True, "result": result}
    except Exception as exc:
        if getattr(frappe.local, "db", None):
            frappe.db.rollback()
            if not isinstance(exc, (ValueError, frappe.ValidationError, frappe.PermissionError)):
                try:
                    frappe.log_error(title="Sessions Articles : erreur de processus",
                                     message=frappe.get_traceback(with_context=False))
                    frappe.db.commit()
                except Exception:
                    frappe.db.rollback()
        detail = getattr(exc, "mcp_detail", {})
        response = {"ok": False, "details": {k: v for k, v in detail.items() if k not in {"message", "error_code"}},
                    "error_code": detail.get("error_code", "SESSION_ERROR"),
                    "message": detail.get("message") or (str(exc) if isinstance(exc, (ValueError, frappe.ValidationError, frappe.PermissionError))
                                                        else "Erreur interne de session : " + type(exc).__name__)}
    finally:
        frappe.destroy()
    print("ARTICLES_RESULT:" + json.dumps(response, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
