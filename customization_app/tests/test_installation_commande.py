"""Installation des commandes (installation_commande, 03/12/2026) : le calcul seul, sans site. Les exemples sont les siens."""
import unittest

from customization_app import installation_commande as I
from customization_app import zones_intervention as Z

M = {m["code"]: dict(m) for m in I.DEFAUT_MACHINES}
M["AD_IND"]["article_installation"] = ""
C = {I.cle_combinaison(c["codes"]): c["mode"] for c in I.DEFAUT_COMBINAISONS}
P = {"M-I-OD": 50.0, "M-I-Ad": 180.0, "M-I-OC": 150.0, "M-I-OI": 450.0, "M-I-PF": 90.0, "M-I-G": 420.0}
PUV = {**P, "M-I-UV": 30.0, "M-I-UV-G": 150.0, "M-I-AdI": 500.0, "M-I-G": 700.0}


def calc(qtes, machines=M, prix=P, taux=10, generale="M-I-G"):
	return I.calculer(qtes, machines, C, prix, taux, generale)


class TestUneMachine(unittest.TestCase):
	def test_un_osmoseur_domestique(self):
		c = calc({"OD": 1})
		self.assertEqual((c["statut"], c["total"], c["lignes"]), ("ok", 50.0, [{"article": "M-I-OD", "qte": 1.0, "prix": 50.0}]))

	def test_deux_osmoseurs_95(self):
		self.assertEqual(calc({"OD": 2})["total"], 95.0)

	def test_trois_osmoseurs_140(self):
		# Sa réponse : chaque osmoseur en plus à −10 % (50 + 45 + 45).
		c = calc({"OD": 3})
		self.assertEqual(c["total"], 140.0)
		self.assertEqual(c["lignes"][1], {"article": "M-I-OD", "qte": 2.0, "prix": 45.0})

	def test_trois_osmoseurs_industriels_jamais_plafonnes(self):
		self.assertEqual(calc({"OI": 3})["total"], 450 + 2 * 405.0)


class TestPlusieursMachines(unittest.TestCase):
	def test_osmoseur_et_porte_filtre_126(self):
		c = calc({"OD": 1, "PF": 1})
		self.assertEqual((c["mode"], c["total"]), (I.PAR_APPAREIL, 126.0))

	def test_adoucisseur_et_porte_filtre_243(self):
		self.assertEqual(calc({"AD": 1, "PF": 1})["total"], 243.0)

	def test_adoucisseur_et_osmoseur_207(self):
		self.assertEqual(calc({"AD": 1, "OD": 1})["total"], 207.0)

	def test_commercial_et_domestique_180(self):
		self.assertEqual(calc({"OC": 1, "OD": 1})["total"], 180.0)

	def test_commercial_et_porte_filtre_une_par_appareil(self):
		# Sa règle du 03/12/2026 (soir) : plus d'installation générale pour osmoseur commercial + porte-filtre.
		c = calc({"OC": 1, "PF": 2})
		self.assertEqual((c["mode"], c["total"]), (I.PAR_APPAREIL, 297.0))  # (150 + 2 × 90) − 10 %

	def test_adoucisseur_osmoseur_industriel_avec_ou_sans_porte_filtre(self):
		self.assertEqual(calc({"AD": 1, "OI": 1})["mode"], I.GENERALE)
		self.assertEqual(calc({"AD": 1, "OI": 1, "PF": 3})["mode"], I.GENERALE)

	def test_combinaison_absente_une_par_appareil(self):
		c = calc({"OI": 1, "OD": 1})  # absente de la table : (450 + 50) − 10 % = 450 > 420 → plafond
		self.assertEqual((c["mode"], c["total"]), (I.GENERALE, 420.0))
		self.assertIn("plafonnée", c["detail"])

	def test_combinaison_absente_sous_le_plafond(self):
		c = I.calculer({"OD": 1, "PF": 1}, M, {}, P, 10, "M-I-G")
		self.assertEqual(c["total"], 126.0)
		self.assertIn("règle par défaut", c["detail"])

	def test_par_appareil_plafonne_meme_dans_la_table(self):
		# 2 adoucisseurs + 2 porte-filtres : (360 + 180) − 10 % = 486 > 420.
		self.assertEqual(calc({"AD": 2, "PF": 2})["total"], 420.0)

	def test_l_ordre_des_codes_ne_compte_pas(self):
		self.assertEqual(I.cle_combinaison("pf+ OD"), ("OD", "PF"))
		self.assertEqual(I.cle_combinaison("AD + OD + PF"), ("AD", "OD", "PF"))


