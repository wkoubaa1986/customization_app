"""Marge minimale de vente (demande du 27/10/2026).

Une commande client ne vend jamais un article sous une marge plancher, réglable (15 % par défaut, réglage
« Config Marge Minimale »). À chaque enregistrement, pour chaque ligne : on prend le prix tel que la liste de
prix ET sa règle de prix l'ont posé (ERPNext vient de le recalculer dans `validate`), on le compare au coût de
l'article. Une remise insuffisante revient au meilleur palier atteint qui assure la marge exacte, sinon
au tarif sans remise. Seuls une base insuffisante et un prix manuel relèvent du plancher arrondi.
La ligne garde son prix d'origine et le motif de la correction.

Pourquoi dans `validate` et pas avant : ERPNext ré-applique la règle de prix (remise) à chaque validation
(`set_missing_item_details`), puis recalcule `rate` à partir de la remise. Relever le prix avant serait
écrasé ; le hook `validate` de l'app passe APRÈS le validate du contrôleur, on corrige donc le résultat final
puis on refait les totaux (`calculate_taxes_and_totals`).

Les prix de vente sont TTC (TVA incluse dans le prix, `included_in_print_rate`) ; les coûts sont HT. La marge
se mesure sur le prix hors taxe avant ristourne, avec la TVA de l'article (7 %, 19 %…).
Le coût d'un ensemble (Product Bundle) est la somme des coûts de ses
composants (`packed_items`).

EN TEMPS RÉEL AUSSI : le formulaire (public/js/sales_order_marge.js) appelle `plancher_ligne` dès qu'un article,
une quantité, un prix ou une remise change, et relève le prix sous les yeux de l'utilisateur ; le hook `validate`
reste le filet de sécurité (API, import, script). Même calcul des deux côtés. Le prix relevé est arrondi vers le
haut au pas réglé (0,5 DT par défaut : 25,99 → 26,00).

DOCUMENT EXONÉRÉ DE TVA (modèle « Vente Exoneration d'impot » : aucune taxe incluse dans le prix) : le prix de
liste est TTC, le document est HT. Sans rien faire, ERPNext prend le prix TTC pour un prix HT et le client est
surfacturé ; les commandes exonérées portaient des prix HT tapés à la main, incohérents (S-S25 : 22,4 ou 28 pour
35 TTC = 29,41 HT). Ici le prix de liste de la ligne devient TTC ÷ (1 + TVA de l'article), sur commande et devis,
en temps réel et à l'enregistrement (`convertir_prix_ht`). Le plancher de marge est alors HT (facteur TVA = 1).

LA RISTOURNE NE COMPTE PAS (règle fixée par l'utilisateur le 18/11/2026 : « la ristourne s'applique comme réduction
sur les prix après avoir assuré la marge ») : la marge plancher se vérifie sur les PRIX des lignes, TVA déduite,
sans regarder la remise supplémentaire de la commande. La ristourne vient ensuite en réduction, même si le client
finit sous le plancher — c'est un avantage qu'il a gagné. Jusque-là le calcul passait par le prix net de la ligne,
qui porte la remise répartie par ERPNext : une ristourne faisait relever les prix (12,000 -> 13,500 pour 20
filtres), le client dépensait son quota sans presque rien y gagner, et le résultat dépendait de l'ordre de saisie.
Le même calcul (`analyser`) sert au hook et au formulaire (`planchers_commande`) : ce qu'on voit à l'écran est ce
qui sera enregistré.

LE PRIX POSÉ EST RETENU (`custom_prix_plancher_pose`) : c'est ce qui dit si une ligne relevée l'est toujours par
nous (son prix est celui qu'on a posé) ou si quelqu'un a retapé un prix. Une ligne relevée par nous repart de son
prix d'origine à chaque calcul : elle suit donc le plancher dans les deux sens (le coût baisse, le prix d'origine
revient). Un prix retapé devient le nouveau prix d'origine.

MAJORATION CARTE (customization_app.majoration_carte) : elle passe APRÈS la marge et augmente les prix d'un même
coefficient. La marge raisonne donc sur le prix HORS majoration (`prix_hors_carte`) ; quand elle relève un prix,
elle pose le prix hors carte et la majoration se refait par-dessus.

Jamais relevés : lignes gratuites, lignes à 0 DT (échange, garantie — option), articles sans coût connu
(services, main d'œuvre), groupes d'articles exclus par le réglage, commandes du site web (option : le client
a déjà payé le prix affiché en ligne).
"""
from __future__ import annotations

import json
import math
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt

from customization_app import tarifs_affichage as tarifs

CONFIG = "Config Marge Minimale"
CHAMP_FLAG = "custom_marge_corrigee"
CHAMP_AVANT = "custom_prix_avant_marge"
CHAMP_POSE = "custom_prix_plancher_pose"
CHAMP_MOTIF = "custom_motif_marge"
BASE_PRIX = "Prix de vente HT"
BASE_COUT = "Coût d'achat"
SOURCE_VALO = "Valorisation du stock"
SOURCE_ACHAT = "Dernier prix d'achat"
#: Valeur totale ÷ quantité totale, TOUS entrepôts confondus (décision utilisateur 30/10/2026) : le
#: plancher ne dépend plus de l'entrepôt de la ligne — une réception mal valorisée dans un seul
#: stock (Acc001-B à 5,416 au Hall contre 0,097 ailleurs) ne déclenche plus la marge minimale
#: différemment d'un stock à l'autre.
SOURCE_MOYENNE = "Valorisation moyenne (tous entrepôts)"
TOLERANCE = 0.0005
ARRONDI_DEFAUT = 0.5


