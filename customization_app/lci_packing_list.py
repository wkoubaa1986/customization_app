"""Packing list du fournisseur → répartition en conteneurs d'une « Liste Commande Import » (demande du 09/12/2026).

Ses mots : « dans répartition conteneur, est-ce qu'il y a moyen d'ajuster directement par rapport à la packing list du
fournisseur ? en utilisant l'IA par exemple ? » ; « généralement c'est un PDF que je reçois » ; « vas-y implémente ».

1. LECTURE (`lire_fichier`, en tâche de fond) : chaque page du PDF est lue par le modèle vision (AI Settings), avec le
   texte de la page quand il en a un (pour les chiffres exacts) → conteneurs (n°, scellé, gabarit) et lignes (marque,
   code, désignation, quantité, cartons, pièces par carton, m³, poids). Un Excel est lu en texte. Les totaux sont
   écartés ; une ligne sans conteneur prend celui d'au-dessus (en-tête de tableau, page précédente).
2. RAPPROCHEMENT (`apparier`) : la marque des cartons = NOTRE code article (lci_marquage) → code ou marque trouvé dans
   la ligne ; sinon désignation quasi identique ; sinon l'IA. Corrigeable ligne à ligne dans l'aperçu.
3. APERÇU (`apercu`, rien n'est écrit) : chaque conteneur de la packing list → un conteneur du plan (par défaut le
   premier qui n'a pas encore la sienne) ; par ligne : prévu / chargé / écart. La packing list FAIT FOI pour ses
   conteneurs : une ligne moins chargée que prévu laisse un reliquat qui passe au conteneur suivant pas encore chargé
   — un conteneur de plus s'il n'y en a pas — ou, au choix, que le fournisseur n'enverra pas (la quantité retenue
   descend au chargé) ; une ligne chargée en avance est retirée des conteneurs suivants ; chargée au-delà de la
   quantité commandée, sa quantité retenue est portée au chargé (le fournisseur facturera le chargé). La somme des
   parts d'une ligne reste toujours égale à sa quantité retenue (sinon validate la réaligne sur le dernier conteneur).
4. APPLICATION (`appliquer`) : parts des lignes, quantité par carton et volume du carton (le volume unitaire s'en
   déduit), n° de conteneur / scellé / fichier sur le plan ; la commande d'achat du conteneur en BROUILLON est refaite
   aux quantités chargées ; VALIDÉE, ses écarts sont signalés en commentaire, rien n'y est modifié.
"""

from __future__ import annotations

import difflib
import json
import re
from collections import Counter

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime

from customization_app.liste_commande_import import DOCTYPE, _guard

EPS = 1e-6
MAX_PAGES = 20
DPI = 170
PREFIXE = "lci_pl:"
DUREE_ETAT = 3600
SANS_CONTENEUR = "Packing list"
GABARITS = {"20": "20'", "40": "40'", "40HC": "40' HC", "40HQ": "40' HC", "45HC": "45' HC", "45HQ": "45' HC"}

PROMPT_PAGE = (
    "You read ONE page of a supplier's PACKING LIST (export of water-treatment goods). Return JSON only: "
    "{\"containers\": [{\"label\": \"<container number as printed, e.g. MSKU1234567, or the container heading>\", "
    "\"seal\": \"<seal number or empty>\", \"type\": \"<20GP | 40GP | 40HQ | 45HQ or empty>\"}], "
    "\"rows\": [{\"container\": \"<label of the container this row is loaded in, empty if the page does not say>\", "
    "\"marks\": \"<shipping marks of the row>\", \"code\": \"<item or model number>\", \"description\": \"<description>\", "
    "\"quantity\": <total pieces or sets of the row>, \"cartons\": <number of cartons or packages>, "
    "\"per_carton\": <pieces per carton>, \"cbm\": <total volume of the row in m3>, \"gross_kg\": <total gross weight>}]}. "
    "Rules: one entry per product line, in page order; skip TOTAL, SUBTOTAL and repeated header lines; copy numbers "
    "exactly as printed (the text layer given with the image has the exact digits); when only carton dimensions are "
    "given, cbm = cartons x length x width x height in m3; use null when a value is absent; when the page shows which "
    "container a line is loaded in (a column, or a heading such as \"Container No.: MSKU1234567\" above the table), "
    "put that label in container."
)
PROMPT_APPARIEMENT = (
    "Match each line of a supplier's packing list to the line of OUR import order it ships. The shipping mark printed "
    "on the cartons is normally OUR item code. Our lines give: id, code, mark, name (French), translated "
    "name, the supplier's own description. Two of our lines may share a code or a mark: then the description decides. Answer JSON only: {\"matches\": [{\"pl\": <packing list index>, \"line\": \"<our line "
    "id or null>\"}]}. Use null when no line is clearly the same product; never guess between two sizes or models."
)


