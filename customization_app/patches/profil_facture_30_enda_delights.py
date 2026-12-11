"""Deux clients passent en « En compte à 30 jours après facture » (décision de Wassim Koubaa, 11/12/2026).

Enda Tamwil et The delights of sea paient leurs factures par virement, retenue à la source déduite : la part de 1 %
reste en dette jusqu'à l'arrivée du certificat (pastille « Retenue à la source attendue » de Relance paiements).
Un client absent de la base, ou qui a déjà un accord, est laissé tel quel. Rejouable sans effet.
"""
import frappe

CLIENTS = ("Enda Tamwil", "The delights of sea")
PROFIL = "facture_30"
REMARQUE = ("Paie sur facture par virement, retenue à la source déduite. Décision de Wassim Koubaa, 11/12/2026.")
TITRE = "Profil « 30 jours après facture » : Enda Tamwil, The delights of sea"


def a_poser(clients, deja, existants) -> list:
    """Les clients à qui poser le profil : connus de la base et sans accord. PURE."""
    return [c for c in clients if c in existants and c not in deja]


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
