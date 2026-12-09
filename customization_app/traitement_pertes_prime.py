"""Faits de perte, bases de prime et décisions confirmées de la direction."""
import hashlib
import json
from collections import defaultdict
from copy import deepcopy
from math import isfinite

from frappe.utils import flt

SEUIL = 5.0
LIBELLES = {"ht_moins_perte": "Prime calculée sur le HT éligible diminué de la perte",
            "sans_effet": "Aucun effet", "annuler_prime": "Prime de la commande annulée",
            "deduire_perte": "Prime annulée et perte entière déduite"}


def empreinte(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), default=str).encode()).hexdigest()


def grouper(evenements):
    groupes = defaultdict(list)
    deja = set()
    for evenement in evenements:
        if evenement.get("commande"):
            cle = empreinte(evenement)
            if cle in deja:
                continue
            deja.add(cle)
            groupes[evenement["commande"]].append(dict(evenement))
    resultat = {}
    for commande, pieces in groupes.items():
        pieces.sort(key=lambda p: (str(p.get("jour")), str(p.get("piece_type")), str(p.get("piece")),
                                   str(p.get("ligne_source"))))
        montant = flt(sum(flt(p.get("montant")) for p in pieces), 3)
        if montant < SEUIL:
            continue
        derniere = pieces[-1]
        resultat[commande] = {"montant": montant, "jour": str(derniere["jour"]),
            "piece": derniere["piece"], "piece_type": derniere["piece_type"], "pieces": len(pieces),
            "justificatifs": pieces, "source_empreinte": empreinte({"commande": commande, "pieces": pieces})}
    return resultat


def expliquer_perte(ligne, perte):
    """Une perte documentée explique le solde abandonné, sans devenir un paiement."""
    limite = flt(perte.get("montant"))
    diagnostics = []
    for a in ligne.get("a_verifier") or []:
        if a.get("code") in ("solde_sans_preuve", "echeancier_sans_preuve") and a.get("montant") is not None:
            restant = flt(flt(a["montant"]) - limite, 3)
            if restant <= .0005:
                continue
            a = dict(a, montant=restant)
        diagnostics.append(a)
    ligne["a_verifier"] = diagnostics
    attente = ligne.get("attente") or {}
    inconnu = flt(attente.get("montant_a_verifier")) if isinstance(attente, dict) else 0
    if inconnu <= 0 or attente.get("etat") != "a_verifier":
        return
    # Les contrôles de livraison et d'identité ne sont pas levés par une perte.
    if any(a.get("code") not in ("solde_sans_preuve", "echeancier_sans_preuve") for a in diagnostics):
        return
    attente = dict(attente)
    ratio = min(limite / inconnu, 1.0)
    exclue = {"montant": flt(min(limite, inconnu), 3)}
    for champ, source in (("prime", "prime_a_verifier"), ("ht_e", "ht_a_verifier"), ("part", "part_a_verifier")):
        fraction = min(flt(attente.get(source)) * ratio, max(flt(attente.get(champ)), 0))
        exclue[champ] = flt(fraction, 3) if champ != "part" else fraction
        reste = max(flt(attente.get(champ)) - fraction, 0)
        attente[champ] = flt(reste, 3) if champ != "part" else reste
        attente[source] = max(flt(attente.get(source)) - fraction, 0)
    attente["montant_a_verifier"] = flt(max(inconnu - limite, 0), 3)
    ligne["part_perdue"] = exclue
    if attente["part"] <= .0000001 and not attente.get("du") and not attente.get("prevue_le") and not attente.get("annee"):
        ligne.pop("attente", None)
    else:
        attente["etat"] = ("a_verifier" if attente["montant_a_verifier"] > .0005 else
                           "reportee" if attente.get("annee") and not attente.get("du") and not attente.get("prevue_le") else "attente")
        ligne["attente"] = attente


