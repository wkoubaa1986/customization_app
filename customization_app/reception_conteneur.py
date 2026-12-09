"""Réception d'un conteneur d'import : de la « Liste Commande Import » à la commande d'achat, puis comptage par carton
et rangement (demande du 08/12/2026).

Ses mots : « les commandes d'achat import viendront de la Liste Commande Import : il faut un mécanisme où, à partir
d'une commande, je crée facilement une commande d'achat, et je crée sa date d'entrée en magasin, à partir de quand il
faut la compter et l'organiser » ; « c'est manuel, je la pose moi » ; « c'est moi qui lance la vérif » ; « pour lui
faciliter, je peux faire un truc par carton ».

1. COMMANDE D'ACHAT PAR CONTENEUR (`creer_commande_achat`) : les lignes du conteneur n du plan de chargement
   (`repartition_conteneurs`, quantité de la part ; toute la liste quand il n'y a pas de plan), hors lignes abandonnées,
   au prix retenu (`lci_observation.prix_retenu`), dans le Magasin. Chaque ligne garde sa marque d'expédition (marques
   mémorisées, sinon celles par défaut : `lci_marquage`) et la quantité par carton du fournisseur → nombre de cartons.
   BROUILLON : la direction relit et valide. Un conteneur déjà commandé (commande non annulée) n'est pas recommandé : on
   rouvre sa commande. Une ligne sans article du catalogue bloque.
2. ENTRÉE EN MAGASIN (`lancer`) : la direction pose la date À LA MAIN sur une commande VALIDÉE → fiche « Verification
   Conteneur » (une ligne par ligne de commande) + tâche « 🚢 » de celui qui compte (par défaut l'employé en mode
   « Stock & achats » de la prime). Le compte à rebours de la prime part de cette date.
3. COMPTAGE PAR CARTON (`enregistrer`) : par ligne, cartons pleins reçus × pièces trouvées dans un carton ouvert + pièces
   en plus (carton entamé, vrac) ; dont abîmées ; la zone où c'est rangé (zones de l'espace du Magasin). Un carton sur
   dix est à ouvrir (au moins un). À L'AVEUGLE pour celui qui compte : la quantité par carton et la quantité attendue
   ne lui sont montrées qu'une fois la ligne comptée (sinon un clic suffirait) ; il voit le nombre de cartons attendus.
4. TERMINÉ (`terminer`) : tout compté et rangé → « À valider ». RENVOI (`renvoyer`, la direction ou Nejib) : retour
   « En cours » ; c'est son prochain « Terminé » qui comptera pour la prime.
5. VALIDATION (`valider`, « moi ou Nejib qui valide ») : BROUILLON de réception d'achat depuis la commande, quantités
   comptées (abîmées déduites et notées) — rien ne bouge dans le stock tant que la direction ne la valide pas ; zones posées sur les articles ; tâche
   terminée. La prime du conteneur (`prime_stock_achats`) lit ces fiches (`pour_la_prime`) : arrivée = entrée en
   magasin, rangé le = le « Terminé » accepté ; montant posé au lancement (réglage « Stock & achats »).
"""

from __future__ import annotations

import json
import math

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, now_datetime, nowdate

DOCTYPE = "Verification Conteneur"
LCI = "Liste Commande Import"
PO = "Purchase Order"
EN_COURS, A_VALIDER, VALIDEE, ANNULEE = "En cours", "À valider", "Validée", "Annulée"
OUVERTES = (EN_COURS, A_VALIDER)
ABANDONNE = "Abandonné"
UN_SUR = 10                                  # un carton à ouvrir sur dix
ROLES_COMPTAGE = {"Inventaire Magasin", "Responsable magasin", "System Manager"}
# « Moi ou Nejib qui valide » (09/12/2026) : valider / renvoyer une fiche terminée. Lancer et annuler restent à la direction.
VALIDEURS = {"aquaworld.servicing@gmail.com"}    # Nejib Koubaa, gérant
HEURE_TACHE = "08:30:00"
EPS = 1e-6


# --------------------------------------------------------------------------- accès

def direction_autorisee(user: str | None = None) -> bool:
    """Lancer, renvoyer, valider, créer les commandes : la direction (le même compte que la Liste Commande Import)."""
    from customization_app.liste_commande_import import ALLOWED_USER

    return (user or frappe.session.user) in {"Administrator", ALLOWED_USER}


def peut_valider(user: str | None = None) -> bool:
    return direction_autorisee(user) or (user or frappe.session.user) in VALIDEURS


def peut_compter(user: str | None = None) -> bool:
    return peut_valider(user) or bool(ROLES_COMPTAGE & set(frappe.get_roles(user)))


def _direction():
    if not direction_autorisee():
        frappe.throw(_("Réservé à la direction."), frappe.PermissionError)


def _valideur():
    if not peut_valider():
        frappe.throw(_("Réservé à la direction et à Nejib."), frappe.PermissionError)


def _comptage():
    if not peut_compter():
        frappe.throw(_("La réception des conteneurs n’est pas ouverte à votre compte."), frappe.PermissionError)


# --------------------------------------------------------------------------- pur

def cartons(qte, par_carton) -> int:
    """PURE. Cartons attendus : quantité ÷ quantité par carton, arrondi au-dessus (0 sans quantité par carton)."""
    if flt(par_carton) <= 0 or flt(qte) <= 0:
        return 0
    return int(math.ceil(flt(qte) / flt(par_carton) - EPS))


def a_ouvrir(nb_cartons) -> int:
    """PURE. Cartons à ouvrir pour le contrôle : un sur dix, au moins un dès qu'il y a un carton."""
    n = cint(nb_cartons)
    return int(math.ceil(n / UN_SUR)) if n > 0 else 0


def _parts(r) -> list[dict]:
    try:
        return json.loads(r.get("repartition_conteneurs") or "[]") or []
    except Exception:
        return []


def adds_de(r) -> list[tuple]:
    """PURE. Les additionnels d'une ligne de la liste — ce que le fournisseur met EN PLUS dans le carton de chaque unité
    (SP-M + membrane + robinet ; JSON `articles_additionnels`) — [(article, quantité par unité)], ceux qui ont un
    article du catalogue (quantité vide = 1, comme le plan de chargement)."""
    try:
        adds = json.loads(r.get("articles_additionnels") or "[]") or []
    except Exception:
        return []
    return [(a["item_code"], flt(a.get("qty_par_pack")) or 1.0) for a in adds
            if isinstance(a, dict) and a.get("item_code")]


