"""Contrôles des Item Price, en tenant compte de leur portée et du coût par unité."""
from collections import defaultdict

from customization_app import marge_minimale as marge


def vendable(item):
    return item.get("is_sales_item") and not item.get("disabled") and not item.get("has_variants")


def couts_stock(items, reglage, bins):
    couts = {}
    for code, item in items.items():
        valorisation = item.get("valuation_rate") or 0
        if reglage.get("source_cout") == marge.SOURCE_MOYENNE:
            valorisation = marge.moyenne_ponderee(bins.get(code)) or valorisation
        achat = item.get("last_purchase_rate") or 0
        ordre = (achat, valorisation) if reglage.get("source_cout") == marge.SOURCE_ACHAT else (valorisation, achat)
        couts[code] = next((float(c) for c in ordre if c > 0), 0)
    return couts


def cout_article(item, composants, couts, facteurs):
    if item.get("is_stock_item"):
        return couts.get(item["name"], 0)
    total = 0
    for ligne in composants:
        code = ligne["item_code"]
        facteur = facteurs.get(code, {}).get(ligne["uom"], 0) if ligne.get("uom") else 1
        if not couts.get(code) or facteur <= 0 or ligne["qty"] <= 0:
            return 0
        total += couts[code] * facteur * float(ligne["qty"])
    return total


def _verifier_cout(item, p, facteur, cout, tva, reglage, devise, doublon, signaler):
    if not (vendable(item) and p.get("selling") and facteur > 0 and cout > 0 and devise and p.get("currency") == devise):
        return
    code, nom = item["name"], p["name"]
    prix = float(p["price_list_rate"])
    cout *= facteur
    applicable = (reglage.get("actif") and item.get("item_group") not in reglage.get("groupes_exclus", ())
                  and not (reglage.get("ignorer_prix_zero") and prix <= 0))
    plancher = marge.plancher_ht(cout, reglage["taux"], reglage["base"]) if applicable else cout
    # Sans TVA connue, seul un prix déjà inférieur au coût HT prouve la vente à perte.
    ht = prix / (1 + tva / 100) if tva is not None and tva >= 0 else None
    sous_cout = (ht if ht is not None else prix) < cout - marge.TOLERANCE
    if not sous_cout and (ht is None or ht >= plancher - marge.TOLERANCE):
        return
    proposition = "décision humaine"
    if applicable and tva in (7, 19) and not doublon:
        cible = marge.plancher_ttc(cout, 1 + tva / 100, reglage)
        if cible > prix and cible / (1 + tva / 100) >= plancher - marge.TOLERANCE:
            proposition = {"outil": "enregistrer_tarif", "arguments": {
                "session": "<session>", "nom": nom, "valeurs": {"price_list_rate": cible},
                "appliquer": 1, "modifie_le": str(p["modified"])}}
    montant = f"{ht:.3f} {devise} HT" if ht is not None else f"{prix:.3f} {devise} TTC"
    motif = f"au coût de {cout:.3f}" if sous_cout else f"au plancher de marge de {plancher:.3f}"
    signaler("prix", "prix_sous_cout" if sous_cout else "prix_sous_marge", "à corriger", [code],
             f"Le tarif {nom} ({p['price_list']}) à {montant} est inférieur {motif} {devise} HT par unité.", proposition)


def verifier(item, tarifs, facteurs, cout, tva, reglage, devise, jour, signaler):
    code = item["name"]
    listes, periodes = defaultdict(list), defaultdict(list)
    for p in tarifs:
        listes[p["price_list"]].append(p)
        # Clé de doublon d’Item Price : un tarif de lot, de tiers ou de conditionnement
        # peut légitimement partager les dates et l’unité du tarif général.
        cle = tuple(p.get(k) or "" for k in ("price_list", "uom", "valid_from", "valid_upto",
                                              "customer", "supplier", "batch_no", "packing_unit"))
        periodes[cle].append(p["name"])
    doublons = set()
    for noms in periodes.values():
        if len(noms) > 1:
            doublons.update(noms)
            signaler("prix", "prix_doublon", "à corriger", [code],
                     f"Les tarifs {', '.join(sorted(noms))} ont la même liste, unité, période et portée.")
    if vendable(item) and not any(not (p.get("customer") or p.get("supplier") or p.get("batch_no"))
                                  and (p.get("packing_unit") or 0) <= 1 for p in listes.get("Vente standard", [])):
        signaler("prix", "prix_vente_standard_absent", "à corriger", [code],
                 "L’article vendable actif n’a aucun tarif général dans Vente standard.")
    for liste, lignes in listes.items():
        for p in lignes:
            uom = p.get("uom") or item["stock_uom"]
            facteur = 1 if uom == item["stock_uom"] else facteurs.get(uom, 0)
            if facteur <= 0:
                signaler("prix", "prix_unite_sans_conversion", "à corriger", [code],
                         f"Le tarif {p['name']} utilise {uom} sans conversion positive sur la fiche.")
            fin, debut = str(p.get("valid_upto") or ""), str(p.get("valid_from") or "")
            if fin and fin < jour:
                if len(lignes) == 1:
                    signaler("prix", "prix_expire", "à corriger", [code],
                             f"Le seul tarif de {liste} ({p['name']}) a expiré le {fin}.")
            elif debut > jour:
                if len(lignes) == 1:
                    signaler("prix", "prix_futur", "à corriger", [code],
                             f"Le seul tarif de {liste} ({p['name']}) commence le {debut}.")
            else:
                _verifier_cout(item, p, facteur, cout, tva, reglage, devise, p["name"] in doublons, signaler)
