"""Arbitrage quotidien des appels et SMS de relance d’entretien, tous appareils confondus."""
import frappe
from frappe.utils import getdate


def occupes(jour, pour_sms=False):
    """Anticiper avant le plafond. Les appels programmés ce matin ont priorité sur les SMS."""
    clients = set(frappe.db.sql_list(
        "select name from tabCustomer where custom_contact_entretien_le = %s", (jour,)))
    if pour_sms:
        clients.update(frappe.db.sql_list("""
            select a.client from `tabAppelle Client` a join `tabListe Appelle Entretien` l on l.name=a.parent
            where l.docstatus=0 and l.date=%s and ifnull(a.a_été_appelé,0)=0""", (jour,)))
    return clients


def disponibles(candidats, jour):
    exclus = occupes(jour, pour_sms=True)
    return [c for c in candidats if c["client"] not in exclus]


def disponible_sous_verrou(client, jour):
    """Le verrou court jusqu’à la fin de la transaction, même si l’envoi échoue."""
    precedent = frappe.db.get_value("Customer", client, "custom_contact_entretien_le", for_update=True)
    return not precedent or getdate(precedent) < getdate(jour)


def noter(client, jour):
    frappe.db.set_value("Customer", client, "custom_contact_entretien_le", jour)


def reserver(client, jour):
    """Appel enregistré ou campagne qui annule sa transaction en cas d’échec."""
    if not disponible_sous_verrou(client, jour):
        return False
    noter(client, jour)
    return True
