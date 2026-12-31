"""Cron mensuel, rattrapage en console et facturation anticipée depuis Clients Pro."""
from contextlib import contextmanager
from copy import copy
from html import escape
import hashlib
import hmac
import json
from pathlib import Path
import re

import frappe
from frappe.utils import CallbackManager, cint, getdate, get_first_day, get_last_day, now_datetime, validate_email_address
from frappe.utils.safe_exec import safe_exec

from customization_app import facturation_credits, facturation_paiements, facturation_sms
from customization_app.clients_b2b import GROUPES_B2B

SCRIPT_NAME = "Facturation Autoaitque Compte Pro"


class Refus(Exception):
    """Seuls ces messages fixes peuvent être affichés à l'écran."""


def script_source():
    return (Path(__file__).parent / "scripts" / "facturation_mensuelle.py").read_text()


def _commit_differe():
    """Imprimer le PDF fait valider la transaction par le journal d'accès de Frappe (make_access_log).

    Ici la requête valide tout à la fin, ou rien : une erreur après l'impression n'en laisse aucune trace.
    """


def _annuler(db):
    try:
        db.before_rollback.run()
    finally:
        try:
            db.rollback(save_point="monthly_run")
        except Exception:
            # Après un interblocage MariaDB le point peut avoir disparu.
            # Ne jamais laisser le POST valider une transaction partielle.
            db.rollback()
            raise
        db.after_rollback.run()


@contextmanager
def _operation(formulaire, simulation):
    """Un savepoint SQL seul laisse les envois et les événements des hooks dans la requête."""
    db = frappe.local.db
    ancien = frappe.local.form_dict
    commit = db.commit
    callbacks = {k: getattr(db, k) for k in ("before_commit", "after_commit", "before_rollback", "after_rollback")}
    files = {k: copy(getattr(frappe.local, k, None)) for k in ("_realtime_log", "_webhook_queue", "_link_count")}
    flags = {k: frappe.flags.get(k) for k in ("mute_emails", "ignore_print_permissions", "error_message")}
    notifications = frappe.cache.make_key("notifications")
    avant = frappe.local.cache.get(notifications)
    db.savepoint("monthly_run")
    conserver = False
    try:
        # Ces objets appartiennent à cette connexion. Aucun changement global de frappe.enqueue ou de l'utilisateur.
        db.commit = _commit_differe
        for k in callbacks:
            setattr(db, k, CallbackManager())
        frappe.local.form_dict = frappe._dict(formulaire)
        if simulation:
            frappe.flags.mute_emails = True
            # Les Notifications Frappe peuvent aussi appeler la passerelle SMS immédiatement.
            # Neutraliser leur lecture uniquement dans le cache de cette simulation.
            types = frappe.get_all("Notification", filters={"enabled": 1}, pluck="document_type")
            frappe.local.cache[notifications] = dict.fromkeys(types, ())
        yield
        conserver = not simulation
    finally:
        try:
            if not conserver:
                _annuler(db)
        finally:
            db.commit = commit
            for k, original in callbacks.items():
                if conserver:
                    original.add(getattr(db, k).run)
                setattr(db, k, original)
            if not conserver:
                for k, valeur in files.items():
                    if valeur is not None:
                        setattr(frappe.local, k, valeur)
                    elif hasattr(frappe.local, k):
                        delattr(frappe.local, k)
            frappe.flags.update(flags)
            if simulation:
                if avant is None:
                    frappe.local.cache.pop(notifications, None)
                else:
                    frappe.local.cache[notifications] = avant
            frappe.local.form_dict = ancien


def _script(**fonctions):
    namespace, _ = safe_exec(script_source(), _globals=fonctions, restrict_commit_rollback=True,
                             script_filename=SCRIPT_NAME)
    return namespace


def run(month, dry_run=1, send_emails=0, send_sms=0):
    """Console/bench uniquement. month=YYYY-MM, prévisualisation par défaut."""
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise ValueError("Mois attendu : YYYY-MM")
    date = get_last_day(getdate(month + "-01"))
    simulation = bool(cint(dry_run))
    with _operation({
        "facturation_month_end": str(date),
        "facturation_send_sms": "1" if cint(send_sms) and not simulation else "0",
        "facturation_send_emails": "1" if cint(send_emails) and not simulation else "0",
    }, simulation):
        namespace = _script()  # le script lève une exception à la moindre erreur du lot
        result = {"month": month, "dry_run": simulation, "created": namespace["created_invoices"],
                  "errors": namespace["errors"], "rolled_back": simulation}
    if not simulation:
        frappe.db.commit()
    return result


