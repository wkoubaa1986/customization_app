"""Pilotage stock et achats : lecture du stock réel, puis propositions explicables.

Aucun document métier n'est créé par la lecture. Les ensembles non stockés ne
sont jamais additionnés au stock de leurs composants. Toutes les quantités sont
dans l'unité de stock de l'article ; aucun total multi-unités n'est présenté.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime, nowdate

ROLE = "Pilotage stock achats"
RULE = "Regle Pilotage Stock"
EPS = 0.000001
COMMITMENTS_SINCE = "2026-01-01"
PROTECTIONS = (
    ("production", "reserved_qty_for_production", "Réservé pour la production"),
    ("subcontract", "reserved_qty_for_sub_contract", "Réservé pour la sous-traitance"),
    ("production_plan", "reserved_qty_for_production_plan", "Réservé pour la planification de production"),
)


def _access():
    if frappe.session.user != "Administrator" and ROLE not in frappe.get_roles():
        frappe.throw(_("Ce tableau de bord est réservé aux utilisateurs autorisés du pilotage stock."),
                     frappe.PermissionError)


def remaining_qty(qty, fulfilled, conversion_factor=1, returned=0):
    """Reliquat natif, converti une seule fois en unité de stock."""
    return flt(max(flt(qty) - flt(fulfilled) - flt(returned), 0) * (flt(conversion_factor) or 1), 6)


def _round_qty(qty, whole=False):
    return float(math.ceil(max(qty, 0) - EPS)) if whole else flt(max(qty, 0), 6)


def protected_quantities(bin_row):
    return {key: max(flt(bin_row.get(field)), 0) for key, field, _ in PROTECTIONS}


def resolve_image(item, items):
    """Photo réelle de l'article, sinon celle de son modèle explicite ; jamais devinée."""
    if item.get("image"):
        return {"image": item["image"], "image_source": "article", "image_source_item": item["item_code"]}
    model_code = item.get("variant_of")
    model = items.get(model_code, {}) if model_code else {}
    if model.get("image"):
        return {"image": model["image"], "image_source": "modele", "image_source_item": model_code}
    return {"image": None, "image_source": None, "image_source_item": None}


def bundle_variant_metadata(item, items, attribute_rows):
    """Métadonnées natives de variante, indépendantes du stock et des capacités.

    Le préfixe d'un code ne définit jamais une famille de modèles. Un parent
    stocké peut être un modèle valide : son stock reste traité séparément.
    """
    model_code = item.get("variant_of") or None
    parent = items.get(model_code, {}) if model_code else {}
    attributes = [{"attribute": row["attribute"], "value": row.get("attribute_value")}
                  for row in sorted(attribute_rows, key=lambda row: cint(row.get("idx")))
                  if row.get("parent") == item["item_code"] and row.get("attribute")]
    model = None
    if (parent and parent.get("has_variants") and not parent.get("disabled")
            and parent.get("item_code") != item["item_code"]):
        model = {"item_code": parent["item_code"], "item_name": parent.get("item_name") or parent["item_code"],
                 "item_group": parent.get("item_group"), **resolve_image(parent, items)}
    return {"variant_of": model_code, "variant_attributes": attributes, "model": model}


def apply_assignment(row, category, default_warehouse, has_rule=False, has_target=False):
    """Le Hall se réapprovisionne uniquement selon son assortiment explicite.

    Les quantités et la consommation hors assortiment restent dans la matrice.
    Une commande ponctuelle hors affectation appelle un contrôle, pas un nouveau
    seuil implicite ni un achat récurrent.
    """
    sources = []
    if default_warehouse == row["warehouse"]:
        sources.append("sortie_principale")
    if has_rule:
        sources.append("regle_pilotage")
    if has_target:
        sources.append("stock_cible")
    labels = {"sortie_principale": "Sortie principale", "regle_pilotage": "Règle de pilotage", "stock_cible": "Stock cible"}
    eligible = category != "Hall" or bool(sources)
    row.update(recommendation_eligible=eligible, assignment_sources=sources,
               assignment_label=" · ".join(labels[s] for s in sources) if sources else
               ("Hors assortiment Hall" if category == "Hall" else "Stock ou activité observés"))
    if eligible:
        return row
    row["suggested_purchase_qty"], row["order_by"] = 0, None
    row["reasons"].append("Hors assortiment Hall : aucune sortie principale, règle de pilotage ou cible Hall. Les soldes restent visibles sans recommandation de réassort.")
    if row["disabled"] or row["qty"] < -EPS or row["reserved_qty"] > EPS:
        row["status"] = "a_verifier"
        row["status_label"] = ("Article désactivé hors assortiment Hall" if row["disabled"] else
                               "Stock négatif hors assortiment Hall" if row["qty"] < -EPS else "Demande hors assortiment Hall")
        row["action"] = {"kind": "none", "label": "Hors assortiment Hall", "qty": 0, "source": None,
                         "detail": "Vérifier le besoin ponctuel et l'entrepôt de sortie avant de décider d'un transfert ou d'une affectation permanente."}
    else:
        row["status"], row["status_label"] = "ok", "Hors assortiment Hall"
        row["action"] = {"kind": "none", "label": "Hors assortiment Hall", "qty": 0, "source": None,
                         "detail": "Stock conservé dans la matrice ; aucun réassort Hall proposé."}
    return row


def expected_item(category, default_warehouse, warehouse, has_rule, has_target, minimum, target, avg_daily, commitments):
    """Au Hall, l'affectation explicite suffit même sans historique ni Bin."""
    hall_assignment = category == "Hall" and (default_warehouse == warehouse or has_rule or has_target)
    return bool(hall_assignment or has_rule or minimum > 0 or target > 0 or avg_daily > EPS or commitments)


def projection(qty, avg_daily, commitments, receipts, today, days, protected=0):
    """Projection datée et prudente, sans double compter cadence et commandes.

    Demande cumulée = max(cadence * jours, engagements clients dus cumulés).
    Le disponible immédiat protège séparément TOUS les engagements ouverts.
    Les réservations de production non datées sont protégées à J0. Les PO en
    retard ou sans date ne sont jamais présumées réceptionnées.
    """
    today = getdate(today)
    days = max(0, min(cint(days), 1460))
    due = defaultdict(float)
    arrivals = defaultdict(float)
    reserved = flt(protected)
    for c in commitments:
        q = max(flt(c.get("qty")), 0)
        reserved += q
        date = getdate(c.get("date") or today)
        due[max((date - today).days, 0)] += q
    for r in receipts:
        if not r.get("date"):
            continue
        delta = (getdate(r["date"]) - today).days
        if 0 <= delta <= days:
            arrivals[delta] += max(flt(r.get("qty")), 0)
    cumulative_due, cumulative_in = 0.0, 0.0
    first_negative = None
    lowest = float("inf")
    values = []
    for day in range(days + 1):
        cumulative_due += due[day]
        cumulative_in += arrivals[day]
        demand = max(flt(avg_daily) * day, cumulative_due)
        value = flt(qty) - flt(protected) + cumulative_in - demand
        values.append(flt(value, 6))
        lowest = min(lowest, value)
        if value < -EPS and first_negative is None:
            first_negative = day
    return {"end": values[-1], "minimum": flt(lowest, 6), "first_negative": first_negative,
            "values": values, "reserved": flt(reserved, 6)}


