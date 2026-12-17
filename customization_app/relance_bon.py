"""3e SMS de relance d'entretien, avec ou sans bon (04/12/2026) — l'étape automatique de la fidélisation.

LA CHAÎNE : SMS 1 à l'échéance, SMS 2 sept jours après, liste d'appel deux jours plus tard (relance_maintenance_sms,
creation_liste_appelle). Mesuré sur la base du 03/12/2026 : 200 à 320 clients par mois n'ont toujours ni fait
l'entretien ni pris rendez-vous 14 jours après le SMS 2, et sans rien de plus 17 % des déjà clients viennent dans les
30 jours suivants, 3,7 % de ceux qui n'ont jamais payé d'entretien.

CE MODULE envoie alors UN dernier rappel (cron du matin, lundi–samedi), et tire au sort qui y trouve un bon.
Depuis le 06/12/2026 (« ramener les clients qui ne font pas d'entretien, ça fait gagner la vente des pièces ») le bon
est une REMISE EN SERVICE, réservée à ceux qui ne font pas d'entretien :
  - « Premier entretien » (jamais payé d'entretien) et « Retour » (dernier entretien payé depuis plus de `retour_mois`
    mois, 12 par défaut) : la main d'œuvre offerte (ou `retour_montant` DT : réglage `retour_type`), une seule fois
    par client (`retour_une_fois`), et seulement si tous les filtres dus sont changés (`complet_retour`,
    entretien_complet) — la réduction se paie par les filtres vendus ;
  - « Déjà client » (entretien payé depuis moins de 12 mois, simplement en retard) : le rappel SANS bon, toujours —
    un bon ne récompense pas un retard (avant : 15 DT) ;
  - groupe « Sans bon » : le même rappel, sans bon — l'essai mesure le bon, pas l'effet d'un SMS de plus.
Chaque rappel laisse une ligne « Relance Bon Entretien » (client, groupe, segment, bon) : la mémoire du tirage et la
source de la page « Bilan des bons » (bons_bilan).

QUI N'EN REÇOIT PAS : pros, « Non », « À requalifier » / « Perdu », géré par le partenaire, relance reportée, refus des
SMS, rendez-vous récent ou à venir, client qui a répondu « Fait lui-même » à l'appel depuis le SMS 2, hors secteur,
hors de nos secteurs d'activité (réglage « Gouvernorats des bons automatiques »), client « Fait lui-même », appareil dont la main d'œuvre dépasse le plafond d'un bon (adoucisseur,
osmoseur commercial ou industriel), entretien payé depuis le SMS 2, client qui doit de l'argent ou « à surveiller »
(fiabilite_paiement), bon déjà en cours, bon de relance ou 3e SMS reçu depuis un an, SMS 1 ou 2 parti le jour même.

Réglages : « Config Bons Reduction », section « 3e SMS de relance » (ÉTEINT par défaut). Dev : SMS simulés.
"""
from __future__ import annotations

import random

from customization_app.Maintenance import contacts
import frappe
from frappe.utils import add_days, cint, flt, formatdate, getdate, now_datetime, nowdate

from customization_app import bons_reduction as B
from customization_app import relances_config as RC
from customization_app.utils.run_safely import run_safely

DOCTYPE = "Relance Bon Entretien"
AVEC, SANS = "Avec bon", "Sans bon"
PREMIER, DEJA, RETOUR = "Premier entretien", "Déjà client", "Retour"
SEGMENTS = (PREMIER, RETOUR, DEJA)
SEGMENTS_AVEC_BON = (PREMIER, RETOUR)   # ceux qui ne font pas d'entretien : la remise en service
MOTIF_PREMIER = "Premier entretien"
MOTIF_RETOUR = B.MOTIF_RETOUR
HORS_SECTEUR = "Hors Secteur"
JOURS_SANS_REDITE = 365             # un 3e SMS (et un bon de relance) par client et par an, au plus
# Les motifs d'exclusion, dans l'ordre où ils sont attribués (un client écarté compte une fois).
MOTIFS = ("pro", "hors_relance", "refus_sms", "rendez_vous", "sms_du_jour", "hors_secteur", "hors_zone", "main_oeuvre_chere",
          "entretien_fait", "fait_lui_meme", "sans_mobile", "deja_rappele", "bon_en_cours", "bon_recent", "paiement")


