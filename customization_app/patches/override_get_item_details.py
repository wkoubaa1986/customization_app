# customization_app/patches/override_get_item_details.py

import importlib
import sys
import types

def apply():
    # alias for app_ready hook
    return execute()
def execute():
    print("🔧 Applying override for get_item_details...")

    # import your override
    from customization_app.get_item_details import get_item_details as my_get_item_details

    # load the original ERPNext module
    target = importlib.import_module("erpnext.stock.get_item_details")

    # save original
    old = getattr(target, "get_item_details", None)

    if not hasattr(target, "_orig_get_item_details"):
        setattr(target, "_orig_get_item_details", old)

    # replace it on the source module
    setattr(target, "get_item_details", my_get_item_details)

    # Fix all modules that imported it as “from … import get_item_details”
    for name, mod in list(sys.modules.items()):
        if not isinstance(mod, types.ModuleType):
            continue

        if hasattr(mod, "get_item_details") and getattr(mod, "get_item_details") is old:
            setattr(mod, "get_item_details", my_get_item_details)

    # ERPNext v15.123 : la validation d'un document (set_missing_item_details) appelle `_get_item_details`, qui lit
    # `validate_item_details` du module d'ERPNext — le remplacement ci-dessus ne la couvre pas. Un modèle stocké (AP-C,
    # AP-P…) n'est autorisé QUE sur un achat d'import (« ces trucs-là sont autorisés que pour les imports », 09/12/2026) :
    # ailleurs, la règle d'ERPNext (« is a template ») s'applique.
    if not hasattr(target, "_orig_validate_item_details"):
        setattr(target, "_orig_validate_item_details", getattr(target, "validate_item_details", None))
    setattr(target, "validate_item_details", validate_item_details_import)

    print("✅ get_item_details override applied.")


ACHATS = ("Purchase Order", "Purchase Receipt", "Purchase Invoice")
GROUPE_IMPORT = "Importation"


def achat_import(args) -> bool:
    """Un document d'achat d'un fournisseur d'import (groupe « Importation »)."""
    import frappe

    if (args or {}).get("doctype") not in ACHATS or not args.get("supplier"):
        return False
    return frappe.get_cached_value("Supplier", args.get("supplier"), "supplier_group") == GROUPE_IMPORT


def validate_item_details_import(args, item):
    """Règle d'ERPNext, sauf pour un modèle (has_variants) sur un achat d'import : notre version, sans blocage."""
    from frappe.utils import cint

    from customization_app.get_item_details import validate_item_details as sans_blocage_modele

    target = importlib.import_module("erpnext.stock.get_item_details")
    if cint(getattr(item, "has_variants", 0)) and achat_import(args):
        return sans_blocage_modele(args, item)
    return target._orig_validate_item_details(args, item)
