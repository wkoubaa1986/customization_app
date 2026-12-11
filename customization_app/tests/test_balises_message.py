"""Balises des messages groupés (balises_message) — les règles pures, sans base."""
import unittest

from customization_app import balises_message as BM

LIGNE = {"client": "C1", "commercial": "Jamel Aloui", "derniere_bl": "2026-06-27", "ca_ht_annee": 2478.652,
         "ristourne": {"palier": {"taux": 0.0, "seuil": 0.0,
                                  "prochain": {"taux": 5.0, "seuil": 3000.0, "manque": 521.348}}}}


class TestNomsUtilises(unittest.TestCase):
    def test_balises_et_fonctions_sont_reperees(self):
        noms = BM.noms_utilises('Bonjour {{ nom_client }}, {{ article("A-1") }} à {{ prix("A-1") }} DT, il manque {{manque_palier}}.')
        self.assertEqual(noms, {"nom_client", "article", "prix", "manque_palier"})

    def test_un_message_sans_balise(self):
        self.assertEqual(BM.noms_utilises("Bonjour à tous."), set())

    def test_un_message_mal_ecrit_ne_plante_pas_ici(self):
        # Le rendu dira l'erreur ; le repérage, lui, ne doit rien casser.
        self.assertEqual(BM.noms_utilises("Bonjour {{ nom_client "), set())


class TestFormats(unittest.TestCase):
    def test_montant(self):
        self.assertEqual(BM.montant(521), "521")
        self.assertEqual(BM.montant(521.348), "521,348")
        self.assertEqual(BM.montant(1234.5), "1 234,500")
        self.assertEqual(BM.montant(12000), "12 000")
        self.assertEqual(BM.montant(0), "0")
        self.assertIsNone(BM.montant(None))

    def test_un_montant_s_ecrit_en_caracteres_simples(self):
        # Un SMS avec un caractère hors alphabet GSM coûte le double : pas d'espace insécable.
        self.assertTrue(BM.montant(1234567.891).isascii())

    def test_taux(self):
        self.assertEqual(BM.taux(5.0), "5")
        self.assertEqual(BM.taux(7.5), "7,5")
        self.assertEqual(BM.taux(0), "0")
        self.assertIsNone(BM.taux(None))

    def test_jour(self):
        self.assertEqual(BM.jour("2026-06-27"), "27/06/2026")
        self.assertIsNone(BM.jour(None))
        self.assertIsNone(BM.jour(""))


class TestValeursLigne(unittest.TestCase):
    def test_un_client_qui_achete(self):
        self.assertEqual(BM.valeurs_ligne(LIGNE), {
            "commercial": "Jamel Aloui", "dernier_achat": "27/06/2026", "ca_annee": "2 478,652",
            "taux_ristourne": "0", "manque_palier": "521,348", "taux_suivant": "5"})

    def test_sans_commercial_ni_achat_les_valeurs_sont_absentes(self):
        v = BM.valeurs_ligne({"client": "C2", "commercial": None, "derniere_bl": None, "ca_ht_annee": 0.0,
                              "ristourne": {"palier": None}})
        self.assertIsNone(v["commercial"])
        self.assertIsNone(v["dernier_achat"])
        self.assertEqual(v["ca_annee"], "0")           # zéro est une valeur
        self.assertIsNone(v["taux_ristourne"])         # pas de barème pour lui
        self.assertIsNone(v["manque_palier"])
        self.assertIsNone(v["taux_suivant"])

    def test_au_dernier_palier_il_ne_manque_rien_a_annoncer(self):
        v = BM.valeurs_ligne(dict(LIGNE, ristourne={"palier": {"taux": 10.0, "seuil": 20000.0}}))
        self.assertEqual(v["taux_ristourne"], "10")
        self.assertIsNone(v["manque_palier"])
        self.assertIsNone(v["taux_suivant"])

    def test_pas_de_ligne_pas_de_valeur(self):
        self.assertTrue(all(x is None for x in BM.valeurs_ligne(None).values()))


class TestListe(unittest.TestCase):
    def test_chaque_balise_lue_dans_la_ligne_a_son_libelle(self):
        for nom in BM.DE_LA_LIGNE:
            self.assertIn(nom, BM.LIBELLES)
        self.assertEqual(set(BM.valeurs_ligne(LIGNE)), set(BM.DE_LA_LIGNE))

    def test_les_anciennes_balises_restent(self):
        for nom in ("nom_client", "group_client", "secteur", "ristourne_acc", "ristourne_uti"):
            self.assertIn(nom, BM.LIBELLES)


if __name__ == "__main__":
    unittest.main()
