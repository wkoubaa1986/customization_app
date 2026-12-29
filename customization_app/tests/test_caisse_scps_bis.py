"""Second passage de la reprise SCPS : les droits habituels du site le temps de la reprise, puis le mode patch."""
import unittest
from unittest.mock import patch

import frappe

from customization_app.patches import caisse_scps_29_12_bis as B


class TestDroitsHabituels(unittest.TestCase):
    def setUp(self):
        self.flags = frappe._dict(in_patch=True)
        local = type("L", (), {"flags": self.flags})()
        self.enterContext(patch.object(frappe, "local", local))
        self.vide = self.enterContext(patch.object(B, "clear_doctype_cache"))

    def test_mode_patch_leve_pendant_la_reprise_puis_remis(self):
        vus = []
        with patch.object(B.premier, "_reprendre", side_effect=lambda: vus.append(self.flags.in_patch) or "fait"):
            self.assertEqual(B._reprendre(), "fait")
        self.assertEqual(vus, [False])
        self.assertTrue(self.flags.in_patch)
        self.assertEqual(self.vide.call_count, 2)

    def test_mode_patch_remis_meme_apres_une_erreur(self):
        with patch.object(B.premier, "_reprendre", side_effect=RuntimeError("panne")):
            with self.assertRaises(RuntimeError):
                B._reprendre()
        self.assertTrue(self.flags.in_patch)
        self.assertEqual(self.vide.call_count, 2)


if __name__ == "__main__":
    unittest.main()
