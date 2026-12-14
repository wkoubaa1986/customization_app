"""Audit en lecture seule du catalogue. Les propositions se préparent dans une session Articles."""
from collections import defaultdict
from html import unescape
import re
import unicodedata

from customization_app import detecteur_prix as prix
from customization_app import detecteur_unites as unites


CATEGORIES = ("prix", "tva", "fiche_incomplete", "groupe", "doublons", "unites", "ensembles", "variantes", "garanties")
GRAVITES = ("bloquant", "à corriger", "à vérifier")
OUTILS = {
    "detecter_erreurs_catalogue": (
        "Auditer en lecture seule la source ou la copie désignée par session. Les totaux couvrent toutes les anomalies du filtre. "
        "Expliquer le constat et demander l’accord avant d’utiliser la proposition dans une session isolée. "
        "Sur la source, remplacer <session> par l’identifiant de la copie avant la correction et sa revue humaine.",
        {"categories": ["array", "Contrôles à effectuer (tous par défaut)", {"items": {"type": "string", "enum": list(CATEGORIES)}}],
         "groupe": ["string", "Groupe exact, descendants inclus"], "article": ["string", "Code article exact"],
         "limite": ["integer", "Nombre maximal d’anomalies renvoyées", {"minimum": 1, "maximum": 200}],
         "debut": ["integer", "Position dans les anomalies triées par gravité", {"minimum": 0}]}, False, [])
}


def _normaliser(nom):
    texte = unicodedata.normalize("NFKD", (nom or "").casefold())
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return " ".join(re.findall(r"[^\W_]+", texte))


def filtres(categories, groupe, article, limite, debut):
    if categories is None:
        categories = CATEGORIES
    elif (not isinstance(categories, list) or not categories
          or any(not isinstance(c, str) or c not in CATEGORIES for c in categories)):
        raise ValueError("Choisir une ou plusieurs catégories parmi " + ", ".join(CATEGORIES) + ".")
    if type(limite) is not int or not 1 <= limite <= 200 or type(debut) is not int or debut < 0:
        raise ValueError("Indiquer une limite de 1 à 200 et un début entier positif ou nul.")
    if any(v is not None and (not isinstance(v, str) or not v.strip()) for v in (groupe, article)):
        raise ValueError("Le groupe et l’article doivent être des identifiants texte.")
    return [c for c in CATEGORIES if c in categories]


def _ascendance(groupe, groupes):
    chaine = []
    while groupe and groupe not in chaine:
        chaine.append(groupe)
        groupe = groupes.get(groupe, {}).get("parent_item_group")
    return chaine


def _fiche(item, signaler):
    code = item["name"]
    description = unescape(re.sub(r"<[^>]*>", "", item.get("description") or "")).strip()
    for manque, libelle, texte in (("image", "image", item.get("image")),
                                    ("description", "description", description), ("marque", "marque", item.get("brand"))):
        if not (texte or "").strip():
            signaler("fiche_incomplete", "fiche_sans_" + manque, "à corriger", [code],
                     f"La fiche ne contient aucune {libelle}.")
    if item.get("custom_sync_avec_woocommerce") and (item.get("weight_per_unit") or 0) <= 0:
        signaler("fiche_incomplete", "fiche_sans_poids", "à corriger", [code],
                 "L’article est synchronisé avec le site et son poids unitaire manque.")


def _doublons(items, fournisseurs, selection, signaler):
    noms, references = defaultdict(set), defaultdict(set)
    for code, item in items.items():
        nom = _normaliser(item.get("item_name"))
        if nom:
            noms[nom].add(code)
    for ligne in fournisseurs:
        reference = (ligne.get("supplier_part_no") or "").strip().casefold()
        if reference and ligne.get("supplier") and ligne["parent"] in items:
            references[ligne["supplier"], reference].add(ligne["parent"])
    for nom, articles in noms.items():
        if len(articles) > 1 and not articles.isdisjoint(selection):
            signaler("doublons", "doublon_nom", "à vérifier", sorted(articles),
                     f"Ces articles partagent le nom normalisé « {nom} ».")
    for (fournisseur, reference), articles in references.items():
        if len(articles) > 1 and not articles.isdisjoint(selection):
            signaler("doublons", "doublon_fournisseur", "à vérifier", sorted(articles),
                     f"Ces articles portent la référence {reference} chez {fournisseur}.")


