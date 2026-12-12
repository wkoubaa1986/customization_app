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
from customization_app import geocodage_liens as liens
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
                 t.google_map or "", _secteur(t, a) or "",
                 str(getdate(t.starts_on)), numero)


def _secteur(t, a):
    return t.secteur or (a and a.get("custom_secteur"))


def _motif_point(p, secteur, centres):
    if not centres.get(secteur) or secteur == "Hors Secteur":
        return "Secteur sans centre connu. Vérifier avant de modifier l’adresse."
    if not tournee.plausible(p, secteur, centres):
        return "Point éloigné du secteur. Vérifier avant de modifier l’adresse."
    return ""


def _lien_a_relire(t, a):
    """Un lien contradictoire ou antérieur à une correction ne valide pas l'adresse."""
    adresse = (a.get("custom_lien_google_map") or "").strip() if a else ""
    tache = (t.google_map or "").strip()
    if a and (a.get("custom_geocode_motif") == "Adresse modifiée : position à vérifier."
              or (a.get("custom_geocode_signature") and a.custom_geocode_signature != geo.signature(a))):
        return None
    if adresse and tache and adresse != tache:
        return None
    lien = tache or adresse
    return lien if liens.lien_google(lien) else None


def _mobile(client, verrou=False):
    c = frappe.db.get_value("Customer", client, ["disabled", "custom_liste_telephone"],
                            as_dict=True, for_update=verrou)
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
                lien=_lien_a_relire(t, a), secteur=_secteur(t, a),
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


def _priorite_du_soir(lignes):
    from customization_app import confirmation_entretien as entretien

    cfg = entretien.reglages()
    if not cfg.actif:
        return
    reserves = entretien.clients_du_soir(cfg, now_datetime().date(), rappels.rendez_vous_de_demain())
    for ligne in lignes:
        if not ligne["motif"] and ligne["client"] in reserves:
            ligne["motif"] = "Priorité au rappel du soir"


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
    _priorite_du_soir(lignes)
    # L'aperçu ne contacte jamais Google et ne corrige jamais de fiche.
    centres = tournee._centres_secteurs()
    for c in lignes:
        c["a_relire"] = False
        if c["motif"] or not c["lien"]:
            continue
        if _relire(c, centres):
            c["motif"] = "Repère récupérable sans SMS"
        elif centres.get(c["secteur"]) and c["secteur"] != "Hors Secteur":
            c["a_relire"] = bool(liens.lien_court_sans_parametres(c["lien"]))
    return {"jour": jour.strftime("%d/%m/%Y"), "dev": _dev(), "erreurs": len(erreurs),
            "ouvertes": len(visites), "sans_position": sum(c["source"] == SANS_POSITION for c in lignes),
            "lignes": [{k: c[k] for k in ("tache", "source", "motif", "a_relire")} for c in lignes]}


def _relire(c, centres, reseau=False):
    secteur = c["secteur"]
    if not c.get("lien") or not centres.get(secteur) or secteur == "Hors Secteur":
        return None
    point = liens.relire_repere(c["lien"], reseau=reseau)
    if not point:
        return None
    p = _point(*point, "lien", None)
    return p if p and not _motif_point(p, secteur, centres) else None


def _recontroler(c):
    """Relire sous verrou après la requête Maps, avant une correction ou une invitation."""
    t = frappe.get_doc(TACHE, c["tache"], for_update=True)
    lieu = _lieu(t, tournee._centres_secteurs(), verrou=True)
    if not lieu:
        return None
    a, source = lieu
    if (not c["numero"] or _contexte(t, a, _mobile(t.custom_client, verrou=True)) != c["contexte"]
            or frappe.db.exists(DEMANDE, {"cle_demande": c["cle"]})
            or t.custom_client in _conflits(_visites(c["jour"]))):
        return None
    return t, a, source


