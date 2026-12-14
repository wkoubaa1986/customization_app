"""Contrat public historique et séparation des trois configurations Articles."""
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app import mcp_articles as mcp
from customization_app.sessions_articles import plan


class TestContratArticles(unittest.TestCase):
    nouveaux = ("renommer_article", "creer_fiche_article", "editer_article", "creer_champ_article",
                "modifier_champ_article", "creer_attribut", "modifier_attribut", "enregistrer_tarif",
                "enregistrer_promotion")

    def test_contrat_historique_17c9c96(self):
        for conf in ({}, {"developer_mode": 1}, {"assistant_catalogue_dev": 1},
                     {"developer_mode": "0", "assistant_catalogue_dev": "1"}):
            with self.subTest(conf=conf), patch.object(frappe, "conf", conf), patch.object(mcp.T, "enabled", return_value=False):
                serveur = mcp.CATALOGUE
                self.assertEqual(serveur["version"], "1.0.0")
                schemas = {o["name"]: o["inputSchema"] for o in mcp.liste()}
                self.assertEqual(len(schemas), 23)
                # Empreinte des noms et des schémas complets extraits du commit historique.
                self.assertEqual(plan.digest(schemas), "2481e41924f2377009e39554a59f2e101adfbc5376a90f2eb94ba6297f97d0c5")
                self.assertEqual(set(serveur["outils"]), set(schemas))
                for nom in (*self.nouveaux, *mcp.T.OUTILS):
                    appel = Mock()
                    reponse = mcp.M.traiter({"method": "tools/call", "params": {"name": nom}}, appel, serveur)
                    self.assertEqual(reponse["error"]["code"], -32602)
                    appel.assert_not_called()
                    with self.assertRaisesRegex(mcp.M.ArgumentsInvalides, "inconnu"):
                        mcp._appeler(nom, {})

    def test_les_neuf_exigent_une_session(self):
        with patch.object(mcp.T, "enabled", return_value=True):
            schemas = {o["name"]: o["inputSchema"] for o in mcp.liste()}
            for nom in self.nouveaux:
                self.assertIn("session", schemas[nom]["required"])
            self.assertNotIn("approuver", schemas)
