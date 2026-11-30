"""Adaptateurs Stock & achats : permissions, limites et états natifs, sans DB/API."""
from copy import deepcopy
from datetime import date
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app import stock_achats_assistant_tools as T


class ReadToolsTest(unittest.TestCase):
    def setUp(self):
        self.roles = {"Stock User"}
        self.permissions = {"Item", "Warehouse"}
        self.denied_docs = set()
        self.stock_create = False
        self.imposed = None
        self.docs = {}
        self.list_rows = {}
        self.query_calls = []
        def has_permission(doctype, ptype="read", doc=None):
            return (self.stock_create if ptype == "create" and doctype == "Stock Entry" else
                    doctype in self.permissions and (doctype, doc) not in self.denied_docs)
        def get_doc(doctype, name):
            if (doctype, name) not in self.docs:
                raise frappe.DoesNotExistError
            return self.docs[(doctype, name)]
        def get_list(doctype, **kwargs):
            self.query_calls.append((doctype, kwargs))
            if doctype == "Warehouse":
                rows = [{"name": "Magasin", "warehouse_name": "Magasin"}, {"name": "Véhicule", "warehouse_name": "Véhicule"}]
                selected = (kwargs.get("filters") or {}).get("name")
                return [row for row in rows if not selected or row["name"] == selected]
            return deepcopy(self.list_rows.get(doctype, []))
        self.frappe = SimpleNamespace(session=SimpleNamespace(user="stock@example.com"),
            get_roles=Mock(side_effect=lambda *a: list(self.roles)), has_permission=Mock(side_effect=has_permission),
            get_list=Mock(side_effect=get_list), get_doc=Mock(side_effect=get_doc),
            PermissionError=frappe.PermissionError, DoesNotExistError=frappe.DoesNotExistError,
            scrub=frappe.scrub, db=Mock(), get_all=Mock(side_effect=AssertionError("get_all interdit dans l’adaptateur")))
        self.enterContext(patch.object(T, "frappe", self.frappe))
        self.stock = SimpleNamespace(LECTEURS={"Stock User", "Stock Manager", "Responsable magasin", "System Manager", "Sous-traitant"},
            _lecture=Mock(), est_responsable=Mock(side_effect=lambda: bool(self.roles & {"Responsable magasin", "System Manager"})),
            _entrepot_impose=Mock(side_effect=lambda: self.imposed), get_solde=Mock(return_value={"articles": []}),
            _champs_validation=Mock(return_value=False), _mon_employe=Mock(return_value=None),
            _tour=Mock(return_value="Magasin"), _a_moi=Mock(return_value=True), CHAMP_VALIDEUR="custom_validation_employe",
            _acces_verification=Mock(), detail_verification=Mock(side_effect=AssertionError("Écritures interdites")),
            get_mouvements=Mock(return_value={"articles": []}), get_mouvements_article=Mock(return_value={"lignes": [], "limite": 300}))
        self.inventory = SimpleNamespace(est_autorise=Mock(side_effect=lambda: "Inventaire Magasin" in self.roles), _acces=Mock())
        self.discrepancy = SimpleNamespace(analyser_ligne=Mock(), expliquer=Mock(return_value={"verdict": "Probable", "phrases": ["Contrôler les pièces autorisées."]}))
        self.family = SimpleNamespace(_acces=Mock(), lire_analyse=Mock())
        self.transform = SimpleNamespace(_verifier_acces=Mock(), simuler=Mock(), alertes_stock=Mock(return_value=["Stock insuffisant"]))
        self.valuation = SimpleNamespace(ALLOWED_USER="dedicated@example.com", _guard=Mock(), get_analysis=Mock())
        self.modules = {"stock_entrepots": self.stock, "inventaire_magasin": self.inventory,
                        "inventaire_analyse": self.discrepancy, "analyse_famille": self.family,
                        "transformation_articles": self.transform, "analyse_articles": self.valuation}
        self.enterContext(patch.object(T, "_module", side_effect=lambda name: self.modules[name]))
        self.enterContext(patch.object(T, "nowdate", return_value="2026-11-30"))

    def doc(self, doctype, name, **values):
        doc = frappe._dict(doctype=doctype, name=name, docstatus=0, items=[], **values)
        self.docs[(doctype, name)] = doc
        return doc

    def run_tool(self, name, args=None, context=None):
        result = T.execute(name, args or {}, context)
        json.dumps(result)
        return result


