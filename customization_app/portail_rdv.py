"""
Portail public de prise de rendez-vous — /rdv.

Le client reçoit un lien, saisit SON numéro de téléphone, reçoit un code par
SMS (OTP), puis réserve : Entretien / Réparation (tout client connu) ou
Installation (client AVEC commande — il la choisit). Le créneau est une
DEMI-JOURNÉE (date + matin/après-midi, décision 27/08/2026) : la tâche est
créée FERME au calendrier (custom_reservation_app=1), l'heure exacte et le
staff définitif restant au magasin.

SÉCURITÉ — tout est public (allow_guest), donc chaque porte est gardée :
  - l'OTP (6 chiffres, 5 min) vit dans le cache redis, jamais renvoyé au client ;
  - 3 envois de code max par numéro / 15 min, et par IP ;
  - 5 essais de vérification max par code ;
  - un numéro inconnu reçoit la MÊME réponse qu'un envoi réussi — le portail
    ne confirme jamais qu'un numéro est client (pas d'énumération) ;
  - la session est un jeton aléatoire de 32 octets, 30 min, en cache.

Réglages : single « Config Portail RDV » — actif, employé par défaut (le
champ staff de la tâche est obligatoire ; le magasin réaffecte), heures des
demi-journées.
"""
from __future__ import annotations

import random
import re
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import (add_days, cint, formatdate, get_datetime, getdate,
                          nowdate)

DOCTYPE_CONFIG = "Config Portail RDV"
DOCTYPE_TACHE = "Tache de travail"

TYPES_TOUT_CLIENT = ("Entretien", "Réparation")
TYPE_AVEC_COMMANDE = "Installation"
# La LIVRAISON par notre équipe (30/08/2026) : comme l'installation, elle se
# réserve sur UNE commande — mais seulement si le magasin l'a autorisée sur
# cette commande (`custom_livraison_equipe`). Aramex livre tout le reste.
TYPE_LIVRAISON = "Livraison"
TYPES_AVEC_COMMANDE = (TYPE_AVEC_COMMANDE, TYPE_LIVRAISON)

OTP_TTL = 300           # 5 minutes
SESSION_TTL = 1800      # 30 minutes
INSCRIPTION_TTL = 900   # 15 minutes pour remplir le formulaire d'inscription
ENVOIS_MAX = 3          # par numéro, sur 15 min
# Par IP : bien plus large. Les opérateurs mobiles tunisiens font du NAT de
# groupe (CGNAT) : des dizaines de clients LÉGITIMES partagent la même adresse
# publique — un plafond serré (9) bloquait des clients innocents « Trop de
# demandes » alors qu'ils n'avaient rien demandé (constaté : OTP jamais reçus).
ENVOIS_MAX_IP = 30
ENVOIS_FENETRE = 900
ESSAIS_MAX = 5

HORIZON_JOURS = 60      # on ne réserve pas au-delà de deux mois

MESSAGE_GENERIQUE = ("Si ce numéro est connu de nos services, un code vient "
                     "de lui être envoyé par SMS.")


# ------------------------------------------------------------------ outils


def _normaliser(telephone):
    """« +216 58 175 057 » -> « 58175057 ». None si ce n'est pas un numéro TN."""
    chiffres = re.sub(r"\D", "", telephone or "")
    if chiffres.startswith("216"):
        chiffres = chiffres[3:]
    return chiffres if re.fullmatch(r"[2-9]\d{7}", chiffres) else None


def _cache():
    return frappe.cache()


def _compteur_depasse(cle, maximum, fenetre):
    """Incrémente un compteur à fenêtre glissante. True si la limite est atteinte."""
    c = _cache()
    valeur = cint(c.get_value(cle) or 0) + 1
    c.set_value(cle, valeur, expires_in_sec=fenetre)
    return valeur > maximum


def _clients_du_numero(numero):
    """TOUTES les fiches client qui portent ce numéro — un même téléphone sert
    parfois à plusieurs clients (famille, entreprise) : quand il y en a plus
    d'une, l'écran fait CHOISIR après l'OTP (demande 29/08, ex. 98985900).
    Celles qui ont des commandes sortent en premier."""
    lignes = frappe.db.sql(
        """SELECT name, customer_name FROM tabCustomer
           WHERE COALESCE(disabled, 0) = 0
             AND (REPLACE(REPLACE(COALESCE(custom_liste_telephone, ''), ' ', ''),
                          '+216', '') LIKE %(motif)s
                  OR REPLACE(COALESCE(mobile_no, ''), ' ', '') LIKE %(motif)s)""",
        {"motif": "%%%s%%" % numero}, as_dict=True)
    if len(lignes) > 1:
        avec_commande = {l.name for l in lignes if frappe.db.exists(
            "Sales Order", {"customer": l.name, "docstatus": ["<", 2]})}
        lignes.sort(key=lambda l: (l.name not in avec_commande,
                                   (l.customer_name or l.name).lower()))
    return [{"client": l.name, "nom": l.customer_name or l.name} for l in lignes]


def _config():
    valeurs = frappe.db.get_singles_dict(DOCTYPE_CONFIG) or {}
    if valeurs.get("actif") is not None and not cint(valeurs.get("actif")):
        frappe.throw(_("La prise de rendez-vous en ligne est momentanément fermée."))
    return valeurs


def _session(jeton, adresse=None, commande=None, tache=None, type_intervention=None, compte=False):
    donnees = _cache().get_value("rdv_session:%s" % (jeton or "")) or None
    if not donnees:
        frappe.throw(_("Session expirée — recommencez avec votre numéro."),
                     frappe.AuthenticationError)
    _verifier_portee(donnees, adresse, commande, tache, type_intervention, compte)
    return donnees


def _verifier_portee(session, adresse=None, commande=None, tache=None, type_intervention=None, compte=False):
    """Séance ouverte par le LIEN du site (`ouvrir_commande_site`, sans code SMS) : limitée à SA commande — son
    adresse, son installation (ou sa livraison), son rendez-vous. Le reste du compte (autres adresses et commandes,
    historique, assistant, nouvelle adresse) demande le code SMS : la synchro du site rattache une commande à un client
    existant par son numéro, un inconnu qui taperait ce numéro au panier ne doit rien lire de son compte.
    `compte` : action sur le compte entier."""
    seule = session.get("commande_seule")
    if not seule:
        return
    if (compte or (commande and commande != seule)
            or (adresse and adresse not in (session.get("adresses_seules") or []))
            or (type_intervention and type_intervention not in TYPES_AVEC_COMMANDE)
            or (tache and frappe.db.get_value(DOCTYPE_TACHE, tache, "commande_client") != seule)):
        frappe.throw(_("Ce lien sert seulement à votre commande {0}. Pour le reste de votre compte, identifiez-vous "
                       "avec votre numéro de téléphone.").format(seule), frappe.PermissionError)


def _commandes_du_client(client):
    """Les commandes du client — `sans_tache` dit si une intervention est déjà
    planifiée : l'installation ne se réserve QUE sur une commande encore sans
    tâche (décision 27/08)."""
    return frappe.db.sql(
        """SELECT so.name, so.transaction_date, so.grand_total, so.status,
                  so.docstatus,
                  IFNULL(so.custom_livraison_equipe, 0) AS livraison_equipe,
                  EXISTS (
                      SELECT 1 FROM `tabSales Order Item` i
                      WHERE i.parent = so.name AND i.parenttype = 'Sales Order'
                        AND i.item_code LIKE 'M-I-%%') AS avec_installation,
                  NOT EXISTS (
                      SELECT 1 FROM `tabTache de travail` t
                      WHERE t.commande_client = so.name
                        AND t.status != 'Cancelled') AS sans_tache
           FROM `tabSales Order` so
           WHERE so.customer = %(c)s AND so.docstatus < 2
             AND so.status != 'Closed'
           ORDER BY so.transaction_date DESC
           LIMIT 10""", {"c": client}, as_dict=True)


def _rendez_vous_du_client(client):
    """Les rendez-vous du client, passés et à venir — l'historique du portail."""
    lignes = frappe.get_all(
        DOCTYPE_TACHE,
        filters={"custom_client": client},
        fields=["name", "custom_type_dintervention", "starts_on", "status",
                "custom_reservation_app"],
        order_by="starts_on desc", limit_page_length=10)
    etats = {"Open": _("Prévu"), "Completed": _("Terminé"), "Cancelled": _("Annulé")}
    demain = add_days(getdate(nowdate()), 1)
    return [{
        "tache": l.name,
        "type": l.custom_type_dintervention,
        "date": str(l.starts_on)[:16] if l.starts_on else "",
        "etat": etats.get(l.status, l.status),
        "en_ligne": bool(l.custom_reservation_app),
        # À venir : encore ouvert et pas encore passé — c'est lui que le rappel
        # de l'onglet Réserver affiche, même le jour J.
        "a_venir": l.status == "Open" and bool(l.starts_on)
                   and l.starts_on >= frappe.utils.now_datetime(),
        # Modifiable : encore ouvert et non verrouillé. Le verrou ne couvre que
        # la JOURNÉE EN COURS (décision 29/08) : un RDV passé resté Open — raté,
        # non honoré — se replanifie en ligne ; la NOUVELLE date reste ≥ demain.
        "modifiable": l.status == "Open" and bool(l.starts_on)
                      and not _rdv_verrouille(l.starts_on),
    } for l in lignes]


def _livraison_a_reserver(c):
    """Livraison réservable en ligne sur cette commande : autorisée par le magasin, encore sans intervention, et SANS
    installation — une commande avec installation (ligne M-I-…) se livre avec l'installation : proposer aussi
    « Livraison » piégeait le client (livraison prise, l'installation ne se réserve plus en ligne), vu le 03/12/2026
    sur une commande du site."""
    return bool(c.sans_tache and c.livraison_equipe and not c.get("avec_installation"))


def _norm_lieu(texte):
    """« Sfax » / « SFAX » / « Sfàx » → « sfax » : comparer une ville d'adresse à celle de la commande."""
    import unicodedata

    t = unicodedata.normalize("NFKD", " ".join((texte or "").split()).casefold())
    return "".join(c for c in t if not unicodedata.combining(c))


def _a_deplacement(commande):
    """La commande porte-t-elle les km aller-retour d'une installation hors zone (ligne de km posée par le calcul
    d'installation : panier du site ou commande ERPNext) ?"""
    from customization_app.frais_livraison import regles as regles_livraison
    from customization_app.installation_commande import CHAMP_LIGNE

    if not commande or not frappe.db.has_column("Sales Order Item", CHAMP_LIGNE):
        return False
    return bool(frappe.db.exists("Sales Order Item", {"parent": commande, "parenttype": "Sales Order",
                                                      "item_code": regles_livraison()["article_km"], CHAMP_LIGNE: 1}))


def _commandes_deplacement(client, commande=None):
    """Les commandes du client encore SANS intervention dont le déplacement hors zone est payé (sa décision du
    03/12/2026 nuit : ce client-là choisit sa date en ligne) → [{commande, adresses, lieux}] ; `lieux` = (gouvernorat,
    ville) normalisés des adresses de la commande."""
    out = []
    for so in frappe.db.sql(
            """SELECT so.name, so.shipping_address_name, so.customer_address FROM `tabSales Order` so
               WHERE so.customer = %(c)s AND so.docstatus < 2 AND so.status != 'Closed' {filtre}
                 AND NOT EXISTS (SELECT 1 FROM `tabTache de travail` t
                                 WHERE t.commande_client = so.name AND t.status != 'Cancelled')
               ORDER BY so.transaction_date DESC LIMIT 10""".format(
                filtre="AND so.name = %(cmd)s" if commande else ""),
            {"c": client, "cmd": commande}, as_dict=True):
        if not _a_deplacement(so.name):
            continue
        adresses = [a for a in (so.shipping_address_name, so.customer_address) if a]
        lieux = set()
        for a in adresses:
            v = frappe.db.get_value("Address", a, ["custom_state_s", "state", "custom_villes_s", "city"], as_dict=True)
            if v:
                lieux.add((_norm_lieu(v.custom_state_s or v.state), _norm_lieu(v.custom_villes_s or v.city)))
        out.append({"commande": so.name, "adresses": set(adresses), "lieux": lieux})
    return out


def _deplacement_pour(adresse, gouvernorat, ville, commandes):
    """La commande (déplacement payé) qui ouvre la réservation en ligne à cette adresse hors secteur : la même
    adresse que la commande, ou la même ville du même gouvernorat (les km payés valent pour cette ville). Ou None."""
    lieu = (_norm_lieu(gouvernorat), _norm_lieu(ville))
    return next((c["commande"] for c in commandes if adresse in c["adresses"] or lieu in c["lieux"]), None)


def _hors_secteur(secteur, contexte):
    from customization_app import portail_rdv_planning as planning

    return not contexte and (not secteur or secteur == planning.HORS_SECTEUR)


