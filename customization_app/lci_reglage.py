"""« 🔧 Régler » une Liste Commande Import avant ses commandes d'achat (demande du 09/12/2026).

Ses mots : « est-ce que le réglage avec mon ERPNext je peux le faire directement via une petite UI qui permet d'ajouter
de nouveaux articles si c'est le cas et matcher un produit, par exemple AP à son bundle, ou autres trucs » ; « cette
fenêtre se fait où ? dans liste commande import ? » ; « vas-y ».

Une fenêtre, trois entrées (liste_commande_import.js) : « 🔧 Régler » d'un conteneur dans « 🧾 Commandes d'achat »,
« 🔧 À régler (N) » en haut de la liste, « 🔗 Rattacher / ➕ Créer » sur une ligne libre. Une carte par problème :
- ligne sans article : articles qui ressemblent (nom, puis l'IA sur demande), ou création de l'article — copie des
  réglages d'un article de référence (TVA, magasin par défaut), jamais synchronisé au site à la création — ou variante
  d'un modèle ;
- article désactivé / pas « article d'achat » : le réactiver / cocher la case ;
- ensemble (osmoseur) : commandé comme sa machine ou avec tous ses composants, mémorisé sur le Product Bundle ;
- ligne sans prix : un prix, « gratuite » (remplacement, échantillon) ou abandonnée ;
- facultatif : pièces par carton et volume du carton.
Bloquant pour la commande d'achat : ligne sans article, article inconnu, désactivé ou pas d'achat. Réservé à la
direction (`_guard`), comme le reste de la liste.
"""

from __future__ import annotations

import difflib
import json
import re
import unicodedata

import frappe
from frappe import _
from frappe.utils import cint, flt, strip_html

from customization_app.liste_commande_import import DOCTYPE, _guard

EPS = 1e-6
BLOQUANTS = ("sans_article", "inconnu", "desactive", "achat")
VIDES = {"de", "du", "des", "la", "le", "les", "et", "en", "pour", "avec", "sans", "the", "and", "for", "with",
         "pcs", "piece", "pieces", "set", "type", "model"}
PROMPT_CHOIX = (
    "A line of our import order must be linked to an existing item of our catalogue. Given the line (French name, "
    "translated name, supplier's description) and candidate items (code, name, group), answer JSON only: "
    "{\"item_code\": \"<code of the SAME product, or null>\", \"raison\": \"<short reason in French>\"}. Only the same "
    "product: same size, voltage, model and capacity; null when unsure."
)
PROMPT_CODE = (
    "Propose the item code of a NEW product of an item group, in the same style as the existing codes of that group "
    "(prefixes, separators, letters / numbers, case). Answer JSON only: {\"code\": \"<new code>\"}. The code must not "
    "be one of the existing codes; short, no spaces."
)


# --------------------------------------------------------------------------- pur

def _sans_accents(s) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(s or "")) if not unicodedata.combining(c))


def norm(s) -> str:
    """PURE. « Contrôleur osmoseur AR05-A, 24 V » → « controleur osmoseur ar05 a 24v » : un nombre et son unité
    collés (« 6 W » = « 6w », « 2,8 G » = « 2.8g » écrit « 28g »), pour que les deux côtés se lisent pareil."""
    t = _sans_accents(s).lower()
    t = re.sub(r"(\d)[,.](\d)", r"\1\2", t)
    t = re.sub(r"(\d)\s*(w|v|l|g|gpd|lph|mm|cm|bar|psi|um|µm|m)\b", r"\1\2", t)
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def mots(s) -> set[str]:
    """PURE. Les mots qui comptent : 3 lettres et plus, ou porteurs d'un chiffre (6w, 2 8, ar05)."""
    return {m for m in norm(s).split() if m not in VIDES and (len(m) >= 3 or re.search(r"\d", m))}


