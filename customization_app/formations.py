"""Formations des techniciens et constructions « pour apprendre » (demande de Wassim, 12/12/2026).

Ses mots : « ajouter deux trucs dans tâche de travail, formation et construction machine, mais d'une façon manuelle :
c'est moi qui la demande dans suivi d'activité. Pour les formations je veux paramétrer soit Jamel soit Sadok, qui font
des formations par quinzaine ; une formation peut durer de 2-3 h jusqu'à toute la journée. Lorsqu'il fait une formation
il la fait pour les deux techniciens en même temps ; ou même dans construction on peut mettre un technicien ou les deux
en renfort pour une journée pour qu'ils apprennent. » Puis : « les formations et les constructions en formation se
clôturent comment ? Pour le formateur : le produit ou les points abordés ; pour les formés : qu'est-ce qu'ils ont
appris. »

UNE TÂCHE, PAS UN NOUVEL ÉCRAN. Une formation est une Tache de travail de type « Formation » : le formateur est
l'employé de la tâche, les techniciens formés sont « En renfort », cochés « Vient pour apprendre »
(`Tache Renfort.apprenant`). Une construction demandée ici est la tâche « Construction » habituelle
(construction_machine.py : photos, transformation, prime), avec les techniciens qui viennent apprendre en renfort,
cochés de la même façon. Le calendrier, « Ma journée », le renfort et l'app RDV les voient donc sans rien de plus.

- LA DEMANDE : onglet « Formations » du Suivi d'activité, responsable seulement (`demander`). Rien n'est créé tout
  seul : le réglage (Config Suivi Activite : formateurs, « une formation tous les N jours ») ne sert qu'au rappel
  « à planifier » et au formateur proposé — celui dont c'est le tour.
- L'APP RDV : pendant une formation ou une construction, meneur comme renfort ne sont pas « libres » ; le suivant
  libre de la liste prend leur rang pour la demi-journée (`portail_rdv_planning._sortants`). `apercu` le dit AVANT de
  créer, avec les rendez-vous déjà pris qui tomberaient pendant la formation.
- LA CLÔTURE : le formateur clôt la formation en notant le produit présenté ou les points abordés (le compte rendu de
  la tâche, obligatoire — `verifier_cloture`). Chaque technicien formé note ce qu'il a appris (`noter_appris`, sa
  ligne de renfort) depuis « Ma journée » ; l'onglet montre qui a répondu.
- LA PRIME : rien ne change. La prime de construction ne va qu'aux lignes de Config Prime → « Qui est payé » ; un
  technicien venu apprendre n'y figure pas. La main-d'œuvre ne regarde ni les formations ni les constructions.
"""
from __future__ import annotations

import datetime as _dt

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime

TYPE_FORMATION = "Formation"
TYPE_CONSTRUCTION = "Construction"
TYPES = (TYPE_FORMATION, TYPE_CONSTRUCTION)
DOCTYPE_TACHE = "Tache de travail"
DOCTYPE_RENFORT = "Tache Renfort"
CONFIG = "Config Suivi Activite"
CONFIG_RDV = "Config Portail RDV"
RYTHME_DEFAUT = 15
DUREE_JOURNEE = "Journée entière"
DUREES = ("2 h", "3 h", "Matin", "Après-midi", DUREE_JOURNEE)
HEURE_JOURNEE = "08:30:00"            # l'atelier ouvre à 8 h 30 (comme la tâche Construction automatique)
JOURS_ATTENTE = 21                   # « ce que j'ai appris » reste demandé trois semaines
JOURS_LISTE = (60, 90)               # l'onglet : 60 jours en arrière, 90 en avant
ICONES = {TYPE_FORMATION: "🎓", TYPE_CONSTRUCTION: "🔧"}


# --------------------------------------------------------------------------- pur

def prochain_formateur(formateurs: list, dernier: str | None) -> str | None:
    """PURE. Celui dont c'est le tour : le suivant du dernier formateur dans la liste du réglage, sinon le premier."""
    formateurs = [f for f in formateurs if f]
    if not formateurs:
        return None
    if dernier in formateurs:
        return formateurs[(formateurs.index(dernier) + 1) % len(formateurs)]
    return formateurs[0]


