"""Calcul pur d'un achat local couvrant l'attente d'importations confirmées.

L'appelant fournit des quantités en unité de stock, des réceptions restantes
déjà dédupliquées et les engagements du périmètre retenu. Aucune lecture ERP,
écriture, réservation ou création de commande n'est effectuée ici.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from math import ceil, isfinite


EPS = 1e-9
MAX_HORIZON_DAYS = 730


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    return None


def _number(value, name, *, nonnegative=False):
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} doit être un nombre fini.") from exc
    if not isfinite(number) or (nonnegative and number < 0):
        raise ValueError(f"{name} doit être un nombre fini" + (" positif ou nul." if nonnegative else "."))
    return number


def _clean(value):
    result = round(value, 6)
    return 0.0 if result == 0 else result


def _purchase_qty(value, whole):
    if value <= EPS:
        return 0.0
    precision = 1 if whole else 1_000_000
    return ceil(value * precision - EPS) / precision


def bridge_plan(*, qty, avg_daily, commitments, receipts, today, safety=0,
                protected=0, delay_days=0, local_lead_days=None, whole=False):
    """Quantité locale minimale maintenant la sécurité jusqu'au dernier import.

    À Jn, la demande cumulée vaut max(cadence * n, engagements dus cumulés).
    Les engagements échus ou non datés et les protections sont à J0. Import et
    PO sont disponibles *après* la demande du jour : le minimum inclut donc le
    solde juste avant chaque arrivage. Seules les dates d'import sont décalées.

    L'achat local est supposé utilisable au début de son jour d'arrivée. Si son
    délai est inconnu, la courbe avec achat est une hypothèse de disponibilité
    immédiate ; aucune date locale ni date limite de commande n'est inventée.
    La quantité suppose une acquisition avant le premier besoin. Un délai réel
    trop long conserve les jours négatifs dans la courbe et uncovered_days.

    first_shortage_date correspond au seuil de sécurité ; first_stockout_date
    au premier solde strictement négatif. days est l'écart de dates ; curve
    contient aussi J0, donc days + 1 points. Les soldes without_local/with_local
    sont après arrivages, before_receipts/ before_receipts_with_local avant.
    """
    today = _date(today)
    if today is None:
        raise ValueError("today doit être une date valide.")
    qty = _number(qty, "qty")
    avg_daily = _number(avg_daily, "avg_daily", nonnegative=True)
    safety = _number(safety, "safety", nonnegative=True)
    protected = _number(protected, "protected", nonnegative=True)
    delay = _number(delay_days, "delay_days", nonnegative=True)
    if delay not in (0, 7, 14):
        raise ValueError("delay_days doit être 0, 7 ou 14.")
    delay = int(delay)
    local_lead = None
    if local_lead_days is not None:
        local_lead = _number(local_lead_days, "local_lead_days", nonnegative=True)
        if not local_lead.is_integer():
            raise ValueError("local_lead_days doit être un nombre entier de jours.")
        if local_lead > MAX_HORIZON_DAYS:
            raise ValueError("local_lead_days ne peut pas dépasser 730 jours.")
        local_lead = int(local_lead)

    warnings = ["Les imports et achats ouverts sont utilisables après la demande du jour ; "
                "le manque est contrôlé aussi juste avant chaque arrivage."]
    if avg_daily <= EPS:
        warnings.append("Aucune cadence historique positive : le calcul protège uniquement les engagements connus et la sécurité.")
    if local_lead is None:
        warnings.append("Délai local inconnu : la courbe avec achat suppose une disponibilité immédiate ; aucune date limite n'est calculée.")
    else:
        warnings.append("L'achat local est supposé utilisable au début de son jour d'arrivée.")

    due = defaultdict(float)
    missing_demand_date = False
    for commitment in commitments or ():
        amount = _number(commitment.get("qty", 0), "commitment.qty")
        if amount <= EPS:  # Reprises d'échange attendues : jamais du stock acquis.
            continue
        due_date = _date(commitment.get("date"))
        if due_date is None:
            missing_demand_date = True
        due[max(((due_date or today) - today).days, 0)] += amount
    if missing_demand_date:
        warnings.append("Des engagements sans date exploitable sont protégés dès aujourd'hui.")

    arrivals = {"import": defaultdict(float), "purchase": defaultdict(float)}
    excluded = {"date": 0, "past": 0, "kind": 0}
    for receipt in receipts or ():
        amount = _number(receipt.get("qty", 0), "receipt.qty")
        if amount <= EPS:
            continue
        kind = receipt.get("kind")
        if kind not in arrivals:
            excluded["kind"] += 1
            continue
        arrival_date = _date(receipt.get("date"))
        if arrival_date is None:
            excluded["date"] += 1
            continue
        # Vérifier le retard AVANT le scénario : +7j ne fiabilise pas une ETA passée.
        if arrival_date < today:
            excluded["past"] += 1
            continue
        day = (arrival_date - today).days + (delay if kind == "import" else 0)
        arrivals[kind][day] += amount
    if excluded["date"]:
        warnings.append(f"{excluded['date']} réception(s) sans date exploitable exclue(s) : confirmer leur disponibilité.")
    if excluded["past"]:
        warnings.append(f"{excluded['past']} réception(s) en retard exclue(s) : replanifier avant de les compter.")
    if excluded["kind"]:
        warnings.append(f"{excluded['kind']} réception(s) de nature non prise en charge exclue(s).")

    import_days = sorted(arrivals["import"])
    first_import = today + timedelta(days=import_days[0]) if import_days else None
    last_import = today + timedelta(days=import_days[-1]) if import_days else None
    horizon = import_days[-1] if import_days else None
    result = {
        "state": "indeterminate", "local_qty": None, "first_shortage_date": None,
        "first_stockout_date": None, "order_by": None, "local_arrival_date": None,
        "uncovered_days": None, "after_import_qty": None, "after_import_without_local": None,
        "first_import_date": first_import.isoformat() if first_import else None,
        "last_import_date": last_import.isoformat() if last_import else None,
        "import_qty": _clean(sum(arrivals["import"].values())), "days": horizon,
        "curve": [], "warnings": warnings,
    }
    if horizon is None:
        warnings.append("Aucun import restant avec une date exploitable : la quantité locale est indéterminée.")
        return result
    if horizon > MAX_HORIZON_DAYS:
        warnings.append("Le dernier import dépasse l'horizon de 730 jours : la quantité locale est indéterminée.")
        return result

    curve, raw_balances = [], []
    cumulative_due, cumulative_receipts = 0.0, 0.0
    minimum = float("inf")
    first_shortage, first_stockout = None, None
    for day in range(horizon + 1):
        point_date = (today + timedelta(days=day)).isoformat()
        cumulative_due += due[day]
        demand = max(avg_daily * day, cumulative_due)
        before = qty - protected + cumulative_receipts - demand
        imports, purchases = arrivals["import"][day], arrivals["purchase"][day]
        cumulative_receipts += imports + purchases
        after = before + imports + purchases
        low = min(before, after)
        minimum = min(minimum, low)
        if first_shortage is None and low < safety - EPS:
            first_shortage = point_date
        if first_stockout is None and low < -EPS:
            first_stockout = point_date
        raw_balances.append((before, after))
        curve.append({"date": point_date, "without_local": _clean(after),
                      "with_local": None, "before_receipts": _clean(before),
                      "before_receipts_with_local": None, "imports": _clean(imports),
                      "other_receipts": _clean(purchases), "safety": _clean(safety)})

    local_qty = _purchase_qty(max(safety - minimum, 0), whole)
    uncovered = 0
    for day, (point, (before, after)) in enumerate(zip(curve, raw_balances)):
        usable_local = local_qty if day >= (local_lead or 0) else 0.0
        before_local, after_local = before + usable_local, after + usable_local
        point["with_local"] = _clean(after_local)
        point["before_receipts_with_local"] = _clean(before_local)
        if min(before_local, after_local) < -EPS:
            uncovered += 1
    order_by, local_arrival = None, None
    if local_qty > EPS and local_lead is not None:
        local_arrival = today + timedelta(days=local_lead)
        order_by = _date(first_shortage) - timedelta(days=local_lead)
        if local_arrival > _date(first_shortage):
            warnings.append("Le délai local dépasse le premier besoin : l'achat ne protège pas toute la période avant son arrivée.")
    if uncovered:
        warnings.append(f"{uncovered} jour(s) présentent encore un stock négatif avant l'arrivée locale ; prévoir une solution plus rapide.")
    result.update(state="calculated", local_qty=local_qty,
                  first_shortage_date=first_shortage, first_stockout_date=first_stockout,
                  order_by=order_by.isoformat() if order_by else None,
                  local_arrival_date=local_arrival.isoformat() if local_arrival else None,
                  uncovered_days=uncovered, after_import_qty=curve[-1]["with_local"],
                  after_import_without_local=curve[-1]["without_local"], curve=curve)
    return result
