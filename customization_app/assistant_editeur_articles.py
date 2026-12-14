"""Édition dynamique Item, sous les permissions natives de la session.

L'aperçu n'exécute aucun hook et ne sauvegarde rien. L'application utilise
Document.save() ou frappe.rename_doc(), avec les validations et hooks natifs.
"""
from __future__ import annotations

import ast
import json
import math
import operator
import re
from datetime import date, datetime, time
from urllib.parse import quote

import frappe
from frappe.model import child_table_fields, data_fieldtypes, default_fields, std_fields, table_fields
from frappe.model.naming import validate_name
from frappe.model.rename_doc import validate_rename
from frappe.utils import cint, escape_html, get_datetime, get_url


SYSTEME = set(default_fields) | set(child_table_fields)
OPERATIONS = {
    "item_code": "Utiliser renommer_article(code, nouveau_code) : aperçu puis appliquer=1 avec modifie_le, sous les permissions et validations natives ERPNext.",
    "opening_stock": "Stock Reconciliation ou Stock Entry : le stock d'un article existant se corrige par une écriture de stock.",
    "variant_of": "Créer une variante avec creer_variante ; ERPNext ne permet pas de réaffecter directement ce lien en lecture seule.",
    "default_bom": "Définir la nomenclature par défaut sur le document BOM dans ERPNext.",
    "default_item_manufacturer": "Définir la référence par défaut dans Item Manufacturer.",
    "default_manufacturer_part_no": "Définir la référence par défaut dans Item Manufacturer.",
}


class ErreurEdition(frappe.ValidationError):
    def __init__(self, message, origine="connecteur", code="CONNECTOR_RESTRICTION", **details):
        super().__init__(message)
        self.mcp_detail = {"error_code": code, "origine": origine, "message": message, **details}


def _refus(message, **details):
    raise ErreurEdition(message, **details)


def _document(code, ecriture=False):
    doc = frappe.get_doc("Item", code)
    doc.check_permission("read")
    if ecriture:
        doc.check_permission("write")
    return doc


def _niveau(doc, df, permission):
    if frappe.session.user == "Administrator":
        return True
    return not cint(df.permlevel) or cint(df.permlevel) in doc.get_permlevel_access(permission)


