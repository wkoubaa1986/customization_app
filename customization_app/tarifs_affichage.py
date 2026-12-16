"""Lecture commune des tarifs publics et des paliers candidats, avant le contrôle de marge."""

from collections import defaultdict
from hashlib import sha256

import frappe
from frappe.utils import cint, flt, today

TVA_PAR_DEFAUT = 19.0
LISTE_SITE = "Vente standard"


def articles_site(serveur, item_code=None):
    """Liens tarifés par ce serveur, communs au rapport et à la synchronisation des prix."""
    return frappe.db.sql("""
        SELECT l.name AS lien, i.name AS item_code, i.variant_of, i.item_group, i.item_name,
               l.woocommerce_server, l.woocommerce_id, modele.woocommerce_id AS id_modele
        FROM `tabItem WooCommerce Server` l
        JOIN tabItem i ON i.name=l.parent
        LEFT JOIN `tabItem WooCommerce Server` modele
          ON modele.parent=i.variant_of AND modele.parenttype='Item' AND modele.parentfield='woocommerce_servers'
          AND modele.woocommerce_server=l.woocommerce_server AND modele.enabled=1
        WHERE l.parenttype='Item' AND l.parentfield='woocommerce_servers'
          AND l.woocommerce_server=%(serveur)s AND l.enabled=1 AND IFNULL(l.woocommerce_id,'')!=''
          AND i.disabled=0 AND i.has_variants=0
          AND (%(article)s IS NULL OR i.name=%(article)s OR i.variant_of=%(article)s)
        ORDER BY i.name
    """, {"serveur": serveur, "article": item_code}, as_dict=True)


def prix_en_vigueur(liste=None, codes=None, *, toutes_unites=False, jour=None):
    """Dernier prix de vente en vigueur par article et liste. Jamais de tarif nominatif."""
    if codes is not None and not codes:
        return []
    conditions = []
    params = {"jour": jour or today()}
    if liste:
        conditions.append("p.price_list = %(liste)s")
        params["liste"] = liste
    if codes is not None:
        conditions.append("p.item_code IN %(codes)s")
        params["codes"] = tuple(codes)
    if not toutes_unites:
        conditions.append("(IFNULL(p.uom, '') = '' OR p.uom = i.stock_uom)")
    lignes = frappe.db.sql("""
        SELECT p.item_code, p.price_list, p.price_list_rate, p.uom, i.stock_uom, i.item_group, i.item_name
        FROM `tabItem Price` p JOIN tabItem i ON i.name = p.item_code
        WHERE p.selling = 1 AND i.disabled = 0 AND IFNULL(p.customer, '') = '' AND IFNULL(p.supplier, '') = ''
          AND (p.valid_from IS NULL OR p.valid_from <= %(jour)s)
          AND (p.valid_upto IS NULL OR p.valid_upto >= %(jour)s)
          AND """ + (" AND ".join(conditions) or "1=1") + """
        ORDER BY p.valid_from, p.modified, p.name
    """, params, as_dict=True)
    return list({(p.price_list, p.item_code, p.uom or p.stock_uom): p for p in lignes}.values())


def prix(codes, liste):
    return {p.item_code: flt(p.price_list_rate) for p in prix_en_vigueur(liste, codes)}


def taux_tva(codes):
    """Comme marge_minimale.taux_tva_article, somme du premier modèle. Conserver un vrai taux zéro."""
    if not codes:
        return {}
    lignes = frappe.db.sql("""
        SELECT t.parent AS article, SUM(d.tax_rate) AS taux
        FROM `tabItem Tax` t JOIN `tabItem Tax Template Detail` d ON d.parent=t.item_tax_template
        WHERE t.parenttype='Item' AND t.parent IN %(codes)s
          AND t.name=(SELECT x.name FROM `tabItem Tax` x
                      WHERE x.parent=t.parent AND x.parenttype='Item' ORDER BY x.idx, x.name LIMIT 1)
        GROUP BY t.parent
    """, {"codes": tuple(codes)}, as_dict=True)
    return {l.article: flt(l.taux) for l in lignes}


def portee(mixte, apply_on, titre, groupes, codes):
    if not cint(mixte):
        return None
    if apply_on == "Item Group" and groupes:
        return "tous « %s » confondus" % " / ".join(groupes)
    if apply_on == "Item Code" and len(codes or []) > 1:
        return "%d articles de l'offre « %s » confondus" % (len(codes), titre or "remise")
    return None


