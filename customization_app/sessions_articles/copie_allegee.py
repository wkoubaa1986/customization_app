"""Sélection des données d'une copie Articles, sans modification de la source."""
import shutil

from . import plan

# Liste fermée : même un mauvais réglage ne doit pas vider une table métier.
JOURNAUX = frozenset({
    "tabDeleted Document", "tabVersion", "tabCommunication", "tabCommunication Link",
    "tabCommunication Email Link", "tabWooCommerce Request Log", "tabWooCommerce Item Sync Log",
    "tabConsole Log", "tabScheduled Job Log", "tabError Log", "tabAccess Log",
    "tabActivity Log", "tabRoute History", "tabEmail Queue", "tabEmail Queue Recipient",
    "tabNotification Log", "tabView Log", "tabWeb Page View", "__global_search",
})
CATALOGUE = tuple(sorted((set(plan.DOCTYPES) - {"File"}) | {
    "Design Emballage", "Dossier Produit Source", "Dossier Produit Image", "Dossier Produit Variante", "Letter Head"}))


def journaux(cfg):
    value = cfg.get("empty_tables", sorted(JOURNAUX))
    if not isinstance(value, list) or not all(isinstance(t, str) and t in JOURNAUX for t in value):
        raise ValueError("empty_tables doit être une liste de tables de journaux reconnues.")
    return set(value)


def identifiant(nom):
    return "`" + nom.replace("`", "``") + "`"


def urls_catalogue(cursor):
    cursor.execute("SELECT DISTINCT file_url FROM tabFile WHERE is_folder=0 AND attached_to_doctype IN %s",
                   (CATALOGUE,))
    urls = {r[0] for r in cursor.fetchall()}
    # Inclure les images non jointes à l'article et les fichiers choisis dans les
    # tables enfants d'un dossier, même s'ils ont un autre rattachement File.
    cursor.execute("""
        SELECT parent, fieldname FROM tabDocField WHERE fieldtype IN ('Attach','Attach Image') AND parent IN %s
        UNION SELECT dt, fieldname FROM `tabCustom Field` WHERE fieldtype IN ('Attach','Attach Image') AND dt IN %s
        """, (CATALOGUE, CATALOGUE))
    fields = set(cursor.fetchall()) | {("Item", "image")}
    cursor.execute("""SELECT table_name, column_name FROM information_schema.columns
                      WHERE table_schema=DATABASE() AND table_name IN %s""", (tuple("tab" + t for t in CATALOGUE),))
    columns = set(cursor.fetchall())
    for dt, field in sorted(fields):
        table = "tab" + dt
        if (table, field) in columns:
            column = identifiant(field)
            cursor.execute(f"SELECT DISTINCT {column} FROM {identifiant(table)} WHERE {column} IS NOT NULL")
            urls.update(r[0] for r in cursor.fetchall())
    return sorted(url for url in urls if isinstance(url, str) and url.startswith(("/files/", "/private/files/")))


def chemin_fichier(site, url):
    if url.startswith("/private/files/"):
        dossier, nom = "private/files", url[len("/private/files/"):]
    elif url.startswith("/files/"):
        dossier, nom = "public/files", url[len("/files/"):]
    else:
        return None
    if not nom or any(p in {"", ".", ".."} for p in nom.split("/")) or "\\" in nom or "\x00" in nom:
        return None
    racine = (site / dossier).resolve()
    chemin = (racine / nom).resolve()
    return chemin if chemin.is_relative_to(racine) else None


def copier_fichiers(source, destination, urls):
    total = taille = absents = 0
    for url in urls:
        original, cible = chemin_fichier(source, url), chemin_fichier(destination, url)
        if original is None or cible is None or not original.is_file():
            absents += 1
            continue
        cible.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(original, cible)
        except FileNotFoundError:
            if original.exists():
                raise
            cible.unlink(missing_ok=True)
            absents += 1
            continue
        total += 1
        taille += cible.stat().st_size
    return dict(fichiers=total, octets_fichiers=taille, fichiers_absents=absents)


def desindexer_fichiers_absents(cursor, destination):
    # Frappe déduplique les nouveaux uploads par content_hash avant de lire
    # les octets. Garder la fiche File pour les liens et les renommages, mais
    # empêcher la réutilisation d'un blob que la copie ne possède pas.
    cursor.execute("""SELECT DISTINCT file_url FROM tabFile WHERE content_hash IS NOT NULL AND
                      (file_url LIKE '/files/%' OR file_url LIKE '/private/files/%')""")
    missing = []
    for (url,) in cursor.fetchall():
        path = chemin_fichier(destination, url)
        if path is None or not path.is_file():
            missing.append(url)
    for start in range(0, len(missing), 500):
        cursor.execute("UPDATE tabFile SET content_hash=NULL WHERE file_url IN %s", (tuple(missing[start:start + 500]),))
