"""Liens Google Maps : coordonnées, Plus Codes et identifiants de lieux.

Les identifiants extraits sont vérifiés par Geocoding API, jamais remplacés par
une recherche du nom du lieu. Aucun contenu HTML Google Maps n'est collecté.
"""
from __future__ import annotations

import base64
import hashlib
import re
import struct
from decimal import Decimal
from urllib.parse import parse_qs, unquote, urljoin, urlsplit

import frappe
import requests
from frappe.utils import now_datetime
from redis.exceptions import LockError

PREFIXE = "geocodage_liens:v1:"
TYPES_PRECIS = {"establishment", "point_of_interest", "premise", "subpremise", "street_address"}


def lien_google(url):
    try:
        p = urlsplit(url or "")
        host = (p.hostname or "").lower()
        return (p.scheme in ("https", "http") and not p.username and not p.password and p.port in (None, 80, 443)
                and (host in ("maps.app.goo.gl", "maps.google.com", "consent.google.com")
                     or (host == "goo.gl" and p.path.startswith("/maps"))
                     or (host in ("google.com", "www.google.com", "google.fr", "www.google.fr", "www.google.tn")
                         and p.path.startswith("/maps"))))
    except ValueError:
        return False


def lien_court_sans_parametres(url):
    """Seul le code partagé de Maps peut quitter l'ERP lors de la relecture J−2."""
    if not lien_google(url):
        return None
    u = urlsplit(url)
    if u.scheme != "https":
        return None
    if (u.hostname == "maps.app.goo.gl" and re.fullmatch(r"/[A-Za-z0-9_-]+/?", u.path)
            or u.hostname == "goo.gl" and re.fullmatch(r"/maps/[A-Za-z0-9_-]+/?", u.path)):
        return f"https://{u.hostname}{u.path}"
    return None


def _redirection_maps(court):
    """Une seule lecture du code. Ni page HTML, ni seconde requête sur la cible."""
    if not court or court != lien_court_sans_parametres(court):
        return None
    try:
        r = requests.head(court, allow_redirects=False, timeout=4,
                          headers={"User-Agent": "AquaWorld-ERPNext-Maps-Link/1.0"})
        if r.status_code not in (301, 302, 303, 307, 308) or not r.headers.get("location"):
            return None
        cible = urljoin(court, r.headers["location"])
        if lien_google(cible) and urlsplit(cible).hostname == "consent.google.com":
            cible = parse_qs(urlsplit(cible).query).get("continue", [""])[0]
        return cible if lien_google(cible) else None
    except (requests.RequestException, ValueError):
        return None


def repere_explicite(url):
    """Réserver la mise à jour automatique aux coordonnées du repère, sans centre de vue ni itinéraire."""
    from customization_app.geocodage_adresses import position
    from customization_app.tournee_optimisation import RE_PLUS_CODE, decoder_plus_code, position_grossiere

    if not lien_google(url):
        return None
    u = urlsplit(url)
    chemin = unquote(u.path)
    params = parse_qs(u.query)
    if ("/maps/dir" in chemin or any(k in params for k in ("destination", "origin", "daddr", "saddr"))
            or u.hostname in ("maps.app.goo.gl", "goo.gl", "consent.google.com")):
        return None
    lat, lng = r"(-?\d{1,2}\.\d{4,})", r"(-?\d{1,3}\.\d{4,})"
    paire = lat + r"\s*,\s*" + lng
    points = re.findall(r"!3d" + lat + "!4d" + lng + r"(?=!|/|$)", chemin)
    titres = re.findall(r"/maps/(?:place|search)/" + paire + r"(?=/|$)", chemin)
    # Un repère partagé par Maps peut répéter dans le titre les deux coordonnées
    # arrondies à six décimales. Seule cette répétition s'efface, jamais un second repère.
    if len(points) == len(titres) == 1 and all(
        len(titre.split(".")[1]) == 6 and abs(Decimal(titre) - Decimal(valeur)) <= Decimal("0.0000005")
        for titre, valeur in zip(titres[0], points[0])
    ):
        titres = []
    points += titres
    recherches = params.get("q", []) + params.get("query", [])
    for valeur in recherches:
        m = re.fullmatch(r"(?:loc:)?\s*" + paire, valeur.strip())
        if m:
            points.append(m.groups())
    # Un Plus Code placé au début du lieu est un repère. Les codes trop courts
    # (2 caractères avant le +) dépendent trop du choix de la ville de référence.
    for libelle in [chemin.removeprefix("/maps/place/").split("/")[0], *recherches]:
        code = RE_PLUS_CODE.match(libelle)
        if code and code.group(1).index("+") >= 4:
            p = decoder_plus_code(code.group(1))
            if p:
                points.append(p)
    uniques = {(float(x), float(y)) for x, y in points}
    if len(uniques) != 1 or len(recherches) > 1:
        return None
    p = position(*uniques.pop())
    return p if p and not position_grossiere(p) else None