def attacher(lignes, decisions):
    """Suspendre toute la commande tant qu'aucune décision valide ne la libère."""
    pertes = {}
    for ligne in lignes:
        perte = ligne.get("perte")
        if perte and perte.get("source_empreinte"):
            commande = ligne["commande"]
            if commande not in pertes or ligne.get("type") == "Perte":
                pertes[commande] = perte
    for ligne in lignes:
        perte = pertes.get(ligne.get("commande"))
        if not perte:
            continue
        precedente = ligne.get("decision_perte") or {}
        expliquee = precedente.get("source_empreinte") == perte["source_empreinte"]
        conservee = ligne.pop("blocage_perte", None)
        if conservee is not None:
            for champ in ("prime", "ht_e"):
                ligne[champ] = deepcopy(conservee[champ])
            if "attente" in conservee:
                ligne["attente"] = deepcopy(conservee["attente"])
            else:
                ligne.pop("attente", None)
        decision = decisions.get(ligne["commande"])
        actuelle = bool(decision and decision.get("source_empreinte") == perte["source_empreinte"]
                        and decision.get("decision") in LIBELLES)
        code = decision.get("decision") if actuelle else None
        info = {"commande": ligne["commande"], "montant": perte["montant"], "jour": perte["jour"],
                "source_empreinte": perte["source_empreinte"], "decision": code,
                "decision_label": LIBELLES.get(code, "À décider par la direction"),
                "decision_name": decision.get("name") if decision else None,
                "decide_par": decision.get("decide_par") if actuelle else None,
                "decide_le": str(decision.get("decide_le")) if actuelle else None,
                "remarque": decision.get("remarque") if actuelle else None,
                "deduction_confirmee": flt(decision.get("deduction_montant"), 3) if actuelle else None,
                "base_annuelle_confirmee": (flt(decision["base_annuelle_montant"], 3)
                    if actuelle and decision.get("base_annuelle_montant") is not None else None),
                "prime_cible_confirmee": (flt(decision["prime_cible_montant"], 3)
                    if actuelle and decision.get("prime_cible_montant") is not None else None),
                "trimestre_decision": decision.get("trimestre") if actuelle else None,
                "source_modifiee": bool(decision and not actuelle),
                "actionnable": ligne.get("type") == "Perte", "deduction": 0.0,
                "bloquee": not actuelle, "prime_suspendue": 0.0}
        ligne["decision_perte"] = info
        if not expliquee and ligne.get("perte"):
            expliquer_perte(ligne, perte)
        if ligne.get("a_verifier"):
            ligne["a_verifier"] = [a for a in ligne["a_verifier"] if a.get("code") != "perte_a_decider"]
        if info["bloquee"]:
            ligne["blocage_perte"] = {"prime": deepcopy(ligne.get("prime", 0)),
                                       "ht_e": deepcopy(ligne.get("ht_e", 0))}
            if "attente" in ligne:
                ligne["blocage_perte"]["attente"] = deepcopy(ligne.pop("attente"))
            ligne["prime"], ligne["ht_e"] = 0.0, 0.0
        if info["actionnable"] and not code:
            ligne.setdefault("a_verifier", []).append({"code": "perte_a_decider",
                "motif": "La direction doit choisir l'effet de cette perte sur la prime.", "montant": perte["montant"]})


def _valeur_origine(ligne, champ, defaut=None):
    origine = ligne.get("blocage_perte")
    if origine is not None and champ in ("prime", "ht_e", "attente"):
        return origine.get(champ, defaut)
    return ligne.get(champ, defaut)


def contribution_par_trimestre(lignes, commande, coefs):
    """Contribution courante avant suspension/décision, nette de coefficient."""
    par_trimestre = defaultdict(float)
    for ligne in lignes:
        if ligne.get("commande") != commande or ligne.get("type") == "Perte":
            continue
        if ligne.get("trimestre"):
            par_trimestre[ligne["trimestre"]] += flt(_valeur_origine(ligne, "prime"))
    resultat = {}
    for trimestre, brut in par_trimestre.items():
        coef = ((coefs or {}).get(trimestre) or {}).get("coefficient", 100)
        resultat[trimestre] = flt(brut * flt(coef) / 100, 3)
    return resultat


def prime_commande(lignes, commande, coefs):
    """Prime d'origine, y compris historique, conservée pour l'aperçu."""
    historique = max((flt(l.get("prime_anterieure")) for l in lignes
                      if l.get("commande") == commande and l.get("type") == "Perte"), default=0.0)
    total = historique + sum(contribution_par_trimestre(lignes, commande, coefs).values())
    return flt(max(total, 0), 3)


