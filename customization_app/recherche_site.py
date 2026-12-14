"""Recherche du site WooCommerce (sa demande du 13/12/2026 : remplacer FiboSearch) — le MÊME moteur que la fiche
client B2B : product-search (code exact, fautes de frappe, plein texte, sens ; photo), avec repli sur la recherche
d'ERPNext (booking_ristourne.catalogue_client).

QUI APPELLE : le SERVEUR WordPress (mu-plugin du site, point d'accès /wp-json/aqua/v1/search), jamais le navigateur.
Il envoie sa clé dans l'en-tête `X-Aqua-Key` ; ERPNext la compare à site_config `aqua_recherche_site_cle` (absente :
tout est refusé). La photo du visiteur traverse le site puis ERPNext jusqu'à product-search ; personne ne la garde.

CE QUI REVIENT : les articles EN VENTE SUR LE SITE seulement (actifs, « Sync avec WooCommerce » coché, un ID
WooCommerce actif), dans l'ordre du moteur, avec leur SKU (= code article) et leur ID WooCommerce. Ni prix ni stock :
le site relit ses propres produits. L'index de product-search est un cache rafraîchi la nuit : un code renommé ou
désactivé depuis (Ad-25L devenu Ad-MB-25L le 23/11) et un article hors site (main d'œuvre M-I-AdI) sont écartés ici.

JOURNAL : chaque recherche reçue fait une ligne « Recherche Site » (terme, mode, moteur, résultats, durée) ; le clic
du visiteur la complète (`clic`). Une trace ne casse jamais la recherche.

Réponses enveloppées par Frappe : {"message": {...}}. Refus : 403 (clé), 417 (photo illisible / service photo en
panne, détail dans `exc_type` et le message), 429 (trop de requêtes, quota de photos du jour).
"""
from __future__ import annotations

import hmac
import time

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, now_datetime, today

VERSION = 1
DOCTYPE_JOURNAL = "Recherche Site"
CLE_CONF = "aqua_recherche_site_cle"
EN_TETE_CLE = "X-Aqua-Key"
MODES = {"suggest": "Suggestions", "page": "Page"}
LIMITES = {"suggest": (10, 20), "page": (48, 50)}        # (par défaut, maximum)
# Délai laissé à product-search avant la recherche de secours : le site attend environ 1,2 s une suggestion.
DELAIS_IA = {"suggest": 0.9, "page": 2.5}
PHOTOS_PAR_JOUR = 500                                     # site_config aqua_recherche_site_photos_jour
LONGUEUR_MAX = 200


# ── Fonctions pures ──────────────────────────────────────────────────────────

def nettoyer(q) -> str:
    """Espaces réduits, 200 caractères au plus ; les antislashs d'échappement (« d\\'eau ») retirés. PURE."""
    return " ".join(str(q or "").replace("\\'", "'").replace('\\"', '"').split())[:LONGUEUR_MAX]


def limite(valeur, mode: str) -> int:
    """Nombre de résultats demandé, borné selon le mode. PURE."""
    defaut, maximum = LIMITES.get(mode, LIMITES["suggest"])
    return max(1, min(cint(valeur) or defaut, maximum))


def classer(entrees: list, site: dict, nombre: int, raison_par_defaut: list | None = None) -> list[dict]:
    """Les résultats envoyés au site, dans l'ordre du moteur : seulement les codes de `site` (en vente sur le site),
    sans doublon, `nombre` au plus. PURE.

    `entrees` : [{item_code, score?, matched_fields?}] ; `site` : {code: {wc_id, nom, type}}."""
    sortie = []
    for e in entrees or []:
        code = (e or {}).get("item_code")
        article = site.get(code)
        if not article or any(r["sku"] == code for r in sortie):
            continue
        score = e.get("score")
        sortie.append({
            "rank": len(sortie) + 1,
            "sku": code,
            "wc_id": article["wc_id"],
            "type": article["type"],
            "name": article["nom"],
            "score": round(float(score), 4) if score is not None else None,
            "reason": list(e.get("matched_fields") or raison_par_defaut or []),
        })
        if len(sortie) >= nombre:
            break
    return sortie


def cle_valide(attendue, recue) -> bool:
    """La clé reçue est celle du réglage (comparaison à temps constant) ; sans réglage, rien n'est valide. PURE."""
    return bool(attendue) and bool(recue) and hmac.compare_digest(str(attendue), str(recue))


# ── Base ─────────────────────────────────────────────────────────────────────

