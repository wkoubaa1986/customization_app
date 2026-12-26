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
                                ValueError, "(enregistrer_fiches|voir_media_fiche|dossier_redaction|lire_document_produit).*ia_du_site=1"):
                            mcp_chatgpt.executer(fn, dict(args, appliquer=appliquer, ia_du_site=accord))
            api.assert_not_called()
            file.assert_not_called()

    def test_pdf_et_validation_sans_budget_et_accord_explicite_pour_le_reste(self):
        with patch.object(F, "_api") as api:
            for action in ("pdf", "valider", "valider_variantes"):
                self.assertFalse(F.lancer_document_produit("D", action)["applique"])
            for action in F.ACTIONS_IA:
                self.assertFalse(F.lancer_document_produit("D", action, ia_du_site=1)["applique"])
            api.return_value.lancer.assert_not_called()
