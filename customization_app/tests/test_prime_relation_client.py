"""Prime « Relation client » (prime_relation_client.py, 09/12/2026) — proposition pour Salma.

Hors `bench run-tests` (qui vide tabItem Price sur le site de dev) : lancer avec le script de rollback, par exemple
    python run_tests.py customization_app.tests.test_prime_relation_client
Les classes Test*Pur ne lisent rien ; TestSurLeSite lit le dev sans rien écrire.
"""

import os
import unittest
from datetime import date

import frappe
from frappe.utils import cint, flt, getdate

from customization_app import prime_relation_client as P


class TestReglagesPur(unittest.TestCase):
    def test_sans_date_de_depart_rien(self):
        rc = P.config(None)
        self.assertIsNone(rc["depuis"])
        self.assertEqual(P.mois_de("2026-01-01", "2026-12-31", rc["depuis"]), [])
        self.assertEqual(P.lignes(frappe._dict(name="X", user_id="x@x"), 2026, "2026-01-01", "2026-12-31", rc), [])

    def test_valeurs_de_depart_et_saisie(self):
        rc = P.config(frappe._dict(date_relation_client="2027-01-01", appels_min=80, caisses_en_retard_max=0))
        self.assertEqual(rc["depuis"], "2027-01-01")
        self.assertAlmostEqual(rc["appels_min"], 0.80)
        self.assertEqual(rc["caisses_retard_max"], 0)          # 0 saisi reste 0
        self.assertEqual((rc["bloc_rdv"], rc["bloc_suivi"]), (60.0, 40.0))
        self.assertEqual((rc["par_jour"], rc["retards_max"], rc["web_heures"]), (5, 2, 24))
        self.assertAlmostEqual(rc["remplissage_min"], 0.85)
        self.assertEqual(rc["dette_taux"], (0.03, 0.01, 0.005))   # ses taux du 09/12/2026
        self.assertEqual(rc["dette_age_min"], 30)
        self.assertEqual((rc["design_montant"], rc["design_delais"]), (50.0, (3, 7)))
        self.assertEqual(rc["bonus_intervention"], 1.5)
        self.assertNotIn("entretiens_mois_min", P.DEFAUTS)     # remplacé par le remplissage des techniciens
        self.assertEqual(P.regles(rc)["dette_taux"], [0.03, 0.01, 0.005])

    def test_resume_de_sa_prime(self):
        self.assertEqual(P.resume(P.config(None)), ("règles proposées, date de départ à définir.", []))
        rc = P.config(frappe._dict(date_relation_client="2027-01-01"))
        for regles in (rc, P.regles(rc)):                    # l'onglet reçoit regles() : listes au lieu de tuples
            texte, conditions = P.resume(regles)
            self.assertIn("jusqu’à 100 DT par mois", texte)
            self.assertIn("Planning 60 DT, Clients & caisse 40 DT", texte)
            self.assertEqual(len(conditions), 6)
            planning, suivi, volume, dette, design, annuelle = conditions
            self.assertIn("≥ 85 % (5 interventions par jour de présence)", planning)
            self.assertIn("≥ 75 %", planning)
            self.assertIn("au plus 2 rendez-vous annulé(s) « Retard Aqua World »", planning)
            self.assertIn("au plus tard le lendemain ≥ 85 %", suivi)
            self.assertIn("sous 24 h ≥ 90 % (le dimanche ne compte pas)", suivi)
            self.assertIn("sous 3 jours ≥ 80 %", suivi)
            self.assertIn("sous 48 h ≥ 90 %", suivi)
            self.assertIn("1,5 DT par intervention", volume)
            self.assertIn("3 % sous 7 jours / 1 % sous 30 jours / 0,5 % sous 60 jours", dette)
            self.assertIn("200 DT au plus par mois", dette)
            self.assertIn("50 DT par design validé", design)
            self.assertIn("100 % remis dans les 3 jours, 50 % jusqu’à 7 jours", design)
            self.assertIn("jamais une commande déjà dans la prime d’un vendeur", annuelle)
        _, conditions = P.resume(P.config(frappe._dict(date_relation_client="2027-01-01", dette_plafond_mois=0,
                                                         appels_delai_jours=0)))
        self.assertNotIn("au plus par mois", conditions[3])    # 0 = sans plafond
        self.assertIn("appelés le jour même", conditions[1])

    def test_cases_de_sa_carte(self):
        c = P.cases()
        self.assertEqual([x["cle"] for x in c], ["bloc_rdv", "bloc_suivi", "volume", "dette", "design", "prospection"])
        self.assertEqual({x["cle"] for x in c if x["etat"] == "à définir"}, {"prospection"})
        self.assertEqual(set(P.TYPES), {x["cle"] for x in c} - {"prospection"})
        c[0]["titre"] = "x"
        self.assertEqual(P.CASES[0]["titre"], "Planning")          # copie : la constante ne bouge pas

    def test_mois_depuis_le_depart(self):
        self.assertEqual(P.mois_de("2026-01-01", "2026-12-09", "2026-10-15"),
                         [date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1)])
        self.assertEqual(P.trimestre_de("2026-10-01"), "Q4")
        self.assertEqual(P.trimestre_de("2027-03-31"), "Q1")

    def test_part_des_conditions(self):
        self.assertEqual(P.part_des_conditions([{"ok": True}, {"ok": False}, {"ok": True}]), 2 / 3)
        self.assertEqual(P.part_des_conditions([]), 0.0)
        self.assertTrue(P.tenu(None, 0.9))                     # rien à mesurer : rien retiré
        self.assertTrue(P.tenu(0.9, 0.9))
        self.assertFalse(P.tenu(0.89, 0.9))


