"""Lecture verrouillée et application d'un lot d'unité sur un seul site Frappe."""
from collections import defaultdict
from datetime import date, time, timedelta
from decimal import Decimal
from fractions import Fraction
from html import escape
import json

import frappe
from frappe.model.meta import get_field_precision
from pypika.functions import Cast

from . import conversion_unites as conversion, plan, projection_unite as projection

NUMERIC = {"Float", "Currency", "Percent", "Int", "Long Int"}
EXTRA = {"Packed Item", "Product Bundle Item", "Item Price", "Stock Ledger Entry", "Bin",
         "Stock Reservation Entry", "Putaway Rule", "Modele BL Virtuel Article", *conversion.HOUSE_QTY}
# Certaines de ces fiches conservent une quantité commerciale, du texte ou un détail par zone.
# Les afficher avec leur nombre de lignes plutôt que de présumer leur unité.
TO_INSPECT = {
    "Articles doc": "articles", "Liste Commande Import Article": "item_code",
    "Verification Conteneur Ligne": "item_code", "Verification Stock Ligne": "item_code",
    "Inventaire Magasin Ligne": "item_code", "Article Demande Sourcing": "article",
    "Echange Aramex Ligne": "item_code", "Arrivage Import Pilotage": "item_code",
    "Config Prime Ecart Justifie": "article", "Lien Article": "article_lie",
}


def _records(dt, filters, fields=None):
    """Lecture courante avec verrous de plages InnoDB. Lire les DECIMAL sans le convertisseur float de Frappe."""
    meta = frappe.get_meta(dt)
    fields = fields or [k for k in frappe.db.get_table_columns(dt) if not k.startswith("_")]
    table = frappe.qb.DocType(dt)
    columns = []
    decimals = set()
    for key in fields:
        df = meta.get_field(key)
        column = table[key]
        if df and df.fieldtype in {"Float", "Currency", "Percent"}:
            decimals.add(key)
            column = Cast(column, "CHAR").as_(key)
        columns.append(column)
    query = frappe.qb.from_(table).select(*columns)
    for k, v in filters.items():
        query = query.where(table[k].isin(v) if isinstance(v, (list, tuple)) else table[k] == v)
    result = {}
    for row in query.orderby(table.name).for_update().run(as_dict=True):
        for k, v in row.items():
            if v is not None and k in decimals:
                row[k] = conversion.number(v)
            elif isinstance(v, (date, time, timedelta, Decimal)):
                row[k] = str(v)
            elif isinstance(v, bytes):
                row[k] = v.hex()
        result[row.name] = dict(row)
    return result


def _precision(dt):
    result = {}
    for df in frappe.get_meta(dt).fields:
        if df.fieldtype in NUMERIC or df.fieldname == "quantity_difference":
            if df.fieldtype in {"Int", "Long Int"}:
                result[df.fieldname] = 0
            elif not df.precision and (df.fieldtype == "Currency" or df.fieldname in conversion.STOCK_RATE):
                # Coûts et prix unitaires historiques sont conservés avec les neuf décimales du grand livre.
                result[df.fieldname] = 9
            else:
                result[df.fieldname] = min(9, get_field_precision(df))
    return result


def _line_types():
    found = defaultdict(set)
    for dt, parent in (("DocField", "parent"), ("Custom Field", "dt")):
        for record in frappe.get_all(dt, filters={"fieldname": ["in", ["item_code", "stock_uom"]]},
                                     fields=[parent, "fieldname"]):
            found[record[parent]].add(record.fieldname)
    return {dt for dt, keys in found.items() if len(keys) == 2 and frappe.get_meta(dt).istable}


