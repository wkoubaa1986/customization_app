"""Prime « Stock & achats » (Hedi, 08/12/2026) : règles pures, puis leur place dans rapport_prime."""
from __future__ import annotations

import unittest

import frappe

from customization_app import prime_stock_achats as PSA
from customization_app import rapport_prime as RP

SA = PSA.config(None)


class TestBlocs(unittest.TestCase):
    def test_chaque_condition_vaut_un_tiers(self):
        self.assertEqual(PSA.part_des_conditions([{"ok": True}, {"ok": True}, {"ok": True}]), 1.0)
        self.assertAlmostEqual(PSA.part_des_conditions([{"ok": True}, {"ok": False}, {"ok": True}]), 2 / 3)
        self.assertEqual(PSA.part_des_conditions([{"ok": False}] * 3), 0.0)
        self.assertEqual(PSA.part_des_conditions([]), 0.0)

    def test_mois_payes_depuis_le_depart(self):
        self.assertEqual(PSA.mois_comptes("2027-01-01", "2027-03-31", "2027-01-01"), 3)
        self.assertEqual(PSA.mois_comptes("2026-10-01", "2026-12-31", "2026-11-15"), 2)   # octobre avant le départ
        self.assertEqual(PSA.mois_comptes("2026-10-01", "2026-12-31", None), 3)

    def test_valeurs_de_depart(self):
        # ses montants : 60 DT / mois le stock, 40 DT / mois les achats ; conteneur 300 DT en 7 / 10 / 14 jours
        self.assertEqual((SA["bloc_stock"], SA["bloc_achats"], SA["conteneur_montant"]), (60.0, 40.0, 300.0))
        self.assertEqual(SA["delais_conteneur"], (7, 10, 14))
        self.assertEqual(SA["ecart_max"], 0.01)
        self.assertEqual(SA["verifications_min"], 0.9)


class TestConteneur(unittest.TestCase):
    def test_une_semaine_puis_trois_jours_puis_quatre(self):
        # sa règle : 300 DT dans la semaine ; 50 % s'il faut 3 jours de plus ; 20 % s'il en faut 4 de plus ; sinon zéro
        prime = lambda jours: PSA.prime_conteneur(300, "2027-03-01", f"2027-03-{1 + jours:02d}", (7, 10, 14))["prime"]
        self.assertEqual(prime(0), 300.0)
        self.assertEqual(prime(7), 300.0)
        self.assertEqual(prime(8), 150.0)
        self.assertEqual(prime(10), 150.0)
        self.assertEqual(prime(11), 60.0)
        self.assertEqual(prime(14), 60.0)
        self.assertEqual(prime(15), 0.0)

    def test_pas_encore_range_rien_de_paye(self):
        p = PSA.prime_conteneur(300, "2027-03-01", None, (7, 10, 14), "2027-03-09")
        self.assertEqual((p["prime"], p["termine"], p["jours"], p["part_delai"]), (0.0, False, 8, 0.5))
        self.assertIsNone(PSA.prime_conteneur(300, None, None, (7, 10, 14)))


