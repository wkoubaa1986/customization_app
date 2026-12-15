"""Recette des n° 61 et 64, uniquement sur prodcopie.localhost restaurée à part.

Depuis frappe-bench/sites, sans -O, après installation du code et du schéma
sur cette copie, sans ordonnanceur ni autres utilisateurs sur la copie :

../env/bin/python ../apps/customization_app/customization_app/tests/check_report_acide_sel.py

Aucun commit. Vérification des instantanés initiaux après rollback.
"""
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import frappe

from customization_app import report_acide_sel as report
from customization_app.sessions_articles import plan, unites

SITE = "prodcopie.localhost"
SITES = Path("/workspace/development/frappe-bench/sites")

# Référence du DEV du 15/12, indépendante des consignes du report et de son aperçu.
UNITES_DEV = {
    "S-S25": {"Sac-25 Kg": 1, "Unité": 1},
    "A-C-S25": {"Sac-25 Kg": 1, "100 Gram": 1, "Pièce": 1},
    "A-C-1KG": {"Kg": 1, "100 Gram": Decimal("0.1"), "Pièce": Decimal("0.1")},
}
POIDS_SEO_DEV = {"S-S25": 25, "A-C-S25": 25, "A-C-1KG": 1}


def _instantanes(apres=False):
    return {code: unites.snapshot(code if apres else source, cible)
            for code, (source, _, cible, _) in report.CIBLES.items()}


def _verifier_stock(code, avant, apres, facteur):
    """Contrôle indépendant du plan, par entrepôt et par mouvement, y compris les stocks négatifs."""
    for dt in ("Bin", "Stock Ledger Entry"):
        lignes = avant["rows"][dt]
        nouvelles = apres["rows"][dt]
        assert lignes.keys() == nouvelles.keys(), (code, dt, "lignes perdues ou ajoutées")
        for nom, ligne in lignes.items():
            finale = nouvelles[nom]
            assert finale["item_code"] == code
            assert finale["stock_uom"] == report.CIBLES[code][2]
            for k in ("warehouse", "stock_value", "stock_value_difference"):
                assert finale.get(k) == ligne.get(k), (code, dt, nom, k)
            for k in ("actual_qty", "qty_after_transaction", "projected_qty", "reserved_qty", "ordered_qty"):
                if ligne.get(k) is not None:
                    assert Decimal(finale[k]) * facteur == Decimal(ligne[k]), (code, dt, nom, k)
            for k in ("valuation_rate", "incoming_rate", "outgoing_rate"):
                if ligne.get(k) is not None:
                    assert Decimal(finale[k]) == Decimal(ligne[k]) * facteur, (code, dt, nom, k)
    for groupe in ("rows", "headers"):
        for dt, lignes in avant[groupe].items():
            if dt in ("Item", unites.conversion.UOMS):
                continue
            assert lignes.keys() == apres[groupe][dt].keys(), (code, dt)
            for nom, ligne in lignes.items():
                finale = apres[groupe][dt][nom]
                for k in ("amount", "base_amount", "net_amount", "base_net_amount", "total", "grand_total",
                          "base_grand_total", "stock_value", "stock_value_difference"):
                    assert finale.get(k) == ligne.get(k), (code, dt, nom, k)
                if ligne.get("stock_qty") is not None:
                    assert Decimal(finale["stock_qty"]) * facteur == Decimal(ligne["stock_qty"]), (code, dt, nom)
    bins = avant["rows"]["Bin"].values()
    quantite = sum(Decimal(b["actual_qty"]) for b in bins)
    valeur = sum(Decimal(b["stock_value"]) for b in bins)
    print(f"{code} · {quantite} → {quantite / facteur} · valeur conservée {valeur} · "
          f"{len(bins)} entrepôts, {len(avant['rows']['Stock Ledger Entry'])} mouvements.", flush=True)


def _verifier_catalogue(code, apercu, avant, apres):
    source, ancienne, cible, facteur = report.CIBLES[code]
    assert avant["rows"]["Item"][source]["stock_uom"] == ancienne
    assert code == source or not frappe.db.exists("Item", source)
    fiche = apres["rows"]["Item"][code]
    assert fiche["stock_uom"] == cible and fiche["item_code"] == code
    poids = Decimal(str(fiche["custom_seo_weight"]))
    assert poids == POIDS_SEO_DEV[code], (code, "custom_seo_weight", poids, POIDS_SEO_DEV[code])
    for cle, valeur in report.FICHES[code].items():
        if isinstance(valeur, int):
            assert Decimal(str(fiche[cle])) == valeur, (code, cle)
        else:
            assert fiche[cle] == valeur, (code, cle)
    lignes = apres["rows"][unites.conversion.UOMS].values()
    facteurs = {u["uom"]: Decimal(u["conversion_factor"]) for u in lignes}
    assert len(facteurs) == len(lignes), (code, "Unité en double")
    assert facteurs == UNITES_DEV[code], (code, "Unités différentes du DEV", facteurs)
    assert facteurs[cible] == 1
    for ligne in apercu["unites_a_verifier_sans_retrait"].values():
        assert facteurs[ligne["unite"]] == Decimal(ligne["facteur"])
    tarifs = apres["rows"]["Item Price"]
    for liste, montant in report.PRIX.get(code, {}).items():
        assert any(p["price_list"] == liste and p["uom"] == cible and Decimal(p["price_list_rate"]) == Decimal(montant)
                   for p in tarifs.values()), (code, liste)
    for nom, prix in apercu["prix"].items():
        assert tarifs[nom]["price_list_rate"] == prix["apres"]
        if prix["apres_conversion"] == prix["apres"] and prix["uom_avant"] == ancienne:
            assert Decimal(prix["avant"]) * facteur == Decimal(tarifs[nom]["price_list_rate"])