def snapshot(article, target):
    rows = {"Item": _records("Item", {"name": article})}
    if article not in rows["Item"]:
        raise ValueError("Article absent ou code différent de la fiche.")
    target_rows = _records("UOM", {"name": target}, ["name", "must_be_whole_number", "enabled"])
    if target not in target_rows or not target_rows[target]["enabled"]:
        raise ValueError("Choisir une unité ERPNext existante et active.")
    errors, warnings = [], []
    rows[conversion.UOMS] = _records(conversion.UOMS, dict(parenttype="Item", parent=article, parentfield="uoms"))
    rows["Item Reorder"] = _records("Item Reorder", dict(parenttype="Item", parent=article))
    # Le reçu inverse dépend aussi des anciennes unités encore présentes ou réintroduites.
    unit_names = {target, rows["Item"][article]["stock_uom"]} | {r["uom"] for r in rows[conversion.UOMS].values()}
    if not all(unit_names):
        raise ValueError("La fiche article contient une unité vide.")
    unit_names = sorted(unit_names)
    definitions = _records("UOM", {"name": unit_names}, ["name", "must_be_whole_number", "enabled"])
    types = _line_types()
    for dt in sorted(types | EXTRA):
        if frappe.db.exists("DocType", dt):
            rows[dt] = _records(dt, {"item_code": article})
    # Une règle commune à plusieurs articles ne peut pas recevoir deux échelles de seuils.
    rules = _records("Pricing Rule Item Code", {"item_code": article})
    rows["Pricing Rule Item Code"] = rules
    rule_names = sorted({r["parent"] for r in rules.values()})
    if rule_names:
        rows["Pricing Rule"] = _records("Pricing Rule", {"name": rule_names})
        siblings = _records("Pricing Rule Item Code", {"parent": rule_names})
        for rule in rows["Pricing Rule"].values():
            shared = any(r["item_code"] != article for r in siblings.values() if r["parent"] == rule["name"])
            if shared and any(Decimal(rule.get(k) or 0) for k in ("min_qty", "max_qty")):
                errors.append("Seuil de quantité partagé avec d’autres articles · " + rule["name"])
            fields = [k for k in ("rate", "discount_amount", "free_qty", "recurse_for", "apply_recursion_over")
                      if Decimal(rule.get(k) or 0)]
            if fields:
                warnings.append("Pricing Rule " + rule["name"] + " · vérifier l’unité de " + ", ".join(fields) + ".")
    # Quantités conservées dans les applications de l'installation, y compris les liens personnalisés.
    watch = defaultdict(set)
    for dt, key in TO_INSPECT.items():
        watch[dt].add(key)
    for dt, parent in (("DocField", "parent"), ("Custom Field", "dt")):
        for r in frappe.get_all(dt, filters={"fieldtype": "Link", "options": "Item"}, fields=[parent, "fieldname"]):
            ref = r[parent]
            if ref in rows or ref in {"Pricing Rule", "Pricing Rule Item Code"}:
                continue
            meta = frappe.get_meta(ref)
            if meta.is_virtual or meta.issingle:
                continue
            if any(df.fieldtype in NUMERIC and any(s in df.fieldname for s in ("qty", "qte", "quantite", "quantity"))
                   for df in meta.fields):
                watch[ref].add(r.fieldname)
    inspected = {}
    for dt, keys in sorted(watch.items()):
        if not frappe.db.exists("DocType", dt):
            continue
        hits = {}
        for key in sorted(keys):
            if frappe.db.has_column(dt, key):
                hits.update(_records(dt, {key: article}, ["name", "modified"]))
        if hits:
            inspected[dt] = hits
            label = f"{dt} · {len(hits)} ligne(s) à vérifier dans leur unité d’origine."
            if dt in {"Work Order", "BOM", "Serial and Batch Bundle", "Batch", "Serial No"}:
                errors.append(label)
            else:
                warnings.append(label)
    parents = defaultdict(set)
    for dt, records in rows.items():
        if not records:
            continue
        meta = frappe.get_meta(dt)
        known = (conversion.STOCK_QTY | conversion.DOC_QTY | conversion.BIN_QTY | conversion.ITEM_QTY |
                 conversion.HOUSE_QTY.get(dt, set()) | {"min_qty", "max_qty", "warehouse_reorder_qty", "voucher_qty",
                 "reserved_qty", "available_qty", "fg_item_qty"})  # fg_item_qty appartient à l’article fini lié.
        for df in meta.fields:
            if df.fieldtype not in NUMERIC:
                continue
            key = df.fieldname
            custom = df.get("is_custom_field") or key.startswith("custom_")
            unknown_qty = key not in known and any(token in key for token in ("qty", "qte", "quantite", "quantity"))
            if custom or unknown_qty:
                count = sum(r.get(key) not in (None, "", 0, "0") for r in records.values())
                if count:
                    warnings.append(f"{dt}.{key} · {count} valeur(s) à vérifier dans leur unité d’origine.")
        for row in records.values():
            if row.get("parenttype"):
                parenttype = row["parenttype"]
                table = frappe.get_meta(parenttype).get_field(row["parentfield"])
                if parenttype == "GL Entry" or not table or table.options != dt:
                    errors.append("Rattachement enfant incohérent · " + dt + " " + row["name"])
                elif parenttype not in {"Item", "Pricing Rule"}:
                    parents[parenttype].add(row["parent"])
    headers = {}
    for dt, names in sorted(parents.items()):
        fields = ["name", "docstatus", "modified", "creation"]
        columns = frappe.db.get_table_columns(dt)
        fields += [k for k in ("total_qty", "net_total", "base_net_total", "total", "base_total", "grand_total",
                                "base_grand_total", "total_amount", "total_outgoing_value", "total_incoming_value")
                   if k in columns]
        headers[dt] = _records(dt, {"name": sorted(names)}, fields)
        if headers[dt].keys() != names:
            errors.append("Document parent manquant · " + dt)
    # Garder l'empreinte des copies et reçus antérieurs. Le plan filtre l'alerte au facteur 1.
    if rows["Item"][article].get("custom_sync_avec_woocommerce"):
        warnings.append(conversion.WOO_SCALE)
    return dict(rows=rows, headers=headers, controle=inspected, unites=definitions, whole=target_rows[target]["must_be_whole_number"],
                precision={dt: _precision(dt) for dt in sorted(rows.keys() | headers.keys())},
                alertes=sorted(warnings), refus=sorted(errors))