def lignes_du_conteneur(rows, no, avec_plan: bool) -> list[dict]:
    """PURE. Les lignes d'une Liste Commande Import qui partent dans le conteneur `no` : la quantité de leur part du plan
    (sans plan : la quantité retenue de toute la liste), hors lignes abandonnées, au prix retenu. `volume` : m³ de la
    part (volume de la ligne de la liste au prorata de la quantité, comme le plan de chargement) — il sert à répartir
    le transport dans les frais d'approche (frais_approche.py). `adds` : ses additionnels (`adds_de`)."""
    from customization_app.lci_observation import prix_retenu, qty_retenue

    out = []
    for r in rows or []:
        if r.get("decision") == ABANDONNE:
            continue
        if avec_plan:
            qte = sum(flt(p.get("qty")) for p in _parts(r) if cint(p.get("no")) == cint(no))
        else:
            qte = qty_retenue(r)
        if qte <= EPS:
            continue
        qpc = flt(r.get("qty_par_carton"))
        q_tot = qty_retenue(r)
        vu = flt(r.get("volume_ligne_m3")) / q_tot if q_tot > EPS else 0.0
        out.append({"ligne": r.get("name"), "item_code": r.get("item_code") or None, "item_name": r.get("item_name"),
                    "qty": flt(qte, 6), "rate": prix_retenu(r), "qte_par_carton": qpc, "cartons": cartons(qte, qpc),
                    "volume": flt(vu * qte, 6), "gratuit": cint(r.get("gratuit")), "adds": adds_de(r)})
    return out


def hors_plan(rows) -> list[str]:
    """PURE. Lignes à commander (non abandonnées, quantité retenue) qui ne sont dans aucun conteneur du plan."""
    from customization_app.lci_observation import qty_retenue

    return [r.get("item_code") or r.get("item_name") or r.get("name") for r in rows or []
            if r.get("decision") != ABANDONNE and qty_retenue(r) > EPS and not any(flt(p.get("qty")) > EPS for p in _parts(r))]


def quantite_comptee(cartons_recus, pieces_par_carton, pieces_en_plus) -> float:
    """PURE. Cartons pleins × pièces trouvées dans un carton ouvert + pièces en plus (carton entamé, vrac)."""
    return flt(cint(cartons_recus) * flt(pieces_par_carton) + flt(pieces_en_plus), 6)


def controler_saisie(cartons_recus, pieces_par_carton, pieces_en_plus, abimees) -> str | None:
    """PURE. Ce qui ne va pas dans une ligne saisie (None = rien)."""
    if cint(cartons_recus) < 0 or flt(pieces_par_carton) < 0 or flt(pieces_en_plus) < 0 or flt(abimees) < 0:
        return _("pas de nombre négatif")
    if cint(cartons_recus) > 0 and flt(pieces_par_carton) <= 0:
        return _("ouvrez un carton et comptez ses pièces")
    if flt(abimees) > quantite_comptee(cartons_recus, pieces_par_carton, pieces_en_plus) + EPS:
        return _("plus d’abîmées que de pièces comptées")
    return None


def bilan(lignes) -> dict:
    """PURE. Comptées, rangées, écarts (en pièces) d'une fiche."""
    nb = len(lignes or [])
    comptees = [l for l in lignes or [] if cint(l.get("compte"))]
    ecarts = [l for l in comptees if abs(flt(l.get("ecart"))) > EPS or flt(l.get("abimees")) > EPS]
    return {"nb_lignes": nb, "nb_comptees": len(comptees),
            "nb_rangees": sum(1 for l in comptees if l.get("zone") or flt(l.get("qte_comptee")) <= EPS),
            "nb_ecarts": len(ecarts),
            "manquants": flt(sum(-flt(l.get("ecart")) for l in comptees if flt(l.get("ecart")) < -EPS), 6),
            "surplus": flt(sum(flt(l.get("ecart")) for l in comptees if flt(l.get("ecart")) > EPS), 6),
            "abimees": flt(sum(flt(l.get("abimees")) for l in comptees), 6)}


def reste_a_faire(lignes) -> list[str]:
    """PURE. Ce qui empêche « Terminé » : lignes pas comptées, lignes reçues sans zone."""
    out = []
    for l in lignes or []:
        nom = l.get("marque") or l.get("item_name") or l.get("item_code")
        if not cint(l.get("compte")):
            out.append(_("{0} : pas compté").format(nom))
        elif flt(l.get("qte_comptee")) > EPS and not l.get("zone"):
            out.append(_("{0} : pas rangé (zone)").format(nom))
    return out


def echeances(entree, montant, delais) -> list[dict]:
    """PURE. Jusqu'à quand chaque part de la prime tient : [{jusqu_au, part, prime}] (100 / 50 / 20 %)."""
    from customization_app.prime_stock_achats import PARTS_DELAI

    if not entree:
        return []
    return [{"jusqu_au": str(add_days(getdate(entree), cint(limite))), "part": part, "prime": flt(flt(montant) * part, 3)}
            for limite, part in zip(delais or (), PARTS_DELAI) if cint(limite) > 0]


# --------------------------------------------------------------------------- liste → commande d'achat

def _plan(doc) -> list[dict]:
    try:
        return (json.loads(doc.get("plan_conteneurs") or "{}") or {}).get("conteneurs") or []
    except Exception:
        return []


def _marques(doc) -> dict:
    from customization_app.lci_marquage import marques_enregistrees, marques_par_defaut

    out = marques_par_defaut(doc)
    out.update({k: v for k, v in marques_enregistrees(doc).items() if v})
    return out


def _magasin() -> str:
    from customization_app.stock_entrepots import magasin

    return magasin()


def repartir_prix(prix, composants, precision: int | None = None) -> list[float]:
    """PURE. Prix d'un ensemble réparti sur ses composants [(article, quantité, poids)] : chaque composant au prorata de
    son poids (son dernier prix d'achat), à parts égales si un poids manque ; Σ quantité × prix = prix de l'ensemble.
    Avec `precision` (décimales du prix d'une ligne de commande), l'arrondi est reporté sur le premier composant à
    l'unité, pour que le total de l'ensemble tombe juste."""
    if not composants:
        return []
    poids = [flt(w) for _a, _q, w in composants]
    if any(w <= 0 for w in poids):
        poids = [1.0] * len(composants)
    base = sum(flt(q) * w for (_a, q, _w), w in zip(composants, poids))
    if base <= 0:
        return [0.0] * len(composants)
    prix_unit = [flt(prix) * w / base for w in poids]
    if precision is None:
        return [flt(r, 9) for r in prix_unit]
    prix_unit = [flt(r, precision) for r in prix_unit]
    reste = flt(flt(prix) - sum(flt(q) * r for (_a, q, _w), r in zip(composants, prix_unit)), precision + 3)
    i = next((k for k, (_a, q, _w) in enumerate(composants) if abs(flt(q) - 1) < EPS), 0)
    prix_unit[i] = flt(prix_unit[i] + reste / flt(composants[i][1]), precision)
    return prix_unit


