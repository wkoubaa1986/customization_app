import unittest
from unittest.mock import patch

import frappe
from aquaworld_ia.documents_produit import lots_fiches
from customization_app import assistant_documents_produit as F, mcp_articles, mcp_dev
from customization_app.sessions_articles import fiches, worker
from customization_app.tests import test_fiches_directes as direct


class LotsMCP(unittest.TestCase):
    def setUp(self):
        t = direct.TestFichesDirectes()
        t.setUp()
        self.addCleanup(t.doCleanups)

    def verifier(self, nom, args, lecture=False):
        with patch.object(fiches, "verifier_sessions") as controle, patch.object(
                lots_fiches, nom, return_value={"suivant": "test"}) as outil:
            for serveur, appeler in ((mcp_articles, mcp_articles._appeler), (mcp_dev, mcp_dev.appeler)):
                schema = next(o for o in serveur.liste() if o["name"] == nom)
                self.assertEqual(schema["annotations"]["readOnlyHint"], lecture)
                self.assertFalse(schema["inputSchema"]["additionalProperties"])
                self.assertNotIn("session", schema["inputSchema"]["properties"])
                self.assertEqual(appeler(nom, args)["resultat"], {"suivant": "test"})
                self.assertEqual(worker.source_rpc.call_args.args, ("read_tool" if lecture else "write_fiche",))
                if args.get("appliquer"):
                    controle.assert_called_with(nom, args, {})
                else:
                    controle.assert_not_called()
            self.assertEqual(outil.call_count, 2)

    def test_actualiser_fiche(self):
        self.verifier("actualiser_fiche", dict(code="M", domaines=["donnees"]))
        self.verifier("actualiser_fiche", dict(document="D", appliquer=1))
        with patch.object(fiches, "actif", return_value=False), self.assertRaises(frappe.PermissionError):
            F.actualiser_fiche("M")

    def test_synchroniser_variantes(self):
        self.verifier("synchroniser_variantes", dict(code="M", variantes=[], appliquer=1))

    def test_valider_fiches_lot(self):
        self.verifier("valider_fiches_lot", dict(code="M", toutes=1))
        self.verifier("valider_fiches_lot", dict(documents=["V1"], appliquer=1, jeton_lot="a" * 64))

    def test_regenerer_pdf_lot(self):
        self.verifier("regenerer_pdf_lot", dict(documents=["V1"]))
        self.verifier("regenerer_pdf_lot", dict(code="M", toutes=1, appliquer=1))

    def test_suivre_lot_fiches(self):
        self.verifier("suivre_lot_fiches", dict(lot="L"), lecture=True)
        with patch.object(fiches, "actif", return_value=False), self.assertRaises(frappe.PermissionError):
            direct.TestFichesDirectes.source("read_tool", tool="suivre_lot_fiches", arguments={}, user="auteur")
