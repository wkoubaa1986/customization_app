"""Frais de livraison (frais_livraison, 03/12/2026) : le calcul seul, sans site. Les exemples sont ceux de la règle."""
import unittest

from customization_app import frais_livraison as F

R = dict(F.DEFAUTS)


def art(code, montant=0.0, qte=1, poids=0.0, volumineux=False):
	return {"code": code, "nom": code, "qte": qte, "montant": montant, "poids": poids, "volumineux": volumineux}


class TestNormal(unittest.TestCase):
	def test_moins_de_150_dix_dinars(self):
		c = F.calculer([art("C1", 149.999)], R)
		self.assertEqual((c["cas"], c["liv"], c["total"]), ("normal", 10.0, 10.0))

	def test_150_tout_juste_frais_reduits(self):
		self.assertEqual(F.calculer([art("C1", 100), art("C2", 50)], R)["liv"], 5.0)

	def test_200_cinq_dinars(self):
		self.assertEqual(F.calculer([art("C1", 200)], R)["liv"], 5.0)

	def test_300_tout_juste_gratuite(self):
		c = F.calculer([art("C1", 300)], R)
		self.assertEqual((c["liv"], c["total"]), (0.0, 0.0))
		self.assertIn("gratuite", c["detail"])

	def test_commande_sans_article_dix_dinars(self):
		self.assertEqual(F.calculer([], R)["liv"], 10.0)

	def test_ligne_a_quantite_nulle_ignoree(self):
		self.assertEqual(F.calculer([art("C1", 400, qte=0), art("C2", 20)], R)["liv"], 10.0)

	def test_article_de_14_9_kg_reste_normal(self):
		self.assertEqual(F.calculer([art("S", 320, poids=14.9)], R)["cas"], "normal")


class TestLourd(unittest.TestCase):
	def test_sac_de_25_kg_et_cartouches(self):
		# L'exemple donné : 10 + 15 × 0,5 = 17,5 ; les cartouches ne paient rien.
		c = F.calculer([art("SEL25", 30, poids=25), art("C1", 40)], R)
		self.assertEqual((c["cas"], c["liv"], c["km"]), ("lourd", 17.5, None))

	def test_quinze_kg_tout_juste_est_lourd(self):
		self.assertEqual(F.calculer([art("S", 10, poids=15)], R)["liv"], 12.5)

	def test_par_unite(self):
		self.assertEqual(F.calculer([art("SEL25", 60, qte=2, poids=25)], R)["liv"], 35.0)

	def test_plusieurs_articles_lourds_s_additionnent(self):
		self.assertEqual(F.calculer([art("A", poids=25), art("B", poids=20)], R)["liv"], 17.5 + 15.0)

	def test_ni_gratuite_ni_reduction(self):
		self.assertEqual(F.calculer([art("A", 900, poids=25)], R)["liv"], 17.5)


class TestVolumineux(unittest.TestCase):
	def test_forfait_plus_km(self):
		# L'exemple donné : 40 + 60 × 0,32 = 59,2.
		c = F.calculer([art("FONTAINE", 500, volumineux=True)], R, km=60, prix_km=0.32)
		self.assertEqual((c["cas"], c["liv"], c["km"], c["total"]), ("volumineux", 40.0, 60, 59.2))

	def test_volumineux_prioritaire_sur_lourd(self):
		c = F.calculer([art("SEL25", poids=25), art("ARMOIRE", volumineux=True)], R, km=10, prix_km=0.32)
		self.assertEqual((c["cas"], c["total"]), ("volumineux", 43.2))

	def test_km_arrondis_au_plus_proche(self):
		self.assertEqual(F.calculer([art("V", volumineux=True)], R, km=62.4, prix_km=0.32)["km"], 62)
		self.assertEqual(F.calculer([art("V", volumineux=True)], R, km=62.5, prix_km=0.32)["km"], 63)

	def test_distance_inconnue_forfait_seul(self):
		c = F.calculer([art("V", volumineux=True)], R, km=None, prix_km=0.32)
		self.assertEqual((c["km"], c["total"]), (None, 40.0))
		self.assertIn("à saisir", c["detail"])

	def test_une_fois_par_commande(self):
		c = F.calculer([art("V1", qte=3, volumineux=True), art("V2", volumineux=True)], R, km=10, prix_km=0.32)
		self.assertEqual(c["total"], 43.2)


class TestCommandeLivree(unittest.TestCase):
	def test_termes_aramex(self):
		self.assertTrue(F.est_livree("Livraison Aramex", 0, ["C1"], "Liv"))

	def test_livraison_par_notre_equipe(self):
		self.assertTrue(F.est_livree("Cash", 1, ["C1"], "Liv"))

	def test_ligne_de_livraison_presente(self):
		self.assertTrue(F.est_livree(None, 0, ["C1", "Liv"], "Liv"))

	def test_vente_au_comptoir_non(self):
		self.assertFalse(F.est_livree("Cash", 0, ["C1"], "Liv"))

	def test_ligne_de_km_seule_non(self):
		# F-km facture aussi le déplacement d'une installation : ce n'est pas une livraison.
		self.assertFalse(F.est_livree("Cash", 0, ["C1", "F-km"], "Liv"))


class TestAffichage(unittest.TestCase):
	def test_millimes_a_la_tunisienne(self):
		self.assertEqual(F._dt(59.84), "59,840")

	def test_arrondir_km_none(self):
		self.assertIsNone(F.arrondir_km(None))


class TestForcerHttps(unittest.TestCase):
	def test_prod_en_https(self):
		self.assertEqual(F.forcer_https("http://aquaworldservicing.opssync.pro/rdv"), "https://aquaworldservicing.opssync.pro/rdv")
		self.assertEqual(F.forcer_https("https://aquaworldservicing.opssync.pro/rdv"), "https://aquaworldservicing.opssync.pro/rdv")

	def test_dev_inchange(self):
		for u in ("http://localhost:8000/rdv", "http://mysite.localhost:8000/rdv", "http://127.0.0.1:8000/rdv"):
			with self.subTest(u=u):
				self.assertEqual(F.forcer_https(u), u)


if __name__ == "__main__":
	unittest.main()
