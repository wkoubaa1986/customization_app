"""Code filtres après un rappel resté sans réponse (06/12/2026) — la dernière étape du rythme des SMS.

SA DEMANDE : « propose-moi un rythme SMS » → ma proposition, son « oui » aux trois points :
  1. à chaque échéance : SMS 1 (J), SMS 2 (J + 7), appel (J + 9), 3e SMS « remise en service » (J + 21), puis — NOUVEAU —
     le CODE FILTRES de 10 % à J + 51, une fois par an ; plus aucun SMS ensuite jusqu'à l'échéance suivante ;
  2. clients « À requalifier » : le SMS de réveil porte la remise en service (Maintenance/sms_reveil), et sans réponse
     le même code filtres part 30 jours après — 2 SMS par an ;
  3. pas d'envoi de masse au démarrage : une limite par jour, chacun reçoit son offre à sa prochaine échéance.
Et sa décision du même soir : « n'arrête pas de les appeler » — ce code ne retire personne des listes d'appel.

LA RÈGLE : un client a reçu un RAPPEL — le 3e SMS (ligne « Relance Bon Entretien ») ou le SMS de réveil
(`Customer.custom_sms_reveil_le`) — il y a `suite_delai_jours` jours (30) au moins et `suite_age_max_jours` (60) au
plus, et depuis il n'a ni commandé, ni été livré, ni pris rendez-vous : il reçoit le code du site (offre_site : 10 % sur
une commande, valable 30 jours, une utilisation), par SMS et par e-mail.

QUI N'EN REÇOIT PAS : client revenu (commande, livraison, entretien) ou qui a un rendez-vous, « Perdu », « Non » à
l'entretien (ceux-là relèvent de hors_service), refus des SMS, sans mobile, pro, client du partenaire ou dans le
gouvernorat d'un partenaire, client qui doit de l'argent ou « à surveiller », bon déjà en cours, code filtres déjà reçu
depuis `suite_redite_mois` mois (12 ; les codes de l'offre du site et de « Hors service » comptent, pas la campagne),
et le client qui a reçu ou va recevoir un SMS 1 / SMS 2 à moins de 7 jours (jamais deux SMS en moins d'une semaine :
il attend, la fenêtre le reprend).

Rien ne part avant le jour de départ de l'offre du site (`offre_site_date_debut`). Réglages : « Config Bons
Reduction », section « Code filtres après un rappel ». Pourcentage et validité : ceux de l'offre du site. Passage :
chaque matin (relance_bon.run_cron). Dev : ni SMS, ni e-mail, ni appel au site.

`fenetre`, `dernier_rappel` et `decision` sont PURES.
"""
from __future__ import annotations

from customization_app.Maintenance import contacts
import frappe
from frappe.utils import add_days, add_months, cint, flt, getdate, nowdate

from customization_app import bons_reduction as B
from customization_app import relance_bon as RB
from customization_app import relances_config as RC

ORIGINE = "Code filtres après rappel"       # champ « Liste d'appel » du bon : d'où il vient
SMS3, REVEIL = "3e SMS", "SMS de réveil"    # le rappel resté sans réponse
ECART_SMS_JOURS = 7                         # jamais deux SMS au même client en moins d'une semaine
MOTIFS = ("revenu", "rendez_vous", "perdu", "refus_sms", "sans_mobile", "exclu", "zone_partenaire", "sms_recent",
          "bon_en_cours", "deja_recu", "paiement")


def log(msg):
    RC.journal("maintenance_sms").info(msg)


# ── Fonctions pures ──────────────────────────────────────────────────────────

def fenetre(today, delai: int, age_max: int):
    """(du, au) : les jours de rappel qui ouvrent droit au code aujourd'hui. PURE."""
    today, delai = getdate(today), max(cint(delai), 1)
    return add_days(today, -max(cint(age_max), delai)), add_days(today, -delai)