def _adresses_du_client(client, commande=None):
    """Les adresses du client (Dynamic Link), prêtes pour l'écran. `commande` (séance du lien du site) : seul le
    déplacement payé de CETTE commande ouvre la réservation hors zone."""
    # a.* : la position exacte se juge sur les champs de géocodage (geocodage_adresses), pas sur une liste figée ici.
    lignes = frappe.db.sql(
        """SELECT a.*
           FROM tabAddress a
           JOIN `tabDynamic Link` dl ON dl.parent = a.name
                AND dl.parenttype = 'Address'
           WHERE dl.link_doctype = 'Customer' AND dl.link_name = %(c)s
             AND COALESCE(a.disabled, 0) = 0
           ORDER BY a.modified DESC""", {"c": client}, as_dict=True)
    # UN SEUL rendez-vous en cours PAR TYPE, PAR CLIENT ET PAR ADRESSE
    # (décision 28/08) : une Installation prévue n'empêche pas un Entretien au
    # même endroit — seul un second RDV du MÊME type est refusé, il se déplace.
    # -> {adresse: {type: {tache, date}}}
    en_cours = {}
    for t in frappe.db.sql(
            """SELECT name, select_address, starts_on, custom_type_dintervention
               FROM `tabTache de travail`
               WHERE custom_client = %(c)s AND status = 'Open'
                 AND starts_on >= NOW() AND select_address IS NOT NULL
               ORDER BY starts_on""", {"c": client}, as_dict=True):
        en_cours.setdefault(t.select_address, {}).setdefault(
            t.custom_type_dintervention,
            {"tache": t.name, "date": str(t.starts_on)[:16],
             "type": t.custom_type_dintervention})
    # Zone partenaire (Sousse, Monastir, Mahdia…) : l'adresse est « Hors Secteur » pour l'équipe de Tunis mais
    # RÉSERVABLE — l'écran grisait les types avant même d'interroger `disponibilites` (constaté le 03/10/2026).
    from customization_app import portail_rdv_planning as planning
    config = _config()
    deplacements = _commandes_deplacement(client, commande)

    def deplacement(l):
        # Hors secteur et hors partenaire, mais une commande au déplacement payé pour cette ville : l'INSTALLATION de
        # cette commande se réserve en ligne (une journée du technicien). Les autres types restent fermés.
        if not deplacements or not _hors_secteur(l.custom_secteur, planning.contexte_partenaire(
                config, l.custom_state_s or l.state)):
            return False
        return bool(_deplacement_pour(l.name, l.custom_state_s or l.state, l.custom_villes_s or l.city, deplacements))

    from customization_app import tournee_optimisation as tournee
    centres = tournee._centres_secteurs() if lignes else {}   # une fois pour toutes les adresses (≈ 30 ms)

    return [{
        "adresse": l.name,
        "ligne": l.address_line1 or "",
        "gouvernorat": l.custom_state_s or l.state or "",
        "ville": l.custom_villes_s or l.city or "",
        "code_postal": l.pincode or "",
        "secteur": l.custom_secteur or "",
        "partenaire": bool(planning.contexte_partenaire(config, l.custom_state_s or l.state)),
        "lien_maps": l.custom_lien_google_map or "",
        "position_exacte": _position_exacte(l, centres=centres),
        "rdv_en_cours": en_cours.get(l.name) or {},
        "deplacement": deplacement(l),
    } for l in lignes]


# ------------------------------------------------------------------ position exacte de l'adresse (12/12/2026)
#
# Le client choisit une adresse sans position exacte : l'écran lui demande, SANS BLOQUER la réservation, le lien
# Google Maps de chez lui (ou sa position GPS s'il y est). Une adresse déjà exacte n'affiche RIEN.
#
# MÊME DÉFINITION QUE LA COLLECTE J−2 DE CODEX (collecte_position._lieu / _estimation), demandée par Wassim le 12/12 :
#   - exacte : geocodage_adresses.position_memorisee, ou validée par un employé ;
#   - sinon, le point que les TOURNÉES donneraient à une intervention à cette adresse (tournee_optimisation.
#     coordonnees_tache, sans réseau) : absent → « manquante », source approximative (tournee.position_estimee :
#     secteur, grossière, texte estimé, Google Maps estimé) → « approximative ». Dans les deux cas on demande.
# Seule différence voulue : un lien court enregistré (maps.app.goo.gl), illisible sans réseau, est relu EN LIGNE quand
# le client choisit l'adresse — les tournées, elles, le lisent en ligne au calcul : un lien précis n'est pas redemandé.
# L'ENREGISTREMENT suit collecte_position.confirmer : même contrôle du point, même écriture, même refus d'écrire
# quand le secteur n'a pas de centre connu (ou « Hors Secteur ») ou que le point en est à plus de 30 km.

PRECISION_GPS_MAX = 150         # m, comme collecte_position.PRECISION_MAX
MOTIF_TEXTE_MODIFIE = "Adresse modifiée : position à vérifier."   # geocodage_adresses.adresse_modifiee
POSITIONS_MAX = 10              # envois de position par client et par heure
LECTURES_MAX = 30               # relectures d'un lien enregistré par client, sur 10 min


def _point_du_lien(lien, reseau):
    """Le lien Google Maps lu comme les tournées le lisent (geocodage_liens.resoudre_lien) → (point, détail) ;
    point None si le lien ne désigne pas un lieu précis (recherche de texte, position réseau du téléphone, illisible)."""
    from customization_app import tournee_optimisation as tournee
    from customization_app.geocodage_liens import resoudre_lien

    detail = resoudre_lien(lien, reseau=reseau) or {}
    p = detail.get("point")
    return (tuple(p) if p and not tournee.position_grossiere(p) else None), detail


def _source_tournee(a, centres):
    """La source du point qu'une intervention à cette adresse recevrait dans les tournées, ou None s'il n'y en a pas —
    exactement collecte_position._estimation, sur une tâche sans lien propre, sans réseau (donc sans écriture)."""
    from customization_app import tournee_optimisation as tournee

    t = frappe._dict(select_address=a.get("name"), google_map=None, secteur=a.get("custom_secteur"))
    precedent = frappe.flags.get("tournee_sans_reseau")
    frappe.flags.tournee_sans_reseau = True
    try:
        pos = tournee.coordonnees_tache(t, centres)
    finally:
        frappe.flags.tournee_sans_reseau = precedent
    return pos[2] if pos else None


def _position_exacte(a, reseau=False, centres=None):
    """True : les tournées ont le point exact, pas de message. False : manquante ou approximative, on la demande.
    None : approximative, mais un lien court enregistré reste à lire en ligne — l'écran le fait relire quand le client
    choisit l'adresse (`etat_position_adresse`), pas à l'ouverture : la connexion reste rapide."""
    from customization_app import geocodage_adresses as geo
    from customization_app import tournee_optimisation as tournee
    from customization_app.geocodage_liens import lien_google

    try:
        if geo.position_memorisee(a) or a.get("custom_geocode_valide_par"):
            return True
        source = _source_tournee(a, centres if centres is not None else tournee._centres_secteurs())
        if source and not tournee.position_estimee(source):
            return True
        lien = (a.get("custom_lien_google_map") or "").strip()
        # Texte de l'adresse changé APRÈS le lien : les tournées ne lui font plus confiance, nous non plus.
        if not lien or not lien_google(lien) or a.get("custom_geocode_motif") == MOTIF_TEXTE_MODIFIE:
            return False
        point, detail = _point_du_lien(lien, reseau)
        if point:
            return True
        return False if (reseau or detail.get("point")) else None
    except Exception:
        # Jamais de message au client à cause d'une erreur chez nous.
        frappe.log_error(title="Portail RDV : position exacte de l'adresse %s" % a.get("name"))
        return True


def _adresse_pour_position(jeton, adresse):
    session = _session(jeton, adresse=adresse)
    doc = _adresse_du_client(session["client"], adresse)
    return session, doc


@frappe.whitelist(allow_guest=True, methods=["POST"])
def etat_position_adresse(jeton, adresse):
    """L'écran demande, quand le client choisit l'adresse, si son lien Google enregistré désigne un lieu précis
    (lecture en ligne, mise en cache 24 h par geocodage_liens). → {"position_exacte": bool}"""
    session, doc = _adresse_pour_position(jeton, adresse)
    if _compteur_depasse("rdv_position_lecture:%s" % session["client"], LECTURES_MAX, 600):
        return {"position_exacte": True}   # trop de relectures : on se tait plutôt que d'insister
    return {"position_exacte": _position_exacte(doc, reseau=True) is not False}


def _lien_du_point(p):
    """Le lien enregistré pour un point en coordonnées — celui de collecte_position.confirmer."""
    return "https://maps.google.com/?q=%.7f,%.7f" % p


def _point_envoye(lien, latitude, longitude, precision):
    """(point, lien à enregistrer, détail du lien) ou frappe.throw avec la consigne à suivre. Mêmes contrôles que
    collecte_position._point : GPS à 150 m au plus, point en Tunisie, pas une position réseau du téléphone."""
    from customization_app import geocodage_adresses as geo
    from customization_app import tournee_optimisation as tournee
    from customization_app.geocodage_liens import lien_google

    lien = (lien or "").strip()
    if lien:
        if len(lien) > 2000 or not lien_google(lien) or "/maps/dir" in lien:
            frappe.throw(_("Collez le lien de partage de Google Maps (il commence par https://maps.app.goo.gl/…)."))
        point, detail = _point_du_lien(lien, reseau=True)
        if not point:
            frappe.throw(_("Ce lien ne montre pas un lieu précis. Dans Google Maps, appuyez longuement sur votre "
                           "maison pour poser le repère rouge, puis Partager → Copier le lien."))
        point = tuple(round(x, 7) for x in point)
        if (detail.get("choix") or {}).get("service") == "google":
            # Lieu Google lu par l'API : ses coordonnées ne se gardent que 30 jours, le lien d'origine reste pour être
            # relu ensuite (comme geocodage_adresses.enregistrer_gps).
            return point, lien, detail
        return point, _lien_du_point(point), detail
    try:
        marge = float(precision)
    except (TypeError, ValueError):
        marge = None
    if not marge or not 0 < marge <= PRECISION_GPS_MAX:
        frappe.throw(_("Votre téléphone ne donne pas une position assez précise (activez la localisation, ou "
                       "envoyez plutôt le lien Google Maps)."))
    p = geo.position(latitude, longitude)
    if not p or tournee.position_grossiere(p):
        frappe.throw(_("Position GPS illisible — envoyez plutôt le lien Google Maps."))
    p = tuple(round(x, 7) for x in p)
    return p, _lien_du_point(p), {}


def _motif_a_verifier(point, secteur, centres):
    """Le refus d'écrire de collecte_position.confirmer, mot pour mot : sans centre de secteur connu (ou Hors Secteur),
    ou à plus de 30 km de ce centre, le point attend un contrôle humain."""
    from customization_app import tournee_optimisation as tournee

    if not centres.get(secteur) or secteur == "Hors Secteur":
        return "Secteur sans centre connu. Vérifier avant de modifier l’adresse."
    if not tournee.plausible(point, secteur, centres):
        return "Point éloigné du secteur. Vérifier avant de modifier l’adresse."
    return ""


@frappe.whitelist(allow_guest=True, methods=["POST"])
def envoyer_position_adresse(jeton, adresse, lien=None, latitude=None, longitude=None, precision=None):
    """Le client donne la position exacte de son adresse : un lien Google Maps, ou sa position GPS sur place.

    Enregistrée comme la page /position (collecte_position.confirmer) : position « Validée » de l'adresse, que les
    tournées utilisent, et le lien des interventions à venir à cette adresse s'il était vide ou l'ancien lien. Un point
    à vérifier (secteur sans centre, point à plus de 30 km) n'écrase rien : il part en commentaire sur l'adresse, pour
    l'équipe. Jamais bloquant pour la réservation."""
    from customization_app import geocodage_adresses as geo
    from customization_app import tournee_optimisation as tournee

    session, doc = _adresse_pour_position(jeton, adresse)
    if _compteur_depasse("rdv_position:%s" % session["client"], POSITIONS_MAX, 3600):
        frappe.throw(_("Trop d'envois — réessayez dans une heure, ou appelez-nous."))
    point, nouveau_lien, detail = _point_envoye(lien, latitude, longitude, precision)
    methode = "lien" if (lien or "").strip() else "gps"

    a = frappe.get_doc("Address", doc.name, for_update=True)
    centres = tournee._centres_secteurs()
    if _position_exacte(a, centres=centres) is True:
        return {"ok": True, "deja": True, "position_exacte": True, "lien_maps": a.get("custom_lien_google_map") or ""}

    motif = _motif_a_verifier(point, a.get("custom_secteur"), centres)
    if motif:
        a.add_comment("Comment", _("Position envoyée par le client depuis l'app de rendez-vous ({0}) : {1} — {2}").format(
            "lien Google Maps" if methode == "lien" else "GPS sur place", _lien_du_point(point), motif))
        frappe.db.commit()
        return {"ok": True, "a_verifier": True, "position_exacte": False}

    ancien_lien = (a.get("custom_lien_google_map") or "").strip()
    a.custom_lien_google_map = nouveau_lien
    valeurs = dict(custom_lien_google_map=nouveau_lien, custom_latitude=point[0], custom_longitude=point[1],
                   custom_geocode_statut="Validée", custom_geocode_source="position validée",
                   custom_geocode_motif=("Point donné par le client dans l'app de rendez-vous (lien Google Maps)."
                                         if methode == "lien" else
                                         "Point donné par le client dans l'app de rendez-vous (GPS sur place)."),
                   custom_geocode_signature=geo.signature(a), custom_geocode_expire_le=None,
                   custom_geocode_valide_par=None)
    choix = detail.get("choix") or {}
    if choix.get("service") == "google":
        # geocodage_adresses.purger_expirees efface ces coordonnées après 30 jours ; le lien reste et se relit.
        valeurs.update(custom_geocode_source="lien google lieu confirmé",
                       custom_geocode_expire_le=add_days(get_datetime(choix.get("obtenu_le")), 30))
    frappe.db.set_value("Address", a.name, valeurs)

    # Les interventions à venir à cette adresse : leur lien suit s'il était vide ou l'ancien lien de l'adresse (un lien
    # posé à la main sur la tâche reste). set_value met `modified` à jour : une tournée calculée avant est périmée,
    # comme après collecte_position.confirmer.
    for t in frappe.get_all(DOCTYPE_TACHE, filters={"select_address": a.name, "status": "Open",
                                                    "starts_on": [">=", frappe.utils.now_datetime()]},
                            fields=["name", "google_map"], limit_page_length=0):
        if not (t.google_map or "").strip() or (t.google_map or "").strip() == ancien_lien:
            frappe.db.set_value(DOCTYPE_TACHE, t.name, "google_map", nouveau_lien)
    frappe.db.commit()
    # Seulement CETTE adresse : une séance ouverte par le lien du site ne voit pas les autres adresses du compte.
    return {"ok": True, "position_exacte": True, "lien_maps": nouveau_lien}


