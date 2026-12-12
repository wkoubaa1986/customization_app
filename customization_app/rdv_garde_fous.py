"""Garde-fous d'une intervention posée HORS du portail de rendez-vous (12/12/2026).

Le moteur du portail (`portail_rdv_planning`) ne pose jamais deux interventions en même temps chez un technicien, ni
un rendez-vous un jour d'absence. Mais un rendez-vous sur trois se saisit ailleurs — au calendrier, en glissant une
tuile, dans « Gérer les interventions », depuis une liste d'appel — et là rien n'était contrôlé : sur six semaines,
les quatre chevauchements et les six interventions posées un jour de congé venaient tous de ces chemins.

Ici on PRÉVIENT, on ne bloque pas (même parti pris que les jours fériés) : le magasin peut avoir une bonne raison —
deux techniciens sur la même adresse, un congé qui va être annulé. L'avis part à l'enregistrement, seulement quand la
date, l'heure ou le technicien viennent de changer.

⚠️ Appelé depuis `api.before_save_tache_de_travail` : « Tache de travail » est un DocType personnalisé, Frappe n'en
charge jamais le contrôleur.
"""
from __future__ import annotations

import datetime

import frappe
from frappe import _
from frappe.utils import cint, escape_html, formatdate, get_datetime, getdate

from customization_app import portail_rdv_planning as PL

DOCTYPE_TACHE = PL.DOCTYPE_TACHE
# Ce qu'on contrôle : les sorties chez un client. Une réunion ou une récupération se pose librement.
TYPES_CONTROLES = set(PL.DUREES) | {"Visite"}
STATUTS_IGNORES = {"Cancelled", "Completed"}
MAX_CITES = 2


def intervalle(debut, fin, type_intervention, jour_entier=False):
    """(début, fin) réels d'une tâche : sans fin (ou fin ≤ début), la durée de son type ; « toute la journée » couvre
    le jour. PURE."""
    debut = get_datetime(debut)
    if cint(jour_entier):
        minuit = datetime.datetime.combine(debut.date(), datetime.time.min)
        return minuit, minuit + datetime.timedelta(days=1)
    fin = get_datetime(fin) if fin else None
    if not fin or fin <= debut:
        fin = debut + datetime.timedelta(minutes=PL.DUREES.get(type_intervention, 60))
    return debut, fin


def chevauchements(debut, fin, autres):
    """Les tâches de `autres` ([{debut, fin, …}]) qui se déroulent en même temps que [debut, fin[. Deux tâches qui se
    touchent (l'une finit quand l'autre commence) ne se chevauchent pas. PURE."""
    return [a for a in autres if a["debut"] < fin and a["fin"] > debut]


def titre_court(titre, limite=60):
    """Une ligne lisible pour citer une tâche : le titre du calendrier tient sur trois lignes (secteur, « type :
    client », technicien) — on garde celle du client. PURE."""
    lignes = [" ".join(l.split()) for l in (titre or "").splitlines() if l.strip()]
    if not lignes:
        return ""
    choisie = next((l for l in lignes if ":" in l), lignes[0])
    return choisie if len(choisie) <= limite else choisie[:limite - 1].rstrip() + "…"


def message(nom, jour, motif_absence, conflits):
    """La phrase affichée, ou None s'il n'y a rien à dire. PURE.
    `motif_absence` : « en congé », « en jour de récupération »… ; `conflits` : [{titre, debut, fin, jour_entier}]."""
    morceaux = []
    if motif_absence:
        morceaux.append(_("{0} est {1} le {2}.").format(nom, motif_absence, formatdate(jour, "dd/MM/yyyy")))
    if conflits:
        cites = []
        for c in conflits[:MAX_CITES]:
            quand = _("toute la journée") if c.get("jour_entier") else "%s – %s" % (
                c["debut"].strftime("%H:%M"), c["fin"].strftime("%H:%M"))
            cites.append("« %s » (%s)" % (escape_html(titre_court(c.get("titre")) or _("tâche")), quand))
        reste = len(conflits) - len(cites)
        if reste > 0:
            cites.append(_("et {0} autre(s)").format(reste))
        morceaux.append(_("{0} a déjà une autre tâche à ce moment-là : {1}.").format(nom, ", ".join(cites)))
    if not morceaux:
        return None
    return "⚠️ %s %s" % (" ".join(morceaux), _("La tâche est enregistrée quand même."))


def _a_change(doc):
    """La date, l'heure ou le technicien viennent-ils de changer ? (Sinon on ne répète pas l'avis.)"""
    if doc.is_new():
        return True
    avant = doc.get_doc_before_save()
    if not avant:
        return True
    for champ in ("starts_on", "ends_on"):
        a, b = avant.get(champ), doc.get(champ)
        if (get_datetime(a) if a else None) != (get_datetime(b) if b else None):
            return True
    return (avant.get("custom_choix_du_staff") != doc.get("custom_choix_du_staff")
            or cint(avant.get("toute_la_journée")) != cint(doc.get("toute_la_journée"))
            or avant.get("status") in STATUTS_IGNORES)


