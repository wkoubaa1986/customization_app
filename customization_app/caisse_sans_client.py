"""Entrée physique justifiée, sans tiers. Outil interne, sans méthode HTTP ni commit."""
from math import isfinite

import frappe
from frappe.utils import getdate

from customization_app.avoir_client import DEFAULT_DEBIT_ACCOUNT
from customization_app.caisse_depenses import COMPANY

PREFIXE = "Espèces sans client · "
_OUTIL = object()


def verifier_origine(doc):
    """Le texte d'une référence saisi à la main ne doit jamais suffire à créer un apport."""
    if (doc.get("cheque_no") or "").startswith(PREFIXE) and doc.flags.get("entree_sans_client") is not _OUTIL:
        frappe.throw("Référence réservée à l’outil d’entrée d’espèces sans client.")


def lignes(montant):
    from customization_app.argent_liquide import COMPTE_ESPECES

    valeur = float(montant)
    if not isfinite(valeur) or valeur <= 0 or valeur != round(valeur, 3):
        raise ValueError("Le montant doit être positif, au millime près.")
    return [{"account": COMPTE_ESPECES, "debit_in_account_currency": valeur},
            {"account": DEFAULT_DEBIT_ACCOUNT, "credit_in_account_currency": valeur}]


def enregistrer(titulaire, jour, montant, motif, *, cloture=None):
    """Titulaire = identifiant User. En reprise seulement, le patch corrige aussi la clôture indiquée."""
    from customization_app import argent_liquide as AL, caisse_collecte as CC
    from customization_app.rapport_caisse_journaliere import noms_caisses

    motif = (motif or "").strip()
    if not titulaire or not jour or not motif:
        raise ValueError("Titulaire, jour de réception et motif obligatoires.")
    caisse = CC._caisse_de(titulaire)
    if (not frappe.db.get_value("User", titulaire, "enabled") or caisse not in noms_caisses()
            or caisse in CC.caisses_partenaires() or caisse in CC.caisses_sous_traitants()):
        raise ValueError("Titulaire de caisse interne introuvable.")
    jour = getdate(jour)
    debut = AL.apports_depuis()
    depart = CC.date_depart_pour(caisse, CC.config())
    if not debut or jour < debut or (depart and jour < getdate(depart)):
        raise ValueError("Les apports de cette caisse ne sont pas suivis à cette date.")
    existante = frappe.db.get_value("Cloture Caisse", {"caisse": caisse, "date_cloture": jour,
                                                        "docstatus": ["<", 2]}, for_update=True)
    if existante != cloture:
        raise ValueError("La journée de cette caisse a déjà été comptée ou sa clôture a changé.")

    je = frappe.new_doc("Journal Entry")
    je.flags.entree_sans_client = _OUTIL
    je.voucher_type = "Journal Entry"
    je.company = COMPANY
    je.is_opening = "No"
    je.posting_date = je.cheque_date = jour
    je.cheque_no = PREFIXE + caisse
    je.user_remark = motif
    for ligne in lignes(montant):
        je.append("accounts", ligne)
    je.insert(ignore_permissions=True)
    je.submit()
    return je.name


def apports(debut, fin):
    """La caisse et le jour de réception sont ceux de l'outil, même en cas de saisie ultérieure."""
    from customization_app.argent_liquide import COMPTE_ESPECES

    rows = frappe.db.sql("""
        SELECT j.name, j.posting_date, j.cheque_no, j.owner, e.debit_in_account_currency AS montant
        FROM `tabJournal Entry` j
        JOIN `tabJournal Entry Account` e ON e.parent = j.name AND e.account = %(especes)s
        JOIN `tabJournal Entry Account` t ON t.parent = j.name AND t.account = %(temporaire)s
        WHERE j.docstatus = 1 AND j.company = %(societe)s AND j.posting_date BETWEEN %(debut)s AND %(fin)s
          AND j.cheque_no LIKE %(prefixe)s AND e.debit_in_account_currency > 0
          AND e.debit_in_account_currency = t.credit_in_account_currency
          AND IFNULL(e.party, '') = '' AND IFNULL(t.party, '') = ''
          AND (SELECT COUNT(*) FROM `tabJournal Entry Account` a WHERE a.parent = j.name) = 2
        ORDER BY j.posting_date, j.creation""",
        {"especes": COMPTE_ESPECES, "temporaire": DEFAULT_DEBIT_ACCOUNT, "societe": COMPANY,
         "debut": debut, "fin": fin, "prefixe": PREFIXE + "%"}, as_dict=True)
    return [{"name": r.name, "date": str(r.posting_date), "montant": round(float(r.montant), 3),
             "caisse": r.cheque_no[len(PREFIXE):], "depuis": "Espèces sans client",
             "saisie_par": frappe.utils.get_fullname(r.owner)}
            for r in rows if r.cheque_no.startswith(PREFIXE) and r.cheque_no[len(PREFIXE):].strip()]
