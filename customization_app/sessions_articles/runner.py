"""Point d'entrée de processus interne, jamais une méthode HTTP whitelisted."""
from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
from unittest.mock import patch

import frappe

from . import catalogue, plan, projection_unite, sandbox, selection, unites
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
    if frappe.db.table_exists("Dossier Produit"):
        frappe.db.sql("update `tabDossier Produit` set etat_traitement=NULL, token_traitement=NULL where etat_traitement in ('En attente','En cours')")
    # Les clés IA de la source ne doivent pas devenir utilisables dans la copie.
    frappe.db.delete("Singles", {"doctype": "AI Settings", "field": "openai_api_key"})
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


def changes_in_copy(saved=None):
    sandbox.lock()
    base = json.loads((directory() / "base.json").read_text())
    for entry in unites.entries(saved):
        projection_unite.convert_base(base, entry["catalogue"])
    current = catalogue.snapshot("Document Produit" in base["links"])
    events = [{"old": r.ancien_code, "new": r.nouveau_code} for r in frappe.get_all(
        "Renommage Session Articles", fields=["ancien_code", "nouveau_code"], order_by="creation asc, name asc")]
    changes = plan.build(base, current, events)
    for entry in unites.entries(saved):
        unit = projection_unite.current_unit(entry["unite"], changes)
        projection_unite.remove_mirrors(changes, current, unit["article"])
    return changes


def review():
    sandbox.lock()
    if (frappe.conf.get("articles_session_medias") and frappe.db.table_exists("Dossier Produit")
            and frappe.db.exists("Dossier Produit", {"etat_traitement": ["in", ["En attente", "En cours"]]})):
        raise ValueError("Un Document produit est en préparation. Attendre la fin du traitement avant la revue.")
    saved = unites.copy_state()
    changes = unites.copy_review(saved)["plan"] if saved else changes_in_copy()
    result = {"plan": changes, "files": image_files(changes)}
    if sandbox.state() == "Ouverte":
        sandbox.freeze()
    return result


def withdraw(identifier, saved=None):
    from .publication import _set_values
    from .references import outgoing, delete_unreferenced
    sandbox.ensure_open()
    if saved:
        changes = unites.copy_review(saved)["plan"]
        for unit in changes.pop("unites"):
            if identifier == plan.digest(unit):
                return unites.withdraw_copy(saved, identifier, unit)
    else:
        changes = changes_in_copy()
    lines = selection.lines(changes)
    line = next((r for r in lines if r["id"] == identifier), None)
    if line is None:
        raise ValueError("Changement inconnu ou périmé. Relire les changements de la copie.")
    remaining, _ = selection.select(changes, [r["id"] for r in lines if r != line], outgoing)
    dt, name = line["doctype"], line["name"]
    # Opérations natives sous les droits de l'appelant, vérification des effets avant commit.
    if line["kind"] == "rename":
        frappe.rename_doc("Item", name, line["before"], merge=False, show_alert=False, rebuild_search=False)
    elif line["kind"] == "create":
        frappe.flags.articles_withdraw_document = (dt, name)
        try:
            delete_unreferenced(dt, name)
        finally:
            frappe.flags.articles_withdraw_document = None
    else:
        doc = frappe.get_doc(dt, name, for_update=True)
        doc.check_permission("write")
        field = line["field"]
        original = next(o for o in changes["operations"] if o["doctype"] == dt and o["name"] == name)
        value = original["changes"][field]["before"]
        for op in remaining["operations"]:
            if (op["doctype"], op["name"]) == (dt, name) and field in op.get("changes", {}):
                value = op["changes"][field]["after"]
        if dt == "Document Produit":
            doc.flags.document_produit_interne = True
        _set_values(doc, {field: value})
        if dt == "File" and field == "attached_to_field":
            previous = frappe.flags.articles_withdraw_image_field
            frappe.flags.articles_withdraw_image_field = (dt, name)
            try:
                doc.save()
            finally:
                frappe.flags.articles_withdraw_image_field = previous
        elif dt in {"Dossier Produit", "Document Produit"}:
            frappe.flags.articles_withdraw_field = (dt, name)
            try:
                doc.save()
            finally:
                frappe.flags.articles_withdraw_field = None
        else:
            doc.save()
    if changes_in_copy(saved) != remaining:
        raise ValueError("Le retrait modifierait d’autres changements de la copie. Retirer d’abord ses dépendances.")
    return {"retire": identifier}


