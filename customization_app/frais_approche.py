"""Frais d'approche d'un conteneur d'import : droits de douane, transport, transitaire, frais bancaires de la LC… dans
le prix de revient des articles (demande du 09/12/2026).

Ses mots : « d'habitude j'ai des frais locaux et bancaires que j'intègre dans le prix d'achat ; lors de la création de
la commande d'achat, un module qui me permet facilement de faire ça, comme droit de douane, frais de transport ».

Avant : la facture d'import saisie en dinars AU PRIX DE REVIENT, puis une écriture « affectation » à la main qui
soldait le fournisseur avec les frais (Elestar, mars 2026 : 61 006 DT de marchandise → 68 628 DT HT, +12,5 %).

Maintenant (« vas-y implémente », 09/12/2026) :
1. LA COMMANDE reste au prix du fournisseur (= proforma, LC). Ses frais d'approche sont posés à part, sur la commande
   (`custom_frais_approche`, JSON) : une ligne par frais — montant en DT ou % de la marchandise, estimé puis réel —,
   répartie sur les articles à la valeur, au volume (m³ de la liste) ou à la quantité, éventuellement sur une famille
   d'articles seulement (un droit de douane propre aux pompes). Aperçu : prix de revient de chaque article et
   coefficient du conteneur. Montants HT : la TVA (douane, transitaire, banque) se déduit, elle n'entre pas dans le prix.
2. LE COMPTAGE (Hedi) et sa validation (Nejib) ne changent pas : aucun prix, aucun frais.
3. LA RÉCEPTION : quand la direction la valide (« ✅ Valider avec les frais d'approche »), les frais sont versés dans
   la valeur du stock par des bons de frais d'approche (Landed Cost Voucher), un par compte de frais (ERPNext n'accepte
   qu'une ligne de frais par bon réparti à la main), ligne à ligne selon nos clés, sur les pièces bonnes réellement
   reçues : abîmées et manquantes n'en portent pas, leur part monte le prix des autres. Montant réel s'il est saisi,
   sinon l'estimation ; un pourcentage se calcule sur la marchandise COMMANDÉE (ce qui a été dédouané).
4. UNE FACTURE ARRIVÉE APRÈS : on saisit le réel, « Mettre à jour le stock » annule les bons et les refait ; ERPNext
   recalcule la valeur du stock (et le coût des pièces déjà vendues).
Comptes : « Frais LC » → le compte d'attente des frais de LC de l'outil bancaire (bank_retenue_sync, décision du
30/10/2026 : « un bon de frais d'approche videra le compte dans la valeur des articles ») ; les autres → « Charges
incluses dans la valorisation » de la société. Modifiables par ligne, parmi les comptes de ce type.
"""

from __future__ import annotations

import hashlib
import json

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, now_datetime, nowdate

PO, PR, LCV = "Purchase Order", "Purchase Receipt", "Landed Cost Voucher"
CHAMP = "custom_frais_approche"          # Purchase Order : les frais (JSON)
CHAMP_VOLUME = "custom_volume_m3"        # Purchase Order Item : m³ de la ligne ; Item : m³ d'une unité
# Type de frais → répartition proposée (ordre d'affichage).
TYPES = {
    "Droits de douane": "valeur",
    "Transport maritime": "volume",
    "Transitaire": "valeur",
    "Frais LC": "valeur",
    "Magasinage": "volume",
    "Transport terrestre": "volume",
    "Autre": "valeur",
}
FRAIS_LC = "Frais LC"
REPARTITIONS = ("valeur", "volume", "quantite")
LIBELLE_REPARTITION = {"valeur": "à la valeur", "volume": "au volume", "quantite": "à la quantité"}
MODES = ("montant", "pct")
PRECISION = 3                            # le dinar


# --------------------------------------------------------------------------- pur

