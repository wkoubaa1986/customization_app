"""Inventaire du Magasin — bouton de la page « Stock par entrepôt » (demande du 27/10/2026).

Un inventaire = une fiche « Inventaire Magasin » sur l'entrepôt Magasin du réglage, avec une ligne par article
suivi en stock au Magasin (une ligne de Bin au Magasin, ou rangé dans une zone), photo et description lues
sur l'article. Chaque ligne se compte PAR EMPLACEMENT : une case par zone de l'article (« Magasin - A1 »,
« Magasin - B2 »…), la somme des cases est la quantité comptée, comparée à la quantité système. Seules les zones
de l'ESPACE du Magasin (réglage `espace_inventaire`, « Magasin » par défaut) font des cases : les zones du Hall
appartiennent à l'entrepôt Hall, qui a son propre stock. Un article sans zone dans cet espace a une seule case
« Non rangé » ; une case peut être ajoutée pour un emplacement où l'article a été trouvé : la zone est AUSSITÔT
ajoutée aux emplacements de l'article (fiche article), et retirable tant que l'inventaire est ouvert.

Le comptage s'enregistre au fil de l'eau (lignes modifiées seulement : plusieurs personnes peuvent compter en
même temps). La quantité système d'une ligne est relue AU MOMENT où elle est comptée : l'écart mesure ce
qui manque ou dépasse à cet instant. À la clôture, l'écart de chaque ligne comptée est appliqué au stock du
moment (rapproché = système actuel + écart). Les totaux positifs ou nuls passent par « Stock Reconciliation » ;
les totaux négatifs par une sortie ou entrée de stock, car ERPNext refuse un rapprochement négatif.
Les cases négatives représentent des pièces manquantes dans un appareil. Les articles non comptés ne bougent pas.

Inventaires PARTIELS (demande du 27/10, « des fois c'est trop grand ») : à l'ouverture on choisit un périmètre =
des zones de l'espace (et/ou « Non rangé ») ; la feuille ne contient que les articles rangés dans ces zones (un
article rangé à deux endroits garde toutes ses cases : le compté reste comparable au système). Sans périmètre =
tout le Magasin. Plusieurs inventaires peuvent être ouverts en même temps si leurs périmètres ne se recoupent pas ;
un inventaire complet exclut tous les autres. La liste montre, zone par zone, la date du dernier inventaire clôturé.

Inventaires PAR ARTICLES (demande du 19/11/2026) : au lieu de zones, on choisit des articles ; la feuille ne contient
qu'eux, avec toutes leurs cases (on voit où chacun est rangé). Champ `articles` de la fiche. Un tel inventaire ne
« couvre » aucune zone (l'historique par zone l'ignore) et ne reçoit pas les articles arrivés au Magasin entre-temps.
RÈGLE COMMUNE : un article n'est jamais sur deux feuilles ouvertes à la fois — un inventaire par zones qui contient un
article en cours d'inventaire par articles est refusé, et inversement.

Accès : rôle « Inventaire Magasin » (koubaawassim, Nejib Koubaa, Hedi ibidhii — responsable principal du
magasin — par patch) ou System Manager.
"""

from __future__ import annotations

import json
import math

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime, nowdate, strip_html

from customization_app import stock_entrepots as S
from customization_app import zones_magasin as Z

INV = "Inventaire Magasin"
ROLE = "Inventaire Magasin"
ROLES = {ROLE, "System Manager"}
EN_COURS, TERMINE, ANNULE = "En cours", "Terminé", "Annulé"
SANS_ZONE = "__sans__"          # la case unique d'un article sans zone
HISTORIQUE_DEPUIS = "2026-10-01"    # la liste montre TOUS les inventaires depuis cette date (demande du 02/11/2026)
LONGUEUR_DESCRIPTION = 160
ESPACE_DEFAUT = "Magasin"


# ── Taux de valorisation : plafond par la marge minimale (demande du 02/11/2026) ───────────────────────────────
# Sur la feuille, chaque ligne montre le taux de valorisation de l'article DANS L'ENTREPÔT (Bin) et le responsable
# peut le changer. Un taux saisi ne peut pas dépasser le PLAFOND : le prix de vente le plus bas de nos listes de
# prix, ramené hors TVA, moins la marge minimale du réglage « Config Marge Minimale » (15 % par défaut). Au-delà,
# l'article se vendrait sous la marge plancher à ce prix-là. Le taux système au-dessus du plafond est signalé.

def plafond_taux(prix_bas_ttc: float, tva_pct: float, marge_pct: float, base: str = "Prix de vente HT") -> float | None:
    """Le coût maximal qui laisse la marge `marge_pct` au prix TTC le plus bas. Pure.
    Marge sur le prix de vente : coût ≤ prix HT × (1 − t) ; marge sur le coût : coût ≤ prix HT ÷ (1 + t)."""
    prix, t = flt(prix_bas_ttc), flt(marge_pct) / 100.0
    if prix <= 0 or t < 0:
        return None
    prix_ht = prix / (1 + flt(tva_pct) / 100.0)
    return flt(prix_ht / (1 + t) if base == "Coût d'achat" else prix_ht * (1 - t), 3)


def _plafonds(codes: list[str]) -> dict[str, dict]:
    """item_code → {plafond, prix_bas, liste_bas, tva, marge} d'après le prix de vente le plus bas des listes de
    vente actives (valide à ce jour, unité de stock ou sans unité) et la TVA de l'article (19 % si inconnue)."""
    if not codes:
        return {}
    from customization_app import marge_minimale as MM
    r = MM.reglage()
    marge_pct, base = flt(r.get("taux")) if r.get("actif") else 0.0, r.get("base") or MM.BASE_PRIX
    rows = frappe.db.sql("""select ip.item_code, ip.price_list, ip.price_list_rate, ip.uom, i.stock_uom
                            from `tabItem Price` ip join `tabPrice List` pl on pl.name = ip.price_list
                            join tabItem i on i.name = ip.item_code
                            where ip.selling = 1 and pl.selling = 1 and pl.enabled = 1 and ip.item_code in %(codes)s
                              and ip.price_list_rate > 0 and (ip.valid_from is null or ip.valid_from <= %(j)s)
                              and (ip.valid_upto is null or ip.valid_upto >= %(j)s)
                            order by ip.price_list_rate""", {"codes": tuple(codes), "j": nowdate()}, as_dict=True)
    bas = {}
    for x in rows:
        if x.uom and x.uom != x.stock_uom:
            continue
        bas.setdefault(x.item_code, {"prix_bas": flt(x.price_list_rate, 3), "liste_bas": x.price_list})
    out = {}
    for c in codes:
        b = bas.get(c)
        if not b:
            continue
        tva = MM.taux_tva_article(c)
        tva = 19.0 if tva is None else flt(tva)
        out[c] = {"plafond": plafond_taux(b["prix_bas"], tva, marge_pct, base), "prix_bas": b["prix_bas"],
                  "liste_bas": b["liste_bas"], "tva": tva, "marge": marge_pct}
    return out


# ── Accès ─────────────────────────────────────────────────────────────────────

def est_autorise(user: str | None = None) -> bool:
    return bool(ROLES & set(frappe.get_roles(user)))


