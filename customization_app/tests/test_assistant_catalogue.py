"""Contrats et protections du catalogue dev ; tests sans base de données."""
import unittest
from unittest.mock import MagicMock, patch

import frappe
from customization_app import assistant_catalogue as C


class TestCatalogue(unittest.TestCase):
    def test_filtre_lie_les_valeurs_et_refuse_le_sql(self):
        params = []
        value = "x' OR 1=1 --"
        self.assertEqual(C._filtre("brand", "=", value, {"brand"}, params), "i.`brand` = %s")
        self.assertEqual(params, [value])
        with patch.object(frappe, "throw", side_effect=ValueError):
            for field, op in (("brand` OR 1=1", "="), ("brand", "= 1 OR")):
                with self.assertRaises(ValueError):
                    C._filtre(field, op, "x", {"brand"}, [])

    def test_pagination_bornee(self):
        self.assertEqual(C._page(100, 50), (100, 50))
        with patch.object(frappe, "throw", side_effect=ValueError):
            for limit, offset in ((0, 0), (101, 0), (2, -1)):
                with self.assertRaises(ValueError):
                    C._page(limit, offset)

    def test_rollback_lot_si_une_operation_echoue(self):
        with patch.object(frappe, "db", MagicMock()) as db:
            with self.assertRaises(ValueError):
                with C._atomique():
                    raise ValueError("échec après écriture")
            db.rollback.assert_called_once_with(save_point=db.savepoint.call_args.args[0])

    def test_promotion_interdit_code_et_doctype(self):
        self.assertNotIn("condition", C.PROMO_CHAMPS)
        self.assertNotIn("doctype", C.PROMO_CHAMPS)
        with patch.object(C.R, "_acces"), patch.object(frappe, "throw", side_effect=ValueError):
            for field in ("condition", "doctype", "owner", "name"):
                with self.assertRaises(ValueError):
                    C.enregistrer_promotion({field: "x"})

    def test_attribut_refuse_valeurs_ambigues_avant_base(self):
        invalides = [[], [{"valeur": "Mono"}], [{"valeur": "Mono", "abrege": ""}],
                     [{"valeur": "Mono", "abrege": "M"}, {"valeur": "mono", "abrege": "T"}],
                     [{"valeur": "Mono", "abrege": "M"}, {"valeur": "Tri", "abrege": "m"}]]
        with patch.object(C.R, "_acces"), patch.object(frappe, "throw", side_effect=ValueError), \
             patch.object(frappe, "db", MagicMock()) as db:
            for valeurs in invalides:
                with self.assertRaises(ValueError):
                    C.enregistrer_attribut("Test", valeurs)
            db.get_value.assert_not_called()

    def test_attribut_garde_acces_obligatoire(self):
        with patch.object(C.R, "_acces", side_effect=frappe.PermissionError), \
             patch.object(frappe, "db", MagicMock()) as db:
            with self.assertRaises(frappe.PermissionError):
                C.enregistrer_attribut("Test", [{"valeur": "Mono", "abrege": "M"}], appliquer=1)
            db.get_value.assert_not_called()


if __name__ == "__main__":
    unittest.main()
