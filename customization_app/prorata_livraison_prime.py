"""Croisement pur des preuves de règlement et de livraison d'une commande.

La fraction monétaire livrée inclut l'installation et exclut le timbre fixe.
Le lecteur fournit cette fraction et ses dates ; aucun document n'est écrit.
Les retours restent traités par les lignes de reprise du rapport de primes.
"""

from collections import defaultdict
from copy import deepcopy
from datetime import date
from math import isfinite


def _nombre(valeur, defaut=0.0):
    try:
        resultat = float(valeur)
    except (TypeError, ValueError):
        return defaut
    return resultat if isfinite(resultat) else defaut


def _fraction(valeur):
    return min(max(_nombre(valeur), 0.0), 1.0)


def _jour(valeur):
    if not valeur:
        return None
    try:
        return date.fromisoformat(str(valeur)[:10])
    except ValueError:
        return None


def combiner(quand: dict, suivi: dict, annee: int) -> dict:
    """Reconnaître à chaque date min(part payée cumulée, part livrée cumulée).

    ``quand`` est le détail de ``prime_au_paiement`` ; ``suivi`` contient les
    événements datés du lecteur de livraison. Les dates futures éventuelles
    sont filtrées par les lecteurs, jamais par l'horloge de cette fonction.
    ``montant`` désigne une couverture équivalente, pas un nouvel encaissement.
    """
    resultat = deepcopy(quand)
    suivi = suivi or {}
    mouvements = defaultdict(lambda: {"reglement": 0.0, "livraison": 0.0})
    vus = set()
    somme_parts = somme_montants = 0.0
    for part in quand.get("parts") or []:
        jour, fraction = _jour(part.get("payee_le")), _fraction(part.get("part"))
        if not jour or not fraction:
            continue
        montant = _nombre(part.get("montant"))
        identite = (jour, part.get("cle"), fraction, montant)
        if identite in vus:
            continue
        vus.add(identite)
        mouvements[jour]["reglement"] += fraction
        somme_parts += fraction
        somme_montants += max(montant, 0.0)

    plafond_livre = _fraction(suivi.get("part_livree")) if suivi.get("fiable") is not False else 0.0
    for evenement in suivi.get("evenements") or []:
        jour = _jour(evenement.get("jour"))
        if not jour:
            continue
        fraction = min(_fraction(evenement.get("part_livree_cumulee")), plafond_livre)
        mouvements[jour]["livraison"] = max(mouvements[jour]["livraison"], fraction)

    # Le total explicite évite de déduire une base des montants déjà arrondis.
    total = _nombre(quand.get("total"), None)
    if total is None:
        total = somme_montants / somme_parts if somme_parts else 0.0
    total = max(total, 0.0)
    paye = livre = acquis = 0.0
    parts = {}
    for jour, mouvement in sorted(mouvements.items()):
        avant_paye, avant_livre = paye, livre
        paye = min(paye + mouvement["reglement"], 1.0)
        livre = max(livre, mouvement["livraison"])
        nouveau = min(paye, livre)
        delta = max(nouveau - acquis, 0.0)
        if delta > 1e-12:
            reglement, livraison = paye > avant_paye, livre > avant_livre
            declencheur = ("livraison_et_reglement" if reglement and livraison
                           else "livraison" if livraison else "reglement")
            cle = f"Q{(jour.month - 1) // 3 + 1}" if jour.year == int(annee) else jour.year
            part = parts.setdefault(cle, {"cle": cle, "part": 0.0})
            part["part"] += delta
            part.update(payee_le=jour.isoformat(), declencheur=declencheur)
        acquis = nouveau

    a_verifier = min(_fraction(quand.get("part_a_verifier")), max(livre - paye, 0.0))
    resultat.update(
        parts=[dict(part, montant=round(total * part["part"], 3)) for part in parts.values()],
        attente=max(1.0 - acquis, 0.0),
        part_livree=livre,
        part_attente_livraison=max(1.0 - livre, 0.0),
        part_a_verifier=a_verifier,
        part_attente_reglement=max(livre - paye - a_verifier, 0.0),
        au_prorata_livraison=True,
    )
    return resultat
