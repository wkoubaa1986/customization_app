"""Tests d'intégration DEV de l'éditeur natif ; chaque transaction est annulée.

env/bin/python apps/customization_app/customization_app/tests/check_editeur_articles_dev.py
"""
import contextlib
import io
import unittest
import uuid
from unittest.mock import patch

import frappe
from customization_app import assistant_editeur_articles as E


class TestEditeurDEV(unittest.TestCase):
    def setUp(self):
        with contextlib.redirect_stdout(io.StringIO()):
            frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
            frappe.connect()
        assert frappe.conf.developer_mode and frappe.conf.assistant_catalogue_dev and not frappe.flags.in_test
        frappe.set_user("Administrator")
        self.suffix = uuid.uuid4().hex[:10]
        self.user = "mcp-editeur-test-" + self.suffix + "@example.invalid"
        self.addCleanup(self.cleanup)
        frappe.get_doc({"doctype": "User", "email": self.user, "first_name": "Test MCP éditeur",
                        "send_welcome_email": 0, "roles": [{"role": "Item Manager"}]}).insert()
        self.code = "MCP-EDIT-TEST-" + self.suffix
        self.doc = frappe.get_doc({"doctype": "Item", "item_code": self.code, "item_name": "Fixture MCP",
                                  "item_group": "Coudes", "stock_uom": "Pièce", "is_stock_item": 1,
                                  "taxes": [{"item_tax_template": "TVA 19% - A&S"}],
                                  "description": "Description initiale", "custom_sync_avec_woocommerce": 0})
        self.doc.insert()
        frappe.set_user(self.user)
        self.assertTrue(frappe.has_permission("Item", "write", doc=self.doc))

    def cleanup(self):
        frappe.db.rollback()
        frappe.clear_cache(user=self.user)
        if hasattr(self, "code"):
            self.assertFalse(frappe.db.exists("Item", self.code))
        self.assertFalse(frappe.db.exists("User", self.user))
        frappe.destroy()

    def apply(self, valeurs=None, tables=None):
        version = E.lire_fiche_article(self.code)["modifie_le"]
        return E.editer_article(self.code, valeurs, tables, appliquer=1, modifie_le=version)

    def test_standard_custom_null_concurrence(self):
        before = E.lire_fiche_article(self.code)
        args = {"description": "<p>Édition <strong>HTML</strong></p>", "custom_volume_m3": 1.25,
                "custom_web_short_description": "Texte personnalisé", "disabled": 0, "end_of_life": "2030-12-31"}
        preview = E.editer_article(self.code, args)
        self.assertFalse(preview["applique"])
        self.assertEqual(frappe.db.get_value("Item", self.code, "description"), "Description initiale")
        result = self.apply(args)
        self.assertTrue(result["valeurs_relues"])
        self.assertEqual(result["apres"]["champs"]["custom_volume_m3"], 1.25)
        self.assertEqual(result["apres"]["champs"]["description"], args["description"])
        meme_date = E.editer_article(self.code, {"end_of_life": "2030-12-31"})
        self.assertEqual(meme_date["changements"], [])
        with self.assertRaises(E.ErreurEdition) as err:
            E.editer_article(self.code, {"description": "Ancienne version"}, appliquer=1, modifie_le=before["modifie_le"])
        self.assertEqual(err.exception.mcp_detail["error_code"], "CONFLICT")
        result = self.apply({"custom_web_short_description": None, "end_of_life": ""})
        self.assertFalse(result["apres"]["champs"]["custom_web_short_description"])
        self.assertFalse(result["apres"]["champs"]["end_of_life"])
        self.assertEqual(result["apres"]["champs"]["description"], args["description"])

    def test_tables_ajout_modification_retrait(self):
        table = lambda op, **args: {"table": "barcodes", "operation": op, **args}
        result = self.apply(tables=[table("ajouter", valeurs={"barcode": "MCP-" + self.suffix})])
        row = result["apres"]["tables"]["barcodes"][0]
        self.assertTrue(row["name"])
        result = self.apply(tables=[table("modifier", name=row["name"], valeurs={"barcode": "MCP2-" + self.suffix})])
        self.assertEqual(result["apres"]["tables"]["barcodes"][0]["name"], row["name"])
        with self.assertRaises(E.ErreurEdition):
            self.apply(tables=[table("retirer", name="ligne-d-un-autre-article")])
        result = self.apply(tables=[table("retirer", name=row["name"])])
        self.assertEqual(result["apres"]["tables"]["barcodes"], [])
        with self.assertRaises(E.ErreurEdition):
            self.apply({"uoms": []})

    def test_stock_suivi_conditionnel_et_refus_natif_atomique(self):
        result = self.apply({"is_stock_item": 0})
        self.assertEqual(result["apres"]["champs"]["is_stock_item"], 0)
        # Ce couple est refusé par le contrôleur Item, pas par une blacklist MCP.
        with self.assertRaises(frappe.ValidationError):
            self.apply({"description": "Ne doit pas survivre", "has_serial_no": 1})
        self.assertFalse(frappe.db.exists("Item", self.code))  # rollback total : fixture non commitée

    def test_references_readonly_permissions(self):
        with self.assertRaises(E.ErreurEdition) as err:
            self.apply({"brand": "MCP-MARQUE-INEXISTANTE"})
        self.assertEqual(err.exception.mcp_detail["origine"], "erpnext")
        with self.assertRaises(E.ErreurEdition):
            self.apply({"last_purchase_rate": 100})
        with self.assertRaises(E.ErreurEdition):
            self.apply({"item_code": "RENOMMAGE"})
        frappe.set_user("Guest")
        for fn, args in [(E.schema_article, {}), (E.lire_fiche_article, {"code": self.code}),
                         (E.editer_article, {"code": self.code, "valeurs": {"description": "x"}})]:
            with self.assertRaises(frappe.PermissionError):
                fn(**args)

    def test_unites_taxes_defauts_et_normalisations(self):
        unite = frappe.get_all("UOM", filters={"name": ["!=", "Pièce"]}, pluck="name", limit=1)[0]
        defauts = E.lire_fiche_article(self.code)["tables"]["item_defaults"]
        operation_defaut = {"table": "item_defaults", "operation": "modifier", "name": defauts[0]["name"],
                            "valeurs": {"default_warehouse": "Magasins - A&S"}}
        result = self.apply(tables=[
            {"table": "uoms", "operation": "ajouter", "valeurs": {"uom": unite, "conversion_factor": 2}},
            operation_defaut])
        ligne = next(r for r in result["apres"]["tables"]["uoms"] if r["uom"] == unite)
        result = self.apply(tables=[{"table": "uoms", "operation": "modifier", "name": ligne["name"], "valeurs": {"conversion_factor": 3}}])
        self.assertEqual(next(r for r in result["apres"]["tables"]["uoms"] if r["name"] == ligne["name"])["conversion_factor"], 3)
        taxe = result["apres"]["tables"]["taxes"][0]
        result = self.apply(tables=[{"table": "taxes", "operation": "modifier", "name": taxe["name"], "valeurs": {"item_tax_template": "TVA 7% - A&S"}}])
        self.assertEqual(result["apres"]["tables"]["taxes"][0]["item_tax_template"], "TVA 7% - A&S")
        self.assertEqual(E.schema_article(self.code, "taxes", taxe["name"])["doctype"], "Item Tax")
        with self.assertRaises(E.ErreurEdition):
            self.apply(tables=[{"table": "taxes", "operation": "retirer", "name": taxe["name"]}])

    def test_attributs_et_effets_reels_variantes(self):
        frappe.set_user("Administrator")
        attr = frappe.get_doc({"doctype": "Item Attribute", "attribute_name": "MCP-ATTR-" + self.suffix,
                              "item_attribute_values": [{"attribute_value": "Option A", "abbr": "A"}, {"attribute_value": "Option B", "abbr": "B"}]}).insert()
        frappe.set_user(self.user)
        self.apply({"has_variants": 1}, tables=[{"table": "attributes", "operation": "ajouter", "valeurs": {"attribute": attr.name}}])
        frappe.set_user("Administrator")
        from erpnext.controllers.item_variant import create_variant
        variante = create_variant(self.code, {attr.name: "Option A"})
        variante.insert()
        frappe.set_user(self.user)
        preview = E.editer_article(self.code, {"description": "Description du parent actualisée"})
        self.assertEqual(preview["variantes"]["articles"], [variante.name])
        result = self.apply({"description": "Description du parent actualisée"})
        self.assertIn(variante.name, result["variantes"]["changements_constates"])
        self.assertEqual(result["variantes"]["execution"], "synchrone")
        # Les attributs sont exposés en tant que table, pas interdits par une liste de noms.
        self.assertTrue(any(f["champ"] == "attributes" and f["modifiable"] for f in E.schema_article(self.code)["champs"]))

    def test_echec_apres_ecriture_annule_tout(self):
        from erpnext.stock.doctype.item.item import Item
        with patch.object(Item, "on_update", side_effect=frappe.ValidationError("Échec du hook après écriture")):
            with self.assertRaises(frappe.ValidationError):
                self.apply({"description": "Écriture à annuler"}, tables=[{"table": "barcodes", "operation": "ajouter", "valeurs": {"barcode": "ROLLBACK-" + self.suffix}}])
        self.assertFalse(frappe.db.exists("Item Barcode", {"barcode": "ROLLBACK-" + self.suffix}))
        self.assertFalse(frappe.db.exists("Item", self.code))

    def test_decouverte_dynamique_niveau_champ_et_conditions(self):
        original = frappe.get_meta
        # Nouveau champ de métadonnées sans DDL dans la base : démontre la découverte sans liste codée.
        def meta(doctype, *args, **kwargs):
            m = original(doctype, *args, **kwargs)
            if doctype == "Item":
                import copy
                m = copy.deepcopy(m)
                m.append("fields", {"fieldname": "custom_mcp_nouveau", "label": "Nouveau champ", "fieldtype": "Data"})
                m.get_field("custom_volume_m3").permlevel = 9
                m.get_field("custom_web_short_description").read_only_depends_on = "eval:doc.disabled == 1"
            return m
        with patch.object(frappe, "get_meta", side_effect=meta):
            fields = {f["champ"]: f for f in E.schema_article(self.code)["champs"]}
            self.assertIn("custom_mcp_nouveau", fields)
            self.assertFalse(fields["custom_volume_m3"]["lecture_autorisee"])
            with self.assertRaises(E.ErreurEdition):
                self.apply({"custom_volume_m3": 1})
            with self.assertRaises(E.ErreurEdition):
                self.apply({"disabled": 1, "custom_web_short_description": "Interdit par condition"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
