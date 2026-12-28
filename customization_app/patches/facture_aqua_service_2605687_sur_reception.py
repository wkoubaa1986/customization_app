"""AQUA SERVICE, facture n° 2605687 du 10/12/2026 : rattacher la facture à sa réception (décision du 28/12/2026).

La livraison est entrée DEUX fois en stock : par la réception MAT-PRE-2026-00014 (née de la saisie en caisse de
Jamel, commande PUR-ORD-2026-00012), puis par la facture ACC-PINV-2026-00138, saisie à la main avec « Mettre à jour
le stock » et validée le 11/12 à la place de la facture préparée depuis la réception (ACC-PINV-2026-00137, annulée
puis supprimée). Résultat : 1 antiscalant 25 kg et 1 pompe à palettes 800 L/H inox de trop, une commande et une
réception restées « À facturer », 691,353 DT laissés en « Stock reçus mais non facturés ».

Le correctif garde la facture, son numéro, sa TVA (19 % / 7 %) et ses règlements par traites. Il en fait une facture
DE LA RÉCEPTION : son entrée en stock est retirée, ses lignes pointent la réception et la commande, le timbre de
1 DT glissé dans le prix de la pompe redevient une ligne « Timbre Fiscal » (le prix de la ligne est celui de la
réception), les écritures sont refaites. Le total TTC ne change pas.

Chaque effet passe par les fonctions qu'ERPNext appelle lui-même à l'annulation puis à la validation d'une facture
d'achat ; la pièce n'est ni annulée ni renumérotée. Rejouable : `bench --site <site> execute
customization_app.patches.facture_aqua_service_2605687_sur_reception.corriger`. Un état inattendu ou un refus
(stock qui deviendrait négatif, par exemple) n'arrête pas la migration : rien n'est écrit, le motif part dans le
journal des erreurs.
"""
import frappe
from frappe.utils import flt

FACTURE = "ACC-PINV-2026-00138"
RECEPTION = "MAT-PRE-2026-00014"
COMMANDE = "PUR-ORD-2026-00012"
NUMERO = "2605687"
TTC = 771.000
TIMBRE = 1.000
COMPTE_TIMBRE = "Timbre Fiscal - A&S"
TITRE = "Facture AQUA SERVICE 2605687 sur sa réception"
MARQUE = "Correctif du 28/12/2026 : facture rattachée à la réception"


class EtatInattendu(Exception):
    pass


def _lignes_reception():
    return {r.item_code: r for r in frappe.get_all(
        "Purchase Receipt Item", filters={"parent": RECEPTION, "docstatus": 1},
        fields=["name", "item_code", "qty", "rate", "purchase_order", "purchase_order_item", "billed_amt"])}


def etat():
    """→ "absent" (site sans ces pièces), "fait", ou "a_corriger". Lève EtatInattendu pour tout autre cas."""
    if not frappe.db.exists("Purchase Invoice", FACTURE) or not frappe.db.exists("Purchase Receipt", RECEPTION):
        return "absent"
    f = frappe.db.get_value("Purchase Invoice", FACTURE,
                            ["docstatus", "update_stock", "bill_no", "supplier", "grand_total", "is_return"], as_dict=True)
    r = frappe.db.get_value("Purchase Receipt", RECEPTION, ["docstatus", "supplier", "per_billed"], as_dict=True)
    if f.bill_no != NUMERO or f.supplier != r.supplier:
        raise EtatInattendu(f"{FACTURE} ne porte plus la facture n° {NUMERO} du fournisseur de {RECEPTION}")
    if f.docstatus != 1 or r.docstatus != 1 or f.is_return:
        raise EtatInattendu(f"{FACTURE} ou {RECEPTION} n'est plus validée")
    if flt(f.grand_total, 3) != TTC:
        raise EtatInattendu(f"{FACTURE} ne fait plus {TTC} TTC")
    lignes = frappe.get_all("Purchase Invoice Item", filters={"parent": FACTURE},
                            fields=["item_code", "qty", "purchase_receipt", "pr_detail"])
    recues = _lignes_reception()
    if sorted((l.item_code, flt(l.qty)) for l in lignes) != sorted((c, flt(x.qty)) for c, x in recues.items()):
        raise EtatInattendu(f"les lignes de {FACTURE} ne sont plus celles de {RECEPTION}")
    liees = [l for l in lignes if l.purchase_receipt]
    entrees = frappe.db.count("Stock Ledger Entry", {"voucher_type": "Purchase Invoice", "voucher_no": FACTURE, "is_cancelled": 0})
    if not f.update_stock and len(liees) == len(lignes) and not entrees \
            and all(l.purchase_receipt == RECEPTION for l in liees):
        return "fait"
    if f.update_stock and not liees and entrees == len(lignes) and flt(r.per_billed) == 0:
        return "a_corriger"
    raise EtatInattendu(f"{FACTURE} est dans un état intermédiaire (stock {f.update_stock}, {len(liees)} ligne(s) liée(s), "
                        f"{entrees} entrée(s) en stock, réception facturée à {r.per_billed} %)")