def composition_ligne(base, adds=()) -> list[tuple]:
    """PURE. Ce qui entre en stock pour UNE unité d'une ligne de la liste, [(article, quantité, poids)] : la composition
    de son article (`base`, `compositions`) puis ses additionnels, [(composition de l'additionnel, quantité par unité)].
    Un additionnel déjà dans l'ensemble (la membrane d'un osmoseur commandé avec tous ses composants, ajoutée aussi en
    additionnel) n'est pas compté deux fois : c'est la même pièce dans le carton, la plus grande quantité."""
    qte, poids, ordre = {}, {}, []
    for a, q, w in base or []:
        if a not in qte:
            ordre.append(a)
            qte[a], poids[a] = 0.0, w
        qte[a] += flt(q)
    en_plus = {}
    for sous, qpp in adds or []:
        for a, q, w in sous:
            if a not in en_plus and a not in qte:
                ordre.append(a)
            en_plus[a] = en_plus.get(a, 0.0) + flt(q) * flt(qpp)
            poids.setdefault(a, w)
    for a, q in en_plus.items():
        qte[a] = max(qte.get(a, 0.0), q)
    return [(a, flt(qte[a], 6), poids[a]) for a in ordre if qte[a] > EPS]


def lignes_de_commande(lignes, compo, marques, precision: int | None = None) -> list[dict]:
    """PURE. Les lignes de la commande d'achat : une par composant de chaque ligne de la liste (un seul pour un article
    simple ou un osmoseur), même marque d'expédition, quantité par carton × quantité du composant. Le volume de la
    ligne est partagé entre ses composants au prorata de leur montant (de leur quantité sans prix). La composition
    d'une ligne : `composition` posée par `compositions_lignes` (avec ses additionnels), sinon celle de son article."""
    out = []
    for l in lignes:
        comps = l.get("composition") or compo[l["item_code"]]
        prix = repartir_prix(l["rate"], comps, precision) if len(comps) > 1 else [flt(l["rate"])]
        poids = [flt(q) * flt(r) for (_a, q, _w), r in zip(comps, prix)]
        if sum(poids) <= EPS:
            poids = [flt(q) for _a, q, _w in comps]
        total = sum(poids)
        for (a, q, _w), r, p in zip(comps, prix, poids):
            out.append({"item_code": a, "qty": flt(flt(l["qty"]) * flt(q), 6), "rate": r, "ligne": l["ligne"],
                        "de": l["item_code"] if a != l["item_code"] else None,
                        "marque": marques.get(l["ligne"]) or None,
                        "qte_par_carton": flt(flt(l["qte_par_carton"]) * flt(q), 6), "cartons": cint(l["cartons"]),
                        "volume": flt(flt(l.get("volume")) * p / total, 6) if total > EPS else 0.0})
    return out


# Comment un ensemble se commande à l'import, réglé une fois pour toutes sur le Product Bundle (fenêtre « 🔧 Régler »,
# lci_reglage.py, 09/12/2026) ; vide = la règle ci-dessous. « Sur mesure » : la composition saisie dans la fenêtre
# (`COMPOSITION_IMPORT`, JSON [{item_code, qty}]) — ce que le fournisseur met vraiment dans le carton.
CHOIX_ENSEMBLE = "custom_commande_import"
COMPOSITION_IMPORT = "custom_composition_import"
MACHINE_SEULE, TOUS_COMPOSANTS, SUR_MESURE = "Machine seule", "Tous les composants", "Sur mesure"


def composition_sur_mesure(texte) -> list[tuple]:
    """PURE. La composition « Sur mesure » d'un ensemble, [(article, quantité)] (doublons additionnés, quantités nulles
    ignorées) ; [] si le JSON est vide ou illisible."""
    try:
        brut = json.loads(texte or "[]") or []
    except Exception:
        return []
    somme = {}
    for x in brut if isinstance(brut, list) else []:
        if isinstance(x, dict) and x.get("item_code") and flt(x.get("qty")) > EPS:
            somme[x["item_code"]] = somme.get(x["item_code"], 0.0) + flt(x.get("qty"))
    return list(somme.items())


def compositions(codes) -> tuple[dict, list[str]]:
    """Ce qui entre en stock pour chaque code de la liste : {code: [(article, quantité par unité, poids)]}, et ce qui
    empêche de commander (texte). Détail : `compositions_detail`."""
    out, details = compositions_detail(codes)
    return out, sorted({d["texte"] for d in details})


def compositions_detail(codes) -> tuple[dict, list[dict]]:
    """Comme `compositions`, les problèmes en clair : [{type: inconnu | desactive | achat, article, pour, texte}].
    Un ensemble (Product Bundle, sans stock propre) :
    - un OSMOSEUR (variante d'un modèle qui fait partie de l'ensemble : AP-C-EP-7-MA-SM → AP-C) est commandé comme SA
      MACHINE, au prix de l'unité — comme les imports passés (AP-C, AP-5 achetés tels quels) ; les accessoires de
      l'ensemble viennent du stock (la composition ne dit pas ce que le fournisseur met dans le carton) — sauf si
      l'ensemble est réglé « Tous les composants » (`CHOIX_ENSEMBLE`) ;
    - un PACK sans machine (P-QF-10'-PP-UDF-CTO = 3 cartouches) est commandé en ses composants, quantité × nombre de
      packs, le prix du pack réparti au prorata de leur dernier prix d'achat (`repartir_prix`) ;
    - réglé « Sur mesure » : la composition saisie (`COMPOSITION_IMPORT`), quand elle n'est pas vide.
    Bloquant : article inconnu, désactivé ou pas « article d'achat »."""
    codes = sorted({c for c in codes or [] if c})
    infos = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", codes or [""]]},
                                               fields=["name", "variant_of"])}
    meta = frappe.get_meta("Product Bundle")
    champs = ["name", "new_item_code"] + [f for f in (CHOIX_ENSEMBLE, COMPOSITION_IMPORT) if meta.has_field(f)]
    ensembles = {b.new_item_code: b for b in frappe.get_all("Product Bundle", filters={"new_item_code": ["in", codes or [""]]},
                                                            fields=champs)}
    out, details = {}, []
    for c in codes:
        if c not in infos:
            details.append({"type": "inconnu", "article": c, "pour": c, "texte": _("{0} : article inconnu").format(c)})
            continue
        if c not in ensembles:
            out[c] = [(c, 1.0)]
            continue
        compo = frappe.get_all("Product Bundle Item", filters={"parent": ensembles[c].name}, fields=["item_code", "qty"],
                               order_by="idx")
        machine = infos[c].variant_of if infos[c].variant_of in {x.item_code for x in compo} else None
        choix = ensembles[c].get(CHOIX_ENSEMBLE)
        sur_mesure = composition_sur_mesure(ensembles[c].get(COMPOSITION_IMPORT)) if choix == SUR_MESURE else []
        if sur_mesure:
            out[c] = sur_mesure
        elif machine and choix != TOUS_COMPOSANTS:
            out[c] = [(machine, 1.0)]
        else:
            somme = {}
            for x in compo:
                somme[x.item_code] = somme.get(x.item_code, 0.0) + flt(x.qty)
            out[c] = list(somme.items())
    tous = {a for v in out.values() for a, _q in v}
    fiches = {i.name: i for i in frappe.get_all("Item", filters={"name": ["in", list(tous) or [""]]},
                                                fields=["name", "is_purchase_item", "disabled", "last_purchase_rate",
                                                        "valuation_rate"])}
    for c, v in list(out.items()):
        bloque = False
        for a, _q in v:
            f = fiches.get(a)
            if not f or f.disabled:
                details.append({"type": "desactive", "article": a, "pour": c, "texte": _("{0} : article désactivé").format(a)})
                bloque = True
            elif not f.is_purchase_item:
                details.append({"type": "achat", "article": a, "pour": c,
                                "texte": _("{0} : « Article d’achat » n’est pas coché sur sa fiche").format(a)})
                bloque = True
        if bloque:
            out.pop(c)
        else:
            out[c] = [(a, q, flt(fiches[a].last_purchase_rate) or flt(fiches[a].valuation_rate)) for a, q in v]
    return out, details


