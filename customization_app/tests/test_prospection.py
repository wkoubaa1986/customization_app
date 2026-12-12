"""Contrats métier des appels et de la tâche de calendrier. Aucun site."""
from datetime import date
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import api
from customization_app import etiquettes_prospect as E
from customization_app import historique_client as H
from customization_app import prospection as P
from customization_app.patches import etiquette_prospect


class TestEtiquettes(unittest.TestCase):
	@patch.object(frappe, "get_all")
	def test_feuilles_et_etiquette_supplementaire_unique(self, lire):
		lire.return_value = ["Artisans", "Distributeurs"]
		self.assertEqual(E.etiquettes(), ["Artisans", "Distributeurs", "Industriel"])
		lire.assert_called_once_with("Customer Group", filters={"is_group": 0}, pluck="name", order_by="name asc")
		lire.return_value.append("Industriel")
		self.assertEqual(E.etiquettes().count("Industriel"), 1)

	@patch.object(etiquette_prospect, "create_custom_fields")
	def test_champ_du_lead_sans_liste_figee(self, creer):
		etiquette_prospect.execute()
		champs, = creer.call_args.args
		self.assertEqual(list(champs), ["Lead"])
		champ, = champs["Lead"]
		self.assertEqual((champ["fieldname"], champ["fieldtype"], champ["read_only"]), (E.CHAMP, "Data", 1))
		self.assertNotIn("options", champ)
		self.assertIn(etiquette_prospect.__name__, (Path(__file__).parents[1] / "patches.txt").read_text().splitlines())


class TestDuree(unittest.TestCase):
	def test_estimation_en_minutes_arrondie_au_quart_d_heure_superieur(self):
		for nombre, minutes in ((0, 0), (1, 15), (5, 30), (6, 45), (10, 60), (20, 90),
		                        (30, 135), (50, 210), (57, 240), (58, 255), (100, 420)):
			with self.subTest(nombre=nombre):
				self.assertEqual(P.duree_estimee(nombre), minutes)


