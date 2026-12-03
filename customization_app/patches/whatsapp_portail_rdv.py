"""WhatsApp de Salma (25 511 119, sa précision du 03/12/2026) dans « Config Portail RDV » : affiché sur le portail de
rendez-vous et envoyé au site (contact.whatsapp, à côté de « Appelez-nous »). Posé seulement si le champ est vide."""
import frappe

WHATSAPP = "25511119"


def execute():
	if not frappe.db.exists("DocType", "Config Portail RDV"):
		return
	if frappe.db.get_single_value("Config Portail RDV", "whatsapp"):
		return
	frappe.db.set_single_value("Config Portail RDV", "whatsapp", WHATSAPP)
	frappe.db.commit()
