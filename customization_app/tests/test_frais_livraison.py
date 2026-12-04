"""Frais de livraison (frais_livraison, 03/12/2026) : le calcul seul, sans site. Les exemples sont ceux de la règle.

Les règles sont vérifiées au millime sur `_calculer_exact` ; l'arrondi au dinar supérieur (04/12/2026), sur `calculer`."""
import unittest

from customization_app import frais_livraison as F

R = dict(F.DEFAUTS)


def art(code, montant=0.0, qte=1, poids=0.0, volumineux=False):
	return {"code": code, "nom": code, "qte": qte, "montant": montant, "poids": poids, "volumineux": volumineux}


class TestNormal(unittest.TestCase):
	def test_moins_de_150_dix_dinars(self):
		c = F._calculer_exact([art("C1", 149.999)], R)
		self.assertEqual((c["cas"], c["liv"], c["total"]), ("normal", 10.0, 10.0))

	def test_150_tout_juste_frais_reduits(self):
		self.assertEqual(F._calculer_exact([art("C1", 100), art("C2", 50)], R)["liv"], 5.0)

	def test_200_cinq_dinars(self):
		self.assertEqual(F._calculer_exact([art("C1", 200)], R)["liv"], 5.0)

	def test_300_tout_juste_gratuite(self):
		c = F._calculer_exact([art("C1", 300)], R)
		self.assertEqual((c["liv"], c["total"]), (0.0, 0.0))
		self.assertIn("gratuite", c["detail"])

	def test_commande_sans_article_dix_dinars(self):
		self.assertEqual(F._calculer_exact([], R)["liv"], 10.0)

	def test_ligne_a_quantite_nulle_ignoree(self):
		self.assertEqual(F._calculer_exact([art("C1", 400, qte=0), art("C2", 20)], R)["liv"], 10.0)

	def test_article_de_14_9_kg_reste_normal(self):
		self.assertEqual(F._calculer_exact([art("S", 320, poids=14.9)], R)["cas"], "normal")


class TestLourd(unittest.TestCase):
	def test_sac_de_25_kg_et_cartouches(self):
		# L'exemple donné : 10 + 15 × 0,5 = 17,5 ; les cartouches ne paient rien.
		c = F._calculer_exact([art("SEL25", 30, poids=25), art("C1", 40)], R)
		self.assertEqual((c["cas"], c["liv"], c["km"]), ("lourd", 17.5, None))

	def test_quinze_kg_tout_juste_est_lourd(self):
		self.assertEqual(F._calculer_exact([art("S", 10, poids=15)], R)["liv"], 12.5)

	def test_par_unite(self):
		self.assertEqual(F._calculer_exact([art("SEL25", 60, qte=2, poids=25)], R)["liv"], 35.0)

	def test_plusieurs_articles_lourds_s_additionnent(self):
		self.assertEqual(F._calculer_exact([art("A", poids=25), art("B", poids=20)], R)["liv"], 17.5 + 15.0)

	def test_ni_gratuite_ni_reduction(self):
		self.assertEqual(F._calculer_exact([art("A", 900, poids=25)], R)["liv"], 17.5)


class TestLourdUtilitaire(unittest.TestCase):
	"""Sa règle du 04/12/2026 : livré par notre utilitaire, le lourd paie le tarif des volumineux s'il est moins cher."""

	def test_vingt_sacs_tarif_utilitaire(self):
		# 20 sacs de sel de 25 kg à 9 km : lourd 350 DT, utilitaire 40 + 9 × 0,320 = 42,88 DT.
		c = F._calculer_exact([art("S-S25", 35 * 20, qte=20, poids=25)], R, km=8.9, prix_km=0.32, utilitaire=True)
		self.assertEqual((c["cas"], c["liv"], c["km"], c["total"], c["lourd"]), ("lourd_utilitaire", 40.0, 9, 42.88, 350.0))
		self.assertIn("utilitaire", c["detail"])

	def test_un_sac_reste_lourd_sans_rien_dire(self):
		c = F._calculer_exact([art("Sil", 35, poids=25)], R, km=7.9, prix_km=0.32, utilitaire=True)
		self.assertEqual((c["cas"], c["total"]), ("lourd", 17.5))
		self.assertNotIn("utilitaire", c["detail"])

	def test_trois_sacs_utilitaire_gagne(self):
		# 3 × 17,5 = 52,5 > 40 + 11 × 0,320 = 43,52.
		self.assertEqual(F._calculer_exact([art("S", qte=3, poids=25)], R, km=11, prix_km=0.32, utilitaire=True)["total"], 43.52)

	def test_hors_zone_utilitaire_tarif_lourd(self):
		c = F._calculer_exact([art("S-S25", qte=20, poids=25)], R, km=8.9, prix_km=0.32, utilitaire=False)
		self.assertEqual((c["cas"], c["total"]), ("lourd", 350.0))

	def test_distance_inconnue_tarif_lourd(self):
		self.assertEqual(F._calculer_exact([art("S", qte=20, poids=25)], R, km=None, prix_km=0.32, utilitaire=True)["cas"], "lourd")

	def test_gouvernorats_du_reglage(self):
		# Grand Tunis + Nabeul et Bizerte (sa décision du 04/12/2026).
		self.assertEqual(len(F.gouvernorats_utilitaire(R)), 6)
		self.assertEqual(F.gouvernorats_utilitaire({**R, "utilitaire_actif": 0}), set())


