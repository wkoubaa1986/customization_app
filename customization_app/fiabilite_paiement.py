"""Fiabilité de paiement d'un client — pour ne pas offrir un bon de réduction à qui paie mal (04/12/2026).

Demande : « comment on fait pour ne pas offrir ça au mauvais payeur, selon leur historique ». Trois verdicts :

- **dette** : le client doit de l'argent aujourd'hui (même calcul que /app/relance-paiements : Dettes, chèques et
  traites sans provision, pertes de non paiement déduites), au moins `seuil_dette` dinars. Aucun bon tant qu'il n'a pas
  réglé — sauf le bon d'excuse, qui répare NOTRE faute, et qui ne sert qu'une fois la dette réglée.
- **surveiller** : il ne doit plus rien, mais depuis un an il a mis plus de `jours_retard` jours à régler une dette,
  (90 pour une société, qui paie sur facture, et pour un client pro), a eu un chèque ou une traite sans provision, a été relancé trois fois
  ou plus, ou s'est fait livrer une commande qu'il a entièrement retournée. Pas de bon automatique ; à la main, la
  direction seulement.
- **ok** : rien à signaler.

D'OÙ VIENT L'HISTORIQUE. Une dette réglée à la caisse disparaît du compte « Dettes - A&S » (« Traitement des
encaissement » supprime la pièce de dette et crée le vrai paiement) : la trace est la ligne « Liste Dettes » de
l'« Encaissement Paiement » (jour du règlement), et la naissance de la dette se relit dans la pièce supprimée
(Deleted Document) ou, à défaut, dans la date de la commande.

`juger` est PURE (testée sans base) ; `faits` lit ; `etat` ne lève jamais : une panne de ce contrôle ne doit pas
empêcher de vendre.
"""
from __future__ import annotations

import json

import frappe
from frappe.utils import add_days, date_diff, flt, formatdate, getdate, nowdate

OK, DETTE, SURVEILLER = "ok", "dette", "surveiller"
PERIODE_JOURS = 365                 # « depuis un an »
RELANCES_MAX = 3                    # à partir de 3 relances de paiement en un an : à surveiller
SEUIL_DETTE = 5.0                   # en dessous, c'est un arrondi, pas une dette
JOURS_RETARD = 60
JOURS_RETARD_SOCIETES = 90          # sociétés (sur facture) et clients pros : 60 jours est trop court pour eux (05/12/2026)
CHEQUES = ("Chèques sans provision - A&S", "Traite Bancaire sans provision - A&S")


def _dinars(v) -> str:
    return ("%.3f" % flt(v)).rstrip("0").rstrip(".").replace(".", ",")


def juger(faits: dict, seuil_dette: float = SEUIL_DETTE, jours_retard: int = JOURS_RETARD,
          relances_max: int = RELANCES_MAX) -> dict:
    """{niveau, raison, dette} à partir des faits lus. PURE.

    faits : dette (DT dus aujourd'hui), depuis_jours (âge de la plus vieille dette, None si inconnu),
    relances_dette (relances depuis cette dette), pire_delai (jours du plus long règlement de l'année, 0 si aucun),
    cheque_le (date du dernier chèque / traite sans provision de l'année), relances_an (relances de l'année),
    retour (commande livrée puis entièrement retournée dans l'année)."""
    dette = flt(faits.get("dette"), 3)
    if dette >= flt(seuil_dette) and dette > 0:
        texte = "Ce client doit %s DT" % _dinars(dette)
        if faits.get("depuis_jours") is not None:
            j = int(faits["depuis_jours"])
            texte += " depuis %s" % ("aujourd’hui" if j <= 0 else "%d jour%s" % (j, "s" if j > 1 else ""))
        n = int(faits.get("relances_dette") or 0)
        if n:
            texte += " (relancé %d fois)" % n
        return {"niveau": DETTE, "raison": texte + ".", "dette": dette}

    raisons = []
    if flt(faits.get("pire_delai")) > flt(jours_retard):
        raisons.append("a mis %d jours à régler une dette" % int(faits["pire_delai"]))
    if faits.get("cheque_le"):
        raisons.append("chèque ou traite sans provision le %s" % formatdate(faits["cheque_le"], "dd/MM/yyyy"))
    if int(faits.get("relances_an") or 0) >= int(relances_max):
        raisons.append("relancé %d fois pour un paiement" % int(faits["relances_an"]))
    if faits.get("retour"):
        raisons.append("commande %s livrée puis entièrement retournée" % faits["retour"])
    if raisons:
        return {"niveau": SURVEILLER, "raison": "Client à surveiller depuis un an : %s." % " ; ".join(raisons), "dette": 0.0}
    return {"niveau": OK, "raison": "", "dette": 0.0}


