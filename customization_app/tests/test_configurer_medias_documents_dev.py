"""Le rétablissement des droits ne doit jamais activer un autre site ou un catalogue arrêté."""
import unittest
from unittest.mock import patch

import frappe

from customization_app import configurer_medias_documents_dev as C


class TestRetablissementDroitsDEV(unittest.TestCase):
    def setUp(self):
        self.local = frappe._dict(site="mysite.localhost")
        self.conf = frappe._dict(developer_mode=1, assistant_catalogue_dev=1)
        for name, value in (("local", self.local), ("conf", self.conf)):
            mock = patch.object(frappe, name, value)
            mock.start()
            self.addCleanup(mock.stop)
        mock = patch.object(frappe, "throw", side_effect=frappe.PermissionError)
        mock.start()
        self.addCleanup(mock.stop)

    def test_autre_site_refuse_avant_toute_ecriture(self):
        self.local.site = "production.example"
        with patch.object(C, "executer") as appliquer:
            with self.assertRaises(frappe.PermissionError):
                C.retablir_apres_restauration()
            appliquer.assert_not_called()

    def test_mode_developpement_obligatoire(self):
        self.conf.developer_mode = 0
        with patch.object(C, "executer") as appliquer:
            with self.assertRaises(frappe.PermissionError):
                C.retablir_apres_restauration()
            appliquer.assert_not_called()

    def test_catalogue_desactive_conserve_son_etat(self):
        self.conf.assistant_catalogue_dev = 0
        with patch.object(frappe, "only_for"), patch.object(C, "executer") as appliquer:
            self.assertFalse(C.retablir_apres_restauration()["retabli"])
            appliquer.assert_not_called()
            self.assertEqual(self.conf.assistant_catalogue_dev, 0)

    def test_compte_non_administrateur_refuse(self):
        with patch.object(frappe, "only_for", side_effect=frappe.PermissionError), patch.object(C, "executer") as appliquer:
            with self.assertRaises(frappe.PermissionError):
                C.retablir_apres_restauration()
            appliquer.assert_not_called()

    def test_echec_application_remonte_au_script(self):
        with patch.object(frappe, "only_for"), patch.object(C, "executer", side_effect=RuntimeError("Échec de configuration")):
            with self.assertRaises(RuntimeError):
                C.retablir_apres_restauration()


if __name__ == "__main__":
    unittest.main()
