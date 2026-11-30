"""Dates et confirmation communes à un conteneur, sans mouvement de stock.

Le conteneur mémorise la version des lots réellement examinés. Ses réglages
servent de valeurs communes, sans réécrire les quantités ni réceptions par ligne.
"""
from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import flt, nowdate

from customization_app import pilotage_import_sources as S

DOCTYPE = "Conteneur Import Pilotage"
STATUSES = ("À confirmer", "Confirmé", "Expédié", "En douane")
FIELDS = ("name", "source_list", "container_no", "warehouse", "status", "arrival_date",
          "available_date", "included_in_analysis", "source_version", "source_snapshot", "modified")
EDITABLE = ("warehouse", "status", "arrival_date", "available_date", "included_in_analysis")


def container_name(source_list, container_no):
    return "CIP-" + S._version([source_list, int(container_no)])[:32]


def _identity(source_list, container_no):
    if not isinstance(source_list, str) or not source_list.strip() or len(source_list) > 140:
        frappe.throw(_("Choisissez une liste import valide."))
    number = S._number(container_no, "Conteneur")
    if number < 1 or number != int(number):
        frappe.throw(_("Choisissez un conteneur numéroté du plan import."))
    return source_list, int(number)


def _records(lock=False):
    if not frappe.db.table_exists(DOCTYPE):
        return []
    return frappe.db.sql("select " + ",".join("`" + f + "`" for f in FIELDS)
        + " from `tabConteneur Import Pilotage` order by name" + (" FOR UPDATE" if lock else ""), as_dict=True)


def _context(source_list, container_no, sources, headers, tracking):
    header = next((h for h in headers if h["name"] == source_list), None)
    container = next((c for c in (header or {}).get("containers", []) if c["no"] == container_no), None)
    if not header or not container:
        return None
    lines = [s for s in sources if s["source_list"] == source_list and s["container_no"] == container_no]
    own_tracking = {key: row for key, row in tracking.items()
                    if row.get("source_list") == source_list and row.get("container_no") == container_no}
    # Aucun prix/modified commercial : seuls plan, sources logistiques et
    # versions des exceptions par ligne déterminent la confirmation courante.
    snapshot = {"source_list": source_list, "container_no": container_no,
        "departure_date": container.get("departure_date"), "source_status": header.get("statut"),
        "docstatus": header.get("docstatus"), "invalid_plan": bool(header.get("invalid_plan")),
        "sources": sorted([(s["source_key"], s["source_version"]) for s in lines]),
        "tracking": sorted([(key, str(row.get("modified"))) for key, row in own_tracking.items()])}
    return {"header": header, "container": container, "lines": lines,
            "tracking": own_tracking, "snapshot": snapshot, "source_version": S._version(snapshot)}


def _stale(record, context):
    return not context or record.get("source_version") != context["source_version"]


def _public(context, record=None):
    record = record or {}
    lines, tracking = context["lines"], context["tracking"]
    completed = sum(tracking.get(line["source_key"], {}).get("status") in ("Réceptionné", "Annulé") for line in lines)
    blocked = [{"item_code": line.get("item_code"), "item_name": line.get("item_name"),
                "issues": list(line.get("blocking_issues") or [])} for line in lines if not line.get("plannable")]
    expired = record.get("status") in S.FIRM_STATUSES and record.get("available_date") and S._date(record["available_date"]) < nowdate()
    return {"source_list": context["header"]["name"], "container_no": context["container"]["no"],
        "tracking_name": record.get("name"), "modified": str(record["modified"]) if record.get("modified") else None,
        "source_version": context["source_version"], "status": record.get("status") or "À confirmer",
        "warehouse": record.get("warehouse"), "arrival_date": S._date(record.get("arrival_date")),
        "available_date": S._date(record.get("available_date")),
        "included_in_analysis": bool(record.get("included_in_analysis", 1)),
        "departure_date": context["container"].get("departure_date"),
        "requires_revalidation": bool(record and (_stale(record, context) or expired)),
        "counts": {"total": len(lines), "plannable": sum(bool(line.get("plannable")) for line in lines),
                   "blocked": len(blocked), "completed": completed, "tracked": len(tracking)},
        "blocked": blocked}