class TestInstallationGenerale(unittest.TestCase):
	"""Sa règle du 03/12/2026 (soir) : générale = adoucisseur + osmoseur industriel, ou adoucisseur industriel avec
	d'autres appareils ; le reste : une par appareil −10 %."""

	MM = {**M, "AD_IND": {**M["AD_IND"], "article_installation": "M-I-AdI"}}

	def calc(self, qtes):
		return I.calculer(qtes, self.MM, C, PUV, 10, "M-I-G")

	def test_adoucisseur_osmoseur_industriel_et_plus(self):
		for q in ({"AD": 1, "OI": 1}, {"AD": 1, "OI": 1, "PF": 2}, {"AD": 1, "OI": 1, "OD": 1}):
			c = self.calc(q)
			self.assertEqual((c["mode"], c["total"]), (I.GENERALE, 700.0), q)
		self.assertIn("autres appareils", self.calc({"AD": 1, "OI": 1, "OD": 1})["detail"])

	def test_adoucisseur_industriel_avec_un_autre_appareil(self):
		for q in ({"AD_IND": 1, "OD": 1}, {"AD_IND": 1, "PF": 1}, {"AD_IND": 1, "AD": 1, "UV": 1}):
			self.assertEqual(self.calc(q)["mode"], I.GENERALE, q)

	def test_adoucisseur_industriel_seul_pas_generale(self):
		self.assertEqual(self.calc({"AD_IND": 2})["total"], 950.0)  # 500 + 450

	def test_plus_de_generale_pour_les_combinaisons_simples(self):
		self.assertEqual(self.calc({"AD": 1, "OD": 1, "PF": 1})["total"], 288.0)  # (180 + 50 + 90) − 10 %
		self.assertEqual(self.calc({"AD": 1, "OC": 1})["mode"], I.PAR_APPAREIL)
		self.assertEqual(self.calc({"OI": 1, "PF": 1})["mode"], I.PAR_APPAREIL)

	def test_combinaison_exacte_avant_autres(self):
		combis = {I.cle_combinaison("AD_IND + OD"): I.PAR_APPAREIL, I.cle_combinaison("AD_IND + AUTRES"): I.GENERALE}
		self.assertEqual(I.calculer({"AD_IND": 1, "OD": 1}, self.MM, combis, PUV, 10, "M-I-G")["mode"], I.PAR_APPAREIL)
		self.assertEqual(I.mode_avec_autres(("AD_IND", "PF"), combis), (I.GENERALE, ("AD_IND", "AUTRES")))
		self.assertEqual(I.mode_avec_autres(("OD", "PF"), combis), (None, None))


class TestFiltresUV(unittest.TestCase):
	"""Sa règle du 03/12/2026 (soir) : 6 W = 30 DT, 16 W et plus = 150 DT, 12 W = 30 DT avec un appareil domestique."""

	G = {"Filtres UV": "UV", "RO domestique avec pompe": "OD", "Appareils commerciaux": "OC"}

	def test_classe_du_filtre(self):
		self.assertEqual(I.code_machine("Filtres UV", "Domestique", self.G), I.UV)
		self.assertEqual(I.code_machine("Filtres UV", "Commercial", self.G), I.UV_GRAND)
		self.assertEqual(I.code_machine("Filtres UV", "", self.G), I.UV_SELON)
		self.assertIsNone(I.code_machine("Filtres UV", I.PAS_MACHINE, self.G))
		self.assertEqual(I.code_machine("Appareils commerciaux", "Domestique", self.G), "OD")  # les autres groupes : inchangé

	def test_12w_selon_la_commande(self):
		self.assertEqual(I.resoudre_uv({"UV_SELON": 1.0, "OD": 1.0}), {"OD": 1.0, "UV": 1.0})
		self.assertEqual(I.resoudre_uv({"UV_SELON": 1.0, "AD": 1.0}), {"AD": 1.0, "UV_G": 1.0})
		self.assertEqual(I.resoudre_uv({"UV_SELON": 1.0, "UV_G": 1.0}), {"UV_G": 2.0})
		self.assertEqual(I.resoudre_uv({"OD": 1.0}), {"OD": 1.0})

	def test_prix(self):
		self.assertEqual(I.calculer({"UV": 1}, M, C, PUV, 10, "M-I-G")["total"], 30.0)
		self.assertEqual(I.calculer({"UV_G": 1}, M, C, PUV, 10, "M-I-G")["total"], 150.0)
		self.assertEqual(I.calculer(I.resoudre_uv({"UV_SELON": 1, "OD": 1}), M, C, PUV, 10, "M-I-G")["total"], 72.0)

	def test_choix_de_la_page(self):
		self.assertEqual([c for c, _b, _a in I.choix_classes("Filtres UV")], ["Domestique", "", "Commercial", I.PAS_MACHINE])


