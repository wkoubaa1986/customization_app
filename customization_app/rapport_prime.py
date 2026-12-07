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
Et, sans lien avec cette date :
- PRIME ANNUELLE PAR TRANCHES, pour les employés payés sur les ventes : un barème « de … à … :
  x % » par employé ; le pourcentage s'applique à la part des ventes HT de l'année située dans
  la tranche (ou, au choix du réglage, à tout le total). Elle s'ajoute au 4e trimestre, hors
  coefficient. Chaque tranche porte l'année à partir de laquelle elle vaut (2026 : sa décision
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
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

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
MODES = (MODE_VENTES, MODE_MO, MODE_LES_DEUX, MODE_EXCLU)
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
MODE_TRANCHE = "À la part des ventes située dans la tranche"
MODE_TOTAL = "À tout le total de l’année"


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


def compte_ventes(mode: str) -> bool:
    return mode in (MODE_VENTES, MODE_LES_DEUX)


def compte_main_oeuvre(mode: str) -> bool:
    return mode in (MODE_MO, MODE_LES_DEUX)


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


def pourcentage(part: float, total: float) -> float:
    """PURE. `part` en pourcentage de `total` (2 décimales) ; 0 quand il n'y a pas de total."""
    return flt(flt(part) / flt(total) * 100.0, 2) if flt(total) else 0.0


def cout_par_groupe(lignes: list[dict], taches: list[dict], groupe_de: dict) -> dict[str, dict]:
    """PURE. Ce que les ventes à chaque groupe de clients ont rapporté en prime, AVANT coefficient :
    {groupe: {ventes_primees, prime_ventes, ht_mo, prime_mo}}. `groupe_de` : {client: groupe}.
    Seules comptent les lignes de l'année (trimestre connu) ; un retour vient en moins."""
    out = defaultdict(lambda: {"ventes_primees": 0.0, "prime_ventes": 0.0, "ht_mo": 0.0, "prime_mo": 0.0})
    for l in lignes:
        if l["trimestre"]:
            g = out[groupe_de.get(l["client"]) or SANS_GROUPE]
            g["ventes_primees"] += flt(l["ht_e"]) * flt(l.get("part", 1.0))
            g["prime_ventes"] += flt(l["prime"])
    for t in taches:
        if t["trimestre"]:
            g = out[groupe_de.get(t["client"]) or SANS_GROUPE]
            g["ht_mo"] += flt(t["part"])
            g["prime_mo"] += flt(t["prime"])
    return {nom: {k: flt(v, PRECISION) for k, v in g.items()} for nom, g in out.items()}


def repartir_par_groupe(par_groupe: dict[str, dict], retenu: float, annuelle: float) -> dict[str, float]:
    """PURE. La prime d'un employé ramenée à chaque groupe de clients : sa prime retenue (après
    coefficients, hors prime annuelle) au prorata de la prime brute gagnée sur le groupe, et sa
    prime annuelle au prorata de ses ventes au groupe. La somme rend `retenu + annuelle`."""
    brut = sum(g["prime_ventes"] + g["prime_mo"] for g in par_groupe.values())
    ventes = sum(g["ventes_primees"] for g in par_groupe.values())
    return {nom: flt(((g["prime_ventes"] + g["prime_mo"]) / brut * flt(retenu) if brut else 0.0)
                     + (g["ventes_primees"] / ventes * flt(annuelle) if ventes > 0 else 0.0), PRECISION)
            for nom, g in par_groupe.items()}


