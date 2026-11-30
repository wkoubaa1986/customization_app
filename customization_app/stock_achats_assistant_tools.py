"""Lectures bornées de l'assistant Stock & achats, sans écriture ni appel IA.

Le contexte est un ensemble de sélecteurs d'écran, jamais une preuve d'accès ni
une source de quantités. Les gardes natives et permissions des documents sont
relues à chaque exécution. Ce module n'expose aucune méthode whitelisted.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
import importlib
import json
import math
from urllib.parse import quote

import frappe
from frappe.utils import getdate, nowdate

MAX_ROWS = 25
MAX_LINKS = 10
MAX_WAREHOUSES = 8
MAX_DAYS = 93
MAX_BYTES = 24000
PURCHASE_TYPES = ("Facture Achat a Saisir", "Purchase Order", "Purchase Receipt", "Purchase Invoice")
REMINDER_START_DATE = "2026-08-01"
REMINDER_DATE_FIELDS = {"Verification Stock": "date", "Inventaire Magasin": "date",
                        "Stock Entry": "posting_date", "Facture Achat a Saisir": "date_facture",
                        "Purchase Order": "transaction_date", "Purchase Receipt": "posting_date",
                        "Purchase Invoice": "posting_date"}
SCREENS = {"pilotage", "stock", "transformation", "analyse_articles", "caisse", "purchase_order",
           "purchase_receipt", "purchase_invoice", "purchase_capture", "inventory", "family_analysis", "item"}
CLOSED = {"Closed", "Completed", "Cancelled", "Stopped", "Annulé", "Annulée", "Fermé", "Saisie"}


class Unavailable(ValueError):
    """Erreur attendue et présentable, sans réponse brute de la base."""


def _module(name):
    return importlib.import_module("customization_app." + name)


def _read(doctype, name=None):
    return bool(frappe.has_permission(doctype, "read", **({"doc": name} if name else {})))


def _require_read(doctype, name=None):
    if not _read(doctype, name):
        raise Unavailable("Ce document n’est pas accessible avec vos droits actuels.")


def _roles():
    return set(frappe.get_roles())


def _allowed(capability):
    if getattr(frappe.session, "user", "Guest") == "Guest":
        return False
    try:
        if capability == "stock":
            return bool(_roles() & _module("stock_entrepots").LECTEURS)
        if capability == "verification":
            return _allowed("stock") and _read("Verification Stock")
        if capability == "reminders":
            return _allowed("purchases") or _allowed("stock") or _allowed("inventory")
        if capability == "item":
            return _read("Item")
        if capability == "inventory":
            return _module("inventaire_magasin").est_autorise() and _read("Inventaire Magasin")
        if capability == "family":
            return (_allowed("stock") and _module("stock_entrepots").est_responsable()
                    and _read("Analyse Famille Stock"))
        if capability == "transformation":
            return bool(frappe.has_permission("Stock Entry", "create")) and _read("Item")
        if capability == "valuation":
            return frappe.session.user == _module("analyse_articles").ALLOWED_USER
        if capability == "purchases":
            return any(_read(dt) for dt in PURCHASE_TYPES)
    except (frappe.PermissionError, frappe.DoesNotExistError):
        return False
    return False


def _text(description, length=140, enum=None):
    value = {"type": "string", "description": description, "minLength": 1, "maxLength": length}
    if enum:
        value["enum"] = list(enum)
    return value


def _schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


_SELECTORS = {"warehouse": _text("Entrepôt exact autorisé."), "search": _text("Recherche article ou pièce.", 100)}
_LINES = {"type": "array", "minItems": 1, "maxItems": 12, "items": _schema({
    "item_code": _text("Code article exact."), "qty": {"type": "number", "exclusiveMinimum": 0, "maximum": 100000},
    "warehouse": _text("Entrepôt explicite de cette ligne.")}, ("item_code", "qty", "warehouse"))}
_SPECS = [
    ("stock_warehouses", "stock", "Entrepôts actifs accessibles et périmètre imposé à l’utilisateur.", {} , ()),
    ("stock_balance", "stock", "Quantités natives par article et entrepôt ; sélection bornée, pas de total global implicite.",
     {**_SELECTORS, "negative_only": {"type": "boolean"}, "replenishment_only": {"type": "boolean"}, "never_counted_only": {"type": "boolean"}}, ()),
    ("stock_movements", "stock", "Entrées ou sorties natives sur au plus 93 jours ; détail d’un article facultatif.",
     {**_SELECTORS, "item_code": _text("Article exact facultatif."), "direction": _text("Sens du mouvement.", enum=("entrees", "sorties")),
      "date_from": _text("Début AAAA-MM-JJ.", 10), "date_to": _text("Fin AAAA-MM-JJ.", 10)}, ()),
    ("item_details", "item", "Identité, unité, groupe et statut de l’article ; aucun coût ni marge.",
     {"item_code": _text("Article exact.")}, ("item_code",)),
    ("stock_verification", "verification", "Lire une vérification de stock existante et ses écarts enregistrés, sans rafraîchir ni modifier la fiche.",
     {"name": _text("Fiche Verification Stock existante."), "item_code": _text("Article à isoler, facultatif.")}, ("name",)),
    ("inventory_discrepancy", "inventory", "Dossier natif d’un écart compté, pièces lisibles et explication sur le périmètre autorisé.",
     {"name": _text("Fiche Inventaire Magasin existante."), "item_code": _text("Article compté.")}, ("name", "item_code")),
    ("family_analysis", "family", "Consulter une analyse de famille EXISTANTE ou les 25 dernières ; ne lance aucune analyse.",
     {"name": _text("Analyse Famille Stock existante."), "inventory": _text("Inventaire d’origine."),
      "group": _text("Groupe d’articles."), "warehouse": _text("Entrepôt exact.")}, ()),
    ("transformation_simulate", "transformation", "Simuler une transformation native, sans mouvement ni validation ; entrepôt explicite par ligne.",
     {"consumed": _LINES, "produced": _LINES, "warehouse": _text("Magasin de référence.")}, ("consumed", "produced")),
    ("article_valuation", "valuation", "Analyse Articles native : valorisation, prix et marges, exclusivement avec son accès dédié.",
     {"item_code": _text("Code article recherché."), "search": _text("Recherche limitée.", 100), "group": _text("Groupe.")}, ()),
    ("purchase_documents", "purchases", "Pièces d’achat autorisées et état opérationnel : capture caisse, commande, reçu ou facture. Aucun montant.",
     {"doctype": _text("Type de pièce.", enum=PURCHASE_TYPES), "name": _text("Nom exact facultatif."),
      "supplier": _text("Fournisseur exact."), "status": _text("Statut exact facultatif."),
      "warehouse": _text("Entrepôt des lignes.")}, ()),
    ("pending_reminders", "reminders", "Rappels actuels de stock et achats : inventaires, vérifications, transferts à votre tour, captures, brouillons, réceptions ou factures à préparer.", {}, ()),
]


def catalog():
    """Catalogue JSON sans outils interdits ; les droits sont revérifiés ensuite."""
    return [{"name": name, "description": desc, "parameters": _schema(props, required)}
            for name, cap, desc, props, required in _SPECS if _allowed(cap)]


def _validate(value, schema):
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict) or set(value) - set(schema["properties"]) or set(schema["required"]) - set(value):
            raise Unavailable("Paramètres incomplets ou non reconnus pour cet outil.")
        for key, item in value.items():
            _validate(item, schema["properties"][key])
    elif kind == "array":
        if not isinstance(value, list) or not schema.get("minItems", 0) <= len(value) <= schema["maxItems"]:
            raise Unavailable("La sélection de lignes est vide ou trop large.")
        for item in value:
            _validate(item, schema["items"])
    elif kind == "string":
        if not isinstance(value, str) or not value.strip() or len(value) > schema["maxLength"] or "\x00" in value:
            raise Unavailable("Un nom ou une recherche est invalide.")
        if "enum" in schema and value not in schema["enum"]:
            raise Unavailable("Cette valeur n’est pas proposée par l’outil.")
    elif kind == "boolean":
        if type(value) is not bool:
            raise Unavailable("Un filtre oui/non est invalide.")
    elif kind == "number":
        if type(value) not in (int, float) or not math.isfinite(value) or not schema["exclusiveMinimum"] < value <= schema["maximum"]:
            raise Unavailable("La quantité doit être positive et dans la limite autorisée.")


def _context(context):
    if not isinstance(context, dict):
        return {}
    out = {key: val for key, val in context.items() if key in {
        "screen", "tab", "item_code", "warehouse", "doctype", "name", "supplier"
    } and isinstance(val, str) and len(val) <= 140}
    if out.get("screen") not in SCREENS:
        out.pop("screen", None)
    filters = context.get("filters") if isinstance(context.get("filters"), dict) else {}
    out["filters"] = {key: val for key, val in filters.items()
                      if key in {"search", "warehouse", "group", "status", "date_from", "date_to", "direction"}
                      and isinstance(val, str) and len(val) <= 140}
    for key in ("negative_only", "replenishment_only", "never_counted_only"):
        if type(filters.get(key)) is bool:
            out["filters"][key] = filters[key]
    return out


def _value(args, context, key):
    for source in (args, context, context.get("filters", {})):
        if key in source and source[key] is not None and source[key] != "":
            return source[key]
    return None


def _pick(row, keys):
    return {key: row.get(key) for key in keys if (key in row if isinstance(row, dict) else hasattr(row, key))}


def _link(doctype, name, label=None):
    if name and _read(doctype, name):
        return {"doctype": doctype, "name": name, "label": label or name}
    return None


def _links(values):
    seen, out = set(), []
    for value in values:
        if value and (value["doctype"], value["name"]) not in seen:
            seen.add((value["doctype"], value["name"]))
            out.append(value)
            if len(out) == MAX_LINKS:
                break
    return out


def _imposed():
    S = _module("stock_entrepots")
    imposed = S._entrepot_impose()
    if "Sous-traitant" in _roles() and not S.est_responsable() and not imposed:
        raise Unavailable("L’entrepôt autorisé de votre compte n’est pas défini.")
    return imposed


def _warehouses(include_inactive=False):
    imposed = _imposed()
    filters = {"is_group": 0}
    if not include_inactive:
        filters["disabled"] = 0
    if imposed:
        filters["name"] = imposed
    rows = frappe.get_list("Warehouse", filters=filters, fields=["name", "warehouse_name"],
                           order_by="name", page_length=201)
    return rows[:200], len(rows) > 200, imposed


def _warehouse_check(name, names=None):
    if names is None:
        names = {row["name"] for row in _warehouses()[0]}
    if not name or name not in names:
        raise Unavailable("Choisissez un entrepôt actif dans votre périmètre autorisé.")
    return name


def _selected_warehouses(args, context):
    rows, truncated, imposed = _warehouses()
    names = {row["name"] for row in rows}
    selected = _value(args, context, "warehouse")
    if selected:
        return [_warehouse_check(selected, names)], truncated
    if imposed:
        return [_warehouse_check(imposed, names)], truncated
    if len(rows) > MAX_WAREHOUSES:
        raise Unavailable("Sélectionnez un entrepôt pour limiter la lecture du stock.")
    if not rows:
        raise Unavailable("Aucun entrepôt n’est accessible.")
    return [row["name"] for row in rows], truncated


def _stock_warehouses(args, context):
    _module("stock_entrepots")._lecture()
    rows, limited, imposed = _warehouses()
    return {"warehouses": rows, "imposed_warehouse": imposed, "limited": limited}


def _stock_balance(args, context):
    S = _module("stock_entrepots")
    S._lecture()
    warehouses, limited = _selected_warehouses(args, context)
    results, links = [], []
    can_value = S.est_responsable()
    filters = {key: _value(args, context, key) or False for key in
               ("negative_only", "replenishment_only", "never_counted_only")}
    if any(type(value) is not bool for value in filters.values()):
        raise Unavailable("Les filtres du solde doivent être des valeurs oui/non.")
    for warehouse in warehouses:
        data = S.get_solde(entrepot=warehouse, recherche=_value(args, context, "search"),
                           negatifs=int(filters["negative_only"]), a_reappro=int(filters["replenishment_only"]),
                           jamais_comptes=int(filters["never_counted_only"]))
        rows = data.get("articles") or []
        visible = []
        for row in rows:
            if len(visible) >= MAX_ROWS:
                limited = True
                break
            if not _read("Item", row.get("item_code")):
                limited = True
                continue
            fields = ["item_code", "item_name", "uom", "qte", "zones", "cible", "seuil", "a_reappro", "a_transferer", "dernier_mvt"]
            if can_value:
                fields.append("valeur")
            visible.append(_pick(row, fields))
            if len(links) < MAX_LINKS:
                links.append(_link("Item", row["item_code"]))
        results.append({"warehouse": warehouse, "articles": visible, "shown": len(visible)})
    return {"warehouses": results, "valuation_visible": can_value, "limited": limited, "filters_applied": filters,
            "limit_per_warehouse": MAX_ROWS, "_links": links}


def _period(args, context):
    end = getdate(_value(args, context, "date_to") or nowdate())
    start = getdate(_value(args, context, "date_from") or (end - timedelta(days=30)))
    if start > end or (end - start).days > MAX_DAYS:
        raise Unavailable("Choisissez une période chronologique d’au plus 93 jours.")
    return str(start), str(end)


def _stock_movements(args, context):
    S = _module("stock_entrepots")
    S._lecture()
    warehouses, limited = _selected_warehouses(args, context)
    start, end = _period(args, context)
    code = _value(args, context, "item_code")
    if code:
        _require_read("Item", code)
    direction = _value(args, context, "direction") or "sorties"
    if direction not in {"entrees", "sorties"}:
        raise Unavailable("Choisissez le sens entrées ou sorties.")
    results, links = [], []
    for warehouse in warehouses:
        params = {"sens": direction, "entrepot": warehouse, "debut": start, "fin": end,
                  "recherche": _value(args, context, "search")}
        if code:
            data = S.get_mouvements_article(code, **params)
            raw = data.get("lignes") or []
            visible = []
            for row in raw[:MAX_ROWS]:
                value = _pick(row, ("date", "heure", "qte", "entrepot", "libelle"))
                link = _link(row.get("type"), row.get("piece")) if row.get("type") else None
                if link:
                    value.update(doctype=link["doctype"], name=link["name"])
                    links.append(link)
                visible.append(value)
            limited = limited or len(raw) >= min(MAX_ROWS, data.get("limite", 300))
        else:
            data = S.get_mouvements(**params)
            raw = data.get("articles") or []
            visible = [_pick(row, ("item_code", "item_name", "uom", "qte", "mouvements", "derniere"))
                       for row in raw[:MAX_ROWS] if _read("Item", row.get("item_code"))]
            limited = limited or len(raw) > MAX_ROWS or len(visible) < min(len(raw), MAX_ROWS)
        results.append({"warehouse": warehouse, "rows": visible})
    return {"warehouses": results, "item_code": code, "direction": direction, "date_from": start,
            "date_to": end, "limited": limited, "limit_per_warehouse": MAX_ROWS, "_links": links}


def _item_details(args, context):
    code = args["item_code"]
    _require_read("Item", code)
    rows = frappe.get_list("Item", filters={"name": code},
                           fields=["name", "item_name", "item_group", "stock_uom", "is_stock_item", "disabled", "has_variants", "variant_of"], page_length=1)
    if not rows:
        raise Unavailable("Article introuvable dans votre périmètre.")
    return {"item": rows[0], "_links": [_link("Item", code)]}


def _stock_verification(args, context):
    S = _module("stock_entrepots")
    S._lecture()
    name = args["name"]
    _require_read("Verification Stock", name)
    doc = frappe.get_doc("Verification Stock", name)
    _warehouse_check(doc.entrepot, {row["name"] for row in _warehouses(include_inactive=True)[0]})
    S._acces_verification(doc.entrepot)
    code = args.get("item_code")
    if code:
        _require_read("Item", code)
    # detail_verification rafraîchit et sauvegarde parfois la fiche : utiliser
    # exclusivement les valeurs déjà enregistrées, datées et identifiées.
    fields = ("item_code", "item_name", "compte", "qte_systeme", "qte_comptee", "qte_employe", "ajuste", "a_recompter", "ecart")
    financial = S.est_responsable()
    if financial:
        fields += ("taux", "valeur_ecart")
    selected = [row for row in (doc.get("lignes") or []) if not code or row.get("item_code") == code]
    rows = [_pick(row, fields) for row in selected[:MAX_ROWS] if _read("Item", row.get("item_code"))]
    for row in rows:
        if not row.get("compte"):
            row["qte_comptee"], row["ecart"] = None, None
            row.pop("valeur_ecart", None)
        if not row.get("ajuste"):
            row["qte_employe"] = None
    return {"verification": _pick(doc, ("name", "entrepot", "statut", "date", "modified")),
            "rows": rows, "snapshot_only": True, "valuation_visible": financial,
            "limited": len(selected) > MAX_ROWS or len(rows) < min(len(selected), MAX_ROWS),
            "_links": [_link("Verification Stock", name)]}


def _inventory_discrepancy(args, context):
    I = _module("inventaire_magasin")
    I._acces()
    name, code = args["name"], args["item_code"]
    _require_read("Inventaire Magasin", name)
    _require_read("Item", code)
    doc = frappe.get_doc("Inventaire Magasin", name)
    names = {row["name"] for row in _warehouses(include_inactive=True)[0]}
    _warehouse_check(doc.entrepot, names)
    native = _module("inventaire_analyse")
    raw = native.analyser_ligne(name, code)
    out = _pick(raw, ("fiche", "entrepot", "item_code", "item_name", "compte", "qte_systeme", "qte_comptee", "ecart", "cases", "cases_vides", "periode", "bilan"))
    # Les phrases natives citent aussi d'autres entrepôts/pièces : les recalculer
    # après filtrage évite qu'une phrase réintroduise une référence masquée.
    elsewhere = [row for row in raw.get("ailleurs", []) if row.get("entrepot") in names]
    drafts = [row for row in raw.get("brouillons", []) if row.get("type") and _read(row["type"], row.get("name"))]
    orders = [row for row in raw.get("a_livrer", []) if _read("Sales Order", row.get("commande"))]
    previous = raw.get("precedent")
    if previous and not _read("Inventaire Magasin", previous.get("name")):
        previous = None
    explanation = native.expliquer(raw.get("ecart", 0), raw.get("bilan") or {}, previous, drafts,
                                   orders, elsewhere, raw.get("cases_vides") or [], (raw.get("periode") or {}).get("debut"))
    out.update(explanation)
    out.update(ailleurs=elsewhere, brouillons=drafts, a_livrer=orders, precedent=previous,
               limited=(len(elsewhere) != len(raw.get("ailleurs", [])) or len(drafts) != len(raw.get("brouillons", []))
                        or len(orders) != len(raw.get("a_livrer", []))),
               _links=[_link("Inventaire Magasin", name), _link("Item", code)] +
                       [_link(row["type"], row["name"]) for row in drafts[:MAX_LINKS]])
    return out


def _global_warehouse_access():
    from frappe.permissions import get_user_permissions
    return not _imposed() and not get_user_permissions(frappe.session.user).get("Warehouse")


_FAMILY_EXPLANATIONS = {
    "stock_negatif": "Le stock système est passé sous zéro : vérifier les sorties, réceptions et codes d’article.",
    "substitution": "Des corrections opposées et proches suggèrent une confusion de codes entre articles.",
    "recurrent": "Des corrections répétées dans le même sens indiquent un écart récurrent à rechercher.",
    "achat_unite": "L’unité ou sa conversion en quantité de stock doit être vérifiée sur l’achat.",
    "achat_quantite": "La quantité réceptionnée est inhabituelle ; vérifier quantité et code sur la pièce.",
    "achat_prix": "Une variation de prix a été détectée ; consulter le détail dans l’analyse autorisée.",
    "vente_quantite": "La quantité sortie est inhabituelle ; vérifier quantité et code sur la pièce.",
    "prix_autre_article": "L’analyse suggère une possible confusion d’article à vérifier sur la vente.",
    "famille_compensee": "Les corrections de la famille se compensent en grande partie ; vérifier les confusions de codes.",
}


def _family_evidence(raw, names, visible_codes):
    links, removed, out = [], False, {}
    all_items_visible = len(visible_codes) == len({r.get("item_code") for r in raw.get("articles", [])})
    for category in ("suspicions", "rapprochements", "negatifs"):
        values = []
        for row in raw.get(category, []):
            code = row.get("item_code")
            warehouse = row.get("entrepot") or row.get("warehouse")
            if (code and code not in visible_codes) or (not code and not all_items_visible) or (warehouse and warehouse not in names):
                removed = True
                continue
            piece, doctype = row.get("piece"), row.get("piece_type")
            if category == "rapprochements":
                doctype = "Stock Reconciliation"
            if piece and (not doctype or not _read(doctype, piece)):
                removed = True
                continue
            value = _pick(row, ("item_code", "date", "entrepot", "qte", "avant", "apres", "diff", "minimum", "type", "gravite"))
            if piece:
                value.update(piece=piece, piece_type=doctype)
                if len(links) < MAX_LINKS:
                    links.append(_link(doctype, piece))
            if category == "suspicions":
                explanation = _FAMILY_EXPLANATIONS.get(row.get("type"))
                if not explanation:
                    removed = True
                    continue
                value["explanation"] = explanation
            values.append(value)
            if len(values) >= MAX_ROWS:
                removed = removed or len(raw.get(category, [])) > MAX_ROWS
                break
        out[category] = values
    return out, links, removed


def _family_analysis(args, context):
    native = _module("analyse_famille")
    native._acces()
    name = args.get("name") or (context.get("name") if context.get("doctype") == "Analyse Famille Stock" else None)
    allowed_names = {row["name"] for row in _warehouses(include_inactive=True)[0]}
    if name:
        _require_read("Analyse Famille Stock", name)
        doc = frappe.get_doc("Analyse Famille Stock", name)
        warehouse = doc.get("entrepot")
        if warehouse in (None, "", "*"):
            if not _global_warehouse_access():
                raise Unavailable("Cette analyse couvre des entrepôts hors de votre périmètre.")
        else:
            _warehouse_check(warehouse, allowed_names)
        raw = native.lire_analyse(name)
        visible = [row for row in raw.get("articles", []) if _read("Item", row.get("item_code"))]
        evidence, links, removed = _family_evidence(raw, allowed_names, {row.get("item_code") for row in visible})
        # Les explications structurées ne reprennent pas les phrases libres qui
        # peuvent citer une autre pièce, un autre article ou des prix historiques.
        return {**_pick(raw, ("analyse", "statut", "famille", "groupe", "periode", "entrepot", "mois")),
                "articles": visible[:MAX_ROWS], **evidence,
                "limited": removed or len(visible) != len(raw.get("articles", [])) or len(visible) > MAX_ROWS,
                "explanations_summarized": True, "financial_values_included": False,
                "detail_in_native_document": True, "_links": [_link("Analyse Famille Stock", name), *links]}
    filters = {}
    if args.get("inventory"):
        _require_read("Inventaire Magasin", args["inventory"])
        filters["inventaire"] = args["inventory"]
    if _value(args, context, "group"):
        filters["groupe"] = _value(args, context, "group")
    warehouse = _value(args, context, "warehouse")
    if warehouse:
        filters["entrepot"] = _warehouse_check(warehouse, allowed_names)
    elif not _global_warehouse_access():
        filters["entrepot"] = ["in", sorted(allowed_names)]
    rows = frappe.get_list("Analyse Famille Stock", filters=filters,
        fields=["name", "famille", "statut", "entrepot", "periode_debut", "periode_fin", "lancee_le"],
        order_by="modified desc", page_length=MAX_ROWS + 1)
    return {"analyses": rows[:MAX_ROWS], "limited": len(rows) > MAX_ROWS, "limit": MAX_ROWS,
            "_links": [_link("Analyse Famille Stock", row["name"]) for row in rows[:MAX_LINKS]]}


def _transformation_simulate(args, context):
    native = _module("transformation_articles")
    native._verifier_acces()
    names = {row["name"] for row in _warehouses()[0]}
    consumed, produced = args["consumed"], args["produced"]
    for row in consumed + produced:
        _require_read("Item", row["item_code"])
        _warehouse_check(row["warehouse"], names)
    warehouse = _value(args, context, "warehouse") or consumed[0]["warehouse"]
    _warehouse_check(warehouse, names)
    # Explicites pour éviter une sortie principale cachée choisie par le moteur.
    raw = native.simuler(consommes=consumed, obtenus=produced, warehouse=warehouse)
    financial = _module("stock_entrepots").est_responsable()
    fields = ("item_code", "item_name", "qty", "warehouse", "stock", "uom", "est_bundle")
    if financial:
        fields += ("taux", "taux_ref", "valeur", "ecart_pct")
    out = {"consumed": [_pick(row, fields) for row in raw.get("consommes", [])],
           "produced": [_pick(row, fields) for row in raw.get("obtenus", [])],
           "valuation_visible": financial, "simulation_only": True,
           "_links": [_link("Item", row["item_code"]) for row in (consumed + produced)[:MAX_LINKS]]}
    if financial:
        out.update(_pick(raw, ("total_consomme", "total_obtenu", "ecart_valeur", "alertes", "valide")))
    else:
        out.update(alertes=native.alertes_stock(raw.get("consommes", [])), review_required=True)
    return out


def _article_valuation(args, context):
    native = _module("analyse_articles")
    native._guard()
    code = _value(args, context, "item_code")
    if code:
        _require_read("Item", code)
    search = code or _value(args, context, "search")
    group = _value(args, context, "group")
    if not search and not group:
        raise Unavailable("Précisez un article ou une famille pour analyser les prix.")
    raw = native.get_analysis(search=search, item_group=group, start=0, page_length=MAX_ROWS + 1)
    rows = [row for row in raw.get("rows", []) if _read("Item", row.get("item_code")) and (not code or row.get("item_code") == code)]
    return {"rows": rows[:MAX_ROWS], "price_lists": raw.get("price_lists", []),
            "limited": raw.get("total", len(rows)) > MAX_ROWS, "limit": MAX_ROWS,
            "_links": [_link("Item", row["item_code"]) for row in rows[:MAX_LINKS]]}


def _document(doctype, name, warehouse=None):
    _require_read(doctype, name)
    doc = frappe.get_doc(doctype, name)
    if doctype == "Facture Achat a Saisir":
        selected = warehouse or _imposed()
        if selected:
            matched = False
            for field, target in (("purchase_receipt", "Purchase Receipt"), ("purchase_order", "Purchase Order"), ("purchase_invoice", "Purchase Invoice")):
                if doc.get(field):
                    try:
                        _document(target, doc.get(field), selected)
                        matched = True
                        break
                    except (Unavailable, frappe.PermissionError, frappe.DoesNotExistError):
                        continue
            if not matched:
                raise Unavailable("L’entrepôt de cette capture ne peut pas être confirmé dans votre périmètre.")
    else:
        imposed = _imposed()
        names = {row["name"] for row in _warehouses(include_inactive=True)[0]}
        warehouses = {row.get("warehouse") for row in (doc.get("items") or []) if row.get("warehouse")}
        if imposed and (not warehouses or warehouses != {imposed}):
            raise Unavailable("Cette pièce sort du périmètre de votre entrepôt.")
        if warehouses - names or (warehouse and warehouse not in warehouses):
            raise Unavailable("Cette pièce sort du périmètre de votre entrepôt.")
    return doc


def _purchase_projection(doc):
    doctype = doc.doctype
    fields = ("name", "docstatus", "statut", "supplier", "fournisseur", "date_facture", "est_bl", "numero_facture", "numero_bl") \
        if doctype == "Facture Achat a Saisir" else ("name", "docstatus", "status", "supplier", "supplier_name", "transaction_date", "posting_date", "schedule_date", "per_received", "per_billed", "is_return", "update_stock")
    out = {"doctype": doctype, **{key: doc.get(key) for key in fields if doc.get(key) is not None}}
    if doctype in ("Purchase Order", "Purchase Receipt") and _sans_facture(doc):
        # Dit au modèle pourquoi une pièce fermée n'a pas de facture : ce n'est pas un oubli.
        out["achat_sans_facture"] = "Marqué « Achat sans facture » : aucune facture fournisseur n’est attendue, rien à traiter."
    out["items"] = [_pick(row, ("item_code", "item_name", "qty", "stock_qty", "uom", "warehouse", "received_qty", "schedule_date"))
                    for row in (doc.get("items") or [])[:MAX_ROWS] if not row.get("item_code") or _read("Item", row.get("item_code"))]
    out["limited"] = len(doc.get("items") or []) > MAX_ROWS or len(out["items"]) < min(len(doc.get("items") or []), MAX_ROWS)
    links = [_link(doctype, doc.name)]
    if doctype == "Facture Achat a Saisir":
        for field, target in (("purchase_order", "Purchase Order"), ("purchase_receipt", "Purchase Receipt"), ("purchase_invoice", "Purchase Invoice")):
            if doc.get(field):
                try:
                    linked = _document(target, doc.get(field))
                except (Unavailable, frappe.PermissionError, frappe.DoesNotExistError):
                    continue
                out[field] = {"name": linked.name, "docstatus": linked.docstatus, "status": linked.get("status")}
                links.append(_link(target, linked.name))
    out["_links"] = links
    return out


def _purchase_documents(args, context):
    doctype = args.get("doctype") or (context.get("doctype") if context.get("doctype") in PURCHASE_TYPES else None)
    name = args.get("name") or (context.get("name") if doctype == context.get("doctype") else None)
    supplier = _value(args, context, "supplier")
    warehouse = _value(args, context, "warehouse")
    if warehouse:
        _warehouse_check(warehouse)
    doctypes = [doctype] if doctype else [dt for dt in PURCHASE_TYPES if _read(dt)]
    results, links, limited = [], [], False
    for dt in doctypes:
        _require_read(dt)
        filters = {"name": name} if name else {"docstatus": ["<", 2]}
        if supplier:
            filters["supplier"] = supplier
        status = _value(args, context, "status")
        if status:
            filters["statut" if dt == "Facture Achat a Saisir" else "status"] = status
        rows = frappe.get_list(dt, filters=filters, fields=["name"], order_by="modified desc", page_length=MAX_ROWS + 1)
        limited = limited or len(rows) > MAX_ROWS
        for row in rows[:MAX_ROWS]:
            try:
                doc = _document(dt, row["name"], warehouse)
            except (Unavailable, frappe.PermissionError, frappe.DoesNotExistError):
                limited = True
                continue
            result = _purchase_projection(doc)
            links.extend(result.pop("_links"))
            results.append(result)
    return {"documents": results[:MAX_ROWS], "limited": limited or len(results) > MAX_ROWS,
            "limit": MAX_ROWS, "financial_values_included": False, "_links": links}


def _sans_facture(doc):
    """Commande ou réception d'un achat marqué « sans facture » (achat_sans_facture.py). Une lecture impossible ne
    cache jamais un rappel : dans le doute, la pièce reste à traiter."""
    try:
        from customization_app import achat_sans_facture
        return achat_sans_facture.sans_facture(doc)
    except Exception:
        return False


def _pending(doc):
    """État réel avant d'émettre un rappel ; les soumis ne sont jamais des brouillons."""
    if doc.get("docstatus") == 2 or doc.get("status") in CLOSED or doc.get("statut") in CLOSED:
        return None
    # « Achat sans facture » (bouton de la commande d'achat, 30/11/2026) : aucune facture n'est attendue, la
    # commande et ses réceptions ne sont plus à traiter — même si quelqu'un les a rouvertes à la main.
    if doc.doctype in ("Purchase Order", "Purchase Receipt") and _sans_facture(doc):
        return None
    if doc.doctype == "Facture Achat a Saisir":
        if doc.get("statut") != "À saisir":
            return None
        # La facture prime, puis la réception, puis la commande. Une pièce liée
        # inaccessible ne donne lieu à aucune déduction sur son état.
        for field, dt in (("purchase_invoice", "Purchase Invoice"), ("purchase_receipt", "Purchase Receipt"), ("purchase_order", "Purchase Order")):
            if not doc.get(field):
                continue
            try:
                linked = _document(dt, doc.get(field))
            except (Unavailable, frappe.PermissionError, frappe.DoesNotExistError):
                return None
            if linked.get("docstatus") == 2:
                continue
            if linked.get("status") in CLOSED:
                return None
            if linked.get("docstatus") == 0:
                return "purchase_draft", "Terminer le brouillon d’achat", "Une pièce liée existe déjà ; reprendre son brouillon.", linked
            if dt == "Purchase Invoice":
                return None
            if dt == "Purchase Receipt":
                if float(linked.get("per_billed") or 0) >= 100 or linked.get("is_return") \
                        or _sans_facture(linked):
                    return None
                return "invoice_missing", "Préparer la facture fournisseur", "La réception est validée : ne pas réceptionner une seconde fois.", linked
            # Le BL capturé ne prouve pas que la réception ERP est validée.
            # Appliquer exactement la même étape que sur la commande elle-même.
            return _pending(linked)
        return "capture_pending", "Saisir la pièce d’achat capturée", "La capture de caisse est encore « À saisir » sans pièce active liée.", doc
    if doc.get("docstatus") == 0:
        return "purchase_draft", "Terminer le brouillon d’achat", "Ce brouillon n’est pas encore validé.", doc
    if doc.get("docstatus") != 1 or doc.get("is_return"):
        return None
    if doc.doctype == "Purchase Order":
        if float(doc.get("per_received") or 0) < 100:
            return "receipt_pending", "Vérifier la réception attendue", "Commande active partiellement ou non réceptionnée ; contrôler les réceptions existantes.", doc
        if float(doc.get("per_billed") or 0) < 100:
            return "invoice_missing", "Préparer la facture fournisseur", "La commande est réceptionnée ; facturation encore incomplète.", doc
    if doc.doctype == "Purchase Receipt" and float(doc.get("per_billed") or 0) < 100:
        return "invoice_missing", "Préparer la facture fournisseur", "La réception est validée : ne pas réceptionner une seconde fois.", doc
    return None