# --------------------------------------------------------------------------- pur

def nombre(v) -> float:
    """PURE. « 1,250 », « 1.250,5 », « 12 CTNS », 3 → nombre (0 sinon)."""
    if v is None or isinstance(v, bool):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d,.\-]", "", str(v))
    if not s or s in "-.,":
        return 0.0
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif "," in s:
        ent, _sep, dec = s.rpartition(",")
        s = s.replace(",", "") if len(dec) == 3 and ent else s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _texte(v) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def cle_conteneur(label) -> str:
    """PURE. « Container No.: MSKU 123456-7 » → « MSKU1234567 » ; un intitulé sans numéro reste lisible."""
    t = _texte(label).upper()
    m = re.search(r"\b([A-Z]{4})\s*-?\s*(\d{6})\s*-?\s*(\d)\b", t)
    if m:
        return "".join(m.groups())
    t = re.sub(r"^(CONTAINER|CNTR|CONTENEUR)\s*(NO\.?|N°|#)?\s*[:.]?\s*", "", t).strip()
    return t[:40]


def gabarit(t) -> str | None:
    """PURE. « 40HQ », « 40' HC », « 40 GP » → un gabarit du plan (lci_conteneurs.TYPES)."""
    t = re.sub(r"[^0-9A-Z]", "", str(t or "").upper()).replace("GP", "").replace("DV", "")
    return GABARITS.get(t)


def normaliser_lecture(pages) -> dict:
    """PURE. Les réponses page par page → {conteneurs: [{cle, numero, scelle, type}], lignes: [...]}. Une ligne sans
    conteneur prend le dernier vu (même page ou précédente) ; sans aucun conteneur dans le document, un seul groupe.
    Les lignes sans quantité, ou sans code, marque ni désignation (totaux), sont écartées."""
    conteneurs, lignes, courant = {}, [], None
    for no_page, p in enumerate(pages or [], 1):
        p = p if isinstance(p, dict) else {}
        for c in p.get("containers") or []:
            if not isinstance(c, dict):
                continue
            k = cle_conteneur(c.get("label"))
            if not k:
                continue
            info = conteneurs.setdefault(k, {"cle": k, "numero": k if re.match(r"^[A-Z]{4}\d{7}$", k) else "",
                                             "scelle": "", "type": None})
            info["scelle"] = info["scelle"] or _texte(c.get("seal"))[:30]
            info["type"] = info["type"] or gabarit(c.get("type"))
            if courant is None:
                courant = k
        for r in p.get("rows") or []:
            if not isinstance(r, dict):
                continue
            k = cle_conteneur(r.get("container"))
            if k:
                courant = k
                conteneurs.setdefault(k, {"cle": k, "numero": k if re.match(r"^[A-Z]{4}\d{7}$", k) else "",
                                          "scelle": "", "type": None})
            qty = nombre(r.get("quantity"))
            marque, code, desig = _texte(r.get("marks")), _texte(r.get("code")), _texte(r.get("description"))
            if qty <= 0 or not (marque or code or desig) or re.match(r"^(SUB)?TOTAL\b", (desig or code).upper()):
                continue
            lignes.append({"i": len(lignes), "page": no_page, "conteneur": courant or SANS_CONTENEUR,
                           "marque": marque[:140], "code": code[:80], "designation": desig[:300], "qty": qty,
                           "cartons": nombre(r.get("cartons")), "par_carton": nombre(r.get("per_carton")),
                           "cbm": nombre(r.get("cbm")), "poids": nombre(r.get("gross_kg"))})
    if any(l["conteneur"] == SANS_CONTENEUR for l in lignes):
        conteneurs.setdefault(SANS_CONTENEUR, {"cle": SANS_CONTENEUR, "numero": "", "scelle": "", "type": None})
    vus = [l["conteneur"] for l in lignes]
    ordre = sorted({k for k in conteneurs if k in vus}, key=vus.index)
    return {"conteneurs": [conteneurs[k] for k in ordre], "lignes": lignes}


