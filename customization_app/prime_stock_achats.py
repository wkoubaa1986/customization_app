"""Prime « Stock & achats » : le responsable du stock, des achats locaux et d'Aramex (Hedi, 08/12/2026).

Ses décisions du 08/12/2026 (ma proposition acceptée, puis ses précisions) :
- BLOC STOCK, 60 DT par mois (180 par trimestre), payé par tiers — chaque condition tenue sur le trimestre vaut un
  tiers : toutes les zones du Magasin comptées au moins une fois ; perte nette des comptages au plus 1 % de la valeur
  comptée ; au moins 90 % des vérifications de stock des véhicules faites (une vérification ANNULÉE ne compte ni pour
  ni contre : départ du technicien, réglage coupé, comptage déjà fait) ;
- BLOC ACHATS LOCAUX, 40 DT par mois (120 par trimestre), payé par moitiés depuis le 10/12/2026 : au plus 3 articles
  achetés localement en rupture en moyenne (Magasin + Hall à zéro, le soir) ; aucune hausse de plus de 5 % sur le
  dernier prix local payé sans un commentaire sur la facture. Sa précision du 10/12/2026 : la rupture ne se mesure que
  sur les articles achetés sur le marché local (rien d'importé dans l'année), hors machines osmoseurs et adoucisseurs,
  et hors articles qui tournent peu (sortis moins de 4 fois dans les 90 derniers jours) ;
- BLOC FACTURES SAISIES (10/12/2026), 40 DT par mois, tout ou rien : au moins 90 % des factures d'achat locales datées
  du mois saisies avec leur pièce sous 48 h (le dimanche ne compte pas), qui que ce soit qui les saisisse ;
- BLOC VALIDATION DES BL (10/12/2026), montant à fixer par la direction (0 : suivi sans être payé), payé par tiers :
  au moins 90 % des BL approuvés dans les 2 heures ouvrées (ou avant le début de la tâche de la commande) ; au plus
  1 BL resté plus d'un jour ouvré en attente après son échéance ; les sorties exceptionnelles des autres vérifiées
  dans le jour ouvré ;
- RÉCEPTION D'UN CONTENEUR : 300 DT s'il est compté et rangé dans la semaine (7 jours après l'arrivée) ; 50 % s'il faut
  3 jours de plus ; 20 % s'il en faut 4 de plus ; au-delà, rien. La direction saisit l'arrivée et le jour où tout est
  compté et rangé (Config Prime, onglet « Stock & achats ») ;
- CONSTRUCTION (rapport_prime) : rôle « En renfort » — 3 % du coût d'une machine quand il est en renfort de Sadok sur
  une tâche de sa commande ; Sadok garde ses 5 % ;
- PRIME ANNUELLE sur le volume : le barème affecté à Hedi dès 2026 porte sur les sorties nettes des BL du Magasin
  et du Hall au coût de revient. Les affectations antérieures peuvent utiliser les ventes HT Hall et Aramex.
Pas de retenue : au pire, un bloc tombe à zéro.

Le calcul vit ici ; rapport_prime l'appelle pour un employé réglé en mode « Stock & achats ». Les lignes rendues ont la
forme des lignes de main-d'œuvre (« type », « trimestre », « prime », « part » = 0) : la synthèse les additionne à part.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, time, timedelta
from decimal import Decimal
import json

import frappe
from frappe.utils import (add_months, cint, flt, get_datetime, get_first_day, get_last_day, getdate, now_datetime,
                          nowdate)
from frappe.utils.caching import request_cache

MODE = "Stock & achats"
LIGNE_BLOC_STOCK, LIGNE_BLOC_ACHATS, LIGNE_CONTENEUR = "bloc_stock", "bloc_achats", "conteneur"
#: ses décisions du 10/12/2026 : les factures saisies sous 48 h (40 DT par mois) et la validation des BL, blocs mensuels
LIGNE_BLOC_FACTURES, LIGNE_BLOC_BL = "bloc_factures", "bloc_bl"
EN_ATTENTE = "En attente validation magasin"           # workflow « Validation Magasin » (sorties_magasin)
TYPES_BLOCS = (LIGNE_BLOC_STOCK, LIGNE_BLOC_ACHATS, LIGNE_BLOC_FACTURES, LIGNE_BLOC_BL)
TYPES = TYPES_BLOCS + (LIGNE_CONTENEUR,)
NOMS_BLOCS = {LIGNE_BLOC_STOCK: "Stock", LIGNE_BLOC_ACHATS: "Achats locaux", LIGNE_BLOC_FACTURES: "Factures saisies",
              LIGNE_BLOC_BL: "Validation des BL"}
DOCTYPE_CONTENEUR = "Config Prime Conteneur"
#: Valeurs de départ des réglages (Config Prime, onglet « Stock & achats »), posées une fois par rapport_prime.poser_defauts
DEFAUTS = {
    "date_stock_achats": "2027-01-01",
    "bloc_stock_mois": 60.0, "ecart_inventaire_max": 1.0, "verifications_min": 90.0,
    "bloc_achats_mois": 40.0, "ruptures_max": 3.0, "jours_suivi_rupture": 90, "rotation_min_sorties": 4,
    "hausse_prix_max": 5.0,
    # Factures et BL, blocs mensuels (ses décisions du 10/12/2026) ; le montant des BL : à fixer par la direction
    "date_factures_bl": "2026-12-01", "bloc_factures_mois": 40.0, "delai_saisie_achat": 2, "saisies_min": 90.0,
    "bloc_bl_mois": 0.0, "bl_heures": 2, "bl_min": 90.0, "bl_bloques_max": 1,
    "conteneur_montant": 300.0, "conteneur_jours_100": 7, "conteneur_jours_50": 10, "conteneur_jours_20": 14,
    "mouvement_hall": 1, "mouvement_aramex": 1,
}
PARTS_DELAI = (1.0, 0.5, 0.2)
#: les ruptures ne comptent pas les MACHINES osmoseurs et adoucisseurs (sa décision du 10/12/2026) : ces groupes
#: d'articles exactement — leurs accessoires et consommables restent comptés
GROUPES_MACHINES = ("Appareils commerciaux", "RO domestique avec pompe", "RO domestique sans pompe", "RO flux direct",
                    "Bi-osmose", "Osmoseurs Industriels", "Adoucisseurs Commerciaux", "Adoucisseurs Domestiques",
                    "Adoucisseurs Industriels")
#: un article importé dans l'année n'est pas « acheté sur le marché local » : sa rupture tient au conteneur
JOURS_IMPORT = 365
#: heures ouvrées des BL : du lundi au samedi, 8 h 30 – 18 h 30 ; un jour ouvré = 10 heures
OUVERTURE, FERMETURE = time(8, 30), time(18, 30)
JOUR_OUVRE_H = 10.0
GROUPE_IMPORT = "Importation"       # groupe de fournisseurs des conteneurs
PAYS_LOCAL = "Tunisia"
#: une tâche de ces types ne fait pas d'un renfort une aide à la construction
TYPES_HORS_CONSTRUCTION = ("Livraison", "Visite", "Congé", "Jour de récupération")
EPS = 1e-6
PRECISION = 3


# --------------------------------------------------------------------------- réglages

def config(cfg) -> dict:
    """Les réglages tels qu'enregistrés. Sans date de départ : ni bloc ni conteneur avant qu'elle soit posée
    (les conteneurs saisis comptent toujours — c'est la direction qui les saisit)."""
    from customization_app.comptage_mensuel import DEBUT

    def v(champ):
        x = cfg.get(champ) if cfg else None
        return DEFAUTS[champ] if x is None else x

    conteneurs = []
    for l in (cfg.get("conteneurs") if cfg else None) or []:
        if l.get("employee") and l.get("arrivee"):
            conteneurs.append({"name": l.get("name"), "employee": l.employee, "arrivee": str(l.arrivee),
                               "range_le": str(l.range_le) if l.get("range_le") else None,
                               "montant": flt(l.get("montant")) if l.get("montant") is not None else flt(v("conteneur_montant")),
                               "facture": l.get("facture"), "remarque": l.get("remarque")})
    # Les conteneurs lancés depuis Stock › Vérif. › 🚢 (reception_conteneur) : entrée en magasin et « Terminé » accepté.
    # Saisie manuelle ci-dessus seulement pour un conteneur reçu sans fiche (sinon il compterait deux fois).
    from customization_app.reception_conteneur import pour_la_prime

    conteneurs.extend(pour_la_prime(flt(v("conteneur_montant"))))
    grilles = {}
    for ligne in (cfg.get("paliers_ecarts_stock") if cfg else None) or []:
        if not cint(ligne.annee):
            continue
        par_annee = grilles.setdefault(ligne.employee, {})
        grille = par_annee.setdefault(cint(ligne.annee), {"indicateur": ligne.indicateur, "paliers": []})
        grille["paliers"].append((flt(ligne.seuil, 3), flt(ligne.montant, PRECISION)))
    return {"paliers_ecarts": grilles, "depuis_stock": DEBUT if cfg else None, "depuis": str(cfg.get("date_stock_achats")) if cfg and cfg.get("date_stock_achats") else None,
            "bloc_stock": flt(v("bloc_stock_mois")), "ecart_max": flt(v("ecart_inventaire_max")) / 100.0,
            "verifications_min": flt(v("verifications_min")) / 100.0,
            "bloc_achats": flt(v("bloc_achats_mois")), "ruptures_max": flt(v("ruptures_max")),
            "jours_suivi": cint(v("jours_suivi_rupture")) or DEFAUTS["jours_suivi_rupture"],
            "rotation_min": max(1, cint(v("rotation_min_sorties"))),
            "depuis_factures_bl": (str(cfg.get("date_factures_bl")) if cfg.get("date_factures_bl") else None) if cfg else None,
            "bloc_factures": flt(v("bloc_factures_mois")),
            "delai_saisie": cint(v("delai_saisie_achat")), "saisies_min": flt(v("saisies_min")) / 100.0,
            "bloc_bl": flt(v("bloc_bl_mois")), "bl_heures": flt(v("bl_heures")) or DEFAUTS["bl_heures"],
            "bl_min": flt(v("bl_min")) / 100.0, "bl_bloques_max": cint(v("bl_bloques_max")),
            "hausse_max": flt(v("hausse_prix_max")) / 100.0,
            "conteneur_montant": flt(v("conteneur_montant")),
            "delais_conteneur": (cint(v("conteneur_jours_100")), cint(v("conteneur_jours_50")), cint(v("conteneur_jours_20"))),
            "conteneurs": conteneurs,
            "hall": bool(cint(v("mouvement_hall"))), "aramex": bool(cint(v("mouvement_aramex")))}


def regles(sa: dict) -> dict:
    """Pour l'écran et le PDF : les réglages sans la liste des conteneurs, avec les blocs et leurs noms."""
    out = {k: (list(v) if isinstance(v, tuple) else v) for k, v in (sa or {}).items() if k not in ("conteneurs", "paliers_ecarts")}
    return {**out, "types_blocs": list(TYPES_BLOCS), "noms_blocs": dict(NOMS_BLOCS)}


# --------------------------------------------------------------------------- pur

def part_des_conditions(conditions) -> float:
    """PURE. La part d'un bloc : chaque condition tenue en vaut une part égale (3 conditions : un tiers chacune)."""
    conditions = list(conditions or [])
    if not conditions:
        return 0.0
    return sum(1 for c in conditions if c.get("ok")) / len(conditions)


def mois_comptes(debut_trimestre: str, fin_trimestre: str, depuis: str | None) -> int:
    """PURE. Les mois du trimestre payés : les 3, moins ceux d'avant le mois de départ des règles."""
    d, f = getdate(debut_trimestre), getdate(fin_trimestre)
    n = 0
    m = (d.year, d.month)
    while m <= (f.year, f.month):
        if not depuis or "%04d-%02d" % m >= str(depuis)[:7]:
            n += 1
        m = (m[0] + (m[1] // 12), m[1] % 12 + 1)
    return n


def zones_couvertes(zones, inventaires, separateur: str) -> set:
    """PURE. Les zones comptées par ces inventaires clôturés : un inventaire PAR ARTICLES n'en couvre aucune entière,
    un inventaire sans périmètre (tout le Magasin) les couvre toutes, sinon celles de son périmètre."""
    zones = set(zones or [])
    out = set()
    for inv in inventaires or []:
        if (inv.get("articles") or "").strip():
            continue
        perimetre = [z for z in (inv.get("perimetre") or "").split(separateur) if z]
        out |= zones if not perimetre else (zones & set(perimetre))
    return out


def ruptures_par_jour(debut, fin, articles, ouverture: dict, soldes: list, sorties: dict, jours_suivi: int,
                      rotation_min: int = 1) -> dict:
    """PURE. Les articles en rupture, jour par jour, du `debut` au `fin` compris.
    Un article est en rupture un jour donné quand son stock (tous les entrepôts suivis réunis) est à zéro ou moins
    le soir, alors qu'il en est sorti (vente, chargement d'un véhicule…) au moins `rotation_min` fois dans les
    `jours_suivi` jours qui finissent ce jour-là — un article que personne ne demande, ou qui tourne peu (sa décision du
    10/12/2026), n'est pas une rupture. Une sortie = une pièce (BL, sortie de stock…) d'un jour.
    `ouverture` : {(article, entrepôt): stock la veille du début} ; `soldes` : [(jour, article, entrepôt, stock après)]
    dans l'ordre des mouvements ; `sorties` : {article: [jours de sortie]}.
    → {"jours", "moyenne", "par_article": {article: jours en rupture}, "derniers": [en rupture le dernier jour]}."""
    debut, fin = getdate(debut), getdate(fin)
    articles = set(articles or [])
    stock = defaultdict(dict)                       # article → {entrepôt: quantité}
    for (article, entrepot), q in (ouverture or {}).items():
        if article in articles:
            stock[article][entrepot] = flt(q)
    par_jour = defaultdict(list)
    for jour, article, entrepot, q in soldes or []:
        if article in articles:
            par_jour[getdate(jour)].append((article, entrepot, flt(q)))
    jours_sortie = {a: sorted(getdate(j) for j in js) for a, js in (sorties or {}).items() if a in articles}
    fenetre = timedelta(days=max(1, cint(jours_suivi)))
    par_article, total, n, derniers = defaultdict(int), 0, 0, []
    jour = debut
    while jour <= fin:
        for article, entrepot, q in par_jour.get(jour, ()):
            stock[article][entrepot] = q            # le dernier mouvement du jour fait le stock du soir
        du_jour = []
        for article in articles:
            js = jours_sortie.get(article)
            if not js:
                continue
            i = bisect_right(js, jour)
            if i - bisect_right(js, jour - fenetre) < max(1, cint(rotation_min)):
                continue                            # trop peu de sorties dans la fenêtre : article non suivi ce jour-là
            if sum(stock[article].values()) <= EPS:
                du_jour.append(article)
        for article in du_jour:
            par_article[article] += 1
        total += len(du_jour)
        n += 1
        derniers = du_jour
        jour += timedelta(days=1)
    return {"jours": n, "moyenne": flt(total / n, 2) if n else 0.0, "par_article": dict(par_article),
            "derniers": sorted(derniers)}


def echeance_hors_dimanche(jour, jours: int):
    """PURE. Le dernier jour pour saisir : `jours` jours après `jour`, le dimanche ne compte pas (sa règle des 48 h du
    10/12/2026 : une facture du vendredi se saisit au plus tard le lundi)."""
    j, n = getdate(jour), 0
    while n < cint(jours):
        j += timedelta(days=1)
        if j.weekday() != 6:
            n += 1
    return j


def saisies_a_temps(factures, delai_jours: int) -> list[dict]:
    """PURE. Chaque facture d'achat : saisie à temps si elle a une pièce jointe ET qu'elle est entrée dans ERPNext au plus
    tard `delai_jours` jours après la date de la facture du fournisseur (sinon sa date comptable), dimanche non compté.
    `factures` : [{name, bill_date, posting_date, creation, fichiers}] → mêmes lignes + {"jours", "ok"}."""
    out = []
    for f in factures or []:
        ref = f.get("bill_date") or f.get("posting_date")
        jours = max((getdate(f.get("creation")) - getdate(ref)).days, 0) if ref and f.get("creation") else 0
        a_temps = not (ref and f.get("creation")) or getdate(f.get("creation")) <= echeance_hors_dimanche(ref, delai_jours)
        out.append({**f, "jours": jours, "ok": cint(f.get("fichiers")) > 0 and a_temps})
    return out


def heures_ouvrees(debut, fin) -> float:
    """PURE. Les heures entre deux moments comptées du lundi au samedi, de 8 h 30 à 18 h 30."""
    a, b = get_datetime(debut), get_datetime(fin)
    if b <= a:
        return 0.0
    total, jour = 0.0, a.date()
    while jour <= b.date():
        if jour.weekday() != 6:
            x, y = max(a, datetime.combine(jour, OUVERTURE)), min(b, datetime.combine(jour, FERMETURE))
            if y > x:
                total += (y - x).total_seconds()
        jour += timedelta(days=1)
    return total / 3600.0


def plus_heures_ouvrees(debut, heures: float):
    """PURE. Le moment `heures` heures ouvrées après `debut` (une demande du soir court dès 8 h 30 le lendemain)."""
    t, reste = get_datetime(debut), max(0.0, flt(heures)) * 3600.0
    while True:
        ouvre, ferme = datetime.combine(t.date(), OUVERTURE), datetime.combine(t.date(), FERMETURE)
        if t.weekday() == 6 or t >= ferme:
            t = datetime.combine(t.date() + timedelta(days=1), OUVERTURE)
            continue
        t = max(t, ouvre)
        dispo = (ferme - t).total_seconds()
        if reste <= dispo:
            return t + timedelta(seconds=reste)
        reste -= dispo
        t = datetime.combine(t.date() + timedelta(days=1), OUVERTURE)


def etat_bl(demande, approuve_le, tache, heures: float, maintenant) -> dict:
    """PURE. Un BL en attente du magasinier (ses décisions du 10/12/2026) : à temps s'il est approuvé dans les `heures`
    heures ouvrées après la demande — ou avant le début de la tâche de sa commande quand elle vient plus tard (un BL
    préparé pour une installation à venir n'est pas urgent : la page Stock le montre en jaune). `retard` : heures
    ouvrées après l'échéance, jusqu'à maintenant s'il attend encore ; plus d'un jour ouvré de retard = bloqué."""
    demande = get_datetime(demande)
    echeance = plus_heures_ouvrees(demande, heures)
    if tache and get_datetime(tache) > echeance:
        echeance = get_datetime(tache)
    fin = get_datetime(approuve_le or maintenant)
    retard = heures_ouvrees(echeance, fin)
    return {"echeance": echeance, "heures": round(heures_ouvrees(demande, fin), 1), "attend": not approuve_le,
            "echu": fin > echeance, "a_temps": bool(approuve_le) and fin <= echeance, "retard": round(retard, 1),
            "bloque": retard > JOUR_OUVRE_H + EPS}


def verification_a_temps(sortie_le, verifie_le, maintenant) -> dict:
    """PURE. Une sortie exceptionnelle : vérifiée dans le jour ouvré qui suit (10 heures ouvrées) ?"""
    echeance = plus_heures_ouvrees(sortie_le, JOUR_OUVRE_H)
    fin = get_datetime(verifie_le or maintenant)
    return {"echeance": echeance, "attend": not verifie_le, "echu": fin > echeance,
            "a_temps": bool(verifie_le) and fin <= echeance, "heures": round(heures_ouvrees(sortie_le, fin), 1)}


def hausses_de_prix(lignes, debut, seuil: float) -> list[dict]:
    """PURE. Les hausses de plus de `seuil` (fraction) sur le dernier prix d'achat LOCAL du même article, pour les achats
    à partir de `debut`. `lignes` : achats locaux dans l'ordre (jour, saisie), [{item_code, item_name, facture, date,
    prix (par unité de stock), commentaires}] — `commentaires` > 0 : la hausse est expliquée sur la facture."""
    dernier, out = {}, []
    for l in lignes or []:
        prix = flt(l.get("prix"))
        ancien = dernier.get(l["item_code"])
        if (str(l["date"]) >= str(debut) and ancien and ancien["facture"] != l["facture"] and flt(ancien["prix"]) > EPS
                and prix > flt(ancien["prix"]) * (1 + flt(seuil)) + EPS):
            out.append({"item_code": l["item_code"], "item_name": l.get("item_name"), "facture": l["facture"],
                        "date": str(l["date"]), "prix": flt(prix, PRECISION), "ancien_prix": flt(ancien["prix"], PRECISION),
                        "ancienne_facture": ancien["facture"], "hausse": flt((prix / flt(ancien["prix"]) - 1) * 100, 1),
                        "explique": cint(l.get("commentaires")) > 0})
        if prix > EPS:
            dernier[l["item_code"]] = l
    return out


def part_selon_delai(jours, delais) -> float:
    """PURE. Part de la prime d'un conteneur selon le nombre de jours entre l'arrivée et « tout compté et rangé » :
    `delais` (jusqu'à … jours 100 %, jusqu'à … 50 %, jusqu'à … 20 %) ; au-delà du dernier : rien."""
    paliers = [(cint(limite), part) for limite, part in zip(delais or (), PARTS_DELAI) if cint(limite) > 0]
    if not paliers:
        return 1.0
    for limite, part in paliers:
        if cint(jours) <= limite:
            return part
    return 0.0


def prime_conteneur(montant, arrivee, range_le, delais, aujourd_hui=None) -> dict | None:
    """PURE. La prime d'une réception de conteneur : {jours, part_delai, prime, termine}. Pas encore rangé : rien de
    payé, et la part qu'il toucherait s'il finissait aujourd'hui (pour l'écran). (`part_delai`, pas `part` : dans les
    lignes de la prime, `part` est la base de main-d'œuvre, ici 0.)"""
    if not arrivee:
        return None
    arrivee = getdate(arrivee)
    if range_le:
        jours = max((getdate(range_le) - arrivee).days, 0)
        part = part_selon_delai(jours, delais)
        return {"jours": jours, "part_delai": part, "prime": flt(flt(montant) * part, PRECISION), "termine": True}
    jours = max((getdate(aujourd_hui or nowdate()) - arrivee).days, 0)
    return {"jours": jours, "part_delai": part_selon_delai(jours, delais), "prime": 0.0, "termine": False}


def machines_en_renfort(machines, aides: dict, employe: str) -> list[dict]:
    """PURE. Les machines construites où `employe` était en renfort : `aides` {commande: employés en renfort}."""
    return [m for m in machines or [] if m.get("commande") and employe in (aides.get(m["commande"]) or ())]


def appliquer_bareme_ecarts(paliers, ecart, base) -> dict:
    """Un seul montant, choisi sur les valeurs en DT avant l'arrondi du taux affiché."""
    grille = [{"seuil": seuil, "montant": montant} for seuil, montant in sorted(paliers)]
    resultat = {"paliers": grille, "base": base, "ecart": ecart, "taux": None, "montant": None, "seuil_retenu": None}
    if base is None or base <= 0 or ecart is None:
        return resultat
    resultat.update(taux=100 * ecart / base, montant=0.0)
    for palier in grille:
        if Decimal(str(ecart)) * 100 <= Decimal(str(base)) * Decimal(str(palier["seuil"])):
            resultat.update(montant=palier["montant"], seuil_retenu=palier["seuil"])
            break
    return resultat


def nombre(v, decimales: int = 0) -> str:
    """PURE. 12345.678 → « 12 345,7 » (1 décimale) — l'écriture des montants dans les phrases."""
    texte = f"{flt(v):,.{decimales}f}".replace(",", " ").replace(".", ",")
    return texte


def pourcent(fraction, decimales: int = 1) -> str:
    """PURE. 0.015 → « 1,5 % »."""
    return f"{flt(flt(fraction) * 100, decimales):g} %".replace(".", ",")


# --------------------------------------------------------------------------- lecture

def _entrepots() -> tuple[str, str | None]:
    from customization_app import stock_entrepots as S

    return S.magasin(), frappe.db.get_single_value(S.CONFIG, "entrepot_hall")


def _zones(debut: str, fin: str) -> dict:
    """Les zones du Magasin comptées par un inventaire clôturé entre `debut` et `fin`."""
    from customization_app import inventaire_magasin as I
    from customization_app import zones_magasin as Z

    zones = {z.name: (z.code or z.name) for z in I.zones_de_l_espace() if not z.est_espace}
    inventaires = frappe.db.sql(f"""
        SELECT name, perimetre, articles FROM `tab{I.INV}`
        WHERE statut = %(t)s AND entrepot = %(magasin)s AND DATE(termine_le) BETWEEN %(d)s AND %(f)s
    """, {"t": I.TERMINE, "magasin": _entrepots()[0], "d": debut, "f": fin}, as_dict=True)
    faites = zones_couvertes(zones, inventaires, Z.SEPARATEUR)
    manquantes = sorted(zones[z] for z in set(zones) - faites)
    return {"total": len(zones), "comptees": len(faites), "manquantes": manquantes, "inventaires": len(inventaires)}


def _comptages(debut: str, fin: str) -> dict:
    """Valeur comptée et écarts (prix de revient) des inventaires du Magasin clôturés sur la période."""
    from customization_app import inventaire_magasin as I

    r = frappe.db.sql(f"""
        SELECT COUNT(DISTINCT v.name) AS inventaires,
               SUM(IF(l.compte, l.qte_comptee * l.taux, 0)) AS valeur,
               SUM(l.valeur_ecart) AS net,
               SUM(IF(l.valeur_ecart < 0, -l.valeur_ecart, 0)) AS manque,
               SUM(IF(l.valeur_ecart > 0, l.valeur_ecart, 0)) AS surplus
        FROM `tab{I.INV}` v JOIN `tab{I.INV} Ligne` l ON l.parent = v.name
        WHERE v.statut = %(t)s AND v.entrepot = %(magasin)s AND DATE(v.termine_le) BETWEEN %(d)s AND %(f)s
    """, {"t": I.TERMINE, "magasin": _entrepots()[0], "d": debut, "f": fin}, as_dict=True)[0]
    return {k: flt(r.get(k), PRECISION) for k in ("valeur", "net", "manque", "surplus")} | {"inventaires": cint(r.inventaires)}


def _verifications(employee: str, debut: str, fin: str) -> dict:
    """Les vérifications de stock des véhicules dont il est le responsable, prévues sur la période — les annulées à part."""
    rows = frappe.db.sql("""
        SELECT name, date, statut, employe FROM `tabVerification Stock`
        WHERE responsable = %(e)s AND date BETWEEN %(d)s AND %(f)s
        ORDER BY date
    """, {"e": employee, "d": debut, "f": fin}, as_dict=True)
    comptees = [r for r in rows if r.statut != "Annulée"]
    return {"prevues": len(comptees), "faites": len([r for r in comptees if r.statut == "Terminée"]),
            "annulees": len(rows) - len(comptees),
            "non_faites": [{"name": r.name, "date": str(r.date), "statut": r.statut} for r in comptees if r.statut != "Terminée"]}


def _condition_fournisseur_local(alias: str = "s") -> str:
    return (f"COALESCE({alias}.supplier_group, '') != %(import)s "
            f"AND COALESCE({alias}.country, '') IN ('', %(pays)s)")


def _articles_locaux(fin: str) -> dict[str, str]:
    """{article: nom} des articles achetés sur le marché local (sa décision du 10/12/2026) : suivis en stock, dont le
    DERNIER achat (avant `fin`) vient d'un fournisseur local, qui n'ont pas été importés dans l'année (facture ou
    réception d'un fournisseur « Importation » ou étranger) et qui ne sont pas des machines osmoseurs / adoucisseurs."""
    rows = frappe.db.sql("""
        SELECT i.item_code, it.item_name, it.item_group, s.supplier_group, s.country
        FROM `tabPurchase Invoice Item` i
        JOIN `tabPurchase Invoice` p ON p.name = i.parent
        JOIN `tabItem` it ON it.name = i.item_code
        LEFT JOIN `tabSupplier` s ON s.name = p.supplier
        WHERE p.docstatus = 1 AND p.is_return = 0 AND p.posting_date <= %(f)s
          AND it.is_stock_item = 1 AND it.disabled = 0
        ORDER BY p.posting_date, p.creation
    """, {"f": fin}, as_dict=True)
    dernier = {}
    for r in rows:
        dernier[r.item_code] = r
    importes = _articles_importes(str(getdate(fin) - timedelta(days=JOURS_IMPORT)), fin)
    return {a: r.item_name for a, r in dernier.items()
            if (r.supplier_group or "") != GROUPE_IMPORT and (r.country or "") in ("", PAYS_LOCAL)
            and a not in importes and r.item_group not in GROUPES_MACHINES}


def _articles_importes(debut: str, fin: str) -> set:
    """Les articles reçus ou facturés par un fournisseur « Importation » ou étranger entre `debut` et `fin`."""
    p = {"d": debut, "f": fin, "import": GROUPE_IMPORT, "pays": PAYS_LOCAL}
    etranger = "(s.supplier_group = %(import)s OR COALESCE(s.country, '') NOT IN ('', %(pays)s))"
    out = set()
    for doc in ("Purchase Invoice", "Purchase Receipt"):
        out.update(frappe.db.sql_list(f"""
            SELECT DISTINCT i.item_code FROM `tab{doc} Item` i JOIN `tab{doc}` p ON p.name = i.parent
            LEFT JOIN `tabSupplier` s ON s.name = p.supplier
            WHERE p.docstatus = 1 AND p.posting_date BETWEEN %(d)s AND %(f)s AND {etranger}
        """, p))
    return out


def _ruptures(debut: str, fin: str, jours_suivi: int, rotation_min: int = 1) -> dict:
    """Les articles achetés localement en rupture au Magasin et au Hall réunis, jour par jour (voir `ruptures_par_jour`)."""
    articles = _articles_locaux(fin)
    entrepots = tuple(e for e in _entrepots() if e)
    if not articles or not entrepots:
        return {"jours": 0, "moyenne": 0.0, "par_article": {}, "derniers": [], "noms": {}, "articles": 0}
    p = {"a": tuple(articles), "w": entrepots, "d": debut, "f": fin,
         "d0": str(getdate(debut) - timedelta(days=max(1, cint(jours_suivi))))}
    # Le stock d'un entrepôt se lit dans « stock après » du dernier mouvement (les anciennes réconciliations n'ont pas de
    # quantité de mouvement) — vérifié le 08/12/2026 : égal au stock réel pour les 1 102 articles du Magasin et du Hall.
    ouverture = {(r.item_code, r.warehouse): flt(r.qty_after_transaction) for r in frappe.db.sql("""
        SELECT item_code, warehouse, qty_after_transaction FROM (
            SELECT item_code, warehouse, qty_after_transaction,
                   ROW_NUMBER() OVER (PARTITION BY item_code, warehouse
                                      ORDER BY posting_date DESC, posting_time DESC, creation DESC) AS rang
            FROM `tabStock Ledger Entry`
            WHERE is_cancelled = 0 AND item_code IN %(a)s AND warehouse IN %(w)s AND posting_date < %(d)s
        ) x WHERE rang = 1
    """, p, as_dict=True)}
    soldes = [(r.posting_date, r.item_code, r.warehouse, r.qty_after_transaction) for r in frappe.db.sql("""
        SELECT posting_date, item_code, warehouse, qty_after_transaction FROM `tabStock Ledger Entry`
        WHERE is_cancelled = 0 AND item_code IN %(a)s AND warehouse IN %(w)s AND posting_date BETWEEN %(d)s AND %(f)s
        ORDER BY posting_date, posting_time, creation
    """, p, as_dict=True)]
    # Une sortie : une pièce (hors réconciliation) qui fait baisser le stock des entrepôts réunis — un transfert entre le
    # Magasin et le Hall ne change rien, un chargement de véhicule ou une vente, si.
    sorties = defaultdict(list)
    for r in frappe.db.sql("""
        SELECT item_code, posting_date, voucher_no, SUM(actual_qty) AS q FROM `tabStock Ledger Entry`
        WHERE is_cancelled = 0 AND item_code IN %(a)s AND warehouse IN %(w)s AND posting_date BETWEEN %(d0)s AND %(f)s
          AND voucher_type != 'Stock Reconciliation'
        GROUP BY item_code, posting_date, voucher_no HAVING q < 0
    """, p, as_dict=True):
        sorties[r.item_code].append(r.posting_date)
    out = ruptures_par_jour(debut, fin, set(articles), ouverture, soldes, sorties, jours_suivi, rotation_min)
    out["noms"] = {a: articles.get(a) for a in out["par_article"]}
    out["articles"] = len(articles)
    return out


def _factures_locales(debut: str, fin: str, par_date_facture: bool = False) -> list[dict]:
    """Les factures d'achat locales de la période (hors avoirs), avec leurs pièces jointes. `par_date_facture` : la
    période porte sur la date de la facture du fournisseur (à défaut la date comptable) — une facture saisie en retard
    compte dans le mois de sa date."""
    return frappe.db.sql(f"""
        SELECT p.name, p.supplier, p.posting_date, p.bill_date, p.bill_no, p.creation, p.owner, p.base_grand_total AS montant,
               (SELECT COUNT(*) FROM `tabFile` f
                WHERE f.attached_to_doctype = 'Purchase Invoice' AND f.attached_to_name = p.name) AS fichiers
        FROM `tabPurchase Invoice` p LEFT JOIN `tabSupplier` s ON s.name = p.supplier
        WHERE p.docstatus = 1 AND p.is_return = 0
          AND {"COALESCE(p.bill_date, p.posting_date)" if par_date_facture else "p.posting_date"} BETWEEN %(d)s AND %(f)s
          AND {_condition_fournisseur_local()}
        ORDER BY p.posting_date, p.creation
    """, {"d": debut, "f": fin, "import": GROUPE_IMPORT, "pays": PAYS_LOCAL}, as_dict=True)


def _hausses(debut: str, fin: str, seuil: float) -> list[dict]:
    """Les hausses de prix des achats locaux de la période sur le dernier prix local (voir `hausses_de_prix`)."""
    p = {"d": debut, "f": fin, "import": GROUPE_IMPORT, "pays": PAYS_LOCAL}
    articles = frappe.db.sql_list(f"""
        SELECT DISTINCT i.item_code FROM `tabPurchase Invoice Item` i
        JOIN `tabPurchase Invoice` p ON p.name = i.parent LEFT JOIN `tabSupplier` s ON s.name = p.supplier
        WHERE p.docstatus = 1 AND p.is_return = 0 AND p.posting_date BETWEEN %(d)s AND %(f)s
          AND i.item_code IS NOT NULL AND {_condition_fournisseur_local()}
    """, p)
    if not articles:
        return []
    lignes = frappe.db.sql(f"""
        SELECT i.item_code, i.item_name, p.name AS facture, p.posting_date AS date,
               i.base_net_amount / NULLIF(i.stock_qty, 0) AS prix,
               (SELECT COUNT(*) FROM `tabComment` c WHERE c.reference_doctype = 'Purchase Invoice'
                  AND c.reference_name = p.name AND c.comment_type = 'Comment') AS commentaires
        FROM `tabPurchase Invoice Item` i
        JOIN `tabPurchase Invoice` p ON p.name = i.parent LEFT JOIN `tabSupplier` s ON s.name = p.supplier
        WHERE p.docstatus = 1 AND p.is_return = 0 AND p.posting_date <= %(f)s AND i.item_code IN %(a)s
          AND {_condition_fournisseur_local()}
        ORDER BY p.posting_date, p.creation, i.idx
    """, {**p, "a": tuple(articles)}, as_dict=True)
    return hausses_de_prix(lignes, debut, seuil)


@request_cache
def volume_bl_sortis(annee: int) -> dict:
    """BL validés au coût de sortie du Magasin et du Hall, selon le journal de stock."""
    debut, fin = f"{annee}-01-01", min(f"{annee}-12-31", nowdate())
    magasin, hall = _entrepots()
    if not magasin or not hall:
        frappe.throw("Renseignez le Magasin et le Hall pour calculer la valeur des BL gérés.")
    mois = frappe.db.sql("""
        SELECT DATE_FORMAT(s.posting_date, '%%Y-%%m') AS mois,
               -SUM(IF(d.is_return=0, s.stock_value_difference, 0)) AS sorties,
               SUM(IF(d.is_return=1, s.stock_value_difference, 0)) AS retours,
               -SUM(s.stock_value_difference) AS total
        FROM `tabStock Ledger Entry` s JOIN `tabDelivery Note` d ON s.voucher_no=d.name
        WHERE s.voucher_type='Delivery Note' AND s.is_cancelled=0 AND d.docstatus=1
          AND s.warehouse IN %(depots)s AND s.posting_date BETWEEN %(debut)s AND %(fin)s
        GROUP BY mois ORDER BY mois
    """, {"depots": (magasin, hall), "debut": debut, "fin": fin}, as_dict=True)
    totaux = {k: flt(sum(m[k] for m in mois), PRECISION) for k in ("sorties", "retours", "total")}
    return {**totaux, "bl_au_cout_sortie": True, "mois": mois, "fin": fin}


@request_cache
def indicateurs_stock_annuels(employee: str, annee: int) -> dict:
    from customization_app.inventaires_comptage import estimation_annuelle, variations

    debut = f"{annee}-01-01"
    fin = min(f"{annee}-12-31", nowdate())
    magasin, hall = _entrepots()
    auteur = frappe.db.get_value("Employee", employee, "user_id")
    resultat = {"au": fin, "nombre": 0, "bl": None, "restant": None, "base": None,
                "hausse": None, "baisse": None, "total_corrige": None, "taux_total": None, "taux_baisse": None}
    if not magasin or not hall or debut > fin:
        return resultat
    p = {"depots": (magasin, hall), "debut": debut, "fin": fin, "auteur": auteur}
    bl = volume_bl_sortis(annee)["total"]
    restant = frappe.db.sql("""
        SELECT COALESCE(SUM(stock_value), 0) FROM (
            SELECT stock_value, ROW_NUMBER() OVER (PARTITION BY warehouse, item_code
                    ORDER BY posting_date DESC, posting_time DESC, creation DESC, name DESC) AS rang
            FROM `tabStock Ledger Entry`
            WHERE is_cancelled=0 AND warehouse IN %(depots)s AND posting_date <= %(fin)s
        ) derniers WHERE rang=1
    """, p)[0][0]
    base = flt(flt(bl) + flt(restant), PRECISION)
    resultat.update(bl=flt(bl, PRECISION), restant=flt(restant, PRECISION), base=base)
    recomptages = variations(employee=employee, debut=debut, fin=fin, depots=p["depots"])
    resultat["delta_inventaires"] = estimation_annuelle(employee, auteur, debut, fin, p["depots"], recomptages)
    resultat["recomptages"] = {cle: flt(sum(v[cle] for v in recomptages.values()), PRECISION)
                               for cle in ("hausse", "baisse", "net")}
    resultat["recomptages"]["nombre"] = len(recomptages)
    if auteur:
        nombre, hausse, baisse = frappe.db.sql("""
            SELECT COUNT(DISTINCT r.name), COALESCE(SUM(GREATEST(i.amount_difference, 0)), 0),
                   COALESCE(-SUM(LEAST(i.amount_difference, 0)), 0)
            FROM `tabStock Reconciliation` r JOIN `tabStock Reconciliation Item` i ON i.parent=r.name
            WHERE r.docstatus=1 AND r.owner=%(auteur)s AND r.posting_date BETWEEN %(debut)s AND %(fin)s
              AND i.warehouse IN %(depots)s
        """, p)[0]
        total = flt(flt(hausse) + flt(baisse), PRECISION)
        resultat.update(nombre=nombre, hausse=flt(hausse, PRECISION), baisse=flt(baisse, PRECISION), total_corrige=total,
                        taux_total=100 * total / base if base > 0 else None,
                        taux_baisse=100 * flt(baisse) / base if base > 0 else None)
    return resultat


def manques_physiques_valides(employee, annee, au):
    """Dernier comptage validé de chaque référence dans chaque dépôt ; les zones d'un article se compensent."""
    from customization_app import comptage_mensuel as c

    if not frappe.db.table_exists(c.DOCTYPE):
        return None
    fiches = frappe.get_all(c.DOCTYPE, filters={"employee": employee, "statut": c.VALIDE,
                             "mois": ["between", [f"{annee}-01-01", au]]},
                            fields=["feuille"], order_by="mois asc")
    derniers = {}
    depots = set(_entrepots())
    for fiche in fiches:
        feuille = json.loads(fiche.feuille)
        if not feuille.get("emplacements_complets"):
            continue
        articles = defaultdict(list)
        for ligne in feuille["lignes"]:
            if ligne["entrepot"] in depots and not ligne.get("defectueux"):
                articles[ligne["entrepot"], ligne["code"]].append(ligne)
        for cle, lignes in articles.items():
            ecart = sum(l["ecart"] for l in lignes)
            # Un article changé de zone ne crée pas de manque dans le dépôt.
            if ecart >= -EPS:
                derniers[cle] = 0.0
                continue
            compte = max(lignes, key=lambda l: l.get("compte_le") or "")
            taux = flt(compte.get("taux"))
            derniers[cle] = -ecart * taux if taux > 0 else None
    if not derniers or None in derniers.values():
        return None
    return flt(sum(derniers.values()), PRECISION)


def prime_ecarts_stock(employee, annee, grille, volume=0):
    from customization_app import precision_stock

    i = indicateurs_stock_annuels(employee, annee)
    critere = grille["indicateur"]
    attente = "La valeur des BL et du stock restant doit être positive pour appliquer le barème."
    if critere == precision_stock.INDICATEUR:
        constats = precision_stock.constats(employee, f"{annee}-01-01", i["au"], _entrepots())
        observe = bool(constats["observations"])
        if not observe:
            attente = "En attente d’un inventaire clôturé ou d’un comptage validé sans écart."
        resultat = precision_stock.calcul(grille["paliers"], i["base"], volume,
                                          constats["surplus"] if observe else None, constats["manques"] if observe else None)
        resultat.update(observations=constats["observations"], preuves=constats["preuves"])
        if i["base"] and i["base"] > 0:
            exemples = []
            for surplus, manque in ((0, 0), (10000, 0), (0, 10000), (10000, 10000), (20000, 20000)):
                essai = precision_stock.calcul(grille["paliers"], i["base"], volume, surplus, manque)
                exemples.append(dict(surplus=surplus, manques=manque, bonus=essai["bonus"], deduction=essai["deduction"],
                                     annuelle=flt(volume + essai["montant"], PRECISION)))
            resultat["scenarios"] = exemples
    elif critere == "Manques physiques validés":
        valeur = manques_physiques_valides(employee, annee, i["au"])
        if valeur is None:
            attente = "En attente d’un comptage validé et valorisé du Magasin ou du Hall."
        resultat = appliquer_bareme_ecarts(grille["paliers"], valeur, i["base"])
    else:
        champ = {"Corrections à la baisse": "baisse", "Valeur totale corrigée": "total_corrige"}[critere]
        valeur = i[champ]
        if valeur is None:
            attente = "Les données de réconciliation de cet employé sont indisponibles pour la période."
        resultat = appliquer_bareme_ecarts(grille["paliers"], valeur, i["base"])
    return dict(resultat, libelle=critere, attente=attente if resultat["montant"] is None else None,
                au=i["au"], bl=i["bl"], restant=i["restant"])


def reconciliations_stock_employe(employee: str, debut: str, fin: str) -> dict:
    """Pièces soumises par date comptable, attribuées au créateur. Somme signée de l'écart de valeur affiché."""
    auteur = frappe.db.get_value("Employee", employee, "user_id")
    montants = []
    if auteur:
        montants = frappe.db.sql("""
            SELECT c.default_currency AS devise, COUNT(*) AS nombre,
                   COALESCE(SUM(r.difference_amount), 0) AS ecart_net
            FROM `tabStock Reconciliation` r
            JOIN tabCompany c ON c.name = r.company
            WHERE r.owner = %s AND r.docstatus = 1 AND r.posting_date BETWEEN %s AND %s
            GROUP BY c.default_currency ORDER BY c.default_currency
        """, (auteur, debut, fin), as_dict=True)
    return {"nombre": sum(m.nombre for m in montants), "montants": montants, "compte_lie": bool(auteur)}


def mouvement_gere(debut: str, fin: str, sa: dict | None = None) -> dict:
    """Le mouvement de vente qu'il gère, HT, retours en moins, hors main-d'œuvre et livraison : les ventes sorties du
    Hall, et celles des commandes Aramex (termes « Livraison Aramex » ou bordereau, comme aramex_stock) sorties
    d'ailleurs — une ligne n'est comptée qu'une fois. Mois par mois."""
    from customization_app import rapport_prime as R
    from customization_app.aramex_stock import TERMES_ARAMEX

    sa = sa or {"hall": True, "aramex": True}
    _magasin, hall = _entrepots()
    rows = frappe.db.sql("""
        SELECT DATE_FORMAT(dn.posting_date, '%%Y-%%m') AS mois,
               (i.warehouse = %(hall)s) AS au_hall,
               (COALESCE(so.payment_terms_template, '') = %(termes)s OR COALESCE(so.custom_bordereau_aramex, '') != '') AS aramex,
               SUM(i.base_net_amount) AS ht, COUNT(DISTINCT dn.name) AS bl
        FROM `tabDelivery Note Item` i
        JOIN `tabDelivery Note` dn ON dn.name = i.parent
        LEFT JOIN `tabSales Order` so ON so.name = i.against_sales_order
        WHERE dn.docstatus = 1 AND dn.posting_date BETWEEN %(d)s AND %(f)s
          AND COALESCE(i.item_group, '') NOT IN %(grp)s AND COALESCE(i.item_code, '') NOT IN %(codes)s
          AND (i.warehouse = %(hall)s OR COALESCE(so.payment_terms_template, '') = %(termes)s
               OR COALESCE(so.custom_bordereau_aramex, '') != '')
        GROUP BY mois, au_hall, aramex
    """, {"d": debut, "f": fin, "hall": hall or "", "termes": TERMES_ARAMEX,
          "grp": R.GROUPES_NON_ELIGIBLES, "codes": R.CODES_NON_ELIGIBLES}, as_dict=True)
    par_mois = defaultdict(lambda: {"hall": 0.0, "aramex": 0.0, "bl_hall": 0, "bl_aramex": 0})
    for r in rows:
        cote = "hall" if cint(r.au_hall) and sa.get("hall") else "aramex" if cint(r.aramex) and sa.get("aramex") else None
        if not cote:
            continue
        par_mois[r.mois][cote] += flt(r.ht)
        par_mois[r.mois]["bl_" + cote] += cint(r.bl)
    mois = [{"mois": m, "hall": flt(v["hall"], PRECISION), "aramex": flt(v["aramex"], PRECISION),
             "total": flt(v["hall"] + v["aramex"], PRECISION), "bl_hall": v["bl_hall"], "bl_aramex": v["bl_aramex"]}
            for m, v in sorted(par_mois.items())]
    tot = {k: flt(sum(m[k] for m in mois), PRECISION) for k in ("hall", "aramex", "total")}
    return {**tot, "bl_hall": sum(m["bl_hall"] for m in mois), "bl_aramex": sum(m["bl_aramex"] for m in mois),
            "mois": mois, "debut": str(debut), "fin": str(fin), "regles": {"hall": bool(sa.get("hall")), "aramex": bool(sa.get("aramex"))}}


def renforts_par_commande(commandes, chefs) -> dict[str, set]:
    """{commande: employés en renfort d'un des `chefs` (ceux payés sur la construction) sur une tâche non annulée
    rattachée à la commande} — une livraison, une visite ou une absence n'en font pas une aide à la construction."""
    from customization_app import renfort as RF

    commandes, chefs = [c for c in set(commandes or []) if c], [c for c in set(chefs or []) if c]
    if not commandes or not chefs or not RF.actif():
        return {}
    out = defaultdict(set)
    for r in frappe.db.sql(f"""
        SELECT t.commande_client AS commande, r.employe
        FROM `tab{RF.DOCTYPE_TACHE}` t
        JOIN `tab{RF.ENFANT}` r ON r.parent = t.name AND r.parenttype = %(dt)s AND r.parentfield = %(champ)s
        WHERE t.commande_client IN %(c)s AND t.custom_choix_du_staff IN %(chefs)s AND t.status != 'Cancelled'
          AND COALESCE(t.custom_type_dintervention, '') NOT IN %(hors)s
    """, {"dt": RF.DOCTYPE_TACHE, "champ": RF.CHAMP, "c": tuple(commandes), "chefs": tuple(chefs),
          "hors": TYPES_HORS_CONSTRUCTION}, as_dict=True):
        out[r.commande].add(r.employe)
    return dict(out)


# --------------------------------------------------------------------------- les conditions d'un trimestre

def conditions_stock(employee: str, debut: str, fin: str, sa: dict) -> list[dict]:
    z = _zones(debut, fin)
    c = _comptages(debut, fin)
    v = _verifications(employee, debut, fin)
    perte = max(0.0, -c["net"])
    ratio = perte / c["valeur"] if c["valeur"] > EPS else None
    taux_v = v["faites"] / v["prevues"] if v["prevues"] else None
    return [
        {"cle": "zones", "libelle": "Toutes les zones du Magasin comptées",
         "ok": z["total"] > 0 and z["comptees"] >= z["total"],
         "mesure": f"{z['comptees']} / {z['total']} zones" + (f" — manquent : {', '.join(z['manquantes'][:12])}"
                                                                + (" …" if len(z["manquantes"]) > 12 else "") if z["manquantes"] else ""),
         "detail": z},
        {"cle": "ecart", "libelle": f"Perte nette des comptages ≤ {pourcent(sa['ecart_max'])} de la valeur comptée",
         "ok": ratio is not None and ratio <= sa["ecart_max"] + EPS,
         "mesure": "rien compté" if ratio is None else
                   f"perte nette {nombre(perte)} DT sur {nombre(c['valeur'])} DT comptés = {pourcent(ratio, 2)}"
                   f" (en plus {nombre(c['surplus'])}, en moins {nombre(c['manque'])})",
         "detail": c},
        {"cle": "verifications", "libelle": f"Vérifications des véhicules faites ≥ {pourcent(sa['verifications_min'], 0)}",
         "ok": taux_v is None or taux_v >= sa["verifications_min"] - EPS,
         "mesure": "aucune prévue" if taux_v is None else
                   f"{v['faites']} / {v['prevues']} faites ({pourcent(taux_v, 0)})"
                   + (f" · {v['annulees']} annulée{'s' if v['annulees'] > 1 else ''}, non comptée{'s' if v['annulees'] > 1 else ''}" if v["annulees"] else ""),
         "detail": v},
    ]


def _bloc_stock_mensuel(employee, mois, fin, trimestre, sa, en_cours):
    from customization_app.comptage_mensuel import DOCTYPE, VALIDE, _publie, annonce_publication, type_comptage

    doc = frappe.db.get_value(DOCTYPE, {"employee": employee, "mois": mois},
                              ["name", "statut", "ecart_net", "valeur_comptee", "publie_le"], as_dict=True)
    valide = bool(doc and doc.statut == VALIDE)
    statut = doc.statut if doc else "Contrôle à ouvrir"
    if not valide and not _publie(employee, mois, doc.publie_le if doc else None):
        statut = annonce_publication(employee, mois)
    ratio = max(0.0, -doc.ecart_net) / doc.valeur_comptee if valide and doc.valeur_comptee > EPS else None
    v = _verifications(employee, str(mois), str(fin))
    vehicules_ok = not v["prevues"] or v["faites"] / v["prevues"] >= sa["verifications_min"] - EPS
    conditions = [
        {"cle": "zones", "libelle": f"Comptage {type_comptage(mois).lower()} du Magasin et du Hall validé", "ok": valide, "mesure": statut},
        {"cle": "ecart", "libelle": f"Perte nette ≤ {pourcent(sa['ecart_max'])} de la valeur comptée",
         "ok": ratio is not None and ratio <= sa["ecart_max"] + EPS,
         "mesure": pourcent(ratio, 2) if ratio is not None else ("Valeur comptée nulle" if valide else "En attente de validation")},
        {"cle": "verifications", "libelle": f"Vérifications des véhicules faites ≥ {pourcent(sa['verifications_min'], 0)}",
         "ok": vehicules_ok, "mesure": (f"{v['faites']} / {v['prevues']} faites" if v["prevues"] else "Aucune prévue"),
         "detail": v},
    ]
    part = part_des_conditions(conditions) if valide else 0
    return {"type": LIGNE_BLOC_STOCK, "trimestre": trimestre, "mois": str(mois)[:7], "debut": str(mois),
            "fin": str(fin), "date_tache": str(fin), "plein": sa["bloc_stock"], "part_bloc": part,
            "prime": flt(sa["bloc_stock"] * part, PRECISION), "mois_payes": 1, "conditions": conditions,
            "en_cours": en_cours, "part": 0.0, "client": None}


def conditions_achats(debut: str, fin: str, sa: dict) -> list[dict]:
    """Bloc ACHATS LOCAUX : les ruptures et les hausses de prix (la saisie des factures a son bloc depuis le 10/12/2026)."""
    r = _ruptures(debut, fin, sa["jours_suivi"], sa.get("rotation_min", 1))
    h = _hausses(debut, fin, sa["hausse_max"])
    sans_mot = [x for x in h if not x["explique"]]
    pires = sorted(r["par_article"].items(), key=lambda x: -x[1])[:10]
    rotation = sa.get("rotation_min", 1)
    return [
        {"cle": "ruptures", "libelle": f"Articles achetés localement en rupture ≤ {nombre(sa['ruptures_max'], 1).rstrip('0').rstrip(',')} en moyenne"
                                       f" (hors machines osmoseurs et adoucisseurs, sortis au moins {rotation} fois en {sa['jours_suivi']} jours)",
         "ok": r["moyenne"] <= sa["ruptures_max"] + EPS,
         "mesure": f"{nombre(r['moyenne'], 1)} en moyenne sur {r['jours']} jour{'s' if r['jours'] > 1 else ''}"
                   f" · {len(r['derniers'])} le dernier jour",
         "detail": {"moyenne": r["moyenne"], "jours": r["jours"], "derniers": r["derniers"][:30],
                    "pires": [{"item_code": a, "item_name": r["noms"].get(a), "jours": j} for a, j in pires],
                    "articles": r.get("articles")}},
        {"cle": "prix", "libelle": f"Aucune hausse de plus de {pourcent(sa['hausse_max'], 0)} sans commentaire sur la facture",
         "ok": not sans_mot,
         "mesure": "aucune hausse" if not h else
                   f"{len(sans_mot)} hausse{'s' if len(sans_mot) > 1 else ''} sans commentaire sur {len(h)}",
         "detail": {"hausses": h}},
    ]


def conditions_factures(debut: str, fin: str, sa: dict) -> list[dict]:
    """Bloc FACTURES SAISIES (sa décision du 10/12/2026, 40 DT par mois) : les factures d'achat locales DATÉES du mois,
    qui que soit celui qui les saisit, entrées dans ERPNext avec leur pièce dans les 48 heures (2 jours, dimanche non
    compté). Une facture saisie en retard compte dans le mois de sa date."""
    f = saisies_a_temps(_factures_locales(debut, fin, par_date_facture=True), sa["delai_saisie"])
    en_retard = [x for x in f if not x["ok"]]
    taux = (len(f) - len(en_retard)) / len(f) if f else None
    heures = cint(sa["delai_saisie"]) * 24
    return [{"cle": "saisies", "libelle": f"Factures d’achat locales saisies avec leur pièce sous {heures} h (dimanche non compté) ≥ {pourcent(sa['saisies_min'], 0)}",
             "ok": taux is None or taux >= sa["saisies_min"] - EPS,
             "mesure": "aucune facture datée du mois" if taux is None else f"{len(f) - len(en_retard)} / {len(f)} à temps ({pourcent(taux, 0)})",
             "detail": {"factures": len(f), "en_retard": [{"name": x["name"], "supplier": x["supplier"], "jours": x["jours"],
                                                           "fichiers": cint(x["fichiers"])} for x in en_retard]}}]


def _bls_en_attente(debut: str, fin: str) -> list[dict]:
    """Les BL du Magasin ENTRÉS en attente du magasinier entre `debut` et `fin` (premier passage « En attente validation
    magasin » de leur historique), hors retours et annulés : qui les a fait sortir, quand, et la tâche de leur commande."""
    if not frappe.db.has_column("Delivery Note", "custom_sorti_par"):
        return []
    d, f = str(getdate(debut)), f"{getdate(fin)} 23:59:59"
    bls = frappe.db.sql("""
        SELECT dn.name, dn.customer_name AS client, dn.creation, dn.docstatus, dn.workflow_state,
               dn.custom_sorti_par AS sorti_par, dn.custom_sorti_le AS sorti_le,
               dn.custom_sortie_verification AS verification, dn.custom_verifie_le AS verifie_le,
               COALESCE(NULLIF(dn.custom_commande, ''),
                        (SELECT MIN(i.against_sales_order) FROM `tabDelivery Note Item` i WHERE i.parent = dn.name)) AS commande
        FROM `tabDelivery Note` dn
        WHERE dn.is_return = 0 AND dn.docstatus < 2 AND dn.custom_requires_store_approval = 1
          AND dn.creation BETWEEN %(d0)s AND %(f)s
    """, {"d0": str(getdate(debut) - timedelta(days=31)), "f": f}, as_dict=True)
    if not bls:
        return []
    demandes = {}
    for v in frappe.db.sql("""
        SELECT docname, creation, data FROM `tabVersion`
        WHERE ref_doctype = 'Delivery Note' AND docname IN %(n)s AND data LIKE %(m)s ORDER BY creation
    """, {"n": tuple(b.name for b in bls), "m": f"%{EN_ATTENTE}%"}, as_dict=True):
        try:
            changes = json.loads(v.data).get("changed") or []
        except ValueError:
            continue
        if any(c[0] == "workflow_state" and c[2] == EN_ATTENTE for c in changes if len(c) == 3):
            demandes.setdefault(v.docname, v.creation)
    bls = [b for b in bls if b.name in demandes and d <= str(demandes[b.name]) <= f]
    commandes = tuple({b.commande for b in bls if b.commande}) or ("",)
    taches = defaultdict(list)
    for t in frappe.db.sql("""
        SELECT commande_client, starts_on FROM `tabTache de travail`
        WHERE commande_client IN %(c)s AND starts_on IS NOT NULL AND status != 'Cancelled' ORDER BY starts_on
    """, {"c": commandes}, as_dict=True):
        taches[t.commande_client].append(t.starts_on)
    for b in bls:
        b.demande = demandes[b.name]
        b.tache = next((t for t in taches.get(b.commande, []) if get_datetime(t) > get_datetime(b.demande)), None)
    return bls


def conditions_bl(emp, debut: str, fin: str, sa: dict, maintenant=None) -> list[dict]:
    """Bloc VALIDATION DES BL (ses décisions du 10/12/2026) : les BL du Magasin qu'il approuve dans les `bl_heures`
    heures ouvrées (ou avant leur tâche), au plus `bl_bloques_max` BL en retard de plus d'un jour ouvré, et les sorties
    exceptionnelles des autres vérifiées dans le jour ouvré. Un BL approuvé par un autre magasinier principal ne compte
    pas ; une sortie exceptionnelle ne compte pas contre son délai (il était absent) mais se vérifie à temps."""
    maintenant = get_datetime(maintenant or now_datetime())
    user = emp.get("user_id")
    bls = _bls_en_attente(debut, fin)
    siens, sorties = [], []
    for b in bls:
        if b.docstatus == 1 and b.verification:                      # sortie exceptionnelle (ou validation automatique)
            sorties.append({**b, **verification_a_temps(b.sorti_le or b.demande, b.verifie_le, maintenant)})
        elif b.docstatus == 1 and user and b.sorti_par == user:      # approuvé par lui
            siens.append({**b, **etat_bl(b.demande, b.sorti_le, b.tache, sa["bl_heures"], maintenant)})
        elif b.docstatus == 0 and b.workflow_state == EN_ATTENTE:
            siens.append({**b, **etat_bl(b.demande, None, b.tache, sa["bl_heures"], maintenant)})
    mesures = [x for x in siens if not x["attend"] or x["echu"]]          # en attente dans les délais : pas encore jugé
    a_temps = [x for x in mesures if x["a_temps"]]
    taux = len(a_temps) / len(mesures) if mesures else None
    bloques = [x for x in siens if x["bloque"]]
    s_mesurees = [x for x in sorties if not x["attend"] or x["echu"]]
    s_ok = [x for x in s_mesurees if x["a_temps"]]
    taux_s = len(s_ok) / len(s_mesurees) if s_mesurees else None
    heures = nombre(sa["bl_heures"], 1).replace(",0", "")

    def court(x):
        return {"name": x["name"], "client": x.get("client"), "demande": str(x["demande"])[:16], "heures": x["heures"],
                "retard": x.get("retard"), "attend": x["attend"], "tache": str(x["tache"])[:16] if x.get("tache") else None}

    return [
        {"cle": "bl_delai", "libelle": f"BL du Magasin approuvés dans les {heures} heures ouvrées (ou avant leur tâche) ≥ {pourcent(sa['bl_min'], 0)}",
         "ok": taux is None or taux >= sa["bl_min"] - EPS,
         "mesure": "aucun BL à approuver" if taux is None else f"{len(a_temps)} / {len(mesures)} à temps ({pourcent(taux, 0)})",
         "detail": {"en_retard": [court(x) for x in mesures if not x["a_temps"]][:30]}},
        {"cle": "bl_bloques", "libelle": f"Au plus {sa['bl_bloques_max']} BL en retard de plus d’un jour ouvré",
         "ok": len(bloques) <= sa["bl_bloques_max"],
         "mesure": f"{len(bloques)} BL" + (f" ({', '.join(x['name'] for x in bloques[:5])})" if bloques else ""),
         "detail": {"bloques": [court(x) for x in bloques][:30]}},
        {"cle": "bl_verifs", "libelle": f"Sorties exceptionnelles vérifiées dans le jour ouvré ≥ {pourcent(sa['bl_min'], 0)}",
         "ok": taux_s is None or taux_s >= sa["bl_min"] - EPS,
         "mesure": "aucune sortie exceptionnelle" if taux_s is None else f"{len(s_ok)} / {len(s_mesurees)} vérifiées à temps",
         "detail": {"en_retard": [{"name": x["name"], "client": x.get("client"), "heures": x["heures"], "attend": x["attend"]}
                                  for x in s_mesurees if not x["a_temps"]][:30]}},
    ]


def _bloc_mensuel(typ, mensuel, conditions, mois, fin, trimestre, en_cours) -> dict:
    part = part_des_conditions(conditions)
    return {"type": typ, "trimestre": trimestre, "mois": str(mois)[:7], "debut": str(mois), "fin": str(fin),
            "date_tache": str(fin), "plein": flt(mensuel, PRECISION), "part_bloc": part,
            "prime": flt(flt(mensuel) * part, PRECISION), "mois_payes": 1, "conditions": conditions,
            "en_cours": en_cours, "part": 0.0, "client": None}


def lignes(emp, annee: int, debut: str, fin: str, sa: dict, aujourd_hui=None) -> list[dict]:
    """Les lignes de la prime « Stock & achats » d'un employé pour l'année : par trimestre écoulé ou en cours depuis la
    date de départ, un bloc stock et un bloc achats (avec leurs conditions) ; chaque mois depuis `depuis_factures_bl`,
    un bloc factures saisies et un bloc validation des BL ; puis ses conteneurs rangés dans l'année, et ceux pas
    encore rangés (à zéro). Forme des lignes de main-d'œuvre : `part` 0, `client` None."""
    from customization_app.rapport_prime import TRIMESTRES, bornes_trimestre, trimestre_de

    aujourd_hui = getdate(aujourd_hui or nowdate())
    maintenant = now_datetime() if aujourd_hui == getdate(nowdate()) else datetime.combine(aujourd_hui, FERMETURE)
    depuis, out = sa.get("depuis"), []
    depuis_stock = sa.get("depuis_stock")
    depuis_fb = sa.get("depuis_factures_bl")
    for q in TRIMESTRES:
        d_q, f_q = bornes_trimestre(annee, q)
        fin_m = min(f_q, str(aujourd_hui), str(fin))
        if fin_m < max(d_q, str(debut)):
            continue
        en_cours = str(aujourd_hui) < f_q
        if depuis_stock:
            mois = get_first_day(max(d_q, depuis_stock, str(debut)))
            while str(mois) <= fin_m:
                out.append(_bloc_stock_mensuel(emp.name, mois, min(get_last_day(mois), getdate(fin_m)), q, sa, en_cours))
                mois = add_months(mois, 1)
        if depuis_fb and fin_m >= depuis_fb:
            mois = get_first_day(max(d_q, depuis_fb, str(debut)))
            while str(mois) <= fin_m:
                fin_mois = min(get_last_day(mois), getdate(fin_m))
                out.append(_bloc_mensuel(LIGNE_BLOC_FACTURES, sa["bloc_factures"],
                                         conditions_factures(str(mois), str(get_last_day(mois)), sa), mois, fin_mois, q, en_cours))
                out.append(_bloc_mensuel(LIGNE_BLOC_BL, sa["bloc_bl"], conditions_bl(emp, str(mois), str(fin_mois), sa, maintenant),
                                         mois, fin_mois, q, en_cours))
                mois = add_months(mois, 1)
        if not depuis or fin_m < depuis:
            continue
        debut_m = max(d_q, depuis)
        blocs = [(LIGNE_BLOC_ACHATS, sa["bloc_achats"], conditions_achats, f_q)]
        fin_ancien_stock = min(f_q, str(getdate(depuis_stock) - timedelta(days=1))) if depuis_stock else f_q
        if debut_m <= fin_ancien_stock:
            blocs.insert(0, (LIGNE_BLOC_STOCK, sa["bloc_stock"], None, fin_ancien_stock))
        for typ, mensuel, calcul, fin_bloc in blocs:
            borne = min(fin_m, fin_bloc)
            conditions = calcul(debut_m, borne, sa) if calcul else conditions_stock(emp.name, debut_m, borne, sa)
            mois = mois_comptes(d_q, fin_bloc, depuis)
            plein = flt(mensuel * mois, PRECISION)
            part = part_des_conditions(conditions)
            out.append({"type": typ, "trimestre": q, "debut": debut_m, "fin": borne, "date_tache": borne,
                        "plein": plein, "part_bloc": part, "prime": flt(plein * part, PRECISION), "mois_payes": mois,
                        "conditions": conditions, "en_cours": en_cours, "part": 0.0, "client": None})
    for c in sa.get("conteneurs") or []:
        if c["employee"] != emp.name:
            continue
        p = prime_conteneur(c["montant"], c["arrivee"], c["range_le"], sa["delais_conteneur"], aujourd_hui)
        if not p:
            continue
        if c.get("a_valider"):
            # Terminé mais pas encore validé par la direction : le délai est connu, rien n'est payé.
            p = {**p, "prime": 0.0, "termine": False, "a_valider": True}
        jour = getdate(c["range_le"]) if c["range_le"] and not c.get("a_valider") else None
        if jour and jour.year != cint(annee):
            continue
        if not jour and (getdate(c["arrivee"]).year > cint(annee) or aujourd_hui.year != cint(annee)):
            continue
        out.append({"type": LIGNE_CONTENEUR, "trimestre": trimestre_de(jour) if jour else None,
                    "date_tache": str(jour or c["arrivee"]), "arrivee": c["arrivee"], "range_le": c["range_le"],
                    "montant": c["montant"], "facture": c.get("facture"), "remarque": c.get("remarque"),
                    "delais": list(sa["delais_conteneur"]), **p, "part": 0.0, "client": None})
    return out
