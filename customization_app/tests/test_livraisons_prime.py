import copy
import unittest
from unittest.mock import patch

import frappe

from customization_app.livraisons_prime import _reconstituer, lire_commandes


def donnees():
    orders = {"SO1": dict(name="SO1", customer="C1", base_grand_total=13051,
                          base_net_total=13050, conversion_rate=1, per_delivered=51.666667)}
    rows = {"SO1": [dict(name="L1", parent="SO1", item_code="APPAREIL", qty=30,
                          stock_qty=30, conversion_factor=1, base_net_amount=11250),
                     dict(name="L2", parent="SO1", item_code="INSTALLATION", qty=30,
                          stock_qty=30, conversion_factor=1, base_net_amount=1800)]}
    taxes = {"SO1": [dict(charge_type="Actual", base_tax_amount_after_discount_amount=1)]}
    dns = {"BL1": dict(name="BL1", customer="C1", jour="2026-08-21", is_return=0),
           "BL2": dict(name="BL2", customer="C1", jour="2026-08-21", is_return=0)}
    dni = {"BL1": [dict(name="DL1", parent="BL1", against_sales_order="SO1", so_detail="L1",
                        item_code="APPAREIL", qty=30, stock_qty=30, conversion_factor=1)],
           "BL2": [dict(name="DL2", parent="BL2", against_sales_order="SO1", so_detail="L2",
                        item_code="INSTALLATION", qty=1, stock_qty=1, conversion_factor=1)]}
    return orders, rows, taxes, dns, dni


