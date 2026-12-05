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

`decision`, `dans_la_zone` et `date_de_fin` sont PURES.
"""
from __future__ import annotations

import frappe
from frappe.utils import add_days, add_months, cint, flt, formatdate, getdate, nowdate

from customization_app import bons_reduction as B

MOTIF = "Fidélité"
ORIGINE = "Fidélité automatique"            # champ « Liste d'appel » du bon : d'où il vient
JOURS_RATTRAPAGE = 7                        # un passage manqué (dimanche, panne) est rattrapé sur une semaine
# Pourquoi un client n'a pas son bon, dans l'ordre où c'est décidé (un client écarté compte une fois).
MOTIFS = ("deja_remercie", "pas_fiable", "hors_zone", "exclu", "paiement", "bon_en_cours")


def log(msg):
    from customization_app import relances_config as RC

    RC.journal("maintenance_sms").info(msg)


# ── Fonctions pures ──────────────────────────────────────────────────────────

def date_de_fin(jour, mois: int):
    """Le dernier jour de validité : `mois` mois après le jour du bon (8 par défaut — un entretien revient tous les six
    mois et demi environ). PURE."""
    return getdate(add_months(getdate(jour), max(cint(mois), 1)))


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
    c : {deja_remercie, badge, dans_la_zone, exclu (phrase ou None), paiement_ok, bon_en_cours}."""
    from customization_app.badges_client import FIABLE

    if c.get("deja_remercie"):
        return "deja_remercie"
    if c.get("badge") != FIABLE:
        return "pas_fiable"
    if not c.get("dans_la_zone"):
        return "hors_zone"
    if c.get("exclu"):
        return "exclu"
    if not c.get("paiement_ok"):
        return "paiement"
    if c.get("bon_en_cours"):
        return "bon_en_cours"
    return None


# ── Lecture ──────────────────────────────────────────────────────────────────

def zone(cfg: dict) -> list:
    """Les gouvernorats des bons automatiques (réglage commun au bon de fidélité et au 3e SMS)."""
    return [g.strip() for g in str(cfg.get("zone_gouvernorats") or "").split("\n") if g.strip()]


def _entretiens_payes(du, au) -> dict:
    """{client: {bl, le, gouvernorat}} — le DERNIER bon de livraison d'entretien de chaque client sur la période."""
    out = {}
    for r in frappe.db.sql(
            """SELECT dn.customer, dn.name, dn.posting_date, COALESCE(NULLIF(a.custom_state_s, ''), a.state) AS gouvernorat
               FROM `tabDelivery Note` dn
               LEFT JOIN `tabAddress` a ON a.name = COALESCE(NULLIF(dn.shipping_address_name, ''), dn.customer_address)
               WHERE dn.docstatus = 1 AND dn.is_return = 0 AND dn.posting_date BETWEEN %s AND %s
                 AND EXISTS (SELECT 1 FROM `tabDelivery Note Item` i WHERE i.parent = dn.name AND i.item_code LIKE 'M-E-%%')
               ORDER BY dn.posting_date ASC, dn.creation ASC""", (du, au), as_dict=True):
        out[r.customer] = {"bl": r.name, "le": getdate(r.posting_date), "gouvernorat": r.gouvernorat}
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
    Chaque candidat : {client, nom, bl, le, gouvernorat}. `avant_le_debut` (aperçu seulement) : on regarde les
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
    retenus = []
    for client, e in payes.items():
        badge = BC.badge_entretien(mesures.get(client), *seuils)["badge"]
        c = {"deja_remercie": client in remercies and remercies[client] >= e["le"], "badge": badge, "bon_en_cours": client in en_cours}
        # les contrôles qui lisent la base seulement pour ceux qui ont passé les premiers
        if not c["deja_remercie"] and badge == BC.FIABLE:
            lieux = [e["gouvernorat"]] if e.get("gouvernorat") else gouvernorats_du_client(client)
            c["dans_la_zone"] = dans_la_zone(lieux, permis)
            if c["dans_la_zone"]:
                c["exclu"] = B._client_exclu(client, cfg)
                c["paiement_ok"] = bool(c["exclu"]) or FP.etat(client, cfg)["niveau"] == FP.OK
        motif = decision(c)
        if motif:
            ecartes[motif] += 1
            continue
        retenus.append({"client": client, "nom": noms.get(client) or client, "bl": e["bl"], "le": e["le"],
                        "gouvernorat": e.get("gouvernorat") or ""})
    return retenus, ecartes


# ── Envoi ────────────────────────────────────────────────────────────────────

def envoyer(dry_run: bool = False, today=None, avant_le_debut: bool = False) -> dict:
    """Le passage du jour. `dry_run` : rien n'est écrit ni envoyé, on rend les SMS tels qu'ils partiraient."""
    from customization_app import relances_config as RC

    today = getdate(today or nowdate())
    cfg = B.reglages()
    choisis, ecartes = candidats(today, cfg, avant_le_debut=bool(dry_run and avant_le_debut))
    montant = flt(cfg.get("fidelite_montant"))
    fin = date_de_fin(today, cint(cfg.get("fidelite_validite_mois")) or 8)
    refus_sms = RC.clients_refus_sms()
    resume = {"candidats": len(choisis), "bons": 0, "sms": 0, "emails": 0, "echecs": 0, "ecartes": ecartes}
    apercu = []
    for c in choisis:
        avec_sms = c["client"] not in refus_sms
        if dry_run:
            apercu.append({"nom": c["nom"], "le": str(c["le"]), "bl": c["bl"], "gouvernorat": c["gouvernorat"],
                           "sms": B.message_sms(MOTIF, c["nom"], B.MONTANT_FIXE, montant, fin, "AWXXXXX") if avec_sms else ""})
            continue
        try:
            frappe.db.savepoint("bon_fidelite")
            r = B.offrir(c["client"], MOTIF, montant=montant, valable_jusquau=fin, liste_appel=ORIGINE, sms=1 if avec_sms else 0,
                         note="Merci pour l'entretien du %s (%s)." % (formatdate(c["le"], "dd/MM/yyyy"), c["bl"]))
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
    if not cint(cfg.get("fidelite_actif")):
        return {"actif": False}
    attente = B.pas_commence(cfg, nowdate())         # pas avant le jour réglé
    if attente:
        return {"actif": True, "attente": attente}
    return envoyer()


@frappe.whitelist()
def apercu():
    """Qui serait remercié au prochain passage, et le SMS — sans rien écrire (page « Bilan des bons »)."""
    frappe.only_for(("System Manager", "Relances"))
    cfg = B.reglages()
    attente = B.pas_commence(cfg, nowdate())
    r = envoyer(dry_run=True, avant_le_debut=bool(attente))      # avant le démarrage : ceux qui l'auraient reçu cette semaine
    return {"actif": bool(cint(cfg.get("fidelite_actif"))), "attente": attente, "jours": JOURS_RATTRAPAGE,
            "montant": flt(cfg.get("fidelite_montant")), "mois": cint(cfg.get("fidelite_validite_mois")) or 8,
            "zone": zone(cfg), "candidats": r["candidats"], "ecartes": r["ecartes"], "exemples": r["apercu"][:6]}