def jour_ouvre(jour):
    """PURE. Le jour lui-même, ou le lundi si c'est un dimanche (atelier fermé)."""
    jour = getdate(jour)
    return jour + _dt.timedelta(days=1) if jour.weekday() == 6 else jour


def quinzaine(derniere, prevue, rythme: int, aujourdhui) -> dict:
    """PURE. Où en est le rythme. `derniere` : date de la dernière formation passée ; `prevue` : la prochaine déjà au
    calendrier. → {a_planifier, conseillee (date), jours (depuis la dernière), texte}."""
    rythme = cint(rythme) or RYTHME_DEFAUT
    aujourdhui = getdate(aujourdhui)
    if prevue:
        prevue = getdate(prevue)
        return {"a_planifier": False, "conseillee": prevue, "jours": None,
                "texte": "Prochaine formation prévue le %s." % prevue.strftime("%d/%m/%Y")}
    if not derniere:
        return {"a_planifier": True, "conseillee": jour_ouvre(aujourdhui), "jours": None,
                "texte": "Aucune formation encore : la première est à planifier."}
    derniere = getdate(derniere)
    jours = (aujourdhui - derniere).days
    conseillee = jour_ouvre(max(derniere + _dt.timedelta(days=rythme), aujourdhui))
    if jours >= rythme:
        return {"a_planifier": True, "conseillee": conseillee, "jours": jours,
                "texte": "Dernière formation il y a %d jours (rythme : tous les %d jours) : à planifier." % (jours, rythme)}
    return {"a_planifier": False, "conseillee": conseillee, "jours": jours,
            "texte": "Dernière formation il y a %d jour%s ; la prochaine vers le %s."
                     % (jours, "s" if jours > 1 else "", conseillee.strftime("%d/%m/%Y"))}


def horaires(jour, duree: str, heure, fenetres: dict) -> tuple:
    """PURE. (début, fin, toute la journée) d'une demande. `fenetres` : les plages de l'app RDV
    ({"matin": ("10:00:00", "13:00:00"), "apres_midi": (…)}) — « Matin » et « Après-midi » sont ces plages-là, pour
    que la formation prenne exactement la demi-journée que l'app libère."""
    jour = getdate(jour)

    def a(h):
        h = str(h)
        return _dt.datetime.combine(jour, _dt.time(int(h[:2]), int(h[3:5])))
    if duree == DUREE_JOURNEE:
        return a(HEURE_JOURNEE), a(fenetres["apres_midi"][1]), True
    if duree == "Matin":
        return a(fenetres["matin"][0]), a(fenetres["matin"][1]), False
    if duree == "Après-midi":
        return a(fenetres["apres_midi"][0]), a(fenetres["apres_midi"][1]), False
    heures = {"2 h": 2, "3 h": 3}.get(duree)
    if not heures:
        raise ValueError("durée inconnue : %s" % duree)
    debut = a(heure or fenetres["matin"][0])
    return debut, debut + _dt.timedelta(hours=heures), False


def titre_calendrier(type_tache: str, sujet: str, meneur: str, apprenants: list) -> str:
    """PURE. Le texte de la tuile du calendrier (champ `titre`)."""
    lignes = ["Atelier", "%s %s : %s" % (ICONES[type_tache], type_tache, sujet or "—"), meneur]
    if apprenants:
        lignes.append("avec " + ", ".join(apprenants))
    return "\n".join(lignes)


# --------------------------------------------------------------------------- réglage

def config() -> dict:
    """{formateurs: [employés], rythme}. Un Single existant n'a pas de ligne pour un champ ajouté après coup."""
    v = frappe.db.get_singles_dict(CONFIG) or {}
    formateurs = [f for f in (v.get("formation_formateur_1"), v.get("formation_formateur_2")) if f]
    return {"formateurs": list(dict.fromkeys(formateurs)), "rythme": cint(v.get("formation_rythme_jours")) or RYTHME_DEFAUT}


def _responsable():
    from customization_app import suivi_activite as SA

    if not SA.est_responsable():
        frappe.throw(_("Seul le responsable du Suivi d’activité demande une formation ou une construction."),
                     frappe.PermissionError)


