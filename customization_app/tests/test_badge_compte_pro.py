"""Une dette reconnue sur commande ne devient pas une échéance inventée."""
from datetime import date
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from customization_app import badge_compte_pro as B


REGLE = {"jours_dette": 15, "jours_echeance": 90}
CONFIG = {"groupes": {"Compte Pro": REGLE}, "accords": {}, "defaut": None}
JOUR = date(2026, 12, 10)


def source(couvertures=None):
    couvertures = couvertures or []
    return {"commande": "SO", "client": "C", "total": 100, "fifo_fiable": True,
            "livraisons": [{"bl": "BL", "jour": "2026-11-01", "montant": 100}],
            "couvertures": couvertures, "dettes": [{"piece": "DETTE", "montant": 101 - sum(c["montant"] for c in couvertures)}]}


def ventilation(non_datee=101, dates=None):
    dates = dates or []
    total = non_datee + sum(l["montant"] for l in dates)
    return {"commande": "SO", "client": "C", "total": total, "livree": total,
            "livree_non_datee": non_datee, "non_livree": 0, "a_rapprocher": 0,
            "anomalies": [], "livraisons": dates, "affectations_commandes": [
                {"commande": "SO", "piece": "DETTE", "montant": non_datee,
                 "methode": "commande_ttc_rapprochee", "preuve": "TTC rapproché"}]}


class TestDetteReconnueSansDate(TestCase):
    def test_reliquat_non_date_ne_cree_pas_un_retard_ancien(self):
        termes, doute = B.evaluer_vente(source(), lambda _: REGLE, {}, JOUR, ventilation())
        self.assertTrue(doute)
        self.assertEqual(sum(t["ouvert"] for t in termes), 0)
        self.assertEqual(sum(t["tardif"] for t in termes), 0)
        self.assertEqual(sum(t["reste"] for t in termes), 0)
        resultat = B.classer(termes, 0, doute, 101, JOUR, non_datee=101)
        self.assertEqual(resultat["badge"], B.RAPPROCHER)
        self.assertIn("101.000 DT", resultat["detail"])
        self.assertNotIn("dans le délai", resultat["detail"])

    def test_paiement_generique_ne_reconstitue_pas_une_date_pour_reliquat(self):
        couverture = {"piece": "PE", "jour": "2026-12-01", "montant": 50, "cibles": []}
        pieces = {"PE": frappe._dict(mode_of_payment="Espèces")}
        termes, doute = B.evaluer_vente(source([couverture]), lambda _: REGLE, pieces, JOUR,
                                      ventilation(non_datee=51))
        self.assertTrue(doute)
        self.assertEqual(sum(t["tardif"] for t in termes), 0)

    def test_paiement_natif_tardif_reste_prouve(self):
        couverture = {"piece": "PE", "jour": "2026-12-01", "montant": 50, "cibles": ["BL"]}
        pieces = {"PE": frappe._dict(mode_of_payment="Espèces")}
        termes, doute = B.evaluer_vente(source([couverture]), lambda _: REGLE, pieces, JOUR,
                                      ventilation(non_datee=51))
        self.assertEqual(sum(t["tardif"] for t in termes), 50)
        self.assertEqual(sum(t["ouvert"] for t in termes), 0)
        self.assertEqual(B.classer(termes, 0, doute, 51, JOUR, non_datee=51)["badge"], "À surveiller")

    def test_solde_prouve_et_paiement_tardif_sur_meme_echeance_un_seul_incident(self):
        couverture = {"piece": "PE", "jour": "2026-12-01", "montant": 50, "cibles": ["BL"]}
        vente = source([couverture])
        v = ventilation(non_datee=1, dates=[{"bl": "BL", "jour": "2026-11-01", "montant": 50, "piece": "DETTE"}])
        termes, _ = B.evaluer_vente(vente, lambda _: REGLE, {"PE": frappe._dict(mode_of_payment="Espèces")}, JOUR, v)
        ouvertes = B.echeances_ouvertes_rapprochees(vente, CONFIG, None, JOUR, v)
        fusion = B._fusionner_echeances(termes + ouvertes)
        self.assertEqual(len(fusion), 1)
        self.assertEqual((fusion[0]["tardif"], fusion[0]["ouvert"]), (100, 50))
        self.assertEqual(B.classer(fusion, 0, True, 51, JOUR, non_datee=1)["badge"], B.RETARD)

    def test_echeances_ouvertes_ne_contiennent_pas_la_part_non_datee(self):
        v = ventilation(non_datee=34.720)
        self.assertEqual(B.echeances_ouvertes_rapprochees(source(), CONFIG, None, JOUR, v), [])
        self.assertEqual(v["livraisons"], [])
        self.assertEqual(v["livree"], 34.720)

    def test_impaye_et_perte_restant_prioritaires(self):
        for impaye, perte in ((10, 0), (0, 10)):
            with self.subTest(impaye=impaye, perte=perte):
                self.assertEqual(B.classer([], impaye, True, 100, JOUR, perte=perte, non_datee=34.720)["badge"],
                                 "Attention impayé")

    def test_meme_un_petit_reliquat_non_date_demande_verification(self):
        self.assertEqual(B.classer([], 0, False, 1, JOUR, non_datee=1)["badge"], B.RAPPROCHER)

    def test_facture_mensuelle_echue_garde_son_retard_independant(self):
        facture = frappe._dict(name="INV", posting_date="2026-10-01", due_date="2026-11-01")
        source_non_datee = source()
        source_non_datee["dettes"][0]["montant"] = 34.720
        db = MagicMock()
        db.sql_list.return_value = ["SO"]
        db.sql.return_value = [("INV", "SO-MENSUELLE", 100)]

        def lire(doctype, **kwargs):
            if doctype == "Sales Invoice":
                return [facture]
            if doctype == "Bank Account":
                return []
            raise AssertionError(doctype)

        with patch.object(frappe, "db", db), patch.object(frappe, "get_all", side_effect=lire), \
             patch("customization_app.api._repartition_par_compte", return_value={"total": 54.720}), \
             patch("customization_app.fiabilite_paiement.titres_rejetes", return_value=(0, 0, [])), \
             patch("customization_app.rapport_prime._dettes_ouvertes", return_value={"SO": {"montant": 34.720}}), \
             patch.object(B.PP, "regles", return_value=CONFIG), \
             patch.object(B, "accords_valides", return_value={}), \
             patch.object(B, "lire_commandes", return_value={"SO": source_non_datee}), \
             patch.object(B, "_ventilation_ouverte", return_value=ventilation(non_datee=34.720)), \
             patch.object(B, "lire_factures", return_value={"INV": {"etat": "hors", "montant_hors": 20,
                 "premier_retard": "2026-11-01", "limite": "2026-11-01", "montant_retard_total": 20,
                 "solde": 20, "retard": 39}}):
            resultat = B.paiement("C", JOUR)
        self.assertEqual(resultat["badge"], B.RETARD)
        self.assertIn("Solde en retard de 20.000 DT", resultat["detail"])
        self.assertIn("34.720 DT affectés", resultat["detail"])
        db.set_value.assert_not_called()
        db.commit.assert_not_called()
