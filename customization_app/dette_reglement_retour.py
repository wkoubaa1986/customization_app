"""Imputer un avoir de retour sur les dettes, sans réenregistrer les ventes.

Comme perte_dette, remplacer les pièces par annulation et copie. Conserver la
pièce annulée pour l’audit et pour défaire. Les avances d’une facture peuvent être
déliées par ERPNext, mais son solde et son statut doivent rester identiques.
"""
import hashlib
import hmac
import json
from collections import defaultdict

import frappe
from frappe.utils import flt, now_datetime, nowdate
from frappe.utils.verified_command import get_secret

from customization_app import avoir_client as AC, avoir_retour as A, perte_dette as P

dt = A._millimes
TRACE = "Règlement retour v1 "
INCOHERENT = "La dette ou son échéancier a changé. Vérifiez les pièces avant de continuer."
MODIFIE = "Une pièce ou une échéance du règlement a changé. Annulation automatique impossible."


def verrou_client(client):
    frappe.db.get_value("Customer", client, "name", for_update=True)


def _verifier(condition, message=INCOHERENT):
    if not condition:
        frappe.throw(message)


def _json(objet):
    return json.dumps(objet, ensure_ascii=False, default=str, sort_keys=True, separators=(",", ":"))


def _signature(texte):
    return hmac.digest(get_secret().encode(), (TRACE + texte).encode(), "sha256").hex()


def lire_trace(remarque):
    """La contrepartie de l’avoir porte les numéros exacts des pièces de ce geste.
    Champ non imprimé et non copié. Ne jamais annuler à partir d’une remarque libre."""
    if not (remarque or "").startswith(TRACE):
        return None
    signature, _, texte = remarque[len(TRACE):].partition(" ")
    if not hmac.compare_digest(signature.encode(), _signature(texte).encode()):
        return None
    return json.loads(texte)


def proteger(doc, method=None):
    """Hook d'annulation : l'avoir annulé seul, à la main, laisserait la dette diminuée."""
    from customization_app.remise_retour import proteger_avoir
    proteger_avoir(doc)
    if not doc.flags.reglement_defait and any(lire_trace(l.user_remark) for l in doc.accounts):
        frappe.throw("Cet avoir règle un retour et ses dettes ensemble. La direction l’annule avec le bouton "
                     "« Annuler ce règlement », en haut de l’écriture %s." % doc.name)


def trace_du_reglement(nom):
    je = frappe.get_doc("Journal Entry", nom, for_update=True)
    trace = lire_trace(je.accounts[1].user_remark) if len(je.accounts) == 2 else None
    _verifier(je.docstatus == 1 and trace and nom in trace["parts"],
              "Ce règlement est déjà annulé ou sa trace est introuvable.")
    return trace


def _affectations(references):
    sommes = defaultdict(float)
    for r in references:
        _verifier(r.reference_doctype in ("Sales Order", "Sales Invoice") and r.reference_name
                  and dt(r.allocated_amount) > 0)
        sommes[r.reference_doctype, r.reference_name] += flt(r.allocated_amount)
    return {k: dt(v) for k, v in sommes.items()}


def _verifier_piece(pe, client, societe, statut=1):
    _verifier(pe.docstatus == statut and pe.company == societe and pe.party == client
              and pe.payment_type == "Receive" and pe.party_type == "Customer"
              and pe.paid_to == P.COMPTE_DETTE and pe.mode_of_payment == AC.MODE_DETTE
              and pe.paid_from == AC.RECEIVABLE_ACCOUNT and pe.paid_from_account_currency == "TND"
              and pe.paid_to_account_currency == "TND" and not pe.deductions
              and dt(pe.paid_amount) == dt(pe.received_amount) == dt(sum(_affectations(pe.references).values())))