def _noms(employes) -> dict:
    employes = [e for e in set(employes) if e]
    if not employes:
        return {}
    return dict(frappe.get_all("Employee", filters={"name": ["in", employes]}, fields=["name", "employee_name"],
                               as_list=True))


def completer_equipe(equipe: list, actifs: dict, exclus=()) -> list:
    """L'équipe technique dans son ordre, puis les autres employés actifs ({identifiant: nom}) par ordre alphabétique.
    `exclus` : ceux qui ne sont pas du personnel de la maison (partenaire), jamais proposés."""
    equipe = list(dict.fromkeys(e for e in equipe if e and e not in exclus))
    return equipe + sorted((e for e in actifs if e not in equipe and e not in exclus), key=lambda e: (actifs[e] or e).lower())


def _equipe_rdv():
    """(config de l'app RDV, la liste de ses techniciens dans l'ordre, les N premiers)."""
    from customization_app import portail_rdv_planning as PL

    cfg = frappe.db.get_singles_dict(CONFIG_RDV) or {}
    liste = PL._liste_employes(cfg)
    return cfg, liste, liste[:PL._nb_actifs(cfg, liste)]


def _apprenants_actifs() -> bool:
    return frappe.db.has_column(DOCTYPE_RENFORT, "apprenant")


# --------------------------------------------------------------------------- lecture

def _lignes(debut, fin, employe: str | None = None) -> list:
    """Les formations, et les constructions où quelqu'un vient apprendre, entre deux dates — annulées exclues.
    `employe` : seulement celles où il est meneur ou en renfort."""
    if not _apprenants_actifs():
        return []
    taches = frappe.db.sql(f"""
        SELECT t.name, t.custom_type_dintervention AS type, t.custom_choix_du_staff AS meneur, t.starts_on, t.ends_on,
               t.`toute_la_journée` AS jour_entier, t.status, t.subject, t.rapport_visite
        FROM `tab{DOCTYPE_TACHE}` t
        WHERE t.status != 'Cancelled' AND t.starts_on >= %(debut)s AND t.starts_on < DATE_ADD(%(fin)s, INTERVAL 1 DAY)
          AND (t.custom_type_dintervention = %(formation)s
               OR (t.custom_type_dintervention = %(construction)s AND EXISTS (
                     SELECT 1 FROM `tab{DOCTYPE_RENFORT}` r WHERE r.parent = t.name AND r.parenttype = %(dt)s
                       AND r.parentfield = 'renfort' AND r.apprenant = 1)))
        ORDER BY t.starts_on
    """, {"debut": str(debut), "fin": str(fin), "formation": TYPE_FORMATION, "construction": TYPE_CONSTRUCTION,
          "dt": DOCTYPE_TACHE}, as_dict=True)
    if not taches:
        return []
    renforts = frappe.get_all(DOCTYPE_RENFORT, filters={"parent": ["in", [t.name for t in taches]], "parenttype": DOCTYPE_TACHE,
                                                        "parentfield": "renfort"},
                              fields=["parent", "employe", "apprenant", "appris", "appris_le"], order_by="idx")
    noms = _noms([t.meneur for t in taches] + [r.employe for r in renforts])
    par_tache = {}
    for r in renforts:
        par_tache.setdefault(r.parent, []).append(r)
    out = []
    for t in taches:
        equipe = par_tache.get(t.name, [])
        if employe and employe != t.meneur and employe not in [r.employe for r in equipe]:
            continue
        out.append({
            "tache": t.name, "type": t.type, "icone": ICONES.get(t.type, ""), "date": str(t.starts_on)[:10],
            "debut": str(t.starts_on)[11:16], "fin": str(t.ends_on)[11:16] if t.ends_on else "",
            "jour_entier": bool(cint(t.jour_entier)), "statut": t.status, "faite": t.status == "Completed",
            "meneur": t.meneur, "meneur_nom": noms.get(t.meneur) or t.meneur, "sujet": t.subject or "",
            "points": t.rapport_visite or "",
            "apprenants": [{"employe": r.employe, "nom": noms.get(r.employe) or r.employe, "appris": r.appris or "",
                            "appris_le": str(r.appris_le)[:16] if r.appris_le else ""}
                           for r in equipe if cint(r.apprenant)],
            "autres": [noms.get(r.employe) or r.employe for r in equipe if not cint(r.apprenant)],
        })
    return out