def reglage() -> dict:
    """Le réglage, avec des valeurs sûres si le document n'a jamais été enregistré."""
    try:
        c = frappe.get_cached_doc(CONFIG)
    except Exception:
        return {"actif": 0}
    return {"actif": int(c.get("actif") or 0), "taux": flt(c.get("taux") or 0),
            "arrondi": flt(c.get("arrondi")) if c.get("arrondi") is not None else ARRONDI_DEFAUT,
            "base": c.get("base") or BASE_PRIX, "source_cout": c.get("source_cout") or SOURCE_VALO,
            "ignorer_web": int(c.get("ignorer_web") if c.get("ignorer_web") is not None else 1),
            "ignorer_prix_zero": int(c.get("ignorer_prix_zero") if c.get("ignorer_prix_zero") is not None else 1),
            "prix_ht_exonere": int(c.get("prix_ht_exonere") if c.get("prix_ht_exonere") is not None else 1),
            "groupes_exclus": {r.item_group for r in (c.get("groupes_exclus") or []) if r.item_group}}


# ----------------------------------------------------------------- calcul (fonctions pures)

def plancher_ht(cout: float, taux: float, base: str = BASE_PRIX) -> float:
    """Le prix HT minimal pour la marge `taux` (%) sur un coût `cout`.
    Sur le prix de vente : prix = coût / (1 − taux) ; sur le coût : prix = coût × (1 + taux)."""
    cout, t = flt(cout), flt(taux) / 100.0
    if cout <= 0:
        return 0.0
    if base == BASE_COUT:
        return cout * (1 + t)
    if t >= 1:
        raise ValueError("taux de marge sur le prix de vente >= 100 %")
    return cout / (1 - t)


def marge(prix_ht: float, cout: float, base: str = BASE_PRIX) -> float | None:
    """La marge (%) d'un prix HT sur un coût, selon la base ; None si incalculable."""
    prix_ht, cout = flt(prix_ht), flt(cout)
    if cout <= 0 or prix_ht <= 0:
        return None
    if base == BASE_COUT:
        return (prix_ht - cout) / cout * 100
    return (prix_ht - cout) / prix_ht * 100


def arrondir_sup(v: float, pas: float = 0.0, decimales: int = 3) -> float:
    """Arrondi vers le haut : au pas donné (0,5 → 25,99 devient 26,00), sinon au millime. Le prix relevé ne
    redescend jamais sous le plancher."""
    pas = flt(pas)
    if pas > 0:
        multiple = math.ceil(flt(v) / pas - 1e-9)
        # Un pas exprimable en millimes donne un multiple exact, sans lecture des réglages Frappe.
        if pas == round(pas, decimales):
            return multiple * round(pas * 10 ** decimales) / 10 ** decimales
        return flt(multiple * pas, decimales)
    f = 10 ** decimales
    return math.ceil(flt(v) * f - 1e-9) / f


def facteur_tva(item_tax_rate, taxes) -> float:
    """TTC / HT d'une ligne, comme ERPNext le calcule : les taxes « incluses dans le prix » sur le net, au taux
    du modèle de taxes de l'article (`item_tax_rate`, JSON) sinon celui de la ligne de taxes. Fonction pure."""
    try:
        carte = json.loads(item_tax_rate) if isinstance(item_tax_rate, str) else (item_tax_rate or {})
    except ValueError:
        carte = {}
    total = 0.0
    for t in taxes or []:
        t = t if isinstance(t, dict) else t.as_dict()
        if not t.get("included_in_print_rate") or t.get("charge_type") not in ("On Net Total", None):
            continue
        total += flt(carte.get(t.get("account_head"), t.get("rate")))
    return 1 + total / 100.0


def est_exonere(taxes) -> bool:
    """Le document a des taxes mais aucune n'est incluse dans le prix : document HT (exonération)."""
    lignes = [t if isinstance(t, dict) else t.as_dict() for t in taxes or []]
    return bool(lignes) and not any(t.get("included_in_print_rate") for t in lignes)


def taux_tva_article(item_code: str, item_tax_rate=None) -> float | None:
    """La TVA (%) de l'article : d'abord `item_tax_rate` de la ligne (JSON posé par ERPNext), sinon le modèle de
    taxes de la fiche article. None si inconnue."""
    try:
        carte = json.loads(item_tax_rate) if isinstance(item_tax_rate, str) else (item_tax_rate or {})
    except ValueError:
        carte = {}
    if carte:
        return flt(sum(flt(v) for v in carte.values()))
    modele = frappe.db.get_value("Item Tax", {"parent": item_code, "parenttype": "Item"}, "item_tax_template", order_by="idx")
    if not modele:
        return None
    return flt(sum(flt(d.tax_rate) for d in frappe.get_cached_doc("Item Tax Template", modele).taxes))


def prix_liste(item_code: str, price_list: str, uom: str | None = None) -> float | None:
    """Le prix de la liste pour l'article (unité de la ligne d'abord, sinon sans unité / unité de stock)."""
    if not item_code or not price_list:
        return None
    prix = frappe.get_all("Item Price", filters={"item_code": item_code, "price_list": price_list, "selling": 1},
                          fields=["price_list_rate", "uom"], order_by="valid_from desc, modified desc")
    if not prix:
        return None
    pour_uom = [p for p in prix if uom and p.uom == uom]
    sans = [p for p in prix if not p.uom or p.uom == frappe.get_cached_value("Item", item_code, "stock_uom")]
    choix = (pour_uom or sans or prix)[0]
    return flt(choix.price_list_rate)


def prix_liste_ht(item_code: str, price_list: str, uom: str | None, item_tax_rate=None, decimales: int = 3) -> float | None:
    """Prix de liste TTC ramené en HT avec la TVA de l'article. None si prix ou TVA inconnus."""
    ttc, tva = prix_liste(item_code, price_list, uom), taux_tva_article(item_code, item_tax_rate)
    if ttc is None or tva is None:
        return None
    return flt(ttc / (1 + tva / 100.0), decimales)


def plancher_ttc(cout: float, facteur: float, r: dict, decimales: int = 3) -> float:
    """Le prix TTC minimal d'une ligne : plancher HT × facteur TVA, arrondi vers le haut au pas réglé."""
    return arrondir_sup(plancher_ht(cout, r["taux"], r["base"]) * flt(facteur or 1), r.get("arrondi", 0), decimales)


