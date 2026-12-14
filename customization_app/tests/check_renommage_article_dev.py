"""Renommage natif via MCP sur DEV ; toutes les données de test sont annulées.

env/bin/python apps/customization_app/customization_app/tests/check_renommage_article_dev.py
"""
import contextlib
import io
import unittest
import uuid
from unittest.mock import patch

import frappe

from customization_app import assistant_editeur_articles as E
from customization_app import mcp_articles as M
from customization_app.mcp_chatgpt import traiter


class TestRenommageArticleDEV(unittest.TestCase):
    def setUp(self):
        with contextlib.redirect_stdout(io.StringIO()):
            frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
            frappe.connect()
        assert frappe.conf.developer_mode and not frappe.flags.in_test
        self.addCleanup(self.cleanup)
        frappe.set_user("Administrator")
        self.prefix = "MCP-RENAME-" + uuid.uuid4().hex[:10]
        self.code = self.prefix + "-OLD"
        self.nouveau = self.prefix + "-NEW"
        self.user = self.prefix.lower() + "@example.invalid"
        frappe.get_doc({"doctype": "User", "email": self.user, "first_name": "Test renommage MCP",
                        "send_welcome_email": 0,
                        "roles": [{"role": "Item Manager"}, {"role": "Assistant Articles"}]}).insert()
        self.doc = self.item(self.code)
        frappe.set_user(self.user)

    def item(self, code, **valeurs):
        return frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": code,
                               "item_group": "Coudes", "stock_uom": "Pièce", "is_stock_item": 0,
                               "custom_sync_avec_woocommerce": 0,
                               "taxes": [{"item_tax_template": "TVA 19% - A&S"}], **valeurs}).insert()

    def cleanup(self):
        frappe.db.rollback()
        if hasattr(self, "prefix"):
            self.assertFalse(frappe.get_all("Item", filters={"name": ["like", self.prefix + "%"]}, pluck="name"))
            self.assertFalse(frappe.db.exists("User", self.user))
            frappe.clear_cache(user=self.user)
        frappe.destroy()

    def appel(self, **args):
        result = traiter({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": "renommer_article", "arguments": {"code": self.code,
                                     "nouveau_code": self.nouveau, **args}}}, M._appeler, M.CATALOGUE)["result"]
        self.assertFalse(result["isError"], result)
        return result["structuredContent"]

    def test_apercu_sans_hook_et_renommage_liens_prix_ensemble(self):
        frappe.set_user("Administrator")
        price = frappe.get_doc({"doctype": "Item Price", "item_code": self.code,
                               "price_list": "Vente standard", "price_list_rate": 42}).insert()
        parent = self.item(self.prefix + "-BUNDLE")
        nested = frappe.get_doc({"doctype": "Product Bundle", "new_item_code": parent.name,
                                "items": [{"item_code": self.code, "qty": 3}]}).insert()
        attachment = frappe.get_doc({"doctype": "File", "file_url": "https://example.invalid/fixture.jpg",
                                    "attached_to_doctype": "Item", "attached_to_name": self.code}).insert()
        tax_row = self.doc.taxes[0].name
        frappe.set_user(self.user)
        with patch.object(frappe, "rename_doc", wraps=frappe.rename_doc) as rename:
            preview = self.appel()
            rename.assert_not_called()
        self.assertFalse(preview["applique"])
        self.assertEqual(preview["avant"]["nom"], self.code)
        self.assertEqual(preview["apres"]["nom"], self.nouveau)
        self.assertEqual(frappe.db.get_value("Item", self.code, "item_name"), self.code)
        self.assertFalse(frappe.db.exists("Item", self.nouveau))
        result = self.appel(appliquer=1, modifie_le=preview["modifie_le"], motif="Correction test")
        self.assertTrue(result["applique"])
        self.assertTrue(result["valeurs_relues"])
        self.assertEqual(result["code"], self.nouveau)
        self.assertEqual(result["apres"], {"code": self.nouveau, "item_code": self.nouveau, "nom": self.nouveau})
        self.assertFalse(frappe.db.exists("Item", self.code))
        self.assertEqual(frappe.db.get_value("Item Tax", tax_row, "parent"), self.nouveau)
        price.reload()
        self.assertEqual((price.item_code, price.price_list_rate), (self.nouveau, 42))
        nested.reload()
        self.assertEqual((nested.items[0].item_code, nested.items[0].qty), (self.nouveau, 3))
        self.assertEqual(frappe.db.get_value("File", attachment.name, "attached_to_name"), self.nouveau)
        self.assertTrue(frappe.db.exists("Comment", {"reference_doctype": "Item", "reference_name": self.nouveau,
                                                   "content": "Renommage MCP : Correction test"}))

    def test_article_parent_ensemble(self):
        frappe.set_user("Administrator")
        composant = self.item(self.prefix + "-COMP", is_stock_item=1)
        bundle = frappe.get_doc({"doctype": "Product Bundle", "new_item_code": self.code,
                                "items": [{"item_code": composant.name, "qty": 2}]}).insert()
        frappe.set_user(self.user)
        preview = self.appel()
        self.assertTrue(any("identifiant Product Bundle" in message for message in preview["avertissements"]))
        self.appel(appliquer=1, modifie_le=preview["modifie_le"])
        bundle.reload()
        self.assertEqual(bundle.name, self.code)
        self.assertEqual(bundle.new_item_code, self.nouveau)
        self.assertEqual((bundle.items[0].item_code, bundle.items[0].qty), (composant.name, 2))

    def test_position_stock_conservee(self):
        frappe.set_user("Administrator")
        self.doc.is_stock_item = 1
        self.doc.save()
        position = frappe.get_doc({"doctype": "Bin", "item_code": self.code,
                                  "warehouse": "Magasins - A&S", "actual_qty": 7,
                                  "valuation_rate": 12, "stock_value": 84}).insert()
        frappe.set_user(self.user)
        preview = self.appel()
        self.appel(appliquer=1, modifie_le=preview["modifie_le"])
        position.reload()
        self.assertEqual((position.item_code, position.actual_qty, position.valuation_rate, position.stock_value),
                         (self.nouveau, 7, 12, 84))

    def test_modele_et_variante(self):
        frappe.set_user("Administrator")
        attribut = self.prefix + "-ATTR"
        frappe.get_doc({"doctype": "Item Attribute", "attribute_name": attribut,
                        "item_attribute_values": [{"attribute_value": "Valeur", "abbr": "VAL"}]}).insert()
        self.doc.has_variants = 1
        self.doc.append("attributes", {"attribute": attribut})
        self.doc.save()
        from erpnext.controllers.item_variant import create_variant
        variante = create_variant(self.code, {attribut: "Valeur"})
        variante.insert()
        code_variante = variante.name
        frappe.set_user(self.user)
        preview = self.appel()
        self.appel(appliquer=1, modifie_le=preview["modifie_le"])
        variante.reload()
        self.assertEqual(variante.variant_of, self.nouveau)
        self.assertEqual(variante.name, code_variante)
        result = E.renommer_article(code_variante, self.prefix + "-VAR", appliquer=1,
                                   modifie_le=str(variante.modified))
        self.assertTrue(result["applique"])
        self.assertEqual(frappe.db.get_value("Item", result["code"], "variant_of"), self.nouveau)

    def test_nom_distinct_conserve_et_code_dans_url_encode(self):
        self.doc.item_name = "Un nom distinct"
        self.doc.save()
        self.nouveau += " / #1"
        preview = self.appel()
        result = self.appel(appliquer=1, modifie_le=preview["modifie_le"])
        self.assertEqual(result["apres"]["nom"], "Un nom distinct")
        self.assertTrue(result["url"].endswith("%20%2F%20%231"))

    def test_code_occupe_et_identique(self):
        frappe.set_user("Administrator")
        self.item(self.nouveau)
        frappe.set_user(self.user)
        with self.assertRaises(E.ErreurEdition) as error:
            E.renommer_article(self.code, self.nouveau)
        self.assertEqual(error.exception.mcp_detail["error_code"], "CONFLICT")
        with patch.object(frappe, "rename_doc") as rename:
            result = E.renommer_article(self.code, self.code, appliquer=1, modifie_le=str(self.doc.modified))
            self.assertFalse(result["applique"])
            rename.assert_not_called()

    def test_version_obligatoire_et_perimee(self):
        for version in (None, "2000-01-01 00:00:00", "date invalide"):
            with self.subTest(version=version), self.assertRaises(E.ErreurEdition):
                E.renommer_article(self.code, self.nouveau, appliquer=1, modifie_le=version)
        preview = self.appel()
        self.doc.description = "Modifiée après aperçu"
        self.doc.save()
        with self.assertRaises(E.ErreurEdition) as error:
            E.renommer_article(self.code, self.nouveau, appliquer=1, modifie_le=preview["modifie_le"])
        self.assertEqual(error.exception.mcp_detail["error_code"], "CONFLICT")
        self.assertFalse(frappe.db.exists("Item", self.nouveau))

    def test_permission_native_refusee(self):
        # Le rôle d'accès au MCP n'accorde pas à lui seul les droits d'écriture Item.
        frappe.set_user("Administrator")
        user = frappe.get_doc("User", self.user)
        user.set("roles", [{"role": "Assistant Articles"}])
        user.save()
        frappe.clear_cache(user=self.user)
        frappe.set_user(self.user)
        with self.assertRaises(frappe.PermissionError):
            E.renommer_article(self.code, self.nouveau)
        self.assertFalse(frappe.db.exists("Item", self.nouveau))

    def test_validation_native_nom_et_renommage_autorise(self):
        with self.assertRaises(frappe.NameError):
            E.renommer_article(self.code, "CODE<INVALIDE>")
        with patch.object(frappe.get_meta("Item"), "allow_rename", 0):
            with self.assertRaises(frappe.ValidationError):
                E.renommer_article(self.code, self.nouveau)
        self.assertTrue(frappe.db.exists("Item", self.code))

    def test_echec_apres_renommage_annule_la_transaction(self):
        preview = self.appel()
        with patch.object(E, "_document", side_effect=RuntimeError("Échec de relecture simulé")):
            with self.assertRaises(RuntimeError):
                E.renommer_article(self.code, self.nouveau, appliquer=1, modifie_le=preview["modifie_le"])
        # Le rollback annule aussi les fixtures créées dans cette transaction.
        self.assertFalse(frappe.db.exists("Item", self.code))
        self.assertFalse(frappe.db.exists("Item", self.nouveau))


if __name__ == "__main__":
    unittest.main(verbosity=2)
