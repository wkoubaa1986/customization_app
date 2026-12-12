"""
Moteur de planification du portail /rdv — la logique métier du 27/08/2026.

RÈGLES (décisions utilisateur) :
  - matinée 09:30 → 12:30 (180 min), après-midi 13:30 → 17:30 (240 min) ;
  - durées : Entretien 30 min, Réparation 60 min, Installation 75 min,
    et TOUJOURS 30 min de battement entre deux interventions ;
  - un employé travaille UNE demi-journée dans UN SEUL secteur (le matin et
    l'après-midi peuvent différer) ;
  - adresse « Hors Secteur » : pas de réservation en ligne (grisé à l'écran) ;
  - secteurs 8 et 9 : la JOURNÉE ENTIÈRE de l'employé est allouée au secteur ;
  - secteur 7 : demi-journée possible, l'autre demi-journée du même employé ne
    peut être que secteur 3, 4 (limitrophes) ou 7 ;
  - secteurs lointains 7/8/9 : UNE journée par semaine PAR secteur — si un jour
    de la semaine porte déjà ce secteur, seules ses demi-journées restantes
    sont proposables ;
  - employés : les N PREMIERS de la liste de la config travaillent les RDV en
    ligne (N = « Nombre d'employés mobilisables par jour ») ; un absent (congé,
    récupération) est remplacé par le suivant de la liste. Quand l'un des N est
    COMPLET, le réglage « Quand ces techniciens sont complets » décide
    (12/12/2026) : « les premiers de la liste seulement » — la journée se ferme,
    personne d'autre ne sort — ou « passer au suivant de la liste » ;
  - dimanche fermé, sauf autorisation ponctuelle en config avec un employé
    dédié ;
  - réservation à partir de DEMAIN.

Le placement est un empilement séquentiel depuis le début de la fenêtre :
somme des durées existantes + 30 min entre chacune. Les heures réelles des
tâches posées au Desk ne sont pas re-péroutées — l'heure du portail est un
ANCRAGE, le magasin garde la main.
"""
from __future__ import annotations

import datetime
import re

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_datetime, getdate

DOCTYPE_TACHE = "Tache de travail"

DEMIS = ("matin", "apres_midi")
FENETRES_DEFAUT = {
    "matin": ("09:30:00", "12:30:00"),
    "apres_midi": ("13:30:00", "17:30:00"),
}


def _heure(valeur, defaut):
    """« 9:30 » / « 09:30:00 » / timedelta -> « HH:MM:SS ». Repli sur le défaut."""
    brut = str(valeur or "").strip()
    if not brut:
        return defaut
    morceaux = brut.split(":")
    if not morceaux[0].isdigit():
        return defaut
    h = int(morceaux[0])
    m = int(morceaux[1]) if len(morceaux) > 1 and morceaux[1].isdigit() else 0
    if not (0 <= h <= 23 and 0 <= m <= 59):
        return defaut
    return "%02d:%02d:00" % (h, m)


def fenetres():
    """Fenêtres horaires des demi-journées — réglables dans la config
    (« Horaires des demi-journées »), repli sur les valeurs historiques
    09:30-12:30 / 13:30-17:30. Une fenêtre incohérente (fin ≤ début) retombe
    sur le défaut : une faute de frappe dans la config ne doit pas fermer le
    portail. Lu UNE fois par requête (les recherches de trous bouclent)."""
    memo = getattr(frappe.local, "rdv_fenetres", None)
    if memo:
        return memo
    v = frappe.db.get_singles_dict("Config Portail RDV") or {}
    out = {}
    for demi, (champ_d, champ_f) in (("matin", ("matin_debut", "matin_fin")),
                                     ("apres_midi", ("apres_midi_debut",
                                                     "apres_midi_fin"))):
        debut = _heure(v.get(champ_d), FENETRES_DEFAUT[demi][0])
        fin = _heure(v.get(champ_f), FENETRES_DEFAUT[demi][1])
        out[demi] = (debut, fin) if debut < fin else FENETRES_DEFAUT[demi]
    frappe.local.rdv_fenetres = out
    return out


# Le MATIN, la dernière intervention peut finir un peu après la fin de la plage (Wassim, 12/12/2026 : « accepte ça pour
# la matinée sans le montrer dans l'application ») : une installation + deux entretiens entre 10 h et 13 h finissent à
# 13 h 15. Le technicien arrive toujours DANS la plage ; le client lit « 10:00 – 13:00 », jamais l'heure de fin de
# travail. L'après-midi reste strict. Lu par la recherche de créneaux ET par l'optimisation des tournées.
DEPASSEMENT_FIN = {"matin": 15, "apres_midi": 0}


