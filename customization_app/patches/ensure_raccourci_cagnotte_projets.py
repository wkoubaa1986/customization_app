"""Section « Cagnotte Projets » dans l'onglet « Relances, partenaires et réglages » (demande du 21/12/2026) : le
réglage de la cagnotte des clients pros qui apportent une vente — part de l'apporteur, groupes concernés, client
nouveau, et « Qui peut accorder une cagnotte » (booking_ristourne.projets, DocType « Config Cagnotte Projets »).
Ce réglage était un onglet d'AquaWorld Settings ; il s'ouvre maintenant d'ici.

Rejoué à chaque migrate (after_migrate), idempotent ; placée avant « Codes superviseur », donc après
« Fidélisation ». Rien n'est posé tant que booking_ristourne n'a pas installé le réglage.
"""

from customization_app.patches.ensure_raccourcis_livraison import poser_section

TITRE = "Cagnotte Projets"
# (libellé, type du raccourci, cible, id du bloc)
RACCOURCIS = (
    ("Réglage de la cagnotte Projets (taux, qui peut accorder)", "DocType", "Config Cagnotte Projets",
     "cagnotteProjetsReglage"),
)


def execute():
    poser_section(TITRE, "cagnotteProjetsTitre", RACCOURCIS)