def _gouvernorat_adresse(adresse):
    """Le gouvernorat d'une adresse, custom_state_s OU state — la moitié des
    adresses Sousse/Monastir n'ont QUE state : sans ce repli, le déplacement
    d'un RDV en zone partenaire se déclarait « hors secteur »."""
    if not adresse:
        return None
    v = frappe.db.get_value("Address", adresse, ["custom_state_s", "state"],
                            as_dict=True)
    return (v.custom_state_s or v.state) if v else None


def _adresse_du_client(client, adresse):
    """L'adresse N'EST au client que si un Dynamic Link le dit — sinon refus."""
    if not adresse or not frappe.db.exists(
            "Dynamic Link", {"parent": adresse, "parenttype": "Address",
                             "link_doctype": "Customer", "link_name": client}):
        frappe.throw(_("Choisissez une de vos adresses."))
    return frappe.get_doc("Address", adresse)


@contextmanager
def _verrou_placement():
    """Sérialise les placements du portail — le calcul du créneau et l'écriture
    de la tâche doivent être indivisibles quand plusieurs clients réservent en
    même temps. Court (quelques ms) : un seul verrou pour tout le portail
    suffit, et évite d'avoir à raisonner sur des verrous par jour ou par
    employé (le remplaçant peut changer en cours de calcul).

    ⚠️ ET UNE VUE FRAÎCHE DE LA BASE. MariaDB lit en REPEATABLE READ : la
    transaction a figé son instantané AU PREMIER SELECT, donc AVANT le verrou.
    Sans ce commit, celui qui entre en second calcule sans voir le rendez-vous
    que le premier vient de confirmer — et les deux tombent sur la même minute
    chez le même technicien (constaté en test de concurrence, 28/08).
    """
    from frappe.utils.synchronization import filelock

    with filelock("portail_rdv_placement", timeout=20):
        frappe.db.commit()
        yield


def _envoyer_sms(numero, texte):
    """SMS de service du portail (confirmation, déplacement, annulation).

    ⛔ GARDE-FOU DEV — même règle que sms_commandes._executer : la base dev
    porte les VRAIS numéros des clients et la VRAIE passerelle ; sans cette
    garde, un test de réservation en dev envoie un vrai SMS de confirmation
    (constaté le 29/08/2026). En developer_mode on SIMULE, sauf
    `sms_groupe_reel_en_dev` posé dans site_config.json.
    """
    # Une séance ouverte par le magasin (portail_rdv_agent) peut porter un
    # client SANS téléphone : il ne reçoit alors pas de SMS, et c'est tout —
    # la passerelle, elle, refuserait un destinataire vide.
    if not numero:
        return
    if cint(frappe.conf.get("developer_mode")) \
            and not cint(frappe.conf.get("sms_groupe_reel_en_dev")):
        _journal_otp(numero, "SIMULÉ (dev) — %s" % texte[:100])
        return
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import (
        _send_sms_with_fallback,
    )
    _send_sms_with_fallback([numero], texte)


def _envoyer_email(client, sujet, corps_html):
    """Le même message que le SMS, en e-mail — quand le client a une adresse.

    POURQUOI LES DEUX. Le SMS est court et se perd dans un fil ; l'e-mail garde
    le détail et se retrouve. Depuis que l'inscription exige une adresse
    (30/08), la plupart des clients en ont une : ne pas s'en servir pour une
    confirmation de rendez-vous serait un oubli.

    ⛔ MÊME GARDE-FOU DEV QUE LE SMS : la base dev porte les VRAIES adresses des
    clients et la VRAIE configuration SMTP.
    """
    try:
        from customization_app.Maintenance.relance_maintenance_sms import emails_du_client

        adresses = emails_du_client(client)
        if not adresses:
            return
        if cint(frappe.conf.get("developer_mode")) \
                and not cint(frappe.conf.get("sms_groupe_reel_en_dev")):
            _journal_otp(", ".join(adresses), "E-MAIL SIMULÉ (dev) — %s" % sujet[:80])
            return
        frappe.sendmail(recipients=adresses, subject=sujet, message=corps_html,
                        now=False, reference_doctype="Customer", reference_name=client)
    except Exception:
        # Un e-mail de confirmation qui échoue ne doit JAMAIS faire échouer la
        # réservation : le rendez-vous est déjà au calendrier.
        frappe.log_error(frappe.get_traceback(), "portail_rdv e-mail confirmation")


def _prevenir(session, sms, sujet, corps_html):
    """Confirme au client par SMS ET par e-mail — jamais au détriment de l'acte. -> le SMS est-il parti sans erreur ?"""
    envoye = False
    try:
        _envoyer_sms(session.get("telephone"), sms)
        envoye = bool(session.get("telephone"))
    except Exception:
        frappe.log_error(frappe.get_traceback(), "portail_rdv SMS")
    _envoyer_email(session.get("client"), sujet, corps_html)
    return envoye


# ── Position demandée dans le SMS de confirmation, quand le MAGASIN réserve (12/12/2026) ─────────────────────────────
# Demande de Wassim : un employé prend le rendez-vous au téléphone, l'adresse n'a pas de position Google Maps exacte →
# l'app le lui dit, et le SMS de confirmation porte le lien personnel /position de la collecte J−2 (collecte_position).
# Le client qui réserve lui-même a déjà le bandeau sous l'adresse : rien de plus pour lui.
# Mêmes mots que la page /position (« Où se trouve l’entrée ? ») et que l’employé au téléphone.
# Sur sa propre ligne (Wassim, 12/12) : le saut de ligne est un caractère GSM, il compte pour 1 comme une espace.
TEXTE_LIEN_POSITION = "\nPour que le technicien vous trouve du premier coup, indiquez l'entrée de chez vous ici : %s"


def _heure_courte(heure):
    """« 13:00:00 » → « 13h », « 13:30:00 » → « 13h30 » : l'heure telle qu'on la dit au client."""
    h, m = int(str(heure)[:2]), int(str(heure)[3:5])
    return "%dh%s" % (h, "%02d" % m if m else "")


def demi_journee_annoncee(demi_journee, hors_zone=False):
    """Ce que le CLIENT lit de sa demi-journée : « matin 10h-13h », « après-midi 13h-18h » (Wassim, 12/12/2026 :
    « on montre le message pour les plages de rendez-vous »). Les heures sont celles des boutons de l'app
    (Config Portail RDV, fenetres()) : une seule source, le client attend dans la plage qu'il a choisie et l'heure
    exacte vient la veille. Hors zone : la journée du technicien, sans plage. Les commentaires internes gardent
    « (matin) » / « (après-midi) » : le tableau des RDV et l'assistant les lisent."""
    from customization_app import portail_rdv_planning as planning
    if hors_zone:
        return _("journée réservée")
    cle = "matin" if demi_journee == "matin" else "apres_midi"
    debut, fin = planning.fenetres()[cle]
    return "%s %s-%s" % (_("matin") if cle == "matin" else _("après-midi"), _heure_courte(debut), _heure_courte(fin))


def _position_par_sms(client, telephone):
    """Le lien partira-t-il avec la confirmation ? (collecte active, un seul mobile au dossier = celui de la séance)"""
    try:
        from customization_app import collecte_position as collecte
        return collecte.lien_par_sms_possible(client, _normaliser(telephone))
    except Exception:
        frappe.log_error(frappe.get_traceback(), "portail_rdv lien position")
        return False


def _lien_position_confirmation(session, tache):
    """-> (demande, url) quand le magasin réserve pour une adresse sans position exacte ; None sinon. Jamais bloquant."""
    if not session.get("agent"):
        return None
    try:
        from customization_app import collecte_position as collecte
        lien = collecte.preparer_avec_confirmation(tache, _normaliser(session.get("telephone")))
        frappe.db.commit()          # la demande existe AVANT le SMS : jamais de lien envoyé sans sa demande
        return lien
    except Exception:
        frappe.db.rollback()
        frappe.log_error(frappe.get_traceback(), "portail_rdv lien position")
        return None


def _lien_position_envoye(lien, envoye):
    if not lien:
        return
    try:
        from customization_app import collecte_position as collecte
        collecte.confirmation_envoyee(lien[0], envoye)
        frappe.db.commit()
    except Exception:
        frappe.log_error(frappe.get_traceback(), "portail_rdv lien position")


def _corps_email(titre, lignes):
    """Un e-mail de service sobre : un titre, des lignes, la signature."""
    corps = "<p style='font-size:15px'><b>%s</b></p>" % frappe.utils.escape_html(titre)
    corps += "".join("<p style='margin:4px 0'>%s</p>" % l for l in lignes)
    corps += ("<p style='margin-top:16px;font-size:12px;color:#64748b'>"
              "Aqua World &amp; Servicing — ce message vous est envoyé "
              "automatiquement après votre rendez-vous en ligne.</p>")
    return corps


def _journal_otp(numero, evenement):
    """Trace consultable par le support (Error Log, titre « RDV OTP ») : quand
    un client dit « je ne reçois pas le code », on doit pouvoir répondre —
    numéro inconnu ? passerelle en erreur ? limite atteinte ? Le titre reste
    COURT et FIXE : log_error prend le TITRE en premier, et un titre de plus
    de 140 caractères le fait échouer lui-même (piège connu)."""
    try:
        frappe.log_error(title="RDV OTP", message="%s — %s" % (numero, evenement))
    except Exception:
        pass


def _texte_otp(code):
    """Le SMS du code — avec la ligne que le NAVIGATEUR sait lire tout seul.

    Chrome sur Android remplit le champ sans que le client ait à recopier quoi
    que ce soit (API WebOTP), à UNE condition de forme : la dernière ligne du
    SMS doit être « @domaine #code », et le domaine doit être EXACTEMENT celui
    de la page ouverte. D'où la lecture de l'URL du site plutôt qu'un domaine
    écrit en dur : le jour où le portail déménage, un domaine figé ferait
    échouer le remplissage en silence — le client ne verrait rien d'anormal,
    il taperait son code, et personne ne saurait que la fonction est morte.

    Le reste du monde (iPhone notamment) ignore cette ligne et lit le code par
    heuristique, grâce au mot « Code » en tête et à `autocomplete=one-time-code`
    sur le champ.

    ⚠️ LONGUEUR. 84 caractères, tout en alphabet GSM : le SMS reste UN seul
    segment (160). Allonger ce texte le ferait facturer double.
    """
    from urllib.parse import urlparse

    texte = "Code Aqua World : %s (valable 5 minutes)." % code
    hote = (urlparse(frappe.utils.get_url() or "").hostname or "").strip()
    return ("%s\n@%s #%s" % (texte, hote, code)) if hote else texte


def _envoyer_otp_sms(numero, texte):
    """Envoi de l'OTP en direct sur la passerelle, avec VÉRIFICATION.

    La chaîne habituelle (_send_sms_with_fallback) ne remonte JAMAIS un échec :
    son repli avale les erreurs HTTP et ne lit pas le corps de la réponse — or
    la passerelle répond 200 même quand elle refuse (crédit épuisé, numéro
    rejeté). Pour l'OTP c'est inacceptable : le client verrait « code envoyé »
    et attendrait un SMS perdu. Ici : appel direct, réponse JSON exigée, corps
    journalisé, et EXCEPTION dès que la réponse sent l'erreur — l'écran dit
    alors « réessayez » au lieu de mentir.
    """
    if cint(frappe.conf.get("developer_mode")) \
            and not cint(frappe.conf.get("sms_groupe_reel_en_dev")):
        _journal_otp(numero, "SIMULÉ (dev) — OTP non envoyé")
        return

    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import (
        envoyer_sms_verifie,
    )
    try:
        # 2 tentatives seulement : le client attend derrière la requête HTTP —
        # au-delà, mieux vaut lui dire « réessayez » que le faire patienter.
        corps = envoyer_sms_verifie(numero, texte, tentatives=2)
        _journal_otp(numero, "passerelle → %s" % corps)
    except Exception as e:
        _journal_otp(numero, "ÉCHEC passerelle → %s" % str(e)[:200])
        raise


