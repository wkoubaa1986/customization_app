"""Stock par entrepôt — page Stock « stock-entrepots », pensée pour le téléphone (demande du 01/10/2026).

Onglets :
- Solde : le stock d'un entrepôt (ou de tous), article par article. Un employé dont la fiche porte un
  entrepôt (Employee.custom_warehouse : le stock de son véhicule) le voit par défaut.
- Entrées / Sorties : sur une période, les mouvements de stock par article, en deux sous-onglets ; pour
  chaque sortie, la pièce (BL, facture, transfert…), la commande et les tâches de cette commande (Tache de
  travail.commande_client) ; pour chaque entrée, son origine (transfert depuis tel entrepôt et qui l'a validé,
  achat et fournisseur, BL retour et sa commande, rapprochement d'une vérification).
- Transfert (responsable magasin) : écriture de stock « Transfer interne » d'un entrepôt à un autre ; seuls
  les articles suivis en stock sont proposés. Seuls les trajets du réglage sont permis (05/10/2026 : Hall ↔
  Magasin seulement, jamais véhicule → Hall). Un trajet qui touche un véhicule (Magasin ↔ véhicule, véhicule ↔
  Articles défectueux) est en DOUBLE VALIDATION : l'employé du véhicule et un responsable magasin valident
  les mêmes quantités, en va-et-vient jusqu'à l'accord ; les autres sont soumis directement.
- Remise à zéro (responsable magasin) : un entrepôt actif autre que le Magasin (réglage « Config Stock
  Entrepot ») est ramené à zéro par transferts avec le Magasin — les quantités négatives sont apportées
  depuis le Magasin, les positives y retournent. L'écart d'inventaire ne vit plus que sur le Magasin.
- Retours : le responsable magasin rentre les articles par un BL ; l'avoir se fait à part, par un employé
  autre que le magasinier et les techniciens (« Suivi des retours » seul pour qui ne reçoit pas le stock).

Responsable magasin = rôle « Responsable magasin » (ou System Manager).
"""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import add_days, cint, flt, get_datetime, get_first_day, getdate, now_datetime, nowdate

from customization_app.zones_magasin import _societe

CONFIG = "Config Stock Entrepot"
CONFIG_EXCLU = "Config Stock Entrepot Exclu"
CONFIG_SEUIL = "Config Stock Entrepot Seuil"
CONFIG_VERIF = "Config Stock Entrepot Verification"
CONFIG_TRAJET = "Config Stock Entrepot Trajet"
VERIF = "Verification Stock"
# Catégories d'entrepôts des trajets permis (réglage) : un véhicule = l'entrepôt d'un employé actif.
CAT_MAGASIN, HALL, VEHICULE, DEFECTUEUX, AUTRE = "Magasin", "Hall", "Stock véhicule", "Articles défectueux", "Autre entrepôt"
# Statuts d'une vérification (validation MUTUELLE, décision 02/10/2026) : l'employé compte et termine
# (« À valider ») ; un responsable magasin AUTRE que lui vérifie et valide avec SES quantités (« À confirmer ») ;
# l'employé les accepte telles quelles → rapprochement de stock sur le véhicule et « Terminée » — ou en change
# une, et la fiche revient au responsable (« À valider ») : le dernier mot est au responsable.
EN_COURS, A_VALIDER, A_CONFIRMER, TERMINEE = "En cours", "À valider", "À confirmer", "Terminée"
ANNULEE = "Annulée"                         # fiche abandonnée par un responsable (employé parti, doublon…)
OUVERTS = (EN_COURS, A_VALIDER, A_CONFIRMER)
CIBLE = "Stock Cible"
JOURS = ("Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche")
MAGASIN_DEFAUT = "Magasins - A&S"
TYPE_TRANSFERT = "Transfer interne"
PURPOSE = "Material Transfer"
MARQUE = "Stock par entrepôt"
RESPONSABLES = {"Responsable magasin", "System Manager"}
# « Sous-traitant » (30/10/2026) : il ouvre la page pour SON stock seulement (_acces_verification, verifications_etat).
LECTEURS = RESPONSABLES | {"Stock User", "Stock Manager", "Sous-traitant"}
LIMITE_RECHERCHE = 30
LIMITE_DETAIL = 300
# Trajet en double validation (Magasin ↔ véhicule, véhicule ↔ défectueux) : l'écriture reste en BROUILLON (le
# stock ne bouge pas) tant que l'employé du véhicule et un responsable magasin ne sont pas d'accord sur les
# quantités (02/10/2026 ; va-et-vient des deux côtés depuis le 05/10/2026). CHAMP_VALIDEUR = l'employé du véhicule ;
# CHAMP_TOUR = le côté qui doit répondre ; CHAMP_HISTO = chaque proposition, JSON [{cote, par, nom, le, lignes}].
CHAMP_VALIDEUR = "custom_validation_employe"
CHAMP_VALIDE_LE = "custom_valide_le"
CHAMP_VALIDE_PAR = "custom_valide_par"
CHAMP_ECART = "custom_ecart_reception"
CHAMP_TOUR = "custom_validation_tour"
CHAMP_HISTO = "custom_validation_historique"
COTE_EMPLOYE, COTE_MAGASIN = "Employé", "Magasin"

LIBELLES_PIECE = {"Delivery Note": "BL", "Sales Invoice": "Facture", "Stock Entry": "Écriture de stock",
                  "Stock Reconciliation": "Rapprochement", "Purchase Receipt": "Retour fournisseur",
                  "Purchase Invoice": "Retour fournisseur", "POS Invoice": "Ticket de caisse"}


# ── Accès ────────────────────────────────────────────────────────────────────

def est_responsable(user: str | None = None) -> bool:
    return bool(RESPONSABLES & set(frappe.get_roles(user)))


def _lecture():
    if not LECTEURS & set(frappe.get_roles()):
        frappe.throw(_("La page Stock par entrepôt n'est pas ouverte à votre compte."), frappe.PermissionError)


def _responsable():
    if not est_responsable():
        frappe.throw(_("Réservé au responsable magasin."), frappe.PermissionError)


def _entrepot_impose() -> str | None:
    """Sous-traitant (sous_traitant.py) : la page ne parle que de SON entrepôt. Les autres stocks, « Tous », le
    Magasin, l'onglet BL ne lui sont ni montrés ni servis — décision utilisateur 31/10/2026. Un responsable
    magasin n'est jamais contraint."""
    if est_responsable():
        return None
    try:
        from customization_app.sous_traitant import employe_courant
        emp = employe_courant()
    except Exception:
        return None
    return (emp.custom_warehouse or None) if emp else None


# ── Réglage et entrepôts ─────────────────────────────────────────────────────

def magasin() -> str:
    """L'entrepôt qui porte les écarts (réglage), « Magasins - A&S » tant que le réglage n'est pas fait."""
    return frappe.db.get_single_value(CONFIG, "entrepot_magasin") or MAGASIN_DEFAUT


def exclus() -> set[str]:
    return set(frappe.get_all(CONFIG_EXCLU, filters={"parent": CONFIG, "parenttype": CONFIG}, pluck="entrepot"))


def entrepots() -> list[dict]:
    """Entrepôts actifs (hors groupes) de la société, avec les employés qui y sont rattachés."""
    employes = {}
    for e in frappe.get_all("Employee", filters={"status": "Active", "custom_warehouse": ["is", "set"]},
                            fields=["employee_name", "custom_warehouse"], order_by="employee_name"):
        employes.setdefault(e.custom_warehouse, []).append(e.employee_name)
    m = magasin()
    return [{"name": w.name, "libelle": w.warehouse_name, "employes": employes.get(w.name, []), "magasin": w.name == m}
            for w in frappe.get_all("Warehouse", filters={"is_group": 0, "disabled": 0, "company": _societe()},
                                    fields=["name", "warehouse_name"], order_by="lft")]


def _verifier_entrepot(entrepot: str) -> None:
    w = frappe.db.get_value("Warehouse", entrepot, ["is_group", "disabled", "company"], as_dict=True)
    if not w or w.is_group or w.disabled or w.company != _societe():
        frappe.throw(_("Entrepôt inutilisable : {0}").format(entrepot))


# ── Trajets permis (réglage) ─────────────────────────────────────────────────

def categorie(entrepot: str) -> str:
    """Magasin, Hall, Articles défectueux (réglage), Stock véhicule (entrepôt d'un employé actif) ou Autre."""
    if entrepot == magasin():
        return CAT_MAGASIN
    if entrepot and entrepot == frappe.db.get_single_value(CONFIG, "entrepot_hall"):
        return HALL
    if entrepot and entrepot == frappe.db.get_single_value(CONFIG, "entrepot_defectueux"):
        return DEFECTUEUX
    if entrepot and frappe.db.exists("Employee", {"custom_warehouse": entrepot, "status": "Active"}):
        return VEHICULE
    return AUTRE


def trajets() -> dict[tuple[str, str], bool] | None:
    """{(catégorie de départ, catégorie d'arrivée): double validation} — None = tableau vide, aucune restriction."""
    if not frappe.db.exists("DocType", CONFIG_TRAJET):
        return None
    rows = frappe.get_all(CONFIG_TRAJET, filters={"parent": CONFIG, "parenttype": CONFIG},
                          fields=["depuis", "vers", "double_validation"])
    return {(r.depuis, r.vers): bool(r.double_validation) for r in rows} or None


def regle_trajet(source: str, cible: str) -> dict:
    """Ce que le réglage dit du transfert source → cible : permis ? en double validation ?
    Sans trajets réglés (ancien fonctionnement) : tout est permis, Magasin → véhicule en double validation."""
    de, vers = categorie(source), categorie(cible)
    t = trajets()
    if t is None:
        return {"de": de, "vers": vers, "permis": True, "double": de == CAT_MAGASIN and vers == VEHICULE}
    return {"de": de, "vers": vers, "permis": (de, vers) in t, "double": bool(t.get((de, vers)))}


def _refuser_trajet(source: str, cible: str, regle: dict):
    frappe.throw(_("Transfert {0} → {1} interdit : le trajet « {2} → {3} » n’est pas permis (réglage "
                   "Config Stock Entrepot, « Trajets permis »).").format(se_court(source), se_court(cible),
                                                                        regle["de"], regle["vers"]),
                 title=_("Trajet interdit"))


@frappe.whitelist()
def get_context():
    from customization_app.comptage_mensuel import accessible
    from customization_app.retours_magasin import acces_retours
    from customization_app.avoir_client import peut_creer_avoir
    _lecture()
    liste = entrepots()
    actifs = {w["name"] for w in liste}
    emp = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"},
                              ["name", "employee_name", "custom_warehouse"], as_dict=True)
    mien = emp.custom_warehouse if emp and emp.custom_warehouse in actifs else None
    m = magasin()
    t = trajets()
    impose = _entrepot_impose()
    if impose:
        # Sous-traitant : son entrepôt et rien d'autre (pas de Magasin, pas de « Tous », pas de trajets).
        liste = [w for w in liste if w["name"] == impose]
        actifs = {w["name"] for w in liste}
        mien = impose if impose in actifs else None
        t = None
    recevoir, bureau = acces_retours(), peut_creer_avoir()
    return {"entrepots": liste, "mien": mien, "employe": emp.employee_name if emp else None,
            "retours": recevoir or bureau, "recevoir": recevoir, "bureau": bureau,
            "employe_id": emp.name if emp else None,
            "categories": {w["name"]: categorie(w["name"]) for w in liste},
            "trajets": [[de, vers, double] for (de, vers), double in t.items()] if t is not None else None,
            "a_valider": sum(1 for x in transferts_a_valider() if x["a_moi"]) if _champs_validation() else 0,
            "defaut": mien or (m if m in actifs else (liste[0]["name"] if liste else None)),
            "magasin": m, "responsable": est_responsable(), "aujourdhui": nowdate(),
            "seuils": {k: v for k, v in seuils().items() if not impose or k == impose},
            "verification": bool(est_responsable() or mien),
            "cibles": (frappe.get_all(CIBLE, pluck="entrepot") if frappe.db.exists("DocType", CIBLE) else []) if not impose else [],
            "comptage_mensuel": accessible(),
            "inventaire": _inventaire_autorise() if not impose else False,
            "sous_traitant": bool(impose)}


def _inventaire_autorise() -> bool:
    """Bouton « Inventaire du Magasin » : rôle Inventaire Magasin ou System Manager (module inventaire_magasin)."""
    from customization_app.inventaire_magasin import est_autorise
    return est_autorise()


# ── Recherche d'articles ─────────────────────────────────────────────────────

def _filtre_mots(texte: str | None, valeurs: dict, prefixe: str = "i") -> str:
    """« membrane 600 » : chaque mot doit apparaître dans le code ou le nom, dans n'importe quel ordre."""
    conds = []
    for n, mot in enumerate((texte or "").split()):
        valeurs[f"m{n}"] = f"%{mot}%"
        conds.append(f"({prefixe}.name like %(m{n})s or {prefixe}.item_name like %(m{n})s)")
    return " and ".join(conds)


# ── Solde ────────────────────────────────────────────────────────────────────

@frappe.whitelist()
def get_solde(entrepot=None, recherche=None, negatifs=0, a_reappro=0, jamais_comptes=0):
    """Stock non nul, par article. Sans entrepôt : tous les entrepôts, la quantité de chacun sous l'article.
    Avec un entrepôt qui a un seuil (réglage) : chaque article porte `a_reappro` (stock < seuil, les
    articles à zéro compris) et la quantité `a_transferer` (cible − stock) ; `a_reappro=1` ne garde qu'eux.
    `jamais_comptes=1` : aucun comptage dans un inventaire clôturé pour ce couple article/dépôt.
    Dans « Tous », seuls les dépôts sans comptage entrent dans les quantités et valeurs affichées."""
    _lecture()
    entrepot = _entrepot_impose() or entrepot
    valeurs = {"societe": _societe()}
    seuil = seuils().get(entrepot) if entrepot else None
    # Sans le filtre : le stock non nul seulement. Avec « à réapprovisionner » : tout ce qui est sous le
    # seuil, articles à zéro compris (ils ont déjà été stockés ici : une ligne de Bin existe).
    conds = ["w.company = %(societe)s", "b.actual_qty < %(seuil)s" if cint(a_reappro) and seuil else "abs(b.actual_qty) > 0.000001"]
    if seuil:
        valeurs["seuil"] = seuil["seuil"]
    if entrepot:
        conds.append("b.warehouse = %(entrepot)s")
        valeurs["entrepot"] = entrepot
    if cint(negatifs):
        conds.append("b.actual_qty < 0")
    if cint(jamais_comptes):
        from customization_app.inventaire_magasin import TERMINE
        valeurs["inventaire_termine"] = TERMINE
        conds.append("""not exists (
            select 1 from `tabInventaire Magasin Ligne` il
            join `tabInventaire Magasin` inv on inv.name = il.parent
            where il.item_code = b.item_code and inv.entrepot = b.warehouse
              and il.compte = 1 and inv.statut = %(inventaire_termine)s
        )""")
    mots = _filtre_mots(recherche, valeurs)
    if mots:
        conds.append(mots)
    rows = frappe.db.sql(f"""select b.item_code, i.item_name, i.image, i.stock_uom, i.custom_emplacement_magasin as zones,
                                    b.warehouse, w.warehouse_name, b.actual_qty, b.stock_value
                             from tabBin b
                             join tabItem i on i.name = b.item_code
                             join tabWarehouse w on w.name = b.warehouse
                             where {" and ".join(conds)}
                             order by i.item_name, b.item_code, w.lft""", valeurs, as_dict=True)
    voir_valeur = est_responsable()
    articles, par_code = [], {}
    for r in rows:
        a = par_code.get(r.item_code)
        if not a:
            a = par_code[r.item_code] = {"item_code": r.item_code, "item_name": r.item_name, "image": r.image,
                                         "uom": r.stock_uom, "zones": r.zones, "qte": 0.0, "entrepots": []}
            articles.append(a)
        a["qte"] = flt(a["qte"] + flt(r.actual_qty), 6)
        a["entrepots"].append({"entrepot": r.warehouse, "libelle": r.warehouse_name, "qte": flt(r.actual_qty, 6)})
    cible = stock_cible(entrepot) if entrepot else {}
    if seuil or cible:
        for a in articles:
            if a["item_code"] in cible:
                # Stock cible de l'entrepôt (article par article) : il prime sur le seuil global.
                a["cible"] = cible[a["item_code"]]
                a["a_reappro"] = a["qte"] < a["cible"]
                a["a_transferer"] = flt(max(a["cible"] - a["qte"], 0), 6)
            elif seuil:
                a["seuil"] = seuil["seuil"]
                a["a_reappro"] = a["qte"] < seuil["seuil"]
                a["a_transferer"] = flt(max(seuil["cible"] - a["qte"], 0), 6) if a["a_reappro"] else 0
    _tris_solde(articles, rows, entrepot, voir_valeur)
    _comptages_zones_solde(articles)
    out = {"articles": articles, "negatifs": sum(1 for a in articles if a["qte"] < 0),
           "positifs": sum(1 for a in articles if a["qte"] > 0),
           "a_reappro": cint(frappe.db.sql("select count(*) from tabBin where warehouse = %s and actual_qty < %s",
                                            (entrepot, seuil["seuil"]))[0][0]) if seuil else None}
    if voir_valeur:
        out["valeur"] = flt(sum(flt(r.stock_value) for r in rows), 3)
    return out


def repartir_solde_zones(comptage: dict, quantite: float, zones: list[dict]) -> dict:
    """Répartition calculée, sans réécrire l'inventaire : les autres zones gardent leur comptage
    (zéro si inconnu), la PREMIÈRE reçoit le reste du stock actuel. Aucun écrêtage à zéro.
    L'ordre vient des emplacements de l'article dans ce dépôt, pas du tri de la vue Solde."""
    comptees = {z["zone"]: z["qte"] for z in comptage["zones"]}
    repartition = [dict(z, qte_comptee=comptees.get(z["zone"]), qte=flt(comptees.get(z["zone"]), 6))
                   for z in zones]
    autres = flt(sum(z["qte"] for z in repartition[1:]), 6)
    repartition[0]["qte"] = flt(flt(quantite, 6) - autres, 6)
    return dict(comptage, zones=repartition, zone_mouvements=repartition[0]["zone"],
                total_autres_zones=autres, variation_stock=flt(quantite - comptage["total_compte"], 6))


def _comptages_zones_solde(articles: list[dict]):
    """Appliquer au Solde la règle demandée : toute variation va sur la première zone du dépôt."""
    from customization_app import inventaire_magasin as I

    comptages = I.derniers_comptages_par_zone(
        [a["item_code"] for a in articles],
        list({e["entrepot"] for a in articles for e in a["entrepots"]}))
    if not comptages:
        return
    magasin_ = magasin()
    zones_actuelles = I._zones_par_article()
    libelles = I._codes_zones()
    for a in articles:
        for e in a["entrepots"]:
            c = comptages.get((a["item_code"], e["entrepot"]))
            if c:
                # Le Magasin possède un espace explicite : exclure les zones du Hall et suivre l'ordre
                # actuel des lignes Article Zone Magasin. Une zone retirée ne garde pas un stock fictif.
                if e["entrepot"] == magasin_:
                    noms = zones_actuelles.get(a["item_code"], []) or [I.SANS_ZONE]
                    zones = [{"zone": z, "libelle": "Non rangé" if z == I.SANS_ZONE else libelles.get(z, z)} for z in noms]
                else:
                    zones = [{"zone": z["zone"], "libelle": z["libelle"]} for z in c["zones"]]
                e["comptage_zones"] = repartir_solde_zones(c, e["qte"], zones)


def _tris_solde(articles: list[dict], rows, entrepot, voir_valeur: bool):
    """Ce qu'il faut à la vue Solde pour trier autrement que par nom (demande du 27/10/2026) : le rang de la
    première zone de l'article dans l'ordre de l'espace (`zone_rang`, `zone_cle` = cette zone, pour l'en-tête
    de groupe), la valeur de stock (`valeur`, responsable seulement) et la date du dernier mouvement dans
    l'entrepôt (`dernier_mvt`, tous les entrepôts si aucun)."""
    from customization_app.customize_erpnext.doctype.zone_magasin.zone_magasin import SEPARATEUR
    # Ordre des zones : celles de l'espace qui porte le nom de l'entrepôt affiché d'abord (au Magasin, « Magasin - V2 »
    # passe devant « Hall - C2 » pour un article rangé aux deux), puis les autres espaces, dans l'ordre des codes.
    espace_vu = frappe.db.get_value("Warehouse", entrepot, "warehouse_name") if entrepot else None
    zones_ordre = frappe.get_all("Zone Magasin", fields=["name", "espace", "est_espace"],
                                 order_by="est_espace desc, espace, code")
    zones_ordre.sort(key=lambda z: 0 if espace_vu and espace_vu in (z.espace, z.name) else 1)   # tri stable
    rang = {z.name: i for i, z in enumerate(zones_ordre)}
    codes = [a["item_code"] for a in articles]
    valeurs = {}
    if voir_valeur:
        for r in rows:
            valeurs[r.item_code] = flt(valeurs.get(r.item_code, 0) + flt(r.stock_value), 3)
    derniers = {}
    if codes:
        cond, params = "", {"codes": codes, "societe": _societe()}
        if entrepot:
            cond, params["entrepot"] = "and warehouse = %(entrepot)s", entrepot
        derniers = dict(frappe.db.sql(f"""select item_code, max(posting_date) from `tabStock Ledger Entry`
                                          where is_cancelled = 0 and company = %(societe)s and item_code in %(codes)s {cond}
                                          group by item_code""", params))
    for a in articles:
        zones = [z for z in (a.get("zones") or "").split(SEPARATEUR) if z]
        premiere = min(zones, key=lambda z: rang.get(z, 10**9), default=None)
        a["zone_cle"] = premiere
        a["zone_rang"] = rang.get(premiere, 10**9) if premiere else 10**9
        a["dernier_mvt"] = str(derniers[a["item_code"]]) if derniers.get(a["item_code"]) else None
        if voir_valeur:
            a["valeur"] = valeurs.get(a["item_code"], 0.0)