def _defaire_effets(doc):
    """Retire l'entrée en stock et les écritures de la facture, comme `on_cancel`, sans annuler la pièce."""
    doc.docstatus = 2
    try:
        doc.update_stock_ledger()
        doc.make_gl_entries_on_cancel()
        doc.repost_future_sle_and_gle()   # les sorties postérieures sont réévaluées par la tâche de recalcul du stock
    finally:
        doc.docstatus = 1


def _rattacher(doc):
    """La pièce devient une facture de la réception : liens, prix de la réception, timbre en ligne de taxe."""
    recues = _lignes_reception()
    compte = frappe.get_cached_value("Company", doc.company, "stock_received_but_not_billed")
    if not compte or not frappe.db.exists("Account", COMPTE_TIMBRE):
        raise EtatInattendu("compte « Stock reçus mais non facturés » ou « Timbre Fiscal » introuvable")
    ht_avant = flt(doc.net_total, 3)
    doc.update_stock = 0
    for ligne in doc.items:
        recue = recues[ligne.item_code]
        ligne.purchase_receipt, ligne.pr_detail = RECEPTION, recue.name
        ligne.purchase_order, ligne.po_detail = recue.purchase_order, recue.purchase_order_item
        ligne.expense_account = compte
        if flt(ligne.rate, 3) != flt(recue.rate, 3):
            ligne.rate = flt(recue.rate, 3)
            ligne.price_list_rate = ligne.discount_percentage = ligne.discount_amount = 0
    doc.calculate_taxes_and_totals()
    if flt(ht_avant - doc.net_total, 3) != TIMBRE:
        raise EtatInattendu(f"l'écart de prix avec la réception est de {flt(ht_avant - doc.net_total, 3)}, pas le timbre de {TIMBRE}")
    timbre = doc.append("taxes", {
        "charge_type": "Actual", "account_head": COMPTE_TIMBRE, "tax_amount": TIMBRE, "description": "Timbre Fiscal",
        "category": "Total", "add_deduct_tax": "Add", "cost_center": doc.taxes[0].cost_center if doc.taxes else None})
    doc.calculate_taxes_and_totals()
    for ligne in doc.items:
        if flt(ligne.rate, 3) != flt(recues[ligne.item_code].rate, 3):
            raise EtatInattendu(f"prix de {ligne.item_code} différent de celui de la réception après calcul")
    if flt(doc.grand_total, 3) != TTC:
        raise EtatInattendu(f"le total recalculé fait {doc.grand_total} au lieu de {TTC}")
    doc.db_update()
    for enfant in doc.items + doc.taxes:
        if enfant is timbre:
            enfant.docstatus = 1
            enfant.db_insert()
        else:
            enfant.db_update()


def _poser_effets():
    """Effets d'une facture de réception, comme `on_submit` : commande et réception facturées, écritures."""
    doc = frappe.get_doc("Purchase Invoice", FACTURE)
    doc.update_status_updater_args()
    doc.update_prevdoc_status()
    doc.update_billing_status_in_pr()
    doc.make_gl_entries()
    return doc


def corriger():
    quoi = etat()
    if quoi != "a_corriger":
        print(f"{TITRE} : {'déjà fait' if quoi == 'fait' else 'pièces absentes de ce site'}, rien à faire.")
        return quoi
    doc = frappe.get_doc("Purchase Invoice", FACTURE, for_update=True)
    doit_avant = flt(doc.outstanding_amount, 3)
    _defaire_effets(doc)
    _rattacher(doc)
    doc = _poser_effets()
    doc.reload()
    if flt(doc.outstanding_amount, 3) != doit_avant:
        raise EtatInattendu(f"le reste à payer passe de {doit_avant} à {doc.outstanding_amount}")
    if etat() != "fait":
        raise EtatInattendu("contrôle final en échec")
    texte = (f"{MARQUE} {RECEPTION} (commande {COMMANDE}). La livraison était entrée deux fois en stock : l'entrée "
             f"faite par cette facture est retirée, celle de la réception reste. Timbre de 1 DT sorti du prix de la "
             f"pompe ; total TTC et règlements inchangés.")
    doc.add_comment("Info", texte)
    frappe.get_doc("Purchase Receipt", RECEPTION).add_comment("Info", f"{MARQUE} : facturée par {FACTURE}.")
    print(f"{TITRE} : corrigé.")
    return "corrige"


def execute():
    frappe.db.savepoint("facture_aqua_2605687")
    try:
        corriger()
    except Exception:
        frappe.db.rollback(save_point="facture_aqua_2605687")
        frappe.log_error(title=f"{TITRE} : NON appliqué", message=frappe.get_traceback())
        print(f"{TITRE} : NON appliqué (voir le journal des erreurs), rien n'a été écrit.")
