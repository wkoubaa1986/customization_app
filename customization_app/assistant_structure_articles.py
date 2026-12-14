"""Champs personnalisés Item et attributs partagés, sous les droits natifs ERPNext.

Aucun endpoint REST privilégié, aucun changement de rôle. Les Custom Field
utilisent le cycle Frappe (validation, cache et DDL) ; leur DDL n'est pas annulable
comme une simple transaction de données sur MariaDB.
"""
from __future__ import annotations

import re

import frappe
from frappe.utils import get_datetime

from customization_app import assistant_editeur_articles as E


def _charger(doctype, name, ecriture=False):
    doc = frappe.get_doc(doctype, name)
    doc.check_permission("read")
    if ecriture:
        doc.check_permission("write")
    return doc


def _version(doc, appliquer, modifie_le):
    if appliquer not in (0, 1):
        E._refus("appliquer doit être 0 ou 1.", code="INVALID_ARGUMENT")
    if doc.is_new():
        return
    if appliquer and not modifie_le:
        E._refus("Relire la définition et fournir modifie_le avant l'application.", code="CONFLICT")
    if modifie_le:
        try:
            identique = get_datetime(modifie_le) == get_datetime(doc.modified)
        except (TypeError, ValueError):
            E._refus("modifie_le doit reprendre la version lue.", code="INVALID_ARGUMENT")
        if not identique:
            E._refus("La définition a changé ; la relire avant modification.", code="CONFLICT", origine="concurrence")


def _lecture(doc):
    return {"nom": doc.name, "doctype": doc.doctype, "modifie_le": str(doc.modified), **E._snapshot(doc)}


def _sauver(doc, avant, appliquer, avertissements):
    propose = E._snapshot(doc)
    nouveau = bool(doc.is_new())
    changements = E._diff(avant, propose)
    result = {"nom": doc.name, "cree": False, "applique": False, "modifie_le": str(doc.modified),
              "avant": avant, "apres": propose, "changements": changements,
              "validation_complete": False, "avertissements": avertissements}
    if not appliquer or (not nouveau and not changements):
        return result
    try:
        doc.insert() if nouveau else doc.save()
        doc.reload()
        doc.check_permission("read")
        apres = E._snapshot(doc)
        return dict(result, nom=doc.name, cree=nouveau, applique=True, modifie_le=str(doc.modified),
                    apres=apres, changements=E._diff(avant, apres), valeurs_relues=True,
                    validation_complete=True, normalisations_erpnext=E._diff(propose, apres))
    except Exception:
        frappe.db.rollback()
        if doc.doctype == "Custom Field":
            frappe.clear_cache(doctype="Item")
            E._refus("La mise à jour du champ a échoué. Relire sa définition et vérifier le schéma Item avant de réessayer : un DDL MariaDB peut avoir été validé implicitement.",
                     code="SCHEMA_UPDATE_FAILED", origine="erpnext", champ=doc.fieldname)
        raise


def _champ(champ, ecriture=False):
    if not isinstance(champ, str):
        E._refus("Donner le nom technique du champ personnalisé Item.", code="INVALID_ARGUMENT")
    name = frappe.db.get_value("Custom Field", {"dt": "Item", "fieldname": champ}, "name")
    if not name:
        E._refus("Ce champ n'est pas un champ personnalisé Item. Les valeurs des champs standards s'éditent avec editer_article.",
                 code="INVALID_ARGUMENT", champ=champ)
    doc = _charger("Custom Field", name, ecriture)
    if doc.dt != "Item":
        E._refus("Seuls les champs personnalisés Item sont acceptés.")
    return doc


def lire_champ_article(champ):
    return _lecture(_champ(champ))


def _proprietes(doc, proprietes):
    if not isinstance(proprietes, dict):
        E._refus("proprietes doit être un objet de propriétés Custom Field.", code="INVALID_ARGUMENT")
    if set(proprietes) & {"dt", "fieldname", "is_system_generated"}:
        E._refus("La cible Item et le nom technique du champ ne se modifient pas.", code="INVALID_ARGUMENT")
    props = dict(proprietes)
    checks = []
    # Frappe remplit les options de ce Select dans l'interface, pas dans la méta.
    if "insert_after" in props:
        position = props.pop("insert_after")
        if position is not None and not isinstance(position, str):
            E._refus("insert_after doit être un nom technique de champ.", code="INVALID_ARGUMENT")
        if position not in (None, "", "append") and not frappe.get_meta("Item").get_field(position):
            E._refus("insert_after doit désigner un champ Item existant ou append.", code="INVALID_ARGUMENT")
        checks.append((doc, doc.meta.get_field("insert_after"), bool(doc.is_new()), doc.insert_after))
        doc.insert_after = position
    E._poser(doc, doc, props, checks, nouveau=bool(doc.is_new()))
    E._verifier_champs(doc, checks)


