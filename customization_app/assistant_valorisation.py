"""Lectures de valorisation, preuves et estimations de coût ; aucune écriture de stock."""
from __future__ import annotations

import frappe
from frappe.utils import flt, getdate, now_datetime

from customization_app import assistant_articles as R
from customization_app import assistant_catalogue as C


def _devise():
    return frappe.db.get_value("Company", R.CD.COMPANY, "default_currency")


def _entrepot(nom):
    if not nom:
        return None
    w = frappe.get_doc("Warehouse", nom)
    if w.company != R.CD.COMPANY or w.is_group:
        frappe.throw("Choisir un entrepôt feuille de " + R.CD.COMPANY + ".")
    return w.name


def _positions(code, entrepot=None):
    return frappe.db.sql("""select b.warehouse entrepot,b.actual_qty quantite,b.valuation_rate cout_unitaire,
        b.stock_value valeur_stock,b.modified modifie_le from tabBin b join tabWarehouse w on w.name=b.warehouse
        where b.item_code=%s and w.company=%s""" + (" and b.warehouse=%s" if entrepot else "") +
        " order by b.warehouse", [code, R.CD.COMPANY] + ([entrepot] if entrepot else []), as_dict=True)


def _reference_stock(positions, dernier, valeur_fiche, dernier_achat):
    """Même ordre de repli que le coût de la fiche, avec sa provenance explicite.

    Un coût de repli est une référence pour estimer une marge, pas une valeur
    ajoutée au stock. Un zéro sans coût positif exploitable reste signalé.
    """
    positives = [p for p in positions if flt(p.get("quantite")) > 0]
    if positives:
        qte = sum(flt(p.get("quantite")) for p in positives)
        valeur = sum(flt(p.get("quantite")) * flt(p.get("cout_unitaire")) for p in positives) / qte
        source = "stock_positif_pondere"
    elif dernier and flt(dernier.get("valuation_rate")):
        valeur, source = flt(dernier.get("valuation_rate")), "dernier_mouvement_stock"
    else:
        valeur, source = flt(valeur_fiche), "champ_valorisation_article"
    if valeur > 0:
        return {"montant_ht": valeur, "source": source, "repli": source != "stock_positif_pondere"}
    if flt(dernier_achat) > 0:
        return {"montant_ht": flt(dernier_achat), "source": "dernier_prix_achat", "repli": True}
    return {"montant_ht": None, "source": "cout_non_disponible", "repli": True}


def _dernier_mouvement(code, entrepot=None):
    filtres = {"item_code": code, "company": R.CD.COMPANY, "is_cancelled": 0}
    if entrepot:
        filtres["warehouse"] = entrepot
    rows = frappe.get_all("Stock Ledger Entry", filters=filtres,
                          fields=["name", "warehouse", "posting_date", "posting_time", "valuation_rate", "voucher_type", "voucher_no"],
                          order_by="posting_date desc, posting_time desc, creation desc, name desc", limit_page_length=1)
    return rows[0] if rows else None


def _cout_article(doc, entrepot=None):
    positions = _positions(doc.name, entrepot)
    dernier = _dernier_mouvement(doc.name, entrepot)
    ref = _reference_stock(positions, dernier, doc.valuation_rate, doc.last_purchase_rate)
    if ref["source"] == "dernier_mouvement_stock":
        ref["mouvement_source"] = dernier
    if ref["source"] in {"dernier_prix_achat", "champ_valorisation_article"}:
        ref["portee"] = "Fiche article ; ce repli n'est pas propre à l'entrepôt."
    return ref, positions


def _facteur_unite(doc, unite):
    if not unite or unite == doc.stock_uom:
        return 1.0
    return next((flt(u.conversion_factor) for u in doc.get("uoms") or [] if u.uom == unite and flt(u.conversion_factor) > 0), None)


def _cout_composants(lignes):
    incomplets = [l["code"] for l in lignes if l.get("cout_ligne_ht") is None]
    sous_total = sum(l["cout_ligne_ht"] for l in lignes if l.get("cout_ligne_ht") is not None)
    return {"montant_ht": None if incomplets else sous_total, "sous_total_connu_ht": sous_total,
            "composants_sans_cout": incomplets, "complet": not incomplets, "source": "somme_composants",
            "composants": lignes, "portee": "Estimation des composants pour un ensemble ; aucun stock supplémentaire du parent."}


