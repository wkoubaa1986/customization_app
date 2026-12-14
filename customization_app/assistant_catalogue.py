"""Recherche étendue et opérations de catalogue, sans SQL ni code arbitraire côté client.

Les écritures utilisent les contrôleurs ERPNext et le rôle Assistant Articles.
Les aperçus ne sauvegardent rien ; un lot appliqué est atomique.
"""
from __future__ import annotations

import json
import math
import uuid
from contextlib import contextmanager
from copy import deepcopy

import frappe
from frappe.utils import cint, flt, getdate, nowdate

from customization_app import assistant_articles as R
from customization_app import assistant_chatgpt as A


def _json(value, kind):
    value = json.loads(value) if isinstance(value, str) else value
    if not isinstance(value, kind):
        frappe.throw("Format attendu : " + kind.__name__)
    return value


def _page(limite, debut):
    limite, debut = int(limite), int(debut)
    if not 1 <= limite <= 100 or debut < 0:
        frappe.throw("limite doit être entre 1 et 100 ; debut doit être positif ou nul.")
    return limite, debut


@contextmanager
def _atomique():
    point = "catalogue_" + uuid.uuid4().hex
    frappe.db.savepoint(point)
    try:
        yield
    except Exception:
        frappe.db.rollback(save_point=point)
        raise


def _champs_recherche():
    types = {"Data", "Link", "Select", "Check", "Int", "Float", "Currency", "Percent",
             "Date", "Datetime", "Small Text", "Text", "Text Editor", "Attach", "Attach Image"}
    return {"name", "creation", "modified"} | {
        f.fieldname for f in frappe.get_meta("Item").fields
        if f.fieldtype in types and not f.permlevel
    }


def _filtre(champ, operateur, valeur, autorises, params):
    """Identifiants vérifiés et valeurs liées séparément, y compris IN et LIKE."""
    if champ not in autorises:
        frappe.throw("Champ de recherche interdit ou inconnu : " + str(champ))
    col = "i.`" + champ + "`"
    if operateur in ("vide", "non_vide"):
        return f"ifnull({col}, '') {'=' if operateur == 'vide' else '<>'} ''"
    if operateur in ("in", "not in"):
        if not isinstance(valeur, list) or not 1 <= len(valeur) <= 100:
            frappe.throw("in / not in attendent une liste de 1 à 100 valeurs.")
        params.extend(valeur)
        return f"{col} {operateur} ({', '.join(['%s'] * len(valeur))})"
    if operateur not in ("=", "!=", ">", ">=", "<", "<=", "like", "not like"):
        frappe.throw("Opérateur de recherche non autorisé.")
    if isinstance(valeur, (list, dict)) or valeur is None:
        frappe.throw("Ce filtre attend une valeur simple non nulle.")
    params.append(valeur)
    return f"{col} {operateur} %s"


def rechercher_articles(texte=None, sans_image=0, groupes=None, exclure_groupes=None,
                        filtres=None, champs=None, nature=None, inclure_desactives=0,
                        limite=50, debut=0, tri="item_code", sens="asc"):
    R._acces()
    limite, debut = _page(limite, debut)
    autorises = _champs_recherche()
    colonnes = _json(champs, list) if champs is not None else [
        "item_code", "item_name", "item_group", "image", "is_stock_item", "has_variants", "variant_of"]
    if not colonnes or len(colonnes) > 30 or any(c not in autorises for c in colonnes):
        frappe.throw("Choisir de 1 à 30 champs connus (champs_article).")
    if tri not in autorises or sens.lower() not in ("asc", "desc"):
        frappe.throw("Tri invalide.")
    conditions, params = [], []
    if not cint(inclure_desactives):
        conditions.append("i.disabled=0")
    if texte:
        clause, values = A._mots(texte, ["i.item_code", "i.item_name", "i.description", "i.brand"])
        conditions.append("(" + clause + " or exists(select 1 from `tabItem Barcode` b "
                          "where b.parent=i.name and b.parenttype='Item' and b.barcode=%s))")
        params.extend([*values, str(texte).strip()])
    if cint(sans_image):
        conditions.append("trim(ifnull(i.image,''))=''")
    for groupes_liste, exclusion in ((groupes, False), (exclure_groupes, True)):
        if groupes_liste is None:
            continue
        noms = _json(groupes_liste, list)
        if not 1 <= len(noms) <= 100:
            frappe.throw("Choisir de 1 à 100 groupes.")
        branches = []
        for nom in noms:
            bornes = frappe.db.get_value("Item Group", nom, ["lft", "rgt"])
            if not bornes:
                frappe.throw("Groupe inconnu : " + str(nom))
            branches.append("(g.lft >= %s and g.rgt <= %s)")
            params.extend(bornes)
        conditions.append(("not " if exclusion else "") +
                          "exists (select 1 from `tabItem Group` g where g.name=i.item_group and (" +
                          " or ".join(branches) + "))")
    for f in (_json(filtres, list) if filtres is not None else []):
        if not isinstance(f, dict) or not {"champ", "operateur"} <= set(f):
            frappe.throw("Chaque filtre attend champ, operateur et valeur.")
        conditions.append(_filtre(f["champ"], f["operateur"], f.get("valeur"), autorises, params))
    natures = {"stock": "i.is_stock_item=1", "non_stock": "i.is_stock_item=0",
               "modele": "i.has_variants=1", "variante": "ifnull(i.variant_of,'')<>''",
               "ensemble": "exists(select 1 from `tabProduct Bundle` b where b.new_item_code=i.name)"}
    if nature:
        if nature not in natures:
            frappe.throw("Nature inconnue.")
        conditions.append(natures[nature])
    where = " and ".join(conditions) or "1=1"
    total = frappe.db.sql(f"select count(*) from tabItem i where {where}", params)[0][0]
    selection = ", ".join(f"i.`{c}`" for c in dict.fromkeys(["name"] + colonnes))
    rows = frappe.db.sql(f"select {selection} from tabItem i where {where} "
                         f"order by i.`{tri}` {sens}, i.name asc limit %s offset %s",
                         params + [limite, debut], as_dict=True)
    return {"total": total, "debut": debut, "articles": rows,
            "debut_suivant": debut + len(rows) if debut + len(rows) < total else None}


