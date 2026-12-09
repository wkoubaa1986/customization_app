"""Évaluation de fin de trimestre : l'AUTONOMIE et la NOTE DE LA DIRECTION de la toile des comportements.

Sa demande du 09/12/2026 (recommandations acceptées par « ok ») :
- 10 jours avant la fin de chaque trimestre, chaque employé qui a une prime (Config Prime, mode autre que « Exclu »)
  reçoit une alerte (barre en haut du Desk, public/js/evaluation_trimestre_barre.js) qui ouvre son questionnaire :
  il se note de 1 à 10 sur ses 5 comportements (les 4 de la toile + l'autonomie) et note l'AUTONOMIE de 2 collègues
  tirés au sort — tirage équilibré : chacun note 2 collègues et chacun est noté par 2 collègues, jamais lui-même ;
- Néjib (la direction) reçoit la même alerte : il note de 1 à 10 les 5 comportements de chaque employé ;
- autonomie = 40 % la note de Néjib + 20 % sa propre note + 40 % la moyenne des 2 collègues ; une part manquante
  (questionnaire non rempli) est répartie sur celles reçues ;
- note de la direction = la moyenne des 5 notes que Néjib lui donne ;
- son auto-évaluation des 4 autres comportements est seulement montrée (écart entre ce qu'il pense et ce qu'il
  fait) : elle ne change aucune note ;
- les notes des collègues restent anonymes pour l'employé (aucun droit sur le doctype ; tout passe par ces
  méthodes) ; la direction voit tout ;
- non rempli à la fin du trimestre : « Non rempli », signalé à la direction.

Seuls les questionnaires « Rempli » comptent. `indicateurs_toile` donne à la toile (comportements.py) une ligne
pour l'axe « autonomie » et une pour l'axe « direction », par trimestre et sur l'année ; l'employé ne voit un
trimestre qu'une fois fini.
"""
from __future__ import annotations

import json
import random

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, format_date, get_last_day, getdate, now_datetime, nowdate

DOCTYPE = "Evaluation Comportement"
ENFANT = "Evaluation Comportement Note"
DIRECTION = "HR-EMP-00003"          # Nejib Koubaa, gérant : la direction qui note
JOURS_AVANT_FIN = 10
NOTE_MIN, NOTE_MAX = 1, 10
COLLEGUES = 2                       # collègues notés par chacun (et qui notent chacun)
LIEN_SOI, LIEN_COLLEGUE, LIEN_DIRECTION = "Lui-même", "Collègue", "Direction"
ROLE_EMPLOYE, ROLE_DIRECTION = "Employé", "Direction"
A_REMPLIR, REMPLI, NON_REMPLI = "À remplir", "Rempli", "Non rempli"
POIDS = {"direction": 0.4, "soi": 0.2, "collegues": 0.4}
MODE_EXCLU = "Exclu"
TRIMESTRES = ("Q1", "Q2", "Q3", "Q4")
NOMS_TRIMESTRES = {"Q1": "1er trimestre", "Q2": "2e trimestre", "Q3": "3e trimestre", "Q4": "4e trimestre"}
#: (clé, libellé, ce qu'on juge) — les 4 axes de la toile + l'autonomie
AXES = (
    ("discipline", "Discipline", "respecte les règles : caisse le jour même, pointage, procédures, rangement"),
    ("rapidite", "Rapidité d’exécution", "fait vite ce qu’on lui demande, sans relance"),
    ("a_temps", "Tâches à temps", "termine ses tâches à la date prévue"),
    ("qualite", "Qualité", "travail bien fait, clients contents, pas de reprise"),
    ("autonomie", "Autonomie", "avance seul, trouve les solutions, n’attend pas qu’on lui dise quoi faire"),
)
CLES = tuple(a for a, _l, _d in AXES)
AUTONOMIE = "autonomie"


# --------------------------------------------------------------------------- règles (PURES)