def apply_container_tracking(sources, headers, tracking):
    """Construire les suivis effectifs sans changer les suivis SKU persistés."""
    records = {(r.source_list, r.container_no): r for r in _records()}
    contexts = {}
    summaries = {}
    for header in headers:
        for container in header.get("containers", []):
            key = (header["name"], container["no"])
            context = _context(*key, sources, headers, tracking)
            contexts[key] = context
            summaries[key] = _public(context, records.get(key))
    # Un conteneur retiré du plan peut encore porter des suivis SKU orphelins.
    # Son exclusion reste applicable à ces lignes de contrôle.
    for key, record in records.items():
        if key not in summaries:
            summaries[key] = {"tracking_name": record["name"], "modified": str(record["modified"]),
                "included_in_analysis": bool(record.get("included_in_analysis", 1)),
                "arrival_date": S._date(record.get("arrival_date")), "requires_revalidation": True}
    lines = []
    for source in sources:
        key = (source["source_list"], source["container_no"])
        record, context = records.get(key), contexts.get(key)
        actual = tracking.get(source["source_key"])
        effective = actual
        stale = bool(record and _stale(record, context))
        terminal = bool(actual and actual.get("status") in ("Annulé", "Réceptionné"))
        if record and not stale and not terminal:
            # Les champs de quantité et liaisons PO restent ceux du suivi réel.
            # Pour une nouvelle ligne, confirmer le conteneur confirme sa
            # quantité propre, jamais la quantité d'une autre référence.
            effective = dict(actual or {}, name=record["name"], modified=record["modified"],
                source_version=actual.get("source_version") if actual else source["source_version"],
                item_code=actual.get("item_code") if actual else source.get("item_code"),
                warehouse=record.get("warehouse"), status=record.get("status"),
                available_date=record.get("available_date"))
            if not actual:
                effective.update(confirmed_qty=(source.get("planned_qty") or 0)
                    if source.get("plannable") and record.get("status") in S.FIRM_STATUSES else 0,
                    received_qty=0, purchase_order=None, purchase_order_item=None)
        line = S._merge_tracking(source, effective)
        # Identité de ligne réelle : les actions individuelles continuent de
        # créer/modifier AIP, jamais le document conteneur à sa place.
        line["tracking_name"] = actual.get("name") if actual else None
        line["modified"] = str(actual["modified"]) if actual else None
        line.update(container_tracking_name=record.get("name") if record else None,
                    container_modified=str(record["modified"]) if record else None,
                    analysis_included=bool(record.get("included_in_analysis", 1)) if record else True,
                    arrival_date=S._date(record.get("arrival_date")) if record else None,
                    container_requires_revalidation=stale)
        if stale:
            line["receipt_eligible"] = False
            line["issues"].append("Le contenu du conteneur ou un suivi article a changé : revalider le conteneur avant de compter ses arrivages.")
        if not line["analysis_included"]:
            line["receipt_eligible"] = False
            line["issues"].append("Conteneur exclu de l’analyse ; le suivi logistique est conservé.")
        lines.append(line)
    return lines, summaries


def decorate_orphan(line, summaries):
    summary = summaries.get((line["source_list"], line["container_no"])) or {}
    line.update(analysis_included=bool(summary.get("included_in_analysis", 1)),
                container_tracking_name=summary.get("tracking_name"),
                container_modified=summary.get("modified"), arrival_date=summary.get("arrival_date"),
                container_requires_revalidation=bool(summary.get("tracking_name")))
    if not line["analysis_included"]:
        line["receipt_eligible"] = False
        line["issues"].append("Conteneur exclu de l’analyse ; le suivi logistique est conservé.")
    return line


@frappe.whitelist()
def get_import_container(source_list, container_no):
    S._access()
    source_list, container_no = _identity(source_list, container_no)
    sources, headers = S._read_sources()
    tracking = {r.source_key: r for r in S._tracking_rows()}
    context = _context(source_list, container_no, sources, headers, tracking)
    if not context:
        frappe.throw(_("Ce conteneur n’existe plus dans le plan de la liste import."))
    record = next((r for r in _records() if r.source_list == source_list and r.container_no == container_no), None)
    return _public(context, record)


