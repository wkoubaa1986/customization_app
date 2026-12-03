"""Page publique /devenir-client-pro — formulaire « Devenir client pro » (logique : demandes_site.py)."""


def get_context(context):
    from customization_app.demandes_site import ACTIVITES_PRO, CHIFFRES_AFFAIRES, contexte_page

    contexte_page(context)
    context.activites = ACTIVITES_PRO
    context.chiffres_affaires = CHIFFRES_AFFAIRES
    return context