class TestArrondiAuDinar(unittest.TestCase):
	"""Sa règle du 04/12/2026 : la livraison retenue, quel que soit le cas, est arrondie au dinar supérieur."""

	def test_lourd_un_sac(self):
		c = F.calculer([art("S", qte=1, poids=25)], R)
		self.assertEqual((c["cas"], c["liv"], c["total"], c["exact"]), ("lourd", 18.0, 18.0, 17.5))
		self.assertIn("arrondi au dinar supérieur : 18,000 DT", c["detail"])

	def test_utilitaire_l_ecart_va_sur_la_ligne_livraison(self):
		# 40 + 9 km × 0,32 = 42,88 → 43 : Livraison 40,12, les km gardent quantité et prix.
		c = F.calculer([art("S", qte=20, poids=25)], R, km=9, prix_km=0.32, utilitaire=True)
		self.assertEqual((c["cas"], c["liv"], c["km"], c["prix_km"], c["total"]), ("lourd_utilitaire", 40.12, 9, 0.32, 43.0))
		self.assertAlmostEqual(c["liv"] + c["km"] * c["prix_km"], c["total"], places=6)

	def test_volumineux(self):
		c = F.calculer([art("FONTAINE", 500, volumineux=True)], R, km=60, prix_km=0.32)
		self.assertEqual((c["liv"], c["total"], c["exact"]), (40.8, 60.0, 59.2))

	def test_montant_rond_inchange(self):
		c = F.calculer([art("C1", 100)], R)
		self.assertEqual((c["liv"], c["total"]), (10.0, 10.0))
		self.assertNotIn("exact", c)
		self.assertEqual(F.calculer([art("C1", 300)], R)["total"], 0.0)
		self.assertEqual(F.arrondir_dinar(41.0), 41.0)
		self.assertEqual(F.arrondir_dinar(41.0004), 41.0)
		self.assertEqual(F.arrondir_dinar(40.64), 41.0)

	def test_le_choix_se_fait_avant_l_arrondi(self):
		# 3 sacs : lourd 52,5 ; utilitaire 40 + 11 × 0,32 = 43,52 → l'utilitaire gagne, puis 44.
		c = F.calculer([art("S", qte=3, poids=25)], R, km=11, prix_km=0.32, utilitaire=True)
		self.assertEqual((c["cas"], c["total"], c["lourd"]), ("lourd_utilitaire", 44.0, 52.5))


def pro(aramex=False, grand_tunis=True, colis=0, equipe_possible=False, groupe="Technicien"):
	return {"groupe": groupe, "aramex": aramex, "colis": colis, "grand_tunis": grand_tunis, "equipe_possible": equipe_possible}


