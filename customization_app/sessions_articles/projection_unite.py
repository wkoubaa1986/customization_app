"""Comparer le catalogue de la copie à celui de départ, conversion déjà appliquée."""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal

from . import conversion_unites as conversion, plan


def header_deltas(groups):
    """Une facture commune a un seul total, mais un écart indépendant par article."""
    totals = defaultdict(Decimal)
    seen = set()
    for changes in groups:
        for change in changes:
            key = change["dt"], change["name"]
            before, after = change["before"], change["after"]
            if before and after and before.keys() == after.keys() == {"total_qty"}:
                totals[key] += conversion.decimal(after["total_qty"]) - conversion.decimal(before["total_qty"])
            elif key in seen or key in totals:
                raise ValueError("Conversions incompatibles sur la même ligne · " + " ".join(key))
            else:
                seen.add(key)
    if seen.intersection(totals):
        raise ValueError("Conversions incompatibles sur un en-tête commun.")
    return totals


def total_with_delta(state, dt, row, delta):
    return conversion.exact(conversion.decimal(row["total_qty"]) + delta, 1, state["precision"][dt]["total_qty"])


def without_other_totals(state, totals, own=None):
    """Comparer un article isolément sans masquer une modification externe du document."""
    if not totals:
        return state
    headers = {}
    for dt, records in state["headers"].items():
        headers[dt] = records.copy()
        for name, row in records.items():
            delta = totals.get((dt, name), 0)
            if own:
                delta -= own.get((dt, name), 0)
            if delta:
                headers[dt][name] = dict(row, total_qty=total_with_delta(state, dt, row, -delta))
    return dict(state, headers=headers)


def combined_changes(groups, state):
    """Additionner les écarts sur les totaux verrouillés, aussi pour le retrait et l’inverse."""
    totals = header_deltas(groups)
    result = [p for changes in groups for p in changes if (p["dt"], p["name"]) not in totals]
    for (dt, name), delta in sorted(totals.items()):
        row = state["headers"][dt][name]
        if delta:
            value = total_with_delta(state, dt, row, delta)
            result.append(conversion.delta(dt, name, row, {"total_qty": value}))
    return result


def original_code(article, changes):
    return next((r["old"] for r in changes["renames"] if r["new"] == article), article)


def current_unit(unit, changes):
    """Le calcul porte sur la source. La revue présente le code qui sera publié."""
    origin = unit["article"]
    for rename in changes["renames"]:
        if rename["old"] == origin:
            return dict(unit, article=rename["new"], article_source=origin)
    return unit


def _catalogue_key(dt, row):
    if row.get("parenttype"):
        return row["parenttype"], row["parent"]
    return dt, row["name"]


def _restore_fields(row, fields):
    for field, delta in fields.items():
        value = delta["before"]
        if field in row and not isinstance(value, list):
            # Les DECIMAL de l'instantané d'unité sont des chaînes exactes.
            if isinstance(value, (float, int)) and isinstance(row[field], str):
                value = conversion.number(value)
            row[field] = value


def initial_state(state, article, changes):
    """Retrouver l'entrée de la conversion si la copie a déjà été éditée.

    Les liens natifs suivent le code. Les données commerciales modifiées sont
    celles du diff du catalogue, les mouvements restent ceux de la copie.
    """
    origin = original_code(article, changes)
    edits = {(op["doctype"], op["name"]): op for op in changes["operations"]}
    if ("Item", article) in edits and edits["Item", article]["action"] == "create":
        raise ValueError("Définir l’unité directement sur la fiche du nouvel article.")
    result = deepcopy(state)
    rows = result["rows"]
    for dt, records in rows.items():
        for name, row in list(records.items()):
            parent, code = _catalogue_key(dt, row)
            edit = edits.get((parent, code))
            if edit:
                if edit["action"] == "create":
                    del records[name]
                    continue
                fields = edit["changes"]
                if parent == dt:
                    _restore_fields(row, fields)
                elif row["parentfield"] in fields:
                    old = {r["name"]: r for r in fields[row["parentfield"]]["before"]}
                    if name not in old:
                        del records[name]
                        continue
                    _restore_fields(row, {k: {"before": v} for k, v in old[name].items() if row.get(k) != v})
            if article != origin:
                if row.get("item_code") == article:
                    row["item_code"] = origin
                if row.get("parenttype") == "Item" and row["parent"] == article:
                    row["parent"] = origin
    if origin != article:
        item = rows["Item"].pop(article)
        item["name"] = origin
        if item.get("item_name") == article:
            item["item_name"] = origin
        rows["Item"][origin] = item
    if rows["Item"][origin].get("custom_sync_avec_woocommerce"):
        if conversion.WOO_SCALE not in result["alertes"]:
            result["alertes"] = sorted([*result["alertes"], conversion.WOO_SCALE])
    elif conversion.WOO_SCALE in result["alertes"]:
        result["alertes"].remove(conversion.WOO_SCALE)
    return result