# ── Entrées / Sorties ────────────────────────────────────────────────────────
# Les deux sous-onglets lisent le même grand livre : une sortie est une ligne négative, une entrée une ligne
# positive. L'entrée dit son ORIGINE comme la sortie dit sa destination (08/10/2026) : transfert (depuis quel
# entrepôt, demandé et validé par qui), achat (fournisseur, facture, commande d'achat), BL retour (BL d'origine,
# commande, client, tâches), rapprochement (la vérification qui l'a produit).
ENTREES, SORTIES = "entrees", "sorties"


def _periode(debut, fin) -> tuple[str, str]:
    fin = getdate(fin or nowdate())
    debut = getdate(debut or get_first_day(fin))
    if debut > fin:
        debut, fin = fin, debut
    return str(debut), str(fin)


def _sens(sens) -> str:
    return ENTREES if sens == ENTREES else SORTIES


# ── Recherche dans les entrées / sorties (25/11/2026) ────────────────────────
# Sa demande : « améliorer la recherche dans les filtres » — après une réception, retrouver l'entrée par son
# fournisseur ou sa commande, pas seulement par l'article. On cherche donc ce que la page MONTRE d'un mouvement :
# l'article, la pièce (réception, BL, facture, transfert…), le fournisseur et sa facture, la commande d'achat, le
# client et sa commande, les entrepôts d'un transfert. Chaque mot doit être trouvé dans l'un d'eux.
#: (type de pièce, table de la pièce, ses champs, table de ses lignes, leurs champs)
RECHERCHE_PIECES = (
    ("Purchase Receipt", "Purchase Receipt", ("supplier", "supplier_name"), "Purchase Receipt Item", ("purchase_order",)),
    ("Purchase Invoice", "Purchase Invoice", ("supplier", "supplier_name", "bill_no"),
     "Purchase Invoice Item", ("purchase_order",)),
    ("Delivery Note", "Delivery Note", ("customer", "customer_name", "custom_commande"),
     "Delivery Note Item", ("against_sales_order",)),
    ("Sales Invoice", "Sales Invoice", ("customer", "customer_name"), "Sales Invoice Item", ("sales_order",)),
    ("Stock Entry", "Stock Entry", ("remarks",), "Stock Entry Detail", ("s_warehouse", "t_warehouse")),
)


def _existe(table: str, cle: str, champs, param: str) -> str:
    """« la pièce (ou sa ligne) a un de ces champs qui contient le mot » — sous-requête par clé primaire."""
    ou = " or ".join("x.`%s` like %s" % (c, param) for c in champs)
    return "exists (select 1 from `tab%s` x where x.name = sle.%s and (%s))" % (table, cle, ou)


def _filtre_mouvements(texte: str | None, valeurs: dict) -> str:
    """La recherche des entrées / sorties : chaque mot dans l'article, la pièce ou ce qui l'explique (cf. plus haut)."""
    conds = []
    for n, mot in enumerate((texte or "").split()):
        valeurs[f"m{n}"] = f"%{mot}%"
        p = "%%(m%d)s" % n
        ou = ["i.name like %s" % p, "i.item_name like %s" % p, "sle.voucher_no like %s" % p]
        for type_piece, table, champs, table_lignes, champs_lignes in RECHERCHE_PIECES:
            ou.append("(sle.voucher_type = '%s' and (%s or %s))" % (
                type_piece, _existe(table, "voucher_no", champs, p), _existe(table_lignes, "voucher_detail_no", champs_lignes, p)))
        conds.append("(" + " or ".join(ou) + ")")
    return " and ".join(conds)


def _conditions_mouvements(sens, entrepot, debut, fin, valeurs: dict) -> list[str]:
    valeurs.update({"debut": debut, "fin": fin, "societe": _societe()})
    conds = ["sle.is_cancelled = 0", "sle.actual_qty > 0" if _sens(sens) == ENTREES else "sle.actual_qty < 0",
             "sle.posting_date between %(debut)s and %(fin)s", "sle.company = %(societe)s"]
    if entrepot:
        conds.append("sle.warehouse = %(entrepot)s")
        valeurs["entrepot"] = entrepot
    return conds


@frappe.whitelist()
def get_mouvements(sens=SORTIES, entrepot=None, debut=None, fin=None, recherche=None):
    """Entrées ou sorties de stock de la période, totalisées par article (le détail se charge à l'ouverture
    d'un article). Quantités toujours positives : le sens dit si elles entrent ou sortent."""
    _lecture()
    entrepot = _entrepot_impose() or entrepot
    sens = _sens(sens)
    debut, fin = _periode(debut, fin)
    valeurs = {}
    conds = _conditions_mouvements(sens, entrepot, debut, fin, valeurs)
    mots = _filtre_mouvements(recherche, valeurs)
    if mots:
        conds.append(mots)
    rows = frappe.db.sql(f"""select sle.item_code, i.item_name, i.image, i.stock_uom as uom,
                                    sum(abs(sle.actual_qty)) as qte, count(*) as mouvements,
                                    max(sle.posting_date) as derniere
                             from `tabStock Ledger Entry` sle
                             join tabItem i on i.name = sle.item_code
                             where {" and ".join(conds)}
                             group by sle.item_code, i.item_name, i.image, i.stock_uom
                             order by qte desc, i.item_name""", valeurs, as_dict=True)
    for r in rows:
        r.qte = flt(r.qte, 6)
        r.derniere = str(r.derniere)
    return {"articles": rows, "debut": debut, "fin": fin, "sens": sens, "recherche": (recherche or "").strip() or None,
            "mouvements": sum(cint(r.mouvements) for r in rows)}


@frappe.whitelist()
def get_mouvements_article(item_code, sens=SORTIES, entrepot=None, debut=None, fin=None, recherche=None):
    """Chaque entrée (ou sortie) de l'article sur la période : pièce, origine (ou destination), commande,
    client, tâches de la commande. `recherche` : celle de la liste, pour n'ouvrir que les mouvements trouvés."""
    _lecture()
    entrepot = _entrepot_impose() or entrepot
    debut, fin = _periode(debut, fin)
    valeurs = {"item": item_code, "limite": LIMITE_DETAIL}
    conds = _conditions_mouvements(sens, entrepot, debut, fin, valeurs) + ["sle.item_code = %(item)s"]
    mots = _filtre_mouvements(recherche, valeurs)
    if mots:
        conds.append(mots)
    rows = frappe.db.sql(f"""select sle.posting_date, sle.posting_time, sle.warehouse, sle.voucher_type, sle.voucher_no,
                                    sle.voucher_detail_no, abs(sle.actual_qty) as qte
                             from `tabStock Ledger Entry` sle
                             join tabItem i on i.name = sle.item_code
                             where {" and ".join(conds)}
                             order by sle.posting_date desc, sle.posting_time desc, sle.creation desc
                             limit %(limite)s""", valeurs, as_dict=True)
    return {"lignes": enrichir_mouvements(rows), "limite": LIMITE_DETAIL, "sens": _sens(sens)}


#: Lignes du grand livre lues pour la vue « par document » : au-delà, la période est à resserrer.
LIMITE_PIECES = 3000
#: Ce qui décrit la PIÈCE (et non la ligne) dans un mouvement enrichi.
CHAMPS_PIECE = ("type", "libelle", "piece", "commande", "client", "par", "demande_par", "valide_par", "retour_de",
                "fournisseur", "facture_fournisseur", "commande_achat", "verification", "taches", "remarque")


def grouper_par_piece(mouvements: list[dict]) -> list[dict]:
    """Les mouvements (une ligne du grand livre chacun, enrichis, du plus récent au plus ancien) regroupés par
    PIÈCE : un BL, une facture d'achat, un transfert… avec ses articles en dessous. Pure.

    Demande du 27/11/2026 : « dans Entrées / Sorties, voir par article comme maintenant ET par BL, achat ou
    n'importe quel document, avec les articles en dessous ». Une pièce garde la date de son mouvement le plus
    récent ; un article qui y figure deux fois (même entrepôt) est additionné ; les pièces restent dans l'ordre
    d'arrivée (les plus récentes d'abord)."""
    pieces, ordre = {}, []
    for m in mouvements or ():
        cle = (m.get("type"), m.get("piece"))
        p = pieces.get(cle)
        if p is None:
            p = {c: m.get(c) for c in CHAMPS_PIECE}
            p.update(date=m.get("date"), heure=m.get("heure"), de=m.get("de"), vers=m.get("vers"), qte=0.0,
                     articles=[], _index={})
            pieces[cle] = p
            ordre.append(cle)
        cle_ligne = (m.get("item_code"), m.get("entrepot"))
        ligne = p["_index"].get(cle_ligne)
        if ligne is None:
            ligne = {"item_code": m.get("item_code"), "item_name": m.get("item_name"), "image": m.get("image"),
                     "uom": m.get("uom"), "entrepot": m.get("entrepot"), "qte": 0.0}
            p["_index"][cle_ligne] = ligne
            p["articles"].append(ligne)
        ligne["qte"] = round(ligne["qte"] + float(m.get("qte") or 0), 6)
        p["qte"] = round(p["qte"] + float(m.get("qte") or 0), 6)
        # Un transfert vu « tous entrepôts » peut mêler plusieurs origines : on ne garde la sienne que si elle est unique.
        for cote in ("de", "vers"):
            if p[cote] != m.get(cote):
                p[cote] = None
    out = []
    for cle in ordre:
        p = pieces[cle]
        p.pop("_index")
        p["nb_articles"] = len({a["item_code"] for a in p["articles"]})
        out.append(p)
    return out


@frappe.whitelist()
def get_mouvements_pieces(sens=SORTIES, entrepot=None, debut=None, fin=None, recherche=None):
    """Entrées ou sorties de la période, PAR DOCUMENT (BL, facture, réception, transfert, rapprochement…), chacun
    avec ses articles. Mêmes filtres et même recherche que `get_mouvements` (la vue par article)."""
    _lecture()
    entrepot = _entrepot_impose() or entrepot
    sens = _sens(sens)
    debut, fin = _periode(debut, fin)
    valeurs = {"limite": LIMITE_PIECES}
    conds = _conditions_mouvements(sens, entrepot, debut, fin, valeurs)
    mots = _filtre_mouvements(recherche, valeurs)
    if mots:
        conds.append(mots)
    rows = frappe.db.sql(f"""select sle.posting_date, sle.posting_time, sle.warehouse, sle.voucher_type, sle.voucher_no,
                                    sle.voucher_detail_no, abs(sle.actual_qty) as qte,
                                    sle.item_code, i.item_name, i.image, i.stock_uom as uom
                             from `tabStock Ledger Entry` sle
                             join tabItem i on i.name = sle.item_code
                             where {" and ".join(conds)}
                             order by sle.posting_date desc, sle.posting_time desc, sle.creation desc
                             limit %(limite)s""", valeurs, as_dict=True)
    mouvements = enrichir_mouvements(rows)
    for m, r in zip(mouvements, rows):
        m.update(item_code=r.item_code, item_name=r.item_name, image=r.image, uom=r.uom)
    pieces = grouper_par_piece(mouvements)
    return {"pieces": pieces, "debut": debut, "fin": fin, "sens": sens, "recherche": (recherche or "").strip() or None,
            "mouvements": len(rows), "articles": len({r.item_code for r in rows}),
            "qte": flt(sum(flt(r.qte) for r in rows), 6), "tronque": len(rows) >= LIMITE_PIECES, "limite": LIMITE_PIECES}


@frappe.whitelist()
def get_sorties(entrepot=None, debut=None, fin=None, recherche=None):
    """Compatibilité (écran d'avant le 08/10/2026 resté ouvert) : les sorties seules."""
    return get_mouvements(SORTIES, entrepot, debut, fin, recherche)


@frappe.whitelist()
def get_sorties_article(item_code, entrepot=None, debut=None, fin=None):
    return get_mouvements_article(item_code, SORTIES, entrepot, debut, fin)


def _par_nom(doctype: str, noms, champs: list[str]) -> dict:
    noms = list({n for n in noms if n})
    if not noms:
        return {}
    return {r.name: r for r in frappe.get_all(doctype, filters={"name": ["in", noms]}, fields=["name"] + champs)}


def _nom_utilisateur(user: str | None) -> str | None:
    return frappe.utils.get_fullname(user) if user else None


def enrichir_mouvements(rows: list[dict]) -> list[dict]:
    """Ajoute à chaque ligne du grand livre (entrée ou sortie) sa pièce lisible et ce qui l'explique :
    commande, client et tâches (BL, facture), entrepôt d'origine / de destination et auteurs (transfert),
    fournisseur et commande d'achat (achat), vérification (rapprochement)."""
    par_type = {}
    for r in rows:
        par_type.setdefault(r.voucher_type, []).append(r)

    def lignes(doctype_ligne, voucher_type, champs):
        return _par_nom(doctype_ligne, [r.voucher_detail_no for r in par_type.get(voucher_type, [])], champs)

    def pieces(voucher_type, champs):
        return _par_nom(voucher_type, [r.voucher_no for r in par_type.get(voucher_type, [])], champs)

    bl_lignes = lignes("Delivery Note Item", "Delivery Note", ["against_sales_order"])
    bls = pieces("Delivery Note", ["customer_name", "custom_commande", "`custom_livré_par` as livre_par", "is_return",
                                   "return_against"])
    fa_lignes = lignes("Sales Invoice Item", "Sales Invoice", ["sales_order"])
    fas = pieces("Sales Invoice", ["customer_name", "is_return", "return_against"])
    se_lignes = lignes("Stock Entry Detail", "Stock Entry", ["s_warehouse", "t_warehouse"])
    ses = pieces("Stock Entry", ["stock_entry_type", "purpose", "remarks", "owner"]
                 + ([CHAMP_VALIDE_PAR] if frappe.db.has_column("Stock Entry", CHAMP_VALIDE_PAR) else []))
    pr_lignes = lignes("Purchase Receipt Item", "Purchase Receipt", ["purchase_order"])
    prs = pieces("Purchase Receipt", ["supplier_name", "is_return", "return_against"])
    pi_lignes = lignes("Purchase Invoice Item", "Purchase Invoice", ["purchase_order"])
    pis = pieces("Purchase Invoice", ["supplier_name", "bill_no", "is_return", "return_against"])
    rapprochements = [r.voucher_no for r in par_type.get("Stock Reconciliation", [])]
    verifs = ({v.rapprochement: v.name for v in frappe.get_all(VERIF, filters={"rapprochement": ["in", rapprochements]},
                                                              fields=["name", "rapprochement"])}
              if rapprochements else {})
    livreurs = _par_nom("Employee", [b.livre_par for b in bls.values()], ["employee_name"])

    out = []
    for r in rows:
        # _heure : « 9:20:38 » (timedelta) → « 09:20 » ; le découpage [:5] donnait « 9:20: » avant 10 h.
        l = {"date": str(r.posting_date), "heure": _heure(r.posting_time) if r.posting_time else "", "entrepot": r.warehouse,
             "qte": flt(r.qte, 6), "type": r.voucher_type, "libelle": LIBELLES_PIECE.get(r.voucher_type, r.voucher_type),
             "piece": r.voucher_no, "commande": None, "client": None, "de": None, "vers": None, "par": None,
             "demande_par": None, "valide_par": None, "retour_de": None, "fournisseur": None,
             "facture_fournisseur": None, "commande_achat": None, "verification": None, "taches": []}
        if r.voucher_type == "Delivery Note":
            bl = bls.get(r.voucher_no) or {}
            l["commande"] = (bl_lignes.get(r.voucher_detail_no) or {}).get("against_sales_order") or bl.get("custom_commande")
            l["client"] = bl.get("customer_name")
            l["par"] = (livreurs.get(bl.get("livre_par")) or {}).get("employee_name")
            if bl.get("is_return"):
                l["libelle"], l["retour_de"] = "BL retour", bl.get("return_against")
        elif r.voucher_type == "Sales Invoice":
            fa = fas.get(r.voucher_no) or {}
            l["commande"] = (fa_lignes.get(r.voucher_detail_no) or {}).get("sales_order")
            l["client"] = fa.get("customer_name")
            if fa.get("is_return"):
                l["libelle"], l["retour_de"] = "Avoir", fa.get("return_against")
        elif r.voucher_type == "Stock Entry":
            se, sl = ses.get(r.voucher_no) or {}, se_lignes.get(r.voucher_detail_no) or {}
            l["de"], l["vers"] = sl.get("s_warehouse"), sl.get("t_warehouse")
            l["libelle"] = "Transfert" if se.get("purpose") == PURPOSE else (se.get("stock_entry_type") or l["libelle"])
            l["remarque"] = (se.get("remarks") or "")[:140]
            l["demande_par"] = _nom_utilisateur(se.get("owner"))
            l["valide_par"] = _nom_utilisateur(se.get(CHAMP_VALIDE_PAR))
        elif r.voucher_type in ("Purchase Receipt", "Purchase Invoice"):
            achat = (prs if r.voucher_type == "Purchase Receipt" else pis).get(r.voucher_no) or {}
            ligne = (pr_lignes if r.voucher_type == "Purchase Receipt" else pi_lignes).get(r.voucher_detail_no) or {}
            l["fournisseur"], l["commande_achat"] = achat.get("supplier_name"), ligne.get("purchase_order")
            l["facture_fournisseur"] = achat.get("bill_no")
            if achat.get("is_return"):
                l["retour_de"] = achat.get("return_against")
            else:
                l["libelle"] = "Réception d’achat" if r.voucher_type == "Purchase Receipt" else "Facture d’achat"
        elif r.voucher_type == "Stock Reconciliation":
            l["verification"] = verifs.get(r.voucher_no)
        out.append(l)

    taches = _taches_des_commandes({l["commande"] for l in out if l["commande"]})
    for l in out:
        if l["commande"]:
            proches = sorted(taches.get(l["commande"], []), key=lambda t: abs((getdate(t["date"] or l["date"])
                                                                               - getdate(l["date"])).days))
            l["taches"] = proches[:3]
    return out


enrichir_sorties = enrichir_mouvements      # nom d'avant le 08/10/2026


def _taches_des_commandes(commandes: set[str]) -> dict[str, list[dict]]:
    if not commandes:
        return {}
    taches = frappe.get_all("Tache de travail", filters={"commande_client": ["in", list(commandes)]},
                            fields=["name", "commande_client", "custom_type_dintervention", "custom_choix_du_staff",
                                    "status", "starts_on"], order_by="starts_on desc")
    noms = _par_nom("Employee", [t.custom_choix_du_staff for t in taches], ["employee_name"])
    out = {}
    for t in taches:
        out.setdefault(t.commande_client, []).append({
            "name": t.name, "type": t.custom_type_dintervention, "statut": t.status,
            "employe": (noms.get(t.custom_choix_du_staff) or {}).get("employee_name") or t.custom_choix_du_staff,
            "date": str(getdate(t.starts_on)) if t.starts_on else None})
    return out


# ── Transfert entre entrepôts (responsable) ──────────────────────────────────

def _type_transfert() -> str:
    if frappe.db.get_value("Stock Entry Type", TYPE_TRANSFERT, "purpose") == PURPOSE:
        return TYPE_TRANSFERT
    return PURPOSE


def _quantites(codes: list[str], entrepots_: list[str]) -> dict[tuple[str, str], float]:
    if not codes or not entrepots_:
        return {}
    return {(b.item_code, b.warehouse): flt(b.actual_qty, 6)
            for b in frappe.get_all("Bin", filters={"item_code": ["in", codes], "warehouse": ["in", entrepots_]},
                                    fields=["item_code", "warehouse", "actual_qty"])}


