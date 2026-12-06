"""Bon de fidélité (05/12/2026) — remercier les bons clients, tout seul.

SA DEMANDE : « pour remercier les bons clients, c'est quoi le mécanisme ? » — il n'y en avait pas : tous les bons
automatiques allaient à ceux qui ne viennent pas (3e SMS, relance_bon), et un client « Fiable » ne recevait jamais rien.

LA RÈGLE (ses décisions du 05/12/2026 : « c'est une bonne approche », « valable 8 mois », « seulement les clients du
Grand Tunis ») : quand un client au badge Entretien « Fiable » (badges_client : il vient sans qu'on insiste) paie un
entretien — bon de livraison validé avec de la main d'œuvre d'entretien (M-E-…) —, il reçoit le lendemain matin un SMS de
remerciement avec un bon sur la main d'œuvre de son PROCHAIN entretien. Le bon se retire tout seul de sa prochaine
commande (bons_reduction). S'il devient « À relancer » ou « Coûteux », il n'en reçoit plus ; il le retrouve dès qu'il
redevient « Fiable ».

QUI N'EN REÇOIT PAS : hors Grand Tunis (l'adresse du bon de livraison, à défaut celles de la fiche), pros et clients du
partenaire (pas de bon du tout), client qui doit de l'argent ou « à surveiller » (fiabilite_paiement — le planificateur
tourne en Administrator, il refuse donc lui-même), client qui a déjà un bon en cours (un seul à la fois), entretien déjà
remercié. Refus des SMS : le bon est créé quand même, sans SMS ni e-mail — il se déduira et se voit sur sa fiche.
Le remerciement part par SMS et, si la fiche a une adresse, par e-mail en plus (bons_email).

Rien ne part avant le jour réglé (« Les envois automatiques commencent le », 02/01/2027), et seuls les entretiens payés
à partir de ce jour comptent : pas de remerciement rétroactif. Réglages : « Config Bons Reduction », section « Bon de
fidélité ». Passage : chaque matin avec le 3e SMS (relance_bon.run_cron). Dev : SMS simulés.

NOUVELLE RÈGLE DU 06/12/2026 (ses mots : « l'envoyer après deux entretiens : s'il a fait un entretien à plein tarif et
réservé un autre à temps », « laisse-la pour les fidèles seulement », « sur tous nos secteurs d'activité », « garde les
détails paramétrables ») — chaque condition est un réglage de la section « Bon de fidélité » :
  - `fidelite_plein_tarif` : le bon naît après un entretien payé SANS bon — donc un bon un entretien sur deux ;
  - `fidelite_a_temps_mois` (7) : il vaut jusqu'à 7 mois après cet entretien ; le SMS l'annonce tout de suite, pour que
    le client sache qu'il le gagne en revenant à temps ;
  - `fidelite_rdv_prolonge` : un rendez-vous d'entretien PRIS avant cette date garde le bon jusqu'au jour du
    rendez-vous (le planning est parfois plein : c'est la réservation à temps qui compte) ;
  - `fidelite_grand_entretien` : réservé au grand entretien annuel — pas de bon si aucun filtre annuel (T33, minéral,
    alcalin) ne sera dû d'ici la date limite (client sans filtre annuel connu : il l'a quand même) ;
  - `complet_fidelite` : le bon ne se retire que si tous les filtres dus sont changés (entretien_complet) ;
  - la zone = tous nos secteurs (réglage « Gouvernorats des bons automatiques » : Grand Tunis, Bizerte, Nabeul).

`decision`, `dans_la_zone`, `date_de_fin` et `rendez_vous_a_temps` sont PURES.
"""
from __future__ import annotations

import frappe
from frappe.utils import add_days, add_months, cint, flt, formatdate, getdate, nowdate

from customization_app import bons_reduction as B

