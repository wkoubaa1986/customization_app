"""Suspendre l'utilisation de la ristourne au plafond, sans toucher à la cagnotte acquise."""
import frappe
from frappe.utils import flt
from html import escape

TOGGLE = "custom_appliquer_ristourne"
APPLIED = "custom_ristourne_applied_amount"


def applique(value):
    return value in (1, True, "1", "Oui", "Yes")


def verifier_client(customer):
    from customization_app.plafonds_b2b import etat_client
    etat = etat_client(customer, actualiser=True)
    if etat and etat["ristourne_suspendue"]:
        frappe.throw("Ristourne suspendue : dette livrée %.3f DT pour un plafond de %.3f DT. Retirez la ristourne de cette commande. Elle redeviendra utilisable lorsque la dette livrée repassera sous le plafond." %
                     (etat["dette_livree"], etat["plafond_effectif"]))
    return etat


def verifier_commande(doc, method=None):
    if not doc.get("customer") or doc.docstatus == 2:
        return
    previous = doc.get_doc_before_save()
    if previous and previous.docstatus == 1:
        return
    # Une ancienne remise automatique ne devient pas manuelle simplement en décochant
    # le champ ou en retirant son marqueur dans une requête forgée.
    ancien = flt(previous.get(APPLIED)) if previous else 0
    if previous and not ancien and applique(previous.get(TOGGLE)):
        ancien = flt(previous.get("discount_amount"))
    report_ancien = (previous and previous.customer == doc.customer and ancien > 0
                     and abs(flt(doc.get("discount_amount")) - ancien) < .0005)
    if applique(doc.get(TOGGLE)) or flt(doc.get(APPLIED)) > 0 or report_ancien:
        verifier_client(doc.customer)


def limiter_disponibilite(customer, resultat):
    """Les chiffres acquis restent consultables ; seul le disponible utilisable est suspendu."""
    from customization_app.plafonds_b2b import etat_client
    etat = etat_client(customer)
    if not etat:
        return resultat
    out = dict(resultat, ristourne_suspendue=etat["ristourne_suspendue"],
               plafond_effectif=etat["plafond_effectif"], dette_livree=etat["dette_livree"])
    if etat["ristourne_suspendue"]:
        out["available_before_credit_limit"] = resultat["available_to_date"]
        out["available_to_date"] = 0.0
        out["status"] = "CREDIT_LIMIT"
        note = "Ristourne suspendue : dette livrée %.3f DT / plafond %.3f DT. La cagnotte acquise est conservée ; utilisation possible après retour sous le plafond." % (etat["dette_livree"],etat["plafond_effectif"])
        out["note_html"] = '<div class="text-warning" style="padding:8px 0"><b>' + escape(note) + '</b></div>' + (out.get("note_html") or "")
    return out
