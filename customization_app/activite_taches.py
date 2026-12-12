"""Tâches du calendrier rattachées à une activité du Suivi d'activité (demande de Wassim, 12/12/2026).

Ses mots : « est-ce que je peux lier des tâches construction, tournée, formation à suivi activité ».

Le lien vit sur la tâche (`Tache de travail.activite`, vers `Activite Employe`) : une tâche appartient à une activité au
plus, une activité peut avoir plusieurs tâches. Seul le responsable du Suivi d'activité rattache ou détache ; les
employés de l'activité voient ses tâches (date, employé, état).

- Depuis une activité : « 🎓 Formation » / « 🔧 Construction » créent la tâche déjà rattachée (`formations.demander`),
  « 🔗 Rattacher » prend une tâche existante — formation, construction ou tournée commerciale (la tournée se crée
  depuis Clients B2B, avec ses clients).
- À la clôture de la tâche, son compte rendu revient en NOTE dans l'activité (`on_tache_update`). Aucune étape n'est
  cochée et l'avancement ne bouge pas : c'est l'employé ou le responsable qui juge où en est l'activité.
- Rien n'est écrit tant que la colonne n'existe pas (avant le migrate).
"""
from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_datetime, getdate, now_datetime, nowdate

DOCTYPE_TACHE = "Tache de travail"
DOCTYPE_ACTIVITE = "Activite Employe"
CHAMP = "activite"
TYPES_LIABLES = ("Formation", "Construction", "Tournée commerciale")
ICONES = {"Formation": "🎓", "Construction": "🔧", "Tournée commerciale": "🧭"}
JOURS_PASSES = 60            # une tâche plus ancienne n'est plus proposée au rattachement
LONGUEUR_NOTE = 1200


def pret() -> bool:
    return frappe.db.has_column(DOCTYPE_TACHE, CHAMP)


def _responsable():
    from customization_app import suivi_activite as SA

    if not SA.est_responsable():
        frappe.throw(_("Seul le responsable du Suivi d’activité rattache une tâche à une activité."), frappe.PermissionError)


def _noms_employes(employes) -> dict:
    employes = sorted({e for e in employes if e})
    if not employes:
        return {}
    return dict(frappe.get_all("Employee", filters={"name": ["in", employes]}, fields=["name", "employee_name"], as_list=True))


def libelle_tache(type_tache: str, sujet: str | None, nom_employe: str | None) -> str:
    """Ce qu'on lit sur une ligne : le sujet de la tâche sans l'icône déjà affichée, sinon le type et l'employé."""
    sujet = (sujet or "").strip()
    icone = ICONES.get(type_tache, "")
    if icone and sujet.startswith(icone):
        sujet = sujet[len(icone):].strip()
    return sujet or " — ".join(x for x in (type_tache, nom_employe) if x)


def _presenter(rows) -> list[dict]:
    rows = list(rows)
    renforts = {}
    if rows:
        for r in frappe.get_all("Tache Renfort", filters={"parent": ["in", [t.name for t in rows]], "parenttype": DOCTYPE_TACHE,
                                                          "parentfield": "renfort"}, fields=["parent", "employe"], order_by="idx"):
            renforts.setdefault(r.parent, []).append(r.employe)
    noms = _noms_employes([t.employe for t in rows] + [e for l in renforts.values() for e in l])
    aujourdhui = getdate(nowdate())
    out = []
    for t in rows:
        debut = get_datetime(t.starts_on) if t.starts_on else None
        out.append({
            "tache": t.name, "type": t.type, "icone": ICONES.get(t.type, "📅"),
            "libelle": libelle_tache(t.type, t.subject, noms.get(t.employe)),
            "date": str(debut.date()) if debut else None,
            "heure": "" if cint(t.jour_entier) or not debut else debut.strftime("%H:%M"),
            "jour_entier": bool(cint(t.jour_entier)),
            "employe_nom": noms.get(t.employe) or t.employe or "",
            "avec": [noms.get(e) or e for e in renforts.get(t.name, [])],
            "statut": t.status, "faite": t.status == "Completed", "annulee": t.status == "Cancelled",
            "passee": bool(debut and debut.date() < aujourdhui),
            "activite": t.get(CHAMP),
        })
    return out


