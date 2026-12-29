"""Patch SCPS du 29/12/2026 : la marque « outil de paiement » posée pendant l'encaissement est retirée.

En migration, le script qui la retire d'habitude ne tourne pas. Hors site : `frappe.db` est une doublure.
"""
import unittest
from unittest.mock import MagicMock, patch

import frappe

from customization_app.patches import caisse_scps_29_12 as S


class TestMarqueOutilDePaiement(unittest.TestCase):
    def setUp(self):
        self.db = MagicMock()
        p = patch.object(frappe.local, "db", self.db, create=True)
        p.start()
        self.addCleanup(p.stop)

    def test_seules_les_commandes_marquees_pendant_l_encaissement_sont_demarquees(self):
        self.db.get_all.side_effect = [["SO-ANCIENNE", "SO-1", "SO-2"], ["SO-ANCIENNE"]]
        S._demarquer({"SO-ANCIENNE"})
        self.assertEqual([c.args[:4] for c in self.db.set_value.call_args_list],
                         [("Sales Order", "SO-1", "custom_outil_de_paiement", 0),
                          ("Sales Order", "SO-2", "custom_outil_de_paiement", 0)])
        self.assertTrue(all(c.kwargs == {"update_modified": False} for c in self.db.set_value.call_args_list))

    def test_rien_a_faire_hors_migration(self):
        self.db.get_all.side_effect = [[], []]
        S._demarquer(set())
        self.db.set_value.assert_not_called()

    def test_une_marque_qui_reste_arrete_la_reprise(self):
        self.db.get_all.side_effect = [["SO-1"], ["SO-1"]]
        with self.assertRaises(ValueError):
            S._demarquer(set())


if __name__ == "__main__":
    unittest.main()
