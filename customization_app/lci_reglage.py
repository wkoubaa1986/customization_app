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
import html as html_lib
import json
import os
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


def meme_groupe(base, adds, groupes) -> list[dict]:
    """PURE. Un additionnel du même groupe qu'une pièce de l'ensemble mais d'un autre code (M-80-V en plus d'un ensemble
    qui a déjà sa membrane M-50-HF) : le carton en contient-il vraiment deux ? [{ensemble, en_plus, groupe}]."""
    out = []
    for b in base:
        for a in adds:
            g = groupes.get(a)
            if a != b and a not in base and g and g == groupes.get(b):
                out.append({"ensemble": b, "en_plus": a, "groupe": g})
    return out


def _commande(doc, rows, conteneur=None) -> list[dict]:
    """« Ce qu'on commande » : une carte par ligne dont la commande d'achat n'est pas son seul article — un ensemble
    (machine seule, tous les composants, sur mesure) et / ou des additionnels (SP-M + membrane + robinet) — avec, pour
    une unité, chaque article commandé, d'où il vient, son prix réparti (devise de la liste) et la quantité totale ;
    les pièces de l'ensemble qui ne sont pas commandées (prises dans le stock à la vente)."""
    from customization_app.reception_conteneur import (CHOIX_ENSEMBLE, COMPOSITION_IMPORT, MACHINE_SEULE, SUR_MESURE,
                                                        TOUS_COMPOSANTS, _plan, composition_sur_mesure,
                                                        compositions_lignes, lignes_du_conteneur, repartir_prix)

    plan = bool(_plan(doc))
    lignes = lignes_du_conteneur(rows, cint(conteneur), plan) if conteneur else lignes_du_conteneur(rows, 1, False)
    compositions_lignes(lignes)
    codes = sorted({l["item_code"] for l in lignes if l.get("composition")})
    meta = frappe.get_meta("Product Bundle")
    champs = ["name", "new_item_code"] + [f for f in (CHOIX_ENSEMBLE, COMPOSITION_IMPORT) if meta.has_field(f)]
    bundles = {b.new_item_code: b for b in frappe.get_all("Product Bundle", filters={"new_item_code": ["in", codes or [""]]},
                                                          fields=champs)}
    pieces = {}
    for b in bundles.values():
        pieces[b.new_item_code] = frappe.get_all("Product Bundle Item", filters={"parent": b.name},
                                                 fields=["item_code", "qty"], order_by="idx")
    tous = set(codes) | {x.item_code for v in pieces.values() for x in v} \
        | {a for l in lignes if l.get("composition") for a, _q, _w in l["composition"]}
    fiches = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", list(tous) or [""]]},
                                                fields=["name", "item_name", "item_group", "variant_of"])}
    nom = lambda a: (fiches.get(a) or {}).get("item_name") or ""
    groupes = {a: f.item_group for a, f in fiches.items()}
    par_ligne = {r.name: r for r in rows}
    precision = frappe.get_precision("Purchase Order Item", "rate") or 3
    out = []
    for l in lignes:
        comp = l.get("composition")
        if not comp:
            continue
        code, b = l["item_code"], bundles.get(l["item_code"])
        adds = [a for a, _q in l.get("adds") or []]
        if not b and not adds:
            continue
        ensemble = None
        base = [code]
        if b:
            compo = pieces.get(code) or []
            machine = (fiches.get(code) or {}).get("variant_of")
            machine = machine if machine in {x.item_code for x in compo} else None
            choix = b.get(CHOIX_ENSEMBLE) or ""
            sur_mesure = composition_sur_mesure(b.get(COMPOSITION_IMPORT))
            if choix == SUR_MESURE and sur_mesure:
                effectif, base = "sur_mesure", [a for a, _q in sur_mesure]
            elif machine and choix != TOUS_COMPOSANTS:
                effectif, base = "machine", [machine]
            else:
                effectif, base = "composants", [x.item_code for x in compo]
            ensemble = {"code": code, "machine": machine, "choix": choix, "effectif": effectif,
                        "options": ([MACHINE_SEULE] if machine else []) + [TOUS_COMPOSANTS, SUR_MESURE],
                        "composants": [{"item_code": x.item_code, "qty": flt(x.qty), "item_name": nom(x.item_code)} for x in compo],
                        "sur_mesure": [{"item_code": a, "qty": q, "item_name": nom(a)} for a, q in sur_mesure],
                        "hors_commande": [{"item_code": x.item_code, "qty": flt(x.qty), "item_name": nom(x.item_code)}
                                          for x in compo if x.item_code not in {a for a, _q, _w in comp}]}
        prix = repartir_prix(l["rate"], comp, precision) if len(comp) > 1 else [flt(l["rate"])]
        origines = []
        for a, _q, _w in comp:
            if a in base and a in adds:
                origines.append("les_deux")
            elif a in base:
                origines.append({"machine": "machine", "sur_mesure": "sur_mesure", "composants": "ensemble"}.get(
                    ensemble["effectif"]) if ensemble else "article")
            else:
                origines.append("en_plus")
        r = par_ligne.get(l["ligne"]) or {}
        out.append({"row": l["ligne"], "idx": r.get("idx"), "item_code": code, "item_name": r.get("item_name") or nom(code),
                    "qty": l["qty"], "rate": flt(l["rate"]), "gratuit": l["gratuit"], "qte_par_carton": l["qte_par_carton"],
                    "ensemble": ensemble,
                    "adds": [{"item_code": a, "qty": q, "item_name": nom(a)} for a, q in l.get("adds") or []],
                    "lignes": [{"item_code": a, "item_name": nom(a), "item_group": groupes.get(a) or "", "qty": q,
                                "origine": o, "prix": p, "total": flt(flt(l["qty"]) * flt(q), 6)}
                               for (a, q, _w), o, p in zip(comp, origines, prix)],
                    "sans_poids": [a for a, _q, w in comp if flt(w) <= 0] if len(comp) > 1 else [],
                    "alertes": [{**x, "genre": "double"} for x in meme_groupe(
                                    [a for a in base if a in {y for y, _q, _w in comp}], adds, groupes)]
                               + [{**x, "genre": "vente"} for x in meme_groupe(
                                    [y["item_code"] for y in (ensemble or {}).get("hors_commande") or []], adds, groupes)]})
    return sorted(out, key=lambda c: cint(c["idx"]))