def _verifier_cle():
    if not cle_valide(frappe.conf.get(CLE_CONF), frappe.get_request_header(EN_TETE_CLE)):
        raise frappe.PermissionError(_("Clé du site absente ou fausse."))


def articles_du_site(codes: list[str]) -> dict:
    """{code: {wc_id, nom, type}} des codes EN VENTE SUR LE SITE : article actif, « Sync avec WooCommerce » coché, un
    ID WooCommerce actif. Un modèle (variantes) est un produit « variable » du site."""
    codes = [c for c in dict.fromkeys(codes or []) if c]
    if not codes:
        return {}
    lignes = frappe.db.sql(
        """
        SELECT i.name, i.item_name, i.has_variants, s.woocommerce_id
        FROM `tabItem` i
        JOIN `tabItem WooCommerce Server` s
          ON s.parent = i.name AND s.parenttype = 'Item' AND s.enabled = 1
        WHERE i.name IN %(codes)s AND i.disabled = 0 AND IFNULL(i.custom_sync_avec_woocommerce, 0) = 1
          AND IFNULL(s.woocommerce_id, '') != ''
        ORDER BY s.idx
        """,
        {"codes": tuple(codes)},
        as_dict=True,
    )
    sortie = {}
    for l in lignes:
        if l.name not in sortie and cint(l.woocommerce_id):
            sortie[l.name] = {"wc_id": cint(l.woocommerce_id), "nom": l.item_name,
                              "type": "variable" if cint(l.has_variants) else "simple"}
    return sortie


def _journal(**champs) -> str | None:
    """Une ligne du journal ; jamais d'erreur pour le site (DocType pas encore migré, insertion refusée…)."""
    try:
        if not frappe.db.exists("DocType", DOCTYPE_JOURNAL):
            return None
        return frappe.get_doc({"doctype": DOCTYPE_JOURNAL, **champs}).insert(ignore_permissions=True).name
    except Exception:
        frappe.log_error(title="Recherche du site : journal")
        return None


def _quota_photos_atteint() -> bool:
    """Plafond de photos par jour pour tout le site (chaque photo est lue par l'IA d'OpenAI) : True au-delà."""
    plafond = cint(frappe.conf.get("aqua_recherche_site_photos_jour")) or PHOTOS_PAR_JOUR
    cle = frappe.cache.make_key("recherche_site:photos:" + today())
    n = frappe.cache.incrby(cle, 1)
    if n == 1:
        frappe.cache.expire(cle, 2 * 86400)
    return n > plafond


def _refus(statut: int, code: str, message: str) -> dict:
    """Un refus que le site lit sans fouiller les messages de Frappe : HTTP `statut`, {ok: false, error, message}."""
    frappe.clear_messages()
    frappe.local.response["http_status_code"] = statut
    return {"ok": False, "version": VERSION, "error": code, "message": message}


def _reponse(q, mode, source, resultats, debut, **autres) -> dict:
    duree = int((time.monotonic() - debut) * 1000)
    return {"ok": True, "version": VERSION, "query": q, "mode": mode, "source": source, "total": len(resultats),
            "results": resultats, "elapsed_ms": duree, **autres}


# ── Points d'accès du site ───────────────────────────────────────────────────

@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=600, seconds=60)
def rechercher(q=None, mode="suggest", limit=None, visitor=None):
    """Recherche texte. `mode` : « suggest » (barre, 10 par défaut) ou « page » (page de résultats, 48 par défaut).
    → {ok, version, search_id, query, mode, source (« ia » | « secours »), engine_available, corrections, total,
       results: [{rank, sku, wc_id, type, name, score, reason}], elapsed_ms}"""
    from booking_ristourne import catalogue_client as CC

    _verifier_cle()
    debut = time.monotonic()
    q = nettoyer(q)
    mode = mode if mode in MODES else "suggest"
    nombre = limite(limit, mode)
    if len(q) < 2:
        return _reponse(q, mode, "ia", [], debut, search_id=None, engine_available=True, corrections={})
    # On demande plus que `nombre` : une partie des réponses n'est pas en vente sur le site.
    demande = min(50, nombre * 2 + 5)
    ia = CC.chercher_product_search(q, demande, None, timeout=DELAIS_IA[mode], lenteur_est_panne=False,
                                    website_only=True)
    resultats = classer(ia or [], articles_du_site(CC._codes(ia or [])), nombre)
    source, corrections = "ia", {}
    if not resultats:
        # Service indisponible ou lent, ou rien en vente sur le site : la recherche d'ERPNext (mots-clés, synonymes,
        # fautes corrigées), comme la fiche client.
        codes = CC._recherche_locale(q, demande, None, corrections)
        secours = classer([{"item_code": c} for c in codes], articles_du_site(codes), nombre, ["erpnext"])
        if secours or ia is None:
            resultats, source = secours, "secours"
    corrections = corrections if (source == "secours" and resultats) else {}
    search_id = _journal(requete=q, mode=MODES[mode], source="IA" if source == "ia" else "Secours ERPNext",
                         nb_resultats=len(resultats), resultats=", ".join(r["sku"] for r in resultats[:10]),
                         corrections=", ".join("%s → %s" % (k, "/".join(v)) for k, v in corrections.items()) or None,
                         duree_ms=int((time.monotonic() - debut) * 1000), visiteur=(visitor or "")[:64] or None)
    return _reponse(q, mode, source, resultats, debut, search_id=search_id, engine_available=ia is not None,
                    corrections=corrections)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=60, seconds=60)
