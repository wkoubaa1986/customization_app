"""Montants de référence et explication des commandes explicitement gratuites."""

from copy import deepcopy
import unittest

from customization_app.montants_paiement_prime import (
    expliquer_commande_gratuite, montants_commande,
)


class TestMontantsCommande(unittest.TestCase):
    def test_remise_globale_20_et_remise_articles_100_pourcent(self):
        # Valeurs natives des commandes 02757 (CFP) et 02136 (A Mi Chemins).
        for brut in (20, 0):
            with self.subTest(brut=brut):
                doc = {"total": brut, "discount_amount": brut, "grand_total": 0,
                       "disable_rounded_total": 1}
                postes = {"ttc": brut, "ttc_e": brut, "ht": 0, "ht_e": 0}
                avant = deepcopy((doc, postes))
                self.assertEqual(montants_commande(doc, postes),
                                 {"ttc": 0, "ht": 0, "ht_eligible": 0, "gratuit": True})
                self.assertEqual((doc, postes), avant)

    def test_ttc_exigible_arrondi_et_ht_non_proratises(self):
        doc = {"grand_total": 1331.2, "rounded_total": 1331, "disable_rounded_total": 0}
        postes = {"ttc": 1331.2, "ht": 1118.655, "ht_e": 981.681}
        self.assertEqual(montants_commande(doc, postes),
                         {"ttc": 1331, "ht": 1118.655, "ht_eligible": 981.681, "gratuit": False})
        doc["disable_rounded_total"] = 1
        self.assertEqual(montants_commande(doc, postes)["ttc"], 1331.2)
        doc.update(disable_rounded_total=0, rounded_total=0)
        self.assertEqual(montants_commande(doc, postes)["ttc"], 1331.2)

    def test_inconnus_restent_none_et_ne_prouvent_pas_gratuite(self):
        self.assertEqual(montants_commande(None, None),
                         {"ttc": None, "ht": None, "ht_eligible": None, "gratuit": False})
        for inconnu in (None, "", "incorrect", float("nan"), float("inf")):
            with self.subTest(inconnu=inconnu):
                montants = montants_commande({"grand_total": inconnu}, {"ht": inconnu, "ht_e": 0})
                self.assertIsNone(montants["ttc"])
                self.assertIsNone(montants["ht"])
                self.assertFalse(montants["gratuit"])
        self.assertFalse(montants_commande({"grand_total": 0}, {"ht": 0})["gratuit"])

    def test_zero_payable_ne_prouve_pas_zero_assiette(self):
        for postes in ({"ht": 1, "ht_e": 0}, {"ht": 0, "ht_e": 1}):
            self.assertFalse(montants_commande({"grand_total": 0}, postes)["gratuit"])


class TestCommandeGratuite(unittest.TestCase):
    def ligne(self):
        return {"montants_commande": {"ttc": 0, "ht": 0, "ht_eligible": 0, "gratuit": True},
                "ttc": 20, "ttc_e": 20, "ht": 0, "ht_e": 0, "prime": 0,
                "a_verifier": [{"code": "solde_sans_preuve", "montant": 0}],
                "attente": {"etat": "a_verifier", "montant_a_verifier": 0,
                            "prime_a_verifier": 0, "ht_a_verifier": 0, "part_a_verifier": 0,
                            "part": 1, "prime": 0, "ht_e": 0, "du": 0, "prevue_le": None},
                "preuves_paiement": {"reglements": [], "a_verifier": []}}

    def test_fausse_attente_nulle_retiree_sans_changer_montants_ni_preuves(self):
        ligne = self.ligne()
        avant = deepcopy(ligne)
        expliquer_commande_gratuite(ligne)
        self.assertEqual(ligne["a_verifier"], [])
        self.assertNotIn("attente", ligne)
        self.assertEqual(ligne["sans_prime"]["motif"],
                         "Commande entièrement remisée ou gratuite — aucune prime de vente.")
        for cle in ("ttc", "ttc_e", "ht", "ht_e", "prime", "preuves_paiement", "montants_commande"):
            self.assertEqual(ligne[cle], avant[cle])
        apres = deepcopy(ligne)
        expliquer_commande_gratuite(ligne)
        self.assertEqual(ligne, apres)

    def test_aucun_effet_sans_gratuite_explicitement_prouvee(self):
        for metadata in (None, {}, {"gratuit": False}):
            ligne = self.ligne()
            ligne["montants_commande"] = metadata
            avant = deepcopy(ligne)
            expliquer_commande_gratuite(ligne)
            self.assertEqual(ligne, avant)

    def test_autres_anomalies_et_attente_conservees(self):
        for code in ("livraison_partielle", "client_incoherent", "echeancier_sans_preuve"):
            ligne = self.ligne()
            autre = {"code": code, "montant": 0}
            ligne["a_verifier"].append(autre)
            attente = deepcopy(ligne["attente"])
            expliquer_commande_gratuite(ligne)
            self.assertEqual(ligne["a_verifier"], [autre])
            self.assertEqual(ligne["attente"], attente)

    def test_livraison_partielle_conserve_attente_meme_sans_code_anomalie(self):
        ligne = self.ligne()
        ligne["livraison"] = {"partielle": True}
        attente = deepcopy(ligne["attente"])
        expliquer_commande_gratuite(ligne)
        self.assertEqual(ligne["attente"], attente)

    def test_solde_non_nul_ou_indetermine_conserve(self):
        for montant in (None, "", 0.001, 5):
            ligne = self.ligne()
            ligne["a_verifier"][0]["montant"] = montant
            attente = deepcopy(ligne["attente"])
            anomalies = deepcopy(ligne["a_verifier"])
            expliquer_commande_gratuite(ligne)
            self.assertEqual(ligne["a_verifier"], anomalies)
            self.assertEqual(ligne["attente"], attente)

    def test_attente_non_nulle_ou_indeterminee_conservee(self):
        for cle in ("montant_a_verifier", "prime", "ht_e", "du", "prime_a_verifier", "ht_a_verifier"):
            for valeur in (None, 0.001):
                ligne = self.ligne()
                ligne["attente"][cle] = valeur
                attente = deepcopy(ligne["attente"])
                expliquer_commande_gratuite(ligne)
                self.assertEqual(ligne["attente"], attente)

    def test_report_ou_attente_datee_conserves(self):
        for champ, valeur in (("etat", "reportee"), ("annee", 2027), ("prevue_le", "2027-01-05"),
                              ("payee_le", "2027-01-05")):
            ligne = self.ligne()
            ligne["attente"][champ] = valeur
            attente = deepcopy(ligne["attente"])
            expliquer_commande_gratuite(ligne)
            self.assertEqual(ligne["attente"], attente)
