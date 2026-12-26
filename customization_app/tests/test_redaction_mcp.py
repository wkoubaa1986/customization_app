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
            lire.assert_called_once_with("V", 0, 50, 1)

    def test_media_page_source(self):
        with patch("aquaworld_ia.documents_produit.medias.voir", return_value=(
                {"source": "S1 p.3", "texte": "pompe"}, b"\x89PNG\r\n\x1a\n")):
            r = self.appel("voir_media_fiche", code="V", media="S1", page=3)
            self.assertEqual(r["structuredContent"]["images"], ["S1 p.3"])
            self.assertEqual(r["content"][1]["type"], "image")

    def test_apercu_traverse_les_deux_processus(self):
        image = b"\x89PNG\r\n\x1a\n"
        doc = frappe._dict(name="S", etat="Ouverte")
        with patch("aquaworld_ia.documents_produit.apercu.apercu_fiche",
                   return_value=({"empreinte": "vue"}, [("Fiche p.1", image)], 1)), \
                patch.object(mcp.T, "load", return_value=doc), patch.object(mcp.T, "call_worker") as worker_session, \
                patch.object(frappe, "conf", frappe._dict(articles_session_medias=True, articles_session_id="S")):
            source = self.appel("apercu_fiche", document="F")
            self.assertEqual(source["structuredContent"]["environnement"], "Source publiée")
            worker_session.side_effect = lambda doc, op, **args: self.source(op, session=doc.name, **args)
            with patch.object(sandbox, "active", return_value=True), patch.object(sandbox, "isolate_http"), patch.object(sandbox, "lock"):
                copie = self.appel("apercu_fiche", document="F", session="S")
            self.assertEqual(copie["structuredContent"]["environnement"], "Session S")
            self.assertEqual(copie["content"][1], source["content"][1])

    def test_recherche_et_exemple_conservent_les_lectures_historiques(self):
        with patch("aquaworld_ia.documents_produit.redaction.fiches_validees", return_value={"fiches": []}) as chercher, \
                patch("aquaworld_ia.documents_produit.redaction.exemple", return_value={"plan": []}) as exemple, \
                patch("aquaworld_ia.documents_produit.service.lister", return_value=[]), \
                patch("aquaworld_ia.documents_produit.service.lire_document", return_value={"doc": {}}):
            self.assertIn("dossiers", self.appel("documents_produit", code="A")["structuredContent"]["resultat"])
            self.assertIn("pages", self.appel("lire_document_produit", document="F")["structuredContent"]["resultat"])
            chercher.assert_not_called()
            exemple.assert_not_called()
            self.appel("documents_produit", validees=1, groupe="G", format_fiche="une_page")
            chercher.assert_called_once_with(None, None, None, "G", "une_page", 0, 20)
            self.appel("lire_document_produit", document="F", exemple=1)
            exemple.assert_called_once_with("F")