def plancher_exonere(cout: float, tva_article: float | None, r: dict, decimales: int = 3) -> float:
    """Document exonéré (prix HT) : l'arrondi se fait sur le prix TTC qu'aurait la ligne avec la TVA de l'article,
    puis on redescend en HT — le même client paie la même base, exonéré ou non (demande du 28/10/2026).
    UDF : plancher HT 3,695 × 1,19 = 4,397 → 4,500 → HT 3,782."""
    f = 1 + flt(tva_article or 0) / 100.0
    return flt(plancher_ttc(cout, f, r, decimales) / f, decimales)


def prix_cibles(lignes: list, pas: float = 0.0, decimales: int = 3) -> list:
    """Le prix TTC que chaque ligne doit porter pour garder sa marge plancher. PURE.

    `lignes` : [{base (prix TTC d'origine), qty, plancher_ht (prix HT minimal par unité ; 0 = ligne jamais
    relevée), tva (1,19…)}]. Le plancher TTC est le plancher HT × TVA, arrondi vers le haut au pas ; la ligne
    garde son prix d'origine s'il est au-dessus. La remise supplémentaire de la commande (ristourne) n'entre PAS
    dans le calcul : elle se déduit après, une fois la marge assurée sur les prix."""
    millime = 10 ** -decimales
    out = []
    for l in lignes:
        base, ph, tva = float(l.get("base") or 0), float(l.get("plancher_ht") or 0), float(l.get("tva") or 1) or 1.0
        if ph <= 0:
            out.append(base)
            continue
        besoin = arrondir_sup(ph * tva, pas, decimales)
        # ERPNext arrondit le prix net HT au millime : sur un article à quelques centaines de millimes, cet
        # arrondi peut suffire à passer sous le plancher. On monte d'un millime tant que c'est le cas.
        for _ in range(5):
            if round(besoin / tva, decimales) + 1e-9 >= ph:
                break
            besoin = round(besoin + millime, decimales)
        out.append(max(base, besoin))
    return out


# ----------------------------------------------------------------- coûts

def moyenne_ponderee(bins) -> float:
    """Valorisation moyenne d'un article sur tous ses entrepôts : Σ valeur ÷ Σ quantité des stocks
    positifs. 0 si rien en stock. Fonction pure. `bins` : [{actual_qty, stock_value}]."""
    qte = sum(flt(b.get("actual_qty")) for b in bins or [] if flt(b.get("actual_qty")) > 0)
    valeur = sum(flt(b.get("stock_value")) for b in bins or [] if flt(b.get("actual_qty")) > 0)
    return round(valeur / qte, 6) if qte > 0 else 0.0


def _cout_article(item_code: str, warehouse: str | None, source: str) -> float:
    """Coût unitaire HT : valorisation du Bin de l'entrepôt de la ligne (ou la moyenne de tous les
    entrepôts si la source réglée est la moyenne), sinon celle de l'article, sinon le dernier prix
    d'achat (ou l'inverse si la source réglée est le dernier prix d'achat). 0 = inconnu."""
    valo = 0.0
    if source == SOURCE_MOYENNE:
        valo = moyenne_ponderee(frappe.get_all("Bin", filters={"item_code": item_code},
                                               fields=["actual_qty", "stock_value"]))
    elif warehouse:
        valo = flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "valuation_rate"))
    if not valo:
        valo = flt(frappe.db.get_value("Item", item_code, "valuation_rate"))
    achat = flt(frappe.db.get_value("Item", item_code, "last_purchase_rate"))
    return _choisir_cout(valo, achat, source)


def _choisir_cout(valo, achat, source):
    ordre = (achat, valo) if source == SOURCE_ACHAT else (valo, achat)
    return next((c for c in ordre if c > 0), 0.0)


def cout_ligne(doc, ligne, source: str, *, formulaire=False) -> float:
    """Coût unitaire HT de la ligne : l'article lui-même s'il est suivi en stock, sinon la somme des
    composants de l'ensemble (packed_items) ramenée à l'unité. 0 = pas de coût connu (service…)."""
    if frappe.get_cached_value("Item", ligne.item_code, "is_stock_item"):
        # La valorisation est par unité de stock ; la ligne peut être vendue dans une autre unité (carton…).
        return _cout_article(ligne.item_code, ligne.get("warehouse"), source) * (flt(ligne.get("conversion_factor")) or 1.0)
    composants = [p for p in (doc.get("packed_items") or [])
                  if (p.get("parent_detail_docname") and p.parent_detail_docname == ligne.name)
                  or (not p.get("parent_detail_docname") and p.parent_item == ligne.item_code)]
    if not flt(ligne.qty):
        return 0.0
    # ERPNext ne refait packed_items qu'à l'enregistrement. À l'écran la table peut encore
    # être vide ou contenir les quantités de la saisie précédente.
    if formulaire or not composants:
        from erpnext.stock.doctype.packed_item.packed_item import get_product_bundle_items

        composition = get_product_bundle_items(ligne.item_code)
        if composition:
            entrepots = {p.item_code: p.get("warehouse") for p in composants}
            return cout_ensemble(
                [(p.item_code, p.qty) for p in composition],
                lambda code: _cout_article(code, entrepots.get(code) or ligne.get("warehouse"), source),
            ) * (flt(ligne.get("conversion_factor")) or 1)
    total = 0.0
    for p in composants:
        cout = _cout_article(p.item_code, p.get("warehouse") or ligne.get("warehouse"), source)
        if cout <= 0:
            return 0.0
        total += cout * flt(p.qty)
    return total / flt(ligne.qty)


# ----------------------------------------------------------------- hook

def sales_order_validate(doc, method=None):
    """Commande client et devis : prix HT sur document exonéré, puis marge minimale."""
    convertir_prix_ht(doc)
    appliquer(doc)