@frappe.whitelist()
def contexte():
    """Tout l'onglet « Formations » du Suivi d'activité."""
    from customization_app import portail_rdv_planning as PL
    from customization_app import suivi_activite as SA

    responsable = SA.est_responsable()
    moi = SA.employe_de()
    if not responsable and not moi:
        frappe.throw(_("Accès réservé."), frappe.PermissionError)
    aujourdhui = getdate()
    lignes = _lignes(aujourdhui - _dt.timedelta(days=JOURS_LISTE[0]), aujourdhui + _dt.timedelta(days=JOURS_LISTE[1]),
                     None if responsable else moi)
    formations = [l for l in lignes if l["type"] == TYPE_FORMATION]
    passees = [l for l in formations if l["faite"] or getdate(l["date"]) < aujourdhui]
    a_venir = [l for l in formations if not l["faite"] and getdate(l["date"]) >= aujourdhui]
    cfg = config()
    derniere = passees[-1] if passees else None
    # Une formation clôturée avant sa date compte comme faite aujourd'hui (jamais un nombre de jours négatif).
    etat = quinzaine(derniere and min(getdate(derniere["date"]), aujourdhui), a_venir and a_venir[0]["date"],
                     cfg["rythme"], aujourdhui)
    _cfg_rdv, liste_rdv, premiers = _equipe_rdv()
    try:
        from customization_app import construction_machine as CM
        constructeur, aides = CM.equipe()
    except Exception:
        constructeur, aides = None, []          # Config Prime absent : la demande de construction le dira
    formateurs = cfg["formateurs"]
    connus = list(dict.fromkeys(formateurs + liste_rdv + ([constructeur] if constructeur else []) + list(aides)))
    # Tout employé actif peut être formé ou former (Wassim, 12/12/2026 : « je ne vois pas tous les employés, Salma
    # par exemple ») : l'équipe technique d'abord, dans son ordre, puis les autres par ordre alphabétique.
    from customization_app import sous_traitant as ST

    # Le partenaire sous-traitant a une fiche Employé pour ses tâches : ce n'est pas quelqu'un de la maison à former.
    # Le partenaire non plus (Wassim, 12/12/2026 : « Economic Aqua Solution, on la retire »).
    from customization_app import partenaire_clients as PC

    partenaires = PC.employes_partenaires()
    actifs = {e: r.employee_name for e, r in SA.employes_actifs().items() if e in connus or not ST.est_sous_traitant(e)}
    noms = {**actifs, **_noms(connus)}
    connus = completer_equipe(connus, actifs, partenaires)
    return {
        "peut_demander": responsable,
        "pret": _apprenants_actifs() and TYPE_FORMATION in (
            frappe.get_meta(DOCTYPE_TACHE).get_field("custom_type_dintervention").options or "").split("\n"),
        "rythme": cfg["rythme"],
        "quinzaine": {**etat, "conseillee": str(etat["conseillee"])},
        "formateurs": [{"name": e, "employee_name": noms.get(e) or e} for e in formateurs],
        "formateur_propose": prochain_formateur(formateurs, derniere and derniere["meneur"]),
        "employes": [{"name": e, "employee_name": noms.get(e) or e} for e in connus],
        # « il la fait pour les deux techniciens en même temps » : les premiers de l'app RDV, sans les formateurs
        "techniciens": [e for e in premiers if e not in formateurs],
        "constructeur": constructeur,
        "demain": str(jour_ouvre(aujourdhui + _dt.timedelta(days=1))),
        "durees": list(DUREES),
        "plages": {d: [h[:5] for h in v] for d, v in PL.fenetres().items()},
        "a_venir": [l for l in lignes if not l["faite"] and getdate(l["date"]) >= aujourdhui],
        "passees": [l for l in reversed(lignes) if l["faite"] or getdate(l["date"]) < aujourdhui],
    }


