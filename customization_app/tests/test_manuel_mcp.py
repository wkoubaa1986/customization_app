"""Parcours source avec transport MCP, contrôle des appels IA et compilation XeLaTeX réelle."""
import copy
import json
import unittest
from unittest.mock import patch

import frappe
from aquaworld_ia.documents_produit import contexte as C, structure as S, traitement, variantes as V
from customization_app import assistant_documents_produit as F, mcp_articles as M, mcp_dev
from customization_app.tests import test_validation_fiches_mcp as base


class TestManuelMCP(unittest.TestCase):
    # Même dispositif hors site que pour les fiches du produit et de ses variantes.
    creer = base.TestValidationMCP.creer
    dernieres = base.TestValidationMCP.dernieres
    source = staticmethod(base.TestValidationMCP.source)
    outil = base.TestValidationMCP.outil
    tearDown = base.TestValidationMCP.tearDown

    def setUp(self):
        base.TestValidationMCP.setUp(self)
        self.d.consignes = "Attention ! Test local."
        self.d.variantes = []
        self.enterContext(patch.object(frappe, "get_all", self.liste))
        self.enterContext(patch.object(traitement, "traduire", side_effect=AssertionError))
        self.enterContext(patch.object(mcp_dev, "actif", return_value=True))
        self.manuel = dict(type_document=F.MANUEL)
        self.contenu = dict(titre="Notice", sections=[dict(titre="Sécurité", texte=self.d.consignes, source="Consignes")])

    def liste(self, dt, **kw):
        if dt == C.DOCUMENT:
            f = kw["filters"]
            return [v for v in reversed(list(self.docs.values())) if v.type_document == f["type_document"]
                    and v.langue == f["langue"] and not v.variante][:1]
        return ["D"] if dt == C.DOSSIER else []

    def valeur(self, dt, nom, champ, **options):
        if dt == "Aquaworld IA Langue":
            return None
        return base.TestValidationMCP.valeur(self, dt, nom, champ, **options)

    def test_schemas_et_refus(self):
        for serveur in (M, mcp_dev):
            outils = {o["name"]: o["inputSchema"] for o in serveur.liste()}
            for nom in ("dossier_redaction", "formats_fiche", "enregistrer_format_fiche", "preparer_dossier_produit",
                        "documents_produit", "lire_document_produit", "apercu_fiche", "enregistrer_fiches",
                        "corriger_document_produit", "valider_fiches"):
                props = outils[nom]["properties"]
                self.assertEqual(props["type_document"]["enum"], list(S.TYPES))
                self.assertNotIn("session", props)
            for nom in ("apercu_fiche", "enregistrer_fiches"):
                self.assertTrue({"source_fr", "langue"} <= outils[nom]["properties"].keys())
        for action in ("traduire", "manuel"):
            with self.assertRaisesRegex(frappe.ValidationError, "ia_du_site"):
                M._appeler("lancer_document_produit", dict(action=action, dossier="D", appliquer=1))
        with self.assertRaises(ValueError):
            M._appeler("enregistrer_fiches", dict(code="M", variantes=[], **self.manuel))
        with self.assertRaises(ValueError):
            M._appeler("preparer_dossier_produit", dict(code="M", valeurs={"format_fiche": "F"}, **self.manuel))
        self.assertFalse(self.docs)
        frappe.enqueue.assert_not_called()

    def test_manuel_puis_traduction_sans_session(self):
        opts = self.manuel
        r = self.outil("enregistrer_fiches", code="M", contenu=self.contenu, appliquer=1, **opts)
        self.assertFalse(r["constats"])
        nom = r["document"]
        empreinte = self.outil("apercu_fiche", document=nom, **opts)
        self.assertEqual(self.outil("valider_fiches", document=nom, empreinte=empreinte, **opts)["statut"], "Validé")
        exemple = self.outil("lire_document_produit", document=nom, exemple=1, **opts)
        anglais = dict(exemple["contenu"], titre="Guide")
        anglais["sections"][0]["titre"] = "Safety"
        tr = dict(code="M", langue="en", source_fr=nom, contenu=anglais, **opts)
        e = self.outil("apercu_fiche", **tr)
        doc = self.outil("enregistrer_fiches", appliquer=1, **tr)["document"]
        self.assertEqual(self.outil("apercu_fiche", document=doc, **opts), e)
        invalide = copy.deepcopy(anglais)
        invalide["sections"][0]["texte"] = "Safe."
        with self.assertRaisesRegex(ValueError, "avertissement"):
            M._appeler("corriger_document_produit", dict(document=doc, contenu=invalide, appliquer=1, **opts))
        self.assertFalse(self.outil("valider_fiches", document=doc, empreinte=e, **opts)["joint"])
        self.assertEqual((self.docs[doc].source_fr, self.docs[doc].langue), (nom, "en"))
        self.assertEqual(json.loads(self.docs[doc].contexte_json)["redaction_agent"]["source_fr"], nom)
        V.joindre_pdf_article.assert_not_called()
        traitement.traduire.assert_not_called()
        frappe.enqueue.assert_not_called()

    def test_recette_sans_site(self):
        import io
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock

        import pymupdf
        from PIL import Image

        from aquaworld_ia.documents_produit import formats, latex, service
        from customization_app.tests import check_manuel_mcp_dev as recette

        self.d.update(modified="date", check_permission=Mock(), save=Mock(), variantes=[frappe._dict(article="V")],
                      sources=[frappe._dict(fichier="/files/test.pdf", article="", pages="1")],
                      images=[frappe._dict(image="/files/test.png", article="", legende="")], consignes="")
        fmt = dict(formats.normaliser(dict(nom=F.MANUEL, type_document=F.MANUEL, plan=recette.TITRES)),
                   **formats.reference(F.MANUEL + " · v1"))
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((20, 40), recette.TEST + "\n" + recette.ALERTE)
            fichier = pdf.tobytes()
        photo = io.BytesIO()
        Image.new("RGB", (36, 36), "blue").save(photo, format="PNG")
        dossier = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def octets(url):
            if url.startswith("/private/files/"):
                return (dossier / url.split("/")[-1]).read_bytes()
            return fichier if url.endswith("pdf") else photo.getvalue()

        def piece(url):
            return frappe._dict(file_url=url, file_name=url.split("/")[-1], content_hash="test",
                                get_content=lambda: octets(url),
                                is_private=1, get_full_path=lambda: str(dossier / url.split("/")[-1]))

        def enregistrer(nom, octets, *a, **k):
            (dossier / nom).write_bytes(octets)
            return piece("/private/files/" + nom)

        def document(nom):
            v = self.docs[nom]
            return dict(doc={k: v.get(k) for k in ("name", "dossier", "type_document", "langue", "statut",
                        "source_fr", "pdf", "empreinte_context", "rtl", "contenu_json", "contexte_json")}, contenu=json.loads(v.contenu_json),
                        contexte=json.loads(v.contexte_json))

        def recherche(dt, **kw):
            if dt == "Item":
                return ["V"]
            if kw["filters"].get("statut") == "Validé":
                return [v for v in self.docs.values() if v.statut == "Validé" and v.type_document == F.MANUEL]
            return []

        for module, nom, valeur in (
            (C, "produit_ici", lambda url: False),          # le PDF fournisseur n'est pas une fiche composée ici
            (C, "fichier_lisible", piece), (C, "octets", octets),
            (F, "_fichier_pdf", lambda doc, url: piece(url)), (latex, "save_file", enregistrer),
            (formats, "lire", Mock(return_value=fmt)), (formats, "dernier", Mock(return_value=fmt)),
            (formats, "catalogue", Mock(return_value=[fmt])), (frappe, "get_list", recherche),
            (service, "lire_document", document),
            (V, "mere_courante", lambda d: next((v for v in reversed(list(self.docs.values()))
                if v.type_document == F.GENRE and v.langue == "fr" and not v.variante), None)),
        ):
            self.enterContext(patch.object(module, nom, valeur))
        self.enterContext(patch.object(frappe.local, "site", "essai", create=True))

        def appel(nom, refus=None, **args):
            if refus:
                with self.assertRaisesRegex((ValueError, frappe.ValidationError), refus):
                    M._appeler(nom, args)
                return
            r = M._appeler(nom, args)
            return r["resultat"] if isinstance(r, dict) else r.informations

        recette.verifier(appel, "M")
        self.assertEqual(len([v for v in self.docs.values() if v.statut == "Validé"]), 4)
        frappe.enqueue.assert_not_called()
