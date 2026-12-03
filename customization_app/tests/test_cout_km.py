"""Calculatrice « Coût du km » (cout_km, 03/12/2026) : les valeurs gardées. Sans site."""
import unittest

from customization_app.cout_km import nettoyer


class TestNettoyer(unittest.TestCase):
	def test_cles_connues_seulement(self):
		self.assertEqual(nettoyer({"prix": "70 000", "pirate": "x", "taux": 12}), {"prix": "70 000", "taux": "12"})

	def test_texte_json(self):
		self.assertEqual(nettoyer('{"conso": "9", "carbu": "gasoil"}'), {"conso": "9", "carbu": "gasoil"})

	def test_illisible_ou_vide(self):
		self.assertEqual(nettoyer("pas du json"), {})
		self.assertEqual(nettoyer(None), {})
		self.assertEqual(nettoyer(["prix"]), {})

	def test_texte_coupe(self):
		self.assertEqual(len(nettoyer({"prix": "9" * 500})["prix"]), 20)


if __name__ == "__main__":
	unittest.main()
