"""Badges de comportement des clients (05/12/2026) — « classifier tout le temps les clients et donner un badge de leur
comportement, et connaître les mauvais payeurs ».

DEUX badges, parce que payer et venir à l'entretien sont deux choses : un client peut venir sans relance et payer tard.

**Badge Paiement** : un titre rejeté avec un solde à régulariser donne « Attention impayé ».
Un rejet régularisé relève de « À surveiller ». Les clients B2B ou sous accord sont évalués selon les échéances
de chaque vente. Les autres clients gardent le suivi par ancienneté de la dette.
Le badge « À surveiller · Retour Aramex » indique séparément un retour physique constaté au magasin.

**Badge Entretien** (clients particuliers suivis par un échéancier), sur 24 mois :
- « Suivi par le partenaire » : client géré par le partenaire (partenaire_clients) — c'est lui qui le relance, notre
  badge ne le juge pas. Sa fiche porte « Intéressé par l'entretien = Non » dès la création (saisie rapide du
  partenaire) : ce « Non » sort le client de nos relances, il ne veut PAS dire qu'il a refusé (cas Marwen Mokhtar,
  05/12/2026 : « Hors service » affiché quatre jours après un entretien payé) ;
- « Hors service » : a dit non au service d'entretien, ou perdu — ET aucun entretien payé depuis un an. S'il en a
  payé un, il est revenu : il est jugé comme les autres (décision du 05/12/2026, « Perdu » compris) ;
- « Coûteux » : 2 rendez-vous annulés de son fait ou plus, ou plus de 3 relances par entretien payé, ou 6 relances
  sans aucun entretien payé ;
- « Nouveau » : pas encore d'historique (moins d'un cycle de relances, aucun entretien) ;
- « Fiable » : au plus 1 relance par entretien payé, aucune annulation ;
- « À relancer » : tous les autres (il vient, mais il faut insister).
Mesuré le 05/12/2026 : les « Coûteux » (26 % des clients) absorbent 54 % des relances pour 14 % des entretiens.

Une relance = un SMS 1, un SMS 2 ou un appel noté sur une visite de l'échéancier ; un entretien payé = un bon de
livraison validé avec de la main d'œuvre d'entretien (M-E-…) ; une annulation « de son fait » = un rendez-vous annulé
pour « Client non joignable », « Client a oublié son rendez vous » ou « L'intervention est chère » (les annulations
« Autre » ou sans raison ne comptent contre personne).

Les badges sont ÉCRITS sur la fiche client (champs custom_badge_…, pour les listes et les filtres) : le paiement chaque
heure de la journée, l'entretien chaque nuit. À l'ouverture d'une fiche ou d'une commande, le paiement est RELU en
direct (une dette peut naître ou se régler dans l'heure). Chaque changement de badge laisse une ligne dans « Badge
Client Journal » : on y voit si un client « Coûteux » devient « À relancer » après un bon.

`badge_paiement`, `badge_entretien` et `changements` sont PURES (testées sans base).
"""
from __future__ import annotations

import json

import frappe
from frappe.utils import add_days, add_months, cint, date_diff, flt, formatdate, now_datetime, nowdate

from customization_app import fiabilite_paiement as FP
from customization_app.utils.run_safely import run_safely

IMPAYE, MAUVAIS, DOIT, SURVEILLER = "Attention impayé", "Mauvais payeur", "Dette en cours", "À surveiller"
RETOUR_ARAMEX = "À surveiller · Retour Aramex"
FIABLE, RELANCER, COUTEUX, NOUVEAU, HORS = "Fiable", "À relancer", "Coûteux", "Nouveau", "Hors service"
PARTENAIRE = "Suivi par le partenaire"   # pas un jugement : une mention (grise) sur les clients gérés par le partenaire
# 06/12/2026 : il achète ses cartouches et les change lui-même. Mesuré : 561 particuliers en 12 mois, que les autres
# règles rangeaient à tort en « Nouveau » (311) ou « À relancer » (124) — on leur proposait un technicien.
FAIT_SEUL = "Fait lui-même"
MAIN_OEUVRE = ("M-E-", "M-I-", "M-R-")      # entretien, installation, réparation — « M-75 » est une membrane, pas un service
PAIEMENTS = (IMPAYE, MAUVAIS, DOIT, SURVEILLER, "En retard", "À rapprocher")
ENTRETIENS = (FIABLE, RELANCER, COUTEUX, NOUVEAU, FAIT_SEUL, HORS, PARTENAIRE)

