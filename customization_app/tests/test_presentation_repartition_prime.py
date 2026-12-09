"""Répartition courante : coefficients, pertes, blocage et attentes distincts."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from customization_app.presentation_repartition_prime import repartir


def ligne(trimestre="Q3", prime=10, **kw):
    return {"commande": "SO1", "trimestre": trimestre, "prime": prime,
            "montants_commande": {"ttc": 500}, **kw}


def trimestres(**kw):
    return [{"code": f"Q{i}", "coefficient": 100, "ouvert": True, **kw} for i in range(1, 5)]


class TestPresentationRepartitionPrime(unittest.TestCase):
    def setUp(self):
        rounding = patch("frappe.get_system_settings", return_value="Banker's Rounding")
        rounding.start()
        self.addCleanup(rounding.stop)

    def test_origine_complement_et_retour_une_fois_avec_coefficient(self):
        ls = [ligne("Q1", 10), ligne("Q3", 5, complement={"part": .5}),
              ligne("Q3", -2, retour="RET1", type="Retour")]
        source = deepcopy(ls)
        r = repartir(ls, trimestres(), {"Q3": {"coefficient": 50}})["SO1"]
        self.assertEqual(ls, source)
        self.assertEqual(r["ttc"], 500)
        self.assertEqual([(t["code"], t["prime_brute"], t["prime_comptee"]) for t in r["trimestres"]],
                         [("Q1", 10, 10), ("Q3", 3, 1.5)])
        self.assertEqual(r["total_compte"], 11.5)

    def test_deduction_totale_une_fois_et_apres_coefficient(self):
        info = {"actionnable": True, "decision": "deduire_perte", "deduction": 91.175,
                "trimestre_decision": "Q4"}
        ls = [ligne("Q3", 78.55, decision_perte=dict(info, actionnable=False)),
              ligne("Q4", 0, type="Perte", decision_perte=info),
              ligne("Q4", 0, type="Perte", decision_perte=deepcopy(info))]
        r = repartir(ls, trimestres(), {"Q3": {"coefficient": 50}, "Q4": {"coefficient": 80}})["SO1"]
        self.assertEqual([t["ajustement_perte"] for t in r["trimestres"]], [0, -91.175])
        self.assertEqual(r["total_compte"], -51.9)
        self.assertEqual(r["decision_perte"], info)

    def test_credit_confirme_et_perte_de_vente_ancienne(self):
        for deduction, attendu in ((-12.5, 12.5), (175, -175)):
            ls = [ligne("Q2", 0, type="Perte", prime_anterieure=20,
                        decision_perte={"actionnable": True, "deduction": deduction, "trimestre_decision": "Q2"})]
            r = repartir(ls, trimestres(coefficient=30))["SO1"]
            self.assertEqual(r["total_compte"], attendu)
            self.assertEqual(r["trimestres"][0]["prime_brute"], 0)

    def test_blocage_separe_du_live_et_retours_signes(self):
        ls = [ligne("Q3", 0, blocage_perte={"prime": 20, "attente": {"prime": 80}}),
              ligne("Q3", 0, type="Retour", blocage_perte={"prime": -5}),
              ligne("Q3", 0, type="Perte", decision_perte={"actionnable": True, "bloquee": True, "deduction": 0})]
        r = repartir(ls, trimestres(coefficient=50))["SO1"]
        self.assertEqual((r["total_compte"], r["prime_bloquee"], r["prime_attente"]), (0, 15, 0))
        self.assertTrue(r["montants_attente_avant_coefficient"])

    def test_attente_livraison_reglement_verification_et_reports(self):
        ls = [ligne(prime=0, attente={"prime": 60, "etat": "a_verifier", "prime_livraison": 10,
                                     "prime_reglement": 20, "prime_a_verifier": 30}),
              ligne(prime=0, attente={"prime": 100, "etat": "reportee", "annee": 2027}),
              ligne(prime=0, attente={"prime": 5, "etat": "a_verifier"}),
              ligne(prime=0, attente={"prime": 7, "etat": "attente"})]
        r = repartir(ls, trimestres(coefficient=10))["SO1"]
        self.assertEqual((r["prime_attente"], r["prime_a_verifier"]), (37, 35))
        self.assertEqual(r["total_compte"], 0)

    def test_trimestre_futur_exclu_total_actif_et_ligne_hors_annee_ignoree(self):
        ts = trimestres()
        ts[-1]["ouvert"] = False
        ls = [ligne("Q3", 10), ligne("Q4", 20, attente={"prime": 7, "etat": "attente"}),
              ligne(None, 999, commande="SO-HORS", decision_perte={"actionnable": True, "deduction": 999})]
        out = repartir(ls, ts)
        self.assertNotIn("SO-HORS", out)
        r = out["SO1"]
        self.assertEqual((r["total_compte"], r["total_compte_tous_trimestres"], r["prime_attente"]), (10, 30, 0))
        self.assertFalse(r["trimestres"][-1]["ouvert"])
        self.assertEqual(r["trimestres"][-1]["prime_attente"], 7)

    def test_arrete_signale_sans_fabriquer_ventilation_historique(self):
        ts = trimestres()
        ts[2].update(coefficient=25, validation={"name": "ARRETE-Q3", "montant": 999, "calcul_actuel": 10})
        avant = deepcopy(ts)
        r = repartir([ligne(prime=20)], ts, {"Q3": {"coefficient": 50}})["SO1"]
        t = r["trimestres"][0]
        self.assertEqual((t["coefficient"], t["prime_comptee"]), (50, 10))
        self.assertTrue(t["calcul_arrete"])
        self.assertTrue(r["calcul_arrete"])
        self.assertEqual(t["arrete"]["name"], "ARRETE-Q3")
        t["arrete"]["name"] = "MODIFIE"
        self.assertEqual(ts, avant)
        self.assertEqual(repartir([ligne(prime=20)], ts)["SO1"]["total_compte"], 5)

    def test_ttc_inconnu_ou_incoherent_ne_devient_pas_somme_des_fragments(self):
        r = repartir([ligne(montants_commande={})], trimestres())["SO1"]
        self.assertIsNone(r["ttc"])
        r = repartir([ligne(), ligne("Q4", montants_commande={"ttc": 501})], trimestres())["SO1"]
        self.assertIsNone(r["ttc"])
        self.assertTrue(r["ttc_a_verifier"])

    def test_montant_non_fini_refuse_et_lecture_repetee_stable(self):
        for value in (float("nan"), float("inf"), "incorrect", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                repartir([ligne(prime=value)], trimestres())
        ls = [ligne()]
        self.assertEqual(repartir(ls, trimestres()), repartir(ls, trimestres()))
        self.assertTrue(repartir(ls, trimestres())["SO1"]["arrondi_par_commande"])

