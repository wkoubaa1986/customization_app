"""Contrats MCP et validations sans base ni appel réseau."""
import base64
import json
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

    def test_description_reglages_et_consignes_du_mcp(self):
        for champ in ("variante_modele", "consignes_variantes", "consignes", "mises_en_page", "modele_fiche", "plans"):
            self.assertIn(champ, F.CHAMPS_DOSSIER)
            self.assertIn(champ, F.OUTILS["preparer_dossier_produit"][0])
            self.assertIn(champ, F.INSTRUCTIONS)
        for mot in ("titre", "légendes", "forcer=1", "raison_actualisation", "appel_ia"):
            self.assertIn(mot, F.INSTRUCTIONS)

    def test_fiche_une_page_dans_les_deux_catalogues(self):
        from customization_app import mcp_articles
        with patch.object(D.T, "enabled", return_value=True):
            for serveur in (D, mcp_articles):
                outils = {o["name"]: o for o in serveur.liste()}
                for nom, requis in (("gabarit_fiche_une_page", []), ("essayer_fiche_une_page", ["document"])):
                    outil = outils[nom]
                    self.assertTrue(outil["annotations"]["readOnlyHint"])
                    self.assertFalse(outil["annotations"]["openWorldHint"])
                    self.assertEqual(outil["inputSchema"]["required"], requis)
                    self.assertIn("session", outil["inputSchema"]["properties"])
                for nom in ("preparer_dossier_produit", "lire_document_produit", "corriger_document_produit"):
                    for mot in ("Fiche détaillée", "Fiche 1 page", "modele_fiche", "une_page", "sous_titre",
                                "points_cles", "Avant de lancer la rédaction"):
                        self.assertIn(mot, outils[nom]["description"])
                        self.assertIn(mot, serveur.CATALOGUE["instructions"]())

    def test_apercu_et_refus_avant_mise_en_file_de_la_mere_corrigee(self):
        from aquaworld_ia.documents_produit import service as api, variantes as V, structure as S
        d = frappe._dict(name="D", article="A", variante_modele="EXEMPLE")
        ctx = dict(consignes="Texte commun", variantes=[dict(name="B")])
        v = frappe._dict(name="M", numero=5, empreinte_context=S.empreinte(ctx), contexte_json=json.dumps(ctx))
        def article(code):
            return frappe._dict(name=code, variant_of="A" if code != "A" else "")
        def refuser(message):
            raise ValueError(message)
        with patch.object(frappe, "db", MagicMock()), patch.object(frappe, "throw", side_effect=refuser), \
                patch.object(frappe, "has_permission"), patch.object(frappe, "get_doc"), patch.object(frappe, "enqueue") as file, \
                patch.object(F, "_api", return_value=api), patch.object(api, "dossier", return_value=d), \
                patch.object(api.C, "article_lisible", side_effect=article), patch.object(api, "document", return_value=v), \
                patch.object(api.C, "contexte", return_value=ctx), patch.object(V, "mere_courante", return_value=v), \
                patch.object(api, "creer") as creer:
            def apercu(code="B", forcer=0):
                return F.generer_fiches_techniques([code], forcer=forcer, ia_du_site=1)["travaux"][0]["mere"]
            self.assertFalse(apercu()["reecriture"])
            d.consignes_variantes = "Une règle différente"
            self.assertFalse(apercu()["reecriture"])
            self.assertTrue(apercu("C")["forcer_requis"])
            self.assertTrue(apercu(forcer=1)["forcer_requis"])
            ctx["consignes"] = "La mère a changé"
            decision = apercu()
            self.assertIn("consignes", decision["raison"])
            self.assertTrue(decision["reecriture"] and decision["forcer_requis"])
            self.assertIn("corrections", decision["avertissement"])
            with self.assertRaisesRegex(ValueError, "forcer=1"):
                F.generer_fiches_techniques(["B"], appliquer=1, ia_du_site=1)
            F._verifier_mere(decision, 1)
            file.assert_not_called()
            creer.assert_not_called()
            v.contexte_json = json.dumps(dict(ctx, correction_humaine=False))
            self.assertFalse(apercu()["forcer_requis"])
            v.contexte_json = json.dumps(dict(ctx, correction_humaine=True))
            self.assertTrue(apercu()["forcer_requis"])

    def test_choix_exact_verifie_des_l_apercu(self):
        from aquaworld_ia.documents_produit import service as api
        d = frappe._dict(name="D", article="A", variantes=[frappe._dict(article="B")])
        fiche = frappe._dict(name="V", dossier="D", langue="fr", variante="B",
                             type_document=F.GENRE, statut="Brouillon")
        with patch.object(F, "_api", return_value=api), patch.object(frappe, "get_meta"), \
                patch.object(frappe, "db", MagicMock()), patch.object(api, "dossier", return_value=d), \
                patch.object(api.C, "article_lisible", return_value=frappe._dict(name="A")), \
                patch.object(api, "document", return_value=fiche) as lire:
            with self.assertRaisesRegex(ValueError, "validée"):
                F.preparer_dossier_produit("A", dict(variante_modele="V"))
            fiche.statut = "Validé"
            self.assertFalse(F.preparer_dossier_produit("A", dict(variante_modele="V"))["applique"])
            lire.assert_called_with("V")
            with self.assertRaisesRegex(ValueError, "cochée"):
                F.preparer_dossier_produit("A", dict(variante_modele="V", variantes=[]))


if __name__ == "__main__":
    unittest.main()
