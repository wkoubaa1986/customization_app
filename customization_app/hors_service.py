"""Clients « Hors service » (06/12/2026) — ceux dont la fiche dit « Non » à l'entretien ne recevaient plus rien.

MESURE (copie de prod du 03/12/2026) : 123 clients « Hors service » dans nos zones (106 Grand Tunis, 17 Bizerte /
Nabeul). Leur dernière réponse à l'appel : 46 réponses libres (dont 13 vrais refus : « pas besoin d'entretien »,
« n'a plus l'osmoseur »…), 41 « Fait lui-même », 26 « Ne répond pas », 6 « Il va passer au magasin », 2 sans appareil,
2 jamais appelés. 103 n'ont jamais payé d'entretien ; 111 ont une machine connue aux filtres dus. Écartés de toute
relance (fiche « Non »), ils ne recevaient ni rappel, ni 3e SMS, ni offre du site.

SES DÉCISIONS (06/12/2026) : « les vrais refus : envoie un bon de remise filtres » — après ma proposition : les « Fait
lui-même » reçoivent le code du site sur leurs filtres ; les injoignables et les réponses jamais triées un seul SMS
« Remise en service », puis plus rien.

LA RÈGLE, pour un client au badge Entretien « Hors service » (badges_client) :
  - il n'a PLUS d'appareil (réponse « pas de système installé », refus qualifié « n'a plus l'osmoseur », « n'habite
    plus là », « pas d'appareil »…) → rien ;
  - « Fait lui-même », ou vrai refus (fiche « Perdu », réponse qualifiée « perdu ») → le CODE DU SITE (offre_site :
    10 % sur une commande, 30 jours, une fois), au plus une fois tous les `hors_redite_mois` mois ;
  - les autres (ne répond pas, réponse jamais triée, jamais appelé, « il va passer ») → UN SMS « Remise en service »
    (relance_bon : main d'œuvre offerte si entretien complet), une seule fois ; hors de nos gouvernorats, hors secteur
    ou main d'œuvre au-dessus du plafond d'un bon : le code du site à la place.
Jamais : refus des SMS, sans mobile, pro, client du partenaire, client qui doit de l'argent, bon déjà en cours.

Réglages (« Config Bons Reduction », section « Clients Hors service ») : `hors_actif`, `hors_filtres`, `hors_remise`,
`hors_max_par_jour`, `hors_redite_mois`. Les codes attendent le jour de l'offre du site (`offre_site_date_debut`), la
remise en service le jour général (`date_debut`). Passage : chaque matin (relance_bon.run_cron). Dev : SMS simulés.

`classer` et `sans_appareil` sont PURES.
"""
from __future__ import annotations

import unicodedata

from customization_app.Maintenance import contacts
import frappe
from frappe.utils import add_days, add_months, cint, flt, formatdate, getdate, now_datetime, nowdate

from customization_app import bons_reduction as B
from customization_app import relance_bon as RB
from customization_app import relances_config as RC

FILTRES, REMISE, RIEN = "filtres", "remise", "rien"
ORIGINE = "Hors service"                    # champ « Liste d'appel » du bon : d'où il vient
PAS_DE_SYSTEME = "Il n'y a pas de système de traitement installé"   # = liste_appels.PAS_DE_SYSTEME
FAIT_LUI_MEME = "Fait lui-même"                                     # = liste_appels.FAIT_LUI_MEME
# Un refus qui dit que l'appareil n'est plus là : lui envoyer des filtres n'a pas de sens.
MOTS_SANS_APPAREIL = ("n'a plus", "n'a pas d'", "pas d'appareil", "pas d'osmoseur", "pas d'adoucisseur", "pas de systeme",
                      "n'habite", "demenag", "vendu", "decede", "plus l'osmoseur", "plus d'osmoseur")
MOTIFS = ("sans_appareil", "refus_sms", "sans_mobile", "exclu", "bon_en_cours", "deja_recu", "eteint", "paiement")


def log(msg):
    RC.journal("maintenance_sms").info(msg)


# ── Fonctions pures ──────────────────────────────────────────────────────────