def listes_prix(texte=None, type_liste=None, inclure_desactivees=0):
    R._acces()
    filtres = {} if cint(inclure_desactivees) else {"enabled": 1}
    if texte:
        filtres["name"] = ["like", "%" + texte + "%"]
    if type_liste:
        if type_liste not in {"vente", "achat"}:
            frappe.throw("type_liste : vente ou achat.")
        filtres["selling" if type_liste == "vente" else "buying"] = 1
    return {"listes": frappe.get_all("Price List", filters=filtres,
                                     fields=["name", "currency", "selling", "buying", "enabled"], order_by="name")}


def groupes_promotions(texte=None, limite=50, debut=0):
    """Les promotions acceptent les parents ; groupes_articles reste réservé aux feuilles."""
    R._acces()
    limite, debut = _page(limite, debut)
    conditions, params = "1=1", []
    if texte:
        conditions = "g.name like %s"
        params.append("%" + texte + "%")
    total = frappe.db.sql("select count(*) from `tabItem Group` g where " + conditions, params)[0][0]
    groupes = frappe.db.sql("""select g.name as groupe, g.parent_item_group as parent,
        g.is_group as groupe_parent, count(i.name) as articles_actifs
        from `tabItem Group` g
        left join `tabItem Group` enfant on enfant.lft>=g.lft and enfant.rgt<=g.rgt
        left join tabItem i on i.item_group=enfant.name and i.disabled=0
        where """ + conditions + """ group by g.name,g.parent_item_group,g.is_group,g.lft
        order by g.lft,g.name limit %s offset %s""", params + [limite, debut], as_dict=True)
    return {"total": total, "groupes": groupes,
            "debut_suivant": debut + len(groupes) if debut + len(groupes) < total else None,
            "portee": "Une promotion Item Group couvre le groupe et tous ses descendants. articles_actifs inclut les descendants ; les conditions de la règle déterminent son application réelle."}


def rechercher_tarifs(liste_prix=None, article=None, texte=None, date=None, prix_min=None, prix_max=None,
                     client=None, fournisseur=None, inclure_specifiques=1, inclure_desactives=0, limite=50, debut=0):
    """Lignes Item Price, distinctes des remises calculées par Pricing Rule."""
    R._acces()
    limite, debut = _page(limite, debut)
    conditions, params = ["1=1"], []
    for valeur, dt, col in ((liste_prix, "Price List", "p.price_list"), (article, "Item", "p.item_code"),
                             (client, "Customer", "p.customer"), (fournisseur, "Supplier", "p.supplier")):
        if valeur:
            if not frappe.db.exists(dt, valeur):
                frappe.throw(dt + " introuvable : " + valeur)
            conditions.append(col + "=%s")
            params.append(valeur)
    if not cint(inclure_desactives):
        conditions.append("i.disabled=0 and l.enabled=1")
    if not cint(inclure_specifiques):
        if client or fournisseur:
            frappe.throw("Les filtres client/fournisseur nécessitent inclure_specifiques=1.")
        conditions.append("ifnull(p.customer,'')='' and ifnull(p.supplier,'')='' and ifnull(p.batch_no,'')=''")
    if texte:
        clause, values = A._mots(texte, ["i.name", "i.item_name", "i.description", "i.brand"])
        conditions.append(clause)
        params.extend(values)
    if date:
        jour = str(getdate(date))
        conditions.extend(["(p.valid_from is null or p.valid_from<=%s)", "(p.valid_upto is null or p.valid_upto>=%s)"])
        params.extend([jour, jour])
    bornes = []
    for prix, op in ((prix_min, ">="), (prix_max, "<=")):
        if prix is not None:
            prix = float(prix)
            if not math.isfinite(prix) or prix < 0:
                frappe.throw("Les bornes de prix doivent être positives ou nulles.")
            conditions.append("p.price_list_rate" + op + "%s")
            params.append(prix)
            bornes.append(prix)
    if len(bornes) == 2 and bornes[0] > bornes[1]:
        frappe.throw("prix_min doit être inférieur ou égal à prix_max.")
    base = (" from `tabItem Price` p join tabItem i on i.name=p.item_code "
            "join `tabPrice List` l on l.name=p.price_list where " + " and ".join(conditions))
    total = frappe.db.sql("select count(*)" + base, params)[0][0]
    rows = frappe.db.sql("select p.name,p.item_code,i.item_name,i.item_group,p.price_list,p.currency,"
                         "p.price_list_rate,p.uom,p.valid_from,p.valid_upto,p.customer,p.supplier,p.batch_no,"
                         "p.packing_unit,p.modified" + base + " order by p.item_code,p.price_list,p.name limit %s offset %s",
                         params + [limite, debut], as_dict=True)
    return {"total": total, "tarifs": rows,
            "debut_suivant": debut + len(rows) if debut + len(rows) < total else None,
            "portee": "Tarifs enregistrés, sans calcul des promotions. Dates, unité, client et conditionnement peuvent distinguer plusieurs tarifs du même article."}


TARIF_CHAMPS = {"item_code", "price_list", "price_list_rate", "uom", "valid_from", "valid_upto",
                "customer", "supplier", "batch_no", "packing_unit", "lead_time_days", "note"}


def _valider_apercu(doc):
    """Valider sans sauvegarder ni consommer une série de noms."""
    doc.flags.ignore_permissions = True
    doc._action = "save"
    doc.load_doc_before_save()
    doc._validate_links()
    doc.run_method("validate")
    nom_initial = doc.name
    if not doc.name:
        doc.name = "apercu-mcp"
    doc.set_parent_in_children()
    try:
        doc._validate()
    finally:
        doc.name = nom_initial
        doc.set_parent_in_children()