def classer(noms, candidats, limite=5, seuil=0.3) -> list[dict]:
    """PURE. Les articles existants qui ressemblent le plus à une ligne. `noms` : désignations de la ligne (nom,
    traduction, description du fournisseur) ; `candidats` : [{item_code, item_name, …}]. Note (le meilleur des noms
    de la ligne) = 40 % ressemblance des textes + 40 % part des mots de la ligne retrouvés dans l'article + 20 % si
    l'article a le PREMIER mot de la ligne — en français, ce qu'est le produit (« Contrôleur …», « Lampe …») : un
    contrôleur « Ecopurium Compact+ » n'est pas un osmoseur Compact+ ecoPurium."""
    noms = [n for n in (noms or []) if norm(n)]
    out = []
    for c in candidats or []:
        cible = norm("%s %s" % (c.get("item_name") or "", c.get("item_code") or ""))
        mc = set(cible.split())
        note = 0.0
        for n in noms:
            mn = mots(n)
            commun = len(mn & mc) / len(mn) if mn else 0.0
            tete = next((m for m in norm(n).split() if m in mn), None)
            note = max(note, 0.4 * difflib.SequenceMatcher(None, norm(n), norm(c.get("item_name"))).ratio()
                       + 0.4 * commun + (0.2 if tete and tete in mc else 0.0))
        if note >= seuil:
            out.append({**c, "score": round(note, 3)})
    out.sort(key=lambda x: (-x["score"], x.get("item_code") or ""))
    return out[:limite]


def code_suivant(codes, existants=None) -> str | None:
    """PURE. Sans l'IA : le préfixe le plus courant des codes du groupe (jusqu'au dernier « - ») et la suite de leur
    dernier morceau — lettre suivante (C-TDS-A, C-TDS-B → C-TDS-C) ou nombre suivant (M-6, M-16 → M-17)."""
    existants = {c.upper() for c in (existants if existants is not None else codes) or []}
    par = {}
    for c in codes or []:
        if "-" in c:
            pre, _s, fin = c.rpartition("-")
            par.setdefault(pre, []).append(fin)
    if not par:
        return None
    pre, fins = max(par.items(), key=lambda kv: (len(kv[1]), len(kv[0])))
    nums = [int(f) for f in fins if f.isdigit()]
    lettres = [f.upper() for f in fins if len(f) == 1 and f.isalpha()]
    candidats = []
    if nums and len(nums) >= len(lettres):
        candidats = ["%s-%d" % (pre, n) for n in range(max(nums) + 1, max(nums) + 50)]
    elif lettres:
        candidats = ["%s-%s" % (pre, chr(o)) for o in range(ord(max(lettres)) + 1, ord("Z") + 1)]
    candidats += ["%s-%d" % (pre, n) for n in range(1, 100)]
    return next((c for c in candidats if c.upper() not in existants), None)


def nettoyer_code(code) -> str:
    """PURE. Un code d'article saisi : espaces retirés aux bords, espaces intérieurs en « - »."""
    return re.sub(r"\s+", "-", str(code or "").strip())[:140]


# --------------------------------------------------------------------------- lecture

def _doc(docname):
    return frappe.get_doc(DOCTYPE, docname)


def _portee(doc, conteneur=None, row=None) -> list[dict]:
    """Les lignes concernées : une ligne, celles d'un conteneur du plan, ou toutes celles à commander."""
    from customization_app.lci_observation import qty_retenue
    from customization_app.reception_conteneur import ABANDONNE, _plan, lignes_du_conteneur

    rows = [r.as_dict() for r in doc.articles]
    if row:
        return [r for r in rows if r.name == row]
    if conteneur:
        noms = {l["ligne"] for l in lignes_du_conteneur(rows, cint(conteneur), bool(_plan(doc)))}
        return [r for r in rows if r.name in noms]
    return [r for r in rows if r.get("decision") != ABANDONNE and qty_retenue(r) > EPS]


def _pool(noms, limite=300) -> list[dict]:
    """Articles actifs dont le nom ou le code contient un des mots les plus longs de la ligne."""
    ms = sorted({m for n in noms for m in mots(n)}, key=len, reverse=True)[:8]
    if not ms:
        return []
    conds = " or ".join(["item_name like %s or name like %s"] * len(ms))
    vals = [v for m in ms for v in ("%" + m + "%", "%" + m + "%")]
    return frappe.db.sql("""select name as item_code, item_name, item_group, image, variant_of, has_variants
                            from `tabItem` where disabled = 0 and ({0}) limit {1}""".format(conds, cint(limite)),
                         vals, as_dict=True)


