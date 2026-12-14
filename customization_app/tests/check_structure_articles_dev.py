"""Recette MCP Articles sur DEV ; rollback des données, DDL Custom Field intercepté.

env/bin/python apps/customization_app/customization_app/tests/check_structure_articles_dev.py
"""
import contextlib
import io
import unittest
import uuid
from unittest.mock import patch

import frappe

from customization_app import assistant_editeur_articles as E
from customization_app import assistant_structure_articles as S
from customization_app import mcp_articles as M
from customization_app.mcp_chatgpt import traiter


class TestStructureArticlesDEV(unittest.TestCase):
    def setUp(self):
        with contextlib.redirect_stdout(io.StringIO()):
            frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
            frappe.connect()
        assert frappe.conf.developer_mode and not frappe.flags.in_test
        frappe.set_user("Administrator")
        self.suffix = uuid.uuid4().hex[:10]
        self.code = "MCP-STRUCTURE-" + self.suffix
        self.attribut = "MCP-ATTR-STRUCTURE-" + self.suffix
        self.champ = "custom_mcp_structure_" + self.suffix
        self.addCleanup(self.cleanup)

    def cleanup(self):
        frappe.db.rollback()
        frappe.clear_cache(doctype="Item")
        for dt, name in [("Item", self.code), ("Item Attribute", self.attribut), ("Custom Field", "Item-" + self.champ)]:
            self.assertFalse(frappe.db.exists(dt, name))
        frappe.destroy()

    def appel(self, outil, **args):
        r = traiter({"id": 1, "method": "tools/call", "params": {"name": outil, "arguments": args}}, M._appeler, M.CATALOGUE)["result"]
        self.assertFalse(r["isError"], r)
        return r["structuredContent"]

    def valeurs_article(self):
        return {"item_code": self.code, "item_name": "Fixture structure MCP", "item_group": "Coudes",
                "stock_uom": "Pièce", "description": "Description initiale", "is_stock_item": 0,
                "custom_sync_avec_woocommerce": 0, "custom_volume_m3": 1.25}

    def test_creation_complete_et_edition_mcp(self):
        args = {"valeurs": self.valeurs_article(), "tables": [
            {"table": "taxes", "operation": "ajouter", "valeurs": {"item_tax_template": "TVA 19% - A&S"}},
            {"table": "barcodes", "operation": "ajouter", "valeurs": {"barcode": self.code}}]}
        preview = self.appel("creer_fiche_article", **args)
        self.assertFalse(preview["applique"])
        self.assertFalse(frappe.db.exists("Item", self.code))
        result = self.appel("creer_fiche_article", **args, appliquer=1)
        self.assertTrue(result["cree"])
        self.assertEqual(result["apres"]["champs"]["custom_volume_m3"], 1.25)
        self.assertEqual(result["apres"]["tables"]["barcodes"][0]["barcode"], self.code)
        with self.assertRaises(E.ErreurEdition):
            E.creer_fiche_article(self.valeurs_article(), appliquer=1)
        fiche = self.appel("lire_fiche_article", code=self.code)
        edition = self.appel("editer_article", code=self.code, valeurs={"custom_web_short_description": "Test", "weight_per_unit": 2},
                             appliquer=1, modifie_le=fiche["modifie_le"])
        self.assertTrue(edition["valeurs_relues"])
        self.assertEqual(edition["apres"]["champs"]["weight_per_unit"], 2)

    def test_creation_invalide_et_champs_systeme(self):
        for valeurs in ({**self.valeurs_article(), "owner": "Guest"},
                        {**self.valeurs_article(), "champ_inexistant": 1},
                        {**self.valeurs_article(), "brand": "INEXISTANT-" + self.suffix},
                        {**self.valeurs_article(), "last_purchase_rate": 10}):
            with self.assertRaises(E.ErreurEdition):
                E.creer_fiche_article(valeurs, appliquer=1)
        self.assertFalse(frappe.db.exists("Item", self.code))

    def test_attribut_valeurs_versions_et_lignes(self):
        args = {"nom": self.attribut, "valeurs": [{"attribute_value": "Bleu", "abbr": "BL"}]}
        self.assertFalse(self.appel("creer_attribut", **args)["applique"])
        self.assertFalse(frappe.db.exists("Item Attribute", self.attribut))
        self.assertTrue(self.appel("creer_attribut", **args, appliquer=1)["cree"])
        fiche = self.appel("lire_attribut", nom=self.attribut)
        row = fiche["tables"]["item_attribute_values"][0]
        operations = [{"table": "item_attribute_values", "operation": "modifier", "name": row["name"],
                       "valeurs": {"attribute_value": "Bleu clair", "abbr": "BC"}},
                      {"table": "item_attribute_values", "operation": "ajouter", "valeurs": {"attribute_value": "Rouge", "abbr": "R"}}]
        with self.assertRaises(E.ErreurEdition):
            S.modifier_attribut(self.attribut, operations=operations, appliquer=1)
        result = self.appel("modifier_attribut", nom=self.attribut, operations=operations, appliquer=1, modifie_le=fiche["modifie_le"])
        rows = result["apres"]["tables"]["item_attribute_values"]
        self.assertEqual(rows[0]["name"], row["name"])
        self.assertEqual(rows[0]["attribute_value"], "Bleu clair")
        self.assertEqual(len(rows), 2)
        with self.assertRaises(E.ErreurEdition):
            S.modifier_attribut(self.attribut, proprietes={"disabled": 1}, appliquer=1, modifie_le=fiche["modifie_le"])
        removed = self.appel("modifier_attribut", nom=self.attribut, operations=[
            {"table": "item_attribute_values", "operation": "retirer", "name": rows[1]["name"]}],
            appliquer=1, modifie_le=result["modifie_le"])
        self.assertEqual(len(removed["apres"]["tables"]["item_attribute_values"]), 1)

    def test_attribut_numerique_et_validation_native(self):
        result = self.appel("creer_attribut", nom=self.attribut, proprietes={"numeric_values": 1, "from_range": 1, "to_range": 10, "increment": 0.5}, appliquer=1)
        self.assertTrue(result["validation_complete"])
        with self.assertRaises(frappe.ValidationError):
            S.modifier_attribut(self.attribut, proprietes={"increment": 0}, appliquer=1, modifie_le=result["modifie_le"])
        self.assertFalse(frappe.db.exists("Item Attribute", self.attribut))

    def test_attribut_partage_propage_et_rapporte_les_codes(self):
        self.appel("creer_attribut", nom=self.attribut, valeurs=[{"attribute_value": "Bleu", "abbr": "BL"}], appliquer=1)
        E.creer_fiche_article({**self.valeurs_article(), "has_variants": 1}, tables=[
            {"table": "taxes", "operation": "ajouter", "valeurs": {"item_tax_template": "TVA 19% - A&S"}},
            {"table": "attributes", "operation": "ajouter", "valeurs": {"attribute": self.attribut}}], appliquer=1)
        from erpnext.controllers.item_variant import create_variant
        variante = create_variant(self.code, {self.attribut: "Bleu"}).insert()
        avant_code = variante.name
        fiche = self.appel("lire_attribut", nom=self.attribut)
        row = fiche["tables"]["item_attribute_values"][0]
        result = self.appel("modifier_attribut", nom=self.attribut, operations=[
            {"table": "item_attribute_values", "operation": "modifier", "name": row["name"],
             "valeurs": {"attribute_value": "Bleu clair", "abbr": "BC"}}], appliquer=1, modifie_le=fiche["modifie_le"])
        self.assertIn(avant_code, result["articles_avant"])
        variantes = frappe.get_all("Item", filters={"variant_of": self.code}, pluck="name")
        self.assertEqual(len(variantes), 1)
        self.assertNotEqual(variantes[0], avant_code)
        self.assertIn(variantes[0], result["articles_apres"])
        self.assertEqual(frappe.get_doc("Item", variantes[0]).attributes[0].attribute_value, "Bleu clair")

    def test_champ_personnalise_cycle_natif_sans_ddl(self):
        with patch.object(frappe.db, "updatedb") as ddl:
            args = {"champ": self.champ, "libelle": "Matière MCP", "type_champ": "Select", "proprietes": {"options": "PVC\nInox", "insert_after": "description"}}
            self.assertFalse(self.appel("creer_champ_article", **args)["applique"])
            ddl.assert_not_called()
            self.assertFalse(frappe.db.exists("Custom Field", "Item-" + self.champ))
            result = self.appel("creer_champ_article", **args, appliquer=1)
            self.assertTrue(result["cree"])
            ddl.assert_called_with("Item")
            meta = {f["champ"]: f for f in E.schema_article()["champs"]}
            self.assertIn(self.champ, meta)
            self.assertTrue(meta[self.champ]["modifiable"])
            fiche = self.appel("lire_champ_article", champ=self.champ)
            result = self.appel("modifier_champ_article", champ=self.champ, proprietes={"label": "Matière actualisée", "options": "PVC\nInox\nLaiton"}, appliquer=1, modifie_le=fiche["modifie_le"])
            self.assertEqual(result["apres"]["champs"]["label"], "Matière actualisée")
            for props in ({"dt": "User"}, {"fieldname": "custom_autre"}, {"owner": "Guest"}):
                with self.assertRaises(E.ErreurEdition):
                    S.modifier_champ_article(self.champ, props)
            with self.assertRaises(E.ErreurEdition):
                S.creer_champ_article(self.champ, "Doublon", appliquer=1)
            with self.assertRaises(E.ErreurEdition):
                S.modifier_champ_article("item_name", {"label": "Standard"})

    def test_permissions_natives_sans_ajout_de_roles(self):
        from customization_app.assistant_articles import UTILISATEUR
        self.assertTrue(frappe.db.exists("User", UTILISATEUR))
        frappe.set_user(UTILISATEUR)
        for dt in ("Item", "Item Attribute", "Custom Field"):
            self.assertFalse(frappe.has_permission(dt, "create"))
        for fn, args in [(E.creer_fiche_article, {"valeurs": self.valeurs_article()}),
                         (S.creer_attribut, {"nom": self.attribut}),
                         (S.creer_champ_article, {"champ": self.champ, "libelle": "Test"})]:
            with self.assertRaises(frappe.PermissionError):
                fn(**args)
        frappe.set_user("Guest")
        with self.assertRaises(frappe.PermissionError):
            M._appeler("schema_article", {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
