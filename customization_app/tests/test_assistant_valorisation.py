import unittest

import frappe
from customization_app import assistant_valorisation as W, mcp_dev as D


class TestValorisation(unittest.TestCase):
    def test_reference_ponderee_par_quantite_et_non_moyenne_des_taux(self):
        rows = [{"quantite": 10, "cout_unitaire": 20}, {"quantite": 30, "cout_unitaire": 40},
                {"quantite": -2, "cout_unitaire": 100}]
        ref = W._reference_stock(rows, {"valuation_rate": 99}, 80, 70)
        self.assertEqual(ref, {"montant_ht": 35, "source": "stock_positif_pondere", "repli": False})

    def test_replis_identifies_et_pas_de_cout_invente(self):
        self.assertEqual(W._reference_stock([], {"valuation_rate": 45}, 60, 80)["source"], "dernier_mouvement_stock")
        self.assertEqual(W._reference_stock([], {"valuation_rate": 0}, 60, 80)["montant_ht"], 60)
        self.assertEqual(W._reference_stock([], None, 0, 80)["source"], "dernier_prix_achat")
        self.assertIsNone(W._reference_stock([], None, 0, 0)["montant_ht"])
        zero = W._reference_stock([{"quantite": 10, "cout_unitaire": 0}], {"valuation_rate": 50}, 60, 80)
        self.assertEqual(zero["source"], "dernier_prix_achat")

    def test_cout_ensemble_incomplet_ne_devient_pas_un_total(self):
        rows = [{"code": "A", "cout_ligne_ht": 50}, {"code": "B", "cout_ligne_ht": None}]
        cout = W._cout_composants(rows)
        self.assertIsNone(cout["montant_ht"])
        self.assertEqual(cout["sous_total_connu_ht"], 50)
        self.assertEqual(cout["composants_sans_cout"], ["B"])
        rows[1]["cout_ligne_ht"] = 30
        self.assertEqual(W._cout_composants(rows)["montant_ht"], 80)

    def test_marge_sur_vente_ht_pas_sur_cout_ni_ttc(self):
        marge = W._marge(119, 19, 60)
        self.assertEqual(marge["prix_vente_ht"], 100)
        self.assertEqual(marge["marge_unitaire_ht"], 40)
        self.assertEqual(marge["marge_sur_vente_pct"], 40)
        self.assertIsNone(W._marge(119, None, 60))
        self.assertIsNone(W._marge(119, 19, None))
        self.assertIsNone(W._marge(0, 19, 60))

    def test_conversion_unite_connue_ou_indisponible(self):
        doc = frappe._dict(stock_uom="Pièce", uoms=[frappe._dict(uom="Boîte", conversion_factor=6)])
        self.assertEqual(W._facteur_unite(doc, "Pièce"), 1)
        self.assertEqual(W._facteur_unite(doc, "Boîte"), 6)
        self.assertIsNone(W._facteur_unite(doc, "Palette"))

    def test_tous_les_outils_valorisation_sont_en_lecture(self):
        outils = {o["name"]: o for o in D.liste()}
        for nom in W.OUTILS:
            self.assertTrue(outils[nom]["annotations"]["readOnlyHint"])
            self.assertFalse(outils[nom]["annotations"]["destructiveHint"])


if __name__ == "__main__":
    unittest.main()