def fingerprint(state):
    """Les sauvegardes natives renouvellent aussi les dates des enfants du catalogue."""
    result = deepcopy(state)
    for dt, records in result["rows"].items():
        for row in records.values():
            if _catalogue_key(dt, row)[0] in plan.DOCTYPES:
                row.pop("modified", None)
                row.pop("modified_by", None)
    return plan.digest(result)


def movement_fingerprint(state):
    """Entre conversion et fin des éditions, seul le lien vers l'article peut suivre son code.

    Les champs éditables sont déjà comparés par le catalogue. Inclure aussi
    les champs calculés de l'article, exclus du catalogue par plan.clean.
    """
    article, = state["rows"]["Item"]
    item = state["rows"]["Item"][article]
    protected = {k: item.get(k) for k in plan.ITEM_CALCULES | {"stock_uom"}}
    rows = {}
    for dt, records in state["rows"].items():
        for name, row in records.items():
            if _catalogue_key(dt, row)[0] in plan.DOCTYPES:
                continue
            if row.get("item_code") == article:
                row = dict(row, item_code=None)
            rows.setdefault(dt, {})[name] = row
    return plan.digest(dict(item=protected, rows=rows, headers=state["headers"],
                            controle=state.get("controle"), unites=state.get("unites")))


def remove_mirrors(changes, target, article):
    """Item.on_update recopie ces champs dans les tarifs. Une seule case par correction."""
    edits = next((op.get("changes", {}) for op in changes["operations"]
                  if (op["doctype"], op["name"]) == ("Item", article)), {})
    prices = target["documents"].get("Item Price", {})
    for op in changes["operations"]:
        if op["doctype"] != "Item Price" or op["action"] != "update":
            continue
        if prices.get(op["name"], {}).get("item_code") != article:
            continue
        fields = op["changes"]
        for key, source in (("item_name", "item_name"), ("item_description", "description"), ("brand", "brand")):
            if key in fields and fields[key] == edits.get(source):
                del fields[key]
    changes["operations"] = [op for op in changes["operations"] if op.get("changes") != {}]


def catalogue_deltas(changes, state):
    """N'enregistrer que les effets de la conversion visibles dans base.json."""
    result = []
    for change in changes:
        dt, name = change["dt"], change["name"]
        row = state["rows"].get(dt, {}).get(name)
        if row is None:
            if change["before"] is not None:
                continue
            row = dict(change["after"], name=name)
        parent, code = _catalogue_key(dt, row)
        if parent not in plan.DOCTYPES:
            continue
        result.append(dict(doctype=parent, name=code, table=row.get("parentfield"), row=name,
                           created=change["before"] is None, values=change["after"]))
    return result


def convert_base(base, deltas):
    """Projeter les champs convertis dans l'instantané en mémoire, jamais sur disque."""
    for delta in deltas:
        doc = base["documents"][delta["doctype"]][delta["name"]]
        table = delta["table"]
        if table:
            children = doc[table]
            if delta["created"]:
                child = dict(name=delta["row"], uom=delta["values"]["uom"],
                             conversion_factor=float(delta["values"]["conversion_factor"]))
                children.append(child)
                continue
            doc = next(r for r in children if r["name"] == delta["row"])
        for field, value in delta["values"].items():
            if field in doc:
                doc[field] = float(value) if isinstance(doc[field], (float, int)) else value
