"""Prime « Stock & achats » (Hedi, 08/12/2026) : règles pures, puis leur place dans rapport_prime."""
from __future__ import annotations

import unittest
from unittest.mock import patch
import json

import frappe

from customization_app import prime_stock_achats as PSA
from customization_app import inventaires_comptage as IC
from customization_app import precision_stock as precision
from customization_app import rapport_prime as RP

SA = PSA.config(None)


class TestDeltaInventaires(unittest.TestCase):
    def test_scenarios_precision_et_plancher(self):
        paliers = [(1, 300), (2, 200), (4, 100)]
        for surplus, manque, bonus, deduction, annuelle in [
            (0, 0, 300, 0, 1500), (1000, 0, 300, 0, 1500), (0, 1000, 300, 10, 1490),
            (1000, 1000, 200, 10, 1390), (2000, 2000, 100, 20, 1280),
            (2000.001, 2000, 0, 20, 1180), (0, 150000, 0, 1200, 0),
        ]:
            with self.subTest(surplus=surplus, manque=manque):
                r = precision.calcul(paliers, 100000, 1200, surplus, manque)
                self.assertEqual((r["bonus"], r["deduction"], 1200 + r["montant"]), (bonus, deduction, annuelle))
        self.assertIsNone(precision.calcul(paliers, 100000, 1200, None, None)["montant"])
        self.assertIsNone(precision.calcul(paliers, 0, 1200, 0, 0)["montant"])

    def test_ecart_physique_concordant_au_cout_avant(self):
        ligne = frappe._dict(zones="A", comptes='{"A": 8}', qte_comptee=8, qte_systeme=10,
                             piece_article="R1", qty=8, current_qty=10, current_valuation_rate=25)
        self.assertEqual(precision.valeur_physique(ligne), -50)
        self.assertEqual(precision.valeur_physique(frappe._dict(dict(ligne, qty=10, current_qty=10,
                             qte_comptee=10, comptes='{"A": 10}'))), 0)
        for mod in ({"current_qty": 9}, {"current_valuation_rate": 0}, {"qte_systeme": -1},
                    {"zones":"A / B"}, {"piece_article": None}, {"comptes":'{"A": 7}'}):
            self.assertIsNone(precision.valeur_physique(frappe._dict(dict(ligne, **mod))))

    def test_estimation_avant_et_apres_ecriture(self):
        debut, fin = "2026-01-01", "2026-12-09"
        historique = {"INV-1": {"hausse": 120, "baisse": 20}}
        ligne = frappe._dict(entrepot="Hall", item_code="A", compte=1, corrige_depuis=0, ecart=-2, taux=15,
                             comptes=json.dumps({"Zone 1": 4, "Zone 2": 1}))
        inachevee = frappe._dict(dict(ligne, item_code="B", comptes=json.dumps({"Zone 1": 4})))
        sans_taux = frappe._dict(dict(ligne, taux=0))
        obsolete = frappe._dict(dict(ligne, corrige_depuis=1))
        with patch.object(IC, "nowdate", return_value=fin), patch.object(IC, "variations", return_value=historique), \
                patch.object(frappe.db, "count", return_value=1), \
                patch.object(IC.inventaire, "_zones_par_article", return_value={c: ["Zone 1", "Zone 2"] for c in "AB"}), \
                patch.object(frappe.db, "sql", side_effect=[[(1,)], [ligne, inachevee, sans_taux, obsolete], [(2,)], []]):
            avant = IC.estimation_annuelle("Hedi", "user", debut, fin, ("Magasin", "Hall"), {})
            apres = IC.estimation_annuelle("Hedi", "user", debut, fin, ("Magasin", "Hall"),
                                           {"INV-2": {"hausse": 0, "baisse": 30}})
        self.assertEqual((avant["comptabilise"], avant["provisoire"], avant["estime"]), (100, -30, 70))
        self.assertEqual((avant["articles_recomptes"], avant["articles_en_attente"]), (1, 3))
        self.assertEqual((apres["comptabilise"], apres["provisoire"], apres["estime"]), (70, 0, 70))

    def test_annee_sans_inventaire_et_inventaire_sans_ecart(self):
        with patch.object(IC, "nowdate", return_value="2026-12-09"), \
                patch.object(IC, "variations", return_value={}), \
                patch.object(frappe.db, "sql", side_effect=[[(0,)], [(1,)]]):
            args = ("Hedi", "user", "2025-01-01", "2025-12-31", ("Magasin", "Hall"), {})
            self.assertIsNone(IC.estimation_annuelle(*args)["estime"])
            self.assertEqual(IC.estimation_annuelle(*args)["estime"], 0)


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
    def test_bl_au_cout_de_sortie_par_tranches_pour_affectation_en_vigueur(self):
        employee = "H"
        tranches = [(0, 175000, .20), (175000, 350000, .25), (350000, None, .30)]
        cfg = {"modes": {employee: PSA.MODE}, "mode_paliers": RP.MODE_TOTAL,
               "paliers": {employee: {2026: tranches}}, "volumes_bl": {employee: {2026: True}}}
        volume = {"bl_au_cout_sortie": True, "sorties": 489002.716, "retours": 1339.342, "total": 487663.374}
        with patch.object(PSA, "volume_bl_sortis", return_value=volume), patch.object(PSA, "mouvement_gere") as ventes:
            self.assertIsNone(RP._annuelle(employee, 2025, [], cfg))
            for annee in (2026, 2027):
                a = RP._annuelle(employee, annee, [], cfg)
                self.assertEqual((a["total_ht"], a["montant"], a["mode"]), (487663.374, 1200.490, RP.MODE_TRANCHE))
                self.assertEqual([t["montant"] for t in a["tranches"]], [350, 437.5, 412.99])
            ventes.assert_not_called()
            cfg["volumes_bl"][employee][2027] = False
            RP._mouvement_stock(cfg, employee, 2027)
            ventes.assert_called_once()

    def test_bareme_stock_seuils_inclus_avant_arrondi(self):
        grille = [(1, 300), (2, 200), (4, 100)]
        for ecart, montant in [(None, None), (0, 300), (10, 300), (10.001, 200),
                                (20, 200), (20.001, 100), (40, 100), (40.001, 0)]:
            with self.subTest(ecart=ecart):
                self.assertEqual(PSA.appliquer_bareme_ecarts(grille, ecart, 1000)["montant"], montant)
        self.assertIsNone(PSA.appliquer_bareme_ecarts(grille, 0, 0)["montant"])

    def test_manque_physique_par_article_et_depot(self):
        def fiche(lignes):
            return frappe._dict(feuille=json.dumps({"emplacements_complets": True, "lignes": [
                {"entrepot": depot, "code": code, "ecart": ecart, "taux": 5} for depot, code, ecart in lignes]}))

        fiches = [fiche([("M", "A", -9), ("M", "B", -2)]),
                  fiche([("M", "A", -3), ("M", "A", 3), ("H", "A", -1), ("Défectueux", "F", -10)])]
        with patch.object(PSA, "_entrepots", return_value=("M", "H")), patch.object(frappe.db, "table_exists", return_value=True), patch.object(frappe, "get_all", return_value=fiches):
            self.assertEqual(PSA.manques_physiques_valides("Hedi", 2026, "2026-12-09"), 15)
            fiches.clear()
            self.assertIsNone(PSA.manques_physiques_valides("Hedi", 2026, "2026-12-09"))

    def test_prime_stock_seule_et_avec_mouvement(self):
        regle = {"indicateur": "Corrections à la baisse", "paliers": [(4, 100)]}
        config = {"modes": {"H": PSA.MODE}, "stock_achats": {"paliers_ecarts": {"H": {2026: regle}}}}
        mesures = {"baisse":33.1, "base":1000, "bl":600, "restant":400, "au":"2026-12-09"}
        mouvement = {"total":2000, "hall":2000, "aramex":0, "regles":{"hall":True, "aramex":False}}
        with patch.object(PSA, "indicateurs_stock_annuels", return_value=mesures), patch.object(PSA, "mouvement_gere", return_value=mouvement):
            self.assertIsNone(RP._annuelle("H", 2025, [], config))
            self.assertIsNone(RP._annuelle("Autre", 2026, [], config))
            annuelle = RP._annuelle("H", 2026, [], config)
            self.assertEqual((annuelle["montant"], annuelle["echeancier"][0]["montant"]), (100, 100))
            config["paliers"] = {"H": {2026: [(0, 0, 2)]}}
            annuelle = RP._annuelle("H", 2026, [], config)
            self.assertEqual((annuelle["montant_tranches"], annuelle["montant"]), (40, 140))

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

    def test_rupture_hors_articles_qui_tournent_peu(self):
        # sa décision du 10/12/2026 : un article sorti moins de `rotation_min` fois dans la fenêtre ne compte pas
        ouverture = {("A", "Mag"): 0.0, ("B", "Mag"): 0.0}
        sorties = {"A": ["2026-12-01", "2026-12-10", "2026-12-20", "2026-12-28"], "B": ["2026-12-15"]}
        r = PSA.ruptures_par_jour("2027-01-01", "2027-01-03", {"A", "B"}, ouverture, [], sorties, 90, rotation_min=4)
        self.assertEqual(r["par_article"], {"A": 3})
        self.assertEqual(PSA.ruptures_par_jour("2027-01-01", "2027-01-03", {"A", "B"}, ouverture, [], sorties, 90)["par_article"],
                         {"A": 3, "B": 3})

    def test_48_heures_sans_compter_le_dimanche(self):
        self.assertEqual(str(PSA.echeance_hors_dimanche("2027-01-08", 2)), "2027-01-11")   # vendredi → lundi
        self.assertEqual(str(PSA.echeance_hors_dimanche("2027-01-09", 2)), "2027-01-12")   # samedi → mardi
        self.assertEqual(str(PSA.echeance_hors_dimanche("2027-01-10", 2)), "2027-01-12")   # dimanche → mardi
        f = PSA.saisies_a_temps([
            {"name": "F1", "bill_date": "2027-01-08", "posting_date": "2027-01-08", "creation": "2027-01-11 17:00:00", "fichiers": 1},
            {"name": "F2", "bill_date": "2027-01-08", "posting_date": "2027-01-08", "creation": "2027-01-12 08:00:00", "fichiers": 1},
        ], 2)
        self.assertEqual([x["ok"] for x in f], [True, False])

    def test_heures_ouvrees(self):
        # du lundi au samedi, 8 h 30 – 18 h 30 ; le 04/01/2027 est un lundi
        self.assertEqual(PSA.heures_ouvrees("2027-01-04 17:30:00", "2027-01-05 09:30:00"), 2.0)
        self.assertEqual(PSA.heures_ouvrees("2027-01-09 18:00:00", "2027-01-11 09:00:00"), 1.0)     # dimanche sauté
        self.assertEqual(PSA.heures_ouvrees("2027-01-04 07:00:00", "2027-01-04 08:00:00"), 0.0)
        self.assertEqual(str(PSA.plus_heures_ouvrees("2027-01-04 17:30:00", 2)), "2027-01-05 09:30:00")
        self.assertEqual(str(PSA.plus_heures_ouvrees("2027-01-09 18:00:00", 2)), "2027-01-11 10:00:00")
        self.assertEqual(str(PSA.plus_heures_ouvrees("2027-01-04 20:00:00", 2)), "2027-01-05 10:30:00")

    def test_etat_d_un_bl(self):
        e = PSA.etat_bl("2027-01-04 10:00:00", "2027-01-04 11:30:00", None, 2, "2027-01-05 18:00:00")
        self.assertEqual((e["a_temps"], e["attend"], e["bloque"]), (True, False, False))
        e = PSA.etat_bl("2027-01-04 10:00:00", "2027-01-04 13:00:00", None, 2, "2027-01-05 18:00:00")
        self.assertEqual((e["a_temps"], e["retard"]), (False, 1.0))
        # la tâche de la commande commence plus tard : il suffit d'approuver avant
        e = PSA.etat_bl("2027-01-04 10:00:00", "2027-01-05 17:00:00", "2027-01-06 09:00:00", 2, "2027-01-06 18:00:00")
        self.assertTrue(e["a_temps"])
        # toujours en attente : 11 heures ouvrées après l'échéance → bloqué
        e = PSA.etat_bl("2027-01-04 10:00:00", None, None, 2, "2027-01-05 13:00:00")
        self.assertEqual((e["attend"], e["echu"], e["retard"], e["bloque"]), (True, True, 11.0, True))
        v = PSA.verification_a_temps("2027-01-04 16:00:00", "2027-01-05 15:00:00", "2027-01-06 12:00:00")
        self.assertTrue(v["a_temps"])
        self.assertFalse(PSA.verification_a_temps("2027-01-04 16:00:00", "2027-01-05 17:00:00", "2027-01-06 12:00:00")["a_temps"])

    def test_conditions_des_factures(self):
        factures = [{"name": f"F{i}", "supplier": "S", "bill_date": "2027-01-04", "posting_date": "2027-01-04",
                     "creation": "2027-01-05 10:00:00", "fichiers": 1} for i in range(9)]
        factures.append({"name": "F9", "supplier": "S", "bill_date": "2027-01-04", "posting_date": "2027-01-04",
                         "creation": "2027-01-05 10:00:00", "fichiers": 0})
        with patch.object(PSA, "_factures_locales", return_value=factures):
            c = PSA.conditions_factures("2027-01-01", "2027-01-31", SA)
        self.assertEqual((len(c), c[0]["cle"], c[0]["ok"]), (1, "saisies", True))            # 9 / 10 = 90 %
        self.assertEqual([x["name"] for x in c[0]["detail"]["en_retard"]], ["F9"])
        with patch.object(PSA, "_factures_locales", return_value=factures[8:]):
            self.assertFalse(PSA.conditions_factures("2027-01-01", "2027-01-31", SA)[0]["ok"])   # 1 / 2
        with patch.object(PSA, "_factures_locales", return_value=[]):
            c = PSA.conditions_factures("2027-01-01", "2027-01-31", SA)
        self.assertEqual((c[0]["ok"], c[0]["mesure"]), (True, "aucune facture datée du mois"))

    def test_conditions_des_bl(self):
        d = frappe._dict
        bls = [
            d(name="BL1", docstatus=1, workflow_state="Approved", verification=None, sorti_par="hedi@x",
              sorti_le="2027-01-04 11:00:00", demande="2027-01-04 10:00:00", tache=None, verifie_le=None),
            d(name="BL2", docstatus=1, workflow_state="Approved", verification=None, sorti_par="hedi@x",
              sorti_le="2027-01-04 14:00:00", demande="2027-01-04 10:00:00", tache=None, verifie_le=None),
            d(name="BL3", docstatus=0, workflow_state=PSA.EN_ATTENTE, verification=None, sorti_par=None,
              sorti_le=None, demande="2027-01-04 08:00:00", tache=None, verifie_le=None),          # bloqué
            d(name="BL4", docstatus=0, workflow_state=PSA.EN_ATTENTE, verification=None, sorti_par=None,
              sorti_le=None, demande="2027-01-05 17:00:00", tache=None, verifie_le=None),          # pas encore échu
            d(name="BL5", docstatus=1, workflow_state="Approved", verification="Conforme", sorti_par="autre@x",
              sorti_le="2027-01-04 09:00:00", demande="2027-01-04 08:50:00", tache=None, verifie_le="2027-01-04 12:00:00"),
            d(name="BL6", docstatus=1, workflow_state="Approved", verification=None, sorti_par="direction@x",
              sorti_le="2027-01-04 09:00:00", demande="2027-01-04 08:50:00", tache=None, verifie_le=None),  # un autre principal
        ]
        emp = d(name="E1", user_id="hedi@x")
        with patch.object(PSA, "_bls_en_attente", return_value=bls):
            c = {x["cle"]: x for x in PSA.conditions_bl(emp, "2027-01-01", "2027-01-31", SA, "2027-01-05 18:00:00")}
        self.assertEqual(list(c), ["bl_delai", "bl_bloques", "bl_verifs"])
        self.assertFalse(c["bl_delai"]["ok"])                                                   # 1 / 3 à temps
        self.assertEqual([x["name"] for x in c["bl_delai"]["detail"]["en_retard"]], ["BL2", "BL3"])
        self.assertEqual(([x["name"] for x in c["bl_bloques"]["detail"]["bloques"]], c["bl_bloques"]["ok"]), (["BL3"], True))
        self.assertTrue(c["bl_verifs"]["ok"])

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
        self.assertEqual([len(b["conditions"]) for b in blocs], [3, 2])      # achats : ruptures et prix (10/12/2026)
        self.assertTrue(all(b["en_cours"] for b in blocs))
        # sans date de départ, ni factures saisies ni validation des BL
        self.assertFalse([l for l in ls if l["type"] in (PSA.LIGNE_BLOC_FACTURES, PSA.LIGNE_BLOC_BL)])
        conteneur = [l for l in ls if l["type"] == PSA.LIGNE_CONTENEUR][0]
        self.assertEqual((conteneur["jours"], conteneur["prime"], conteneur["trimestre"], conteneur["part_delai"]),
                         (10, 150.0, "Q4", 0.5))
        self.assertEqual(conteneur["part"], 0.0)            # la base « main-d'œuvre » de la ligne, lue par cout_employe

    def test_factures_et_bl_chaque_mois(self):
        emp = frappe._dict(name="EMP-INEXISTANT", employee_name="Personne", user_id=None)
        sa = {**PSA.config(None), "depuis_factures_bl": "2026-11-01", "bloc_bl": 30.0}
        ls = PSA.lignes(emp, 2026, "2026-01-01", "2026-12-31", sa, "2026-12-08")
        fb = [(l["type"], l["mois"], l["plein"], len(l["conditions"])) for l in ls
              if l["type"] in (PSA.LIGNE_BLOC_FACTURES, PSA.LIGNE_BLOC_BL)]
        self.assertEqual(fb, [(PSA.LIGNE_BLOC_FACTURES, "2026-11", 40.0, 1), (PSA.LIGNE_BLOC_BL, "2026-11", 30.0, 3),
                              (PSA.LIGNE_BLOC_FACTURES, "2026-12", 40.0, 1), (PSA.LIGNE_BLOC_BL, "2026-12", 30.0, 3)])
        self.assertTrue(all(t in RP.TYPES_OBJECTIFS for t in PSA.TYPES_BLOCS))

    def test_groupes_des_machines_existent(self):
        for g in PSA.GROUPES_MACHINES:
            self.assertTrue(frappe.db.exists("Item Group", g), g)

    def test_mouvement_gere(self):
        mv = PSA.mouvement_gere("2026-01-01", "2026-12-31")
        self.assertAlmostEqual(mv["total"], mv["hall"] + mv["aramex"], places=2)
        self.assertEqual(len(mv["mois"]), len({m["mois"] for m in mv["mois"]}))