def _autres_taches(employe, jour, exclure):
    """Les autres tâches du technicien ce jour-là (chef ou en renfort), annulées exclues."""
    from customization_app import renfort

    en_renfort = """ OR EXISTS (SELECT 1 FROM `tabTache Renfort` r WHERE r.parent = t.name
                       AND r.parenttype = 'Tache de travail' AND r.parentfield = 'renfort'
                       AND r.employe = %(e)s)""" if renfort.actif() else ""
    return frappe.db.sql(
        f"""SELECT t.name, t.titre, t.subject, t.starts_on, t.ends_on, t.custom_type_dintervention AS type_i,
                   t.`toute_la_journée` AS jour_entier, t.select_address AS adresse, t.secteur
            FROM `tab{DOCTYPE_TACHE}` t
            WHERE t.status != 'Cancelled' AND t.name != %(x)s AND t.starts_on IS NOT NULL
              AND DATE(t.starts_on) = %(jour)s
              AND (t.custom_choix_du_staff = %(e)s{en_renfort})
            ORDER BY t.starts_on""",
        {"e": employe, "jour": str(jour), "x": exclure or ""}, as_dict=True)


def controler(doc):
    """L'avis à afficher pour cette tâche, ou None. Ne lève jamais : un garde-fou ne doit pas empêcher d'enregistrer."""
    try:
        employe = doc.get("custom_choix_du_staff")
        if (not employe or not doc.get("starts_on") or doc.get("status") in STATUTS_IGNORES
                or doc.get("custom_type_dintervention") not in TYPES_CONTROLES or not _a_change(doc)):
            return None
        debut, fin = intervalle(doc.starts_on, doc.get("ends_on"), doc.get("custom_type_dintervention"),
                                doc.get("toute_la_journée"))
        jour = getdate(debut)
        motif, autres = None, []
        if (employe, jour) in PL._jours_conges([employe], jour, jour):
            motif = _("en congé")
        for l in _autres_taches(employe, jour, doc.name):
            sorti = bool(l.adresse or l.secteur) or l.type_i in PL.DUREES
            if cint(l.jour_entier) and not sorti:
                # absence posée en tâche (récupération, congé) : la même règle que `portail_rdv_planning.absents`
                motif = motif or _("en « {0} »").format(l.type_i or _("absence"))
                continue
            d, f = intervalle(l.starts_on, l.ends_on, l.type_i, l.jour_entier)
            autres.append({"debut": d, "fin": f, "titre": l.titre or l.subject or l.name,
                           "jour_entier": cint(l.jour_entier)})
        nom = frappe.db.get_value("Employee", employe, "employee_name") or employe
        return message(nom, jour, motif, chevauchements(debut, fin, autres))
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Garde-fous rendez-vous")
        return None


def suivre_promesse(doc):
    """La demi-journée promise suit un déplacement fait À LA MAIN (calendrier, glisser, « Gérer les interventions ») :
    quelqu'un du bureau a changé le jour ou l'heure — en accord avec le client, c'est son métier — et la promesse
    devient la demi-journée de la nouvelle heure. Sans cela, le champ garderait « Matin » sur une tâche passée à
    14:00, et « Optimiser la journée » ne saurait plus où il a le droit de la mettre.
    Ne crée jamais de promesse (une tâche qui n'en a pas n'en reçoit pas) ; le portail pose la sienne lui-même
    (`flags.promesse_posee`). Ne lève jamais."""
    try:
        if doc.flags.get("promesse_posee") or doc.is_new() or not doc.get(PL.CHAMP_PROMESSE) or not doc.get("starts_on"):
            return
        avant = doc.get_doc_before_save()
        if not avant or not avant.get("starts_on") or get_datetime(avant.get("starts_on")) == get_datetime(doc.get("starts_on")):
            return
        if cint(doc.get("toute_la_journée")):
            doc.set(PL.CHAMP_PROMESSE, "")
            return
        doc.set(PL.CHAMP_PROMESSE, PL.promesse_de(doc.get("starts_on")))
    except Exception:
        frappe.log_error(frappe.get_traceback(), "Garde-fous rendez-vous : demi-journée promise")


def avertir(doc, method=None):
    from customization_app.confirmation_entretien import avant_enregistrement

    suivre_promesse(doc)
    avant_enregistrement(doc)
    msg = controler(doc)
    if msg:
        frappe.msgprint(msg, indicator="orange", alert=True)
