"""Reprendre une seule fois la ristourne des commandes sur leur facture."""
import json

import frappe
from frappe import _
from frappe.utils import flt

from customization_app import remise_retour

STATE_FIELD = "custom_ristourne_commandes"


def apply_order_discounts(doc, method=None):
    if doc.get("is_return") or doc.get("is_pos") or doc.docstatus == 2:
        return
    if doc.flags.facture_recreee:
        # Encaisser une dette annule la facture et la recrée à l'identique : même remise, même suivi, aucun recalcul.
        return

    # Une valeur envoyée par le navigateur ne doit pas transformer une remise
    # manuelle en remise automatique : lire l'état enregistré.
    previous = doc.get_doc_before_save()
    if not previous and doc.get("amended_from"):
        # La remise est recopiée de la facture annulée, son suivi (no_copy) non.
        previous = frappe.get_doc(doc.doctype, doc.amended_from)
    state = json.loads(previous.get(STATE_FIELD) or "{}") if previous else {}
    returned = remise_retour.lire(previous.get(remise_retour.CHAMP)) if previous else {}
    precision = doc.precision("discount_amount") or 3
    on_total = not flt(doc.additional_discount_percentage) and doc.apply_discount_on == "Grand Total"
    automatic = bool(state or returned.get("montant")) and on_total and (
        flt(doc.discount_amount, precision) == flt(state.get("amount", 0) + returned.get("montant", 0), precision)
    )
    orders = sorted({row.sales_order for row in doc.get("items") if row.get("sales_order")})
    eligible = []
    for order in orders:
        # Verrou commun aux factures concurrentes d'une même commande.
        rows = frappe.db.sql(
            """SELECT discount_amount, currency, company FROM `tabSales Order`
               WHERE name=%s AND docstatus=1 FOR UPDATE""", (order,), as_dict=True
        )
        if not rows or not flt(rows[0].discount_amount):
            continue
        # Un brouillon ultérieur sans ristourne ne dépossède pas celui qui
        # la porte déjà. Une commande nouvellement ajoutée vérifie toutes
        # les autres factures, même si notre brouillon est plus ancien.
        owned_since = doc.creation if automatic and order in state.get("orders", []) else None
        used = frappe.db.sql(
            """SELECT si.name FROM `tabSales Invoice Item` sii
               JOIN `tabSales Invoice` si ON si.name=sii.parent
               WHERE sii.sales_order=%s AND si.docstatus<2 AND si.name!=%s
               AND si.is_return=0
               AND (%s IS NULL OR si.creation<%s
                    OR (si.creation=%s AND si.name<%s))
               LIMIT 1 FOR UPDATE""",
            (order, doc.name or "", owned_since,
             doc.creation, doc.creation, doc.name or "")
        )
        if used:
            continue
        if rows[0].currency != doc.currency or rows[0].company != doc.company:
            frappe.throw(_("La ristourne de la commande {0} nécessite la même devise et société.").format(order))
        eligible.append((order, flt(rows[0].discount_amount)))

    amount = flt(sum(value for _, value in eligible), precision)
    if not previous and amount > 0 and on_total and flt(doc.discount_amount, precision) == amount:
        # « Créer > Facture » recopie la ristourne de la commande : ce n'est pas une remise saisie.
        automatic = True
    manual = not automatic and (
        flt(doc.discount_amount) or flt(doc.additional_discount_percentage)
    )
    doc.set(STATE_FIELD, None)
    if manual:
        doc.set(remise_retour.CHAMP, None)
        if amount > 0:
            frappe.msgprint(
                _("Ristourne des commandes : {0} {1}. La remise saisie est conservée.")
                .format(amount, doc.currency), indicator="blue", alert=True
            )
        return
    fixed = sum(flt(row.tax_amount) for row in doc.get("taxes") or [] if row.charge_type == "Actual")
    returned = remise_retour.calculer(
        doc, max(0, flt(flt(doc.grand_total) + flt(doc.discount_amount) - fixed - amount, precision)))
    advances_changed = remise_retour.poser(doc, returned)
    total = flt(amount + returned["montant"], precision)
    if total > 0 or automatic or advances_changed:
        doc.apply_discount_on = "Grand Total"
        doc.additional_discount_percentage = 0
        doc.discount_amount = total
        if amount > 0:
            doc.set(STATE_FIELD, json.dumps({"amount": amount, "orders": [x[0] for x in eligible]}))
        # Les anciennes avances peuvent dépasser le nouveau total après remise.
        if doc.get("allocate_advances_automatically"):
            doc.set("advances", [])
        elif advances_changed:
            doc.set("advances", remise_retour.sans_les_avoirs_deduits(doc, doc.get("advances") or []))
        doc.calculate_taxes_and_totals()
        # Le contrôleur a calculé les avances avant ce hook validate.
        if doc.get("allocate_advances_automatically"):
            doc.set_advances()
            doc.calculate_taxes_and_totals()
        doc.set_payment_schedule()
        if returned["montant"]:
            frappe.msgprint(remise_retour.texte_mention(returned), indicator="blue", alert=True)