def refus(etat: dict, excuse: bool, direction: bool) -> str | None:
    """Pourquoi on ne peut pas OFFRIR un bon à ce client — None si on peut. PURE.
    `excuse` : c'est un bon d'excuse (notre faute) ; `direction` : celui qui offre est de la direction."""
    if excuse or not etat or etat.get("niveau") == OK:
        return None
    if etat["niveau"] == DETTE:
        return "%s Pas de bon de réduction tant que la dette n’est pas réglée (seul un bon d’excuse reste possible)." % etat["raison"]
    if not direction:
        return "%s Seule la direction peut lui offrir un bon." % etat["raison"]
    return None


def avertissement(etat: dict, excuse: bool) -> str:
    """Ce qu'on rappelle à celui qui offre quand même le bon (excuse, ou direction). PURE."""
    if not etat or etat.get("niveau") == OK:
        return ""
    if etat["niveau"] == DETTE:
        return "%s Le bon ne servira qu’une fois la dette réglée." % etat["raison"]
    return etat["raison"]


# ── Lecture ──────────────────────────────────────────────────────────────────

def _dette_en_cours(client: str) -> tuple[float, object, float]:
    """(dette du jour, date de la plus vieille dette encore due, part en chèques / traites sans provision) — les
    chiffres de /app/relance-paiements."""
    from customization_app import api
    from customization_app import relance_trace as RT

    parts = api._repartition_par_compte(client)
    total = flt(parts.get("total"), 3)
    if total <= RT.SEUIL:
        return 0.0, None, 0.0
    dates = [d["date"] for d in RT.dettes_du_detail(api.get_relance_detail(client)) if d.get("date")]
    sans_provision = max(flt(parts.get("cheques")) + flt(parts.get("traites")), 0.0)
    return total, (min(getdate(d) for d in dates) if dates else None), flt(sans_provision, 3)


def _relances(client: str, depuis) -> int:
    from customization_app import relance_trace as RT

    return frappe.db.count("Comment", {"reference_doctype": "Customer", "reference_name": client,
                                       "comment_type": "Comment", "content": ["like", "%" + RT.MARQUEUR + "%"],
                                       "creation": [">=", depuis]})


def _pire_delai(client: str, depuis) -> int:
    """Le plus long délai (jours) entre la naissance d'une dette et son règlement à la caisse, depuis `depuis`."""
    lignes = frappe.db.sql(
        """SELECT d.ref_paiement AS piece, DATE(e.creation) AS regle_le, so.transaction_date AS commande_le
           FROM `tabListe Dettes` d
           JOIN `tabEncaissement Paiement` e ON e.name = d.parent AND e.docstatus = 1
           LEFT JOIN `tabSales Order` so ON so.name = d.bl
           WHERE d.emmeteur = %s AND e.creation >= %s""", (client, depuis), as_dict=True)
    if not lignes:
        return 0
    pieces = [l.piece for l in lignes if l.piece]
    nees = {}
    if pieces:
        for nom, data in frappe.db.sql(
                "SELECT deleted_name, data FROM `tabDeleted Document` WHERE deleted_doctype = 'Payment Entry' "
                "AND deleted_name IN %s", (tuple(pieces),)):
            try:
                nees[nom] = json.loads(data).get("posting_date")
            except Exception:
                pass
        for nom, jour in frappe.db.sql("SELECT name, posting_date FROM `tabPayment Entry` WHERE name IN %s", (tuple(pieces),)):
            nees.setdefault(nom, jour)
    pire = 0
    for l in lignes:
        nee = nees.get(l.piece) or l.commande_le
        if nee:
            pire = max(pire, date_diff(l.regle_le, getdate(nee)))
    return pire


def _cheque_sans_provision(client: str, depuis):
    return frappe.db.sql(
        """SELECT MAX(gle.posting_date) FROM `tabGL Entry` gle
           JOIN `tabPayment Entry` pe ON pe.name = gle.voucher_no AND gle.voucher_type = 'Payment Entry'
           WHERE gle.is_cancelled = 0 AND gle.account IN %s AND gle.debit > 0
             AND pe.party_type = 'Customer' AND pe.party = %s AND gle.posting_date >= %s""", (CHEQUES, client, depuis))[0][0]


