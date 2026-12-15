"""Copie cohérente MariaDB + fichiers dans un NOUVEAU site, jamais sur le DEV partagé."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import time

import pymysql

from . import copie_allegee as copie


def _json(path):
    return json.loads(Path(path).read_text())


def site_config(root, site):
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+", site) or site in {".", ".."}:
        raise ValueError("Nom de site invalide.")
    return {**_json(root / "sites/common_site_config.json"), **_json(root / "sites" / site / "site_config.json")}


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as out:
        os.chmod(out.name, 0o600)
        json.dump(value, out, ensure_ascii=False)
        temporary = out.name
    os.replace(temporary, path)


def client_config(values, directory):
    path = Path(directory) / ("client-" + secrets.token_hex(6) + ".cnf")
    def quoted(value):
        return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "\\r") + '"'
    user = values.get("user", values.get("db_user", values.get("db_name")))
    password = values.get("password", values.get("db_password"))
    path.write_text("[client]\n" + "\n".join(k + "=" + quoted(v) for k, v in {
        "host": values.get("host", values.get("db_host", "127.0.0.1")),
        "port": values.get("port", values.get("db_port", 3306)), "user": user, "password": password}.items()) + "\n")
    path.chmod(0o600)
    return path


def run(args, **kwargs):
    result = subprocess.run(args, stderr=subprocess.PIPE, check=False, **kwargs)
    if result.returncode:
        raise RuntimeError("Échec du provisionnement : " + Path(args[0]).name + " (" + str(result.returncode) + ").")


def check_capacity(root, source, cfg):
    """Estimation conservatrice : dump, fichiers, base restaurée et marge d'indexation."""
    connection = pymysql.connect(host=source.get("db_host", "127.0.0.1"), port=int(source.get("db_port", 3306)),
                                 user=source.get("db_user", source["db_name"]), password=source["db_password"],
                                 database=source["db_name"], connect_timeout=15)
    try:
        with connection.cursor() as cursor:
            ignored = tuple(sorted(copie.journaux(cfg) | {"tabComment"}))
            cursor.execute("""SELECT COALESCE(SUM(data_length + index_length), 0)
                              FROM information_schema.tables WHERE table_schema=%s AND table_name NOT IN %s""",
                           (source["db_name"], ignored))
            database_bytes = int(cursor.fetchone()[0])
            cursor.execute("SELECT COALESCE(SUM(file_size), 0) FROM tabFile WHERE attached_to_doctype IN %s",
                           (copie.CATALOGUE,))
            file_bytes = int(cursor.fetchone()[0])
    finally:
        connection.close()
    required = max(int(cfg.get("minimum_free_bytes", 0)),
                   int(1.5 * (2 * database_bytes + file_bytes)) + 2 * 1024 ** 3)
    if shutil.disk_usage(root).free < required:
        raise ValueError("Espace disque insuffisant : prévoir au moins " + str(round(required / 1024 ** 3, 1)) + " Gio libres pour cette copie.")


def lire_admin(cfg):
    admin_path = Path(cfg["db_admin_file"])
    if admin_path.stat().st_mode & 0o077:
        raise ValueError("Le fichier de provisionnement doit être privé (permissions 0600).")
    return _json(admin_path)


def nom_site(session, cfg):
    site = "articles-" + session.lower() + cfg.get("site_suffix", ".localhost")
    if not re.fullmatch(r"articles-as-[a-f0-9]{24}(?:\.[a-zA-Z0-9-]+)*", site):
        raise ValueError("Suffixe des sites de session invalide.")
    return site


def site_interrompu(doc, cfg):
    from .worker import bench
    site = nom_site(doc.name, cfg)
    path = bench() / "sites" / site
    marker = path / "site_config.json"
    if path.is_symlink() or marker.is_symlink() or not marker.is_file():
        return None
    values = _json(marker)
    if values.get("articles_session_id") == doc.name and values.get("articles_session_source") == doc.site_source:
        return site
    return None


