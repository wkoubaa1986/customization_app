"""Aperçu des trois choix : effet trimestriel et assiette annuelle cohérents."""
from copy import deepcopy
from contextlib import ExitStack
import unittest
from unittest.mock import patch

import frappe
from customization_app import rapport_prime as RP
from customization_app import traitement_pertes_prime as TP


class TestChoixPertePrime(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("frappe.get_system_settings", return_value="Banker's Rounding"))
        self.stack.enter_context(patch.object(RP, "_verifier_acces"))
        self.config = {"paliers": {"EMP": {2026: [(0, None, 10)]}},
                       "modes": {"EMP": RP.MODE_VENTES}, "pertes_decision_direction": True}
        self.stack.enter_context(patch.object(RP, "_config", return_value=self.config))
        self.decisions, self.coefs = {}, {}
        self.stack.enter_context(patch("customization_app.decision_perte_prime.lire_decisions", side_effect=lambda *a: self.decisions))
        self.stack.enter_context(patch.object(RP, "_coefficients", side_effect=lambda *a: self.coefs))
        self.actifs = []
        self.stack.enter_context(patch("customization_app.arrete_prime._actifs", side_effect=lambda *a: self.actifs))
        self.stack.enter_context(patch("customization_app.arrete_prime.appliquer", side_effect=lambda e, a, s: s))
        self.perte = {"montant": 175, "jour": "2026-07-31", "source_empreinte": "test", "justificatifs": []}
        self.lignes = [
            {"commande": "AUTRE", "trimestre": "Q3", "ht_e": 1000, "prime": 97.214},
            {"commande": "SO", "trimestre": "Q3", "ht_e": 139.3, "prime": 2.786,
             "type": "", "perte": self.perte},
            {"commande": "SO", "trimestre": "Q3", "ht_e": 0, "prime": 0, "type": "Perte",
             "perte": self.perte, "part": 1, "taux": .02,
             "montants_commande": {"ttc": 440, "ht_eligible": 231.258}}]
        self.detail = {"employee_name": "Test", "lignes": self.lignes}
        self.recalculer()
        self.stack.enter_context(patch.object(RP, "_detail_employe", return_value=self.detail))

    def recalculer(self):
        TP.attacher(self.lignes, self.decisions)
        coefs = {q: v for (e, q), v in self.coefs.items() if e == "EMP"}
        s = RP._synthese(self.lignes, [], "Q4", coefs=coefs,
                        annuelle=RP._annuelle("EMP", 2026, self.lignes, self.config))
        self.detail.update(TP.appliquer(self.lignes, coefs, s))

    def test_trois_choix_et_annuelle_sans_double_ajout(self):
        avant = deepcopy(self.lignes)
        apercu = RP._contexte_decision_perte("EMP", 2026, "SO")
        choix = {c["code"]: c for c in apercu["choix"]}
        self.assertEqual(list(choix), ["ht_moins_perte", "annuler_prime", "deduire_perte"])
        premier = choix["ht_moins_perte"]
        self.assertEqual((premier["prime_cible"], premier["deduction"], premier["montant_apres"]),
                         (1.125, 1.661, 98.339))
        self.assertEqual((premier["base_annuelle"], premier["base_annuelle_apres"], premier["prime_annuelle_apres"]),
                         (56.258, 1056.258, 105.626))
        self.assertEqual(choix["annuler_prime"]["montant_apres"], 97.214)
        self.assertEqual(choix["deduire_perte"]["montant_apres"], -77.786)
        self.assertEqual((choix["deduire_perte"]["deduction"], choix["deduire_perte"]["prime_cible"]), (177.786, 0))
        self.assertEqual(premier["total_primes_avant"], 97.214)
        self.assertEqual([c["variation_totale"] for c in choix.values()], [1.125, 0, -175])
        for code in ("annuler_prime", "deduire_perte"):
            self.assertEqual(choix[code]["base_annuelle"], 0)
            self.assertEqual(choix[code]["base_annuelle_apres"], 1000)
            self.assertEqual(choix[code]["prime_annuelle_apres"], 100)
        self.assertEqual(self.lignes, avant, "L'aperçu ne décide pas à la place de la direction")

    def test_remplacer_decision_repart_du_total_sans_ancienne_deduction(self):
        # L'ancienne sémantique reste figée jusqu'à une nouvelle confirmation.
        self.decisions["SO"] = {"decision": "deduire_perte", "source_empreinte": "test", "trimestre": "Q3",
                                "deduction_montant": 175, "base_annuelle_montant": 0, "prime_cible_montant": 2.786}
        self.recalculer()
        c = RP._contexte_decision_perte("EMP", 2026, "SO")["choix"][0]
        self.assertEqual((c["montant_avant"], c["montant_apres"]), (100, 98.339))
        self.assertEqual(c["total_primes_avant"], -75)

    def test_ufuk_apercu_depuis_total_bloque_retire_51_900(self):
        self.perte["montant"] = 51.9
        self.lignes[0]["prime"] = 6634.796
        self.lignes[1]["blocage_perte"]["prime"] = 39.275
        self.lignes[1]["blocage_perte"]["ht_e"] = 1963.745
        self.recalculer()
        avant = deepcopy(self.lignes)
        c = RP._contexte_decision_perte("EMP", 2026, "SO")["choix"][2]
        self.assertEqual((c["total_primes_avant"], c["total_primes_apres"], c["variation_totale"]),
                         (6634.796, 6582.896, -51.9))
        self.assertEqual((c["deduction"], c["prime_cible"], c["base_annuelle"]), (91.175, 0, 0))
        self.assertEqual(self.lignes, avant)

    def test_arrete_annuel_concerne_meme_si_trimestre_ouvert(self):
        self.actifs.append({"periode": "Annuelle", "name": "ARRETE-ANNUEL"})
        c = RP._contexte_decision_perte("EMP", 2026, "SO")
        self.assertEqual(c["periodes_affectees"], ["Q3", "Annuelle"])
        self.assertEqual(c["periodes_bloquees"], self.actifs)

    def test_prime_cible_avec_coefficient_et_part_deja_dans_taux(self):
        self.lignes[-1].update(part=.25, taux=.005)
        self.coefs[("EMP", "Q3")] = {"coefficient": 50}
        self.recalculer()
        c = RP._contexte_decision_perte("EMP", 2026, "SO")["choix"][0]
        self.assertEqual(c["prime_cible"], .141)
        self.assertEqual(c["base_annuelle"], 14.064)

    def test_sans_bareme_annuel_choix_trimestriels_disponibles(self):
        self.config.pop("paliers")
        c = RP._contexte_decision_perte("EMP", 2026, "SO")
        self.assertFalse(c["annuelle"]["disponible"])
        self.assertIsNone(c["choix"][0]["prime_annuelle_apres"])
        self.assertEqual(c["choix"][0]["prime_cible"], 1.125)

    def test_deblocage_dans_trimestre_origine_et_controle_de_validation(self):
        self.lignes[1]["trimestre"] = "Q2"
        self.recalculer()
        self.actifs.append({"periode": "Q2", "name": "ARRETE-ORIGINE"})
        c = RP._contexte_decision_perte("EMP", 2026, "SO")
        self.assertEqual(c["periodes_affectees"], ["Q2", "Q3", "Annuelle"])
        self.assertEqual(c["periodes_bloquees"], self.actifs)
        self.assertEqual(c["choix"][0]["trimestres"], [
            {"code": "Q2", "montant_avant": 0, "montant_apres": 2.786, "variation": 2.786},
            {"code": "Q3", "montant_avant": 97.214, "montant_apres": 95.553, "variation": -1.661}])
        self.assertEqual(self.detail["trimestres"][1]["controle"]["nb_a_verifier"], 1)

    def test_apercu_recalcule_arrondi_global_du_trimestre(self):
        self.lignes[0]["prime"] = 1.001
        self.lignes[1]["blocage_perte"]["prime"] = 1.001
        self.coefs[("EMP", "Q3")] = {"coefficient": 50}
        self.recalculer()
        c = RP._contexte_decision_perte("EMP", 2026, "SO")["choix"][0]
        self.assertEqual((c["total_primes_avant"], c["total_primes_apres"]), (.5, 1.064))
        self.assertEqual(c["variation_totale"], .564)


if __name__ == "__main__":
    unittest.main()
