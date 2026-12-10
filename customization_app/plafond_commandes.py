"""Consigne de crédit B2B sur une nouvelle commande, sans bloquer sa création.

La projection suppose la commande intégralement livrée à crédit. Elle ne modifie
pas l'encours réel : seul le moteur des dettes livrées calcule cet encours.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import escape

import frappe
from frappe.utils import flt


CHAMPS_PUBLICS = (
    "client", "nom", "groupe", "plafond_effectif", "source_plafond", "dette_livree",
    "dette_non_livree", "dette_livree_non_datee", "a_rapprocher", "marge", "taux_utilisation", "etat",
    "atteint", "depasse", "ristourne_suspendue", "calcul_fiable",
)


def _montant(value):
    try:
        montant = Decimal(str(value or 0))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Montant de commande invalide") from exc
    if not montant.is_finite() or montant < 0:
        raise ValueError("Montant de commande invalide")
    return montant.quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


def instruction_commande(etat, montant_commande=0):
    """État actuel et hypothèse de livraison à crédit séparés, sans toucher à la dette."""
    if not etat or not etat.get("groupe"):
        return {"concerne": False}
    montant = _montant(montant_commande)
    dette = _montant(etat.get("dette_livree"))
    plafond = _montant(etat.get("plafond_effectif"))
    ecart = max(Decimal(0), dette + montant - plafond)
    connu_depasse = dette > plafond
    connu_atteint = dette > 0 and dette >= plafond
    rapprochement = _montant(etat.get("a_rapprocher")) > Decimal("0.001")
    out = {k: etat.get(k) for k in CHAMPS_PUBLICS}
    out.update(concerne=True, montant_commande=float(montant),
               encours_si_livree_a_credit=float(dette + montant),
               depassement_si_livree_a_credit=float(ecart),
               depassement_actuel=float(max(Decimal(0), dette - plafond)))
    phrases = []
    if connu_depasse:
        phrases.append("Plafond de dette livrée dépassé. Encaisser un règlement avant d'accorder une nouvelle livraison à crédit.")
    elif connu_atteint:
        phrases.append("Plafond de dette livrée atteint. Encaisser un règlement avant d'accorder une nouvelle livraison à crédit.")
    elif montant and ecart:
        phrases.append("Cette commande dépasserait le plafond si elle était entièrement livrée à crédit. Prévoir un encaissement avant la livraison.")
    elif plafond == 0:
        phrases.append("Plafond de crédit nul : prévoir le paiement avant la livraison.")
    if ecart and montant:
        phrases.append("Montant à encaisser pour rester dans le plafond si toute cette commande est livrée à crédit : %.3f DT." % ecart)
    if etat.get("ristourne_suspendue"):
        phrases.append("Ristourne suspendue tant que la dette livrée ne repasse pas sous le plafond. La cagnotte acquise est conservée.")
    if rapprochement:
        phrases.append("%.3f DT de dette enregistrée n’ont pas encore d’affectation fiable aux livraisons. "
                       "Vérifiez le détail du rapprochement avant une nouvelle livraison à crédit."
                       % flt(etat["a_rapprocher"]))
    out["instruction"] = " ".join(phrases)
    out["niveau"] = "red" if connu_depasse else "orange" if phrases else "green"
    return out


def _etat(client):
    from customization_app.plafonds_b2b import etat_client
    return etat_client(client)


@frappe.whitelist()
def etat_commande(customer, montant_commande=0, commande=None, condition=None, modele=None):
    """Données nécessaires au vendeur, sans l'historique des encaissements du client."""
    if frappe.session.user == "Guest":
        frappe.throw("Connexion requise.", frappe.PermissionError)
    if commande:
        doc = frappe.get_doc("Sales Order", commande)
        doc.check_permission("read")
        if doc.customer != customer:
            frappe.throw("Le client ne correspond pas à la commande.", frappe.PermissionError)
    elif not frappe.has_permission("Sales Order", ptype="create"):
        frappe.throw("Accès aux commandes requis.", frappe.PermissionError)
    fiche = frappe.get_doc("Customer", customer)
    fiche.check_permission("read")
    from customization_app.accord_commande import CHAMP, accords_valides, regle_choisie, regle_client
    from customization_app.profils_paiement import catalogue, presentation_condition

    try:
        etat = _etat(customer)
        heritee = regle_client(customer)
        if commande and doc.docstatus == 1:
            appliquee = accords_valides([commande]).get(commande, heritee)
        else:
            saisie = frappe._dict({"customer": customer, CHAMP: condition if condition is not None else (doc.get(CHAMP) if commande else None),
                                   "payment_terms_template": modele if modele is not None else (doc.payment_terms_template if commande else None)})
            appliquee = regle_choisie(saisie, heritee)
        comptant = (appliquee or {}).get("profil_paiement") == "comptant"
        resultat = instruction_commande(etat, 0 if comptant or (commande and doc.docstatus == 1) else montant_commande)
        resultat.update(presentation_condition(heritee), comptant=comptant, aramex=bool((appliquee or {}).get("aramex")),
                        condition_appliquee=presentation_condition(appliquee)["condition_paiement"])
        if not commande or doc.docstatus == 0:
            resultat["conditions_disponibles"] = [{"nom": p["nom"], "libelle": p["libelle"], "description": p["description"]} for p in catalogue()
                                                if not p.get("mensuel") or fiche.get("custom_generation_facture_mensuelle") == "Oui"]
        if not etat:
            from customization_app.api import _repartition_par_compte
            resultat["dette_comptable"] = flt(_repartition_par_compte(customer).get("total"), 3)
        return resultat
    except ValueError as exc:
        frappe.throw(str(exc))


def avertir_commande(doc, method=None):
    """Consigne lors de l'enregistrement ou de la validation, sans modifier la commande."""
    if not doc.get("customer") or doc.docstatus == 2:
        return
    previous = doc.get_doc_before_save()
    if previous and previous.docstatus == 1:
        return
    # Même requête de validation : n'afficher le message qu'une seule fois.
    if doc.flags.get("plafond_consigne_affichee"):
        return
    etat = _etat(doc.customer)
    if not etat:
        return
    montant = 0 if doc.flags.get("condition_comptant") else max(0, flt(doc.get("base_grand_total")))
    resultat = instruction_commande(etat, montant)
    if resultat.get("instruction"):
        doc.flags.plafond_consigne_affichee = True
        frappe.msgprint(escape(resultat["instruction"]), title="Plafond de dette livrée",
                        indicator=resultat["niveau"], alert=True)