def enregistrer_attribut(nom, valeurs, appliquer=0):
    """Créer/réutiliser un attribut à choix, ou ajouter des valeurs sans renommer les anciennes."""
    R._acces()
    if not isinstance(nom, str) or not nom.strip() or len(nom.strip()) > 140:
        frappe.throw("Donner un nom d'attribut de 1 à 140 caractères.")
    nom = nom.strip()
    valeurs = _json(valeurs, list)
    if not 1 <= len(valeurs) <= 100:
        frappe.throw("Donner entre 1 et 100 valeurs avec leur abréviation.")
    if appliquer not in (0, 1):
        frappe.throw("appliquer doit être 0 (aperçu) ou 1 (enregistrer).")
    lignes = []
    for ligne in valeurs:
        if not isinstance(ligne, dict) or set(ligne) != {"valeur", "abrege"}:
            frappe.throw("Chaque valeur attend exactement valeur et abrege.")
        if any(not isinstance(ligne[k], str) or not ligne[k].strip() or len(ligne[k].strip()) > 140
               for k in ("valeur", "abrege")):
            frappe.throw("La valeur et son abréviation doivent contenir de 1 à 140 caractères.")
        lignes.append({"attribute_value": ligne["valeur"].strip(), "abbr": ligne["abrege"].strip()})
    for champ in ("attribute_value", "abbr"):
        if len({l[champ].casefold() for l in lignes}) != len(lignes):
            frappe.throw("Valeurs et abréviations doivent être uniques, même avec une casse différente.")
    existant = frappe.db.get_value("Item Attribute", {"attribute_name": nom}, "name")
    doc = frappe.get_doc("Item Attribute", existant) if existant else frappe.get_doc({
        "doctype": "Item Attribute", "name": nom, "attribute_name": nom, "numeric_values": 0})
    if doc.numeric_values or doc.disabled:
        frappe.throw("Cet attribut est numérique ou désactivé : il ne peut pas être modifié par cet outil.")
    existantes = {v.attribute_value.casefold(): v for v in doc.get("item_attribute_values") or []}
    abreviations = {v.abbr.casefold() for v in doc.get("item_attribute_values") or []}
    ajoutees = []
    for ligne in lignes:
        ancienne = existantes.get(ligne["attribute_value"].casefold())
        if ancienne:
            if ancienne.abbr != ligne["abbr"]:
                frappe.throw("Cette valeur existe avec une autre abréviation. Réutiliser celle donnée par attributs_articles ; aucun renommage automatique.")
            continue
        if ligne["abbr"].casefold() in abreviations:
            frappe.throw("Cette abréviation appartient déjà à une autre valeur de l'attribut.")
        doc.append("item_attribute_values", ligne)
        ajoutees.append(ligne["attribute_value"])
        abreviations.add(ligne["abbr"].casefold())
    _valider_apercu(doc)
    if appliquer and (not existant or ajoutees):
        with _atomique():
            doc.flags.ignore_permissions = True
            doc.save() if existant else doc.insert()
            R._commenter(doc, "Attribut de variantes : valeurs ajoutées : " + ", ".join(ajoutees))
    return {"nom": doc.name or nom, "applique": bool(appliquer), "cree": bool(appliquer and not existant),
            "reutilise": bool(existant and not ajoutees), "valeurs_ajoutees": ajoutees,
            "valeurs": [{"valeur": v.attribute_value, "abrege": v.abbr} for v in doc.item_attribute_values],
            "message": "Aperçu sans sauvegarde." if not appliquer else "Attribut disponible pour creer_modele puis creer_variante."}


def enregistrer_tarif(valeurs, nom=None, appliquer=0, modifie_le=None):
    R._acces()
    valeurs = _json(valeurs, dict)
    if not valeurs or set(valeurs) - TARIF_CHAMPS:
        frappe.throw("Champs autorisés pour le tarif : " + ", ".join(sorted(TARIF_CHAMPS)))
    doc = frappe.get_doc("Item Price", nom) if nom else frappe.new_doc("Item Price")
    if modifie_le and str(doc.modified) != str(modifie_le):
        frappe.throw("Le tarif a changé ; relire rechercher_tarifs.")
    if not nom and not {"item_code", "price_list", "price_list_rate"} <= set(valeurs):
        frappe.throw("Créer un tarif exige item_code, price_list et price_list_rate.")
    if nom and any(k in valeurs and valeurs[k] != doc.get(k) for k in ("item_code", "price_list")):
        frappe.throw("Un tarif existant conserve son article et sa liste ; créer un nouveau tarif pour les changer.")
    avant = {k: doc.get(k) for k in valeurs}
    for k, v in valeurs.items():
        if isinstance(v, (dict, list)):
            frappe.throw("Valeur simple requise : " + k)
        nv = R.coercer(doc.meta.get_field(k).as_dict(), v) if v is not None else None
        if isinstance(nv, (float, int)) and (not math.isfinite(nv) or nv < 0):
            frappe.throw("Montant, conditionnement et délai doivent être positifs ou nuls.")
        doc.set(k, nv)
    item = R._article(doc.item_code)
    if not nom and not doc.uom:
        doc.uom = item.sales_uom or item.stock_uom
    liste = frappe.get_doc("Price List", doc.price_list)
    if (doc.customer and not liste.selling) or (doc.supplier and not liste.buying):
        frappe.throw("Un client exige une liste de vente, un fournisseur une liste d'achat.")
    if doc.batch_no and frappe.db.get_value("Batch", doc.batch_no, "item") != item.name:
        frappe.throw("Le lot doit appartenir à l'article du tarif.")
    _valider_apercu(doc)
    champs = TARIF_CHAMPS | {"currency", "selling", "buying"}
    apres = {k: doc.get(k) for k in sorted(champs)}
    if not cint(appliquer):
        return {"applique": False, "creation": not bool(nom), "nom": nom, "avant": avant, "apres": apres}
    with _atomique():
        doc.save() if nom else doc.insert()
        R._commenter(item, "Tarif " + doc.name + " mis à jour dans " + doc.price_list)
    return {"applique": True, "nom": doc.name, "modifie_le": doc.modified, "valeurs": apres,
            "url": frappe.utils.get_url("/app/item-price/" + doc.name)}


