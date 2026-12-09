def execute():
    import frappe
    frappe.reload_doc("customize_erpnext", "doctype", "decision_perte_prime")
    frappe.clear_cache(doctype="Decision Perte Prime")