def _details(rows) -> list[dict]:
    """Ce qui empêche de commander les articles des lignes et leurs additionnels (`compositions_lignes`)."""
    from customization_app.reception_conteneur import adds_de, compositions_lignes

    lignes = [{"ligne": r.name, "item_code": r.item_code or None, "adds": adds_de(r)} for r in rows]
    return compositions_lignes(lignes)[1]


def etat(doc, conteneur=None, row=None) -> dict:
    from customization_app.lci_observation import prix_retenu

    rows = _portee(doc, conteneur, row)
    codes = sorted({r.item_code for r in rows if r.item_code})
    existants = set(frappe.get_all("Item", filters={"name": ["in", codes or [""]]}, pluck="name"))
    sans = [r for r in rows if not r.item_code or r.item_code not in existants]
    details = _details(rows)
    articles = {}
    for d in details:
        if d["type"] == "inconnu" and d["article"] in codes:
            continue
        a = articles.setdefault((d["type"], d["article"]), {"type": d["type"], "article": d["article"], "pour": []})
        if d["pour"] not in a["pour"]:
            a["pour"].append(d["pour"])
    if articles:
        noms = dict(frappe.get_all("Item", filters={"name": ["in", [k[1] for k in articles]]}, fields=["name", "item_name"],
                                   as_list=True))
        for a in articles.values():
            a["item_name"] = noms.get(a["article"]) or ""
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
            "commande": _commande(doc, rows, conteneur), "sans_prix": sans_prix, "cartons": cartons,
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

    if frappe.session.user != ALLOWED_USER:
        return 0

    rows = _portee(_doc(docname))
    codes = sorted({r.item_code for r in rows if r.item_code})
    existants = set(frappe.get_all("Item", filters={"name": ["in", codes or [""]]}, pluck="name"))
    return sum(1 for r in rows if not r.item_code or r.item_code not in existants) \
        + len({(d["type"], d["article"]) for d in _details(rows) if d["type"] != "inconnu" or d["article"] not in codes})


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
                  modele=None, attributs=None, brand=None, description=None):
    """Crée l'article de la ligne et l'y rattache. Article simple : nom, groupe, unité, description, photo et volume de
    la ligne ; TVA, magasin par défaut et réglages copiés de `reference`. Variante : `modele` + `attributs`
    {attribut: valeur}, code et réglages donnés par ERPNext (comme « Créer une variante » de la fiche du modèle).
    `brand` (Marque) et `description` saisies dans le formulaire (description vide = celle de la ligne).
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
    if brand:
        if not frappe.db.exists("Brand", brand):
            frappe.throw(_("La marque {0} n’existe pas.").format(brand))
        it.brand = brand
    if strip_html(description or "").strip():
        it.description = description
    it.is_stock_item = 1
    it.is_purchase_item = 1
    if r.image and not it.image:
        it.image = r.image
    if flt(r.volume_unitaire_m3) > 0 and frappe.get_meta("Item").has_field("custom_volume_m3"):
        it.custom_volume_m3 = flt(r.volume_unitaire_m3)
    if frappe.get_meta("Item").has_field("custom_sync_avec_woocommerce"):
        it.custom_sync_avec_woocommerce = 0
    if frappe.get_meta("Item").has_field("custom_generate_seo"):
        it.custom_generate_seo = 1           # textes du site rédigés par le circuit des fiches à la mise en ligne
    it.insert()
    r.item_code = it.name
    r.item_group = r.item_group or it.item_group
    r.uom = r.uom or it.stock_uom
    _enregistrer(doc, _("🔧 Article {0} créé depuis la ligne #{1} « {2} »{3}.").format(
        it.name, r.idx, r.item_name or "", _(" (variante de {0})").format(modele) if modele else ""))
    return {"row": row, "item_code": it.name, "item_name": it.item_name}


# Description du nouvel article « avec les mêmes skills que les descriptions de mes articles » (09/12/2026) : le circuit
# des fiches du catalogue (woocommerce_fusion, content_enrichment) — la photo lue par l'IA (marque, modèle, texte de
# l'étiquette, caractéristiques), puis la fiche technique cherchée sur internet — et un paragraphe court et factuel
# comme celui des fiches (VT-5 : « Réservoir hydropneumatique vertical pour… Capacité 5 L, pression maximale… »).
# Les textes du site (courte, longue, SEO) restent ceux de ce circuit : « Generate SEO » est coché à la création.
PROMPT_FICHE = (
    "Tu rédiges la DESCRIPTION de la fiche article ERPNext d'un NOUVEL article d'AquaWorld (traitement de l'eau, "
    "Tunisie), comme les fiches de son catalogue : UN paragraphe court et factuel, en français, 2 à 4 phrases, sans "
    "titre, sans puces, sans HTML, sans ton commercial. D'abord ce que c'est et à quoi il sert, puis ses "
    "caractéristiques chiffrées (capacité, débit, pression, température, dimensions, matière, raccordement, tension, "
    "puissance…) en unités SI, avec l'équivalent usuel entre parenthèses quand il est courant (psi, gallons, pouces). "
    "Exemple de style : « Réservoir hydropneumatique vertical pour systèmes de surpression et pompes domestiques. "
    "Capacité 5 L, pression maximale 5–8 bar (72.5–116 psi), température maximale 99°C. Cuve en acier carbone avec "
    "membrane EPDM/Butyl. Raccordement G1\". » Sources, par ordre de confiance : 1) `ligne` (la ligne de la commande "
    "d'import : c'est le produit réellement commandé) ; 2) `photo` (ce que l'IA a lu sur sa photo) ; 3) `internet` "
    "(fiche trouvée en ligne : elle peut décrire un produit voisin, ne garde que ce qui concorde avec la ligne). "
    "N'invente rien : une valeur incertaine est omise ; jamais de conditionnel ni de « si… », « environ » seulement pour "
    "une conversion. Pas de couleur ni d'aspect visuel (bouchon, teinte) : seulement ce qui sert à choisir ou installer "
    "l'article. Dans ce métier, « G » après un nombre est un gallon américain (3,785 L : 2,8 G ≈ 10,6 L). `exemple_de_style` (s'il est donné) est la description d'un "
    "article proche du catalogue : suis son style, jamais ses valeurs. Réponds en JSON : "
    "{\"description\": \"...\", \"marque\": \"<marque du produit si elle est sûre, sinon vide>\"}"
)
PREFIXE_DESC = "lci_regler_desc:"
DUREE_DESC = 3600


def _images_ligne(r) -> list[str]:
    """La photo de la ligne, comme le circuit des fiches les envoie à l'IA : adresse publique, sinon le fichier en
    data: URL."""
    url = (r.get("image") or "").strip()
    if not url:
        return []
    if url.lower().startswith(("http://", "https://", "data:")):
        return [url]
    from woocommerce_fusion.integrations.content_enrichment import ItemGroupClassifier as IGC

    chemin = IGC._file_url_to_path(url)
    if chemin and os.path.exists(chemin):
        return [IGC._to_data_url(chemin)]
    return []


def description_comme_mes_fiches(r, item_name=None, item_group=None, brand=None, reference=None, progres=None) -> dict:
    """La description d'un nouvel article par le circuit des fiches : photo → internet → paragraphe. {description,
    marque, sources}. Sans woocommerce_fusion : le paragraphe d'après la ligne seulement."""
    from customization_app.liste_commande_import import _chat_json

    progres = progres or (lambda etape: None)
    nom = item_name or r.item_name or ""
    texte_ligne = " · ".join(x for x in (strip_html(r.get("description") or "")[:800],
                                         strip_html(r.get("description_fournisseur") or "")[:800]) if x.strip())
    identite, web = {}, {}
    try:
        from woocommerce_fusion.integrations import content_enrichment as CE
    except ImportError:
        CE = None
    if CE:
        client = CE._get_openai_client()
        images = _images_ligne(r)
        if images:
            progres("photo")
            try:
                identite = CE._extract_description_from_images(client, CE._read_openai_model(), images, [nom, texte_ligne]) or {}
            except Exception:
                frappe.log_error(title="LCI régler — photo lue par l'IA", message=frappe.get_traceback())
        progres("internet")
        jetons, vus = [], set()
        for t in [brand or identite.get("brand"), identite.get("model"), r.get("item_name_traduit"), nom,
                  strip_html(r.get("description_fournisseur") or "")[:200], (identite.get("description") or "")[:200],
                  *[('"%s"' % k if " " in str(k) else str(k)) for k in (identite.get("keywords") or [])[:4]]]:
            t = (t or "").strip()
            if t and t.lower() not in vus:
                jetons.append(t)
                vus.add(t.lower())
        web = CE._openai_web_search_specs(" ".join(jetons), web_model=CE.modele_etape("web_search_model"), language="fr",
                                          specifications=identite.get("specifications") or {}, client=client) or {}
    progres("redaction")
    exemple = ""
    if reference and frappe.db.exists("Item", reference):
        exemple = strip_html(frappe.db.get_value("Item", reference, "description") or "")[:800]
    rep = _chat_json(PROMPT_FICHE, json.dumps({
        "ligne": {"designation": nom, "traduction": r.get("item_name_traduit") or "", "groupe": item_group or r.item_group or "",
                  "marque": brand or "", "texte": texte_ligne},
        "photo": {k: identite.get(k) for k in ("brand", "model", "label_text", "description", "specifications") if identite.get(k)},
        "internet": web.get("bullets") or [],
        "exemple_de_style": exemple if len(exemple) > 60 else "",
    }, ensure_ascii=False)) or {}
    # seules les vraies balises partent : « pression < 6 bar, température > 4 °C » reste entier
    texte = re.sub(r"\s+", " ", re.sub(r"</?[A-Za-z][^<>]*>", " ", str(rep.get("description") or ""))).strip() \
        if isinstance(rep, dict) else ""
    if not texte:
        frappe.throw(_("L’IA n’a pas proposé de description : écrivez-la, ou réessayez."))
    marque = str(rep.get("marque") or identite.get("brand") or "").strip()
    marque = frappe.db.get_value("Brand", {"name": marque}, "name") if marque else None
    return {"description": html_lib.escape(texte), "marque": marque or "", "sources": (web.get("sources") or [])[:6],
            "photo": bool(identite), "internet": bool(web.get("bullets"))}