def _plat(texte) -> str:
    t = unicodedata.normalize("NFKD", str(texte or "").lower().replace("’", "'"))
    return "".join(c for c in t if not unicodedata.combining(c))


def sans_appareil(reponse: str | None, refus: str | None) -> bool:
    """Le client n'a plus d'appareil chez lui : la réponse « pas de système installé », ou un refus qui le dit. PURE.
    `refus` : le texte du refus qualifié (« perdu : n'a plus l'osmoseur »)."""
    if (reponse or "") == PAS_DE_SYSTEME:
        return True
    t = _plat(refus)
    return any(m in t for m in MOTS_SANS_APPAREIL)


def classer(statut: str | None, reponse: str | None, refus: str | None, a_domicile: bool) -> str:
    """Ce qu'on envoie à un client « Hors service » : RIEN (plus d'appareil), FILTRES (code du site) ou REMISE (un SMS
    « Remise en service »). PURE.
    `statut` : statut de relance de la fiche ; `reponse` : sa dernière réponse à l'appel ; `refus` : le texte de son
    refus qualifié, s'il y en a un ; `a_domicile` : on peut lui envoyer un technicien avec un bon (zone, secteur,
    main d'œuvre sous le plafond)."""
    if sans_appareil(reponse, refus):
        return RIEN
    if (reponse or "") == FAIT_LUI_MEME or (statut or "") == "Perdu" or _plat(refus).startswith("perdu"):
        return FILTRES                               # il ne veut pas de technicien : ses filtres, pas un rendez-vous
    return REMISE if a_domicile else FILTRES


# ── Lecture ──────────────────────────────────────────────────────────────────

def _reponses(clients: list) -> dict:
    """{client: {reponse (la dernière notée), refus (le dernier refus qualifié)}}."""
    out = {}
    if not clients:
        return out
    qualifie = frappe.db.has_column("Appelle Client", "qualification_ia")
    for r in frappe.db.sql(
            """SELECT a.client, a.resume_appel, %s AS qualification FROM `tabAppelle Client` a
               JOIN `tabListe Appelle Entretien` l ON l.name = a.parent
               WHERE l.docstatus < 2 AND a.`a_été_appelé` = 1 AND a.client IN %%s
               ORDER BY l.date ASC, l.creation ASC""" % ("a.qualification_ia" if qualifie else "''"),
            (tuple(clients),), as_dict=True):
        o = out.setdefault(r.client, {"reponse": "", "refus": ""})
        o["reponse"] = r.resume_appel or ""
        if _plat(r.qualification).startswith("perdu"):
            o["refus"] = r.qualification
    return out


def _appareils(clients: list, fams) -> dict:
    """{client: (texte de l'appareil pour le SMS, la main d'œuvre d'un entretien tient sous le plafond d'un bon)}."""
    from customization_app.Maintenance.relance_maintenance_sms import _famille_article, texte_appareil

    out, cache, par_client = {}, {}, {}
    if clients:
        for client, code in frappe.db.sql(
                """SELECT ms.customer, i.item_code FROM `tabMaintenance Schedule Item` i
                   JOIN `tabMaintenance Schedule` ms ON ms.name = i.parent
                   WHERE ms.docstatus = 1 AND ms.customer IN %s""", (tuple(clients),)):
            par_client.setdefault(client, []).append(code)
    plafond = flt(B.reglages().get("montant_max"))
    for client, codes in par_client.items():
        familles = [f for f in (_famille_article(c, cache, fams) for c in codes) if f]
        _fam, cout = RC.cout_entretien(familles, fams)
        out[client] = (texte_appareil(familles, fams), cout is not None and flt(cout) <= plafond + B.TOL and len(set(familles)) == 1)
    return out


