"""Migration de l'index de clôture, avec le générateur SQL MariaDB de Frappe, hors site."""
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import frappe
from frappe.database.mariadb.database import MariaDBDatabase

from customization_app.patches import index_cloture_caisse_date


class TestIndexClotureCaisseDate(unittest.TestCase):
    def test_patch_apres_la_synchronisation(self):
        patches = (Path(__file__).parents[1] / "patches.txt").read_text().splitlines()
        nom = index_cloture_caisse_date.__name__
        self.assertEqual(patches.count(nom), 1)
        self.assertGreater(patches.index(nom), patches.index("[post_model_sync]"))

    def test_deux_passages_un_seul_index_non_unique(self):
        # Le premier SHOW INDEX ne trouve rien, le second retrouve l’index créé.
        db = MariaDBDatabase.__new__(MariaDBDatabase)
        db.commit = Mock()
        db.sql = Mock(side_effect=[[], None, [("index",)]])
        with patch.object(frappe, "db", db):
            index_cloture_caisse_date.execute()
            index_cloture_caisse_date.execute()
        avant, creation, apres = (" ".join(c.args[0].split()) for c in db.sql.call_args_list)
        self.assertEqual(avant, apres)
        self.assertIn("SHOW INDEX FROM `tabCloture Caisse`", avant)
        self.assertIn("caisse_date_cloture_index", avant)
        self.assertIn("ALTER TABLE `tabCloture Caisse` ADD INDEX IF NOT EXISTS "
                      "`caisse_date_cloture_index`(caisse, date_cloture)", creation)
        db.commit.assert_called_once()