def _noms(r) -> list[str]:
    return [r.get("item_name") or "", r.get("item_name_traduit") or "", r.get("description_fournisseur") or ""]


def _carte_ligne(r) -> dict:
    noms = _noms(r)
    return {"row": r.name, "idx": r.idx, "item_name": r.item_name or "", "item_name_traduit": r.get("item_name_traduit") or "",
            "description": strip_html(r.get("description") or "")[:300], "fournisseur": (r.get("description_fournisseur") or "")[:300],
            "image": r.get("image") or "", "uom": r.get("uom") or "", "item_group": r.get("item_group") or "",
            "qty": flt(r.get("qty_cible")) or flt(r.get("qty")), "volume_unitaire_m3": flt(r.get("volume_unitaire_m3")),
            "inconnu": r.item_code if r.item_code else None,
            "suggestions": [{k: s.get(k) for k in ("item_code", "item_name", "item_group", "image", "score")}
                            for s in classer(noms, _pool(noms))]}


def _ensembles(codes) -> tuple[list, list]:
    from customization_app.reception_conteneur import CHOIX_ENSEMBLE, MACHINE_SEULE, TOUS_COMPOSANTS

    a_choix = frappe.get_meta("Product Bundle").has_field(CHOIX_ENSEMBLE)
    bundles = frappe.get_all("Product Bundle", filters={"new_item_code": ["in", list(codes) or [""]]},
                             fields=["name", "new_item_code"] + ([CHOIX_ENSEMBLE] if a_choix else []))
    osmoseurs, packs = [], []
    noms = {}
    for b in bundles:
        compo = frappe.get_all("Product Bundle Item", filters={"parent": b.name}, fields=["item_code", "qty"], order_by="idx")
        for x in compo:
            noms.setdefault(x.item_code, None)
        noms.setdefault(b.new_item_code, None)
        variante_de = frappe.db.get_value("Item", b.new_item_code, "variant_of")
        e = {"code": b.new_item_code, "composants": [{"item_code": x.item_code, "qty": flt(x.qty)} for x in compo]}
        if variante_de and variante_de in {x.item_code for x in compo}:
            choix = b.get(CHOIX_ENSEMBLE) or ""
            osmoseurs.append({**e, "machine": variante_de, "choix": choix,
                              "effectif": "composants" if choix == TOUS_COMPOSANTS else "machine",
                              "options": [MACHINE_SEULE, TOUS_COMPOSANTS]})
        else:
            packs.append(e)
    if noms:
        for i in frappe.get_all("Item", filters={"name": ["in", list(noms)]}, fields=["name", "item_name"]):
            noms[i.name] = i.item_name
    for e in osmoseurs + packs:
        e["item_name"] = noms.get(e["code"]) or ""
        for x in e["composants"]:
            x["item_name"] = noms.get(x["item_code"]) or ""
    return osmoseurs, packs


