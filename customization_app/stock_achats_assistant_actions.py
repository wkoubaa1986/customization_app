"""Propositions Stock & achats : confirmation liée à l'utilisateur, puis parcours natif.

Les achats restent des documents NON enregistrés à vérifier dans ERPNext. Les
écritures de stock passent exclusivement par les services métier existants.
Une trace SQL empêche le rejeu même si le reçu Redis est perdu après un commit.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
import math
import re
import secrets
import time

import frappe
from frappe import _
from redis.exceptions import LockError

TTL = 600
RECEIPT_TTL = 86400
PREFIX = "stock-achats-assistant-action:v1:"
KIND = "stock_achats_operation"
WRITE_ACTIONS = {"prepare_transfer", "prepare_transformation", "launch_family_analysis"}
PURCHASE_TYPES = {"Purchase Order", "Purchase Receipt", "Purchase Invoice"}


def _error(message, permission=False):
    frappe.throw(_(message), frappe.PermissionError if permission else frappe.ValidationError)


def _access():
    from customization_app.stock_achats_assistant import _access as service_access
    service_access()


def _schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


def _string(description):
    return {"type": "string", "description": description, "maxLength": 140}


def _definitions():
    """Catalogue fermé ; aucune méthode, URL ou DocType libre n'est accepté."""
    item = _schema({"item_code": _string("Code article exact"), "qty": {"type": "number", "exclusiveMinimum": 0},
                    "warehouse": _string("Entrepôt exact facultatif")}, ["item_code", "qty"])
    rows = {"type": "array", "items": item, "minItems": 1, "maxItems": 50}
    definitions = [
        ("prepare_purchase_order", "Préparer une commande fournisseur NON enregistrée, à vérifier dans ERPNext. Aucun paiement ni soumission.",
         _schema({"supplier": _string("Fournisseur exact"), "company": _string("Société exacte"), "items": rows,
                  "schedule_date": _string("Date de livraison YYYY-MM-DD")}, ["supplier", "company", "items", "schedule_date"])),
        ("prepare_purchase_receipt", "Préparer un reçu NON enregistré depuis une commande soumise, par le mapping natif ; quantités restantes et contrôles ERPNext.",
         _schema({"purchase_order": _string("Commande fournisseur existante")}, ["purchase_order"])),
        ("prepare_purchase_invoice", "Préparer une facture NON enregistrée depuis un reçu ou une commande soumis. Choisir UNE source ; prix, taxes, avances restent natifs.",
         _schema({"purchase_order": _string("Commande existante"), "purchase_receipt": _string("Reçu existant")})),
        ("open_purchase_capture", "Ouvrir la file des captures, ou préparer depuis une capture le formulaire natif : BL vers commande, facture vers facture d’achat. Aucune écriture ni paiement.",
         _schema({"name": _string("Capture Facture Achat a Saisir facultative")})),
        ("prepare_transfer", "Proposer un transfert réel par le circuit Stock : trajet permis, double validation conservée si requise ; sinon stock déplacé à confirmation.",
         _schema({"source": _string("Entrepôt départ"), "target": _string("Entrepôt arrivée"), "items": {**rows, "items": _schema({"item_code": _string("Code article exact"), "qty": {"type": "number", "exclusiveMinimum": 0}}, ["item_code", "qty"])},
                  "remark": {"type": "string", "maxLength": 500}}, ["source", "target", "items"])),
        ("prepare_transformation", "Simuler puis proposer une transformation réelle via le moteur natif. Stock et valorisation relus à confirmation ; aucun taux manuel.",
         _schema({"consumed": rows, "produced": rows, "warehouse": _string("Entrepôt par défaut"),
                  "remark": {"type": "string", "maxLength": 500}}, ["consumed", "produced", "warehouse"])),
        ("launch_family_analysis", "Lancer après confirmation une analyse enregistrée de famille SANS IA payante. Calcul natif, aucun mouvement de stock.",
         _schema({"item_group": _string("Famille exacte"), "warehouse": _string("Entrepôt exact, sinon magasin"),
                  "months": {"type": "integer", "minimum": 1, "maximum": 60}, "end_date": _string("Fin YYYY-MM-DD facultative")}, ["item_group"])),
        ("open_inventory", "Ouvrir le parcours natif Inventaire Magasin, ou une feuille précise. Comptage, clôture et validations restent dans l’outil, aucune quantité inventée.",
         _schema({"name": _string("Inventaire existant facultatif")})),
    ]
    return [{"name": name, "description": description, "parameters": parameters}
            for name, description, parameters in definitions]