def _motif(cle: str):
    # la clé entière, jamais un morceau : « MODEL H-1 » ne se trouve ni dans « MODEL H-12 » ni dans « XMODEL H-1 »
    return re.compile(r"(?<![A-Z0-9+\-])" + re.escape(cle.upper()) + r"(?![A-Z0-9+\-])")


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9+]+", " ", str(s or "").lower()).strip()


def apparier_sans_ia(lignes_pl, candidats) -> list[dict]:
    """PURE. Chaque ligne de la packing list → {row, methode} ou {row: None}. Candidats : [{row, code, marque, noms}].
    1) une de nos MARQUES trouvée telle quelle dans la marque / le code / la désignation (la plus longue d'abord) —
    c'est elle qui est imprimée sur les cartons, et elle distingue deux lignes d'un même article (MODEL H-1 / H-2) ;
    2) pareil avec nos codes article ; une marque ou un code porté par deux lignes ne décide pas (ACC021-C sur deux
    lignes de LCI-2026-00295) ; 3) désignation quasi identique (≥ 0,9) à un seul de nos noms. Le reste : l'IA, puis la
    main."""
    par_marque = Counter((c.get("marque") or "").strip().upper() for c in candidats)
    par_code = Counter((c.get("code") or "").strip().upper() for c in candidats)
    cles = []
    for c in candidats:
        m, k = (c.get("marque") or "").strip().upper(), (c.get("code") or "").strip().upper()
        if len(m) >= 2 and par_marque[m] == 1:
            cles.append((0, m, c["row"], "marque"))
        if len(k) >= 2 and par_code[k] == 1 and k != m:
            cles.append((1, k, c["row"], "code"))
    cles.sort(key=lambda x: (x[0], -len(x[1])))
    motifs = [(_motif(k), row, m) for _p, k, row, m in cles]
    out = []
    for l in lignes_pl:
        foin = " | ".join([l.get("marque") or "", l.get("code") or "", l.get("designation") or ""]).upper()
        trouve = None
        for rx, row, methode in motifs:
            if rx.search(foin):
                trouve = {"row": row, "methode": methode}
                break
        if not trouve and l.get("designation"):
            d = _norm(l["designation"])
            notes = sorted(((max((difflib.SequenceMatcher(None, d, _norm(n)).ratio() for n in c.get("noms") or [] if n),
                                 default=0), c["row"]) for c in candidats), reverse=True)
            if notes and notes[0][0] >= 0.9 and (len(notes) == 1 or notes[1][0] < notes[0][0] - 0.05):
                trouve = {"row": notes[0][1], "methode": "désignation"}
        out.append(trouve or {"row": None, "methode": None})
    return out