def etat(doc, conteneur=None, row=None) -> dict:
    from customization_app.lci_observation import prix_retenu
    from customization_app.reception_conteneur import compositions_detail

    rows = _portee(doc, conteneur, row)
    codes = sorted({r.item_code for r in rows if r.item_code})
    existants = set(frappe.get_all("Item", filters={"name": ["in", codes or [""]]}, pluck="name"))
    sans = [r for r in rows if not r.item_code or r.item_code not in existants]
    _out, details = compositions_detail(codes)
    articles = {}
    for d in details:
        if d["type"] == "inconnu":
            continue
        a = articles.setdefault((d["type"], d["article"]), {"type": d["type"], "article": d["article"], "pour": []})
        if d["pour"] not in a["pour"]:
            a["pour"].append(d["pour"])
    if articles:
        noms = dict(frappe.get_all("Item", filters={"name": ["in", [k[1] for k in articles]]}, fields=["name", "item_name"],
                                   as_list=True))
        for a in articles.values():
            a["item_name"] = noms.get(a["article"]) or ""
    osmoseurs, packs = _ensembles(codes)
    sans_prix = [{"row": r.name, "idx": r.idx, "item_code": r.item_code or "", "item_name": r.item_name or "",
                  "qty": flt(r.get("qty_cible")) or flt(r.qty), "observation": (r.get("observation") or "")[:300],
                  "decision": r.get("decision") or ""}
                 for r in rows if prix_retenu(r) <= 0 and not cint(r.get("gratuit"))]
    cartons = [{"row": r.name, "idx": r.idx, "item_code": r.item_code or "", "item_name": r.item_name or "",
                "qty_par_carton": flt(r.get("qty_par_carton")), "volume_carton_m3": flt(r.get("volume_carton_m3"))}
               for r in rows if flt(r.get("qty_par_carton")) <= 0]
    cartes = [_carte_ligne(r) for r in sans]
    return {"conteneur": cint(conteneur) or None, "row": row, "nb_lignes": len(rows),
            "bloquants": len(cartes) + len(articles),
            "sans_article": cartes, "articles": sorted(articles.values(), key=lambda a: (a["type"], a["article"])),
            "ensembles": osmoseurs, "packs": packs, "sans_prix": sans_prix, "cartons": cartons,
            "groupes": frappe.get_all("Item Group", filters={"is_group": 0}, pluck="name", order_by="name")}


@frappe.whitelist()
def a_regler(docname, conteneur=None, row=None):
    """Le contenu de la fenêtre. N'écrit rien."""
    _guard()
    return etat(_doc(docname), conteneur, row)


@frappe.whitelist()
def compter(docname):
    """Le nombre de problèmes bloquants de toute la liste (bouton « 🔧 À régler (N) »). Rapide : sans suggestions.
    Appelé à chaque ouverture de la fiche : 0 en silence pour un autre utilisateur (pas de « Accès réservé » de plus)."""
    from customization_app.liste_commande_import import ALLOWED_USER
    from customization_app.reception_conteneur import compositions_detail

    if frappe.session.user != ALLOWED_USER:
        return 0

    rows = _portee(_doc(docname))
    codes = sorted({r.item_code for r in rows if r.item_code})
    existants = set(frappe.get_all("Item", filters={"name": ["in", codes or [""]]}, pluck="name"))
    _out, details = compositions_detail(codes)
    return sum(1 for r in rows if not r.item_code or r.item_code not in existants) \
        + len({(d["type"], d["article"]) for d in details if d["type"] != "inconnu"})


@frappe.whitelist()
def suggerer_ia(docname, row):
    """L'IA choisit, parmi les articles qui partagent des mots avec la ligne (et ceux de son groupe), le même produit."""
    _guard()
    from customization_app.liste_commande_import import _chat_json

    r = next((x for x in _doc(docname).articles if x.name == row), None)
    if not r:
        frappe.throw(_("Ligne introuvable."))
    noms = _noms(r)
    pool = {c["item_code"]: c for c in classer(noms, _pool(noms, 600), limite=40, seuil=0)}
    if r.item_group:
        for c in frappe.get_all("Item", filters={"item_group": r.item_group, "disabled": 0},
                                fields=["name as item_code", "item_name", "item_group", "image"], limit=60):
            pool.setdefault(c.item_code, c)
    if not pool:
        return {"item_code": None, "raison": _("Aucun article du catalogue ne partage de mot avec cette ligne.")}
    rep = _chat_json(PROMPT_CHOIX, json.dumps({
        "line": {"name": r.item_name, "translated": r.get("item_name_traduit"), "supplier": (r.get("description_fournisseur") or "")[:400]},
        "candidates": [{"code": c["item_code"], "name": c.get("item_name"), "group": c.get("item_group")} for c in pool.values()],
    }, ensure_ascii=False)) or {}
    code = rep.get("item_code")
    if code not in pool:
        return {"item_code": None, "raison": rep.get("raison") or _("L’IA ne reconnaît aucun article identique.")}
    c = pool[code]
    return {"item_code": code, "item_name": c.get("item_name"), "item_group": c.get("item_group"), "image": c.get("image"),
            "raison": rep.get("raison") or ""}