def dernier_rappel(sms3: list, reveils: list) -> dict:
    """{client: {le, source}} — le rappel le plus récent de chacun. PURE.
    `sms3` / `reveils` : [(client, jour)]."""
    out = {}
    for source, lignes in ((SMS3, sms3), (REVEIL, reveils)):
        for client, jour in lignes or []:
            if not client or not jour:
                continue
            jour = getdate(jour)
            if client not in out or jour > out[client]["le"]:
                out[client] = {"le": jour, "source": source}
    return out


def decision(rappel_le, revenu_le=None, rendez_vous=False, perdu=False, refus_sms=False, numero=None, exclu=False,
             zone_partenaire=False, sms_recent=False, bon_en_cours=False, deja_recu=False) -> str | None:
    """Pourquoi ce client ne reçoit PAS le code (un des MOTIFS) — None : il le reçoit. PURE.
    `revenu_le` : sa dernière commande ou livraison ; elle ne compte que depuis le rappel."""
    if revenu_le and getdate(revenu_le) >= getdate(rappel_le):
        return "revenu"
    if rendez_vous:
        return "rendez_vous"
    if perdu:
        return "perdu"
    if refus_sms:
        return "refus_sms"
    if not numero:
        return "sans_mobile"
    if exclu:
        return "exclu"
    if zone_partenaire:
        return "zone_partenaire"
    if sms_recent:
        return "sms_recent"
    if bon_en_cours:
        return "bon_en_cours"
    if deja_recu:
        return "deja_recu"
    return None


# ── Lecture ──────────────────────────────────────────────────────────────────

def _rappels(du, au) -> dict:
    sms3 = frappe.get_all(RB.DOCTYPE, filters={"envoye_le": ["between", [du, au]]}, fields=["client", "envoye_le"],
                          as_list=True, limit_page_length=0)
    reveils = []
    if frappe.db.has_column("Customer", "custom_sms_reveil_le"):
        reveils = frappe.get_all("Customer", filters={"custom_sms_reveil_le": ["between", [du, au]], "disabled": 0},
                                 fields=["name", "custom_sms_reveil_le"], as_list=True, limit_page_length=0)
    return dernier_rappel(sms3, reveils)


def _perdus(clients: list, rc: dict) -> set:
    """« Perdu », ou « Non » à l'entretien (sauf réglage) : pas de code ici — hors_service s'en occupe."""
    if not clients:
        return set()
    out = set()
    if frappe.db.has_column("Customer", "custom_statut_relance"):
        out |= set(frappe.get_all("Customer", filters={"name": ["in", clients], "custom_statut_relance": "Perdu"}, pluck="name"))
    if not cint(rc.get("relancer_non_interesses")):
        out |= set(frappe.get_all("Customer", filters={"name": ["in", clients],
                                                       "custom_intéressé_par_le_service_entretien": "Non"}, pluck="name"))
    return out


def _sms_proches(clients: list, today) -> set:
    """Les clients qui ont reçu un SMS 1 / SMS 2 depuis ECART_SMS_JOURS jours, ou dont une visite arrive à échéance
    dans les ECART_SMS_JOURS jours (le SMS 1 part à l'échéance)."""
    if not clients:
        return set()
    avant, apres = add_days(today, -ECART_SMS_JOURS), add_days(today, ECART_SMS_JOURS)
    return {r[0] for r in frappe.db.sql(
        """SELECT DISTINCT ms.customer FROM `tabMaintenance Schedule Detail` d
           JOIN `tabMaintenance Schedule` ms ON ms.name = d.parent
           WHERE ms.status = 'Submitted' AND ms.customer IN %s
             AND (d.custom_sms_1 >= %s OR d.custom_sms_2 >= %s
                  OR (d.scheduled_date BETWEEN %s AND %s AND d.actual_date IS NULL AND d.custom_sms_1 IS NULL
                      AND IFNULL(d.completion_status, '') <> 'Fully Completed'))""",
        (tuple(clients), avant, avant, today, apres))}


