"""Prime « Relation client » : la responsable de la relation client, de l'administration et du SAV (Salma).

SES DÉCISIONS du 09/12/2026 :
- DETTES : sur les dettes qui lui sont confiées (relance_responsable), l'argent encaissé après une relance PAR
  TÉLÉPHONE qu'elle a notée (page « Relance paiements ») lui rapporte 3 % s'il arrive dans les 7 jours, 1 % dans les
  30 jours, 0,5 % dans les 60 jours, rien au-delà ; seulement les dettes dont le bon de livraison avait au moins 30
  jours le jour de la relance (un client qui paie de lui-même ne rapporte rien) ;
- DESIGN D'EMBALLAGE : 50 DT par design validé par la direction, 100 % s'il est remis dans les 3 jours après la
  demande, 50 % de 3 à 7 jours, rien au-delà. Le délai court de la demande (création de la fiche, ou date posée par la
  direction) jusqu'au jour où elle l'envoie à la validation : une validation tardive ne lui coûte rien ;
- CAPACITÉ DU PLANNING : seulement les techniciens (poste « Technicien… »), 5 interventions par jour de présence, du
  lundi au samedi, congés et jours fériés retirés ;
- FIN D'ANNÉE : barème par tranches sur le CA HT livré des commandes d'entretien et de réparation, SANS les machines
  (déjà payées au vendeur) ni la livraison ;
- PROSPECTION : une case sur sa carte, à définir.

MA PROPOSITION, ACCEPTÉE (« oui pour les autres ») — montants et seuils réglables dans Config Prime, onglet
« Relation client » ; deux blocs mensuels payés par part égale de conditions tenues (comme « Stock & achats ») :
- PLANNING (60 DT) : remplissage ≥ 85 % de la capacité ; ses rendez-vous tenus ≥ 75 % ; au plus 2 annulations
  « Retard Aqua World » ;
- CLIENTS & CAISSE (40 DT) : appels des listes du jour faits au plus tard le lendemain ≥ 85 % ; commandes du site
  prises en main sous 24 h (le dimanche ne compte pas) ≥ 90 % ; rendez-vous annulés rappelés ou reprogrammés sous
  3 jours ≥ 80 % ; au plus 1 caisse comptée en retard ; « Pas content » des avis clients pris en charge sous 48 h
  ≥ 90 % (avis envoyés à partir du 02/01/2027) ;
- EN PLUS : 1,5 DT par intervention au-delà de 85 % de remplissage.
Rien n'est payé tant que la date de départ (`date_relation_client`) est vide. Rien à mesurer = condition tenue (question
posée le 09/12, sans réponse).

Le calcul vit ici ; rapport_prime (module des primes, tenu par Codex) l'appelle pour un employé réglé en mode
« Relation client ». Les lignes ont la forme des lignes « Stock & achats » (`part` 0, `client` None). Les fonctions
marquées PURE ne lisent rien : elles se testent sans site.
"""
from __future__ import annotations

import json
import math
from collections import defaultdict
from datetime import date, timedelta

import frappe
from frappe.utils import (add_months, cint, flt, format_date, get_datetime, get_first_day, get_last_day, getdate,
                          now_datetime, nowdate)

MODE = "Relation client"
LIGNE_BLOC_RDV, LIGNE_BLOC_SUIVI = "bloc_rdv", "bloc_suivi"
LIGNE_VOLUME, LIGNE_DETTE, LIGNE_DESIGN = "volume", "dette", "design"
TYPES = (LIGNE_BLOC_RDV, LIGNE_BLOC_SUIVI, LIGNE_VOLUME, LIGNE_DETTE, LIGNE_DESIGN)
NOMS = {LIGNE_BLOC_RDV: "Planning", LIGNE_BLOC_SUIVI: "Clients & caisse", LIGNE_VOLUME: "Interventions en plus",
        LIGNE_DETTE: "Dettes encaissées après ses relances", LIGNE_DESIGN: "Designs d'emballage"}
#: Valeurs de départ des réglages (Config Prime, onglet « Relation client ») — noms de champs = clés
DEFAUTS = {
    "date_relation_client": None,
    # Planning
    "bloc_rdv_mois": 60.0, "interventions_jour": 5, "remplissage_min": 85.0, "rdv_tenus_min": 75.0, "retards_max": 2,
    # Clients & caisse
    "bloc_suivi_mois": 40.0, "appels_delai_jours": 1, "appels_min": 85.0, "commandes_web_heures": 24,
    "commandes_web_min": 90.0, "recontact_jours": 3, "recontact_min": 80.0, "caisses_en_retard_max": 1,
    "pas_content_heures": 48, "pas_content_min": 90.0,
    # En plus
    "bonus_intervention": 1.5,
    # Dettes (ses taux du 09/12/2026)
    "dette_age_min_jours": 30, "dette_taux_7": 3.0, "dette_taux_30": 1.0, "dette_taux_60": 0.5,
    "dette_plafond_mois": 200.0,                        # sa décision du 09/12/2026 ; 0 = sans plafond
    # Designs d'emballage (sa règle du 09/12/2026)
    "design_montant": 50.0, "design_jours_100": 3, "design_jours_50": 7,
}
#: Les cases de sa carte de prime, dans l'ordre. « à définir » : la case est affichée, rien n'est calculé.
CASES = (
    {"cle": LIGNE_BLOC_RDV, "titre": "Planning", "etat": "accepté"},
    {"cle": LIGNE_BLOC_SUIVI, "titre": "Clients & caisse", "etat": "accepté"},
    {"cle": LIGNE_VOLUME, "titre": "Interventions en plus", "etat": "accepté",
     "regle": "1,5 DT par intervention au-delà de 85 % de la capacité des techniciens"},
    {"cle": LIGNE_DETTE, "titre": "Dettes encaissées après ses relances", "etat": "décidé",
     "regle": "relance par téléphone : 3 % de l'encaissé sous 7 jours, 1 % sous 30 jours, 0,5 % sous 60 jours ; "
              "200 DT au plus par mois"},
    {"cle": LIGNE_DESIGN, "titre": "Designs d'emballage", "etat": "décidé",
     "regle": "50 DT par design validé : 100 % remis dans les 3 jours, 50 % de 3 à 7 jours, rien au-delà"},
    {"cle": "prospection", "titre": "Prospection", "etat": "à définir"},
)
TACHE = "Tache de travail"
LISTE = "Liste Appelle Entretien"
LIGNE_LISTE = "Appelle Client"
CHAMP_APPELE = "a_été_appelé"
DESIGN = "Design Emballage"
AVIS = "Avis Entretien"
#: les listes du jour ; les autres (Requalification, Zone partenaire, Hors secteur) sont des campagnes sur plusieurs jours
LISTES_DU_JOUR = ("Normal", "Relance", "Urgence")
TYPES_RDV = ("Entretien", "Réparation", "Installation")
TYPES_CA = ("Entretien", "Réparation")
#: annulations qui ne tiennent pas à la prise de rendez-vous
RETARD_AQUA_WORLD = "Retard Aqua World"
ANNULATIONS_NON_IMPUTABLES = (RETARD_AQUA_WORLD, "Machine reprise à l'atelier")
#: une machine reprise à l'atelier n'appelle pas de rappel du client pour un nouveau rendez-vous
SANS_RAPPEL = ("Machine reprise à l'atelier",)
#: les techniciens comptés dans la capacité : leur poste commence par ce mot (« Technicien installation et maintenance »)
POSTE_TECHNICIEN = "Technicien"
#: une relance par téléphone notée depuis « Relance paiements » (relance_responsable.MARQUEUR_PAIEMENT)
RELANCE_TELEPHONE = "[RELANCE-PAIEMENT] | Téléphone"
DETTE_DELAIS = (7, 30, 60)
#: comptes qui ne font pas une « prise en main » d'une commande du site
ROBOTS = ("Administrator", "Guest")
#: dans la base de fin d'année, ses propres commandes comptent sans la main-d'œuvre ni la livraison (sa décision du
#: 09/12/2026) ; les commandes d'entretien / réparation comptent en entier
HORS_SES_COMMANDES = ("Main d’œuvre", "Livraison")
TRIMESTRES = ("Q1", "Q2", "Q3", "Q4")
EPS = 1e-6
PRECISION = 3


# --------------------------------------------------------------------------- réglages