def _acces():
    if not est_autorise():
        frappe.throw(_("L’inventaire du Magasin est réservé au rôle « Inventaire Magasin »."), frappe.PermissionError)


# ── Calcul pur ────────────────────────────────────────────────────────────────

def cases_valides(cases, zones_connues: set[str] | None = None) -> dict[str, float]:
    """{zone: quantité} des cases renseignées (vides ignorées, négatif = pièces manquantes). `zones_connues` : les zones
    acceptées (SANS_ZONE toujours)."""
    out = {}
    for zone, q in (cases or {}).items():
        if q in (None, "") or not zone:
            continue
        if zones_connues is not None and zone != SANS_ZONE and zone not in zones_connues:
            continue
        try:
            quantite = float(q)
        except (TypeError, ValueError, OverflowError):
            frappe.throw(_("Quantité invalide pour la zone {0}.").format(zone))
        if not math.isfinite(quantite):
            frappe.throw(_("Quantité invalide pour la zone {0}.").format(zone))
        out[zone] = flt(quantite, 6)
    return out


def sommer_cases(cases: dict[str, float]) -> float:
    return flt(sum(flt(q) for q in cases.values()), 6)


def quantite_rapprochee(qte_systeme_comptage: float, qte_comptee: float, qte_systeme_actuelle: float) -> float:
    """L'écart mesuré au comptage s'applique au stock du moment, y compris un manque négatif."""
    return flt(qte_systeme_actuelle + (qte_comptee - qte_systeme_comptage), 6)


def _charger_cases(l) -> dict[str, float]:
    try:
        return {k: flt(v, 6) for k, v in (json.loads(l.comptes) if l.comptes else {}).items()}
    except (TypeError, ValueError):
        return {}


# ── Lecture ───────────────────────────────────────────────────────────────────

def espace() -> str | None:
    """L'espace dont les zones font les cases : réglage, sinon l'espace nommé « Magasin » s'il existe."""
    e = frappe.db.get_single_value(S.CONFIG, "espace_inventaire")
    if e and frappe.db.get_value(Z.DOCTYPE_ZONE, e, "est_espace"):
        return e
    return ESPACE_DEFAUT if frappe.db.get_value(Z.DOCTYPE_ZONE, ESPACE_DEFAUT, "est_espace") else None


def zones_de_l_espace(esp: str | None = None) -> list[dict]:
    """L'espace lui-même puis ses zones (« Magasin », « Magasin - A1 »…) ; sans espace connu, toutes les zones."""
    esp = esp or espace()
    filtres = {"name": ["in", [esp] + frappe.get_all(Z.DOCTYPE_ZONE, filters={"espace": esp}, pluck="name")]} if esp else {}
    return frappe.get_all(Z.DOCTYPE_ZONE, filters=filtres, fields=["name", "espace", "code", "est_espace"],
                          order_by="est_espace desc, espace, code")


def _espace_inventaire(v):
    if v.get("controle_stock") and v.entrepot == frappe.db.get_single_value(S.CONFIG, "entrepot_hall"):
        return "Hall"
    return espace()


def _zones_par_article(esp=None) -> dict[str, list[str]]:
    """Les zones de chaque article DANS l'espace de l'inventaire (les zones du Hall sont ignorées)."""
    connues = {z.name for z in zones_de_l_espace(esp)}
    out = {}
    for r in frappe.get_all(Z.DOCTYPE_LIEN, filters={"parenttype": "Item", "zone": ["in", list(connues) or [""]]},
                            fields=["parent", "zone"], order_by="parent, idx"):
        out.setdefault(r.parent, []).append(r.zone)
    return out


def _articles_magasin(magasin: str, perimetre: list[str] | None = None) -> list[dict]:
    """Les articles suivis en stock au Magasin : actifs, suivis en stock, avec une ligne de Bin au Magasin
    (même à zéro) ou rangés dans une zone de l'espace du Magasin. Quantité et taux du moment.
    Les modèles sont inclus : Aqua World autorise leur stock propre (CustomStockLedgerEntry).
    Les ensembles non stockés restent exclus ; leur stock est porté par leurs composants.
    `perimetre` (inventaire partiel) : seuls les articles rangés dans une de ces zones — ou sans zone de l'espace
    si `SANS_ZONE` en fait partie."""
    zones = _zones_par_article()
    p = set(perimetre or [])
    def dedans(code):
        return not p or bool(set(zones.get(code, [])) & p) or (SANS_ZONE in p and not zones.get(code))
    rows = frappe.db.sql("""select i.name item_code, i.item_name, coalesce(b.actual_qty, 0) actual_qty,
                                   coalesce(b.valuation_rate, 0) valuation_rate, i.valuation_rate taux_article
                            from tabItem i
                            left join tabBin b on b.item_code = i.name and b.warehouse = %(m)s
                            where i.disabled = 0 and i.is_stock_item = 1
                              and (b.name is not null or i.name in %(ranges)s)
                            order by i.item_name, i.name""", {"m": magasin, "ranges": list(zones) or [""]}, as_dict=True)
    return [{"item_code": r.item_code, "item_name": r.item_name, "qte_systeme": flt(r.actual_qty, 6),
             "taux": flt(r.valuation_rate, 6) or flt(r.taux_article, 6),
             "zones": Z.SEPARATEUR.join(zones.get(r.item_code, [])) or None}
            for r in rows if dedans(r.item_code)]


def _perimetre(v) -> list[str]:
    return [z for z in (v.get("perimetre") or "").split(Z.SEPARATEUR) if z]


def _articles_choisis(v) -> list[str]:
    """Les articles d'un inventaire PAR ARTICLES (vide pour un inventaire par zones ou complet)."""
    return [a for a in (v.get("articles") or "").split(Z.SEPARATEUR) if a]


MAX_ARTICLES_LIBELLE = 4


def libelle_perimetre(zones: list[str], codes: dict[str, str] | None = None, articles: list[str] | None = None) -> str:
    """« Tout le Magasin », les codes des zones (« A1, A2, Non rangé »), ou les articles choisis
    (« Articles : Acc020-A, Acc020-B (+3) »). PURE."""
    if articles:
        debut = ", ".join(articles[:MAX_ARTICLES_LIBELLE])
        reste = len(articles) - MAX_ARTICLES_LIBELLE
        return "Articles : %s%s" % (debut, " (+%d)" % reste if reste > 0 else "")
    if not zones:
        return "Tout le Magasin"
    codes = codes or {}
    return ", ".join("Non rangé" if z == SANS_ZONE else codes.get(z) or z for z in zones)


def est_complet(zones: list[str], articles: list[str]) -> bool:
    """Ni zones ni articles choisis = l'inventaire de TOUT le Magasin. PURE."""
    return not zones and not articles


def articles_deja_en_cours(voulus, feuilles_ouvertes: dict) -> tuple:
    """Un article n'est jamais sur deux feuilles ouvertes. -> (inventaire, [articles communs]) du premier conflit,
    ou (None, []). `feuilles_ouvertes` : {inventaire: articles de sa feuille}. PURE."""
    voulus = set(voulus or [])
    for nom, presents in (feuilles_ouvertes or {}).items():
        communs = sorted(voulus & set(presents or []))
        if communs:
            return nom, communs
    return None, []