def _reprendre_repere(c, point):
    controle = _recontroler(c)
    if not controle:
        return False
    t, a, _ = controle
    lien = _lien_a_relire(t, a)
    if not lien or lien != c["lien"] or _motif_point(point, _secteur(t, a), tournee._centres_secteurs()):
        return False
    if a:
        # Conserver le lien d'origine et distinguer un repère relu d'une réponse client.
        a.custom_lien_google_map = lien
        frappe.db.set_value("Address", a.name, dict(custom_lien_google_map=lien, custom_latitude=point[0],
            custom_longitude=point[1], custom_geocode_statut="Fiable", custom_geocode_source="lien adresse",
            custom_geocode_motif="Repère du lien Maps relu avant la demande de position.",
            custom_geocode_signature=geo.signature(a), custom_geocode_expire_le=None, custom_geocode_valide_par=None))
    else:
        lien = "https://maps.google.com/?q=%.7f,%.7f" % point
    frappe.db.set_value(TACHE, t.name, "google_map", lien)
    return True


def _preparer(c):
    """Réserver la demande en base avant tout appel à la passerelle. Pas de code en clair en base."""
    controle = _recontroler(c)
    if not controle:
        return None
    t, _, source = controle
    from customization_app import confirmation_entretien as entretien

    # Si le magasin a déjà proposé le GPS, la relance reprendra le même lien.
    # Le droit de répondre pour la présence n’est ouvert qu’au passage de 20 h.
    code = (entretien.code_pour(t, c["numero"]) if entretien.eligible(t) and entretien.reglages().actif
            else secrets.token_urlsafe(16))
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
    if c.get("lien"):
        point = _relire(c, tournee._centres_secteurs(), reseau=True)
        if point:
            if _reprendre_repere(c, point):
                frappe.db.commit()
            else:
                # La fiche a changé pendant la relecture. Ne pas solliciter l'ancien contact.
                frappe.db.rollback()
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
        confirmation_envoyee(nom, False)
    else:
        confirmation_envoyee(nom, True)
    frappe.db.commit()


def cron():
    # Même une dérogation SMS de test sur le site DEV ne permet pas d'envoyer cette collecte.
    if _dev() or not cint(frappe.db.get_single_value(CONFIG, "collecte_position_active")):
        return
    jour = now_datetime().date() + timedelta(days=_delai(frappe.db.get_single_value(CONFIG, "collecte_position_jours")))
    lignes, erreurs = _selection(jour)
    _priorite_du_soir(lignes)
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


def _invitation(code, verrou=False):
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9_-]{22}", code):
        return None
    ref = frappe.db.get_value(DEMANDE, {"empreinte": _hash(code)}, ["name", "tache"], as_dict=True)
    if not ref or not ref.tache:
        return None
    # Même ordre de verrouillage qu’à 20 h. Un clic pendant la relance doit
    # relire la demande et le téléphone courants sans bloquer l’envoi en sens inverse.
    t = frappe.get_doc(TACHE, ref.tache, for_update=verrou)
    if not t.custom_client:
        return None
    numero = _mobile(t.custom_client, verrou)
    d = frappe.get_doc(DEMANDE, ref.name, for_update=verrou)
    # La restauration d’une sauvegarde de production ne rend aucun SMS réel utilisable sur le DEV.
    etats = ("Simulation",) if _dev() else ("Envoyé", "À contrôler")
    if (d.tache != t.name or d.empreinte != _hash(code) or d.etat_sms not in etats
            or get_datetime(d.expire_le) <= now_datetime()):
        return None
    if (t.custom_client != d.client or (t.select_address or "") != (d.adresse or "")
            or not t.starts_on or getdate(t.starts_on) != getdate(d.visite)
            or get_datetime(t.starts_on) <= now_datetime()):
        return None
    if not numero or t.custom_client in _conflits(_visites(d.visite)):
        return None
    if d.get("contexte_rdv"):
        from customization_app import confirmation_entretien as entretien

        if not entretien.valide(d, t, numero):
            return None
    elif d.recu_le:
        return None
    return d, t, numero


def _position(invitation, verrou=False):
    d, t, numero = invitation
    if d.recu_le or d.etat_position != "En attente":
        return None
    lieu = _lieu(t, tournee._centres_secteurs(), verrou)
    if not lieu:
        return None
    a, _ = lieu
    if d.contexte != _contexte(t, a, numero):
        return None
    return d, t, a


