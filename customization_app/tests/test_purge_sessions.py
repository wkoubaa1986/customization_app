from datetime import datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app.sessions_articles import purge


class PurgeSessions(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 14, 14)
        session = "AS-" + "a" * 24
        self.doc = frappe._dict(name=session, site_session="articles-" + session.lower() + ".localhost",
                                site_source="dev.localhost", etat="Publiee", published_at=self.now - timedelta(days=8))

    def test_age_strict_et_tous_les_etats(self):
        for state in ("Preparation", "Ouverte", "En revue", "Approuvee", "Publication", "Erreur"):
            self.doc.etat = state
            self.assertFalse(purge.eligible(self.doc, 7, self.now))
        for state in ("Publiee", "Abandonnee"):
            self.doc.etat = state
            self.doc.modified = self.doc.published_at = self.now - timedelta(days=7)
            self.assertFalse(purge.eligible(self.doc, 7, self.now))
            self.doc.modified = self.doc.published_at = self.doc.modified - timedelta(microseconds=1)
            self.assertTrue(purge.eligible(self.doc, 7, self.now))
            self.assertFalse(purge.eligible(self.doc, None, self.now))

    def test_reglage_invalide_refuse(self):
        for invalid in (False, -1, "7", 2.5):
            with self.assertRaises(ValueError):
                purge.retention({"retention_days": invalid})

    def test_inventaire_orphelines_en_lecture_seule(self):
        with TemporaryDirectory() as tmp:
            sites = Path(tmp)
            (sites / self.doc.site_session).mkdir()
            nom = "articles-as-1234.localhost"
            (sites / nom).mkdir()
            (sites / nom / "image").write_bytes(b"abc")
            (sites / "articles-as-5678.localhost").symlink_to(sites / nom)
            rows = purge.inventaire(sites, {self.doc.site_session})
            self.assertEqual([(r["site"], r["octets_fichiers"]) for r in rows], [(nom, 3)])
            self.assertTrue((sites / nom / "image").exists())

    def test_seul_le_gestionnaire_peut_declencher_la_purge(self):
        with patch.object(frappe.local, "flags", frappe._dict(in_test=False), create=True), \
                patch.object(purge.service, "access"), patch.object(frappe, "only_for", side_effect=PermissionError) as role, \
                patch.object(purge, "_purger") as run:
            with self.assertRaises(PermissionError):
                purge.maintenant(self.doc.name)
            role.assert_called_once_with("System Manager")
            run.assert_not_called()

    def test_relecture_sous_verrou_avant_suppression(self):
        self.doc.etat = "Publication"
        with patch.object(purge.service, "config", return_value={"retention_days": 7}), \
                patch.object(frappe, "get_doc", return_value=self.doc) as read, \
                patch.object(purge, "now_datetime", return_value=self.now), patch.object(purge, "supprimer_copie") as delete:
            self.assertFalse(purge._purger(self.doc.name))
            read.assert_called_once_with(purge.service.DT, self.doc.name, for_update=True)
            delete.assert_not_called()

    def test_reprise_apres_ddl_et_marqueur_incoherent(self):
        with TemporaryDirectory() as tmp:
            sites = Path(tmp) / "sites"
            path = sites / self.doc.site_session
            path.mkdir(parents=True)
            marker = {"articles_session_id": self.doc.name, "articles_session_source": self.doc.site_source,
                      "db_name": "as_" + "0" * 24, "db_host": "db", "articles_session_coordinator": "coord"}
            (path / "site_config.json").write_text(json.dumps(marker))
            intents = Path(tmp) / "intent"
            cfg = dict(source_site="dev.localhost")
            db = Mock()
            from unittest.mock import MagicMock
            cur = MagicMock()
            db.cursor.return_value = cur
            cursor = cur.__enter__.return_value
            with patch.object(purge.provision, "lire_admin", return_value=dict(host="db", user="test", password="")), \
                    patch.object(purge.pymysql, "connect", return_value=db) as connect, patch.object(purge.service, "save") as save, \
                    patch.object(frappe, "db", Mock()) as coordinator:
                with self.assertRaisesRegex(ValueError, "marqueur"):
                    purge.supprimer_copie(self.doc, cfg, sites, "autre", intents, set())
                with self.assertRaisesRegex(ValueError, "protégée"):
                    purge.supprimer_copie(self.doc, cfg, sites, "coord", intents, {marker["db_name"]})
                connect.assert_not_called()
                cursor.fetchone.side_effect = [(1,), (marker["db_name"],), None]
                with self.assertRaisesRegex(ValueError, "identité"):
                    purge.supprimer_copie(self.doc, cfg, sites, "coord", intents, set())
                self.assertFalse(any("DROP" in c.args[0] for c in cursor.execute.call_args_list))
                cursor.fetchone.side_effect = [(1,), (marker["db_name"],), (self.doc.name,)]
                with patch.object(Path, "rename", side_effect=OSError):
                    with self.assertRaises(OSError):
                        purge.supprimer_copie(self.doc, cfg, sites, "coord", intents, set())
                save.assert_not_called()
                cursor.fetchone.side_effect = [(1,), None]
                purge.supprimer_copie(self.doc, cfg, sites, "coord", intents, set())
                self.assertFalse(path.exists())
                save.assert_called_once_with(self.doc, site_session=None)
                coordinator.after_commit.add.call_args.args[0]()
                self.assertEqual(list(intents.iterdir()), [])