def validate_container(doc):
    """Garde également les modifications par formulaire natif/API générique."""
    S._manage()
    source_list, container_no = _identity(doc.source_list, doc.container_no)
    if doc.name != container_name(source_list, container_no):
        frappe.throw(_("Identité du conteneur invalide."))
    before = doc.get_doc_before_save()
    if before and (before.source_list != source_list or before.container_no != container_no):
        frappe.throw(_("La liste et le numéro d’un suivi conteneur ne peuvent pas être changés."))
    if doc.status not in STATUSES:
        frappe.throw(_("Choisissez un état de prévision : À confirmer, Confirmé, Expédié ou En douane."))
    if doc.included_in_analysis not in (0, 1, False, True):
        frappe.throw(_("L’inclusion dans l’analyse doit être oui ou non."))
    sources, headers = S._read_sources(lock=True)
    tracking = {r.source_key: r for r in S._tracking_rows(lock=True)}
    context = _context(source_list, container_no, sources, headers, tracking)
    if not context or context["header"].get("invalid_plan") or context["header"].get("docstatus") == 2:
        frappe.throw(_("Le plan du conteneur est absent, invalide ou annulé."))
    if doc.source_version != context["source_version"]:
        frappe.throw(_("Le contenu ou le suivi du conteneur a changé. Actualisez avant de confirmer."), frappe.TimestampMismatchError)
    firm = bool(doc.included_in_analysis) and doc.status in S.FIRM_STATUSES
    if doc.warehouse and not S._warehouse_valid(doc.warehouse):
        frappe.throw(_("Choisissez un entrepôt actif de la société, hors défectueux."))
    if firm and not doc.warehouse:
        frappe.throw(_("La destination du conteneur est obligatoire pour confirmer son arrivée."))
    departure = context["container"].get("departure_date")
    for field in ("arrival_date", "available_date"):
        value = doc.get(field)
        parsed = S._date(value)
        if value and not parsed:
            frappe.throw(_("La date d’arrivée ou de disponibilité est invalide."))
        if parsed and departure and parsed < departure:
            frappe.throw(_("L’arrivée et la disponibilité ne peuvent pas précéder le départ du conteneur."))
        doc.set(field, parsed)
    if firm and (not doc.available_date or doc.available_date < nowdate()):
        frappe.throw(_("Renseignez une disponibilité magasin aujourd’hui ou future pour confirmer cet arrivage."))
    if doc.arrival_date and doc.available_date and doc.arrival_date > doc.available_date:
        frappe.throw(_("La disponibilité magasin ne peut pas précéder l’arrivée au port."))
    if firm:
        _check_new_quantities(context, sources, tracking)
    for record in context["tracking"].values():
        if record.get("status") in ("Réceptionné", "Annulé"):
            continue
        if doc.included_in_analysis and record.get("purchase_order_item") and record.get("warehouse") != doc.warehouse:
            frappe.throw(_("Un article est lié à une commande fournisseur d’un autre entrepôt. Conservez sa destination ou corrigez d’abord ce rapprochement."))
    # Le client ne peut fournir un snapshot inventé. On mémorise les versions
    # qui viennent d'être relues/verrouillées, sans aucune quantité commerciale.
    doc.source_snapshot = json.dumps(context["snapshot"], ensure_ascii=False, sort_keys=True)


def _check_new_quantities(context, sources, tracking):
    """Garde de quantité identique au suivi SKU, y compris les anciens lots.

    Répartir une ligne source vers un nouveau conteneur ne permet pas de
    confirmer à nouveau une quantité déjà reçue dans son ancien lot.
    """
    touched = {line["source_line"] for line in context["lines"]}
    for source_line in touched:
        planned = sum(flt(line.get("planned_qty")) for line in sources if line["source_line"] == source_line)
        confirmed = sum(flt(record.get("confirmed_qty")) for record in tracking.values()
                        if record.get("source_line") == source_line and record.get("status") != "Annulé")
        new = sum(flt(line.get("planned_qty")) for line in context["lines"]
                  if line["source_line"] == source_line and line["source_key"] not in tracking and line.get("plannable"))
        if confirmed + new > planned + S.EPS:
            frappe.throw(_("La nouvelle répartition recoupe des quantités déjà confirmées ou reçues dans d’anciens lots. Rapprochez leurs quantités avant de confirmer le conteneur."))


@frappe.whitelist(methods=["POST"])
def save_import_container(values):
    S._manage()
    parsed = S._parse_values(values)
    if not isinstance(parsed, dict):
        frappe.throw(_("Transmettez les réglages d’un conteneur."))
    source_list, container_no = _identity(parsed.get("source_list"), parsed.get("container_no"))
    name = container_name(source_list, container_no)
    # Verrou global identique à la sauvegarde des suivis par article.
    S._read_sources(lock=True)
    existing = next((r for r in _records(lock=True) if r.name == name), None)
    if existing:
        if not parsed.get("modified") or str(existing.modified) != str(parsed["modified"]):
            frappe.throw(_("Le suivi du conteneur a été modifié. Actualisez avant d’enregistrer."), frappe.TimestampMismatchError)
        doc = frappe.get_doc(DOCTYPE, name)
        doc.check_permission("write")
    else:
        if parsed.get("modified"):
            frappe.throw(_("Le suivi du conteneur n’existe plus. Actualisez."), frappe.TimestampMismatchError)
        doc = frappe.new_doc(DOCTYPE)
        doc.update({"source_list": source_list, "container_no": container_no})
        doc.check_permission("create")
    for field in EDITABLE:
        if field in parsed:
            value = parsed[field]
            if field == "included_in_analysis":
                if value not in (0, 1, False, True):
                    frappe.throw(_("L’inclusion dans l’analyse doit être oui ou non."))
            doc.set(field, value)
    doc.source_version = parsed.get("source_version")
    doc.save()
    return get_import_container(source_list, container_no)
