"""Sélection de références d'entretien réelles, sans site ni base de données."""
import unittest
from unittest.mock import patch

import frappe

from customization_app import entretien_articles as E


def article(code, groupe="Filtres T33", **valeurs):
    return frappe._dict({"name": code, "item_name": "Nom réel " + code, "item_group": groupe,
                         "disabled": 0, "has_variants": 0, "image": "/files/" + code + ".jpg", **valeurs})


class TestArticlesParFamille(unittest.TestCase):
    def test_t33_charbon_standard_quick_fit_et_big_sans_resine_ni_mineral(self):
        lignes = [article(code) for code in ("F-T33-C", "F-T33-C-QF", "F-T33-C-B", "F-T33-C-B-QF",
                                             "F-T33-R", "F-T33-M", "F-T33-A")]
        with patch.object(E.frappe, "get_all", return_value=lignes) as lire:
            resultat = E.articles_par_famille({"t33"})
        self.assertEqual(set(resultat), {"F-T33-C", "F-T33-C-QF", "F-T33-C-B", "F-T33-C-B-QF"})
        self.assertEqual(resultat["F-T33-C-QF"].image, "/files/F-T33-C-QF.jpg")
        self.assertEqual(resultat["F-T33-C-QF"].item_name, "Nom réel F-T33-C-QF")
        lire.assert_called_once()

    def test_plusieurs_familles_une_seule_lecture_active_sans_modeles(self):
        lignes = [article("F-T33-C"), article("F-T33-M"), article("F-T33-M-QF"), article("F-T33-A"),
                  article("F-T33-M-ARRETE", disabled=1), article("F-T33-A-MODELE", has_variants=1)]
        with patch.object(E.frappe, "get_all", return_value=lignes) as lire:
            resultat = E.articles_par_famille({"mineral", "alcalin"})
        self.assertEqual(set(resultat), {"F-T33-M", "F-T33-M-QF", "F-T33-A"})
        lire.assert_called_once()
        self.assertEqual(lire.call_args.kwargs["filters"], {"disabled": 0, "has_variants": 0})
        self.assertTrue(lire.call_args.kwargs["or_filters"])

    def test_uv_ne_confond_pas_6_et_60_watts_et_garde_les_puissances_demandees(self):
        lignes = [article(code, "Accessoires UV") for code in
                  ("L-UV-6w", "L-UV-60w", "L-UV-12w", "L-UV-16w", "L-UV-INCONNUE")]
        with patch.object(E.frappe, "get_all", return_value=lignes):
            resultat = E.articles_par_famille({"lampe_uv:6", "lampe_uv:12"})
        self.assertEqual(set(resultat), {"L-UV-6w", "L-UV-12w"})

    def test_porte_filtre_reste_la_reference_exacte(self):
        lignes = [article("C-20'-PP-5m", "Cartouches anti-sédiment"),
                  article("C-20'-PP-1m", "Cartouches anti-sédiment"),
                  article("C-10'-PP-5m", "Cartouches anti-sédiment")]
        with patch.object(E.frappe, "get_all", return_value=lignes) as lire:
            resultat = E.articles_par_famille({"pf:C-20'-PP-5m"})
        self.assertEqual(set(resultat), {"C-20'-PP-5m"})
        self.assertEqual(lire.call_args.kwargs["or_filters"], [["name", "in", ["C-20'-PP-5m"]]])

    def test_prefiltres_et_packs_sans_rajouter_une_piece_non_demandee(self):
        lignes = [article("C-10'-PP-5m", "Cartouches anti-sédiment"),
                  article("QF-10'-UDF", "Cartouches à charbon"),
                  article("C-10'-CTO", "Cartouches à charbon"),
                  article("PF-10'-PP-UDF-CTO", "RO Consommables & Kits d’entretien"),
                  article("P-QF-10'-PP-UDF-CTO", "RO Consommables & Kits d’entretien")]
        with patch.object(E.frappe, "get_all", return_value=lignes):
            resultat = E.articles_par_famille({"pp", "udf", "cto"})
            partiel = E.articles_par_famille({"pp", "udf"})
        self.assertEqual(set(resultat), {a.name for a in lignes})
        self.assertEqual(set(partiel), {"C-10'-PP-5m", "QF-10'-UDF"})

    def test_resines_reelles_sans_confondre_avec_t33_resine(self):
        lignes = [article("R-L", "Consommables & Accessoires"),
                  article("RC-001X7", "Consommables & Accessoires"), article("F-T33-R")]
        with patch.object(E.frappe, "get_all", return_value=lignes):
            self.assertEqual(set(E.articles_par_famille({"resine"})), {"R-L", "RC-001X7"})

    def test_aucune_recherche_pour_vide_membrane_ou_lampe_sans_puissance(self):
        with patch.object(E.frappe, "get_all") as lire:
            for cles in (set(), {"membrane"}, {"lampe_uv"}, {"inconnu"}, {"pf:"}):
                self.assertEqual(E.articles_par_famille(cles), {})
        lire.assert_not_called()


if __name__ == "__main__":
    unittest.main()
