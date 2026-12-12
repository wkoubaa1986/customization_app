"""Portail /rdv : une intervention plus longue qu'une demi-journée ne se réserve pas en ligne (12/12/2026)."""
import unittest
from unittest import mock

import frappe

from customization_app import portail_rdv as P
from customization_app import portail_rdv_planning as PL

FENETRES = {"matin": ("09:30:00", "12:30:00"), "apres_midi": ("13:30:00", "17:30:00")}


class TestTropLong(unittest.TestCase):

    def setUp(self):
        self.p = mock.patch.object(PL, "fenetres", lambda: FENETRES)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_tient_dans_l_apres_midi(self):
        self.assertIsNone(P._trop_long(PL, 240))
        self.assertIsNone(P._trop_long(PL, 75))
        self.assertIsNone(P._trop_long(PL, None))

    def test_plus_long_que_l_apres_midi(self):
        self.assertEqual(P._trop_long(PL, 360), "6 h")
        self.assertEqual(P._trop_long(PL, 245), "4 h 05")

    def test_refus_avec_le_numero(self):
        with self.assertRaises(frappe.ValidationError) as e:
            P._refuser_trop_long({"tel_support": "70 000 000"}, PL, 420)
        frappe.local.message_log = []
        self.assertIn("7 h", str(e.exception))
        self.assertIn("70 000 000", str(e.exception))
        P._refuser_trop_long({}, PL, 180)          # tient : rien