def _diminuer(copie, diminutions):
    """Réduire les allocations visées. Le hook paiement_references fusionne les doublons
    de facture lors de l’insertion. Les autres factures gardent exactement leur part."""
    reste = dict(diminutions)
    lignes = []
    for r in copie.references:
        cle = r.reference_doctype, r.reference_name
        pris = min(reste.get(cle, 0), dt(r.allocated_amount))
        reste[cle] = dt(reste.get(cle, 0) - pris)
        r.allocated_amount = dt(r.allocated_amount - pris)
        if r.allocated_amount:
            r.idx = len(lignes) + 1
            lignes.append(r)
    _verifier(not any(reste.values()))
    copie.set("references", lignes)
    copie.paid_amount = copie.received_amount = dt(copie.paid_amount - sum(diminutions.values()))
    _verifier(copie.paid_amount == dt(sum(_affectations(lignes).values())))
    return copie.paid_amount


def _source(pe):
    """Le lien stable prime. Un reliquat posé directement sur facture peut n’avoir
    aucune échéance de commande. Ne pas l’inventer sur une des ventes du mois."""
    refs = {r.reference_name for r in pe.references if r.reference_doctype == "Sales Order"}
    nom = pe.custom_source_sales_order
    if not nom and len(refs) == 1:
        nom = next(iter(refs))
    if not nom and pe.reference_no:
        nom = frappe.db.get_value("Sales Order", pe.reference_no.strip(), "name", for_update=True)
    if not nom:
        _verifier(not refs and not pe.custom_source_row_uid)
        return None, None
    so = frappe.get_doc("Sales Order", nom, for_update=True)
    _verifier(so.customer == pe.party and so.company == pe.company and so.docstatus == 1
              and so.currency == "TND" and (not refs or refs == {nom}))
    ligne, raison = P.ligne_a_suivre(so.payment_schedule, pe.custom_source_row_uid, pe.paid_amount, AC.MODE_DETTE)
    _verifier(ligne and dt(ligne.payment_amount) == dt(pe.paid_amount),
              "%s · %s" % (nom, raison or INCOHERENT))
    return so, ligne


def _lier(piece, ligne):
    piece.custom_source_sales_order = ligne.parent
    piece.custom_source_row_uid = ligne.custom_row_uid
    piece.custom_source_fingerprint = P.empreinte(
        ligne.payment_amount, ligne.mode_of_payment, ligne.custom_banque,
        ligne.get("custom__n_chèque__transaction"), ligne.due_date)


def _total(commande):
    return dt(sum(flt(r.payment_amount) for r in commande.payment_schedule))


def _montants(montant, portion):
    return dict(payment_amount=montant, base_payment_amount=montant, outstanding=montant,
                base_outstanding=montant, invoice_portion=portion)


def _actualiser(so, total):
    # Refuser une sauvegarde concurrente de l’ancien échéancier, sans déclencher le
    # script de régénération (qui pourrait annuler une facture).
    frappe.db.set_value("Sales Order", so.name, "modified", now_datetime())
    _verifier(_total(frappe.get_doc("Sales Order", so.name, for_update=True)) == total)


def _echeancier(so, ligne, montant, reliquat, utilisation):
    if not ligne:
        return None
    total = _total(so)
    plan = AC.plan_application_avoir(so.payment_schedule, so.payment_schedule.index(ligne), montant, so.transaction_date)
    avant = {k: ligne.get(k) for k in ("payment_amount", "base_payment_amount", "invoice_portion", "outstanding",
                                        "base_outstanding", "mode_of_payment", "custom_row_uid")}
    uid = ligne.custom_row_uid or frappe.generate_hash(length=12)
    if plan["supprimer_ligne"]:
        _verifier(not reliquat)
        ligne.db_set(dict(mode_of_payment=AC.MODE_AVOIR, custom_row_uid=uid))
        nouvelle = ligne
    else:
        _verifier(reliquat and plan["nouveau_montant_ligne"] == dt(reliquat.paid_amount))
        ligne.db_set(dict(custom_row_uid=uid, **_montants(reliquat.paid_amount, plan["nouvelle_portion_ligne"])))
        _lier(reliquat, ligne)
        ajout = plan["ligne_avoir"]
        ajout.update(_montants(montant, ajout["invoice_portion"]))
        ajout.update(custom_row_uid=frappe.generate_hash(length=12), docstatus=1,
                     idx=max(r.idx for r in so.payment_schedule) + 1)
        nouvelle = so.append("payment_schedule", ajout)
        nouvelle.db_insert()
    _lier(utilisation, nouvelle)
    _actualiser(so, total)
    return dict(commande=so.name, ligne=ligne.name, avoir=nouvelle.name, avant=avant)