def cout_employe(lignes: list[dict], taches: list[dict], synthese: dict, mode: str) -> dict:
    """PURE. Ce que coûte la prime d'un employé sur l'année et ce qu'elle pèse dans SES ventes.
    `synthese` : `_synthese` calculée sur toute l'année (4 trimestres ouverts). Le pourcentage se
    lit sur ses ventes HT s'il est payé sur les ventes, sinon sur sa main-d'œuvre."""
    ventes = base_annuelle(lignes)
    ht_mo = flt(sum(flt(t["part"]) for t in taches if t["trimestre"]), PRECISION)
    sur_ventes = compte_ventes(mode)
    base = ventes if sur_ventes else ht_mo
    return {"ventes_ht": ventes, "ht_mo": ht_mo,
            "prime_ventes": synthese["total_vente"], "prime_mo": synthese["total_mo"],
            "annuelle": synthese["total_annuelle"], "brut": synthese["total_brut"],
            "total": synthese["total_calcule"], "verse": synthese["total_verse"],
            "base": base, "base_libelle": "ventes" if sur_ventes else "main-d’œuvre",
            "pct": pourcentage(synthese["total_calcule"], base)}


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
                "annee_comportements": ANNEE_COMPORTEMENTS_DEFAUT, "cible_interventions": CIBLE_INTERVENTIONS_DEFAUT}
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
            "cible_interventions": flt(cfg.get("cible_interventions")) or CIBLE_INTERVENTIONS_DEFAUT}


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
                          ("cible_interventions", CIBLE_INTERVENTIONS_DEFAUT)):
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
    frappe.clear_cache(doctype="Config Prime")


def _mode_de(config: dict, employee: str) -> str:
    return config["modes"].get(employee, MODE_VENTES)


def voit_tout(user: str | None = None) -> bool:
    """Vue globale : la direction (rôles ROLES) et elle seule."""
    user = user or frappe.session.user
    return user == "Administrator" or bool(set(frappe.get_roles(user)).intersection(ROLES))


def a_une_prime(employee: str | None, modes: dict) -> bool:
    """PURE. L'employé voit sa prime s'il est LISTÉ dans Config Prime avec un mode qui compte."""
    return bool(employee) and modes.get(employee, MODE_EXCLU) in (MODE_VENTES, MODE_MO, MODE_LES_DEUX)


def employe_avec_prime(user: str | None = None, config: dict | None = None) -> str | None:
    """Fiche Employé active du compte, si elle a une prime à voir ; sinon None."""
    employee = frappe.db.get_value("Employee", {"user_id": user or frappe.session.user, "status": "Active"}, "name")
    return employee if a_une_prime(employee, (config or _config())["modes"]) else None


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
    qui figurent dans Config Prime — moins ceux qui y sont « Exclu »."""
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
          "config": tuple(config["modes"]) or ("",)}, as_dict=True)
    return [r for r in rows if _mode_de(config, r.name) != MODE_EXCLU]


def _clients_de(employee_name: str) -> tuple:
    clients = frappe.db.sql_list("""
        SELECT DISTINCT c.name FROM `tabCustomer` c
        JOIN `tabSales Team` st ON st.parent = c.name AND st.parenttype = 'Customer'
        WHERE st.sales_person = %s
    """, (employee_name,))
    return tuple(clients) or ("",)


def _commandes_livrees(user_id: str, clients: tuple, debut: str, fin: str, depuis: str | None = None) -> list[dict]:
    """Commandes de l'employé livrées dans la période, avec la date de PREMIÈRE
    livraison (BL validé) qui décide du trimestre. Même périmètre que le Script
    Report : owner OU client de l'équipe de vente, BL daté dans la période.

    `depuis` (date des nouvelles règles) : à partir de ce jour un BL de RETOUR n'est plus lu
    comme une livraison, et une commande qui a un retour reste comptée même si le retour l'a
    fermée — c'est la ligne de retour (`_retours`) qui retire la prime, au trimestre du retour.
    Avant ce jour, et sans `depuis`, la requête est celle d'origine, au BL près."""
    return frappe.db.sql("""
        SELECT so.name, so.owner, so.customer, so.customer_name, so.transaction_date,
               so.delivery_date, MIN(dn.posting_date) AS date_livraison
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
        GROUP BY so.name
    """, {"user": user_id or "", "clients": clients, "debut": debut, "fin": fin, "depuis": depuis or None}, as_dict=True)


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


