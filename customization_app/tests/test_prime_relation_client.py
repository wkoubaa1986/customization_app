"""Prime « Relation client » (prime_relation_client.py, 09/12/2026) — proposition pour Salma.

Hors `bench run-tests` (qui vide tabItem Price sur le site de dev) : lancer avec le script de rollback, par exemple
    python run_tests.py customization_app.tests.test_prime_relation_client
Les classes Test*Pur ne lisent rien ; TestSurLeSite lit le dev sans rien écrire.
"""

import unittest
from datetime import date

import frappe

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
        self.assertEqual(rc["bloc_rdv"], 60.0)
        self.assertEqual(rc["bloc_suivi"], 40.0)
        self.assertEqual(rc["entretiens_min"], 130)
        self.assertAlmostEqual(rc["rdv_tenus_min"], 0.75)
        self.assertEqual(rc["recontact_jours"], 3)
        self.assertEqual(set(P.DEFAUTS), {"date_relation_client", "bloc_rdv_mois", "appels_delai_jours", "appels_min",
                                          "entretiens_mois_min", "rdv_tenus_min", "bloc_suivi_mois",
                                          "caisses_en_retard_max", "recontact_jours", "recontact_min"})

    def test_cases_de_sa_carte(self):
        c = P.cases()
        self.assertEqual([x["cle"] for x in c], ["bloc_rdv", "bloc_suivi", "design", "dettes", "prospection"])
        self.assertEqual({x["cle"] for x in c if x["etat"] == "à définir"}, {"dettes", "prospection"})
        c[0]["titre"] = "x"
        self.assertEqual(P.CASES[0]["titre"], "Rendez-vous")          # copie : la constante ne bouge pas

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
        self.assertEqual([(l["mois"], l["type"]) for l in out],
                         [("2026-10", "bloc_rdv"), ("2026-10", "bloc_suivi"), ("2026-11", "bloc_rdv"), ("2026-11", "bloc_suivi")])
        for l in out:
            self.assertEqual(l["trimestre"], "Q4")
            self.assertEqual((l["part"], l["client"], l["mois_payes"]), (0.0, None, 1))
            self.assertAlmostEqual(l["prime"], l["plein"] * l["part_bloc"], places=3)
            self.assertEqual(len(l["conditions"]), 3 if l["type"] == "bloc_rdv" else 2)
            for c in l["conditions"]:
                self.assertTrue({"cle", "libelle", "ok", "mesure", "detail"} <= set(c))
        self.assertFalse(out[0]["en_cours"])
        self.assertTrue(out[-1]["en_cours"])
        # une autre année que celle demandée ne déborde pas
        self.assertEqual(P.lignes(self.emp, 2025, "2025-01-01", "2025-12-31", rc, aujourd_hui="2026-11-30"), [])

    def test_base_annuelle(self):
        b = P.base_annuelle("2026-01-01", "2026-12-31")
        self.assertTrue({"total", "commandes", "entretiens", "reparations", "mois"} <= set(b))
        self.assertAlmostEqual(b["total"], sum(m["ht"] for m in b["mois"]), places=2)
        self.assertGreaterEqual(b["entretiens"], 0)


if __name__ == "__main__":
    unittest.main()