_SCHEMA_NOTES = [
    "Cette définition s'applique à toutes les fiches Article du site, pas à un seul article.",
    "L'aperçu ne modifie ni métadonnées ni base. Frappe valide et met à jour le schéma à l'application ; le DDL MariaDB peut provoquer un commit implicite.",
]


def creer_champ_article(champ, libelle, type_champ="Data", proprietes=None, appliquer=0):
    doc = frappe.new_doc("Custom Field")
    doc.check_permission("create")
    doc.check_permission("read")
    _version(doc, appliquer, None)
    if not isinstance(champ, str) or not re.fullmatch(r"custom_[a-z][a-z0-9_]{0,55}", champ):
        E._refus("Utiliser un nom custom_ suivi de lettres minuscules, chiffres ou underscores (63 caractères maximum).", code="INVALID_ARGUMENT")
    if frappe.get_meta("Item").get_field(champ):
        E._refus("Un champ Item porte déjà ce nom ; lire_champ_article puis modifier_champ_article.", code="CONFLICT", champ=champ)
    if proprietes is not None and not isinstance(proprietes, dict):
        E._refus("proprietes doit être un objet.", code="INVALID_ARGUMENT")
    if {"label", "fieldtype"} & set(proprietes or {}):
        E._refus("Utiliser libelle et type_champ pour le libellé et le type à la création.", code="INVALID_ARGUMENT")
    doc.dt, doc.fieldname = "Item", champ
    avant = E._snapshot(doc)
    _proprietes(doc, {"label": libelle, "fieldtype": type_champ, **(proprietes or {})})
    return dict(_sauver(doc, avant, appliquer, _SCHEMA_NOTES), champ=champ, portee="Tous les articles")


def modifier_champ_article(champ, proprietes, appliquer=0, modifie_le=None):
    doc = _champ(champ, ecriture=True)
    _version(doc, appliquer, modifie_le)
    avant = E._snapshot(doc)
    _proprietes(doc, proprietes)
    return dict(_sauver(doc, avant, appliquer, _SCHEMA_NOTES), champ=champ, portee="Tous les articles")


def _articles_attribut(nom, ecriture=False):
    names = sorted(set(frappe.get_all("Item Variant Attribute", filters={"attribute": nom, "parenttype": "Item"}, pluck="parent")))
    for name in names:
        _charger("Item", name, ecriture)
    return names


def lire_attribut(nom):
    doc = _charger("Item Attribute", nom)
    return dict(_lecture(doc), articles_concernes=_articles_attribut(nom))


_ATTR_NOTES = [
    "Attribut partagé : les changements peuvent affecter tous les modèles et variantes qui l'utilisent.",
    "Modifier une valeur peut la propager aux variantes ; modifier un abrégé peut renommer leurs codes selon les hooks ERPNext du site.",
    "Retirer une valeur utilisée ou changer une plage numérique reste soumis aux validations ERPNext à l'application.",
]


def creer_attribut(nom, valeurs=None, proprietes=None, appliquer=0):
    doc = frappe.new_doc("Item Attribute")
    doc.check_permission("create")
    doc.check_permission("read")
    _version(doc, appliquer, None)
    if not isinstance(nom, str) or not nom.strip() or nom != nom.strip():
        E._refus("Donner un nom d'attribut non vide, sans espace aux extrémités.", code="INVALID_ARGUMENT")
    if frappe.db.exists("Item Attribute", nom):
        E._refus("Cet attribut existe ; utiliser lire_attribut puis modifier_attribut.", code="CONFLICT")
    if valeurs is not None and (not isinstance(valeurs, list) or any(not isinstance(v, dict) for v in valeurs)):
        E._refus("valeurs attend une liste d'objets attribute_value / abbr.", code="INVALID_ARGUMENT")
    avant = E._snapshot(doc)
    doc.attribute_name = nom
    _modifier_attribut_doc(doc, proprietes, [
        {"table": "item_attribute_values", "operation": "ajouter", "valeurs": v} for v in valeurs or []])
    return _sauver(doc, avant, appliquer, _ATTR_NOTES)


def _modifier_attribut_doc(doc, proprietes, operations):
    if proprietes is not None and not isinstance(proprietes, dict):
        E._refus("proprietes doit être un objet.", code="INVALID_ARGUMENT")
    if "attribute_name" in (proprietes or {}):
        E._refus("Le nom de l'attribut est son identifiant ; le renommage passe par ERPNext.", code="INVALID_ARGUMENT")
    checks = []
    E._poser(doc, doc, {} if proprietes is None else proprietes, checks, nouveau=bool(doc.is_new()))
    E._tables(doc, [] if operations is None else operations, checks)
    E._verifier_champs(doc, checks)