class TestReglesEnClair(unittest.TestCase):
	"""Ce que l'assistant du portail sait des prix : les mêmes règles, en phrases."""

	def test_phrases(self):
		mm = {**M, "UV_G": {**M.get("UV_G", {}), "code": "UV_G", "libelle": "Filtre UV toute la maison",
							 "mode": I.MODE_INSTALLATION, "article_installation": "M-I-UV-G", "partenaire": 0,
							 "secteurs": "Secteur 1", "groupes": []}}
		r = {"machines": mm, "taux": 10, "article_generale": "M-I-G", "texte_generale": "Gros ensemble.", "delai_site": 3}
		t = " ".join(I.regles_en_clair(r, PUV))
		for attendu in ("−10 %", "Installation générale (700 DT) : Gros ensemble.", "30 DT sur un osmoseur domestique",
						"sinon 150 DT", "au plus tôt 3 jours ouvrés", "Filtre UV toute la maison"):
			self.assertIn(attendu, t)


class TestOffrePanier(unittest.TestCase):
	"""Panier du site : le site rejoue ces exemples calculés par ERPNext avant d'offrir l'installation."""

	def test_exemples_et_combinaisons(self):
		mm = {**M, "AD_IND": {**M["AD_IND"], "article_installation": "M-I-AdI"}}
		r = {"machines": mm, "combinaisons": C, "taux": 10, "article_generale": "M-I-G"}
		o = I.offre_panier(r, PUV)
		ex = {tuple(sorted(e["machines"].items())): e["total"] for e in o["examples"]}
		self.assertEqual(ex[(("OD", 2),)], 95.0)
		self.assertEqual(ex[(("OD", 1), ("PF", 1))], 126.0)
		self.assertEqual(ex[(("AD_IND", 1), ("OD", 1))], 700.0)
		self.assertNotIn((("FONT", 1),), ex)  # fontaine à classer : pas d'exemple, pas d'offre
		self.assertIn({"machines": ["AD_IND"], "with_others": True, "mode": "general"}, o["combinations"])
		self.assertEqual((o["discount_percent"], o["general_price"]), (10.0, 700.0))

	def test_sans_prix_du_km_pas_d_offre_hors_zone(self):
		r = {"machines": M, "combinaisons": C, "taux": 10, "article_generale": "M-I-G"}
		o = I.offre_panier(r, PUV)
		self.assertEqual((o["zones"], o["travel"]), (["team", "partner"], None))

	def test_hors_zone_avec_km_aller_retour(self):
		"""Sa demande du 03/12/2026 nuit : osmoseur industriel à Skhira (364,1 km) → installation + km aller-retour."""
		r = {"machines": M, "combinaisons": C, "taux": 10, "article_generale": "M-I-G"}
		o = I.offre_panier(r, PUV, 0.32, 500)
		self.assertEqual(o["zones"], ["team", "partner", "none"])
		t = o["travel"]
		self.assertEqual((t["per_km"], t["km_fee_max"], t["distance"]), (0.32, 500.0, "round_trip_from_store"))
		self.assertTrue(t["online_booking"])  # le client choisit sa journée sur le portail (déplacement payé)
		self.assertIn("3 jours ouvrés", t["booking_text"])
		self.assertIn("OI", t["machines"])
		self.assertNotIn("OD", t["machines"])
		self.assertNotIn("PF", t["machines"])  # porte-filtre : pas d'installation hors zone (son réglage)
		ex = {tuple(sorted(e["machines"].items())): e for e in t["examples"]}
		self.assertEqual({k: ex[(("OI", 1),)][k] for k in ("travel_km", "travel_fee", "labour", "total")},
						 {"travel_km": 728, "travel_fee": 232.96, "labour": 450.0, "total": 683.0})  # 682,96 arrondi au dinar supérieur
		self.assertEqual(ex[(("AD", 1), ("OI", 1))]["total"], 777.0)  # générale 700 + 240 km = 776,8 → 777
		self.assertEqual(ex[(("OC", 1),)]["total"], 191.0)  # 62,5 km aller → 63 → 126 km : 190,32 → 191
		self.assertEqual((ex[(("AD", 2),)]["travel_km"], ex[(("AD", 2),)]["travel_fee"]), (1562.5, 500.0))  # plafond