MOTIF = "Fidélité"
ORIGINE = "Fidélité automatique"            # champ « Liste d'appel » du bon : d'où il vient
JOURS_RATTRAPAGE = 7                        # un passage manqué (dimanche, panne) est rattrapé sur une semaine
# Pourquoi un client n'a pas son bon, dans l'ordre où c'est décidé (un client écarté compte une fois).
MOTIFS = ("deja_remercie", "pas_fiable", "avec_bon", "hors_zone", "exclu", "paiement", "bon_en_cours", "petit_entretien")
JOURS_REPRISE = 7                           # un bon expiré la veille d'un passage manqué est encore repris une semaine


def log(msg):
    from customization_app import relances_config as RC

    RC.journal("maintenance_sms").info(msg)


# ── Fonctions pures ──────────────────────────────────────────────────────────

def date_de_fin(jour, mois: int):
    """Le dernier jour de validité : `mois` mois après le jour de l'ENTRETIEN payé (7 par défaut — un entretien revient
    tous les six mois et demi environ) : c'est la date limite pour revenir « à temps ». PURE."""
    return getdate(add_months(getdate(jour), max(cint(mois), 1)))


def rendez_vous_a_temps(fin, rendez_vous: list | None) -> object | None:
    """Le jour jusqu'où garder le bon : le client a PRIS un rendez-vous d'entretien au plus tard à la date limite, pour
    un jour d'après → ce jour-là (le plus proche). None s'il n'y a rien à prolonger. PURE.
    `rendez_vous` : [{pris_le, prevu_le}] de ses rendez-vous d'entretien encore ouverts."""
    fin = getdate(fin)
    jours = sorted(getdate(r["prevu_le"]) for r in rendez_vous or []
                   if r.get("pris_le") and r.get("prevu_le") and getdate(r["pris_le"]) <= fin < getdate(r["prevu_le"]))
    return jours[0] if jours else None


def dans_la_zone(gouvernorats, zone) -> bool:
    """Un des gouvernorats du client est dans la zone du bon de fidélité (Grand Tunis). Zone vide = partout. PURE
    (hors normaliser_nom)."""
    from customization_app.sectorisation import normaliser_nom

    permis = {normaliser_nom(g) for g in (zone or []) if (g or "").strip()}
    if not permis:
        return True
    return any(normaliser_nom(g) in permis for g in (gouvernorats or []) if g)


def decision(c: dict) -> str | None:
    """Pourquoi ce client n'a PAS de bon de fidélité pour cet entretien — None s'il l'a. PURE.
    c : {deja_remercie, badge, avec_bon (l'entretien a été payé avec un bon, et le réglage demande le plein tarif),
    dans_la_zone, exclu (phrase ou None), paiement_ok, bon_en_cours, petit_entretien (aucun filtre annuel ne sera dû
    d'ici la date limite, et le réglage réserve le bon au grand entretien)}."""
    from customization_app.badges_client import FIABLE

    if c.get("deja_remercie"):
        return "deja_remercie"
    if c.get("badge") != FIABLE:
        return "pas_fiable"
    if c.get("avec_bon"):
        return "avec_bon"
    if not c.get("dans_la_zone"):
        return "hors_zone"
    if c.get("exclu"):
        return "exclu"
    if not c.get("paiement_ok"):
        return "paiement"
    if c.get("bon_en_cours"):
        return "bon_en_cours"
    if c.get("petit_entretien"):
        return "petit_entretien"
    return None


# ── Lecture ──────────────────────────────────────────────────────────────────

def zone(cfg: dict) -> list:
    """Les gouvernorats des bons automatiques (réglage commun au bon de fidélité et au 3e SMS)."""
    return [g.strip() for g in str(cfg.get("zone_gouvernorats") or "").split("\n") if g.strip()]