def calculate_row(item, warehouse, qty, avg_daily, commitments, receipts, rule, today,
                  protected=0, legacy_minimum=0, legacy_target=0, expected=True, category="", auto_days=0):
    """Calcul métier pur : chaque seuil/échéance affiché a une source identifiable."""
    today = getdate(today)
    rule = rule or {}
    minimum = flt(rule.get("minimum_qty", legacy_minimum))
    target = flt(rule.get("target_qty", legacy_target))
    safety = flt(rule.get("safety_qty"))
    lead = cint(rule.get("lead_time_days")) or None
    horizon = min((lead or 0) + (cint(rule.get("coverage_days")) or 30), 1460)
    reserved = flt(sum(flt(c["qty"]) for c in commitments) + protected, 6)
    available = flt(qty - reserved, 6)
    coverage = flt(max(available, 0) / avg_daily, 1) if avg_daily > EPS else None
    historical_days = cint(auto_days) if not rule and minimum <= 0 and target <= 0 and avg_daily > EPS else 0
    historical_minimum = _round_qty(avg_daily * historical_days, item.get("whole")) if historical_days else None
    incoming = sum(flt(r["qty"]) for r in receipts)
    late = sum(flt(r["qty"]) for r in receipts if r.get("date") and getdate(r["date"]) < today)
    on_time = sum(flt(r["qty"]) for r in receipts if lead and r.get("date")
                  and today <= getdate(r["date"]) <= today + timedelta(days=lead))
    forecast = projection(qty, avg_daily, commitments, receipts, today, horizon, protected)
    lead_projection = forecast["values"][lead] if lead is not None else available
    shortage = _round_qty(max(minimum, safety) - available, item.get("whole"))
    reasons = []
    status, label = "ok", "Normal"
    if qty < -EPS:
        status, label = "a_verifier", "Stock négatif à vérifier"
        reasons.append("Le stock physique est négatif : vérifier les mouvements et le comptage.")
    elif expected and qty <= EPS:
        status, label = "rupture", "Rupture physique"
        reasons.append("Stock physique nul pour un article suivi, consommé récemment ou demandé.")
    elif expected and available <= EPS:
        status, label = "critique", "Stock entièrement engagé" if available >= -EPS else "Engagements supérieurs au stock"
        reasons.append("Le stock physique existe, mais les engagements ne laissent aucune quantité libre.")
    elif available < max(minimum, safety) - EPS or (lead and lead_projection < safety - EPS):
        status, label = "critique", "Stock critique"
        reasons.append("Le disponible ou la projection au délai fournisseur passe sous le niveau de protection.")
    elif lead and forecast["minimum"] < safety - EPS:
        status, label = "a_anticiper", "À anticiper"
        reasons.append("Le stock projeté passe sous la sécurité sur le délai fournisseur et la couverture cible.")
    elif historical_days:
        status, label = ("critique", "Critique selon historique") if available < historical_minimum - EPS else ("ok", "Couverture historique suffisante")
    elif not rule or not lead:
        status, label = "a_regler", "Paramètres à compléter"
    if not lead:
        reasons.append("Délai fournisseur inconnu : aucune date limite d'achat n'est calculée.")
    if not rule:
        reasons.append("Aucun réglage de prévention enregistré ici pour cet article dans cet entrepôt. Ce réglage précise le minimum à conserver, la quantité cible et le délai d’approvisionnement. Les seuils ou cibles déjà renseignés ailleurs restent utilisés.")
    if historical_days:
        reasons.append(f"Seuil indicatif calculé sur les sorties nettes moyennes : {avg_daily:g} par jour × {historical_days} jours = {historical_minimum:g} {item.get('stock_uom') or ''}, arrondi à l'unité de stock si nécessaire. Horizon de prévention, pas délai fournisseur. Aucune règle enregistrée automatiquement.")
    if not expected and qty <= EPS:
        status, label = "a_regler", "Assortiment à confirmer"
        reasons.append("Aucune consommation récente ni besoin confirmé dans cet entrepôt. Confirmer si cet article doit y être gardé en stock, puis définir un minimum si nécessaire.")
    if avg_daily <= EPS:
        reasons.append("Aucune consommation nette sur la période ; couverture en jours non calculable.")
    if late > EPS:
        reasons.append("Les réceptions en retard sont exclues de la projection jusqu'à replanification.")
    if any(not c.get("date") or getdate(c["date"]) < today for c in commitments):
        reasons.append("Des engagements sans date ou en retard sont protégés immédiatement.")
    if any(not r.get("date") for r in receipts):
        reasons.append("Des achats sans date sont affichés, mais exclus des réceptions projetées.")
    if protected > EPS:
        reasons.append("Des réservations de production / sous-traitance non datées sont protégées.")
    shortage = max(shortage, _round_qty(-available, item.get("whole")),
                   _round_qty((historical_minimum or 0) - available, item.get("whole")))
    needs = status in ("rupture", "critique", "a_anticiper")
    # Quantité d'achat NETTE des commandes fermes déjà ouvertes, même en retard.
    # Une livraison tardive ne résout pas une rupture datée, mais racheter le même
    # besoin créerait un doublon : dans ce cas on propose de relancer/replanifier.
    without_receipts = projection(qty, avg_daily, commitments, [], today, horizon, protected)
    planning_target = historical_minimum if historical_days else target
    gross_need = planning_target - without_receipts["end"] if lead else planning_target - available
    if lead:
        gross_need = max(gross_need, safety - without_receipts["minimum"], 0)
        shortage = max(shortage, _round_qty(safety - forecast["minimum"], item.get("whole")))
    wanted = max(gross_need - incoming, 0) if needs and (lead or planning_target > 0) else 0
    wanted = _round_qty(wanted, item.get("whole"))
    order_by = None
    if lead:
        crossing = next((d for d, v in enumerate(forecast["values"]) if v < max(minimum, safety) - EPS), None)
        if crossing is not None:
            order_by = str(today + timedelta(days=crossing - lead))
    kind = "purchase" if wanted > EPS else ("configure" if not rule or not lead else "none")
    action = {"kind": kind, "label": "Préparer l'achat" if kind == "purchase" else
              ("Régler les seuils et délais" if kind == "configure" else "Aucune action"),
              "qty": wanted, "source": None,
              "detail": "Proposition à valider ; aucun achat créé." if kind == "purchase" else ""}
    if not lead and wanted:
        action["detail"] = "Déficit par rapport à la cible ; compléter le délai avant de planifier l'achat."
        if historical_days:
            action["detail"] = f"Besoin indicatif pour couvrir {historical_days} jours de sorties historiques, net des achats ouverts. Vérifier la demande et renseigner le délai avant de planifier l'achat."
    if needs and wanted <= EPS and incoming > EPS:
        action = {"kind": "check", "label": "Relancer / replanifier l'achat", "qty": flt(incoming, 6),
                  "source": None, "detail": "Des commandes fournisseur couvrent le besoin net ; vérifier leur date avant tout nouvel achat."}
    if qty < -EPS or category == "Articles défectueux" or item.get("disabled"):
        status, label = "a_verifier", "À vérifier"
        wanted, order_by = 0, None
        reasons.append("Stock non proposé à l'approvisionnement ou à la vente avant vérification.")
        action = {"kind": "check", "label": "Vérifier le stock", "qty": 0, "source": None, "detail": ""}
    return {"item_code": item["item_code"], "item_name": item.get("item_name"),
            "item_group": item.get("item_group"), "uom": item.get("stock_uom"), "warehouse": warehouse,
            "qty": flt(qty, 6), "reserved_qty": reserved, "available_qty": available,
            "avg_daily": flt(avg_daily, 6), "coverage_days": coverage, "lead_time_days": lead,
            "minimum_qty": minimum, "target_qty": target, "safety_qty": safety,
            "historical_threshold_qty": historical_minimum, "historical_alert_days": historical_days or None,
            "incoming_qty": flt(incoming, 6), "incoming_on_time_qty": flt(on_time, 6),
            "late_incoming_qty": flt(late, 6), "projected_qty": forecast["end"],
            "shortage_qty": shortage, "suggested_purchase_qty": wanted, "order_by": order_by,
            "status": status, "status_label": label, "reasons": reasons, "action": action,
            "rule_name": rule.get("name"), "rule_modified": str(rule["modified"]) if rule.get("modified") else None,
            "rule_coverage_days": cint(rule.get("coverage_days")) or 30,
            "default_warehouse": item.get("default_warehouse"), "zones": item.get("zones") or "",
            "forecast_horizon_days": horizon, "disabled": bool(item.get("disabled")),
            "is_template": bool(item.get("has_variants")),
            "image": item.get("display_image"), "image_source": item.get("image_source"),
            "image_source_item": item.get("image_source_item")}