def log(msg):
    RC.journal("maintenance_sms").info(msg)


# ── Fonctions pures ──────────────────────────────────────────────────────────

def fenetre(today, delai: int, age_max: int):
    """(du, au) : les dates de SMS 2 qui ouvrent droit au 3e SMS aujourd'hui."""
    today = getdate(today)
    return add_days(today, -max(int(age_max), int(delai))), add_days(today, -int(delai))


def visites_en_attente(lignes, today, du, au) -> list:
    """Par (échéancier, article), la visite ÉCHUE la plus récente — la seule que la relance regarde (choisir_relances) —
    si elle n'est pas faite et que son SMS 2 est parti dans la fenêtre. PURE.
    `lignes` : [{parent, customer, item_code, scheduled_date, actual_date, completion_status, custom_sms_2}]."""
    today, du, au = getdate(today), getdate(du), getdate(au)
    derniere = {}
    for l in lignes or []:
        if not l.get("scheduled_date") or getdate(l["scheduled_date"]) >= today:
            continue
        if l.get("actual_date") or l.get("completion_status") == "Fully Completed":
            continue
        cle = (l.get("parent"), l.get("item_code"))
        if cle not in derniere or getdate(l["scheduled_date"]) > getdate(derniere[cle]["scheduled_date"]):
            derniere[cle] = l
    return [l for l in derniere.values() if l.get("custom_sms_2") and du <= getdate(l["custom_sms_2"]) <= au]


def a_dit_fait_lui_meme(reponse: dict | None, sms2_le) -> bool:
    """Sa DERNIÈRE réponse à un appel, depuis le SMS 2, est « Fait lui-même » : pas de « dernier rappel » pour lui. PURE.
    `reponse` : {date, resume_appel} de sa dernière ligne appelée. Depuis le 26/11/2026 cette réponse solde la visite
    (liste_appels) et le client sort tout seul ; ceci couvre les appels d'avant, et une visite qui n'aurait pas pu
    être soldée — mesuré le 05/12/2026 : 34 des 165 clients du prochain passage."""
    from customization_app.liste_appels import FAIT_LUI_MEME

    if not reponse or not reponse.get("date") or not sms2_le:
        return False
    return (reponse.get("resume_appel") or "") == FAIT_LUI_MEME and getdate(reponse["date"]) >= getdate(sms2_le)


def dans_nos_secteurs(secteurs) -> bool:
    """Un seul vrai secteur suffit ; sans adresse, « Secteur 1 » comme la relance du matin. PURE."""
    noms = [s.strip() for s in (secteurs or "").split(",") if s and s.strip()]
    return not noms or any(s != HORS_SECTEUR for s in noms)


def hors_de_la_zone(gouvernorats, zone) -> bool:
    """Toutes les adresses connues du client sont hors des gouvernorats des bons automatiques (Grand Tunis) : pas de
    3e SMS du tout (sa décision du 05/12/2026 pour Bizerte et Nabeul : « rien du tout »). Sans gouvernorat connu, il
    reste dans le tirage, comme un client sans adresse reste « Secteur 1 ». PURE (hors normaliser_nom)."""
    from customization_app.bon_fidelite import dans_la_zone

    connus = [g.strip() for g in str(gouvernorats or "").split("|") if g and g.strip()]
    return bool(connus) and not dans_la_zone(connus, zone)