JOURNAL = "Badge Client Journal"
CHAMPS = ("custom_badge_paiement", "custom_badge_paiement_detail", "custom_badge_entretien",
          "custom_badge_entretien_detail")
PERIODE_JOURS = 730                 # « sur 24 mois »
CYCLE = 3                           # un cycle de relances : SMS 1, SMS 2, appel
RETOUR_JOURS = 365                  # un entretien payé depuis moins d'un an : le « non » de la fiche ne tient plus
ANNULATIONS_CLIENT = ("Client non joignable", "Client a oublié son rendez vous", "L'intervention est chère")
RDV = ("Entretien", "Installation", "Réparation", "Livraison", "Visite")
SEUIL = 0.009


def _s(n: int) -> str:
    return "s" if int(n) > 1 else ""


# ── Fonctions pures ──────────────────────────────────────────────────────────

def badge_paiement(etat: dict | None, faits: dict | None, jours_toleres: int = FP.JOURS_RETARD,
                   jours_cheque: int = FP.JOURS_RETARD) -> dict:
    """Badge du client selon ses titres rejetés, sa dette et ses antécédents de règlement."""
    etat, faits = etat or {}, faits or {}
    dette = flt(faits.get("dette", etat.get("dette")), 3)
    restant = flt(faits.get("sans_provision"), 3)
    perte = flt(faits.get("perte_titres"), 3)
    if restant > 0 or perte > 0:
        return badge_impaye(restant, dette, perte)
    niveau = etat.get("niveau")
    age = faits.get("depuis_jours")
    incidents = faits.get("incidents") or []
    retenus = FP.incidents_retenus(incidents, jours_cheque)
    # Une vieille pièce payée maintenant entre immédiatement dans le suivi.
    retenus.extend(i for i in incidents if i not in retenus and i.get("age_reglement", FP.PERIODE_JOURS + 1) <= FP.PERIODE_JOURS)
    if retenus:
        detail = "Régularisé · " + FP._phrase_incidents(retenus)
        if niveau == FP.DETTE and etat.get("raison"):
            detail += ". " + etat["raison"]
        return {"badge": SURVEILLER, "detail": detail, "dette": dette}
    if niveau == FP.DETTE and age is not None and int(age) > int(jours_toleres):
        return {"badge": MAUVAIS, "detail": etat.get("raison") or "", "dette": dette}
    if niveau == FP.DETTE:
        return {"badge": DOIT, "detail": etat.get("raison") or "", "dette": dette}
    if niveau == FP.SURVEILLER:
        return {"badge": SURVEILLER, "detail": etat.get("raison") or "", "dette": 0.0}
    return {"badge": "", "detail": "", "dette": 0.0}


def badge_impaye(restant, dette, perte=0):
    motifs = []
    if restant:
        motifs.append(f"{restant:.3f} DT restant à régulariser")
    if perte:
        motifs.append(f"{perte:.3f} DT · passé en perte")
    return {"badge": IMPAYE, "detail": "Chèque ou traite sans provision · " + " / ".join(motifs), "dette": dette}