def _utilisation(pe, diminutions, journal, commande, cette_vente):
    """Même écriture que « Generation payement », avec les destinations réelles de la dette."""
    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Credit Note"
    je.company = pe.company
    je.posting_date = je.cheque_date = nowdate()
    je.mode_of_payment = AC.MODE_AVOIR
    je.is_opening = "No"
    je.cheque_no = "Avoir client " + journal
    je.user_remark = "Avoir client %s utilisé sur la dette %s" % (journal, pe.name)
    client = dict(account=AC.RECEIVABLE_ACCOUNT, party_type="Customer", party=pe.party)
    je.append("accounts", dict(client, debit_in_account_currency=dt(sum(diminutions.values()))))
    for (doctype, nom), montant in diminutions.items():
        je.append("accounts", dict(client, reference_type=doctype, reference_name=nom,
                                    credit_in_account_currency=montant,
                                    user_remark=A.PREFIXE_IMPUTATION + commande if nom in cette_vente else None,
                                    is_advance="Yes" if doctype == "Sales Order" else "No"))
    return je


def _annuler(doc):
    doc.flags.ignore_permissions = True
    doc.cancel()


def _soumettre(doc):
    doc.flags.ignore_permissions = True
    doc.insert(ignore_permissions=True)
    doc.submit()


def _emettre(pe, attendues):
    _soumettre(pe)
    _verifier_piece(pe, pe.party, pe.company)
    _verifier(_affectations(pe.references) == attendues)
    return pe.name


def _remplacer(pe, details, journal, commande):
    avant = _affectations(pe.references)
    baisses = {}
    for d in details:
        cles = [k for k in avant if k[1] == d["document"]]
        _verifier(len(cles) == 1)
        cle = cles[0]
        _verifier(avant[cle] == d["avant"] and 0 < d["diminution"] <= avant[cle])
        baisses[cle] = d["diminution"]
    montant = dt(sum(baisses.values()))
    so, ligne = _source(pe)
    copie = frappe.copy_doc(pe)
    reliquat = copie if _diminuer(copie, baisses) else None
    cette_vente = {d["document"] for d in details if d["cette_vente"]}
    utilisation = _utilisation(pe, baisses, journal, commande, cette_vente)
    _annuler(pe)
    echeance = _echeancier(so, ligne, montant, reliquat, utilisation)
    if reliquat:
        _emettre(reliquat, _affectations(reliquat.references))
    _soumettre(utilisation)
    _verifier(utilisation.docstatus == 1 and dt(utilisation.total_credit) == montant)
    return dict(origine=pe.name, reliquat=reliquat.name if reliquat else None, utilisation=utilisation.name,
                echeance=echeance, montant=montant)


def _soldes(factures):
    if not factures:
        return {}
    etats = {r.name: r for r in frappe.db.sql("""
        SELECT name, docstatus, status, outstanding_amount, grand_total, posting_date, custom_numero_facture
        FROM `tabSales Invoice` WHERE name IN %s ORDER BY name FOR UPDATE
    """, (tuple(factures),), as_dict=True)}
    _verifier(etats.keys() == set(factures) and all(f.docstatus == 1 for f in etats.values()))
    return etats


