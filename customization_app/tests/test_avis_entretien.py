"""SMS d'avis après entretien (06/12/2026) : le lendemain d'un entretien payé, un SMS court avec un lien — « Content »
mène à la fiche Google, « Pas content » prévient les personnes du réglage. On commence par les clients « Fiable » ;
le public, la date de départ et le lien sont des réglages."""
from __future__ import annotations

import random
import unittest

from customization_app import avis_entretien as AV
from customization_app import bons_reduction as B
from customization_app import modeles_sms as MS
from customization_app.badges_client import COUTEUX, FIABLE, NOUVEAU, RELANCER

OUI = {"deja_demande": False, "badge": FIABLE, "badges": {FIABLE}, "exclu": None, "refus_sms": False, "numero": "98000000"}
LIEN = "https://aquaworldservicing.opssync.pro/avis?c=ABCDEFGH"      # le lien tel qu'il part en prod : 54 signes


class TestPublic(unittest.TestCase):
    def test_on_commence_par_les_fiables(self):
        self.assertEqual(AV.badges_du_public(AV.FIABLES), {FIABLE})
        self.assertEqual(B.DEFAUTS["avis_public"], AV.FIABLES)

    def test_puis_on_elargit(self):
        self.assertEqual(AV.badges_du_public(AV.FIABLES_ET_A_RELANCER), {FIABLE, RELANCER})
        self.assertIsNone(AV.badges_du_public(AV.TOUS))                       # None = tout le monde

    def test_un_reglage_inconnu_reste_prudent(self):
        for valeur in (None, "", "n'importe quoi"):
            self.assertEqual(AV.badges_du_public(valeur), {FIABLE}, valeur)


class TestDecision(unittest.TestCase):
    def test_le_client_fiable_recoit_le_sms(self):
        self.assertIsNone(AV.decision(OUI))

    def test_chaque_refus(self):
        for cle, valeur, motif in (("deja_demande", True, "deja_demande"), ("badge", RELANCER, "public"), ("badge", "", "public"),
                                   ("exclu", "Client du partenaire", "exclu"), ("refus_sms", True, "refus_sms"),
                                   ("numero", None, "sans_mobile")):
            self.assertEqual(AV.decision(dict(OUI, **{cle: valeur})), motif, cle)
            self.assertIn(motif, AV.MOTIFS)

    def test_public_elargi(self):
        self.assertIsNone(AV.decision(dict(OUI, badge=RELANCER, badges={FIABLE, RELANCER})))
        self.assertEqual(AV.decision(dict(OUI, badge=COUTEUX, badges={FIABLE, RELANCER})), "public")
        for badge in (COUTEUX, NOUVEAU, ""):                                  # tous les clients : le badge ne compte plus
            self.assertIsNone(AV.decision(dict(OUI, badge=badge, badges=None)), badge)

    def test_deja_demande_passe_avant_tout(self):
        self.assertEqual(AV.decision(dict(OUI, deja_demande=True, badge=COUTEUX, refus_sms=True)), "deja_demande")


class TestCalendrier(unittest.TestCase):
    def test_le_sms_part_le_lendemain_avec_une_semaine_de_rattrapage(self):
        du, au = AV.fenetre("2027-01-12", 1)
        self.assertEqual((str(du), str(au)), ("2027-01-04", "2027-01-11"))

    def test_jamais_un_entretien_d_avant_le_demarrage(self):
        du, au = AV.fenetre("2027-01-04", 1, "2027-01-02")
        self.assertEqual((str(du), str(au)), ("2027-01-02", "2027-01-03"))
        du, au = AV.fenetre("2027-01-02", 1, "2027-01-02")                    # le premier jour : rien à envoyer encore
        self.assertGreater(du, au)

    def test_delai_regle(self):
        self.assertEqual(str(AV.fenetre("2027-01-12", 3)[1]), "2027-01-09")
        self.assertEqual(str(AV.fenetre("2027-01-12", 0)[1]), "2027-01-12")   # 0 = le jour même
        self.assertEqual(str(AV.fenetre("2027-01-12", -4)[1]), "2027-01-12")  # un réglage négatif ne lit pas l'avenir

    def test_sa_date_de_depart(self):
        cfg = {"avis_date_debut": "2027-02-01", "date_debut": "2027-01-02"}
        self.assertIn("01/02/2027", AV.pas_commence(cfg, "2027-01-15"))       # SA date, pas celle des bons
        self.assertIsNone(AV.pas_commence(cfg, "2027-02-01"))
        self.assertIn("02/01/2027", AV.pas_commence({"avis_date_debut": "", "date_debut": "2027-01-02"}, "2026-12-06"))
        self.assertIsNone(AV.pas_commence({}, "2026-12-06"))
        self.assertEqual(B.DEFAUTS["avis_date_debut"], "2027-01-02")

    def test_le_lien_repond_deux_mois(self):
        self.assertTrue(AV.lien_valide("2027-01-05", "2027-01-05"))
        self.assertTrue(AV.lien_valide("2027-01-05", "2027-03-06"))
        self.assertFalse(AV.lien_valide("2027-01-05", "2027-03-07"))
        self.assertFalse(AV.lien_valide(None, "2027-01-05"))


