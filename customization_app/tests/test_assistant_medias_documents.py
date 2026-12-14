"""Contrats MCP et validations sans base ni appel réseau."""
import base64
import io
import unittest
from unittest.mock import patch, MagicMock

import frappe
from PIL import Image
from customization_app import assistant_medias as P, assistant_documents_produit as F, mcp_dev as D


def photo(couleur="red"):
    out = io.BytesIO()
    Image.new("RGB", (4, 4), couleur).save(out, format="PNG")
    return out.getvalue()


class TestMediasDocuments(unittest.TestCase):
    def test_image_reelle_pas_extension_ou_mime_seul(self):
        self.assertEqual(P._verifier_image(photo()), "png")
        with patch.object(frappe, "throw", side_effect=ValueError):
            for contenu in (b"<svg onload='bad()'/>", b"not image", b"", b"x" * (P.MAX_IMAGE + 1)):
                with self.assertRaises(ValueError):
                    P._verifier_image(contenu)

    def test_source_unique_base64_et_nom_nettoye(self):
        r = P._preparer({"contenu_base64": base64.b64encode(photo()).decode(), "nom": "../../photo.exe"})
        self.assertEqual(r["nom"], "photo.png")
        with patch.object(frappe, "throw", side_effect=ValueError):
            for spec in ({}, {"url": "https://x", "fichier": "y"}, {"contenu_base64": "???"}, {"sql": "x"}):
                with self.assertRaises(ValueError):
                    P._preparer(spec)

    def test_url_interne_et_identifiants_refuses(self):
        with patch.object(frappe, "throw", side_effect=ValueError), patch.object(P.socket, "getaddrinfo", return_value=[(None,None,None,None,("127.0.0.1",80))]):
            for url in ("http://localhost/a.png", "file:///etc/passwd", "https://user:secret@example.com/a.png", "https://example.com:8000/a.png"):
                with self.assertRaises(ValueError):
                    P._cible_publique(url)

    def test_redirection_interne_refusee_avant_connexion(self):
        pool = MagicMock()
        pool.urlopen.return_value.status = 302
        pool.urlopen.return_value.headers = {"Location": "http://127.0.0.1/secret"}
        addresses = [(None,None,None,None,("93.184.216.34",443))]
        def resolve(host, *args, **kwargs):
            return addresses if host == "example.com" else [(None,None,None,None,("127.0.0.1",80))]
        with patch.object(frappe, "throw", side_effect=ValueError), patch.object(P.socket, "getaddrinfo", side_effect=resolve), patch("urllib3.HTTPSConnectionPool", return_value=pool) as connexion, patch("urllib3.HTTPConnectionPool") as interne:
            with self.assertRaises(ValueError):
                P._telecharger("https://example.com/photo.png")
            self.assertEqual(connexion.call_args.args[0], "93.184.216.34")
            self.assertEqual(connexion.call_args.kwargs["assert_hostname"], "example.com")
            interne.assert_not_called()

    def test_lots_explicites_bornes(self):
        self.assertEqual(F._liste(["A", "A", "B"]), ["A", "B"])
        with patch.object(frappe, "throw", side_effect=ValueError):
            for value in ([], "null", [""], list(map(str, range(21))), {"all": True}):
                with self.assertRaises(ValueError):
                    F._liste(value)

    def test_nouveaux_outils_uniquement_catalogue_dev(self):
        from customization_app import mcp_chatgpt as M
        outils = {t["name"]: t for t in D.liste()}
        for nom in P.OUTILS.keys() | F.OUTILS.keys():
            self.assertIn(nom, outils)
            self.assertNotIn(nom, M.CATALOGUE["outils"])
        self.assertTrue(outils["articles_sans_fiche_technique"]["annotations"]["readOnlyHint"])
        self.assertFalse(outils["generer_fiches_techniques"]["annotations"]["readOnlyHint"])
        self.assertIn("codes", outils["generer_fiches_techniques"]["inputSchema"]["required"])


if __name__ == "__main__":
    unittest.main()
