"""Activation explicite des droits demandés pour le MCP DEV, jamais une migration prod."""
import frappe

ROLE = "Medias Documents MCP DEV"
UTILISATEUR = "assistant.chatgpt@aquaworld.local"
DROITS = {
    "Item": ("read", "write"),
    "Brand": ("read",),
    # Le studio liste les manuels et les en-têtes même si le dossier n’en utilise aucun.
    "Manuel Article": ("read",),
    "Letter Head": ("read",),
    "Format Fiche": ("read", "create"),
    "Dossier Produit": ("read", "write", "create"),
    "Document Produit": ("read", "write", "create"),
}


def _verifier_site():
    if frappe.local.site != "mysite.localhost" or not frappe.conf.get("developer_mode"):
        frappe.throw("Activation réservée au site DEV mysite.localhost.", frappe.PermissionError)
    frappe.only_for("System Manager")


def retablir_apres_restauration():
    """Rétablir les droits déjà activés en DEV après l'import de la base de production."""
    _verifier_site()
    if not frappe.conf.get("assistant_catalogue_dev"):
        return {"site": frappe.local.site, "retabli": False, "motif": "Catalogue MCP DEV désactivé."}
    return dict(executer(), retabli=True)


def executer():
    _verifier_site()
    if not frappe.conf.get("assistant_catalogue_dev"):
        frappe.throw("Le catalogue MCP DEV doit être activé.", frappe.PermissionError)
    user = frappe.get_doc("User", UTILISATEUR)
    from frappe.permissions import add_permission, update_permission_property
    if not frappe.db.exists("Role", ROLE):
        frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 0}).insert()
    for doctype, droits in DROITS.items():
        if not frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": ROLE, "permlevel": 0, "if_owner": 0}):
            add_permission(doctype, ROLE, 0, ptype="read")
        for droit in droits:
            update_permission_property(doctype, ROLE, 0, droit, 1)
    user.add_roles("Assistant ChatGPT", "Assistant Articles", ROLE)
    frappe.clear_cache(user=UTILISATEUR)
    return {"site": frappe.local.site, "utilisateur": UTILISATEUR, "role": ROLE, "droits": DROITS}