def _ensure_enabled():
    from customization_app.pilotage_assistant import _settings
    if not _settings()["enabled"]:
        _error("L’assistant Stock & achats est désactivé. Aucune opération n’a été effectuée.")


def catalog():
    _access()
    allowed = []
    for entry in _definitions():
        messages = getattr(frappe.local, "message_log", None)
        before = len(messages) if messages is not None else 0
        try:
            _authorize(entry["name"], {})
        except frappe.PermissionError:
            # Les contrôles natifs peuvent ajouter un message avant de lever.
            # Le catalogue masque simplement les opérations hors des droits.
            messages = getattr(frappe.local, "message_log", None)
            if messages is not None:
                del messages[before:]
        else:
            allowed.append(entry)
    return allowed


def _text(value, label, *, optional=False, maximum=140):
    if optional and value in (None, ""):
        return None
    if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > maximum or any(ord(c) < 32 for c in value):
        _error("Précisez une valeur complète et exacte pour : " + label)
    return value


def _date(value, label):
    try:
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        _error("Précisez une date valide pour : " + label)


def _rows(value, *, warehouses=True):
    if not isinstance(value, list) or not 1 <= len(value) <= 50:
        _error("Précisez entre 1 et 50 lignes d’articles.")
    out, seen = [], set()
    for row in value:
        allowed = {"item_code", "qty", "warehouse"} if warehouses else {"item_code", "qty"}
        if not isinstance(row, dict) or set(row) - allowed:
            _error("Seuls l’article, la quantité et l’entrepôt autorisé sont acceptés.")
        code = _text(row.get("item_code"), "article")
        quantity = row.get("qty")
        if type(quantity) not in (int, float) or not math.isfinite(quantity) or not 0 < quantity <= 1000000 or round(quantity, 6) != quantity:
            _error("La quantité doit être positive, finie et comporter au plus six décimales.")
        warehouse = _text(row.get("warehouse"), "entrepôt", optional=True) if warehouses else None
        key = (code, warehouse)
        if key in seen:
            _error("Regroupez les lignes en double pour le même article et entrepôt.")
        seen.add(key)
        out.append({"item_code": code, "qty": quantity, **({"warehouse": warehouse} if warehouse else {})})
    return out


def _normalise(name, args):
    specs = {entry["name"]: entry["parameters"] for entry in _definitions()}
    if name not in specs or not isinstance(args, dict):
        _error("Cette opération n’est pas disponible dans l’assistant.")
    spec = specs[name]
    if set(args) - set(spec["properties"]) or set(spec["required"]) - set(args):
        _error("Les paramètres de cette opération sont incomplets ou non autorisés.")
    clean = {}
    for key, value in args.items():
        if key in {"items", "consumed", "produced"}:
            clean[key] = _rows(value, warehouses=name != "prepare_transfer")
        elif key == "months":
            if type(value) is not int or not 1 <= value <= 60:
                _error("Choisissez une période de 1 à 60 mois.")
            clean[key] = value
        elif key in {"schedule_date", "end_date"}:
            clean[key] = _date(value, key)
        else:
            clean[key] = _text(value, key, optional=key not in spec["required"], maximum=500 if key == "remark" else 140)
    if name == "prepare_purchase_invoice" and bool(clean.get("purchase_order")) == bool(clean.get("purchase_receipt")):
        _error("Choisissez une seule source : commande ou reçu d’achat.")
    if name == "launch_family_analysis":
        clean.setdefault("months", 12)
        clean.setdefault("end_date", date.today().isoformat())
    return clean


def _permission(doctype, permission):
    if not frappe.has_permission(doctype, permission):
        _error("Votre compte ne possède pas le droit natif requis pour cette opération.", True)