def tirer(clients: list, deja_avec: int, deja_sans: int, part_bon: float, hasard=random) -> dict:
    """{client: groupe}. Le tirage reste ÉQUILIBRÉ : chaque client va au groupe en retard sur sa part, le hasard ne
    tranche que les égalités (à 50 %, les clients se répartissent deux par deux). `part_bon` en % ; 100 = tous avec bon,
    0 = tous sans. PURE avec `hasard`."""
    p = min(max(flt(part_bon) / 100.0, 0.0), 1.0)
    avec, sans, out = int(deja_avec), int(deja_sans), {}
    for c in clients:
        manque = p * (avec + sans + 1) - avec            # combien de « avec bon » il manque pour tenir la part
        groupe = AVEC if manque >= 1 else SANS if manque <= 0 else (AVEC if hasard.random() < manque else SANS)
        out[c] = groupe
        if groupe == AVEC:
            avec += 1
        else:
            sans += 1
    return out


def segment_du_client(entretiens: list | None, today, retour_mois: int) -> str:
    """« Premier entretien » (aucun entretien payé), « Retour » (le dernier date de `retour_mois` mois ou plus) ou
    « Déjà client » (il en a payé un plus récemment : il est seulement en retard). PURE."""
    from frappe.utils import add_months

    jours = [getdate(j) for j in entretiens or [] if j]
    if not jours:
        return PREMIER
    return RETOUR if max(jours) <= getdate(add_months(getdate(today), -max(cint(retour_mois), 1))) else DEJA


def offre(cfg: dict) -> dict:
    """La remise en service telle que réglée : {type, montant, complet}. PURE."""
    fixe = (cfg.get("retour_type") or "") == B.MONTANT_FIXE
    return {"type": B.MONTANT_FIXE if fixe else B.MO_OFFERTE, "montant": flt(cfg.get("retour_montant")) if fixe else 0.0,
            "complet": bool(cint(cfg.get("complet_retour")))}


def reduction_sms(type_reduction: str, montant: float, complet: bool = False) -> str:
    """Le bon, tel que le SMS le dit (alphabet GSM). `complet` : il vaut pour un entretien complet (tous les filtres
    dus changés) — dit en trois mots, JAMAIS plus long que la formule sans condition : le rappel est au ras des 2 SMS
    (306 caractères), et la phrase longue le faisait passer à 3 (essai du 06/12/2026, 315 caractères). Le détail des
    filtres, c'est le technicien qui le donne, sur son écran."""
    if type_reduction == B.MO_OFFERTE:
        return "main-d'oeuvre gratuite si entretien complet" if complet else "la main-d'oeuvre de votre entretien gratuite"
    montant_dit = B.texte_reduction(B.MONTANT_FIXE, montant, sms=True)
    return "%s si entretien complet" % montant_dit if complet else "%s sur la main-d'oeuvre" % montant_dit


def texte_sms(T: dict, groupe: str, type_reduction: str, nom_client: str, appareil: str, montant: float, fin, code: str,
              lien_rdv: str, telephones: str, complet: bool = False) -> str:
    """Le 3e SMS. PURE. Avec lien de rendez-vous si le portail est ouvert à ce client, sinon nos numéros."""
    from customization_app.modeles_sms import rendre

    suite = rendre(T["relance_rdv_en_ligne"] if lien_rdv else T["relance_sans_lien"],
                   {"lien_rdv": lien_rdv, "telephones": telephones})
    valeurs = {"nom_client": " ".join(str(nom_client or "").split()), "appareil": appareil, "suite": suite,
               "signature": T["signature"]}
    if groupe == AVEC:
        valeurs.update(reduction=reduction_sms(type_reduction, montant, complet), date=formatdate(fin, "dd/MM/yyyy"), code=code)
        return rendre(T["relance_bon"], valeurs)
    return rendre(T["relance_rappel"], valeurs)


# ── Lecture ──────────────────────────────────────────────────────────────────