def _lignes_employe(emp: dict, annee: int, debut: str, fin: str, taux: float = COMMISSION,
                    config: dict | None = None) -> list[dict]:
    """Les commandes livrées de l'employé et leur prime. Avec `config` et une date de nouvelles
    règles : taux « nouveau client pro », lignes de retour (négatives) et partage avec le vendeur
    du client à partir de cette date. Sans `config` : le calcul d'origine, un seul taux."""
    depuis = (config or {}).get("depuis")
    clients = _clients_de(emp.employee_name)
    commandes = _commandes_livrees(emp.user_id, clients, debut, fin, depuis)
    retours = _retours(emp.user_id, clients, debut, fin, depuis) if depuis else []
    noms = list({c.name for c in commandes} | {r.commande for r in retours})
    equipes = _equipes_de_vente(noms)
    montants = _montants([c.name for c in commandes])
    er = _commandes_er(noms)
    tous_clients = [c.customer for c in commandes] + [r.customer for r in retours]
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
    for c in commandes:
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
        })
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
    mode = config.get("mode_paliers") or MODE_TRANCHE
    suivante = prochaine_tranche(total, tranches)
    return {
        "bareme": bareme_de(config, employee, annee),
        "total_ht": total,
        "mode": mode,
        "sur_tout_le_total": mode == MODE_TOTAL,
        "tranches": detail_tranches(total, tranches, mode),
        "montant": prime_annuelle(total, tranches, mode),
        "prochain": {"seuil": suivante[0], "taux": suivante[2], "manque": flt(suivante[0] - total, PRECISION)}
                    if suivante else None,
    }


def _taches_employe(emp: dict, annee: int, debut: str, fin: str, taux: float) -> list[dict]:
    """Main-d'œuvre RÉALISÉE : une ligne par commande où le technicien a terminé
    une tâche Installation / Entretien / Réparation, datée de sa première tâche.
    Montant = HT des lignes « Main d’œuvre » de la commande, partagé si plusieurs
    techniciens ont travaillé sur la même commande."""
    rows = frappe.db.sql("""
        SELECT t.commande_client AS commande, MIN(t.starts_on) AS premiere, COUNT(*) AS nb_taches,
               GROUP_CONCAT(DISTINCT t.custom_type_dintervention ORDER BY t.custom_type_dintervention SEPARATOR ', ') AS types,
               so.customer, so.customer_name, so.transaction_date
        FROM `tabTache de travail` t
        JOIN `tabSales Order` so ON so.name = t.commande_client AND so.docstatus = 1
        WHERE t.status = 'Completed' AND t.custom_choix_du_staff = %(emp)s
          AND t.custom_type_dintervention IN %(types)s
          AND t.starts_on >= %(debut)s AND t.starts_on < DATE_ADD(%(fin)s, INTERVAL 1 DAY)
        GROUP BY t.commande_client
    """, {"emp": emp.name, "types": TYPES_TRAVAIL, "debut": debut, "fin": fin}, as_dict=True)
    if not rows:
        return []
    noms = tuple(r.commande for r in rows)
    mo = {r.parent: flt(r.ht) for r in frappe.db.sql("""
        SELECT parent, SUM(net_amount) AS ht FROM `tabSales Order Item`
        WHERE parent IN %s AND item_group IN %s GROUP BY parent
    """, (noms, GROUPES_MAIN_OEUVRE), as_dict=True)}
    techniciens = {r.commande: cint(r.n) for r in frappe.db.sql("""
        SELECT commande_client AS commande, COUNT(DISTINCT custom_choix_du_staff) AS n
        FROM `tabTache de travail`
        WHERE status = 'Completed' AND custom_type_dintervention IN %s AND commande_client IN %s
          AND IFNULL(custom_choix_du_staff, '') != ''
        GROUP BY commande_client
    """, (TYPES_TRAVAIL, noms), as_dict=True)}
    lignes = []
    for r in rows:
        ht_mo = flt(mo.get(r.commande))
        nb = techniciens.get(r.commande, 1)
        part = part_main_oeuvre(ht_mo, nb)
        date_t = getdate(r.premiere)
        lignes.append({
            "commande": r.commande, "date_commande": str(r.transaction_date), "date_tache": str(date_t),
            "trimestre": trimestre_de(date_t) if date_t.year == annee else None,
            "client": r.customer, "client_nom": r.customer_name, "types": r.types, "nb_taches": cint(r.nb_taches),
            "ht_mo": flt(ht_mo, PRECISION), "nb_techniciens": nb, "part": flt(part, PRECISION),
            "prime": prime_de(part, taux),
        })
    lignes.sort(key=lambda l: (l["date_tache"], l["commande"]))
    return lignes


