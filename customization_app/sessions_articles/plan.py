"""Comparaison déterministe à trois états. Aucune dépendance à Frappe."""
from __future__ import annotations

import copy
import hashlib
import json


DOCTYPES = ("UOM", "Brand", "Item Group", "Item Attribute", "Price List", "Item", "Product Bundle", "Item Price", "Pricing Rule", "File", "Garantie Produit", "Dossier Produit", "Document Produit")
IGNORE = frozenset({"doctype", "creation", "modified", "modified_by", "owner", "docstatus", "idx",
                    "parent", "parenttype", "parentfield", "lft", "rgt", "old_parent", "__onload"})
ITEM_CALCULES = frozenset({"valuation_rate", "last_purchase_rate", "total_projected_qty", "opening_stock"})


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def review_hash(review):
    # La sélection est déjà matérialisée dans plan et files. Les lignes réservées
    # à l'affichage et au reçu ne font pas partie des opérations approuvées.
    return digest({k: v for k, v in review.items() if k not in {"kept", "choices", "excluded"}})


def normalized_units(changes):
    """Comparer aussi les anciennes revues sans réécrire leur contenu signé."""
    if "unite" not in changes:
        return changes
    if "unites" in changes:
        raise ValueError("Deux formats de changement d’unité dans la même revue.")
    result = changes.copy()
    result["unites"] = [result.pop("unite")]
    return result


def units(changes):
    return normalized_units(changes).get("unites", [])


def clean(value, doctype=None):
    if isinstance(value, dict):
        return {k: clean(v) for k, v in value.items()
                if k not in IGNORE and not k.startswith("_") and not (doctype == "Item" and k in ITEM_CALCULES)}
    if isinstance(value, list):
        return [clean(v) for v in value]
    return value


def renames_chain(events):
    origins = {}
    for event in events:
        old, new = event["old"], event["new"]
        if old == new:
            continue
        if event.get("merge"):
            raise ValueError("La fusion d'articles ne peut pas être publiée par une session.")
        if new in origins:
            raise ValueError("Chaîne de renommages ambiguë.")
        origins[new] = origins.pop(old, old)
    return [{"old": old, "new": new} for new, old in sorted(origins.items()) if old != new]


def renamed_snapshot(snapshot, renames):
    """Projeter les changements de liens natifs sans modifier les valeurs métier."""
    result = copy.deepcopy(snapshot)
    docs = result["documents"]
    links = result.get("links", {})
    for rename in renames:
        old, new = rename["old"], rename["new"]
        if old in docs.get("Item", {}):
            item = docs["Item"].pop(old)
            item["name"] = item["item_code"] = new
            if item.get("item_name") == old:
                item["item_name"] = new
            docs["Item"][new] = item
        identities = result.get("identities", {}).get("Item", {})
        if old in identities:
            identities[new] = identities.pop(old)
        for doctype, records in docs.items():
            for doc in records.values():
                for field in links.get(doctype, {}).get("fields", []):
                    if doctype == "File" and field == "attached_to_name" and doc.get("attached_to_doctype") != "Item":
                        continue
                    if doc.get(field) == old:
                        doc[field] = new
                for table, fields in links.get(doctype, {}).get("tables", {}).items():
                    for row in doc.get(table) or []:
                        for field in fields:
                            if row.get(field) == old:
                                row[field] = new
    return result


def file_attachment(values):
    return {k: values.get(k) for k in ("attached_to_doctype", "attached_to_name", "file_url", "is_private", "file_name")}


def build(base, current, events=()):
    if base.get("schema") != current.get("schema"):
        raise ValueError("Le schéma du catalogue a changé : une migration distincte est nécessaire.")
    renames = [dict(r, identity=base.get("identities", {}).get("Item", {}).get(r["old"]))
               for r in renames_chain(events) if r["old"] in base["documents"].get("Item", {})]
    normalized = renamed_snapshot(base, renames)
    operations = []
    for doctype in DOCTYPES:
        before = normalized["documents"].get(doctype, {})
        after = current["documents"].get(doctype, {})
        for name in sorted(before.keys() | after.keys()):
            if name not in after:
                raise ValueError(f"Suppression interdite dans un lot : {doctype} {name}. Désactiver le document.")
            if name not in before:
                operations.append({"action": "create", "doctype": doctype, "name": name, "after": after[name]})
                continue
            changes = {field: {"before": before[name].get(field), "after": after[name].get(field)}
                       for field in sorted(before[name].keys() | after[name].keys())
                       if field != "name" and before[name].get(field) != after[name].get(field)}
            if changes:
                operation = {"action": "update", "doctype": doctype, "name": name, "changes": changes,
                             "identity": normalized.get("identities", {}).get(doctype, {}).get(name)}
                if doctype == "File":
                    operation["attachment"] = file_attachment(before[name])
                operations.append(operation)
    return {"format": 1, "schema": base["schema"], "links": base.get("links", {}),
            "renames": renames, "operations": operations}


def conflicts(plan, live):
    errors = []
    if live.get("schema") != plan["schema"]:
        return [{"reason": "schema", "message": "Le schéma de la cible diffère du schéma validé."}]
    for r in plan["renames"]:
        items = live["documents"].get("Item", {})
        if r["old"] not in items or r["new"] in items:
            errors.append({"doctype": "Item", "name": r["old"], "reason": "rename",
                           "message": "Article d'origine absent ou nouveau code déjà occupé."})
        elif r.get("identity") and live.get("identities", {}).get("Item", {}).get(r["old"]) != r["identity"]:
            errors.append({"doctype": "Item", "name": r["old"], "reason": "replaced"})
    normalized = renamed_snapshot(live, plan["renames"])
    for operation in plan["operations"]:
        doctype, name = operation["doctype"], operation["name"]
        doc = normalized["documents"].get(doctype, {}).get(name)
        if operation["action"] == "create":
            if doc is not None:
                errors.append({"doctype": doctype, "name": name, "reason": "exists"})
        elif doc is None:
            errors.append({"doctype": doctype, "name": name, "reason": "missing"})
        elif operation.get("identity") and normalized.get("identities", {}).get(doctype, {}).get(name) != operation["identity"]:
            errors.append({"doctype": doctype, "name": name, "reason": "replaced"})
        elif "attachment" in operation and file_attachment(doc) != operation["attachment"]:
            errors.append({"doctype": doctype, "name": name, "reason": "attachment",
                           "message": "Le rattachement de la photo a changé depuis la copie."})
        elif operation["action"] == "delete":
            if doc != operation["before"]:
                errors.append({"doctype": doctype, "name": name, "reason": "modified"})
        else:
            for field, values in operation["changes"].items():
                if doc.get(field) != values["before"]:
                    errors.append({"doctype": doctype, "name": name, "field": field, "reason": "modified",
                                   "before": values["before"], "live": doc.get(field), "proposed": values["after"]})
    return errors
