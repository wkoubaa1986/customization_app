"""Les ambassades passent en « En compte à 30 jours après facture » (décision de Wassim Koubaa, 11/12/2026).

Une ambassade paie sur facture, par virement : elle n'est pas en retard le jour de la livraison.
Les fiches sont nommées une à une (pas de recherche par nom : une nouvelle fiche se règle à l'écran des profils).
Une ambassade qui a déjà un accord le garde — Suisse et Inde sont déjà à 30 jours, l'ambassade américaine
(« AMERICAN EMBASSY TUNIS ») est à 60 jours par un accord du même jour et n'est PAS dans cette liste.
Un client absent de la base est sauté. Rejouable sans effet.
"""
import frappe

from customization_app.patches.profil_facture_30_enda_delights import a_poser

CLIENTS = (
    "Ambassade de France",
    "Ambassade de Suède en Tunisie",
    "Ambassade de Suisse en Tunisie",
    "Ambassade de Turky",
    "Ambassade de l'Inde",
    "Ambassade du Canada en Tunisie",
    "Ambassade du PORTUGAL",
    "L’ambassade du royaume de Bahreïn",
)
PROFIL = "facture_30"
REMARQUE = "Ambassade : paie sur facture, à 30 jours. Décision de Wassim Koubaa, 11/12/2026."
TITRE = "Profil « 30 jours après facture » : ambassades"


def appliquer() -> list:
    from customization_app import profils_paiement as P

    cfg = frappe.get_doc("Config Prime")
    deja = {l.customer for l in cfg.get("accords_paiement") or []}
    existants = set(frappe.get_all("Customer", filters={"name": ["in", list(CLIENTS)]}, pluck="name"))
    clients = a_poser(CLIENTS, deja, existants)
    if clients:
        P.affecter_clients(clients, PROFIL, str(cfg.modified), remarque=REMARQUE)
    return clients


def execute():
    try:
        poses = appliquer()
        print("%s : posé pour %s." % (TITRE, ", ".join(poses) or "personne (déjà fait ou client absent)"))
    except Exception:
        # Un accord non posé ne doit jamais bloquer la migration : on le note, il se pose à la main.
        frappe.log_error(title=TITRE, message=frappe.get_traceback())