def badge_entretien(m: dict | None, annulations_max: int = 2, relances_par_entretien: float = 3.0,
                    relances_sans_entretien: int = 6) -> dict:
    """{badge, detail} à partir des mesures de 24 mois. PURE.

    m : partenaire (client géré par le partenaire), suivi (a un échéancier d'entretien, n'est pas un client pro),
    refus (a dit non, ou perdu), relances (SMS + appels), entretiens (payés), annulations (rendez-vous annulés de son
    fait), dernier_jours / dernier_le (âge et date « JJ/MM/AAAA » du dernier entretien payé). Badge vide = client
    non suivi."""
    if not m:
        return {"badge": "", "detail": ""}
    if m.get("partenaire"):
        return {"badge": PARTENAIRE, "detail": "Client du partenaire : c’est lui qui le relance, pas nous."}
    if not m.get("suivi"):
        return {"badge": "", "detail": ""}
    if m.get("fait_seul"):                           # avant « Hors service » : son « non » veut souvent dire « je le fais »
        return {"badge": FAIT_SEUL, "detail": "Il achète ses cartouches et les change lui-même%s. Lui proposer ses "
                                              "filtres, pas un rendez-vous." % (
                                                  " (dernier achat le %s)" % m["cartouches_le"] if m.get("cartouches_le") else "")}
    revenu = bool(m.get("refus")) and m.get("dernier_jours") is not None and 0 <= cint(m["dernier_jours"]) <= RETOUR_JOURS
    if m.get("refus") and not revenu:
        return {"badge": HORS, "detail": "A dit non au service d’entretien, ou client perdu."}
    rel, ent, an = cint(m.get("relances")), cint(m.get("entretiens")), cint(m.get("annulations"))
    bilan = "%d entretien%s payé%s, %d relance%s" % (ent, _s(ent), _s(ent), rel, _s(rel))
    if an:
        bilan += ", %d rendez-vous annulé%s de son fait" % (an, _s(an))
    bilan += " en 2 ans."
    if revenu:                                       # la fiche dit encore « non » : on le dit, pour qu'elle soit corrigée
        bilan += " Dernier entretien payé%s : sa fiche le dit pourtant non intéressé ou perdu." % (
            " le %s" % m["dernier_le"] if m.get("dernier_le") else " depuis moins d’un an")
    if an >= cint(annulations_max) > 0:
        return {"badge": COUTEUX, "detail": bilan}
    if ent and rel / ent > flt(relances_par_entretien):
        return {"badge": COUTEUX, "detail": bilan}
    if not ent and rel >= cint(relances_sans_entretien):
        return {"badge": COUTEUX, "detail": "%d relances en 2 ans, aucun entretien payé." % rel}
    if not ent and rel < CYCLE and not an:
        return {"badge": NOUVEAU, "detail": "Pas encore d’historique d’entretien."}   # jamais « revenu » : ent = 0
    if ent and rel <= ent and not an:
        return {"badge": FIABLE, "detail": bilan}
    return {"badge": RELANCER, "detail": bilan}


def changements(avant: dict, apres: dict) -> list[dict]:
    """Ce qui change entre les valeurs écrites et les valeurs calculées. PURE.
    → [{champ, avant, apres, badge: True si c'est le badge lui-même (pas seulement sa phrase)}]"""
    out = []
    for champ in CHAMPS:
        a, b = (avant or {}).get(champ) or "", (apres or {}).get(champ) or ""
        if a != b:
            out.append({"champ": champ, "avant": a, "apres": b, "badge": not champ.endswith("_detail")})
    return out


# ── Lecture ──────────────────────────────────────────────────────────────────

def reglages() -> dict:
    from customization_app import bons_reduction as B

    return B.reglages()


def _seuils_entretien(cfg: dict) -> tuple[int, float, int]:
    return (cint(cfg.get("badge_annulations")) or 2, flt(cfg.get("badge_relances_par_entretien")) or 3.0,
            cint(cfg.get("badge_relances_sans_entretien")) or 6)