@frappe.whitelist()
def rechercher_articles(txt, source=None, cible=None):
    """Articles suivis en stock (actifs) dont le code ou le nom contient chaque mot tapé, code exact d'abord."""
    _responsable()
    txt = (txt or "").strip()
    if len(txt) < 2:
        return []
    valeurs = {"t": txt, "p": f"{txt}%", "n": LIMITE_RECHERCHE}
    rows = frappe.db.sql(f"""select i.name as item_code, i.item_name, i.image, i.stock_uom as uom,
                                    i.custom_emplacement_magasin as zones
                             from tabItem i
                             where i.is_stock_item = 1 and i.disabled = 0 and {_filtre_mots(txt, valeurs)}
                             order by (i.name = %(t)s) desc, (i.name like %(p)s) desc, length(i.name), i.name
                             limit %(n)s""", valeurs, as_dict=True)
    qtes = _quantites([r.item_code for r in rows], [w for w in (source, cible) if w])
    for r in rows:
        r["qte_source"] = qtes.get((r.item_code, source), 0.0)
        r["qte_cible"] = qtes.get((r.item_code, cible), 0.0)
    return rows


def ecriture_transfert(source: str, cible: str, lignes: list[tuple[str, float]], remarque: str,
                       valideur: str | None = None, champs: dict | None = None, ignore_trajets: bool = False):
    """Crée et soumet un transfert source → cible. lignes : [(item_code, qte)], qte > 0.
    Avec `valideur` (l'employé du véhicule), l'écriture reste en brouillon : elle attend la double validation
    (`champs` : tour et historique). `ignore_trajets` : remise à zéro, hors réglage des trajets."""
    doc = frappe.new_doc("Stock Entry")
    doc.update({"stock_entry_type": _type_transfert(), "purpose": PURPOSE, "company": _societe(),
                "from_warehouse": source, "to_warehouse": cible, "remarks": remarque})
    for item_code, qte in lignes:
        doc.append("items", {"item_code": item_code, "qty": qte, "s_warehouse": source, "t_warehouse": cible})
    avant = len(frappe.local.message_log)
    # Le droit a été vérifié par le rôle (Responsable magasin). Frappe, lui, refuserait l'écriture à un
    # responsable qui n'a pas le droit de LIRE la fiche Employé du valideur (permission utilisateur « son
    # propre employé » : Hedi en prod, 02/10/2026) — le lien « Validation attendue de » le bloquait.
    doc.flags.ignore_permissions = True
    doc.flags.ignore_trajets = ignore_trajets
    if valideur:
        doc.set(CHAMP_VALIDEUR, valideur)
        doc.update(champs or {})
        doc.insert()
        return doc
    doc.insert()
    doc.submit()
    # Entrer dans un stock négatif fait afficher par ERPNext, ARTICLE PAR ARTICLE, « The stock … was negative
    # on … » (stock_ledger.validate_previous_sle_qty) : c'est précisément le but d'une remise à zéro, et
    # l'ajustement de valorisation est annoncé dans l'aperçu. On retire CET avertissement seulement — une
    # vraie erreur lève avant d'arriver ici, avec son message.
    titre = _("Warning on Negative Stock")
    frappe.local.message_log[avant:] = [m for m in frappe.local.message_log[avant:]
                                        if not (isinstance(m, dict) and m.get("title") == titre)]
    return doc


def _articles_transferables(codes: list[str]) -> dict[str, str | None]:
    """{code: motif de refus ou None} — un transfert n'accepte que des articles actifs suivis en stock."""
    infos = _par_nom("Item", codes, ["disabled", "is_stock_item"])
    motifs = {}
    for c in codes:
        i = infos.get(c)
        motifs[c] = (_("article inconnu") if not i else _("article désactivé") if i.disabled
                     else _("article non suivi en stock") if not i.is_stock_item else None)
    return motifs


def _lignes_recues(lignes) -> list[dict]:
    lignes = frappe.parse_json(lignes) if isinstance(lignes, str) else (lignes or [])
    return [l for l in lignes if isinstance(l, dict)]


def grouper_par_depart(lignes: list[dict], cible: str, depart: str | None = None) -> dict[str, dict[str, float]]:
    """{entrepôt de départ: {article: quantité}} pour des lignes {item_code, qte, source}. PUR.

    Une ligne sans `source` part de `depart`. Les quantités d'un même article au même départ s'additionnent ; les
    lignes sans article ou à quantité nulle sont ignorées. Lève ValueError (message pour l'utilisateur) si une ligne
    n'a pas de départ, ou part de l'entrepôt d'arrivée."""
    groupes: dict[str, dict[str, float]] = {}
    for l in lignes:
        qte = flt(l.get("qte"), 6)
        if not l.get("item_code") or qte <= 0:
            continue
        source = l.get("source") or depart
        if not source:
            raise ValueError(_("Il manque l’entrepôt de départ de {0}.").format(l["item_code"]))
        if source == cible:
            raise ValueError(_("{0} part de {1}, qui est aussi l’arrivée : retirez cette ligne ou changez l’arrivée.")
                             .format(l["item_code"], se_court(source)))
        cumul = groupes.setdefault(source, {})
        cumul[l["item_code"]] = flt(cumul.get(l["item_code"], 0) + qte, 6)
    return groupes


def _controler_transfert(source: str, cible: str, cumul: dict[str, float]) -> dict:
    """Tout ce qui peut refuser un transfert source → cible, AVANT toute écriture. -> la règle du trajet."""
    _verifier_entrepot(source)
    _verifier_entrepot(cible)
    if source == cible:
        frappe.throw(_("L’entrepôt de départ et celui d’arrivée sont les mêmes."))
    regle = regle_trajet(source, cible)
    if not regle["permis"]:
        _refuser_trajet(source, cible, regle)
    if not cumul:
        frappe.throw(_("Ajoutez au moins un article avec une quantité."))
    refus = {c: m for c, m in _articles_transferables(list(cumul)).items() if m}
    if refus:
        frappe.throw("<br>".join(f"{frappe.utils.escape_html(c)} : {m}" for c, m in refus.items()))
    return regle


def _poser_transfert(source: str, cible: str, cumul: dict[str, float], remarque: str | None, regle: dict) -> dict:
    """Crée le transfert contrôlé. Trajet en double validation : brouillon, au tour de l'autre côté ; sinon soumis."""
    texte = f"{MARQUE} — transfert" + (f" — {remarque.strip()}" if (remarque or "").strip() else "")
    valideur = _employe_du_trajet(source, cible) if regle["double"] and _champs_validation() else None
    if not valideur:
        doc = ecriture_transfert(source, cible, list(cumul.items()), texte)
        return {"name": doc.name, "lignes": len(cumul)}
    cote = _cote(valideur.name)
    tour = _autre(cote)
    histo = [_proposition(cote, cumul)]
    doc = ecriture_transfert(source, cible, list(cumul.items()), texte, valideur=valideur.name,
                             champs={CHAMP_TOUR: tour, CHAMP_HISTO: json.dumps(histo, ensure_ascii=False)})
    attente_de = _attente_de(valideur.employee_name, tour)
    doc.add_comment("Comment", _("Double validation : en attente de {0}. Le stock ne bouge qu’à l’accord des deux "
                                 "côtés (l’employé du véhicule et un responsable magasin).").format(attente_de))
    for user in _destinataires(valideur.name, tour, histo):
        _prevenir(user, _("📥 Transfert {0} à valider : {1} article(s), {2} → {3}")
                  .format(doc.name, len(cumul), se_court(source), se_court(cible)), doc.name)
    return {"name": doc.name, "lignes": len(cumul), "en_attente": True, "tour": tour, "attente_de": attente_de,
            "employe": valideur.name, "employe_nom": valideur.employee_name}


@frappe.whitelist(methods=["POST"])
def creer_transfert(source, cible, lignes, remarque=None):
    """Transfert d'articles d'un entrepôt à un autre, sur un trajet permis par le réglage. lignes : [{item_code, qte}].
    Trajet en double validation : brouillon, au tour de l'autre côté ; sinon soumis directement."""
    _responsable()
    cumul = {}
    for l in _lignes_recues(lignes):
        qte = flt(l.get("qte"), 6)
        if l.get("item_code") and qte > 0:
            cumul[l["item_code"]] = flt(cumul.get(l["item_code"], 0) + qte, 6)
    regle = _controler_transfert(source, cible, cumul)
    return _poser_transfert(source, cible, cumul, remarque, regle)


@frappe.whitelist(methods=["POST"])
def creer_transferts(cible, lignes, remarque=None):
    """Plusieurs départs vers UNE arrivée, en un seul geste (demande du 30/11/2026 : « des transferts de plusieurs
    sources vers un seul, exemple Magasin, Hall vers Sadok »). lignes : [{item_code, qte, source}].

    Un transfert est créé PAR DÉPART : chaque trajet garde sa règle (immédiat ou double validation), son écriture,
    sa validation et son annulation — rien ne change pour celui qui valide. Tous les départs sont contrôlés avant
    la première écriture : un trajet interdit ou un article refusé n'en laisse aucun à moitié fait.
    -> {"transferts": [{name, source, lignes, en_attente?, attente_de?}], "cible"}"""
    _responsable()
    try:
        groupes = grouper_par_depart(_lignes_recues(lignes), cible)
    except ValueError as e:
        frappe.throw(str(e))
    if not groupes:
        frappe.throw(_("Ajoutez au moins un article avec une quantité."))
    controles = [(source, cumul, _controler_transfert(source, cible, cumul)) for source, cumul in groupes.items()]
    faits = [dict(_poser_transfert(source, cible, cumul, remarque, regle), source=source) for source, cumul, regle in controles]
    if len(faits) > 1:
        # Chaque écriture dit avec lesquelles elle a été demandée : le chargement se relit en entier depuis l'une d'elles.
        for f in faits:
            autres = ", ".join(x["name"] for x in faits if x["name"] != f["name"])
            frappe.get_doc("Stock Entry", f["name"]).add_comment("Comment", _(
                "Demandé en même temps que {0} : même arrivée ({1}), autre départ.").format(autres, se_court(cible)))
    return {"transferts": faits, "cible": cible}


# ── Double validation (trajets qui touchent un véhicule) ─────────────────────
#
# Celui qui crée la demande donne ses quantités (1er tour) ; c'est alors à l'autre côté. Chaque côté, à son
# tour, accepte les quantités telles quelles — le transfert est soumis avec elles — ou en change : la demande
# repart chez l'autre, autant de fois qu'il faut. Côtés : l'employé du véhicule / un responsable magasin AUTRE
# que lui (Sadok, responsable ET titulaire d'un véhicule, est « Employé » pour le sien).

def se_court(wh: str) -> str:
    return (wh or "").rsplit(" - ", 1)[0]


def _champs_validation() -> bool:
    return frappe.db.has_column("Stock Entry", CHAMP_VALIDEUR) and frappe.db.has_column("Stock Entry", CHAMP_TOUR)


def _employe_du_trajet(source: str, cible: str):
    """L'employé du véhicule du trajet : c'est lui, face au Magasin, qui valide. Sans compte, impossible."""
    vehicule = source if categorie(source) == VEHICULE else cible
    emp = _employe_du_stock(vehicule)
    if not emp:
        frappe.throw(_("Aucun employé actif n’a {0} pour stock : la double validation est impossible.").format(vehicule))
    if not emp.user_id:
        frappe.throw(_("{0} n’a pas de compte utilisateur : il ne peut pas valider le transfert (fiche Employé, "
                       "champ Utilisateur).").format(emp.employee_name))
    return emp


def _cote(employe: str, user: str | None = None) -> str | None:
    """Le côté de `user` sur un transfert du véhicule de `employe` — None s'il n'en est pas."""
    user = user or frappe.session.user
    if frappe.db.get_value("Employee", employe, "user_id") == user:
        return COTE_EMPLOYE
    return COTE_MAGASIN if est_responsable(user) else None


def _autre(cote: str) -> str:
    return COTE_MAGASIN if cote == COTE_EMPLOYE else COTE_EMPLOYE


def _attente_de(employe_nom: str, tour: str) -> str:
    return employe_nom if tour == COTE_EMPLOYE else _("un responsable magasin")


def _nom_session() -> str:
    emp = _mon_employe()
    return (emp.employee_name if emp else None) or frappe.utils.get_fullname(frappe.session.user)


def _proposition(cote: str, lignes: dict, accord: bool = False, pour_employe: bool = False) -> dict:
    p = {"cote": cote, "par": frappe.session.user, "nom": _nom_session(), "le": str(now_datetime())[:16],
         "lignes": {code: flt(q, 6) for code, q in lignes.items()}}
    if accord:
        p["accord"] = 1
    if pour_employe:
        p["pour_employe"] = 1                 # un responsable magasin a répondu À LA PLACE de l'employé
    return p


def valide_seul(user: str | None = None) -> bool:
    """Peut répondre à la place d'un employé MÊME sur sa propre demande ou son propre comptage : le RESPONSABLE
    PRINCIPAL du magasin (réglage « Config Stock Entrepot », responsable des vérifications) et les administrateurs.

    Sa précision du 27/11/2026 : « pourquoi Hedi ne peut pas valider à la place de Radhouan aussi ? c'est le
    responsable principal magasin ». La règle des deux personnes reste pour les AUTRES responsables magasin."""
    user = user or frappe.session.user
    if "System Manager" in frappe.get_roles(user):
        return True
    principal = frappe.db.get_single_value(CONFIG, "responsable_verification")
    return bool(principal and frappe.db.get_value("Employee", principal, "user_id") == user)


def peut_valider_pour_employe(tour: str | None, resp: bool, mien: bool, dernier_par: str | None, user: str,
                              seul: bool = False) -> bool:
    """Un responsable magasin peut-il répondre À LA PLACE de l'employé du véhicule ? Pure.

    Demande du 27/11/2026 (« donne à moi et à Hedi, en tant que responsables magasin, la capacité de valider des
    transferts et des comptages à la place des employés : Radhouan a quitté, on valide et on corrige son stock »).
    Oui quand c'est au tour de l'employé, que je suis responsable magasin, que ce n'est pas mon propre véhicule —
    et que la proposition en cours N'EST PAS LA MIENNE : la règle des deux personnes tient toujours, comme pour un
    comptage accepté à la place de l'employé (décision du 29/10/2026) — SAUF `seul` : le responsable principal du
    magasin et les administrateurs valident aussi leur propre demande (`valide_seul`)."""
    return bool(tour == COTE_EMPLOYE and resp and not mien and (seul or dernier_par != user))


def _histo(doc) -> list[dict]:
    """Les propositions successives. Un brouillon d'avant le va-et-vient (05/10/2026) n'en a pas : sa demande,
    côté Magasin, en est le premier tour."""
    try:
        h = json.loads(doc.get(CHAMP_HISTO) or "[]")
    except ValueError:
        h = []
    if h:
        return h
    return [{"cote": COTE_MAGASIN, "par": doc.get("owner"), "nom": frappe.utils.get_fullname(doc.get("owner")),
             "le": str(doc.get("creation"))[:16], "lignes": _lignes_initiales(doc)}]


def _lignes_initiales(doc) -> dict:
    if isinstance(doc, Document):
        return {it.item_code: flt(it.qty, 6) for it in doc.items}
    return {d.item_code: flt(d.qty, 6) for d in frappe.get_all("Stock Entry Detail", filters={"parent": doc.name},
                                                               fields=["item_code", "qty"], order_by="idx")}


def _tour(doc) -> str | None:
    if not doc.get(CHAMP_VALIDEUR):
        return None
    return doc.get(CHAMP_TOUR) or COTE_EMPLOYE


def _destinataires(employe: str, tour: str, histo: list[dict]) -> list[str]:
    """Qui prévenir quand c'est au tour de `tour` : l'employé du véhicule ; côté Magasin, les responsables qui
    ont déjà donné leurs quantités sur la demande et le responsable principal du magasin (réglage)."""
    emp_user = frappe.db.get_value("Employee", employe, "user_id")
    if tour == COTE_EMPLOYE:
        return [emp_user] if emp_user else []
    users = [h.get("par") for h in histo if h.get("cote") == COTE_MAGASIN]
    principal = frappe.db.get_single_value(CONFIG, "responsable_verification")
    if principal:
        users.append(frappe.db.get_value("Employee", principal, "user_id"))
    out = []
    for u in users:
        if u and u != emp_user and u not in out:
            out.append(u)
    return out


def _prevenir(user: str, sujet: str, name: str):
    """Cloche du Desk + rafraîchissement en direct de la page Stock de l'intéressé. Jamais bloquant."""
    try:
        frappe.get_doc({"doctype": "Notification Log", "for_user": user, "type": "Alert", "subject": sujet,
                        "document_type": "Stock Entry", "document_name": name}).insert(ignore_permissions=True)
        frappe.publish_realtime("se_transferts_a_valider", {"name": name}, user=user, after_commit=True)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "stock_entrepots: notification")


def stock_entry_before_submit(doc, method=None):
    """Hook `before_submit` de Stock Entry.
    1. Un transfert en double validation ne se soumet QUE par `valider_transfert`, à l'accord des deux côtés, qui
       remplit « Validé par » juste avant. Le formulaire Stock Entry, la liste, un script ou un import ne peuvent
       pas le passer en force : le 02/10/2026, MAT-STE-2026-00104 (Magasin → Stock Akram) avait été soumis depuis
       le formulaire par le demandeur lui-même, sans Akram.
    2. Tout autre transfert (formulaire, script, transfert immédiat de la page) suit les trajets du réglage : un
       trajet interdit ou en double validation est refusé, un trajet immédiat est réservé au responsable magasin
       (05/10/2026 — le formulaire passait jusque-là à côté de tout : 4 transferts Magasin → véhicule les 28-29/09).
       Sauf `flags.ignore_trajets` : remise à zéro, reprise du BL d'une commande annulée."""
    if doc.get(CHAMP_VALIDEUR):
        if doc.get(CHAMP_VALIDE_PAR):
            return
        nom = frappe.db.get_value("Employee", doc.get(CHAMP_VALIDEUR), "employee_name") or doc.get(CHAMP_VALIDEUR)
        frappe.throw(_("{0} attend la double validation (au tour de {1}) : le stock ne bouge qu’à l’accord de {2} "
                       "et d’un responsable magasin, depuis la page « Stock par entrepôt ». Pour y renoncer, annulez "
                       "la demande depuis l’onglet Transfert.").format(doc.name, _attente_de(nom, _tour(doc)), nom),
                     title=_("Validation attendue"))
    if doc.purpose != PURPOSE or doc.flags.ignore_trajets or trajets() is None:
        return
    couples = sorted({(it.s_warehouse, it.t_warehouse) for it in doc.items if it.s_warehouse and it.t_warehouse})
    for source, cible in couples:
        regle = regle_trajet(source, cible)
        if not regle["permis"]:
            _refuser_trajet(source, cible, regle)
        if regle["double"]:
            frappe.throw(_("{0} → {1} : ce trajet est en double validation (l’employé du véhicule et un responsable "
                           "magasin). Faites le transfert depuis la page « Stock par entrepôt », onglet Transfert.")
                         .format(se_court(source), se_court(cible)), title=_("Double validation requise"))
    if couples and not est_responsable():
        frappe.throw(_("Les transferts entre entrepôts sont réservés au responsable magasin."), frappe.PermissionError)


def stock_reconciliation_before_submit(doc, method=None):
    """Hook `before_submit` de Stock Reconciliation : le stock d'un employé (Employee.custom_warehouse) ne se
    rapproche QUE par une vérification de la page « Stock par entrepôt » (comptage de l'employé + validation
    d'un autre responsable, mutuelle), qui pose `flags.depuis_verification`. Le formulaire Stock Reconciliation
    standard, ouvert à Stock User / Stock Manager, pourrait sinon réécrire ces stocks sans contrôle — même
    porte que celle fermée pour les transferts (MAT-STE-2026-00104, 02/10/2026)."""
    if doc.flags.depuis_verification:
        return
    entrepots = sorted({it.warehouse for it in doc.get("items") or [] if it.warehouse})
    if not entrepots:
        return
    employes = frappe.get_all("Employee", filters={"status": "Active", "custom_warehouse": ["in", entrepots]},
                              fields=["employee_name", "custom_warehouse"], order_by="employee_name")
    if not employes:
        return
    frappe.throw(_("{0} : le stock d’un employé ne se rapproche pas directement. Passez par une vérification de "
                   "stock dans la page « Stock par entrepôt » (comptage de l’employé, validation d’un autre "
                   "responsable) : le rapprochement est passé automatiquement à la clôture.")
                 .format(", ".join(f"{e.custom_warehouse} ({e.employee_name})" for e in employes)),
                 title=_("Vérification requise"))


def _a_moi(tour: str | None, employe: str, resp: bool, emp) -> bool:
    mien = bool(emp and emp.name == employe)
    return (tour == COTE_EMPLOYE and mien) or (tour == COTE_MAGASIN and resp and not mien)


def _images(codes: list[str]) -> dict[str, str | None]:
    return {i.name: i.image for i in frappe.get_all("Item", filters={"name": ["in", codes]}, fields=["name", "image"])} \
        if codes else {}


def _changes(avant: dict, apres: dict) -> list[str]:
    return [c for c in apres if flt(apres[c], 6) != flt(avant.get(c), 6)]


