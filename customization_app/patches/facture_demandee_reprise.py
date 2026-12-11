"""Facture demandée après un entretien ou une réparation : mise en route (décisions de Wassim Koubaa, 11/12/2026).

1. Neuf clients hors B2B qui paient sur facture (commentaires de clôture de caisse des techniciens), avec matricule
   fiscal, passent en « En compte à 30 jours après facture ». Un client absent de la base, ou qui a déjà un accord, est
   laissé tel quel.
2. « Tout ce qui est encore en dette » entre dans le suivi : une ligne « Facture Demandee » par commande d'entretien
   ou de réparation qui doit encore de l'argent (clients hors B2B).

Le patch ne crée AUCUNE facture et n'envoie rien : pendant la migration, ERPNext n'exécute pas les Server Scripts dont
dépend la comptabilité d'une vente. C'est le passage du matin (`facture_demandee.run_cron`) qui facture et envoie.
Rejouable sans effet.
"""
import frappe

CLIENTS_FACTURE_30 = (
    "Sté SMDA", "Sté PRICOH LAB", "DOMAINE TARENTI", "PYXIS IT", "Sté ELBUHAIRA", "INTERNATIONAL MAARIF SCHOOLS-TUNISIA",
    "Fondation Kamel LAZA", "Ecole Lycée Privé-Alice Plus", "Amal Hsairi",
)
REMARQUE = ("Paie sur facture ou par virement après un entretien ou une réparation (commentaires de clôture de caisse "
            "des techniciens). Décision de Wassim Koubaa, 11/12/2026.")


def _profils() -> list:
    from customization_app import profils_paiement as P

    cfg = frappe.get_doc("Config Prime")
    deja = {l.customer for l in cfg.get("accords_paiement") or []}
    a_poser = [c for c in CLIENTS_FACTURE_30 if c not in deja and frappe.db.exists("Customer", c)]
    if a_poser:
        P.affecter_clients(a_poser, "facture_30", str(cfg.modified), remarque=REMARQUE)
    return a_poser


def execute():
    from customization_app import facture_demandee as F

    frappe.reload_doc("customize_erpnext", "doctype", "facture_demandee")
    lignes = []
    try:
        lignes.append("Profil « 30 jours après facture » posé pour : %s." % (", ".join(_profils()) or "personne (déjà fait)"))
    except Exception:
        lignes.append("Profils NON posés :\n%s" % frappe.get_traceback())
    r = F.reprise()
    lignes.append("%d commandes en dette inscrites au suivi (%d l’étaient déjà) : %s." % (
        len(r["inscrites"]), r["deja"], ", ".join(r["inscrites"]) or "aucune"))
    frappe.log_error(title="Factures demandées — mise en route", message="\n".join(lignes))
