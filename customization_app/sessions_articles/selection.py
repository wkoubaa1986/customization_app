"""Lignes de revue et projection d'une sélection sur le plan de publication."""
from . import plan


def _rows(values):
    before, after = values["before"], values["after"]
    if not isinstance(before, list) or not isinstance(after, list):
        return None
    if not all(isinstance(row, dict) and row.get("name") for row in before + after):
        return None
    old = {r["name"]: r for r in before}
    new = {r["name"]: r for r in after}
    if len(old) != len(before) or len(new) != len(after):
        raise ValueError("Identifiants de lignes enfants en double.")
    return old, new


def _line(kind, dt, name, before, after, field=None, row=None):
    line = dict(kind=kind, doctype=dt, name=name, before=before, after=after)
    if field:
        line["field"] = field
    if row:
        line["row"] = row
    line["id"] = plan.digest(line)
    return line


def lines(changes):
    result = [_line("rename", "Item", r["new"], r["old"], r["new"]) for r in changes["renames"]]
    for op in changes["operations"]:
        dt, name = op["doctype"], op["name"]
        if op["action"] in {"create", "delete"}:
            result.append(_line(op["action"], dt, name, op.get("before"), op.get("after")))
            continue
        for field, values in op["changes"].items():
            rows = _rows(values)
            if rows is None:
                result.append(_line("field", dt, name, values["before"], values["after"], field))
                continue
            old, new = rows
            for key in dict.fromkeys([*old, *new]):
                if old.get(key) != new.get(key):
                    result.append(_line("row", dt, name, old.get(key), new.get(key), field, key))
            first = [k for k in old if k in new]
            last = [k for k in new if k in old]
            if first != last:
                result.append(_line("order", dt, name, first, last, field))
    return result


def table_after(values, kept):
    old, new = _rows(values)
    rows = old.copy()
    move = False
    for line in kept:
        if line["kind"] == "order":
            move = True
        elif line["after"] is None:
            rows.pop(line["row"])
        else:
            rows[line["row"]] = line["after"]
    # Garder l'ordre de base (ou l'ordre proposé), puis insérer les lignes qui
    # n'y figurent pas devant leur prochain voisin retenu de l'autre version.
    primary, secondary = (new, old) if move else (old, new)
    order = [k for k in primary if k in rows]
    anchor = None
    for key in reversed(secondary):
        if key not in rows:
            continue
        if key not in primary:
            order.insert(order.index(anchor) if anchor is not None else len(order), key)
        anchor = key
    return [rows[k] for k in order]


