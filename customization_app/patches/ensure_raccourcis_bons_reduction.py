"""Section « Fidélisation » dans l'onglet « Relances, partenaires et réglages » (demande du 04/12/2026) : la liste des
bons de réduction offerts et leur réglage (qui peut en offrir, montants proposés, plafond — bons_reduction).

Rejoué à chaque migrate (after_migrate), idempotent ; placée avant « Codes superviseur », donc après « Livraison et
secteurs ». La fixture de l'onglet n'est pas touchée.
"""

from customization_app.patches.ensure_raccourcis_livraison import poser_section

TITRE = "Fidélisation"
# (libellé, type du raccourci, cible, id du bloc)
RACCOURCIS = (
    ("Bons de réduction offerts", "DocType", "Bon de reduction", "fidelisationBons"),
    ("Réglage des bons de réduction", "DocType", "Config Bons Reduction", "fidelisationReglage"),
)


def execute():
    poser_section(TITRE, "fidelisationTitre", RACCOURCIS)
