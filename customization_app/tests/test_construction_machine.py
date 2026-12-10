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


class TestDebitLu(unittest.TestCase):
    """Le débit n'est sur aucune fiche article : il se lit dans le code ou la désignation (10/12/2026)."""

    def test_dans_le_code(self):
        self.assertEqual(RP.debit_gpd("Osl-6000GPD", "Osmoseur Industriel … 6000 GPD"), 6000)
        self.assertEqual(RP.debit_gpd("OsI-18000GPD-V", "… 3 m³/h , Vontron"), 18000)       # le code d'abord
        self.assertEqual(RP.debit_gpd("AP-SM-6-Bi2-75GPD"), 75)                              # pas « 2-75 »

    def test_dans_le_nom(self):
        self.assertEqual(RP.debit_gpd("OsI-Bi-X", "Osmoseur Bi-Osmose, 6 000 GPD"), 6000)
        self.assertEqual(RP.debit_gpd("OsI-Bi-X", "Osmoseur Bi-Osmose, 6 000 GPD"), 6000)
        self.assertEqual(RP.debit_gpd("X", "pompes 1200GPD"), 1200)

    def test_m3_par_heure(self):
        self.assertEqual(RP.debit_gpd("X", "Osmoseur Industriel, 3 m³/h"), 19020)
        self.assertEqual(RP.debit_gpd("X", "Osmoseur 1,5 m3/h"), 9510)
        self.assertEqual(RP.debit_gpd("X", "Osmoseur 250 L/h"), 1585)

    def test_illisible(self):
        self.assertIsNone(RP.debit_gpd("Dis-2x20", "Disjoncteur 2x20A"))
        self.assertIsNone(RP.debit_gpd(None, None))


class TestConditions(unittest.TestCase):
    def test_debit_bornes_comprises(self):
        c = {"debit_min": 6000}
        self.assertTrue(RP.condition_remplie(c, "Osl-6000GPD"))
        self.assertFalse(RP.condition_remplie(c, "OsI-3000GPD"))
        self.assertTrue(RP.condition_remplie({"debit_min": 1000, "debit_max": 3000}, "OsI-3000GPD"))
        self.assertFalse(RP.condition_remplie({"debit_max": 3000}, "Osl-6000GPD"))

    def test_debit_illisible_pas_pris(self):
        self.assertFalse(RP.condition_remplie({"debit_min": 1}, "OsI-X", "Osmoseur sans débit"))

    def test_mot_du_nom(self):
        c = {"contient": "vontron, Dow"}
        self.assertTrue(RP.condition_remplie(c, "OsI-3000GPD-V", "…, 3000 GPD, Vontron"))
        self.assertTrue(RP.condition_remplie(c, "OsI-3000GPD-DF", "…, Dow Filmtec"))
        self.assertFalse(RP.condition_remplie(c, "OsI-3000GPD", "… 3000 GPD"))
        self.assertTrue(RP.condition_remplie({"contient": "electrique"}, "AE", "Armoire électrique"))    # accents ignorés

    def test_sans_condition(self):
        self.assertTrue(RP.condition_remplie({}, "X"))
        self.assertTrue(RP.condition_remplie(None, "X"))

    def test_en_clair(self):
        self.assertEqual(RP.texte_conditions({"debit_min": 6000}), "débit ≥ 6 000 GPD")
        self.assertEqual(RP.texte_conditions({"debit_min": 800, "debit_max": 6000, "contient": "Vontron, Dow"}),
                         "débit 800 à 6 000 GPD · nom : Vontron ou Dow")
        self.assertEqual(RP.texte_conditions({}), "")


