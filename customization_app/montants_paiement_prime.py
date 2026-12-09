"""Montant exigible utilisé pour rapprocher les règlements des primes."""

from math import isfinite

from frappe.utils import cint, flt


def total_exigible(doc):
    """Total payable dans la devise du document, suivant l'arrondi ERPNext.

    L'arrondi natif change la somme à régler, pas l'assiette HT de la prime.
    Sans arrondi actif ou renseigné, le total TTC reste exigible en totalité.
    """
    total = doc.get("grand_total")
    if not cint(doc.get("disable_rounded_total")):
        total = doc.get("rounded_total") or total
    return flt(total)


def _nombre_connu(valeur):
    """Une donnée absente ou invalide n'est pas un montant nul."""
    try:
        nombre = float(valeur)
    except (TypeError, ValueError):
        return None
    return nombre if isfinite(nombre) else None


def montants_commande(doc, postes):
    """Montants de référence, avant fractionnement de la prime par règlement.

    Le TTC est celui réellement exigible, après remise et arrondi natifs.
    Les HT restent ceux des articles ; leur absence demeure indéterminée.
    """
    doc, postes = doc or {}, postes or {}
    source_ttc = doc.get("grand_total")
    if not cint(doc.get("disable_rounded_total")):
        source_ttc = doc.get("rounded_total") or source_ttc
    ttc = total_exigible(doc) if _nombre_connu(source_ttc) is not None else None
    ht, ht_eligible = _nombre_connu(postes.get("ht")), _nombre_connu(postes.get("ht_e"))
    return {"ttc": ttc, "ht": ht, "ht_eligible": ht_eligible,
            "gratuit": ttc == 0 and ht == 0 and ht_eligible == 0}


def expliquer_commande_gratuite(ligne):
    """Retirer le seul contrôle de règlement à zéro d'une gratuité prouvée.

    Les autres anomalies, les preuves et les montants calculés sont conservés.
    Une livraison partielle ou une attente réelle garde son contrôle propre.
    """
    if not (ligne.get("montants_commande") or {}).get("gratuit"):
        return
    anomalies = ligne.get("a_verifier") or []
    restantes = [a for a in anomalies if not (
        a.get("code") == "solde_sans_preuve" and _nombre_connu(a.get("montant")) == 0)]
    if len(restantes) != len(anomalies):
        ligne["a_verifier"] = restantes
    attente = ligne.get("attente") or {}
    zero_certain = all(_nombre_connu(attente.get(cle)) == 0
                       for cle in ("montant_a_verifier", "prime", "ht_e", "du"))
    zero_complement = all(_nombre_connu(attente[cle]) == 0
                         for cle in ("prime_a_verifier", "ht_a_verifier") if cle in attente)
    if (attente.get("etat") == "a_verifier" and zero_certain and zero_complement
            and not restantes and not (ligne.get("livraison") or {}).get("partielle")
            and not any(attente.get(cle) for cle in ("annee", "prevue_le", "payee_le"))):
        ligne.pop("attente", None)
    ligne["sans_prime"] = {"motif": "Commande entièrement remisée ou gratuite — aucune prime de vente."}