def _ensemble(pb, entrepot):
    lignes = []
    for row in pb.items:
        doc = R._article(row.item_code)
        cout, _ = _cout_article(doc, entrepot)
        facteur = _facteur_unite(doc, row.uom)
        if frappe.db.exists("Product Bundle", {"new_item_code": doc.name}):
            cout = {"montant_ht": None, "source": "ensemble_imbrique_a_verifier"}
        montant = cout["montant_ht"]
        lignes.append({"code": doc.name, "nom": doc.item_name, "quantite": flt(row.qty), "unite": row.uom or doc.stock_uom,
                       "unite_stock": doc.stock_uom, "facteur_conversion": facteur, "cout_unitaire_stock_ht": montant,
                       "source_cout": cout["source"], "cout_ligne_ht": montant * flt(row.qty) * facteur
                       if montant is not None and facteur is not None else None})
    return dict(_cout_composants(lignes), actif=not bool(pb.disabled))


def _marge(prix_ttc, tva, cout_ht):
    if tva is None or cout_ht is None or prix_ttc <= 0:
        return None
    prix_ht = prix_ttc / (1 + tva / 100)
    marge = prix_ht - cout_ht
    return {"prix_vente_ht": prix_ht, "cout_ht": cout_ht, "marge_unitaire_ht": marge,
            "marge_sur_vente_pct": marge / prix_ht * 100,
            "formule": "(prix de vente HT - coût HT) / prix de vente HT × 100"}


def valorisation_article(code, entrepot=None):
    R._acces()
    from erpnext.stock.utils import get_valuation_method
    entrepot = _entrepot(entrepot)
    doc = R._article(code)
    ref, positions = _cout_article(doc, entrepot)
    quantite = sum(flt(p.quantite) for p in positions)
    valeur = sum(flt(p.valeur_stock) for p in positions)
    methode = get_valuation_method(code) if doc.is_stock_item else None
    explications = {
        "Moving Average": "Moyenne pondérée : ERPNext recalcule le coût moyen avec les entrées valorisées ; les sorties utilisent le coût de stock calculé par ERPNext.",
        "FIFO": "FIFO : ERPNext valorise les sorties à partir des couches de stock les plus anciennes disponibles.",
        "LIFO": "LIFO : ERPNext valorise les sorties à partir des couches de stock les plus récentes disponibles.",
    }
    alertes = []
    if any(flt(p.quantite) < 0 for p in positions):
        alertes.append("Stock négatif présent : consulter les mouvements. Le coût de référence pondère seulement les positions positives.")
    if any(flt(p.quantite) > 0 and flt(p.cout_unitaire) <= 0 for p in positions):
        alertes.append("Stock présent avec un taux nul ou négatif ; ne pas conclure que son coût économique est nul.")
    if any(abs(flt(p.valeur_stock) - flt(p.quantite) * flt(p.cout_unitaire)) > 0.01 for p in positions):
        alertes.append("Un écart existe entre la valeur stock enregistrée et quantité × taux ; vérifier le grand livre et les recalculs ERPNext.")
    ensemble = None
    pb_name = frappe.db.get_value("Product Bundle", {"new_item_code": code}, "name")
    if pb_name:
        ensemble = _ensemble(frappe.get_doc("Product Bundle", pb_name), entrepot)
        ref = {k: ensemble[k] for k in ("montant_ht", "source", "complet", "sous_total_connu_ht", "composants_sans_cout")}
        if not ensemble["complet"]:
            alertes.append("Coût d'ensemble incomplet : le sous-total connu n'est pas le coût total et aucune marge n'est calculée.")
    elif not doc.is_stock_item:
        alertes.append("Article non stocké : son éventuel coût de référence ne représente pas un actif en stock.")
    facteur_vente = _facteur_unite(doc, doc.sales_uom or doc.stock_uom)
    cout_vente = ref["montant_ht"] * facteur_vente if ref["montant_ht"] is not None and facteur_vente is not None else None
    tva = R._taux_tva(doc)
    prix, listes, devise = [], R._listes(), _devise()
    for nom, montant in R._prix(code).items():
        liste = listes[nom]
        prix.append({"liste_prix": nom, "prix": montant, "devise": liste["devise"], "vente": bool(liste["selling"]),
                     "unite": doc.sales_uom or doc.stock_uom,
                     "marge": _marge(montant, tva, cout_vente) if liste["selling"] and liste["devise"] == devise else None})
    return {"code": code, "nom": doc.item_name, "societe": R.CD.COMPANY, "devise": devise, "unite_stock": doc.stock_uom,
            "entrepot": entrepot, "lu_le": now_datetime(), "stock_suivi": bool(doc.is_stock_item),
            "methode": methode, "methode_source": ("Article" if doc.valuation_method else "Stock Settings") if doc.is_stock_item else None,
            "explication_methode": explications.get(methode, "Pas de valorisation de stock autonome pour cet article non stocké."),
            "quantite_stock": quantite, "valeur_stock_enregistree": valeur, "positions": positions,
            "cout_reference_ht": ref, "dernier_prix_achat_ht": flt(doc.last_purchase_rate) or None,
            "valeur_fiche_article": flt(doc.valuation_rate), "ensemble": ensemble, "prix_et_marges": prix,
            "taux_tva": tva, "alertes": alertes,
            "definitions": {"valeur_stock": "Somme des valeurs enregistrées dans Bin.stock_value sur le périmètre demandé.",
                            "cout_reference": "Coût utilisé pour estimer une marge ; sa source et ses replis sont indiqués séparément.",
                            "dernier_prix_achat": "Valeur mémorisée sur l'article, distincte de la valorisation moyenne du stock.",
                            "prix_de_vente": "Tarif commercial du site ; vente TTC, achat HT. La marge convertit la vente en HT et respecte l'unité.",
                            "ensemble": "Coût des composants × quantités et facteurs d'unité. Ne pas l'ajouter une seconde fois à la valeur du stock."}}


