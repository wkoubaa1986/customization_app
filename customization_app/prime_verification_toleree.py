"""Octroi explicite des petites primes incertaines, sans créer de règlement.

Le rapport fournit les lignes d'un seul employé. Le seuil porte sur la somme
à accorder par commande, avant coefficient, et non sur chaque fragment.
"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN


SEUIL = Decimal("1")
CODES_FINANCIERS = {"solde_sans_preuve", "echeancier_sans_preuve"}
EPS_PART = Decimal("0.0000001")
MILLIEME = Decimal("0.001")


def _nombre(valeur):
    if valeur is None or isinstance(valeur, bool):
        return None
    try:
        nombre = Decimal(str(valeur))
        return nombre if nombre.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _montant(nombre):
    return float(nombre.quantize(MILLIEME, rounding=ROUND_HALF_EVEN))


def _retour(ligne):
    return bool(ligne.get("retour") or ligne.get("type") == "Retour")


def _candidate(ligne):
    attente = ligne.get("attente")
    if not isinstance(attente, dict):
        return None
    incertain = _nombre(attente.get("prime_a_verifier"))
    if incertain is None or incertain <= 0:
        return None
    total = _nombre((ligne.get("montants_commande") or {}).get("ttc"))
    if total is None or total <= 0 or ligne.get("total_inconnu") or attente.get("total_inconnu"):
        return None
    if ligne.get("trimestre") not in ("Q1", "Q2", "Q3", "Q4"):
        return None
    valeurs = {cle: _nombre(attente.get(cle)) for cle in
               ("prime", "ht_e", "part", "ht_a_verifier", "part_a_verifier", "montant_a_verifier", "du")}
    if any(v is None or v < 0 for v in valeurs.values()):
        return None
    if any(_nombre(ligne.get(cle)) is None for cle in ("prime", "ht_e")):
        return None
    if valeurs["ht_a_verifier"] > valeurs["ht_e"] + MILLIEME or valeurs["part_a_verifier"] > valeurs["part"] + EPS_PART:
        return None
    suite = [_nombre(attente.get(cle, 0)) for cle in
             ("prime_livraison", "ht_livraison", "prime_reglement", "ht_reglement")]
    if any(v is None or v < 0 for v in suite):
        return None
    entiere = (abs(valeurs["part"] - valeurs["part_a_verifier"]) <= EPS_PART
               and abs(valeurs["ht_e"] - valeurs["ht_a_verifier"]) <= MILLIEME
               and valeurs["du"] == 0 and not any(suite)
               and not any(attente.get(cle) for cle in ("prevue_le", "payee_le", "annee")))
    prime = valeurs["prime"] if entiere else incertain
    ht = valeurs["ht_e"] if entiere else valeurs["ht_a_verifier"]
    part = valeurs["part"] if entiere else valeurs["part_a_verifier"]
    if prime <= 0 or prime > valeurs["prime"] or ht > valeurs["ht_e"] or part > valeurs["part"]:
        return None
    return {"prime": prime, "ht_e": ht, "part": part, "montant": valeurs["montant_a_verifier"],
            "entiere": entiere, "prime_a_verifier": incertain}


def appliquer(lignes):
    """Modifie les lignes en place et retourne la même liste ; aucun accès ERP.

Les retours sont laissés au moteur de reprise. Les commandes comportant une
perte restent sous décision de la direction. Les diagnostics financiers sont
déplacés dans une trace, y compris sur les compléments sans nouvel octroi.
    """
    groupes = defaultdict(list)
    vus = set()
    for ligne in lignes:
        if ligne.get("commande") and id(ligne) not in vus:
            groupes[ligne["commande"]].append(ligne)
            vus.add(id(ligne))
    for groupe in groupes.values():
        if any(l.get("perte") or l.get("type") == "Perte" or l.get("decision_perte") or l.get("blocage_perte") for l in groupe):
            continue
        ventes = [l for l in groupe if not _retour(l)]
        diagnostics = [a for l in ventes for a in l.get("a_verifier") or []]
        if any(a.get("code") not in CODES_FINANCIERS
               or (montant := _nombre(a.get("montant"))) is None or montant <= 0 for a in diagnostics):
            continue
        candidates, indetermine = [], False
        for ligne in ventes:
            attente = ligne.get("attente") or {}
            if not isinstance(attente, dict):
                indetermine = True
                break
            incertain = _nombre(attente.get("prime_a_verifier"))
            if incertain is None:
                if attente.get("etat") == "a_verifier":
                    indetermine = True
                continue
            if incertain < 0:
                indetermine = True
            elif incertain > 0:
                candidate = _candidate(ligne)
                if candidate is None:
                    indetermine = True
                else:
                    candidates.append((ligne, candidate))
        somme = sum((c["prime"] for _, c in candidates), Decimal(0))
        somme_affichee = somme.quantize(MILLIEME, rounding=ROUND_HALF_EVEN)
        credits_arrondis = sum((c["prime"].quantize(MILLIEME, rounding=ROUND_HALF_EVEN)
                               for _, c in candidates), Decimal(0))
        if indetermine or not 0 < somme_affichee < SEUIL or not 0 < credits_arrondis < SEUIL:
            continue
        par_ligne = {id(l): c for l, c in candidates}
        for ligne in ventes:
            candidate = par_ligne.get(id(ligne))
            diagnostics = deepcopy(ligne.get("a_verifier") or [])
            if not candidate and not diagnostics:
                continue
            trace = {"prime": 0.0, "ht_e": 0.0, "part": 0.0, "montant": 0.0,
                     "seuil": float(SEUIL), "diagnostics": diagnostics,
                     "motif": "Prime à vérifier inférieure à 1 DT accordée automatiquement."}
            if candidate:
                trace.update({cle: float(candidate[cle]) for cle in ("prime", "ht_e", "part", "montant")})
                ecart = candidate["prime"] - candidate["prime_a_verifier"]
                if ecart:
                    trace["ajustement_arrondi"] = _montant(ecart)
                for cle in ("prime", "ht_e"):
                    ligne[cle] = _montant(_nombre(ligne[cle]) + candidate[cle])
                if candidate["entiere"]:
                    ligne.pop("attente", None)
                else:
                    attente = dict(ligne["attente"])
                    for cle, source in (("prime", "prime_a_verifier"), ("ht_e", "ht_a_verifier"), ("part", "part_a_verifier")):
                        reste = max(_nombre(attente[cle]) - candidate[cle], Decimal(0))
                        attente[cle] = float(reste) if cle == "part" else _montant(reste)
                        attente[source] = 0.0
                    attente["montant_a_verifier"] = 0.0
                    attente["etat"] = ("reportee" if attente.get("annee") and not attente.get("du")
                                       and not attente.get("prevue_le") else "attente")
                    ligne["attente"] = attente
            ligne["prime_accordee_automatiquement"] = trace
            ligne["a_verifier"] = []
            if "etat_calcul" in ligne:
                ligne["etat_calcul"] = "attente" if ligne.get("attente") else "calculee"
    return lignes
