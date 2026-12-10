"""Condition de crédit choisie pour une vente et conservée à sa validation."""
import json

import frappe
from frappe.utils import getdate

from customization_app.aramex_stock import TERMES_ARAMEX
from customization_app.profils_paiement import ANCIENS_PROFILS, MODELES_FACTURE, PROFILS, appliquer_profil, regle_comptant, verifier_client_mensuel

CHAMP = "custom_condition_paiement_commande"
FIGE = "custom_accord_paiement_valide"
CHAMP_MODELE_ARAMEX = "custom_contre_remboursement_aramex"
CHAMPS_ACCORD_VALIDE = ("profil_paiement", "type_profil", "depart_delai", "delais_tranches",
                        "libelle_profil", "jours_dette", "jours_echeance", "accord", "accord_commande", "aramex")


def modele_aramex(nom):
    if not nom or nom == TERMES_ARAMEX:
        return nom == TERMES_ARAMEX
    return bool(frappe.get_cached_value("Payment Terms Template", nom, CHAMP_MODELE_ARAMEX))


def condition_aramex():
    return dict(regle_comptant(), aramex=True, libelle_profil="Contre-remboursement Aramex à la livraison")


def regle_choisie(doc, heritee):
    if modele_aramex(doc.get("payment_terms_template")):
        return condition_aramex()
    choix = doc.get(CHAMP)
    if not choix:
        return heritee
    identifiant = next((k for k, p in PROFILS.items() if p["nom"] == choix), None)
    if not identifiant:
        frappe.throw("Condition de paiement inconnue.")
    verifier_client_mensuel(PROFILS[identifiant], doc.get("customer"))
    return appliquer_profil(dict(heritee or {"jours_dette": 0, "jours_echeance": 0},
                                 profil_paiement=identifiant, accord_commande=True))


def regle_client(client, jour=None):
    from customization_app.politique_paiement import regle_du_client, regles
    groupe = frappe.get_cached_value("Customer", client, "customer_group")
    return regle_du_client(regles(), client, groupe, getdate(jour))


def figer(doc, method=None):
    if not doc.meta.has_field(FIGE):
        return
    if doc.docstatus == 2 or not doc.customer:
        return
    regle = regle_choisie(doc, regle_client(doc.customer, doc.transaction_date))
    doc.flags.condition_comptant = bool(regle and regle.get("profil_paiement") == "comptant")
    if regle and regle.get("aramex"):
        doc.set(CHAMP, "")
    elif regle and regle.get("profil_paiement") == "comptant":
        limite = getdate(doc.delivery_date or doc.transaction_date)
        differe = any(t.mode_of_payment == "Dette non payée" and t.due_date and getdate(t.due_date) > limite
                      for t in doc.get("payment_schedule") or [])
        if differe or doc.payment_terms_template in ("Dette sur 3 fois", "3 fois par chèques", *MODELES_FACTURE.values()):
            frappe.throw("Le client est au comptant. Sélectionnez une condition particulière sur cette commande pour accorder un délai.")
    if doc.docstatus == 0:
        doc.set(FIGE, None)
        return
    doc.set(FIGE, json.dumps({k: regle[k] for k in CHAMPS_ACCORD_VALIDE if regle and k in regle}, ensure_ascii=False))


def accords_valides(commandes, customer=None):
    if not commandes or not frappe.get_meta("Sales Order").has_field(FIGE):
        return {}
    filtres = {"name": ["in", list(commandes)], "docstatus": 1}
    if customer:
        filtres["customer"] = customer
    rows = frappe.get_all("Sales Order", filters=filtres,
                          fields=["name", "payment_terms_template", "custom_retour_colis", CHAMP, FIGE])
    accords = {r.name: regle for r in rows if r.get(FIGE) and (regle := json.loads(r[FIGE]))}
    noms = {p["nom"]: cle for cle, p in {**ANCIENS_PROFILS, **PROFILS}.items()}
    # Pour l'historique, seul le modèle natif a toujours eu cette signification.
    # Une affectation faite aujourd'hui sur un autre modèle vaut à la prochaine validation.
    for r in rows:
        if not accords.get(r.name) and (r.payment_terms_template == TERMES_ARAMEX or r.custom_retour_colis):
            accords[r.name] = condition_aramex()
        elif not accords.get(r.name) and r.get(CHAMP) in noms:
            # Certaines ventes anciennes conservent le choix vendeur sans copie figée.
            accords[r.name] = appliquer_profil(dict(profil_paiement=noms[r[CHAMP]], accord_commande=True,
                                                     jours_dette=0, jours_echeance=0))
    # Le bordereau peut être créé après la validation. Le COD réellement confié
    # au transporteur fait foi, y compris si le client a déjà versé un acompte.
    autres = [r.name for r in rows if not accords.get(r.name, {}).get("aramex")]
    if autres:
        for commande in frappe.get_all("Suivi Aramex", filters={"commande": ["in", autres], "cod": [">", 0]},
                                       pluck="commande", distinct=True):
            accords[commande] = condition_aramex()
    return accords


def accords_pour_facture(doc):
    commandes = {i.get("sales_order") for i in doc.items if i.get("sales_order")}
    lignes_commande = {i.get("so_detail") for i in doc.items if i.get("so_detail") and not i.get("sales_order")}
    lignes_bl = {i.get("dn_detail") for i in doc.items if i.get("dn_detail") and not i.get("sales_order")}
    if lignes_bl:
        for ligne in frappe.get_all("Delivery Note Item", filters={"name": ["in", list(lignes_bl)]},
                                    fields=["against_sales_order", "so_detail"]):
            if ligne.against_sales_order:
                commandes.add(ligne.against_sales_order)
            elif ligne.so_detail:
                lignes_commande.add(ligne.so_detail)
    if lignes_commande:
        commandes.update(frappe.get_all("Sales Order Item", filters={"name": ["in", list(lignes_commande)],
                                        "parenttype": "Sales Order"}, pluck="parent"))
    accords = accords_valides(commandes, customer=doc.customer)
    return [accords.get(c) for c in commandes]
