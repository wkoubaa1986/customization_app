"""Contexte de l’écran : filtres, articles explicites et limites de sélection.

Données simulées uniquement, sans connexion au site ni appel IA.
Depuis frappe-bench :
  env/bin/python -m unittest customization_app.tests.test_pilotage_assistant_screen
"""
from copy import deepcopy
import unittest
from unittest.mock import patch

import frappe

from customization_app import pilotage_assistant as A
from customization_app import pilotage_import as I
from customization_app.tests import test_pilotage_assistant as existing


class TestScreenRegressions(existing.AssistantTest):
    def native(self):
        native, rows, pairs = existing.TestServerFacts.native(self)
        native["base"]["group_tree"] = [
            {"name": "Équipements", "lft": 1, "rgt": 6, "depth": 0},
            {"name": "Pièces", "lft": 2, "rgt": 3, "depth": 1},
            {"name": "Autres", "lft": 4, "rgt": 5, "depth": 1},
        ]
        for row in rows.values():
            row["status"] = "critique"
        return native, rows, pairs

    def build_facts(self, native, rows, pairs, *, context, question="Explique cet écran"):
        with patch.object(I, "_context", return_value=native), \
             patch.object(I, "_pairs", return_value=pairs), \
             patch.object(I, "_make_row", side_effect=lambda _ctx, pair, _sources: deepcopy(rows[pair[0]])), \
             patch.object(A, "nowdate", return_value="2026-11-29"), \
             patch.object(A, "_can_manage", return_value=False):
            return A._build_context(context, question)

    def test_all_actual_ui_tabs_survive_normalization(self):
        # These identifiers are data-tab values in the page's HTML.
        for tab in ("analysis", "priorities", "stocks", "bundles", "purchases", "imports", "settings"):
            with self.subTest(tab=tab):
                self.assertEqual(A._context_input({"tab": tab})["tab"], tab)

    def test_parent_family_includes_descendants_like_dashboard(self):
        native, rows, pairs = self.native()
        result = self.build_facts(native, rows, pairs, context=A._context_input({
            "tab": "imports", "filters": {"group": "Équipements"},
        }))
        self.assertEqual(result["totals"]["filtered_articles"], 12,
                         "All 12 Pièces articles belong to selected parent Équipements.")

    def test_multiword_search_matches_words_in_any_order_like_dashboard(self):
        native, rows, pairs = self.native()
        rows["COMP-0"]["item_name"] = "Membrane osmose 100"
        native["physical"]["COMP-0"].item_name = "Membrane osmose 100"
        result = self.build_facts(native, rows, pairs, context=A._context_input({
            "tab": "imports", "filters": {"search": "  100   membrane  "},
        }))
        self.assertEqual(result["totals"]["filtered_articles"], 1)
        self.assertEqual([row["item_code"] for row in result["items"]], ["COMP-0"])

    def test_selected_warehouse_is_not_lost_to_stock_context_limit(self):
        native, rows, pairs = self.native()
        target = "Selected warehouse"
        native["base"]["rows"] = [dict(rows["COMP-0"], warehouse=f"Other {i}") for i in range(24)]
        native["base"]["rows"].append(dict(rows["COMP-0"], warehouse=target, qty=9, available_qty=9))
        native["base"]["warehouses"] = [{"name": row["warehouse"]} for row in native["base"]["rows"]]
        context = A._context_input({"tab": "stocks", "item_code": "COMP-0", "filters": {"warehouse": target}})
        result = self.build_facts(native, rows, pairs, context=context)
        selected = [row for row in result["stock_rows"] if row["warehouse"] == target]
        self.assertEqual(len(selected), 1, "The chosen warehouse must survive the bounded context selection.")
        self.assertEqual(selected[0]["qty"], 9)

    def test_stocks_screen_selects_visible_stock_only_article_without_import(self):
        native, rows, _pairs = self.native()
        stock = dict(rows["COMP-0"], item_code="LOCAL-ONLY", item_name="Robinet local")
        native["physical"] = {"LOCAL-ONLY": frappe._dict(item_name=stock["item_name"])}
        native["base"]["rows"] = [stock]
        context = A._context_input({"filters": {"search": "robinet"}})
        for tab in ("stocks", "analysis", "priorities", "settings"):
            with self.subTest(tab=tab):
                context["tab"] = tab
                result = self.build_facts(native, {}, {}, context=context)
                self.assertEqual([row["item_code"] for row in result["stock_rows"]], ["LOCAL-ONLY"],
                                 "Explaining stock screens must include the visible non-imported article.")

    def test_stock_status_filter_is_applied_before_context_limit(self):
        native, rows, pairs = self.native()
        native["base"]["rows"] = [dict(rows["COMP-0"], warehouse=f"Other {i}", status="ok") for i in range(24)]
        native["base"]["rows"].append(dict(rows["COMP-0"], warehouse="Critical", status="critique"))
        context = A._context_input({"tab": "stocks", "filters": {"search": "COMP-0", "status": "critique"}})
        result = self.build_facts(native, rows, pairs, context=context)
        self.assertEqual([(row["warehouse"], row["status"]) for row in result["stock_rows"]], [("Critical", "critique")])

    def test_explicit_stock_only_article_ignores_screen_filters_but_honors_warehouse(self):
        native, rows, _pairs = self.native()
        stock = dict(rows["COMP-0"], item_code="LOCAL-ONLY", item_name="Robinet local", warehouse="Selected", status="ok")
        native["physical"] = {"LOCAL-ONLY": frappe._dict(item_name=stock["item_name"])}
        native["base"]["rows"] = [stock, dict(stock, warehouse="Other")]
        filters = {"search": "membrane", "group": "Autres", "status": "rupture", "warehouse": "Other"}
        for selected, question in ((True, "Explique cet article"), (False, "Explique LOCAL-ONLY")):
            with self.subTest(selected=selected):
                context = A._context_input({"tab": "stocks", "warehouse": "Selected", "filters": filters,
                                            **({"item_code": "LOCAL-ONLY"} if selected else {})})
                result = self.build_facts(native, {}, {}, context=context, question=question)
                self.assertEqual([(r["item_code"], r["warehouse"]) for r in result["stock_rows"]], [("LOCAL-ONLY", "Selected")])
                self.assertEqual(result["totals"]["filtered_stock_rows"], 0)
                self.assertEqual(result["totals"]["filtered_articles"], 0)
                self.assertIn("explicitement", result["selection_note"])
                self.assertIn("Selected", result["selection_note"])

    def test_cited_stock_article_uses_global_warehouse_without_explicit_warehouse(self):
        native, rows, pairs = self.native()
        native["base"]["rows"] = [dict(rows["COMP-0"], warehouse="Selected"), dict(rows["COMP-0"], warehouse="Other")]
        result = self.build_facts(native, rows, pairs, context=A._context_input({
            "tab": "stocks", "filters": {"search": "hidden", "status": "ok", "warehouse": "Selected"},
        }), question="Explique COMP-0")
        self.assertEqual([(r["item_code"], r["warehouse"]) for r in result["stock_rows"]], [("COMP-0", "Selected")])
        self.assertEqual(result["totals"]["filtered_stock_rows"], 0)

    def test_explicit_selection_deduplicates_stock_pairs_and_keeps_24_row_limit(self):
        native, rows, pairs = self.native()
        base_rows = [dict(rows["COMP-0"], warehouse=f"Warehouse {i}") for i in range(30)]
        native["base"]["rows"] = [row for row in base_rows for _ in range(2)]
        result = self.build_facts(native, rows, pairs, context=A._context_input({
            "tab": "stocks", "item_code": "COMP-0", "filters": {"search": "hidden"},
        }), question="Explique COMP-0")
        pairs = [(r["item_code"], r["warehouse"]) for r in result["stock_rows"]]
        self.assertEqual(len(pairs), 24)
        self.assertEqual(len(set(pairs)), 24)
        self.assertEqual(result["totals"]["filtered_stock_rows"], 0)

    def test_keywords_cannot_replace_filtered_stock_with_unrelated_import(self):
        native, rows, pairs = self.native()
        native["physical"]["COMP-0"].item_name = "Membrane osmose 100"
        stock = dict(rows["COMP-0"], item_code="LOCAL-ONLY", item_name="Robinet local")
        native["physical"]["LOCAL-ONLY"] = frappe._dict(item_name=stock["item_name"])
        native["base"]["rows"] = [stock]
        result = self.build_facts(native, rows, pairs, context=A._context_input({
            "tab": "stocks", "filters": {"search": "robinet"},
        }), question="Explique cet écran et la membrane")
        self.assertEqual([row["item_code"] for row in result["stock_rows"]], ["LOCAL-ONLY"])
        self.assertEqual(result["items"], [])

    def test_import_status_uses_consolidated_row_not_individual_stock_status(self):
        native, rows, pairs = self.native()
        rows["COMP-0"]["status"] = "ok"
        native["base"]["rows"] = [dict(rows["COMP-0"], status="critique")]
        result = self.build_facts(native, rows, pairs, context=A._context_input({
            "tab": "imports", "filters": {"status": "ok"},
        }))
        self.assertEqual([row["item_code"] for row in result["items"]], ["COMP-0"])
        self.assertEqual(result["totals"]["filtered_articles"], 1)

    def test_import_totals_keep_all_warehouse_consolidation(self):
        # Guard against fixing stock selection by narrowing the import quantities.
        native, rows, pairs = self.native()
        rows["COMP-0"].update(qty=30, reserved_qty=5, available_qty=25)
        native["base"]["rows"] = [dict(rows["COMP-0"], qty=10, reserved_qty=2, available_qty=8),
                                    dict(rows["COMP-0"], warehouse="Hall", qty=20, reserved_qty=3, available_qty=17)]
        result = self.build_facts(native, rows, pairs, context=A._context_input({
            "tab": "imports", "item_code": "COMP-0", "filters": {"warehouse": "Magasins"},
        }))
        self.assertEqual(result["items"][0]["qty"], 30)
        self.assertEqual(result["items"][0]["available_qty"], 25)


if __name__ == "__main__":
    unittest.main()