def _synthese(lignes: list[dict], versements: list[dict], dernier: str, taches: list[dict] | None = None,
              coefs: dict | None = None, annuelle: dict | None = None) -> dict:
    """Par trimestre : brut (ventes + main-d'œuvre), coefficient, calculé (= brut × coef), versé, reste ;
    cumul jusqu'au trimestre courant. `coefs` : {trimestre: {coefficient, remarque}}.
    `annuelle` (voir `_annuelle`) : son montant s'ajoute au calculé du 4e trimestre, hors coefficient."""
    taches = taches or []
    coefs = coefs or {}
    prime_an = flt((annuelle or {}).get("montant"))
    calc = defaultdict(float)
    calc_vente = defaultdict(float)
    calc_mo = defaultdict(float)
    nb = defaultdict(int)
    nb_taches = defaultdict(int)
    for l in lignes:
        if l["trimestre"]:
            calc[l["trimestre"]] += l["prime"]
            calc_vente[l["trimestre"]] += l["prime"]
            if not l.get("retour"):
                nb[l["trimestre"]] += 1
    for t in taches:
        if t["trimestre"]:
            calc[t["trimestre"]] += t["prime"]
            calc_mo[t["trimestre"]] += t["prime"]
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
        an = prime_an if t == "Q4" else 0.0
        c, v = flt(applique_coefficient(brut, coef) + an, PRECISION), flt(verse[t], PRECISION)
        if ouvert:
            cumul_brut += brut
            cumul_calc += c
            cumul_verse += v
        trimestres.append({
            "code": t, "libelle": LIBELLES[t], "ouvert": ouvert, "commandes": nb[t], "taches": nb_taches[t],
            "brut": brut, "coefficient": coef, "coefficient_fiche": coef_info.get("name"),
            "coefficient_remarque": coef_info.get("remarque"),
            "appreciation": coef_info.get("appreciation") or "",
            "annuelle": an,
            "calcule": c, "calcule_vente": applique_coefficient(calc_vente[t], coef),
            "calcule_mo": applique_coefficient(calc_mo[t], coef),
            "verse": v, "reste": reste(c, v),
            "cumul_calcule": flt(cumul_calc, PRECISION), "cumul_verse": flt(cumul_verse, PRECISION),
            "cumul_reste": reste(cumul_calc, cumul_verse),
        })
    total_verse = flt(sum(flt(v["montant"]) for v in versements), PRECISION)
    ouverts = [t for t in trimestres if t["ouvert"]]
    return {
        "trimestres": trimestres,
        "total_brut": flt(cumul_brut, PRECISION),
        "total_calcule": flt(cumul_calc, PRECISION),
        "total_vente": flt(sum(t["calcule_vente"] for t in ouverts), PRECISION),
        "total_mo": flt(sum(t["calcule_mo"] for t in ouverts), PRECISION),
        "total_annuelle": flt(sum(t["annuelle"] for t in ouverts), PRECISION),
        "annuelle": annuelle,
        "total_verse": total_verse,
        "reste": reste(cumul_calc, total_verse),
        "hors_annee": flt(sum(l["prime"] for l in lignes if not l["trimestre"])
                          + sum(t["prime"] for t in taches if not t["trimestre"]), PRECISION),
    }


