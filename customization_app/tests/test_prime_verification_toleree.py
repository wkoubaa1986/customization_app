"""Petites primes incertaines : seuil commande, conservation et aucune fausse preuve."""
from copy import deepcopy
import unittest

from customization_app.prime_verification_toleree import appliquer


def vente(commande="SO", prime=.084, ht=4.202, trimestre="Q3", **kw):
    ligne = {"commande": commande, "type": "", "trimestre": trimestre,
        "prime": 4.734, "ht_e": 236.697, "part": 1,
        "montants_commande": {"ttc": 287, "ht_eligible": 241.177},
        "a_verifier": [{"code": "solde_sans_preuve", "montant": 5},
                       {"code": "echeancier_sans_preuve", "montant": 156.922}],
        "attente": {"etat": "a_verifier", "prime": prime, "ht_e": ht,
                    "prime_a_verifier": prime, "ht_a_verifier": ht,
                    "part": .0174216028, "part_a_verifier": .0174216028,
                    "montant_a_verifier": 5, "du": 0, "prevue_le": None},
        "preuves_paiement": {"reglements": [{"piece": "PE1", "montant": 281.669}],
                             "a_verifier": [{"code": "echeancier_sans_preuve", "montant": 156.922}]},
        "part_payee": {"part": .9814254060, "montant": 281.669}, "etat_calcul": "a_verifier"}
    ligne.update(kw)
    return ligne