def trimestre_de(jour) -> str:
    return TRIMESTRES[(getdate(jour).month - 1) // 3]


def fin_du_trimestre(annee: int, trimestre: str):
    return getdate(get_last_day(f"{cint(annee)}-{TRIMESTRES.index(trimestre) * 3 + 3:02d}-01"))


def ouverture(annee: int, trimestre: str):
    """Le jour où l'évaluation s'ouvre : 10 jours avant la fin du trimestre."""
    return add_days(fin_du_trimestre(annee, trimestre), -JOURS_AVANT_FIN)


def tirage(employes, k: int = COLLEGUES, rng=None) -> dict:
    """PURE. {évaluateur: [collègues qu'il note]} : chacun note `k` collègues (au plus n − 1), jamais lui-même, et
    chacun est noté exactement autant de fois — un ordre tiré au sort, chacun note les `k` suivants (en boucle)."""
    ordre = list(dict.fromkeys(employes))
    (rng or random.SystemRandom()).shuffle(ordre)
    n = len(ordre)
    k = max(0, min(cint(k), n - 1))
    return {e: [ordre[(i + j) % n] for j in range(1, k + 1)] for i, e in enumerate(ordre)}


def moyenne(valeurs) -> float | None:
    v = [flt(x) for x in valeurs if x is not None]
    return flt(sum(v) / len(v), 2) if v else None


def note_autonomie(direction=None, soi=None, collegues=()) -> dict | None:
    """PURE. Sa règle : 40 % direction, 20 % lui-même, 40 % la moyenne des collègues ; une part absente est répartie
    sur les autres (poids ramenés à 100 %). None si aucune note. Notes sur 10 ; `sur_100` pour la toile."""
    parts = {"direction": direction, "soi": soi, "collegues": moyenne(collegues or ())}
    parts = {k: flt(v) for k, v in parts.items() if v is not None}
    if not parts:
        return None
    total = sum(POIDS[k] for k in parts)
    note = flt(sum(POIDS[k] * v for k, v in parts.items()) / total, 2)
    return {"note": note, "sur_100": flt(note * 100.0 / NOTE_MAX, 1), "parts": parts,
            "poids": {k: flt(POIDS[k] / total, 4) for k in parts}}


def note_direction(notes) -> dict | None:
    """PURE. La note de la direction : la moyenne des notes que la direction lui donne (sur 10)."""
    m = moyenne(notes)
    return None if m is None else {"note": m, "sur_100": flt(m * 100.0 / NOTE_MAX, 1)}


def verifier_notes(lignes: list[dict], recues: dict) -> dict:
    """PURE. `lignes` : [{"name", …}] du questionnaire ; `recues` : {name: note}. Toutes les lignes notées, chaque
    note entière de 1 à 10. → {name: note} ; lève ValueError sinon."""
    out = {}
    for l in lignes:
        v = recues.get(l["name"])
        if v in (None, ""):
            raise ValueError(_("Il manque une note."))
        try:
            n = int(str(v).strip())
        except ValueError:
            raise ValueError(_("Une note doit être un nombre entier de 1 à 10.")) from None
        if not NOTE_MIN <= n <= NOTE_MAX:
            raise ValueError(_("Une note doit être entre 1 et 10."))
        out[l["name"]] = n
    return out


def resultats_de(questionnaires: list[dict]) -> dict:
    """PURE. À partir des questionnaires d'un trimestre (seuls les « Rempli » comptent) :
    {employé noté: {autonomie, direction, auto: {axe: note}, direction_axes: {axe: note}, collegues: [notes]}}.
    `questionnaires` : [{"evaluateur", "role", "statut", "notes": [{"evalue", "lien", "axe", "note"}]}]."""
    par = {}

    def e(nom):
        return par.setdefault(nom, {"auto": {}, "direction_axes": {}, "collegues": [], "soi": None, "dir_autonomie": None})

    for q in questionnaires:
        if q.get("statut") != REMPLI:
            continue
        for n in q.get("notes") or []:
            note = cint(n.get("note"))
            if not NOTE_MIN <= note <= NOTE_MAX:
                continue
            x = e(n["evalue"])
            if n.get("lien") == LIEN_DIRECTION:
                x["direction_axes"][n["axe"]] = note
                if n["axe"] == AUTONOMIE:
                    x["dir_autonomie"] = note
            elif n.get("lien") == LIEN_SOI:
                x["auto"][n["axe"]] = note
                if n["axe"] == AUTONOMIE:
                    x["soi"] = note
            elif n.get("lien") == LIEN_COLLEGUE and n["axe"] == AUTONOMIE:
                x["collegues"].append(note)
    out = {}
    for nom, x in par.items():
        out[nom] = {"autonomie": note_autonomie(x["dir_autonomie"], x["soi"], x["collegues"]),
                    "direction": note_direction(x["direction_axes"].values()),
                    "auto": x["auto"], "direction_axes": x["direction_axes"], "collegues": x["collegues"]}
    return out


# --------------------------------------------------------------------------- lectures

def employes_evalues() -> list[str]:
    """Les employés qui ont une prime (Config Prime, mode autre que « Exclu »), actifs, avec un compte ; jamais la
    direction qui note."""
    if not frappe.db.exists("DocType", "Config Prime Employe"):
        return []
    emps = [r.employee for r in frappe.get_all("Config Prime Employe", filters={"parenttype": "Config Prime"},
                                                fields=["employee", "mode"]) if r.mode and r.mode != MODE_EXCLU]
    if not emps:
        return []
    actifs = frappe.get_all("Employee", filters={"name": ["in", emps], "status": "Active", "user_id": ["is", "set"]},
                            pluck="name", order_by="name")
    return [e for e in actifs if e != DIRECTION]


def _questionnaires(annee, trimestre) -> list[dict]:
    out = []
    for q in frappe.get_all(DOCTYPE, filters={"annee": cint(annee), "trimestre": trimestre},
                            fields=["name", "evaluateur", "evaluateur_nom", "role", "statut", "rempli_le", "utilisateur"]):
        q["notes"] = frappe.get_all(ENFANT, filters={"parent": q.name, "parenttype": DOCTYPE},
                                    fields=["name", "evalue", "evalue_nom", "lien", "axe", "note"], order_by="idx")
        out.append(q)
    return out


def _est_direction() -> bool:
    if "System Manager" in frappe.get_roles():
        return True
    if frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name") == DIRECTION:
        return True
    try:
        from customization_app import rapport_prime
        return bool(rapport_prime.voit_tout())
    except Exception:
        return False


def _users_direction() -> list[str]:
    """Qui reçoit les signalements : Néjib et les System Manager (hors comptes techniques)."""
    users = {frappe.db.get_value("Employee", DIRECTION, "user_id")}
    users |= set(frappe.get_all("Has Role", filters={"role": "System Manager", "parenttype": "User"}, pluck="parent"))
    actifs = frappe.get_all("User", filters={"name": ["in", [u for u in users if u] or [""]], "enabled": 1,
                                             "user_type": "System User"}, pluck="name")
    return sorted(u for u in actifs if u not in ("Administrator", "Guest") and not u.endswith(".local"))


def _prevenir(users, sujet, nom=None):
    for u in sorted(set(u for u in users if u)):
        frappe.get_doc({"doctype": "Notification Log", "for_user": u, "type": "Alert", "subject": sujet,
                        "document_type": DOCTYPE if nom else None, "document_name": nom}).insert(ignore_permissions=True)
        frappe.publish_realtime("evaluation_barre", {}, user=u, after_commit=True)


# --------------------------------------------------------------------------- ouverture et clôture

def ouvrir(annee=None, trimestre=None) -> list[str]:
    """Crée les questionnaires du trimestre (un par employé + celui de la direction), avec le tirage des collègues.
    Idempotent : rien de neuf s'ils existent déjà."""
    aujourd_hui = getdate(nowdate())
    annee = cint(annee) or aujourd_hui.year
    trimestre = trimestre or trimestre_de(aujourd_hui)
    if frappe.db.exists(DOCTYPE, {"annee": annee, "trimestre": trimestre}):
        return []
    evalues = employes_evalues()
    if not evalues:
        return []
    noms = dict(frappe.get_all("Employee", filters={"name": ["in", evalues + [DIRECTION]]},
                               fields=["name", "employee_name"], as_list=True))
    users = dict(frappe.get_all("Employee", filters={"name": ["in", evalues + [DIRECTION]]},
                                fields=["name", "user_id"], as_list=True))
    limite = fin_du_trimestre(annee, trimestre)
    tire = tirage(evalues)
    crees = []

    def creer(evaluateur, role, lignes):
        doc = frappe.get_doc({"doctype": DOCTYPE, "annee": annee, "trimestre": trimestre, "evaluateur": evaluateur,
                              "evaluateur_nom": noms.get(evaluateur), "utilisateur": users.get(evaluateur),
                              "role": role, "statut": A_REMPLIR, "date_limite": limite,
                              "notes": [{"evalue": ev, "evalue_nom": noms.get(ev), "lien": lien, "axe": axe}
                                        for ev, lien, axe in lignes]})
        doc.insert(ignore_permissions=True)
        crees.append(doc.name)

    for e in evalues:
        creer(e, ROLE_EMPLOYE, [(e, LIEN_SOI, axe) for axe in CLES]
              + [(c, LIEN_COLLEGUE, AUTONOMIE) for c in tire.get(e, [])])
    if users.get(DIRECTION):
        creer(DIRECTION, ROLE_DIRECTION, [(e, LIEN_DIRECTION, axe) for e in evalues for axe in CLES])
    sujet = (f"📝 Évaluation du {NOMS_TRIMESTRES[trimestre]} {annee} à remplir avant le "
             f"{format_date(limite, 'dd/MM/yyyy')}")
    _prevenir([users.get(e) for e in evalues] + [users.get(DIRECTION)], sujet)
    return crees


def cloturer(aujourd_hui=None) -> list[str]:
    """Les questionnaires encore « À remplir » après leur date limite passent « Non rempli » ; la direction reçoit
    la liste, une fois par trimestre."""
    aujourd_hui = getdate(aujourd_hui or nowdate())
    echus = frappe.get_all(DOCTYPE, filters={"statut": A_REMPLIR, "date_limite": ["<", aujourd_hui]},
                           fields=["name", "annee", "trimestre", "evaluateur_nom"])
    par_trimestre = {}
    for q in echus:
        frappe.db.set_value(DOCTYPE, q.name, "statut", NON_REMPLI, update_modified=False)
        par_trimestre.setdefault((q.annee, q.trimestre), []).append(q.evaluateur_nom)
    for (annee, trimestre), qui in par_trimestre.items():
        _prevenir(_users_direction(), f"⚠️ Évaluation du {NOMS_TRIMESTRES[trimestre]} {annee} non remplie : "
                                      f"{', '.join(sorted(qui))}")
    return [q.name for q in echus]


def tache_quotidienne():
    """Planificateur (chaque jour) : ouvre l'évaluation du trimestre en cours à J-10, clôt les échues."""
    aujourd_hui = getdate(nowdate())
    annee, trimestre = aujourd_hui.year, trimestre_de(aujourd_hui)
    if getdate(ouverture(annee, trimestre)) <= aujourd_hui <= fin_du_trimestre(annee, trimestre):
        ouvrir(annee, trimestre)
    cloturer(aujourd_hui)


# --------------------------------------------------------------------------- écran de l'employé (barre + questionnaire)

@frappe.whitelist()
def a_remplir():
    """Pour la barre : le questionnaire « À remplir » de l'utilisateur connecté, dans les délais ; None sinon."""
    aujourd_hui = getdate(nowdate())
    q = frappe.get_all(DOCTYPE, filters={"utilisateur": frappe.session.user, "statut": A_REMPLIR,
                                         "date_limite": [">=", aujourd_hui]},
                       fields=["name", "annee", "trimestre", "date_limite", "role"], order_by="date_limite", limit=1)
    if not q:
        return None
    q = q[0]
    return {"name": q.name, "annee": q.annee, "trimestre": q.trimestre, "nom_trimestre": NOMS_TRIMESTRES[q.trimestre],
            "date_limite": str(q.date_limite), "jours": (getdate(q.date_limite) - aujourd_hui).days, "role": q.role}


def _le_sien(name):
    doc = frappe.get_doc(DOCTYPE, name)
    if doc.utilisateur != frappe.session.user and not _est_direction():
        frappe.throw(_("Ce questionnaire n'est pas le vôtre."), frappe.PermissionError)
    return doc


@frappe.whitelist()
def questionnaire(name):
    """Le questionnaire à remplir, regroupé : lui-même, ses collègues (autonomie), ou chaque employé (direction)."""
    doc = _le_sien(name)
    groupes = {}
    for n in doc.notes:
        g = groupes.setdefault((n.evalue, n.lien), {"evalue": n.evalue, "nom": n.evalue_nom, "lien": n.lien,
                                                    "lignes": []})
        g["lignes"].append({"name": n.name, "axe": n.axe, "note": cint(n.note) or None})
    ordre = {LIEN_SOI: 0, LIEN_COLLEGUE: 1, LIEN_DIRECTION: 2}
    return {"name": doc.name, "role": doc.role, "annee": doc.annee, "trimestre": doc.trimestre,
            "nom_trimestre": NOMS_TRIMESTRES[doc.trimestre], "statut": doc.statut, "date_limite": str(doc.date_limite),
            "axes": [{"cle": c, "libelle": l, "aide": d} for c, l, d in AXES],
            "groupes": sorted(groupes.values(), key=lambda g: (ordre.get(g["lien"], 3), g["nom"] or ""))}


@frappe.whitelist()
def enregistrer(name, notes):
    """Enregistre les notes {ligne: 1 à 10} : toutes obligatoires ; le questionnaire passe « Rempli »."""
    doc = _le_sien(name)
    if doc.statut != A_REMPLIR:
        frappe.throw(_("Ce questionnaire est déjà {0}.").format(doc.statut.lower()))
    if doc.date_limite and getdate(nowdate()) > getdate(doc.date_limite):
        frappe.throw(_("Le délai est passé (le {0}).").format(format_date(doc.date_limite)))
    recues = json.loads(notes) if isinstance(notes, str) else (notes or {})
    try:
        valeurs = verifier_notes([{"name": n.name} for n in doc.notes], recues)
    except ValueError as e:
        frappe.throw(str(e))
    for n in doc.notes:
        n.note = valeurs[n.name]
    doc.statut = REMPLI
    doc.rempli_le = now_datetime()
    doc.save(ignore_permissions=True)
    frappe.publish_realtime("evaluation_barre", {}, user=frappe.session.user, after_commit=True)
    return {"statut": doc.statut}


# --------------------------------------------------------------------------- direction : résultats et ouverture

@frappe.whitelist()
def resultats(annee=None, trimestre=None):
    """Pour la direction : les notes de chaque employé pour le trimestre, qui a rempli et qui non."""
    if not _est_direction():
        frappe.throw(_("Réservé à la direction."), frappe.PermissionError)
    aujourd_hui = getdate(nowdate())
    annee = cint(annee) or aujourd_hui.year
    trimestre = trimestre or trimestre_de(aujourd_hui)
    qs = _questionnaires(annee, trimestre)
    calc = resultats_de(qs)
    noms = {}
    for q in qs:
        for n in q["notes"]:
            noms[n.evalue] = n.evalue_nom
    qui_note = {}
    for q in qs:
        for n in q["notes"]:
            if n.lien == LIEN_COLLEGUE:
                # une note d'un questionnaire non envoyé n'est ni comptée ni montrée
                qui_note.setdefault(n.evalue, []).append({"par": q.evaluateur_nom, "statut": q.statut,
                                                          "note": (cint(n.note) or None) if q.statut == REMPLI else None})
    employes = [{"employee": e, "nom": noms.get(e), **calc.get(e, {"autonomie": None, "direction": None, "auto": {},
                                                                      "direction_axes": {}, "collegues": []}),
                 "notes_collegues": qui_note.get(e, [])}
                for e in sorted(noms, key=lambda x: noms[x] or "")]
    return {"annee": annee, "trimestre": trimestre, "nom_trimestre": NOMS_TRIMESTRES[trimestre],
            "ouverture": str(ouverture(annee, trimestre)), "date_limite": str(fin_du_trimestre(annee, trimestre)),
            "axes": [{"cle": c, "libelle": l} for c, l, _d in AXES], "poids": POIDS, "employes": employes,
            "questionnaires": [{"name": q.name, "evaluateur": q.evaluateur_nom, "role": q.role, "statut": q.statut,
                                "rempli_le": str(q.rempli_le) if q.rempli_le else None} for q in qs]}


@frappe.whitelist()
def ouvrir_maintenant(annee=None, trimestre=None):
    """Pour la direction : ouvrir l'évaluation d'un trimestre sans attendre J-10."""
    if "System Manager" not in frappe.get_roles():
        frappe.throw(_("Réservé à la direction."), frappe.PermissionError)
    crees = ouvrir(annee, trimestre)
    return {"crees": len(crees)}


# --------------------------------------------------------------------------- pour la toile des comportements

def _n10(x) -> str:
    return f"{flt(x, 1):g}".replace(".", ",")


def indicateurs_de(r: dict | None) -> dict:
    """PURE. Les notes d'un employé sur une période (une entrée de `resultats_de`, ou la moyenne de l'année) → les
    lignes que la toile ajoute à ses axes : {"autonomie": ligne, "direction": ligne}, sans clé s'il n'a pas de note.
    Une ligne a la forme des indicateurs de comportements.toile : {cle, libelle, aide, bons, total, note, texte}."""
    out, r = {}, r or {}
    a, d = r.get("autonomie"), r.get("direction")
    if a:
        parts = a.get("parts") or {}
        detail = ", ".join(f"{nom} {_n10(parts[k])}" for k, nom in (("direction", "direction"), ("soi", "lui"),
                                                                    ("collegues", "collègues")) if k in parts)
        out["autonomie"] = {
            "cle": "evaluation_autonomie", "libelle": "Évaluation",
            "aide": "40 % la note de la direction, 20 % sa propre note, 40 % la moyenne de ses 2 collègues tirés au "
                    "sort (notes sur 10 ; une part manquante est répartie sur les autres)",
            "bons": a["note"], "total": NOTE_MAX, "note": a["sur_100"],
            "texte": f"{_n10(a['note'])} / 10" + (f" ({detail})" if detail else "")}
    if d:
        out["direction"] = {
            "cle": "evaluation_direction", "libelle": "Évaluation",
            "aide": "moyenne des notes de la direction sur ses 5 comportements (sur 10)",
            "bons": d["note"], "total": NOTE_MAX, "note": d["sur_100"], "texte": f"{_n10(d['note'])} / 10"}
    for cle, ligne in out.items():
        n = cint(r[cle].get("trimestres"))
        if n:
            ligne["texte"] += f" · moyenne de {n} trimestre{'s' if n > 1 else ''}"
    return out


def indicateurs_toile(employee, annee, en_cours=False) -> dict:
    """{période: {"autonomie": ligne, "direction": ligne}} pour Q1…Q4 et « annee » (moyenne des trimestres notés),
    prêtes pour comportements.toile. Sans `en_cours`, un trimestre n'est montré qu'une fois fini : l'employé ne
    voit pas les notes des autres avant d'avoir rempli la sienne (la direction, elle, les voit tout de suite)."""
    annee, aujourd_hui = cint(annee), getdate(nowdate())
    par = {}
    for t in TRIMESTRES:
        fini = aujourd_hui > fin_du_trimestre(annee, t)
        par[t] = (resultats_de(_questionnaires(annee, t)).get(employee) or {}) if fini or en_cours else {}
    an = {}
    for cle in ("autonomie", "direction"):
        notes = [par[t][cle]["note"] for t in TRIMESTRES if par[t].get(cle)]
        if notes:                                # la moyenne des trimestres notés, sur 10 et sur 100
            an[cle] = dict(note_direction(notes), trimestres=len(notes))
    out = {t: indicateurs_de(par[t]) for t in TRIMESTRES}
    out["annee"] = indicateurs_de(an)
    return out