@frappe.whitelist(methods=["POST"])
def rediger_description(docname, row, item_name=None, item_group=None, brand=None, reference=None):
    """Bouton « ✨ » du formulaire du nouvel article : la rédaction (photo, internet : jusqu'à 1 à 2 min) tourne en
    tâche de fond ; le navigateur suit `etat_description`. N'écrit rien : le texte revient dans le champ, à relire."""
    _guard()
    _ligne(_doc(docname), row)
    cle = "%s%s:%s" % (PREFIXE_DESC, row, frappe.generate_hash(length=10))
    frappe.cache().set_value(cle, {"etat": "en attente"}, expires_in_sec=DUREE_DESC)
    frappe.enqueue("customization_app.lci_reglage.job_description", queue="long", timeout=900, docname=docname, row=row,
                   item_name=item_name, item_group=item_group, brand=brand, reference=reference, cle=cle)
    return {"cle": cle}


@frappe.whitelist()
def etat_description(cle):
    _guard()
    if not str(cle or "").startswith(PREFIXE_DESC):
        frappe.throw(_("Clé de suivi inconnue."))
    return frappe.cache().get_value(cle) or {"etat": "inconnu"}


def job_description(docname, row, cle, item_name=None, item_group=None, brand=None, reference=None):
    def progres(etape):
        frappe.cache().set_value(cle, {"etat": "en cours", "etape": etape}, expires_in_sec=DUREE_DESC)

    try:
        _guard()
        r = _ligne(_doc(docname), row)
        res = description_comme_mes_fiches(r, item_name, item_group, brand, reference, progres)
        frappe.cache().set_value(cle, {"etat": "termine", "resultat": res}, expires_in_sec=DUREE_DESC)
    except Exception as e:
        frappe.cache().set_value(cle, {"etat": "echec", "erreur": strip_html(str(e))[:500]}, expires_in_sec=DUREE_DESC)
        frappe.log_error(title="LCI régler — description", message=frappe.get_traceback())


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


