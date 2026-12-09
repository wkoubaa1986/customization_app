"""Bonus de croissance des clients affectés — un ajout à la prime de VENTE, payé avec la prime annuelle.

Décisions du propriétaire (09/12/2026) :
- « le 1 % de plus de delta de chiffre d'affaires qui a augmenté » : +1 % sur la HAUSSE du chiffre d'affaires d'un
  client par rapport à l'année d'avant ;
- « la hausse est calculée que sur les clients affectés à chaque employé […] un client qui n'est pas le sien,
  exemple celui de Néjib, n'entre pas dans ce bonus » : seuls comptent les clients dont la fiche porte l'employé dans
  son équipe de vente (Sales Team du Customer) ; il va répartir les clients entre les vendeurs ;
- « oui à partir de 2027 pour la prime vente » : premier bonus sur 2027, 2026 sert de référence ;
- un client qui n'a rien acheté l'année d'avant n'a pas de bonus cette année-là : s'il est pro, c'est un « nouveau
  client » déjà payé 3 % pendant 12 mois (rapport_prime) — on ne paie pas deux fois l'acquisition (ma proposition,
  dite avant son « oui »).

Chiffre d'affaires d'un client = HT livré (BL validés, retours déduits), TOUS vendeurs confondus : tout ce que le client
achète, comme les autres mesures de ventes (voir la note « ventes sur bons de livraison »). Un client affecté à
plusieurs vendeurs : la hausse est partagée selon le % de l'équipe de vente (à parts égales s'il est vide).
L'affectation lue est celle de la fiche client au moment du calcul.
Année en cours : la hausse se lit sur la même période (du 1er janvier à aujourd'hui, contre la même période de l'année
d'avant) — c'est une indication, le bonus de l'année se calcule sur les deux années entières.

Branchement (Codex) : réglages `taux_croissance` / `depuis_croissance` dans Config Prime (DEFAUTS ci-dessous si
absents), `bonus_croissance(employee, annee, config)` pour un employé payé sur les ventes, ajouté à la prime annuelle.
"""
from __future__ import annotations

from datetime import date

import frappe
from frappe.utils import flt, getdate, nowdate

PRECISION = 3
DEFAUTS = {"taux_croissance": 0.01, "depuis_croissance": "2027-01-01"}
RAISON_SANS_REFERENCE = "rien acheté l’année d’avant (nouveau client : pas de bonus cette année)"
RAISON_SANS_HAUSSE = "pas de hausse"
RAISON_SANS_ACHAT = "aucun achat sur les deux périodes"


# --------------------------------------------------------------------------- règles (PURES)

def config(cfg: dict | None = None) -> dict:
    """PURE. Les réglages du bonus, ceux de `cfg` quand ils y sont."""
    cfg = cfg or {}
    return {"taux_croissance": flt(cfg.get("taux_croissance", DEFAUTS["taux_croissance"])),
            "depuis_croissance": cfg.get("depuis_croissance", DEFAUTS["depuis_croissance"])}


def actif(annee: int, regles: dict) -> bool:
    """PURE. Le bonus existe-t-il pour cette année ?"""
    depuis = regles.get("depuis_croissance")
    return bool(depuis) and int(annee) >= getdate(depuis).year and flt(regles.get("taux_croissance")) > 0


def _meme_jour(jour: date, annee: int) -> date:
    try:
        return jour.replace(year=annee)
    except ValueError:                      # 29 février → 28 février
        return jour.replace(year=annee, day=28)


def periodes(annee: int, aujourd_hui=None) -> dict:
    """PURE. La période mesurée et sa référence l'année d'avant. Année finie : les deux années entières ; année en
    cours : du 1er janvier à aujourd'hui, contre la même période de l'année d'avant (`en_cours`)."""
    annee = int(annee)
    aujourd_hui = getdate(aujourd_hui or nowdate())
    fin = date(annee, 12, 31)
    en_cours = aujourd_hui < fin
    if en_cours:
        fin = aujourd_hui
    return {"debut": date(annee, 1, 1), "fin": fin, "debut_ref": date(annee - 1, 1, 1),
            "fin_ref": _meme_jour(fin, annee - 1), "en_cours": en_cours}


def bonus_client(avant: float, apres: float, taux: float, part: float = 1.0) -> dict:
    """PURE. Le bonus d'UN client : `taux` × la hausse de son chiffre d'affaires × la part de l'employé dans son
    équipe de vente. Pas de référence (rien l'année d'avant) ou pas de hausse : 0, avec la raison."""
    avant, apres = flt(avant, PRECISION), flt(apres, PRECISION)
    hausse = flt(apres - avant, PRECISION)
    if avant <= 0:
        return {"avant": avant, "apres": apres, "hausse": 0.0, "part": part, "bonus": 0.0,
                "raison": RAISON_SANS_REFERENCE if apres > 0 else RAISON_SANS_ACHAT}
    if hausse <= 0:
        return {"avant": avant, "apres": apres, "hausse": hausse, "part": part, "bonus": 0.0, "raison": RAISON_SANS_HAUSSE}
    return {"avant": avant, "apres": apres, "hausse": hausse, "part": part,
            "bonus": flt(hausse * flt(taux) * flt(part), PRECISION), "raison": None}


