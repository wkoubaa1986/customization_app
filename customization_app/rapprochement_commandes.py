"""Affecter un reliquat à sa commande livrée, sans inventer un BL ni une date.

La dette native reste inchangée. L'égalité TTC autorise seulement une attribution
au périmètre de la commande source ; les contradictions de répartition entre ses
BL restent présentes dans les anomalies du lecteur et du moteur.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


MILLIEME = Decimal("0.001")
ZERO = Decimal("0.000")


class _Refus(ValueError):
    pass


def _montant(value, champ):
    try:
        if value is None or isinstance(value, bool):
            raise InvalidOperation
        montant = Decimal(str(value))
        if not montant.is_finite() or montant < 0:
            raise InvalidOperation
        return montant.quantize(MILLIEME, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise _Refus(f"Montant absent, négatif ou invalide : {champ}.") from exc


def _nom(value):
    return value.strip() if isinstance(value, str) else ""


def _jour(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def _lignes(value, nom):
    if not isinstance(value, (list, tuple)) or any(not isinstance(r, Mapping) for r in value):
        raise _Refus(f"Liste des {nom} absente ou invalide.")
    return value


def _identite(row, identite):
    # Les pièces du lecteur n'ont pas toutes ces métadonnées. Lorsqu'elles
    # sont fournies, elles ne peuvent contredire l'en-tête validé de commande.
    for champ, attendu in identite.items():
        if champ in row and _nom(row[champ]) != attendu:
            raise _Refus(f"Identité de {champ} incohérente avec la commande source.")


def _affecter(donnees, ventilation, jour):
    if not isinstance(donnees, Mapping) or not isinstance(ventilation, Mapping):
        raise _Refus("Sources de commande ou de ventilation invalides.")
    inconnu = _montant(ventilation.get("a_rapprocher"), "reliquat à rapprocher")
    if inconnu == ZERO:
        return {"montant": 0.0, "affectations": []}
    aujourd_hui = _jour(jour)
    if aujourd_hui is None:
        raise _Refus("Date d'analyse absente ou invalide.")
    identite = {champ: _nom(donnees.get(champ)) for champ in ("commande", "client", "company", "currency")}
    if not all(identite.values()):
        raise _Refus("Commande, client, société ou devise source non identifiés.")
    if any(_nom(ventilation.get(champ)) != identite[champ] for champ in ("commande", "client")):
        raise _Refus("La ventilation ne concerne pas la commande et le client source.")
    _identite(ventilation, identite)
    commande = identite["commande"]
    if donnees.get("complet") is not True or donnees.get("fifo_fiable") is not True:
        raise _Refus("Livraison totale ou fiabilité des pièces source non confirmée.")
    if _montant(donnees.get("montant_non_livre"), "part non livrée") != ZERO:
        raise _Refus("La commande n'est pas entièrement livrée.")
    if "docstatus" in donnees and donnees["docstatus"] != 1:
        raise _Refus("La commande source n'est pas validée.")

    commercial = _montant(donnees.get("total"), "total commercial")
    lots = {}
    for row in _lignes(donnees.get("livraisons"), "livraisons"):
        _identite(row, identite)
        bl, date_bl = _nom(row.get("bl")), _jour(row.get("jour"))
        if not bl or bl in lots or not date_bl or date_bl > aujourd_hui or row.get("is_return"):
            raise _Refus("BL absent, répété, futur ou retour non valorisé.")
        lots[bl] = {"montant": _montant(row.get("montant"), f"BL {bl}"), "jour": date_bl}
    if not lots or commercial <= ZERO or sum((l["montant"] for l in lots.values()), ZERO) != commercial:
        raise _Refus("Le total commercial n'est pas exactement rapproché des BL livrés.")

    groupes = {}
    for cle in ("dettes", "couvertures"):
        pieces = {}
        for row in _lignes(donnees.get(cle), cle):
            _identite(row, identite)
            piece = _nom(row.get("piece"))
            if (not piece or piece.startswith("solde:") or piece in pieces
                    or (row.get("piece_type") or "Payment Entry") not in ("Payment Entry", "Journal Entry")):
                raise _Refus("Pièce absente, synthétique, répétée ou de nature non prise en charge.")
            cibles = row.get("cibles") or []
            if isinstance(cibles, str):
                cibles = [cibles]
            if not isinstance(cibles, (list, tuple)) or any(not isinstance(c, str) or c not in lots for c in cibles):
                raise _Refus("Une pièce vise une livraison hors de la commande source.")
            if row.get("jour") and (not _jour(row["jour"]) or _jour(row["jour"]) > aujourd_hui):
                raise _Refus("Une pièce possède une date invalide ou postérieure à l'analyse.")
            pieces[piece] = {"montant": _montant(row.get("montant"), piece), "cibles": set(cibles)}
        groupes[cle] = pieces
    dettes, couvertures = groupes["dettes"], groupes["couvertures"]
    if set(dettes) & set(couvertures):
        raise _Refus("Une même pièce apparaît comme dette et comme couverture.")
    total_dettes = sum((p["montant"] for p in dettes.values()), ZERO)
    total_couvertures = sum((p["montant"] for p in couvertures.values()), ZERO)
    if not dettes or total_dettes <= ZERO:
        raise _Refus("La commande source n'a plus de dette ouverte.")

    frais_total, frais_vus = ZERO, set()
    for frais in _lignes(donnees.get("frais_fixes"), "frais fixes"):
        _identite(frais, identite)
        montant = _montant(frais.get("montant"), "frais fixes")
        if (frais.get("doctype") != "Sales Order" or _nom(frais.get("name")) != commande
                or not _nom(frais.get("compte")) or montant <= ZERO):
            raise _Refus("Frais fixes non documentés sur la commande source.")
        # Le lecteur actuel ne fournit pas l'identifiant de ligne de taxe :
        # deux descriptions strictement identiques ne prouvent pas deux frais.
        cle = (frais["doctype"], frais["name"], frais["compte"], _nom(frais.get("description")), montant)
        if cle in frais_vus:
            raise _Refus("Frais fixes répétés : leur unicité n'est pas prouvée.")
        frais_vus.add(cle)
        frais_total += montant
    total_ttc = commercial + frais_total
    if total_ttc != total_couvertures + total_dettes:
        raise _Refus("Le TTC documenté ne correspond pas exactement aux couvertures et à la dette.")

    total_ventile = _montant(ventilation.get("total"), "dette ventilée")
    livree = _montant(ventilation.get("livree"), "dette rattachée aux BL")
    non_livree = _montant(ventilation.get("non_livree"), "dette non livrée")
    if total_ventile != total_dettes or non_livree != ZERO or total_ventile != livree + inconnu:
        raise _Refus("Les catégories de ventilation ne conservent pas exactement la dette native.")
    dates_par_piece, dates_par_bl, affectations_vues = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO), set()
    for ligne in _lignes(ventilation.get("livraisons"), "affectations aux BL"):
        _identite(ligne, identite)
        piece, bl = _nom(ligne.get("piece")), _nom(ligne.get("bl"))
        if piece not in dettes or bl not in lots or (piece, bl) in affectations_vues:
            raise _Refus("Affectation BL répétée ou étrangère aux pièces de la commande.")
        if _jour(ligne.get("jour")) != lots[bl]["jour"] or (dettes[piece]["cibles"] and bl not in dettes[piece]["cibles"]):
            raise _Refus("L'affectation BL contredit la date ou la référence de sa pièce.")
        montant = _montant(ligne.get("montant"), "affectation BL")
        affectations_vues.add((piece, bl))
        dates_par_piece[piece] += montant
        dates_par_bl[bl] += montant
    if sum(dates_par_piece.values(), ZERO) != livree or any(dates_par_bl[bl] > lots[bl]["montant"] for bl in dates_par_bl):
        raise _Refus("Les montants déjà affectés aux BL sont incohérents.")
    reliquats = {piece: dette["montant"] - dates_par_piece[piece] for piece, dette in dettes.items()}
    if any(montant < ZERO for montant in reliquats.values()) or sum(reliquats.values(), ZERO) != inconnu:
        raise _Refus("Le reliquat par pièce ne correspond pas au montant encore à rapprocher.")
    preuve = (f"La commande {commande} est entièrement livrée. Son TTC documenté de {total_ttc:.3f} DT "
              f"correspond aux montants couverts de {total_couvertures:.3f} DT et à la dette de {total_dettes:.3f} DT. "
              "Le reliquat est affecté à cette commande, sans attribution à un BL ni à une échéance.")
    affectations = [{"commande": commande, "piece": piece, "montant": float(montant),
                     "methode": "commande_ttc_rapprochee", "preuve": preuve}
                    for piece, montant in sorted(reliquats.items()) if montant > ZERO]
    return {"montant": float(inconnu), "affectations": affectations}


def affecter_reliquat(donnees, ventilation, jour):
    """PURE : proposer le seul reliquat de chaque pièce sur sa commande source.

    Les métadonnées et les indicateurs ``complet``/``fifo_fiable`` proviennent du
    lecteur validant les documents natifs. Les anomalies d'entrée restent
    inchangées ; l'appelant doit les conserver, même si le périmètre commande est
    reconnu. Aucun montant ne quitte sa commande et aucune date n'est produite.
    """
    try:
        return _affecter(donnees, ventilation, jour)
    except _Refus as exc:
        return {"montant": 0.0, "affectations": [], "motif_refus": str(exc)}