def compositions_lignes(lignes) -> tuple[list[str], list[dict]]:
    """Pose sur chaque ligne du conteneur (`lignes_du_conteneur`) sa `composition` pour une unité : son article (ensemble
    décomposé, `compositions_detail`) et ses additionnels (`composition_ligne`). Retourne les problèmes (textes) et leur
    détail ; le problème d'un additionnel est rapporté à la ligne qui le porte (`pour`). Une ligne bloquée n'a pas de
    `composition`."""
    codes = [l["item_code"] for l in lignes if l.get("item_code")]
    porteurs = {}
    for l in lignes:
        for a, _q in l.get("adds") or []:
            if l.get("item_code"):
                porteurs.setdefault(a, [])
                if l["item_code"] not in porteurs[a]:
                    porteurs[a].append(l["item_code"])
    compo, details = compositions_detail(codes + list(porteurs))
    for d in details:
        if d["pour"] in porteurs and d["pour"] not in codes:
            d["texte"] = _("{0} (en plus dans le carton de {1})").format(d["texte"], ", ".join(porteurs[d["pour"]]))
            d["pour"] = porteurs[d["pour"]][0]
    for l in lignes:
        adds = l.get("adds") or []
        if l.get("item_code") in compo and all(a in compo for a, _q in adds):
            l["composition"] = composition_ligne(compo[l["item_code"]], [(compo[a], q) for a, q in adds])
    return sorted({d["texte"] for d in details}), details


def _commande_existante(liste: str, no: int) -> dict | None:
    po = frappe.db.get_value(PO, {"custom_lci": liste, "custom_lci_conteneur": cint(no), "docstatus": ["<", 2]},
                             ["name", "docstatus", "status", "grand_total", "currency", "custom_entree_magasin",
                              "custom_verification_conteneur"], as_dict=True)
    if po and po.custom_verification_conteneur:
        po["verification_statut"] = frappe.db.get_value(DOCTYPE, po.custom_verification_conteneur, "statut")
    return po


@frappe.whitelist()
def commandes_de_la_liste(liste):
    """Fenêtre « 🧾 Commandes d'achat » de la liste : par conteneur du plan, ce qui serait commandé et sa commande."""
    _direction()
    doc = frappe.get_doc(LCI, liste)
    plan = _plan(doc)
    rows = [r.as_dict() for r in doc.articles]
    conteneurs = [{"no": cint(c.get("no")), "type": c.get("type"), "date": c.get("date")} for c in plan] \
        or [{"no": 1, "type": None, "date": None, "sans_plan": True}]
    out = []
    for c in conteneurs:
        lignes = lignes_du_conteneur(rows, c["no"], bool(plan))
        problemes, _details = compositions_lignes(lignes)
        out.append({**c, "nb_lignes": len(lignes), "problemes": problemes,
                    "ensembles": sorted({"{0} → {1}".format(l["item_code"], " + ".join(
                        (a if abs(flt(q) - 1) < EPS else "{0:g} × {1}".format(flt(q, 3), a)) for a, q, _w in l["composition"]))
                        for l in lignes if l.get("composition") and [a for a, _q, _w in l["composition"]] != [l["item_code"]]}),
                    "montant": flt(sum(l["qty"] * l["rate"] for l in lignes), 2),
                    "quantite": flt(sum(l["qty"] for l in lignes), 3),
                    "cartons": sum(l["cartons"] for l in lignes),
                    "sans_carton": sum(1 for l in lignes if not l["cartons"]),
                    "sans_prix": sum(1 for l in lignes if l["rate"] <= 0 and not l["gratuit"]),
                    "gratuites": sum(1 for l in lignes if l["gratuit"]),
                    "sans_article": [l["item_name"] or l["ligne"] for l in lignes if not l["item_code"]],
                    "commande": _commande_existante(doc.name, c["no"])})
    from customization_app.frais_approche import resume as resume_frais

    for c in out:
        if c["commande"]:
            c["commande"]["frais"] = resume_frais(c["commande"]["name"])
    devise_societe = _devise_societe()
    return {"devise": doc.devise or devise_societe, "devise_societe": devise_societe, "fournisseur": doc.fournisseur,
            "conteneurs": out, "hors_plan": hors_plan(rows) if plan else [],
            "taux_propose": _dernier_taux(doc.devise) if doc.devise and doc.devise != devise_societe else 1}


def _devise_societe() -> str:
    from customization_app.zones_magasin import _societe

    return frappe.get_cached_value("Company", _societe(), "default_currency")


def _dernier_taux(devise: str) -> float | None:
    """Le dernier taux posé sur une commande d'achat dans cette devise (aucun service de taux ne donne le dinar)."""
    r = frappe.db.sql("""select conversion_rate from `tabPurchase Order` where currency = %s and docstatus < 2
                         and conversion_rate > 0 order by transaction_date desc, creation desc limit 1""", devise)
    return flt(r[0][0]) if r else None


