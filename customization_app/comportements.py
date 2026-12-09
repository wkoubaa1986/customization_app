"""Toile d'araignée des comportements — axes notés sur 100 par employé et par trimestre.

Sa demande du 07/12/2026 : « pour chaque employé une araignée pour mesurer 4 comportements :
discipline, rapidité d'exécution, faire les tâches à temps » (le 4e, la qualité, est proposé par
moi et accepté : « l'avis clients sera fait par rapport aux messages »). Il veut la voir sur 2026
et s'en servir à partir de 2027.

Les axes sont les mêmes pour tous ; ce qui change d'un poste à l'autre, ce sont les indicateurs
qui les nourrissent — un indicateur ne compte pour un employé que s'il a assez de cas dans la
période (MIN_CAS) : le technicien est donc jugé sur ses interventions, la personne de l'accueil sur
sa caisse et ses rendez-vous, sans réglage par personne.

Note d'un axe = moyenne de ses indicateurs mesurés + la note donnée à la main par la direction
(1 à 5, doctype « Note Comportement ») si elle existe. Note globale = moyenne des axes mesurés.
À partir de `annee_comportements` (Config Prime, 2027) : l'employé voit sa toile dans « Ma prime »
et la note du trimestre est PROPOSÉE comme coefficient de sa prime — la direction valide.

Lecture seule, sauf `enregistrer_note`. Affiché par public/js/suivi_toile.js (onglet Primes).
"""
from __future__ import annotations

import json
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, nowdate

from customization_app import evaluation_trimestre as ET
from customization_app import rapport_prime as RP

AXES = (("discipline", "Discipline"), ("rapidite", "Rapidité d’exécution"),
        ("a_temps", "Tâches à temps"), ("qualite", "Qualité"), ("autonomie", "Autonomie"),
        ("direction", "Note de la direction"))
CLES_AXES = tuple(a for a, _l in AXES)
# L'autonomie vient de l'évaluation de fin de trimestre (40 % direction, 20 % lui, 40 % collègues) : pas de note à la main.
AXES_A_LA_MAIN = tuple(a for a in CLES_AXES if a != "autonomie")
PERIODES = ("annee",) + RP.TRIMESTRES
MIN_CAS = 3                     # en dessous, l'indicateur ne dit rien : il n'entre pas dans la note
TYPES_INTERVENTION = ("Entretien", "Installation", "Réparation", "Visite")
RETARD_AW = "Retard Aqua World"
TOLERANCE_MINUTES = 15          # arrivée chez le client : à l'heure jusqu'à 15 min après l'heure promise
JOURS_LIVRAISON_RAPIDE = 2
ECART_CAISSE = 0.5              # DT — en dessous, la caisse est juste
NOTE_MAX = 5                    # note à la main : 1 à 5
ARRIVEE_MATIN_MAX = 12 * 60     # une arrivée au magasin après midi n'est pas une arrivée du matin (demi-journée)
TRAJET_MATIN_MAX = 180          # minutes : au-delà, il est passé par le terrain avant d'arriver