def _reminder_in_period(doc):
    value = doc.get(REMINDER_DATE_FIELDS[doc.doctype])
    # Une date absente ne devient pas la date du jour ; une modification récente
    # ne doit pas faire remonter une ancienne pièce dans les rappels.
    if not value:
        return False
    try:
        return date.fromisoformat(str(value)[:10]) >= date.fromisoformat(REMINDER_START_DATE)
    except (TypeError, ValueError):
        return False


def _reminder_link_name(doctype, name, field):
    if not name:
        return None
    # Le lien appartient à une pièce déjà autorisée ; ne lire son libellé
    # dans une autre fiche que si cette fiche est elle-même accessible.
    if _read(doctype, name):
        return frappe.db.get_value(doctype, name, field) or name
    return name


def _reminder_identity(doc):
    """Identité de la pièce réellement visée, sans montants ni autres champs liés."""
    labels = {"Verification Stock": "Vérification de stock", "Inventaire Magasin": "Inventaire magasin",
              "Stock Entry": "Transfert de stock", "Purchase Order": "Commande fournisseur",
              "Purchase Receipt": "Réception fournisseur", "Purchase Invoice": "Facture fournisseur",
              "Facture Achat a Saisir": "BL à saisir" if doc.get("est_bl") else "Facture à saisir"}
    metadata = []

    def add(label, value):
        if value is not None and str(value).strip():
            value = str(value).strip()
            metadata.append({"label": label, "value": value if len(value) <= 280 else value[:277] + "…"})

    def add_date(label, value):
        if value:
            add(label, getdate(value).strftime("%d/%m/%Y"))

    if doc.doctype == "Verification Stock":
        add("Stock vérifié", doc.get("entrepot"))
        add("Employé", _reminder_link_name("Employee", doc.get("employe"), "employee_name") or "Non renseigné")
        add("Responsable", _reminder_link_name("Employee", doc.get("responsable"), "employee_name") or "Non renseigné")
        add_date("Date prévue", doc.get("date"))
    elif doc.doctype == "Inventaire Magasin":
        add("Entrepôt", doc.get("entrepot"))
        add("Ouvert par", _reminder_link_name("User", doc.get("ouvert_par"), "full_name"))
        add_date("Date", doc.get("date"))
    elif doc.doctype == "Stock Entry":
        for label, header, line_field in (("Départ", "from_warehouse", "s_warehouse"),
                                          ("Destination", "to_warehouse", "t_warehouse")):
            add(label, doc.get(header) or ", ".join(sorted({row.get(line_field) for row in (doc.get("items") or []) if row.get(line_field)})))
        field = _module("stock_entrepots").CHAMP_VALIDEUR
        add("Employé concerné", _reminder_link_name("Employee", doc.get(field), "employee_name"))
        add_date("Date", doc.get("posting_date"))
    elif doc.doctype in PURCHASE_TYPES:
        supplier = doc.get("supplier_name") or doc.get("fournisseur") or _reminder_link_name("Supplier", doc.get("supplier"), "supplier_name")
        add("Fournisseur", supplier or "Non renseigné")
        date_field, date_label = {"Purchase Order": ("transaction_date", "Date de commande"),
                                  "Purchase Receipt": ("posting_date", "Date de réception"),
                                  "Purchase Invoice": ("posting_date", "Date comptable"),
                                  "Facture Achat a Saisir": ("date_facture", "Date de la pièce")}[doc.doctype]
        add_date(date_label, doc.get(date_field))
        add("N° facture fournisseur", doc.get("numero_facture") or doc.get("bill_no"))
        add("N° BL fournisseur", doc.get("numero_bl"))
    return {"document_label": labels.get(doc.doctype, doc.doctype), "metadata": metadata}