def _commande_retournee(client: str, depuis):
    """Une commande validée, fermée sans rien de livré, alors qu'un retour validé la concerne : livrée puis rendue."""
    r = frappe.db.sql(
        """SELECT so.name FROM `tabSales Order` so
           WHERE so.customer = %s AND so.docstatus = 1 AND so.status = 'Closed' AND so.per_delivered = 0
             AND so.transaction_date >= %s
             AND EXISTS (SELECT 1 FROM `tabDelivery Note` r JOIN `tabDelivery Note Item` ri ON ri.parent = r.name
                         WHERE r.docstatus = 1 AND r.is_return = 1 AND ri.against_sales_order = so.name)
           ORDER BY so.transaction_date DESC LIMIT 1""", (client, depuis))
    return r[0][0] if r else None


def faits(client: str) -> dict:
    jour = nowdate()
    depuis = add_days(jour, -PERIODE_JOURS)
    dette, nee, sans_provision = _dette_en_cours(client)
    out = {"dette": dette, "depuis_jours": date_diff(jour, nee) if nee else None, "relances_dette": 0,
           "sans_provision": sans_provision,
           "pire_delai": 0, "cheque_le": None, "relances_an": 0, "retour": None}
    if dette > 0:
        out["relances_dette"] = _relances(client, nee or depuis)
        return out                                   # il doit de l'argent : le reste ne change pas le verdict
    out["pire_delai"] = _pire_delai(client, depuis)
    out["cheque_le"] = _cheque_sans_provision(client, depuis)
    out["relances_an"] = _relances(client, depuis)
    out["retour"] = _commande_retournee(client, depuis)
    return out


GROUPES_DELAI_LONG = ("Compte Pro", "Pro Grand Rayon", "Quincaillerie", "Technicien")


def delai_long(type_client: str | None, groupe: str | None, groupes_longs=GROUPES_DELAI_LONG) -> bool:
    """Ce client a-t-il droit au délai long (90 jours) ? Une société (fiche « Company ») paie sur facture ; un client
    pro aussi — « les comptes pro, donne-leur 90 jours, ce sont mes clients » (05/12/2026). PURE."""
    return type_client == "Company" or bool(groupe and groupe in tuple(groupes_longs or ()))


def jours_toleres(client: str, cfg: dict | None = None) -> int:
    """Au-delà de combien de jours un règlement est « trop long » pour ce client : 60, ou 90 pour une société ou un
    client pro (groupes du réglage « Groupes au délai long »)."""
    cfg = cfg or {}
    type_client, groupe = frappe.db.get_value("Customer", client, ["customer_type", "customer_group"]) or (None, None)
    groupes = cfg.get("groupes_delai_long_liste")
    if delai_long(type_client, groupe, GROUPES_DELAI_LONG if groupes is None else groupes):
        return int(flt(cfg.get("jours_retard_societes")) or JOURS_RETARD_SOCIETES)
    return int(flt(cfg.get("jours_retard")) or JOURS_RETARD)


def etat_detaille(client: str | None, cfg: dict | None = None) -> tuple[dict, dict, int]:
    """(verdict, faits lus, jours tolérés) — pour le badge de paiement (badges_client). Ne lève jamais."""
    vide = {"niveau": OK, "raison": "", "dette": 0.0}
    if not client:
        return vide, {}, JOURS_RETARD
    cfg = cfg or {}
    try:
        jours = jours_toleres(client, cfg)
        lus = faits(client)
        return juger(lus, flt(cfg.get("seuil_dette")) or SEUIL_DETTE, jours), lus, jours
    except Exception:
        frappe.log_error(title="Fiabilité de paiement : contrôle en panne", message=frappe.get_traceback())
        return vide, {}, JOURS_RETARD


def etat(client: str | None, cfg: dict | None = None) -> dict:
    """Le verdict pour ce client. Ne lève jamais : en cas de panne, « ok » et une ligne au journal des erreurs."""
    return etat_detaille(client, cfg)[0]


def est_direction(utilisateur: str | None = None) -> bool:
    utilisateur = utilisateur or frappe.session.user
    return utilisateur == "Administrator" or "System Manager" in frappe.get_roles(utilisateur)
