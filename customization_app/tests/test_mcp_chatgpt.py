"""Plugin ChatGPT (serveur MCP) : dialogue JSON-RPC, règles pures."""
import json
import unittest
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from customization_app import mcp_chatgpt as M

from customization_app.assistant_chatgpt import OUTILS, outils_mcp
from customization_app.mcp_chatgpt import VERSION_PROTOCOLE, traiter
from customization_app.mcp_fichiers import FichierMCP


def appel_factice(nom, arguments):
    if nom == "chercher_client":
        return [{"name": "Lamia Zaabi", "texte": arguments.get("texte")}]
    raise frappe.ValidationError("Le montant TTC doit être positif.")


class TestMCP(unittest.TestCase):
    def test_pdf_joint_est_une_ressource_pas_du_texte_base64(self):
        import base64
        fichier = FichierMCP(b"%PDF-1.7\nfixture", "Fiche.pdf", "aquaworld://dev/document/fixture.pdf",
                             "application/pdf", {"nom_fichier": "Fiche.pdf", "statut": "Brouillon"})
        r = traiter({"id": 1, "method": "tools/call", "params": {"name": "moi"}}, lambda *_: fichier)["result"]
        self.assertFalse(r["isError"])
        self.assertEqual(r["structuredContent"], fichier.informations)
        self.assertEqual(json.loads(r["content"][0]["text"]), fichier.informations)
        blob = r["content"][1]
        self.assertEqual(blob["type"], "resource")
        self.assertEqual(blob["resource"]["mimeType"], "application/pdf")
        self.assertEqual(blob["resource"]["uri"], fichier.uri)
        self.assertEqual(base64.b64decode(blob["resource"]["blob"]), fichier.contenu)
        self.assertNotIn(blob["resource"]["blob"], r["content"][0]["text"])
        self.assertEqual(blob["annotations"]["audience"], ["user"])
        json.dumps(r)

    def test_objet_metier_ne_peut_pas_se_faire_passer_pour_fichier(self):
        valeur = {"content": [{"type": "resource", "resource": {"blob": "test"}}], "isError": False}
        r = traiter({"id": 1, "method": "tools/call", "params": {"name": "moi"}}, lambda *_: valeur)["result"]
        self.assertEqual(len(r["content"]), 1)
        self.assertEqual(r["content"][0]["type"], "text")
        self.assertEqual(r["structuredContent"], valeur)

    def test_refus_de_role_sans_message_devient_exploitable(self):
        r = traiter({"id": 1, "method": "tools/call", "params": {"name": "moi", "arguments": {}}},
                    MagicMock(side_effect=frappe.PermissionError()))["result"]
        self.assertTrue(r["isError"])
        self.assertEqual(r["structuredContent"]["error_code"], "PERMISSION_DENIED")
        self.assertIn("Assistant Articles", r["content"][0]["text"])
        self.assertIn("PermissionError", r["content"][0]["text"])
        self.assertIn("moi", r["content"][0]["text"])
        self.assertEqual(r["structuredContent"]["message"], r["content"][0]["text"])

    def test_aucun_message_vide_meme_avec_detail_structure(self):
        from customization_app.assistant_editeur_articles import ErreurEdition
        for exc in (ErreurEdition("  "), frappe.ValidationError(""), M.ArgumentsInvalides("  "), frappe.TimestampMismatchError()):
            with self.subTest(exc=exc):
                r = traiter({"method": "tools/call", "params": {"name": "moi"}},
                            MagicMock(side_effect=exc))["result"]
                texte = r["content"][0]["text"]
                self.assertIn(type(exc).__name__, texte)
                self.assertIn("moi", texte)
                self.assertEqual(r["structuredContent"]["message"], texte)

    def test_erreur_interne_ne_divulgue_pas_le_secret(self):
        with self.assertLogs(M.__name__, level="ERROR") as log:
            r = traiter({"id": 1, "method": "tools/call", "params": {"name": "moi"}},
                        MagicMock(side_effect=RuntimeError("secret-ne-jamais-publier")))["result"]
        self.assertEqual(r["structuredContent"]["error_code"], "INTERNAL_ERROR")
        self.assertIn("Référence", r["content"][0]["text"])
        self.assertNotIn("secret-ne-jamais-publier", json.dumps(r) + str(log.output))

    def test_arguments_non_objet_refuses_avant_execution(self):
        for args in ([], [1], "x", None):
            appeler = MagicMock()
            r = traiter({"id": 1, "method": "tools/call", "params": {"name": "moi", "arguments": args}}, appeler)["result"]
            self.assertEqual(r["structuredContent"]["error_code"], "INVALID_ARGUMENT")
            appeler.assert_not_called()

    def test_signature_invalide_distincte_erreur_interne(self):
        with self.assertRaises(M.ArgumentsInvalides):
            M.executer(lambda code: code, {})
        with self.assertRaises(M.ArgumentsInvalides):
            M.executer(lambda: None, {"inconnu": 1})
        self.assertEqual(M.executer(lambda valeurs: valeurs, {"valeurs": {"note": None}}), {"note": None})
        def panne():
            raise TypeError("interne")
        with self.assertRaises(TypeError):
            M.executer(panne, {})

    def test_message_invalide_ne_declenche_pas_outil(self):
        appeler = MagicMock()
        for message in (None, [], 1, {"method": 1}, {"method": "tools/call", "params": []}):
            self.assertIn("error", traiter(message, appeler))
        appeler.assert_not_called()

    def test_erreur_metier_http_annule_la_transaction(self):
        req = SimpleNamespace(method="POST", args={}, get_data=lambda **_: json.dumps(
            {"id": 1, "method": "tools/call", "params": {"name": "moi"}}))
        db = MagicMock()
        with patch.object(frappe, "request", req), patch.object(frappe, "db", db), \
             patch.object(frappe, "set_user"), patch.object(M, "_authentifier", return_value=True):
            response = M.servir("test:secret", "test", MagicMock(side_effect=ValueError("refus métier")), M.CATALOGUE)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.get_data())["result"]["isError"])
        db.rollback.assert_called_once()
        db.commit.assert_not_called()

    def test_dates_et_decimaux_serialisables_dans_structured_content(self):
        r = traiter({"id": 1, "method": "tools/call", "params": {"name": "moi"}},
                    lambda *_: {"date": date(2026, 11, 9), "prix": Decimal("12.50")})
        self.assertEqual(r["result"]["structuredContent"], {"date": "2026-11-09", "prix": 12.5})
        json.dumps(r)

    def test_initialize_et_ping(self):
        r = traiter({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}, appel_factice)
        self.assertEqual((r["id"], r["result"]["protocolVersion"], r["result"]["serverInfo"]["name"]), (1, VERSION_PROTOCOLE, "aqua-world-erp"))
        self.assertEqual(traiter({"jsonrpc": "2.0", "id": 2, "method": "ping"}, appel_factice)["result"], {})
        self.assertIsNone(traiter({"jsonrpc": "2.0", "method": "notifications/initialized"}, appel_factice))

    def test_liste_des_outils(self):
        outils = traiter({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}, appel_factice)["result"]["tools"]
        self.assertEqual({o["name"] for o in outils}, set(OUTILS))
        dep = next(o for o in outils if o["name"] == "saisir_depense")
        self.assertEqual(dep["inputSchema"]["required"], ["date", "libelle", "montant_ttc", "compte_charge"])
        self.assertEqual(next(o for o in outils if o["name"] == "moi")["inputSchema"]["required"], [])
        self.assertEqual(len(outils_mcp()), len(OUTILS))

    def test_appel_outil_ok_et_erreur_metier(self):
        r = traiter({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "chercher_client", "arguments": {"texte": "zaabi"}}}, appel_factice)
        self.assertFalse(r["result"]["isError"])
        self.assertEqual(json.loads(r["result"]["content"][0]["text"])[0]["name"], "Lamia Zaabi")
        r = traiter({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "saisir_depense", "arguments": {}}}, appel_factice)
        self.assertTrue(r["result"]["isError"])
        self.assertIn("positif", r["result"]["content"][0]["text"])

    def test_inconnus(self):
        self.assertEqual(traiter({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "supprimer_tout"}}, appel_factice)["error"]["code"], -32602)
        self.assertEqual(traiter({"jsonrpc": "2.0", "id": 7, "method": "resources/list"}, appel_factice)["error"]["code"], -32601)