def _visites(du, au) -> list:
    """Toutes les visites des échéanciers validés qui ont une visite au SMS 2 dans la fenêtre."""
    return frappe.db.sql(
        """SELECT d.parent, ms.customer, d.item_code, d.scheduled_date, d.actual_date, d.completion_status,
                  d.custom_sms_1, d.custom_sms_2
           FROM `tabMaintenance Schedule Detail` d
           JOIN `tabMaintenance Schedule` ms ON ms.name = d.parent
           WHERE ms.status = 'Submitted' AND ms.customer IS NOT NULL
             AND d.parent IN (SELECT DISTINCT d2.parent FROM `tabMaintenance Schedule Detail` d2
                              WHERE d2.custom_sms_2 BETWEEN %s AND %s)""", (du, au), as_dict=True)


def _fiches(clients: list) -> dict:
    if not clients:
        return {}
    lignes = frappe.db.sql(
        """SELECT c.name, c.customer_name, c.customer_group, c.custom_liste_telephone AS telephones, c.mobile_no,
                  GROUP_CONCAT(DISTINCT a.custom_secteur SEPARATOR ', ') AS secteurs,
                  GROUP_CONCAT(DISTINCT COALESCE(NULLIF(a.custom_state_s, ''), a.state) SEPARATOR '|') AS gouvernorats
           FROM `tabCustomer` c
           LEFT JOIN `tabDynamic Link` dl ON dl.link_doctype = 'Customer' AND dl.link_name = c.name AND dl.parenttype = 'Address'
           LEFT JOIN `tabAddress` a ON a.name = dl.parent
           WHERE c.name IN %s AND c.disabled = 0 GROUP BY c.name""", (tuple(clients),), as_dict=True)
    return {l.name: l for l in lignes}


def _entretiens_payes(clients: list) -> dict:
    """{client: [dates des bons de livraison validés portant une main d'œuvre d'entretien]}."""
    out = {}
    if clients:
        for c, jour in frappe.db.sql(
                """SELECT dn.customer, dn.posting_date FROM `tabDelivery Note` dn
                   JOIN `tabDelivery Note Item` i ON i.parent = dn.name
                   WHERE dn.docstatus = 1 AND dn.is_return = 0 AND i.item_code LIKE %s AND dn.customer IN %s
                   GROUP BY dn.name""", (B.PREFIXE_MO + "%", tuple(clients))):
            out.setdefault(c, []).append(getdate(jour))
    return out


def _dernieres_reponses(clients: list) -> dict:
    """{client: {date, resume_appel}} — la dernière ligne APPELÉE de chaque client (liste en brouillon ou validée :
    une réponse notée suffit pour ne pas lui écrire)."""
    if not clients:
        return {}
    out = {}
    for r in frappe.db.sql(
            """SELECT a.client, l.date, a.resume_appel FROM `tabAppelle Client` a
               JOIN `tabListe Appelle Entretien` l ON l.name = a.parent
               WHERE l.docstatus < 2 AND a.`a_été_appelé` = 1 AND a.client IN %s
               ORDER BY l.date ASC, l.creation ASC""", (tuple(clients),), as_dict=True):
        out[r.client] = {"date": r.date, "resume_appel": r.resume_appel}
    return out


def _deja_rappeles(depuis) -> set:
    return set(frappe.get_all(DOCTYPE, filters={"envoye_le": [">=", depuis]}, pluck="client"))


def _bons_recents(depuis) -> tuple[set, set]:
    """(clients qui ont un bon « Émis » encore valable, clients à qui un bon de relance a été offert depuis `depuis`)."""
    en_cours = set(frappe.get_all(B.DOCTYPE, filters={"statut": B.EMIS, "valable_jusquau": [">=", nowdate()]}, pluck="client"))
    recents = set(frappe.get_all(B.DOCTYPE, filters={"motif": ["in", [B.MOTIF_RELANCE, MOTIF_PREMIER, "Client décroché"]],
                                                     "statut": ["!=", B.ANNULE], "creation": [">=", depuis]}, pluck="client"))
    return en_cours, recents