def candidats(today=None, cfg: dict | None = None) -> tuple[list, dict]:
    """(les clients « Hors service » à servir aujourd'hui, dans la limite du jour ; le compte des écartés).
    Chaque candidat : {client, nom, numero, envoi (FILTRES | REMISE), reponse, appareil, secteurs}."""
    from customization_app import badges_client as BC
    from customization_app import bon_fidelite as BF
    from customization_app import fiabilite_paiement as FP
    from customization_app.Maintenance.relance_maintenance_sms import traiter_numero_tel

    today = getdate(today or nowdate())
    cfg = cfg or B.reglages()
    ecartes = {m: 0 for m in MOTIFS}
    if not frappe.get_meta("Customer").has_field("custom_badge_entretien"):
        return [], ecartes
    clients = frappe.get_all("Customer", filters={"custom_badge_entretien": BC.HORS, "disabled": 0},
                             fields=["name", "custom_statut_relance"], limit_page_length=0)
    if not clients:
        return [], ecartes
    statuts = {c.name: c.custom_statut_relance or "" for c in clients}
    noms = list(statuts)
    rc = RC.config()
    fiches = RB._fiches(noms)
    reponses = _reponses(noms)
    appareils = _appareils(noms, rc.get("familles") or RC.familles())
    refus_sms = RC.clients_refus_sms()
    zone = BF.zone(cfg)
    en_cours = set(frappe.get_all(B.DOCTYPE, filters={"client": ["in", noms], "statut": B.EMIS, "valable_jusquau": [">=", today]},
                                  pluck="client"))
    depuis = add_months(today, -(cint(cfg.get("hors_redite_mois")) or 12))
    deja = set(frappe.get_all(B.DOCTYPE, filters={"client": ["in", noms], "liste_appel": ORIGINE, "statut": ["!=", B.ANNULE],
                                                  "creation": [">=", depuis]}, pluck="client"))
    deja_remis = RB._deja_remis_en_service()         # la remise en service : une seule fois, quelle que soit sa source
    avec_filtres, avec_remise = cint(cfg.get("hors_filtres")), cint(cfg.get("hors_remise"))

    retenus = []
    for client in sorted(noms):
        f, r = fiches.get(client), reponses.get(client) or {}
        appareil, sous_plafond = appareils.get(client) or ("votre appareil", False)
        a_domicile = bool(f and RB.dans_nos_secteurs(f.secteurs) and not RB.hors_de_la_zone(f.gouvernorats, zone)
                          and sous_plafond and client not in deja_remis)
        envoi = classer(statuts[client], r.get("reponse"), r.get("refus"), a_domicile)
        numeros = (traiter_numero_tel(f.telephones or "") or traiter_numero_tel(f.mobile_no or "")) if f else []
        if envoi == RIEN:
            motif = "sans_appareil"
        elif client in refus_sms:
            motif = "refus_sms"
        elif not numeros:
            motif = "sans_mobile"
        elif B._client_exclu(client, cfg):
            motif = "exclu"
        elif client in en_cours:
            motif = "bon_en_cours"
        elif client in deja:
            motif = "deja_recu"
        elif not (avec_filtres if envoi == FILTRES else avec_remise):
            motif = "eteint"
        else:
            motif = None
        if motif:
            ecartes[motif] += 1
            continue
        retenus.append({"client": client, "nom": f.customer_name or client, "numero": numeros[0], "envoi": envoi,
                        "reponse": r.get("refus") or r.get("reponse") or "jamais appelé", "appareil": appareil,
                        "secteurs": f.secteurs or ""})

    limite = max(cint(cfg.get("hors_max_par_jour")), 0)
    choisis, en_attente = [], 0
    for c in retenus:
        if len(choisis) >= limite:
            en_attente += 1
            continue
        if FP.etat(c["client"], cfg)["niveau"] != FP.OK:      # le contrôle de paiement, plus coûteux : jusqu'à la limite
            ecartes["paiement"] += 1
            continue
        choisis.append(c)
    return choisis, dict(ecartes, en_attente=en_attente, total=len(retenus),
                         filtres=sum(1 for c in retenus if c["envoi"] == FILTRES),
                         remise=sum(1 for c in retenus if c["envoi"] == REMISE))


# ── Envoi ────────────────────────────────────────────────────────────────────

def _ouverts(cfg: dict, today) -> dict:
    """{FILTRES: phrase d'attente ou None, REMISE: idem} — chaque envoi a son jour de départ."""
    from customization_app import offre_site as OS

    return {FILTRES: OS.pas_commencee(cfg, today), REMISE: B.pas_commence(cfg, today)}