def _resume_tours(histo: list[dict]) -> list[dict]:
    return [{"cote": h.get("cote"), "nom": h.get("nom"), "le": h.get("le"), "accord": bool(h.get("accord")),
             "pour_employe": bool(h.get("pour_employe")),
             "changes": len(_changes(histo[i - 1]["lignes"], h["lignes"])) if i else None}
            for i, h in enumerate(histo)]


@frappe.whitelist()
def transferts_a_valider(entrepot=None):
    """Les demandes en double validation que je peux voir — celles de mon véhicule ; toutes pour un responsable
    magasin —, chacune avec le côté attendu (`tour`, `attente_de`) et `a_moi` : c'est à moi de répondre."""
    _lecture()
    if not _champs_validation():
        return []
    filtres = {"purpose": PURPOSE, "docstatus": 0, "company": _societe(), CHAMP_VALIDEUR: ["is", "set"]}
    ou = [["from_warehouse", "=", entrepot], ["to_warehouse", "=", entrepot]] if entrepot else None
    resp, emp = est_responsable(), _mon_employe()
    if not resp:
        if not emp:
            return []
        filtres[CHAMP_VALIDEUR] = emp.name
    entetes = frappe.get_all("Stock Entry", filters=filtres, or_filters=ou,
                             fields=["name", "creation", "from_warehouse", "to_warehouse", "remarks", "owner",
                                     CHAMP_VALIDEUR, CHAMP_TOUR, CHAMP_HISTO], order_by="creation asc")
    return [_detail_transfert(e, resp, emp) for e in entetes]


def _detail_transfert(e, resp: bool, emp) -> dict:
    """Une demande en attente : les lignes portent la proposition EN COURS (`qte`), la demande initiale et la
    proposition d'avant (ce que l'autre côté vient de changer)."""
    lignes = frappe.get_all("Stock Entry Detail", filters={"parent": e.name},
                            fields=["item_code", "item_name", "qty", "uom"], order_by="idx")
    images = _images([l.item_code for l in lignes])
    histo = _histo(e)
    courant, initial = histo[-1]["lignes"], histo[0]["lignes"]
    precedent = histo[-2]["lignes"] if len(histo) > 1 else None
    tour = _tour(e)
    valideur = frappe.db.get_value("Employee", e.get(CHAMP_VALIDEUR), "employee_name") if e.get(CHAMP_VALIDEUR) else None
    return {"name": e.name, "quand": str(e.creation)[:16], "de": e.from_warehouse, "vers": e.to_warehouse,
            "remarque": (e.remarks or "").replace(f"{MARQUE} — transfert", "").strip(" —"),
            "par": frappe.utils.get_fullname(e.owner), "employe": e.get(CHAMP_VALIDEUR), "employe_nom": valideur,
            "tour": tour, "attente_de": _attente_de(valideur, tour), "a_moi": _a_moi(tour, e.get(CHAMP_VALIDEUR), resp, emp),
            "pour_employe": peut_valider_pour_employe(tour, resp, bool(emp and emp.name == e.get(CHAMP_VALIDEUR)),
                                                      histo[-1].get("par"), frappe.session.user, valide_seul()),
            "tours": _resume_tours(histo),
            "age_h": round((now_datetime() - get_datetime(e.creation)).total_seconds() / 3600, 1),
            "lignes": [{"item_code": l.item_code, "item_name": l.item_name, "uom": l.uom, "image": images.get(l.item_code),
                        "qte": flt(courant.get(l.item_code, l.qty), 6),
                        "qte_initiale": flt(initial.get(l.item_code, l.qty), 6),
                        "qte_precedente": flt(precedent.get(l.item_code, l.qty), 6) if precedent else None}
                       for l in lignes]}


@frappe.whitelist(methods=["POST"])
def valider_transfert(name, lignes=None, pour_employe=0):
    """Double validation, à mon tour, de mon côté (l'employé du véhicule, ou un responsable magasin autre que lui).
    `pour_employe` : un responsable magasin répond À LA PLACE de l'employé du véhicule (parti, absent), sur une
    proposition qui n'est pas la sienne (`peut_valider_pour_employe`) ; la trace le dit partout.
    `lignes` : [{item_code, qte}] = MES quantités (un article absent garde la quantité proposée).
    - Les mêmes que la proposition en cours = accord : le transfert est soumis avec ces quantités (0 = article
      retiré ; tout à 0 = demande abandonnée d'un commun accord, supprimée).
    - Une quantité changée = contre-proposition : la demande repasse à l'autre côté, autant de fois qu'il faut,
      jusqu'à ce que l'un accepte telles quelles les quantités de l'autre."""
    _lecture()
    doc = frappe.get_doc("Stock Entry", name)
    if doc.purpose != PURPOSE or doc.docstatus != 0 or not doc.get(CHAMP_VALIDEUR):
        frappe.throw(_("{0} n’est pas un transfert en attente de validation.").format(name))
    employe = frappe.db.get_value("Employee", doc.get(CHAMP_VALIDEUR), ["name", "employee_name"], as_dict=True)
    cote, tour = _cote(employe.name), _tour(doc)
    if not cote:
        frappe.throw(_("Seuls {0} et un responsable magasin valident ce transfert.").format(employe.employee_name),
                     frappe.PermissionError)
    histo = _histo(doc)
    pour_employe = bool(cint(pour_employe)) and cote == COTE_MAGASIN          # son propre véhicule : il est l'employé
    if pour_employe:
        if tour != COTE_EMPLOYE:
            frappe.throw(_("Ce n’est pas au tour de {0} : rien à valider à sa place.").format(employe.employee_name),
                         title=_("Pas son tour"))
        if not peut_valider_pour_employe(tour, True, False, histo[-1].get("par"), frappe.session.user, valide_seul()):
            frappe.throw(_("Ces quantités sont les vôtres : un AUTRE responsable magasin doit les valider à la place "
                           "de {0}.").format(employe.employee_name), frappe.PermissionError)
        cote = COTE_EMPLOYE
    elif cote == COTE_MAGASIN and tour == COTE_MAGASIN and histo[-1].get("pour_employe") \
            and histo[-1].get("par") == frappe.session.user and not valide_seul():
        # J'ai répondu à la place de l'employé en changeant une quantité : ce n'est pas à moi d'accepter ma réponse.
        frappe.throw(_("Vous avez répondu à la place de {0} : un AUTRE responsable magasin doit accepter ces quantités.")
                     .format(employe.employee_name), frappe.PermissionError)
    if cote != tour:
        frappe.throw(_("Vous avez donné vos quantités : c’est maintenant à {0} de valider {1}.")
                     .format(_attente_de(employe.employee_name, tour), name), title=_("Pas votre tour"))
    courant = {c: flt(q, 6) for c, q in histo[-1]["lignes"].items()}
    miennes = dict(courant)
    for l in (frappe.parse_json(lignes) if isinstance(lignes, str) else (lignes or [])):
        code = l.get("item_code")
        if code not in miennes:
            frappe.throw(_("{0} ne fait pas partie du transfert {1}.").format(code, name))
        miennes[code] = max(flt(l.get("qte"), 6), 0)
    noms = {it.item_code: it.item_name or it.item_code for it in doc.items}
    nom = _nom_session()
    emp_user = frappe.db.get_value("Employee", employe.name, "user_id")
    if pour_employe:
        nom = _("{0}, à la place de {1}").format(nom, employe.employee_name)

    changes = _changes(courant, miennes)
    if changes:
        histo.append(_proposition(cote, miennes, pour_employe=pour_employe))
        autre = _autre(cote)
        doc.db_set({CHAMP_TOUR: autre, CHAMP_HISTO: json.dumps(histo, ensure_ascii=False)})
        textes = [f"{noms.get(c, c)} : {courant[c]:g} → {miennes[c]:g}" for c in changes]
        attente_de = _attente_de(employe.employee_name, autre)
        doc.add_comment("Comment", _("Quantités changées par {0} ({1}) — à valider par {2} :").format(nom, cote, attente_de)
                        + "<br>" + "<br>".join(frappe.utils.escape_html(t) for t in textes))
        for user in _destinataires(employe.name, autre, histo):
            _prevenir(user, _("🔁 Transfert {0} : {1} a changé {2} quantité(s) — à vous de valider")
                      .format(name, nom, len(changes)), name)
        return {"name": name, "statut": "renvoye", "tour": autre, "attente_de": attente_de, "changes": textes}

    # Accord : mes quantités = celles de l'autre côté.
    initial = histo[0]["lignes"]
    ecarts = [f"{noms.get(c, c)} : demandé {flt(initial[c], 6):g}, validé {miennes.get(c, 0):g}"
              for c in initial if flt(miennes.get(c, 0), 6) != flt(initial[c], 6)]
    histo.append(_proposition(cote, miennes, accord=True, pour_employe=pour_employe))
    autres = [u for u in _destinataires(employe.name, _autre(cote), histo) if u != frappe.session.user]
    if pour_employe and emp_user and emp_user not in autres and emp_user != frappe.session.user:
        autres.append(emp_user)                # l'employé sait qu'on a validé à sa place
    gardees = [it for it in doc.items if miennes.get(it.item_code, 0) > 0]
    if not gardees:
        for user in autres:
            _prevenir(user, _("Transfert {0} abandonné : toutes les quantités à 0, accord de {1}").format(name, nom), name)
        frappe.delete_doc("Stock Entry", name, ignore_permissions=True)
        return {"name": name, "statut": "supprime", "supprime": True, "ecarts": ecarts}
    for i, it in enumerate(gardees, 1):
        it.qty = miennes[it.item_code]
        it.idx = i
    doc.items = gardees
    doc.set(CHAMP_TOUR, None)
    doc.set(CHAMP_HISTO, json.dumps(histo, ensure_ascii=False))
    doc.set(CHAMP_VALIDE_LE, now_datetime())
    doc.set(CHAMP_VALIDE_PAR, frappe.session.user)
    doc.set(CHAMP_ECART, " ; ".join(ecarts))
    doc.flags.ignore_permissions = True
    doc.save()
    doc.submit()
    doc.add_comment("Comment", _("Accord : validé par {0} ({1}) après {2} proposition(s)").format(nom, cote, len(histo) - 1)
                    + (("<br>⚠️ " + "<br>".join(frappe.utils.escape_html(e) for e in ecarts)) if ecarts else ""))
    for user in autres:
        _prevenir(user, _("✅ Transfert {0} validé par {1}{2}").format(
            name, nom, (" — écart : " + " ; ".join(ecarts)) if ecarts else ""), name)
    return {"name": doc.name, "statut": "valide", "lignes": len(gardees), "ecarts": ecarts}


@frappe.whitelist()
def transferts_recents(limite=15, entrepot=None):
    """Derniers transferts (soumis ou annulés), lignes comprises ; les demandes en attente d'abord."""
    _responsable()
    avec = _champs_validation()
    filtres = {"purpose": PURPOSE, "docstatus": ["in", [1, 2]], "company": _societe()}
    ou = [["from_warehouse", "=", entrepot], ["to_warehouse", "=", entrepot]] if entrepot else None
    champs = ["name", "posting_date", "posting_time", "docstatus", "from_warehouse", "to_warehouse", "remarks", "owner", "creation"]
    if avec:
        champs += [CHAMP_VALIDEUR, CHAMP_VALIDE_LE, CHAMP_VALIDE_PAR, CHAMP_ECART, CHAMP_TOUR, CHAMP_HISTO]
    entetes = frappe.get_all("Stock Entry", filters=filtres, or_filters=ou, fields=champs,
                             order_by="creation desc", limit=min(cint(limite) or 15, 50))
    if avec:
        # Les demandes en attente (brouillons) d'abord : c'est ce qui appelle une action.
        attente = frappe.get_all("Stock Entry", filters=dict(filtres, docstatus=0, **{CHAMP_VALIDEUR: ["is", "set"]}),
                                 or_filters=ou, fields=champs, order_by="creation asc")
        entetes = attente + entetes
    if not entetes:
        return []
    lignes = {}
    for d in frappe.get_all("Stock Entry Detail", filters={"parent": ["in", [e.name for e in entetes]]},
                            fields=["parent", "item_code", "item_name", "qty", "uom", "s_warehouse", "t_warehouse"], order_by="idx"):
        lignes.setdefault(d.parent, []).append({"item_code": d.item_code, "item_name": d.item_name, "qte": flt(d.qty, 6),
                                                "uom": d.uom, "de": d.s_warehouse, "vers": d.t_warehouse})
    images = _images(sorted({l["item_code"] for ls in lignes.values() for l in ls}))
    for ls in lignes.values():
        for l in ls:
            l["image"] = images.get(l["item_code"])
    employes = _par_nom("Employee", [e.get(CHAMP_VALIDEUR) for e in entetes if e.get(CHAMP_VALIDEUR)], ["employee_name"]) if avec else {}
    resp, emp = est_responsable(), _mon_employe()
    seul = valide_seul() if resp else False
    out = []
    for e in entetes:
        nom_emp = (employes.get(e.get(CHAMP_VALIDEUR)) or {}).get("employee_name") or e.get(CHAMP_VALIDEUR)
        ls, attente, validation = lignes.get(e.name, []), None, None
        if avec and e.get(CHAMP_VALIDEUR):
            histo = _histo(e)
            if e.docstatus == 0:
                courant = histo[-1]["lignes"]
                for l in ls:                                   # la proposition en cours, pas la demande initiale
                    l["qte"] = flt(courant.get(l["item_code"], l["qte"]), 6)
                tour = _tour(e)
                attente = {"employe": e.get(CHAMP_VALIDEUR), "employe_nom": nom_emp, "tour": tour,
                           "attente_de": _attente_de(nom_emp, tour), "a_moi": _a_moi(tour, e.get(CHAMP_VALIDEUR), resp, emp),
                           "pour_employe": peut_valider_pour_employe(
                               tour, resp, bool(emp and emp.name == e.get(CHAMP_VALIDEUR)), histo[-1].get("par"),
                               frappe.session.user, seul),
                           "propositions": len(histo),
                           "age_h": round((now_datetime() - get_datetime(e.creation)).total_seconds() / 3600, 1)}
            elif e.get(CHAMP_VALIDE_LE):
                validation = {"par": frappe.utils.get_fullname(e.get(CHAMP_VALIDE_PAR)), "le": str(e.get(CHAMP_VALIDE_LE))[:16],
                              "ecart": e.get(CHAMP_ECART) or "", "propositions": max(len(histo) - 1, 1)}
        out.append({"name": e.name, "date": str(e.posting_date), "heure": str(e.posting_time or "")[:5], "docstatus": e.docstatus,
                    "de": e.from_warehouse, "vers": e.to_warehouse, "remarque": e.remarks or "",
                    "par": frappe.utils.get_fullname(e.owner), "lignes": ls, "attente": attente, "validation": validation})
    return out


@frappe.whitelist(methods=["POST"])
def annuler_transfert(name):
    _responsable()
    doc = frappe.get_doc("Stock Entry", name)
    if doc.purpose == PURPOSE and doc.docstatus == 0 and doc.get(CHAMP_VALIDEUR):
        # Demande encore en attente : rien n'a bougé, on la retire (les deux côtés sont prévenus).
        histo = _histo(doc)
        qui = frappe.utils.get_fullname(frappe.session.user)
        for user in set(_destinataires(doc.get(CHAMP_VALIDEUR), COTE_EMPLOYE, histo)
                        + _destinataires(doc.get(CHAMP_VALIDEUR), COTE_MAGASIN, histo)) - {frappe.session.user}:
            _prevenir(user, _("Transfert {0} annulé par {1} avant l’accord").format(name, qui), name)
        frappe.delete_doc("Stock Entry", name, ignore_permissions=True)
        return True
    if doc.purpose != PURPOSE or doc.docstatus != 1:
        frappe.throw(_("{0} n’est pas un transfert soumis.").format(name))
    doc.flags.ignore_permissions = True
    doc.cancel()
    return True


# ── Remise à zéro d'un entrepôt (responsable) ────────────────────────────────

def _verifier_cible_zero(entrepot: str) -> None:
    _verifier_entrepot(entrepot)
    if entrepot == magasin():
        frappe.throw(_("Le Magasin porte les écarts : il n’est jamais remis à zéro."))
    if entrepot in exclus():
        frappe.throw(_("{0} est exclu de la remise à zéro (réglage).").format(entrepot))
    _verifier_entrepot(magasin())


def lignes_a_zero(entrepot: str) -> list[dict]:
    """Le stock non nul de l'entrepôt, avec le mouvement qui le ramène à zéro et, le cas échéant, le motif
    qui empêche de le faire (article désactivé ou plus suivi en stock)."""
    rows = frappe.db.sql("""select b.item_code, i.item_name, i.image, i.stock_uom as uom, i.disabled, i.is_stock_item,
                                   b.actual_qty, b.stock_value
                            from tabBin b join tabItem i on i.name = b.item_code
                            where b.warehouse = %s and abs(b.actual_qty) > 0.000001
                            order by (b.actual_qty < 0) desc, i.item_name""", entrepot, as_dict=True)
    out = []
    for r in rows:
        qte = flt(r.actual_qty, 6)
        out.append({"item_code": r.item_code, "item_name": r.item_name, "image": r.image, "uom": r.uom, "qte": qte,
                    "valeur": flt(r.stock_value, 3), "sens": "apport" if qte < 0 else "retour",
                    "bloque": _("article désactivé") if r.disabled else _("article non suivi en stock")
                    if not r.is_stock_item else None})
    return out


@frappe.whitelist()
def entrepots_a_zero():
    """Les entrepôts qu'on peut remettre à zéro (actifs, hors Magasin et hors exclus), avec leur état."""
    _responsable()
    m, ex = magasin(), exclus()
    liste = [w for w in entrepots() if w["name"] != m and w["name"] not in ex]
    stats = {}
    if liste:
        for s in frappe.db.sql("""select warehouse, sum(actual_qty < 0) as negatifs, sum(actual_qty > 0) as positifs,
                                         sum(case when actual_qty < 0 then -actual_qty else 0 end) as qte_neg,
                                         sum(case when actual_qty > 0 then actual_qty else 0 end) as qte_pos,
                                         sum(stock_value) as valeur
                                  from tabBin where warehouse in %(w)s and abs(actual_qty) > 0.000001
                                  group by warehouse""", {"w": [w["name"] for w in liste]}, as_dict=True):
            stats[s.warehouse] = s
    for w in liste:
        s = stats.get(w["name"]) or {}
        w.update({"negatifs": cint(s.get("negatifs")), "positifs": cint(s.get("positifs")),
                  "qte_neg": flt(s.get("qte_neg"), 6), "qte_pos": flt(s.get("qte_pos"), 6),
                  "valeur": flt(s.get("valeur"), 3)})
    return {"magasin": m, "exclus": sorted(ex), "entrepots": liste}


@frappe.whitelist()
def apercu_zero(entrepot):
    """Ce que la remise à zéro va transférer, et l'ajustement de valorisation qu'ERPNext passera.

    Un stock négatif garde une valeur comptable (négative) calculée aux taux de ses sorties ; l'apport du
    Magasin entre au taux du Magasin. La différence part au compte d'ajustement de stock : on l'estime
    ici (taux actuel du Magasin) pour qu'elle ne surprenne pas. Les retours, eux, sortent et entrent au
    même taux : aucun ajustement."""
    _responsable()
    _verifier_cible_zero(entrepot)
    m = magasin()
    lignes = lignes_a_zero(entrepot)
    taux = {b.item_code: flt(b.valuation_rate)
            for b in frappe.get_all("Bin", filters={"warehouse": m, "item_code": ["in", [l["item_code"] for l in lignes]]},
                                    fields=["item_code", "valuation_rate"])} if lignes else {}
    for l in lignes:
        l["ajustement"] = flt(-l["valeur"] + l["qte"] * taux.get(l["item_code"], 0), 3) if l["sens"] == "apport" else 0.0
    return {"entrepot": entrepot, "magasin": m, "lignes": lignes}


@frappe.whitelist()
def get_quantites(items, source=None, cible=None):
    """{code: [qte source, qte cible]} — pour remettre à jour le panier quand on change d'entrepôt."""
    _responsable()
    codes = frappe.parse_json(items) if isinstance(items, str) else (items or [])
    qtes = _quantites(codes, [w for w in (source, cible) if w])
    return {c: [qtes.get((c, source), 0.0), qtes.get((c, cible), 0.0)] for c in codes}