def _verifier_client(client):
    fiche = frappe.db.get_value("Customer", client,
        ["name", "customer_group", "disabled", "custom_generation_facture_mensuelle"], as_dict=True, for_update=True)
    if (not fiche or fiche.name != client or fiche.disabled or fiche.customer_group not in GROUPES_B2B
            or fiche.custom_generation_facture_mensuelle != "Oui"):
        raise Refus("Choisissez un client Pro actif dont la facturation mensuelle est à « Oui ».")
    frappe.has_permission("Customer", "read", doc=client, throw=True)


def _expliquer_ecarts(client, jour, retenus):
    """Expliquer les autres BL du mois, sans jamais ajouter de ligne à la sélection du cron."""
    lignes = frappe.db.sql("""
        SELECT dn.name, dn.posting_date, dn.docstatus, dn.status, dn.is_return,
               MAX(so.status='Closed') AS cloturee, MAX(so.docstatus=1) AS commande,
               (SELECT MAX(si.docstatus) FROM `tabSales Invoice Item` i
                JOIN `tabSales Invoice` si ON si.name=i.parent
                WHERE i.delivery_note=dn.name AND si.docstatus<2) AS facture
        FROM `tabDelivery Note` dn
        LEFT JOIN `tabDelivery Note Item` di ON di.parent=dn.name
        LEFT JOIN `tabSales Order` so ON so.name=di.against_sales_order
        WHERE dn.customer=%s AND dn.posting_date BETWEEN %s AND %s
        GROUP BY dn.name, dn.posting_date, dn.docstatus, dn.status, dn.is_return
        ORDER BY dn.posting_date, dn.name
    """, (client, get_first_day(jour), get_last_day(jour)), as_dict=True)
    ecartes = []
    for bl in lignes:
        if bl.name in retenus:
            continue
        if bl.docstatus != 1:
            motif = "BL annulé" if bl.docstatus == 2 else "BL non validé"
        elif bl.is_return:
            motif = "Bon de retour"
        elif str(bl.posting_date) > jour:
            motif = "Livraison datée après aujourd’hui"
        elif bl.facture == 0:
            motif = "Déjà sur une facture en brouillon"
        elif bl.facture == 1 or bl.status == "Completed":
            motif = "Déjà facturé"
        elif bl.cloturee:
            motif = "Commande clôturée"
        elif not bl.commande:
            motif = "Aucune commande validée liée"
        else:
            motif = "Commande pas entièrement livrée"
        ecartes.append(dict(bl=bl.name, date=str(bl.posting_date), motif=motif))
    return ecartes


@contextmanager
def _articles():
    """Seules les références effectivement facturées, sans publier leur état provisoire dans Redis."""
    desactives = []

    def activer(lignes):
        codes = sorted({l["item_code"] for l in lignes if l["item_code"]})
        if not codes:
            return
        noms = frappe.db.sql("""SELECT name FROM `tabItem` WHERE name IN %s AND disabled=1
                                ORDER BY name FOR UPDATE""", (tuple(codes),), pluck=True)
        for nom in noms:
            frappe.db.set_value("Item", nom, "disabled", 0, update_modified=False)
            desactives.append(nom)
            # get_cached_doc consulte ce cache de requête avant le cache partagé.
            cle = frappe.cache.make_key(frappe.get_document_cache_key("Item", nom))
            frappe.local.cache[cle] = frappe.get_doc("Item", nom)

    try:
        yield activer
    finally:
        for nom in desactives:
            frappe.db.set_value("Item", nom, "disabled", 1, update_modified=False)


def _empreinte(apercu, doc):
    # La date, le client, le détail des articles, les montants et les contacts sont à reconfirmer
    # s'ils changent. Le numéro temporaire de l'aperçu, lui, n'est jamais promis ni réservé.
    articles = [(l.dn_detail, l.item_code, l.qty, l.rate) for l in doc.items]
    contenu = json.dumps([frappe.session.user, apercu, articles], sort_keys=True, default=str)
    return hmac.new(frappe.conf.encryption_key.encode(), contenu.encode(), hashlib.sha256).hexdigest()