def _deja_remis_en_service() -> set:
    """Les clients qui ont déjà reçu la remise en service (ou l'ancien bon de premier entretien), quel que soit le jour."""
    return set(frappe.get_all(B.DOCTYPE, filters={"motif": ["in", [MOTIF_RETOUR, MOTIF_PREMIER]], "statut": ["!=", B.ANNULE]},
                              pluck="client"))


def _font_eux_memes() -> set:
    """Les clients au badge « Fait lui-même » (badges_client) : pas de rappel pour un technicien."""
    from customization_app import badges_client as BC

    if not cint(B.reglages().get("seul_actif")) or not frappe.get_meta("Customer").has_field("custom_badge_entretien"):
        return set()
    return set(frappe.get_all("Customer", filters={"custom_badge_entretien": BC.FAIT_SEUL}, pluck="name", limit_page_length=0))


def _compte_des_groupes(segment: str, depuis) -> tuple[int, int]:
    lignes = dict(frappe.db.sql("select groupe, count(*) from `tabRelance Bon Entretien` where segment = %s and envoye_le >= %s "
                                "group by groupe", (segment, depuis)))
    return cint(lignes.get(AVEC)), cint(lignes.get(SANS))


def candidats(today=None, cfg: dict | None = None) -> tuple[list, dict]:
    """(les clients à rappeler aujourd'hui, les 2e SMS les plus récents d'abord et dans la limite du jour ;
        le compte des écartés par motif). Chaque candidat : {client, nom, numero, segment, echeancier, sms2_le, appareil,
        secteurs}."""
    from customization_app.Maintenance.relance_maintenance_sms import texte_appareil, traiter_numero_tel
    from customization_app import fiabilite_paiement as FP

    today = getdate(today or nowdate())
    cfg = cfg or B.reglages()
    rc = RC.config()
    fams = rc.get("familles") or RC.familles()
    du, au = fenetre(today, cint(cfg["sms3_delai_jours"]) or 14, cint(cfg["sms3_age_max_jours"]) or 60)
    lignes = _visites(du, au)
    attente = visites_en_attente(lignes, today, du, au)
    ecartes = {m: 0 for m in MOTIFS}

    # Un client = sa visite au SMS 2 le plus récent ; ses articles en attente servent à nommer l'appareil et son coût.
    par_client = {}
    for v in attente:
        c = par_client.setdefault(v["customer"], {"client": v["customer"], "visite": v, "articles": []})
        c["articles"].append(v["item_code"])
        if getdate(v["custom_sms_2"]) > getdate(c["visite"]["custom_sms_2"]):
            c["visite"] = v
    sms_du_jour = {l["customer"] for l in lignes
                   if (l.get("custom_sms_1") and getdate(l["custom_sms_1"]) == today)
                   or (l.get("custom_sms_2") and getdate(l["custom_sms_2"]) == today)}

    fiches = _fiches(list(par_client))
    hors_relance = RC.clients_exclus_relance(rc)
    refus = RC.clients_refus_sms()
    rdv = RC.clients_avec_rdv(rc)
    payes = _entretiens_payes(list(par_client))
    reponses = _dernieres_reponses(list(par_client))
    depuis = add_days(today, -JOURS_SANS_REDITE)
    rappeles = _deja_rappeles(depuis)
    bon_en_cours, bon_recent = _bons_recents(depuis)
    groupes_exclus = set(cfg["groupes_exclus_liste"]) | set(rc["groupes_b2b_liste"])
    plafond = flt(cfg["montant_max"])
    seuls = _font_eux_memes()
    deja_remis = _deja_remis_en_service() if cint(cfg.get("retour_une_fois")) else set()
    retour_mois = cint(cfg.get("retour_mois")) or 12
    familles_articles = {}
    from customization_app import bon_fidelite

    zone_auto = bon_fidelite.zone(cfg)

    def famille_de(code):
        from customization_app.Maintenance.relance_maintenance_sms import _famille_article
        return _famille_article(code, familles_articles, fams)

    retenus = []
    for client, c in par_client.items():
        f = fiches.get(client)
        v = c["visite"]
        motif = None
        if not f or (f.customer_group or "") in groupes_exclus:
            motif = "pro"
        elif client in hors_relance:
            motif = "hors_relance"
        elif client in refus:
            motif = "refus_sms"
        elif client in rdv:
            motif = "rendez_vous"
        elif client in sms_du_jour:
            motif = "sms_du_jour"
        elif not dans_nos_secteurs(f.secteurs):
            motif = "hors_secteur"
        elif hors_de_la_zone(f.gouvernorats, zone_auto):
            motif = "hors_zone"
        if not motif:
            familles = [famille_de(a) for a in c["articles"]]
            _fam, cout = RC.cout_entretien([x for x in familles if x], fams)      # des codes de FAMILLE, pas d'article
            # Plusieurs appareils en attente : « main d'œuvre offerte » en couvrirait plusieurs, au-delà du plafond.
            if cout is None or flt(cout) > plafond + B.TOL or len(set(familles)) > 1:
                motif = "main_oeuvre_chere"
            elif any(j >= getdate(v["custom_sms_2"]) for j in payes.get(client, [])):
                motif = "entretien_fait"
            elif client in seuls or a_dit_fait_lui_meme(reponses.get(client), v["custom_sms_2"]):
                motif = "fait_lui_meme"
        if not motif:
            numeros = traiter_numero_tel(f.telephones or "") or traiter_numero_tel(f.mobile_no or "")
            if not numeros:
                motif = "sans_mobile"
            elif client in rappeles:
                motif = "deja_rappele"
            elif client in bon_en_cours:
                motif = "bon_en_cours"
            elif client in bon_recent:
                motif = "bon_recent"
        if motif:
            ecartes[motif] += 1
            continue
        segment = segment_du_client(payes.get(client), today, retour_mois)
        retenus.append({"client": client, "nom": f.customer_name or client, "numero": numeros[0], "secteurs": f.secteurs or "",
                        "segment": segment, "echeancier": v["parent"],
                        # la remise en service : ceux qui ne font pas d'entretien, une seule fois
                        "bon_possible": segment in SEGMENTS_AVEC_BON and client not in deja_remis,
                        "sms2_le": getdate(v["custom_sms_2"]), "appareil": texte_appareil(familles, fams)})

    # Les plus récents d'abord ; le contrôle de paiement (plus coûteux) seulement jusqu'à la limite du jour.
    retenus.sort(key=lambda r: (r["sms2_le"], r["client"]), reverse=True)
    limite = max(cint(cfg["sms3_max_par_jour"]), 0)
    choisis, en_attente = [], 0
    for r in retenus:
        if len(choisis) >= limite:
            en_attente += 1
            continue
        if FP.etat(r["client"], cfg)["niveau"] != FP.OK:      # le cron tourne en Administrator : il refuse lui-même
            ecartes["paiement"] += 1
            continue
        choisis.append(r)
    return choisis, dict(ecartes, en_attente=en_attente, fenetre="%s → %s" % (du, au))