def image_files(changes):
    """Fichiers référencés par les valeurs du lot ; empreinte vérifiée à la publication."""
    import hashlib
    from .copie_allegee import chemin_fichier
    if "Document Produit" in changes.get("links", {}):
        for op in changes["operations"]:
            if op["doctype"] == "File" and op["action"] == "create":
                if not (op["after"].get("file_url") or "").startswith(("/files/", "/private/files/")):
                    raise ValueError("Joindre le fichier local pour que la revue puisse vérifier son empreinte.")
    urls = selection.urls_in_plan(changes)
    root = Path(frappe.get_site_path()).resolve()
    result = []
    for url in sorted(urls):
        path = chemin_fichier(root, url)
        if path is None or not path.is_file():
            raise ValueError("Un fichier du lot est absent ou hors du site : " + url)
        result.append({"url": url, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "size": path.stat().st_size})
    return result


def _warranty_tool(tool, arguments):
    from inspect import signature
    from customization_app import garanties
    from customization_app.centre_information import sans_numero_prive

    frappe.only_for(("Assistant Articles", "Item Manager", "System Manager"))
    fonction = {"voir_garantie": garanties.voir_garantie, "definir_garantie": garanties.definir_garantie}[tool]
    try:
        signature(fonction).bind(**arguments)
    except TypeError:
        frappe.throw("Arguments de garantie invalides. Consulter le schéma de l’outil.")
    return sans_numero_prive(fonction(**arguments))


LECTURE_SEULE = "Seuls les outils de lecture du catalogue sont admis sur la source."


def _read_tool(args):
    from customization_app.mcp_chatgpt import executer
    from customization_app import mcp_articles as M
    from . import fiches

    # La source vérifie son propre catalogue, jamais un indicateur envoyé par l'appelant.
    tool = args.get("tool")
    direct = tool in M.F.OUTILS_DIRECTS and tool in fiches.LECTURES and fiches.actif()
    catalogue = M.F.OUTILS_DIRECTS if direct else M.OUTILS_COPIE
    if tool not in catalogue or catalogue[tool][2] is not False:
        raise frappe.PermissionError(LECTURE_SEULE)
    if sandbox.active() or args["user"] == "Guest" or not frappe.db.get_value("User", args["user"], "enabled"):
        raise frappe.PermissionError("Lecture de la source publiée refusée.")
    frappe.set_user(args["user"])
    if direct:
        frappe.only_for(("Assistant Articles", "Item Manager", "System Manager"))
        return executer(getattr(M.F, tool), args["arguments"])
    if tool in M.OUTILS_GARANTIES:
        return _warranty_tool(tool, args["arguments"])
    if tool in M.OUTILS_MEDIAS:
        from .medias import appeler
        return appeler(tool, args["arguments"])
    return M._appeler_direct(tool, args["arguments"])