def prix_liste_cible(item_code, price_list, uom, item_tax_rate, exonere: bool, plr_actuel: float,
                     decimales: int = 3) -> float | None:
    """Le prix de liste que la ligne DOIT porter, ou None si rien à changer.
    Document exonéré : le HT (TTC ÷ (1 + TVA)). Document standard : le TTC, mais seulement si la ligne porte
    encore le HT converti (retour exonéré → standard) — jamais sur un prix de liste posé autrement (règle de
    prix au prix fixe, ancien brouillon dont la liste a changé depuis…)."""
    ttc, tva = prix_liste(item_code, price_list, uom), taux_tva_article(item_code, item_tax_rate)
    if ttc is None or tva is None:
        return None
    ht = flt(ttc / (1 + tva / 100.0), decimales)
    cible = ht if exonere else (flt(ttc, decimales) if abs(flt(plr_actuel) - ht) <= TOLERANCE and ht != ttc else None)
    if cible is None or abs(flt(plr_actuel) - cible) <= TOLERANCE:
        return None
    return cible


def convertir_prix_ht(doc) -> list[dict]:
    """Document exonéré : chaque ligne prend pour prix de liste le TTC de la liste ÷ (1 + TVA de l'article) ;
    retour en standard : le TTC revient. Le prix de la ligne suit : remise de règle de prix gardée en %, prix
    tapé à la main gardé tel quel (c'est déjà un HT voulu), prix de liste pur ou prix RELEVÉ PAR LA MARGE
    recalculé (un prix relevé n'est pas un prix manuel : la marge le relèvera à nouveau, sur la bonne base).
    Renvoie les lignes converties."""
    r = reglage()
    if not r.get("actif") or not r.get("prix_ht_exonere"):
        return []
    exonere = est_exonere(doc.get("taxes"))
    faites = []
    for l in doc.get("items") or []:
        if not l.item_code or flt(l.price_list_rate) <= 0:
            continue
        cible = prix_liste_cible(l.item_code, doc.get("selling_price_list"), l.get("uom"), l.get("item_tax_rate"),
                                 exonere, flt(l.price_list_rate), l.precision("price_list_rate"))
        if cible is None:
            continue
        avant_plr, avant_rate = flt(l.price_list_rate), flt(l.rate)
        # Prix « à la main » : soit incohérent avec liste × remise (posé par l'API ou un script), soit une remise
        # ou une marge sans règle de prix (tapé à l'écran, ERPNext en a déduit la remise). Il est gardé tel quel.
        attendu = avant_plr + flt(l.margin_rate_or_amount) if l.get("margin_type") == "Amount" else \
            avant_plr * (1 - flt(l.discount_percentage) / 100.0)
        manuel = not l.get(CHAMP_FLAG) and (abs(avant_rate - attendu) > TOLERANCE or
            (not l.get("pricing_rules") and (flt(l.discount_percentage) != 0 or l.get("margin_type"))))
        l.price_list_rate = cible
        if manuel and avant_rate > 0:
            _relever(l, avant_rate)                   # gardé ; remise / marge refaites sur la nouvelle base
        else:
            if l.get(CHAMP_FLAG):
                _oublier(l)                           # relevé sur l'ancienne base : on repart du prix de liste
                l.discount_percentage = 0
            l.margin_type, l.margin_rate_or_amount, l.rate_with_margin = "", 0, 0
            l.rate = flt(cible * (1 - flt(l.discount_percentage) / 100.0), l.precision("rate"))
            l.discount_amount = flt(cible - l.rate, l.precision("discount_amount"))
        faites.append({"item_code": l.item_code, "plr_avant": avant_plr, "plr": cible, "rate": l.rate})
    if faites:
        doc.calculate_taxes_and_totals()
    return faites


def _regles(ligne):
    """Les identifiants liés par ERPNext, en JSON ou séparés par des virgules."""
    valeur = ligne.get("pricing_rules") or []
    if isinstance(valeur, str):
        if valeur.strip() == "null":
            return set()
        try:
            valeur = json.loads(valeur) if valeur.lstrip().startswith("[") else valeur.split(",")
        except ValueError:
            return set()
    return {n.strip() for n in valeur if isinstance(n, str) and n.strip()}


def _quantite(ligne):
    return flt(ligne.get("stock_qty")) or flt(ligne.get("qty")) * (flt(ligne.get("conversion_factor")) or 1)


def _paliers_document(doc, lignes):
    """Lire les règles une fois. Compter aussi les lignes dont la remise sera masquée."""
    liste, jour = doc.get("selling_price_list"), doc.get("transaction_date")
    if not liste or doc.get("ignore_pricing_rule") or not any(_regles(l) for l in lignes):
        return {}, {}, {}
    regles = tarifs.paliers(lignes, liste, commande=True, jour=jour)
    cumuls = defaultdict(float)
    fixes = set()
    for l in lignes:
        candidats = regles.get(l.item_code, ())
        for cle in {p.get("cumul") or p["regle"] for p in candidats if p.get("mixte")}:
            cumuls[cle] += _quantite(l)
        if any(p.get("fixe") and p["regle"] in _regles(l) for p in candidats):
            fixes.add(l.item_code)
    # Une règle « Rate » a remplacé price_list_rate lui-même. Retrouver la liste avant remise.
    tarifs_fixes = {(p.item_code, p.uom or p.stock_uom): flt(p.price_list_rate)
                    for p in tarifs.prix_en_vigueur(liste, fixes, toutes_unites=True, jour=jour)} if fixes else {}
    return regles, cumuls, tarifs_fixes


def _remise(avant, apres, palier):
    pct = (palier or {}).get("pct") or round(100 * (1 - apres / avant), 3)
    return ("−%g %%" % pct).replace(".", ",")


