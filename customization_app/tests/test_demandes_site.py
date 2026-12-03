"""demandes_site : numéro tunisien et choix des listes (fonctions pures).

Lancer depuis frappe-bench/apps/customization_app : ../../env/bin/python -m unittest customization_app.tests.test_demandes_site
"""
import unittest

from customization_app import demandes_site as D


class TestNumero(unittest.TestCase):
	def test_formes_acceptees(self):
		for brut in ("98765432", "98 765 432", "+216 98 765 432", "0021698765432", "216-98-765-432"):
			with self.subTest(brut=brut):
				self.assertEqual(D.numero(brut), "98765432")

	def test_refus(self):
		for brut in (None, "", "1234", "08765432", "987654321", "abc"):
			with self.subTest(brut=brut):
				self.assertEqual(D.numero(brut), "")


class TestChoix(unittest.TestCase):
	def test_liste_fermee(self):
		self.assertEqual(D.choix(" Plombier ", D.METIERS), "Plombier")
		self.assertEqual(D.choix("Pilote", D.METIERS), "")

	def test_texte_tronque_et_nettoye(self):
		self.assertEqual(D.texte("  a \n  b  "), "a b")
		self.assertEqual(len(D.texte("x" * 500, 140)), 140)


class TestGouvernorats(unittest.TestCase):
	def test_valeur_de_la_base_nom_accentue(self):
		paires = dict(D.gouvernorats_affiches())
		self.assertEqual(set(paires), set(D.gouvernorats()))
		self.assertEqual(paires["Beja"], "Béja")
		self.assertEqual(paires["Kef"], "Le Kef")
		self.assertEqual(paires["Medenine"], "Médenine")
		self.assertEqual(paires["Kebili"], "Kébili")
		self.assertEqual(paires["Sfax"], "Sfax")


if __name__ == "__main__":
	unittest.main()