def mesures_entretien(clients: list | None = None, cfg: dict | None = None, today=None) -> dict:
    """{client: {suivi, refus, relances, entretiens, annulations, dernier_jours, dernier_le}} sur 24 mois, pour les
    clients particuliers suivis par un échéancier d'entretien validé — et {client: {partenaire: True}} pour les
    clients gérés par le partenaire, échéancier ou non. `clients` : seulement ceux-là (une fiche qu'on ouvre)."""
    cfg = cfg or reglages()
    today = today or nowdate()
    depuis = add_days(today, -PERIODE_JOURS)
    pros = tuple(cfg.get("groupes_exclus_liste") or []) or ("",)
    if clients is not None and not clients:
        return {}
    filtre = "AND ms.customer IN %(clients)s" if clients else ""
    p = {"pros": pros, "depuis": depuis, "today": today, "clients": tuple(clients or ()), "motifs": ANNULATIONS_CLIENT,
         "rdv": RDV}

    out = {}
    visites = frappe.db.sql(
        f"""SELECT ms.customer AS client, d.custom_sms_1 AS s1, d.custom_sms_2 AS s2, d.custom_appelle AS ap,
                   cu.`custom_intéressé_par_le_service_entretien` AS oui, cu.custom_statut_relance AS statut
            FROM `tabMaintenance Schedule Detail` d
            JOIN `tabMaintenance Schedule` ms ON ms.name = d.parent
            JOIN `tabCustomer` cu ON cu.name = ms.customer
            WHERE ms.docstatus = 1 AND IFNULL(cu.customer_group, '') NOT IN %(pros)s {filtre}""", p, as_dict=True)
    jours = {}
    for v in visites:
        m = out.setdefault(v.client, {"suivi": True, "refus": v.oui == "Non" or v.statut == "Perdu", "relances": 0,
                                      "entretiens": 0, "annulations": 0})
        j = jours.setdefault(v.client, (set(), set(), set()))
        for i, d in enumerate((v.s1, v.s2, v.ap)):
            if d and str(d) >= str(depuis):
                j[i].add(str(d))                     # plusieurs appareils relancés le même jour = une relance
    for client, (s1, s2, ap) in jours.items():
        out[client]["relances"] = len(s1) + len(s2) + len(ap)
    du_partenaire = _clients_du_partenaire(clients)
    if not out:
        return {c: {"partenaire": True} for c in du_partenaire}

    filtre_bl = "AND dn.customer IN %(clients)s" if clients else ""
    for client, n, dernier in frappe.db.sql(
            f"""SELECT t.customer, COUNT(*), MAX(t.posting_date) FROM (
                    SELECT dn.customer, dn.posting_date FROM `tabDelivery Note` dn
                    JOIN `tabDelivery Note Item` i ON i.parent = dn.name
                    WHERE dn.docstatus = 1 AND dn.is_return = 0 AND i.item_code LIKE 'M-E-%%'
                      AND dn.posting_date >= %(depuis)s {filtre_bl}
                    GROUP BY dn.customer, dn.posting_date) t
                GROUP BY t.customer""", p):
        if client in out:
            out[client]["entretiens"] = cint(n)
            out[client]["dernier_jours"] = date_diff(today, dernier)
            out[client]["dernier_le"] = formatdate(dernier, "dd/MM/yyyy")

    filtre_rdv = "AND custom_client IN %(clients)s" if clients else ""
    for client, n in frappe.db.sql(
            f"""SELECT custom_client, COUNT(*) FROM `tabTache de travail`
                WHERE status = 'Cancelled' AND raison_annulation IN %(motifs)s AND custom_type_dintervention IN %(rdv)s
                  AND starts_on >= %(depuis)s AND starts_on < DATE_ADD(%(today)s, INTERVAL 1 DAY) {filtre_rdv}
                GROUP BY custom_client""", p):
        if client in out:
            out[client]["annulations"] = cint(n)
    # « Fait lui-même » : des cartouches achetées (bon de livraison validé) depuis `seul_mois` mois, et aucun entretien
    # payé sur la même période. Réglage « Fait lui-même » de Config Bons Reduction ; coupé : personne.
    if cint(cfg.get("seul_actif")):
        mois = cint(cfg.get("seul_mois")) or 12
        for client, le in _achats_de_cartouches(clients, add_months(today, -mois), today).items():
            m = out.get(client)
            if m and not (m.get("dernier_jours") is not None and cint(m["dernier_jours"]) <= mois * 30.44):
                m["fait_seul"] = True
                m["cartouches_le"] = formatdate(le, "dd/MM/yyyy")
    for client in du_partenaire:
        out[client] = {"partenaire": True}
    return out


def cartouches_achetees_seules(lignes: list | None) -> bool:
    """Ce bon de livraison porte des cartouches que le client changera LUI-MÊME : au moins une cartouche, et ni machine
    (elles vont avec l'appareil neuf) ni main d'œuvre (c'est nous qui les avons posées). PURE.
    `lignes` : [{code, cartouche (bool), machine (bool)}]."""
    lignes = lignes or []
    if any(l.get("machine") or str(l.get("code") or "").upper().startswith(MAIN_OEUVRE) for l in lignes):
        return False
    return any(l.get("cartouche") for l in lignes)


def _achats_de_cartouches(clients: list | None, depuis, today) -> dict:
    """{client: date de son dernier bon de livraison de cartouches achetées seules} sur la période — cartouches
    d'osmoseur ou de porte-filtre, reconnues comme dans pieces_a_changer (codes et groupes du catalogue)."""
    from customization_app import pieces_a_changer as PC

    filtre = "AND dn.customer IN %(clients)s" if clients else ""
    bons = {}
    for r in frappe.db.sql(
            f"""SELECT dn.name, dn.customer, dn.posting_date, i.item_code, it.item_group
                FROM `tabDelivery Note` dn
                JOIN `tabDelivery Note Item` i ON i.parent = dn.name
                LEFT JOIN `tabItem` it ON it.name = i.item_code
                WHERE dn.docstatus = 1 AND dn.is_return = 0 AND dn.posting_date BETWEEN %(depuis)s AND %(today)s {filtre}""",
            {"depuis": depuis, "today": today, "clients": tuple(clients or ())}, as_dict=True):
        code, groupe = r.item_code or "", r.item_group or ""
        cles = PC.pieces_de_l_article(code, groupe)
        bons.setdefault((r.customer, r.name, r.posting_date), []).append({
            "code": code, "machine": bool(PC.machine_de_la_ligne(code, groupe, [])),
            "cartouche": any(c in ("pp", "udf", "cto", "t33", "mineral", "alcalin") or c.startswith("pf:") for c in cles)})
    out = {}
    for (client, _bl, le), lignes in bons.items():
        if cartouches_achetees_seules(lignes) and (client not in out or le > out[client]):
            out[client] = le
    return out