class TestLivraisonsPrime(unittest.TestCase):
    def calculer(self, data, jour="2026-12-09"):
        return _reconstituer(*data, jour)["SO1"]

    def test_prorata_monetaire_global_installation_et_timbre(self):
        data = donnees()
        original = copy.deepcopy(data)
        result = self.calculer(data)
        self.assertEqual(data, original)
        self.assertTrue(result["fiable"])
        self.assertTrue(result["fractionnee"])
        self.assertEqual((result["total_commande"], result["montant_livre"], result["frais_fixes_exclus"]),
                         (13050, 11310, 1))
        self.assertAlmostEqual(result["part_livree"], 11310 / 13050)
        self.assertEqual(result["base"], "ttc_articles_commande")
        self.assertNotAlmostEqual(result["part_livree"], 31 / 60)

    def test_dates_interannuelles_pas_de_livraison_future(self):
        data = donnees()
        data[3]["BL1"]["jour"] = "2025-12-31"
        data[3]["BL2"]["jour"] = "2027-01-03"
        data[4]["BL2"][0].update(qty=30, stock_qty=30)
        result = self.calculer(data)
        self.assertEqual([e["jour"] for e in result["evenements"]], ["2025-12-31"])
        self.assertEqual(result["montant_livre"], 11250)
        complete = self.calculer(data, "2027-01-03")
        self.assertEqual([e["jour"] for e in complete["evenements"]], ["2025-12-31", "2027-01-03"])
        self.assertEqual(complete["part_livree"], 1)
        self.assertEqual(complete["evenements"][-1]["part_livree_cumulee"], 1)
        self.assertTrue(complete["fractionnee"])

    def test_quantite_stock_convertie_et_plafond_commande(self):
        data = donnees()
        # Trois cartons de dix appareils, au lieu de trente unités.
        data[4]["BL1"][0].update(qty=3, stock_qty=30, conversion_factor=10)
        result = self.calculer(data)
        self.assertTrue(result["fiable"])
        self.assertEqual(result["montant_livre"], 11310)
        data[4]["BL1"][0].update(qty=4, stock_qty=40)
        capped = self.calculer(data)
        self.assertTrue(capped["fiable"])
        self.assertEqual(capped["montant_livre"], 11310)
        self.assertEqual(capped["evenements"][0]["lignes"][0]["quantite_hors_plafond"], 10)

    def test_lien_exact_client_article_unite_et_date_exiges(self):
        mutations = [lambda d: d[4]["BL1"][0].update(so_detail=None),
                     lambda d: d[4]["BL1"][0].update(so_detail="INCONNUE"),
                     lambda d: d[4]["BL1"][0].update(against_sales_order="AUTRE"),
                     lambda d: d[3]["BL1"].update(customer="AUTRE"),
                     lambda d: d[4]["BL1"][0].update(item_code="AUTRE"),
                     lambda d: d[4]["BL1"][0].update(stock_qty=29),
                     lambda d: d[4]["BL1"][0].update(stock_qty=float("nan")),
                     lambda d: d[4]["BL1"][0].update(qty=-30, stock_qty=-30),
                     lambda d: d[4]["BL1"][0].update(conversion_factor=None),
                     lambda d: d[3]["BL1"].update(jour=None)]
        for mutation in mutations:
            data = donnees()
            mutation(data)
            result = self.calculer(data)
            self.assertFalse(result["fiable"])
            self.assertTrue(result["anomalies"])
            self.assertEqual(result["montant_livre"], 60)

    def test_ligne_commande_identifiee_sans_champ_entete(self):
        data = donnees()
        data[4]["BL1"][0]["against_sales_order"] = None
        result = self.calculer(data)
        self.assertTrue(result["fiable"])
        self.assertEqual(result["montant_livre"], 11310)

    def test_bl_partage_et_ligne_sans_aucun_lien_ne_sont_pas_attribues(self):
        data = donnees()
        other = dict(name="DL3", parent="BL1", against_sales_order="AUTRE", so_detail="AUTRE-L1",
                     item_code="AUTRE-ARTICLE", qty=1, stock_qty=1, conversion_factor=1)
        data[4]["BL1"].append(other)
        result = self.calculer(data)
        self.assertTrue(result["fiable"])
        self.assertEqual(result["montant_livre"], 11310)
        other.update(against_sales_order=None, so_detail=None)
        result = self.calculer(data)
        self.assertFalse(result["fiable"])
        self.assertEqual(result["montant_livre"], 11310)
        self.assertIn("sans commande", result["anomalies"][0])

    def test_retour_expose_sans_seconde_deduction(self):
        data = donnees()
        data[3]["RETOUR"] = dict(name="RETOUR", customer="C1", jour="2026-09-01",
                                  is_return=1, return_against="BL1")
        data[4]["RETOUR"] = [dict(name="R1", against_sales_order="SO1", so_detail="L1",
                                    item_code="APPAREIL", qty=-1, stock_qty=-1, conversion_factor=1)]
        result = self.calculer(data)
        self.assertTrue(result["fiable"])
        self.assertEqual(result["montant_livre"], 11310)
        self.assertEqual(result["retours_exclus"], [{"bl": "RETOUR", "jour": "2026-09-01", "retour_de": "BL1"}])
        self.assertEqual(len(result["evenements"]), 2)

    def test_montant_nul_ne_bloque_pas_articles_valorises(self):
        data = donnees()
        data[1]["SO1"][1]["base_net_amount"] = 0
        data[0]["SO1"].update(base_grand_total=11251, base_net_total=11250)
        data[4]["BL2"] = []
        result = self.calculer(data)
        self.assertTrue(result["fiable"])
        self.assertEqual(result["part_livree"], 1)
        data[1]["SO1"][0]["base_net_amount"] = 0
        data[0]["SO1"].update(base_grand_total=1, base_net_total=0)
        result = self.calculer(data)
        self.assertFalse(result["fiable"])
        self.assertEqual(result["part_livree"], 0)

    def test_valeurs_absentes_negatives_non_finies_ou_tva_incoherente(self):
        mutations = [lambda d: d[1]["SO1"][0].update(base_net_amount=None),
                     lambda d: d[1]["SO1"][0].update(base_net_amount=-11250),
                     lambda d: d[1]["SO1"][0].update(base_net_amount=float("nan")),
                     lambda d: d[0]["SO1"].update(base_grand_total=float("inf")),
                     lambda d: d[2]["SO1"].append(dict(charge_type="On Net Total", base_tax_amount_after_discount_amount=19,
                                                       item_wise_tax_detail='{}'))]
        for mutation in mutations:
            data = donnees()
            mutation(data)
            self.assertFalse(self.calculer(data)["fiable"])

    def test_tva_propre_aux_articles_remises_et_prix_bl_ignores(self):
        data = donnees()
        data[0]["SO1"].update(base_grand_total=227, base_net_total=200)
        data[1]["SO1"][0].update(base_net_amount=100, qty=1, stock_qty=1)
        data[1]["SO1"][1].update(base_net_amount=100, qty=1, stock_qty=1)
        data[2]["SO1"].append(dict(charge_type="On Net Total", base_tax_amount_after_discount_amount=26,
                                   item_wise_tax_detail='{"APPAREIL":[19,19],"INSTALLATION":[7,7]}'))
        data[4]["BL1"][0].update(qty=1, stock_qty=1, base_net_amount=999)
        data[4]["BL2"] = []
        result = self.calculer(data)
        self.assertTrue(result["fiable"])
        self.assertEqual((result["montant_livre"], result["total_commande"]), (119, 226))
        self.assertAlmostEqual(result["part_livree"], 119 / 226)

    def test_livraison_complete_unique_pas_fractionnee(self):
        data = donnees()
        data[0]["SO1"]["per_delivered"] = 100
        data[4]["BL2"][0].update(qty=30, stock_qty=30)
        result = self.calculer(data)
        self.assertTrue(result["fiable"])
        self.assertEqual(result["part_livree"], 1)
        self.assertFalse(result["fractionnee"])

    def test_lecteur_document_absent_ou_annule_reste_non_fiable(self):
        with patch("customization_app.livraisons_prime._documents", return_value=({}, {}, {})), \
             patch("customization_app.livraisons_prime.frappe.db.sql_list", return_value=[]):
            result = lire_commandes(["SO1"], "2026-12-09")["SO1"]
        self.assertFalse(result["fiable"])
        self.assertEqual(result["part_livree"], 0)
        self.assertTrue(result["anomalies"])