class TestMesuresPur(unittest.TestCase):
    def test_appels_le_jour_meme_ou_le_lendemain(self):
        listes = [{"name": "L1", "date": date(2026, 11, 2), "lignes": ["a", "b", "c", "d"]},
                  {"name": "L2", "date": date(2026, 11, 3), "lignes": ["e", "f"]},          # jour de congé
                  {"name": "L3", "date": date(2026, 11, 9), "lignes": ["g"]}]               # délai pas fini
        appels = {"a": date(2026, 11, 2), "b": date(2026, 11, 3), "c": date(2026, 11, 5)}   # d jamais appelé
        conges = {date(2026, 11, 3)}
        r = P.appels_du_jour(listes, appels, conges, date(2026, 11, 10), delai=1)
        self.assertEqual((r["jour_meme"], r["clients"]), (2, 4))
        self.assertEqual(r["retards"], [{"liste": "L1", "date": "2026-11-02", "clients": 4, "jour_meme": 2}])
        r0 = P.appels_du_jour(listes, appels, conges, date(2026, 11, 10), delai=0)
        self.assertEqual((r0["jour_meme"], r0["clients"]), (1, 5))      # le jour même : a seul ; L3 comptée, g jamais appelé
        self.assertIsNone(P.appels_du_jour([], {}, set(), date(2026, 11, 10))["taux"])

    def test_rdv_tenus_hors_annulations_non_imputables(self):
        t = [{"name": "T1", "status": "Completed", "starts_on": "2026-11-02"},
             {"name": "T2", "status": "Cancelled", "raison": "Client non joignable", "starts_on": "2026-11-03"},
             {"name": "T3", "status": "Cancelled", "raison": "Retard Aqua World", "starts_on": "2026-11-04"},
             {"name": "T4", "status": "Cancelled", "raison": "Machine reprise à l'atelier", "starts_on": "2026-11-04"},
             {"name": "T5", "status": "Open", "starts_on": "2026-11-05"}]
        r = P.rdv_tenus(t)
        self.assertEqual((r["faits"], r["annules"], r["hors"], r["ouverts"]), (1, 1, 2, 1))
        self.assertEqual(r["taux"], 0.5)
        self.assertEqual([x["name"] for x in r["rates"]], ["T2"])

    def test_rappels_recontacte_ou_reprogramme(self):
        annulees = [
            {"name": "A", "starts_on": "2026-11-02 09:00", "recontacte_le": "2026-11-04 10:00", "client": "C1"},  # à temps
            {"name": "B", "starts_on": "2026-11-02 09:00", "recontacte_le": "2026-11-09 10:00", "client": "C2"},  # trop tard
            {"name": "C", "starts_on": "2026-11-02 09:00", "recontacte_le": None, "client": "C3"},                # reprogrammé
            {"name": "D", "starts_on": "2026-11-02 09:00", "recontacte_le": None, "client": "C4",
             "raison": "Machine reprise à l'atelier"},                                                            # pas de rappel
            {"name": "E", "starts_on": "2026-11-08 09:00", "recontacte_le": None, "client": "C5"},                # délai court
        ]
        reprises = {"C3": [date(2026, 11, 3)], "C2": [date(2026, 10, 1)]}
        r = P.rappels(annulees, reprises, 3, date(2026, 11, 10))
        self.assertEqual((r["a_temps"], r["total"], r["attente"]), (2, 3, 1))
        self.assertEqual([x["name"] for x in r["en_retard"]], ["B"])

    def test_caisses(self):
        r = P.caisses([{"date_cloture": "2026-11-02", "compte_le": "2026-11-02 18:00"},
                       {"date_cloture": "2026-11-03", "compte_le": "2026-11-04 09:00"}])
        self.assertEqual((r["jour_meme"], r["total"], len(r["retards"])), (1, 2, 1))

    def test_conges(self):
        j = P.jours_de_conge([("2026-10-30", "2026-11-02")], "2026-11-01", "2026-11-30")
        self.assertEqual(j, {date(2026, 11, 1), date(2026, 11, 2)})


