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

08/12/2026 — SES RÈGLES : la main d'œuvre suit la CLASSE de la machine du client, comme l'installation (osmoseur
industriel → M-E-OI / M-R-OI, commercial → M-E-OC / M-R-OC ; `machine_pour`, `_codes_machines`) ; et un entretien
devient une RÉPARATION dès que le technicien change autre chose qu'un consommable (`declenche_reparation`,
`basculer_en_reparation`) — les groupes consommables se règlent dans « Regles Installation ».

`main_oeuvre_selon_machine`, `quand`, `choisir_article`, `couvrir`, `codes_avec_anciens`, `machine_pour`,
`correspondance_reparation`, `groupes_consommables`, `declenche_reparation` et `basculer_en_reparation` sont PURES.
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


# ── La machine du client et l'entretien qui devient réparation (08/12/2026) ──────────────────────
# SES RÈGLES : « s'il est pour un osmoseur industriel tu lui donnes le prix osmoseur [industriel] ; le commercial,
# considère-le comme la logique de l'installation dans les prix » — la classe d'une machine vient donc du même calcul
# que l'installation (installation_commande.code_machine) et ses articles de main d'œuvre de la même table
# (« Regles Installation » → Machines). Et : « ça devient une réparation s'il change autre chose que les pièces
# consommables » — voir `declenche_reparation`.
# Plusieurs machines chez le client : l'osmoseur d'abord (c'est lui qu'on entretient), le plus lourd d'abord.
PRIORITE_MACHINES = ("OI", "OC", "OD", "AD_IND", "AD", "UV_G", "UV", "PF")
# L'ancienne détection (pieces_a_changer) reconnaît aussi un osmoseur acheté ailleurs (le client rachète des
# post-filtres) : elle complète l'historique quand la famille n'y est pas.
ANCIENS_TYPES = {"osmoseur": "OD", "adoucisseur": "AD", "uv": "UV", "porte_filtre": "PF"}
FAMILLES = {"OI": "osmoseur", "OC": "osmoseur", "OD": "osmoseur", "AD_IND": "adoucisseur", "AD": "adoucisseur",
            "UV_G": "uv", "UV": "uv", "PF": "porte_filtre"}
CHAMPS_SERVICE = {"Entretien": "entretien", "Réparation": "reparation"}
GROUPES_NEUTRES = ("Main d’œuvre", "Livraison")          # ni consommable ni réparation
# Les groupes d'articles consommables par défaut (réglage « Regles Installation » → groupes_consommables) : relevés
# sur les commandes d'entretien de 2026 (copie de prod du 07/12/2026).
GROUPES_CONSOMMABLES_DEFAUT = (
    "RO Consommables & Kits d’entretien", "Filtres T33", "Cartouches anti-sédiment", "Cartouches à charbon",
    "Cartouches anti-calcaire", "Cartouches lavables", "Cartouches plissées (anti-bactériennes inf 1 micron)",
    "Membranes RO domestiques (≤100 GPD)", "Membranes RO commerciales (≤800 GPD)", "Membranes RO industrielles (4040/8040)",
    "Consommables & Accessoires",
)


def codes_avec_anciens(codes, anciens) -> list:
    """Les codes machine du client (OD, OC, OI, AD…), complétés par l'ancienne détection quand la famille manque, dans
    l'ordre de priorité. PURE."""
    out = {c for c in codes or () if c}
    familles = {FAMILLES.get(c) for c in out}
    for t in anciens or ():
        c = ANCIENS_TYPES.get(t)
        if c and t not in familles:
            out.add(c)
    return sorted(out, key=lambda c: (PRIORITE_MACHINES.index(c) if c in PRIORITE_MACHINES else len(PRIORITE_MACHINES), c))


def machine_pour(codes, machines: dict) -> str | None:
    """La machine retenue : la première, dans l'ordre de priorité, qui a ses articles d'entretien ou de réparation dans
    la table des machines (un filtre UV « toute la maison » sans article d'entretien laisse passer la suivante). PURE."""
    for c in sorted(codes or (), key=lambda c: (PRIORITE_MACHINES.index(c) if c in PRIORITE_MACHINES else len(PRIORITE_MACHINES), c)):
        m = (machines or {}).get(c) or {}
        if m.get("article_entretien") or m.get("article_reparation"):
            return c
    return None


