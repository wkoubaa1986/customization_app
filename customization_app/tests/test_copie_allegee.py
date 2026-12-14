import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from customization_app.sessions_articles import copie_allegee as copie


class CopieAllegee(unittest.TestCase):
    def test_journaux_reglables_et_donnees_metier_protegees(self):
        self.assertIn("tabDeleted Document", copie.journaux({}))
        self.assertEqual(copie.journaux({"empty_tables": []}), set())
        for table in ("tabGL Entry", "tabStock Ledger Entry", "tabSales Invoice Item", "tabItem", "tabComment"):
            with self.assertRaises(ValueError):
                copie.journaux({"empty_tables": [table]})

    def test_manifest_inclut_pieces_et_images_sans_rattachement(self):
        cur = Mock()
        cur.fetchall.side_effect = [
            [("/private/files/doc.pdf",), (None,), ("https://example.invalid",)],
            [("Document Produit", "pdf")],
            [("tabItem", "image"), ("tabDocument Produit", "pdf")],
            [("/private/files/doc.pdf",)], [("/files/article.png",)]]
        self.assertEqual(copie.urls_catalogue(cur), ["/files/article.png", "/private/files/doc.pdf"])

    def test_seuls_les_fichiers_choisis_sont_copies_et_independants(self):
        with TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "src", Path(tmp) / "dst"
            for site in (src, dst):
                (site / "private/files").mkdir(parents=True)
            folder = src / "private/files"
            image = folder / "fiche.pdf"
            image.write_bytes(b"PDF")
            (folder / "autre").write_bytes(b"autre")
            (folder / "lien").symlink_to(Path(tmp) / "secret")
            (Path(tmp) / "secret").write_bytes(b"secret")
            urls = ["/private/files/" + p for p in ("fiche.pdf", "absent", "../secret", "lien")]
            self.assertEqual(copie.copier_fichiers(src, dst, urls),
                             dict(fichiers=1, octets_fichiers=3, fichiers_absents=3))
            target = dst / "private/files/fiche.pdf"
            self.assertFalse(os.path.samefile(image, target))
            self.assertEqual([target], list(target.parent.iterdir()))

    def test_hash_absent_non_reutilise(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "public/files").mkdir(parents=True)
            (root / "public/files/photo.jpg").touch()
            cur = Mock()
            cur.fetchall.return_value = [("/files/photo.jpg",), ("/private/files/hors-catalogue",)]
            copie.desindexer_fichiers_absents(cur, root)
            self.assertEqual(cur.execute.call_args.args[1], (("/private/files/hors-catalogue",),))

    def test_dump_commercial_complet_et_import_sur_base_neuve(self):
        import json
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        import frappe
        from customization_app.sessions_articles import provision, worker
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "sites/source"
            source.mkdir(parents=True)
            conf = dict(source_site="source", url_template="https://{site}", db_admin_file=str(root / "admin"))
            (source.parent / "common_site_config.json").write_text("{}")
            (source / "site_config.json").write_text(json.dumps(dict(db_name="base_source", db_password="test")))
            (root / "admin").write_text(json.dumps(dict(host="db", user="test", password="test")))
            (root / "admin").chmod(0o600)
            doc = SimpleNamespace(name="AS-" + "0" * 24, owner="gestionnaire")
            connection = MagicMock()
            cursor = connection.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value = [10]
            def rpc(site, operation, **kwargs):
                self.assertEqual(operation, "sanitize")
                (root / "sites" / site / "private/articles-session/base.json").write_text("{}")
            with patch.object(frappe.local, "site", "coord", create=True), patch.object(worker, "bench", return_value=root), \
                    patch.object(provision.pymysql, "connect", return_value=connection), \
                    patch.object(provision, "run") as run, patch.object(worker, "rpc", side_effect=rpc):
                site, _ = provision.create(doc, conf)
            dump, comments, restore = (call.args[0] for call in run.call_args_list)
            self.assertIn("--single-transaction", dump)
            self.assertTrue(all("--ignore-table-data=base_source." + t in dump for t in copie.JOURNAUX))
            self.assertNotIn("--no-data", dump)
            self.assertFalse(any("Invoice" in arg or "Ledger" in arg for arg in dump))
            self.assertIn("--no-create-info", comments)
            self.assertEqual(comments[-2:], ["base_source", "tabComment"])
            self.assertEqual(restore[0], "mariadb")
            self.assertRegex(restore[-1], r"^as_[0-9a-f]{24}$")
            work = root / "sites" / site / "private/articles-session"
            self.assertIn("duree_secondes", json.loads((work / "mesures.json").read_text()))
            self.assertFalse((work / "snapshot.sql").exists())
            self.assertFalse(list(work.glob("*.cnf")))