def rechercher_ensembles(composant=None, texte=None, inclure_desactives=0, limite=50, debut=0):
    R._acces()
    limite, debut = _page(limite, debut)
    conditions, params = ["1=1"], []
    if not cint(inclure_desactives):
        conditions.append("b.disabled=0 and i.disabled=0")
    if composant:
        conditions.append("exists(select 1 from `tabProduct Bundle Item` c where c.parent=b.name "
                          "and c.parenttype='Product Bundle' and c.item_code=%s)")
        params.append(composant)
    if texte:
        conditions.append("(b.new_item_code like %s or i.item_name like %s)")
        params.extend(["%" + texte + "%"] * 2)
    base = " from `tabProduct Bundle` b join tabItem i on i.name=b.new_item_code where " + " and ".join(conditions)
    total = frappe.db.sql("select count(*)" + base, params)[0][0]
    rows = frappe.db.sql("select b.name, b.new_item_code code, i.item_name nom, b.disabled" + base +
                         " order by b.name limit %s offset %s", params + [limite, debut], as_dict=True)
    for row in rows:
        row["composants"] = frappe.get_all("Product Bundle Item", filters={"parent": row.name,
                            "parenttype": "Product Bundle"}, fields=["item_code", "qty", "uom"], order_by="idx")
    return {"total": total, "ensembles": rows,
            "debut_suivant": debut + len(rows) if debut + len(rows) < total else None}


OPERATIONS = {"modifier_article", "modifier_champs", "definir_prix", "modifier_ensemble"}


def modifier_catalogue_lot(operations, appliquer=0):
    """Un lot explicite évite de modifier implicitement tous les résultats d'une recherche."""
    import inspect
    R._acces()
    operations = _json(operations, list)
    if not 1 <= len(operations) <= 100:
        frappe.throw("Un lot contient de 1 à 100 opérations.")
    apercu = []
    for op in operations:
        if not isinstance(op, dict) or op.get("outil") not in OPERATIONS:
            frappe.throw("Outil non autorisé dans le lot.")
        args = _json(op.get("arguments"), dict)
        inspect.signature(getattr(R, op["outil"])).bind(**args)
        doc = R._article(args.get("code"))
        apercu.append({"outil": op["outil"], "code": doc.name, "nom": doc.item_name,
                       "arguments": args, "modifie_le": doc.modified})
    if not cint(appliquer):
        return {"applique": False, "operations": apercu,
                "message": "Aperçu sans écriture. Les validations métier ERPNext seront exécutées à l'application."}
    with _atomique():
        resultats = [getattr(R, op["outil"])(**op["arguments"]) for op in apercu]
    return {"applique": True, "nombre": len(resultats), "resultats": resultats}


def remplacer_composant(ancien, nouveau, ensembles, facteur=1, appliquer=0):
    R._acces()
    codes = R.lire_codes(ensembles)
    facteur = float(facteur)
    if not 1 <= len(codes) <= 100 or not math.isfinite(facteur) or facteur <= 0 or ancien == nouveau:
        frappe.throw("Choisir 1 à 100 ensembles, deux composants distincts et un facteur positif.")
    R._article(nouveau)
    operations = []
    for code in codes:
        nom = frappe.db.get_value("Product Bundle", {"new_item_code": code}, "name")
        if not nom:
            frappe.throw("Ensemble inconnu : " + code)
        pb = frappe.get_doc("Product Bundle", nom)
        composants = {r.item_code: flt(r.qty) for r in pb.items}
        if ancien not in composants:
            frappe.throw("Composant absent de l'ensemble : " + code)
        composants[nouveau] = composants.get(nouveau, 0) + composants.pop(ancien) * facteur
        erreurs = R._verifier_composants(composants, code)
        if erreurs:
            frappe.throw(" ".join(erreurs))
        operations.append({"outil": "modifier_ensemble", "arguments": {"code": code, "composants": composants}})
    return modifier_catalogue_lot(operations, appliquer)


# Champs explicitement autorisés : jamais de condition Python, droits, SQL ou nom de doctype libre.
PROMO_CHAMPS = set("""title disable apply_on items item_groups brands selling buying applicable_for
customer customer_group territory sales_partner campaign supplier supplier_group company currency
valid_from valid_upto min_qty max_qty min_amt max_amt warehouse for_price_list
price_or_product_discount rate_or_discount rate discount_percentage discount_amount
same_item free_item free_qty free_item_uom free_item_rate round_free_qty
has_priority priority apply_multiple_pricing_rules apply_discount_on_rate
mixed_conditions apply_rule_on_other other_item_code other_item_group other_brand
is_recursive recurse_for apply_recursion_over margin_type margin_rate_or_amount
apply_discount_on rule_description""".split())
TABLES_PROMO = {"items": {"item_code", "uom"}, "item_groups": {"item_group", "uom"}, "brands": {"brand", "uom"}}


def schema_promotions():
    R._acces()
    meta = frappe.get_meta("Pricing Rule")
    champs = []
    for f in meta.fields:
        if f.fieldname not in PROMO_CHAMPS:
            continue
        c = {"champ": f.fieldname, "libelle": f.label, "type": f.fieldtype,
             "obligatoire": bool(f.reqd), "options": f.options, "defaut": f.default}
        if f.fieldname in TABLES_PROMO:
            c["colonnes"] = [{"champ": x.fieldname, "type": x.fieldtype, "options": x.options}
                              for x in frappe.get_meta(f.options).fields if x.fieldname in TABLES_PROMO[f.fieldname]]
        champs.append(c)
    return {"doctype": "Pricing Rule", "champs": champs,
            "societe": A.CD.COMPANY, "listes_de_prix": R._listes(),
            "exemple": {"title": "Remise 10 %", "apply_on": "Item Code", "items": [{"item_code": "CODE-EXISTANT"}],
                        "selling": 1, "buying": 0, "currency": "TND", "price_or_product_discount": "Price",
                        "rate_or_discount": "Discount Percentage", "discount_percentage": 10, "for_price_list": R.LISTE_VENTE,
                        "valid_from": nowdate(), "disable": 1}}


