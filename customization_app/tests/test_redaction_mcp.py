import json
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app import mcp_articles as mcp, mcp_chatgpt as transport
from customization_app.sessions_articles import runner, worker, sandbox


class TestRedaction(unittest.TestCase):
    def setUp(self):
        for module, nom, valeur in (
            (mcp.T, "enabled", lambda: True), (mcp.T, "access", Mock()),
            (frappe, "session", frappe._dict(user="lecteur")), (frappe, "set_user", Mock()),
            (frappe, "only_for", Mock()), (frappe, "db", Mock()), (frappe, "enqueue", Mock()),
            (sandbox, "active", lambda: False), (worker, "source_rpc", self.source),
        ):
            self.enterContext(patch.object(module, nom, valeur))

    @staticmethod
    def source(operation, **args):
        return json.loads(json.dumps(runner.execute(dict(operation=operation, **args))))

    def appel(self, nom, **args):
        schema = next(o for o in mcp.liste() if o["name"] == nom)
        self.assertTrue(schema["annotations"]["readOnlyHint"])
        self.assertNotIn("session", schema["inputSchema"]["required"])
        r = transport.traiter({"method": "tools/call", "params": {"name": nom, "arguments": args}},
                              mcp._appeler, mcp.CATALOGUE)["result"]
        self.assertFalse(r["isError"], r["structuredContent"])
        frappe.enqueue.assert_not_called()
        return r

    def test_dossier_sans_session(self):
        with patch("aquaworld_ia.documents_produit.redaction.dossier_redaction", return_value={"dossier": None}) as lire:
            r = self.appel("dossier_redaction", code="V")
            self.assertEqual(r["structuredContent"], {"environnement": "Source publiée", "resultat": {"dossier": None}})
            lire.assert_called_once_with("V", 0)

    def test_media_page_source(self):
        with patch("aquaworld_ia.documents_produit.medias.voir", return_value=(
                {"source": "S1 p.3", "texte": "pompe"}, b"\x89PNG\r\n\x1a\n")):
            r = self.appel("voir_media_fiche", code="V", media="S1", page=3)
            self.assertEqual(r["structuredContent"]["images"], ["S1 p.3"])
            self.assertEqual(r["content"][1]["type"], "image")