def _bundle(code):
    nom = frappe.db.get_value("Product Bundle", {"new_item_code": code}, "name")
    if not nom:
        frappe.throw(_("{0} n’est pas un ensemble.").format(code))
    b = frappe.get_doc("Product Bundle", nom)
    b.flags.ignore_permissions = True
    return b


@frappe.whitelist(methods=["POST"])
def choix_ensemble(code, choix):
    """Comment l'ensemble `code` se commande à l'import : « Machine seule », « Tous les composants » ou « Sur mesure »
    (la composition déjà saisie, `modifier_composition`) ; vide = défaut. Mémorisé sur son Product Bundle : vaut pour
    toutes les listes d'import."""
    _guard()
    from customization_app.reception_conteneur import (CHOIX_ENSEMBLE, COMPOSITION_IMPORT, MACHINE_SEULE, SUR_MESURE,
                                                        TOUS_COMPOSANTS, composition_sur_mesure)

    if choix not in ("", MACHINE_SEULE, TOUS_COMPOSANTS, SUR_MESURE):
        frappe.throw(_("Choix inconnu."))
    b = _bundle(code)
    if choix == SUR_MESURE and not composition_sur_mesure(b.get(COMPOSITION_IMPORT)):
        frappe.throw(_("Saisissez d’abord ce que contient le carton (✏️ Modifier)."))
    b.set(CHOIX_ENSEMBLE, choix)
    b.save()
    return {"code": code, "choix": choix}