def _authorize(name, args):
    if name.startswith("prepare_purchase_"):
        target = {"prepare_purchase_order": "Purchase Order", "prepare_purchase_receipt": "Purchase Receipt", "prepare_purchase_invoice": "Purchase Invoice"}[name]
        _permission(target, "create")
    elif name == "open_purchase_capture":
        _permission("Facture Achat a Saisir", "read")
    elif name == "prepare_transfer":
        from customization_app import stock_entrepots as S
        S._responsable()
        _permission("Stock Entry", "create")
        _permission("Stock Entry", "submit")
    elif name == "prepare_transformation":
        from customization_app import transformation_articles as T
        T._verifier_acces()
        _permission("Stock Entry", "submit")
    elif name == "launch_family_analysis":
        from customization_app import analyse_famille as F
        F._acces()
    elif name == "open_inventory":
        from customization_app import inventaire_magasin as I
        I._acces()
    else:
        _error("Cette opération n’est pas disponible.")


def _doc(doctype, name, versions):
    doc = frappe.get_doc(doctype, name)
    doc.check_permission("read")
    versions.append({"doctype": doctype, "name": name, "modified": str(doc.modified)})
    return doc


def _imposed_warehouse():
    from customization_app.stock_achats_assistant_tools import _imposed, Unavailable
    try:
        return _imposed()
    except Unavailable:
        _error("L’entrepôt autorisé de votre compte n’est pas défini.", True)


def _warehouse(name, versions):
    imposed = _imposed_warehouse()
    if imposed and name != imposed:
        _error("Cet entrepôt sort du périmètre autorisé de votre compte.", True)
    doc = _doc("Warehouse", name, versions)
    if doc.get("disabled") or doc.get("is_group"):
        _error("Choisissez un entrepôt actif qui n’est pas un groupe.")
    return doc


def _items(rows, versions, *, stock=False):
    for row in rows:
        doc = _doc("Item", row["item_code"], versions)
        if doc.get("disabled") or (stock and not doc.get("is_stock_item")):
            _error("Cet article est désactivé ou n’est pas suivi en stock.")
        if not stock and doc.get("is_purchase_item") == 0:
            _error("Cet article n’est pas autorisé à l’achat.")
        if row.get("warehouse"):
            _warehouse(row["warehouse"], versions)


def _purchase_source(doctype, name, versions):
    doc = _doc(doctype, name, versions)
    imposed = _imposed_warehouse()
    warehouses = {row.get("warehouse") for row in doc.get("items", []) if row.get("warehouse")}
    if imposed and warehouses != {imposed}:
        _error("Cette pièce d’achat sort du périmètre de votre entrepôt.", True)
    for warehouse in sorted(warehouses):
        _warehouse(warehouse, versions)
    for row in doc.get("items", []):
        if row.get("item_code"):
            _doc("Item", row.get("item_code"), versions)
    return doc


def _purchase_map(target, source_type, source):
    if source_type == "Purchase Order":
        from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt, make_purchase_invoice
        return (make_purchase_receipt if target == "Purchase Receipt" else make_purchase_invoice)(source)
    from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice
    return make_purchase_invoice(source)


def _draft(doc):
    """Seulement un document natif en mémoire ; jamais insert/save/submit ici."""
    if doc.doctype not in PURCHASE_TYPES or doc.docstatus or not doc.is_new():
        _error("Le document proposé doit être un nouveau brouillon d’achat non enregistré.")
    doc.check_permission("create")
    data = doc.as_dict()
    data["__islocal"] = 1
    data["__unsaved"] = 1
    return {"kind": "open_form", "doctype": doc.doctype, "name": None,
            "open_form": {"doctype": doc.doctype, "doc": data},
            "message": "Brouillon prêt à vérifier dans le formulaire natif ; aucune écriture enregistrée."}


def _economic_state(doc):
    fields = ("company", "supplier", "currency", "conversion_rate", "buying_price_list", "schedule_date", "bill_no", "bill_date",
              "grand_total", "rounded_total", "total_taxes_and_charges", "payment_terms_template", "custom_fiche_caisse")
    item_fields = ("item_code", "qty", "uom", "conversion_factor", "rate", "amount", "warehouse", "schedule_date", "purchase_order", "purchase_order_item", "purchase_receipt", "pr_detail")
    tax_fields = ("charge_type", "account_head", "rate", "tax_amount", "total", "included_in_print_rate")
    return {**{k: doc.get(k) for k in fields},
            "items": [{k: row.get(k) for k in item_fields} for row in doc.get("items", [])],
            "taxes": [{k: row.get(k) for k in tax_fields} for row in doc.get("taxes", [])]}


