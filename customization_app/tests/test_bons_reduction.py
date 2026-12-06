"""Bons de réduction (04/12/2026) : code, répartition sur la main d’œuvre d’entretien, validité, textes des SMS.

Tests purs : `python -m unittest customization_app.tests.test_bons_reduction` dans le contexte du site.
"""
import random
import unittest
from unittest.mock import patch

import frappe

from customization_app import bons_reduction as B
from customization_app import modeles_sms as M


class TestCode(unittest.TestCase):
    def test_code_sans_caractere_ambigu(self):
        code = B.nouveau_code(hasard=random.Random(1))
        self.assertTrue(code.startswith("AW") and len(code) == 7)
        self.assertFalse(set(code[2:]) & set("01OI"))

    def test_code_deja_pris_on_en_tire_un_autre(self):
        pris = set()
        premier = B.nouveau_code(hasard=random.Random(1))
        pris.add(premier)
        self.assertNotEqual(B.nouveau_code(lambda c: c in pris, hasard=random.Random(1)), premier)


class TestRepartir(unittest.TestCase):
    def test_montant_fixe_sur_un_entretien(self):
        self.assertEqual(B.repartir([{"prix_liste": 30, "qty": 1}], B.MONTANT_FIXE, 15), ([15.0], 15.0))

    def test_jamais_plus_que_la_main_d_oeuvre(self):
        # Bon de 40 DT, main d’œuvre à 30 : la ligne tombe à 0, 30 DT retirés (le reste du bon est perdu).
        self.assertEqual(B.repartir([{"prix_liste": 30, "qty": 1}], B.MONTANT_FIXE, 40), ([0.0], 30.0))

    def test_main_d_oeuvre_offerte_toutes_les_lignes(self):
        prix, retire = B.repartir([{"prix_liste": 30, "qty": 1}, {"prix_liste": 50, "qty": 2}], B.MO_OFFERTE, 0)
        self.assertEqual((prix, retire), ([0.0, 0.0], 130.0))

    def test_montant_reparti_ligne_apres_ligne(self):
        prix, retire = B.repartir([{"prix_liste": 30, "qty": 1}, {"prix_liste": 50, "qty": 2}], B.MONTANT_FIXE, 50)
        self.assertEqual((prix, retire), ([0.0, 40.0], 50.0))          # 30 sur la 1re, 20 sur la 2e (2 × 40)

    def test_ligne_sans_prix_laissee(self):
        self.assertEqual(B.repartir([{"prix_liste": 0, "qty": 1}], B.MONTANT_FIXE, 10), ([0.0], 0.0))


class TestCeQueLeClientPaie(unittest.TestCase):
    """Le bon vaut ce que le client paie en moins : TVA dans le prix (toutes nos commandes), absente, ou en plus."""
    TVA_DANS_LE_PRIX = [{"charge_type": "On Net Total", "account_head": "TVA 19% - A&S", "rate": 0, "included_in_print_rate": 1}]
    TVA_EN_PLUS = [{"charge_type": "On Net Total", "account_head": "TVA 19% - A&S", "rate": 0, "included_in_print_rate": 0}]
    EXONERE = [{"charge_type": "Actual", "account_head": "TVA 19% - A&S", "rate": 0, "included_in_print_rate": 0}]
    ARTICLE = '{"TVA 19% - A&S": 19.0}'

    def test_facteur(self):
        self.assertEqual(B.facteur_en_plus(self.ARTICLE, self.TVA_DANS_LE_PRIX), 1.0)
        self.assertEqual(B.facteur_en_plus(self.ARTICLE, self.EXONERE), 1.0)
        self.assertAlmostEqual(B.facteur_en_plus(self.ARTICLE, self.TVA_EN_PLUS), 1.19)
        self.assertEqual(B.facteur_en_plus(None, []), 1.0)
        self.assertEqual(B.facteur_en_plus("pas du json", self.TVA_DANS_LE_PRIX), 1.0)

    def test_tva_en_plus_le_client_paie_bien_10_dt_de_moins(self):
        # Prix HT 25,210 (30 TTC) : 10 DT de moins à payer = 20 TTC = 16,807 HT — pas 15,210 (11,900 DT de moins).
        prix, retire = B.repartir([{"prix_liste": 25.21, "qty": 1, "facteur": 1.19}], B.MONTANT_FIXE, 10)
        self.assertEqual(retire, 10.0)
        self.assertAlmostEqual(prix[0] * 1.19, 20.0, places=2)

    def test_tva_en_plus_main_d_oeuvre_offerte(self):
        prix, retire = B.repartir([{"prix_liste": 25.21, "qty": 1, "facteur": 1.19}], B.MO_OFFERTE, 0)
        self.assertEqual(prix, [0.0])
        self.assertAlmostEqual(retire, 30.0, places=2)


