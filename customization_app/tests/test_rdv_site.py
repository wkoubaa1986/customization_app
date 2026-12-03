"""rdv_site : état du rendez-vous d'une commande du site (fonctions pures, sans site).

Lancer depuis frappe-bench/apps/customization_app : ../../env/bin/python -m unittest customization_app.tests.test_rdv_site
"""
import datetime as dt
import unittest

from customization_app import rdv_site as R

MAINTENANT = dt.datetime(2026, 12, 3, 15, 0)      # jeudi


def t(statut, jour, heure="09:30", type_="Installation", journee=0, heure_fixe=0):
	return {"type": type_, "status": statut, "journee": journee, "heure_fixe": heure_fixe,
			"starts_on": dt.datetime.strptime("%s %s" % (jour, heure), "%Y-%m-%d %H:%M")}


class TestCreneau(unittest.TestCase):
	def test_matin_apres_midi_selon_la_fenetre(self):
		self.assertEqual(R.creneau(dt.datetime(2026, 12, 11, 11, 15), False, False)[:2], ("morning", "09:30 – 12:30"))
		self.assertEqual(R.creneau(dt.datetime(2026, 12, 11, 13, 30), False, False)[:2], ("afternoon", "13:30 – 17:30"))
		f = {"matin": ("08:00", "12:00"), "apres_midi": ("14:00", "18:00")}
		self.assertEqual(R.creneau(dt.datetime(2026, 12, 11, 13, 30), False, False, f)[0], "morning")

	def test_heure_fixe_dit_vers(self):
		self.assertEqual(R.creneau(dt.datetime(2026, 12, 11, 10, 15), False, True), ("fixed_time", "10:15", "vers 10:15"))

	def test_journee_reservee_l_emporte(self):
		self.assertEqual(R.creneau(dt.datetime(2026, 12, 11, 9, 30), True, True)[0], "full_day")


class TestEtat(unittest.TestCase):
	def test_aucune_tache_ou_toutes_annulees(self):
		self.assertEqual(R.etat([], MAINTENANT)["status"], "to_book")
		self.assertEqual(R.etat([t("Cancelled", "2026-12-11")], MAINTENANT)["status"], "to_book")

	def test_pris_le_matin(self):
		e = R.etat([t("Open", "2026-12-11", "10:45"), t("Cancelled", "2026-12-08")], MAINTENANT)
		self.assertEqual((e["status"], e["date"], e["slot"], e["past"]), ("booked", "2026-12-11", "morning", False))
		self.assertEqual(e["label"], "Installation le vendredi 11 décembre 2026, le matin (09:30 – 12:30). "
									 "L'heure exacte vous est confirmée la veille.")
		self.assertEqual(e["short"], "Installation : 11/12, le matin (09:30 – 12:30)")

	def test_journee_hors_zone(self):
		e = R.etat([t("Open", "2026-12-14", "09:30", journee=1)], MAINTENANT)
		self.assertEqual(e["label"], "Installation le lundi 14 décembre 2026, journée réservée.")

	def test_heure_fixe_sans_confirmation_la_veille(self):
		e = R.etat([t("Open", "2026-12-14", "15:00", heure_fixe=1)], MAINTENANT)
		self.assertEqual(e["label"], "Installation le lundi 14 décembre 2026, vers 15:00.")

	def test_a_venir_avant_un_ancien_reste_ouvert(self):
		e = R.etat([t("Open", "2026-11-20"), t("Open", "2026-12-20"), t("Open", "2026-12-10", type_="Livraison")],
				   MAINTENANT)
		self.assertEqual((e["date"], e["type"]), ("2026-12-10", "Livraison"))

	def test_le_jour_meme_compte_a_venir(self):
		e = R.etat([t("Open", "2026-12-03", "09:30"), t("Open", "2026-12-20")], MAINTENANT)
		self.assertEqual((e["date"], e["past"]), ("2026-12-03", False))

	def test_seul_un_ancien_ouvert_reste_pris_mais_passe(self):
		e = R.etat([t("Open", "2026-11-20")], MAINTENANT)
		self.assertEqual((e["status"], e["past"]), ("booked", True))

	def test_fait(self):
		e = R.etat([t("Completed", "2026-11-28"), t("Cancelled", "2026-11-25")], MAINTENANT)
		self.assertEqual((e["status"], e["label"]), ("done", "Installation faite le samedi 28 novembre 2026."))

	def test_ouvert_l_emporte_sur_fait(self):
		e = R.etat([t("Completed", "2026-11-28", type_="Livraison"), t("Open", "2026-12-11")], MAINTENANT)
		self.assertEqual((e["status"], e["type"]), ("booked", "Installation"))


class TestHote(unittest.TestCase):
	def test_www_et_casse(self):
		self.assertEqual(R.hote("https://WWW.AquaWorldServicing.com/"), "aquaworldservicing.com")
		self.assertNotEqual(R.hote("https://dev.aquaworldservicing.com"), R.hote("https://aquaworldservicing.com"))


if __name__ == "__main__":
	unittest.main()