def _change(label, after, before=None):
    return {"label": label, "before": before, "after": after}


def _preview(name, args):
    _authorize(name, args)
    versions, state, changes = [], {}, []
    result, anchor = None, None
    if name == "prepare_purchase_order":
        supplier = _doc("Supplier", args["supplier"], versions)
        if supplier.get("disabled"):
            _error("Ce fournisseur est désactivé.")
        _doc("Company", args["company"], versions)
        _items(args["items"], versions)
        doc = frappe.new_doc("Purchase Order")
        doc.update({"supplier": args["supplier"], "company": args["company"], "schedule_date": args["schedule_date"]})
        for row in args["items"]:
            doc.append("items", {**row, "schedule_date": args["schedule_date"]})
        doc.run_method("set_missing_values")
        doc.run_method("calculate_taxes_and_totals")
        result = _draft(doc)
    elif name in {"prepare_purchase_receipt", "prepare_purchase_invoice"}:
        source_type = "Purchase Order" if args.get("purchase_order") else "Purchase Receipt"
        source_name = args.get("purchase_order") or args.get("purchase_receipt")
        source = _purchase_source(source_type, source_name, versions)
        if source.docstatus != 1 or source.get("status") in {"Closed", "On Hold", "Cancelled"}:
            _error("La source doit être soumise, active et encore exploitable.")
        target = "Purchase Receipt" if name == "prepare_purchase_receipt" else "Purchase Invoice"
        doc = _purchase_map(target, source_type, source_name)
        if not doc.get("items"):
            _error("Aucune ligne restante à reprendre depuis cette source.")
        result = _draft(doc)
        changes.append(_change("Source native", source_name))
    elif name == "open_purchase_capture":
        if not args.get("name"):
            result = {"kind": "navigate", "route": ["List", "Facture Achat a Saisir"], "message": "Ouvrez la capture à traiter dans la file native."}
        else:
            source = _doc("Facture Achat a Saisir", args["name"], versions)
            existing = source.get("purchase_invoice") or source.get("purchase_order") or source.get("purchase_receipt")
            target = "Purchase Invoice" if source.get("purchase_invoice") else "Purchase Order" if source.get("purchase_order") else "Purchase Receipt"
            if existing:
                _purchase_source(target, existing, versions)
                result = {"kind": "navigate", "doctype": target, "name": existing, "route": ["Form", target, existing], "message": "Cette capture possède déjà une pièce native ; ouvrez-la pour poursuivre."}
            else:
                if _imposed_warehouse():
                    _error("L’entrepôt de cette capture non encore liée ne peut pas être confirmé dans votre périmètre.", True)
                if source.get("statut") != "À saisir":
                    _error("Cette capture n’est plus à saisir.")
                target = "Purchase Order" if source.get("est_bl") else "Purchase Invoice"
                _permission(target, "create")
                doc = frappe.new_doc(target)
                if source.get("supplier"):
                    _doc("Supplier", source.supplier, versions)
                    doc.supplier = source.supplier
                if source.get("est_bl"):
                    doc.custom_fiche_caisse = source.name
                else:
                    doc.bill_no = source.get("numero_facture")
                    doc.bill_date = source.get("date_facture")
                result = _draft(doc)
                changes.append(_change("Capture native", source.name))
    elif name == "open_inventory":
        if args.get("name"):
            _doc("Inventaire Magasin", args["name"], versions)
            result = {"kind": "navigate", "doctype": "Inventaire Magasin", "name": args["name"], "route": ["Form", "Inventaire Magasin", args["name"]], "message": "Poursuivez le comptage et les validations dans la feuille native."}
        else:
            result = {"kind": "navigate", "route": ["stock-entrepots"], "route_options": {"onglet": "inventaire"}, "message": "Choisissez le périmètre et comptez dans l’inventaire natif."}
    elif name == "prepare_transfer":
        from customization_app import stock_entrepots as S
        for warehouse in (args["source"], args["target"]):
            S._verifier_entrepot(warehouse)
            _warehouse(warehouse, versions)
        if args["source"] == args["target"]:
            _error("Choisissez deux entrepôts différents.")
        rule = S.regle_trajet(args["source"], args["target"])
        if not rule["permis"]:
            S._refuser_trajet(args["source"], args["target"], rule)
        _items(args["items"], versions, stock=True)
        employee = S._employe_du_trajet(args["source"], args["target"]) if rule["double"] else None
        if rule["double"] and (not S._champs_validation() or not employee):
            _error("La double validation de ce trajet n’est pas configurée ; utilisez l’outil Stock.")
        quantities = S._quantites([r["item_code"] for r in args["items"]], [args["source"], args["target"]])
        state.update(rule=rule, employee=employee.name if employee else None,
                     quantities=sorted((code, warehouse, qty) for (code, warehouse), qty in quantities.items()))
        changes += [_change("Départ", args["source"]), _change("Arrivée", args["target"]),
                    _change("Validation", "Brouillon en double validation ; stock inchangé jusqu’à accord" if rule["double"] else "Transfert soumis : déplacement du stock")]
        changes += [_change(row["item_code"], row["qty"]) for row in args["items"]]
        anchor = ("Warehouse", args["source"])
    elif name == "prepare_transformation":
        from customization_app import transformation_articles as T
        _warehouse(args["warehouse"], versions)
        _items(args["consumed"] + args["produced"], versions, stock=True)
        simulation = T.simuler(deepcopy(args["consumed"]), deepcopy(args["produced"]), args["warehouse"])
        if not simulation.get("valide"):
            _error("La simulation native refuse cette transformation. Corrigez les articles, quantités ou entrepôts dans Transformation d’articles.")
        for row in simulation["consommes"] + simulation["obtenus"]:
            _warehouse(row["warehouse"], versions)
        state["simulation"] = simulation
        changes += [_change("Consommé : " + row["item_code"], f"{row['qty']} · {row['warehouse']}") for row in simulation["consommes"]]
        changes += [_change("Obtenu : " + row["item_code"], f"{row['qty']} · {row['warehouse']}") for row in simulation["obtenus"]]
        from customization_app.stock_entrepots import est_responsable
        if est_responsable():
            changes.append(_change("Valeur consommée estimée", simulation["total_consomme"]))
        changes.append(_change("Validation", "Écriture native soumise ; les taux réels restent calculés par ERPNext"))
        anchor = ("Warehouse", args["warehouse"])
    elif name == "launch_family_analysis":
        from customization_app import stock_entrepots as S
        _doc("Item Group", args["item_group"], versions)
        warehouse = args.get("warehouse") or S.magasin()
        _warehouse(warehouse, versions)
        state["warehouse"] = warehouse
        changes += [_change("Famille", args["item_group"]), _change("Entrepôt", warehouse), _change("Période", f"{args['months']} mois jusqu’au {args['end_date']}"), _change("IA payante", "Non — calcul par règles natives")]
        anchor = ("Item Group", args["item_group"])
    if result and result.get("kind") == "open_form":
        data = result["open_form"]["doc"]
        for row in data.get("items", []):
            if row.get("warehouse"):
                _warehouse(row["warehouse"], versions)
        state["draft"] = _economic_state(data)
        changes += [_change("Document à vérifier", result["doctype"]), _change("Fournisseur", data.get("supplier") or "À compléter dans le formulaire")]
        changes += [_change(row.get("item_code") or "Article", row.get("qty")) for row in data.get("items", [])]
        changes.append(_change("Enregistrement", "Aucun : formulaire natif à compléter et enregistrer vous-même"))
    if result and not changes:
        changes.append(_change("Parcours natif", result["message"]))
    if args.get("remark"):
        changes.append(_change("Note", args["remark"]))
    state["versions"] = versions
    summary = {
        "prepare_purchase_order": "Vérifier le brouillon de commande fournisseur",
        "prepare_purchase_receipt": "Vérifier le brouillon de réception fournisseur",
        "prepare_purchase_invoice": "Vérifier le brouillon de facture fournisseur",
        "open_purchase_capture": "Poursuivre la saisie de l’achat capturé",
        "prepare_transfer": "Confirmer le transfert de stock",
        "prepare_transformation": "Confirmer la transformation d’articles",
        "launch_family_analysis": "Lancer l’analyse de famille sans IA",
        "open_inventory": "Ouvrir le parcours d’inventaire natif",
    }[name]
    return {"state": state, "changes": changes, "summary": summary, "result": result, "anchor": anchor}


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":")).encode()).hexdigest()