def _codes_zones() -> dict[str, str]:
    return {z.name: (z.name if z.est_espace else z.code) for z in zones_de_l_espace()}


def derniers_comptages_par_zone(codes: list[str], entrepots: list[str]) -> dict[tuple[str, str], dict]:
    """Photographie du dernier comptage clôturé, par article ET entrepôt, pour la vue Solde.
    Une case non renseignée reste inconnue (pas zéro). Les mouvements ne portent pas de zone :
    ces quantités sont datées, elles ne constituent pas un stock permanent par emplacement."""
    if not codes or not entrepots:
        return {}
    rows = frappe.db.sql("""select * from (
        select l.item_code, v.entrepot, v.name inventaire, l.compte_le, l.comptes, l.zones,
               row_number() over (partition by l.item_code, v.entrepot
                                  order by l.compte_le desc, v.termine_le desc, l.name desc) rang
        from `tabInventaire Magasin Ligne` l join `tabInventaire Magasin` v on v.name = l.parent
        where l.compte = 1 and v.statut = %(statut)s
          and l.item_code in %(codes)s and v.entrepot in %(entrepots)s
        ) comptages where rang = 1""",
        {"statut": TERMINE, "codes": codes, "entrepots": entrepots}, as_dict=True)
    libelles = _codes_zones()
    out = {}
    for r in rows:
        cases = _charger_cases(r)
        if not cases:
            continue
        zones = list(dict.fromkeys([z for z in (r.zones or "").split(Z.SEPARATEUR) if z] + list(cases)))
        out[(r.item_code, r.entrepot)] = {
            "inventaire": r.inventaire, "compte_le": str(r.compte_le) if r.compte_le else None,
            "total_compte": sommer_cases(cases),
            "zones": [{"zone": z, "libelle": "Non rangé" if z == SANS_ZONE else libelles.get(z, z),
                       "qte": cases.get(z)} for z in zones],
        }
    return out


def perimetres_se_recoupent(a: list[str], b: list[str]) -> bool:
    """Deux périmètres se recoupent s'ils partagent une zone, ou si l'un est « tout le Magasin ». PURE."""
    return not a or not b or bool(set(a) & set(b))


def _infos_articles(codes: list[str]) -> dict[str, dict]:
    if not codes:
        return {}
    return {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", codes]},
                                              fields=["name", "image", "description", "item_group", "stock_uom"])}


def _zones_choix(esp=None) -> list[dict]:
    return [{"name": z.name, "espace": z.espace, "code": z.code, "est_espace": cint(z.est_espace)}
            for z in zones_de_l_espace(esp)]


def _ecritures(v) -> list[dict]:
    return [{"doctype": dt, "name": v.get(champ)} for champ, dt in (
        ("rapprochement", "Stock Reconciliation"), ("sortie_stock", "Stock Entry"),
        ("entree_stock", "Stock Entry")) if v.get(champ)]


def _resume(v) -> dict:
    employee = frappe.db.get_value("Controle Stock Mensuel", v.controle_stock, "employee") if v.get("controle_stock") else None
    return {"name": v.name, "entrepot": v.entrepot, "date": str(v.date), "statut": v.statut,
            "controle_stock": v.get("controle_stock"),
            "compteur_designe": frappe.db.get_value("Employee", employee, "employee_name") if employee else None,
            "ouvert_par": frappe.utils.get_fullname(v.ouvert_par) if v.ouvert_par else None,
            "nb_lignes": cint(v.nb_lignes), "nb_comptes": cint(v.nb_comptes), "nb_ecarts": cint(v.nb_ecarts),
            "valeur_ecarts": flt(v.valeur_ecarts, 3), "valeur_manquants": flt(v.valeur_manquants, 3),
            "termine_le": str(v.termine_le) if v.termine_le else None,
            "termine_par": frappe.utils.get_fullname(v.termine_par) if v.termine_par else None,
            "rapprochement": v.rapprochement, "ecritures": _ecritures(v), "note": v.note, "nb_bouges": cint(v.nb_bouges),
            "nb_zones_ajoutees": cint(v.nb_zones_ajoutees), "nb_sans_taux": cint(v.nb_sans_taux),
            "perimetre": _perimetre(v), "articles": _articles_choisis(v),
            "complet": est_complet(_perimetre(v), _articles_choisis(v)),
            "perimetre_libelle": libelle_perimetre(_perimetre(v), _codes_zones(), _articles_choisis(v))}


def en_cours():
    """Le dernier inventaire ouvert (il peut y en avoir plusieurs, partiels : voir `ouverts`)."""
    return frappe.db.get_value(INV, {"statut": EN_COURS}, "name", order_by="creation desc")


def ouverts(entrepot=None) -> list[str]:
    if entrepot:
        return frappe.db.sql_list("""select name from `tabInventaire Magasin`
            where statut=%s and entrepot=%s order by creation for update""", (EN_COURS, entrepot))
    return frappe.get_all(INV, filters={"statut": EN_COURS}, pluck="name", order_by="creation")


def _historique_zones() -> list[dict]:
    """Pour chaque zone de l'espace (et « Non rangé ») : l'inventaire ouvert qui la couvre, et le dernier clôturé
    qui la couvrait (un inventaire complet couvre tout)."""
    zones = [{"name": z.name, "libelle": z.name if z.est_espace else z.code} for z in zones_de_l_espace()
             if not z.est_espace] + [{"name": SANS_ZONE, "libelle": "Non rangé"}]
    termines = frappe.get_all(INV, filters={"statut": TERMINE}, fields=["name", "termine_le", "perimetre", "articles"],
                              order_by="termine_le desc")
    en_cours_ = frappe.get_all(INV, filters={"statut": EN_COURS}, fields=["name", "perimetre", "articles"])
    def couvre(inv, z):
        if (inv.articles or "").strip():        # inventaire par articles : quelques articles, aucune zone entière
            return False
        p = [x for x in (inv.perimetre or "").split(Z.SEPARATEUR) if x]
        return not p or z in p
    for z in zones:
        o = next((i for i in en_cours_ if couvre(i, z["name"])), None)
        t = next((i for i in termines if couvre(i, z["name"])), None)
        z["en_cours"] = o.name if o else None
        z["dernier"] = str(t.termine_le) if t else None
        z["dernier_inventaire"] = t.name if t else None
    return zones


@frappe.whitelist()
def inventaires_etat():
    """L'inventaire ouvert (s'il y en a un) et TOUS les inventaires terminés / annulés depuis HISTORIQUE_DEPUIS
    (demande du 02/11/2026 : « au moins tous les inventaires faits sur le Magasin à partir du 1er octobre 2026 » ;
    la liste s'arrêtait aux dix derniers)."""
    _acces()
    ouvert = en_cours()
    dernieres = [_resume(frappe.get_doc(INV, n)) for n in
                 frappe.get_all(INV, filters={"statut": ["!=", EN_COURS], "date": [">=", HISTORIQUE_DEPUIS]},
                                pluck="name", order_by="creation desc")]
    m = S.magasin()
    return {"magasin": m, "libelle": frappe.db.get_value("Warehouse", m, "warehouse_name") or m,
            "en_cours": _resume(frappe.get_doc(INV, ouvert)) if ouvert else None,
            "ouverts": [_resume(frappe.get_doc(INV, n)) for n in ouverts()], "dernieres": dernieres,
            "historique_depuis": HISTORIQUE_DEPUIS, "responsable": S.est_responsable(),
            "zones": _zones_choix(), "sans_zone": SANS_ZONE, "zones_historique": _historique_zones()}


