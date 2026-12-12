"""SMS de service J−2. Le client confirme un seul lieu, sans ouvrir de session /rdv."""
from __future__ import annotations

import hashlib
import re
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, get_datetime, getdate, now_datetime

from customization_app import geocodage_adresses as geo
from customization_app import rappel_rdv as rappels
from customization_app import tournee_optimisation as tournee

DEMANDE = "Demande Position Client"
CONFIG = "Config Portail RDV"
TACHE = "Tache de travail"
PRECISION_MAX = 150
SANS_POSITION = "Sans position"
INVALIDE = "Ce lien est invalide, déjà utilisé ou expiré."


def _hash(*valeurs):
    return hashlib.sha256(frappe.as_json(list(valeurs)).encode()).hexdigest()


def _dev():
    return bool(cint(frappe.conf.get("developer_mode")) or frappe.flags.in_test
                or frappe.local.site.endswith((".localhost", ".test")))


def _delai(jours):
    n = cint(jours)
    return n if 1 <= n <= 7 else 2


def _sms(jour, url):
    return f"Aqua World - RDV du {jour:%d/%m}. Merci de confirmer le lieu de votre intervention ici {url}"


def _cle(t):
    return _hash(t.custom_client, str(getdate(t.starts_on)))


def _contexte(t, a, numero):
    # Le numéro n'est jamais affiché au porteur du lien. Un changement de client,
    # adresse, lien Maps ou mobile rend le lien caduc, y compris si le jour reste le même.
    return _hash(t.name, t.custom_client, t.select_address or "", geo.signature(a) if a else "",
                 t.google_map or "", t.secteur or "",
                 str(getdate(t.starts_on)), numero)


def _mobile(client):
    c = frappe.db.get_value("Customer", client, ["disabled", "custom_liste_telephone"], as_dict=True)
    numeros = rappels._numeros(c.custom_liste_telephone) if c and not c.disabled else []
    return numeros[0] if len(numeros) == 1 else None


def _terrain(t):
    """Toutes les visites client du calendrier, indépendamment du salarié et des types du rappel J−1."""
    if (t.status != "Open" or t.dans_local == "Oui" or not t.custom_client
            or t.custom_type_dintervention in ("Congé", "Jour de récupération")
            or not t.starts_on or get_datetime(t.starts_on) <= now_datetime()):
        return False
    # La date d'expédition Aramex n'est pas celle du passage chez le client.
    if t.custom_type_dintervention == rappels.TYPE_LIVRAISON:
        return not rappels._est_aramex(t.commande_client)
    return True


def _lieu(t, centres, verrou=False):
    """Recontrôlé à la sélection, à la création du lien et à sa confirmation.

    Sans adresse choisie, seul le point de la tâche pourra être modifié.
    """
    if not _terrain(t):
        return None
    a = None
    if t.select_address:
        a = frappe.get_doc("Address", t.select_address, for_update=verrou)
        if {l.link_name for l in a.links if l.link_doctype == "Customer"} != {t.custom_client}:
            return None
        if a.disabled or a.country != "Tunisia" or geo.position_memorisee(a) or a.get("custom_geocode_valide_par"):
            return None
    source = _estimation(t, centres)
    return (a, source) if source else None


def _estimation(t, centres):
    precedent = frappe.flags.get("tournee_sans_reseau")
    frappe.flags.tournee_sans_reseau = True
    try:
        position = tournee.coordonnees_tache(t, centres)
    finally:
        frappe.flags.tournee_sans_reseau = precedent
    if not position:
        return SANS_POSITION
    return position[2] if tournee.position_estimee(position[2]) else None


def _candidat(t, centres):
    lieu = _lieu(t, centres)
    if not lieu:
        return None
    a, source = lieu
    numero = _mobile(t.custom_client)
    return dict(tache=t.name, source=source, client=t.custom_client, adresse=t.select_address, numero=numero,
                jour=getdate(t.starts_on), expire_le=t.starts_on, contexte=_contexte(t, a, numero), cle=_cle(t))


def _visites(jour):
    return frappe.get_all(TACHE, filters={"status": "Open",
        "starts_on": ["between", [f"{jour} 00:00:00", f"{jour} 23:59:59"]]},
        fields=["name", "custom_client", "select_address", "google_map", "secteur", "starts_on",
                "custom_type_dintervention", "dans_local", "commande_client", "status"],
        order_by="starts_on asc, name asc", limit_page_length=0)


