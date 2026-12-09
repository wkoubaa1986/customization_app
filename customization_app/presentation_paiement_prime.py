"""Présentation des petits reliquats de ventilation dans les primes seulement.

Les dettes et leur ventilation comptable restent intactes. Un frais fixe connu,
strictement inférieur à 5 DT, peut expliquer seul le dépassement de valeur des
BL : l'affichage reprend alors leur délai fiable au lieu d'exiger un rapprochement.
Une cause inconnue ou une incohérence structurelle conserve l'alerte.
"""
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import re

SEUIL = Decimal("5.000")
MILLIEME = Decimal("0.001")
ZERO = Decimal("0.000")
METHODES = {"facture_bl", "reference_bl", "bl_unique", "fifo"}
SOLDE_NON_RAPPROCHE = "Couvertures et dette nette non rapprochées du total commercial"
FRAIS = re.compile(r"^Frais fixes de commande isolés : (\d+(?:\.\d+)?) DT$")
DEPASSEMENT = re.compile(
    r"^Dette (\S+) : (\d+(?:\.\d+)?) dépasse la valeur (?:disponible du BL (\S+)|(du BL unique))$")


def _montant(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        n = Decimal(str(value))
        if not n.is_finite() or n < 0:
            return None
        return n.quantize(MILLIEME, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return None


def _jour(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def normaliser(verdict):
    """Retourner une copie annotée du verdict, sans changer de montant métier.

    Cette première tolérance couvre uniquement les frais fixes explicitement
    identifiés. Le rapprochement de chaque dépassement à son BL et à sa pièce
    empêche de masquer une référence inconnue sous prétexte d'un petit montant.
    """
    resultat = deepcopy(verdict)
    if not isinstance(resultat, dict):
        return resultat
    ventilation = resultat.get("ventilation")
    if not isinstance(ventilation, dict):
        return resultat
    montants = {k: _montant(ventilation.get(k)) for k in ("total", "livree", "non_livree", "a_rapprocher")}
    if any(v is None for v in montants.values()):
        return resultat
    residu = montants["a_rapprocher"]
    if not ZERO < residu < SEUIL or montants["livree"] <= ZERO or montants["non_livree"] != ZERO:
        return resultat
    if montants["total"] != montants["livree"] + montants["non_livree"] + residu:
        return resultat
    lots = ventilation.get("livraisons")
    if not isinstance(lots, list) or not lots:
        return resultat
    par_bl, total_lots = {}, ZERO
    for lot in lots:
        if not isinstance(lot, dict) or not lot.get("bl") or lot["bl"] in par_bl:
            return resultat
        montant, jour = _montant(lot.get("montant")), _jour(lot.get("jour"))
        situation = lot.get("situation") or {}
        if montant is None or montant <= ZERO or jour is None or not isinstance(situation, dict):
            return resultat
        if situation.get("etat") not in ("delai", "hors") or _jour(situation.get("depart")) != jour:
            return resultat
        if situation["etat"] == "delai" and _jour(situation.get("limite")) is None:
            return resultat
        methodes = lot.get("methodes") or [lot.get("methode")]
        pieces = lot.get("pieces") or ([lot["piece"]] if lot.get("piece") else [])
        if not isinstance(methodes, list) or not methodes or any(m not in METHODES for m in methodes):
            return resultat
        if not isinstance(pieces, list) or not pieces or any(not isinstance(p, str) or not p for p in pieces):
            return resultat
        par_bl[lot["bl"]] = {"pieces": set(pieces), "situation": situation}
        total_lots += montant
    if total_lots != montants["livree"]:
        return resultat
    anomalies = ventilation.get("anomalies")
    if not isinstance(anomalies, list) or not anomalies:
        return resultat
    frais, depassements = ZERO, ZERO
    for anomalie in anomalies:
        if not isinstance(anomalie, str):
            return resultat
        if anomalie == SOLDE_NON_RAPPROCHE:
            continue
        fixe = FRAIS.fullmatch(anomalie)
        if fixe:
            montant = _montant(fixe[1])
            if montant is None or montant <= ZERO:
                return resultat
            frais += montant
            continue
        excedent = DEPASSEMENT.fullmatch(anomalie)
        if not excedent:
            return resultat
        piece, valeur, bl, unique = excedent.groups()
        montant = _montant(valeur)
        if montant is None or montant <= ZERO:
            return resultat
        if unique:
            if len(par_bl) != 1:
                return resultat
            bl = next(iter(par_bl))
        if bl not in par_bl or piece not in par_bl[bl]["pieces"]:
            return resultat
        depassements += montant
    if frais != residu or depassements != residu:
        return resultat
    etat_source = resultat.get("etat")
    if etat_source not in ("a_rapprocher", "delai", "hors"):
        return resultat
    situations = [lot["situation"] for lot in par_bl.values()]
    if etat_source != "hors" and any(s["etat"] == "hors" for s in situations):
        return resultat  # Un résumé contradictoire ne devient jamais conforme.
    if etat_source == "a_rapprocher":
        fiable = min(situations, key=lambda s: _jour(s["limite"]))
        resultat.update(deepcopy(fiable))
    precedent = resultat.get("rapprochement_ignore") or {}
    resultat["rapprochement_ignore"] = {
        "montant": float(residu), "seuil": float(SEUIL),
        "motif": "Frais fixes identifiés hors valeur des BL ; écart de ventilation ignoré dans les primes.",
        "etat_source": precedent.get("etat_source", etat_source),
    }
    return resultat