class TestLigneLaPlusPrecise(unittest.TestCase):
    """Sa demande : « osmoseur industriel et débit plus que 6000 GPD »."""

    def config(self, lignes):
        import frappe

        return RP._config_construction(frappe._dict(machines_construites=[frappe._dict(l) for l in lignes]))["machines"]

    def test_groupe_puis_condition(self):
        m = self.config([
            {"idx": 1, "item_group": "Osmoseurs Industriels", "jours_100": 4, "jours_50": 7, "jours_20": 14},
            {"idx": 2, "item_group": "Osmoseurs Industriels", "debit_min": 6000, "jours_100": 7, "jours_50": 14, "jours_20": 21,
             "photos": "Face\n\n Armoire ouverte \n"},
            {"idx": 3, "item_code": "Osl-30000GPD", "jours_100": 30},
        ])
        petite = RP.regle_machine("Osmoseurs Industriels", "OsI-3000GPD", m, "… 3000 GPD")
        grande = RP.regle_machine("Osmoseurs Industriels", "Osl-18000GPD", m, "… 18000 GPD")
        precise = RP.regle_machine("Osmoseurs Industriels", "Osl-30000GPD", m, "… 30000 GPD")
        self.assertEqual((petite["ligne"], petite["delais"]), (1, (4, 7, 14)))
        self.assertEqual((grande["ligne"], grande["delais"], grande["photos"]), (2, (7, 14, 21), ["Face", "Armoire ouverte"]))
        self.assertEqual(grande["nom"], "Osmoseurs Industriels · débit ≥ 6 000 GPD")
        self.assertEqual((precise["ligne"], precise["delais"][0]), (3, 30))
        self.assertEqual(RP.groupes_des_machines(m), {"Osmoseurs Industriels"})

    def test_seulement_les_grandes(self):
        # Une seule ligne, avec condition : les petites ne sont pas des machines construites chez nous.
        m = self.config([{"idx": 1, "item_group": "Osmoseurs Industriels", "debit_min": 6000}])
        self.assertIsNone(RP.regle_machine("Osmoseurs Industriels", "OsI-3000GPD", m, "… 3000 GPD"))
        self.assertEqual(RP.regle_machine("Osmoseurs Industriels", "Osl-6000GPD", m)["ligne"], 1)
        self.assertEqual(RP.groupes_des_machines(m), {"Osmoseurs Industriels"})
        self.assertEqual([r["nom"] for r in RP._regles_machines({"machines": m})],
                         ["Osmoseurs Industriels · débit ≥ 6 000 GPD"])

    def test_ancien_format_sans_conditionnelles(self):
        m = {"groupes": {"Bi-osmose": {"transformee": False, "delais": (4, 7, 14)}}, "articles": {}}
        self.assertEqual(RP.regle_machine("Bi-osmose", "OsI-Bi-800 GPD", m)["delais"], (4, 7, 14))


class TestPhotosDemandees(unittest.TestCase):
    def test_habituelles(self):
        self.assertEqual(CM.photos_demandees([]), list(CM.PHOTOS_DEFAUT))
        self.assertEqual(CM.photos_demandees([None, {"photos": []}]), list(CM.PHOTOS_DEFAUT))

    def test_par_famille_sans_doublon(self):
        armoire = {"photos": ["Armoire ouverte — câblage", "Armoire fermée"]}
        osmoseur = {"photos": ["Machine finie — vue de face", "Armoire fermée", "TDS en marche"]}
        self.assertEqual(CM.photos_demandees([armoire, osmoseur, armoire]),
                         ["Armoire ouverte — câblage", "Armoire fermée", "Machine finie — vue de face", "TDS en marche"])

    def test_famille_sans_photos_reglees_et_une_autre(self):
        self.assertEqual(CM.photos_demandees([{"photos": []}, {"photos": ["Plaque signalétique"]}]),
                         list(CM.PHOTOS_DEFAUT) + ["Plaque signalétique"])

    def test_exigence(self):
        e = CM.exigence_de(["A", "B"])
        self.assertEqual((e["avant"], e["apres"]), (0, 2))
        self.assertEqual([s["champ"] for s in e["slots"]], ["apres", "apres"])
        self.assertEqual(CM.EXIGENCE_PHOTOS["apres"], 3)