# ── Écriture ──────────────────────────────────────────────────────────────────

def _sauver(v):
    v.flags.ignore_permissions = True
    v.save()


def _recalculer(v):
    lignes = [{"qte_systeme": l.qte_systeme, "qte_comptee": l.qte_comptee if l.compte else None,
               "taux": flt(l.get("taux_saisi"), 6) or l.taux} for l in v.lignes]
    bilan = S.calculer_ecarts(lignes)
    for l, calc in zip(v.lignes, lignes):
        l.ecart = calc["ecart"] or 0
        l.valeur_ecart = calc["valeur_ecart"] or 0
    v.update(bilan)
    v.nb_lignes = len(v.lignes)


def _ligne_article(magasin: str, code: str) -> dict | None:
    """La ligne de feuille d'un article actif suivi en stock, même s'il n'a encore ni stock ni zone au Magasin."""
    i = frappe.db.get_value("Item", code, ["item_name", "disabled", "is_stock_item", "valuation_rate"], as_dict=True)
    if not i or i.disabled or not i.is_stock_item:
        return None
    b = frappe.db.get_value("Bin", {"item_code": code, "warehouse": magasin}, ["actual_qty", "valuation_rate"], as_dict=True) or {}
    return {"item_code": code, "item_name": i.item_name, "qte_systeme": flt(b.get("actual_qty"), 6),
            "taux": flt(b.get("valuation_rate"), 6) or flt(i.valuation_rate, 6),
            "zones": Z.SEPARATEUR.join(_zones_par_article().get(code, [])) or None}


@frappe.whitelist(methods=["POST"])
def ouvrir_inventaire(zones=None, articles=None):
    """Ouvre un inventaire du Magasin : complet (rien de choisi), PARTIEL par zones (liste de zones de l'espace et/ou
    `SANS_ZONE`) ou PAR ARTICLES (liste de codes). Un inventaire ouvert au même périmètre est repris ; un périmètre
    qui recoupe un inventaire ouvert est refusé (un complet exclut tout le reste ; un article n'est jamais sur deux
    feuilles ouvertes)."""
    _acces()
    zones = json.loads(zones) if isinstance(zones, str) else (zones or [])
    articles = json.loads(articles) if isinstance(articles, str) else (articles or [])
    zones, articles = list(dict.fromkeys(zones)), list(dict.fromkeys(a for a in articles if a))
    if zones and articles:
        frappe.throw(_("Choisissez des zones OU des articles, pas les deux dans le même inventaire."))
    connues = {z.name for z in zones_de_l_espace()} | {SANS_ZONE}
    inconnues = [z for z in zones if z not in connues]
    if inconnues:
        frappe.throw(_("Zone hors de l’espace {0} : {1}").format(espace() or "du Magasin", ", ".join(inconnues)))
    m = S.magasin()
    S._verifier_entrepot(m)
    frappe.db.get_value("Warehouse", m, "name", for_update=True)

    # La feuille que cet inventaire aurait : par articles, les articles choisis ; sinon ceux du périmètre.
    if articles:
        du_magasin = {a["item_code"]: a for a in _articles_magasin(m)}
        lignes = []
        for code in articles:
            ligne = du_magasin.get(code) or _ligne_article(m, code)
            if not ligne:
                frappe.throw(_("{0} n’est pas un article actif suivi en stock.").format(code))
            lignes.append(ligne)
        lignes.sort(key=lambda l: ((l["item_name"] or l["item_code"] or "").lower(), l["item_code"]))
    else:
        lignes = _articles_magasin(m, zones)

    feuilles_par_articles = {}
    for n in ouverts(m):
        doc = frappe.get_doc(INV, n)
        p, arts = _perimetre(doc), _articles_choisis(doc)
        if arts:
            if articles and set(arts) == set(articles) and not doc.get("controle_stock"):
                return n
            if est_complet(zones, articles):
                frappe.throw(_("L’inventaire {0} ({1}) est en cours : clôturez-le avant d’ouvrir un inventaire de tout le Magasin.")
                             .format(n, libelle_perimetre(p, None, arts)))
            feuilles_par_articles[n] = [l.item_code for l in doc.lignes]
            continue
        if articles:
            if est_complet(p, arts):
                frappe.throw(_("L’inventaire {0} de tout le Magasin est en cours : reprenez-le ou clôturez-le d’abord.").format(n))
            feuilles_par_articles[n] = [l.item_code for l in doc.lignes]      # un partiel par zones : ses articles sont pris
            continue
        if set(p) == set(zones):
            return n
        if perimetres_se_recoupent(p, zones):
            frappe.throw(_("L’inventaire {0} ({1}) est en cours sur ce périmètre : reprenez-le ou clôturez-le d’abord.")
                         .format(n, libelle_perimetre(p, _codes_zones())))
    autre, communs = articles_deja_en_cours([l["item_code"] for l in lignes], feuilles_par_articles)
    if autre:
        frappe.throw(_("{0} {1} déjà en cours d’inventaire dans {2} : clôturez-le d’abord, ou retirez {3} de votre choix.").format(
            ", ".join(communs[:5]) + (" (+%d)" % (len(communs) - 5) if len(communs) > 5 else ""),
            "est" if len(communs) == 1 else "sont", autre, "cet article" if len(communs) == 1 else "ces articles"))

    v = frappe.new_doc(INV)
    v.update({"entrepot": m, "date": nowdate(), "statut": EN_COURS, "ouvert_par": frappe.session.user,
              "perimetre": Z.SEPARATEUR.join(zones) or None, "articles": Z.SEPARATEUR.join(articles) or None})
    for a in lignes:
        v.append("lignes", a)
    _recalculer(v)
    v.flags.ignore_permissions = True
    v.insert()
    return v.name


@frappe.whitelist()
def apercu_ouverture():
    """Ce que le dialogue « Ouvrir un inventaire » montre AVANT d'ouvrir : chaque article du Magasin avec son stock et
    ses zones (l'écran en déduit les articles de chaque zone), et l'inventaire ouvert qui le porte déjà."""
    _acces()
    pris = {}
    for n in ouverts(S.magasin()):
        for l in frappe.get_doc(INV, n).lignes:
            pris[l.item_code] = n
    articles = _articles_magasin(S.magasin())
    # La photo de l'article : on reconnaît une pièce à l'œil bien plus vite qu'à son code.
    images = dict(frappe.get_all("Item", filters={"name": ["in", [a["item_code"] for a in articles] or [""]]},
                                 fields=["name", "image"], as_list=True))
    return {"articles": [{"code": a["item_code"], "nom": a["item_name"], "qte": a["qte_systeme"],
                          "zones": [z for z in (a["zones"] or "").split(Z.SEPARATEUR) if z],
                          "image": images.get(a["item_code"]) or "",
                          "en_cours": pris.get(a["item_code"])} for a in articles]}