class TestMesures(unittest.TestCase):
    def test_zones_couvertes(self):
        zones = ["Magasin - A1", "Magasin - A2", "Magasin - B1"]
        invs = [{"perimetre": "Magasin - A1 / Magasin - B1", "articles": None},
                {"perimetre": None, "articles": "X / Y"}]           # par articles : aucune zone entière
        self.assertEqual(PSA.zones_couvertes(zones, invs, " / "), {"Magasin - A1", "Magasin - B1"})
        # un inventaire de tout le Magasin couvre toutes les zones
        self.assertEqual(PSA.zones_couvertes(zones, [{"perimetre": "", "articles": ""}], " / "), set(zones))

    def test_rupture_seulement_si_l_article_est_demande(self):
        ouverture = {("A", "Mag"): 2.0, ("A", "Hall"): 0.0, ("B", "Mag"): 0.0, ("C", "Mag"): 0.0}
        soldes = [("2027-01-02", "A", "Mag", 0.0),            # A vendu jusqu'à zéro le 2
                  ("2027-01-04", "A", "Hall", 5.0)]           # le Hall en reçoit le 4
        sorties = {"A": ["2027-01-02"], "B": ["2026-12-20"], "C": ["2026-08-01"]}   # C : plus demandé depuis 5 mois
        r = PSA.ruptures_par_jour("2027-01-01", "2027-01-05", {"A", "B", "C"}, ouverture, soldes, sorties, 90)
        self.assertEqual(r["jours"], 5)
        self.assertEqual(r["par_article"], {"A": 2, "B": 5})   # A les 2 et 3 ; B tous les jours ; C jamais
        self.assertEqual(r["moyenne"], 1.4)
        self.assertEqual(r["derniers"], ["B"])

    def test_saisie_a_temps(self):
        f = PSA.saisies_a_temps([
            {"name": "F1", "bill_date": "2027-01-10", "posting_date": "2027-01-10", "creation": "2027-01-12 09:00:00", "fichiers": 1},
            {"name": "F2", "bill_date": "2027-01-10", "posting_date": "2027-01-10", "creation": "2027-01-13 09:00:00", "fichiers": 2},
            {"name": "F3", "bill_date": None, "posting_date": "2027-01-10", "creation": "2027-01-10 18:00:00", "fichiers": 0},
        ], 2)
        self.assertEqual([(x["jours"], x["ok"]) for x in f], [(2, True), (3, False), (0, False)])   # F3 : sans pièce

    def test_hausse_sur_le_dernier_prix_local(self):
        lignes = [
            {"item_code": "T33", "facture": "P1", "date": "2026-11-01", "prix": 5.0, "commentaires": 0},
            {"item_code": "T33", "facture": "P2", "date": "2027-01-05", "prix": 5.2, "commentaires": 0},    # +4 % : rien
            {"item_code": "T33", "facture": "P3", "date": "2027-02-05", "prix": 6.0, "commentaires": 0},    # +15 %
            {"item_code": "T33", "facture": "P4", "date": "2027-03-05", "prix": 7.0, "commentaires": 1},    # +16,7 % expliquée
            {"item_code": "UDF", "facture": "P4", "date": "2027-03-05", "prix": 9.0, "commentaires": 1},    # premier achat
        ]
        h = PSA.hausses_de_prix(lignes, "2027-01-01", 0.05)
        self.assertEqual([(x["facture"], x["hausse"], x["explique"]) for x in h], [("P3", 15.4, False), ("P4", 16.7, True)])

    def test_machines_en_renfort(self):
        machines = [{"commande": "SO-1", "bl": "BL1"}, {"commande": "SO-2", "bl": "BL2"}, {"commande": None, "bl": "BL3"}]
        aides = {"SO-1": {"HEDI"}, "SO-2": {"AUTRE"}}
        self.assertEqual([m["bl"] for m in PSA.machines_en_renfort(machines, aides, "HEDI")], ["BL1"])

    def test_nombres_en_francais(self):
        self.assertEqual(PSA.nombre(632006.4), "632 006")
        self.assertEqual(PSA.nombre(21.66, 1), "21,7")
        self.assertEqual(PSA.pourcent(0.015), "1,5 %")