class TestVerdict(unittest.TestCase):
	def test_gabarit_compatible_avec_le_desk(self):
		html = (Path(__file__).parents[1] / "customize_erpnext/page/prospection/prospection.html").read_text()
		for balise in ("{%", "%}", "{{", "}}", "'"):
			with self.subTest(balise=balise):
				self.assertNotIn(balise, html)

	def test_qualification(self):
		r = P.verdict("Oui", "Intéressé", "123,450", '["Filtres", "Entretien", "Filtres"]', " essai ")
		self.assertEqual((r["ca_possible"], r["ca_renseigne"], r["note"]), (123.45, 1, "essai"))
		self.assertEqual(r["produits"].splitlines(), ["Filtres", "Entretien"])

	def test_machines_industrielles_et_decompte_des_seuls_appeles(self):
		self.assertEqual(P.PRODUITS[1:4], ("Adoucisseurs", "Machines industrielles", "Filtres"))
		v = P.verdict("Oui", "Intéressé", 10, ["Machines industrielles"])
		self.assertEqual(v["produits"], "Machines industrielles")
		appel = dict(v, appele_le="2026-12-12", groupe="Industriel")
		b = P.bilan([appel, appel, dict(P.verdict("Ne répond pas"), appele_le="2026-12-12"),
		             dict(appel, groupe="Atelier"), dict(groupe="Non appelé")])
		self.assertEqual(b["par_groupe"], {"Industriel": 2, "Atelier": 1, "Sans groupe": 1})
		self.assertIn("2 Industriel", b["texte"].splitlines()[1])
		self.assertFalse(P.bilan([{}])["par_groupe"])

	def test_montant_inconnu_ou_nul(self):
		self.assertFalse(P.verdict("Oui", "Pas intéressé")["ca_renseigne"])
		self.assertTrue(P.verdict("Oui", "Pas intéressé", 0)["ca_renseigne"])

	def test_montant_invalide(self):
		for valeur in ("-1", "saisie", "1.1115", "NaN", "Infinity", "1E20"):
			with self.subTest(valeur=valeur), self.assertRaises(ValueError):
				P.verdict("Oui", "Intéressé", valeur)

	def test_verdict_incoherent(self):
		for params in (("",), ("Jamais",), ("Oui",), ("Oui", "Inconnu"), ("Ne répond pas", "Très intéressé"),
		               ("Faux numéro", "", 0), ("Oui", "Intéressé", None, ["Autre"]), ("Oui", "À rappeler", None, {})):
			with self.subTest(params=params), self.assertRaises(ValueError):
				P.verdict(*params)

	def test_non_joint(self):
		for raison in P.JOIGNABLE[1:]:
			l = P.verdict(raison, note="Seconde tentative")
			self.assertFalse(l["interet"])
			self.assertFalse(l["ca_renseigne"])

	@patch.object(P, "nowdate", return_value="2026-12-12")
	def test_rappel_facultatif(self, _):
		self.assertIsNone(P.verdict("Oui", "À rappeler")["date_rappel"])
		self.assertEqual(P.verdict("Oui", "À rappeler", date_rappel="2026-12-13")["date_rappel"], date(2026, 12, 13))
		for interet, jour in (("Intéressé", "2026-12-14"), ("À rappeler", "2026-12-11"), ("À rappeler", "demain")):
			with self.assertRaises(ValueError):
				P.verdict("Oui", interet, date_rappel=jour)

	def test_bilan_tient_compte_des_seuls_appels_faits(self):
		lignes = [dict(P.verdict(*args), appele_le="2026-12-12") for args in (
			("Oui", "Intéressé", "0.1"), ("Oui", "Très intéressé", "0.2"), ("Oui", "À rappeler", 10),
			("Oui", "Pas intéressé"), ("Ne répond pas",), ("Faux numéro",))]
		b = P.bilan(lignes + [{}])
		self.assertEqual((b["total"], b["appeles"], b["joints"], b["interesses"], b["ca_possible"]), (7, 6, 4, 2, 10.3))
		self.assertIn("10,300 DT", b["texte"])

	def test_historique_appel_et_note_echappee(self):
		l = frappe._dict(P.verdict("Oui", "Intéressé", 500, ["Filtres"], "<b>Essai</b>"))
		texte = P._commentaire(l)
		self.assertEqual(H.nature_commentaire(texte), "appel")
		self.assertNotIn("<b>", texte)
		self.assertIn("Filtres", texte)

	@patch.object(frappe, "db", new_callable=Mock)
	@patch.object(api, "_translate_ar_fields")
	def test_pas_de_traduction_externe_le_matin(self, traduction, db):
		db.get_value.return_value = {"custom_type_dintervention": "Prospection"}
		resultat, _ = api._get_or_translate_task_ar("T", "", "", "Prospection — 5 appels")
		self.assertFalse(resultat)
		traduction.assert_not_called()

	def test_calendrier_et_champs(self):
		doc = dict(custom_type_dintervention=P.TYPE, subject="Prospection — 5 appels", custom_employé="Test")
		self.assertIn("📞 Prospection: 5 appels", api.composer_titre(doc))
		self.assertNotIn("Client", api.composer_titre(doc))
		self.assertEqual(api.compute_tache_color(doc), "#036E80")
		self.assertEqual(api.compute_tache_color(dict(doc, status="Completed")), api.STATUS_COLORS["Completed"])
		self.assertEqual(api.DUREE_INTERVENTION[P.TYPE], 60)
		rep = Path(__file__).parents[1] / "customize_erpnext" / "doctype"
		def champs(nom):
			d = json.loads((rep / nom / (nom + ".json")).read_text())
			return {f["fieldname"]: f for f in d["fields"]}
		t = champs("tache_de_travail")
		self.assertIn(P.TYPE, t["custom_type_dintervention"]["options"].splitlines())
		a = champs("appel_prospection")
		self.assertEqual(a["groupe"]["fieldtype"], "Data")
		self.assertEqual(set(P._IDENTITE + P._RESULTAT) - a.keys(), set())
		for cle, valeurs in (("joignable", P.JOIGNABLE), ("interet", P.INTERETS)):
			self.assertEqual(a[cle]["options"].splitlines()[1:], list(valeurs))
