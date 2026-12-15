"""Recette n° 49 sur mysite.localhost, depuis frappe-bench/sites.

../env/bin/python ../apps/customization_app/customization_app/tests/check_bon_validation_dev.py

Le client choisi est affiché uniquement dans le terminal DEV. La promotion de test reste sur la ligne
de cette commande, dans la transaction annulée. Aucune règle du catalogue n’est créée ni modifiée.
"""
import json
from unittest.mock import patch

import frappe
from frappe.utils import add_days, cint, flt, nowdate

from customization_app import bons_reduction as B
from customization_app import commande_technicien, majoration_carte

ARTICLE = "M-E-OD"
MONTANT = 10


def choisir_client():
    """Un particulier actif avec une commande d’entretien validée, sans bon en cours ni dette."""
    clients = frappe.db.sql_list("""
        select so.customer from `tabSales Order` so
        join `tabSales Order Item` i on i.parent = so.name
        join tabCustomer c on c.name = so.customer
        where so.docstatus = 1 and i.item_code = %s and so.grand_total > 0
          and c.disabled = 0 and c.customer_type = 'Individual' and so.selling_price_list = 'Vente standard'
        group by so.customer order by max(so.transaction_date) desc, so.customer limit 100
    """, ARTICLE)
    cfg = B.reglages()
    for client in clients:
        if B._client_exclu(client, cfg) or B.bons_valides(client, avec_site=True):
            continue
        if B.paiement(client, cfg)["niveau"] == "ok":
            return client
    raise RuntimeError("Aucun client éligible parmi les entretiens récents.")


def assurer_regle(ligne):
    """prix_services interdit de créer une promotion sur la main d’œuvre. En validation, ERPNext
    rejoue les noms déjà présents dans pricing_rules. Réutiliser une vraie remise sur la seule ligne d’essai."""
    if majoration_carte._a_une_regle(ligne):
        return "règle de l’article"
    regles = frappe.db.sql_list("""
        select name from `tabPricing Rule`
        where selling = 1 and disable = 0 and apply_on in ('Item Code', 'Item Group')
          and price_or_product_discount = 'Price' and rate_or_discount = 'Discount Percentage'
          and discount_percentage between 1 and 20 and ifnull(margin_rate_or_amount, 0) = 0
          and ifnull(mixed_conditions, 0) = 0 and ifnull(apply_rule_on_other, '') = ''
          and ifnull(coupon_code_based, 0) = 0 and ifnull(validate_applied_rule, 0) = 0
        order by discount_percentage, name limit 1
    """)
    if not regles:
        raise RuntimeError("Aucune règle de vente simple disponible pour reproduire le défaut.")
    ligne.pricing_rules = json.dumps(regles)
    return "règle existante attachée pour l’essai"


def brouillon(client):
    jour = nowdate()
    doc = frappe.new_doc("Sales Order")
    doc.update({"customer": client, "transaction_date": jour, "delivery_date": jour,
                "company": frappe.defaults.get_global_default("company"),
                "custom_type_de_transaction": "Vente directe sans BL et Facture",
                "selling_price_list": commande_technicien._liste_de_prix(client),
                "taxes_and_charges": "Vente Standard Sans Timbre Fiscale - A&S",
                "disable_rounded_total": 1, "ignore_pricing_rule": 0})
    doc.append("items", {"item_code": ARTICLE, "qty": 1, "delivery_date": jour,
                         "warehouse": commande_technicien._magasin()})
    doc.run_method("set_missing_values")
    doc.calculate_taxes_and_totals()
    origine = assurer_regle(doc.items[0])
    print(origine, doc.items[0].pricing_rules)
    commande_technicien._poser_echeancier(doc, [{"mode_of_payment": "Espèces", "payment_amount": doc.grand_total}])
    doc.insert()
    return frappe.get_doc("Sales Order", doc.name)


