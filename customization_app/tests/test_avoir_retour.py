"""Avoir lié à un BL de retour (29/12/2026) — les décisions, sans base.

Ce qui se teste : ce que vaut un retour POUR UNE COMMANDE, ce qu'il reste à en rendre une fois un
avoir fait, et les refus. Le SQL et l'écriture de journal se rejouent sur le site, en transaction
annulée.
"""
import unittest

from customization_app.avoir_retour import (
    erreur_avoir,
    lignes_de_la_commande,
    montant_lisible,
    reste_et_proposition,
    resume_articles,
    valeur_du_retour,
)

SO = "WEB1-007881"


def ligne(montant, commande=SO, qte=-1, nom="Filtre"):
    return {"amount": montant, "against_sales_order": commande, "qty": qte, "item_name": nom}


def retour(rendu=120.0, plafond=121.0, deja=0.0):
    return dict(name="MAT-DN-2026-04530", rendu=rendu, plafond=plafond, deja=deja,
                **reste_et_proposition(rendu, plafond, deja))


class TestValeur(unittest.TestCase):
    def test_le_cas_reel_du_14_septembre(self):
        # BL de retour de 121,000 dont 1,000 de timbre : l'avoir fait à la main valait 120,000.
        v = valeur_du_retour([ligne(-100.0), ligne(-20.0)], SO, -120.0, -121.0)
        self.assertEqual(v, {"rendu": 120.0, "plafond": 121.0})

    def test_un_retour_de_deux_commandes_ne_donne_que_sa_part_sans_timbre(self):
        v = valeur_du_retour([ligne(-100.0), ligne(-50.0, "SAL-ORD-2026-00001")], SO, -150.0, -151.0)
        self.assertEqual(v, {"rendu": 100.0, "plafond": 100.0})

    def test_ligne_sans_commande_comptee_si_le_retour_n_a_qu_elle(self):
        v = valeur_du_retour([ligne(-100.0), ligne(-10.0, None)], SO, -110.0, -111.0)
        self.assertEqual(v, {"rendu": 110.0, "plafond": 111.0})

    def test_ligne_sans_commande_ignoree_si_deux_commandes(self):
        lignes = [ligne(-100.0), ligne(-10.0, None), ligne(-5.0, "AUTRE")]
        self.assertEqual(valeur_du_retour(lignes, SO, -115.0, -116.0)["rendu"], 100.0)

    def test_aucune_ligne_rattachee_on_suit_le_bl_rendu(self):
        lignes = [ligne(-30.0, None)]
        self.assertEqual(valeur_du_retour(lignes, SO, -30.0, -31.0, {SO})["rendu"], 30.0)
        self.assertEqual(valeur_du_retour(lignes, SO, -30.0, -31.0, {SO, "AUTRE"})["rendu"], 0.0)
        self.assertEqual(valeur_du_retour(lignes, SO, -30.0, -31.0)["rendu"], 0.0)

    def test_reprise_d_un_echange_a_zero(self):
        self.assertEqual(valeur_du_retour([ligne(0.0, None)], SO, 0.0, 0.0, {SO}), {"rendu": 0.0, "plafond": 0.0})

    def test_lignes_retenues(self):
        miennes, seule = lignes_de_la_commande([ligne(-1.0), ligne(-2.0, "AUTRE")], SO)
        self.assertEqual((len(miennes), seule), (1, False))


class TestReste(unittest.TestCase):
    def test_rien_encore_fait(self):
        self.assertEqual(reste_et_proposition(120.0, 121.0, 0.0), {"reste": 121.0, "propose": 120.0})

    def test_avoir_partiel(self):
        self.assertEqual(reste_et_proposition(120.0, 121.0, 60.0), {"reste": 61.0, "propose": 60.0})

    def test_tout_est_fait(self):
        self.assertEqual(reste_et_proposition(120.0, 121.0, 120.0), {"reste": 1.0, "propose": 0.0})
        self.assertEqual(reste_et_proposition(120.0, 121.0, 121.0), {"reste": 0.0, "propose": 0.0})


class TestRefus(unittest.TestCase):
    def test_accepte_les_articles_et_le_timbre(self):
        self.assertIsNone(erreur_avoir(retour(), 120.0))
        self.assertIsNone(erreur_avoir(retour(), 121.0))

    def test_refuse_au_dela_du_bl(self):
        self.assertIn("dépasse", erreur_avoir(retour(), 121.001))
        self.assertIn("121,000", erreur_avoir(retour(), 500.0))

    def test_refuse_le_second_avoir_entier(self):
        erreur = erreur_avoir(retour(deja=120.0), 120.0)
        self.assertIn("dépasse", erreur)
        self.assertIn("déjà 120,000", erreur)

    def test_refuse_un_retour_deja_solde(self):
        self.assertIn("déjà donné tout son avoir", erreur_avoir(retour(deja=121.0), 1.0))

    def test_refuse_un_bl_qui_n_est_pas_un_retour_de_la_commande(self):
        self.assertIn("n'est pas un retour validé", erreur_avoir(None, 10.0))

    def test_un_avoir_partiel_puis_le_reste(self):
        self.assertIsNone(erreur_avoir(retour(deja=60.0), 61.0))


class TestTexte(unittest.TestCase):
    def test_montant(self):
        self.assertEqual(montant_lisible(1234.5), "1 234,500")
        self.assertEqual(montant_lisible(0), "0,000")

    def test_articles(self):
        self.assertEqual(resume_articles([ligne(-1, qte=-2, nom="Acc020-A"), ligne(-1, qte=-1, nom="Filtre")]),
                         "2 × Acc020-A, 1 × Filtre")
        self.assertTrue(resume_articles([ligne(-1, nom="A%d" % i) for i in range(6)]).endswith("… (+2)"))


if __name__ == "__main__":
    unittest.main()