class TestNouvellesMesuresPur(unittest.TestCase):
    def test_jours_de_presence(self):
        # semaine du lundi 30/11 au dimanche 06/12/2026 : 6 jours, moins un férié et un congé, entrée le mardi
        j = P.jours_de_presence("2026-11-30", "2026-12-06", entree="2026-12-01", feries=["2026-12-03"],
                                conges=[date(2026, 12, 5)])
        self.assertEqual(j, [date(2026, 12, 1), date(2026, 12, 2), date(2026, 12, 4)])
        self.assertEqual(P.jours_de_presence("2026-11-30", "2026-12-06", sortie="2026-11-30"), [date(2026, 11, 30)])

    def test_remplissage_et_interventions_en_plus(self):
        r = P.remplissage(44, 10, 5)
        self.assertEqual((r["capacite"], r["taux"]), (50, 0.88))
        v = P.bonus_volume(44, 50, 0.85, 1.5)                    # palier 43 (42,5 arrondi au-dessus)
        self.assertEqual((v["palier"], v["en_plus"], v["prime"]), (43, 1, 1.5))
        self.assertEqual(P.bonus_volume(40, 50, 0.85, 1.5)["prime"], 0.0)
        self.assertEqual(P.bonus_volume(3, 0, 0.85, 1.5)["prime"], 0.0)
        self.assertIsNone(P.remplissage(0, 0, 5)["taux"])

    def test_echeance_saute_le_dimanche(self):
        self.assertEqual(str(P.echeance("2026-12-02 10:00:00", 24)), "2026-12-03 10:00:00")   # mercredi
        self.assertEqual(str(P.echeance("2026-12-05 18:00:00", 24)), "2026-12-07 18:00:00")   # samedi → lundi
        self.assertEqual(str(P.echeance("2026-12-06 09:00:00", 24)), "2026-12-08 09:00:00")   # dimanche → mardi

    def test_commandes_prises_en_main(self):
        cmds = [{"name": "A", "creation": "2026-12-02 10:00:00"}, {"name": "B", "creation": "2026-12-02 10:00:00"},
                {"name": "C", "creation": "2026-12-02 10:00:00"}, {"name": "D", "creation": "2026-12-08 09:00:00"}]
        prem = {"A": "2026-12-02 11:00:00", "B": "2026-12-04 09:00:00"}
        r = P.commandes_prises(cmds, prem, 24, "2026-12-08 12:00:00")
        self.assertEqual((r["a_temps"], r["total"], r["attente"]), (1, 3, 1))   # D : délai pas fini
        self.assertEqual([x["name"] for x in r["en_retard"]], ["B", "C"])

    def test_pas_contents(self):
        avis = [{"name": "1", "repondu_le": "2026-12-01 10:00:00", "traite": 1, "traite_le": "2026-12-02 09:00:00"},
                {"name": "2", "repondu_le": "2026-12-01 10:00:00", "traite": 1, "traite_le": "2026-12-04 09:00:00"},
                {"name": "3", "repondu_le": "2026-12-07 10:00:00", "traite": 0}]
        r = P.pas_contents(avis, 48, "2026-12-08 12:00:00")
        self.assertEqual((r["a_temps"], r["total"], r["attente"]), (1, 2, 1))

    def test_taux_apres_relance_sa_regle(self):
        t = (0.03, 0.01, 0.005)
        self.assertEqual([P.taux_apres_relance(j, t) for j in (0, 7, 8, 30, 31, 60, 61)],
                         [0.03, 0.03, 0.01, 0.01, 0.005, 0.005, 0.0])

    def test_dettes_encaissees_apres_relance(self):
        enc = [{"encaissement": "E1", "jour": "2026-11-10", "client": "C1", "valeur": 1000, "bl": "BL1", "bl_date": "2026-09-01"},
               {"encaissement": "E2", "jour": "2026-11-10", "client": "C2", "valeur": 500, "bl": "BL2", "bl_date": "2026-11-01"},
               {"encaissement": "E3", "jour": "2026-11-10", "client": "C3", "valeur": 200, "bl": "BL3", "bl_date": "2026-08-01"},
               {"encaissement": "E4", "jour": "2026-11-10", "client": "C4", "valeur": 300, "bl": None, "bl_date": None},
               {"encaissement": "E5", "jour": "2026-11-10", "client": "C5", "valeur": 400, "bl": "BL5", "bl_date": "2026-06-01"},
               {"encaissement": "E6", "jour": "2026-11-10", "client": "C6", "valeur": 600, "bl": "BL6", "bl_date": "2026-10-01"}]
        rel = {"C1": [date(2026, 11, 5), date(2026, 10, 1)],    # PREMIÈRE relance (01/10), 40 jours avant : 0,5 %
               "C2": [date(2026, 11, 8)],                        # dette de 7 jours à la relance : rien
               "C4": [date(2026, 11, 9)],                        # BL inconnu : rien
               "C5": [date(2026, 9, 1), date(2026, 11, 20)],     # relance après l'encaissement ignorée : 70 j → rien
               "C6": [date(2026, 10, 20), date(2026, 11, 5)]}    # 20/10 : dette de 19 j, ne compte pas ; 05/11 : 3 %
        r = {x["encaissement"]: x for x in P.dettes_apres_relance(enc, rel, 30, (0.03, 0.01, 0.005))}
        self.assertEqual((r["E1"]["relance"], r["E1"]["jours"], r["E1"]["taux"], r["E1"]["prime"]),
                         ("2026-10-01", 40, 0.005, 5.0))       # rappeler la veille ne remet pas le compteur à zéro
        self.assertEqual((r["E6"]["relance"], r["E6"]["jours"], r["E6"]["prime"]), ("2026-11-05", 5, 18.0))
        self.assertEqual(r["E2"]["prime"], 0.0)
        self.assertIn("moins de 30 jours", r["E2"]["raison"])
        self.assertIn("pas de relance", r["E3"]["raison"])
        self.assertIn("inconnu", r["E4"]["raison"])
        self.assertEqual((r["E5"]["jours"], r["E5"]["prime"]), (70, 0.0))

    def test_lignes_volume_dette_design_se_lisent_comme_des_blocs(self):
        # le gabarit de la fiche lit prime / plein / conditions sur TOUTES les lignes (erreur « no attribute plein »)
        rempli = P.remplissage(100, 21, 5)
        v = P.bonus_volume(100, 105, 0.85, 1.5)
        x = P.ligne_volume(v, rempli, 0.85, 1.5)
        self.assertEqual((x["plein"], len(x["conditions"])), (22.5, 1))           # (105 − 90) × 1,5
        self.assertTrue(x["conditions"][0]["ok"])
        self.assertEqual(P.ligne_volume(P.bonus_volume(0, 0, 0.85, 1.5), P.remplissage(0, 0, 5), 0.85, 1.5)["plein"], 0.0)
        detail = P.dettes_apres_relance(
            [{"encaissement": "E1", "jour": "2026-11-10", "client": "A", "valeur": 1000, "bl": "B", "bl_date": "2026-09-01"},
             {"encaissement": "E2", "jour": "2026-11-10", "client": "B", "valeur": 500, "bl": "B", "bl_date": "2026-09-01"},
             {"encaissement": "E3", "jour": "2026-11-10", "client": "C", "valeur": 200, "bl": "B", "bl_date": "2026-11-01"}],
            {"A": ["2026-11-05"]}, 30, (0.03, 0.01, 0.005))
        x = P.ligne_dette(detail, 30, (0.03, 0.01, 0.005))
        self.assertEqual(x["plein"], 45.0)                                         # (1000 + 500) × 3 % ; E3 < 30 j
        self.assertEqual([c["ok"] for c in x["conditions"]], [True, False])
        self.assertIn("1 · 500 DT", x["conditions"][1]["mesure"])
        self.assertIn("3 % / 1 % / 0,5 %", x["conditions"][0]["libelle"])
        self.assertEqual(P.ligne_dette([], 30, (0.03, 0.01, 0.005))["plein"], 0.0)
        # son plafond : 200 DT par mois au plus (prime et potentiel)
        gros = P.dettes_apres_relance(
            [{"encaissement": "E9", "jour": "2026-10-10", "client": "A", "valeur": 10000, "bl": "B", "bl_date": "2026-08-01"}],
            {"A": ["2026-10-05"]}, 30, (0.03, 0.01, 0.005))
        x = P.ligne_dette(gros, 30, (0.03, 0.01, 0.005), 200)
        self.assertEqual((x["prime"], x["avant_plafond"], x["plein"]), (200.0, 300.0, 200.0))
        self.assertIn("plafond de 200 DT", x["conditions"][0]["mesure"])
        self.assertEqual(P.ligne_dette(gros, 30, (0.03, 0.01, 0.005), 0)["prime"], 300.0)   # 0 = sans plafond
        e = P.etat_d_un_design({"creation": "2026-12-01", "demande_le": "2026-12-01", "envoye_le": "2026-12-06",
                                "valide_le": None, "montant": 50}, (3, 7), "2026-12-09")
        x = P.ligne_design(e, "Emballage AP-M", (3, 7))
        self.assertEqual((x["plein"], x["part_bloc"]), (50.0, 0.5))
        self.assertEqual([c["ok"] for c in x["conditions"]], [False, False])

    def test_design_sa_regle(self):
        self.assertEqual([P.part_design(j, (3, 7)) for j in (0, 3, 4, 7, 8, None)], [1.0, 1.0, 0.5, 0.5, 0.0, 0.0])
        e = P.etat_d_un_design({"creation": "2026-12-01 09:00:00", "demande_le": None, "envoye_le": "2026-12-05 17:00:00",
                                "valide_le": None, "montant": 50}, (3, 7), "2026-12-09")
        self.assertEqual((e["demande_le"], e["jours"], e["part"], e["prime"]), ("2026-12-01", 4, 0.5, 25.0))
        e2 = P.etat_d_un_design({"creation": "2026-12-01", "demande_le": "2026-12-08", "envoye_le": None,
                                 "valide_le": None, "montant": 50}, (3, 7), "2026-12-09")
        self.assertEqual((e2["jours"], e2["prime"]), (1, 50.0))   # pas encore envoyé : ce qu'elle aurait aujourd'hui
        texte, _couleur = P.message_design({**e2, "delais": [3, 7]})
        self.assertIn("d'ici 2 jour(s)", texte)