class TestArrondiInstallation(unittest.TestCase):
	"""Sa règle du 04/12/2026 : l'installation (main d'œuvre + km hors zone) arrondie au dinar supérieur."""

	def test_montant_rond_inchange(self):
		c = calc({"OD": 1, "PF": 1})
		self.assertIs(I.arrondir_installation(c), c)

	def test_ecart_sur_la_ligne_d_une_unite(self):
		# −15 % : 50 + 42,5 = 92,5 → 93 ; l'écart va sur la première ligne (quantité 1).
		c = I.arrondir_installation(calc({"OD": 2}, taux=15))
		self.assertEqual((c["total"], c["exact"]), (93.0, 92.5))
		self.assertEqual(c["lignes"], [{"article": "M-I-OD", "qte": 1.0, "prix": 50.5}, {"article": "M-I-OD", "qte": 1.0, "prix": 42.5}])

	def test_une_unite_detachee_si_aucune_ligne_d_une_unite(self):
		# −7 % par appareil : 2 × 46,5 + 2 × 83,7 = 260,4 → 261 ; une unité d'osmoseur porte l'écart.
		c0 = calc({"OD": 2, "PF": 2}, taux=7)
		c = I.arrondir_installation(c0)
		self.assertEqual(c["total"], 261.0)
		self.assertAlmostEqual(sum(l["qte"] * l["prix"] for l in c["lignes"]), 261.0, places=6)
		self.assertIn({"article": "M-I-OD", "qte": 1.0, "prix": 47.1}, c["lignes"])
		self.assertIn({"article": "M-I-OD", "qte": 1.0, "prix": 46.5}, c["lignes"])

	def test_avec_les_km_hors_zone(self):
		# 450 + 728 km × 0,32 = 682,96 → 683 : les km ne bougent pas, la main d'œuvre prend 0,04.
		c = I.arrondir_installation(calc({"OI": 1}), 232.96)
		self.assertEqual((c["lignes"][0]["prix"], c["exact"]), (450.04, 682.96))
		self.assertAlmostEqual(c["total"] + 232.96, 683.0, places=6)

	def test_calcul_impossible_inchange(self):
		c = {"statut": "devis", "lignes": [], "total": 0.0, "detail": ""}
		self.assertIs(I.arrondir_installation(c, 10.5), c)


class TestClassesHorsZone(unittest.TestCase):
	def test_seules_les_classes_qui_se_deplacent(self):
		"""Bi-osmose 10" = osmoseur domestique : pas hors zone ; 20" et industrielle : oui."""
		self.assertEqual(I.classes_hors_zone({"Domestique", "Commercial", "Industriel"}, M), {"Commercial", "Industriel"})
		self.assertEqual(I.classes_hors_zone(None, M), set())


class TestFraisDeplacement(unittest.TestCase):
	def test_aller_retour_au_prix_du_km(self):
		self.assertEqual(I.frais_deplacement(364.1, 0.32, 500), (728, 232.96))

	def test_plafond(self):
		self.assertEqual(I.frais_deplacement(800, 0.32, 500), (1562.5, 500.0))

	def test_distance_ou_prix_manquant(self):
		self.assertEqual(I.frais_deplacement(None, 0.32, 500), (None, None))
		self.assertEqual(I.frais_deplacement(100, 0, 500), (None, None))


class TestCasGardes(unittest.TestCase):
	def test_aucune_machine(self):
		self.assertEqual(calc({})["statut"], "aucune")

	def test_vanne_seule_pas_d_installation(self):
		self.assertEqual(calc({"VANNE": 1})["statut"], "aucune")

	def test_vanne_ignoree_avec_un_adoucisseur(self):
		self.assertEqual(calc({"AD": 1, "VANNE": 1})["total"], 180.0)

	def test_bouteille_frp_sur_devis(self):
		self.assertEqual(calc({"OD": 1, "FRP": 1})["statut"], "devis")

	def test_article_a_creer(self):
		c = calc({"UV": 1})
		self.assertEqual(c["statut"], "article")
		self.assertIn("Filtre UV", c["detail"])

	def test_generale_sans_prix(self):
		self.assertEqual(calc({"AD": 1, "OI": 1}, prix={k: v for k, v in P.items() if k != "M-I-G"})["statut"], "article")


