"""Champs de suivi pour les nouvelles relances. Aucune reprise de l’historique."""
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def champ(nom, libelle, type_champ, apres, **options):
    return dict(fieldname=nom, fieldtype=type_champ, label=libelle, insert_after=apres,
                module="Customize erpnext", no_copy=1, read_only=1, **options)


def execute():
    create_custom_fields({
        "Customer": [
            champ("custom_contact_entretien_le", "Dernier contact de relance entretien", "Date",
                  "customer_name", hidden=1),
        ],
        "Sales Order": [
            champ("custom_appareils_entretien", "Appareils entretenus", "Small Text", "delivery_date", hidden=1),
            champ("custom_suivi_entretien", "Suivi de l’entretien", "Data", "custom_appareils_entretien",
                  depends_on="eval:doc.custom_suivi_entretien", in_standard_filter=1),
        ],
        "Maintenance Schedule Detail": [
            champ("custom_pieces_achetees", "Pièces achetées", "Small Text", "scheduled_date", allow_on_submit=1),
        ],
    })

    # Appelle Client est un DocType personnalisé, ses champs sont des DocField.
    dt = frappe.get_doc("DocType", "Appelle Client")
    existants = {f.fieldname for f in dt.fields}
    ajoutes = False
    for nom, libelle, type_champ, cache in (
        ("custom_tentative_le", "Appel effectué le", "Datetime", 0),
        ("custom_appareils_relance", "Appareils de la ligne", "Small Text", 1),
        ("custom_appareils_confirmes", "Appareils confirmés", "Small Text", 1),
        ("custom_transmis", "Deuxième appel traité", "Check", 1),
    ):
        if nom not in existants:
            dt.append("fields", dict(fieldname=nom, label=libelle, fieldtype=type_champ,
                                     read_only=1, no_copy=1, hidden=cache))
            ajoutes = True
    if ajoutes:
        dt.save(ignore_permissions=True)
    frappe.clear_cache(doctype="Appelle Client")
    frappe.clear_cache(doctype="Liste Appelle Entretien")