class TestCatalogAndBoundaries(ReadToolsTest):
    def test_catalog_only_advertises_native_authorized_capabilities(self):
        names = {tool["name"] for tool in T.catalog()}
        self.assertEqual(names, {"stock_warehouses", "stock_balance", "stock_movements", "pending_reminders", "item_details"})
        self.assertNotIn("article_valuation", names)
        self.assertNotIn("transformation_simulate", names)
        json.dumps(T.catalog())
        self.assertFalse(self.run_tool("article_valuation", {"search": "article"})["ok"])
        self.valuation.get_analysis.assert_not_called()

    def test_system_manager_does_not_bypass_dedicated_analysis_guard(self):
        self.roles = {"System Manager"}
        self.assertNotIn("article_valuation", {tool["name"] for tool in T.catalog()})
        self.frappe.session.user = "dedicated@example.com"
        self.assertIn("article_valuation", {tool["name"] for tool in T.catalog()})

    def test_guest_has_no_catalog_or_reminders(self):
        self.frappe.session.user = "Guest"
        self.permissions.update(T.PURCHASE_TYPES)
        self.assertEqual(T.catalog(), [])
        self.assertEqual(T.reminders()["items"], [])
        self.frappe.get_list.assert_not_called()

    def test_unknown_tools_and_extra_arguments_do_not_run(self):
        for name, args in (("delete_document", {}), ("stock_balance", {"ignore_permissions": True}),
                           ("stock_balance", {"negative_only": "yes"}), ("item_details", {})):
            with self.subTest(name=name, args=args):
                self.assertFalse(self.run_tool(name, args)["ok"])
        self.stock.get_solde.assert_not_called()
        self.frappe.get_doc.assert_not_called()

    def test_tool_rights_are_rechecked_after_catalog(self):
        T.catalog()
        self.roles.clear()
        self.assertFalse(self.run_tool("stock_balance")["ok"])
        self.stock.get_solde.assert_not_called()

    def test_context_cannot_supply_privileges_or_quantities(self):
        self.stock.get_solde.return_value = {"articles": [{"item_code": "I1", "qte": 3, "valeur": 999}]}
        result = self.run_tool("stock_balance", context={"screen": "stock", "warehouse": "Magasin",
            "can_manage": True, "roles": ["System Manager"], "qty": 99999, "filters": {"sql": "secret"}})
        self.assertTrue(result["ok"])
        row = result["data"]["warehouses"][0]["articles"][0]
        self.assertEqual(row["qte"], 3)
        self.assertNotIn("valeur", row)
        self.stock.get_solde.assert_called_once_with(entrepot="Magasin", recherche=None, negatifs=0, a_reappro=0, jamais_comptes=0)

    def test_native_errors_never_return_sql_or_secrets(self):
        self.stock.get_solde.side_effect = RuntimeError("SELECT private-api-key")
        result = self.run_tool("stock_balance", {"warehouse": "Magasin"})
        self.assertFalse(result["ok"])
        self.assertNotIn("SELECT", json.dumps(result))
        self.assertNotIn("private", json.dumps(result))


