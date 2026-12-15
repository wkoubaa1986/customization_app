"""Sélection des données d'une copie Articles, sans modification de la source."""
from collections import defaultdict
from html import unescape
import os
import re
import shutil
from urllib.parse import unquote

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


# composition.py enregistre <design>-plan-a-plat.pdf en privé. En cas de
# collision, Frappe ajoute les six derniers caractères de l'empreinte au nom.
PLAN_GENERE = re.compile(r"/private/files/(EMB-[0-9]{4}-[0-9]+)-plan-a-plat(?:[0-9a-f]{6})?\.pdf")
PREFIXE_URL = re.compile(r"/(?:private/)?files/")


def urls_mentionnees(texte, connues, longueurs):
    # Comparer les URL entières connues, y compris les noms avec espaces ou
    # parenthèses dans du HTML, du Markdown ou une chaîne JSON.
    if texte in connues:
        yield texte
        return
    if not any(c in texte for c in ("/", "\\", "%", "&")):
        return
    decode = texte
    if "\\" in decode:
        decode = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), decode).replace(r"\/", "/")
    decode = unquote(unescape(decode))
    for valeur in (texte,) if decode == texte else (texte, decode):
        for debut in PREFIXE_URL.finditer(valeur):
            pos = debut.start()
            for taille in longueurs:
                if pos + taille > len(valeur):
                    break
                url = valeur[pos:pos + taille]
                if url in connues:
                    yield url


def references_catalogue(cursor, connues):
    longueurs = sorted({len(url) for url in connues})

    types_pieces = ("Attach", "Attach Image")
    types_enfants = ("Table", "Table MultiSelect")
    types = types_pieces + types_enfants
    cursor.execute("""SELECT parent, fieldname, fieldtype, options FROM tabDocField WHERE fieldtype IN %s
                      UNION ALL SELECT dt, fieldname, fieldtype, options FROM `tabCustom Field` WHERE fieldtype IN %s""",
                   (types, types))
    champs = cursor.fetchall()
    enfants = {option for dt, _, ft, option in champs if dt in CATALOGUE and ft in types_enfants and option}
    tables = set(CATALOGUE) | enfants | {"Design Emballage Variante", "Comment", "Manuel Article"}
    attaches = {(dt, champ) for dt, champ, ft, _ in champs if ft in types_pieces} | {
        ("Item", "image"), ("Manuel Article", "pdf_source")}
    cursor.execute("""SELECT table_name, column_name FROM information_schema.columns
                      WHERE table_schema=DATABASE() AND table_name IN %s AND data_type IN
                      ('char','varchar','tinytext','text','mediumtext','longtext','json','enum','set')
                      ORDER BY table_name, ordinal_position""", (tuple("tab" + t for t in sorted(tables)),))
    colonnes = defaultdict(list)
    for table, champ in cursor.fetchall():
        # Le studio propose le PDF source, sans les traductions ni les autres pièces du manuel.
        if table == "tabManuel Article" and champ != "pdf_source":
            continue
        colonnes[table].append(champ)

    references, designs = set(), set()
    for table, noms in colonnes.items():
        dt = table[3:]
        champs_sql = ", ".join(identifiant(c) for c in noms)
        requete = f"SELECT {champs_sql} FROM {identifiant(table)}"
        if dt == "Comment":
            # Frappe journalise chaque ajout de File avec un lien, y compris les
            # anciennes générations. Un commentaire rédigé conserve son lien.
            cursor.execute(requete + " WHERE COALESCE(comment_type, '') NOT IN ('Attachment','Attachment Removed')")
        elif dt in enfants and "parenttype" in noms:
            cursor.execute(requete + " WHERE parenttype IN %s OR COALESCE(parenttype, '')=''", (CATALOGUE,))
        else:
            cursor.execute(requete)
        for ligne in cursor:
            for champ, valeur in zip(noms, ligne):
                if not valeur:
                    continue
                if dt == "Design Emballage" and champ == "name":
                    designs.add(valeur)
                if (dt, champ) in attaches and valeur.startswith(("/files/", "/private/files/")):
                    references.add(valeur)
                references.update(urls_mentionnees(valeur, connues, longueurs))

    # Un schéma incomplet ou un rattachement orphelin ne prouve pas qu'un
    # plan est obsolète. La sélection par défaut est la copie intégrale.
    enfants_design = {"Design Emballage Variante"} | {
        option for dt, _, ft, option in champs if dt == "Design Emballage" and ft in types_enfants and option}
    if "plan_a_plat" not in colonnes["tabDesign Emballage"] or any("tab" + dt not in colonnes for dt in enfants_design):
        designs.clear()
    return references, designs


def selection_fichiers(cursor, source):
    """Manifeste de la base restaurée et URL dont les octets peuvent être omis."""
    cursor.execute("""SELECT file_url, file_name, attached_to_doctype, attached_to_name, attached_to_field, is_private
                      FROM tabFile WHERE is_folder=0 AND
                      (file_url LIKE '/files/%' OR file_url LIKE '/private/files/%')""")
    rattaches, autres = set(), set()
    plans = {}
    for url, nom, dt, parent, champ, prive in cursor:
        if dt in CATALOGUE:
            rattaches.add(url)
        plan_pdf = PLAN_GENERE.fullmatch(url)
        if (dt == "Design Emballage" and prive and champ in (None, "", "plan_a_plat") and plan_pdf
                and plan_pdf[1] == parent and nom == url.rsplit("/", 1)[1]):
            plans[url] = parent
        else:
            # La même URL peut appartenir à plusieurs File, même hors catalogue.
            autres.add(url)

    connues = autres.union(plans)
    # Un champ JSON ou un texte peut citer un fichier local dépourvu de fiche File.
    for dossier, prefixe in (("public/files", "/files/"), ("private/files", "/private/files/")):
        racine = source / dossier
        for chemin, _, fichiers in os.walk(racine):
            relatif = os.path.relpath(chemin, racine)
            base = prefixe if relatif == "." else prefixe + relatif + "/"
            connues.update(base + fichier for fichier in fichiers)
    references, designs = references_catalogue(cursor, connues)
    ecartables = {url for url, parent in plans.items() if parent in designs} - autres - references
    return sorted(rattaches | references), ecartables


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


def copier_fichiers(source, destination, urls, ecartables=()):
    total = taille = absents = ecartes = octets_ecartes = 0
    for url in urls:
        original, cible = chemin_fichier(source, url), chemin_fichier(destination, url)
        if original is None or cible is None or not original.is_file():
            absents += 1
            continue
        try:
            if url in ecartables:
                with original.open("rb") as pdf:
                    if pdf.read(5) == b"%PDF-":
                        octets_ecartes += os.fstat(pdf.fileno()).st_size
                        ecartes += 1
                        continue
            cible.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(original, cible)
        except FileNotFoundError:
            if original.exists():
                raise
            cible.unlink(missing_ok=True)
            absents += 1
            continue
        total += 1
        taille += cible.stat().st_size
    return dict(fichiers=total, octets_fichiers=taille, fichiers_absents=absents,
                fichiers_ecartes=ecartes, octets_fichiers_ecartes=octets_ecartes)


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