def normaliser(lignes, garder_vides: bool = False) -> list[dict]:
    """PURE. Les lignes de frais telles qu'enregistrées : type connu (sinon « Autre »), mode « montant » (DT) ou « pct »
    (% de la marchandise), répartition connue (sinon celle du type), montants positifs. Une ligne sans estimé ni réel
    est écartée (gardée avec `garder_vides`, pour l'écran)."""
    out = []
    for l in lignes or []:
        l = dict(l or {})
        t = l.get("type") if l.get("type") in TYPES else "Autre"
        valeur, reel = max(flt(l.get("valeur")), 0.0), max(flt(l.get("reel")), 0.0)
        if valeur <= 0 and reel <= 0 and not garder_vides:
            continue
        out.append({"type": t, "libelle": str(l.get("libelle") or "").strip()[:140],
                    "mode": l.get("mode") if l.get("mode") in MODES else "montant", "valeur": valeur, "reel": reel,
                    "repartition": l.get("repartition") if l.get("repartition") in REPARTITIONS else TYPES[t],
                    "famille": str(l.get("famille") or "").strip() or None,
                    "compte": str(l.get("compte") or "").strip() or None,
                    "ecritures": [e for e in (l.get("ecritures") or []) if e]})
    return out


def _concerne(f, a) -> bool:
    return not f.get("famille") or f["famille"] in (a.get("groupes") or ())


def montants(frais, articles) -> list[dict]:
    """PURE. Le montant en DT de chaque frais, sur la marchandise COMMANDÉE (`articles` de la commande) : le réel s'il
    est saisi, sinon l'estimé (le montant, ou le % de la valeur des articles concernés — sa famille, sinon tous)."""
    out = []
    for f in frais:
        base = sum(flt(a["valeur"]) for a in articles if _concerne(f, a))
        estime = base * flt(f["valeur"]) / 100.0 if f["mode"] == "pct" else flt(f["valeur"])
        estime, reel = flt(estime, PRECISION), flt(f.get("reel"), PRECISION)
        out.append({"estime": estime, "reel": reel, "montant": reel if reel > 0 else estime, "base": flt(base, PRECISION)})
    return out


def repartir(montant, poids, precision: int = PRECISION) -> list[float] | None:
    """PURE. `montant` réparti au prorata de `poids` ; l'arrondi va sur le plus gros poids, la somme tombe juste.
    None quand il n'y a aucun poids."""
    poids = [max(flt(p), 0.0) for p in poids]
    total = sum(poids)
    if total <= 0:
        return None
    parts = [flt(flt(montant) * p / total, precision) for p in poids]
    i = max(range(len(poids)), key=lambda k: poids[k])
    parts[i] = flt(parts[i] + flt(montant) - sum(parts), precision)
    return parts


def _poids(a, cle) -> float:
    return flt(a["valeur"]) if cle == "valeur" else flt(a.get("volume")) if cle == "volume" else flt(a["qty"])


def ventiler(frais, montants_, articles) -> tuple[list[list[float]], list[dict]]:
    """PURE. Chaque frais réparti sur les `articles` concernés selon sa clé. Au volume sans aucun volume connu : à la
    valeur (signalé) ; des articles sans volume ne portent rien d'un frais au volume (signalé). Rend les parts
    [frais][article] et, par frais, la clé réellement suivie, le nombre d'articles et une alerte éventuelle."""
    parts, infos = [], []
    for f, m in zip(frais, montants_):
        idx = [k for k, a in enumerate(articles) if _concerne(f, a)]
        ligne = [0.0] * len(articles)
        info = {"cle": f["repartition"], "nb_articles": len(idx), "alerte": None, "reparti": False}
        if m["montant"] > 0:
            if not idx:
                info["alerte"] = _("aucun article de la famille {0} : ce frais n’est réparti sur rien").format(f.get("famille"))
            else:
                choisi = None
                for cle in dict.fromkeys([f["repartition"], "valeur", "quantite"]):
                    r = repartir(m["montant"], [_poids(articles[k], cle) for k in idx])
                    if r is not None:
                        choisi = cle
                        for k, v in zip(idx, r):
                            ligne[k] = v
                        break
                if choisi is None:
                    info["alerte"] = _("rien à quoi le répartir")
                else:
                    info["cle"], info["reparti"] = choisi, True
                    if choisi != f["repartition"]:
                        info["alerte"] = _("aucun volume connu : réparti {0}").format(_(LIBELLE_REPARTITION[choisi]))
                    elif choisi == "volume":
                        sans = sum(1 for k in idx if flt(articles[k].get("volume")) <= 0)
                        if sans:
                            info["alerte"] = _("{0} article(s) sans volume n’en portent rien").format(sans)
        parts.append(ligne)
        infos.append(info)
    return parts, infos