@frappe.whitelist(methods=["POST"])
def remettre_a_zero(entrepot, items=None):
    """Ramène l'entrepôt à zéro (tous ses articles, ou ceux cochés) : un transfert Magasin → entrepôt pour
    les quantités négatives, un transfert entrepôt → Magasin pour les positives. Les quantités sont RELUES
    au moment de valider : ce qui a bougé depuis l'aperçu est pris tel quel."""
    _responsable()
    _verifier_cible_zero(entrepot)
    m = magasin()
    choisis = set(frappe.parse_json(items) if isinstance(items, str) else items) if items else None
    lignes = [l for l in lignes_a_zero(entrepot) if not l["bloque"] and (choisis is None or l["item_code"] in choisis)]
    if not lignes:
        frappe.throw(_("Rien à remettre à zéro dans {0}.").format(entrepot))
    apports = [(l["item_code"], -l["qte"]) for l in lignes if l["qte"] < 0]
    retours = [(l["item_code"], l["qte"]) for l in lignes if l["qte"] > 0]
    ecritures = []
    if apports:
        ecritures.append(ecriture_transfert(m, entrepot, apports,
                                            f"{MARQUE} — remise à zéro de {entrepot} : apport du {m} (stock négatif)",
                                            ignore_trajets=True).name)
    if retours:
        ecritures.append(ecriture_transfert(entrepot, m, retours,
                                            f"{MARQUE} — remise à zéro de {entrepot} : retour au {m}",
                                            ignore_trajets=True).name)
    restant = [l for l in lignes_a_zero(entrepot) if choisis is None or l["item_code"] in choisis]
    return {"ecritures": ecritures, "apports": len(apports), "retours": len(retours),
            "restant": [l["item_code"] for l in restant if not l["bloque"]]}


# ── Réapprovisionnement : seuils par entrepôt (réglage) ─────────────────────

def seuils() -> dict:
    """{entrepot: {"seuil", "cible"}} — un article sous le seuil est « à réapprovisionner »."""
    out = {}
    for r in frappe.get_all(CONFIG_SEUIL, filters={"parent": CONFIG, "parenttype": CONFIG},
                            fields=["entrepot", "seuil", "cible"]):
        out[r.entrepot] = {"seuil": flt(r.seuil), "cible": flt(r.cible) if flt(r.cible) >= flt(r.seuil) else flt(r.seuil)}
    return out


# ── Vérification des stocks des employés ─────────────────────────────────────
#
# Chaque semaine, le jour fixé dans le réglage pour un stock d'employé, une fiche « Verification Stock »
# est ouverte avec la photographie du stock (quantité système et taux du moment), et deux tâches sont
# créées : l'employé du stock et le responsable principal du magasin. On compte, on saisit, on termine :
# l'écart (compté − système) est gardé ligne à ligne et valorisé — AUCUN mouvement de stock, aucun
# rapprochement : la fiche est la trace, le Magasin reste la seule référence.

def _employe_du_stock(entrepot: str):
    return frappe.db.get_value("Employee", {"custom_warehouse": entrepot, "status": "Active"},
                               ["name", "employee_name", "user_id"], as_dict=True)


def _mon_employe():
    return frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"},
                               ["name", "employee_name", "custom_warehouse"], as_dict=True)


def _acces_verification(entrepot: str):
    """Responsable magasin, ou l'employé dont c'est le stock."""
    if est_responsable():
        return
    emp = _mon_employe()
    if not emp or emp.custom_warehouse != entrepot:
        frappe.throw(_("La vérification de {0} est réservée au responsable magasin et à l'employé de ce stock.")
                     .format(entrepot), frappe.PermissionError)


# Sa demande du 20/11/2026 : « la vérification de stock dure une heure à partir de 8 h 45 ». Ce sont les valeurs
# de départ — l'heure se règle toujours stock par stock et la durée dans Config Stock Entrepot ; le patch
# verification_stock_8h45_une_heure y a remis le réglage existant et les tâches encore ouvertes.
HEURE_VERIFICATION = "08:45"
DUREE_VERIFICATION = "1 heure"


