"""Preuves de règlement pour la prime, sans inférence depuis un échéancier.

Lecture seule, distincte du suivi de dette et des délais bancaires. Un montant de
facture ne se duplique jamais entre commandes. Les cas non attribuables restent
à vérifier ; le calcul de prime décide ensuite de la fraction encore en attente.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import json
import re

import frappe
from frappe.utils import getdate

from customization_app.politique_paiement import COMPTES_DETTE, PORTEFEUILLES, est_papier

EPS = Decimal("0.001")
ZERO = Decimal(0)
NUMERO_COMMANDE = re.compile(r"SAL-ORD-\d{4}-\d+")
RETENUE = "Retenue a la source vente"
IGNORES = ("Dette non payée", "Perte de paiement")
COMPTE_ARAMEX = "Livraison Aramex - A&S"


def _d(value):
    try:
        n = Decimal(str(value or 0))
        return n if n.is_finite() else ZERO
    except (InvalidOperation, ValueError, TypeError):
        return ZERO


def _jour(value):
    if not value:
        return None
    try:
        return str(getdate(value))
    except (ValueError, TypeError):
        return None


def _preuve(m):
    p = {k: m.get(k) for k in ("doctype", "piece", "ligne", "reference_doctype", "reference_name",
                             "mode", "compte", "date_comptable", "date_piece", "source_piece",
                             "date_encaissement", "origine_reception", "source_date_reception", "note_reception",
                             "ventilation") if m.get(k)}
    for k in ("date_comptable", "date_piece", "date_encaissement"):
        if k in p:
            p[k] = _jour(p[k])
    return p


def _stabiliser(result):
    """Ordre reproductible des justificatifs, y compris pour l'empreinte d'un arrêté."""
    for e in result.values():
        for champ in ("reglements", "regularisations", "dettes"):
            e.get(champ, []).sort(key=lambda m: (m["jour"], m["preuve"].get("piece", ""),
                                        m["preuve"].get("ligne", ""), m["type"]))
        for d in e["a_verifier"]:
            d["preuves"].sort(key=lambda p: json.dumps(p, sort_keys=True, default=str))
        e["a_verifier"].sort(key=lambda d: (d["code"], json.dumps(d, sort_keys=True, default=str)))
    return {c: result[c] for c in sorted(result)}


def _cibles(m, commandes, factures):
    """Une affectation explicite ou une facture à commande unique ; aucune règle de montant."""
    dt, ref = m.get("reference_doctype"), m.get("reference_name")
    if dt == "Sales Order":
        # La référence courante est plus précise que le champ d'origine global,
        # qui survit aux redistributions et peut désigner une autre commande.
        return ([ref] if ref in commandes else []), None
    facture = factures.get(ref) or {}
    choix = sorted(set(facture.get("commandes") or []))
    concernees = [c for c in choix if c in commandes]
    if m.get("erreur_ventilation"):
        return concernees, m["erreur_ventilation"]
    if m.get("cible_facture"):
        return ([m["cible_facture"]] if m["cible_facture"] in concernees else []), None
    if len(choix) == 1:
        return concernees, None
    if facture.get("erreurs"):
        return concernees, "facture_non_ventilable"
    source = m.get("source")
    mentions = set(NUMERO_COMMANDE.findall(m.get("remarque") or "")) & set(choix)
    if source and source in choix:
        return ([source] if source in commandes else []), None
    if len(mentions) == 1:
        return [c for c in mentions if c in commandes], None
    return concernees, "facture_multi_commandes" if choix else "facture_sans_commande"


def repartir(commandes, mouvements, factures=None, echeanciers=()):
    """PURE. Retourne preuves, régularisations et diagnostics par commande.

    ``mouvements`` contient une ligne d'affectation comptable avec son montant,
    sa devise et, lorsqu'elle est connue, sa date de réception. ``montant_piece``
    borne les affectations d'une PE. La création initiale du chèque/traite prouve
    sa réception ; ni son échéance ni la création de sa copie bancaire ne la déplacent.
    Les diagnostics multi-commandes portent montant=None : leur montant source
    est informatif et n'est pas une dette imputée à chaque commande.
    """
    factures = factures or {}
    out = {c: {"reglements": [], "regularisations": [], "dettes": [], "a_verifier": [], "fiable": True,
               "reconnaissance_bloquee": False} for c in commandes}
    libelles = {
        "facture_multi_commandes": "Règlement de facture à affecter précisément aux commandes.",
        "facture_sans_commande": "Règlement de facture sans commande identifiable.",
        "facture_non_ventilable": "Lignes de facture à rapprocher des commandes avant répartition.",
        "affectation_facture_excessive": "Affectations de règlement supérieures au montant de la facture.",
        "affectation_contradictoire": "Affectation du règlement contradictoire avec la facture.",
        "client_incoherent": "Le client du règlement ne correspond pas à la commande.",
        "devise_incoherente": "Devise du règlement à rapprocher de la commande.",
        "date_reception_inconnue": "Date de réception du règlement à vérifier.",
        "instrument_duplique": "Plusieurs paiements actifs portent le même chèque ou la même traite.",
        "origine_reception_introuvable": "Encaissement enregistré ; date de création initiale du chèque ou de la traite à retrouver.",
        "montant_invalide": "Montant comptable du règlement à vérifier.",
        "affectations_excessives": "Affectations supérieures au montant de la pièce.",
        "remboursement": "Remboursement lié : solde net et règlement à vérifier.",
        "avoir": "Avoir utilisé : rapprochement nécessaire avec les retours.",
        "echeancier_sans_preuve": "Montant d'échéancier sans pièce de règlement rapprochée.",
    }

    def signaler(cs, code, m=None, montant=None, bloque=False):
        preuve = _preuve(m or {})
        if m and m.get("montant") is not None:
            preuve["montant_source"] = float(_d(m["montant"]))
        for c in cs:
            if c not in out:
                continue
            diagnostic = {"code": code, "motif": libelles[code], "montant": montant,
                          "preuves": [preuve] if preuve else []}
            if diagnostic not in out[c]["a_verifier"]:
                out[c]["a_verifier"].append(diagnostic)
            out[c]["fiable"] = False
            out[c]["reconnaissance_bloquee"] |= bloque

    # Une ligne SQL répétée ne devient pas un second règlement.
    uniques = {}
    for i, m in enumerate(mouvements or []):
        cle = (m.get("doctype"), m.get("piece"), m.get("ligne") or str(i))
        uniques.setdefault(cle, dict(m))
    groupes = defaultdict(list)
    for m in uniques.values():
        groupes[m.get("doctype"), m.get("piece")].append(m)
    exclus = set()
    for cle, rows in groupes.items():
        if cle[0] != "Payment Entry":
            continue
        plafonds = [_d(m["montant_piece"]) for m in rows if m.get("montant_piece") is not None]
        if plafonds and sum((max(ZERO, _d(m.get("montant"))) for m in rows), ZERO) > min(plafonds) + EPS:
            exclus.add(cle)
            for m in rows:
                cs, _ = _cibles(m, commandes, factures)
                signaler(cs, "affectations_excessives", m)

    from customization_app.affectations_factures_prime import ventiler
    repartis = ventiler([m for m in uniques.values() if (m.get("doctype"), m.get("piece")) not in exclus], factures)
    for m in sorted(repartis, key=lambda x: (str(x.get("jour") or ""), str(x.get("piece") or ""), str(x.get("ligne") or ""))):
        cs, erreur = _cibles(m, commandes, factures)
        if (m.get("doctype"), m.get("piece")) in exclus:
            continue
        if erreur:
            signaler(cs, erreur, m)
            continue
        if not cs:
            continue
        if m.get("erreur_cycle"):
            signaler(cs, m["erreur_cycle"], m, float(_d(m.get("montant"))),
                     bloque=m["erreur_cycle"] == "instrument_duplique")
            continue
        c = cs[0]
        facture = factures.get(m.get("reference_name")) if m.get("reference_doctype") == "Sales Invoice" else None
        if (m.get("client") != commandes[c].get("customer")
                or (facture and facture.get("customer") != commandes[c].get("customer"))):
            signaler(cs, "client_incoherent", m)
            continue
        if not m.get("devise") or m["devise"] != commandes[c].get("currency"):
            signaler(cs, "devise_incoherente", m)
            continue
        try:
            montant = Decimal(str(m.get("montant")))
            if not montant.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError, TypeError):
            signaler(cs, "montant_invalide", m)
            continue
        if m.get("type") == "remboursement" or montant < 0:
            signaler(cs, "remboursement", m, float(abs(montant)), bloque=True)
            continue
        if not montant:
            continue
        if m.get("type") == "avoir":
            signaler(cs, "avoir", m, float(montant))
            continue
        jour = _jour(m.get("jour"))
        if not jour:
            signaler(cs, "date_reception_inconnue", m, float(montant))
            continue
        preuve = _preuve(m)
        preuve["date_reception"] = jour
        ligne = {"jour": jour, "montant": float(montant), "type": m.get("type") or "autre", "preuve": preuve}
        if m.get("montant_couvert") is not None:
            ligne["montant_couvert"] = float(m["montant_couvert"])
        champ = "dettes" if ligne["type"] == "dette_aramex" else "regularisations" if ligne["type"] in ("retenue_source", "compensation") else "reglements"
        if champ == "dettes":
            preuve.pop("date_reception", None)
            ligne["libelle"] = "Dette chez Aramex — non comptée dans la prime"
        out[c][champ].append(ligne)

    # L'échéancier n'ajoute jamais un montant ni une date. Un excédent non étayé
    # est seulement un signal de rapprochement, même si sa date est déjà passée.
    par_mode = defaultdict(Decimal)
    for c, e in out.items():
        for m in e["reglements"] + e["regularisations"] + e["dettes"]:
            par_mode[c, m["preuve"].get("mode") or ""] += _d(m.get("montant_couvert", m["montant"]))
    annonces = defaultdict(Decimal)
    for r in echeanciers or []:
        c, mode = r.get("parent"), r.get("mode_of_payment") or ""
        if c in out and mode not in IGNORES and mode != "Avoir client":
            annonces[c, mode] += max(ZERO, _d(r.get("payment_amount")))
    for (c, mode), montant in annonces.items():
        if sum((v for (commande, _), v in par_mode.items() if commande == c), ZERO) + EPS >= sum((v for (commande, _), v in annonces.items() if commande == c), ZERO):
            continue
        manque = montant - par_mode[c, mode]
        if manque > EPS:
            signaler([c], "echeancier_sans_preuve", {"doctype": "Sales Order", "piece": c, "mode": mode}, float(manque))
    return _stabiliser(out)


def _type(mode):
    if est_papier(mode):
        return "papier"
    return {"Espèces": "especes", "Virement": "virement", "Carte de crédit": "carte",
            RETENUE: "retenue_source", "Avoir client": "avoir"}.get(mode, "autre")


def _date_reception(row):
    """La réception suit la création initiale ; la banque est une étape distincte."""
    if est_papier(row.get("mode")):
        return _jour(row.get("date_reception") or row.get("creation"))
    return _jour(row.get("date_comptable"))


def lire(commandes, clients, depuis):
    """Lecture comptable seule, de toutes les preuves liées aux commandes demandées.

    ``depuis`` est conservé pour compatibilité : aucune borne d'ancienneté ne
    retire un acompte réel reçu plusieurs années avant sa livraison.
    """
    if not commandes:
        return {}
    commandes = tuple(set(commandes))
    clients = tuple(set(clients)) or ("",)
    orders = {r.name: dict(r) for r in frappe.get_all("Sales Order", filters={"name": ["in", list(commandes)]},
                                                   fields=["name", "customer", "currency"])}
    source = "pe.custom_source_sales_order" if frappe.db.has_column("Payment Entry", "custom_source_sales_order") else "NULL"
    reception = "pe.custom_reception_reglement_le" if frappe.db.has_column("Payment Entry", "custom_reception_reglement_le") else "NULL"
    origine = "pe.custom_reception_reglement_origine" if frappe.db.has_column("Payment Entry", "custom_reception_reglement_origine") else "NULL"
    uid = "pe.custom_source_row_uid" if frappe.db.has_column("Payment Entry", "custom_source_row_uid") else "NULL"
    pertes = tuple(frappe.get_all("Account", filters={"account_name": "Perte de non paiement"}, pluck="name")) or ("",)
    # Sélectionner la pièce par ses références, puis garder TOUTES ses lignes :
    # une sélection partielle ne doit pas masquer une affectation partagée.
    pertinente = """EXISTS (
        SELECT 1 FROM `tabPayment Entry Reference` pr WHERE pr.parent=pe.name AND (
            (pr.reference_doctype='Sales Order' AND pr.reference_name IN %(commandes)s)
            OR (pr.reference_doctype='Sales Invoice' AND EXISTS (
                SELECT 1 FROM `tabSales Invoice Item` pi WHERE pi.parent=pr.reference_name
                  AND pi.sales_order IN %(commandes)s))))"""
    rows = frappe.db.sql(f"""
        SELECT 'Payment Entry' AS doctype, pe.name AS piece, r.name AS ligne, pe.party AS client,
               pe.posting_date AS date_comptable, pe.reference_date AS date_piece,
               pe.creation, pe.company, pe.reference_no, {uid} AS source_uid, {source} AS source_sales_order,
               {reception} AS reception_conservee, {origine} AS origine_conservee,
               (SELECT account_type FROM `tabAccount` WHERE name=pe.paid_to) AS compte_type,
               pe.mode_of_payment AS mode, pe.payment_type, {source} AS source, pe.remarks AS remarque,
               IF(pe.payment_type='Receive',pe.paid_to,pe.paid_from) AS compte,
               IF(pe.payment_type='Receive',pe.paid_from_account_currency,pe.paid_to_account_currency) AS devise,
               r.reference_doctype, r.reference_name, r.allocated_amount AS montant,
               IF(pe.payment_type='Receive',pe.paid_amount,pe.received_amount) AS montant_piece
        FROM `tabPayment Entry` pe JOIN `tabPayment Entry Reference` r ON r.parent=pe.name
        WHERE pe.docstatus=1 AND pe.payment_type IN ('Receive','Pay') AND pe.party_type='Customer'
          AND pe.party IN %(clients)s AND {pertinente}
          AND r.reference_doctype IN ('Sales Order','Sales Invoice')
    """, {"clients": clients, "commandes": commandes}, as_dict=True)
    from customization_app.historique_reglements_prime import lire as lire_cycles
    cycles = lire_cycles([r for r in rows if r.payment_type == "Receive"
                          and r.compte not in set(COMPTES_DETTE) | set(pertes)])
    mouvements = []
    for r in rows:
        if r.compte == COMPTE_ARAMEX and r.payment_type == "Receive":
            r.type, r.jour = "dette_aramex", _jour(r.date_comptable)
            mouvements.append(r)
            continue
        if r.mode in IGNORES or r.compte in set(COMPTES_DETTE) | set(pertes):
            continue
        r.type = "remboursement" if r.payment_type == "Pay" else _type(r.mode)
        r.update(cycles.get(r.piece) or {})
        r.jour = _date_reception(r)
        mouvements.append(r)
    journals = frappe.db.sql("""
        SELECT 'Journal Entry' AS doctype, je.name AS piece, a.name AS ligne, a.party AS client,
               je.posting_date AS date_comptable, je.posting_date AS jour, a.account_currency AS devise,
               a.account AS compte, a.reference_type AS reference_doctype, a.reference_name,
               a.credit_in_account_currency-a.debit_in_account_currency AS montant,
               je.voucher_type, je.user_remark AS remarque
        FROM `tabJournal Entry` je JOIN `tabJournal Entry Account` a ON a.parent=je.name
        WHERE je.docstatus=1
          AND a.party_type='Customer' AND a.party IN %(clients)s
          AND ((a.reference_type='Sales Order' AND a.reference_name IN %(commandes)s)
            OR (a.reference_type='Sales Invoice' AND EXISTS (
                SELECT 1 FROM `tabSales Invoice Item` pi WHERE pi.parent=a.reference_name
                  AND pi.sales_order IN %(commandes)s)))
          AND NOT EXISTS (SELECT 1 FROM `tabJournal Entry Account` p WHERE p.parent=je.name AND p.account IN %(pertes)s)
    """, {"clients": clients, "commandes": commandes, "pertes": pertes}, as_dict=True)
    for r in journals:
        r.type = "avoir" if r.voucher_type == "Credit Note" else "compensation"
        mouvements.append(r)
    # Un dépôt de portefeuille n'est pas une nouvelle réception. Exception :
    # l'outil d'impayés enregistre un règlement de remplacement par transfert
    # explicitement lié à la pièce impayée, même si ERPNext efface son client.
    transferts = []
    if frappe.db.has_column("Payment Entry", "custom_impaye_origine"):
        transferts = frappe.db.sql(f"""
            SELECT 'Payment Entry' AS doctype, tr.name AS piece, r.name AS ligne,
                   pe.name AS source_piece, pe.party AS client, {source} AS source, pe.remarks AS remarque,
                   tr.posting_date AS date_comptable, tr.reference_date AS date_piece, tr.creation,
                   tr.company, tr.reference_no, 'Internal Transfer' AS payment_type,
                   {reception.replace('pe.', 'tr.')} AS reception_conservee,
                   {origine.replace('pe.', 'tr.')} AS origine_conservee,
                   pe.name AS impaye_origine,
                   (SELECT account_type FROM `tabAccount` WHERE name=tr.paid_to) AS compte_type,
                   tr.mode_of_payment AS mode, tr.paid_to AS compte, tr.paid_from_account_currency AS devise,
                   tr.paid_amount AS montant, tr.paid_amount AS montant_piece,
                   r.reference_doctype,r.reference_name
            FROM `tabPayment Entry` tr JOIN `tabPayment Entry` pe
              ON pe.name=tr.custom_impaye_origine
              OR (IFNULL(tr.custom_impaye_origine,'')='' AND tr.paid_to='Espèces - A&S' AND pe.name=tr.reference_no)
            JOIN `tabPayment Entry Reference` r ON r.parent=pe.name
            WHERE tr.docstatus=1 AND tr.payment_type='Internal Transfer' AND pe.docstatus=1
              AND pe.party_type='Customer' AND pe.party IN %(clients)s AND {pertinente}
              AND tr.paid_from IN %(impayes)s AND tr.paid_to NOT IN %(exclus)s
              AND r.reference_doctype IN ('Sales Order','Sales Invoice')
        """, {"clients": clients, "commandes": commandes,
              "impayes": ("Chèques sans provision - A&S", "Traite Bancaire sans provision - A&S"),
              "exclus": tuple(set(COMPTES_DETTE) | set(pertes))}, as_dict=True)
    factures = {}
    noms_factures = tuple({r.reference_name for r in mouvements + list(transferts) if r.reference_doctype == "Sales Invoice"})
    if noms_factures:
        from customization_app.affectations_factures_prime import lire_factures
        factures = lire_factures(noms_factures)
    transferts_par_piece = defaultdict(list)
    for r in transferts:
        transferts_par_piece[r.piece].append(r)
    # Une seule destination prouvée pour l'origine : le montant propre du
    # transfert lui revient. Plusieurs destinations : aucun prorata inventé.
    transferts_incertains = []
    recuperations = []
    for piece, refs in transferts_par_piece.items():
        choix, erreurs = set(), []
        # Résoudre aussi les commandes hors sélection : filtrer en amont ferait
        # paraître un paiement partagé comme attribué à la seule commande voulue.
        universe = dict(orders)
        for r in refs:
            for c in ([r.reference_name] if r.reference_doctype == "Sales Order" else
                      (factures.get(r.reference_name) or {}).get("commandes", [])):
                universe.setdefault(c, {})
            cs, erreur = _cibles(r, universe, factures)
            choix.update(cs)
            if erreur:
                erreurs.append(erreur)
        if len(choix) == 1 and not erreurs:
            r = frappe._dict(refs[0])
            r.reference_doctype, r.reference_name = "Sales Order", next(iter(choix))
            r.source = r.reference_name
            r.ligne = "regularisation:" + piece
            r.type = _type(r.mode)
            recuperations.append(r)
        else:
            transferts_incertains.append((refs[0], choix))
    cycles_recuperations = lire_cycles(recuperations)
    for r in recuperations:
        r.update(cycles_recuperations.get(r.piece) or {})
        r.jour = _date_reception(r)
        mouvements.append(r)
    echeanciers = frappe.db.sql("""SELECT parent,mode_of_payment,payment_amount FROM `tabPayment Schedule`
        WHERE parenttype='Sales Order' AND parent IN %s""", (commandes,), as_dict=True)
    result = repartir(orders, mouvements, factures, echeanciers)
    for r, choix in transferts_incertains:
        preuve = dict(_preuve(r), montant_source=float(_d(r.montant)))
        for c in choix & set(result):
            result[c]["fiable"] = False
            result[c]["a_verifier"].append({"code": "regularisation_impaye_multi_commandes", "montant": None,
                "motif": "Règlement d'impayé à affecter précisément aux commandes.", "preuves": [preuve]})
    return _stabiliser(result)
