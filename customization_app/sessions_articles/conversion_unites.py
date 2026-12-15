"""Conversion exacte des unités d'un article. Calcul pur, sans accès au site."""
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from fractions import Fraction
import json

from . import plan


# Champs exprimés dans l'unité de stock même quand le document est en cartons.
STOCK_QTY = set("""
    stock_qty transfer_qty received_stock_qty actual_qty qty_after_transaction actual_batch_qty
    company_total_stock projected_qty stock_reserved_qty qty_consumed_per_unit current_qty
    quantity_difference available_qty_at_source_warehouse available_qty_at_wip_warehouse
    min_order_qty sample_quantity stock_capacity
""".split())
STOCK_RATE = set("incoming_rate outgoing_rate valuation_rate current_valuation_rate stock_uom_rate basic_rate weight_per_unit".split())
DOC_QTY = set("""
    qty received_qty delivered_qty rejected_qty returned_qty installed_qty packed_qty picked_qty
    transferred_qty ordered_qty produced_qty planned_qty pending_qty work_order_qty production_plan_qty
    subcontracted_qty subcontracted_quantity required_qty consumed_qty requested_qty capacity
""".split())
# Les status_updater ERPNext ne comptent pas tous dans l’unité de la ligne.
STOCK_QTY_BY_TYPE = {
    "Material Request Item": {"ordered_qty", "received_qty"},
    "Quotation Item": {"ordered_qty"},
    "Sales Order Item": {"ordered_qty", "picked_qty", "requested_qty", "produced_qty", "work_order_qty", "production_plan_qty"},
    "Pick List Item": {"picked_qty", "delivered_qty", "transferred_qty"},
    "Delivery Note Item": {"returned_qty"},
    "Purchase Receipt Item": {"returned_qty"},
    "Stock Entry Detail": {"transferred_qty"},
    "Packed Item": DOC_QTY,
}
DOC_RATE = set("""
    rate base_rate net_rate base_net_rate price_list_rate base_price_list_rate rate_with_margin
    base_rate_with_margin discount_amount blanket_order_rate sales_incoming_rate
    last_purchase_rate service_cost_per_qty additional_cost_per_qty rm_cost_per_qty scrap_cost_per_qty
""".split())
BIN_QTY = set("""
    actual_qty ordered_qty reserved_qty indented_qty planned_qty projected_qty reserved_qty_for_production
    reserved_qty_for_sub_contract reserved_qty_for_production_plan reserved_stock
""".split())
# DocTypes maison dont la quantité est explicitement en unité de stock.
HOUSE_QTY = {
    "Regle Pilotage Stock": {"minimum_qty", "target_qty", "safety_qty"},
    "Stock Cible Ligne": {"qte_cible"},
    "Modele Transformation Ligne": {"qty"},
}
SERIAL = ("has_serial_no", "has_batch_no", "has_variants", "variant_of")
ITEM_QTY = set("opening_stock sample_quantity min_order_qty safety_stock total_projected_qty".split())
ITEM_RATE = set("valuation_rate standard_rate last_purchase_rate weight_per_unit".split())
UOMS = "UOM Conversion Detail"
PRICE_KEYS = "price_list uom valid_from valid_upto customer supplier batch_no".split()
WOO_SCALE = "WooCommerce · le prix et la quantité envoyés au site changeront d’échelle."


def decimal(value):
    if isinstance(value, bool) or len(str(value)) > 80:
        raise ValueError("Nombre décimal invalide.")
    try:
        n = Decimal(str(value))
    except (ValueError, InvalidOperation) as exc:
        raise ValueError("Nombre décimal invalide.") from exc
    if not n.is_finite() or abs(n.as_tuple().exponent) > 80:
        raise ValueError("Nombre décimal hors limites.")
    return n