def _envoyer_remises(choisis: list, cfg: dict, today, origine: str = ORIGINE,
                     titre: str = "client « Hors service », remise en service") -> dict:
    """Un SMS « Remise en service » (et l'e-mail) avec son bon, à chacun. → {bons, emails, echecs, faits: [{client, bon,
    sms}]}. `origine` / `titre` : le SMS de réveil des « À requalifier » passe par ici aussi (Maintenance/sms_reveil),
    avec sa propre origine ; chaque client peut porter sa `note` de bon."""
    from customization_app import bons_email, modeles_sms
    from customization_app.Maintenance.relance_maintenance_sms import (
        _format_phones_for_message, get_relance_config, lien_rdv_pour_client)
    from customization_app.customize_erpnext.doctype.compagne_sms.compagne_sms import envoyer_sms_verifie
    from customization_app import offre_site as OS

    T = modeles_sms.textes()
    _boutique, phones = get_relance_config()
    telephones = _format_phones_for_message(phones or [])
    simule = OS.simulation()
    o = RB.offre(cfg)
    resume = {"bons": 0, "emails": 0, "echecs": 0, "faits": []}
    for c in choisis:
        frappe.db.savepoint("hors_service")
        try:
            if not contacts.reserver(c["client"], today):
                continue
            doc = frappe.new_doc(B.DOCTYPE)
            doc.update({"client": c["client"], "motif": B.MOTIF_RETOUR, "type_reduction": o["type"], "montant": o["montant"],
                        "valable_jusquau": add_days(today, cint(cfg.get("validite_appel_jours")) or 30), "liste_appel": origine,
                        "note": c.get("note") or "Remise en service offerte à un client « Hors service » (%s)." % c["reponse"]})
            if B.champ_complet():
                doc.set(B.CHAMP_COMPLET, 1 if o["complet"] else 0)
            doc.insert(ignore_permissions=True)
            lien = lien_rdv_pour_client(c["client"], c["secteurs"])
            texte = RB.texte_sms(T, RB.AVEC, doc.type_reduction, c["nom"], c["appareil"], flt(doc.montant), doc.valable_jusquau,
                                 doc.name, lien, telephones, complet=o["complet"])
            if simule:
                etat = "simulé (dev) vers %s" % c["numero"]
            else:
                envoyer_sms_verifie(c["numero"], texte, tentatives=2)
                etat = "envoyé au %s" % c["numero"]
            reduction = B.texte_reduction(doc.type_reduction, doc.montant, complet=o["complet"])
            sujet, page = bons_email.contenu_relance(c["nom"], c["appareil"], reduction, doc.valable_jusquau, doc.name, lien,
                                                     telephones, T["signature"])
            courriel = bons_email.envoyer(c["client"], sujet, page)
            frappe.db.set_value(B.DOCTYPE, doc.name, {"sms_texte": texte, "sms_envoye_le": now_datetime()})
            bons_email.noter_sur_le_bon(doc.name, courriel)
            B._trace_client(c["client"], "🎁 Bon %s offert (%s) : %s, valable jusqu'au %s. "
                                         "SMS : %s. E-mail : %s." % (doc.name, titre, reduction,
                                                                     formatdate(doc.valable_jusquau, "dd/MM/yyyy"),
                                                                     etat, courriel["etat"]))
            frappe.db.commit()                       # un SMS parti ne doit jamais perdre son bon
            resume["bons"] += 1
            resume["faits"].append({"client": c["client"], "bon": doc.name, "sms": texte})
            resume["emails"] += 1 if bons_email.parti(courriel) else 0
        except Exception:
            resume["echecs"] += 1
            frappe.db.rollback(save_point="hors_service")
            frappe.log_error(title="Remise en service (%s) — %s" % (origine, c["client"]), message=frappe.get_traceback())
    return resume