def _lire(valeurs) -> list[tuple]:
    """[{item_code, qty}] (JSON) → [(article, quantité)] : doublons additionnés, quantités nulles retirées."""
    brut = json.loads(valeurs) if isinstance(valeurs, str) else (valeurs or [])
    somme = {}
    for x in brut or []:
        a = (x.get("item_code") or "").strip()
        if a and flt(x.get("qty")) > EPS:
            somme[a] = somme.get(a, 0.0) + flt(x.get("qty"))
    return list(somme.items())


def _verifier(codes, ensemble: bool) -> None:
    """Des articles qu'on peut recevoir en stock : existants, actifs, de stock ; dans un ensemble « sur mesure », pas un
    autre ensemble (il ne serait pas décomposé). Un modèle est accepté : les machines (AP-M, AP-C…) sont des modèles
    tenus en stock et achetés tels quels (get_item_details.py lève l'interdiction d'ERPNext)."""
    fiches = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", list(codes) or [""]]},
                                                fields=["name", "disabled", "is_stock_item"])}
    bundles = set(frappe.get_all("Product Bundle", filters={"new_item_code": ["in", list(codes) or [""]]},
                                 pluck="new_item_code"))
    for a in codes:
        f = fiches.get(a)
        if not f:
            frappe.throw(_("Article {0} introuvable.").format(a))
        if f.disabled:
            frappe.throw(_("{0} est désactivé.").format(a))
        if ensemble and a in bundles:
            frappe.throw(_("{0} est lui-même un ensemble : mettez ses pièces.").format(a))
        if not f.is_stock_item and a not in bundles:
            frappe.throw(_("{0} n’est pas un article de stock.").format(a))