def _calcul_employe(emp: dict, annee: int, debut: str, fin: str, config: dict) -> tuple[list, list, str]:
    """Lignes ventes et lignes main-d'œuvre selon le mode de l'employé."""
    mode = _mode_de(config, emp.name)
    lignes = _lignes_employe(emp, annee, debut, fin, config["taux_vente"], config) if compte_ventes(mode) else []
    taches = _taches_employe(emp, annee, debut, fin, config["taux_mo"]) if compte_main_oeuvre(mode) else []
    return lignes, taches, mode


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
    for emp in employes:
        lignes, taches, mode = _calcul_employe(emp, annee, debut, fin, config)
        s = _synthese(lignes, par_emp.get(emp.name, []), dernier, taches, coefs_de(emp.name),
                      _annuelle(emp.name, annee, lignes, config))
        synthese.append({"employee": emp.name, "employee_name": emp.employee_name, "mode": mode, **s})
        if employee and emp.name == employee:
            detail = {
                "employee": emp.name, "employee_name": emp.employee_name, "mode": mode,
                "lignes": lignes, "taches": taches, "versements": par_emp.get(emp.name, []), **s,
            }
    if employee and detail is None:
        # Employé hors de la liste (inactif, sans vente, ou exclu) : on le calcule quand même.
        emp = frappe.db.get_value("Employee", employee, ["name", "employee_name", "user_id"], as_dict=True)
        if not emp:
            frappe.throw(_("Employé introuvable : {0}").format(employee))
        lignes, taches, mode = _calcul_employe(emp, annee, debut, fin, config)
        s = _synthese(lignes, par_emp.get(emp.name, []), dernier, taches, coefs_de(emp.name),
                      _annuelle(emp.name, annee, lignes, config))
        detail = {"employee": emp.name, "employee_name": emp.employee_name, "mode": mode,
                  "lignes": lignes, "taches": taches, "versements": par_emp.get(emp.name, []), **s}

    annee_courante = getdate(nowdate()).year
    return {
        "annee": annee,
        "annees": list(range(annee_courante, PREMIERE_ANNEE - 1, -1)),
        "periode": {"debut": debut, "fin": fin, "dernier_trimestre": dernier,
                    "libelle": LIBELLES[dernier]},
        "commission": config["taux_vente"],
        "taux_vente": config["taux_vente"], "taux_mo": config["taux_mo"],
        "regles": _regles(config),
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
            "taux_affecte": flt(config.get("part_affecte")) * flt(config.get("taux_vente"))}