def number(value):
    """Texte décimal canonique, sans passage par un flottant binaire."""
    s = format(decimal(value), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in {"", "-0"} else s


def exact(value, multiplier, precision):
    result = Fraction(decimal(value)) * multiplier
    scale = 10 ** min(precision, 9)
    units = result * scale
    if units.denominator != 1 or abs(result) >= 10**12:
        raise ValueError(f"{value} ne se convertit pas exactement à {precision} décimales.")
    return number(Decimal(units.numerator).scaleb(-min(precision, 9)))


def request(article, nouvelle_unite, facteur, motif):
    for value, size in ((article, 140), (nouvelle_unite, 140), (motif, 1000)):
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= size:
            raise ValueError("Article, nouvelle unité et motif sont requis.")
    f = decimal(facteur)
    if f <= 0 or f >= 10**12:
        raise ValueError("Le facteur doit être positif et représenter une nouvelle unité en anciennes unités.")
    return dict(article=article.strip(), nouvelle_unite=nouvelle_unite.strip(), facteur=number(f), motif=motif.strip())


def stock_queue(value, f, precision):
    try:
        queue = json.loads(value, parse_float=Decimal, parse_int=Decimal)
        if not isinstance(queue, list) or not all(isinstance(pair, list) and len(pair) == 2 for pair in queue):
            raise ValueError
        pairs = [(exact(q, 1 / f, precision), exact(rate, f, 9)) for q, rate in queue]
    except (ValueError, TypeError) as exc:
        raise ValueError("File de valorisation du stock illisible ou conversion inexacte.") from exc
    return "[" + ",".join(f"[{q},{rate}]" for q, rate in pairs) + "]"


def row_changes(dt, row, old, new, f, precision, whole, factors=None):
    updates = {}
    stock_unit = row.get("stock_uom")
    if stock_unit and stock_unit != old:
        if not factors or decimal(factors.get(stock_unit) or 0) != 1:
            raise ValueError("Unité de stock différente de la fiche article et sans équivalence exacte 1:1.")

    def scale(fields, multiplier, quantity=False):
        if multiplier == 1 and not (whole and quantity):
            return
        for key in sorted(fields.intersection(row)):
            value = row[key]
            if value is None or value == "":
                continue
            digits = precision.get(key, 9)
            # Une ligne en carton conserve son unité commerciale et sa précision.
            if whole and quantity:
                digits = 0
            try:
                converted = exact(value, multiplier, digits)
            except ValueError as exc:
                raise ValueError(key + " : " + str(exc)) from exc
            if decimal(value) != decimal(converted):
                updates[key] = converted

    def unit(key):
        if row.get(key) == old or (key == "stock_uom" and key in row):
            updates[key] = new

    if dt == "Item":
        if any(row.get(k) for k in SERIAL):
            raise ValueError("Article à lots, à numéros de série, modèle ou variante.")
        for k in ("stock_uom", "purchase_uom", "sales_uom"):
            unit(k)
        scale(ITEM_QTY, 1 / f, True)
        scale(ITEM_RATE, f)
    elif dt == UOMS:
        if f == 1:
            if row["uom"] in (old, new) and decimal(row["conversion_factor"]) != 1:
                raise ValueError("Le facteur de l’unité contredit la correction à quantité constante.")
        elif row["uom"] == new:
            if decimal(row["conversion_factor"]) != 1:
                updates["conversion_factor"] = "1"
        elif row["uom"] == old:
            updates["conversion_factor"] = exact(1, 1 / f, precision.get("conversion_factor", 9))
        else:
            scale({"conversion_factor"}, 1 / f)
    elif dt == "Item Reorder":
        scale({"warehouse_reorder_level", "warehouse_reorder_qty"}, 1 / f, True)
    elif dt == "Item Price":
        if not row.get("uom") or row["uom"] == old:
            updates["uom"] = new
            scale({"price_list_rate"}, f)
            scale({"packing_unit"}, 1 / f, True)
    elif dt == "Pricing Rule":
        scale({"min_qty", "max_qty"}, 1 / f, True)
    elif dt == "Pricing Rule Item Code":
        unit("uom")
    elif dt == "Bin":
        unit("stock_uom")
        scale(BIN_QTY, 1 / f, True)
        scale({"valuation_rate"}, f)
    elif dt == "Stock Reservation Entry":
        unit("stock_uom")
        scale({"reserved_qty", "delivered_qty", "available_qty", "voucher_qty"}, 1 / f, True)
    elif dt in HOUSE_QTY:
        scale(HOUSE_QTY[dt], 1 / f, True)
    else:
        if any(row.get(k) for k in ("batch_no", "serial_no", "serial_and_batch_bundle", "has_serial_no", "has_batch_no")):
            raise ValueError("Mouvement avec lot ou numéro de série.")
        unit("stock_uom")
        stock_qty = STOCK_QTY.union(STOCK_QTY_BY_TYPE.get(dt, ()))
        if dt == "Packing Slip Item":
            scale({"net_weight"}, f)
        if dt == "Subcontracting Order Item":
            # Nombre d'unités de service par unité du produit fini.
            scale({"subcontracting_conversion_factor"}, f)
        scale(stock_qty, 1 / f, True)
        scale(STOCK_RATE, f)
        if f != 1 and row.get("stock_queue"):
            updates["stock_queue"] = stock_queue(row["stock_queue"], f, precision.get("actual_qty", 9))
        # L'unité commerciale suit le stock historique seulement si c'était la même.
        # Un conditionnement distinct (carton, palette…) garde sa quantité et son prix.
        if not row.get("uom") or row["uom"] in (old, stock_unit):
            if "uom" in row:
                updates["uom"] = new
            # Le facteur d’un Packed Item provient de la ligne du pack parent.
            if f != 1 and "conversion_factor" in row and dt != "Packed Item" and decimal(row.get("conversion_factor") or 0) != 1:
                stock = row.get("stock_qty", row.get("transfer_qty"))
                if row.get("uom") and stock is not None and decimal(stock) != decimal(row.get("qty") or 0):
                    raise ValueError("La quantité commerciale dans l’ancienne unité diffère de la quantité de stock.")
                updates["conversion_factor"] = "1"
            scale(DOC_QTY - stock_qty, 1 / f, True)
            scale(DOC_RATE, f)
            if row.get("margin_type") == "Amount":
                scale({"margin_rate_or_amount"}, f)
        elif dt != "Packed Item":
            if "conversion_factor" in row:
                if decimal(row.get("conversion_factor") or 0) <= 0:
                    raise ValueError("Facteur de la ligne manquant ou nul.")
                scale({"conversion_factor"}, 1 / f)
                if row["uom"] == new and decimal(updates.get("conversion_factor", row["conversion_factor"])) != 1:
                    raise ValueError("Le facteur de la ligne contredit la nouvelle unité de stock.")
    return {k: v for k, v in updates.items() if row.get(k) != v}


def make_plan(state, req):
    """state contient les lignes verrouillées, leur précision et les en-têtes concernés."""
    rows = state["rows"]
    item = rows["Item"][req["article"]]
    old, new = item["stock_uom"], req["nouvelle_unite"]
    f = Fraction(decimal(req["facteur"]))
    whole = bool(state["whole"])
    errors = list(state["refus"])
    if old == new:
        errors.append("La nouvelle unité est déjà l’unité de stock.")
    units = rows.get(UOMS, {})
    factors = {r["uom"]: r.get("conversion_factor") for r in units.values()}
    historical = Counter()
    changes, totals = [], defaultdict(Decimal)
    for dt, records in sorted(rows.items()):
        for name, row in sorted(records.items()):
            try:
                values = row_changes(dt, row, old, new, f, state["precision"][dt], whole, factors)
                if f == 1 and dt == UOMS and row["uom"] == old and new not in factors:
                    values["uom"] = new
            except ValueError as exc:
                errors.append(f"{dt} {name} · {exc}")
                continue
            if values:
                # Conserver la ligne réelle pour le reçu, y compris les deux unités d'origine.
                changes.append(delta(dt, name, row, values))
                if row.get("stock_uom") and row["stock_uom"] != old:
                    historical[row["stock_uom"]] += 1
                if "qty" in values and row.get("parentfield") == "items":
                    totals[(row["parenttype"], row["parent"])] += decimal(values["qty"]) - decimal(row["qty"])

    if len(factors) != len(units):
        errors.append("Une unité apparaît plusieurs fois sur la fiche article.")
    # Identifiant stable sur la copie et la source. Une unité absente à l'origine sera retirée à l'annulation.
    idx = max((r["idx"] for r in units.values()), default=0)
    expected_units = [(old, 1 / f), (new, Fraction(1))]
    if f == 1:
        # La ligne mal libellée a déjà été corrigée en place.
        expected_units = [] if old in factors else [(new, Fraction(1))]
    for uom, factor in expected_units:
        if uom not in factors:
            idx += 1
            name = plan.digest([UOMS, item["name"], uom])[:32]
            try:
                cf = exact(1, factor, state["precision"][UOMS]["conversion_factor"])
            except ValueError as exc:
                errors.append(f"{uom} · {exc}")
                continue
            changes.append(dict(dt=UOMS, name=name, before=None, after=dict(parent=item["name"], parenttype="Item",
                                parentfield="uoms", idx=idx, uom=uom, conversion_factor=cf)))
    for dt, headers in sorted(state["headers"].items()):
        for name, row in sorted(headers.items()):
            diff = totals.get((dt, name))
            if diff and row.get("total_qty") is not None:
                try:
                    value = exact(decimal(row["total_qty"]) + diff, Fraction(1), state["precision"][dt]["total_qty"])
                    changes.append(delta(dt, name, row, {"total_qty": value}))
                except ValueError as exc:
                    errors.append(f"{dt} {name} · total_qty · {exc}")
    changed = {(p["dt"], p["name"]): p["after"] for p in changes}
    prices, keys = [], set()
    for r in rows.get("Item Price", {}).values():
        changes_price = changed.get(("Item Price", r["name"]), {})
        after = dict(r, **changes_price)
        signature = tuple(after.get(k) or "" for k in PRICE_KEYS) + (number(after.get("packing_unit") or 0),)
        if signature in keys and after["uom"] == new:
            errors.append("Tarifs en double après conversion dans " + r["price_list"])
        keys.add(signature)
        if changes_price:
            prices.append(dict(liste=r["price_list"], devise=r.get("currency"), avant=r["price_list_rate"], apres=after["price_list_rate"]))
    bins = []
    for r in rows.get("Bin", {}).values():
        p = changed.get(("Bin", r["name"]), {})
        bins.append(dict(entrepot=r["warehouse"], avant=r["actual_qty"], apres=p.get("actual_qty", r["actual_qty"]),
                         taux_avant=r["valuation_rate"], taux_apres=p.get("valuation_rate", r["valuation_rate"]), valeur=r["stock_value"]))
    if len(errors) > 20:
        errors = [*errors[:20], f"{len(errors) - 20} autre(s) refus. Aucune conversion appliquée."]
    alerts = [s for s in state["alertes"] if s != WOO_SCALE]
    if f != 1 and item.get("custom_sync_avec_woocommerce"):
        alerts.append(WOO_SCALE)
    review = dict(**req, ancienne_unite=old, empreinte=plan.digest(state), stock=bins, prix=prices,
                  lignes=dict(Counter(p["dt"] for p in changes)), refus=errors, alertes=sorted(alerts))
    if historical:
        review["historique_equivalent"] = dict(sorted(historical.items()))
    return review, changes


def delta(dt, name, row, values):
    return dict(dt=dt, name=name, before={k: row[k] for k in values}, after=values)


def inverse(review, changes, fingerprint):
    """Le reçu distingue notamment les cartons, les anciennes lignes déjà en kg et les UOM ajoutées."""
    f = Fraction(decimal(review["facteur"]))
    result = dict(review, ancienne_unite=review["nouvelle_unite"], nouvelle_unite=review["ancienne_unite"],
                  facteur=exact(1, 1 / f, 9), motif="Annulation · " + review["motif"], empreinte=fingerprint)
    result["stock"] = [dict(r, avant=r["apres"], apres=r["avant"], taux_avant=r["taux_apres"], taux_apres=r["taux_avant"])
                       for r in review["stock"]]
    result["prix"] = [dict(r, avant=r["apres"], apres=r["avant"]) for r in review["prix"]]
    return result, [dict(p, before=p["after"], after=p["before"]) for p in reversed(changes)]
