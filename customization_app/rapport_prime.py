"""
Primes (onglet « Primes » du Suivi d'activité, ex-page « rapport-prime ») — prime trimestrielle.

Qui voit quoi (décision du 07/12/2026) :
- la vue GLOBALE (tous les employés, versements, coefficients, réglages) : rôles ROLES seulement,
  c'est-à-dire la direction ;
- la vue « Ma prime » : l'employé listé dans « Config Prime » (mode autre que « Exclu ») voit SA
  prime, en lecture seule. Un employé absent de la liste ne voit rien : le calcul par défaut
  (« Ventes ») lui donnerait un montant que personne n'a décidé de lui verser.

Porte l'ancien Script Report « Prime Jamel » (stocké en base, non versionné,
rapport préparé) vers une API whitelisted rendue par
customize_erpnext/page/rapport_prime. Toutes les règles vivent ici, le front
n'affiche que.

Règles métier (inchangées par rapport au Script Report) :
- Une commande compte pour un employé si elle est CRÉÉE par son compte
  (owner = user_id) ou si son client porte l'employé dans son équipe de vente ;
  et, quand la commande a elle-même une équipe de vente, seulement si l'employé
  y figure.
- Elle compte quand elle est livrée : « Fully Delivered », ou un BL validé (non
  clôturé) portant une réconciliation de stock ; le BL doit être daté dans la
  période.
- Période = du 1er janvier à la FIN DU TRIMESTRE EN COURS (année courante) ou
  au 31 décembre (année passée). C'est ce que faisait déjà le rapport, et c'est
  sur cette base cumulée que les primes ont été versées.
- Prime = COMMISSION × HT éligible ; le HT éligible exclut la main-d'œuvre et
  la livraison : lignes dont le GROUPE est dans GROUPES_NON_ELIGIBLES ou dont
  le code est dans CODES_NON_ELIGIBLES.
  ⚠️ Le Script Report cherchait le groupe « Main d'oeuvre » (apostrophe droite,
  « oe ») alors qu'il s'appelle « Main d’œuvre » (U+2019, « œ ») : aucune ligne
  de main-d'œuvre n'était exclue, et seul le code « Liv » l'était pour la
  livraison (pas F-km, Tr). Sur 2026, ~225 DT de prime en trop pour un seul
  vendeur. Corrigé ici le 30/09/2026 : les chiffres sont donc PLUS BAS que
  ceux de l'ancien rapport, et c'est voulu.
- Type « E/R » : une tâche de travail terminée, Entretien ou Réparation, sur la
  commande.

Nouvelles règles des ventes (décisions du 07/12/2026, réglées dans « Config Prime ») — elles ne
valent que pour les livraisons à partir de `date_nouvelles_regles` ; avant, rien ne bouge :
- NOUVEAU CLIENT PRO : un client d'un groupe pro (techniciens, quincailleries, comptes pros…) qui
  achète pour la première fois, ou qui revient après plus d'un an sans achat, rapporte le taux
  « nouveau client » (3 %) au lieu du taux des ventes pendant les 12 mois qui suivent.
- RETOURS : un BL de retour retire sa part de prime dans le trimestre du RETOUR (ligne négative,
  au taux de la commande d'origine) ; la commande reste rangée dans son trimestre de livraison,
  on ne recalcule pas un trimestre déjà payé.
- CLIENT D'UN AUTRE VENDEUR : quand un vendeur crée la commande d'un client affecté à un autre
  vendeur (équipe de vente de la fiche client), la prime se partage — 1,5 % pour celui qui a
  traité, 0,5 % pour le vendeur du client (réglables). Avant cette règle, l'équipe de vente
  recopiée sur la commande donnait TOUT au vendeur du client et rien à celui qui avait traité.
  Une commande créée par quelqu'un sans prime de vente laisse tout au vendeur du client.
- PERTE DE NON PAIEMENT (sa demande du 07/12/2026 : « enlève des calculs de la prime les ventes où il
  y a une perte de non paiement ») : une commande dont le client n'a pas payé — écriture passée au
  compte « Perte de non paiement » et liée à la commande ou à sa facture — sort de la prime de
  vente. Comme un retour : ligne négative au trimestre de la PERTE, la commande reste rangée dans
  son trimestre de livraison. Deux réglages à part (`date_pertes`, `perte_toleree`) : les pertes
  passées avant la date ne changent rien, et un petit écart (timbre, arrondi) ne retire pas la vente.
Et, sans lien avec cette date :
- PRIME ANNUELLE PAR TRANCHES, pour les employés payés sur les ventes : un barème « de … à … :
  x % » par employé ; le pourcentage s'applique à la part des ventes HT de l'année située dans
  la tranche (ou, au choix du réglage, à tout le total). PRIME DE FIN D'ANNÉE (sa règle du
  07/12/2026) : elle se calcule À PART des trimestres (elle n'entre plus dans le 4e), hors
  coefficient, avec ses propres versements (« trimestre » = `CODE_ANNUELLE`), et se paie à partir
  de janvier de l'année suivante : en une fois en dessous de 1 000 DT, sur 3 mois de 1 000 à
  6 000 DT, sur 5 mois au-dessus (seuils et durées réglables dans Config Prime). Chaque tranche porte l'année à partir de laquelle elle vaut (2026 : sa décision
  du 07/12/2026) ; le barème d'une année sert aux suivantes tant qu'un plus récent n'est pas saisi.
- SIMULATEUR (`simuler`) : pour un employé et un montant de ventes, les deux primes de vente.

Nouveauté : chaque commande est rangée dans le trimestre de sa PREMIÈRE
livraison (date du BL). C'est le trimestre où le rapport l'a fait apparaître,
donc celui sur lequel la prime a été versée. Les versements sont saisis dans
« Prime Versee » (un par tranche, lié si possible à l'écriture de caisse) et
déduits : reste = calculé − versé, par trimestre et en cumul.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from customization_app import prime_stock_achats as PSA

COMMISSION = 0.02  # taux historique des ventes ; la valeur vivante est dans « Config Prime »
GROUPES_MAIN_OEUVRE = ("Main d’œuvre",)                 # nom exact en base (U+2019, œ)
GROUPES_NON_ELIGIBLES = GROUPES_MAIN_OEUVRE + ("Livraison",)
CODES_NON_ELIGIBLES = ("Liv", "A-D", "Main d'oeuvre")  # ceux de l'ancien rapport, conservés
TYPES_ER = ("Entretien", "Réparation")
TYPES_TRAVAIL = ("Installation", "Entretien", "Réparation")  # tâches qui « réalisent » la main-d'œuvre
MODE_VENTES = "Ventes"
MODE_MO = "Main d'œuvre"
MODE_LES_DEUX = "Ventes + Main d'œuvre"
MODE_EXCLU = "Exclu"
# Technicien (08/12/2026, sa décision) : la main-d'œuvre comme « Ventes + Main d'œuvre », mais en VENTES seulement les
# commandes d'entretien où il a mis au moins tout ce qui lui était proposé — à TAUX_VENTE_TECHNICIEN, toute la commande
# hors main-d'œuvre ; ses autres ventes ne comptent pas.
MODE_TECHNICIEN = "Technicien"
# Stock & achats (08/12/2026, Hedi) : ni ventes ni main-d'œuvre — un bloc stock et un bloc achats locaux par trimestre,
# les conteneurs reçus, et une prime annuelle sur le mouvement du Hall et d'Aramex (prime_stock_achats).
MODE_STOCK_ACHATS = PSA.MODE
MODES = (MODE_VENTES, MODE_MO, MODE_LES_DEUX, MODE_EXCLU, MODE_TECHNICIEN, MODE_STOCK_ACHATS)
TAUX_VENTE_TECHNICIEN_DEFAUT = 3.5          # %
CADENCE_PREMIER_DEFAUT, CADENCE_SUIVANT_DEFAUT = 2.0, 1.0   # DT : le 1er client au-delà, puis chaque client en plus
# Employé absent de « Mode par employé » mais payé sur la construction de machines : cette prime
# seule, ni ventes ni main-d'œuvre (Hedi, pour son aide aux achats locaux).
MODE_CONSTRUCTION = "Construction seule"
# Rôle « En renfort » (08/12/2026, sa décision) : payé sur une machine seulement s'il était en renfort de celui qui la
# construit (Sadok) sur une tâche de la commande — Hedi 3 %, Sadok garde ses 5 %.
ROLE_RENFORT = "En renfort"
ROLES = ("System Manager", "Banque")
PREMIERE_ANNEE = 2023
TRIMESTRES = ("Q1", "Q2", "Q3", "Q4")
LIBELLES = {"Q1": "1er trimestre", "Q2": "2e trimestre", "Q3": "3e trimestre", "Q4": "4e trimestre"}
PRECISION = 3
JOURS_NOUVEAU = 365            # « première année » d'un client, et silence qui en refait un nouveau client
TAUX_NOUVEAU_DEFAUT = 3.0      # % — son chiffre du 07/12/2026
GROUPES_PROS_DEFAUT = ("Technicien", "Quincaillerie", "Compte Pro", "Pro Grand Rayon")
DATE_REGLES_DEFAUT = "2027-01-01"
# Partage quand un vendeur traite le client d'un autre, en PART DE LA COMMANDE (sa décision du 07/12/2026 :
# « on peut rendre ça % de la commande ») : 75 % / 25 % = son exemple 1,5 % / 0,5 % avec un taux de 2 %.
PART_TRAITE_DEFAUT = 75.0      # % de la commande — celui qui l'a traitée
PART_AFFECTE_DEFAUT = 25.0     # % de la commande — le vendeur du client
SANS_GROUPE = "Sans groupe"
# Toile d'araignée des comportements (customization_app.comportements) : il veut la voir sur 2026 et
# s'en servir à partir de 2027 (sa décision du 07/12/2026).
ANNEE_COMPORTEMENTS_DEFAUT = 2027
CIBLE_INTERVENTIONS_DEFAUT = 4.0   # interventions terminées par jour de terrain qui valent 100
CODE_ANNUELLE = "Annuelle"                 # « trimestre » d'un versement de la prime de fin d'année
PAIEMENT_ANNUELLE_DEFAUT = {"seuil_bas": 1000.0, "seuil_haut": 6000.0, "mois_moyen": 3, "mois_haut": 5}
COMPTE_PERTE = "Perte de non paiement"     # nom du compte (sans le suffixe de la société)
DATE_PERTES_DEFAUT = "2026-01-01"          # pertes passées à partir de ce jour — mon choix, à confirmer
PERTE_TOLEREE_DEFAUT = 10.0                # DT par commande : en dessous (timbre, arrondi), la vente reste
# Prime comptée AU PAIEMENT (07/12/2026) : « ceux qui ne sont pas encore payés doivent figurer sur les lignes et montrer
# zéro ; calculé lorsque le paiement est reçu ; reçu l'année d'après, la valeur passe à l'année d'après » — puis, le même
# jour : « il y a une partie payée » → chaque paiement compte sa part de la prime au trimestre où il est reçu.
DATE_AU_PAIEMENT_DEFAUT = "2026-01-01"
SEUIL_REGLEMENT = 5.0                      # un règlement de moins de 5 DT (timbre, arrondi) ne déplace rien
HEURE_ARRIVEE_DEFAUT = "08:30:00"  # arrivée au magasin le matin (discipline) — son choix à confirmer
TOLERANCE_ARRIVEE_DEFAUT = 15      # minutes : à l'heure jusqu'à 08:45
# Prime de construction de machines (ses demandes du 07/12/2026) : un pourcentage du COÛT des
# machines construites chez nous — bi-osmose, osmoseurs industriels, machines commerciales
# transformées — pour celui qui construit, plus une part pour l'aide aux achats locaux. La prime
# baisse avec le délai entre la commande et la livraison : entière jusqu'à 4 jours, 50 % jusqu'à 7,
# 20 % jusqu'à 14, rien au-delà (délais réglables par machine). Tout se règle dans Config Prime.
DATE_CONSTRUCTION_DEFAUT = "2026-01-01"         # sa décision (07/12/2026) : Sadok payé sur les machines de 2026
# « Pour 2026, enlève par réglage l'impact du délai » (07/12/2026) : livrées avant ce jour, prime entière.
DATE_DEGRESSION_DEFAUT = "2027-01-01"
# Le COÛT d'une machine (07/12/2026) : sa dernière valeur d'entrée en stock HT non nulle — achat ou fabrication
# saisis avant la livraison. Sans elle, « 50 % de la valeur grand public, ramenée au HT ».
PRIX_PUBLIC_SANS_COUT_DEFAUT = 50.0        # % du prix « Vente standard » HT
TVA_DEFAUT = 19.0                          # % — si l'article n'a pas de modèle de TVA
DELAIS_DEFAUT = (4, 7, 14)                 # jours : prime entière, à 50 %, à 20 %
PARTS_DELAI = (1.0, 0.5, 0.2)              # la part de prime de chacun de ces délais ; après le dernier : 0
MACHINES_DEFAUT = (("Bi-osmose", 0), ("Osmoseurs Industriels", 0), ("Appareils commerciaux", 1))  # (groupe, seulement transformée)
MODE_TRANCHE = "À la part des ventes située dans la tranche"
MODE_TOTAL = "À tout le total de l’année"
# Prime d'INTERVENTION des techniciens (ses demandes du 08/12/2026 : « je veux maximiser mes rendez-vous par jour »,
# « un coefficient de modulation par rapport au retour client », la proposition « très bien » à affûter) — pour tout
# employé dont la main-d'œuvre compte (modes « Main d'œuvre » / « Ventes + Main d'œuvre ») :
#   - la main-d'œuvre des interventions terminées × le taux de main-d'œuvre (comme avant) ;
#   - RETOUR : une réparation chez le même client dans les `jours_retour` jours → la prime de l'intervention est
#     retirée (la direction peut la faire compter quand même : table « retours_comptes ») ;
#   - PAIEMENT : une intervention dont la commande doit encore de l'argent attend son paiement (« la prime suit
#     l'argent », comme les ventes) ; payée, elle compte à la date de l'intervention ;
#   - CADENCE : au-delà de `cadence_seuil` clients servis dans la journée, chaque client en plus rapporte
#     `cadence_montant` ;
#   - AVIS : la part de clients « Content » du mois (SMS d'avis après entretien) donne un coefficient (grille réglable),
#     appliqué à la prime d'intervention du mois (main-d'œuvre + cadence) ; moins de `avis_min_reponses` : inchangée.
# Tout vaut pour les interventions à partir de `date_techniciens` ; avant, seule la main-d'œuvre compte.
DATE_TECHNICIENS_DEFAUT = "2026-01-01"     # mon choix, à confirmer : seuls les employés réglés en main-d'œuvre sont touchés
CADENCE_SEUIL_DEFAUT = 4                   # clients par jour compris dans la prime de base
CADENCE_MONTANT_DEFAUT = 3.0               # DT par client au-delà (variante B proposée le 08/12/2026)
JOURS_RETOUR_DEFAUT = 30
AVIS_MIN_DEFAUT = 10                       # réponses dans le mois avant d'appliquer le coefficient
COEFFICIENTS_AVIS_DEFAUT = ((95.0, 1.10), (90.0, 1.00), (80.0, 0.85), (0.0, 0.70))
LIGNE_INTERVENTION, LIGNE_CADENCE, LIGNE_AVIS = "intervention", "cadence", "avis"
LIGNE_STOCK = "stock"           # écarts de stock du véhicule, soldés par trimestre (08/12/2026)


# --------------------------------------------------------------------------- règles pures

def bornes_trimestre(annee: int, trimestre: str) -> tuple[str, str]:
    i = TRIMESTRES.index(trimestre)
    debut = f"{annee}-{i * 3 + 1:02d}-01"
    fin = {"Q1": f"{annee}-03-31", "Q2": f"{annee}-06-30",
           "Q3": f"{annee}-09-30", "Q4": f"{annee}-12-31"}[trimestre]
    return debut, fin


def trimestre_de(date) -> str:
    """Trimestre calendaire d'une date (Q1..Q4)."""
    return TRIMESTRES[(getdate(date).month - 1) // 3]


def trimestre_courant(annee: int, aujourdhui=None) -> str:
    """Dernier trimestre pris en compte : celui d'aujourd'hui pour l'année en
    cours, Q4 pour une année passée, Q1 pour une année future (rien encore)."""
    aujourdhui = getdate(aujourdhui or nowdate())
    if aujourdhui.year > annee:
        return "Q4"
    if aujourdhui.year < annee:
        return "Q1"
    return trimestre_de(aujourdhui)


def periode(annee: int, aujourdhui=None) -> tuple[str, str]:
    """Du 1er janvier à la fin du trimestre courant — la borne du Script Report."""
    return f"{annee}-01-01", bornes_trimestre(annee, trimestre_courant(annee, aujourdhui))[1]


def ligne_eligible(item_group: str | None, item_code: str | None) -> bool:
    return not (item_group in GROUPES_NON_ELIGIBLES or item_code in CODES_NON_ELIGIBLES)


def prime_de(ht_eligible: float, taux: float = COMMISSION) -> float:
    """Sans arrondi par ligne : le Script Report sommait les primes brutes, et
    l'arrondi au millime ligne par ligne décalait le total de quelques dizaines
    de millimes sur mille commandes. Les totaux sont arrondis, pas les lignes."""
    return flt(flt(taux) * flt(ht_eligible))


def part_main_oeuvre(ht_mo: float, nb_techniciens: int) -> float:
    """Main-d'œuvre d'une commande partagée à parts égales entre les techniciens
    qui y ont réalisé une tâche (15 commandes sur 2026 en ont plusieurs)."""
    return flt(flt(ht_mo) / max(cint(nb_techniciens), 1))


def equipe_commande(taches: list, jours_retour: int = 0, compte: bool = False) -> dict:
    """PURE. Qui partage la main-d'œuvre d'UNE commande (08/12/2026). `taches` : ses tâches terminées
    [{tache, jour "AAAA-MM-JJ", type, equipe: [chef, renforts…]}].

    Sans retour : tous ceux qui y ont travaillé — chef ou renfort, quel que soit le jour — à parts égales (`origine`).
    RETOUR SUR LA MÊME COMMANDE : une tâche « Réparation » un AUTRE jour, au plus `jours_retour` jours après la première
    intervention → l'équipe d'origine perd sa prime, ceux qui sont revenus réparer (`reparateurs`, hors équipe
    d'origine) se partagent la prime. `compte` (la direction a fait compter le retour) : partage normal.
    → {origine, reparateurs, retour: {tache, jour, type} | None}."""
    import datetime as _d

    taches = sorted([t for t in taches or [] if t.get("jour")], key=lambda t: (str(t["jour"]), str(t.get("tache") or "")))
    if not taches:
        return {"origine": [], "reparateurs": [], "retour": None}
    d0 = _d.date.fromisoformat(str(taches[0]["jour"])[:10])

    def est_retour(t):
        if compte or cint(jours_retour) <= 0 or t.get("type") != "Réparation":
            return False
        ecart = (_d.date.fromisoformat(str(t["jour"])[:10]) - d0).days
        return 0 < ecart <= cint(jours_retour)

    def membres(liste):
        out = []
        for t in liste:
            for e in t.get("equipe") or []:
                if e and e not in out:
                    out.append(e)
        return out

    retours = [t for t in taches if est_retour(t)]
    origine = membres([t for t in taches if t not in retours])
    reparateurs = [e for e in membres(retours) if e not in origine]
    premier = retours[0] if retours else None
    return {"origine": origine, "reparateurs": reparateurs,
            "retour": {"tache": premier.get("tache"), "jour": str(premier["jour"])[:10], "type": premier.get("type"),
                       "commande": premier.get("commande")} if premier else None}


def compte_ventes(mode: str) -> bool:
    return mode in (MODE_VENTES, MODE_LES_DEUX, MODE_TECHNICIEN)


def compte_main_oeuvre(mode: str) -> bool:
    return mode in (MODE_MO, MODE_LES_DEUX, MODE_TECHNICIEN)


def appartient(sales_team: list[str], employee_name: str) -> bool:
    """Sans équipe de vente sur la commande, on la garde ; sinon l'employé doit y être."""
    return not sales_team or employee_name in sales_team


def reste(calcule: float, verse: float) -> float:
    return flt(flt(calcule) - flt(verse), PRECISION)


def applique_coefficient(brut: float, coefficient: float | None) -> float:
    """Prime retenue = brut × coefficient % (100 % sans fiche)."""
    coef = 100.0 if coefficient is None else flt(coefficient)
    return flt(flt(brut) * coef / 100.0, PRECISION)


def regles_actives(jour, depuis) -> bool:
    """PURE. Les nouvelles règles valent pour ce jour (livraison ou retour) ?"""
    return bool(depuis) and getdate(jour) >= getdate(depuis)


def depart_premiere_annee(livraisons, jour, jours: int = JOURS_NOUVEAU):
    """PURE. `livraisons` : les dates de TOUTES les livraisons du client (tous vendeurs).
    Renvoie le jour où le client est (re)devenu nouveau si `jour` tombe dans les 12 mois qui
    suivent, sinon None. Nouveau = premier achat, ou achat après plus de `jours` sans rien."""
    jour = getdate(jour)
    depart = precedente = None
    for d in sorted(getdate(x) for x in livraisons):
        if d > jour:
            break
        if precedente is None or (d - precedente).days > jours:
            depart = d
        precedente = d
    if depart is None:               # aucune livraison connue avant ce jour : c'est le premier achat
        return jour
    return depart if (jour - depart).days < jours else None


def tranches_normalisees(lignes) -> list[tuple]:
    """PURE. `lignes` : [(de, à ou None, taux en %)] en vrac. Triées ; un « à » vide vaut le début
    de la tranche suivante, et rien (sans limite) pour la dernière."""
    tri = sorted(((flt(de), flt(a) or None, flt(taux)) for de, a, taux in lignes), key=lambda t: t[0])
    return [(de, a or (tri[i + 1][0] if i + 1 < len(tri) else None), taux) for i, (de, a, taux) in enumerate(tri)]


def detail_tranches(total: float, tranches, mode: str = MODE_TRANCHE) -> list[dict]:
    """PURE. Ce que chaque tranche rapporte pour ce total de l'année.
    MODE_TRANCHE : le pourcentage s'applique à la part des ventes située dans la tranche (les
    montants s'additionnent). MODE_TOTAL : seul compte le pourcentage de la tranche où se trouve
    le total, appliqué à tout le total (plafonné au « à » de cette tranche s'il est dépassé)."""
    total = flt(total)
    atteintes = [i for i, (de, _a, _t) in enumerate(tranches) if total >= de and total > 0]
    out = []
    for i, (de, a, taux) in enumerate(tranches):
        atteinte = i in atteintes
        if mode == MODE_TOTAL:
            base = min(total, a) if a else total
            base = base if atteinte and i == atteintes[-1] else 0.0
        else:
            base = max(0.0, (min(total, a) if a else total) - de) if atteinte else 0.0
        out.append({"de": de, "a": a, "taux": taux, "atteinte": atteinte, "base": flt(base, PRECISION),
                    "montant": flt(base * taux / 100.0, PRECISION)})
    return out


def prochaine_tranche(total: float, tranches) -> tuple | None:
    """PURE. La première tranche pas encore atteinte."""
    for t in tranches:
        if flt(total) < t[0]:
            return t
    return None


def annee_en_vigueur(par_annee: dict, annee: int):
    """PURE. `par_annee` : {année de départ: …}. L'année de départ la plus récente déjà atteinte
    cette année-là ; None pour une année d'avant la première."""
    en_vigueur = [a for a in par_annee if cint(a) <= cint(annee)]
    return max(en_vigueur, key=cint) if en_vigueur else None


def paliers_de_l_annee(par_annee: dict, annee: int) -> list:
    """PURE. `par_annee` : {année de départ: tranches}. Le barème le plus récent déjà en vigueur
    cette année-là ; rien pour une année d'avant le premier barème."""
    depart = annee_en_vigueur(par_annee, annee)
    return list(par_annee[depart]) if depart is not None else []


def bareme_de(config: dict, employee: str, annee: int) -> str | None:
    """PURE. Le nom du barème de prime annuelle affecté à l'employé pour cette année."""
    par_annee = (config.get("baremes") or {}).get(employee) or {}
    depart = annee_en_vigueur(par_annee, annee)
    return par_annee[depart] if depart is not None else None


def prime_annuelle(total: float, tranches, mode: str = MODE_TRANCHE) -> float:
    """PURE. La prime annuelle pour ce total de ventes HT."""
    return flt(sum(t["montant"] for t in detail_tranches(total, tranches, mode)), PRECISION)


def mois_de_paiement(montant: float, regle: dict | None = None) -> int:
    """PURE. En combien de mois se paie la prime de fin d'année : en une fois (janvier) en dessous
    du seuil bas, sur `mois_moyen` du seuil bas au seuil haut compris, sur `mois_haut` au-dessus."""
    r = {**PAIEMENT_ANNUELLE_DEFAUT, **(regle or {})}
    montant = flt(montant, PRECISION)
    if montant <= 0:
        return 0
    if montant < flt(r["seuil_bas"]):
        return 1
    return max(cint(r["mois_moyen"]), 1) if montant <= flt(r["seuil_haut"]) else max(cint(r["mois_haut"]), 1)


def echeancier_annuelle(montant: float, annee: int, regle: dict | None = None) -> list[dict]:
    """PURE. Les échéances de la prime de fin d'année de `annee` : parts égales, une par mois à
    partir de janvier de l'année suivante ; la dernière prend l'arrondi.
    → [{"mois": "2027-01", "montant": …}]."""
    n = mois_de_paiement(montant, regle)
    if not n:
        return []
    part = flt(flt(montant) / n, PRECISION)
    out = [{"mois": f"{cint(annee) + 1 + (i // 12)}-{(i % 12) + 1:02d}", "montant": part} for i in range(n)]
    out[-1]["montant"] = flt(flt(montant) - part * (n - 1), PRECISION)
    return out


def suivre_echeancier(echeancier: list[dict], verse: float) -> list[dict]:
    """PURE. Ce qui est déjà versé sur chaque échéance : les versements soldent les échéances
    dans l'ordre. → les mêmes échéances avec `verse` et `reste`."""
    disponible = flt(verse)
    out = []
    for e in echeancier:
        pris = min(max(disponible, 0.0), flt(e["montant"]))
        disponible -= pris
        out.append({**e, "verse": flt(pris, PRECISION), "reste": flt(flt(e["montant"]) - pris, PRECISION)})
    return out


def part_de_prime(nom: str, est_traitant: bool, affectes: list[str], traitant_vendeur: str | None,
                  part_traite: float, part_affecte: float) -> tuple:
    """PURE. Partage quand un vendeur traite le client d'un autre → (part, rôle, avec qui) ; la
    part est la fraction de la commande comptée pour lui (1 = toute la commande) — elle vaut pour
    sa prime sur la vente comme pour son total annuel —, ou None si la commande ne compte pas.
    `affectes` : les vendeurs à qui le client est affecté pour cette commande ; `traitant_vendeur` :
    le nom de celui qui a créé la commande s'il a une prime de vente, sinon None ;
    `part_traite` / `part_affecte` : les deux parts réglées, en fraction (0,75 et 0,25)."""
    autres = [a for a in affectes if a != nom]
    if est_traitant:
        if nom in affectes or not autres:
            return 1.0, None, None                       # son client, ou le client de personne
        if traitant_vendeur != nom:
            return None, None, None                      # il n'a pas de prime de vente : tout reste au vendeur du client
        return flt(part_traite), "traite", ", ".join(autres)
    if nom not in affectes:
        return None, None, None
    if traitant_vendeur and traitant_vendeur != nom:
        return flt(part_affecte) / len(affectes), "affecte", traitant_vendeur
    return 1.0, None, None                               # créée par quelqu'un sans prime de vente : tout pour lui


def pertes_par_commande(pertes: list[dict], tolerance: float = PERTE_TOLEREE_DEFAUT) -> dict[str, dict]:
    """PURE. Les commandes retirées de la prime pour perte de non paiement. `pertes` : une ligne par
    écriture et par commande ({commande, jour, montant, piece, piece_type}). Une commande est retirée
    quand le total de ses pertes DÉPASSE la tolérance ; elle l'est au jour de sa dernière perte.
    → {commande: {"montant", "jour", "piece", "piece_type", "pieces"}}."""
    par = {}
    for p in sorted(pertes, key=lambda p: (str(p["jour"]), str(p.get("piece") or ""))):
        e = par.setdefault(p["commande"], {"montant": 0.0, "jour": None, "piece": None, "piece_type": None, "pieces": 0})
        e["montant"] += flt(p["montant"])
        e["jour"], e["piece"], e["piece_type"] = str(p["jour"])[:10], p.get("piece"), p.get("piece_type")
        e["pieces"] += 1
    return {c: dict(e, montant=flt(e["montant"], PRECISION)) for c, e in par.items() if flt(e["montant"], PRECISION) > flt(tolerance)}


NUMERO_COMMANDE = re.compile(r"SAL-ORD-\d{4}-\d+")


def commande_d_une_dette(source: str | None, remarque: str | None, commandes_facture: list[str] | None) -> str | None:
    """PURE. La commande que vise une dette rattachée à une FACTURE (la facture du mois regroupe
    plusieurs commandes) : la commande d'origine notée sur la pièce ; à défaut le numéro de commande
    écrit dans sa remarque, s'il fait partie de la facture ; à défaut la seule commande de la
    facture. Sinon None : on ne devine pas."""
    commandes = list(commandes_facture or [])
    if source:
        return source
    for numero in NUMERO_COMMANDE.findall(remarque or ""):
        if numero in commandes:
            return numero
    return commandes[0] if len(commandes) == 1 else None


def dettes_par_commande(pieces: list[dict]) -> dict[str, dict]:
    """PURE. Ce qui reste dû, commande par commande. `pieces` : une ligne par pièce de dette encore
    ouverte ({piece, jour, nature, restant, parts: [(commande, montant de la pièce pour elle)]}).
    Une pièce payée en partie ne laisse à chaque commande que sa part du restant.
    → {commande: {"montant", "depuis" (la plus ancienne pièce), "pieces", "natures"}}."""
    par = {}
    for p in sorted(pieces, key=lambda p: (str(p.get("jour") or ""), str(p.get("piece") or ""))):
        parts = [(c, flt(m)) for c, m in (p.get("parts") or []) if c and flt(m) > 0]
        total = sum(m for _c, m in parts)
        restant = flt(p.get("restant"))
        if not total or restant <= 0:
            continue
        ratio = min(restant / total, 1.0)
        for commande, montant in parts:
            e = par.setdefault(commande, {"montant": 0.0, "depuis": str(p.get("jour") or "")[:10], "pieces": [], "natures": []})
            e["montant"] += montant * ratio
            if p.get("piece") and p["piece"] not in e["pieces"]:
                e["pieces"].append(p["piece"])
            if p.get("nature") and p["nature"] not in e["natures"]:
                e["natures"].append(p["nature"])
    return {c: dict(e, montant=flt(e["montant"], PRECISION)) for c, e in par.items() if flt(e["montant"], PRECISION) > 0.009}


def prime_au_paiement(livree_le, total: float = 0.0, reglements=(), dette: dict | None = None, annee: int | None = None,
                      tolerance: float = PERTE_TOLEREE_DEFAUT, aujourdhui=None, seuil: float = SEUIL_REGLEMENT) -> dict | None:
    """PURE. La prime d'une vente suit l'argent reçu (ses mots, 07/12/2026 : « il y a une partie payée »).

    total : ce que la vente doit (TTC de la commande) ; reglements : [(jour, montant)] reçus, chacun une fois (un
    chèque / une traite : le jour où il est reçu) ; dette : ce qui reste dû aujourd'hui ; annee : l'année du calcul.
    Chaque règlement compte sa part de la prime (montant ÷ total) au trimestre où il est reçu — jamais avant la
    livraison (un acompte compte à la livraison). Ce qui reste dû au-delà de `tolerance` (un timbre, un arrondi ne
    bloque pas) et une échéance pas encore arrivée attendent. Ce que les règlements retrouvés n'expliquent pas
    (comptant non noté, retenue à la source, avoir) compte à la livraison.
    → None : toute la prime compte au trimestre de la livraison (le cas courant). Sinon :
      {"parts": [{"cle", "part", "payee_le", "montant"}] dans l'ordre des jours — cle = trimestre de `annee` ("Q1"…)
       ou une autre année (int) ; "attente" : part encore due ou à venir ; "du" : montant dû ; "prevue_le"}."""
    if not livree_le:
        return None
    livree_le = getdate(livree_le)
    jour = getdate(aujourdhui or nowdate())
    annee = cint(annee) or livree_le.year
    total = flt(total)
    du = flt(dette.get("montant")) if dette and flt(dette.get("montant")) > flt(tolerance) else 0.0
    if total <= 0:
        # Total inconnu : tout ou rien.
        return {"parts": [], "attente": 1.0, "du": flt(du, PRECISION), "prevue_le": None} if du else None
    du = min(du, total)
    reste = total - du                      # ce qui a été réglé, à placer dans le temps
    recus, a_venir, prevue = defaultdict(float), 0.0, None
    for j, m in sorted((max(getdate(j), livree_le), flt(m)) for j, m in reglements or () if j and flt(m) >= flt(seuil)):
        m = min(m, reste)
        if m <= 0.0005:
            break
        reste -= m
        if j > jour:
            a_venir += m                    # échéance notée dans le futur : pas encore reçue
            prevue = min(prevue or j, j)
        else:
            recus[j] += m
    recus[livree_le] += reste
    cle = lambda j: trimestre_de(j) if j.year == annee else j.year
    parts = {}
    for j in sorted(recus):
        if recus[j] <= 0.0005:
            continue
        p = parts.setdefault(cle(j), {"cle": cle(j), "montant": 0.0, "payee_le": None})
        p["montant"] += recus[j]
        p["payee_le"] = str(j)
    attente = du + a_venir
    if attente <= 0.0005 and list(parts) == [cle(livree_le)]:
        return None
    return {"parts": [dict(p, part=p["montant"] / total, montant=flt(p["montant"], PRECISION)) for p in parts.values()],
            "attente": attente / total, "du": flt(du, PRECISION), "prevue_le": str(prevue) if prevue else None}


def regle_machine(item_group: str | None, item_code: str | None, machines: dict) -> dict | None:
    """PURE. Cette ligne vendue est-elle une machine construite chez nous ? Rend sa règle
    {"transformee": ne compte que si un reconditionnement l'a produite, "delais": (j100, j50, j20)}
    ou None. `machines` : {"groupes": {groupe: règle}, "articles": {article: règle}}.
    L'article précis l'emporte sur son groupe."""
    articles, groupes = machines.get("articles") or {}, machines.get("groupes") or {}
    if item_code in articles:
        return articles[item_code]
    return groupes.get(item_group)


def prix_ht(prix_ttc, taux_tva) -> float:
    """PURE. 3 580 TTC à 19 % → 3 008,403 HT."""
    return flt(flt(prix_ttc) / (1 + flt(taux_tva) / 100.0), PRECISION)


def cout_de_machine(cout_reel=None, prix_public=None, taux_tva=TVA_DEFAUT, part_prix_public=PRIX_PUBLIC_SANS_COUT_DEFAUT / 100.0):
    """PURE. (coût unitaire HT, d'où il vient) d'une machine livrée : « reel » — sa dernière valeur d'entrée en stock
    non nulle (achat ou fabrication saisis avant la livraison) ; sinon « prix_public » — `part_prix_public` de son prix
    « Vente standard » (TTC), TVA retirée ; sinon (0, None) : coût non enregistré, pas de prime."""
    if flt(cout_reel) > 0:
        return flt(cout_reel, PRECISION), "reel"
    if flt(prix_public) > 0 and flt(part_prix_public) > 0:
        return flt(prix_ht(prix_public, taux_tva) * flt(part_prix_public), PRECISION), "prix_public"
    return 0.0, None


def valeur_au(historique, jour):
    """PURE. La dernière valeur de [(jour, valeur)] (dans l'ordre des jours) datée au plus tard `jour` ; un jour None
    vaut depuis toujours. None s'il n'y en a pas."""
    jour = getdate(jour)
    valeur = None
    for j, v in historique or []:
        if j is None or getdate(j) <= jour:
            valeur = v
    return valeur


def part_selon_delai(jours, delais) -> float:
    """PURE. La part de la prime de construction selon le délai (en jours) entre la commande et la
    livraison. `delais` : (jusqu'à … jours la prime entière, jusqu'à … 50 %, jusqu'à … 20 %) ;
    au-delà du dernier délai rempli : rien. Aucun délai rempli, ou délai inconnu (livraison sans
    commande) : prime entière."""
    paliers = [(cint(limite), part) for limite, part in zip(delais or (), PARTS_DELAI) if cint(limite) > 0]
    if not paliers or jours is None:
        return 1.0
    for limite, part in paliers:
        if cint(jours) <= limite:
            return part
    return 0.0


def unites_transformees(livraisons, transformations) -> dict:
    """PURE. Quelles unités livrées sortent d'une transformation ? Pour UN article :
    `livraisons` [(clé, date, quantité)], `transformations` [(date, quantité)]. Chaque unité
    transformée sert une fois, à la première livraison qui la suit (le jour même compte).
    Rend {clé: quantité transformée} (les clés à 0 sont absentes)."""
    evenements = sorted([(str(d), 0, None, flt(q)) for d, q in transformations if flt(q) > 0]
                        + [(str(d), 1, cle, flt(q)) for cle, d, q in livraisons if flt(q) > 0],
                        key=lambda e: (e[0], e[1]))
    stock, out = 0.0, defaultdict(float)
    for _jour, sens, cle, qte in evenements:
        if sens == 0:
            stock += qte
        elif stock > 0:
            pris = min(stock, qte)
            stock -= pris
            out[cle] += pris
    return dict(out)


def pourcentage(part: float, total: float) -> float:
    """PURE. `part` en pourcentage de `total` (2 décimales) ; 0 quand il n'y a pas de total."""
    return flt(flt(part) / flt(total) * 100.0, 2) if flt(total) else 0.0


def bonus_du_jour(clients: int, seuil: int, premier: float, suivant: float | None = None) -> float:
    """PURE. Le bonus d'une journée : rien jusqu'à `seuil` clients ; le 1er client au-delà rapporte `premier`, chacun des
    suivants `suivant` (absent : `premier`, la règle d'origine). Sa règle du 08/12/2026 (seuil 4, 2 DT puis 1 DT) :
    4 → 0, 5 → 2, 6 → 3, 7 → 4…"""
    en_plus = max(0, cint(clients) - max(0, cint(seuil)))
    if not en_plus:
        return 0.0
    suivant = flt(premier) if suivant is None else flt(suivant)
    return flt(flt(premier) + (en_plus - 1) * suivant, PRECISION)


def bonus_cadence(par_jour: dict, seuil: int, montant: float, suivant: float | None = None) -> dict[str, dict]:
    """PURE. Le bonus de cadence, mois par mois. `par_jour` : {jour: ensemble des clients servis ce jour-là
    (interventions terminées)} ; au-delà de `seuil` clients dans la journée, le 1er client en plus rapporte `montant`,
    chacun des suivants `suivant` (voir `bonus_du_jour`).
    → {« AAAA-MM »: {"jours": [{jour, clients, au_dela, bonus}], "au_dela", "prime", "interventions", "jours_travailles"}}."""
    out = {}
    seuil = max(0, cint(seuil))
    for jour in sorted(par_jour, key=str):
        n = len(par_jour[jour] or ())
        if not n:
            continue
        e = out.setdefault(str(jour)[:7], {"jours": [], "au_dela": 0, "prime": 0.0, "interventions": 0, "jours_travailles": 0})
        e["interventions"] += n
        e["jours_travailles"] += 1
        en_plus = max(0, n - seuil)
        if en_plus:
            bonus = bonus_du_jour(n, seuil, montant, suivant)
            e["jours"].append({"jour": str(jour)[:10], "clients": n, "au_dela": en_plus, "bonus": bonus})
            e["au_dela"] += en_plus
            e["prime"] += bonus
    for e in out.values():
        e["prime"] = flt(e["prime"], PRECISION)
    return out


def coefficient_avis(reponses: int, contents: int, grille, minimum: int = AVIS_MIN_DEFAUT) -> float | None:
    """PURE. Le coefficient « avis clients » d'un mois : None (prime inchangée) tant qu'il y a moins de `minimum`
    réponses, que la grille est vide ou qu'aucune ligne n'est atteinte ; sinon celui de la ligne la plus haute atteinte
    par la part de « Content » (en %). `grille` : [(à partir de %, coefficient)]."""
    reponses, contents = cint(reponses), cint(contents)
    if reponses <= 0 or reponses < cint(minimum) or not grille:
        return None
    part = 100.0 * contents / reponses
    atteintes = [(flt(seuil), flt(coef)) for seuil, coef in grille if part + 1e-9 >= flt(seuil)]
    return max(atteintes)[1] if atteintes else None


def retour_apres(jour, suivantes, jours: int) -> dict | None:
    """PURE. La première réparation chez le même client APRÈS le jour de l'intervention et au plus `jours` jours plus
    tard. `suivantes` : [{tache, jour, type, commande}] du client, hors la commande de l'intervention."""
    if cint(jours) <= 0:
        return None
    d = getdate(jour)
    dans = [s for s in suivantes or [] if 0 < (getdate(s["jour"]) - d).days <= cint(jours)]
    return min(dans, key=lambda s: (str(s["jour"]), str(s.get("tache") or ""))) if dans else None


def ecarts_stock_par_trimestre(verifs: list[dict], aujourd_hui: str) -> list[dict]:
    """PURE. Les écarts de stock du véhicule d'un technicien, soldés trimestre par trimestre (sa décision du 08/12/2026) :
    AU PRIX DE VENTE, un surplus s'ajoute, un manque se retire, quelle que soit l'explication. Chaque vérification
    terminée remet le stock du véhicule au compté : ses écarts sont ceux depuis la précédente, ils s'additionnent.
    `verifs` : [{name, date, valeur_ecarts_vente (net), valeur_manquants_vente}]. → une entrée par trimestre, rangée
    dans le mois de sa fin (ou le mois en cours tant que le trimestre n'est pas fini)."""
    par = {}
    for v in sorted(verifs or [], key=lambda v: (str(v.get("date")), str(v.get("name") or ""))):
        d = getdate(v["date"])
        q = (d.month - 1) // 3
        net, manque = flt(v.get("valeur_ecarts_vente")), flt(v.get("valeur_manquants_vente"))
        e = par.setdefault((d.year, q), {"debut": "%04d-%02d-01" % (d.year, 3 * q + 1), "fin_mois": "%04d-%02d" % (d.year, 3 * q + 3),
                                         "surplus": 0.0, "manque": 0.0, "net": 0.0, "verifications": []})
        e["surplus"] += net + manque
        e["manque"] += manque
        e["net"] += net
        e["verifications"].append({"name": v.get("name"), "date": str(d), "net": flt(net, PRECISION)})
    out = []
    courant = str(aujourd_hui)[:7]
    for cle in sorted(par):
        e = par[cle]
        for k in ("surplus", "manque", "net"):
            e[k] = flt(e[k], PRECISION)
        e["en_cours"] = courant <= e["fin_mois"]
        e["mois"] = min(e["fin_mois"], courant)
        e["derniere"] = e["verifications"][-1]["date"]
        out.append(e)
    return out


def interventions_par_mois(taches: list[dict]) -> list[dict]:
    """PURE. La carte « Interventions » de la prime d'un technicien, mois par mois : commandes, main-d'œuvre, prime,
    retours (prime retirée), attente de paiement, cadence (jours, clients au-delà, bonus), avis (réponses, part de
    contents, coefficient, ajustement) et le total du mois."""
    mois = {}
    for t in taches or []:
        if t.get("type") in PSA.TYPES:
            continue                    # blocs « Stock & achats » et conteneurs : leur propre carte
        m = t.get("mois") or str(t.get("date_tache") or "")[:7]
        if not m:
            continue
        e = mois.setdefault(m, {"mois": m, "trimestre": t.get("trimestre"), "commandes": 0, "ht_mo": 0.0, "prime_mo": 0.0,
                                "retours": 0, "retire": 0.0, "attente_n": 0, "attente": 0.0, "interventions": 0,
                                "jours_travailles": 0, "au_dela": 0, "bonus": 0.0, "avis": None, "ajustement": 0.0,
                                "stock": None, "total": 0.0})
        typ = t.get("type") or LIGNE_INTERVENTION
        if typ == LIGNE_INTERVENTION:
            e["commandes"] += 1
            e["ht_mo"] += flt(t.get("part"))
            e["prime_mo"] += flt(t.get("prime"))
            if t.get("retour") and not t.get("retour_compte"):
                e["retours"] += 1
                e["retire"] += flt(t.get("prime_retiree"))
            if t.get("attente"):
                e["attente_n"] += 1
                e["attente"] += flt(t.get("attente"))
        elif typ == LIGNE_CADENCE:
            e["interventions"] += cint(t.get("interventions"))
            e["jours_travailles"] += cint(t.get("jours_travailles"))
            e["au_dela"] += cint(t.get("au_dela"))
            e["bonus"] += flt(t.get("prime"))
        elif typ == LIGNE_AVIS:
            e["avis"] = {k: t.get(k) for k in ("reponses", "contents", "pct", "coefficient", "base")}
            e["ajustement"] += flt(t.get("prime"))
        elif typ == LIGNE_STOCK:
            e["stock"] = {k: t.get(k) for k in ("debut", "fin_mois", "surplus", "manque", "net", "verifications", "en_cours")}
        e["total"] += flt(t.get("prime"))
    out = []
    for m in sorted(mois):
        e = mois[m]
        for k in ("ht_mo", "prime_mo", "retire", "attente", "bonus", "ajustement", "total"):
            e[k] = flt(e[k], PRECISION)
        if not e["interventions"]:
            e["interventions"] = e["commandes"]       # avant les règles des techniciens : une commande = une intervention
        e["par_jour"] = flt(e["interventions"] / e["jours_travailles"], 1) if e["jours_travailles"] else None
        out.append(e)
    return out


def cout_par_groupe(lignes: list[dict], taches: list[dict], groupe_de: dict, machines: list[dict] | None = None) -> dict[str, dict]:
    """PURE. Ce que les ventes à chaque groupe de clients ont rapporté en prime, AVANT coefficient :
    {groupe: {ventes_primees, prime_ventes, ht_mo, prime_mo, cout_machines, prime_construction}}.
    `groupe_de` : {client: groupe}. Seules comptent les lignes de l'année (trimestre connu) ; un
    retour vient en moins. `machines` : les lignes de la prime de construction."""
    out = defaultdict(lambda: {"ventes_primees": 0.0, "prime_ventes": 0.0, "ht_mo": 0.0, "prime_mo": 0.0,
                               "cout_machines": 0.0, "prime_construction": 0.0})
    for l in lignes:
        if l["trimestre"]:
            g = out[groupe_de.get(l["client"]) or SANS_GROUPE]
            g["ventes_primees"] += flt(l["ht_e"]) * flt(l.get("part", 1.0))
            g["prime_ventes"] += flt(l["prime"])
    for t in taches:
        # Bonus de cadence et ajustement des avis : sans client, ils se répartissent avec la prime retenue.
        if t["trimestre"] and (t.get("type") or LIGNE_INTERVENTION) == LIGNE_INTERVENTION:
            g = out[groupe_de.get(t["client"]) or SANS_GROUPE]
            g["ht_mo"] += flt(t["part"])
            g["prime_mo"] += flt(t["prime"])
    for c in machines or []:
        if c["trimestre"]:
            g = out[groupe_de.get(c["client"]) or SANS_GROUPE]
            g["cout_machines"] += flt(c["part"])
            g["prime_construction"] += flt(c["prime"])
    return {nom: {k: flt(v, PRECISION) for k, v in g.items()} for nom, g in out.items()}


def repartir_par_groupe(par_groupe: dict[str, dict], retenu: float, annuelle: float) -> dict[str, float]:
    """PURE. La prime d'un employé ramenée à chaque groupe de clients : sa prime retenue (après
    coefficients, hors prime annuelle) au prorata de la prime brute gagnée sur le groupe, et sa
    prime annuelle au prorata de ses ventes au groupe. La somme rend `retenu + annuelle`."""
    def gagne(g):
        return g["prime_ventes"] + g["prime_mo"] + flt(g.get("prime_construction"))

    brut = sum(gagne(g) for g in par_groupe.values())
    ventes = sum(g["ventes_primees"] for g in par_groupe.values())
    return {nom: flt((gagne(g) / brut * flt(retenu) if brut else 0.0)
                     + (g["ventes_primees"] / ventes * flt(annuelle) if ventes > 0 else 0.0), PRECISION)
            for nom, g in par_groupe.items()}


def cout_employe(lignes: list[dict], taches: list[dict], synthese: dict, mode: str, machines: list[dict] | None = None) -> dict:
    """PURE. Ce que coûte la prime d'un employé sur l'année et ce qu'elle pèse dans SES ventes.
    `synthese` : `_synthese` calculée sur toute l'année (4 trimestres ouverts). Le pourcentage se
    lit sur ses ventes HT s'il est payé sur les ventes, sinon sur sa main-d'œuvre, sinon (prime de
    construction seule) sur le coût compté des machines construites."""
    ventes = base_annuelle(lignes)
    ht_mo = flt(sum(flt(t["part"]) for t in taches if t["trimestre"]), PRECISION)
    cout_machines = flt(sum(flt(c["part"]) for c in machines or [] if c["trimestre"]), PRECISION)
    sur_ventes = compte_ventes(mode)
    base, libelle = (ventes, "ventes") if sur_ventes else (ht_mo, "main-d’œuvre") if compte_main_oeuvre(mode) \
        else (0.0, "objectifs stock & achats") if mode == MODE_STOCK_ACHATS else (cout_machines, "machines construites")
    return {"ventes_ht": ventes, "ht_mo": ht_mo, "cout_machines": cout_machines,
            "prime_ventes": synthese["total_vente"], "prime_mo": synthese["total_mo"],
            "prime_construction": synthese.get("total_construction", 0.0),
            "prime_objectifs": synthese.get("total_objectifs", 0.0),
            "annuelle": synthese["total_annuelle"], "brut": synthese["total_brut"],
            # La prime de fin d'année se calcule à part des trimestres : le coût de l'année les additionne.
            "total": flt(synthese["total_calcule"] + synthese["total_annuelle"], PRECISION),
            "verse": flt(synthese["total_verse"] + flt(synthese.get("annuelle_verse")), PRECISION),
            "base": base, "base_libelle": libelle,
            "pct": pourcentage(synthese["total_calcule"] + synthese["total_annuelle"], base)}


def simulation(ventes_ht: float, nouveaux_ht: float, annee: int, employee: str, config: dict) -> dict:
    """PURE (lit seulement `config`). Les deux primes de vente d'un employé pour un total de
    ventes HT sur l'année, dont `nouveaux_ht` chez des nouveaux clients pros."""
    ventes = max(flt(ventes_ht), 0.0)
    nouveaux = min(max(flt(nouveaux_ht), 0.0), ventes)
    depuis = config.get("depuis")
    nouveau_actif = bool(depuis) and cint(annee) >= getdate(depuis).year and bool(config.get("groupes_nouveau"))
    taux_nouveau = config["taux_nouveau"] if nouveau_actif else config["taux_vente"]
    prime_ventes = flt((ventes - nouveaux) * config["taux_vente"], PRECISION)
    prime_nouveaux = flt(nouveaux * taux_nouveau, PRECISION)
    tranches = paliers_de_l_annee((config.get("paliers") or {}).get(employee) or {}, annee)
    mode = config.get("mode_paliers") or MODE_TRANCHE
    detail = detail_tranches(ventes, tranches, mode)
    annuelle = flt(sum(t["montant"] for t in detail), PRECISION)
    total = flt(prime_ventes + prime_nouveaux + annuelle, PRECISION)
    return {"annee": cint(annee), "ventes_ht": ventes, "nouveaux_ht": nouveaux, "bareme": bareme_de(config, employee, annee),
            "taux_vente": config["taux_vente"], "taux_nouveau": taux_nouveau, "nouveau_actif": nouveau_actif,
            "regles_depuis": depuis, "prime_ventes": prime_ventes, "prime_nouveaux": prime_nouveaux,
            "tranches": detail, "mode_paliers": mode, "annuelle": annuelle, "total": total,
            "taux_effectif": flt(total / ventes * 100.0, 3) if ventes else 0.0}


# --------------------------------------------------------------------------- accès données

def _config() -> dict:
    """Taux (en fraction) et mode par employé. Sans fiche : 2 % ventes, tout le monde en « Ventes »."""
    cfg = frappe.get_cached_doc("Config Prime") if frappe.db.exists("DocType", "Config Prime") else None
    if not cfg:
        return {"taux_vente": COMMISSION, "taux_mo": COMMISSION, "modes": {},
                "depuis": None, "taux_nouveau": COMMISSION, "groupes_nouveau": (), "paliers": {},
                "baremes": {}, "mode_paliers": MODE_TRANCHE, "part_traite": 0.0, "part_affecte": 0.0,
                "annee_comportements": ANNEE_COMPORTEMENTS_DEFAUT, "cible_interventions": CIBLE_INTERVENTIONS_DEFAUT,
                "heure_arrivee": HEURE_ARRIVEE_DEFAUT, "tolerance_arrivee": TOLERANCE_ARRIVEE_DEFAUT,
                "pertes": {"depuis": None, "tolerance": PERTE_TOLEREE_DEFAUT}, "au_paiement": None,
                "paiement_annuelle": dict(PAIEMENT_ANNUELLE_DEFAUT),
                "construction": {"depuis": None, "parts": {}, "machines": {"groupes": {}, "articles": {}},
                                 "degression_depuis": None, "prix_public": PRIX_PUBLIC_SANS_COUT_DEFAUT / 100.0, "retirees": {}},
                "techniciens": {"depuis": None}, "stock_achats": PSA.config(None)}
    modes = {l.employee: (l.mode if l.mode in MODES else MODE_VENTES) for l in (cfg.employes or [])}
    # Barème de prime annuelle affecté à chaque employé : {employé: {année de départ: tranches / nom du barème}}.
    paliers, baremes = defaultdict(dict), defaultdict(dict)
    for p in cfg.get("paliers") or []:
        if p.get("bareme"):
            paliers[p.employee][cint(p.annee)] = tranches_du_bareme(p.bareme)
            baremes[p.employee][cint(p.annee)] = p.bareme
    return {"taux_vente": flt(cfg.taux_vente) / 100.0, "taux_mo": flt(cfg.taux_main_oeuvre) / 100.0, "modes": modes,
            "depuis": str(cfg.get("date_nouvelles_regles")) if cfg.get("date_nouvelles_regles") else None,
            "taux_nouveau": flt(cfg.get("taux_nouveau_client")) / 100.0,
            "groupes_nouveau": tuple(g.customer_group for g in cfg.get("groupes_nouveau_client") or []),
            "paliers": {e: dict(par_annee) for e, par_annee in paliers.items()},
            "baremes": {e: dict(par_annee) for e, par_annee in baremes.items()},
            "mode_paliers": cfg.get("mode_paliers") if cfg.get("mode_paliers") in (MODE_TRANCHE, MODE_TOTAL) else MODE_TRANCHE,
            "part_traite": flt(cfg.get("part_traite")) / 100.0, "part_affecte": flt(cfg.get("part_affecte")) / 100.0,
            "annee_comportements": cint(cfg.get("annee_comportements")) or ANNEE_COMPORTEMENTS_DEFAUT,
            "cible_interventions": flt(cfg.get("cible_interventions")) or CIBLE_INTERVENTIONS_DEFAUT,
            "heure_arrivee": str(cfg.get("heure_arrivee_magasin") or HEURE_ARRIVEE_DEFAUT),
            "tolerance_arrivee": TOLERANCE_ARRIVEE_DEFAUT if cfg.get("tolerance_arrivee") is None else cint(cfg.get("tolerance_arrivee")),
            "pertes": {"depuis": str(cfg.get("date_pertes")) if cfg.get("date_pertes") else None,
                       "tolerance": PERTE_TOLEREE_DEFAUT if cfg.get("perte_toleree") is None else flt(cfg.get("perte_toleree"))},
            "au_paiement": str(cfg.get("date_prime_au_paiement")) if cfg.get("date_prime_au_paiement") else None,
            "paiement_annuelle": {
                "seuil_bas": flt(cfg.get("annuelle_seuil_bas")) or PAIEMENT_ANNUELLE_DEFAUT["seuil_bas"],
                "seuil_haut": flt(cfg.get("annuelle_seuil_haut")) or PAIEMENT_ANNUELLE_DEFAUT["seuil_haut"],
                "mois_moyen": cint(cfg.get("annuelle_mois_moyen")) or PAIEMENT_ANNUELLE_DEFAUT["mois_moyen"],
                "mois_haut": cint(cfg.get("annuelle_mois_haut")) or PAIEMENT_ANNUELLE_DEFAUT["mois_haut"]},
            "construction": _config_construction(cfg),
            "techniciens": _config_techniciens(cfg),
            "stock_achats": PSA.config(cfg)}


def _config_techniciens(cfg) -> dict:
    """La prime d'intervention telle que réglée (onglet « Techniciens » de Config Prime)."""
    def entier(champ, defaut):
        return defaut if cfg.get(champ) is None else cint(cfg.get(champ))

    return {"depuis": str(cfg.get("date_techniciens")) if cfg.get("date_techniciens") else None,
            "seuil": entier("cadence_seuil", CADENCE_SEUIL_DEFAUT),
            "montant": flt(cfg.get("cadence_montant")),
            "jours_retour": entier("jours_retour", JOURS_RETOUR_DEFAUT),
            "comptes": {l.commande: {"remarque": l.remarque, "par": l.compte_par, "le": str(l.compte_le) if l.compte_le else None}
                        for l in cfg.get("retours_comptes") or [] if l.get("commande")},
            "avis_min": entier("avis_min_reponses", AVIS_MIN_DEFAUT),
            "grille": sorted(((flt(l.contents_min), flt(l.coefficient)) for l in cfg.get("coefficients_avis") or []), reverse=True),
            "tolerance": PERTE_TOLEREE_DEFAUT if cfg.get("perte_toleree") is None else flt(cfg.get("perte_toleree")),
            "stock": entier("stock_dans_prime", 1),
            # 08/12/2026 : chaque client au-delà du 1er (None : comme le 1er) ; taux de vente du mode « Technicien »
            "suivant": None if cfg.get("cadence_montant_suivant") is None else flt(cfg.get("cadence_montant_suivant")),
            "taux_vente": (TAUX_VENTE_TECHNICIEN_DEFAUT if cfg.get("taux_vente_technicien") is None
                           else flt(cfg.get("taux_vente_technicien"))) / 100.0}


def _config_construction(cfg) -> dict:
    """La prime de construction telle que réglée : date de départ, qui est payé ({employé: {taux
    en fraction, role}}, les lignes à 0 % écartées) et les machines qui comptent."""
    parts = {}
    for l in cfg.get("construction_employes") or []:
        if l.employee and flt(l.taux) > 0:
            ancien = parts.get(l.employee)
            # « En renfort » : payé seulement sur les machines où il a aidé (deux lignes : en renfort si les deux le sont)
            renfort = l.role == ROLE_RENFORT and (not ancien or ancien["renfort"])
            parts[l.employee] = {"taux": flt(l.taux) / 100.0 + (ancien["taux"] if ancien else 0.0),
                                 "role": l.role if not ancien else f"{ancien['role']} + {l.role}", "renfort": renfort}
    machines = {"groupes": {}, "articles": {}}
    for l in cfg.get("machines_construites") or []:
        regle = {"transformee": bool(cint(l.seulement_transformee)),
                 "delais": (cint(l.get("jours_100")), cint(l.get("jours_50")), cint(l.get("jours_20")))}
        if l.get("item_code"):
            machines["articles"][l.item_code] = regle
        elif l.get("item_group"):
            machines["groupes"][l.item_group] = regle
    retirees = {(l.bl, l.item_code): {"remarque": l.remarque, "par": l.retire_par, "le": str(l.retire_le) if l.retire_le else None}
                for l in cfg.get("machines_retirees") or [] if l.get("bl") and l.get("item_code")}
    return {"depuis": str(cfg.get("date_construction")) if cfg.get("date_construction") else None,
            "parts": parts, "machines": machines,
            "degression_depuis": str(cfg.get("date_degression_construction")) if cfg.get("date_degression_construction") else None,
            "prix_public": flt(cfg.get("construction_prix_public")) / 100.0, "retirees": retirees}


def tranches_du_bareme(nom: str) -> list[tuple]:
    """Les tranches [(de, à ou None, %)] d'un « Bareme Prime Annuelle » ; rien s'il n'existe plus."""
    try:
        bareme = frappe.get_cached_doc("Bareme Prime Annuelle", nom)
    except frappe.DoesNotExistError:
        return []
    return tranches_normalisees([(t.seuil, t.plafond, t.taux) for t in bareme.tranches or []])


def poser_defauts():
    """Valeurs de départ des nouveaux champs de « Config Prime », UNE fois chacune : un champ
    ajouté à un réglage unique naît vide, et on ne veut ni un taux à 0 %, ni réécrire ce que la
    direction a changé depuis. Un champ jamais enregistré n'a pas de ligne dans tabSingles : c'est
    le signe qu'il faut le poser. Les groupes (table) suivent la case cachée `defauts_poses`.
    Appelé après chaque migrate."""
    if not frappe.db.exists("DocType", "Config Prime"):
        return
    meta = frappe.get_meta("Config Prime")
    deja = set(frappe.db.sql_list("select field from `tabSingles` where doctype = 'Config Prime'"))
    for champ, valeur in (("date_nouvelles_regles", DATE_REGLES_DEFAUT), ("taux_nouveau_client", TAUX_NOUVEAU_DEFAUT),
                          ("part_traite", PART_TRAITE_DEFAUT), ("part_affecte", PART_AFFECTE_DEFAUT),
                          ("mode_paliers", MODE_TRANCHE), ("annee_comportements", ANNEE_COMPORTEMENTS_DEFAUT),
                          ("cible_interventions", CIBLE_INTERVENTIONS_DEFAUT),
                          ("heure_arrivee_magasin", HEURE_ARRIVEE_DEFAUT), ("tolerance_arrivee", TOLERANCE_ARRIVEE_DEFAUT),
                          ("date_pertes", DATE_PERTES_DEFAUT), ("perte_toleree", PERTE_TOLEREE_DEFAUT),
                          ("date_prime_au_paiement", DATE_AU_PAIEMENT_DEFAUT),
                          ("annuelle_seuil_bas", PAIEMENT_ANNUELLE_DEFAUT["seuil_bas"]),
                          ("annuelle_seuil_haut", PAIEMENT_ANNUELLE_DEFAUT["seuil_haut"]),
                          ("annuelle_mois_moyen", PAIEMENT_ANNUELLE_DEFAUT["mois_moyen"]),
                          ("annuelle_mois_haut", PAIEMENT_ANNUELLE_DEFAUT["mois_haut"]),
                          ("date_construction", DATE_CONSTRUCTION_DEFAUT),
                          ("date_degression_construction", DATE_DEGRESSION_DEFAUT),
                          ("construction_prix_public", PRIX_PUBLIC_SANS_COUT_DEFAUT),
                          ("date_techniciens", DATE_TECHNICIENS_DEFAUT), ("cadence_seuil", CADENCE_SEUIL_DEFAUT),
                          ("cadence_montant", CADENCE_MONTANT_DEFAUT), ("jours_retour", JOURS_RETOUR_DEFAUT),
                          ("avis_min_reponses", AVIS_MIN_DEFAUT)) + tuple(PSA.DEFAUTS.items()):
        if meta.has_field(champ) and champ not in deja:
            frappe.db.set_single_value("Config Prime", champ, valeur, update_modified=False)
    if meta.has_field("defauts_poses") and not cint(frappe.db.get_single_value("Config Prime", "defauts_poses")):
        cfg = frappe.get_doc("Config Prime")
        if not cfg.get("groupes_nouveau_client"):
            for groupe in GROUPES_PROS_DEFAUT:
                if frappe.db.exists("Customer Group", groupe):
                    cfg.append("groupes_nouveau_client", {"customer_group": groupe})
        cfg.defauts_poses = 1
        cfg.flags.ignore_permissions = True
        cfg.save()
    if meta.has_field("defauts_construction_poses") and not cint(frappe.db.get_single_value("Config Prime", "defauts_construction_poses")):
        # Les trois familles qu'il a citées ; les employés payés et leur pourcentage, c'est lui qui les saisit.
        cfg = frappe.get_doc("Config Prime")
        if not cfg.get("machines_construites"):
            for groupe, transformee in MACHINES_DEFAUT:
                if frappe.db.exists("Item Group", groupe):
                    cfg.append("machines_construites", {"item_group": groupe, "seulement_transformee": transformee,
                                                        "jours_100": DELAIS_DEFAUT[0], "jours_50": DELAIS_DEFAUT[1],
                                                        "jours_20": DELAIS_DEFAUT[2]})
        cfg.defauts_construction_poses = 1
        cfg.flags.ignore_permissions = True
        cfg.save()
    if meta.has_field("defauts_politique_poses") and not cint(frappe.db.get_single_value("Config Prime", "defauts_politique_poses")):
        # Politique de paiement : ses deux règles du 07/12/2026 ; les autres groupes, c'est lui qui les saisit.
        from customization_app.politique_paiement import REGLES_DEFAUT

        cfg = frappe.get_doc("Config Prime")
        if not cfg.get("politique_paiement"):
            for groupe, jours_dette, jours_echeance in REGLES_DEFAUT:
                if frappe.db.exists("Customer Group", groupe):
                    cfg.append("politique_paiement", {"customer_group": groupe, "jours_dette": jours_dette,
                                                      "jours_echeance": jours_echeance})
        cfg.defauts_politique_poses = 1
        cfg.flags.ignore_permissions = True
        cfg.save()
    if meta.has_field("defauts_techniciens_poses") and not cint(frappe.db.get_single_value("Config Prime", "defauts_techniciens_poses")):
        # La grille d'avis proposée le 08/12/2026 ; c'est lui qui la change.
        cfg = frappe.get_doc("Config Prime")
        if not cfg.get("coefficients_avis"):
            for seuil, coef in COEFFICIENTS_AVIS_DEFAUT:
                cfg.append("coefficients_avis", {"contents_min": seuil, "coefficient": coef})
        cfg.defauts_techniciens_poses = 1
        cfg.flags.ignore_permissions = True
        cfg.save()
    if meta.has_field("defauts_stock_poses") and not cint(frappe.db.get_single_value("Config Prime", "defauts_stock_poses")):
        # Sa décision du 08/12/2026 : les écarts de stock du véhicule entrent dans la prime ; il peut décocher ensuite.
        frappe.db.set_single_value("Config Prime", {"stock_dans_prime": 1, "defauts_stock_poses": 1})
    if meta.has_field("defauts_vente_technicien_poses") \
            and not cint(frappe.db.get_single_value("Config Prime", "defauts_vente_technicien_poses")):
        # Ses décisions du 08/12/2026 : ventes du technicien à 3,5 % ; cadence 2 DT le 1er client au-delà, puis 1 DT.
        frappe.db.set_single_value("Config Prime", {"taux_vente_technicien": TAUX_VENTE_TECHNICIEN_DEFAUT,
                                                    "cadence_montant": CADENCE_PREMIER_DEFAUT,
                                                    "cadence_montant_suivant": CADENCE_SUIVANT_DEFAUT,
                                                    "defauts_vente_technicien_poses": 1})
    frappe.clear_cache(doctype="Config Prime")


def _mode_de(config: dict, employee: str) -> str:
    """Le mode réglé ; absent de la liste : « Ventes » (règle d'origine), sauf s'il est payé sur la
    construction de machines — alors cette prime seule."""
    if employee not in config["modes"] and employee in _parts_construction(config):
        return MODE_CONSTRUCTION
    return config["modes"].get(employee, MODE_VENTES)


def _parts_construction(config: dict) -> dict:
    return (config.get("construction") or {}).get("parts") or {}


def voit_tout(user: str | None = None) -> bool:
    """Vue globale : la direction (rôles ROLES) et elle seule."""
    user = user or frappe.session.user
    return user == "Administrator" or bool(set(frappe.get_roles(user)).intersection(ROLES))


def a_une_prime(employee: str | None, modes: dict, construction: dict | None = None) -> bool:
    """PURE. L'employé voit sa prime s'il est LISTÉ dans Config Prime avec un mode qui compte, ou
    s'il est payé sur la construction de machines (`construction` : {employé: …}) sans être exclu."""
    if not employee:
        return False
    if modes.get(employee, MODE_EXCLU) in (MODE_VENTES, MODE_MO, MODE_LES_DEUX, MODE_TECHNICIEN, MODE_STOCK_ACHATS):
        return True
    return employee in (construction or {}) and modes.get(employee) != MODE_EXCLU


def employe_avec_prime(user: str | None = None, config: dict | None = None) -> str | None:
    """Fiche Employé active du compte, si elle a une prime à voir ; sinon None."""
    employee = frappe.db.get_value("Employee", {"user_id": user or frappe.session.user, "status": "Active"}, "name")
    config = config or _config()
    return employee if a_une_prime(employee, config["modes"], _parts_construction(config)) else None


def _verifier_acces():
    """Tout ce qui écrit, et la vue de tous : la direction."""
    if not voit_tout():
        frappe.throw(_("Accès non autorisé"), frappe.PermissionError)


def _employe_autorise(employee: str | None = None) -> str | None:
    """Direction : l'employé demandé (ou aucun = tous). Sinon : SA fiche, quoi qu'il demande."""
    if voit_tout():
        return employee or None
    moi = employe_avec_prime()
    if not moi:
        frappe.throw(_("Accès non autorisé"), frappe.PermissionError)
    return moi


@frappe.whitelist()
def acces():
    """Pour l'écran : {"global": la vue de tous, "employee": la fiche dont on voit la prime}."""
    if voit_tout():
        return {"global": True, "employee": None}
    return {"global": False, "employee": employe_avec_prime()}


def _employes_vendeurs(annee: int, config: dict | None = None) -> list[dict]:
    """Employés actifs concernés : ceux qui ont une fiche Sales Person, ou qui ont
    créé au moins une commande dans l'année, ou qui ont déjà une prime versée, ou
    qui figurent dans Config Prime (mode par employé, ou payés sur la construction de
    machines) — moins ceux qui y sont « Exclu »."""
    config = config or _config()
    rows = frappe.db.sql("""
        SELECT e.name, e.employee_name, e.user_id
        FROM `tabEmployee` e
        WHERE e.status = 'Active'
          AND (
            EXISTS (SELECT 1 FROM `tabSales Person` sp WHERE sp.employee = e.name OR sp.name = e.employee_name)
            OR (e.user_id IS NOT NULL AND EXISTS (
                SELECT 1 FROM `tabSales Order` so
                WHERE so.owner = e.user_id AND so.docstatus = 1
                  AND so.transaction_date BETWEEN %(d)s AND %(f)s))
            OR EXISTS (SELECT 1 FROM `tabPrime Versee` pv WHERE pv.employee = e.name AND pv.annee = %(annee)s)
            OR e.name IN %(config)s
          )
        ORDER BY e.employee_name
    """, {"d": f"{annee}-01-01", "f": f"{annee}-12-31", "annee": annee,
          "config": tuple(set(config["modes"]) | set(_parts_construction(config))) or ("",)}, as_dict=True)
    return [r for r in rows if _mode_de(config, r.name) != MODE_EXCLU]


def _clients_de(employee_name: str) -> tuple:
    clients = frappe.db.sql_list("""
        SELECT DISTINCT c.name FROM `tabCustomer` c
        JOIN `tabSales Team` st ON st.parent = c.name AND st.parenttype = 'Customer'
        WHERE st.sales_person = %s
    """, (employee_name,))
    return tuple(clients) or ("",)


def _commandes_livrees(user_id: str, clients: tuple, debut: str, fin: str, depuis: str | None = None,
                       noms: tuple | None = None) -> list[dict]:
    """Commandes de l'employé livrées dans la période, avec la date de PREMIÈRE
    livraison (BL validé) qui décide du trimestre. Même périmètre que le Script
    Report : owner OU client de l'équipe de vente, BL daté dans la période.

    `depuis` (date des nouvelles règles) : à partir de ce jour un BL de RETOUR n'est plus lu
    comme une livraison, et une commande qui a un retour reste comptée même si le retour l'a
    fermée — c'est la ligne de retour (`_retours`) qui retire la prime, au trimestre du retour.
    Avant ce jour, et sans `depuis`, la requête est celle d'origine, au BL près.
    `noms` : seulement ces commandes (pour retrouver une commande d'une autre période)."""
    return frappe.db.sql("""
        SELECT so.name, so.owner, so.customer, so.customer_name, so.transaction_date,
               so.delivery_date, so.grand_total, MIN(dn.posting_date) AS date_livraison
        FROM `tabSales Order` so
        LEFT JOIN `tabDelivery Note Item` dni ON dni.against_sales_order = so.name
        LEFT JOIN `tabDelivery Note` dn ON dn.name = dni.parent
             AND dn.docstatus = 1 AND dn.status != 'Closed'
             AND (dn.is_return = 0 OR %(depuis)s IS NULL OR dn.posting_date < %(depuis)s)
        WHERE so.docstatus = 1
          AND (so.owner = %(user)s OR so.customer IN %(clients)s)
          AND (so.delivery_status = 'Fully Delivered'
               OR (dn.name IS NOT NULL AND dn.custom_reconciliation_stock IS NOT NULL)
               OR (%(depuis)s IS NOT NULL AND EXISTS (
                    SELECT 1 FROM `tabDelivery Note Item` ri
                    JOIN `tabDelivery Note` r ON r.name = ri.parent
                    WHERE ri.against_sales_order = so.name AND r.docstatus = 1 AND r.is_return = 1
                      AND r.posting_date >= %(depuis)s)))
          AND dn.posting_date BETWEEN %(debut)s AND %(fin)s
          {filtre}
        GROUP BY so.name
    """.format(filtre="AND so.name IN %(noms)s" if noms else ""),
        {"user": user_id or "", "clients": clients, "debut": debut, "fin": fin, "depuis": depuis or None,
         "noms": tuple(noms or ())}, as_dict=True)


def _retours(user_id: str, clients: tuple, debut: str, fin: str, depuis: str) -> list[dict]:
    """BL de retour validés de la période (et des nouvelles règles), par retour et par commande de
    l'employé, avec leur HT éligible (négatif) et la première livraison de la commande."""
    return frappe.db.sql("""
        SELECT x.retour, x.date_retour, so.name AS commande, so.owner, so.customer, so.customer_name, so.transaction_date,
               SUM(x.ttc) AS ttc, SUM(x.ht) AS ht, SUM(x.ttc_e) AS ttc_e, SUM(x.ht_e) AS ht_e,
               (SELECT MIN(d.posting_date) FROM `tabDelivery Note Item` di
                  JOIN `tabDelivery Note` d ON d.name = di.parent
                 WHERE di.against_sales_order = so.name AND d.docstatus = 1 AND d.is_return = 0) AS date_livraison
        FROM (
            SELECT r.name AS retour, r.posting_date AS date_retour, ri.amount AS ttc, ri.net_amount AS ht,
                   IF(ri.item_group IN %(grp)s OR ri.item_code IN %(codes)s, 0, ri.amount) AS ttc_e,
                   IF(ri.item_group IN %(grp)s OR ri.item_code IN %(codes)s, 0, ri.net_amount) AS ht_e,
                   COALESCE(NULLIF(ri.against_sales_order, ''),
                            (SELECT MAX(oi.against_sales_order) FROM `tabDelivery Note Item` oi
                              WHERE oi.parent = r.return_against)) AS commande
            FROM `tabDelivery Note` r
            JOIN `tabDelivery Note Item` ri ON ri.parent = r.name
            WHERE r.docstatus = 1 AND r.is_return = 1
              AND r.posting_date BETWEEN %(debut)s AND %(fin)s AND r.posting_date >= %(depuis)s
        ) x
        JOIN `tabSales Order` so ON so.name = x.commande AND so.docstatus = 1
        WHERE so.owner = %(user)s OR so.customer IN %(clients)s
        GROUP BY x.retour, so.name
    """, {"user": user_id or "", "clients": clients, "debut": debut, "fin": fin, "depuis": depuis,
          "grp": GROUPES_NON_ELIGIBLES, "codes": CODES_NON_ELIGIBLES}, as_dict=True)


def _pertes(debut: str, fin: str, depuis: str) -> list[dict]:
    """Les pertes de non paiement passées dans la période (et à partir de `depuis`), ramenées aux
    commandes : une ligne par écriture et par commande. Deux façons de passer une perte : un
    paiement reçu dans le compte « Perte de non paiement » (mode « Perte de paiement »), ou une
    écriture de journal qui débite ce compte et crédite le client. La pièce vise une commande, ou
    une facture — la perte se répartit alors entre les commandes de la facture, au prorata."""
    comptes = tuple(frappe.get_all("Account", filters={"account_name": COMPTE_PERTE}, pluck="name"))
    if not comptes:
        return []
    args = {"comptes": comptes, "debut": max(str(debut), str(depuis)), "fin": fin}
    rows = frappe.db.sql("""
        SELECT pe.posting_date AS jour, pe.name AS piece, 'Payment Entry' AS piece_type,
               r.reference_doctype AS dt, r.reference_name AS dn, r.allocated_amount AS montant
        FROM `tabPayment Entry` pe
        JOIN `tabPayment Entry Reference` r ON r.parent = pe.name
        WHERE pe.docstatus = 1 AND pe.payment_type = 'Receive' AND pe.paid_to IN %(comptes)s
          AND r.reference_doctype IN ('Sales Order', 'Sales Invoice')
          AND pe.posting_date BETWEEN %(debut)s AND %(fin)s
        UNION ALL
        SELECT je.posting_date, je.name, 'Journal Entry', b.reference_type, b.reference_name, b.credit
        FROM `tabJournal Entry` je
        JOIN `tabJournal Entry Account` b ON b.parent = je.name
        WHERE je.docstatus = 1 AND b.party_type = 'Customer' AND b.credit > 0
          AND b.reference_type IN ('Sales Order', 'Sales Invoice')
          AND je.posting_date BETWEEN %(debut)s AND %(fin)s
          AND EXISTS (SELECT 1 FROM `tabJournal Entry Account` a
                      WHERE a.parent = je.name AND a.account IN %(comptes)s AND a.debit > 0)
    """, args, as_dict=True)
    factures = tuple({r.dn for r in rows if r.dt == "Sales Invoice"})
    par_facture = defaultdict(dict)
    if factures:
        for f in frappe.db.sql("""
            SELECT parent, sales_order, SUM(ABS(amount)) AS montant FROM `tabSales Invoice Item`
            WHERE parent IN %s AND IFNULL(sales_order, '') != '' GROUP BY parent, sales_order""", (factures,), as_dict=True):
            par_facture[f.parent][f.sales_order] = flt(f.montant)
    out = []
    for r in rows:
        if r.dt == "Sales Order":
            parts = {r.dn: 1.0}
        else:
            cdes = par_facture.get(r.dn) or {}
            total = sum(cdes.values())
            parts = {c: (v / total if total else 1.0 / len(cdes)) for c, v in cdes.items()}
        for commande, part in parts.items():
            out.append({"commande": commande, "jour": str(r.jour), "montant": flt(r.montant) * part,
                        "piece": r.piece, "piece_type": r.piece_type})
    return out


def _dettes_ouvertes() -> dict[str, dict]:
    """Ce que chaque commande doit ENCORE aujourd'hui, avec la règle de « Relance paiements » : les
    pièces de paiement posées sur les comptes Dettes / Chèques sans provision / Traites sans
    provision, règlements et pertes de non paiement déduits. Une dette rattachée à la facture du
    mois revient à sa commande d'origine (`commande_d_une_dette`). Lu une fois par requête."""
    if "_prime_dettes" in frappe.flags:
        return frappe.flags["_prime_dettes"]
    from customization_app.api import RELANCE_ACCOUNTS, _pertes_de_non_paiement, _relance_account_list

    rows = frappe.db.sql("""
        SELECT COALESCE(origine.name, pe.name) AS piece, gle.account AS compte,
               SUM(gle.debit - gle.credit) AS restant
        FROM `tabGL Entry` gle
        INNER JOIN `tabPayment Entry` pe ON pe.name = gle.voucher_no
        LEFT JOIN `tabPayment Entry` origine
            ON pe.payment_type = 'Internal Transfer'
           AND pe.paid_from = 'Chèques sans provision - A&S'
           AND (origine.name = pe.custom_impaye_origine
                OR (pe.paid_to = 'Espèces - A&S' AND origine.name = pe.reference_no))
           AND origine.docstatus = 1
        WHERE gle.voucher_type = 'Payment Entry' AND gle.is_cancelled = 0
          AND gle.account IN %(comptes)s
          AND COALESCE(origine.party_type, pe.party_type) = 'Customer'
          AND COALESCE(origine.party, pe.party) IS NOT NULL
        GROUP BY COALESCE(origine.name, pe.name), gle.account
    """, {"comptes": _relance_account_list()}, as_dict=True)
    restants, natures = defaultdict(float), {}
    for r in rows:
        restants[r.piece] += flt(r.restant)
        natures.setdefault(r.piece, (RELANCE_ACCOUNTS.get(r.compte) or {}).get("label") or r.compte)
    for p in _pertes_de_non_paiement():
        if p.name in restants:
            restants[p.name] -= flt(p.restant)
    ouvertes = tuple(piece for piece, restant in restants.items() if restant > 0.009)
    if not ouvertes:
        frappe.flags["_prime_dettes"] = {}
        return {}
    source = "pe.custom_source_sales_order" if frappe.db.has_column("Payment Entry", "custom_source_sales_order") else "NULL"
    refs = frappe.db.sql(f"""
        SELECT pe.name AS piece, pe.posting_date AS jour, {source} AS source, pe.remarks AS remarque,
               r.reference_doctype AS dt, r.reference_name AS dn, r.allocated_amount AS montant
        FROM `tabPayment Entry` pe
        JOIN `tabPayment Entry Reference` r ON r.parent = pe.name
        WHERE pe.name IN %(pieces)s AND r.reference_doctype IN ('Sales Order', 'Sales Invoice')
    """, {"pieces": ouvertes}, as_dict=True)
    factures = tuple({r.dn for r in refs if r.dt == "Sales Invoice"})
    commandes_facture = defaultdict(list)
    if factures:
        for f in frappe.db.sql("""
            SELECT DISTINCT parent, sales_order FROM `tabSales Invoice Item`
            WHERE parent IN %s AND IFNULL(sales_order, '') != ''""", (factures,), as_dict=True):
            commandes_facture[f.parent].append(f.sales_order)
    pieces = {}
    for r in refs:
        commande = r.dn if r.dt == "Sales Order" else commande_d_une_dette(r.source, r.remarque, commandes_facture.get(r.dn))
        e = pieces.setdefault(r.piece, {"piece": r.piece, "jour": str(r.jour), "nature": natures.get(r.piece),
                                        "restant": restants[r.piece], "parts": []})
        # Une part sans commande reconnue reste dans la pièce : elle ne grossit pas la dette des autres.
        e["parts"].append((commande, flt(r.montant)))
    for e in pieces.values():
        total = sum(m for _c, m in e["parts"])
        connu = sum(m for c, m in e["parts"] if c)
        e["restant"] = e["restant"] * (connu / total) if total else 0.0
    frappe.flags["_prime_dettes"] = dettes_par_commande(list(pieces.values()))
    return frappe.flags["_prime_dettes"]


def _livraisons_des_pros(clients, groupes) -> dict[str, list]:
    """{client pro: dates de toutes ses livraisons} pour ceux de `clients` dont le groupe compte."""
    clients = [c for c in set(clients) if c]
    if not clients or not groupes:
        return {}
    pros = frappe.get_all("Customer", filters={"name": ["in", clients], "customer_group": ["in", list(groupes)]},
                          pluck="name")
    dates = {c: [] for c in pros}
    if pros:
        for client, jour in frappe.db.sql("""
            SELECT customer, posting_date FROM `tabDelivery Note`
            WHERE docstatus = 1 AND is_return = 0 AND customer IN %s
            GROUP BY customer, posting_date""", (tuple(pros),)):
            dates[client].append(getdate(jour))
    return dates


def _equipes_des_clients(clients) -> dict[str, list[str]]:
    """{client: vendeurs de l'équipe de vente de sa fiche} — à qui le client est affecté."""
    clients = [c for c in set(clients) if c]
    equipes = defaultdict(list)
    if clients:
        for r in frappe.db.sql("""
            SELECT parent, sales_person FROM `tabSales Team`
            WHERE parenttype = 'Customer' AND parent IN %s
        """, (tuple(clients),), as_dict=True):
            equipes[r.parent].append(r.sales_person)
    return equipes


def _vendeurs_par_compte(config: dict) -> dict[str, str]:
    """{compte: nom de l'employé} pour ceux qui ont une prime de VENTE (listés dans Config Prime,
    mode Ventes ou Ventes + Main d'œuvre) : eux seuls déclenchent le partage quand ils traitent."""
    vendeurs = [e for e, mode in (config.get("modes") or {}).items() if compte_ventes(mode)]
    if not vendeurs:
        return {}
    rows = frappe.get_all("Employee", filters={"name": ["in", vendeurs], "user_id": ["is", "set"]},
                          fields=["user_id", "employee_name"])
    return {r.user_id: r.employee_name for r in rows}


def _equipes_de_vente(noms: list[str]) -> dict[str, list[str]]:
    equipes = defaultdict(list)
    if not noms:
        return equipes
    for r in frappe.db.sql("""
        SELECT parent, sales_person FROM `tabSales Team`
        WHERE parenttype = 'Sales Order' AND parent IN %s
    """, (tuple(noms),), as_dict=True):
        equipes[r.parent].append(r.sales_person)
    return equipes


def _montants(noms: list[str]) -> dict[str, dict]:
    """TTC / HT totaux et éligibles par commande, en une requête."""
    if not noms:
        return {}
    rows = frappe.db.sql("""
        SELECT parent,
               SUM(amount) AS ttc, SUM(net_amount) AS ht,
               SUM(IF(item_group IN %(grp)s OR item_code IN %(codes)s, 0, amount)) AS ttc_e,
               SUM(IF(item_group IN %(grp)s OR item_code IN %(codes)s, 0, net_amount)) AS ht_e
        FROM `tabSales Order Item`
        WHERE parent IN %(noms)s
        GROUP BY parent
    """, {"grp": GROUPES_NON_ELIGIBLES, "codes": CODES_NON_ELIGIBLES, "noms": tuple(noms)}, as_dict=True)
    return {r.parent: r for r in rows}


def _commandes_er(noms: list[str]) -> set[str]:
    if not noms:
        return set()
    return set(frappe.db.sql_list("""
        SELECT DISTINCT commande_client FROM `tabTache de travail`
        WHERE status = 'Completed' AND custom_type_dintervention IN %s
          AND commande_client IN %s
    """, (TYPES_ER, tuple(noms))))


def _coefficients(annee: int) -> dict[tuple[str, str], dict]:
    """{(employé, trimestre): {coefficient, remarque, name}} pour l'année."""
    out = {}
    for r in frappe.get_all("Prime Coefficient", filters={"annee": annee},
                            fields=["name", "employee", "trimestre", "coefficient", "remarque", "appreciation"]):
        out[(r.employee, r.trimestre)] = {"name": r.name, "coefficient": flt(r.coefficient), "remarque": r.remarque,
                                          "appreciation": (r.appreciation or "").strip()}
    return out


def _versements(annee: int, employee: str | None = None) -> list[dict]:
    filtres = {"annee": annee}
    if employee:
        filtres["employee"] = employee
    return frappe.get_all(
        "Prime Versee", filters=filtres,
        fields=["name", "employee", "employee_name", "trimestre", "date_versement",
                "montant", "journal_entry", "remarque", "ecriture_soldee"],
        order_by="date_versement asc, creation asc")


def _au_fil_des_paiements(ligne: dict, quand: dict, annee: int) -> list[dict]:
    """PURE. Applique `prime_au_paiement` à la ligne d'une vente (modifiée sur place) ; rend les lignes en plus.

    La ligne reste au trimestre de sa livraison avec la part payée dans ce trimestre ; sans rien de payé ce
    trimestre-là, elle va au premier trimestre de `annee` où un paiement arrive (`payee_le`). Chaque autre trimestre
    de `annee` où un paiement arrive a sa ligne « paiement reçu » (`complement`). Ce qui reste dû ou se paie une autre
    année est gardé dans `attente` (sa part, sa prime, son HT), sur la ligne d'une vente de `annee`. Une vente d'une
    année d'avant (`trimestre` None) ne garde ici que ses paiements de `annee` (`reportee_de`)."""
    prime, ht_e = flt(ligne["prime"]), flt(ligne["ht_e"])
    livraison = ligne["trimestre"]
    vente_de_l_annee = livraison is not None
    ici = [p for p in quand["parts"] if isinstance(p["cle"], str)]
    principale = next((p for p in ici if p["cle"] == livraison), None) or (ici[0] if ici else None)
    compte_prime = compte_ht = 0.0
    if principale:
        ligne["prime"], ligne["ht_e"] = flt(prime * principale["part"], PRECISION), flt(ht_e * principale["part"], PRECISION)
        if principale["cle"] != livraison:
            ligne.update(trimestre=principale["cle"], payee_le=principale["payee_le"])
            if not vente_de_l_annee:
                ligne["reportee_de"] = getdate(ligne["date_livraison"]).year
        if principale["part"] < 0.9995:
            ligne["part_payee"] = {"part": principale["part"], "montant": principale["montant"], "payee_le": principale["payee_le"]}
        compte_prime, compte_ht = ligne["prime"], ligne["ht_e"]
    else:
        ligne["prime"], ligne["ht_e"] = 0.0, 0.0
    autres = []
    for p in ici:
        if p is principale:
            continue
        l = dict(ligne, trimestre=p["cle"], date_vente=ligne["date_livraison"], date_livraison=p["payee_le"],
                 ttc=0.0, ttc_e=0.0, ht=0.0, ht_e=flt(ht_e * p["part"], PRECISION), prime=flt(prime * p["part"], PRECISION),
                 complement={"payee_le": p["payee_le"], "montant": p["montant"], "part": p["part"]}, payee_le=p["payee_le"],
                 dette=None, paiement=None)
        for cle in ("part_payee", "attente"):
            l.pop(cle, None)
        if not vente_de_l_annee:
            l["reportee_de"] = getdate(ligne["date_livraison"]).year
        compte_prime += l["prime"]
        compte_ht += l["ht_e"]
        autres.append(l)
    ailleurs = [p for p in quand["parts"] if not isinstance(p["cle"], str) and p["cle"] > annee]
    part_attente = flt(quand["attente"]) + sum(p["part"] for p in ailleurs)
    if vente_de_l_annee and part_attente > 0.0005:
        ligne["attente"] = {"etat": "attente" if flt(quand["attente"]) > 0.0005 else "reportee",
                            "du": quand["du"], "prevue_le": quand.get("prevue_le"), "part": part_attente,
                            "prime": flt(prime - compte_prime, PRECISION), "ht_e": flt(ht_e - compte_ht, PRECISION)}
        if ailleurs:
            ligne["attente"].update(annee=ailleurs[-1]["cle"], payee_le=ailleurs[-1]["payee_le"])
    return autres


def _lignes_employe(emp: dict, annee: int, debut: str, fin: str, taux: float = COMMISSION,
                    config: dict | None = None) -> list[dict]:
    """Les commandes livrées de l'employé et leur prime. Avec `config` et une date de nouvelles
    règles : taux « nouveau client pro », lignes de retour (négatives) et partage avec le vendeur
    du client à partir de cette date. Sans `config` : le calcul d'origine, un seul taux."""
    depuis = (config or {}).get("depuis")
    clients = _clients_de(emp.employee_name)
    commandes = _commandes_livrees(emp.user_id, clients, debut, fin, depuis)
    retours = _retours(emp.user_id, clients, debut, fin, depuis) if depuis else []
    # Ventes non payées : les commandes dont une perte de non paiement a été passée dans la période.
    regle_pertes = (config or {}).get("pertes") or {}
    perdues = pertes_par_commande(_pertes(debut, fin, regle_pertes["depuis"]), regle_pertes.get("tolerance")) \
        if regle_pertes.get("depuis") and str(regle_pertes["depuis"]) <= str(fin) else {}
    # … y compris celles livrées avant la période (vente de l'an dernier, perte passée cette année).
    anciennes = [c for c in _commandes_livrees(emp.user_id, clients, "2000-01-01", fin, depuis,
                                               noms=tuple(set(perdues) - {c.name for c in commandes}))] \
        if set(perdues) - {c.name for c in commandes} else []
    # Prime comptée AU PAIEMENT, pour les ventes livrées à partir de `au_paiement` : chaque paiement compte sa part au
    # trimestre où il est reçu ; ce qui reste dû vaut zéro ; reçu une autre année = compté cette année-là (et donc, ici,
    # la part des ventes des années d'avant payée dans la période).
    au_paiement = (config or {}).get("au_paiement")
    tolerance_dette = regle_pertes.get("tolerance", PERTE_TOLEREE_DEFAUT)
    dettes = _dettes_ouvertes()
    au_fil, reportees = {}, []
    if au_paiement and str(au_paiement) <= str(fin):
        from customization_app import politique_paiement as PP

        d_avant = _commandes_livrees(emp.user_id, clients, au_paiement, str(frappe.utils.add_days(debut, -1)), depuis) \
            if str(au_paiement) < str(debut) else []
        suivies = [c for c in list(commandes) + d_avant if c.date_livraison and str(c.date_livraison) >= str(au_paiement)
                   and c.name not in perdues]
        reglements = PP.reglements_par_commande(
            tuple({c.name for c in suivies}), tuple({c.customer for c in suivies}),
            frappe.utils.add_days(min(getdate(c.date_livraison) for c in suivies), -PP.AVANCE_JOURS)) if suivies else {}
        for c in suivies:
            r = prime_au_paiement(c.date_livraison, c.grand_total, reglements.get(c.name), dettes.get(c.name), annee,
                                  tolerance_dette)
            if r:
                au_fil[c.name] = r
        reportees = [c for c in d_avant if any(isinstance(p["cle"], str) for p in (au_fil.get(c.name) or {}).get("parts", []))]
    noms = list({c.name for c in commandes} | {r.commande for r in retours} | {c.name for c in anciennes} | {c.name for c in reportees})
    equipes = _equipes_de_vente(noms)
    montants = _montants([c.name for c in commandes] + [c.name for c in anciennes] + [c.name for c in reportees])
    er = _commandes_er(noms)
    tous_clients = ([c.customer for c in commandes] + [r.customer for r in retours] + [c.customer for c in anciennes]
                    + [c.customer for c in reportees])
    pros = _livraisons_des_pros(tous_clients, config["groupes_nouveau"]) if depuis else {}
    partage = bool(depuis) and bool(flt(config.get("part_traite")) or flt(config.get("part_affecte")))
    equipes_clients = _equipes_des_clients(tous_clients) if partage else {}
    vendeurs = _vendeurs_par_compte(config) if partage else {}

    def part_de(commande, createur, client, jour_livraison):
        """(part du taux, rôle, avec qui) — part None : la commande ne compte pas pour lui."""
        equipe_cde = equipes.get(commande, [])
        if not partage or not jour_livraison or not regles_actives(jour_livraison, depuis):
            return (1.0, None, None) if appartient(equipe_cde, emp.employee_name) else (None, None, None)
        # À qui le client est affecté POUR CETTE COMMANDE : l'équipe de vente recopiée sur la commande ;
        # à défaut (commande sans équipe), celle de la fiche client.
        affectes = equipe_cde or equipes_clients.get(client, [])
        return part_de_prime(emp.employee_name, createur == emp.user_id, affectes, vendeurs.get(createur),
                             config["part_traite"], config["part_affecte"])

    def taux_de(client, jour_livraison):
        """(taux, jour où le client est devenu nouveau ou None) pour une commande livrée ce jour-là."""
        if not depuis or not jour_livraison or not regles_actives(jour_livraison, depuis) or client not in pros:
            return taux, None
        depart = depart_premiere_annee(pros[client], jour_livraison)
        return (config["taux_nouveau"], depart) if depart else (taux, None)

    lignes = []
    for c in list(commandes) + reportees:
        part, role, avec = part_de(c.name, c.owner, c.customer, c.date_livraison)
        if part is None:
            continue
        m = montants.get(c.name) or {}
        ht_e = flt(m.get("ht_e"))
        date_liv = c.date_livraison or c.delivery_date or c.transaction_date
        taux_ligne, nouveau = taux_de(c.customer, c.date_livraison)
        taux_ligne = taux_ligne * part
        lignes.append({
            "commande": c.name,
            "date_commande": str(c.transaction_date),
            "date_livraison": str(date_liv),
            "trimestre": trimestre_de(date_liv) if getdate(date_liv).year == annee else None,
            "client": c.customer,
            "client_nom": c.customer_name,
            "ttc": flt(m.get("ttc"), PRECISION),
            "ttc_e": flt(m.get("ttc_e"), PRECISION),
            "ht": flt(m.get("ht"), PRECISION),
            "ht_e": flt(ht_e, PRECISION),
            "prime": prime_de(ht_e, taux_ligne),
            "taux": taux_ligne,
            "part": part,
            "partage": {"role": role, "avec": avec} if role else None,
            "nouveau_depuis": str(nouveau) if nouveau else None,
            "type": "E/R" if c.name in er else "",
            "perte": perdues.get(c.name),
            # Encore en dette aujourd'hui : SIGNALÉE (ligne jaune), la prime reste comptée.
            "dette": None if perdues.get(c.name) else dettes.get(c.name),
        })
        if c.name in au_fil:
            lignes.extend(_au_fil_des_paiements(lignes[-1], au_fil[c.name], annee))
    for r in retours:
        part, role, avec = part_de(r.commande, r.owner, r.customer, r.date_livraison)
        if part is None or not flt(r.ht_e):
            continue
        # Le retour reprend la prime au taux que la commande avait gagné (nouveau client, partage).
        taux_ligne, nouveau = taux_de(r.customer, r.date_livraison)
        taux_ligne = taux_ligne * part
        lignes.append({
            "commande": r.commande,
            "retour": r.retour,
            "date_commande": str(r.transaction_date),
            "date_livraison": str(r.date_retour),
            "trimestre": trimestre_de(r.date_retour) if getdate(r.date_retour).year == annee else None,
            "client": r.customer,
            "client_nom": r.customer_name,
            "ttc": flt(r.ttc, PRECISION),
            "ttc_e": flt(r.ttc_e, PRECISION),
            "ht": flt(r.ht, PRECISION),
            "ht_e": flt(r.ht_e, PRECISION),
            "prime": prime_de(r.ht_e, taux_ligne),
            "taux": taux_ligne,
            "part": part,
            "partage": {"role": role, "avec": avec} if role else None,
            "nouveau_depuis": str(nouveau) if nouveau else None,
            "type": "Retour",
        })
    if perdues:
        # Ce que les retours ont déjà repris de ces commandes (toutes périodes) : la perte ne retire que le reste.
        repris = defaultdict(float)
        if depuis:
            for r in _retours(emp.user_id, clients, "2000-01-01", fin, depuis):
                repris[r.commande] += flt(r.ht_e)
        for c in list(commandes) + anciennes:
            perte = perdues.get(c.name)
            if not perte:
                continue
            part, role, avec = part_de(c.name, c.owner, c.customer, c.date_livraison)
            m = montants.get(c.name) or {}
            ht_e = flt(m.get("ht_e"))
            reste_ht_e = max(ht_e + repris.get(c.name, 0.0), 0.0)
            if part is None or not reste_ht_e or not ht_e:
                continue
            ratio = reste_ht_e / ht_e
            # La perte reprend la prime au taux que la commande avait gagné (nouveau client, partage).
            taux_ligne, nouveau = taux_de(c.customer, c.date_livraison)
            taux_ligne = taux_ligne * part
            lignes.append({
                "commande": c.name,
                "retour": perte["piece"],
                "perte": perte,
                "date_commande": str(c.transaction_date),
                "date_livraison": perte["jour"],
                "date_vente": str(c.date_livraison or c.delivery_date or c.transaction_date),
                "trimestre": trimestre_de(perte["jour"]) if getdate(perte["jour"]).year == annee else None,
                "client": c.customer,
                "client_nom": c.customer_name,
                "ttc": flt(-flt(m.get("ttc")) * ratio, PRECISION),
                "ttc_e": flt(-flt(m.get("ttc_e")) * ratio, PRECISION),
                "ht": flt(-flt(m.get("ht")) * ratio, PRECISION),
                "ht_e": flt(-reste_ht_e, PRECISION),
                "prime": prime_de(-reste_ht_e, taux_ligne),
                "taux": taux_ligne,
                "part": part,
                "partage": {"role": role, "avec": avec} if role else None,
                "nouveau_depuis": str(nouveau) if nouveau else None,
                "type": "Perte",
            })
    # Un retour sur une vente dont une part de la prime attend le paiement ne reprend que sur la part comptée.
    en_attente = {l["commande"]: l["attente"] for l in lignes if l.get("attente") and not l.get("retour")}
    for l in lignes:
        if l.get("retour") and l.get("type") != "Perte" and l["commande"] in en_attente:
            att = en_attente[l["commande"]]
            f = min(max(flt(att.get("part", 1.0)), 0.0), 1.0)
            prime, ht_e = flt(l["prime"] * (1 - f), PRECISION), flt(l["ht_e"] * (1 - f), PRECISION)
            l["attente"] = dict(att, prime=flt(l["prime"] - prime, PRECISION), ht_e=flt(l["ht_e"] - ht_e, PRECISION))
            l["prime"], l["ht_e"] = prime, ht_e
    # Politique de paiement (par groupe de clients) : le verdict de chaque vente. MONTRÉ, la prime ne change pas.
    from customization_app import politique_paiement as PP

    ventes = [l for l in lignes if not l.get("retour") and not l.get("complement")]
    verdicts = PP.situations([{"commande": l["commande"], "client": l["client"], "livree_le": l["date_livraison"]}
                              for l in ventes if not l.get("perte")])
    for l in ventes:
        l["paiement"] = verdicts.get(l["commande"])
    lignes.sort(key=lambda l: (l["date_livraison"], l["commande"], 1 if l.get("retour") else 0))
    return lignes


def base_annuelle(lignes: list[dict]) -> float:
    """PURE. Ventes HT de l'année comptées pour l'employé : une vente partagée avec un autre
    vendeur compte pour sa part de la commande (75 % / 25 %), pas deux fois en entier."""
    return flt(sum(flt(l["ht_e"]) * flt(l.get("part", 1.0)) for l in lignes if l["trimestre"]), PRECISION)


def _annuelle(employee: str, annee: int, lignes: list[dict], config: dict) -> dict | None:
    """Prime annuelle par tranches de l'employé pour l'année, ou None s'il n'en a pas (aucune
    tranche, ou année d'avant son premier barème). Base : HT éligible de l'année — les ventes
    comptées pour sa prime, donc rien pour un employé qui n'est pas payé sur les ventes."""
    tranches = paliers_de_l_annee((config.get("paliers") or {}).get(employee) or {}, annee)
    if not tranches:
        return None
    total = base_annuelle(lignes)
    base = None
    if (config.get("modes") or {}).get(employee) == MODE_STOCK_ACHATS:
        # Sa décision du 08/12/2026 : la prime annuelle du responsable du stock se lit sur le mouvement qu'il gère.
        mouvement = PSA.mouvement_gere(f"{annee}-01-01", f"{annee}-12-31", config.get("stock_achats"))
        total = mouvement["total"]
        cotes = [n for n, k in (("Hall", "hall"), ("Aramex", "aramex")) if mouvement["regles"][k]]
        base = {"libelle": f"mouvement géré ({' + '.join(cotes) or 'rien'})", "hall": mouvement["hall"],
                "aramex": mouvement["aramex"], "note": "ventes HT sorties du Hall et commandes Aramex, retours en moins"}
    mode = config.get("mode_paliers") or MODE_TRANCHE
    suivante = prochaine_tranche(total, tranches)
    montant = prime_annuelle(total, tranches, mode)
    regle = config.get("paiement_annuelle") or PAIEMENT_ANNUELLE_DEFAUT
    return {
        # Payée à part des trimestres, à partir de janvier de l'année suivante.
        "annee": annee, "mois": mois_de_paiement(montant, regle), "echeancier": echeancier_annuelle(montant, annee, regle),
        "regle_paiement": dict(regle),
        "bareme": bareme_de(config, employee, annee),
        "total_ht": total,
        "base": base,
        "mode": mode,
        "sur_tout_le_total": mode == MODE_TOTAL,
        "tranches": detail_tranches(total, tranches, mode),
        "montant": montant,
        "prochain": {"seuil": suivante[0], "taux": suivante[2], "manque": flt(suivante[0] - total, PRECISION)}
                    if suivante else None,
    }


def _taches_employe(emp: dict, annee: int, debut: str, fin: str, taux: float, techniciens: dict | None = None) -> list[dict]:
    """Main-d'œuvre RÉALISÉE : une ligne par commande où le technicien a terminé
    une tâche Installation / Entretien / Réparation, datée de sa première tâche.
    Montant = HT des lignes « Main d’œuvre » de la commande, partagé si plusieurs
    techniciens ont travaillé sur la même commande. Avec les règles des techniciens
    (`techniciens`, à partir de leur date) : retours, attente de paiement, lignes de
    cadence et d'avis — voir `_regles_techniciens`."""
    from customization_app import renfort as RF

    # 08/12/2026 : ses tâches comme CHEF ou EN RENFORT.
    rows = frappe.db.sql(f"""
        SELECT t.commande_client AS commande, MIN(t.starts_on) AS premiere, COUNT(*) AS nb_taches,
               GROUP_CONCAT(DISTINCT t.custom_type_dintervention ORDER BY t.custom_type_dintervention SEPARATOR ', ') AS types,
               so.customer, so.customer_name, so.transaction_date
        FROM `tabTache de travail` t
        JOIN `tabSales Order` so ON so.name = t.commande_client AND so.docstatus = 1
        WHERE t.status = 'Completed' AND {RF.condition_sql(emp.name, "t")}
          AND t.custom_type_dintervention IN %(types)s
          AND t.starts_on >= %(debut)s AND t.starts_on < DATE_ADD(%(fin)s, INTERVAL 1 DAY)
        GROUP BY t.commande_client
    """, {"types": TYPES_TRAVAIL, "debut": debut, "fin": fin}, as_dict=True)
    if not rows:
        if not (techniciens or {}).get("depuis"):
            return []
        # aucune intervention terminée : les règles des techniciens gardent ce qui ne dépend pas d'elles (stock, avis)
        lignes = _regles_techniciens(emp, annee, debut, fin, [], techniciens)
        lignes.sort(key=lambda l: (l["date_tache"], l.get("commande") or "", l.get("type") or ""))
        return lignes
    noms = tuple(r.commande for r in rows)
    mo = {r.parent: flt(r.ht) for r in frappe.db.sql("""
        SELECT parent, SUM(net_amount) AS ht FROM `tabSales Order Item`
        WHERE parent IN %s AND item_group IN %s GROUP BY parent
    """, (noms, GROUPES_MAIN_OEUVRE), as_dict=True)}
    # Toutes les tâches terminées de ces commandes, avec leur équipe (chef + renforts) : qui partage, qui a dû revenir.
    toutes = frappe.db.sql("""
        SELECT name AS tache, commande_client AS commande, DATE(starts_on) AS jour, custom_type_dintervention AS type,
               custom_choix_du_staff AS chef
        FROM `tabTache de travail`
        WHERE status = 'Completed' AND custom_type_dintervention IN %s AND commande_client IN %s
          AND IFNULL(custom_choix_du_staff, '') != ''
    """, (TYPES_TRAVAIL, noms), as_dict=True)
    renforts = RF.renforts_des_taches([t.tache for t in toutes])
    par_commande = defaultdict(list)
    for t in toutes:
        par_commande[t.commande].append({"tache": t.tache, "jour": str(t.jour), "type": t.type, "commande": t.commande,
                                         "equipe": RF.equipe_de(t.chef, renforts.get(t.tache, []))})
    tech = techniciens or {}
    depuis = str(tech.get("depuis") or "")[:10]
    comptes = tech.get("comptes") or {}
    noms_emp = RF.noms([e for l in par_commande.values() for t in l for e in t["equipe"]])
    lignes = []
    for r in rows:
        ht_mo = flt(mo.get(r.commande))
        taches_c = par_commande.get(r.commande) or []
        premier_jour = min((t["jour"] for t in taches_c), default="")
        # Le retour sur la même commande ne joue qu'avec les règles des techniciens, pour une commande commencée après.
        jours = cint(tech.get("jours_retour")) if depuis and premier_jour >= depuis else 0
        eq = equipe_commande(taches_c, jours, compte=r.commande in comptes)
        reparateur = emp.name in eq["reparateurs"]
        partage = eq["reparateurs"] if reparateur else (eq["origine"] if eq["retour"] else eq["origine"] + eq["reparateurs"])
        nb = max(len(partage), 1)
        part = part_main_oeuvre(ht_mo, nb)
        date_t = getdate(r.premiere)
        ligne = {
            "type": LIGNE_INTERVENTION, "mois": str(date_t)[:7],
            "commande": r.commande, "date_commande": str(r.transaction_date), "date_tache": str(date_t),
            "trimestre": trimestre_de(date_t) if date_t.year == annee else None,
            "client": r.customer, "client_nom": r.customer_name, "types": r.types, "nb_taches": cint(r.nb_taches),
            "ht_mo": flt(ht_mo, PRECISION), "nb_techniciens": nb, "part": flt(part, PRECISION),
            "prime": prime_de(part, taux),
        }
        if len(eq["origine"] + eq["reparateurs"]) > 1:
            ligne["equipe"] = [noms_emp.get(e) or e for e in eq["origine"] + eq["reparateurs"]]
        if eq["retour"] and reparateur:
            # il est revenu réparer le travail d'un autre : la prime de l'intervention est pour lui
            ligne["reprise"] = {"jour": eq["retour"]["jour"], "de": [noms_emp.get(e) or e for e in eq["origine"]]}
        elif eq["retour"]:
            ligne["retour"] = dict(eq["retour"], meme_commande=1)
            ligne["prime_retiree"], ligne["prime"] = ligne["prime"], 0.0
        lignes.append(ligne)
    if (techniciens or {}).get("depuis"):
        lignes = _regles_techniciens(emp, annee, debut, fin, lignes, techniciens)
    lignes.sort(key=lambda l: (l["date_tache"], l.get("commande") or "", l.get("type") or ""))
    return lignes


def ventes_technicien(lignes: list[dict], complets: dict, taux: float) -> list[dict]:
    """PURE. Les ventes d'un technicien (mode « Technicien », 08/12/2026) : seules restent les commandes d'entretien
    COMPLÈTES (`complets` : {commande: pièces dues qu'il a toutes mises}), à `taux` sur toute la commande hors
    main-d'œuvre — quel que soit le partage ou le taux d'origine ; leurs retours, pertes et parts payées suivent."""
    facteurs = {}
    for l in lignes:
        c = l.get("commande")
        if c in complets and c not in facteurs and flt(l.get("taux")):
            facteurs[c] = flt(taux) / flt(l["taux"])
    out = []
    for l in lignes:
        c = l.get("commande")
        if c not in complets:
            continue
        f = facteurs.get(c)
        if f is None:
            continue                                   # aucun taux connu pour cette commande : rien à recalculer
        l = dict(l, prime=flt(flt(l.get("prime")) * f, PRECISION), entretien_complet=complets[c])
        if "taux" in l:
            l["taux"] = flt(taux)
        for cle in ("attente",):                       # la part en attente de paiement suit le même taux
            if isinstance(l.get(cle), dict) and "prime" in l[cle]:
                l[cle] = dict(l[cle], prime=flt(flt(l[cle]["prime"]) * f, PRECISION))
        out.append(l)
    return out


def _entretiens_complets(commandes) -> dict:
    """{commande: pièces dues} — ses commandes d'entretien / réparation (une tâche de ce type liée) où il a mis AU MOINS
    tout ce que l'écran « Entretien proposé » lui proposait : ce qui était dû chez le client juste avant la commande
    (historique rejoué à sa date, la commande elle-même exclue), couvert par les articles de la commande — n'importe
    quelle référence qui remplace le même filtre. Rien de dû (ou un revendeur) : pas un entretien complet."""
    commandes = tuple(c for c in commandes or () if c)
    if not commandes:
        return {}
    from customization_app import entretien_complet as EC
    from customization_app import pieces_a_changer as PC

    rows = frappe.db.sql("""
        SELECT so.name, so.customer, COALESCE(so.delivery_date, so.transaction_date) AS d, c.customer_group AS groupe
        FROM `tabSales Order` so LEFT JOIN `tabCustomer` c ON c.name = so.customer
        WHERE so.name IN %(c)s AND so.docstatus = 1
          AND EXISTS (SELECT 1 FROM `tabTache de travail` t WHERE t.commande_client = so.name AND t.status != 'Cancelled'
                      AND t.custom_type_dintervention IN ('Entretien', 'Réparation'))
    """, {"c": commandes}, as_dict=True)
    b2b = PC._groupes_b2b()
    rows = [r for r in rows if r.groupe not in b2b]
    if not rows:
        return {}
    evts, _noms = PC.evenements_par_client([r.customer for r in rows])
    regles = PC.regles()
    out = {}
    for r in rows:
        tous = evts.get(r.customer) or []
        jour = getdate(r.d)
        avant = [e for e in tous if e.get("commande") != r.name and getdate(e["date"]) <= jour]
        dues = {p["cle"] for p in PC.calculer(avant, regles, jour) if p.get("statut") in EC.STATUTS_DUS}
        couvert = set()
        for e in tous:
            if e.get("commande") == r.name:
                couvert |= set(e.get("achat") or ())
        if dues and dues <= couvert:
            out[r.name] = sorted(dues)
    return out


def _trimestre_du_mois(mois: str, annee: int) -> str | None:
    return trimestre_de(getdate(mois + "-01")) if cint(mois[:4]) == cint(annee) else None


def _regles_techniciens(emp: dict, annee: int, debut: str, fin: str, lignes: list[dict], tech: dict) -> list[dict]:
    """Les règles de la prime d'intervention (08/12/2026), pour les interventions à partir de `tech["depuis"]` :
    retour (réparation chez le même client dans le délai → prime retirée, sauf si la direction la fait compter),
    attente de paiement, bonus de cadence (une ligne par mois), coefficient des avis clients (une ligne par mois)."""
    depuis = str(tech["depuis"])[:10]
    debut_regles = max(str(debut)[:10], depuis)
    if debut_regles > str(fin)[:10]:
        return lignes
    concernees = [l for l in lignes if l["date_tache"] >= depuis]

    # 1. RETOUR : une réparation chez le même client dans les N jours.
    jours = cint(tech.get("jours_retour"))
    clients = tuple({l["client"] for l in concernees if l.get("client")})
    if jours > 0 and clients:
        suivantes = frappe.db.sql("""
            SELECT t.name AS tache, DATE(t.starts_on) AS jour, t.custom_type_dintervention AS type,
                   t.commande_client AS commande, t.custom_client AS client
            FROM `tabTache de travail` t
            WHERE t.custom_client IN %(clients)s AND t.status != 'Cancelled'
              AND t.custom_type_dintervention IN %(types)s
              AND t.starts_on >= %(debut)s AND t.starts_on < DATE_ADD(%(fin)s, INTERVAL %(jours)s DAY)
        """, {"clients": clients, "types": TYPES_TRAVAIL, "debut": debut_regles, "fin": fin, "jours": jours + 1}, as_dict=True)
        commandes = tuple({x.commande for x in suivantes if x.commande})
        en_reparation = set(frappe.db.sql_list("""
            SELECT DISTINCT parent FROM `tabSales Order Item`
            WHERE parent IN %s AND item_group IN %s AND item_code LIKE 'M-R-%%'
        """, (commandes, GROUPES_MAIN_OEUVRE))) if commandes else set()
        par_client = defaultdict(list)
        for x in suivantes:
            if x.type == "Réparation" or x.commande in en_reparation:
                par_client[x.client].append({"tache": x.tache, "jour": str(x.jour), "type": x.type, "commande": x.commande})
        for l in concernees:
            if l.get("retour"):
                continue                       # déjà un retour sur sa propre commande (equipe_commande)
            r = retour_apres(l["date_tache"], [x for x in par_client.get(l.get("client"), []) if x["commande"] != l["commande"]], jours)
            if not r:
                continue
            l["retour"] = r
            compte = (tech.get("comptes") or {}).get(l["commande"])
            if compte:
                l["retour_compte"] = compte
            else:
                l["prime_retiree"], l["prime"] = l["prime"], 0.0

    # 2. PAIEMENT : la commande doit encore de l'argent → la prime attend.
    dettes = _dettes_ouvertes()
    tolerance = flt(tech.get("tolerance"))
    for l in concernees:
        reste_du = flt((dettes.get(l["commande"]) or {}).get("montant"))
        if flt(l["prime"]) and reste_du > tolerance:
            l["attente"], l["dette"], l["prime"] = l["prime"], flt(reste_du, PRECISION), 0.0

    # 3. CADENCE : les clients servis chaque jour (une intervention ratée ne compte pas).
    ratees = {l["commande"] for l in concernees if l.get("retour") and not l.get("retour_compte")}
    from customization_app import renfort as RF

    par_jour = defaultdict(set)
    # le client compte pour CHACUN de l'équipe, chef ou renfort (08/12/2026)
    for r in frappe.db.sql(f"""
        SELECT DATE(t.starts_on) AS jour, so.customer AS client, t.commande_client AS commande
        FROM `tabTache de travail` t
        JOIN `tabSales Order` so ON so.name = t.commande_client AND so.docstatus = 1
        WHERE t.status = 'Completed' AND {RF.condition_sql(emp.name, "t")}
          AND t.custom_type_dintervention IN %(types)s
          AND t.starts_on >= %(debut)s AND t.starts_on < DATE_ADD(%(fin)s, INTERVAL 1 DAY)
    """, {"emp": emp.name, "types": TYPES_TRAVAIL, "debut": debut_regles, "fin": fin}, as_dict=True):
        if r.commande not in ratees:
            par_jour[str(r.jour)].add(r.client)
    for mois, e in bonus_cadence(par_jour, tech.get("seuil"), tech.get("montant"), tech.get("suivant")).items():
        lignes.append({"type": LIGNE_CADENCE, "mois": mois, "date_tache": mois + "-01", "commande": None, "client": None,
                       "client_nom": None, "trimestre": _trimestre_du_mois(mois, annee), "part": 0.0, "ht_mo": 0.0,
                       "seuil": cint(tech.get("seuil")), "montant": flt(tech.get("montant")), "suivant": tech.get("suivant"), **e})

    # 4. AVIS : la part de « Content » du mois → coefficient de la prime d'intervention du mois.
    grille = tech.get("grille") or []
    if grille and frappe.db.exists("DocType", "Avis Entretien"):
        hors = "AND IFNULL(hors_technicien, 0) = 0" if frappe.db.has_column("Avis Entretien", "hors_technicien") else ""
        # l'avis compte pour chacun de l'équipe : le technicien de l'avis, ou un renfort sur sa tâche (08/12/2026)
        qui = ("(technicien = %(emp)s OR tache IN (SELECT parent FROM `tabTache Renfort` WHERE parenttype = 'Tache de travail' "
               "AND parentfield = 'renfort' AND employe = %(emp)s))") if RF.actif() else "technicien = %(emp)s"
        reponses = frappe.db.sql(f"""
            SELECT DATE_FORMAT(entretien_le, '%%Y-%%m') AS mois, COUNT(*) AS n, SUM(reponse = 'Content') AS contents
            FROM `tabAvis Entretien`
            WHERE {qui} AND reponse IN ('Content', 'Pas content')
              AND entretien_le >= %(debut)s AND entretien_le <= %(fin)s {hors}
            GROUP BY mois
        """, {"emp": emp.name, "debut": debut_regles, "fin": fin}, as_dict=True)
        base = defaultdict(float)
        for l in lignes:
            if l.get("type") in (LIGNE_INTERVENTION, LIGNE_CADENCE) and l["date_tache"] >= depuis:
                base[l["mois"]] += flt(l["prime"])
        for r in reponses:
            coef = coefficient_avis(r.n, r.contents, grille, tech.get("avis_min"))
            b = flt(base.get(r.mois), PRECISION)
            lignes.append({"type": LIGNE_AVIS, "mois": r.mois, "date_tache": r.mois + "-01", "commande": None, "client": None,
                           "client_nom": None, "trimestre": _trimestre_du_mois(r.mois, annee), "part": 0.0, "ht_mo": 0.0,
                           "reponses": cint(r.n), "contents": cint(r.contents), "pct": pourcentage(cint(r.contents), cint(r.n)),
                           "coefficient": coef, "minimum": cint(tech.get("avis_min")), "base": b,
                           "prime": flt(b * (coef - 1.0), PRECISION) if coef is not None else 0.0})

    # 5. STOCK DU VÉHICULE (08/12/2026, sa décision) : les écarts de ses vérifications terminées, au prix de vente,
    # soldés par trimestre — un surplus s'ajoute, un manque se retire, explication ou pas. Hors coefficient des avis.
    if cint(tech.get("stock", 1)) and frappe.db.exists("DocType", "Verification Stock"):
        verifs = frappe.get_all("Verification Stock", filters={"employe": emp.name, "statut": "Terminée",
                                                                "date": ["between", [debut_regles, str(fin)[:10]]]},
                                fields=["name", "date", "valeur_ecarts_vente", "valeur_manquants_vente"], order_by="date asc")
        for e in ecarts_stock_par_trimestre(verifs, nowdate()):
            lignes.append({"type": LIGNE_STOCK, "mois": e["mois"], "date_tache": e["derniere"], "commande": None, "client": None,
                           "client_nom": None, "trimestre": _trimestre_du_mois(e["mois"], annee), "part": 0.0, "ht_mo": 0.0,
                           **e, "prime": e["net"]})
    return lignes


def _proportions_transformees(articles: list[str]) -> dict[tuple, float]:
    """Pour les machines « seulement si transformée » : la part de chaque livraison qui sort d'un
    reconditionnement validé — {(bon de livraison, article): fraction de 0 à 1}. On rapproche, par
    article et dans l'ordre des dates, les unités produites par les reconditionnements et les
    unités livrées (voir `unites_transformees`)."""
    if not articles:
        return {}
    produites = defaultdict(list)
    for r in frappe.db.sql("""
        SELECT d.item_code, MIN(se.posting_date) AS posting_date, SUM(d.qty) AS qte
        FROM `tabStock Entry Detail` d JOIN `tabStock Entry` se ON se.name = d.parent
        WHERE se.docstatus = 1 AND se.purpose = 'Repack' AND d.item_code IN %s
          AND IFNULL(d.t_warehouse, '') != '' AND IFNULL(d.s_warehouse, '') = ''
        GROUP BY d.item_code, se.name
    """, (tuple(articles),), as_dict=True):
        produites[r.item_code].append((r.posting_date, flt(r.qte)))
    if not produites:
        return {}
    livrees, totaux = defaultdict(list), {}
    for r in frappe.db.sql("""
        SELECT i.item_code, dn.name AS bl, MIN(dn.posting_date) AS posting_date, SUM(i.qty) AS qte
        FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
        WHERE dn.docstatus = 1 AND dn.is_return = 0 AND i.item_code IN %s
        GROUP BY i.item_code, dn.name
    """, (tuple(produites),), as_dict=True):
        livrees[r.item_code].append(((r.bl, r.item_code), r.posting_date, flt(r.qte)))
        totaux[(r.bl, r.item_code)] = flt(r.qte)
    out = {}
    for article, transformations in produites.items():
        for cle, qte in unites_transformees(livrees.get(article) or [], transformations).items():
            out[cle] = min(qte / totaux[cle], 1.0) if totaux.get(cle) else 0.0
    return out


def _couts_reels(articles: tuple) -> dict[str, list]:
    """{article: [(jour, coût unitaire HT)]} : ses entrées en stock qui disent un vrai coût — achat (réception, facture
    d'achat qui met à jour le stock) ou fabrication / reconditionnement / entrée de marchandise — valeur non nulle,
    dans l'ordre des jours. Ni inventaire, ni retour, ni transfert entre dépôts."""
    if not articles:
        return {}
    out = defaultdict(list)
    for r in frappe.db.sql("""
        SELECT sle.item_code, sle.posting_date, sle.incoming_rate
        FROM `tabStock Ledger Entry` sle
        LEFT JOIN `tabStock Entry` se ON sle.voucher_type = 'Stock Entry' AND se.name = sle.voucher_no
        WHERE sle.is_cancelled = 0 AND sle.actual_qty > 0 AND sle.incoming_rate > 0 AND sle.item_code IN %s
          AND (sle.voucher_type IN ('Purchase Receipt', 'Purchase Invoice')
               OR (sle.voucher_type = 'Stock Entry' AND se.purpose IN ('Material Receipt', 'Repack', 'Manufacture')))
        ORDER BY sle.posting_date, sle.posting_time, sle.creation""", (articles,), as_dict=True):
        out[r.item_code].append((r.posting_date, flt(r.incoming_rate)))
    return out


def _prix_publics(articles: tuple) -> dict[str, list]:
    """{article: [(valable depuis, prix TTC)]} dans la liste de prix de vente par défaut (« Vente standard »)."""
    if not articles:
        return {}
    liste = frappe.db.get_single_value("Selling Settings", "selling_price_list") or "Vente standard"
    out = defaultdict(list)
    for r in frappe.db.sql("""
        SELECT item_code, valid_from, price_list_rate FROM `tabItem Price`
        WHERE price_list = %s AND item_code IN %s AND price_list_rate > 0
        ORDER BY IFNULL(valid_from, '1900-01-01'), modified""", (liste, articles), as_dict=True):
        out[r.item_code].append((r.valid_from, flt(r.price_list_rate)))
    return out


def _tva_des_articles(articles: tuple) -> dict[str, float]:
    """{article: taux de TVA en %} : son modèle de TVA (le plus récent), sinon celui de son groupe ; absent → TVA_DEFAUT."""
    if not articles:
        return {}
    groupes = dict(frappe.db.sql("SELECT name, item_group FROM `tabItem` WHERE name IN %s", (articles,)))
    parents = tuple(set(articles) | {g for g in groupes.values() if g})
    taux = {}
    for r in frappe.db.sql("""
        SELECT t.parent, MAX(d.tax_rate) AS taux FROM `tabItem Tax` t
        JOIN `tabItem Tax Template Detail` d ON d.parent = t.item_tax_template
        WHERE t.parent IN %s
          AND IFNULL(t.valid_from, '1900-01-01') = (SELECT MAX(IFNULL(t2.valid_from, '1900-01-01')) FROM `tabItem Tax` t2 WHERE t2.parent = t.parent)
        GROUP BY t.parent""", (parents,), as_dict=True):
        taux[r.parent] = flt(r.taux)
    return {a: taux.get(a, taux.get(groupes.get(a), TVA_DEFAUT)) for a in articles}


def _machines_livrees(annee: int, debut: str, fin: str, config: dict) -> list[dict]:
    """Les machines construites chez nous et livrées sur la période (bons de livraison validés,
    quel que soit le vendeur ; un retour vient en moins) : une ligne par ligne de bon de livraison.
    `cout` : quantité × coût unitaire HT (`cout_de_machine` : dernière entrée en stock réelle avant la livraison,
    sinon un pourcentage du prix public HT) ; `jours` : le délai entre la commande du client et la livraison ;
    `part` = coût × part selon le délai (entière pour une livraison d'avant `degression_depuis`), la base de la
    prime de construction ; une machine retirée à la main (`retiree`) reste affichée, à zéro. Rien avant la date de départ. Le groupe est celui de la fiche
    article d'aujourd'hui (celui recopié sur un ancien bon de livraison peut dater d'avant un
    reclassement). Un retour reprend le délai de la livraison d'origine."""
    construction = config.get("construction") or {}
    depuis, machines = construction.get("depuis"), construction.get("machines") or {}
    groupes, articles = tuple(machines.get("groupes") or ()), tuple(machines.get("articles") or ())
    if not depuis or not (groupes or articles) or str(fin) < str(depuis):
        return []
    rows = frappe.db.sql("""
        SELECT dn.name AS bl, dn.posting_date, dn.customer, dn.customer_name, dn.is_return, dn.return_against,
               i.item_code, i.item_name, COALESCE(it.item_group, i.item_group) AS item_group, i.qty,
               i.base_net_amount AS ht, i.incoming_rate, i.against_sales_order AS commande,
               so.transaction_date AS date_commande, origine.posting_date AS date_origine
        FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
        LEFT JOIN `tabItem` it ON it.name = i.item_code
        LEFT JOIN `tabSales Order` so ON so.name = i.against_sales_order
        LEFT JOIN `tabDelivery Note` origine ON origine.name = dn.return_against
        WHERE dn.docstatus = 1 AND dn.posting_date BETWEEN %(d)s AND %(f)s AND dn.posting_date >= %(depuis)s
          AND (COALESCE(it.item_group, i.item_group) IN %(groupes)s OR i.item_code IN %(articles)s)
        ORDER BY dn.posting_date, dn.name, i.idx
    """, {"d": debut, "f": fin, "depuis": depuis, "groupes": groupes or ("",), "articles": articles or ("",)}, as_dict=True)
    regles = {id(r): regle_machine(r.item_group, r.item_code, machines) for r in rows}
    articles = tuple({r.item_code for r in rows if regles[id(r)]})
    couts, prix, tva = _couts_reels(articles), _prix_publics(articles), _tva_des_articles(articles)
    degression_depuis, retirees = construction.get("degression_depuis"), construction.get("retirees") or {}
    part_prix_public = flt(construction.get("prix_public", PRIX_PUBLIC_SANS_COUT_DEFAUT / 100.0))
    proportions = _proportions_transformees(sorted({r.item_code for r in rows if (regles[id(r)] or {}).get("transformee")}))
    lignes = []
    for r in rows:
        regle = regles[id(r)]
        if not regle:
            continue
        # Une machine « transformée » ne compte que pour la part sortie d'un reconditionnement ;
        # son retour reprend la part du bon de livraison d'origine.
        retour = bool(cint(r.is_return))
        fraction = flt(proportions.get((r.return_against if retour else r.bl, r.item_code))) if regle["transformee"] else 1.0
        if not fraction:
            continue
        jour = getdate(r.posting_date)
        livree = getdate(r.date_origine) if retour and r.date_origine else jour
        jours = max((livree - getdate(r.date_commande)).days, 0) if r.date_commande else None
        sans_degression = bool(degression_depuis) and str(livree) < str(degression_depuis)
        part_delai = 1.0 if sans_degression else part_selon_delai(jours, regle["delais"])
        prix_public = valeur_au(prix.get(r.item_code), livree)
        cout_u, source = cout_de_machine(valeur_au(couts.get(r.item_code), livree), prix_public,
                                         tva.get(r.item_code, TVA_DEFAUT), part_prix_public)
        cout = flt(flt(r.qty) * cout_u * fraction, PRECISION)
        retiree = retirees.get((r.bl, r.item_code)) or (retirees.get((r.return_against, r.item_code)) if retour else None)
        lignes.append({
            "bl": r.bl, "date": str(jour), "trimestre": trimestre_de(jour) if jour.year == annee else None,
            "commande": r.commande, "date_commande": str(r.date_commande) if r.date_commande else None,
            "client": r.customer, "client_nom": r.customer_name,
            "item_code": r.item_code, "item_name": r.item_name, "item_group": r.item_group,
            "qty": flt(r.qty), "ht": flt(r.ht, PRECISION), "cout": cout, "cout_manquant": not cout_u,
            "cout_unitaire": cout_u, "cout_source": source, "cout_bl": flt(r.incoming_rate, PRECISION),
            "prix_public": prix_public if source == "prix_public" else None,
            "tva": tva.get(r.item_code, TVA_DEFAUT) if source == "prix_public" else None,
            "jours": jours, "part_delai": part_delai, "delais": list(regle["delais"]), "sans_degression": sans_degression,
            "part": 0.0 if retiree else flt(cout * part_delai, PRECISION), "retiree": retiree,
            "transformee": regle["transformee"], "retour": retour,
        })
    return lignes


def _constructions_employe(emp: dict, annee: int, debut: str, fin: str, config: dict, machines: list[dict] | None = None) -> list[dict]:
    """Les machines construites qui donnent une prime à cet employé, avec SA prime (son pourcentage
    du coût compté). Vide s'il n'est pas dans « Qui est payé ». `machines` : le résultat de
    `_machines_livrees`, pour ne pas le relire à chaque employé."""
    part = _parts_construction(config).get(emp.name)
    if not part or _mode_de(config, emp.name) == MODE_EXCLU:
        return []
    if machines is None:
        machines = _machines_livrees(annee, debut, fin, config)
    if part.get("renfort"):
        # En renfort de ceux qui construisent (les autres lignes du tableau) sur une tâche de la commande de la machine.
        chefs = [e for e, p in _parts_construction(config).items() if not p.get("renfort")]
        aides = PSA.renforts_par_commande({m.get("commande") for m in machines}, chefs)
        machines = PSA.machines_en_renfort(machines, aides, emp.name)
    return [{**m, "taux": part["taux"], "prime": prime_de(m["part"], part["taux"]), "renfort": bool(part.get("renfort"))}
            for m in machines]


def _synthese(lignes: list[dict], versements: list[dict], dernier: str, taches: list[dict] | None = None,
              coefs: dict | None = None, annuelle: dict | None = None, machines: list[dict] | None = None) -> dict:
    """Par trimestre : brut (ventes + main-d'œuvre + construction de machines), coefficient, calculé
    (= brut × coef), versé, reste ; cumul jusqu'au trimestre courant. `coefs` : {trimestre:
    {coefficient, remarque}}. `annuelle` (voir `_annuelle`) : la prime de fin d'année, À PART des
    trimestres — son montant, ses versements (trimestre `CODE_ANNUELLE`) et son reste ont leurs
    propres totaux, hors coefficient. `machines` : les lignes de `_constructions_employe`."""
    taches = taches or []
    machines = machines or []
    coefs = coefs or {}
    prime_an = flt((annuelle or {}).get("montant"))
    calc = defaultdict(float)
    calc_vente = defaultdict(float)
    calc_mo = defaultdict(float)
    calc_cons = defaultdict(float)
    calc_obj = defaultdict(float)       # « Stock & achats » : blocs du trimestre et conteneurs
    nb = defaultdict(int)
    nb_taches = defaultdict(int)
    nb_machines = defaultdict(float)
    for c in machines:
        if c["trimestre"]:
            calc[c["trimestre"]] += c["prime"]
            calc_cons[c["trimestre"]] += c["prime"]
            if not c.get("retiree"):
                nb_machines[c["trimestre"]] += flt(c.get("qty"))
    for l in lignes:
        if l["trimestre"]:
            calc[l["trimestre"]] += l["prime"]
            calc_vente[l["trimestre"]] += l["prime"]
            if not l.get("retour") and not l.get("complement"):
                nb[l["trimestre"]] += 1
    for t in taches:
        if t["trimestre"]:
            calc[t["trimestre"]] += t["prime"]
            if t.get("type") in PSA.TYPES:
                calc_obj[t["trimestre"]] += t["prime"]
                continue
            calc_mo[t["trimestre"]] += t["prime"]
            if (t.get("type") or LIGNE_INTERVENTION) == LIGNE_INTERVENTION:
                nb_taches[t["trimestre"]] += 1
    verse = defaultdict(float)
    for v in versements:
        verse[v["trimestre"]] += flt(v["montant"])
    trimestres = []
    cumul_calc = cumul_verse = 0.0
    cumul_brut = 0.0
    for t in TRIMESTRES:
        ouvert = TRIMESTRES.index(t) <= TRIMESTRES.index(dernier)
        coef_info = coefs.get(t) or {}
        coef = flt(coef_info.get("coefficient")) if coef_info else 100.0
        brut = flt(calc[t], PRECISION)
        c, v = flt(applique_coefficient(brut, coef), PRECISION), flt(verse[t], PRECISION)
        if ouvert:
            cumul_brut += brut
            cumul_calc += c
            cumul_verse += v
        trimestres.append({
            "code": t, "libelle": LIBELLES[t], "ouvert": ouvert, "commandes": nb[t], "taches": nb_taches[t],
            "machines": flt(nb_machines[t], 2), "calcule_construction": applique_coefficient(calc_cons[t], coef),
            "brut": brut, "coefficient": coef, "coefficient_fiche": coef_info.get("name"),
            "coefficient_remarque": coef_info.get("remarque"),
            "appreciation": coef_info.get("appreciation") or "",
            "calcule": c, "calcule_vente": applique_coefficient(calc_vente[t], coef),
            "calcule_mo": applique_coefficient(calc_mo[t], coef),
            "calcule_objectifs": applique_coefficient(calc_obj[t], coef),
            "verse": v, "reste": reste(c, v),
            "cumul_calcule": flt(cumul_calc, PRECISION), "cumul_verse": flt(cumul_verse, PRECISION),
            "cumul_reste": reste(cumul_calc, cumul_verse),
        })
    # Versé sur les trimestres d'un côté, sur la prime de fin d'année de l'autre.
    annuelle_verse = flt(verse[CODE_ANNUELLE], PRECISION)
    total_verse = flt(sum(flt(v["montant"]) for v in versements if v["trimestre"] != CODE_ANNUELLE), PRECISION)
    if annuelle:
        annuelle = {**annuelle, "verse": annuelle_verse, "reste": reste(prime_an, annuelle_verse),
                    "echeancier": suivre_echeancier(annuelle.get("echeancier") or [], annuelle_verse)}
    ouverts = [t for t in trimestres if t["ouvert"]]
    return {
        "trimestres": trimestres,
        "total_brut": flt(cumul_brut, PRECISION),
        "total_calcule": flt(cumul_calc, PRECISION),
        "total_vente": flt(sum(t["calcule_vente"] for t in ouverts), PRECISION),
        "total_mo": flt(sum(t["calcule_mo"] for t in ouverts), PRECISION),
        "total_construction": flt(sum(t["calcule_construction"] for t in ouverts), PRECISION),
        "total_objectifs": flt(sum(t["calcule_objectifs"] for t in ouverts), PRECISION),
        "total_annuelle": flt(prime_an, PRECISION),
        "annuelle": annuelle,
        "annuelle_verse": annuelle_verse,
        "annuelle_reste": reste(prime_an, annuelle_verse) if annuelle else 0.0,
        "total_verse": total_verse,
        "total_verse_tout": flt(total_verse + annuelle_verse, PRECISION),
        "reste": reste(cumul_calc, total_verse),
        "hors_annee": flt(sum(l["prime"] for l in lignes if not l["trimestre"])
                          + sum(t["prime"] for t in taches if not t["trimestre"])
                          + sum(c["prime"] for c in machines if not c["trimestre"]), PRECISION),
    }


def _calcul_employe(emp: dict, annee: int, debut: str, fin: str, config: dict) -> tuple[list, list, str]:
    """Lignes ventes et lignes main-d'œuvre selon le mode de l'employé."""
    mode = _mode_de(config, emp.name)
    lignes = _lignes_employe(emp, annee, debut, fin, config["taux_vente"], config) if compte_ventes(mode) else []
    if mode == MODE_TECHNICIEN:
        # ses ventes : les entretiens complets seulement, à son taux (08/12/2026)
        lignes = ventes_technicien(lignes, _entretiens_complets({l["commande"] for l in lignes if l.get("commande")}),
                                   (config.get("techniciens") or {}).get("taux_vente", TAUX_VENTE_TECHNICIEN_DEFAUT / 100.0))
    taches = _taches_employe(emp, annee, debut, fin, config["taux_mo"], config.get("techniciens")) if compte_main_oeuvre(mode) else []
    if mode == MODE_STOCK_ACHATS:
        # ses blocs du trimestre et ses conteneurs (08/12/2026), additionnés à part par la synthèse
        taches = PSA.lignes(emp, annee, debut, fin, config.get("stock_achats") or PSA.config(None))
    return lignes, taches, mode


def _stock_achats(config: dict, employee: str, mode: str, annee: int) -> dict | None:
    """Pour la carte « Stock & achats » : ses réglages et le mouvement géré de l'année (Hall + Aramex) — que la direction
    voie ce mouvement même avant d'avoir choisi un barème. None pour un autre mode."""
    if mode != MODE_STOCK_ACHATS:
        return None
    sa = config.get("stock_achats") or PSA.config(None)
    return {"regles": PSA.regles(sa), "mouvement": PSA.mouvement_gere(f"{annee}-01-01", f"{annee}-12-31", sa)}


# --------------------------------------------------------------------------- API

@frappe.whitelist()
def get_data(annee=None, employee=None):
    """Synthèse de tous les vendeurs pour l'année et, si `employee`, son détail.
    Hors direction : la seule prime de l'employé connecté (voir `_ma_prime`)."""
    employee = _employe_autorise(employee)
    annee = cint(annee) or getdate(nowdate()).year
    if not voit_tout():
        return _ma_prime(annee, employee)
    debut, fin = periode(annee)
    dernier = trimestre_courant(annee)
    config = _config()
    employes = _employes_vendeurs(annee, config)
    versements_annee = _versements(annee)
    par_emp = defaultdict(list)
    for v in versements_annee:
        par_emp[v["employee"]].append(v)
    coefs_annee = _coefficients(annee)

    def coefs_de(nom):
        return {t: c for (e, t), c in coefs_annee.items() if e == nom}

    synthese = []
    detail = None
    livrees = _machines_livrees(annee, debut, fin, config) if _parts_construction(config) else []
    for emp in employes:
        lignes, taches, mode = _calcul_employe(emp, annee, debut, fin, config)
        machines = _constructions_employe(emp, annee, debut, fin, config, livrees)
        s = _synthese(lignes, par_emp.get(emp.name, []), dernier, taches, coefs_de(emp.name),
                      _annuelle(emp.name, annee, lignes, config), machines)
        synthese.append({"employee": emp.name, "employee_name": emp.employee_name, "mode": mode, **s})
        if employee and emp.name == employee:
            detail = {
                "employee": emp.name, "employee_name": emp.employee_name, "mode": mode,
                "lignes": lignes, "taches": taches, "interventions_mois": interventions_par_mois(taches), "machines": machines, "construction": _ma_construction(config, emp.name), "stock_achats": _stock_achats(config, emp.name, mode, annee),
                "versements": par_emp.get(emp.name, []), **s,
            }
    if employee and detail is None:
        # Employé hors de la liste (inactif, sans vente, ou exclu) : on le calcule quand même.
        emp = frappe.db.get_value("Employee", employee, ["name", "employee_name", "user_id"], as_dict=True)
        if not emp:
            frappe.throw(_("Employé introuvable : {0}").format(employee))
        lignes, taches, mode = _calcul_employe(emp, annee, debut, fin, config)
        machines = _constructions_employe(emp, annee, debut, fin, config, livrees)
        s = _synthese(lignes, par_emp.get(emp.name, []), dernier, taches, coefs_de(emp.name),
                      _annuelle(emp.name, annee, lignes, config), machines)
        detail = {"employee": emp.name, "employee_name": emp.employee_name, "mode": mode,
                  "lignes": lignes, "taches": taches, "interventions_mois": interventions_par_mois(taches), "machines": machines, "construction": _ma_construction(config, emp.name), "stock_achats": _stock_achats(config, emp.name, mode, annee),
                  "versements": par_emp.get(emp.name, []), **s}

    annee_courante = getdate(nowdate()).year
    return {
        "annee": annee,
        "annees": list(range(annee_courante, PREMIERE_ANNEE - 1, -1)),
        "periode": {"debut": debut, "fin": fin, "dernier_trimestre": dernier,
                    "libelle": LIBELLES[dernier]},
        "commission": config["taux_vente"],
        "taux_vente": config["taux_vente"], "taux_mo": config["taux_mo"],
        "regles": _regles(config), "construction": _regle_construction(config),
        "currency": frappe.get_cached_value("Company", frappe.defaults.get_global_default("company"),
                                            "default_currency") or "TND",
        "employes": [{"employee": e.name, "employee_name": e.employee_name} for e in employes],
        "synthese": synthese,
        "detail": detail,
        "ecritures_candidates": ecritures_prime_non_rattachees(annee),
        "peut_modifier": frappe.has_permission("Prime Versee", "create"),
        "global": True,
    }


def _regles(config: dict) -> dict:
    """Les nouvelles règles, pour la phrase d'explication de l'écran et du PDF."""
    return {"depuis": config.get("depuis"), "taux_nouveau": config.get("taux_nouveau"),
            "groupes": list(config.get("groupes_nouveau") or []),
            "part_traite": config.get("part_traite"), "part_affecte": config.get("part_affecte"),
            # … et ce que ces parts donnent avec le taux normal des ventes (75 % de 2 % = 1,5 %).
            "taux_traite": flt(config.get("part_traite")) * flt(config.get("taux_vente")),
            "taux_affecte": flt(config.get("part_affecte")) * flt(config.get("taux_vente")),
            # Ventes non payées : à partir de quand, et la perte tolérée par commande.
            "au_paiement_depuis": config.get("au_paiement"),
            "pertes_depuis": (config.get("pertes") or {}).get("depuis"),
            "perte_toleree": flt((config.get("pertes") or {}).get("tolerance")),
            # Prime d'intervention des techniciens (08/12/2026).
            "techniciens": {k: v for k, v in (config.get("techniciens") or {}).items() if k != "comptes"}}


def _ma_construction(config: dict, employee: str) -> dict | None:
    """Ce que l'employé touche sur la construction de machines : {taux, role, depuis} ; None s'il n'en a pas."""
    part = _parts_construction(config).get(employee)
    if not part:
        return None
    construction = config.get("construction") or {}
    return {"taux": part["taux"], "role": part["role"], "renfort": bool(part.get("renfort")), "depuis": construction.get("depuis"),
            "degression_depuis": construction.get("degression_depuis"), "prix_public": construction.get("prix_public"),
            "machines": _regles_machines(construction)}


def _regles_machines(construction: dict) -> list[dict]:
    """[{nom, transformee, delais}] : les familles de machines réglées, pour l'écran (phrase et courbes des délais)."""
    machines = construction.get("machines") or {}
    return [{"nom": n, "transformee": r["transformee"], "delais": list(r["delais"])}
            for n, r in list((machines.get("groupes") or {}).items()) + list((machines.get("articles") or {}).items())]


def _regle_construction(config: dict) -> dict | None:
    """Pour la direction : la prime de construction telle que réglée (qui, combien, quelles machines)."""
    construction = config.get("construction") or {}
    parts = construction.get("parts") or {}
    if not parts:
        return None
    noms = dict(frappe.get_all("Employee", filters={"name": ["in", list(parts)]}, fields=["name", "employee_name"], as_list=True))
    return {"depuis": construction.get("depuis"), "degression_depuis": construction.get("degression_depuis"),
            "prix_public": construction.get("prix_public"),
            "parts": [{"employee": e, "employee_name": noms.get(e, e), "taux": p["taux"], "role": p["role"],
                       "renfort": bool(p.get("renfort"))} for e, p in parts.items()],
            "machines": _regles_machines(construction)}


def _ma_prime(annee: int, employee: str) -> dict:
    """Ce que l'employé voit : SA prime, rien des autres, rien à modifier, pas d'écriture de caisse."""
    d = _detail_employe(annee, employee)
    annee_courante = getdate(nowdate()).year
    resume = {k: v for k, v in d.items() if k not in ("lignes", "taches", "interventions_mois", "machines", "construction", "stock_achats", "versements", "annee",
                                                      "periode", "taux_vente", "taux_mo", "regles")}
    return {
        "annee": annee,
        "annees": list(range(annee_courante, PREMIERE_ANNEE - 1, -1)),
        "periode": {**d["periode"], "dernier_trimestre": trimestre_courant(annee)},
        "commission": d["taux_vente"], "taux_vente": d["taux_vente"], "taux_mo": d["taux_mo"],
        "regles": d["regles"],
        "currency": frappe.get_cached_value("Company", frappe.defaults.get_global_default("company"),
                                            "default_currency") or "TND",
        "employes": [{"employee": d["employee"], "employee_name": d["employee_name"]}],
        "synthese": [resume],
        "detail": d,
        "ecritures_candidates": [],
        "peut_modifier": False,
        "global": False,
    }


def _ventes_de_reference(employee: str, annee: int, config: dict) -> tuple[float, float]:
    """Pour pré-remplir le simulateur : les ventes HT de l'employé sur l'année telles qu'elles
    comptent aujourd'hui pour sa prime annuelle (le même total que la carte « Prime annuelle »),
    et la part faite chez des clients qui seraient « nouveaux pros » si cette règle valait depuis
    le 1er janvier de cette année (rien n'est enregistré)."""
    emp = frappe.db.get_value("Employee", employee, ["name", "employee_name", "user_id"], as_dict=True)
    if not emp or not compte_ventes(_mode_de(config, employee)):
        return 0.0, 0.0
    debut, fin = f"{annee}-01-01", f"{annee}-12-31"
    ventes = base_annuelle(_lignes_employe(emp, annee, debut, fin, config["taux_vente"], config))
    comme_si = {**config, "depuis": debut, "part_traite": 0.0, "part_affecte": 0.0}
    nouveaux = base_annuelle([l for l in _lignes_employe(emp, annee, debut, fin, config["taux_vente"], comme_si)
                              if l["nouveau_depuis"] and not l.get("retour")])
    return ventes, min(nouveaux, max(ventes, 0.0))


@frappe.whitelist()
def simuler(employee=None, annee=None, ventes_ht=None, nouveaux_ht=None, bareme=None):
    """Simulateur des deux primes de vente d'un employé (prime sur les ventes + prime annuelle par
    tranches) pour un total de ventes HT. Sans montant : pré-rempli avec ses ventes de l'année en
    cours. `annee` : l'année dont on applique les règles (celle-ci ou la suivante). `bareme` (la
    direction seulement) : essayer un autre barème que celui de l'employé, sans le lui affecter.
    La direction simule pour tout le monde ; un employé, pour lui seul. Rien n'est enregistré."""
    employee = _employe_autorise(employee)
    if not employee:
        frappe.throw(_("Choisissez un employé."))
    courante = getdate(nowdate()).year
    annee = cint(annee) or courante
    config = _config()
    direction = voit_tout()
    essai = None
    if bareme and direction:
        if not frappe.db.exists("Bareme Prime Annuelle", bareme):
            frappe.throw(_("Barème introuvable : {0}").format(bareme))
        essai = bareme
        # Année de départ 0 : ce barème vaut pour toute année simulée, à la place de celui de l'employé.
        config = {**config, "paliers": {**config["paliers"], employee: {0: tranches_du_bareme(bareme)}},
                  "baremes": {**config["baremes"], employee: {0: bareme}}}
    reference = None
    if ventes_ht in (None, ""):
        reference = _ventes_de_reference(employee, courante, config)
        ventes_ht, nouveaux_ht = reference
    out = simulation(flt(ventes_ht), flt(nouveaux_ht), annee, employee, config)
    out.update({"employee": employee, "annees": [courante, courante + 1], "annee_reference": courante,
                "pre_rempli": reference is not None, "bareme_essai": essai,
                "bareme_employe": bareme_de(_config(), employee, annee),
                "baremes": frappe.get_all("Bareme Prime Annuelle", pluck="name", order_by="name") if direction else []})
    return out


def _ventes_societe_par_groupe(annee: int) -> dict[str, dict]:
    """Ventes HT de la société sur l'année par groupe de clients — bons de livraison validés,
    retours en moins : {groupe: {ht, ht_e}} (ht_e : hors main-d'œuvre et livraison)."""
    rows = frappe.db.sql("""
        SELECT COALESCE(NULLIF(c.customer_group, ''), NULLIF(dn.customer_group, ''), %(sans)s) AS groupe,
               SUM(i.base_net_amount) AS ht,
               SUM(IF(i.item_group IN %(grp)s OR i.item_code IN %(codes)s, 0, i.base_net_amount)) AS ht_e
        FROM `tabDelivery Note Item` i
        JOIN `tabDelivery Note` dn ON dn.name = i.parent
        LEFT JOIN `tabCustomer` c ON c.name = dn.customer
        WHERE dn.docstatus = 1 AND dn.posting_date BETWEEN %(d)s AND %(f)s
        GROUP BY groupe
    """, {"sans": SANS_GROUPE, "grp": GROUPES_NON_ELIGIBLES, "codes": CODES_NON_ELIGIBLES,
          "d": f"{annee}-01-01", "f": f"{annee}-12-31"}, as_dict=True)
    return {r.groupe: {"ht": flt(r.ht, PRECISION), "ht_e": flt(r.ht_e, PRECISION)} for r in rows}


@frappe.whitelist()
def cout_des_primes(annee=None, comme_si=0):
    """Onglet « Coût des primes » (direction seulement) : ce que les primes réglées coûtent sur
    l'année, comparé aux ventes — par employé (prime / ses ventes) et par groupe de clients
    (prime / ventes de la société à ce groupe ; la prime annuelle et les coefficients y sont répartis
    au prorata). Toute l'année est comptée.
    `comme_si` : appliquer les nouvelles règles (nouveau client pro, retours, partage, prime de
    construction de machines) depuis le 1er janvier de l'année, pour voir ce qu'elles auraient
    coûté. Rien n'est enregistré.
    Seuls les employés LISTÉS dans Config Prime (mode par employé, ou payés sur la construction)
    entrent dans les totaux : pour les autres, le calcul par défaut donne un montant que personne
    n'a décidé — il est montré à part."""
    _verifier_acces()
    courante = getdate(nowdate()).year
    annee = cint(annee) or courante
    debut, fin = f"{annee}-01-01", f"{annee}-12-31"
    config = _config()
    depuis_reel = config.get("depuis")
    construction = config.get("construction") or {}
    depuis_construction = construction.get("depuis") if construction.get("parts") else None
    # « Comme si » a un sens tant qu'une des deux familles de règles commence après le 1er janvier.
    regles_a_venir = bool(depuis_reel) and not regles_actives(debut, depuis_reel)
    construction_a_venir = bool(depuis_construction) and not regles_actives(debut, depuis_construction)
    comme_si = bool(cint(comme_si)) and (regles_a_venir or construction_a_venir)
    if comme_si:
        config = {**config, **({"depuis": debut} if regles_a_venir else {}),
                  **({"construction": {**construction, "depuis": debut}} if construction_a_venir else {})}
    par_emp = defaultdict(list)
    for v in _versements(annee):
        par_emp[v["employee"]].append(v)
    coefs_annee = _coefficients(annee)

    calculs = []
    livrees = _machines_livrees(annee, debut, fin, config) if _parts_construction(config) else []
    for emp in _employes_vendeurs(annee, config):
        lignes, taches, mode = _calcul_employe(emp, annee, debut, fin, config)
        machines = _constructions_employe(emp, annee, debut, fin, config, livrees)
        coefs = {t: c for (e, t), c in coefs_annee.items() if e == emp.name}
        s = _synthese(lignes, par_emp.get(emp.name, []), "Q4", taches, coefs, _annuelle(emp.name, annee, lignes, config), machines)
        calculs.append((emp, lignes, taches, mode, s, machines))

    clients = {l["client"] for _e, lignes, taches, _m, _s, machines in calculs for l in lignes + taches + machines if l.get("client")}
    groupe_de = dict(frappe.get_all("Customer", filters={"name": ["in", list(clients)]},
                                    fields=["name", "customer_group"], as_list=True)) if clients else {}

    employes, non_listes = [], []
    primes_groupes = defaultdict(lambda: defaultdict(float))
    payes_construction = _parts_construction(config)
    for emp, lignes, taches, mode, s, machines in calculs:
        ligne = {"employee": emp.name, "employee_name": emp.employee_name, "mode": mode,
                 "bareme": bareme_de(config, emp.name, annee), **cout_employe(lignes, taches, s, mode, machines)}
        if emp.name not in config["modes"] and emp.name not in payes_construction:
            if flt(ligne["total"]):
                non_listes.append({"employee_name": emp.employee_name, "total": ligne["total"]})
            continue
        employes.append(ligne)
        par_groupe = cout_par_groupe(lignes, taches, groupe_de, machines)
        for nom, g in par_groupe.items():
            for k, v in g.items():
                primes_groupes[nom][k] += v
        for nom, montant in repartir_par_groupe(par_groupe, ligne["total"] - ligne["annuelle"], ligne["annuelle"]).items():
            primes_groupes[nom]["prime"] += montant

    ventes = _ventes_societe_par_groupe(annee)
    ventes_ht = flt(sum(v["ht"] for v in ventes.values()), PRECISION)
    ventes_ht_e = flt(sum(v["ht_e"] for v in ventes.values()), PRECISION)
    groupes = []
    for nom in sorted(set(ventes) | set(primes_groupes), key=lambda n: -flt((ventes.get(n) or {}).get("ht"))):
        v, g = ventes.get(nom) or {"ht": 0.0, "ht_e": 0.0}, primes_groupes.get(nom) or {}
        prime = flt(g.get("prime"), PRECISION)
        groupes.append({"groupe": nom, "ventes_ht": v["ht"], "ventes_ht_e": v["ht_e"],
                        "part_ventes": pourcentage(v["ht"], ventes_ht),
                        "ventes_primees": flt(g.get("ventes_primees"), PRECISION),
                        "prime": prime, "pct": pourcentage(prime, v["ht"]),
                        "pct_primees": pourcentage(prime, flt(g.get("ventes_primees")))})

    total = flt(sum(e["total"] for e in employes), PRECISION)
    brut = flt(sum(e["brut"] for e in employes), PRECISION)
    annuelle = flt(sum(e["annuelle"] for e in employes), PRECISION)
    return {
        "annee": annee, "annees": list(range(courante, PREMIERE_ANNEE - 1, -1)),
        "currency": frappe.get_cached_value("Company", frappe.defaults.get_global_default("company"),
                                            "default_currency") or "TND",
        "regles": _regles(config), "regles_depuis": depuis_reel if regles_a_venir else None, "comme_si": comme_si,
        "construction_depuis": depuis_construction if construction_a_venir else None,
        "comme_si_possible": regles_a_venir or construction_a_venir,
        "cout_machines": flt(sum(m["part"] for m in livrees if m["trimestre"]), PRECISION),
        "taux_vente": config["taux_vente"], "taux_mo": config["taux_mo"],
        "employes": employes, "non_listes": non_listes, "groupes": groupes,
        "total": {
            "ventes_ht": ventes_ht, "ventes_ht_e": ventes_ht_e,
            "ventes_primees": flt(sum(e["ventes_ht"] for e in employes), PRECISION),
            "prime_ventes": flt(sum(e["prime_ventes"] for e in employes), PRECISION),
            "prime_mo": flt(sum(e["prime_mo"] for e in employes), PRECISION),
            "prime_construction": flt(sum(e["prime_construction"] for e in employes), PRECISION),
            "annuelle": annuelle, "brut": brut,
            # Ce que les coefficients des trimestres ont retiré (ou ajouté) au brut.
            "effet_coefficients": flt(total - annuelle - brut, PRECISION),
            "total": total, "verse": flt(sum(e["verse"] for e in employes), PRECISION),
            "pct_ventes": pourcentage(total, ventes_ht), "pct_ventes_e": pourcentage(total, ventes_ht_e),
        },
    }


def ecritures_prime_non_rattachees(annee: int) -> list[dict]:
    """Écritures de caisse de l'année dont la remarque parle de prime et dont une
    partie au moins n'est rattachée à aucun versement. Une écriture peut porter
    la prime de deux vendeurs, ou plus que la prime : on propose le RESTE, que
    l'utilisateur réduit s'il ne prend qu'une part."""
    rattache = defaultdict(float)
    soldees = set()
    for r in frappe.get_all("Prime Versee", filters={"journal_entry": ["is", "set"]},
                            fields=["journal_entry", "montant", "ecriture_soldee"]):
        rattache[r.journal_entry] += flt(r.montant)
        if cint(r.ecriture_soldee):
            # Le reste de l'écriture est une AUTRE prime (hors calcul des ventes) : on ne la repropose pas.
            soldees.add(r.journal_entry)
    rows = frappe.db.sql("""
        SELECT name, posting_date, total_debit AS montant, user_remark
        FROM `tabJournal Entry`
        WHERE docstatus = 1 AND posting_date BETWEEN %s AND %s
          AND LOWER(IFNULL(user_remark, '')) LIKE '%%prime%%'
        ORDER BY posting_date DESC
    """, (f"{annee}-01-01", f"{annee}-12-31"), as_dict=True)
    out = []
    for r in rows:
        deja = flt(rattache.get(r.name), PRECISION)
        restant = flt(flt(r.montant) - deja, PRECISION)
        if restant <= 0.005 or r.name in soldees:
            continue
        out.append({"name": r.name, "date": str(r.posting_date), "montant": flt(r.montant, PRECISION),
                    "deja_rattache": deja, "reste": restant,
                    "remarque": (r.user_remark or "").split("\n")[0]})
    return out


@frappe.whitelist()
def enregistrer_versement(employee, annee, trimestre, montant, date_versement=None,
                          journal_entry=None, remarque=None, name=None, ecriture_soldee=0):
    """Crée (ou met à jour si `name`) un versement de prime."""
    _verifier_acces()
    if trimestre not in TRIMESTRES + (CODE_ANNUELLE,):
        frappe.throw(_("Trimestre invalide : {0}").format(trimestre))
    if flt(montant) <= 0:
        frappe.throw(_("Le montant doit être positif."))
    # Une écriture peut être partagée entre plusieurs versements : le plafond
    # (somme ≤ montant de l'écriture) est vérifié par Prime Versee.validate.
    doc = frappe.get_doc("Prime Versee", name) if name else frappe.new_doc("Prime Versee")
    doc.update({
        "employee": employee, "annee": cint(annee), "trimestre": trimestre,
        "montant": flt(montant, PRECISION),
        "date_versement": date_versement or nowdate(),
        "journal_entry": journal_entry or None, "remarque": remarque,
        "ecriture_soldee": cint(ecriture_soldee) if journal_entry else 0,
    })
    doc.save()
    return doc.name


@frappe.whitelist()
def retirer_machine(bl, item_code, remarque=None):
    """Retire une machine livrée de la prime de construction (« Machines retirées » de Config Prime). La direction."""
    _verifier_acces()
    if not (remarque or "").strip():
        frappe.throw(_("Écrivez pourquoi cette machine ne donne pas de prime."))
    if not frappe.db.exists("Delivery Note Item", {"parent": bl, "item_code": item_code}):
        frappe.throw(_("{0} n'est pas sur le bon de livraison {1}.").format(item_code, bl))
    cfg = frappe.get_doc("Config Prime")
    ligne = next((l for l in cfg.get("machines_retirees") or [] if l.bl == bl and l.item_code == item_code), None) \
        or cfg.append("machines_retirees", {"bl": bl, "item_code": item_code})
    ligne.remarque = remarque.strip()
    ligne.retire_par, ligne.retire_le = None, None              # reposés par la validation : qui, aujourd'hui
    cfg.save()
    return True


@frappe.whitelist()
def compter_retour(commande, remarque=None):
    """Une intervention suivie d'une réparation chez le même client garde QUAND MÊME sa prime (la réparation portait sur
    autre chose…) : ligne de « Interventions comptées quand même » de Config Prime. La direction, avec la raison."""
    _verifier_acces()
    if not (remarque or "").strip():
        frappe.throw(_("Écrivez pourquoi cette intervention garde sa prime."))
    if not frappe.db.exists("Sales Order", commande):
        frappe.throw(_("Commande introuvable : {0}").format(commande))
    cfg = frappe.get_doc("Config Prime")
    ligne = next((l for l in cfg.get("retours_comptes") or [] if l.commande == commande), None) \
        or cfg.append("retours_comptes", {"commande": commande})
    ligne.remarque = remarque.strip()
    ligne.compte_par, ligne.compte_le = None, None              # reposés par la validation : qui, aujourd'hui
    cfg.save()
    return True


@frappe.whitelist()
def ne_plus_compter_retour(commande):
    """L'intervention suivie d'une réparation reperd sa prime (règle du retour)."""
    _verifier_acces()
    cfg = frappe.get_doc("Config Prime")
    reste = [l for l in cfg.get("retours_comptes") or [] if l.commande != commande]
    if len(reste) != len(cfg.get("retours_comptes") or []):
        cfg.set("retours_comptes", reste)
        cfg.save()
    return True


@frappe.whitelist()
def remettre_machine(bl, item_code):
    """La machine compte de nouveau dans la prime de construction."""
    _verifier_acces()
    cfg = frappe.get_doc("Config Prime")
    reste = [l for l in cfg.get("machines_retirees") or [] if not (l.bl == bl and l.item_code == item_code)]
    if len(reste) != len(cfg.get("machines_retirees") or []):
        cfg.set("machines_retirees", reste)
        cfg.save()
    return True


@frappe.whitelist()
def enregistrer_coefficient(employee, annee, trimestre, coefficient, remarque=None):
    """Pose (ou remplace) le coefficient d'un employé pour un trimestre. 100 % = fiche supprimée."""
    _verifier_acces()
    if trimestre not in TRIMESTRES:
        frappe.throw(_("Trimestre invalide : {0}").format(trimestre))
    coef = flt(coefficient)
    if coef < 0 or coef > 100:
        frappe.throw(_("Le coefficient doit être entre 0 et 100 %."))
    existant = frappe.db.get_value("Prime Coefficient", {"employee": employee, "annee": cint(annee),
                                                         "trimestre": trimestre}, ["name", "appreciation"], as_dict=True)
    if coef == 100 and not (remarque or "").strip() and not (existant and (existant.appreciation or "").strip()):
        if existant:
            frappe.delete_doc("Prime Coefficient", existant.name)
        return None
    doc = frappe.get_doc("Prime Coefficient", existant.name) if existant else frappe.new_doc("Prime Coefficient")
    doc.update({"employee": employee, "annee": cint(annee), "trimestre": trimestre,
                "coefficient": coef, "remarque": remarque})
    doc.save()
    return doc.name


@frappe.whitelist()
def enregistrer_appreciation(employee, annee, trimestre, appreciation=None):
    """Commentaire du responsable sous le trimestre (imprimé en rouge dans le PDF).
    Vide, et coefficient à 100 % sans motif : la fiche est supprimée."""
    _verifier_acces()
    if trimestre not in TRIMESTRES:
        frappe.throw(_("Trimestre invalide : {0}").format(trimestre))
    texte = (appreciation or "").strip()
    existant = frappe.db.get_value("Prime Coefficient", {"employee": employee, "annee": cint(annee),
                                                         "trimestre": trimestre},
                                   ["name", "coefficient", "remarque"], as_dict=True)
    if not texte:
        if existant and flt(existant.coefficient) == 100 and not (existant.remarque or "").strip():
            frappe.delete_doc("Prime Coefficient", existant.name)
            return None
        if not existant:
            return None
    doc = frappe.get_doc("Prime Coefficient", existant.name) if existant else frappe.new_doc("Prime Coefficient")
    if not existant:
        doc.update({"employee": employee, "annee": cint(annee), "trimestre": trimestre, "coefficient": 100})
    doc.appreciation = texte
    doc.save()
    return doc.name


def prompt_appreciation(texte: str, employee_name: str, trimestre: str, annee: int, contexte: dict | None = None) -> tuple[str, str]:
    """(system, user) pour reformuler l'appréciation : même fond, même langue, ton
    professionnel et bienveillant, 2 à 4 phrases, sans inventer de chiffre."""
    c = contexte or {}
    system = (
        "Tu aides un responsable d'entreprise (Tunisie, français) à rédiger l'appréciation trimestrielle "
        "d'un employé, imprimée sur son relevé de prime. Reformule le texte fourni : garde exactement le fond "
        "et les faits, améliore la formulation (clair, professionnel, respectueux, direct), corrige "
        "l'orthographe. 2 à 4 phrases, pas de titre, pas de guillemets, pas de liste. N'invente aucun chiffre "
        "ni aucun fait absent du texte. Réponds dans la langue du texte fourni."
    )
    user = (
        f"Employé : {employee_name}. Période : {LIBELLES.get(trimestre, trimestre)} {annee}.\n"
        + (f"Contexte chiffré (à ne citer que s'il est déjà évoqué) : prime brute {c.get('brut')}, "
           f"coefficient {c.get('coefficient')} %, {c.get('commandes')} commandes, {c.get('taches')} tâches.\n" if c else "")
        + f"Texte à reformuler :\n{texte.strip()}"
    )
    return system, user


@frappe.whitelist()
def ameliorer_appreciation(texte, employee, annee, trimestre, contexte=None):
    """Renvoie une reformulation IA du commentaire (OpenAI, mêmes réglages que la LCI)."""
    _verifier_acces()
    texte = (texte or "").strip()
    if len(texte) < 3:
        frappe.throw(_("Écrivez d'abord quelques mots à améliorer."))
    if isinstance(contexte, str):
        contexte = json.loads(contexte or "{}")
    from customization_app.liste_commande_import import _model, _openai_client
    nom = frappe.db.get_value("Employee", employee, "employee_name") or employee
    system, user = prompt_appreciation(texte, nom, trimestre, cint(annee), contexte)
    client = _openai_client()
    params = {"model": _model(), "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": user}]}
    try:
        resp = client.chat.completions.create(temperature=0.4, **params)
    except Exception as e:
        if "temperature" in str(e):
            resp = client.chat.completions.create(**params)
        else:
            raise
    return (resp.choices[0].message.content or "").strip().strip('"')