def _calculer(client):
    paiements = {}

    def resume(invoice, reference, credit):
        doc, recap = facturation_paiements._invoice_payments(invoice)
        paiements.update(paye=float(recap["received"]), reste=float(recap["remaining"]),
                         ajustements=float(recap["adjustments"]), credit=credit)
        return facturation_paiements.render_summary(reference, doc.grand_total, recap, credit)

    with _articles() as activer:
        ns = _script(verifier_client=_verifier_client, expliquer_ecarts=_expliquer_ecarts,
                     activer_articles=activer, affecter_credits=facturation_credits._apply_available_credits,
                     resume_paiements=resume)
    if ns["target"] != client or ns["errors"] or len(ns["created_invoices"]) > 1:
        raise Refus("La facturation a été interrompue. Vérifiez le client et ses bons de livraison.")
    apercu = dict(client=client, date=ns["today"], pris=ns["pris"], ecartes=ns["ecartes"])
    if not ns["created_invoices"]:
        return apercu, ns
    doc = ns["new_invoice"]
    if (doc.customer != client or doc.docstatus != 1 or str(doc.posting_date) != ns["today"]
            or not doc.custom_numero_facture or not apercu["pris"]):
        raise Refus("La facture ne correspond pas à la demande. Aucune facture créée.")
    email = validate_email_address(ns["iemail"])
    apercu.update(ttc=doc.grand_total, remise=doc.discount_amount, mention=ns["mention_retour"],
                  email=email, mobiles=facturation_sms.mobiles_client(client), **paiements)
    apercu["empreinte"] = _empreinte(apercu, doc)
    return apercu, ns


def _confirmer(apercu, ns, empreinte, envoyer):
    if not apercu.get("empreinte") or not hmac.compare_digest(apercu["empreinte"], empreinte):
        raise Refus("L’aperçu a changé ou les livraisons sont déjà facturées. Rouvrez l’aperçu.")
    doc = ns["new_invoice"]
    if envoyer:
        if not apercu["email"]:
            raise Refus("Aucune adresse e-mail valide. Décochez l’envoi ou complétez la fiche client.")
        doc.check_permission("print")
        courriel = ns["send_email_with_attachment"]("Sales Invoice", doc.name, apercu["email"],
                                                   ns["Nom_fac"], ns["html_message"])
        if not courriel:
            raise Refus("L’e-mail n’a pas pu être préparé. Aucune facture créée.")
        if apercu["mobiles"]:
            facturation_sms._enqueue_invoice_ready(doc.name, apercu["mobiles"])
    doc.add_comment("Info", "Facture mensuelle générée avant le traitement automatique par "
                    f"{escape(frappe.session.user)} le {now_datetime():%d/%m/%Y à %H:%M:%S}. "
                    + ("Envoi demandé." if envoyer else "Sans envoi."))
    return dict(facture=doc.name, numero=ns["Nom_fac"], ttc=doc.grand_total,
                email=apercu["email"] if envoyer else "", mobiles=apercu["mobiles"] if envoyer else [])


def facturer_client(client, *, empreinte=None, envoyer=0):
    """Appelé uniquement après le contrôle de rôle de Clients Pro. Le POST valide la transaction."""
    simulation = empreinte is None
    if not isinstance(client, str) or not client.strip():
        return {"erreur": "Choisissez un seul client Pro."}
    if not simulation and (not isinstance(empreinte, str) or not re.fullmatch("[0-9a-f]{64}", empreinte)
                           or envoyer not in (0, 1, "0", "1")):
        return {"erreur": "Vérifiez l’aperçu et le choix d’envoi avant de confirmer."}
    envoyer = not simulation and bool(cint(envoyer))
    journaux = {k: getattr(frappe.local, k, []) for k in ("message_log", "error_log", "debug_log")}
    try:
        for k in journaux:
            setattr(frappe.local, k, [])
        with _operation({"facturation_customer": client, "facturation_send_emails": "1" if envoyer else "0",
                         "facturation_send_sms": "0"}, simulation):
            apercu, ns = _calculer(client)
            if simulation:
                return apercu
            return _confirmer(apercu, ns, empreinte, envoyer)
    except Refus as exc:
        return {"erreur": str(exc)}
    except frappe.PermissionError:
        return {"erreur": "Droits insuffisants pour facturer ce client ou imprimer sa facture."}
    except (frappe.QueryTimeoutError, frappe.QueryDeadlockError):
        return {"erreur": "Une facturation est déjà en cours. Rouvrez l’aperçu dans quelques instants."}
    except Exception:
        frappe.logger("facturation_mensuelle").exception("Échec de la facturation depuis Clients Pro")
        return {"erreur": "Facturation impossible. Aucune facture créée. Vérifiez les livraisons et les paiements."}
    finally:
        for k, journal in journaux.items():
            setattr(frappe.local, k, journal)
