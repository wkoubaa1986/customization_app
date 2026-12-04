"""Fiabilité de paiement (04/12/2026) : qui doit de l'argent n'a pas de bon, un client « à surveiller » n'en reçoit
que de la direction, le bon d'excuse reste donné.

`python -m unittest customization_app.tests.test_fiabilite_paiement` dans le contexte du site (lecture seule).
"""
import unittest
from unittest.mock import patch

import frappe

from customization_app import bons_reduction as B
from customization_app import fiabilite_paiement as FP

RIEN = {"dette": 0, "depuis_jours": None, "relances_dette": 0, "pire_delai": 0, "cheque_le": None, "relances_an": 0,
        "retour": None}


def faits(**k):
    return dict(RIEN, **k)


class TestJuger(unittest.TestCase):
    def test_rien_a_signaler(self):
        self.assertEqual(FP.juger(RIEN)["niveau"], FP.OK)

    def test_il_doit_de_l_argent(self):
        e = FP.juger(faits(dette=145, depuis_jours=75, relances_dette=3))
        self.assertEqual((e["niveau"], e["dette"]), (FP.DETTE, 145.0))
        self.assertEqual(e["raison"], "Ce client doit 145 DT depuis 75 jours (relancé 3 fois).")

    def test_un_arrondi_n_est_pas_une_dette(self):
        self.assertEqual(FP.juger(faits(dette=4.999))["niveau"], FP.OK)
        self.assertEqual(FP.juger(faits(dette=5))["niveau"], FP.DETTE)
        self.assertEqual(FP.juger(faits(dette=12), seuil_dette=20)["niveau"], FP.OK)

    def test_dette_du_jour_bloque_aussi(self):
        e = FP.juger(faits(dette=605, depuis_jours=0))
        self.assertEqual((e["niveau"], e["raison"]), (FP.DETTE, "Ce client doit 605 DT depuis aujourd’hui."))

    def test_age_inconnu(self):
        self.assertEqual(FP.juger(faits(dette=80.5))["raison"], "Ce client doit 80,5 DT.")

    def test_a_regle_trop_tard(self):
        self.assertEqual(FP.juger(faits(pire_delai=60))["niveau"], FP.OK)            # 60 jours : encore dans les temps
        e = FP.juger(faits(pire_delai=98))
        self.assertEqual(e["niveau"], FP.SURVEILLER)
        self.assertIn("a mis 98 jours à régler une dette", e["raison"])
        self.assertEqual(FP.juger(faits(pire_delai=98), jours_retard=120)["niveau"], FP.OK)

    def test_cheque_relances_retour(self):
        self.assertIn("sans provision le 16/09/2026", FP.juger(faits(cheque_le="2026-09-16"))["raison"])
        self.assertEqual(FP.juger(faits(relances_an=2))["niveau"], FP.OK)
        self.assertEqual(FP.juger(faits(relances_an=3))["niveau"], FP.SURVEILLER)
        e = FP.juger(faits(retour="WEB1-008103", relances_an=4))
        self.assertIn("WEB1-008103 livrée puis entièrement retournée", e["raison"])
        self.assertIn("relancé 4 fois", e["raison"])


class TestRefus(unittest.TestCase):
    DETTE = FP.juger(faits(dette=145, depuis_jours=75))
    SURV = FP.juger(faits(pire_delai=98))

    def test_bon_payeur_jamais_refuse(self):
        self.assertIsNone(FP.refus(FP.juger(RIEN), excuse=False, direction=False))

    def test_dette_personne_n_offre_meme_la_direction(self):
        for direction in (False, True):
            self.assertIn("tant que la dette", FP.refus(self.DETTE, excuse=False, direction=direction))

    def test_bon_d_excuse_toujours_donne(self):
        self.assertIsNone(FP.refus(self.DETTE, excuse=True, direction=False))
        self.assertIsNone(FP.refus(self.SURV, excuse=True, direction=False))
        self.assertIn("qu’une fois la dette réglée", FP.avertissement(self.DETTE, excuse=True))

    def test_a_surveiller_la_direction_seulement(self):
        self.assertIn("Seule la direction", FP.refus(self.SURV, excuse=False, direction=False))
        self.assertIsNone(FP.refus(self.SURV, excuse=False, direction=True))
        self.assertTrue(FP.avertissement(self.SURV, excuse=False))
        self.assertEqual(FP.avertissement(FP.juger(RIEN), excuse=False), "")


class TestEtat(unittest.TestCase):
    def test_une_panne_ne_bloque_pas_la_vente(self):
        with patch.object(FP, "faits", side_effect=RuntimeError("base")), patch.object(frappe, "log_error") as journal:
            self.assertEqual(FP.etat("CLIENT")["niveau"], FP.OK)
        journal.assert_called_once()

    def test_seuils_du_reglage(self):
        with patch.object(FP, "faits", return_value=faits(dette=12)):
            self.assertEqual(FP.etat("CLIENT", {"seuil_dette": 20, "jours_retard": 60})["niveau"], FP.OK)
            self.assertEqual(FP.etat("CLIENT", {})["niveau"], FP.DETTE)

    def test_sans_client(self):
        self.assertEqual(FP.etat(None)["niveau"], FP.OK)