def historique_valorisation(code, entrepot=None, du=None, au=None, limite=30, debut=0):
    R._acces()
    R._article(code)
    entrepot = _entrepot(entrepot)
    limite, debut = C._page(limite, debut)
    filtres = {"item_code": code, "company": R.CD.COMPANY, "is_cancelled": 0}
    if entrepot:
        filtres["warehouse"] = entrepot
    dates = []
    if du:
        dates.append(["posting_date", ">=", str(getdate(du))])
    if au:
        dates.append(["posting_date", "<=", str(getdate(au))])
    if du and au and getdate(du) > getdate(au):
        frappe.throw("La date de début doit précéder la date de fin.")
    filtres_liste = [[k, "=", v] for k, v in filtres.items()] + dates
    total = frappe.db.count("Stock Ledger Entry", filters=filtres_liste)
    rows = frappe.get_all("Stock Ledger Entry", filters=filtres_liste,
                          fields=["name", "warehouse", "posting_date", "posting_time", "actual_qty", "qty_after_transaction",
                                  "incoming_rate", "outgoing_rate", "valuation_rate", "stock_value", "stock_value_difference",
                                  "voucher_type", "voucher_no"], order_by="posting_date desc, posting_time desc, creation desc, name desc",
                          limit_start=debut, limit_page_length=limite)
    return {"code": code, "societe": R.CD.COMPANY, "devise": _devise(), "total": total, "mouvements": rows,
            "debut_suivant": debut + len(rows) if debut + len(rows) < total else None,
            "lecture": {"actual_qty": "Variation de quantité du mouvement ; positive entrée, négative sortie.",
                        "incoming_rate": "Taux d'entrée du mouvement, distinct du taux de valorisation après mouvement.",
                        "valuation_rate": "Taux unitaire de valorisation après mouvement dans cet entrepôt.",
                        "stock_value": "Valeur du stock après mouvement dans cet entrepôt, pas le montant de la pièce.",
                        "stock_value_difference": "Variation de valeur produite par cette écriture ; une variation peut exister sans variation de quantité."},
            "portee": "Écritures non annulées du grand livre, dans leur état actuel après éventuels recalculs. Historique distinct du stock courant."}