# Prix main d'œuvre affichés au choix du type : l'osmoseur DOMESTIQUE en
# principal (le cas courant), la liste complète dépliable. Préfixes des codes
# articles du groupe Main d'œuvre.
ARTICLES_MO = {
    "Entretien": {"principal": "M-E-OD", "prefixe": "M-E-"},
    "Réparation": {"principal": "M-R-OD", "prefixe": "M-R-"},
    "Installation": {"principal": "M-I-OD", "prefixe": "M-I-"},
}
LISTE_PRIX = "Vente standard"


def _tarifs():
    """Les prix de main d'œuvre par appareil, tirés des « Règles d'installation » (les mêmes que la page « Zones et
    tarifs » du site, 03/12/2026) : « à partir de » = le plus bas de la liste. Sans réglage : l'ancienne liste brute."""
    from customization_app import installation_commande as IC

    regles = IC.tarifs_par_service(LISTE_PRIX)
    if regles:
        return {t: {"principal": min((l["min"] for l in lignes), default=None),
                    "liste": [{k: v for k, v in l.items() if k != "min"} for l in lignes]}
                for t, lignes in regles.items()}
    lignes = frappe.db.sql(
        """SELECT i.name, i.item_name, ip.price_list_rate
           FROM tabItem i
           JOIN `tabItem Price` ip ON ip.item_code = i.name
                AND ip.price_list = %(pl)s AND ip.selling = 1
           WHERE i.disabled = 0 AND (i.name LIKE 'M-E-%%'
                 OR i.name LIKE 'M-R-%%' OR i.name LIKE 'M-I-%%')""",
        {"pl": LISTE_PRIX}, as_dict=True)
    par_code = {l.name: l for l in lignes}
    out = {}
    for type_i, cfg in ARTICLES_MO.items():
        principal = par_code.get(cfg["principal"])
        out[type_i] = {
            "principal": frappe.utils.flt(principal.price_list_rate, 3) if principal else None,
            "liste": sorted(
                [{"nom": l.item_name, "prix": frappe.utils.flt(l.price_list_rate, 3)}
                 for l in lignes if l.name.startswith(cfg["prefixe"])],
                key=lambda x: x["prix"]),
        }
    return out


# ------------------------------------------------------------------ endpoints


@frappe.whitelist(allow_guest=True, methods=["POST"])
def envoyer_otp(telephone):
    """Étape 1 : le numéro. Réponse IDENTIQUE que le numéro soit client ou non."""
    _config()
    numero = _normaliser(telephone)
    if not numero:
        frappe.throw(_("Numéro invalide — 8 chiffres, ex. 98 000 000."))

    # MODE TEST — dev uniquement, DOUBLE verrou : la case de la config ET le
    # developer_mode du site. En production le second manque toujours : le code
    # ne peut pas fuir, même case cochée par erreur.
    mode_test = bool(cint(frappe.db.get_single_value(DOCTYPE_CONFIG, "mode_test"))) \
        and bool(cint(frappe.conf.get("developer_mode")))

    # L'anti-abus ne s'applique pas en mode test : on enchaîne les essais de
    # dev sans SMS — le limiteur n'y protège rien et bloquait les tests.
    ip = getattr(frappe.local, "request_ip", None) or "?"
    if not mode_test and (
            _compteur_depasse("rdv_envois_num:%s" % numero, ENVOIS_MAX, ENVOIS_FENETRE)
            or _compteur_depasse("rdv_envois_ip:%s" % ip, ENVOIS_MAX_IP, ENVOIS_FENETRE)):
        _journal_otp(numero, "limite d'envois atteinte (ip %s)" % ip)
        frappe.throw(_("Trop de demandes — réessayez dans quelques minutes."))

    clients = _clients_du_numero(numero)
    code_test = None
    # Depuis le 29/08 un numéro INCONNU reçoit aussi son code : après l'OTP, le
    # portail lui propose de créer sa fiche client (auto-inscription). L'OTP
    # continue de prouver la possession du numéro avant toute création.
    if not clients:
        _journal_otp(numero, "numéro inconnu — parcours d'auto-inscription")
    code = "%06d" % random.SystemRandom().randint(0, 999999)
    _cache().set_value("rdv_otp:%s" % numero,
                       {"code": code, "clients": clients},
                       expires_in_sec=OTP_TTL)
    _cache().delete_value("rdv_essais:%s" % numero)
    if mode_test:
        code_test = code
    else:
        try:
            _envoyer_otp_sms(numero, _texte_otp(code))
        except Exception:
            frappe.log_error(frappe.get_traceback(), "portail_rdv envoi OTP")
            frappe.throw(_("Envoi du SMS impossible pour le moment — réessayez."))
    reponse = {"message": MESSAGE_GENERIQUE}
    if code_test:
        reponse["code_test"] = code_test
    return reponse


@frappe.whitelist(allow_guest=True, methods=["POST"])
def verifier_otp(telephone, code):
    """Étape 2 : le code. -> jeton de session + ce que le client peut réserver."""
    _config()
    numero = _normaliser(telephone)
    if not numero:
        frappe.throw(_("Numéro invalide."))
    if _compteur_depasse("rdv_essais:%s" % numero, ESSAIS_MAX, OTP_TTL):
        _cache().delete_value("rdv_otp:%s" % numero)
        frappe.throw(_("Trop d'essais — redemandez un code."))

    attendu = _cache().get_value("rdv_otp:%s" % numero)
    if not attendu or str(code or "").strip() != attendu.get("code"):
        frappe.throw(_("Code incorrect ou expiré."))

    _cache().delete_value("rdv_otp:%s" % numero)
    clients = attendu.get("clients") or []
    # Numéro vérifié mais inconnu de la base : parcours d'auto-inscription —
    # un jeton dédié couvre le temps de remplir le formulaire (nom, type,
    # adresse), puis inscrire_client() crée la fiche et ouvre la session.
    if not clients:
        jeton_inscription = frappe.generate_hash(length=32)
        _cache().set_value("rdv_inscription:%s" % jeton_inscription,
                           {"telephone": numero}, expires_in_sec=INSCRIPTION_TTL)
        return {"inscription": 1, "jeton_inscription": jeton_inscription}
    # UN téléphone peut porter PLUSIEURS fiches client (famille, entreprise —
    # demande 29/08) : le code prouve la possession du numéro, l'écran fait
    # ensuite choisir la fiche. Un seul compte -> session directe, comme avant.
    if len(clients) > 1:
        jeton_choix = frappe.generate_hash(length=32)
        _cache().set_value("rdv_choix:%s" % jeton_choix,
                           {"clients": clients, "telephone": numero},
                           expires_in_sec=OTP_TTL)
        return {"choix": clients, "jeton_choix": jeton_choix}
    return _ouvrir_session(numero, clients[0])


@frappe.whitelist(allow_guest=True, methods=["POST"])
def choisir_client(jeton_choix, client):
    """Étape 2 bis : le numéro porte plusieurs fiches — le client choisit la
    sienne. Seuls les comptes attachés au numéro VÉRIFIÉ sont acceptés."""
    _config()
    donnees = _cache().get_value("rdv_choix:%s" % (jeton_choix or ""))
    if not donnees:
        frappe.throw(_("Session expirée — recommencez avec votre numéro."),
                     frappe.AuthenticationError)
    entree = next((c for c in donnees["clients"] if c["client"] == client), None)
    if not entree:
        frappe.throw(_("Choisissez un des comptes proposés."))
    _cache().delete_value("rdv_choix:%s" % jeton_choix)
    return _ouvrir_session(donnees["telephone"], entree)


def _bon_du_client(client, magasin=False):
    from customization_app import bons_reduction

    return bons_reduction.bon_du_portail(client, magasin=magasin)


def _ouvrir_session(numero, entree, agent=None, origine=None, commande_seule=None, adresses_seules=None):
    """Ouvre la session du portail pour UNE fiche client et rend tout ce que
    l'écran doit savoir (types, commandes, adresses, historique, tarifs).

    `agent` : nom de l'employé du magasin qui réserve À LA PLACE du client
    (portail_rdv_agent). Il ne change AUCUNE règle — il est seulement inscrit
    sur la tâche, pour qu'on sache six mois plus tard que ce rendez-vous a été
    pris au téléphone et par qui.
    """
    jeton = frappe.generate_hash(length=32)
    _cache().set_value("rdv_session:%s" % jeton,
                       {"client": entree["client"], "nom": entree["nom"],
                        "telephone": numero, "agent": agent,
                        # d'où le magasin a lancé l'app (liste d'appels, rattrapage) :
                        # à la réservation, cette origine est mise à jour (`_lier_origine`)
                        "origine": origine or None,
                        # Lien du site (sans code SMS) : la séance ne voit que cette commande (_verifier_portee).
                        "commande_seule": commande_seule or None,
                        "adresses_seules": list(adresses_seules or [])},
                       expires_in_sec=SESSION_TTL)
    if commande_seule:
        return _seance_commande(jeton, entree, commande_seule, adresses_seules or [])

    commandes = _commandes_du_client(entree["client"])
    return {
        "jeton": jeton,
        "nom": entree["nom"],
        # L'installation s'offre dès qu'une commande est encore sans tâche ; la
        # livraison exige EN PLUS l'autorisation posée sur cette commande.
        "types": list(TYPES_TOUT_CLIENT)
                 + ([TYPE_AVEC_COMMANDE]
                    if any(c.sans_tache for c in commandes) else [])
                 + ([TYPE_LIVRAISON]
                    if any(_livraison_a_reserver(c) for c in commandes)
                    else []),
        "commandes": commandes,
        "adresses": _adresses_du_client(entree["client"]),
        "rendez_vous": _rendez_vous_du_client(entree["client"]),
        "tarifs": _tarifs(),
        # 🎁 Son bon de réduction en cours (06/12/2026) : rappelé sous le « Bonjour », au client comme au magasin.
        "bon": _bon_du_client(entree["client"], bool(agent)),
        # Magasin : une adresse sans position exacte recevra-t-elle le lien /position avec la confirmation ?
        "position_par_sms": bool(agent) and _position_par_sms(entree["client"], numero),
        # Bulle d'aide : proposée seulement si le magasin l'a activée.
        "assistant": bool(cint((frappe.db.get_singles_dict(DOCTYPE_CONFIG)
                                or {}).get("assistant_actif"))),
        "ouvertures": _ouvertures_par_type(_config()),
        "date_min": str(add_days(getdate(nowdate()), 1)),
        "date_max": str(add_days(getdate(nowdate()), HORIZON_JOURS)),
    }


def _seance_commande(jeton, entree, commande, adresses):
    """Ce que l'écran reçoit pour une séance ouverte par le lien du site : la commande, son adresse, son rendez-vous."""
    commandes = [c for c in _commandes_du_client(entree["client"]) if c.name == commande]
    taches = set(frappe.get_all(DOCTYPE_TACHE, filters={"commande_client": commande}, pluck="name"))
    return {
        "jeton": jeton,
        "nom": entree["nom"],
        "commande_lien": commande,
        "types": ([TYPE_AVEC_COMMANDE] if any(c.sans_tache for c in commandes) else [])
                 + ([TYPE_LIVRAISON] if any(_livraison_a_reserver(c) for c in commandes) else []),
        "commandes": commandes,
        "adresses": [a for a in _adresses_du_client(entree["client"], commande) if a["adresse"] in adresses],
        "rendez_vous": [r for r in _rendez_vous_du_client(entree["client"]) if r["tache"] in taches],
        "tarifs": _tarifs(),
        "assistant": False,
        "ouvertures": _ouvertures_par_type(_config()),
        "date_min": str(add_days(getdate(nowdate()), 1)),
        "date_max": str(add_days(getdate(nowdate()), HORIZON_JOURS)),
    }


LIEN_MAX_IP = 30            # ouvertures par le lien du site, par heure et par adresse IP
STATUTS_WC_MORTS = ("cancelled", "failed", "refunded", "trash")