def _prix_standard(fiche, doc, cout, r, regles, cumuls, tarifs_fixes):
    """Prix hors carte avant ristourne. Seule une remise de règle peut revenir à un autre palier."""
    ligne, base = fiche["ligne"], fiche["base"]
    code, liste = ligne.item_code, doc.get("selling_price_list")
    facteur = facteur_tva(ligne.get("item_tax_rate"), doc.get("taxes"))
    plr = flt(ligne.get("price_list_rate"))
    noms = set() if doc.get("ignore_pricing_rule") else _regles(ligne)
    appliquees = [p for p in regles if p["regle"] in noms]
    if any(p.get("fixe") for p in appliquees):
        plr = tarifs_fixes.get((code, ligne.get("uom") or ligne.get("stock_uom")), plr)
    origine = appliquees[0] if len(appliquees) == 1 else None
    theorique = prix_palier(plr, origine) if origine else None
    # Une demi-unité de la dernière décimale peut être arrondie dans les deux sens.
    tolerance = TOLERANCE + 1e-9
    # En revenant de 30 à 10, la règle peut maintenant donner exactement le dernier prix posé.
    if fiche["par_nous"] and theorique is not None and abs(theorique - fiche["prix"]) <= tolerance:
        base = fiche["base"] = fiche["prix"]
        fiche["par_nous"] = False
    # Un prix retapé peut encore porter l'identifiant de la règle dans le formulaire.
    automatique = plr > 0 and bool(noms) and base < plr and (
        theorique is None or abs(theorique - base) <= tolerance)
    if plr <= 0 or (not automatique and abs(base - plr) > TOLERANCE):
        minimum, = prix_cibles([dict(plancher_ht=plancher_ht(cout, r["taux"], r["base"]), tva=facteur)],
                               pas=r.get("arrondi", 0))
        fiche["plancher"] = minimum
        return max(base, minimum), "Prix saisi relevé au plancher de marge."
    restrictions = [p.get("restrictions", {}) for p in appliquees]
    candidats = [p for p in regles if _accessible(p, restrictions)]
    d = prix_affichables(code, liste, plr, (facteur - 1) * 100, cout, candidats, r,
                         arrondi_vente=_mode_arrondi() if candidats else None)
    if d["releve"]:
        return d["prix_ttc"], "Prix de liste relevé au plancher de marge."
    # Ne pas remonter une remise valable au pas d'arrondi, même si ce pas est supérieur à son prix.
    if not automatique or (base + 1e-9 >= d["seuil"]
                           and not any(p["regle"] in noms for p in d["caches"])):
        return base, ""
    atteint, _ = palier_pour(d["paliers"], _quantite(ligne), cumuls, plr)
    cible = min(plr, prix_unitaire_palier(plr, atteint or {}))
    motif = "Remise ramenée à " + _remise(plr, cible, atteint) if cible < plr else "Prix de liste sans remise"
    return cible, f"{motif} car la remise de {_remise(plr, base, origine)} ne respecte pas la marge minimale."


def _accessible(palier, restrictions):
    """Un autre palier ne peut pas exiger une condition qu'ERPNext n'a pas déjà vérifiée."""
    exige = palier.get("restrictions")
    if not exige:
        return True
    return not exige.get("coupon_code_based") and any(exige.items() <= r.items() for r in restrictions)


def analyser(doc, r: dict | None = None, *, formulaire=False) -> list[dict]:
    """Une fiche par ligne de la commande, dans l'ordre : {ligne, prix (hors carte), base (prix d'origine), cible
    (prix à porter), action}. Actions : « relever » (poser `cible`, garder la trace), « retablir » (le prix
    d'origine revient, la trace s'efface), « oublier » (trace à effacer, prix inchangé), « rien ».
    Ne modifie rien : le hook et le formulaire appliquent."""
    r = r or reglage()
    exonere = est_exonere(doc.get("taxes"))
    lignes = doc.get("items") or []
    regles, cumuls, fixes = ({}, {}, {}) if exonere else _paliers_document(doc, lignes)
    fiches = []
    for l in lignes:
        prix = prix_hors_carte(l)
        releve, pose, avant = bool(l.get(CHAMP_FLAG)), flt(l.get(CHAMP_POSE)), flt(l.get(CHAMP_AVANT))
        par_nous = releve and (not pose or abs(prix - pose) <= TOLERANCE)
        fiche = {"ligne": l, "prix": prix, "releve": releve, "par_nous": par_nous,
                 "base": avant if (par_nous and avant > 0) else prix,
                 "motif": "", "cible": None, "eligible": False}
        fiches.append(fiche)
        if not l.item_code or l.get("is_free_item"):
            continue
        if r["ignorer_prix_zero"] and flt(l.rate) <= 0:
            continue
        if r["groupes_exclus"] and l.get("item_group") in r["groupes_exclus"]:
            continue
        cout = cout_ligne(doc, l, r["source_cout"], formulaire=formulaire)
        if cout <= 0:
            continue
        fiche["eligible"] = True
        if exonere:
            fiche["motif"] = "Prix hors taxe relevé au plancher de marge."
            precision = l.precision("rate") if callable(getattr(l, "precision", None)) else 3
            fiche["plancher"] = plancher_exonere(
                cout, taux_tva_article(l.item_code, l.get("item_tax_rate")), r, precision or 3)
            fiche["cible"] = max(fiche["base"], fiche["plancher"])
        else:
            fiche["cible"], fiche["motif"] = _prix_standard(
                fiche, doc, cout, r, regles.get(l.item_code, ()), cumuls, fixes)
    for f in fiches:
        if not f["eligible"]:
            f["cible"], f["action"] = f["prix"], ("oublier" if f["releve"] else "rien")
        elif f["cible"] > f["base"] + TOLERANCE:              # sous le plancher à son prix d'origine
            deja = f["par_nous"] and abs(f["prix"] - f["cible"]) <= TOLERANCE
            f["action"] = "rien" if deja else "relever"
        elif f["par_nous"] and f["prix"] > f["base"] + TOLERANCE:
            f["cible"], f["action"] = f["base"], "retablir"   # le plancher est repassé sous le prix d'origine
        else:
            f["cible"], f["action"] = f["prix"], ("oublier" if f["releve"] else "rien")
    return fiches


