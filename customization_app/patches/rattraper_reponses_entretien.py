"""Reprendre les réponses non traitées jusqu’au 26/11/2026 inclus.

Le traitement a démarré en cours de journée le 26 novembre. Pour les appels
de ce jour, le témoin sur la fiche client ou un report magasin existant évite
de rejouer une réponse déjà traitée. Le 27 est le premier jour complet.

A : uniquement le dernier appel d’un client à requalifier. B : tous les « Fait
lui-même » d’un client au statut normal, dans l’ordre des appels. La case
« Non » interdit le report magasin, pas l’inscription d’un entretien déclaré.
Ne jamais réenregistrer une liste ni recopier ses anciennes préférences sur le client.
La transaction et le commit appartiennent au gestionnaire de patches.
"""
from collections import Counter, defaultdict
from datetime import date

import frappe
from frappe.utils import getdate

from customization_app import liste_appels as LA, relances_config as RC
from customization_app.entonnoir_relances import appels_des_versions

DEBUT_TRAITEMENT = date(2026, 11, 27)
TRACES = {
    "A": " Fait lui-même — rattrapage (dernier appel du client à requalifier).",
    "B": " Fait lui-même — rattrapage (client au statut normal).",
}
TRACE_NON = " La case « Intéressé par le service entretien » reste « Non »."


def dater_et_trier(lignes, versions):
    """Le jour où la ligne a été cochée, parfois des semaines après la création
    de la liste. Même source que l’entonnoir. La date de liste reste le dernier recours.
    """
    dates = {}
    for jour, noms in sorted(appels_des_versions(versions).items()):
        for nom in noms:
            dates.setdefault(nom, jour)
    for ligne in lignes:
        ligne.jour = getdate(ligne.custom_tentative_le or dates.get(ligne.name) or ligne.date)
    return sorted(lignes, key=lambda a: a.jour)


def _appels():
    # Lire aussi les appels récents et les autres réponses pour déterminer le dernier
    # appel. Une réponse plus récente en brouillon ne doit pas être contredite.
    lignes = frappe.db.sql("""
        select a.name, a.parent, a.client, a.resume_appel, a.custom_tentative_le,
               a.échéancier_dentretien, a.detail_articles, a.custom_appareils_relance, a.info,
               l.date, l.creation, l.docstatus, l.type_liste, c.disabled,
               c.custom_statut_relance as statut, c.custom_intéressé_par_le_service_entretien as interesse,
               c.custom_relance_reportee_au as report
        from `tabAppelle Client` a join `tabListe Appelle Entretien` l on l.name = a.parent
        join tabCustomer c on c.name = a.client
        where l.docstatus < 2 and a.a_été_appelé = 1 and l.date is not null
        order by l.creation, a.idx""", as_dict=True)
    versions = frappe.db.sql("""
        select creation, data from tabVersion where ref_doctype = 'Liste Appelle Entretien'""")
    return dater_et_trier(lignes, versions)


def appareils(ligne):
    """La ventilation explicite prime. Les anciennes listes regroupées inscrivaient
    les autres numéros après « Autres échéanciers » dans info (création du 03/10).
    Ne jamais rechercher le seul article sur tout le parc actuel du client.
    """
    if ligne.custom_appareils_relance:
        try:
            return set(LA.appareils_ligne(ligne))
        except (TypeError, ValueError):
            return set()
    noms = {ligne.échéancier_dentretien}
    for texte in (ligne.info or "").splitlines():
        if texte.startswith("Autres échéanciers : "):
            noms.update(n.strip() for n in texte.split(" : ", 1)[1].split(","))
    return {(ms, code) for code in LA.articles_appeles(ligne.detail_articles) for ms in noms if ms}


def _ouverts(ligne):
    paires = appareils(ligne)
    if not paires:
        return [], "appareils absents ou illisibles"
    # Un numéro supprimé peut avoir été réutilisé après l’appel. Un achat
    # intervenu depuis fixe déjà le calendrier de cet article.
    visites = defaultdict(list)
    for r in frappe.db.sql("""
            select d.parent, d.item_code, d.scheduled_date, d.actual_date, d.completion_status, d.custom_sales_order
            from `tabMaintenance Schedule Detail` d join `tabMaintenance Schedule` ms on ms.name = d.parent
            where ms.customer = %s and ms.docstatus = 1 and ms.creation <= %s and ms.name in %s""",
            (ligne.client, ligne.creation, tuple({ms for ms, _ in paires})), as_dict=True):
        if (r.parent, r.item_code) in paires:
            visites[r.parent, r.item_code].append(r)
    eligibles = []
    raison = "aucun appareil correspondant sur fiche soumise" if not visites else "aucune visite échue ouverte"
    for paire, rows in visites.items():
        if any(r.custom_sales_order and (not r.actual_date or getdate(r.actual_date) >= ligne.jour) for r in rows):
            raison = "achat déjà inscrit"
        elif LA.visite_a_solder(rows, ligne.jour):
            eligibles.append(paire)
    return sorted(eligibles), raison


