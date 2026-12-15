"""Recette n° 53 depuis frappe-bench/sites, ARTICLES_TEST_DB_ADMIN_FILE défini.

../env/bin/python ../apps/customization_app/customization_app/tests/check_unite_historique_melange_dev.py

Copie neuve du DEV, publication et annulation sur la même connexion sans commit.
La recette commune annule la transaction et nettoie sa seule copie, même sur échec.
"""
import json

import frappe

from customization_app.sessions_articles import plan, publication, service, unites
from customization_app.tests.check_unite_meme_session_dev import UNIT, publier, recette, valeurs

ARTICLE = "S-S25"
PRIX = {"35", "26.5", "25.5", "24.7", "15.561"}


def verifier(session, avant):
    rows = valeurs(avant)
    for dt in ("Bin", "Stock Ledger Entry", "Delivery Note Item", "Sales Invoice Item"):
        assert {r["stock_uom"] for r in rows[dt].values()} == {"Unité", "Pièce"}, dt
    assert PRIX <= {r["price_list_rate"] for r in rows["Item Price"].values()}
    historiques = {(dt, name) for dt, records in rows.items() for name, row in records.items()
                   if row.get("stock_uom") == "Unité"}
    unite = service.preparer_changement_unite(
        session, ARTICLE, UNIT, 1, "Le prix et la quantité portent déjà sur le sac de sel de 25 kg."
    )["changement_unite"]
    assert not unite["refus"], unite["refus"]
    assert unite["historique_equivalent"] == {"Unité": len(historiques)}
    assert all(r["avant"] == r["apres"] for r in unite["prix"])
    assert all(r["avant"] == r["apres"] and r["taux_avant"] == r["taux_apres"] for r in unite["stock"])
    revue = service.preparer_revue_articles(session)
    assert revue["revue"]["plan"] == unites.unit_plan([unite])["plan"]
    assert plan.digest(unites.snapshot(ARTICLE, UNIT)) == plan.digest(avant)

    publier(revue)
    apres = unites.snapshot(ARTICLE, UNIT)
    assert valeurs(apres, "headers") == valeurs(avant, "headers")
    resultat = valeurs(apres)
    assert any(r["uom"] == UNIT and r["conversion_factor"] == "1"
               for r in resultat[unites.conversion.UOMS].values())
    for dt, records in rows.items():
        assert records.keys() == resultat[dt].keys(), dt
        for name, row in records.items():
            courant = resultat[dt][name]
            # Au facteur 1, toutes les valeurs hors libellés, y compris les files de stock,
            # les cinq prix et les montants des documents, doivent rester identiques.
            for key, value in row.items():
                if key not in {"stock_uom", "uom", "sales_uom", "purchase_uom"}:
                    assert courant[key] == value, (dt, name, key)
            if row.get("stock_uom") in ("Unité", "Pièce"):
                assert courant["stock_uom"] == UNIT, (dt, name)
            if dt != unites.conversion.UOMS and row.get("uom"):
                expected = UNIT if row["uom"] in ("Pièce", row.get("stock_uom")) else row["uom"]
                assert courant["uom"] == expected, (dt, name)

    audit = json.loads(frappe.db.get_value(publication.RECEIPT, session, "result_json"))["audit"]
    assert {(p["dt"], p["name"]) for p in audit["unites"][0]["changements"]
            if (p["before"] or {}).get("stock_uom") == "Unité"} == historiques
    inverse = service.preparer_annulation_publication(session)
    assert not inverse["revue"]["obstacles"]
    assert inverse["revue"]["plan"]["unites"][0]["historique_equivalent"] == unite["historique_equivalent"]
    publier(inverse)
    retour = unites.snapshot(ARTICLE, UNIT)
    assert valeurs(retour) == rows, "Une unité d’origine ou une valeur métier n’a pas été rétablie."
    assert valeurs(retour, "headers") == valeurs(avant, "headers")
    return inverse["session"]


def main():
    recette(53, ARTICLE, "Pièce", verifier)
    print("OK · S-S25, historique en Unité et Pièce, prix et stock inchangés, publication et annulation. "
          "DEV rétabli et copie nettoyée.")


if __name__ == "__main__":
    main()
