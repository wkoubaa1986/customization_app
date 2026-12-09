def execute():
    import frappe
    frappe.reload_doc("customize_erpnext", "doctype", "arrete_prime")
    frappe.clear_cache(doctype="Arrete Prime")