class TestBonEtDette(unittest.TestCase):
    """Le bon d'un client qui doit de l'argent attend : rien n'est promis à l'écran du technicien."""
    DETTE = {"niveau": FP.DETTE, "raison": "Ce client doit 80 DT depuis 118 jours.", "dette": 80.0}

    def test_phrase_d_attente(self):
        with patch.object(B, "paiement", return_value=self.DETTE):
            self.assertEqual(B._bon_en_attente("C"), "Ce client doit 80 DT depuis 118 jours. "
                                                     "Son bon de réduction attend que la dette soit réglée.")
        with patch.object(B, "paiement", return_value={"niveau": FP.SURVEILLER, "raison": "…", "dette": 0}):
            self.assertIsNone(B._bon_en_attente("C"))            # « à surveiller » : son bon sert normalement

    def test_refus_selon_le_motif(self):
        with patch.object(FP, "est_direction", return_value=False):
            self.assertTrue(B.refus_paiement("C", B.MOTIF_RELANCE, {}, self.DETTE))
            self.assertIsNone(B.refus_paiement("C", B.MOTIF_EXCUSE, {}, self.DETTE))

    def test_pastille_ma_journee_garde_l_attente(self):
        bons = {"clients": {"C": {"code": "AWXXXXX", "reduction": "10 DT de réduction", "jusquau": "31/12/2026",
                                  "attente": "Ce client doit 80 DT."}}, "commandes": {}}
        p = B.pastille_carte("Open", "M-E-OD", "C", None, bons)
        self.assertEqual((p["attente"], p["deduit"]), ("Ce client doit 80 DT.", False))



class TestDelaiLong(unittest.TestCase):
    """90 jours pour une société et pour un client pro (05/12/2026)."""

    def test_particulier_60_jours(self):
        self.assertFalse(FP.delai_long("Individual", "Individuel"))
        self.assertFalse(FP.delai_long(None, None))

    def test_societe(self):
        self.assertTrue(FP.delai_long("Company", "Individuel"))

    def test_client_pro_meme_fiche_particulier(self):
        self.assertTrue(FP.delai_long("Individual", "Compte Pro"))
        self.assertTrue(FP.delai_long("Individual", "Technicien"))

    def test_groupes_reglables(self):
        self.assertFalse(FP.delai_long("Individual", "Technicien", ["Compte Pro"]))
        self.assertTrue(FP.delai_long("Individual", "Autres", ["Autres"]))
        self.assertFalse(FP.delai_long("Individual", "Compte Pro", []))


class TestIncidentsDeCheque(unittest.TestCase):
    """Un chèque ou une traite sans provision DÉJÀ RÉGULARISÉ (décision du 05/12/2026) : un an, deux ans s'il a mis plus
    de 60 jours à le régler ou s'il a recommencé ; la raison dit le délai et quoi faire."""

    def test_regle_vite_un_an(self):
        v = FP.juger(faits(incidents=[{"le": "2026-09-16", "jours": 8, "age": 80}]))
        self.assertEqual(v["niveau"], FP.SURVEILLER)
        self.assertIn("chèque ou traite sans provision le 16/09/2026, réglé en 8 jours", v["raison"])
        self.assertIn("depuis un an", v["raison"])
        self.assertTrue(v["raison"].endswith("Préférer espèces, carte ou virement."))
        self.assertEqual(FP.juger(faits(incidents=[{"le": "2025-09-16", "jours": 8, "age": 400}]))["niveau"], FP.OK)

    def test_regle_tard_deux_ans(self):
        v = FP.juger(faits(incidents=[{"le": "2025-09-16", "jours": 75, "age": 400}]))
        self.assertEqual(v["niveau"], FP.SURVEILLER)
        self.assertIn("réglé en 75 jours", v["raison"])
        self.assertNotIn("depuis un an", v["raison"])
        self.assertEqual(FP.juger(faits(incidents=[{"le": "2024-09-16", "jours": 75, "age": 800}]))["niveau"], FP.OK)
        # 60 jours pile : ce n'est pas « plus de 60 »
        self.assertEqual(FP.juger(faits(incidents=[{"le": "2025-09-16", "jours": 60, "age": 400}]))["niveau"], FP.OK)

    def test_recidive_deux_ans(self):
        v = FP.juger(faits(incidents=[{"le": "2025-06-01", "jours": 5, "age": 550}, {"le": "2025-10-01", "jours": 3, "age": 430}]))
        self.assertEqual(v["niveau"], FP.SURVEILLER)
        self.assertIn("2 chèques ou traites sans provision en deux ans, le dernier le 01/10/2025, réglé en 3 jours", v["raison"])

    def test_delai_inconnu_et_jour_meme(self):
        self.assertIn("sans provision le 16/09/2026 ;", FP.juger(faits(incidents=[{"le": "2026-09-16", "jours": None, "age": 10}],
                                                                        relances_an=3))["raison"].replace(".", " ;"))
        self.assertIn("réglé le jour même", FP.juger(faits(incidents=[{"le": "2026-09-16", "jours": 0, "age": 10}]))["raison"])

    def test_incidents_retenus_du_plus_recent(self):
        r = FP.incidents_retenus([{"le": "2025-06-01", "jours": 5, "age": 550}, {"le": "2026-10-01", "jours": 3, "age": 60},
                                  {"le": "2023-01-01", "jours": 90, "age": 1000}])
        self.assertEqual([i["age"] for i in r], [60, 550])
        self.assertEqual(FP.incidents_retenus(None), [])



if __name__ == "__main__":
    unittest.main()