def _a_commander(doc, no, rows=None) -> tuple[list, list, object]:
    """Les lignes du conteneur `no` de la liste, ce qui sera commandé (composants des ensembles) et la date de besoin.
    `rows` : les lignes de la liste en dicts (par défaut celles du document). Bloque si une ligne n'a pas d'article."""
    plan = _plan(doc)
    if plan and no not in {cint(c.get("no")) for c in plan}:
        frappe.throw(_("Le plan de chargement de {0} n’a pas de conteneur {1}.").format(doc.name, no))
    lignes = lignes_du_conteneur(rows if rows is not None else [r.as_dict() for r in doc.articles], no, bool(plan))
    if not lignes:
        frappe.throw(_("Rien à commander dans le conteneur {0}.").format(no))
    sans = [l["item_name"] or l["ligne"] for l in lignes if not l["item_code"]]
    if sans:
        frappe.throw(_("Ces lignes n’ont pas d’article du catalogue : {0}. Créez ou choisissez l’article dans la liste, "
                       "puis recommencez.").format(", ".join(sans)), title=_("Articles à créer"))
    problemes, _details = compositions_lignes(lignes)
    if problemes:
        frappe.throw("<br>".join(frappe.utils.escape_html(p) for p in problemes), title=_("À régler avant de commander"))
    c = next((x for x in plan if cint(x.get("no")) == no), {})
    besoin = max(getdate(c.get("date")) if c.get("date") else getdate(nowdate()), getdate(nowdate()))
    a_commander = lignes_de_commande(lignes, {}, _marques(doc), frappe.get_precision("Purchase Order Item", "rate") or 3)
    return lignes, a_commander, besoin


def _remplir(po, a_commander, besoin, magasin) -> None:
    for x in a_commander:
        po.append("items", {"item_code": x["item_code"], "qty": x["qty"], "rate": x["rate"], "schedule_date": besoin,
                            "warehouse": magasin, "custom_marque_expedition": x["marque"],
                            "custom_qte_par_carton": x["qte_par_carton"] or None, "custom_cartons": x["cartons"] or None,
                            "custom_volume_m3": x["volume"] or None})


def refaire_commande(po_name) -> str:
    """La commande d'achat EN BROUILLON d'un conteneur, refaite d'après la liste (après une packing list,
    lci_packing_list.py) : mêmes en-tête, taux et frais d'approche, lignes recalculées."""
    po = frappe.get_doc(PO, po_name)
    if po.docstatus != 0:
        frappe.throw(_("La commande {0} est validée : elle ne se refait pas.").format(po.name))
    doc = frappe.get_doc(LCI, po.custom_lci)
    _lignes, a_commander, besoin = _a_commander(doc, cint(po.custom_lci_conteneur) or 1)
    m = _magasin()
    po.set("items", [])
    po.schedule_date = besoin
    _remplir(po, a_commander, besoin, m)
    po.flags.dont_auto_add_taxes = True
    po.save()
    po.add_comment("Info", _("Lignes refaites d’après la liste {0} (packing list du conteneur {1}).").format(
        doc.name, po.custom_lci_conteneur))
    return po.name


def ecarts_commande(po_name, doc, no, parts=None) -> list[dict]:
    """Ce qui diffère, article par article, entre la commande d'un conteneur et ce que la liste y met (avec `parts`
    {ligne: [{no, qty}]} à la place de la répartition enregistrée, pour un aperçu)."""
    rows = []
    for r in doc.articles:
        d = r.as_dict()
        if parts is not None:
            d["repartition_conteneurs"] = json.dumps(parts.get(r.name) or [])
        rows.append(d)
    try:
        _l, a_commander, _b = _a_commander(doc, cint(no), rows)
    except frappe.ValidationError:
        a_commander = []
    voulu, commande = {}, {}
    for x in a_commander:
        voulu[x["item_code"]] = voulu.get(x["item_code"], 0.0) + flt(x["qty"])
    for it in frappe.get_all("Purchase Order Item", filters={"parent": po_name}, fields=["item_code", "qty"]):
        commande[it.item_code] = commande.get(it.item_code, 0.0) + flt(it.qty)
    return [{"item_code": k, "commande": flt(commande.get(k), 6), "chargee": flt(voulu.get(k), 6)}
            for k in sorted(set(voulu) | set(commande)) if abs(flt(voulu.get(k)) - flt(commande.get(k))) > EPS]


@frappe.whitelist(methods=["POST"])
def creer_commande_achat(liste, conteneur=1, taux=None):
    """Brouillon de commande d'achat pour un conteneur de la liste (ou la commande déjà créée). `taux` : 1 unité de la
    devise de la liste en devise de la société (obligatoire hors dinar : aucun service de taux ne donne le dinar)."""
    _direction()
    doc = frappe.get_doc(LCI, liste)
    no = cint(conteneur) or 1
    existante = _commande_existante(doc.name, no)
    if existante:
        return existante.name
    if not doc.fournisseur:
        frappe.throw(_("La liste {0} n’a pas de fournisseur.").format(doc.name))
    lignes, a_commander, besoin = _a_commander(doc, no)
    m = _magasin()
    po = frappe.new_doc(PO)
    po.supplier = doc.fournisseur
    po.transaction_date = nowdate()
    po.schedule_date = besoin
    devise = doc.devise or _devise_societe()
    po.currency = devise
    if devise != _devise_societe():
        if flt(taux) <= 0:
            frappe.throw(_("Indiquez le taux : 1 {0} = combien de {1} ?").format(devise, _devise_societe()))
        po.conversion_rate = flt(taux)
    else:
        po.conversion_rate = 1
    po.ignore_pricing_rule = 1
    # Import : la TVA se paie en douane (montant sur la facture / la réception, comme les factures d'import passées),
    # pas au fournisseur — pas de ligne « TVA 19 % » tirée des modèles de taxe des articles.
    po.flags.dont_auto_add_taxes = True
    po.set_warehouse = m
    po.custom_lci = doc.name
    po.custom_lci_conteneur = no
    _remplir(po, a_commander, besoin, m)
    po.insert()
    # Le prix retenu fait foi, même si une liste de prix d'achat ou une règle de prix en propose un autre.
    for it, x in zip(po.items, a_commander):
        if abs(flt(it.rate) - flt(x["rate"])) > 0.01:
            frappe.throw(_("Le prix de {0} a été changé à la création ({1} au lieu de {2}).").format(it.item_code, it.rate, x["rate"]))
    doc.add_comment("Info", _("Commande d’achat {0} créée pour le conteneur {1} ({2} lignes).").format(po.name, no, len(lignes)))
    return po.name


# --------------------------------------------------------------------------- entrée en magasin

def responsable_par_defaut() -> str | None:
    """Celui qui compte et range : l'employé actif en mode « Stock & achats » dans les réglages de la prime."""
    from customization_app.prime_stock_achats import MODE

    for e in frappe.get_all("Config Prime Employe", filters={"parenttype": "Config Prime", "mode": MODE},
                            pluck="employee", order_by="idx"):
        if frappe.db.get_value("Employee", e, "status") == "Active":
            return e
    return None


def _montant_et_delais() -> tuple[float, tuple]:
    from customization_app import prime_stock_achats as PSA

    cfg = frappe.get_cached_doc("Config Prime") if frappe.db.exists("DocType", "Config Prime") else None
    def v(champ):
        x = cfg.get(champ) if cfg else None
        return PSA.DEFAUTS[champ] if x is None else x
    return flt(v("conteneur_montant")), (cint(v("conteneur_jours_100")), cint(v("conteneur_jours_50")), cint(v("conteneur_jours_20")))