def bonus_employe(clients: dict, taux: float) -> dict:
    """PURE. `clients` : {client: {"avant", "apres", "part"}} → {"lignes" (bonus décroissant), "total", "hausse",
    "clients", "en_hausse"}."""
    lignes = []
    for client, v in clients.items():
        lignes.append({"client": client, **bonus_client(v.get("avant"), v.get("apres"), taux, v.get("part", 1.0))})
    lignes.sort(key=lambda l: (-l["bonus"], -l["hausse"], l["client"]))
    payees = [l for l in lignes if l["bonus"] > 0]
    return {"lignes": lignes, "total": flt(sum(l["bonus"] for l in payees), PRECISION),
            "hausse": flt(sum(l["hausse"] * l["part"] for l in payees), PRECISION),
            "clients": len(lignes), "en_hausse": len(payees)}


def parts_equipe(pourcentages: list) -> list[float]:
    """PURE. Les parts (0–1) d'une équipe de vente : ses % s'ils sont remplis, sinon à parts égales."""
    n = len(pourcentages)
    if not n:
        return []
    total = sum(flt(p) for p in pourcentages)
    if total <= 0:
        return [1.0 / n] * n
    return [flt(p) / total for p in pourcentages]


# --------------------------------------------------------------------------- lectures

def _vendeur(employee: str) -> list[str]:
    """Les fiches Sales Person de l'employé : liées à sa fiche Employé, ou à son nom (comme rapport_prime)."""
    nom = frappe.db.get_value("Employee", employee, "employee_name")
    return frappe.get_all("Sales Person", or_filters={"employee": employee, "name": nom or employee}, pluck="name")


def clients_affectes(employee: str) -> dict[str, float]:
    """{client: part de l'employé} pour les clients dont la fiche porte l'employé dans son équipe de vente."""
    vendeurs = set(_vendeur(employee))
    if not vendeurs:
        return {}
    equipes = {}
    for r in frappe.db.sql("""
            SELECT st.parent, st.sales_person, st.allocated_percentage
            FROM `tabSales Team` st
            WHERE st.parenttype = 'Customer'
              AND st.parent IN (SELECT parent FROM `tabSales Team`
                                WHERE parenttype = 'Customer' AND sales_person IN %(v)s)
            ORDER BY st.parent, st.idx""", {"v": tuple(vendeurs)}, as_dict=True):
        equipes.setdefault(r.parent, []).append(r)
    out = {}
    for client, equipe in equipes.items():
        parts = parts_equipe([r.allocated_percentage for r in equipe])
        out[client] = flt(sum(p for r, p in zip(equipe, parts) if r.sales_person in vendeurs), 4)
    return out


def chiffre_affaires(clients, debut, fin) -> dict[str, float]:
    """{client: HT livré} sur la période : BL validés, retours déduits (montants négatifs), tous vendeurs."""
    clients = [c for c in clients if c]
    if not clients:
        return {}
    return {c: flt(v, PRECISION) for c, v in frappe.db.sql("""
        SELECT customer, SUM(base_net_total) FROM `tabDelivery Note`
        WHERE docstatus = 1 AND customer IN %(c)s AND posting_date BETWEEN %(d)s AND %(f)s
        GROUP BY customer""", {"c": tuple(clients), "d": debut, "f": fin})}


def bonus_croissance(employee: str, annee: int, cfg: dict | None = None, aujourd_hui=None) -> dict:
    """Le bonus de croissance de l'employé pour l'année. `actif` False avant `depuis_croissance` (rien à payer)."""
    regles = config(cfg)
    p = periodes(annee, aujourd_hui)
    base = {"annee": int(annee), "regles": regles, "periodes": {k: str(v) if isinstance(v, date) else v for k, v in p.items()},
            "actif": actif(annee, regles)}
    if not base["actif"]:
        return {**base, "lignes": [], "total": 0.0, "hausse": 0.0, "clients": 0, "en_hausse": 0}
    parts = clients_affectes(employee)
    avant = chiffre_affaires(parts, p["debut_ref"], p["fin_ref"])
    apres = chiffre_affaires(parts, p["debut"], p["fin"])
    clients = {c: {"avant": avant.get(c, 0.0), "apres": apres.get(c, 0.0), "part": part} for c, part in parts.items()}
    return {**base, **bonus_employe(clients, regles["taux_croissance"])}