def bundle_capacity(components, available, valid_codes, nested_codes=()):
    """Capacité théorique d'un seul ensemble ; jamais additionnable entre ensembles."""
    issues, ratios = [], []
    requirements = defaultdict(float)
    for c in components:
        code = c["item_code"]
        # Un échange comporte des reprises négatives. Elles ne sont pas reçues
        # et n'augmentent jamais la capacité ; seules les pièces sortantes comptent.
        if flt(c.get("required_qty")) > 0:
            requirements[code] += flt(c.get("required_qty"))
        if c.get("disabled"):
            issues.append(f"{code} : composant désactivé")
        elif code in nested_codes:
            issues.append(f"{code} : ensemble imbriqué à vérifier")
        elif code not in valid_codes:
            issues.append(f"{code} : composant absent ou non stocké")
        if flt(c.get("required_qty")) == 0:
            issues.append(f"{code} : quantité de composition invalide")
        if c.get("invalid_uom"):
            issues.append(f"{code} : conversion d'unité manquante")
    if not components:
        issues.append("Composition vide")
    elif not requirements:
        issues.append("Aucun composant sortant dans cette composition")
    if issues:
        return {"capacity": None, "status": "a_verifier", "issues": issues, "limiting_components": []}
    for code, required in requirements.items():
        ratios.append((code, max(flt(available.get(code)), 0) / required))
    capacity = max(int(math.floor(min(v for _, v in ratios) + EPS)), 0)
    limiting = [c for c, v in ratios if math.floor(v + EPS) == capacity]
    return {"capacity": capacity, "status": "rupture" if capacity == 0 else "ok", "issues": [],
            "limiting_components": limiting}


def _commitments(company, physical_codes, defaults, whs):
    """Reliquats SO/packed natifs : ne jamais ajouter SRE ou Bin.reserved_qty."""
    dont_reserve = cint(frappe.db.get_single_value("Selling Settings", "dont_reserve_sales_order_qty_on_sales_return"))
    lines = frappe.db.sql("""select s.name, s.transaction_date as order_date, si.name as detail, si.item_code, si.warehouse,
        si.qty, si.stock_qty, si.uom, si.delivered_qty, si.returned_qty, si.delivery_date as date
        from `tabSales Order Item` si join `tabSales Order` s on s.name=si.parent
        where s.company=%s and s.docstatus=1 and s.status not in ('Closed','On Hold','Cancelled')
          and ifnull(si.delivered_by_supplier,0)=0 and si.qty>si.delivered_qty""", company, as_dict=True)
    by_detail = {r.detail: r for r in lines}
    out, missing, expected_returns = defaultdict(list), [], []
    def add(code, warehouse, qty, date, name, detail, **context):
        if code not in physical_codes or qty <= EPS:
            return
        wh = warehouse or defaults.get(code)
        if wh in whs:
            out[(code, wh)].append({"qty": qty, "date": str(date) if date else None, "name": name, "detail": detail, **context})
        else:
            missing.append({"item_code": code, "warehouse": wh, "order_date": context.get("order_date"),
                            "detail": f"Commande {name} : entrepôt absent du périmètre."})
    for r in lines:
        add(r.item_code, r.warehouse, remaining_qty(r.qty, r.delivered_qty, flt(r.stock_qty) / flt(r.qty) if flt(r.qty) else 1,
            r.returned_qty if dont_reserve else 0), r.date, r.name, r.detail,
            kind="sales_order", source_detail=r.detail, order_date=str(r.order_date) if r.order_date else None)
    packed = frappe.db.sql("""select p.name,p.item_code,p.warehouse,p.qty,p.parent_detail_docname,p.parent,p.parent_item
        from `tabPacked Item` p join `tabSales Order` s on s.name=p.parent
        where p.parenttype='Sales Order' and s.company=%(company)s and s.docstatus=1
          and s.status not in ('Closed','On Hold','Cancelled') and p.item_code!=p.parent_item
          and p.item_code in %(codes)s""", {"company": company, "codes": tuple(physical_codes) or ("",)}, as_dict=True)
    for p in packed:
        r = by_detail.get(p.parent_detail_docname)
        if r and flt(r.qty) > 0:
            ratio = remaining_qty(r.qty, r.delivered_qty, 1, r.returned_qty if dont_reserve else 0) / flt(r.qty)
            if flt(p.qty) < 0 and ratio > EPS and p.item_code in physical_codes:
                expected_returns.append({"item_code": p.item_code, "warehouse": p.warehouse or defaults.get(p.item_code),
                    "qty": flt(-flt(p.qty) * ratio, 6), "name": r.name, "date": str(r.date) if r.date else None,
                    "order_date": str(r.order_date) if r.order_date else None,
                    "detail": f"Commande {r.name} : {-flt(p.qty) * ratio:g} en reprise d'échange attendue, exclus du disponible jusqu'au BL retour."})
            add(p.item_code, p.warehouse, flt(p.qty) * ratio, r.date, r.name, r.detail,
                kind="bundle_component", source_detail=p.name, parent_item=p.parent_item,
                order_date=str(r.order_date) if r.order_date else None,
                parent_remaining_qty=remaining_qty(r.qty, r.delivered_qty, 1, r.returned_qty if dont_reserve else 0),
                parent_uom=r.uom)
    return out, missing, expected_returns


def split_commitment_period(commitments, expected_returns, since=COMMITMENTS_SINCE):
    """La date de commande, pas l'échéance, définit le périmètre du pilotage."""
    cutoff = getdate(since)
    recent, excluded = defaultdict(list), defaultdict(list)
    recent_returns, excluded_returns = [], []
    def in_period(line):
        return bool(line.get("order_date") and getdate(line["order_date"]) >= cutoff)
    for pair, lines in commitments.items():
        for line in lines:
            (recent if in_period(line) else excluded)[pair].append(line)
    for line in expected_returns:
        (recent_returns if in_period(line) else excluded_returns).append(line)
    return recent, excluded, recent_returns, excluded_returns


