"""Section « Livraison et secteurs » dans l'onglet « Relances, partenaires et réglages » (demande du 03/12/2026) :
les Règles de livraison (tarifs, km des villes, envoi au site — frais_livraison) et les secteurs géographiques.

Rejoué à chaque migrate (after_migrate), idempotent — même mécanique que ensure_raccourci_tableau_appels. La section
se place avant « Codes superviseur » (à la fin de l'onglet à défaut). La fixture de l'onglet n'est pas touchée.
"""

import json

import frappe

from customization_app.patches.ensure_onglet_relances import WORKSPACE as ESPACE

TITRE = "Livraison et secteurs"
RACCOURCIS = (
    ("Règles de livraison (tarifs, km)", "Regles Livraison", "livraisonRegles"),
    ("Secteurs géographiques", "Secteur geographique", "livraisonSecteurs"),
)
AVANT = "Codes superviseur"


def _est_titre(b, texte):
    return b.get("type") == "header" and texte in ((b.get("data") or {}).get("text") or "")


def execute():
    if not frappe.db.exists("Workspace", ESPACE):
        return
    raccourcis = [r for r in RACCOURCIS if frappe.db.exists("DocType", r[1])]
    espace = frappe.get_doc("Workspace", ESPACE)
    change = False

    for libelle, doctype, _id in raccourcis:
        if not any(s.type == "DocType" and s.link_to == doctype for s in (espace.shortcuts or [])):
            espace.append("shortcuts", {"type": "DocType", "label": libelle, "link_to": doctype, "color": "Blue"})
            change = True

    blocs = json.loads(espace.content or "[]")
    noms = {(b.get("data") or {}).get("shortcut_name") for b in blocs if b.get("type") == "shortcut"}
    manquants = [{"id": i, "type": "shortcut", "data": {"shortcut_name": l, "col": 4}}
                 for l, _d, i in raccourcis if l not in noms]
    if manquants:
        pos = next((i for i, b in enumerate(blocs) if _est_titre(b, TITRE)), None)
        if pos is None:
            pos = next((i for i, b in enumerate(blocs) if _est_titre(b, AVANT)), len(blocs))
            blocs.insert(pos, {"id": "livraisonTitre", "type": "header",
                               "data": {"text": '<span class="h4"><b>%s</b></span>' % TITRE, "col": 12}})
        blocs[pos + 1:pos + 1] = manquants
        espace.content = json.dumps(blocs)
        change = True

    if not change:
        return
    espace.flags.ignore_permissions = True
    espace.save()
    frappe.clear_cache()
    frappe.db.commit()