def _ouvert(name):
    v = frappe.get_doc(INV, name, for_update=True)
    if v.statut != EN_COURS:
        frappe.throw(_("Cet inventaire n’est plus en cours ({0}).").format(v.statut))
    return v


def _rafraichir(v) -> bool:
    """Les lignes NON comptées suivent le stock du jour ; les articles arrivés au Magasin depuis l'ouverture
    s'ajoutent à la feuille. Une ligne comptée garde sa quantité système du comptage (c'est l'écart qui compte).
    Rend True si quelque chose a changé (la fiche est alors enregistrée)."""
    qtes = S._quantites([l.item_code for l in v.lignes], [v.entrepot])
    change = False
    zones = _zones_par_article(_espace_inventaire(v)) if v.get("controle_stock") else None
    for l in v.lignes:
        if zones is not None:
            emplacements = Z.SEPARATEUR.join(zones.get(l.item_code, []))
            if set(emplacements.split(Z.SEPARATEUR)) != set((l.zones or "").split(Z.SEPARATEUR)):
                l.zones = emplacements
                l.comptes = None
                l.compte, l.qte_comptee = 0, 0
                l.compte_le, l.compte_par = None, None
                change = True
        if l.compte:
            continue
        nouveau = qtes.get((l.item_code, v.entrepot), 0.0)
        if abs(flt(nouveau, 6) - flt(l.qte_systeme, 6)) > 1e-6:
            l.qte_systeme = nouveau
            change = True
    presents = {l.item_code for l in v.lignes}
    # Un inventaire PAR ARTICLES garde les articles choisis : les nouveaux venus du Magasin ne le concernent pas.
    nouveaux = [] if _articles_choisis(v) else [
        a for a in _articles_magasin(v.entrepot, _perimetre(v)) if a["item_code"] not in presents]
    if nouveaux:
        change = True
        for a in nouveaux:
            v.append("lignes", a)
        v.lignes.sort(key=lambda l: ((l.item_name or l.item_code or "").lower(), l.item_code))
        for i, l in enumerate(v.lignes, 1):
            l.idx = i
    if change:
        _recalculer(v)
        _sauver(v)
    return change


@frappe.whitelist()
def detail_inventaire(name):
    _acces()
    v = frappe.get_doc(INV, name)
    if v.statut == EN_COURS:
        _rafraichir(v)
    infos = _infos_articles([l.item_code for l in v.lignes])
    qtes = S._quantites([l.item_code for l in v.lignes], [v.entrepot]) if v.statut == EN_COURS else {}
    responsable = S.est_responsable()
    plafonds = _plafonds([l.item_code for l in v.lignes]) if responsable else {}
    taux_bin = ({r.item_code: flt(r.valuation_rate, 6) for r in
                 frappe.get_all("Bin", filters={"warehouse": v.entrepot, "item_code": ["in", [l.item_code for l in v.lignes]]},
                                fields=["item_code", "valuation_rate"])} if responsable and v.statut == EN_COURS else {})
    lignes = []
    for l in v.lignes:
        i = infos.get(l.item_code) or {}
        cases = _charger_cases(l)
        pf = plafonds.get(l.item_code) or {}
        taux_actuel = taux_bin.get(l.item_code, flt(l.taux, 6)) if v.statut == EN_COURS else flt(l.taux, 6)
        actuelle = qtes.get((l.item_code, v.entrepot), flt(l.qte_systeme, 6)) if v.statut == EN_COURS \
            else (flt(l.qte_systeme_cloture, 6) if l.compte else flt(l.qte_systeme, 6))
        lignes.append({"item_code": l.item_code, "item_name": l.item_name, "image": i.get("image"),
                       "description": (strip_html(i.get("description") or "").strip()[:LONGUEUR_DESCRIPTION]
                                       if (i.get("description") or "").strip() != (l.item_name or "").strip() else ""),
                       "groupe": i.get("item_group"), "uom": i.get("stock_uom"),
                       "zones": [z for z in (l.zones or "").split(Z.SEPARATEUR) if z],
                       "cases": cases, "compte": cint(l.compte),
                       "qte_systeme": flt(l.qte_systeme, 6), "qte_actuelle": flt(actuelle, 6),
                       "bouge": abs(flt(actuelle, 6) - flt(l.qte_systeme, 6)) > 1e-6 if l.compte else False,
                       "qte_comptee": flt(l.qte_comptee, 6) if l.compte else None,
                       "ecart": flt(l.ecart, 6) if l.compte else None, "taux": flt(l.taux, 3),
                       "taux_saisi": flt(l.get("taux_saisi"), 3), "taux_actuel": flt(taux_actuel, 3),
                       "plafond": pf.get("plafond"), "prix_bas": pf.get("prix_bas"), "liste_bas": pf.get("liste_bas"),
                       "tva": pf.get("tva"), "marge_min": pf.get("marge"),
                       "taux_hors_plafond": bool(pf.get("plafond") and flt(_taux(l), 6) > flt(pf["plafond"], 6) + 1e-6),
                       "valeur_ecart": flt(l.valeur_ecart, 3) if l.compte else None,
                       "qte_rapprochee": flt(l.qte_rapprochee, 6) if v.statut == TERMINE and l.compte else None,
                       "commentaire": l.commentaire, "sans_taux": cint(l.sans_taux),
                       "compte_par": frappe.utils.get_fullname(l.compte_par) if l.compte_par else None,
                       "compte_le": str(l.compte_le) if l.compte_le else None,
                       "zones_ajoutees": _zones_ajoutees(l)})
    esp = _espace_inventaire(v)
    return {"fiche": _resume(v), "zones": _zones_choix(esp), "espace": esp, "sans_zone": SANS_ZONE,
            "lignes": lignes, "voir_valeur": S.est_responsable()}


@frappe.whitelist(methods=["POST"])
def enregistrer_inventaire(name, comptes):
    """comptes : {item_code: {"cases": {zone: qte|null}, "commentaire": s}} — les lignes envoyées seulement
    (sauvegarde partielle au fil du comptage). Une ligne dont toutes les cases sont vides redevient « non comptée »."""
    _acces()
    v = _ouvert(name)
    comptes = S._dict_json(comptes)
    if not comptes:
        return _resume(v)
    zones_connues = {z.name for z in zones_de_l_espace(_espace_inventaire(v))}
    codes = [l.item_code for l in v.lignes if l.item_code in comptes]
    qtes = S._quantites(codes, [v.entrepot])
    for l in v.lignes:
        c = comptes.get(l.item_code)
        if c is None:
            continue
        cases = cases_valides(c.get("cases"), zones_connues)
        l.comptes = json.dumps(cases, ensure_ascii=False) if cases else None
        l.compte = 1 if cases else 0
        l.qte_comptee = sommer_cases(cases) if cases else 0
        l.commentaire = (c.get("commentaire") or "")[:140] or None
        if cases:
            # La quantité système est celle de L'INSTANT du comptage : l'écart dit ce qui manque maintenant.
            l.qte_systeme = qtes.get((l.item_code, v.entrepot), 0.0)
            l.compte_par, l.compte_le = frappe.session.user, now_datetime()
        else:
            l.compte_par, l.compte_le = None, None
    _recalculer(v)
    _sauver(v)
    return dict(_resume(v), enregistre_le=str(now_datetime()))


