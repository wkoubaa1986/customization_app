"""Lecture de l'atelier dans le dossier client, sans synchroniser ni modifier le métier.

Les champs décrivent l'état courant ; commentaires et Versions complètent les traces disponibles.
Ce n'est pas un audit exhaustif : certaines transitions de l'atelier utilisent db.set_value sans Version.
"""
from __future__ import annotations

import html
import json
import re

import frappe
from frappe.utils import cint, get_datetime, strip_html


DOCTYPE = "Machine Reparation"
TACHE = "Tache de travail"
LIENS_TACHES = {"tache_origine": "origine", "tache_livraison": "livraison", "tache_demontage": "demontage"}
DATES_JALONS = ("date_reception", "date_cloture_reception", "date_reparee", "date_rendue")
CHAMPS = ["name", "client", "statut", "date_reception", "note_reception", "garantie", "commande_garantie",
          "photo_arrivee", "photo_post_it", "date_cloture_reception", "tache_origine", "responsable", "nom_responsable",
          "date_prevue", "date_reparee", "date_rendue", "commande_client", "mode_restitution", "sms_pret_le",
          "tache_livraison", "tache_demontage", "date_livraison_prevue", "rendu_a", "photo_remise", "remarque_restitution",
          "rendue_par", "reglement_sortie", "sans_reparation", "motif_sortie", "toujours_la_le", "commentaire_suivi",
          "commentaire_suivi_par", "commentaire_suivi_le"]
CHAMPS_TACHES = ["name", "custom_client", "machine_reparation", "status", "starts_on", "custom_type_dintervention",
                 "custom_employé", "custom_choix_du_staff", "rapport_visite", "subject", "raison_annulation",
                 "commande_client", "liste_photos_avant", "liste_photos_apres"]
NOTE_HISTORIQUE = "État actuel et traces disponibles ; certaines mises à jour anciennes ne sont pas historisées."
TYPES_SORTIE = {"restitution", "demontage", "sortie_sans_reparation"}


def _texte(valeur, limite=1200):
    texte = re.sub(r"\s+", " ", html.unescape(strip_html(str(valeur or "")))).strip()
    return texte if len(texte) <= limite else texte[:limite - 1].rstrip() + "…"


def _date(valeur):
    if not valeur:
        return ""
    try:
        return str(get_datetime(valeur))
    except (ValueError, TypeError, OverflowError):
        return ""


def _proches(a, b):
    """Deux écritures d'une même opération peuvent avoir quelques millisecondes d'écart."""
    a, b = _date(a), _date(b)
    return bool(a and b and abs((get_datetime(a) - get_datetime(b)).total_seconds()) <= 5)


def _urls(valeur):
    for ligne in str(valeur or "").splitlines():
        trouve = re.search(r'"([^"]+)"', ligne)
        url = (trouve.group(1) if trouve else ligne.replace("📁", "")).strip()
        if url.startswith(("/files/", "/private/files/", "https://", "http://")):
            yield url


def _sortie(m):
    if m.get("reglement_sortie") == "machine démontée":
        return "demontage", "Machine démontée"
    if cint(m.get("sans_reparation")):
        return "sortie_sans_reparation", "Sortie sans réparation enregistrée"
    if m.get("mode_restitution") == "Livraison":
        return "restitution", "Restitution par livraison enregistrée"
    if m.get("mode_restitution") == "Retrait au magasin":
        return "restitution", "Retrait au magasin enregistré"
    return "restitution", "Restitution enregistrée"


