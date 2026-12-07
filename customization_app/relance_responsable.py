"""Qui relance la dette de quel client (sa demande du 07/12/2026).

Règle : la dette d'un client est relancée par SON VENDEUR (l'équipe de vente de la fiche client).
Les clients de certains vendeurs sont confiés à quelqu'un d'autre (ceux de Néjib → Salma), et un
client sans vendeur va à la personne réglée (Salma). Tout se règle dans « Config Prime », onglet
« Suivi des paiements ». La page « Relance paiements » montre le responsable de chaque dette et
un résumé par personne (`completer`).

Les fonctions marquées PURE ne lisent rien : elles se testent sans site.
"""

from __future__ import annotations

from collections import defaultdict

import frappe
from frappe.utils import cint, flt, getdate, nowdate

JOURS_RELANCE_DEFAUT = 15
MARQUEUR_PAIEMENT = "[RELANCE-PAIEMENT]"
SANS_RESPONSABLE = "Personne (à régler)"


def responsable_de(vendeurs, renvois: dict, employes_des_vendeurs: dict, defaut: str | None) -> dict:
    """PURE. Le responsable de la dette d'un client → {"employee", "vendeur", "raison"}.
    `vendeurs` : l'équipe de vente du client, dans l'ordre ; `renvois` : {vendeur: employé à qui
    ses clients sont confiés} ; `employes_des_vendeurs` : {vendeur: sa fiche Employé active} ;
    `defaut` : l'employé des clients sans vendeur. Le premier vendeur qui mène à quelqu'un gagne."""
    for vendeur in vendeurs or []:
        if renvois.get(vendeur):
            return {"employee": renvois[vendeur], "vendeur": vendeur, "raison": "confie"}
        if employes_des_vendeurs.get(vendeur):
            return {"employee": employes_des_vendeurs[vendeur], "vendeur": vendeur, "raison": "vendeur"}
    premier = (vendeurs or [None])[0]
    # Sans vendeur, ou vendeur sans fiche Employé active (parti) : la personne par défaut.
    return {"employee": defaut or None, "vendeur": premier, "raison": "sans_vendeur" if not premier else "vendeur_parti"}


def jours_sans_relance(derniere, jour) -> int | None:
    """PURE. Nombre de jours depuis la dernière relance ; None si le client n'a jamais été relancé."""
    if not derniere:
        return None
    return max((getdate(jour) - getdate(derniere)).days, 0)


def a_relancer(jours: int | None, rythme: int) -> bool:
    """PURE. Jamais relancé, ou dernière relance plus vieille que le rythme réglé."""
    return jours is None or jours > cint(rythme)


def resume_par_responsable(clients: list[dict]) -> list[dict]:
    """PURE. Le résumé par personne, la plus grosse dette d'abord : dette, clients, combien sont à
    relancer (et pour combien), combien n'ont jamais été relancés. `clients` : lignes complétées
    (`responsable`, `responsable_nom`, `total`, `a_relancer`, `jours_sans_relance`)."""
    par = {}
    for c in clients:
        cle = c.get("responsable") or ""
        r = par.setdefault(cle, {"employee": cle, "employee_name": c.get("responsable_nom") or SANS_RESPONSABLE,
                                 "dette": 0.0, "clients": 0, "a_relancer": 0, "dette_a_relancer": 0.0, "jamais": 0})
        r["dette"] += flt(c.get("total"))
        r["clients"] += 1
        if c.get("a_relancer"):
            r["a_relancer"] += 1
            r["dette_a_relancer"] += flt(c.get("total"))
        if c.get("jours_sans_relance") is None:
            r["jamais"] += 1
    out = sorted(par.values(), key=lambda r: -r["dette"])
    for r in out:
        r["dette"], r["dette_a_relancer"] = flt(r["dette"], 3), flt(r["dette_a_relancer"], 3)
    return out


# --------------------------------------------------------------------------- accès données