@frappe.whitelist()
def proposer_code(item_group, designation):
    """Un code dans le style du groupe : l'IA d'abord, sinon la suite des codes existants. Toujours libre."""
    _guard()
    codes = frappe.get_all("Item", filters={"item_group": item_group}, pluck="name", order_by="creation desc", limit=80)
    code = None
    if codes:
        try:
            from customization_app.liste_commande_import import _chat_json

            noms = dict(frappe.get_all("Item", filters={"name": ["in", codes]}, fields=["name", "item_name"], as_list=True))
            rep = _chat_json(PROMPT_CODE, json.dumps({"group": item_group, "new_product": designation,
                                                      "existing": [{"code": c, "name": noms.get(c)} for c in codes]},
                                                     ensure_ascii=False)) or {}
            code = nettoyer_code(rep.get("code"))
        except Exception:
            frappe.log_error(title="LCI régler — code proposé", message=frappe.get_traceback())
    if not code or frappe.db.exists("Item", code):
        code = code_suivant(codes) or code
    base, n = code, 2
    while code and frappe.db.exists("Item", code):
        code, n = "%s-%d" % (base, n), n + 1
    ref = _reference(item_group, designation)
    return {"code": code or "", "reference": ref}


def _reference(item_group, designation) -> str | None:
    """L'article du groupe qui ressemble le plus à la nouvelle désignation : ses réglages (TVA, magasin) servent de
    modèle à la création."""
    cands = frappe.get_all("Item", filters={"item_group": item_group, "disabled": 0, "has_variants": 0},
                           fields=["name as item_code", "item_name"], order_by="modified desc", limit=200)
    if not cands:
        return None
    meilleur = classer([designation], cands, limite=1, seuil=0)
    return (meilleur[0] if meilleur else cands[0])["item_code"]


@frappe.whitelist()
def reference_infos(item_code):
    """Ce que la création reprendra de l'article de référence (affiché dans le formulaire)."""
    _guard()
    if not item_code or not frappe.db.exists("Item", item_code):
        return None
    it = frappe.get_doc("Item", item_code)
    return {"item_code": it.name, "item_name": it.item_name, "stock_uom": it.stock_uom,
            "tva": ", ".join(t.item_tax_template for t in it.taxes if t.item_tax_template),
            "magasin": ", ".join(d.default_warehouse for d in it.item_defaults if d.default_warehouse)}


@frappe.whitelist()
def attributs_modele(modele):
    """Les attributs d'un modèle (has_variants) et leurs valeurs possibles, pour en créer une variante."""
    _guard()
    it = frappe.get_doc("Item", modele)
    if not it.has_variants:
        frappe.throw(_("{0} n’est pas un modèle.").format(modele))
    out = []
    for a in it.attributes:
        att = frappe.get_cached_doc("Item Attribute", a.attribute)
        out.append({"attribute": a.attribute, "numeric": cint(att.numeric_values),
                    "from": flt(att.from_range), "to": flt(att.to_range), "increment": flt(att.increment),
                    "valeurs": [v.attribute_value for v in att.item_attribute_values]})
    return {"modele": it.name, "item_group": it.item_group, "attributs": out}


# --------------------------------------------------------------------------- écriture

def _ligne(doc, row):
    r = next((x for x in doc.articles if x.name == row), None)
    if not r:
        frappe.throw(_("Ligne introuvable dans {0}.").format(doc.name))
    return r


def _enregistrer(doc, message):
    doc.flags.ignore_permissions = True
    doc.save()
    doc.add_comment("Info", message)


@frappe.whitelist(methods=["POST"])
def rattacher(docname, row, item_code):
    """La ligne libre devient une ligne de cet article (son nom et sa photo de la liste restent)."""
    _guard()
    if not item_code or not frappe.db.exists("Item", item_code):
        frappe.throw(_("Article {0} introuvable.").format(item_code))
    doc = _doc(docname)
    r = _ligne(doc, row)
    it = frappe.db.get_value("Item", item_code, ["item_group", "stock_uom", "has_variants"], as_dict=True)
    r.item_code = item_code
    r.item_group = r.item_group or it.item_group
    r.uom = r.uom or it.stock_uom
    _enregistrer(doc, _("🔧 Ligne #{0} « {1} » rattachée à l’article {2}.").format(r.idx, r.item_name or "", item_code))
    return {"row": row, "item_code": item_code}