def prepare(req):
    state = snapshot(req["article"], req["nouvelle_unite"])
    review, changes = conversion.make_plan(state, req)
    return review, changes, state


def _parent(dt, name, row):
    return (row["parenttype"], row["parent"]) if row.get("parenttype") else (dt, name)


def _merged(states):
    """Réunir les lignes verrouillées sans dupliquer les parents communs."""
    merged = dict(rows={}, headers={}, precision={})
    for state in states:
        merged["precision"].update(state["precision"])
        for group in ("rows", "headers"):
            for dt, records in state[group].items():
                target = merged[group].setdefault(dt, {})
                for name, row in records.items():
                    if name in target and target[name] != row:
                        raise ValueError(f"Lectures incompatibles du document commun · {dt} {name}")
                    target[name] = row
    return merged


def apply_batch(session, batch):
    """Tout a été lu avant d'écrire. Vérifier les effets cumulés sur les documents communs."""
    before = _merged(state for _, _, state in batch)
    changes = projection.combined_changes([rows for _, rows, _ in batch], before)
    notes = defaultdict(dict)
    for unit, rows, state in batch:
        for change in rows:
            dt, name = change["dt"], change["name"]
            row = state["rows"].get(dt, {}).get(name) or state["headers"].get(dt, {}).get(name) or change["after"]
            notes[_parent(dt, name, row)][unit["article"]] = unit
    count = apply(changes, before, session, notes)
    after = [snapshot(unit["article"], unit["nouvelle_unite"]) for unit, _, _ in batch]
    verify(changes, _merged(after), before)
    return count, after


def apply(changes, state, session=None, notes=None):
    """Appel dans la transaction du reçu ou de la copie. Aucun submit, repost ni recalcul comptable."""
    parents = set()
    for p in changes:
        dt, name = p["dt"], p["name"]
        before, after = p["before"], p["after"]
        if dt == "GL Entry":
            raise ValueError("Une écriture comptable ne fait pas partie d’un lot d’unité.")
        row = state["rows"].get(dt, {}).get(name) or state["headers"].get(dt, {}).get(name)
        if before is None:
            if dt != conversion.UOMS or row:
                raise ValueError("Création de ligne d’unité en conflit.")
            child = frappe.get_doc(dict(doctype=dt, name=name, **after))
            child.db_insert()
            if child.name != name:
                raise ValueError("Identifiant de ligne d’unité déjà occupé.")
            row = after
        else:
            if not row or any(str(row.get(k)) != str(v) for k, v in before.items()):
                raise ValueError("La ligne a changé depuis la revue · " + dt + " " + name)
            if after is None:
                if dt != conversion.UOMS:
                    raise ValueError("Seule une unité ajoutée peut être retirée.")
                frappe.db.delete(dt, {"name": name})
            else:
                frappe.db.set_value(dt, name, dict(after), update_modified=bool(session))
        parents.add(_parent(dt, name, row))
    for dt, name in sorted(parents):
        # Fermer la fenêtre des formulaires chargés avant la conversion (TimestampMismatchError).
        if session:
            frappe.db.set_value(dt, name, "modified_by", frappe.session.user)
            details = ", ".join(f"{r['article']} · {r['ancienne_unite']} → {r['nouvelle_unite']} (×{r['facteur']})"
                                for r in notes[dt, name].values())
            message = f"Correction d’unité · {details}, session {session}, validée par {frappe.session.user}."
            frappe.get_doc(dt, name).add_comment("Comment", text=escape(message))
        else:
            frappe.clear_document_cache(dt, name)
    return len(parents)