# ── Envoi ────────────────────────────────────────────────────────────────────

def _creer_bon(c: dict, cfg: dict):
    jours = cint(cfg["validite_appel_jours"]) or 30
    o = offre(cfg)
    doc = frappe.new_doc(B.DOCTYPE)
    doc.update({"client": c["client"], "motif": MOTIF_PREMIER if c["segment"] == PREMIER else MOTIF_RETOUR,
                "type_reduction": o["type"], "montant": o["montant"],
                "valable_jusquau": add_days(nowdate(), jours), "liste_appel": "3e SMS automatique",
                "note": "Remise en service offerte par le 3e SMS de relance d'entretien (tirage au sort)."})
    if B.champ_complet():
        doc.set(B.CHAMP_COMPLET, 1 if o["complet"] else 0)
    doc.insert(ignore_permissions=True)
    return doc


def envoyer(dry_run: bool = False, today=None) -> dict:
    """Le passage du jour. `dry_run` : rien n'est écrit ni envoyé, on rend les SMS tels qu'ils partiraient (le tirage
    affiché n'est qu'un exemple : il sera refait au vrai passage)."""
    from customization_app import bons_email, modeles_sms
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie
    from customization_app.Maintenance.relance_maintenance_sms import (
        _format_phones_for_message, get_relance_config, lien_rdv_pour_client, simulation_envois)

    today = getdate(today or nowdate())
    cfg = B.reglages()
    choisis, ecartes = candidats(today, cfg)
    choisis = contacts.disponibles(choisis, today)
    T = modeles_sms.textes()
    _site, phones = get_relance_config()
    telephones = _format_phones_for_message(phones or [])
    simulation = simulation_envois()
    depuis = add_days(today, -JOURS_SANS_REDITE)
    resume = {"date": str(today), "candidats": len(choisis), "avec_bon": 0, "sans_bon": 0, "echecs": 0,
              "simules": bool(simulation), "ecartes": ecartes}
    apercu = []

    o = offre(cfg)
    groupes = {c["client"]: SANS for c in choisis}       # « Déjà client », ou remise en service déjà reçue : rappel seul
    for segment in SEGMENTS_AVEC_BON:
        avec, sans = _compte_des_groupes(segment, depuis)
        groupes.update(tirer([c["client"] for c in choisis if c["segment"] == segment and c.get("bon_possible")],
                             avec, sans, cfg["sms3_part_bon"]))

    for c in choisis:
        groupe = groupes[c["client"]]
        if not dry_run:
            frappe.db.savepoint("relance_bon")
        try:
            lien = lien_rdv_pour_client(c["client"], c["secteurs"])
            if dry_run:
                texte = texte_sms(T, groupe, o["type"], c["nom"], c["appareil"], o["montant"],
                                  add_days(nowdate(), cint(cfg["validite_appel_jours"]) or 30), "AWXXXXX", lien, telephones,
                                  complet=o["complet"])
                apercu.append(dict(c, groupe=groupe, sms=texte, sms2_le=str(c["sms2_le"])))
                continue
            if not contacts.reserver(c["client"], today):
                continue
            bon = _creer_bon(c, cfg) if groupe == AVEC else None
            texte = texte_sms(T, groupe, bon.type_reduction if bon else o["type"], c["nom"], c["appareil"],
                              flt(bon.montant) if bon else 0, bon.valable_jusquau if bon else None, bon.name if bon else "",
                              lien, telephones, complet=bool(bon and cint(bon.get(B.CHAMP_COMPLET))))
            if simulation:
                etat = "simulé (dev) vers %s" % c["numero"]
            else:
                envoyer_sms_verifie(c["numero"], texte, tentatives=2)
                etat = "envoyé au %s" % c["numero"]
            # L'e-mail double le SMS, pour les DEUX groupes (sinon l'essai mesurerait l'e-mail, pas le bon). Il ne lève jamais.
            sujet, page = bons_email.contenu_relance(
                c["nom"], c["appareil"],
                B.texte_reduction(bon.type_reduction, bon.montant, complet=bool(cint(bon.get(B.CHAMP_COMPLET)))) if bon else "",
                bon.valable_jusquau if bon else None, bon.name if bon else "", lien, telephones, T["signature"])
            courriel = bons_email.envoyer(c["client"], sujet, page)
            if bon:
                frappe.db.set_value(B.DOCTYPE, bon.name, {"sms_texte": texte, "sms_envoye_le": now_datetime()})
                bons_email.noter_sur_le_bon(bon.name, courriel)
                frappe.get_doc({"doctype": "Comment", "comment_type": "Info", "reference_doctype": "Customer",
                                "reference_name": c["client"],
                                "content": "🎁 Bon de réduction %s offert par le 3e SMS de relance d’entretien : %s, valable "
                                           "jusqu'au %s." % (bon.name, B.texte_reduction(bon.type_reduction, bon.montant,
                                                                                         complet=bool(cint(bon.get(B.CHAMP_COMPLET)))),
                                                             formatdate(bon.valable_jusquau, "dd/MM/yyyy"))}).insert(ignore_permissions=True)
            frappe.get_doc({"doctype": DOCTYPE, "client": c["client"], "envoye_le": today, "groupe": groupe,
                            "segment": c["segment"], "bon": bon.name if bon else None, "echeancier": c["echeancier"],
                            "sms2_le": c["sms2_le"], "sms_etat": etat, "sms_texte": texte,
                            "email_etat": courriel["etat"]}).insert(ignore_permissions=True)
            frappe.db.commit()                       # un SMS parti ne doit jamais perdre sa trace
            resume["avec_bon" if groupe == AVEC else "sans_bon"] += 1
        except Exception:
            # SMS non parti : ni bon ni ligne — le client sera repris au prochain passage.
            resume["echecs"] += 1
            if not dry_run:
                frappe.db.rollback(save_point="relance_bon")
            frappe.log_error(title="3e SMS de relance — %s" % c["client"], message=frappe.get_traceback())

    log("[3e SMS] %s — %d rappelés (%d avec bon, %d sans), %d échecs, %d en attente de la limite du jour, écartés : %s" % (
        "APERÇU" if dry_run else "passage", resume["avec_bon"] + resume["sans_bon"], resume["avec_bon"], resume["sans_bon"],
        resume["echecs"], ecartes.get("en_attente", 0), {k: v for k, v in ecartes.items() if v and k in MOTIFS}))
    return dict(resume, apercu=apercu) if dry_run else resume


