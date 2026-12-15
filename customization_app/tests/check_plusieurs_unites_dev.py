"""Recette n° 55 depuis frappe-bench/sites avec ARTICLES_TEST_DB_ADMIN_FILE.

../env/bin/python ../apps/customization_app/customization_app/tests/check_plusieurs_unites_dev.py

Session neuve et copie isolée. La source et le coordinateur partagent la
transaction annulée par recette(), qui nettoie uniquement sa propre copie.
"""
from decimal import Decimal
from time import perf_counter

import frappe

from customization_app.sessions_articles import plan, service, unites
from customization_app.tests.check_unite_meme_session_dev import UNIT, publier, recette, valeurs


def mesure(libelle, debut):
    print(f"{libelle} · {perf_counter() - debut:.2f} s", flush=True)


def cible_acide():
    # Après la publication de la fiche en kg, faire le trajet en sens inverse.
    # Aucune lecture de la session ou du reçu existants.
    if frappe.db.get_value("Item", "A-C", "stock_uom") == "100 Gram":
        return [("A-C", "Kg")]
    if frappe.db.get_value("Item", "A-C-1KG", "stock_uom") == "Kg":
        return [("A-C-1KG", "100 Gram")]
    raise ValueError("Aucune des deux fiches de départ de l’acide n’est disponible.")


def verifier(session, sel, acide):
    article, = acide["rows"]["Item"]
    cible_ac, facteur_ac = ("Kg", 10) if article == "A-C" else ("100 Gram", 0.1)
    assert sel["rows"]["Item"]["S-S25"]["stock_uom"] == "Pièce"
    avant = {article: acide, "S-S25": sel}
    debut = perf_counter()
    conversions = []
    for code, cible, facteur in ((article, cible_ac, facteur_ac), ("S-S25", UNIT, 1)):
        depart = perf_counter()
        unite = service.preparer_changement_unite(
            session, code, cible, facteur, "Recette de deux conversions dans une même copie."
        )["changement_unite"]
        mesure("Préparation " + code, depart)
        assert not unite["refus"], unite["refus"]
        facteur = Decimal(str(facteur))
        assert unite["stock"] and unite["prix"]
        assert all(Decimal(r["avant"]) == Decimal(r["apres"]) * facteur for r in unite["stock"])
        assert all(Decimal(r["avant"]) * facteur == Decimal(r["apres"]) for r in unite["prix"])
        conversions.append(unite)
    mesure("Préparation des deux unités hors création de la copie", debut)
    assert conversions[1]["historique_equivalent"]["Unité"] > 0
    depart = perf_counter()
    revue = service.preparer_revue_articles(session)
    mesure("Revue", depart)
    assert revue["revue"]["plan"] == unites.unit_plan(conversions)["plan"]
    assert revue["nombre_modifications"] == 2
    for unite in conversions:
        code = unite["article"]
        assert plan.digest(unites.snapshot(code, unite["nouvelle_unite"])) == plan.digest(avant[code])

    depart = perf_counter()
    duree = publier(revue)
    print(f"Publication des deux unités après validation · {duree:.2f} s", flush=True)
    mesure("Validation et publication des deux unités", depart)
    for unite in conversions:
        code, cible = unite["article"], unite["nouvelle_unite"]
        apres = unites.snapshot(code, cible)
        assert apres["rows"]["Item"][code]["stock_uom"] == cible
        for dt, records in valeurs(avant[code]).items():
            for name, row in records.items():
                current = apres["rows"][dt][name]
                if row.get("stock_uom"):
                    assert current["stock_uom"] == cible, (code, dt, name)
                for key in ("amount", "base_amount", "stock_value", "stock_value_difference"):
                    assert row.get(key) == current.get(key), (code, dt, key)
                if dt == "Item Price" and row.get("uom") == unite["ancienne_unite"]:
                    assert current["uom"] == cible
                    assert Decimal(current["price_list_rate"]) == Decimal(row["price_list_rate"]) * Decimal(unite["facteur"])
        for dt, records in valeurs(avant[code], "headers").items():
            for name, row in records.items():
                current = apres["headers"][dt][name]
                for key in row.keys() - {"total_qty"}:
                    assert current[key] == row[key], (code, dt, key)

    depart = perf_counter()
    inverse = service.preparer_annulation_publication(session)
    assert not inverse["revue"]["obstacles"]
    retour_par_code = {u["article"]: u for u in inverse["revue"]["plan"]["unites"]}
    assert set(retour_par_code) == set(avant)
    assert Decimal(retour_par_code[article]["facteur"]) * Decimal(str(facteur_ac)) == 1
    publier(inverse)
    mesure("Revue, validation et publication de l’annulation", depart)
    for unite in conversions:
        code = unite["article"]
        retour = unites.snapshot(code, unite["nouvelle_unite"])
        for groupe in ("rows", "headers"):
            assert valeurs(retour, groupe) == valeurs(avant[code], groupe), (code, groupe)
    return inverse["session"]


if __name__ == "__main__":
    debut = perf_counter()
    recette(55, "S-S25", "Pièce", verifier, autres=cible_acide)
    mesure("Recette complète avec copie et nettoyage", debut)
    print("OK · acide et S-S25 dans une copie, revue, publication et annulation. DEV rétabli et copie nettoyée.")