def entries(saved):
    """Les anciennes copies et les anciens reçus contiennent directement une entrée."""
    if not saved:
        return []
    if "unite" in saved:
        if "unites" in saved:
            raise ValueError("Format des conversions ambigu.")
        return [saved]
    return saved.get("unites", [])


def unit_plan(units):
    return {"plan": {"unites": units, "renames": [], "operations": []}, "files": []}


def copy_state():
    from .service import DT
    saved = json.loads(frappe.db.get_value(DT, frappe.conf.articles_session_id, "result_json") or "{}")
    if saved and not entries(saved):
        raise ValueError("État des changements d’unité illisible.")
    for entry in entries(saved):
        if "catalogue" not in entry:  # Copies déjà préparées par l'ancien moteur.
            unit = entry["unite"]
            state = snapshot(unit["article"], unit["nouvelle_unite"])
            if plan.digest(state) != entry["apres"]:
                raise ValueError("La copie diffère de la conversion d’origine. Ouvrir une nouvelle copie.")
            entry.update(controle=projection.movement_fingerprint(state),
                         catalogue=projection.catalogue_deltas(entry["changements"], state))
    return saved


def _save_copy(records):
    from .service import DT
    records = sorted(records, key=lambda e: e["unite"]["article"])
    value = plan.canonical({"unites": records}) if records else None
    frappe.db.set_value(DT, frappe.conf.articles_session_id, "result_json", value)


def _totals(records):
    return projection.header_deltas(e["changements"] for e in records)


def _check_copy(unit, entry, totals):
    current = snapshot(unit["article"], unit["nouvelle_unite"])
    if current["rows"]["Item"][unit["article"]]["stock_uom"] != unit["nouvelle_unite"]:
        raise ValueError("L’unité préparée a été modifiée dans la copie.")
    isolated = projection.without_other_totals(current, totals, _totals([entry]))
    if projection.movement_fingerprint(isolated) != entry["controle"]:
        raise ValueError("Les mouvements ou documents de la copie ont changé depuis la conversion · " + unit["article"])
    return current


def copy_review(saved):
    from . import runner
    changes = runner.changes_in_copy(saved)
    records = entries(saved)
    totals = _totals(records)
    units = []
    for entry in records:
        unit = projection.current_unit(entry["unite"], changes)
        _check_copy(unit, entry, totals)
        units.append(unit)
    if not changes["operations"] and not changes["renames"]:
        return unit_plan(units)
    return {"plan": dict(changes, unites=units), "files": []}


def _copy_access():
    from . import sandbox
    if not sandbox.active():
        frappe.throw("Choisir une copie de session pour préparer le changement d’unité.", frappe.PermissionError)
    sandbox.ensure_open()
    # Le rôle MCP prépare sur la copie. Le droit de publier est contrôlé sur la source.
    frappe.only_for(("Assistant Articles", "Item Manager", "System Manager"))