def rechercher_promotions(texte=None, article=None, actif=None, date=None, limite=50, debut=0,
                          liste_prix=None, inclure_generales=1, groupe=None):
    R._acces()
    limite, debut = _page(limite, debut)
    conditions, params = ["1=1"], []
    if liste_prix:
        liste = frappe.get_doc("Price List", liste_prix)
        conditions.append("(p.for_price_list=%s or ifnull(p.for_price_list,'')='')" if cint(inclure_generales)
                          else "p.for_price_list=%s")
        params.append(liste_prix)
        conditions.append("(ifnull(p.currency,'')='' or p.currency=%s)")
        params.append(liste.currency)
        conditions.append("(p.selling=1 and %s=1 or p.buying=1 and %s=1)")
        params.extend([cint(liste.selling), cint(liste.buying)])
    if texte:
        conditions.append("(p.name like %s or p.title like %s or p.promotional_scheme like %s)")
        params.extend(["%" + texte + "%"] * 3)
    if actif is not None:
        conditions.append("p.disable=%s")
        params.append(0 if cint(actif) else 1)
    if date:
        jour = str(getdate(date))
        conditions.extend(["(p.valid_from is null or p.valid_from<=%s)", "(p.valid_upto is null or p.valid_upto>=%s)"])
        params.extend([jour, jour])
    if groupe:
        if not frappe.db.exists("Item Group", groupe):
            frappe.throw("Groupe d'articles inconnu : " + groupe)
        conditions.append("exists(select 1 from `tabPricing Rule Item Group` c where c.parent=p.name and c.item_group=%s)")
        params.append(groupe)
    if article:
        item = R._article(article)
        bornes = frappe.db.get_value("Item Group", item.item_group, ["lft", "rgt"])
        conditions.append("""(p.apply_on='Transaction' or
          exists(select 1 from `tabPricing Rule Item Code` c where c.parent=p.name and c.item_code=%s) or
          exists(select 1 from `tabPricing Rule Brand` c where c.parent=p.name and c.brand=%s) or
          exists(select 1 from `tabPricing Rule Item Group` c join `tabItem Group` g on g.name=c.item_group
                 where c.parent=p.name and g.lft<=%s and g.rgt>=%s))""")
        params.extend([article, item.brand or "", *(bornes or (0, 0))])
    base = " from `tabPricing Rule` p where " + " and ".join(conditions)
    total = frappe.db.sql("select count(*)" + base, params)[0][0]
    rows = frappe.db.sql("select p.name,p.title,p.disable,p.apply_on,p.valid_from,p.valid_upto,"
                         "p.rate_or_discount,p.discount_percentage,p.discount_amount,p.rate,p.currency,"
                         "p.price_or_product_discount,p.promotional_scheme,p.for_price_list,p.selling,p.buying" + base +
                         " order by p.modified desc,p.name limit %s offset %s", params + [limite, debut], as_dict=True)
    return {"total": total, "promotions": rows, "selection": "Règles candidates ; simuler_promotions vérifie leur application réelle.",
            "debut_suivant": debut + len(rows) if debut + len(rows) < total else None}


def fiche_promotion(nom):
    R._acces()
    doc = frappe.get_doc("Pricing Rule", nom)
    return {"nom": doc.name, "modifie_le": doc.modified,
            "valeurs": {k: doc.get(k) for k in sorted(PROMO_CHAMPS) if doc.meta.has_field(k)},
            "programme_source": doc.promotional_scheme,
            "condition_personnalisee": bool(doc.condition),
            "url": frappe.utils.get_url("/app/pricing-rule/" + doc.name)}


def enregistrer_promotion(valeurs, nom=None, appliquer=0, modifie_le=None):
    R._acces()
    valeurs = deepcopy(_json(valeurs, dict))
    if not valeurs or set(valeurs) - PROMO_CHAMPS:
        frappe.throw("Champs de promotion non autorisés ; consulter schema_promotions.")
    doc = frappe.get_doc("Pricing Rule", nom) if nom else frappe.new_doc("Pricing Rule")
    if nom and doc.promotional_scheme:
        frappe.throw("Cette règle est générée par le programme " + doc.promotional_scheme +
                     ". Modifier le programme dans ERPNext pour ne pas désynchroniser ses règles.")
    if nom and doc.condition:
        frappe.throw("Cette règle contient une condition Python : modification réservée à ERPNext.")
    if modifie_le and str(doc.modified) != str(modifie_le):
        frappe.throw("La promotion a changé depuis sa lecture ; relire fiche_promotion.")
    if not nom:
        doc.update({"selling": 1, "buying": 0, "disable": 1, "company": A.CD.COMPANY,
                    "currency": frappe.db.get_value("Company", A.CD.COMPANY, "default_currency"),
                    "price_or_product_discount": "Price", "valid_from": nowdate()})
    avant = {k: doc.get(k) for k in valeurs}
    for k, v in valeurs.items():
        f = doc.meta.get_field(k)
        if not f or f.read_only:
            frappe.throw("Champ non modifiable : " + k)
        if k in TABLES_PROMO:
            rows = _json(v, list)
            if len(rows) > 100 or any(not isinstance(r, dict) or set(r) - TABLES_PROMO[k] for r in rows):
                frappe.throw("Lignes de promotion invalides (100 maximum, voir schema_promotions).")
            doc.set(k, rows)
        else:
            if isinstance(v, (dict, list)):
                frappe.throw("Valeur simple requise : " + k)
            nv = R.coercer(f.as_dict(), v) if v is not None else None
            if isinstance(nv, (int, float)) and not math.isfinite(nv):
                frappe.throw("Nombre non fini interdit.")
            doc.set(k, nv)
    _valider_apercu(doc)
    if not cint(appliquer):
        return {"applique": False, "creation": not bool(nom), "nom": nom,
                "avant": avant, "apres": {k: doc.get(k) for k in PROMO_CHAMPS if doc.meta.has_field(k)}}
    with _atomique():
        doc.save() if nom else doc.insert()
        R._commenter(doc, "Promotion modifiée" if nom else "Promotion créée")
    return dict(fiche_promotion(doc.name), applique=True)


