"""Listes et vrais classeurs générés en mémoire, sans site."""
import base64
from io import BytesIO
import unittest

from openpyxl import Workbook

from customization_app import prospection_import as I


def excel(*lignes):
	livre = Workbook()
	for l in lignes:
		livre.active.append(l)
	flux = BytesIO()
	livre.save(flux)
	return base64.b64encode(flux.getvalue()).decode()


class TestImport(unittest.TestCase):
	def setUp(self):
		self.clients = {"C": dict(nom="Magasin", numeros=["71000000", "22111000"], contacts="Ali · 22111000")}
		self.leads = {"L": dict(nom="Ancien", ville="Nabeul", numeros=["21600000"])}

	def preparer(self, selection=(), saisie=(), fichier=None):
		return I.preparer(self.clients, self.leads, selection, saisie, fichier)

	def test_fixes_mobiles_et_indicatifs(self):
		self.assertEqual(I.numeros("71 000 000 / +216 50-000-000", "00216 50000000\n21600000", "21690000000"),
		                 ["71000000", "50000000", "21600000", "90000000"])
		self.assertFalse(I.numeros(None, "+33 12345678", "2000000", "00000000", "2222ABCD"))

	def test_classeur_fiche_contact_doublon_refus_et_maj(self):
		f = excel(["NOM", "Prénom", "Société", "Tél.", "Localité", "Activité"],
		          ["Faux", "", "Autre", "+216 22 111 000"], ["Bis", "", "", 71000000],
		          [], ["Vide"], ["Test", "Sana", "", 21600000, "", "Artisanat"],
		          [None, None, "Boutique", "00216 44 111 000", "Sfax"])
		b = self.preparer(fichier=f)
		c, l, n = b["lignes"]
		self.assertEqual((c["nom"], c["client"], c["telephones"], c["contacts"], c["maj"]),
		                 ("Magasin", "C", "71000000\n22111000", "Ali · 22111000", {}))
		self.assertEqual((l["lead"], l["nom"], l["ville"], l["activite"]), ("L", "Sana Test", "Nabeul", "Artisanat"))
		self.assertNotIn("ville", l["maj"])
		self.assertEqual((n["lead"], n["societe"], n["telephones"]), (None, "Boutique", "44111000"))
		self.assertEqual([x["source"] for x in b["refuses"]], ["Excel · ligne 3", "Excel · ligne 5"])
		self.assertIn("Doublon", b["refuses"][0]["motif"])

	def test_melange_selection_saisie_et_fichier(self):
		f = excel(["Téléphone", "Entreprise"], ["99111000", "Déjà saisie"])
		b = self.preparer([["client", "C"], ["lead", "L"]], [dict(nom="Y", telephone="99 111 000")], f)
		self.assertEqual([l["action"] for l in b["lignes"]], ["Client", "Prospect", "Nouveau prospect"])
		self.assertEqual(len(b["refuses"]), 1)

	def test_numero_partage_et_priorite_client(self):
		self.clients["C2"] = dict(nom="Second", numeros=["22111000"])
		b = self.preparer(saisie=[dict(nom="X", telephone="22111000")])
		self.assertFalse(b["lignes"])
		self.assertIn("partagé", b["refuses"][0]["motif"])
		self.clients["C2"]["numeros"] = ["21600000"]
		self.assertEqual(self.preparer([["lead", "L"]])["lignes"][0]["client"], "C2")

	def test_deux_clients_coches_avec_un_standard_commun(self):
		self.clients["C2"] = dict(nom="Deuxième", numeros=["71000000"])
		b = self.preparer([["client", "C"], ["client", "C2"], ["client", "C2"]])
		self.assertEqual([x["client"] for x in b["lignes"]], ["C", "C2"])
		self.assertEqual(len(b["refuses"]), 1)

	def test_lead_qui_est_devenu_client_avec_son_second_numero(self):
		self.leads["L"]["numeros"].append("71000000")
		b = self.preparer([["lead", "L"]])
		self.assertEqual(b["lignes"][0]["client"], "C")

	def test_empreinte_change_si_fiche_modifiee(self):
		s = [dict(nom="Y", telephone="99111000")]
		avant = self.preparer(saisie=s)["empreinte"]
		self.assertEqual(avant, self.preparer(saisie=s)["empreinte"])
		self.leads["Y"] = dict(nom="Y", numeros=["99111000"])
		self.assertNotEqual(avant, self.preparer(saisie=s)["empreinte"])

	def test_ne_pas_contacter_et_fiche_disparue(self):
		self.leads["L"]["exclu"] = True
		b = self.preparer([["client", "absent"]], [dict(nom="Y", telephone="21600000")])
		self.assertFalse(b["lignes"])
		self.assertEqual(len(b["refuses"]), 2)

	def test_refus_justifies(self):
		b = self.preparer(saisie=[dict(telephone="99111000"), dict(nom="Y", telephone="99000000/71000000"),
		                          dict(nom="Y" * 141, telephone="99111000")])
		self.assertFalse(b["lignes"])
		self.assertEqual(len(b["refuses"]), 3)

	def test_formule_non_executee(self):
		f = excel(["Contact", "GSM"], ["Test", "=99000000+1"])
		self.assertFalse(self.preparer(fichier=f)["lignes"])

	def test_fichier_illisible_ou_sans_colonne(self):
		for f in ("!", "QQ==", excel(["Contact"], ["Test"]), "a" * 3000000):
			with self.assertRaises(ValueError):
				self.preparer(fichier=f)

	def test_plafond_du_lot(self):
		with self.assertRaises(ValueError):
			self.preparer(saisie=[{}] * 501)
		with self.assertRaises(ValueError):
			self.preparer(fichier=excel(["GSM"], *([["22111000"]] * 501)))
