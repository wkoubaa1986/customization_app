"""Contrat du diagnostic sur les deux catalogues et parcours réel du transport MCP hors site."""

import inspect
import unittest
from unittest.mock import patch

import frappe
from aquaworld_ia.documents_produit import constats, diagnostic, service
from customization_app import assistant_documents_produit as F, mcp_articles as M, mcp_dev
from customization_app.sessions_articles import fiches
from customization_app.tests import test_validation_fiches_mcp as base


class TestDiagnosticMCP(unittest.TestCase):
    # Même stockage simulé et mêmes sentinelles IA que pour le parcours de validation.
    setUp = base.TestValidationMCP.setUp
    tearDown = base.TestValidationMCP.tearDown
    creer = base.TestValidationMCP.creer
    valeur = base.TestValidationMCP.valeur
    dernieres = base.TestValidationMCP.dernieres
    source = staticmethod(base.TestValidationMCP.source)
    outil = base.TestValidationMCP.outil

    def test_outil_de_lecture_seulement(self):
        for serveur in (M, mcp_dev):
            outils = {o["name"]: o for o in serveur.liste()}
            schema = outils["diagnostiquer_fiche"]
            self.assertTrue(schema["annotations"]["readOnlyHint"])
            self.assertNotIn("session", schema["inputSchema"]["properties"])
            self.assertNotIn("confirmer_ligne", outils)
            self.assertIn("diagnostiquer_fiche", serveur.CATALOGUE["instructions"]())
        self.assertIn("diagnostiquer_fiche", fiches.LECTURES)
        with self.assertRaises(frappe.PermissionError):
            fiches.ecrire(dict(tool="diagnostiquer_fiche"))
        with patch.object(frappe, "session", frappe._dict(user="Guest")), self.assertRaises(frappe.PermissionError):
            F.diagnostiquer_fiche(document="V")

    def test_memes_constats_que_lecran_et_aucune_ecriture(self):
        c = dict(titre="Filtre", sections=[dict(titre="Pression", texte="7 bar. NSF", source="Article M")])
        r = self.outil("enregistrer_fiches", code="M", contenu=c, appliquer=1)
        for mot in ("nombre_absent × 1", "conformite_absente × 1", "appelez diagnostiquer_fiche"):
            self.assertIn(mot, r["message_controles"])
        v = self.docs[r["document"]]
        v.as_dict = lambda: dict(name=v.name)
        v.has_permission = lambda droit: False
        avant = (v.contenu_json, v.contexte_json, v.empreinte_context)
        ecran = inspect.unwrap(service.lire_document)(v.name, avec_controles=1)["diagnostic"]
        par_code = self.outil("diagnostiquer_fiche", code="M")
        par_document = self.outil("diagnostiquer_fiche", document=v.name, type_document=F.GENRE)
        self.assertEqual(par_document, par_code)
        self.assertEqual(ecran, {k: par_code[k] for k in ecran})
        self.assertEqual(par_code["resume"], dict(nombre_absent=1, conformite_absente=1))
        self.assertFalse(par_code["pret_a_valider"])
        self.assertEqual(avant, (v.contenu_json, v.contexte_json, v.empreinte_context))
        self.assertEqual(len(self.docs), 1)
        v.save.assert_not_called()
        frappe.db.commit.assert_not_called()
        frappe.enqueue.assert_not_called()
        with patch.object(service, "document", side_effect=frappe.PermissionError), self.assertRaises(frappe.PermissionError):
            M._appeler("diagnostiquer_fiche", dict(document=v.name))

    def test_pagination_ordonne_ouverts_puis_leves_et_protege_la_relecture(self):
        bilan = dict(constats=[1, 2, 3], leves=[4, 5], bloquants=3, pret_a_valider=False)
        with patch.object(diagnostic, "diagnostiquer_fiche", return_value=bilan) as lire:
            def page(**args):
                return F.diagnostiquer_fiche(code="M", type_document=F.MANUEL, limite=2, **args)
            a = page()
            lire.assert_called_once_with(None, "M", type_document=F.MANUEL)
            b = page(debut=a["debut_suivant"], empreinte_attendue=a["empreinte_diagnostic"])
            c = page(debut=b["debut_suivant"], empreinte_attendue=a["empreinte_diagnostic"])
            self.assertIsNone(c["debut_suivant"])
            self.assertEqual([r["bloquants"] for r in (a, b, c)], [3, 3, 3])
            self.assertEqual([p for r in (a, b, c) for p in r["constats"] + r["leves"]], [1, 2, 3, 4, 5])
            bilan["leves"].append(6)
            with self.assertRaisesRegex(ValueError, "changé"):
                page(debut=2, empreinte_attendue=a["empreinte_diagnostic"])
            for debut in (-1, 10, True):
                with self.assertRaises(ValueError):
                    page(debut=debut)
            for limite in (0, 101, False):
                with self.assertRaises(ValueError):
                    F.diagnostiquer_fiche(code="M", limite=limite)

    def test_tous_les_appels_proposes_existent_dans_les_deux_catalogues(self):
        for serveur in (M, mcp_dev):
            outils = {o["name"]: o["inputSchema"] for o in serveur.liste()}
            v = frappe._dict(name="V1", type_document=F.GENRE, langue="fr", variante="V")
            ctx = dict(article=dict(name="M"))
            for code in constats.REGLES:
                p = dict(code=code, endroit="sections.0", valeur="CE", titre="Filtre", texte="CE", article="V")
                with self.subTest(code=code):
                    for appel in diagnostic.issues(v, ctx, p, p):
                        schema = outils[appel["outil"]]
                        args = appel["arguments"]
                        self.assertLessEqual(args.keys(), schema["properties"].keys())
                        self.assertFalse(set(schema["required"]) - args.keys() - set(appel.get("a_completer", [])))
                        if "appliquer" in args:
                            self.assertEqual(args["appliquer"], 0)

    def test_preuve_de_tension_et_reference_ne_justifiant_pas_un_chiffre(self):
        reference = "AP-M-AJ-8-MAUA-SM"
        self.articles["M"].item_name = "Alimentation AC220V IP65, article " + reference
        self.articles[reference] = frappe._dict(self.articles["V"], name=reference)
        self.d.variantes[0].article = reference
        c = dict(titre="Filtre", sections=[dict(titre="Alimentation", source="Article M",
            texte="220 V et IP68. Article " + reference + " avec 8 étages.")])
        r = self.outil("enregistrer_fiches", code="M", contenu=c, appliquer=1)
        bilan = self.outil("diagnostiquer_fiche", document=r["document"])
        for diagnostic in (r, bilan):
            self.assertEqual([(p["code"], p["valeur"]) for p in diagnostic["constats"]],
                             [("nombre_absent", "68"), ("nombre_absent", "8")])
