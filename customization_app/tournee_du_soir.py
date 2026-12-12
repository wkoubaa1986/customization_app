"""Résumé du soir de l'optimisation des tournées — demande de Wassim du 12/12/2026.

Chaque soir à 19 h 15 (avant le SMS de 20 h qui annonce l'heure au client), la proposition du lendemain est calculée
comme le ferait le bouton « 🗺️ Optimiser la journée » avec ses cases par défaut, puis envoyée par e-mail.
RIEN N'EST APPLIQUÉ : ni heure, ni technicien, ni message au client. Pour appliquer, on passe par le bouton.

Le calcul est celui de tournee_optimisation.proposer ; ce fichier ne fait que choisir les employés comme l'écran,
écrire le résumé et l'envoyer. Le réglage est dans « Config Optimisation Tournees » > Résumé du soir.
"""
import json
from datetime import timedelta

import frappe
from frappe.utils import cint, escape_html, get_url, getdate, nowdate

CONFIG = "Config Optimisation Tournees"
JOURS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
APRES_MIDI_DEFAUT = 14 * 60
MAX_AVERTISSEMENTS = 12


# ── Fonctions pures (testées sans site) ──────────────────────────────────────────────────────────────────────────────

def minutes(heure) -> int:
    """« 14:30 » ou « 14:30:00 » → 870. Illisible → -1."""
    try:
        h, m = str(heure or "").split(":")[:2]
        return int(h) * 60 + int(m)
    except (ValueError, TypeError):
        return -1