class TestPrimeVerificationToleree(unittest.TestCase):
    def test_fm_accorde_q3_et_nettoie_complement_sans_doubler(self):
        origine = vente()
        complement = deepcopy(origine)
        complement.update(trimestre="Q4", prime=.006, ht_e=.278, complement={"part": .00115299})
        complement.pop("attente")
        lignes = [origine, complement]
        avant = deepcopy(lignes)
        self.assertIs(appliquer(lignes), lignes)
        self.assertEqual((origine["prime"], origine["ht_e"]), (4.818, 240.899))
        self.assertEqual((complement["prime"], complement["ht_e"]), (.006, .278))
        self.assertEqual(round(sum(l["ht_e"] for l in lignes), 3), 241.177)
        self.assertEqual(round(sum(l["prime"] for l in lignes), 3), 4.824)
        self.assertNotIn("attente", origine)
        self.assertEqual([l["a_verifier"] for l in lignes], [[], []])
        self.assertEqual([l["prime_accordee_automatiquement"]["prime"] for l in lignes], [.084, 0])
        self.assertEqual([l["prime_accordee_automatiquement"]["part"] for l in lignes], [.0174216028, 0])
        self.assertEqual(origine["prime_accordee_automatiquement"]["diagnostics"], avant[0]["a_verifier"])
        for l, ancien in zip(lignes, avant):
            self.assertEqual(l["preuves_paiement"], ancien["preuves_paiement"])
            self.assertEqual(l["part_payee"], ancien["part_payee"])
        apres = deepcopy(lignes)
        appliquer(lignes)
        self.assertEqual(lignes, apres)

    def test_scps_solde_exact_310_plutot_que_perdre_millime(self):
        ligne = vente(prime=.309, ht=15.475)
        ligne.update(prime=.044, ht_e=2.225)
        ligne["attente"]["prime"] = .310
        complement = {"commande": "SO", "trimestre": "Q4", "prime": .150, "ht_e": 7.510}
        appliquer([ligne, complement])
        self.assertEqual((ligne["prime"], ligne["ht_e"]), (.354, 17.7))
        self.assertEqual(round(ligne["prime"] + complement["prime"], 3), .504)
        self.assertNotIn("attente", ligne)
        trace = ligne["prime_accordee_automatiquement"]
        self.assertEqual((trace["prime"], trace["ajustement_arrondi"]), (.310, .001))

    def test_seuil_strict_sur_solde_normalise_et_somme_commande(self):
        for primes in ((1,), (.6, .4), (.6, .5), (1.001,)):
            with self.subTest(primes=primes):
                lignes = [vente(prime=p, trimestre=f"Q{i + 1}") for i, p in enumerate(primes)]
                avant = deepcopy(lignes)
                appliquer(lignes)
                self.assertEqual(lignes, avant)
        ligne = vente(prime=.999)
        ligne["attente"]["prime"] = 1
        avant = deepcopy(ligne)
        appliquer([ligne])
        self.assertEqual(ligne, avant)
        ligne = vente(prime=.999)
        appliquer([ligne])
        self.assertEqual(ligne["prime_accordee_automatiquement"]["prime"], .999)

    def test_fragments_sommes_et_commandes_independantes(self):
        lignes = [vente(prime=.4, trimestre="Q2"), vente(prime=.5, trimestre="Q3"), vente("AUTRE", prime=.8)]
        appliquer(lignes)
        self.assertEqual([l["prime_accordee_automatiquement"]["prime"] for l in lignes], [.4, .5, .8])
        self.assertEqual([l["trimestre"] for l in lignes], ["Q2", "Q3", "Q3"])

    def test_arrondi_somme_ou_credits_a_un_dinar_interdit_octroi(self):
        for primes in ((.9996,), (.4998, .4998), (.3332, .3332, .3332), (.4996, .4996)):
            with self.subTest(primes=primes):
                lignes = [vente(prime=p, trimestre=f"Q{i + 1}") for i, p in enumerate(primes)]
                avant = deepcopy(lignes)
                appliquer(lignes)
                self.assertEqual(lignes, avant)

    def test_meme_objet_present_deux_fois_ne_double_pas_octroi(self):
        ligne = vente(prime=.6)
        appliquer([ligne, ligne])
        self.assertEqual(ligne["prime"], 5.334)

    def test_attentes_reelles_livraison_reglement_et_echeance_conservees(self):
        for supplement in ({"prime_livraison": 2, "ht_livraison": 100},
                           {"prime_reglement": 2, "ht_reglement": 100},
                           {"du": 119, "prevue_le": "2027-01-05"},
                           {"annee": 2027, "payee_le": "2027-01-05"}):
            with self.subTest(supplement=supplement):
                ligne = vente()
                ligne["attente"].update(prime=2.084, ht_e=104.202, part=.5, **supplement)
                appliquer([ligne])
                attente = ligne["attente"]
                self.assertEqual((attente["prime"], attente["ht_e"]), (2, 100))
                self.assertAlmostEqual(attente["part"], .5 - .0174216028)
                self.assertEqual((attente["prime_a_verifier"], attente["ht_a_verifier"], attente["montant_a_verifier"]), (0, 0, 0))
                self.assertEqual(ligne["prime_accordee_automatiquement"]["prime"], .084)
                for champ, valeur in supplement.items():
                    self.assertEqual(attente[champ], valeur)

    def test_aucun_octroi_si_total_prime_ou_ht_inconnus(self):
        for champ in ("ttc", "prime_a_verifier", "ht_a_verifier", "part_a_verifier", "montant_a_verifier"):
            for valeur in (None, "inconnu", float("inf")):
                with self.subTest(champ=champ, valeur=valeur):
                    ligne = vente()
                    (ligne["montants_commande"] if champ == "ttc" else ligne["attente"])[champ] = valeur
                    avant = deepcopy(ligne)
                    appliquer([ligne])
                    self.assertEqual(ligne, avant)
        lignes = [vente(prime=.3), vente(prime=.4)]
        lignes[1]["attente"]["prime_a_verifier"] = None
        avant = deepcopy(lignes)
        appliquer(lignes)
        self.assertEqual(lignes, avant)

    def test_pertes_et_decisions_direction_excluent_toute_commande(self):
        for marque in ({"perte": {"montant": 51.9}}, {"type": "Perte"},
                       {"decision_perte": {"decision": "ht_moins_perte"}},
                       {"blocage_perte": {"prime": .3}}):
            with self.subTest(marque=marque):
                lignes = [vente(), {"commande": "SO", **marque}]
                avant = deepcopy(lignes)
                appliquer(lignes)
                self.assertEqual(lignes, avant)

    def test_retour_intact_vente_prepare_fraction_a_reprendre(self):
        ligne = vente()
        retour = {"commande": "SO", "type": "Retour", "retour": "RET1", "trimestre": "Q4", "prime": -4.824,
                  "ht_e": -241.177, "a_verifier": [{"code": "retour_a_controler"}]}
        avant = deepcopy(retour)
        appliquer([ligne, retour])
        self.assertEqual(retour, avant)
        self.assertNotIn("attente", ligne)
        self.assertAlmostEqual(ligne["prime_accordee_automatiquement"]["part"], .0174216028)

    def test_anomalie_documentaire_ou_sans_trimestre_reste_a_verifier(self):
        for code in ("livraison_partielle", "client_incoherent", "reference_inconnue"):
            ligne = vente()
            ligne["a_verifier"].append({"code": code})
            avant = deepcopy(ligne)
            appliquer([ligne])
            self.assertEqual(ligne, avant)
        ligne = vente(trimestre=None)
        avant = deepcopy(ligne)
        appliquer([ligne])
        self.assertEqual(ligne, avant)

    def test_diagnostic_financier_non_chiffrable_ou_nul_bloque_toute_commande(self):
        for montant in (None, 0, -1, "inconnu", float("inf")):
            with self.subTest(montant=montant):
                lignes = [vente(), {"commande": "SO", "trimestre": "Q4", "prime": .006, "ht_e": .278,
                    "complement": {"part": .001},
                    "a_verifier": [{"code": "echeancier_sans_preuve", "montant": montant}]}]
                avant = deepcopy(lignes)
                appliquer(lignes)
                self.assertEqual(lignes, avant)

    def test_prime_deja_ponderee_pas_de_nouveau_prorata_employe(self):
        ligne = vente(prime=.4, ht=80, part=.25)
        appliquer([ligne])
        self.assertEqual(ligne["prime"], 5.134)
        self.assertEqual(ligne["ht_e"], 316.697)
        self.assertAlmostEqual((ligne["ht_e"] - 236.697) * ligne["part"], 20)