def _stock_reminder_rows(context):
    """Petites lectures des états existants, jamais les endpoints qui actualisent."""
    if not (_allowed("stock") or _allowed("inventory")):
        return [], False
    S = _module("stock_entrepots")
    names = {row["name"] for row in _warehouses()[0]}
    selected = _value({}, context, "warehouse")
    all_names = set(names)
    if selected:
        names = {_warehouse_check(selected, names)}
    items, limited = [], False
    def add(doc, kind, label, detail):
        if len(items) >= 8:
            return
        items.append({"id": ":".join((doc.doctype, doc.name, kind)), "label": label, "detail": detail,
                      "doctype": doc.doctype, "name": doc.name, "kind": kind,
                      **_reminder_identity(doc),
                      "route": "/app/" + frappe.scrub(doc.doctype).replace("_", "-") + "/" + quote(doc.name, safe="")})
    for doctype, enabled, statuses in (
            ("Inventaire Magasin", _allowed("inventory"), ["En cours"]),
            ("Verification Stock", _allowed("verification"), ["En cours", "À valider", "À confirmer"])):
        if not enabled:
            continue
        rows = frappe.get_list(doctype, filters={"statut": ["in", statuses], "entrepot": ["in", sorted(names)],
                                                REMINDER_DATE_FIELDS[doctype]: [">=", REMINDER_START_DATE]},
                               fields=["name"], order_by="modified asc", page_length=9)
        limited = limited or len(rows) > 8
        for row in rows[:8]:
            try:
                _require_read(doctype, row["name"])
                doc = frappe.get_doc(doctype, row["name"])
                if doc.get("statut") not in statuses or doc.get("entrepot") not in names or not _reminder_in_period(doc):
                    continue
                if doctype == "Verification Stock":
                    S._acces_verification(doc.entrepot)
                    detail = "Étape actuelle : " + doc.statut + ". Les quantités affichées sont celles de la fiche enregistrée."
                    add(doc, "stock_verification", "Suivre la vérification de stock", detail)
                else:
                    _module("inventaire_magasin")._acces()
                    add(doc, "inventory_open", "Poursuivre l’inventaire ouvert", "La fiche d’inventaire est encore en cours.")
            except (Unavailable, frappe.PermissionError, frappe.DoesNotExistError):
                limited = True
    if _allowed("stock") and _read("Stock Entry") and S._champs_validation():
        S._lecture()
        responsible, employee = S.est_responsable(), S._mon_employe()
        if responsible or employee:
            filters = {"purpose": "Material Transfer", "docstatus": 0, S.CHAMP_VALIDEUR: ["is", "set"],
                       REMINDER_DATE_FIELDS["Stock Entry"]: [">=", REMINDER_START_DATE]}
            if not responsible:
                filters[S.CHAMP_VALIDEUR] = employee.name
            rows = frappe.get_list("Stock Entry", filters=filters, fields=["name"], order_by="creation asc", page_length=9)
            limited = limited or len(rows) > 8
            for row in rows[:8]:
                try:
                    _require_read("Stock Entry", row["name"])
                    doc = frappe.get_doc("Stock Entry", row["name"])
                    if doc.docstatus != 0 or doc.get("purpose") != "Material Transfer" or not _reminder_in_period(doc):
                        continue
                    warehouses = {doc.get(field) for field in ("from_warehouse", "to_warehouse") if doc.get(field)}
                    warehouses |= {line.get(field) for line in (doc.get("items") or []) for field in ("s_warehouse", "t_warehouse") if line.get(field)}
                    if not warehouses or warehouses - all_names or (selected and selected not in warehouses):
                        continue
                    tour = S._tour(doc)
                    if S._a_moi(tour, doc.get(S.CHAMP_VALIDEUR), responsible, employee):
                        add(doc, "transfer_review", "Examiner le transfert en attente", "Votre tour de validation ; le transfert reste en brouillon et n’a pas déplacé le stock.")
                except (Unavailable, frappe.PermissionError, frappe.DoesNotExistError):
                    limited = True
    # La limite s'applique au groupe de rappels stock, indépendamment des achats.
    return items, limited or len(items) >= 8