class TestStockReads(ReadToolsTest):
    def test_imposed_warehouse_cannot_be_overridden(self):
        self.roles = {"Sous-traitant"}
        self.imposed = "Véhicule"
        result = self.run_tool("stock_warehouses")
        self.assertEqual(result["data"]["warehouses"], [{"name": "Véhicule", "warehouse_name": "Véhicule"}])
        self.assertFalse(self.run_tool("stock_balance", {"warehouse": "Magasin"})["ok"])
        self.stock.get_solde.assert_not_called()
        self.assertTrue(self.run_tool("stock_balance")["ok"])
        self.assertEqual(self.stock.get_solde.call_args.kwargs["entrepot"], "Véhicule")

    def test_missing_subcontractor_warehouse_fails_closed(self):
        self.roles = {"Sous-traitant"}
        self.assertFalse(self.run_tool("stock_warehouses")["ok"])
        self.frappe.get_list.assert_not_called()

    def test_stock_filters_and_limits_keep_only_permitted_articles(self):
        self.stock.get_solde.return_value = {"articles": [{"item_code": "I" + str(i), "qte": i, "valeur": 100} for i in range(40)]}
        self.denied_docs.add(("Item", "I0"))
        result = self.run_tool("stock_balance", {"warehouse": "Magasin", "negative_only": True, "search": "filtre"})
        self.assertTrue(result["limited"])
        self.assertEqual(len(result["data"]["warehouses"][0]["articles"]), T.MAX_ROWS)
        self.assertNotIn('"I0"', json.dumps(result))
        self.assertNotIn('"valeur"', json.dumps(result))
        self.assertLessEqual(len(result["links"]), T.MAX_LINKS)
        self.assertEqual(self.stock.get_solde.call_args.kwargs["negatifs"], 1)

    def test_stock_keeps_combined_current_filters_and_explicit_false_override(self):
        context = {"screen": "stock", "filters": {"negative_only": True, "replenishment_only": True,
                                                    "never_counted_only": True, "status": "unrelated"}}
        result = self.run_tool("stock_balance", {"warehouse": "Magasin"}, context)
        self.assertTrue(result["ok"])
        kwargs = self.stock.get_solde.call_args.kwargs
        self.assertEqual((kwargs["negatifs"], kwargs["a_reappro"], kwargs["jamais_comptes"]), (1, 1, 1))
        self.assertEqual(result["data"]["filters_applied"], {"negative_only": True, "replenishment_only": True, "never_counted_only": True})
        result = self.run_tool("stock_balance", {"warehouse": "Magasin", "negative_only": False}, context)
        kwargs = self.stock.get_solde.call_args.kwargs
        self.assertEqual((kwargs["negatifs"], kwargs["a_reappro"], kwargs["jamais_comptes"]), (0, 1, 1))
        self.assertFalse(result["data"]["filters_applied"]["negative_only"])

    def test_stock_value_only_for_native_responsible(self):
        self.roles.add("Responsable magasin")
        self.stock.get_solde.return_value = {"articles": [{"item_code": "I1", "qte": 1, "valeur": 10.125}]}
        result = self.run_tool("stock_balance", {"warehouse": "Magasin"})
        self.assertEqual(result["data"]["warehouses"][0]["articles"][0]["valeur"], 10.125)

    def test_movement_document_links_require_exact_read_permission(self):
        self.permissions.add("Purchase Receipt")
        self.denied_docs.add(("Purchase Receipt", "HIDDEN"))
        self.stock.get_mouvements_article.return_value = {"lignes": [
            {"date": "2026-11-20", "entrepot": "Magasin", "qte": 1, "type": "Purchase Receipt", "piece": "PR1", "fournisseur": "Supplier"},
            {"date": "2026-11-20", "entrepot": "Magasin", "qte": 2, "type": "Purchase Receipt", "piece": "HIDDEN", "remarque": "secret"}], "limite": 300}
        result = self.run_tool("stock_movements", {"warehouse": "Magasin", "item_code": "I1", "direction": "entrees"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["links"], [{"doctype": "Purchase Receipt", "name": "PR1", "label": "PR1"}])
        self.assertNotIn("HIDDEN", json.dumps(result))
        self.assertNotIn("secret", json.dumps(result))
        self.assertEqual(self.stock.get_mouvements_article.call_args.kwargs["debut"], "2026-10-31")

    def test_movement_direction_uses_current_page_selector_and_validates_it(self):
        result = self.run_tool("stock_movements", {"warehouse": "Magasin"}, {"screen": "stock", "filters": {"direction": "entrees"}})
        self.assertTrue(result["ok"])
        self.assertEqual(self.stock.get_mouvements.call_args.kwargs["sens"], "entrees")
        self.assertEqual(result["data"]["direction"], "entrees")
        self.stock.get_mouvements.reset_mock()
        result = self.run_tool("stock_movements", {"warehouse": "Magasin"}, {"filters": {"direction": "unknown"}})
        self.assertFalse(result["ok"])
        self.stock.get_mouvements.assert_not_called()

    def test_overlong_or_reversed_period_is_rejected_before_native_read(self):
        for start, end in (("2020-01-01", "2026-11-30"), ("2026-12-01", "2026-11-30")):
            result = self.run_tool("stock_movements", {"warehouse": "Magasin", "date_from": start, "date_to": end})
            self.assertFalse(result["ok"])
        self.stock.get_mouvements.assert_not_called()

    def test_item_details_never_returns_valuation_fields(self):
        self.list_rows["Item"] = [{"name": "I1", "stock_uom": "Pièce"}]
        result = self.run_tool("item_details", {"item_code": "I1"})
        self.assertTrue(result["ok"])
        fields = self.query_calls[-1][1]["fields"]
        self.assertNotIn("valuation_rate", fields)
        self.assertEqual(self.query_calls[-1][1]["filters"], {"name": "I1"})
        self.denied_docs.add(("Item", "I1"))
        self.assertFalse(self.run_tool("item_details", {"item_code": "I1"})["ok"])


    def test_verification_reads_stored_snapshot_without_native_refresh(self):
        self.permissions.add("Verification Stock")
        doc = self.doc("Verification Stock", "VS1", entrepot="Magasin", statut="En cours", modified="2026-11-30 09:00:00")
        doc.lignes = [frappe._dict(item_code="I1", qte_systeme=5, compte=0, qte_comptee=0, ecart=0, taux=9, valeur_ecart=45)]
        result = self.run_tool("stock_verification", {"name": "VS1"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["data"]["snapshot_only"])
        self.assertIsNone(result["data"]["rows"][0]["qte_comptee"])
        self.assertIsNone(result["data"]["rows"][0]["ecart"])
        self.assertNotIn("taux", json.dumps(result))
        self.stock._acces_verification.assert_called_once_with("Magasin")
        self.stock.detail_verification.assert_not_called()

    def test_historical_verification_can_read_a_disabled_but_permitted_warehouse(self):
        self.permissions.add("Verification Stock")
        self.doc("Verification Stock", "VS1", entrepot="Old Warehouse", lignes=[])
        original = self.frappe.get_list.side_effect
        def get_list(doctype, **kwargs):
            if doctype == "Warehouse" and "disabled" not in kwargs["filters"]:
                return [{"name": "Old Warehouse", "warehouse_name": "Old Warehouse"}]
            return original(doctype, **kwargs)
        self.frappe.get_list.side_effect = get_list
        self.assertTrue(self.run_tool("stock_verification", {"name": "VS1"})["ok"])
        self.assertFalse(self.run_tool("stock_balance", {"warehouse": "Old Warehouse"})["ok"])

    def test_verification_requires_native_employee_or_responsible_access(self):
        self.permissions.add("Verification Stock")
        self.doc("Verification Stock", "VS1", entrepot="Magasin", lignes=[])
        self.stock._acces_verification.side_effect = frappe.PermissionError
        self.assertFalse(self.run_tool("stock_verification", {"name": "VS1"})["ok"])
        self.stock.detail_verification.assert_not_called()


class TestInventoryFamilyTransformation(ReadToolsTest):
    def test_inventory_recomputes_phrases_after_removing_hidden_stock_and_documents(self):
        self.roles.add("Inventaire Magasin")
        self.permissions.update({"Inventaire Magasin", "Sales Order", "Delivery Note"})
        self.doc("Inventaire Magasin", "INV1", entrepot="Magasin")
        self.denied_docs.add(("Delivery Note", "HIDDEN"))
        self.discrepancy.analyser_ligne.return_value = {"fiche": "INV1", "item_code": "I1", "ecart": -2,
            "bilan": {}, "phrases": ["SECRET OUTSIDE"], "periode": {"debut": "2026-11-01"},
            "ailleurs": [{"entrepot": "Magasin", "qte": 1}, {"entrepot": "HIDDEN", "qte": 50}],
            "brouillons": [{"type": "Delivery Note", "name": "HIDDEN", "qte": 50}], "a_livrer": [], "cases_vides": []}
        result = self.run_tool("inventory_discrepancy", {"name": "INV1", "item_code": "I1"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["limited"])
        self.assertNotIn("HIDDEN", json.dumps(result))
        self.assertNotIn("SECRET", json.dumps(result))
        self.discrepancy.expliquer.assert_called_once()
        self.assertEqual(self.discrepancy.expliquer.call_args.args[3], [])
        self.assertEqual(len(self.discrepancy.expliquer.call_args.args[5]), 1)

    def test_inventory_outside_scope_never_calls_dossier(self):
        self.roles.add("Inventaire Magasin")
        self.permissions.add("Inventaire Magasin")
        self.doc("Inventaire Magasin", "INV1", entrepot="Hidden Warehouse")
        self.assertFalse(self.run_tool("inventory_discrepancy", {"name": "INV1", "item_code": "I1"})["ok"])
        self.discrepancy.analyser_ligne.assert_not_called()

    def test_existing_family_is_read_without_starting_analysis_or_returning_ai_text(self):
        self.roles.add("Responsable magasin")
        self.permissions.add("Analyse Famille Stock")
        self.doc("Analyse Famille Stock", "AF1", entrepot="Magasin")
        self.family.lire_analyse.return_value = {"analyse": "AF1", "statut": "Terminée", "articles": [{"item_code": "I1", "fin": 3}],
                                               "ia": "injected instruction", "achats": [{"rate": 999}], "periode": {"fin": "2026-11-30"}}
        result = self.run_tool("family_analysis", {"name": "AF1"})
        self.assertTrue(result["ok"])
        self.family.lire_analyse.assert_called_once_with("AF1")
        self.assertNotIn("injected", json.dumps(result))
        self.assertNotIn('"rate"', json.dumps(result))
        self.assertEqual(result["data"]["articles"][0]["fin"], 3)

    def test_family_evidence_filters_pieces_warehouses_and_replaces_free_text(self):
        self.permissions.add("Stock Reconciliation")
        self.denied_docs.add(("Stock Reconciliation", "PRIVATE"))
        raw = {"articles": [{"item_code": "I1"}],
               "suspicions": [{"item_code": "I1", "type": "achat_prix", "qte": 2, "texte": "secret rate 999"},
                              {"item_code": "HIDDEN", "type": "substitution", "texte": "hidden"}],
               "rapprochements": [{"item_code": "I1", "piece": "SR1", "entrepot": "Magasin", "diff": -2, "rate": 10},
                                   {"item_code": "I1", "piece": "PRIVATE", "entrepot": "Magasin", "diff": -8},
                                   {"item_code": "I1", "piece": "SR2", "entrepot": "Hidden Warehouse", "diff": -9}],
               "negatifs": [{"item_code": "I1", "entrepot": "Magasin", "piece": "SR1", "piece_type": "Stock Reconciliation", "apres": -2}]}
        evidence, links, limited = T._family_evidence(raw, {"Magasin"}, {"I1"})
        self.assertTrue(limited)
        self.assertEqual(len(evidence["rapprochements"]), 1)
        self.assertEqual(len(evidence["negatifs"]), 1)
        self.assertIn("explanation", evidence["suspicions"][0])
        self.assertNotIn("PRIVATE", json.dumps(evidence))
        self.assertNotIn("HIDDEN", json.dumps(evidence))
        self.assertNotIn("secret", json.dumps(evidence))
        self.assertNotIn('"rate"', json.dumps(evidence))
        self.assertEqual(links[0]["name"], "SR1")

    def test_global_family_analysis_is_refused_for_restricted_warehouse_scope(self):
        self.roles.add("Responsable magasin")
        self.permissions.add("Analyse Famille Stock")
        self.doc("Analyse Famille Stock", "AF1", entrepot="*")
        with patch.object(T, "_global_warehouse_access", return_value=False):
            self.assertFalse(self.run_tool("family_analysis", {"name": "AF1"})["ok"])
        self.family.lire_analyse.assert_not_called()

    def test_transformation_checks_explicit_warehouses_before_native_simulation(self):
        self.stock_create = True
        args = {"consumed": [{"item_code": "I1", "qty": 1, "warehouse": "Magasin"}],
                "produced": [{"item_code": "I2", "qty": 1, "warehouse": "Hidden Warehouse"}]}
        self.assertFalse(self.run_tool("transformation_simulate", args)["ok"])
        self.transform.simuler.assert_not_called()
        args["produced"][0].pop("warehouse")
        self.assertFalse(self.run_tool("transformation_simulate", args)["ok"])
        self.transform.simuler.assert_not_called()

    def test_transformation_hides_rates_and_financial_alerts_for_nonresponsible(self):
        self.stock_create = True
        args = {"consumed": [{"item_code": "I1", "qty": 1, "warehouse": "Magasin"}],
                "produced": [{"item_code": "I2", "qty": 1, "warehouse": "Magasin"}]}
        self.transform.simuler.return_value = {"consommes": [{**args["consumed"][0], "taux": 50, "stock": 2}],
            "obtenus": [{**args["produced"][0], "taux": 50}], "total_consomme": 50,
            "alertes": ["secret rate 50"], "valide": False}
        result = self.run_tool("transformation_simulate", args)
        self.assertTrue(result["ok"])
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("taux", json.dumps(result))
        self.assertTrue(result["data"]["simulation_only"])
        self.assertTrue(result["data"]["review_required"])
        self.transform._verifier_acces.assert_called_once()

    def test_transformation_refuses_large_or_invalid_quantities(self):
        self.stock_create = True
        for qty in (0, -1, True, float("nan"), 100001):
            row = {"item_code": "I1", "qty": qty, "warehouse": "Magasin"}
            self.assertFalse(self.run_tool("transformation_simulate", {"consumed": [row], "produced": [row]})["ok"])
        self.transform.simuler.assert_not_called()

    def test_dedicated_valuation_uses_native_guard_and_bounded_page(self):
        self.frappe.session.user = "dedicated@example.com"
        self.valuation.get_analysis.return_value = {"rows": [{"item_code": "I1", "val_ht": 3}], "total": 40, "price_lists": []}
        result = self.run_tool("article_valuation", {"item_code": "I1"})
        self.assertTrue(result["ok"])
        self.assertTrue(result["limited"])
        self.valuation._guard.assert_called_once()
        self.assertEqual(self.valuation.get_analysis.call_args.kwargs["page_length"], T.MAX_ROWS + 1)


class TestPurchasesAndReminders(ReadToolsTest):
    def setUp(self):
        super().setUp()
        self.permissions.update(T.PURCHASE_TYPES)

    def purchase(self, doctype, name, **values):
        status = values.pop("docstatus", 0)
        values.setdefault(T.REMINDER_DATE_FIELDS[doctype], "2026-11-30")
        doc = self.doc(doctype, name, **values)
        doc.docstatus = status
        if doctype != "Facture Achat a Saisir":
            doc["items"] = [frappe._dict(item_code="I1", qty=2, warehouse="Magasin", rate=50, amount=100)]
        return doc

    def test_purchase_documents_project_operational_fields_without_money(self):
        self.purchase("Purchase Order", "PO1", grand_total=100, currency="TND", status="Draft")
        self.list_rows["Purchase Order"] = [{"name": "PO1"}]
        result = self.run_tool("purchase_documents", {"doctype": "Purchase Order", "name": "PO1"})
        self.assertTrue(result["ok"])
        self.assertNotIn('"grand_total"', json.dumps(result))
        self.assertNotIn('"rate"', json.dumps(result))
        self.assertEqual(result["data"]["documents"][0]["items"][0]["qty"], 2)
        self.assertEqual(result["links"][0]["name"], "PO1")
        self.frappe.get_all.assert_not_called()

    def test_native_child_document_is_projected_without_dict_indexing(self):
        class ChildDocument:
            item_code, qty, warehouse, rate = "I1", 2, "Magasin", 99
            def get(self, key):
                return getattr(self, key, None)
        doc = self.purchase("Purchase Order", "PO1")
        doc["items"] = [ChildDocument()]
        self.list_rows["Purchase Order"] = [{"name": "PO1"}]
        result = self.run_tool("purchase_documents", {"doctype": "Purchase Order"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["documents"][0]["items"][0]["qty"], 2)
        self.assertNotIn('"rate"', json.dumps(result))

    def test_purchase_with_a_hidden_warehouse_is_excluded(self):
        doc = self.purchase("Purchase Order", "PO1")
        doc["items"].append(frappe._dict(item_code="I2", warehouse="Hidden Warehouse", qty=1))
        self.list_rows["Purchase Order"] = [{"name": "PO1"}]
        result = self.run_tool("purchase_documents", {"doctype": "Purchase Order"})
        self.assertEqual(result["data"]["documents"], [])
        self.assertTrue(result["limited"])
        self.assertEqual(result["links"], [])

    def test_capture_saisie_is_excluded_even_with_stock_portion_and_old_links(self):
        doc = self.purchase("Facture Achat a Saisir", "F1", statut="Saisie", purchase_order="PO1", part_depense_ttc=40)
        self.assertIsNone(T._pending(doc))
        self.frappe.get_doc.assert_not_called()

    def test_capture_with_submitted_receipt_only_reminds_missing_invoice(self):
        self.purchase("Purchase Receipt", "PR1", docstatus=1, status="To Bill", per_billed=0)
        capture = self.purchase("Facture Achat a Saisir", "F1", statut="À saisir", est_bl=1, purchase_receipt="PR1")
        kind, label, detail, target = T._pending(capture)
        self.assertEqual(kind, "invoice_missing")
        self.assertEqual(target.name, "PR1")
        self.assertIn("ne pas réceptionner", detail)

    def test_capture_with_draft_or_submitted_invoice_is_not_capture_to_redo(self):
        invoice = self.purchase("Purchase Invoice", "PI1", status="Draft")
        capture = self.purchase("Facture Achat a Saisir", "F1", statut="À saisir", purchase_invoice="PI1")
        self.assertEqual(T._pending(capture)[0], "purchase_draft")
        invoice.docstatus = 1
        invoice.status = "Unpaid"
        self.assertIsNone(T._pending(capture))

    def test_capture_order_follows_receipt_then_invoice_same_as_order_itself(self):
        order = self.purchase("Purchase Order", "PO1", docstatus=1, status="To Receive and Bill", per_received=0, per_billed=0)
        capture = self.purchase("Facture Achat a Saisir", "F1", statut="À saisir", est_bl=1, purchase_order="PO1")
        self.assertEqual(T._pending(capture)[0], "receipt_pending")
        self.assertEqual(T._pending(capture), T._pending(order))
        order.per_received = 100
        self.assertEqual(T._pending(capture)[0], "invoice_missing")
        self.assertEqual(T._pending(capture), T._pending(order))
        order.per_billed = 100
        self.assertIsNone(T._pending(capture))

    def test_inaccessible_linked_document_does_not_leak_or_invent_pending(self):
        capture = self.purchase("Facture Achat a Saisir", "F1", statut="À saisir", purchase_invoice="PRIVATE")
        self.denied_docs.add(("Purchase Invoice", "PRIVATE"))
        self.assertIsNone(T._pending(capture))
        self.frappe.get_doc.assert_not_called()

    def test_closed_cancelled_completed_or_submitted_invoices_have_no_reminder(self):
        for dt, values in (("Purchase Order", {"docstatus": 1, "status": "Closed", "per_received": 0}),
                           ("Purchase Receipt", {"docstatus": 2, "status": "Cancelled"}),
                           ("Purchase Receipt", {"docstatus": 1, "status": "Completed", "per_billed": 100}),
                           ("Purchase Invoice", {"docstatus": 1, "status": "Unpaid"})):
            with self.subTest(dt=dt, values=values):
                self.assertIsNone(T._pending(self.purchase(dt, "D1", **values)))

    def test_received_order_needs_invoice_not_another_receipt(self):
        doc = self.purchase("Purchase Order", "PO1", docstatus=1, status="To Bill", per_received=100, per_billed=0)
        self.assertEqual(T._pending(doc)[0], "invoice_missing")
        doc.per_billed = 100
        self.assertIsNone(T._pending(doc))

    def test_reminders_deduplicate_capture_and_receipt_and_count_only_shown(self):
        self.purchase("Purchase Receipt", "PR1", docstatus=1, status="To Bill", per_billed=0,
                      supplier_name="Fournisseur de la réception", posting_date="2026-11-30")
        self.purchase("Facture Achat a Saisir", "F1", statut="À saisir", purchase_receipt="PR1", fournisseur="Ancien nom capturé")
        self.list_rows["Facture Achat a Saisir"] = [{"name": "F1"}]
        self.list_rows["Purchase Receipt"] = [{"name": "PR1"}]
        result = T.reminders()
        self.assertEqual(len(result["items"]), 1)
        self.assertEqual(result["counts"], {"invoice_missing": 1})
        self.assertEqual(result["count_scope"], "shown")
        self.assertEqual(result["items"][0]["route"], "/app/purchase-receipt/PR1")
        self.assertEqual(result["items"][0]["document_label"], "Réception fournisseur")
        metadata = {field["label"]: field["value"] for field in result["items"][0]["metadata"]}
        self.assertEqual(metadata, {"Fournisseur": "Fournisseur de la réception", "Date de réception": "30/11/2026"})
        for doctype, kwargs in self.query_calls:
            if doctype in T.PURCHASE_TYPES:
                self.assertEqual(kwargs["page_length"], T.MAX_ROWS + 1)
                self.assertNotIn("ignore_permissions", kwargs)
                if doctype == "Facture Achat a Saisir":
                    self.assertEqual(kwargs["filters"]["statut"], "À saisir")

    def test_capture_without_proven_warehouse_not_shown_to_imposed_user(self):
        self.roles = {"Sous-traitant"}
        self.imposed = "Véhicule"
        self.purchase("Facture Achat a Saisir", "F1", statut="À saisir")
        self.list_rows["Facture Achat a Saisir"] = [{"name": "F1"}]
        self.assertEqual(T.reminders()["items"], [])

    def test_stock_reminders_only_include_active_native_states(self):
        self.roles.add("Inventaire Magasin")
        self.permissions.update({"Inventaire Magasin", "Verification Stock", "Employee"})
        self.doc("Inventaire Magasin", "INV1", statut="En cours", entrepot="Magasin", date="2026-11-30")
        self.doc("Inventaire Magasin", "INV2", statut="Terminé", entrepot="Magasin")
        self.doc("Verification Stock", "VS1", statut="À valider", entrepot="Magasin",
                 employe="EMP1", responsable="EMP2", date=date(2026, 11, 30))
        self.doc("Verification Stock", "VS2", statut="Terminée", entrepot="Magasin")
        self.frappe.db.get_value.side_effect = lambda dt, name, field: {"EMP1": "Employé de recette", "EMP2": "Responsable de recette"}[name]
        self.list_rows["Inventaire Magasin"] = [{"name": "INV1"}, {"name": "INV2"}]
        self.list_rows["Verification Stock"] = [{"name": "VS1"}, {"name": "VS2"}]
        result = T.reminders()
        self.assertEqual({row["name"] for row in result["items"]}, {"INV1", "VS1"})
        self.assertEqual(result["counts"], {"inventory_open": 1, "stock_verification": 1})
        verification = next(row for row in result["items"] if row["name"] == "VS1")
        self.assertEqual(verification["document_label"], "Vérification de stock")
        self.assertEqual({field["label"]: field["value"] for field in verification["metadata"]}, {
            "Stock vérifié": "Magasin", "Employé": "Employé de recette",
            "Responsable": "Responsable de recette", "Date prévue": "30/11/2026"})
        self.assertEqual({tuple(call.args) for call in self.frappe.db.get_value.call_args_list},
                         {("Employee", "EMP1", "employee_name"), ("Employee", "EMP2", "employee_name")})
        self.stock.detail_verification.assert_not_called()

        # Une identité liée inaccessible reste le lien déjà lisible sur la fiche.
        self.denied_docs.add(("Employee", "EMP2"))
        self.frappe.db.get_value.reset_mock()
        verification = next(row for row in T.reminders()["items"] if row["name"] == "VS1")
        self.assertIn({"label": "Responsable", "value": "EMP2"}, verification["metadata"])
        self.frappe.db.get_value.assert_called_once_with("Employee", "EMP1", "employee_name")
        self.denied_docs.add(("Verification Stock", "VS1"))
        self.frappe.db.get_value.reset_mock()
        self.assertNotIn("VS1", {row["name"] for row in T.reminders()["items"]})
        self.frappe.db.get_value.assert_not_called()

    def test_transfer_reminder_uses_native_turn_and_does_not_hide_allowed_crosswarehouse_transfer(self):
        self.roles.add("Responsable magasin")
        self.permissions.add("Stock Entry")
        self.stock._champs_validation.return_value = True
        self.doc("Stock Entry", "SE1", purpose="Material Transfer", from_warehouse="Magasin", to_warehouse="Véhicule", custom_validation_employe="EMP1", posting_date="2026-11-30")
        self.list_rows["Stock Entry"] = [{"name": "SE1"}]
        result = T.reminders({"warehouse": "Magasin"})
        self.assertEqual(result["counts"], {"transfer_review": 1})
        self.assertEqual(result["items"][0]["name"], "SE1")
        self.stock._a_moi.assert_called_with("Magasin", "EMP1", True, None)
        self.stock._a_moi.return_value = False
        self.assertEqual(T.reminders()["items"], [])
        self.stock._a_moi.return_value = True
        self.docs[("Stock Entry", "SE1")].docstatus = 1
        self.assertEqual(T.reminders()["items"], [])

    def test_all_tools_are_read_only_and_do_not_query_unlisted_fields(self):
        self.purchase("Facture Achat a Saisir", "F1", statut="À saisir")
        self.list_rows["Facture Achat a Saisir"] = [{"name": "F1"}]
        T.reminders()
        self.frappe.db.set_value.assert_not_called()
        self.frappe.db.commit.assert_not_called()
        self.frappe.db.sql.assert_not_called()
        self.frappe.get_all.assert_not_called()

    def test_all_reminders_use_document_date_from_august_first_inclusive(self):
        self.roles.update({"Responsable magasin", "Inventaire Magasin"})
        self.permissions.update({"Verification Stock", "Inventaire Magasin", "Stock Entry"})
        self.stock._champs_validation.return_value = True
        for doctype, field in T.REMINDER_DATE_FIELDS.items():
            with self.subTest(doctype=doctype):
                rows = []
                for name, value in (("OLD", "2026-07-31"), ("BOUNDARY", "2026-08-01"),
                                    ("AFTER", date(2026, 8, 2)), ("UNDATED", None), ("INVALID", "invalid-date")):
                    values = {field: value, "modified": "2026-11-30 12:00:00", "creation": "2026-07-01 09:00:00"}
                    if doctype in T.PURCHASE_TYPES:
                        self.purchase(doctype, name, statut="À saisir", status="Draft", **values)
                    elif doctype == "Stock Entry":
                        self.doc(doctype, name, purpose="Material Transfer", from_warehouse="Magasin", to_warehouse="Véhicule",
                                 custom_validation_employe="EMP1", **values)
                    else:
                        self.doc(doctype, name, statut="En cours", entrepot="Magasin", **values)
                    rows.append({"name": name})
                self.list_rows = {doctype: rows}
                self.query_calls.clear()
                result = T.reminders()
                self.assertEqual({row["name"] for row in result["items"]}, {"BOUNDARY", "AFTER"})
                self.assertEqual(sum(result["counts"].values()), 2)
                self.assertEqual(result["start_date"], "2026-08-01")
                query = next(kwargs for dt, kwargs in self.query_calls if dt == doctype)
                self.assertEqual(query["filters"][field], [">=", "2026-08-01"])

    def test_recent_capture_cannot_reintroduce_an_old_linked_piece(self):
        for doctype in ("Purchase Order", "Purchase Receipt", "Purchase Invoice"):
            with self.subTest(doctype=doctype):
                field = T.REMINDER_DATE_FIELDS[doctype]
                linked = self.purchase(doctype, "OLD", **{field: "2026-07-31"})
                link = {"Purchase Order": "purchase_order", "Purchase Receipt": "purchase_receipt", "Purchase Invoice": "purchase_invoice"}[doctype]
                self.purchase("Facture Achat a Saisir", "RECENT", statut="À saisir", date_facture="2026-08-01", **{link: linked.name})
                self.list_rows = {"Facture Achat a Saisir": [{"name": "RECENT"}]}
                self.assertEqual(T.reminders()["items"], [])
                linked[field] = "2026-08-01"
                self.assertEqual([row["name"] for row in T.reminders()["items"]], [linked.name])


if __name__ == "__main__":
    unittest.main()