def select(changes, ids, references):
    all_lines = lines(changes)
    valid = {line["id"] for line in all_lines}
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids) or set(ids) - valid:
        raise ValueError("La sélection contient un changement inconnu ou périmé. Relire le lot.")
    chosen = set(ids)
    omitted = [line for line in all_lines if line["id"] not in chosen]
    if plan.units(changes) and not all_lines:
        raise ValueError("Le changement d’unité se valide en entier.")
    if not omitted:
        return changes, []
    groups = {}
    for line in all_lines:
        if line["id"] in chosen:
            groups.setdefault((line["doctype"], line["name"], line["kind"] == "rename"), []).append(line)
    # La sauvegarde native de Item.image rattacherait elle-même un second File
    # si la sélection écartait le rattachement de la photo déjà jointe.
    images_kept = {(r["name"], r["after"]) for r in all_lines if r["id"] in chosen
                   and r["doctype"] == "Item" and r.get("field") == "image"}
    images_omitted = {(r["name"], r["before"]) for r in omitted
                      if r["doctype"] == "Item" and r.get("field") == "image"}
    for op in changes["operations"]:
        attachment = op.get("attachment")
        if not attachment or "attached_to_field" not in op.get("changes", {}):
            continue
        key = (attachment["attached_to_name"], attachment["file_url"])
        fields = groups.get(("File", op["name"], False), [])
        linked = any(r.get("field") == "attached_to_field" for r in fields)
        delta = op["changes"]["attached_to_field"]
        if ((not linked and delta["after"] == "image" and key in images_kept)
                or (linked and delta["before"] == "image" and key in images_omitted)):
            raise ValueError("Garder ensemble l’image principale et le rattachement de sa pièce jointe.")
    operations = []
    renames = [r for r in changes["renames"] if ("Item", r["new"], True) in groups]
    missing = {(line["doctype"], line["name"]) for line in omitted if line["kind"] in {"create", "rename"}}
    absent_files = {line["after"]["file_url"] for line in omitted if line["kind"] == "create"
                    and line["doctype"] == "File" and line["after"].get("file_url")}
    deleting = {(line["doctype"], line["name"]) for line in all_lines
                if line["kind"] == "delete" and line["id"] in chosen}
    if deleting:
        deleting_urls = {line["before"]["file_url"] for line in all_lines if line["kind"] == "delete"
                         and line["doctype"] == "File" and line["id"] in chosen and line["before"].get("file_url")}
        for line in omitted:
            dt, value = line["doctype"], line["before"]
            if line["kind"] == "row":
                value = {line["field"]: [value] if value else []}
            elif line["kind"] == "field":
                value = {line["field"]: value}
            elif line["kind"] != "delete":
                continue
            if deleting.intersection(references(dt, value)) or deleting_urls.intersection(file_urls(value)):
                raise ValueError(f"{dt} {line['name']} conserverait une référence à une suppression. "
                                 "Garder aussi son annulation ou écarter la suppression.")
    for op in changes["operations"]:
        dt, name = op["doctype"], op["name"]
        kept = groups.get((dt, name, False))
        if not kept:
            continue
        if op["action"] == "update":
            fields = {}
            for line in kept:
                fields.setdefault(line["field"], []).append(line)
            deltas = {}
            for field, group in fields.items():
                values = op["changes"][field]
                after = table_after(values, group) if group[0]["kind"] in {"row", "order"} else values["after"]
                if after != values["before"]:
                    deltas[field] = dict(before=values["before"], after=after)
            if not deltas:
                continue
            op = dict(op, changes=deltas)
        values = op.get("after") or {k: v["after"] for k, v in op.get("changes", {}).items()}
        deps = ({(dt, name)} | set(references(dt, {**op.get("attachment", {}), **values}))) & missing
        if deps:
            target = ", ".join(f"{d} {n}" for d, n in sorted(deps))
            raise ValueError(f"{dt} {name} dépend de {target}. Garder la dépendance ou retirer aussi ce changement.")
        if absent_files.intersection(file_urls(values)):
            raise ValueError(f"{dt} {name} utilise une pièce jointe écartée. Garder la pièce ou retirer son lien.")
        operations.append(op)
    result = dict(changes, renames=renames, operations=operations)
    if any(("Item", unit["article"]) in missing for unit in plan.units(changes)):
        raise ValueError("Garder le renommage dont dépend le changement d’unité ou le retirer dans la copie.")
    return result, omitted


def file_urls(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from file_urls(v)
    elif isinstance(value, list):
        for v in value:
            yield from file_urls(v)
    elif isinstance(value, str) and value.startswith(("/files/", "/private/files/")):
        yield value


def urls_in_plan(changes):
    urls = set()
    legacy = "Document Produit" not in changes.get("links", {})
    for op in changes["operations"]:
        if op["action"] == "create":
            urls.update(file_urls(op["after"]))
        for values in op.get("changes", {}).values():
            # Une ligne enfant ancienne peut référencer un fichier historique
            # absent. Seules les références introduites par ce champ voyagent.
            before = set() if legacy else set(file_urls(values["before"]))
            urls.update(set(file_urls(values["after"])) - before)
    return urls


def project(result, ids):
    from .references import outgoing
    changes = result["plan"]
    if ids is None:
        return result
    changes, omitted = select(changes, ids, outgoing)
    urls = urls_in_plan(changes)
    return dict(result, plan=changes, files=[f for f in result.get("files", []) if f["url"] in urls], excluded=omitted)


def with_choices(result, ids):
    if not isinstance(ids, list):
        raise ValueError("La liste des changements à garder est requise.")
    projected = project(result, ids)
    kept = set(ids)
    choices = [r for r in lines(result["plan"]) if r["id"] in kept]
    return dict(projected, choices=choices, kept=sorted(ids))


def approved_content(current, review):
    """Rejouer les choix sur la copie gelée, y compris pour les revues antérieures au tri."""
    if "kept" in review:
        try:
            current = project(current, review["kept"])
        except ValueError:
            return False
    return (plan.normalized_units(current["plan"]) == plan.normalized_units(review["plan"])
            and all(current.get(k, []) == review.get(k, []) for k in ("files", "excluded", "obstacles")))
