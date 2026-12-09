"""Installation ciblée des plafonds B2B et du marqueur de ristourne."""
import json
from pathlib import Path
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    frappe.reload_doc("customize_erpnext", "doctype", "plafond_client_b2b")
    create_custom_fields({"Sales Order": [{
        "fieldname":"custom_ristourne_applied_amount", "label":"Ristourne appliquée (suivi)",
        "fieldtype":"Currency", "precision":"3", "insert_after":"custom_appliquer_ristourne",
        "hidden":1, "read_only":1, "no_copy":1, "default":"0",
    }]})
    if "booking_ristourne" in frappe.get_installed_apps():
        fixture = json.loads(Path(frappe.get_app_path("booking_ristourne", "fixtures", "client_script.json")).read_text())
        source = next(r for r in fixture if r["name"] == "Ristourne")
        if frappe.db.exists("Client Script", "Ristourne"):
            doc = frappe.get_doc("Client Script", "Ristourne")
            if doc.script != source["script"]:
                doc.script = source["script"]
                doc.save()
    frappe.clear_cache(doctype="Sales Order")
    frappe.clear_cache(doctype="Plafond Client B2B")