# cle → (axe, libellé, explication). « cadence » : nombre par jour comparé à une cible, pas un taux.
INDICATEURS = {
    "depots_machines": ("discipline", "Machines reprises et déposées au magasin",
                        "Machines reprises lors de ses entretiens, réparations et visites. Une tâche marquée comme reprise compte même sans dossier magasin. Le dépôt est confirmé par la clôture de la réception au magasin. Chaque machine compte au trimestre de sa reprise."),
    "caisse_jour_meme": ("discipline", "Caisse comptée le jour même", "clôtures de caisse qu’il a comptées le jour de la clôture"),
    "verification_stock": ("discipline", "Vérifications de stock terminées", "fiches de vérification de stock menées jusqu’au bout"),
    "pointage_gps": ("discipline", "Arrivée pointée chez le client", "interventions terminées avec l’arrivée enregistrée (GPS)"),
    "arrivee_magasin": ("discipline", "Arrivée au magasin à l’heure", "matins où il est arrivé au magasin à l’heure, d’après le GPS de son véhicule (Présence Aquaworld) ; ne comptent pas : la voiture restée au magasin la nuit, le matin commencé chez un client"),
    "livraison_rapide": ("rapidite", f"Commandes livrées sous {JOURS_LIVRAISON_RAPIDE} jours", "commandes qu’il a saisies, de la commande à la première livraison"),
    "cadence": ("rapidite", "Interventions par jour", "interventions terminées par jour de terrain, comparées à la cible"),
    "avis_traite": ("rapidite", "« Pas content » traité sous 24 h", "avis négatifs qu’il a traités dans la journée qui suit"),
    "etapes_a_temps": ("a_temps", "Étapes du Suivi d’activité faites à la date", "étapes dont il est responsable, cochées au plus tard à la date prévue"),
    "livre_a_la_date": ("a_temps", "Commandes livrées à la date promise", "commandes qu’il a saisies, livrées au plus tard à la date de livraison annoncée"),
    "heure_promise": ("a_temps", "Arrivée à l’heure promise", f"interventions à heure fixe : arrivé au plus tard {TOLERANCE_MINUTES} min après l’heure"),
    "sans_retard": ("a_temps", "Interventions non annulées pour retard", f"interventions qui n’ont pas été annulées pour « {RETARD_AW} »"),
    "avis_content": ("qualite", "Clients contents après son intervention", "réponses « Content » au SMS d’avis envoyé après l’entretien"),
    "caisse_juste": ("qualite", "Caisse sans écart", "clôtures qu’il a comptées sans écart d’espèces"),
    "stock_juste": ("qualite", "Stock sans écart", "lignes comptées sans écart dans ses vérifications de stock"),
    "rdv_aboutis": ("qualite", "Rendez-vous pris qui aboutissent", "interventions qu’il a planifiées et qui ont été réalisées (non annulées)"),
}


# --------------------------------------------------------------------------- règles pures

def note_taux(bons: float, total: float) -> float | None:
    """PURE. Part des cas réussis, sur 100 ; None s'il y a trop peu de cas pour juger."""
    if flt(total) < MIN_CAS:
        return None
    return flt(min(max(flt(bons) / flt(total), 0.0), 1.0) * 100.0, 1)


def note_cadence(nombre: float, jours: float, cible: float) -> float | None:
    """PURE. Nombre par jour ramené à la cible (la cible atteinte = 100, jamais plus)."""
    if flt(jours) < MIN_CAS or flt(cible) <= 0:
        return None
    return flt(min(flt(nombre) / flt(jours) / flt(cible), 1.0) * 100.0, 1)


def note_main(note) -> float | None:
    """PURE. Note donnée à la main (1 à 5) ramenée sur 100 ; None s'il n'y en a pas."""
    n = flt(note)
    return flt(n * 100.0 / NOTE_MAX, 1) if 1 <= n <= NOTE_MAX else None


def moyenne(notes) -> float | None:
    """PURE. Moyenne des notes connues ; None s'il n'y en a aucune."""
    connues = [flt(n) for n in notes if n is not None]
    return flt(sum(connues) / len(connues), 1) if connues else None


def trimestre_de(jour) -> str:
    return RP.trimestre_de(jour)


def est_technicien(poste: str | None) -> bool:
    """PURE. Le nombre d'interventions par jour ne juge que celui dont c'est le métier."""
    return "technicien" in (poste or "").lower()