@frappe.whitelist()
def commandes_a_recevoir():
    """Commandes d'achat d'import validées, pas entièrement reçues, sans vérification de conteneur en cours."""
    _direction()
    return frappe.db.sql("""
        select po.name, po.supplier, po.transaction_date, po.grand_total, po.currency, po.custom_lci,
               po.custom_lci_conteneur, (select count(*) from `tabPurchase Order Item` i where i.parent = po.name) nb_lignes
        from `tabPurchase Order` po left join `tabSupplier` s on s.name = po.supplier
        where po.docstatus = 1 and po.per_received < 100 and po.status not in ('Closed', 'Completed')
          and ifnull(po.custom_verification_conteneur, '') = ''
          and (ifnull(po.custom_lci, '') != '' or s.supplier_group = 'Importation')
        order by po.transaction_date desc, po.name desc limit 50""", as_dict=True)


def _creer_tache(v) -> str | None:
    if not v.responsable:
        return None
    from customization_app.api import compute_tache_color

    quand = get_datetime(f"{v.entree_magasin} {HEURE_TACHE}")
    nom = frappe.db.get_value("Employee", v.responsable, "employee_name") or v.responsable
    pleine = (echeances(v.entree_magasin, v.montant_prime, _montant_et_delais()[1]) or [{}])[0].get("jusqu_au")
    doc = frappe.get_doc({
        "doctype": "Tache de travail", "custom_type_dintervention": "Autre", "custom_choix_du_staff": v.responsable,
        "starts_on": quand, "ends_on": get_datetime(f"{v.entree_magasin} 10:30:00"), "temps": ">=2 heures", "status": "Open",
        "titre": "🚢 Conteneur à compter et ranger\n%s\n%s" % (v.fournisseur or v.purchase_order, nom),
        "subject": "Conteneur %s (%s) entré en magasin : compter par carton et ranger dans Stock › Vérif. › 🚢%s."
                   % (v.purchase_order, v.fournisseur or "", " — prime pleine si tout est rangé au plus tard le %s"
                      % frappe.utils.formatdate(pleine) if pleine else ""),
    })
    try:
        doc.color = compute_tache_color(doc)
    except Exception:
        pass
    doc.flags.ignore_permissions = True
    doc.flags.duree_fixee = True
    doc.insert()
    return doc.name


@frappe.whitelist(methods=["POST"])
def lancer(commande, entree, responsable=None):
    """« 🚢 Conteneur entré en magasin » : la direction pose la date sur une commande validée ; la fiche s'ouvre."""
    _direction()
    po = frappe.get_doc(PO, commande)
    if po.docstatus != 1:
        frappe.throw(_("Validez d’abord la commande d’achat {0}.").format(po.name))
    deja = po.get("custom_verification_conteneur")
    if deja and frappe.db.get_value(DOCTYPE, deja, "statut") != ANNULEE:
        return deja
    if not entree:
        frappe.throw(_("Indiquez la date d’entrée en magasin."))
    responsable = responsable or responsable_par_defaut()
    montant, _delais = _montant_et_delais()
    v = frappe.get_doc({"doctype": DOCTYPE, "purchase_order": po.name, "fournisseur": po.supplier,
                        "liste_commande": po.get("custom_lci"), "conteneur_no": po.get("custom_lci_conteneur"),
                        "statut": EN_COURS, "entree_magasin": getdate(entree), "responsable": responsable,
                        "montant_prime": montant, "lance_par": frappe.session.user, "lance_le": now_datetime()})
    for it in po.items:
        attendu = flt(it.qty) - flt(it.received_qty)
        if attendu <= EPS:
            continue
        qpc = flt(it.get("custom_qte_par_carton"))
        nb = cint(it.get("custom_cartons")) or cartons(attendu, qpc)
        v.append("lignes", {"item_code": it.item_code, "item_name": it.item_name, "po_item": it.name,
                            "marque": it.get("custom_marque_expedition") or it.item_code, "qte_attendue": flt(attendu, 6),
                            "qte_par_carton": qpc or 0, "cartons_attendus": nb, "a_ouvrir": a_ouvrir(nb)})
    if not v.lignes:
        frappe.throw(_("Tout est déjà reçu sur {0}.").format(po.name))
    _recalculer(v)
    v.flags.ignore_permissions = True
    v.insert()
    tache = _creer_tache(v)
    if tache:
        v.db_set("tache", tache, update_modified=False)
    po.db_set({"custom_entree_magasin": getdate(entree), "custom_verification_conteneur": v.name}, update_modified=False)
    po.add_comment("Info", _("Entrée en magasin le {0} : vérification {1} ouverte.").format(frappe.utils.formatdate(entree), v.name))
    return v.name


# --------------------------------------------------------------------------- état et détail

def _recalculer(v) -> None:
    b = bilan([l.as_dict() for l in v.lignes])
    v.nb_lignes, v.nb_comptees, v.nb_ecarts = b["nb_lignes"], b["nb_comptees"], b["nb_ecarts"]


def _actions(v, direction: bool, valideur: bool | None = None) -> list[str]:
    valideur = direction if valideur is None else valideur
    if v.statut == EN_COURS:
        return ["compter", "terminer"] + (["annuler"] if direction else [])
    if v.statut == A_VALIDER:
        return (["valider", "renvoyer"] if valideur else []) + (["annuler"] if direction else [])
    return []


def _resume(v, direction: bool, delais, valideur: bool | None = None) -> dict:
    from customization_app.prime_stock_achats import prime_conteneur

    fin = getdate(v.termine_le) if v.termine_le and v.statut in (A_VALIDER, VALIDEE) else None
    p = prime_conteneur(v.montant_prime, v.entree_magasin, fin, delais) or {}
    return {"name": v.name, "statut": v.statut, "purchase_order": v.purchase_order, "fournisseur": v.fournisseur,
            "liste_commande": v.liste_commande, "conteneur_no": v.conteneur_no, "entree_magasin": str(v.entree_magasin),
            "responsable": v.responsable, "responsable_nom": v.responsable_nom, "montant_prime": flt(v.montant_prime),
            "nb_lignes": cint(v.nb_lignes), "nb_comptees": cint(v.nb_comptees), "nb_ecarts": cint(v.nb_ecarts),
            "termine_le": str(v.termine_le) if v.termine_le else None, "termine_par": v.termine_par,
            "valide_le": str(v.valide_le) if v.valide_le else None, "purchase_receipt": v.purchase_receipt,
            "renvois": cint(v.renvois), "motif_renvoi": v.motif_renvoi, "motif_annulation": v.motif_annulation,
            "echeances": echeances(v.entree_magasin, v.montant_prime, delais),
            "jours": p.get("jours"), "part_delai": p.get("part_delai"), "prime": p.get("prime") if v.statut == VALIDEE else 0.0,
            "pas_commence": getdate(v.entree_magasin) > getdate(nowdate()),
            "actions": _actions(v, direction, valideur)}