class TestClientPro(unittest.TestCase):
	"""Sa règle du 04/12/2026 : clients pros (Compte Pro, Technicien, Quincaillerie, Pro Grand Rayon), ERPNext."""

	def test_notre_equipe_grand_tunis_20_plus_km(self):
		# Soukra, 3 km : 20 + 3 × 0,32 = 20,96 → 21, quel que soit le montant (pas de gratuité à 300).
		c = F.calculer([art("C1", 900)], R, km=2.6, prix_km=0.32, pro=pro())
		self.assertEqual((c["cas"], c["liv"], c["km"], c["total"]), ("pro_equipe", 20.04, 3, 21.0))

	def test_notre_equipe_ailleurs_40_plus_km(self):
		# Sousse, 150 km : 40 + 150 × 0,32 = 88.
		c = F.calculer([art("C1", 50)], R, km=150.1, prix_km=0.32, pro=pro(grand_tunis=False))
		self.assertEqual((c["cas"], c["liv"], c["total"]), ("pro_equipe", 40.0, 88.0))

	def test_notre_equipe_meme_pour_lourd_et_volumineux(self):
		c = F.calculer([art("S", qte=20, poids=25), art("FONTAINE", volumineux=True)], R, km=11, prix_km=0.32, pro=pro())
		self.assertEqual((c["cas"], c["total"]), ("pro_equipe", 24.0))  # 20 + 3,52 → 24
		self.assertNotIn("bascule", c)

	def test_notre_equipe_distance_inconnue(self):
		c = F.calculer([art("C1", 50)], R, km=None, prix_km=0.32, pro=pro())
		self.assertEqual((c["cas"], c["total"], c["km"]), ("pro_equipe", 20.0, None))
		self.assertIn("km à saisir", c["detail"])

	def test_aramex_au_colis_sans_reduction(self):
		self.assertEqual(F.calculer([art("C1", 500)], R, pro=pro(aramex=True))["total"], 10.0)  # 1 colis par défaut
		c = F.calculer([art("C1", 500)], R, pro=pro(aramex=True, colis=3))
		self.assertEqual((c["cas"], c["colis"], c["liv"], c["total"]), ("pro_colis", 3, 30.0, 30.0))
		self.assertIn("3 colis", c["detail"])

	def test_aramex_lourd_tarif_lourd(self):
		c = F.calculer([art("S", qte=2, poids=25), art("CART", 40)], R, pro=pro(aramex=True, colis=4))
		self.assertEqual((c["cas"], c["total"]), ("lourd", 35.0))

	def test_aramex_lourd_notre_equipe_si_moins_cher(self):
		# 20 sacs à Soukra : lourd 350 par Aramex, notre équipe 20 + 3 × 0,32 → 21 : bascule.
		c = F.calculer([art("S", qte=20, poids=25)], R, km=2.6, prix_km=0.32, pro=pro(aramex=True, equipe_possible=True))
		self.assertEqual((c["cas"], c["total"], c.get("bascule"), c["lourd"]), ("pro_equipe", 21.0, True, 350.0))

	def test_aramex_un_sac_reste_aramex(self):
		# 1 sac : lourd 17,5 < notre équipe 20,96 → Aramex, 18.
		c = F.calculer([art("S", qte=1, poids=25)], R, km=2.6, prix_km=0.32, pro=pro(aramex=True, equipe_possible=True))
		self.assertEqual((c["cas"], c["total"]), ("lourd", 18.0))
		self.assertNotIn("bascule", c)

	def test_aramex_volumineux_notre_equipe(self):
		c = F.calculer([art("FONTAINE", volumineux=True)], R, km=60, prix_km=0.32, pro=pro(aramex=True, grand_tunis=False))
		self.assertEqual((c["cas"], c["total"], c.get("bascule")), ("pro_equipe", 60.0, True))  # 40 + 19,2 → 60


class TestVolumineux(unittest.TestCase):
	def test_forfait_plus_km(self):
		# L'exemple donné : 40 + 60 × 0,32 = 59,2.
		c = F._calculer_exact([art("FONTAINE", 500, volumineux=True)], R, km=60, prix_km=0.32)
		self.assertEqual((c["cas"], c["liv"], c["km"], c["total"]), ("volumineux", 40.0, 60, 59.2))

	def test_volumineux_prioritaire_sur_lourd(self):
		c = F._calculer_exact([art("SEL25", poids=25), art("ARMOIRE", volumineux=True)], R, km=10, prix_km=0.32)
		self.assertEqual((c["cas"], c["total"]), ("volumineux", 43.2))

	def test_km_arrondis_au_plus_proche(self):
		self.assertEqual(F._calculer_exact([art("V", volumineux=True)], R, km=62.4, prix_km=0.32)["km"], 62)
		self.assertEqual(F._calculer_exact([art("V", volumineux=True)], R, km=62.5, prix_km=0.32)["km"], 63)

	def test_distance_inconnue_forfait_seul(self):
		c = F._calculer_exact([art("V", volumineux=True)], R, km=None, prix_km=0.32)
		self.assertEqual((c["km"], c["total"]), (None, 40.0))
		self.assertIn("à saisir", c["detail"])

	def test_une_fois_par_commande(self):
		c = F._calculer_exact([art("V1", qte=3, volumineux=True), art("V2", volumineux=True)], R, km=10, prix_km=0.32)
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