def _conflits(visites):
    """Inclure les autres visites du jour, même celles dont le point est déjà fiable."""
    adresses, clients = {}, {}
    for t in visites:
        if _terrain(t):
            # Deux tâches sans adresse ne sont pas forcément au même endroit.
            adresses.setdefault(t.custom_client, set()).add(("adresse", t.select_address) if t.select_address
                                                           else ("tâche", t.name))
    if not adresses:
        return set()
    for c in frappe.get_all("Customer", filters={"name": ["in", list(adresses)]},
                            fields=["name", "custom_liste_telephone"], limit_page_length=0):
        for n in rappels._numeros(c.custom_liste_telephone):
            clients.setdefault(n, set()).add(c.name)
    ambigus = {c for c, lieux in adresses.items() if len(lieux) > 1}
    for titulaires in clients.values():
        if len(titulaires) > 1:
            ambigus.update(titulaires)
    return ambigus


def _selection(jour, lignes=None):
    if lignes is None:
        lignes = _visites(jour)
    centres = tournee._centres_secteurs()
    resultat, erreurs = [], []
    for t in lignes:
        try:
            c = _candidat(t, centres)
            if c:
                resultat.append(c)
        except Exception:
            erreurs.append(t.name)
    deja = set(frappe.get_all(DEMANDE, filters={"visite": jour}, pluck="cle_demande", limit_page_length=0))
    return _filtrer(resultat, deja, _conflits(lignes)), erreurs


def _filtrer(lignes, deja, conflits):
    """Un SMS ne doit pas laisser un destinataire deviner laquelle de ses adresses corriger."""
    retenus = set(deja)
    for c in lignes:
        if c["cle"] in retenus:
            c["motif"] = "Déjà demandé"
        elif not c["numero"]:
            c["motif"] = "Mobile absent ou multiple"
        elif c["client"] in conflits:
            c["motif"] = "Plusieurs lieux ou mobile partagé"
        else:
            c["motif"] = ""
            retenus.add(c["cle"])
    return lignes


@frappe.whitelist(methods=["POST"])
def apercu(jours=None):
    frappe.only_for(("System Manager", "Sales Manager"))
    jour = now_datetime().date() + timedelta(days=_delai(jours))
    visites = _visites(jour)
    lignes, erreurs = _selection(jour, visites)
    return {"jour": jour.strftime("%d/%m/%Y"), "dev": _dev(), "erreurs": len(erreurs),
            "ouvertes": len(visites), "sans_position": sum(c["source"] == SANS_POSITION for c in lignes),
            "lignes": [{k: c[k] for k in ("tache", "source", "motif")} for c in lignes]}


def _preparer(c):
    """Réserver la demande en base avant tout appel à la passerelle. Pas de code en clair en base."""
    t = frappe.get_doc(TACHE, c["tache"], for_update=True)
    lieu = _lieu(t, tournee._centres_secteurs(), verrou=True)
    if not lieu:
        return None
    a, source = lieu
    if (not c["numero"] or _contexte(t, a, _mobile(t.custom_client)) != c["contexte"]
            or frappe.db.exists(DEMANDE, {"cle_demande": c["cle"]})
            or t.custom_client in _conflits(_visites(c["jour"]))):
        return None
    code = secrets.token_urlsafe(16)
    d = frappe.get_doc(dict(doctype=DEMANDE, tache=t.name, client=t.custom_client, adresse=t.select_address or None,
        visite=getdate(t.starts_on), origine=source, expire_le=t.starts_on, empreinte=_hash(code),
        contexte=c["contexte"], cle_demande=c["cle"], etat_sms="Préparé", etat_position="En attente"))
    d.insert(ignore_permissions=True)
    return d.name, code


def _envoyer(c):
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie
    from customization_app.modeles_sms import analyser

    if _dev() or c["motif"] or not cint(frappe.db.get_single_value(CONFIG, "collecte_position_active")):
        return
    base = frappe.utils.get_url().rstrip("/")
    if urlsplit(base).scheme != "https" or urlsplit(base).hostname != frappe.local.site:
        raise ValueError("Origine HTTPS de l’ERP à vérifier.")
    invitation = _preparer(c)
    if not invitation:
        frappe.db.rollback()
        return
    nom, code = invitation
    texte = _sms(c["jour"], f"{base}/position#{code}")
    if analyser(texte)["segments"] != 1:
        raise ValueError("Le SMS dépasse un segment.")
    frappe.db.commit()
    # Un délai dépassé ne prouve pas l'absence de livraison. Ne jamais réexpédier à l'aveugle.
    try:
        envoyer_sms_verifie(c["numero"], texte, tentatives=1)
    except Exception:
        frappe.db.set_value(DEMANDE, nom, "etat_sms", "À contrôler")
    else:
        frappe.db.set_value(DEMANDE, nom, {"etat_sms": "Envoyé", "envoye_le": now_datetime()})
    frappe.db.commit()