class TestSms(unittest.TestCase):
    def test_un_seul_sms_pour_un_nom_de_29_lettres(self):
        a = MS.analyser(AV.texte_sms(MS.DEFAUTS, "A" * 29, LIEN))
        self.assertFalse(a["unicode"])
        self.assertEqual(a["segments"], 1, a["longueur"])

    def test_le_sms_porte_le_nom_et_le_lien(self):
        texte = AV.texte_sms(MS.DEFAUTS, "  Ahmed   Farhat ", LIEN)
        self.assertTrue(texte.startswith("Bonjour Ahmed Farhat,"))
        self.assertTrue(texte.endswith(LIEN))
        self.assertNotIn("bon", texte.lower().replace("bonjour", ""))         # jamais de bon contre un avis

    def test_le_modele_est_reglable(self):
        self.assertIn("avis_entretien", MS.BALISES)
        T = dict(MS.DEFAUTS, avis_entretien="{nom_client} : {lien_avis} {signature}", signature="AW")
        self.assertEqual(AV.texte_sms(T, "Ali", "L"), "Ali : L AW")


class TestJeton(unittest.TestCase):
    def test_huit_signes_sans_lettres_ambigues(self):
        jeton = AV.nouveau_jeton(hasard=random.Random(1))
        self.assertEqual(len(jeton), AV.LONGUEUR_JETON)
        self.assertTrue(all(s in B.ALPHABET for s in jeton))

    def test_jamais_un_code_deja_pris(self):
        pris = {AV.nouveau_jeton(hasard=random.Random(1))}
        self.assertNotIn(AV.nouveau_jeton(existe=lambda j: j in pris, hasard=random.Random(1)), pris)
        with self.assertRaises(RuntimeError):
            AV.nouveau_jeton(existe=lambda j: True)


class TestMotDuClient(unittest.TestCase):
    def test_resserre_et_borne(self):
        self.assertEqual(AV.nettoyer("  Le   technicien\r\n\r\n est arrivé   en retard  "), "Le technicien\nest arrivé en retard")
        self.assertEqual(AV.nettoyer(None), "")
        self.assertEqual(len(AV.nettoyer("a" * 2000)), AV.MAX_COMMENTAIRE)


class TestResume(unittest.TestCase):
    LIGNES = [{"technicien": "Sadok", "reponse": AV.CONTENT, "google": True},
              {"technicien": "Sadok", "reponse": AV.PAS_CONTENT, "google": False},
              {"technicien": "Sadok", "reponse": "", "google": False},
              {"technicien": "Badis", "reponse": AV.CONTENT, "google": False},
              {"technicien": None, "reponse": None, "google": False}]

    def test_total(self):
        t = AV.resumer(self.LIGNES)["total"]
        self.assertEqual((t["envoyes"], t["reponses"], t["contents"], t["pas_contents"], t["google"]), (5, 3, 2, 1, 1))
        self.assertEqual(t["taux_reponse"], 60.0)

    def test_par_technicien(self):
        tech = AV.resumer(self.LIGNES)["techniciens"]
        self.assertEqual([t["titre"] for t in tech], ["Sadok", "Badis", "—"])  # le plus de SMS d'abord
        sadok = tech[0]
        self.assertEqual((sadok["envoyes"], sadok["contents"], sadok["pas_contents"], sadok["google"]), (3, 1, 1, 1))
        self.assertEqual(tech[2]["taux_reponse"], 0.0)

    def test_rien_envoye(self):
        r = AV.resumer([])
        self.assertEqual((r["total"]["envoyes"], r["total"]["taux_reponse"], r["techniciens"]), (0, 0.0, []))


class TestReglages(unittest.TestCase):
    def test_tout_est_reglable(self):
        for champ in ("avis_actif", "avis_date_debut", "avis_public", "avis_lien_google", "avis_delai_jours", "avis_redite_mois",
                      "avis_max_par_jour"):
            self.assertIn(champ, B.DEFAUTS, champ)
        self.assertTrue(B.DEFAUTS["avis_lien_google"].startswith("https://"))

    def test_les_champs_du_reglage_existent(self):
        import json
        import os

        dossier = os.path.join(os.path.dirname(os.path.dirname(__file__)), "customize_erpnext", "doctype")
        with open(os.path.join(dossier, "config_bons_reduction", "config_bons_reduction.json"), encoding="utf-8") as f:
            champs = {c["fieldname"]: c for c in json.load(f)["fields"]}
        for champ in [c for c in B.DEFAUTS if c.startswith("avis_")] + ["avis_alertes"]:
            self.assertIn(champ, champs, champ)
        self.assertEqual(champs["avis_public"]["options"].split("\n"), list(AV.PUBLICS))
        with open(os.path.join(dossier, "avis_entretien", "avis_entretien.json"), encoding="utf-8") as f:
            avis = {c["fieldname"]: c for c in json.load(f)["fields"]}
        self.assertEqual(avis["reponse"]["options"].split("\n"), ["", AV.CONTENT, AV.PAS_CONTENT])
        for champ in AV.CHAMPS_PAGE:
            self.assertTrue(champ == "name" or champ in avis, champ)


if __name__ == "__main__":
    unittest.main()
