"""Circuit direct complet, stockage en mémoire et appels d’IA interdits."""
import inspect
import unittest
from unittest.mock import patch

import frappe
from aquaworld_ia.documents_produit import confirmations as journal, service, variantes
from customization_app import assistant_documents_produit as F, mcp_articles as M, mcp_dev
from customization_app.sessions_articles import fiches, sandbox
from customization_app.tests import test_validation_fiches_mcp as base


class TestConfirmationMCP(unittest.TestCase):
    creer = base.TestValidationMCP.creer
    dernieres = base.TestValidationMCP.dernieres
    source = staticmethod(base.TestValidationMCP.source)
    outil = base.TestValidationMCP.outil
    valeur = base.TestValidationMCP.valeur
    tearDown = base.TestValidationMCP.tearDown

    def setUp(self):
        base.TestValidationMCP.setUp(self)
        self.enterContext(patch.object(service, "corriger", inspect.unwrap(service.corriger)))
        self.preuves = []
        self.enterContext(patch.object(journal, "actives", return_value=self.preuves))
        self.enterContext(patch.object(journal, "enregistrer", side_effect=lambda p, liste: liste.append(p)))
        self.enterContext(patch.object(variantes, "mere_courante",
            lambda dossier: next((v for v in reversed(self.docs.values()) if not v.variante), None)))

    def test_acces_et_consignes(self):
        for serveur in (M, mcp_dev):
            outil = next(o for o in serveur.liste() if o["name"] == "confirmer_fiche")
            self.assertFalse(outil["annotations"]["readOnlyHint"])
            self.assertNotIn("session", outil["inputSchema"]["properties"])
            self.assertIn(F.CONSIGNE_CONFIRMATION, outil["description"])
            self.assertIn(F.CONSIGNE_CONFIRMATION, serveur.CATALOGUE["instructions"]())
            with patch.dict(frappe.conf, articles_fiches_directes=0):
                self.assertNotIn("confirmer_fiche", serveur.CATALOGUE["outils"])
        for options in (dict(articles_fiches_directes=0), dict(articles_session_id="copie")):
            with patch.dict(frappe.conf, **options), self.assertRaises(frappe.PermissionError):
                F.confirmer_fiche("V", [])
        with patch.object(sandbox, "active", return_value=True), self.assertRaises(frappe.PermissionError):
            F.confirmer_fiche("V", [])
        with patch.object(frappe, "session", frappe._dict(user="Guest")), self.assertRaises(frappe.PermissionError):
            F.confirmer_fiche("V", [])

    def test_simulation_ecriture_rejeu_et_validation(self):
        frappe.session.user = "articles.chatgpt@aquaworld.local"
        c = dict(titre="Filtre", sections=[dict(titre="Pression", texte="7 bar", source="Article M"),
            dict(titre="Puissance", texte="35 W", source="Article M")])
        doc = self.outil("enregistrer_fiches", code="M", contenu=c, appliquer=1)["document"]
        bilan = self.outil("diagnostiquer_fiche", document=doc)
        lignes = [dict(endroit=p["endroit"], code=p["code"], valeur=p["valeur"], paroles="Oui pour ces deux valeurs.")
                  for p in bilan["constats"]]
        self.assertEqual(len(lignes), 2)
        args = dict(document=doc, confirmations=lignes)
        self.assertFalse(self.outil("confirmer_fiche", **args)["applique"])
        self.assertFalse(self.preuves)
        self.assertEqual(len(self.docs), 1)
        with patch.object(fiches, "sessions_actives", return_value={"S": dict(articles=["M"], dossiers=[], documents=[])}):
            with self.assertRaisesRegex(ValueError, "session"):
                M._appeler("confirmer_fiche", dict(args, appliquer=1))
        r = self.outil("confirmer_fiche", **args, appliquer=1)
        self.assertTrue(r["diagnostic"]["pret_a_valider"])
        self.assertTrue(self.outil("confirmer_fiche", **args, appliquer=1)["deja_confirme"])
        self.assertEqual(len(self.docs), 2)
        self.assertEqual(len(self.preuves), 2)
        self.assertTrue(all(p["confirme_par"] == frappe.session.user for p in self.preuves))
        empreinte = self.outil(r["suite"]["outil"], **r["suite"]["arguments"])
        self.outil("valider_fiches", document=r["document"], empreinte=empreinte)
        commentaire = self.docs[r["document"]].add_comment.call_args.kwargs["text"]
        self.assertIn("agent MCP · 2", commentaire)
        self.assertNotIn(lignes[0]["paroles"], commentaire)

    def test_trois_sigles_une_rubrique_une_nouvelle_version_et_heritage(self):
        c = dict(titre="Filtre", sections=[dict(titre="Normes", texte="Cartouche du filtre", source="Article M",
            tableau=[["Repère", "Objet"], ["CE", "Marquage"], ["RoHS", "Substances"], ["NSF", "Cartouche"]])])
        doc = self.outil("enregistrer_fiches", code="M", contenu=c, appliquer=1)["document"]
        bilan = self.outil("diagnostiquer_fiche", document=doc)
        self.assertEqual(bilan["resume"], {"conformite_absente": 3})
        objets = {"CE": dict(objet="Définition du sigle"), "RoHS": dict(objet="Produit complet"),
                  "NSF": dict(objet="Composant", composant="cartouche")}
        lignes = []
        for point in bilan["constats"]:
            action, = [a for a in point["issues"] if a["outil"] == "confirmer_fiche"]
            ligne, = action["arguments"]["confirmations"]
            self.assertIn(ligne["sigle"], action["question"])
            self.assertNotIn("paroles", ligne)
            self.assertNotIn("objet", ligne)
            lignes.append(dict(ligne, paroles="Je confirme ces trois lignes telles que présentées.",
                               **objets[ligne["sigle"]]))
        args = dict(document=doc, confirmations=lignes)
        simulation = self.outil("confirmer_fiche", **args)
        self.assertEqual(len(simulation["confirmations"]), 3)
        self.assertFalse(self.preuves)
        r = self.outil("confirmer_fiche", **args, appliquer=1)
        self.assertFalse(r["diagnostic"]["constats"])
        self.assertEqual({p["sigle"] for p in self.preuves}, set(objets))
        self.assertTrue(self.outil("confirmer_fiche", **args, appliquer=1)["deja_confirme"])
        self.assertEqual(len(self.docs), 2)
        empreinte = self.outil("apercu_fiche", document=r["document"], modele="actuel")
        self.outil("valider_fiches", document=r["document"], empreinte=empreinte)
        self.assertIn("agent MCP · 1", self.docs[r["document"]].add_comment.call_args.kwargs["text"])
        variante, = self.outil("enregistrer_fiches", code="M", variantes=[dict(code="V", specificites={})],
                               appliquer=1)["variantes"]
        self.assertFalse(variante["constats"])
