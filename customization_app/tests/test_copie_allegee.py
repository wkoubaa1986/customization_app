import os
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from customization_app.sessions_articles import copie_allegee as copie


class CurseurLocal(sqlite3.Cursor):
    """Exécuter le SQL de sélection hors site, avec le schéma SQLite en mémoire."""
    def execute(self, sql, args=()):
        if "FROM information_schema.columns" in sql:
            sql = """SELECT m.name, c.name FROM sqlite_master m, pragma_table_info(m.name) c
                     WHERE m.name IN %s ORDER BY m.name, c.cid"""
        params = []
        for valeurs in args:
            sql = sql.replace("%s", "(" + ",".join("?" for _ in valeurs) + ")", 1)
            params.extend(valeurs)
        return super().execute(sql, params)


class CopieAllegee(unittest.TestCase):
    def test_pdf_source_propose_par_le_studio_meme_sans_rattachement_article(self):
        with sqlite3.connect(":memory:") as db, TemporaryDirectory() as tmp:
            db.executescript("""
                CREATE TABLE tabFile (file_url, file_name, attached_to_doctype, attached_to_name,
                                      attached_to_field, is_private DEFAULT 1, is_folder DEFAULT 0);
                CREATE TABLE tabDocField (parent, fieldname, fieldtype, options);
                CREATE TABLE `tabCustom Field` (dt, fieldname, fieldtype, options);
                CREATE TABLE `tabManuel Article` (pdf_source, pdf_combine);
                INSERT INTO `tabManuel Article` VALUES ('/private/files/source.pdf','/private/files/traduction.pdf');
            """)
            for nom in ("source.pdf", "traduction.pdf", "autre.pdf"):
                db.execute("INSERT INTO tabFile (file_url,file_name,attached_to_doctype) VALUES (?,?,'Manuel Article')",
                           ("/private/files/" + nom, nom))
            self.assertEqual(copie.selection_fichiers(db.cursor(CurseurLocal), Path(tmp)),
                             (["/private/files/source.pdf"], set()))

    def test_journaux_reglables_et_donnees_metier_protegees(self):
        self.assertIn("tabDeleted Document", copie.journaux({}))
        self.assertEqual(copie.journaux({"empty_tables": []}), set())
        for table in ("tabGL Entry", "tabStock Ledger Entry", "tabSales Invoice Item", "tabItem", "tabComment"):
            with self.assertRaises(ValueError):
                copie.journaux({"empty_tables": [table]})

    def test_anciens_plans_selection_mesures_et_conservation_des_fiches_file(self):
        with sqlite3.connect(":memory:") as db, TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "src", Path(tmp) / "dst"
            (src / "private/files").mkdir(parents=True)
            (src / "public/files").mkdir(parents=True)
            db.executescript("""
                CREATE TABLE tabFile (file_url, file_name, attached_to_doctype, attached_to_name,
                                      attached_to_field, is_private DEFAULT 1, is_folder DEFAULT 0, content_hash DEFAULT 'hash');
                CREATE TABLE tabDocField (parent, fieldname, fieldtype, options);
                CREATE TABLE `tabCustom Field` (dt, fieldname, fieldtype, options);
                CREATE TABLE `tabDesign Emballage` (name, plan_a_plat, mise_en_page, journal);
                CREATE TABLE `tabDesign Emballage Variante` (parenttype, descriptif);
                CREATE TABLE tabItem (image, description);
                CREATE TABLE tabComment (comment_type, content);
                INSERT INTO `tabCustom Field` VALUES ('Design Emballage','variantes','Table','Design Emballage Variante');
            """)
            design = "EMB-2026-0001"
            prefixe = "/private/files/" + design + "-plan-a-plat"
            urls = [prefixe + suffixe + ".pdf" for suffixe in
                    ("", "000001", "000002", "000003", "000004", "000005", "000006", "000007", "000008", "000009")]
            ancien, courant, en_json, variante, article, partage, journal, commentaire, absent, doute = urls
            image, manuel = "/files/galerie.jpg", prefixe + "-manuel.pdf"
            image_sans_fiche = "/files/photo (en réserve).png"
            image_absente = "/files/article-absent.png"
            autre = "/files/hors-catalogue.pdf"
            def joindre(url, dt, parent):
                db.execute("INSERT INTO tabFile (file_url,file_name,attached_to_doctype,attached_to_name) VALUES (?,?,?,?)",
                           (url, url.rsplit("/", 1)[1], dt, parent))
            for url in [*urls, image, manuel, ancien]:
                joindre(url, "Design Emballage", design)
            joindre(partage, "Item", "Article")
            joindre(autre, "Facture", "F")
            for url in [*urls, image, manuel, image_sans_fiche, autre]:
                if url != absent:
                    contenu = b"PNG" if url in {image_sans_fiche, doute, image} else b"%PDF-1.6"
                    copie.chemin_fichier(src, url).write_bytes(contenu)
            db.execute("INSERT INTO `tabDesign Emballage` VALUES (?,?,?,?)",
                       (design, courant, '{"pdf":"' + en_json.replace("/", r"\/") + '"}',
                        '<a href="' + journal + '">voir</a> et <img src="/files/photo%20(en%20r%C3%A9serve).png">'))
            db.execute("INSERT INTO `tabDesign Emballage Variante` VALUES (?,?)", ("Design Emballage", variante))
            db.execute("INSERT INTO tabItem VALUES (?,?)", (image_absente, "Voir " + article + "#page=2"))
            db.executemany("INSERT INTO tabComment VALUES (?,?)", [("Attachment", ancien), ("Comment", commentaire)])

            cur = db.cursor(CurseurLocal)
            fichiers, ecartables = copie.selection_fichiers(cur, src)
            self.assertEqual(set(fichiers), {*urls, manuel, image, image_absente, image_sans_fiche})
            self.assertEqual(ecartables, {ancien, absent, doute})
            mesures = copie.copier_fichiers(src, dst, fichiers, ecartables)
            self.assertEqual((mesures["fichiers_ecartes"], mesures["octets_fichiers_ecartes"]), (1, 8))
            self.assertEqual(mesures["fichiers_absents"], 2)
            for url in set(fichiers) - {ancien, absent, image_absente}:
                self.assertEqual(copie.chemin_fichier(dst, url).read_bytes(), copie.chemin_fichier(src, url).read_bytes())
            self.assertFalse(copie.chemin_fichier(dst, ancien).exists())
            self.assertEqual(copie.chemin_fichier(src, ancien).read_bytes(), b"%PDF-1.6")
            avant = db.execute("SELECT rowid, file_url FROM tabFile").fetchall()
            copie.desindexer_fichiers_absents(cur, dst)
            self.assertEqual(db.execute("SELECT rowid, file_url FROM tabFile").fetchall(), avant)
            for url, empreinte in db.execute("SELECT file_url, content_hash FROM tabFile"):
                self.assertEqual(empreinte, None if url in {ancien, absent, autre} else "hash")
            db.execute("UPDATE tabFile SET attached_to_field='devis' WHERE file_url=?", (ancien,))
            self.assertNotIn(ancien, copie.selection_fichiers(cur, src)[1])
            db.execute("DROP TABLE `tabDesign Emballage Variante`")
            self.assertFalse(copie.selection_fichiers(cur, src)[1])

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
                             dict(fichiers=1, octets_fichiers=3, fichiers_absents=3, fichiers_ecartes=0, octets_fichiers_ecartes=0))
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
            source_db, admin_db, restored = MagicMock(), MagicMock(), MagicMock()
            source_db.cursor.return_value.__enter__.return_value.fetchone.return_value = [10]
            cursor = restored.cursor.return_value.__enter__.return_value
            cursor.fetchone.return_value = [10]
            def rpc(site, operation, **kwargs):
                restored.commit.assert_called_once()
                desindexer.assert_called_once_with(cursor, root / "sites" / site)
                self.assertEqual(operation, "sanitize")
                (root / "sites" / site / "private/articles-session/base.json").write_text("{}")
            with patch.object(frappe.local, "site", "coord", create=True), patch.object(worker, "bench", return_value=root), \
                    patch.object(provision.pymysql, "connect", side_effect=[source_db, admin_db, restored]), \
                    patch.object(copie, "desindexer_fichiers_absents", wraps=copie.desindexer_fichiers_absents) as desindexer, \
                    patch.object(provision, "run") as run, patch.object(worker, "rpc", side_effect=rpc):
                restored.commit.side_effect = lambda: desindexer.assert_called_once()
                site, _ = provision.create(doc, conf)
            source_db.commit.assert_not_called()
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
            mesures = json.loads((work / "mesures.json").read_text())
            self.assertIn("duree_secondes", mesures)
            self.assertEqual((mesures["fichiers_ecartes"], mesures["octets_fichiers_ecartes"]), (0, 0))
            self.assertFalse((work / "snapshot.sql").exists())
            self.assertFalse(list(work.glob("*.cnf")))
