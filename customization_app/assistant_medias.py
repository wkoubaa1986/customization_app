"""Photos Item : fichiers joints distincts de l'image principale, droits natifs."""
from __future__ import annotations

import base64
import hashlib
import io
import ipaddress
import json
import re
import socket
from pathlib import PurePosixPath
from urllib.parse import urljoin, urlsplit

import frappe
from frappe.utils import get_datetime
from PIL import Image

MAX_IMAGE = 8 * 1024 * 1024
MAX_LOT = 32 * 1024 * 1024
EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".svg"}


def _article(code, ecriture=False, modifie_le=None):
    if frappe.session.user == "Guest":
        raise frappe.PermissionError("Connexion requise.")
    d = frappe.get_doc("Item", code, for_update=ecriture)
    d.check_permission("read")
    if ecriture:
        d.check_permission("write")
    if modifie_le and get_datetime(modifie_le) != get_datetime(d.modified):
        raise frappe.TimestampMismatchError("L'article a changé. Relire sa fiche.")
    return d


def _fichier(nom):
    from aquaworld_ia.documents_produit.contexte import fichier_lisible, lisible_par_rattachement
    if nom.startswith(("/files/", "/private/files/")):
        return fichier_lisible(nom)
    f = frappe.get_doc("File", nom)
    if not (f.has_permission("read") or lisible_par_rattachement(f)):
        raise frappe.PermissionError("Fichier inaccessible.")
    return f


def images_article(code):
    d = _article(code)
    photos = []
    for r in frappe.get_all("File", filters={"attached_to_doctype": "Item", "attached_to_name": d.name, "is_folder": 0},
                            fields=["name", "file_name", "file_url", "is_private", "file_size"], order_by="creation, name"):
        if PurePosixPath(r.file_name.lower()).suffix not in EXTENSIONS:
            continue
        try:
            _fichier(r.name)
        except frappe.PermissionError:
            continue
        photos.append(dict(r, principale=r.file_url == d.image))
    return {"code": d.name, "image_principale": d.image, "modifie_le": str(d.modified),
            "total": len(photos), "images": photos}


def _cible_publique(url):
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        frappe.throw("Utiliser une URL HTTP(S) publique sans identifiants.")
    port = p.port or (443 if p.scheme == "https" else 80)
    if port not in (80, 443):
        frappe.throw("Seuls les ports HTTP(S) habituels sont acceptés.")
    try:
        adresses = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(p.hostname, port, type=socket.SOCK_STREAM)))
    except OSError:
        frappe.throw("Le serveur de l'image est introuvable.")
    if not adresses or any(not ipaddress.ip_address(a).is_global for a in adresses):
        frappe.throw("L'image doit provenir d'un serveur public.")
    return p, port, adresses[0]


def _telecharger(url):
    """Épingler l'adresse validée ; revalider chaque redirection, sans proxy ni cookies."""
    import urllib3
    for _ in range(4):
        p, port, adresse = _cible_publique(url)
        options = {"timeout": urllib3.Timeout(connect=10, read=20), "retries": False}
        if p.scheme == "https":
            pool = urllib3.HTTPSConnectionPool(adresse, port, server_hostname=p.hostname,
                                               assert_hostname=p.hostname, cert_reqs="CERT_REQUIRED", **options)
        else:
            pool = urllib3.HTTPConnectionPool(adresse, port, **options)
        try:
            r = pool.urlopen("GET", (p.path or "/") + ("?" + p.query if p.query else ""),
                             headers={"Host": p.netloc, "User-Agent": "AquaWorld-MCP/1.0"},
                             redirect=False, preload_content=False)
            try:
                if r.status in (301, 302, 303, 307, 308):
                    url = urljoin(url, r.headers.get("Location", ""))
                    continue
                if r.status != 200:
                    frappe.throw("Téléchargement de l'image refusé (HTTP %s)." % r.status)
                return r.read(MAX_IMAGE + 1, decode_content=True)
            finally:
                r.close()
        except urllib3.exceptions.HTTPError:
            frappe.throw("Impossible de télécharger l'image.")
        finally:
            pool.close()
    frappe.throw("Trop de redirections pour cette image.")