def nouvelle_repartition(parts, qret, charge, nos, fixes=(), reliquat="suivant") -> dict:
    """PURE. La répartition après la packing list.
    `parts` {row: [{no, qty, pos}]} (plan actuel) ; `qret` {row: quantité retenue} ; `charge` {no: {row: qté chargée}}
    (conteneurs couverts par la packing list) ; `nos` ordre des conteneurs du plan ; `fixes` conteneurs déjà chargés
    (packing list précédente : on n'y touche pas).
    - Conteneurs couverts : la packing list fait foi (une ligne prévue absente y tombe à 0).
    - Reliquat (moins chargé que la quantité retenue) : `reliquat="suivant"` → au premier conteneur pas encore chargé
      APRÈS le dernier couvert, ou à un conteneur de plus (`nouveau`) ; `reliquat="reduire"` → le fournisseur ne
      l'enverra pas : la quantité retenue descend au chargé (`reductions`).
    - Chargé en avance : retiré des conteneurs pas encore chargés, en partant du dernier ; au-delà de la quantité
      retenue : dépassement (la quantité retenue sera portée au chargé)."""
    cibles = [n for n in nos if n in charge] + [n for n in charge if n not in nos]
    ordre = list(nos) + [n for n in charge if n not in nos]
    geles = set(fixes) | set(charge)
    dernier = max(ordre.index(n) for n in cibles) if cibles else -1
    suivants = [n for n in ordre[dernier + 1:] if n not in geles]
    nouveau = (max(ordre) if ordre else 0) + 1
    lignes = sorted(set(parts) | {r for d in charge.values() for r in d})
    out, reliquats, retraits, depassements, reductions = {}, [], [], [], []
    for row in lignes:
        new = {cint(p.get("no")): flt(p.get("qty")) for p in parts.get(row) or []}
        pos = {cint(p.get("no")): cint(p.get("pos")) for p in parts.get(row) or []}
        for no in cibles:
            q = flt(charge[no].get(row))
            if q > EPS:
                new[no] = q
            else:
                new.pop(no, None)
        delta = flt(qret.get(row)) - sum(new.values())
        if delta > EPS:
            if reliquat == "suivant":
                vers = suivants[0] if suivants else nouveau
                new[vers] = new.get(vers, 0.0) + delta
                reliquats.append({"row": row, "qty": flt(delta, 6), "vers": vers})
            else:
                reductions.append({"row": row, "qty_retenue": flt(qret.get(row), 6),
                                   "chargee": flt(sum(new.values()), 6)})
        elif delta < -EPS:
            exces = -delta
            for no in reversed(ordre):
                if no in geles or new.get(no, 0) <= EPS:
                    continue
                pris = min(new[no], exces)
                new[no] -= pris
                exces -= pris
                retraits.append({"row": row, "qty": flt(pris, 6), "de": no})
                if exces <= EPS:
                    break
            if exces > EPS:
                depassements.append({"row": row, "qty_retenue": flt(qret.get(row), 6),
                                     "chargee": flt(sum(new.values()), 6)})
        out[row] = [{"no": no, "qty": flt(q, 6), "pos": pos.get(no) or 0}
                    for no, q in sorted(new.items(), key=lambda x: ordre.index(x[0]) if x[0] in ordre else 10 ** 6)
                    if q > EPS]
    return {"parts": out, "reliquats": reliquats, "retraits": retraits, "depassements": depassements,
            "reductions": reductions, "nouveau": nouveau if any(x["vers"] == nouveau for x in reliquats) else None}


def cartons_de_ligne(lignes_pl) -> dict:
    """PURE. Ce que la packing list dit du carton d'une de nos lignes : pièces par carton (la plus fréquente) et volume
    d'un carton (m³ des lignes à ce conditionnement ÷ leurs cartons). Vide si la packing list ne le dit pas."""
    par = Counter(flt(l.get("par_carton")) for l in lignes_pl if flt(l.get("par_carton")) > 0)
    out = {"cartons": sum(flt(l.get("cartons")) for l in lignes_pl), "cbm": sum(flt(l.get("cbm")) for l in lignes_pl)}
    if par:
        pc = par.most_common(1)[0][0]
        memes = [l for l in lignes_pl if abs(flt(l.get("par_carton")) - pc) < EPS]
        ct, vol = sum(flt(l.get("cartons")) for l in memes), sum(flt(l.get("cbm")) for l in memes)
        out["qty_par_carton"] = pc
        if ct > 0 and vol > 0:
            out["volume_carton_m3"] = flt(vol / ct, 5)
    return out


def affectation_par_defaut(cles_pl, nos, fixes) -> dict:
    """PURE. Chaque conteneur de la packing list → le premier conteneur du plan pas encore chargé, dans l'ordre ; au-delà
    du plan, un conteneur de plus."""
    libres = [n for n in nos if n not in set(fixes)]
    out, suivant = {}, (max(nos) if nos else 0) + 1
    for k in cles_pl:
        if libres:
            out[k] = libres.pop(0)
        else:
            out[k] = suivant
            suivant += 1
    return out


# --------------------------------------------------------------------------- lecture (IA)

def _fichier_local(file_url) -> str:
    from customization_app.lci_reponse import _fichier_local as local

    return local(file_url)


def _pages_pdf(chemin, progres=None) -> list[dict]:
    import pymupdf

    from customization_app.liste_commande_import import _chat_json_image

    doc = pymupdf.open(chemin)
    n = min(len(doc), MAX_PAGES)
    out = []
    for i in range(n):
        if progres:
            progres("lecture", i, n)
        page = doc[i]
        texte = page.get_text("text") or ""
        png = page.get_pixmap(dpi=DPI, alpha=False).tobytes("png")
        out.append(_chat_json_image(PROMPT_PAGE, "Page %d of %d. Text layer of the page (may be empty or jumbled):\n%s"
                                    % (i + 1, len(doc), texte[:6000]), png) or {})
    return out


