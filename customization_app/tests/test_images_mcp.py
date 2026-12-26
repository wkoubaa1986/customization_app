import base64
import json
import unittest
from unittest.mock import patch

import frappe
from customization_app import mcp_chatgpt as mcp
from customization_app.mcp_fichiers import ImagesMCP, PLAFOND_IMAGES
from customization_app.sessions_articles import medias, service

PNG = b"\x89PNG\r\n\x1a\n"
JPEG = b"\xff\xd8\xff"
APPEL = {"method": "tools/call", "params": {"name": "moi"}, "id": 1}


class TestImages(unittest.TestCase):
    def test_resume_et_transport_des_deux_types(self):
        images = ImagesMCP.paginer({"modele": "A"}, [("A p.1", PNG), ("B p.1", JPEG)], 0, 2)
        with patch.object(frappe, "only_for"), patch.object(medias.documents, "documents_produit", return_value=images):
            rpc = json.loads(json.dumps(medias.appeler("documents_produit", {})))
        for nom, session in (("apercu_fiche", None), ("voir_media_fiche", "S")):
            resultat = service._resultat(nom, rpc, session)
            r = mcp.traiter(APPEL, lambda *_: resultat)["result"]
            texte, png, jpeg = r["content"]
            self.assertEqual(json.loads(texte["text"]), r["structuredContent"])
            self.assertEqual(r["structuredContent"]["images"], ["A p.1", "B p.1"])
            self.assertIsNone(r["structuredContent"]["debut_suivant"])
            self.assertEqual(r["structuredContent"].get("session"), session)
            for bloc, mime, source in ((png, "image/png", PNG), (jpeg, "image/jpeg", JPEG)):
                self.assertEqual((bloc["type"], bloc["mimeType"]), ("image", mime))
                self.assertEqual(base64.b64decode(bloc["data"]), source)
                self.assertNotIn(bloc["data"], texte["text"])
        self.assertNotIsInstance(service._resultat("fiche_article", rpc), ImagesMCP)
        self.assertEqual(len(mcp.traiter(APPEL, lambda *_: rpc)["result"]["content"]), 1)

    def test_pagination_cumulee_base64_et_resume(self):
        pages = [(str(i), PNG + b"x" * 1800000) for i in range(3)]
        infos = {"texte": "é" * 50000}
        r = ImagesMCP.paginer(infos, iter(pages), 0, 3)
        self.assertEqual(r.informations["debut_suivant"], 2)
        self.assertLess(len(mcp._reponse(mcp.traiter(APPEL, lambda *_: r)).data), PLAFOND_IMAGES)
        suite = ImagesMCP.paginer(infos, pages[2:], 2, 3)
        self.assertEqual(suite.informations["images"], ["2"])
        self.assertIsNone(suite.informations["debut_suivant"])
        for debut in (False, -1, 3):
            with self.assertRaises(ValueError):
                ImagesMCP.paginer({}, pages, debut, 3)
        with self.assertRaises(ValueError):
            ImagesMCP.paginer({}, [("pdf", b"%PDF-")], 0, 1)