def _ligne(v, item_code):
    l = next((l for l in v.lignes if l.item_code == item_code), None)
    if not l:
        frappe.throw(_("Article absent de cette feuille : {0}").format(item_code))
    return l


def _zones_ajoutees(l) -> list[str]:
    return [z for z in (l.zones_ajoutees or "").split(Z.SEPARATEUR) if z]


def _poser_zones(l, esp=None):
    """Réécrit les emplacements de la ligne d'après la fiche article (zones de l'espace seulement)."""
    l.zones = Z.SEPARATEUR.join(_zones_par_article(esp).get(l.item_code, [])) or None


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def rechercher_articles(doctype, txt, searchfield, start, page_len, filters):
    """Recherche pour le comptage : articles actifs stockés, y compris modèles et stock nul."""
    _acces()
    _ouvert(S._dict_json(filters).get("inventaire"))
    if doctype != "Item":
        frappe.throw(_("Cette recherche est réservée aux articles."))
    return frappe.db.sql("""select name, item_name from tabItem
        where disabled = 0 and is_stock_item = 1
          and (name like %(txt)s or item_name like %(txt)s or description like %(txt)s)
        order by item_name, name limit %(limit)s offset %(start)s""",
        {"txt": f"%{txt or ''}%", "limit": min(max(cint(page_len), 1), 50), "start": max(cint(start), 0)})


@frappe.whitelist(methods=["POST"])
def ajouter_article(name, item_code, zone):
    """Ajoute un article existant et son emplacement dans le périmètre, sans toucher aux comptages."""
    _acces()
    v = _ouvert(name)
    if v.get("controle_stock"):
        frappe.throw(_("Ce recomptage porte sur les articles en écart du contrôle validé."))
    frappe.db.get_value("Warehouse", v.entrepot, "name", for_update=True)
    autres = frappe.db.sql("""select v.name from `tabInventaire Magasin` v
        join `tabInventaire Magasin Ligne` l on l.parent=v.name
        where v.entrepot=%s and v.statut=%s and v.name!=%s and l.item_code=%s limit 1 for update""",
        (v.entrepot, EN_COURS, v.name, item_code))
    if autres:
        frappe.throw(_("Cet article figure déjà dans l’inventaire {0}.").format(autres[0][0]))
    i = frappe.db.get_value("Item", item_code, ["item_name", "disabled", "is_stock_item", "valuation_rate"], as_dict=True)
    if not i or i.disabled or not i.is_stock_item:
        frappe.throw(_("Choisissez un article actif suivi en stock."))
    connues = {z.name for z in zones_de_l_espace()} | {SANS_ZONE}
    if zone not in connues or (_perimetre(v) and zone not in _perimetre(v)):
        frappe.throw(_("Choisissez une zone du périmètre de cet inventaire."))
    if zone == SANS_ZONE and _zones_par_article().get(item_code):
        frappe.throw(_("Cet article possède déjà un emplacement : choisissez sa zone."))
    l = next((l for l in v.lignes if l.item_code == item_code), None)
    if l is None:
        b = frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": v.entrepot},
                                ["actual_qty", "valuation_rate"], as_dict=True) or {}
        l = v.append("lignes", {"item_code": item_code, "item_name": i.item_name,
                                "qte_systeme": flt(b.get("actual_qty"), 6),
                                "taux": flt(b.get("valuation_rate"), 6) or flt(i.valuation_rate, 6)})
    if zone != SANS_ZONE and Z._ajouter(item_code, zone):
        Z._resynchroniser(item_code)
        l.zones_ajoutees = Z.SEPARATEUR.join(_zones_ajoutees(l) + [zone])
    _poser_zones(l)
    # Inventaire par articles : l'article ajouté en cours de route rejoint la liste des articles choisis.
    if _articles_choisis(v) and item_code not in _articles_choisis(v):
        v.articles = Z.SEPARATEUR.join(_articles_choisis(v) + [item_code])
    v.lignes.sort(key=lambda ligne: ((ligne.item_name or ligne.item_code or "").lower(), ligne.item_code))
    for idx, ligne in enumerate(v.lignes, 1):
        ligne.idx = idx
    _recalculer(v)
    _sauver(v)
    return {"item_code": item_code, "zones": (l.zones or "").split(Z.SEPARATEUR) if l.zones else []}


@frappe.whitelist(methods=["POST"])
def ajouter_emplacement(name, item_code, zone):
    """« ＋ » sur une ligne : la zone est AUSSITÔT ajoutée aux emplacements de l'article (fiche article), et la
    feuille gagne une case. Zones de l'espace du Magasin seulement."""
    _acces()
    v = _ouvert(name)
    l = _ligne(v, item_code)
    esp = _espace_inventaire(v)
    if zone not in {z.name for z in zones_de_l_espace(esp)}:
        frappe.throw(_("{0} n’est pas un emplacement de l’espace {1}.").format(zone, espace() or "du Magasin"))
    if Z._ajouter(item_code, zone):
        Z._resynchroniser(item_code)
        l.zones_ajoutees = Z.SEPARATEUR.join(_zones_ajoutees(l) + [zone])
    _poser_zones(l, esp)
    _sauver(v)
    return {"zones": [z for z in (l.zones or "").split(Z.SEPARATEUR) if z], "zones_ajoutees": _zones_ajoutees(l)}


@frappe.whitelist(methods=["POST"])
def retirer_emplacement(name, item_code, zone):
    """✕ sur une case ajoutée pendant CET inventaire : la zone est retirée de l'article (erreur de « ＋ »)."""
    _acces()
    v = _ouvert(name)
    l = _ligne(v, item_code)
    if zone not in _zones_ajoutees(l):
        frappe.throw(_("{0} n’a pas été ajouté pendant cet inventaire : retirez-le depuis la page Zones.").format(zone))
    Z._retirer(item_code, zone)
    Z._resynchroniser(item_code)
    l.zones_ajoutees = Z.SEPARATEUR.join(z for z in _zones_ajoutees(l) if z != zone) or None
    cases = _charger_cases(l)
    if zone in cases:
        del cases[zone]
        l.comptes = json.dumps(cases, ensure_ascii=False) if cases else None
        l.compte = 1 if cases else 0
        l.qte_comptee = sommer_cases(cases) if cases else 0
    _poser_zones(l, _espace_inventaire(v))
    _recalculer(v)
    _sauver(v)
    return {"zones": [z for z in (l.zones or "").split(Z.SEPARATEUR) if z], "zones_ajoutees": _zones_ajoutees(l)}


def _taux(l) -> float:
    """Le taux pour le rapprochement : celui saisi à la clôture (`taux_saisi`, la main de l'utilisateur), sinon
    celui photographié, sinon la fiche article, sinon le dernier achat."""
    if flt(l.get("taux_saisi"), 6) > 0:
        return flt(l.taux_saisi, 6)
    if flt(l.taux, 6) > 0:
        return flt(l.taux, 6)
    r = frappe.db.get_value("Item", l.item_code, ["valuation_rate", "last_purchase_rate"], as_dict=True) or {}
    return flt(r.get("valuation_rate"), 6) or flt(r.get("last_purchase_rate"), 6)