@frappe.whitelist()
def supprimer_versement(name):
    _verifier_acces()
    frappe.delete_doc("Prime Versee", name)
    return True


# --------------------------------------------------------------------------- PDF par employé

def _detail_employe(annee: int, employee: str) -> dict:
    """Le détail d'UN employé (sans recalculer les autres) : trimestres, versements, commandes."""
    emp = frappe.db.get_value("Employee", employee, ["name", "employee_name", "user_id"], as_dict=True)
    if not emp:
        frappe.throw(_("Employé introuvable : {0}").format(employee))
    debut, fin = periode(annee)
    dernier = trimestre_courant(annee)
    config = _config()
    lignes, taches, mode = _calcul_employe(emp, annee, debut, fin, config)
    machines = _constructions_employe(emp, annee, debut, fin, config)
    versements = _versements(annee, emp.name)
    coefs = {t: c for (e, t), c in _coefficients(annee).items() if e == emp.name}
    return {"employee": emp.name, "employee_name": emp.employee_name, "annee": annee, "mode": mode,
            "taux_vente": config["taux_vente"], "taux_mo": config["taux_mo"], "regles": _regles(config),
            "periode": {"debut": debut, "fin": fin, "libelle": LIBELLES[dernier]},
            "lignes": lignes, "taches": taches, "interventions_mois": interventions_par_mois(taches), "machines": machines, "construction": _ma_construction(config, emp.name), "stock_achats": _stock_achats(config, emp.name, mode, annee),
            "versements": versements,
            **_synthese(lignes, versements, dernier, taches, coefs, _annuelle(emp.name, annee, lignes, config), machines)}