def relire_repere(url, reseau=False):
    """Lecture stricte, séparée du cache historique qui peut contenir le centre de la carte."""
    court = lien_court_sans_parametres(url)
    if court:
        if not reseau:
            return None
        url = _redirection_maps(court)
    return repere_explicite(url)


def identifiant_lieu(url):
    """Les paires hexadécimales sont un format observé, non garanti par Google.
    Leur conversion ne devient exploitable qu'après retour du MÊME ID par l'API.
    Les identifiants multiples (itinéraire à plusieurs étapes) sont refusés.
    """
    if not lien_google(url):
        return None
    p = urlsplit(url)
    if "/maps/dir" in p.path:
        return None
    params = parse_qs(p.query)
    ids = set(params.get("query_place_id", []) + params.get("place_id", []))
    for q in params.get("q", []) + params.get("query", []):
        if q.startswith("place_id:"):
            ids.add(q[9:])
    for brut in re.findall(r"!1s([^!/?&#]+)", unquote(p.path)):
        m = re.fullmatch(r"0x([0-9a-fA-F]{1,16}):0x([0-9a-fA-F]{1,16})", brut)
        if m:
            b = b"\x0a\x12\x09" + struct.pack("<Q", int(m[1], 16)) + b"\x11" + struct.pack("<Q", int(m[2], 16))
            ids.add(base64.urlsafe_b64encode(b).decode().rstrip("="))
        elif re.fullmatch(r"[A-Za-z0-9_-]{10,512}", brut):
            ids.add(brut)
    if len(ids) == 1:
        candidat = ids.pop()
        return candidat if re.fullmatch(r"[A-Za-z0-9_-]{10,512}", candidat) else None
    return None


def _cible_directe(url):
    from customization_app.tournee_optimisation import coordonnees_du_lien, coordonnees_plus_code
    if "/maps/dir" in urlsplit(url).path:
        return None
    pid = identifiant_lieu(url)
    params = parse_qs(urlsplit(url).query)
    chemin = unquote(urlsplit(url).path)
    id_requete = (params.get("query_place_id") or params.get("place_id")
                  or any(q.startswith("place_id:") for q in params.get("q", []) + params.get("query", [])))
    if ("!1s" in chemin or id_requete) and not pid:
        # Le marqueur !1s0 d'une épingle déposée n'est pas un identifiant de lieu.
        # Ne jamais se rabattre sur la caméra ni ignorer un vrai identifiant ambigu.
        if (not id_requete and chemin.count("!1s") == 1 and "!1s0!" in chemin
                and "!3d" in chemin and "!4d" in chemin):
            point = repere_explicite(url)
            return {"point": list(point)} if point else None
        return None
    # @lat,lng définit la caméra. Avec un identifiant de lieu, ne pas prendre
    # le centre de l'écran pour le point désigné. !3d/!4d reste le point explicite.
    sans_camera = re.sub(r"@[^/]+", "", url) if pid else url
    p = coordonnees_du_lien(sans_camera) or coordonnees_plus_code(url)
    if p:
        return {"point": list(p)}
    return {"place_id": pid} if pid else None