def create(doc, cfg):
    import frappe
    from .worker import bench, rpc
    start = time.monotonic()
    root = bench()
    source_root = Path(cfg.get("source_bench") or root).resolve()
    source_site = cfg["source_site"]
    source = site_config(source_root, source_site)
    if source.get("articles_session_id"):
        raise ValueError("La source configurée doit être le catalogue de référence.")
    admin = lire_admin(cfg)
    site = nom_site(doc.name, cfg)
    destination = root / "sites" / site
    if destination.exists():
        marker = _json(destination / "site_config.json")
        if marker.get("articles_session_id") != doc.name:
            raise ValueError("Le site existe déjà et n'appartient pas à cette session.")
        # Un job perdu après la fin du provisionnement se reprend sans recréer sa base.
        if (destination / "private/articles-session/base.json").exists():
            status = rpc(site, "status", session=doc.name)
            if marker.get("maintenance_mode"):
                marker["maintenance_mode"] = 0
                write_json(destination / "site_config.json", marker)
            return site, status["snapshot_at"]
        raise ValueError("Une préparation interrompue existe. Abandonner cette session et en ouvrir une nouvelle.")
    # Le quota est vérifié avant toute copie ; conserver une marge pour la base et ses index.
    check_capacity(root, source, cfg)
    destination.mkdir(mode=0o700)
    for folder in ("public/files", "private/files", "private/backups", "private/articles-session", "logs"):
        (destination / folder).mkdir(parents=True, exist_ok=True)
    db_name = "as_" + secrets.token_hex(12)
    db_password = secrets.token_urlsafe(32)
    snapshot_at = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ", timespec="microseconds")
    configuration = {"db_type": "mariadb", "db_host": admin["host"], "db_port": admin.get("port", 3306),
                     "db_name": db_name, "db_password": db_password,
                     "developer_mode": 1, "pause_scheduler": 1, "disable_scheduler": 1,
                     "mute_emails": 1, "disable_email": 1, "server_script_enabled": source.get("server_script_enabled", 0),
                     "maintenance_mode": 1, "articles_session_medias": 1, "articles_session_id": doc.name,
                     "articles_session_source": source_site, "articles_session_snapshot_at": snapshot_at,
                     "articles_sessions": {"enabled": False}, "assistant_catalogue_dev": 0,
                     "host_name": cfg["url_template"].format(site=site)}
    configuration["articles_document_ai"] = {key: cfg[key] for key in ("document_ai_host", "document_ai_key_file") if key in cfg}
    configuration["articles_session_coordinator"] = frappe.local.site
    write_json(destination / "site_config.json", configuration)
    connection = pymysql.connect(host=admin["host"], port=admin.get("port", 3306), user=admin["user"], password=admin["password"], autocommit=True)
    try:
        with connection.cursor() as cursor:
            cursor.execute(f"CREATE DATABASE `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
            cursor.execute(f"CREATE USER '{db_name}'@'%%' IDENTIFIED BY %s", (db_password,))
            cursor.execute(f"GRANT ALL PRIVILEGES ON `{db_name}`.* TO '{db_name}'@'%'")
            # Cette preuve reste disponible même si l'import ou la désinfection
            # échoue avant la création du miroir Session Articles MCP.
            cursor.execute(f"CREATE TABLE `{db_name}`.__articles_copy_owner "
                           "(session_id varchar(64) PRIMARY KEY, site varchar(255), coordinator varchar(255))")
            cursor.execute(f"INSERT INTO `{db_name}`.__articles_copy_owner VALUES (%s,%s,%s)",
                           (doc.name, site, frappe.local.site))
    finally:
        connection.close()
    work = destination / "private/articles-session"
    source_client = client_config(source, work)
    target_client = client_config(admin, work)
    dump = work / "snapshot.sql"
    try:
        common = ["mariadb-dump", "--defaults-extra-file=" + str(source_client), "--skip-ssl",
                  "--single-transaction", "--quick", "--skip-lock-tables", "--skip-comments"]
        database = source["db_name"]
        ignored = sorted(copie.journaux(cfg) | {"tabComment"})
        with dump.open("wb") as stream:
            run([*common, *["--ignore-table-data=" + database + "." + t for t in ignored], database],
                stdout=stream, timeout=3600)
            types = ", ".join("'" + t + "'" for t in copie.CATALOGUE)
            where = ("reference_doctype IN (" + types + ") OR (reference_doctype='File' AND reference_name IN "
                     "(SELECT name FROM tabFile WHERE attached_to_doctype IN (" + types + ")))")
            run([*common, "--no-create-info", "--skip-triggers", "--where=" + where,
                 database, "tabComment"], stdout=stream, timeout=300)
        with dump.open("rb") as stream:
            run(["mariadb", "--defaults-extra-file=" + str(target_client), "--skip-ssl", db_name],
                stdin=stream, stdout=subprocess.DEVNULL, timeout=3600)
        restored = pymysql.connect(host=admin["host"], port=admin.get("port", 3306), user=db_name,
                                   password=db_password, database=db_name)
        try:
            with restored.cursor(pymysql.cursors.SSCursor) as cursor:
                origine = source_root / "sites" / source_site
                urls, ecartables = copie.selection_fichiers(cursor, origine)
                mesures = copie.copier_fichiers(origine, destination, urls, ecartables)
                # Garder toutes les lignes File. La désindexation est commise
                # dans la copie avant que sanitize écrive son instantané initial.
                copie.desindexer_fichiers_absents(cursor, destination)
                restored.commit()
                cursor.execute("""SELECT COALESCE(SUM(data_length + index_length),0)
                                  FROM information_schema.tables WHERE table_schema=DATABASE()""")
                db_bytes = int(cursor.fetchone()[0])
        finally:
            restored.close()
        rpc(site, "sanitize", session=doc.name, user=doc.owner, snapshot_at=snapshot_at, timeout=1800)
        mesures.update(octets_base_estimes=db_bytes, octets_instantane=(work / "base.json").stat().st_size,
                       duree_secondes=round(time.monotonic() - start, 1))
        write_json(work / "mesures.json", mesures)
        configuration["maintenance_mode"] = 0
        write_json(destination / "site_config.json", configuration)
        return site, snapshot_at
    finally:
        source_client.unlink(missing_ok=True)
        target_client.unlink(missing_ok=True)
        dump.unlink(missing_ok=True)
