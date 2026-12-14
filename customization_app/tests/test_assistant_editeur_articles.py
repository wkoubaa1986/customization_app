"""Tests purs : conversions strictes, conditions sans exécution et schémas MCP."""
import unittest
from unittest.mock import patch

import frappe
from customization_app import assistant_editeur_articles as E, mcp_dev as D, mcp_chatgpt as M, mcp_articles as R


class TestEditeur(unittest.TestCase):
    def test_types_et_effacements(self):
        for t in ("Data", "Date", "Int", "Currency", "Check"):
            df = frappe._dict(fieldname="test", fieldtype=t)
            self.assertIsNone(E._convertir(df, None))
            self.assertEqual(E._convertir(df, ""), "")
        for t, v in [("Check", "oui-peut-etre"), ("Int", 1.5), ("Float", float("nan")),
                     ("Date", "2026-02-30"), ("Select", "invalide"), ("Data", {"x": 1})]:
            with self.assertRaises(E.ErreurEdition):
                E._convertir(frappe._dict(fieldname="test", fieldtype=t, options="A\nB"), v)
        self.assertEqual(E._convertir(frappe._dict(fieldtype="Text Editor"), " <p>Texte</p> "), " <p>Texte</p> ")

    def test_conditions_bornees_sans_eval(self):
        doc = frappe._dict(has_variants=1, variant_of=None, variant_based_on="Item Attribute", x=0)
        self.assertTrue(E._condition("eval:(doc.has_variants || doc.variant_of) && doc.variant_based_on==='Item Attribute'", doc))
        self.assertTrue(E._condition("eval:!doc.x && in_list(['Item Attribute'], doc.variant_based_on)", doc))
        self.assertFalse(E._condition("eval:doc.has_variants !== 1", doc))
        self.assertTrue(E._condition("eval:doc.has_variants == '1'", doc))
        self.assertFalse(E._condition("eval:doc.has_variants === '1'", doc))
        self.assertIsNone(E._condition("fn:custom_form_function", doc))
        self.assertIsNone(E._condition("eval:__import__('os').system('false')", doc))
        self.assertIsNone(E._condition("eval:doc.get_password()", doc))

    def test_schema_et_routage(self):
        outils = {t["name"]: t for t in D.liste()}
        for name in ("schema_article", "lire_fiche_article", "editer_article"):
            self.assertIn(name, outils)
        self.assertFalse(outils["lire_champs"]["annotations"]["readOnlyHint"] is False)
        with patch.object(D, "actif", return_value=True), patch.object(E, "modifier_champs", return_value={"ok": 1}) as fn:
            D.appeler("modifier_champs", {"code": "X", "valeurs": {"description": None}})
            fn.assert_called_once_with(code="X", valeurs={"description": None})

    def test_erreurs_classees(self):
        for origin, code in [("permission", "PERMISSION_DENIED"), ("erpnext", "VALIDATION_ERROR"), ("connecteur", "CONNECTOR_RESTRICTION")]:
            r = M._erreur_outil(E.ErreurEdition("Refus précis", origin, code, champ="x"), "editer_article")
            self.assertEqual(r["structuredContent"]["origine"], origin)
            self.assertEqual(r["structuredContent"]["champ"], "x")

    def test_renommage_schema_et_routage_des_deux_catalogues(self):
        arguments = {"code": "ANCIEN", "nouveau_code": "NOUVEAU", "appliquer": 1,
                     "modifie_le": "2026-11-23 10:00:00", "motif": "Correction de référence"}
        self.enterContext(patch.object(D, "actif", return_value=True))
        for catalogue, appeler in ((R, R._appeler), (D, D.appeler)):
            outil = next(t for t in catalogue.liste() if t["name"] == "renommer_article")
            self.assertEqual(outil["inputSchema"]["required"], ["code", "nouveau_code"])
            self.assertFalse(outil["annotations"]["readOnlyHint"])
            self.assertTrue(outil["annotations"]["destructiveHint"])
            with patch.object(R.R, "_acces"), patch.object(D, "actif", return_value=True), \
                    patch.object(E, "renommer_article", return_value={"applique": True}) as fn:
                self.assertTrue(appeler("renommer_article", arguments)["applique"])
                fn.assert_called_once_with(**arguments)

    def test_renommage_arguments_invalides_avant_acces_base(self):
        with patch.object(frappe, "get_doc") as get_doc:
            for code in (None, "", " ", " X", "X ", "X\nY", "X\x00Y", "X" * 141, 123, {"code": "X"}):
                with self.subTest(nouveau_code=code), self.assertRaises(E.ErreurEdition):
                    E.renommer_article("ANCIEN", code)
            for appliquer in (None, "1", 2):
                with self.subTest(appliquer=appliquer), self.assertRaises(E.ErreurEdition):
                    E.renommer_article("ANCIEN", "NOUVEAU", appliquer=appliquer)
            get_doc.assert_not_called()


if __name__ == "__main__":
    unittest.main()