def _ma_prime(annee: int, employee: str) -> dict:
    """Ce que l'employé voit : SA prime, rien des autres, rien à modifier, pas d'écriture de caisse."""
    d = _detail_employe(annee, employee)
    annee_courante = getdate(nowdate()).year
    resume = {k: v for k, v in d.items() if k not in ("lignes", "taches", "versements", "annee", "periode",
                                                      "taux_vente", "taux_mo", "regles")}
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
    `comme_si` : appliquer les nouvelles règles (nouveau client pro, retours, partage) depuis le
    1er janvier de l'année, pour voir ce qu'elles auraient coûté. Rien n'est enregistré.
    Seuls les employés LISTÉS dans Config Prime entrent dans les totaux : pour les autres, le
    calcul par défaut donne un montant que personne n'a décidé — il est montré à part."""
    _verifier_acces()
    courante = getdate(nowdate()).year
    annee = cint(annee) or courante
    debut, fin = f"{annee}-01-01", f"{annee}-12-31"
    config = _config()
    depuis_reel = config.get("depuis")
    comme_si = bool(cint(comme_si)) and bool(depuis_reel) and not regles_actives(debut, depuis_reel)
    if comme_si:
        config = {**config, "depuis": debut}
    par_emp = defaultdict(list)
    for v in _versements(annee):
        par_emp[v["employee"]].append(v)
    coefs_annee = _coefficients(annee)

    calculs = []
    for emp in _employes_vendeurs(annee, config):
        lignes, taches, mode = _calcul_employe(emp, annee, debut, fin, config)
        coefs = {t: c for (e, t), c in coefs_annee.items() if e == emp.name}
        s = _synthese(lignes, par_emp.get(emp.name, []), "Q4", taches, coefs, _annuelle(emp.name, annee, lignes, config))
        calculs.append((emp, lignes, taches, mode, s))

    clients = {l["client"] for _e, lignes, taches, _m, _s in calculs for l in lignes + taches if l.get("client")}
    groupe_de = dict(frappe.get_all("Customer", filters={"name": ["in", list(clients)]},
                                    fields=["name", "customer_group"], as_list=True)) if clients else {}

    employes, non_listes = [], []
    primes_groupes = defaultdict(lambda: defaultdict(float))
    for emp, lignes, taches, mode, s in calculs:
        ligne = {"employee": emp.name, "employee_name": emp.employee_name, "mode": mode,
                 "bareme": bareme_de(config, emp.name, annee), **cout_employe(lignes, taches, s, mode)}
        if emp.name not in config["modes"]:
            if flt(ligne["total"]):
                non_listes.append({"employee_name": emp.employee_name, "total": ligne["total"]})
            continue
        employes.append(ligne)
        par_groupe = cout_par_groupe(lignes, taches, groupe_de)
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
        "regles": _regles(config), "regles_depuis": depuis_reel, "comme_si": comme_si,
        "comme_si_possible": bool(depuis_reel) and not regles_actives(debut, depuis_reel),
        "taux_vente": config["taux_vente"], "taux_mo": config["taux_mo"],
        "employes": employes, "non_listes": non_listes, "groupes": groupes,
        "total": {
            "ventes_ht": ventes_ht, "ventes_ht_e": ventes_ht_e,
            "ventes_primees": flt(sum(e["ventes_ht"] for e in employes), PRECISION),
            "prime_ventes": flt(sum(e["prime_ventes"] for e in employes), PRECISION),
            "prime_mo": flt(sum(e["prime_mo"] for e in employes), PRECISION),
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
    if trimestre not in TRIMESTRES:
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
    versements = _versements(annee, emp.name)
    coefs = {t: c for (e, t), c in _coefficients(annee).items() if e == emp.name}
    return {"employee": emp.name, "employee_name": emp.employee_name, "annee": annee, "mode": mode,
            "taux_vente": config["taux_vente"], "taux_mo": config["taux_mo"], "regles": _regles(config),
            "periode": {"debut": debut, "fin": fin, "libelle": LIBELLES[dernier]},
            "lignes": lignes, "taches": taches, "versements": versements,
            **_synthese(lignes, versements, dernier, taches, coefs, _annuelle(emp.name, annee, lignes, config))}


def _phrase_regles_pdf(regles: dict, esc, format_date) -> str:
    """Les nouvelles règles, en une phrase, quand elles ont une date de départ."""
    if not regles.get("depuis"):
        return ""
    groupes = ", ".join(esc(g) for g in regles.get("groupes") or [])
    nouveau = (f"{flt(flt(regles.get('taux_nouveau')) * 100, 2):g} % pour un nouveau client pro ({groupes}) pendant "
               f"ses 12 premiers mois ; ") if groupes else ""
    partage = ""
    if flt(regles.get("part_traite")) or flt(regles.get("part_affecte")):
        pc = lambda cle: f"{flt(flt(regles.get(cle)) * 100, 2):g} %"
        partage = (f" ; client d'un autre vendeur : {pc('part_traite')} de la commande pour celui qui l'a traitée "
                   f"({pc('taux_traite')}), {pc('part_affecte')} pour le vendeur du client ({pc('taux_affecte')})")
    return (f"<br>Livraisons à partir du {format_date(regles['depuis'])} : {nouveau}un retour retire sa prime dans le "
            f"trimestre du retour{partage}.")


def _type_pdf(l: dict, esc) -> str:
    badges = []
    if l.get("retour"):
        badges.append("<span class=badge>Retour</span>")
    elif l.get("type"):
        badges.append(f"<span class=badge>{esc(l['type'])}</span>")
    partage = l.get("partage") or {}
    if l.get("nouveau_depuis"):
        badges.append("<span class=badge>Nouveau pro</span>" if partage.get("role")
                      else f"<span class=badge>Nouveau pro {flt(flt(l.get('taux')) * 100, 2):g} %</span>")
    if partage.get("role") == "traite":
        badges.append(f"<span class=badge>Client de {esc(partage.get('avec') or '')} · {flt(flt(l.get('taux')) * 100, 2):g} %</span>")
    elif partage.get("role") == "affecte":
        badges.append(f"<span class=badge>Traité par {esc(partage.get('avec') or '')} · {flt(flt(l.get('taux')) * 100, 2):g} %</span>")
    return " ".join(badges)


def _html_pdf(d: dict, devise: str) -> str:
    """Rapport imprimable d'un vendeur : trimestres, versements, commandes prises en compte.
    Rien d'autre (pas la synthèse des autres vendeurs, pas les écritures à rattacher)."""
    from frappe.utils import escape_html as esc, format_date, fmt_money

    def m(v):
        return fmt_money(v, precision=3, currency=None)

    def cls(v):
        return "pos" if flt(v) > 0.0005 else "neg" if flt(v) < -0.0005 else "zero"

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
      .ferme td {{ color: #aaa; }}
    </style></head><body>
    <h1>Rapport Prime {d['annee']} — {esc(d['employee_name'])}</h1>
    <div class="sub">{esc(d['employee'])} · commandes livrées du {format_date(d['periode']['debut'])} au {format_date(d['periode']['fin'])}
      (fin du {d['periode']['libelle']}) · mode « {esc(d.get('mode', MODE_VENTES))} » · ventes : {flt(d.get('taux_vente', COMMISSION) * 100, 2):g} % du HT éligible (hors main-d'œuvre et livraison)
      · main-d'œuvre : {flt(d.get('taux_mo', COMMISSION) * 100, 2):g} % du HT de main-d'œuvre des tâches réalisées · montants en {esc(devise)}
      · édité le {format_date(nowdate())}{_phrase_regles_pdf(d.get('regles') or {}, esc, format_date)}</div>

    <h2>Prime par trimestre</h2>
    <table><thead><tr><th>Trimestre</th><th class="num">Commandes</th><th class="num">Tâches</th><th class="num">Prime ventes</th><th class="num">Prime main-d'œuvre</th><th class="num">Brut</th><th class="num">Coef.</th><th class="num">Prime retenue</th><th class="num">Versé</th>
      <th class="num">Reste</th><th class="num">Cumul calculé</th><th class="num">Cumul versé</th><th class="num">Cumul reste</th></tr></thead><tbody>"""]
    for t in d["trimestres"]:
        if t["ouvert"]:
            appr = (t.get("appreciation") or "").strip()
            h.append(f"<tr><td>{t['libelle']}</td><td class='num'>{t['commandes']}</td><td class='num'>{t['taches']}</td>"
                     f"<td class='num'>{m(t['calcule_vente'])}</td><td class='num'>{m(t['calcule_mo'])}</td>"
                     f"<td class='num'>{m(t['brut'])}</td><td class='num'>{flt(t['coefficient'], 2):g} %</td><td class='num'><b>{m(t['calcule'])}</b></td>"
                     f"<td class='num'>{m(t['verse'])}</td><td class='num {cls(t['reste'])}'>{m(t['reste'])}</td>"
                     f"<td class='num'>{m(t['cumul_calcule'])}</td><td class='num'>{m(t['cumul_verse'])}</td>"
                     f"<td class='num {cls(t['cumul_reste'])}'>{m(t['cumul_reste'])}</td></tr>")
            if flt(t.get("annuelle")):
                a = d.get("annuelle") or {}
                tranches = " ; ".join(
                    f"de {m(x['de'])} à {m(x['a']) if x.get('a') else 'plus'} : {flt(x['taux'], 3):g} % de {m(x['base'])} = {m(x['montant'])}"
                    for x in a.get("tranches") or [] if flt(x.get("montant")))
                h.append(f"<tr><td colspan='13' class='muted' style='padding:2px 6px 6px 18px'>dont prime annuelle "
                         f"{m(t['annuelle'])} sur {m(a.get('total_ht'))} de ventes HT de l'année "
                         f"({('barème « ' + esc(a['bareme']) + ' » : ') if a.get('bareme') else ''}{tranches}), "
                         f"hors coefficient</td></tr>")
            if appr:
                # Sous le trimestre, en rouge : l'appréciation du responsable.
                h.append(f"<tr class='appr'><td colspan='13' style='color:#b02a37;font-style:italic;padding:2px 6px 8px 18px'>"
                         f"Appréciation {t['libelle']} : {esc(appr)}</td></tr>")
        else:
            h.append(f"<tr class='ferme'><td>{t['libelle']} (à venir)</td>" + "<td class='num'>—</td>" * 12 + "</tr>")
    h.append(f"<tr class='tot'><td>Total à ce jour</td><td class='num'>{sum(t['commandes'] for t in d['trimestres'] if t['ouvert'])}</td>"
             f"<td class='num'>{sum(t['taches'] for t in d['trimestres'] if t['ouvert'])}</td>"
             f"<td class='num'>{m(d['total_vente'])}</td><td class='num'>{m(d['total_mo'])}</td>"
             f"<td class='num'>{m(d['total_brut'])}</td><td></td>"
             f"<td class='num'>{m(d['total_calcule'])}</td><td class='num'>{m(d['total_verse'])}</td>"
             f"<td class='num {cls(d['reste'])}'>{m(d['reste'])}</td><td colspan='3' class='muted'>reste à verser = calculé − versé</td></tr>")
    h.append("</tbody></table>")

    h.append("<h2>Primes versées</h2>")
    if not d["versements"]:
        h.append("<div class='muted'>Aucun versement enregistré.</div>")
    else:
        h.append("<table><thead><tr><th>Date</th><th>Trimestre</th><th class='num'>Montant</th><th>Écriture de caisse</th><th>Remarque</th></tr></thead><tbody>")
        for v in d["versements"]:
            je = esc(v["journal_entry"] or "—") + (" (part)" if cint(v.get("ecriture_soldee")) else "")
            h.append(f"<tr><td>{format_date(v['date_versement'])}</td><td><span class='badge'>{v['trimestre']}</span></td>"
                     f"<td class='num'>{m(v['montant'])}</td><td>{je}</td><td class='muted'>{esc(v['remarque'] or '')}</td></tr>")
        h.append(f"<tr class='tot'><td colspan='2'>Total versé</td><td class='num'>{m(d['total_verse'])}</td><td colspan='2'></td></tr></tbody></table>")

    taches = d.get("taches") or []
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
                    h.append(f"<tr><td>{esc(t['commande'])}</td><td>{format_date(t['date_commande'])}</td><td>{format_date(t['date_tache'])}</td>"
                             f"<td>{esc(t['client_nom'] or t['client'])}</td><td>{esc(t['types'])}</td><td class='num'>{t['nb_taches']}</td>"
                             f"<td class='num'>{m(t['ht_mo'])}</td><td class='num'>{t['nb_techniciens']}</td><td class='num'>{m(t['part'])}</td>"
                             f"<td class='num'><b>{m(t['prime'])}</b></td></tr>")
            h.append("</tbody></table>")

    if d["lignes"] or compte_ventes(d.get("mode", MODE_VENTES)):
        h.append(f"<h2>Ventes — commandes prises en compte ({len([l for l in d['lignes'] if not l.get('retour')])})</h2>")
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
            nb_c = len(ls) - nb_r
            retours = f" · {nb_r} retour{'s' if nb_r > 1 else ''}" if nb_r else ""
            h.append(f"<tr class='trim'><td colspan='4'>{lib} · {nb_c} commande{'s' if nb_c > 1 else ''}{retours}</td>"
                     f"<td class='num'>{m(tot['ttc'])}</td><td class='num'>{m(tot['ttc_e'])}</td><td class='num'>{m(tot['ht'])}</td>"
                     f"<td class='num'>{m(tot['ht_e'])}</td><td class='num'>{m(tot['prime'])}</td><td></td></tr>")
            for l in ls:
                h.append(f"<tr><td>{esc(l['commande'])}{' ↩ ' + esc(l['retour']) if l.get('retour') else ''}</td>"
                         f"<td>{format_date(l['date_commande'])}</td><td>{format_date(l['date_livraison'])}</td>"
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
