import json
import unittest
from unittest.mock import Mock, patch

import frappe
from aquaworld_ia.documents_produit import formats, service
from customization_app import assistant_documents_produit as outils, configurer_medias_documents_dev as config
from customization_app import mcp_articles as mcp, mcp_chatgpt as transport
from customization_app.sessions_articles import runner, worker, sandbox


class TestFormatsMCP(unittest.TestCase):
    def setUp(self):
        for module, nom, valeur in (
            (mcp.T, "enabled", lambda: True), (mcp.T, "access", Mock()),
            (frappe, "session", frappe._dict(user="lecteur")), (frappe, "set_user", Mock()),
            (frappe, "only_for", Mock()), (frappe, "db", Mock()), (frappe, "enqueue", Mock()),
            (frappe, "conf", frappe._dict()), (sandbox, "active", lambda: False), (worker, "source_rpc", self.source),
        ):
            self.enterContext(patch.object(module, nom, valeur))

    @staticmethod
    def source(operation, **args):
        return json.loads(json.dumps(runner.execute(dict(operation=operation, **args))))

    def tearDown(self):
        frappe.enqueue.assert_not_called()
        frappe.db.commit.assert_not_called()

    def test_lecture_source_et_contrat_ecriture(self):
        outils_mcp = {o["name"]: o for o in mcp.liste()}
        self.assertTrue(outils_mcp["formats_fiche"]["annotations"]["readOnlyHint"])
        self.assertFalse(outils_mcp["enregistrer_format_fiche"]["annotations"]["readOnlyHint"])
        self.assertEqual(config.DROITS["Format Fiche"], ("read", "create"))
        with patch.object(formats, "consulter", return_value={"fiches": []}) as lire:
            r = transport.traiter({"method": "tools/call", "params": {"name": "formats_fiche",
                "arguments": {"identifiant": "A · v2", "anciennes_versions": 1}}},
                mcp._appeler, mcp.CATALOGUE)["result"]
            self.assertFalse(r["isError"], r["structuredContent"])
            self.assertIn("code", r["structuredContent"]["resultat"]["dessin"])
            lire.assert_called_once_with("A · v2", 1, 0, 0)
        with self.assertRaises(frappe.PermissionError):
            runner.execute(dict(operation="read_tool", tool="enregistrer_format_fiche"))

    def test_creation_et_refus_ecriture_dans_une_copie(self):
        with patch.object(formats, "enregistrer", return_value={"applique": True}) as creer:
            r = outils.enregistrer_format_fiche({"nom": "A"}, document="DOC", appliquer=1)
            self.assertTrue(r["applique"])
            frappe.conf.articles_session_id = "S"
            with self.assertRaises(ValueError):
                outils.enregistrer_format_fiche({"nom": "A"}, appliquer=1)
            creer.assert_called_once_with({"nom": "A"}, None, "DOC", 1, None)

    def test_application_par_code_et_apercu_par_defaut(self):
        with patch("aquaworld_ia.documents_produit.contexte.article_lisible"), \
                patch.object(formats, "appliquer_au_code", return_value={"changements": {}}) as comparer:
            outils.preparer_dossier_produit("V", {"format_fiche": "A · v1"})
            comparer.assert_called_once_with("V", "A · v1", 0, None)
            with self.assertRaises(ValueError):
                outils.preparer_dossier_produit("V", {"format_fiche": "A · v1", "consignes": ""}, 1)

    def test_conformite_figure_meme_sans_pdf(self):
        f = {**formats.normaliser({"nom": "A"}), **formats.reference("A · v1")}
        retour = {"doc": {"langue": "fr"}, "contexte": {"format_fiche": {"id": f["id"]}}, "contenu": {}}
        with patch.object(service, "lire_document", return_value=retour), patch.object(formats, "lire", return_value=f):
            r = outils.lire_document_produit("D")
            self.assertFalse(r["conformite"]["conforme"])
            self.assertIsNone(r["conformite"]["pages"])