def _lire(condition: str, valeurs: dict, ordre: str = "t.starts_on", limite: int = 200):
    """Les tâches lues en SQL direct : la colonne « toute_la_journée » porte un accent."""
    return frappe.db.sql(f"""
        select t.name, t.custom_type_dintervention as type, t.custom_choix_du_staff as employe, t.starts_on,
               t.`toute_la_journée` as jour_entier, t.status, t.subject, t.`{CHAMP}`
        from `tab{DOCTYPE_TACHE}` t where {condition} order by {ordre} limit {cint(limite)}""", valeurs, as_dict=True)


def taches_de(activite: str) -> list[dict]:
    """Les tâches du calendrier rattachées à l'activité, de la plus ancienne à la plus lointaine."""
    if not activite or not pret():
        return []
    return _presenter(_lire(f"t.`{CHAMP}` = %(activite)s", {"activite": activite}))


def compter(activites) -> dict:
    """{activité: nombre de tâches rattachées, annulées exclues} — pour la liste."""
    activites = [a for a in activites if a]
    if not activites or not pret():
        return {}
    return dict(frappe.get_all(DOCTYPE_TACHE, filters={CHAMP: ["in", activites], "status": ["!=", "Cancelled"]},
                               fields=[CHAMP, "count(name) as n"], group_by=CHAMP, as_list=True))


def _activite(name):
    if not name or not frappe.db.exists(DOCTYPE_ACTIVITE, name):
        frappe.throw(_("Activité inconnue : {0}.").format(name))
    return name


def verifier_activite(name):
    """Pour qui crée une tâche déjà rattachée (formations.demander) : le responsable, une activité qui existe."""
    if not pret():
        frappe.throw(_("Le lien entre tâche et activité n’est pas encore installé sur ce site (mise à jour à faire)."))
    _responsable()
    return _activite(name)


@frappe.whitelist()
def rattachables(name, recherche=None):
    """Les formations, constructions et tournées commerciales qu'on peut rattacher à l'activité : pas annulées, pas
    déjà rattachées, à venir ou des 60 derniers jours."""
    _responsable()
    if not pret():
        return []
    _activite(name)
    condition = f"""t.custom_type_dintervention in %(types)s and t.status != 'Cancelled' and t.starts_on >= %(depuis)s
                    and ifnull(t.`{CHAMP}`, '') = ''"""
    valeurs = {"types": TYPES_LIABLES, "depuis": add_days(nowdate(), -JOURS_PASSES)}
    recherche = (recherche or "").strip()
    if recherche:
        condition += " and (t.subject like %(mot)s or t.titre like %(mot)s or t.name like %(mot)s)"
        valeurs["mot"] = "%" + recherche + "%"
    return _presenter(_lire(condition, valeurs, ordre="t.starts_on desc", limite=60))


@frappe.whitelist(methods=["POST"])
def rattacher(name, tache):
    """Rattache une tâche existante à l'activité. Une tâche n'appartient qu'à une activité."""
    _responsable()
    if not pret():
        frappe.throw(_("Le lien entre tâche et activité n’est pas encore installé sur ce site (mise à jour à faire)."))
    _activite(name)
    t = frappe.db.get_value(DOCTYPE_TACHE, tache, ["name", "custom_type_dintervention as type", CHAMP], as_dict=True)
    if not t:
        frappe.throw(_("Tâche inconnue : {0}.").format(tache))
    if t.type not in TYPES_LIABLES:
        frappe.throw(_("Seules une formation, une construction ou une tournée commerciale se rattachent à une activité."))
    if t.get(CHAMP) and t.get(CHAMP) != name:
        frappe.throw(_("{0} est déjà rattachée à l’activité {1}. Détachez-la d’abord.").format(tache, t.get(CHAMP)))
    if t.get(CHAMP) != name:
        frappe.db.set_value(DOCTYPE_TACHE, tache, CHAMP, name, update_modified=False)
    return {"ok": True}


@frappe.whitelist(methods=["POST"])
def detacher(name, tache):
    """Retire le lien. La tâche reste au calendrier, l'activité garde ses notes."""
    _responsable()
    if pret() and frappe.db.get_value(DOCTYPE_TACHE, tache, CHAMP) == name:
        frappe.db.set_value(DOCTYPE_TACHE, tache, CHAMP, None, update_modified=False)
    return {"ok": True}


