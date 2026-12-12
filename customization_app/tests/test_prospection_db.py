"""Parcours en mémoire avec l’API de la page, les requêtes de contacts et la garde du calendrier."""
from datetime import datetime
import sqlite3
import unittest
from unittest.mock import patch

import frappe

from customization_app import api
from customization_app import etiquettes_prospect as E
from customization_app import prospection as P
from customization_app.tests.test_prospection_import import excel


class Document(frappe._dict):
	def __init__(self, base, **valeurs):
		super().__init__(valeurs)
		self.base = base
		self.flags = frappe._dict()

	def is_new(self):
		return not self.name

	def get_doc_before_save(self):
		return self.base.tables[self.doctype].get(self.name)

	def set(self, cle, valeur):
		self[cle] = valeur

	def save(self, ignore_permissions=False):
		assert ignore_permissions and self.flags.notifications == []
		if self.doctype == P.TACHE:
			P.verifier_tache(self)
			if self.is_new():
				self["__islocal"] = 1
				api._fixer_duree_a_la_creation(self)
				del self["__islocal"]
		if self.doctype == "Lead":
			self.lead_name = " ".join(filter(None, (self.first_name, self.middle_name, self.last_name))) or self.company_name
		table = self.base.tables[self.doctype]
		self.name = self.name or str(len(table) + 1)
		if self.doctype == P.APPEL and self.name not in table:
			self.base.sql_db.execute("insert into `tabAppel Prospection` values (?,?,?,?,?)",
			                         (self.name, len(table), self.lead, self.telephones, self.adresse))
		table[self.name] = frappe._dict({k: v for k, v in self.items() if k not in ("base", "flags")})
		return self

	insert = save