def _commande_du_site(wc, cle):
    """La commande WooCommerce `wc` dont la clé (order_key) est `cle`, lue sur le site (le même que celui qui reçoit
    les règles : frais_livraison._cible). → {"telephone", "serveur"} ; `serveur` = le domaine du site qui a confirmé la
    clé, c'est-à-dire le « WooCommerce Server » de la commande ERPNext. Lève si la clé ne correspond pas. Mémorisé
    une heure."""
    from urllib.parse import urlparse

    import hashlib
    import hmac

    import requests

    from customization_app import frais_livraison as FL

    memo = "rdv_lien_ok:%s:%s" % (wc, hashlib.sha256(cle.encode()).hexdigest()[:24])
    garde = _cache().get_value(memo)
    if garde:
        return garde
    invalide = _("Ce lien n'est pas valable. Identifiez-vous avec le numéro de téléphone de votre commande.")
    base, auth, refus = FL._cible(frappe.get_single(FL.REGLAGE))
    if refus:
        frappe.log_error("Portail RDV : lien du site impossible à vérifier", refus)
        frappe.throw(_("Ouverture directe momentanément indisponible. Identifiez-vous avec le numéro de téléphone de "
                       "votre commande."))
    try:
        rep = requests.get("%s/wp-json/wc/v3/orders/%s" % (base, wc), auth=auth, timeout=15)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Portail RDV : lien du site")
        frappe.throw(_("Le site ne répond pas. Réessayez dans un instant, ou identifiez-vous avec votre numéro."))
    if rep.status_code == 404:
        frappe.throw(invalide)
    if rep.status_code != 200:
        frappe.log_error("Portail RDV : lien du site", "%s %s" % (rep.status_code, rep.text[:300]))
        frappe.throw(_("Le site ne répond pas. Réessayez dans un instant, ou identifiez-vous avec votre numéro."))
    d = rep.json() or {}
    if not hmac.compare_digest(str(d.get("order_key") or ""), cle):
        frappe.throw(invalide)
    if d.get("status") in STATUTS_WC_MORTS:
        frappe.throw(_("Cette commande est annulée."))
    garde = {"telephone": (d.get("billing") or {}).get("phone") or "", "serveur": urlparse(base).netloc}
    _cache().set_value(memo, garde, expires_in_sec=3600)
    return garde


@frappe.whitelist(allow_guest=True, methods=["POST"])
def ouvrir_commande_site(wc, cle, retour=None):
    """Bouton « Choisissez votre jour d'installation » du remerciement du site (sa demande du 03/12/2026 nuit) :
    l'application s'ouvre directement sur CE client et CETTE commande, sans code SMS. La preuve est la clé de la
    commande WooCommerce (dans le lien du remerciement), vérifiée auprès du site. La séance ne voit que cette commande.
    Commande pas encore arrivée dans ERPNext (synchro en cours) → {"attente": True} : l'écran réessaie.
    `retour` : la page du site d'où vient le client (commande, remerciement) → bouton « Revenir à ma commande »,
    seulement si c'est une page https de CE site (_retour_valide)."""
    ip = getattr(frappe.local, "request_ip", None) or "?"
    if _compteur_depasse("rdv_lien_ip:%s" % ip, LIEN_MAX_IP, 3600):
        frappe.throw(_("Trop d'essais. Identifiez-vous avec votre numéro de téléphone."))
    wc, cle = str(cint(wc)), str(cle or "").strip()
    if cint(wc) <= 0 or not re.fullmatch(r"wc_order_[A-Za-z0-9]{4,64}", cle):
        frappe.throw(_("Ce lien n'est pas valable. Identifiez-vous avec le numéro de téléphone de votre commande."))
    garde = _commande_du_site(wc, cle)
    # Le numéro seul ne suffit pas : une copie de la boutique (staging) reprend les numéros de la vraie. La commande
    # doit venir du site qui vient de confirmer la clé (constaté le 03/12/2026 : 8624 = un vrai client sur le dev).
    so = frappe.get_all("Sales Order", filters={"woocommerce_id": wc, "docstatus": ["<", 2],
                                                "woocommerce_server": garde.get("serveur") or "?"},
                        fields=["name", "customer", "customer_name", "shipping_address_name", "customer_address"],
                        order_by="creation desc", limit_page_length=1)
    if not so:
        return {"attente": True}
    so = so[0]
    numero = _normaliser(garde.get("telephone")) or _normaliser(frappe.db.get_value("Customer", so.customer, "mobile_no"))
    res = _ouvrir_session(numero, {"client": so.customer, "nom": so.customer_name or so.customer},
                          commande_seule=so.name,
                          adresses_seules=[a for a in (so.shipping_address_name, so.customer_address) if a])
    res["retour"] = _retour_valide(retour, garde.get("serveur"))
    return res


def _retour_valide(retour, serveur):
    """L'adresse de retour vers le site, ou None : une page https du site qui vient de confirmer la clé (www ou non),
    jamais un autre domaine — le lien est public, il ne doit pas servir à rediriger ailleurs."""
    from urllib.parse import urlparse

    if not retour or not serveur or len(str(retour)) > 500:
        return None
    u = urlparse(str(retour).strip())
    hote = lambda h: (h or "").lower().split(":")[0].removeprefix("www.")  # noqa: E731
    if u.scheme != "https" or not u.hostname or hote(u.hostname) != hote(serveur):
        return None
    return u.geturl()


def _rdv_au_site(session, timeout=8):
    """Séance du lien du site : l'état du rendez-vous part AVANT la réponse (rdv_site.envoyer), pour que la page de la
    commande rouverte par « Revenir à ma commande » le montre déjà ; la tâche de fond du hook le renvoie aussi.
    Une panne du site ne fait jamais échouer la réservation."""
    if not session.get("commande_seule"):
        return
    try:
        from customization_app import rdv_site

        rdv_site.envoyer(session["commande_seule"], timeout=timeout)
    except Exception:
        frappe.log_error("Rendez-vous → site (portail)", frappe.get_traceback())


# ── Options du MAGASIN : technicien imposé, heure imposée (19/11/2026) ─────────────────────────────────────────
#
# Demande : quand c'est un utilisateur qui prend le rendez-vous (« RDV avec l'app »), il doit pouvoir faire ce
# qu'il fait sur une tâche de travail — fixer l'heure promise et/ou le technicien. Ce sont les deux cases que
# l'optimisation des tournées respecte déjà (`custom_tournee_fixe` : l'heure ne bouge pas ; `custom_employe_fixe` :
# le technicien ne change pas). Le client, lui, ne voit jamais ces options et le serveur les refuse hors séance
# ouverte par le magasin : le navigateur ne fait pas foi.
CHAMP_HEURE_FIXE, CHAMP_EMPLOYE_FIXE = "custom_tournee_fixe", "custom_employe_fixe"


def _options_magasin(session, config, contexte, employe=None, heure=None):
    """-> (employe, heure) validés, ou (None, None). Refus si ce n'est pas le magasin qui réserve."""
    from customization_app import portail_rdv_planning as planning

    employe = (employe or "").strip() or None
    heure = (heure or "").strip()[:5] or None
    if not employe and not heure:
        return None, None
    if not session.get("agent") or frappe.session.user in (None, "", "Guest"):
        frappe.throw(_("Le choix du technicien et de l'heure est réservé au magasin."), frappe.PermissionError)
    if employe and employe not in planning.employes_fixables(config, contexte):
        frappe.throw(_("Ce technicien n'est pas dans le réglage des rendez-vous pour cette adresse."))
    if heure and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", heure):
        frappe.throw(_("Heure invalide."))
    return employe, heure


def _employes_fixables(config, contexte, type_intervention=None):
    """[{employe, nom}] — les techniciens que le RÉGLAGE fait sortir (12/12/2026 : « selon le paramétrage, montre que
    les techniciens qui peuvent être sélectionnés »), encore ACTIFS, dans l'ordre du réglage."""
    from customization_app import portail_rdv_planning as planning

    ids = planning.employes_mobilisables(config, contexte, type_intervention)
    if not ids:
        return []
    noms = dict(frappe.get_all("Employee", filters={"name": ["in", ids], "status": "Active"},
                               fields=["name", "employee_name"], as_list=True))
    return [{"employe": e, "nom": noms[e] or e} for e in ids if e in noms]


def _employe_fixe_de(doc):
    """Le technicien d'une tâche marquée « Employé fixe », sinon None : un déplacement le garde."""
    return doc.get("custom_choix_du_staff") if cint(doc.get(CHAMP_EMPLOYE_FIXE)) else None


def _rdv_verrouille(starts_on):
    """Le verrou ne vaut QUE pour la journée en cours (décision 29/08) : un RDV
    d'aujourd'hui dont l'heure est passée ne se touche plus (le technicien est
    peut-être en route), mais un RDV resté Open d'un jour PASSÉ — raté, non
    honoré — redevient modifiable/annulable : le client le replanifie lui-même
    au lieu de rester coincé avec un rendez-vous fantôme."""
    debut = frappe.utils.get_datetime(starts_on)
    return getdate(debut) == getdate(nowdate()) \
        and debut < frappe.utils.now_datetime()


def _rdv_deplacable(session, tache):
    """La tâche du client, encore ouverte et non verrouillée — sinon refus.
    La nouvelle date, elle, ne peut être qu'à partir de demain (contrôle dans
    deplacer_rdv)."""
    doc = frappe.get_doc(DOCTYPE_TACHE, tache)
    if doc.get("custom_client") != session["client"]:
        frappe.throw(_("Ce rendez-vous n'est pas le vôtre."))
    if doc.get("status") != "Open" or not doc.get("starts_on") \
            or _rdv_verrouille(doc.starts_on):
        frappe.throw(_("Ce rendez-vous ne peut plus être modifié en ligne — "
                       "appelez-nous."))
    return doc


def _ouverture_a_annoncer(config, contexte, type_intervention):
    """La date d'ouverture du type SI elle repousse vraiment le premier créneau
    au-delà du délai habituel — sinon rien à dire au client."""
    from customization_app import portail_rdv_planning as planning

    ouverture = planning.ouverture_type(config, type_intervention)
    if not ouverture:
        return None
    delai = (contexte or {}).get("delai_jours") or planning.delai_standard(config)
    return str(ouverture) if ouverture > add_days(getdate(nowdate()), delai) else None


def _ouvertures_par_type(config):
    """{type: date d'ouverture} — seulement les types qui ouvrent plus tard que
    le délai standard, pour que l'écran l'affiche sur le bouton du type."""
    from customization_app import portail_rdv_planning as planning

    minimum = add_days(getdate(nowdate()), planning.delai_standard(config))
    out = {}
    for type_i in TYPES_TOUT_CLIENT + TYPES_AVEC_COMMANDE:
        ouverture = planning.ouverture_type(config, type_i)
        if ouverture and ouverture > minimum:
            out[type_i] = str(ouverture)
    return out


@frappe.whitelist(allow_guest=True, methods=["POST"])
def installation_apercu(jeton, commande):
    """Ce que deviendrait la commande si la livraison devenait une installation
    — MONTANT COMPRIS, et sans rien modifier."""
    from customization_app.portail_rdv_installation import apercu

    return apercu(_session(jeton, commande=commande), commande)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def installation_confirmer(jeton, commande):
    """Le client a vu le nouveau montant et l'accepte : on modifie la commande."""
    from customization_app.portail_rdv_installation import appliquer

    return appliquer(_session(jeton, commande=commande), commande)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def assistant(jeton, question, historique=None):
    """L'assistant du portail — la logique vit dans `portail_rdv_assistant`.
    Ce relais garde UNE seule adresse d'API pour tout l'écran client.
    (import local : l'assistant importe ce module.)"""
    from customization_app.portail_rdv_assistant import demander

    _session(jeton, compte=True)  # séance du lien du site : pas d'assistant (il lit tout le compte)
    return demander(jeton, question, historique)


def _machine_rdv(client, type_intervention, commande=None):
    """La machine du rendez-vous : (durée, catégories). Durée None = celle du type ; catégories : les lignes de
    « Règles d'installation » > Durée par machine (duree_tache.machine_pour_rdv, ne lève jamais)."""
    from customization_app import duree_tache
    m = duree_tache.machine_pour_rdv(client, type_intervention, commande)
    return m["minutes"], m["categories"]


def _duree_machine(client, type_intervention, commande=None):
    """08/12/2026 : la durée de la MACHINE du client (adoucisseur, osmoseur commercial…) ; None = celle du type."""
    return _machine_rdv(client, type_intervention, commande)[0]


def _trop_long(planning, duree):
    """L'intervention dépasse-t-elle la plus longue demi-journée ? → sa durée en clair (« 6 h »), sinon None.
    Elle ne se réserve pas en ligne : on ne promet pas une demi-journée pour un travail qui en prend deux."""
    if not duree or cint(duree) <= planning.plus_longue_fenetre():
        return None
    from customization_app.duree_tache import texte_duree
    return texte_duree(cint(duree))


def _refus_en_ligne(planning, duree, categories=(), employe_fixe=None):
    """Pourquoi ce rendez-vous ne se réserve pas dans l'app, en une phrase — ou None.
    - plus long que la plus longue demi-journée (12/12/2026) ;
    - une machine dont la case « RDV en ligne » n'est pas cochée dans « Règles d'installation » > Durée par machine
      (12/12/2026 : le domestique sans les adoucisseurs, pour le moment) — sauf technicien imposé par le magasin :
      c'est une décision humaine, pour CE technicien."""
    long = _trop_long(planning, duree)
    if long:
        return _("Cette intervention demande environ {0} : plus d'une demi-journée, elle ne se réserve pas en "
                 "ligne").format(long)
    refusees = [] if employe_fixe else planning.machines_refusees(categories)
    if refusees:
        return _("{0} : cet appareil ne se réserve pas en ligne").format(" + ".join(refusees))
    return None


def _refuser_en_ligne(config, motif):
    if motif:
        tel = config.get("tel_commercial") or config.get("tel_support")    # le numéro que la grille affiche
        frappe.throw("%s. %s" % (motif, _("Appelez-nous au {0} pour l'organiser.").format(tel) if tel
                                 else _("Appelez-nous pour l'organiser.")))