def _heure(h) -> str:
    """« HH:MM » depuis un champ Time (timedelta en base, chaîne « 9:00:00 » ou « 09:00 »)."""
    if hasattr(h, "total_seconds"):
        total = int(h.total_seconds())
        return "%02d:%02d" % (total // 3600, (total % 3600) // 60)
    parts = str(h or HEURE_VERIFICATION).split(":")
    return "%02d:%02d" % (int(parts[0] or 0), int(parts[1] or 0) if len(parts) > 1 else 0)


def config_verification() -> dict:
    cfg = frappe.get_single(CONFIG) if frappe.db.exists("DocType", CONFIG) else None
    lignes = [{"entrepot": r.entrepot, "jour": r.jour, "heure": _heure(r.heure), "actif": cint(r.actif),
               "periodicite": r.get("periodicite") or HEBDO}
              for r in (cfg.get("verifications") if cfg else []) or []]
    return {"responsable": cfg.responsable_verification if cfg else None,
            "duree": (cfg.duree_verification if cfg else None) or DUREE_VERIFICATION, "lignes": lignes}


HEBDO, QUINZAINE = "Chaque semaine", "Toutes les deux semaines"


def quinzaine_a_sauter(date_cible, dates_existantes) -> bool:
    """Toutes les deux semaines : on saute la date cible si une vérification du même stock tombe dans
    les 13 jours qui la précèdent. PURE."""
    cible = getdate(date_cible)
    return any(0 < (cible - getdate(d)).days <= 13 for d in dates_existantes or [])


def prochaine_date(jour: str, depuis) -> str:
    """La prochaine occurrence (aujourd'hui compris) du jour de la semaine `jour` (« Lundi »…). PURE."""
    depuis = getdate(depuis)
    cible = JOURS.index(jour)
    return str(add_days(depuis, (cible - depuis.weekday()) % 7))


def calculer_ecarts(lignes: list[dict]) -> dict:
    """Écarts d'une liste de lignes {qte_systeme, qte_comptee, taux, prix_vente} — seules les lignes comptées
    comptent. PURE : renvoie les lignes complétées (ecart, valeur_ecart au prix de revient, valeur_vente au prix
    de vente) et le bilan aux deux prix. Le prix de vente sert aux primes (demande du 29/10/2026) : ce que
    l'écart aurait rapporté, pas seulement ce qu'il a coûté."""
    nb_comptes = nb_ecarts = 0
    valeur = manquants = vente = manquants_vente = 0.0
    for l in lignes:
        if l.get("qte_comptee") is None or l.get("qte_comptee") == "":
            l["ecart"] = None
            l["valeur_ecart"] = None
            l["valeur_vente"] = None
            continue
        nb_comptes += 1
        l["ecart"] = flt(flt(l["qte_comptee"]) - flt(l.get("qte_systeme")), 6)
        l["valeur_ecart"] = flt(l["ecart"] * flt(l.get("taux")), 3)
        l["valeur_vente"] = flt(l["ecart"] * flt(l.get("prix_vente")), 3)
        if abs(l["ecart"]) > 1e-6:
            nb_ecarts += 1
            valeur += l["valeur_ecart"]
            vente += l["valeur_vente"]
            if l["ecart"] < 0:
                manquants += -l["valeur_ecart"]
                manquants_vente += -l["valeur_vente"]
    return {"nb_comptes": nb_comptes, "nb_ecarts": nb_ecarts, "valeur_ecarts": flt(valeur, 3),
            "valeur_manquants": flt(manquants, 3), "valeur_ecarts_vente": flt(vente, 3),
            "valeur_manquants_vente": flt(manquants_vente, 3)}


def _photographie(entrepot: str) -> list[dict]:
    """Le stock de l'entrepôt au moment d'ouvrir la vérification : quantité système et taux, par article."""
    seuil = seuils().get(entrepot)
    rows = frappe.db.sql("""select b.item_code, i.item_name, b.actual_qty, b.valuation_rate, i.custom_emplacement_magasin zones,
                                   i.standard_rate prix_vente
                            from tabBin b join tabItem i on i.name = b.item_code
                            where b.warehouse = %s and i.disabled = 0 and (abs(b.actual_qty) > 0.000001 or b.actual_qty < %s)
                            order by i.item_name""", (entrepot, seuil["seuil"] if seuil else 0), as_dict=True)
    # Prix de vente = tarif standard de l'article (aucune liste de prix « Item Price » n'est tenue : les commandes
    # partent de ce tarif). Figé à la photographie, comme le taux de revient.
    return [{"item_code": r.item_code, "item_name": r.item_name, "qte_systeme": flt(r.actual_qty, 6),
             "taux": flt(r.valuation_rate, 3), "prix_vente": flt(r.prix_vente, 3), "zones": r.zones} for r in rows]


DUREES_MIN = {"15 min": 15, "30 min": 30, "45 min": 45, "1 heure": 60, "1 heure, 15 min": 75, "1 heure, 30 min": 90,
              "1 heure, 45 min": 105, ">=2 heures": 120}


def _statut_tache(tache: str, statut: str) -> None:
    """Le statut de la tâche du calendrier ET sa couleur. La couleur est une colonne de la tâche, calculée à
    l'enregistrement : posée par `set_value`, une tâche terminée gardait la couleur de l'employé au lieu du vert."""
    from customization_app.api import compute_tache_color

    t = frappe.db.get_value("Tache de travail", tache, ["custom_choix_du_staff", "owner"], as_dict=True)
    if not t:
        return
    maj = {"status": statut}
    try:
        maj["color"] = compute_tache_color({"status": statut, "custom_choix_du_staff": t.custom_choix_du_staff, "owner": t.owner})
    except Exception:
        pass
    frappe.db.set_value("Tache de travail", tache, maj)


def libelle_etape(statut: str, employe: str = "", responsable: str = "", a_recompter: int = 0) -> str:
    """Où en est la vérification, écrit sur la tâche du calendrier tant qu'elle n'est pas terminée. PURE.
    `employe` / `responsable` : les prénoms, pour dire QUI doit faire le geste suivant.
    `a_recompter` : articles qui ont bougé depuis le comptage (fiche renvoyée) — « à compter » laissait croire
    que tout était à refaire, ou que la fiche n'avait jamais été commencée."""
    if statut == EN_COURS and a_recompter:
        return "%d article(s) à recompter" % a_recompter + (" par " + employe if employe else "")
    if statut == EN_COURS:
        return "à compter" + (" par " + employe if employe else "")
    if statut == A_VALIDER:
        return "comptée — à valider par " + (responsable or "le responsable")
    if statut == A_CONFIRMER:
        return "validée — à confirmer par " + (employe or "l’employé")
    return ""


def etapes_des_taches(taches) -> dict:
    """{tâche: {"verification", "statut", "etape", "entrepot"}} pour les tâches du calendrier qui portent une
    vérification encore OUVERTE (calendrier d'équipe, Ma journée)."""
    noms = [t for t in (taches or []) if t]
    if not noms:
        return {}
    rows = frappe.db.sql("""select name, statut, entrepot, tache_employe, tache_responsable from `tabVerification Stock`
                            where statut in %(ouverts)s and (tache_employe in %(t)s or tache_responsable in %(t)s)""",
                         {"ouverts": list(OUVERTS), "t": noms}, as_dict=True)
    if not rows:
        return {}
    prenom = lambda nom: (nom or "").split(" ")[0]
    cfg = config_verification()
    resp = prenom(frappe.db.get_value("Employee", cfg["responsable"], "employee_name")) if cfg.get("responsable") else ""
    recomptes = dict(frappe.db.sql("""select parent, count(*) from `tabVerification Stock Ligne`
                                      where parenttype='Verification Stock' and a_recompter=1 and parent in %s group by parent""",
                                   ([r.name for r in rows],)))
    out = {}
    for r in rows:
        emp = _employe_du_stock(r.entrepot)
        info = {"verification": r.name, "statut": r.statut, "entrepot": se_court(r.entrepot),
                "etape": libelle_etape(r.statut, prenom(emp.employee_name if emp else ""), resp, cint(recomptes.get(r.name)))}
        for t in (r.tache_employe, r.tache_responsable):
            if t in noms:
                out[t] = info
    return out


def tache_avant_enregistrement(doc, method=None):
    """Hook before_save de la Tache de travail : la tâche d'une vérification de stock ne se clôture pas à la main.
    Elle se termine toute seule quand l'employé et le responsable ont accepté les mêmes quantités — sinon le
    calendrier dirait « terminée » d'une vérification qui attend encore une signature."""
    if doc.get("status") != "Completed" or doc.is_new() or not doc.has_value_changed("status"):
        return
    etape = etapes_des_taches([doc.name]).get(doc.name)
    if etape:
        frappe.throw(_("Cette tâche se termine toute seule quand la vérification {0} est acceptée par les deux "
                       "(elle est {1}). Ouvrez Stock › Vérification pour continuer.").format(etape["verification"], etape["etape"]),
                     title=_("Vérification de stock en cours"))


def _creer_tache(employe: str, entrepot_libelle: str, quand, duree: str, role: str) -> str:
    """Tâche de vérification : titre lisible dans le calendrier (il affichait « null ») et une vraie durée
    (fin = début + durée du réglage, 1 heure par défaut) — demande utilisateur 01/10/2026."""
    from frappe.utils import add_to_date

    from customization_app.api import compute_tache_color

    nom = frappe.db.get_value("Employee", employe, "employee_name") or employe
    doc = frappe.get_doc({
        "doctype": "Tache de travail", "custom_type_dintervention": "Autre", "custom_choix_du_staff": employe,
        "starts_on": quand, "ends_on": add_to_date(quand, minutes=DUREES_MIN.get(duree, 60)), "temps": duree, "status": "Open",
        "titre": "🧾 Vérification stock\n%s\n%s" % (entrepot_libelle, nom),
        "subject": "Vérification du stock %s (%s) — compter les articles dans Stock › Vérif." % (entrepot_libelle, role),
    })
    try:
        doc.color = compute_tache_color(doc)
    except Exception:
        pass
    doc.flags.ignore_permissions = True
    # Sans ce drapeau, api._fixer_duree_a_la_creation remplace la fin par la durée du TYPE (« Autre » :
    # 2 h par défaut) et la durée du réglage est perdue (constaté le 02/10/2026).
    doc.flags.duree_fixee = True
    doc.insert()
    return doc.name


def ouvrir_verification(entrepot: str, date_prevue, avec_taches: bool = True) -> str:
    """Ouvre la fiche de ce stock pour cette date (une seule par stock et par date : réutilisée).
    ⚠️ Pas de photographie du stock ici : créée jusqu'à six jours à l'avance (rendez-vous de la semaine à
    venir), la fiche se remplit à la PREMIÈRE OUVERTURE de la feuille de comptage (`_assurer_photo`)."""
    existante = frappe.db.get_value(VERIF, {"entrepot": entrepot, "date": date_prevue, "statut": ["in", OUVERTS]}, "name")
    if existante:
        return existante
    emp = _employe_du_stock(entrepot)
    cfg = config_verification()
    doc = frappe.get_doc({"doctype": VERIF, "entrepot": entrepot, "date": date_prevue, "statut": "En cours",
                          "employe": emp.name if emp else None, "responsable": cfg["responsable"]})
    if avec_taches:
        libelle = frappe.db.get_value("Warehouse", entrepot, "warehouse_name") or entrepot
        heure = next((l["heure"] for l in cfg["lignes"] if l["entrepot"] == entrepot), HEURE_VERIFICATION)
        quand = get_datetime("%s %s:00" % (date_prevue, heure))
        if emp:
            doc.tache_employe = _creer_tache(emp.name, libelle, quand, cfg["duree"], "employé du stock")
        if cfg["responsable"] and (not emp or cfg["responsable"] != emp.name):
            doc.tache_responsable = _creer_tache(cfg["responsable"], libelle, quand, cfg["duree"], "responsable magasin")
    doc.flags.ignore_permissions = True
    doc.flags.circuit_verification = True
    doc.insert()
    return doc.name


def _motif_sans_objet(l) -> str | None:
    """Pourquoi la vérification planifiée d'un stock n'a plus lieu d'être : réglage désactivé, entrepôt désactivé,
    plus d'employé actif sur ce stock, ou son utilisateur désactivé. None = elle a lieu d'être."""
    if not l["actif"]:
        return "réglage de vérification désactivé"
    if frappe.db.get_value("Warehouse", l["entrepot"], "disabled"):
        return "entrepôt désactivé"
    emp = _employe_du_stock(l["entrepot"])
    if not emp:
        return "plus d’employé actif sur ce stock"
    if emp.user_id and not cint(frappe.db.get_value("User", emp.user_id, "enabled")):
        return "utilisateur %s désactivé" % emp.user_id
    return None


def annuler_planifiees_sans_objet(aujourd=None) -> list:
    """Cron : les vérifications PRÉVUES (date à venir, rien compté) d'un stock qui n'a plus lieu d'être vérifié sont
    annulées avec leurs tâches. Sans cela, une fiche créée d'avance restait au calendrier après la désactivation du
    réglage ou de l'utilisateur (Stock Akram, VERIF-2026-00017, constaté le 31/10/2026)."""
    aujourd = getdate(aujourd or nowdate())
    annulees = []
    for l in config_verification()["lignes"]:
        motif = _motif_sans_objet(l)
        if not motif:
            continue
        for nom in frappe.get_all(VERIF, filters={"entrepot": l["entrepot"], "statut": EN_COURS, "date": [">=", aujourd],
                                                  "nb_comptes": ["in", [0, None]]}, pluck="name"):
            try:
                _annuler(frappe.get_doc(VERIF, nom), _("Annulée automatiquement : {0}.").format(motif), "Administrator")
                annulees.append(nom)
                frappe.db.commit()
            except Exception:
                frappe.db.rollback()
                frappe.log_error(frappe.get_traceback(), "Annulation vérification %s" % nom[:30])
    return annulees


def planifier_verifications():
    """Cron quotidien : pour chaque stock, la PROCHAINE vérification (dans les 7 jours à venir, aujourd'hui
    compris) existe avec ses deux tâches — les rendez-vous de la semaine à venir sont donc créés d'avance
    (demande utilisateur 01/10/2026). Idempotent : une fiche par stock et par date. Les fiches prévues d'un stock
    qui n'a plus lieu d'être vérifié sont annulées d'abord (`annuler_planifiees_sans_objet`)."""
    if not frappe.db.exists("DocType", VERIF):
        return []
    aujourd = getdate(nowdate())
    annuler_planifiees_sans_objet(aujourd)
    crees = []
    for l in config_verification()["lignes"]:
        if _motif_sans_objet(l):
            continue
        date_cible = prochaine_date(l["jour"], aujourd)
        if frappe.db.exists(VERIF, {"entrepot": l["entrepot"], "date": date_cible}):
            continue
        if l.get("periodicite") == QUINZAINE and quinzaine_a_sauter(
                date_cible, frappe.get_all(VERIF, filters={"entrepot": l["entrepot"], "statut": ["!=", "Annulée"],
                                                           "date": [">=", add_days(date_cible, -13)]}, pluck="date")):
            continue
        try:
            crees.append(ouvrir_verification(l["entrepot"], date_cible))
            frappe.db.commit()
        except Exception:
            frappe.db.rollback()
            frappe.log_error(frappe.get_traceback(), "Vérification stock %s" % l["entrepot"][:40])
    return crees


def _sauver(v):
    """Toute écriture d'une fiche Verification Stock par le circuit (page / cron) passe ici : le drapeau
    `circuit_verification` est ce que le contrôleur du DocType exige pour accepter un changement de statut,
    de comptage ou de validation — le formulaire /app/verification-stock, un script ou un import ne l'ont pas."""
    v.flags.ignore_permissions = True
    v.flags.circuit_verification = True
    v.save()


def _assurer_photo(v):
    """La photographie du stock (quantité système, taux) est prise à la première ouverture du comptage."""
    if v.statut != EN_COURS or v.get("lignes"):
        return
    for l in _photographie(v.entrepot):
        v.append("lignes", l)
    v.nb_lignes = len(v.lignes)
    _sauver(v)


def _resume(v) -> dict:
    return {"name": v.name, "entrepot": v.entrepot, "date": str(v.date), "statut": v.statut, "employe": v.employe,
            "prevue": str(v.date) > nowdate(), "photo": bool(v.get("lignes")),
            "nb_lignes": cint(v.nb_lignes), "nb_comptes": cint(v.nb_comptes), "nb_ecarts": cint(v.nb_ecarts),
            "valeur_ecarts": flt(v.valeur_ecarts, 3), "valeur_manquants": flt(v.valeur_manquants, 3),
            "valeur_ecarts_vente": flt(v.get("valeur_ecarts_vente"), 3), "valeur_manquants_vente": flt(v.get("valeur_manquants_vente"), 3),
            "termine_le": str(v.termine_le or "")[:16], "tache_employe": v.tache_employe, "tache_responsable": v.tache_responsable,
            "valide_employe_par": frappe.utils.get_fullname(v.valide_employe_par) if v.valide_employe_par else None,
            "valide_employe_le": str(v.valide_employe_le or "")[:16],
            "valide_responsable_par": frappe.utils.get_fullname(v.valide_responsable_par) if v.valide_responsable_par else None,
            "valide_responsable_le": str(v.valide_responsable_le or "")[:16],
            "pour_employe": cint(v.get("pour_employe")),
            "enquete_le": str(v.get("enquete_le") or "")[:16] or None, "conclusion_ia": v.get("conclusion_ia"),
            "annule_par": frappe.utils.get_fullname(v.get("annule_par")) if v.get("annule_par") else None,
            "motif_annulation": v.get("motif_annulation"),
            "rapprochement": v.rapprochement, "renvois": cint(v.renvois), "rafraichi_le": str(v.rafraichi_le or "")[:16],
            "analyse": v.get("analyse"),
            "nb_ajustes": sum(1 for l in (v.get("lignes") or []) if l.ajuste),
            "nb_a_recompter": sum(1 for l in (v.get("lignes") or []) if l.a_recompter),
            # Ce que l'utilisateur connecté peut faire sur cette fiche, calculé ici pour que l'écran n'ait rien à deviner.
            "actions": _actions_possibles(v)}


@frappe.whitelist()
def verifications_etat():
    """Les stocks d'employés (tous pour le responsable, le sien pour un employé) : planning, fiche en cours,
    dernières fiches terminées."""
    _lecture()
    cfg = config_verification()
    moi = _mon_employe()
    noms = {e.custom_warehouse: e for e in frappe.get_all("Employee", filters={"status": "Active", "custom_warehouse": ["is", "set"]},
                                                          fields=["name", "employee_name", "custom_warehouse"])}
    inactifs = set()
    if est_responsable():
        # Le stock d'un employé PARTI reste visible tant qu'une fiche y est ouverte : sans cela, ses fiches
        # bloquées disparaissaient de l'écran avec lui, sans que personne puisse les accepter ni les annuler.
        for e in frappe.get_all("Employee", filters={"status": ["!=", "Active"], "custom_warehouse": ["is", "set"]},
                                fields=["name", "employee_name", "custom_warehouse"], order_by="modified desc"):
            if e.custom_warehouse not in noms and frappe.db.exists(VERIF, {"entrepot": e.custom_warehouse, "statut": ["in", OUVERTS]}):
                noms[e.custom_warehouse] = e
                inactifs.add(e.custom_warehouse)
    actifs = {w["name"]: w for w in entrepots()}
    out = []
    for wh, emp in noms.items():
        if wh not in actifs:
            continue
        if not est_responsable() and (not moi or moi.custom_warehouse != wh):
            continue
        plan = next((l for l in cfg["lignes"] if l["entrepot"] == wh), None)
        en_cours = frappe.db.get_value(VERIF, {"entrepot": wh, "statut": ["in", OUVERTS]}, "name", order_by="date asc")
        dernieres = [_resume(frappe.get_doc(VERIF, v.name)) for v in frappe.get_all(VERIF, filters={"entrepot": wh, "statut": ["in", [TERMINEE, ANNULEE]]},
                                                                                 fields=["name"], order_by="termine_le desc", limit=6)]
        debut_mois = get_datetime(getdate(nowdate()).replace(day=1))
        out.append({"entrepot": wh, "libelle": actifs[wh]["libelle"], "employe": emp.employee_name, "employe_id": emp.name,
                    "employe_actif": wh not in inactifs,
                    "bilan_mois": bilan_ecarts_stock(wh, debut_mois, now_datetime()) if est_responsable() else None,
                    "jour": plan["jour"] if plan else None, "heure": plan["heure"] if plan else None,
                    "actif": bool(plan and plan["actif"]),
                    "prochaine": prochaine_date(plan["jour"], nowdate()) if plan and plan["actif"] else None,
                    "en_cours": _resume(frappe.get_doc(VERIF, en_cours)) if en_cours else None,
                    "dernieres": dernieres})
    return {"stocks": out, "responsable": cfg["responsable"],
            "responsable_nom": frappe.db.get_value("Employee", cfg["responsable"], "employee_name") if cfg["responsable"] else None,
            "peut_planifier": est_responsable()}


def bilan_ecarts_stock(entrepot: str, depuis, jusqu_a) -> dict:
    """Somme des écarts des fiches TERMINÉES d'un stock sur une période, aux deux prix : net, manquants, surplus.
    Base des primes (demande du 29/10/2026) — à lire telle quelle depuis un script de calcul de prime."""
    rows = frappe.get_all(VERIF, filters={"entrepot": entrepot, "statut": TERMINEE, "termine_le": ["between", [depuis, jusqu_a]]},
                          fields=["name", "nb_ecarts", "valeur_ecarts", "valeur_manquants", "valeur_ecarts_vente", "valeur_manquants_vente"])
    out = {"fiches": len(rows), "ecarts": sum(cint(r.nb_ecarts) for r in rows),
           "revient": {"net": 0.0, "manquants": 0.0, "surplus": 0.0}, "vente": {"net": 0.0, "manquants": 0.0, "surplus": 0.0}}
    for r in rows:
        for cle, net, manq in (("revient", r.valeur_ecarts, r.valeur_manquants), ("vente", r.valeur_ecarts_vente, r.valeur_manquants_vente)):
            out[cle]["net"] = flt(out[cle]["net"] + flt(net), 3)
            out[cle]["manquants"] = flt(out[cle]["manquants"] + flt(manq), 3)
            out[cle]["surplus"] = flt(out[cle]["surplus"] + flt(net) + flt(manq), 3)
    return out


@frappe.whitelist()
def bilan_ecarts(entrepot=None, depuis=None, jusqu_a=None):
    """Bilan des écarts par stock d'employé sur une période (défaut : le mois en cours), aux prix de revient et de
    vente. Pour le calcul des primes : {entrepot: {employe, fiches, ecarts, revient{net,manquants,surplus}, vente{…}}}."""
    _lecture()
    if not est_responsable():
        frappe.throw(_("Réservé aux responsables magasin."), frappe.PermissionError)
    aujourd = getdate(nowdate())
    depuis = get_datetime(depuis) if depuis else get_datetime(aujourd.replace(day=1))
    jusqu_a = get_datetime(jusqu_a) if jusqu_a else now_datetime()
    stocks = [entrepot] if entrepot else [e.custom_warehouse for e in frappe.get_all("Employee", filters={"custom_warehouse": ["is", "set"]},
                                                                                       fields=["custom_warehouse"])]
    out = {}
    for wh in sorted(set(stocks)):
        emp = frappe.db.get_value("Employee", {"custom_warehouse": wh}, "employee_name")
        out[wh] = dict(bilan_ecarts_stock(wh, depuis, jusqu_a), employe=emp, periode=[str(depuis)[:16], str(jusqu_a)[:16]])
    return out


@frappe.whitelist()
def verifications_a_traiter():
    """Les vérifications qui attendent un geste de l'utilisateur connecté : « à valider » (responsable magasin,
    comptage d'un employé) ou « à accepter » (employé, quantités validées par le responsable). Pour le bandeau
    de l'onglet Solde et le badge de l'onglet Vérif."""
    _lecture()
    actifs = {w["name"]: w["libelle"] for w in entrepots()}
    out = []
    for nom in frappe.get_all(VERIF, filters={"statut": ["in", [A_VALIDER, A_CONFIRMER]]}, pluck="name", order_by="date asc"):
        v = frappe.get_doc(VERIF, nom)
        if v.entrepot not in actifs:
            continue
        actions = _actions_possibles(v)
        if "valider" in actions:
            geste, texte = "valider", _("comptage de {0} du {1} à VALIDER : {2} écart(s)").format(
                frappe.utils.get_fullname(v.valide_employe_par) if v.valide_employe_par else "?", frappe.utils.formatdate(v.date), cint(v.nb_ecarts))
        elif "confirmer" in actions:
            nb = sum(1 for l in v.lignes if l.ajuste)
            geste, texte = "accepter", _("quantités validées par {0} à ACCEPTER{1}").format(
                frappe.utils.get_fullname(v.valide_responsable_par) if v.valide_responsable_par else "?",
                _(" — {0} quantité(s) ajustée(s)").format(nb) if nb else _(" (aucun changement)"))
        elif "confirmer_pour_employe" in actions and not _employe_du_stock(v.entrepot):
            # L'employé du stock est parti : c'est à un responsable d'accepter (ou d'annuler) à sa place.
            geste, texte = "accepter_pour", _("employé parti — quantités validées par {0} à ACCEPTER à sa place (ou fiche à annuler)").format(
                frappe.utils.get_fullname(v.valide_responsable_par) if v.valide_responsable_par else "?")
        else:
            continue
        out.append({"name": v.name, "entrepot": v.entrepot, "libelle": actifs[v.entrepot], "geste": geste, "texte": texte})
    # Une fiche RENVOYÉE au comptage (des articles ont bougé) attend aussi l'employé du stock : sans cette ligne, rien
    # ne le lui disait — le 24/11/2026, Radhouan Sifi n'avait plus de bouton « Accepter » et aucun bandeau, et ses
    # 2 articles à recompter étaient noyés parmi 103 lignes.
    moi = _mon_employe()
    if moi and moi.custom_warehouse in actifs:
        for nom in frappe.get_all(VERIF, filters={"statut": EN_COURS, "entrepot": moi.custom_warehouse, "renvois": [">", 0]},
                                  pluck="name", order_by="date asc"):
            lignes = _a_recompter(frappe.get_doc(VERIF, nom))
            if lignes:
                out.append({"name": nom, "entrepot": moi.custom_warehouse, "libelle": actifs[moi.custom_warehouse], "geste": "recompter",
                            "texte": _("{0} article(s) ont bougé depuis le comptage : {1} — à recompter, puis terminer le comptage")
                            .format(len(lignes), _liste_courte([l.item_name or l.item_code for l in lignes], 4))})
    return out


@frappe.whitelist(methods=["POST"])
def commencer_verification(entrepot):
    """Ouvre (ou reprend) la vérification du stock, hors planning : pas de tâches créées."""
    _acces_verification(entrepot)
    _verifier_entrepot(entrepot)
    # Une fiche déjà ouverte (celle de la semaine, même prévue dans quelques jours) est reprise : compter un
    # peu avant le rendez-vous ne crée pas de doublon.
    existante = frappe.db.get_value(VERIF, {"entrepot": entrepot, "statut": ["in", OUVERTS]}, "name", order_by="date asc")
    return existante or ouvrir_verification(entrepot, nowdate(), avec_taches=False)


@frappe.whitelist()
def detail_verification(name):
    v = frappe.get_doc(VERIF, name)
    _acces_verification(v.entrepot)
    _assurer_photo(v)
    # Pendant le comptage aussi, la feuille montre le stock D'AUJOURD'HUI (06/10/2026) : une fiche ouverte le
    # 02/10 et comptée le 06/10 montrait encore 2 adaptateurs alors qu'un BL du 05/10 en avait sorti un — le
    # comptage aurait produit un faux écart, puis un renvoi automatique à la validation.
    if v.statut == EN_COURS:
        _rafraichir_systeme(v, seulement_si_change=True)
    if v.statut in (A_VALIDER, A_CONFIRMER) and _rafraichir_systeme(v):
        _renvoi_auto(v, [l.item_code for l in v.lignes if l.a_recompter])   # des articles ont bougé : à recompter
    if v.statut == TERMINEE and cint(v.nb_ecarts) and not any(l.analyse for l in v.lignes):
        try:
            _analyser(v)
            _sauver(v)
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Vérification stock : analyse des écarts")
    # ⚠️ Un Float vaut 0 en base, jamais None : « pas compté » se lit sur le drapeau `compte`.
    images = dict(frappe.get_all("Item", filters={"name": ["in", [l.item_code for l in v.lignes] or [""]]},
                                 fields=["name", "image"], as_list=True))
    from customization_app.enquete_ecarts import resume_enquete
    return {"fiche": _resume(v), "enquete": resume_enquete(v), "lignes": [{"item_code": l.item_code, "item_name": l.item_name, "qte_systeme": flt(l.qte_systeme, 6),
                                             "image": images.get(l.item_code), "verdict": l.get("verdict"), "enquete": l.get("enquete"),
                                             "qte_comptee": flt(l.qte_comptee, 6) if l.compte else None,
                                             "qte_employe": flt(l.qte_employe, 6) if l.ajuste else None, "ajuste": cint(l.ajuste),
                                             "a_recompter": cint(l.a_recompter),
                                             "ecart": flt(l.ecart, 6) if l.compte else None, "taux": flt(l.taux, 3),
                                             "valeur_ecart": flt(l.valeur_ecart, 3) if l.compte else None,
                                             "prix_vente": flt(l.get("prix_vente"), 3), "valeur_vente": flt(l.get("valeur_vente"), 3) if l.compte else None,
                                             "zones": l.zones, "commentaire": l.commentaire, "analyse": l.analyse}
                                            for l in v.lignes]}


def _dict_json(val) -> dict:
    """Un argument d'écran : dict, chaîne JSON, ou rien (None, « », « null » — un `null` JS arrive en chaîne
    vide, et `parse_json("")` lève)."""
    if isinstance(val, dict):
        return val
    if not val or str(val).strip() in ("", "null", "undefined"):
        return {}
    return frappe.parse_json(val) or {}


def _appliquer_comptage(v, comptes: dict):
    """comptes : {item_code: {"qte_comptee": x|None, "commentaire": s}} — recalcule écarts et bilan."""
    lignes = []
    for l in v.lignes:
        c = comptes.get(l.item_code)
        if c is not None:
            q = c.get("qte_comptee")
            l.compte = 1 if q not in (None, "") else 0
            l.qte_comptee = flt(q) if l.compte else 0
            l.commentaire = (c.get("commentaire") or "")[:140] or None
            if l.compte:
                l.a_recompter = 0
        lignes.append({"qte_systeme": l.qte_systeme, "qte_comptee": l.qte_comptee if l.compte else None, "taux": l.taux,
                       "prix_vente": l.get("prix_vente")})
    bilan = calculer_ecarts(lignes)
    for l, calc in zip(v.lignes, lignes):
        l.ecart = calc["ecart"] or 0
        l.valeur_ecart = calc["valeur_ecart"] or 0
        l.valeur_vente = calc["valeur_vente"] or 0
    v.update(bilan)
    v.nb_lignes = len(v.lignes)


@frappe.whitelist(methods=["POST"])
def enregistrer_verification(name, comptes):
    """Sauvegarde du comptage en cours (on peut s'interrompre et reprendre)."""
    v = frappe.get_doc(VERIF, name)
    _acces_verification(v.entrepot)
    if v.statut != EN_COURS:
        frappe.throw(_("Cette vérification n’est plus au comptage ({0}).").format(v.statut))
    _assurer_photo(v)
    _appliquer_comptage(v, _dict_json(comptes))
    _sauver(v)
    return _resume(v)


@frappe.whitelist(methods=["POST"])
def terminer_verification(name, comptes=None, note=None):
    """Fin du comptage = validation de l'employé : écarts figés et valorisés, fiche « À valider » par un
    responsable magasin. Le stock ne bouge qu'à SA validation (rapprochement)."""
    v = frappe.get_doc(VERIF, name)
    _acces_verification(v.entrepot)
    if v.statut != EN_COURS:
        frappe.throw(_("Cette vérification n’est plus au comptage ({0}).").format(v.statut))
    _assurer_photo(v)
    # Les écarts se figent contre le stock du moment, pas contre celui de l'ouverture de la fiche.
    _rafraichir_systeme(v, seulement_si_change=True)
    _appliquer_comptage(v, _dict_json(comptes))
    if not v.nb_comptes:
        frappe.throw(_("Aucun article compté : saisissez au moins une quantité."))
    restants = [l.item_name or l.item_code for l in v.lignes if l.a_recompter]
    if restants:
        frappe.throw(_("À recompter avant de terminer (stock modifié depuis le comptage) : {0}").format(", ".join(restants)))
    for l in v.lignes:
        l.ajuste, l.qte_employe = 0, (l.qte_comptee if l.compte else 0)
    if note:
        v.note = note[:500]
    emp = _employe_du_stock(v.entrepot)
    if not _est_employe_du_stock(v.entrepot) and emp and emp.user_id:
        # Un responsable magasin a compté À LA PLACE de l'employé (06/10/2026, VERIF-2026-00001 : Hedi ibidhii a
        # compté le stock de Mohamed Hedi Chouchane, qui ne voyait ensuite AUCUN bouton). Son comptage vaut
        # validation du responsable : la seconde signature revient à l'employé du stock, qui accepte les quantités
        # ou en change une (la fiche repart alors « À valider »).
        return passer_a_l_employe(v, frappe.session.user, now_datetime())
    v.statut = A_VALIDER
    v.valide_employe_par, v.valide_employe_le = frappe.session.user, now_datetime()
    v.valide_responsable_par = v.valide_responsable_le = None
    _sauver(v)
    # La tâche du calendrier reste OUVERTE : elle ne passe au vert qu'à l'accord des deux (`_cloturer`). Elle était
    # fermée ici, dès la fin du comptage, avant toute validation (demande du 23/11/2026 : « lorsqu'ils terminent
    # les deux et acceptent mutuellement la vérification, ça doit devenir vert »).
    cfg = config_verification()
    resp = frappe.db.get_value("Employee", cfg["responsable"], "user_id") if cfg["responsable"] else None
    if resp and resp != frappe.session.user:
        _prevenir(resp, _("🧾 Vérification {0} ({1}) à valider : {2} écart(s)").format(v.name, se_court(v.entrepot), cint(v.nb_ecarts)), v.name)
    return _resume(v)


def passer_a_l_employe(v, compte_par: str, compte_le) -> dict:
    """Un comptage fait par un responsable magasin part chez l'employé du stock pour la seconde signature :
    « À confirmer », le responsable qui a compté porté comme valideur. Sert à `terminer_verification` et au
    patch qui reprend les fiches restées « À valider » sans geste possible pour l'employé."""
    v.statut = A_CONFIRMER
    v.valide_responsable_par, v.valide_responsable_le = compte_par, compte_le
    v.valide_employe_par = v.valide_employe_le = None
    v.note = ((v.note + "\n") if v.note else "") + _(
        "Compté par {0} (responsable magasin) à la place de l’employé : quantités à accepter par l’employé du stock."
    ).format(frappe.utils.get_fullname(compte_par))
    _sauver(v)
    emp = _employe_du_stock(v.entrepot)
    if emp and emp.user_id and emp.user_id != frappe.session.user:
        _prevenir(emp.user_id, _("🧾 Vérification {0} comptée par {1} : quantités à accepter")
                  .format(v.name, frappe.utils.get_fullname(compte_par)), v.name)
    return _resume(v)


def _rafraichir_systeme(v, seulement_si_change: bool = False) -> list[str]:
    """Relit les quantités système du stock (décision utilisateur 02/10/2026). Un article qui a BOUGÉ depuis
    le comptage perd son comptage : il est « à recompter » (le compté d'hier ne dit plus rien du stock
    d'aujourd'hui). Rend les articles concernés ; les écarts des autres sont recalculés.
    `seulement_si_change` : rien n'est écrit si aucune quantité n'a bougé (relecture à chaque ouverture)."""
    qtes = _quantites([l.item_code for l in v.lignes], [v.entrepot])
    bouges, change = [], False
    mouvements = None
    for l in v.lignes:
        nouveau = qtes.get((l.item_code, v.entrepot), 0.0)
        if abs(flt(nouveau, 6) - flt(l.qte_systeme, 6)) > 1e-6:
            change = True
            if l.compte:
                if mouvements is None:
                    mouvements = _pieces_depuis(v)
                pieces = mouvements.get(l.item_code) or []
                l.commentaire = (_("Stock modifié depuis le comptage ({0} → {1}{2}) : à recompter")
                                 .format("%g" % flt(l.qte_systeme, 6), "%g" % flt(nouveau, 6),
                                         (", " + ", ".join(pieces)) if pieces else ""))[:140]
                l.compte, l.qte_comptee, l.qte_employe, l.ajuste, l.a_recompter = 0, 0, 0, 0, 1
                bouges.append(l.item_code)
            l.qte_systeme = nouveau
    if v.statut == EN_COURS:
        # Les articles ENTRÉS dans le stock depuis la photographie s'ajoutent à la feuille (08/10/2026) : la fiche
        # d'Akram photographiée le 02/10 (34 articles) ignorait les 39 articles reçus après la remise à zéro du 05/10
        # — seules les quantités des lignes déjà présentes étaient relues.
        presents = {l.item_code for l in v.lignes}
        nouveaux = [p for p in _photographie(v.entrepot) if p["item_code"] not in presents]
        if nouveaux:
            change = True
            for p in nouveaux:
                v.append("lignes", p)
            v.lignes.sort(key=lambda l: (l.item_name or l.item_code or "").lower())   # même ordre que la photographie
            for i, l in enumerate(v.lignes, 1):
                l.idx = i
    if seulement_si_change and not change:
        return bouges
    _appliquer_comptage(v, {})
    v.rafraichi_le = now_datetime()
    _sauver(v)
    return bouges


_PIECES_COURTES = {"Delivery Note": "BL", "Stock Entry": "transfert", "Stock Reconciliation": "rapprochement",
                   "Sales Invoice": "facture", "Purchase Receipt": "réception", "Purchase Invoice": "facture d'achat"}


def _pieces_depuis(v) -> dict:
    """{article: ["BL MAT-DN-…", …]} : les pièces passées sur le stock de la fiche depuis la dernière relecture des
    quantités système. Sert à dire POURQUOI un article est à recompter : le 24/11/2026, VERIF-2026-00022 de Radhouan
    Sifi est repartie au comptage à l'ouverture de la fiche par Wassim, à cause d'un BL que Radhouan avait lui-même
    passé à 10:42 — rien sur la fiche ne le disait, et son nom à lui n'apparaissait nulle part. Indicatif seulement."""
    depuis = v.get("rafraichi_le") or v.get("valide_responsable_le") or v.get("valide_employe_le") or v.creation
    rows = frappe.db.sql("""select item_code, voucher_type, voucher_no, max(creation) quand from `tabStock Ledger Entry`
                            where warehouse=%s and is_cancelled=0 and creation > %s and item_code in %s
                            group by item_code, voucher_type, voucher_no order by quand""",
                         (v.entrepot, depuis, [l.item_code for l in v.lignes] or [""]), as_dict=True)
    out = {}
    for r in rows:
        out.setdefault(r.item_code, []).append("%s %s" % (_PIECES_COURTES.get(r.voucher_type, r.voucher_type), r.voucher_no))
    return {k: p[-3:] for k, p in out.items()}


def _a_recompter(v) -> list:
    return [l for l in v.lignes if l.a_recompter]


def _liste_courte(noms: list, n: int = 6) -> str:
    """« a, b, c » — au-delà de n : « a, b, c et 4 autre(s) ». PURE."""
    noms = [x for x in noms if x]
    return ", ".join(noms[:n]) + (_(" et {0} autre(s)").format(len(noms) - n) if len(noms) > n else "")


def _deja_renvoyee(v):
    """L'écran était resté ouvert sur « À valider » / « À confirmer » pendant qu'une autre ouverture renvoyait
    la fiche au comptage (le 24/11/2026 : Radhouan sur « Accepter », la fiche repartie à 10:56 par l'ouverture de
    Wassim) : on répond comme le renvoi lui-même — l'écran dit quoi recompter — au lieu d'un refus « pas à
    confirmer (En cours) » qui ne dit rien."""
    lignes = _a_recompter(v) if v.statut == EN_COURS else []
    return dict(_resume(v), renvoye=True, a_recompter=[l.item_code for l in lignes]) if lignes else None


def _renvoi_auto(v, bouges: list[str]) -> dict:
    """Des articles ont bougé : leur comptage est effacé, la fiche repart au comptage chez l'employé."""
    v.statut = EN_COURS
    v.valide_employe_par = v.valide_employe_le = v.valide_responsable_par = v.valide_responsable_le = None
    v.renvois = cint(v.renvois) + 1
    noms = {l.item_code: (l.item_name or l.item_code) for l in v.lignes}
    # La note dit QUI a constaté le renvoi (la fiche est enregistrée à son nom : c'est l'ouverture de la fiche
    # qui relit le stock, pas un geste de sa part) et quels articles recompter.
    v.note = ((v.note + "\n") if v.note else "") + _(
        "Renvoi automatique le {0} (constaté à l’ouverture par {1}) : {2} article(s) ont bougé depuis le comptage — {3}. "
        "À recompter, puis terminer le comptage."
    ).format(frappe.utils.format_datetime(now_datetime(), "dd/MM HH:mm"), frappe.utils.get_fullname(frappe.session.user),
             len(bouges), _liste_courte([noms.get(c, c) for c in bouges]))
    _sauver(v)
    if v.tache_employe and frappe.db.get_value("Tache de travail", v.tache_employe, "status") == "Completed":
        _statut_tache(v.tache_employe, "Open")
    emp = _employe_du_stock(v.entrepot)
    if emp and emp.user_id and emp.user_id != frappe.session.user:
        _prevenir(emp.user_id, _("🧾 Vérification {0} : {1} article(s) ont bougé depuis votre comptage, à recompter : {2}")
                  .format(v.name, len(bouges), _liste_courte([noms.get(c, c) for c in bouges], 3)), v.name)
    return dict(_resume(v), renvoye=True, a_recompter=bouges)


def _est_employe_du_stock(entrepot: str) -> bool:
    moi = _mon_employe()
    return bool(moi and moi.custom_warehouse == entrepot)


def _actions_possibles(v) -> list[str]:
    """Les boutons de l'utilisateur connecté sur cette fiche : compter / terminer (En cours), valider /
    renvoyer (À valider, responsable AUTRE que l'employé du stock), confirmer / recompter (À confirmer,
    employé du stock)."""
    if v.statut == EN_COURS:
        return ["compter"] + (["annuler"] if est_responsable() else [])
    if v.statut == A_VALIDER:
        if est_responsable():
            return (["valider", "renvoyer"] if not _est_employe_du_stock(v.entrepot) else []) + ["annuler"]
        return []
    if v.statut == A_CONFIRMER:
        if _est_employe_du_stock(v.entrepot):
            return ["confirmer", "recompter"] + (["annuler"] if est_responsable() else [])
        # Un responsable magasin AUTRE que celui qui a validé peut accepter à la place de l'employé (absent,
        # parti — cas réel : Akram sorti, fiche du 14/10 bloquée deux semaines) : la règle des deux personnes
        # tient toujours, et la fiche garde la trace (`pour_employe`). Demande du 29/10/2026.
        # Le responsable principal du magasin et les administrateurs acceptent aussi le comptage qu'ils ont eux-mêmes
        # validé (`valide_seul`, 27/11/2026).
        if est_responsable() and (frappe.session.user != v.valide_responsable_par or valide_seul()):
            return ["confirmer_pour_employe", "annuler"]
        return ["annuler"] if est_responsable() else []
    return []


def _rapprochement(v):
    """Le rapprochement de stock du véhicule : la quantité comptée devient la quantité système, pour les
    articles comptés dont l'écart n'est pas nul (décision utilisateur 02/10/2026 : rapprochement sur le véhicule,
    l'écart est un gain / une perte d'inventaire). Rien à rapprocher → None."""
    lignes = [l for l in v.lignes if l.compte and abs(flt(l.ecart, 6)) > 1e-6]
    if not lignes:
        return None
    societe = _societe()
    doc = frappe.new_doc("Stock Reconciliation")
    doc.update({"purpose": "Stock Reconciliation", "company": societe,
                "expense_account": frappe.db.get_value("Company", societe, "stock_adjustment_account"),
                "cost_center": frappe.db.get_value("Company", societe, "cost_center")})
    for l in lignes:
        taux = flt(l.taux, 6) or flt(frappe.db.get_value("Item", l.item_code, "valuation_rate"), 6)
        doc.append("items", {"item_code": l.item_code, "warehouse": v.entrepot, "qty": flt(l.qte_comptee, 6),
                             "valuation_rate": taux if flt(l.qte_comptee, 6) > 0 else 0})
    doc.flags.ignore_permissions = True
    doc.flags.depuis_verification = v.name          # seul laissez-passer du hook stock_reconciliation_before_submit
    doc.insert()
    doc.submit()
    doc.add_comment("Comment", _("Vérification du stock {0} ({1}) : comptage validé par {2}, validé par {3}.")
                    .format(v.entrepot, v.name, frappe.utils.get_fullname(v.valide_employe_par),
                            frappe.utils.get_fullname(v.valide_responsable_par)))
    return doc.name


# ── Analyse automatique des écarts (demande du 20/10/2026) ───────────────────
#
# À chaque clôture de comptage, chaque écart reçoit une explication lue dans le grand livre de la période
# (depuis la vérification précédente) : variante substituée (+1 d'un article jamais en stock, −1 d'un voisin),
# consommé sans document (aucune sortie enregistrée), correction du comptage précédent, manque malgré des
# sorties, entrée sans document. Les fiches terminées avant cette date sont analysées à leur ouverture.

SUBSTITUTION, SANS_DOCUMENT, CORRECTION, APRES_SORTIES, ENTREE_SANS_DOC = (
    "substitution", "sans_document", "correction", "apres_sorties", "entree_sans_document")
JOURS_JAMAIS_VENDU = 90


def _prefixe_code(item_code: str) -> str:
    """« Acc020-A » → « Acc020 » ; trop court (« M-50-FR » → « M ») = pas de préfixe utile."""
    p = (item_code or "").split("-")[0]
    return p if len(p) >= 3 else ""


def _voisins(a: dict, b: dict) -> bool:
    """Deux articles « voisins » : même préfixe de code, sinon même groupe d'articles."""
    pa, pb = _prefixe_code(a["item_code"]), _prefixe_code(b["item_code"])
    if pa and pb:
        return pa == pb
    return bool(a.get("item_group")) and a.get("item_group") == b.get("item_group")


def _libelle_pieces(mvts: list[dict], signe: int, limite: int = 3) -> str:
    noms = []
    for m in mvts:
        if (m["qty"] < 0) == (signe < 0) and m["voucher_no"] not in noms:
            noms.append(m["voucher_no"])
    extra = f" +{len(noms) - limite}" if len(noms) > limite else ""
    return ", ".join(noms[:limite]) + extra


def diagnostiquer_ecarts(ecarts: list[dict], mouvements: dict[str, list[dict]], precedents: dict[str, float],
                         depuis: str, ventes_90j: dict[str, int] | None = None) -> dict[str, dict]:
    """Pour chaque écart, {"code", "texte"}.

    ecarts      : [{item_code, item_name, item_group, ecart, qte_systeme}] (écart ≠ 0 seulement)
    mouvements  : item_code → [{voucher_type, voucher_no, qty, date}] de la période, hors rapprochements
    precedents  : item_code → écart constaté au comptage précédent (≠ 0)
    depuis      : date (texte) du début de période, pour les libellés
    ventes_90j  : item_code → nombre de sorties par BL sur 90 jours (0 = jamais vendu de ce stock)"""
    ventes_90j = ventes_90j or {}
    mvts = {c: [m for m in (mouvements.get(c) or []) if m.get("voucher_type") != "Stock Reconciliation"] for c in {e["item_code"] for e in ecarts}}
    out: dict[str, dict] = {}
    plus = [e for e in ecarts if flt(e["ecart"]) > 0]
    moins = [e for e in ecarts if flt(e["ecart"]) < 0]
    # 1. substitutions : un + (souvent vendu sans stock) contre un − voisin
    pris = set()
    for e in plus:
        candidats = [m for m in moins if m["item_code"] not in pris and _voisins(e, m)]
        if not candidats:
            continue
        # le voisin le plus proche en quantité, préfixe de code d'abord
        m = sorted(candidats, key=lambda x: (not (_prefixe_code(x["item_code"]) and _prefixe_code(x["item_code"]) == _prefixe_code(e["item_code"])),
                                              abs(abs(flt(x["ecart"])) - flt(e["ecart"]))))[0]
        pris.add(m["item_code"]); pris.add(e["item_code"])
        bls = _libelle_pieces(mvts.get(e["item_code"], []), -1)
        sans_stock = flt(e.get("qte_systeme")) <= 0
        nom_e, nom_m = e.get("item_name") or e["item_code"], m.get("item_name") or m["item_code"]
        if bls and sans_stock:
            debut = _("Sorti sur BL {0} alors que ce stock n'en avait pas").format(bls)
        elif bls:
            debut = _("Sorti sur BL {0}").format(bls)
        else:
            debut = _("Compté en plus sans aucun mouvement")
        out[e["item_code"]] = {"code": SUBSTITUTION, "avec": m["item_code"],
                               "texte": debut + " ; " + _("c'est probablement « {0} » qui a été posé à la place").format(nom_m)}
        out[m["item_code"]] = {"code": SUBSTITUTION, "avec": e["item_code"], "texte":
            _("Variante substituée : posé à la place de « {0} »{1}").format(nom_e, f" ({bls})" if bls else "")}
    # 2. le reste
    for e in ecarts:
        c = e["item_code"]
        if c in out:
            continue
        prec = flt(precedents.get(c))
        if prec and (prec > 0) != (flt(e["ecart"]) > 0):
            out[c] = {"code": CORRECTION, "texte": _("Corrige le comptage précédent ({0} : {1}{2})").format(
                depuis, "+" if prec > 0 else "", f"{prec:g}")}
            continue
        sorties = [m for m in mvts.get(c, []) if m["qty"] < 0]
        if flt(e["ecart"]) < 0:
            if not sorties:
                jamais = c in ventes_90j and ventes_90j.get(c, 0) == 0
                out[c] = {"code": SANS_DOCUMENT, "texte": _("Aucune sortie enregistrée depuis le {0} : consommé en intervention sans document").format(depuis)
                          + (_(" ; jamais sorti par BL depuis {0} jours").format(JOURS_JAMAIS_VENDU) if jamais else "")}
            else:
                out[c] = {"code": APRES_SORTIES, "texte": _("{0} sortie(s) enregistrée(s) sur la période ({1}) : il manque {2} de plus").format(
                    len(sorties), _libelle_pieces(sorties, -1), f"{-flt(e['ecart']):g}")}
        else:
            out[c] = {"code": ENTREE_SANS_DOC, "texte": _("Entrée sans document : reçu ou rendu sans transfert enregistré")}
    return out


def resume_analyse(diags: dict[str, dict]) -> str:
    """Une ligne de synthèse : « 2 substitutions, 3 consommés sans document, 1 correction »."""
    libelles = {SUBSTITUTION: (_("variante substituée"), _("variantes substituées")),
                SANS_DOCUMENT: (_("consommé sans document"), _("consommés sans document")),
                CORRECTION: (_("correction du comptage précédent"), _("corrections du comptage précédent")),
                APRES_SORTIES: (_("manque malgré des sorties"), _("manques malgré des sorties")),
                ENTREE_SANS_DOC: (_("entrée sans document"), _("entrées sans document"))}
    comptes: dict[str, int] = {}
    for d in diags.values():
        comptes[d["code"]] = comptes.get(d["code"], 0) + 1
    if SUBSTITUTION in comptes:
        comptes[SUBSTITUTION] = comptes[SUBSTITUTION] // 2 or 1   # une substitution = deux lignes
    parts = [f"{n} {libelles[c][0] if n == 1 else libelles[c][1]}" for c, n in comptes.items() if c in libelles]
    return ", ".join(parts)


def _mouvements_periode(entrepot: str, codes: list[str], depuis, jusqu_a) -> dict[str, list[dict]]:
    if not codes:
        return {}
    rows = frappe.db.sql("""
        SELECT item_code, voucher_type, voucher_no, actual_qty AS qty, posting_date AS date
        FROM `tabStock Ledger Entry`
        WHERE warehouse = %(w)s AND is_cancelled = 0 AND item_code IN %(codes)s
          AND voucher_type != 'Stock Reconciliation'
          AND TIMESTAMP(posting_date, posting_time) > %(d)s AND TIMESTAMP(posting_date, posting_time) <= %(j)s
        ORDER BY posting_date, posting_time
    """, {"w": entrepot, "codes": tuple(codes), "d": depuis, "j": jusqu_a}, as_dict=True)
    out: dict[str, list[dict]] = {}
    for r in rows:
        out.setdefault(r.item_code, []).append({"voucher_type": r.voucher_type, "voucher_no": r.voucher_no,
                                                "qty": flt(r.qty), "date": str(r.date)})
    return out


def _ventes_90j(entrepot: str, codes: list[str], jusqu_a) -> dict[str, int]:
    if not codes:
        return {}
    rows = frappe.db.sql("""
        SELECT item_code, COUNT(*) AS n FROM `tabStock Ledger Entry`
        WHERE warehouse = %(w)s AND is_cancelled = 0 AND item_code IN %(codes)s AND voucher_type = 'Delivery Note'
          AND actual_qty < 0 AND posting_date >= %(d)s AND posting_date <= %(j)s
        GROUP BY item_code
    """, {"w": entrepot, "codes": tuple(codes), "d": add_days(getdate(jusqu_a), -JOURS_JAMAIS_VENDU), "j": getdate(jusqu_a)}, as_dict=True)
    return {c: 0 for c in codes} | {r.item_code: cint(r.n) for r in rows}


def _analyser(v) -> dict[str, dict]:
    """Pose `analyse` sur chaque ligne en écart et la synthèse sur la fiche. Renvoie les diagnostics."""
    lignes = [l for l in v.lignes if l.compte and abs(flt(l.ecart, 6)) > 1e-6]
    fin = v.termine_le or now_datetime()
    precedente = frappe.get_all(VERIF, filters={"entrepot": v.entrepot, "statut": TERMINEE, "name": ["!=", v.name],
                                                "termine_le": ["<", fin]},
                                fields=["name", "termine_le", "date"], order_by="termine_le desc", limit=1)
    if precedente:
        depuis_dt, depuis_txt = precedente[0].termine_le, frappe.utils.formatdate(getdate(precedente[0].termine_le))
        precedents = {l.item_code: flt(l.ecart) for l in frappe.get_all("Verification Stock Ligne",
                      filters={"parent": precedente[0].name, "compte": 1}, fields=["item_code", "ecart"]) if abs(flt(l.ecart, 6)) > 1e-6}
    else:
        depuis_dt, depuis_txt, precedents = add_days(getdate(fin), -30), frappe.utils.formatdate(add_days(getdate(fin), -30)), {}
    # La période part du DERNIER rapprochement de ce stock (fiche ou non : le 13/10/2026, un rapprochement
    # hors fiche remettait les compteurs à zéro), s'il est plus récent que la fiche précédente.
    dernier_rappro = frappe.db.sql("""
        SELECT MAX(TIMESTAMP(sr.posting_date, sr.posting_time)) FROM `tabStock Reconciliation` sr
        JOIN `tabStock Reconciliation Item` i ON i.parent = sr.name
        WHERE sr.docstatus = 1 AND i.warehouse = %s AND sr.name != IFNULL(%s, '') AND TIMESTAMP(sr.posting_date, sr.posting_time) < %s
    """, (v.entrepot, v.rapprochement, fin))[0][0]
    if dernier_rappro and get_datetime(dernier_rappro) > get_datetime(depuis_dt):
        depuis_dt, depuis_txt = dernier_rappro, frappe.utils.formatdate(getdate(dernier_rappro))
    codes = [l.item_code for l in lignes]
    groupes = dict(frappe.get_all("Item", filters={"name": ["in", codes or [""]]}, fields=["name", "item_group"], as_list=True))
    ecarts = [{"item_code": l.item_code, "item_name": l.item_name, "item_group": groupes.get(l.item_code),
               "ecart": flt(l.ecart, 6), "qte_systeme": flt(l.qte_systeme, 6)} for l in lignes]
    diags = diagnostiquer_ecarts(ecarts, _mouvements_periode(v.entrepot, codes, depuis_dt, fin), precedents, depuis_txt,
                                 _ventes_90j(v.entrepot, codes, fin))
    for l in v.lignes:
        d = diags.get(l.item_code)
        l.analyse = d["texte"] if d else None
    v.analyse = resume_analyse(diags) if diags else None
    return diags


def fiches_couvertes(fiche: dict, autres: list, jour) -> list:
    """Les vérifications du même stock qu'un comptage ACCEPTÉ ce `jour` rend sans objet : celles qui étaient dues
    (date passée ou du jour), encore « En cours » et jamais commencées. PURE.

    30/11/2026 : Sadok et Hedi acceptent à 09:50 un comptage — celui de la fiche du 23/11, restée ouverte, que
    l'écran présente d'abord (la plus ancienne). La fiche du 30/11, créée d'avance par le planificateur, n'est pas
    touchée : ses deux tâches restent « à compter par Sadok » au calendrier du jour alors que le stock vient d'être
    compté et accepté par les deux. Ce décalage d'une semaine durait depuis octobre. Un comptage accepté vaut pour
    le stock tel qu'il est CE JOUR-LÀ : il clôt donc aussi les rendez-vous échus du même stock.
    Ne sont pas couvertes : une fiche à venir (rendez-vous de la semaine prochaine), une fiche déjà commencée
    (quelqu'un y a saisi des quantités) ou en attente de signature."""
    jour = getdate(jour)
    return [a["name"] for a in autres
            if a["name"] != fiche["name"] and a.get("entrepot") == fiche.get("entrepot") and a.get("statut") == EN_COURS
            and a.get("date") and getdate(a["date"]) <= jour and not cint(a.get("nb_comptes"))]


def _couvrir(nom: str, par_fiche: str, quand, par: str) -> None:
    """Ferme une vérification échue que le comptage de `par_fiche` rend sans objet : la fiche dit pourquoi, et ses
    tâches du calendrier passent au vert (le stock A été vérifié), pas au gris barré d'une annulation."""
    f = frappe.get_doc(VERIF, nom)
    f.statut = ANNULEE
    f.annule_par, f.annule_le = par, quand
    f.termine_par, f.termine_le = par, quand
    f.motif_annulation = _("Couverte par le comptage accepté le {0} sur la fiche {1} : le stock a été vérifié ce "
                           "jour-là, cette fiche prévue n'avait pas été commencée.").format(
        frappe.utils.format_date(getdate(quand)), par_fiche)[:500]
    _sauver(f)
    for t in (f.tache_employe, f.tache_responsable):
        if t and frappe.db.get_value("Tache de travail", t, "status") == "Open":
            _statut_tache(t, "Completed")


def _couvrir_les_fiches_echues(v) -> list:
    """Après l'acceptation des deux : les autres rendez-vous échus et non commencés du même stock sont couverts."""
    autres = frappe.get_all(VERIF, filters={"entrepot": v.entrepot, "statut": EN_COURS, "name": ["!=", v.name]},
                            fields=["name", "entrepot", "statut", "date", "nb_comptes"], order_by="date asc")
    couvertes = fiches_couvertes({"name": v.name, "entrepot": v.entrepot}, autres, nowdate())
    for nom in couvertes:
        _couvrir(nom, v.name, v.termine_le or now_datetime(), v.termine_par or frappe.session.user)
    return couvertes


def _cloturer(v):
    """Les deux validations sont là : rapprochement, fiche terminée, tâches fermées, écarts analysés."""
    v.rapprochement = _rapprochement(v)
    v.statut = TERMINEE
    v.termine_le, v.termine_par = now_datetime(), frappe.session.user
    try:
        _analyser(v)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Vérification stock : analyse des écarts")   # jamais bloquant
    _sauver(v)
    for t in (v.tache_employe, v.tache_responsable):
        if t and frappe.db.get_value("Tache de travail", t, "status") == "Open":
            _statut_tache(t, "Completed")
    try:
        # Le comptage accepté vaut pour le stock d'aujourd'hui : les rendez-vous échus du même stock, jamais
        # commencés, passent au vert avec lui (sinon la tuile du jour reste « à compter » après l'accord des deux).
        _couvrir_les_fiches_echues(v)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Vérification stock : fiches échues non couvertes")   # jamais bloquant
    if cint(v.nb_ecarts):
        # Enquête (actions de l'employé, BL hors stock, brouillons, balance des kits, relecture IA) en tâche de
        # fond après commit : elle appelle OpenAI, la clôture ne doit pas l'attendre. Relançable depuis la fiche.
        try:
            frappe.enqueue("customization_app.enquete_ecarts.enqueter_en_tache", name=v.name, queue="long",
                           enqueue_after_commit=True, job_name=f"enquete_ecarts {v.name}")
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Vérification stock : enquête non lancée")


@frappe.whitelist(methods=["POST"])
def valider_verification(name, comptes=None, note=None):
    """Validation du responsable magasin (jamais l'employé du stock lui-même). Sans changement de quantité :
    rapprochement et clôture. Avec un ajustement : la fiche repasse à l'employé (« À confirmer »), l'ajustement
    tracé ligne à ligne (quantité de l'employé conservée)."""
    v = frappe.get_doc(VERIF, name)
    _responsable()
    if _est_employe_du_stock(v.entrepot):
        frappe.throw(_("Votre propre stock : un autre responsable magasin doit valider ce comptage."), frappe.PermissionError)
    if v.statut != A_VALIDER:
        deja = _deja_renvoyee(v)
        if deja:
            return deja
        frappe.throw(_("Cette vérification n’est pas à valider ({0}).").format(v.statut))
    comptes = _dict_json(comptes)
    bouges = _rafraichir_systeme(v)
    if bouges:
        return _renvoi_auto(v, bouges)
    avant = {l.item_code: (cint(l.compte), flt(l.qte_comptee, 6)) for l in v.lignes}
    _appliquer_comptage(v, comptes)
    ajustes = []
    for l in v.lignes:
        if (cint(l.compte), flt(l.qte_comptee, 6)) != avant[l.item_code]:
            l.ajuste = 1
            l.qte_employe = avant[l.item_code][1]
            ajustes.append("%s : %g → %g" % (l.item_name or l.item_code, avant[l.item_code][1], flt(l.qte_comptee, 6)))
    v.valide_responsable_par, v.valide_responsable_le = frappe.session.user, now_datetime()
    if note:
        v.note = ((v.note + "\n") if v.note else "") + note[:500]
    # Toujours vers l'employé : la validation est mutuelle, il accepte les quantités du responsable (ou en change
    # une, et la fiche revient ici).
    v.statut = A_CONFIRMER
    v.valide_employe_par = v.valide_employe_le = None
    _sauver(v)
    emp = _employe_du_stock(v.entrepot)
    if emp and emp.user_id:
        _prevenir(emp.user_id, (_("🧾 Vérification {0} validée par {1} : {2} quantité(s) ajustée(s), à confirmer")
                                if ajustes else _("🧾 Vérification {0} validée par {1}, à confirmer"))
                  .format(v.name, frappe.utils.get_fullname(frappe.session.user), len(ajustes)), v.name)
    return dict(_resume(v), ajustes=ajustes)


@frappe.whitelist(methods=["POST"])
def confirmer_verification(name, comptes=None, pour_employe=0):
    """L'employé du stock répond aux quantités du responsable. Sans changement : validation mutuelle acquise,
    rapprochement, clôture. S'il en change une (`comptes`) : la fiche revient au responsable (« À valider »),
    le changement tracé en commentaire — c'est lui qui a le dernier mot.
    `pour_employe` : un responsable magasin AUTRE que le validateur accepte à la place de l'employé (absent ou
    parti), telles quelles — sans changer de quantité — et la fiche en garde la trace."""
    v = frappe.get_doc(VERIF, name)
    pour_employe = cint(pour_employe)
    if pour_employe:
        _responsable()
        if frappe.session.user == v.valide_responsable_par and not valide_seul():
            frappe.throw(_("Vous avez validé ce comptage : un AUTRE responsable magasin doit l’accepter à la place de l’employé."),
                         frappe.PermissionError)
        comptes = None
    elif not _est_employe_du_stock(v.entrepot):
        frappe.throw(_("Seul l’employé de ce stock confirme les quantités validées."), frappe.PermissionError)
    if v.statut != A_CONFIRMER:
        deja = _deja_renvoyee(v)
        if deja:
            return deja
        frappe.throw(_("Cette vérification n’est pas à confirmer ({0}).").format(v.statut))
    bouges = _rafraichir_systeme(v)
    if bouges:
        return _renvoi_auto(v, bouges)
    comptes = _dict_json(comptes)
    avant = {l.item_code: (cint(l.compte), flt(l.qte_comptee, 6)) for l in v.lignes}
    _appliquer_comptage(v, comptes)
    changes = []
    for l in v.lignes:
        if (cint(l.compte), flt(l.qte_comptee, 6)) != avant[l.item_code]:
            l.qte_employe, l.ajuste = flt(l.qte_comptee, 6), 0
            l.commentaire = (_("Modifié par l’employé après validation ({0} → {1})")
                             .format(avant[l.item_code][1], flt(l.qte_comptee, 6)))[:140]
            changes.append("%s : %g → %g" % (l.item_name or l.item_code, avant[l.item_code][1], flt(l.qte_comptee, 6)))
    v.valide_employe_par, v.valide_employe_le = frappe.session.user, now_datetime()
    if pour_employe:
        v.pour_employe = 1
        emp = frappe.db.get_value("Employee", v.employe, "employee_name") if v.employe else None
        v.note = ((v.note + "\n") if v.note else "") + _("Accepté par {0} à la place de l’employé{1}.").format(
            frappe.utils.get_fullname(frappe.session.user), (" " + emp) if emp else "")
    if changes:
        v.statut = A_VALIDER
        v.valide_responsable_par = v.valide_responsable_le = None
        _sauver(v)
        cfg = config_verification()
        resp = frappe.db.get_value("Employee", cfg["responsable"], "user_id") if cfg["responsable"] else None
        if resp and resp != frappe.session.user:
            _prevenir(resp, _("🧾 Vérification {0} : {1} quantité(s) modifiée(s) par l’employé, à revalider")
                      .format(v.name, len(changes)), v.name)
        return dict(_resume(v), changes=changes)
    _cloturer(v)
    return dict(_resume(v), changes=[])


@frappe.whitelist(methods=["POST"])
def annuler_verification(name, motif=None):
    """Un responsable magasin abandonne une fiche ouverte (employé parti, fiche en double…) : statut « Annulée »,
    tâches fermées, rien n'est rapproché. La fiche reste visible dans l'historique du stock avec son motif."""
    v = frappe.get_doc(VERIF, name)
    _responsable()
    if v.statut not in OUVERTS:
        frappe.throw(_("Cette vérification n’est pas ouverte ({0}).").format(v.statut))
    _annuler(v, motif, frappe.session.user)
    return _resume(v)


def _annuler(v, motif, par):
    """Le geste d'annulation lui-même (fiche « Annulée », tâches fermées, employé prévenu) — par un responsable
    (`annuler_verification`) ou par le cron (`annuler_planifiees_sans_objet`)."""
    v.statut = ANNULEE
    v.annule_par, v.annule_le = par, now_datetime()
    v.termine_par, v.termine_le = par, now_datetime()
    v.motif_annulation = (motif or "")[:500] or None
    _sauver(v)
    options = (frappe.get_meta("Tache de travail").get_field("status").options or "").split("\n")
    ferme = "Cancelled" if "Cancelled" in options else "Completed"
    for t in (v.tache_employe, v.tache_responsable):
        if t and frappe.db.get_value("Tache de travail", t, "status") == "Open":
            _statut_tache(t, ferme)
    emp = _employe_du_stock(v.entrepot)
    if emp and emp.user_id and emp.user_id != par and cint(frappe.db.get_value("User", emp.user_id, "enabled")):
        _prevenir(emp.user_id, _("🧾 Vérification {0} annulée par {1}").format(v.name, frappe.utils.get_fullname(par)), v.name)


@frappe.whitelist(methods=["POST"])
def renvoyer_verification(name, motif=None):
    """Retour au comptage : par le responsable (« À valider ») ou par l'employé qui conteste un ajustement
    (« À confirmer »). Les validations tombent, les quantités saisies restent pour être corrigées."""
    v = frappe.get_doc(VERIF, name)
    _acces_verification(v.entrepot)
    if v.statut not in (A_VALIDER, A_CONFIRMER):
        frappe.throw(_("Cette vérification n’est pas en attente ({0}).").format(v.statut))
    if v.statut == A_VALIDER and not est_responsable():
        frappe.throw(_("Seul un responsable magasin renvoie un comptage à valider."), frappe.PermissionError)
    if v.statut == A_CONFIRMER and not _est_employe_du_stock(v.entrepot):
        frappe.throw(_("Seul l’employé de ce stock recompte une fiche à confirmer."), frappe.PermissionError)
    v.statut = EN_COURS
    v.valide_employe_par = v.valide_employe_le = v.valide_responsable_par = v.valide_responsable_le = None
    v.renvois = cint(v.renvois) + 1
    if motif:
        v.note = ((v.note + "\n") if v.note else "") + _("Renvoi par {0} : {1}").format(frappe.utils.get_fullname(frappe.session.user), motif[:300])
    _sauver(v)
    if v.tache_employe and frappe.db.get_value("Tache de travail", v.tache_employe, "status") == "Completed":
        _statut_tache(v.tache_employe, "Open")
    emp = _employe_du_stock(v.entrepot)
    if emp and emp.user_id and emp.user_id != frappe.session.user:
        _prevenir(emp.user_id, _("🧾 Vérification {0} renvoyée au comptage par {1}").format(v.name, frappe.utils.get_fullname(frappe.session.user)), v.name)
    return _resume(v)


@frappe.whitelist()
def historique_verifications(entrepot, limite=12):
    _acces_verification(entrepot)
    return [_resume(frappe.get_doc(VERIF, v.name)) for v in frappe.get_all(VERIF, filters={"entrepot": entrepot, "statut": TERMINEE},
                                                                       fields=["name"], order_by="termine_le desc", limit=min(cint(limite) or 12, 60))]


@frappe.whitelist(methods=["POST"])
def planifier_maintenant():
    """Bouton du responsable : exécute le cron tout de suite (utile le jour même ou pour tester)."""
    _responsable()
    return planifier_verifications()


# ── Stock cible par entrepôt d'employé ───────────────────────────────────────
#
# « Ce que le véhicule doit contenir » : article → quantité cible, approvisionné depuis le Magasin.
# Le réassort = cible − stock actuel, préparé en un geste dans l'onglet Transfert (demande 01/10/2026).

def stock_cible(entrepot: str) -> dict:
    if not entrepot or not frappe.db.exists("DocType", CIBLE) or not frappe.db.exists(CIBLE, entrepot):
        return {}
    return {r.item_code: flt(r.qte_cible) for r in frappe.get_all("Stock Cible Ligne", filters={"parent": entrepot, "parenttype": CIBLE},
                                                                   fields=["item_code", "qte_cible"])}


def _infos_articles(codes: list[str]) -> dict:
    if not codes:
        return {}
    return {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", codes]},
                                              fields=["name", "item_name", "image", "stock_uom", "custom_emplacement_magasin"])}