class TestToleranceIntegrationRetours(unittest.TestCase):
    def lignes(self, part_livree, paye):
        import frappe
        from unittest.mock import patch
        from customization_app import rapport_prime as RP
        from customization_app.tests.test_prime_fiabilite import TestPrimeFiabilite
        from customization_app.tests.test_prorata_livraison_integration import suivi_livraison

        suivi = suivi_livraison(("2026-05-20", part_livree))
        preuve = {"reglements": [{"jour": "2026-05-01", "montant": paye, "mode": "Espèces"}]}
        retour = frappe._dict(commande="SO1", retour="RET-1", owner="vendeur@example.invalid",
            customer="C1", customer_name="Client", transaction_date="2026-05-01",
            date_livraison="2026-05-20", date_retour="2026-09-10",
            ttc=-200, ttc_e=-200, ht=-200, ht_e=-200)
        calcul = RP._lignes_employe

        def avec_retour(emp, annee, debut, fin, taux, config):
            with patch.object(RP, "_retours", return_value=[retour]):
                return calcul(emp, annee, debut, fin, taux, dict(config, depuis="2026-01-01"))

        with patch("customization_app.livraisons_prime.lire_commandes", return_value={"SO1": suivi}), \
             patch.object(RP, "_lignes_employe", side_effect=avec_retour):
            lignes = TestPrimeFiabilite()._lignes(preuve, partielle=True, total=1000, ht_eligible=1000)
        return lignes

    def test_retour_reprend_aussi_fraction_accordee_sans_fallback_ancienne_attente(self):
        from customization_app import rapport_prime as RP
        lignes = self.lignes(part_livree=1, paye=980)
        vente = next(l for l in lignes if not l.get("retour"))
        retour = next(l for l in lignes if l.get("retour"))
        self.assertEqual((vente["prime"], vente["ht_e"]), (20, 1000))
        self.assertEqual(vente["prime_accordee_automatiquement"]["prime"], .4)
        self.assertAlmostEqual(vente["prime_accordee_automatiquement"]["part"], .02)
        self.assertNotIn("attente", vente)
        # -4 intégralement repris, y compris les .08 auparavant suspendus.
        self.assertEqual((retour["prime"], retour["ht_e"]), (-4, -200))
        self.assertNotIn("attente", retour)
        self.assertNotIn("prime_accordee_automatiquement", retour)
        self.assertEqual(RP._synthese(lignes, [], "Q4")["total_calcule"], 16)
        self.assertEqual(RP._controle_calcul(lignes), {"nb_a_verifier": 0, "prime_a_verifier": 0, "prime_attente": 0})
        self.assertEqual(vente["preuves_paiement"]["reglements"][0]["montant"], 980)

    def test_livraison_mixte_garde_attente_et_retour_reprend_uniquement_moitie(self):
        from customization_app import rapport_prime as RP
        lignes = self.lignes(part_livree=.5, paye=480)
        vente = next(l for l in lignes if not l.get("retour"))
        retour = next(l for l in lignes if l.get("retour"))
        self.assertEqual((vente["prime"], vente["ht_e"]), (10, 500))
        self.assertEqual(vente["prime_accordee_automatiquement"]["prime"], .4)
        self.assertAlmostEqual(vente["attente"]["part"], .5)
        self.assertEqual((vente["attente"]["prime"], vente["attente"]["prime_livraison"],
                          vente["attente"]["prime_a_verifier"]), (10, 10, 0))
        self.assertEqual((retour["prime"], retour["ht_e"]), (-2, -100))
        self.assertEqual(retour["attente"]["prime"], -2)
        self.assertNotIn("prime_accordee_automatiquement", retour)
        self.assertEqual(RP._synthese(lignes, [], "Q4")["total_calcule"], 8)
        self.assertEqual(RP._controle_calcul(lignes), {"nb_a_verifier": 0, "prime_a_verifier": 0, "prime_attente": 10})


if __name__ == "__main__":
    unittest.main()
