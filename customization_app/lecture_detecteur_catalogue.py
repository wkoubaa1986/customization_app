"""Lectures groupées du site courant. Chaque table est lue indépendamment du nombre d’articles."""
from collections import defaultdict

import frappe
from erpnext import get_default_currency
from frappe.utils import nowdate

from customization_app import analyse_articles, marge_minimale


def _lignes(doctype, champs, **filtres):
    return frappe.get_all(doctype, fields=champs.split(), filters=filtres, order_by="name asc")


def _par(lignes, cle):
    groupes = defaultdict(list)
    for ligne in lignes:
        groupes[ligne[cle]].append(ligne)
    return groupes


def charger(categories):
    categories = set(categories)
    champs = ["name", "item_group", "disabled", "is_sales_item", "has_variants"]
    if categories & {"unites", "prix"}:
        champs.append("stock_uom")
    if categories & {"unites", "doublons"}:
        champs.append("item_name")
    if "fiche_incomplete" in categories:
        champs.extend(["description", "image", "brand", "weight_per_unit"])
        if frappe.get_meta("Item").has_field("custom_sync_avec_woocommerce"):
            champs.append("custom_sync_avec_woocommerce")
    if "prix" in categories:
        champs.extend(["is_stock_item", "valuation_rate", "last_purchase_rate"])
    if "variantes" in categories:
        champs.extend(["variant_of", "variant_based_on"])
    items = {r.name: r for r in frappe.get_all("Item", fields=champs, order_by="name asc")}
    groupes = {r.name: r for r in _lignes("Item Group", "name is_group parent_item_group")}
    d = dict(items=items, groupes=groupes, jour=nowdate())
    if categories & {"tva", "prix"}:
        d["taxes"] = analyse_articles._tax_rate_map(list(items), [i.item_group for i in items.values()],
                                                    include_item_templates="tva" in categories)
    if categories & {"prix", "unites"}:
        facteurs = {code: {i.stock_uom: 1.0} for code, i in items.items()}
        for r in _lignes("UOM Conversion Detail", "parent uom conversion_factor", parenttype="Item", parentfield="uoms"):
            if r.parent in items and r.uom:
                facteurs[r.parent][r.uom] = float(r.conversion_factor or 0)
        d["facteurs"] = facteurs
    if "unites" in categories:
        d["standards"] = _lignes("UOM Conversion Factor", "category from_uom to_uom value")
    if categories & {"prix", "ensembles"}:
        d["composants"] = _par(frappe.db.sql("""
            select b.new_item_code as ensemble, c.item_code, c.qty, c.uom
            from `tabProduct Bundle` b join `tabProduct Bundle Item` c on c.parent = b.name
            where b.disabled = 0 and c.parenttype = 'Product Bundle' and c.parentfield = 'items'
            order by b.new_item_code, c.idx
        """, as_dict=True), "ensemble")
    if "prix" in categories:
        d["tarifs"] = _par(_lignes("Item Price", "name modified item_code price_list price_list_rate selling currency "
                                   "uom valid_from valid_upto customer supplier batch_no packing_unit"), "item_code")
        d["devise"] = get_default_currency()
        d["marge"] = marge_minimale.reglage()
        d["bins"] = {}
        if d["marge"].get("source_cout") == marge_minimale.SOURCE_MOYENNE:
            d["bins"] = _par(_lignes("Bin", "item_code actual_qty stock_value", actual_qty=[">", 0]), "item_code")
    if "doublons" in categories:
        d["fournisseurs"] = _lignes("Item Supplier", "parent supplier supplier_part_no", parenttype="Item")
    if "variantes" in categories:
        attributs = defaultdict(dict)
        for r in _lignes("Item Variant Attribute", "parent attribute attribute_value", parenttype="Item", disabled=0):
            if r.attribute:
                attributs[r.parent][r.attribute] = r.attribute_value
        d["attributs"] = attributs
    if "garanties" in categories:
        regles = (_lignes("Garantie Produit", "article groupe", actif=1)
                  if frappe.db.table_exists("Garantie Produit") else [])
        d["articles_garantis"] = {r.article for r in regles if r.article}
        d["groupes_garantis"] = {r.groupe for r in regles if r.groupe}
    return d
