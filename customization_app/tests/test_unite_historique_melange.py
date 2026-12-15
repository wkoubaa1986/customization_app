"""Historique en Unité et Pièce, du calcul au reçu simulé, sans site."""
from copy import deepcopy
import json
from unittest.mock import patch

from customization_app.sessions_articles import conversion_unites as c, plan, publication, service, unites
from customization_app.tests.test_changement_unite import SiteSimule


class TestHistoriqueMelange(SiteSimule):
    def setUp(self):
        super().setUp()
        rows = self.state["rows"]
        rows["Item"]["A-C"].update(stock_uom="Pièce", sales_uom="Pièce")
        rows[c.UOMS]["u1"]["uom"] = "Pièce"
        rows[c.UOMS]["u3"] = dict(rows[c.UOMS]["u1"], name="u3", idx=3, uom="Unité", conversion_factor="1.000000000")
        for dt in ("Bin", "Stock Ledger Entry"):
            record, = rows[dt].values()
            record["stock_uom"] = "Unité"
            rows[dt]["recent"] = dict(record, name="recent", stock_uom="Pièce")
        rows["Bin"]["recent"]["warehouse"] = "Dépôt"
        lines = rows["Sales Invoice Item"]
        lines["i"].update(stock_uom="Unité", uom="Unité")
        lines["j"]["stock_uom"] = "Unité"  # Deux cartons de 50.
        lines["k"] = dict(lines["i"], name="k", stock_uom="Pièce", uom="Pièce")
        self.state["headers"]["Sales Invoice"]["F1"]["total_qty"] = "12"
        rows["Item Price"]["p"]["uom"] = "Pièce"
        self.req = c.request("A-C", "Sac-25 Kg", 1, "Correction de l’unité du sac")
        self.checkpoint()

    def publier(self, facteur):
        unit, _, _ = unites.prepare(dict(self.req, facteur=facteur))
        self.assertEqual(unit["refus"], [])
        self.assertEqual(unit["historique_equivalent"], {"Unité": 4})
        review = dict(self.review, plan=unites.unit_plan([unit])["plan"])
        self.args.update(review=review, review_hash=plan.review_hash(review))
        publication.publish(self.args)
        rows = self.state["rows"]
        for dt in ("Bin", "Stock Ledger Entry", "Sales Invoice Item"):
            for row in rows[dt].values():
                self.assertEqual(row["stock_uom"], "Sac-25 Kg")
        for key in ("i", "k"):
            self.assertEqual(rows["Sales Invoice Item"][key]["uom"], "Sac-25 Kg")
        self.assertEqual(rows["Sales Invoice Item"]["j"]["uom"], "Carton")
        audit = json.loads(self.receipts[self.args["session"]].result_json)["audit"]
        before = {(p["dt"], p["name"]): p["before"] for p in audit["unites"][0]["changements"]}
        self.assertEqual(before["Sales Invoice Item", "i"]["uom"], "Unité")
        self.assertEqual(before["Stock Ledger Entry", "l"]["stock_uom"], "Unité")
        self.assertEqual(before["Stock Ledger Entry", "recent"]["stock_uom"], "Pièce")
        return rows

    def annuler(self, original):
        session = self.args["session"]
        review = publication.inverse_review(session, self.args["review_hash"], "Responsable")
        self.assertEqual(review["plan"]["unites"][0]["historique_equivalent"], {"Unité": 4})
        publication.publish(dict(self.args, review=review, review_hash=plan.review_hash(review),
                                 session="AS-" + plan.digest(["annulation", session])[:24]))
        for group in ("rows", "headers"):
            for dt, records in original[group].items():
                current = self.state[group][dt]
                self.assertEqual(current.keys(), records.keys())
                for name, row in records.items():
                    self.assertEqual({k: current[name][k] for k in row}, row, (dt, name))

    def test_libelles_seuls_et_retour_ligne_par_ligne(self):
        original = deepcopy(self.state)
        rows = self.publier("1")
        self.assertEqual(rows["Item Price"]["p"]["price_list_rate"], "1.7")
        for dt, records in original["rows"].items():
            for name, row in records.items():
                for key, value in row.items():
                    if key not in {"uom", "stock_uom", "sales_uom"}:
                        self.assertEqual(rows[dt][name][key], value, (dt, name, key))
        self.annuler(original)

    def test_echelle_10_cartons_conserves_et_retour_ligne_par_ligne(self):
        original = deepcopy(self.state)
        rows = self.publier("10")
        self.assertEqual(rows[c.UOMS]["u3"]["conversion_factor"], "0.1")
        self.assertEqual(rows["Bin"]["b"]["actual_qty"], "23.65")
        self.assertEqual(rows["Stock Ledger Entry"]["l"]["stock_queue"], "[[23.65,5.4]]")
        self.assertEqual(rows["Item Price"]["p"]["price_list_rate"], "17")
        for key in ("i", "k"):
            line = rows["Sales Invoice Item"][key]
            self.assertEqual((line["qty"], line["stock_qty"], line["rate"], line["amount"]), ("0.5", "0.5", "17", "8.5"))
        carton = rows["Sales Invoice Item"]["j"]
        self.assertEqual((carton["qty"], carton["rate"], carton["conversion_factor"], carton["stock_qty"]),
                         ("2", "75", "5", "10"))
        self.assertEqual(self.state["headers"]["Sales Invoice"]["F1"]["total_qty"], "3")
        self.annuler(original)

    def test_decompte_par_unite_sans_modifier_l_instantane(self):
        rows = self.state["rows"]
        rows[c.UOMS]["u4"] = dict(rows[c.UOMS]["u3"], idx=4, name="u4", uom="N°", conversion_factor=1)
        rows["Bin"]["b"]["stock_uom"] = "N°"
        rows["Sales Invoice Item"]["i"]["uom"] = "Pièce"
        original = deepcopy(self.state)
        unit, changes = c.make_plan(self.state, self.req)
        self.assertEqual(unit["refus"], [])
        self.assertEqual(unit["historique_equivalent"], {"Unité": 3, "N°": 1})
        self.assertEqual(next(p["after"]["uom"] for p in changes if p["name"] == "i"), "Sac-25 Kg")
        self.assertEqual(self.state, original)
        self.assertEqual(unit["empreinte"], plan.digest(original))

    def test_absence_ou_facteur_non_exact_refuses(self):
        for factor in (None, "0", "0.1", "10", "0.999999999", "1.000000001"):
            with self.subTest(factor=factor):
                state = deepcopy(self.state)
                units = state["rows"][c.UOMS]
                if factor is None:
                    del units["u3"]
                else:
                    units["u3"]["conversion_factor"] = factor
                unit, _ = c.make_plan(state, self.req)
                for label in ("Bin b", "Stock Ledger Entry l", "Sales Invoice Item i", "Sales Invoice Item j"):
                    self.assertTrue(any(label in error for error in unit["refus"]), label)

    def test_equivalence_perdue_depuis_la_revue_bloque_la_publication(self):
        unit = unites.prepare(self.req)[0]
        self.assertFalse(unit["refus"])
        self.state["rows"][c.UOMS]["u3"]["conversion_factor"] = "1.000000001"
        self.assertNotEqual(unites.prepare(self.req)[0]["empreinte"], unit["empreinte"])
        with patch.object(unites, "apply") as write, self.assertRaisesRegex(Exception, "source diffère"):
            publication._convert({"review": unites.unit_plan([unit]), "session": self.args["session"]})
        write.assert_not_called()

    def test_description_outil(self):
        description = service.OUTILS["preparer_changement_unite"][0]
        for mot in ("historique", "table des unités", "exactement 1"):
            self.assertIn(mot, description)