def rechercher_photo(q=None, limit=None, visitor=None):
    """Recherche par photo (multipart, champ `image` : JPEG, PNG, WebP, HEIC ; 8 Mo au plus) + texte facultatif.
    → comme `rechercher` (mode « photo », source « photo »), plus `photo_description` (ce que l'IA a lu).
    Refus {ok: false, error, message} : 422 photo_invalide (absente, format, taille) ou photo_illisible ; 503
    photo_indisponible (service en panne) ; 429 quota_photos (plafond du jour)."""
    from booking_ristourne import catalogue_client as CC

    _verifier_cle()
    debut = time.monotonic()
    if _quota_photos_atteint():
        return _refus(429, "quota_photos", _("Trop de recherches par photo aujourd'hui : réessayez demain."))
    try:
        octets, nom, type_mime = CC._fichier_photo()
    except frappe.ValidationError as e:
        return _refus(422, "photo_invalide", str(e))
    q = nettoyer(q) or None
    nombre = limite(limit, "suggest")
    try:
        detail = CC.chercher_product_search_photo_detail(octets, nom, type_mime, q, min(50, nombre * 2 + 5), None,
                                                         website_only=True)
    except frappe.ValidationError as e:
        illisible = str(e) == _(CC.MSG_PHOTO_ILLISIBLE)
        return _refus(422 if illisible else 503, "photo_illisible" if illisible else "photo_indisponible", str(e))
    entrees, description, type_photo = detail["resultats"], detail["description"], detail.get("type")
    resultats = classer(entrees, articles_du_site(CC._codes(entrees)), nombre)
    search_id = _journal(requete=(q or description or "photo")[:LONGUEUR_MAX], mode="Photo", source="IA",
                         nb_resultats=len(resultats), resultats=", ".join(r["sku"] for r in resultats[:10]),
                         description_photo=" — ".join(x for x in (type_photo, description,
                                                                   "lecture IA de secours" if detail.get("secours_ia") else None)
                                                      if x) or None,
                         duree_ms=int((time.monotonic() - debut) * 1000), visiteur=(visitor or "")[:64] or None)
    # photo_type (travail n° 23) : la famille reconnue, à afficher au client (« Nous avons reconnu : une fontaine à
    # eau ») à la place de la liste de mots ; None tant que product-search ne la donne pas.
    # conseil : seulement quand rien n'est montré (« Recadrez la photo autour du produit ou tapez son nom. »),
    # à afficher par le site à la place de « Aucun résultat ».
    return _reponse(q, "photo", "photo", resultats, debut, search_id=search_id, engine_available=True,
                    corrections={}, photo_description=description, photo_type=type_photo,
                    conseil=None if resultats else (detail.get("conseil") or None))


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=600, seconds=60)
def clic(search_id=None, sku=None, rank=None):
    """Le visiteur a choisi un article d'une recherche : noté une fois sur la ligne du journal."""
    _verifier_cle()
    if not (search_id and sku) or not frappe.db.exists(DOCTYPE_JOURNAL, search_id):
        return {"ok": False}
    if frappe.db.get_value(DOCTYPE_JOURNAL, search_id, "clic_sku"):
        return {"ok": True, "already": True}
    frappe.db.set_value(DOCTYPE_JOURNAL, search_id, {"clic_sku": str(sku)[:140], "clic_rang": cint(rank),
                                                      "clic_le": now_datetime()}, update_modified=False)
    return {"ok": True}