def _controler_factures(avant):
    apres = _soldes(avant)
    for nom, f in avant.items():
        g = apres[nom]
        _verifier(all(f[k] == g[k] for k in ("status", "grand_total", "posting_date", "custom_numero_facture"))
                  and abs(dt(f.outstanding_amount - g.outstanding_amount)) <= 0.005,
                  "Le statut ou le solde de la facture %s a changé. Règlement annulé." % nom)


def _grand_livre(pieces):
    if not pieces:
        return 0
    return dt(sum(flt(r[0]) for r in frappe.db.sql("""
        SELECT debit-credit FROM `tabGL Entry` WHERE voucher_type='Payment Entry' AND voucher_no IN %s
        AND account=%s AND is_cancelled=0 FOR UPDATE
    """, (tuple(pieces), P.COMPTE_DETTE))))


def _documents(pieces, factures):
    noms = {f["name"] for f in factures}
    for pe in pieces:
        noms.update(r.reference_name for r in pe.references if r.reference_doctype == "Sales Invoice")
    return _soldes(noms)


def _empreinte(mouvements):
    """Refuser aussi un reliquat encaissé ou une imputation déplacée sur facture entre-temps."""
    etat = []
    for m in mouvements:
        for type_piece, nom, statut in (("Payment Entry", m["origine"], 2), ("Payment Entry", m["reliquat"], 1),
                                        ("Journal Entry", m["utilisation"], 1)):
            if not nom:
                continue
            doc = frappe.get_doc(type_piece, nom, for_update=True)
            _verifier(doc.docstatus == statut, MODIFIE)
            etat.append([nom, doc.modified, doc.custom_source_sales_order, doc.custom_source_row_uid,
                         doc.custom_source_fingerprint])
            if type_piece == "Payment Entry":
                etat.append([doc.party, doc.paid_amount, doc.paid_to,
                             sorted(_affectations(doc.references).items())])
            else:
                etat.append([(r.party, r.account, r.reference_type, r.reference_name, r.debit, r.credit)
                             for r in doc.accounts])
        e = m["echeance"]
        if e:
            for nom in sorted({e["ligne"], e["avoir"]}):
                ligne = frappe.get_doc("Payment Schedule", nom, for_update=True)
                _verifier(ligne.parent == e["commande"] and ligne.parenttype == "Sales Order", MODIFIE)
                etat.append([nom, ligne.modified, ligne.custom_row_uid, ligne.due_date, ligne.payment_amount,
                             ligne.mode_of_payment, ligne.invoice_portion])
    return hashlib.sha256(_json(etat).encode()).hexdigest()


def enregistrer(so, plan, avoirs, cibles=None):
    """`cibles` : la valeur décidée pour le BL de chaque écriture. La trace la garde, car une part peut
    attendre l’encaissement du chèque (voir `avoir_retour._bilan`)."""
    par_piece = defaultdict(list)
    for d in plan["dettes"]:
        par_piece[d["piece"]].append(d)
    pieces = [frappe.get_doc("Payment Entry", nom, for_update=True) for nom in par_piece]
    for pe in pieces:
        _verifier_piece(pe, so.customer, so.company)
    factures = _documents(pieces, plan["factures"])
    solde = _grand_livre(par_piece)
    avant = AC._calcul_avoirs(so.customer)
    disponible = avant["disponible"]
    mouvements = [_remplacer(pe, par_piece[pe.name], avoirs[0].name, so.name) for pe in pieces]
    reste, parts = plan["dette_diminuee"], {}
    for je in avoirs:
        montant = dt(je.total_credit)
        dette = min(reste, montant)
        parts[je.name] = dict(bl=je.get(A.CHAMP), montant=montant, dette=dette)
        if je.name in (cibles or {}):
            parts[je.name]["cible"] = cibles[je.name]
        reste = dt(reste - dette)
    _verifier(not reste and dt(sum(p["montant"] for p in parts.values())) == dt(plan["dette_diminuee"] + plan["avoir"]))
    trace = _json(dict(commande=so.name, client=so.customer, parts=parts, mouvements=mouvements,
                       deja_utilise=dt(avant["utilise"] + plan["dette_diminuee"]), solde_avant=disponible,
                       controle=_empreinte(mouvements), factures=plan["factures"], avoir=plan["avoir"]))
    for je in avoirs:
        je.accounts[1].user_remark = TRACE + _signature(trace) + " " + trace
        je.submit()
        _verifier(trace_du_reglement(je.name)["commande"] == so.name)
    controle = list(par_piece) + [m["reliquat"] for m in mouvements if m["reliquat"]]
    _verifier(dt(solde - _grand_livre(controle)) == plan["dette_diminuee"])
    _verifier(dt(AC._calcul_avoirs(so.customer)["disponible"] - disponible) == plan["avoir"])
    _controler_factures(factures)
    return parts


