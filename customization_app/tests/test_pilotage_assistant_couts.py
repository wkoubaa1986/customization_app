"""Coûts natifs et corrélation serveur : aucune API, connexion DB ni écriture métier."""
from datetime import datetime
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from customization_app import pilotage_assistant as A
from customization_app import pilotage_assistant_couts as C
from customization_app.tests import test_pilotage_assistant as fixtures


class TestRecordedCosts(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.db.sql.return_value = [{"estimated_usd": "0.1234", "provisional_usd": "0.02",
                                     "request_count": 5, "provisional_count": 2}]
        self.db.get_value.return_value = {"fonctionnalite": C.FEATURE, "utilisateur": "reader@example.com",
                                         "cout_estime": "0.0008", "usage_inconnu": 0, "statut": "OK"}
        self.frappe = SimpleNamespace(db=self.db, session=SimpleNamespace(user="reader@example.com"),
                                     get_roles=Mock(return_value=["Stock User"]),
                                     has_permission=Mock(return_value=False))
        self.enterContext(patch.object(C, "frappe", self.frappe))
        self.now = self.enterContext(patch.object(C, "now_datetime", return_value=datetime(2026, 11, 30, 9, 43)))
        self.settings = {"monthly_budget_usd": 5}

    def test_user_summary_is_feature_and_user_scoped_and_keeps_reserves_separate(self):
        usage = C.get_usage(self.settings)
        sql, values = self.db.sql.call_args.args
        self.assertIn("fonctionnalite = %s", sql)
        self.assertIn("utilisateur = %s", sql)
        self.assertEqual(values, [C.FEATURE, datetime(2026, 11, 1), datetime(2026, 12, 1), "reader@example.com"])
        self.assertEqual(usage["month"], {"period": "2026-11", "scope": "user", "estimated_usd": 0.1234,
            "provisional_usd": 0.02, "accounted_usd": 0.1434, "request_count": 5,
            "provisional_count": 2, "budget_usd": None})
        self.assertIsNone(usage["request"])
        self.assertFalse(usage["unavailable"])
        self.assertEqual(usage["currency"], "USD")
        self.db.get_value.assert_not_called()
        self.db.set_value.assert_not_called()

    def test_manager_summary_includes_feature_budget_and_rolls_over_december(self):
        self.frappe.get_roles.return_value = ["System Manager"]
        self.now.return_value = datetime(2026, 12, 31, 23, 59, 59)
        usage = C.get_usage(self.settings)
        sql, values = self.db.sql.call_args.args
        self.assertNotIn("utilisateur = %s", sql)
        self.assertEqual(values, [C.FEATURE, datetime(2026, 12, 1), datetime(2027, 1, 1)])
        self.assertEqual(usage["month"]["scope"], "assistant")
        self.assertEqual(usage["month"]["budget_usd"], 5)
        self.assertEqual(usage["month"]["period"], "2026-12")

    def test_request_uses_exact_server_journal_and_native_precision(self):
        usage = C.get_usage(self.settings, {"journal": "JOURNAL-EXACT"})
        self.assertEqual(self.db.get_value.call_args.args[:2], ("Journal IA", "JOURNAL-EXACT"))
        self.assertEqual(usage["request"], {"estimated_usd": 0.0008, "provisional_usd": 0,
            "accounted_usd": 0.0008, "usage_unknown": False, "status": "recorded", "journal_url": None})
        self.assertNotIn("tokens", json.dumps(usage))
        self.assertNotIn("utilisateur", json.dumps(usage))
        self.assertNotIn("JOURNAL-EXACT", json.dumps(usage))

    def test_request_unknown_usage_is_provisional_even_when_provider_returned_ok(self):
        self.db.get_value.return_value.update(cout_estime="0.01", usage_inconnu=1, statut="OK")
        request = C.get_usage(self.settings, {"journal": "JOURNAL-EXACT"})["request"]
        self.assertIsNone(request["estimated_usd"])
        self.assertEqual(request["provisional_usd"], 0.01)
        self.assertEqual(request["accounted_usd"], 0.01)
        self.assertTrue(request["usage_unknown"])
        self.assertEqual(request["status"], "provisional")

    def test_billable_error_remains_a_known_estimate(self):
        self.db.get_value.return_value["statut"] = "Erreur"
        request = C.get_usage(self.settings, {"journal": "JOURNAL-EXACT"})["request"]
        self.assertEqual(request["estimated_usd"], 0.0008)
        self.assertFalse(request["usage_unknown"])

    def test_trace_cannot_select_other_users_or_features(self):
        for field, value in (("utilisateur", "someone-else@example.com"), ("fonctionnalite", "Autre IA")):
            with self.subTest(field=field), patch.dict(self.db.get_value.return_value, {field: value}):
                self.assertIsNone(C.get_usage(self.settings, {"journal": "JOURNAL-EXACT"})["request"])

    def test_missing_or_invalid_trace_never_falls_back_to_latest_journal(self):
        for trace in (None, {}, {"journal": None}, {"journal": ["a"]}, {"journal": "x" * 141}):
            with self.subTest(trace=trace):
                self.assertIsNone(C.get_usage(self.settings, trace)["request"])
        self.db.get_value.assert_not_called()

    def test_links_respect_document_and_doctype_permissions(self):
        self.frappe.get_roles.return_value = ["System Manager"]
        self.frappe.has_permission.side_effect = lambda doctype, ptype, **kwargs: not kwargs.get("doc")
        usage = C.get_usage(self.settings, {"journal": "JOURNAL-EXACT"})
        self.assertIsNone(usage["request"]["journal_url"])
        self.assertEqual(usage["links"]["settings_url"], "/app/assistant-pilotage-reglages")
        self.assertEqual(parse_qs(urlsplit(usage["links"]["journal_url"]).query), {"fonctionnalite": [C.FEATURE]})
        self.frappe.has_permission.side_effect = None
        self.frappe.has_permission.return_value = False
        self.assertEqual(C.get_usage(self.settings)["links"], {"journal_url": None, "settings_url": None})

    def test_user_journal_link_is_filtered_and_document_name_is_encoded(self):
        self.frappe.has_permission.return_value = True
        usage = C.get_usage(self.settings, {"journal": "journal #?/name"})
        self.assertEqual(usage["request"]["journal_url"], "/app/journal-ia/journal%20%23%3F%2Fname")
        self.assertIsNone(usage["links"]["settings_url"])
        self.assertEqual(parse_qs(urlsplit(usage["links"]["journal_url"]).query),
                         {"fonctionnalite": [C.FEATURE], "utilisateur": ["reader@example.com"]})

    def test_invalid_recorded_money_is_not_reported_as_zero(self):
        for value in ("NaN", "Infinity", "-0.1"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                C._money(value)

    def test_query_failure_stays_unavailable_in_endpoint_wrapper(self):
        self.db.sql.side_effect = RuntimeError("private-database-details")
        result = A._usage(self.settings)
        self.assertEqual(result, {"currency": "USD", "request": None, "month": None, "unavailable": True,
                                  "links": {"journal_url": None, "settings_url": None}})
        self.assertNotIn("private", json.dumps(result))


class TestCostEndpointCorrelation(fixtures.AssistantTest):
    def setUp(self):
        super().setUp()
        self.usage = {"currency": "USD", "request": {"estimated_usd": 0.0008}, "month": {"estimated_usd": 0.1234}}
        self.reader = self.enterContext(patch.object(A, "_usage", return_value=self.usage))

    def test_status_returns_monthly_usage_after_access_check(self):
        self.endpoint()
        result = A.get_assistant_status()
        self.access.assert_called_once()
        self.reader.assert_called_once_with(self.settings)
        self.assertIs(result["usage"], self.usage)
        self.model.assert_not_called()

    def test_success_ignores_costs_or_journal_forged_in_model_output(self):
        self.endpoint()
        def respond(messages, settings, trace):
            self.assertEqual(trace, {})
            trace["journal"] = "JOURNAL-SERVER"
            return {"answer": "Bonjour", "actions": [], "proposal": None,
                    "usage": {"estimated_usd": 999}, "journal": "FORGED"}
        self.model.side_effect = respond
        result = A.ask("Bonjour", context={"usage": {"estimated_usd": 666}, "journal": "FORGED-CLIENT"})
        trace = self.model.call_args.kwargs["trace"]
        self.reader.assert_called_once_with(self.settings, trace)
        self.assertEqual(trace, {"journal": "JOURNAL-SERVER"})
        self.assertIs(result["usage"], self.usage)
        self.assertNotIn("FORGED", json.dumps(self.model.call_args.args[0]))
        self.lock.release.assert_called_once()

    def test_provider_error_returns_reservation_usage_for_exact_request(self):
        self.endpoint()
        def fail(messages, settings, trace):
            trace["journal"] = "JOURNAL-FAILED"
            raise RuntimeError("secret-provider-details")
        self.model.side_effect = fail
        result = A.ask("Bonjour")
        self.assertTrue(result["retryable"])
        self.assertIs(result["usage"], self.usage)
        self.reader.assert_called_once_with(self.settings, {"journal": "JOURNAL-FAILED"})
        self.assertNotIn("secret", json.dumps(result))
        self.lock.release.assert_called_once()

    def test_invalid_model_output_still_returns_recorded_usage(self):
        self.endpoint()
        self.model.return_value = ["invalid"]
        result = A.ask("Bonjour")
        self.assertIs(result["usage"], self.usage)
        self.assertEqual(result["actions"], [])
        self.reader.assert_called_once_with(self.settings, {})

    def test_access_denial_never_reads_consumption(self):
        self.access.side_effect = self.frappe.PermissionError
        with self.assertRaises(self.frappe.PermissionError):
            A.get_assistant_status()
        with self.assertRaises(self.frappe.PermissionError):
            A.ask("Bonjour")
        self.reader.assert_not_called()

    def test_wrapper_forwards_trace_as_server_metadata_only(self):
        from aquaworld_ia.ia import chat
        messages, trace = [{"role": "user", "content": "Bonjour"}], {}
        with patch.object(chat, "chat_json_borne", return_value={"answer": "Bonjour"}) as bounded:
            A._call_model(messages, self.settings, trace=trace)
        self.assertIs(bounded.call_args.kwargs["trace"], trace)
        self.assertIs(bounded.call_args.args[0], messages)
        self.assertEqual(bounded.call_args.kwargs["fonctionnalite"], C.FEATURE)


if __name__ == "__main__":
    unittest.main()