def _commande_du_client(session, commande):
    """La commande envoyée par l'écran, seulement si elle est bien à ce client (sinon ignorée : elle ne sert ici
    qu'à lire la machine à installer)."""
    if commande and frappe.db.exists("Sales Order", {"name": commande, "customer": session["client"]}):
        return commande
    return None


@frappe.whitelist(allow_guest=True, methods=["POST"])
def disponibilites(jeton, adresse=None, type_intervention=None, tache=None, employe=None, commande=None):
    """La grille des demi-journées faisables — pour une NOUVELLE réservation
    (adresse + type), ou pour DÉPLACER un rendez-vous existant (tache : son
    type et son secteur sont repris, et il ne compte pas contre lui-même).
    `employe` (magasin seulement) : la grille de CE technicien, imposé.
    `commande` : celle qu'on vient installer — sa machine donne la durée, la MÊME que celle que `reserver` posera."""
    from customization_app import portail_rdv_planning as planning

    config = _config()
    session = _session(jeton, adresse=adresse, commande=commande, tache=tache, type_intervention=type_intervention)
    exclure = None
    doc = None
    if tache:
        doc = _rdv_deplacable(session, tache)
        type_intervention = doc.get("custom_type_dintervention")
        secteur = doc.get("secteur")
        exclure = doc.name
        gouvernorat = _gouvernorat_adresse(doc.get("select_address"))
    else:
        doc_adresse = _adresse_du_client(session["client"], adresse)
        secteur = doc_adresse.get("custom_secteur")
        gouvernorat = doc_adresse.get("custom_state_s") or doc_adresse.get("state")
    contexte = planning.contexte_partenaire(config, gouvernorat)
    hors = (not secteur or secteur == planning.HORS_SECTEUR) and not contexte
    # Hors zone avec déplacement payé (installation de SA commande) : des journées entières de l'équipe.
    if hors and type_intervention == TYPE_AVEC_COMMANDE and (
            (doc is not None and cint(doc.get("toute_la_journée")) and _a_deplacement(doc.get("commande_client")))
            or (doc is None and _deplacement_pour(
                doc_adresse.name, gouvernorat, doc_adresse.get("custom_villes_s") or doc_adresse.get("city"),
                _commandes_deplacement(session["client"], session.get("commande_seule"))))):
        return {"secteur": secteur or "", "hors_secteur": False, "hors_zone": True, "partenaire": False,
                "horaires": planning.fenetres_libellees(),
                "ouvert_le": _ouverture_a_annoncer(config, None, type_intervention),
                "jours": planning.disponibilites_hors_zone(config, type_intervention, exclure=exclure)}
    # Un rendez-vous « Employé fixe » se déplace chez le MÊME technicien, que ce soit le client ou le magasin qui
    # le déplace ; une nouvelle réservation ne reçoit un technicien imposé que du magasin.
    employe = _employe_fixe_de(doc) if doc else _options_magasin(session, config, contexte, employe)[0]
    magasin = {"employes": _employes_fixables(config, contexte, type_intervention), "employe": employe or ""} \
        if session.get("agent") and not hors else {}
    # La durée de la MACHINE prime (12/12/2026) ; plus longue qu'une demi-journée, ou machine décochée dans « Machines
    # réservables en ligne », l'écran le dit au lieu de montrer une grille vide — ou pire, de réserver 75 min pour une
    # intervention de 6 h. Un rendez-vous existant qu'on DÉPLACE a déjà été accepté : seule la durée compte.
    duree, categories = (None, []) if hors else _machine_rdv(
        doc.get("custom_client") if doc else session["client"], type_intervention,
        doc.get("commande_client") if doc else _commande_du_client(session, commande))
    refus = _refus_en_ligne(planning, duree, [] if doc else categories, employe)
    return {
        **magasin,
        "refus": refus or "",
        # Refus pour l'APPAREIL (pas pour la durée) : le magasin peut passer outre en imposant un technicien.
        "refus_appareil": bool(refus) and not _trop_long(planning, duree),
        "secteur": secteur or "",
        "hors_secteur": hors,
        # Zone partenaire : le délai minimum est plus long, l'écran le dit.
        "partenaire": bool(contexte),
        "delai_jours": (contexte or {}).get("delai_jours"),
        # Les horaires affichés sur les boutons suivent la config (fenêtres
        # réglables) — plus de « 09:30 – 12:30 » en dur à l'écran.
        "horaires": planning.fenetres_libellees(),
        # Type pas encore ouvert : l'écran l'annonce au lieu de laisser une
        # grille vide sans explication.
        "ouvert_le": _ouverture_a_annoncer(config, contexte, type_intervention),
        "jours": [] if hors or refus else planning.disponibilites(
            config, secteur, type_intervention, exclure=exclure, contexte=contexte, gouvernorat=gouvernorat,
            employe=employe, duree=duree),
    }


@frappe.whitelist(allow_guest=True, methods=["POST"])
def heures(jeton, adresse, type_intervention, date, demi_journee, employe=None, commande=None):
    """MAGASIN SEULEMENT — les heures que l'on peut promettre sur une demi-journée (« Heure fixe »), chacune avec
    le technicien qui la prendrait. Mêmes règles que le créneau automatique : rien n'est proposé ici que la
    réservation refuserait."""
    from customization_app import portail_rdv_planning as planning

    config = _config()
    session = _session(jeton, adresse=adresse, commande=commande, type_intervention=type_intervention)
    if not session.get("agent") or frappe.session.user in (None, "", "Guest"):
        frappe.throw(_("Le choix de l'heure est réservé au magasin."), frappe.PermissionError)
    doc_adresse = _adresse_du_client(session["client"], adresse)
    gouvernorat = doc_adresse.get("custom_state_s") or doc_adresse.get("state")
    contexte = planning.contexte_partenaire(config, gouvernorat)
    employe = _options_magasin(session, config, contexte, employe)[0]
    jour = getdate(date)
    if jour < planning.premier_jour(config, contexte, type_intervention):
        return {"heures": []}
    possibles = planning.heures_du_creneau(
        config, jour, demi_journee, doc_adresse.get("custom_secteur"), type_intervention,
        contexte=contexte, gouvernorat=gouvernorat, employe=employe,
        duree=_duree_machine(session["client"], type_intervention, _commande_du_client(session, commande)))
    noms = dict(frappe.get_all("Employee", filters={"name": ["in", list({e for _h, e in possibles}) or [""]]},
                               fields=["name", "employee_name"], as_list=True))
    return {"heures": [{"heure": h.strftime("%H:%M"), "employe": noms.get(e) or e} for h, e in possibles]}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def heures_jours(jeton, adresse, type_intervention, employe=None, commande=None):
    """MAGASIN SEULEMENT — bouton « Heure fixe » (12/12/2026) : toute la grille heure par heure, chaque heure avec les
    techniciens qui peuvent la prendre (le premier est celui que l'app prendrait). Mêmes règles que la grille et que
    la réservation : rien n'est proposé ici que `reserver` refuserait."""
    from customization_app import portail_rdv_planning as planning

    config = _config()
    session = _session(jeton, adresse=adresse, commande=commande, type_intervention=type_intervention)
    if not session.get("agent") or frappe.session.user in (None, "", "Guest"):
        frappe.throw(_("Le choix de l'heure est réservé au magasin."), frappe.PermissionError)
    doc_adresse = _adresse_du_client(session["client"], adresse)
    secteur = doc_adresse.get("custom_secteur")
    gouvernorat = doc_adresse.get("custom_state_s") or doc_adresse.get("state")
    contexte = planning.contexte_partenaire(config, gouvernorat)
    if (not secteur or secteur == planning.HORS_SECTEUR) and not contexte:
        return {"jours": []}
    employe = _options_magasin(session, config, contexte, employe)[0]
    duree, categories = _machine_rdv(session["client"], type_intervention, _commande_du_client(session, commande))
    if _refus_en_ligne(planning, duree, categories, employe):
        return {"jours": []}
    jours = planning.heures_des_jours(config, secteur, type_intervention, contexte=contexte, gouvernorat=gouvernorat,
                                      employe=employe, duree=duree)
    ids = {e for j in jours for demi in planning.DEMIS for _h, qui in j[demi] for e in qui}
    noms = dict(frappe.get_all("Employee", filters={"name": ["in", list(ids) or [""]]},
                               fields=["name", "employee_name"], as_list=True))
    return {"horaires": planning.fenetres_libellees(), "jours": [
        {"date": j["date"], **{demi: [{"heure": h.strftime("%H:%M"),
                                       "employes": [{"employe": e, "nom": noms.get(e) or e} for e in qui]}
                                      for h, qui in j[demi]] for demi in planning.DEMIS}}
        for j in jours if j["matin"] or j["apres_midi"]]}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def deplacer_rdv(jeton, tache, date, demi_journee):
    """Déplace un rendez-vous OUVERT à venir sur un nouveau créneau — mêmes
    règles que la réservation (moteur complet), l'ancien créneau se libère.
    Trace au fil de la tâche + SMS de confirmation."""
    from customization_app import portail_rdv_planning as planning

    config = _config()
    session = _session(jeton, tache=tache)
    doc = _rdv_deplacable(session, tache)

    contexte = planning.contexte_partenaire(
        config, _gouvernorat_adresse(doc.get("select_address")))
    # ⚠️ `jour` sert plus bas (placer, SMS, retour) : le refactor délai de
    # v5.21 avait perdu cette affectation — NameError sur TOUT déplacement.
    jour = getdate(date)
    ouvert_le = planning.premier_jour(
        config, contexte, doc.get("custom_type_dintervention"))
    if jour < ouvert_le:
        frappe.throw(_("Choisissez une date à partir du {0}.").format(
            formatdate(ouvert_le, "dd/MM/yyyy")))

    ancien = str(doc.starts_on)[:16]
    type_i = doc.get("custom_type_dintervention")
    # Installation hors zone (journée entière, déplacement payé) : elle se déplace sur une autre journée libre.
    hors_zone = (type_i == TYPE_AVEC_COMMANDE and cint(doc.get("toute_la_journée"))
                 and _hors_secteur(doc.get("secteur"), contexte) and _a_deplacement(doc.get("commande_client")))
    if hors_zone:
        demi_journee = "matin"
    duree_machine = None if hors_zone else _duree_machine(doc.get("custom_client"), type_i, doc.get("commande_client"))
    _refuser_en_ligne(config, _refus_en_ligne(planning, duree_machine))     # déjà accepté : la durée seule compte
    # Sous verrou comme la réservation : deux clients peuvent viser le même
    # créneau au même instant (l'un en réservant, l'autre en déplaçant).
    with _verrou_placement():
        employe, starts_on, duree = planning.placer_hors_zone(config, jour, type_i, exclure=doc.name) if hors_zone \
            else planning.placer(
            config, jour, demi_journee, doc.get("secteur"), type_i,
            exclure=doc.name, contexte=contexte, gouvernorat=_gouvernorat_adresse(doc.get("select_address")),
            employe=_employe_fixe_de(doc), duree=duree_machine)
        # L'heure promise ne vaut plus : le rendez-vous change de jour, l'app en pose une nouvelle — qui redevient
        # un simple ancrage. « Employé fixe », lui, est respecté ci-dessus.
        if cint(doc.get(CHAMP_HEURE_FIXE)):
            doc.set(CHAMP_HEURE_FIXE, 0)

        import datetime as _dt
        nom_employe = frappe.db.get_value("Employee", employe, "employee_name") or employe
        icones = {"Entretien": "🔧 ", "Installation": "🔨 ", "Réparation": "🧰 "}
        doc.custom_choix_du_staff = employe
        doc.starts_on = starts_on
        doc.ends_on = starts_on + _dt.timedelta(minutes=duree)
        if frappe.get_meta(DOCTYPE_TACHE).has_field("duree_auto"):
            doc.duree_auto = cint(duree)       # la durée réservée reste « posée » (08/12/2026)
        doc.temps = planning.TEMPS_LIBELLE.get(type_i) or doc.temps
        # La nouvelle demi-journée promise (vide pour une journée entière) ; posée ici, le garde-fou ne la refait pas.
        if frappe.get_meta(DOCTYPE_TACHE).has_field(planning.CHAMP_PROMESSE):
            doc.set(planning.CHAMP_PROMESSE, "" if hors_zone else planning.PROMESSES[demi_journee])
            doc.flags.promesse_posee = True
        doc.titre = "%s\n%s%s: Client: %s\n%s" % (
            doc.get("secteur") or "", icones.get(type_i, "☕ "), type_i,
            session["client"], nom_employe)
        setattr(doc, "custom_employé", nom_employe)
        doc.flags.ignore_permissions = True
        doc.save()
        frappe.db.commit()

    # Hors zone : la journée entière du technicien, pas « matin » (le SMS le disait, vu le 03/12/2026).
    libelle_demi = _("journée réservée") if hors_zone else _("matin") if demi_journee == "matin" else _("après-midi")
    frappe.get_doc({
        "doctype": "Comment", "comment_type": "Info",
        "reference_doctype": DOCTYPE_TACHE, "reference_name": doc.name,
        "content": _("📲 Rendez-vous déplacé par le client via le portail : "
                     "du {0} au {1} ({2}).").format(ancien, str(starts_on)[:16],
                                                    libelle_demi),
    }).insert(ignore_permissions=True)
    frappe.db.commit()

    annonce = demi_journee_annoncee(demi_journee, hors_zone)
    _prevenir(
        session,
        "Aqua World : votre rendez-vous %s est déplacé au %s (%s). "
        "Nous vous confirmerons l'heure exacte la veille." % (
            type_i, jour.strftime("%d/%m/%Y"), annonce),
        "Votre rendez-vous %s est déplacé" % type_i,
        _corps_email("Votre rendez-vous a été déplacé 🔁", [
            "Intervention : <b>%s</b>" % frappe.utils.escape_html(type_i),
            "Ancienne date : %s" % frappe.utils.escape_html(str(ancien)),
            "Nouvelle date : <b>%s</b> — %s" % (jour.strftime("%d/%m/%Y"), annonce),
        ]))

    _rdv_au_site(session)
    return {"tache": doc.name, "date": str(jour), "demi_journee": annonce,
            "type": type_i}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def annuler_rdv(jeton, tache):
    """Annule (SUPPRIME) un rendez-vous encore ouvert et pas commencé.

    La tâche est retirée du calendrier — le créneau se libère pour tout le
    monde. La trace ne peut pas rester sur un document supprimé : elle est
    posée sur la FICHE CLIENT, où le magasin la retrouve.
    """
    _config()
    session = _session(jeton, tache=tache)
    doc = _rdv_deplacable(session, tache)

    resume = "%s du %s" % (doc.get("custom_type_dintervention") or _("Rendez-vous"),
                           str(doc.starts_on)[:16])
    employe = doc.get("custom_employé") or doc.get("custom_choix_du_staff") or ""
    frappe.delete_doc(DOCTYPE_TACHE, doc.name, ignore_permissions=True,
                      delete_permanently=True)
    frappe.get_doc({
        "doctype": "Comment", "comment_type": "Info",
        "reference_doctype": "Customer", "reference_name": session["client"],
        "content": _("📲 Rendez-vous ANNULÉ par le client via le portail : "
                     "{0} ({1}, {2}) — la tâche a été supprimée du calendrier.")
                   .format(resume, employe, tache),
    }).insert(ignore_permissions=True)
    frappe.db.commit()

    _prevenir(
        session,
        "Aqua World : votre rendez-vous %s est bien annulé. "
        "Vous pouvez en reprendre un quand vous le souhaitez." % resume,
        "Votre rendez-vous est annulé",
        _corps_email("Votre rendez-vous est annulé ❌", [
            frappe.utils.escape_html(resume),
            "Vous pouvez en reprendre un quand vous le souhaitez.",
        ]))

    _rdv_au_site(session)
    return {"annule": tache,
            "rendez_vous": _rendez_vous_du_client(session["client"])}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def referentiel_adresses(jeton):
    """Gouvernorats et villes de la sectorisation — pour le formulaire d'adresse.
    Derrière le jeton : le référentiel ne sort pas pour les anonymes. Accepte le
    jeton de SESSION ou celui d'INSCRIPTION (le nouveau client saisit son
    adresse avant d'avoir une session)."""
    if not _cache().get_value("rdv_inscription:%s" % (jeton or "")):
        _session(jeton)
    from customization_app.sectorisation import table
    return table()