def reglage() -> dict:
    """Le réglage de « Config Prime » : {defaut, ras, renvois {vendeur: employé}, jours}."""
    if not frappe.db.exists("DocType", "Config Prime"):
        return {"defaut": None, "ras": None, "renvois": {}, "jours": JOURS_RELANCE_DEFAUT}
    cfg = frappe.get_cached_doc("Config Prime")
    return {"defaut": cfg.get("paiements_defaut") or None, "ras": cfg.get("paiements_ras") or None,
            "renvois": {l.sales_person: l.employee for l in cfg.get("paiements_renvois") or [] if l.sales_person and l.employee},
            "jours": cint(cfg.get("jours_relance")) or JOURS_RELANCE_DEFAUT}


def _employes_des_vendeurs() -> dict[str, str]:
    """{vendeur (Sales Person): sa fiche Employé ACTIVE} — par le lien de la fiche vendeur, sinon
    par le nom (la fiche « Sadok Bouziri » n'a pas de lien)."""
    rows = frappe.db.sql("""
        SELECT sp.name AS vendeur, e.name AS employee
        FROM `tabSales Person` sp
        JOIN `tabEmployee` e ON e.status = 'Active' AND (e.name = sp.employee OR (IFNULL(sp.employee, '') = '' AND e.employee_name = sp.name))
        WHERE sp.is_group = 0""", as_dict=True)
    return {r.vendeur: r.employee for r in rows}


def _vendeurs_des_clients(clients: list[str]) -> dict[str, list[str]]:
    if not clients:
        return {}
    out = defaultdict(list)
    for r in frappe.db.sql("""SELECT parent, sales_person FROM `tabSales Team`
                              WHERE parenttype = 'Customer' AND parent IN %s ORDER BY parent, idx""", (tuple(clients),), as_dict=True):
        out[r.parent].append(r.sales_person)
    return out


def _dernieres_relances(clients: list[str]) -> dict[str, object]:
    """{client: date de sa dernière relance de paiement tracée (appel, SMS ou e-mail)}."""
    if not clients:
        return {}
    return dict(frappe.db.sql("""SELECT reference_name, MAX(creation) FROM `tabComment`
                                 WHERE reference_doctype = 'Customer' AND comment_type = 'Comment'
                                   AND reference_name IN %s AND content LIKE %s
                                 GROUP BY reference_name""", (tuple(clients), "%" + MARQUEUR_PAIEMENT + "%")))


def completer(clients: list[dict], jour=None) -> dict:
    """Ajoute à chaque client de la page « Relance paiements » son responsable (`responsable`,
    `responsable_nom`, `responsable_raison`, `vendeur`), le nombre de jours depuis sa dernière
    relance et s'il est à relancer ; rend {"responsables": résumé par personne, "jours": rythme,
    "ras": qui relance les retenues à la source}."""
    r = reglage()
    jour = jour or nowdate()
    noms = [c["customer"] for c in clients]
    vendeurs = _vendeurs_des_clients(noms)
    employes = _employes_des_vendeurs()
    dernieres = _dernieres_relances(noms)
    trouves = {}
    for c in clients:
        qui = responsable_de(vendeurs.get(c["customer"]), r["renvois"], employes, r["defaut"])
        trouves[c["customer"]] = qui
    ids = {q["employee"] for q in trouves.values() if q["employee"]} | ({r["ras"]} if r["ras"] else set())
    noms_employes = dict(frappe.get_all("Employee", filters={"name": ["in", list(ids)]}, fields=["name", "employee_name"], as_list=True)) if ids else {}
    for c in clients:
        qui = trouves[c["customer"]]
        jours = jours_sans_relance(dernieres.get(c["customer"]), jour)
        c.update({"responsable": qui["employee"] or "", "responsable_nom": noms_employes.get(qui["employee"]) or "",
                  "responsable_raison": qui["raison"], "vendeur": qui["vendeur"] or "",
                  "jours_sans_relance": jours, "a_relancer": a_relancer(jours, r["jours"])})
    return {"responsables": resume_par_responsable(clients), "jours": r["jours"],
            "ras": {"employee": r["ras"], "employee_name": noms_employes.get(r["ras"]) or ""} if r["ras"] else None}