def _nombre_connu(valeur, libelle):
    try:
        nombre = float(valeur)
    except (TypeError, ValueError):
        nombre = float("nan")
    if not isfinite(nombre) or isinstance(valeur, bool):
        raise ValueError(f"{libelle} inconnu ou invalide pour la décision de perte")
    return nombre


def calcul_reduit(lignes, commande, coefs):
    """Aperçu du choix HT moins perte, sur la base complète, avant paiement.

    Le taux contient déjà la part du salarié. L'assiette annuelle, elle, est
    pondérée une fois par cette part. Les retours documentés réduisent la base
    avant la perte ; le total historique fourni prévaut sur les lignes visibles.
    """
    concernees = [l for l in lignes if l.get("commande") == commande]
    sources = sorted(concernees, key=lambda l: l.get("type") != "Perte")
    source = next((l for l in sources if l.get("perte")), None)
    if source is None:
        raise ValueError("Perte documentée absente pour cette commande")
    reference = next((l for l in sources
                      if (l.get("montants_commande") or {}).get("ht_eligible") is not None), None)
    if reference is None:
        raise ValueError("HT éligible de la commande inconnu pour la décision de perte")
    hte_commande = max(_nombre_connu(reference["montants_commande"]["ht_eligible"], "HT éligible"), 0.0)
    historique = next((l["ht_eligible_retourne"] for l in sources
                       if l.get("ht_eligible_retourne") is not None), None)
    if historique is not None:
        retourne = max(_nombre_connu(historique, "HT retourné"), 0.0)
    else:
        retours = {}
        for ligne in concernees:
            if not ligne.get("retour") or ligne.get("type") == "Perte":
                continue
            attente = _valeur_origine(ligne, "attente") or {}
            # Un retour déjà proratisé garde dans son attente la part négative
            # non reprise : retrouver son HT complet, sans réduire deux fois.
            ht = min(flt(_valeur_origine(ligne, "ht_e")), 0.0)
            if isinstance(attente, dict):
                ht += min(flt(attente.get("ht_e")), 0.0)
            retours[ligne["retour"]] = max(retours.get(ligne["retour"], 0.0), -ht)
        retourne = sum(retours.values())
    hte = max(hte_commande - retourne, 0.0)
    montant_perte = max(_nombre_connu(source["perte"].get("montant"), "Montant de perte"), 0.0)
    part = _nombre_connu(source.get("part", reference.get("part", 1.0)), "Part du salarié")
    taux = _nombre_connu(source.get("taux", reference.get("taux")), "Taux de prime")
    trimestre = source.get("trimestre")
    if not trimestre:
        jour = str(source["perte"].get("jour") or "")
        try:
            trimestre = f"Q{(int(jour[5:7]) - 1) // 3 + 1}"
        except ValueError:
            raise ValueError("Trimestre de perte inconnu") from None
    coefficient = _nombre_connu(((coefs or {}).get(trimestre) or {}).get("coefficient", 100), "Coefficient")
    base = max(hte - montant_perte, 0.0)
    return {"hte": flt(hte, 3), "ht_eligible": flt(hte, 3),
            "ht_eligible_commande": flt(hte_commande, 3), "ht_eligible_retourne": flt(retourne, 3),
            "perte": flt(montant_perte, 3), "base_reduite": flt(base, 3),
            "part": part, "taux": taux, "coefficient": coefficient,
            "prime_cible": flt(base * taux * coefficient / 100, 3),
            "base_annuelle": flt(base * part, 3)}


def base_annuelle(lignes):
    """Assiette annuelle : seule la base confirmée du choix HT moins perte.

    Une commande en décision sort entièrement des lignes ordinaires, retours
    et compléments compris. Sa base confirmée contient déjà la part salarié.
    Les anciennes décisions sans_effet conservent leur calcul historique.
    """
    decisions = {}
    for ligne in lignes:
        if "decision_perte" not in ligne:
            continue
        commande, info = ligne.get("commande"), ligne.get("decision_perte") or {}
        if commande not in decisions or info.get("actionnable"):
            decisions[commande] = info
    total, vues = 0.0, set()
    for ligne in lignes:
        if not ligne.get("trimestre"):
            continue
        commande = ligne.get("commande")
        if commande not in decisions or decisions[commande].get("decision") == "sans_effet":
            total += flt(ligne.get("ht_e")) * flt(ligne.get("part", 1.0))
            continue
        if commande in vues:
            continue
        vues.add(commande)
        info = decisions[commande]
        if info.get("decision") == "ht_moins_perte":
            total += max(flt(info.get("base_annuelle_confirmee")), 0.0)
    return flt(total, 3)


