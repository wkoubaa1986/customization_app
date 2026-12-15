"""Confirmation des rendez-vous par le lien de /position et la file de l’onglet Appels.

La réponse appartient au créneau de la tâche. La position et la confirmation
peuvent être données dans n’importe quel ordre. Aucune des deux ne déplace
ni n’annule le rendez-vous.
"""
from __future__ import annotations

import base64
import hmac
import secrets
from datetime import timedelta
from urllib.parse import urlsplit

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, getdate, now_datetime

from customization_app import collecte_position as gps
from customization_app import modeles_sms, rappel_rdv as rappels

# Les noms des champs et des API restent compatibles avec les premiers liens d'entretien.
TYPES_CONFIRMATION = ("Entretien", "Réparation", "Installation")
CONFIRME = "Confirmé"
DEPLACER = "À déplacer"
VERDICTS = (CONFIRME, DEPLACER, "Annule", "Ne répond pas")
REPONSE = ("confirmation_entretien", "confirmation_le", "confirmation_par", "confirmation_moyen",
            "deplacement_demande_le")
CHAMPS = ["name", "creation", "starts_on", "status", "custom_type_dintervention", "dans_local",
          "custom_client", "confirmation_entretien", "deplacement_demande_le"]


def reglages(config=None):
    if config is None:
        config = frappe.db.get_singles_dict(gps.CONFIG)
    premier = cint(config.get("confirmation_premier_jours")) or 3
    second = cint(config.get("confirmation_second_jours")) or 1
    # Avant le patch du Single, la liste suivait toujours la confirmation.
    case = config.get("confirmation_appels_active")
    appels_actifs = case in (None, "") or bool(cint(case))
    appels = cint(config.get("confirmation_appels_jours")) or 1
    if not 1 <= second < premier <= 7 or (appels_actifs and not 1 <= appels <= 7):
        frappe.throw(_("Choisissez un premier SMS plus tôt que la relance et des délais de 1 à 7 jours."))
    return frappe._dict(actif=bool(cint(config.get("confirmation_entretien_active"))),
                        premier=premier, second=second, appels=appels, appels_actifs=appels_actifs,
                        position=bool(cint(config.get("collecte_position_active"))),
                        magasin=config.get("tel_commercial") or config.get("tel_support") or "")


def eligible(t):
    """Trois jours civils inclus, indépendamment de l’heure de création ou de la visite."""
    return bool(t.get("status") == "Open" and t.get("custom_type_dintervention") in TYPES_CONFIRMATION
                and t.get("custom_client") and t.get("dans_local") != "Oui"
                and t.get("creation") and t.get("starts_on")
                and (getdate(t.get("starts_on")) - getdate(t.get("creation"))).days >= 3)


def etat(t):
    if t.get("confirmation_entretien") == CONFIRME:
        return CONFIRME
    if t.get("deplacement_demande_le"):
        return DEPLACER
    return t.get("confirmation_entretien") or "Non confirmé"


def etats(noms):
    """Lecture groupée des seules tâches déjà visibles sur l’écran appelant."""
    if not noms or not reglages().actif:
        return {}
    return {t.name: etat(t) for t in frappe.get_all(gps.TACHE, filters={"name": ["in", list(noms)],
            "custom_type_dintervention": ["in", TYPES_CONFIRMATION], "status": "Open"}, fields=CHAMPS,
            limit_page_length=0) if eligible(t)}


def _creneau(t):
    # Recaler une heure d’ancrage dans la même demi-journée ne change pas la promesse.
    debut = get_datetime(t.get("starts_on")) if t.get("starts_on") else None
    demi = t.get("demi_journee_promise")
    if debut and demi and not cint(t.get("custom_tournee_fixe")):
        return (str(debut.date()), demi)
    return str(debut)


def avant_enregistrement(doc):
    """Un formulaire (ou une copie) ne peut ni fabriquer ni rétablir une ancienne réponse."""
    avant = doc.get_doc_before_save()
    if not any(t and t.get("custom_type_dintervention") in TYPES_CONFIRMATION for t in (avant, doc)):
        return
    change = avant and (_creneau(avant) != _creneau(doc) or any(
        (avant.get(k) or "") != (doc.get(k) or "")
        for k in ("custom_client", "select_address", "custom_type_dintervention", "dans_local"))
        or doc.get("status") == "Cancelled" and avant.get("status") != "Cancelled")
    for champ in REPONSE:
        doc.set(champ, avant.get(champ) if avant and not change else None)
    doc.set("cycle_entretien", secrets.token_hex(12) if change else (avant or {}).get("cycle_entretien"))


