"""Pertes comptables attribuables aux commandes, sans décision sur les primes.

Lecture seule : ni seuil, ni déduction, ni interprétation du motif. Les crédits
du compte de perte restent négatifs. Les sources sans attribution démontrable
ne sont pas inventées ; les montants attribués ne dépassent jamais le grand livre.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import re

import frappe
from frappe.utils import getdate

from customization_app.affectations_factures_prime import repartir_montant


COMPTE_PERTE = "Perte de non paiement"
COMPTE_ECONOMIQ = "Economiq Aqua Solution - A&S"
MARQUE_ECONOMIQ = re.compile(r"^Écart compte Economiq — (\S+)(?: — |$)")
UNITE = Decimal("0.001")
ZERO = Decimal(0)
HORS_COMMANDE = "__hors_commande__"


def _d(value):
    try:
        value = Decimal(str(value or 0))
        return value if value.is_finite() else ZERO
    except (InvalidOperation, ValueError, TypeError):
        return ZERO


def _montant(value):
    return _d(value).quantize(UNITE)


def _partager(montant, poids):
    montant = _montant(montant)
    signe = -1 if montant < 0 else 1
    return {k: v * signe for k, v in repartir_montant(abs(montant), poids).items()}


def _reference(ligne, montant, origine, motif, client=None, source=None):
    return {
        "reference_doctype": ligne.get("reference_doctype") or ligne.get("reference_type"),
        "reference_name": ligne.get("reference_name"),
        "montant": montant,
        "ligne_source": source or ligne.get("name"),
        "origine": origine,
        "motif": motif or "",
        "client": client,
    }


def _references_paiement(doc, montant, origine, motif, source=None, direct=False):
    """Respecte les références et la part non affectée, sans dupliquer la pièce."""
    refs = {r["name"]: r for r in doc.get("references") or []
            if r.get("name") and _d(r.get("allocated_amount")) > 0}
    poids = {nom: _d(r["allocated_amount"]) for nom, r in refs.items()}
    affecte = sum(poids.values(), ZERO)
    if not affecte:
        return []
    non_affecte = max(_d(doc.get("unallocated_amount")), ZERO)
    if non_affecte:
        poids[HORS_COMMANDE] = non_affecte
    if direct:
        # Une perte partiellement affectée ne revient pas tout entière à la
        # seule référence connue. La devise partie est convertie en devise GL.
        taux = _d(doc.get("source_exchange_rate") if doc.get("payment_type") == "Receive"
                  else doc.get("target_exchange_rate")) or Decimal(1)
        disponible = (affecte + non_affecte) * taux
        montant = min(abs(_d(montant)), disponible) * (-1 if _d(montant) < 0 else 1)
    parts = _partager(montant, poids)
    return [_reference(r, parts[nom], origine, motif, doc.get("party"), source)
            for nom, r in refs.items() if parts.get(nom)]


def _journal_natif(doc, debit, credit):
    lignes = [r for r in doc.get("accounts") or [] if r.get("party_type") == "Customer"
              and r.get("reference_type") in ("Sales Order", "Sales Invoice")
              and r.get("reference_name") and _montant(_d(r.get("credit")) - _d(r.get("debit")))]
    if not lignes:
        return []
    total = sum((_montant(_d(r.get("credit")) - _d(r.get("debit"))) for r in lignes), ZERO)
    cibles = {(r["reference_type"], r["reference_name"]) for r in lignes}
    if total != debit - credit and len(cibles) != 1:
        # Une écriture mêlant règlement et perte sur plusieurs clients ne
        # permet pas d'attribuer la perte au prorata des crédits clients.
        return []
    montants = {r["name"]: _montant(_d(r.get("credit")) - _d(r.get("debit"))) for r in lignes}
    for signe, plafond in ((1, debit), (-1, credit)):
        poids = {nom: abs(v) for nom, v in montants.items() if v * signe > 0}
        if sum(poids.values(), ZERO) > plafond:
            parts = _partager(plafond * signe, poids)
            montants.update({nom: parts.get(nom, ZERO) for nom in poids})
    return [_reference(r, montants[r["name"]], "journal_client",
                       r.get("user_remark") or doc.get("user_remark") or doc.get("cheque_no"), r.get("party"))
            for r in lignes if montants.get(r["name"])]


def _economiq(doc, debit, credit):
    out = []
    for r in doc.get("accounts") or []:
        if r.get("account") != COMPTE_ECONOMIQ:
            continue
        match = MARQUE_ECONOMIQ.match((r.get("user_remark") or "").strip())
        if match:
            out.append(_reference(dict(r, reference_type="Sales Order", reference_name=match.group(1)),
                                  _montant(_d(r.get("credit")) - _d(r.get("debit"))),
                                  "ecart_economiq", r.get("user_remark")))
    # La convention de l'outil porte une ligne par commande ; toute différence
    # avec la charge réellement comptabilisée interdit cette attribution.
    return out if sum((r["montant"] for r in out), ZERO) == debit - credit else []


def _tpe(rows, paiements):
    out, vus = [], set()
    for r in rows:
        if not r.get("name") or r["name"] in vus:
            continue
        vus.add(r["name"])
        if not r.get("ecart_accepte") or r.get("etat") != "Montant différent":
            continue
        ecart = _montant(r.get("ecart_montant"))
        if ecart != _montant(_d(r.get("montant")) - _d(r.get("montant_erp"))):
            continue
        pe = paiements.get(r.get("paiement")) or {}
        if pe.get("docstatus") != 1 or pe.get("party_type") != "Customer" or pe.get("payment_type") != "Receive":
            continue
        if _montant(pe.get("paid_amount")) != _montant(r.get("montant_erp")):
            continue
        out.extend(_references_paiement(pe, -ecart, "ecart_tpe", r.get("ecart_motif"), source=r.get("name")))
    return out


def _commandes_reference(r, factures, commandes):
    dt, nom = r.get("reference_doctype"), r.get("reference_name")
    if dt == "Sales Order":
        poids = {nom: Decimal(1)}
    elif dt == "Sales Invoice":
        f = factures.get(nom) or {}
        if r.get("client") and f.get("customer") and r["client"] != f["customer"]:
            return {}
        choix = list(dict.fromkeys(f.get("commandes") or []))
        if len(choix) == 1:
            # Une facture G-Auto conserve son rattachement explicite même si
            # ses articles/prix diffèrent de la commande d'origine.
            poids = {choix[0]: Decimal(1)}
        elif len(choix) > 1 and not f.get("erreurs") and f.get("poids"):
            poids = f["poids"]
        else:
            return {}
    else:
        return {}
    parts = _partager(r["montant"], poids)
    return {c: m for c, m in parts.items() if c in commandes and m
            and (not r.get("client") or r["client"] == commandes[c].get("customer"))}


def repartir(ecritures, pieces, factures, commandes, tpe=None, paiements=None, comptes=()):
    """PURE. Événements signés, identifiés par pièce/ligne/commande, sans seuil."""
    out = {}
    tpe, paiements = tpe or {}, paiements or {}
    vus = set()
    for g in ecritures:
        cle = (g.get("voucher_type"), g.get("voucher_no"))
        if cle in vus:
            continue
        vus.add(cle)
        doc = pieces.get(cle) or {}
        if doc.get("docstatus") != 1:
            continue
        debit, credit = _montant(g.get("debit")), _montant(g.get("credit"))
        if not debit and not credit:
            continue
        if cle[0] == "Payment Entry":
            if doc.get("party_type") != "Customer":
                continue
            direct = doc.get("paid_to") in comptes or doc.get("paid_from") in comptes
            refs = _references_paiement(doc, debit - credit, "paiement_perte" if direct else "paiement_ecart",
                                       doc.get("remarks"), direct=direct)
        elif cle[0] == "Journal Entry":
            if cle[1] in tpe:
                refs = _tpe(tpe[cle[1]], paiements)
            elif any(r.get("account") == COMPTE_ECONOMIQ and MARQUE_ECONOMIQ.match((r.get("user_remark") or "").strip())
                     for r in doc.get("accounts") or []):
                refs = _economiq(doc, debit, credit)
            else:
                refs = _journal_natif(doc, debit, credit)
        else:
            continue
        # Plafonds séparés : une reprise ne doit pas servir à masquer une
        # attribution de perte supérieure aux débits réellement comptabilisés.
        if (sum((max(_d(r["montant"]), ZERO) for r in refs), ZERO) > debit
                or sum((max(-_d(r["montant"]), ZERO) for r in refs), ZERO) > credit):
            continue
        for r in refs:
            if not r.get("ligne_source"):
                continue
            for commande, montant in _commandes_reference(r, factures, commandes).items():
                identite = (*cle, r["ligne_source"], commande)
                e = out.setdefault(identite, {
                    "commande": commande, "montant": ZERO, "jour": str(g["posting_date"])[:10],
                    "piece": cle[1], "piece_type": cle[0], "ligne_source": r["ligne_source"],
                    "origine": r["origine"], "motif": r["motif"],
                })
                e["montant"] += montant
    return [dict(e, montant=float(e["montant"])) for _, e in sorted(out.items(), key=lambda item:
            (item[1]["jour"], item[0])) if e["montant"]]


def lire(debut, fin):
    """Lit les pertes validées de la période ; aucune écriture ni décision."""
    debut, fin = str(getdate(debut)), str(getdate(fin))
    if debut > fin:
        return []
    comptes = tuple(frappe.get_all("Account", filters={"account_name": COMPTE_PERTE}, pluck="name"))
    if not comptes:
        return []
    ecritures = frappe.db.sql("""
        SELECT voucher_type, voucher_no, posting_date, SUM(debit) AS debit, SUM(credit) AS credit
        FROM `tabGL Entry`
        WHERE account IN %(comptes)s AND is_cancelled=0
          AND posting_date BETWEEN %(debut)s AND %(fin)s
          AND voucher_type IN ('Payment Entry', 'Journal Entry')
        GROUP BY voucher_type, voucher_no, posting_date
        ORDER BY posting_date, voucher_type, voucher_no
    """, {"comptes": comptes, "debut": debut, "fin": fin}, as_dict=True)
    pieces = {(g.voucher_type, g.voucher_no): frappe.get_doc(g.voucher_type, g.voucher_no).as_dict() for g in ecritures}
    noms_je = tuple(g.voucher_no for g in ecritures if g.voucher_type == "Journal Entry")
    tpe = defaultdict(list)
    if (noms_je and frappe.db.table_exists("BRS Remise TPE")
            and frappe.db.table_exists("BRS Remise TPE Transaction")):
        for r in frappe.db.sql("""
            SELECT r.ecriture, t.name, t.paiement, t.etat, t.ecart_accepte,
                   t.ecart_montant, t.montant, t.montant_erp, t.ecart_motif
            FROM `tabBRS Remise TPE` r
            JOIN `tabBRS Remise TPE Transaction` t ON t.parent=r.name
            WHERE r.ecriture IN %(pieces)s
            ORDER BY r.ecriture, t.idx, t.name
        """, {"pieces": noms_je}, as_dict=True):
            tpe[r.ecriture].append(r)
    paiements = {nom: frappe.get_doc("Payment Entry", nom).as_dict()
                 for nom in {r.get("paiement") for rows in tpe.values() for r in rows if r.get("paiement")}}
    noms_factures, noms_commandes = set(), set()
    for doc in list(pieces.values()) + list(paiements.values()):
        for r in list(doc.get("references") or []) + list(doc.get("accounts") or []):
            dt, nom = r.get("reference_doctype") or r.get("reference_type"), r.get("reference_name")
            if dt == "Sales Invoice" and nom:
                noms_factures.add(nom)
            elif dt == "Sales Order" and nom:
                noms_commandes.add(nom)
            if r.get("account") == COMPTE_ECONOMIQ:
                match = MARQUE_ECONOMIQ.match((r.get("user_remark") or "").strip())
                if match:
                    noms_commandes.add(match.group(1))
    from customization_app.affectations_factures_prime import lire_factures
    factures = lire_factures(tuple(sorted(noms_factures))) if noms_factures else {}
    for f in factures.values():
        noms_commandes.update(f.get("commandes") or [])
    commandes = {r.name: r for r in frappe.get_all("Sales Order",
                 filters={"name": ["in", sorted(noms_commandes)]}, fields=["name", "customer"])} if noms_commandes else {}
    return repartir(ecritures, pieces, factures, commandes, tpe, paiements, comptes)
