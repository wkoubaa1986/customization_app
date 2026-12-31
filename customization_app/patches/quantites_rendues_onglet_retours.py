"""Les BL de retour faits depuis Stock > Retours ne comptaient pas la quantité rendue sur la commande (corrigé le 31/12/2026)."""
import frappe

from customization_app.per_delivered_montant import aligner_commande


def execute():
    for nom in frappe.db.sql_list("""
        SELECT DISTINCT d.name FROM `tabDelivery Note` d JOIN `tabDelivery Note Item` i ON i.parent=d.name
        JOIN `tabSales Order Item` s ON s.name=i.so_detail JOIN `tabSales Order` so ON so.name=s.parent
        WHERE d.docstatus=1 AND d.is_return=1 AND d.posting_date>='2026-12-30' AND so.docstatus=1 AND so.status!='Closed'
    """):
        doc = frappe.get_doc("Delivery Note", nom)
        doc.update_prevdoc_status()
        for commande in {l.against_sales_order for l in doc.items if l.against_sales_order}:
            aligner_commande(commande)