def analyser(donnees, categories, groupe=None, article=None, limite=50, debut=0):
    items, groupes = donnees["items"], donnees["groupes"]
    chaines = {g: _ascendance(g, groupes) for g in groupes}
    selection = {c for c, i in items.items() if (not article or c == article)
                 and (not groupe or groupe in chaines.get(i.get("item_group"), []))}
    totaux = dict.fromkeys(categories, 0)
    anomalies = []

    def signaler(categorie, code, gravite, articles, constat, proposition="décision humaine"):
        totaux[categorie] += 1
        anomalies.append(dict(categorie=categorie, code=code, gravite=gravite, articles=articles,
                              constat=constat, proposition=proposition))

    if "doublons" in categories:
        _doublons(items, donnees["fournisseurs"], selection, signaler)
    if "unites" in categories:
        mesures = unites.mesures_standard(donnees["standards"])
    if "prix" in categories:
        couts = prix.couts_stock(items, donnees["marge"], donnees["bins"])

    for code in selection:
        item = items[code]
        famille = item.get("item_group")
        if "prix" in categories:
            composants = donnees["composants"].get(code, [])
            cout = prix.cout_article(item, composants, couts, donnees["facteurs"])
            prix.verifier(item, donnees["tarifs"].get(code, []), donnees["facteurs"][code], cout,
                          donnees["taxes"][code]["tva"], donnees["marge"], donnees["devise"], donnees["jour"], signaler)
        if "tva" in categories:
            taxe = donnees["taxes"][code]
            modeles = {**taxe.get("modeles", {}), taxe["template"]: taxe["tva"]}
            for modele, taux in modeles.items():
                if taux not in (7, 19):
                    constat = (f"Le modèle {modele} ne donne pas une TVA de 7 ou 19 %."
                               if modele else "Aucun modèle de TVA applicable à l’article ou à son groupe.")
                    signaler("tva", "tva_modele_invalide", "à corriger", [code], constat)
        if "fiche_incomplete" in categories:
            _fiche(item, signaler)
        if "groupe" in categories and groupes.get(famille, {}).get("is_group"):
            signaler("groupe", "groupe_parent", "à corriger", [code], f"L’article est rangé dans le groupe parent {famille}.")
        if "unites" in categories:
            unites.verifier(item, donnees["facteurs"][code], mesures, signaler)
        if "ensembles" in categories:
            for comp in donnees["composants"].get(code, []):
                ref = comp["item_code"]
                if ref not in items or items[ref].get("disabled"):
                    etat = "introuvable" if ref not in items else "désactivé"
                    signaler("ensembles", "ensemble_composant_indisponible", "bloquant", [code],
                             f"Le composant {ref} de l’ensemble est {etat}.")
        if "variantes" in categories and item.get("variant_of") and item.get("variant_based_on") != "Manufacturer":
            attributs = donnees["attributs"]
            valeurs = attributs.get(code, {})
            for attr in sorted(set(valeurs) | set(attributs.get(item["variant_of"], {}))):
                if not str(valeurs.get(attr) or "").strip():
                    signaler("variantes", "variante_valeur_manquante", "à corriger", [code],
                             f"La variante ne renseigne pas l’attribut {attr}.")
        if "garanties" in categories and prix.vendable(item):
            if code not in donnees["articles_garantis"] and donnees["groupes_garantis"].isdisjoint(chaines.get(famille, [])):
                signaler("garanties", "garantie_absente", "à vérifier", [code],
                         "Aucune garantie active ne s’applique à cet article vendable ou à ses groupes.")

    anomalies.sort(key=lambda a: (GRAVITES.index(a["gravite"]), CATEGORIES.index(a["categorie"]), a["articles"], a["code"], a["constat"]))
    fin = debut + limite
    return {"totaux": totaux, "total": len(anomalies), "anomalies": anomalies[debut:fin],
            "debut_suivant": fin if fin < len(anomalies) else None}


def detecter_erreurs_catalogue(categories=None, groupe=None, article=None, limite=50, debut=0):
    import frappe
    from customization_app.lecture_detecteur_catalogue import charger

    frappe.only_for(("Assistant Articles", "Item Manager", "System Manager"))
    try:
        categories = filtres(categories, groupe, article, limite, debut)
    except ValueError as exc:
        frappe.throw(str(exc))
    return analyser(charger(categories), categories, groupe, article, limite, debut)
