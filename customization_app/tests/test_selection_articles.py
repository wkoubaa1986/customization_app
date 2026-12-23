"""Tri et retrait de la copie, sans base ni site Frappe."""
from contextlib import nullcontext
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app.sessions_articles import plan, publication, references, runner, selection, service
from customization_app.tests.test_sessions_articles import snapshot


class TestSelection(unittest.TestCase):
    def setUp(self):
        self.base = snapshot()
        self.base["documents"]["Item"]["A"]["barcodes"] = [
            {"name": "a", "barcode": "111"}, {"name": "b", "barcode": "222"}]
        dev = deepcopy(self.base)
        dev["documents"]["Item"]["A"].update(description="Nouveau texte", brand="Autre", barcodes=[
            {"name": "a", "barcode": "333"}, {"name": "c", "barcode": "444"}])
        self.changes = plan.build(self.base, dev)
        self.lines = selection.lines(self.changes)
        self.ref = lambda *_: ()

    def test_selection_champ_et_ligne_independants(self):
        kept = [l["id"] for l in self.lines if l.get("row") == "a" or l.get("field") == "brand"]
        with patch("customization_app.sessions_articles.references.outgoing", self.ref):
            projected = selection.project({"plan": self.changes, "files": []}, kept)
            review = dict(projected, kept=kept)
            self.assertTrue(selection.approved_content({"plan": self.changes}, review))
        fields = projected["plan"]["operations"][0]["changes"]
        self.assertEqual(list(fields), ["barcodes", "brand"])
        self.assertEqual(fields["barcodes"]["after"], [{"name": "a", "barcode": "333"}, {"name": "b", "barcode": "222"}])
        self.assertEqual(len(projected["excluded"]), 3)
        self.assertNotEqual(plan.review_hash(review), plan.review_hash({"plan": self.changes, "files": []}))
        self.assertEqual(plan.review_hash(review), plan.digest({"plan": projected["plan"], "files": []}))

    def test_conservation_ordre_ajout_retrait(self):
        def rows(names):
            return [{"name": n} for n in names]
        change = {"before": rows("abc"), "after": rows("dcae")}
        p = {"renames": [], "operations": [{"action": "update", "doctype": "Item", "name": "A", "changes": {"table": change}}]}
        lines = selection.lines(p)
        # Rejeter la suppression de b, l'ajout de e et le déplacement, retenir d.
        chosen, _ = selection.select(p, [l["id"] for l in lines if l.get("row") == "d"], self.ref)
        result = chosen["operations"][0]["changes"]["table"]["after"]
        self.assertEqual([r["name"] for r in result], ["a", "b", "d", "c"])
        chosen, _ = selection.select(p, [l["id"] for l in lines if l["kind"] == "order"], self.ref)
        self.assertEqual({r["name"] for r in chosen["operations"][0]["changes"]["table"]["after"]}, set("abc"))
        self.assertEqual(selection.select(p, [l["id"] for l in lines], self.ref), (p, []))

    def test_identifiant_perime_ou_duplique_refuse(self):
        for bad in ([self.lines[0]["id"]] * 2, ["ancien"], None, "tout"):
            with self.assertRaises(ValueError):
                selection.select(self.changes, bad, self.ref)
        self.assertFalse(selection.select(self.changes, [], self.ref)[0]["operations"])

    def test_dependances_creation_et_renommage(self):
        dev = deepcopy(self.base)
        for dt, name, values in (
                ("Item", "N", {"name": "N"}),
                ("Item Price", "T", {"item_code": "N"}),
                ("Product Bundle", "B", {"items": [{"item_code": "N"}]}),
                ("File", "F", {"attached_to_name": "N", "file_url": "/files/f"})):
            dev["documents"].setdefault(dt, {})[name] = values
        changes = plan.build(self.base, dev)
        def refs(dt, values):
            if dt in {"Item Price", "Product Bundle", "File"}:
                yield "Item", "N"
        for line in selection.lines(changes):
            if line["doctype"] != "Item":
                with self.assertRaisesRegex(ValueError, "dépend de Item N"):
                    selection.select(changes, [line["id"]], refs)
        changes = plan.build(self.base, plan.renamed_snapshot(self.base, [{"old": "A", "new": "Z"}]), [{"old": "A", "new": "Z"}])
        changes["operations"].append({"action": "update", "doctype": "Item", "name": "Z", "changes": {"brand": {"before": "", "after": "X"}}})
        with self.assertRaisesRegex(ValueError, "dépend"):
            selection.select(changes, [selection.lines(changes)[1]["id"]], self.ref)

    def test_liens_natifs_de_tarif_ensemble_et_fichier(self):
        def df(name, kind, options):
            return frappe._dict(fieldname=name, fieldtype=kind, options=options)
        meta = {"Product Bundle": [df("items", "Table", "Product Bundle Item")],
                "Product Bundle Item": [df("item_code", "Link", "Item")], "Item Price": [df("item_code", "Link", "Item")],
                "File": []}
        with patch.object(frappe, "get_meta", side_effect=lambda dt: frappe._dict(fields=meta[dt])):
            for dt, values in (("Item Price", {"item_code": "N"}), ("Product Bundle", {"items": [{"item_code": "N"}]}),
                               ("File", {"attached_to_doctype": "Item", "attached_to_name": "N"})):
                self.assertEqual(list(references.outgoing(dt, values)), [("Item", "N")])

    def test_piece_jointe_et_fichiers_ecartes(self):
        dev = deepcopy(self.base)
        dev["documents"]["Item"]["A"]["image"] = "/files/test"
        dev["documents"]["File"] = {"f": {"file_url": "/files/test", "attached_to_name": "A"}}
        result = {"plan": plan.build(self.base, dev), "files": [{"url": "/files/test", "sha256": "abc"}]}
        image, attachment = selection.lines(result["plan"])
        with patch("customization_app.sessions_articles.references.outgoing", self.ref):
            with self.assertRaisesRegex(ValueError, "pièce jointe"):
                selection.project(result, [image["id"]])
            self.assertEqual(selection.project(result, [])["files"], [])
            self.assertEqual(selection.project(result, [attachment["id"]])["files"], result["files"])

    def test_publication_du_seul_champ_choisi_et_trace_dans_le_recu(self):
        field = next(l for l in self.lines if l.get("field") == "brand")
        with patch("customization_app.sessions_articles.references.outgoing", self.ref):
            review = selection.with_choices(dict(plan=self.changes, files=[], source="DEV"), [field["id"]])
        actual = deepcopy(self.base)
        item = actual["documents"]["Item"]["A"]
        doc = SimpleNamespace(doctype="Item", meta=SimpleNamespace(fields=[]), flags=frappe._dict(),
                              save=Mock(), add_comment=Mock())
        receipt = Mock()
        db = Mock()
        db.get_value.return_value = None
        db.sql.return_value = [[1]]
        stored = []
        def get_doc(arg, *args, **kwargs):
            if isinstance(arg, dict):
                stored.append(json.loads(arg["result_json"]))
                return receipt
            return doc
        with patch.object(frappe, "db", db), patch.object(frappe, "local", SimpleNamespace(site="DEV")), \
             patch.object(frappe, "session", frappe._dict(user="Responsable")), patch.object(frappe, "get_doc", get_doc), \
             patch.object(publication, "_target_enabled"), patch.object(publication, "_validator"), \
             patch.object(publication, "_live", side_effect=lambda *a: deepcopy(actual)), patch.object(publication, "_copy_files"), \
             patch.object(publication, "_set_values", lambda doc, values: item.update(values)), \
             patch.object(publication.catalogue, "document", lambda doc: item), patch.object(publication, "internal", nullcontext), \
             patch.object(publication, "_file_hashes", return_value={}):
            result = publication.publish(dict(session="test", review=review, review_hash=plan.review_hash(review),
                                              approved_by="Responsable"))
        self.assertEqual(item, dict(self.base["documents"]["Item"]["A"], brand="Autre"))
        self.assertTrue(doc.flags.ignore_permissions)
        self.assertTrue(doc.flags.dont_update_variants)
        self.assertIn("validée par Responsable", doc.add_comment.call_args.kwargs["text"])
        self.assertEqual(result["ecartes"], [line for line in self.lines if line != field])
        self.assertNotIn("audit", result)
        self.assertEqual(stored[0]["audit"]["before"], self.base)
        self.assertEqual(stored[0]["audit"]["after"], actual)
        db.commit.assert_called_once()

    def test_chat_retire_une_ligne_sans_geler_les_autres(self):
        target = next(l for l in self.lines if l.get("row") == "a")
        kept = [l["id"] for l in self.lines if l != target]
        remaining, _ = selection.select(self.changes, kept, self.ref)
        doc = Mock()
        with patch.object(runner.sandbox, "ensure_open") as check, patch.object(runner, "changes_in_copy", side_effect=[self.changes, remaining]), \
             patch.object(frappe, "get_doc", return_value=doc), patch("customization_app.sessions_articles.references.outgoing", self.ref), \
             patch("customization_app.sessions_articles.publication._set_values") as setter:
            self.assertEqual(runner.withdraw(target["id"]), {"retire": target["id"]})
        check.assert_called_once()
        setter.assert_called_once_with(doc, {"barcodes": [{"name": "a", "barcode": "111"}, {"name": "c", "barcode": "444"}]})
        doc.check_permission.assert_called_once_with("write")
        doc.save.assert_called_once()

    def test_retrait_refuse_apres_gel_ou_si_inconnu(self):
        with patch.object(frappe, "local", SimpleNamespace(flags=SimpleNamespace(in_test=False))), \
             patch.object(service, "load", return_value=SimpleNamespace(etat="En revue")), \
             patch.object(frappe, "throw", side_effect=ValueError), patch.object(service, "call_worker") as rpc:
            with self.assertRaises(ValueError):
                service.retirer_changement_session("AS-test", self.lines[0]["id"])
            rpc.assert_not_called()
        with patch.object(runner.sandbox, "ensure_open"), patch.object(runner, "changes_in_copy", return_value=self.changes), \
             patch.object(frappe, "get_doc") as get:
            with self.assertRaisesRegex(ValueError, "périmé"):
                runner.withdraw("ancien")
            get.assert_not_called()