def _entretiens_payes(du, au) -> dict:
    """{client: {bl, le, gouvernorat, avec_bon}} — le DERNIER bon de livraison d'entretien de chaque client sur la
    période ; `avec_bon` : sa commande portait un bon de réduction (ce n'était pas un entretien à plein tarif)."""
    out = {}
    avec_bon = "0"
    if frappe.get_meta("Sales Order").has_field(B.CHAMP_BON):
        avec_bon = """EXISTS (SELECT 1 FROM `tabDelivery Note Item` i2 JOIN `tabSales Order` so ON so.name = i2.against_sales_order
                              WHERE i2.parent = dn.name AND IFNULL(so.`%s`, '') <> '')""" % B.CHAMP_BON
    for r in frappe.db.sql(
            """SELECT dn.customer, dn.name, dn.posting_date, COALESCE(NULLIF(a.custom_state_s, ''), a.state) AS gouvernorat,
                      """ + avec_bon + """ AS avec_bon
               FROM `tabDelivery Note` dn
               LEFT JOIN `tabAddress` a ON a.name = COALESCE(NULLIF(dn.shipping_address_name, ''), dn.customer_address)
               WHERE dn.docstatus = 1 AND dn.is_return = 0 AND dn.posting_date BETWEEN %s AND %s
                 AND EXISTS (SELECT 1 FROM `tabDelivery Note Item` i WHERE i.parent = dn.name AND i.item_code LIKE 'M-E-%%')
               ORDER BY dn.posting_date ASC, dn.creation ASC""", (du, au), as_dict=True):
        out[r.customer] = {"bl": r.name, "le": getdate(r.posting_date), "gouvernorat": r.gouvernorat,
                           "avec_bon": bool(cint(r.avec_bon))}
    return out


def _deja_remercies(clients: list, depuis) -> dict:
    """{client: date du dernier bon de fidélité (non annulé) créé depuis `depuis`}."""
    if not clients:
        return {}
    return {c: getdate(d) for c, d in frappe.db.sql(
        """SELECT client, MAX(DATE(creation)) FROM `tab%s`
           WHERE motif = %%s AND statut <> %%s AND client IN %%s AND creation >= %%s GROUP BY client""" % B.DOCTYPE,
        (MOTIF, B.ANNULE, tuple(clients), depuis))}


def candidats(today=None, cfg: dict | None = None, avant_le_debut: bool = False) -> tuple[list, dict]:
    """(les clients à remercier aujourd'hui, le compte des écartés par motif).
    Chaque candidat : {client, nom, bl, le, gouvernorat, fin (dernier jour pour revenir à temps)}. `avant_le_debut` (aperçu seulement) : on regarde les
    entretiens de la semaine même si le jour de démarrage n'est pas arrivé — « qui l'aurait reçu »."""
    from customization_app import badges_client as BC
    from customization_app import fiabilite_paiement as FP
    from customization_app.Maintenance.relance_maintenance_sms import gouvernorats_du_client

    today = getdate(today or nowdate())
    cfg = cfg or B.reglages()
    ecartes = {m: 0 for m in MOTIFS}
    debut = getdate(cfg.get("date_debut")) if cfg.get("date_debut") and not avant_le_debut else None
    du = max(add_days(today, -JOURS_RATTRAPAGE), debut) if debut else add_days(today, -JOURS_RATTRAPAGE)
    payes = _entretiens_payes(du, today)
    if not payes:
        return [], ecartes
    clients = list(payes)
    remercies = _deja_remercies(clients, du)
    mesures = BC.mesures_entretien(clients, cfg, today)
    seuils = BC._seuils_entretien(cfg)
    en_cours = set(frappe.get_all(B.DOCTYPE, filters={"client": ["in", clients], "statut": B.EMIS,
                                                      "valable_jusquau": [">=", today]}, pluck="client"))
    noms = dict(frappe.get_all("Customer", filters={"name": ["in", clients]}, fields=["name", "customer_name"], as_list=True))
    permis = zone(cfg)
    mois = cint(cfg.get("fidelite_a_temps_mois")) or 7
    plein_tarif, grand = cint(cfg.get("fidelite_plein_tarif")), cint(cfg.get("fidelite_grand_entretien"))
    retenus = []
    for client, e in payes.items():
        badge = BC.badge_entretien(mesures.get(client), *seuils)["badge"]
        fin = date_de_fin(e["le"], mois)
        c = {"deja_remercie": client in remercies and remercies[client] >= e["le"], "badge": badge, "bon_en_cours": client in en_cours,
             "avec_bon": bool(plein_tarif and e.get("avec_bon"))}
        # les contrôles qui lisent la base seulement pour ceux qui ont passé les premiers
        if not c["deja_remercie"] and badge == BC.FIABLE and not c["avec_bon"]:
            lieux = [e["gouvernorat"]] if e.get("gouvernorat") else gouvernorats_du_client(client)
            c["dans_la_zone"] = dans_la_zone(lieux, permis)
            if c["dans_la_zone"]:
                c["exclu"] = B._client_exclu(client, cfg)
                c["paiement_ok"] = bool(c["exclu"]) or FP.etat(client, cfg)["niveau"] == FP.OK
                if grand and not c["exclu"] and c["paiement_ok"] and not c["bon_en_cours"]:
                    from customization_app import entretien_complet as EC

                    # aucun filtre annuel dû d'ici la date limite : le prochain sera un petit entretien (None = inconnu)
                    c["petit_entretien"] = EC.etat_client(client, fin)["annuel"] is False
        motif = decision(c)
        if motif:
            ecartes[motif] += 1
            continue
        retenus.append({"client": client, "nom": noms.get(client) or client, "bl": e["bl"], "le": e["le"],
                        "gouvernorat": e.get("gouvernorat") or "", "fin": fin})
    return retenus, ecartes


