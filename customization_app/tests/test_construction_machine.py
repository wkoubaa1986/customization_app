"""Tâche « Construction » d'une machine (10/12/2026) : règles pures, et le délai de la prime de construction.

À lancer DANS le site (flt() rend 0 sans site), jamais par `bench run-tests` sur le dev."""
from __future__ import annotations

import datetime as dt
import unittest

from customization_app import construction_machine as CM
from customization_app import rapport_prime as RP


class TestAConstruire(unittest.TestCase):
    def test_rien_en_stock(self):
        self.assertEqual(CM.a_construire({"OsI-Bi-800": 1}, {}), {"OsI-Bi-800": 1.0})

    def test_deja_prete(self):
        self.assertEqual(CM.a_construire({"OsI-Bi-800": 1}, {"OsI-Bi-800": 3}), {})

    def test_en_partie(self):
        # 2 commandées, 1 prête : une seule à construire.
        self.assertEqual(CM.a_construire({"OsI-Bi-800": 2, "ARM-1": 1}, {"OsI-Bi-800": 1}),
                         {"OsI-Bi-800": 1.0, "ARM-1": 1.0})

    def test_stock_negatif_compte_zero(self):
        self.assertEqual(CM.a_construire({"X": 1}, {"X": -2}), {"X": 1.0})


class TestMachinesTexte(unittest.TestCase):
    def test_aller_retour(self):
        machines = {"OsI-Bi-800": 1.0, "ARM-2": 2.0}
        texte = CM.texte_machines(machines)
        self.assertEqual(texte, "1 × OsI-Bi-800\n2 × ARM-2")
        self.assertEqual(CM.lire_machines(texte), machines)

    def test_lignes_illisibles_et_x(self):
        self.assertEqual(CM.lire_machines("bonjour\n2 x AP-1\n1,5 × AP-1"), {"AP-1": 3.5})

    def test_manques(self):
        self.assertEqual(CM.manques({"A": 2, "B": 1}, {"A": 2, "C": 4}), {"B": 1.0})
        self.assertEqual(CM.manques({"A": 2}, {"A": 1}), {"A": 1.0})
        self.assertEqual(CM.manques({"A": 1}, {"A": 1}), {})


class TestCalendrier(unittest.TestCase):
    def test_saute_le_dimanche(self):
        self.assertEqual(CM.jour_ouvre_suivant("2026-12-12"), dt.date(2026, 12, 14))   # samedi → lundi
        self.assertEqual(CM.jour_ouvre_suivant("2026-12-10"), dt.date(2026, 12, 11))   # jeudi → vendredi

    def test_echeance(self):
        self.assertEqual(CM.echeance("2026-12-10", 4), dt.date(2026, 12, 14))
        self.assertIsNone(CM.echeance("2026-12-10", 0))
        self.assertIsNone(CM.echeance(None, 4))


class TestDelaiDeConstruction(unittest.TestCase):
    def test_jusqu_a_la_cloture(self):
        # Commande le 10, tâche close le 13 : 3 jours, même si la livraison est le 20.
        self.assertEqual(RP.jours_de_construction("2026-12-10", dt.date(2026, 12, 13), dt.date(2026, 12, 20)), 3)

    def test_construite_avant_la_commande(self):
        self.assertEqual(RP.jours_de_construction("2026-12-10", dt.date(2026, 12, 1), dt.date(2026, 12, 11)), 0)

    def test_sans_tache_la_livraison(self):
        self.assertEqual(RP.jours_de_construction("2026-12-10", None, dt.date(2026, 12, 18)), 8)

    def test_sans_commande(self):
        self.assertIsNone(RP.jours_de_construction(None, dt.date(2026, 12, 13), dt.date(2026, 12, 20)))

    def test_part_selon_delai_reste_la_meme(self):
        delais = (4, 7, 14)
        self.assertEqual(RP.part_selon_delai(RP.jours_de_construction("2026-12-10", dt.date(2026, 12, 13)), delais), 1.0)
        self.assertEqual(RP.part_selon_delai(RP.jours_de_construction("2026-12-10", dt.date(2026, 12, 16)), delais), 0.5)


class TestConstructionsServies(unittest.TestCase):
    def test_premiere_livraison_qui_suit(self):
        constructions = [("2026-12-01", 1, dt.date(2026, 12, 1), "Tache-1")]
        livraisons = [(("BL-0", "M"), "2026-11-30", 1), (("BL-1", "M"), "2026-12-05", 1), (("BL-2", "M"), "2026-12-06", 1)]
        self.assertEqual(RP.constructions_servies(livraisons, constructions),
                         {("BL-1", "M"): (dt.date(2026, 12, 1), "Tache-1")})

    def test_deux_lots_fin_la_plus_tardive(self):
        constructions = [("2026-12-01", 1, dt.date(2026, 12, 1), "Tache-1"),
                         ("2026-12-03", 1, dt.date(2026, 12, 3), "Tache-2")]
        livraisons = [(("BL-1", "M"), "2026-12-05", 2)]
        self.assertEqual(RP.constructions_servies(livraisons, constructions),
                         {("BL-1", "M"): (dt.date(2026, 12, 3), "Tache-2")})

    def test_le_jour_meme_compte(self):
        constructions = [("2026-12-05", 1, dt.date(2026, 12, 5), "Tache-1")]
        self.assertIn(("BL-1", "M"), RP.constructions_servies([(("BL-1", "M"), "2026-12-05", 1)], constructions))


if __name__ == "__main__":
    unittest.main()