class TestZones(unittest.TestCase):
	def test_statut(self):
		p = {"Sousse", "Monastir", "Mahdia"}
		self.assertEqual(Z.statut("Secteur 9", "Nabeul", p), Z.TECHNICIENS)
		self.assertEqual(Z.statut("Hors Secteur", "Sousse", p), Z.PARTENAIRE)
		self.assertEqual(Z.statut("Hors Secteur", "Sfax", p), Z.LIVRAISON_SEULE)
		self.assertEqual(Z.statut(None, None, p), Z.LIVRAISON_SEULE)

	def test_alertes(self):
		self.assertEqual(I.alertes_zone({"statut": Z.LIVRAISON_SEULE}, ["OD"], M), ["Osmoseur domestique : pas d’installation hors zone."])
		self.assertEqual(I.alertes_zone({"statut": Z.LIVRAISON_SEULE}, ["OI"], M), [])
		self.assertEqual(len(I.alertes_zone({"statut": Z.TECHNICIENS, "secteur": "Secteur 8"}, ["UV"], M)), 1)
		self.assertEqual(I.alertes_zone({"statut": Z.TECHNICIENS, "secteur": "Secteur 7"}, ["UV"], M), [])
		self.assertEqual(len(I.alertes_zone({"statut": Z.PARTENAIRE}, ["UV", "OD"], M)), 1)

	def test_km_aller_retour(self):
		self.assertEqual(I.km_aller_retour(277.4), 554)
		self.assertEqual(I.km_aller_retour(62.5), 126)
		self.assertIsNone(I.km_aller_retour(None))


class TestPlafondKm(unittest.TestCase):
	"""Sa règle du 03/12/2026 : les frais km ne dépassent jamais 500 DT."""

	def test_sous_le_plafond_rien_ne_change(self):
		from customization_app.frais_livraison import km_factures

		self.assertEqual(km_factures(1412, 0.32, 500), 1412)  # Dhiba aller-retour : 451,84 DT
		self.assertIsNone(km_factures(None, 0.32, 500))

	def test_au_dela_moins_de_km_factures(self):
		from customization_app.frais_livraison import km_factures

		self.assertEqual(km_factures(1800, 0.32, 500), 1562.5)
		k = km_factures(1800, 0.35, 500)
		self.assertEqual(round(k * 0.35, 3), 500.0)

	def test_zero_sans_plafond(self):
		from customization_app.frais_livraison import km_factures

		self.assertEqual(km_factures(1800, 0.32, 0), 1800)

	def test_livraison_volumineux_plafonnee(self):
		from customization_app import frais_livraison as F

		r = dict(F.DEFAUTS, plafond_km=100)
		c = F.calculer([{"code": "V", "qte": 1, "montant": 900, "volumineux": True}], r, km=600, prix_km=0.32)
		self.assertEqual((c["km"], c["km_reels"], c["total"]), (312.5, 600, 140.0))
		self.assertIn("plafonnés", c["detail"])
		self.assertEqual(F.calculer([{"code": "V", "qte": 1, "montant": 900, "volumineux": True}], F.DEFAUTS, km=600,
									prix_km=0.32)["total"], 232.0)


