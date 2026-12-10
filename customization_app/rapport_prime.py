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
from copy import deepcopy

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from customization_app import prime_stock_achats as PSA
from customization_app import prime_relation_client as PRC
from customization_app import historique_reglements_prime as REG_CYCLES
from customization_app.montants_paiement_prime import total_exigible, montants_commande, expliquer_commande_gratuite
from customization_app.presentation_repartition_prime import repartir as repartir_primes_commandes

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
MODES = (MODE_VENTES, MODE_MO, MODE_LES_DEUX, MODE_EXCLU, MODE_TECHNICIEN, MODE_STOCK_ACHATS, PRC.MODE)
TYPES_OBJECTIFS = PSA.TYPES + PRC.TYPES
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
# Tolérance d'alerte demandée le 09/12/2026 : strictement sous 5 DT,
# un reliquat de règlement ne déclenche plus de contrôle de prime de vente.
SEUIL_ECART_PRIME = 5.0
HEURE_ARRIVEE_DEFAUT = "08:30:00"  # arrivée au magasin le matin (discipline) — son choix à confirmer
TOLERANCE_ARRIVEE_DEFAUT = 15      # minutes : à l'heure jusqu'à 08:45
# Prime de construction de machines (ses demandes du 07/12/2026) : un pourcentage du COÛT des
# machines construites chez nous — bi-osmose, osmoseurs industriels, machines commerciales
# transformées — pour celui qui construit, plus une part pour l'aide aux achats locaux. La prime
# baisse avec le délai entre la commande et la fin de la construction (tâche « Construction » close, à défaut la livraison) : entière jusqu'à 4 jours, 50 % jusqu'à 7,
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
    """PURE. Une seule enveloppe par commande, même avec plusieurs vendeurs affectés.

    Le traitant affecté garde l'enveloppe entière. Sans traitant vendeur, les affectés
    se partagent également l'enveloppe. Sinon, les parts configurées sont plafonnées
    ensemble à 100 %, et la part affectée est répartie entre vendeurs distincts.
    """
    affectes = list(dict.fromkeys(a for a in affectes if a))
    if traitant_vendeur in affectes:
        return (1.0, None, None) if nom == traitant_vendeur else (None, None, None)
    if not affectes:
        return (1.0, None, None) if est_traitant else (None, None, None)
    if not traitant_vendeur:
        return (1.0 / len(affectes), None, None) if nom in affectes else (None, None, None)
    traite, affecte = max(flt(part_traite), 0.0), max(flt(part_affecte), 0.0)
    diviseur = max(traite + affecte, 1.0)
    if est_traitant and nom == traitant_vendeur:
        return traite / diviseur, "traite", ", ".join(affectes)
    if nom in affectes:
        return affecte / diviseur / len(affectes), "affecte", traitant_vendeur
    return None, None, None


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


def _dettes_de_paiement(preuve: dict) -> list[dict]:
    """PURE. Dettes prouvées du lecteur, distinctes de toute réception d'argent."""
    uniques = {}
    for i, entree in enumerate(preuve.get("dettes") or []):
        if flt(entree.get("montant")) <= 0:
            continue
        p = entree.get("preuve") or {}
        # Des références distinctes du même paiement restent additives. Seule
        # une répétition de la même ligne comptable est dédoublonnée.
        cle = (p.get("doctype"), p.get("piece"), p.get("ligne"), p.get("reference_doctype"),
               p.get("reference_name"), entree.get("type")) if p.get("piece") else (i,)
        if cle not in uniques:
            uniques[cle] = entree
    return list(uniques.values())


def _dette_connue_paiement(dette: dict | None, preuve: dict) -> dict | None:
    """PURE. Compléter le stock connu sans compter deux fois la dette Aramex.

    `_dettes_ouvertes` et le lecteur peuvent montrer la même pièce : leur maximum
    est retenu, pas leur somme. Les règlements/retours sont déjà pris en compte
    par leurs lecteurs ; aucune réception n'est déduite une seconde fois ici.
    """
    dettes = _dettes_de_paiement(preuve)
    if not dettes:
        return dict(dette) if dette else None
    resultat = dict(dette or {})
    resultat["montant"] = flt(max(flt(resultat.get("montant")),
                                  sum(flt(d.get("montant")) for d in dettes)), PRECISION)
    resultat["montant_aramex"] = flt(sum(flt(d.get("montant")) for d in dettes
                                          if d.get("type") == "dette_aramex"), PRECISION)
    resultat["pieces"] = sorted(set(resultat.get("pieces") or []) |
                                {d["preuve"]["piece"] for d in dettes if (d.get("preuve") or {}).get("piece")})
    resultat["natures"] = sorted(set(resultat.get("natures") or []) |
                                 {d["libelle"] for d in dettes if d.get("libelle")})
    dates = [str(d["jour"])[:10] for d in dettes if d.get("jour")]
    if resultat.get("depuis"):
        dates.append(str(resultat["depuis"])[:10])
    if dates:
        resultat["depuis"] = min(dates)
    return resultat


def _preuves_paiement_ligne(ligne: dict, preuve: dict) -> None:
    """PURE. Montrer les pièces de dette sans les présenter comme du cash reçu."""
    dettes = _dettes_de_paiement(preuve)
    ligne["preuves_paiement"] = {"reglements": preuve.get("reglements") or [],
                                 "regularisations": preuve.get("regularisations") or [], "dettes": dettes}
    if dettes:
        libelles = list(dict.fromkeys(d.get("libelle") or "Dette connue — non comptée dans la prime" for d in dettes))
        ligne["dette_paiement"] = {"montant": flt(sum(flt(d.get("montant")) for d in dettes), PRECISION),
                                   "libelle": " ; ".join(libelles),
                                   "pieces": [dict(d["preuve"]) for d in dettes if d.get("preuve")]}
    else:
        ligne.pop("dette_paiement", None)


def prime_au_paiement(livree_le, total: float = 0.0, reglements=(), dette: dict | None = None, annee: int | None = None,
                      tolerance: float = PERTE_TOLEREE_DEFAUT, aujourdhui=None, seuil: float = SEUIL_REGLEMENT,
                      details: bool = False) -> dict | None:
    """PURE. Seuls les règlements prouvés rendent leur fraction de prime acquise.

    Une réception avant livraison compte à la livraison. Une date future attend.
    Le solde sans preuve reste à vérifier : l'absence de dette n'est pas une preuve
    de paiement. La dette ouverte connue borne les montants reçus encore valables.
    `reglements` contient aussi les régularisations comptables identifiées par le lecteur.
    """
    if not livree_le:
        return None
    livree_le = getdate(livree_le)
    jour = getdate(aujourdhui or nowdate())
    annee = cint(annee) or livree_le.year
    total = max(flt(total), 0.0)
    if flt((dette or {}).get("montant_aramex")) > 0:
        tolerance = 0.0  # Une somme encore chez Aramex n'est jamais un petit solde payé.
    du_reel = max(flt((dette or {}).get("montant")), 0.0)
    du = du_reel if du_reel > flt(tolerance) else 0.0
    if total <= 0:
        return {"parts": [], "attente": 1.0, "du": flt(du, PRECISION), "prevue_le": None,
                "a_verifier": 0.0, "total_inconnu": True}
    du = min(du, total)
    reste = total - du
    recus, a_venir, prevue, dernier_recu = defaultdict(float), 0.0, None, None
    # Une petite réception explicitement justifiée compte aussi ; le seuil de recherche
    # des anciennes échéances ne doit pas faire disparaître un vrai règlement.
    for j, m in sorted(((getdate(j) if details else max(getdate(j), livree_le)), flt(m))
                       for j, m in reglements or () if j and flt(m) > 0.0005):
        m = min(m, reste)
        if m <= 0.0005:
            break
        reste -= m
        dernier_recu = j
        if j > jour:
            a_venir += m
            prevue = min(prevue or j, j)
        else:
            recus[j] += m
    toleree = 0.0
    if dernier_recu and 0 < du_reel <= flt(tolerance) and 0 < reste <= du_reel + 0.0005:
        toleree = min(reste, du_reel)
        reste -= toleree
        if dernier_recu > jour:
            a_venir += toleree
        else:
            recus[dernier_recu] += toleree
    non_prouve = max(reste, 0.0)
    cle = lambda j: trimestre_de(j) if j.year == annee else j.year
    parts = {}
    for j in sorted(recus):
        if recus[j] <= 0.0005:
            continue
        p = parts.setdefault(cle(j), {"cle": cle(j), "montant": 0.0, "payee_le": None})
        p["montant"] += recus[j]
        p["payee_le"] = str(j)
    attente = du + a_venir + non_prouve
    if not details and attente <= 0.0005 and list(parts) == [cle(livree_le)] and not toleree:
        return None
    return {"parts": [dict(p, part=p["montant"] / total, montant=flt(p["montant"], PRECISION)) for p in parts.values()],
            **({"total": total} if details else {}),
            "attente": attente / total, "du": flt(du, PRECISION), "prevue_le": str(prevue) if prevue else None,
            "a_verifier": flt(non_prouve, PRECISION), "part_a_verifier": non_prouve / total,
            "tolerance_paiement": {"montant": flt(toleree, PRECISION), "jour": str(dernier_recu),
                                   "libelle": "Petit solde de dette connu toléré pour la prime, sans encaissement."} if toleree else None}


def regle_machine(item_group: str | None, item_code: str | None, machines: dict, item_name: str | None = None) -> dict | None:
    """PURE. Cette ligne vendue est-elle une machine construite chez nous ? Rend sa règle
    {"transformee": ne compte que si un reconditionnement l'a produite, "delais": (j100, j50, j20), …}
    ou None. `machines` : {"groupes": {groupe: règle}, "articles": {article: règle},
    "conditionnelles": {groupe: [règle avec "conditions"]}}.
    La ligne la plus précise l'emporte : l'article précis, puis une ligne de son groupe avec conditions
    (débit, mot du nom — la première du tableau qui correspond), puis la ligne du groupe sans condition."""
    articles, groupes = machines.get("articles") or {}, machines.get("groupes") or {}
    if item_code in articles:
        return articles[item_code]
    for regle in (machines.get("conditionnelles") or {}).get(item_group) or []:
        if condition_remplie(regle.get("conditions"), item_code, item_name):
            return regle
    return groupes.get(item_group)


def groupes_des_machines(machines: dict) -> set:
    """PURE. Tous les groupes d'articles qu'une ligne « machines construites » peut prendre (avec ou sans condition)."""
    return set(machines.get("groupes") or ()) | set(machines.get("conditionnelles") or ())


#: 1 m³/h = 264,172 gallons US × 24 h ; 1 L/h = 6,34 GPD.
GPD_PAR_M3H = 6340.13


def debit_gpd(item_code: str | None, item_name: str | None = None) -> float | None:
    """PURE. Le débit d'une machine, en gallons par jour, lu dans son code puis dans sa désignation :
    « Osl-6000GPD », « 1500 GPD », « 6 000 GPD » ; à défaut « 3 m³/h » ou « 250 L/h », convertis.
    None si rien n'est lisible (pas de champ débit sur la fiche article : c'est le nom qui le porte)."""
    nombre = r"(\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+(?:[.,]\d+)?)"
    lire = lambda s: flt(re.sub(r"[ \u00a0\u202f]", "", s).replace(",", "."))
    for texte in (item_code, item_name):
        m = re.search(nombre + r"\s*GPD", texte or "", re.I)
        if m:
            return lire(m.group(1))
    for motif, facteur in ((r"\s*m\s*[³3]\s*/\s*h", GPD_PAR_M3H), (r"\s*l\s*/\s*h", GPD_PAR_M3H / 1000.0)):
        m = re.search(nombre + motif, item_name or "", re.I)
        if m:
            return float(round(lire(m.group(1)) * facteur))
    return None


