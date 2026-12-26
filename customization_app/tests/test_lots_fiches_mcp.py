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

    def test_parcours_direct_et_compatibilite(self):
        for serveur, version in ((mcp_articles, "2.5.0"), (mcp_dev, "1.5.0")):
            self.assertEqual(serveur.CATALOGUE["version"], version)
            directes = serveur.CATALOGUE["instructions"]()
            parcours = directes.split("Pour actualiser une gamme,")[1].split("Détails des autres opérations")[0]
            for nom in ("dossier_redaction", "diagnostiquer_fiche", "actualiser_fiche", "enregistrer_fiches",
                        "confirmer_fiche", "apercu_fiche", "valider_fiches(", "synchroniser_variantes",
                        "enregistrer_fiches", "valider_fiches_lot", "jeton_lot", "regenerer_pdf_lot", "suivre_lot_fiches"):
                self.assertIn(nom, parcours)
                parcours = parcours.split(nom, 1)[1]
            outils = {o["name"]: o["inputSchema"] for o in serveur.liste()}
            for nom in ("dossier_redaction", "apercu_fiche", "enregistrer_fiches", "valider_fiches", "formats_fiche"):
                contrat = F.OUTILS_DIRECTS.get(nom) or F.OUTILS[nom]
                self.assertEqual(set(outils[nom]["properties"]), set(contrat[1]))
                self.assertEqual(set(outils[nom].get("required", [])), set(contrat[3]))
            with patch.dict(frappe.conf, articles_fiches_directes=0):
                self.assertFalse(set(serveur.CATALOGUE["outils"]) & F.OUTILS_LOTS)
                self.assertNotIn("valider_fiches_lot", serveur.CATALOGUE["instructions"]())