def annonce(t):
    from customization_app import portail_rdv, portail_rdv_planning as planning

    if cint(t.get("custom_tournee_fixe")):
        return "vers " + get_datetime(t.starts_on).strftime("%H:%M")
    demi = t.get("demi_journee_promise") or planning.promesse_de(t.starts_on)
    return portail_rdv.demi_journee_annoncee("matin" if demi == "Matin" else "apres_midi",
                                             hors_zone=bool(cint(t.get("toute_la_journée"))))


def _contexte(t, numero):
    # Le GPS peut changer après l’envoi. Ne pas l’inclure dans la preuve de présence.
    return gps._hash(t.custom_type_dintervention.lower(), t.name, str(t.creation), t.custom_client, t.get("select_address") or "",
                     _creneau(t), t.get("cycle_entretien") or "", numero)


def code_pour(t, numero):
    """Retrouver le même lien à la relance, sans jamais enregistrer le secret du SMS."""
    cle = frappe.conf.get("encryption_key")
    if not cle:
        raise ValueError("Clé du site manquante.")
    domaine = "entretien/v1/" + (getattr(frappe.local, "site", None) or "") + "/"
    signature = hmac.digest(cle.encode(), (domaine + _contexte(t, numero)).encode(), "sha256")
    return base64.urlsafe_b64encode(signature[:16]).decode().rstrip("=")


def valide(d, t, numero):
    return bool(numero and eligible(t) and d.contexte_rdv == _contexte(t, numero)
                and get_datetime(t.starts_on) > now_datetime())


def _noter(t, verdict, client):
    from customization_app.historique_client import tracer_rdv

    maintenant = now_datetime()
    valeurs = dict(confirmation_entretien=verdict, confirmation_le=maintenant,
                   confirmation_par="Client" if client else frappe.session.user,
                   confirmation_moyen="Lien SMS" if client else "Téléphone")
    if client and verdict == DEPLACER:
        valeurs["deplacement_demande_le"] = maintenant
    elif verdict == CONFIRME:
        valeurs["deplacement_demande_le"] = None
    frappe.db.set_value(gps.TACHE, t.name, valeurs)
    tracer_rdv(t.custom_client, t.starts_on, "Lien SMS" if client else "Appel", "Confirmation du rendez-vous", verdict)


def repondre(t, action):
    if action not in ("confirmer", "deplacer"):
        return {"erreur": gps.INVALIDE}
    if etat(t) == CONFIRME or (action == "deplacer" and t.get("deplacement_demande_le")):
        return {"ok": True, "confirme": etat(t) == CONFIRME}
    _noter(t, CONFIRME if action == "confirmer" else DEPLACER, client=True)
    return {"ok": True, "confirme": action == "confirmer"}


def jour_appel(visite, delai):
    jour = getdate(visite) - timedelta(days=delai)
    return jour - timedelta(days=1) if jour.weekday() == 6 else jour


def a_appeler(t, jour, delai):
    return (eligible(t) and etat(t) != CONFIRME and jour_appel(t.starts_on, delai) == jour)


def liste_active(cfg):
    return cfg.actif and cfg.appels_actifs


def liste_appels(cfg, jour):
    """File vivante : le client qui vient de confirmer disparaît immédiatement, même sans SMS envoyé."""
    if not liste_active(cfg) or jour.weekday() == 6:
        return []
    debut = jour + timedelta(days=cfg.appels)
    fin = debut + timedelta(days=1 if jour.weekday() == 5 else 0)
    taches = frappe.get_list(gps.TACHE, filters={"status": "Open", "custom_type_dintervention": ["in", TYPES_CONFIRMATION],
        "starts_on": ["between", [f"{debut} 00:00:00", f"{fin} 23:59:59"]]},
        fields=CHAMPS + ["modified", "nom_client", "tel"], order_by="starts_on asc, name asc", limit_page_length=0)
    taches = [t for t in taches if a_appeler(t, jour, cfg.appels)]
    if not taches:
        return []
    telephones = dict(frappe.get_all("Customer", filters={"name": ["in", [t.custom_client for t in taches]]},
                                     fields=["name", "custom_liste_telephone"], as_list=True, limit_page_length=0))
    return sorted([dict(tache=t.name, type=t.custom_type_dintervention, version=str(t.modified), client=t.nom_client or t.custom_client,
                        telephone=telephones.get(t.custom_client) or t.tel or "", date=str(t.starts_on)[:16],
                        verdict=t.confirmation_entretien or "", demande=bool(t.deplacement_demande_le))
                   for t in taches], key=lambda l: (not l["demande"], bool(l["verdict"]), l["date"]))


