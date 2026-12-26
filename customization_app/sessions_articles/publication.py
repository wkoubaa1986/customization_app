"""Publication transactionnelle du lot approuvé, sous l'identité du validateur humain."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from html import escape
import re
import hashlib
import json
import copy
from pathlib import Path
from unittest.mock import patch

import frappe

from . import annulation, catalogue, plan, projection_unite, references, selection, unites
from .service import internal, ROLES_REVUE, TECHNIQUES
from .copie_allegee import chemin_fichier

RECEIPT = "Publication Articles MCP"


def _fail(message, **details):
    from customization_app.assistant_editeur_articles import ErreurEdition
    raise ErreurEdition(message, code="PUBLICATION_CONFLICT", **details)


def _live(changes):
    signature, links = catalogue.schema("Document Produit" in changes.get("links", {}), changes.get("schema"))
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


def _validator(user, *, lock=False):
    if not user or user in TECHNIQUES:
        frappe.throw("Validation humaine requise.", frappe.PermissionError)
    # Relire sur la cible sans le cache des rôles. À la publication, une
    # désactivation ou un retrait de rôle ne peut pas couper le lot en deux.
    account = frappe.db.get_value("User", user, ["name", "enabled"], as_dict=True, for_update=lock)
    if not account or account.name != user or not account.enabled:
        frappe.throw("Le validateur n’est plus actif.", frappe.PermissionError)
    if user != "Administrator" and not frappe.db.get_value(
            "Has Role", {"parenttype": "User", "parent": user, "role": ["in", sorted(ROLES_REVUE)]},
            "name", for_update=lock):
        frappe.throw("Le validateur n’a plus le rôle requis.", frappe.PermissionError)
    frappe.set_user(user)


def _target_enabled():
    if frappe.conf.get("articles_session_id") or not frappe.conf.get("articles_sessions_publication_enabled"):
        _fail("Cette cible n’autorise pas les publications de sessions Articles.")


def _file_hashes(snapshot):
    result = {}
    root = Path(frappe.get_site_path()).resolve()
    for name, doc in snapshot["documents"].get("File", {}).items():
        url = doc.get("file_url") or ""
        if not url.startswith(("/files/", "/private/files/")):
            continue
        path = chemin_fichier(root, url)
        result[name] = None
        if path is not None and path.is_file():
            with path.open("rb") as stream:
                result[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def _original_audit(session, original_hash):
    receipt = frappe.db.get_value(RECEIPT, session, ["review_hash", "result_json"], as_dict=True, for_update=True)
    if not receipt or receipt.review_hash != original_hash:
        _fail("Reçu de publication d’origine introuvable ou différent.")
    audit = json.loads(receipt.result_json).get("audit")
    if not audit:
        _fail("Ce reçu ne contient pas les valeurs publiées nécessaires à une annulation vérifiable.")
    return audit


def _inverse_unit(audit):
    original = audit["unite"]
    try:
        current = unites.snapshot(original["article"], original["nouvelle_unite"])
    except ValueError as exc:
        _fail("Annulation refusée. " + str(exc))
    fingerprint = plan.digest(current)
    if fingerprint != audit["apres"]:
        _fail("L’article, ses mouvements ou ses documents ont changé depuis le reçu. Annulation refusée.")
    unit, changes = unites.conversion.inverse(original, audit["changements"], fingerprint)
    if "article_source" in original:
        unit.update(article=original["article_source"], article_source=original["article"])
    return unit, changes, current


def inverse_review(session, original_hash, user):
    _target_enabled()
    _validator(user)
    audit = _original_audit(session, original_hash)
    units = [_inverse_unit(entry)[0] for entry in unites.entries(audit)]
    if units and "targets" not in audit:
        return dict(unites.unit_plan(units), obstacles=[], inverse_of=session, original_hash=original_hash,
                    source=frappe.local.site)
    live = _live(dict(audit["targets"], schema=audit["after"]["schema"]))
    errors = annulation.conflicts(audit["after"], live)
    from . import fiches
    if "Dossier Produit" in live["links"] and fiches.actif():
        # Un inverse ne doit pas rendre caduque une fiche créée ou validée après le reçu,
        # même si la publication d'origine n'avait touché que l'article.
        depuis = frappe.db.get_value(RECEIPT, session, "creation")
        for dossier in fiches.dossiers_plus_recents(live["documents"], depuis):
            errors.append({"doctype": "Dossier Produit", "name": dossier, "reason": "fiche postérieure au reçu"})
    actual_files = _file_hashes(live)
    for name, expected in audit["blobs"].items():
        if actual_files.get(name) != expected:
            errors.append({"doctype": "File", "name": name, "reason": "contenu modifié"})
    for entry in audit.get("fichiers_revus", []):
        path = chemin_fichier(Path(frappe.get_site_path()), entry["url"])
        if path is not None and path.is_file() and path.stat().st_size == entry["size"]:
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() == entry["sha256"]:
                    continue
        errors.append({"doctype": "File", "name": entry["url"], "reason": "contenu modifié"})
    if errors:
        summary = ", ".join(f"{e.get('doctype', 'Schéma')} {e.get('name', '')}" for e in errors)
        _fail("Annulation refusée. Conflits avec le reçu : " + summary, conflits=errors)
    media = annulation.media_obstacles(audit, lambda dt, name, projected: references.obstacle(
        dt, name, audit.get("comments", {}).get(dt, {}).get(name), projected=projected))
    def obstacle(dt, name):
        if (dt, name) in media:
            return media[dt, name]
        return references.obstacle(dt, name, audit.get("comments", {}).get(dt, {}).get(name))
    changes, obstacles = annulation.build(audit, obstacle)
    if units:
        changes["unites"] = units
        for unit in units:
            projection_unite.remove_mirrors(changes, audit["before"], unit["article"])
    conflicts = plan.conflicts(changes, live)
    if conflicts:
        names = ", ".join(e.get("name", "schéma") for e in conflicts)
        _fail("Impossible de rétablir les documents d’origine : " + names, conflits=conflicts)
    return dict(plan=changes, files=[], obstacles=obstacles, inverse_of=session, original_hash=original_hash,
                source=frappe.local.site)


def _ordered_creations(operations):
    pending = {(o["doctype"], o["name"]): o for o in operations if o["action"] == "create"}
    while pending:
        ready = []
        for key, op in pending.items():
            values = op["after"]
            if op["doctype"] == "Dossier Produit" and values.get("variante_modele"):
                # Ce lien retour est posé après insertion et validation de la version cible.
                values = dict(values, variante_modele=None)
            if not (set(references.outgoing(op["doctype"], values)) - {key}) & pending.keys():
                ready.append(key)
        if not ready:
            _fail("Les nouveaux documents ont des dépendances circulaires. Séparer leur création et leurs liens.")
        for key in ready:
            yield pending.pop(key)


def _check_file_update(op, inverse):
    from customization_app.assistant_medias import est_photo_article
    fields = op["changes"]
    if (set(fields) != {"attached_to_field"} or not est_photo_article(op.get("attachment") or {})
            or fields["attached_to_field"]["before" if inverse else "after"] != "image"):
        _fail("Seul le choix de l’image principale sur le même article est autorisé.")


@contextmanager
def _catalogue_permissions(changes, before):
    """Contrôles indirects des méthodes natives dans le processus source dédié.

    Les objets créés/modifiés portent leur propre ignore_permissions. Le
    renommage, la suppression et les contrôleurs du studio rechargent d'autres
    instances. Ne déléguer que les actions du plan et la lecture des supports du studio.
    """
    from frappe import permissions

    validator = frappe.session.user
    rights = {("Item", r["old"], "write") for r in changes["renames"]}
    studio = False
    for op in changes["operations"]:
        dt, name = op["doctype"], op["name"]
        if dt in {"Dossier Produit", "Document Produit", "File"}:
            studio = True
        if op["action"] == "delete":
            rights.add((dt, name, "delete"))
        elif dt == "Document Produit":
            # DocumentProduit.validate vérifie le droit d'écriture sur son dossier.
            parent = (op.get("after") or before["documents"][dt][name])["dossier"]
            rights.add(("Dossier Produit", parent, "write"))
    if not studio and not rights:
        yield
        return
    native = permissions.has_permission

    def check(doctype, ptype="read", doc=None, user=None, *args, **kwargs):
        if doc is not None and frappe.session.user == validator and (not user or user == validator):
            name = doc if isinstance(doc, str) else getattr(doc, "name", None)
            if (doctype, name, ptype) in rights:
                return True
            if studio and ptype == "read" and doctype in {*catalogue.PIECES, "Brand", "Letter Head", "File"}:
                return True
        return native(doctype, ptype, doc, user, *args, **kwargs)

    with patch.object(permissions, "has_permission", check):
        yield


@contextmanager
def _attachment_hooks(operations, comments, inverse=False):
    """Les File nommés du lot assurent eux-mêmes le rattachement natif."""
    from frappe.core.doctype.file import utils
    from frappe.core.doctype.file.file import File
    from frappe.model.document import Document
    explicit = set()
    for op in operations:
        if op["doctype"] == "File" and op["action"] in {"create", "update"}:
            values = op["after"] if op["action"] == "create" else op["attachment"]
            explicit.add((values.get("attached_to_doctype"), values.get("attached_to_name"), values.get("file_url")))
    # Le reçu peut rétablir une ancienne URL sans File lié au champ image.
    restored_images = {op["name"] for op in operations if inverse and op["doctype"] == "Item"
                       and "image" in op.get("changes", {})}
    deleting = {(o["doctype"], o["name"]) for o in operations if o["action"] == "delete"}
    native_attach, native_note = utils.attach_files_to_document, Document.add_comment
    native_file_note = File.add_comment_in_reference_doc

    def attach(doc, event):
        managed = {df.fieldname: doc.get(df.fieldname) for df in doc.meta.fields
                   if df.fieldtype in {"Attach", "Attach Image"}
                   and ((doc.doctype, doc.name, doc.get(df.fieldname)) in explicit or
                        (doc.doctype == "Item" and df.fieldname == "image" and doc.name in restored_images))}
        try:
            for field in managed:
                doc.set(field, None)
            native_attach(doc, event)
        finally:
            doc.update(managed)

    def note(doc, *args, **kwargs):
        record = native_note(doc, *args, **kwargs)
        if record.comment_type == "Attachment" and doc.doctype in {"Document Produit", "Dossier Produit"}:
            comments.setdefault(doc.doctype, {}).setdefault(doc.name, []).append(record.name)
        return record

    def file_note(doc, kind, value):
        if kind != "Attachment Removed" or (doc.attached_to_doctype, doc.attached_to_name) not in deleting:
            return native_file_note(doc, kind, value)

    with patch.object(utils, "attach_files_to_document", attach), patch.object(Document, "add_comment", note), \
            patch.object(File, "add_comment_in_reference_doc", file_note):
        yield


def _delete_media(ops):
    deletes = [o for o in ops if o["action"] == "delete"]
    if not any(o["doctype"] in {"Dossier Produit", "Document Produit"} for o in deletes):
        return deletes
    # Rompre uniquement les références Attach des documents explicitement
    # destinés à disparaître. Elles sont restaurées au rollback en cas de refus.
    for op in deletes:
        if op["doctype"] == "Document Produit":
            fields = {k: None for k in ("pdf", "source_latex", "archive_latex") if op["before"].get(k)}
            if fields:
                frappe.db.set_value(op["doctype"], op["name"], fields, update_modified=False)
        elif op["doctype"] == "Dossier Produit":
            if op["before"].get("variante_modele"):
                frappe.db.set_value(op["doctype"], op["name"], "variante_modele", None, update_modified=False)
            for child in ("Dossier Produit Source", "Dossier Produit Image"):
                frappe.db.delete(child, {"parenttype": "Dossier Produit", "parent": op["name"]})
    order = _ordered_creations([dict(o, action="create", after=o["before"]) for o in deletes])
    return list(reversed(list(order)))


def _serie_produit(dt, name):
    prefix = "DOC-P" if dt == "Document Produit" else "DPR"
    match = re.fullmatch(rf"({prefix}-[0-9]{{4}}-)([0-9]{{5,}})", name)
    if match:
        # insert(set_name=...) conserve les liens de la copie. Réserver aussi ce
        # numéro sur la source pour que sa prochaine création native reste libre.
        frappe.db.sql("""INSERT INTO tabSeries (name, current) VALUES (%s, %s)
                         ON DUPLICATE KEY UPDATE current=GREATEST(current, VALUES(current))""",
                      (match[1], int(match[2])))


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
        original, target = chemin_fichier(source, url), chemin_fichier(root, url)
        if original is None or target is None:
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
            created.append((url, target))
            output.write(content)


def _set_values(doc, values):
    for key, value in values.items():
        if key == "name":
            continue
        df = doc.meta.get_field(key)
        if not df or df.fieldtype == "Password" or key in plan.IGNORE or key.startswith("_"):
            _fail("Champ interdit dans la publication : " + str(key))
        if (df.permlevel and not doc.flags.ignore_permissions and frappe.session.user != "Administrator"
                and df.permlevel not in doc.get_permlevel_access("write")):
            frappe.throw("Droit de champ manquant : " + key, frappe.PermissionError)
        # Frappe complète les lignes enfants en place : la revue approuvée doit rester immuable.
        value = copy.deepcopy(value)
        if df.fieldtype in {"Table", "Table MultiSelect"}:
            existing = {row.name for row in doc.get(key) or []}
            for row in value or []:
                if row.get("name") not in existing:
                    # Une ligne ajoutée dans la copie (ou restaurée par annulation)
                    # a déjà un nom. Frappe doit faire un INSERT, jamais un UPDATE par nom.
                    row["__islocal"] = 1
        doc.set(key, value)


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


def _save_approved(doc, *, new=False, name=None):
    """Conserver les validations natives sur cette instance du lot uniquement."""
    with ExitStack() as stack:
        if doc.doctype == "Item":
            # La copie a déjà matérialisé les variantes et les tarifs. Les
            # régénérer ici réécrirait des lignes écartées, parfois après commit.
            doc.flags.dont_update_variants = True
            if new and doc.get("standard_rate"):
                stack.enter_context(patch.object(doc, "add_price", lambda price_list=None: None))
        elif doc.doctype == "File":
            # Le réglage « System Manager » s'applique même quand seul le
            # rattachement d'une photo publique déjà présente change.
            stack.enter_context(patch.object(doc, "enforce_public_file_restrictions", lambda: None))
        if new:
            doc.insert(set_name=name)
        else:
            doc.save()


def _receipt(args, stored):
    with internal():
        frappe.get_doc({"doctype": RECEIPT, "session_id": args["session"], "review_hash": args["review_hash"],
                        "approved_by": frappe.session.user, "result_json": plan.canonical(stored)}).insert(
                            ignore_permissions=True, set_name=args["session"])


def _convert(args):
    """Tout recalculer sur la source intacte avant la première conversion."""
    catalogue_plan = args["review"]["plan"]
    units = plan.units(catalogue_plan)
    batch = []
    origins = set()
    for unit in units:
        origin = projection_unite.original_code(unit["article"], catalogue_plan)
        if origin in origins:
            _fail("Plusieurs changements d’unité pour le même article · " + origin)
        origins.add(origin)
        request = unites.conversion.request(article=origin, **{k: unit[k] for k in ("nouvelle_unite", "motif", "facteur")})
        expected, changes, state = unites.prepare(request)
        if unit.get("catalogue_modifie"):
            expected.update(catalogue_modifie=True, empreinte=projection_unite.fingerprint(state))
        if expected["refus"] or projection_unite.current_unit(expected, catalogue_plan) != unit:
            _fail("La source diffère de la revue du changement d’unité · " + origin + ". Ouvrir une nouvelle copie.")
        batch.append((expected, changes, state))
    count, after = unites.apply_batch(args["session"], batch)
    records = [dict(unite=unit, changements=changes, apres=plan.digest(state),
                    controle_mouvements=projection_unite.movement_fingerprint(state))
               for unit, (_, changes, _), state in zip(units, batch, after, strict=True)]
    return count, records


def _undo_units(args, units):
    """Le reçu final a été contrôlé sous verrou. Le catalogue a retrouvé ses codes d’origine."""
    review = args["review"]
    audit = _original_audit(review["inverse_of"], review["original_hash"])
    batch = []
    for unit, entry in zip(units, unites.entries(audit), strict=True):
        _, undo = unites.conversion.inverse(entry["unite"], entry["changements"], unit["empreinte"])
        state = unites.snapshot(unit["article"], unit["ancienne_unite"])
        if projection_unite.movement_fingerprint(state) != entry["controle_mouvements"]:
            _fail("L’annulation du catalogue a modifié l’unité, le stock ou les mouvements · " + unit["article"])
        batch.append((unit, undo, state))
    return unites.apply_batch(args["session"], batch)[0]


def _unit_result(units):
    if len(units) == 1:
        return {"changement_unite": units[0]}
    return {"changements_unite": units} if units else {}


def _publish_unit(args):
    review = args["review"]
    units = plan.units(review["plan"])
    inverse = review.get("inverse_of")
    try:
        if (plan.normalized_units(review["plan"]) != unites.unit_plan(units)["plan"]
                or review.get("files") or "kept" in review):
            _fail("Le changement d’unité se valide en entier.")
        with patch.object(frappe.db, "commit", side_effect=ValueError("Commit intermédiaire interdit pendant la conversion")):
            if inverse:
                audit = _original_audit(inverse, review["original_hash"])
                if "targets" in audit:
                    _fail("Annuler le lot depuis sa revue complète.")
                batch = [_inverse_unit(entry) for entry in unites.entries(audit)]
                if [unit for unit, _, _ in batch] != units:
                    _fail("Les changements d’unité ne correspondent plus au reçu.")
                count, _ = unites.apply_batch(args["session"], batch)
            else:
                count, records = _convert(args)
            result = dict(session=args["session"], review_hash=args["review_hash"], valide_par=frappe.session.user,
                          documents=count, deja_publie=False, **_unit_result(units))
            if inverse:
                result["annulation_de"] = inverse
                stored = result
            else:
                stored = dict(result, audit={"unites": records})
            _receipt(args, stored)
    except ValueError as exc:
        frappe.db.rollback()
        _fail(str(exc))
    except Exception:
        frappe.db.rollback()
        raise
    # Une erreur après l'envoi du COMMIT a un résultat incertain ; le reçu tranche à la reprise.
    frappe.db.commit()
    return result


def publish(args):
    _target_enabled()
    review = args["review"]
    if review["source"] != frappe.local.site or plan.review_hash(review) != args["review_hash"]:
        _fail("Source ou empreinte de revue incorrecte.")
    # Toutes les publications sont sérialisées ; les modifications ERP ordinaires sont protégées par les verrous de lignes.
    locked = frappe.db.sql("select GET_LOCK(%s, 30)", ("articles-publication:" + frappe.local.site,))[0][0]
    if locked != 1:
        _fail("Une autre publication est en cours. Réessayer.")
    try:
        receipt = frappe.db.get_value(RECEIPT, args["session"], ["review_hash", "result_json"], as_dict=True, for_update=True)
        try:
            _validator(args["approved_by"], lock=True)
        except frappe.PermissionError as exc:
            if receipt:
                # Ne jamais rouvrir une session déjà publiée sur la cible.
                raise
            # Sans reçu, permettre une nouvelle validation par un autre humain.
            _fail(str(exc))
        if receipt:
            if receipt.review_hash != args["review_hash"]:
                _fail("Cette session a déjà publié un autre lot.")
            previous = json.loads(receipt.result_json)
            previous.pop("audit", None)
            return dict(previous, deja_publie=True)
        changes = review["plan"]
        inverse = review.get("inverse_of")
        if inverse and args["session"] != "AS-" + plan.digest(["annulation", inverse])[:24]:
            _fail("Identifiant de l’annulation différent du reçu.")
        units = plan.units(changes)
        if units and "schema" not in changes:
            return _publish_unit(args)
        if inverse:
            expected = inverse_review(inverse, review["original_hash"], args["approved_by"])
            if "kept" in review:
                try:
                    expected = selection.with_choices(expected, review["kept"])
                except ValueError as exc:
                    _fail(str(exc))
            if expected != dict(review, plan=plan.normalized_units(changes)):
                _fail("Les dépendances de l’annulation ont changé. Relire le lot inverse.")
        allowed = {"update", "delete"} if inverse else {"create", "update"}
        if any(o["doctype"] not in plan.DOCTYPES or o["action"] not in allowed for o in changes["operations"]):
            _fail("Opération hors du catalogue autorisé.")
        for op in changes["operations"]:
            if op["doctype"] == "File" and op["action"] == "update":
                _check_file_update(op, inverse)
        if not inverse:
            verified_urls = {f["url"] for f in review.get("files", [])}
            for op in changes["operations"]:
                if op["doctype"] == "Document Produit":
                    fields = op.get("after") or {k: v["after"] for k, v in op.get("changes", {}).items()}
                    for field in ("pdf", "source_latex", "archive_latex"):
                        if fields.get(field) and not fields[field].startswith("/private/files/"):
                            _fail("Les documents générés doivent rester dans les fichiers privés du site.")
                if op["doctype"] == "File" and op["action"] == "create":
                    values = op["after"]
                    if "Document Produit" in changes.get("links", {}) and values.get("file_url") not in verified_urls:
                        _fail("L’empreinte de la nouvelle pièce jointe manque dans la revue.")
                    if values.get("attached_to_doctype") not in catalogue.PIECES or not values.get("attached_to_name"):
                        _fail("Rattachement de fichier hors du catalogue.")
                    if values["attached_to_doctype"] == "Document Produit" and not (
                            values.get("is_private") and values.get("file_url", "").startswith("/private/files/")):
                        _fail("Les fichiers d’un Document produit doivent être privés.")
        created_files = []
        try:
            comments = {}
            targets = {"schema": changes["schema"], "links": changes.get("links", {}), "renames": changes["renames"], "operations": [
                {"doctype": op["doctype"], "name": op["name"]} for op in changes["operations"]]}
            # Un hook qui tente un commit intermédiaire doit faire échouer le lot, pas le publier partiellement.
            with ExitStack() as stack, \
                    patch.object(frappe.db, "commit", side_effect=RuntimeError("Commit intermédiaire interdit pendant la publication")), \
                    _attachment_hooks(changes["operations"], comments, inverse=bool(inverse)):
                unit_count, unit_audit = 0, {}
                if units and not inverse:
                    unit_count, records = _convert(args)
                    unit_audit["unites"] = records
                # L'instantané « avant » de l'inverse doit déjà être dans la nouvelle unité.
                before = _live(changes)
                conflicts = plan.conflicts(changes, before)
                if conflicts:
                    _fail("La source a changé depuis la copie. Aucune modification appliquée.", conflits=conflicts)
                if not inverse:
                    _copy_files(args, created_files)
                stack.enter_context(_catalogue_permissions(changes, before))
                for rename in changes["renames"]:
                    frappe.rename_doc("Item", rename["old"], rename["new"], merge=False,
                                      show_alert=False, rebuild_search=False)
                dossiers = []
                updates = [o for o in changes["operations"] if o["action"] == "update"]
                # La fiche choisie peut déjà exister en brouillon sur la source et être validée par ce lot.
                updates.sort(key=lambda op: op["doctype"] == "Dossier Produit" and "variante_modele" in op["changes"])
                for operation in list(_ordered_creations(changes["operations"])) + updates:
                    dt, name = operation["doctype"], operation["name"]
                    new = operation["action"] == "create"
                    doc = frappe.new_doc(dt) if new else frappe.get_doc(dt, name, for_update=True)
                    doc.flags.ignore_permissions = True
                    values = operation["after"] if new else {k: v["after"] for k, v in operation["changes"].items()}
                    if dt == "Document Produit":
                        doc.flags.document_produit_interne = True
                    if new and dt in {"Document Produit", "Dossier Produit"}:
                        _serie_produit(dt, name)
                    if new and dt == "Dossier Produit":
                        # Un dossier peut choisir un fichier du même lot. Sa
                        # validation exige que le File soit déjà lisible.
                        pieces = {k: values[k] for k in ("sources", "images", "variante_modele") if values.get(k)}
                        if pieces:
                            dossiers.append((name, pieces))
                            values = {k: v for k, v in values.items() if k not in pieces}
                    _set_values(doc, values)
                    if dt == "File" and new:
                        _prepare_attachment(doc)
                    _save_approved(doc, new=new, name=name)
                    note = doc.add_comment("Comment", text=escape(
                        f"Publication de la session Articles {args['session']}, validée par {frappe.session.user}."))
                    if new:
                        comments.setdefault(dt, {}).setdefault(name, []).append(note.name)
                for name, pieces in dossiers:
                    dossier = frappe.get_doc("Dossier Produit", name, for_update=True)
                    dossier.flags.ignore_permissions = True
                    _set_values(dossier, pieces)
                    dossier.save(ignore_version=True)
                for op in _delete_media(changes["operations"]):
                    references.delete_unreferenced(op["doctype"], op["name"], op.get("publication_comment"))
                # Vérifier aussi les effets des hooks sur les autres documents du lot.
                for operation in changes["operations"]:
                    if operation["action"] == "delete":
                        if frappe.db.exists(operation["doctype"], operation["name"]):
                            _fail("Un document supprimé existe toujours.")
                        continue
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
                            attachment.flags.ignore_permissions = True
                            _save_approved(attachment, new=True)
                            targets["operations"].append({"doctype": "File", "name": attachment.name})
                if units and inverse:
                    unit_count = _undo_units(args, units)
                elif units:
                    for entry in records:
                        unit = entry["unite"]
                        final = unites.snapshot(unit["article"], unit["nouvelle_unite"])
                        if projection_unite.movement_fingerprint(final) != entry["controle_mouvements"]:
                            _fail("Les corrections du catalogue ont modifié l’unité, le stock ou les mouvements · " + unit["article"])
                        entry["apres"] = plan.digest(final)
                result = {"session": args["session"], "review_hash": args["review_hash"], "valide_par": frappe.session.user,
                          "documents": len(changes["operations"]) + unit_count,
                          "renommages": len(changes["renames"]), "deja_publie": False}
                result.update(_unit_result(units))
                result["ecartes"] = review.get("excluded", [])
                stored = result.copy()
                if inverse:
                    result.update(annulation_de=inverse, obstacles=review["obstacles"])
                    stored = result
                else:
                    after = _live(targets)
                    stored["audit"] = dict(**unit_audit, before=before, after=after, targets=targets, renames=changes["renames"],
                                           blobs=_file_hashes(after), comments=comments, fichiers_revus=review.get("files", []))
                _receipt(args, stored)
            if changes["renames"]:
                frappe.enqueue("frappe.utils.global_search.rebuild_for_doctype", doctype="Item", enqueue_after_commit=True)
            # Le reçu et les modifications sont validés ensemble avant toute réponse au coordinateur.
            frappe.db.commit()
            return result
        except Exception as exc:
            frappe.db.rollback()
            for url, path in created_files:
                if not frappe.db.exists("File", {"file_url": url}):
                    path.unlink(missing_ok=True)
            if units and isinstance(exc, ValueError):
                _fail(str(exc))
            raise
    finally:
        frappe.db.sql("select RELEASE_LOCK(%s)", ("articles-publication:" + frappe.local.site,))
