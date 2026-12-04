"""Section « Livraison et secteurs » dans l'onglet « Relances, partenaires et réglages » (demande du 03/12/2026) :
les Règles de livraison (tarifs, km des villes, envoi au site — frais_livraison), les secteurs géographiques, la
calculatrice « Coût du km » (page cout-du-km, cout_km), la page « Prix des services » (prix-des-services,
prix_services_page) et les Règles d'installation.

Rejoué à chaque migrate (after_migrate), idempotent — même mécanique que ensure_raccourci_tableau_appels. La section
se place avant « Codes superviseur » (à la fin de l'onglet à défaut). La fixture de l'onglet n'est pas touchée.
"""

import json

import frappe

from customization_app.patches.ensure_onglet_relances import WORKSPACE as ESPACE

TITRE = "Livraison et secteurs"
# (libellé, type du raccourci, cible, id du bloc)
RACCOURCIS = (
    ("Règles de livraison (tarifs, km)", "DocType", "Regles Livraison", "livraisonRegles"),
    ("Secteurs géographiques", "DocType", "Secteur geographique", "livraisonSecteurs"),
    ("Coût du km (calculatrice)", "Page", "cout-du-km", "livraisonCoutKm"),
    ("Prix des services (main d’œuvre, livraison)", "Page", "prix-des-services", "livraisonPrixServices"),
    ("Règles d’installation", "DocType", "Regles Installation", "livraisonReglesInstallation"),
)
AVANT = "Codes superviseur"


def _est_titre(b, texte):
    return b.get("type") == "header" and texte in ((b.get("data") or {}).get("text") or "")


def execute():
    poser_section(TITRE, "livraisonTitre", RACCOURCIS)


def poser_section(titre: str, id_titre: str, raccourcis, avant: str = AVANT):
    """Une section de raccourcis dans l'onglet (titre + blocs), posée une fois ; ne touche à rien de ce qui y est déjà.
    Sert aussi à la section « Fidélisation » (ensure_raccourcis_bons_reduction)."""
    if not frappe.db.exists("Workspace", ESPACE):
        return
    raccourcis = [r for r in raccourcis if frappe.db.exists(r[1], r[2])]
    espace = frappe.get_doc("Workspace", ESPACE)
    change = False

    for libelle, type_, cible, _id in raccourcis:
        if not any(s.type == type_ and s.link_to == cible for s in (espace.shortcuts or [])):
            espace.append("shortcuts", {"type": type_, "label": libelle, "link_to": cible, "color": "Blue"})
            change = True

    blocs = json.loads(espace.content or "[]")
    noms = {(b.get("data") or {}).get("shortcut_name") for b in blocs if b.get("type") == "shortcut"}
    manquants = [{"id": i, "type": "shortcut", "data": {"shortcut_name": l, "col": 4}}
                 for l, _t, _c, i in raccourcis if l not in noms]
    if manquants:
        pos = next((i for i, b in enumerate(blocs) if _est_titre(b, titre)), None)
        if pos is None:
            pos = next((i for i, b in enumerate(blocs) if _est_titre(b, avant)), len(blocs))
            blocs.insert(pos, {"id": id_titre, "type": "header",
                               "data": {"text": '<span class="h4"><b>%s</b></span>' % titre, "col": 12}})
        # À la fin de la section : avant le titre suivant (ou à la fin de l'onglet).
        fin = next((i for i in range(pos + 1, len(blocs)) if blocs[i].get("type") == "header"), len(blocs))
        blocs[fin:fin] = manquants
        espace.content = json.dumps(blocs)
        change = True

    if not change:
        return
    espace.flags.ignore_permissions = True
    espace.save()
    frappe.clear_cache()
    frappe.db.commit()