def _phrase_regles_pdf(regles: dict, esc, format_date) -> str:
    """Les nouvelles règles, en une phrase, quand elles ont une date de départ."""
    au_paiement = (f"<br>Prime au paiement (ventes livrées à partir du {format_date(regles['au_paiement_depuis'])}) : chaque "
                   f"paiement compte sa part de la prime au trimestre où il est reçu (jamais avant la livraison) ; ce qui reste "
                   f"dû est affiché à zéro et compte quand il est payé, l'année suivante si le paiement arrive l'année suivante."
                   ) if regles.get("au_paiement_depuis") else ""
    pertes = (f"<br>Vente non payée : une commande dont la perte de non paiement dépasse {flt(regles.get('perte_toleree'), 3):g} DT "
              f"sort de la prime, au trimestre de la perte (pertes passées à partir du {format_date(regles['pertes_depuis'])})."
              ) if regles.get("pertes_depuis") else ""
    pertes = au_paiement + pertes
    if not regles.get("depuis"):
        return pertes
    groupes = ", ".join(esc(g) for g in regles.get("groupes") or [])
    nouveau = (f"{flt(flt(regles.get('taux_nouveau')) * 100, 2):g} % pour un nouveau client pro ({groupes}) pendant "
               f"ses 12 premiers mois ; ") if groupes else ""
    partage = ""
    if flt(regles.get("part_traite")) or flt(regles.get("part_affecte")):
        pc = lambda cle: f"{flt(flt(regles.get(cle)) * 100, 2):g} %"
        partage = (f" ; client d'un autre vendeur : {pc('part_traite')} de la commande pour celui qui l'a traitée "
                   f"({pc('taux_traite')}), {pc('part_affecte')} pour le vendeur du client ({pc('taux_affecte')})")
    return (f"<br>Livraisons à partir du {format_date(regles['depuis'])} : {nouveau}un retour retire sa prime dans le "
            f"trimestre du retour{partage}.") + pertes