def _type_commentaire(texte):
    if texte.startswith("📲 SMS"):
        return "sms", "SMS simulé" if "SIMULÉ" in texte or "SIMULE" in texte else "SMS enregistré"
    if texte.startswith("💬 Suivi"):
        return "suivi", "Suivi effacé" if "Suivi effacé" in texte else "Note de suivi atelier"
    if texte.startswith("📍 Toujours au magasin"):
        return "suivi", "Présence au magasin confirmée"
    if texte.startswith("📅 Technicien affecté"):
        return "journal", "Réparation planifiée"
    if texte.startswith("🗑️ Affectation retirée"):
        return "journal", "Affectation retirée"
    if texte.startswith("🧩 Démontage planifié"):
        return "journal", "Démontage planifié"
    if texte.startswith("↩️ Démontage annulé"):
        return "journal", "Démontage annulé"
    if texte.startswith("🧩 Machine démontée"):
        return "demontage", "Machine démontée"
    if texte.startswith("↪️ Sortie sans réparation"):
        return "sortie_sans_reparation", "Sortie sans réparation enregistrée"
    if texte.startswith(("✅ Rendue au client", "🔓 Rendue")):
        return "restitution", "Restitution enregistrée"
    if texte.startswith("🔓 Réception clôturée"):
        return "reception_cloturee", "Réception clôturée"
    if texte.startswith("↩️ Sortie annulée"):
        return "reouverture", "Sortie annulée — dossier rouvert"
    return "journal", "Journal atelier"


def _evenement(dossier, typ, date, titre, texte="", par="", date_source="", identifiant="", **extra):
    date = _date(date)
    if not date:
        return None
    return {"id": identifiant or "%s:%s:%s" % (dossier, typ, date), "date": date, "genre": "atelier", "type": typ,
            "titre": titre, "texte": _texte(texte), "par": _texte(par, 140), "source": dossier, "dossier": dossier,
            "doctype": DOCTYPE, "date_source": date_source, **extra}


def _jalon(nom, champ, valeur, etat, source, identifiant=""):
    if champ == "date_reception":
        titre = "Prise en charge enregistrée"
        if "tache_origine" in etat:
            titre = "Reprise chez le client enregistrée" if etat.get("tache_origine") else "Dépôt à l’atelier enregistré"
        return _evenement(nom, "prise_en_charge", valeur, titre, date_source=source, identifiant=identifiant)
    if champ == "date_cloture_reception":
        return _evenement(nom, "reception_cloturee", valeur, "Réception clôturée",
                          "Clôture administrative de la réception ; ne donne pas l’heure exacte d’arrivée au magasin.",
                          date_source=source, identifiant=identifiant)
    if champ == "date_reparee":
        return _evenement(nom, "reparation_terminee", valeur, "Dossier enregistré comme réparé",
                          date_source=source, identifiant=identifiant)
    typ, titre = _sortie(etat)
    return _evenement(nom, typ, valeur, titre, date_source=source, identifiant=identifiant)


def _changements(version):
    try:
        donnees = json.loads(version.get("data")) if isinstance(version.get("data"), str) else version.get("data")
    except (ValueError, TypeError):
        return {}
    if not isinstance(donnees, dict):
        return {}
    return {c[0]: (c[1], c[2]) for c in donnees.get("changed") or []
            if isinstance(c, (list, tuple)) and len(c) >= 3 and c[0] in CHAMPS}


def _journal_versions(nom, versions):
    changements = [(v, _changements(v)) for v in sorted(versions, key=lambda v: str(v.get("creation") or ""))]
    etat = {}
    for _, champs in changements:
        for champ, (avant, _) in champs.items():
            etat.setdefault(champ, avant)
    out = []
    for version, champs in changements:
        avant = dict(etat)
        # L'ancien champ est lui-même une trace : il peut être effacé lors d'une réouverture.
        for champ in DATES_JALONS:
            if champ in champs and champs[champ][0]:
                out.append(_jalon(nom, champ, champs[champ][0], avant, "version:" + champ))
        etat.update({champ: valeurs[1] for champ, valeurs in champs.items()})
        for champ in DATES_JALONS:
            if champ in champs and champs[champ][1]:
                out.append(_jalon(nom, champ, champs[champ][1], etat, "version:" + champ))
        statut_avant, statut_apres = champs.get("statut", (None, None))
        titre = ""
        if statut_avant == "Rendue au client" and statut_apres and statut_apres != "Rendue au client":
            titre = "Sortie annulée — dossier rouvert"
        elif statut_apres == "Réception en cours" and statut_avant and statut_avant != statut_apres:
            titre = "Réception rouverte"
        elif champs.get("date_reparee", (None, None))[0] and champs["date_reparee"][1] is None:
            titre = "Réparation remise en cours"
        if titre:
            out.append(_evenement(nom, "reouverture", version.get("creation"), titre,
                                  par=version.get("owner"), date_source="version", identifiant="version:" + str(version.get("name"))))
    return [e for e in out if e]