def _clients_du_partenaire(clients: list | None = None) -> set:
    """Les clients gérés par le partenaire (parmi `clients` s'il est donné). Vide tant que le champ n'existe pas."""
    from customization_app import partenaire_clients as PC

    if not PC.champs_presents():
        return set()
    filtres = {PC.CHAMP: 1}
    if clients:
        filtres["name"] = ["in", list(clients)]
    return set(frappe.get_all("Customer", filters=filtres, pluck="name", limit_page_length=0))


def _candidats_paiement(deja: set | None = None) -> set:
    """Les clients dont le paiement mérite d'être regardé : ceux de /app/relance-paiements (ils doivent de l'argent),
    ceux qui ont un incident dans l'année (deux ans pour un chèque ou une traite sans provision), et ceux qui portent
    déjà un badge (il faut pouvoir le retirer)."""
    from customization_app import api
    from customization_app import relance_trace as RT

    depuis = add_days(nowdate(), -FP.PERIODE_JOURS)
    out = set(deja or ())
    out |= {c["customer"] for c in (api.get_relance_clients() or {}).get("clients", [])}
    out |= {r[0] for r in frappe.db.sql(
        """SELECT DISTINCT d.emmeteur FROM `tabListe Dettes` d
           JOIN `tabEncaissement Paiement` e ON e.name = d.parent
           WHERE e.docstatus = 1 AND e.creation >= %s""", (depuis,))}
    out |= {r[0] for r in frappe.db.sql(
        """SELECT DISTINCT reference_name FROM `tabComment`
           WHERE reference_doctype = 'Customer' AND comment_type = 'Comment' AND content LIKE %s AND creation >= %s""",
        ("%" + RT.MARQUEUR + "%", depuis))}
    out |= {r[0] for r in frappe.db.sql(
        """SELECT DISTINCT pe.party FROM `tabGL Entry` gle
           JOIN `tabPayment Entry` pe ON pe.name = gle.voucher_no AND gle.voucher_type = 'Payment Entry'
           WHERE gle.is_cancelled = 0 AND gle.account IN %s AND gle.debit > 0 AND pe.party_type = 'Customer'
             AND gle.posting_date >= %s""", (FP.CHEQUES, add_days(nowdate(), -FP.PERIODE_INCIDENT_JOURS)))}
    out |= {r[0] for r in frappe.db.sql(
        """SELECT DISTINCT so.customer FROM `tabSales Order` so
           WHERE so.docstatus = 1 AND so.status = 'Closed' AND so.per_delivered = 0 AND so.transaction_date >= %s
             AND EXISTS (SELECT 1 FROM `tabDelivery Note` r JOIN `tabDelivery Note Item` ri ON ri.parent = r.name
                         WHERE r.docstatus = 1 AND r.is_return = 1 AND ri.against_sales_order = so.name)""", (depuis,))}
    out.discard(None)
    out.discard("")
    return out


def paiement_en_direct(client: str, cfg: dict | None = None, *, politique=None, sous_profil=None) -> dict:
    """Le badge de paiement relu à l'instant (fiche client, commande)."""
    from customization_app import badge_compte_pro, politique_paiement
    if politique is None:
        politique = politique_paiement.regles()
    if sous_profil is None:
        sous_profil = badge_compte_pro.clients_sous_profil(politique, client)
    if client in sous_profil:
        return badge_compte_pro.paiement(client, config=politique)
    cfg = cfg or reglages()
    etat, faits, jours = FP.etat_detaille(client, cfg)
    return badge_paiement(etat, faits, jours, int(flt(cfg.get("jours_retard")) or FP.JOURS_RETARD))


# ── Écriture ─────────────────────────────────────────────────────────────────