def _pending_deliveries(company, physical, whs, commitments, since=None):
    """BL magasin : seule la part non couverte par leurs lignes SO est engagée.

    Grouper plusieurs BL du même reliquat avant déduction évite qu'ils utilisent
    chacun la totalité de la même commande comme couverture.
    """
    from customization_app.sorties_magasin import EN_ATTENTE, CHAMP_FLAG
    filters = {"company": company, "docstatus": 0, "workflow_state": EN_ATTENTE, CHAMP_FLAG: 1, "is_return": 0}
    if since:
        filters["posting_date"] = [">=", since]
    names = frappe.get_all("Delivery Note", filters=filters, pluck="name")
    if not names:
        return 0, []
    direct = frappe.get_all("Delivery Note Item", filters={"parent": ["in", names]},
        fields=["name", "parent", "item_code", "stock_qty", "warehouse", "so_detail", "against_sales_order"])
    if since:
        # Un BL récent d'une ancienne commande ne doit pas réintroduire son
        # engagement comme « supplément non couvert » après filtrage des SO.
        dates = {row.name: row.order_date for row in frappe.db.sql("""
            select d.name,s.transaction_date as order_date from `tabDelivery Note Item` d
            left join `tabSales Order Item` i on i.name=d.so_detail
            left join `tabSales Order` s on s.name=coalesce(nullif(d.against_sales_order,''),i.parent)
            where d.parent in %(names)s""", {"names": tuple(names)}, as_dict=True)}
        direct = [line for line in direct if not (line.so_detail or line.against_sales_order)
                  or (dates.get(line.name) and getdate(dates[line.name]) >= getdate(since))]
    by_detail = {r.name: r for r in direct}
    grouped = defaultdict(lambda: {"qty": 0.0, "documents": set()})
    def add(line, code, warehouse, qty):
        if code not in physical or warehouse not in whs or flt(qty) <= 0:
            return
        key = (line.so_detail or "BL:" + line.name, code, warehouse)
        grouped[key]["qty"] += flt(qty)
        grouped[key]["documents"].add(line.parent)
    for line in direct:
        add(line, line.item_code, line.warehouse, line.stock_qty)
    for line in frappe.get_all("Packed Item", filters={"parenttype": "Delivery Note", "parent": ["in", names]},
        fields=["parent_detail_docname", "item_code", "warehouse", "qty"]):
        parent = by_detail.get(line.parent_detail_docname)
        if parent:
            add(parent, line.item_code, line.warehouse, line.qty)
    issues = []
    for (detail, code, warehouse), demand in grouped.items():
        covered = sum(flt(c["qty"]) for c in commitments.get((code, warehouse), []) if c.get("detail") == detail)
        extra = max(demand["qty"] - covered, 0)
        if extra <= EPS:
            continue
        documents = ", ".join(sorted(demand["documents"]))
        commitments[(code, warehouse)].append({"qty": extra, "date": nowdate(), "name": documents, "detail": None,
            "kind": "delivery_note_extra", "group_key": detail,
            "references": [{"doctype": "Delivery Note", "name": name} for name in sorted(demand["documents"])],
            "requested_qty": flt(demand["qty"], 6), "covered_qty": flt(covered, 6)})
        issues.append({"item_code": code, "warehouse": warehouse,
            "detail": f"BL {documents} : {extra:g} supplémentaires non couverts par une commande ouverte ; protégés dans le disponible."})
    return len(names), issues


def commitment_breakdown(item, warehouse, bin_row, commitments, expected_returns, today, as_of):
    """Présentation fidèle des sources, sans attribuer un agrégat à un document."""
    today = getdate(today)
    totals = {"sales_orders": 0.0, "delivery_notes_uncovered": 0.0, **protected_quantities(bin_row)}
    lines = []
    for index, c in enumerate(commitments):
        qty = flt(c["qty"])
        if qty <= 0:
            continue
        if c.get("kind") == "delivery_note_extra":
            totals["delivery_notes_uncovered"] += qty
            lines.append({"key": f"pending:{c.get('group_key') or index}",
                "nature": "BL en attente non couverts", "doctype": None, "name": None,
                "references": c.get("references") or [], "qty": qty, "date": None, "overdue": False,
                "is_aggregate": True,
                "detail": f"Groupe de BL : {flt(c.get('requested_qty')):g} demandés, {flt(c.get('covered_qty')):g} déjà couverts par la commande, {qty:g} supplémentaires protégés immédiatement. La quantité supplémentaire n'est pas ventilée arbitrairement entre les BL."})
            continue
        totals["sales_orders"] += qty
        component = c.get("kind") == "bundle_component"
        date = str(c["date"]) if c.get("date") else None
        detail = "Reliquat de la ligne de commande en unité de stock."
        if component:
            detail = (f"Composant de {c.get('parent_item') or 'l’ensemble'} ; reliquat du parent "
                      f"{flt(c.get('parent_remaining_qty')):g} {c.get('parent_uom') or ''}. "
                      "La quantité engagée affichée est celle du composant.")
        lines.append({"key": f"Sales Order:{c['name']}:{c.get('source_detail') or c.get('detail') or index}",
            "nature": "Composant d'ensemble" if component else "Commande client", "doctype": "Sales Order", "name": c["name"],
            "references": [{"doctype": "Sales Order", "name": c["name"]}], "qty": qty, "date": date,
            "order_date": c.get("order_date"),
            "overdue": bool(date and getdate(date) < today), "is_aggregate": False, "detail": detail})
    for key, field, label in PROTECTIONS:
        qty = totals[key]
        if qty <= 0:
            continue
        lines.append({"key": f"protection:{key}", "nature": label, "doctype": None, "name": None,
            "references": [], "qty": qty, "date": None, "overdue": False, "is_aggregate": True,
            "detail": "Réservation agrégée enregistrée pour cet article et cet entrepôt ; aucun document précis n'est attribué à cette quantité.",
            "source_field": field})
    lines.sort(key=lambda line: (line["date"] or "9999-12-31", line["name"] or "", line["key"]))
    reserved = flt(sum(flt(c["qty"]) for c in commitments) + sum(protected_quantities(bin_row).values()), 6)
    # Garder les précisions des sources dans les lignes permet leur somme exacte
    # au niveau d'arrondi métier, comme calculate_row (6 décimales).
    physical = flt(bin_row.get("actual_qty"), 6)
    returns = [{"doctype": "Sales Order", "name": r["name"], "qty": flt(r["qty"], 6),
                "date": str(r["date"]) if r.get("date") else None, "detail": r["detail"]}
               for r in expected_returns if r["warehouse"] == warehouse and r["item_code"] == item["item_code"]]
    warnings = ["Les BL déjà couverts par une commande ne sont pas ajoutés une deuxième fois."]
    if any(line["overdue"] for line in lines):
        warnings.append("Les échéances passées correspondent à des commandes encore ouvertes ; vérifier leurs reliquats dans les documents.")
    if returns:
        warnings.append("Les reprises d'échange restent exclues du disponible jusqu'à leur réception réelle ; elles ne réduisent pas l'engagement sortant.")
    return {"item_code": item["item_code"], "item_name": item.get("item_name"), "uom": item.get("stock_uom"),
        "warehouse": warehouse, "qty": physical, "reserved_qty": reserved, "available_qty": flt(physical - reserved, 6),
        "as_of": str(as_of), "lines": lines, "totals": {key: flt(qty, 6) for key, qty in totals.items()},
        "pending_returns": returns, "warnings": warnings}


