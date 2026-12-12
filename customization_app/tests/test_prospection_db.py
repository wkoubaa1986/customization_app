"""Parcours en mémoire avec l’API de la page, les requêtes de contacts et la garde du calendrier."""
from datetime import datetime
import sqlite3
import unittest
from unittest.mock import patch

import frappe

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
		if self.doctype == "Lead":
			self.lead_name = " ".join(filter(None, (self.first_name, self.middle_name, self.last_name))) or self.company_name
		table = self.base.tables[self.doctype]
		self.name = self.name or str(len(table) + 1)
		table[self.name] = frappe._dict({k: v for k, v in self.items() if k not in ("base", "flags")})
		return self

	insert = save


class TestParcours(unittest.TestCase):
	def setUp(self):
		if not hasattr(frappe.local, "flags"):
			frappe.local.flags = frappe._dict(in_test=True)
			self.addCleanup(delattr, frappe.local, "flags")
		self.tables = {k: {} for k in (P.TACHE, P.APPEL, "Lead", "Customer", "Comment")}
		self.tables["Customer"]["C"] = frappe._dict(name="C", customer_name="Fictif", custom_liste_telephone="71000000",
		                                             custom_badge_paiement="Stable", customer_group="Pro")
		self.sql_db = sqlite3.connect(":memory:")
		self.addCleanup(self.sql_db.close)
		self.sql_db.row_factory = sqlite3.Row
		self.sql_db.executescript("""
			create table tabEmployee(name,employee_name,user_id,status);
			insert into tabEmployee values ('E','Test','U','Active');
			create table tabUser(name,enabled,user_type);
			insert into tabUser values ('U',1,'System User');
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

	def sql(self, requete, as_dict=False):
		return [(frappe._dict(l) if as_dict else tuple(l)) for l in self.sql_db.execute(requete)]

	def get_values(self, type_, filtres, champs, **kw):
		return [frappe._dict({k: l.get(k) for k in champs}) for l in self.tables[type_].values()
		        if all(l[k] == v for k, v in filtres.items())]

	def get_all(self, type_, fields, filters=None, or_filters=None, **kw):
		if type_ != P.APPEL:
			return self.get_values(type_, filters or {}, fields)
		return [l for l in reversed(list(self.tables[type_].values())) if l.appele_le
		        and l.tache != filters.get("tache", [None, None])[1]
		        and any(l[k] in noms for k, _, noms in or_filters)]

	def creer(self, **kw):
		a = P.apercu(**kw)
		return P.creer("E", "2026-12-12 10:15", "75", a["empreinte"], **kw)["tache"]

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
		self.assertEqual(client.telephones.splitlines(), ["71000000", "22000000", "55000000"])
		self.assertIn("Contact fictif · 55000000", client.contacts)
		P.noter(t, client.name, "Oui", "Très intéressé", "1234,5", ["Filtres"], note="<test>")
		P.noter(t, manuel.name, "Faux numéro")
		with self.assertRaises(frappe.ValidationError):
			P.cloturer(t)
		P.noter(t, prospect.name, "Oui", "À rappeler", note="À midi", date_rappel="2026-12-14")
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
		t2 = self.creer(saisie=[dict(nom="Mis à jour", telephone="+216 91 000 000")])
		ligne, = P.ouvrir(t2)["lignes"]
		self.assertEqual((ligne.lead, ligne.ville, ligne.dernier.note), (prospect.lead, "Tunis", "À midi"))
		self.assertEqual(self.tables["Lead"][ligne.lead].lead_name, "Mis à jour")
		self.assertEqual(len(self.tables["Lead"]), 2)
		P.noter(t2, ligne.name, "Ne répond pas")
		self.assertFalse(any(f["rappel"] for f in P.choix()["fiches"]))
		self.assertIn("1/1", P.cloturer(t2)["rapport"])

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