def appliquer(doc) -> list[dict]:
    """Relève les lignes sous la marge plancher (et rétablit celles qui n'en ont plus besoin) ; renvoie les
    relèvements faits (pour le message)."""
    r = reglage()
    if not r["actif"] or r["taux"] <= 0:
        return []
    if r["ignorer_web"] and doc.get("woocommerce_id"):
        return []
    corrections, change = [], False
    for f in analyser(doc, r):
        l = f["ligne"]
        if f["eligible"] and f["cible"] > f["base"] + TOLERANCE:
            l.set(CHAMP_MOTIF, f["motif"])
        if f["action"] == "oublier":
            _oublier(l)
        elif f["action"] == "retablir":
            _relever(l, f["cible"])
            _oublier(l)
            change = True
        elif f["action"] == "relever":
            _relever(l, f["cible"])
            l.set(CHAMP_FLAG, 1)
            l.set(CHAMP_AVANT, f["base"])
            l.set(CHAMP_POSE, f["cible"])
            change = True
            if abs(f["prix"] - f["cible"]) > TOLERANCE:
                corrections.append({"item_code": l.item_code, "item_name": l.item_name, "avant": f["base"],
                                    "apres": f["cible"], "motif": f["motif"]})
        elif f["releve"] and f["eligible"] and not flt(l.get(CHAMP_POSE)):
            l.set(CHAMP_POSE, f["prix"])                      # ligne relevée avant que le prix posé ne soit retenu
    if change:
        avant_total = flt(doc.grand_total)
        doc.calculate_taxes_and_totals()
        _realigner_echeancier(doc, flt(doc.grand_total) - avant_total)
    if corrections:
        _prevenir(corrections, r["taux"])
    return corrections


@frappe.whitelist()
def planchers_commande(doc) -> dict:
    """Temps réel (formulaire) : pour la commande ou le devis TEL QU'À L'ÉCRAN, ce que la marge minimale ferait à
    l'enregistrement — même calcul que le hook, sur une copie, rien n'est enregistré. Rend {actif, taux, lignes :
    [{name, action, cible, base}]}."""
    donnees = json.loads(doc) if isinstance(doc, str) else dict(doc or {})
    if donnees.get("doctype") not in ("Sales Order", "Quotation"):
        frappe.throw(_("Réservé à la commande client et au devis."))
    frappe.has_permission(donnees["doctype"], "read", throw=True)
    r = reglage()
    out = {"actif": r["actif"], "taux": r.get("taux"), "lignes": []}
    if not r["actif"] or r["taux"] <= 0 or (r["ignorer_web"] and donnees.get("woocommerce_id")):
        return out
    copie = frappe.get_doc(donnees)
    out["lignes"] = [{"name": f["ligne"].name, "action": f["action"], "cible": round(f["cible"], 3),
                      "base": round(f["base"], 3), "motif": f["motif"] if f["cible"] > f["base"] + TOLERANCE else ""}
                     for f in analyser(copie, r, formulaire=True)]
    return out


def prix_hors_carte(l) -> float:
    """Le prix de la ligne SANS la majoration pour paiement par carte : quand la ligne est encore au prix majoré
    que la majoration a posé, c'est son prix d'avant (voir customization_app.majoration_carte). Sinon son prix."""
    get = l.get if hasattr(l, "get") else (lambda k: None)
    prix, avant, avec = flt(get("rate")), flt(get("custom_prix_avant_carte")), flt(get("custom_prix_avec_carte"))
    if avant and abs(prix - avec) <= max(0.005, abs(avec) * 2e-5):
        return avant
    return prix


def _realigner_echeancier(doc, delta: float):
    """ERPNext a contrôlé l'échéancier (somme = total) AVANT que le prix ne soit relevé : la dernière échéance
    absorbe l'écart, sinon les paiements générés par les Server Scripts (« Generation payement », par ligne
    d'échéancier) seraient faux. Les parts (%) sont refaites sur le nouveau total."""
    lignes = doc.get("payment_schedule") or []
    if not lignes or abs(delta) < TOLERANCE:
        return
    derniere = lignes[-1]
    derniere.payment_amount = flt(derniere.payment_amount) + delta
    total = flt(doc.grand_total)
    for l in lignes:
        l.base_payment_amount = flt(l.payment_amount * flt(doc.conversion_rate or 1), l.precision("base_payment_amount"))
        if hasattr(l, "outstanding") and doc.docstatus == 0:
            l.outstanding = l.payment_amount
        l.invoice_portion = flt(l.payment_amount / total * 100, l.precision("invoice_portion")) if total else 0


def _oublier(l):
    if l.get(CHAMP_FLAG) or l.get(CHAMP_AVANT) or l.get(CHAMP_POSE):
        l.set(CHAMP_FLAG, 0)
        l.set(CHAMP_AVANT, 0)
        l.set(CHAMP_MOTIF, "")
        if l.meta.has_field(CHAMP_POSE):
            l.set(CHAMP_POSE, 0)


def _relever(l, prix: float):
    """Pose `prix` comme prix de la ligne d'une façon qu'ERPNext ne défait pas au recalcul : sous le prix de
    liste, c'est une remise réduite (la règle de prix reste liée à la ligne) ; au-dessus, une marge
    « Amount » sur le prix de liste, sans remise."""
    plr = flt(l.price_list_rate)
    if plr > 0 and prix <= plr + TOLERANCE:
        l.margin_type = ""
        l.margin_rate_or_amount = 0
        l.rate_with_margin = 0
        l.discount_amount = flt(plr - prix, l.precision("discount_amount"))
        l.discount_percentage = flt((plr - prix) / plr * 100, l.precision("discount_percentage"))
    elif plr > 0:
        l.margin_type = "Amount"
        l.margin_rate_or_amount = flt(prix - plr, l.precision("margin_rate_or_amount"))
        l.discount_amount = 0
        l.discount_percentage = 0
    else:
        l.discount_amount = 0
        l.discount_percentage = 0
    l.rate = prix


