"""Server Script « update_list_tel » (Contact, After Save) : garde-fou « contact sans client » (03/12/2026).

Le script recopie les numéros des contacts d'un CLIENT dans Customer.custom_liste_telephone (connexion de la fiche
client B2B). Il faisait frappe.get_doc("Customer", None) pour un contact qui n'est lié à aucun client — celui qu'ERPNext
crée avec chaque prospect (Lead), ou un contact de fournisseur — et faisait échouer l'enregistrement : « Customer None
not found ». Vu en créant les prospects du formulaire « Devenir client pro » (demandes_site) ; tabLead était vide.

Même calcul, seulement quand un client est lié. Script remplacé seulement s'il est encore l'original (sinon : signalé,
rien touché).
"""
import frappe

NOM = "update_list_tel"
LIGNE_FAUTIVE = 'customer=frappe.get_doc("Customer", customer_name)'

NOUVEAU = '''# Numéros des contacts d'un CLIENT → Customer.custom_liste_telephone (connexion de la fiche client B2B).
# Contact sans client (prospect / Lead, fournisseur…) : rien à faire (patch update_list_tel_sans_client, 03/12/2026).
customer_name = frappe.db.get_value("Dynamic Link", {"parenttype": "Contact", "parent": doc.name, "link_doctype": "Customer"}, "link_name")
if customer_name:
    phone_numbers = []
    contacts = frappe.get_all("Contact", filters={"link_doctype": "Customer", "link_name": customer_name})
    for contact in contacts:
        contact_doc = frappe.get_doc("Contact", contact.name)
        for phone in contact_doc.phone_nos:
            phone_numbers.append(phone.phone)
        if contact_doc.mobile_no != "" and not(contact_doc.mobile_no in phone_numbers):
            phone_numbers.append(contact_doc.mobile_no)
    phone_numbers = list(set(phone_numbers))
    try:
        frappe.db.set_value("Customer", customer_name, "custom_liste_telephone", "\\n".join(phone_numbers))
    except Exception:
        pass
'''


def execute():
	if not frappe.db.exists("Server Script", NOM):
		return
	script = frappe.db.get_value("Server Script", NOM, "script") or ""
	if "if customer_name:" in script:
		return
	if LIGNE_FAUTIVE not in script:
		frappe.log_error("Patch update_list_tel_sans_client",
						 "Server Script « %s » modifié depuis le 03/12/2026 : garde-fou NON posé, à revoir." % NOM)
		return
	doc = frappe.get_doc("Server Script", NOM)
	doc.script = NOUVEAU
	doc.flags.ignore_permissions = True
	doc.save()
