"""« Entretien proposé » sur l'écran de commande du technicien (06/12/2026).

SA DEMANDE : « détecter le type d'entretien selon le type d'osmoseur et l'historique pour faciliter le choix du
technicien ». Mesuré (copie de prod du 03/12/2026, 12 mois) : la machine du client est connue 9 fois sur 10 ; les
préfiltres prédits « à changer » le sont plus de 9 fois sur 10 ; T33 / minéral / alcalin sont dus presque à chaque
visite et rarement changés (195 sur 754) — personne ne les propose.

CE MODULE prépare, à l'ouverture de l'écran :
  - la MAIN D'ŒUVRE selon la machine du client (osmoseur domestique, adoucisseur, filtre UV, porte-filtre) au lieu de
    toujours « osmoseur domestique » ;
  - les FILTRES DUS chez lui (pieces_a_changer), chacun avec un article réel (historique_client.propositions_entretien :
    le lien validé du catalogue, sinon la référence qu'il a déjà achetée, sinon la famille), son prix dans la liste du
    client et ce que le technicien en a dans SON stock. Un bouton les ajoute tous ; chaque ligne se retire.
Rien n'est imposé : c'est une proposition. La membrane n'est jamais proposée sur son âge (contrôle du PPM).

`main_oeuvre_selon_machine`, `quand`, `choisir_article` et `couvrir` sont PURES.
"""
from __future__ import annotations

import frappe
from frappe.utils import cint, flt, getdate, nowdate

from customization_app import entretien_complet as EC
from customization_app import pieces_a_changer as PC

PREFIXES = {"Entretien": "M-E-", "Réparation": "M-R-"}       # l'installation garde son défaut : la machine n'est pas encore là
SUFFIXES = {"osmoseur": "OD", "adoucisseur": "Ad", "uv": "UV", "porte_filtre": "PF"}
ORDRE = ("osmoseur", "adoucisseur", "uv", "porte_filtre")
NOMS_MACHINES = {"osmoseur": "osmoseur", "adoucisseur": "adoucisseur", "uv": "filtre UV", "porte_filtre": "porte-filtre"}


# ── Fonctions pures ──────────────────────────────────────────────────────────

def main_oeuvre_selon_machine(type_intervention: str | None, machines) -> str | None:
    """Le code de main d'œuvre qui va avec la machine du client — None si on ne sait pas mieux que le défaut. PURE.
    Un osmoseur l'emporte (c'est lui qu'on entretient d'abord) ; sinon la seule machine connue, ou la plus lourde."""
    prefixe = PREFIXES.get(type_intervention or "")
    connues = [m for m in ORDRE if m in set(machines or ())]
    if not prefixe or not connues:
        return None
    return prefixe + SUFFIXES[connues[0]]


def quand(statut: str, retard_jours: int) -> str:
    """« en retard de 3 mois » / « à changer » / « dans le mois » / « très ancien ». PURE."""
    if statut == "ancien":
        return "très ancien : à vérifier sur place"
    if statut == "bientot":
        return "à changer dans le mois"
    mois = cint(retard_jours) // 30
    return "en retard de %d mois" % mois if mois >= 1 else "à changer"


def choisir_article(candidats: list | None, mon_stock: dict | None) -> dict | None:
    """Parmi les articles possibles d'un filtre (déjà triés : catalogue, déjà acheté, famille), celui que le technicien
    A dans son stock ; à défaut le premier. PURE."""
    candidats = [a for a in candidats or [] if a.get("code")]
    if not candidats:
        return None
    for a in candidats:
        if flt((mon_stock or {}).get(a["code"])) > 0:
            return a
    return candidats[0]


def couvrir(candidats: list | None, besoin, mon_stock: dict | None) -> tuple[list, list]:
    """(les articles à mettre au panier pour couvrir TOUT le besoin d'une ligne, les filtres restés sans article). PURE.
    Un seul article s'il en existe un qui couvre tout (le pack PP + UDF + CTO) ; sinon un par filtre — « UDF + CTO »
    sans pack donne une cartouche UDF ET une cartouche CTO, jamais une seule des deux. À chaque pas : l'article qui
    couvre le plus de filtres encore manquants, à égalité celui que le technicien a dans son stock, puis l'ordre donné.
    `candidats` : [{code, pieces: [filtres couverts]}]."""
    reste = set(besoin or ())
    valides = [a for a in candidats or [] if a.get("code") and set(a.get("pieces") or ()) & reste]
    choisis = []
    while reste:
        utiles = [a for a in valides if set(a.get("pieces") or ()) & reste and a not in choisis]
        if not utiles:
            break
        plus = max(len(set(a["pieces"]) & reste) for a in utiles)
        a = choisir_article([a for a in utiles if len(set(a["pieces"]) & reste) == plus], mon_stock)
        choisis.append(a)
        reste -= set(a["pieces"])
    ordre = list(besoin or ())                       # rendus dans l'ordre de l'osmoseur (PP, UDF, CTO…), pas du tirage
    choisis.sort(key=lambda a: min([ordre.index(c) for c in a["pieces"] if c in ordre] or [len(ordre)]))
    return choisis, [c for c in ordre if c in reste]


# ── Lecture ──────────────────────────────────────────────────────────────────

def machines_du_client(evenements: list | None) -> set:
    types = {e["machine"]["type"] for e in evenements or [] if e.get("machine")}
    if any((e.get("achat") or set()) & {"membrane", "t33", "mineral", "alcalin"} for e in evenements or []):
        types.add("osmoseur")                        # il rachète membrane ou post-filtres : il a un osmoseur
    return types