def correspondance_reparation(machines: dict) -> dict:
    """{article d'entretien: article de réparation} de chaque machine qui a les deux. PURE."""
    return {m["article_entretien"]: m["article_reparation"] for m in (machines or {}).values()
            if m.get("article_entretien") and m.get("article_reparation")}


def groupes_consommables(texte) -> tuple:
    """Le réglage (un groupe par ligne) ; vide : la liste de départ. PURE."""
    groupes = tuple(g.strip() for g in str(texte or "").replace(",", "\n").split("\n") if g.strip())
    return groupes or GROUPES_CONSOMMABLES_DEFAUT


def declenche_reparation(code: str | None, groupe: str | None, est_machine: bool, consommables=GROUPES_CONSOMMABLES_DEFAUT) -> bool:
    """Changer cet article fait-il d'un entretien une RÉPARATION ? PURE.
    Non : une machine vendue, la main d'œuvre, la livraison, et les consommables — ce que `pieces_a_changer` sait suivre
    (cartouches, T33, minéral, alcalin, membranes, lampes UV, résine), un pack d'entretien (P-E-…), ou un article d'un
    groupe consommable du réglage. Oui : tout le reste (robinet, pompe, réservoir, raccord, adaptateur, pressostat…)."""
    c, g = (code or "").strip(), (groupe or "").strip()
    if not c or est_machine or g in GROUPES_NEUTRES:
        return False
    if PC.pieces_de_l_article(c, g) or c.upper().startswith("P-E-"):
        return False
    return g not in (consommables or ())


def basculer_en_reparation(lignes: list, declencheurs: set, correspondance: dict) -> tuple[list, list]:
    """Les lignes de la commande d'un ENTRETIEN où le technicien a changé une pièce qui n'est pas un consommable : la
    main d'œuvre d'entretien de chaque machine devient sa main d'œuvre de réparation (quantité gardée). PURE.
    `lignes` : [{item_code, qty, …}] ; `declencheurs` : les codes qui déclenchent la réparation.
    → (lignes, [(article d'entretien, article de réparation)] remplacés)."""
    if not any(l.get("item_code") in declencheurs for l in lignes or []):
        return list(lignes or []), []
    out, faits = [], []
    for l in lignes or []:
        rep = correspondance.get(l.get("item_code"))
        if rep:
            faits.append((l["item_code"], rep))
            l = dict(l, item_code=rep)
        out.append(l)
    return out, faits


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
    from customization_app.Maintenance.accessoires import UV

    # La pose de l’UV et les rachats de lampe restent dans PC.calculer (9 mois, sauf
    # activation automatique). Ne pas afficher un second appareil pour le même entretien.
    machines = [e for e in evenements or [] if e.get("machine")]
    osmoseurs = {e["echeancier"] for e in machines if e.get("echeancier") and e["machine"]["type"] == "osmoseur"}
    lie = any(e.get("code") == UV and e.get("echeancier") in osmoseurs for e in machines)
    types = {e["machine"]["type"] for e in machines
             if not (lie and e.get("code") == UV and (not e.get("echeancier") or e["echeancier"] in osmoseurs))}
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
        mo = _mo_du_client(client)
        code = (mo or {}).get(CHAMPS_SERVICE.get(type_intervention or ""))
        return code if code and frappe.db.exists("Item", {"name": code, "disabled": 0}) else None
    except Exception:
        frappe.log_error(title="Entretien proposé — main d'œuvre de %s" % client, message=frappe.get_traceback())
        return None


def main_oeuvre_du_client(client: str) -> dict | None:
    """{code, libelle, entretien, reparation} de la machine retenue chez ce client (voir `machine_pour`) ; None si on ne
    sait pas mieux que le défaut. Ne lève jamais."""
    try:
        return _mo_du_client(client)
    except Exception:
        frappe.log_error(title="Entretien proposé — machine de %s" % client, message=frappe.get_traceback())
        return None