def paliers(items, liste, *, site=False, commande=False, jour=None):
    """Règles actives sur code ou famille (ancêtres compris), de la liste ou sans liste.

    Sur le site une règle réservée à une catégorie de clients ne devient jamais publique.
    On conserve toutes les candidates d'un seuil pour choisir la meilleure APRÈS le filtre.
    """
    if not items:
        return {}
    regles = frappe.db.sql("""
        SELECT p.name, p.title, p.apply_on, p.min_qty, p.max_qty, p.rate_or_discount,
               p.discount_percentage, p.discount_amount, p.rate, p.mixed_conditions, p.valid_from, p.valid_upto,
               p.applicable_for, p.customer_group, p.territory, p.sales_partner, p.campaign, p.company,
               p.warehouse, p.currency, p.coupon_code_based, p.min_amt, p.max_amt, p.`condition`,
               p.apply_rule_on_other, p.is_cumulative
        FROM `tabPricing Rule` p
        WHERE p.disable=0 AND p.selling=1 AND p.price_or_product_discount='Price'
          AND (IFNULL(p.for_price_list, '') = '' OR p.for_price_list = %(liste)s)
          AND (p.valid_from IS NULL OR p.valid_from <= %(jour)s)
          AND (p.valid_upto IS NULL OR p.valid_upto >= %(jour)s)
          AND IFNULL(p.customer, '')='' AND (%(site)s=0 OR IFNULL(p.applicable_for, '')='')
          AND p.apply_on IN ('Item Code', 'Item Group')
          AND ((p.rate_or_discount='Discount Percentage' AND p.discount_percentage>0)
            OR (p.rate_or_discount='Discount Amount' AND p.discount_amount>0)
            OR (p.rate_or_discount='Rate' AND p.rate>0))
    """, {"liste": liste, "jour": jour or today(), "site": int(site)}, as_dict=True)
    if not regles:
        return {}
    noms = [r.name for r in regles]
    codes, groupes = defaultdict(set), defaultdict(set)
    for x in frappe.get_all("Pricing Rule Item Code", filters={"parent": ["in", noms]}, fields=["parent", "item_code"]):
        codes[x.parent].add(x.item_code)
    for x in frappe.get_all("Pricing Rule Item Group", filters={"parent": ["in", noms]}, fields=["parent", "item_group"]):
        groupes[x.parent].add(x.item_group)
    parents = dict(frappe.get_all("Item Group", fields=["name", "parent_item_group"], as_list=True))
    par_code, par_groupe = defaultdict(dict), defaultdict(dict)
    for r in regles:
        n = r.name
        texte = portee(r.mixed_conditions, r.apply_on, r.title, sorted(groupes[n]), codes[n])
        palier = dict(min_qty=flt(r.min_qty) or 1, max_qty=flt(r.max_qty) or None,
                      pct=flt(r.discount_percentage) if r.rate_or_discount == "Discount Percentage" else 0,
                      regle=n, mixte=int(bool(texte)), portee=texte)
        if commande:
            # Ne jamais donner accès à une remise réservée en remplaçant une autre règle.
            # Ces restrictions restent côté serveur. ERPNext valide la règle d'origine.
            palier["restrictions"] = {k: r.get(k) for k in (
                "applicable_for", "customer_group", "territory", "sales_partner", "campaign", "company",
                "warehouse", "currency", "condition", "apply_rule_on_other", "is_cumulative",
                "min_amt", "max_amt", "coupon_code_based") if r.get(k)}
            if r.mixed_conditions:
                palier["mixte"] = 1
        if palier["mixte"]:
            # La portée, indépendante du taux et du seuil, sert au cumul même quand un
            # article ne peut pas bénéficier de cette remise. Aucun palier caché à exposer.
            scope = (r.apply_on, sorted(groupes[n]), sorted(codes[n]))
            palier["cumul"] = sha256(repr(scope).encode()).hexdigest()[:20]
        if r.rate_or_discount == "Discount Amount":
            palier["montant"] = flt(r.discount_amount)
        if r.rate_or_discount == "Rate":
            palier["fixe"] = flt(r.rate)
        if site:
            palier.update(valid_from=r.valid_from, valid_upto=r.valid_upto)
        if r.apply_on == "Item Code":
            for c in codes[n]:
                par_code[c][n] = palier
        else:
            for g in groupes[n]:
                par_groupe[g][n] = palier
    resultat = {}
    for it in items:
        code, groupe = it.get("item_code"), it.get("item_group")
        candidats = dict(par_code[code])
        vus = set()
        while groupe and groupe not in vus:
            vus.add(groupe)
            candidats.update(par_groupe[groupe])
            groupe = parents.get(groupe)
        if candidats:
            resultat[code] = sorted(candidats.values(), key=lambda p: (p["min_qty"], -p["pct"], p["regle"]))
    return resultat
