"""Conserver la réception initiale des chèques/traites lors de leur copie.

Le cycle de caisse annule puis copie un Payment Entry avant de supprimer
l'original. Seule la nouvelle pièce reçoit ces deux champs : aucune mise à jour
de pièce existante, aucun montant, aucune écriture comptable supplémentaire.
"""
from datetime import date as Date
from decimal import Decimal, InvalidOperation
import re

import frappe
from frappe.utils import nowdate

from customization_app.politique_paiement import COMPTES_DETTE, PORTEFEUILLES, est_papier
from customization_app import historique_reglements_prime as HIST

DATE = "custom_reception_reglement_le"
ORIGINE = "custom_reception_reglement_origine"
MARQUEUR_COPIE = re.compile(r"\s*/\s*(?:BR|RE)\s*:", re.IGNORECASE)
IMPAYES = ("Chèques sans provision - A&S", "Traite Bancaire sans provision - A&S")
CHAMPS_SOURCE = ["name", "docstatus", "payment_type", "party_type", "party", "company",
                 "mode_of_payment", "paid_amount", "received_amount", "paid_from", "paid_to", "creation",
                 "paid_from_account_currency", "paid_to_account_currency", "reference_no", "reference_date",
                 "posting_date", DATE, ORIGINE]
CHAMPS_OPTIONNELS = ("custom_impaye_origine", "custom_source_sales_order", "custom_source_row_uid")


def _jour(value):
    if not value:
        return None
    try:
        # Champs Date / Datetime Frappe : format ISO. Ne pas faire afficher de
        # message Frappe si une ancienne provenance contient une valeur invalide.
        return Date.fromisoformat(str(value)[:10]).isoformat()
    except (TypeError, ValueError):
        return None


def _montant(value):
    try:
        montant = Decimal(str(value))
        return montant if montant.is_finite() and montant > 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def _numero(value):
    return MARQUEUR_COPIE.split(str(value or ""), maxsplit=1)[0].strip()


def _concorde(doc, source):
    """Une origine doit avoir été soumise et désigner le même règlement."""
    if source.get("docstatus") not in (1, 2) or source.get("payment_type") != doc.get("payment_type"):
        return False
    for champ in ("party_type", "party", "company", "mode_of_payment",
                  "paid_from_account_currency", "paid_to_account_currency"):
        if source.get(champ) != doc.get(champ):
            return False
    # Un amendement peut changer un montant ou le numéro de chèque : il ne doit
    # alors pas emprunter la réception du règlement remplacé.
    if _numero(source.get("reference_no")) != _numero(doc.get("reference_no")):
        return False
    if not _jour(doc.get("reference_date")) or _jour(source.get("reference_date")) != _jour(doc.get("reference_date")):
        return False
    if doc.get("payment_type") == "Internal Transfer" and (
            source.get("custom_impaye_origine") != doc.get("custom_impaye_origine")
            or source.get("paid_from") != doc.get("paid_from")):
        return False
    for champ in ("paid_amount", "received_amount"):
        ancien, nouveau = _montant(source.get(champ)), _montant(doc.get(champ))
        if ancien is None or nouveau is None or abs(ancien - nouveau) > Decimal("0.001"):
            return False
    return True


def _reception_source(source, cree_le, client):
    """La date déjà conservée prime sur la création de la copie bancaire."""
    date = _jour(source.get(DATE))
    creation = _jour(source.get("creation"))
    if source.get(DATE):
        # Une valeur invalide/future n'est pas remplacée par une date arbitraire.
        if not date or (creation and date > creation):
            return None
        origine = source.get(ORIGINE) or source["name"]
    else:
        # Une ancienne pièce encore présente peut elle-même être régénérée.
        # Le lecteur remonte aux archives avant de conserver sa création comme
        # réception définitive. Les archives ne transmettent ici aucun montant.
        projection = {
            "piece": source["name"], "company": source.get("company"), "client": client,
            "mode": source.get("mode_of_payment"), "compte": source.get("paid_to"),
            "compte_origine": source.get("paid_from"), "creation": source.get("creation"),
            "date_piece": source.get("reference_date"), "date_comptable": source.get("posting_date"),
            "reference_no": source.get("reference_no"), "montant_piece": source.get("paid_amount"),
            "devise": source.get("paid_from_account_currency"), "payment_type": source.get("payment_type"),
            "impaye_origine": source.get("custom_impaye_origine"),
            "source_sales_order": source.get("custom_source_sales_order"),
            "source_uid": source.get("custom_source_row_uid"),
        }
        historique = HIST.lire([projection]).get(source["name"], {})
        if historique.get("erreur_cycle"):
            return None
        if historique.get("source_date_reception") != "historique" and (
                source.get("paid_to") not in PORTEFEUILLES
                or MARQUEUR_COPIE.search(source.get("reference_no") or "")):
            return None
        date = _jour(historique.get("date_reception"))
        origine = historique.get("origine_reception") or source["name"]
    if not date or date > cree_le:
        return None
    return date, origine