def _champs_presents() -> bool:
    return bool(frappe.get_meta("Customer").has_field(CHAMPS[0]))


def _ecrits(clients: list | None = None) -> dict:
    cond = "WHERE name IN %s" if clients else ""
    return {r.name: r for r in frappe.db.sql(
        "SELECT name, %s FROM `tabCustomer` %s" % (", ".join(CHAMPS), cond), (tuple(clients),) if clients else (),
        as_dict=True)}


def _appliquer(calcules: dict, ecrits: dict, journal: bool) -> dict:
    """Écrit sur les fiches ce qui a changé (sans toucher à leur date de modification) et note les changements de
    BADGE au journal. `calcules` : {client: {champ: valeur}} (champs absents = inchangés). → {ecrits, journal}"""
    n = j = 0
    maintenant = now_datetime()
    for client, valeurs in calcules.items():
        avant = ecrits.get(client)
        if avant is None:
            continue
        ch = changements({c: avant.get(c) for c in valeurs}, valeurs)
        if not ch:
            continue
        frappe.db.set_value("Customer", client, dict({c["champ"]: c["apres"] for c in ch}, custom_badges_le=maintenant),
                            update_modified=False)
        n += 1
        if not journal:
            continue
        for c in ch:
            if not c["badge"]:
                continue
            frappe.get_doc({"doctype": JOURNAL, "client": client, "jour": nowdate(),
                            "famille": "Paiement" if "paiement" in c["champ"] else "Entretien",
                            "avant": c["avant"], "apres": c["apres"],
                            "detail": valeurs.get(c["champ"] + "_detail") or ""}).insert(ignore_permissions=True)
            j += 1
    return {"ecrits": n, "journal": j}


def _premier_passage() -> bool:
    """Au tout premier calcul, 2 000 badges naissent d'un coup : ce ne sont pas des changements à noter."""
    return not frappe.db.sql("SELECT 1 FROM `tabCustomer` WHERE custom_badges_le IS NOT NULL LIMIT 1")


def recalculer_paiement(journal: bool | None = None) -> dict:
    """Le badge Paiement de tous les clients concernés (chaque heure de la journée)."""
    if not _champs_presents():
        return {"ecrits": 0, "journal": 0}
    cfg = reglages()
    journal = (not _premier_passage()) if journal is None else journal
    deja = {r[0] for r in frappe.db.sql("SELECT name FROM `tabCustomer` WHERE IFNULL(custom_badge_paiement, '') <> ''")}
    from customization_app import badge_compte_pro, politique_paiement
    politique = politique_paiement.regles()
    sous_profil = badge_compte_pro.clients_sous_profil(politique)
    candidats = [c for c in _candidats_paiement(deja | sous_profil) if frappe.db.exists("Customer", c)]
    calcules = {}
    for client in candidats:
        b = paiement_en_direct(client, cfg, politique=politique, sous_profil=sous_profil)
        calcules[client] = {"custom_badge_paiement": b["badge"], "custom_badge_paiement_detail": b["detail"]}
    r = _appliquer(calcules, _ecrits(candidats) if candidats else {}, journal)
    frappe.db.commit()
    return dict(r, candidats=len(candidats))


def recalculer_entretien(journal: bool | None = None) -> dict:
    """Le badge Entretien de tous les clients suivis (chaque nuit)."""
    if not _champs_presents():
        return {"ecrits": 0, "journal": 0}
    cfg = reglages()
    journal = (not _premier_passage()) if journal is None else journal
    seuils = _seuils_entretien(cfg)
    ecrits = _ecrits()
    mesures = mesures_entretien(cfg=cfg)
    calcules = {}
    for client, m in mesures.items():
        b = badge_entretien(m, *seuils)
        calcules[client] = {"custom_badge_entretien": b["badge"], "custom_badge_entretien_detail": b["detail"]}
    for client, e in ecrits.items():                 # il n'est plus suivi (échéancier annulé, devenu pro) : badge retiré
        if e.get("custom_badge_entretien") and client not in calcules:
            calcules[client] = {"custom_badge_entretien": "", "custom_badge_entretien_detail": ""}
    r = _appliquer(calcules, ecrits, journal)
    frappe.db.commit()
    return dict(r, suivis=len(mesures))


def recalculer_tout(journal: bool | None = None) -> dict:
    journal = (not _premier_passage()) if journal is None else journal
    return {"entretien": recalculer_entretien(journal), "paiement": recalculer_paiement(journal)}