def detacher_tout(activite: str):
    """Avant de supprimer une activité : ses tâches restent au calendrier, sans lien (sinon la suppression est
    refusée par le contrôle des liens)."""
    if activite and pret():
        frappe.db.sql(f"update `tab{DOCTYPE_TACHE}` set `{CHAMP}` = null where `{CHAMP}` = %s", activite)


# --------------------------------------------------------------------------- retour dans l'activité

def texte_cloture(type_tache: str, date, tache: str, nom_employe: str | None, compte_rendu: str | None) -> str:
    """La note écrite dans l'activité quand la tâche est clôturée."""
    quand = getdate(date).strftime("%d/%m/%Y") if date else ""
    tete = "%s %s%s terminée (%s)" % (ICONES.get(type_tache, "📅"), type_tache, " du " + quand if quand else "", tache)
    if nom_employe:
        tete += " — " + nom_employe
    compte_rendu = " ".join((compte_rendu or "").split())
    if not compte_rendu:
        return tete + "."
    if len(compte_rendu) > LONGUEUR_NOTE:
        compte_rendu = compte_rendu[:LONGUEUR_NOTE].rstrip() + "…"
    return tete + " : " + compte_rendu


def noter(activite: str, texte: str, repere: str | None = None) -> bool:
    """Ajoute une note à l'activité sans rejouer sa validation ni exiger un droit d'écriture (celui qui clôt la tâche
    n'est pas toujours affecté à l'activité). `repere` : pas de doublon si une note le contient déjà."""
    texte = (texte or "").strip()
    if not texte or not activite or not frappe.db.exists(DOCTYPE_ACTIVITE, activite):
        return False
    filtres = {"parent": activite, "parenttype": DOCTYPE_ACTIVITE, "parentfield": "notes"}
    if repere and frappe.db.exists("Activite Note", dict(filtres, texte=["like", "%" + repere + "%"])):
        return False
    rang = cint(frappe.db.sql("select max(idx) from `tabActivite Note` where parent = %s and parenttype = %s", (activite, DOCTYPE_ACTIVITE))[0][0])
    frappe.get_doc({"doctype": "Activite Note", **filtres, "idx": rang + 1, "date": now_datetime(),
                    "auteur": frappe.session.user, "texte": texte}).db_insert()
    frappe.db.set_value(DOCTYPE_ACTIVITE, activite, "modified", now_datetime(), update_modified=False)
    return True


def on_tache_update(doc, method=None):
    """Tâche rattachée qui passe à « Completed » : son compte rendu revient en note dans l'activité. Jamais bloquant —
    la clôture d'une tâche ne doit pas échouer à cause du Suivi d'activité."""
    try:
        activite = doc.get(CHAMP)
        if not activite or doc.get("status") != "Completed":
            return
        avant = doc.get_doc_before_save()
        if avant is not None and avant.get("status") == "Completed":
            return
        nom = frappe.db.get_value("Employee", doc.get("custom_choix_du_staff"), "employee_name") if doc.get("custom_choix_du_staff") else None
        noter(activite, texte_cloture(doc.get("custom_type_dintervention"), doc.get("starts_on"), doc.name, nom,
                                      doc.get("rapport_visite")), repere="terminée (%s)" % doc.name)
    except Exception:
        frappe.log_error(title="Suivi d'activité : note de clôture d'une tâche rattachée")


def noter_appris(tache: str, nom_employe: str, texte: str):
    """Ce qu'un employé formé dit avoir appris revient aussi dans l'activité de la formation."""
    try:
        if not pret():
            return
        t = frappe.db.get_value(DOCTYPE_TACHE, tache, [CHAMP, "starts_on"], as_dict=True)
        if t and t.get(CHAMP):
            quand = getdate(t.starts_on).strftime("%d/%m/%Y") if t.starts_on else ""
            noter(t.get(CHAMP), "🎓 %s a appris%s (%s) : %s" % (
                nom_employe, " le " + quand if quand else "", tache, " ".join((texte or "").split())[:LONGUEUR_NOTE]))
    except Exception:
        frappe.log_error(title="Suivi d'activité : note « ce que j'ai appris »")