def calculer(articles, frais) -> dict:
    """PURE. L'aperçu : par article, sa valeur en DT, sa part des frais, son prix de revient (total, unitaire) et son
    coefficient ; par frais, son montant, sa clé et ses alertes ; au total, marchandise, frais et coefficient."""
    m = montants(frais, articles)
    parts, infos = ventiler(frais, m, articles)
    lignes = []
    for k, a in enumerate(articles):
        fr = flt(sum(p[k] for p in parts), PRECISION)
        rev, q, v = flt(a["valeur"]) + fr, flt(a["qty"]), flt(a["valeur"])
        lignes.append({**a, "frais": fr, "revient": flt(rev, PRECISION),
                       "revient_unitaire": flt(rev / q, PRECISION) if q else 0.0,
                       "coefficient": flt(rev / v, 4) if v > 0 else None})
    valeur = flt(sum(flt(a["valeur"]) for a in articles), PRECISION)
    total = flt(sum(x["montant"] for x in m), PRECISION)
    reparti = flt(sum(sum(p) for p in parts), PRECISION)
    return {"articles": lignes, "frais": [{**f, **x, **i} for f, x, i in zip(frais, m, infos)], "valeur": valeur,
            "total_frais": total, "non_reparti": flt(total - reparti, PRECISION),
            "coefficient": flt((valeur + total) / valeur, 4) if valeur > 0 else None}


def bons(frais, montants_, parts, comptes_defaut) -> list[dict]:
    """PURE. Les bons de frais d'approche à faire : un par compte (un seul frais par bon réparti à la main dans
    ERPNext), avec la part de chaque article (somme des frais de ce compte) et le détail lisible des frais."""
    par = {}
    for f, m, p in zip(frais, montants_, parts):
        if m["montant"] <= 0:
            continue
        c = f.get("compte") or comptes_defaut.get(f["type"])
        b = par.setdefault(c, {"compte": c, "montant": 0.0, "parts": [0.0] * len(p), "detail": []})
        b["montant"] += m["montant"]
        b["parts"] = [x + y for x, y in zip(b["parts"], p)]
        b["detail"].append("%s%s %s" % (f["type"], (" — " + f["libelle"]) if f.get("libelle") else "",
                                        "{:,.3f}".format(m["montant"]).replace(",", " ")))
    out = []
    for b in par.values():
        b["montant"] = flt(b["montant"], PRECISION)
        b["parts"] = [flt(x, PRECISION) for x in b["parts"]]
        out.append(b)
    return out