def cron():
    # Même une dérogation SMS de test sur le site DEV ne permet pas d'envoyer cette collecte.
    if _dev() or not cint(frappe.db.get_single_value(CONFIG, "collecte_position_active")):
        return
    jour = now_datetime().date() + timedelta(days=_delai(frappe.db.get_single_value(CONFIG, "collecte_position_jours")))
    lignes, erreurs = _selection(jour)
    for c in lignes:
        if c["motif"]:
            continue
        try:
            _envoyer(c)
        except Exception:
            frappe.db.rollback()
            erreurs.append(c["tache"])
    if erreurs:
        frappe.log_error(", ".join(erreurs), "Collecte de position à vérifier")


def _ouvrir(code, verrou=False):
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{22}", code):
        return None
    d = frappe.db.get_value(DEMANDE, {"empreinte": _hash(code)},
        ["name", "tache", "client", "adresse", "contexte", "visite", "expire_le", "recu_le", "etat_sms"],
        as_dict=True, for_update=verrou)
    if not d or d.recu_le or get_datetime(d.expire_le) <= now_datetime():
        return None
    # La restauration d'une sauvegarde de production ne rend aucun SMS réel utilisable sur le DEV.
    etats = ("Simulation",) if _dev() else ("Envoyé", "À contrôler")
    if d.etat_sms not in etats:
        return None
    t = frappe.get_doc(TACHE, d.tache, for_update=verrou)
    if (t.custom_client != d.client or (t.select_address or "") != (d.adresse or "")
            or getdate(t.starts_on) != getdate(d.visite)):
        return None
    lieu = _lieu(t, tournee._centres_secteurs(), verrou)
    if not lieu:
        return None
    a, _ = lieu
    if d.contexte != _contexte(t, a, _mobile(t.custom_client)) or t.custom_client in _conflits(_visites(d.visite)):
        return None
    return d, t, a


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=60, seconds=600)
def etat(code=None):
    ouvert = _ouvrir(code)
    if not ouvert:
        return {"erreur": INVALIDE}
    return {"jour": getdate(ouvert[0].visite).strftime("%d/%m"), "precision_max": PRECISION_MAX}


def _point(latitude, longitude, methode, precision):
    if methode not in ("gps", "carte", "lien"):
        return None
    if methode == "gps":
        try:
            if not 0 < float(precision) <= PRECISION_MAX:
                return None
        except (ValueError, TypeError):
            return None
    p = geo.position(latitude, longitude)
    if not p or tournee.position_grossiere(p):
        return None
    return tuple(round(x, 7) for x in p)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=30, seconds=600)
def confirmer(code=None, latitude=None, longitude=None, methode=None, precision=None):
    p = _point(latitude, longitude, methode, precision)
    if not p:
        return {"erreur": "Point hors zone ou trop imprécis. Placez le repère sur la carte."}
    ouvert = _ouvrir(code, verrou=True)
    if not ouvert:
        return {"erreur": INVALIDE}
    d, t, a = ouvert
    secteur = t.secteur or (a and a.get("custom_secteur"))
    centres = tournee._centres_secteurs()
    motif = ""
    if not centres.get(secteur) or secteur == "Hors Secteur":
        motif = "Secteur sans centre connu. Vérifier avant de modifier l’adresse."
    elif not tournee.plausible(p, secteur, centres):
        motif = "Point éloigné du secteur. Vérifier avant de modifier l’adresse."
    lien = "https://maps.google.com/?q=%.7f,%.7f" % p
    if not motif and a:
        a.custom_lien_google_map = lien
        frappe.db.set_value("Address", a.name, dict(custom_lien_google_map=lien, custom_latitude=p[0],
            custom_longitude=p[1], custom_geocode_statut="Validée", custom_geocode_source="position validée",
            custom_geocode_motif="Point confirmé par le client pour son intervention.",
            custom_geocode_signature=geo.signature(a), custom_geocode_expire_le=None, custom_geocode_valide_par=None))
    if not motif:
        # Mettre à jour modified pour invalider toute optimisation calculée avant la réponse.
        frappe.db.set_value(TACHE, t.name, "google_map", lien)
    frappe.db.set_value(DEMANDE, d.name, dict(point=lien, methode=methode,
        precision_m=float(precision) if methode == "gps" else 0, recu_le=now_datetime(),
        etat_position="À vérifier" if motif else "Confirmée", motif=motif))
    return {"ok": True, "a_verifier": bool(motif)}
