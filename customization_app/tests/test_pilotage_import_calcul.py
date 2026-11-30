"""Tests sans Frappe ni base de données du dépannage avant import."""
from copy import deepcopy
from datetime import date, timedelta
import unittest

from customization_app.pilotage_import_calcul import bridge_plan


class TestBridgePlan(unittest.TestCase):
    today = date(2026, 11, 27)

    def date(self, day):
        return (self.today + timedelta(days=day)).isoformat()

    def receipt(self, day, qty, kind="import"):
        return {"date": self.date(day) if day is not None else None, "qty": qty, "kind": kind}

    def plan(self, **changes):
        values = dict(qty=0, avg_daily=2, commitments=[], receipts=[self.receipt(20, 100)],
                      today=self.today, safety=5)
        values.update(changes)
        return bridge_plan(**values)

    def test_achat_45_et_retard_7_jours_59(self):
        for delay, amount, last_day in [(0, 45, 20), (7, 59, 27), (14, 73, 34)]:
            with self.subTest(delay=delay):
                p = self.plan(delay_days=delay)
                self.assertEqual((p["state"], p["local_qty"]), ("calculated", amount))
                self.assertEqual(p["days"], last_day)
                self.assertEqual(len(p["curve"]), last_day + 1)
                self.assertEqual(p["last_import_date"], self.date(last_day))
                self.assertEqual(p["curve"][-1]["before_receipts"], -2 * last_day)
                self.assertEqual(p["curve"][-1]["before_receipts_with_local"], 5)
                self.assertEqual(p["after_import_qty"], 105)
                self.assertEqual(p["after_import_without_local"], 100 - 2 * last_day)
                self.assertEqual(p["uncovered_days"], 0)
                self.assertIsNone(p["order_by"])
                self.assertIsNone(p["local_arrival_date"])

    def test_engagements_et_cadence_sans_double_compte(self):
        p = self.plan(commitments=[{"qty": 30, "date": self.date(20)}])
        self.assertEqual(p["local_qty"], 45)  # max(40, 30), jamais 40+30.
        p = self.plan(commitments=[{"qty": 50, "date": self.date(5)}])
        self.assertEqual(p["local_qty"], 55)
        self.assertEqual(p["curve"][5]["without_local"], -50)
        self.assertEqual(p["curve"][19]["without_local"], -50)

    def test_maximum_temporel_pas_solde_final(self):
        p = self.plan(receipts=[self.receipt(10, 25), self.receipt(20, 100)])
        self.assertEqual(p["local_qty"], 25)  # J10 avant25 : -20 ; J20 avant100 : -15.
        self.assertEqual(p["after_import_without_local"], 85)
        self.assertEqual(p["after_import_qty"], 110)
        self.assertEqual(p["import_qty"], 125)
        self.assertEqual(p["first_import_date"], self.date(10))

    def test_lot_intermediaire_ne_couvre_pas_necessairement_jusqu_au_suivant(self):
        p = self.plan(receipts=[self.receipt(5, 10), self.receipt(20, 100)])
        self.assertEqual(p["local_qty"], 35)
        self.assertEqual(p["curve"][5]["before_receipts"], -10)
        self.assertEqual(p["curve"][20]["before_receipts"], -30)

    def test_po_restante_et_retard_import_uniquement(self):
        # PO partiellement reçue : l'appelant transmet seulement les 10 restantes.
        receipts = [self.receipt(5, 10, "purchase"), self.receipt(20, 100)]
        p = self.plan(receipts=receipts, delay_days=7)
        self.assertEqual(p["local_qty"], 49)  # 54+5-10.
        self.assertEqual(p["curve"][5]["other_receipts"], 10)
        self.assertEqual(p["curve"][12]["other_receipts"], 0)
        self.assertEqual(p["curve"][27]["imports"], 100)

    def test_po_apres_rupture_ne_masque_pas_le_manque(self):
        p = self.plan(receipts=[self.receipt(10, 500, "purchase"), self.receipt(20, 100)])
        self.assertEqual(p["local_qty"], 25)
        self.assertEqual(p["after_import_without_local"], 560)

    def test_po_apres_dernier_import_hors_horizon(self):
        p = self.plan(receipts=[self.receipt(21, 500, "purchase"), self.receipt(20, 100)])
        self.assertEqual(p["local_qty"], 45)
        self.assertEqual(p["after_import_without_local"], 60)

    def test_dates_inconnues_ou_passees_ne_sont_pas_utilisees(self):
        receipts = [self.receipt(20, 100), self.receipt(-1, 100, "purchase"),
                    self.receipt(None, 100, "purchase"), self.receipt(-1, 100),
                    self.receipt(None, 100)]
        p = self.plan(receipts=receipts, delay_days=7)
        self.assertEqual(p["local_qty"], 59)
        self.assertEqual(p["import_qty"], 100)
        self.assertEqual(p["first_import_date"], self.date(27))
        self.assertTrue(any("en retard" in w for w in p["warnings"]))

    def test_pas_import_date_quantite_indeterminee_pas_zero(self):
        for receipts in ([], [self.receipt(None, 100)], [self.receipt(-1, 100)],
                         [self.receipt(20, 100, "purchase")], [self.receipt(20, 0)]):
            with self.subTest(receipts=receipts):
                p = self.plan(receipts=receipts, delay_days=7)
                self.assertEqual(p["state"], "indeterminate")
                self.assertIsNone(p["local_qty"])
                self.assertIsNone(p["uncovered_days"])
                self.assertEqual(p["curve"], [])

    def test_horizon_maximum_730_jours_et_scenario_decale(self):
        self.assertEqual(self.plan(receipts=[self.receipt(730, 100)])["state"], "calculated")
        p = self.plan(receipts=[self.receipt(730, 100)], delay_days=7)
        self.assertEqual(p["state"], "indeterminate")
        self.assertIsNone(p["local_qty"])
        self.assertEqual(p["days"], 737)
        self.assertEqual(p["curve"], [])

    def test_delai_local_trop_long_affiche_vraies_journees_non_couvertes(self):
        p = self.plan(local_lead_days=3)
        self.assertEqual(p["local_qty"], 45)
        self.assertEqual(p["first_shortage_date"], self.date(0))  # Sécurité5 absente.
        self.assertEqual(p["first_stockout_date"], self.date(1))
        self.assertEqual(p["order_by"], self.date(-3))
        self.assertEqual(p["local_arrival_date"], self.date(3))
        self.assertEqual(p["uncovered_days"], 2)  # J1 et J2 négatifs, J3 disponible au matin.
        self.assertEqual([r["with_local"] for r in p["curve"][:4]], [0, -2, -4, 39])

    def test_baisse_securite_ne_compte_pas_comme_jour_de_rupture(self):
        p = self.plan(qty=10, local_lead_days=4)
        self.assertEqual(p["first_shortage_date"], self.date(3))
        self.assertEqual(p["first_stockout_date"], self.date(6))
        self.assertEqual(p["order_by"], self.date(-1))
        self.assertEqual(p["uncovered_days"], 0)
        self.assertTrue(any("dépasse le premier besoin" in w for w in p["warnings"]))

    def test_delai_local_apres_import_ne_fait_pas_croire_stock_disponible(self):
        p = self.plan(local_lead_days=25)
        self.assertEqual(p["uncovered_days"], 20)  # J20 manque aussi avant import.
        self.assertEqual(p["after_import_qty"], 60)
        self.assertEqual(p["curve"][-1]["before_receipts_with_local"], -40)

    def test_engagements_j0_sans_historique_et_protections(self):
        p = self.plan(qty=10, avg_daily=0, safety=2, protected=4,
                      commitments=[{"qty": 8, "date": self.date(-1)},
                                   {"qty": 3, "date": None},
                                   {"qty": -100, "date": self.date(1)}], local_lead_days=0)
        self.assertEqual(p["local_qty"], 7)  # Stock10−protection4−engagements11=-5.
        self.assertEqual(p["first_stockout_date"], self.date(0))
        self.assertEqual(p["curve"][0]["before_receipts_with_local"], 2)
        self.assertEqual(p["uncovered_days"], 0)
        self.assertTrue(any("Aucune cadence" in w for w in p["warnings"]))

    def test_pas_de_demande_securite_seule_et_aucun_besoin(self):
        self.assertEqual(self.plan(avg_daily=0)["local_qty"], 5)
        p = self.plan(qty=5, avg_daily=0, local_lead_days=3)
        self.assertEqual(p["local_qty"], 0)
        self.assertIsNone(p["first_shortage_date"])
        self.assertIsNone(p["first_stockout_date"])
        self.assertIsNone(p["order_by"])
        self.assertIsNone(p["local_arrival_date"])
        self.assertEqual(p["uncovered_days"], 0)

    def test_arrondi_unite_et_quantite_fractionnaire_minimale(self):
        p = self.plan(qty=2.25, avg_daily=0.3, safety=0.1, receipts=[self.receipt(10, 10)])
        self.assertAlmostEqual(p["local_qty"], 0.85)
        self.assertEqual(self.plan(qty=2.25, avg_daily=0.3, safety=0.1,
                                   receipts=[self.receipt(10, 10)], whole=True)["local_qty"], 1)

    def test_import_aujourdhui_arrive_apres_engagements_et_securite(self):
        p = self.plan(avg_daily=0, receipts=[self.receipt(0, 100)],
                      commitments=[{"qty": 7, "date": self.date(0)}], local_lead_days=0)
        self.assertEqual(p["local_qty"], 12)
        self.assertEqual(p["days"], 0)
        self.assertEqual(p["after_import_qty"], 105)

    def test_engagement_futur_hors_horizon_non_debite_immediatement(self):
        p = self.plan(commitments=[{"qty": 1000, "date": self.date(21)}])
        self.assertEqual(p["local_qty"], 45)

    def test_transfert_non_confirme_non_credite_et_entrees_non_modifiees(self):
        receipts = [self.receipt(20, 100), self.receipt(1, 100, "transfer")]
        commitments = [{"qty": 5, "date": self.date(1)}]
        originals = deepcopy((receipts, commitments))
        p = self.plan(receipts=receipts, commitments=commitments)
        self.assertEqual(p["local_qty"], 45)
        self.assertEqual((receipts, commitments), originals)
        self.assertTrue(any("nature non prise en charge" in w for w in p["warnings"]))

    def test_valeurs_non_finies_et_parametres_invalides_refuses(self):
        for values in ({"qty": float("nan")}, {"avg_daily": float("inf")},
                       {"avg_daily": -1}, {"safety": -1}, {"protected": -1},
                       {"delay_days": 1}, {"local_lead_days": 1.5},
                       {"local_lead_days": -1}, {"today": "date incorrecte"}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                self.plan(**values)


if __name__ == "__main__":
    unittest.main()
