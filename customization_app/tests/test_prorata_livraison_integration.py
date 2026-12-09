"""Primes du rapport : parts livrées, paiements et reports d'exercice."""

from copy import deepcopy
import unittest
from unittest.mock import patch

import frappe

from customization_app import rapport_prime as RP
from customization_app.tests import test_prime_fiabilite as fixtures


def suivi_livraison(*etapes, fiable=True, total=1000):
    cumul = 0
    evenements = []
    for index, (jour, fraction) in enumerate(etapes, 1):
        evenements.append({"jour": jour, "bl": f"BL-{index}", "lignes": [],
                           "montant": total * (fraction - cumul),
                           "montant_livre_cumule": total * fraction,
                           "part_livree_cumulee": fraction})
        cumul = fraction
    return {"commande": "SO1", "base": "ttc_articles_commande", "total_commande": total,
            "montant_livre": total * cumul, "part_livree": cumul, "frais_fixes_exclus": 0,
            "evenements": evenements, "retours_exclus": [], "anomalies": [] if fiable else ["BL sans ligne certaine"],
            "informations": [], "fiable": fiable, "fractionnee": True}


class TestProrataLivraisonIntegration(unittest.TestCase):
    def setUp(self):
        if not getattr(frappe.local, "site", None):
            arrondi = patch("frappe.get_system_settings", return_value="Banker's Rounding")
            arrondi.start()
            self.addCleanup(arrondi.stop)

    def lignes(self, suivi, paye=1000, annee=2026, dette=None, preuve=None):
        preuve = preuve if preuve is not None else {
            "reglements": [{"jour": "2026-05-01", "montant": paye, "mode": "Espèces"}] if paye else []}
        with patch("customization_app.livraisons_prime.lire_commandes", return_value={"SO1": suivi}) as lecteur:
            lignes = fixtures.TestPrimeFiabilite()._lignes(
                preuve, annee=annee, partielle=True, total=1000, ht_eligible=1000, dette=dette)
        self.assertEqual(lecteur.call_args.kwargs["aujourdhui"], f"{annee}-12-08")
        return lignes

    def test_payee_en_totalite_livree_40_prime_8_attente_livraison_12(self):
        lignes = self.lignes(suivi_livraison(("2026-05-20", .4)))
        self.assertEqual(len(lignes), 1)
        ligne = lignes[0]
        self.assertEqual((ligne["prime"], ligne["ht_e"], ligne["etat_calcul"]), (8, 400, "attente"))
        self.assertEqual(ligne["a_verifier"], [])
        self.assertEqual(ligne["part_payee"], {"part": .4, "montant": 400, "payee_le": "2026-05-20",
                                              "declencheur": "livraison"})
        self.assertEqual((ligne["attente"]["prime"], ligne["attente"]["prime_livraison"],
                          ligne["attente"]["prime_reglement"], ligne["attente"]["prime_a_verifier"]), (12, 12, 0, 0))
        self.assertEqual(ligne["livraison"]["part_livree"], .4)
        self.assertEqual(RP._controle_calcul(lignes), {"nb_a_verifier": 0, "prime_a_verifier": 0, "prime_attente": 12})
        synthese = RP._synthese(lignes, [], "Q4")
        self.assertEqual((synthese["total_calcule"], synthese["total_vente"]), (8, 8))

    def test_payee_50_livree_40_ne_reduit_pas_deux_fois_prime(self):
        lignes = self.lignes(suivi_livraison(("2026-05-20", .4)), paye=500)
        ligne = lignes[0]
        self.assertEqual((ligne["prime"], ligne["ht_e"]), (8, 400))
        self.assertEqual((ligne["attente"]["prime"], ligne["attente"]["prime_livraison"],
                          ligne["attente"]["prime_reglement"], ligne["attente"]["prime_a_verifier"]), (12, 12, 0, 0))
        controle = RP._controle_calcul(lignes)
        self.assertEqual((controle["prime_attente"], controle["prime_a_verifier"]), (12, 0))
        self.assertEqual(RP._synthese(lignes, [], "Q4")["total_calcule"], 8)
        self.assertEqual(ligne["preuves_paiement"]["reglements"][0]["montant"], 500)

    def test_sans_preuve_paiement_seule_fraction_livree_est_incertaine(self):
        lignes = self.lignes(suivi_livraison(("2026-05-20", .4)), paye=0)
        ligne = lignes[0]
        self.assertEqual((ligne["prime"], ligne["ht_e"], ligne["etat_calcul"]), (0, 0, "a_verifier"))
        self.assertEqual((ligne["attente"]["prime"], ligne["attente"]["prime_livraison"],
                          ligne["attente"]["prime_a_verifier"]), (20, 12, 8))
        self.assertEqual(RP._controle_calcul(lignes), {"nb_a_verifier": 1, "prime_a_verifier": 8, "prime_attente": 12})
        self.assertEqual(RP._synthese(lignes, [], "Q4")["total_calcule"], 0)

    def test_dette_connue_distingue_attente_reglement_et_livraison(self):
        lignes = self.lignes(suivi_livraison(("2026-05-20", .4)), paye=0, dette={"montant": 1000})
        ligne = lignes[0]
        self.assertEqual(ligne["a_verifier"], [])
        self.assertEqual((ligne["attente"]["prime_livraison"], ligne["attente"]["prime_reglement"],
                          ligne["attente"]["prime_a_verifier"]), (12, 8, 0))
        self.assertEqual(RP._controle_calcul(lignes), {"nb_a_verifier": 0, "prime_a_verifier": 0, "prime_attente": 20})

    def test_livraison_en_deux_trimestres_reconnait_8_puis_12(self):
        lignes = self.lignes(suivi_livraison(("2026-05-20", .4), ("2026-07-15", 1)))
        self.assertEqual([(l["trimestre"], l["prime"], l["ht_e"]) for l in lignes], [("Q2", 8, 400), ("Q3", 12, 600)])
        complement = lignes[1]["complement"]
        self.assertEqual((complement["payee_le"], complement["montant"], complement["declencheur"]),
                         ("2026-07-15", 600, "livraison"))
        self.assertTrue(all(not l["a_verifier"] and "attente" not in l for l in lignes))
        synthese = RP._synthese(lignes, [], "Q4")
        self.assertEqual(synthese["total_calcule"], 20)
        self.assertEqual([t["calcule"] for t in synthese["trimestres"]], [0, 8, 12, 0])
        self.assertEqual(RP._controle_calcul(lignes), {"nb_a_verifier": 0, "prime_a_verifier": 0, "prime_attente": 0})

    def test_report_2027_compte_uniquement_60_pourcent_restants(self):
        annee_2026 = self.lignes(suivi_livraison(("2026-05-20", .4)), annee=2026)
        annee_2027 = self.lignes(suivi_livraison(("2026-05-20", .4), ("2027-04-15", 1)), annee=2027)
        self.assertEqual(sum(l["prime"] for l in annee_2026), 8)
        self.assertEqual(sum(l["prime"] for l in annee_2027), 12)
        self.assertEqual(len(annee_2027), 1)
        report = annee_2027[0]
        self.assertEqual((report["reportee_de"], report["trimestre"], report["payee_le"], report["ht_e"]),
                         (2026, "Q2", "2027-04-15", 600))
        self.assertEqual(report["part_payee"]["declencheur"], "livraison")
        self.assertNotIn("attente", report)
        self.assertEqual(RP._synthese(annee_2027, [], "Q4")["total_calcule"], 12)
        self.assertEqual(RP._controle_calcul(annee_2027), {"nb_a_verifier": 0, "prime_a_verifier": 0, "prime_attente": 0})

    def test_source_inconnue_conserve_blocage_ancien(self):
        lignes = self.lignes(suivi_livraison(("2026-05-20", .4), fiable=False))
        ligne = lignes[0]
        self.assertEqual((ligne["prime"], ligne["ht_e"], ligne["etat_calcul"]), (0, 0, "a_verifier"))
        self.assertIn("livraison_partielle", [a["code"] for a in ligne["a_verifier"]])
        self.assertEqual(RP._controle_calcul(lignes), {"nb_a_verifier": 1, "prime_a_verifier": 20, "prime_attente": 0})

    def test_report_partiel_ne_remet_pas_ancienne_prime_en_attente(self):
        lignes = self.lignes(suivi_livraison(("2026-05-20", .4), ("2027-04-15", .7)), annee=2027)
        self.assertEqual(len(lignes), 1)
        ligne = lignes[0]
        self.assertEqual((ligne["prime"], ligne["ht_e"], ligne["reportee_de"]), (6, 300, 2026))
        self.assertEqual((ligne["attente"]["prime"], ligne["attente"]["prime_livraison"]), (6, 6))
        self.assertEqual(RP._controle_calcul(lignes), {"nb_a_verifier": 0, "prime_a_verifier": 0, "prime_attente": 6})

    def test_metadonnees_paiement_et_livraison_ne_sont_pas_modifiees(self):
        preuve = {"reglements": [{"jour": "2026-05-01", "montant": 1000,
                                  "preuve": {"piece": "PE-1", "date_comptable": "2026-05-01"}}]}
        suivi = suivi_livraison(("2026-05-20", .4), ("2026-07-15", 1))
        avant = deepcopy((preuve, suivi))
        lignes = self.lignes(suivi, preuve=preuve)
        self.assertEqual((preuve, suivi), avant)
        self.assertEqual(lignes[1]["preuves_paiement"]["reglements"][0]["jour"], "2026-05-01")
        self.assertEqual(lignes[1]["complement"]["payee_le"], "2026-07-15")

    def test_details_paiement_complet_reste_disponible_pour_prorata(self):
        args = ("2026-05-20", 1000, [("2026-05-01", 1000)], None, 2026)
        self.assertIsNone(RP.prime_au_paiement(*args, aujourdhui="2026-12-08"))
        detail = RP.prime_au_paiement(*args, aujourdhui="2026-12-08", details=True)
        self.assertEqual(detail["total"], 1000)
        self.assertEqual(detail["parts"], [{"cle": "Q2", "montant": 1000, "part": 1, "payee_le": "2026-05-01"}])

    def lignes_avec_retour(self, annee):
        # La fixture commune garde sa commande de 2026 ; activer ici la règle
        # de retour sans remplacer le calcul réel des paiements/livraisons.
        retour = frappe._dict(commande="SO1", retour=f"RET-{annee}", owner="vendeur@example.invalid",
                              customer="C1", customer_name="Client", transaction_date="2026-05-01",
                              date_livraison="2026-05-20", date_retour=f"{annee}-09-10",
                              ttc=-200, ttc_e=-200, ht=-200, ht_e=-200)
        calcul = RP._lignes_employe

        def avec_retour(emp, exercice, debut, fin, taux, config):
            config = dict(config, depuis="2026-01-01")
            with patch.object(RP, "_retours", return_value=[retour]):
                return calcul(emp, exercice, debut, fin, taux, config)

        with patch.object(RP, "_lignes_employe", side_effect=avec_retour):
            return self.lignes(suivi_livraison(("2026-05-20", .5)), paye=500, annee=annee)

    def test_retour_partiel_reprend_la_fraction_acquise_une_seule_fois(self):
        lignes = self.lignes_avec_retour(2026)
        vente = next(l for l in lignes if not l.get("retour"))
        retour = next(l for l in lignes if l.get("retour"))
        self.assertEqual((vente["prime"], vente["ht_e"]), (10, 500))
        # Retour de 200 HT, éligible à 100 % : -4 théoriques × 50 % acquis.
        self.assertEqual((retour["prime"], retour["ht_e"]), (-2, -100))
        self.assertEqual(retour["attente"]["prime"], -2)
        self.assertEqual(RP._synthese(lignes, [], "Q4")["total_calcule"], 8)
        # Un retour ne doit pas recopier une seconde attente positive de 10.
        self.assertLessEqual(RP._controle_calcul(lignes)["prime_attente"], 10)

    def test_retour_annee_suivante_sans_nouveau_gain_garde_fraction_ancienne(self):
        lignes = self.lignes_avec_retour(2027)
        # Aucune nouvelle reconnaissance en 2027 : la vente de 2026 n'a pas
        # de ligne reportée, mais son acquisition antérieure reste de 50 %.
        self.assertEqual(len(lignes), 1)
        retour = lignes[0]
        self.assertEqual(retour["retour"], "RET-2027")
        self.assertEqual((retour["prime"], retour["ht_e"]), (-2, -100))
        self.assertEqual(RP._synthese(lignes, [], "Q4")["total_calcule"], -2)
