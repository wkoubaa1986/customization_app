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


class TestFichierMatricule(unittest.TestCase):
	def _b64(self, octets):
		import base64
		return base64.b64encode(octets).decode()

	def test_sans_fichier(self):
		self.assertIsNone(D.fichier_matricule(None))
		self.assertIsNone(D.fichier_matricule(""))

	def test_pdf_photo_lus_dans_les_octets(self):
		self.assertEqual(D.fichier_matricule(self._b64(b"%PDF-1.7 x"), "98765432")[0], "matricule-fiscal-98765432.pdf")
		self.assertEqual(D.fichier_matricule("data:image/jpeg;base64," + self._b64(b"\xff\xd8\xff\xe0 x"))[0][-4:], ".jpg")
		self.assertEqual(D.fichier_matricule(self._b64(b"\x89PNG\r\n\x1a\n x"))[0][-4:], ".png")
		self.assertEqual(D.fichier_matricule(self._b64(b"%PDF-1.4"))[1], b"%PDF-1.4")

	def test_refus(self):
		for contenu in ("pas du base64 !", self._b64(b"MZ\x90 exe"), self._b64(b"<html>")):
			with self.subTest(contenu=contenu[:12]):
				with self.assertRaises(ValueError):
					D.fichier_matricule(contenu)

	def test_trop_lourd(self):
		with self.assertRaises(ValueError):
			D.fichier_matricule(self._b64(b"%PDF-" + b"0" * (D.FICHIER_MAX_OCTETS + 1)))


class TestPaliers(unittest.TestCase):
	def test_paliers_du_chiffre_d_affaires(self):
		self.assertEqual(D.choix("15 000 à 50 000 DT", D.CHIFFRES_AFFAIRES), "15 000 à 50 000 DT")
		self.assertEqual(D.choix("1 milliard", D.CHIFFRES_AFFAIRES), "")


if __name__ == "__main__":
	unittest.main()
