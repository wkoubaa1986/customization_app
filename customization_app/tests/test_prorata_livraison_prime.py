"""Prorata acquis : minimum des cumuls datés, sans double réduction."""

from copy import deepcopy
import unittest

from customization_app.prorata_livraison_prime import combiner


def reglement(jour, part, total=1000, cle=None):
    return {"payee_le": jour, "part": part, "montant": total * part,
            "cle": cle or f"Q{(int(jour[5:7]) - 1) // 3 + 1}"}


def paiement(*parts, total=1000, **extra):
    return dict({"parts": list(parts), "total": total, "attente": 0, "a_verifier": 0,
                 "part_a_verifier": 0, "du": 0, "prevue_le": None}, **extra)


def livraison(*evenements, fiable=True):
    return {"part_livree": evenements[-1][1] if evenements else 0, "fiable": fiable,
            "evenements": [{"jour": jour, "part_livree_cumulee": part, "montant": part * 1000}
                           for jour, part in evenements]}


class TestProrataLivraisonPrime(unittest.TestCase):
    def test_wwf_montant_livre_inclut_installation_sans_timbre(self):
        q = paiement(reglement("2026-08-03", 1, total=13051), total=13051)
        s = livraison(("2026-08-21", 11310 / 13050))
        out = combiner(q, s, 2026)
        self.assertAlmostEqual(out["parts"][0]["part"], 13 / 15)
        self.assertAlmostEqual(out["part_attente_livraison"], 2 / 15)
        self.assertAlmostEqual(out["attente"], 2 / 15)
        self.assertEqual(out["part_attente_reglement"], 0)
        self.assertEqual(out["parts"][0]["payee_le"], "2026-08-21")
        self.assertEqual(out["parts"][0]["declencheur"], "livraison")

    def test_moitie_payee_et_moitie_livree_donnent_moitie_pas_quart(self):
        out = combiner(paiement(reglement("2026-05-01", .5)),
                       livraison(("2026-05-02", .5)), 2026)
        self.assertEqual(out["parts"][0]["part"], .5)
        self.assertEqual(out["parts"][0]["montant"], 500)
        self.assertEqual((out["attente"], out["part_attente_livraison"], out["part_attente_reglement"]), (.5, .5, 0))

    def test_prepaiement_q2_livraison_q3_reconnu_q3(self):
        out = combiner(paiement(reglement("2026-06-10", 1)),
                       livraison(("2026-07-12", 1)), 2026)
        self.assertEqual(out["parts"], [{"cle": "Q3", "part": 1, "montant": 1000,
                                         "payee_le": "2026-07-12", "declencheur": "livraison"}])

    def test_livraison_q2_paiement_q3_reconnu_q3(self):
        out = combiner(paiement(reglement("2026-07-12", 1)),
                       livraison(("2026-06-10", 1)), 2026)
        self.assertEqual(out["parts"][0]["cle"], "Q3")
        self.assertEqual(out["parts"][0]["declencheur"], "reglement")

    def test_acompte_q2_solde_q3_et_livraison_q2_q4(self):
        out = combiner(paiement(reglement("2026-04-01", .5), reglement("2026-07-01", .5)),
                       livraison(("2026-05-01", .3), ("2026-10-01", 1)), 2026)
        self.assertEqual([(p["cle"], p["part"], p["montant"]) for p in out["parts"]],
                         [("Q2", .3, 300), ("Q4", .7, 700)])
        self.assertEqual(out["attente"], 0)

    def test_evenements_meme_jour_declencheur_mixte(self):
        out = combiner(paiement(reglement("2026-04-01", .5)),
                       livraison(("2026-04-01", .5)), 2026)
        self.assertEqual(out["parts"][0]["declencheur"], "livraison_et_reglement")

    def test_agrege_periode_avec_date_et_cause_du_dernier_gain(self):
        out = combiner(paiement(reglement("2026-04-01", .3), reglement("2026-06-05", .7)),
                       livraison(("2026-05-01", 1)), 2026)
        self.assertEqual(out["parts"], [{"cle": "Q2", "part": 1, "montant": 1000,
                                         "payee_le": "2026-06-05", "declencheur": "reglement"}])

    def test_annees_exterieures_conservent_des_cles_entieres(self):
        out = combiner(paiement(reglement("2025-12-01", .2, cle=2025),
                                reglement("2026-04-01", .3), reglement("2027-01-03", .5, cle=2027)),
                       livraison(("2025-12-02", .2), ("2026-05-01", .5), ("2027-02-01", 1)), 2026)
        self.assertEqual([p["cle"] for p in out["parts"]], [2025, "Q2", 2027])
        self.assertEqual(out["parts"][-1]["payee_le"], "2027-02-01")
        self.assertAlmostEqual(sum(p["part"] for p in out["parts"]), 1)

    def test_aucun_droit_sans_reglement_ou_livraison_datee(self):
        cas = [(paiement(), livraison(("2026-05-01", 1))),
               (paiement(reglement("2026-05-01", 1)), {"part_livree": 1, "fiable": True, "evenements": []}),
               (paiement(reglement("2026-05-01", 1)), livraison((None, 1)))]
        for q, s in cas:
            with self.subTest(q=q, s=s):
                out = combiner(q, s, 2026)
                self.assertEqual(out["parts"], [])
                self.assertEqual(out["attente"], 1)

    def test_source_livraison_non_fiable_ne_cree_pas_de_droits(self):
        out = combiner(paiement(reglement("2026-05-01", 1)),
                       livraison(("2026-05-01", 1), fiable=False), 2026)
        self.assertEqual(out["parts"], [])
        self.assertEqual(out["part_livree"], 0)

    def test_doublons_exactement_identiques_ne_comptent_pas_deux_fois(self):
        p = reglement("2026-05-01", .5)
        s = livraison(("2026-05-01", 1))
        s["evenements"].append(deepcopy(s["evenements"][0]))
        out = combiner(paiement(p, deepcopy(p)), s, 2026)
        self.assertEqual(out["parts"][0]["part"], .5)
        self.assertEqual(out["part_attente_reglement"], .5)

    def test_cumuls_plafonnes_a_un_et_livraisons_non_additionnees(self):
        out = combiner(paiement(reglement("2026-04-01", .8), reglement("2026-05-01", .8)),
                       livraison(("2026-04-01", .4), ("2026-05-01", .8), ("2026-06-01", 1.2)), 2026)
        self.assertEqual(out["parts"][0]["part"], 1)
        self.assertEqual(out["parts"][0]["montant"], 1000)
        self.assertEqual(out["attente"], 0)

    def test_attentes_livraison_reglement_et_verification_separees(self):
        q = paiement(reglement("2026-05-01", .3), part_a_verifier=.2, a_verifier=200, du=100)
        out = combiner(q, livraison(("2026-05-01", .8)), 2026)
        self.assertAlmostEqual(out["attente"], .7)
        self.assertAlmostEqual(out["part_attente_livraison"], .2)
        self.assertAlmostEqual(out["part_a_verifier"], .2)
        self.assertAlmostEqual(out["part_attente_reglement"], .3)
        self.assertAlmostEqual(sum(out[k] for k in ("part_attente_livraison", "part_a_verifier", "part_attente_reglement")), out["attente"])

    def test_verification_bornee_a_la_part_livree_non_payee(self):
        q = paiement(reglement("2026-05-01", .3), part_a_verifier=.7, a_verifier=700)
        out = combiner(q, livraison(("2026-05-01", .5)), 2026)
        self.assertAlmostEqual(out["part_a_verifier"], .2)
        self.assertEqual(out["part_attente_reglement"], 0)
        self.assertEqual(out["a_verifier"], 700)

    def test_conserve_metadonnees_et_ne_modifie_aucune_entree(self):
        q = paiement(reglement("2026-05-01", .5), du=12, a_verifier=200, total_inconnu=True,
                     prevue_le="2027-01-01", tolerance_paiement={"montant": 2})
        s = livraison(("2026-06-01", .7))
        avant = deepcopy((q, s))
        out = combiner(q, s, 2026)
        self.assertEqual((q, s), avant)
        for cle in ("du", "a_verifier", "total_inconnu", "prevue_le", "tolerance_paiement"):
            self.assertEqual(out[cle], q[cle])
        out["tolerance_paiement"]["montant"] = 999
        self.assertEqual(q["tolerance_paiement"]["montant"], 2)
        self.assertTrue(out["au_prorata_livraison"])

    def test_total_explicite_et_repli_sur_parts(self):
        q = paiement(reglement("2026-05-01", .5), total=1001)
        s = livraison(("2026-05-01", .5))
        self.assertEqual(combiner(q, s, 2026)["parts"][0]["montant"], 500.5)
        q.pop("total")
        self.assertEqual(combiner(q, s, 2026)["parts"][0]["montant"], 500)

    def test_evenements_tries_sans_reconnaitre_avant_les_deux_preuves(self):
        q = paiement(reglement("2026-10-01", .5), reglement("2026-05-01", .5))
        s = livraison(("2026-06-01", .3), ("2026-11-01", 1))
        s["evenements"].reverse()
        out = combiner(q, s, 2026)
        self.assertEqual([(p["cle"], p["payee_le"]) for p in out["parts"]],
                         [("Q2", "2026-06-01"), ("Q4", "2026-11-01")])

    def test_montant_negatif_de_livraison_ne_reprend_pas_la_prime(self):
        s = livraison(("2026-04-01", 1), ("2026-05-01", 1))
        s["evenements"][1]["montant"] = -100
        out = combiner(paiement(reglement("2026-04-01", 1)), s, 2026)
        self.assertEqual(len(out["parts"]), 1)
        self.assertEqual(out["parts"][0]["part"], 1)