@frappe.whitelist()
def get_commitments(item_code, warehouse):
    """Détail en lecture seule du nombre « Engagé », sous les droits du dashboard."""
    _access()
    if any(not isinstance(value, str) or not value.strip() or len(value) > 140 for value in (item_code, warehouse)):
        frappe.throw(_("Indiquez un code article et un entrepôt exacts."))
    item_code, warehouse = item_code.strip(), warehouse.strip()
    item = frappe.db.get_value("Item", item_code,
        ["name as item_code", "item_name", "stock_uom", "is_stock_item", "disabled", "variant_of", "image"], as_dict=True)
    if not item:
        frappe.throw(_("Article introuvable : {0}").format(item_code), frappe.DoesNotExistError)
    if not item.is_stock_item or frappe.db.exists("Product Bundle", {"new_item_code": item_code, "disabled": 0}):
        frappe.throw(_("Le détail des engagements concerne les articles suivis physiquement en stock."))
    from customization_app.stock_entrepots import _societe, _verifier_entrepot, categorie
    _verifier_entrepot(warehouse)
    if categorie(warehouse) == "Articles défectueux":
        frappe.throw(_("Cet entrepôt est exclu du stock utilisable du tableau de bord."))
    company = _societe()
    default = frappe.db.get_value("Item Default", {"parent": item_code, "parenttype": "Item", "company": company}, "default_warehouse")
    commitments, unallocated, returns = _commitments(company, {item_code}, {item_code: default}, {warehouse})
    commitments, excluded, returns, excluded_returns = split_commitment_period(commitments, returns)
    _pending_deliveries(company, {item_code}, {warehouse}, commitments, since=COMMITMENTS_SINCE)
    bin_row = frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse},
        ["actual_qty", *[field for _, field, _ in PROTECTIONS]], as_dict=True) or {}
    result = commitment_breakdown(item, warehouse, bin_row, commitments.get((item_code, warehouse), []),
                                  returns, nowdate(), now_datetime())
    older = commitment_breakdown(item, warehouse, {}, excluded.get((item_code, warehouse), []),
                                 excluded_returns, nowdate(), now_datetime())
    result.update(commitments_since=COMMITMENTS_SINCE, excluded_lines=older["lines"],
                  excluded_qty=older["reserved_qty"], excluded_pending_returns=older["pending_returns"])
    result["warnings"].append("Périmètre du pilotage : commandes datées depuis le 01/01/2026 et quantités restant à livrer. Un BL validé partiel ne supprime que la quantité déjà livrée. Les commandes antérieures ne sont ni annulées ni modifiées dans ERPNext.")
    models = {}
    if item.variant_of:
        model = frappe.db.get_value("Item", item.variant_of, ["name as item_code", "image"], as_dict=True)
        if model:
            models[item.variant_of] = model
    result.update(resolve_image(item, models))
    return result


def _purchases(company, physical_codes, whs):
    out, by_pair = [], defaultdict(list)
    rows = frappe.db.sql("""select p.name,p.supplier,i.name as purchase_order_item,i.item_code,i.item_name,i.warehouse,i.qty,
        i.received_qty,i.conversion_factor,i.schedule_date as date
        from `tabPurchase Order Item` i join `tabPurchase Order` p on p.name=i.parent
        where p.company=%s and p.docstatus=1 and p.status not in ('Closed','Delivered','Cancelled')
          and ifnull(i.delivered_by_supplier,0)=0 and i.qty>i.received_qty""", company, as_dict=True)
    today = getdate(nowdate())
    for r in rows:
        if r.item_code not in physical_codes or r.warehouse not in whs:
            continue
        q = remaining_qty(r.qty, r.received_qty, r.conversion_factor)
        if q <= EPS:
            continue
        line = {"name": r.name, "supplier": r.supplier, "item_code": r.item_code, "item_name": r.item_name,
                "purchase_order_item": r.purchase_order_item,
                "warehouse": r.warehouse, "qty": q, "date": str(r.date) if r.date else None,
                "overdue": bool(r.date and getdate(r.date) < today)}
        out.append(line)
        by_pair[(r.item_code, r.warehouse)].append(line)
    return out, by_pair


def _consumption(company, period):
    # SLE contient déjà les composants livrés des bundles. Une facture liée à un BL
    # n'a pas de seconde sortie SLE : ne pas lire les lignes commerciales en plus.
    return {(r.item_code, r.warehouse): max(flt(r.qty), 0) / period for r in frappe.db.sql("""
        select l.item_code,l.warehouse,sum(case
          when l.voucher_type in ('Delivery Note','Sales Invoice','POS Invoice') then -l.actual_qty
          when l.voucher_type='Stock Entry' and e.purpose in ('Repack','Manufacture','Material Issue')
               and l.actual_qty<0 then -l.actual_qty else 0 end) as qty
        from `tabStock Ledger Entry` l
        left join `tabStock Entry` e on l.voucher_type='Stock Entry' and e.name=l.voucher_no and e.docstatus=1
        where l.company=%s and l.is_cancelled=0 and l.posting_date between %s and %s
        group by l.item_code,l.warehouse having qty>0""",
        (company, str(getdate(nowdate()) - timedelta(days=period - 1)), nowdate()), as_dict=True)}


def _check(kind, title, items):
    return {"kind": kind, "title": title, "count": len(items), "items": items}


def family_tree(groups, used_names):
    """Conserver les familles utilisées et leurs parents, dans l'ordre natif."""
    by_name = {group["name"]: group for group in groups}
    keep = set()
    for name in used_names:
        seen = set()
        while name in by_name and name not in seen:
            seen.add(name)
            keep.add(name)
            name = by_name[name].get("parent_item_group")
    result = []
    for name in keep:
        group, depth, seen = by_name[name], 0, {name}
        parent = group.get("parent_item_group")
        while parent in by_name and parent not in seen:
            seen.add(parent)
            depth += 1
            parent = by_name[parent].get("parent_item_group")
        result.append({"name": name, "parent": group.get("parent_item_group"), "depth": depth,
                       "lft": group["lft"], "rgt": group["rgt"]})
    return sorted(result, key=lambda group: (group["lft"], group["name"]))