@frappe.whitelist(allow_guest=True, methods=["POST"])
def inscrire_client(jeton_inscription, nom, type_client, matricule_fiscale=None,
                    email=None, ligne=None, gouvernorat=None, ville=None,
                    code_postal=None, lien_maps=None):
    """Auto-inscription (29/08) : le numéro est VÉRIFIÉ par OTP mais inconnu —
    le client crée sa fiche lui-même, façon quick entry : nom, type
    (Individuel / Société — matricule fiscale obligatoire pour une société) et
    son adresse (pays : Tunisie, sectorisation imposée comme partout). La fiche
    est créée directement puis la session s'ouvre."""
    from customization_app.sectorisation import secteur_de

    _config()
    donnees = _cache().get_value("rdv_inscription:%s" % (jeton_inscription or ""))
    if not donnees:
        frappe.throw(_("Session expirée — recommencez avec votre numéro."),
                     frappe.AuthenticationError)
    numero = donnees["telephone"]

    nom = (nom or "").strip()
    if len(nom) < 3:
        frappe.throw(_("Écrivez votre nom complet (ou la raison sociale)."))
    types = {"Individuel": "Individual", "Société": "Company"}
    if type_client not in types:
        frappe.throw(_("Choisissez le type : Individuel ou Société."))
    matricule = (matricule_fiscale or "").strip()
    if type_client == "Société" and not matricule:
        frappe.throw(_("Le matricule fiscal est obligatoire pour une société."))
    from frappe.utils import validate_email_address
    email = (email or "").strip()
    if not email or not validate_email_address(email):
        frappe.throw(_("Écrivez une adresse e-mail valide."))
    ligne = (ligne or "").strip()
    if not ligne:
        frappe.throw(_("Écrivez l'adresse (rue, résidence…)."))
    secteur = secteur_de(gouvernorat, ville)
    if not secteur:
        frappe.throw(_("Choisissez un gouvernorat et une ville de la liste."))
    if _clients_du_numero(numero):
        # créé entre-temps (double clic, second onglet) : on ne duplique pas
        frappe.throw(_("Ce numéro est déjà associé à un compte — reconnectez-vous."))

    client = frappe.get_doc({
        "doctype": "Customer",
        "customer_name": nom,
        "customer_type": types[type_client],
        # groupe FEUILLE obligatoire — « Individuel » porte l'essentiel des
        # fiches (même les sociétés) ; territoire aligné sur l'existant
        "customer_group": (
            frappe.db.exists("Customer Group", {"name": "Individuel", "is_group": 0})
            and "Individuel"
            or frappe.db.get_value("Customer Group", {"is_group": 0}, "name")),
        "territory": (frappe.db.exists("Territory", "Tunisia") and "Tunisia"
                      or frappe.db.get_single_value("Selling Settings", "territory")),
        "mobile_no": numero,
        # email_id + mobile_no → ERPNext crée le Contact principal (create_primary_contact)
        "email_id": email,
        "tax_id": matricule or None,
    })
    client.flags.ignore_permissions = True
    client.flags.ignore_mandatory = True
    client.insert()

    adresse = frappe.get_doc({
        "doctype": "Address",
        "address_title": "%s-%s" % (nom, ville),
        "address_type": "Shipping",
        "address_line1": ligne,
        "city": ville,
        "state": gouvernorat,
        "country": "Tunisia",
        "pincode": (code_postal or "").strip() or None,
        "custom_state_s": gouvernorat,
        "custom_villes_s": ville,
        "custom_secteur": secteur,
        "custom_lien_google_map": (lien_maps or "").strip() or None,
        "phone": numero,
        "custom_reservation_app": 1,
        "links": [{"link_doctype": "Customer", "link_name": client.name}],
    })
    adresse.flags.ignore_permissions = True
    adresse.insert()
    frappe.db.commit()

    _cache().delete_value("rdv_inscription:%s" % jeton_inscription)
    _journal_otp(numero, "auto-inscription : client %s (%s) créé" % (client.name, type_client))
    return _ouvrir_session(numero, {"client": client.name,
                                    "nom": client.customer_name or client.name})


@frappe.whitelist(allow_guest=True, methods=["POST"])
def enregistrer_adresse(jeton, ligne, gouvernorat, ville, code_postal=None,
                        lien_maps=None, adresse=None):
    """Crée ou modifie UNE adresse du client — même sectorisation que le quick
    entry client : gouvernorat → ville → secteur imposé par la table, jamais
    choisi librement. `adresse` = nom d'une adresse existante pour la modifier
    (l'appartenance est revérifiée). Marquée custom_reservation_app."""
    from customization_app.sectorisation import secteur_de

    session = _session(jeton, compte=True)  # nouvelle adresse = le compte : code SMS
    ligne = (ligne or "").strip()
    if not ligne:
        frappe.throw(_("Écrivez l'adresse (rue, résidence…)."))
    secteur = secteur_de(gouvernorat, ville)
    if not secteur:
        frappe.throw(_("Choisissez un gouvernorat et une ville de la liste."))

    if adresse:
        doc = _adresse_du_client(session["client"], adresse)
    else:
        doc = frappe.get_doc({
            "doctype": "Address",
            "address_title": "%s-%s" % (session["nom"], ville),
            "address_type": "Shipping",
            "links": [{"link_doctype": "Customer", "link_name": session["client"]}],
        })

    doc.update({
        "address_line1": ligne,
        "city": ville,
        "state": gouvernorat,
        "country": "Tunisia",
        "pincode": (code_postal or "").strip() or None,
        "custom_state_s": gouvernorat,
        "custom_villes_s": ville,
        "custom_secteur": secteur,
        "custom_lien_google_map": (lien_maps or "").strip() or None,
        "phone": session["telephone"],
        "custom_reservation_app": 1,
    })
    doc.flags.ignore_permissions = True
    doc.save()
    frappe.db.commit()
    return {"adresse": doc.name, "secteur": secteur,
            "adresses": _adresses_du_client(session["client"])}


@frappe.whitelist(allow_guest=True, methods=["POST"])
def commande_details(jeton, commande):
    """Le détail d'UNE commande du client connecté : articles, images, prix.

    L'appartenance est revérifiée — le jeton d'un client n'ouvre jamais la
    commande d'un autre. Seules les images PUBLIQUES (/files/) sont renvoyées :
    un fichier privé ne s'afficherait pas chez un invité, autant ne pas fuiter
    son chemin.
    """
    session = _session(jeton, commande=commande)
    if not frappe.db.exists("Sales Order",
                            {"name": commande, "customer": session["client"]}):
        frappe.throw(_("Cette commande n'est pas la vôtre."))

    lignes = frappe.db.sql(
        """SELECT soi.item_name, soi.qty, soi.rate, soi.amount,
                  COALESCE(NULLIF(soi.image, ''), i.image) AS image
           FROM `tabSales Order Item` soi
           LEFT JOIN tabItem i ON i.name = soi.item_code
           WHERE soi.parent = %(c)s
           ORDER BY soi.idx""", {"c": commande}, as_dict=True)
    return {
        "articles": [{
            "article": l.item_name,
            "qte": frappe.utils.flt(l.qty, 2),
            "prix": frappe.utils.flt(l.rate, 3),
            "montant": frappe.utils.flt(l.amount, 3),
            "image": l.image if (l.image or "").startswith("/files/") else None,
        } for l in lignes],
        "total": frappe.utils.flt(
            frappe.db.get_value("Sales Order", commande, "grand_total"), 3),
    }