def _copier_reference(it, ref) -> None:
    for d in ref.item_defaults:
        it.append("item_defaults", {k: d.get(k) for k in ("company", "default_warehouse", "default_price_list",
                                                          "buying_cost_center", "selling_cost_center",
                                                          "expense_account", "income_account")})
    for t in ref.taxes:
        it.append("taxes", {k: t.get(k) for k in ("item_tax_template", "tax_category", "valid_from",
                                                  "minimum_net_rate", "maximum_net_rate")})
    for k in ("valuation_method", "include_item_in_manufacturing", "grant_commission", "is_sales_item",
              "default_material_request_type"):
        if ref.get(k) is not None:
            it.set(k, ref.get(k))


@frappe.whitelist(methods=["POST"])
def creer_article(docname, row, item_code=None, item_name=None, item_group=None, stock_uom=None, reference=None,
                  modele=None, attributs=None):
    """Crée l'article de la ligne et l'y rattache. Article simple : nom, groupe, unité, description, photo et volume de
    la ligne ; TVA, magasin par défaut et réglages copiés de `reference`. Variante : `modele` + `attributs`
    {attribut: valeur}, code et réglages donnés par ERPNext (comme « Créer une variante » de la fiche du modèle).
    Toujours « article d'achat » et de stock, JAMAIS synchronisé au site à la création (à cocher quand la fiche est prête)."""
    _guard()
    doc = _doc(docname)
    r = _ligne(doc, row)
    if r.item_code and frappe.db.exists("Item", r.item_code):
        frappe.throw(_("La ligne #{0} a déjà l’article {1}.").format(r.idx, r.item_code))
    if modele:
        from erpnext.controllers.item_variant import create_variant, get_variant

        args = json.loads(attributs) if isinstance(attributs, str) else (attributs or {})
        if not args or any(v in (None, "") for v in args.values()):
            frappe.throw(_("Choisissez une valeur pour chaque attribut du modèle."))
        deja = get_variant(modele, args)
        if deja:
            frappe.throw(_("Cette variante existe déjà : {0}. Choisissez-la dans les articles existants.").format(deja))
        it = create_variant(modele, args)
        if item_name:
            it.item_name = item_name
    else:
        code = nettoyer_code(item_code)
        if not code:
            frappe.throw(_("Indiquez le code du nouvel article."))
        if frappe.db.exists("Item", code):
            frappe.throw(_("L’article {0} existe déjà : choisissez-le dans les articles existants.").format(code))
        groupe = item_group or r.item_group
        if not groupe or not frappe.db.exists("Item Group", groupe):
            frappe.throw(_("Choisissez le groupe d’article."))
        unite = stock_uom or (r.uom if r.uom and frappe.db.exists("UOM", r.uom) else None)
        ref = frappe.get_doc("Item", reference) if reference and frappe.db.exists("Item", reference) else None
        it = frappe.new_doc("Item")
        it.item_code = code
        it.item_name = (item_name or r.item_name or code)[:140]
        it.item_group = groupe
        it.stock_uom = unite or (ref.stock_uom if ref else None) or frappe.db.get_single_value("Stock Settings", "stock_uom") or "Nos"
        it.description = r.description or it.item_name
        if ref:
            _copier_reference(it, ref)
    it.is_stock_item = 1
    it.is_purchase_item = 1
    if r.image and not it.image:
        it.image = r.image
    if flt(r.volume_unitaire_m3) > 0 and frappe.get_meta("Item").has_field("custom_volume_m3"):
        it.custom_volume_m3 = flt(r.volume_unitaire_m3)
    if frappe.get_meta("Item").has_field("custom_sync_avec_woocommerce"):
        it.custom_sync_avec_woocommerce = 0
    it.insert()
    r.item_code = it.name
    r.item_group = r.item_group or it.item_group
    r.uom = r.uom or it.stock_uom
    _enregistrer(doc, _("🔧 Article {0} créé depuis la ligne #{1} « {2} »{3}.").format(
        it.name, r.idx, r.item_name or "", _(" (variante de {0})").format(modele) if modele else ""))
    return {"row": row, "item_code": it.name, "item_name": it.item_name}


