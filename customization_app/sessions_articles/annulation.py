"""Lot inverse calculé sur les valeurs effectivement commitées dans le reçu source."""
import copy

from . import plan


def conflicts(expected, live):
    if expected["schema"] != live["schema"]:
        return [{"reason": "schema"}]
    result = []
    for dt in plan.DOCTYPES:
        old = expected["documents"].get(dt, {})
        now = live["documents"].get(dt, {})
        for name in sorted(old.keys() | now.keys()):
            fields = sorted(k for k in old.get(name, {}).keys() | now.get(name, {}).keys()
                            if old.get(name, {}).get(k) != now.get(name, {}).get(k))
            previous = old.get(name)
            if dt == "Dossier Produit" and previous:
                previous = {**{k: None for k in ("format_fiche", "format_manuel") if k in now.get(name, {})},
                            **previous}
            if previous != now.get(name) or (expected["identities"].get(dt, {}).get(name)
                                                  != live["identities"].get(dt, {}).get(name)):
                result.append({"doctype": dt, "name": name, "champs": fields, "reason": "modified"})
    return result


def champ_activation(dt, values):
    flags = ("actif",) if dt == "Garantie Produit" else ("disabled", "disable", "enabled")
    if dt in {"Document Produit", "Dossier Produit"}:
        flags = (*flags, "actif")
    return next((field for field in flags if field in values), None)


def build(audit, obstacle):
    post = audit["after"]
    # Revenir aux anciens codes avant de comparer les documents nouvellement créés.
    events = [{"old": r["new"], "new": r["old"]} for r in reversed(audit["renames"])]
    normalized = plan.renamed_snapshot(post, events)
    target = copy.deepcopy(audit["before"])
    deletes, skipped = [], []
    for dt, docs in normalized["documents"].items():
        for name, values in docs.items():
            previous = target["documents"].setdefault(dt, {})
            if name in previous:
                continue
            previous[name] = dict(values)
            flag = champ_activation(dt, values)
            if flag:
                previous[name][flag] = int(flag in {"disabled", "disable"})
                continue
            reason = obstacle(dt, name)
            if reason:
                skipped.append({"doctype": dt, "name": name, "motif": reason})
            else:
                op = {"action": "delete", "doctype": dt, "name": name, "before": values}
                comment = audit.get("comments", {}).get(dt, {}).get(name)
                if comment:
                    op["publication_comment"] = comment
                deletes.append(op)
    changes = plan.build(post, target, events)
    changes["operations"].extend(reversed(deletes))
    return changes, skipped


def media_obstacles(audit, obstacle):
    """Références restantes une fois les autres lignes du même reçu annulées.

    Si une référence externe conserve un document, ses propres références
    continuent de protéger ses pièces et son dossier.
    """
    before = plan.renamed_snapshot(audit["before"], audit["renames"])["documents"]
    projected, candidates, children = {}, set(), {}
    for dt, docs in audit["after"]["documents"].items():
        for name, value in docs.items():
            previous = before.get(dt, {}).get(name)
            if previous is not None:
                projected[dt, name] = previous
            elif champ_activation(dt, value):
                # La fiche désactivée conserve ses liens et ses pièces.
                continue
            elif dt in {"Dossier Produit", "Document Produit", "File"}:
                candidates.add((dt, name))
                projected[dt, name] = None
            if dt == "Dossier Produit":
                for field, child in (("sources", "Dossier Produit Source"), ("images", "Dossier Produit Image")):
                    old = {r["name"]: r for r in (previous or {}).get(field) or []}
                    for row in value.get(field) or []:
                        key = (child, row["name"])
                        projected[key] = old.get(row["name"])
                        children.setdefault((dt, name), []).append(key)
    blocked = {}
    while True:
        newly_blocked = {}
        for dt, name in sorted(candidates - blocked.keys()):
            reason = obstacle(dt, name, projected)
            if reason:
                newly_blocked[dt, name] = reason
        if not newly_blocked:
            return {key: blocked.get(key, "") for key in candidates}
        for key in newly_blocked:
            projected.pop(key)
            for child in children.get(key, []):
                projected.pop(child)
        blocked.update(newly_blocked)