@frappe.whitelist()
def get_stock_cible(entrepot, avec_modele=0):
    """Le stock cible de l'entrepôt avec, pour chaque article, le stock actuel ici et au Magasin, et le manque.
    `avec_modele` : sans cible propre, le modèle générique du réglage tient lieu de cible (`modele` = True)."""
    _responsable()
    _verifier_entrepot(entrepot)
    source = (frappe.db.get_value(CIBLE, entrepot, "source") if frappe.db.exists(CIBLE, entrepot) else None) or magasin()
    cible = stock_cible(entrepot)
    modele = False
    if not cible and cint(avec_modele):
        cible, modele = modele_stock_cible(), True
    infos = _infos_articles(list(cible))
    qtes = _quantites(list(cible), [entrepot, source])
    lignes = []
    for code, q in cible.items():
        i = infos.get(code)
        if not i:
            continue
        actuel = qtes.get((code, entrepot), 0.0)
        lignes.append({"item_code": code, "item_name": i.item_name, "image": i.image, "uom": i.stock_uom, "zones": i.custom_emplacement_magasin,
                       "qte_cible": q, "qte": actuel, "qte_source": qtes.get((code, source), 0.0), "manque": flt(max(q - actuel, 0), 6)})
    lignes.sort(key=lambda l: (l["item_name"] or l["item_code"]))
    return {"entrepot": entrepot, "source": source, "lignes": lignes, "modele": modele,
            "a_reassortir": sum(1 for l in lignes if l["manque"] > 0), "unites": flt(sum(l["manque"] for l in lignes), 6)}