def _codes_recents(clients: list, depuis) -> set:
    """Les clients qui ont déjà reçu un code filtres automatique depuis `depuis` (celui-ci, l'offre du site des hors
    secteur, « Hors service ») — pas la campagne « jamais commandé », qui est un autre geste."""
    from customization_app import hors_service as HS
    from customization_app import offre_site as OS

    if not clients:
        return set()
    return set(frappe.get_all(B.DOCTYPE, filters={"client": ["in", clients], "type_reduction": B.POURCENT_SITE,
                                                  "liste_appel": ["in", [ORIGINE, OS.ORIGINE, HS.ORIGINE]],
                                                  "statut": ["!=", B.ANNULE], "creation": [">=", depuis]}, pluck="client"))


def candidats(today=None, cfg: dict | None = None) -> tuple[list, dict]:
    """(les clients à qui écrire aujourd'hui — les rappels les plus anciens d'abord, dans la limite du jour ; le compte
    des écartés par motif). Chaque candidat : {client, nom, numero, rappel_le, source}."""
    from customization_app import fiabilite_paiement as FP
    from customization_app import offre_site as OS
    from customization_app import partenaire_clients as PC
    from customization_app.Maintenance.relance_maintenance_sms import traiter_numero_tel

    today = getdate(today or nowdate())
    cfg = cfg or B.reglages()
    rc = RC.config()
    du, au = fenetre(today, cint(cfg.get("suite_delai_jours")) or 30, cint(cfg.get("suite_age_max_jours")) or 60)
    ecartes = dict({m: 0 for m in MOTIFS}, en_attente=0, total=0, fenetre="%s → %s" % (du, au))
    rappels = _rappels(du, au)
    fiches = RB._fiches(list(rappels))
    noms = [c for c in rappels if c in fiches]
    if not noms:
        return [], ecartes

    revenus = OS._ont_commande(noms, du)
    rdv = RC.clients_avec_rdv(rc)
    perdus = _perdus(noms, rc)
    refus = RC.clients_refus_sms()
    zones = PC.zones_partenaires()
    proches = _sms_proches(noms, today)
    en_cours = set(frappe.get_all(B.DOCTYPE, filters={"client": ["in", noms], "statut": B.EMIS, "valable_jusquau": [">=", today]},
                                  pluck="client"))
    deja = _codes_recents(noms, add_months(today, -(cint(cfg.get("suite_redite_mois")) or 12)))
    groupes_exclus = set(cfg["groupes_exclus_liste"]) | set(rc.get("groupes_b2b_liste") or [])
    geres = set(PC.clients_geres())

    retenus = []
    for client in noms:
        f, r = fiches[client], rappels[client]
        gouvernorats = [g.strip() for g in str(f.gouvernorats or "").split("|") if g and g.strip()]
        numeros = traiter_numero_tel(f.telephones or "") or traiter_numero_tel(f.mobile_no or "")
        motif = decision(
            r["le"], revenu_le=revenus.get(client), rendez_vous=client in rdv, perdu=client in perdus,
            refus_sms=client in refus, numero=numeros[0] if numeros else None,
            exclu=(f.customer_group or "") in groupes_exclus or client in geres,
            zone_partenaire=bool(zones and PC.zone_partenaire(gouvernorats, zones)),
            sms_recent=client in proches, bon_en_cours=client in en_cours, deja_recu=client in deja)
        if motif:
            ecartes[motif] += 1
            continue
        retenus.append({"client": client, "nom": f.customer_name or client, "numero": numeros[0], "rappel_le": r["le"],
                        "source": r["source"]})

    retenus.sort(key=lambda c: (c["rappel_le"], c["client"]))      # le plus ancien d'abord : il sort de la fenêtre le premier
    limite = max(cint(cfg.get("suite_max_par_jour")), 0)
    choisis = []
    for c in retenus:
        if len(choisis) >= limite:
            ecartes["en_attente"] += 1
            continue
        if FP.etat(c["client"], cfg)["niveau"] != FP.OK:      # le contrôle de paiement, plus coûteux : jusqu'à la limite
            ecartes["paiement"] += 1
            continue
        choisis.append(c)
    ecartes["total"] = len(choisis) + ecartes["en_attente"]
    return choisis, ecartes