def _taches_dossier(dossier, taches):
    out = []
    for t in taches:
        roles = [role for champ, role in LIENS_TACHES.items() if dossier.get(champ) == t.get("name")]
        if not roles and t.get("machine_reparation") == dossier["name"]:
            roles = ["reparation"]
        for role in roles:
            out.append({"name": t["name"], "role": role, "statut": t.get("status") or "", "date": _date(t.get("starts_on")),
                        "type": t.get("custom_type_dintervention") or "", "employe": t.get("custom_employé") or "",
                        "rapport": _texte(t.get("rapport_visite")), "sujet": _texte(t.get("subject")),
                        "raison_annulation": _texte(t.get("raison_annulation")), "commande": t.get("commande_client") or "",
                        "photos_avant": list(_urls(t.get("liste_photos_avant"))),
                        "photos_apres": list(_urls(t.get("liste_photos_apres")))})
    return out


def _associer_tache(evenement, dossier, taches):
    """Une seule tâche visible, et uniquement le jalon courant, peut recevoir la date du dossier."""
    typ = evenement["type"]
    champ, role = {"reparation_terminee": ("date_reparee", "reparation"),
                   "restitution": ("date_rendue", "livraison"), "demontage": ("date_rendue", "demontage")}.get(typ, (None, None))
    if not champ or not _proches(evenement["date"], dossier.get(champ)):
        return
    candidats = [t for t in taches if t["role"] == role and t["statut"] == "Completed"]
    if len(candidats) == 1:
        evenement["tache"] = candidats[0]["name"]


def assembler(dossiers, taches=(), commentaires=(), versions=()):
    """Compose le contrat du panneau à partir des seules lignes déjà autorisées. PURE."""
    resultat = {"autorise": True, "dossiers": [], "evenements": [], "taches": {}, "note_historique": NOTE_HISTORIQUE}
    for original in dossiers:
        dossier = {champ: original.get(champ) for champ in CHAMPS}
        nom = dossier["name"]
        for champ in DATES_JALONS + ("sms_pret_le", "toujours_la_le", "commentaire_suivi_le"):
            dossier[champ] = _date(dossier.get(champ))
        for champ in ("date_prevue", "date_livraison_prevue"):
            dossier[champ] = str(dossier.get(champ) or "")
        dossier["sans_reparation"] = cint(dossier.get("sans_reparation"))
        dossier["statut_libelle"] = _sortie(dossier)[1] if dossier.get("statut") == "Rendue au client" else dossier.get("statut") or ""
        dossier["taches"] = _taches_dossier(dossier, taches)
        dossier["photos"] = []
        photos_vues = set()

        def photo(url, libelle, doctype=DOCTYPE, source=nom):
            if url not in photos_vues and list(_urls(url)):
                photos_vues.add(url)
                dossier["photos"].append({"url": url, "libelle": libelle, "doctype": doctype, "source": source})

        for champ, libelle in (("photo_arrivee", "Photo de prise en charge"), ("photo_post_it", "Identification au magasin")):
            if dossier.get(champ):
                photo(dossier[champ], libelle)
        for t in dossier["taches"]:
            resultat["taches"].setdefault(t["name"], []).append({"dossier": nom, "role": t["role"], "statut": dossier["statut"]})
            for moment in ("avant", "apres"):
                for url in t["photos_" + moment]:
                    photo(url, "%s — %s intervention" % (t["role"].capitalize(), "avant" if moment == "avant" else "après"), TACHE, t["name"])
        if dossier.get("photo_remise"):
            photo(dossier["photo_remise"], "Photo de remise")

        journal = []
        for c in commentaires:
            if c.get("reference_name") != nom:
                continue
            texte = _texte(c.get("content"))
            typ, titre = _type_commentaire(texte)
            e = _evenement(nom, typ, c.get("creation"), titre, texte, c.get("owner"), "commentaire", "commentaire:" + str(c.get("name")))
            if e and texte:
                journal.append(e)
        syntheses = [_jalon(nom, champ, dossier.get(champ), dossier, "champ:" + champ) for champ in DATES_JALONS]
        if dossier.get("sms_pret_le"):
            syntheses.append(_evenement(nom, "sms", dossier["sms_pret_le"], "SMS « machine prête » enregistré",
                                        "Date enregistrée sur le dossier ; contenu non retrouvé dans le journal.", date_source="champ:sms_pret_le"))
        if dossier.get("commentaire_suivi") and dossier.get("commentaire_suivi_le"):
            syntheses.append(_evenement(nom, "suivi", dossier["commentaire_suivi_le"], "Note de suivi atelier",
                                        dossier["commentaire_suivi"], dossier.get("commentaire_suivi_par"), "champ:commentaire_suivi_le"))
        syntheses += _journal_versions(nom, [v for v in versions if v.get("docname") == nom])
        for e in syntheses:
            if not e:
                continue
            if any((j["type"] == e["type"] or {j["type"], e["type"]} <= TYPES_SORTIE)
                   and (j["date"] == e["date"] or (j["date_source"] == "commentaire" and _proches(j["date"], e["date"])))
                   for j in journal):
                continue
            journal.append(e)
        for e in journal:
            # Les commentaires de sortie gardent leur contenu, et le mode n'est précisé que pour la sortie courante.
            if e["type"] == "restitution" and _proches(e["date"], dossier.get("date_rendue")):
                e["type"], e["titre"] = _sortie(dossier)
            _associer_tache(e, dossier, dossier["taches"])
        resultat["evenements"].extend(journal)
        resultat["dossiers"].append(dossier)
    resultat["evenements"].sort(key=lambda e: (e["date"], e["id"]), reverse=True)
    return resultat