def _ecrire_cible(entrepot: str, lignes: dict, source: str | None = None):
    doc = frappe.get_doc(CIBLE, entrepot) if frappe.db.exists(CIBLE, entrepot) else frappe.get_doc({"doctype": CIBLE, "entrepot": entrepot})
    if source:
        doc.source = source
    doc.set("lignes", [])
    for code, q in lignes.items():
        doc.append("lignes", {"item_code": code, "qte_cible": flt(q, 6)})
    doc.flags.ignore_permissions = True
    doc.save()


@frappe.whitelist(methods=["POST"])
def definir_stock_cible(entrepot, lignes, source=None):
    """Remplace le stock cible : lignes = [{item_code, qte_cible}] (qte_cible 0 ou vide = retiré)."""
    _responsable()
    _verifier_entrepot(entrepot)
    if entrepot == magasin():
        frappe.throw(_("Le Magasin est la source du réassort : il n'a pas de stock cible."))
    brut = frappe.parse_json(lignes) if isinstance(lignes, str) else (lignes or [])
    cible = {}
    for l in brut:
        q = flt(l.get("qte_cible"))
        if l.get("item_code") and q > 0:
            cible[l["item_code"]] = q
    refus = {c: m for c, m in _articles_transferables(list(cible)).items() if m}
    if refus:
        frappe.throw("<br>".join(f"{frappe.utils.escape_html(c)} : {m}" for c, m in refus.items()))
    _ecrire_cible(entrepot, cible, source)
    return get_stock_cible(entrepot)


@frappe.whitelist(methods=["POST"])
def ajouter_au_stock_cible(entrepot, items, qte_cible=None):
    """Ajoute des articles au stock cible (sans toucher ceux déjà présents). Sans quantité : la cible du
    seuil global de l'entrepôt, sinon le stock actuel, sinon 1."""
    _responsable()
    _verifier_entrepot(entrepot)
    codes = frappe.parse_json(items) if isinstance(items, str) else (items or [])
    cible = stock_cible(entrepot)
    seuil = seuils().get(entrepot)
    qtes = _quantites(codes, [entrepot])
    ajoutes = 0
    for c in codes:
        if c in cible:
            continue
        q = flt(qte_cible) if qte_cible else (seuil["cible"] if seuil else max(qtes.get((c, entrepot), 0.0), 1))
        cible[c] = q
        ajoutes += 1
    _ecrire_cible(entrepot, cible)
    return {"ajoutes": ajoutes, "total": len(cible)}


# ── Modèle générique de stock cible (réglage) ────────────────────────────────

def modele_stock_cible() -> dict:
    """Le stock cible générique du réglage : {article: quantité}."""
    if not frappe.db.exists("DocType", CONFIG):
        return {}
    return {r.item_code: flt(r.qte_cible) for r in frappe.get_all("Stock Cible Ligne", filters={"parent": CONFIG, "parenttype": CONFIG},
                                                                   fields=["item_code", "qte_cible"]) if flt(r.qte_cible) > 0}


def fusionner_cible(existant: dict, modele: dict, remplacer: bool = False) -> dict:
    """Le stock cible après application du modèle : les articles du modèle sont ajoutés ; ceux déjà présents
    gardent leur quantité, sauf `remplacer`. Les articles hors modèle restent. PURE."""
    out = dict(existant)
    for code, q in modele.items():
        if remplacer or code not in out:
            out[code] = q
    return out


# ── Saisie en bloc d'une liste d'articles (stock cible générique, stock cible d'un véhicule) ──
#
# « Coller une liste » : une ligne par article — code ou désignation, puis la quantité (séparée par une
# tabulation, « ; », « , », « x », « × » ou un espace). Sans quantité : la quantité par défaut du dialogue.

def parser_liste_articles(texte: str, qte_defaut: float = 1.0) -> list[tuple[str, float]]:
    """PURE. « C-10'-CTO 10 », « Cartouche, UDF 10'\t5 », « PF-10' x 3 », « A-C » → [(référence, quantité)]."""
    import re
    out = []
    for brute in (texte or "").splitlines():
        ligne = brute.strip().strip("-•*· ").strip()
        if not ligne:
            continue
        m = re.match(r"^(.*?)(?:\s*[\t;]\s*|\s+[x×X]\s*|\s+)(\d+(?:[.,]\d+)?)\s*$", ligne)
        if m and m.group(1).strip():
            out.append((m.group(1).strip().rstrip(",;"), flt(m.group(2).replace(",", "."), 6)))
        else:
            out.append((ligne.rstrip(",;"), flt(qte_defaut, 6)))
    return out


@frappe.whitelist()
def resoudre_liste_articles(texte, qte_defaut=1):
    """Chaque ligne collée → l'article suivi en stock qu'elle désigne : code exact (casse ignorée), puis désignation
    exacte, puis code-barres. Rend les lignes reconnues, les références inconnues et les articles non suivis."""
    _responsable()
    lignes, inconnus, non_suivis, vus = [], [], [], set()
    for ref, qte in parser_liste_articles(texte, flt(qte_defaut) or 1.0):
        code = (frappe.db.get_value("Item", {"name": ref}, "name")
                or frappe.db.get_value("Item", {"item_name": ref}, "name")
                or frappe.db.get_value("Item Barcode", {"barcode": ref}, "parent"))
        if not code:
            inconnus.append(ref)
            continue
        i = frappe.db.get_value("Item", code, ["name", "item_name", "stock_uom", "is_stock_item", "disabled"], as_dict=True)
        if not i.is_stock_item or i.disabled:
            non_suivis.append(f"{i.name} ({i.item_name})")
            continue
        if i.name in vus:
            continue
        vus.add(i.name)
        lignes.append({"item_code": i.name, "item_name": i.item_name, "uom": i.stock_uom, "qte": qte})
    return {"lignes": lignes, "inconnus": inconnus, "non_suivis": non_suivis}


def articles_non_suivis(codes: list[str]) -> list[str]:
    """Les codes qui ne sont pas des articles actifs suivis en stock — refusés dans un stock cible."""
    if not codes:
        return []
    ok = set(frappe.get_all("Item", filters={"name": ["in", codes], "is_stock_item": 1, "disabled": 0}, pluck="name"))
    return [c for c in codes if c not in ok]


@frappe.whitelist()
def get_modele_stock_cible():
    _responsable()
    m = modele_stock_cible()
    return {"articles": len(m), "unites": flt(sum(m.values()), 6)}


@frappe.whitelist(methods=["POST"])
def appliquer_modele_cible(entrepot, remplacer=0):
    """Applique le modèle générique au stock cible du véhicule (ajout, ou remplacement des quantités)."""
    _responsable()
    _verifier_entrepot(entrepot)
    if entrepot == magasin():
        frappe.throw(_("Le Magasin est la source du réassort : il n'a pas de stock cible."))
    modele = modele_stock_cible()
    if not modele:
        frappe.throw(_("Le stock cible générique est vide : remplissez-le dans Config Stock Entrepot."))
    _ecrire_cible(entrepot, fusionner_cible(stock_cible(entrepot), modele, cint(remplacer)))
    return get_stock_cible(entrepot)