def _magasin(ligne, jours):
    if ligne.report:
        return "report existant"
    if not LA._reporter_magasin(ligne.client, ligne.parent, ligne.jour, jours):
        return "report désactivé ou déjà traité"
    return None


def _fait_lui_meme(ligne, groupe, temoins, refus):
    # Avant octobre, une même liste pouvait porter deux lignes du client, chacune
    # avec son échéancier. Le témoin de la première ne doit pas masquer la seconde.
    cle = ligne.client, ligne.parent
    if cle not in temoins:
        temoins[cle] = LA._deja_traite(ligne.client, LA.TRACE_FAIT_LUI_MEME, ligne.parent)
    if temoins[cle]:
        return 0, "réponse déjà traitée"
    paires, raison = _ouverts(ligne)
    if not paires:
        return 0, raison
    # Garder le suffixe de A pour reconnaître ces clients après leur réactivation.
    trace = (TRACE_NON if refus else "") + TRACES[groupe]
    soldes = LA.inscrire_entretien_client(ligne.client, paires, ligne.parent, ligne.jour, rattrapage=trace)
    if not soldes:
        return 0, "aucune visite soldée"
    if groupe == "A":
        LA._appliquer_statut(ligne.client, LA.FAIT_LUI_MEME, True, ligne.parent, ligne.jour)
    return len(soldes), None


def _refus_entretien(ligne):
    return (ligne.interesse or "").strip().casefold() == "non"


def perimetre(a, dernier, reactives):
    if a.statut == "Perdu" or a.disabled:
        return None, "perdu ou désactivé"
    if a.statut == LA.A_REQUALIFIER or a.client in reactives:
        # Un même appel peut couvrir plusieurs lignes du client sur une ancienne liste.
        if (a.jour, a.parent, a.resume_appel) != (dernier.jour, dernier.parent, dernier.resume_appel):
            return None, "appel plus récent"
        if a.resume_appel == LA.MAGASIN and _refus_entretien(a):
            return None, "refus entretien"
        return "A", None
    if not a.statut and a.resume_appel == LA.FAIT_LUI_MEME:
        return "B", None
    return None, "hors périmètre"


def _compteurs(soldes):
    return {"clients": len({client for client, _ in soldes}), "lignes": len(soldes),
            "visites": sum(n for _, n in soldes)}


def execute():
    lignes = _appels()
    derniers = {a.client: a for a in lignes}
    # Au deuxième passage, les clients réactivés par A ont désormais le statut
    # normal. Leurs anciennes réponses ne doivent pas pour autant entrer dans B.
    reactives = set(frappe.db.sql_list("""
        select reference_name from tabComment where reference_doctype = 'Customer'
          and comment_type = 'Info' and content like %s""",
        (LA.TRACE_FAIT_LUI_MEME + "%" + TRACES["A"],)))
    reglages = LA.reglages()
    temoins = {}
    ecarts = Counter()
    soldes = {"A": [], "B": []}
    dont_non = {"A": [], "B": []}
    magasins = 0
    for a in lignes:
        if a.docstatus != 1 or a.jour >= DEBUT_TRAITEMENT or a.resume_appel not in (LA.FAIT_LUI_MEME, LA.MAGASIN):
            continue
        groupe, raison = perimetre(a, derniers[a.client], reactives)
        if raison:
            ecarts[raison] += 1
            continue
        if a.resume_appel == LA.MAGASIN:
            raison = _magasin(a, reglages["jours_rappel_magasin"])
            if raison:
                ecarts[raison] += 1
            else:
                magasins += 1
            continue
        if not reglages["fait_lui_meme_solde"]:
            ecarts["solde désactivé"] += 1
            continue
        refus = _refus_entretien(a)
        n, raison = _fait_lui_meme(a, groupe, temoins, refus)
        if raison:
            ecarts[raison] += 1
            continue
        soldes[groupe].append((a.client, n))
        if refus:
            dont_non[groupe].append((a.client, n))
    bilan = {g: _compteurs(soldes[g]) for g in soldes}
    bilan["dont_non"] = {g: _compteurs(dont_non[g]) for g in dont_non}
    bilan.update(reactives=bilan["A"]["clients"], magasins=magasins, ecarts=dict(ecarts))
    RC.journal("maintenance_scheduler").info("[RATTRAPAGE APPELS] %s", bilan)
    print("Rattrapage des réponses d’entretien", bilan)
    return bilan