class TestParcours(unittest.TestCase):
	def setUp(self):
		if not hasattr(frappe.local, "flags"):
			frappe.local.flags = frappe._dict(in_test=True)
			self.addCleanup(delattr, frappe.local, "flags")
		self.tables = {k: {} for k in (P.TACHE, P.APPEL, "Lead", "Customer", "Comment")}
		self.tables["Customer Group"] = {nom: frappe._dict(name=nom, is_group=int(nom == "Racine"))
		                                 for nom in ("Atelier", "Pro", "Racine")}
		self.tables["Customer"]["C"] = frappe._dict(name="C", customer_name="Fictif", custom_liste_telephone="71000000",
		                                             custom_badge_paiement="Stable", customer_group="Pro")
		self.sql_db = sqlite3.connect(":memory:")
		self.addCleanup(self.sql_db.close)
		self.sql_db.row_factory = sqlite3.Row
		self.sql_db.executescript("""
			create table `tabAppel Prospection`(name,creation,lead,telephones,adresse);
			create table tabEmployee(name,employee_name,user_id,status);
			insert into tabEmployee values ('E','Test','U','Active');
			insert into tabEmployee values ('P','Partenaire','UP','Active');
			create table tabUser(name,enabled,user_type);
			insert into tabUser values ('U',1,'System User');
			insert into tabUser values ('UP',1,'System User');
			create table `tabDynamic Link`(link_name,parent,parenttype,link_doctype);
			insert into `tabDynamic Link` values ('C','K','Contact','Customer');
			create table tabContact(name,full_name,mobile_no,phone,is_primary_contact);
			insert into tabContact values ('K','Contact fictif','+216 22 000 000','71000000',1);
			create table `tabContact Phone`(parent,parenttype,phone,idx);
			insert into `tabContact Phone` values ('K','Contact','55000000',1);
			create table `tabSales Team`(parent,parenttype,sales_person,idx);
			insert into `tabSales Team` values ('C','Customer','Vente',1);
		""")
		self.roles, self.employe = ["Responsable B2B"], "E"
		def lancer(obj, **champs):
			p = patch.multiple(obj, **champs)
			p.start()
			self.addCleanup(p.stop)
		lancer(frappe, db=self, get_doc=self.doc, get_all=self.get_all, throw=self.erreur,
		       get_roles=lambda: self.roles, sendmail=self.interdit, enqueue=self.interdit)
		lancer(P, _employe=lambda: self.employe, nowdate=lambda: "2026-12-12",
		       now_datetime=lambda: datetime(2026, 12, 12, 15, len(self.tables[P.APPEL])))
		lancer(P.B2B, _=str, _geo_par_client=lambda noms: {"C": {"secteur": "Nord"}},
		       _champs_badge_paiement=lambda: ["custom_badge_paiement"])
		lancer(P.PC, employes_partenaires=lambda: {"P"})

	def erreur(self, message, exc=frappe.ValidationError):
		raise exc(message)

	def interdit(self, *args, **kwargs):
		self.fail("Envoi ou traitement externe")

	def doc(self, type_, nom=None, **kw):
		if isinstance(type_, dict):
			return Document(self, **type_)
		return Document(self, **self.tables[type_][nom])

	def exists(self, type_, nom):
		self.assertEqual(type_, "Industry Type")
		return False

	def get_single_value(self, type_, champ):
		self.assertEqual((type_, champ), ("CRM Settings", "allow_lead_duplication_based_on_emails"))
		return 0

	def sql(self, requete, as_dict=False):
		return [(frappe._dict(l) if as_dict else tuple(l)) for l in self.sql_db.execute(requete)]

	def get_values(self, type_, filtres, champs, **kw):
		return [frappe._dict({k: l.get(k) for k in champs}) for l in self.tables[type_].values()
		        if all((l[k] in v[1] if isinstance(v, list) and v[0] == "in" else l[k] == v)
		               for k, v in filtres.items())]

	def get_value(self, type_, nom, champs, **kw):
		self.assertEqual((type_, kw.get("for_update")), ("Lead", True))
		return next(iter(self.get_values(type_, {"name": nom}, champs)), None)

	def set_value(self, type_, nom, champ, valeur):
		self.assertEqual((type_, champ), ("Lead", E.CHAMP))
		self.tables[type_][nom][champ] = valeur

	def get_all(self, type_, fields=None, filters=None, or_filters=None, pluck=None, **kw):
		if pluck:
			return [r[pluck] for r in self.get_values(type_, filters or {}, [pluck])]
		if type_ != P.APPEL:
			return self.get_values(type_, filters or {}, fields)
		return [l for l in reversed(list(self.tables[type_].values())) if l.appele_le
		        and l.tache != filters.get("tache", [None, None])[1]
		        and any(l[k] in noms for k, _, noms in or_filters)]

	def creer(self, **kw):
		a = P.apercu(**kw)
		return P.creer("E", "2026-12-12 10:15", "75", a["empreinte"], **kw)["tache"]

	def test_duree_sur_les_seuls_appels_retenus(self):
		self.assertNotIn("duree", P.choix())
		saisie = [dict(nom="Sans numéro"), dict(nom="Contact", telephone="55000000")]
		a = P.apercu(selection=[["client", "C"]], saisie=saisie)
		self.assertEqual((len(a["lignes"]), len(a["refuses"]), a["duree_estimee"]), (1, 2, 15))
		self.assertEqual(P.apercu(saisie=saisie[:1])["duree_estimee"], 0)
		self.assertFalse(self.tables[P.TACHE])

	def test_depuis_excel_jusqu_au_bilan_puis_rappel(self):
		f = excel(["Nom", "Téléphone", "Ville"], ["Contact", "55000000"], ["Autre", 91000000, "Tunis"],
		          ["Doublon", "22111000"], ["Sans téléphone"])
		args = dict(fichier=f, saisie=[dict(nom="Manuel", telephone="22111000")])
		a = P.apercu(**args)
		self.assertEqual((len(a["lignes"]), len(a["refuses"])), (3, 2))
		self.assertFalse(self.tables["Lead"] or self.tables[P.TACHE])
		t = self.creer(**args)
		self.assertEqual(len(self.tables["Lead"]), 2)
		self.assertEqual(self.tables[P.TACHE][t].ends_on.strftime("%H:%M"), "11:30")
		self.assertEqual(P.accueil()["taches"][0].name, t)
		self.roles = []
		manuel, client, prospect = P.ouvrir(t)["lignes"]
		self.assertEqual(client.telephones.splitlines(), ["55000000", "22000000", "71000000"])
		self.assertIn("Contact fictif · 55000000", client.contacts)
		P.noter(t, client.name, "Oui", "Très intéressé", "1234,5", ["Filtres"], note="<test>")
		P.noter(t, manuel.name, "Faux numéro")
		with self.assertRaises(frappe.ValidationError):
			P.cloturer(t)
		P.noter(t, prospect.name, "Oui", "À rappeler", note="À midi", date_rappel="2026-12-14", groupe="Atelier")
		with self.assertRaises(frappe.ValidationError):
			P.noter(t, client.name, "Ne répond pas")
		self.assertEqual(len(self.tables["Comment"]), 1)
		self.assertIn("&lt;test&gt;", self.tables["Comment"]["1"].content)
		self.assertEqual(self.tables["Customer"]["C"].custom_badge_paiement, "Stable")
		self.assertEqual(P.resultats(t)["appels"][1]["produits"], ["Filtres"])
		res = P.cloturer(t, "Compte rendu complété")
		self.assertEqual(res["bilan"]["ca_possible"], 1234.5)
		self.assertEqual(P.ouvrir(t)["rapport"], "Compte rendu complété")
		self.assertFalse(P.ouvrir(t)["modifiable"])
		with self.assertRaises(frappe.ValidationError):
			P.noter(t, prospect.name, "Non")
		self.roles = ["System Manager"]
		fiches = P.choix()["fiches"]
		self.assertEqual((fiches[0]["groupe"], fiches[0]["commercial"], fiches[0]["secteur"]), ("Pro", "Vente", "Nord"))
		self.assertEqual([f["ref"] for f in fiches if f["rappel"]], [["lead", prospect.lead]])
		self.assertEqual([f["groupe"] for f in fiches if f["rappel"]], ["Atelier"])
		t2 = self.creer(saisie=[dict(nom="Mis à jour", telephone="+216 91 000 000")])
		ligne, = P.ouvrir(t2)["lignes"]
		self.assertEqual((ligne.lead, ligne.ville, ligne.dernier.note), (prospect.lead, "Tunis", "À midi"))
		self.assertEqual(self.tables["Lead"][ligne.lead].lead_name, "Mis à jour")
		self.assertEqual(len(self.tables["Lead"]), 2)
		P.noter(t2, ligne.name, "Ne répond pas")
		self.assertFalse(any(f["rappel"] for f in P.choix()["fiches"]))
		self.assertIn("1/1", P.cloturer(t2)["rapport"])

	def test_classement_obligatoire_pour_le_seul_prospect_joint(self):
		t = self.creer(saisie=[dict(nom="Test", telephone="91000000")])
		l, = P.ouvrir(t)["lignes"]
		self.assertFalse(l.groupe)
		for groupe in ("", "Racine", "Inconnu", ["Pro"]):
			with self.subTest(groupe=groupe), self.assertRaises(frappe.ValidationError):
				P.noter(t, l.name, "Oui", "Pas intéressé", groupe=groupe)
		with self.assertRaises(frappe.ValidationError):
			P.noter(t, l.name, "Faux numéro", groupe="Pro")
		self.assertFalse(self.tables[P.APPEL][l.name].appele_le)
		self.assertFalse(self.tables["Lead"][l.lead].get(E.CHAMP))
		r = P.noter(t, l.name, "Ne répond pas")
		self.assertEqual(r["bilan"]["par_groupe"], {"Sans groupe": 1})

	def test_groupe_client_reel_en_lecture_seule_meme_apres_import(self):
		t = self.creer(fichier=excel(["Nom", "Téléphone", "Type"], ["Test", 71000000, "Industriel"]))
		l, = P.ouvrir(t)["lignes"]
		self.assertEqual(l.groupe, "Pro")
		with self.assertRaises(frappe.ValidationError):
			P.noter(t, l.name, "Oui", "Intéressé", groupe="Industriel")
		self.assertFalse(self.tables["Lead"] or self.tables["Comment"])
		self.tables["Customer"]["C"].customer_group = "Atelier"
		self.assertEqual(P.ouvrir(t)["lignes"][0].groupe, "Atelier")
		r = P.noter(t, l.name, "Oui", "Intéressé")
		self.assertEqual(r["ligne"]["groupe"], "Atelier")
		self.tables["Customer"]["C"].customer_group = "Pro"
		self.assertEqual(P.resultats(t)["bilan"]["par_groupe"], {"Atelier": 1})
		self.assertEqual(P.ouvrir(t)["lignes"][0].groupe, "Atelier")

	def test_etiquette_partagee_et_bilan_historique_apres_reclassement(self):
		args = dict(fichier=excel(["Nom", "Tél", "Groupe"], ["Test", 92000000, "Atelier"]), groupe="Pro")
		self.assertEqual(P.choix()["groupes"], ["Atelier", "Pro", "Industriel"])
		self.assertEqual(P.apercu(**args)["lignes"][0]["groupe"], "Atelier")
		self.assertFalse(self.tables["Lead"])
		t = self.creer(**args)
		l, = P.ouvrir(t)["lignes"]
		fiche = self.tables["Lead"][l.lead]
		self.assertEqual((fiche[E.CHAMP], self.tables[P.APPEL][l.name].groupe), ("Atelier", "Atelier"))
		t2 = self.creer(selection=[["lead", l.lead]])
		self.roles = []
		r = P.noter(t, l.name, "Oui", "Intéressé", 500, ["Machines industrielles"], groupe="Industriel")
		self.assertEqual((r["ligne"]["groupe"], fiche[E.CHAMP]), ("Industriel", "Industriel"))
		self.assertEqual(r["bilan"]["par_groupe"], {"Industriel": 1})
		self.assertIn("\n1 Industriel", P.cloturer(t)["rapport"])
		self.assertEqual(P.ouvrir(t2)["lignes"][0].groupe, "Industriel")
		for nom, valeur in ((l.lead, "Racine"), (l.lead, "Inconnu"), ("Absent", "Pro"), ({}, "Pro")):
			with self.assertRaises(frappe.ValidationError):
				E.etiqueter(nom, valeur)
		self.assertEqual(fiche[E.CHAMP], "Industriel")
		E.etiqueter(l.lead, "Pro")
		l2, = P.ouvrir(t2)["lignes"]
		self.assertEqual(l2.groupe, "Pro")
		P.noter(t2, l2.name, "Faux numéro")
		self.assertEqual(fiche[E.CHAMP], "Pro")
		self.assertEqual(P.resultats(t2)["bilan"]["par_groupe"], {"Pro": 1})
		a, = P.resultats(t)["appels"]
		self.assertEqual((a["lead"], a["groupe"], a["interet"], a["ca_annuel_dt"], a["produits"]),
		                 (l.lead, "Industriel", "Intéressé", 500, ["Machines industrielles"]))
		self.assertNotIn("Industriel", self.tables["Customer Group"])

	def test_empreinte_et_reimport_du_groupe(self):
		saisie = [dict(nom="Test", telephone="92000000")]
		a = P.apercu(saisie=saisie, groupe="Atelier")
		with self.assertRaises(frappe.ValidationError):
			P.creer("E", "2026-12-12 10:15", 15, a["empreinte"], saisie=saisie, groupe="Industriel")
		self.assertFalse(self.tables[P.TACHE] or self.tables["Lead"])
		t = self.creer(saisie=saisie, groupe="Atelier")
		l, = P.ouvrir(t)["lignes"]
		self.assertEqual(l.groupe, "Atelier")
		self.creer(saisie=saisie, groupe="Industriel")
		self.assertEqual(len(self.tables["Lead"]), 1)
		self.assertEqual(self.tables["Lead"][l.lead].get(E.CHAMP), "Industriel")

	def test_partenaire_exclu_des_choix_de_la_creation_et_de_la_reaffectation(self):
		self.assertEqual(P.choix()["employes"], {"E": "Test"})
		selection = [["client", "C"]]
		with self.assertRaises(frappe.ValidationError):
			P.creer("P", "2026-12-12 10:15", "75", P.apercu(selection)["empreinte"], selection)
		self.assertFalse(self.tables[P.TACHE])
		doc = self.doc(P.TACHE, self.creer(selection=selection))
		doc.custom_choix_du_staff = "P"
		with self.assertRaises(frappe.ValidationError):
			P.verifier_tache(doc)

	def test_coordonnees_du_lead_et_reimport_par_le_troisieme_numero(self):
		f = excel(["Client", "Contact", "Fixe", "Mobile", "Tél 2", "Email", "Adresse"],
		          ["Entreprise", "Contact Test", "31000000", "92000000 / 49000000", 73000000,
		           "info@example.org", "Rue des tests"])
		t = self.creer(fichier=f)
		l, = P.ouvrir(t)["lignes"]
		self.assertEqual((l.email, l.adresse), ("info@example.org", "Rue des tests"))
		self.assertEqual(l.telephones.splitlines(), ["92000000", "49000000", "31000000", "73000000"])
		doc = self.tables["Lead"][l.lead]
		self.assertEqual((doc.lead_name, doc.company_name), ("Contact Test", "Entreprise"))
		self.assertEqual((doc.mobile_no, doc.phone, doc.email_id), ("92000000", "31000000", l.email))
		for numero in ("49000000", "73000000"):
			t2 = self.creer(saisie=[dict(telephone=numero, email="invalide")])
			n, = P.ouvrir(t2)["lignes"]
			self.assertEqual((n.lead, n.email, n.adresse), (l.lead, l.email, l.adresse))
			self.assertCountEqual(n.telephones.splitlines(), l.telephones.splitlines())
		self.creer(saisie=[dict(telephone="73000000", email="test@example.org")])
		self.assertEqual(self.tables["Lead"][l.lead].email_id, "test@example.org")
		self.assertEqual(len(self.tables["Lead"]), 1)

	def test_client_reconnu_par_le_fixe_sans_modifier_sa_fiche(self):
		f = excel(["Client", "Contact", "Mobile", "Fixe", "Mail", "Adresse"],
		          ["Fictif", "Personne", "92000000", "71000000", "test@example.org", "Rue des tests"])
		avant = self.tables["Customer"]["C"].copy()
		l, = P.ouvrir(self.creer(fichier=f))["lignes"]
		self.assertEqual((l.client, l.nom, l.email, l.adresse), ("C", "Fictif", "test@example.org", "Rue des tests"))
		self.assertIn("Personne", l.contacts)
		self.assertEqual(l.telephones.splitlines(), ["92000000", "22000000", "55000000", "71000000"])
		self.assertEqual(avant, self.tables["Customer"]["C"])
		self.assertFalse(self.tables["Lead"])

	def test_email_partage_ne_bloque_pas_le_lot_si_le_crm_impose_son_unicite(self):
		f = excel(["Client", "Tél", "Mail"], ["Entreprise A", 92000000, "info@example.org"],
		          ["Entreprise B", 94000000, "Info@example.org"])
		a, b = P.apercu(fichier=f)["lignes"]
		self.assertFalse(a["avertissement"])
		self.assertIn("déjà utilisé", b["avertissement"])
		t = self.creer(fichier=f)
		a, b = P.ouvrir(t)["lignes"]
		self.assertEqual(self.tables["Lead"][a.lead].email_id, "info@example.org")
		self.assertEqual(b.email, "Info@example.org")
		self.assertFalse(self.tables["Lead"][b.lead].email_id)
		with patch.object(self, "get_single_value", return_value=1):
			self.creer(fichier=f)
		self.assertEqual(self.tables["Lead"][b.lead].email_id, "Info@example.org")

	def test_controles_employe_et_liste(self):
		t1 = self.creer(selection=[["client", "C"]])
		t2 = self.creer(selection=[["client", "C"]])
		self.employe = "E2"
		self.assertFalse(P.ouvrir(t1)["modifiable"])
		with self.assertRaises(frappe.PermissionError):
			P.noter(t1, "1", "Faux numéro")
		self.roles = []
		for fn in (P.choix, P.apercu, lambda: P.ouvrir(t1), lambda: P.resultats(t1), lambda: P.cloturer(t1)):
			with self.assertRaises(frappe.PermissionError):
				fn()
		self.assertFalse(P.accueil()["taches"])
		self.employe = "E"
		with self.assertRaises(frappe.PermissionError):
			P.noter(t2, "1", "Faux numéro")
		self.assertFalse(self.tables["Comment"])

	def test_fiche_ne_permet_pas_de_contourner_la_liste(self):
		t = self.creer(selection='[["client","C"]]')
		doc = self.doc(P.TACHE, t)
		doc.toute_la_journée = "0"
		P.verifier_tache(doc)
		for modif in (dict(toute_la_journée="1"), dict(status="Completed"), dict(custom_type_dintervention="Autre"), dict(custom_client="C"),
		              dict(renfort=[{"employe": "E2"}]), dict(ends_on="2026-12-13 12:00")):
			doc = self.doc(P.TACHE, t)
			doc.update(modif)
			with self.assertRaises(frappe.ValidationError):
				P.verifier_tache(doc)
		with self.assertRaises(frappe.ValidationError):
			P.verifier_tache(Document(self, doctype=P.TACHE, custom_type_dintervention=P.TYPE))
		self.roles = []
		doc = self.doc(P.TACHE, t)
		doc.custom_choix_du_staff = "E2"
		with self.assertRaises(frappe.PermissionError):
			P.verifier_tache(doc)
		P.verifier_tache(Document(self, doctype=P.TACHE, custom_type_dintervention="Entretien"))

	def test_creation_sur_apercu_perime_ou_horaire_invalide(self):
		s = [dict(nom="Test", telephone="95000000")]
		a = P.apercu(saisie=s)
		self.tables["Customer"]["C"].mobile_no = "95000000"
		for h, duree in (("09:00", 60), ("23:00", 90), ("09:00", -10)):
			with self.assertRaises(frappe.ValidationError):
				P.creer("E", "2026-12-12 " + h, duree, a["empreinte"], saisie=s)
		self.assertFalse(self.tables[P.TACHE] or self.tables["Lead"])