class TestPastilleMaJournee(unittest.TestCase):
    BONS = {"clients": {"Houyem": {"code": "AWA39NN", "reduction": "10 DT de réduction", "jusquau": "04/12/2027"}},
            "commandes": {"SAL-ORD-1": {"code": "AWK6VK3", "montant": 15.0}}}

    def test_entretien_a_faire_bon_annonce(self):
        p = B.pastille_carte("Open", "M-E-OD", "Houyem", None, self.BONS)
        self.assertEqual((p["code"], p["deduit"], p["reduction"]), ("AWA39NN", False, "10 DT de réduction"))

    def test_livraison_ou_installation_pas_de_pastille(self):
        # Le bon ne porte que sur la main d’œuvre d’ENTRETIEN : rien à annoncer sur une livraison ou une installation.
        self.assertIsNone(B.pastille_carte("Open", None, "Houyem", None, self.BONS))
        self.assertIsNone(B.pastille_carte("Open", "M-I-OD", "Houyem", None, self.BONS))

    def test_tache_terminee_sans_commande_rien(self):
        self.assertIsNone(B.pastille_carte("Completed", "M-E-OD", "Houyem", None, self.BONS))

    def test_commande_faite_bon_deduit(self):
        p = B.pastille_carte("Completed", "M-E-OD", "Fathi", "SAL-ORD-1", self.BONS)
        self.assertEqual((p["code"], p["deduit"], p["montant"]), ("AWK6VK3", True, 15.0))

    def test_commande_sans_bon_rien_meme_si_le_client_en_a_un(self):
        # La commande existe déjà, sans bon : on n'annonce pas un bon qui ne s'y posera plus tout seul.
        self.assertIsNone(B.pastille_carte("Open", "M-E-OD", "Houyem", "SAL-ORD-9", self.BONS))

    def test_client_sans_bon(self):
        self.assertIsNone(B.pastille_carte("Open", "M-E-OD", "Autre", None, self.BONS))


class TestValidite(unittest.TestCase):
    BON = {"name": "AWTEST1", "client": "C1", "statut": B.EMIS, "valable_jusquau": "2026-12-31"}

    def test_bon_valide(self):
        self.assertIsNone(B.raison_invalide(self.BON, "C1", "2026-12-04"))

    def test_autre_client(self):
        self.assertIn("autre client", B.raison_invalide(self.BON, "C2", "2026-12-04"))

    def test_expire(self):
        self.assertIn("expiré", B.raison_invalide(self.BON, "C1", "2027-01-01"))

    def test_deja_utilise_ailleurs_mais_pas_sur_sa_commande(self):
        bon = dict(self.BON, statut=B.UTILISE, commande="SAL-ORD-1")
        self.assertIn("déjà été utilisé", B.raison_invalide(bon, "C1", "2026-12-04", "SAL-ORD-2"))
        self.assertIsNone(B.raison_invalide(bon, "C1", "2026-12-04", "SAL-ORD-1"))

    def test_annule(self):
        self.assertIn("annulé", B.raison_invalide(dict(self.BON, statut=B.ANNULE), "C1", "2026-12-04"))


class TestDemarrage(unittest.TestCase):
    """« Offrir un bon, laisse-le actif manuellement ; le truc automatique, on va le lancer à partir du 02/01/2027 »
    (05/12/2026) : la date ne retient que les envois automatiques."""

    def test_avant_le_jour_rien_ne_part_tout_seul(self):
        self.assertEqual(B.pas_commence({"date_debut": "2027-01-02"}, "2027-01-01"),
                         "Les envois automatiques de bons commencent le 02/01/2027.")

    def test_le_jour_meme_c_est_ouvert(self):
        self.assertIsNone(B.pas_commence({"date_debut": "2027-01-02"}, "2027-01-02"))
        self.assertIsNone(B.pas_commence({"date_debut": "2027-01-02"}, "2027-03-15"))

    def test_le_bon_offert_a_la_main_n_attend_pas_la_date(self):
        """Ni le contrôle du bon ni la fenêtre « Offrir un bon » ne lisent la date : seul le 3e SMS l'attend."""
        import inspect
        from customization_app import relance_bon as RB

        self.assertNotIn("pas_commence", inspect.getsource(B.controler))
        self.assertNotIn("pas_commence", inspect.getsource(B.preparer))
        self.assertIn("pas_commence", inspect.getsource(RB.passage_du_matin))

    def test_sans_date_c_est_ouvert(self):
        self.assertIsNone(B.pas_commence({}, "2026-12-05"))
        self.assertIsNone(B.pas_commence(None, "2026-12-05"))

    def test_par_defaut_le_2_janvier_2027_et_un_mois_de_validite(self):
        self.assertEqual(B.DEFAUTS["date_debut"], "2027-01-02")
        self.assertEqual(B.DEFAUTS["validite_appel_jours"], 30)


