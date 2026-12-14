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
            if old.get(name) != now.get(name) or (expected["identities"].get(dt, {}).get(name)
                                                  != live["identities"].get(dt, {}).get(name)):
                result.append({"doctype": dt, "name": name, "champs": fields, "reason": "modified"})
    return result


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
            flags = ("actif",) if dt == "Garantie Produit" else ("disabled", "disable", "enabled")
            flag = next((f for f in flags if f in values), None)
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