def _suggest_actions(rows, warehouses, models, items, defaults, magasin):
    from customization_app.stock_entrepots import regle_trajet
    by_pair = {(r["item_code"], r["warehouse"]): r for r in rows}
    categories = {w["name"]: w["category"] for w in warehouses}
    routes = {}
    surplus = {(c, w): max(r["available_qty"] - max(r["minimum_qty"], r["safety_qty"], r["target_qty"], r.get("historical_threshold_qty") or 0), 0)
               for (c, w), r in by_pair.items() if categories[w] != "Articles défectueux" and not r["disabled"]
               and (r["rule_name"] or max(r["minimum_qty"], r["safety_qty"], r["target_qty"], r.get("historical_threshold_qty") or 0) > 0
                    or r.get("recommendation_eligible") is False)}
    # Les propositions restent indépendantes, sans réservation automatique des stocks.
    for row in rows:
        if (row["status"] not in ("rupture", "critique", "a_anticiper") or row["disabled"]
                or not row.get("recommendation_eligible", True)):
            continue
        needed = max(row["shortage_qty"], row["suggested_purchase_qty"], row["target_qty"] - row["available_qty"], 0)
        if needed <= EPS:
            continue
        code, destination = row["item_code"], row["warehouse"]
        candidates = []
        for source in categories:
            if source == destination or surplus.get((code, source), 0) <= EPS:
                continue
            pair = (source, destination)
            if pair not in routes:
                routes[pair] = regle_trajet(source, destination)["permis"]
            if routes[pair]:
                candidates.append((surplus[(code, source)], source))
        if candidates:
            safe, source = max(candidates)
            quantity = min(needed, safe)
            if items[code].get("whole"):
                quantity = math.floor(quantity + EPS)
            if quantity > EPS:
                row["action"] = {"kind": "transfer", "label": "Préparer un transfert", "qty": flt(quantity, 6),
                                 "source": source, "detail": "Surplus après engagements et protection de la source ; vérifier puis valider dans Stock par entrepôt."}
                continue
        for model in models:
            outputs = [l for l in model["obtenus"] if l.item_code == code
                       and (l.warehouse or defaults.get(code) or magasin) == destination]
            output_qty = sum(flt(l.qty) for l in outputs)
            if not output_qty or not model["consommes"]:
                continue
            requirements = defaultdict(float)
            valid = True
            for l in model["consommes"]:
                wh = l.warehouse or defaults.get(l.item_code) or magasin
                if l.item_code not in items or items[l.item_code].get("disabled") or flt(l.qty) <= 0:
                    valid = False
                    break
                requirements[(l.item_code, wh)] += flt(l.qty)
            if not valid:
                continue
            applications = math.floor(min((surplus.get(pair, 0) / q for pair, q in requirements.items()), default=0) + EPS)
            # Applications entières : jamais une fraction cachée d'un composant.
            q = min(math.ceil(needed / output_qty - EPS), applications) * output_qty
            if q > EPS:
                row["action"] = {"kind": "transform", "label": "Préparer une transformation", "qty": flt(q, 6),
                                 "source": model["name"], "detail": "Modèle disponible après protection des composants ; contrôler la simulation avant validation."}
                break


