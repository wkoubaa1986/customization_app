"""Rapport de rapprochement : conservation des soldes et droits, sans site."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from customization_app import rapprochement_credit as R
from customization_app.tests.test_rapprochement_montants import source


class TestResumeRapprochement(TestCase):
    def test_frais_expliques_sans_etre_ajoutes_ou_deduits_de_la_dette(self):
        data = source()
        before = deepcopy(data)
        resume, lignes = R.resumer({"SO": data}, "2026-12-10")
        self.assertEqual(data, before)
        self.assertEqual(resume["total"], 276.962)
        self.assertEqual(resume["livree"], 275.962)
        self.assertEqual(resume["a_rapprocher"], 1)
        self.assertEqual(resume["frais_identifies"], 1)
        self.assertEqual(resume["reste_a_expliquer"], 0)
        self.assertTrue(lignes[0]["preuves"])

    def test_document_sans_dette_ne_devient_pas_une_dette(self):
        resume, lignes = R.resumer({}, "2026-12-10")
        self.assertEqual(lignes, [])
        self.assertTrue(all(v == 0 for v in resume.values()))

    def test_reliquat_affecte_a_sa_commande_impayee_jamais_a_une_soldee(self):
        impayee = source()
        impayee.update(company="SOCIETE", currency="TND")
        soldee = deepcopy(impayee)
        soldee.update(commande="SOLDEE", dettes=[], couvertures=[{"piece": "REGLEMENT", "montant": 276.962, "cibles": []}])
        soldee["frais_fixes"][0]["name"] = "SOLDEE"
        sources = {"SO": impayee, "SOLDEE": soldee}
        avant = deepcopy(sources)
        resume, lignes = R.resumer(sources, "2026-12-10")
        self.assertEqual(sources, avant)
        self.assertEqual((resume["total"], resume["livree"], resume["livree_non_datee"], resume["a_rapprocher"]),
                         (276.962, 276.962, 1, 0))
        par_commande = {l["commande"]: l for l in lignes}
        self.assertEqual(par_commande["SO"]["affectations_commandes"][0]["commande"], "SO")
        self.assertEqual(par_commande["SOLDEE"]["total"], 0)
        self.assertEqual(par_commande["SOLDEE"]["affectations_commandes"], [])
        self.assertEqual(resume["frais_identifies"], 1)

    def test_piece_synthetique_ne_devient_pas_lien_vers_un_paiement(self):
        data = source()
        data["dettes"][0]["piece"] = "solde:SO"
        self.assertFalse(any(d["doctype"] == "Payment Entry" for d in R._documents_source(data)))


class TestDroitsRapprochement(TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="lecteur@example.test")))
        self.throw = self.enterContext(patch.object(frappe, "throw", side_effect=frappe.PermissionError))
        self.doc = MagicMock(customer="CLIENT", customer_name="Client")
        self.get_doc = self.enterContext(patch.object(frappe, "get_doc", return_value=self.doc))
        self.perm = self.enterContext(patch.object(frappe, "has_permission", return_value=True))

    def test_guest_ne_lit_rien(self):
        frappe.session.user = "Guest"
        with self.assertRaises(frappe.PermissionError):
            R._autoriser("CLIENT")
        self.get_doc.assert_not_called()

    def test_client_et_reglements_necessitent_lecture(self):
        self.perm.return_value = False
        with self.assertRaises(frappe.PermissionError):
            R._autoriser("CLIENT")
        self.doc.check_permission.assert_called_once_with("read")

    def test_commande_d_autre_client_refusee(self):
        with self.assertRaises(frappe.PermissionError):
            R._autoriser("AUTRE", commande="SO")

    def test_documents_lies_proteges_par_les_permissions_natives(self):
        with patch.object(frappe, "get_list", return_value=["SO1"]) as read:
            with self.assertRaises(frappe.PermissionError):
                R._verifier_documents([{"doctype": "Sales Order", "name": n} for n in ("SO1", "SO2")])
            self.assertEqual(read.call_args.kwargs["filters"]["name"], ["in", ["SO1", "SO2"]])
