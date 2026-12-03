"""Page publique /candidature-partenaire — candidature de technicien partenaire (logique : demandes_site.py)."""


def get_context(context):
    from customization_app.demandes_site import APPAREILS, EXPERIENCES, METIERS, contexte_page

    contexte_page(context)
    context.metiers, context.experiences, context.appareils = METIERS, EXPERIENCES, APPAREILS
    return context
