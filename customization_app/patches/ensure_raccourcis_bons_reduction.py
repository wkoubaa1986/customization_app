"""Section « Fidélisation » dans l'onglet « Relances, partenaires et réglages » (demande du 04/12/2026) : la liste des
bons de réduction offerts, leur réglage (qui peut en offrir, montants proposés, plafond — bons_reduction), depuis
le 3e SMS de relance la page « Bilan des bons » (bons_bilan), et le journal des changements de badge des clients
(badges_client), et les réponses au SMS d'avis du lendemain d'un entretien (avis_entretien).

Rejoué à chaque migrate (after_migrate), idempotent ; placée avant « Codes superviseur », donc après « Livraison et
secteurs ». La fixture de l'onglet n'est pas touchée.
"""

import frappe

from customization_app.patches.ensure_raccourcis_livraison import poser_section

TITRE = "Fidélisation"
# (libellé, type du raccourci, cible, id du bloc)
RACCOURCIS = (
    ("Bilan des bons", "Page", "bilan-bons", "fidelisationBilan"),
    ("Bons de réduction offerts", "DocType", "Bon de reduction", "fidelisationBons"),
    ("Réglage des bons de réduction", "DocType", "Config Bons Reduction", "fidelisationReglage"),
    ("Changements de badge des clients", "DocType", "Badge Client Journal", "fidelisationBadges"),
    ("Avis des clients après entretien", "DocType", "Avis Entretien", "fidelisationAvis"),
)


def execute():
    poser_section(TITRE, "fidelisationTitre", RACCOURCIS)
    # Les réglages ajoutés depuis (mauvais payeurs, 3e SMS) reçoivent leur valeur par défaut en base.
    from customization_app import bons_reduction

    if frappe.db.exists("DocType", bons_reduction.CONFIG):
        bons_reduction.poser_defauts()
        frappe.db.commit()