def envoyer(dry_run: bool = False, today=None) -> dict:
    """Le passage du jour. `dry_run` : rien n'est écrit, créé ni envoyé ; on rend les SMS tels qu'ils partiraient."""
    from customization_app import bons_email, modeles_sms
    from customization_app import offre_site as OS
    from customization_app.Maintenance.relance_maintenance_sms import (
        _format_phones_for_message, get_relance_config, lien_rdv_pour_client)

    today = getdate(today or nowdate())
    cfg = B.reglages()
    choisis, ecartes = candidats(today, cfg)
    choisis = contacts.disponibles(choisis, today)
    attente = _ouverts(cfg, today)
    T = modeles_sms.textes()
    boutique, phones = get_relance_config()
    telephones = _format_phones_for_message(phones or [])
    resume = {"candidats": len(choisis), "codes": 0, "bons": 0, "emails": 0, "echecs": 0, "ecartes": ecartes, "attente": attente}
    if dry_run:
        o = RB.offre(cfg)
        pourcent = flt(cfg.get("offre_site_pourcent")) or 10
        fin_code = add_days(today, cint(cfg.get("offre_site_validite_jours")) or 30)
        fin_bon = add_days(today, cint(cfg.get("validite_appel_jours")) or 30)
        apercu = []
        for c in choisis:
            if c["envoi"] == FILTRES:
                sms = OS.texte_sms(T, c["nom"], pourcent, "AWXXXXX", fin_code, boutique)
            else:
                sms = RB.texte_sms(T, RB.AVEC, o["type"], c["nom"], c["appareil"], o["montant"], fin_bon, "AWXXXXX",
                                   lien_rdv_pour_client(c["client"], c["secteurs"]), telephones, complet=o["complet"])
            apercu.append(dict(c, sms=sms))
        return dict(resume, apercu=apercu)
    codes = [c for c in choisis if c["envoi"] == FILTRES and not attente[FILTRES]]
    remises = [c for c in choisis if c["envoi"] == REMISE and not attente[REMISE]]
    if codes:
        r = OS._envoyer_les_codes(
            codes, cfg, today, relance=True, titre="Client « Hors service » : code filtres",
            texte=lambda nom, p, code, fin: OS.texte_sms(T, nom, p, code, fin, boutique),
            contenu_email=lambda nom, reduction, fin, code: bons_email.contenu_offre_site(nom, reduction, fin, code, boutique,
                                                                                        signature=T["signature"]),
            bon={"origine": ORIGINE, "note": "Code du site offert à un client « Hors service » : il change ses filtres "
                                             "lui-même, ou ne veut pas de technicien."})
        resume.update(codes=r["codes"], emails=r["emails"], echecs=r["echecs"])
    if remises:
        r = _envoyer_remises(remises, cfg, today)
        resume.update(bons=r["bons"], emails=resume["emails"] + r["emails"], echecs=resume["echecs"] + r["echecs"])
    log("[Hors service] passage — %d codes filtres, %d remises en service, %d échecs, %d en attente de la limite du jour, "
        "écartés : %s" % (resume["codes"], resume["bons"], resume["echecs"], ecartes.get("en_attente", 0),
                          {k: v for k, v in ecartes.items() if v and k in MOTIFS}))
    return resume


def passage_du_matin():
    cfg = B.reglages()
    if not cint(cfg.get("hors_actif")):
        return {"actif": False}
    attente = _ouverts(cfg, nowdate())
    if all(attente.values()):                        # ni les codes ni la remise en service n'ont commencé
        return {"actif": True, "attente": attente}
    return envoyer()


@frappe.whitelist()
def apercu():
    """Qui serait servi au prochain passage, et le SMS — sans rien écrire (page « Bilan des bons »)."""
    frappe.only_for(("System Manager", "Relances"))
    cfg = B.reglages()
    r = envoyer(dry_run=True)
    return {"actif": bool(cint(cfg.get("hors_actif"))), "attente": r["attente"], "candidats": r["candidats"],
            "ecartes": r["ecartes"], "max_par_jour": cint(cfg.get("hors_max_par_jour")),
            "exemples": [{"nom": a["nom"], "envoi": a["envoi"], "reponse": a["reponse"], "sms": a["sms"]} for a in r["apercu"][:8]]}
