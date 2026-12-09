"""Preuves de livraison datées pour le prorata monétaire des primes.

La valeur d'une livraison est celle des articles de la commande après remise,
TVA comprise, pondérée par leurs quantités réellement livrées. Les prestations
font partie du dénominateur ; les frais fixes (dont le timbre) en sont exclus.
Les prix propres aux BL ne changent donc pas le pourcentage d'une commande.

Ce lecteur ne calcule aucune prime et ne modifie aucun document. Les retours
restent traités séparément par le rapport : ils sont exposés, sans être déduits
une deuxième fois des livraisons positives ici.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

import frappe
from frappe.utils import nowdate

from customization_app.dette_livree_lecture import _documents, _valoriser


_ZERO = Decimal("0")
_EPS_QTY = Decimal("0.000001")


def _nombre(value):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _jour(value):
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except (ValueError, TypeError):
        return None


def _quantite_stock(row):
    """Quantité comparable malgré une unité de vente différente sur le BL."""
    qty = _nombre(row.get("qty"))
    factor = _nombre(row.get("conversion_factor"))
    stock = _nombre(row.get("stock_qty"))
    if qty is None or qty < 0 or factor is None or factor <= 0:
        return None
    expected = qty * factor
    if stock is None:
        if row.get("stock_qty") not in (None, ""):
            return None
        return expected
    if stock < 0 or abs(stock - expected) > _EPS_QTY:
        return None
    return stock


def _sortie(commande):
    return {"commande": commande, "base": "ttc_articles_commande", "total_commande": 0.0,
            "montant_livre": 0.0, "part_livree": 0.0, "frais_fixes_exclus": 0.0,
            "evenements": [], "retours_exclus": [], "anomalies": [], "informations": [],
            "fiable": True, "fractionnee": False}


def _reconstituer(commandes, lignes_commandes, taxes_commandes, livraisons,
                  lignes_livraisons, aujourdhui):
    """Calcul pur sur des documents déjà lus (également utilisé par les tests)."""
    today = _jour(aujourdhui)
    if today is None:
        raise ValueError("La date d'analyse des livraisons est invalide")
    out = {c: _sortie(c) for c in commandes}
    lines, line_orders, quantities, values = {}, {}, {}, {}

    def flag(targets, message):
        for command in set(targets):
            if command in out and message not in out[command]["anomalies"]:
                out[command]["anomalies"].append(message)
                out[command]["fiable"] = False

    for command, header in commandes.items():
        rows = [frappe._dict(r) for r in lignes_commandes.get(command, [])]
        taxes = [frappe._dict(t) for t in taxes_commandes.get(command, [])]
        header = frappe._dict(header)
        header_fields = ("base_grand_total", "base_net_total", "conversion_rate")
        bad_amounts = (any(_nombre(header.get(field)) is None for field in header_fields)
                      or (_nombre(header.get("conversion_rate")) or _ZERO) <= 0
                      or any(_nombre(r.get("base_net_amount")) is None for r in rows)
                      or any(_nombre(t.get("base_tax_amount_after_discount_amount")) is None for t in taxes))
        if not rows or bad_amounts:
            flag([command], f"{command} : montant de commande absent ou invalide")
            line_values, total, fees = {}, 0, 0
        else:
            try:
                line_values, total, fees, errors = _valoriser(header, rows, taxes)
            except (TypeError, ValueError, OverflowError):
                line_values, total, fees, errors = {}, 0, 0, [f"{command} : valorisation de commande invalide"]
            for error in errors:
                flag([command], error)
        total_number = _nombre(total)
        if total_number is None or total_number <= 0:
            flag([command], f"{command} : total des articles nul ou invalide")
            total = 0
        out[command].update(total_commande=float(total), frais_fixes_exclus=float(fees))
        for row in rows:
            name = row.get("name")
            if not name or name in lines or row.get("parent") != command:
                flag([command], f"{command} : ligne de commande absente ou ambiguë")
                continue
            lines[name], line_orders[name] = row, command
            quantity, value = _quantite_stock(row), _nombre(line_values.get(name))
            if quantity is None or value is None or value < 0 or (quantity == 0 and value > 0):
                flag([command], f"{command} : quantité ou valeur invalide de la ligne {name}")
                continue
            quantities[name], values[name] = quantity, value

    # Les liens exacts de ligne suffisent même si against_sales_order est vide.
    # Un BL multi-commandes n'est jamais attribué en bloc à une seule commande.
    dn_orders = defaultdict(set)
    for bl, rows in lignes_livraisons.items():
        for row in rows:
            dn_orders[bl].update(c for c in (row.get("against_sales_order"), line_orders.get(row.get("so_detail"))) if c in out)
    delivered = defaultdict(lambda: _ZERO)
    totals = defaultdict(lambda: _ZERO)
    source_dates = defaultdict(set)
    sorted_deliveries = sorted(livraisons.items(), key=lambda p: (str(p[1].get("jour") or ""), p[0]))
    for bl, header in sorted_deliveries:
        targets = set(dn_orders[bl])
        day = _jour(header.get("jour"))
        if header.get("is_return"):
            targets.update(dn_orders[header.get("return_against")])
            if day is None or day <= today:
                for command in targets:
                    out[command]["retours_exclus"].append({"bl": bl, "jour": str(day) if day else None,
                                                          "retour_de": header.get("return_against")})
            continue
        if day is None:
            flag(targets, f"{bl} : date de livraison absente ou invalide")
            continue
        if day > today:
            continue
        events = {}
        for row in lignes_livraisons.get(bl, []):
            explicit = row.get("against_sales_order")
            detail = row.get("so_detail")
            linked = line_orders.get(detail)
            command = explicit or linked
            if command not in out:
                if linked in out:
                    flag([linked], f"{bl} : commande et ligne de commande incohérentes")
                elif not explicit and not detail:
                    flag(targets, f"{bl} : ligne {row.get('name')} sans commande ni ligne de commande identifiable")
                continue
            source_dates[command].add(day)
            if not detail or linked != command or (explicit and explicit != linked):
                flag([command, linked], f"{bl} : ligne de commande non identifiée ou incohérente")
                continue
            if header.get("customer") != commandes[command].get("customer") or row.get("item_code") != lines[detail].get("item_code"):
                flag([command], f"{bl} : client ou article différent de la commande")
                continue
            quantity = _quantite_stock(row)
            if quantity is None or detail not in quantities:
                flag([command], f"{bl} : quantité ou unité de livraison invalide ({row.get('name')})")
                continue
            if quantity == 0:
                continue
            ordered = quantities[detail]
            used = min(quantity, max(_ZERO, ordered - delivered[detail]))
            delivered[detail] += used
            delta = values[detail] * used / ordered if ordered > 0 else _ZERO
            excess = quantity - used
            if excess > _EPS_QTY:
                out[command]["informations"].append(f"{bl} : quantité plafonnée à la commande pour {detail}")
            event = events.setdefault(command, {"jour": str(day), "bl": bl, "lignes": [], "_montant": _ZERO})
            event["_montant"] += delta
            event["lignes"].append({"ligne_bl": row.get("name"), "ligne_commande": detail,
                                    "item_code": row.get("item_code"), "quantite_stock": float(quantity),
                                    "quantite_retenue": float(used), "quantite_commandee": float(ordered),
                                    "quantite_hors_plafond": float(excess), "montant": round(float(delta), 3)})
        for command, event in events.items():
            delta = event.pop("_montant")
            totals[command] += delta
            total = _nombre(out[command]["total_commande"])
            event.update(montant=round(float(delta), 3), montant_livre_cumule=round(float(totals[command]), 3),
                         part_livree_cumulee=round(float(totals[command] / total), 12) if total else 0.0)
            out[command]["evenements"].append(event)

    for command, result in out.items():
        total = _nombre(result["total_commande"])
        result["montant_livre"] = round(float(totals[command]), 3)
        result["part_livree"] = round(float(min(Decimal(1), totals[command] / total)), 12) if total else 0.0
        per_delivered = _nombre(commandes[command].get("per_delivered"))
        result["fractionnee"] = (len(source_dates[command]) > 1 or result["part_livree"] < 1
                                  or (per_delivered is not None and per_delivered < Decimal("99.999999")))
    return out


def lire_commandes(commandes, aujourdhui=None):
    """Preuves BL validées, valorisées et datées, en lectures groupées sans écriture.

    ``part_livree`` est une fraction entre 0 et 1. Le consommateur doit vérifier
    ``fiable`` avant de l'utiliser. Le détail chronologique permet de reconnaître
    un acompte au jour de la livraison réelle, y compris une année ultérieure.
    """
    if isinstance(commandes, str):
        commandes = [commandes]
    wanted = tuple(dict.fromkeys(c for c in (commandes or []) if c))
    if not wanted:
        return {}
    orders, rows, taxes = _documents("Sales Order", wanted)
    order_lines = tuple(r.name for command_rows in rows.values() for r in command_rows)
    condition = "against_sales_order IN %(commandes)s"
    params = {"commandes": wanted}
    if order_lines:
        condition += " OR so_detail IN %(lignes)s"
        params["lignes"] = order_lines
    names = set(frappe.db.sql_list(f"SELECT DISTINCT parent FROM `tabDelivery Note Item` WHERE {condition}", params))
    if names:
        names.update(frappe.db.sql_list("SELECT name FROM `tabDelivery Note` WHERE docstatus=1 AND is_return=1 AND return_against IN %s", (tuple(names),)))
    deliveries, delivery_rows, _ = _documents("Delivery Note", names)
    result = _reconstituer(orders, rows, taxes, deliveries, delivery_rows, aujourdhui or nowdate())
    for command in wanted:
        if command not in result:
            result[command] = _sortie(command)
            result[command].update(fiable=False, fractionnee=True,
                                   anomalies=[f"{command} : commande absente ou non validée"])
    return result
