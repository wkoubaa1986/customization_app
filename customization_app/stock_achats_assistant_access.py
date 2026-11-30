"""Accès nominatif à l’assistant ; les droits métier restent vérifiés séparément."""

import frappe
from frappe import _


ALLOWED_USERS = frozenset({
    "hedi.ibidhi@gmail.com",
    "koubaawassim@gmail.com",
    "sadokaquaworld@gmail.com",
})


def is_allowed(user=None):
    user = user if user is not None else getattr(frappe.session, "user", "Guest")
    return isinstance(user, str) and user in ALLOWED_USERS


def require_access(user=None):
    if not is_allowed(user):
        frappe.throw(_("L’assistant Stock & achats n’est pas ouvert à votre compte."), frappe.PermissionError)


def boot_session(bootinfo):
    # Le navigateur reçoit seulement sa décision d’affichage, jamais la liste
    # nominative. L’accès est revérifié côté serveur pour chaque requête.
    bootinfo["stock_achats_assistant_allowed"] = is_allowed()