class TestDansLaPrime(unittest.TestCase):
    def test_la_synthese_compte_les_blocs_a_part(self):
        taches = [
            {"type": PSA.LIGNE_BLOC_STOCK, "trimestre": "Q1", "prime": 120.0, "part": 0.0, "client": None, "date_tache": "2027-03-31"},
            {"type": PSA.LIGNE_BLOC_ACHATS, "trimestre": "Q1", "prime": 120.0, "part": 0.0, "client": None, "date_tache": "2027-03-31"},
            {"type": PSA.LIGNE_CONTENEUR, "trimestre": "Q2", "prime": 150.0, "part": 0.0, "client": None, "date_tache": "2027-04-12"},
            {"type": PSA.LIGNE_CONTENEUR, "trimestre": None, "prime": 0.0, "part": 0.0, "client": None, "date_tache": "2027-06-01"},
        ]
        s = RP._synthese([], [], "Q2", taches)
        q1, q2 = s["trimestres"][0], s["trimestres"][1]
        self.assertEqual((q1["calcule_objectifs"], q1["calcule_mo"], q1["taches"]), (240.0, 0.0, 0))
        self.assertEqual(q2["calcule_objectifs"], 150.0)
        self.assertEqual((s["total_objectifs"], s["total_mo"], s["total_calcule"]), (390.0, 0.0, 390.0))
        # ni dans la carte « Interventions », ni dans les groupes de clients
        self.assertEqual(RP.interventions_par_mois(taches), [])
        self.assertEqual(RP.cout_par_groupe([], taches, {}), {})
        cout = RP.cout_employe([], taches, s, RP.MODE_STOCK_ACHATS)
        self.assertEqual((cout["prime_objectifs"], cout["total"], cout["base_libelle"]), (390.0, 390.0, "objectifs stock & achats"))

    def test_le_mode_donne_acces_a_sa_prime(self):
        self.assertIn(RP.MODE_STOCK_ACHATS, RP.MODES)
        self.assertTrue(RP.a_une_prime("E1", {"E1": RP.MODE_STOCK_ACHATS}))
        self.assertFalse(RP.compte_ventes(RP.MODE_STOCK_ACHATS))
        self.assertFalse(RP.compte_main_oeuvre(RP.MODE_STOCK_ACHATS))


@unittest.skipUnless(getattr(frappe.local, "site", None), "sur le site seulement")
class TestSurLeSite(unittest.TestCase):
    def test_reglages_poses_et_options(self):
        self.assertIn(PSA.MODE, frappe.get_meta("Config Prime Employe").get_field("mode").options.split("\n"))
        self.assertIn(RP.ROLE_RENFORT, frappe.get_meta("Config Prime Construction").get_field("role").options.split("\n"))
        self.assertTrue(frappe.db.table_exists(PSA.DOCTYPE_CONTENEUR))
        sa = PSA.config(frappe.get_doc("Config Prime"))
        self.assertEqual(sa["delais_conteneur"], (7, 10, 14))

    def test_lignes_d_un_trimestre(self):
        emp = frappe._dict(name="EMP-INEXISTANT", employee_name="Personne", user_id=None)
        sa = {**PSA.config(None), "depuis": "2026-10-01",
              "conteneurs": [{"employee": "EMP-INEXISTANT", "arrivee": "2026-10-02", "range_le": "2026-10-12",
                              "montant": 300.0, "facture": None, "remarque": None, "name": "x"}]}
        ls = PSA.lignes(emp, 2026, "2026-01-01", "2026-12-31", sa, "2026-12-08")
        blocs = [l for l in ls if l["type"] in (PSA.LIGNE_BLOC_STOCK, PSA.LIGNE_BLOC_ACHATS)]
        self.assertEqual([(b["type"], b["trimestre"], b["plein"]) for b in blocs],
                         [(PSA.LIGNE_BLOC_STOCK, "Q4", 180.0), (PSA.LIGNE_BLOC_ACHATS, "Q4", 120.0)])
        self.assertTrue(all(len(b["conditions"]) == 3 and b["en_cours"] for b in blocs))
        conteneur = [l for l in ls if l["type"] == PSA.LIGNE_CONTENEUR][0]
        self.assertEqual((conteneur["jours"], conteneur["prime"], conteneur["trimestre"], conteneur["part_delai"]),
                         (10, 150.0, "Q4", 0.5))
        self.assertEqual(conteneur["part"], 0.0)            # la base « main-d'œuvre » de la ligne, lue par cout_employe

    def test_mouvement_gere(self):
        mv = PSA.mouvement_gere("2026-01-01", "2026-12-31")
        self.assertAlmostEqual(mv["total"], mv["hall"] + mv["aramex"], places=2)
        self.assertEqual(len(mv["mois"]), len({m["mois"] for m in mv["mois"]}))