def _lire_demande(type_tache, date, duree, heure, meneur, apprenants):
    from customization_app import portail_rdv_planning as PL

    if type_tache not in TYPES:
        frappe.throw(_("Type inconnu : {0}.").format(type_tache))
    if duree not in DUREES:
        frappe.throw(_("Durée inconnue : {0}.").format(duree))
    if not date or getdate(date) < getdate():
        frappe.throw(_("Choisissez une date à partir d’aujourd’hui."))
    if not meneur:
        frappe.throw(_("Qui donne la formation ?") if type_tache == TYPE_FORMATION else _("Qui construit la machine ?"))
    apprenants = [e for e in dict.fromkeys(frappe.parse_json(apprenants) if isinstance(apprenants, str) else (apprenants or []))
                  if e and e != meneur]
    if type_tache == TYPE_FORMATION and not apprenants:
        frappe.throw(_("Cochez au moins une personne à former."))
    debut, fin, jour_entier = horaires(date, duree, heure, PL.fenetres())
    return debut, fin, jour_entier, apprenants


@frappe.whitelist()
def apercu(type_tache, date, duree, meneur, apprenants=None, heure=None):
    """Avant de créer : ce que la demande change pour l'app RDV ce jour-là, et les rendez-vous déjà pris qui tombent
    dedans. → {quand, rdv: {matin: [noms], apres_midi: [noms]}, habituels: [noms], conflits: [textes], absents}."""
    from customization_app import portail_rdv_planning as PL

    _responsable()
    debut, fin, jour_entier, apprenants = _lire_demande(type_tache, date, duree, heure, meneur, apprenants)
    jour = debut.date()
    cfg, liste, premiers = _equipe_rdv()
    pris = [meneur] + apprenants
    tout_le_monde = list(dict.fromkeys(liste + pris))
    noms = _noms(tout_le_monde)
    taches = PL._taches_periode(tout_le_monde, jour, jour)
    conges = PL._jours_conges(tout_le_monde, jour, jour)
    # Les rendez-vous chez un client que ces employés ont déjà pendant la demande.
    conflits = []
    for e in pris:
        entree = taches.get((e, jour)) or {}
        # une tâche à cheval sur les deux plages figure dans les deux listes : on la compte une fois
        deja = {(d, f) for demi in PL.DEMIS for d, f in entree.get(demi) or [] if jour_entier or (d < fin and f > debut)}
        if (e, jour) in conges or PL._est_absent(entree):
            conflits.append(_("{0} est noté absent ce jour-là (congé ou récupération).").format(noms.get(e) or e))
        elif deja or (jour_entier and entree.get("jour_entier")):
            conflits.append(_("{0} a déjà {1} tâche(s) au calendrier pendant ce temps : à déplacer ou à confier à un autre.")
                            .format(noms.get(e) or e, len(deja) or 1))
    # La demande simulée dans le calendrier du jour : qui l'app RDV fera sortir, par demi-journée.
    for e in pris:
        entree = taches.setdefault((e, jour), {"matin": [], "apres_midi": [], "secteurs": {"matin": set(), "apres_midi": set()},
                                               "gouvernorats": set(), "jour_entier": False, "sorti": False,
                                               "absent": False, "pris": set()})
        if jour_entier:
            entree["jour_entier"] = True
            entree["absent"] = True          # comme `_taches_periode` : journée entière sans client = il ne sort pas
            continue
        for demi, (h_debut, h_fin) in PL.fenetres().items():
            ws, we = get_datetime("%s %s" % (jour, h_debut)), get_datetime("%s %s" % (jour, h_fin))
            if debut < we and fin > ws:
                entree.setdefault("pris", set()).add(demi)
    rdv = {}
    if jour.weekday() != 6 and not PL._deborder(cfg):
        # `_sortants` complète le groupe avec un technicien pris quand aucun remplaçant n'est libre (il garde ses
        # heures restantes) : ici on ne nomme que ceux à qui l'app peut vraiment donner la demi-journée.
        rdv = {demi: [noms.get(e) or e for e in PL._sortants(cfg, liste, taches, jour, conges, demi)
                      if not PL._pris(taches.get((e, jour)), demi)] for demi in PL.DEMIS}
    return {
        "quand": (_("toute la journée") if jour_entier else "%s → %s" % (debut.strftime("%H:%M"), fin.strftime("%H:%M"))),
        "habituels": [noms.get(e) or e for e in premiers],
        "rdv": rdv,
        "passer_au_suivant": bool(PL._deborder(cfg)),
        "dimanche": jour.weekday() == 6,
        "conflits": conflits,
    }