def _key(token):
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
        _error("Confirmation invalide ou expirée ; préparez une nouvelle proposition.")
    return PREFIX + sha256(token.encode()).hexdigest()


def _marker(token):
    return "assistant-stock-achats:" + sha256(token.encode()).hexdigest()


def _store(token, record, ttl=TTL):
    key = _key(token)
    frappe.cache.set_value(key, record, expires_in_sec=ttl)
    if frappe.cache.get_value(key, expires=True) != record:
        _error("La proposition n’a pas pu être conservée. Réessayez plus tard.")


def _load(token):
    record = frappe.cache.get_value(_key(token), expires=True)
    if not isinstance(record, dict):
        _error("Cette proposition a expiré. Préparez-en une nouvelle.")
    if record.get("user") != frappe.session.user or record.get("site") != frappe.local.site:
        _error("Cette proposition appartient à un autre utilisateur ou site.", True)
    return record


def prepare(name, args, context=None):
    """Interne : prépare une proposition sans écriture métier ni appel IA."""
    _access()
    _ensure_enabled()
    args = _normalise(name, args)
    preview = _preview(name, args)
    token, expires = secrets.token_urlsafe(32), time.time() + TTL
    proposal = {"kind": KIND, "action": name, "token": token, "summary": preview["summary"],
                "changes": preview["changes"], "expires_at": expires, "expires_in": TTL,
                "confirmation_label": "Vérifier le brouillon" if (preview["result"] or {}).get("kind") == "open_form" else "Confirmer"}
    _store(token, {"site": frappe.local.site, "user": frappe.session.user, "status": "pending", "expires_at": expires,
                   "action": name, "args": args, "fingerprint": _digest(preview["state"]), "proposal": proposal})
    return proposal