def run_cron_nuit():
    return run_safely("Cron - badges des clients (entretien et paiement)", recalculer_tout)


def run_cron_heure():
    return run_safely("Cron - badges des clients (paiement)", recalculer_paiement)


# ── Pour les écrans ──────────────────────────────────────────────────────────

def paiement_des_clients(clients: list) -> dict:
    """{client: {badge, detail}} — le badge Paiement ÉCRIT, pour une liste de cartes (Ma journée…). Ne lève jamais."""
    clients = [c for c in set(clients or []) if c]
    if not clients:
        return {}
    try:
        if not _champs_presents():
            return {}
        return {r.name: {"badge": r.custom_badge_paiement, "detail": r.custom_badge_paiement_detail or ""}
                for r in frappe.get_all("Customer", filters={"name": ["in", clients], "custom_badge_paiement": ["in", PAIEMENTS]},
                                        fields=["name", "custom_badge_paiement", "custom_badge_paiement_detail"],
                                        limit_page_length=0)}
    except Exception:
        return {}


def retours_aramex_des_clients(clients):
    """Un retour par commande validée dont le retour physique a été constaté au magasin."""
    if not clients:
        return {}
    rows = frappe.get_all("Sales Order",
                          filters={"customer": ["in", list(clients)], "docstatus": 1, "custom_retour_colis": 1},
                          fields=["customer", "count(name) as nombre"], group_by="customer", order_by="",
                          limit_page_length=0)
    return {r.customer: {"badge": RETOUR_ARAMEX, "nombre": r.nombre,
                         "detail": f"{r.nombre} commande{_s(r.nombre)} avec retour de colis constaté au magasin."}
            for r in rows}


@frappe.whitelist()
def pour_fiche(client):
    """Badges de paiement, d’entretien et historique des retours de colis."""
    if not client or not frappe.db.exists("Customer", client):
        return {}
    frappe.has_permission("Customer", "read", client, throw=True)
    cfg = reglages()
    p = paiement_en_direct(client, cfg)
    e = badge_entretien(mesures_entretien([client], cfg).get(client), *_seuils_entretien(cfg))
    return {"client": client, "paiement": p, "entretien": e,
            "retour_aramex": retours_aramex_des_clients([client]).get(client)}


@frappe.whitelist()
def pour_clients(clients):
    """Les badges ÉCRITS d'une liste de clients (cartes des listes d'appel). → {client: {paiement, entretien}}"""
    if isinstance(clients, str):
        clients = json.loads(clients or "[]")
    clients = [c for c in set(clients or []) if c][:500]
    if not clients or not _champs_presents() or not frappe.has_permission("Customer", "read"):
        return {}
    out = {}
    fiches = frappe.get_list("Customer", filters={"name": ["in", clients]}, fields=["name", *CHAMPS], limit_page_length=0)
    retours = retours_aramex_des_clients([r.name for r in fiches])
    for r in fiches:
        if r.custom_badge_paiement or r.custom_badge_entretien or r.name in retours:
            out[r.name] = {"paiement": {"badge": r.custom_badge_paiement or "", "detail": r.custom_badge_paiement_detail or ""},
                           "entretien": {"badge": r.custom_badge_entretien or "", "detail": r.custom_badge_entretien_detail or ""},
                           "retour_aramex": retours.get(r.name)}
    return out


