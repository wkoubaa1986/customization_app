"""Synthèse logistique des imports et achat local pendant l'attente.

La lecture ne confirme aucun arrivage, ne réserve rien et ne crée pas d'achat.
Les sources commerciales restent privées ; seuls leurs articles et lots sont
rapprochés du suivi logistique explicite et des commandes fournisseur natives.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from datetime import timedelta
import math

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime, nowdate

from customization_app import pilotage_stock as P
from customization_app.pilotage_import_calcul import bridge_plan

EPS = P.EPS
ACTIVE = {"Confirmé", "Expédié", "En douane"}
DONE = {"Réceptionné", "Annulé"}


def _issue(source, message):
    source.setdefault("issues", [])
    if message not in source["issues"]:
        source["issues"].append(message)
    source["receipt_eligible"] = False


def merge_import_receipts(purchases, sources):
    """Répartir une ligne PO une fois, en conservant son reliquat exact.

    Une réception native partielle ne révèle pas quel conteneur a été reçu.
    Si les lots restants dépassent le reliquat PO, ils sont à rapprocher ; leur
    date est suspendue plutôt que d'attribuer arbitrairement la réception.
    Aucun rapprochement n'est déduit du seul nom ou de la quantité de l'article.
    """
    sources = deepcopy(sources)
    purchases = deepcopy(purchases)
    counts = defaultdict(int)
    for source in sources:
        counts[source["source_key"]] += 1
    for source in sources:
        if counts[source["source_key"]] > 1:
            _issue(source, "Lot import présent plusieurs fois : vérifier son identité avant de le compter.")
    by_line = {p.get("purchase_order_item"): p for p in purchases if p.get("purchase_order_item")}
    by_pair = defaultdict(list)
    linked = defaultdict(list)
    for purchase in purchases:
        by_pair[(purchase["item_code"], purchase["warehouse"])].append(purchase)
    for source in sources:
        source["_receipt"] = None
        if source.get("purchase_order_item"):
            linked[source["purchase_order_item"]].append(source)
    receipts = []

    def import_receipt(source, quantity):
        receipt = {"kind": "import", "name": source.get("purchase_order"),
                   "purchase_order_item": source.get("purchase_order_item"),
                   "source_key": source["source_key"], "source_list": source.get("source_list"),
                   "container_no": source.get("container_no"), "item_code": source["item_code"],
                   "warehouse": source["warehouse"], "qty": flt(quantity, 6),
                   "date": source.get("available_date")}
        receipts.append(receipt)
        source["_receipt"] = receipt

    for line_name, lines in linked.items():
        purchase = by_line.get(line_name)
        if not purchase:
            for source in lines:
                _issue(source, "La ligne de commande fournisseur n'a plus de reliquat ouvert : rapprocher les réceptions et le suivi import.")
            continue
        cap = max(flt(purchase.get("qty")), 0)
        remaining = sum(max(flt(s.get("tracked_remaining_qty", s.get("remaining_qty"))), 0)
                        for s in lines if s.get("status") not in DONE)
        conflict = remaining > cap + EPS
        allocated = 0.0
        for source in lines:
            if (source.get("item_code"), source.get("warehouse"), source.get("purchase_order")) != (
                    purchase["item_code"], purchase["warehouse"], purchase["name"]):
                _issue(source, "La liaison fournisseur ne correspond plus à l'article, à la commande ou à l'entrepôt du lot.")
            if conflict:
                _issue(source, "Le reliquat de la commande est inférieur aux lots suivis : répartir les réceptions partielles entre les conteneurs avant de recalculer.")
            if source.get("receipt_eligible") and source.get("status") in ACTIVE:
                quantity = min(max(flt(source.get("remaining_qty")), 0), max(cap - allocated, 0))
                if quantity > EPS:
                    import_receipt(source, quantity)
                    allocated += quantity
        remainder = flt(max(cap - allocated, 0), 6)
        if remainder > EPS:
            receipts.append({**purchase, "kind": "purchase", "qty": remainder, "date": None,
                             "warning": "Reliquat import sans lot daté fiable : compléter ou rapprocher le suivi logistique."})
    for purchase in purchases:
        if purchase.get("purchase_order_item") not in linked:
            receipts.append({**purchase, "kind": "purchase"})
    for source in sources:
        if source.get("purchase_order_item"):
            continue
        if source.get("purchase_order"):
            _issue(source, "Choisir la ligne de commande fournisseur pour éviter de compter deux fois le même arrivage.")
            continue
        if not source.get("receipt_eligible") or source.get("status") not in ACTIVE:
            continue
        if by_pair.get((source.get("item_code"), source.get("warehouse"))):
            _issue(source, "Une commande fournisseur ouverte existe pour cet article et cet entrepôt : relier le lot à sa ligne ou vérifier la commande avant de compter cet import séparément.")
            continue
        quantity = max(flt(source.get("remaining_qty")), 0)
        if quantity > EPS:
            import_receipt(source, quantity)
    return receipts, sources


def _options(period_days, delay_days, local_lead_days):
    if str(period_days) not in {"30", "90", "180"} or str(delay_days) not in {"0", "7", "14"}:
        frappe.throw(_("Choisissez un historique de 30, 90 ou 180 jours et un retard de 0, 7 ou 14 jours."))
    if local_lead_days in (None, ""):
        local_lead_days = None
    else:
        try:
            value = float(local_lead_days)
        except (ValueError, TypeError):
            value = -1
        if not math.isfinite(value) or value < 0 or value > 730 or value != int(value):
            frappe.throw(_("Le délai local doit être un nombre entier entre 0 et 730 jours, ou rester vide s'il est inconnu."))
        local_lead_days = int(value)
    return int(period_days), int(delay_days), local_lead_days


def _context(period_days=90, delay_days=0, local_lead_days=None, alert_days=14):
    period, delay, local_lead = _options(period_days, delay_days, local_lead_days)
    from customization_app.pilotage_import_sources import load_import_sources
    from customization_app.stock_entrepots import _societe

    base = P.get_dashboard(period_days=period, alert_days=alert_days)
    source_data = load_import_sources()
    warehouses = base["warehouses"]
    whs = {w["name"] for w in warehouses}
    items = {i.item_code: i for i in frappe.get_all("Item", fields=[
        "name as item_code", "item_name", "item_group", "stock_uom", "is_stock_item", "disabled", "has_variants", "variant_of", "image"])}
    bundle_codes = {b["item_code"] for b in base["bundles"]}
    physical = {code: item for code, item in items.items() if item.is_stock_item and code not in bundle_codes}
    company = _societe()
    defaults = {r.parent: r.default_warehouse for r in frappe.get_all("Item Default",
        filters={"parenttype": "Item", "company": company}, fields=["parent", "default_warehouse"]) if r.default_warehouse}
    all_commitments, unallocated, returns = P._commitments(company, physical, defaults, whs)
    commitments, excluded, current_returns, old_returns = P.split_commitment_period(all_commitments, returns)
    P._pending_deliveries(company, physical, whs, commitments, since=P.COMMITMENTS_SINCE)
    receipts, sources = merge_import_receipts(base["purchases"], source_data["lines"])
    receipt_map = defaultdict(list)
    for receipt in receipts:
        receipt_map[(receipt["item_code"], receipt["warehouse"])].append(receipt)
    bins = {(b.item_code, b.warehouse): b for b in frappe.get_all("Bin", filters={"warehouse": ["in", list(whs)]},
        fields=["item_code", "warehouse", "actual_qty", *[field for key, field, label in P.PROTECTIONS]])} if whs else {}
    return {"base": base, "source_data": source_data, "sources": sources, "receipts": receipts,
            "receipt_map": receipt_map, "commitments": commitments, "items": items,
            "physical": physical, "defaults": defaults, "bins": bins,
            "stock_rows": {(r["item_code"], r["warehouse"]): r for r in base["rows"]},
            "period": period, "delay": delay, "local_lead": local_lead, "today": nowdate()}


def _pairs(context):
    """Les destinations proposées ne deviennent jamais des arrivages confirmés."""
    warehouses = context["base"]["warehouses"]
    allowed = {w["name"] for w in warehouses}
    fallback = next((w["name"] for w in warehouses if w["category"] == "Magasin"), None)
    groups = defaultdict(list)
    for source in context["sources"]:
        code = source.get("item_code")
        if code not in context["physical"] or source.get("status") in DONE or not source.get("analysis_included", True):
            continue
        warehouse = source.get("warehouse")
        if warehouse not in allowed:
            warehouse = context["defaults"].get(code)
            if warehouse not in allowed:
                warehouse = fallback
        if warehouse:
            groups[(code, warehouse)].append(source)
    return groups


def _stock_totals(context, code):
    """Un stock commun pour l'achat, hors défectueux, sans écrêter les négatifs.

    Les engagements et protections de chaque entrepôt restent déduits. Les
    réceptions ont déjà été rapprochées des PO avant cette consolidation.
    """
    positions, commitments, receipts = [], [], []
    for warehouse in context["base"]["warehouses"]:
        if warehouse["category"] == "Articles défectueux":
            continue
        pair = (code, warehouse["name"])
        native = context["stock_rows"].get(pair, {})
        bin_row = context["bins"].get(pair, {})
        qty = flt(bin_row.get("actual_qty", native.get("qty", 0)))
        protected = sum(P.protected_quantities(bin_row).values())
        own_commitments = context["commitments"].get(pair, [])
        reserved = sum(flt(c["qty"]) for c in own_commitments) + protected
        eligible = native.get("recommendation_eligible", warehouse["category"] != "Hall")
        positions.append({"warehouse": warehouse["name"], "warehouse_label": warehouse["label"],
            "qty": qty, "reserved_qty": flt(reserved, 6), "available_qty": flt(qty - reserved, 6),
            "protected_qty": protected, "avg_daily": max(flt(native.get("avg_daily")), 0),
            "safety_qty": max(flt(native.get("minimum_qty")), flt(native.get("safety_qty"))) if eligible else 0})
        commitments.extend(own_commitments)
        receipts.extend(context["receipt_map"].get(pair, []))
    return {**{field: flt(sum(p[field] for p in positions), 6) for field in (
        "qty", "reserved_qty", "available_qty", "protected_qty", "avg_daily", "safety_qty")},
        "positions": positions, "commitments": commitments, "receipts": receipts}


def _make_row(context, pair, sources, include_curve=False):
    code, warehouse = pair
    item = context["physical"][code]
    base = context["stock_rows"].get(pair) or {}
    totals = _stock_totals(context, code)
    qty, protected, reserved = totals["qty"], totals["protected_qty"], totals["reserved_qty"]
    commitments, receipts = totals["commitments"], totals["receipts"]
    safety, avg_daily = totals["safety_qty"], totals["avg_daily"]
    # L'achat estimé est arrondi à l'unité de stock supérieure, même si l'UOM
    # accepte les décimales. La courbe utilise ainsi la même quantité entière.
    plan = bridge_plan(qty=qty, avg_daily=avg_daily, commitments=commitments, receipts=receipts,
        today=context["today"], safety=safety, protected=protected, delay_days=context["delay"],
        local_lead_days=context["local_lead"], whole=True)
    category = next(w["category"] for w in context["base"]["warehouses"] if w["name"] == warehouse)
    eligible = not item.disabled and (base.get("recommendation_eligible", category != "Hall") or any(
        context["stock_rows"].get((code, w["name"]), {}).get("recommendation_eligible")
        for w in context["base"]["warehouses"] if w["category"] != "Articles défectueux"))
    if not eligible:
        plan.update(state="indeterminate", local_qty=None, order_by=None, curve=[])
        plan["warnings"].append("Article désactivé ou hors assortiment suivi : aucune proposition d'achat local.")
    elif avg_daily <= EPS and not commitments and safety <= EPS:
        plan.update(state="indeterminate", local_qty=None, order_by=None, curve=[])
        plan["warnings"].append("Aucune demande connue ni seuil explicite : le besoin local reste à confirmer, sans prévision inventée.")
    if any(position["qty"] < -EPS for position in totals["positions"]):
        plan["warnings"].append("Stock physique négatif dans au moins un entrepôt : vérifier les mouvements et le comptage. Ces soldes restent inclus dans le total.")
    dated_sources = [s for s in sources if s.get("_receipt") and s["_receipt"].get("date")
                     and getdate(s["_receipt"]["date"]) >= getdate(context["today"])]
    active_sources = [s for s in sources if s.get("status") in ACTIVE]
    decision = "outside_scope" if not eligible else "pending" if plan["state"] != "calculated" else (
        "late" if (plan.get("uncovered_days") or 0) > 0 or (
            plan.get("local_arrival_date") and plan.get("first_shortage_date") and plan["local_arrival_date"] > plan["first_shortage_date"])
        else "urgent" if plan["local_qty"] > EPS else "covered")
    # Un transfert ne crée plus de stock au niveau global : son stock source
    # fait déjà partie du total. Une transformation reste une action à réaliser.
    action = base.get("action") or {}
    available = flt(qty - reserved, 6)
    status = ("a_verifier" if not eligible or qty < -EPS else "rupture" if qty <= EPS else
              "critique" if available <= EPS or available < safety - EPS else
              "ok" if avg_daily > EPS or safety > EPS else "a_regler")
    allowed = {w["name"] for w in context["base"]["warehouses"] if w["category"] != "Articles défectueux"}
    destinations = [w for w in context["base"]["warehouses"] if w["name"] in
                    {s.get("warehouse") for s in sources} and w["name"] in allowed]
    if not include_curve:
        plan.pop("curve", None)
    return {"item_code": code, "item_name": item.item_name, "item_group": item.item_group,
        "uom": item.stock_uom, **P.resolve_image(item, context["items"]), "warehouse": warehouse,
        "warehouse_label": next(w["label"] for w in context["base"]["warehouses"] if w["name"] == warehouse),
        "destination_pending": any(s.get("warehouse") not in allowed for s in sources),
        "destinations": destinations, "stock_scope": "all_non_defective", "stock_by_warehouse": totals["positions"],
        "qty": qty, "reserved_qty": flt(reserved, 6), "available_qty": available,
        "avg_daily": avg_daily, "safety_qty": safety, "status": status,
        "planned_import_qty": (None if any(s.get("planned_qty") is None for s in sources) else
            flt(sum(max(flt(s.get("planned_qty")) - flt(s.get("received_qty")), 0) for s in sources), 6)),
        "confirmed_import_qty": flt(sum(max(flt(s.get("remaining_qty")), 0) for s in active_sources), 6),
        "dated_import_qty": flt(sum(s["_receipt"]["qty"] for s in dated_sources), 6),
        "next_import_date": plan.get("first_import_date"), "source_keys": [s["source_key"] for s in sources],
        "decision": decision, "plan": plan,
        "internal_action": action if action.get("kind") == "transform" else None}


def _public_source(source):
    return {key: value for key, value in source.items() if not key.startswith("_")}


@frappe.whitelist()
def get_dashboard(period_days=90, delay_days=0, local_lead_days=None, alert_days=14):
    P._access()
    context = _context(period_days, delay_days, local_lead_days, alert_days)
    # Un article peut arriver dans plusieurs entrepôts : un seul besoin global,
    # avec tous ses lots, évite de proposer plusieurs fois le même achat local.
    grouped = {}
    for pair, sources in _pairs(context).items():
        entry = grouped.setdefault(pair[0], {"pair": pair, "sources": []})
        entry["sources"].extend(sources)
    rows = [_make_row(context, entry["pair"], entry["sources"]) for entry in grouped.values()]
    order = {"urgent": 0, "late": 1, "pending": 2, "covered": 3, "outside_scope": 4}
    rows.sort(key=lambda r: (order.get(r["decision"], 5), r["item_name"] or r["item_code"], r["warehouse"]))
    return {"as_of": str(now_datetime()), "can_manage": context["source_data"]["can_manage"],
        "warehouses": context["base"]["warehouses"], "lists": context["source_data"].get("lists", []),
        "sources": [_public_source(s) for s in context["sources"]], "rows": rows,
        "warnings": ["Les dates de conteneurs sont des départs. Seuls les lots confirmés, rapprochés et datés de disponibilité au magasin alimentent le calcul.",
            "Les commandes clients retenues sont datées depuis le 01/01/2026 ; leur demande datée est rapprochée de l'historique sans double comptage.",
            "Le dépannage local couvre le manque maximal jusqu'au dernier import daté, y compris avant chaque arrivage. Ce besoin est distinct du besoin d'achat global.",
            "Stock et simulation cumulés sur tous les entrepôts actifs de la société, hors défectueux. Engagements, consommation et seuils suivis sont cumulés sur ce même périmètre.",
            "Un seul besoin par article, même pour plusieurs destinations. Les stocks sont considérés mobilisables entre entrepôts ; leur acheminement reste à organiser si nécessaire.",
            "Une destination d'import absente reste à confirmer. Les transformations proposées ne créent aucun stock dans la simulation.",
            "Les scénarios ne créent ni commande, ni réservation, ni mouvement de stock."]}


def _variant_effects(context, row):
    """Capacités isolées à l'horizon, avec un seul achat local simulé.

    Tous les autres composants suivent leur demande et leurs réceptions datées.
    L'achat local n'est jamais recopié dans plusieurs stocks ni plusieurs plans.
    """
    plan = row["plan"]
    if plan["state"] != "calculated" or not plan.get("last_import_date"):
        return []
    code = row["item_code"]
    bundles = [b for b in context["base"]["bundles"]
               if any(c["item_code"] == code and c["required_qty"] > 0 for c in b["components"])]
    horizon = (getdate(plan["last_import_date"]) - getdate(context["today"])).days
    needed = {c["item_code"] for b in bundles for c in b["components"] if c["required_qty"] > 0}
    available = {}
    for component in needed:
        totals = _stock_totals(context, component)
        receipts = deepcopy(totals["receipts"])
        for receipt in receipts:
            if receipt.get("kind") == "import" and receipt.get("date") and getdate(receipt["date"]) >= getdate(context["today"]):
                receipt["date"] = str(getdate(receipt["date"]) + timedelta(days=context["delay"]))
        forecast = P.projection(totals["qty"], totals["avg_daily"], totals["commitments"], receipts,
            context["today"], horizon, totals["protected_qty"])
        available[component] = forecast["end"]
    with_local = dict(available)
    if context["local_lead"] is None or context["local_lead"] <= horizon:
        with_local[code] = with_local.get(code, 0) + flt(plan.get("local_qty"))
    valid = {c for c, item in context["physical"].items() if not item.disabled}
    nested = {b["item_code"] for b in context["base"]["bundles"]}
    result = []
    for bundle in bundles:
        before = P.bundle_capacity(bundle["components"], available, valid, nested)
        after = P.bundle_capacity(bundle["components"], with_local, valid, nested)
        result.append({"item_code": bundle["item_code"], "item_name": bundle["item_name"],
            "variant_of": bundle.get("variant_of"), "before_capacity": before["capacity"],
            "after_capacity": after["capacity"], "date": plan["last_import_date"]})
    return result


@frappe.whitelist()
def get_detail(item_code, warehouse, period_days=90, delay_days=0, local_lead_days=None, alert_days=14):
    P._access()
    if not isinstance(item_code, str) or not isinstance(warehouse, str) or not item_code or not warehouse or len(item_code) > 140 or len(warehouse) > 140:
        frappe.throw(_("Choisissez un article et un entrepôt valides."))
    context = _context(period_days, delay_days, local_lead_days, alert_days)
    pair = (item_code, warehouse)
    pairs = _pairs(context)
    if not pairs.get(pair):
        frappe.throw(_("Cet article et cet entrepôt ne font pas partie du suivi import."))
    own_pairs = [(key, lines) for key, lines in pairs.items() if key[0] == item_code]
    sources = [source for key, lines in own_pairs for source in lines]
    row = _make_row(context, own_pairs[0][0], sources, include_curve=True)
    return {"row": row, "plan": row["plan"], "sources": [_public_source(s) for s in sources],
        "receipts": _stock_totals(context, item_code)["receipts"], "variant_effects": _variant_effects(context, row),
        "warnings": ["Les capacités des variantes sont des simulations isolées à la date du dernier import, avec et sans ce seul achat local. Elles ne s'additionnent pas.",
            "Les dates et quantités doivent être confirmées dans le suivi ; aucune commande locale n'est créée par cette simulation."]}