def duree(n) -> str:
    n = cint(n)
    if n < 60:
        return "%d min" % n
    return "%d h %02d" % (n // 60, n % 60) if n % 60 else "%d h" % (n // 60)


def libelle_jour(jour) -> str:
    j = getdate(jour)
    return "%s %s" % (JOURS[j.weekday()], j.strftime("%d/%m"))


def employes_coches(liste: list) -> list:
    """Les cases cochées par défaut dans la fenêtre d'optimisation : ni absent, ni hors app RDV, ni exclu, et un
    employé sans tâche seulement s'il est le remplaçant du jour. Départ : Magasin (le défaut de l'écran)."""
    return [{"employe": e["employe"], "depart": "magasin"} for e in liste or []
            if not e.get("absent") and not e.get("hors_rdv") and not e.get("exclu")
            and (not e.get("sans_tache") or e.get("remplacement"))]


def demi_journee(minute: int, apres_midi: int) -> str:
    return "après-midi" if minute >= apres_midi else "matin"


def change_de_demi_journee(arret: dict, apres_midi: int = APRES_MIDI_DEFAUT) -> str:
    """« matin → après-midi » si l'heure proposée quitte la demi-journée de l'heure actuelle ; « » sinon."""
    if not arret.get("decale"):
        return ""
    avant, apres = minutes(arret.get("ancien_debut")), minutes(arret.get("debut"))
    if avant < 0 or apres < 0:
        return ""
    a, b = demi_journee(avant, apres_midi), demi_journee(apres, apres_midi)
    return "" if a == b else "%s → %s" % (a, b)


def remarques(arret: dict, apres_midi: int = APRES_MIDI_DEFAUT) -> list:
    """Ce qu'il faut savoir d'un arrêt proposé, en mots simples : liste de (texte, gravité) — gravité « rouge »,
    « orange », « bleu » ou « gris »."""
    out = []
    if arret.get("retard"):
        out.append(("arrivée %d min après l’heure prévue" % cint(arret["retard"]), "rouge"))
    if arret.get("hors_fenetre"):
        out.append(("hors de sa plage", "rouge"))
    bascule = change_de_demi_journee(arret, apres_midi)
    if bascule:
        out.append(("change de demi-journée : %s" % bascule, "orange"))
    if arret.get("deplace"):
        out.append(("venait de %s" % (arret.get("de_nom") or "un autre technicien"), "orange"))
    if arret.get("decale"):
        out.append(("était à %s" % (arret.get("ancien_debut") or "?"), "bleu"))
    if arret.get("non_place"):
        out.append(("pas de place : gardée à son heure", "gris"))
    elif arret.get("heure_fixe"):
        out.append(("heure fixe", "gris"))
    return out


def bilan(p: dict, apres_midi: int = APRES_MIDI_DEFAUT) -> dict:
    """Les chiffres du résumé, tirés de la proposition."""
    arrets = [a for e in p.get("employes") or [] for a in (e.get("apres") or {}).get("arrets") or []]
    total = p.get("total") or {}
    return {
        "avant_min": cint(total.get("avant_min")), "apres_min": cint(total.get("apres_min")),
        "avant_km": total.get("avant_km") or 0, "apres_km": total.get("apres_km") or 0,
        "heures": sum(1 for a in arrets if a.get("decale") and not a.get("deplace")),
        "techniciens": sum(1 for a in arrets if a.get("deplace")),
        "retards": sum(1 for a in arrets if a.get("retard") or a.get("hors_fenetre")),
        "bascules": sum(1 for a in arrets if change_de_demi_journee(a, apres_midi)),
        "applicable": bool(p.get("applicable", True)),
    }


def sujet(p: dict, jour, apres_midi: int = APRES_MIDI_DEFAUT) -> str:
    b = bilan(p, apres_midi)
    titre = "Tournées du %s" % libelle_jour(jour)
    if not b["applicable"]:
        return titre + " : proposition non applicable"
    if not b["heures"] and not b["techniciens"]:
        return titre + " : rien à changer"
    morceaux = []
    ecart = b["avant_min"] - b["apres_min"]
    if ecart > 0:
        morceaux.append("%s de route en moins" % duree(ecart))
    elif ecart < 0:
        morceaux.append("%s de route en plus" % duree(-ecart))
    if b["heures"]:
        morceaux.append("%d heure(s) à changer" % b["heures"])
    if b["techniciens"]:
        morceaux.append("%d changement(s) de technicien" % b["techniciens"])
    return titre + " : " + ", ".join(morceaux)


COULEURS = {"rouge": "#b91c1c", "orange": "#b45309", "bleu": "#1d4ed8", "gris": "#64748b"}


def _e(v) -> str:
    return escape_html(str(v if v is not None else ""))


def _ligne_arret(a: dict, apres_midi: int) -> str:
    notes = " · ".join('<span style="color:%s">%s</span>' % (COULEURS[g], _e(t)) for t, g in remarques(a, apres_midi))
    fond = "#fef3c7" if a.get("deplace") else "#eff6ff" if a.get("decale") else "transparent"
    nom = _e(a.get("client") or a.get("type") or a.get("tache"))
    type_ = (' <span style="color:#64748b">%s</span>' % _e(a.get("type"))) if a.get("client") else ""
    return ('<tr style="background:%s"><td style="padding:4px 8px 4px 0;white-space:nowrap;vertical-align:top">'
            '<b>%s</b></td><td style="padding:4px 0">%s%s%s</td></tr>') % (
                fond, _e(a.get("debut")), nom, type_, ('<br><span style="font-size:12px">%s</span>' % notes) if notes else "")


def _bloc_employe(e: dict, apres_midi: int) -> str:
    avant, apres = e.get("avant") or {}, e.get("apres") or {}
    arrets = apres.get("arrets") or []
    if not arrets:
        return ""
    visites = ""
    if e.get("visites_apres") is not None:
        visites = "%s visite(s)" % e.get("visites_apres")
        if e.get("visites") is not None and e.get("visites") != e.get("visites_apres"):
            visites = "%s → %s" % (e.get("visites"), visites)
        if e.get("plafond_interventions"):
            visites += " (plafond %s)" % e.get("plafond_interventions")
        visites += " · "
    route = "route %s → %s" % (duree(avant.get("minutes")), duree(apres.get("minutes")))
    return ('<h3 style="margin:18px 0 4px;font-size:15px">%s</h3>'
            '<div style="color:#64748b;font-size:12.5px;margin-bottom:4px">%s%s</div>'
            '<table style="border-collapse:collapse;font-size:13.5px;width:100%%">%s</table>') % (
                _e(e.get("nom") or e.get("employe")), _e(visites), _e(route),
                "".join(_ligne_arret(a, apres_midi) for a in arrets))


def corps(p: dict, jour, apres_midi: int = APRES_MIDI_DEFAUT, lien: str = "") -> str:
    """Le résumé en HTML simple, lisible au téléphone : le verdict d'abord, puis une liste par technicien."""
    b = bilan(p, apres_midi)
    html = ['<div style="font-family:Arial,sans-serif;max-width:640px;color:#0f172a">',
            '<h2 style="font-size:18px;margin:0 0 8px">Tournées du %s</h2>' % _e(libelle_jour(jour)),
            '<p style="background:#f1f5f9;border-radius:8px;padding:10px;font-size:13.5px;margin:0 0 10px">'
            '<b>Rien n’a été appliqué.</b> Voici ce que l’optimisation propose. Pour l’appliquer avant le SMS de 20 h : '
            'calendrier des tâches, bouton « Optimiser la journée »%s.</p>'
            % ((' (<a href="%s">ouvrir le calendrier</a>)' % _e(lien)) if lien else "")]
    if p.get("message"):
        html.append('<p style="font-size:14px">%s</p>' % _e(p["message"]))
    elif not b["heures"] and not b["techniciens"]:
        html.append('<p style="font-size:14px"><b>Rien à changer.</b> %s</p>' % _e(p.get("rien") or ""))
    else:
        html.append('<p style="font-size:14px;margin:0 0 6px"><b>Route : %s → %s</b> · %s → %s km<br>'
                    '%d heure(s) à changer · %d changement(s) de technicien</p>' % (
                        duree(b["avant_min"]), duree(b["apres_min"]), b["avant_km"], b["apres_km"],
                        b["heures"], b["techniciens"]))
    if not b["applicable"]:
        html.append('<p style="color:#b91c1c;font-size:13.5px"><b>Cette proposition ne peut pas être appliquée :</b> %s</p>'
                    % _e(" ; ".join(p.get("non_applicable") or [])))
    if b["bascules"]:
        html.append('<p style="color:#b45309;font-size:13.5px"><b>%d visite(s) changeraient de demi-journée</b> '
                    '(matin ↔ après-midi) : elles sont marquées ci-dessous.</p>' % b["bascules"])
    if b["retards"]:
        html.append('<p style="color:#b91c1c;font-size:13.5px"><b>%d arrivée(s) en retard</b> même après optimisation : '
                    'à régler à la main.</p>' % b["retards"])
    html.extend(_bloc_employe(e, apres_midi) for e in p.get("employes") or [])
    avert = [a for a in p.get("avertissements") or [] if a]
    if avert:
        html.append('<h3 style="margin:18px 0 4px;font-size:15px">À regarder</h3><ul style="font-size:12.5px;padding-left:18px;margin:0">')
        html.extend("<li>%s</li>" % _e(a) for a in avert[:MAX_AVERTISSEMENTS])
        if len(avert) > MAX_AVERTISSEMENTS:
            html.append("<li>… et %d autre(s)</li>" % (len(avert) - MAX_AVERTISSEMENTS))
        html.append("</ul>")
    html.append('<p style="color:#64748b;font-size:11.5px;margin-top:16px">Calcul du %s. Fond bleu : heure changée. '
                'Fond jaune : technicien changé.</p></div>' % _e(str(p.get("calcule_le") or "")[:16]))
    return "".join(html)


# ── Dans le site ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _apres_midi() -> int:
    """La limite matin / après-midi : la même que l'optimisation (tournee_optimisation.limites_demi_journees) — ce qui
    commence après la fin de travail du matin est l'après-midi, une visite posée dans la pause comprise."""
    try:
        from customization_app import tournee_optimisation as T
        limites = T.limites_demi_journees()
        return limites[0] if limites else APRES_MIDI_DEFAUT
    except Exception:
        return APRES_MIDI_DEFAUT


def destinataires() -> list:
    """Les adresses du réglage (une par ligne) ; vide = l'e-mail des alertes de Config Relances."""
    brut = frappe.db.get_single_value(CONFIG, "resume_soir_emails") or ""
    dest = [x.strip() for x in brut.replace(",", "\n").replace(";", "\n").splitlines() if "@" in x]
    if dest:
        return dest
    from customization_app import relances_config as RC
    return list(RC.emails_alertes() or [])


def preparer(jour) -> dict | None:
    """Sujet et corps du résumé pour `jour`, ou None si personne n'a de tournée ce jour-là. Lecture seule."""
    from customization_app import tournee_optimisation as T

    jour = getdate(jour)
    coches = employes_coches(T.employes_du_jour(str(jour)))
    if not coches:
        return None
    p = T.proposer(str(jour), employes=json.dumps(coches))
    if not p.get("employes") and not p.get("message"):
        return None
    apres_midi = _apres_midi()
    lien = get_url("/app/tache-de-travail/view/calendar/default")
    return {"jour": str(jour), "sujet": sujet(p, jour, apres_midi), "corps": corps(p, jour, apres_midi, lien),
            "bilan": bilan(p, apres_midi)}


def executer(jour=None, envoyer=True) -> dict:
    jour = getdate(jour) if jour else getdate(nowdate()) + timedelta(days=1)
    if not cint(frappe.db.get_single_value(CONFIG, "resume_soir")):
        return {"jour": str(jour), "envoye": False, "motif": "résumé du soir éteint dans le réglage"}
    if envoyer and frappe.are_emails_muted():
        # Sur une copie de travail, aucun e-mail ne part : inutile de calculer (et d'appeler le service de trajets).
        return {"jour": str(jour), "envoye": False, "motif": "e-mails coupés sur ce site"}
    dest = destinataires()
    if envoyer and not dest:
        return {"jour": str(jour), "envoye": False, "motif": "aucun destinataire"}
    r = preparer(jour)
    if not r:
        return {"jour": str(jour), "envoye": False, "motif": "aucune tournée ce jour-là"}
    if envoyer:
        frappe.sendmail(recipients=dest, subject=r["sujet"], message=r["corps"])
    return {"jour": str(jour), "envoye": bool(envoyer), "sujet": r["sujet"], "bilan": r["bilan"]}


def cron():
    """Planificateur, 19 h 15 : la proposition de demain par e-mail, rien d'appliqué. Un plantage est journalisé et
    signalé par e-mail (run_safely), jamais silencieux."""
    from customization_app.utils.run_safely import run_safely
    return run_safely("Cron - Résumé du soir de l'optimisation des tournées", lambda: executer(envoyer=True))


@frappe.whitelist()
def apercu(date=None):
    """Le résumé tel qu'il partirait, affiché dans le navigateur. Rien n'est envoyé ni appliqué."""
    frappe.only_for(("System Manager", "Responsable magasin"))
    jour = getdate(date) if date else getdate(nowdate()) + timedelta(days=1)
    r = preparer(jour)
    if not r:
        frappe.respond_as_web_page("Tournées du %s" % libelle_jour(jour),
                                   "Aucune tournée ce jour-là : aucun e-mail ne partirait.", indicator_color="blue")
        return
    frappe.respond_as_web_page(r["sujet"], r["corps"], indicator_color="blue", width=720)
