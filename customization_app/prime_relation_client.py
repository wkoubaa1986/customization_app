"""Prime « Relation client » : la responsable de la relation client, de l'administration et du SAV (Salma, 09/12/2026).

PROPOSITION du 09/12/2026, PAS ENCORE ACCEPTÉE par le propriétaire (sa décision du 07/12/2026 : « la prime de Salma
reste à définir »). Tant que la date de départ (`date_relation_client`) est vide, rien n'est payé ; les montants et
les seuils ci-dessous sont des valeurs de départ, réglables dans Config Prime (onglet « Relation client »).

Ce qu'elle fait (mesuré sur le dev, du 28/09 au 07/12/2026) : elle remplit l'agenda des techniciens (68 à 71 % des
tâches depuis novembre), tient la liste d'appel d'entretien, saisit commandes / BL / encaissements du magasin, compte
sa caisse, rappelle les clients dont le rendez-vous a sauté. D'où deux blocs mensuels, payés par part égale de
conditions tenues (comme la prime « Stock & achats » de Hedi) :

- BLOC RENDEZ-VOUS (60 DT par mois) : clients des listes d'appel du jour (Normal, Relance, Urgence) appelés le jour
  même ou le lendemain ≥ 85 % (listes des jours de congé validé exclues ; les campagnes Requalification / Zone
  partenaire / Hors secteur se travaillent sur plusieurs jours et ne comptent pas) ; entretiens faits dans le mois (toute l'entreprise) ≥ 130 ; rendez-vous qu'elle a
  planifiés et qui ont eu lieu ≥ 75 % (une annulation « Retard Aqua World » ou « Machine reprise à l'atelier » ne compte
  pas contre elle) ;
- BLOC SUIVI & CAISSE (40 DT par mois) : au plus 1 caisse comptée après son jour dans le mois ; rendez-vous annulés
  rappelés (champ « recontacté le ») ou reprogrammés sous 3 jours ≥ 80 %.
- PRIME ANNUELLE : barème par tranches (celui que la direction lui affecte, comme pour les vendeurs) sur le CA HT livré
  des commandes d'entretien et de réparation (`base_annuelle`).

Le calcul vit ici ; rapport_prime (module des primes, tenu par Codex) l'appelle pour un employé réglé en mode
« Relation client ». Les lignes ont la forme des lignes « Stock & achats » (`part` 0, `client` None). Les fonctions
marquées PURE ne lisent rien : elles se testent sans site.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, timedelta

import frappe
from frappe.utils import add_months, cint, flt, get_first_day, get_last_day, getdate, nowdate

MODE = "Relation client"
LIGNE_BLOC_RDV, LIGNE_BLOC_SUIVI = "bloc_rdv", "bloc_suivi"
TYPES = (LIGNE_BLOC_RDV, LIGNE_BLOC_SUIVI)
NOMS = {LIGNE_BLOC_RDV: "Rendez-vous", LIGNE_BLOC_SUIVI: "Suivi & caisse"}
#: Valeurs de départ des réglages (Config Prime, onglet « Relation client ») — noms de champs = clés
DEFAUTS = {
    "date_relation_client": None,
    "bloc_rdv_mois": 60.0, "appels_delai_jours": 1, "appels_min": 85.0, "entretiens_mois_min": 130, "rdv_tenus_min": 75.0,
    "bloc_suivi_mois": 40.0, "caisses_en_retard_max": 1, "recontact_jours": 3, "recontact_min": 80.0,
}
#: Les cases de sa carte de prime, dans l'ordre (09/12/2026). « à définir » : la case est affichée, rien n'est calculé.
#: Le design d'emballage est SA décision (50 DT par design ; 100 % dans les 3 jours, 50 % de 3 à 7 jours, rien après)
#: mais le point de départ et d'arrivée du délai restent à confirmer avant d'être calculés.
CASES = (
    {"cle": LIGNE_BLOC_RDV, "titre": "Rendez-vous", "etat": "proposé"},
    {"cle": LIGNE_BLOC_SUIVI, "titre": "Suivi & caisse", "etat": "proposé"},
    {"cle": "design", "titre": "Designs d'emballage", "etat": "à brancher",
     "regle": "50 DT par design validé : 100 % s'il est fait dans les 3 jours, 50 % de 3 à 7 jours, rien au-delà"},
    {"cle": "dettes", "titre": "Dettes qui lui sont confiées", "etat": "à définir"},
    {"cle": "prospection", "titre": "Prospection", "etat": "à définir"},
)
TACHE = "Tache de travail"
LISTE = "Liste Appelle Entretien"
LIGNE_LISTE = "Appelle Client"
CHAMP_APPELE = "a_été_appelé"
#: les listes du jour ; les autres (Requalification, Zone partenaire, Hors secteur) sont des campagnes sur plusieurs jours
LISTES_DU_JOUR = ("Normal", "Relance", "Urgence")
TYPES_RDV = ("Entretien", "Réparation", "Installation")
TYPES_CA = ("Entretien", "Réparation")
#: annulations qui ne tiennent pas à la prise de rendez-vous
ANNULATIONS_NON_IMPUTABLES = ("Retard Aqua World", "Machine reprise à l'atelier")
#: une machine reprise à l'atelier n'appelle pas de rappel du client pour un nouveau rendez-vous
SANS_RAPPEL = ("Machine reprise à l'atelier",)
TRIMESTRES = ("Q1", "Q2", "Q3", "Q4")
EPS = 1e-6
PRECISION = 3


# --------------------------------------------------------------------------- réglages

def config(cfg) -> dict:
    """Les réglages tels qu'enregistrés (`cfg` : le doc Config Prime, ou None). Sans date de départ : aucun bloc."""
    def v(champ):
        x = cfg.get(champ) if cfg else None
        return DEFAUTS[champ] if x in (None, "") else x

    depuis = v("date_relation_client")
    return {"depuis": str(getdate(depuis)) if depuis else None,
            "bloc_rdv": flt(v("bloc_rdv_mois")), "appels_delai": cint(v("appels_delai_jours")),
            "appels_min": flt(v("appels_min")) / 100.0,
            "entretiens_min": cint(v("entretiens_mois_min")), "rdv_tenus_min": flt(v("rdv_tenus_min")) / 100.0,
            "bloc_suivi": flt(v("bloc_suivi_mois")), "caisses_retard_max": cint(v("caisses_en_retard_max")),
            "recontact_jours": cint(v("recontact_jours")), "recontact_min": flt(v("recontact_min")) / 100.0}


