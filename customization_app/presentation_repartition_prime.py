"""Répartition explicative des primes courantes, sans modifier leur calcul.

Les primes par commande sont arrondies séparément : leur somme peut différer
du coefficient appliqué au brut total d'un trimestre. Un arrêté
est signalé, jamais ventilé artificiellement entre les commandes.
"""
from copy import deepcopy
from math import isfinite

from frappe.utils import flt


TRIMESTRES = ("Q1", "Q2", "Q3", "Q4")
ATTENTES = ("prime_attente", "prime_a_verifier", "prime_bloquee")


def _nombre(valeur):
    if valeur is None or valeur == "":
        return 0.0
    try:
        nombre = float(valeur)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Montant de répartition de prime invalide") from None
    if isinstance(valeur, bool) or not isfinite(nombre):
        raise ValueError("Montant de répartition de prime invalide")
    return nombre


def _attentes(ligne):
    """Même distinction que le contrôle du rapport, hors reports futurs."""
    att = ligne.get("attente_details") or ligne.get("attente") or {}
    if not isinstance(att, dict):
        return max(_nombre(att), 0.0), 0.0
    if att.get("etat") == "reportee":
        return 0.0, 0.0
    estimation = _nombre(att.get("prime"))
    incertain = _nombre(att.get("prime_a_verifier"))
    detail_livraison = "prime_livraison" in att
    if att.get("etat") == "a_verifier" and not incertain and not detail_livraison:
        incertain = estimation
    attente = (max(_nombre(att.get("prime_livraison")) + _nombre(att.get("prime_reglement")), 0.0)
               if detail_livraison else max(estimation - incertain, 0.0))
    return attente, max(incertain, 0.0)


def repartir(lignes, trimestres, coefs=None):
    """Une entrée par commande avec son détail trimestriel courant.

    ``lignes`` contient les lignes brutes, après application des décisions de
    perte. ``coefs`` fournit les coefficients courants, prioritaires sur ceux
    de la synthèse éventuellement remplacés par un arrêté.

    Les totaux principaux portent sur les trimestres ouverts. Les trois
    montants d'attente/vérification/blocage sont bruts, avant coefficient.
    ``ajustement_perte`` est signé et déjà net de coefficient.
    """
    periodes = {t["code"]: t for t in (trimestres or []) if t.get("code") in TRIMESTRES}
    resultat, par_trimestre, decisions, references = {}, {}, {}, {}

    def commande(nom):
        if nom not in resultat:
            resultat[nom] = {"ttc": None, "trimestres": [], "total_compte": 0.0,
                "total_compte_tous_trimestres": 0.0, "prime_attente": 0.0,
                "prime_a_verifier": 0.0, "prime_bloquee": 0.0,
                "calcul_arrete": False, "arrondi_par_commande": True,
                "montants_attente_avant_coefficient": True}
            par_trimestre[nom], references[nom] = {}, set()
        return resultat[nom]

    def trimestre(nom, code):
        commande(nom)
        if code not in par_trimestre[nom]:
            source = periodes.get(code) or {}
            coefficient = ((coefs.get(code) or {}).get("coefficient", 100) if coefs is not None
                           else source.get("coefficient", 100))
            validation = source.get("validation") or None
            par_trimestre[nom][code] = {
                "code": code, "ouvert": bool(source.get("ouvert", True)),
                "prime_brute": 0.0, "coefficient": _nombre(coefficient),
                "ajustement_perte": 0.0, "prime_comptee": 0.0,
                "prime_attente": 0.0, "prime_a_verifier": 0.0, "prime_bloquee": 0.0,
                "calcul_arrete": bool(validation), "arrete": deepcopy(validation)}
        return par_trimestre[nom][code]

    for ligne in lignes or []:
        nom, code = ligne.get("commande"), ligne.get("trimestre")
        if not nom or code not in TRIMESTRES:
            continue
        commande(nom)
        t = trimestre(nom, code)
        t["prime_brute"] += _nombre(ligne.get("prime"))
        attente, incertain = _attentes(ligne)
        t["prime_attente"] += attente
        t["prime_a_verifier"] += incertain
        octroi = ligne.get("prime_accordee_automatiquement") or {}
        if _nombre(octroi.get("prime")) > 0:
            trace = t.setdefault("accord_auto_prime", {"montant": 0.0, "seuil": 1.0})
            trace["montant"] = flt(trace["montant"] + _nombre(octroi["prime"]), 3)
        blocage = ligne.get("blocage_perte")
        if isinstance(blocage, dict):
            t["prime_bloquee"] += _nombre(blocage.get("prime"))
        ttc = (ligne.get("montants_commande") or {}).get("ttc")
        if ttc is not None:
            references[nom].add(flt(_nombre(ttc), 3))
        info = ligne.get("decision_perte")
        if info and (nom not in decisions or (info.get("actionnable") and not decisions[nom].get("actionnable"))):
            decisions[nom] = deepcopy(info)
            decisions[nom]["_trimestre_ligne"] = code

    # La ligne technique de perte porte l'ajustement, même si la vente a eu
    # lieu une année antérieure. Les copies sur vente/compléments ne l'ajoutent pas.
    for nom, info in decisions.items():
        code = info.get("trimestre_decision") or info.pop("_trimestre_ligne", None)
        info.pop("_trimestre_ligne", None)
        if info.get("actionnable") and code in TRIMESTRES:
            trimestre(nom, code)["ajustement_perte"] = -_nombre(info.get("deduction"))
        resultat[nom]["decision_perte"] = info

    for nom, r in resultat.items():
        montants_ttc = references[nom]
        if len(montants_ttc) == 1:
            r["ttc"] = next(iter(montants_ttc))
        elif len(montants_ttc) > 1:
            r["ttc_a_verifier"] = True
        for code in TRIMESTRES:
            t = par_trimestre[nom].get(code)
            if t is None:
                continue
            t["prime_brute"] = flt(t["prime_brute"], 3)
            t["ajustement_perte"] = flt(t["ajustement_perte"], 3)
            t["prime_comptee"] = flt(flt(t["prime_brute"] * t["coefficient"] / 100, 3)
                                     + t["ajustement_perte"], 3)
            for champ in ATTENTES:
                t[champ] = flt(t[champ], 3)
            r["trimestres"].append(t)
            r["calcul_arrete"] |= t["calcul_arrete"]
            r["total_compte_tous_trimestres"] += t["prime_comptee"]
            if t["ouvert"]:
                r["total_compte"] += t["prime_comptee"]
                for champ in ATTENTES:
                    r[champ] += t[champ]
        for champ in ("total_compte", "total_compte_tous_trimestres") + ATTENTES:
            r[champ] = flt(r[champ], 3)
    return resultat