# --------------------------------------------------------------------------- écriture

@frappe.whitelist(methods=["POST"])
def demander(type_tache, date, duree, meneur, apprenants=None, sujet=None, heure=None, machine=None, quantite=None,
             activite=None):
    """Crée la tâche du calendrier : formation (formateur + techniciens formés) ou construction (constructeur +
    techniciens venus apprendre). Responsable du Suivi d'activité seulement.
    `activite` : l'activité du Suivi d'activité à laquelle la tâche est rattachée dès sa création (activite_taches)."""
    _responsable()
    if activite:
        from customization_app import activite_taches as AT
        activite = AT.verifier_activite(activite)
    debut, fin, jour_entier, apprenants = _lire_demande(type_tache, date, duree, heure, meneur, apprenants)
    sujet = (sujet or "").strip()
    if type_tache == TYPE_FORMATION and not sujet:
        frappe.throw(_("Indiquez le sujet de la formation (le produit, la machine, le geste)."))
    noms = _noms([meneur] + apprenants)
    renforts = [{"employe": e, "apprenant": 1} for e in apprenants]
    valeurs = {"activite": activite} if activite else {}
    if type_tache == TYPE_CONSTRUCTION:
        from customization_app import construction_machine as CM

        # L'aide habituelle du constructeur (celui qui fait la transformation) reste dans l'équipe, sans apprendre.
        try:
            _chef, aides = CM.equipe()
        except Exception:
            aides = []
        renforts = [{"employe": e} for e in aides if e != meneur and e not in apprenants] + renforts
        if machine:
            if not frappe.db.exists("Item", machine):
                frappe.throw(_("Article inconnu : {0}.").format(machine))
            valeurs[CM.CHAMP_MACHINES] = CM.texte_machines({machine: flt(quantite) or 1})
            sujet = sujet or machine
        note = _("🔧 Construction : {0}").format(sujet or _("machine pour le stock"))
        if apprenants:
            note += _(" — {0} en renfort pour apprendre").format(", ".join(noms.get(e) or e for e in apprenants))
    else:
        note = _("🎓 Formation : {0} — par {1}, pour {2}").format(
            sujet, noms.get(meneur) or meneur, ", ".join(noms.get(e) or e for e in apprenants))
    tache = frappe.get_doc({
        "doctype": DOCTYPE_TACHE,
        "custom_type_dintervention": type_tache,
        "custom_choix_du_staff": meneur,
        "dans_local": "Oui",
        "starts_on": debut,
        "ends_on": fin,
        "toute_la_journée": 1 if jour_entier else 0,
        "status": "Open",
        "subject": note,
        "titre": titre_calendrier(type_tache, sujet, noms.get(meneur) or meneur, [noms.get(e) or e for e in apprenants]),
        "renfort": renforts,
        **valeurs,
    })
    tache.flags.duree_fixee = True
    tache.flags.ignore_permissions = True
    tache.insert()
    return {"tache": tache.name, "date": str(debut.date())}


def _ligne_apprenant(tache: str, employe: str):
    return frappe.db.get_value(DOCTYPE_RENFORT, {"parent": tache, "parenttype": DOCTYPE_TACHE, "parentfield": "renfort",
                                                 "employe": employe, "apprenant": 1}, ["name", "appris"], as_dict=True)