def regles(rc: dict) -> dict:
    """Pour l'écran et le PDF : les réglages lisibles tels quels."""
    return dict(rc or {})


def cases() -> list[dict]:
    """Les cases de sa carte de prime, celles « à définir » comprises (affichées vides)."""
    return [dict(c) for c in CASES]


# --------------------------------------------------------------------------- pur

def trimestre_de(jour) -> str:
    """PURE. Q1..Q4 d'une date."""
    return TRIMESTRES[(getdate(jour).month - 1) // 3]


def part_des_conditions(conditions) -> float:
    """PURE. Chaque condition tenue vaut une part égale du bloc."""
    conditions = list(conditions or [])
    if not conditions:
        return 0.0
    return sum(1 for c in conditions if c.get("ok")) / len(conditions)


def taux(bons, total) -> float | None:
    """PURE. bons / total ; None s'il n'y a rien à mesurer."""
    return bons / total if total else None


def tenu(valeur: float | None, seuil: float) -> bool:
    """PURE. Rien à mesurer = condition tenue (on ne retire rien sur un mois sans liste, sans caisse…)."""
    return valeur is None or valeur >= seuil - EPS


def nombre(v, decimales: int = 0) -> str:
    """PURE. 1 234,5 — à la française."""
    s = f"{flt(v):,.{decimales}f}".replace(",", " ").replace(".", ",")
    return s


def pourcent(fraction, decimales: int = 0) -> str:
    return "—" if fraction is None else f"{nombre(flt(fraction) * 100, decimales)} %"


def jours_de_conge(conges, debut, fin) -> set:
    """PURE. Les jours couverts par des congés validés [(du, au)], bornés à [debut, fin]."""
    d0, f0, out = getdate(debut), getdate(fin), set()
    for du, au in conges or []:
        j, f = max(getdate(du), d0), min(getdate(au), f0)
        while j <= f:
            out.add(j)
            j += timedelta(days=1)
    return out


def appels_du_jour(listes, appeles_le: dict, conges: set, aujourd_hui, delai: int = 0) -> dict:
    """PURE. Les clients des listes d'appel du mois appelés au plus tard `delai` jours après le jour de leur liste
    (0 = le jour même). `listes` : [{"name", "date", "lignes": [noms des lignes]}] ;
    `appeles_le` : {nom de ligne: jour du premier appel}. Une liste d'un jour de congé n'est pas comptée, ni une liste
    dont le délai court encore."""
    aujourd_hui = getdate(aujourd_hui)
    clients = jour_meme = 0
    retards = []
    for l in listes or []:
        jour = getdate(l["date"])
        limite = jour + timedelta(days=delai)
        if jour in conges or limite >= aujourd_hui:
            continue
        faits = sum(1 for n in l["lignes"] if appeles_le.get(n) and getdate(appeles_le[n]) <= limite)
        clients += len(l["lignes"])
        jour_meme += faits
        if faits < len(l["lignes"]):
            retards.append({"liste": l["name"], "date": str(jour), "clients": len(l["lignes"]), "jour_meme": faits})
    return {"clients": clients, "jour_meme": jour_meme, "taux": taux(jour_meme, clients), "retards": retards}


def rdv_tenus(taches) -> dict:
    """PURE. Ses rendez-vous du mois : faits / (faits + annulés qui lui sont imputables). Les ouverts ne comptent pas
    (pas encore conclus), les annulations non imputables non plus."""
    faits = annules = hors = ouverts = 0
    rates = []
    for t in taches or []:
        if t["status"] == "Completed":
            faits += 1
        elif t["status"] == "Cancelled":
            if (t.get("raison") or "") in ANNULATIONS_NON_IMPUTABLES:
                hors += 1
            else:
                annules += 1
                rates.append({"name": t["name"], "date": str(getdate(t["starts_on"])), "raison": t.get("raison") or "",
                              "client": t.get("client")})
        else:
            ouverts += 1
    return {"faits": faits, "annules": annules, "hors": hors, "ouverts": ouverts,
            "taux": taux(faits, faits + annules), "rates": rates}


def rappels(annulees, reprises: dict, jours: int, aujourd_hui) -> dict:
    """PURE. Les rendez-vous annulés du mois rappelés sous `jours` jours : « recontacté le » rempli à temps, ou une
    nouvelle tâche du même client créée à temps (le rendez-vous a été reprogrammé). Un annulé pas encore rappelé
    dont le délai court encore ne compte pas.
    `annulees` : [{"name", "starts_on", "recontacte_le", "client", "raison"}] ;
    `reprises` : {client: [jours de création de ses autres tâches]}."""
    aujourd_hui = getdate(aujourd_hui)
    a_temps, en_retard, attente = 0, [], 0
    for t in annulees or []:
        if (t.get("raison") or "") in SANS_RAPPEL:
            continue
        jour = getdate(t["starts_on"])
        limite = jour + timedelta(days=jours)
        rappele = t.get("recontacte_le") and getdate(t["recontacte_le"]) <= limite
        reprise = any(jour - timedelta(days=jours) <= getdate(c) <= limite for c in reprises.get(t.get("client"), []))
        if rappele or reprise:
            a_temps += 1
        elif limite >= aujourd_hui:
            attente += 1
        else:
            en_retard.append({"name": t["name"], "date": str(jour), "client": t.get("client"),
                              "recontacte_le": str(getdate(t["recontacte_le"])) if t.get("recontacte_le") else None})
    total = a_temps + len(en_retard)
    return {"a_temps": a_temps, "total": total, "attente": attente, "taux": taux(a_temps, total), "en_retard": en_retard}


def caisses(clotures) -> dict:
    """PURE. Ses clôtures de caisse du mois comptées le jour même, et celles comptées après. [{"date_cloture", "compte_le"}]"""
    jour_meme, retards = 0, []
    for c in clotures or []:
        if getdate(c["compte_le"]) <= getdate(c["date_cloture"]):
            jour_meme += 1
        else:
            retards.append({"date": str(getdate(c["date_cloture"])), "compte_le": str(getdate(c["compte_le"]))})
    total = len(clotures or [])
    return {"jour_meme": jour_meme, "total": total, "taux": taux(jour_meme, total), "retards": retards}


def mois_de(debut, fin, depuis) -> list[date]:
    """PURE. Les premiers jours des mois de [debut, fin] à partir du mois de `depuis`."""
    if not depuis:
        return []
    m, f = get_first_day(max(getdate(debut), getdate(depuis))), getdate(fin)
    out = []
    while m <= f:
        out.append(m)
        m = getdate(add_months(m, 1))
    return out


# --------------------------------------------------------------------------- lectures

def _user(emp) -> str | None:
    return (emp.get("user_id") if hasattr(emp, "get") else None) or frappe.db.get_value("Employee", emp.name, "user_id")


def _listes(debut, fin) -> tuple[list, dict]:
    """Les listes d'appel du mois avec leurs lignes, et {ligne: jour du premier appel} lu dans l'historique (Version)."""
    lignes = frappe.db.sql(f"""
        SELECT l.name AS liste, l.date, c.name AS ligne, c.`{CHAMP_APPELE}` AS appele
        FROM `tab{LISTE}` l JOIN `tab{LIGNE_LISTE}` c ON c.parent = l.name AND c.parenttype = %(dt)s
        WHERE l.docstatus < 2 AND l.date BETWEEN %(d)s AND %(f)s AND l.type_liste IN %(types)s
    """, {"dt": LISTE, "d": debut, "f": fin, "types": LISTES_DU_JOUR}, as_dict=True)
    par_liste = {}
    for r in lignes:
        par_liste.setdefault(r.liste, {"name": r.liste, "date": r.date, "lignes": []})["lignes"].append(r.ligne)
    appeles_le = {}
    if par_liste:
        for v in frappe.db.sql("""
            SELECT DATE(creation) AS jour, data FROM `tabVersion`
            WHERE ref_doctype = %s AND docname IN %s ORDER BY creation
        """, (LISTE, tuple(par_liste)), as_dict=True):
            try:
                data = json.loads(v.data or "{}")
            except ValueError:
                continue
            for change in data.get("row_changed") or []:
                if len(change) < 4 or change[0] != "clients":
                    continue
                for champ, avant, apres in change[3]:
                    if champ == CHAMP_APPELE and cint(apres) and not cint(avant):
                        appeles_le.setdefault(change[2], v.jour)
    return list(par_liste.values()), appeles_le


def _conges(employee, debut, fin) -> set:
    rows = frappe.db.sql("""
        SELECT from_date, to_date FROM `tabLeave Application`
        WHERE employee = %s AND status = 'Approved' AND docstatus = 1 AND from_date <= %s AND to_date >= %s
    """, (employee, fin, debut))
    return jours_de_conge(rows, debut, fin)


def _entretiens_faits(debut, fin) -> int:
    return cint(frappe.db.sql(f"""
        SELECT COUNT(*) FROM `tab{TACHE}`
        WHERE custom_type_dintervention = 'Entretien' AND status = 'Completed' AND DATE(starts_on) BETWEEN %s AND %s
    """, (debut, fin))[0][0])


def _ses_rdv(user, debut, fin) -> list:
    return frappe.db.sql(f"""
        SELECT name, status, raison_annulation AS raison, starts_on, custom_client AS client FROM `tab{TACHE}`
        WHERE owner = %s AND custom_type_dintervention IN %s AND DATE(starts_on) BETWEEN %s AND %s
    """, (user, TYPES_RDV, debut, fin), as_dict=True)


def _annulees(debut, fin, jours) -> tuple[list, dict]:
    annulees = frappe.db.sql(f"""
        SELECT name, starts_on, recontacte_le, custom_client AS client, raison_annulation AS raison FROM `tab{TACHE}`
        WHERE status = 'Cancelled' AND custom_type_dintervention IN %s AND DATE(starts_on) BETWEEN %s AND %s
    """, (TYPES_RDV, debut, fin), as_dict=True)
    clients = tuple({t.client for t in annulees if t.client})
    reprises = defaultdict(list)
    if clients:
        noms = tuple(t.name for t in annulees)
        for r in frappe.db.sql(f"""
            SELECT custom_client AS client, DATE(creation) AS jour FROM `tab{TACHE}`
            WHERE custom_client IN %s AND name NOT IN %s AND status != 'Cancelled'
              AND creation BETWEEN %s AND %s
        """, (clients, noms, getdate(debut) - timedelta(days=jours), f"{getdate(fin) + timedelta(days=jours)} 23:59:59"),
                as_dict=True):
            reprises[r.client].append(r.jour)
    return annulees, dict(reprises)


def _clotures(user, debut, fin) -> list:
    return frappe.db.sql("""
        SELECT date_cloture, compte_le FROM `tabCloture Caisse`
        WHERE valide_par = %s AND date_cloture BETWEEN %s AND %s AND IFNULL(historique, 0) = 0 AND compte_le IS NOT NULL
    """, (user, debut, fin), as_dict=True)


# --------------------------------------------------------------------------- les conditions d'un mois

def conditions_rdv(employee, user, debut, fin, rc, aujourd_hui) -> list[dict]:
    listes, appeles_le = _listes(debut, fin)
    a = appels_du_jour(listes, appeles_le, _conges(employee, debut, fin), aujourd_hui, rc["appels_delai"])
    quand = "le jour même" if not rc["appels_delai"] else "le lendemain" if rc["appels_delai"] == 1 else f"sous {rc['appels_delai']} jours"
    entretiens = _entretiens_faits(debut, fin)
    r = rdv_tenus(_ses_rdv(user, debut, fin) if user else [])
    return [
        {"cle": "appels", "libelle": f"Clients des listes du jour appelés au plus tard {quand} ≥ {pourcent(rc['appels_min'])}",
         "ok": tenu(a["taux"], rc["appels_min"]),
         "mesure": "aucune liste" if a["taux"] is None else
                   f"{a['jour_meme']} / {a['clients']} clients appelés à temps ({pourcent(a['taux'], 1)})",
         "detail": {k: a[k] for k in ("clients", "jour_meme")} | {"retards": a["retards"][:30]}},
        {"cle": "entretiens", "libelle": f"Entretiens faits dans le mois ≥ {rc['entretiens_min']}",
         "ok": entretiens >= rc["entretiens_min"],
         "mesure": f"{entretiens} entretiens faits", "detail": {"entretiens": entretiens}},
        {"cle": "rdv_tenus", "libelle": f"Rendez-vous planifiés qui ont eu lieu ≥ {pourcent(rc['rdv_tenus_min'])}",
         "ok": tenu(r["taux"], rc["rdv_tenus_min"]),
         "mesure": "aucun rendez-vous conclu" if r["taux"] is None else
                   f"{r['faits']} / {r['faits'] + r['annules']} ({pourcent(r['taux'], 1)})"
                   + (f" · {r['hors']} annulé(s) pour une raison qui ne tient pas à elle, non compté(s)" if r["hors"] else "")
                   + (f" · {r['ouverts']} encore ouvert(s)" if r["ouverts"] else ""),
         "detail": {k: r[k] for k in ("faits", "annules", "hors", "ouverts")} | {"rates": r["rates"][:30]}},
    ]


def conditions_suivi(user, debut, fin, rc, aujourd_hui) -> list[dict]:
    c = caisses(_clotures(user, debut, fin) if user else [])
    annulees, reprises = _annulees(debut, fin, rc["recontact_jours"])
    p = rappels(annulees, reprises, rc["recontact_jours"], aujourd_hui)
    return [
        {"cle": "caisse", "libelle": f"Au plus {rc['caisses_retard_max']} caisse(s) comptée(s) après son jour",
         "ok": len(c["retards"]) <= rc["caisses_retard_max"],
         "mesure": "aucune caisse" if not c["total"] else
                   f"{c['jour_meme']} / {c['total']} le jour même · {len(c['retards'])} après",
         "detail": c},
        {"cle": "rappels", "libelle": f"Rendez-vous annulés rappelés sous {rc['recontact_jours']} jours ≥ {pourcent(rc['recontact_min'])}",
         "ok": tenu(p["taux"], rc["recontact_min"]),
         "mesure": "aucun rendez-vous annulé" if p["taux"] is None else
                   f"{p['a_temps']} / {p['total']} à temps ({pourcent(p['taux'], 1)})"
                   + (f" · {p['attente']} dans le délai" if p["attente"] else ""),
         "detail": {k: p[k] for k in ("a_temps", "total", "attente")} | {"en_retard": p["en_retard"][:30]}},
    ]


def lignes(emp, annee: int, debut: str, fin: str, rc: dict, aujourd_hui=None) -> list[dict]:
    """Les lignes de la prime « Relation client » de l'année : par mois écoulé ou en cours depuis la date de départ,
    un bloc Rendez-vous et un bloc Suivi & caisse avec leurs conditions."""
    aujourd_hui = getdate(aujourd_hui or nowdate())
    borne = min(getdate(fin), aujourd_hui, getdate(f"{cint(annee)}-12-31"))
    debut = max(getdate(debut), getdate(f"{cint(annee)}-01-01"))
    user = _user(emp)
    out = []
    for mois in mois_de(debut, borne, rc.get("depuis")):
        d, f = max(mois, getdate(rc["depuis"])), min(getdate(get_last_day(mois)), borne)
        en_cours = aujourd_hui <= getdate(get_last_day(mois))
        for typ, plein, conditions in (
            (LIGNE_BLOC_RDV, rc["bloc_rdv"], conditions_rdv(emp.name, user, str(d), str(f), rc, aujourd_hui)),
            (LIGNE_BLOC_SUIVI, rc["bloc_suivi"], conditions_suivi(user, str(d), str(f), rc, aujourd_hui)),
        ):
            part = part_des_conditions(conditions)
            out.append({"type": typ, "trimestre": trimestre_de(mois), "mois": str(mois)[:7], "debut": str(d),
                        "fin": str(f), "date_tache": str(f), "plein": flt(plein, PRECISION), "part_bloc": part,
                        "prime": flt(plein * part, PRECISION), "mois_payes": 1, "conditions": conditions,
                        "en_cours": en_cours, "part": 0.0, "client": None})
    return out


# --------------------------------------------------------------------------- prime annuelle

def base_annuelle(debut: str, fin: str) -> dict:
    """La base de sa prime de fin d'année : le CA HT livré (BL validés, retours en moins) des commandes rattachées à
    une tâche d'entretien ou de réparation faite — ce que l'agenda qu'elle remplit rapporte. Par mois de BL."""
    rows = frappe.db.sql(f"""
        SELECT DATE_FORMAT(dn.posting_date, '%%Y-%%m') AS mois, SUM(i.base_net_amount) AS ht,
               COUNT(DISTINCT i.against_sales_order) AS commandes
        FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
        WHERE dn.docstatus = 1 AND dn.posting_date BETWEEN %(d)s AND %(f)s
          AND i.against_sales_order IN (
              SELECT t.commande_client FROM `tab{TACHE}` t
              WHERE t.status = 'Completed' AND t.custom_type_dintervention IN %(types)s
                AND IFNULL(t.commande_client, '') != '')
        GROUP BY mois ORDER BY mois
    """, {"d": debut, "f": fin, "types": TYPES_CA}, as_dict=True)
    faites = dict(frappe.db.sql(f"""
        SELECT custom_type_dintervention, COUNT(*) FROM `tab{TACHE}`
        WHERE status = 'Completed' AND custom_type_dintervention IN %s AND DATE(starts_on) BETWEEN %s AND %s
        GROUP BY custom_type_dintervention
    """, (TYPES_CA, debut, fin)))
    mois = [{"mois": r.mois, "ht": flt(r.ht, PRECISION), "commandes": cint(r.commandes)} for r in rows]
    return {"total": flt(sum(m["ht"] for m in mois), PRECISION), "commandes": sum(m["commandes"] for m in mois),
            "entretiens": cint(faites.get("Entretien")), "reparations": cint(faites.get("Réparation")),
            "mois": mois, "debut": str(debut), "fin": str(fin)}