def mesures(doc):
    ligne, = doc.items
    echeance, = doc.payment_schedule
    assert ligne.item_code == ARTICLE and majoration_carte._a_une_regle(ligne)
    assert flt(echeance.payment_amount, 3) == flt(doc.grand_total, 3), "Échéance différente du total."
    return {"prix": flt(ligne.rate, 3), "bon": flt(doc.get(B.CHAMP_MONTANT), 3),
            "total": flt(doc.grand_total, 3), "échéance": flt(echeance.payment_amount, 3)}


def verifier_validation(doc, bon):
    avant = mesures(doc)
    print("Brouillon", avant)
    assert doc.docstatus == 0 and doc.get(B.CHAMP_BON) == bon.name
    assert avant["bon"] == MONTANT and avant["prix"] == flt(doc.items[0].price_list_rate - MONTANT, 3)
    assert avant["total"] == avant["prix"] > 0
    appliquer = B.appliquer_sur_commande
    prix_rejoues = []

    def observer(commande, method=None):
        if commande.name == doc.name and commande.get("_action") == "submit":
            prix_rejoues.append(flt(commande.items[0].rate, 3))
        return appliquer(commande, method)

    with patch.object(B, "appliquer_sur_commande", observer):
        doc.submit()
    doc.reload()
    bon.reload()
    apres = mesures(doc)
    print("Prix à l’entrée du hook au submit", prix_rejoues, "Commande validée", apres)
    assert prix_rejoues and prix_rejoues[0] != avant["prix"], "La règle n’a pas écrasé la réduction au submit."
    assert doc.docstatus == 1 and doc.get(B.CHAMP_BON) == bon.name and apres == avant
    assert (bon.statut, bon.commande, flt(bon.montant_applique, 3)) == (B.UTILISE, doc.name, MONTANT)
    paiements = frappe.get_all("Payment Entry", filters={"custom_source_sales_order": doc.name, "docstatus": 1},
                               pluck="paid_amount")
    assert [flt(p, 3) for p in paiements] == [avant["total"]], "Paiement absent, en double ou de montant incorrect."
    assert frappe.db.exists("Delivery Note Item", {"against_sales_order": doc.name}), "BL non généré."


def recette():
    client = choisir_client()
    print("Client DEV", client, "Article", ARTICLE, flush=True)
    bon = frappe.new_doc(B.DOCTYPE)
    bon.update({"client": client, "motif": "Geste commercial", "type_reduction": B.MONTANT_FIXE,
                "montant": MONTANT, "valable_jusquau": add_days(nowdate(), 1)})
    bon.insert()  # La création directe ne passe pas par offrir() et ne prévient pas le client.
    doc = brouillon(client)
    verifier_validation(doc, bon)
    return bon.name, doc.name


def main():
    if getattr(frappe.local, "initialised", False):
        raise RuntimeError("Lancer ce script dans son propre processus depuis frappe-bench/sites.")
    frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
    try:
        if not cint(frappe.conf.developer_mode) or frappe.conf.articles_session_id or not __debug__:
            raise RuntimeError("Recette réservée au DEV de référence, avec les assertions activées.")
        frappe.connect()
        with (
            patch.object(frappe.local.db, "commit", return_value=None),
            patch("frappe.model.document.Document.run_notifications"),
            patch("frappe.model.document.run_webhooks"),
            patch.object(frappe, "enqueue"),
            patch.object(frappe, "sendmail"),
            patch("requests.sessions.Session.request", side_effect=AssertionError("Appel HTTP interdit en recette.")),
        ):
            try:
                bon, commande = recette()
            finally:
                frappe.db.rollback()
            for doctype, filtre in (
                (B.DOCTYPE, bon), ("Sales Order", commande), ("Payment Entry", {"custom_source_sales_order": commande}),
                ("Payment Entry Reference", {"reference_doctype": "Sales Order", "reference_name": commande}),
                ("Delivery Note Item", {"against_sales_order": commande}), ("Sales Invoice Item", {"sales_order": commande}),
            ):
                assert not frappe.db.exists(doctype, filtre), f"{doctype} encore présent après rollback."
            print("OK · Bon, commande et pièces liées absents après rollback.")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
