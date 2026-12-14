"""Rétention des copies. Les sessions et reçus restent sur le coordinateur."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil

import frappe
from frappe.utils import get_datetime, now_datetime
import pymysql

from . import provision, service

SESSION = re.compile(r"AS-[a-f0-9]{24}")
SITE = re.compile(r"articles-as-[a-f0-9]+(?:\.[a-zA-Z0-9-]+)*")
DATABASE = re.compile(r"as_[a-f0-9]{24}")


def retention(cfg):
    value = cfg.get("retention_days")
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError("retention_days doit être un nombre entier de jours supérieur ou égal à zéro.")
    return value


def eligible(doc, days, now):
    if days is None or doc.etat not in service.TERMINES or not doc.site_session:
        return False
    date = (doc.published_at or doc.modified) if doc.etat == "Publiee" else doc.modified
    return bool(date and (now - get_datetime(date)).total_seconds() > 86400 * days)


def cible(doc, sites, coordinator, source):
    name = doc.site_session
    if not SESSION.fullmatch(doc.name) or not SITE.fullmatch(name) or name.split(".")[0] != "articles-" + doc.name.lower():
        raise ValueError("Le nom de copie ne correspond pas à la session.")
    if name in {coordinator, source, doc.site_source} or source != doc.site_source:
        raise ValueError("Le site source ou le coordinateur est protégé.")
    path = sites / name
    if path.is_symlink() or path.parent != sites:
        raise ValueError("Chemin de copie invalide.")
    return path


def verifier_marqueur(doc, path, admin, coordinator):
    fichier = path / "site_config.json"
    if fichier.is_symlink() or not fichier.is_file():
        raise ValueError("Marqueur de copie absent.")
    marker = json.loads(fichier.read_text())
    database = marker.get("db_name") or ""
    if (marker.get("articles_session_id") != doc.name or marker.get("articles_session_source") != doc.site_source
            or marker.get("articles_session_coordinator", coordinator) != coordinator or not DATABASE.fullmatch(database)
            or marker.get("db_user", database) != database or marker.get("db_host") != admin["host"]
            or int(marker.get("db_port", 3306)) != int(admin.get("port", 3306))):
        raise ValueError("Le marqueur, le serveur MariaDB et la session doivent correspondre.")
    return database, bool(marker.get("articles_session_coordinator"))


def supprimer_copie(doc, cfg, sites, coordinator, intents, bases_protegees):
    path = cible(doc, sites, coordinator, cfg["source_site"])
    stage = sites / ("." + path.name + ".purge")
    intent = intents / (doc.name + ".json")
    if stage.is_symlink() or (stage.exists() and path.exists()):
        raise ValueError("État du dossier de purge ambigu.")
    # Le témoin survit à la suppression de la base et du répertoire. Il permet
    # de reprendre après chacune des DDL MariaDB (commit implicite).
    expected = provision._json(intent) if intent.exists() else None
    if expected and (expected["site"], expected["session"], expected["source"]) != (path.name, doc.name, doc.site_source):
        raise ValueError("Témoin de purge incohérent.")
    if path.exists():
        admin = provision.lire_admin(cfg)
        database, nouveau = verifier_marqueur(doc, path, admin, coordinator)
        if database in bases_protegees:
            raise ValueError("La base de la source ou du coordinateur est protégée.")
        identity = dict(site=path.name, session=doc.name, source=doc.site_source, db=database, host=admin["host"],
                        port=int(admin.get("port", 3306)))
        if expected is not None and expected != identity:
            raise ValueError("Identité de copie modifiée depuis le début de la purge.")
        connection = pymysql.connect(host=admin["host"], port=identity["port"], user=admin["user"],
                                     password=admin["password"], autocommit=True)
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT GET_LOCK(%s, 5)", ("articles:" + path.name,))
                if cur.fetchone()[0] != 1:
                    raise ValueError("Copie en cours d’utilisation.")
                cur.execute("SELECT SCHEMA_NAME FROM information_schema.schemata WHERE SCHEMA_NAME=%s", (database,))
                if cur.fetchone():
                    if nouveau:
                        cur.execute(f"SELECT session_id FROM `{database}`.__articles_copy_owner "
                                    "WHERE session_id=%s AND site=%s AND coordinator=%s", (doc.name, path.name, coordinator))
                    else:
                        cur.execute(f"SELECT name FROM `{database}`.`tabSession Articles MCP` WHERE name=%s AND site_session=%s",
                                    (doc.name, path.name))
                    if not cur.fetchone():
                        raise ValueError("L’identité de session dans la base de copie est différente.")
                elif not expected:
                    raise ValueError("Base de copie absente avant la première purge.")
                if not expected:
                    provision.write_json(intent, identity)
                cur.execute(f"DROP DATABASE IF EXISTS `{database}`")
                cur.execute(f"DROP USER IF EXISTS '{database}'@'%'")
                path.rename(stage)
        finally:
            connection.close()
    elif not expected:
        raise ValueError("Copie introuvable. Vérification administrative requise.")
    if stage.exists():
        shutil.rmtree(stage)
    # Effacer le témoin uniquement après le commit du coordinateur.
    service.save(doc, site_session=None)
    frappe.db.after_commit.add(lambda: intent.unlink(missing_ok=True))


def _purger(session):
    from .worker import bench, verrou_preparation
    cfg = service.config()
    doc = frappe.get_doc(service.DT, session, for_update=True)
    if not eligible(doc, retention(cfg), now_datetime()):
        return False
    with verrou_preparation(session) as acquired:
        if not acquired:
            return False
        root = bench()
        source = provision.site_config(Path(cfg.get("source_bench") or root), cfg["source_site"])
        supprimer_copie(doc, cfg, root / "sites", frappe.local.site, Path(frappe.get_site_path("private", "articles-purge")),
                        {source["db_name"], frappe.conf.db_name})
    return True


def quotidienne():
    if not service.enabled() or retention(service.config()) is None:
        return
    for name in frappe.get_all(service.DT, filters={"etat": ["in", sorted(service.TERMINES)],
                               "site_session": ["is", "set"]}, pluck="name"):
        try:
            _purger(name)
            frappe.db.commit()
        except Exception as exc:
            frappe.db.rollback()
            frappe.log_error(title="Purge copie Articles " + name, message="Purge interrompue (" + type(exc).__name__ + ").")
            frappe.db.commit()


@frappe.whitelist(methods=["POST"])
def maintenant(session):
    service.access()
    frappe.only_for("System Manager")
    if not _purger(session):
        frappe.throw("Cette copie ne remplit pas les conditions de rétention.")
    return {"purgee": session}


def inventaire(sites, sessions):
    result = []
    for path in sorted(sites.iterdir()):
        if not SITE.fullmatch(path.name) or path.is_symlink() or not path.is_dir():
            continue
        if path.name in sessions:
            continue
        size = 0
        for folder, dirs, names in os.walk(path, followlinks=False):
            for name in names:
                file = Path(folder) / name
                try:
                    size += file.lstat().st_size
                except FileNotFoundError:
                    pass
        result.append(dict(site=path.name, date=datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).date().isoformat(),
                           octets_fichiers=size))
    return result


def tailles_bases(sites, rows, cfg):
    """Complément de taille en lecture seule sur le serveur du provisionneur."""
    if not rows or not cfg.get("db_admin_file"):
        return
    try:
        admin = provision.lire_admin(cfg)
    except (OSError, ValueError):
        return
    databases = {}
    for row in rows:
        marker = sites / row["site"] / "site_config.json"
        if marker.is_symlink() or not marker.is_file():
            continue
        try:
            values = provision._json(marker)
            db = values.get("db_name") or ""
            if (DATABASE.fullmatch(db) and values.get("db_host") == admin["host"]
                    and int(values.get("db_port", 3306)) == int(admin.get("port", 3306))):
                databases.setdefault(db, []).append(row)
        except (OSError, ValueError):
            continue
    if not databases:
        return
    try:
        with pymysql.connect(host=admin["host"], port=int(admin.get("port", 3306)), user=admin["user"],
                             password=admin["password"], connect_timeout=5) as conn, conn.cursor() as cur:
            cur.execute("""SELECT table_schema, SUM(data_length + index_length) FROM information_schema.tables
                           WHERE table_schema IN %s GROUP BY table_schema""", (tuple(databases),))
            for db, size in cur.fetchall():
                for row in databases[db]:
                    row["octets_base_estimes"] = int(size or 0)
    except pymysql.MySQLError:
        return


@frappe.whitelist()
def orphelines():
    from .worker import bench
    service.access()
    frappe.only_for("System Manager")
    # Une préparation interrompue peut précéder l'enregistrement de site_session.
    rows = frappe.get_all(service.DT, fields=["name", "site_session"])
    sites = bench() / "sites"
    known = {r.site_session for r in rows if r.site_session}
    suffix = service.config().get("site_suffix", ".localhost")
    known.update("articles-" + r.name.lower() + suffix for r in rows if not r.site_session)
    rows = inventaire(sites, known)
    tailles_bases(sites, rows, service.config())
    return rows