def _find_audit(token):
    name = frappe.db.get_value("Comment", {"subject": _marker(token), "comment_email": frappe.session.user, "comment_type": "Info"}, "name")
    return frappe.get_doc("Comment", name) if name else None


def _audit_result(audit):
    try:
        data = json.loads(audit.content or "{}")
    except (TypeError, ValueError):
        data = {}
    result = data.get("receipt")
    if not isinstance(result, dict):
        _error("Cette opération a déjà démarré ; son résultat doit être vérifié dans l’outil natif avant toute nouvelle action. Elle ne sera pas rejouée.")
    return {**result, "already_applied": True}


def _start_audit(token, preview, record):
    doctype, name = preview["anchor"]
    # Trace interne d'une opération déjà autorisée : pas de droit Comment ajouté à l'employé.
    return frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "comment_email": frappe.session.user,
        "reference_doctype": doctype, "reference_name": name, "subject": _marker(token),
        "content": json.dumps({"action": record["action"], "status": "started", "summary": record["proposal"]["summary"], "changes": record["proposal"]["changes"]}, ensure_ascii=False)}).insert(ignore_permissions=True)


def _receipt_access(record, receipt):
    # Un reçu conservé n'est pas une permission permanente après changement de rôle.
    args = record["args"]
    for key, doctype in (("purchase_order", "Purchase Order"), ("purchase_receipt", "Purchase Receipt")):
        if args.get(key):
            _purchase_source(doctype, args[key], [])
    if record["action"] == "open_purchase_capture" and args.get("name"):
        frappe.get_doc("Facture Achat a Saisir", args["name"]).check_permission("read")
    if receipt.get("kind") == "open_form":
        _permission(receipt["doctype"], "create")
        for row in receipt.get("open_form", {}).get("doc", {}).get("items", []):
            if row.get("warehouse"):
                _warehouse(row["warehouse"], [])
    elif receipt.get("doctype") and receipt.get("name"):
        frappe.get_doc(receipt["doctype"], receipt["name"]).check_permission("read")
    return receipt


