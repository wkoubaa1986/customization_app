"""Renfort : plusieurs techniciens sur une même tâche (08/12/2026).

Ses décisions : un technicien par défaut pour toute main d'œuvre ; le RENFORT s'ajoute À LA MAIN (champ « En renfort »
de la tâche, sous « Choix du Staff » qui reste le chef). Pour chacun de l'équipe :
- la tâche est dans SA journée (Ma journée, agenda mobile), dans SA colonne du calendrier d'équipe, et son créneau est
  pris pour le portail /rdv ;
- n'importe qui de l'équipe peut clôturer si le chef ne peut pas (même écran, mêmes règles) ;
- la prime de main d'œuvre de la commande se partage à PARTS ÉGALES, le client compte dans la cadence de CHACUN,
  l'avis client compte pour chacun, un retour sous 30 jours retire la part de chacun (rapport_prime).

Le chef garde seul : les SMS au client, la tournée GPS, la couleur de la tâche."""
from __future__ import annotations

import frappe
from frappe import _

DOCTYPE_TACHE = "Tache de travail"
ENFANT = "Tache Renfort"
CHAMP = "renfort"
TYPES_ABSENCE = ("Congé", "Jour de récupération")
#: le terrain : qui a mené une de ces interventions dans les JOURS_TERRAIN derniers jours est proposé en renfort
TYPES_TERRAIN = ("Installation", "Entretien", "Réparation", "Livraison")
JOURS_TERRAIN = 120


def actif() -> bool:
    """Le champ existe (migration faite) — sinon tout se comporte comme avant."""
    try:
        return bool(frappe.get_meta(DOCTYPE_TACHE).has_field(CHAMP))
    except Exception:
        return False


# --------------------------------------------------------------------------- pur

def nettoyer(chef: str | None, employes: list) -> list:
    """Les renforts sans le chef, sans doublon, dans l'ordre saisi. PURE."""
    out = []
    for e in employes:
        if e and e != chef and e not in out:
            out.append(e)
    return out


def equipe_de(chef: str | None, renforts: list) -> list:
    """Le chef puis ses renforts. PURE."""
    return ([chef] if chef else []) + nettoyer(chef, renforts)


# --------------------------------------------------------------------------- lecture

def renforts(doc) -> list:
    return nettoyer(doc.get("custom_choix_du_staff"), [r.get("employe") for r in (doc.get(CHAMP) or [])])


def equipe(doc) -> list:
    return equipe_de(doc.get("custom_choix_du_staff"), renforts(doc))


def est_de_l_equipe(doc, employe: str | None) -> bool:
    return bool(employe) and employe in equipe(doc)


def renforts_des_taches(taches) -> dict:
    """{tâche: [employés en renfort]} en une requête."""
    taches = [t for t in taches if t]
    if not taches or not actif():
        return {}
    out = {}
    for r in frappe.get_all(ENFANT, filters={"parenttype": DOCTYPE_TACHE, "parentfield": CHAMP, "parent": ["in", taches]},
                            fields=["parent", "employe"], order_by="idx"):
        if r.employe:
            out.setdefault(r.parent, []).append(r.employe)
    return out


def taches_en_renfort(employe: str | None, debut=None, fin=None) -> list:
    """Les tâches où `employe` est en renfort (bornes sur starts_on, incluses)."""
    if not employe or not actif():
        return []
    cond, val = ["r.employe = %(e)s"], {"e": employe}
    if debut:
        cond.append("t.starts_on >= %(d)s")
        val["d"] = str(debut)
    if fin:
        cond.append("t.starts_on <= %(f)s")
        val["f"] = str(fin)
    return frappe.db.sql_list(f"""
        SELECT DISTINCT t.name FROM `tab{ENFANT}` r JOIN `tab{DOCTYPE_TACHE}` t ON t.name = r.parent
        WHERE r.parenttype = '{DOCTYPE_TACHE}' AND r.parentfield = '{CHAMP}' AND {" AND ".join(cond)}
    """, val)


def condition_sql(employe: str, table: str = "`tabTache de travail`") -> str:
    """« chef OU en renfort » pour une requête sur les tâches (`employe` échappé ici)."""
    e = frappe.db.escape(employe)
    chef = f"{table}.`custom_choix_du_staff` = {e}"
    if not actif():
        return chef
    return (f"({chef} OR {table}.`name` IN (SELECT `parent` FROM `tab{ENFANT}` WHERE `parenttype` = '{DOCTYPE_TACHE}' "
            f"AND `parentfield` = '{CHAMP}' AND `employe` = {e}))")


def noms(employes) -> dict:
    employes = [e for e in set(employes) if e]
    if not employes:
        return {}
    return dict(frappe.get_all("Employee", filters={"name": ["in", employes]}, fields=["name", "employee_name"],
                               as_list=True))


# --------------------------------------------------------------------------- écriture