def reminders(context=None):
    """Rappels de lecture, comptes des éléments affichés seulement (pas de total global)."""
    ctx = _context(context)
    items, seen, limited = [], set(), False
    if not _allowed("reminders"):
        return {"items": [], "counts": {}, "count_scope": "shown", "limited": False, "links": [],
                "start_date": REMINDER_START_DATE}
    items, limited = _stock_reminder_rows(ctx)
    seen = {(row["doctype"], row["name"], row["kind"]) for row in items}
    for doctype in PURCHASE_TYPES:
        if not _read(doctype):
            continue
        filters = {"docstatus": ["<", 2], REMINDER_DATE_FIELDS[doctype]: [">=", REMINDER_START_DATE]}
        if doctype == "Facture Achat a Saisir":
            filters["statut"] = "À saisir"
        elif doctype == "Purchase Invoice":
            filters["docstatus"] = 0
        else:
            filters["status"] = ["not in", sorted(CLOSED)]
        if ctx.get("supplier"):
            filters["supplier"] = ctx["supplier"]
        rows = frappe.get_list(doctype, filters=filters, fields=["name"], order_by="modified desc", page_length=MAX_ROWS + 1)
        limited = limited or len(rows) > MAX_ROWS
        for row in rows[:MAX_ROWS]:
            try:
                doc = _document(doctype, row["name"], _value({}, ctx, "warehouse"))
                if not _reminder_in_period(doc):
                    continue
                pending = _pending(doc)
            except (Unavailable, frappe.PermissionError, frappe.DoesNotExistError):
                limited = True
                continue
            if not pending:
                continue
            kind, label, detail, target = pending
            if not _reminder_in_period(target):
                continue
            key = (target.doctype, target.name, kind)
            if key in seen:
                continue
            seen.add(key)
            if len(items) >= MAX_ROWS:
                limited = True
                continue
            items.append({"id": ":".join(key), "label": label, "detail": detail,
                          "doctype": target.doctype, "name": target.name, "kind": kind,
                          **_reminder_identity(target),
                          "route": "/app/" + frappe.scrub(target.doctype).replace("_", "-") + "/" + quote(target.name, safe="")})
    return {"items": items, "counts": dict(Counter(row["kind"] for row in items)), "count_scope": "shown",
            "limited": limited, "limit": MAX_ROWS, "start_date": REMINDER_START_DATE,
            "links": _links([_link(row["doctype"], row["name"], row["label"]) for row in items[:MAX_LINKS]])}


