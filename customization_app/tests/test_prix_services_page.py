"""Page « Prix des services » (prix_services_page, 03/12/2026) : les fonctions pures, sans site."""
import unittest

from customization_app import installation_commande as IC
from customization_app import prix_services_page as P


class TestNombre(unittest.TestCase):
	def test_lectures(self):
		self.assertEqual(P.nombre("1 234,5"), 1234.5)
		self.assertEqual(P.nombre("0,32"), 0.32)
		self.assertEqual(P.nombre(70), 70.0)
		self.assertEqual(P.nombre("500 000"), 500000.0)

	def test_refus(self):
		for v in ("", None, "abc", "-5", "inf", "nan"):
			with self.assertRaises(ValueError, msg=v):
				P.nombre(v)


class TestMediane(unittest.TestCase):
	def test_mediane(self):
		self.assertEqual(P.mediane([50, 50, 45, 60]), 50.0)
		self.assertEqual(P.mediane([30, 40]), 35.0)
		self.assertIsNone(P.mediane([]))


class TestChoix(unittest.TestCase):
	def test_les_choix_sont_des_classes(self):
		permis = set(IC.CLASSES) | {IC.PAS_MACHINE, ""}  # "" = la machine du groupe (filtre UV : selon la commande)
		for groupe, choix in IC.CHOIX_CLASSES.items():
			self.assertTrue({c for c, _b, _a in choix} <= permis, groupe)

	def test_reglages_tous_autorises(self):
		self.assertIn(("Regles Livraison", "plafond_km"), P.AUTORISES)
		self.assertNotIn(("Regles Livraison", "envoi_actif"), P.AUTORISES)


if __name__ == "__main__":
	unittest.main()
