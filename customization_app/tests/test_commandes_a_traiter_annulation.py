"""« Commandes à traiter » : une commande du site annulée puis supprimée part en « cancelled » sur le site (04/12/2026).

Tests purs (frappe simulé) : `python -m unittest customization_app.tests.test_commandes_a_traiter_annulation`.
"""
import unittest
from unittest.mock import patch

import frappe

from customization_app import commandes_a_traiter as C

M = "customization_app.commandes_a_traiter.frappe."


class TestAnnulerSurLeSite(unittest.TestCase):
	def test_commande_du_site_annulee_apres_le_commit(self):
		doc = frappe._dict(woocommerce_id="8136", woocommerce_server="aquaworldservicing.com")
		with patch(M + "get_installed_apps", return_value=["frappe", "woocommerce_fusion"]), \
				patch(M + "enqueue") as enqueue:
			C._annuler_sur_le_site(doc)
		enqueue.assert_called_once()
		args, kw = enqueue.call_args
		self.assertEqual(args[0], "woocommerce_fusion.tasks.sync_sales_orders.annuler_sur_le_site")
		self.assertTrue(kw["enqueue_after_commit"])
		self.assertEqual((kw["woocommerce_server"], kw["woocommerce_id"]), ("aquaworldservicing.com", "8136"))

	def test_commande_erpnext_rien_au_site(self):
		with patch(M + "enqueue") as enqueue:
			C._annuler_sur_le_site(frappe._dict(woocommerce_id=None, woocommerce_server=None))
		enqueue.assert_not_called()


if __name__ == "__main__":
	unittest.main()