def valorisation_stock(entrepot=None, groupe=None, texte=None, limite=50, debut=0):
    R._acces()
    entrepot = _entrepot(entrepot)
    limite, debut = C._page(limite, debut)
    conditions = ["w.company=%s", "(b.actual_qty<>0 or b.stock_value<>0)"]
    params = [R.CD.COMPANY]
    if entrepot:
        conditions.append("b.warehouse=%s")
        params.append(entrepot)
    if groupe:
        bornes = frappe.db.get_value("Item Group", groupe, ["lft", "rgt"])
        if not bornes:
            frappe.throw("Groupe inconnu.")
        conditions.append("g.lft>=%s and g.rgt<=%s")
        params.extend(bornes)
    if texte:
        sql, vals = C.A._mots(texte, ["i.name", "i.item_name", "i.brand"])
        conditions.append(sql)
        params.extend(vals)
    base = (" from tabBin b join tabWarehouse w on w.name=b.warehouse join tabItem i on i.name=b.item_code "
            "join `tabItem Group` g on g.name=i.item_group where " + " and ".join(conditions))
    total = frappe.db.sql("select count(*) positions, count(distinct i.name) articles, "
                          "coalesce(sum(b.stock_value),0) valeur_stock" + base, params, as_dict=True)[0]
    rows = frappe.db.sql("select i.name code,i.item_name nom,i.item_group groupe,i.stock_uom unite,i.disabled desactive,"
                         "i.is_stock_item stock_suivi,b.warehouse entrepot,b.actual_qty quantite,b.valuation_rate cout_unitaire,"
                         "b.stock_value valeur_stock" + base + " order by b.stock_value desc,i.name,b.warehouse limit %s offset %s",
                         params + [limite, debut], as_dict=True)
    return {"societe": R.CD.COMPANY, "devise": _devise(), "lu_le": now_datetime(), "total_valeur_stock": total.valeur_stock,
            "nombre_articles": total.articles, "nombre_positions": total.positions, "positions": rows,
            "debut_suivant": debut + len(rows) if debut + len(rows) < total.positions else None,
            "portee": "Total de toutes les positions filtrées, indépendant de la pagination. Articles désactivés et stocks négatifs inclus. Valeurs enregistrées du stock courant, sans ajouter la valeur théorique des bundles et sans rapprochement comptable."}


OUTILS = {
    "valorisation_article": ("Comprendre le coût d'un article : méthode ERPNext, valeur du stock et coût par entrepôt, provenance du coût, dernier achat, composants d'un ensemble et marges par liste.", {
        "code": C._s("Code exact de l'article ou ensemble"), "entrepot": C._s("Entrepôt feuille facultatif ; omis : toute la société")}, False, ["code"]),
    "historique_valorisation": ("Expliquer l'évolution de la valorisation avec les mouvements réels : quantité, taux d'entrée, coût après mouvement, variation de valeur et pièce source.", {
        "code": C._s("Code exact"), "entrepot": C._s("Entrepôt feuille facultatif"),
        "du": C._s("Début YYYY-MM-DD"), "au": C._s("Fin YYYY-MM-DD"), **C._PAGE}, False, ["code"]),
    "valorisation_stock": ("Valeur totale actuelle du stock de la société, par entrepôt ou famille, et détail paginé des articles. Inclut désactivés et stocks négatifs, sans compter deux fois les bundles.", {
        "entrepot": C._s("Entrepôt feuille facultatif"), "groupe": C._s("Famille avec ses sous-familles"),
        "texte": C._s("Mots du code, nom ou marque"), **C._PAGE}, False, []),
}

INSTRUCTIONS = """Valorisation : utiliser valorisation_article pour expliquer le coût et valorisation_stock pour le total du stock.
historique_valorisation donne les mouvements qui expliquent les variations et leurs pièces sources.
Distinguer systématiquement : valeur totale du stock, coût unitaire de valorisation, dernier achat, tarif d'achat et prix de vente.
Annoncer la méthode effective renvoyée (Moving Average = moyenne pondérée, FIFO = couches les plus anciennes), le périmètre,
la devise et la source du coût. Le coût historique ou le dernier achat est un repli d'estimation ; il ne crée pas de valeur en stock.
Pour un ensemble non stocké, expliquer la somme des composants et les conversions d'unité ; ne pas compter deux fois le stock.
Un composant sans coût rend le coût total incomplet : ne pas annoncer le sous-total connu comme coût total ni calculer une marge.
La marge_sur_vente_pct est (PV HT - coût HT) / PV HT, dite taux de marque ; ne pas la confondre avec le pourcentage sur coût d'achat.
Les montants affichés sur le site pour la vente sont TTC. Aucune marge fiable sans TVA, conversion d'unité ou coût connus.
Ne pas modifier les champs valuation_rate, les écritures de stock ni la méthode de valorisation : ces outils sont en lecture seule.
"""