CHAMPS_RESUME = ["name", "statut", "purchase_order", "fournisseur", "liste_commande", "conteneur_no", "entree_magasin",
                 "responsable", "responsable_nom", "montant_prime", "nb_lignes", "nb_comptees", "nb_ecarts", "termine_le",
                 "termine_par", "valide_le", "purchase_receipt", "renvois", "motif_renvoi", "motif_annulation"]


@frappe.whitelist()
def etat():
    """Bloc « 🚢 Conteneurs » de l'onglet Vérif. : fiches ouvertes, dernières fermées, commandes à lancer."""
    if not peut_compter() or not frappe.db.table_exists(DOCTYPE):
        return {"autorise": False}
    direction, valideur = direction_autorisee(), peut_valider()
    delais = _montant_et_delais()[1]
    ouvertes = frappe.get_all(DOCTYPE, filters={"statut": ["in", OUVERTES]}, fields=CHAMPS_RESUME, order_by="entree_magasin, name")
    fermees = frappe.get_all(DOCTYPE, filters={"statut": ["in", [VALIDEE, ANNULEE]]}, fields=CHAMPS_RESUME,
                             order_by="modified desc", limit=5)
    defaut = responsable_par_defaut() if direction else None
    return {"autorise": True, "direction": direction, "valideur": valideur,
            "responsable_defaut": {"name": defaut, "nom": frappe.db.get_value("Employee", defaut, "employee_name")} if defaut else None,
            "ouvertes": [_resume(v, direction, delais, valideur) for v in ouvertes],
            "fermees": [_resume(v, direction, delais, valideur) for v in fermees],
            "a_lancer": len(commandes_a_recevoir()) if direction else 0}


def _zones() -> list[dict]:
    from customization_app.inventaire_magasin import zones_de_l_espace

    return [{"name": z.name, "code": z.code or z.name} for z in zones_de_l_espace() if not z.est_espace]


@frappe.whitelist()
def detail(name):
    """La feuille de comptage. À l'aveugle pour celui qui compte : la quantité attendue et la quantité par carton d'une
    ligne ne lui sont données qu'une fois la ligne comptée."""
    _comptage()
    v = frappe.get_doc(DOCTYPE, name)
    direction, valideur = direction_autorisee(), peut_valider()
    delais = _montant_et_delais()[1]
    from customization_app.zones_magasin import DOCTYPE_LIEN

    codes = [l.item_code for l in v.lignes if l.item_code]
    zones = _zones()
    du_magasin = {z["name"] for z in zones}         # la réception entre au Magasin : ses zones seulement (pas le Hall)
    ranges = {}
    for r in frappe.get_all(DOCTYPE_LIEN, filters={"parenttype": "Item", "parent": ["in", codes or [""]]},
                            fields=["parent", "zone"], order_by="idx"):
        if r.zone in du_magasin:
            ranges.setdefault(r.parent, []).append(r.zone)
    lignes = []
    for l in v.lignes:
        voit = valideur or cint(l.compte) or v.statut != EN_COURS
        lignes.append({"name": l.name, "item_code": l.item_code, "item_name": l.item_name, "marque": l.marque,
                       "hors_commande": cint(l.hors_commande), "cartons_attendus": cint(l.cartons_attendus),
                       "a_ouvrir": cint(l.a_ouvrir),
                       "qte_attendue": flt(l.qte_attendue) if voit else None,
                       "qte_par_carton": flt(l.qte_par_carton) if voit else None,
                       "cartons_recus": cint(l.cartons_recus), "pieces_par_carton": flt(l.pieces_par_carton),
                       "pieces_en_plus": flt(l.pieces_en_plus), "abimees": flt(l.abimees),
                       "qte_comptee": flt(l.qte_comptee), "ecart": flt(l.ecart) if voit else None, "compte": cint(l.compte),
                       "zone": l.zone, "zones_article": ranges.get(l.item_code, []), "photo": l.photo,
                       "commentaire": l.commentaire, "compte_par": l.compte_par})
    return {"fiche": _resume(v, direction, delais, valideur), "lignes": lignes, "zones": zones, "direction": direction,
            "valideur": valideur,
            "bilan": bilan([l.as_dict() for l in v.lignes])}


# --------------------------------------------------------------------------- comptage

def _ouverte(name, statut=EN_COURS):
    v = frappe.get_doc(DOCTYPE, name)
    if v.statut != statut:
        frappe.throw(_("La vérification {0} est « {1} ».").format(v.name, v.statut))
    return v


@frappe.whitelist(methods=["POST"])
def enregistrer(name, lignes):
    """Enregistre les lignes saisies (au fil de l'eau, plusieurs personnes peuvent compter en même temps)."""
    _comptage()
    v = _ouverte(name)
    saisies = frappe.parse_json(lignes) if isinstance(lignes, str) else (lignes or [])
    par_nom = {l.name: l for l in v.lignes}
    zones = {z["name"] for z in _zones()}
    for s in saisies:
        l = par_nom.get(s.get("name"))
        if not l:
            continue
        c, p, plus, ab = cint(s.get("cartons_recus")), flt(s.get("pieces_par_carton")), flt(s.get("pieces_en_plus")), flt(s.get("abimees"))
        erreur = controler_saisie(c, p, plus, ab)
        if erreur:
            frappe.throw(_("{0} : {1}.").format(l.marque or l.item_code, erreur))
        zone = s.get("zone") or None
        if zone and zone not in zones:
            frappe.throw(_("{0} n’est pas une zone du Magasin.").format(zone))
        l.cartons_recus, l.pieces_par_carton, l.pieces_en_plus, l.abimees = c, p, plus, ab
        l.qte_comptee = quantite_comptee(c, p, plus)
        l.ecart = flt(l.qte_comptee - flt(l.qte_attendue), 6)
        l.zone = zone
        if "commentaire" in s:
            l.commentaire = s.get("commentaire") or None
        if "photo" in s:
            l.photo = s.get("photo") or None
        l.compte = 1
        l.compte_par, l.compte_le = frappe.session.user, now_datetime()
    _recalculer(v)
    v.flags.ignore_permissions = True
    v.save()
    return detail(v.name)


@frappe.whitelist(methods=["POST"])
def ajouter_article(name, item_code):
    """Un article trouvé dans le conteneur mais absent de la commande : une ligne « hors commande » (attendu 0)."""
    _comptage()
    v = _ouverte(name)
    if not frappe.db.exists("Item", item_code):
        frappe.throw(_("Article inconnu : {0}.").format(item_code))
    v.append("lignes", {"item_code": item_code, "item_name": frappe.db.get_value("Item", item_code, "item_name"),
                        "marque": _("hors commande"), "hors_commande": 1, "qte_attendue": 0})
    _recalculer(v)
    v.flags.ignore_permissions = True
    v.save()
    return detail(v.name)