@frappe.whitelist(allow_guest=True, methods=["POST"])
def reserver(jeton, type_intervention, date, demi_journee, adresse=None,
             commande=None, note=None, contact_nom=None, contact_tel=None,
             confirmer_second=0, employe=None, heure=None):
    """Étape 3 : la réservation. Crée la tâche FERME au calendrier — SUR une
    adresse choisie du client (décision 27/08 : l'adresse d'abord, la
    sectorisation suit sur la tâche)."""
    config = _config()
    session = _session(jeton, adresse=adresse, commande=commande, type_intervention=type_intervention)
    doc_adresse = _adresse_du_client(session["client"], adresse)

    # Un second rendez-vous du MÊME type à la même adresse ne passe qu'avec une
    # CONFIRMATION EXPLICITE (décision 29/08, assouplit le refus du 28/08) :
    # l'écran demande d'abord « modifier l'existant, ou en prendre un autre ? »
    # et n'envoie confirmer_second=1 que si le client a choisi le second.
    deja = frappe.db.sql(
        """SELECT name, starts_on FROM `tabTache de travail`
           WHERE custom_client = %(c)s AND select_address = %(a)s
             AND custom_type_dintervention = %(t)s
             AND status = 'Open' AND starts_on >= NOW()
           ORDER BY starts_on LIMIT 1""",
        {"c": session["client"], "a": doc_adresse.name, "t": type_intervention},
        as_dict=True)
    if deja and not cint(confirmer_second):
        frappe.throw(_("Vous avez déjà un rendez-vous {0} prévu à cette adresse "
                       "(le {1}) — vous pouvez le déplacer depuis « Mes RDV », "
                       "ou confirmer que vous en voulez un autre en plus.")
                     .format(type_intervention, str(deja[0].starts_on)[:16]))

    if type_intervention not in TYPES_TOUT_CLIENT + TYPES_AVEC_COMMANDE:
        frappe.throw(_("Type de rendez-vous inconnu."))
    if demi_journee not in ("matin", "apres_midi"):
        frappe.throw(_("Choisissez matin ou après-midi."))
    from customization_app import portail_rdv_planning as planning
    contexte = planning.contexte_partenaire(
        config, doc_adresse.get("custom_state_s") or doc_adresse.get("state"))
    # Technicien et heure imposés : acceptés du magasin seulement, et seulement dans le réglage.
    employe_fixe, heure_fixe = _options_magasin(session, config, contexte, employe, heure)
    jour = getdate(date)
    ouvert_le = planning.premier_jour(config, contexte, type_intervention)
    if jour < ouvert_le or jour > add_days(getdate(nowdate()), HORIZON_JOURS):
        frappe.throw(_("Les rendez-vous « {0} » sont acceptés à partir du {1}, "
                       "et jusqu'à deux mois.").format(
            type_intervention, formatdate(ouvert_le, "dd/MM/yyyy")))

    if type_intervention in TYPES_AVEC_COMMANDE:
        if not commande:
            frappe.throw(_("Choisissez la commande concernée par {0}.").format(
                _("la livraison") if type_intervention == TYPE_LIVRAISON
                else _("l'installation")))
        if not frappe.db.exists("Sales Order",
                                {"name": commande, "customer": session["client"]}):
            frappe.throw(_("Cette commande n'est pas la vôtre."))
        if frappe.db.exists("Tache de travail",
                            {"commande_client": commande,
                             "status": ["!=", "Cancelled"]}):
            frappe.throw(_("Cette commande a déjà une intervention planifiée — "
                           "choisissez-en une autre."))
        # L'autorisation se vérifie AU MOMENT DE RÉSERVER, pas seulement à
        # l'affichage : le type est envoyé par le navigateur, il ne fait pas foi.
        if type_intervention == TYPE_LIVRAISON and not frappe.db.get_value(
                "Sales Order", commande, "custom_livraison_equipe"):
            frappe.throw(_("Cette commande n'est pas livrée par notre équipe — "
                           "appelez-nous pour organiser la livraison."))
        if type_intervention == TYPE_LIVRAISON and frappe.db.exists(
                "Sales Order Item", {"parent": commande, "parenttype": "Sales Order", "item_code": ["like", "M-I-%"]}):
            frappe.throw(_("Cette commande comprend l'installation, livraison comprise : choisissez « Installation »."))

        if type_intervention == TYPE_AVEC_COMMANDE and commande:
            # Mêmes règles que la commande ERPNext et le site : un appareil qu'on n'installe pas dans cette zone (filtre
            # UV hors secteurs 1 à 7, appareil sans partenaire…) ne se réserve pas en ligne.
            from customization_app.installation_commande import zone_installation_refusee

            refus = zone_installation_refusee(commande, doc_adresse.name)
            if refus:
                tel = config.get("tel_support") or config.get("tel_commercial")
                frappe.throw(_("Nous n'installons pas en ligne à cette adresse : {0}. {1}").format(
                    ", ".join(refus),
                    _("Appelez-nous au {0} pour l'organiser.").format(tel) if tel else _("Appelez-nous pour l'organiser.")))

    # Hors zone avec déplacement payé (sa décision du 03/12/2026 nuit) : l'installation de CETTE commande se réserve
    # en ligne, sur une journée entière d'un technicien de l'équipe (portail_rdv_planning.placer_hors_zone).
    hors_zone = None
    if type_intervention == TYPE_AVEC_COMMANDE and commande and _hors_secteur(doc_adresse.get("custom_secteur"), contexte):
        hors_zone = _deplacement_pour(
            doc_adresse.name, doc_adresse.get("custom_state_s") or doc_adresse.get("state"),
            doc_adresse.get("custom_villes_s") or doc_adresse.get("city"),
            _commandes_deplacement(session["client"], commande))
        if hors_zone:
            demi_journee, employe_fixe, heure_fixe = "matin", None, None

    # Le moteur applique TOUTES les règles (secteur de l'adresse, capacité avec
    # battements, journées 8/9, quota lointain, remplaçants, dimanche) et rend
    # l'employé + l'heure de début empilée.
    #
    # ⚠️ SOUS VERROU. Plusieurs clients réservent en même temps : entre le
    # calcul du créneau et l'insertion de la tâche, un autre pourrait prendre
    # la même place — deux techniciens promis à la même minute. Le verrou
    # sérialise les placements du portail ; ils durent quelques millisecondes.
    # La durée de la machine prime sur celle du type (12/12/2026) : c'est elle que la grille a montrée, c'est elle
    # qu'on réserve — plus de repli silencieux sur 75 min quand elle ne tient pas.
    duree_machine, categories = (None, []) if hors_zone else _machine_rdv(session["client"], type_intervention,
                                                                          commande or None)
    _refuser_en_ligne(config, _refus_en_ligne(planning, duree_machine, categories, employe_fixe))
    with _verrou_placement():
        employe, starts_on, duree = planning.placer_hors_zone(config, jour, type_intervention) if hors_zone \
            else planning.placer(
            config, jour, demi_journee,
            doc_adresse.get("custom_secteur"), type_intervention, contexte=contexte,
            gouvernorat=doc_adresse.get("custom_state_s") or doc_adresse.get("state"),
            employe=employe_fixe, heure=heure_fixe, duree=duree_machine)

        libelle_demi = _("journée réservée") if hors_zone else _("matin") if demi_journee == "matin" else _("après-midi")
        # Le TITRE du calendrier est composé côté FICHE par le Client Script
        # (update_title_and_color) — une tâche insérée par API resterait « null »
        # au calendrier. On le compose donc ici, même gabarit que la fiche.
        nom_employe = frappe.db.get_value("Employee", employe, "employee_name") or employe
        icones = {"Entretien": "🔧 ", "Installation": "🔨 ", "Réparation": "🧰 "}
        secteur_tache = doc_adresse.get("custom_secteur") or ""
        titre = "%s\n%s%s: Client: %s\n%s" % (
            secteur_tache, icones.get(type_intervention, "☕ "), type_intervention,
            session["client"], nom_employe)
        tache = frappe.get_doc({
            "titre": titre,
            "custom_employé": nom_employe,
            "doctype": DOCTYPE_TACHE,
            "custom_type_dintervention": type_intervention,
            "custom_choix_du_staff": employe,
            "starts_on": starts_on,
            "status": "Open",
            "custom_client": session["client"],
            "nom_client": session["nom"],
            "tel": session["telephone"],
            "custom_reservation_app": 1,
            "commande_client": commande or None,
            "afficher_commande": 1 if commande else 0,
            # L'adresse choisie irrigue la tâche : sélection, texte, secteur et
            # lien Maps — le calendrier et la tournée s'en servent tels quels.
            # Qui demander sur place — souvent quelqu'un d'autre que le titulaire
            # du compte (gardien, conjoint, responsable de site).
            "custom_contact_arrivee": " · ".join(filter(None, [
                (contact_nom or "").strip()[:80],
                _normaliser(contact_tel) or (contact_tel or "").strip()[:20]])) or None,
            "select_address": doc_adresse.name,
            "details_adresse": ", ".join(filter(None, [
                doc_adresse.address_line1, doc_adresse.city, doc_adresse.state])),
            "secteur": doc_adresse.get("custom_secteur"),
            "google_map": doc_adresse.get("custom_lien_google_map"),
            # La demi-journée choisie DOIT se lire sur la tâche : l'heure posée
            # n'est qu'un point d'ancrage au calendrier, pas une promesse.
            # Qui a pris le rendez-vous se lit sur la tâche : « portail » quand
            # c'est le client lui-même, le nom de l'employé quand c'est le
            # magasin qui a réservé pour lui au téléphone.
            "subject": _("RDV {0} — {1} ({2}){3}").format(
                ("magasin (%s)" % session["agent"]) if session.get("agent")
                else "portail",
                type_intervention, libelle_demi,
                (" — " + str(note).strip()[:200]) if note and str(note).strip() else ""),
        })
        tache.temps = planning.TEMPS_LIBELLE.get(type_intervention)
        # La demi-journée PROMISE au client, dans un vrai champ : « Optimiser la journée » n'en sort jamais la tâche.
        if not hors_zone and frappe.get_meta(DOCTYPE_TACHE).has_field(planning.CHAMP_PROMESSE):
            tache.set(planning.CHAMP_PROMESSE, planning.PROMESSES[demi_journee])
            tache.flags.promesse_posee = True
        if hors_zone:
            # Journée du technicien : le moteur ne pose plus rien chez lui ce jour-là (comme un jour de récupération).
            tache.set("toute_la_journée", 1)
        # Les deux épingles de la tâche de travail : l'optimisation des tournées ne déplacera pas l'heure promise,
        # ne changera pas le technicien imposé.
        for champ, pose in ((CHAMP_HEURE_FIXE, heure_fixe), (CHAMP_EMPLOYE_FIXE, employe_fixe)):
            if pose and frappe.db.has_column(DOCTYPE_TACHE, champ):
                tache.set(champ, 1)
        tache.flags.ignore_permissions = True
        # La durée est celle que le moteur vient de réserver (posée juste après) : le hook de création ne la refait
        # pas — sinon une machine longue passerait la tâche en journée entière, avec un message au client (08/12/2026).
        tache.flags.duree_fixee = True
        import datetime as _dt
        tache.ends_on = starts_on + _dt.timedelta(minutes=duree)
        tache.insert()
        # Le portail impose SES durées (décision 27/08 : Réparation 60'), reposées ici après les hooks de création.
        maj = {"ends_on": starts_on + _dt.timedelta(minutes=duree)}
        # 08/12/2026 : la durée réservée devient la « durée posée » — une commande liée plus tard pourra la refaire ; le
        # détail du hook ne vaut que s'il décrit cette même durée.
        if frappe.get_meta(DOCTYPE_TACHE).has_field("duree_auto"):
            if cint(tache.get("duree_auto")) != cint(duree):
                maj["duree_detail"] = None
            maj["duree_auto"] = cint(duree)
        tache.db_set(maj, update_modified=False)
        frappe.db.commit()

    # Heure fixée par le magasin : le client la lit dans son message — lui écrire « nous vous confirmerons
    # l'heure » alors qu'on vient de la lui donner au téléphone le ferait douter de son rendez-vous.
    # « VERS », jamais « à » (décision du 19/11/2026) : même fixe, une heure garde sa part d'aléa sur la route,
    # et le rappel de la veille dit lui aussi « vers … horaire indicatif ».
    annonce = demi_journee_annoncee(demi_journee, hors_zone)
    quand = "vers %s" % starts_on.strftime("%H:%M") if heure_fixe else annonce
    lien_position = _lien_position_confirmation(session, tache.name)
    envoye = _prevenir(
        session,
        (("Aqua World : votre rendez-vous %s du %s %s est enregistré." if heure_fixe else
          "Aqua World : votre rendez-vous %s du %s (%s) est enregistré. "
          # « la veille » (Wassim, 12/12) : c'est le rappel du soir (rappel_rdv) qui donne l'heure.
          "Nous vous confirmerons l'heure exacte la veille.") % (
            type_intervention, jour.strftime("%d/%m/%Y"), quand))
        + (TEXTE_LIEN_POSITION % lien_position[1] if lien_position else ""),
        "Votre rendez-vous %s du %s" % (type_intervention, jour.strftime("%d/%m/%Y")),
        _corps_email("Votre rendez-vous est enregistré ✅", [
            "Intervention : <b>%s</b>" % frappe.utils.escape_html(type_intervention),
            "Date : <b>%s</b> — %s" % (jour.strftime("%d/%m/%Y"), quand),
            "Adresse : %s" % frappe.utils.escape_html(", ".join(filter(None, [
                doc_adresse.address_line1, doc_adresse.city]))),
        ] + ([] if heure_fixe else ["Nous vous confirmerons l'heure exacte la veille."])))

    _lien_position_envoye(lien_position, envoye)
    _rdv_au_site(session)
    retour = {"tache": tache.name, "date": str(jour), "demi_journee": annonce,
              "type": type_intervention, "origine": _lier_origine(session, tache.name)}
    if session.get("agent"):
        # Le magasin voit ce que l'app a décidé : qui, à quelle heure, et ce qui est épinglé.
        retour.update({"employe": nom_employe, "heure": starts_on.strftime("%H:%M"),
                       "heure_fixe": bool(heure_fixe), "employe_fixe": bool(employe_fixe),
                       "lien_position": bool(lien_position)})
    return retour


def _lier_origine(session, tache):
    """Le rendez-vous pris depuis une liste d'appels (Liste Appelle Entretien) ou depuis le
    rapport de rattrapage y est reporté — exactement ce que fait le calendrier interne
    (« Prendre RDV ») : la ligne d'appel prend la tâche et « Rendez-vous pris », la tâche
    manquée passe « planifié ». Jamais bloquant : le rendez-vous est déjà posé, un
    rattachement qui échoue se voit dans le journal, pas chez le client."""
    origine = (session or {}).get("origine") or {}
    if not origine:
        return None
    try:
        if origine.get("liste_appelle") and origine.get("ligne"):
            ligne = frappe.db.get_value("Appelle Client", origine["ligne"], ["parent", "name"], as_dict=True)
            if not ligne or ligne.parent != origine["liste_appelle"]:
                return None
            frappe.db.set_value("Appelle Client", ligne.name,
                                {"tache_de_travail": tache, "resume_appel": "Rendez-vous pris",
                                 "a_été_appelé": 1})
            frappe.db.set_value("Liste Appelle Entretien", ligne.parent, "modified", frappe.utils.now_datetime())
            frappe.db.commit()
            return {"liste_appelle": ligne.parent, "ligne": ligne.name}
        if origine.get("tache_rattrapage") and frappe.db.exists("Tache de travail", origine["tache_rattrapage"]):
            from customization_app.api import marquer_tache_rattrapee
            marquer_tache_rattrapee(origine["tache_rattrapage"], "planifié")
            return {"tache_rattrapage": origine["tache_rattrapage"]}
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Portail RDV : rattachement à l'origine")
    return None
