"""Page publique /devenir-client-pro — formulaire « Devenir client pro » (logique : demandes_site.py)."""


def get_context(context):
    from customization_app.demandes_site import ACTIVITES_PRO, contexte_page

    contexte_page(context)
    context.activites = ACTIVITES_PRO
    return context