def _phrase_construction_pdf(construction: dict | None, format_date) -> str:
    """« · construction de machines : 3 % du HT … » pour l'en-tête du PDF ; rien sans cette prime."""
    if not construction:
        return ""
    depuis = f", livraisons à partir du {format_date(construction['depuis'])}" if construction.get("depuis") else ""
    degression = (f" (à partir des livraisons du {format_date(construction['degression_depuis'])} ; avant : prime entière)"
                  if construction.get("degression_depuis") else "")
    prix = (f" ; sans achat ni fabrication saisis, coût = {flt(flt(construction.get('prix_public')) * 100, 0):g} % du prix "
            f"public HT" if flt(construction.get("prix_public")) else "")
    renfort = " sur lesquelles il était en renfort (une tâche de la commande)" if construction.get("renfort") else ""
    return (f" · construction de machines ({construction.get('role') or 'Construction'}) : "
            f"{flt(flt(construction.get('taux')) * 100, 2):g} % du coût des machines construites chez nous et livrées{renfort}, "
            f"dégressif selon le délai entre la commande et la livraison{degression}{depuis}{prix}")


def _classe_pdf(l: dict) -> str:
    """Couleur d'une ligne de vente du PDF : orange hors règle de paiement, jaune encore en dette."""
    if l.get("retour") or l.get("complement"):
        return ""
    if (l.get("paiement") or {}).get("etat") == "hors":
        return " class=hors"
    return " class=dette" if l.get("dette") else ""


