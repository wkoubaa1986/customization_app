"""Prime « Stock & achats » : le responsable du stock, des achats locaux et d'Aramex (Hedi, 08/12/2026).

Ses décisions du 08/12/2026 (ma proposition acceptée, puis ses précisions) :
- BLOC STOCK, 60 DT par mois (180 par trimestre), payé par tiers — chaque condition tenue sur le trimestre vaut un
  tiers : toutes les zones du Magasin comptées au moins une fois ; perte nette des comptages au plus 1 % de la valeur
  comptée ; au moins 90 % des vérifications de stock des véhicules faites (une vérification ANNULÉE ne compte ni pour
  ni contre : départ du technicien, réglage coupé, comptage déjà fait) ;
- BLOC ACHATS LOCAUX, 40 DT par mois (120 par trimestre), payé par tiers : au plus 3 articles achetés localement en
  rupture en moyenne (Magasin + Hall à zéro alors qu'il en est sorti dans les 90 derniers jours) ; au moins 90 % des
  factures d'achat locales saisies avec leur pièce dans les 2 jours ; aucune hausse de plus de 5 % sur le dernier prix
  local payé sans un commentaire sur la facture ;
- RÉCEPTION D'UN CONTENEUR : 300 DT s'il est compté et rangé dans la semaine (7 jours après l'arrivée) ; 50 % s'il faut
  3 jours de plus ; 20 % s'il en faut 4 de plus ; au-delà, rien. La direction saisit l'arrivée et le jour où tout est
  compté et rangé (Config Prime, onglet « Stock & achats ») ;
- CONSTRUCTION (rapport_prime) : rôle « En renfort » — 3 % du coût d'une machine quand il est en renfort de Sadok sur
  une tâche de sa commande ; Sadok garde ses 5 % ;
- PRIME ANNUELLE sur le MOUVEMENT GÉRÉ : les ventes HT sorties du Hall et celles des commandes Aramex, retours en moins,
  hors main-d'œuvre et livraison ; le barème par tranches est celui que la direction lui affecte (onglet « Ventes… »,
  « Prime annuelle par tranches »), comme pour les vendeurs.
Pas de retenue : au pire, un bloc tombe à zéro.

Le calcul vit ici ; rapport_prime l'appelle pour un employé réglé en mode « Stock & achats ». Les lignes rendues ont la
forme des lignes de main-d'œuvre (« type », « trimestre », « prime », « part » = 0) : la synthèse les additionne à part.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from datetime import timedelta

import frappe
from frappe.utils import cint, flt, getdate, nowdate

MODE = "Stock & achats"
LIGNE_BLOC_STOCK, LIGNE_BLOC_ACHATS, LIGNE_CONTENEUR = "bloc_stock", "bloc_achats", "conteneur"
TYPES = (LIGNE_BLOC_STOCK, LIGNE_BLOC_ACHATS, LIGNE_CONTENEUR)
DOCTYPE_CONTENEUR = "Config Prime Conteneur"
#: Valeurs de départ des réglages (Config Prime, onglet « Stock & achats »), posées une fois par rapport_prime.poser_defauts
DEFAUTS = {
    "date_stock_achats": "2027-01-01",
    "bloc_stock_mois": 60.0, "ecart_inventaire_max": 1.0, "verifications_min": 90.0,
    "bloc_achats_mois": 40.0, "ruptures_max": 3.0, "jours_suivi_rupture": 90,
    "delai_saisie_achat": 2, "saisies_min": 90.0, "hausse_prix_max": 5.0,
    "conteneur_montant": 300.0, "conteneur_jours_100": 7, "conteneur_jours_50": 10, "conteneur_jours_20": 14,
    "mouvement_hall": 1, "mouvement_aramex": 1,
}
PARTS_DELAI = (1.0, 0.5, 0.2)
GROUPE_IMPORT = "Importation"       # groupe de fournisseurs des conteneurs
PAYS_LOCAL = "Tunisia"
#: une tâche de ces types ne fait pas d'un renfort une aide à la construction
TYPES_HORS_CONSTRUCTION = ("Livraison", "Visite", "Congé", "Jour de récupération")
EPS = 1e-6
PRECISION = 3


# --------------------------------------------------------------------------- réglages

def config(cfg) -> dict:
    """Les réglages tels qu'enregistrés. Sans date de départ : ni bloc ni conteneur avant qu'elle soit posée
    (les conteneurs saisis comptent toujours — c'est la direction qui les saisit)."""
    def v(champ):
        x = cfg.get(champ) if cfg else None
        return DEFAUTS[champ] if x is None else x

    conteneurs = []
    for l in (cfg.get("conteneurs") if cfg else None) or []:
        if l.get("employee") and l.get("arrivee"):
            conteneurs.append({"name": l.get("name"), "employee": l.employee, "arrivee": str(l.arrivee),
                               "range_le": str(l.range_le) if l.get("range_le") else None,
                               "montant": flt(l.get("montant")) if l.get("montant") is not None else flt(v("conteneur_montant")),
                               "facture": l.get("facture"), "remarque": l.get("remarque")})
    # Les conteneurs lancés depuis Stock › Vérif. › 🚢 (reception_conteneur) : entrée en magasin et « Terminé » accepté.
    # Saisie manuelle ci-dessus seulement pour un conteneur reçu sans fiche (sinon il compterait deux fois).
    from customization_app.reception_conteneur import pour_la_prime

    conteneurs.extend(pour_la_prime(flt(v("conteneur_montant"))))
    return {"depuis": str(cfg.get("date_stock_achats")) if cfg and cfg.get("date_stock_achats") else None,
            "bloc_stock": flt(v("bloc_stock_mois")), "ecart_max": flt(v("ecart_inventaire_max")) / 100.0,
            "verifications_min": flt(v("verifications_min")) / 100.0,
            "bloc_achats": flt(v("bloc_achats_mois")), "ruptures_max": flt(v("ruptures_max")),
            "jours_suivi": cint(v("jours_suivi_rupture")) or DEFAUTS["jours_suivi_rupture"],
            "delai_saisie": cint(v("delai_saisie_achat")), "saisies_min": flt(v("saisies_min")) / 100.0,
            "hausse_max": flt(v("hausse_prix_max")) / 100.0,
            "conteneur_montant": flt(v("conteneur_montant")),
            "delais_conteneur": (cint(v("conteneur_jours_100")), cint(v("conteneur_jours_50")), cint(v("conteneur_jours_20"))),
            "conteneurs": conteneurs,
            "hall": bool(cint(v("mouvement_hall"))), "aramex": bool(cint(v("mouvement_aramex")))}


def regles(sa: dict) -> dict:
    """Pour l'écran et le PDF : les réglages sans la liste des conteneurs."""
    return {k: (list(v) if isinstance(v, tuple) else v) for k, v in (sa or {}).items() if k != "conteneurs"}


# --------------------------------------------------------------------------- pur

def part_des_conditions(conditions) -> float:
    """PURE. La part d'un bloc : chaque condition tenue en vaut une part égale (3 conditions : un tiers chacune)."""
    conditions = list(conditions or [])
    if not conditions:
        return 0.0
    return sum(1 for c in conditions if c.get("ok")) / len(conditions)


def mois_comptes(debut_trimestre: str, fin_trimestre: str, depuis: str | None) -> int:
    """PURE. Les mois du trimestre payés : les 3, moins ceux d'avant le mois de départ des règles."""
    d, f = getdate(debut_trimestre), getdate(fin_trimestre)
    n = 0
    m = (d.year, d.month)
    while m <= (f.year, f.month):
        if not depuis or "%04d-%02d" % m >= str(depuis)[:7]:
            n += 1
        m = (m[0] + (m[1] // 12), m[1] % 12 + 1)
    return n


def zones_couvertes(zones, inventaires, separateur: str) -> set:
    """PURE. Les zones comptées par ces inventaires clôturés : un inventaire PAR ARTICLES n'en couvre aucune entière,
    un inventaire sans périmètre (tout le Magasin) les couvre toutes, sinon celles de son périmètre."""
    zones = set(zones or [])
    out = set()
    for inv in inventaires or []:
        if (inv.get("articles") or "").strip():
            continue
        perimetre = [z for z in (inv.get("perimetre") or "").split(separateur) if z]
        out |= zones if not perimetre else (zones & set(perimetre))
    return out


def ruptures_par_jour(debut, fin, articles, ouverture: dict, soldes: list, sorties: dict, jours_suivi: int) -> dict:
    """PURE. Les articles en rupture, jour par jour, du `debut` au `fin` compris.
    Un article est en rupture un jour donné quand son stock (tous les entrepôts suivis réunis) est à zéro ou moins
    le soir, alors qu'il en est sorti (vente, chargement d'un véhicule…) dans les `jours_suivi` jours qui finissent ce
    jour-là — un article que personne ne demande n'est pas une rupture.
    `ouverture` : {(article, entrepôt): stock la veille du début} ; `soldes` : [(jour, article, entrepôt, stock après)]
    dans l'ordre des mouvements ; `sorties` : {article: [jours de sortie]}.
    → {"jours", "moyenne", "par_article": {article: jours en rupture}, "derniers": [en rupture le dernier jour]}."""
    debut, fin = getdate(debut), getdate(fin)
    articles = set(articles or [])
    stock = defaultdict(dict)                       # article → {entrepôt: quantité}
    for (article, entrepot), q in (ouverture or {}).items():
        if article in articles:
            stock[article][entrepot] = flt(q)
    par_jour = defaultdict(list)
    for jour, article, entrepot, q in soldes or []:
        if article in articles:
            par_jour[getdate(jour)].append((article, entrepot, flt(q)))
    jours_sortie = {a: sorted(getdate(j) for j in js) for a, js in (sorties or {}).items() if a in articles}
    fenetre = timedelta(days=max(1, cint(jours_suivi)))
    par_article, total, n, derniers = defaultdict(int), 0, 0, []
    jour = debut
    while jour <= fin:
        for article, entrepot, q in par_jour.get(jour, ()):
            stock[article][entrepot] = q            # le dernier mouvement du jour fait le stock du soir
        du_jour = []
        for article in articles:
            js = jours_sortie.get(article)
            if not js:
                continue
            i = bisect_right(js, jour)
            if not i or js[i - 1] <= jour - fenetre:
                continue                            # pas de sortie dans la fenêtre : article non suivi ce jour-là
            if sum(stock[article].values()) <= EPS:
                du_jour.append(article)
        for article in du_jour:
            par_article[article] += 1
        total += len(du_jour)
        n += 1
        derniers = du_jour
        jour += timedelta(days=1)
    return {"jours": n, "moyenne": flt(total / n, 2) if n else 0.0, "par_article": dict(par_article),
            "derniers": sorted(derniers)}


def saisies_a_temps(factures, delai_jours: int) -> list[dict]:
    """PURE. Chaque facture d'achat : saisie à temps si elle a une pièce jointe ET qu'elle est entrée dans ERPNext au plus
    `delai_jours` jours après la date de la facture du fournisseur (sinon sa date comptable).
    `factures` : [{name, bill_date, posting_date, creation, fichiers}] → mêmes lignes + {"jours", "ok"}."""
    out = []
    for f in factures or []:
        ref = f.get("bill_date") or f.get("posting_date")
        jours = max((getdate(f.get("creation")) - getdate(ref)).days, 0) if ref and f.get("creation") else 0
        out.append({**f, "jours": jours, "ok": cint(f.get("fichiers")) > 0 and jours <= cint(delai_jours)})
    return out


def hausses_de_prix(lignes, debut, seuil: float) -> list[dict]:
    """PURE. Les hausses de plus de `seuil` (fraction) sur le dernier prix d'achat LOCAL du même article, pour les achats
    à partir de `debut`. `lignes` : achats locaux dans l'ordre (jour, saisie), [{item_code, item_name, facture, date,
    prix (par unité de stock), commentaires}] — `commentaires` > 0 : la hausse est expliquée sur la facture."""
    dernier, out = {}, []
    for l in lignes or []:
        prix = flt(l.get("prix"))
        ancien = dernier.get(l["item_code"])
        if (str(l["date"]) >= str(debut) and ancien and ancien["facture"] != l["facture"] and flt(ancien["prix"]) > EPS
                and prix > flt(ancien["prix"]) * (1 + flt(seuil)) + EPS):
            out.append({"item_code": l["item_code"], "item_name": l.get("item_name"), "facture": l["facture"],
                        "date": str(l["date"]), "prix": flt(prix, PRECISION), "ancien_prix": flt(ancien["prix"], PRECISION),
                        "ancienne_facture": ancien["facture"], "hausse": flt((prix / flt(ancien["prix"]) - 1) * 100, 1),
                        "explique": cint(l.get("commentaires")) > 0})
        if prix > EPS:
            dernier[l["item_code"]] = l
    return out


def part_selon_delai(jours, delais) -> float:
    """PURE. Part de la prime d'un conteneur selon le nombre de jours entre l'arrivée et « tout compté et rangé » :
    `delais` (jusqu'à … jours 100 %, jusqu'à … 50 %, jusqu'à … 20 %) ; au-delà du dernier : rien."""
    paliers = [(cint(limite), part) for limite, part in zip(delais or (), PARTS_DELAI) if cint(limite) > 0]
    if not paliers:
        return 1.0
    for limite, part in paliers:
        if cint(jours) <= limite:
            return part
    return 0.0


def prime_conteneur(montant, arrivee, range_le, delais, aujourd_hui=None) -> dict | None:
    """PURE. La prime d'une réception de conteneur : {jours, part_delai, prime, termine}. Pas encore rangé : rien de
    payé, et la part qu'il toucherait s'il finissait aujourd'hui (pour l'écran). (`part_delai`, pas `part` : dans les
    lignes de la prime, `part` est la base de main-d'œuvre, ici 0.)"""
    if not arrivee:
        return None
    arrivee = getdate(arrivee)
    if range_le:
        jours = max((getdate(range_le) - arrivee).days, 0)
        part = part_selon_delai(jours, delais)
        return {"jours": jours, "part_delai": part, "prime": flt(flt(montant) * part, PRECISION), "termine": True}
    jours = max((getdate(aujourd_hui or nowdate()) - arrivee).days, 0)
    return {"jours": jours, "part_delai": part_selon_delai(jours, delais), "prime": 0.0, "termine": False}


def machines_en_renfort(machines, aides: dict, employe: str) -> list[dict]:
    """PURE. Les machines construites où `employe` était en renfort : `aides` {commande: employés en renfort}."""
    return [m for m in machines or [] if m.get("commande") and employe in (aides.get(m["commande"]) or ())]


def nombre(v, decimales: int = 0) -> str:
    """PURE. 12345.678 → « 12 345,7 » (1 décimale) — l'écriture des montants dans les phrases."""
    texte = f"{flt(v):,.{decimales}f}".replace(",", " ").replace(".", ",")
    return texte


def pourcent(fraction, decimales: int = 1) -> str:
    """PURE. 0.015 → « 1,5 % »."""
    return f"{flt(flt(fraction) * 100, decimales):g} %".replace(".", ",")


# --------------------------------------------------------------------------- lecture

def _entrepots() -> tuple[str, str | None]:
    from customization_app import stock_entrepots as S

    return S.magasin(), frappe.db.get_single_value(S.CONFIG, "entrepot_hall")


def _zones(debut: str, fin: str) -> dict:
    """Les zones du Magasin comptées par un inventaire clôturé entre `debut` et `fin`."""
    from customization_app import inventaire_magasin as I
    from customization_app import zones_magasin as Z

    zones = {z.name: (z.code or z.name) for z in I.zones_de_l_espace() if not z.est_espace}
    inventaires = frappe.db.sql(f"""
        SELECT name, perimetre, articles FROM `tab{I.INV}`
        WHERE statut = %(t)s AND DATE(termine_le) BETWEEN %(d)s AND %(f)s
    """, {"t": I.TERMINE, "d": debut, "f": fin}, as_dict=True)
    faites = zones_couvertes(zones, inventaires, Z.SEPARATEUR)
    manquantes = sorted(zones[z] for z in set(zones) - faites)
    return {"total": len(zones), "comptees": len(faites), "manquantes": manquantes, "inventaires": len(inventaires)}


def _comptages(debut: str, fin: str) -> dict:
    """Valeur comptée et écarts (prix de revient) des inventaires du Magasin clôturés sur la période."""
    from customization_app import inventaire_magasin as I

    r = frappe.db.sql(f"""
        SELECT COUNT(DISTINCT v.name) AS inventaires,
               SUM(IF(l.compte, l.qte_comptee * l.taux, 0)) AS valeur,
               SUM(l.valeur_ecart) AS net,
               SUM(IF(l.valeur_ecart < 0, -l.valeur_ecart, 0)) AS manque,
               SUM(IF(l.valeur_ecart > 0, l.valeur_ecart, 0)) AS surplus
        FROM `tab{I.INV}` v JOIN `tab{I.INV} Ligne` l ON l.parent = v.name
        WHERE v.statut = %(t)s AND DATE(v.termine_le) BETWEEN %(d)s AND %(f)s
    """, {"t": I.TERMINE, "d": debut, "f": fin}, as_dict=True)[0]
    return {k: flt(r.get(k), PRECISION) for k in ("valeur", "net", "manque", "surplus")} | {"inventaires": cint(r.inventaires)}


def _verifications(employee: str, debut: str, fin: str) -> dict:
    """Les vérifications de stock des véhicules dont il est le responsable, prévues sur la période — les annulées à part."""
    rows = frappe.db.sql("""
        SELECT name, date, statut, employe FROM `tabVerification Stock`
        WHERE responsable = %(e)s AND date BETWEEN %(d)s AND %(f)s
        ORDER BY date
    """, {"e": employee, "d": debut, "f": fin}, as_dict=True)
    comptees = [r for r in rows if r.statut != "Annulée"]
    return {"prevues": len(comptees), "faites": len([r for r in comptees if r.statut == "Terminée"]),
            "annulees": len(rows) - len(comptees),
            "non_faites": [{"name": r.name, "date": str(r.date), "statut": r.statut} for r in comptees if r.statut != "Terminée"]}


def _condition_fournisseur_local(alias: str = "s") -> str:
    return (f"COALESCE({alias}.supplier_group, '') != %(import)s "
            f"AND COALESCE({alias}.country, '') IN ('', %(pays)s)")


def _articles_locaux(fin: str) -> dict[str, str]:
    """{article: nom} des articles suivis en stock dont le DERNIER achat (avant `fin`) vient d'un fournisseur local."""
    rows = frappe.db.sql("""
        SELECT i.item_code, it.item_name, s.supplier_group, s.country
        FROM `tabPurchase Invoice Item` i
        JOIN `tabPurchase Invoice` p ON p.name = i.parent
        JOIN `tabItem` it ON it.name = i.item_code
        LEFT JOIN `tabSupplier` s ON s.name = p.supplier
        WHERE p.docstatus = 1 AND p.is_return = 0 AND p.posting_date <= %(f)s
          AND it.is_stock_item = 1 AND it.disabled = 0
        ORDER BY p.posting_date, p.creation
    """, {"f": fin}, as_dict=True)
    dernier = {}
    for r in rows:
        dernier[r.item_code] = r
    return {a: r.item_name for a, r in dernier.items()
            if (r.supplier_group or "") != GROUPE_IMPORT and (r.country or "") in ("", PAYS_LOCAL)}


def _ruptures(debut: str, fin: str, jours_suivi: int) -> dict:
    """Les articles achetés localement en rupture au Magasin et au Hall réunis, jour par jour (voir `ruptures_par_jour`)."""
    articles = _articles_locaux(fin)
    entrepots = tuple(e for e in _entrepots() if e)
    if not articles or not entrepots:
        return {"jours": 0, "moyenne": 0.0, "par_article": {}, "derniers": [], "noms": {}, "articles": 0}
    p = {"a": tuple(articles), "w": entrepots, "d": debut, "f": fin,
         "d0": str(getdate(debut) - timedelta(days=max(1, cint(jours_suivi))))}
    # Le stock d'un entrepôt se lit dans « stock après » du dernier mouvement (les anciennes réconciliations n'ont pas de
    # quantité de mouvement) — vérifié le 08/12/2026 : égal au stock réel pour les 1 102 articles du Magasin et du Hall.
    ouverture = {(r.item_code, r.warehouse): flt(r.qty_after_transaction) for r in frappe.db.sql("""
        SELECT item_code, warehouse, qty_after_transaction FROM (
            SELECT item_code, warehouse, qty_after_transaction,
                   ROW_NUMBER() OVER (PARTITION BY item_code, warehouse
                                      ORDER BY posting_date DESC, posting_time DESC, creation DESC) AS rang
            FROM `tabStock Ledger Entry`
            WHERE is_cancelled = 0 AND item_code IN %(a)s AND warehouse IN %(w)s AND posting_date < %(d)s
        ) x WHERE rang = 1
    """, p, as_dict=True)}
    soldes = [(r.posting_date, r.item_code, r.warehouse, r.qty_after_transaction) for r in frappe.db.sql("""
        SELECT posting_date, item_code, warehouse, qty_after_transaction FROM `tabStock Ledger Entry`
        WHERE is_cancelled = 0 AND item_code IN %(a)s AND warehouse IN %(w)s AND posting_date BETWEEN %(d)s AND %(f)s
        ORDER BY posting_date, posting_time, creation
    """, p, as_dict=True)]
    # Une sortie : une pièce (hors réconciliation) qui fait baisser le stock des entrepôts réunis — un transfert entre le
    # Magasin et le Hall ne change rien, un chargement de véhicule ou une vente, si.
    sorties = defaultdict(list)
    for r in frappe.db.sql("""
        SELECT item_code, posting_date, voucher_no, SUM(actual_qty) AS q FROM `tabStock Ledger Entry`
        WHERE is_cancelled = 0 AND item_code IN %(a)s AND warehouse IN %(w)s AND posting_date BETWEEN %(d0)s AND %(f)s
          AND voucher_type != 'Stock Reconciliation'
        GROUP BY item_code, posting_date, voucher_no HAVING q < 0
    """, p, as_dict=True):
        sorties[r.item_code].append(r.posting_date)
    out = ruptures_par_jour(debut, fin, set(articles), ouverture, soldes, sorties, jours_suivi)
    out["noms"] = {a: articles.get(a) for a in out["par_article"]}
    out["articles"] = len(articles)
    return out


def _factures_locales(debut: str, fin: str) -> list[dict]:
    """Les factures d'achat locales de la période (hors avoirs), avec leurs pièces jointes."""
    return frappe.db.sql(f"""
        SELECT p.name, p.supplier, p.posting_date, p.bill_date, p.bill_no, p.creation, p.owner, p.base_grand_total AS montant,
               (SELECT COUNT(*) FROM `tabFile` f
                WHERE f.attached_to_doctype = 'Purchase Invoice' AND f.attached_to_name = p.name) AS fichiers
        FROM `tabPurchase Invoice` p LEFT JOIN `tabSupplier` s ON s.name = p.supplier
        WHERE p.docstatus = 1 AND p.is_return = 0 AND p.posting_date BETWEEN %(d)s AND %(f)s
          AND {_condition_fournisseur_local()}
        ORDER BY p.posting_date, p.creation
    """, {"d": debut, "f": fin, "import": GROUPE_IMPORT, "pays": PAYS_LOCAL}, as_dict=True)


def _hausses(debut: str, fin: str, seuil: float) -> list[dict]:
    """Les hausses de prix des achats locaux de la période sur le dernier prix local (voir `hausses_de_prix`)."""
    p = {"d": debut, "f": fin, "import": GROUPE_IMPORT, "pays": PAYS_LOCAL}
    articles = frappe.db.sql_list(f"""
        SELECT DISTINCT i.item_code FROM `tabPurchase Invoice Item` i
        JOIN `tabPurchase Invoice` p ON p.name = i.parent LEFT JOIN `tabSupplier` s ON s.name = p.supplier
        WHERE p.docstatus = 1 AND p.is_return = 0 AND p.posting_date BETWEEN %(d)s AND %(f)s
          AND i.item_code IS NOT NULL AND {_condition_fournisseur_local()}
    """, p)
    if not articles:
        return []
    lignes = frappe.db.sql(f"""
        SELECT i.item_code, i.item_name, p.name AS facture, p.posting_date AS date,
               i.base_net_amount / NULLIF(i.stock_qty, 0) AS prix,
               (SELECT COUNT(*) FROM `tabComment` c WHERE c.reference_doctype = 'Purchase Invoice'
                  AND c.reference_name = p.name AND c.comment_type = 'Comment') AS commentaires
        FROM `tabPurchase Invoice Item` i
        JOIN `tabPurchase Invoice` p ON p.name = i.parent LEFT JOIN `tabSupplier` s ON s.name = p.supplier
        WHERE p.docstatus = 1 AND p.is_return = 0 AND p.posting_date <= %(f)s AND i.item_code IN %(a)s
          AND {_condition_fournisseur_local()}
        ORDER BY p.posting_date, p.creation, i.idx
    """, {**p, "a": tuple(articles)}, as_dict=True)
    return hausses_de_prix(lignes, debut, seuil)


def mouvement_gere(debut: str, fin: str, sa: dict | None = None) -> dict:
    """Le mouvement de vente qu'il gère, HT, retours en moins, hors main-d'œuvre et livraison : les ventes sorties du
    Hall, et celles des commandes Aramex (termes « Livraison Aramex » ou bordereau, comme aramex_stock) sorties
    d'ailleurs — une ligne n'est comptée qu'une fois. Mois par mois."""
    from customization_app import rapport_prime as R
    from customization_app.aramex_stock import TERMES_ARAMEX

    sa = sa or {"hall": True, "aramex": True}
    _magasin, hall = _entrepots()
    rows = frappe.db.sql("""
        SELECT DATE_FORMAT(dn.posting_date, '%%Y-%%m') AS mois,
               (i.warehouse = %(hall)s) AS au_hall,
               (COALESCE(so.payment_terms_template, '') = %(termes)s OR COALESCE(so.custom_bordereau_aramex, '') != '') AS aramex,
               SUM(i.base_net_amount) AS ht, COUNT(DISTINCT dn.name) AS bl
        FROM `tabDelivery Note Item` i
        JOIN `tabDelivery Note` dn ON dn.name = i.parent
        LEFT JOIN `tabSales Order` so ON so.name = i.against_sales_order
        WHERE dn.docstatus = 1 AND dn.posting_date BETWEEN %(d)s AND %(f)s
          AND COALESCE(i.item_group, '') NOT IN %(grp)s AND COALESCE(i.item_code, '') NOT IN %(codes)s
          AND (i.warehouse = %(hall)s OR COALESCE(so.payment_terms_template, '') = %(termes)s
               OR COALESCE(so.custom_bordereau_aramex, '') != '')
        GROUP BY mois, au_hall, aramex
    """, {"d": debut, "f": fin, "hall": hall or "", "termes": TERMES_ARAMEX,
          "grp": R.GROUPES_NON_ELIGIBLES, "codes": R.CODES_NON_ELIGIBLES}, as_dict=True)
    par_mois = defaultdict(lambda: {"hall": 0.0, "aramex": 0.0, "bl_hall": 0, "bl_aramex": 0})
    for r in rows:
        cote = "hall" if cint(r.au_hall) and sa.get("hall") else "aramex" if cint(r.aramex) and sa.get("aramex") else None
        if not cote:
            continue
        par_mois[r.mois][cote] += flt(r.ht)
        par_mois[r.mois]["bl_" + cote] += cint(r.bl)
    mois = [{"mois": m, "hall": flt(v["hall"], PRECISION), "aramex": flt(v["aramex"], PRECISION),
             "total": flt(v["hall"] + v["aramex"], PRECISION), "bl_hall": v["bl_hall"], "bl_aramex": v["bl_aramex"]}
            for m, v in sorted(par_mois.items())]
    tot = {k: flt(sum(m[k] for m in mois), PRECISION) for k in ("hall", "aramex", "total")}
    return {**tot, "bl_hall": sum(m["bl_hall"] for m in mois), "bl_aramex": sum(m["bl_aramex"] for m in mois),
            "mois": mois, "debut": str(debut), "fin": str(fin), "regles": {"hall": bool(sa.get("hall")), "aramex": bool(sa.get("aramex"))}}


def renforts_par_commande(commandes, chefs) -> dict[str, set]:
    """{commande: employés en renfort d'un des `chefs` (ceux payés sur la construction) sur une tâche non annulée
    rattachée à la commande} — une livraison, une visite ou une absence n'en font pas une aide à la construction."""
    from customization_app import renfort as RF

    commandes, chefs = [c for c in set(commandes or []) if c], [c for c in set(chefs or []) if c]
    if not commandes or not chefs or not RF.actif():
        return {}
    out = defaultdict(set)
    for r in frappe.db.sql(f"""
        SELECT t.commande_client AS commande, r.employe
        FROM `tab{RF.DOCTYPE_TACHE}` t
        JOIN `tab{RF.ENFANT}` r ON r.parent = t.name AND r.parenttype = %(dt)s AND r.parentfield = %(champ)s
        WHERE t.commande_client IN %(c)s AND t.custom_choix_du_staff IN %(chefs)s AND t.status != 'Cancelled'
          AND COALESCE(t.custom_type_dintervention, '') NOT IN %(hors)s
    """, {"dt": RF.DOCTYPE_TACHE, "champ": RF.CHAMP, "c": tuple(commandes), "chefs": tuple(chefs),
          "hors": TYPES_HORS_CONSTRUCTION}, as_dict=True):
        out[r.commande].add(r.employe)
    return dict(out)


# --------------------------------------------------------------------------- les conditions d'un trimestre

def conditions_stock(employee: str, debut: str, fin: str, sa: dict) -> list[dict]:
    z = _zones(debut, fin)
    c = _comptages(debut, fin)
    v = _verifications(employee, debut, fin)
    perte = max(0.0, -c["net"])
    ratio = perte / c["valeur"] if c["valeur"] > EPS else None
    taux_v = v["faites"] / v["prevues"] if v["prevues"] else None
    return [
        {"cle": "zones", "libelle": "Toutes les zones du Magasin comptées",
         "ok": z["total"] > 0 and z["comptees"] >= z["total"],
         "mesure": f"{z['comptees']} / {z['total']} zones" + (f" — manquent : {', '.join(z['manquantes'][:12])}"
                                                                + (" …" if len(z["manquantes"]) > 12 else "") if z["manquantes"] else ""),
         "detail": z},
        {"cle": "ecart", "libelle": f"Perte nette des comptages ≤ {pourcent(sa['ecart_max'])} de la valeur comptée",
         "ok": ratio is not None and ratio <= sa["ecart_max"] + EPS,
         "mesure": "rien compté" if ratio is None else
                   f"perte nette {nombre(perte)} DT sur {nombre(c['valeur'])} DT comptés = {pourcent(ratio, 2)}"
                   f" (en plus {nombre(c['surplus'])}, en moins {nombre(c['manque'])})",
         "detail": c},
        {"cle": "verifications", "libelle": f"Vérifications des véhicules faites ≥ {pourcent(sa['verifications_min'], 0)}",
         "ok": taux_v is None or taux_v >= sa["verifications_min"] - EPS,
         "mesure": "aucune prévue" if taux_v is None else
                   f"{v['faites']} / {v['prevues']} faites ({pourcent(taux_v, 0)})"
                   + (f" · {v['annulees']} annulée{'s' if v['annulees'] > 1 else ''}, non comptée{'s' if v['annulees'] > 1 else ''}" if v["annulees"] else ""),
         "detail": v},
    ]


def conditions_achats(debut: str, fin: str, sa: dict) -> list[dict]:
    r = _ruptures(debut, fin, sa["jours_suivi"])
    f = saisies_a_temps(_factures_locales(debut, fin), sa["delai_saisie"])
    h = _hausses(debut, fin, sa["hausse_max"])
    en_retard = [x for x in f if not x["ok"]]
    taux_f = (len(f) - len(en_retard)) / len(f) if f else None
    sans_mot = [x for x in h if not x["explique"]]
    pires = sorted(r["par_article"].items(), key=lambda x: -x[1])[:10]
    return [
        {"cle": "ruptures", "libelle": f"Articles achetés localement en rupture ≤ {nombre(sa['ruptures_max'], 1).rstrip('0').rstrip(',')} en moyenne",
         "ok": r["moyenne"] <= sa["ruptures_max"] + EPS,
         "mesure": f"{nombre(r['moyenne'], 1)} en moyenne sur {r['jours']} jour{'s' if r['jours'] > 1 else ''}"
                   f" · {len(r['derniers'])} le dernier jour",
         "detail": {"moyenne": r["moyenne"], "jours": r["jours"], "derniers": r["derniers"][:30],
                    "pires": [{"item_code": a, "item_name": r["noms"].get(a), "jours": j} for a, j in pires],
                    "articles": r.get("articles")}},
        {"cle": "saisies", "libelle": f"Factures locales saisies avec leur pièce sous {sa['delai_saisie']} jour{'s' if sa['delai_saisie'] > 1 else ''} ≥ {pourcent(sa['saisies_min'], 0)}",
         "ok": taux_f is None or taux_f >= sa["saisies_min"] - EPS,
         "mesure": "aucune facture" if taux_f is None else f"{len(f) - len(en_retard)} / {len(f)} à temps ({pourcent(taux_f, 0)})",
         "detail": {"factures": len(f), "en_retard": [{"name": x["name"], "supplier": x["supplier"], "jours": x["jours"],
                                                       "fichiers": cint(x["fichiers"])} for x in en_retard]}},
        {"cle": "prix", "libelle": f"Aucune hausse de plus de {pourcent(sa['hausse_max'], 0)} sans commentaire sur la facture",
         "ok": not sans_mot,
         "mesure": "aucune hausse" if not h else
                   f"{len(sans_mot)} hausse{'s' if len(sans_mot) > 1 else ''} sans commentaire sur {len(h)}",
         "detail": {"hausses": h}},
    ]


def lignes(emp, annee: int, debut: str, fin: str, sa: dict, aujourd_hui=None) -> list[dict]:
    """Les lignes de la prime « Stock & achats » d'un employé pour l'année : par trimestre écoulé ou en cours depuis la
    date de départ, un bloc stock et un bloc achats (avec leurs conditions) ; puis ses conteneurs rangés dans l'année,
    et ceux pas encore rangés (à zéro). Forme des lignes de main-d'œuvre : `part` 0, `client` None."""
    from customization_app.rapport_prime import TRIMESTRES, bornes_trimestre, trimestre_de

    aujourd_hui = getdate(aujourd_hui or nowdate())
    depuis, out = sa.get("depuis"), []
    for q in TRIMESTRES if depuis else ():
        d_q, f_q = bornes_trimestre(annee, q)
        if f_q < depuis or getdate(d_q) > aujourd_hui or d_q > str(fin):
            continue
        debut_m, fin_m = max(d_q, str(depuis)), min(f_q, str(aujourd_hui))
        mois = mois_comptes(d_q, f_q, depuis)
        en_cours = str(aujourd_hui) < f_q
        for typ, mensuel, conditions in (
                (LIGNE_BLOC_STOCK, sa["bloc_stock"], conditions_stock(emp.name, debut_m, fin_m, sa)),
                (LIGNE_BLOC_ACHATS, sa["bloc_achats"], conditions_achats(debut_m, fin_m, sa))):
            plein = flt(mensuel * mois, PRECISION)
            part = part_des_conditions(conditions)
            out.append({"type": typ, "trimestre": q, "debut": debut_m, "fin": fin_m, "date_tache": fin_m,
                        "plein": plein, "part_bloc": part, "prime": flt(plein * part, PRECISION), "mois_payes": mois,
                        "conditions": conditions, "en_cours": en_cours, "part": 0.0, "client": None})
    for c in sa.get("conteneurs") or []:
        if c["employee"] != emp.name:
            continue
        p = prime_conteneur(c["montant"], c["arrivee"], c["range_le"], sa["delais_conteneur"], aujourd_hui)
        if not p:
            continue
        if c.get("a_valider"):
            # Terminé mais pas encore validé par la direction : le délai est connu, rien n'est payé.
            p = {**p, "prime": 0.0, "termine": False, "a_valider": True}
        jour = getdate(c["range_le"]) if c["range_le"] and not c.get("a_valider") else None
        if jour and jour.year != cint(annee):
            continue
        if not jour and (getdate(c["arrivee"]).year > cint(annee) or aujourd_hui.year != cint(annee)):
            continue
        out.append({"type": LIGNE_CONTENEUR, "trimestre": trimestre_de(jour) if jour else None,
                    "date_tache": str(jour or c["arrivee"]), "arrivee": c["arrivee"], "range_le": c["range_le"],
                    "montant": c["montant"], "facture": c.get("facture"), "remarque": c.get("remarque"),
                    "delais": list(sa["delais_conteneur"]), **p, "part": 0.0, "client": None})
    return out
