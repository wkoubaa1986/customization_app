"""Rejouer les requêtes de la fiche sur des documents fictifs, sans site Frappe."""
import sqlite3
import unittest
from inspect import unwrap
from unittest.mock import Mock, patch

import frappe

from customization_app import avoir_retour as A, badges_client, fiche_retours as F, relance_retenue


class TestFicheRetours(unittest.TestCase):
	def setUp(self):
		self.db = sqlite3.connect(":memory:")
		self.addCleanup(self.db.close)
		self.db.row_factory = sqlite3.Row
		self.db.executescript("""
			CREATE TABLE `tabDelivery Note` (name, customer, company DEFAULT 'S', customer_name,
				docstatus DEFAULT 1, is_return DEFAULT 1, custom_echange_de, return_against,
				total, grand_total, posting_date, creation);
			CREATE TABLE `tabDelivery Note Item` (parent, against_sales_order, so_detail, item_code, item_name,
				amount, qty, conversion_factor DEFAULT 1, idx);
			CREATE TABLE `tabSales Order` (name, grand_total, customer DEFAULT 'C', company DEFAULT 'S',
				docstatus DEFAULT 1, per_billed DEFAULT 0, custom_retour_colis DEFAULT 0);
			CREATE TABLE `tabSales Order Item` (name, parent, item_code, rate, conversion_factor);
			CREATE TABLE `tabSales Invoice` (name, docstatus, is_return, company, customer, grand_total, custom_numero_facture);
			CREATE TABLE `tabSales Invoice Item` (parent, sales_order, amount);
			CREATE TABLE `tabPayment Entry` (name, party DEFAULT 'C', company DEFAULT 'S', party_type DEFAULT 'Customer',
				payment_type DEFAULT 'Receive', docstatus DEFAULT 1, mode_of_payment, paid_to, paid_amount, posting_date,
				modified, custom_source_sales_order, reference_no);
			CREATE TABLE `tabPayment Entry Reference` (parent, reference_doctype, reference_name, allocated_amount, idx, name);
			CREATE TABLE `tabJournal Entry` (name, company DEFAULT 'S', mode_of_payment, docstatus DEFAULT 1,
				custom_source_sales_order, custom_bl_retour, posting_date);
			CREATE TABLE `tabJournal Entry Account` (parent, party DEFAULT 'C', party_type DEFAULT 'Customer',
				reference_type, reference_name, account, credit_in_account_currency, debit_in_account_currency, user_remark, idx);
		""")
		self.sql = Mock(side_effect=self.executer)
		self.acces = Mock(return_value=True)
		for objet, nom, valeur in (
			(frappe, "db", Mock(sql=self.sql)), (frappe, "has_permission", self.acces),
			(F, "_societe", lambda: "S"), (badges_client, "clients_de_passage", set),
			(relance_retenue, "detecter", lambda clients: {}),
		):
			remplacement = patch.object(objet, nom, valeur)
			remplacement.start()
			self.addCleanup(remplacement.stop)

	def executer(self, sql, params, as_dict):
		def citer(v):
			if isinstance(v, tuple):
				return "(" + ",".join(map(citer, v)) + ")"
			return self.db.execute("SELECT quote(?)", (v,)).fetchone()[0]

		args = {k: citer(v) for k, v in params.items()} if isinstance(params, dict) else tuple(map(citer, params))
		return [frappe._dict(dict(r)) for r in self.db.execute(sql % args)]

	def vente(self, nom, ttc, rendu, bl="R", jour="2026-12-31", statut=1, client="C"):
		self.db.execute("INSERT INTO `tabSales Order` (name, grand_total, customer) VALUES (?,?,?)", (nom, ttc, client))
		self.db.execute("""INSERT INTO `tabDelivery Note` (name, customer, total, grand_total, posting_date, docstatus)
			VALUES (?,?,?,?,?,?)""", (bl, client, -rendu, -rendu, jour, statut))
		self.ligne(bl, nom, rendu)

	def ligne(self, bl, nom, montant):
		self.db.execute("""INSERT INTO `tabDelivery Note Item` (parent, against_sales_order, item_name, qty, amount)
			VALUES (?,?,?,-2,?)""", (bl, nom, "Filtre " + nom, -montant))

	def payer(self, nom, montant, mode="Espèces", compte="Espèces - A&S", typ="Sales Order"):
		self.db.execute("""INSERT INTO `tabPayment Entry` (name, mode_of_payment, paid_to, paid_amount)
			VALUES ('P',?,?,?)""", (mode, compte, montant))
		self.db.execute("""INSERT INTO `tabPayment Entry Reference` (parent, reference_doctype, reference_name, allocated_amount)
			VALUES ('P',?,?,?)""", (typ, nom, montant))

	def ecriture(self, montant, bl=None, reference=None, mode=None):
		self.db.execute("INSERT INTO `tabJournal Entry` (name, custom_bl_retour, mode_of_payment) VALUES ('J',?,?)", (bl, mode))
		self.db.execute("""INSERT INTO `tabJournal Entry Account` (parent, reference_type, reference_name, account,
			credit_in_account_currency, user_remark) VALUES ('J',?,?,?,?,?)""",
			("Sales Order" if reference else None, reference, F.RECEIVABLE_ACCOUNT, montant, A.PREFIXE_COMMANDE + "A" if bl else ""))

	def fiche(self):
		data = unwrap(F.pour_fiche)("C")
		self.assertNotIn("indisponible", data)
		return data

	def test_droit_sur_le_document_avant_la_lecture_et_client_obligatoire(self):
		self.acces.side_effect = frappe.PermissionError
		for nom in ("", " ", None, ["like", "%"], "AUTRE"):
			with self.assertRaises(frappe.PermissionError):
				unwrap(F.pour_fiche)(nom)
		self.acces.assert_called_once_with("Customer", "read", doc="AUTRE", throw=True)
		self.sql.assert_not_called()

	def test_aucun_retour_ni_lecture_des_avoirs_libres(self):
		self.vente("A", 100, 100, statut=2)
		self.vente("B", 100, 100, "R2", statut=0)
		self.vente("D", 100, 100, "R3", client="D")
		self.vente("E", 100, 100, "R4")
		self.db.execute("UPDATE `tabDelivery Note` SET is_return=0 WHERE name='R4'")
		self.ecriture(90)
		self.assertEqual(self.fiche(), {"retours": [], "total": 0, "non_payes": 0})
		self.assertEqual(self.sql.call_count, 1)

	def test_anciens_retours_sans_reglement_invente_ordre_et_cumul(self):
		self.vente("A", 36, 36, "R1", "2026-12-02")
		self.vente("B", 110, 110, "R2", "2026-12-01")
		self.vente("C", 435, 435, "R3")
		self.vente("D", 131, 131, "R4")
		self.ecriture(36)  # geste sans BL
		data = self.fiche()
		self.acces.assert_called_once_with("Customer", "read", doc="C", throw=True)
		self.assertEqual(data["total"], 712)
		self.assertEqual(data["non_payes"], 712)
		self.assertEqual([r["name"] for r in data["retours"]], ["R4", "R3", "R1", "R2"])
		self.assertEqual(data["retours"][0]["verdict"], "Rien à rendre (non payée)")
		self.assertEqual(data["retours"][-1]["verdict"], "Avant le suivi · règlement inconnu")
		self.assertEqual(data["retours"], F.lire("C")["retours"])

	def test_un_seul_bl_de_deux_commandes_avec_les_prix_de_vente(self):
		self.vente("A", 100, 80)
		self.db.execute("INSERT INTO `tabSales Order Item` VALUES ('L','A','I',50,1)")
		self.db.execute("UPDATE `tabDelivery Note Item` SET so_detail='L', item_code='I'")
		self.db.execute("INSERT INTO `tabSales Order` (name, grand_total) VALUES ('B',25)")
		self.ligne("R", "B", 25)
		self.payer("B", 25)
		data = self.fiche()
		self.assertEqual(data["non_payes"], 100)
		self.assertEqual(data["total"], 125)
		r, = data["retours"]
		self.assertEqual(r["commandes"], ["A", "B"])
		self.assertEqual(r["articles"], "2 × Filtre A, 2 × Filtre B")
		self.assertIn("À régler · 25,000 DT", r["verdict"])

	def test_ancien_avoir_lie_au_bl_sans_indiquer_la_commande(self):
		self.vente("A", 100, 100)
		self.db.execute("INSERT INTO `tabSales Order` (name, grand_total) VALUES ('B',25)")
		self.ligne("R", "B", 25)
		self.ecriture(125, bl="R")
		self.db.execute("UPDATE `tabJournal Entry Account` SET user_remark=NULL")
		self.assertEqual(self.fiche()["retours"][0]["verdict"], "Avoir de 125,000 DT")

	def test_timbre_sur_un_retour_integral_impaye_seulement(self):
		self.vente("A", 36, 35)
		self.db.execute("UPDATE `tabDelivery Note` SET grand_total=-36")
		data = self.fiche()
		self.assertEqual((data["total"], data["non_payes"]), (35, 36))
		self.db.execute("UPDATE `tabSales Order` SET grand_total=100")
		self.assertEqual(self.fiche()["non_payes"], 35)

	def test_plusieurs_retours_plafonnes_ensemble_par_vente(self):
		self.vente("A", 120, 60)
		self.db.execute("""INSERT INTO `tabDelivery Note` (name, customer, total, grand_total, posting_date)
			VALUES ('R2','C',-40,-40,'2026-12-31')""")
		self.ligne("R2", "A", 40)
		self.payer("A", 70.125)
		self.assertEqual(self.fiche()["non_payes"], 49.875)
		self.db.execute("UPDATE `tabPayment Entry` SET docstatus=2")
		self.assertEqual(self.fiche()["non_payes"], 100)

	def test_vente_payee_avoir_lie_et_aucune_donnee_de_journal(self):
		self.vente("A", 131, 120)
		self.payer("A", 131)
		self.ecriture(120, bl="R")
		data = self.fiche()
		self.assertEqual(data["non_payes"], 0)
		self.assertEqual(data["retours"], [dict(name="R", commandes=["A"], articles="2 × Filtre A",
			date="2026-12-31", rendu=120, verdict="Avoir de 120,000 DT")])

	def test_dette_diminuee_avoir_et_reste_en_attente(self):
		self.vente("A", 100, 100)
		self.payer("A", 100, "Chèque", "Chèques - A&S")
		self.ecriture(70, bl="R")
		trace = {"parts": {"J": {"dette": 40, "cible": 100}}}
		with patch("customization_app.dette_reglement_retour.lire_trace", return_value=trace):
			data = self.fiche()
		self.assertEqual(data["non_payes"], 0)
		self.assertEqual(data["retours"][0]["verdict"],
			"Dette diminuée de 40,000 DT · Avoir de 30,000 DT · Attend l’encaissement · 30,000 DT")

	def test_reglement_par_ecriture_et_dette_comptent_deja_sur_la_fiche(self):
		self.vente("A", 100, 80)
		self.payer("A", 40, "Dette non payée", "Dettes - A&S")
		self.ecriture(60, reference="A", mode="Avoir client")
		self.assertEqual(self.fiche()["non_payes"], 0)
		self.db.execute("UPDATE `tabJournal Entry` SET mode_of_payment=NULL")
		self.assertEqual(self.fiche()["non_payes"], 0)
		self.db.execute("UPDATE `tabJournal Entry` SET docstatus=2")
		self.assertEqual(self.fiche()["non_payes"], 60)

	def test_paiement_sur_facture_lu_une_seule_fois(self):
		self.vente("A", 150, 100)
		self.db.execute("INSERT INTO `tabSales Invoice` VALUES ('F',1,0,'S','C',150,'N')")
		self.db.execute("INSERT INTO `tabSales Invoice Item` VALUES ('F','A',110), ('F','A',40)")
		self.payer("F", 95, typ="Sales Invoice")
		self.assertEqual(self.fiche()["non_payes"], 55)

	def test_facture_groupee_les_paiements_identifies_restent_sur_leur_commande(self):
		self.vente("A", 100, 100)
		self.vente("B", 100, 100, "R2")
		self.db.execute("INSERT INTO `tabSales Invoice` VALUES ('F',1,0,'S','C',200,'N')")
		self.db.execute("INSERT INTO `tabSales Invoice Item` VALUES ('F','A',100), ('F','B',100)")
		self.payer("F", 100, typ="Sales Invoice")
		self.assertEqual(self.fiche()["non_payes"], 100)
		self.db.execute("UPDATE `tabPayment Entry` SET reference_no='B'")
		self.assertEqual(self.fiche()["non_payes"], 100)
		self.db.execute("UPDATE `tabPayment Entry` SET reference_no=NULL, custom_source_sales_order='B'")
		self.assertEqual(self.fiche()["non_payes"], 100)
		self.db.execute("DELETE FROM `tabPayment Entry Reference`")
		self.assertEqual(self.fiche()["non_payes"], 100)

	def test_echange_et_bl_sans_commande_visibles_sans_correction(self):
		self.vente("A", 90, 90)
		self.vente("B", 70, 70, "R2")
		self.db.execute("UPDATE `tabDelivery Note` SET custom_echange_de='L' WHERE name='R'")
		self.db.execute("UPDATE `tabDelivery Note Item` SET against_sales_order=NULL WHERE parent='R2'")
		data = self.fiche()
		self.assertEqual(data["non_payes"], 0)
		self.assertEqual(data["retours"][0]["commandes"], [])
		self.assertEqual(data["total"], 160)

	def test_erreur_sur_les_retours_ou_seulement_sur_les_paiements(self):
		self.vente("A", 30, 30)
		with patch.object(F, "_non_payes", side_effect=RuntimeError):
			data = unwrap(F.pour_fiche)("C")
			self.assertTrue(data["indisponible"])
			self.assertEqual(data["total"], 30)
		with patch.object(A, "lire_retours", side_effect=RuntimeError):
			self.assertEqual(unwrap(F.pour_fiche)("C"), {"retours": [], "indisponible": True})