def passage_du_matin():
    cfg = B.reglages()
    if not cint(cfg.get("sms3_actif")):
        return {"actif": False}
    attente = B.pas_commence(cfg, nowdate())         # pas avant le jour réglé : aucun rappel, ni avec ni sans bon
    if attente:
        return {"actif": True, "attente": attente}
    return envoyer()


def run_cron():
    # Le même passage du matin porte le bon de fidélité des clients « Fiable » (bon_fidelite) : chacun est isolé.
    from customization_app import bon_fidelite

    from customization_app import offre_site

    run_safely("Cron - bon de fidélité des clients fiables", bon_fidelite.passage_du_matin)
    run_safely("Cron - offre du site des clients hors secteur", offre_site.passage_du_matin)
    run_safely("Cron - campagne des clients qui n’ont jamais commandé", offre_site.passage_campagne)
    from customization_app import relances_pro

    run_safely("Cron - relances automatiques des clients pros", relances_pro.passage_du_matin)
    from customization_app import hors_service

    run_safely("Cron - clients « Hors service » : code filtres ou remise en service", hors_service.passage_du_matin)
    from customization_app import suite_filtres

    run_safely("Cron - code filtres après un rappel sans réponse", suite_filtres.passage_du_matin)
    from customization_app import avis_entretien

    run_safely("Cron - SMS d’avis après entretien", avis_entretien.passage_du_matin)
    return run_safely("Cron - 3e SMS de relance d’entretien", passage_du_matin)


@frappe.whitelist()
def apercu():
    """Qui recevrait le 3e SMS au prochain passage, et quel texte — sans rien écrire (page « Bilan des bons »)."""
    frappe.only_for(("System Manager", "Relances"))
    r = envoyer(dry_run=True)
    cfg = B.reglages()
    return {"actif": bool(cint(cfg.get("sms3_actif"))), "attente": B.pas_commence(cfg, nowdate()),
            "candidats": r["candidats"], "ecartes": r["ecartes"],
            "simules": r["simules"],
            "exemples": [{"nom": a["nom"], "segment": a["segment"], "groupe": a["groupe"], "sms2_le": a["sms2_le"],
                          "sms": a["sms"]} for a in r["apercu"]]}