@frappe.whitelist()
def get_dashboard(period_days=90, alert_days=14):
    _access()  # Obligatoirement avant toute lecture de données.
    period = cint(period_days)
    if period not in (30, 90, 180):
        frappe.throw(_("Choisissez une période de 30, 90 ou 180 jours."))
    if str(alert_days) not in ("7", "14", "30", "60"):
        frappe.throw(_("Choisissez un horizon d'alerte de 7, 14, 30 ou 60 jours."))
    auto_days = cint(alert_days)
    from customization_app.stock_entrepots import _societe, entrepots, categorie, magasin, seuils
    company, today = _societe(), nowdate()
    all_warehouses = [{"name": w["name"], "label": w["libelle"], "category": categorie(w["name"])} for w in entrepots()]
    blocked_whs = {w["name"] for w in all_warehouses if w["category"] == "Articles défectueux"}
    warehouses = [w for w in all_warehouses if w["name"] not in blocked_whs]
    whs = {w["name"] for w in warehouses}
    categories = {w["name"]: w["category"] for w in warehouses}
    all_items = frappe.get_all("Item", fields=["name as item_code", "item_name", "item_group", "stock_uom",
        "disabled", "is_stock_item", "has_variants", "variant_of", "image", "custom_emplacement_magasin as zones"])
    item_map = {i.item_code: i for i in all_items}
    images = {code: resolve_image(item, item_map) for code, item in item_map.items()}
    for code, item in item_map.items():
        item.update(display_image=images[code]["image"], image_source=images[code]["image_source"],
                    image_source_item=images[code]["image_source_item"])
    whole = set(frappe.get_all("UOM", filters={"must_be_whole_number": 1}, pluck="name"))
    definitions = frappe.get_all("Product Bundle", filters={"disabled": 0}, fields=["name", "new_item_code"])
    bundle_codes = {d.new_item_code for d in definitions}
    variant_attributes = defaultdict(list)
    if bundle_codes:
        for attribute in frappe.get_all("Item Variant Attribute", filters={"parenttype": "Item", "parentfield": "attributes",
                "parent": ["in", sorted(bundle_codes)]}, fields=["parent", "idx", "attribute", "attribute_value"],
                order_by="parent, idx"):
            variant_attributes[attribute.parent].append(attribute)
    # Le client stocke et transforme certaines bases qui portent has_variants=1.
    # is_stock_item fait foi ; un modèle réellement stocké reste un composant physique.
    physical = {c: i for c, i in item_map.items() if i.is_stock_item and c not in bundle_codes}
    defaults = {r.parent: r.default_warehouse for r in frappe.get_all("Item Default",
        filters={"parenttype": "Item", "company": company}, fields=["parent", "default_warehouse"]) if r.default_warehouse}
    for c, i in physical.items():
        i["whole"], i["default_warehouse"] = i.stock_uom in whole, defaults.get(c)
    bins = {(r.item_code, r.warehouse): r for r in frappe.get_all("Bin", filters={"warehouse": ["in", list(whs)]},
        fields=["item_code", "warehouse", "actual_qty", "reserved_qty_for_production", "reserved_qty_for_sub_contract",
                "reserved_qty_for_production_plan"]) } if whs else {}
    rules = {(r.item_code, r.warehouse): r for r in frappe.get_all(RULE, fields=["name", "modified", "item_code",
        "warehouse", "minimum_qty", "target_qty", "safety_qty", "lead_time_days", "coverage_days"])}
    targets = {(r.item_code, r.warehouse): flt(r.qty) for r in frappe.db.sql("""
        select l.item_code,c.entrepot as warehouse,l.qte_cible as qty from `tabStock Cible Ligne` l
        join `tabStock Cible` c on c.name=l.parent where l.parenttype='Stock Cible'""", as_dict=True)}
    thresholds = seuils()
    consumption = _consumption(company, period)
    commitments, unallocated, expected_returns = _commitments(company, physical, defaults, whs)
    commitments, excluded, expected_returns, excluded_returns = split_commitment_period(commitments, expected_returns)
    unallocated = [line for line in unallocated if line.get("order_date") and getdate(line["order_date"]) >= getdate(COMMITMENTS_SINCE)]
    pending_delivery_count, uncovered_deliveries = _pending_deliveries(company, physical, whs, commitments, since=COMMITMENTS_SINCE)
    purchases, receipts = _purchases(company, physical, whs)
    for p in purchases:
        p["uom"] = physical[p["item_code"]].stock_uom
        p.update(images[p["item_code"]])
    scope = set(rules) | set(targets) | set(consumption) | set(commitments) | set(receipts) | set(excluded)
    scope |= {pair for pair, b in bins.items() if abs(flt(b.actual_qty)) > EPS}
    scope |= {(c, w) for c, w in defaults.items() if c in physical and not physical[c].disabled and w in whs}
    rows = []
    for code, warehouse in sorted(scope):
        if code not in physical or warehouse not in whs:
            continue
        item, b = physical[code], bins.get((code, warehouse), {})
        if item.disabled and not abs(flt(b.get("actual_qty"))) > EPS and (code, warehouse) not in commitments:
            continue
        legacy = thresholds.get(warehouse, {})
        minimum = targets.get((code, warehouse), flt(legacy.get("seuil")))
        target = targets.get((code, warehouse), flt(legacy.get("cible")))
        protection = sum(protected_quantities(b).values())
        expected = expected_item(categories[warehouse], defaults.get(code), warehouse,
                                 (code, warehouse) in rules, (code, warehouse) in targets, minimum, target,
                                 consumption.get((code, warehouse), 0), commitments.get((code, warehouse)))
        rows.append(calculate_row(item, warehouse, flt(b.get("actual_qty")), consumption.get((code, warehouse), 0),
            commitments.get((code, warehouse), []), receipts.get((code, warehouse), []), rules.get((code, warehouse)),
            today, protection, minimum, target, expected=expected, category=categories[warehouse],
            auto_days=auto_days if (code, warehouse) not in rules and (code, warehouse) not in targets
            and not legacy and (categories[warehouse] != "Hall" or defaults.get(code) == warehouse) else 0))
        returns_qty = sum(r["qty"] for r in expected_returns if r["item_code"] == code and r["warehouse"] == warehouse)
        rows[-1]["pending_returns_qty"] = flt(returns_qty, 6)
        rows[-1]["excluded_commitment_qty"] = flt(sum(c["qty"] for c in excluded.get((code, warehouse), [])), 6)
        rows[-1]["excluded_returns_qty"] = flt(sum(r["qty"] for r in excluded_returns if r["item_code"] == code and r["warehouse"] == warehouse), 6)
        rows[-1]["uncovered_delivery_qty"] = flt(sum(c["qty"] for c in commitments.get((code, warehouse), [])
                                                       if c.get("detail") is None), 6)
        if returns_qty > EPS:
            rows[-1]["reasons"].append(f"{returns_qty:g} en reprises d'échange attendues : pas encore reçues, donc exclues du disponible.")
        if rows[-1]["excluded_commitment_qty"] > EPS:
            rows[-1]["reasons"].append(f"{rows[-1]['excluded_commitment_qty']:g} en reliquats antérieurs au 01/01/2026 ou sans date de commande : exclus de l'engagé du pilotage. Les documents et réservations natifs ERPNext restent inchangés.")
        apply_assignment(rows[-1], categories[warehouse], defaults.get(code),
                         (code, warehouse) in rules, (code, warehouse) in targets)
    # Capacité des ensembles : les composants sans ligne de suivi n'ont pas de stock utilisable.
    available = {(r["item_code"], r["warehouse"]): r["available_qty"] for r in rows}
    components = defaultdict(list)
    for c in frappe.get_all("Product Bundle Item", fields=["parent", "item_code", "qty", "uom"]):
        i = item_map.get(c.item_code, {})
        # Règle native update_packed_item_basic_data : PB.qty * parent.stock_qty,
        # avec l'unité STOCK du composant. Le libellé PB.uom n'est pas reconverti.
        components[c.parent].append({"item_code": c.item_code, "item_name": i.get("item_name") or c.item_code,
            "uom": i.get("stock_uom") or c.uom, "required_qty": flt(c.qty),
            "disabled": bool(i.get("disabled")), **images.get(c.item_code, {"image": None, "image_source": None, "image_source_item": None})})
    bundles, composition_issues = [], []
    for d in definitions:
        i = item_map.get(d.new_item_code, {})
        if not i or i.get("disabled"):
            composition_issues.append({"item_code": d.new_item_code, "warehouse": None,
                "detail": "Parent d'ensemble absent du catalogue." if not i else "Parent d'ensemble désactivé."})
            continue
        comp, capacities = components[d.name], []
        for w in warehouses:
            result = bundle_capacity(comp, {c["item_code"]: available.get((c["item_code"], w["name"]), 0)
                                            for c in comp}, physical, bundle_codes)
            if i.get("is_stock_item"):
                result = {"capacity": None, "status": "a_verifier", "issues": ["Parent d'ensemble suivi en stock : corriger la configuration."], "limiting_components": []}
            if w["category"] == "Articles défectueux":
                result = {"capacity": None, "status": "a_verifier", "issues": ["Stock défectueux exclu de la capacité vendable."], "limiting_components": []}
            capacities.append({"warehouse": w["name"], **result})
        problems = sorted({x for v in capacities if categories[v["warehouse"]] != "Articles défectueux" for x in v["issues"]})
        if problems:
            composition_issues.append({"item_code": d.new_item_code, "warehouse": None, "detail": " ; ".join(problems)})
        bundles.append({"item_code": d.new_item_code, "item_name": i.get("item_name") or d.new_item_code,
                        "item_group": i.get("item_group"), "components": comp, "by_warehouse": capacities,
                        **images[d.new_item_code],
                        **bundle_variant_metadata(i, item_map, variant_attributes.get(d.new_item_code, [])),
                        "is_exchange": any(c["required_qty"] < 0 for c in comp),
                        "capacity_label": "Échanges réalisables sous réserve de reprise" if any(c["required_qty"] < 0 for c in comp)
                                          else "Ensembles réalisables"})
    models = []
    model_lines = defaultdict(lambda: {"consommes": [], "obtenus": []})
    for l in frappe.get_all("Modele Transformation Ligne", fields=["parent", "parentfield", "item_code", "qty", "warehouse"]):
        if l.parentfield in ("consommes", "obtenus"):
            model_lines[l.parent][l.parentfield].append(l)
    for name, lines in model_lines.items():
        models.append({"name": name, **lines})
    usages = defaultdict(set)
    for bundle in bundles:
        for component in bundle["components"]:
            if component["required_qty"] > 0:
                usages[component["item_code"]].add(bundle["item_code"])
    for row in rows:
        row["bundle_usage_count"] = len(usages[row["item_code"]])
    _suggest_actions(rows, warehouses, models, physical, defaults, magasin())
    from customization_app.sorties_magasin import CHAMP_VERIF, ECART
    pending = {
        "delivery_notes": pending_delivery_count,
        "transfers": frappe.db.count("Stock Entry", {"company": company, "docstatus": 0, "purpose": "Material Transfer"}),
        "discrepancies": frappe.db.count("Delivery Note", {"company": company, "docstatus": 1, CHAMP_VERIF: ECART}),
    }
    checks = [
        _check("composition", "Compositions d'ensembles à vérifier", composition_issues),
        _check("missing_default", "Articles stockés sans sortie principale", [
            {"item_code": c, "warehouse": None, "detail": "Renseigner la sortie principale dans Zones & sorties d'articles."}
            for c, i in physical.items() if not i.disabled and not defaults.get(c)]),
        _check("missing_zone", "Articles stockés sans emplacement", [
            {"item_code": c, "warehouse": defaults.get(c), "detail": "Aucune zone de rangement renseignée."}
            for c, i in physical.items() if not i.disabled and not i.zones]),
        _check("negative", "Stocks négatifs", [{"item_code": r["item_code"], "warehouse": r["warehouse"],
            "detail": f"Stock physique {r['qty']:g} {r['uom']}."} for r in rows if r["qty"] < -EPS]),
        _check("commitments", "Engagements sans entrepôt exploitable", unallocated),
        _check("expected_returns", "Reprises d'échange attendues, non disponibles", expected_returns),
        _check("hall_unassigned_demand", "Demandes ou écarts Hall hors assortiment", [
            {"item_code": r["item_code"], "warehouse": r["warehouse"],
             "detail": ("Article désactivé. " if r["disabled"] else "") +
                       f"Hors affectation Hall : stock physique {r['qty']:g}, engagements {r['reserved_qty']:g} {r['uom']}. Contrôler la sortie ponctuelle ou l'affectation."}
            for r in rows if not r["recommendation_eligible"] and (r["disabled"] or r["reserved_qty"] > EPS or r["qty"] < -EPS)]),
        _check("uncovered_deliveries", "BL en attente non couverts par une commande", uncovered_deliveries),
        _check("blocked_stock", "Stock défectueux exclu du disponible", [
            {"item_code": b.item_code, "warehouse": b.warehouse, "detail": f"{flt(b.actual_qty):g} en stock défectueux, non utilisable."}
            for b in (frappe.get_all("Bin", filters={"warehouse": ["in", list(blocked_whs)], "actual_qty": ["!=", 0]},
                fields=["item_code", "warehouse", "actual_qty"]) if blocked_whs else [])]),
        _check("missing_rule", "Seuils ou délais à compléter", [{"item_code": r["item_code"], "warehouse": r["warehouse"],
            "detail": "Règle absente ou délai fournisseur inconnu."} for r in rows
            if r["recommendation_eligible"] and (not r["rule_name"] or not r["lead_time_days"])]),
    ]
    rank = {s: n for n, s in enumerate(("rupture", "critique", "a_anticiper", "a_verifier", "a_regler", "ok"))}
    rows.sort(key=lambda r: (rank[r["status"]], r["item_name"] or r["item_code"], r["warehouse"]))
    hall = next((w["name"] for w in warehouses if w["category"] == "Hall"), None)
    hall_rows = [r for r in rows if r["warehouse"] == hall]
    hall_zone_count = cint(frappe.db.sql("""select count(distinct i.name)
        from `tabArticle Zone Magasin` l join `tabZone Magasin` z on z.name=l.zone
        join tabItem i on i.name=l.parent and l.parenttype='Item'
        where i.disabled=0 and i.is_stock_item=1 and (z.name='Hall' or z.espace='Hall')""")[0][0]) if hall else 0
    scope_info = {"hall_warehouse": hall,
        "hall_assigned_count": sum(r["recommendation_eligible"] and not r["disabled"] for r in hall_rows),
        "hall_observed_count": sum(abs(r["qty"]) > EPS or r["avg_daily"] > EPS or r["reserved_qty"] > EPS or r["incoming_qty"] > EPS for r in hall_rows),
        "hall_zone_count": hall_zone_count,
        "hall_outside_count": sum(not r["recommendation_eligible"] for r in hall_rows),
        "definition": "Assortiment Hall = sortie principale Hall, règle de pilotage Hall ou stock cible Hall. Observé = stock non nul, consommation, engagement ou achat ouvert. Une zone Hall est un emplacement, pas une affectation de réassort."}
    return {"meta": {"as_of": str(now_datetime()), "company": company, "period_days": period, "alert_days": auto_days,
        "commitments_since": COMMITMENTS_SINCE,
        "scope_info": scope_info,
        "counts": {"stock_items": sum(not i.disabled for i in physical.values()), "bundles": len(bundles),
                   "non_stock_items": sum(not i.disabled and not i.is_stock_item and not i.has_variants and i.item_code not in bundle_codes for i in all_items),
                   "templates": sum(not i.disabled and bool(i.has_variants) for i in all_items),
                   "stock_templates": sum(not i.disabled and bool(i.has_variants) for i in physical.values())},
        "warnings": ["Disponible du pilotage = physique moins engagements retenus : commandes datées depuis le 01/01/2026 restant à livrer, BL en attente du même périmètre non couverts et protections de production. Les anciennes commandes restent inchangées dans ERPNext.",
                     "Projection datée = physique + réceptions prévues − maximum entre cadence historique et engagements clients retenus dus cumulés − réservations de production.",
                     "Consommation nette des sorties commerciales et des composants réellement consommés en transformation ; transferts internes et inventaires exclus.",
                     "Réceptions à temps : datées entre aujourd'hui et le délai fournisseur. Réceptions en retard ou sans date exclues des projections.",
                     "Capacités d'ensembles et propositions de transfert / transformation indépendantes : les composants ou surplus partagés ne sont pas réservés.",
                     "Les BL en attente protègent seulement la quantité non couverte par une commande ; les transferts brouillons ne sont pas du stock reçu.",
                     "L'achat proposé est net des commandes fournisseur ouvertes ; un retard appelle une relance, pas un achat en double.",
                     "Le Hall reçoit des recommandations uniquement pour ses sorties principales, règles explicites ou stocks cibles ; une zone de rangement ou un mouvement ancien ne suffit pas.",
                     f"Sans seuil explicite, seuil historique indicatif = sorties nettes moyennes × {auto_days} jours. Cet horizon réglable ne représente pas un délai fournisseur. Les règles, cibles et seuils existants restent prioritaires."]},
        "warehouses": warehouses, "groups": sorted({r["item_group"] for r in rows + bundles if r["item_group"]}),
        "group_tree": family_tree(frappe.get_all("Item Group", fields=["name", "parent_item_group", "lft", "rgt"]),
                                  {r["item_group"] for r in rows + bundles if r["item_group"]}),
        "rows": rows, "bundles": bundles, "purchases": purchases, "checks": checks, "pending": pending}