def fenetres_travail():
    """Les fenêtres de TRAVAIL : celles du client (fenetres()), fin prolongée de DEPASSEMENT_FIN. Jamais affichées."""
    out = {}
    for demi, (debut, fin) in fenetres().items():
        minutes = int(fin[:2]) * 60 + int(fin[3:5]) + DEPASSEMENT_FIN.get(demi, 0)
        out[demi] = (debut, "%02d:%02d:00" % (min(minutes, 23 * 60 + 59) // 60, min(minutes, 23 * 60 + 59) % 60))
    return out


def plus_longue_fenetre():
    """La plus longue demi-journée, en minutes (240 par défaut : l'après-midi). Une intervention plus longue ne se
    réserve pas en ligne : elle ne tient dans aucune."""
    def minutes(h):
        return int(h[:2]) * 60 + int(h[3:5])
    return max(minutes(f) - minutes(d) for d, f in fenetres().values())


# La DEMI-JOURNÉE PROMISE au client (12/12/2026) : un vrai champ de la tâche, et non plus trois mots dans son titre.
# Le portail l'écrit à la réservation et au déplacement ; « Optimiser la journée » ne sort jamais une tâche de la
# demi-journée promise. Vide = aucune promesse (tâche posée à la main, journée entière).
CHAMP_PROMESSE = "demi_journee_promise"
PROMESSES = {"matin": "Matin", "apres_midi": "Après-midi"}


def promesse_de(starts_on):
    """« Matin » ou « Après-midi » : la demi-journée où tombe cette heure — avant le début de l'après-midi, c'est
    le matin."""
    quand = get_datetime(starts_on)
    return PROMESSES["matin" if quand.strftime("%H:%M:%S") < fenetres()["apres_midi"][0] else "apres_midi"]


# Les machines dont l'intervention se réserve dans l'app (12/12/2026) — sa consigne : « pour le moment ils seront que
# sur les installations, entretiens et réparations domestiques », sans les adoucisseurs. Réglé là où sont ses temps de
# main d'œuvre : « Règles d'installation » > Durée par machine, colonne « RDV en ligne ».
def machines_en_ligne():
    """{catégorie: réservable} lu dans « Règles d'installation » > Durée par machine, colonne « RDV en ligne » (le
    réglage central des machines, 12/12/2026) — ou None si aucune case n'est cochée (aucune restriction)."""
    from customization_app import duree_tache
    reglage = {l["categorie"]: bool(l.get("en_ligne")) for l in duree_tache.reglage()["lignes"] if l["categorie"]}
    return reglage if any(reglage.values()) else None


def machines_refusees(categories, reglage="lire"):
    """Les machines de `categories` qui ne se réservent pas en ligne : décochées, ou absentes des durées. Aucune case
    cochée : aucune refusée. PURE si `reglage` est donné."""
    reglage = machines_en_ligne() if reglage == "lire" else reglage
    if not reglage:
        return []
    return [c for c in (categories or []) if not reglage.get(c)]


def fenetres_libellees():
    """« 09:30 – 12:30 » par demi-journée, pour l'affichage des boutons."""
    return {demi: "%s – %s" % (d[:5], f[:5]) for demi, (d, f) in fenetres().items()}


BATTEMENT = 30
DUREES = {"Entretien": 30, "Réparation": 75, "Installation": 75,
          # Livraison par notre équipe : on dépose, on vérifie, on repart.
          # 30 min et non 20 (décision 30/08) — c'est aussi le seul palier
          # existant du champ « Temps d'intervention » de la tâche.
          "Livraison": 30}
TEMPS_LIBELLE = {"Entretien": "30 min", "Réparation": "1 heure, 15 min",
                 "Installation": "1 heure, 15 min", "Livraison": "30 min"}

SECTEURS_JOURNEE_COMPLETE = {"Secteur 8", "Secteur 9"}
SECTEUR_COMBINABLE = "Secteur 7"
COMPAGNONS_SECTEUR_7 = {"Secteur 3", "Secteur 4", "Secteur 7"}
SECTEURS_LOINTAINS = {"Secteur 7", "Secteur 8", "Secteur 9"}
HORS_SECTEUR = "Hors Secteur"

HORIZON_PLANNING = 21   # trois semaines de grille proposées au client


# ------------------------------------------------------------------ lecture


def _liste_employes(config):
    lignes = frappe.get_all(
        "Portail RDV Employe",
        filters={"parent": "Config Portail RDV", "parenttype": "Config Portail RDV"},
        # « creation » départage deux lignes de même rang : un retrait puis un ajout faits par le code (départ puis
        # arrivée d'un employé) ont laissé Jamel et Radhouan tous deux au rang 3 — ordre indéterminé (19/11/2026).
        fields=["employe"], order_by="idx, creation")
    liste = [l.employe for l in lignes if l.employe]
    if not liste and config.get("employe_defaut"):
        liste = [config.get("employe_defaut")]
    return liste


# PLAFOND D'INTERVENTIONS PAR JOUR ET PAR TECHNICIEN (Wassim, 12/12/2026 : « limiter le nombre d'interventions par jour
# afin de donner le temps aux techniciens de faire leur montée en compétence, par technicien »). Réglé dans Config
# Portail RDV > Employés disponibles, colonne « Interventions par jour (max) » ; vide ou 0 = sans limite.
# Compte TOUT ce que le technicien a chez un client ce jour-là (tâches posées à la main et renforts compris) : arrivé à
# son plafond, l'app ne lui réserve plus rien — client, assistant ou magasin (« Employé fixe » compris). Une tâche posée
# à la main dans le calendrier n'est pas bloquée, mais elle compte.
CHAMP_PLAFOND = "max_interventions"


# Formation et construction d'une machine (12/12/2026) : le technicien qui la donne, la suit ou y est en renfort pour
# apprendre n'est pas chez un client — et pendant ce temps il n'est pas « libre » pour les rendez-vous (`_sortants`).
TYPES_APPRENTISSAGE = ("Formation", "Construction")
# La prospection occupe son créneau au magasin sans déclencher le remplacement propre aux ateliers.
TYPES_FIXES_MAGASIN = TYPES_APPRENTISSAGE + ("Prospection",)


def est_visite(adresse, secteur, type_intervention):
    """Une intervention chez un client, pour les réservations et les transferts de tournée. Un bloc fixe au
    magasin n’en est jamais une, même avec une adresse."""
    if type_intervention in TYPES_FIXES_MAGASIN:
        return False
    return bool(adresse or secteur) or type_intervention in DUREES


def plafonds_interventions():
    """{employé: plafond} des techniciens qui en ont un. Lu UNE fois par requête. Vide tant que la colonne n'existe
    pas (avant le migrate)."""
    memo = getattr(frappe.local, "rdv_plafonds", None)
    if memo is not None:
        return memo
    out = {}
    if frappe.db.has_column("Portail RDV Employe", CHAMP_PLAFOND):
        for l in frappe.get_all(
                "Portail RDV Employe", filters={"parent": "Config Portail RDV", "parenttype": "Config Portail RDV"},
                fields=["employe", CHAMP_PLAFOND]):
            if l.employe and cint(l.get(CHAMP_PLAFOND)) > 0:
                out[l.employe] = cint(l.get(CHAMP_PLAFOND))
    frappe.local.rdv_plafonds = out
    return out


def _fermer_complets(taches, plafonds):
    """Marque « complet » la journée d'un technicien arrivé à son plafond d'interventions. PURE.
    `taches` : le résultat de `_taches_periode` (modifié sur place et rendu)."""
    for (employe, _jour), entree in (taches or {}).items():
        plafond = cint((plafonds or {}).get(employe))
        if plafond and cint(entree.get("visites")) >= plafond:
            entree["complet"] = True
    return taches


def delai_standard(config):
    """Le délai minimum avant un rendez-vous, en jours (config, 1 par défaut :
    réservable dès demain)."""
    return cint(config.get("delai_jours")) or 1


def ouverture_type(config, type_intervention):
    """La date d'OUVERTURE de ce type de rendez-vous (config), ou None.

    Demande 30/08/2026 : on lance un type d'intervention à une date choisie
    (un service qui démarre, une équipe qui se forme) — avant elle, aucun
    créneau n'est proposé, quel que soit le délai standard. Un type absent de
    la table reste ouvert normalement.
    """
    if not type_intervention or not frappe.db.table_exists("Portail RDV Ouverture"):
        return None
    for ligne in frappe.get_all(
            "Portail RDV Ouverture",
            filters={"parent": "Config Portail RDV",
                     "parenttype": "Config Portail RDV",
                     "type_intervention": type_intervention},
            fields=["date_ouverture"], order_by="idx"):
        if ligne.date_ouverture:
            return getdate(ligne.date_ouverture)
    return None


REPOS_PARTENAIRE = (5, 6)   # samedi, dimanche : hors du délai de la zone partenaire (demande 03/10/2026)


def ajouter_jours_ouvres(date, n, repos=REPOS_PARTENAIRE):
    """`date` + n jours OUVRÉS (les jours de `repos`, weekday() 5 = samedi, 6 = dimanche, ne comptent pas). PURE.
    Jeudi + 3 → mardi ; vendredi + 3 → mercredi ; samedi + 3 → mercredi."""
    d, reste = getdate(date), max(cint(n), 0)
    while reste > 0:
        d = add_days(d, 1)
        if d.weekday() not in repos:
            reste -= 1
    return d


def premier_jour(config, contexte, type_intervention):
    """Le premier jour réservable : le délai standard (ou celui du partenaire,
    compté EN JOURS OUVRÉS — le week-end n'entre pas dans ses 3 jours, demande
    du 03/10/2026), repoussé à la date d'ouverture du type si elle est plus tardive.

    Un SEUL endroit décide — la grille, la réservation et le déplacement s'y
    réfèrent, sans quoi l'écran proposerait un créneau que le serveur refuse.
    """
    if contexte:
        debut = ajouter_jours_ouvres(getdate(), contexte.get("delai_jours") or delai_standard(config))
    else:
        debut = add_days(getdate(), delai_standard(config))
    if type_intervention == "Installation":
        # Sa règle du 03/12/2026 : nos techniciens ET le partenaire installent au plus tôt N jours ouvrés après la
        # demande (« Règles d'installation », le même délai que celui annoncé sur le site).
        from customization_app.installation_commande import regles

        n = regles().get("delai_site")
        if n:
            debut = max(debut, ajouter_jours_ouvres(getdate(), n))
    ouverture = ouverture_type(config, type_intervention)
    return max(debut, ouverture) if ouverture else debut


def contexte_partenaire(config, gouvernorat):
    """La ZONE PARTENAIRE (Sousse, Monastir… — décision 28/08/2026).

    Ces gouvernorats sont « Hors Secteur » pour l'équipe de Tunis, mais un
    employé PARTENAIRE les couvre : leurs clients peuvent donc réserver en
    ligne, avec ses propres règles — lui seul, un délai plus long (le
    déplacement se prépare), et le dimanche seulement s'il le travaille.
    -> dict ou None si l'adresse n'est pas dans la zone / aucun partenaire.
    """
    # Comparaison TOLÉRANTE aux fautes de frappe des deux côtés : accents,
    # casse, tirets et mots parasites (« Le Kef ») sont neutralisés, et un
    # écart minime (« Monastire ») retrouve son gouvernorat.
    from customization_app.sectorisation import gouvernorat_proche

    cible = gouvernorat_proche(gouvernorat) or (gouvernorat or "").strip()
    if not cible or not frappe.db.table_exists("Portail RDV Partenaire"):
        return None
    for ligne in frappe.get_all(
            "Portail RDV Partenaire",
            filters={"parent": "Config Portail RDV",
                     "parenttype": "Config Portail RDV"},
            fields=["employe", "gouvernorats", "delai_jours", "dimanche"],
            order_by="idx"):
        couverts = {gouvernorat_proche(g) or g.strip()
                    for g in (ligne.gouvernorats or "").split(",") if g.strip()}
        if ligne.employe and cible in couverts:
            return {
                "employes": [ligne.employe],
                "delai_jours": cint(ligne.delai_jours) or 3,
                "dimanche": bool(cint(ligne.dimanche)),
            }
    return None


def employes_fixables(config, contexte=None):
    """Les techniciens que le magasin peut IMPOSER pour une adresse (« Employé fixe ») : ceux du réglage, rien
    d'autre — la liste « Employés disponibles », ou le partenaire de la zone quand l'adresse est chez lui."""
    return list(contexte["employes"]) if contexte else _liste_employes(config)


def _nb_actifs(config, liste):
    nb = cint(config.get("nb_employes"))
    return min(nb, len(liste)) if nb else len(liste)


def _taches_periode(employes, debut, fin, exclure=None, *, distinguer_atelier=False):
    """{(employe, date): {"matin": [durées], "apres_midi": [durées],
    "secteurs": {"matin": set, "apres_midi": set}}} en UNE requête.
    `exclure` : nom d'une tâche à IGNORER — celle qu'on est en train de
    déplacer ne doit pas compter contre son propre nouveau créneau.
    `distinguer_atelier` : pour les tournées, une journée de formation ou de construction
    permet de céder des visites. Pour les réservations, elle reste une absence."""
    if not employes:
        return {}
    from customization_app import renfort

    colonnes = """t.starts_on, t.ends_on, t.custom_type_dintervention AS type_i, t.secteur,
                  t.`toute_la_journée` AS jour_entier, t.select_address AS adresse,
                  COALESCE(NULLIF(a.custom_state_s, ''), a.state) AS gouvernorat"""
    # 08/12/2026 : un technicien EN RENFORT sur une tâche est pris comme le chef — même créneau, même secteur.
    en_renfort = f"""
           UNION ALL
           SELECT t.name, r.employe AS employe, {colonnes}
           FROM `tabTache Renfort` r
           JOIN `tabTache de travail` t ON t.name = r.parent
           LEFT JOIN `tabAddress` a ON a.name = t.select_address
           WHERE r.parenttype = 'Tache de travail' AND r.parentfield = 'renfort'
             AND t.status != 'Cancelled' AND r.employe IN %(qui)s
             AND t.starts_on >= %(debut)s AND t.starts_on < %(fin)s""" if renfort.actif() else ""
    lignes = frappe.db.sql(
        f"""SELECT t.name, t.custom_choix_du_staff AS employe, {colonnes}
           FROM `tabTache de travail` t
           LEFT JOIN `tabAddress` a ON a.name = t.select_address
           WHERE t.status != 'Cancelled'
             AND t.custom_choix_du_staff IN %(qui)s
             AND t.starts_on >= %(debut)s AND t.starts_on < %(fin)s{en_renfort}""",
        {"qui": tuple(employes), "debut": str(debut),
         "fin": str(add_days(fin, 1))}, as_dict=True)
    out = {}
    for l in lignes:
        if not l.starts_on or (exclure and l.name == exclure):
            continue
        jour = l.starts_on.date()
        cle = (l.employe, jour)
        entree = out.setdefault(cle, {"matin": [], "apres_midi": [],
                                      "secteurs": {"matin": set(), "apres_midi": set()},
                                      "gouvernorats": set(), "jour_entier": False,
                                      "sorti": False, "absent": False, "pris": set()})
        # SORTI = il va chez un client (une adresse, un secteur, ou un type d'intervention). Une réunion, une
        # vérification de stock, une récupération n'en font pas une des N personnes sorties du jour (12/12/2026).
        sorti = est_visite(l.adresse, l.secteur, l.type_i)
        if sorti:
            entree["sorti"] = True
            entree["visites"] = cint(entree.get("visites")) + 1     # pour le plafond par technicien
        # Zone partenaire : UN gouvernorat par JOURNÉE (Sousse OU Monastir OU Mahdia — demande 03/10/2026).
        if l.gouvernorat:
            entree["gouvernorats"].add(_gouvernorat_normalise(l.gouvernorat))
        # ⚠️ « TOUTE LA JOURNÉE » COCHÉE = journée prise, quelles que soient les
        # heures saisies. C'est ainsi que sont posés les JOURS DE RÉCUPÉRATION
        # (tâche « Autre », 10:00-12:00 mais cochée) : lire les seules heures
        # laissait l'après-midi ouvert et proposait le technicien absent.
        if cint(l.jour_entier):
            entree["jour_entier"] = True
            # « Toute la journée » SANS client = une ABSENCE posée en tâche (récupération, congé) : il ne sort pas,
            # son suivant de la liste prend sa place — comme pour un congé approuvé (`absents`).
            if distinguer_atelier and l.type_i in TYPES_APPRENTISSAGE:
                # Ne jamais effacer une récupération également posée ce jour-là.
                entree["atelier_jour_entier"] = True
                entree["pris"].update(DEMIS)
            elif not sorti:
                entree["absent"] = True
            continue
        fin_reelle = l.ends_on or (l.starts_on + datetime.timedelta(
            minutes=DUREES.get(l.type_i, 60)))
        # Une intervention à cheval compte dans LES DEUX demi-journées : celle
        # de 12:30 à 13:45 mange aussi le début de l'après-midi.
        # Une intervention posée ENTRE les deux fenêtres (12:50 → 13:20) ne touche aucune des deux, mais son
        # battement, si : sans elle dans la liste, l'après-midi s'ouvrait à 13:30, dix minutes après (relecture de
        # Codex, 12/12/2026). Elle entre donc dans la recherche de trous dès qu'elle est à moins d'un battement
        # d'une fenêtre — sans y compter son secteur : le technicien n'y est pas pendant cette demi-journée.
        marge = datetime.timedelta(minutes=BATTEMENT)
        travail = fenetres_travail()
        fin_matin_travail = get_datetime("%s %s" % (jour, travail["matin"][1]))
        for demi, (h_debut, h_fin) in fenetres().items():
            ws = get_datetime("%s %s" % (jour, h_debut))
            we = get_datetime("%s %s" % (jour, h_fin))
            if l.starts_on < get_datetime("%s %s" % (jour, travail[demi][1])) + marge and fin_reelle > ws - marge:
                entree[demi].append((l.starts_on, fin_reelle))
                # Le dépassement permis du matin (13:00 → 13:15) n'impose pas son secteur à un après-midi qui
                # commencerait à 13:00 : le technicien y finit sa matinée, il n'y travaille pas.
                deborde = demi == "apres_midi" and l.starts_on < ws and fin_reelle <= fin_matin_travail
                if l.secteur and l.starts_on < we and fin_reelle > ws and not deborde:
                    entree["secteurs"][demi].add(l.secteur)
            # En formation ou en construction PENDANT la plage annoncée au client : cette demi-journée, il n'est pas
            # libre — le suivant de la liste qui l'est prend sa place (`_sortants`). Une formation finie avant la
            # plage (8 h 30 → 10 h) ne prend la place de personne.
            if l.type_i in TYPES_APPRENTISSAGE and l.starts_on < we and fin_reelle > ws:
                entree["pris"].add(demi)
                if distinguer_atelier:
                    # Les tournées ne peuvent céder au remplaçant que les visites en conflit réel.
                    entree.setdefault("ateliers", {}).setdefault(demi, []).append((l.starts_on, fin_reelle))
    return out


def _jours_conges(employes, debut, fin):
    """{(employe, date)} — congés et jours de récupération APPROUVÉS (Leave
    Application, hrms) : l'employé est indisponible TOUTE la journée, son
    remplaçant dans la liste prend le relais (précision utilisateur 27/08).
    Un congé d'une demi-journée bloque la journée entière — prudence : on ne
    promet pas un créneau à un technicien qui ne sera peut-être pas là."""
    if not employes:
        return set()
    lignes = frappe.db.sql(
        """SELECT employee, from_date, to_date FROM `tabLeave Application`
           WHERE docstatus = 1 AND status = 'Approved'
             AND employee IN %(qui)s
             AND from_date <= %(fin)s AND to_date >= %(debut)s""",
        {"qui": tuple(employes), "debut": str(debut), "fin": str(fin)},
        as_dict=True)
    out = set()
    for l in lignes:
        jour = max(getdate(l.from_date), getdate(debut))
        dernier = min(getdate(l.to_date), getdate(fin))
        while jour <= dernier:
            out.add((l.employee, jour))
            jour = add_days(jour, 1)
    return out


def _est_absent(entree):
    """Absence posée en tâche ce jour-là (« toute la journée » sans client : récupération, congé). PURE."""
    return bool(entree and entree.get("absent"))


def absents(employes, debut, fin, taches=None):
    """LA règle d'absence, une seule pour tout le monde (rendez-vous, garde-fous, « Optimiser la journée ») :
    {(employe, date)} des jours où l'employé ne travaille pas — congé ou récupération APPROUVÉ (Leave Application)
    OU tâche « toute la journée » sans client (jour de récupération, congé posé au calendrier).

    Avant le 12/12/2026 les deux sources se contredisaient : le congé approuvé libérait la place du technicien, la
    récupération posée en tâche la GARDAIT — avec un plafond à 1, les samedis de récupération du premier de la liste
    fermaient le portail alors que le suivant était libre.
    `taches` : le résultat de `_taches_periode` quand l'appelant l'a déjà (une requête de moins)."""
    employes = [e for e in (employes or []) if e]
    if not employes:
        return set()
    if taches is None:
        taches = _taches_periode(employes, debut, fin)
    return _jours_conges(employes, debut, fin) | {cle for cle, e in taches.items()
                                                  if cle[0] in employes and _est_absent(e)}


def _jours_secteurs_lointains(debut, fin):
    """{(lundi_iso, secteur): set(dates)} — les journées déjà consommées par
    chaque secteur lointain, TOUTES équipes confondues (la sortie lointaine est
    une journée de l'entreprise, pas d'un employé)."""
    lignes = frappe.db.sql(
        """SELECT DISTINCT DATE(starts_on) AS jour, secteur
           FROM `tabTache de travail`
           WHERE status != 'Cancelled' AND secteur IN %(loin)s
             AND starts_on >= %(debut)s AND starts_on < %(fin)s""",
        {"loin": tuple(SECTEURS_LOINTAINS),
         "debut": str(add_days(debut, -7)), "fin": str(add_days(fin, 8))},
        as_dict=True)
    out = {}
    for l in lignes:
        jour = getdate(l.jour)
        lundi = add_days(jour, -jour.weekday())
        out.setdefault((str(lundi), l.secteur), set()).add(jour)
    return out


# ------------------------------------------------------------------ règles


def _premier_creneau(intervalles, jour, demi, duree):
    """Le PREMIER trou réel de la demi-journée qui absorbe `duree` minutes,
    avec 30 min de battement autour des interventions existantes (demande
    27/08 : « toujours prendre le premier créneau disponible »).
    -> datetime de début, ou None. Les heures RÉELLES des tâches font foi —
    l'empilement estimé posait des RDV en fin de fenêtre alors que le début
    était libre."""
    # Fin de TRAVAIL (le matin : 15 min après la fin annoncée au client, DEPASSEMENT_FIN).
    debut_f, fin_f = fenetres_travail()[demi]
    ws = get_datetime("%s %s" % (jour, debut_f))
    we = get_datetime("%s %s" % (jour, fin_f))
    pas = datetime.timedelta(minutes=duree)
    battement = datetime.timedelta(minutes=BATTEMENT)

    occupes = sorted((max(d, ws - battement), min(f, we + battement))
                     for d, f in intervalles if f > ws - battement and d < we + battement)
    curseur = ws
    for d, f in occupes:
        if curseur + pas + battement <= d:
            return curseur
        if f + battement > curseur:
            curseur = f + battement
    if curseur + pas <= we:
        return curseur
    return None


def groupes_secteurs(config):
    """Les groupes de secteurs combinables sur une même demi-journée, lus dans
    la config (une ligne = un groupe, secteurs séparés par des virgules).
    Vide = règle stricte « un seul secteur par demi-journée »."""
    groupes = []
    for ligne in (config.get("groupes_secteurs") or "").splitlines():
        membres = {m.strip() for m in ligne.split(",") if m.strip()}
        if len(membres) > 1:
            groupes.append(membres)
    return groupes


def _compagnons(config, secteur):
    """Les secteurs qu'on accepte à côté de celui-ci sur la même demi-journée."""
    permis = {secteur}
    for groupe in groupes_secteurs(config):
        if secteur in groupe:
            permis |= groupe
    return permis


# ------------------------------------------------------------------ secteurs voisins (jours proches)
#
# Demande du 08/10/2026 : demain et après-demain, une demi-journée pas encore pleine ne doit pas rester à moitié vide
# parce qu'elle a commencé dans un secteur — elle accepte aussi un secteur VOISIN de ceux où le technicien va déjà.
# Plus loin dans le calendrier, la règle « un secteur par demi-journée » reste : il est encore temps de remplir la
# demi-journée avec son propre secteur.
#
# « Voisin » se MESURE : trajet entre les centres des deux secteurs (médiane des adresses localisées de l'année, cf.
# tournee_optimisation._centres_secteurs), OSRM corrigé du coefficient appris, ≤ le seuil du réglage dans les DEUX sens.
# Calculé UNE fois (un appel OSRM pour 6 ou 7 points, < 1 s) puis gardé en cache : la grille du client ne fait qu'une
# lecture de dictionnaire. Les secteurs 7, 8, 9 (lointains, quota d'une journée par semaine) et « Hors Secteur » n'ont
# jamais de voisins — leurs règles restent les leurs.
VOISINS_JOURS_DEFAUT = 2
VOISINS_MINUTES_DEFAUT = 25
VOISINS_CACHE = "portail_rdv_voisins"
VOISINS_CACHE_TTL = 26 * 3600            # recalculés chaque nuit ; 26 h pour ne jamais tomber à vide entre deux nuits
SECTEURS_SANS_VOISINS = SECTEURS_LOINTAINS | {HORS_SECTEUR}


def voisins_depuis_matrice(noms, minutes, seuil):
    """{secteur: set(voisins)} — voisins si le trajet entre centres est ≤ `seuil` minutes dans les deux sens. PURE."""
    out = {s: set() for s in noms if s not in SECTEURS_SANS_VOISINS}
    for i, a in enumerate(noms):
        for j, b in enumerate(noms):
            if i < j and a in out and b in out and max(minutes[i][j], minutes[j][i]) <= seuil:
                out[a].add(b)
                out[b].add(a)
    return out


def calculer_voisins(seuil):
    """Mesure les trajets entre centres de secteurs (un seul appel OSRM) et en déduit les voisins."""
    from customization_app import tournee_optimisation as T

    centres = T._centres_secteurs()
    noms = sorted((s for s in centres if s.startswith("Secteur") and s not in SECTEURS_SANS_VOISINS),
                  key=lambda s: (len(s), s))
    if len(noms) < 2:
        return {}
    reglage = T.config()
    minutes, _km, _source = T.matrice([centres[s] for s in noms], reglage["osrm"])
    coef = reglage.get("coef") or 1
    return voisins_depuis_matrice(noms, [[x * coef for x in ligne] for ligne in minutes], seuil)


def _seuil_voisins(config):
    return cint((config or {}).get("voisins_minutes")) or VOISINS_MINUTES_DEFAUT


def _nom_secteur(brut):
    """« 7 », « secteur 7 », « Secteur 7 » → « Secteur 7 ». PURE."""
    b = (brut or "").strip()
    m = re.fullmatch(r"(?:secteur\s*)?(\d+)", b, re.I)
    return "Secteur %s" % m.group(1) if m else b


def paires_secteurs(texte):
    """Les paires d'un réglage « une paire par ligne » (« Secteur 7, Secteur 3 » ou « 7, 3 »). Une ligne de plus de
    deux secteurs donne toutes ses paires. -> set de frozenset. PURE."""
    paires = set()
    for ligne in (texte or "").splitlines():
        noms = list(dict.fromkeys(_nom_secteur(x) for x in re.split(r"[,;]", ligne) if x.strip()))
        for i, a in enumerate(noms):
            for b in noms[i + 1:]:
                paires.add(frozenset((a, b)))
    return paires


def ajuster_voisins(voisins, ajouts, retraits):
    """Les choix de l'utilisateur par-dessus le calcul (08/10/2026 : « 6–5 et 2–1 non, 7 voisin de 3 et 4 ») : les
    paires AJOUTÉES sont voisines quel que soit le trajet, les RETIRÉES ne le sont jamais (le retrait l'emporte).
    Les secteurs 8/9 (journée entière) et « Hors Secteur » ne s'ajoutent jamais. PURE."""
    out = {k: set(v) for k, v in voisins.items()}
    interdits = SECTEURS_JOURNEE_COMPLETE | {HORS_SECTEUR}
    for paire in ajouts:
        if len(paire) == 2 and not paire & interdits:
            a, b = sorted(paire)
            out.setdefault(a, set()).add(b)
            out.setdefault(b, set()).add(a)
    for paire in retraits:
        if len(paire) == 2:
            a, b = sorted(paire)
            out.get(a, set()).discard(b)
            out.get(b, set()).discard(a)
    return out


def _cle_voisins(config):
    """Ce dont dépend le résultat : le cache n'est valable que pour ce seuil et ces ajustements."""
    config = config or {}
    norme = lambda texte: sorted("|".join(sorted(p)) for p in paires_secteurs(texte))
    return "%s/%s/%s" % (_seuil_voisins(config), norme(config.get("voisins_ajouts")), norme(config.get("voisins_retraits")))


def rafraichir_voisins(config=None):
    """Recalcule les voisins, les met en cache et les écrit (lecture seule) dans le réglage. Cron de nuit, et à
    l'enregistrement du réglage (le seuil a pu changer). -> {secteur: set}."""
    config = config if config is not None else (frappe.db.get_singles_dict("Config Portail RDV") or {})
    voisins = ajuster_voisins(calculer_voisins(_seuil_voisins(config)), paires_secteurs(config.get("voisins_ajouts")),
                              paires_secteurs(config.get("voisins_retraits")))
    frappe.cache().set_value(VOISINS_CACHE, {"cle": _cle_voisins(config), "voisins": {k: sorted(v) for k, v in voisins.items()}},
                             expires_in_sec=VOISINS_CACHE_TTL)
    frappe.local.rdv_voisins = voisins
    return voisins


def libeller_voisins(voisins):
    """« Secteur 1 : Secteur 2, Secteur 4 » par ligne, pour le réglage. PURE."""
    lignes = ["%s : %s" % (s, ", ".join(sorted(v, key=lambda x: (len(x), x))) or "aucun")
              for s, v in sorted(voisins.items(), key=lambda kv: (len(kv[0]), kv[0]))]
    return "\n".join(lignes)


def rafraichir_voisins_nuit():
    """Cron de nuit : voisins recalculés et affichés dans le réglage. Une panne laisse le cache précédent (26 h)."""
    config = frappe.db.get_singles_dict("Config Portail RDV") or {}
    try:
        texte = libeller_voisins(rafraichir_voisins(config))
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Portail RDV : secteurs voisins")
        return
    frappe.db.set_single_value("Config Portail RDV", "voisins_calcules", texte, update_modified=False)


def secteurs_voisins(config):
    """{secteur: set(voisins)} — depuis le cache (une lecture), recalculé seulement s'il manque ou si le seuil a changé.
    Une panne de calcul n'empêche jamais de réserver : pas de voisins, la règle stricte s'applique."""
    memo = getattr(frappe.local, "rdv_voisins", None)
    if memo is not None:
        return memo
    cache = frappe.cache().get_value(VOISINS_CACHE, expires=True)
    if cache and cache.get("cle") == _cle_voisins(config):
        voisins = {k: set(v) for k, v in (cache.get("voisins") or {}).items()}
        frappe.local.rdv_voisins = voisins
        return voisins
    try:
        return rafraichir_voisins(config)
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Portail RDV : secteurs voisins")
        frappe.local.rdv_voisins = {}
        return {}


def voisins_ouverts(config, jour, secteur):
    """Les secteurs voisins acceptés EN PLUS à côté de `secteur` ce jour-là : seulement de J+1 à J+N et si le réglage
    est coché ; vide sinon."""
    # Le secteur 7 peut recevoir des voisins AJOUTÉS à la main (3 et 4) : seul « Hors Secteur » est exclu ici ; les
    # secteurs 8/9 n'en ont jamais (calcul et ajustements les écartent, et leur règle de journée entière demeure).
    if not cint((config or {}).get("voisins_actif")) or secteur == HORS_SECTEUR:
        return set()
    ecart = (getdate(jour) - getdate()).days
    if ecart < 1 or ecart > (cint(config.get("voisins_jours")) or VOISINS_JOURS_DEFAUT):
        return set()
    return secteurs_voisins(config).get(secteur, set())


def _gouvernorat_normalise(nom):
    from customization_app.sectorisation import gouvernorat_proche
    return gouvernorat_proche(nom) or (nom or "").strip()


def _demi_faisable(entree, jour, demi, secteur, duree, config=None, gouvernorat=None):
    """L'employé peut-il prendre ce secteur, cette durée, sur cette demi-journée ?
    -> datetime de début (premier trou réel), ou None.
    `gouvernorat` (zone partenaire seulement) : la journée du partenaire est consacrée à UN gouvernorat —
    un jour déjà engagé à Sousse ne reçoit pas Monastir, matin comme après-midi."""
    entree = entree or {"matin": [], "apres_midi": [],
                        "secteurs": {"matin": set(), "apres_midi": set()},
                        "gouvernorats": set(), "jour_entier": False}
    # Journée entière prise (récupération, formation, congé posé en tâche), ou plafond d'interventions atteint :
    # rien ne se réserve ce jour-là chez cet employé.
    if entree.get("jour_entier") or entree.get("complet"):
        return None
    if gouvernorat:
        deja = entree.get("gouvernorats") or set()
        if deja and deja != {_gouvernorat_normalise(gouvernorat)}:
            return None
    autre = "apres_midi" if demi == "matin" else "matin"
    sect_ici = entree["secteurs"][demi]
    sect_autre = entree["secteurs"][autre]

    # Un seul secteur par demi-journée — sauf secteurs déclarés COMBINABLES
    # dans la config (ex. « Secteur 1, Secteur 2 »). Les tâches HISTORIQUES du
    # Desk mélangent parfois plusieurs secteurs : on n'exige pas la pureté du
    # passé, on refuse seulement d'AJOUTER un secteur incompatible avec ceux
    # où l'employé va déjà cette demi-journée.
    # Demain et après-demain (réglage), les secteurs VOISINS s'ajoutent : une demi-journée qui a encore de la place
    # ne reste pas à moitié vide pour une question de secteur (08/10/2026). Chaque secteur déjà présent doit être
    # voisin du nouveau. La place, elle, se vérifie plus bas comme toujours (premier trou + battement).
    permis = _compagnons(config or {}, secteur) | voisins_ouverts(config or {}, jour, secteur)
    if sect_ici and not sect_ici <= permis:
        return None
    # Journée allouée à un secteur 8/9 : rien d'autre ce jour-là.
    if any(s in SECTEURS_JOURNEE_COMPLETE and s != secteur for s in sect_ici | sect_autre):
        return None
    if secteur in SECTEURS_JOURNEE_COMPLETE:
        # L'autre demi-journée doit être vide ou déjà sur CE secteur.
        if sect_autre and sect_autre != {secteur}:
            return None
    if secteur == SECTEUR_COMBINABLE:
        # Secteur 7 : l'autre demi-journée seulement vide ou 3/4/7.
        if any(s not in COMPAGNONS_SECTEUR_7 for s in sect_autre):
            return None
    if SECTEUR_COMBINABLE in sect_autre and secteur not in COMPAGNONS_SECTEUR_7:
        return None

    return _premier_creneau(entree[demi], jour, demi, duree)


def _employe_bloque_jour(entree, jour):
    """Plus de place nulle part sur la journée (même pour 30 min) — ou journée
    entière prise (jour de récupération)."""
    entree = entree or {"matin": [], "apres_midi": []}
    if entree.get("jour_entier") or entree.get("complet"):
        return True
    return all(_premier_creneau(entree.get(d) or [], jour, d, min(DUREES.values())) is None
               for d in DEMIS)


# « Quand ces techniciens sont complets » (Config Portail RDV, demande du 12/12/2026) — ses mots : « soit utiliser plus
# de techniciens par rapport au nombre mobilisable par jour, soit que les techniciens premiers par rapport au nombre
# mobilisable : si 1 et Badis est tout pris, juste Badis ; si deux, que les deux premiers ».
MODE_PREMIERS = "Les premiers de la liste seulement"
MODE_SUIVANTS = "Passer au suivant de la liste"


def _deborder(config):
    """Un technicien complet est-il remplacé par le suivant de la liste ? Un réglage vide ou inconnu = non : seuls
    les premiers de la liste sortent."""
    return (config or {}).get("mode_plafond") == MODE_SUIVANTS


def _a_de_la_place(entree, jour, demi=None, duree=None):
    """Reste-t-il à ce technicien de quoi loger `duree` minutes sur cette demi-journée (battements compris) ? La
    place seule : les règles de secteur se vérifient ensuite (`_demi_faisable`). Sans `demi` : n'importe où dans la
    journée, pour l'intervention la plus courte."""
    entree = entree or {}
    if entree.get("jour_entier") or entree.get("complet"):
        return False
    if demi not in DEMIS:
        return not _employe_bloque_jour(entree, jour)
    return _premier_creneau(entree.get(demi) or [], jour, demi, cint(duree) or min(DUREES.values())) is not None


def _pool_du_jour(config, liste, taches, jour, conges=frozenset(), contexte=None, employe=None, demi=None, duree=None,
                  reglage=None):
    """Les techniciens qui prennent les rendez-vous en ligne ce jour-là : les N premiers PRÉSENTS de la liste — un
    absent (congé / récupération approuvé, ou posé en tâche) est remplacé par le suivant.

    `demi`, `duree` : la demande en cours — ils ne servent qu'au réglage « passer au suivant », qui remplace un
    technicien dès qu'il n'a plus la place de CETTE intervention sur CETTE demi-journée.

    En ZONE PARTENAIRE, pas de remplaçant : il n'y a que lui, et le dimanche
    dépend de son propre réglage."""
    # Jour férié (liste HRMS de la société) : fermé, sauf « Accepter les jours fériés » (19/10/2026).
    if not cint(config.get("accepter_feries")):
        from customization_app.jours_feries import est_ferie
        if est_ferie(jour):
            return []
    if employe:
        # TECHNICIEN IMPOSÉ PAR LE MAGASIN (« Employé fixe », 19/11/2026). C'est une décision humaine : l'ordre de la
        # liste ne s'applique pas — on a choisi QUI. Ce qui reste vrai, c'est ce qu'il ne peut pas faire : travailler
        # un dimanche fermé, pendant un congé, une journée déjà pleine (ou à son plafond d'interventions), ou un jour
        # où le réglage ne le fait pas sortir (plus bas). Les règles de secteur et de place se vérifient ensuite comme
        # pour tout le monde (`_demi_faisable`).
        if jour.weekday() == 6:
            dimanche = contexte["dimanche"] if contexte else (
                cint(config.get("autoriser_dimanche")) and config.get("employe_dimanche") == employe)
            if not dimanche:
                return []
        if (employe, jour) in conges or _employe_bloque_jour(taches.get((employe, jour)), jour):
            return []
        # « Selon le paramétrage, montre que les techniciens qui peuvent être sélectionnés » (Wassim, 12/12/2026) : le
        # technicien imposé doit être un de ceux que le réglage fait sortir ce jour-là. Avec « Les premiers de la liste
        # seulement », ce sont les N premiers PRÉSENTS (`reglage` = la liste du réglage, avec les tâches et congés de
        # tous) ; avec « Passer au suivant de la liste », le réglage autorise déjà toute la liste. Avant ce jour, un
        # technicien imposé passait devant le plafond — choix du 19/11/2026 jamais confirmé.
        if reglage and not contexte and jour.weekday() != 6 and not _deborder(config):
            # Les mêmes que ceux que l'app prendrait d'elle-même cette demi-journée, remplaçant d'un technicien en
            # formation compris (`_sortants`).
            if employe not in _sortants(config, reglage, taches, jour, conges, demi):
                return []
        return [employe]
    if contexte:
        if jour.weekday() == 6 and not contexte["dimanche"]:
            return []
        return [e for e in contexte["employes"]
                if (e, jour) not in conges
                and not _employe_bloque_jour(taches.get((e, jour)), jour)]
    if jour.weekday() == 6:  # dimanche
        if not cint(config.get("autoriser_dimanche")):
            return []
        dimanche = config.get("employe_dimanche")
        if not dimanche or (dimanche, jour) in conges:
            return []
        return [dimanche]
    nb = _nb_actifs(config, liste)

    # QUI SORT (ses règles du 12/12/2026, qui remplacent le « plafond de personnes mobilisées » du 02/09/2026 — celui-là
    # donnait une des N places à quiconque était déjà sorti ce jour-là, même le dernier de la liste envoyé à la main :
    # à 2, Badis + Jamel devenaient « les deux » et Mohamed Amine n'était plus proposé).
    #
    # L'ORDRE DE LA LISTE décide, et rien d'autre : un technicien plus bas dans la liste, sorti à la main par le
    # magasin, ne prend la place de personne et n'en reçoit aucune.
    #   - un ABSENT (congé ou récupération approuvé, ou posé en tâche « toute la journée » sans client) n'est pas là :
    #     le suivant de la liste prend son rang — règle du 27/08/2026, vraie dans les deux réglages ;
    #   - « Les premiers de la liste seulement » : les N premiers présents, point. Complets, ils ferment la journée ;
    #     le client se voit proposer un autre jour. À 1 : Badis seul. À 2 : Badis et Mohamed Amine.
    #   - « Passer au suivant de la liste » : les N premiers présents QUI ONT LA PLACE de cette intervention sur cette
    #     demi-journée. Un technicien complet est sauté, le suivant le remplace : il peut donc sortir plus de N
    #     personnes dans la journée — c'est le sens de ce réglage. Seule la PLACE fait passer au suivant, jamais le
    #     secteur : un premier de liste qui a du temps mais travaille ailleurs ne fait pas sortir un collègue.
    #   - FORMATION ou CONSTRUCTION (12/12/2026) : avec « Les premiers de la liste seulement », celui qui en a une
    #     pendant la demi-journée laisse son rang au suivant LIBRE, pour cette demi-journée (`_sortants`). « Passer au
    #     suivant » le fait déjà : celui qui n'a plus la place est sauté.
    if _deborder(config):
        presents = [e for e in liste if (e, jour) not in conges and not _est_absent(taches.get((e, jour)))]
        return [e for e in presents if _a_de_la_place(taches.get((e, jour)), jour, demi, duree)][:nb]
    return [e for e in _sortants(config, liste, taches, jour, conges, demi)
            if not _employe_bloque_jour(taches.get((e, jour)), jour)]


def _pris(entree, demi):
    """En formation ou en construction pendant cette demi-journée (meneur ou en renfort). PURE."""
    return demi in DEMIS and demi in ((entree or {}).get("pris") or ())


def _sortants(config, liste, taches, jour, conges, demi=None):
    """Les N techniciens du réglage qui sortent cette demi-journée, avec « Les premiers de la liste seulement ». PURE.

    Les N premiers PRÉSENTS. Sa règle du 12/12/2026 pour les jours de formation et de construction : « l'application
    peut prendre exceptionnellement le technicien qui est libre, c'est-à-dire qui ne fait ni formation ni
    construction ». Un technicien pris par une formation ou une construction pendant cette demi-journée laisse donc
    son rang au suivant de la liste qui est LIBRE — pour cette demi-journée seulement, il reprend sa place à l'autre.
    Faute de remplaçant libre, il garde son rang avec les heures qui lui restent : on ne ferme pas une demi-journée
    qu'il peut encore servir après sa formation. Sans `demi` : les N premiers présents, sans remplacement."""
    nb = _nb_actifs(config, liste)
    presents = [e for e in liste if (e, jour) not in conges and not _est_absent(taches.get((e, jour)))]
    libres = [e for e in presents if not _pris(taches.get((e, jour)), demi)]
    if len(libres) == len(presents):
        return presents[:nb]
    retenus = set(libres[:nb])
    for e in presents[:nb]:
        if len(retenus) >= nb:
            break
        retenus.add(e)
    return [e for e in presents if e in retenus]


MODE_REPARTITION = "Répartition sur les disponibles"


def _repartir(config):
    """Le portail répartit-il la charge, ou remplit-il le premier de la liste ?"""
    return (config or {}).get("mode_affectation") == MODE_REPARTITION


def _charge_demi(entree, demi):
    """Ce que l'employé a DÉJÀ sur cette demi-journée, en minutes.

    On compte la demi-journée et non la journée : c'est l'unité que le client
    réserve, et un technicien chargé le matin peut très bien être le plus libre
    de l'après-midi.
    """
    total = 0
    for debut, fin in (entree or {}).get(demi) or []:
        total += max(0, int((fin - debut).total_seconds() // 60))
    return total


def _quota_lointain_ok(lointains, jour, secteur):
    """1 journée/semaine PAR secteur lointain : si la semaine a déjà sa journée,
    seule CETTE journée reste proposable."""
    if secteur not in SECTEURS_LOINTAINS:
        return True
    lundi = add_days(jour, -jour.weekday())
    jours = lointains.get((str(lundi), secteur), set())
    return not jours or jour in jours


# ------------------------------------------------------------------ moteur


def disponibilites(config, secteur, type_intervention, horizon=HORIZON_PLANNING,
                   exclure=None, contexte=None, gouvernorat=None, employe=None, duree=None):
    """La grille des demi-journées faisables. -> [{date, matin, apres_midi}].

    `contexte` : zone partenaire (employé dédié, délai propre, dimanche) — la
    zone est « Hors Secteur » pour Tunis, mais couverte par le partenaire.
    `duree` : celle de la machine du client (duree_tache.pour_rdv, 08/12/2026), sinon celle du type."""
    if not DUREES.get(type_intervention):
        return []
    duree = cint(duree) or DUREES.get(type_intervention)
    if not contexte and (not secteur or secteur == HORS_SECTEUR):
        return []

    # `employe` : technicien imposé par le magasin — la grille est alors LA SIENNE, et seulement la sienne.
    reglage = list(contexte["employes"]) if contexte else _liste_employes(config)
    liste = [employe] if employe else reglage
    if not liste:
        return []
    debut = premier_jour(config, contexte, type_intervention)
    fin = add_days(getdate(), horizon)
    if debut > fin:
        # Type ouvert au-delà de l'horizon : rien à proposer pour l'instant.
        return []
    dimanche_inclus = [] if contexte else ([config.get("employe_dimanche")]
                                           if config.get("employe_dimanche") else [])
    # Toute la liste du réglage, même pour un technicien imposé : savoir qui est présent décide s'il sort ce jour-là.
    tout_le_monde = list(dict.fromkeys(liste + reglage + dimanche_inclus))
    taches = _fermer_complets(_taches_periode(tout_le_monde, debut, fin, exclure=exclure), plafonds_interventions())
    conges = _jours_conges(tout_le_monde, debut, fin)
    lointains = _jours_secteurs_lointains(debut, fin)

    jours = []
    jour = debut
    while jour <= fin:
        matin = apres_midi = False
        # Le quota « une journée par semaine » ne concerne QUE les secteurs
        # lointains de Tunis : la zone partenaire a son propre employé.
        if contexte or _quota_lointain_ok(lointains, jour, secteur):
            gouv = gouvernorat if contexte else None     # un gouvernorat par jour : zone partenaire seulement
            # Le pool se lit PAR demi-journée : avec « passer au suivant », celui qui remplace un technicien complet
            # le matin n'est pas forcément celui de l'après-midi.
            ouvert = {demi: any(_demi_faisable(taches.get((qui, jour)), jour, demi, secteur, duree, config, gouv)
                                is not None
                                for qui in _pool_du_jour(config, liste, taches, jour, conges, contexte, employe,
                                                         demi=demi, duree=duree,
                                                         # Un rendez-vous existant qu'on DÉPLACE garde son technicien.
                                                         reglage=None if exclure else reglage))
                      for demi in DEMIS}
            matin, apres_midi = ouvert["matin"], ouvert["apres_midi"]
        jours.append({"date": str(jour), "matin": matin, "apres_midi": apres_midi})
        jour = add_days(jour, 1)
    return jours


def _rang_secteur(entree, demi, secteur, permis):
    """Où en est ce technicien par rapport au secteur demandé, du plus proche au plus loin. PURE.
    0 : il y est déjà cette demi-journée ; 1 : il y est l'autre demi-journée ; 2 : il est cette demi-journée dans un
    secteur compatible (groupe ou voisin) ; 3 : il est sorti ailleurs ; 4 : il n'a rien."""
    if not entree:
        return 4
    secteurs = entree.get("secteurs") or {}
    ici = secteurs.get(demi) or set()
    la = secteurs.get("apres_midi" if demi == "matin" else "matin") or set()
    if secteur in ici:
        return 0
    if secteur in la:
        return 1
    if ici and ici <= permis:
        return 2
    return 3 if (ici or la) else 4


def ordre_affectation(pool, taches, jour, demi, secteur, permis, repartir=False):
    """Dans quel ordre essayer les techniciens du jour. PURE.

    12/12/2026 — « d'abord celui qui est déjà dans le secteur » : à 2 ou 3 techniciens, le moteur donnait le
    rendez-vous au premier de la liste même quand son collègue était déjà dans la rue d'à côté ; rejoué sur six
    semaines de demandes réelles, cela coupait 15 secteurs entre deux techniciens (9 à 10 avec cette règle, sans
    perdre un créneau). Le tri est STABLE : à rang égal, l'ordre reçu (celui de la liste) reprend la main.
      - « Priorité à l'ordre de la liste » : le rang du secteur, puis la liste ;
      - « Répartition sur les disponibles » : celui qui est déjà dans le secteur, sinon le moins chargé de la
        demi-journée."""
    def cle(e):
        entree = taches.get((e, jour))
        rang = _rang_secteur(entree, demi, secteur, permis)
        if repartir:
            return (0, 0) if rang <= 1 else (1, _charge_demi(entree, demi))
        return (rang, 0)
    return sorted(pool, key=cle)


def _candidats(config, jour, demi, secteur, contexte, employe, exclure, duree=None):
    """Qui peut prendre ce rendez-vous, dans l'ordre où l'app les essaie, et leurs tâches du jour.
    -> (employés, tâches). Lève si le secteur a déjà sa journée de la semaine ailleurs."""
    reglage = list(contexte["employes"]) if contexte else _liste_employes(config)
    liste = [employe] if employe else reglage
    tout_le_monde = list(dict.fromkeys(liste + reglage + ([] if contexte or employe else (
        [config.get("employe_dimanche")] if config.get("employe_dimanche") else []))))
    taches = _fermer_complets(_taches_periode(tout_le_monde, jour, jour, exclure=exclure), plafonds_interventions())
    conges = _jours_conges(tout_le_monde, jour, jour)
    lointains = {} if contexte else _jours_secteurs_lointains(jour, jour)
    if not contexte and not _quota_lointain_ok(lointains, jour, secteur):
        frappe.throw(_("Ce secteur a déjà sa journée cette semaine-là — "
                       "choisissez un autre créneau proposé."))
    # Un rendez-vous existant qu'on DÉPLACE (`exclure`) garde son technicien imposé, même hors des N du réglage.
    return _ordre_du_creneau(config, liste, None if exclure else reglage, taches, conges, jour, demi, secteur,
                             contexte, employe, duree), taches


def _ordre_du_creneau(config, liste, reglage, taches, conges, jour, demi, secteur, contexte, employe, duree):
    """Les techniciens qui peuvent prendre cette demi-journée, dans l'ordre où l'app les essaie — sur des tâches et
    des congés DÉJÀ lus (une réservation, ou toute la grille des heures)."""
    pool = _pool_du_jour(config, liste, taches, jour, conges, contexte, employe, demi=demi, duree=duree,
                         reglage=reglage)
    if employe:
        return pool
    if contexte:
        # Zone partenaire : un seul gouvernorat par journée, pas de secteurs — la charge seule départage.
        if _repartir(config):
            # Le tri est STABLE : à charge égale, l'ordre de la liste reprend la main.
            pool = sorted(pool, key=lambda e: _charge_demi(taches.get((e, jour)), demi))
        return pool
    permis = _compagnons(config or {}, secteur) | voisins_ouverts(config or {}, jour, secteur)
    return ordre_affectation(pool, taches, jour, demi, secteur, permis, _repartir(config))


def heures_possibles(entree, jour, demi, secteur, duree, config=None, gouvernorat=None):
    """Les heures que le magasin peut fixer pour cet employé sur cette demi-journée. -> [datetime]. PURE (hors
    lecture des fenêtres).

    RÈGLE (demande du 19/11/2026) : on ne propose que les heures qui NE FONT PERDRE AUCUN CRÉNEAU — celles où l'app
    aurait posé elle-même les rendez-vous l'un après l'autre : 30 min de battement après la dernière intervention (ou
    le début de la fenêtre), puis de « durée + 30 min » en « durée + 30 min » selon le type. Un entretien :
    13:30, 14:30, 15:30… ; une installation : 13:30, 15:15, 17:00. Fixer 14:00 pour un entretien aurait fermé la
    place de 13:30 sans en ouvrir une autre : la demi-journée tombait de 5 à 4.
    C'est le créneau automatique (`_premier_creneau`) rejoué jusqu'à ce que la demi-journée soit pleine : la première
    heure proposée est toujours celle que l'app aurait prise seule."""
    if _demi_faisable(entree, jour, demi, secteur, duree, config, gouvernorat) is None:
        return []
    pris = list((entree or {}).get(demi) or [])
    out = []
    while True:
        h = _premier_creneau(pris, jour, demi, duree)
        if h is None:
            return out
        out.append(h)
        pris.append((h, h + datetime.timedelta(minutes=duree)))


def heures_du_creneau(config, jour, demi, secteur, type_intervention, exclure=None,
                      contexte=None, gouvernorat=None, employe=None, duree=None):
    """Les heures que le magasin peut fixer sur cette demi-journée, chacune avec le technicien qui la prendrait
    (le premier de l'ordre d'affectation qui peut). -> [(datetime, employe)], triées."""
    duree = (cint(duree) or DUREES.get(type_intervention)) if DUREES.get(type_intervention) else None
    if not duree or demi not in DEMIS:
        return []
    if not contexte and (not secteur or secteur == HORS_SECTEUR):
        return []
    pool, taches = _candidats(config, jour, demi, secteur, contexte, employe, exclure, duree)
    out = {}
    for qui in pool:
        for h in heures_possibles(taches.get((qui, jour)), jour, demi, secteur, duree, config,
                                  gouvernorat if contexte else None):
            out.setdefault(h, qui)
    return sorted(out.items())


def heures_des_jours(config, secteur, type_intervention, horizon=HORIZON_PLANNING, exclure=None, contexte=None,
                     gouvernorat=None, employe=None, duree=None):
    """MAGASIN, « Heure fixe » (Wassim, 12/12/2026 : « donne un bouton heure fixe et donne les créneaux disponibles en
    plus de détails […] montre que les techniciens qui peuvent être sélectionnés »). Toute la grille, heure par heure :
    -> [{"date", "matin": [(datetime, [employés])], "apres_midi": [...]}].

    Les MÊMES règles que la grille des demi-journées et que la réservation (`heures_possibles`, pool du jour) : absents
    (congé, récupération), journées pleines, plafond d'interventions, secteurs, réglage des techniciens. Les employés
    d'une heure sont dans l'ordre où l'app les essaierait : le premier est celui qu'elle prendrait seule."""
    if not DUREES.get(type_intervention):
        return []
    duree = cint(duree) or DUREES.get(type_intervention)
    if not contexte and (not secteur or secteur == HORS_SECTEUR):
        return []
    reglage = list(contexte["employes"]) if contexte else _liste_employes(config)
    liste = [employe] if employe else reglage
    if not liste:
        return []
    debut = premier_jour(config, contexte, type_intervention)
    fin = add_days(getdate(), horizon)
    if debut > fin:
        return []
    dimanche_inclus = [] if contexte else ([config.get("employe_dimanche")] if config.get("employe_dimanche") else [])
    tout_le_monde = list(dict.fromkeys(liste + reglage + dimanche_inclus))
    taches = _fermer_complets(_taches_periode(tout_le_monde, debut, fin, exclure=exclure), plafonds_interventions())
    conges = _jours_conges(tout_le_monde, debut, fin)
    lointains = {} if contexte else _jours_secteurs_lointains(debut, fin)
    gouv = gouvernorat if contexte else None
    jours, jour = [], debut
    while jour <= fin:
        ligne = {"date": str(jour), "matin": [], "apres_midi": []}
        if contexte or _quota_lointain_ok(lointains, jour, secteur):
            for demi in DEMIS:
                heures = {}
                for qui in _ordre_du_creneau(config, liste, None if exclure else reglage, taches, conges, jour, demi,
                                             secteur, contexte, employe, duree):
                    for h in heures_possibles(taches.get((qui, jour)), jour, demi, secteur, duree, config, gouv):
                        heures.setdefault(h, []).append(qui)
                ligne[demi] = sorted(heures.items())
        jours.append(ligne)
        jour = add_days(jour, 1)
    return jours


def employes_mobilisables(config, contexte=None, type_intervention=None, horizon=HORIZON_PLANNING):
    """Les techniciens que le magasin peut imposer SELON LE RÉGLAGE (12/12/2026), dans l'ordre de la liste.
    « Passer au suivant de la liste » ou zone partenaire : toute la liste. « Les premiers de la liste seulement » :
    ceux qui sont parmi les N premiers PRÉSENTS au moins un jour de la grille (un absent est remplacé par le suivant),
    plus l'employé du dimanche si le dimanche est ouvert."""
    liste = employes_fixables(config, contexte)
    if contexte or _deborder(config) or _nb_actifs(config, liste) >= len(liste):
        return liste
    debut, fin = premier_jour(config, None, type_intervention), add_days(getdate(), horizon)
    taches = _taches_periode(liste, debut, fin) if debut <= fin else {}
    conges = _jours_conges(liste, debut, fin) if debut <= fin else set()
    nb, retenus, jour = _nb_actifs(config, liste), set(), debut
    while jour <= fin and len(retenus) < len(liste):
        if jour.weekday() != 6:
            # Par demi-journée : le remplaçant d'un technicien en formation doit pouvoir être choisi lui aussi.
            for demi in DEMIS:
                retenus.update(_sortants(config, liste, taches, jour, conges, demi))
        jour = add_days(jour, 1)
    if cint(config.get("autoriser_dimanche")) and config.get("employe_dimanche") in liste:
        retenus.add(config.get("employe_dimanche"))
    return [e for e in liste if e in retenus] or liste[:nb]


def placer(config, jour, demi, secteur, type_intervention, exclure=None,
           contexte=None, gouvernorat=None, employe=None, heure=None, duree=None):
    """Choisit l'employé (ordre de la liste = priorité) et l'heure de début.
    -> (employe, starts_on, duree_minutes) ou lève.

    `employe` et `heure` viennent du MAGASIN seulement (« Employé fixe », « Heure fixe ») : le technicien imposé est
    le seul essayé, l'heure imposée est prise telle quelle si elle respecte les règles — sinon refus, jamais un
    créneau « à peu près »."""
    if not DUREES.get(type_intervention):
        frappe.throw(_("Type de rendez-vous inconnu."))
    duree = cint(duree) or DUREES.get(type_intervention)
    if not contexte and (not secteur or secteur == HORS_SECTEUR):
        frappe.throw(_("Cette adresse est hors secteur — appelez-nous pour "
                       "organiser l'intervention."))
    if demi not in DEMIS:
        frappe.throw(_("Choisissez matin ou après-midi."))

    pool, taches = _candidats(config, jour, demi, secteur, contexte, employe, exclure, duree)
    gouv = gouvernorat if contexte else None

    # QUI PREND LE RENDEZ-VOUS : réglage « Affectation des rendez-vous » (Config Portail RDV), demande du 02/09/2026.
    #   - « Priorité à l'ordre de la liste » (historique) : le premier employé éligible prend, et on ne descend
    #     qu'une fois sa journée pleine. C'est un EMPILEMENT — le 14/09, Akram en avait 7 quand Sadok en avait 2.
    #   - « Répartition sur les disponibles » : le MOINS CHARGÉ de la demi-journée prend ; l'ordre de la liste ne
    #     départage plus qu'à égalité (tri fait dans `_candidats`).
    if heure:
        cible = get_datetime("%s %s" % (jour, heure))
        for qui in pool:
            if cible in heures_possibles(taches.get((qui, jour)), jour, demi, secteur, duree, config, gouv):
                return qui, cible, duree
        frappe.throw(_("Cette heure n'est plus libre — choisissez-en une autre."))
    for qui in pool:
        starts_on = _demi_faisable(taches.get((qui, jour)), jour, demi, secteur, duree, config, gouv)
        if starts_on is not None:
            return qui, starts_on, duree

    frappe.throw(_("Ce créneau vient d'être pris — choisissez-en un autre."))


# ------------------------------------------------------------------ hors zone avec déplacement payé
#
# Sa décision du 03/12/2026 (nuit) : le client qui a commandé l'installation HORS ZONE avec ses km aller-retour (panier
# du site ou commande ERPNext) choisit lui-même sa date en ligne, à partir du délai d'installation, selon les
# disponibilités. Un déplacement lointain prend la JOURNÉE d'un technicien de l'équipe : on ne propose que des jours où
# l'un d'eux n'a encore rien, et la tâche est posée « toute la journée » (le moteur la lit déjà ainsi : rien d'autre
# ne se réserve chez lui ce jour-là). Proposé en « matin » : départ le matin, l'heure d'arrivée se confirme la veille.


def _libres_toute_la_journee(config, liste, taches, jour, conges):
    """Les techniciens de l'équipe (pool du jour : les premiers de la liste, congés, fériés) qui n'ont RIEN ce
    jour-là. Jamais le dimanche. Avec « passer au suivant », celui qui a déjà une tâche est sauté comme un complet :
    c'est sa journée entière qu'on réserve."""
    if jour.weekday() == 6:
        return []
    if _deborder(config):
        return _pool_du_jour(config, [e for e in liste if not taches.get((e, jour))], {}, jour, conges)
    return [e for e in _pool_du_jour(config, liste, taches, jour, conges) if not taches.get((e, jour))]


def disponibilites_hors_zone(config, type_intervention, horizon=HORIZON_PLANNING, exclure=None):
    """La grille d'une installation hors zone avec déplacement payé. -> [{date, matin, apres_midi}] (après-midi
    jamais proposé)."""
    if not DUREES.get(type_intervention):
        return []
    liste = _liste_employes(config)
    if not liste:
        return []
    debut = premier_jour(config, None, type_intervention)
    fin = add_days(getdate(), horizon)
    taches = _taches_periode(liste, debut, fin, exclure=exclure)
    conges = _jours_conges(liste, debut, fin)
    jours, jour = [], debut
    while jour <= fin:
        jours.append({"date": str(jour), "matin": bool(_libres_toute_la_journee(config, liste, taches, jour, conges)),
                      "apres_midi": False})
        jour = add_days(jour, 1)
    return jours


def placer_hors_zone(config, jour, type_intervention, exclure=None):
    """Le technicien libre toute la journée (ordre de la liste) et le début de la matinée. -> (employe, starts_on,
    duree_minutes jusqu'à la fin de l'après-midi) ou lève."""
    if not DUREES.get(type_intervention):
        frappe.throw(_("Type de rendez-vous inconnu."))
    jour = getdate(jour)
    if jour < premier_jour(config, None, type_intervention):
        frappe.throw(_("Choisissez une date à partir du {0}.").format(
            premier_jour(config, None, type_intervention).strftime("%d/%m/%Y")))
    liste = _liste_employes(config)
    taches = _taches_periode(liste, jour, jour, exclure=exclure)
    conges = _jours_conges(liste, jour, jour)
    libres = _libres_toute_la_journee(config, liste, taches, jour, conges)
    if not libres:
        frappe.throw(_("Ce jour vient d'être pris — choisissez-en un autre."))
    f = fenetres()
    debut = get_datetime("%s %s" % (jour, f["matin"][0]))
    fin = get_datetime("%s %s" % (jour, f["apres_midi"][1]))
    return libres[0], debut, int((fin - debut).total_seconds() // 60)