def _pages_excel(chemin) -> list[dict]:
    from customization_app.lci_reponse import _feuilles
    from customization_app.liste_commande_import import _chat_json

    out = []
    for nom, grille in _feuilles(chemin)[:5]:
        lignes = ["\t".join(_texte(c) for c in r) for r in grille[:400] if any(_texte(c) for c in r)]
        if lignes:
            out.append(_chat_json(PROMPT_PAGE, "Sheet « %s » as tab-separated text:\n%s" % (nom, "\n".join(lignes)[:20000]))
                       or {})
    return out


def lire_fichier(file_url, progres=None) -> dict:
    chemin = _fichier_local(file_url)
    pages = _pages_pdf(chemin, progres) if chemin.lower().endswith(".pdf") else _pages_excel(chemin)
    lu = normaliser_lecture(pages)
    if not lu["lignes"]:
        frappe.throw(_("Aucune ligne de packing list lue dans ce fichier."))
    return lu


def _candidats(doc) -> list[dict]:
    from customization_app.reception_conteneur import _marques

    marques = _marques(doc)
    return [{"row": r.name, "code": r.item_code or "", "marque": marques.get(r.name) or "",
             "noms": [r.item_name or "", r.get("item_name_traduit") or "", r.get("description_fournisseur") or ""],
             "abandonne": (r.decision or "") == "Abandonné"} for r in doc.articles if r.item_code or r.item_name]


def _apparier_ia(lignes_pl, restants, candidats) -> dict:
    """{indice packing list: row} pour les lignes que la cascade n'a pas reconnues. Silencieux en cas d'échec."""
    from customization_app.liste_commande_import import _chat_json

    if not restants:
        return {}
    nos_lignes = [{"id": c["row"], "code": c["code"], "mark": c["marque"], "name": c["noms"][0][:80],
                   "translated_name": c["noms"][1][:80], "supplier_description": c["noms"][2][:150]}
                  for c in candidats if not c["abandonne"]]
    pl = [{"pl": i, "marks": lignes_pl[i]["marque"], "code": lignes_pl[i]["code"],
           "description": lignes_pl[i]["designation"][:200]} for i in restants]
    try:
        rep = _chat_json(PROMPT_APPARIEMENT, json.dumps({"our_lines": nos_lignes, "packing_list": pl}, ensure_ascii=False))
    except Exception:
        frappe.log_error(title="LCI packing list — appariement IA", message=frappe.get_traceback())
        return {}
    valides = {c["row"] for c in candidats}
    return {cint(m.get("pl")): m.get("line") for m in (rep or {}).get("matches") or []
            if isinstance(m, dict) and m.get("line") in valides and cint(m.get("pl")) in set(restants)}


def apparier(doc, lu) -> None:
    """Pose `row` et `methode` sur chaque ligne lue."""
    candidats = _candidats(doc)
    res = apparier_sans_ia(lu["lignes"], candidats)
    restants = [i for i, r in enumerate(res) if not r["row"]]
    for i, row in _apparier_ia(lu["lignes"], restants, candidats).items():
        res[i] = {"row": row, "methode": "IA"}
    for l, r in zip(lu["lignes"], res):
        l["row"], l["methode"] = r["row"], r["methode"]


@frappe.whitelist()
def lancer_lecture(docname, file_url):
    """La lecture par l'IA (une page ≈ 10 s) tourne en tâche de fond ; le navigateur interroge `etat_lecture`."""
    _guard()
    frappe.get_doc(DOCTYPE, docname)
    cle = "%s%s:%s" % (PREFIXE, docname, frappe.generate_hash(length=10))
    frappe.cache().set_value(cle, {"etat": "en attente"}, expires_in_sec=DUREE_ETAT)
    frappe.enqueue("customization_app.lci_packing_list.job_lecture", queue="long", timeout=1800,
                   docname=docname, file_url=file_url, cle=cle)
    return {"cle": cle}


@frappe.whitelist()
def etat_lecture(cle):
    _guard()
    if not str(cle or "").startswith(PREFIXE):
        frappe.throw(_("Clé de suivi inconnue."))
    return frappe.cache().get_value(cle) or {"etat": "inconnu"}