class TestTextes(unittest.TestCase):
    def test_reduction(self):
        self.assertEqual(B.texte_reduction(B.MONTANT_FIXE, 15, sms=True), "15 DT de reduction")
        self.assertEqual(B.texte_reduction(B.MONTANT_FIXE, 12.5, sms=True), "12,5 DT de reduction")
        self.assertEqual(B.texte_reduction(B.MO_OFFERTE, 0, sms=True), "la main-d'oeuvre gratuite")

    def test_sms_en_alphabet_gsm(self):
        # Un seul caractère hors GSM-7 ferait passer le SMS en unicode (67 caractères par segment).
        with patch.object(frappe.utils, "get_url", return_value="https://exemple.tn/rdv"):
            for motif in (B.MOTIF_EXCUSE, B.MOTIF_RELANCE):
                for type_reduction in (B.MONTANT_FIXE, B.MO_OFFERTE):
                    texte = B.message_sms(motif, "Ahmed Farhat", type_reduction, 15, "2026-12-19", "AW7K2PX", modeles=M.DEFAUTS)
                    a = M.analyser(texte)
                    self.assertFalse(a["unicode"], (motif, a["hors_gsm"]))
                    self.assertLessEqual(a["segments"], 2, texte)
                    self.assertIn("AW7K2PX", texte)
                    self.assertIn("19/12/2026", texte)

    def test_excuse_sans_lien_de_rendez_vous(self):
        texte = B.message_sms(B.MOTIF_EXCUSE, "Ahmed", B.MONTANT_FIXE, 10, "2027-12-04", "AW7K2PX", modeles=M.DEFAUTS)
        self.assertIn("excuses", texte)
        self.assertNotIn("rdv", texte.lower())


class TestMainOeuvre(unittest.TestCase):
    def test_seule_la_main_d_oeuvre_d_entretien(self):
        self.assertTrue(B.est_main_oeuvre_entretien("M-E-OD"))
        for code in ("M-I-OD", "M-R-OD", "C-10'-PP-5m", None, ""):
            self.assertFalse(B.est_main_oeuvre_entretien(code))


class TestPortailDeRendezVous(unittest.TestCase):
    """Le bon du client est rappelé sous le « Bonjour » du portail /rdv (06/12/2026)."""
    BON = {"code": "AW7K2PX", "reduction": "10 DT de réduction", "type": B.MONTANT_FIXE, "jusquau": "05/01/2027"}

    def test_le_client_lit_son_bon(self):
        phrase = B.phrase_portail(self.BON)
        self.assertTrue(phrase.startswith("Vous avez un bon : 10 DT de réduction sur la main d’œuvre de votre prochain entretien"))
        self.assertIn("jusqu’au 05/01/2027", phrase)
        self.assertIn("rien à présenter", phrase)

    def test_main_d_oeuvre_offerte(self):
        phrase = B.phrase_portail(dict(self.BON, type=B.MO_OFFERTE, reduction="la main d’œuvre offerte"))
        self.assertIn("la main d’œuvre de votre prochain entretien est offerte, jusqu’au", phrase)

    def test_la_condition_de_l_entretien_complet(self):
        phrase = B.phrase_portail(dict(self.BON, condition="si vous changez le T33 et le minéral"))
        self.assertIn("prochain entretien si vous changez le T33 et le minéral, jusqu’au", phrase)
        magasin = B.phrase_portail(dict(self.BON, condition="si vous changez le T33 et le minéral"), magasin=True)
        self.assertIn("s’il change le T33 et le minéral", magasin)

    def test_un_bon_en_attente_n_est_pas_annonce_au_client(self):
        attente = dict(self.BON, attente="Bon en attente : le client doit 45 DT.")
        self.assertEqual(B.phrase_portail(attente), "")                       # il ne serait pas déduit
        magasin = B.phrase_portail(attente, magasin=True)                     # le magasin, lui, le sait
        self.assertTrue(magasin.startswith("Ce client a un bon : 10 DT de réduction sur la main d’œuvre de son prochain entretien"))
        self.assertIn("le client doit 45 DT", magasin)

    def test_pas_de_bon(self):
        self.assertEqual(B.phrase_portail(None), "")
        with patch.object(B, "bon_a_venir", return_value=None):
            self.assertIsNone(B.bon_du_portail("CLIENT"))
        with patch.object(B, "bon_a_venir", return_value=dict(self.BON)):
            self.assertEqual(B.bon_du_portail("CLIENT")["code"], "AW7K2PX")

    def test_une_panne_n_empeche_pas_le_portail_de_s_ouvrir(self):
        with patch.object(B, "bon_a_venir", side_effect=RuntimeError("panne")), patch.object(frappe, "log_error"), \
                patch.object(frappe, "get_traceback", return_value=""):
            self.assertIsNone(B.bon_du_portail("CLIENT"))


if __name__ == "__main__":
    unittest.main()