def _prevenir(corrections: list[dict], taux: float):
    lignes = "".join("<li>%s : %s → <b>%s</b> — %s</li>" % (
        frappe.utils.escape_html("%s%s" % (c["item_code"], " — " + c["item_name"] if c.get("item_name") else "")),
        frappe.format(c["avant"], {"fieldtype": "Currency"}), frappe.format(c["apres"], {"fieldtype": "Currency"}),
        frappe.utils.escape_html(c["motif"]))
        for c in corrections)
    frappe.msgprint(_("Prix relevés à la marge minimale ({0} %) :").format(flt(taux)) + "<ul>%s</ul>" % lignes,
                    title=_("Marge minimale"), indicator="orange")


@frappe.whitelist()
def plancher_ligne(ligne, taxes=None, woocommerce_id=None) -> dict:
    """Décision pour une ligne, avec price_list, price_list_rate, pricing_rules et autres_lignes
    pour le cumul des règles mixtes. Le formulaire demande la conversion seule avant de faire
    calculer toutes les lignes ensemble par planchers_commande."""
    ligne = json.loads(ligne) if isinstance(ligne, str) else (ligne or {})
    taxes = json.loads(taxes) if isinstance(taxes, str) else (taxes or [])
    r = reglage()
    out = {"actif": r["actif"], "taux": r.get("taux"), "plancher": None, "prix_liste_ht": None,
           "exonere": est_exonere(taxes)}
    if not r["actif"] or not ligne.get("item_code"):
        return out
    if r.get("prix_ht_exonere") and ligne.get("price_list"):
        # `prix_liste_ht` : le prix de liste à poser sur la ligne (HT en exonération, TTC au retour en standard).
        out["prix_liste_ht"] = prix_liste_cible(ligne["item_code"], ligne["price_list"], ligne.get("uom"),
                                                ligne.get("item_tax_rate"), out["exonere"], flt(ligne.get("price_list_rate")))
    if ligne.get("conversion_seule") or r["taux"] <= 0 or (r["ignorer_web"] and woocommerce_id):
        return out
    if ligne.get("is_free_item") or (r["ignorer_prix_zero"] and flt(ligne.get("rate")) <= 0):
        return out
    groupe = ligne.get("item_group") or frappe.get_cached_value("Item", ligne["item_code"], "item_group")
    if r["groupes_exclus"] and groupe in r["groupes_exclus"]:
        return out
    l = frappe._dict(ligne, name="x", item_group=groupe)
    # Les autres lignes contribuent aux seuils mixtes sans déclencher de lecture de leur coût.
    autres = [frappe._dict(c, is_free_item=1) for c in ligne.get("autres_lignes") or []]
    doc = frappe._dict(items=[l, *autres], taxes=taxes, selling_price_list=l.price_list,
                       transaction_date=l.transaction_date, ignore_pricing_rule=l.ignore_pricing_rule,
                       packed_items=[frappe._dict(c, parent_detail_docname="x") for c in l.composants or []])
    f = analyser(doc, r, formulaire=True)[0]
    if f["eligible"]:
        out.update(plancher=f.get("plancher", f["cible"]), cible=f["cible"], action=f["action"], base=f["base"],
                   motif=f["motif"] if f["cible"] > f["base"] + TOLERANCE else "")
    return out


@frappe.whitelist()
def etat_commande(name: str, doctype: str = "Sales Order") -> dict:
    """Les lignes relevées d'une commande (ou d'un devis), et le taux en vigueur."""
    r = reglage()
    champs = ["name", "idx", "item_code", "item_name", "rate", CHAMP_AVANT]
    if frappe.get_meta(doctype + " Item").has_field(CHAMP_MOTIF):
        champs.append(CHAMP_MOTIF)
    lignes = frappe.get_all(doctype + " Item", filters={"parent": name, CHAMP_FLAG: 1}, fields=champs)
    return {"taux": r.get("taux"), "actif": r.get("actif"), "lignes": lignes}


# ----------------------------------------------------------------- calcul commun à la fiche, à la commande et au site

def prix_palier(prix_ttc, palier):
    """Chaque palier porte sur le tarif d'origine, jamais sur un prix déjà relevé ou remisé."""
    if palier.get("fixe"):
        return flt(palier["fixe"])
    if palier.get("montant"):
        return max(0.0, flt(prix_ttc) - flt(palier["montant"]))
    return flt(prix_ttc) * (1 - flt(palier.get("pct")) / 100)


def _mode_arrondi():
    """Même réglage qu'ERPNext. Hors site, utiliser la valeur par défaut de Frappe."""
    mode = frappe.get_system_settings("rounding_method") if getattr(frappe.local, "site", None) else None
    return mode or "Banker's Rounding (legacy)"


def prix_unitaire_palier(prix_ttc, palier):
    """La commande arrondit le prix unitaire au millime avant de multiplier par la quantité."""
    return flt(prix_palier(prix_ttc, palier), 3, rounding_method=_mode_arrondi())


def palier_pour(paliers, qte, cumuls=None, prix=100):
    """Meilleur palier atteint et prochain seuil visible. Les paliers sont triés par minimum.

    Un palier atteint reste disponible si la tranche suivante a été masquée pour cet article.
    Une même famille compte une seule fois par ligne, indépendamment des paliers visibles.
    """
    atteint = prochain = None
    for p in paliers or ():
        cle = p.get("cumul") or p.get("regle")
        quantite = (cumuls or {}).get(cle, qte) if p.get("mixte") else qte
        if flt(p.get("min_qty")) <= flt(quantite):
            if not atteint or prix_palier(prix, p) < prix_palier(prix, atteint):
                atteint = p
        elif prochain is None:
            prochain = p
    return atteint, prochain


