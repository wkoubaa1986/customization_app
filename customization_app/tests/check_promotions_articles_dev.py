"""Parcours du vrai catalogue MCP Articles et moteur de promotions sur DEV.

Compte Articles existant, sans ajout de droits ; toutes les fixtures sont rollbackées.
Depuis frappe-bench : env/bin/python apps/customization_app/customization_app/tests/check_promotions_articles_dev.py
"""
import contextlib
import io
import unittest
import uuid

import frappe
from frappe.utils import add_days, nowdate

from customization_app import assistant_articles as R, mcp_articles as M
from customization_app.mcp_chatgpt import traiter


class TestPromotionsArticlesDEV(unittest.TestCase):
    def setUp(self):
        with contextlib.redirect_stdout(io.StringIO()):
            frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
            frappe.connect()
        assert frappe.conf.developer_mode and not frappe.flags.in_test
        self.suffix = uuid.uuid4().hex[:10]
        self.code = "MCP-PROMO-" + self.suffix
        self.autre = "MCP-HORS-PROMO-" + self.suffix
        self.addCleanup(self.cleanup)
        frappe.set_user(R.UTILISATEUR)
        self.assertIn(R.ROLE, frappe.get_roles())
        self.assertFalse(frappe.has_permission("Pricing Rule", "create"))
        self.listes = [p["name"] for p in self.appel("listes_prix", type_liste="vente")["listes"]]
        self.assertTrue({"Compte Pro", "Vente standard", "Technicien"} <= set(self.listes))
        self.parent = frappe.db.get_value("Item Group", "Coudes", "parent_item_group")
        self.appel("creer_article", code=self.code, nom="Fixture MCP promotions", groupe="Coudes", stock_suivi=0,
                   prix={p: 100 + i * 10 for i, p in enumerate(self.listes)})
        self.appel("creer_article", code=self.autre, nom="Fixture hors groupe", groupe="RO domestique avec pompe", stock_suivi=0)

    def cleanup(self):
        frappe.db.rollback()
        self.assertFalse(frappe.db.exists("Item", self.code))
        self.assertFalse(frappe.db.exists("Item", self.autre))
        self.assertFalse(frappe.db.exists("Pricing Rule", {"title": ["like", "%" + self.suffix + "%"]}))
        frappe.destroy()

    def appel(self, outil, erreur=None, **arguments):
        result = traiter({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": outil, "arguments": arguments}}, M._appeler, M.CATALOGUE)["result"]
        if erreur:
            self.assertTrue(result["isError"], result)
            self.assertEqual(result["structuredContent"]["error_code"], erreur, result)
        else:
            self.assertFalse(result["isError"], result)
        return result["structuredContent"]

    def valeurs(self, **changes):
        return {"title": "Test MCP " + self.suffix, "apply_on": "Item Code", "items": [{"item_code": self.code}],
                "rate_or_discount": "Discount Percentage", "discount_percentage": 12,
                "valid_from": nowdate(), "valid_upto": add_days(nowdate(), 10),
                "has_priority": 1, "priority": "20", "disable": 0, **changes}

    def simulation(self, liste, code=None, quantite=2):
        return self.appel("simuler_promotions", liste_prix=liste,
                          articles=[{"code": code or self.code, "quantite": quantite, "prix": 100}])["resultats_erpnext"][0]

    def test_decouverte_groupes_parents_pagination_et_promotions_existantes(self):
        self.assertTrue(self.appel("schema_promotions")["champs"])
        parent = next(g for g in self.appel("groupes_promotions", texte=self.parent)["groupes"] if g["groupe"] == self.parent)
        self.assertEqual(parent["groupe_parent"], 1)
        self.assertEqual(parent["articles_actifs"], self.appel("rechercher_articles", groupes=[self.parent], limite=1)["total"])
        pages = [self.appel("groupes_promotions", limite=3, debut=debut) for debut in (0, 3)]
        self.assertEqual(pages[0]["debut_suivant"], 3)
        self.assertFalse({g["groupe"] for g in pages[0]["groupes"]} & {g["groupe"] for g in pages[1]["groupes"]})
        self.assertTrue(self.appel("rechercher_promotions", limite=1)["promotions"])

    def test_promotion_article_dans_chaque_liste_de_vente(self):
        for i, liste in enumerate(self.listes):
            values = self.valeurs(for_price_list=liste, min_qty=2, title="Test " + liste + " " + self.suffix)
            total = frappe.db.count("Pricing Rule")
            self.assertFalse(self.appel("enregistrer_promotion", valeurs=values)["applique"])
            self.assertEqual(frappe.db.count("Pricing Rule"), total)
            created = self.appel("enregistrer_promotion", valeurs=values, appliquer=1)
            simulated = self.appel("simuler_promotions", liste_prix=liste, articles=[{"code": self.code, "quantite": 2}])
            self.assertEqual(simulated["lignes"][0]["price_list_rate"], 100 + i * 10)
            result = simulated["resultats_erpnext"][0]
            self.assertAlmostEqual(result["discount_percentage"], 12)
            self.assertIn(created["nom"], result["pricing_rules"])
            self.assertNotIn(created["nom"], self.simulation(liste, quantite=1).get("pricing_rules") or "")
            self.assertNotIn(created["nom"], self.simulation(liste, code=self.autre).get("pricing_rules") or "")
            self.assertIn(created["nom"], {p["name"] for p in self.appel("rechercher_promotions", article=self.code, liste_prix=liste, inclure_generales=0)["promotions"]})

    def test_groupe_parent_descendants_et_plusieurs_listes(self):
        for liste in ("Compte Pro", "Technicien"):
            values = self.valeurs(apply_on="Item Group", items=[], item_groups=[{"item_group": self.parent}], for_price_list=liste,
                                 title="Test groupe " + liste + " " + self.suffix)
            result = self.appel("enregistrer_promotion", valeurs=values, appliquer=1)
            self.assertIn(result["nom"], self.simulation(liste)["pricing_rules"])
            self.assertNotIn(result["nom"], self.simulation("Vente standard").get("pricing_rules") or "")
            self.assertNotIn(result["nom"], self.simulation(liste, code=self.autre).get("pricing_rules") or "")
            self.assertIn(result["nom"], {p["name"] for p in self.appel("rechercher_promotions", groupe=self.parent, liste_prix=liste)["promotions"]})
        self.assertEqual(self.appel("rechercher_promotions", groupe="Coudes", texte=self.suffix)["total"], 0)
        self.appel("rechercher_promotions", groupe="INEXISTANT-" + self.suffix, erreur="VALIDATION_ERROR")

    def test_promotion_generale_toutes_listes(self):
        result = self.appel("enregistrer_promotion", valeurs=self.valeurs(for_price_list=None), appliquer=1)
        for liste in self.listes:
            self.assertIn(result["nom"], self.simulation(liste)["pricing_rules"])
            self.assertIn(result["nom"], {p["name"] for p in self.appel("rechercher_promotions", liste_prix=liste, article=self.code)["promotions"]})
            self.assertNotIn(result["nom"], {p["name"] for p in self.appel("rechercher_promotions", liste_prix=liste, inclure_generales=0)["promotions"]})

    def test_modification_version_activation_et_periode(self):
        values = self.valeurs(for_price_list="Compte Pro")
        del values["disable"]
        created = self.appel("enregistrer_promotion", valeurs=values, appliquer=1)
        self.assertEqual(created["valeurs"]["disable"], 1)
        self.assertNotIn(created["nom"], self.simulation("Compte Pro").get("pricing_rules") or "")
        active = self.appel("enregistrer_promotion", nom=created["nom"], valeurs={"disable": 0, "discount_percentage": 15},
                            modifie_le=created["modifie_le"], appliquer=1)
        self.assertEqual(self.simulation("Compte Pro")["discount_percentage"], 15)
        self.appel("enregistrer_promotion", nom=created["nom"], valeurs={"disable": 1},
                   modifie_le=created["modifie_le"], appliquer=1, erreur="VALIDATION_ERROR")
        self.assertEqual(self.appel("fiche_promotion", nom=created["nom"])["valeurs"]["disable"], 0)
        self.appel("enregistrer_promotion", nom=created["nom"], valeurs={"valid_from": add_days(nowdate(), 2)},
                   modifie_le=active["modifie_le"], appliquer=1)
        self.assertNotIn(created["nom"], self.simulation("Compte Pro").get("pricing_rules") or "")

    def test_prix_fixe_remise_montant_et_article_offert(self):
        created = self.appel("enregistrer_promotion", valeurs=self.valeurs(for_price_list="Compte Pro"), appliquer=1)
        self.appel("enregistrer_promotion", nom=created["nom"], valeurs={"rate_or_discount": "Rate", "rate": 75}, appliquer=1)
        self.assertEqual(self.simulation("Compte Pro")["price_list_rate"], 75)
        self.appel("enregistrer_promotion", nom=created["nom"],
                   valeurs={"rate_or_discount": "Discount Amount", "discount_amount": 15}, appliquer=1)
        self.assertEqual(self.simulation("Compte Pro")["discount_amount"], 15)
        self.appel("enregistrer_promotion", nom=created["nom"],
                   valeurs={"price_or_product_discount": "Product", "same_item": 1, "free_qty": 1, "min_qty": 2}, appliquer=1)
        gift = self.simulation("Compte Pro")["free_item_data"][0]
        self.assertEqual(gift["item_code"], self.code)
        self.assertEqual(gift["qty"], 1)

    def test_liste_achat_et_validations_sans_ecriture_invalide(self):
        result = self.appel("enregistrer_promotion", valeurs=self.valeurs(for_price_list="Achat standard", selling=0, buying=1), appliquer=1)
        self.assertEqual(result["valeurs"]["buying"], 1)
        self.assertEqual(result["valeurs"]["selling"], 0)
        for changes in ({"for_price_list": "INEXISTANT-" + self.suffix},
                        {"items": [{"item_code": "INEXISTANT-" + self.suffix}]},
                        {"apply_on": "Item Group", "items": [], "item_groups": [{"item_group": "INEXISTANT-" + self.suffix}]},
                        {"condition": "1 == 1"}):
            total = frappe.db.count("Pricing Rule")
            self.appel("enregistrer_promotion", valeurs=self.valeurs(**changes), appliquer=1, erreur="VALIDATION_ERROR")
            self.assertEqual(frappe.db.count("Pricing Rule"), total)

    def test_programmes_existants_et_refus_guest(self):
        rule = frappe.get_all("Pricing Rule", filters={"promotional_scheme": ["is", "set"]}, pluck="name", limit_page_length=1)[0]
        avant = self.appel("fiche_promotion", nom=rule)
        self.appel("enregistrer_promotion", nom=rule, valeurs={"disable": 1}, appliquer=1, erreur="VALIDATION_ERROR")
        self.assertEqual(self.appel("fiche_promotion", nom=rule), avant)
        frappe.set_user("Guest")
        for outil, args in (("listes_prix", {}), ("groupes_promotions", {}), ("schema_promotions", {}),
                            ("enregistrer_promotion", {"valeurs": self.valeurs(), "appliquer": 1}),
                            ("simuler_promotions", {"articles": [{"code": self.code}]})):
            self.appel(outil, **args, erreur="PERMISSION_DENIED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