def modifier_attribut(nom, proprietes=None, operations=None, appliquer=0, modifie_le=None):
    doc = _charger("Item Attribute", nom, ecriture=True)
    _version(doc, appliquer, modifie_le)
    avant = E._snapshot(doc)
    _modifier_attribut_doc(doc, proprietes, operations)
    articles = _articles_attribut(nom, ecriture=True)
    result = _sauver(doc, avant, appliquer, _ATTR_NOTES)
    # Les hooks du site peuvent renommer les variantes : relire les liens après sauvegarde.
    return dict(result, articles_avant=articles,
                articles_apres=_articles_attribut(nom) if result["applique"] else articles)


_TEXT = E._TEXT
_APPLIQUER = E._EDIT["appliquer"]
_VERSION = E._EDIT["modifie_le"]
_PROPS = ["object", "Propriétés techniques modifiables du document, découvertes dans ses métadonnées/sa lecture. Les champs absents sont conservés ; null demande l'effacement."]
_CHAMP = _TEXT("Nom technique du champ personnalisé Item, par exemple custom_matiere")
_NOM = _TEXT("Nom exact de l'attribut partagé")
OUTILS = {
    "lire_champ_article": ("Lire la définition d'un champ personnalisé Item et sa version modifie_le.", {"champ": _CHAMP}, False, ["champ"]),
    "creer_champ_article": ("Créer un champ personnalisé sur toutes les fiches Item via Custom Field et les permissions natives. Aperçu par défaut ; appliquer=1 met à jour le schéma Frappe. N'ajoute aucun champ à d'autres DocTypes.",
                            {"champ": _CHAMP, "libelle": _TEXT("Libellé affiché"), "type_champ": _TEXT("Type Frappe : Data par défaut, Float, Select, Link, Table, etc."),
                             "proprietes": _PROPS, "appliquer": _APPLIQUER}, True, ["champ", "libelle"]),
    "modifier_champ_article": ("Modifier la définition d'un champ personnalisé Item : label, fieldtype, options, reqd, default, description, etc. Portée : tous les articles. Frappe valide les conversions de type ; modifie_le obligatoire à l'application.",
                               {"champ": _CHAMP, "proprietes": _PROPS, "appliquer": _APPLIQUER, "modifie_le": _VERSION}, True, ["champ", "proprietes"]),
    "lire_attribut": ("Lire un Item Attribute, ses valeurs avec leurs identifiants name, sa version et les articles concernés.", {"nom": _NOM}, False, ["nom"]),
    "creer_attribut": ("Créer un attribut partagé et ses valeurs ou sa plage numérique, sous les permissions natives ERPNext. Aperçu par défaut.",
                       {"nom": _NOM, "valeurs": ["array", "Valeurs avec abrégés", {"items": {"type": "object", "properties": {
                           "attribute_value": {"type": "string"}, "abbr": {"type": "string"}}, "required": ["attribute_value", "abbr"], "additionalProperties": False}}],
                        "proprietes": _PROPS, "appliquer": _APPLIQUER}, True, ["nom"]),
    "modifier_attribut": ("Modifier les propriétés d'un attribut (numeric_values, from_range, to_range, increment, disabled) et ajouter/modifier/retirer ses valeurs par identifiant name. Utiliser table=item_attribute_values. Signale les articles concernés et les possibles renommages de variantes. modifie_le obligatoire à l'application.",
                          {"nom": _NOM, "proprietes": _PROPS, "operations": E._TABLES, "appliquer": _APPLIQUER, "modifie_le": _VERSION}, True, ["nom"]),
}

INSTRUCTIONS = """Structure des ARTICLES : creer_fiche_article accepte tous les champs techniques et les tables enfants.
creer_champ_article / lire_champ_article / modifier_champ_article gèrent les définitions Custom Field de Item ;
leur portée est toutes les fiches. Pour la valeur sur un article, utiliser editer_article.
creer_attribut / lire_attribut / modifier_attribut gèrent les attributs partagés, valeurs, abrégés et plages numériques.
Les lignes existantes sont identifiées par name, jamais remplacées implicitement. Les modifications de définitions
exigent leur modifie_le à l'application. Expliquer la portée et les effets affichés dans l'aperçu.
Tous ces outils respectent les permissions natives : ne pas contourner un refus avec un ancien outil privilégié.
"""