def prix_affichables(article, liste, prix_ttc, tva, cout_ht, paliers, r, *, groupe=None, decimales=None,
                     arrondi_vente=None):
    """PURE. Paliers de cette liste et de cet article, y compris les règles mixtes.

    Le seuil est exact. Seul un prix de base insuffisant est relevé au pas de la commande.
    Si la destination arrondit (WooCommerce), vérifier aussi le montant réellement envoyé.
    Les diagnostics restent internes au rapport, ne jamais renvoyer ce dict au client.
    """
    resultat = dict(article=article, liste=liste, prix_ttc=prix_ttc, releve=False,
                    paliers=list(paliers or []), caches=[], marge_base=None, plancher=None, seuil=None)
    if (not r.get("actif") or flt(r.get("taux")) <= 0 or flt(prix_ttc) <= 0 or flt(cout_ht) <= 0
            or groupe in (r.get("groupes_exclus") or ())):
        return resultat
    facteur = 1 + flt(tva) / 100
    seuil = plancher_ht(cout_ht, r["taux"], r["base"]) * facteur
    resultat["seuil"] = seuil
    resultat["marge_base"] = marge(flt(prix_ttc) / facteur, cout_ht, r["base"])
    resultat["plancher"] = plancher_ttc(cout_ht, facteur, r)
    if flt(prix_ttc) + 1e-9 < seuil:
        resultat.update(prix_ttc=resultat["plancher"], releve=True)
    visibles = []
    for p in resultat["paliers"]:
        prix = prix_palier(prix_ttc, p)
        transmis = round(prix, decimales) if decimales is not None else prix
        if arrondi_vente:
            transmis = flt(prix, 3, rounding_method=arrondi_vente)
        if not resultat["releve"] and min(prix, transmis) + 1e-9 >= seuil:
            visibles.append(p)
        else:
            resultat["caches"].append(dict(p, prix=transmis, marge=marge(transmis / facteur, cout_ht, r["base"])))
    resultat["paliers"] = visibles
    return resultat


def cout_ensemble(composants, cout):
    """Pour une unité de l'ensemble, sans deviner le prix d'un composant manquant."""
    total = 0.0
    for code, quantite in composants:
        part = flt(cout(code)) * flt(quantite)
        if part <= 0:
            return 0.0
        total += part
    return total


class Affichage:
    """Réglage et coûts en lecture seule, partagés entre les listes d'un même calcul.

    En catalogue il n'y a pas d'entrepôt de ligne. Comme _cout_article(code, None, source),
    on utilise les Bin uniquement pour la moyenne pondérée. Lecture par lot, y compris les packs.
    """

    def __init__(self, codes, r=None):
        self.r = r if r is not None else reglage()
        self.couts = {}
        self.composants = {}
        self.articles = {}
        self.conversions = {}
        codes = set(codes)
        if not codes or not self.r.get("actif"):
            return
        a_lire = codes
        while a_lire:
            for ligne in frappe.db.sql("""
                SELECT b.new_item_code AS article, c.item_code, c.qty
                FROM `tabProduct Bundle` b JOIN `tabProduct Bundle Item` c ON c.parent=b.name
                WHERE b.disabled=0 AND b.new_item_code IN %(codes)s
            """, {"codes": tuple(a_lire)}, as_dict=True):
                self.composants.setdefault(ligne.article, []).append((ligne.item_code, ligne.qty))
            a_lire = {c for a in a_lire for c, _ in self.composants.get(a, [])} - codes
            codes.update(a_lire)
        self.articles = {it.name: it for it in frappe.get_all(
            "Item", filters={"name": ["in", list(codes)]},
            fields=["name", "item_group", "is_stock_item", "stock_uom", "valuation_rate", "last_purchase_rate"])}
        bins = {}
        if self.r["source_cout"] == SOURCE_MOYENNE:
            for b in frappe.get_all("Bin", filters={"item_code": ["in", list(codes)]},
                                    fields=["item_code", "actual_qty", "stock_value"]):
                bins.setdefault(b.item_code, []).append(b)
        for code, it in self.articles.items():
            if it.is_stock_item:
                valo = moyenne_ponderee(bins.get(code)) or flt(it.valuation_rate)
                self.couts[code] = _choisir_cout(valo, flt(it.last_purchase_rate), self.r["source_cout"])

    def cout(self, code, uom=None):
        if code not in self.couts:
            self.couts[code] = 0.0  # une référence circulaire rend le coût inconnu
            self.couts[code] = cout_ensemble(self.composants.get(code, []), self.cout)
        it = self.articles.get(code)
        if not uom or not it or it.stock_uom == uom:
            return self.couts[code]
        if (code, uom) not in self.conversions:
            self.conversions[code, uom] = flt(frappe.db.get_value(
                "UOM Conversion Detail", {"parent": code, "parenttype": "Item", "uom": uom}, "conversion_factor"))
        return self.couts[code] * self.conversions[code, uom]

    def prix(self, article, liste, prix_ttc, tva, paliers=(), *, uom=None, decimales=None):
        groupe = (self.articles.get(article) or {}).get("item_group")
        return prix_affichables(article, liste, prix_ttc, tva, self.cout(article, uom), paliers, self.r,
                                groupe=groupe, decimales=decimales,
                                arrondi_vente=_mode_arrondi() if paliers and decimales is None else None)


def prix_site(articles, liste, regles=None):
    """Lecture seule commune au rapport, à la création, aux prix et aux remises du site.

    Comme la fiche client, une variante sans tarif propre hérite de celui du modèle.
    Son coût et sa TVA restent les siens. Seule Vente standard peut être relevée.
    """
    codes = {a.item_code for a in articles}
    if not codes or not liste:
        return {}
    modeles = {a.variant_of for a in articles if a.variant_of}
    prix = tarifs.prix(codes | modeles, liste)
    taxes = tarifs.taux_tva(codes)
    calcul = Affichage(codes)
    resultat = {}
    for a in articles:
        code = a.item_code
        base = prix.get(code, prix.get(a.variant_of))
        taux = taxes.get(code, tarifs.TVA_PAR_DEFAUT)
        d = calcul.prix(code, liste, base, taux, (regles or {}).get(code), decimales=2)
        releve = liste == tarifs.LISTE_SITE and d["releve"]
        bloque = releve and d["prix_ttc"] > flt(base) * 1.30 + 1e-9
        resultat[code] = dict(prix_liste=base, prix_commande=d["prix_ttc"], cout_ht=calcul.cout(code),
                              prix_envoye=None if bloque else (d["prix_ttc"] if releve else base),
                              bloque_garde_fou=bloque, releve=releve, paliers=d["paliers"])
    return resultat
