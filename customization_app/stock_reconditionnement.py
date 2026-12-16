"""Garde-fous sur une entrée de stock « Reconditionnement » (Repack).

Cas réel du 14/10/2026 (MAT-STE-2026-00171, créée par la page « Transformation d'articles ») :
l'osmoseur obtenu n'avait jamais été stocké (référence 0), la répartition l'a ignoré et a mis
les 1 218 DT consommés sur deux coudes Acc001-B (2 × 609,097) ; l'osmoseur est ressorti à 0.
Résultat : Acc001-B valorisé 5,416 au Hall contre 0,097 ailleurs, marge minimale faussée.

La répartition de l'outil est corrigée (`transformation_articles.repartir_valeur`) ; ce module
est le filet, à la validation de TOUTE écriture Repack, manuelle ou issue de l'outil :
  1. plusieurs produits finis sans taux manuel : refusé — ERPNext répartirait le coût au prorata
     des quantités, un coude vaudrait autant qu'un osmoseur ;
  2. un produit fini ressortant à 0 alors que de la valeur a été consommée : refusé ;
  3. un article obtenu à plus de FACTEUR_MAX fois sa référence (stock ou achat), pour au moins
     SEUIL_ABSOLU DT d'écart : refusé — c'est une erreur de saisie, pas un coût.
"""
from __future__ import annotations

from html import escape

import frappe
from frappe import _
from frappe.utils import flt, getdate

from customization_app.marge_minimale import moyenne_ponderee

FACTEUR_MAX = 3.0
#: écart (taux − valorisation) × qté minimal pour que la règle 3 joue : quelques millimes sur
#: un raccord bougent beaucoup en proportion sans fausser quoi que ce soit.
SEUIL_ABSOLU = 20.0


def stocks_par_article(codes):
    """Un seul relevé, y compris les stocks nuls ou négatifs pour l'affichage du disponible."""
    stocks = {}
    if codes:
        for b in frappe.db.sql("""
            SELECT item_code, warehouse, actual_qty, valuation_rate, stock_value
            FROM `tabBin` WHERE item_code IN %(codes)s
        """, {"codes": tuple(codes)}, as_dict=True):
            stocks.setdefault(b.item_code, {})[b.warehouse] = b
    return stocks


def _derniers_achats(codes):
    """Dernière ligne d'achat exploitable par article, en unité de stock, hors avoirs."""
    achats = {}
    if codes:
        for r in frappe.db.sql("""
            SELECT item_code, facture, posting_date, net_rate, conversion_factor FROM (
                SELECT d.item_code, f.name AS facture, f.posting_date, d.net_rate, d.conversion_factor,
                       ROW_NUMBER() OVER (PARTITION BY d.item_code
                           ORDER BY f.posting_date DESC, f.posting_time DESC, f.creation DESC, d.idx DESC) AS rang
                FROM `tabPurchase Invoice Item` d
                JOIN `tabPurchase Invoice` f ON f.name = d.parent
                WHERE d.item_code IN %(codes)s AND f.docstatus = 1 AND COALESCE(f.is_return, 0) = 0
                  AND d.net_rate > 0 AND d.conversion_factor > 0
            ) achats WHERE rang = 1
        """, {"codes": tuple(codes)}, as_dict=True):
            taux = flt(flt(r.net_rate) / flt(r.conversion_factor), 3)
            if taux > 0:
                date = getdate(r.posting_date).strftime("%d/%m/%Y")
                achats[r.item_code] = (taux, _("achat {0} du {1}").format(r.facture, date))
    return achats


def _prix_achat_standard(codes):
    prix = {}
    if codes:
        for r in frappe.db.sql("""
            SELECT p.item_code, p.price_list_rate
            FROM `tabItem Price` p JOIN `tabItem` i ON i.name = p.item_code
            WHERE p.item_code IN %(codes)s AND p.price_list = 'Achat standard'
              AND p.uom = i.stock_uom AND p.price_list_rate > 0
              AND (p.valid_from IS NULL OR p.valid_from <= CURRENT_DATE)
            ORDER BY p.valid_from DESC, p.creation DESC, p.name DESC
        """, {"codes": tuple(codes)}, as_dict=True):
            prix.setdefault(r.item_code, (flt(r.price_list_rate, 3), "Achat standard"))
    return prix