def _texte(paires) -> str:
    return " + ".join("{0:g} × {1}".format(flt(q, 3), a) for a, q in paires) or "—"


@frappe.whitelist(methods=["POST"])
def modifier_composition(docname, row, ensemble=None, additionnels=None):
    """Ce que contient le carton d'une ligne. `ensemble` [{item_code, qty}] : la composition « Sur mesure » de son
    ensemble, mémorisée sur le Product Bundle (toutes les listes). `additionnels` [{item_code, qty}] : ce que le
    fournisseur met EN PLUS dans le carton, pour cette liste (champ `articles_additionnels` de la ligne : les
    additionnels gardés conservent leurs traductions et leur marque ; ceux sans article du catalogue restent).
    Absent (None) = inchangé."""
    _guard()
    from customization_app.reception_conteneur import (CHOIX_ENSEMBLE, COMPOSITION_IMPORT, SUR_MESURE, adds_de,
                                                        composition_sur_mesure)

    doc = _doc(docname)
    r = _ligne(doc, row)
    if not r.item_code:
        frappe.throw(_("La ligne #{0} n’a pas d’article.").format(r.idx))
    faits = []
    if ensemble is not None:
        voulu = _lire(ensemble)
        if not voulu:
            frappe.throw(_("Le carton ne peut pas être vide : mettez au moins la machine."))
        _verifier([a for a, _q in voulu], ensemble=True)
        b = _bundle(r.item_code)
        avant = composition_sur_mesure(b.get(COMPOSITION_IMPORT)) if b.get(CHOIX_ENSEMBLE) == SUR_MESURE else None
        if avant != voulu:
            b.set(COMPOSITION_IMPORT, json.dumps([{"item_code": a, "qty": q} for a, q in voulu], ensure_ascii=False))
            b.set(CHOIX_ENSEMBLE, SUR_MESURE)
            b.save()
            b.add_comment("Info", _("🔧 Commandé à l’import sur mesure : {0} (liste {1}).").format(_texte(voulu), doc.name))
            faits.append(_("ensemble {0} sur mesure : {1}").format(r.item_code, _texte(voulu)))
    if additionnels is not None:
        voulu = _lire(additionnels)
        _verifier([a for a, _q in voulu], ensemble=False)
        if voulu != adds_de(r):
            try:
                anciens = json.loads(r.articles_additionnels or "[]") or []
            except Exception:
                anciens = []
            par_code = {a.get("item_code"): a for a in anciens if isinstance(a, dict) and a.get("item_code")}
            libres = [a for a in anciens if isinstance(a, dict) and not a.get("item_code")]
            infos = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", [a for a, _q in voulu] or [""]]},
                                                       fields=["name", "item_name", "brand", "stock_uom", "image",
                                                               "custom_volume_m3"])}
            liste = []
            for a, q in voulu:
                e = dict(par_code.get(a) or {})
                if not e:
                    i = infos[a]
                    e = {"item_code": a, "item_name": i.item_name or a, "brand": i.brand or "", "uom": i.stock_uom or "",
                         "image": i.image or "", "volume_unitaire_m3": flt(i.get("custom_volume_m3"))}
                e["qty_par_pack"] = q
                liste.append(e)
            liste += libres
            r.articles_additionnels = json.dumps(liste, ensure_ascii=False) if liste else ""
            doc.flags.ignore_permissions = True
            doc.save()                                    # recalcule le volume de la ligne
            faits.append(_("en plus dans le carton : {0}").format(_texte(voulu)))
    if faits:
        doc.add_comment("Info", _("🔧 Ligne #{0} {1} — {2}.").format(r.idx, r.item_code, " ; ".join(faits)))
    return {"row": row, "faits": faits}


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
