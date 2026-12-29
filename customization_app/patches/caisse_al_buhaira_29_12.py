"""Le règlement saisi au bureau est physiquement chez le technicien. Garder les deux informations."""
import frappe
from frappe.utils import now_datetime

from customization_app import caisse_collecte, caisse_garde, caisse_regularisations, caisse_tiroir
from customization_app.patches.caisse_reprises_29_12 import JOUR, executer, exiger, lire, reception

PE = "ACC-PAY-2026-09252"
ENC = "ENC-29-12-2026-00003"
DETTE = "ACC-PAY-2026-07727"
FACTURE = "ACC-SINV-2026-02244"
CLIENT = "Sté ELBUHAIRA"
BUREAU = "Wassim Koubaa"
TECHNICIEN = "MOHAMED AMINE FERCHICHI"


def concordent(pe, enc, facture, cl):
    lignes, parts = enc.dette_client, enc.dettes_a_encaisser
    return (pe.name == PE and enc.name == ENC and enc.docstatus == 1 and enc.custom_allocation_manuelle
            and str(enc.creation)[:10] == JOUR and enc.owner.startswith("koubaawassim@")
            and len(lignes) == len(parts) == 1 and lignes[0].client == CLIENT
            and parts[0].ref_paiement == DETTE and parts[0].bl == "SAL-ORD-2026-04220"
            and all(l.type == "Espèces" and l.espece == 35 and str(l.date) == JOUR for l in (lignes[0], parts[0]))
            and reception(pe, CLIENT, 35, ENC, enc.owner) and str(pe.creation)[:10] == JOUR
            and pe.party_name == "Sté ALBUHAIRA INVEST"
            and len(pe.references) == 1 and pe.references[0].reference_doctype == "Sales Invoice"
            and pe.references[0].reference_name == FACTURE and pe.references[0].allocated_amount == 35
            and facture.name == FACTURE and facture.docstatus == 1 and facture.customer == CLIENT
            and str(facture.posting_date) == "2026-12-07"
            and cl.name == "CLO-2945" and cl.caisse == BUREAU and str(cl.date_cloture) == JOUR
            and cl.docstatus == 1 and cl.statut == "Validée" and cl.especes_comptees == 117
            and PE not in (cl.paiements_pris or ""))


def _reprendre():
    pe = lire("Payment Entry", PE)
    cle = caisse_tiroir.cle_paiement(PE)
    exiger(not frappe.db.get_value(caisse_regularisations.DOCTYPE, {"cle": cle}, for_update=True),
           "paiement déjà rattaché")
    enc = lire("Encaissement Paiement", ENC)
    exiger(concordent(pe, enc, lire("Sales Invoice", FACTURE), lire("Cloture Caisse", "CLO-2945")),
           "paiement, allocation, facture ou comptage du bureau différent")
    exiger(not frappe.db.exists("Payment Entry", {"name": DETTE, "docstatus": 1}), "dette encore active")
    employes = frappe.get_all("Employee", filters={"employee_name": TECHNICIEN, "status": "Active",
                                                  "custom_sous_traitant": 0}, pluck="user_id")
    exiger(len(employes) == 1 and (employes[0] or "").startswith("ferchichiaaymen687@")
           and frappe.db.get_value("User", employes[0], "enabled")
           and caisse_collecte._caisse_de(employes[0]) == TECHNICIEN, "titulaire différent")
    exiger(not frappe.db.get_value("Cloture Caisse", {"caisse": TECHNICIEN, "date_cloture": [">=", JOUR],
                                                     "docstatus": ["<", 2]}, for_update=True),
           "le technicien a déjà compté cette journée ou une suivante")
    avant = caisse_garde.attributions([PE]).get(PE, {})
    exiger(avant.get("caisse") == BUREAU and avant.get("reception") == JOUR,
           "le bureau ne porte plus ce paiement le 29/12")

    # Même clé unique qu'un rattachement au collecteur, mais dans la poche Caisse.
    # L'attribution du paiement libre change. Aucun effet monétaire supplémentaire sur la carte.
    reg = frappe.get_doc({
        "doctype": caisse_regularisations.DOCTYPE, "cle": cle, "nature": caisse_tiroir.PAIEMENT_RATTACHE,
        "caisse": TECHNICIEN, "poche": "Caisse", "date_anomalie": JOUR, "document_type": "Payment Entry",
        "document": PE, "montant": 35, "effet": 0,
        "decision": f"35,000 DT reçus par {TECHNICIEN} le 29/12/2026.",
        "motif": f"{ENC} saisi au bureau par {BUREAU} pour le technicien qui a reçu les espèces.",
        "decide_par": frappe.session.user, "decide_le": now_datetime(),
    }).insert(ignore_permissions=True)
    apres = caisse_garde.attributions([PE]).get(PE, {})
    if apres.get("caisse") != TECHNICIEN or apres.get("reception") != JOUR:
        raise ValueError("Le rapport ne range pas les 35 DT chez le technicien.")
    return f"{PE} attribué à la caisse du technicien par {reg.name}"


def execute():
    executer("al_buhaira", _reprendre)