@frappe.whitelist(methods=["POST"])
def noter_appris(tache, texte, employe=None):
    """Le technicien formé note ce qu'il a appris — sur SA ligne. Le responsable peut le noter pour lui (`employe`)."""
    from customization_app import suivi_activite as SA

    texte = (texte or "").strip()
    if len(texte) < 3:
        frappe.throw(_("Écrivez en une ou deux phrases ce que vous avez appris."))
    moi = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")
    if employe and employe != moi:
        if not SA.est_responsable():
            frappe.throw(_("Chacun note ce qu’il a appris lui-même."), frappe.PermissionError)
    else:
        employe = moi
    ligne = _ligne_apprenant(tache, employe) if employe else None
    if not ligne:
        frappe.throw(_("Vous n’êtes pas noté parmi les personnes formées sur cette tâche."), frappe.PermissionError)
    frappe.db.set_value(DOCTYPE_RENFORT, ligne.name, {"appris": texte[:2000], "appris_le": now_datetime()},
                        update_modified=False)
    nom = frappe.db.get_value("Employee", employe, "employee_name") or employe
    frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": DOCTYPE_TACHE,
                    "reference_name": tache,
                    "content": _("🎓 {0} — ce que j’ai appris : {1}").format(
                        frappe.utils.escape_html(nom), frappe.utils.escape_html(texte[:2000]))}).insert(ignore_permissions=True)
    # Formation rattachée à une activité du Suivi d'activité : ce qui a été appris y revient en note.
    from customization_app import activite_taches as AT
    AT.noter_appris(tache, nom, texte)
    return {"tache": tache, "employe": employe}


# --------------------------------------------------------------------------- Ma journée

def pour_ma_journee(taches: list, employe: str | None) -> dict:
    """{tâche: {apprenant: True, appris: texte}} pour les tâches du jour où `employe` vient apprendre."""
    if not employe or not taches or not _apprenants_actifs():
        return {}
    lignes = frappe.get_all(DOCTYPE_RENFORT, filters={"parent": ["in", list(taches)], "parenttype": DOCTYPE_TACHE,
                                                      "parentfield": "renfort", "employe": employe, "apprenant": 1},
                            fields=["parent", "appris"])
    return {l.parent: {"apprenant": True, "appris": l.appris or ""} for l in lignes}


def en_attente(employe: str | None, maintenant=None) -> list:
    """Les formations et constructions déjà commencées (trois semaines au plus) où `employe` n'a pas encore noté ce
    qu'il a appris — le bandeau de « Ma journée »."""
    if not employe or not _apprenants_actifs():
        return []
    maintenant = get_datetime(maintenant) if maintenant else now_datetime()
    rows = frappe.db.sql(f"""
        SELECT t.name AS tache, t.custom_type_dintervention AS type, t.starts_on, t.subject, t.custom_choix_du_staff AS meneur
        FROM `tab{DOCTYPE_RENFORT}` r JOIN `tab{DOCTYPE_TACHE}` t ON t.name = r.parent
        WHERE r.parenttype = %(dt)s AND r.parentfield = 'renfort' AND r.employe = %(e)s AND r.apprenant = 1
          AND IFNULL(r.appris, '') = '' AND t.status != 'Cancelled'
          AND t.starts_on <= %(m)s AND t.starts_on >= %(depuis)s
        ORDER BY t.starts_on
    """, {"dt": DOCTYPE_TACHE, "e": employe, "m": maintenant, "depuis": maintenant - _dt.timedelta(days=JOURS_ATTENTE)},
        as_dict=True)
    noms = _noms([r.meneur for r in rows])
    return [{"tache": r.tache, "type": r.type, "icone": ICONES.get(r.type, ""), "date": str(r.starts_on)[:10],
             "sujet": r.subject or "", "meneur": noms.get(r.meneur) or r.meneur} for r in rows]


# --------------------------------------------------------------------------- clôture

LIBELLE_RAPPORT = "Produit présenté ou points abordés pendant la formation"


def verifier_cloture(doc):
    """Au PASSAGE à Completed d'une formation (cloture_tache.verifier_photos_cloture) : c'est le formateur qui clôt,
    en notant le produit ou les points abordés. Un technicien formé ne clôt pas : il note ce qu'il a appris."""
    if doc.get("custom_type_dintervention") != TYPE_FORMATION:
        return
    moi = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")
    if moi and moi != doc.get("custom_choix_du_staff") and any(
            r.get("employe") == moi and cint(r.get("apprenant")) for r in (doc.get("renfort") or [])):
        frappe.throw(_("🎓 C’est le formateur qui clôture la formation. De votre côté, notez ce que vous avez appris "
                       "(bouton « ✍️ Ce que j’ai appris » de Ma journée)."), title=_("Formation"))
    if not (doc.get("rapport_visite") or "").strip():
        frappe.throw(_("🎓 Pour clôturer la formation, notez le produit présenté ou les points abordés "
                       "(champ du compte rendu)."), title=_("Points abordés manquants"))
