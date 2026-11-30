"""Sources logistiques de l'import : aucune cotation ni écriture de stock.

Les listes LCI restent des intentions tant qu'un gestionnaire n'a pas confirmé
un lot. Les dates du plan LCI sont des départs, jamais des réceptions.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import defaultdict
from uuid import uuid4

import frappe
from frappe import _
from frappe.utils import flt, getdate, now_datetime, nowdate

DOCTYPE = "Arrivage Import Pilotage"
ROLE = "Pilotage stock achats"
MANAGERS = {"Administrator", "koubaawassim@gmail.com"}
STATUSES = ("À confirmer", "Confirmé", "Expédié", "En douane", "Réceptionné", "Annulé")
FIRM_STATUSES = {"Confirmé", "Expédié", "En douane"}
EPS = 0.000001
TRACKING_FIELDS = ["name", "source_key", "source_list", "source_line", "container_no", "source_version",
    "item_code", "warehouse", "status", "confirmed_qty", "received_qty", "available_date",
    "purchase_order", "purchase_order_item", "modified"]
EDITABLE = ("warehouse", "status", "confirmed_qty", "received_qty", "available_date", "purchase_order", "purchase_order_item")


def _access():
    from customization_app.pilotage_stock import _access as access
    access()


def _manage():
    if frappe.session.user not in MANAGERS or not _read_scope(frappe.session.user):
        frappe.throw(_("Seuls Wassim et Administrator peuvent confirmer ou modifier un arrivage import."), frappe.PermissionError)


def _read_scope(user):
    return user == "Administrator" or ROLE in frappe.get_roles(user)


def permission_query_conditions(user=None):
    """La liste native applique le même périmètre que les API du dashboard."""
    return "" if _read_scope(user or frappe.session.user) else "1=0"


def has_permission(doc, ptype=None, user=None, debug=False):
    """Restriction native ; les permissions des rôles restent nécessaires."""
    user = user or frappe.session.user
    if not _read_scope(user):
        return False
    if ptype in (None, "read", "report", "select", "print", "export", "email"):
        return True
    return user in MANAGERS


def source_key(source_list, source_line, container_no):
    return hashlib.sha256(json.dumps([source_list, source_line, int(container_no)], ensure_ascii=False).encode()).hexdigest()[:32]


def _version(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _number(value, label="Quantité"):
    try:
        result = float(value if value not in (None, "") else 0)
    except (ValueError, TypeError, OverflowError):
        result = float("nan")
    if not math.isfinite(result) or result < 0:
        frappe.throw(_("{0} doit être un nombre fini positif ou nul.").format(label))
    return result


def _date(value):
    if not value:
        return None
    try:
        return str(getdate(value))
    except (TypeError, ValueError, OverflowError):
        return None


def _decode_parts(raw):
    if not raw:
        return []
    parts = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(parts, list) or any(not isinstance(part, dict) for part in parts):
        raise ValueError("Répartition invalide")
    return parts


def build_source_lines(headers, rows, items, conversions, bundle_codes, containers):
    """Projection PURE des seuls champs logistiques sélectionnés par SQL.

    Une source par ligne/conteneur ; le reliquat non réparti est le conteneur0.
    Aucun article additionnel ni parent d'ensemble n'est transformé implicitement.
    """
    out = []
    for row in rows:
        header = headers.get(row["parent"])
        if not header:
            continue
        code = row.get("item_code") or None
        item = items.get(code, {})
        blocking, warnings = [], []
        if header.get("docstatus") == 2:
            blocking.append("Liste source annulée.")
        if row.get("decision") == "Abandonné":
            blocking.append("Ligne abandonnée dans la liste source.")
        if not code or not item:
            blocking.append("Article libre ou absent du catalogue : rapprochement requis.")
        elif item.get("disabled") or not item.get("is_stock_item") or code in bundle_codes:
            blocking.append("Article désactivé, non stocké ou parent d'ensemble : aucune entrée physique déduite.")
        if row.get("has_additional"):
            warnings.append("Articles additionnels exclus : leur rapprochement physique doit être traité séparément.")
        unit = row.get("uom") or ""
        factor = 1.0 if unit and unit == item.get("stock_uom") else conversions.get((code, unit))
        if not factor or not math.isfinite(float(factor)) or float(factor) <= 0:
            factor = None
            blocking.append("Unité source sans conversion connue vers l'unité de stock.")
        try:
            retained = _number(row.get("qty_cible") or row.get("qty"), "Quantité retenue")
            parts = _decode_parts(row.get("repartition_conteneurs"))
            allocations = defaultdict(float)
            for part in parts:
                no = _number(part.get("no"), "Numéro de conteneur")
                if no < 1 or no != int(no) or int(no) not in containers.get(row["parent"], {}):
                    raise ValueError("Conteneur absent du plan")
                allocations[int(no)] += _number(part.get("qty"))
            total = sum(allocations.values())
            if total > retained + EPS:
                raise ValueError("Répartition supérieure à la quantité retenue")
            if not allocations or retained - total > EPS:
                allocations[0] = max(retained - total, 0)
        except (ValueError, TypeError, frappe.ValidationError):
            retained, allocations = None, {0: None}
            blocking.append("Quantité ou répartition des conteneurs incohérente : corriger la liste source.")
        if header.get("invalid_plan"):
            blocking.append("Plan de conteneurs illisible.")
        for no, quantity in sorted(allocations.items()):
            own_blocking = list(blocking)
            planned = flt(quantity * factor, 6) if quantity is not None and factor else None
            if planned is not None and item.get("whole"):
                if abs(planned - round(planned)) > EPS:
                    own_blocking.append("La quantité convertie doit être entière dans l'unité de stock.")
                else:
                    planned = float(round(planned))
            departure = containers.get(row["parent"], {}).get(no) if no else None
            key = source_key(row["parent"], row["name"], no)
            signature = {"key": key, "item": code, "item_valid": not bool(blocking), "unit": unit, "factor": factor, "whole": item.get("whole"),
                "retained": retained, "allocations": dict(allocations), "departure": departure,
                "decision": row.get("decision"), "status": header.get("statut"), "docstatus": header.get("docstatus")}
            out.append({"source_key": key, "source_version": _version(signature), "source_list": row["parent"],
                "source_line": row["name"], "container_no": no, "item_code": code,
                "item_name": item.get("item_name") or row.get("item_name") or code or "Article à rapprocher",
                "uom": item.get("stock_uom"), "source_uom": unit, "conversion_factor": factor,
                "source_status": header.get("statut"), "planned_qty": planned, "departure_date": departure,
                "plannable": not own_blocking, "blocking_issues": own_blocking, "issues": own_blocking + warnings,
                "whole": bool(item.get("whole"))})
    return out


def _read_sources(lock=False):
    # JSON_TABLE projette uniquement no/date. Ni montant du conteneur, ni prix,
    # ni texte de négociation ne sont lus par cette source du dashboard.
    suffix = " FOR UPDATE" if lock else ""
    headers = frappe.db.sql("""select name,statut,docstatus,date_commande,modified,fournisseur as supplier,
        case when ifnull(trim(plan_conteneurs),'')!='' and not json_valid(plan_conteneurs) then 1 else 0 end as invalid_plan
        from `tabListe Commande Import` order by name""" + suffix, as_dict=True)
    containers = defaultdict(dict)
    headers_by_name = {h.name: h for h in headers}
    for c in frappe.db.sql("""select l.name,j.container_no,j.departure_date
        from `tabListe Commande Import` l,
        JSON_TABLE(case when json_valid(l.plan_conteneurs) then l.plan_conteneurs else '{}' end,
          '$.conteneurs[*]' columns(container_no int path '$.no' null on error,
          departure_date varchar(32) path '$.date' null on error)) j""", as_dict=True):
        if c.container_no and c.container_no > 0 and c.container_no not in containers[c.name]:
            containers[c.name][c.container_no] = _date(c.departure_date)
        else:
            headers_by_name[c.name]["invalid_plan"] = 1
    rows = frappe.db.sql("""select name,parent,modified,item_code,item_name,uom,qty,qty_cible,decision,repartition_conteneurs,
        case when ifnull(trim(articles_additionnels),'') not in ('','[]','{}','null') then 1 else 0 end as has_additional
        from `tabListe Commande Import Article` where parenttype='Liste Commande Import' order by parent,idx""" + suffix, as_dict=True)
    codes = {r.item_code for r in rows if r.item_code}
    whole = set(frappe.get_all("UOM", filters={"must_be_whole_number": 1}, pluck="name"))
    items = {i.item_code: dict(i, whole=i.stock_uom in whole) for i in frappe.get_all("Item",
        filters={"name": ["in", list(codes)]}, fields=["name as item_code", "item_name", "stock_uom", "disabled", "is_stock_item"])} if codes else {}
    conversions = {(r.parent, r.uom): flt(r.conversion_factor) for r in frappe.get_all("UOM Conversion Detail",
        filters={"parenttype": "Item", "parent": ["in", list(codes)]}, fields=["parent", "uom", "conversion_factor"])} if codes else {}
    bundles = set(frappe.get_all("Product Bundle", pluck="new_item_code"))
    by_name = {h.name: h for h in headers}
    sources = build_source_lines(by_name, rows, items, conversions, bundles, containers)
    for header in headers:
        own_rows = [row for row in rows if row.parent == header.name]
        header["source_line_count"] = len({row.name for row in own_rows})
        header["item_count"] = len({row.item_code for row in own_rows if row.item_code})
        header["unallocated_line_count"] = len({line["source_line"] for line in sources
            if line["source_list"] == header.name and line["container_no"] == 0})
        header["containers"] = [{"no": no, "departure_date": date}
            for no, date in sorted(containers.get(header.name, {}).items())]
    return sources, headers


def _warehouse_valid(warehouse):
    from customization_app.stock_entrepots import _societe, categorie
    w = frappe.db.get_value("Warehouse", warehouse, ["disabled", "is_group", "company"], as_dict=True) if warehouse else None
    return bool(w and not w.disabled and not w.is_group and w.company == _societe() and categorie(warehouse) != "Articles défectueux")


def _po_line(purchase_order, purchase_order_item, item_code, warehouse, lock=False):
    from customization_app.stock_entrepots import _societe
    rows = frappe.db.sql("""select i.name,i.parent,i.item_code,i.warehouse,i.qty,i.stock_qty,i.received_qty,
        i.conversion_factor,i.schedule_date,i.delivered_by_supplier,p.docstatus,p.status,p.company
        from `tabPurchase Order Item` i join `tabPurchase Order` p on p.name=i.parent
        where i.name=%s and p.name=%s""" + (" FOR UPDATE" if lock else ""), (purchase_order_item, purchase_order), as_dict=True)
    if not rows:
        return None
    r = rows[0]
    if r.docstatus != 1 or r.status in ("Closed", "Cancelled") or r.company != _societe() or r.item_code != item_code or r.warehouse != warehouse or r.delivered_by_supplier:
        return None
    factor = flt(r.stock_qty) / flt(r.qty) if flt(r.qty) > 0 else flt(r.conversion_factor)
    r["remaining_qty"] = flt(max(flt(r.qty) - flt(r.received_qty), 0) * max(factor, 0), 6)
    return r


def _tracking_rows(lock=False):
    if not frappe.db.table_exists(DOCTYPE):
        return []
    return frappe.db.sql("select " + ",".join("`" + f + "`" for f in TRACKING_FIELDS) +
        " from `tabArrivage Import Pilotage` order by name" + (" FOR UPDATE" if lock else ""), as_dict=True)


def _merge_tracking(source, tracking):
    line = dict(source)
    line["issues"] = list(source.get("issues") or [])
    line.update(warehouse=None, status="À confirmer", confirmed_qty=0.0, received_qty=0.0,
        remaining_qty=0.0, tracked_remaining_qty=0.0, available_date=None, purchase_order=None,
        purchase_order_item=None, tracking_name=None, modified=None, po_remaining_qty=None, receipt_eligible=False)
    if not tracking:
        return line
    for field in ("warehouse", "status", "confirmed_qty", "received_qty", "available_date", "purchase_order", "purchase_order_item"):
        line[field] = tracking.get(field)
    line["tracking_name"], line["modified"] = tracking["name"], str(tracking["modified"])
    line["available_date"] = _date(line["available_date"])
    line["confirmed_qty"], line["received_qty"] = flt(line["confirmed_qty"], 6), flt(line["received_qty"], 6)
    remaining = flt(max(line["confirmed_qty"] - line["received_qty"], 0), 6)
    line["tracked_remaining_qty"] = remaining
    valid = bool(line.get("plannable"))
    if tracking.get("source_version") != source.get("source_version"):
        valid = False
        line["issues"].append("Source LCI modifiée depuis la confirmation : revalidation nécessaire.")
    if line["confirmed_qty"] > flt(line.get("planned_qty")) + EPS or line["received_qty"] > line["confirmed_qty"] + EPS or tracking.get("item_code") != source.get("item_code"):
        valid = False
        line["issues"].append("Confirmation incompatible avec les quantités ou l'article de la source actuelle.")
    if not _warehouse_valid(line["warehouse"]):
        valid = False
        line["issues"].append("Entrepôt de destination absent ou inutilisable.")
    if line["purchase_order"] or line["purchase_order_item"]:
        po = _po_line(line["purchase_order"], line["purchase_order_item"], line["item_code"], line["warehouse"])
        if not po:
            valid = False
            remaining = 0.0
            line["issues"].append("Lien de commande fournisseur absent, fermé ou incompatible : aucun arrivage autonome ajouté.")
        else:
            line["po_remaining_qty"] = po.remaining_qty
            remaining = min(remaining, po.remaining_qty)
            if po.remaining_qty < line["tracked_remaining_qty"] - EPS:
                line["issues"].append("Reliquat borné par la commande fournisseur ; rapprocher le suivi logistique des réceptions réelles.")
    line["remaining_qty"] = 0.0 if line["status"] in ("Annulé", "Réceptionné") else remaining
    if not line["available_date"]:
        line["issues"].append("Date de disponibilité magasin à confirmer ; la date de départ ne la remplace pas.")
    if line["available_date"] and line.get("departure_date") and line["available_date"] < line["departure_date"]:
        valid = False
        line["issues"].append("Disponibilité magasin antérieure au départ prévu : dates à vérifier avant projection.")
    if line["available_date"] and line["available_date"] < nowdate() and line["status"] in FIRM_STATUSES:
        valid = False
        line["issues"].append("Disponibilité magasin dépassée : réception ou replanification à confirmer, sans décaler automatiquement la date.")
    line["receipt_eligible"] = bool(valid and line["status"] in FIRM_STATUSES and line["available_date"] and line["remaining_qty"] > EPS)
    return line


def build_list_summaries(headers, lines, supplier_names):
    """Résumé logistique pur : conteneurs du plan, lots distincts et suivi déclaré.

    Un conteneur vide reste dans le plan. Le compte des états décrit seulement
    le suivi logistique ; il n'atteste aucune réception de stock ERP.
    """
    summaries = []
    for header in headers:
        name = header["name"]
        own_lines = [line for line in lines if line["source_list"] == name]
        unique = {line["source_key"]: line for line in own_lines}
        containers = {}
        for entry in header.get("containers") or []:
            no = entry.get("no")
            if isinstance(no, int) and not isinstance(no, bool) and no > 0:
                containers.setdefault(no, {"no": no, "departure_date": entry.get("departure_date") or None})
        statuses = {status: 0 for status in STATUSES}
        for line in unique.values():
            status = line.get("status") or "À confirmer"
            statuses[status] = statuses.get(status, 0) + 1
        supplier = header.get("supplier") or None
        summaries.append({"name": name, "source_list": name, "status": header.get("statut"),
            "date": str(header["date_commande"]) if header.get("date_commande") else None,
            "modified": str(header.get("modified")), "supplier": supplier,
            "supplier_name": supplier_names.get(supplier) if supplier else None,
            "container_count": None if header.get("invalid_plan") else len(containers),
            "containers": [containers[no] for no in sorted(containers)],
            "source_line_count": header.get("source_line_count", len({line["source_line"] for line in own_lines})),
            "item_count": header.get("item_count", len({line["item_code"] for line in own_lines if line.get("item_code")})),
            "allocation_count": len(unique),
            "unallocated_line_count": header.get("unallocated_line_count", len({line["source_line"] for line in own_lines if line.get("container_no") == 0})),
            "tracked_count": sum(bool(line.get("tracking_name") or line.get("container_tracking_name")) for line in unique.values()),
            "status_counts": statuses, "line_count": len(own_lines),
            "plannable_count": sum(bool(line.get("plannable")) for line in unique.values())})
    return summaries


def load_import_sources():
    _access()
    sources, headers = _read_sources()
    tracking = {r.source_key: r for r in _tracking_rows()}
    from customization_app.pilotage_import_containers import apply_container_tracking, decorate_orphan
    lines, container_summaries = apply_container_tracking(sources, headers, tracking)
    for source in sources:
        tracking.pop(source["source_key"], None)
    for record in tracking.values():
        # Une ligne supprimée ou une ancienne répartition ne doit pas disparaître
        # silencieusement ni continuer à alimenter la projection.
        source = {"source_key": record.source_key, "source_version": None, "source_list": record.source_list,
            "source_line": record.source_line, "container_no": record.container_no, "item_code": record.item_code,
            "item_name": record.item_code, "uom": None, "planned_qty": None, "departure_date": None,
            "plannable": False, "blocking_issues": ["Ligne ou conteneur disparu de la source LCI."],
            "issues": ["Ligne ou conteneur disparu de la source LCI."], "source_status": None}
        lines.append(decorate_orphan(_merge_tracking(source, record), container_summaries))
    by_po = defaultdict(list)
    for line in lines:
        if line.get("purchase_order_item") and line["status"] not in ("Annulé", "Réceptionné"):
            by_po[line["purchase_order_item"]].append(line)
    for lots in by_po.values():
        known = [line["po_remaining_qty"] for line in lots if line["po_remaining_qty"] is not None]
        if known and sum(line["tracked_remaining_qty"] for line in lots) > min(known) + EPS:
            for line in lots:
                line["receipt_eligible"] = False
                line["issues"].append("Les lots liés dépassent ensemble le reliquat PO actuel : rapprocher les réceptions avant de dater ces arrivages.")
    suppliers = {header.supplier for header in headers if header.get("supplier")}
    supplier_names = {supplier.name: supplier.supplier_name or None for supplier in frappe.get_all("Supplier",
        filters={"name": ["in", list(suppliers)]}, fields=["name", "supplier_name"])} if suppliers else {}
    summaries = build_list_summaries(headers, lines, supplier_names)
    for summary in summaries:
        summary["can_open_source"] = bool(frappe.has_permission(
            "Liste Commande Import", "read", doc=summary["source_list"]))
        for container in summary["containers"]:
            container.update(container_summaries.get((summary["source_list"], container["no"]), {}))
    return {"lines": lines, "lists": summaries, "can_manage": frappe.session.user in MANAGERS,
        "as_of": str(now_datetime()), "notice": "Suivi logistique uniquement : aucune quantité reçue ici ne crée un mouvement de stock."}


@frappe.whitelist()
def get_import_sources():
    return load_import_sources()


def validate_tracking(doc):
    """Garde native, y compris pour une sauvegarde qui contournerait l'endpoint."""
    _manage()
    before = doc.get_doc_before_save()
    container = _number(doc.container_no, "Conteneur")
    if container != int(container):
        frappe.throw(_("Le numéro de conteneur doit être entier."))
    expected_key = source_key(doc.source_list, doc.source_line, container)
    if doc.source_key != expected_key or doc.name != "AIP-" + expected_key:
        frappe.throw(_("Identité de la source import invalide."))
    if before and any(before.get(field) != doc.get(field) for field in ("source_key", "source_list", "source_line", "container_no", "item_code")):
        frappe.throw(_("L'identité d'un arrivage existant ne peut pas être changée."))
    if doc.status not in STATUSES:
        frappe.throw(_("État logistique invalide."))
    confirmed, received = _number(doc.confirmed_qty, "Quantité confirmée"), _number(doc.received_qty, "Quantité reçue")
    if received > confirmed + EPS:
        frappe.throw(_("La quantité reçue ne peut pas dépasser la quantité confirmée."))
    doc.confirmed_qty, doc.received_qty = confirmed, received
    sources, source_headers = _read_sources(lock=True)
    source = next((line for line in sources if line["source_key"] == doc.source_key), None)
    cancelling = before and doc.status == "Annulé" and confirmed <= flt(before.confirmed_qty) + EPS
    if not source or not source["plannable"]:
        if not cancelling:
            frappe.throw(_("La ligne LCI doit identifier un article physique actif avec une quantité et une unité exploitables."))
    else:
        if doc.source_version != source["source_version"]:
            frappe.throw(_("La source LCI a changé. Actualisez et vérifiez le lot avant de confirmer."), frappe.TimestampMismatchError)
        if doc.item_code != source["item_code"] or confirmed > source["planned_qty"] + EPS:
            frappe.throw(_("L'article ou la quantité confirmée dépasse le lot prévu dans la source LCI."))
        if source["whole"] and any(abs(value - round(value)) > EPS for value in (confirmed, received)):
            frappe.throw(_("Les quantités doivent être entières dans l'unité de stock de cet article."))
        if source["whole"]:
            confirmed, received = float(round(confirmed)), float(round(received))
            doc.confirmed_qty, doc.received_qty = confirmed, received
    if doc.warehouse and not _warehouse_valid(doc.warehouse):
        frappe.throw(_("Choisissez un entrepôt actif de la société, hors stock défectueux."))
    if (confirmed > EPS or doc.status in FIRM_STATUSES or doc.status == "Réceptionné") and not doc.warehouse:
        frappe.throw(_("L'entrepôt de destination est obligatoire pour confirmer un lot."))
    if doc.status in FIRM_STATUSES and confirmed <= EPS:
        frappe.throw(_("Une confirmation nécessite une quantité strictement positive."))
    if doc.status == "Réceptionné" and (confirmed <= EPS or abs(confirmed - received) > EPS):
        frappe.throw(_("Un lot réceptionné doit avoir reçu toute sa quantité confirmée dans ce suivi logistique."))
    if doc.available_date:
        parsed = _date(doc.available_date)
        if not parsed:
            frappe.throw(_("Date de disponibilité magasin invalide."))
        doc.available_date = parsed
    if bool(doc.purchase_order) != bool(doc.purchase_order_item):
        frappe.throw(_("Renseignez ensemble la commande fournisseur et sa ligne."))
    if doc.purchase_order:
        po = _po_line(doc.purchase_order, doc.purchase_order_item, doc.item_code, doc.warehouse, lock=True)
        if not po and not cancelling:
            frappe.throw(_("La ligne d'achat doit être validée, ouverte, de la même société, du même article et du même entrepôt."))
        if po:
            records = {r.source_key: r for r in _tracking_rows(lock=True)}
            records.update(getattr(frappe.local, "pilotage_import_batch_records", None) or {})
            records[doc.source_key] = doc
            booked = sum(max(flt(record.get("confirmed_qty")) - flt(record.get("received_qty")), 0)
                for record in records.values() if record.get("purchase_order_item") == doc.purchase_order_item
                and record.get("status") not in ("Annulé", "Réceptionné"))
            if booked > po.remaining_qty + EPS:
                frappe.throw(_("Les lots rattachés dépassent le reliquat de cette ligne de commande fournisseur."))
    # Les confirmations de conteneurs disparus restent protégées contre une
    # réaffectation implicite de la même quantité à un nouveau conteneur.
    if source and not cancelling:
        records = {r.source_key: r for r in _tracking_rows(lock=True)}
        records.update(getattr(frappe.local, "pilotage_import_batch_records", None) or {})
        records[doc.source_key] = doc
        planned_total = sum(flt(line["planned_qty"]) for line in sources if line["source_line"] == doc.source_line)
        confirmed_total = sum(flt(record.get("confirmed_qty")) for record in records.values()
            if record.get("source_line") == doc.source_line and record.get("status") != "Annulé")
        if confirmed_total > planned_total + EPS:
            frappe.throw(_("Les confirmations de cette ligne dépassent sa quantité source actuelle ; annulez ou corrigez les anciens lots."))


