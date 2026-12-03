"""MAT-DN-2026-05980 (Mohamed Attaoui) : date du BL = jour de sa validation (sa demande du 03/12/2026).

Créé et daté le 05/11/2026 18:27, il a attendu le magasin et n'a été validé que le 02/12/2026 à 17:09 (Hedi Ibidhi).
Validé avant `date_bl`, il a gardé la date du 05/11 : ses 13 sorties de stock et son coût des marchandises vendues
(2 673,867) tombaient en novembre.

Redaté SANS annulation (le numéro reste, rien n'est facturé) :
  1. le BL, ses écritures de stock et ses écritures comptables passent au 02/12/2026 17:09:16 ;
  2. le stock de ses articles est recalculé depuis le 05/11 (un « Repost Item Valuation » « Item and Warehouse »
     par article de stock, traité par le planificateur) : les mouvements du 05/11 au 02/12 comptaient une sortie
     qui n'avait pas encore eu lieu, et le coût de la sortie suit le taux du 02/12.

Garde-fou : ne fait rien si le BL n'est plus validé ou plus daté du 05/11 (déjà redaté, ou repris entre-temps).
"""
import frappe
from frappe.utils import get_datetime

from customization_app.reposting_bl_supprime import _est_article_de_stock, paires_stock

BL = "MAT-DN-2026-05980"
ANCIENNE_DATE = "2026-11-05"
NOUVELLE_DATE, NOUVELLE_HEURE = "2026-12-02", "17:09:16"


def execute():
	bl = frappe.db.get_value("Delivery Note", BL, ["docstatus", "posting_date", "posting_time", "company"],
							 as_dict=True)
	if not bl or bl.docstatus != 1 or str(bl.posting_date) != ANCIENNE_DATE:
		return
	ancienne_heure = str(bl.posting_time)
	moment = get_datetime(f"{NOUVELLE_DATE} {NOUVELLE_HEURE}")

	frappe.db.sql("""update `tabDelivery Note` set posting_date = %s, posting_time = %s, set_posting_time = 1
					 where name = %s""", (NOUVELLE_DATE, NOUVELLE_HEURE, BL))
	frappe.db.sql("""update `tabStock Ledger Entry` set posting_date = %s, posting_time = %s, posting_datetime = %s
					 where voucher_type = 'Delivery Note' and voucher_no = %s and is_cancelled = 0""",
				  (NOUVELLE_DATE, NOUVELLE_HEURE, moment, BL))
	frappe.db.sql("""update `tabGL Entry` set posting_date = %s
					 where voucher_type = 'Delivery Note' and voucher_no = %s and is_cancelled = 0""",
				  (NOUVELLE_DATE, BL))

	lignes = frappe.get_all("Delivery Note Item", filters={"parent": BL}, fields=["item_code", "warehouse"])
	for code, entrepot in paires_stock(lignes, _est_article_de_stock):
		repost = frappe.get_doc({
			"doctype": "Repost Item Valuation",
			"based_on": "Item and Warehouse",
			"item_code": code,
			"warehouse": entrepot,
			"posting_date": ANCIENNE_DATE,
			"posting_time": ancienne_heure,
			"company": bl.company,
			"allow_negative_stock": 1,
			"allow_zero_rate": 0,
		})
		repost.flags.ignore_links = True
		repost.flags.ignore_permissions = True
		repost.submit()

	frappe.get_doc("Delivery Note", BL).add_comment(
		"Info", "Date ramenée au jour de sa validation (02/12/2026 17:09) au lieu du 05/11/2026 (demande du "
				"03/12/2026) : écritures de stock et comptables déplacées, stock recalculé depuis le 05/11.")
