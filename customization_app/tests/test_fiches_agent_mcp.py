import unittest
from unittest.mock import patch

import frappe
from aquaworld_ia.documents_produit import agent
from customization_app import assistant_documents_produit as outils


class TestFichesAgentMCP(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="auteur")))
        self.enterContext(patch.object(frappe, "conf", frappe._dict()))

    def test_paquet(self):
        variantes = [{"code": "V", "specificites": {"resume": "Bleu"}}]
        with patch.object(agent, "enregistrer") as sauvegarde:
            outils.enregistrer_fiches("M", variantes=variantes, appliquer=1)
            sauvegarde.assert_called_once_with("M", None, None, 1, variantes, None)

    def test_apercu_et_refus_de_copie(self):
        self.assertTrue(outils.OUTILS["enregistrer_fiches"][2])
        with patch.object(agent, "enregistrer", return_value={"applique": False}) as enregistrer:
            self.assertFalse(outils.enregistrer_fiches("M", {"titre": "Filtre"})["applique"])
            enregistrer.assert_called_once_with("M", {"titre": "Filtre"}, None, 0, None, None)
            frappe.conf.articles_session_id = "copie"
            with self.assertRaisesRegex(ValueError, "hors copie"):
                outils.enregistrer_fiches("M", {}, appliquer=1)
            enregistrer.assert_called_once()