def _lecture(client: str) -> dict:
    """{machines, detail, pieces (regroupées)} du client — vide pour un revendeur (il achète pour son stock)."""
    vide = {"machines": set(), "detail": [], "pieces": []}
    if not client:
        return vide
    groupe = frappe.db.get_value("Customer", client, "customer_group")
    if groupe and groupe in PC._groupes_b2b():
        return vide
    evts, noms_articles = PC.evenements_par_client([client])
    evts = evts.get(client, [])
    detail = PC.calculer(evts, PC.regles(), nowdate(), noms_articles)
    return {"machines": machines_du_client(evts), "detail": detail, "pieces": PC.regrouper(detail)}


def main_oeuvre(client: str, type_intervention: str | None) -> str | None:
    """Le code de main d'œuvre selon la machine de ce client, s'il existe et n'est pas désactivé. Ne lève jamais."""
    try:
        code = main_oeuvre_selon_machine(type_intervention, _lecture(client)["machines"])
        return code if code and frappe.db.exists("Item", {"name": code, "disabled": 0}) else None
    except Exception:
        frappe.log_error(title="Entretien proposé — main d'œuvre de %s" % client, message=frappe.get_traceback())
        return None


def proposer(client: str, mon_stock: dict | None, prix_de, magasin: str | None = None) -> dict:
    """Ce que l'écran montre : {connu, machines, lignes, controles}. Ne lève jamais (sans réponse : rien de proposé).

    `mon_stock` : {article: quantité} du technicien ; `prix_de(codes)` → {code: prix} dans la liste du client.
    Une ligne : {cle, libelle, quand, statut, article: {item_code, item_name, image, uom, prix, stock, hors_stock}
    ou None, note}."""
    vide = {"connu": False, "machines": [], "lignes": [], "controles": []}
    try:
        return _proposer(client, mon_stock or {}, prix_de, magasin)
    except Exception:
        frappe.log_error(title="Entretien proposé — %s" % client, message=frappe.get_traceback())
        return vide


def _proposer(client: str, mon_stock: dict, prix_de, magasin: str | None) -> dict:
    from customization_app import historique_client as HC

    lu = _lecture(client)
    dues = [p for p in lu["pieces"] if p.get("statut") in EC.STATUTS_DUS]
    controles = [{"libelle": p.get("libelle") or "", "message": p.get("message") or ""}
                 for p in lu["pieces"] if p.get("statut") == "controle"]
    connu = bool(lu["machines"]) or bool(lu["detail"])
    machines = [NOMS_MACHINES[m] for m in ORDRE if m in lu["machines"]]
    if not dues:
        return {"connu": connu, "machines": machines, "lignes": [], "controles": controles}
    try:
        propositions, _photos = HC.propositions_entretien({"pieces": dues, "detail": lu["detail"]}, HC.echeancier(client))
    except Exception:                                # le catalogue ne répond pas : la proposition reste, sans article
        frappe.log_error(title="Entretien proposé — articles de %s" % client, message=frappe.get_traceback())
        propositions = {}
    # Une ligne due peut demander plusieurs articles (« UDF + CTO » sans pack : une cartouche chacune).
    choix = {}
    for p in dues:
        besoin = [c for c in (p.get("membres") or p["cle"].split("+")) if c]
        besoin.sort(key=lambda c: EC.FILTRES.index(c) if c in EC.FILTRES else len(EC.FILTRES))   # PP, UDF, CTO, T33…
        candidats = (propositions.get(p["cle"]) or {}).get("articles") or []
        # un candidat sans filtres déclarés vaut pour toute la ligne
        choix[p["cle"]] = couvrir([dict(a, pieces=a.get("pieces") or besoin) for a in candidats], besoin, mon_stock)
    codes = sorted({a["code"] for articles, _reste in choix.values() for a in articles})
    infos = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", codes]},
                                              fields=["name", "item_name", "image", "stock_uom"], limit_page_length=0)} if codes else {}
    prix = prix_de(codes) if codes else {}
    au_magasin = dict(frappe.get_all("Bin", filters={"warehouse": magasin, "item_code": ["in", codes]},
                                     fields=["item_code", "actual_qty"], as_list=True)) if codes and magasin else {}
    def fiche(code):
        i = infos.get(code)
        if not i:
            return None
        a_moi = flt(mon_stock.get(i.name))
        return {"item_code": i.name, "item_name": i.item_name or i.name, "image": i.image or "", "uom": i.stock_uom or "",
                "service": False, "hors_stock": a_moi <= 0, "stock": a_moi if a_moi > 0 else flt(au_magasin.get(i.name)),
                "prix": prix.get(i.name)}

    lignes = []
    for p in dues:
        articles, reste = choix[p["cle"]]
        articles = [(a, fiche(a["code"])) for a in articles]
        reste = list(reste) + [c for a, f in articles if not f for c in a["pieces"]]
        articles = [(a, f) for a, f in articles if f]
        quand_ = quand(p["statut"], p.get("retard_jours") or 0)
        seul = len(articles) == 1 and not reste          # un article pour toute la ligne : son libellé (« Pack filtre… »)
        for a, f in articles:
            lignes.append({"cle": p["cle"] if seul else "+".join(a["pieces"]), "statut": p["statut"], "quand": quand_, "article": f,
                           "libelle": (p.get("libelle") or p["cle"]) if seul else EC.noms(a["pieces"]) or p.get("libelle") or p["cle"],
                           "note": ""})
        if reste or not articles:
            lignes.append({"cle": "+".join(reste) or p["cle"], "statut": p["statut"], "quand": quand_, "article": None,
                           "libelle": (EC.noms(reste) if articles else "") or p.get("libelle") or p["cle"],
                           "note": (propositions.get(p["cle"]) or {}).get("message") or "Référence à choisir sur place."})
    return {"connu": connu, "machines": machines, "lignes": lignes, "controles": controles}
