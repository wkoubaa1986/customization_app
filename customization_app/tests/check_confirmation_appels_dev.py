"""Depuis frappe-bench/sites, après reload-doc du seul formulaire Config Portail RDV.

../env/bin/python ../apps/customization_app/customization_app/tests/check_confirmation_appels_dev.py
"""
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.utils import cint, now_datetime

from customization_app import collecte_position as G, confirmation_entretien as E
from customization_app import rappel_rdv as R, tableau_appels as T
from customization_app.patches import confirmation_appels_active

CASE = "confirmation_appels_active"


def verifier(noms, jour):
    # Trois clients fictifs, un pour chaque SMS du soir. Le premier a déjà un verdict.
    for delai, nom in enumerate(noms, 1):
        frappe.get_doc(dict(doctype="Customer", name=nom, customer_name=nom,
                            custom_liste_telephone=f"2000000{delai}")).db_insert()
        frappe.get_doc(dict(doctype=G.TACHE, name=nom, status="Open", custom_client=nom,
                            custom_type_dintervention="Entretien", custom_tournee_fixe=1,
                            starts_on=f"{jour + timedelta(days=delai)} 11:30:00",
                            confirmation_entretien="Ne répond pas" if delai == 1 else None)).db_insert()

    frappe.db.set_single_value(G.CONFIG, dict(confirmation_entretien_active=1, confirmation_premier_jours=3,
                               confirmation_second_jours=2, confirmation_appels_jours=1), update_modified=False)
    frappe.db.delete("Singles", {"doctype": G.CONFIG, "field": CASE})
    avant = E.liste_appels(E.reglages(), jour)
    ligne, = [l for l in avant if l["tache"] == noms[0]]
    confirmation_appels_active.execute()
    assert frappe.get_doc(G.CONFIG).get(CASE) == 1
    assert E.liste_appels(E.reglages(), jour) == avant == T.get_priorites()["entretiens"]
    avec = E.apercu()
    assert avec["appels"] == [l["tache"] for l in avant]
    sms = R.executer(envoyer=False)
    assert sms["simulation"] and not sms["echecs"]
    assert {l["tache"] for l in sms["envoyes"]} >= set(noms)
    assert {l["tache"] for l in avec["sms"] if l["tache"] in noms} == set(noms[1:])

    frappe.db.set_single_value(G.CONFIG, CASE, 0, update_modified=False)
    confirmation_appels_active.execute()
    assert frappe.get_doc(G.CONFIG).get(CASE) == 0
    assert E.liste_appels(E.reglages(), jour) == []
    assert T.get_priorites()["entretiens"] is None
    sans = E.apercu()
    assert sans == dict(avec, appels_actifs=False, appels=[])
    assert E.apercu(appels_actifs=1) == avec
    assert R.executer(envoyer=False) == sms
    try:
        E.noter_appel(noms[0], ligne["version"], "Confirmé")
    except frappe.ValidationError as exc:
        assert "Résultat d’appel indisponible" in str(exc)
    else:
        raise AssertionError("Verdict accepté alors que la liste est désactivée.")
    assert E.etats(noms)[noms[0]] == "Ne répond pas"
    assert not frappe.db.exists(G.DEMANDE, {"tache": ["in", noms]})


def main():
    if getattr(frappe.local, "initialised", False) or not __debug__:
        raise RuntimeError("Lancer dans un processus dédié avec assertions actives.")
    frappe.init(site="mysite.localhost")
    try:
        if not cint(frappe.conf.developer_mode) or frappe.conf.articles_session_id:
            raise RuntimeError("Réservé au DEV de référence.")
        frappe.connect()
        assert frappe.get_meta(G.CONFIG).get_field("confirmation_appels_jours").depends_on == CASE
        initial = frappe.db.get_singles_dict(G.CONFIG)
        noms = ["ESSAI-APPELS-" + frappe.generate_hash(length=12) for _ in range(3)]
        # Lundi dans 8 à 14 jours, pour éviter le décalage du dimanche et garantir les trois jours de préavis.
        moment = now_datetime()
        moment += timedelta(days=14 - moment.weekday())
        with (
            patch.object(E, "now_datetime", return_value=moment),
            patch.object(R, "nowdate", return_value=str(moment.date())),
            patch.object(T, "nowdate", return_value=str(moment.date())),
            patch.object(frappe.local.db, "commit", side_effect=AssertionError("Commit interdit")),
            patch.object(frappe, "enqueue", side_effect=AssertionError("Tâche interdite")),
            patch("requests.sessions.Session.send", side_effect=AssertionError("HTTP interdit")),
            patch("urllib.request.urlopen", side_effect=AssertionError("SMS interdit")),
        ):
            try:
                verifier(noms, moment.date())
            finally:
                frappe.db.rollback()
            assert frappe.db.get_singles_dict(G.CONFIG) == initial
            for doctype in ("Customer", G.TACHE):
                assert not frappe.db.exists(doctype, {"name": ["in", noms]})
        print("OK · Patch, liste, onglet, verdict, aperçu, SMS J−3/J−2/J−1 et annulation.")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