def config(cfg) -> dict:
    """Les réglages tels qu'enregistrés (`cfg` : le doc Config Prime, ou None). Sans date de départ : aucun bloc."""
    def v(champ):
        x = cfg.get(champ) if cfg else None
        return DEFAUTS[champ] if x in (None, "") else x

    depuis = v("date_relation_client")
    return {"depuis": str(getdate(depuis)) if depuis else None,
            "bloc_rdv": flt(v("bloc_rdv_mois")), "par_jour": cint(v("interventions_jour")) or DEFAUTS["interventions_jour"],
            "remplissage_min": flt(v("remplissage_min")) / 100.0, "rdv_tenus_min": flt(v("rdv_tenus_min")) / 100.0,
            "retards_max": cint(v("retards_max")),
            "bloc_suivi": flt(v("bloc_suivi_mois")), "appels_delai": cint(v("appels_delai_jours")),
            "appels_min": flt(v("appels_min")) / 100.0,
            "web_heures": cint(v("commandes_web_heures")) or DEFAUTS["commandes_web_heures"],
            "web_min": flt(v("commandes_web_min")) / 100.0,
            "recontact_jours": cint(v("recontact_jours")), "recontact_min": flt(v("recontact_min")) / 100.0,
            "caisses_retard_max": cint(v("caisses_en_retard_max")),
            "pas_content_heures": cint(v("pas_content_heures")) or DEFAUTS["pas_content_heures"],
            "pas_content_min": flt(v("pas_content_min")) / 100.0,
            "bonus_intervention": flt(v("bonus_intervention")),
            "dette_age_min": cint(v("dette_age_min_jours")),
            "dette_taux": tuple(flt(v(c)) / 100.0 for c in ("dette_taux_7", "dette_taux_30", "dette_taux_60")),
            "dette_plafond": flt(v("dette_plafond_mois")),
            "design_montant": flt(v("design_montant")),
            "design_delais": (cint(v("design_jours_100")), cint(v("design_jours_50")))}


def config_enregistree() -> dict:
    """Les réglages lus dans Config Prime (valeurs de départ pour un champ absent)."""
    try:
        return config(frappe.get_cached_doc("Config Prime"))
    except Exception:
        return config(None)


def regles(rc: dict) -> dict:
    """Pour l'écran et le PDF : les réglages lisibles tels quels."""
    return {k: (list(v) if isinstance(v, tuple) else v) for k, v in (rc or {}).items()}


def resume(rc: dict) -> tuple[str, list[str]]:
    """PURE. Sa prime en clair pour l'onglet « Primes » : une phrase (sans la date de départ, ajoutée par l'appelant)
    et les conditions, chiffres tirés des réglages (`rc` : `config()` ou `regles()`)."""
    if not (rc or {}).get("depuis"):
        return "règles proposées, date de départ à définir.", []
    bloc = flt(rc["bloc_rdv"]) + flt(rc["bloc_suivi"])
    quand = ("le jour même" if not rc["appels_delai"] else "au plus tard le lendemain" if rc["appels_delai"] == 1
             else f"sous {rc['appels_delai']} jours")
    dette = " / ".join(f"{pourcent(t, 1).replace(',0 ', ' ')} sous {j} jours"
                       for t, j in zip(rc["dette_taux"], DETTE_DELAIS))
    plafond = f", {nombre(rc['dette_plafond'])} DT au plus par mois" if flt(rc["dette_plafond"]) > 0 else ""
    j100, j50 = rc["design_delais"]
    texte = (f"jusqu’à {nombre(bloc)} DT par mois en deux blocs ({NOMS[LIGNE_BLOC_RDV]} {nombre(rc['bloc_rdv'])} DT, "
             f"{NOMS[LIGNE_BLOC_SUIVI]} {nombre(rc['bloc_suivi'])} DT) : chaque condition tenue rapporte sa part du bloc, "
             "un mois sans rien à mesurer compte comme tenu. S’y ajoutent les interventions en plus, les dettes "
             "encaissées après ses relances, les designs d’emballage et la prime de fin d’année.")
    conditions = [
        f"{NOMS[LIGNE_BLOC_RDV]} ({nombre(rc['bloc_rdv'])} DT, un tiers par condition) · planning des techniciens rempli "
        f"≥ {pourcent(rc['remplissage_min'])} ({rc['par_jour']} interventions par jour de présence) · rendez-vous "
        f"planifiés qui ont eu lieu ≥ {pourcent(rc['rdv_tenus_min'])} · au plus {rc['retards_max']} rendez-vous "
        f"annulé(s) « {RETARD_AQUA_WORLD} ».",
        f"{NOMS[LIGNE_BLOC_SUIVI]} ({nombre(rc['bloc_suivi'])} DT, un cinquième par condition) · clients des listes du "
        f"jour appelés {quand} ≥ {pourcent(rc['appels_min'])} · commandes du site prises en main sous "
        f"{rc['web_heures']} h ≥ {pourcent(rc['web_min'])} (le dimanche ne compte pas) · rendez-vous annulés rappelés "
        f"sous {rc['recontact_jours']} jours ≥ {pourcent(rc['recontact_min'])} · au plus {rc['caisses_retard_max']} "
        f"caisse(s) comptée(s) après son jour · « Pas content » pris en charge sous {rc['pas_content_heures']} h "
        f"≥ {pourcent(rc['pas_content_min'])}.",
        f"{NOMS[LIGNE_VOLUME]} · {nombre(rc['bonus_intervention'], 1)} DT par intervention des techniciens au-delà de "
        f"{pourcent(rc['remplissage_min'])} de leur capacité du mois.",
        f"{NOMS[LIGNE_DETTE]} · dettes de {rc['dette_age_min']} jours et plus payées après sa relance par téléphone : "
        f"{dette} après la relance{plafond}.",
        f"{NOMS[LIGNE_DESIGN]} · {nombre(rc['design_montant'])} DT par design validé par la direction : 100 % remis "
        f"dans les {j100} jours, 50 % jusqu’à {j50} jours, rien au-delà.",
        "Prime de fin d’année · barème par tranches sur le CA HT livré des commandes d’entretien et de réparation "
        "faites (en entier) et de ses propres commandes (sans main-d’œuvre ni livraison) ; jamais une commande déjà "
        "dans la prime d’un vendeur.",
    ]
    return texte, conditions


def cases() -> list[dict]:
    """Les cases de sa carte de prime, celles « à définir » comprises (affichées vides)."""
    return [dict(c) for c in CASES]


# --------------------------------------------------------------------------- pur

