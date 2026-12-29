"""Reprise SCPS du 29/12/2026 — second passage (30/12/2026).

Le premier passage (`caisse_scps_29_12`, migration du 30/12 à 00:28) s'est arrêté sans rien écrire, sur un
`PermissionError`. Dans un patch, Frappe ignore les « Custom DocPerm » du site (`frappe/model/meta.py`,
`set_custom_permissions` : rien si `in_patch`) ; or c'est par eux que le titulaire de la caisse (rôle Sales User)
a le droit d'annuler et de recréer les paiements — ce que fait, sous son nom, le Server Script « Traitement des
encaissement ». La reprise elle-même est inchangée : seuls les droits habituels du site sont rétablis le temps de
la jouer, puis le mode patch est remis.

Mêmes gardes que le premier passage : état différent ou déjà corrigé → rien n'est écrit.
"""
from contextlib import contextmanager

import frappe
from frappe.cache_manager import clear_doctype_cache

from customization_app.patches import caisse_scps_29_12 as premier
from customization_app.patches.caisse_reprises_29_12 import executer


@contextmanager
def droits_habituels():
    avant = frappe.local.flags.in_patch
    frappe.local.flags.in_patch = False
    # Les fiches de DocType mises en cache depuis le début de la migration n'ont pas les droits du site.
    clear_doctype_cache()
    try:
        yield
    finally:
        frappe.local.flags.in_patch = avant
        clear_doctype_cache()


def _reprendre():
    with droits_habituels():
        return premier._reprendre()


def execute():
    executer("scps", _reprendre)