def _jj_mm(jour) -> str:
    """« 09/11 » ; rien sans date."""
    return getdate(jour).strftime("%d/%m") if jour else ""


def _pourcent(part) -> str:
    """0.989 → « 98,9 % »."""
    return f"{flt(flt(part) * 100, 1):g} %".replace(".", ",")


def _type_pdf(l: dict, esc) -> str:
    badges = []
    if l.get("retour"):
        badges.append("<span class=badge>Perte de non paiement</span>" if l.get("type") == "Perte" else "<span class=badge>Retour</span>")
    elif l.get("type"):
        badges.append(f"<span class=badge>{esc(l['type'])}</span>")
    pp = None if l.get("retour") else l.get("paiement")
    if pp and pp.get("etat") == "hors":
        badges.append("<span class='badge hors'>Hors règle · impayé</span>" if pp.get("motif") == "impaye"
                      else f"<span class='badge hors'>Hors règle · {cint(pp.get('retard'))} j de retard</span>")
    elif pp and pp.get("etat") == "retard":
        badges.append(f"<span class=badge>Payée en retard · {cint(pp.get('retard'))} j</span>")
    if l.get("dette") and not l.get("retour"):
        badges.append(f"<span class='badge dette'>En dette · {flt(l['dette']['montant'], 3):g}</span>")
    att = l.get("attente")
    comp = l.get("complement")
    if comp:
        badges.append(f"<span class=badge>Paiement du {_jj_mm(comp.get('payee_le'))} · {flt(comp.get('montant'), 3):g} DT "
                      f"({_pourcent(comp.get('part'))}) · vente du {_jj_mm(l.get('date_vente'))}</span>")
    elif l.get("part_payee"):
        badges.append(f"<span class=badge>Comptée à {_pourcent(l['part_payee'].get('part'))} (payé ce trimestre)</span>")
    if att and att.get("etat") == "reportee":
        badges.append(f"<span class=badge>Reste payé en {cint(att.get('annee'))} : compté cette année-là ({flt(att.get('prime'), 3):g})</span>")
    elif att:
        badges.append(f"<span class=badge>Prime en attente du paiement : {flt(att.get('prime'), 3):g}</span>")
    elif l.get("payee_le") and not l.get("retour") and not comp:
        badges.append("<span class=badge>Comptée au paiement</span>")
    partage = l.get("partage") or {}
    if l.get("nouveau_depuis"):
        badges.append("<span class=badge>Nouveau pro</span>" if partage.get("role")
                      else f"<span class=badge>Nouveau pro {flt(flt(l.get('taux')) * 100, 2):g} %</span>")
    if partage.get("role") == "traite":
        badges.append(f"<span class=badge>Client de {esc(partage.get('avec') or '')} · {flt(flt(l.get('taux')) * 100, 2):g} %</span>")
    elif partage.get("role") == "affecte":
        badges.append(f"<span class=badge>Traité par {esc(partage.get('avec') or '')} · {flt(flt(l.get('taux')) * 100, 2):g} %</span>")
    return " ".join(badges)


MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")


def _texte_stock(s: dict | None, m) -> str:
    """La case « stock du trimestre » du PDF : surplus, manque, solde (et « en cours » tant que le trimestre court)."""
    if not s:
        return ""
    trimestre = "%s–%s" % (libelle_mois(s["debut"][:7]).split(" ")[0], libelle_mois(s["fin_mois"]))
    return "%s%s, %d vérif. : + %s / − %s = <b>%s</b>" % (
        trimestre, " (en cours)" if s.get("en_cours") else "", len(s.get("verifications") or []),
        m(s["surplus"]), m(s["manque"]), m(s["net"]))


def libelle_mois(mois: str) -> str:
    """PURE. « 2027-01 » → « janvier 2027 »."""
    annee, numero = str(mois).split("-")[:2]
    return f"{MOIS[cint(numero) - 1]} {annee}"


def _annuelle_pdf(a: dict | None, m, esc) -> str:
    """Le bloc « Prime de fin d'année » du PDF : montant, tranches, échéancier, versé, reste."""
    if not a:
        return ""
    tranches = " ; ".join(
        f"de {m(x['de'])} à {m(x['a']) if x.get('a') else 'plus'} : {flt(x['taux'], 3):g} % de {m(x['base'])} = {m(x['montant'])}"
        for x in a.get("tranches") or [] if flt(x.get("montant")))
    h = [f"<h2>Prime de fin d'année {a.get('annee') or ''} — calculée à part des trimestres, hors coefficient</h2>",
         f"<div class='muted'>{m(a.get('montant'))} sur {m(a.get('total_ht'))} de "
         f"{esc((a.get('base') or {}).get('libelle') or 'ventes HT')} de l'année"
         f"{(' (barème « ' + esc(a['bareme']) + ' »' + (' : ' + tranches if tranches else '') + ')') if a.get('bareme') else (' (' + tranches + ')' if tranches else '')}."
         f" Montant à ce jour : il est arrêté au 31 décembre.</div>"]
    echeances = a.get("echeancier") or []
    if echeances:
        n = len(echeances)
        h.append(f"<table><thead><tr><th>Paiement{' en une fois' if n == 1 else f' sur {n} mois'}</th><th class='num'>À verser</th>"
                 f"<th class='num'>Versé</th><th class='num'>Reste</th></tr></thead><tbody>")
        for e in echeances:
            h.append(f"<tr><td>{libelle_mois(e['mois'])}</td><td class='num'>{m(e['montant'])}</td>"
                     f"<td class='num'>{m(e.get('verse'))}</td><td class='num'>{m(e.get('reste', e['montant']))}</td></tr>")
        h.append(f"<tr class='tot'><td>Total</td><td class='num'>{m(a.get('montant'))}</td><td class='num'>{m(a.get('verse'))}</td>"
                 f"<td class='num'>{m(a.get('reste', a.get('montant')))}</td></tr></tbody></table>")
    return "".join(h)


