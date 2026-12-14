"""Contrôles des conversions ERPNext et des contenances annoncées."""
from collections import defaultdict, deque
from itertools import combinations
from math import isclose, isfinite
import re


NOMBRE = r"\d+(?:[.,]\d+)?"
CONTENANCE = re.compile(rf"(?<![\d.,])({NOMBRE})\s*(kg|g|mg|ml|cl|dl|l)\b", re.I)
SYMBOLES = {"g": "gram", "mg": "milligram", "l": "litre", "ml": "millilitre",
            "cl": "centilitre", "dl": "decilitre", "kg": "kg"}
PIECES = {"pièce", "piece", "nos", "unit", "unité"}


def mesures_standard(lignes):
    """Quantité d’une unité dans une base commune par composante de la table ERPNext."""
    graphes = defaultdict(lambda: defaultdict(dict))
    for ligne in lignes:
        valeur = float(ligne["value"] or 0)
        if valeur <= 0 or not isfinite(valeur):
            continue
        graphe = graphes[ligne["category"]]
        source, cible = (ligne[k].casefold() for k in ("from_uom", "to_uom"))
        graphe[source][cible] = 1 / valeur
        graphe[cible][source] = valeur
    mesures = {}
    for categorie, graphe in graphes.items():
        visites = set()
        for racine in graphe:
            if racine in visites:
                continue
            dimension = (categorie, racine)
            file = deque([(racine, 1.0)])
            while file:
                # Privilégier les rapports directs aux chaînes de valeurs arrondies.
                nom, taille = file.popleft()
                if nom in visites:
                    continue
                visites.add(nom)
                mesures[nom] = dimension, taille
                file.extend((voisin, taille * ratio) for voisin, ratio in graphe[nom].items() if voisin not in visites)
    return mesures


def _mesure(unite, mesures):
    nom = unite.strip().casefold()
    if nom in mesures:
        return mesures[nom]
    match = re.fullmatch(rf"({NOMBRE})\s*([^\d]+)", nom)
    quantite, base = (float(match[1].replace(",", ".")), match[2]) if match else (1, nom)
    mesure = mesures.get(SYMBOLES.get(base, base))
    if mesure and quantite > 0:
        return mesure[0], quantite * mesure[1]


def verifier(item, facteurs, mesures, signaler):
    code = item["name"]
    stock = item["stock_uom"]
    if not isclose(facteurs.get(stock, 1), 1):
        signaler("unites", "unites_facteur_stock", "à corriger", [code],
                 f"La fiche donne à sa propre unité de stock {stock} un facteur différent de 1.")
    connues = {u: m for u in facteurs if (m := _mesure(u, mesures))}
    for a, b in combinations(sorted(facteurs), 2):
        if not isclose(facteurs[a], facteurs[b]):
            continue
        ma, mb = connues.get(a), connues.get(b)
        if ma and mb and ma[0] == mb[0] and not isclose(ma[1], mb[1], rel_tol=1e-5):
            signaler("unites", "unites_facteur_identique", "à corriger", [code],
                     f"{a} et {b} ont le même facteur alors que la table ERPNext donne 1 {a} pour {ma[1]/mb[1]:.6g} {b}.")
        elif (ma and b.casefold() in PIECES) or (mb and a.casefold() in PIECES):
            signaler("unites", "unites_piece_mesure", "à vérifier", [code],
                     f"Le même facteur pour {a} et {b} demande de confirmer le contenu d’une pièce.")

    # Une capacité de machine (p. ex. « réservoir 25 L » vendu uniquement à la pièce)
    # ne décrit pas nécessairement son conditionnement de vente.
    trouvees = set()
    for nombre, symbole in CONTENANCE.findall(code + " " + (item.get("item_name") or "")):
        annonce = _mesure(nombre + symbole, mesures)
        if not annonce or annonce in trouvees:
            continue
        trouvees.add(annonce)
        comparables = [u for u, m in connues.items() if m[0] == annonce[0] and facteurs[u] > 0]
        conditionnement = (re.search(rf"-{re.escape(nombre)}\s*{symbole}$", code, re.I)
                           or re.search(r"\b(sac|sachet|bidon|flacon)\b", item.get("item_name") or "", re.I))
        if not comparables and not conditionnement:
            continue
        # Ramener la contenance aux unités de stock avec une mesure de la fiche.
        # Elle peut correspondre à la base elle-même ou à une ligne de conditionnement.
        if any(isclose(annonce[1] / connues[u][1] * facteurs[u], f, rel_tol=1e-5)
               for u in comparables for f in facteurs.values()):
            continue
        signaler("unites", "unites_contenance_absente", "à vérifier", [code],
                 f"La désignation annonce {nombre} {symbole}, sans facteur correspondant dans la fiche.")