def recette():
    if frappe.local.site != SITE or frappe.conf.get("articles_session_id"):
        raise RuntimeError("Réservé au site de recette indépendant prodcopie.localhost.")
    assert not frappe.db.exists("Comment", report.TEMOIN)
    assert not any(frappe.db.exists("Item", code) for code in (report.SAC, report.KILO))
    avant = _instantanes()
    empreinte = plan.digest(avant)
    try:
        ecritures = frappe.db.transaction_writes
        apercu = report.reporter()
        assert frappe.db.transaction_writes == ecritures, "Écriture pendant l’aperçu."
        assert not apercu["refus"], apercu["refus"]
        assert not apercu["applique"] and not apercu["deja_applique"]
        assert apercu["articles"].keys() == UNITES_DEV.keys()
        for code, article in apercu["articles"].items():
            assert not article["unites_a_retirer"], (code, "Retrait d’unité prévu")
            print(code, article["conversion"]["lignes"], article["conversion"]["alertes"], flush=True)
            print("Unités conservées à vérifier", list(article["unites_a_verifier_sans_retrait"].values()), flush=True)
        resultat = report.reporter(appliquer=1)
        assert resultat["applique"] and resultat["articles"] == apercu["articles"]
        assert frappe.db.exists("Comment", report.TEMOIN)
        apres = _instantanes(apres=True)
        for code, article in apercu["articles"].items():
            _verifier_catalogue(code, article, avant[code], apres[code])
        ecritures = frappe.db.transaction_writes
        relance = report.reporter(appliquer=1)
        assert relance["deja_applique"] and not relance["applique"]
        assert frappe.db.transaction_writes == ecritures, "Écriture à la relance."
        final = _instantanes(apres=True)
        assert plan.digest(final) == plan.digest(apres), "Le second passage a changé les données."
        for code, (_, _, _, facteur) in report.CIBLES.items():
            _verifier_stock(code, avant[code], final[code], facteur)
    finally:
        frappe.db.rollback()
        assert not frappe.db.exists("Comment", report.TEMOIN)
        assert not any(frappe.db.exists("Item", code) for code in (report.SAC, report.KILO))
        assert plan.digest(_instantanes()) == empreinte, "État initial non retrouvé après rollback."


def main():
    if not __debug__ or Path.cwd() != SITES or getattr(frappe.local, "initialised", False):
        raise RuntimeError("Lancer dans un processus neuf depuis frappe-bench/sites, sans -O.")
    if (SITES / SITE).resolve() != SITES / SITE or not (SITES / SITE / "site_config.json").is_file():
        raise RuntimeError("La copie de recette doit avoir son propre répertoire de site.")
    frappe.init(site=SITE, sites_path=str(SITES))
    try:
        if frappe.local.site != SITE or frappe.conf.get("articles_session_id"):
            raise RuntimeError("Site de recette incorrect.")
        frappe.connect()
        interdit = AssertionError("Appel externe interdit en recette.")
        with (
            patch.object(frappe.local.db, "commit", side_effect=AssertionError("Commit interdit en recette.")),
            patch.dict(frappe.local.flags, in_test=True, mute_emails=True),
            patch.object(frappe, "enqueue"),
            patch.object(frappe, "sendmail"),
            patch.object(frappe, "publish_realtime"),
            patch.object(frappe, "log_error") as erreurs,
            patch("frappe.model.document.Document.run_notifications"),
            patch("frappe.model.document.run_webhooks"),
            patch("frappe.utils.sentry.capture_exception"),
            patch("requests.sessions.Session.send", side_effect=interdit) as requetes,
            patch("httpx.Client.send", side_effect=interdit) as http,
            patch("httpx.AsyncClient.send", side_effect=interdit) as asynchrone,
        ):
            try:
                recette()
                assert not any(m.called for m in (requetes, http, asynchrone)), "Tentative HTTP en recette."
                assert not erreurs.called, "Un hook a tenté de journaliser une erreur en recette."
            finally:
                frappe.db.rollback()
    finally:
        frappe.destroy()
    print("OK · aperçu, report, tarifs, unités et poids SEO du DEV, relance sans écriture, "
          "stock et valeur. Rollback vérifié.")


if __name__ == "__main__":
    main()
