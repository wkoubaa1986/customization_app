"""Gardes communes aux deux reprises indépendantes du 29 décembre 2026."""
from contextlib import contextmanager

import frappe
from frappe.utils import CallbackManager

from customization_app.argent_liquide import COMPTE_ESPECES
from customization_app.caisse_depenses import COMPANY

JOUR = "2026-12-29"


class EtatDifferent(Exception):
    """Le dossier lu par la direction n'est plus celui qu'on a sous les yeux."""


def exiger(condition, raison):
    if not condition:
        raise EtatDifferent(raison)


def lire(doctype, nom):
    exiger(frappe.db.get_value(doctype, nom, for_update=True), f"{doctype} {nom} absent")
    return frappe.get_doc(doctype, nom, for_update=True)


def reception(pe, client, montant, reference, titulaire):
    return (pe.docstatus == 1 and pe.payment_type == "Receive" and pe.party_type == "Customer"
            and pe.party == client and pe.company == COMPANY
            and pe.owner == titulaire and pe.reference_no == reference and str(pe.posting_date) == JOUR
            and pe.mode_of_payment == "Espèces" and pe.paid_to == COMPTE_ESPECES
            and pe.paid_amount == pe.received_amount == montant and not pe.unallocated_amount
            and not pe.custom_cloture_caisse and not pe.custom_exclu_caisse and not pe.amended_from)


@contextmanager
def _transaction(nom):
    # Le rollback au point de reprise SQL ne retire pas les callbacks de Frappe (notamment
    # l'effacement différé des liens des pièces supprimées). Ne les transmettre qu'en cas de succès.
    db = frappe.db
    parents = {k: getattr(db, k) for k in ("before_commit", "after_commit", "before_rollback", "after_rollback")}
    locaux = {k: CallbackManager() for k in parents}
    db.savepoint(nom)
    try:
        for k, callbacks in locaux.items():
            setattr(db, k, callbacks)
        yield
        db.release_savepoint(nom)
    except Exception:
        try:
            locaux["before_rollback"].run()
        finally:
            db.rollback(save_point=nom)
        locaux["after_rollback"].run()
        raise
    else:
        for k, callbacks in locaux.items():
            parents[k].add(callbacks.run)
    finally:
        for k, callbacks in parents.items():
            setattr(db, k, callbacks)


def executer(nom, operation):
    titre = f"Caisse du 29/12/2026 · {nom}"
    try:
        with _transaction(nom):
            resultat = operation()
    except EtatDifferent as exc:
        print(f"{titre} — rien fait : {exc}")
    except Exception:
        print(f"{titre} — reprise annulée, voir Error Log avant de la rejouer.")
        trace = frappe.get_traceback()
        try:
            frappe.log_error(title=titre, message=trace)
        except Exception:
            print(f"{titre} — Error Log indisponible. {trace}")
    else:
        print(f"{titre} — {resultat}")