@frappe.whitelist(methods=["POST"])
def save_rule(item_code, warehouse, minimum_qty, target_qty, lead_time_days, safety_qty, coverage_days=30, modified=None):
    _access()
    frappe.has_permission("Item", "write", throw=True)
    item = frappe.get_doc("Item", item_code)
    item.check_permission("write")
    if not item.is_stock_item or item.disabled or frappe.db.exists("Product Bundle", {"new_item_code": item_code, "disabled": 0}):
        frappe.throw(_("Une règle de stock exige un article physique actif, hors ensemble non stocké."))
    from customization_app.stock_entrepots import _verifier_entrepot
    _verifier_entrepot(warehouse)
    name = frappe.db.get_value(RULE, {"item_code": item_code, "warehouse": warehouse}, "name")
    if name:
        doc = frappe.get_doc(RULE, name)
        if not modified or str(doc.modified) != str(modified):
            frappe.throw(_("Cette règle a changé. Actualisez le tableau de bord avant de l'enregistrer."), frappe.TimestampMismatchError)
    else:
        if modified:
            frappe.throw(_("La règle n'existe plus. Actualisez le tableau de bord."), frappe.TimestampMismatchError)
        doc = frappe.get_doc({"doctype": RULE, "item_code": item_code, "warehouse": warehouse})
    try:
        values = {"minimum_qty": float(minimum_qty or 0), "target_qty": float(target_qty or 0),
                  "lead_time_days": float(lead_time_days or 0), "safety_qty": float(safety_qty or 0),
                  "coverage_days": float(coverage_days)}
    except (ValueError, TypeError):
        frappe.throw(_("Les paramètres doivent être des nombres valides."))
    if (any(not math.isfinite(v) or v < 0 for v in values.values())
            or not values["coverage_days"].is_integer() or not values["lead_time_days"].is_integer()
            or not 1 <= values["coverage_days"] <= 730 or values["lead_time_days"] > 730):
        frappe.throw(_("Quantités positives ou nulles ; délai entier de 0 à 730 jours et couverture entière de 1 à 730 jours."))
    if values["target_qty"] < max(values["minimum_qty"], values["safety_qty"]):
        frappe.throw(_("La cible doit couvrir le minimum et la sécurité."))
    doc.update(values)
    doc.save()  # Contrôles natifs, historique et verrou de version ; aucun commit manuel.
    return {"name": doc.name, "modified": str(doc.modified), "item_code": doc.item_code, "warehouse": doc.warehouse, **values}