def job_lecture(docname, file_url, cle):
    _guard()

    def progres(etape, fait, total):
        frappe.cache().set_value(cle, {"etat": "en cours", "etape": etape, "fait": fait, "total": total},
                                 expires_in_sec=DUREE_ETAT)

    try:
        progres("lecture", 0, 0)
        doc = frappe.get_doc(DOCTYPE, docname)
        lu = lire_fichier(file_url, progres)
        progres("appariement", 0, len(lu["lignes"]))
        apparier(doc, lu)
        lu["file_url"] = file_url
        frappe.cache().set_value(cle, {"etat": "termine", "resultat": lu}, expires_in_sec=DUREE_ETAT)
    except Exception as e:
        frappe.cache().set_value(cle, {"etat": "echec", "erreur": str(e)[:1000]}, expires_in_sec=DUREE_ETAT)
        frappe.log_error(title="LCI packing list — lecture", message=frappe.get_traceback())


# --------------------------------------------------------------------------- aperçu et application

def _entete(doc) -> dict:
    try:
        return json.loads(doc.plan_conteneurs or "{}") or {}
    except Exception:
        return {}


def _parts_lignes(doc) -> tuple[dict, dict]:
    from customization_app.lci_conteneurs import parts_alignees
    from customization_app.lci_observation import qty_retenue

    parts, qret = {}, {}
    for r in doc.articles:
        p, _change = parts_alignees(r)
        if p:
            parts[r.name] = p
        qret[r.name] = qty_retenue(r)
    return parts, qret


def _calculer(doc, lu, affectation=None, reliquat="suivant") -> dict:
    entete = _entete(doc)
    nos = [cint(c.get("no")) for c in entete.get("conteneurs") or []]
    fixes = [cint(c.get("no")) for c in entete.get("conteneurs") or [] if c.get("packing_list")]
    cles = [c["cle"] for c in lu.get("conteneurs") or []]
    defaut = affectation_par_defaut(cles, nos, fixes)
    aff = {k: cint((affectation or {}).get(k)) or defaut[k] for k in cles}
    # une packing list qu'on réimporte pour le même conteneur : il n'est plus « déjà chargé »
    fixes = [n for n in fixes if n not in set(aff.values())]
    parts, qret = _parts_lignes(doc)
    lignes = [l for l in lu.get("lignes") or [] if l.get("row")]
    charge = {}
    for l in lignes:
        no = aff.get(l["conteneur"])
        if no:
            d = charge.setdefault(no, {})
            d[l["row"]] = d.get(l["row"], 0.0) + flt(l["qty"])
    for no in set(aff.values()):
        charge.setdefault(no, {})
    rep = nouvelle_repartition(parts, qret, charge, nos, fixes, reliquat)
    return {"nos": nos, "fixes": fixes, "affectation": aff, "anciennes": parts, "qret": qret, "charge": charge, **rep}


def _resume_commande(doc, no, nouvelles) -> dict | None:
    from customization_app.reception_conteneur import _commande_existante, ecarts_commande

    po = _commande_existante(doc.name, no)
    if not po:
        return None
    return {"name": po.name, "docstatus": po.docstatus,
            "ecarts": ecarts_commande(po.name, doc, no, nouvelles) if po.docstatus == 1 else []}