@frappe.whitelist(methods=["POST"])
def noter_appel(tache, version, verdict):
    from customization_app.tableau_appels import ROLES_PRIORITES

    frappe.only_for(ROLES_PRIORITES)
    cfg = reglages()
    if not liste_active(cfg) or verdict not in VERDICTS or not isinstance(tache, str):
        frappe.throw(_("Résultat d’appel indisponible."))
    t = frappe.get_doc(gps.TACHE, tache, for_update=True)
    t.check_permission("read")
    if str(t.modified) != version or not a_appeler(t, now_datetime().date(), cfg.appels):
        frappe.throw(_("Ce rendez-vous a changé. Actualisez la liste des appels."))
    _noter(t, verdict, client=False)
    return {"ok": True}


# ── Même passage de 20 h que le rappel de la veille ────────────────────────────

def candidats(cfg, jour):
    """Les soirées supplémentaires, dans l’ordre de priorité (la veille est déjà dans rappel_rdv)."""
    for delai in (cfg.second, cfg.premier):
        if delai == 1:
            continue
        date = jour + timedelta(days=delai)
        for t in rappels._taches({"status": "Open", "custom_type_dintervention": ["in", TYPES_CONFIRMATION],
                "starts_on": ["between", [f"{date} 00:00:00", f"{date} 23:59:59"]]}):
            if eligible(t):
                yield t


def clients_du_soir(cfg, jour, demain):
    """À 19 h 45, laisser la priorité au SMS de 20 h, même si les deux délais coïncident."""
    if not cfg.actif:
        return set()
    # Même avec une seconde demande à J−2, le rappel ordinaire part toujours à J−1.
    clients = {t.custom_client for t in demain if eligible(t)}
    clients.update(t.custom_client for t in candidats(cfg, jour))
    return clients


def message(t, veille, url=None):
    suffixe = "\nMerci de confirmer votre présence ici " + url if url else ""
    if veille:
        habituel = rappels.message_rendez_vous(t)
        analyse = modeles_sms.analyser(habituel + suffixe)
        if not analyse["unicode"] and analyse["longueur"] <= 306:
            return analyse["texte"]
        nom, numero = rappels._technicien(t)
        court = f"Aqua World - {t.custom_type_dintervention} demain {getdate(t.starts_on):%d/%m} vers {get_datetime(t.starts_on):%H:%M}."
        textes = [f"{court}\nTechnicien {nom} {numero}".strip(), court] if nom or numero else [court]
    else:
        nature = t.custom_type_dintervention.lower()
        textes = [f"Aqua World - Rappel de votre {nature} du {getdate(t.starts_on):%d/%m}, {annonce(t)}."]
    for texte in textes:
        analyse = modeles_sms.analyser(texte + suffixe)
        if not analyse["unicode"] and analyse["longueur"] <= 306:
            return analyse["texte"]
    raise ValueError("Le SMS de confirmation dépasse deux segments GSM.")


def _invitation(t, numero, cfg, jour, enregistrer):
    """Une seule demande client/jour, y compris si le magasin a déjà fourni le lien GPS."""
    cle = gps._cle(t)
    demande = frappe.db.get_value(gps.DEMANDE, {"cle_demande": cle}, ["name", "tache", "recu_le", "soir_rdv"],
                                  as_dict=True, for_update=enregistrer)
    if demande and demande.tache != t.name:
        return None, "Autre visite pour ce client"
    if demande and demande.soir_rdv and getdate(demande.soir_rdv) == jour:
        return None, "Confirmation déjà préparée aujourd’hui"
    base = frappe.utils.get_url().rstrip("/")
    if not gps._dev() and (urlsplit(base).scheme != "https" or urlsplit(base).hostname != frappe.local.site):
        raise ValueError("Origine HTTPS de l’ERP à vérifier.")
    # L’aperçu utilise un code factice de même longueur. Aucun lien utilisable dans le compte rendu.
    code = code_pour(t, numero) if enregistrer else "x" * 22
    url = f"{base}/position#{code}"
    texte = message(t, getdate(t.starts_on) == jour + timedelta(days=1), url)
    objet = "Rappel et confirmation du rendez-vous" if getdate(t.starts_on) == jour + timedelta(days=1) else "Confirmation du rendez-vous"
    invitation = frappe._dict(texte=texte, trace=texte.replace(url, "[lien personnel]"), numero=numero, objet=objet)
    if not enregistrer:
        return invitation, ""
    valeurs = dict(contexte_rdv=_contexte(t, numero), empreinte=gps._hash(code),
                   expire_le=t.starts_on, adresse=t.select_address or None, soir_rdv=jour, etat_sms="Préparé")
    if not demande or not demande.recu_le:
        lieu = gps._lieu(t, gps.tournee._centres_secteurs(), verrou=True) if cfg.position else None
        if lieu:
            adresse, source = lieu
            valeurs.update(contexte=gps._contexte(t, adresse, numero), origine=source, etat_position="En attente")
        else:
            valeurs.update(contexte=valeurs["contexte_rdv"], etat_position="Non demandée")
    if demande:
        frappe.db.set_value(gps.DEMANDE, demande.name, valeurs)
        invitation.nom = demande.name
    else:
        doc = frappe.get_doc(dict(doctype=gps.DEMANDE, tache=t.name, client=t.custom_client,
                                  visite=getdate(t.starts_on), cle_demande=cle, **valeurs))
        doc.insert(ignore_permissions=True)
        invitation.nom = doc.name
    return invitation, ""