def get_atelier(client):
    """Lecture liée au client ; les permissions natives du dossier ne sont jamais élargies par l'historique."""
    vide = {"autorise": False, "dossiers": [], "evenements": [], "taches": {}, "note_historique": NOTE_HISTORIQUE}
    if not client or not frappe.has_permission("Customer", ptype="read", doc=client):
        return vide
    if not frappe.has_permission(DOCTYPE, ptype="read"):
        return vide
    dossiers = frappe.get_list(DOCTYPE, filters={"client": client}, fields=CHAMPS,
                                order_by="date_reception desc, name desc", limit_page_length=0)
    dossiers = [d for d in dossiers if d.get("client") == client
                and frappe.has_permission(DOCTYPE, ptype="read", doc=d["name"])]
    if not dossiers:
        return {**vide, "autorise": True}
    noms = [d["name"] for d in dossiers]
    noms_taches = sorted({d[champ] for d in dossiers for champ in LIENS_TACHES if d.get(champ)})
    taches = []
    if frappe.has_permission(TACHE, ptype="read"):
        taches = frappe.get_list(TACHE, filters={"custom_client": client},
                                or_filters={"machine_reparation": ["in", noms], "name": ["in", noms_taches or [""]]},
                                fields=CHAMPS_TACHES, order_by="starts_on desc", limit_page_length=0)
        taches = [t for t in taches if t.get("custom_client") == client
                  and frappe.has_permission(TACHE, ptype="read", doc=t["name"])]
    commentaires = frappe.get_all("Comment", filters={"reference_doctype": DOCTYPE, "reference_name": ["in", noms],
                                                       "comment_type": ["in", ["Comment", "Info"]]},
                                  fields=["name", "reference_name", "content", "creation", "owner"],
                                  order_by="creation desc", limit_page_length=0)
    versions = frappe.get_all("Version", filters={"ref_doctype": DOCTYPE, "docname": ["in", noms]},
                              fields=["name", "docname", "creation", "owner", "data"], order_by="creation asc", limit_page_length=0)
    return assembler(dossiers, taches, commentaires, versions)