def _pending_reminders(args, context):
    out = reminders(context)
    out["_links"] = out.pop("links")
    return out


def _bounded(value, state, depth=0):
    if depth > 8:
        state["limited"] = True
        return None
    if isinstance(value, dict):
        if len(value) > 40:
            state["limited"] = True
        return {str(k): _bounded(v, state, depth + 1) for k, v in list(value.items())[:40]}
    if isinstance(value, (list, tuple, set)):
        if len(value) > MAX_ROWS:
            state["limited"] = True
        return [_bounded(v, state, depth + 1) for v in list(value)[:MAX_ROWS]]
    if isinstance(value, str):
        if len(value) > 1000:
            state["limited"] = True
        return value[:1000]
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value) if value.is_finite() else None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, (int, float, bool)):
        return value
    return str(value)[:1000]


def execute(name, args, context=None):
    """Exécution bornée. Aucun nom de fonction, type de pièce ou champ libre exécutable."""
    try:
        spec = next((row for row in _SPECS if row[0] == name), None)
        if not spec or not _allowed(spec[1]):
            raise Unavailable("Cet outil n’est pas disponible avec vos droits actuels.")
        _validate(args, _schema(spec[3], spec[4]))
        ctx = _context(context)
        data = globals()["_" + name](args, ctx)
        links = _links(data.pop("_links", []))
        state = {"limited": bool(data.get("limited"))}
        data = _bounded(data, state)
        if len(json.dumps(data, ensure_ascii=False).encode()) > MAX_BYTES:
            data = {"selection_required": True, "message": "Résultat trop large. Précisez un article, un document ou un entrepôt."}
            state["limited"] = True
        return {"ok": True, "tool": name, "data": data, "links": links, "limited": state["limited"]}
    except Unavailable as exc:
        return {"ok": False, "tool": name, "unavailable": True, "message": str(exc), "links": [], "limited": False}
    except (frappe.PermissionError, frappe.DoesNotExistError):
        return {"ok": False, "tool": name, "unavailable": True, "message": "Lecture indisponible dans votre périmètre autorisé.", "links": [], "limited": False}
    except (ValueError, TypeError):
        return {"ok": False, "tool": name, "unavailable": True, "message": "Vérifiez les dates et paramètres de la sélection.", "links": [], "limited": False}
    except Exception:
        # Une lecture métier indisponible ne révèle ni SQL ni paramètres privés.
        return {"ok": False, "tool": name, "unavailable": True, "message": "La lecture est momentanément indisponible. Réessayez depuis l’écran concerné.", "links": [], "limited": False}