@frappe.whitelist(methods=["POST"])
def regler_article(item_code, action):
    """`achat` : coche « Article d'achat » ; `reactiver` : l'article redevient actif."""
    _guard()
    it = frappe.get_doc("Item", item_code)
    if action == "achat":
        it.is_purchase_item = 1
        msg = _("« Article d’achat » coché depuis la Liste Commande Import (🔧 Régler).")
    elif action == "reactiver":
        it.disabled = 0
        msg = _("Réactivé depuis la Liste Commande Import (🔧 Régler).")
    else:
        frappe.throw(_("Action inconnue."))
    it.save()
    it.add_comment("Info", msg)
    return {"item_code": item_code, "action": action}


@frappe.whitelist(methods=["POST"])
def choix_ensemble(code, choix):
    """Comment l'ensemble `code` se commande à l'import : « Machine seule » ou « Tous les composants » (vide = défaut).
    Mémorisé sur son Product Bundle : vaut pour toutes les listes d'import."""
    _guard()
    from customization_app.reception_conteneur import CHOIX_ENSEMBLE, MACHINE_SEULE, TOUS_COMPOSANTS

    if choix not in ("", MACHINE_SEULE, TOUS_COMPOSANTS):
        frappe.throw(_("Choix inconnu."))
    nom = frappe.db.get_value("Product Bundle", {"new_item_code": code}, "name")
    if not nom:
        frappe.throw(_("{0} n’est pas un ensemble.").format(code))
    b = frappe.get_doc("Product Bundle", nom)
    b.set(CHOIX_ENSEMBLE, choix)
    b.save()
    return {"code": code, "choix": choix}


@frappe.whitelist(methods=["POST"])
def regler_prix(docname, row, prix=None, gratuit=0, abandonner=0):
    """Une ligne sans prix : son prix (celui du fournisseur), « gratuite », ou abandonnée."""
    _guard()
    doc = _doc(docname)
    r = _ligne(doc, row)
    qui = "#{0} {1}".format(r.idx, r.item_code or r.item_name or "")
    if cint(abandonner):
        r.decision = "Abandonné"
        msg = _("🔧 Ligne {0} abandonnée (sans prix).").format(qui)
    elif cint(gratuit):
        r.gratuit = 1
        msg = _("🔧 Ligne {0} : gratuite (à 0 sur la commande d’achat).").format(qui)
    else:
        if flt(prix) <= 0:
            frappe.throw(_("Indiquez un prix, ou choisissez « gratuite »."))
        r.prix_fournisseur = flt(prix)
        r.gratuit = 0
        msg = _("🔧 Ligne {0} : prix fournisseur {1}.").format(qui, flt(prix))
    _enregistrer(doc, msg)
    return {"row": row}


@frappe.whitelist(methods=["POST"])
def regler_cartons(docname, valeurs):
    """Pièces par carton et volume d'un carton, plusieurs lignes à la fois : [{row, qty_par_carton, volume_carton_m3}]."""
    _guard()
    valeurs = json.loads(valeurs) if isinstance(valeurs, str) else (valeurs or [])
    doc = _doc(docname)
    fiches = {r.name: r for r in doc.articles}
    n = 0
    for v in valeurs:
        r = fiches.get(v.get("row"))
        if not r:
            continue
        q, vol = flt(v.get("qty_par_carton")), flt(v.get("volume_carton_m3"))
        if q > 0:
            r.qty_par_carton = q
            n += 1
        if vol > 0:
            r.volume_carton_m3 = vol
    if n:
        _enregistrer(doc, _("🔧 Pièces par carton saisies sur {0} ligne(s).").format(n))
    return {"lignes": n}