@frappe.whitelist(methods=["POST"])
def apercu(docname, lecture, affectation=None, reliquat="suivant"):
    """Ce que la packing list changerait. N'écrit rien."""
    _guard()
    doc = frappe.get_doc(DOCTYPE, docname)
    lu = json.loads(lecture) if isinstance(lecture, str) else lecture
    aff = json.loads(affectation) if isinstance(affectation, str) and affectation else affectation
    k = _calculer(doc, lu, aff, reliquat or "suivant")
    fiches = {r.name: r for r in doc.articles}
    nom = lambda row: {"row": row, "item_code": fiches[row].item_code or "", "item_name": fiches[row].item_name or ""} \
        if row in fiches else {"row": row}
    par_ligne = {}
    for l in lu.get("lignes") or []:
        if l.get("row"):
            par_ligne.setdefault(l["row"], []).append(l)
    conteneurs = []
    for c in lu.get("conteneurs") or []:
        no = k["affectation"][c["cle"]]
        prevu = {row: sum(flt(p["qty"]) for p in ps if cint(p.get("no")) == no) for row, ps in k["anciennes"].items()}
        lignes = []
        for row in sorted(set(r for r, q in prevu.items() if q > EPS) | set(k["charge"].get(no, {})),
                          key=lambda r: fiches[r].idx if r in fiches else 0):
            pl = [l for l in par_ligne.get(row, []) if l["conteneur"] == c["cle"]]
            ch = flt(k["charge"].get(no, {}).get(row))
            lignes.append({**nom(row), "prevu": flt(prevu.get(row), 6), "charge": flt(ch, 6),
                           "ecart": flt(ch - flt(prevu.get(row)), 6),
                           "cartons": sum(flt(l["cartons"]) for l in pl), "cbm": flt(sum(flt(l["cbm"]) for l in pl), 4),
                           "abandonnee": (fiches[row].decision or "") == "Abandonné" if row in fiches else False})
        conteneurs.append({**c, "no": no, "lignes": lignes, "nb_lignes_pl": sum(1 for l in lu["lignes"] if l["conteneur"] == c["cle"]),
                           "cartons": sum(flt(l["cartons"]) for l in lu["lignes"] if l["conteneur"] == c["cle"]),
                           "cbm": flt(sum(flt(l["cbm"]) for l in lu["lignes"] if l["conteneur"] == c["cle"]), 3),
                           "commande": _resume_commande(doc, no, k["parts"]) if no in k["nos"] else None})
    cartons = []
    for row, pl in par_ligne.items():
        if row not in fiches:
            continue
        cd, r = cartons_de_ligne(pl), fiches[row]
        avant = (flt(r.qty_par_carton), flt(r.volume_carton_m3))
        apres = (flt(cd.get("qty_par_carton")) or avant[0], flt(cd.get("volume_carton_m3")) or avant[1])
        if abs(apres[0] - avant[0]) > EPS or abs(apres[1] - avant[1]) > 0.00001:
            cartons.append({**nom(row), "avant": avant, "apres": apres})
    return {"conteneurs": conteneurs, "plan": k["nos"], "fixes": k["fixes"], "affectation": k["affectation"],
            "reliquats": [{**nom(x["row"]), **x} for x in k["reliquats"]],
            "retraits": [{**nom(x["row"]), **x} for x in k["retraits"]],
            "depassements": [{**nom(x["row"]), **x} for x in k["depassements"]],
            "reductions": [{**nom(x["row"]), **x} for x in k["reductions"]], "nouveau": k["nouveau"],
            "non_reconnues": [l for l in lu.get("lignes") or [] if not l.get("row")],
            "cartons": cartons,
            "lignes_liste": [{"row": r.name, "item_code": r.item_code or "", "item_name": r.item_name or ""}
                             for r in doc.articles if r.item_code or r.item_name]}