def _rendez_vous_ouverts(clients: list) -> dict:
    """{client: [{pris_le, prevu_le}]} — ses rendez-vous d'entretien encore ouverts."""
    out = {}
    if clients:
        for r in frappe.get_all("Tache de travail", filters={"custom_client": ["in", clients], "status": "Open",
                                                           "custom_type_dintervention": "Entretien"},
                                fields=["custom_client", "creation", "starts_on"], limit_page_length=0):
            if r.starts_on:
                out.setdefault(r.custom_client, []).append({"pris_le": getdate(r.creation), "prevu_le": getdate(r.starts_on)})
    return out


def garder_pour_rendez_vous(today=None) -> dict:
    """« Réservé à temps » : un bon de fidélité dont la date limite arrive (ou vient de passer) reste valable jusqu'au
    jour du rendez-vous d'entretien que le client a PRIS avant cette date. → {gardes, repris}."""
    today = getdate(today or nowdate())
    resume = {"gardes": 0, "repris": 0}
    bons = frappe.get_all(B.DOCTYPE, filters={"motif": MOTIF, "statut": ["in", [B.EMIS, B.EXPIRE]], "commande": ["is", "not set"],
                                              "valable_jusquau": ["between", [add_days(today, -JOURS_REPRISE), add_days(today, 31)]]},
                          fields=["name", "client", "statut", "valable_jusquau"], limit_page_length=0)
    if not bons:
        return resume
    rdv = _rendez_vous_ouverts(list({b.client for b in bons}))
    for b in bons:
        jour = rendez_vous_a_temps(b.valable_jusquau, rdv.get(b.client))
        if not jour or jour < today:
            continue
        frappe.db.set_value(B.DOCTYPE, b.name, {"valable_jusquau": jour, "statut": B.EMIS})
        B._trace_client(b.client, "🎁 Bon de fidélité %s gardé jusqu'au %s : le rendez-vous a été pris à temps (avant le %s)." % (
            b.name, formatdate(jour, "dd/MM/yyyy"), formatdate(b.valable_jusquau, "dd/MM/yyyy")))
        resume["repris" if b.statut == B.EXPIRE else "gardes"] += 1
    frappe.db.commit()
    return resume


# ── Envoi ────────────────────────────────────────────────────────────────────

