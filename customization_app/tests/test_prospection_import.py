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

	def preparer(self, selection=(), saisie=(), fichier=None, groupe=""):
		return I.preparer(self.clients, self.leads, selection, saisie, fichier, groupe=groupe,
		                  etiquettes=["Atelier", "Pro", "Industriel"])

	def test_groupe_de_la_liste_colonne_prioritaire_et_inconnue_sans_repli(self):
		for titre in ("Groupe", "Type"):
			with self.subTest(titre=titre):
				f = excel(["Client", "Tél", titre, "Email"], ["A", 92000000, " industriel "],
				          ["B", 92000001], ["C", 92000002, "x" * 150, "invalide"])
				b = self.preparer(fichier=f, groupe="Atelier")
				self.assertFalse(b["refuses"])
				a, b, c = b["lignes"]
				self.assertEqual([a["groupe"], b["groupe"], c["groupe"]], ["Industriel", "Atelier", ""])
				self.assertEqual(a["maj"]["groupe"], "Industriel")
				self.assertNotIn("groupe", c["maj"])
				self.assertIn("Groupe inconnu", c["avertissement"])
				self.assertIn("E-mail invalide", c["avertissement"])

	def test_classement_de_la_saisie_ne_remplace_ni_selection_ni_client(self):
		self.leads["L"]["groupe"] = "Atelier"
		self.clients["C"]["groupe"] = "Pro"
		saisie = [dict(telephone="71000000", groupe="Industriel"), dict(nom="N", telephone="93000000"),
		          dict(nom="M", telephone="93000001", groupe="Pro")]
		l, c, n, m = self.preparer([["lead", "L"]], saisie, groupe="Industriel")["lignes"]
		self.assertEqual([x["groupe"] for x in (l, c, n, m)], ["Atelier", "Pro", "Industriel", "Pro"])
		self.assertFalse(l["maj"] or c["maj"])

	def test_reimport_sans_groupe_valide_conserve_le_classement(self):
		self.leads["L"]["groupe"] = "Pro"
		for valeur in ("", "Inconnu"):
			l, = self.preparer(saisie=[dict(telephone="21600000", groupe=valeur)])["lignes"]
			self.assertEqual(l["groupe"], "Pro")
			self.assertNotIn("groupe", l["maj"])
		l, = self.preparer(saisie=[dict(telephone="21600000")], groupe="Atelier")["lignes"]
		self.assertIn("Pro", l["avertissement"])
		self.assertEqual(l["maj"]["groupe"], "Atelier")

	def test_fixes_mobiles_et_indicatifs(self):
		self.assertEqual(I.numeros("71 000 000 / +216 50-000-000", "00216 50000000\n21600000", "21690000000"),
		                 ["71000000", "50000000", "21600000", "90000000"])
		self.assertFalse(I.numeros(None, "+33 12345678", "2000000", "00000000", "2222ABCD"))

	def test_colonnes_client_contact_coordonnees_et_mobiles_en_premier(self):
		f = excel(["Nom de client", "Contact", "N° tél", "Fixe", "Tél 2", "Mobile", "E-mail", "Adresse"],
		          ["Boutique", "Test", "73 000 000 / +216 45 000 000", 31000000, "55000000;99000000",
		           "00216 45 000 000", "test@example.org", "Rue A\nBâtiment B"],
		          [None, "Seul", "71000001"], ["Enseigne", None, "70000000"])
		l, contact, client = self.preparer(fichier=f)["lignes"]
		self.assertEqual((l["societe"], l["nom"], l["email"], l["adresse"]),
		                 ("Boutique", "Test", "test@example.org", "Rue A Bâtiment B"))
		self.assertEqual(l["telephones"].splitlines(), ["45000000", "55000000", "99000000", "73000000", "31000000"])
		self.assertEqual((contact["nom"], contact["societe"]), ("Seul", ""))
		self.assertEqual((client["nom"], client["societe"]), ("Enseigne", ""))

	def test_variantes_de_colonnes_et_ordre_inverse(self):
		for titre in ("email", "Mail", "Courriel"):
			f = excel(["Contact", "Client", "Numéro tel", "Téléphone2", titre],
			          ["Test", "Entreprise", "71222333 +216 25 000 000", 25000000, "info@example.org"])
			l, = self.preparer(fichier=f)["lignes"]
			self.assertEqual((l["nom"], l["societe"], l["telephones"], l["maj"]["email"]),
			                 ("Test", "Entreprise", "25000000\n71222333", "info@example.org"))

	def test_email_invalide_ignore_sans_perdre_le_precedent(self):
		self.leads["L"]["email"] = "ancien@example.org"
		for email in ("test@", "a@b", "a@b.tn;", "deux@ex.org, trois@ex.org", "x" * 141 + "@example.org"):
			f = excel(["Client", "GSM", "E-mail"], ["Saisie", "21600000", email], ["Nouveau", "25555555", email])
			b = self.preparer(fichier=f)
			self.assertFalse(b["refuses"])
			self.assertEqual([l["email"] for l in b["lignes"]], ["ancien@example.org", ""])
			for l in b["lignes"]:
				self.assertNotIn("email", l["maj"])
				self.assertIn("invalide", l["avertissement"])

	def test_doublon_sur_numero_secondaire_et_deux_fiches_actives(self):
		self.clients["C2"] = dict(nom="Deuxième", numeros=["73555111"])
		f = excel(["Client", "Mobile", "Fixe"], ["Premier", "25000000", "73000000"],
		          ["Doublon", "45000000", "73000000"], ["Ambigu", "22111000", "73555111"])
		b = self.preparer(fichier=f)
		self.assertEqual(len(b["lignes"]), 1)
		self.assertIn("Doublon", b["refuses"][0]["motif"])
		self.assertIn("partagé", b["refuses"][1]["motif"])

	def test_fiches_exclues_ne_rendent_pas_un_numero_ambigu(self):
		self.clients["C2"] = dict(nom="Désactivé", numeros=["71000000", "21600000"], exclu=True)
		self.leads["L2"] = dict(nom="Converti", numeros=["21600000"], exclu=True)
		f = excel(["Client", "Mobile", "Fixe"], ["Premier", "25000000", "71000000"], ["Second", "21600000"])
		c, l = self.preparer(fichier=f)["lignes"]
		self.assertEqual(c["client"], "C")
		self.assertEqual(c["telephones"], "25000000\n22111000\n71000000")
		self.assertEqual(l["lead"], "L")
		self.clients["C"]["exclu"] = True
		self.assertIn("désactivée", self.preparer(fichier=f)["refuses"][0]["motif"])

	def test_classeur_fiche_contact_doublon_refus_et_maj(self):
		f = excel(["NOM", "Prénom", "Société", "Tél.", "Localité", "Activité"],
		          ["Faux", "", "Autre", "+216 22 111 000"], ["Bis", "", "", 71000000],
		          [], ["Vide"], ["Test", "Sana", "", 21600000, "", "Artisanat"],
		          [None, None, "Boutique", "00216 44 111 000", "Sfax"])
		b = self.preparer(fichier=f)
		c, l, n = b["lignes"]
		self.assertEqual((c["nom"], c["client"], c["telephones"], c["contacts"], c["maj"]),
		                 ("Magasin", "C", "22111000\n71000000", "Ali · 22111000", {}))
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
		b = self.preparer(saisie=[dict(telephone="99111000"), dict(nom="Y", telephone="+33 12345678"),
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