def cible_lien(url, reseau=True):
    if not lien_google(url) or "/maps/dir" in urlsplit(url).path:
        return None
    cible = _cible_directe(url)
    if cible:
        return cible
    cache = frappe.cache()
    k = PREFIXE + "cible:" + hashlib.sha256(url.encode()).hexdigest()
    deja = cache.get_value(k, expires=True)
    if deja is not None:
        return deja or None
    if not reseau:
        return None
    # Les échecs de l'ancien lecteur ne sont pas repris : « sans coordonnées »
    # ne signifie pas « lien mort ».
    courant = url
    try:
        for _ in range(5):
            if not lien_google(courant):
                break
            if urlsplit(courant).hostname == "consent.google.com":
                courant = parse_qs(urlsplit(courant).query).get("continue", [""])[0]
                if not lien_google(courant):
                    break
                cible = _cible_directe(courant)
                if cible:
                    break
            r = requests.head(courant, allow_redirects=False, timeout=6,
                              headers={"User-Agent": "AquaWorld-ERPNext-Maps-Link/1.0"})
            if r.status_code not in (301, 302, 303, 307, 308) or not r.headers.get("location"):
                break
            courant = urljoin(courant, r.headers["location"])
            if not lien_google(courant):
                break
            cible = _cible_directe(courant)
            if cible:
                break
    except requests.RequestException:
        cible = None
    cache.set_value(k, cible or {}, expires_in_sec=86400 if cible else 300)
    return cible


def _decoder_lieu(data, pid):
    from customization_app.geocodage_adresses import position
    if data.get("status") != "OK":
        return None
    resultats = data.get("results") or []
    if len(resultats) != 1:
        return None
    r = resultats[0]
    geometry = r.get("geometry") or {}
    loc = geometry.get("location") or {}
    p = position(loc.get("lat"), loc.get("lng"))
    if (r.get("place_id") != pid or r.get("partial_match") or not p
            or not TYPES_PRECIS.intersection(r.get("types") or [])
            or geometry.get("location_type") not in ("ROOFTOP", "GEOMETRIC_CENTER", "RANGE_INTERPOLATED")):
        return None
    c = {"lat": p[0], "lng": p[1], "service": "google", "origine": "lien Google Maps",
         "place_id": pid, "precision": geometry.get("location_type"), "partiel": False,
         "libelle": r.get("formatted_address") or "Lieu du lien Google Maps", "obtenu_le": str(now_datetime())}
    return {"statut": "Fiable", "point": list(p), "choix": c, "candidats": [],
            "motif": "Position du lieu désigné par le lien Google Maps, identifiant confirmé par Google.",
            "distance_services_m": None}


def _geocoder_lieu(pid, reseau=True):
    from customization_app import geocodage_adresses as a, geocodage_essais as g
    if not a.reglages()["actif"]:
        return None
    cle = g._cle("google")
    if not cle:
        return None
    cache = frappe.cache()
    k = PREFIXE + "lieu:" + hashlib.sha256((pid + "|" + cle).encode()).hexdigest()
    panne = a.PREFIXE + "panne:" + hashlib.sha256(frappe.as_json(["google", cle, None]).encode()).hexdigest()
    deja = cache.get_value(k, expires=True)
    if deja is not None:
        return deja or None
    if not reseau:
        return None
    try:
        with cache.lock(cache.make_key(a.PREFIXE + "reseau:google"), timeout=90, blocking_timeout=35):
            deja = cache.get_value(k, expires=True)
            if deja is not None:
                return deja or None
            if cache.get_value(panne, expires=True):
                return None
            g._consommer()
            r = requests.get("https://maps.googleapis.com/maps/api/geocode/json",
                             params={"key": cle, "place_id": pid, "language": "fr"}, timeout=12, allow_redirects=False)
            data = r.json() if r.status_code == 200 else {}
            if r.status_code != 200 or data.get("status") in ("REQUEST_DENIED", "OVER_DAILY_LIMIT", "OVER_QUERY_LIMIT", "UNKNOWN_ERROR"):
                cache.set_value(panne, {"message": "Google Geocoding indisponible ; vérifier la clé et le quota.", "candidats": []}, expires_in_sec=300)
            resultat = _decoder_lieu(data, pid)
            cache.set_value(k, resultat or {}, expires_in_sec=86400 if resultat else 300)
            return resultat
    except (g.ServiceIndisponible, requests.RequestException, ValueError, TypeError, AttributeError, LockError):
        # Ne jamais exposer une URL contenant la clé dans une erreur utilisateur.
        return None


def resoudre_lien(url, reseau=True):
    from customization_app.geocodage_adresses import _etat_position, position
    cible = cible_lien((url or "").strip(), reseau=reseau)
    if not cible:
        return None
    if cible.get("point"):
        p = position(*cible["point"])
        return _etat_position(p, "lien adresse") if p else None
    return _geocoder_lieu(cible["place_id"], reseau=reseau)