def _origine_verifiee(doc, cree_le, client, champs):
    amendee = doc.get("amended_from")
    if amendee:
        source = frappe.db.get_value("Payment Entry", amendee, champs, as_dict=True)
        # Un lien explicite incohérent ne doit pas devenir une recherche approximative.
        return _reception_source(source, cree_le, client) if source and _concorde(doc, source) else None

    numero = _numero(doc.get("reference_no"))
    if not numero or not client or not doc.get("company"):
        return None
    # Le numéro d'instrument est nécessaire ; client + montant seuls ne sont
    # jamais une preuve. La borne protège le hook et reste prudente si atteinte.
    motif = numero.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    filtres = {"docstatus": ["in", [1, 2]], "payment_type": doc.get("payment_type"),
               "company": doc.get("company"), "mode_of_payment": doc.get("mode_of_payment"),
               "reference_no": ["like", motif]}
    if doc.get("payment_type") == "Internal Transfer":
        filtres.update(custom_impaye_origine=doc.get("custom_impaye_origine"), paid_from=doc.get("paid_from"))
    else:
        filtres.update(party_type="Customer", party=client)
    sources = frappe.get_all("Payment Entry", filters=filtres, fields=champs,
                             order_by="creation asc, name asc", limit_page_length=51)
    if len(sources) >= 51:
        return None
    correspondantes = [s for s in sources if _concorde(doc, s)]
    dates = [_reception_source(s, cree_le, client) for s in correspondantes]
    # Même numéro réutilisé ou origines contradictoires : le lecteur historique
    # devra établir la réception ; on ne choisit pas le paiement le plus ancien.
    if not dates or any(d is None for d in dates) or len({d[0] for d in dates}) != 1:
        return None
    return dates[0]


def before_insert(doc, method=None):
    """Hook de création uniquement. Ne sauvegarde jamais un autre document."""
    is_new = getattr(doc, "is_new", None)
    if callable(is_new) and not is_new():
        return
    reception = doc.get("payment_type") == "Receive" and doc.get("party_type") == "Customer"
    recouvrement = (doc.get("payment_type") == "Internal Transfer" and doc.get("paid_from") in IMPAYES
                    and bool(doc.get("custom_impaye_origine")))
    if not (reception or recouvrement) or not est_papier(doc.get("mode_of_payment")):
        return
    meta = frappe.get_meta("Payment Entry")
    if not all(meta.has_field(champ) for champ in (DATE, ORIGINE)):
        return
    client = doc.get("party")
    if recouvrement:
        if not meta.has_field("custom_impaye_origine"):
            return
        impaye = frappe.db.get_value("Payment Entry", doc.get("custom_impaye_origine"),
                                    ["docstatus", "payment_type", "party_type", "party", "company", "paid_to"],
                                    as_dict=True)
        # Le lien prouve seulement le client. Il ne transmet JAMAIS la date du
        # chèque rejeté au nouveau règlement reçu pour le remplacer.
        if not (impaye and impaye.get("docstatus") == 1 and impaye.get("payment_type") == "Receive"
                and impaye.get("party_type") == "Customer" and impaye.get("party")
                and impaye.get("company") == doc.get("company")
                and impaye.get("paid_to") == doc.get("paid_from")):
            doc.set(DATE, None)
            doc.set(ORIGINE, None)
            return
        client = impaye["party"]

    # Frappe initialise creation avant before_insert et la remplace par son
    # horloge lors d'une insertion normale. Les champs envoyés par le navigateur
    # ne font pas foi : seule une source persistée concordante permet leur reprise.
    cree_le = _jour(doc.get("creation")) or nowdate()
    champs = CHAMPS_SOURCE + [c for c in CHAMPS_OPTIONNELS if meta.has_field(c)]
    source = _origine_verifiee(doc, cree_le, client, champs)
    doc.set(DATE, None)
    doc.set(ORIGINE, None)
    if source:
        doc.set(DATE, source[0])
        doc.set(ORIGINE, source[1])
        return

    compte = doc.get("paid_to")
    if (doc.get("amended_from") or not compte or compte in COMPTES_DETTE
            or "sans provision" in compte.lower()
            or MARQUEUR_COPIE.search(doc.get("reference_no") or "")):
        return
    # Une copie ancienne déjà en banque sans origine retrouvée ne devient pas
    # une nouvelle réception aujourd'hui. Les portefeuilles sont explicites.
    if compte not in PORTEFEUILLES:
        type_compte = frappe.db.get_value("Account", compte, "account_type")
        if not type_compte or type_compte == "Bank":
            return
    doc.set(DATE, cree_le)
    # Le nom de la nouvelle PE n'est attribué qu'après before_insert : origine
    # reste vide ici ; sa première copie conservera ce nom comme provenance.
