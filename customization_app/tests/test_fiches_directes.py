"""Contrat sur les deux serveurs et contrôles indépendants du processus source."""
import json
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app import assistant_documents_produit as F, mcp_articles as M, mcp_dev
from customization_app.sessions_articles import fiches, runner, sandbox, service, worker


class TestFichesDirectes(unittest.TestCase):
    def setUp(self):
        def refus(message):
            raise ValueError(message)

        for module, nom, valeur in (
            (frappe, "conf", frappe._dict(articles_fiches_directes=True)), (frappe, "session", frappe._dict(user="auteur")),
            (frappe, "throw", refus), (frappe, "db", Mock()), (frappe, "only_for", Mock()),
            (frappe, "set_user", Mock()), (frappe, "enqueue", Mock()), (service, "enabled", lambda: True),
            (service, "access", Mock()), (mcp_dev, "actif", lambda: True), (sandbox, "active", lambda: False),
            (fiches, "sessions_actives", Mock(return_value={})), (worker, "source_rpc", Mock(side_effect=self.source)),
            (service, "call_worker", Mock(side_effect=AssertionError("copie"))),
        ):
            self.enterContext(patch.object(module, nom, valeur))

    @staticmethod
    def source(operation, **args):
        return json.loads(json.dumps(runner.execute(dict(operation=operation, **args))))

    def test_deux_catalogues_seuls_les_outils_prevus_perdent_session(self):
        self.assertEqual(fiches.ECRITURES | fiches.LECTURES, F.OUTILS.keys() | F.OUTILS_DIRECTS.keys())
        for serveur in (M, mcp_dev):
            outils = {t["name"]: t for t in serveur.liste()}
            self.assertIn("valider_fiches", outils)
            consignes = serveur.CATALOGUE["instructions"]()
            self.assertIn("valider_fiches(document, empreinte)", consignes)
            self.assertIn("ia_du_site=1", consignes)
            self.assertNotIn("valider", outils["lancer_document_produit"]["inputSchema"]["properties"]["action"]["enum"])
            for nom in fiches.ECRITURES | fiches.LECTURES:
                with self.subTest(nom=nom):
                    self.assertNotIn("session", outils[nom]["inputSchema"]["properties"])
                    self.assertEqual(outils[nom]["annotations"]["readOnlyHint"], nom in fiches.LECTURES)
                    with self.assertRaisesRegex(ValueError, "Omettez session"):
                        service.dispatch(nom, {"session": None})
            for nom in M.OUTILS_COPIE.keys() & outils.keys() - fiches.ECRITURES - fiches.LECTURES:
                self.assertEqual("session" in outils[nom]["inputSchema"]["required"], M.OUTILS_COPIE[nom][2])
            for nom in ("definir_prix", "ajouter_images_article", "enregistrer_promotion", "editer_article"):
                with self.assertRaisesRegex(ValueError, "session"):
                    service.dispatch(nom, {})
        worker.source_rpc.assert_not_called()

    def test_interrupteur_absent_ou_inactif(self):
        for valeur in (False, None, "0", "false"):
            frappe.conf.articles_fiches_directes = valeur
            for serveur in (M, mcp_dev):
                schemas = {o["name"]: o["inputSchema"] for o in serveur.liste()}
                self.assertNotIn("valider_fiches", schemas)
                self.assertNotIn("valider_fiches", serveur.CATALOGUE["outils"])
                self.assertIn("session", schemas["preparer_dossier_produit"]["required"])
            with self.assertRaises(frappe.PermissionError):
                self.source("write_fiche", tool="enregistrer_fiches")

    def test_runner_ferme_et_compte_de_la_source(self):
        for nom in (M.OUTILS.keys() - fiches.ECRITURES) | {"inconnu", "approuver"}:
            with self.subTest(nom=nom), self.assertRaises(frappe.PermissionError):
                self.source("write_fiche", tool=nom, writing=True)
        args = dict(tool="enregistrer_fiches", arguments={}, user="auteur", sessions_actives={})
        for variante in (dict(user="Guest"), dict(session="S"), dict(arguments={"session": None})):
            with self.assertRaises(frappe.PermissionError):
                self.source("write_fiche", **{**args, **variante})
        with patch.object(sandbox, "active", return_value=True), self.assertRaises(frappe.PermissionError):
            self.source("write_fiche", **args)
        with patch.dict(F.OUTILS, {"enregistrer_fiches": F.OUTILS["dossier_redaction"]}), self.assertRaises(frappe.PermissionError):
            self.source("write_fiche", **args)
        frappe.db.get_value.return_value = 0
        with self.assertRaises(frappe.PermissionError):
            self.source("write_fiche", **args)
        frappe.set_user.assert_not_called()

    def test_refus_ia_ancien_chemin_validation_et_fausses_consignes(self):
        for nom, args, mot in (
            ("lancer_document_produit", {"action": "variantes"}, "ia_du_site"),
            ("generer_fiches_techniques", {"codes": ["A"]}, "ia_du_site"),
            ("lancer_document_produit", {"action": "valider"}, "valider_fiches"),
            ("lancer_document_produit", {"action": "valider_variantes", "ia_du_site": 1}, "valider_fiches"),
            ("lancer_document_produit", {"action": "les_deux", "ia_du_site": 1}, "fiches techniques"),
            ("preparer_dossier_produit", {"valeurs": {"consignes_variantes": "987 W"}}, "entreprise"),
            ("preparer_dossier_produit", {"valeurs": '{"consignes":"987 W"}'}, "entreprise"),
        ):
            with self.subTest(nom=nom, args=args), self.assertRaisesRegex((ValueError, frappe.ValidationError), mot):
                self.source("write_fiche", tool=nom, arguments=args, user="auteur", sessions_actives={})
        frappe.enqueue.assert_not_called()

    def test_une_copie_ne_relance_pas_un_ancien_outil(self):
        with patch.object(sandbox, "active", return_value=True), patch.object(sandbox, "lock"), \
                patch.object(sandbox, "isolate_http"), patch.object(sandbox, "ensure_catalogue_open"), \
                patch.object(fiches, "copie_fermee", return_value=True), patch.dict(frappe.conf, articles_session_id="S"):
            with self.assertRaisesRegex(ValueError, "hors copie"):
                runner.execute(dict(operation="tool", session="S", tool="preparer_dossier_produit", writing=False))

    def test_ecriture_directe_et_lecture_sous_les_droits_du_compte(self):
        from aquaworld_ia.documents_produit import agent, redaction
        with patch.object(redaction, "dossier_redaction", return_value={"article": "A"}), \
                patch.object(fiches, "verifier_sessions") as controle, \
                patch.object(agent, "enregistrer", return_value={"applique": True}) as ecrire:
            for appeler in (M._appeler, mcp_dev.appeler):
                self.assertEqual(appeler("dossier_redaction", {"code": "A"})["resultat"]["article"], "A")
                self.assertEqual(worker.source_rpc.call_args.args, ("read_tool",))
                args = dict(code="A", contenu={"titre": "Filtre"}, appliquer=1)
                r = appeler("enregistrer_fiches", args)
                self.assertEqual(r, {"environnement": "Source publiée", "resultat": {"applique": True}})
                self.assertEqual(worker.source_rpc.call_args.args, ("write_fiche",))
                controle.assert_called_with("enregistrer_fiches", args, {})
                frappe.set_user.assert_called_with("auteur")
                frappe.only_for.assert_called()
                ecrire.assert_called_with("A", args["contenu"], None, 1, None, None)
            self.assertEqual(fiches.sessions_actives.call_count, 2)
            controle.side_effect = ValueError("conflit AS-test")
            with self.assertRaisesRegex(ValueError, "conflit AS-test"):
                M._appeler("enregistrer_fiches", args)
            self.assertEqual(ecrire.call_count, 2)
            frappe.only_for.side_effect = frappe.PermissionError()
            with self.assertRaises(frappe.PermissionError):
                M._appeler("enregistrer_fiches", args)
            self.assertEqual(ecrire.call_count, 2)