def _parse_values(values):
    try:
        parsed = json.loads(values) if isinstance(values, str) else values
    except (TypeError, ValueError):
        frappe.throw(_("Valeurs de suivi illisibles."))
    return parsed


def _save_batch(values):
    _manage()
    parsed = _parse_values(values)
    if not isinstance(parsed, list) or not parsed or len(parsed) > 500 or any(not isinstance(value, dict) for value in parsed):
        frappe.throw(_("Transmettez entre 1 et 500 lots logistiques."))
    keys = [value.get("source_key") for value in parsed]
    if any(not isinstance(key, str) or len(key) != 32 for key in keys) or len(set(keys)) != len(keys):
        frappe.throw(_("Chaque lot doit posséder une identité source distincte."))
    point = "import_" + uuid4().hex
    frappe.db.savepoint(point)
    previous_batch = getattr(frappe.local, "pilotage_import_batch_records", None)
    try:
        sources, source_headers = _read_sources(lock=True)
        sources = {line["source_key"]: line for line in sources}
        docs = []
        for value in parsed:
            key, source = value["source_key"], sources.get(value["source_key"])
            name = "AIP-" + key
            exists = frappe.db.exists(DOCTYPE, name)
            if exists:
                doc = frappe.get_doc(DOCTYPE, name)
                if not value.get("modified") or str(doc.modified) != str(value["modified"]):
                    frappe.throw(_("Le suivi a été modifié. Actualisez avant de sauvegarder."), frappe.TimestampMismatchError)
                doc.check_permission("write")
            else:
                if value.get("modified"):
                    frappe.throw(_("Le suivi n'existe plus. Actualisez avant de sauvegarder."), frappe.TimestampMismatchError)
                if not source:
                    frappe.throw(_("Source import introuvable."))
                doc = frappe.new_doc(DOCTYPE)
                doc.update({field: source[field] for field in ("source_key", "source_list", "source_line", "container_no", "item_code")})
                doc.check_permission("create")
            for field in EDITABLE:
                if field in value:
                    doc.set(field, value[field] or None if field in ("warehouse", "available_date", "purchase_order", "purchase_order_item") else value[field])
            if value.get("source_version") or not (exists and not source and doc.status == "Annulé"):
                doc.source_version = value.get("source_version")
            if not doc.status:
                doc.status = "À confirmer"
            # Vérifier avant les conversions natives des champs Float.
            _number(doc.confirmed_qty, "Quantité confirmée")
            _number(doc.received_qty, "Quantité reçue")
            docs.append(doc)
        pending = {doc.source_key: doc for doc in docs}
        frappe.local.pilotage_import_batch_records = pending
        for doc in docs:
            doc.save()
        wanted = set(keys)
        refreshed = [line for line in load_import_sources()["lines"] if line["source_key"] in wanted]
        return {"lines": refreshed, "count": len(refreshed)}
    except Exception:
        frappe.db.rollback(save_point=point)
        raise
    finally:
        frappe.local.pilotage_import_batch_records = previous_batch