def empreinte(frais) -> str:
    """PURE. Ce qui, s'il change après l'application au stock, oblige à la refaire."""
    return hashlib.sha1(json.dumps(normaliser(frais), sort_keys=True, default=str).encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- lecture

def _direction():
    from customization_app.reception_conteneur import _direction as direction

    direction()


def _json(x):
    return json.loads(x) if isinstance(x, str) else (x or [])


def _lire(po_name) -> dict:
    try:
        d = json.loads(frappe.db.get_value(PO, po_name, CHAMP) or "{}") or {}
    except Exception:
        d = {}
    d.setdefault("lignes", [])
    return d


def _ecrire(po_name, data) -> None:
    # `modified` bouge : un formulaire ouvert avant ne réécrit pas l'ancienne version sans prévenir.
    frappe.db.set_value(PO, po_name, CHAMP, json.dumps(data, ensure_ascii=False, default=str))


def _ancetres(groupes) -> dict:
    """Chaque groupe d'articles → lui-même et ses parents (une ligne « famille » vaut pour ses sous-familles)."""
    out = {}
    for g in {g for g in groupes if g}:
        lr = frappe.db.get_value("Item Group", g, ["lft", "rgt"])
        out[g] = frappe.get_all("Item Group", filters={"lft": ["<=", lr[0]], "rgt": [">=", lr[1]]}, pluck="name") \
            if lr else [g]
    return out


def _volumes_articles(codes) -> dict:
    if not codes or not frappe.get_meta("Item").has_field(CHAMP_VOLUME):
        return {}
    return {r.name: flt(r.get(CHAMP_VOLUME)) for r in frappe.get_all("Item", filters={"name": ["in", list(codes)]},
                                                                       fields=["name", CHAMP_VOLUME])}


def _volume_ligne(it, vol_article) -> float:
    """m³ d'une ligne de commande : celui posé à la création (liste), sinon le volume unitaire de la fiche article."""
    return flt(it.get(CHAMP_VOLUME)) or flt(vol_article.get(it.item_code)) * flt(it.qty)


def _articles_commande(po) -> list[dict]:
    vols = _volumes_articles({it.item_code for it in po.items})
    anc = _ancetres([it.item_group for it in po.items])
    return [{"cle": it.name, "item_code": it.item_code, "item_name": it.item_name, "qty": flt(it.qty), "uom": it.uom,
             "rate": flt(it.rate), "valeur": flt(it.base_net_amount, PRECISION), "volume": flt(_volume_ligne(it, vols), 6),
             "groupes": anc.get(it.item_group, [])} for it in po.items]


def _receptions(po_name) -> list[dict]:
    noms = frappe.get_all("Purchase Receipt Item", filters={"purchase_order": po_name, "docstatus": ["<", 2]},
                          pluck="parent", distinct=True)
    return frappe.get_all(PR, filters={"name": ["in", noms or [""]], "docstatus": ["<", 2]},
                          fields=["name", "docstatus", "posting_date", "status"], order_by="posting_date asc, creation asc")


def _articles_recus(po, recues) -> list[dict]:
    """Les lignes des réceptions VALIDÉES de la commande (articles stockés) : ce qui porte les frais."""
    par_ligne = {it.name: it for it in po.items}
    vols = _volumes_articles({it.item_code for it in po.items})
    rows = frappe.db.sql("""select pri.name, pri.parent, pri.item_code, pri.item_name, pri.qty, pri.uom,
                                   pri.base_net_amount, pri.purchase_order_item, pri.item_group
                            from `tabPurchase Receipt Item` pri join `tabItem` i on i.name = pri.item_code
                            where pri.parent in %(prs)s and pri.purchase_order = %(po)s and pri.docstatus = 1
                              and (i.is_stock_item = 1 or i.is_fixed_asset = 1)
                            order by pri.parent, pri.idx""", {"prs": tuple(recues) or ("",), "po": po.name}, as_dict=True)
    anc = _ancetres([r.item_group for r in rows])
    out = []
    for r in rows:
        pi = par_ligne.get(r.purchase_order_item)
        vu = _volume_ligne(pi, vols) / flt(pi.qty) if pi and flt(pi.qty) else flt(vols.get(r.item_code))
        out.append({"cle": r.name, "reception": r.parent, "item_code": r.item_code, "item_name": r.item_name,
                    "qty": flt(r.qty), "uom": r.uom, "valeur": flt(r.base_net_amount, PRECISION),
                    "volume": flt(vu * flt(r.qty), 6), "groupes": anc.get(r.item_group, [])})
    return out


def comptes_possibles(company) -> list[str]:
    """Les comptes qu'un bon de frais d'approche peut créditer : ceux du type « Charges incluses dans la valorisation »."""
    return frappe.get_all("Account", filters={"company": company, "is_group": 0, "disabled": 0,
                                              "account_type": "Expenses Included In Valuation"},
                          pluck="name", order_by="name")


def comptes_par_defaut(company) -> dict:
    base = frappe.get_cached_value("Company", company, "expenses_included_in_valuation")
    lc = None
    try:
        from bank_retenue_sync.expenses.frais_lc import compte_frais_lc

        lc = compte_frais_lc(creer=False)
        if not frappe.db.exists("Account", {"name": lc, "company": company}):
            lc = None
    except ImportError:
        pass
    return {t: (lc or base) if t == FRAIS_LC else base for t in TYPES}


def _like(x: str) -> str:
    return x.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def frais_lc_banque(po, lignes) -> dict:
    """Les frais de LC que l'outil bancaire a déjà classés pour ce fournisseur (écritures « Frais LC — <fournisseur> —
    <réf.> », HT sur le compte d'attente) depuis la date de la liste, et ceux qu'une autre commande a déjà repris."""
    try:
        from bank_retenue_sync.expenses.frais_lc import PREFIXE_FRAIS_LC, compte_frais_lc
    except ImportError:
        return {}
    compte = compte_frais_lc(creer=False)
    depuis = frappe.db.get_value("Liste Commande Import", po.get("custom_lci"), "date_commande") if po.get("custom_lci") \
        else None
    depuis = depuis or add_days(getdate(po.transaction_date), -180)
    rows = frappe.db.sql("""select je.name, je.posting_date, je.cheque_no, sum(a.debit) as ht
                            from `tabJournal Entry` je join `tabJournal Entry Account` a on a.parent = je.name
                            where je.docstatus = 1 and je.cheque_no like %s and a.account = %s and je.posting_date >= %s
                            group by je.name, je.posting_date, je.cheque_no order by je.posting_date""",
                         (_like(PREFIXE_FRAIS_LC + po.supplier + " — ") + "%", compte, depuis), as_dict=True)
    if not rows:
        return {}
    prises = {}
    for autre in frappe.db.sql("""select name, {0} from `tabPurchase Order` where docstatus < 2 and name != %s
                                  and {0} like %s""".format(CHAMP), (po.name, "%ecritures%"), as_dict=True):
        try:
            for l in (json.loads(autre.get(CHAMP) or "{}") or {}).get("lignes") or []:
                for e in l.get("ecritures") or []:
                    prises[e] = autre.name
        except Exception:
            continue
    ici = {e for l in lignes for e in (l.get("ecritures") or [])}
    ecritures = [{"name": r.name, "date": str(r.posting_date), "ref": (r.cheque_no or "").split(" — ")[-1],
                  "ht": flt(r.ht, PRECISION), "prise_par": prises.get(r.name), "ici": r.name in ici} for r in rows]
    a_reprendre = [e for e in ecritures if not e["prise_par"] and not e["ici"]]
    return {"ecritures": ecritures, "depuis": str(depuis),
            # pas reprises par une autre commande : celles que cette commande a le droit de porter
            "libres": [e["name"] for e in ecritures if not e["prise_par"]],
            # le bouton « Reprendre » : libres et pas encore sur cette commande
            "disponible": flt(sum(e["ht"] for e in a_reprendre), PRECISION),
            "noms_disponibles": [e["name"] for e in a_reprendre]}


def _propositions(po) -> tuple[list[dict], str | None]:
    """Les frais du dernier import (le réel devient l'estimé) ; à défaut, une ligne vide par type de frais."""
    for autre in frappe.db.sql("""select name, {0} from `tabPurchase Order` where docstatus < 2 and name != %s
                                  and ifnull({0}, '') != '' order by transaction_date desc, creation desc limit 5"""
                               .format(CHAMP), (po.name,), as_dict=True):
        try:
            lignes = normaliser((json.loads(autre.get(CHAMP) or "{}") or {}).get("lignes"))
        except Exception:
            continue
        if lignes:
            for l in lignes:
                if l["reel"] > 0 and l["mode"] == "montant":
                    l["valeur"] = l["reel"]
                l["reel"], l["ecritures"] = 0.0, []
            return lignes, autre.name
    return normaliser([{"type": t} for t in TYPES], garder_vides=True), None


def _etat_application(data, receptions) -> dict | None:
    a = data.get("applique")
    if not a:
        return None
    recues = sorted(r["name"] for r in receptions if r["docstatus"] == 1)
    actifs = [b for b in a.get("bons") or [] if frappe.db.get_value(LCV, b.get("lcv"), "docstatus") == 1]
    a = dict(a)
    a["a_jour"] = (a.get("empreinte") == empreinte(data.get("lignes")) and sorted(a.get("receptions") or []) == recues
                   and len(actifs) == len(a.get("bons") or []))
    return a


def _vue(po, data, lignes, propose_de=None) -> dict:
    articles = _articles_commande(po)
    calc = calculer(articles, lignes)
    for a in calc["articles"]:
        a.pop("groupes", None)
    receptions = _receptions(po.name)
    return {"commande": {"name": po.name, "docstatus": po.docstatus, "supplier": po.supplier, "currency": po.currency,
                         "conversion_rate": flt(po.conversion_rate), "lci": po.get("custom_lci"),
                         "conteneur": po.get("custom_lci_conteneur"), "company": po.company},
            "devise_societe": frappe.get_cached_value("Company", po.company, "default_currency"),
            "frais": calc.pop("frais"), "calcul": calc, "propose_de": propose_de,
            "enregistre_le": data.get("enregistre_le"), "enregistre_par": data.get("enregistre_par"),
            "types": list(TYPES), "repartitions_defaut": TYPES, "libelles_repartition": LIBELLE_REPARTITION,
            "comptes": comptes_possibles(po.company), "comptes_defaut": comptes_par_defaut(po.company),
            "receptions": receptions, "applique": _etat_application(data, receptions),
            "frais_lc_banque": frais_lc_banque(po, lignes)}


def resume(po_name) -> dict | None:
    """Pour la fenêtre « 🧾 Commandes d'achat » de la liste : total des frais, coefficient, où en est le stock."""
    data = _lire(po_name)
    lignes = normaliser(data.get("lignes"))
    if not lignes:
        return None
    po = frappe.get_doc(PO, po_name)
    calc = calculer(_articles_commande(po), lignes)
    a = _etat_application(data, _receptions(po_name))
    return {"total": calc["total_frais"], "coefficient": calc["coefficient"],
            "statut": ("appliques" if a["a_jour"] else "a_mettre_a_jour") if a else "estimes"}


# --------------------------------------------------------------------------- écran

@frappe.whitelist()
def etat(commande):
    """La fenêtre « 💰 Frais d'approche » d'une commande : ses frais (ou ceux proposés d'après le dernier import),
    l'aperçu du prix de revient, ses réceptions et l'état du stock."""
    _direction()
    po = frappe.get_doc(PO, commande)
    data = _lire(po.name)
    lignes = normaliser(data.get("lignes"))
    propose_de = None
    if not lignes and not data.get("enregistre_le"):
        lignes, propose_de = _propositions(po)
    return _vue(po, data, lignes, propose_de)


@frappe.whitelist(methods=["POST"])
def apercu(commande, frais):
    """L'aperçu recalculé pendant la saisie, sans rien enregistrer."""
    _direction()
    po = frappe.get_doc(PO, commande)
    return _vue(po, _lire(po.name), normaliser(_json(frais), garder_vides=True))


def _controler(po, lignes) -> None:
    comptes = set(comptes_possibles(po.company))
    libres = set(frais_lc_banque(po, lignes).get("libres") or [])
    for i, l in enumerate(lignes, 1):
        if l["compte"] and l["compte"] not in comptes:
            frappe.throw(_("Ligne {0} : le compte {1} n’est pas un compte de frais inclus dans la valorisation.")
                         .format(i, l["compte"]))
        if l["famille"] and not frappe.db.exists("Item Group", l["famille"]):
            frappe.throw(_("Ligne {0} : la famille {1} n’existe pas.").format(i, l["famille"]))
        if l["mode"] == "pct" and l["valeur"] > 100:
            frappe.throw(_("Ligne {0} : {1} % de la marchandise ?").format(i, l["valeur"]))
        pris = [e for e in l["ecritures"] if e not in libres]
        if pris:
            frappe.throw(_("Ligne {0} : frais LC déjà repris par une autre commande ({1}).").format(i, ", ".join(pris)))


@frappe.whitelist(methods=["POST"])
def enregistrer(commande, frais):
    _direction()
    po = frappe.get_doc(PO, commande)
    if po.docstatus == 2:
        frappe.throw(_("La commande {0} est annulée.").format(po.name))
    lignes = normaliser(_json(frais))
    _controler(po, lignes)
    data = _lire(po.name)
    change = normaliser(data.get("lignes")) != lignes
    data.update({"lignes": lignes, "enregistre_par": frappe.session.user, "enregistre_le": str(now_datetime())})
    _ecrire(po.name, data)
    if change:
        calc = calculer(_articles_commande(po), lignes)
        po.add_comment("Info", _("💰 Frais d’approche enregistrés : {0} DT sur {1} DT de marchandise (×{2}).").format(
            "{:,.3f}".format(calc["total_frais"]).replace(",", " "), "{:,.3f}".format(calc["valeur"]).replace(",", " "),
            calc["coefficient"] or "—"))
    return etat(po.name)


def _bon(po, recues, recus, b) -> str:
    lcv = frappe.new_doc(LCV)
    lcv.company = po.company
    lcv.posting_date = nowdate()
    lcv.distribute_charges_based_on = "Distribute Manually"
    for name in recues:
        r = frappe.db.get_value(PR, name, ["supplier", "posting_date", "base_grand_total"], as_dict=True)
        lcv.append("purchase_receipts", {"receipt_document_type": PR, "receipt_document": name, "supplier": r.supplier,
                                         "posting_date": r.posting_date, "grand_total": r.base_grand_total})
    lcv.get_items_from_purchase_receipts()
    part = {a["cle"]: p for a, p in zip(recus, b["parts"])}
    for it in lcv.items:
        it.applicable_charges = flt(part.get(it.purchase_receipt_item), PRECISION)
    lcv.append("taxes", {"expense_account": b["compte"], "amount": b["montant"],
                         "description": _("Frais d’approche de {0} : {1}").format(po.name, " + ".join(b["detail"]))})
    lcv.flags.ignore_permissions = True
    lcv.insert()
    lcv.submit()
    return lcv.name


def _retirer_bons(data) -> list[str]:
    annules = []
    for b in (data.get("applique") or {}).get("bons") or []:
        if b.get("lcv") and frappe.db.get_value(LCV, b["lcv"], "docstatus") == 1:
            lcv = frappe.get_doc(LCV, b["lcv"])
            lcv.flags.ignore_permissions = True
            lcv.cancel()
            annules.append(lcv.name)
    data["applique"] = None
    return annules


def _appliquer(po) -> dict:
    data = _lire(po.name)
    lignes = normaliser(data.get("lignes"))
    recues = [r["name"] for r in _receptions(po.name) if r["docstatus"] == 1]
    if not recues:
        frappe.throw(_("Aucune réception validée pour {0} : les frais s’appliquent au stock reçu.").format(po.name))
    annules = _retirer_bons(data)
    faits = []
    if lignes:
        m = montants(lignes, _articles_commande(po))
        recus = _articles_recus(po, recues)
        parts, infos = ventiler(lignes, m, recus)
        manque = [f"{f['type']} : {i['alerte']}" for f, x, i in zip(lignes, m, infos) if x["montant"] > 0 and not i["reparti"]]
        if manque:
            frappe.throw("<br>".join(frappe.utils.escape_html(x) for x in manque), title=_("Frais impossibles à répartir"))
        for b in bons(lignes, m, parts, comptes_par_defaut(po.company)):
            faits.append({"lcv": _bon(po, recues, recus, b), "compte": b["compte"], "montant": b["montant"]})
        data["applique"] = {"le": str(now_datetime()), "par": frappe.session.user, "bons": faits,
                            "total": flt(sum(b["montant"] for b in faits), PRECISION), "receptions": sorted(recues),
                            "empreinte": empreinte(lignes)}
    _ecrire(po.name, data)
    total = "{:,.3f}".format(sum(b["montant"] for b in faits)).replace(",", " ")
    texte = (_("💰 Frais d’approche versés dans le stock : {0} DT ({1}).").format(total, ", ".join(b["lcv"] for b in faits))
             if faits else _("💰 Frais d’approche retirés du stock."))
    if annules:
        texte += " " + _("Bons précédents annulés : {0}.").format(", ".join(annules))
    po.add_comment("Info", texte)
    for name in recues:
        frappe.get_doc(PR, name).add_comment("Info", texte)
    return {"bons": faits, "annules": annules}


@frappe.whitelist(methods=["POST"])
def appliquer(commande):
    """Verse les frais dans la valeur du stock reçu (ou les y met à jour : les bons précédents sont annulés et refaits)."""
    _direction()
    po = frappe.get_doc(PO, commande)
    _appliquer(po)
    return etat(po.name)


@frappe.whitelist(methods=["POST"])
def retirer(commande):
    """Annule les bons de frais d'approche de la commande (pour annuler une réception, par exemple)."""
    _direction()
    po = frappe.get_doc(PO, commande)
    data = _lire(po.name)
    annules = _retirer_bons(data)
    _ecrire(po.name, data)
    if annules:
        po.add_comment("Info", _("💰 Frais d’approche retirés du stock : {0} annulé(s).").format(", ".join(annules)))
    return etat(po.name)


def _commandes_avec_frais(pr) -> list[str]:
    return [p for p in sorted({it.purchase_order for it in pr.items if it.purchase_order})
            if normaliser(_lire(p).get("lignes"))]


@frappe.whitelist(methods=["POST"])
def valider_reception(reception):
    """« ✅ Valider avec les frais d'approche » : la réception est validée, puis les frais de ses commandes sont versés
    dans la valeur du stock, dans la même transaction (si les frais échouent, la réception reste en brouillon)."""
    _direction()
    pr = frappe.get_doc(PR, reception)
    if pr.docstatus != 0:
        frappe.throw(_("La réception {0} n’est pas un brouillon.").format(pr.name))
    commandes = _commandes_avec_frais(pr)
    pr.flags.ignore_permissions = True
    pr.submit()
    for p in commandes:
        _appliquer(frappe.get_doc(PO, p))
    return {"reception": pr.name, "commandes": commandes}


@frappe.whitelist()
def pour_reception(reception):
    """Le bandeau de la réception : ses commandes qui ont des frais d'approche, et où ils en sont (direction seulement)."""
    from customization_app.reception_conteneur import direction_autorisee

    if not direction_autorisee():
        return {}
    pos = frappe.get_all("Purchase Receipt Item", filters={"parent": reception, "purchase_order": ["is", "set"]},
                         pluck="purchase_order", distinct=True)
    out = []
    for p in sorted(set(pos)):
        r = resume(p)
        if r:
            out.append({"commande": p, **r})
    return {"commandes": out}


@frappe.whitelist()
def pour_commande(commande):
    """Le formulaire de la commande : le bouton « 💰 Frais d'approche » (direction seulement) et le résumé des frais."""
    from customization_app.reception_conteneur import direction_autorisee

    if not direction_autorisee():
        return {}
    return {"direction": True, "resume": resume(commande)}