# ── Envoi ────────────────────────────────────────────────────────────────────

def envoyer(dry_run: bool = False, today=None) -> dict:
    """Le passage du jour. `dry_run` : rien n'est écrit, créé ni envoyé ; on rend les SMS tels qu'ils partiraient."""
    from customization_app import bons_email, modeles_sms
    from customization_app import offre_site as OS
    from customization_app.Maintenance.relance_maintenance_sms import get_relance_config

    today = getdate(today or nowdate())
    cfg = B.reglages()
    choisis, ecartes = candidats(today, cfg)
    choisis = contacts.disponibles(choisis, today)
    T = modeles_sms.textes()
    boutique, _phones = get_relance_config()
    if dry_run:
        pourcent = flt(cfg.get("offre_site_pourcent")) or 10
        fin = add_days(today, cint(cfg.get("offre_site_validite_jours")) or 30)
        return {"candidats": len(choisis), "codes": 0, "emails": 0, "echecs": 0, "ecartes": ecartes,
                "apercu": [dict(c, rappel_le=str(c["rappel_le"]), sms=OS.texte_sms(T, c["nom"], pourcent, "AWXXXXX", fin, boutique))
                           for c in choisis]}
    resume = {"candidats": len(choisis), "codes": 0, "emails": 0, "echecs": 0}
    for source in (SMS3, REVEIL):                    # la note du bon dit de quel rappel il est la suite
        lot = [c for c in choisis if c["source"] == source]
        if not lot:
            continue
        r = OS._envoyer_les_codes(
            lot, cfg, today, relance=True, titre="Code filtres après un rappel sans réponse",
            texte=lambda nom, p, code, fin: OS.texte_sms(T, nom, p, code, fin, boutique),
            contenu_email=lambda nom, reduction, fin, code: bons_email.contenu_offre_site(nom, reduction, fin, code, boutique,
                                                                                        signature=T["signature"]),
            bon={"origine": ORIGINE, "note": "Code du site : ni commande ni rendez-vous depuis le %s (%s)." % (
                "3e SMS de relance" if source == SMS3 else "SMS de réveil", "suite automatique du rappel")})
        for cle in ("codes", "emails", "echecs"):
            resume[cle] += cint(r.get(cle))
        if r.get("arret"):                           # site ou passerelle SMS en panne : on n'insiste pas
            resume["arret"] = True
            break
    resume["ecartes"] = ecartes
    log("[Code filtres après rappel] passage — %d codes (%d e-mails), %d échecs, %d en attente de la limite du jour, "
        "écartés : %s" % (resume["codes"], resume["emails"], resume["echecs"], ecartes.get("en_attente", 0),
                          {k: v for k, v in ecartes.items() if v and k in MOTIFS}))
    return resume


def passage_du_matin():
    from customization_app import offre_site as OS

    cfg = B.reglages()
    if not cint(cfg.get("suite_actif")):
        return {"actif": False}
    attente = OS.pas_commencee(cfg, nowdate())       # le jour de départ de l'offre du site vaut pour tous ses codes
    if attente:
        return {"actif": True, "attente": attente}
    return envoyer()


@frappe.whitelist()
def apercu():
    """Qui recevrait le code au prochain passage, et le SMS — sans rien écrire (page « Bilan des bons »)."""
    frappe.only_for(("System Manager", "Relances"))
    from customization_app import offre_site as OS

    cfg = B.reglages()
    r = envoyer(dry_run=True)
    return {"actif": bool(cint(cfg.get("suite_actif"))), "attente": OS.pas_commencee(cfg, nowdate()),
            "candidats": r["candidats"], "ecartes": r["ecartes"],
            "exemples": [{"nom": a["nom"], "source": a["source"], "rappel_le": a["rappel_le"], "sms": a["sms"]}
                         for a in r["apercu"][:6]]}