def minutes_de(heure) -> int | None:
    """PURE. « 08:30:00 », « 8:30 » ou une durée → minutes depuis minuit (510)."""
    if heure in (None, ""):
        return None
    if hasattr(heure, "total_seconds"):
        return int(heure.total_seconds() // 60)
    if hasattr(heure, "hour"):
        return heure.hour * 60 + heure.minute
    morceaux = str(heure).strip().split(":")
    try:
        return cint(morceaux[0]) * 60 + (cint(morceaux[1]) if len(morceaux) > 1 else 0)
    except Exception:
        return None


def arrivee_jugee(journee: dict, premiere_intervention=None) -> int | None:
    """PURE. L'heure d'arrivée au magasin (minutes depuis minuit) qu'on peut JUGER pour une journée de
    présence, ou None si la journée ne dit rien de sa ponctualité :
    - le véhicule a dormi au magasin (il est venu autrement : on ne voit pas son arrivée) ;
    - pas d'arrivée au magasin, ou arrivée après midi (demi-journée, ou journée commencée ailleurs) ;
    - trajet du matin inconnu ou de plus de 3 h (il est passé par le terrain) ;
    - il était déjà chez un client avant d'arriver (`premiere_intervention` : son premier pointage
      d'arrivée chez un client ce jour-là) : il a commencé sa journée sur le terrain, pas en retard."""
    arrivee = journee.get("arrivee_aquaworld")
    if not arrivee or journee.get("nuit_avant_lieu") == "Magasin":
        return None
    arrivee = get_datetime(arrivee)
    minutes = arrivee.hour * 60 + arrivee.minute
    duree = journee.get("duree_matin")
    if minutes >= ARRIVEE_MATIN_MAX or duree is None or flt(duree) > TRAJET_MATIN_MAX:
        return None
    if premiere_intervention and get_datetime(premiere_intervention) < arrivee:
        return None
    return minutes


def a_l_heure(minutes: int, heure, tolerance) -> bool:
    """PURE. Arrivé au plus tard à l'heure réglée + la tolérance."""
    return minutes <= (minutes_de(heure) or 0) + cint(tolerance)


def toile(mesures: dict, notes_main: dict, cible_cadence: float, afficher_reprises=False, evaluations=None) -> dict:
    """PURE. `mesures` : {cle d'indicateur: (bons, total)} pour UNE période ; `notes_main` :
    {axe: note 1–5}. → {axes: [{cle, libelle, note, indicateurs: […], note_main}], note, mesures}.
    Un axe sans indicateur mesuré ni note à la main reste « non mesuré » (note None) et n'entre
    pas dans la note globale. `evaluations` : {axe: ligne} de l'évaluation de fin de trimestre
    (evaluation_trimestre.indicateurs_de), ajoutée aux indicateurs de l'axe."""
    axes = []
    for cle_axe, libelle in AXES:
        indicateurs = []
        for cle, (axe, nom, aide) in INDICATEURS.items():
            if axe != cle_axe or cle not in mesures:
                continue
            bons, total = mesures[cle]
            if not flt(total) and not (cle == "depots_machines" and afficher_reprises):
                continue
            if cle == "cadence":
                note = note_cadence(bons, total, cible_cadence)
                texte = f"{flt(flt(bons) / flt(total), 1):g} par jour (cible {flt(cible_cadence, 1):g})"
            else:
                note = note_taux(bons, total)
                texte = f"{cint(bons)} sur {cint(total)}"
                if cle == "depots_machines":
                    texte = (f"{cint(bons)} / {cint(total)} · {flt(100 * bons / total, 1):g} %".replace(".", ",")
                             if total else "Aucune machine reprise")
            indicateurs.append({"cle": cle, "libelle": nom, "aide": aide, "bons": flt(bons), "total": flt(total),
                                "note": note, "texte": texte})
        if (evaluations or {}).get(cle_axe):
            indicateurs.append(evaluations[cle_axe])
        main = (notes_main or {}).get(cle_axe) or None
        note = moyenne([i["note"] for i in indicateurs] + [note_main(main)])
        axes.append({"cle": cle_axe, "libelle": libelle, "note": note, "note_main": main, "indicateurs": indicateurs})
    return {"axes": axes, "note": moyenne([a["note"] for a in axes]),
            "mesures": len([a for a in axes if a["note"] is not None])}


def coefficient_propose(note) -> float | None:
    """PURE. Le coefficient de prime que la toile propose pour un trimestre : la note, arrondie."""
    return None if note is None else flt(round(flt(note)), 0)


# --------------------------------------------------------------------------- mesures (lecture)

def _vide():
    return {p: [0.0, 0.0] for p in PERIODES}


def _ajouter(compteur, jour, bon, poids=1.0, total=None):
    """Compte un cas dans son trimestre et dans l'année. `total` : poids du dénominateur (défaut : `poids`)."""
    for periode in ("annee", trimestre_de(jour)):
        compteur[periode][0] += poids if bon else 0.0
        compteur[periode][1] += poids if total is None else total


def activite_reprises(employee, annee):
    """Une intervention par tâche du technicien. Le dépôt exige un dossier magasin réceptionné."""
    from customization_app.reparation_osmoseur import RAISON_REPRISE, TYPES_REPRISE

    resultats = {p: dict(deposees=0, reprises=0, taches=0, taches_avec_reprise=0) for p in PERIODES}
    aujourdhui = nowdate()
    debut, fin = f"{annee}-01-01", min(f"{annee}-12-31", aujourdhui)
    taches = frappe.db.sql("""
        SELECT t.starts_on AS jour, t.raison_annulation, t.status, COUNT(m.name) AS dossiers,
               COUNT(CASE WHEN m.date_cloture_reception < %(demain)s THEN 1 END) AS deposees
        FROM `tabTache de travail` t
        LEFT JOIN `tabMachine Reparation` m ON m.tache_origine = t.name AND m.docstatus < 2
        WHERE t.custom_choix_du_staff = %(employee)s AND t.docstatus < 2
          AND t.starts_on >= %(debut)s AND t.starts_on < %(fin)s
          AND t.custom_type_dintervention IN %(types)s
          AND (t.status = 'Completed' OR (t.status = 'Cancelled' AND t.raison_annulation = %(motif)s)
               OR m.name IS NOT NULL)
        GROUP BY t.name, t.starts_on, t.raison_annulation, t.status
    """, {"employee": employee, "debut": debut, "fin": add_days(fin, 1),
          "demain": add_days(aujourdhui, 1), "motif": RAISON_REPRISE, "types": TYPES_REPRISE}, as_dict=True)
    for t in taches:
        # Un dossier lié et le motif sur la même tâche décrivent la même reprise.
        reprises = max(t.dossiers, int(t.status == "Cancelled" and t.raison_annulation == RAISON_REPRISE))
        for periode in ("annee", trimestre_de(t.jour)):
            r = resultats[periode]
            r["taches"] += 1
            r["taches_avec_reprise"] += int(reprises > 0)
            r["reprises"] += reprises
            r["deposees"] += t.deposees
    for r in resultats.values():
        if r["taches"]:
            taux = f"{100 * r['taches_avec_reprise'] / r['taches']:.2f}".rstrip("0").rstrip(".").replace(".", ",")
            r["frequence_taches"] = f"{r['taches_avec_reprise']} sur {r['taches']} · {taux} %"
        else:
            r["frequence_taches"] = "Aucune intervention concernée"
    return resultats


def reprises_au_magasin(employee, annee):
    return {p: [r["deposees"], r["reprises"]] for p, r in activite_reprises(employee, annee).items()}


def _mesures(emp: dict, annee: int, reprises=None) -> dict[str, dict]:
    """{cle d'indicateur: {période: [bons, total]}} pour l'employé sur l'année (jusqu'à aujourd'hui)."""
    debut, fin = f"{annee}-01-01", min(f"{annee}-12-31", nowdate())
    fin_dt = f"{fin} 23:59:59"
    m = {cle: _vide() for cle in INDICATEURS}
    user = emp.user_id

    if user:
        # Caisse : les clôtures qu'il a comptées.
        for r in frappe.db.sql("""
            SELECT date_cloture, compte_le, ecart FROM `tabCloture Caisse`
            WHERE valide_par = %s AND date_cloture BETWEEN %s AND %s
              AND IFNULL(historique, 0) = 0 AND compte_le IS NOT NULL
        """, (user, debut, fin), as_dict=True):
            _ajouter(m["caisse_jour_meme"], r.date_cloture, getdate(r.compte_le) <= getdate(r.date_cloture))
            _ajouter(m["caisse_juste"], r.date_cloture, abs(flt(r.ecart)) <= ECART_CAISSE)

        # Commandes qu'il a saisies : vitesse de livraison, et tenue de la date promise.
        for r in frappe.db.sql("""
            SELECT so.transaction_date, so.delivery_date, so.status,
                   (SELECT MIN(dn.posting_date) FROM `tabDelivery Note Item` i
                    JOIN `tabDelivery Note` dn ON dn.name = i.parent
                    WHERE i.against_sales_order = so.name AND dn.docstatus = 1 AND dn.is_return = 0) AS premiere
            FROM `tabSales Order` so
            WHERE so.docstatus = 1 AND so.owner = %s
              AND (so.transaction_date BETWEEN %s AND %s OR so.delivery_date BETWEEN %s AND %s)
        """, (user, debut, fin, debut, fin), as_dict=True):
            if r.premiere and str(debut) <= str(r.transaction_date) <= str(fin):
                _ajouter(m["livraison_rapide"], r.transaction_date,
                         (getdate(r.premiere) - getdate(r.transaction_date)).days <= JOURS_LIVRAISON_RAPIDE)
            if r.delivery_date and str(debut) <= str(r.delivery_date) <= str(fin) and (r.premiere or r.status != "Closed"):
                _ajouter(m["livre_a_la_date"], r.delivery_date,
                         bool(r.premiere) and getdate(r.premiere) <= getdate(r.delivery_date))

        # Rendez-vous qu'il a planifiés : réalisés ou annulés.
        for r in frappe.db.sql("""
            SELECT starts_on, status FROM `tabTache de travail`
            WHERE owner = %s AND custom_type_dintervention IN %s AND starts_on BETWEEN %s AND %s
              AND status IN ('Completed', 'Cancelled')
        """, (user, TYPES_INTERVENTION, debut, fin_dt), as_dict=True):
            _ajouter(m["rdv_aboutis"], r.starts_on, r.status == "Completed")

        # Avis « Pas content » qu'il a traités.
        for r in frappe.db.sql("""
            SELECT repondu_le, traite_le FROM `tabAvis Entretien`
            WHERE reponse = 'Pas content' AND traite = 1 AND traite_par = %s AND repondu_le BETWEEN %s AND %s
        """, (user, debut, fin_dt), as_dict=True):
            if r.traite_le:
                _ajouter(m["avis_traite"], r.repondu_le,
                         (get_datetime(r.traite_le) - get_datetime(r.repondu_le)).total_seconds() <= 24 * 3600)

    m["depots_machines"] = ({p: [r["deposees"], r["reprises"]] for p, r in reprises.items()}
                           if reprises is not None else reprises_au_magasin(emp.name, annee))

    # Ses interventions chez les clients.
    premier_gps = frappe.db.sql("SELECT MIN(custom_gps_arrivee) FROM `tabTache de travail`")[0][0]
    jours_terrain = defaultdict(set)
    premier_client = {}                  # {jour: son premier pointage d'arrivée chez un client}
    for r in frappe.db.sql("""
        SELECT starts_on, status, raison_annulation, custom_gps_arrivee, IFNULL(custom_tournee_fixe, 0) AS heure_fixe,
               IFNULL(`toute_la_journée`, 0) AS journee
        FROM `tabTache de travail`
        WHERE custom_choix_du_staff = %s AND custom_type_dintervention IN %s AND starts_on BETWEEN %s AND %s
          AND status IN ('Completed', 'Cancelled')
    """, (emp.name, TYPES_INTERVENTION, debut, fin_dt), as_dict=True):
        _ajouter(m["sans_retard"], r.starts_on, not (r.status == "Cancelled" and r.raison_annulation == RETARD_AW))
        if r.status != "Completed":
            continue
        for periode in ("annee", trimestre_de(r.starts_on)):
            m["cadence"][periode][0] += 1
            jours_terrain[periode].add(getdate(r.starts_on))
        if r.custom_gps_arrivee:
            jour = getdate(r.custom_gps_arrivee)
            premier_client[jour] = min(premier_client.get(jour) or get_datetime(r.custom_gps_arrivee), get_datetime(r.custom_gps_arrivee))
        if premier_gps and get_datetime(r.starts_on) >= get_datetime(premier_gps):     # pas avant que le pointage existe
            _ajouter(m["pointage_gps"], r.starts_on, bool(r.custom_gps_arrivee))
        if r.heure_fixe and not r.journee and r.custom_gps_arrivee:
            retard = (get_datetime(r.custom_gps_arrivee) - get_datetime(r.starts_on)).total_seconds() / 60.0
            _ajouter(m["heure_promise"], r.starts_on, retard <= TOLERANCE_MINUTES)
    if est_technicien(emp.get("designation")):
        for periode, jours in jours_terrain.items():
            m["cadence"][periode][1] = float(len(jours))
    else:
        m["cadence"] = _vide()           # commercial, magasin, accueil : pas jugés au nombre d'interventions

    # Arrivée au magasin le matin, d'après la présence (GPS du véhicule, le sien ou celui de son équipage).
    config = RP._config()
    for j in _journees_presence(annee, debut, fin).get(emp.name, ()):
        minutes = arrivee_jugee(j, premier_client.get(getdate(j["date"])))
        if minutes is not None:
            _ajouter(m["arrivee_magasin"], j["date"], a_l_heure(minutes, config.get("heure_arrivee"), config.get("tolerance_arrivee")))

    # Vérifications de stock dont il a la charge.
    for r in frappe.db.sql("""
        SELECT date, statut, nb_lignes, nb_ecarts FROM `tabVerification Stock`
        WHERE employe = %s AND date BETWEEN %s AND %s AND statut != 'Annulée'
    """, (emp.name, debut, fin), as_dict=True):
        _ajouter(m["verification_stock"], r.date, r.statut == "Terminée")
        if r.statut == "Terminée" and cint(r.nb_lignes):
            _ajouter(m["stock_juste"], r.date, True, poids=max(cint(r.nb_lignes) - cint(r.nb_ecarts), 0), total=cint(r.nb_lignes))

    # Étapes du Suivi d'activité dont il est responsable, arrivées à échéance.
    for r in frappe.db.sql("""
        SELECT e.date_prevue, e.fait, e.fait_le, e.responsable, e.responsables_json
        FROM `tabActivite Etape` e JOIN `tabActivite Employe` a ON a.name = e.parent
        WHERE e.date_prevue BETWEEN %s AND %s AND a.statut != 'Annulée'
          AND (e.responsable = %s OR e.responsables_json LIKE %s)
    """, (debut, fin, emp.name, f'%"{emp.name}"%'), as_dict=True):
        _ajouter(m["etapes_a_temps"], r.date_prevue,
                 bool(r.fait) and bool(r.fait_le) and getdate(r.fait_le) <= getdate(r.date_prevue))

    # Avis des clients après ses interventions (SMS d'avis).
    for r in frappe.db.sql("""
        SELECT repondu_le, reponse FROM `tabAvis Entretien`
        WHERE technicien = %s AND IFNULL(reponse, '') != '' AND repondu_le BETWEEN %s AND %s
    """, (emp.name, debut, fin_dt), as_dict=True):
        _ajouter(m["avis_content"], r.repondu_le, r.reponse == "Content")
    return m


def _journees_presence(annee: int, debut, fin) -> dict[str, list]:
    """{employé: ses journées de présence de l'année}. Lu une fois par requête (la vue d'équipe
    demande toutes les toiles) ; si la présence n'est pas lisible, l'indicateur reste vide."""
    cache = frappe.flags.setdefault("_toile_presence", {})
    if annee not in cache:
        par = defaultdict(list)
        try:
            from customization_app import flotte_presence

            for l in flotte_presence.journees_qualifiees(debut, fin):
                if l.get("employe"):
                    par[l["employe"]].append(l)
        except Exception:
            frappe.log_error(frappe.get_traceback(), "Toile : arrivée au magasin (présence)")
        cache[annee] = par
    return cache[annee]


def _notes_main(employee: str, annee: int) -> dict[str, dict]:
    """{trimestre: {axe: note 1–5, "remarque": …}} — les notes données à la main par la direction."""
    out = defaultdict(dict)
    for r in frappe.get_all("Note Comportement", filters={"employee": employee, "annee": annee},
                            fields=["trimestre", "axe", "note", "remarque"]):
        out[r.trimestre][r.axe] = cint(r.note)
        if r.remarque:
            out[r.trimestre].setdefault("remarques", {})[r.axe] = r.remarque
    return out


def _notes_main_annee(par_trimestre: dict) -> dict:
    """PURE. Sur l'année : la moyenne (arrondie) des notes à la main des trimestres, axe par axe."""
    out = {}
    for axe in CLES_AXES:
        notes = [cint(t.get(axe)) for t in par_trimestre.values() if cint(t.get(axe))]
        if notes:
            valeur = sum(notes) / len(notes)
            out[axe] = valeur if axe == "direction" else cint(round(valeur))
    return out


def _annee_de_depart() -> int:
    return cint(RP._config().get("annee_comportements")) or RP.ANNEE_COMPORTEMENTS_DEFAUT


# --------------------------------------------------------------------------- API

@frappe.whitelist()
def employes_a_evaluer():
    """Annuaire réservé à la direction, indépendant des droits à prime."""
    RP._verifier_acces()
    return frappe.get_all("Employee", fields=["name", "employee_name"], order_by="employee_name, name")


@frappe.whitelist()
def toile_employe(employee=None, annee=None):
    """La toile d'un employé : l'année et ses 4 trimestres. La direction voit tout le monde, dès
    maintenant ; un employé ne voit que la sienne, et seulement à partir de l'année de départ."""
    employee = RP._employe_autorise(employee)
    if not employee:
        frappe.throw(_("Choisissez un employé."))
    annee = cint(annee) or getdate(nowdate()).year
    depart = _annee_de_depart()
    direction = RP.voit_tout()
    compte = annee >= depart
    if not direction and not compte:
        return {"visible": False, "employee": employee, "annee": annee, "depart": depart}
    emp = frappe.db.get_value("Employee", employee, ["name", "employee_name", "user_id", "designation"], as_dict=True)
    if not emp:
        frappe.throw(_("Employé introuvable : {0}").format(employee))
    config = RP._config()
    cible = flt(config.get("cible_interventions")) or RP.CIBLE_INTERVENTIONS_DEFAUT
    reprises = activite_reprises(employee, annee)
    mesures = _mesures(emp, annee, reprises)
    notes = _notes_main(employee, annee)
    # Autonomie et note de la direction : l'évaluation de fin de trimestre ; l'employé ne voit qu'un trimestre fini.
    evaluations = ET.indicateurs_toile(employee, annee, en_cours=direction)
    courant = RP.trimestre_courant(annee)
    prime_active = RP.a_une_prime(employee, config["modes"], RP._parts_construction(config))
    periodes = {}
    afficher_reprises = (est_technicien(emp.designation) or RP.compte_main_oeuvre(RP._mode_de(config, employee))
                        or mesures["depots_machines"]["annee"][1] > 0)
    for p in PERIODES:
        t = toile({cle: tuple(v[p]) for cle, v in mesures.items()},
                  _notes_main_annee(notes) if p == "annee" else notes.get(p) or {}, cible, afficher_reprises,
                  evaluations=evaluations.get(p))
        if afficher_reprises:
            t["frequence_reprises"] = reprises[p]["frequence_taches"]
        t["libelle"] = f"Année {annee}" if p == "annee" else RP.LIBELLES[p]
        t["ouvert"] = p == "annee" or RP.TRIMESTRES.index(p) <= RP.TRIMESTRES.index(courant)
        t["remarques"] = (notes.get(p) or {}).get("remarques") or {} if p != "annee" else {}
        t["coefficient_propose"] = coefficient_propose(t["note"]) if compte and prime_active and p != "annee" else None
        # L'heure réglée, dite dans l'explication de l'indicateur.
        for a in t["axes"]:
            for i in a["indicateurs"]:
                if i["cle"] == "arrivee_magasin":
                    limite = (minutes_de(config.get("heure_arrivee")) or 0) + cint(config.get("tolerance_arrivee"))
                    i["aide"] = f"{i['aide']} — à l’heure jusqu’à {limite // 60:02d}:{limite % 60:02d}"
        periodes[p] = t
    return {"visible": True, "employee": employee, "employee_name": emp.employee_name, "poste": emp.designation,
            "annee": annee, "depart": depart, "compte": compte, "prime_active": prime_active, "direction": direction, "trimestre_courant": courant,
            "axes": [{"cle": c, "libelle": l} for c, l in AXES if c in AXES_A_LA_MAIN], "periodes": periodes, "note_max": NOTE_MAX,
            "min_cas": MIN_CAS}


@frappe.whitelist()
def enregistrer_note(employee, annee, trimestre, notes, remarques=None):
    """Notes données à la main par la direction pour un trimestre : {axe: 1 à 5, ou vide pour retirer}."""
    RP._verifier_acces()
    if trimestre not in RP.TRIMESTRES:
        frappe.throw(_("Trimestre invalide : {0}").format(trimestre))
    notes = json.loads(notes) if isinstance(notes, str) else (notes or {})
    remarques = json.loads(remarques) if isinstance(remarques, str) else (remarques or {})
    for axe in AXES_A_LA_MAIN:
        if axe not in notes:
            continue
        note = cint(notes.get(axe))
        if note and not 1 <= note <= NOTE_MAX:
            frappe.throw(_("La note va de 1 à {0}.").format(NOTE_MAX))
        existant = frappe.db.get_value("Note Comportement", {"employee": employee, "annee": cint(annee),
                                                             "trimestre": trimestre, "axe": axe})
        if not note:
            if existant:
                frappe.delete_doc("Note Comportement", existant)
            continue
        doc = frappe.get_doc("Note Comportement", existant) if existant else frappe.new_doc("Note Comportement")
        doc.update({"employee": employee, "annee": cint(annee), "trimestre": trimestre, "axe": axe, "note": note,
                    "remarque": (remarques.get(axe) or "").strip()})
        doc.save()
    return toile_employe(employee, annee)