def _ouvrir(code, verrou=False):
    invitation = _invitation(code, verrou)
    return _position(invitation, verrou) if invitation else None


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=60, seconds=600)
def etat(code=None):
    invitation = _invitation(code)
    if not invitation:
        return {"erreur": INVALIDE}
    d, t, _ = invitation
    position = bool(_position(invitation))
    reponse = {"jour": getdate(d.visite).strftime("%d/%m"), "precision_max": PRECISION_MAX}
    if d.get("contexte_rdv"):
        from customization_app import confirmation_entretien as entretien

        cfg = entretien.reglages()
        if cfg.actif:
            return dict(reponse, entretien=True, type_intervention=t.custom_type_dintervention,
                        visite=str(getdate(d.visite)), position=position,
                        plage=entretien.annonce(t), magasin=cfg.magasin, confirme=entretien.etat(t) == entretien.CONFIRME,
                        deplacer=bool(t.deplacement_demande_le))
    return reponse if position else {"erreur": INVALIDE}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=30, seconds=600)
def repondre_entretien(code=None, action=None):
    from customization_app import confirmation_entretien as entretien

    invitation = _invitation(code, verrou=True)
    if not invitation or not invitation[0].get("contexte_rdv") or not entretien.reglages().actif:
        return {"erreur": INVALIDE}
    return entretien.repondre(invitation[1], action)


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
    motif = _motif_point(p, _secteur(t, a), tournee._centres_secteurs())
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
    from customization_app.historique_client import tracer_rdv

    tracer_rdv(t.custom_client, t.starts_on, "Lien SMS", "Position pour le rendez-vous",
               "À vérifier" if motif else "Confirmée")
    return {"ok": True, "a_verifier": bool(motif)}


# ── Lien joint à la confirmation d'un rendez-vous pris par le magasin (12/12/2026) ─────────────────────────────────
# Demande de Wassim : quand un employé réserve dans /rdv pour un client dont l'adresse n'a pas de position exacte, le
# SMS de confirmation porte déjà ce lien : inutile d'attendre J−2. Mêmes garde-fous que la collecte. La demande prise
# ici porte la même clé (client + jour) : le passage de J−2 la voit « Déjà demandé » et n'envoie pas de second SMS.

def lien_par_sms_possible(client, numero):
    """Collecte active, et UN seul mobile au dossier du client : celui qui reçoit la confirmation."""
    return bool(numero and cint(frappe.db.get_single_value(CONFIG, "collecte_position_active"))
                and _mobile(client) == numero)


def preparer_avec_confirmation(tache, numero):
    """-> (demande, url) à joindre au SMS de confirmation, ou None : rien à demander, ou pas sans risque."""
    t = frappe.get_doc(TACHE, tache)
    if not lien_par_sms_possible(t.custom_client, numero):
        return None
    c = _candidat(t, tournee._centres_secteurs())
    if not c:
        return None
    deja = set(frappe.get_all(DEMANDE, filters={"visite": c["jour"]}, pluck="cle_demande", limit_page_length=0))
    _filtrer([c], deja, _conflits(_visites(c["jour"])))
    if c["motif"] or c["numero"] != numero:
        return None
    base = frappe.utils.get_url().rstrip("/")
    if not _dev() and (urlsplit(base).scheme != "https" or urlsplit(base).hostname != frappe.local.site):
        frappe.log_error("Origine HTTPS de l’ERP à vérifier.", "Collecte de position à vérifier")
        return None
    invitation = _preparer(c)
    if not invitation:
        return None
    nom, code = invitation
    return nom, f"{base}/position#{code}"


def confirmation_envoyee(demande, envoye, objet="Position pour le rendez-vous"):
    """Sur le DEV, aucun SMS ne part : la demande reste une simulation, seul état que /position y accepte."""
    if _dev():
        etat = {"etat_sms": "Simulation"}
    elif envoye:
        etat = {"etat_sms": "Envoyé", "envoye_le": now_datetime()}
    else:
        etat = {"etat_sms": "À contrôler"}
    frappe.db.set_value(DEMANDE, demande, etat)
    from customization_app.historique_client import tracer_rdv

    d = frappe.db.get_value(DEMANDE, demande, ["client", "visite", "etat_position"], as_dict=True)
    if d:
        if d.etat_position == "En attente" and not objet.startswith("Position"):
            objet = "Position et " + objet.lower()
        tracer_rdv(d.client, d.visite, "SMS", objet, etat["etat_sms"])
