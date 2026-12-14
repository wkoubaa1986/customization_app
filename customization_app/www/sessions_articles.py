import frappe


def get_context(context):
    from customization_app.sessions_articles.service import access
    context.no_cache = 1
    if frappe.session.user == "Guest":
        frappe.local.flags.redirect_location = "/login?redirect-to=/sessions-articles"
        raise frappe.Redirect
    access()
    context.gestionnaire = "System Manager" in frappe.get_roles()
    context.title = "Sessions Articles"
    return context