def envoyer(dry_run: bool = False, today=None, avant_le_debut: bool = False) -> dict:
    """Le passage du jour. `dry_run` : rien n'est écrit ni envoyé, on rend les SMS tels qu'ils partiraient."""
    from customization_app import relances_config as RC

    today = getdate(today or nowdate())
    cfg = B.reglages()
    choisis, ecartes = candidats(today, cfg, avant_le_debut=bool(dry_run and avant_le_debut))
    montant = flt(cfg.get("fidelite_montant"))
    complet = bool(cint(cfg.get("complet_fidelite")))
    refus_sms = RC.clients_refus_sms()
    resume = {"candidats": len(choisis), "bons": 0, "sms": 0, "emails": 0, "echecs": 0, "ecartes": ecartes}
    apercu = []
    for c in choisis:
        avec_sms = c["client"] not in refus_sms
        fin = c["fin"]                               # la date limite pour revenir à temps, comptée depuis SON entretien
        if dry_run:
            apercu.append({"nom": c["nom"], "le": str(c["le"]), "bl": c["bl"], "gouvernorat": c["gouvernorat"], "fin": str(fin),
                           "sms": B.message_sms(MOTIF, c["nom"], B.MONTANT_FIXE, montant, fin, "AWXXXXX", complet=complet) if avec_sms else ""})
            continue
        try:
            frappe.db.savepoint("bon_fidelite")
            r = B.offrir(c["client"], MOTIF, montant=montant, valable_jusquau=fin, liste_appel=ORIGINE, sms=1 if avec_sms else 0,
                         entretien_complet=1 if complet else 0,
                         note="Merci pour l'entretien du %s (%s), payé sans bon. Prochain entretien à temps : au plus tard le %s." % (
                             formatdate(c["le"], "dd/MM/yyyy"), c["bl"], formatdate(fin, "dd/MM/yyyy")))
            frappe.db.commit()                       # un SMS parti ne doit jamais perdre son bon
            resume["bons"] += 1
            resume["sms"] += 1 if str((r.get("sms") or {}).get("etat") or "").startswith(("envoyé", "simulé")) else 0
            resume["emails"] += 1 if str((r.get("email") or {}).get("etat") or "").startswith(("envoyé", "simulé")) else 0
        except Exception:
            resume["echecs"] += 1
            frappe.db.rollback(save_point="bon_fidelite")
            frappe.log_error(title="Bon de fidélité — %s" % c["client"], message=frappe.get_traceback())
    log("[Fidélité] %s — %d bons (%d SMS, %d e-mails), %d échecs, écartés : %s" % (
        "APERÇU" if dry_run else "passage", resume["bons"] if not dry_run else len(choisis), resume["sms"], resume["emails"], resume["echecs"],
        {k: v for k, v in ecartes.items() if v}))
    return dict(resume, apercu=apercu) if dry_run else resume


def passage_du_matin():
    cfg = B.reglages()
    # même éteint : un bon déjà offert reste dû au client qui a réservé à temps
    gardes = garder_pour_rendez_vous() if cint(cfg.get("fidelite_rdv_prolonge")) else {}
    if not cint(cfg.get("fidelite_actif")):
        return {"actif": False, "rendez_vous": gardes}
    attente = B.pas_commence(cfg, nowdate())         # pas avant le jour réglé
    if attente:
        return {"actif": True, "attente": attente, "rendez_vous": gardes}
    return dict(envoyer(), rendez_vous=gardes)


@frappe.whitelist()
def apercu():
    """Qui serait remercié au prochain passage, et le SMS — sans rien écrire (page « Bilan des bons »)."""
    frappe.only_for(("System Manager", "Relances"))
    cfg = B.reglages()
    attente = B.pas_commence(cfg, nowdate())
    r = envoyer(dry_run=True, avant_le_debut=bool(attente))      # avant le démarrage : ceux qui l'auraient reçu cette semaine
    return {"actif": bool(cint(cfg.get("fidelite_actif"))), "attente": attente, "jours": JOURS_RATTRAPAGE,
            "montant": flt(cfg.get("fidelite_montant")), "mois": cint(cfg.get("fidelite_a_temps_mois")) or 7,
            "zone": zone(cfg), "candidats": r["candidats"], "ecartes": r["ecartes"], "exemples": r["apercu"][:6]}