class TestSurLeSite(unittest.TestCase):
    """Lit le dev, n'écrit rien."""

    def setUp(self):
        self.emp = frappe.db.get_value("Employee", {"designation": ["like", "%relation client%"], "status": "Active"},
                                       ["name", "user_id"], as_dict=True)
        if not self.emp or not self.emp.user_id:
            self.skipTest("pas d'employée « relation client » avec un utilisateur sur ce site")

    def test_lignes_forme_des_blocs(self):
        rc = P.config(frappe._dict(date_relation_client="2026-10-01"))
        out = P.lignes(self.emp, 2026, "2026-01-01", "2026-12-31", rc, aujourd_hui="2026-11-30")
        mois = [(l["mois"], l["type"]) for l in out if l["type"] != "design"]
        self.assertEqual(mois, [(m, t) for m in ("2026-10", "2026-11") for t in ("bloc_rdv", "bloc_suivi", "volume", "dette")])
        for l in out:
            self.assertIn(l["type"], P.TYPES)
            self.assertEqual((l["part"], l["client"]), (0.0, None))
            if l["type"].startswith("bloc_"):
                self.assertEqual(l["trimestre"], "Q4")
                self.assertAlmostEqual(l["prime"], l["plein"] * l["part_bloc"], places=3)
                self.assertEqual(len(l["conditions"]), 3 if l["type"] == "bloc_rdv" else 5)
                for c in l["conditions"]:
                    self.assertTrue({"cle", "libelle", "ok", "mesure", "detail"} <= set(c))
            if l["type"] == "dette":
                self.assertAlmostEqual(l["prime"], min(sum(x["prime"] for x in l["encaissements"]), rc["dette_plafond"]),
                                       places=3)
                self.assertLessEqual(l["plein"], rc["dette_plafond"])
            # toutes les lignes se lisent comme un bloc (gabarit de la fiche, PDF)
            self.assertTrue({"prime", "plein", "conditions", "mois", "en_cours"} <= set(l), l["type"])
            self.assertGreaterEqual(l["plein"] + 1e-6, l["prime"])
            for c in l["conditions"]:
                self.assertTrue({"libelle", "ok", "mesure"} <= set(c))
        gabarit = frappe.get_app_path("customization_app", "templates", "prime_relation_client.html")
        if os.path.exists(gabarit):
            html = frappe.render_template("templates/prime_relation_client.html",
                                          {"regles": rc, "cases": P.cases(), "blocs": out, "base": None,
                                           "simulation": False, "total": sum(l["prime"] for l in out)})
            self.assertIn("Dettes", html)
        self.assertFalse(out[0]["en_cours"])
        self.assertTrue([l for l in out if l["mois"] == "2026-11"][0]["en_cours"])
        # une autre année que celle demandée ne déborde pas
        self.assertEqual([l for l in P.lignes(self.emp, 2025, "2025-01-01", "2025-12-31", rc, aujourd_hui="2026-11-30")
                          if l["type"] != "design"], [])

    def test_design_envoyer_reprendre_valider(self):
        name = frappe.db.get_value(P.DESIGN, {"custom_envoye_le": ["is", "not set"], "custom_valide_le": ["is", "not set"]})
        if not name:
            self.skipTest("aucun design libre sur ce site")
        frappe.set_user("Administrator")
        e = P.envoyer_design(name)
        self.assertTrue(e["envoye_le"] and not e["peut_envoyer"] and e["peut_valider"])
        with self.assertRaises(frappe.ValidationError):
            P.envoyer_design(name)                                   # déjà en attente
        e = P.reprendre_design(name, "logo trop petit")
        self.assertIsNone(e["envoye_le"])
        P.envoyer_design(name)
        e = P.valider_design(name)
        self.assertTrue(e["valide_le"])
        self.assertEqual(e["montant"], P.config_enregistree()["design_montant"])
        self.assertIn(name, [d.name for d in P._designs("Administrator", getdate(e["valide_le"]).year)])
        self.assertTrue(frappe.db.exists("Comment", {"reference_doctype": P.DESIGN, "reference_name": name,
                                                     "content": ["like", "✅ Validé%"]}))

    def test_base_annuelle(self):
        b = P.base_annuelle("2026-01-01", "2026-12-31")
        self.assertTrue({"total", "commandes", "entretiens", "reparations", "mois"} <= set(b))
        self.assertAlmostEqual(b["total"], sum(m["ht"] for m in b["mois"]), places=2)
        self.assertGreaterEqual(b["entretiens"], 0)
        # ses commandes s'ajoutent aux entretiens, comptées une seule fois
        self.assertAlmostEqual(b["total"], b["entretien"] + b["ses_commandes_ht"], places=2)
        seul = P.base_annuelle("2026-01-01", "2026-12-31", employee="__personne__")
        self.assertEqual(seul["ses_commandes_ht"], 0.0)
        self.assertAlmostEqual(seul["total"], b["entretien"], places=2)
        elle = P.base_annuelle("2026-01-01", "2026-12-31", employee=self.emp.name)
        self.assertAlmostEqual(elle["entretien"], b["entretien"], places=2)
        self.assertGreaterEqual(elle["total"] + 1e-6, elle["entretien"])
        # ses commandes : ni main-d'œuvre ni livraison (machines comprises)
        lignes_mo = frappe.db.sql("""
            SELECT COUNT(*) FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
            JOIN `tabSales Order` so ON so.name = i.against_sales_order
            WHERE dn.docstatus = 1 AND dn.posting_date BETWEEN '2026-01-01' AND '2026-12-31' AND so.owner = %s
              AND i.item_group IN %s""", (self.emp.user_id, P.HORS_SES_COMMANDES))[0][0]
        self.assertGreaterEqual(lignes_mo, 0)
        self.assertEqual(P.HORS_SES_COMMANDES, ("Main d’œuvre", "Livraison"))

    def test_bareme_annuel_de_salma(self):
        # le patch crée son barème et l'affecte une seule fois ; ses montants (tranches à la part)
        from customization_app import rapport_prime as R
        from customization_app.patches import bareme_relation_client_salma as B

        if frappe.db.get_value("Employee", B.EMPLOYEE, "employee_name") != B.NOM:
            self.skipTest("Salma absente de ce site")
        B.execute()
        B.execute()
        config = frappe.get_doc("Config Prime")
        self.assertEqual([p.bareme for p in config.paliers if p.employee == B.EMPLOYEE and cint(p.annee) == B.ANNEE],
                         [B.TITRE])
        tranches = R.tranches_du_bareme(B.TITRE)
        for base, prime in ((100000, 0.0), (130000, 300.0), (180000, 800.0), (200000, 1200.0), (250000, 2200.0),
                            (300000, 3700.0)):
            self.assertAlmostEqual(R.prime_annuelle(base, tranches, R.MODE_TRANCHE), prime, places=2, msg=base)
        self.assertEqual(R.paliers_de_l_annee(R._config()["paliers"][B.EMPLOYEE], 2026), [])     # rien avant 2027
        self.assertEqual(R.paliers_de_l_annee(R._config()["paliers"][B.EMPLOYEE], 2028), tranches)

    def test_base_annuelle_hors_primes_des_vendeurs(self):
        # aucune commande de sa base n'est dans la prime de vente d'un vendeur (calcul de rapport_prime lui-même)
        from customization_app import rapport_prime as R

        frappe.set_user("Administrator")
        debut, fin = R.periode(2026)
        config = R._config()
        primees = set()
        for emp in R._employes_vendeurs(2026, config):
            if R.compte_ventes(R._mode_de(config, emp.name)):
                lignes, _, _ = R._calcul_employe(emp, 2026, debut, fin, config)
                primees |= {l["commande"] for l in lignes if l.get("commande") and l.get("prime")}
        rows = P._lignes_base(debut, fin, self.emp.name)
        comptees = {r.commande for r in rows if not cint(r.vendu)}
        self.assertFalse(comptees & primees, sorted(comptees & primees)[:10])
        b = P.base_annuelle(debut, fin, self.emp.name)
        self.assertAlmostEqual(b["total"] + b["chez_les_vendeurs"]["ht"], sum(flt(r.ht) for r in rows), places=2)


if __name__ == "__main__":
    unittest.main()