def valider(doc):
    """Avant l'enregistrement : pas de renfort sur un congé, ni le chef, ni un doublon, ni un employé parti."""
    if not actif():
        return
    lignes = doc.get(CHAMP) or []
    if not lignes:
        return
    if doc.get("custom_type_dintervention") in TYPES_ABSENCE:
        frappe.throw(_("Un congé ou un jour de récupération n'a pas de renfort."))
    chef, vus, garder = doc.get("custom_choix_du_staff"), set(), []
    for r in lignes:
        if r.employe and r.employe != chef and r.employe not in vus:
            vus.add(r.employe)
            garder.append(r)
    if len(garder) != len(lignes):
        doc.set(CHAMP, garder)
    gardes = [r.employe for r in garder]
    statuts = dict(frappe.get_all("Employee", filters={"name": ["in", gardes or [""]]}, fields=["name", "status"],
                                  as_list=True))
    partis = [e for e in gardes if statuts.get(e) != "Active"]
    if partis:
        frappe.throw(_("Pas de renfort avec un employé qui n'est plus actif : {0}.").format(", ".join(partis)))


def tracer(doc):
    """À l'enregistrement (before_save, api.before_save_tache_de_travail) : « 🤝 Renfort : + Jamel ; − Badis »
    sur la tâche, quand l'équipe change."""
    if not actif():
        return
    avant = doc.get_doc_before_save()
    anciens = renforts(avant) if avant else []
    nouveaux = renforts(doc)
    ajoutes = [e for e in nouveaux if e not in anciens]
    retires = [e for e in anciens if e not in nouveaux]
    if not (ajoutes or retires):
        return
    n = noms(ajoutes + retires)
    morceaux = ([_("+ {0}").format(", ".join(n.get(e) or e for e in ajoutes))] if ajoutes else []) + \
               ([_("− {0}").format(", ".join(n.get(e) or e for e in retires))] if retires else [])
    frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": DOCTYPE_TACHE,
                    "reference_name": doc.name,
                    "content": _("🤝 Renfort : {0}").format(" ; ".join(frappe.utils.escape_html(m) for m in morceaux))
                    # avant l'enregistrement : à la création, la tâche n'est pas encore en base (lien refusé sinon)
                    }).insert(ignore_permissions=True, ignore_links=True)


# --------------------------------------------------------------------------- disponibilités (fiche de la tâche)

def chevauchements(debut, fin, exclure: str | None = None) -> dict:
    """{employé: nombre de tâches qui chevauchent [debut, fin[} — chef ou renfort, annulées exclues."""
    from frappe.utils import add_to_date, get_datetime

    d = get_datetime(debut)
    f = get_datetime(fin) if fin else add_to_date(d, hours=1)
    lignes = frappe.db.sql(f"""
        SELECT t.name, t.custom_choix_du_staff AS chef, t.starts_on, t.ends_on, t.`toute_la_journée` AS jour
        FROM `tab{DOCTYPE_TACHE}` t
        WHERE t.status != 'Cancelled' AND t.name != %(x)s AND DATE(t.starts_on) = DATE(%(d)s)
    """, {"x": exclure or "", "d": d}, as_dict=True)
    equipes = renforts_des_taches([l.name for l in lignes])
    out = {}
    for l in lignes:
        if not l.starts_on:
            continue
        ld = get_datetime(l.starts_on)
        lf = get_datetime(l.ends_on) if l.ends_on and get_datetime(l.ends_on) > ld else add_to_date(ld, hours=1)
        if frappe.utils.cint(l.jour) or (ld < f and lf > d):
            for e in equipe_de(l.chef, equipes.get(l.name, [])):
                out[e] = out.get(e, 0) + 1
    return out


@frappe.whitelist()
def disponibles(starts_on, ends_on=None, tache=None, chef=None) -> list:
    """Pour le champ « En renfort » de la fiche : les techniciens actifs, libres ou non à ce créneau."""
    frappe.has_permission(DOCTYPE_TACHE, "read", throw=True)
    if not starts_on:
        return []
    occupes = chevauchements(starts_on, ends_on, tache)
    from customization_app import taches_groupe
    liste = taches_groupe._liste_du_compte()
    employes = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "employee_name"],
                              order_by="employee_name")
    # les techniciens : ceux qui ont mené ou renforcé une intervention ces derniers mois (le bureau n'y figure pas ;
    # le champ, lui, accepte tout employé actif)
    terrain = set(frappe.db.sql_list(f"""
        SELECT DISTINCT t.custom_choix_du_staff FROM `tab{DOCTYPE_TACHE}` t
        WHERE t.custom_type_dintervention IN %(types)s AND t.status != 'Cancelled'
          AND t.starts_on >= DATE_SUB(CURDATE(), INTERVAL %(jours)s DAY)
        UNION
        SELECT DISTINCT r.employe FROM `tab{ENFANT}` r
        WHERE r.parenttype = %(dt)s AND r.parentfield = %(champ)s AND r.creation >= DATE_SUB(CURDATE(), INTERVAL %(jours)s DAY)
    """, {"types": TYPES_TERRAIN, "jours": JOURS_TERRAIN, "dt": DOCTYPE_TACHE, "champ": CHAMP}))
    # … et ceux payés sur la construction de machines (Config Prime) : Hedi aide Sadok en renfort (08/12/2026)
    if frappe.db.exists("DocType", "Config Prime Construction"):
        terrain |= set(frappe.get_all("Config Prime Construction", filters={"parenttype": "Config Prime"}, pluck="employee"))
    out = []
    for e in employes:
        if e.name == chef or e.name not in terrain or not taches_groupe.employe_permis(e.name, liste):
            continue
        out.append({"employe": e.name, "nom": e.employee_name or e.name, "taches": occupes.get(e.name, 0)})
    return out