def _restaurer(e):
    if not e:
        return
    so = frappe.get_doc("Sales Order", e["commande"], for_update=True)
    total = _total(so)
    if e["avoir"] != e["ligne"]:
        frappe.db.delete("Payment Schedule", {"name": e["avoir"], "parent": so.name, "parenttype": "Sales Order"})
    frappe.db.set_value("Payment Schedule", e["ligne"], e["avant"])
    _actualiser(so, total)


def defaire(so, trace):
    """Annulation groupée, seulement si le solde subsiste et que toutes les pièces
    sont toujours celles émises ici. Le BL reste validé et revient dans le suivi."""
    mouvements = trace["mouvements"]
    _verifier(trace["client"] == so.customer and _empreinte(mouvements) == trace["controle"], MODIFIE)
    avoirs = []
    for nom, part in trace["parts"].items():
        _verifier(trace_du_reglement(nom) == trace, MODIFIE)
        je = frappe.get_doc("Journal Entry", nom, for_update=True)
        credit = je.accounts[0]
        _verifier(je.company == so.company and je.get(A.CHAMP) == part["bl"] and credit.party == so.customer
                  and credit.account == AC.RECEIVABLE_ACCOUNT and not credit.reference_name
                  and dt(credit.credit_in_account_currency) == part["montant"], MODIFIE)
        avoirs.append(je)
    bilan = AC._calcul_avoirs(so.customer)
    disponible = bilan["disponible"]
    if trace["avoir"]:
        # Pas de lettrage individuel des utilisations. Un nouvel avoir ne suffit pas
        # à autoriser l’annulation si le crédit précédent a pu être consommé.
        depuis = dt(bilan["utilise"] - trace["deja_utilise"])
        _verifier(depuis <= max(0, trace["solde_avant"])
                  and min(disponible, AC.credit_utilisable(so.customer)) >= trace["avoir"],
                  "L’avoir restant a déjà été utilisé. Impossible de défaire ce règlement.")
    originaux = [frappe.get_doc("Payment Entry", m["origine"], for_update=True) for m in mouvements]
    factures = _documents(originaux, trace["factures"])
    pieces = [m["reliquat"] for m in mouvements if m["reliquat"]]
    solde = _grand_livre(pieces)
    for m, original in zip(mouvements, originaux):
        _verifier_piece(original, so.customer, so.company, statut=2)
        _annuler(frappe.get_doc("Journal Entry", m["utilisation"], for_update=True))
        if m["reliquat"]:
            _annuler(frappe.get_doc("Payment Entry", m["reliquat"], for_update=True))
        _restaurer(m["echeance"])
        pieces.append(_emettre(frappe.copy_doc(original), _affectations(original.references)))
    for je in avoirs:
        je.flags.reglement_defait = True
        _annuler(je)
    _verifier(dt(_grand_livre(pieces) - solde) == dt(sum(m["montant"] for m in mouvements)))
    _verifier(dt(disponible - AC._calcul_avoirs(so.customer)["disponible"]) == trace["avoir"])
    _controler_factures(factures)