@frappe.whitelist(methods=["POST"])
def terminer(name, note=None):
    """« Tout est compté et rangé » : la fiche passe à la direction. C'est cette date qui compte pour la prime."""
    _comptage()
    v = _ouverte(name)
    manque = reste_a_faire([l.as_dict() for l in v.lignes])
    if manque:
        frappe.throw("<br>".join(frappe.utils.escape_html(m) for m in manque[:15])
                     + ("<br>…" if len(manque) > 15 else ""), title=_("Pas encore terminé"))
    v.statut, v.termine_le, v.termine_par = A_VALIDER, now_datetime(), frappe.session.user
    if note:
        v.note = note
    _recalculer(v)
    v.flags.ignore_permissions = True
    v.save()
    return _resume(v, direction_autorisee(), _montant_et_delais()[1], peut_valider())


@frappe.whitelist(methods=["POST"])
def renvoyer(name, motif):
    """La direction ou Nejib renvoie la fiche (« zone B2 pas rangée ») : c'est le prochain « Terminé » qui comptera."""
    _valideur()
    v = _ouverte(name, A_VALIDER)
    v.statut, v.renvois, v.motif_renvoi = EN_COURS, cint(v.renvois) + 1, motif
    v.flags.ignore_permissions = True
    v.save()
    v.add_comment("Info", _("Renvoyée : {0}").format(motif or ""))
    return _resume(v, direction_autorisee(), _montant_et_delais()[1], True)


@frappe.whitelist(methods=["POST"])
def valider(name):
    """Brouillon de réception d'achat aux quantités comptées (abîmées déduites), zones posées, tâche terminée.
    La direction ou Nejib."""
    _valideur()
    v = _ouverte(name, A_VALIDER)
    pr = _brouillon_reception(v)
    from customization_app import zones_magasin as Z

    for l in v.lignes:
        if l.item_code and l.zone and flt(l.qte_comptee) > EPS and Z._ajouter(l.item_code, l.zone):
            Z._resynchroniser(l.item_code)
    v.statut, v.valide_par, v.valide_le, v.purchase_receipt = VALIDEE, frappe.session.user, now_datetime(), pr
    v.flags.ignore_permissions = True
    v.save()
    if v.tache:
        frappe.db.set_value("Tache de travail", v.tache, "status", "Completed")
    return {"purchase_receipt": pr, "fiche": _resume(v, direction_autorisee(), _montant_et_delais()[1], True)}


def _brouillon_reception(v) -> str | None:
    from erpnext.buying.doctype.purchase_order.purchase_order import make_purchase_receipt

    par_ligne = {l.po_item: l for l in v.lignes if l.po_item}
    pr = make_purchase_receipt(v.purchase_order)
    m = _magasin()
    gardees = []
    for it in pr.items:
        l = par_ligne.get(it.purchase_order_item)
        if not l:
            continue
        bonnes = max(flt(l.qte_comptee) - flt(l.abimees), 0)
        if bonnes <= EPS:
            continue
        it.qty = it.received_qty = bonnes
        it.rejected_qty = 0
        it.warehouse = m
        gardees.append(it)
    if not gardees:
        return None
    pr.set("items", gardees)
    pr.set_warehouse = m
    notes = [_("Comptée par carton : {0}.").format(v.name)]
    ab = [f"{flt(l.abimees):g} × {l.item_code}" for l in v.lignes if flt(l.abimees) > EPS]
    hc = [f"{flt(l.qte_comptee):g} × {l.item_code}" for l in v.lignes if cint(l.hors_commande) and flt(l.qte_comptee) > EPS]
    if ab:
        notes.append(_("Abîmées, non entrées : {0}.").format(", ".join(ab)))
    if hc:
        notes.append(_("Trouvées hors commande, non entrées : {0}.").format(", ".join(hc)))
    pr.remarks = " ".join(notes)
    # Douane, transport, transitaire, frais LC : les frais d'approche de la commande (frais_approche.py), versés dans
    # la valeur du stock quand la direction valide la réception (« ✅ Valider avec les frais d'approche »). La recopie
    # depuis la commande a déjà tiré les lignes « TVA 19 % » des modèles de taxe des articles : on les retire, et on
    # empêche qu'elles reviennent (la TVA d'import se paie en douane et se déduit).
    pr.set("taxes", [])
    pr.taxes_and_charges = None
    pr.flags.dont_auto_add_taxes = True
    pr.flags.ignore_permissions = True        # geste réservé (_valideur) : Nejib n'a pas forcément le droit de créer une réception
    pr.insert()
    return pr.name


@frappe.whitelist(methods=["POST"])
def annuler(name, motif):
    """La direction abandonne la fiche : la commande peut être relancée."""
    _direction()
    v = frappe.get_doc(DOCTYPE, name)
    if v.statut not in OUVERTES:
        frappe.throw(_("La vérification {0} est « {1} ».").format(v.name, v.statut))
    v.statut, v.annule_par, v.motif_annulation = ANNULEE, frappe.session.user, motif
    v.flags.ignore_permissions = True
    v.save()
    if v.tache:
        frappe.db.set_value("Tache de travail", v.tache, "status", "Cancelled")
    if frappe.db.get_value(PO, v.purchase_order, "custom_verification_conteneur") == v.name:
        frappe.db.set_value(PO, v.purchase_order, {"custom_verification_conteneur": None, "custom_entree_magasin": None},
                            update_modified=False)
    return _resume(v, True, _montant_et_delais()[1])


# --------------------------------------------------------------------------- prime

def pour_la_prime(montant_defaut: float = 0.0) -> list[dict]:
    """Les conteneurs pour la prime « Stock & achats » (forme de `prime_stock_achats.config`) : arrivée = entrée en
    magasin ; rangé le = le « Terminé » (payé une fois la fiche validée ; « À valider » = pas encore payé)."""
    if not frappe.db.table_exists(DOCTYPE):
        return []
    out = []
    for v in frappe.get_all(DOCTYPE, filters={"statut": ["in", [EN_COURS, A_VALIDER, VALIDEE]], "responsable": ["is", "set"]},
                            fields=["name", "statut", "responsable", "entree_magasin", "termine_le", "montant_prime",
                                    "purchase_order"], order_by="entree_magasin"):
        fini = v.statut in (A_VALIDER, VALIDEE) and v.termine_le
        out.append({"name": v.name, "employee": v.responsable, "arrivee": str(v.entree_magasin),
                    "range_le": str(getdate(v.termine_le)) if fini else None, "a_valider": v.statut == A_VALIDER,
                    "montant": flt(v.montant_prime) or flt(montant_defaut), "facture": v.purchase_order,
                    "remarque": v.name, "verification": v.name})
    return out