def prepare_copy(req):
    from . import runner
    _copy_access()
    saved = copy_state()
    records = entries(saved)
    catalogue = runner.changes_in_copy(saved)
    article = req["article"]
    origin = projection.original_code(article, catalogue)
    for entry in records:
        if entry["unite"]["article"] == origin:
            unit = projection.current_unit(entry["unite"], catalogue)
            if any(unit[k] != v for k, v in req.items() if k != "article"):
                raise ValueError(f"Retirer d’abord le changement d’unité de cet article · {unit['article']}.")
            _check_copy(unit, entry, _totals(records))
            return unit
    review, changes, state = prepare(req)
    if review["refus"]:
        return review
    # Refus avant écriture si deux conversions visent la même ligne hors total_qty.
    projection.header_deltas([*(e["changements"] for e in records), changes])
    # Une unité doit pouvoir être publiée seule, quelle que soit sa place dans le lot.
    totals = _totals(records)
    isolated = projection.without_other_totals(state, totals)
    initial, unit, original_changes = isolated, review, changes
    if catalogue["operations"] or catalogue["renames"] or totals:
        initial = projection.initial_state(isolated, article, catalogue)
        unit, original_changes = conversion.make_plan(initial, dict(req, article=origin))
        if initial != isolated:
            unit.update(catalogue_modifie=True, empreinte=projection.fingerprint(initial))
        if unit["refus"]:
            return projection.current_unit(unit, catalogue)
        # La clé d'une unité ajoutée est dérivée du code d'origine, comme sur la source.
        added = {p["after"]["uom"]: p["name"] for p in original_changes if p["before"] is None}
        for p in changes:
            if p["before"] is None:
                if p["after"]["uom"] not in added:
                    raise ValueError("La table d’unités modifiée contredit la conversion.")
                p["name"] = added[p["after"]["uom"]]
    apply(changes, state)
    after = snapshot(article, req["nouvelle_unite"])
    verify(changes, after, state)
    record = dict(unite=unit, changements=changes,
                  controle=projection.movement_fingerprint(projection.without_other_totals(after, totals)),
                  catalogue=projection.catalogue_deltas(original_changes, initial))
    _save_copy([*records, record])
    return projection.current_unit(unit, catalogue)


def _keep_price_edit(change, state, unit):
    """Un tarif corrigé après conversion est saisi dans la nouvelle unité."""
    row = state["rows"]["Item Price"].get(change["name"])
    if not row or row.get("uom") != unit["nouvelle_unite"] or unit["facteur"] == "1":
        return
    rate = row.get("price_list_rate")
    if rate is None or rate == change["before"].get("price_list_rate"):
        return
    precision = state["precision"]["Item Price"].get("price_list_rate", 9)
    restored = conversion.exact(rate, 1 / Fraction(unit["facteur"]), precision)
    change["before"] = dict(change["before"], price_list_rate=rate)
    change["after"] = dict(change["after"], price_list_rate=restored)


def withdraw_copy(saved, identifier, unit=None):
    _copy_access()
    records = entries(saved)
    if unit is None:
        unit = next((u for u in copy_review(saved)["plan"]["unites"] if plan.digest(u) == identifier), None)
    if not unit or identifier != plan.digest(unit):
        raise ValueError("Changement d’unité inconnu ou périmé.")
    origin = unit.get("article_source", unit["article"])
    entry = next(e for e in records if e["unite"]["article"] == origin)
    state = _check_copy(unit, entry, _totals(records))
    _, undo = conversion.inverse(unit, entry["changements"], plan.digest(state))
    changes = projection.combined_changes([undo], state)
    for change in changes:
        if change["dt"] == "Item":
            change["name"] = unit["article"]
        elif change["dt"] == "Item Price":
            _keep_price_edit(change, state, unit)
        elif change["after"] is None:
            change["before"] = dict(change["before"], parent=unit["article"])
    apply(changes, state)
    restored = snapshot(unit["article"], unit["nouvelle_unite"])
    verify(changes, restored, state)
    _save_copy([e for e in records if e is not entry])
    return {"retire": identifier}


def verify(changes, state, before):
    # Contrôler aussi les effets indirects. Seuls les champs du plan et les dates
    # de modification peuvent avoir changé sur les lignes et en-têtes existants.
    updates = {(p["dt"], p["name"]): p["after"] for p in changes}
    for group in ("rows", "headers"):
        for dt, records in before[group].items():
            actual = state[group].get(dt, {})
            for name, old in records.items():
                edit = updates.get((dt, name), {})
                if edit is None:
                    continue
                new = actual.get(name)
                if new is None or any(new.get(k) != v for k, v in old.items()
                                      if k not in edit and k not in {"modified", "modified_by"}):
                    raise ValueError("Une valeur hors du lot a changé · " + dt + " " + name)
            allowed_new = {p["name"] for p in changes if p["dt"] == dt and p["before"] is None}
            if actual.keys() - records.keys() - allowed_new:
                raise ValueError("Une nouvelle ligne est apparue pendant la conversion · " + dt)
    for p in changes:
        dt, name = p["dt"], p["name"]
        actual = state["rows"].get(dt, {}).get(name) or state["headers"].get(dt, {}).get(name)
        expected = p["after"]
        if expected is None:
            ok = actual is None
        else:
            ok = actual is not None and all(str(actual.get(k)) == str(v) for k, v in expected.items())
        if not ok:
            raise ValueError("La base n’a pas conservé la valeur exacte · " + dt + " " + name)
