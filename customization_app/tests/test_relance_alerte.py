"""Alerte du lundi des responsables de relance (relance_alerte) : les règles, sans base."""
import datetime
import unittest

from customization_app import relance_alerte as A

LUNDI = datetime.date(2026, 12, 14)


class TestSemaine(unittest.TestCase):
    def test_le_lundi_de_la_semaine(self):
        self.assertEqual(A.debut_de_semaine("2026-12-14"), LUNDI)                       # un lundi
        self.assertEqual(A.debut_de_semaine("2026-12-17"), LUNDI)                       # jeudi
        self.assertEqual(A.debut_de_semaine("2026-12-20"), LUNDI)                       # dimanche
        self.assertEqual(A.debut_de_semaine("2026-12-21"), datetime.date(2026, 12, 21))


class TestExtinction(unittest.TestCase):
    PARTS = [{"customer": "A", "customer_name": "Alpha", "montant": 100.0},
             {"customer": "B", "customer_name": "Bravo", "montant": 900.0},
             {"customer": "C", "customer_name": "Charlie", "montant": 0.0}]

    def test_jamais_relance_tout_reste_le_plus_gros_d_abord(self):
        r = A.a_relancer_cette_semaine(self.PARTS, {}, LUNDI)
        self.assertEqual([p["customer"] for p in r["a_faire"]], ["B", "A"])
        self.assertEqual((r["faits"], r["montant"]), (0, 1000.0))

    def test_une_relance_d_avant_lundi_ne_compte_pas(self):
        r = A.a_relancer_cette_semaine(self.PARTS, {"A": "2026-12-11 16:00:00", "B": "2026-12-13 23:59:00"}, LUNDI)
        self.assertEqual(len(r["a_faire"]), 2)

    def test_une_relance_depuis_lundi_sort_le_client(self):
        r = A.a_relancer_cette_semaine(self.PARTS, {"B": "2026-12-14 08:05:00"}, LUNDI)
        self.assertEqual([p["customer"] for p in r["a_faire"]], ["A"])
        self.assertEqual((r["faits"], r["montant"]), (1, 100.0))

    def test_tout_relance_la_barre_s_eteint(self):
        r = A.a_relancer_cette_semaine(self.PARTS, {"A": "2026-12-15", "B": "2026-12-14"}, LUNDI)
        self.assertEqual((r["a_faire"], r["faits"]), ([], 2))

    def test_une_part_nulle_ne_compte_ni_a_faire_ni_fait(self):
        r = A.a_relancer_cette_semaine([self.PARTS[2]], {}, LUNDI)
        self.assertEqual((r["a_faire"], r["faits"]), ([], 0))


if __name__ == "__main__":
    unittest.main()