def _execute(name, args, preview):
    if preview["result"]:
        return deepcopy(preview["result"])
    if name == "prepare_transfer":
        from customization_app import stock_entrepots as S
        response = S.creer_transfert(args["source"], args["target"], [{"item_code": r["item_code"], "qte": r["qty"]} for r in args["items"]], remarque=args.get("remark"))
        if preview["state"]["rule"]["double"] and not response.get("en_attente"):
            _error("La double validation attendue n’a pas été conservée ; le transfert est annulé. Vérifiez le trajet dans l’outil Stock.")
        return {"kind": "navigate", "doctype": "Stock Entry", "name": response["name"], "route": ["Form", "Stock Entry", response["name"]],
                "message": "Transfert préparé : la double validation native reste nécessaire." if response.get("en_attente") else "Transfert enregistré et soumis par le circuit natif.", "pending_validation": bool(response.get("en_attente"))}
    if name == "prepare_transformation":
        from customization_app import transformation_articles as T
        response = T.valider(deepcopy(args["consumed"]), deepcopy(args["produced"]), warehouse=args["warehouse"], remarque=args.get("remark"))
        return {"kind": "navigate", "doctype": "Stock Entry", "name": response["name"], "route": ["Form", "Stock Entry", response["name"]], "message": "Transformation enregistrée et soumise par le moteur natif."}
    from customization_app import analyse_famille as F
    response = F.analyser_famille(groupe=args["item_group"], entrepot=preview["state"]["warehouse"], mois=args["months"], fin=args["end_date"], ia=0)
    return {"kind": "navigate", "doctype": "Analyse Famille Stock", "name": response["analyse"], "route": ["Form", "Analyse Famille Stock", response["analyse"]], "message": "Analyse de famille enregistrée sans appel IA ; consultez son état et son résultat dans la fiche."}


@frappe.whitelist(methods=["POST"])
def confirm(token):
    _access()
    _ensure_enabled()
    try:
        with frappe.cache.lock(frappe.cache.make_key(_key(token) + ":lock"), timeout=600, blocking_timeout=1):
            record = _load(token)
            _authorize(record["action"], record["args"])
            if record["status"] == "applied":
                return _receipt_access(record, {**deepcopy(record["receipt"]), "already_applied": True})
            if record["status"] != "pending":
                _error("Cette proposition a été abandonnée.")
            if record["action"] in WRITE_ACTIONS:
                audit = _find_audit(token)
                if audit:
                    return _receipt_access(record, _audit_result(audit))
            if time.time() >= record["expires_at"]:
                _error("Cette proposition a expiré. Préparez-en une nouvelle.")
            preview = _preview(record["action"], record["args"])
            if _digest(preview["state"]) != record["fingerprint"]:
                _error("Les données ou le stock ont changé depuis la proposition. Préparez une nouvelle proposition pour vérifier les valeurs actuelles.")
            audit = None
            try:
                if record["action"] in WRITE_ACTIONS:
                    audit = _start_audit(token, preview, record)
                    # Consommer durablement ce jeton AVANT l'action : même une
                    # coupure ou l'expiration du verrou ne peut la rejouer. Une
                    # trace sans reçu exige une vérification dans l'outil natif.
                    frappe.db.commit()
                receipt = {**_execute(record["action"], record["args"], preview), "status": "applied", "already_applied": False}
                if audit:
                    audit.content = json.dumps({"action": record["action"], "summary": record["proposal"]["summary"], "changes": record["proposal"]["changes"], "receipt": receipt}, ensure_ascii=False, default=str)
                    audit.reference_doctype, audit.reference_name = receipt["doctype"], receipt["name"]
                    audit.save(ignore_permissions=True)
                    frappe.db.commit()
            except Exception:
                frappe.db.rollback()
                raise
            try:
                _store(token, {**record, "status": "applied", "receipt": receipt}, RECEIPT_TTL)
            except Exception:
                if not audit:
                    raise
                # Le reçu SQL est durable ; aucun rejeu si Redis a perdu l'accusé de réception.
            return receipt
    except LockError:
        _error("Cette confirmation est déjà en cours. Attendez son résultat.")


@frappe.whitelist(methods=["POST"])
def cancel(token):
    _access()
    try:
        with frappe.cache.lock(frappe.cache.make_key(_key(token) + ":lock"), timeout=10, blocking_timeout=1):
            record = _load(token)
            if record["status"] == "applied" or (record["action"] in WRITE_ACTIONS and _find_audit(token)):
                _error("Cette opération a déjà été engagée. Son annulation éventuelle doit suivre le parcours natif.")
            _store(token, {**record, "status": "cancelled"})
            return {"status": "cancelled", "message": "Proposition abandonnée ; aucune opération supplémentaire effectuée."}
    except LockError:
        _error("Une confirmation est en cours. Attendez son résultat.")