@frappe.whitelist(methods=["POST"])
def save_import_tracking(values):
    _manage()
    value = _parse_values(values)
    if not isinstance(value, dict):
        frappe.throw(_("Transmettez un lot logistique."))
    return _save_batch([value])["lines"][0]


@frappe.whitelist(methods=["POST"])
def save_import_tracking_batch(values):
    return _save_batch(values)


@frappe.whitelist()
def get_purchase_order_lines(purchase_order, item_code, warehouse):
    _manage()
    if any(not isinstance(value, str) or not value.strip() or len(value) > 140 for value in (purchase_order, item_code, warehouse)):
        frappe.throw(_("Indiquez une commande, un article et un entrepôt exacts."))
    if not _warehouse_valid(warehouse):
        frappe.throw(_("Entrepôt de destination inutilisable."))
    item = frappe.db.get_value("Item", item_code, ["disabled", "is_stock_item", "stock_uom"], as_dict=True)
    if not item or item.disabled or not item.is_stock_item or frappe.db.exists("Product Bundle", {"new_item_code": item_code}):
        frappe.throw(_("Choisissez un article actif suivi physiquement en stock."))
    frappe.has_permission("Purchase Order", "read", doc=purchase_order, throw=True)
    lines = []
    for name in frappe.get_all("Purchase Order Item", filters={"parent": purchase_order, "item_code": item_code, "warehouse": warehouse}, pluck="name"):
        row = _po_line(purchase_order, name, item_code, warehouse)
        if row:
            lines.append({"name": name, "purchase_order_item": name, "item_code": item_code, "warehouse": warehouse,
                "remaining_qty": row.remaining_qty, "date": _date(row.schedule_date),
                "uom": item.stock_uom})
    return {"lines": lines}