def execute(args):
    operation = args["operation"]
    if operation == "read_tool":
        return _read_tool(args)
    if operation == "write_fiche":
        from .fiches import ecrire
        return ecrire(args)
    if operation == "inverse_review":
        from .publication import inverse_review
        return inverse_review(args["session"], args["original_hash"], args["user"])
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
    if operation == "fiche_changes":
        from .fiches import dans_copie
        return dans_copie()
    if operation == "status":
        return {"etat": sandbox.state(), "snapshot_at": frappe.conf.articles_session_snapshot_at}
    if operation == "unit":
        frappe.set_user(args["user"])
        with patch.object(frappe.db, "commit", side_effect=ValueError("Commit intermédiaire interdit pendant la conversion")):
            return unites.prepare_copy(args["demande"])
    if operation in {"changes", "withdraw"}:
        frappe.set_user(args["user"])
        saved = unites.copy_state()
        if operation == "withdraw":
            with patch.object(frappe.db, "commit", side_effect=ValueError("Commit intermédiaire interdit pendant le retrait")):
                return withdraw(args["identifier"], saved)
        if saved:
            return unites.copy_review(saved)["plan"]
        return selection.lines(changes_in_copy())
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
        if args["tool"] in M.OUTILS_GARANTIES:
            frappe.set_user(args["user"])
            return _warranty_tool(args["tool"], args["arguments"])
        if args["tool"] not in M.OUTILS_COPIE:
            raise ValueError("Outil inconnu.")
        if M.OUTILS_COPIE[args["tool"]][2]:
            sandbox.ensure_catalogue_open()
            from . import fiches
            if args["tool"] in fiches.ECRITURES and fiches.copie_fermee():
                raise ValueError("Les fiches se préparent hors copie sur la source publiée.")
        frappe.set_user(args["user"])
        if args["tool"] in M.OUTILS_MEDIAS:
            if not frappe.conf.get("articles_session_medias"):
                raise ValueError("Ouvrir une nouvelle copie avec Documents produit pour utiliser ces outils.")
            from .medias import appeler
            return appeler(args["tool"], args["arguments"])
        frappe.flags.articles_session_image = args["tool"] == "image_article"
        return M._appeler_direct(args["tool"], args["arguments"])
    raise ValueError("Opération interne inconnue.")


def erreur_rpc(exc, args):
    from customization_app import mcp_articles as M
    from customization_app.mcp_chatgpt import diagnostic

    action = args["operation"]
    if action == "write_fiche" and args.get("tool") in M.F.OUTILS_DIRECTS:
        action = args["tool"]
    if action in ("read_tool", "tool", "write_fiche") and args.get("tool") in M.OUTILS_COPIE:
        action = args["tool"]
    detail = dict(getattr(exc, "mcp_detail", None) or {})
    code = detail.pop("error_code", "SESSION_ERROR")
    message = (detail.pop("message", None) or "").strip()
    if isinstance(exc, frappe.PermissionError):
        code = "PERMISSION_DENIED"
        detail = {"origine": "permission"}
        message = diagnostic(exc, action)
        if str(exc) == LECTURE_SEULE:
            message += " " + LECTURE_SEULE
    elif not message and isinstance(exc, (ValueError, frappe.ValidationError)):
        message = str(exc).strip()
    return {"ok": False, "error_code": code, "details": detail, "message": message or diagnostic(exc, action)}


def main():
    args = json.load(sys.stdin)
    source_read = args["operation"] == "read_tool"
    read_only = source_read or args["operation"] == "fiche_changes" or (args["operation"] == "tool" and args.get("tool") == "detecter_erreurs_catalogue")
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            frappe.init(site=args["site"], sites_path=".")
            frappe.connect()
            if args["operation"] == "write_fiche":
                # Relire les versions commitées pendant l’attente du verrou de dossier ou de variante.
                frappe.db.sql("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            if read_only:
                frappe.flags.read_only = True
                frappe.db.begin(read_only=True)
                frappe.flags.articles_source_read = source_read
            if (args["operation"] in {"unit", "inverse_review"} or
                    (args["operation"] == "publish" and plan.units(args["review"]["plan"]))):
                # Connexion dédiée, avant la première lecture. Les lectures FOR UPDATE
                # verrouillent aussi les intervalles où un mouvement pourrait être inséré.
                frappe.db.sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            result = execute(args)
            if not read_only:
                frappe.db.commit()
        response = {"ok": True, "result": result}
    except Exception as exc:
        if getattr(frappe.local, "db", None):
            frappe.db.rollback()
            if not read_only and not isinstance(exc, (ValueError, frappe.ValidationError, frappe.PermissionError)):
                try:
                    frappe.log_error(title="Sessions Articles : erreur de processus",
                                     message=frappe.get_traceback(with_context=False))
                    frappe.db.commit()
                except Exception:
                    frappe.db.rollback()
        response = erreur_rpc(exc, args)
    finally:
        frappe.destroy()
    print("ARTICLES_RESULT:" + json.dumps(response, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
