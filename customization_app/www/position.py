"""Page autonome sans compte et sans données du client dans le HTML."""
from customization_app.collecte_position import _dev

no_cache = 1
sitemap = 0


def get_context(context):
    context.essai_dev = _dev()