def reglage_consommables() -> tuple:
    """Les groupes consommables réglés dans « Regles Installation » (vide : la liste de départ)."""
    from customization_app import installation_commande as IC

    try:
        return groupes_consommables(frappe.get_cached_doc(IC.REGLAGE).get("groupes_consommables"))
    except Exception:
        return GROUPES_CONSOMMABLES_DEFAUT


def declencheurs(codes) -> set:
    """Parmi ces articles, ceux qui font d'un entretien une réparation (voir `declenche_reparation`). Une « machine »
    est un appareil de la table des machines qui s'installe ou s'entretient : une vanne ou une bouteille d'adoucisseur
    vendue seule, un porte-filtre de rechange de l'osmoseur sont des PIÈCES."""
    from customization_app import installation_commande as IC

    codes = sorted({c for c in codes or () if c})
    if not codes:
        return set()
    r = IC.regles()
    infos = IC._infos_articles(codes)
    conso = reglage_consommables()
    out = set()
    for c in codes:
        i = infos.get(c) or {}
        code = IC.code_machine(i.get("item_group"), i.get(IC.CHAMP_CLASSE), r["groupes"])
        m = r["machines"].get(code) or {} if code else {}
        machine = bool(code) and c not in PC.PORTE_FILTRES_RECHANGE and bool(
            m.get("article_installation") or m.get("article_entretien") or m.get("mode") == IC.MODE_SELON or code in (IC.UV_SELON,))
        if declenche_reparation(c, i.get("item_group"), machine, conso):
            out.add(c)
    return out


def poser_defauts():
    """La liste de départ des groupes consommables, posée UNE fois dans « Regles Installation » (un champ ajouté à un
    réglage unique naît vide ; une ligne absente de tabSingles = jamais posé). Appelé après chaque migrate."""
    from customization_app import installation_commande as IC

    if not frappe.db.exists("DocType", IC.REGLAGE) or not frappe.get_meta(IC.REGLAGE).has_field("groupes_consommables"):
        return
    deja = frappe.db.sql("select 1 from `tabSingles` where doctype = %s and field = 'groupes_consommables'", IC.REGLAGE)
    if not deja:
        existants = [g for g in GROUPES_CONSOMMABLES_DEFAUT if frappe.db.exists("Item Group", g)]
        frappe.db.set_single_value(IC.REGLAGE, "groupes_consommables", "\n".join(existants), update_modified=False)
        frappe.clear_cache(doctype=IC.REGLAGE)


def _codes_machines(client: str) -> list:
    """Les machines que ce client a ACHETÉES chez nous, classées comme pour l'installation : le champ « Main d'œuvre
    comme » de l'article (Domestique, Commercial, Industriel), sinon son groupe dans « Regles Installation »."""
    from customization_app import installation_commande as IC

    if not client:
        return []
    r = IC.regles()
    articles = frappe.db.sql_list(
        """SELECT DISTINCT soi.item_code FROM `tabSales Order Item` soi
           JOIN `tabSales Order` so ON so.name = soi.parent
           WHERE so.docstatus = 1 AND so.customer = %s AND IFNULL(soi.item_code, '') != ''""", client)
    infos = IC._infos_articles(articles) if articles else {}
    q = {}
    for a in articles:
        i = infos.get(a) or {}
        code = IC.code_machine(i.get("item_group"), i.get(IC.CHAMP_CLASSE), r["groupes"])
        if code:
            q[code] = q.get(code, 0.0) + 1
    return list(IC.resoudre_uv(q))


def _mo_du_client(client: str) -> dict | None:
    from customization_app import installation_commande as IC

    if not client:
        return None
    r = IC.regles()
    codes = codes_avec_anciens(_codes_machines(client), _lecture(client)["machines"])
    code = machine_pour(codes, r["machines"])
    if not code:
        return None
    m = r["machines"][code]
    return {"code": code, "libelle": m.get("libelle") or code, "entretien": m.get("article_entretien") or None,
            "reparation": m.get("article_reparation") or None, "machines": codes}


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
                "service": False, "repare": False, "hors_stock": a_moi <= 0, "stock": a_moi if a_moi > 0 else flt(au_magasin.get(i.name)),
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
