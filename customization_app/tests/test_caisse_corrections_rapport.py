"""Recettes, exclusions et changements de mains. Tests sans site."""
from copy import deepcopy
import sqlite3
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import argent_liquide as AL
from customization_app import caisse_cloture as CL
from customization_app import caisse_collecte as CC
from customization_app import caisse_encaissement_aramex as AR
from customization_app import caisse_paiements as CP
from customization_app import rapport_caisse_journaliere as R
from customization_app import sous_traitant_caisse as ST

JOUR = "2026-12-10"


class TestTotaux(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))

    def rapport(self, modes):
        pes = [dict(name=m, mode_of_payment=m, paid_amount=v, posting_date=JOUR) for m, v in modes.items()]
        self.db.sql.return_value = [frappe._dict(employee_id="A", employee_name="A", user_email="a")]
        self.db.get_value.return_value = dict(grand_total=sum(modes.values()), transaction_date=JOUR, docstatus=1)
        with patch.object(frappe, "get_all", return_value=[]), patch.object(R, "_taches", return_value=[]), \
                patch.object(R, "_exclusions", return_value=(set(), set())), \
                patch.object(CC, "peut_voir_toutes_les_caisses", return_value=True), \
                patch.object(R, "_depenses_caisse", return_value=[]), patch.object(CP, "_champ_existe", return_value=False), \
                patch.object(R, "_unbilled_sos", return_value=[dict(name="SO")]), \
                patch.object(R, "_paiements_anciennes_commandes", return_value={"paiements": []}), \
                patch("customization_app.caisse_garde.attributions", return_value={}), \
                patch.object(R, "_links", return_value=([], [], pes)), patch.object(R, "_repartitions", return_value={}):
            return R.get_data(JOUR, JOUR, "A")

    def test_dette_et_perte_restees_visibles(self):
        modes = {"Espèces": 15, "Chèque": 103, "Traite bancaire LC": 42, "Carte de crédit": 6.7,
                 "Dette non payée": 400, "Perte de paiement": 8}
        data = self.rapport(modes)
        emp = data["employees"][0]
        self.assertEqual(emp["total"], 166.7)
        self.assertEqual(emp["orders"][0]["total_paid"], 166.7)
        self.assertEqual(emp["orders"][0]["total_affecte"], 574.7)
        self.assertEqual(data["recap"]["par_mode"], modes)
        self.assertEqual(data["recap"]["par_employe"][0]["total"], 166.7)
        self.assertEqual(data["recap"]["grand_total"], 166.7)
        self.assertEqual(CL._controles(data)[0]["montant"], 400)
        with patch.object(CL, "get_data", return_value=data), patch.object(CL, "debut_periode", return_value=JOUR), \
                patch.object(AL, "apports", return_value=[]):
            m = CL._mesures("A", JOUR)
        self.assertEqual((m["encaissements_especes"], m["total_cheques"], m["total_traites"],
                          m["total_autres_modes"]), (15, 103, 42, 6.7))
        CP.ajouter_orphelins(data, "A", [dict(mode="Espèces", amount=10)])
        self.assertEqual(data["recap"]["grand_total"], 176.7)

    def test_dette_seule_ne_disparait_pas_de_la_grille(self):
        data = self.rapport({"Dette non payée": 95})
        self.assertEqual(data["recap"]["par_employe"][0]["total"], 0)
        self.assertEqual(CC.activite_par_caisse(data)["A"]["par_mode"], {"Dette non payée": 95})

    def test_exclusion_commande_directe_ou_facture(self):
        # Exécuter les trois branches SQL de _links, avec et sans facture liée.
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE `tabSales Invoice`(name, grand_total, docstatus);
            CREATE TABLE `tabSales Invoice Item`(parent, sales_order);
            CREATE TABLE `tabDelivery Note`(name, grand_total, docstatus);
            CREATE TABLE `tabDelivery Note Item`(parent, against_sales_order);
            CREATE TABLE `tabPayment Entry`(name, posting_date, creation, paid_amount, mode_of_payment,
                reference_no, owner, docstatus, payment_type, custom_exclu_caisse);
            CREATE TABLE `tabPayment Entry Reference`(parent, reference_doctype, reference_name);
            INSERT INTO `tabPayment Entry` VALUES ('X', '', '', 90, 'Espèces', '', '', 1, 'Receive', 1),
                ('Y', '', '', 45, 'Espèces', '', '', 1, 'Receive', NULL);
            INSERT INTO `tabPayment Entry Reference` VALUES ('X','Sales Order','SO'), ('Y','Sales Order','SO');
        """)
        self.db.sql.side_effect = lambda q, v, **kw: [frappe._dict(r) for r in db.execute(q.replace("%s", "?"), v)]
        self.assertEqual([x.name for x in R._links("SO")[2]], ["Y"])
        db.executescript("""
            INSERT INTO `tabSales Invoice` VALUES ('F',135,1);
            INSERT INTO `tabSales Invoice Item` VALUES ('F','SO');
        """)
        self.assertEqual([x.name for x in R._links("SO")[2]], ["Y"])
        db.execute("INSERT INTO `tabPayment Entry Reference` VALUES ('X','Sales Invoice','F')")
        self.assertEqual([x.name for x in R._links("SO")[2]], ["Y"])
        db.execute("UPDATE `tabPayment Entry` SET custom_exclu_caisse=0")
        self.assertCountEqual([x.name for x in R._links("SO")[2]], ["X", "Y"])

    def test_exclusion_conserve_la_justification_sans_activer_la_grille(self):
        p = dict(name="X", saisi_par="A", mode="Chèque", amount=90, exclu=True)
        data = {"anciens": {"paiements": [p]}}
        self.assertEqual(CL._controles(data)[0]["cle"], "ancien_exclu:X")
        self.assertEqual(CC.activite_par_caisse(data), {})
        self.assertEqual(CP.pris_par(data, "A"), [])
        order = {"payments": [p], "tache_status": "Cancelled"}
        self.assertEqual(R.totaux_des_commandes([order]), {})
        self.assertEqual(CL.compte_commande(order), {})
        self.assertFalse(CC.commande_active(order))


class TestCopies(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.orig = frappe._dict(name="P", custom_cloture_caisse="C", flags=frappe._dict(), references=[],
                                 cancel=Mock(), mode_of_payment="Espèces", paid_amount=90, reference_date=JOUR)
        self.copie = deepcopy(self.orig)
        self.copie.update(name="P2", insert=Mock(), submit=Mock())
        self.enterContext(patch.object(frappe, "copy_doc", return_value=self.copie))

    def test_aramex(self):
        self.assertIsNone(AR._paiement_depuis(self.orig, 70).custom_cloture_caisse)
        self.assertEqual(self.orig.custom_cloture_caisse, "C")

    def test_transfert_au_collecteur(self):
        cloture = frappe._dict(name="C", caisse="A", collecte_le=JOUR, collecte_par="B", date_cloture=JOUR)
        with patch.object(ST, "compte_du_sous_traitant", return_value="Compte"), \
                patch.object(ST, "encaissements_a_transferer", return_value=[self.orig]), \
                patch.object(frappe, "get_doc", side_effect=[self.orig, Mock(), Mock()]), \
                patch.object(frappe, "delete_doc"), patch.object(frappe, "format_value", return_value=""), \
                patch.object(ST, "_", str):
            ST.transferer(cloture)
        self.assertIsNone(self.copie.custom_cloture_caisse)
        self.copie.submit.assert_called_once()

    def test_amendement_de_la_meme_piece_conserve_le_lien(self):
        self.db.get_value.return_value = "C"
        doc = frappe._dict(amended_from="P")
        doc.set = doc.__setitem__
        CP.heriter(doc)
        self.assertEqual(doc.custom_cloture_caisse, "C")