def appliquer(lignes, coefs, synthese):
    """Déduction exacte après coefficient, indépendante de la prime annuelle."""
    deductions = defaultdict(float)
    vus = set()
    suspendues = {}
    for ligne in lignes:
        info = ligne.get("decision_perte") or {}
        if not info:
            continue
        commande = ligne["commande"]
        if info.get("bloquee") and commande not in suspendues:
            suspendues[commande] = flt(sum(contribution_par_trimestre(lignes, commande, coefs).values()), 3)
        info["prime_suspendue"] = suspendues.get(commande, 0.0) if info.get("bloquee") else 0.0
    for ligne in lignes:
        info = ligne.get("decision_perte") or {}
        if not info.get("actionnable") or ligne["commande"] in vus:
            continue
        vus.add(ligne["commande"])
        montant_prime = prime_commande(lignes, ligne["commande"], coefs or {})
        info["prime_commande"] = montant_prime
        deduction = flt(info.get("deduction_confirmee")) if info.get("decision") else 0.0
        choix = info.get("decision")
        if choix != "ht_moins_perte":
            deduction = max(deduction, 0.0)
        cible = flt(info.get("prime_cible_confirmee")) if choix == "ht_moins_perte" else 0.0
        deduction_courante = montant_prime - cible
        if choix == "deduire_perte":
            # La prime ordinaire est restaurée avant l'ajustement confirmé :
            # l'annuler exige de retirer cette prime en plus de la perte entière.
            deduction_courante += flt(info.get("montant"))
        info["calcul_evolue"] = bool(choix in ("ht_moins_perte", "annuler_prime", "deduire_perte")
            and abs(deduction - deduction_courante) > .0005)
        if choix == "deduire_perte":
            info["calcul_evolue"] = bool(info["calcul_evolue"]
                or abs(flt(info.get("prime_cible_confirmee"))) > .0005
                or abs(flt(info.get("base_annuelle_confirmee"))) > .0005)
        if choix == "ht_moins_perte":
            try:
                courant = calcul_reduit(lignes, ligne["commande"], coefs or {})
                info["calcul_evolue"] = bool(info["calcul_evolue"]
                    or info.get("prime_cible_confirmee") is None
                    or info.get("base_annuelle_confirmee") is None
                    or abs(courant["prime_cible"] - cible) > .0005
                    or abs(courant["base_annuelle"] - flt(info["base_annuelle_confirmee"])) > .0005)
            except ValueError:
                info["calcul_evolue"] = True
        info["deduction"] = flt(deduction, 3)
        trimestre = info.get("trimestre_decision") or ligne.get("trimestre")
        if trimestre:
            deductions[trimestre] += deduction
    cumul = verse = 0.0
    for trimestre in synthese["trimestres"]:
        deduction = flt(deductions[trimestre["code"]], 3)
        trimestre["deduction_pertes"] = deduction
        avant = trimestre.get("calcule_avant_pertes", trimestre["calcule"])
        trimestre["calcule_avant_pertes"] = avant
        trimestre["calcule"] = flt(avant - deduction, 3)
        trimestre["reste"] = flt(trimestre["calcule"] - trimestre["verse"], 3)
        if trimestre["ouvert"]:
            cumul += trimestre["calcule"]
            verse += trimestre["verse"]
        trimestre.update(cumul_calcule=flt(cumul, 3), cumul_verse=flt(verse, 3), cumul_reste=flt(cumul - verse, 3))
    synthese["total_deduction_pertes"] = flt(sum(t["deduction_pertes"] for t in synthese["trimestres"] if t["ouvert"]), 3)
    synthese["total_calcule"] = flt(cumul, 3)
    synthese["reste"] = flt(cumul - synthese["total_verse"], 3)
    return synthese