def legende_des_badges(jours: int = FP.JOURS_RETARD, jours_pros: int = FP.JOURS_RETARD_SOCIETES,
                       relances_paiement: int = FP.RELANCES_MAX, annulations_max: int = 2,
                       relances_par_entretien: float = 3.0, relances_sans_entretien: int = 6,
                       seul_mois: int = 12) -> list[dict]:
    """Ce que veut dire chaque badge, écrit avec les seuils en vigueur (ceux de badge_paiement / badge_entretien et
    de fiabilite_paiement.juger) : si un réglage change, l'explication affichée change avec lui. PURE."""
    par = ("%g" % flt(relances_par_entretien)).replace(".", ",")
    return [
        {"famille": "Paiement", "sous_titre": "Pour les clients B2B et les clients ayant un accord de paiement, chaque vente suit le profil validé sur la commande. À défaut, l’accord du client puis la règle du groupe déterminent le délai. Un profil sur facture suit la date de la facture. Une échéance compte à partir de 5 DT de retard. Sans badge, aucun signalement enregistré.", "badges": [
            {"badge": IMPAYE, "phrase": "Un chèque ou une traite rejeté reste à régulariser, même partiellement. Un titre passé en perte conserve le badge avec la mention « passé en perte »."},
            {"badge": RETOUR_ARAMEX, "phrase": "Un retour de colis Aramex a été constaté au magasin. Ce badge peut accompagner le badge de paiement."},
            {"badge": "En retard", "phrase": "Une échéance convenue est dépassée et un montant reste à encaisser ou un titre reste à recevoir."},
            {"badge": "À rapprocher", "phrase": "Les pièces disponibles ne permettent pas de rattacher un montant à une échéance fiable."},
            {"badge": MAUVAIS, "phrase": "Clients suivis selon leurs profils de paiement : au moins deux échéances distinctes en retard sur 12 mois. Autres clients : dette depuis plus de %d jours (%d pour une société ou un client pro)." % (jours, jours_pros)},
            {"badge": DOIT, "phrase": "Il doit de l’argent, mais il est encore dans les délais."},
            {"badge": SURVEILLER, "phrase": "Un rejet régularisé dans les 12 derniers mois reste prioritaire sur les retards tant qu’aucun titre ne reste impayé ou passé en perte. Pour un client suivi selon ses profils, une échéance régularisée en retard sur 12 mois donne aussi ce badge. Autres clients : dette sous le seuil et, depuis un an, un règlement de plus de %d jours (%d si délai long), %d "
                                            "relances de paiement ou plus, une commande livrée puis entièrement retournée (hors retour de colis Aramex constaté), "
                                            "ou un chèque sans provision qu’il a réglé (gardé deux ans s’il a mis plus de "
                                            "%d jours ou s’il a recommencé) — préférer espèces, carte ou virement."
                                            % (jours, jours_pros, relances_paiement, jours)},
        ]},
        {"famille": "Entretien", "sous_titre": "Ce qu’il nous coûte en relances, sur 2 ans (SMS et appels).", "badges": [
            {"badge": FIABLE, "phrase": "Il fait ses entretiens sans qu’on insiste : une relance au plus par entretien payé, "
                                        "aucun rendez-vous annulé de son fait."},
            {"badge": RELANCER, "phrase": "Il fait ses entretiens, mais il faut le relancer plusieurs fois."},
            {"badge": COUTEUX, "phrase": "Beaucoup d’efforts pour peu de résultat : plus de %s relances par entretien payé, ou "
                                         "%d relances sans aucun entretien, ou %d rendez-vous annulés de son fait."
                                         % (par, relances_sans_entretien, annulations_max)},
            {"badge": NOUVEAU, "phrase": "Pas encore d’historique : aucun entretien payé et moins de %d relances." % CYCLE},
            {"badge": FAIT_SEUL, "phrase": "Il achète ses cartouches et les change lui-même : des cartouches achetées seules "
                                           "(sans machine ni main d’œuvre) et aucun entretien payé depuis %d mois. On lui propose ses filtres, pas un "
                                           "rendez-vous." % seul_mois},
            {"badge": HORS, "phrase": "Il a dit non au service d’entretien, ou c’est un client perdu, et il n’a payé aucun "
                                      "entretien depuis un an."},
            {"badge": PARTENAIRE, "phrase": "Client du partenaire : c’est lui qui le relance, pas nous."},
        ]},
    ]


@frappe.whitelist()
def legende():
    """L'explication des badges pour les écrans d'appel (liste d'appel, rattrapage), avec les seuils du réglage."""
    cfg = reglages()
    return legende_des_badges(int(flt(cfg.get("jours_retard")) or FP.JOURS_RETARD),
                              int(flt(cfg.get("jours_retard_societes")) or FP.JOURS_RETARD_SOCIETES),
                              FP.RELANCES_MAX, *_seuils_entretien(cfg), seul_mois=cint(cfg.get("seul_mois")) or 12)


@frappe.whitelist()
def a_surveiller():
    """Clients classés « À surveiller », y compris après la régularisation d’un titre."""
    if not _champs_presents() or not frappe.has_permission("Customer", "read"):
        return []
    return frappe.get_all("Customer", filters={"custom_badge_paiement": SURVEILLER},
                          fields=["name as customer", "customer_name", "customer_group", "custom_liste_telephone as telephone",
                                  "custom_badge_paiement_detail as detail"],
                          order_by="customer_name", limit_page_length=0)