def _stock_achats_pdf(d: dict, m, esc, format_date) -> str:
    """La partie « Stock & achats » du PDF : les blocs de chaque trimestre et leurs conditions, les conteneurs reçus,
    le mouvement géré (Hall + Aramex) mois par mois."""
    sa = d.get("stock_achats") or {}
    r = sa.get("regles") or {}
    taches = d.get("taches") or []
    blocs = [t for t in taches if t.get("type") in (PSA.LIGNE_BLOC_STOCK, PSA.LIGNE_BLOC_ACHATS)]
    noms = {PSA.LIGNE_BLOC_STOCK: "Stock", PSA.LIGNE_BLOC_ACHATS: "Achats locaux"}
    h = [f"<h2>Stock &amp; achats — blocs du trimestre (chaque condition tenue vaut un tiers du bloc)</h2>"]
    if r.get("depuis"):
        h.append(f"<div class='muted'>À partir du {format_date(r['depuis'])} : bloc stock {m(r.get('bloc_stock'))} par mois, "
                 f"bloc achats locaux {m(r.get('bloc_achats'))} par mois. Pas de retenue : au pire, un bloc tombe à zéro.</div>")
    if not blocs:
        h.append("<div class='muted'>Aucun trimestre compté sur la période.</div>")
    else:
        h.append("<table><thead><tr><th>Trimestre</th><th>Bloc</th><th>Condition</th><th>Mesure</th><th></th>"
                 "<th class='num'>Bloc plein</th><th class='num'>Prime</th></tr></thead><tbody>")
        for b in blocs:
            conds = b.get("conditions") or []
            for i, c in enumerate(conds):
                tete = (f"<td rowspan='{len(conds)}'>{LIBELLES.get(b['trimestre'], '')}{' (en cours)' if b.get('en_cours') else ''}</td>"
                        f"<td rowspan='{len(conds)}'><b>{noms.get(b['type'])}</b></td>") if i == 0 else ""
                fin = (f"<td rowspan='{len(conds)}' class='num'>{m(b.get('plein'))}</td>"
                       f"<td rowspan='{len(conds)}' class='num'><b>{m(b.get('prime'))}</b></td>") if i == 0 else ""
                h.append(f"<tr>{tete}<td>{esc(c.get('libelle') or '')}</td><td>{esc(c.get('mesure') or '')}</td>"
                         f"<td>{'✔' if c.get('ok') else '✘'}</td>{fin}</tr>")
        h.append("</tbody></table>")
    conteneurs = [t for t in taches if t.get("type") == PSA.LIGNE_CONTENEUR]
    if conteneurs or r.get("conteneur_montant"):
        delais = r.get("delais_conteneur") or []
        h.append(f"<h2>Réception des conteneurs — {m(r.get('conteneur_montant'))} si tout est compté et rangé en "
                 f"{delais[0] if delais else 7} jours ; 50 % jusqu'à {delais[1] if len(delais) > 1 else 10} jours ; "
                 f"20 % jusqu'à {delais[2] if len(delais) > 2 else 14} jours ; au-delà rien</h2>")
        if not conteneurs:
            h.append("<div class='muted'>Aucun conteneur sur la période.</div>")
        else:
            h.append("<table><thead><tr><th>Entré en magasin le</th><th>Compté et rangé le</th><th>Commande / facture</th><th class='num'>Jours</th>"
                     "<th class='num'>Part</th><th class='num'>Montant</th><th class='num'>Prime</th></tr></thead><tbody>")
            for c in conteneurs:
                h.append(f"<tr><td>{format_date(c['arrivee'])}</td><td>{format_date(c['range_le']) if c.get('range_le') else 'pas encore'}</td>"
                         f"<td>{esc(c.get('facture') or '')}</td><td class='num'>{c['jours']}</td>"
                         f"<td class='num'>{flt(c['part_delai'] * 100, 0):g} %{'' if c.get('termine') else ' (à valider)' if c.get('a_valider') else ' (si fini aujourd&#39;hui)'}</td>"
                         f"<td class='num'>{m(c['montant'])}</td><td class='num'><b>{m(c['prime'])}</b></td></tr>")
            h.append("</tbody></table>")
    mv = sa.get("mouvement") or {}
    if mv.get("mois"):
        h.append(f"<h2>Mouvement géré {d.get('annee') or ''} — ventes HT sorties du Hall et commandes Aramex, retours en moins "
                 f"(base de la prime de fin d'année)</h2>")
        h.append("<table><thead><tr><th>Mois</th><th class='num'>Hall</th><th class='num'>Aramex</th><th class='num'>Total</th></tr></thead><tbody>")
        for x in mv["mois"]:
            h.append(f"<tr><td>{libelle_mois(x['mois'])}</td><td class='num'>{m(x['hall'])}</td><td class='num'>{m(x['aramex'])}</td>"
                     f"<td class='num'><b>{m(x['total'])}</b></td></tr>")
        h.append(f"<tr class='tot'><td>Total</td><td class='num'>{m(mv.get('hall'))}</td><td class='num'>{m(mv.get('aramex'))}</td>"
                 f"<td class='num'>{m(mv.get('total'))}</td></tr></tbody></table>")
    return "".join(h)