@frappe.whitelist(methods=["POST"])
def appliquer(docname, lecture, affectation=None, reliquat="suivant", maj_cartons=1):
    """Écrit la packing list dans la liste : parts, cartons, conteneurs du plan ; refait les commandes en brouillon."""
    _guard()
    from customization_app.lci_conteneurs import TAUX_DEFAUT, TYPE_DEFAUT, appliquer_plan, capacite, plan_enregistre
    from customization_app.reception_conteneur import _commande_existante, ecarts_commande, refaire_commande

    doc = frappe.get_doc(DOCTYPE, docname)
    lu = json.loads(lecture) if isinstance(lecture, str) else lecture
    aff = json.loads(affectation) if isinstance(affectation, str) and affectation else affectation
    k = _calculer(doc, lu, aff, reliquat or "suivant")
    fiches = {r.name: r for r in doc.articles}

    # 1. lignes : parts, quantité retenue portée au chargé, carton
    for row, parts in k["parts"].items():
        if row in fiches:
            fiches[row].repartition_conteneurs = json.dumps(parts, ensure_ascii=False) if parts else ""
    for x in k["depassements"] + k["reductions"]:
        # quantité retenue = le chargé ; rien de chargé du tout : la ligne sort des conteneurs (« dans aucun conteneur »)
        if x["row"] in fiches and x["chargee"] > EPS:
            fiches[x["row"]].qty_cible = x["chargee"]
    if cint(maj_cartons):
        par_ligne = {}
        for l in lu.get("lignes") or []:
            if l.get("row"):
                par_ligne.setdefault(l["row"], []).append(l)
        for row, pl in par_ligne.items():
            cd = cartons_de_ligne(pl)
            if row in fiches and flt(cd.get("qty_par_carton")) > 0:
                fiches[row].qty_par_carton = cd["qty_par_carton"]
                if flt(cd.get("volume_carton_m3")) > 0:
                    fiches[row].volume_carton_m3 = cd["volume_carton_m3"]

    # 2. entête du plan : conteneurs ajoutés, n°, scellé, fichier
    entete = _entete(doc)
    blocs = {cint(c.get("no")): c for c in entete.get("conteneurs") or []}
    par_cle = {c["cle"]: c for c in lu.get("conteneurs") or []}
    if k["nouveau"] and k["nouveau"] not in blocs:       # le reliquat part dans un conteneur de plus
        blocs[k["nouveau"]] = {"no": k["nouveau"], "type": entete.get("type") or TYPE_DEFAUT, "date": "",
                               "capacite": flt(entete.get("capacite"))}
    for cle, no in k["affectation"].items():
        c = blocs.get(no)
        if not c:
            c = blocs[no] = {"no": no, "type": entete.get("type") or TYPE_DEFAUT, "date": "",
                             "capacite": flt(entete.get("capacite"))}
        info = par_cle.get(cle) or {}
        lignes = [l for l in lu.get("lignes") or [] if l["conteneur"] == cle]
        c.update({"numero": info.get("numero") or c.get("numero") or "", "scelle": info.get("scelle") or c.get("scelle") or "",
                  "packing_list": lu.get("file_url") or "", "pl_le": str(now_datetime())[:19],
                  "pl_cartons": sum(flt(l["cartons"]) for l in lignes), "pl_volume": flt(sum(flt(l["cbm"]) for l in lignes), 3)})
        if info.get("type") and info["type"] != c.get("type"):     # le gabarit réellement chargé, et sa capacité
            c["type"] = info["type"]
            c["capacite"] = capacite(info["type"], flt(entete.get("taux")) or TAUX_DEFAUT)
    entete["conteneurs"] = [blocs[n] for n in sorted(blocs)]
    doc.plan_conteneurs = json.dumps(entete, ensure_ascii=False)
    doc.flags.ignore_permissions = True
    doc.save()
    # totaux des conteneurs (volume, montant, lignes) recalculés par l'écriture habituelle du plan
    appliquer_plan(doc.name, plan_enregistre(frappe.get_doc(DOCTYPE, doc.name)))

    # 3. commandes d'achat des conteneurs chargés
    doc = frappe.get_doc(DOCTYPE, docname)
    commandes = []
    for no in sorted(set(k["affectation"].values())):
        po = _commande_existante(doc.name, no)
        if not po:
            continue
        if po.docstatus == 0:
            # la répartition est déjà écrite (appliquer_plan valide la transaction) : une commande qui ne se refait pas
            # (ligne sans article…) est signalée, la packing list reste appliquée
            vus = len(frappe.local.message_log or [])
            try:
                refaire_commande(po.name)
                commandes.append({"name": po.name, "no": no, "refaite": True})
            except frappe.ValidationError as e:
                frappe.local.message_log = (frappe.local.message_log or [])[:vus]
                commandes.append({"name": po.name, "no": no, "refaite": False, "ecarts": [],
                                  "erreur": frappe.utils.strip_html(str(e))[:500]})
        else:
            ec = ecarts_commande(po.name, doc, no)
            if ec:
                frappe.get_doc("Purchase Order", po.name).add_comment("Info", _(
                    "📦 Packing list : le conteneur {0} n’a pas été chargé comme cette commande validée — {1}.").format(
                    no, " ; ".join("{0} : {1:g} commandé, {2:g} chargé".format(e["item_code"], e["commande"], e["chargee"])
                                   for e in ec)))
            commandes.append({"name": po.name, "no": no, "refaite": False, "ecarts": ec})
    nom = (lu.get("file_url") or "").split("/")[-1]
    doc.add_comment("Info", _("📦 Packing list {0} appliquée : {1}.").format(
        nom, ", ".join("C{0} ← {1}".format(no, cle) for cle, no in k["affectation"].items())))
    return {"conteneurs": sorted(set(k["affectation"].values())), "commandes": commandes, "nouveau": k["nouveau"],
            "reliquats": len(k["reliquats"]), "depassements": len(k["depassements"]), "reductions": len(k["reductions"])}