def _valo(paires, stocks=None):
    """(Article, entrepôt cible) → (taux, source). Une seule lecture par source nécessaire."""
    codes = {code for code, _entrepot in paires}
    if stocks is None:
        stocks = stocks_par_article(codes)
    moyennes = {code: flt(moyenne_ponderee(stocks.get(code, {}).values()), 3) for code in codes}
    refs = {}
    for code, entrepot in paires:
        b = stocks.get(code, {}).get(entrepot)
        taux = flt(b.valuation_rate, 3) if b and flt(b.actual_qty) > 0 else 0
        if taux > 0:
            refs[code, entrepot] = (taux, _("stock {0}").format(entrepot.rsplit(" - ", 1)[0]))
        elif moyennes[code] > 0:
            refs[code, entrepot] = (moyennes[code], _("moyenne"))
    sans_stock = {code for code, w in paires if (code, w) not in refs}
    achats = _derniers_achats(sans_stock)
    achats.update(_prix_achat_standard(sans_stock - achats.keys()))
    for code, w in paires:
        refs.setdefault((code, w), achats.get(code, (0.0, "")))
    return refs


def anomalies_repack(lignes: list, valo_actuelle=None, valeur_consommee=None) -> list:
    """Les anomalies d'une liste de lignes OBTENUES (entrepôt cible). Fonction pure.
    `lignes` : [{item_code, qty, basic_rate, is_finished_item, set_basic_rate_manually}] ;
    Taux et source par ligne (taux_ref, source_ref) ou ancien lecteur valo_actuelle(item_code).
    `valeur_consommee` : valeur totale des articles consommés (None = inconnue)."""
    out = []
    finis = [l for l in lignes if l.get("is_finished_item")]
    if len(finis) > 1 and any(not l.get("set_basic_rate_manually") for l in finis):
        out.append(_("{0} produits finis sans taux manuel ({1}) : ERPNext répartirait le coût consommé au "
                     "prorata des quantités, un raccord vaudrait autant qu'un appareil. Fixez le taux de "
                     "chaque ligne obtenue (ou passez par la page Transformation d'articles).")
                   .format(len(finis), ", ".join(l.get("item_code") or "?" for l in finis)))
    if valeur_consommee is not None and flt(valeur_consommee) > 0:
        for l in finis:
            if flt(l.get("basic_rate")) <= 0:
                out.append(_("{0} : produit obtenu valorisé 0 alors que {1} DT ont été consommés : la valeur "
                             "doit lui être affectée.").format(l.get("item_code"), round(flt(valeur_consommee), 3)))
    for l in lignes:
        taux = flt(l.get("basic_rate"))
        actuel = flt(valo_actuelle(l.get("item_code")) if valo_actuelle else l["taux_ref"])
        if actuel > 0 and taux > FACTEUR_MAX * actuel and (taux - actuel) * flt(l.get("qty") or 1) >= SEUIL_ABSOLU:
            out.append(_("{0} : taux de sortie {1} pour une référence de {2} ({3}, plus de {4} fois). "
                         "Vérifiez le produit fini et les taux.")
                       .format(l.get("item_code"), round(taux, 3), round(actuel, 3),
                               l.get("source_ref") or _("valorisation actuelle"), int(FACTEUR_MAX)))
    return out


def stock_entry_validate(doc, method=None) -> None:
    if (doc.get("purpose") or "") != "Repack":
        return
    items = doc.get("items") or []
    obtenus = [i for i in items if i.get("t_warehouse") and not i.get("s_warehouse")]
    paires = {(i.item_code, i.t_warehouse) for i in obtenus}
    # La page a déjà lu ces références côté serveur pour cette écriture (insert, save, submit).
    refs = (doc.get("flags") or {}).get("references_repack") or {}
    if not paires.issubset(refs):
        refs = _valo(paires)
    sorties = []
    for i in obtenus:
        taux, source = refs[i.item_code, i.t_warehouse]
        sorties.append({"item_code": i.item_code, "qty": i.qty, "basic_rate": i.basic_rate,
                        "taux_ref": taux, "source_ref": source, "is_finished_item": i.get("is_finished_item"),
                        "set_basic_rate_manually": i.get("set_basic_rate_manually")})
    consomme = sum(flt(i.basic_amount) or flt(i.basic_rate) * flt(i.qty)
                   for i in items if i.get("s_warehouse") and not i.get("t_warehouse"))
    anomalies = anomalies_repack(sorties, valeur_consommee=consomme)
    if anomalies:
        frappe.throw("<br>".join(escape(a) for a in anomalies), title=_("Reconditionnement à vérifier"))
