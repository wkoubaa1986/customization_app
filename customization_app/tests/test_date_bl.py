"""Date d'un BL = jour de sa validation (date_bl, 03/12/2026). Documents simulés, aucune écriture."""
import unittest

import frappe
from frappe.utils import nowdate

from customization_app import date_bl


def _bl(action="submit", **champs):
	doc = frappe._dict({"doctype": "Delivery Note", "set_posting_time": 1, "posting_date": "2026-11-20",
						"posting_time": "10:00:00", "is_return": 0, **champs})
	doc.flags = frappe._dict()
	doc._action = action
	return doc


class TestDateBL(unittest.TestCase):
	def tearDown(self):
		frappe.flags.in_patch = False

	def test_validation_prend_la_date_du_jour(self):
		doc = _bl()
		date_bl.dater_a_la_validation(doc)
		self.assertEqual(doc.set_posting_time, 0)
		self.assertEqual(str(doc.posting_date), nowdate())

	def test_date_prevue_plus_tard_ramenee_au_jour(self):
		doc = _bl(posting_date="2099-01-01")
		date_bl.dater_a_la_validation(doc)
		self.assertEqual(str(doc.posting_date), nowdate())

	def test_simple_enregistrement_ne_touche_pas_la_date(self):
		doc = _bl(action="save")
		date_bl.dater_a_la_validation(doc)
		self.assertEqual((doc.set_posting_time, doc.posting_date), (1, "2026-11-20"))

	def test_bl_de_retour_garde_sa_date(self):
		doc = _bl(is_return=1)
		date_bl.dater_a_la_validation(doc)
		self.assertEqual((doc.set_posting_time, doc.posting_date), (1, "2026-11-20"))

	def test_date_fixee_expres_gardee(self):
		doc = _bl()
		doc.flags.garder_date = True
		date_bl.dater_a_la_validation(doc)
		self.assertEqual((doc.set_posting_time, doc.posting_date), (1, "2026-11-20"))

	def test_patch_garde_la_date(self):
		frappe.flags.in_patch = True
		doc = _bl()
		date_bl.dater_a_la_validation(doc)
		self.assertEqual(doc.posting_date, "2026-11-20")


if __name__ == "__main__":
	unittest.main()
