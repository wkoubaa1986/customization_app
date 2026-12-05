"""Contrôle PPM et références réellement vendues dans les ensembles, sans site ni base."""

import unittest
from unittest.mock import Mock, patch

from customization_app import pieces_a_changer as P


REGLES = {p["cle"]: dict(p) for p in P.DEFAUT_PIECES}


def mesure(valeur, **champs):
    return {"valeur": valeur, "unite": "ppm", "point": "eau_produite", **champs}


class TestControleMembrane(unittest.TestCase):
    def test_seuil_strict_superieur_a_200(self):
        for valeur, attendu in ((0, False), (199, False), (200, False), (200.01, True), (201, True)):
            with self.subTest(valeur=valeur):
                self.assertEqual(P.remplacement_membrane_autorise(mesure(valeur)), attendu)

    def test_aucune_valeur_ambigue_non_finie_ou_sans_unite_et_point(self):
        invalides = [None, "Tds 235", 235, {}, mesure(None), mesure("235"), mesure(True),
                     mesure(float("nan")), mesure(float("inf")), mesure(float("-inf")), mesure(-235),
                     mesure(235, unite="µS/cm"), mesure(235, point="eau_brute"),
                     {"valeur": 235, "unite": "ppm"}, {"valeur": 235, "point": "eau_produite"}]
        for valeur in invalides:
            with self.subTest(valeur=valeur):
                self.assertFalse(P.remplacement_membrane_autorise(valeur))

    def test_membrane_ancienne_reste_controle_sans_date_de_remplacement(self):
        evenements = [{"date": "2020-01-01", "code": "M-75-DF", "achat": {"membrane"}, "machine": None}]
        regles = {**REGLES, "membrane": {**REGLES["membrane"], "intervalle_mois": 1,
                                         "message": "Ancien remplacement tous les mois"}}
        piece = P.calculer(evenements, regles, "2026-12-04")[0]
        self.assertEqual((piece["statut"], piece["echeance"], piece["intervalle_mois"], piece["retard_jours"]),
                         ("controle", "", 0, 0))
        self.assertEqual((piece["depuis"], piece["article_depart"], piece["origine"]),
                         ("2020-01-01", "M-75-DF", "achat"))
        self.assertEqual(piece["type_suivi"], "controle_ppm")
        self.assertTrue(piece["changement_conditionnel"])
        self.assertFalse(piece["remplacement_autorise"])
        self.assertIsNone(piece["mesure_ppm"])
        self.assertEqual(piece["action"], "controler_ppm")
        self.assertEqual(piece["message"], P.MESSAGE_MEMBRANE)
        self.assertEqual(P.texte_court([piece]), "")

    def test_regroupement_et_tri_gardent_les_controles_apres_les_pieces_datees(self):
        evenements = [{"date": "2026-01-01", "code": "PACK", "achat": {"pp", "udf", "cto", "membrane"},
                       "machine": None}]
        pieces = P.regrouper(P.calculer(evenements, REGLES, "2026-12-04"))
        self.assertEqual(pieces[-1]["cle"], "membrane")
        self.assertEqual(set(pieces[0]["membres"]), {"pp", "udf", "cto"})
        self.assertIn("Pack filtre", P.texte_court(pieces))
        self.assertNotIn("Membrane", P.texte_court(pieces))

    def test_calcul_en_lot_propage_le_controle_sans_lecture_de_rapport(self):
        evenements = {"CLIENT": [{"date": "2020-01-01", "code": "M-75-DF", "achat": {"membrane"},
                                 "machine": None}]}
        with patch.object(P.frappe, "db", Mock()) as db, \
                patch.object(P, "_groupes_b2b", return_value=set()), \
                patch.object(P, "regles", return_value=REGLES), \
                patch.object(P, "evenements_par_client", return_value=(evenements, {})):
            db.sql.return_value = [("CLIENT", "Particulier")]
            resultat = P.pour_clients(["CLIENT"], "2026-12-04")["CLIENT"]
        self.assertEqual(resultat["pieces"][0]["statut"], "controle")
        self.assertFalse(resultat["detail"][0]["remplacement_autorise"])
        self.assertEqual(resultat["texte"], "")


class TestReferencesEmballages(unittest.TestCase):
    def test_pack_garde_composant_historique_exact_et_ignore_autre_date(self):
        lignes = [P.frappe._dict(customer="CLIENT", d="2025-01-01", ligne="L-ANCIENNE", item_code="P-E-2-AN",
                                item_name="Pack", item_group="RO Consommables & Kits d’entretien"),
                  P.frappe._dict(customer="CLIENT", d="2026-01-01", ligne="L-RECENTE", item_code="P-E-2-AN",
                                item_name="Pack", item_group="RO Consommables & Kits d’entretien"),
                  P.frappe._dict(customer="CLIENT", d="2024-01-01", ligne="L-MACHINE", item_code="AP-MACHINE",
                                item_name="Osmoseur", item_group="RO domestique avec pompe")]
        emballes = [P.frappe._dict(ligne="L-ANCIENNE", item_code="F-T33-C", item_name="T33 ancien", item_group="Filtres T33"),
                    P.frappe._dict(ligne="L-RECENTE", item_code="F-T33-C-QF", item_name="T33 exact", item_group="Filtres T33"),
                    P.frappe._dict(ligne="L-MACHINE", item_code="F-T33-M", item_name="Minéral posé", item_group="Filtres T33")]
        with patch.object(P.frappe, "db", Mock()) as db:
            db.sql.side_effect = [lignes, emballes, []]
            evenements, noms = P.evenements_par_client(["CLIENT"])
        self.assertEqual(len(db.sql.call_args_list), 3)  # Seulement commandes, emballages historiques et échéanciers.
        resultat = {p["cle"]: p for p in P.calculer(evenements["CLIENT"], REGLES, "2026-12-04", noms)}
        self.assertEqual(resultat["t33"]["article_depart"], "P-E-2-AN")
        self.assertEqual(resultat["t33"]["articles_reference"], ["F-T33-C-QF"])
        self.assertNotIn("F-T33-C", resultat["t33"]["articles_reference"])
        self.assertEqual(resultat["mineral"]["articles_reference"], ["F-T33-M"])
        self.assertEqual(resultat["mineral"]["origine"], "pose")

    def test_achat_direct_recent_ne_recupere_pas_composant_d_un_ancien_pack(self):
        evenements = [{"date": "2025-01-01", "code": "PACK", "achat": {"t33"}, "machine": None,
                       "articles_par_piece": {"t33": ["F-T33-C-QF"]}},
                      {"date": "2026-01-01", "code": "F-T33-C", "achat": {"t33"}, "machine": None}]
        piece = P.calculer(evenements, REGLES, "2026-12-04")[0]
        self.assertEqual(piece["article_depart"], "F-T33-C")
        self.assertEqual(piece["articles_reference"], [])


if __name__ == "__main__":
    unittest.main()