def _preparer_cloture(v) -> dict:
    """Relit le stock du moment et pose, sur chaque ligne comptée, la quantité rapprochée (système actuel +
    écart du comptage). Rend le bilan de ce qui va se passer — PURE côté base : rien n'est enregistré."""
    qtes = S._quantites([l.item_code for l in v.lignes], [v.entrepot])
    # Taux du moment dans l'entrepôt : une ligne SANS écart de quantité mais au taux saisi différent entre quand
    # même dans l'écriture (quantité inchangée, nouveau taux) — sinon le taux changé dans l'application ne serait
    # jamais appliqué au stock (demande du 02/11/2026). ERPNext garde une ligne dont seul le taux change.
    taux_bin = {r.item_code: flt(r.valuation_rate, 6) for r in
                frappe.get_all("Bin", filters={"warehouse": v.entrepot, "item_code": ["in", [l.item_code for l in v.lignes]]},
                               fields=["item_code", "valuation_rate"])}
    bouges, sans_taux, a_rapprocher, zones_nouvelles, taux_seuls = [], [], [], [], set()
    for l in v.lignes:
        if not l.compte:
            continue
        actuelle = qtes.get((l.item_code, v.entrepot), 0.0)
        l.qte_systeme_cloture = actuelle
        if v.get("controle_stock") and taux_bin.get(l.item_code, 0) > 0:
            l.taux = taux_bin[l.item_code]
            l.taux_saisi = 0
        l.qte_rapprochee = quantite_rapprochee(flt(l.qte_systeme, 6), flt(l.qte_comptee, 6), actuelle)
        l.bouge = 1 if abs(flt(actuelle, 6) - flt(l.qte_systeme, 6)) > 1e-6 else 0
        if l.bouge:
            bouges.append({"item_code": l.item_code, "item_name": l.item_name, "qte_systeme": flt(l.qte_systeme, 6),
                           "qte_actuelle": flt(actuelle, 6), "qte_comptee": flt(l.qte_comptee, 6),
                           "qte_rapprochee": flt(l.qte_rapprochee, 6)})
        l.sans_taux = 0
        if abs(flt(l.qte_rapprochee, 6) - flt(actuelle, 6)) > 1e-6:
            if flt(l.qte_rapprochee, 6) != 0 and _taux(l) <= 0:
                l.sans_taux = 1
                sans_taux.append({"item_code": l.item_code, "item_name": l.item_name,
                                  "qte_rapprochee": flt(l.qte_rapprochee, 6)})
            else:
                a_rapprocher.append(l)
        elif (not v.get("controle_stock") and flt(l.get("taux_saisi"), 6) > 0 and flt(actuelle, 6) > 0
              and abs(flt(l.taux_saisi, 6) - flt(taux_bin.get(l.item_code), 6)) > 1e-6):
            a_rapprocher.append(l)
            taux_seuls.add(l.item_code)
    for l in v.lignes:
        if _zones_ajoutees(l):      # emplacements ajoutés pendant l'inventaire (déjà sur la fiche article)
            zones_nouvelles.append({"item_code": l.item_code, "item_name": l.item_name, "zones": _zones_ajoutees(l)})
    comptes = [l for l in v.lignes if l.compte]
    negatifs = [l for l in a_rapprocher if flt(l.qte_rapprochee, 6) < 0]
    if negatifs:
        from erpnext.stock.stock_ledger import is_negative_stock_allowed
        for l in negatifs:
            suivi = frappe.db.get_value("Item", l.item_code, ["has_serial_no", "has_batch_no"], as_dict=True)
            if suivi.has_serial_no or suivi.has_batch_no:
                frappe.throw(_("{0} : un stock négatif n’est pas permis pour un article suivi par numéro de série ou lot.")
                             .format(l.item_code))
            if not is_negative_stock_allowed(item_code=l.item_code):
                frappe.throw(_("{0} : le stock négatif doit être autorisé dans les réglages de stock ou sur l’article.")
                             .format(l.item_code))
    return {"nb_lignes": len(v.lignes), "nb_comptes": len(comptes), "nb_non_comptes": len(v.lignes) - len(comptes),
            "nb_ecarts": sum(1 for l in comptes if abs(flt(l.ecart, 6)) > 1e-6),
            "valeur_ecarts": flt(sum(flt(l.valeur_ecart) for l in comptes), 3),
            "valeur_manquants": flt(sum(-flt(l.valeur_ecart) for l in comptes if flt(l.ecart) < 0), 3),
            "a_rapprocher": [{"item_code": l.item_code, "item_name": l.item_name, "qte_actuelle": flt(l.qte_systeme_cloture, 6),
                              "qte_rapprochee": flt(l.qte_rapprochee, 6), "ecart": flt(l.ecart, 6),
                              "valeur_ecart": flt(l.valeur_ecart, 3), "taux": flt(_taux(l), 3),
                              "taux_saisi": flt(l.get("taux_saisi"), 3), "taux_seul": l.item_code in taux_seuls,
                              "taux_actuel": flt(taux_bin.get(l.item_code), 3)} for l in a_rapprocher],
            "nb_taux_seuls": len(taux_seuls),
            "nb_negatifs": sum(1 for l in comptes
                               if flt(l.qte_systeme_cloture if l.sans_taux else l.qte_rapprochee, 6) < 0),
            "nb_ajustements_negatifs": len(negatifs),
            "bouges": bouges, "sans_taux": sans_taux, "zones_nouvelles": zones_nouvelles}


@frappe.whitelist(methods=["POST"])
def definir_taux(name, item_code, taux=None):
    """Donne la main sur le taux de valorisation d'une ligne avant la clôture (demande du 27/10) : il prime sur
    le taux photographié et sort l'article de la liste « sans taux ». Vide ou 0 = retour à l'automatique.
    Réservé aux responsables (ceux qui voient les valeurs)."""
    _acces()
    if not S.est_responsable():
        frappe.throw(_("Le taux de valorisation est réservé aux responsables."), frappe.PermissionError)
    v = _ouvert(name)
    l = _ligne(v, item_code)
    t = flt(taux, 6)
    if v.get("controle_stock") and t and frappe.db.get_value(
        "Bin", {"item_code": item_code, "warehouse": v.entrepot}, "valuation_rate"
    ):
        frappe.throw(_("Le recomptage utilise le coût du stock dans ce dépôt."))
    if t < 0:
        frappe.throw(_("Le taux de valorisation ne peut pas être négatif."))
    pf = _plafonds([item_code]).get(item_code)
    if t > 0 and pf and pf.get("plafond") is not None and t > flt(pf["plafond"], 6) + 1e-6:
        frappe.throw(_("Taux {0} refusé : au-dessus du plafond {1} DT. Prix de vente le plus bas {2} DT TTC ({3}), "
                       "soit {4} DT hors TVA {5} % ; la marge minimale de {6} % n'y serait plus.")
                     .format(flt(t, 3), pf["plafond"], pf["prix_bas"], pf["liste_bas"],
                             flt(pf["prix_bas"] / (1 + pf["tva"] / 100.0), 3), flt(pf["tva"]), flt(pf["marge"])))
    l.taux_saisi = t
    _recalculer(v)
    _sauver(v)
    return {"item_code": item_code, "taux": flt(_taux(l), 3), "taux_saisi": flt(l.taux_saisi, 3),
            "valeur_ecart": flt(l.valeur_ecart, 3)}


