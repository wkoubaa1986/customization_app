"""Une copie, une source simulée, le vrai calcul de revue et de reçu. Sans site."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe

from customization_app.sessions_articles import (
    catalogue, conversion_unites as c, plan, publication, references, runner, sandbox,
    selection, service, unites,
)
from customization_app.tests.test_changement_unite import SiteSimule

OLD, NEW = "A-C-25kg", "A-C-S25"


class CopieSimulee(SiteSimule):
    def setUp(self):
        super().setUp()
        rows = self.state["rows"]
        item = rows["Item"].pop("A-C")
        rows["Item"][OLD] = dict(item, name=OLD, item_code=OLD, item_name="Acide", description="Initiale",
                                 modified="date", creation="identité", stock_uom="Kg", sales_uom="Kg")
        for dt, records in rows.items():
            for row in records.values():
                if dt == c.UOMS:
                    row.update(parent=OLD, parentfield="uoms", modified="date")
                elif dt != "Item":
                    row["item_code"] = OLD
                for key in ("stock_uom", "uom"):
                    if row.get(key) == "100 Gram":
                        row[key] = "Kg"
        rows["Item Price"]["p"].update(item_name="Acide", item_description="Initiale",
                                       price_list_rate="250", modified="date")
        self.state["autre"] = dict(name="Autre", item_code="Autre", description="Sans changement")
        unites.snapshot.side_effect = lambda *a: deepcopy({k: v for k, v in self.state.items() if k != "autre"})
        self.base = self.catalogue()
        self.req = c.request(OLD, "Sac-25 Kg", 1, "Unité mal saisie")
        self.checkpoint()
        self.saved, self.events = {}, []
        self.site.only_for = self.site.enqueue = self.site.clear_document_cache = Mock()
        self.site.conf = SimpleNamespace(articles_session_id="copie", get=lambda key: None)
        self.site.rename_doc = self.rename
        self.site.get_all = lambda *a, **k: self.events
        self.db.set_value.side_effect = self.write
        root = Path(self.enterContext(TemporaryDirectory()))
        self.site.get_site_path = lambda: root
        (root / "base.json").write_text(plan.canonical(self.base))
        self.enterContext(patch.object(runner, "directory", return_value=root))
        self.enterContext(patch.object(runner, "frappe", self.site))
        self.enterContext(patch.object(sandbox, "active", return_value=True))
        self.enterContext(patch.object(sandbox, "lock"))
        self.enterContext(patch.object(sandbox, "ensure_open"))
        self.enterContext(patch.object(sandbox, "state", return_value="En revue"))
        self.db.get_value.side_effect = lambda dt, name, *a, **kw: (
            plan.canonical(self.saved) if dt == service.DT else self.receipts.get(name))
        self.enterContext(patch.object(catalogue, "snapshot", side_effect=self.catalogue))
        self.enterContext(patch.object(catalogue, "document", side_effect=lambda doc: self.catalogue()["documents"][doc.dt][doc.name]))
        self.enterContext(patch.object(publication, "_live", side_effect=self.catalogue))
        self.enterContext(patch.object(publication, "_set_values", side_effect=lambda doc, values: doc.values.update(values)))
        self.enterContext(patch.object(publication, "_copy_files"))
        self.enterContext(patch.object(references, "outgoing", return_value=[]))

    def catalogue(self, *args):
        rows = self.state["rows"]
        items = {"Autre": dict(self.state["autre"])}
        for name, row in rows["Item"].items():
            items[name] = plan.clean(row)
            items[name]["uoms"] = [dict(name=r["name"], uom=r["uom"], conversion_factor=float(r["conversion_factor"]))
                                   for r in rows[c.UOMS].values() if r["parent"] == name]
        prices = {k: dict(plan.clean(r), price_list_rate=float(r["price_list_rate"])) for k, r in rows["Item Price"].items()}
        return dict(schema="s", links={"Item Price": {"fields": ["item_code"]}},
                    documents={"Item": items, "Item Price": prices},
                    identities={"Item": {k: r.get("creation") for k, r in rows["Item"].items()},
                                "Item Price": {k: "tarif" for k in prices}})

    def write(self, dt, name, values, *args, **kw):
        if dt == service.DT:
            self.saved = json.loads(args[0] or "{}")
        else:
            self.set_value(dt, name, values, *args, **kw)

    def rename(self, dt, old, new, **kw):
        rows = self.state["rows"]
        rows[dt][new] = dict(rows[dt].pop(old), name=new, item_code=new, modified="renommage")
        for records in rows.values():
            for row in records.values():
                if row.get("item_code") == old:
                    row["item_code"] = new
                if row.get("parent") == old:
                    row["parent"] = new
        self.events.append(SimpleNamespace(ancien_code=old, nouveau_code=new))

    def get_doc(self, dt, name=None, **kw):
        doc = super().get_doc(dt, name)
        if isinstance(dt, str):
            doc.doctype = dt
            doc.flags = frappe._dict()
            doc.name, doc.dt, doc.values, doc.meta = name, dt, {}, SimpleNamespace(fields=[])
            doc.save = lambda: self.save(dt, name, doc.values)
        return doc

    def save(self, dt, name, fields):
        if name == "Autre":
            self.state["autre"].update(fields)
            return
        rows = self.state["rows"]
        row = rows[dt][name]
        row.update(fields, modified="édition", modified_by="Auteur")
        if dt == "Item":
            for price in rows["Item Price"].values():
                if price["item_code"] == name:
                    price.update(item_name=row["item_name"], item_description=row["description"])
            for child in rows[c.UOMS].values():
                if child["parent"] == name:
                    child["modified"] = "édition"
        if dt == "Item Price":
            row["price_list_rate"] = c.number(row["price_list_rate"])

    def prepare(self, first, price=260):
        if first:
            unites.prepare_copy(self.req)
        self.rename("Item", OLD, NEW)
        self.save("Item", NEW, dict(item_name="Sac", description="Corrigée"))
        self.save("Item Price", "p", {"price_list_rate": price})
        req = dict(self.req, article=NEW)
        unit = unites.prepare_copy(req)
        self.assertFalse(unit["refus"])
        review = dict(runner.review(), source="source", snapshot_at="date")
        self.assertEqual(unit, review["plan"]["unites"][0])
        self.assertEqual(unit["article"], NEW)
        self.assertEqual(unit["article_source"], OLD)
        self.assertEqual(review, dict(runner.review(), source="source", snapshot_at="date"))
        keys = {line.get("field") for line in selection.lines(review["plan"])}
        self.assertEqual(keys, {None, "item_name", "description", "price_list_rate"})
        return review

    def publish(self, review):
        self.rollback()  # La source possède encore ses données d'origine.
        args = dict(self.args, review=review, review_hash=plan.review_hash(review))
        result = publication.publish(args)
        self.assertFalse(result["deja_publie"])
        self.assertTrue(publication.publish(args)["deja_publie"])
        return args

    def inverse(self, args):
        review = publication.inverse_review(args["session"], args["review_hash"], "Responsable")
        self.assertEqual(review["plan"]["unites"][0]["article"], OLD)
        return dict(args, review=review, review_hash=plan.review_hash(review),
                    session="AS-" + plan.digest(["annulation", args["session"]])[:24])

    def roundtrip(self, first):
        before = self.catalogue()
        args = self.publish(self.prepare(first))
        item = self.catalogue()["documents"]["Item"][NEW]
        self.assertEqual((item["stock_uom"], item["item_name"], item["description"]), ("Sac-25 Kg", "Sac", "Corrigée"))
        price = self.state["rows"]["Item Price"]["p"]
        self.assertEqual((price["item_code"], price["uom"], price["price_list_rate"]), (NEW, "Sac-25 Kg", "260"))
        self.assertEqual(len(self.receipts), 1)
        publication.publish(self.inverse(args))
        self.assertEqual(self.catalogue(), before)
        self.assertEqual(self.state["rows"]["Sales Invoice Item"]["i"]["stock_uom"], "Kg")
        self.assertEqual(len(self.receipts), 2)


class TestLotMixte(CopieSimulee):
    def test_unite_puis_renommage_et_annulation(self):
        self.roundtrip(True)

    def test_renommage_puis_unite_et_annulation(self):
        self.roundtrip(False)

    def test_historique_equivalent_avec_renommage_et_prix(self):
        rows = self.state["rows"]
        rows[c.UOMS]["u3"] = dict(rows[c.UOMS]["u1"], name="u3", idx=3, uom="Unité")
        rows["Stock Ledger Entry"]["l"]["stock_uom"] = "Unité"
        rows["Sales Invoice Item"]["i"].update(stock_uom="Unité", uom="Unité")
        (runner.directory() / "base.json").write_text(plan.canonical(self.catalogue()))
        self.checkpoint()
        review = self.prepare(False)
        self.assertEqual(review["plan"]["unites"][0]["historique_equivalent"], {"Unité": 2})
        args = self.publish(review)

        def verifier(code, unit):
            rows = self.state["rows"]
            self.assertEqual(rows["Stock Ledger Entry"]["l"]["stock_uom"], unit)
            line = rows["Sales Invoice Item"]["i"]
            self.assertEqual((line["item_code"], line["stock_uom"], line["uom"]), (code, unit, unit))

        verifier(NEW, "Sac-25 Kg")
        publication.publish(self.inverse(args))
        verifier(OLD, "Unité")
        self.assertEqual(self.state["rows"]["Sales Invoice Item"]["j"]["stock_uom"], "Kg")
        self.assertEqual(self.state["rows"]["Item Price"]["p"]["price_list_rate"], "250")

    def test_prix_converti_puis_corrige_et_inverse(self):
        self.req.update(facteur="10")
        before = self.catalogue()
        review = self.prepare(False)
        price = next(r for r in selection.lines(review["plan"]) if r.get("field") == "price_list_rate")
        self.assertEqual((price["before"], price["after"]), (2500, 2600))
        args = self.publish(review)
        self.assertEqual(self.state["rows"]["Item Price"]["p"]["price_list_rate"], "2600")
        publication.publish(self.inverse(args))
        self.assertEqual(self.catalogue(), before)

    def test_tri_conserve_unite_et_rejoue_empreinte(self):
        review = self.prepare(False)
        keep = [r["id"] for r in selection.lines(review["plan"]) if r.get("field") != "price_list_rate"]
        chosen = selection.with_choices(review, keep)
        self.assertNotEqual(plan.review_hash(review), plan.review_hash(chosen))
        self.assertTrue(selection.approved_content(review, chosen))
        self.assertEqual(chosen["plan"]["unites"][0], review["plan"]["unites"][0])
        with self.assertRaisesRegex(ValueError, "renommage"):
            selection.with_choices(review, [])
        self.publish(chosen)
        self.assertEqual(self.state["rows"]["Item Price"]["p"]["price_list_rate"], "250")

    def test_retrait_unite_conserve_renommage_description_prix(self):
        review = self.prepare(True)
        identifier = plan.digest(review["plan"]["unites"][0])
        unites.withdraw_copy(self.saved, identifier)
        self.assertFalse(self.saved)
        rows = self.state["rows"]
        self.assertEqual(rows["Item"][NEW]["description"], "Corrigée")
        self.assertEqual(rows["Item Price"]["p"]["price_list_rate"], "260")
        self.assertEqual(rows["Item Price"]["p"]["uom"], "Kg")

    def test_conflit_sur_mouvement_apres_revue(self):
        review = self.prepare(False)
        self.rollback()
        self.state["rows"]["Stock Ledger Entry"]["l"]["actual_qty"] = "-21"
        self.checkpoint()
        with self.assertRaisesRegex(Exception, "source diffère"):
            self.publish(review)
        self.assertIn(OLD, self.state["rows"]["Item"])
        self.assertFalse(self.receipts)

    def test_panne_du_recu_apres_renommage(self):
        before = self.catalogue()
        review = self.prepare(True)
        with patch.object(publication, "_receipt", side_effect=RuntimeError("panne")), self.assertRaisesRegex(RuntimeError, "panne"):
            self.publish(review)
        self.assertEqual(self.catalogue(), before)
        self.assertFalse(self.notes)
        self.assertFalse(self.receipts)

    def test_conflit_apres_revue_inverse_refuse_tout(self):
        args = self.publish(self.prepare(False))
        inverse = self.inverse(args)
        self.state["rows"]["Item Price"]["p"]["price_list_rate"] = "500"
        with self.assertRaisesRegex(Exception, "Annulation refusée"):
            publication.publish(inverse)
        self.assertEqual(self.state["rows"]["Item"][NEW]["stock_uom"], "Sac-25 Kg")
        self.assertEqual(len(self.receipts), 1)

    def test_autre_article_sans_renommage_et_annulation(self):
        before = self.catalogue()
        self.save("Item", "Autre", {"description": "Autre correction"})
        unites.prepare_copy(self.req)
        review = dict(runner.review(), source="source", snapshot_at="date")
        self.assertEqual([r["name"] for r in selection.lines(review["plan"])], ["Autre"])
        args = self.publish(review)
        self.assertEqual(self.state["autre"]["description"], "Autre correction")
        self.assertEqual(self.state["rows"]["Item"][OLD]["stock_uom"], "Sac-25 Kg")
        undo = publication.inverse_review(args["session"], args["review_hash"], "Responsable")
        publication.publish(dict(args, review=undo, review_hash=plan.review_hash(undo),
                                 session="AS-" + plan.digest(["annulation", args["session"]])[:24]))
        self.assertEqual(self.catalogue(), before)

    def test_conflit_catalogue_avec_rollback_conversion(self):
        unites.prepare_copy(self.req)
        self.save("Item", "Autre", {"description": "Autre correction"})
        review = dict(runner.review(), source="source", snapshot_at="date")
        self.rollback()
        self.save("Item", "Autre", {"description": "En concurrence"})
        self.checkpoint()
        original = deepcopy(self.state)
        with self.assertRaisesRegex(Exception, "source a changé"):
            self.publish(review)
        self.assertEqual(self.state, original)
        self.assertFalse(self.notes)
        self.assertFalse(self.receipts)

    def test_voir_et_retirer_une_correction_sans_toucher_unite(self):
        review = self.prepare(False)
        with patch.object(frappe, "local", SimpleNamespace(flags=SimpleNamespace(in_test=False))), \
                patch.object(service, "load", return_value=SimpleNamespace(etat="Ouverte")), \
                patch.object(service, "frappe", self.site), patch.object(service, "call_worker", return_value=review["plan"]):
            lines = service.voir_changements_session("copie")["changements"]
        self.assertEqual([r["kind"] for r in lines].count("unite"), 1)
        description = next(r for r in lines if r.get("field") == "description")
        runner.withdraw(description["id"], self.saved)
        remaining = runner.review()["plan"]
        self.assertEqual(remaining["unites"][0], review["plan"]["unites"][0])
        self.assertNotIn("description", {r.get("field") for r in selection.lines(remaining)})
        self.assertEqual(self.state["rows"]["Item Price"]["p"]["item_description"], "Initiale")

    def test_mouvement_dans_la_copie_apres_conversion_refuse(self):
        self.prepare(True)
        self.state["rows"]["Stock Ledger Entry"]["l"]["actual_qty"] = "-17"
        with self.assertRaisesRegex(ValueError, "mouvements"):
            runner.review()

    def test_effet_indirect_sur_le_stock_annule_la_publication(self):
        review = self.prepare(False)
        native = self.save

        def faulty(dt, name, fields):
            native(dt, name, fields)
            self.state["rows"]["Bin"]["b"]["valuation_rate"] = "9"

        with patch.object(self, "save", faulty), self.assertRaisesRegex(Exception, "stock ou les mouvements"):
            self.publish(review)
        self.assertIn(OLD, self.state["rows"]["Item"])
        self.assertEqual(self.state["rows"]["Bin"]["b"]["valuation_rate"], "0.54")
        self.assertFalse(self.receipts)

    def test_recette_sac_sans_edition_du_prix(self):
        before = self.catalogue()
        self.rename("Item", OLD, NEW)
        self.save("Item", NEW, dict(item_name="Sac", description="Corrigée"))
        unites.prepare_copy(dict(self.req, article=NEW))
        review = dict(runner.review(), source="source", snapshot_at="date")
        self.assertEqual([op["doctype"] for op in review["plan"]["operations"]], ["Item"])
        args = self.publish(review)
        self.assertEqual(self.state["rows"]["Item Price"]["p"]["price_list_rate"], "250")
        publication.publish(self.inverse(args))
        self.assertEqual(self.catalogue(), before)

    def test_effet_indirect_pendant_inverse_conserve_tout_le_lot(self):
        args = self.publish(self.prepare(True))
        undo = self.inverse(args)
        published = deepcopy(self.state)
        native = self.save

        def faulty(dt, name, fields):
            native(dt, name, fields)
            self.state["rows"]["Sales Invoice Item"]["i"]["qty"] = "33"

        with patch.object(self, "save", faulty), self.assertRaisesRegex(Exception, "annulation du catalogue"):
            publication.publish(undo)
        self.assertEqual(self.state, published)
        self.assertEqual(len(self.receipts), 1)

    def test_conversion_seule_sans_ligne_de_catalogue_parasite(self):
        unit = unites.prepare_copy(self.req)
        self.assertEqual(runner.review(), unites.unit_plan([unit]))
        with self.assertRaisesRegex(ValueError, "en entier"):
            selection.with_choices(runner.review(), [])

    def test_description_outil_facteur_explicite(self):
        description = service.OUTILS["preparer_changement_unite"][0]
        for mot in ("facteur 1 ", "prix", "quantités", "jamais deviner", "demander à l’utilisateur"):
            self.assertIn(mot, description)