def _html_pdf(d: dict, devise: str) -> str:
    """Rapport imprimable d'un vendeur : trimestres, versements, commandes prises en compte.
    Rien d'autre (pas la synthèse des autres vendeurs, pas les écritures à rattacher)."""
    from frappe.utils import escape_html as esc, format_date, fmt_money

    def m(v):
        return fmt_money(v, precision=3, currency=None)

    def cls(v):
        return "pos" if flt(v) > 0.0005 else "neg" if flt(v) < -0.0005 else "zero"

    # « Stock & achats » : la colonne de la main-d'œuvre porte ses blocs et ses conteneurs
    stock_achats = d.get("mode") == MODE_STOCK_ACHATS
    mo_lbl, mo_cle, mo_total = (("Prime stock &amp; achats", "calcule_objectifs", "total_objectifs") if stock_achats
                                else ("Prime main-d'œuvre", "calcule_mo", "total_mo"))

    h = [f"""<!doctype html><html><head><meta charset="utf-8"><style>
      body {{ font-family: 'Helvetica', 'Arial', sans-serif; font-size: 10.5px; color: #222; margin: 0; }}
      h1 {{ font-size: 17px; margin: 0 0 2px; }} h2 {{ font-size: 12.5px; margin: 16px 0 6px; border-bottom: 1px solid #999; padding-bottom: 3px; }}
      .sub {{ color: #666; font-size: 10px; margin-bottom: 8px; }}
      table {{ width: 100%; border-collapse: collapse; }} th, td {{ padding: 3px 6px; border-bottom: 1px solid #e3e3e3; }}
      th {{ background: #f1f3f5; text-align: left; font-size: 9.5px; text-transform: uppercase; color: #555; }}
      .num {{ text-align: right; white-space: nowrap; }} .pos {{ color: #1e7e34; font-weight: bold; }} .neg {{ color: #b02a37; font-weight: bold; }}
      .zero {{ color: #888; }} .muted {{ color: #888; }} tr.tot td {{ font-weight: bold; background: #f7f7f7; }}
      tr.trim td {{ background: #eef2f7; font-weight: bold; }} .kpi {{ font-size: 14px; font-weight: bold; }}
      .badge {{ font-size: 8.5px; font-weight: bold; padding: 1px 5px; border: 1px solid #9bb4d8; border-radius: 6px; color: #1f3a5f; }}
      tr.dette td {{ background: #fef9c3; }} .badge.dette {{ border-color: #ca8a04; color: #713f12; }}
      tr.hors td {{ background: #ffedd5; }} .badge.hors {{ border-color: #ea580c; color: #9a3412; }}
      .ferme td {{ color: #aaa; }}
    </style></head><body>
    <h1>Rapport Prime {d['annee']} — {esc(d['employee_name'])}</h1>
    <div class="sub">{esc(d['employee'])} · commandes livrées du {format_date(d['periode']['debut'])} au {format_date(d['periode']['fin'])}
      (fin du {d['periode']['libelle']}) · mode « {esc(d.get('mode', MODE_VENTES))} » · ventes : {flt(d.get('taux_vente', COMMISSION) * 100, 2):g} % du HT éligible (hors main-d'œuvre et livraison)
      · main-d'œuvre : {flt(d.get('taux_mo', COMMISSION) * 100, 2):g} % du HT de main-d'œuvre des tâches réalisées{_phrase_construction_pdf(d.get('construction'), format_date)} · montants en {esc(devise)}
      · édité le {format_date(nowdate())}{_phrase_regles_pdf(d.get('regles') or {}, esc, format_date)}</div>

    <h2>Prime par trimestre</h2>
    <table><thead><tr><th>Trimestre</th><th class="num">Commandes</th><th class="num">Tâches</th><th class="num">Prime ventes</th><th class="num">{mo_lbl}</th><th class="num">Prime construction</th><th class="num">Brut</th><th class="num">Coef.</th><th class="num">Prime retenue</th><th class="num">Versé</th>
      <th class="num">Reste</th><th class="num">Cumul calculé</th><th class="num">Cumul versé</th><th class="num">Cumul reste</th></tr></thead><tbody>"""]
    for t in d["trimestres"]:
        if t["ouvert"]:
            appr = (t.get("appreciation") or "").strip()
            h.append(f"<tr><td>{t['libelle']}</td><td class='num'>{t['commandes']}</td><td class='num'>{t['taches']}</td>"
                     f"<td class='num'>{m(t['calcule_vente'])}</td><td class='num'>{m(t.get(mo_cle))}</td><td class='num'>{m(t.get('calcule_construction'))}</td>"
                     f"<td class='num'>{m(t['brut'])}</td><td class='num'>{flt(t['coefficient'], 2):g} %</td><td class='num'><b>{m(t['calcule'])}</b></td>"
                     f"<td class='num'>{m(t['verse'])}</td><td class='num {cls(t['reste'])}'>{m(t['reste'])}</td>"
                     f"<td class='num'>{m(t['cumul_calcule'])}</td><td class='num'>{m(t['cumul_verse'])}</td>"
                     f"<td class='num {cls(t['cumul_reste'])}'>{m(t['cumul_reste'])}</td></tr>")
            if appr:
                # Sous le trimestre, en rouge : l'appréciation du responsable.
                h.append(f"<tr class='appr'><td colspan='14' style='color:#b02a37;font-style:italic;padding:2px 6px 8px 18px'>"
                         f"Appréciation {t['libelle']} : {esc(appr)}</td></tr>")
        else:
            h.append(f"<tr class='ferme'><td>{t['libelle']} (à venir)</td>" + "<td class='num'>—</td>" * 13 + "</tr>")
    h.append(f"<tr class='tot'><td>Total à ce jour</td><td class='num'>{sum(t['commandes'] for t in d['trimestres'] if t['ouvert'])}</td>"
             f"<td class='num'>{sum(t['taches'] for t in d['trimestres'] if t['ouvert'])}</td>"
             f"<td class='num'>{m(d['total_vente'])}</td><td class='num'>{m(d.get(mo_total))}</td><td class='num'>{m(d.get('total_construction'))}</td>"
             f"<td class='num'>{m(d['total_brut'])}</td><td></td>"
             f"<td class='num'>{m(d['total_calcule'])}</td><td class='num'>{m(d['total_verse'])}</td>"
             f"<td class='num {cls(d['reste'])}'>{m(d['reste'])}</td><td colspan='3' class='muted'>reste à verser = calculé − versé</td></tr>")
    h.append("</tbody></table>")
    h.append(_annuelle_pdf(d.get("annuelle"), m, esc))

    h.append("<h2>Primes versées</h2>")
    if not d["versements"]:
        h.append("<div class='muted'>Aucun versement enregistré.</div>")
    else:
        h.append("<table><thead><tr><th>Date</th><th>Trimestre</th><th class='num'>Montant</th><th>Écriture de caisse</th><th>Remarque</th></tr></thead><tbody>")
        for v in d["versements"]:
            je = esc(v["journal_entry"] or "—") + (" (part)" if cint(v.get("ecriture_soldee")) else "")
            h.append(f"<tr><td>{format_date(v['date_versement'])}</td><td><span class='badge'>{v['trimestre']}</span></td>"
                     f"<td class='num'>{m(v['montant'])}</td><td>{je}</td><td class='muted'>{esc(v['remarque'] or '')}</td></tr>")
        h.append(f"<tr class='tot'><td colspan='2'>Total versé</td><td class='num'>{m(d.get('total_verse_tout', d['total_verse']))}</td><td colspan='2'></td></tr></tbody></table>")

    tout_mo = d.get("taches") or []
    taches = [t for t in tout_mo if (t.get("type") or LIGNE_INTERVENTION) == LIGNE_INTERVENTION]
    if taches or compte_main_oeuvre(d.get("mode", MODE_VENTES)):
        h.append(f"<h2>Main-d'œuvre réalisée — tâches prises en compte ({len(taches)})</h2>")
        if not taches:
            h.append("<div class='muted'>Aucune tâche terminée sur la période.</div>")
        else:
            h.append("<table><thead><tr><th>Commande</th><th>Date cde</th><th>1re tâche</th><th>Client</th><th>Types</th>"
                     "<th class='num'>Tâches</th><th class='num'>HT main-d'œuvre</th><th class='num'>Techniciens</th><th class='num'>Part</th><th class='num'>Prime</th></tr></thead><tbody>")
            groupes = defaultdict(list)
            for t in taches:
                groupes[t["trimestre"] or "hors"].append(t)
            for q in list(TRIMESTRES) + ["hors"]:
                ls = groupes.get(q)
                if not ls:
                    continue
                lib = LIBELLES.get(q, f"Hors {d['annee']} (non comptées)")
                h.append(f"<tr class='trim'><td colspan='6'>{lib} · {len(ls)} commande{'s' if len(ls) > 1 else ''}</td>"
                         f"<td class='num'>{m(sum(t['ht_mo'] for t in ls))}</td><td></td><td class='num'>{m(sum(t['part'] for t in ls))}</td>"
                         f"<td class='num'>{m(sum(t['prime'] for t in ls))}</td></tr>")
                for t in ls:
                    note = ""
                    if t.get("retour") and not t.get("retour_compte"):
                        note = f"<div class='muted'>Retour : réparation le {format_date(t['retour']['jour'])} — prime retirée ({m(t.get('prime_retiree'))})</div>"
                    elif t.get("reprise"):
                        note = f"<div class='muted'>Réparé le {format_date(t['reprise']['jour'])} après {esc(', '.join(t['reprise'].get('de') or []))} : prime pour lui</div>"
                    elif t.get("attente"):
                        note = f"<div class='muted'>En attente du paiement ({m(t.get('dette'))} dû) : {m(t['attente'])}</div>"
                    h.append(f"<tr><td>{esc(t['commande'])}</td><td>{format_date(t['date_commande'])}</td><td>{format_date(t['date_tache'])}</td>"
                             f"<td>{esc(t['client_nom'] or t['client'])}{note}</td><td>{esc(t['types'])}</td><td class='num'>{t['nb_taches']}</td>"
                             f"<td class='num'>{m(t['ht_mo'])}</td><td class='num'>{t['nb_techniciens']}</td><td class='num'>{m(t['part'])}</td>"
                             f"<td class='num'><b>{m(t['prime'])}</b></td></tr>")
            h.append("</tbody></table>")
        mois_mo = [x for x in interventions_par_mois(tout_mo) if x["bonus"] or x["avis"] or x["retours"] or x["attente_n"] or x["stock"]]
        if mois_mo:
            h.append("<h2>Interventions — cadence, retours, avis clients et stock du véhicule, mois par mois</h2>")
            h.append("<table><thead><tr><th>Mois</th><th class='num'>Interventions</th><th class='num'>Jours</th>"
                     "<th class='num'>Au-delà</th><th class='num'>Bonus cadence</th><th class='num'>Retours</th>"
                     "<th>Avis clients</th><th class='num'>Ajustement avis</th><th>Stock du trimestre (prix de vente)</th>"
                     "<th class='num'>Total du mois</th></tr></thead><tbody>")
            for x in mois_mo:
                a = x["avis"] or {}
                avis = (f"{a.get('contents')}/{a.get('reponses')} contents ({_pourcent(flt(a.get('pct')) / 100)})"
                        + (f" × {flt(a.get('coefficient'), 2)}" if a.get("coefficient") is not None else " — trop peu de réponses")) if a else ""
                h.append(f"<tr><td>{libelle_mois(x['mois'])}</td><td class='num'>{x['interventions']}</td><td class='num'>{x['jours_travailles'] or ''}</td>"
                         f"<td class='num'>{x['au_dela'] or ''}</td><td class='num'>{m(x['bonus'])}</td><td class='num'>{x['retours'] or ''}</td>"
                         f"<td>{esc(avis)}</td><td class='num'>{m(x['ajustement'])}</td><td>{_texte_stock(x['stock'], m)}</td>"
                         f"<td class='num'><b>{m(x['total'])}</b></td></tr>")
            h.append("</tbody></table>")

    machines = d.get("machines") or []
    construction_pdf = d.get("construction") or {}
    if machines or d.get("construction"):
        h.append(f"<h2>Construction de machines — machines livrées prises en compte ({len([c for c in machines if not c.get('retour')])})</h2>")
        if not machines:
            h.append("<div class='muted'>Aucune machine construite livrée sur la période.</div>")
        else:
            h.append("<table><thead><tr><th>Bon de livraison</th><th>Commande</th><th>Livraison</th><th>Client</th><th>Machine</th><th class='num'>Qté</th>"
                     "<th class='num'>Coût</th><th class='num'>Délai</th><th class='num'>Coût compté</th><th class='num'>Taux</th><th class='num'>Prime</th></tr></thead><tbody>")
            groupes = defaultdict(list)
            for c in machines:
                groupes[c["trimestre"] or "hors"].append(c)
            for q in list(TRIMESTRES) + ["hors"]:
                ls = groupes.get(q)
                if not ls:
                    continue
                lib = LIBELLES.get(q, f"Hors {d['annee']} (non comptées)")
                h.append(f"<tr class='trim'><td colspan='6'>{lib} · {len(ls)} ligne{'s' if len(ls) > 1 else ''}</td>"
                         f"<td class='num'>{m(sum(c['cout'] for c in ls))}</td><td></td><td class='num'>{m(sum(c['part'] for c in ls))}</td><td></td>"
                         f"<td class='num'>{m(sum(c['prime'] for c in ls))}</td></tr>")
                for c in ls:
                    note = " ↩ retour" if c.get("retour") else " (transformée)" if c.get("transformee") else ""
                    if c.get("cout_manquant"):
                        note += " — coût non enregistré"
                    elif c.get("cout_source") == "prix_public":
                        note += f" — coût estimé : {flt(flt(construction_pdf.get('prix_public')) * 100, 0):g} % du prix public HT"
                    if c.get("retiree"):
                        note += f" — RETIRÉE : {esc((c['retiree'] or {}).get('remarque') or '')}"
                    if c.get("sans_degression"):
                        note += " — délai non appliqué"
                    delai = "sans commande" if c.get("jours") is None else f"{c['jours']} j → {flt(c['part_delai'] * 100, 0):g} %"
                    h.append(f"<tr><td>{esc(c['bl'])}</td><td>{format_date(c['date_commande']) if c.get('date_commande') else '—'}</td>"
                             f"<td>{format_date(c['date'])}</td><td>{esc(c['client_nom'] or c['client'])}</td>"
                             f"<td>{esc(c['item_code'])} — {esc((c['item_name'] or '')[:50])}{note}</td><td class='num'>{flt(c['qty'], 2):g}</td>"
                             f"<td class='num'>{m(c['cout'])}</td><td class='num'>{delai}</td><td class='num'>{m(c['part'])}</td>"
                             f"<td class='num'>{flt(c['taux'] * 100, 2):g} %</td><td class='num'><b>{m(c['prime'])}</b></td></tr>")
            h.append("</tbody></table>")

    if stock_achats:
        h.append(_stock_achats_pdf(d, m, esc, format_date))

    if d["lignes"] or compte_ventes(d.get("mode", MODE_VENTES)):
        h.append(f"<h2>Ventes — commandes prises en compte ({len([l for l in d['lignes'] if not l.get('retour') and not l.get('complement')])})</h2>")
    if not compte_ventes(d.get("mode", MODE_VENTES)) and not d["lignes"]:
        pass
    elif not d["lignes"]:
        h.append("<div class='muted'>Aucune commande livrée sur la période.</div>")
    else:
        h.append("<table><thead><tr><th>Commande</th><th>Date cde</th><th>Livraison</th><th>Client</th><th class='num'>TTC</th>"
                 "<th class='num'>TTC élig.</th><th class='num'>HT</th><th class='num'>HT élig.</th><th class='num'>Prime</th><th>Type</th></tr></thead><tbody>")
        groupes = defaultdict(list)
        for l in d["lignes"]:
            groupes[l["trimestre"] or "hors"].append(l)
        for t in list(TRIMESTRES) + ["hors"]:
            ls = groupes.get(t)
            if not ls:
                continue
            lib = LIBELLES.get(t, f"Hors {d['annee']} (non comptées)")
            tot = {k: sum(l[k] for l in ls) for k in ("ttc", "ttc_e", "ht", "ht_e", "prime")}
            nb_r = len([l for l in ls if l.get("retour")])
            nb_p = len([l for l in ls if l.get("complement")])
            nb_c = len(ls) - nb_r - nb_p
            retours = (f" · {nb_r} retour{'s' if nb_r > 1 else ''}" if nb_r else "") \
                + (f" · {nb_p} paiement{'s' if nb_p > 1 else ''} d'une vente d'avant" if nb_p else "")
            h.append(f"<tr class='trim'><td colspan='4'>{lib} · {nb_c} commande{'s' if nb_c > 1 else ''}{retours}</td>"
                     f"<td class='num'>{m(tot['ttc'])}</td><td class='num'>{m(tot['ttc_e'])}</td><td class='num'>{m(tot['ht'])}</td>"
                     f"<td class='num'>{m(tot['ht_e'])}</td><td class='num'>{m(tot['prime'])}</td><td></td></tr>")
            for l in ls:
                h.append(f"<tr{_classe_pdf(l)}><td>{esc(l['commande'])}{' ↩ ' + esc(l['retour']) if l.get('retour') else ''}</td>"
                         f"<td>{format_date(l['date_commande'])}</td><td>{format_date(l.get('date_vente') if l.get('complement') else l['date_livraison'])}</td>"
                         f"<td>{esc(l['client_nom'] or l['client'])}</td><td class='num'>{m(l['ttc'])}</td><td class='num'>{m(l['ttc_e'])}</td>"
                         f"<td class='num'>{m(l['ht'])}</td><td class='num'>{m(l['ht_e'])}</td><td class='num'><b>{m(l['prime'])}</b></td>"
                         f"<td>{_type_pdf(l, esc)}</td></tr>")
        h.append("</tbody></table>")
    h.append("</body></html>")
    return "".join(h)


@frappe.whitelist()
def telecharger_pdf(annee, employee):
    """PDF d'UN vendeur : trimestres, versements, commandes prises en compte (paysage)."""
    from frappe.utils.pdf import get_pdf

    employee = _employe_autorise(employee)
    if not employee:
        frappe.throw(_("Choisissez un employé."))
    annee = cint(annee) or getdate(nowdate()).year
    d = _detail_employe(annee, employee)
    devise = frappe.get_cached_value("Company", frappe.defaults.get_global_default("company"),
                                     "default_currency") or "TND"
    pdf = get_pdf(_html_pdf(d, devise), options={"orientation": "Landscape", "margin-top": "10mm",
                                                 "margin-bottom": "10mm", "margin-left": "8mm", "margin-right": "8mm"})
    nom = frappe.scrub(d["employee_name"]).replace("_", "-")
    frappe.local.response.filename = f"prime-{annee}-{nom}.pdf"
    frappe.local.response.filecontent = pdf
    frappe.local.response.type = "download"
