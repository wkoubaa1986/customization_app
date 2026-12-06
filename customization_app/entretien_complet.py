"""Entretien complet (06/12/2026) — une réduction se gagne en changeant TOUS les filtres dus.

SA DEMANDE : « fidéliser, mais aussi ramener les clients qui ne font pas d'entretien, car ça fait gagner la vente des
pièces — un truc intelligent ». Mesuré le 06/12/2026 (copie de prod du 03/12, 12 mois) : T33 dû sur 754 visites, changé
195 fois ; minéral 530 / 16 ; alcalin 486 / 11 — et il a confirmé qu'ils sont à changer chaque année. Un T33 se vend
12 DT pour 2,4 DT de coût : une réduction de main d'œuvre qui fait changer ces filtres se paie toute seule.

LA RÈGLE : un bon marqué « entretien complet » (champ `entretien_complet` du « Bon de reduction » : bon de fidélité,
remise en service — réglages « Config Bons Reduction ») ne se retire de la main d'œuvre que si la commande porte tous
les filtres DUS chez ce client le jour de la commande.

« DUS » = les filtres de SA machine (pieces_a_changer : la machine vendue, ses cartouches déjà achetées) en retard ou
à changer dans les 30 jours. Un client à 5 étapes n'a ni minéral ni alcalin : on ne les lui demande jamais. Machine
inconnue (vendue avant le logiciel, sans échéancier) : on demande au moins un filtre sur la commande.

La membrane n'en fait pas partie (elle se change sur mesure du PPM), ni la lampe UV, ni la résine.

`filtres_dus`, `couverts`, `manquants`, `annuel_du`, `noms` sont PURES.
"""
from __future__ import annotations

import frappe
from frappe.utils import getdate, nowdate

from customization_app import pieces_a_changer as PC

FILTRES = ("pp", "udf", "cto", "t33", "mineral", "alcalin")
ANNUELS = ("t33", "mineral", "alcalin")          # changés une fois par an : ce qui fait le « grand entretien »
STATUTS_DUS = ("retard", "ancien", "bientot")
NOMS = {"pp": "PP", "udf": "UDF", "cto": "CTO", "t33": "T33", "mineral": "minéral", "alcalin": "alcalin"}


# ── Fonctions pures ──────────────────────────────────────────────────────────

def filtres_dus(detail: list | None) -> tuple[bool, list]:
    """(la machine du client est connue, les filtres dus dans l'ordre de l'osmoseur). PURE.
    `detail` : la sortie de pieces_a_changer.calculer ([{cle, statut}])."""
    suivis = {p.get("cle"): p.get("statut") for p in (detail or []) if p.get("cle") in FILTRES}
    return bool(suivis), [c for c in FILTRES if suivis.get(c) in STATUTS_DUS]


def annuel_du(detail: list | None) -> bool | None:
    """Un filtre annuel (T33, minéral, alcalin) est dû : c'est un « grand entretien ». None si le client n'a aucun
    filtre annuel connu (porte-filtre, machine inconnue) : on ne peut pas le dire. PURE."""
    suivis = {p.get("cle"): p.get("statut") for p in (detail or []) if p.get("cle") in ANNUELS}
    if not suivis:
        return None
    return any(s in STATUTS_DUS for s in suivis.values())


def couverts(articles: list | None) -> set:
    """Les filtres que ces articles remplacent. `articles` : [(code, groupe d'article)] — lignes de la commande et
    contenu de ses ensembles (packs d'entretien). PURE."""
    out = set()
    for code, groupe in articles or []:
        out |= PC.pieces_de_l_article(code or "", groupe or "")
    return out


def manquants(connu: bool, dus: list, sur_la_commande: set) -> list:
    """Ce qui manque à la commande pour être un entretien complet — [] si elle l'est. PURE.
    Machine inconnue : il faut au moins un filtre (« filtre » dans la liste rendue s'il n'y en a aucun)."""
    if not connu:
        a_un_filtre = any(c in FILTRES or str(c).startswith("pf:") for c in sur_la_commande or ())
        return [] if a_un_filtre else ["filtre"]
    return [c for c in dus if c not in (sur_la_commande or set())]


def noms(cles: list | None) -> str:
    """« PP, UDF, CTO et T33 » — pour une phrase. PURE."""
    mots = ["au moins un filtre" if c == "filtre" else NOMS.get(c, c) for c in cles or []]
    if len(mots) <= 1:
        return "".join(mots)
    return ", ".join(mots[:-1]) + " et " + mots[-1]


# ── Lecture ──────────────────────────────────────────────────────────────────

def etat_client(client: str | None, jour=None) -> dict:
    """{connu, dus, annuel, detail} — les filtres dus chez ce client ce jour-là. Ne lève jamais : sans réponse, la
    machine est « inconnue » (on demandera au moins un filtre)."""
    vide = {"connu": False, "dus": [], "annuel": None, "detail": []}
    if not client:
        return vide
    try:
        r = PC.pour_clients([client], str(getdate(jour or nowdate()))).get(client) or {}
    except Exception:
        frappe.log_error(title="Entretien complet — filtres dus de %s" % client, message=frappe.get_traceback())
        return vide
    detail = r.get("detail") or []
    connu, dus = filtres_dus(detail)
    return {"connu": connu, "dus": dus, "annuel": annuel_du(detail), "detail": detail}


def _articles_de_la_commande(doc) -> list:
    """[(code, groupe d'aujourd'hui)] des lignes de la commande et du contenu de ses ensembles."""
    codes = [l.item_code for l in (doc.get("items") or []) if l.item_code and (l.qty or 0) > 0]
    if not codes:
        return []
    # Le contenu des ensembles (packs d'entretien) : lu dans leur définition, car une commande pas encore
    # enregistrée (aperçu de l'écran du technicien) n'a pas encore ses lignes emballées.
    codes += [p.item_code for p in (doc.get("packed_items") or []) if p.item_code]
    ensembles = frappe.get_all("Product Bundle", filters={"new_item_code": ["in", list(set(codes))], "disabled": 0}, pluck="name")
    if ensembles:
        codes += frappe.get_all("Product Bundle Item", filters={"parent": ["in", ensembles]}, pluck="item_code", limit_page_length=0)
    groupes = dict(frappe.get_all("Item", filters={"name": ["in", list(set(codes))]}, fields=["name", "item_group"],
                                  as_list=True, limit_page_length=0))
    return [(c, groupes.get(c) or "") for c in codes]


def controle_commande(doc) -> dict:
    """{connu, dus, manque, phrase} — cette commande est-elle un entretien complet pour son client ?"""
    etat = etat_client(doc.get("customer"), doc.get("transaction_date") or nowdate())
    manque = manquants(etat["connu"], etat["dus"], couverts(_articles_de_la_commande(doc)))
    return {"connu": etat["connu"], "dus": etat["dus"], "manque": manque, "phrase": noms(manque)}