def _condition(expression, doc, parent=None):
    """Expressions de métadonnées : AST borné, aucun eval/code Python ou JS exécuté."""
    if not expression:
        return False
    if isinstance(expression, bool):
        return expression
    if not isinstance(expression, str) or expression.startswith("fn:"):
        return None
    if not expression.startswith("eval:"):
        return bool(doc.get(expression))
    literals = {}
    def literal(match):
        key = "literal_" + str(len(literals))
        literals[key] = ast.literal_eval(match.group())
        return key
    source = re.sub(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"", literal, expression[5:])
    source = source.replace("!==", " is not ").replace("===", " is ").replace("&&", " and ").replace("||", " or ")
    source = re.sub(r"!(?!=)", " not ", source).strip()
    names = {"doc": doc, "parent": parent or doc, "true": True, "false": False, "null": None,
             "undefined": None, **literals}
    def truth(value):
        if isinstance(value, (list, dict, tuple)):
            return True  # objets et tableaux JS, même vides
        return bool(value)
    def equal(a, b, strict=False):
        numeric = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
        if type(a) is type(b) or (numeric(a) and numeric(b)):
            return a is b if isinstance(a, (list, dict, tuple)) else a == b
        if strict or a is None or b is None:
            return False
        if isinstance(a, bool):
            return equal(int(a), b)
        if isinstance(b, bool):
            return equal(a, int(b))
        if (numeric(a) and isinstance(b, str)) or (numeric(b) and isinstance(a, str)):
            try:
                return float(a or 0) == float(b or 0)
            except ValueError:
                return False
        raise ValueError()
    comparisons = {ast.Eq: equal, ast.NotEq: lambda a, b: not equal(a, b),
                   ast.Is: lambda a, b: equal(a, b, True), ast.IsNot: lambda a, b: not equal(a, b, True),
                   ast.Lt: operator.lt, ast.LtE: operator.le,
                   ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda x, y: x in y, ast.NotIn: lambda x, y: x not in y}
    def visit(node):
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name) and node.id in names:
            return names[node.id]
        if isinstance(node, (ast.List, ast.Tuple)):
            return [visit(v) for v in node.elts]
        if isinstance(node, ast.Attribute):
            value = visit(node.value)
            if node.attr == "length" and isinstance(value, (list, tuple, str)):
                return len(value)
            if node.attr.startswith("_"):
                raise ValueError()
            if isinstance(node.value, ast.Name) and node.value.id in ("doc", "parent"):
                return value.get(node.attr)
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in ("doc", "parent"):
            key = visit(node.slice)
            if isinstance(key, str) and not key.startswith("_"):
                return visit(node.value).get(key)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return not truth(visit(node.operand))
        if isinstance(node, ast.BoolOp):
            for value in node.values:
                result = visit(value)
                if isinstance(node.op, ast.And) and not truth(result):
                    return result
                if isinstance(node.op, ast.Or) and truth(result):
                    return result
            return result
        if isinstance(node, ast.Compare):
            left = visit(node.left)
            for op, right in zip(node.ops, node.comparators):
                right = visit(right)
                if type(op) not in comparisons or not comparisons[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "in_list" and len(node.args) == 2:
            return visit(node.args[1]) in visit(node.args[0])
        raise ValueError()
    try:
        tree = ast.parse(source, mode="eval")
        if len(list(ast.walk(tree))) > 150:
            raise ValueError()
        return truth(visit(tree.body))
    except (ValueError, TypeError, SyntaxError, KeyError, AttributeError):
        return None


def _etat(df, parent, row=None, nouveau=False):
    doc = row or parent
    lire = _niveau(parent, df, "read")
    ecrire = parent.has_permission("create" if parent.is_new() else "write") and _niveau(parent, df, "write") and lire
    result = {"lecture_autorisee": lire, "permission_ecriture": bool(ecrire), "modifiable": False,
              "modification": "lecture_seule", "origine_restriction": None, "motif": None}
    if not lire or not ecrire:
        result.update(origine_restriction="permission", motif=f"Droit {'read' if not lire else 'write'} manquant sur Item ou au niveau {cint(df.permlevel)}.")
    elif df.fieldname in SYSTEME or df.fieldname.startswith("_"):
        result.update(origine_restriction="erpnext", motif="Identifiant ou champ système géré par ERPNext.")
    elif doc.doctype == "Item" and df.fieldname in OPERATIONS and not (parent.is_new() and df.fieldname == "item_code"):
        result.update(modification="operation_dediee", origine_restriction="erpnext", motif=OPERATIONS[df.fieldname],
                      operation=OPERATIONS[df.fieldname])
    elif df.fieldtype not in (*data_fieldtypes, *table_fields) or df.fieldtype == "Read Only" or df.read_only or df.get("is_virtual"):
        result.update(origine_restriction="erpnext", motif="Lecture seule, calcul ou présentation déclaré dans les métadonnées ERPNext.")
    elif df.set_only_once and not nouveau and doc.get(df.fieldname) not in (None, ""):
        result.update(origine_restriction="erpnext", motif="ERPNext déclare set_only_once : valeur déjà renseignée.")
    elif parent.docstatus == 2 or (parent.docstatus == 1 and not df.allow_on_submit):
        result.update(origine_restriction="erpnext", motif="Modification interdite dans cet état du document (docstatus / allow_on_submit).")
    else:
        readonly = _condition(df.read_only_depends_on, doc, parent)
        if readonly is None:
            result.update(modification="conditionnelle", origine_restriction="connecteur",
                          motif="Expression read_only_depends_on non interprétable sans exécuter du code ; utiliser la fiche ERPNext.")
        elif readonly:
            result.update(modification="conditionnelle", origine_restriction="erpnext",
                          motif="La condition read_only_depends_on est vraie pour les valeurs proposées.")
        else:
            result.update(modifiable=True, modification="conditionnelle" if (
                df.read_only_depends_on or df.mandatory_depends_on or df.set_only_once or df.fetch_from
                or df.fieldtype in (*table_fields, "Link", "Dynamic Link")
                or df.fieldname in ("is_stock_item", "has_serial_no", "has_batch_no", "valuation_method", "has_variants", "stock_uom")
            ) else "directe", motif="Sous réserve des validations du contrôleur ERPNext à la sauvegarde.")
    return result


def _champ(df, parent, row=None):
    courant = row or parent
    return {"champ": df.fieldname, "libelle": df.label, "type": df.fieldtype, "options": df.options,
            "doctype_lie": df.options if df.fieldtype in ("Link", *table_fields) else courant.get(df.options) if df.fieldtype == "Dynamic Link" else None,
            "champ_doctype_lie": df.options if df.fieldtype == "Dynamic Link" else None,
            "obligatoire": bool(df.reqd), "mandatory_depends_on": df.mandatory_depends_on,
            "obligatoire_actuellement": bool(df.reqd) or _condition(df.mandatory_depends_on, courant, parent),
            "read_only_depends_on": df.read_only_depends_on, "fetch_from": df.fetch_from,
            "set_only_once": bool(df.set_only_once), "permlevel": cint(df.permlevel),
            "personnalise": bool(df.get("is_custom_field")), "cache_interface": bool(df.hidden),
            **_etat(df, parent, row)}


def _systeme():
    return [frappe._dict(f) for f in std_fields if f["fieldname"] in SYSTEME]


def schema_article(code=None, table=None, ligne=None):
    if code:
        doc = _document(code)
    else:
        frappe.has_permission("Item", "read", throw=True)
        doc = frappe.new_doc("Item")
    meta = frappe.get_meta("Item")
    if table:
        df = meta.get_field(table)
        if not df or df.fieldtype not in table_fields:
            _refus("Table enfant Item inconnue.", champ=table, code="INVALID_ARGUMENT")
        if not _niveau(doc, df, "read"):
            _refus("Permission de lecture de cette table insuffisante.", origine="permission", code="PERMISSION_DENIED", table=table)
        fields = frappe.get_meta(df.options).fields
        row = next((r for r in doc.get(table) or [] if r.name == ligne), None) if ligne else frappe.new_doc(df.options)
        if row is None:
            _refus("Ligne introuvable dans cette table de cet article.", table=table, code="INVALID_ARGUMENT")
        row.parenttype = "Item"
        return {"table": table, "doctype": df.options, "champs": [_champ(f, doc, row) for f in fields],
                "identifiant_ligne": "name", "restriction_table": _etat(df, doc)}
    return {"doctype": "Item", "code": code, "utilisateur": frappe.session.user,
            "champs": [_champ(df, doc) for df in [*meta.fields, *_systeme()]],
            "tables": {df.fieldname: {"doctype": df.options, "identifiant_ligne": "name",
                       "champs": [_champ(f, doc, frappe.new_doc(df.options)) for f in frappe.get_meta(df.options).fields]}
                       for df in meta.get_table_fields() if _niveau(doc, df, "read")},
            "note": "Les contrôleurs et scripts ERPNext restent l'autorité à la sauvegarde. Un champ caché n'est pas automatiquement interdit."}


def _visible(parent, row, df):
    if not _niveau(parent, df, "read"):
        return False
    return df.fieldtype in data_fieldtypes


def _valeur(row, df):
    v = row.get(df.fieldname)
    return ("********" if v else None) if df.fieldtype == "Password" else v


def _snapshot(doc):
    values = {df.fieldname: doc.get(df.fieldname) for df in _systeme()}
    tables = {}
    for df in doc.meta.fields:
        if _visible(doc, doc, df):
            values[df.fieldname] = _valeur(doc, df)
        elif df.fieldtype in table_fields and _niveau(doc, df, "read"):
            tables[df.fieldname] = [dict({"name": r.name or "nouvelle_ligne_" + str(i + 1), "idx": r.idx}, **{
                f.fieldname: _valeur(r, f) for f in frappe.get_meta(df.options).fields if _visible(doc, r, f)})
                for i, r in enumerate(doc.get(df.fieldname) or [])]
    # Le format de comparaison doit être le même que celui reçu par le client MCP
    # (date/Decimal natifs et chaînes/nombres JSON ne constituent pas un changement).
    return json.loads(frappe.as_json({"champs": values, "tables": tables}, indent=None, ensure_ascii=False))


def lire_fiche_article(code, champs=None, tables=None):
    doc = _document(code)
    data = _snapshot(doc)
    for cle, wanted in (("champs", champs), ("tables", tables)):
        if wanted is not None:
            if not isinstance(wanted, list) or any(not isinstance(k, str) for k in wanted):
                _refus("La sélection attend une liste de noms techniques.", code="INVALID_ARGUMENT")
            for field in wanted:
                if field not in data[cle]:
                    df = doc.meta.get_field(field)
                    if df and not _niveau(doc, df, "read"):
                        _refus("Permission de lecture du champ insuffisante.", origine="permission", code="PERMISSION_DENIED", champ=field)
                    _refus("Champ/table inconnu ou sans valeur stockée.", champ=field, code="INVALID_ARGUMENT")
            data[cle] = {k: data[cle][k] for k in wanted}
    return {"code": doc.name, "modifie_le": str(doc.modified), "url": get_url("/app/item/" + doc.name), **data}


def _convertir(df, value):
    if value is None or value == "":
        return None if value is None else ""
    t = df.fieldtype
    try:
        if t == "Check":
            if value not in (0, 1, True, False, "0", "1", "true", "false"):
                raise ValueError()
            return int(value in (1, True, "1", "true"))
        if t in ("Int", "Long Int", "Float", "Currency", "Percent", "Rating", "Duration"):
            if isinstance(value, bool) or not isinstance(value, (int, float, str)):
                raise ValueError()
            n = float(value)
            if not math.isfinite(n) or (t in ("Int", "Long Int") and n != int(n)):
                raise ValueError()
            return int(n) if t in ("Int", "Long Int") else n
        if t in ("JSON", "Geolocation"):
            parsed = json.loads(value) if isinstance(value, str) else value
            return json.dumps(parsed, ensure_ascii=False, allow_nan=False)
        if not isinstance(value, str):
            raise ValueError()
        if t == "Date":
            date.fromisoformat(value)
        elif t == "Datetime":
            datetime.fromisoformat(value)
        elif t == "Time":
            time.fromisoformat(value)
        elif t == "Select" and value not in (df.options or "").split("\n"):
            raise ValueError()
        return value
    except (ValueError, TypeError, OverflowError):
        _refus("Valeur incompatible avec le type ou les options du champ.", code="INVALID_ARGUMENT", champ=df.fieldname, type=t)


def _poser(parent, row, valeurs, checks, nouveau=False):
    if not isinstance(valeurs, dict):
        _refus("valeurs doit être un objet de champs techniques.", code="INVALID_ARGUMENT")
    for name, value in valeurs.items():
        if not isinstance(name, str) or name in SYSTEME or name.startswith("_"):
            _refus("Un champ système ne peut pas être affecté directement.", champ=name)
        df = row.meta.get_field(name)
        if not df:
            _refus("Champ absent des métadonnées ERPNext.", code="INVALID_ARGUMENT", champ=name)
        if df.fieldtype in table_fields:
            _refus("Utiliser les opérations explicites de tables enfants ; aucun remplacement implicite.", champ=name)
        # Refuser les permissions avant de convertir ou inspecter la valeur demandée.
        if not (_niveau(parent, df, "read") and _niveau(parent, df, "write")):
            _refus("Permission de champ insuffisante.", origine="permission", code="PERMISSION_DENIED", champ=name)
        checks.append((row, df, nouveau, row.get(name)))
        row.set(name, _convertir(df, value))


def _verifier_champs(parent, checks):
    for row, df, nouveau, avant in checks:
        # set_only_once doit regarder la valeur d'origine, pas celle qu'on vient de poser.
        if df.set_only_once and not nouveau:
            saved = row.get(df.fieldname)
            row.set(df.fieldname, avant)
            etat = _etat(df, parent, row, nouveau)
            row.set(df.fieldname, saved)
        else:
            etat = _etat(df, parent, row, nouveau)
        if not etat["modifiable"]:
            _refus(etat["motif"], origine=etat["origine_restriction"] or "connecteur",
                   code="PERMISSION_DENIED" if etat["origine_restriction"] == "permission" else "VALIDATION_ERROR" if etat["origine_restriction"] == "erpnext" else "CONNECTOR_RESTRICTION",
                   champ=df.fieldname, operation=etat.get("operation"))
        if df.fieldtype in ("Link", "Dynamic Link") and row.get(df.fieldname):
            target = df.options if df.fieldtype == "Link" else row.get(df.options)
            if not target or not frappe.db.exists("DocType", target) or not frappe.db.exists(target, row.get(df.fieldname)):
                _refus("La référence liée n'existe pas dans le DocType attendu.", origine="erpnext",
                       code="VALIDATION_ERROR", champ=df.fieldname, doctype_lie=target)
    for row in [parent, *parent.get_all_children()]:
        for df in row.meta.fields:
            if row.get(df.fieldname) not in (None, "", []):
                continue
            required = _condition(df.mandatory_depends_on, row, parent)
            if required is None:
                _refus("Condition obligatoire non interprétable : vérifier la fiche ERPNext.", champ=df.fieldname)
            if df.reqd or required:
                _refus("Ce champ est obligatoire pour les valeurs proposées.", origine="erpnext", code="VALIDATION_ERROR", champ=df.fieldname)


def _tables(doc, operations, checks):
    if not isinstance(operations, list) or len(operations) > 1000:
        _refus("tables attend une liste d'au plus 1 000 opérations explicites.", code="INVALID_ARGUMENT")
    cibles = set()
    for operation in operations:
        if not isinstance(operation, dict) or set(operation) - {"table", "operation", "name", "valeurs"}:
            _refus("Opération de table invalide.", code="INVALID_ARGUMENT")
        table, action, name = operation.get("table"), operation.get("operation"), operation.get("name")
        df = doc.meta.get_field(table) if isinstance(table, str) else None
        if not df or df.fieldtype not in table_fields or action not in ("ajouter", "modifier", "retirer"):
            _refus("Choisir une table Item et une opération ajouter, modifier ou retirer.", code="INVALID_ARGUMENT", table=table)
        # La possibilité de modifier la table est évaluée avec toutes les valeurs finales.
        checks.append((doc, df, False, doc.get(table)))
        if action == "ajouter":
            if name is not None:
                _refus("L'identifiant d'une nouvelle ligne est attribué par ERPNext.", table=table)
            row = doc.append(table, {})
            _poser(doc, row, operation.get("valeurs", {}), checks, nouveau=True)
        else:
            if not isinstance(name, str) or not name or (table, name) in cibles:
                _refus("Donner un identifiant de ligne existante et une seule opération par ligne.", code="INVALID_ARGUMENT", table=table)
            cibles.add((table, name))
            row = next((r for r in doc.get(table) or [] if r.name == name), None)
            if not row:
                _refus("Cette ligne n'appartient pas à cette table de cet article. Relire la fiche.", code="CONFLICT", table=table, ligne=name)
            if action == "retirer":
                if "valeurs" in operation:
                    _refus("Un retrait ne prend pas de valeurs à modifier.", code="INVALID_ARGUMENT", table=table)
                if any(not _niveau(doc, f, "write") for f in row.meta.fields if f.fieldtype in data_fieldtypes):
                    _refus("Le retrait supprimerait des champs sans droit d'écriture.", origine="permission", code="PERMISSION_DENIED", table=table)
                doc.remove(row)
            else:
                _poser(doc, row, operation.get("valeurs", {}), checks)


def _diff(avant, apres):
    diff = []
    for name in avant["champs"].keys() | apres["champs"].keys():
        if name in SYSTEME:
            continue
        a, b = avant["champs"].get(name), apres["champs"].get(name)
        if a != b:
            diff.append({"champ": name, "avant": a, "apres": b})
    for table in avant["tables"].keys() | apres["tables"].keys():
        aa = {r["name"]: r for r in avant["tables"].get(table, [])}
        bb = {r["name"]: r for r in apres["tables"].get(table, [])}
        for name in sorted(aa.keys() | bb.keys()):
            if name not in aa:
                diff.append({"table": table, "ligne": name, "operation": "ajouter", "apres": bb[name]})
            elif name not in bb:
                diff.append({"table": table, "ligne": name, "operation": "retirer", "avant": aa[name]})
            elif aa[name] != bb[name]:
                diff.append({"table": table, "ligne": name, "operation": "modifier", "avant": aa[name], "apres": bb[name]})
    return diff


def _variantes(doc):
    enabled = bool(doc.has_variants and not frappe.db.get_single_value("Item Variant Settings", "do_not_update_variants"))
    names = frappe.get_all("Item", filters={"variant_of": doc.name}, pluck="name") if enabled else []
    # Une propagation native ne doit pas devenir un moyen de modifier des variantes inaccessibles.
    for name in names:
        variante = frappe.get_doc("Item", name)
        variante.check_permission("read")
        variante.check_permission("write")
    return {"propagation_native": enabled, "articles": names,
            "execution": "apres_commit_en_arriere_plan" if len(names) > 30 else "synchrone",
            "note": "ERPNext propage selon Item Variant Settings. Les tâches différées doivent être vérifiées après exécution."}


def _verifier_version(doc, appliquer, modifie_le):
    if appliquer not in (0, 1):
        _refus("appliquer doit être 0 (aperçu) ou 1 (sauvegarder).", code="INVALID_ARGUMENT")
    if appliquer and not modifie_le:
        _refus("Relire la fiche et fournir modifie_le pour appliquer sans écraser une modification concurrente.", code="CONFLICT")
    if modifie_le:
        try:
            meme_version = get_datetime(modifie_le) == get_datetime(doc.modified)
        except (ValueError, TypeError):
            _refus("modifie_le doit reprendre la valeur renvoyée par lire_fiche_article.", code="INVALID_ARGUMENT")
        if not meme_version:
            _refus("La fiche a changé. Relire les valeurs et refaire l'aperçu avant d'appliquer.", code="CONFLICT", origine="concurrence")


def renommer_article(code, nouveau_code, appliquer=0, modifie_le=None, motif=None):
    """Renommage natif sans fusion ; l'aperçu ne déclenche aucun hook."""
    if appliquer not in (0, 1):
        _refus("appliquer doit être 0 (aperçu) ou 1 (renommer).", code="INVALID_ARGUMENT")
    if not isinstance(code, str) or not code:
        _refus("code doit être le code exact de l'article existant.", code="INVALID_ARGUMENT")
    if (not isinstance(nouveau_code, str) or not nouveau_code.strip()
            or nouveau_code != nouveau_code.strip() or len(nouveau_code) > 140
            or re.search(r"[\x00-\x1f\x7f]", nouveau_code)):
        _refus("nouveau_code doit contenir 1 à 140 caractères, sans espaces aux extrémités ni caractères de contrôle.", code="INVALID_ARGUMENT")
    # Verrouiller avant de lire la version ; rename_doc ne verrouille que la cible.
    doc = frappe.get_doc("Item", code, for_update=bool(appliquer))
    doc.check_permission("read")
    doc.check_permission("write")
    _verifier_version(doc, appliquer, modifie_le)
    nouveau_code = validate_name("Item", nouveau_code)
    avant = {"code": doc.name, "item_code": doc.item_code, "nom": doc.item_name}
    apres = {"code": nouveau_code, "item_code": nouveau_code,
             "nom": nouveau_code if doc.item_name == doc.name else doc.item_name}
    result = {"code": doc.name, "ancien_code": doc.name, "nouveau_code": nouveau_code,
              "applique": False, "modifie_le": str(doc.modified), "avant": avant, "apres": apres,
              "validation_complete": False, "avertissements": [
                  "ERPNext met à jour les liens vers l'article (documents, tarifs, stock, ensembles, variantes et pièces jointes). Aucun article n'est fusionné.",
                  "L'aperçu n'exécute aucun hook. Les validations et normalisations métier s'exécutent à l'application."]}
    if doc.get("custom_sync_avec_woocommerce"):
        result["avertissements"].append("Cet article est synchronisé avec WooCommerce : vérifier la référence dans le site web après synchronisation.")
    if nouveau_code == doc.name:
        return dict(result, message="Le code est déjà identique : aucun renommage effectué.")
    if frappe.db.exists("Product Bundle", {"new_item_code": doc.name}):
        result["avertissements"].append("Le lien de l'ensemble suit le nouveau code, mais ERPNext conserve son identifiant Product Bundle. Les fonctions qui recherchent l'ensemble par cet identifiant plutôt que par new_item_code doivent être vérifiées.")
    # Autoriser une correction de casse du même article, jamais une fusion.
    cible = frappe.db.exists("Item", nouveau_code)
    if cible and cible != doc.name:
        _refus("Ce code article existe déjà. Le renommage ne fusionne pas les articles.", code="CONFLICT")
    validate_rename("Item", doc.name, nouveau_code, doc.meta, merge=False, old_doc=doc)
    if not appliquer:
        return result
    try:
        renomme = frappe.rename_doc("Item", doc.name, nouveau_code, merge=False,
                                   show_alert=False, rebuild_search=False)
        relu = _document(renomme)
        if motif:
            relu.add_comment("Comment", text="Renommage MCP : " + escape_html(str(motif)))
        # Le travail différé ne doit partir qu'après une transaction réussie.
        frappe.enqueue("frappe.utils.global_search.rebuild_for_doctype", doctype="Item", enqueue_after_commit=True)
        sauvegarde = {"code": relu.name, "item_code": relu.item_code, "nom": relu.item_name}
        return dict(result, code=relu.name, nouveau_code=relu.name, applique=True,
                    modifie_le=str(relu.modified), apres=sauvegarde, valeurs_relues=True,
                    validation_complete=True, url=get_url("/app/item/" + quote(relu.name, safe="")))
    except Exception:
        frappe.db.rollback()
        raise


def editer_article(code, valeurs=None, tables=None, appliquer=0, modifie_le=None, motif=None):
    doc = _document(code, ecriture=True)
    _verifier_version(doc, appliquer, modifie_le)
    avant, version = _snapshot(doc), str(doc.modified)
    checks = []
    _poser(doc, doc, {} if valeurs is None else valeurs, checks)
    _tables(doc, [] if tables is None else tables, checks)
    _verifier_champs(doc, checks)
    doc.check_permission("write")
    proposes = _snapshot(doc)
    changements = _diff(avant, proposes)
    secrets = [{"champ": df.fieldname, "table": row.parentfield if row.doctype != "Item" else None}
               for row, df, _, _ in checks if df.fieldtype == "Password"]
    effets = _variantes(doc) if changements or secrets else {"propagation_native": False, "articles": []}
    reponse = {"code": doc.name, "applique": False, "modifie_le": version, "changements": changements,
               "avant": avant, "apres": proposes, "variantes": effets, "validation_complete": False,
               "champs_secrets_demandes": secrets,
               "avertissements": ["L'aperçu vérifie types, références, permissions et métadonnées sans hooks. Les validations métier et normalisations complètes sont exécutées à l'application."]}
    if doc.get("custom_sync_avec_woocommerce"):
        reponse["avertissements"].append("Cet article est synchronisé avec WooCommerce : la synchronisation configurée pourra reprendre les champs sauvegardés.")
    if {"item_name", "description", "brand"}.intersection(valeurs or {}):
        reponse["avertissements"].append("ERPNext recopie le nom, la description et la marque dans les tarifs Item Price existants ; leurs montants ne sont pas modifiés par ce hook.")
    if not changements and not secrets:
        return dict(reponse, message="Aucune différence : aucune sauvegarde ni propagation déclenchée.")
    if not appliquer:
        return reponse
    try:
        variants_before = {name: _snapshot(frappe.get_doc("Item", name)) for name in effets["articles"]} if len(effets["articles"]) <= 30 else {}
        doc.save()
        if motif:
            doc.add_comment("Comment", text="Édition MCP : " + escape_html(str(motif)))
        doc.reload()
        # Le droit de lecture peut lui-même changer suite aux champs ou hooks sauvegardés.
        doc.check_permission("read")
        sauvegarde = _snapshot(doc)
        reponse.update(applique=True, modifie_le=str(doc.modified), apres=sauvegarde,
                       changements=_diff(avant, sauvegarde), validation_complete=True,
                       valeurs_relues=True, normalisations_erpnext=_diff(proposes, sauvegarde))
        effets["changements_constates"] = {}
        for name, before in variants_before.items():
            variante = frappe.get_doc("Item", name)
            variante.check_permission("read")
            effets["changements_constates"][name] = _diff(before, _snapshot(variante))
        return reponse
    except Exception:
        # Annuler également les callbacks après commit (propagation différée, notifications).
        frappe.db.rollback()
        raise


def creer_fiche_article(valeurs, tables=None, appliquer=0, motif=None):
    """Création native avec tous les champs et ajouts de lignes, sans liste métier figée."""
    if appliquer not in (0, 1):
        _refus("appliquer doit être 0 ou 1.", code="INVALID_ARGUMENT")
    doc = frappe.new_doc("Item")
    doc.check_permission("create")
    doc.check_permission("read")
    checks = []
    _poser(doc, doc, valeurs, checks, nouveau=True)
    _tables(doc, [] if tables is None else tables, checks)
    _verifier_champs(doc, checks)
    if doc.item_code and frappe.db.exists("Item", doc.item_code):
        _refus("Ce code article existe déjà.", code="CONFLICT")
    propose = _snapshot(doc)
    result = {"code": doc.item_code, "cree": False, "applique": False, "apres": propose,
              "validation_complete": False,
              "avertissements": ["Les validations métier et hooks ERPNext s'exécutent à l'application."]}
    if not appliquer:
        return result
    try:
        doc.insert()
        if motif:
            doc.add_comment("Comment", text="Création MCP : " + escape_html(str(motif)))
        doc.reload()
        doc.check_permission("read")
        sauvegarde = _snapshot(doc)
        return dict(result, code=doc.name, cree=True, applique=True, modifie_le=str(doc.modified),
                    apres=sauvegarde, validation_complete=True, valeurs_relues=True,
                    normalisations_erpnext=_diff(propose, sauvegarde), url=get_url("/app/item/" + doc.name))
    except Exception:
        frappe.db.rollback()
        raise


def champs_article(code=None, table=None, ligne=None):
    """Compatibilité : liste de champs enrichie ; le schéma complet inclut les enfants."""
    return schema_article(code, table, ligne)["champs"]


def lire_champs(code, champs=None):
    if isinstance(champs, str):
        champs = json.loads(champs)
    fiche = lire_fiche_article(code)
    fields = {c["champ"]: c for c in champs_article(code)}
    wanted = champs or list(fiche["champs"]) + list(fiche["tables"])
    values = {**fiche["champs"], **fiche["tables"]}
    if not isinstance(wanted, list) or any(k not in values for k in wanted):
        _refus("Champ inconnu ou sans permission de lecture.", code="INVALID_ARGUMENT")
    return {"code": code, "modifie_le": fiche["modifie_le"], "champs": [
        {"champ": k, "libelle": fields[k]["libelle"], "valeur": values[k], "modifiable": fields[k]["modifiable"]} for k in wanted]}


def modifier_champs(code, valeurs, motif=None, tables=None, appliquer=1, modifie_le=None):
    """Ancienne signature : écriture immédiate conservée, avec les droits et concurrence natifs."""
    if isinstance(valeurs, str):
        valeurs = json.loads(valeurs)
    # L'ancien appel n'avait pas de jeton : protège les changements pendant cet appel.
    # Le nouvel outil editer_article exige le jeton lu par le client avant toute application.
    version = modifie_le or str(_document(code, ecriture=True).modified)
    result = editer_article(code, valeurs, tables, appliquer, version, motif)
    return dict(result, modifie=sorted({c.get("champ") or c.get("table") for c in result["changements"]}))


_TEXT = lambda description: ["string", description]
_FIELDS = ["array", "Noms techniques des champs", {"items": {"type": "string"}}]
_TABLES = ["array", "Opérations explicites ; name est l'identifiant stable obtenu en lecture. Aucun remplacement de table.", {
    "items": {"type": "object", "properties": {"table": {"type": "string"},
               "operation": {"type": "string", "enum": ["ajouter", "modifier", "retirer"]},
               "name": {"type": "string"}, "valeurs": {"type": "object"}},
              "required": ["table", "operation"], "additionalProperties": False}}]
_EDIT = {"code": _TEXT("Code exact de l'article"), "valeurs": ["object", "Champs techniques. Absence = conserver ; null ou chaîne vide = demander l'effacement."],
         "tables": _TABLES, "appliquer": ["integer", "0 aperçu ; 1 sauvegarde native", {"enum": [0, 1]}],
         "modifie_le": _TEXT("Version exacte issue de lire_fiche_article ou de l'aperçu ; obligatoire à l'application"),
         "motif": _TEXT("Commentaire d'audit facultatif")}
OUTILS = {
    "renommer_article": ("Renommer le code d'un article avec mise à jour native de ses liens ERPNext, sans fusion. Aperçu par défaut ; appliquer=1 et modifie_le pour exécuter sous les permissions natives. Le nom suit le code seulement s'il était identique à l'ancien code.",
                         {"code": _EDIT["code"], "nouveau_code": _TEXT("Nouveau code exact, unique, de 1 à 140 caractères"),
                          "appliquer": _EDIT["appliquer"], "modifie_le": _EDIT["modifie_le"], "motif": _EDIT["motif"]},
                         True, ["code", "nouveau_code"]),
    "creer_fiche_article": ("Créer une fiche Item avec tous les champs standards/personnalisés et tables enfants. valeurs utilise les noms techniques (item_code, item_name, item_group, stock_uom, etc.). Aperçu par défaut, appliquer=1 pour insérer sous les permissions et validations natives.",
                            {k: v for k, v in _EDIT.items() if k not in ("code", "modifie_le")}, True, ["valeurs"]),
    "schema_article": ("Métadonnées dynamiques Item et tables enfants : tous les champs standards/personnalisés, permissions, restrictions, conditions et opérations dédiées. Ne sauvegarde rien.",
                       {"code": _TEXT("Article facultatif pour évaluer ses conditions"), "table": _TEXT("Restreindre à une table enfant"), "ligne": _TEXT("name d'une ligne de cette table pour évaluer ses conditions")}, False, []),
    "lire_fiche_article": ("Lecture native complète Item avec tables enfants, identifiants stables et modifie_le. Respecte permissions de document et niveaux de champs ; secrets masqués.",
                           {"code": _EDIT["code"], "champs": _FIELDS, "tables": _FIELDS}, False, ["code"]),
    "editer_article": ("Éditeur complet de fiche Article sous les droits natifs : champs et tables enfants, aperçu avant/après par défaut. Application atomique via ERPNext avec modifie_le obligatoire ; relit les valeurs sauvegardées et signale la propagation aux variantes. Aucun prix/stock calculé n'est écrasé directement.",
                       _EDIT, True, ["code"]),
    "champs_article": ("Champs dynamiques Item (ou table enfant), conditions, permissions et restrictions ; schema_article fournit aussi toutes les tables.",
                       {"code": _TEXT("Article facultatif"), "table": _TEXT("Table enfant facultative"), "ligne": _TEXT("Identifiant de ligne facultatif")}, False, []),
    "lire_champs": ("Lire des champs ou tables Item avec les permissions natives et modifie_le. Les lignes enfants conservent leur identifiant name.",
                    {"code": _EDIT["code"], "champs": _FIELDS}, False, ["code"]),
    "modifier_champs": ("Compatibilité de modification : champs et opérations de tables sous les permissions natives. Écriture immédiate historique ; préférer editer_article pour un aperçu et une version obligatoires.",
                        _EDIT, True, ["code", "valeurs"]),
}

INSTRUCTIONS = """Éditeur natif : schema_article découvre dynamiquement tous les champs et tables enfants.
Pour changer un code article : renommer_article(code, nouveau_code), puis appliquer=1 avec modifie_le de l'aperçu si le renommage est demandé.
Ne pas affecter directement item_code avec editer_article. Le renommage natif met à jour les liens ERPNext, sans fusion ; utiliser le nouveau code retourné pour les appels suivants.
Utiliser lire_fiche_article puis editer_article (appliquer=0), et appliquer=1 avec modifie_le lorsque l'utilisateur demande l'application.
Les champs absents sont conservés ; null et chaîne vide demandent un effacement, que les règles ERPNext peuvent refuser ou normaliser.
Les tables se modifient uniquement par opérations ajouter/modifier/retirer ; identifier une ligne existante par name.
L'aperçu ne lance pas les hooks ; l'application exécute les validations métier natives et renvoie les valeurs réellement relues.
Un refus de permission doit être résolu par l'administrateur ERP ; ne pas utiliser un ancien outil privilégié pour le contourner.
Ne jamais remplacer un refus d'édition native par modifier_article/modifier_catalogue_lot. Aucune modification arbitraire du stock comptable.
Les attributs de variantes et is_stock_item peuvent être éditables selon l'article : consulter les métadonnées et laisser ERPNext valider.
Après application, rapporter les normalisations et effets constatés sur variantes, ainsi que les éventuelles propagations différées.
"""