def _sans_accents(texte: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", texte or "") if unicodedata.category(c) != "Mn").lower()


def condition_remplie(conditions: dict | None, item_code: str | None, item_name: str | None = None) -> bool:
    """PURE. L'article remplit-il les conditions d'une ligne ? {"debit_min", "debit_max" (GPD, bornes comprises),
    "contient" : mots séparés par des virgules — l'un d'eux dans le code ou la désignation, accents et majuscules
    ignorés}. Une borne de débit posée exclut l'article dont le débit ne se lit pas. Aucune condition : vrai."""
    conditions = conditions or {}
    mini, maxi, mots = conditions.get("debit_min"), conditions.get("debit_max"), conditions.get("contient")
    if mini or maxi:
        debit = debit_gpd(item_code, item_name)
        if debit is None or (mini and debit < flt(mini)) or (maxi and debit > flt(maxi)):
            return False
    if mots:
        texte = _sans_accents(f"{item_code or ''} {item_name or ''}")
        if not any(_sans_accents(m.strip()) in texte for m in mots.split(",") if m.strip()):
            return False
    return True


def _nombre_fr(x) -> str:
    """PURE. 6000 → « 6 000 » (espace fine insécable des milliers)."""
    return f"{int(flt(x)):,}".replace(",", "\u202f") if flt(x) == int(flt(x)) else str(flt(x)).replace(".", ",")


def texte_conditions(conditions: dict | None) -> str:
    """PURE. Les conditions d'une ligne en clair : « débit ≥ 6 000 GPD · nom : Vontron » ; vide sans condition."""
    conditions = conditions or {}
    mini, maxi, mots = conditions.get("debit_min"), conditions.get("debit_max"), conditions.get("contient")
    morceaux = []
    if mini and maxi:
        morceaux.append(f"débit {_nombre_fr(mini)} à {_nombre_fr(maxi)} GPD")
    elif mini:
        morceaux.append(f"débit ≥ {_nombre_fr(mini)} GPD")
    elif maxi:
        morceaux.append(f"débit ≤ {_nombre_fr(maxi)} GPD")
    if mots:
        morceaux.append("nom : " + " ou ".join(m.strip() for m in mots.split(",") if m.strip()))
    return " · ".join(morceaux)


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


def jours_de_construction(date_commande, fin=None, livree=None):
    """PURE. Le délai (jours) que mesure la prime de construction. Depuis le 10/12/2026 : de la commande à la FIN de
    la construction (clôture de la tâche « Construction », `fin`) — une machine construite avant la commande (prête en
    stock) compte 0 jour. Sans tâche close (machine d'avant les tâches, ou oubliée) : jusqu'à la livraison, comme
    avant. Sans commande : None (prime entière, voir `part_selon_delai`)."""
    if not date_commande:
        return None
    borne = fin or livree
    if not borne:
        return None
    return max((getdate(borne) - getdate(date_commande)).days, 0)


def constructions_servies(livraisons, constructions) -> dict:
    """PURE. Les machines construites POUR LE STOCK (tâche « Construction » sans commande) servent, une unité chacune,
    les premières livraisons qui les suivent (le jour même compte), pour UN article. `livraisons` [(clé, date,
    quantité)], `constructions` [(date de la transformation, quantité, fin de la tâche, tâche)].
    Rend {clé: (fin, tâche)} — la fin la plus tardive des unités prises par cette livraison."""
    stock = []      # [[quantité restante, fin, tâche]] dans l'ordre des transformations
    evenements = sorted([(str(d), 0, (flt(q), f, t)) for d, q, f, t in constructions if flt(q) > 0]
                        + [(str(d), 1, (cle, flt(q))) for cle, d, q in livraisons if flt(q) > 0],
                        key=lambda e: (e[0], e[1]))
    out = {}
    for _jour, sens, valeur in evenements:
        if sens == 0:
            stock.append([valeur[0], valeur[1], valeur[2]])
            continue
        cle, besoin = valeur
        for lot in stock:
            if besoin <= 0:
                break
            if lot[0] <= 0:
                continue
            pris = min(lot[0], besoin)
            lot[0] -= pris
            besoin -= pris
            ancien = out.get(cle)
            if not ancien or str(lot[1]) > str(ancien[0]):
                out[cle] = (lot[1], lot[2])
    return out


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
    dans = [s for s in suivantes or [] if s.get("status", "Completed") == "Completed"
            and 0 < (getdate(s["jour"]) - d).days <= cint(jours)]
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
        if t.get("type") in TYPES_OBJECTIFS:
            continue                    # blocs « Stock & achats » et conteneurs : leur propre carte
        m = t.get("mois") or str(t.get("date_tache") or "")[:7]
        if not m:
            continue
        e = mois.setdefault(m, {"mois": m, "trimestre": t.get("trimestre"), "commandes": 0, "ht_mo": 0.0, "prime_mo": 0.0,
                                "retours": 0, "retire": 0.0, "attente_n": 0, "attente": 0.0,
                                "a_verifier_n": 0, "a_verifier": 0.0, "interventions": 0,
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
                if (t.get("attente_details") or {}).get("etat") == "a_verifier":
                    e["a_verifier_n"] += 1
                    e["a_verifier"] += flt(t.get("attente"))
                else:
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
        for k in ("ht_mo", "prime_mo", "retire", "attente", "a_verifier", "bonus", "ajustement", "total"):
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
        else (cout_machines, "machines construites")
    if mode in (MODE_STOCK_ACHATS, PRC.MODE):
        base, libelle = 0.0, f"objectifs {mode.lower()}"
    return {"ventes_ht": ventes, "ht_mo": ht_mo, "cout_machines": cout_machines,
            "prime_ventes": synthese["total_vente"], "prime_mo": synthese["total_mo"],
            "prime_construction": synthese.get("total_construction", 0.0),
            "prime_objectifs": synthese.get("total_objectifs", 0.0),
            "deduction_pertes": synthese.get("total_deduction_pertes", 0.0),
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
                "techniciens": {"depuis": None}, "stock_achats": PSA.config(None), "relation_client": PRC.config(None)}
    modes = {l.employee: (l.mode if l.mode in MODES else MODE_VENTES) for l in (cfg.employes or [])}
    # Barème de prime annuelle affecté à chaque employé : {employé: {année de départ: tranches / nom du barème}}.
    paliers, baremes, volumes_bl = defaultdict(dict), defaultdict(dict), defaultdict(dict)
    for p in cfg.get("paliers") or []:
        if p.get("bareme"):
            paliers[p.employee][cint(p.annee)] = tranches_du_bareme(p.bareme)
            baremes[p.employee][cint(p.annee)] = p.bareme
            volumes_bl[p.employee][cint(p.annee)] = bool(cint(p.get("bl_au_cout_sortie")))
    return {"taux_vente": flt(cfg.taux_vente) / 100.0, "taux_mo": flt(cfg.taux_main_oeuvre) / 100.0, "modes": modes,
            "pertes_decision_direction": frappe.db.table_exists("Decision Perte Prime"),
            "depuis": str(cfg.get("date_nouvelles_regles")) if cfg.get("date_nouvelles_regles") else None,
            "taux_nouveau": flt(cfg.get("taux_nouveau_client")) / 100.0,
            "groupes_nouveau": tuple(g.customer_group for g in cfg.get("groupes_nouveau_client") or []),
            "paliers": {e: dict(par_annee) for e, par_annee in paliers.items()},
            "baremes": {e: dict(par_annee) for e, par_annee in baremes.items()},
            "volumes_bl": dict(volumes_bl),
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
            "stock_achats": PSA.config(cfg), "relation_client": PRC.config(cfg)}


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
    machines = {"groupes": {}, "articles": {}, "conditionnelles": {}}
    for i, l in enumerate(cfg.get("machines_construites") or []):
        conditions = {"debit_min": flt(l.get("debit_min")) or None, "debit_max": flt(l.get("debit_max")) or None,
                      "contient": (l.get("nom_contient") or "").strip() or None}
        regle = {"transformee": bool(cint(l.seulement_transformee)),
                 "delais": (cint(l.get("jours_100")), cint(l.get("jours_50")), cint(l.get("jours_20"))),
                 # 10/12/2026 : les photos de fin de construction de cette famille (vide : les 3 habituelles)
                 "photos": [p.strip() for p in (l.get("photos") or "").splitlines() if p.strip()],
                 "ligne": cint(l.get("idx")) or i + 1}
        if l.get("item_code"):
            machines["articles"][l.item_code] = dict(regle, nom=l.item_code)
        elif l.get("item_group") and any(conditions.values()):
            nom = f"{l.item_group} · {texte_conditions(conditions)}"
            machines["conditionnelles"].setdefault(l.item_group, []).append(dict(regle, nom=nom, conditions=conditions))
        elif l.get("item_group"):
            machines["groupes"][l.item_group] = dict(regle, nom=l.item_group)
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
                          ("avis_min_reponses", AVIS_MIN_DEFAUT)) + tuple(PSA.DEFAUTS.items()) + tuple(PRC.DEFAUTS.items()):
        if valeur is not None and meta.has_field(champ) and champ not in deja:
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
        from customization_app.politique_paiement import REGLES_DEFAUT, BASE_PLAFOND_COMPTE_PRO

        cfg = frappe.get_doc("Config Prime")
        if not cfg.get("politique_paiement"):
            for groupe, jours_dette, jours_echeance in REGLES_DEFAUT:
                if frappe.db.exists("Customer Group", groupe):
                    cfg.append("politique_paiement", {"customer_group": groupe,
                                                      "profil_paiement": f"{jours_dette}_{jours_echeance}",
                                                      "jours_dette": BASE_PLAFOND_COMPTE_PRO if groupe == "Compte Pro" else jours_dette,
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
    """Un droit doit être configuré ; un ancien versement conserve sa visibilité seulement."""
    if employee not in config["modes"] and employee in _parts_construction(config):
        return MODE_CONSTRUCTION
    return config["modes"].get(employee, MODE_EXCLU)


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
    if modes.get(employee, MODE_EXCLU) in (MODE_VENTES, MODE_MO, MODE_LES_DEUX, MODE_TECHNICIEN, MODE_STOCK_ACHATS, PRC.MODE):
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
    """Même périmètre : droits configurés, versement ou arrêté de l'année, actifs ou sortis.

    Un salarié sorti reste visible avec ses droits réglés et ses versements. Un
    créateur de commande ou une fiche Sales Person seuls n'ouvrent aucun droit.
    """
    config = config or _config()
    eligibles = {e for e in set(config["modes"]) | set(_parts_construction(config))
                 if a_une_prime(e, config["modes"], _parts_construction(config))}
    historique = ("OR EXISTS (SELECT 1 FROM `tabArrete Prime` ap WHERE ap.employee = e.name AND ap.annee = %(annee)s)"
                  if frappe.db.table_exists("Arrete Prime") else "")
    return frappe.db.sql("""
        SELECT e.name, e.employee_name, e.user_id, e.status,
               EXISTS (SELECT 1 FROM `tabPrime Versee` pv
                       WHERE pv.employee = e.name AND pv.annee = %(annee)s) AS versement_historique
        FROM `tabEmployee` e
        WHERE e.name IN %(config)s
           OR EXISTS (SELECT 1 FROM `tabPrime Versee` pv
                      WHERE pv.employee = e.name AND pv.annee = %(annee)s)
           {historique}
        ORDER BY e.employee_name, e.name
    """.format(historique=historique), {"annee": annee, "config": tuple(sorted(eligibles)) or ("",)}, as_dict=True)


def _clients_de(employee_name: str) -> tuple:
    clients = frappe.db.sql_list("""
        SELECT DISTINCT c.name FROM `tabCustomer` c
        JOIN `tabSales Team` st ON st.parent = c.name AND st.parenttype = 'Customer'
        WHERE st.sales_person = %s
    """, (employee_name,))
    return tuple(clients) or ("",)


def _commandes_livrees(user_id: str, clients: tuple, debut: str, fin: str, depuis: str | None = None,
                       noms: tuple | None = None) -> list[dict]:
    """Une seule première livraison réelle, calculée avant toute borne annuelle.

    Les retours et BL annulés ne créent jamais une livraison. Une commande partielle
    reste visible pour contrôle, mais son assiette complète n'est pas commissionnée.
    La fermeture administrative d'un BL validé ne change pas sa date historique.
    """
    return frappe.db.sql("""
        SELECT so.name, so.owner, so.customer, so.customer_name, so.transaction_date,
               so.delivery_date, so.grand_total, so.rounded_total, so.disable_rounded_total, so.delivery_status,
               so.custom_retour_colis, so.per_delivered,
               liv.date_livraison, liv.ht_livre, liv.ht_eligible_livre,
               CASE WHEN so.delivery_status = 'Fully Delivered' OR so.per_delivered >= 99.999
                         OR (%(depuis)s IS NOT NULL AND EXISTS (
                             SELECT 1 FROM `tabDelivery Note Item` ri JOIN `tabDelivery Note` r ON r.name = ri.parent
                             WHERE ri.against_sales_order = so.name AND r.docstatus = 1 AND r.is_return = 1
                               AND r.posting_date >= %(depuis)s)
                         AND NOT EXISTS (
                             SELECT 1 FROM `tabSales Order Item` soi
                             WHERE soi.parent = so.name AND soi.qty > 0
                               AND IFNULL((SELECT SUM(di.qty) FROM `tabDelivery Note Item` di
                                           JOIN `tabDelivery Note` d ON d.name = di.parent
                                           WHERE di.so_detail = soi.name AND d.docstatus = 1
                                             AND IFNULL(d.is_return, 0) = 0), 0) < soi.qty - 0.000001))
                    THEN 0 ELSE 1 END AS livraison_partielle
        FROM `tabSales Order` so
        INNER JOIN (
            SELECT dni.against_sales_order AS commande, MIN(dn.posting_date) AS date_livraison,
                   SUM(dni.net_amount) AS ht_livre,
                   SUM(IF(dni.item_group IN %(grp)s OR dni.item_code IN %(codes)s, 0, dni.net_amount)) AS ht_eligible_livre
            FROM `tabDelivery Note Item` dni
            INNER JOIN `tabDelivery Note` dn ON dn.name = dni.parent
            WHERE dn.docstatus = 1 AND IFNULL(dn.is_return, 0) = 0
              AND IFNULL(dni.against_sales_order, '') != ''
            GROUP BY dni.against_sales_order
        ) liv ON liv.commande = so.name
        WHERE so.docstatus = 1
          AND (so.owner = %(user)s OR so.customer IN %(clients)s)
          AND liv.date_livraison BETWEEN %(debut)s AND %(fin)s
          {filtre}
        ORDER BY liv.date_livraison, so.name
    """.format(filtre="AND so.name IN %(noms)s" if noms else ""),
        {"user": user_id or "", "clients": clients, "debut": debut, "fin": fin,
         "noms": tuple(noms or ()), "depuis": depuis or None,
         "grp": GROUPES_NON_ELIGIBLES, "codes": CODES_NON_ELIGIBLES}, as_dict=True)


def _retours(user_id: str, clients: tuple, debut: str, fin: str, depuis: str) -> list[dict]:
    """BL de retour validés de la période (et des nouvelles règles), par retour et par commande de
    l'employé, avec leur HT éligible (négatif) et la première livraison de la commande."""
    return frappe.db.sql("""
        SELECT x.retour, x.date_retour, so.name AS commande, so.owner, so.customer, so.customer_name, so.transaction_date,
               so.grand_total, so.rounded_total, so.disable_rounded_total,
               SUM(x.ttc) AS ttc, SUM(x.ht) AS ht, SUM(x.ttc_e) AS ttc_e, SUM(x.ht_e) AS ht_e,
               (SELECT MIN(d.posting_date) FROM `tabDelivery Note Item` di
                  JOIN `tabDelivery Note` d ON d.name = di.parent
                 WHERE di.against_sales_order = so.name AND d.docstatus = 1 AND d.is_return = 0) AS date_livraison
        FROM (
            SELECT r.name AS retour, r.posting_date AS date_retour, ri.amount AS ttc, ri.net_amount AS ht,
                   IF(ri.item_group IN %(grp)s OR ri.item_code IN %(codes)s, 0, ri.amount) AS ttc_e,
                   IF(ri.item_group IN %(grp)s OR ri.item_code IN %(codes)s, 0, ri.net_amount) AS ht_e,
                   COALESCE(NULLIF(ri.against_sales_order, ''),
                            (SELECT IF(COUNT(DISTINCT NULLIF(oi.against_sales_order, '')) = 1,
                                       MAX(NULLIF(oi.against_sales_order, '')), NULL)
                               FROM `tabDelivery Note Item` oi WHERE oi.parent = r.return_against)) AS commande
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


def _retours_a_verifier(user_id: str, clients: tuple, debut: str, fin: str, depuis: str) -> list[dict]:
    """Retours sans commande certaine : visibles et bloquants, jamais affectés par MAX."""
    return frappe.db.sql("""
        SELECT r.name AS retour, r.posting_date AS jour, r.customer AS client, r.customer_name AS client_nom,
               r.return_against AS bl_origine, SUM(ri.net_amount) AS ht_retour
        FROM `tabDelivery Note` r
        JOIN `tabDelivery Note Item` ri ON ri.parent = r.name
        WHERE r.docstatus = 1 AND r.is_return = 1
          AND r.posting_date BETWEEN %(debut)s AND %(fin)s AND r.posting_date >= %(depuis)s
          AND IFNULL(ri.against_sales_order, '') = ''
          AND IF(ri.item_group IN %(grp)s OR ri.item_code IN %(codes)s, 0, 1) = 1
          AND (SELECT COUNT(DISTINCT NULLIF(oi.against_sales_order, ''))
               FROM `tabDelivery Note Item` oi WHERE oi.parent = r.return_against) != 1
          AND (r.customer IN %(clients)s OR EXISTS (
               SELECT 1 FROM `tabDelivery Note Item` oi
               JOIN `tabSales Order` so ON so.name = oi.against_sales_order
               WHERE oi.parent = r.return_against AND so.owner = %(user)s))
        GROUP BY r.name
        ORDER BY r.posting_date, r.name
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
        frappe.flags["_prime_dettes_pieces"] = {}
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
    # Même ventilation que dettes_par_commande, avec la pièce conservée pour retrouver son BL.
    # Aucun paiement n'est redéduit : restant contient déjà le solde GL net et les pertes.
    par_piece = defaultdict(list)
    for e in pieces.values():
        parts = [(c, flt(m)) for c, m in e["parts"] if c and flt(m) > 0]
        total = sum(m for _c, m in parts)
        ratio = min(flt(e["restant"]) / total, 1.0) if total and flt(e["restant"]) > 0 else 0.0
        for commande, montant in parts:
            if ratio:
                par_piece[commande].append({"piece": e["piece"], "montant": montant * ratio,
                                            "jour": e["jour"], "nature": e["nature"]})
    frappe.flags["_prime_dettes_pieces"] = dict(par_piece)
    frappe.flags["_prime_dettes"] = dettes_par_commande(list(pieces.values()))
    return frappe.flags["_prime_dettes"]


def _pieces_dettes_ouvertes() -> dict[str, list]:
    """Composantes du même solde métier, par commande, sans perdre les références de pièces."""
    if "_prime_dettes_pieces" not in frappe.flags:
        frappe.flags.pop("_prime_dettes", None)
        _dettes_ouvertes()
    return frappe.flags.get("_prime_dettes_pieces") or {}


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
    prorata_livraison = bool(quand.get("au_prorata_livraison"))
    if quand.get("tolerance_paiement"):
        ligne["tolerance_paiement"] = dict(quand["tolerance_paiement"])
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
            if principale.get("declencheur"):
                ligne["part_payee"]["declencheur"] = principale["declencheur"]
        if prorata_livraison:
            ligne["payee_le"] = principale["payee_le"]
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
        if p.get("declencheur"):
            l["complement"]["declencheur"] = p["declencheur"]
        for cle in ("part_payee", "attente"):
            l.pop(cle, None)
        if not vente_de_l_annee:
            l["reportee_de"] = getdate(ligne["date_livraison"]).year
        compte_prime += l["prime"]
        compte_ht += l["ht_e"]
        autres.append(l)
    ailleurs = [p for p in quand["parts"] if not isinstance(p["cle"], str) and p["cle"] > annee]
    part_attente = flt(quand["attente"]) + sum(p["part"] for p in ailleurs)
    if (vente_de_l_annee or prorata_livraison) and part_attente > 0.0005:
        incertain = flt(quand.get("part_a_verifier")) > 0.0005 if prorata_livraison else flt(quand.get("a_verifier")) > 0.0005
        ligne["attente"] = {"etat": "a_verifier" if incertain or quand.get("total_inconnu")
                                      else "attente" if flt(quand["attente"]) > 0.0005 else "reportee",
                            "montant_a_verifier": flt(quand.get("a_verifier"), PRECISION),
                            "prime_a_verifier": flt(prime * flt(quand.get("part_a_verifier")), PRECISION),
                            "ht_a_verifier": flt(ht_e * flt(quand.get("part_a_verifier")), PRECISION),
                            "part_a_verifier": flt(quand.get("part_a_verifier")),
                            "du": quand["du"], "prevue_le": quand.get("prevue_le"), "part": part_attente,
                            "prime": flt(prime * part_attente if prorata_livraison else prime - compte_prime, PRECISION),
                            "ht_e": flt(ht_e * part_attente if prorata_livraison else ht_e - compte_ht, PRECISION)}
        if prorata_livraison:
            for motif in ("livraison", "reglement"):
                fraction = flt(quand.get("part_attente_" + motif))
                ligne["attente"]["prime_" + motif] = flt(prime * fraction, PRECISION)
                ligne["attente"]["ht_" + motif] = flt(ht_e * fraction, PRECISION)
        if ailleurs:
            ligne["attente"].update(annee=ailleurs[-1]["cle"], payee_le=ailleurs[-1]["payee_le"])
    return autres


def _ignorer_petits_ecarts(ligne: dict) -> None:
    """PURE. Retirer les petits reliquats des alertes, sans les compter comme reçus.

    Les diagnostics restent consultables. La prime et le HT acquis ne changent
    pas ; seule la fraction incertaine sort des contrôles et de l'attente.
    Une perte, un retour ou une anomalie documentaire restent à contrôler.
    """
    anomalies = ligne.get("a_verifier") or []
    if not anomalies or ligne.get("retour") or ligne.get("perte"):
        return
    codes = {"solde_sans_preuve", "echeancier_sans_preuve"}
    if any(a.get("code") not in codes or a.get("montant") is None or flt(a["montant"]) <= 0
           for a in anomalies):
        return
    # L'échéancier et le solde peuvent décrire le même écart. En revanche,
    # plusieurs écarts d'échéancier se cumulent : 3 + 3 DT n'est pas sous le seuil.
    solde = max((flt(a["montant"]) for a in anomalies if a["code"] == "solde_sans_preuve"), default=0.0)
    echeancier = sum(flt(a["montant"]) for a in anomalies if a["code"] == "echeancier_sans_preuve")
    montant = flt(max(solde, echeancier), PRECISION)
    if not 0 < montant < SEUIL_ECART_PRIME:
        return
    preuves = ligne.get("preuves_paiement") or {}
    recus = (preuves.get("reglements") or []) + (preuves.get("regularisations") or [])
    if not any(r.get("jour") and getdate(r["jour"]) <= getdate(nowdate()) and flt(r.get("montant")) > 0
               for r in recus):
        return  # Une vente entièrement sans règlement n'est pas un petit reliquat.
    attente = ligne.get("attente") or {}
    if attente and (not isinstance(attente, dict) or
                    (attente.get("etat") == "a_verifier" and not flt(attente.get("montant_a_verifier")))):
        return
    ignore = {"montant": montant, "seuil": SEUIL_ECART_PRIME,
              "diagnostics": [dict(a) for a in anomalies], "prime": 0.0, "ht_e": 0.0, "part": 0.0}
    if attente and flt(attente.get("montant_a_verifier")):
        if flt(attente["montant_a_verifier"], PRECISION) >= SEUIL_ECART_PRIME:
            return
        attente = dict(attente)
        for cible, source in (("prime", "prime_a_verifier"), ("ht_e", "ht_a_verifier"), ("part", "part_a_verifier")):
            ignore[cible] = min(max(flt(attente.get(source)), 0.0), max(flt(attente.get(cible)), 0.0))
            restant = max(flt(attente.get(cible)) - ignore[cible], 0.0)
            attente[cible] = restant if cible == "part" else flt(restant, PRECISION)
            attente[source] = 0.0
        attente["montant_a_verifier"] = 0.0
        if attente["part"] <= 0.0000001 and not attente.get("du") and not attente.get("prevue_le") and not attente.get("annee"):
            ligne.pop("attente", None)
        else:
            attente["etat"] = "reportee" if attente.get("annee") and not attente.get("du") and not attente.get("prevue_le") else "attente"
            ligne["attente"] = attente
    ligne["ecart_ignore"] = ignore
    ligne["a_verifier"] = []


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
    pertes_manuelles = bool((config or {}).get("pertes_decision_direction"))
    if pertes_manuelles:
        from customization_app import pertes_prime_lecture, traitement_pertes_prime
        perdues = traitement_pertes_prime.grouper(pertes_prime_lecture.lire(max(str(debut), str(regle_pertes["depuis"])), fin)) \
            if regle_pertes.get("depuis") and str(regle_pertes["depuis"]) <= str(fin) else {}
    else:
        perdues = pertes_par_commande(_pertes(debut, fin, regle_pertes["depuis"]), regle_pertes.get("tolerance")) \
            if regle_pertes.get("depuis") and str(regle_pertes["depuis"]) <= str(fin) else {}
    # … y compris celles livrées avant la période (vente de l'an dernier, perte passée cette année).
    anciennes = [c for c in _commandes_livrees(emp.user_id, clients, "2000-01-01", fin, depuis,
                                               noms=tuple(sorted(set(perdues) - {c.name for c in commandes})))] \
        if set(perdues) - {c.name for c in commandes} else []
    # Prime comptée AU PAIEMENT, pour les ventes livrées à partir de `au_paiement` : chaque paiement compte sa part au
    # trimestre où il est reçu ; ce qui reste dû vaut zéro ; reçu une autre année = compté cette année-là (et donc, ici,
    # la part des ventes des années d'avant payée dans la période).
    au_paiement = (config or {}).get("au_paiement")
    tolerance_dette = regle_pertes.get("tolerance", PERTE_TOLEREE_DEFAUT)
    dettes = dict(_dettes_ouvertes())
    au_fil, reportees, preuves, livraisons = {}, [], {}, {}
    retours_aramex_sans_prime = set()
    if au_paiement and str(au_paiement) <= str(fin):
        from customization_app import politique_paiement as PP
        from customization_app import reglements_prime as REG

        d_avant = _commandes_livrees(emp.user_id, clients, au_paiement, str(frappe.utils.add_days(debut, -1)), depuis) \
            if str(au_paiement) < str(debut) else []
        suivies = list({c.name: c for c in list(commandes) + d_avant + anciennes
                        if c.date_livraison and str(c.date_livraison) >= str(au_paiement)}.values())
        from customization_app.livraisons_prime import lire_commandes as lire_livraisons
        from customization_app.prorata_livraison_prime import combiner
        livraisons = lire_livraisons(tuple(c.name for c in suivies), aujourdhui=nowdate())
        preuves = REG.lire(tuple(sorted({c.name for c in suivies})), tuple(sorted({c.customer for c in suivies})),
                           frappe.utils.add_days(min(getdate(c.date_livraison) for c in suivies), -PP.AVANCE_JOURS)) if suivies else {}
        for c in suivies:
            preuve = preuves.get(c.name) or {}
            dette_connue = _dette_connue_paiement(dettes.get(c.name), preuve)
            if dette_connue:
                dettes[c.name] = dette_connue
            receptions = [] if preuve.get("reconnaissance_bloquee") else [
                (p.get("jour"), p.get("montant_couvert", p.get("montant")))
                for p in (preuve.get("reglements") or []) + (preuve.get("regularisations") or [])]
            suivi = livraisons.get(c.name) or {}
            # Le retour physique total clôt la vente sans encaissement. Garder les BL de
            # retour dans leur période, sans créer de prime à contrôler ni de reprise.
            colis = suivi.get("retours_exclus") or []
            if (c.get("custom_retour_colis") and c.get("per_delivered") == 0 and colis
                    and all(r.get("jour") and r["jour"] <= str(fin) for r in colis)
                    and not any(preuve.get(k) for k in ("reglements", "regularisations", "dettes", "a_verifier", "reconnaissance_bloquee"))
                    and not dettes.get(c.name) and c.name not in perdues):
                retours_aramex_sans_prime.add(c.name)
                for r in colis:
                    if r["jour"] >= str(debut):
                        retours.append(frappe._dict({**c, "commande": c.name, "retour": r["bl"],
                            "date_retour": r["jour"], "retour_aramex": True,
                            "ttc": 0, "ttc_e": 0, "ht": 0, "ht_e": 0}))
                continue
            # Un BL partenaire peut regrouper toute la vente sur une ligne de
            # main-d'œuvre : sa valorisation par ligne de commande est alors
            # incomplète. Ne pas dégrader une livraison complète déjà reconnue.
            proportionnelle = bool(suivi.get("fiable") and suivi.get("fractionnee")
                and flt(suivi.get("total_commande")) > 0
                and (c.get("livraison_partielle") or flt(suivi.get("part_livree")) >= 1 - .0000001))
            r = prime_au_paiement(c.date_livraison, total_exigible(c), receptions, dettes.get(c.name), annee,
                                  tolerance_dette, details=proportionnelle)
            if proportionnelle and r:
                r = combiner(r, suivi, annee)
            if r:
                au_fil[c.name] = r
        reportees = [c for c in d_avant if any(isinstance(p["cle"], str) for p in (au_fil.get(c.name) or {}).get("parts", []))]
    if retours_aramex_sans_prime:
        commandes = [c for c in commandes if c.name not in retours_aramex_sans_prime]
        retours = [r for r in retours if r.commande not in retours_aramex_sans_prime or r.get("retour_aramex")]
    noms = sorted({c.name for c in commandes} | {r.commande for r in retours} | {c.name for c in anciennes} | {c.name for c in reportees})
    equipes = _equipes_de_vente(noms)
    montants = _montants(noms)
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
            "montants_commande": montants_commande(c, m),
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
        ligne = lignes[-1]
        preuve = preuves.get(c.name) or {}
        _preuves_paiement_ligne(ligne, preuve)
        ligne["a_verifier"] = list(preuve.get("a_verifier") or [])
        proportionnelle = bool((au_fil.get(c.name) or {}).get("au_prorata_livraison"))
        if proportionnelle:
            suivi = livraisons[c.name]
            ligne["livraison"] = {"partielle": suivi["part_livree"] < 1 - .0000001,
                "part_livree": suivi["part_livree"], "libelle_base": "Commande livrée en montant",
                "montant_livre": suivi["montant_livre"], "montant_commande": suivi["total_commande"],
                "frais_fixes_exclus": suivi["frais_fixes_exclus"], "base": suivi["base"],
                "evenements": suivi["evenements"], "retours_exclus": suivi["retours_exclus"],
                "informations": suivi["informations"]}
        if c.name in au_fil:
            quand = au_fil[c.name]
            if flt(quand.get("a_verifier")) > 0.0005 or quand.get("total_inconnu"):
                ligne["a_verifier"].append({"code": "solde_sans_preuve", "motif": "Solde sans preuve de règlement attribuable à la commande.",
                                           "montant": quand.get("a_verifier")})
            lignes.extend(_au_fil_des_paiements(ligne, quand, annee))
        if c.get("livraison_partielle") and not proportionnelle:
            # Ne jamais transformer le montant intégral d'une commande partielle en vente acquise.
            ligne["a_verifier"].append({"code": "livraison_partielle", "motif": "Statut de livraison de la commande à vérifier.",
                                       "montant": flt(c.get("ht_eligible_livre"), PRECISION)})
            ligne["livraison"] = {"partielle": True, "ht_livre": flt(c.get("ht_livre"), PRECISION),
                                   "ht_eligible_livre": flt(c.get("ht_eligible_livre"), PRECISION),
                                   "ht_eligible_commande": flt(ht_e, PRECISION)}
            # Tous les compléments de cette vente sont également suspendus.
            for fragment in lignes:
                if fragment.get("commande") == c.name and not fragment.get("retour"):
                    fragment["prime"], fragment["ht_e"] = 0.0, 0.0
                    fragment["a_verifier"] = list(ligne["a_verifier"])
            ligne["attente"] = {"etat": "a_verifier", "prime": flt(prime_de(ht_e, taux_ligne), PRECISION),
                                 "ht_e": flt(ht_e, PRECISION), "part": 1.0, "du": 0.0,
                                 "prime_a_verifier": flt(prime_de(ht_e, taux_ligne), PRECISION),
                                 "montant_a_verifier": flt(total_exigible(c), PRECISION)}
    for r in _retours_a_verifier(emp.user_id, clients, debut, fin, depuis) if depuis else []:
        lignes.append({"commande": "", "retour": r.retour, "date_commande": None,
                       "date_livraison": str(r.jour), "trimestre": trimestre_de(r.jour),
                       "client": r.client, "client_nom": r.client_nom, "ttc": 0.0, "ttc_e": 0.0,
                       "ht": 0.0, "ht_e": 0.0, "prime": 0.0, "taux": 0.0, "part": 0.0,
                       "partage": None, "nouveau_depuis": None, "type": "Retour",
                       "a_verifier": [{"code": "retour_sans_commande_certaine",
                                      "motif": "Retour sans rattachement certain à une commande : reprise de prime à vérifier.",
                                      "montant": flt(r.ht_retour, PRECISION),
                                      "preuves": [{"retour": r.retour, "bl_origine": r.bl_origine}]}]})
    for r in retours:
        part, role, avec = part_de(r.commande, r.owner, r.customer, r.date_livraison)
        if part is None or (not flt(r.ht_e) and not r.get("retour_aramex")):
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
            "montants_commande": montants_commande(r, montants.get(r.commande)),
            "taux": taux_ligne,
            "part": part,
            "partage": {"role": role, "avec": avec} if role else None,
            "nouveau_depuis": str(nouveau) if nouveau else None,
            "type": "Retour Aramex" if r.get("retour_aramex") else "Retour",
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
            if pertes_manuelles:
                if part is None:
                    continue
                taux_ligne, nouveau = taux_de(c.customer, c.date_livraison)
                taux_ligne *= part
                # La décision peut viser une vente d'une année précédente. Conserver
                # séparément sa prime antérieure ; aucune reprise n'est automatique.
                prime_anterieure = 0.0
                if getdate(c.date_livraison).year < annee:
                    if not au_paiement or str(c.date_livraison) < str(au_paiement):
                        coef_avant = _coefficients(getdate(c.date_livraison).year).get(
                            (emp.name, trimestre_de(c.date_livraison)), {}).get("coefficient", 100)
                        prime_anterieure = applique_coefficient(prime_de(ht_e, taux_ligne), coef_avant)
                    else:
                        preuve = preuves.get(c.name) or {}
                        recus = [] if preuve.get("reconnaissance_bloquee") else [
                            (p.get("jour"), p.get("montant_couvert", p.get("montant"))) for p in
                            (preuve.get("reglements") or []) + (preuve.get("regularisations") or [])]
                        prorata_anterieur = bool((au_fil.get(c.name) or {}).get("au_prorata_livraison"))
                        for ancienne_annee in range(getdate(c.date_livraison).year, annee):
                            anciens = prime_au_paiement(c.date_livraison, total_exigible(c), recus, None,
                                ancienne_annee, tolerance_dette, aujourdhui=f"{ancienne_annee}-12-31",
                                details=prorata_anterieur)
                            if prorata_anterieur and anciens:
                                anciens = combiner(anciens, livraisons[c.name], ancienne_annee)
                            if anciens:
                                coefficients = _coefficients(ancienne_annee)
                                for fraction in anciens["parts"]:
                                    if isinstance(fraction["cle"], str):
                                        coef_avant = coefficients.get((emp.name, fraction["cle"]), {}).get("coefficient", 100)
                                        prime_anterieure += applique_coefficient(prime_de(ht_e * fraction["part"], taux_ligne), coef_avant)
                            elif ancienne_annee == getdate(c.date_livraison).year:
                                coef_avant = _coefficients(ancienne_annee).get((emp.name, trimestre_de(c.date_livraison)), {}).get("coefficient", 100)
                                prime_anterieure += applique_coefficient(prime_de(ht_e, taux_ligne), coef_avant)
                    # Les retours de l'année figurent déjà dans `lignes` : ne
                    # pas les reprendre aussi sur cette prime historique.
                    # Un retour antérieur garde le coefficient de SON trimestre,
                    # qui peut différer de celui de la vente d'origine.
                    if depuis:
                        for retour_avant in _retours(emp.user_id, clients, "2000-01-01", f"{annee - 1}-12-31", depuis):
                            if retour_avant.commande != c.name:
                                continue
                            jour_retour = retour_avant.date_retour
                            coef_retour = _coefficients(getdate(jour_retour).year).get(
                                (emp.name, trimestre_de(jour_retour)), {}).get("coefficient", 100)
                            prime_anterieure += applique_coefficient(prime_de(flt(retour_avant.ht_e), taux_ligne), coef_retour)
                lignes.append({"commande": c.name, "retour": perte["piece"], "perte": perte,
                    "date_commande": str(c.transaction_date), "date_livraison": perte["jour"],
                    "date_vente": str(c.date_livraison or c.delivery_date or c.transaction_date),
                    "trimestre": trimestre_de(perte["jour"]) if getdate(perte["jour"]).year == annee else None,
                    "client": c.customer, "client_nom": c.customer_name,
                    "ttc": 0.0, "ttc_e": 0.0, "ht": 0.0, "ht_e": 0.0, "prime": 0.0,
                    "montants_commande": montants_commande(c, m),
                    "taux": taux_ligne, "part": part, "partage": {"role": role, "avec": avec} if role else None,
                    "nouveau_depuis": str(nouveau) if nouveau else None, "type": "Perte", "a_verifier": [],
                    "ht_eligible_retourne": abs(min(flt(repris.get(c.name)), 0)),
                    "prime_anterieure": flt(prime_anterieure, PRECISION)})
                _preuves_paiement_ligne(lignes[-1], preuves.get(c.name) or {})
                continue
            if part is None or not reste_ht_e or not ht_e:
                continue
            # Une perte n'est jamais une preuve de règlement. Elle ne peut reprendre
            # que la fraction justifiée avant sa date, sans promouvoir le solde inconnu.
            controle_perte = []
            if au_paiement and str(c.date_livraison) >= str(au_paiement):
                preuve = preuves.get(c.name) or {}
                recus = [] if preuve.get("reconnaissance_bloquee") else [
                    (p.get("jour"), p.get("montant_couvert", p.get("montant"))) for p in
                    (preuve.get("reglements") or []) + (preuve.get("regularisations") or [])]
                avant_perte = prime_au_paiement(c.date_livraison, total_exigible(c), recus, None, annee,
                                                tolerance_dette, aujourdhui=perte["jour"])
                part_reconnue = (min(sum(flt(p["part"]) for p in avant_perte["parts"]), 1.0)
                                 if avant_perte else 1.0)
                reste_ht_e *= part_reconnue
                controle_perte = list(preuve.get("a_verifier") or [])
                if avant_perte and (flt(avant_perte.get("a_verifier")) > 0.0005 or avant_perte.get("total_inconnu")):
                    controle_perte.append({"code": "assiette_perte_non_justifiee",
                                           "motif": "Perte : aucune prime n'est reprise sur la fraction de règlement non justifiée.",
                                           "montant": avant_perte.get("a_verifier")})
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
                "a_verifier": controle_perte,
            })
            _preuves_paiement_ligne(lignes[-1], preuves.get(c.name) or {})
    # La direction accorde les petits reliquats de prime avant la reprise des
    # retours : une fraction accordée fait aussi partie de leur assiette.
    from customization_app.prime_verification_toleree import appliquer as accorder_petites_primes
    accorder_petites_primes(lignes)
    parts_accordees = defaultdict(float)
    for ligne in lignes:
        parts_accordees[ligne["commande"]] += flt((ligne.get("prime_accordee_automatiquement") or {}).get("part"))
    # Un retour sur une vente dont une part de la prime attend le paiement ne reprend que sur la part comptée.
    en_attente = {l["commande"]: l["attente"] for l in lignes if l.get("attente") and not l.get("retour")}
    for commande, quand in au_fil.items():
        part_restante = max(flt(quand.get("attente")) - parts_accordees[commande], 0.0)
        if quand.get("au_prorata_livraison") and part_restante > .0000001:
            en_attente.setdefault(commande, {"etat": "attente", "part": part_restante,
                                             "du": quand.get("du", 0), "prevue_le": quand.get("prevue_le")})
    for l in lignes:
        if l.get("retour") and l.get("type") != "Perte" and l["commande"] in en_attente:
            att = en_attente[l["commande"]]
            f = min(max(flt(att.get("part", 1.0)), 0.0), 1.0)
            prime, ht_e = flt(l["prime"] * (1 - f), PRECISION), flt(l["ht_e"] * (1 - f), PRECISION)
            l["attente"] = dict(att, prime=flt(l["prime"] - prime, PRECISION), ht_e=flt(l["ht_e"] - ht_e, PRECISION))
            # Une attente de reprise est propre au retour : ne pas recopier
            # les sous-montants positifs de la vente d'origine.
            for champ in ("prime_livraison", "ht_livraison", "prime_reglement", "ht_reglement",
                          "prime_a_verifier", "ht_a_verifier"):
                l["attente"].pop(champ, None)
            l["prime"], l["ht_e"] = prime, ht_e
    # Politique de paiement (par groupe de clients) : le verdict de chaque vente. MONTRÉ, la prime ne change pas.
    from customization_app import politique_paiement as PP
    from customization_app.presentation_paiement_prime import normaliser

    ventes = [l for l in lignes if not l.get("retour") and not l.get("complement")]
    verdicts = PP.situations([{"commande": l["commande"], "client": l["client"], "livree_le": l["date_livraison"]}
                              for l in ventes if not l.get("perte")])
    for l in ventes:
        l["paiement"] = normaliser(verdicts.get(l["commande"]))
    if pertes_manuelles:
        from customization_app.decision_perte_prime import lire_decisions
        traitement_pertes_prime.attacher(lignes, lire_decisions(emp.name, annee))
    for ligne in lignes:
        expliquer_commande_gratuite(ligne)
        _ignorer_petits_ecarts(ligne)
        ligne["etat_calcul"] = ("bloquee" if ligne.get("blocage_perte") else "a_verifier"
            if ligne.get("a_verifier") else "attente" if ligne.get("attente") else "calculee")
    lignes.sort(key=lambda l: (l["date_livraison"], l["commande"], 1 if l.get("retour") else 0))
    return lignes


def base_annuelle(lignes: list[dict]) -> float:
    """PURE. Ventes HT de l'année comptées pour l'employé : une vente partagée avec un autre
    vendeur compte pour sa part de la commande (75 % / 25 %), pas deux fois en entier."""
    from customization_app.traitement_pertes_prime import base_annuelle as base_avec_pertes
    return base_avec_pertes(lignes)


def _mouvement_stock(config, employee, annee):
    bases = (config.get("volumes_bl") or {}).get(employee, {})
    if bases.get(annee_en_vigueur(bases, annee)):
        return PSA.volume_bl_sortis(annee)
    return PSA.mouvement_gere(f"{annee}-01-01", f"{annee}-12-31", config.get("stock_achats"))


def _annuelle(employee: str, annee: int, lignes: list[dict], config: dict) -> dict | None:
    """Prime annuelle par tranches de l'employé pour l'année, ou None s'il n'en a pas (aucune
    tranche, ou année d'avant son premier barème). Base : HT éligible de l'année — les ventes
    comptées pour sa prime, donc rien pour un employé qui n'est pas payé sur les ventes."""
    tranches = paliers_de_l_annee((config.get("paliers") or {}).get(employee) or {}, annee)
    stock = (config.get("modes") or {}).get(employee) == MODE_STOCK_ACHATS
    sa = config.get("stock_achats") or {}
    grilles = (sa.get("paliers_ecarts") or {}).get(employee, {}) if stock else {}
    grille_stock = grilles.get(annee_en_vigueur(grilles, annee))
    if not tranches and not grille_stock:
        return None
    total = base_annuelle(lignes)
    base = None
    mode = config.get("mode_paliers") or MODE_TRANCHE
    if (config.get("modes") or {}).get(employee) == PRC.MODE:
        depuis = (config.get("relation_client") or {}).get("depuis")
        fin = min(f"{annee}-12-31", nowdate())
        if not depuis or max(depuis, f"{annee}-01-01") > fin:
            return None
        total = PRC.base_annuelle(max(depuis, f"{annee}-01-01"), fin)["total"]
        base = {"libelle": "CA HT livré des entretiens et réparations", "note": "BL validés, retours déduits"}
    if stock and tranches:
        mouvement = _mouvement_stock(config, employee, annee)
        total = mouvement["total"]
        if mouvement.get("bl_au_cout_sortie"):
            mode = MODE_TRANCHE
            base = {"libelle": "BL gérés au coût de sortie", "bl_au_cout_sortie": True,
                    "sorties": mouvement["sorties"], "retours": mouvement["retours"],
                    "note": "Magasin et Hall, retours déduits"}
        else:
            cotes = [n for n, k in (("Hall", "hall"), ("Aramex", "aramex")) if mouvement["regles"][k]]
            base = {"libelle": f"mouvement géré ({' + '.join(cotes) or 'rien'})", "hall": mouvement["hall"],
                    "aramex": mouvement["aramex"], "note": "ventes HT sorties du Hall et commandes Aramex, retours en moins"}
    suivante = prochaine_tranche(total, tranches)
    montant_tranches = prime_annuelle(total, tranches, mode)
    ecarts_stock = PSA.prime_ecarts_stock(employee, annee, grille_stock, montant_tranches) if grille_stock else None
    montant = flt(montant_tranches + flt((ecarts_stock or {}).get("montant")), PRECISION)
    regle = config.get("paiement_annuelle") or PAIEMENT_ANNUELLE_DEFAUT
    return {
        # Payée à part des trimestres, à partir de janvier de l'année suivante.
        "annee": annee, "mois": mois_de_paiement(montant, regle), "echeancier": echeancier_annuelle(montant, annee, regle),
        "regle_paiement": dict(regle),
        "bareme": bareme_de(config, employee, annee),
        **({"montant_tranches": montant_tranches, "ecarts_stock": ecarts_stock} if grille_stock else {}),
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


def _paiement_intervention(ligne: dict, total: float, preuve: dict, dette: dict | None,
                           tolerance: float, aujourdhui=None) -> dict:
    """PURE. L'intervention reste tout-ou-rien, avec les mêmes preuves que les ventes.

    La régularisation restaure le trimestre d'intervention ; ce helper ne déplace
    ni la tâche ni sa prime. Le montant numérique `attente` reste compatible avec
    les vues d'intervention ; `attente_details` distingue dette et vérification.
    """
    _preuves_paiement_ligne(ligne, preuve)
    dette = _dette_connue_paiement(dette, preuve)
    if flt((dette or {}).get("montant_aramex")) > 0:
        tolerance = 0.0
    if not flt(ligne.get("prime")):
        return ligne
    recus = [] if preuve.get("reconnaissance_bloquee") else [
        (p.get("jour"), p.get("montant_couvert", p.get("montant"))) for p in
        (preuve.get("reglements") or []) + (preuve.get("regularisations") or [])]
    quand = prime_au_paiement(ligne["date_tache"], total, recus, dette,
                              getdate(ligne["date_tache"]).year, tolerance, aujourdhui)
    reste_du = flt((dette or {}).get("montant"))
    if quand and quand.get("tolerance_paiement"):
        ligne["tolerance_paiement"] = dict(quand["tolerance_paiement"])
    anomalies = list(preuve.get("a_verifier") or [])
    incertain = bool(preuve.get("reconnaissance_bloquee") or anomalies or
                     (quand and (flt(quand.get("a_verifier")) > 0.0005 or quand.get("total_inconnu"))))
    if incertain and not anomalies:
        anomalies.append({"code": "solde_sans_preuve", "motif": "Règlement complet de l'intervention non justifié.",
                          "montant": (quand or {}).get("a_verifier")})
    if reste_du > tolerance or incertain or (quand and flt(quand.get("attente")) > 0.0005):
        prime = flt(ligne["prime"], PRECISION)
        ligne["attente"], ligne["prime"] = prime, 0.0
        etat = "attente" if reste_du > tolerance else "a_verifier" if incertain else "attente"
        ligne["attente_details"] = {"etat": etat, "prime": prime,
                                    "prime_a_verifier": prime if etat == "a_verifier" else 0.0,
                                    "du": flt(reste_du, PRECISION), "prevue_le": (quand or {}).get("prevue_le")}
        if reste_du > tolerance:
            ligne["dette"] = flt(reste_du, PRECISION)
        ligne["a_verifier"] = anomalies if etat == "a_verifier" else []
        ligne["etat_calcul"] = etat
    else:
        ligne["etat_calcul"] = "calculee"
    return ligne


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
            SELECT t.name AS tache, DATE(t.starts_on) AS jour, t.custom_type_dintervention AS type, t.status,
                   t.commande_client AS commande, t.custom_client AS client
            FROM `tabTache de travail` t
            WHERE t.custom_client IN %(clients)s AND t.status = 'Completed'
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
                par_client[x.client].append({"tache": x.tache, "jour": str(x.jour), "type": x.type,
                                             "commande": x.commande, "status": x.status})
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

    # 2. PAIEMENT : tout-ou-rien, mais jamais sans preuve de réception complète.
    from customization_app import reglements_prime as REG
    from customization_app import politique_paiement as PP

    dettes = _dettes_ouvertes()
    tolerance = flt(tech.get("tolerance"))
    commandes = tuple(sorted({l["commande"] for l in concernees if l.get("commande")}))
    clients_paiement = tuple(sorted({l["client"] for l in concernees if l.get("client")}))
    preuves = REG.lire(commandes, clients_paiement, frappe.utils.add_days(debut_regles, -PP.AVANCE_JOURS)) if commandes else {}
    totaux = {c.name: total_exigible(c) for c in frappe.get_all("Sales Order",
        filters={"name": ["in", list(commandes)], "docstatus": 1},
        fields=["name", "grand_total", "rounded_total", "disable_rounded_total"])} if commandes else {}
    for l in concernees:
        _paiement_intervention(l, totaux.get(l["commande"]), preuves.get(l["commande"]) or {},
                               dettes.get(l["commande"]), tolerance)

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


def _taches_construction_actives() -> bool:
    try:
        return bool(frappe.get_meta("Tache de travail").has_field("construction_finie_le"))
    except Exception:
        return False


def _fins_de_construction(commandes) -> dict:
    """{commande: (fin, tâche)} : la tâche « Construction » close la plus tardive de chaque commande."""
    commandes = tuple(c for c in set(commandes or []) if c)
    if not commandes or not _taches_construction_actives():
        return {}
    out = {}
    for r in frappe.db.sql("""
        SELECT commande_client AS commande, name, construction_finie_le AS fin FROM `tabTache de travail`
        WHERE custom_type_dintervention = 'Construction' AND status = 'Completed'
          AND construction_finie_le IS NOT NULL AND commande_client IN %s
    """, (commandes,), as_dict=True):
        ancien = out.get(r.commande)
        if not ancien or getdate(r.fin) > ancien[0]:
            out[r.commande] = (getdate(r.fin), r.name)
    return out


def _constructions_pour_le_stock(articles, commandes_construites) -> dict[tuple, tuple]:
    """{(bon de livraison, article): (fin, tâche)} : les livraisons servies par une machine construite d'avance (tâche
    « Construction » close, sans commande, transformation rattachée), rapprochées dans l'ordre des dates
    (`constructions_servies`). Les livraisons d'une commande qui a sa propre tâche ne puisent pas dans ce stock."""
    articles = tuple(a for a in set(articles or []) if a)
    if not articles or not _taches_construction_actives():
        return {}
    lots = defaultdict(list)
    for r in frappe.db.sql("""
        SELECT d.item_code, se.posting_date, SUM(d.transfer_qty) AS qte, t.construction_finie_le AS fin, t.name AS tache
        FROM `tabTache de travail` t
        JOIN `tabStock Entry` se ON se.name = t.transformation AND se.docstatus = 1
        JOIN `tabStock Entry Detail` d ON d.parent = se.name
        WHERE t.custom_type_dintervention = 'Construction' AND t.status = 'Completed'
          AND IFNULL(t.commande_client, '') = '' AND t.construction_finie_le IS NOT NULL
          AND d.item_code IN %s AND IFNULL(d.t_warehouse, '') != '' AND IFNULL(d.s_warehouse, '') = ''
        GROUP BY d.item_code, se.name, t.name
    """, (articles,), as_dict=True):
        lots[r.item_code].append((r.posting_date, flt(r.qte), getdate(r.fin), r.tache))
    if not lots:
        return {}
    exclues = tuple(c for c in set(commandes_construites or []) if c) or ("",)
    livrees = defaultdict(list)
    for r in frappe.db.sql("""
        SELECT i.item_code, dn.name AS bl, MIN(dn.posting_date) AS posting_date, SUM(i.qty) AS qte
        FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
        WHERE dn.docstatus = 1 AND dn.is_return = 0 AND i.item_code IN %s
          AND IFNULL(i.against_sales_order, '') NOT IN %s
        GROUP BY i.item_code, dn.name
    """, (tuple(lots), exclues), as_dict=True):
        livrees[r.item_code].append(((r.bl, r.item_code), r.posting_date, flt(r.qte)))
    out = {}
    for article, constructions in lots.items():
        out.update(constructions_servies(livrees.get(article) or [], constructions))
    return out


def _renforts_des_taches(taches) -> dict[str, set]:
    """{tâche: employés en renfort}."""
    taches = tuple(t for t in set(taches or []) if t)
    if not taches:
        return {}
    out = defaultdict(set)
    for r in frappe.db.sql("""SELECT parent, employe FROM `tabTache Renfort`
                              WHERE parenttype = 'Tache de travail' AND parent IN %s""", (taches,), as_dict=True):
        out[r.parent].add(r.employe)
    return dict(out)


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
    sinon un pourcentage du prix public HT) ; `jours` : le délai entre la commande du client et la fin de la
    construction (clôture de la tâche « Construction », 0 pour une machine construite d'avance), à défaut la livraison
    (`jours_de_construction`, `mesure_delai` : tache | stock | livraison) ;
    `part` = coût × part selon le délai (entière pour une livraison d'avant `degression_depuis`), la base de la
    prime de construction ; une machine retirée à la main (`retiree`) reste affichée, à zéro. Rien avant la date de départ. Le groupe est celui de la fiche
    article d'aujourd'hui (celui recopié sur un ancien bon de livraison peut dater d'avant un
    reclassement). Un retour reprend le délai de la livraison d'origine."""
    construction = config.get("construction") or {}
    depuis, machines = construction.get("depuis"), construction.get("machines") or {}
    groupes, articles = tuple(groupes_des_machines(machines)), tuple(machines.get("articles") or ())
    if not depuis or not (groupes or articles) or str(fin) < str(depuis):
        return []
    rows = frappe.db.sql("""
        SELECT dn.name AS bl, dn.posting_date, dn.customer, dn.customer_name, dn.is_return, dn.return_against,
               i.item_code, i.item_name, COALESCE(it.item_group, i.item_group) AS item_group, i.qty,
               COALESCE(it.item_name, i.item_name) AS nom_article,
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
    regles = {id(r): regle_machine(r.item_group, r.item_code, machines, r.nom_article) for r in rows}
    articles = tuple({r.item_code for r in rows if regles[id(r)]})
    couts, prix, tva = _couts_reels(articles), _prix_publics(articles), _tva_des_articles(articles)
    degression_depuis, retirees = construction.get("degression_depuis"), construction.get("retirees") or {}
    part_prix_public = flt(construction.get("prix_public", PRIX_PUBLIC_SANS_COUT_DEFAUT / 100.0))
    proportions = _proportions_transformees(sorted({r.item_code for r in rows if (regles[id(r)] or {}).get("transformee")}))
    # Fin de construction (10/12/2026) : la tâche « Construction » close de la commande, sinon la machine construite
    # d'avance pour le stock qui a servi la livraison ; sans l'une ni l'autre, la livraison (règle d'avant).
    fins = _fins_de_construction({r.commande for r in rows if regles[id(r)]})
    pour_stock = _constructions_pour_le_stock({r.item_code for r in rows if regles[id(r)]}, fins)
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
        fin, tache_construction, mesure = None, None, "livraison"
        if r.commande in fins:
            (fin, tache_construction), mesure = fins[r.commande], "tache"
        elif ((r.return_against if retour else r.bl), r.item_code) in pour_stock:
            (fin, tache_construction), mesure = pour_stock[((r.return_against if retour else r.bl), r.item_code)], "stock"
        jours = jours_de_construction(r.date_commande, fin, livree)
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
            "fin_construction": str(fin) if fin else None, "tache_construction": tache_construction, "mesure_delai": mesure,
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
        # Machine construite d'avance (sans commande sur la tâche) : le renfort de SA tâche de construction.
        par_tache = _renforts_des_taches({m.get("tache_construction") for m in machines if m.get("mesure_delai") == "stock"})
        par_commande = {id(m) for m in PSA.machines_en_renfort(machines, aides, emp.name)}
        machines = [m for m in machines if id(m) in par_commande
                    or (m.get("mesure_delai") == "stock" and emp.name in (par_tache.get(m.get("tache_construction")) or ()))]
    return [{**m, "taux": part["taux"], "prime": prime_de(m["part"], part["taux"]), "renfort": bool(part.get("renfort"))}
            for m in machines]


def _controle_calcul(lignes: list[dict]) -> dict:
    """PURE. Diagnostic séparé des montants calculés, sans assimiler absence de preuve et dette."""
    anomalies = set()
    attente = a_verifier = 0.0
    for i, ligne in enumerate(lignes):
        if ligne.get("blocage_perte"):
            anomalies.add((ligne.get("commande") or str(i), "perte_a_decider"))
        for anomalie in ligne.get("a_verifier") or []:
            anomalies.add((ligne.get("commande") or str(i), anomalie.get("code") or anomalie.get("motif")))
        att = ligne.get("attente_details") or ligne.get("attente") or {}
        if isinstance(att, dict):
            estimation = flt(att.get("prime"))
            incertain = flt(att.get("prime_a_verifier"))
            detail_livraison = "prime_livraison" in att and att.get("etat") != "reportee"
            if att.get("etat") == "a_verifier" and not incertain and not detail_livraison:
                incertain = estimation
            attente += max(flt(att.get("prime_livraison")) + flt(att.get("prime_reglement")), 0.0) if detail_livraison else max(estimation - incertain, 0.0)
            a_verifier += max(incertain, 0.0)
        else:
            attente += max(flt(att), 0.0)
    return {"nb_a_verifier": len(anomalies), "prime_a_verifier": flt(a_verifier, PRECISION),
            "prime_attente": flt(attente, PRECISION)}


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
            if t.get("type") in TYPES_OBJECTIFS:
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
            "controle": _controle_calcul([l for l in lignes + taches + machines if l.get("trimestre") == t]),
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
        "controle": _controle_calcul([l for l in lignes + taches + machines if l.get("trimestre")]),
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


def _synthese_employe(emp: dict, annee: int, lignes: list[dict], versements: list[dict], dernier: str,
                      taches=None, coefs=None, annuelle=None, machines=None, config=None, appliquer_arretes=True) -> dict:
    """Même calcul et mêmes arrêtés explicites pour synthèse, coût, détail et PDF."""
    from customization_app import arrete_prime

    s = _synthese(lignes, versements, dernier, taches, coefs, annuelle, machines)
    config = config or _config()
    if config.get("pertes_decision_direction"):
        from customization_app.traitement_pertes_prime import appliquer
        s = appliquer(lignes, coefs or {}, s)
    if not a_une_prime(emp.name, config["modes"], _parts_construction(config)):
        s["droits_non_configures"] = True
        s["controle"]["nb_a_verifier"] += 1
        s["controle"]["motif"] = "Historique de prime présent, droits de calcul non configurés."
        for trimestre in s["trimestres"]:
            if any(v.get("trimestre") == trimestre["code"] for v in versements):
                trimestre["controle"]["nb_a_verifier"] += 1
                trimestre["controle"]["motif"] = s["controle"]["motif"]
    if s.get("annuelle"):
        s["annuelle"]["controle"] = dict(s["controle"])
    return arrete_prime.appliquer(emp.name, annee, s) if appliquer_arretes else s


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
    elif mode == PRC.MODE:
        taches = PRC.lignes(emp, annee, debut, fin, config.get("relation_client") or PRC.config(None))
    return lignes, taches, mode


def _relation_client(config, emp, mode, annee, taches):
    if mode != PRC.MODE:
        return None
    rc = config.get("relation_client") or PRC.config(None)
    debut, fin = f"{annee}-01-01", min(nowdate(), f"{annee}-12-31")
    apercu = []
    if not rc["depuis"] and debut <= fin:
        mois = (getdate(fin).month - 1) // 3 * 3 + 1
        debut_apercu = f"{annee}-{mois:02d}-01"
        apercu = PRC.lignes(emp, annee, debut_apercu, fin, {**rc, "depuis": debut_apercu})
    debut_base = max(debut, rc["depuis"] or debut)
    base = PRC.base_annuelle(debut_base, fin) if debut_base <= fin else None
    blocs = taches if rc["depuis"] else apercu
    contexte = {"regles": rc, "cases": PRC.cases(), "blocs": blocs, "base": base,
                "simulation": not rc["depuis"], "total": flt(sum(b["prime"] for b in blocs), PRECISION)}
    return {"regles": PRC.regles(rc), "base_annuelle": base,
            "html": frappe.render_template("templates/prime_relation_client.html", contexte)}


def _stock_achats(config: dict, employee: str, mode: str, annee: int) -> dict | None:
    """Pour la carte « Stock & achats » : ses réglages et le mouvement géré de l'année (Hall + Aramex) — que la direction
    voie ce mouvement même avant d'avoir choisi un barème. None pour un autre mode."""
    if mode != MODE_STOCK_ACHATS:
        return None
    sa = config.get("stock_achats") or PSA.config(None)
    debut, fin = f"{annee}-01-01", f"{annee}-12-31"
    return {"regles": PSA.regles(sa), "mouvement": _mouvement_stock(config, employee, annee),
            "reconciliations_stock": PSA.reconciliations_stock_employe(employee, debut, min(fin, nowdate())),
            "indicateurs_stock": PSA.indicateurs_stock_annuels(employee, annee)}


# --------------------------------------------------------------------------- API

@frappe.whitelist()
@REG_CYCLES.avec_cache_cycles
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
        s = _synthese_employe(emp, annee, lignes, par_emp.get(emp.name, []), dernier, taches, coefs_de(emp.name),
                              _annuelle(emp.name, annee, lignes, config), machines, config)
        synthese.append({"employee": emp.name, "employee_name": emp.employee_name, "mode": mode, **s})
        if employee and emp.name == employee:
            detail = {
                "employee": emp.name, "employee_name": emp.employee_name, "mode": mode,
                "relation_client": _relation_client(config, emp, mode, annee, taches),
                "lignes": lignes, "taches": taches, "interventions_mois": interventions_par_mois(taches), "machines": machines, "construction": _ma_construction(config, emp.name), "stock_achats": _stock_achats(config, emp.name, mode, annee),
                "versements": par_emp.get(emp.name, []), **s,
                "repartition_commandes": repartir_primes_commandes(lignes, s["trimestres"], coefs_de(emp.name)),
            }
    if detail:
        detail["reprises_magasin"] = _mesure_reprises_technicien(employee, annee, detail["mode"])
        detail["resume_regles"] = _resume_regles_employe(detail, _regles(config), {"debut": debut, "fin": fin}, config["taux_vente"], config["taux_mo"])
    if employee and detail is None:
        frappe.throw(_("Cet employé n'a ni droit à prime configuré, ni versement, ni arrêté pour cette année."), frappe.ValidationError)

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
        "peut_decider_pertes": bool(config.get("pertes_decision_direction") and frappe.has_permission("Decision Perte Prime", "create")),
        "global": True,
    }


def _resume_regles_employe(detail, regles, periode, taux_vente, taux_mo):
    """Texte de la fiche et de son impression, limité aux droits de la période."""
    lignes = []

    def ajouter(titre, texte, conditions=()):
        lignes.append({"titre": titre, "texte": texte[:1].upper() + texte[1:],
                       "conditions": [t[:1].upper() + t[1:] for t in conditions]})

    def nombre(n):
        return f"{flt(n):,.3f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",")

    def taux(n):
        return f"{nombre(flt(n) * 100)} %"

    def active(date):
        return date and str(date)[:10] <= str(periode["fin"])[:10]

    def depart(date):
        if date and str(date)[:10] > str(periode["debut"])[:10]:
            return f"À partir du {getdate(date):%d/%m/%Y}, "
        return ""

    mode = detail.get("mode")
    if detail.get("droits_non_configures") or mode == MODE_EXCLU:
        ajouter("Droits à confirmer", "Aucune règle de calcul individuelle n’est active pour cette fiche.")
        return lignes

    construction = detail.get("construction") or {}
    if active(construction.get("depuis")):
        texte = f"{taux(construction['taux'])} du coût de chaque machine éligible construite en interne et livrée."
        if construction.get("renfort"):
            texte += " Seules les commandes avec une tâche réalisée en renfort donnent droit à cette prime."
        conditions = []
        if construction.get("prix_public"):
            conditions.append(f"Sans coût d’achat ou de fabrication saisi, le coût estimé vaut {taux(construction['prix_public'])} du prix public HT.")
        degression = construction.get("degression_depuis")
        machines = construction.get("machines") or []
        if machines:
            familles = [m["nom"] + (" (transformation en interne requise)" if m.get("transformee") else "") for m in machines]
            conditions.append("Machines éligibles : " + ", ".join(familles) + ".")
        if degression and not active(degression):
            texte += " Le taux s’applique en entier, quel que soit le délai de livraison."
        elif any(any(m.get("delais") or []) for m in machines):
            conditions.append(depart(degression) + "la part acquise dépend du délai entre la commande et la fin de la construction "
                              "(clôture de la tâche « Construction », à défaut la livraison), selon la famille de machines ; "
                              "machine construite d’avance pour le stock : délai nul.")
        ajouter("Construction de machines", depart(construction["depuis"]) + texte, conditions)

    tech = regles.get("techniciens") or {}
    if compte_ventes(mode):
        conditions = []
        if mode == MODE_TECHNICIEN:
            texte = f"{taux(tech.get('taux_vente', TAUX_VENTE_TECHNICIEN_DEFAUT / 100))} du HT éligible sur les entretiens où toutes les pièces prévues ont été posées."
        else:
            texte = f"{taux(taux_vente)} du HT éligible des ventes, hors main-d’œuvre et livraison."
        if active(regles.get("depuis")):
            debut = depart(regles["depuis"])
            if mode != MODE_TECHNICIEN and regles.get("groupes"):
                conditions.append(f"{debut}nouveau client pro ({', '.join(regles['groupes'])}) : {taux(regles.get('taux_nouveau'))} pendant les 12 premiers mois du premier achat ou de la reprise après plus d’un an.")
            if mode != MODE_TECHNICIEN and (regles.get("part_traite") or regles.get("part_affecte")):
                conditions.append(f"{debut}vente partagée : {taux(regles.get('part_traite'))} de la prime pour la personne qui traite la commande et {taux(regles.get('part_affecte'))} pour le vendeur du client.")
            conditions.append(f"{debut}la part de prime correspondant aux articles retournés est reprise au trimestre du retour.")
        ajouter("Ventes", texte, conditions)
        if active(regles.get("au_paiement_depuis")):
            ajouter("Quand la vente compte", depart(regles["au_paiement_depuis"]) + "la part livrée et réglée compte dans le trimestre où les deux conditions sont réunies. Le reste attend.",
                    ["Livraison partielle : TTC livré ÷ TTC des articles commandés, installation comprise, hors frais fixes.",
                     "Pour un chèque ou une traite, la date de réception est celle du premier enregistrement.",
                     "Si le total de prime à vérifier sur la commande est inférieur à 1 DT et que seule la preuve du règlement reste à contrôler, ce reliquat est accordé automatiquement sur une base connue.",
                     "Un colis Aramex intégralement retourné et confirmé, sans règlement ni litige, donne une prime de 0 DT."])
        else:
            ajouter("Quand la vente compte", "La vente compte au trimestre de sa première livraison.")
        if active(regles.get("pertes_depuis")):
            if regles.get("pertes_decision_direction"):
                choix = ["La direction peut recalculer la prime sur le HT éligible diminué de la perte, annuler la prime de la commande, ou l’annuler et déduire toute la perte du total des primes."]
                if detail.get("annuelle"):
                    choix.append("Seul le premier choix ajoute le HT éligible diminué de la perte à la base annuelle.")
                ajouter("Perte de non-paiement", depart(regles["pertes_depuis"]) + "la prime est bloquée jusqu’à la décision de la direction.", choix)
            else:
                ajouter("Perte de non-paiement", depart(regles["pertes_depuis"]) + f"une perte supérieure à {nombre(regles.get('perte_toleree'))} DT retire la prime au trimestre de la perte.")

    if compte_main_oeuvre(mode):
        conditions = []
        if active(tech.get("depuis")):
            conditions.append(depart(tech["depuis"]) + "la prime d’intervention attend le règlement complet identifié.")
            if tech.get("jours_retour"):
                conditions.append(f"Une réparation chez le même client dans les {tech['jours_retour']} jours retire la prime de l’intervention, sauf décision de la direction.")
            if tech.get("montant"):
                suivant = tech.get("suivant") if tech.get("suivant") is not None else tech["montant"]
                conditions.append(f"Au-delà de {tech['seuil']} clients dans la journée, le premier client supplémentaire rapporte {nombre(tech['montant'])} DT, puis chaque suivant {nombre(suivant)} DT.")
            if tech.get("grille"):
                conditions.append(f"Le coefficient des avis clients s’applique à partir de {tech.get('avis_min')} réponses dans le mois.")
            if tech.get("stock"):
                conditions.append("Les surplus et manques du stock véhicule ajustent la prime du trimestre au prix de vente.")
        ajouter("Main-d’œuvre", f"{taux(taux_mo)} du HT de main-d’œuvre, à partager entre les techniciens ayant réalisé l’intervention. Pour un chef et un renfort, chacun a droit à {taux(taux_mo / 2)} du HT avant ajustements.", conditions)

    stock = (detail.get("stock_achats") or {}).get("regles") or {}
    if stock and mode == MODE_STOCK_ACHATS:
        if active(stock.get("depuis_stock")):
            ajouter("Comptage du stock", depart(stock["depuis_stock"]) + f"jusqu’à {nombre(stock['bloc_stock'])} DT par mois après validation par l’employé désigné.",
                    ["Mensuel : au moins 30 % de la valeur du Magasin. Trimestriel : au moins 70 % en fin de trimestre. Les références les moins récemment vérifiées sont prioritaires.",
                     "Dans les deux cas, le Hall comprend trois zones et cinq références accessoires. Les stocks négatifs sont inclus.",
                     "Décembre 2026 est trimestriel. Dès 2027, le comptage annuel couvre tout le Magasin et le Hall à partir du premier lundi le 10 décembre ou après.",
                     f"Le comptage validé, la perte nette ≤ {nombre(stock['ecart_max'] * 100)} % et les vérifications véhicules ≥ {nombre(stock['verifications_min'] * 100)} % valent chacun un tiers."])
        if active(stock.get("depuis")):
            ajouter("Achats locaux", depart(stock["depuis"]) + f"jusqu’à {nombre(stock['bloc_achats'])} DT par mois, selon les conditions du trimestre, une moitié chacune.",
                    [f"Au plus {nombre(stock['ruptures_max'])} articles en rupture en moyenne (Magasin et Hall à zéro, le soir) : "
                     f"seulement les articles achetés sur le marché local, hors machines osmoseurs et adoucisseurs, sortis au moins "
                     f"{stock.get('rotation_min') or 1} fois dans les {stock['jours_suivi']} derniers jours.",
                     f"Aucune hausse de plus de {nombre(stock['hausse_max'] * 100)} % sur le dernier prix local sans commentaire sur la facture."])
        if active(stock.get("depuis_factures_bl")):
            ajouter("Factures saisies", depart(stock["depuis_factures_bl"]) + f"{nombre(stock['bloc_factures'])} DT par mois, tout ou rien.",
                    [f"Au moins {nombre(stock['saisies_min'] * 100)} % des factures d’achat locales datées du mois saisies avec leur pièce "
                     f"sous {cint(stock['delai_saisie']) * 24} heures, le dimanche ne compte pas. Qui que ce soit qui les saisisse ; "
                     "une facture saisie en retard compte dans le mois de sa date."])
            ajouter("Validation des BL", depart(stock["depuis_factures_bl"]) + (
                        f"jusqu’à {nombre(stock['bloc_bl'])} DT par mois, un tiers par condition." if flt(stock.get("bloc_bl"))
                        else "montant à fixer par la direction : suivi chaque mois, sans paiement pour l’instant."),
                    [f"Au moins {nombre(stock['bl_min'] * 100)} % des BL du Magasin approuvés dans les {nombre(stock['bl_heures'])} heures ouvrées "
                     "(du lundi au samedi, 8 h 30 – 18 h 30), ou avant le début de la tâche de la commande.",
                     f"Au plus {stock['bl_bloques_max']} BL resté plus d’un jour ouvré en attente après son échéance.",
                     "Les sorties exceptionnelles faites par un autre employé vérifiées (Conforme / Écart) dans le jour ouvré."])
        delais = stock.get("delais_conteneur") or []
        conditions = [f"{pct} % jusqu’à {j} jours." for pct, j in zip((100, 50, 20), delais) if j]
        ajouter("Conteneurs", f"Montant de référence de {nombre(stock['conteneur_montant'])} DT par conteneur. La part acquise dépend du délai de comptage et de rangement.", conditions)

    relation = detail.get("relation_client") or {}
    if relation:
        rc = relation["regles"]
        texte, conditions = PRC.resume(rc)
        ajouter(PRC.MODE, (depart(rc["depuis"]) if rc.get("depuis") else "") + texte, conditions)
    annuelle = detail.get("annuelle") or {}
    ecarts = annuelle.get("ecarts_stock")
    if ecarts:
        grille = [f"Jusqu’à {nombre(p['seuil'])} % inclus · {nombre(p['montant'])} DT." for p in ecarts["paliers"]]
        if ecarts.get("precision_stock"):
            ajouter("Prime de précision", "Surplus et manques de quantité s’additionnent au coût du stock. Leur total est rapporté aux BL nets au coût de sortie et au stock restant du Magasin et du Hall.",
                    grille + ["Au-delà du dernier seuil, le bonus vaut zéro.",
                              "Chaque 100 DT de manques confirmés retire en plus 1 DT au prorata. La prime annuelle a un minimum de 0 DT."])
        else:
            ajouter("Prime annuelle de stock", ecarts["libelle"] + " ÷ (coût des BL nets de retours + stock restant du Magasin et du Hall).",
                    grille + ["Au-delà du dernier seuil · 0 DT."])
    if annuelle.get("tranches"):
        base = (annuelle.get("base") or {}).get("libelle") or "ventes HT éligibles de l’année"
        texte = (f"Le taux du palier atteint s’applique à tout le total. Base de calcul : {base}." if annuelle.get("sur_tout_le_total")
                 else f"Calcul par tranches sur la base suivante : {base}.")
        premiere = next((t for t in annuelle["tranches"] if flt(t.get("taux")) > 0), None)
        if premiere:
            texte += f" Premier palier rémunéré à {nombre(premiere['taux'])} % dès {nombre(premiere['de'])} DT."
        ajouter("Prime annuelle", texte)
    return lignes


def _regles(config: dict) -> dict:
    """Les nouvelles règles, pour la phrase d'explication de l'écran et du PDF."""
    return {"depuis": config.get("depuis"), "taux_nouveau": config.get("taux_nouveau"),
            "pertes_decision_direction": bool(config.get("pertes_decision_direction")),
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
    regles = (list((machines.get("groupes") or {}).items())
              + [(r.get("nom") or g, r) for g, liste in (machines.get("conditionnelles") or {}).items() for r in liste]
              + list((machines.get("articles") or {}).items()))
    return [{"nom": r.get("nom") or n, "transformee": r["transformee"], "delais": list(r["delais"])} for n, r in regles]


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


def _mesure_reprises_technicien(employee, annee, mode):
    from customization_app.comportements import activite_reprises, est_technicien

    periodes = activite_reprises(employee, annee)
    if (compte_main_oeuvre(mode) or periodes["annee"]["reprises"]
            or est_technicien(frappe.db.get_value("Employee", employee, "designation"))):
        return periodes
    return None


def _ma_prime(annee: int, employee: str) -> dict:
    """Ce que l'employé voit : SA prime, rien des autres, rien à modifier, pas d'écriture de caisse."""
    d = _detail_employe(annee, employee)
    d["reprises_magasin"] = _mesure_reprises_technicien(employee, annee, d["mode"])
    d["versements"] = [{k: v[k] for k in ("date_versement", "trimestre", "montant")} for v in d["versements"]]
    d["resume_regles"] = _resume_regles_employe(d, d["regles"], d["periode"], d["taux_vente"], d["taux_mo"])
    annee_courante = getdate(nowdate()).year
    resume = {k: v for k, v in d.items() if k not in ("lignes", "taches", "interventions_mois", "machines", "construction", "stock_achats", "relation_client", "versements", "annee",
                                                      "periode", "taux_vente", "taux_mo", "regles", "resume_regles", "reprises_magasin")}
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
@REG_CYCLES.avec_cache_cycles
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
        s = _synthese_employe(emp, annee, lignes, par_emp.get(emp.name, []), "Q4", taches, coefs,
                              _annuelle(emp.name, annee, lignes, config), machines, config, not comme_si)
        calculs.append((emp, lignes, taches, mode, s, machines))

    clients = {l["client"] for _e, lignes, taches, _m, _s, machines in calculs for l in lignes + taches + machines if l.get("client")}
    groupe_de = dict(frappe.get_all("Customer", filters={"name": ["in", list(clients)]},
                                    fields=["name", "customer_group"], as_list=True)) if clients else {}

    employes, non_listes = [], []
    primes_groupes = defaultdict(lambda: defaultdict(float))
    payes_construction = _parts_construction(config)
    for emp, lignes, taches, mode, s, machines in calculs:
        ligne = {"employee": emp.name, "employee_name": emp.employee_name, "mode": mode,
                 "bareme": bareme_de(config, emp.name, annee), "controle": s["controle"],
                 "droits_non_configures": bool(s.get("droits_non_configures")),
                 **cout_employe(lignes, taches, s, mode, machines)}
        employes.append(ligne)
        par_groupe = cout_par_groupe(lignes, taches, groupe_de, machines)
        for nom, g in par_groupe.items():
            for k, v in g.items():
                primes_groupes[nom][k] += v
        objectifs = flt(ligne.get("prime_objectifs"))
        repartition = repartir_par_groupe(par_groupe, ligne["total"] - ligne["annuelle"] - objectifs, ligne["annuelle"])
        for nom, montant in repartition.items():
            primes_groupes[nom]["prime"] += montant
        non_affecte = flt(ligne["total"] - sum(repartition.values()), PRECISION)
        if abs(non_affecte) > 0.0005:
            primes_groupes["Non affecté à un groupe"]["prime"] += non_affecte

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
        "allocation_groupes_estimee": any(any(q.get("validation") for q in c[4].get("trimestres", []))
                                           or (c[4].get("annuelle") or {}).get("validation") for c in calculs),
        "total": {
            "ventes_ht": ventes_ht, "ventes_ht_e": ventes_ht_e,
            "ventes_primees": flt(sum(e["ventes_ht"] for e in employes), PRECISION),
            "prime_ventes": flt(sum(e["prime_ventes"] for e in employes), PRECISION),
            "prime_mo": flt(sum(e["prime_mo"] for e in employes), PRECISION),
            "prime_construction": flt(sum(e["prime_construction"] for e in employes), PRECISION),
            "annuelle": annuelle, "brut": brut,
            "prime_objectifs": flt(sum(e.get("prime_objectifs", 0) for e in employes), PRECISION),
            "controle": {k: flt(sum(e["controle"][k] for e in employes), PRECISION)
                         for k in ("nb_a_verifier", "prime_a_verifier", "prime_attente")},
            # Ce que les coefficients des trimestres ont retiré (ou ajouté) au brut.
            "effet_coefficients": flt(total - annuelle - brut + sum(e.get("deduction_pertes", 0) for e in employes), PRECISION),
            "deduction_pertes": flt(sum(e.get("deduction_pertes", 0) for e in employes), PRECISION),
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

@REG_CYCLES.avec_cache_cycles
def _detail_employe(annee: int, employee: str) -> dict:
    """Le détail d'UN employé (sans recalculer les autres) : trimestres, versements, commandes."""
    emp = frappe.db.get_value("Employee", employee, ["name", "employee_name", "user_id"], as_dict=True)
    if not emp:
        frappe.throw(_("Employé introuvable : {0}").format(employee))
    debut, fin = periode(annee)
    dernier = trimestre_courant(annee)
    config = _config()
    if employee not in {e.name for e in _employes_vendeurs(annee, config)}:
        frappe.throw(_("Cet employé n'a ni droit à prime configuré, ni versement, ni arrêté pour cette année."), frappe.ValidationError)
    lignes, taches, mode = _calcul_employe(emp, annee, debut, fin, config)
    machines = _constructions_employe(emp, annee, debut, fin, config)
    versements = _versements(annee, emp.name)
    coefs = {t: c for (e, t), c in _coefficients(annee).items() if e == emp.name}
    synthese = _synthese_employe(emp, annee, lignes, versements, dernier, taches, coefs,
                               _annuelle(emp.name, annee, lignes, config), machines, config)
    return {"employee": emp.name, "employee_name": emp.employee_name, "annee": annee, "mode": mode,
            "relation_client": _relation_client(config, emp, mode, annee, taches),
            "taux_vente": config["taux_vente"], "taux_mo": config["taux_mo"], "regles": _regles(config),
            "periode": {"debut": debut, "fin": fin, "libelle": LIBELLES[dernier]},
            "lignes": lignes, "taches": taches, "interventions_mois": interventions_par_mois(taches), "machines": machines, "construction": _ma_construction(config, emp.name), "stock_achats": _stock_achats(config, emp.name, mode, annee),
            "versements": versements,
            **synthese,
            "repartition_commandes": repartir_primes_commandes(lignes, synthese["trimestres"], coefs)}


def _contexte_decision_perte(employee, annee, commande):
    """Aperçu serveur d'une décision, sans montant fourni par le navigateur."""
    from customization_app.decision_perte_prime import lire_decisions
    from customization_app import arrete_prime
    from customization_app.traitement_pertes_prime import calcul_reduit, contribution_par_trimestre, attacher

    _verifier_acces()
    annee = cint(annee)
    frappe.flags.pop("_prime_dettes", None)
    frappe.flags.pop("_prime_dettes_pieces", None)
    detail = _detail_employe(annee, employee)
    ligne = next((l for l in detail["lignes"] if l.get("commande") == commande
                  and (l.get("decision_perte") or {}).get("actionnable")), None)
    if not ligne or not ligne.get("trimestre"):
        frappe.throw(_("Aucune perte à décider pour cette commande et cet employé dans l'année sélectionnée."))
    info, perte = ligne["decision_perte"], ligne["perte"]
    trimestre = info.get("trimestre_decision") or ligne["trimestre"]
    coefs = {t: c for (e, t), c in _coefficients(annee).items() if e == employee}
    reduit = calcul_reduit(detail["lignes"], commande, coefs)
    config = _config()
    decisions = lire_decisions(employee, annee)
    actuelle = decisions.get(commande)
    periodes_affectees = {trimestre, CODE_ANNUELLE}
    if actuelle and actuelle.get("trimestre"):
        periodes_affectees.add(actuelle["trimestre"])
    if info.get("bloquee"):
        periodes_affectees.update(q for q, montant in
            contribution_par_trimestre(detail["lignes"], commande, coefs).items() if abs(montant) > .0005)
    autres_lignes = [l for l in detail["lignes"] if l.get("commande") != commande]
    annuelle_avant = _annuelle(employee, annee, autres_lignes, config) or {}
    choix = []
    for code, libelle, deduction, cible, base in (
            ("ht_moins_perte", "Calculer sur HT moins perte",
             info["prime_commande"] - reduit["prime_cible"], reduit["prime_cible"], reduit["base_annuelle"]),
            ("annuler_prime", "Annuler la prime de la commande", info["prime_commande"], 0.0, 0.0),
            ("deduire_perte", "Annuler la prime et déduire toute la perte",
             info["prime_commande"] + perte["montant"], 0.0, 0.0)):
        candidat = deepcopy(detail["lignes"])
        simulation = dict(decisions)
        simulation[commande] = {"decision": code, "source_empreinte": perte["source_empreinte"],
            "deduction_montant": flt(deduction, PRECISION), "prime_cible_montant": flt(cible, PRECISION),
            "base_annuelle_montant": flt(base, PRECISION), "trimestre": trimestre}
        attacher(candidat, simulation)
        # Recalculer toute l'assiette du trimestre : additionner des fractions
        # arrondies peut décaler l'aperçu d'un millime après coefficient.
        resultat = _synthese_employe(frappe._dict(name=employee), annee, candidat,
            detail.get("versements") or [], trimestre_courant(annee), detail.get("taches") or [], coefs,
            _annuelle(employee, annee, candidat, config), detail.get("machines") or [], config)
        annuelle_apres = resultat.get("annuelle") or {}
        apres = next(t["calcule"] for t in resultat["trimestres"] if t["code"] == trimestre)
        effets = []
        for courant, futur in zip(detail["trimestres"], resultat["trimestres"]):
            delta = flt(futur["calcule"] - courant["calcule"], PRECISION)
            if abs(delta) > .0005:
                effets.append({"code": courant["code"], "montant_avant": courant["calcule"],
                               "montant_apres": futur["calcule"], "variation": delta})
                periodes_affectees.add(courant["code"])
        choix.append({"code": code, "libelle": libelle, "deduction": flt(deduction, PRECISION),
                      "montant_avant": flt(apres + deduction, PRECISION), "montant_apres": apres,
                      "total_primes_avant": detail["total_calcule"], "total_primes_apres": resultat["total_calcule"],
                      "variation_totale": flt(resultat["total_calcule"] - detail["total_calcule"], PRECISION),
                      "trimestres": effets,
                      "prime_cible": flt(cible, PRECISION), "base_annuelle": flt(base, PRECISION),
                      "base_annuelle_apres": annuelle_apres.get("total_ht"),
                      "prime_annuelle_apres": annuelle_apres.get("montant")})
    bloques = [{"periode": r["periode"], "name": r["name"]} for r in arrete_prime._actifs(employee, annee)
               if r["periode"] in periodes_affectees]
    return {"employee": employee, "employee_name": detail["employee_name"], "annee": annee,
            "commande": commande, "source_empreinte": perte["source_empreinte"],
            "perte": {"montant": perte["montant"], "jour": perte["jour"], "pieces": perte["justificatifs"]},
            "prime_commande": info["prime_commande"], "prime_anterieure": flt(ligne.get("prime_anterieure")),
            "prime_bloquee": flt(info.get("prime_suspendue")), "total_primes_actuel": detail["total_calcule"],
            "calcul_reduit": reduit,
            "annuelle": {"disponible": bool(annuelle_avant), "base_avant": annuelle_avant.get("total_ht"),
                         "montant_avant": annuelle_avant.get("montant")},
            "trimestre": trimestre, "choix": choix, "decision_actuelle": actuelle,
            "periodes_affectees": sorted(periodes_affectees, key=lambda p: (p == CODE_ANNUELLE, p)), "periodes_bloquees": bloques,
            "prime_annuelle_inchangee": False, "deduction_apres_coefficient": True}


def _phrase_regles_pdf(regles: dict, esc, format_date) -> str:
    """Les nouvelles règles, en une phrase, quand elles ont une date de départ."""
    au_paiement = (f"<br>Prime au prorata des règlements reçus (ventes livrées à partir du {format_date(regles['au_paiement_depuis'])}) : chaque "
                   f"règlement compte sa part de prime au trimestre de sa réception, jamais avant la livraison. Ce qui reste "
                   f"dû reste en attente ; un montant sans justificatif attribuable reste à vérifier. Pour un chèque ou une traite, "
                   f"la réception correspond à son enregistrement initial. Son encaissement en banque ne crée pas une deuxième "
                   f"prime et ne décale pas cette date. Si le règlement précède la livraison, la prime compte à la livraison. "
                   f"Pour une livraison partielle, le pourcentage livré est le montant TTC des articles livrés divisé par "
                   f"le montant TTC des articles de la commande, après remises, installation comprise et hors frais fixes "
                   f"dans les deux montants. La fraction de prime comptée est plafonnée par les règlements prouvés ; "
                   f"le reste attend la livraison ou le règlement. Chaque complément compte lorsque ses deux conditions sont réunies."
                   ) if regles.get("au_paiement_depuis") else ""
    pertes = (f"<br>Vente non payée : une commande dont la perte de non paiement dépasse {flt(regles.get('perte_toleree'), 3):g} DT "
              f"sort de la prime, au trimestre de la perte (pertes passées à partir du {format_date(regles['pertes_depuis'])})."
              ) if regles.get("pertes_depuis") else ""
    if regles.get("pertes_decision_direction"):
        pertes = ("<br>Pertes enregistrées : la direction choisit par commande et par employé entre calculer la prime "
                  "sur le HT éligible moins la perte (minimum zéro), annuler la prime de la commande, "
                  "ou déduire toute la perte du total des primes. Seul le premier choix ajoute le HT éligible "
                  "moins la perte à la base annuelle, selon la part de l'employé. Les autres choix et les pertes "
                  "en attente de décision n'ajoutent aucune base annuelle. Avant décision, toute la prime courante "
                  "de la commande est bloquée et exclue des totaux. L'ajustement confirmé est appliqué après coefficient.")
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
            f"dégressif selon le délai entre la commande et la fin de la construction (à défaut la livraison){degression}{depuis}{prix}")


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
    bloquee = bool(l.get("blocage_perte"))
    octroi = l.get("prime_accordee_automatiquement") or {}
    accord_auto = flt(octroi.get("prime")) > 0
    if bloquee:
        badges.append("<span class=badge>Prime bloquée · décision direction</span>")
    attente_dette = bool(l.get("dette") and (l.get("attente") or {}).get("etat") == "attente" and not l.get("retour"))
    if l.get("sans_prime"):
        badges.append(f"<span class=badge>{esc(l['sans_prime']['motif'])}</span>")
    if l.get("dette_paiement") and not attente_dette:
        dette = l["dette_paiement"]
        valeur = f"{flt(dette['montant'], 3):.3f}" if dette.get("montant") is not None else "À vérifier"
        badges.append(f"<span class='badge dette'>Dette · {valeur} DT</span><br>"
                      + esc(dette.get("libelle") or "Dette chez Aramex — non comptée dans la prime"))
    if l.get("decision_perte"):
        decision = l["decision_perte"]
        badges.append(f"<span class=badge>{esc(decision.get('decision_label') or 'À décider par la direction')} "
                      f"· perte {flt(decision.get('montant'), 3):g} DT</span>")
        if decision.get("actionnable") and flt(decision.get("deduction")):
            ajustement = -flt(decision["deduction"], 3)
            badges.append(f"<span class=badge>Ajustement après coefficient : {ajustement:+g} DT</span>")
        if decision.get("actionnable") and decision.get("decision"):
            badges.append(f"<span class=badge>Base annuelle : {flt(decision.get('base_annuelle_confirmee'), 3):g} DT</span>")
    elif l.get("retour"):
        libelle = {"Perte": "Perte de non paiement", "Retour Aramex": "Retour Aramex"}.get(l.get("type"), "Retour")
        badges.append(f"<span class=badge>{libelle}</span>")
    elif l.get("type"):
        badges.append(f"<span class=badge>{esc(l['type'])}</span>")
    if l.get("tolerance_paiement"):
        badges.append(f"<span class=badge>Solde connu toléré : {flt(l['tolerance_paiement'].get('montant'), 3):g} DT, sans encaissement</span>")
    pp = None if l.get("retour") else l.get("paiement")
    if pp and pp.get("etat") == "hors":
        badges.append("<span class='badge hors'>Hors règle · impayé</span>" if pp.get("motif") == "impaye"
                      else f"<span class='badge hors'>Hors règle · {cint(pp.get('retard'))} j de retard</span>")
    elif pp and pp.get("etat") == "retard":
        badges.append(f"<span class=badge>Payée en retard · {cint(pp.get('retard'))} j</span>")
    if l.get("dette") and not l.get("retour") and not attente_dette:
        badges.append(f"<span class='badge dette'>En dette · {flt(l['dette']['montant'], 3):g}</span>")
    att = l.get("attente")
    comp = None if bloquee or l.get("pertes_liees") or accord_auto else l.get("complement")
    declencheurs = {"livraison": "la livraison", "reglement": "le règlement",
                   "livraison_et_reglement": "la livraison et le règlement", "both": "la livraison et le règlement"}
    if comp:
        if comp.get("declencheur") in declencheurs:
            badges.append(f"<span class=badge>Comptée le {_jj_mm(comp.get('payee_le'))} après "
                          f"{declencheurs[comp['declencheur']]} ({_pourcent(comp.get('part'))}) "
                          f"· vente du {_jj_mm(l.get('date_vente'))}</span>")
        else:
            badges.append(f"<span class=badge>Comptée le {_jj_mm(comp.get('payee_le'))} · règlement retenu {flt(comp.get('montant'), 3):g} DT "
                          f"({_pourcent(comp.get('part'))}) · vente du {_jj_mm(l.get('date_vente'))}</span>")
    elif l.get("part_payee") and not bloquee and not l.get("pertes_liees") and not accord_auto:
        cause = declencheurs.get(l["part_payee"].get("declencheur"))
        precision = "après " + cause if cause else "(règlements retenus ce trimestre)"
        badges.append(f"<span class=badge>Comptée à {_pourcent(l['part_payee'].get('part'))} {precision}</span>")
    if accord_auto:
        badges.append(f"<div class=muted>Prime accordée automatiquement : {flt(octroi['prime'], 3):.3f} DT "
                      "(inférieure à 1 DT)</div>")
    if att and not l.get("retour") and ("prime_livraison" in att or "prime_reglement" in att):
        for cle, libelle in (("prime_livraison", "Prime en attente de livraison"),
                             ("prime_reglement", "Prime en attente de réception du règlement"),
                             ("prime_a_verifier", "Prime à vérifier")):
            if flt(att.get(cle)) > .0005:
                badges.append(f"<span class=badge>{libelle} : {flt(att[cle], 3):g} DT</span>")
        reportee = flt(flt(att.get("prime")) - sum(flt(att.get(cle)) for cle in
                       ("prime_livraison", "prime_reglement", "prime_a_verifier")), 3)
        if reportee > .0005 and att.get("annee"):
            badges.append(f"<span class=badge>Prime comptée en {cint(att['annee'])} : {reportee:g} DT</span>")
    elif att and att.get("etat") == "reportee":
        badges.append(f"<span class=badge>Solde compté en {cint(att.get('annee'))} ({flt(att.get('prime'), 3):g})</span>")
    elif att:
        libelle = "Prime à vérifier" if att.get("etat") == "a_verifier" else "Prime en attente de réception du règlement"
        reste_client = f" · reste client : {flt(l['dette']['montant'], 3):g} DT" if attente_dette else ""
        badges.append(f"<span class=badge>{libelle} : {flt(att.get('prime'), 3):g} DT{reste_client}</span>")
    if l.get("a_verifier"):
        badges.append("<span class=badge>À vérifier : " + esc(" ; ".join(dict.fromkeys(
            a.get("motif") or a.get("code") or "Justificatif à contrôler" for a in l["a_verifier"]))) + "</span>")
    elif not att and l.get("payee_le") and not l.get("retour") and not comp and not bloquee and not l.get("pertes_liees"):
        badges.append(f"<span class=badge>Comptée le {_jj_mm(l.get('payee_le'))}, jamais avant la livraison</span>")
    partage = l.get("partage") or {}
    if l.get("nouveau_depuis"):
        badges.append("<span class=badge>Nouveau pro</span>" if partage.get("role")
                      else f"<span class=badge>Nouveau pro {flt(flt(l.get('taux')) * 100, 2):g} %</span>")
    if partage.get("role") == "traite":
        badges.append(f"<span class=badge>Client de {esc(partage.get('avec') or '')} · {flt(flt(l.get('taux')) * 100, 2):g} %</span>")
    elif partage.get("role") == "affecte":
        badges.append(f"<span class=badge>Traité par {esc(partage.get('avec') or '')} · {flt(flt(l.get('taux')) * 100, 2):g} %</span>")
    return " ".join(badges)


def _preuves_paiement_pdf(l: dict, esc, format_date, montant) -> str:
    """Dates de réception et de banque distinctes, sans déduire une réception de la banque."""
    preuves = l.get("preuves_paiement") or {}
    types = {"especes": "Espèces", "cheque": "Chèque", "traite": "Traite", "virement": "Virement",
             "retenue_source": "Retenue à la source", "compensation": "Compensation", "dette_aramex": "Dette"}
    morceaux = []
    livraison = l.get("livraison") or {}
    if livraison.get("part_livree") is not None and livraison.get("montant_commande") is not None:
        pourcentage = f"{flt(flt(livraison['part_livree']) * 100, 2):g}".replace(".", ",")
        texte = (f"<b>Livraison en montant : {montant(livraison.get('montant_livre'))} / "
                 f"{montant(livraison['montant_commande'])} DT = {pourcentage} %</b>"
                 "<br>TTC des articles après remise, installation comprise, hors frais fixes. "
                 "Fraction comptée plafonnée par les règlements prouvés.")
        if flt(livraison.get("frais_fixes_exclus")):
            texte += f"<br>Frais fixes exclus des deux montants : {montant(livraison['frais_fixes_exclus'])} DT."
        morceaux.append(f"<div class='muted'>{texte}</div>")
        for evenement in livraison.get("evenements") or []:
            morceaux.append(f"<div class='muted'>Livraison du {esc(format_date(evenement.get('jour')))} "
                            f"· {esc(evenement.get('bl') or 'Pièce à identifier')} : "
                            f"{montant(evenement.get('montant'))} DT aux prix de la commande.</div>")
    ecart_ventilation = (l.get("paiement") or {}).get("rapprochement_ignore")
    if ecart_ventilation:
        morceaux.append(f"<div class='muted'>Écart de ventilation ignoré : {montant(ecart_ventilation['montant'])} DT "
                        f"(inférieur à {montant(ecart_ventilation['seuil'])} DT). Solde client conservé.</div>")
    if (l.get("decision_perte") or {}).get("actionnable"):
        decision = l["decision_perte"]
        if decision.get("decide_par"):
            morceaux.append("<div class='muted'>Décision de " + esc(decision["decide_par"])
                + " le " + esc(str(decision.get("decide_le") or ""))
                + (" · " + esc(decision["remarque"]) if decision.get("remarque") else "") + "</div>")
        for piece in (l.get("perte") or {}).get("justificatifs") or []:
            morceaux.append("<div class='muted'>Perte enregistrée : " + esc(piece.get("piece") or "")
                + " · " + montant(piece.get("montant", 0)) + " DT"
                + (" · " + esc(piece["motif"]) if piece.get("motif") else "") + "</div>")
    if l.get("ecart_ignore"):
        ecart = l["ecart_ignore"]
        morceaux.append(f"<div class='muted'>Écart de règlement ignoré : {montant(ecart['montant'])} DT "
                        f"(inférieur à {montant(ecart['seuil'])} DT). Prime calculée inchangée.</div>")

    def ventilation(p):
        v = p.get("ventilation") or {}
        if not v:
            return ""
        methode = {"prorata_facture": "Répartition selon le TTC des lignes facturées",
                   "affectation_explicite": "Affectation explicite"}.get(v.get("methode"), "Répartition du règlement")
        texte = "<br>" + methode
        if v.get("facture"):
            texte += " · facture " + esc(v["facture"])
        texte += "<br>Part du règlement affectée " + ("à " + esc(v["commande"]) if v.get("commande") else "à cette commande")
        valeur = montant(v["montant_affecte"]) if v.get("montant_affecte") is not None else "À vérifier"
        texte += f" : {valeur} DT"
        if v.get("pourcentage") is not None:
            part = "< 0,01" if 0 < flt(v["pourcentage"]) < 0.01 else f"{flt(v['pourcentage'], 2):g}"
            texte += f" ({esc(part)} %)"
        return texte + "<br>Couverture de la commande calculée sur les lignes facturées."

    for cle, regularisation in (("reglements", False), ("regularisations", True), ("dettes", False)):
        for r in preuves.get(cle) or []:
            p = r.get("preuve") or {}
            valeur = montant(r.get("montant")) if r.get("montant") is not None else "À vérifier"
            if cle == "dettes" or r.get("type") == "dette_aramex":
                texte = (f"<b>Dette · {valeur} DT</b> · {esc(p.get('piece') or 'Pièce à identifier')}<br>"
                         + esc(r.get("libelle") or "Dette chez Aramex — non comptée dans la prime"))
                if r.get("jour"):
                    texte += "<br>Dette enregistrée le " + esc(format_date(r["jour"]))
                morceaux.append(f"<div class='muted'>{texte}{ventilation(p)}</div>")
                continue
            source = p.get("source_date_reception")
            initiale = source in ("creation_initiale", "historique", "conservee")
            reception = p.get("date_reception") or (r.get("jour") if not p.get("date_encaissement") else None)
            date = esc(format_date(reception)) if reception else "à vérifier"
            libelle = ("Régularisation datée du" if regularisation else "Enregistrement retrouvé le" if source == "historique"
                       else "Enregistrement initial le" if initiale else "Règlement reçu le")
            date_reception = (f"{libelle} {date}" if reception else "Date de régularisation à vérifier" if regularisation
                              else "Date de l’enregistrement retrouvé à vérifier" if source == "historique"
                              else "Date d’enregistrement initial à vérifier" if initiale else "Date de réception à vérifier")
            texte = (f"<b>{esc(types.get(r.get('type'), r.get('type') or 'Règlement'))} · {valeur}</b>"
                     f" · {esc(p.get('piece') or 'Pièce à identifier')}<br>{date_reception}")
            if reception and initiale and not regularisation:
                texte += " — date retenue pour la réception"
            if p.get("date_encaissement"):
                texte += f"<br>Encaissé en banque le {esc(format_date(p['date_encaissement']))} — aucune deuxième prime."
            if source == "historique":
                texte += "<br>Premier enregistrement retrouvé dans l’historique."
            elif source == "conservee":
                texte += "<br>Date de réception conservée lors de l’encaissement."
            if p.get("origine_reception") and p["origine_reception"] != p.get("piece"):
                origine = "Référence retrouvée" if source == "historique" else "Référence de réception d’origine"
                texte += f"<br>{origine} : {esc(p['origine_reception'])}"
            if p.get("note_reception"):
                texte += f"<br>Note sur les dates : {esc(p['note_reception'])}"
            morceaux.append(f"<div class='muted'>{texte}{ventilation(p)}</div>")
    if l.get("dette_paiement") and not preuves.get("dettes"):
        dette = l["dette_paiement"]
        valeur = montant(dette["montant"]) if dette.get("montant") is not None else "À vérifier"
        texte = f"<b>Dette · {valeur} DT</b><br>" + esc(dette.get("libelle") or "Dette chez Aramex — non comptée dans la prime")
        pieces = [esc(p.get("piece") or "Pièce à identifier") if isinstance(p, dict) else esc(p) for p in dette.get("pieces") or []]
        if pieces:
            texte += "<br>Pièces : " + " · ".join(pieces)
        morceaux.append(f"<div class='muted'>{texte}</div>")
    return "".join(morceaux)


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
    h = [f"<h2>Prime de fin d'année {a.get('annee') or ''} — calculée à part des trimestres, hors coefficient</h2>"]
    if a.get("tranches"):
        h.append(f"<div class='muted'>{m(a.get('montant_tranches', a.get('montant')))} sur {m(a.get('total_ht'))} de "
         f"{esc((a.get('base') or {}).get('libelle') or 'ventes HT')} de l'année"
         f"{(' (barème « ' + esc(a['bareme']) + ' »' + (' : ' + tranches if tranches else '') + ')') if a.get('bareme') else (' (' + tranches + ')' if tranches else '')}."
         f" Calcul à ce jour, à valider explicitement après la fin de l'année.</div>")
    stock = a.get("ecarts_stock")
    if stock:
        grille = " · ".join(f"≤ {PSA.nombre(p['seuil'], 3)} % → {m(p['montant'])} DT" for p in stock["paliers"])
        if stock.get("precision_stock") and stock["montant"] is not None:
            h.append(f"<p>Surplus {m(stock['surplus'])} DT · manques {m(stock['manques'])} DT · "
                     f"écarts {m(stock['ecart'])} DT sur {m(stock['base'])} DT. "
                     f"Bonus de précision {m(stock['bonus'])} DT · déduction sur les manques {m(stock['deduction'])} DT. "
                     f"Prime annuelle totale {m(a['montant'])} DT.</p>")
        part = (f"{PSA.pourcent(stock['taux']/100, 2)} · {m(stock['montant'])} DT"
                if stock["montant"] is not None else esc(stock["attente"]))
        legende = "Effet net sur la prime" if stock.get("precision_stock") else "Prime annuelle de stock"
        h.append(f"<p>{legende} · {esc(stock['libelle'])} · {part}<br>{grille} · au-delà → 0 DT de bonus</p>")
    if a.get("validation"):
        v = a["validation"]
        h.append(f"<div class='muted'>Montant annuel validé · {esc(v.get('name') or '')} · "
                 f"{esc(str(v.get('date') or ''))} · écart du calcul actuel : {m(v.get('ecart'))}. "
                 "Les preuves de validation sont conservées dans l'arrêté.</div>")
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
    blocs = [t for t in taches if t.get("type") in PSA.TYPES_BLOCS]
    noms = PSA.NOMS_BLOCS
    h = [f"<h2>Stock &amp; achats — blocs du trimestre (chaque condition tenue vaut sa part du bloc)</h2>"]
    if r.get("depuis_stock"):
        h.append(f"<div class='muted'>Stock depuis le {format_date(r['depuis_stock'])} · {m(r.get('bloc_stock'))} par mois après validation du comptage.</div>")
    if r.get("depuis"):
        h.append(f"<div class='muted'>Achats locaux depuis le {format_date(r['depuis'])} · {m(r.get('bloc_achats'))} par mois.</div>")
    if r.get("depuis_factures_bl"):
        bl = f"{m(r.get('bloc_bl'))} par mois" if flt(r.get("bloc_bl")) else "montant à fixer"
        h.append(f"<div class='muted'>Factures saisies et validation des BL depuis le {format_date(r['depuis_factures_bl'])} · "
                 f"factures {m(r.get('bloc_factures'))} par mois · BL {bl}.</div>")
    if not blocs:
        h.append("<div class='muted'>Aucun trimestre compté sur la période.</div>")
    else:
        h.append("<table><thead><tr><th>Trimestre</th><th>Bloc</th><th>Condition</th><th>Mesure</th><th></th>"
                 "<th class='num'>Bloc plein</th><th class='num'>Prime</th></tr></thead><tbody>")
        for b in blocs:
            conds = b.get("conditions") or []
            for i, c in enumerate(conds):
                tete = (f"<td rowspan='{len(conds)}'>{LIBELLES.get(b['trimestre'], '')}{' (en cours)' if b.get('en_cours') else ''}</td>"
                        f"<td rowspan='{len(conds)}'><b>{noms.get(b['type'])} {esc(b.get('mois') or '')}</b></td>") if i == 0 else ""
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
    if mv.get("mois") or mv.get("bl_au_cout_sortie"):
        if mv.get("bl_au_cout_sortie"):
            h.append(f"<h2>BL gérés au coût de sortie · Magasin et Hall au {format_date(mv['fin'])}</h2>")
            colonnes = (("Sorties", "sorties"), ("Retours à déduire", "retours"), ("Volume net", "total"))
        else:
            h.append(f"<h2>Mouvement géré {d.get('annee') or ''} — ventes HT sorties du Hall et commandes Aramex, retours en moins "
                     f"(base de la prime de fin d'année)</h2>")
            colonnes = (("Hall", "hall"), ("Aramex", "aramex"), ("Total", "total"))
        h.append("<table><thead><tr><th>Mois</th>" + "".join(f"<th class='num'>{titre}</th>" for titre, _ in colonnes)
                 + "</tr></thead><tbody>")
        for x in mv["mois"]:
            h.append(f"<tr><td>{libelle_mois(x['mois'])}</td>"
                     + "".join(f"<td class='num'>{m(x[cle])}</td>" for _, cle in colonnes) + "</tr>")
        h.append("<tr class='tot'><td>Total</td>" + "".join(f"<td class='num'>{m(mv[cle])}</td>" for _, cle in colonnes)
                 + "</tr></tbody></table>")
    reconciliations = sa.get("reconciliations_stock")
    if reconciliations:
        h.append("<h2>Réconciliations du stock</h2>")
        if reconciliations["compte_lie"]:
            h.append(f"<p>Pièces créées par l’employé et validées sur l’année · {reconciliations['nombre']}</p>")
            valeurs = [f"{m(r['ecart_net'])} {esc(r['devise'])}" for r in reconciliations["montants"]]
            h.append(f"<p>Écart net tous dépôts · {', '.join(valeurs) or m(0)}</p>")
        else:
            h.append("<p>Aucun compte utilisateur lié à cet employé.</p>")
    indicateurs = sa.get("indicateurs_stock") or {}
    if indicateurs.get("base") is not None:
        h.append(f"<h2>Magasin et Hall au {format_date(indicateurs['au'])}</h2>"
                 f"<p>BL au prix de revient (retours déduits) {m(indicateurs['bl'])} + stock restant {m(indicateurs['restant'])}"
                 f" = {m(indicateurs['base'])} DT.</p>")
        if indicateurs.get("taux_total") is not None:
            h.append(f"<p>{indicateurs['nombre']} réconciliations · valeur totale corrigée {m(indicateurs['total_corrige'])} DT"
                     f" ({PSA.pourcent(indicateurs['taux_total']/100, 2)}) · dont corrections à la baisse"
                     f" {m(indicateurs['baisse'])} DT ({PSA.pourcent(indicateurs['taux_baisse']/100, 2)}).</p>")
        delta = indicateurs.get("delta_inventaires")
        if delta:
            titre = "Delta annuel estimé des inventaires" if delta["exercice_en_cours"] else "Delta annuel des inventaires clôturés"
            montant = "À établir" if delta["estime"] is None else f"{m(delta['estime'])} DT"
            h.append(f"<h2>{titre} · {montant}</h2><p>Inventaires clôturés · {delta['clotures']}. "
                     f"Hausses {m(delta['hausse'])} DT et baisses {m(delta['baisse'])} DT, "
                     f"soit {m(delta['comptabilise'])} DT de variation nette.</p>")
            if delta["exercice_en_cours"]:
                h.append(f"<p>Écarts recomptés en attente d’écriture · {m(delta['provisoire'])} DT. "
                         f"Comptages à terminer ou à valider · {delta['controles_en_cours']}.</p>")
    return "".join(h)


def _html_pdf(d: dict, devise: str, *, gestion_versements=True) -> str:
    """Rapport imprimable d'un vendeur : trimestres, versements, commandes prises en compte.
    Rien d'autre (pas la synthèse des autres vendeurs, pas les écritures à rattacher)."""
    from frappe.utils import escape_html as esc, format_date, fmt_money
    from customization_app.presentation_pertes_prime import regrouper as regrouper_pertes

    def m(v):
        return fmt_money(v, precision=3, currency=None)

    def mc(v, validation=None):
        return m(v) if not d.get("droits_non_configures") or validation else "À confirmer"

    def cls(v):
        return "pos" if flt(v) > 0.0005 else "neg" if flt(v) < -0.0005 else "zero"

    # « Stock & achats » : la colonne de la main-d'œuvre porte ses blocs et ses conteneurs
    stock_achats = d.get("mode") == MODE_STOCK_ACHATS
    mo_lbl, mo_cle, mo_total = ((f"Prime {esc(d['mode'].lower())}", "calcule_objectifs", "total_objectifs") if stock_achats or d.get("mode") == PRC.MODE
                                else ("Prime main-d'œuvre", "calcule_mo", "total_mo"))

    resume = _resume_regles_employe(d, d.get("regles") or {}, d["periode"], d.get("taux_vente", COMMISSION), d.get("taux_mo", COMMISSION))
    regles_pdf = "".join(f"<div><b>{esc(r['titre'])}</b> · {esc(r['texte'])}</div>"
                         + ("<ul>" + "".join(f"<li>{esc(t)}</li>" for t in r["conditions"]) + "</ul>"
                            if r["conditions"] else "") for r in resume)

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
    <div class="sub">{esc(d['employee'])} · du {format_date(d['periode']['debut'])} au {format_date(d['periode']['fin'])} · montants en {esc(devise)} · édité le {format_date(nowdate())}</div>
    <div class="sub">{regles_pdf}</div>

    <div class="sub">État des justificatifs : {cint((d.get('controle') or {}).get('nb_a_verifier'))} point(s) à vérifier ;
      prime estimée à vérifier : {m((d.get('controle') or {}).get('prime_a_verifier'))} ;
      Prime en attente : {m((d.get('controle') or {}).get('prime_attente'))}.
      {esc((d.get('controle') or {}).get('motif') or '')}</div>
    <div class="sub">{('Des montants sont validés et conservés. Les lignes ci-dessous sont le détail recalculé actuel ; '
      'les preuves historiques sont conservées dans chaque arrêté.') if any(t.get('validation') for t in d['trimestres']) or (d.get('annuelle') or {}).get('validation') else ''}</div>
    <div class="sub">{('Droits à confirmer : les versements enregistrés sont conservés, mais le solde de prime est indéterminé '
      'tant que les droits ne sont pas configurés ou validés. Aucun trop-perçu ne peut être déduit de ce calcul incomplet.')
      if d.get('droits_non_configures') else ''}</div>
    <h2>Prime par trimestre</h2>
    <table><thead><tr><th>Trimestre</th><th class="num">Commandes</th><th class="num">Tâches</th><th class="num">Prime ventes</th><th class="num">{mo_lbl}</th><th class="num">Prime construction</th><th class="num">Brut</th><th class="num">Coef.</th><th class="num">Calculée / validée</th><th class="num">Versé</th>
      <th class="num">Reste</th><th class="num">Cumul calculé</th><th class="num">Cumul versé</th><th class="num">Cumul reste</th></tr></thead><tbody>"""]
    for t in d["trimestres"]:
        if t["ouvert"]:
            appr = (t.get("appreciation") or "").strip()
            validation = t.get("validation") or {}
            etat = (f"Validée · {validation.get('name') or ''} · {format_date(validation.get('date'))} · "
                    f"écart actuel {m(validation.get('ecart'))}" if validation else "Calculée, non validée")
            if d.get("droits_non_configures") and not validation:
                etat = "Droits à confirmer"
            if cint((t.get("controle") or {}).get("nb_a_verifier")):
                etat += " · À vérifier"
            h.append(f"<tr><td>{t['libelle']}<br><span class='muted'>{esc(etat)}</span></td><td class='num'>{t['commandes']}</td><td class='num'>{t['taches']}</td>"
                     f"<td class='num'>{mc(t['calcule_vente'], validation)}</td><td class='num'>{mc(t.get(mo_cle), validation)}</td><td class='num'>{mc(t.get('calcule_construction'), validation)}</td>"
                     f"<td class='num'>{mc(t['brut'], validation)}</td><td class='num'>{flt(t['coefficient'], 2):g} %</td><td class='num'><b>{mc(t['calcule'], validation)}</b></td>"
                     f"<td class='num'>{m(t['verse'])}</td><td class='num {cls(t['reste']) if not d.get('droits_non_configures') or validation else 'muted'}'>{mc(t['reste'], validation)}</td>"
                     f"<td class='num'>{mc(t['cumul_calcule'])}</td><td class='num'>{m(t['cumul_verse'])}</td>"
                     f"<td class='num {cls(t['cumul_reste']) if not d.get('droits_non_configures') else 'muted'}'>{mc(t['cumul_reste'])}</td></tr>")
            if flt(t.get("deduction_pertes")):
                h.append(f"<tr><td colspan='14' class='muted'>Décisions de la direction sur les pertes : "
                         f"{'−' if flt(t['deduction_pertes']) > 0 else '+'}{m(abs(t['deduction_pertes']))} "
                         f"après coefficient, déjà inclus dans le montant calculé.</td></tr>")
            if appr:
                # Sous le trimestre, en rouge : l'appréciation du responsable.
                h.append(f"<tr class='appr'><td colspan='14' style='color:#b02a37;font-style:italic;padding:2px 6px 8px 18px'>"
                         f"Appréciation {t['libelle']} : {esc(appr)}</td></tr>")
        else:
            h.append(f"<tr class='ferme'><td>{t['libelle']} (à venir)</td>" + "<td class='num'>—</td>" * 13 + "</tr>")
    h.append(f"<tr class='tot'><td>Total à ce jour</td><td class='num'>{sum(t['commandes'] for t in d['trimestres'] if t['ouvert'])}</td>"
             f"<td class='num'>{sum(t['taches'] for t in d['trimestres'] if t['ouvert'])}</td>"
             f"<td class='num'>{mc(d['total_vente'])}</td><td class='num'>{mc(d.get(mo_total))}</td><td class='num'>{mc(d.get('total_construction'))}</td>"
             f"<td class='num'>{mc(d['total_brut'])}</td><td></td>"
             f"<td class='num'>{mc(d['total_calcule'])}</td><td class='num'>{m(d['total_verse'])}</td>"
             f"<td class='num {cls(d['reste']) if not d.get('droits_non_configures') else 'muted'}'>{mc(d['reste'])}</td><td colspan='3' class='muted'>reste à verser = calculé − versé</td></tr>")
    h.append("</tbody></table>")
    h.append(_annuelle_pdf(d.get("annuelle"), m, esc))

    h.append("<h2>Primes versées</h2>")
    if not d["versements"]:
        h.append("<div class='muted'>Aucun versement enregistré.</div>")
    else:
        colonnes = "<th>Écriture de caisse</th><th>Remarque</th>" if gestion_versements else ""
        h.append(f"<table><thead><tr><th>Date</th><th>Trimestre</th><th class='num'>Montant</th>{colonnes}</tr></thead><tbody>")
        for v in d["versements"]:
            gestion = ""
            if gestion_versements:
                je = esc(v.get("journal_entry") or "—") + (" (part)" if cint(v.get("ecriture_soldee")) else "")
                gestion = f"<td>{je}</td><td class='muted'>{esc(v.get('remarque') or '')}</td>"
            h.append(f"<tr><td>{format_date(v['date_versement'])}</td><td><span class='badge'>{v['trimestre']}</span></td>"
                     f"<td class='num'>{m(v['montant'])}</td>{gestion}</tr>")
        fin = "<td colspan='2'></td>" if gestion_versements else ""
        h.append(f"<tr class='tot'><td colspan='2'>Total versé</td><td class='num'>{m(d.get('total_verse_tout', d['total_verse']))}</td>{fin}</tr></tbody></table>")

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
                        if (t.get("attente_details") or {}).get("etat") == "a_verifier":
                            motifs = " ; ".join(a.get("motif") or a.get("code") or "Justificatif à contrôler" for a in t.get("a_verifier") or [])
                            note = f"<div class='muted'>Prime à vérifier : {m(t['attente'])}. {esc(motifs)}</div>"
                        elif flt(t.get("dette")):
                            note = f"<div class='muted'>En attente du règlement ({m(t.get('dette'))} dû) : {m(t['attente'])}</div>"
                        else:
                            note = f"<div class='muted'>En attente de réception : {m(t['attente'])}</div>"
                    if t.get("tolerance_paiement"):
                        note += f"<div class='muted'>Solde connu toléré : {m(t['tolerance_paiement'].get('montant'))}, sans encaissement.</div>"
                    note += _preuves_paiement_pdf(t, esc, format_date, m)
                    h.append(f"<tr><td>{esc(t['commande'])}</td><td>{format_date(t['date_commande'])}</td><td>{format_date(t['date_tache'])}</td>"
                             f"<td>{esc(t['client_nom'] or t['client'])}{note}</td><td>{esc(t['types'])}</td><td class='num'>{t['nb_taches']}</td>"
                             f"<td class='num'>{m(t['ht_mo'])}</td><td class='num'>{t['nb_techniciens']}</td><td class='num'>{m(t['part'])}</td>"
                             f"<td class='num'><b>{m(t['prime'])}</b></td></tr>")
            h.append("</tbody></table>")
        mois_mo = [x for x in interventions_par_mois(tout_mo) if x["bonus"] or x["avis"] or x["retours"] or x["attente_n"] or x.get("a_verifier_n") or x["stock"]]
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
    if d.get("relation_client"):
        h.append("<h2>Relation client</h2>" + d["relation_client"]["html"])

    if d["lignes"] or compte_ventes(d.get("mode", MODE_VENTES)):
        h.append(f"<h2>Ventes — commandes prises en compte ({len([l for l in d['lignes'] if not l.get('retour') and not l.get('complement')])})</h2>")
    if not compte_ventes(d.get("mode", MODE_VENTES)) and not d["lignes"]:
        pass
    elif not d["lignes"]:
        h.append("<div class='muted'>Aucune commande livrée sur la période.</div>")
    else:
        def ttc_commande(ligne):
            reference = ligne.get("montants_commande") or {}
            if reference.get("ttc") is not None:
                return reference["ttc"]
            return None if ligne.get("retour") or ligne.get("complement") else ligne.get("ttc")

        repartition = d.get("repartition_commandes") or repartir_primes_commandes(d["lignes"], d["trimestres"])

        def prime_affichee(ligne):
            code = ligne.get("trimestre")
            detail = repartition.get(ligne.get("commande")) or {}
            par_trimestre = {p["code"]: p for p in detail.get("trimestres") or []}
            if ligne.get("regroupement_perte"):
                codes = [q for q in ligne.get("trimestres") or [code] if q in TRIMESTRES]
                # Arrondir à l'affichage, après la somme, comme la synthèse.
                sources = ligne.get("lignes_sources") or []
                return (sum(flt(source.get("prime")) * par_trimestre[source["trimestre"]]["coefficient"] / 100
                            for source in sources if source.get("trimestre") in codes)
                        + sum(par_trimestre[q]["ajustement_perte"] for q in codes))
            if not code:
                return 0.0
            coefficient = (par_trimestre.get(code) or {}).get("coefficient", 100)
            return flt(ligne.get("prime")) * coefficient / 100

        h.append("<table><thead><tr><th>Commande</th><th>Date cde</th><th>Livraison</th><th>Client</th><th class='num'>TTC commande</th>"
                 "<th class='num'>TTC élig.</th><th class='num'>HT</th><th class='num'>HT retenu pour prime</th><th class='num'>Prime nette</th><th>Type</th></tr></thead><tbody>")
        groupes = defaultdict(list)
        for l in regrouper_pertes(d["lignes"]):
            groupes[l["trimestre"] or "hors"].append(l)
        for t in list(TRIMESTRES) + ["multi", "hors"]:
            ls = groupes.get(t)
            if not ls:
                continue
            lib = ("Commandes avec perte — plusieurs trimestres" if t == "multi" else
                   LIBELLES.get(t, f"Hors {d['annee']} (non comptées)"))
            tot = {k: sum(l[k] for l in ls) for k in ("ttc", "ttc_e", "ht", "ht_e", "prime")}
            tot["prime"] = sum(prime_affichee(l) for l in ls)
            commandes_ttc = {}
            for index, l in enumerate(ls):
                cle = l.get("commande") or f"ligne-{index}"
                if commandes_ttc.get(cle) is None:
                    commandes_ttc[cle] = ttc_commande(l)
            tot["ttc"] = sum(flt(v) for v in commandes_ttc.values())
            total_ttc = m(tot["ttc"]) if all(v is not None for v in commandes_ttc.values()) else "À vérifier"
            nb_r = len([l for l in ls if l.get("retour") and l.get("type") != "Perte"])
            nb_p = len([l for l in ls if l.get("complement")])
            nb_pertes = len([l for l in ls if l.get("type") == "Perte" or l.get("perte_liee")])
            nb_c = len([l for l in ls if not l.get("retour") and not l.get("complement")])
            retours = (f" · {nb_r} retour{'s' if nb_r > 1 else ''}" if nb_r else "") \
                + (f" · {nb_p} complément{'s' if nb_p > 1 else ''} de prime" if nb_p else "") \
                + (f" · {nb_pertes} perte{'s' if nb_pertes > 1 else ''} enregistrée{'s' if nb_pertes > 1 else ''}" if nb_pertes else "")
            h.append(f"<tr class='trim'><td colspan='4'>{lib} · {nb_c} commande{'s' if nb_c > 1 else ''}{retours}</td>"
                     f"<td class='num'>{total_ttc}</td><td class='num'>{m(tot['ttc_e'])}</td><td class='num'>{m(tot['ht'])}</td>"
                     f"<td class='num'>{m(tot['ht_e'])}</td><td class='num'>{m(tot['prime'])}</td><td></td></tr>")
            for l in ls:
                reference = l.get("montants_commande") or {}
                technique = bool(l.get("complement") or l.get("type") == "Perte")
                note_eligible = (f"<div class='muted'>HT éligible commande : {m(reference['ht_eligible'])} DT</div>"
                                if reference.get("ht_eligible") is not None and (technique or abs(flt(reference['ht_eligible']) - flt(l['ht_e'])) > .0005) else "")
                montant_ligne = lambda champ: "—" if technique and not flt(l[champ]) else m(l[champ])
                ttc_affiche = ttc_commande(l)
                pertes_liees = l.get("pertes_liees") or ([l["perte_liee"]] if l.get("perte_liee") else [])
                note_perte = "".join(f"<div class='muted'>Perte du {format_date(p.get('jour'))} "
                                     f"· {esc(p.get('piece') or '')}</div>" for p in pertes_liees)
                if len(l.get("trimestres") or []) > 1:
                    note_perte += "<div class='muted'>Trimestres : " + esc(
                        ", ".join(LIBELLES.get(q, str(q or "Hors année")) for q in l["trimestres"])) + "</div>"
                retours_lies = list(dict.fromkeys(source["retour"] for source in l.get("lignes_sources") or []
                    if source.get("retour") and source.get("type") != "Perte"))
                if retours_lies:
                    note_perte += "<div class='muted'>Retours : " + esc(", ".join(retours_lies)) + "</div>"
                h.append(f"<tr{_classe_pdf(l)}><td>{esc(l['commande'])}{' ↩ ' + esc(l['retour']) if l.get('retour') else ''}</td>"
                         f"<td>{format_date(l['date_commande'])}</td><td>{format_date(l.get('date_vente') if l.get('complement') else l['date_livraison'])}</td>"
                         f"<td>{esc(l['client_nom'] or l['client'])}</td><td class='num'>{m(ttc_affiche) if ttc_affiche is not None else 'À vérifier'}</td><td class='num'>{montant_ligne('ttc_e')}</td>"
                         f"<td class='num'>{montant_ligne('ht')}</td><td class='num'>{m(l['ht_e'])}{note_eligible}</td><td class='num'><b>{m(prime_affichee(l))}</b></td>"
                         f"<td>{_type_pdf(l, esc)}{note_perte}{_preuves_paiement_pdf(l, esc, format_date, m)}</td></tr>")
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
    pdf = get_pdf(_html_pdf(d, devise, gestion_versements=voit_tout()), options={"orientation": "Landscape", "margin-top": "10mm",
                                                 "margin-bottom": "10mm", "margin-left": "8mm", "margin-right": "8mm"})
    nom = frappe.scrub(d["employee_name"]).replace("_", "-")
    frappe.local.response.filename = f"prime-{annee}-{nom}.pdf"
    frappe.local.response.filecontent = pdf
    frappe.local.response.type = "download"