def _expedier(invitation, simule):
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie

    # Une passerelle muette a pu livrer. Réserver avant de la contacter, ne pas réessayer à l’aveugle.
    frappe.db.commit()
    if not simule and not gps._dev():
        try:
            envoyer_sms_verifie(invitation.numero, invitation.texte, tentatives=1)
        except Exception:
            gps.confirmation_envoyee(invitation.nom, False, invitation.objet)
            frappe.db.commit()
            raise ValueError("Livraison du SMS de confirmation à contrôler.") from None
    gps.confirmation_envoyee(invitation.nom, True, invitation.objet)


def traiter(tache, cfg, jour, envoyer, resultat):
    """Retourne False pour laisser le rappel habituel prendre le relais à J−1."""
    veille = getdate(tache.starts_on) == jour + timedelta(days=1)

    def sauter(motif):
        resultat["sautes"].append({"tache": tache.name, "motif": motif, "confirmation": True})
        return True

    if rappels._deja_envoye(tache, str(jour)):
        return sauter("Rappel déjà envoyé aujourd’hui")
    t = frappe.get_doc(gps.TACHE, tache.name, for_update=envoyer)
    if (not eligible(t) or t.custom_type_dintervention != tache.custom_type_dintervention
            or getdate(t.starts_on) != getdate(tache.starts_on)
            or t.custom_client != tache.custom_client):
        return sauter("Rendez-vous modifié")
    # Si le lien ne s’applique pas, le rappel ordinaire utilise aussi les valeurs relues sous verrou.
    if veille:
        for champ in ("starts_on", "custom_choix_du_staff", "nom_client"):
            tache[champ] = t.get(champ)
    if etat(t) == CONFIRME or (veille and cfg.second != 1):
        return False if veille else sauter("Rendez-vous déjà confirmé")
    numero = gps._mobile(t.custom_client, verrou=envoyer)
    if not numero or t.custom_client in gps._conflits(gps._visites(getdate(t.starts_on))):
        # La file d’appels n’exige aucun mobile. Ne jamais adresser le lien à plusieurs destinataires.
        return False if veille else sauter("Mobile absent, multiple ou partagé, ou plusieurs lieux")
    invitation, motif = _invitation(t, numero, cfg, jour, envoyer)
    if not invitation:
        if veille and motif == "Autre visite pour ce client":
            return False
        return sauter(motif)
    simule = gps._dev() or rappels.simulation()
    if envoyer:
        _expedier(invitation, simule)
        if veille:
            # Seule la veille annonce l’heure au sens de l’optimisation.
            rappels._tracer(t, str(jour), invitation.trace, [numero], simule)
        else:
            frappe.get_doc(dict(doctype="Comment", comment_type="Info", reference_doctype=gps.TACHE,
                reference_name=t.name, content="Confirmation de rendez-vous par SMS du %s%s" % (
                    jour, " (simulation)" if simule else ""))).insert(ignore_permissions=True)
        frappe.db.commit()
    resultat["envoyes"].append(dict(tache=t.name, client=t.nom_client or t.custom_client, numeros=[numero],
                                    simule=simule, message=invitation.trace, confirmation=True))
    return True


@frappe.whitelist(methods=["POST"])
def apercu(premier=None, second=None, appels=None, appels_actifs=None):
    """Même sélection que le soir, même si la fonction est encore éteinte. Ni écriture, ni réseau."""
    frappe.only_for(("System Manager", "Sales Manager"))
    config = frappe.db.get_singles_dict(gps.CONFIG)
    config["confirmation_entretien_active"] = 1
    if appels_actifs is not None:
        config["confirmation_appels_active"] = appels_actifs
    for cle, valeur in (("premier", premier), ("second", second), ("appels", appels)):
        if valeur is not None:
            config["confirmation_" + cle + "_jours"] = valeur
    cfg = reglages(config)
    jour = now_datetime().date()
    r = rappels.executer(envoyer=False, confirmation=cfg)
    return dict(jour=jour.strftime("%d/%m/%Y"), dev=gps._dev(),
                sms=[dict(tache=l["tache"], texte=l["message"]) for l in r["envoyes"] if l.get("confirmation")],
                sautes=[l for l in r["sautes"] if l.get("confirmation")],
                erreurs=len(r["echecs"]), appels_actifs=cfg.appels_actifs,
                appels=[l["tache"] for l in liste_appels(cfg, jour)])