def trimestre_de(jour) -> str:
    """PURE. Q1..Q4 d'une date."""
    return TRIMESTRES[(getdate(jour).month - 1) // 3]


def part_des_conditions(conditions) -> float:
    """PURE. Chaque condition tenue vaut une part égale du bloc."""
    conditions = list(conditions or [])
    if not conditions:
        return 0.0
    return sum(1 for c in conditions if c.get("ok")) / len(conditions)


def taux(bons, total) -> float | None:
    """PURE. bons / total ; None s'il n'y a rien à mesurer."""
    return bons / total if total else None


def tenu(valeur: float | None, seuil: float) -> bool:
    """PURE. Rien à mesurer = condition tenue (on ne retire rien sur un mois sans liste, sans caisse…)."""
    return valeur is None or valeur >= seuil - EPS


def nombre(v, decimales: int = 0) -> str:
    """PURE. 1 234,5 — à la française."""
    s = f"{flt(v):,.{decimales}f}".replace(",", " ").replace(".", ",")
    return s


def pourcent(fraction, decimales: int = 0) -> str:
    return "—" if fraction is None else f"{nombre(flt(fraction) * 100, decimales)} %"


def jours_de_conge(conges, debut, fin) -> set:
    """PURE. Les jours couverts par des congés validés [(du, au)], bornés à [debut, fin]."""
    d0, f0, out = getdate(debut), getdate(fin), set()
    for du, au in conges or []:
        j, f = max(getdate(du), d0), min(getdate(au), f0)
        while j <= f:
            out.add(j)
            j += timedelta(days=1)
    return out


def appels_du_jour(listes, appeles_le: dict, conges: set, aujourd_hui, delai: int = 0) -> dict:
    """PURE. Les clients des listes d'appel du mois appelés au plus tard `delai` jours après le jour de leur liste
    (0 = le jour même). `listes` : [{"name", "date", "lignes": [noms des lignes]}] ;
    `appeles_le` : {nom de ligne: jour du premier appel}. Une liste d'un jour de congé n'est pas comptée, ni une liste
    dont le délai court encore."""
    aujourd_hui = getdate(aujourd_hui)
    clients = jour_meme = 0
    retards = []
    for l in listes or []:
        jour = getdate(l["date"])
        limite = jour + timedelta(days=delai)
        if jour in conges or limite >= aujourd_hui:
            continue
        faits = sum(1 for n in l["lignes"] if appeles_le.get(n) and getdate(appeles_le[n]) <= limite)
        clients += len(l["lignes"])
        jour_meme += faits
        if faits < len(l["lignes"]):
            retards.append({"liste": l["name"], "date": str(jour), "clients": len(l["lignes"]), "jour_meme": faits})
    return {"clients": clients, "jour_meme": jour_meme, "taux": taux(jour_meme, clients), "retards": retards}


def rdv_tenus(taches) -> dict:
    """PURE. Ses rendez-vous du mois : faits / (faits + annulés qui lui sont imputables). Les ouverts ne comptent pas
    (pas encore conclus), les annulations non imputables non plus."""
    faits = annules = hors = ouverts = 0
    rates = []
    for t in taches or []:
        if t["status"] == "Completed":
            faits += 1
        elif t["status"] == "Cancelled":
            if (t.get("raison") or "") in ANNULATIONS_NON_IMPUTABLES:
                hors += 1
            else:
                annules += 1
                rates.append({"name": t["name"], "date": str(getdate(t["starts_on"])), "raison": t.get("raison") or "",
                              "client": t.get("client")})
        else:
            ouverts += 1
    return {"faits": faits, "annules": annules, "hors": hors, "ouverts": ouverts,
            "taux": taux(faits, faits + annules), "rates": rates}


def rappels(annulees, reprises: dict, jours: int, aujourd_hui) -> dict:
    """PURE. Les rendez-vous annulés du mois rappelés sous `jours` jours : « recontacté le » rempli à temps, ou une
    nouvelle tâche du même client créée à temps (le rendez-vous a été reprogrammé). Un annulé pas encore rappelé
    dont le délai court encore ne compte pas.
    `annulees` : [{"name", "starts_on", "recontacte_le", "client", "raison"}] ;
    `reprises` : {client: [jours de création de ses autres tâches]}."""
    aujourd_hui = getdate(aujourd_hui)
    a_temps, en_retard, attente = 0, [], 0
    for t in annulees or []:
        if (t.get("raison") or "") in SANS_RAPPEL:
            continue
        jour = getdate(t["starts_on"])
        limite = jour + timedelta(days=jours)
        rappele = t.get("recontacte_le") and getdate(t["recontacte_le"]) <= limite
        reprise = any(jour - timedelta(days=jours) <= getdate(c) <= limite for c in reprises.get(t.get("client"), []))
        if rappele or reprise:
            a_temps += 1
        elif limite >= aujourd_hui:
            attente += 1
        else:
            en_retard.append({"name": t["name"], "date": str(jour), "client": t.get("client"),
                              "recontacte_le": str(getdate(t["recontacte_le"])) if t.get("recontacte_le") else None})
    total = a_temps + len(en_retard)
    return {"a_temps": a_temps, "total": total, "attente": attente, "taux": taux(a_temps, total), "en_retard": en_retard}


def caisses(clotures) -> dict:
    """PURE. Ses clôtures de caisse du mois comptées le jour même, et celles comptées après. [{"date_cloture", "compte_le"}]"""
    jour_meme, retards = 0, []
    for c in clotures or []:
        if getdate(c["compte_le"]) <= getdate(c["date_cloture"]):
            jour_meme += 1
        else:
            retards.append({"date": str(getdate(c["date_cloture"])), "compte_le": str(getdate(c["compte_le"]))})
    total = len(clotures or [])
    return {"jour_meme": jour_meme, "total": total, "taux": taux(jour_meme, total), "retards": retards}


def mois_de(debut, fin, depuis) -> list[date]:
    """PURE. Les premiers jours des mois de [debut, fin] à partir du mois de `depuis`."""
    if not depuis:
        return []
    m, f = get_first_day(max(getdate(debut), getdate(depuis))), getdate(fin)
    out = []
    while m <= f:
        out.append(m)
        m = getdate(add_months(m, 1))
    return out


def jours_de_presence(debut, fin, entree=None, sortie=None, feries=(), conges=()) -> list[date]:
    """PURE. Les jours de travail d'un technicien dans [debut, fin] : du lundi au samedi, depuis son entrée et jusqu'à
    son départ, sans les jours fériés ni ses congés."""
    d = max(getdate(debut), getdate(entree)) if entree else getdate(debut)
    f = min(getdate(fin), getdate(sortie)) if sortie else getdate(fin)
    feries, conges = {getdate(x) for x in feries or ()}, {getdate(x) for x in conges or ()}
    out = []
    while d <= f:
        if d.weekday() != 6 and d not in feries and d not in conges:
            out.append(d)
        d += timedelta(days=1)
    return out


def remplissage(interventions: int, jours: int, par_jour: int) -> dict:
    """PURE. Interventions faites / (jours de présence × interventions par jour) ; None sans jour de présence."""
    capacite = cint(jours) * cint(par_jour)
    return {"interventions": cint(interventions), "jours": cint(jours), "capacite": capacite,
            "taux": taux(cint(interventions), capacite)}


def bonus_volume(interventions: int, capacite: int, seuil: float, montant: float) -> dict:
    """PURE. Au-delà de `seuil` × capacité (arrondi au-dessus), chaque intervention en plus rapporte `montant`."""
    if not capacite:
        return {"palier": 0, "en_plus": 0, "prime": 0.0}
    palier = math.ceil(capacite * seuil - EPS)
    en_plus = max(0, cint(interventions) - palier)
    return {"palier": palier, "en_plus": en_plus, "prime": flt(en_plus * flt(montant), PRECISION)}


def echeance(creation, heures: int):
    """PURE. creation + `heures`, et un jour de plus pour chaque dimanche touché (pas de permanence le dimanche)."""
    creation = get_datetime(creation)
    fin = creation + timedelta(hours=cint(heures))
    j = creation.date()
    while j <= fin.date():
        if j.weekday() == 6:
            fin += timedelta(days=1)
        j += timedelta(days=1)
    return fin


def commandes_prises(commandes, premieres: dict, heures: int, maintenant) -> dict:
    """PURE. Les commandes du site prises en main à temps : une première action humaine (modification, commentaire,
    tâche) avant l'échéance. Une commande sans action dont l'échéance court encore ne compte pas.
    `commandes` : [{"name", "creation"}] ; `premieres` : {commande: moment de la première action humaine}."""
    maintenant = get_datetime(maintenant)
    a_temps, en_retard, attente = 0, [], 0
    for c in commandes or []:
        limite = echeance(c["creation"], heures)
        p = premieres.get(c["name"])
        if p and get_datetime(p) <= limite:
            a_temps += 1
        elif not p and limite > maintenant:
            attente += 1
        else:
            en_retard.append({"name": c["name"], "creation": str(c["creation"])[:16],
                              "premiere_action": str(p)[:16] if p else None})
    total = a_temps + len(en_retard)
    return {"a_temps": a_temps, "total": total, "attente": attente, "taux": taux(a_temps, total), "en_retard": en_retard}


def pas_contents(avis, heures: int, maintenant) -> dict:
    """PURE. Les « Pas content » du mois pris en charge (case « traité ») sous `heures` heures après la réponse du
    client. Un avis pas encore traité dont le délai court encore ne compte pas.
    `avis` : [{"name", "client", "repondu_le", "traite", "traite_le"}]."""
    maintenant = get_datetime(maintenant)
    a_temps, en_retard, attente = 0, [], 0
    for a in avis or []:
        limite = get_datetime(a["repondu_le"]) + timedelta(hours=cint(heures))
        if cint(a.get("traite")) and a.get("traite_le") and get_datetime(a["traite_le"]) <= limite:
            a_temps += 1
        elif not cint(a.get("traite")) and limite > maintenant:
            attente += 1
        else:
            en_retard.append({"name": a["name"], "client": a.get("client"), "repondu_le": str(a["repondu_le"])[:16]})
    total = a_temps + len(en_retard)
    return {"a_temps": a_temps, "total": total, "attente": attente, "taux": taux(a_temps, total), "en_retard": en_retard}


def taux_apres_relance(jours: int, taux_paliers) -> float:
    """PURE. Sa règle : 3 % dans les 7 jours après la relance, 1 % dans les 30, 0,5 % dans les 60, rien au-delà
    (taux réglés, délais fixes)."""
    for limite, t in zip(DETTE_DELAIS, taux_paliers or ()):
        if jours <= limite:
            return flt(t)
    return 0.0


def dettes_apres_relance(encaissements, relances: dict, age_min: int, taux_paliers) -> list[dict]:
    """PURE. Pour chaque encaissement d'une dette qui lui est confiée : sa PREMIÈRE relance par téléphone une fois la
    dette âgée d'au moins `age_min` jours (sa décision du 09/12/2026 — rappeler chaque semaine ne remet pas le
    compteur à zéro) ; une relance faite avant ces `age_min` jours ne compte pas. Le taux suit le délai entre cette
    première relance et l'encaissement.
    `encaissements` : [{"encaissement", "jour", "client", "valeur", "bl", "bl_date"}] ;
    `relances` : {client: [jours de ses relances par téléphone]}."""
    out = []
    for e in encaissements or []:
        jour = getdate(e["jour"])
        avant = sorted(getdate(r) for r in relances.get(e["client"], []) if getdate(r) <= jour)
        bl_date = getdate(e["bl_date"]) if e.get("bl_date") else None
        assez_vieille = [r for r in avant if bl_date and (r - bl_date).days >= cint(age_min)]
        relance = assez_vieille[0] if assez_vieille else (avant[-1] if avant else None)
        ligne = {"encaissement": e.get("encaissement"), "jour": str(jour), "client": e["client"],
                 "valeur": flt(e["valeur"], PRECISION), "bl": e.get("bl"),
                 "bl_date": str(getdate(e["bl_date"])) if e.get("bl_date") else None,
                 "relance": str(relance) if relance else None, "jours": None, "taux": 0.0, "prime": 0.0, "raison": None}
        if not relance:
            ligne["raison"] = "pas de relance par téléphone avant l'encaissement"
        elif not e.get("bl_date"):
            ligne["raison"] = "bon de livraison inconnu"
        elif not assez_vieille:
            ligne["raison"] = f"dette de moins de {cint(age_min)} jours le jour de la relance"
        else:
            j = (jour - relance).days
            t = taux_apres_relance(j, taux_paliers)
            ligne.update(jours=j, taux=t, prime=flt(flt(e["valeur"]) * t, PRECISION),
                         raison=None if t else f"plus de {DETTE_DELAIS[-1]} jours après la relance")
        out.append(ligne)
    return out


def part_design(jours, delais) -> float:
    """PURE. Sa règle : 100 % remis au plus `delais[0]` jours après la demande, 50 % jusqu'à `delais[1]`, rien après."""
    if jours is None:
        return 0.0
    if jours <= delais[0]:
        return 1.0
    if jours <= delais[1]:
        return 0.5
    return 0.0


def etat_d_un_design(d: dict, delais, aujourd_hui) -> dict:
    """PURE. Où en est un design : demandé le, envoyé le, validé le, jours, part et prime prévue.
    `d` : {"creation", "demande_le", "envoye_le", "valide_le", "montant"}."""
    demande = getdate(d.get("demande_le") or d["creation"])
    envoye = getdate(d["envoye_le"]) if d.get("envoye_le") else None
    jours = ((envoye or getdate(aujourd_hui)) - demande).days
    part = part_design(jours, delais)
    return {"demande_le": str(demande), "envoye_le": str(envoye) if envoye else None,
            "valide_le": str(getdate(d["valide_le"])) if d.get("valide_le") else None, "jours": jours, "part": part,
            "montant": flt(d.get("montant")), "prime": flt(flt(d.get("montant")) * part, PRECISION)}


def ligne_volume(v: dict, rempli: dict, seuil: float, montant: float) -> dict:
    """PURE. Ce que la ligne « Interventions en plus » montre, comme un bloc : `plein` = ce qu'elle toucherait si les
    techniciens faisaient toute leur capacité ; une condition lisible."""
    potentiel = max(0, cint(rempli["capacite"]) - cint(v["palier"])) * flt(montant)
    if not rempli["capacite"]:
        mesure = "aucun jour de technicien"
    else:
        mesure = (f"{rempli['interventions']} faites sur {rempli['capacite']} possibles · palier {v['palier']} → "
                  f"{v['en_plus']} en plus")
    cond = {"cle": "volume", "ok": v["en_plus"] > 0, "mesure": mesure, "detail": None,
            "libelle": f"Interventions des techniciens au-delà de {pourcent(seuil)} de leur capacité "
                       f"({nombre(montant, 1)} DT chacune)"}
    plein = flt(max(potentiel, v["prime"]), PRECISION)
    return {"plein": plein, "part_bloc": flt(v["prime"] / plein, 4) if plein else 0.0, "conditions": [cond]}


def ligne_dette(detail: list[dict], age_min: int, taux_paliers, plafond: float = 0.0) -> dict:
    """PURE. Ce que la ligne « Dettes » montre, comme un bloc : `plein` = ce qu'elle aurait touché si chaque dette de
    `age_min` jours et plus encaissée dans le mois avait été relancée par téléphone dans les 7 jours avant ; deux
    conditions lisibles (relancées et payées / payées sans sa relance). `plafond` > 0 : la prime du mois et `plein` ne
    le dépassent pas (`avant_plafond` garde la somme calculée)."""
    def age(x):
        return (getdate(x["jour"]) - getdate(x["bl_date"])).days if x.get("bl_date") else None

    eligibles = [x for x in detail if age(x) is not None and age(x) >= cint(age_min)]
    comptees = [x for x in eligibles if x["prime"]]
    sans = [x for x in eligibles if not x["relance"]]
    v_elig = flt(sum(x["valeur"] for x in eligibles), PRECISION)
    v_compte = flt(sum(x["valeur"] for x in comptees), PRECISION)
    v_sans = flt(sum(x["valeur"] for x in sans), PRECISION)
    avant = flt(sum(x["prime"] for x in detail), PRECISION)
    plafond = flt(plafond)
    prime = min(avant, plafond) if plafond > 0 else avant
    plein = flt(max(v_elig * flt((taux_paliers or (0,))[0]), avant), PRECISION)
    if plafond > 0:
        plein = min(plein, plafond)
    if eligibles:
        m1 = f"{len(comptees)} sur {len(eligibles)} · {nombre(v_compte)} DT sur {nombre(v_elig)} DT"
        if plafond > 0 and avant > plafond:
            m1 += f" · {nombre(avant, 3)} DT ramenés au plafond de {nombre(plafond)} DT"
        m2 = f"{len(sans)} · {nombre(v_sans)} DT" if sans else "aucune"
    else:
        m1 = m2 = f"aucune dette de {cint(age_min)} jours et plus encaissée"
    conds = [
        {"cle": "dette_relancees", "ok": bool(comptees), "mesure": m1, "detail": None,
         "libelle": f"Dettes de {cint(age_min)} jours et plus payées après sa relance par téléphone "
                    f"({' / '.join(nombre(flt(t) * 100, 1).replace(',0', '') + ' %' for t in taux_paliers)} sous {' / '.join(map(str, DETTE_DELAIS))} jours)"},
        {"cle": "dette_sans_relance", "ok": not sans, "mesure": m2, "detail": None,
         "libelle": f"Dettes de {cint(age_min)} jours et plus payées sans relance par téléphone avant"},
    ]
    return {"prime": flt(prime, PRECISION), "avant_plafond": avant, "plafond": plafond or None, "plein": plein,
            "part_bloc": flt(prime / plein, 4) if plein else 0.0, "conditions": conds}


def ligne_design(e: dict, produit, delais) -> dict:
    """PURE. Ce que la ligne d'un design montre, comme un bloc : `plein` = le montant du design ; le délai et la
    validation en deux conditions lisibles."""
    quoi = f"{produit} : " if produit else ""
    if e["envoye_le"]:
        delai = f"{quoi}remis {e['jours']} jour(s) après la demande du {format_date(e['demande_le'])}"
    else:
        delai = f"{quoi}pas encore remis · {e['jours']} jour(s) depuis la demande du {format_date(e['demande_le'])}"
    part = {1.0: "100 %", 0.5: "50 %"}.get(flt(e["part"]), f"rien au-delà de {delais[1]} jours")
    conds = [
        {"cle": "design_delai", "ok": flt(e["part"]) == 1.0, "mesure": part, "detail": None,
         "libelle": f"{delai} (100 % sous {delais[0]} jours, 50 % sous {delais[1]})"},
        {"cle": "design_valide", "ok": bool(e["valide_le"]), "detail": None, "libelle": "Validé par la direction",
         "mesure": f"le {format_date(e['valide_le'])}" if e["valide_le"] else "en attente"},
    ]
    return {"plein": flt(e["montant"], PRECISION), "part_bloc": flt(e["part"]), "conditions": conds}


# --------------------------------------------------------------------------- lectures

def _user(emp) -> str | None:
    return (emp.get("user_id") if hasattr(emp, "get") else None) or frappe.db.get_value("Employee", emp.name, "user_id")


def _listes(debut, fin) -> tuple[list, dict]:
    """Les listes d'appel du mois avec leurs lignes, et {ligne: jour du premier appel} lu dans l'historique (Version)."""
    lignes = frappe.db.sql(f"""
        SELECT l.name AS liste, l.date, c.name AS ligne, c.`{CHAMP_APPELE}` AS appele
        FROM `tab{LISTE}` l JOIN `tab{LIGNE_LISTE}` c ON c.parent = l.name AND c.parenttype = %(dt)s
        WHERE l.docstatus < 2 AND l.date BETWEEN %(d)s AND %(f)s AND l.type_liste IN %(types)s
    """, {"dt": LISTE, "d": debut, "f": fin, "types": LISTES_DU_JOUR}, as_dict=True)
    par_liste = {}
    for r in lignes:
        par_liste.setdefault(r.liste, {"name": r.liste, "date": r.date, "lignes": []})["lignes"].append(r.ligne)
    appeles_le = {}
    if par_liste:
        for v in frappe.db.sql("""
            SELECT DATE(creation) AS jour, data FROM `tabVersion`
            WHERE ref_doctype = %s AND docname IN %s ORDER BY creation
        """, (LISTE, tuple(par_liste)), as_dict=True):
            try:
                data = json.loads(v.data or "{}")
            except ValueError:
                continue
            for change in data.get("row_changed") or []:
                if len(change) < 4 or change[0] != "clients":
                    continue
                for champ, avant, apres in change[3]:
                    if champ == CHAMP_APPELE and cint(apres) and not cint(avant):
                        appeles_le.setdefault(change[2], v.jour)
    return list(par_liste.values()), appeles_le


def _conges(employee, debut, fin) -> set:
    rows = frappe.db.sql("""
        SELECT from_date, to_date FROM `tabLeave Application`
        WHERE employee = %s AND status = 'Approved' AND docstatus = 1 AND from_date <= %s AND to_date >= %s
    """, (employee, fin, debut))
    return jours_de_conge(rows, debut, fin)


def _techniciens(debut, fin) -> list:
    """Les techniciens présents à un moment de [debut, fin] (partis compris, jusqu'à leur départ)."""
    return frappe.db.sql("""
        SELECT name, employee_name, date_of_joining AS entree, relieving_date AS sortie, holiday_list
        FROM `tabEmployee`
        WHERE designation LIKE %s AND (date_of_joining IS NULL OR date_of_joining <= %s)
          AND (relieving_date IS NULL OR relieving_date >= %s) AND (status = 'Active' OR relieving_date IS NOT NULL)
    """, (POSTE_TECHNICIEN + "%", fin, debut), as_dict=True)


def _feries(liste, debut, fin) -> list:
    if not liste:
        liste = (frappe.db.sql("SELECT default_holiday_list FROM `tabCompany` LIMIT 1") or [[None]])[0][0]
    if not liste:
        return []
    return frappe.db.sql_list("SELECT holiday_date FROM `tabHoliday` WHERE parent = %s AND holiday_date BETWEEN %s AND %s",
                              (liste, debut, fin))


def _remplissage(debut, fin, par_jour) -> dict:
    """La capacité des techniciens et ce qu'ils ont fait dans [debut, fin] (chef ou renfort de l'intervention)."""
    techs = _techniciens(debut, fin)
    faites = defaultdict(set)
    if techs:
        from customization_app import renfort as RF

        valeurs = {"types": TYPES_RDV, "techs": tuple(t.name for t in techs), "d": debut, "f": fin,
                   "dt": RF.DOCTYPE_TACHE, "champ": RF.CHAMP}
        sql = f"""
            SELECT custom_choix_du_staff AS tech, name FROM `tab{TACHE}`
            WHERE status = 'Completed' AND custom_type_dintervention IN %(types)s AND custom_choix_du_staff IN %(techs)s
              AND DATE(starts_on) BETWEEN %(d)s AND %(f)s"""
        if RF.actif():
            # une intervention faite en renfort occupe aussi la journée du technicien
            sql += f"""
            UNION
            SELECT r.employe, t.name FROM `tab{TACHE}` t
            JOIN `tab{RF.ENFANT}` r ON r.parent = t.name AND r.parenttype = %(dt)s AND r.parentfield = %(champ)s
            WHERE t.status = 'Completed' AND t.custom_type_dintervention IN %(types)s AND r.employe IN %(techs)s
              AND DATE(t.starts_on) BETWEEN %(d)s AND %(f)s"""
        for tech, tache in frappe.db.sql(sql, valeurs):
            faites[tech].add(tache)
    detail, jours, interventions = [], 0, 0
    for t in techs:
        j = len(jours_de_presence(debut, fin, t.entree, t.sortie, _feries(t.holiday_list, debut, fin),
                                  _conges(t.name, debut, fin)))
        n = len(faites.get(t.name, ()))
        jours += j
        interventions += n
        detail.append({"employee": t.name, "nom": t.employee_name, "jours": j, "interventions": n})
    return {**remplissage(interventions, jours, par_jour), "techniciens": detail}


def _retards(debut, fin) -> list:
    return frappe.db.sql(f"""
        SELECT name, starts_on, custom_client AS client FROM `tab{TACHE}`
        WHERE status = 'Cancelled' AND raison_annulation = %s AND custom_type_dintervention IN %s
          AND DATE(starts_on) BETWEEN %s AND %s
    """, (RETARD_AQUA_WORLD, TYPES_RDV, debut, fin), as_dict=True)


def _commandes_web(debut, fin) -> tuple[list, dict]:
    """Les commandes du site créées dans [debut, fin] et le moment de leur première action humaine."""
    commandes = frappe.db.sql("""
        SELECT name, creation FROM `tabSales Order`
        WHERE IFNULL(woocommerce_id, '') != '' AND creation BETWEEN %s AND %s
    """, (debut, f"{fin} 23:59:59"), as_dict=True)
    premieres = {}
    if commandes:
        noms = tuple(c.name for c in commandes)
        for r in frappe.db.sql(f"""
            SELECT docname AS c, MIN(creation) AS t FROM `tabVersion`
            WHERE ref_doctype = 'Sales Order' AND docname IN %(n)s AND owner NOT IN %(robots)s GROUP BY docname
            UNION ALL
            SELECT reference_name, MIN(creation) FROM `tabComment`
            WHERE reference_doctype = 'Sales Order' AND comment_type = 'Comment' AND reference_name IN %(n)s
              AND owner NOT IN %(robots)s GROUP BY reference_name
            UNION ALL
            SELECT commande_client, MIN(creation) FROM `tab{TACHE}`
            WHERE commande_client IN %(n)s AND owner NOT IN %(robots)s GROUP BY commande_client
        """, {"n": noms, "robots": ROBOTS}, as_dict=True):
            if r.c and (not premieres.get(r.c) or r.t < premieres[r.c]):
                premieres[r.c] = r.t
    return commandes, premieres


def _pas_contents(debut, fin) -> list:
    if not frappe.db.table_exists(AVIS):
        return []
    return frappe.db.sql(f"""
        SELECT name, client, repondu_le, traite, traite_le FROM `tab{AVIS}`
        WHERE reponse = 'Pas content' AND repondu_le BETWEEN %s AND %s
    """, (debut, f"{fin} 23:59:59"), as_dict=True)


def _encaissements(employee, debut, fin) -> list:
    """Les dettes encaissées dans [debut, fin] (Encaissement Paiement validé) des clients qui lui sont confiés."""
    from customization_app.relance_responsable import responsables, responsables_commandes

    # « bl » porte un bon de livraison, ou le plus souvent la COMMANDE : la dette date alors de son premier BL validé
    # (à défaut, de la commande elle-même).
    rows = frappe.db.sql("""
        SELECT p.name AS encaissement, DATE(p.creation) AS jour, d.emmeteur AS client, d.valeur, d.bl,
               COALESCE(dn.posting_date,
                        (SELECT MIN(x.posting_date) FROM `tabDelivery Note Item` xi
                         JOIN `tabDelivery Note` x ON x.name = xi.parent
                         WHERE xi.against_sales_order = d.bl AND x.docstatus = 1 AND x.is_return = 0),
                        so.transaction_date) AS bl_date
        FROM `tabEncaissement Paiement` p
        JOIN `tabListe Dettes` d ON d.parent = p.name AND d.parenttype = 'Encaissement Paiement'
             AND d.parentfield = 'dettes_a_encaisser'
        LEFT JOIN `tabDelivery Note` dn ON dn.name = d.bl
        LEFT JOIN `tabSales Order` so ON so.name = d.bl
        WHERE p.docstatus = 1 AND p.creation BETWEEN %s AND %s
    """, (debut, f"{fin} 23:59:59"), as_dict=True)
    clients = list({r.client for r in rows if r.client})
    resp = responsables(clients, "dette") if clients else {}
    # 10/12/2026 : une grosse commande (valeur livrée au-dessus du seuil de Config Prime) est relancée par celui qui
    # l'a créée (Néjib, Wassim → Salma) ; son encaissement compte pour cette personne, pas pour celle du client — sauf
    # client affecté à la main, qui garde sa personne pour tout.
    commande_de = _commandes_des_lignes([r.bl for r in rows if r.bl])
    par_commande = responsables_commandes(list(set(commande_de.values()))) if commande_de else {}

    def qui(r):
        du_client = resp.get(r.client) or {}
        commande = par_commande.get(commande_de.get(r.bl)) if du_client.get("raison") != "client" else None
        return (commande or du_client).get("employee")

    return [r for r in rows if qui(r) == employee]


def _commandes_des_lignes(pieces) -> dict:
    """{pièce : sa commande} — une ligne de dette porte une commande, ou un BL (sa commande = la 1re de ses lignes)."""
    pieces = tuple({p for p in pieces or [] if p})
    if not pieces:
        return {}
    out = {n: n for n in frappe.db.sql_list("SELECT name FROM `tabSales Order` WHERE name IN %s", (pieces,))}
    for bl, commande in frappe.db.sql("""SELECT parent, MIN(against_sales_order) FROM `tabDelivery Note Item`
                                         WHERE parent IN %s AND IFNULL(against_sales_order, '') != ''
                                         GROUP BY parent""", (pieces,)):
        out.setdefault(bl, commande)
    return out


def _relances_telephone(user, clients, fin) -> dict:
    """{client: [jours de ses relances par téléphone]} jusqu'à `fin`."""
    if not user or not clients:
        return {}
    out = defaultdict(list)
    for c, jour in frappe.db.sql("""
        SELECT reference_name, DATE(creation) FROM `tabComment`
        WHERE reference_doctype = 'Customer' AND comment_type = 'Comment' AND owner = %s AND reference_name IN %s
          AND content LIKE %s AND creation <= %s
    """, (user, tuple(clients), f"%{RELANCE_TELEPHONE}%", f"{fin} 23:59:59")):
        out[c].append(jour)
    return dict(out)


def _designs(user, annee: int) -> list:
    """Ses designs envoyés à la validation : validés dans l'année, ou en attente de validation."""
    if not user or not frappe.db.has_column(DESIGN, "custom_envoye_le"):
        return []
    return frappe.db.sql(f"""
        SELECT name, nom_produit, article, creation, custom_demande_le AS demande_le, custom_envoye_le AS envoye_le,
               custom_valide_le AS valide_le, custom_prime_montant AS montant
        FROM `tab{DESIGN}`
        WHERE custom_envoye_par = %s AND custom_envoye_le IS NOT NULL
          AND (custom_valide_le IS NULL OR YEAR(custom_valide_le) = %s)
    """, (user, cint(annee)), as_dict=True)


def _ses_rdv(user, debut, fin) -> list:
    return frappe.db.sql(f"""
        SELECT name, status, raison_annulation AS raison, starts_on, custom_client AS client FROM `tab{TACHE}`
        WHERE owner = %s AND custom_type_dintervention IN %s AND DATE(starts_on) BETWEEN %s AND %s
    """, (user, TYPES_RDV, debut, fin), as_dict=True)


def _annulees(debut, fin, jours) -> tuple[list, dict]:
    annulees = frappe.db.sql(f"""
        SELECT name, starts_on, recontacte_le, custom_client AS client, raison_annulation AS raison FROM `tab{TACHE}`
        WHERE status = 'Cancelled' AND custom_type_dintervention IN %s AND DATE(starts_on) BETWEEN %s AND %s
    """, (TYPES_RDV, debut, fin), as_dict=True)
    clients = tuple({t.client for t in annulees if t.client})
    reprises = defaultdict(list)
    if clients:
        noms = tuple(t.name for t in annulees)
        for r in frappe.db.sql(f"""
            SELECT custom_client AS client, DATE(creation) AS jour FROM `tab{TACHE}`
            WHERE custom_client IN %s AND name NOT IN %s AND status != 'Cancelled'
              AND creation BETWEEN %s AND %s
        """, (clients, noms, getdate(debut) - timedelta(days=jours), f"{getdate(fin) + timedelta(days=jours)} 23:59:59"),
                as_dict=True):
            reprises[r.client].append(r.jour)
    return annulees, dict(reprises)


def _clotures(user, debut, fin) -> list:
    return frappe.db.sql("""
        SELECT date_cloture, compte_le FROM `tabCloture Caisse`
        WHERE valide_par = %s AND date_cloture BETWEEN %s AND %s AND IFNULL(historique, 0) = 0 AND compte_le IS NOT NULL
    """, (user, debut, fin), as_dict=True)


# --------------------------------------------------------------------------- les conditions d'un mois

def _hier(aujourd_hui, fin):
    """La dernière journée finie de la période (celle d'aujourd'hui n'est pas encore faite)."""
    return min(getdate(fin), getdate(aujourd_hui) - timedelta(days=1))


def _maintenant(aujourd_hui):
    return now_datetime() if getdate(aujourd_hui) >= getdate(nowdate()) else get_datetime(f"{getdate(aujourd_hui)} 00:00:00")


def conditions_rdv(employee, user, debut, fin, rc, aujourd_hui, rempli=None) -> list[dict]:
    """Bloc PLANNING : remplissage de la capacité des techniciens, ses rendez-vous tenus, retards de notre fait."""
    if rempli is None:
        borne = _hier(aujourd_hui, fin)
        rempli = (_remplissage(debut, str(borne), rc["par_jour"]) if borne >= getdate(debut)
                  else remplissage(0, 0, rc["par_jour"]))
    r = rdv_tenus(_ses_rdv(user, debut, fin) if user else [])
    retards = _retards(debut, fin)
    return [
        {"cle": "remplissage", "libelle": f"Planning des techniciens rempli ≥ {pourcent(rc['remplissage_min'])}"
                                          f" ({rc['par_jour']} interventions par jour de présence)",
         "ok": tenu(rempli["taux"], rc["remplissage_min"]),
         "mesure": "aucun jour de technicien" if rempli["taux"] is None else
                   f"{rempli['interventions']} interventions / {rempli['capacite']} possibles ({pourcent(rempli['taux'], 1)})",
         "detail": rempli},
        {"cle": "rdv_tenus", "libelle": f"Rendez-vous planifiés qui ont eu lieu ≥ {pourcent(rc['rdv_tenus_min'])}",
         "ok": tenu(r["taux"], rc["rdv_tenus_min"]),
         "mesure": "aucun rendez-vous conclu" if r["taux"] is None else
                   f"{r['faits']} / {r['faits'] + r['annules']} ({pourcent(r['taux'], 1)})"
                   + (f" · {r['hors']} annulé(s) pour une raison qui ne tient pas à elle, non compté(s)" if r["hors"] else "")
                   + (f" · {r['ouverts']} encore ouvert(s)" if r["ouverts"] else ""),
         "detail": {k: r[k] for k in ("faits", "annules", "hors", "ouverts")} | {"rates": r["rates"][:30]}},
        {"cle": "retards", "libelle": f"Au plus {rc['retards_max']} rendez-vous annulé(s) « {RETARD_AQUA_WORLD} »",
         "ok": len(retards) <= rc["retards_max"],
         "mesure": f"{len(retards)} annulé(s) pour retard",
         "detail": {"taches": [{"name": t.name, "date": str(getdate(t.starts_on)), "client": t.client} for t in retards]}},
    ]


def conditions_suivi(employee, user, debut, fin, rc, aujourd_hui) -> list[dict]:
    """Bloc CLIENTS & CAISSE : listes d'appel, commandes du site, rappels des annulés, caisse, « Pas content »."""
    maintenant = _maintenant(aujourd_hui)
    listes, appeles_le = _listes(debut, fin)
    a = appels_du_jour(listes, appeles_le, _conges(employee, debut, fin), aujourd_hui, rc["appels_delai"])
    quand = ("le jour même" if not rc["appels_delai"] else "le lendemain" if rc["appels_delai"] == 1
             else f"sous {rc['appels_delai']} jours")
    commandes, premieres = _commandes_web(debut, fin)
    w = commandes_prises(commandes, premieres, rc["web_heures"], maintenant)
    annulees, reprises = _annulees(debut, fin, rc["recontact_jours"])
    p = rappels(annulees, reprises, rc["recontact_jours"], aujourd_hui)
    c = caisses(_clotures(user, debut, fin) if user else [])
    pc = pas_contents(_pas_contents(debut, fin), rc["pas_content_heures"], maintenant)
    return [
        {"cle": "appels", "libelle": f"Clients des listes du jour appelés au plus tard {quand} ≥ {pourcent(rc['appels_min'])}",
         "ok": tenu(a["taux"], rc["appels_min"]),
         "mesure": "aucune liste" if a["taux"] is None else
                   f"{a['jour_meme']} / {a['clients']} clients appelés à temps ({pourcent(a['taux'], 1)})",
         "detail": {k: a[k] for k in ("clients", "jour_meme")} | {"retards": a["retards"][:30]}},
        {"cle": "commandes_web", "libelle": f"Commandes du site prises en main sous {rc['web_heures']} h ≥ {pourcent(rc['web_min'])}",
         "ok": tenu(w["taux"], rc["web_min"]),
         "mesure": "aucune commande du site" if w["taux"] is None else
                   f"{w['a_temps']} / {w['total']} à temps ({pourcent(w['taux'], 1)})"
                   + (f" · {w['attente']} dans le délai" if w["attente"] else ""),
         "detail": {k: w[k] for k in ("a_temps", "total", "attente")} | {"en_retard": w["en_retard"][:30]}},
        {"cle": "rappels", "libelle": f"Rendez-vous annulés rappelés sous {rc['recontact_jours']} jours ≥ {pourcent(rc['recontact_min'])}",
         "ok": tenu(p["taux"], rc["recontact_min"]),
         "mesure": "aucun rendez-vous annulé" if p["taux"] is None else
                   f"{p['a_temps']} / {p['total']} à temps ({pourcent(p['taux'], 1)})"
                   + (f" · {p['attente']} dans le délai" if p["attente"] else ""),
         "detail": {k: p[k] for k in ("a_temps", "total", "attente")} | {"en_retard": p["en_retard"][:30]}},
        {"cle": "caisse", "libelle": f"Au plus {rc['caisses_retard_max']} caisse(s) comptée(s) après son jour",
         "ok": len(c["retards"]) <= rc["caisses_retard_max"],
         "mesure": "aucune caisse" if not c["total"] else
                   f"{c['jour_meme']} / {c['total']} le jour même · {len(c['retards'])} après",
         "detail": c},
        {"cle": "pas_content", "libelle": f"« Pas content » pris en charge sous {rc['pas_content_heures']} h ≥ {pourcent(rc['pas_content_min'])}",
         "ok": tenu(pc["taux"], rc["pas_content_min"]),
         "mesure": "aucun « Pas content »" if pc["taux"] is None else
                   f"{pc['a_temps']} / {pc['total']} à temps ({pourcent(pc['taux'], 1)})"
                   + (f" · {pc['attente']} dans le délai" if pc["attente"] else ""),
         "detail": {k: pc[k] for k in ("a_temps", "total", "attente")} | {"en_retard": pc["en_retard"][:30]}},
    ]


def _ligne(typ, mois, d, f, en_cours, **autres) -> dict:
    return {"type": typ, "trimestre": trimestre_de(mois), "mois": str(mois)[:7], "debut": str(d), "fin": str(f),
            "date_tache": str(f), "mois_payes": 1, "en_cours": en_cours, "part": 0.0, "client": None, **autres}


def lignes(emp, annee: int, debut: str, fin: str, rc: dict, aujourd_hui=None) -> list[dict]:
    """Les lignes de la prime « Relation client » de l'année, depuis la date de départ : par mois écoulé ou en cours,
    le bloc Planning, le bloc Clients & caisse, les interventions en plus et les dettes encaissées après ses relances ;
    puis ses designs d'emballage (validés dans l'année ; en attente de validation, à zéro)."""
    aujourd_hui = getdate(aujourd_hui or nowdate())
    if not rc.get("depuis"):
        return []
    borne = min(getdate(fin), aujourd_hui, getdate(f"{cint(annee)}-12-31"))
    debut = max(getdate(debut), getdate(f"{cint(annee)}-01-01"))
    user = _user(emp)
    out = []
    for mois in mois_de(debut, borne, rc["depuis"]):
        d, f = max(mois, getdate(rc["depuis"])), min(getdate(get_last_day(mois)), borne)
        en_cours = aujourd_hui <= getdate(get_last_day(mois))
        hier = _hier(aujourd_hui, f)
        rempli = _remplissage(str(d), str(hier), rc["par_jour"]) if hier >= d else remplissage(0, 0, rc["par_jour"])
        for typ, plein, conditions in (
            (LIGNE_BLOC_RDV, rc["bloc_rdv"], conditions_rdv(emp.name, user, str(d), str(f), rc, aujourd_hui, rempli)),
            (LIGNE_BLOC_SUIVI, rc["bloc_suivi"], conditions_suivi(emp.name, user, str(d), str(f), rc, aujourd_hui)),
        ):
            part = part_des_conditions(conditions)
            out.append(_ligne(typ, mois, d, f, en_cours, plein=flt(plein, PRECISION), part_bloc=part,
                              prime=flt(plein * part, PRECISION), conditions=conditions))
        v = bonus_volume(rempli["interventions"], rempli["capacite"], rc["remplissage_min"], rc["bonus_intervention"])
        out.append(_ligne(LIGNE_VOLUME, mois, d, f, en_cours, montant=rc["bonus_intervention"],
                          interventions=rempli["interventions"], capacite=rempli["capacite"], **v,
                          **ligne_volume(v, rempli, rc["remplissage_min"], rc["bonus_intervention"])))
        enc = _encaissements(emp.name, str(d), str(f))
        detail = dettes_apres_relance(enc, _relances_telephone(user, {e.client for e in enc}, str(f)),
                                      rc["dette_age_min"], rc["dette_taux"])
        out.append(_ligne(LIGNE_DETTE, mois, d, f, en_cours,
                          encaisse=flt(sum(x["valeur"] for x in detail), PRECISION),
                          compte=flt(sum(x["valeur"] for x in detail if x["prime"]), PRECISION),
                          taux=list(rc["dette_taux"]), encaissements=detail,
                          **ligne_dette(detail, rc["dette_age_min"], rc["dette_taux"], rc["dette_plafond"])))
    for row in _designs(user, annee):
        montant = flt(row.montant) or rc["design_montant"]      # Currency vide = 0 en base : montant par défaut
        e = etat_d_un_design({**row, "montant": montant}, rc["design_delais"], aujourd_hui)
        if getdate(e["demande_le"]) < getdate(rc["depuis"]):
            continue
        valide = bool(e["valide_le"])
        if not valide and aujourd_hui.year != cint(annee):
            continue
        jour = getdate(e["valide_le"] or e["envoye_le"])
        out.append({**e, **ligne_design(e, row.nom_produit or row.article, rc["design_delais"]),
                    "type": LIGNE_DESIGN, "trimestre": trimestre_de(jour) if valide else None,
                    "mois": str(jour)[:7], "date_tache": str(jour), "design": row.name,
                    "produit": row.nom_produit or row.article, "prime": e["prime"] if valide else 0.0,
                    "a_valider": not valide, "delais": list(rc["design_delais"]), "en_cours": not valide,
                    "part": 0.0, "client": None})
    return out


# --------------------------------------------------------------------------- prime annuelle

def _ses_utilisateurs(employee=None) -> tuple:
    """Les comptes dont les commandes comptent dans la base : l'employée donnée, sinon celle(s) dont la prime est en
    mode « Relation client » dans Config Prime."""
    if employee:
        emps = [employee]
    else:
        emps = frappe.get_all("Config Prime Employe", filters={"parenttype": "Config Prime", "mode": MODE},
                              pluck="employee") if frappe.db.exists("DocType", "Config Prime Employe") else []
    users = [u for u in (frappe.db.get_value("Employee", e, "user_id") for e in emps) if u]
    return tuple(users) or ("",)


def _vendeurs() -> tuple[tuple, tuple]:
    """(comptes, noms) des employés qui ont une prime de VENTE (Config Prime, `rapport_prime.compte_ventes`)."""
    from customization_app.rapport_prime import compte_ventes          # import tardif : rapport_prime importe ce module

    if not frappe.db.exists("DocType", "Config Prime Employe"):
        return ("",), ("",)
    rows = frappe.get_all("Config Prime Employe", filters={"parenttype": "Config Prime"}, fields=["employee", "mode"])
    emps = [r.employee for r in rows if compte_ventes(r.mode)]
    infos = frappe.get_all("Employee", filters={"name": ["in", emps or [""]]}, fields=["user_id", "employee_name"])
    return (tuple(r.user_id for r in infos if r.user_id) or ("",)), (tuple(r.employee_name for r in infos) or ("",))


def base_annuelle(debut: str, fin: str, employee=None) -> dict:
    """La base de sa prime de fin d'année : le CA HT livré (BL validés, retours en moins), par mois de BL, des
    commandes (ses décisions du 09/12/2026)
    - rattachées à une tâche d'entretien ou de réparation faite — ce que l'agenda qu'elle remplit rapporte —, en
      entier (machines, main-d'œuvre, livraison : « compte tout ») ;
    - ET de celles qu'elle a créées elle-même, sans la main-d'œuvre ni la livraison (machines comprises).
    Une commande des deux sortes compte une seule fois, en entier.
    JAMAIS une commande déjà dans la prime de vente d'un vendeur (sa décision du 09/12/2026) — les règles de
    `rapport_prime` : un vendeur dans l'équipe de vente de la commande ; à défaut d'équipe sur la commande, dans celle
    du client ; ou la commande créée par un vendeur. Ces commandes sont comptées à part (`chez_les_vendeurs`).
    `employee` : la sienne ; sans, l'employée en mode « Relation client »."""
    rows = _lignes_base(debut, fin, employee)
    faites = dict(frappe.db.sql(f"""
        SELECT custom_type_dintervention, COUNT(*) FROM `tab{TACHE}`
        WHERE status = 'Completed' AND custom_type_dintervention IN %s AND DATE(starts_on) BETWEEN %s AND %s
        GROUP BY custom_type_dintervention
    """, (TYPES_CA, debut, fin)))
    par_mois, vendues = {}, {"ht": 0.0, "commandes": set()}
    for r in rows:
        if cint(r.vendu):
            vendues["ht"] += flt(r.ht)
            vendues["commandes"].add(r.commande)
            continue
        m = par_mois.setdefault(r.mois, {"mois": r.mois, "ht": 0.0, "ht_entretien": 0.0, "ht_ses_commandes": 0.0,
                                         "_c": set(), "_s": set()})
        m["ht"] += flt(r.ht)
        m["ht_entretien" if cint(r.est_entretien) else "ht_ses_commandes"] += flt(r.ht)
        m["_c"].add(r.commande)
        if not cint(r.est_entretien):
            m["_s"].add(r.commande)
    mois = [{"mois": m["mois"], "ht": flt(m["ht"], PRECISION), "ht_entretien": flt(m["ht_entretien"], PRECISION),
             "ht_ses_commandes": flt(m["ht_ses_commandes"], PRECISION), "commandes": len(m["_c"]),
             "ses_commandes": len(m["_s"])} for m in par_mois.values()]
    return {"total": flt(sum(m["ht"] for m in mois), PRECISION),
            "entretien": flt(sum(m["ht_entretien"] for m in mois), PRECISION),
            "ses_commandes_ht": flt(sum(m["ht_ses_commandes"] for m in mois), PRECISION),
            "commandes": sum(m["commandes"] for m in mois), "ses_commandes": sum(m["ses_commandes"] for m in mois),
            "chez_les_vendeurs": {"ht": flt(vendues["ht"], PRECISION), "commandes": len(vendues["commandes"])},
            "entretiens": cint(faites.get("Entretien")), "reparations": cint(faites.get("Réparation")),
            "mois": mois, "debut": str(debut), "fin": str(fin)}


def _lignes_base(debut, fin, employee=None) -> list:
    """Les lignes de la base : (mois, commande, est_entretien, vendu, ht) ; `vendu` = déjà chez un vendeur."""
    comptes, noms = _vendeurs()
    valeurs = {"d": debut, "f": fin, "types": TYPES_CA, "users": _ses_utilisateurs(employee), "hors": HORS_SES_COMMANDES,
               "vendeurs": comptes, "noms": noms}
    entretien = f"""i.against_sales_order IN (
              SELECT t.commande_client FROM `tab{TACHE}` t
              WHERE t.status = 'Completed' AND t.custom_type_dintervention IN %(types)s
                AND IFNULL(t.commande_client, '') != '')"""
    chez_un_vendeur = """(so.owner IN %(vendeurs)s
              OR EXISTS (SELECT 1 FROM `tabSales Team` st WHERE st.parenttype = 'Sales Order' AND st.parent = so.name
                         AND st.sales_person IN %(noms)s)
              OR (NOT EXISTS (SELECT 1 FROM `tabSales Team` st WHERE st.parenttype = 'Sales Order' AND st.parent = so.name)
                  AND EXISTS (SELECT 1 FROM `tabSales Team` st WHERE st.parenttype = 'Customer' AND st.parent = so.customer
                              AND st.sales_person IN %(noms)s)))"""
    return frappe.db.sql(f"""
        SELECT DATE_FORMAT(dn.posting_date, '%%Y-%%m') AS mois, i.against_sales_order AS commande,
               ({entretien}) AS est_entretien, {chez_un_vendeur} AS vendu, SUM(i.base_net_amount) AS ht
        FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
        JOIN `tabSales Order` so ON so.name = i.against_sales_order
        WHERE dn.docstatus = 1 AND dn.posting_date BETWEEN %(d)s AND %(f)s
          AND ({entretien} OR (so.owner IN %(users)s AND IFNULL(i.item_group, '') NOT IN %(hors)s))
        GROUP BY mois, commande, est_entretien, vendu ORDER BY mois
    """, valeurs, as_dict=True)


# --------------------------------------------------------------------------- designs d'emballage : envoi et validation
# Aujourd'hui « Plan prêt » / « À recomposer » basculent à chaque retouche dans le studio : rien n'enregistrait la
# demande, la remise ni la validation. Trois gestes, sur la fiche Design Emballage (public/js/design_emballage_prime.js) :
# elle « 📤 Envoie à la validation » ; la direction « ✅ Valide » ou fait « ↩ Reprendre » (le délai continue de courir).
# Écritures sans toucher `modified` : le studio ouvert ne se retrouve pas en conflit.

ROLE_VALIDATION = "System Manager"


def _peut_valider() -> bool:
    return ROLE_VALIDATION in frappe.get_roles()


def _valideurs() -> list[str]:
    """Les comptes de la direction prévenus d'un envoi (System Manager actifs, sans Administrator ni comptes techniques
    en .local comme l'agent IA)."""
    return [u for u in frappe.db.sql_list("""
        SELECT DISTINCT u.name FROM `tabUser` u JOIN `tabHas Role` r ON r.parent = u.name AND r.parenttype = 'User'
        WHERE r.role = %s AND u.enabled = 1 AND u.user_type = 'System User' AND u.name != 'Administrator'
    """, ROLE_VALIDATION) if not u.endswith(".local")]


def _prevenir(destinataires, name, sujet):
    for u in {d for d in destinataires or [] if d and d != frappe.session.user}:
        frappe.get_doc({"doctype": "Notification Log", "for_user": u, "type": "Alert", "document_type": DESIGN,
                        "document_name": name, "subject": sujet, "from_user": frappe.session.user}).insert(ignore_permissions=True)


def _design(name, droit="write"):
    doc = frappe.get_doc(DESIGN, name)
    doc.check_permission(droit)
    return doc


def _etat(doc, rc=None) -> dict:
    rc = rc or config_enregistree()
    # un champ Currency vide vaut 0 en base : 0 = le montant par défaut de Config Prime
    montant = flt(doc.get("custom_prime_montant")) or rc["design_montant"]
    e = etat_d_un_design({"creation": doc.creation, "demande_le": doc.get("custom_demande_le"),
                          "envoye_le": doc.get("custom_envoye_le"), "valide_le": doc.get("custom_valide_le"),
                          "montant": montant},
                         rc["design_delais"], nowdate())
    return {**e, "delais": list(rc["design_delais"]), "envoye_par": doc.get("custom_envoye_par"),
            "valide_par": doc.get("custom_valide_par"), "avant_depart": bool(rc["depuis"] and getdate(e["demande_le"]) < getdate(rc["depuis"])),
            "depuis": rc["depuis"]}


def message_design(e: dict) -> tuple[str, str]:
    """PURE. La phrase en tête de la fiche et sa couleur."""
    j100, j50 = e["delais"]
    montant = nombre(e["montant"])
    if e["valide_le"]:
        return (f"Prime du design : validé le {format_date(e['valide_le'])}, remis {e['jours']} jour(s) après la demande"
                f" → {nombre(e['prime'], 1)} DT sur {montant}.", "green" if e["prime"] else "orange")
    if e["envoye_le"]:
        return (f"Prime du design : envoyé à la validation le {format_date(e['envoye_le'])}, {e['jours']} jour(s) après la"
                f" demande → {nombre(e['prime'], 1)} DT si la direction le valide.", "blue")
    reste = j100 - e["jours"]
    if reste >= 0:
        txt = f"{montant} DT s'il est envoyé d'ici {reste} jour(s)"
    elif e["jours"] <= j50:
        txt = f"{nombre(e['montant'] / 2, 1)} DT s'il est envoyé d'ici {j50 - e['jours']} jour(s)"
    else:
        txt = "plus de prime (délai dépassé)"
    return (f"Prime du design : demandé le {format_date(e['demande_le'])}, jour {e['jours']} — {txt}.",
            "orange" if reste < 0 else "blue")


@frappe.whitelist()
def etat_design(name):
    doc = _design(name, "read")
    e = _etat(doc)
    texte, couleur = message_design(e)
    if e["avant_depart"]:
        texte, couleur = "Prime du design : demande antérieure au départ de la prime.", "gray"
    elif not e["depuis"]:
        texte += " (la prime ne court pas encore : date de départ à poser dans Config Prime)"
    return {**e, "message": texte, "couleur": couleur,
            "peut_envoyer": not e["envoye_le"] and not e["valide_le"] and doc.has_permission("write"),
            "peut_valider": bool(e["envoye_le"] and not e["valide_le"] and _peut_valider()),
            "peut_regler": _peut_valider() and not e["valide_le"]}


@frappe.whitelist()
def envoyer_design(name):
    doc = _design(name)
    if doc.get("custom_valide_le"):
        frappe.throw("Ce design est déjà validé.")
    if doc.get("custom_envoye_le"):
        frappe.throw("Ce design attend déjà la validation.")
    rc = config_enregistree()
    valeurs = {"custom_envoye_le": now_datetime(), "custom_envoye_par": frappe.session.user,
               "custom_demande_le": doc.get("custom_demande_le") or getdate(doc.creation)}
    if not flt(doc.get("custom_prime_montant")):
        valeurs["custom_prime_montant"] = rc["design_montant"]
    frappe.db.set_value(DESIGN, name, valeurs, update_modified=False)
    doc.reload()
    e = _etat(doc, rc)
    doc.add_comment("Comment", f"📤 Envoyé à la validation, {e['jours']} jour(s) après la demande du "
                               f"{format_date(e['demande_le'])}.")
    _prevenir(_valideurs(), name, f"Design à valider : {doc.get('nom_produit') or name} ({e['jours']} jour(s))")
    return etat_design(name)


@frappe.whitelist()
def valider_design(name):
    if not _peut_valider():
        frappe.throw("Seule la direction valide un design.", frappe.PermissionError)
    doc = _design(name, "read")
    if not doc.get("custom_envoye_le") or doc.get("custom_valide_le"):
        frappe.throw("Ce design n'attend pas de validation.")
    frappe.db.set_value(DESIGN, name, {"custom_valide_le": now_datetime(), "custom_valide_par": frappe.session.user},
                        update_modified=False)
    doc.reload()
    e = _etat(doc)
    doc.add_comment("Comment", f"✅ Validé : remis {e['jours']} jour(s) après la demande, prime {nombre(e['prime'], 1)} DT.")
    _prevenir([doc.get("custom_envoye_par")], name, f"Design validé : {doc.get('nom_produit') or name}"
                                                     f" — prime {nombre(e['prime'], 1)} DT")
    return etat_design(name)


@frappe.whitelist()
def reprendre_design(name, motif=None):
    if not _peut_valider():
        frappe.throw("Seule la direction renvoie un design.", frappe.PermissionError)
    motif = (motif or "").strip()
    if not motif:
        frappe.throw("Dites ce qu'il faut reprendre.")
    doc = _design(name, "read")
    if not doc.get("custom_envoye_le") or doc.get("custom_valide_le"):
        frappe.throw("Ce design n'attend pas de validation.")
    envoye_par = doc.get("custom_envoye_par")
    frappe.db.set_value(DESIGN, name, {"custom_envoye_le": None, "custom_envoye_par": None}, update_modified=False)
    doc.add_comment("Comment", f"↩ À reprendre : {frappe.utils.escape_html(motif)} (le délai continue de courir).")
    _prevenir([envoye_par], name, f"Design à reprendre : {doc.get('nom_produit') or name} — {motif[:80]}")
    return etat_design(name)


@frappe.whitelist()
def regler_design(name, demande_le=None, montant=None):
    """La direction corrige la date de la demande ou le montant de ce design (avant validation)."""
    if not _peut_valider():
        frappe.throw("Seule la direction règle la prime d'un design.", frappe.PermissionError)
    doc = _design(name, "read")
    if doc.get("custom_valide_le"):
        frappe.throw("Ce design est déjà validé.")
    valeurs = {}
    if demande_le:
        valeurs["custom_demande_le"] = getdate(demande_le)
    if montant not in (None, ""):
        valeurs["custom_prime_montant"] = flt(montant)
    if valeurs:
        frappe.db.set_value(DESIGN, name, valeurs, update_modified=False)
        doc.add_comment("Comment", "⚙️ Prime du design réglée : "
                        + ", ".join(f"{'demandé le ' + format_date(v) if k == 'custom_demande_le' else nombre(v, 1) + ' DT'}"
                                    for k, v in valeurs.items()) + ".")
    return etat_design(name)