@frappe.whitelist()
def bilan_cloture(name):
    """Ce que la clôture ferait, sans rien écrire : lignes rapprochées, articles qui ont bougé depuis leur
    comptage, articles sans taux (exclus), zones découvertes."""
    _acces()
    v = _ouvert(name)
    return _preparer_cloture(v)


def _rapprochement(v, lignes) -> str | None:
    if not lignes:
        return None
    societe = S._societe()
    doc = frappe.new_doc("Stock Reconciliation")
    doc.update({"purpose": "Stock Reconciliation", "company": societe,
                "expense_account": frappe.db.get_value("Company", societe, "stock_adjustment_account"),
                "cost_center": frappe.db.get_value("Company", societe, "cost_center")})
    for l in lignes:
        q = flt(l.qte_rapprochee, 6)
        doc.append("items", {"item_code": l.item_code, "warehouse": v.entrepot, "qty": q,
                             "valuation_rate": _taux(l) if q > 0 else 0})
    doc.flags.ignore_permissions = True
    doc.flags.depuis_verification = v.name
    doc.insert()
    doc.submit()
    doc.add_comment("Comment", _("Inventaire du Magasin {0} : {1} article(s) rapproché(s), clôturé par {2}.")
                    .format(v.name, len(lignes), frappe.utils.get_fullname(frappe.session.user)))
    return doc.name


def _ajuster_negatifs(v, lignes, entree=False) -> str | None:
    """Les rapprochements ERPNext refusent qty < 0. Appliquer le delta par mouvement standard,
    dans le même entrepôt et sur le compte d'ajustement, sans changer les autorisations de stock."""
    if not lignes:
        return None
    societe = S._societe()
    purpose = "Material Receipt" if entree else "Material Issue"
    type_ecriture = frappe.db.get_value("Stock Entry Type", {"purpose": purpose}, "name")
    if not type_ecriture:
        # Certains sites ne conservent que Transfert/Reconditionnement parmi les types ERPNext.
        type_ecriture = "Inventaire - entrée" if entree else "Inventaire - sortie"
        frappe.get_doc({"doctype": "Stock Entry Type", "name": type_ecriture,
                        "purpose": purpose}).insert(ignore_permissions=True)
    doc = frappe.new_doc("Stock Entry")
    doc.update({"stock_entry_type": type_ecriture, "purpose": purpose, "company": societe,
                "remarks": _("Inventaire {0} : ajustement des pièces manquantes, stock final négatif.").format(v.name)})
    for l in lignes:
        doc.append("items", {"item_code": l.item_code,
                             "qty": abs(flt(l.qte_rapprochee - l.qte_systeme_cloture, 6)),
                             "t_warehouse" if entree else "s_warehouse": v.entrepot,
                             "basic_rate": _taux(l),
                             "expense_account": frappe.db.get_value("Company", societe, "stock_adjustment_account"),
                             "cost_center": frappe.db.get_value("Company", societe, "cost_center")})
    doc.flags.ignore_permissions = True
    doc.insert()
    doc.submit()
    return doc.name


@frappe.whitelist(methods=["POST"])
def cloturer_inventaire(name, note=None):
    """Clôture : rapprochement des quantités non négatives, mouvements pour les manques négatifs.
    Toutes les écritures et la fiche sont enregistrées dans la même transaction."""
    _acces()
    v = _ouvert(name)
    if v.get("controle_stock"):
        zones_actuelles = _zones_par_article(_espace_inventaire(v))
        # Une autre correction passée depuis la saisie peut avoir déjà régularisé le même écart.
        corriges = frappe.db.sql_list("""select distinct l.item_code from `tabInventaire Magasin Ligne` l
            join `tabStock Ledger Entry` s on s.item_code=l.item_code and s.warehouse=%s
            where l.parent=%s and s.is_cancelled=0 and s.voucher_type='Stock Reconciliation'
              and s.creation > l.compte_le""", (v.entrepot, v.name))
        if corriges:
            frappe.throw(_("Une réconciliation est intervenue depuis la saisie. Recomptez ces articles et enregistrez leurs quantités à nouveau : {0}.").format(", ".join(corriges)))
        for ligne in v.lignes:
            zones = set(zones_actuelles.get(ligne.item_code) or [SANS_ZONE])
            if not ligne.compte or zones != set(_charger_cases(ligne)):
                frappe.throw(_("Renseignez toutes les zones de {0}, y compris les zéros, avant de clôturer le recomptage.").format(ligne.item_code))
    bilan = _preparer_cloture(v)
    if v.get("controle_stock"):
        if bilan["sans_taux"]:
            frappe.throw(_("Renseignez le coût des articles sans taux avant de clôturer le recomptage."))
        _recalculer(v)
    retenus = {x["item_code"] for x in bilan["a_rapprocher"]}     # écart de quantité, ou taux saisi seul
    lignes = [l for l in v.lignes if l.compte and not l.sans_taux and l.item_code in retenus]
    v.rapprochement = _rapprochement(v, [l for l in lignes if l.qte_rapprochee >= 0])
    negatifs = [l for l in lignes if l.qte_rapprochee < 0]
    v.sortie_stock = _ajuster_negatifs(v, [l for l in negatifs if l.qte_rapprochee < l.qte_systeme_cloture])
    v.entree_stock = _ajuster_negatifs(v, [l for l in negatifs if l.qte_rapprochee > l.qte_systeme_cloture], entree=True)
    v.nb_zones_ajoutees = sum(len(_zones_ajoutees(l)) for l in v.lignes)
    v.nb_bouges = len(bilan["bouges"])
    v.nb_sans_taux = len(bilan["sans_taux"])
    v.statut = TERMINE
    v.termine_le, v.termine_par = now_datetime(), frappe.session.user
    if note:
        v.note = note
    _sauver(v)
    return {"name": v.name, "rapprochement": v.rapprochement, "ecritures": _ecritures(v), "nb_rapproches": len(lignes),
            "nb_comptes": bilan["nb_comptes"], "nb_non_comptes": bilan["nb_non_comptes"], "nb_ecarts": bilan["nb_ecarts"],
            "valeur_ecarts": bilan["valeur_ecarts"], "valeur_manquants": bilan["valeur_manquants"],
            "nb_bouges": v.nb_bouges, "nb_sans_taux": v.nb_sans_taux, "nb_zones_ajoutees": v.nb_zones_ajoutees}


@frappe.whitelist(methods=["POST"])
def annuler_inventaire(name, motif=None):
    _acces()
    v = _ouvert(name)
    v.statut = ANNULE
    v.termine_le, v.termine_par = now_datetime(), frappe.session.user
    if motif:
        v.note = motif
    _sauver(v)
    return _resume(v)