def simuler_promotions(articles, client=None, liste_prix=R.LISTE_VENTE, date=None, entrepot=None):
    """Moteur ERPNext, sans document de vente ni mouvement comptable/stock."""
    R._acces()
    from erpnext.accounts.doctype.pricing_rule.pricing_rule import get_pricing_rule_for_item
    articles = _json(articles, list)
    if not 1 <= len(articles) <= 100:
        frappe.throw("Une simulation contient 1 à 100 lignes.")
    liste = frappe.get_doc("Price List", liste_prix)
    if not liste.enabled or not liste.selling:
        frappe.throw("Choisir une liste de vente active.")
    devise = frappe.db.get_value("Company", A.CD.COMPANY, "default_currency")
    if liste.currency != devise:
        frappe.throw("La simulation attend une liste dans la devise de la société.")
    ctx = frappe._dict(doctype="Sales Order", company=A.CD.COMPANY, currency=devise,
                       conversion_rate=1, plc_conversion_rate=1, price_list=liste_prix,
                       transaction_date=str(getdate(date or nowdate())), transaction_type="selling", items=[])
    if client:
        c = frappe.get_doc("Customer", client)
        ctx.update(customer=c.name, customer_group=c.customer_group, territory=c.territory)
    if entrepot and not frappe.db.exists("Warehouse", entrepot):
        frappe.throw("Entrepôt inconnu.")
    for idx, row in enumerate(articles):
        if not isinstance(row, dict) or set(row) - {"code", "quantite", "prix"}:
            frappe.throw("Chaque ligne attend code, quantite et éventuellement prix.")
        item = R._article(row.get("code"))
        qty = float(row.get("quantite", 1))
        if qty <= 0 or not math.isfinite(qty) or item.disabled or item.has_variants:
            frappe.throw("Article désactivé, modèle ou quantité invalide.")
        rate = row.get("prix")
        if rate is None:
            prices = frappe.get_all("Item Price", filters={"item_code": item.name, "price_list": liste_prix},
                                   fields=["price_list_rate", "valid_from", "valid_upto", "customer", "supplier", "batch_no", "uom", "packing_unit"],
                                   order_by="valid_from desc, modified desc")
            prices = [p for p in prices if (not p.valid_from or str(p.valid_from) <= ctx.transaction_date)
                      and (not p.valid_upto or str(p.valid_upto) >= ctx.transaction_date)
                      and (not p.customer or p.customer == client) and not p.supplier and not p.batch_no
                      and (not p.uom or p.uom == item.stock_uom) and flt(p.packing_unit) in (0, 1)]
            prices.sort(key=lambda p: bool(p.customer), reverse=True)
            if not prices:
                frappe.throw("Prix absent pour " + item.name + " ; préciser prix dans la ligne.")
            rate = prices[0].price_list_rate
        rate = float(rate)
        if not math.isfinite(rate) or rate < 0:
            frappe.throw("Prix invalide.")
        ctx["items"].append(frappe._dict(doctype="Sales Order Item", parenttype="Sales Order", name="simulation-" + str(idx),
                                     item_code=item.name, item_group=item.item_group, brand=item.brand,
                                     qty=qty, stock_qty=qty, uom=item.stock_uom, stock_uom=item.stock_uom,
                                     conversion_factor=1, price_list_rate=rate, rate=rate, amount=qty * rate,
                                     warehouse=entrepot))
    lignes = [dict(r) for r in ctx.pop("items")]
    # Contexte construit côté serveur : aucun doctype ni document arbitraire fourni
    # par le client. Le rôle Articles autorise ce calcul sans droits sur les commandes.
    panier = frappe.get_doc(dict(ctx, items=lignes, delivery_date=ctx.transaction_date,
                                total=sum(r["amount"] for r in lignes), total_qty=sum(r["qty"] for r in lignes)))
    resultats = [get_pricing_rule_for_item(frappe._dict(dict(ctx, **row)), doc=panier) for row in lignes]
    return {"simulation": True, "date": ctx.transaction_date, "devise": devise, "client": client,
            "liste_prix": liste_prix, "lignes": lignes, "resultats_erpnext": resultats,
            "limites": "Simulation des remises sur les tarifs de la liste, sans calcul de TVA ni remise globale Transaction ; aucune commande créée. Vérifier les conditions dépendant de champs du devis complet sur un devis ERPNext."}


def _s(description):
    return ["string", description]


def _arr(description, items=None):
    return ["array", description, {"items": items or {"type": "string"}}]


_APPLIQUER = ["integer", "0 = aperçu sans sauvegarde (défaut), 1 = appliquer la demande autorisée", {"enum": [0, 1]}]
_PAGE = {"limite": ["integer", "1 à 100 résultats", {"minimum": 1, "maximum": 100}],
         "debut": ["integer", "Position de départ, puis debut_suivant", {"minimum": 0}]}
