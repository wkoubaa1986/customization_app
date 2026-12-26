"""L'accord du client MCP doit précéder les lectures payantes et toute mise en file."""
import unittest
from unittest.mock import patch

import frappe
from customization_app import assistant_documents_produit as F, mcp_chatgpt


class TestIAExplicite(unittest.TestCase):
    def test_refus_y_compris_apercu_et_variantes(self):
        actions = ["fiche", "manuel", "les_deux", "traduire", "photos", "variantes"]
        appels = [(F.lancer_document_produit, dict(dossier="D", action=a)) for a in actions]
        appels.append((F.generer_fiches_techniques, dict(codes=["V"])))
        with patch.object(F, "_api") as api, patch.object(frappe, "enqueue") as file:
            for fn, args in appels:
                self.assertIn("ia_du_site", F.OUTILS[fn.__name__][1])
                for accord in (None, 0, "1", True, 1.0, 2):
                    for appliquer in (0, 1):
                        with self.subTest(args=args, accord=accord, appliquer=appliquer), self.assertRaisesRegex(
                                frappe.ValidationError, "(enregistrer_fiches|voir_media_fiche|dossier_redaction|lire_document_produit).*ia_du_site=1"):
                            mcp_chatgpt.executer(fn, dict(args, appliquer=appliquer, ia_du_site=accord))
            api.assert_not_called()
            file.assert_not_called()

    def test_refus_payant_lisible_sur_le_combine_dev_hors_sessions(self):
        from customization_app import mcp_dev

        with patch.object(mcp_dev.T, "enabled", return_value=False), patch.object(mcp_dev, "actif", return_value=True), \
                patch.object(frappe, "conf", frappe._dict()):
            r = mcp_chatgpt.traiter(dict(method="tools/call", params={"name": "generer_fiches_techniques",
                "arguments": {"codes": ["A"]}}), mcp_dev.appeler, dict(mcp_dev.CATALOGUE, verrou=None))["result"]
            self.assertTrue(r["isError"])
            self.assertIn("enregistrer_fiches", r["content"][0]["text"])

    def test_pdf_et_validation_sans_budget_et_accord_explicite_pour_le_reste(self):
        with patch.object(F, "_api") as api:
            for action in ("pdf", "valider", "valider_variantes"):
                self.assertFalse(F.lancer_document_produit("D", action)["applique"])
            for action in F.ACTIONS_IA:
                self.assertFalse(F.lancer_document_produit("D", action, ia_du_site=1)["applique"])
            api.return_value.lancer.assert_not_called()

    def test_lots_sans_action_ia_meme_avec_accord(self):
        from customization_app.sessions_articles import fiches

        with patch.object(frappe, "enqueue") as file:
            for outil in F.OUTILS_LOTS:
                self.assertNotIn("ia_du_site", F.OUTILS_DIRECTS[outil][1])
                with self.assertRaisesRegex(frappe.ValidationError, "aucune IA"):
                    fiches.accord_ia(outil, {"ia_du_site": 1})
                with self.assertRaises(mcp_chatgpt.ArgumentsInvalides):
                    mcp_chatgpt.executer(getattr(F, outil), {"ia_du_site": 1, "code": "M"})
            file.assert_not_called()

    def test_pas_de_generation_dans_les_modules_du_redacteur_ni_la_file_pdf(self):
        import ast
        import inspect
        from aquaworld_ia.documents_produit import agent, apercu, constats, formats, gamme_agent, medias, manuel_agent, traduction_agent
        from aquaworld_ia.documents_produit import pdf_agent, redaction, validation_agent
        from aquaworld_ia.documents_produit import actualisation, synchronisation, lots_fiches, rapports_fiches
        from customization_app.sessions_articles import fiches

        interdits = {"chat_json", "chat_json_image", "chat_json_differe", "chat_json_image_differe",
                     "lire_manquantes", "lire_sources", "lire_photos", "creer_fiches", "generer", "verifier_plafond"}
        fonctions = fiches.LECTURES | fiches.ECRITURES - {"generer_fiches_techniques", "lancer_document_produit"}
        for entree in [agent, apercu, constats, formats, gamme_agent, medias, manuel_agent, traduction_agent,
                       pdf_agent, redaction, validation_agent, actualisation, synchronisation, lots_fiches, rapports_fiches,
                       *(getattr(F, nom) for nom in fonctions)]:
            arbre = ast.parse(inspect.getsource(entree))
            for appel in (n for n in ast.walk(arbre) if isinstance(n, ast.Call)):
                nom = getattr(appel.func, "attr", getattr(appel.func, "id", None))
                self.assertNotIn(nom, interdits, f"{entree.__name__} ligne {appel.lineno}")