class TestClasseAppareil(unittest.TestCase):
	"""Sa règle du 03/12/2026 : la classe de l'article passe avant son groupe."""

	def test_fontaines(self):
		self.assertEqual(I.proposer_classe("Fontaines", "Mini Fontaine à eau fraîche osmosée - Osmoseur Intégré, noir"), "Domestique")
		self.assertEqual(I.proposer_classe("Fontaines", "Fontaine à eau fraîche Inox-304 , débit : 90 L/h"), "Commercial")
		self.assertEqual(I.proposer_classe("Fontaines", "Compresseur de refroidissement pour fontaine à eau"), I.PAS_MACHINE)
		self.assertEqual(I.proposer_classe("Fontaines", "Robinet à poussoir pour distributeur"), I.PAS_MACHINE)

	def test_crepine_toujours_une_piece(self):
		self.assertEqual(I.proposer_classe("Bouteilles FRP", "Crépine inférieure 3/4\" pour réservoir FRP"), I.PAS_MACHINE)
		self.assertEqual(I.proposer_classe("Porte-filtres", "crepine supérieure 1\""), I.PAS_MACHINE)
		self.assertIsNone(I.proposer_classe("Bouteilles FRP", "Réservoir FRP 1054 – ouverture supérieure"))

	def test_choix_d_un_groupe_ordinaire(self):
		r = {"groupes": {"Porte-filtres": "PF", "Vannes": "VANNE"}, "machines": {"PF": M["PF"], "VANNE": M["VANNE"]}}
		self.assertEqual([c for c, _b, _a in I.choix_classes("Porte-filtres", r)], ["", I.PAS_MACHINE])
		self.assertEqual(I.choix_classes("Vannes", r), [])
		self.assertEqual(I.choix_classes("Inconnu", r), [])
		self.assertEqual(len(I.choix_classes("Bi-osmose", r)), 3)

	def test_bi_osmose(self):
		self.assertEqual(I.proposer_classe("Bi-osmose", "Osmoseur Bi-Osmose 800 GPD", "<p>membranes 4021 et 4040</p>"), "Industriel")
		self.assertIsNone(I.proposer_classe("Bi-osmose", "Osmoseur Bi-osmose 200GPD", "membrane 3012-200"))
		self.assertIsNone(I.proposer_classe("Appareils commerciaux", "Osmoseur Commercial 400GPD"))

	def test_code_machine(self):
		g = {"Fontaines": "FONT", "Appareils commerciaux": "OC", "Bi-osmose": "BIO"}
		self.assertEqual(I.code_machine("Appareils commerciaux", "Domestique", g), "OD")
		self.assertEqual(I.code_machine("Appareils commerciaux", None, g), "OC")
		self.assertEqual(I.code_machine("Bi-osmose", "Industriel", g), "OI")
		self.assertIsNone(I.code_machine("Fontaines", I.PAS_MACHINE, g))
		self.assertEqual(I.code_machine("Fontaines", "", g), "FONT")

	def test_fontaine_non_classee_a_classer(self):
		c = calc({"FONT": 1})
		self.assertEqual(c["statut"], "classer")
		self.assertIn("Main d’œuvre comme", c["detail"])

	def test_mini_fontaine_et_porte_filtre_comme_od_pf(self):
		self.assertEqual(calc({"OD": 1, "PF": 1})["total"], 126.0)


class TestFourchette(unittest.TestCase):
	"""Tableau du site : un appareil « selon le modèle » affiche la fourchette des prix des classes de ses produits."""

	def test_bi_osmose_trois_classes(self):
		self.assertEqual(I.fourchette({"Domestique", "Commercial", "Industriel"}, {"machines": M}, P), (50.0, 450.0))

	def test_fontaine_deux_classes_et_piece_ignoree(self):
		self.assertEqual(I.fourchette({"Domestique", "Commercial", I.PAS_MACHINE}, {"machines": M}, P), (50.0, 150.0))

	def test_fourchette_d_un_autre_service(self):
		mm = {k: {**v, "article_entretien": "M-E-" + k} for k, v in M.items()}
		prix = {"M-E-OD": 30.0, "M-E-OC": 50.0, "M-E-OI": 100.0}
		self.assertEqual(I.fourchette({"Domestique", "Industriel"}, {"machines": mm}, prix, "article_entretien"), (30.0, 100.0))

	def test_nombre_affiche(self):
		self.assertEqual((I._nombre(50.0), I._nombre(7.5), I._nombre(0.32)), ("50", "7,5", "0,32"))

	def test_aucune_classe_ou_sans_prix(self):
		self.assertEqual(I.fourchette(set(), {"machines": M}, P), (None, None))
		self.assertEqual(I.fourchette({"Industriel"}, {"machines": M}, {}), (None, None))


class TestContenuSite(unittest.TestCase):
	def test_empreinte_ignore_version_et_date(self):
		from customization_app.frais_livraison import empreinte_contenu

		a = {"version": 1, "updated_at": "x", "tariff": {"a": 1}}
		self.assertEqual(empreinte_contenu(a), empreinte_contenu({**a, "version": 9, "updated_at": "y"}))
		self.assertNotEqual(empreinte_contenu(a), empreinte_contenu({**a, "tariff": {"a": 2}}))


if __name__ == "__main__":
	unittest.main()