OUTILS = {
    "groupes_promotions": ("Lister les groupes utilisables dans une promotion : parents et feuilles, y compris la racine pour tout le catalogue. Une règle sur un parent inclut ses descendants. Renvoie le nombre d'articles actifs dans ce périmètre.", {
        "texte": _s("Partie du nom de groupe"), **_PAGE}, False, []),
    "enregistrer_attribut": ("Créer ou réutiliser un attribut de variantes à choix (ex. Configuration électrique). Ajoute des valeurs sans supprimer/renommer les existantes ; même appel = aucun doublon. Aperçu par défaut, appliquer=1 enregistre. Ne crée aucun article.", {
        "nom": _s("Nom exact de l'attribut"),
        "valeurs": _arr("Valeurs et abréviations qui composeront les codes variantes", {
            "type": "object", "properties": {"valeur": {"type": "string"}, "abrege": {"type": "string"}},
            "required": ["valeur", "abrege"], "additionalProperties": False}),
        "appliquer": _APPLIQUER}, True, ["nom", "valeurs"]),
    "listes_prix": ("Lister les listes de prix ERPNext de vente et d'achat : nom exact, devise, état. Sert à choisir une liste pour les tarifs et promotions.", {
        "texte": _s("Partie du nom"), "type_liste": ["string", "Type facultatif", {"enum": ["vente", "achat"]}],
        "inclure_desactivees": ["integer", "1 pour inclure les listes désactivées"]}, False, []),
    "rechercher_tarifs": ("Rechercher tous les tarifs enregistrés d'articles, par liste de prix, dates, montant ou client. Donne les identifiants pour modifier précisément un tarif. Sans filtres, parcourt toutes les listes actives.", {
        "liste_prix": _s("Liste exacte ; omettre pour toutes"), "article": _s("Code exact d'article"),
        "texte": _s("Mots de l'article"), "date": _s("Date de validité YYYY-MM-DD ; omise : toutes les périodes"),
        "prix_min": ["number", "Montant minimum", {"minimum": 0}], "prix_max": ["number", "Montant maximum", {"minimum": 0}],
        "client": _s("Uniquement les tarifs de ce client"), "fournisseur": _s("Uniquement les tarifs de ce fournisseur"),
        "inclure_specifiques": ["integer", "1 par défaut ; 0 exclut les tarifs propres à un client, fournisseur ou lot"],
        "inclure_desactives": ["integer", "1 inclut les articles et listes désactivés"], **_PAGE}, False, []),
    "enregistrer_tarif": ("Créer ou modifier précisément un tarif Item Price : liste, montant, unité, dates, client/fournisseur. Aperçu par défaut ; choisir le nom via rechercher_tarifs pour modifier. Pour une remise calculée utiliser enregistrer_promotion.", {
        "valeurs": ["object", "Champs natifs du tarif ; null efface un champ facultatif", {"properties": {
            "item_code": {"type": "string"}, "price_list": {"type": "string"}, "price_list_rate": {"type": "number", "minimum": 0},
            "uom": {"type": "string"}, "valid_from": {"type": ["string", "null"]}, "valid_upto": {"type": ["string", "null"]},
            "customer": {"type": ["string", "null"]}, "supplier": {"type": ["string", "null"]}, "batch_no": {"type": ["string", "null"]},
            "packing_unit": {"type": "integer", "minimum": 0}, "lead_time_days": {"type": "integer", "minimum": 0},
            "note": {"type": ["string", "null"]}}, "additionalProperties": False}],
        "nom": _s("Identifiant Item Price à modifier ; omis : création"), "appliquer": _APPLIQUER,
        "modifie_le": _s("Date de modification lue dans rechercher_tarifs, pour refuser un conflit")}, True, ["valeurs"]),
    "rechercher_articles": ("Recherche dans TOUT le catalogue, sans filtre obligatoire : articles, services, variantes, modèles et ensembles. Filtres facultatifs, pagination avec total et debut_suivant ; inclure_desactives=1 pour absolument tous.", {
        "texte": _s("Code, nom, description, marque ou code-barres exact"), "sans_image": ["integer", "1 = sans photo"],
        "groupes": _arr("Familles à inclure avec tous leurs descendants"),
        "exclure_groupes": _arr("Familles à exclure avec tous leurs descendants ; ex. Services & Interventions"),
        "filtres": _arr("Filtres combinés par ET", {"type": "object", "properties": {
            "champ": {"type": "string"}, "operateur": {"type": "string", "enum": ["=", "!=", ">", ">=", "<", "<=", "in", "not in", "like", "not like", "vide", "non_vide"]},
            "valeur": {}}, "required": ["champ", "operateur"], "additionalProperties": False}),
        "champs": _arr("Colonnes techniques (champs_article), image et item_group disponibles"),
        "nature": ["string", "Type facultatif", {"enum": ["stock", "non_stock", "modele", "variante", "ensemble"]}],
        "inclure_desactives": ["integer", "Inclure les désactivés"], "tri": _s("Champ de tri, item_code par défaut"),
        "sens": ["string", "Sens", {"enum": ["asc", "desc"]}], **_PAGE}, False, []),
    "rechercher_ensembles": ("Lister les ensembles et leurs composants ; trouver tous les ensembles utilisant un composant.", {
        "composant": _s("Code du composant recherché"), "texte": _s("Code ou nom du parent"),
        "inclure_desactives": ["integer", "Inclure les ensembles désactivés"], **_PAGE}, False, []),
    "modifier_catalogue_lot": ("Prévisualiser ou appliquer atomiquement jusqu'à 100 modifications de fiches, champs, prix et ensembles.", {
        "operations": _arr("Liste explicite des actions", {"type": "object", "properties": {
            "outil": {"type": "string", "enum": sorted(OPERATIONS)}, "arguments": {"type": "object"}},
            "required": ["outil", "arguments"], "additionalProperties": False}), "appliquer": _APPLIQUER}, True, ["operations"]),
    "remplacer_composant": ("Remplacer un composant dans une liste explicite d'ensembles, avec adaptation de quantité et aperçu.", {
        "ancien": _s("Composant à remplacer"), "nouveau": _s("Nouveau composant"),
        "ensembles": _arr("Codes des articles parents"), "facteur": ["number", "Multiplicateur de quantité, défaut 1"],
        "appliquer": _APPLIQUER}, True, ["ancien", "nouveau", "ensembles"]),
    "schema_promotions": ("Champs et options natives ERPNext pour les promotions : remises, prix imposés, articles gratuits, quantités, dates, clients et priorités.", {}, False, []),
    "rechercher_promotions": ("Chercher les règles tarifaires et promotions ERPNext, y compris celles générées par un programme promotionnel.", {
        "texte": _s("Nom, titre ou programme"), "article": _s("Article : sélection de règles candidates"),
        "groupe": _s("Nom exact d'un groupe directement ciblé par la règle ; ne recherche pas les règles des groupes ancêtres"),
        "liste_prix": _s("Liste exacte : sélectionner ses règles candidates"),
        "inclure_generales": ["integer", "Avec liste_prix : 1 inclut les promotions sans liste spécifique ; 0 uniquement celles liées à cette liste"],
        "actif": ["integer", "1 activées, 0 désactivées, omis toutes"], "date": _s("Validité à une date YYYY-MM-DD"), **_PAGE}, False, []),
    "fiche_promotion": ("Détail complet d'une règle de promotion ERPNext et programme source éventuel.", {"nom": _s("Identifiant Pricing Rule")}, False, ["nom"]),
    "enregistrer_promotion": ("Créer, modifier, activer ou désactiver une promotion par liste et par articles ou groupes (descendants inclus). apply_on=Item Code avec items=[{item_code:CODE}], ou Item Group avec item_groups=[{item_group:GROUPE}]. for_price_list cible une liste ; vide = générale. Aperçu validé par défaut ; nouvelles règles désactivées par défaut. Les règles générées par un programme se modifient dans ERPNext.", {
        "valeurs": ["object", "Champs natifs donnés par schema_promotions ; disable=1 désactive, disable=0 active"],
        "nom": _s("Identifiant existant pour modifier ; omettre pour créer"), "appliquer": _APPLIQUER,
        "modifie_le": _s("Valeur lue dans fiche_promotion pour refuser une modification concurrente")}, True, ["valeurs"]),
    "simuler_promotions": ("Simuler les promotions d'un panier avec le moteur ERPNext sans créer de commande. Retourne les règles, remises et articles gratuits applicables.", {
        "articles": _arr("Panier, prix facultatif dans la devise de la liste", {"type": "object", "properties": {
            "code": {"type": "string"}, "quantite": {"type": "number", "exclusiveMinimum": 0}, "prix": {"type": "number", "minimum": 0}},
            "required": ["code"], "additionalProperties": False}), "client": _s("Client facultatif"),
        "liste_prix": _s("Liste de vente, Vente standard par défaut"), "date": _s("YYYY-MM-DD, aujourd'hui par défaut"),
        "entrepot": _s("Entrepôt facultatif")}, False, ["articles"]),
}

