"""Journal des recherches du site WooCommerce (13/12/2026) : une ligne par recherche reçue du site (suggestions,
page de résultats, photo), puis le produit choisi quand le visiteur clique. Remplace les statistiques de FiboSearch
(termes cherchés, nombre de résultats, recherches sans résultat) et dit à l'équipe — et plus tard à l'agent
commercial — ce que les visiteurs cherchent.

Créé par `customization_app.recherche_site` ; jamais saisi à la main. Aucune donnée personnelle : `visiteur` est
une empreinte opaque calculée par le site.
"""
from frappe.model.document import Document


class RechercheSite(Document):
	pass
