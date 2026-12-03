"""Main d'œuvre et livraison : un seul prix dans toutes les listes (prix_services, 03/12/2026). Sans site."""
import unittest

from customization_app.prix_services import a_corriger

LISTES = ["Compte Pro", "Pro Grand Rayon", "Quincaillerie", "Technicien", "Vente standard"]
VS = "Vente standard"


def ligne(nom, liste, prix):
	return {"name": nom, "price_list": liste, "price_list_rate": prix}


class TestACorriger(unittest.TestCase):
	def test_deja_alignes(self):
		lignes = [ligne(str(i), l, 50.0) for i, l in enumerate(LISTES)]
		self.assertEqual(a_corriger(lignes, VS, LISTES), (50.0, [], []))

	def test_prix_standard_change_les_autres_suivent(self):
		lignes = [ligne("vs", VS, 55.0)] + [ligne(l, l, 50.0) for l in LISTES if l != VS]
		prix, corriger, creer = a_corriger(lignes, VS, LISTES)
		self.assertEqual((prix, sorted(n for n, _ in corriger), creer), (55.0, sorted(l for l in LISTES if l != VS), []))

	def test_liste_sans_prix_creee(self):
		lignes = [ligne("vs", VS, 1355.0)]
		self.assertEqual(a_corriger(lignes, VS, LISTES)[2], [l for l in LISTES if l != VS])

	def test_sans_prix_standard_rien(self):
		self.assertEqual(a_corriger([ligne("p", "Compte Pro", 126.0)], VS, LISTES), (None, [], []))

	def test_tolerance_au_millime(self):
		lignes = [ligne("vs", VS, 0.32), ligne("p", "Compte Pro", 0.3200001)]
		self.assertEqual(a_corriger(lignes, VS, ["Compte Pro", VS])[1], [])

	def test_le_plus_recent_fait_foi(self):
		# _lignes trie par valid_from décroissant : la première ligne de la liste de référence est la bonne.
		lignes = [ligne("vs2", VS, 60.0), ligne("vs1", VS, 50.0), ligne("p", "Compte Pro", 50.0)]
		self.assertEqual(a_corriger(lignes, VS, ["Compte Pro", VS])[1], [("p", 60.0)])


if __name__ == "__main__":
	unittest.main()