INSTRUCTIONS_PROMOTIONS = """Tarifs et promotions : lire listes_prix pour les noms, devises et types vente/achat.
rechercher_tarifs donne les lignes Item Price ; enregistrer_tarif crée ou modifie un tarif précis sans écraser les autres.
Pour une promotion, consulter schema_promotions et rechercher_promotions pour repérer les règles déjà présentes.
Utiliser enregistrer_promotion avec apply_on='Item Code' et items=[{'item_code':'CODE'}] pour les articles,
ou apply_on='Item Group' et item_groups=[{'item_group':'GROUPE'}] pour une famille et tous ses descendants.
groupes_promotions découvre les parents, feuilles et racine ; rechercher_articles(groupes=[...]) montre le périmètre.
Ne pas limiter les promotions aux groupes feuilles. La racine couvre tout le catalogue.
for_price_list cible une liste exacte. Pour plusieurs listes choisies, créer une règle par liste ; pour toutes les listes
compatibles, laisser for_price_list vide. Vérifier selling/buying et currency avec les listes demandées.
Les montants fixes sont dans la devise de la règle. Ne pas modifier les prix de base pour une remise temporaire.
Présenter la portée, les dates, seuils et priorité de l'aperçu (appliquer=0). appliquer=1 enregistre la demande autorisée ;
disable=0 active la règle, disable=1 la désactive. Une nouvelle règle est désactivée si disable est omis.
Après application, relire fiche_promotion et simuler_promotions pour chaque liste de vente concernée et une liste hors cible.
La simulation utilise le moteur ERPNext dans la devise de la société, sans taxes ni commande sauvegardée ; elle ne couvre
pas les remises globales Transaction. Les règles concurrentes et priorités peuvent changer le résultat.
Les règles provenant d'un Promotional Scheme sont consultables ; elles se modifient dans leur programme source ERPNext.
"""

INSTRUCTIONS = """Catalogue étendu : utilise rechercher_articles pour les questions sur les photos, groupes, champs ou exclusions.
Attributs : attributs_articles lit les noms, valeurs et abréviations. enregistrer_attribut crée ou complète un attribut
à choix, avec aperçu par défaut ; appliquer=1 sauvegarde la demande autorisée. Réutiliser les abréviations existantes.
Un parent de regroupement sans stock se crée avec creer_modele(stock_suivi=0), puis ses variantes avec
creer_variante(stock_suivi=1), sans composants si aucun Product Bundle n'est demandé. Omettre prix pour ne créer aucun tarif.
Lire les fiches après création et rechercher les codes/combinaisons existants avant chaque reprise pour éviter les doublons.
Les caractéristiques communes vont dans la description du modèle ; les particularités d'une variante dans sa description
via modifier_article. Les puissances exactes et réglages propres à chaque fabrication vont dans la fiche de fabrication,
pas dans un attribut supplémentaire si plusieurs puissances doivent partager le même code.
« Tous les articles » : rechercher_articles sans filtre ; inclure_desactives=1 pour inclure aussi les désactivés.
Parcourir debut_suivant si une liste complète est demandée. Les services, modèles, variantes et ensembles sont inclus par défaut.
Créer un article : creer_article avec code, nom, groupe et prix={"Vente standard": montant, "Compte Pro": montant, ...}.
listes_prix donne les listes exactes. rechercher_tarifs permet de comparer les tarifs d'un article dans toutes les listes,
de consulter les tarifs datés ou propres à un client et leurs identifiants. definir_prix gère le tarif de base par liste ;
enregistrer_tarif gère un tarif précis, ses dates et conditions avec aperçu, sans écraser les autres tarifs.
Pour une promotion limitée à une liste, enregistrer_promotion avec valeurs.for_price_list égal au nom de la liste.
Ne pas modifier le prix de base pour simuler une remise temporaire. Si plusieurs listes sont demandées, créer une règle par liste.
rechercher_promotions(liste_prix=..., inclure_generales=0) liste uniquement les règles spécifiques à cette liste ;
avec inclure_generales=1, les règles générales candidates sont aussi incluses. Toujours vérifier par simuler_promotions(liste_prix=...).
Pour « articles sans photo hors main-d'œuvre et services », appelle rechercher_articles(sans_image=1,
exclure_groupes=["Services & Interventions"]). Les ensembles peuvent être non stockés : ne pas les exclure comme services.
Les résultats sont paginés ; total est le nombre complet, debut_suivant permet de continuer.
Les champs image et item_group sont disponibles : aucun export ni session web ERP n'est nécessaire.
Les modifications par lot portent sur des codes explicites, avec aperçu appliquer=0 puis appliquer=1 pour exécuter la demande.
Promotions ERPNext : schema_promotions puis rechercher_promotions/fiche_promotion avant modification.
enregistrer_promotion utilise les règles natives Pricing Rule : remise %, montant, prix fixe ou article offert,
seuils de quantité, dates, client/groupe, liste de prix et priorités. Utilise simuler_promotions pour vérifier le panier.
Les règles provenant de Promotional Scheme sont consultables ; leur modification reste dans leur programme ERPNext.
Ne jamais présenter une simulation avant taxes comme le total TTC d'un devis validé.
""" + INSTRUCTIONS_PROMOTIONS