def _verifier_image(contenu):
    if not contenu or len(contenu) > MAX_IMAGE:
        frappe.throw("Chaque image doit faire entre 1 octet et 8 Mo.")
    try:
        with Image.open(io.BytesIO(contenu)) as im:
            ext = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}.get(im.format)
            if not ext or im.width * im.height > 40_000_000:
                raise ValueError()
            im.verify()
    except Exception:
        frappe.throw("Image invalide : utiliser JPG, PNG ou WebP, au maximum 40 millions de pixels.")
    return ext


def _preparer(spec):
    if not isinstance(spec, dict) or set(spec) - {"url", "fichier", "contenu_base64", "nom"}:
        frappe.throw("Chaque image accepte url, fichier ou contenu_base64, et un nom facultatif.")
    sources = [k for k in ("url", "fichier", "contenu_base64") if spec.get(k)]
    if len(sources) != 1:
        frappe.throw("Choisir une seule source par image.")
    source = sources[0]
    if not isinstance(spec[source], str) or ("nom" in spec and not isinstance(spec["nom"], str)):
        frappe.throw("La source et le nom de l'image doivent être du texte.")
    f = None
    if source == "fichier" or (source == "url" and spec[source].startswith(("/files/", "/private/files/"))):
        f = _fichier(spec[source])
        if not f.file_url.startswith(("/files/", "/private/files/")):
            frappe.throw("Choisir un fichier déjà enregistré sur ce site.")
        if (f.file_size or 0) > MAX_IMAGE:
            frappe.throw("Image trop lourde (8 Mo au maximum).")
        contenu = f.get_content()
    elif source == "url":
        contenu = _telecharger(spec[source])
    else:
        valeur = spec[source]
        if not isinstance(valeur, str) or len(valeur) > (MAX_IMAGE * 4 // 3 + 10):
            frappe.throw("Image encodée trop lourde.")
        try:
            contenu = base64.b64decode(valeur, validate=True)
        except (ValueError, TypeError):
            frappe.throw("Le contenu_base64 est invalide.")
    ext = _verifier_image(contenu)
    if ext == "jpg" and frappe.get_system_settings("strip_exif_metadata_from_uploaded_images"):
        # Même normalisation que File.save_file, pour reconnaître un JPEG réimporté.
        from frappe.utils.image import strip_exif_data
        contenu = strip_exif_data(contenu, "image/jpeg")
    nom = spec.get("nom") or (f.file_name if f else "photo." + ext)
    nom = re.sub(r"[^\w .-]", "_", PurePosixPath(str(nom)).name)[:100]
    nom = str(PurePosixPath(nom).with_suffix("." + ext))
    return {"contenu": contenu, "nom": nom, "prive": int(f.is_private) if f else 0,
            "hash": hashlib.md5(contenu, usedforsecurity=False).hexdigest(), "source": f.name if f else None}


def ajouter_images_article(code, images, principale=None, appliquer=0, modifie_le=None):
    """Ajout sans suppression : aucune photo ne devient principale implicitement."""
    d = _article(code, True, modifie_le)
    images = json.loads(images) if isinstance(images, str) else images
    if not isinstance(images, list) or not 1 <= len(images) <= 20:
        frappe.throw("Fournir de 1 à 20 images.")
    if appliquer not in (0, 1) or (principale is not None and (type(principale) is not int or not 1 <= principale <= len(images))):
        frappe.throw("appliquer : 0 ou 1 ; principale : position de l'image, à partir de 1.")
    preparations = [_preparer(s) for s in images]
    if sum(len(s["contenu"]) for s in preparations) > MAX_LOT:
        frappe.throw("Le lot dépasse 32 Mo.")
    resultat = {"code": code, "applique": bool(appliquer), "image_principale_avant": d.image,
                "principale": principale, "images": [{"nom": s["nom"], "taille": len(s["contenu"]), "prive": s["prive"]} for s in preparations]}
    if not appliquer:
        return dict(resultat, modifie_le=str(d.modified))
    fichiers = []
    for i, s in enumerate(preparations):
        existant = frappe.db.get_value("File", {"attached_to_doctype": "Item", "attached_to_name": code,
                                               "content_hash": s["hash"], "is_private": s["prive"]}, "name")
        if existant:
            f = _fichier(existant)
        else:
            f = frappe.get_doc({"doctype": "File", "file_name": s["nom"], "content": s["contenu"],
                                "attached_to_doctype": "Item", "attached_to_name": code, "is_private": s["prive"]})
            f.insert()
        fichiers.append(f)
        resultat["images"][i].update(fichier=f.name, url=f.file_url, reutilise=bool(existant))
    if principale is not None:
        _lier_principale(fichiers[principale - 1])
        d.image = fichiers[principale - 1].file_url
        d.save()
    d.add_comment("Comment", text="Images jointes via ChatGPT : " + str(len(fichiers)))
    return dict(resultat, image_principale=d.image, modifie_le=str(d.modified))


def _lier_principale(f):
    # Sinon le hook Attach Image crée une deuxième ligne File pour le même fichier.
    if f.attached_to_field != "image":
        f.attached_to_field = "image"
        f.save()


def est_photo_article(f):
    return (f.get("attached_to_doctype") == "Item" and bool(f.get("attached_to_name")) and bool(f.get("file_url"))
            and PurePosixPath((f.get("file_name") or "").lower()).suffix in EXTENSIONS)


def definir_image_principale(code, fichier, appliquer=0, modifie_le=None):
    d = _article(code, True, modifie_le)
    f = _fichier(fichier)
    if f.attached_to_name != code or not est_photo_article(f):
        frappe.throw("Choisir une image déjà jointe à cet article.")
    if appliquer not in (0, 1):
        frappe.throw("appliquer : 0 ou 1.")
    avant = d.image
    if appliquer and d.image != f.file_url:
        _lier_principale(f)
        d.image = f.file_url
        d.save()
        d.add_comment("Comment", text="Image principale choisie via ChatGPT.")
    return {"code": code, "applique": bool(appliquer), "avant": avant, "apres": f.file_url, "modifie_le": str(d.modified)}


OUTILS = {
    "images_article": ("Lister l'image principale et les photos jointes d'un article ou d'une variante.", {"code": ["string", "Code article"]}, False, None),
    "ajouter_images_article": ("Joindre 1 à 20 photos sans retirer les anciennes. Aperçu par défaut. JPG/PNG/WebP, 8 Mo/image, 32 Mo/lot. principale choisit une position à partir de 1 ; absent conserve l'image principale.", {
        "code": ["string", "Code article ou variante"], "images": ["array", "Sources : url publique, fichier existant (nom File ou /files/…), ou contenu_base64 ; nom facultatif", {"items": {"type": "object", "properties": {k: {"type": "string"} for k in ("url", "fichier", "contenu_base64", "nom")}, "additionalProperties": False}, "minItems": 1, "maxItems": 20}],
        "principale": ["integer", "Position de la nouvelle principale, 1 à 20"], "appliquer": ["integer", "0 aperçu, 1 ajout"], "modifie_le": ["string", "Version de la fiche lue"]}, True, ["code", "images"]),
    "definir_image_principale": ("Choisir une photo déjà jointe comme image principale ; les autres pièces jointes restent conservées. Aperçu par défaut.", {
        "code": ["string", "Code article"], "fichier": ["string", "Nom File ou URL locale retournée par images_article"], "appliquer": ["integer", "0 aperçu, 1 enregistrer"], "modifie_le": ["string", "Version de la fiche"]}, True, ["code", "fichier"]),
}

INSTRUCTIONS = """Photos multiples : images_article liste les fichiers joints, ajouter_images_article ajoute des photos sans remplacer la principale sauf choix explicite, definir_image_principale choisit une photo existante. Aucun fichier n'est supprimé. Les photos supplémentaires sont reprises par Documents produit IA. Une image en conversation nécessite ses octets ou une URL accessible ; ne jamais inventer un lien."""
