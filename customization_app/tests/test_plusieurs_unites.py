"""Trois articles, deux documents communs, copie et source en mémoire."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import frappe

from customization_app.sessions_articles import (
    conversion_unites as c, plan, publication, runner, selection, service, unites,
)
from customization_app.tests.test_changement_unite import fixture, request
from customization_app.tests.test_unite_meme_session import CopieSimulee, OLD, NEW


class TestPlusieursUnites(CopieSimulee):
    def setUp(self):
        super().setUp()
        rows = self.state["rows"]
        rows[c.UOMS]["u3"] = dict(rows[c.UOMS]["u1"], name="u3", idx=3, uom="Unité")
        rows["Sales Invoice Item"]["i"].update(stock_uom="Unité", uom="Unité")
        rows["Stock Ledger Entry"]["l"]["stock_uom"] = "Unité"
        for code in ("A-C", "B"):
            for dt, records in fixture()["rows"].items():
                for name, row in records.items():
                    key = code if dt == "Item" else code + name
                    row.update(name=key)
                    if dt == c.UOMS:
                        row.update(parent=code, parentfield="uoms")
                    else:
                        row.update(item_code=code)
                    if dt == "Item":
                        row.update(item_name=code, description="Avant", creation=code + "-origine")
                    if dt == "Item Price":
                        row.update(item_name=code, item_description="Avant")
                    rows[dt][key] = row
        rows["Stock Entry Detail"] = {
            k: dict(r, parent="ST", parenttype="Stock Entry", transfer_qty=r["qty"])
            for k, r in rows["Sales Invoice Item"].items() if k.endswith("i")
        }
        self.state["headers"]["Sales Invoice"]["F1"]["total_qty"] = "21"
        self.state["headers"]["Stock Entry"] = {"ST": dict(name="ST", total_incoming_value="50")}
        self.state["precision"].update({"Stock Entry Detail": {"qty": 3}, "Stock Entry": {}})
        self.a, self.b = request(), c.request("B", "Kg", 5, "Autre échelle")
        unites.snapshot.side_effect = self.snapshot
        (runner.directory() / "base.json").write_text(plan.canonical(self.catalogue()))
        self.checkpoint()

    def snapshot(self, article, target):
        state = deepcopy(self.state)
        del state["autre"]
        for dt, records in state["rows"].items():
            key = "parent" if dt == c.UOMS else "item_code"
            state["rows"][dt] = {k: row for k, row in records.items() if row[key] == article}
        return state

    def review_for(self, *requests):
        for req in requests:
            self.assertFalse(unites.prepare_copy(req)["refus"])
        review = dict(runner.review(), source="source", snapshot_at="date")
        self.assertEqual(len(review["plan"]["unites"]), len(requests))
        return review

    def undo(self, args):
        review = publication.inverse_review(args["session"], args["review_hash"], "Responsable")
        return dict(args, review=review, review_hash=plan.review_hash(review),
                    session="AS-" + plan.digest(["annulation", args["session"]])[:24])

    def total(self):
        return self.state["headers"]["Sales Invoice"]["F1"]["total_qty"]

    def business_data(self):
        return plan.clean({k: self.state[k] for k in ("rows", "headers", "autre")})

    def test_deux_ordres_meme_revue_et_totaux_reversibles(self):
        original = self.business_data()
        review = self.review_for(self.a, self.b)
        self.assertEqual(self.total(), "12.5")
        self.rollback()
        self.saved = {}
        self.assertEqual(review, self.review_for(self.b, self.a))
        args = self.publish(review)
        self.assertEqual(self.total(), "12.5")
        self.assertEqual(self.state["headers"]["Sales Invoice"]["F1"]["grand_total"], "200")
        self.assertEqual(self.state["rows"]["Stock Entry Detail"]["A-Ci"]["transfer_qty"], "0.5")
        self.assertEqual(self.state["rows"]["Stock Entry Detail"]["Bi"]["transfer_qty"], "1")
        for dt in ("Stock Entry", "Sales Invoice"):
            message, = [text for table, _, text in self.notes if table == dt]
            self.assertIn("A-C", message)
            self.assertIn("B ·", message)
        publication.publish(self.undo(args))
        self.assertEqual(self.business_data(), original)

    def test_trois_articles_retrait_du_premier_et_du_milieu(self):
        original = deepcopy(self.state)
        for index in (0, 1):
            with self.subTest(index=index):
                self.rollback()
                self.saved = {}
                units = self.review_for(self.b, self.a, self.req)["plan"]["unites"]
                target = (self.b, self.a)[index]
                unit = next(u for u in units if u["article"] == target["article"])
                self.assertEqual(unites.prepare_copy(target), unit)
                runner.withdraw(plan.digest(unit), unites.copy_state())
                self.assertEqual(self.total(), ("16.5", "17")[index])
                self.assertEqual(runner.review()["plan"]["unites"], [u for u in units if u != unit])
                for other in units:
                    if other != unit:
                        runner.withdraw(plan.digest(other), unites.copy_state())
                self.assertEqual(self.state, original)
                self.assertFalse(unites.copy_state())

    def test_ancienne_copie_avec_renommage_et_ajout_de_deux_articles(self):
        original = self.business_data()
        first = unites.prepare_copy(self.a)
        self.saved, = self.saved["unites"]  # result_json historique
        legacy = dict(plan=dict(unite=first, renames=[], operations=[]), files=[])
        self.assertTrue(selection.approved_content(runner.review(), legacy))
        self.assertEqual(unites.prepare_copy(self.a), first)
        self.assertNotIn("unites", self.saved)
        self.rename("Item", OLD, NEW)
        self.save("Item", NEW, {"description": "Autre description"})
        self.save("Item Price", "p", {"price_list_rate": 265})
        self.save("Item", "Autre", {"description": "Indépendant"})
        review = self.review_for(dict(self.req, article=NEW), self.b, self.a)
        self.assertEqual(review["plan"]["unites"][1]["historique_equivalent"], {"Unité": 3})
        self.assertEqual(self.total(), "12.5")
        with self.assertRaisesRegex(ValueError, "renommage"):
            selection.with_choices(review, [])
        args = self.publish(review)
        self.assertEqual(self.state["rows"]["Item Price"]["p"]["price_list_rate"], "265")
        self.assertEqual(self.state["rows"]["Stock Ledger Entry"]["l"]["stock_uom"], "Sac-25 Kg")
        self.assertEqual(self.state["rows"]["Item"][NEW]["description"], "Autre description")
        inverse = self.undo(args)
        self.assertEqual(len(inverse["review"]["plan"]["unites"]), 3)
        publication.publish(inverse)
        self.assertEqual(self.business_data(), original)

    def test_ancien_plan_et_ancien_recu_restent_annulables(self):
        original = self.business_data()
        review = self.review_for(self.a)
        review["plan"]["unite"], = review["plan"].pop("unites")
        args = self.publish(review)
        receipt = self.receipts[args["session"]]
        data = json.loads(receipt.result_json)
        data["audit"], = data["audit"]["unites"]
        receipt.result_json = plan.canonical(data)
        inverse = self.undo(args)
        inverse["review"]["plan"]["unite"], = inverse["review"]["plan"].pop("unites")
        inverse["review_hash"] = plan.review_hash(inverse["review"])
        publication.publish(inverse)
        self.assertEqual(self.business_data(), original)

    def test_ancien_recu_mixte_et_annulation_deja_ouverte(self):
        original = self.business_data()
        review = self.prepare(False)
        review["plan"]["unite"], = review["plan"].pop("unites")
        args = self.publish(review)
        receipt = self.receipts[args["session"]]
        data = json.loads(receipt.result_json)
        entry, = data["audit"].pop("unites")
        data["audit"].update(entry)
        receipt.result_json = plan.canonical(data)
        inverse = self.undo(args)
        inverse["review"]["plan"]["unite"], = inverse["review"]["plan"].pop("unites")
        inverse["review_hash"] = plan.review_hash(inverse["review"])
        publication.publish(inverse)
        self.assertEqual(self.business_data(), original)

    def test_rejeu_apres_renommage_et_retrait_sans_perdre_les_autres_corrections(self):
        self.review_for(self.req, self.a)
        self.rename("Item", OLD, NEW)
        self.save("Item", NEW, {"description": "Modifiée"})
        req = dict(self.req, article=NEW)
        unit = unites.prepare_copy(req)
        self.assertEqual(unites.prepare_copy(self.req), unit)
        with self.assertRaisesRegex(ValueError, "Retirer d’abord.*" + NEW):
            unites.prepare_copy(dict(req, facteur="10"))
        with patch.object(frappe, "local", SimpleNamespace(flags=SimpleNamespace(in_test=False))), \
                patch.object(service, "load", return_value=SimpleNamespace(etat="Ouverte")), \
                patch.object(service, "frappe", self.site), patch.object(service, "call_worker", return_value=runner.review()["plan"]):
            result = service.voir_changements_session("copie")
        ids = {r["name"]: r["id"] for r in result["changements"] if r["kind"] == "unite"}
        self.assertEqual(set(ids), {"A-C", NEW})
        self.assertEqual(ids[NEW], plan.digest(unit))
        runner.withdraw(ids[NEW], unites.copy_state())
        remaining = runner.review()["plan"]
        self.assertEqual([u["article"] for u in remaining["unites"]], ["A-C"])
        self.assertEqual(remaining["renames"][0]["new"], NEW)
        self.assertEqual(self.state["rows"]["Item"][NEW]["description"], "Modifiée")
        self.assertEqual(self.state["rows"]["Sales Invoice Item"]["i"]["uom"], "Unité")
        self.assertEqual(self.total(), "16.5")

    def test_retrait_apres_correction_du_tarif_dans_la_nouvelle_unite(self):
        review = self.review_for(self.a, self.b)
        self.save("Item Price", "A-Cp", {"price_list_rate": 18})
        runner.withdraw(plan.digest(review["plan"]["unites"][0]), unites.copy_state())
        price = self.state["rows"]["Item Price"]["A-Cp"]
        self.assertEqual((price["price_list_rate"], price["uom"]), ("1.8", "100 Gram"))
        remaining = runner.review()["plan"]
        self.assertEqual([u["article"] for u in remaining["unites"]], ["B"])
        line, = selection.lines(remaining)
        self.assertEqual((line["field"], line["before"], line["after"]), ("price_list_rate", 1.7, 1.8))

    def test_empreinte_de_chaque_article_et_conflit_avant_ecriture(self):
        review = self.review_for(self.a, self.b)
        for unit in review["plan"]["unites"]:
            fingerprint = plan.review_hash(review)
            unit["motif"] += "!"
            self.assertNotEqual(plan.review_hash(review), fingerprint)
            unit["motif"] = unit["motif"][:-1]
        self.rollback()
        self.state["rows"]["Stock Ledger Entry"]["Bl"]["actual_qty"] = "1"
        self.checkpoint()
        with patch.object(unites, "apply") as write, self.assertRaisesRegex(Exception, "source diffère"):
            self.publish(review)
        write.assert_not_called()
        self.assertFalse(self.receipts)

    def test_panne_sur_le_second_article_annule_les_ecritures(self):
        original = deepcopy(self.state)
        review = self.review_for(self.a, self.b)
        def fail(dt, name, *args, **kw):
            if (dt, name) == ("Item", "B"):
                self.assertEqual(self.state["rows"]["Item"]["A-C"]["stock_uom"], "Kg")
                raise RuntimeError("panne B")
            self.write(dt, name, *args, **kw)
        self.db.set_value.side_effect = fail
        with self.assertRaisesRegex(RuntimeError, "panne B"):
            self.publish(review)
        self.assertEqual(self.state, original)
        self.assertFalse(self.receipts)
        self.assertFalse(self.notes)

    def test_conflit_apres_publication_bloque_toute_annulation(self):
        args = self.publish(self.review_for(self.req, self.a, self.b))
        inverse = self.undo(args)
        self.state["headers"]["Stock Entry"]["ST"]["modified"] = "plus tard"
        self.checkpoint()
        published = deepcopy(self.state)
        with self.assertRaisesRegex(Exception, "Annulation refusée"):
            publication.publish(inverse)
        self.assertEqual(self.state, published)
        self.assertEqual(len(self.receipts), 1)

    def test_total_commun_modifie_dans_la_copie_detecte(self):
        self.review_for(self.b, self.a)
        self.state["headers"]["Sales Invoice"]["F1"]["total_qty"] = "14"
        with self.assertRaisesRegex(ValueError, "mouvements"):
            runner.review()

    def test_deux_modifications_de_la_meme_ligne_refusees_en_preparation(self):
        unites.prepare_copy(self.a)
        self.state["rows"]["Item Price"]["A-Cp"].update(item_code="B", uom="100 Gram", price_list="Seconde")
        with patch.object(unites, "apply") as write, self.assertRaisesRegex(ValueError, "incompatibles"):
            unites.prepare_copy(self.b)
        write.assert_not_called()


class TestReprise(unittest.TestCase):
    def setUp(self):
        self.doc = frappe._dict(etat="Approuvee", site_session="copie", approved_by="Responsable")
        self.enterContext(patch.object(frappe, "local", SimpleNamespace(flags=SimpleNamespace(in_test=False))))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="humain")))
        def throw(message, exc):
            raise exc(message)

        self.enterContext(patch.object(frappe, "throw", side_effect=throw))
        self.enterContext(patch.object(service, "load", return_value=self.doc))
        self.enterContext(patch.object(service, "view"))
        self.worker = self.enterContext(patch.object(service, "call_worker"))
        self.save = self.enterContext(patch.object(service, "save"))

    def test_techniques_ne_peuvent_pas_annuler_une_validation(self):
        for user in service.TECHNIQUES:
            frappe.session.user = user
            with self.assertRaisesRegex(frappe.PermissionError, "validée par Responsable.*Reprendre les modifications"):
                service.reprendre_session_articles("copie")
        self.worker.assert_not_called()
        self.save.assert_not_called()

    def test_message_recu_par_agent(self):
        from customization_app import mcp_articles as mcp
        frappe.session.user = next(iter(service.TECHNIQUES - {"Guest"}))
        request = {"method": "tools/call", "params": {"name": "reprendre_session_articles", "arguments": {"session": "copie"}}}
        with patch.object(service, "enabled", return_value=True):
            result = mcp.M.traiter(request, mcp._appeler, mcp.CATALOGUE)["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(result["structuredContent"]["error_code"], "PERMISSION_DENIED")
        self.assertIn("validée par Responsable", result["content"][0]["text"])
        self.assertIn("Reprendre les modifications", result["content"][0]["text"])
        self.worker.assert_not_called()

    def test_humain_apres_validation_et_agent_en_revue(self):
        service.reprendre_session_articles("copie")
        self.worker.assert_called_once_with(self.doc, "unfreeze")
        self.doc.etat = "En revue"
        frappe.session.user = next(iter(service.TECHNIQUES - {"Guest"}))
        service.reprendre_session_articles("copie")
        self.assertEqual(self.worker.call_count, 2)
        self.assertEqual(self.save.call_args.kwargs["etat"], "Ouverte")
