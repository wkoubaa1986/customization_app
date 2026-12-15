"""Changement d'unité sur lignes simulées, sans connexion à un site."""
import copy
import unittest
from fractions import Fraction
from types import SimpleNamespace
from unittest.mock import Mock, patch

from customization_app import mcp_articles
from customization_app.sessions_articles import conversion_unites as c, plan, publication, unites


def fixture():
    rows = {
        "Item": {"A-C": dict(name="A-C", stock_uom="100 Gram", sales_uom="100 Gram", purchase_uom="Carton")},
        c.UOMS: {"u1": dict(name="u1", idx=1, parent="A-C", parenttype="Item", uom="100 Gram", conversion_factor="1"),
                 "u2": dict(name="u2", idx=2, parent="A-C", parenttype="Item", uom="Carton", conversion_factor="50")},
        "Bin": {"b": dict(name="b", warehouse="Magasin", actual_qty="236.5", stock_uom="100 Gram",
                          valuation_rate="0.54", projected_qty="220", stock_value="127.71")},
        "Stock Ledger Entry": {"l": dict(name="l", stock_uom="100 Gram", actual_qty="-15", qty_after_transaction="236.5",
                                         valuation_rate="0.54", stock_queue="[[236.5,0.54]]", stock_value="127.71",
                                         stock_value_difference="-8.1")},
        "Sales Invoice Item": {
            "i": dict(name="i", qty="5", rate="1.7", amount="8.5", stock_qty="5", uom="100 Gram", stock_uom="100 Gram",
                      conversion_factor="1", parent="F1", parenttype="Sales Invoice", parentfield="items", docstatus=1),
            "j": dict(name="j", qty="2", rate="75", amount="150", stock_qty="100", uom="Carton", stock_uom="100 Gram",
                      conversion_factor="50", parent="F1", parenttype="Sales Invoice", parentfield="items", docstatus=1)},
        "Item Price": {"p": dict(name="p", price_list="Vente", currency="TND", uom="100 Gram", price_list_rate="1.7")},
    }
    return dict(rows=rows, headers={"Sales Invoice": {"F1": dict(name="F1", total_qty="10", grand_total="200")}},
                precision={dt: {"qty": 3, "actual_qty": 3, "conversion_factor": 6, "total_qty": 3}
                           for dt in [*rows, "Sales Invoice"]}, whole=0, refus=[], alertes=[])


def request():
    return c.request("A-C", "Kg", 10, "Erreur de saisie")


class TestConversion(unittest.TestCase):
    def test_entrepot_mouvements_factures_et_tarif(self):
        state = fixture()
        unit, changes = c.make_plan(state, request())
        self.assertEqual(unit["refus"], [])
        self.assertEqual(unit["stock"], [dict(entrepot="Magasin", avant="236.5", apres="23.65",
                                             taux_avant="0.54", taux_apres="5.4", valeur="127.71")])
        self.assertEqual(unit["prix"][0]["apres"], "17")
        changed = {(p["dt"], p["name"]): p["after"] for p in changes}
        self.assertEqual(changed["Sales Invoice Item", "i"], dict(qty="0.5", stock_qty="0.5", rate="17", uom="Kg", stock_uom="Kg"))
        self.assertEqual(changed["Sales Invoice Item", "j"], dict(conversion_factor="5", stock_qty="10", stock_uom="Kg"))
        self.assertEqual(changed["Sales Invoice", "F1"], dict(total_qty="5.5"))
        self.assertEqual(changed["Stock Ledger Entry", "l"]["stock_queue"], "[[23.65,5.4]]")
        self.assertEqual(changed["Stock Ledger Entry", "l"]["actual_qty"], "-1.5")
        self.assertEqual(changed[c.UOMS, "u1"]["conversion_factor"], "0.1")
        self.assertEqual(changed[c.UOMS, "u2"]["conversion_factor"], "5")
        for p in changes:
            self.assertNotEqual(p["dt"], "GL Entry")
            self.assertFalse({"amount", "stock_value", "stock_value_difference", "grand_total"} & p["after"].keys())

    def test_inversion_restaurer_unites_et_ligne_deja_en_kg(self):
        state = fixture()
        row = state["rows"]["Sales Invoice Item"]["j"]
        row.update(qty="10", uom="Kg", conversion_factor="10")
        unit, changes = c.make_plan(state, request())
        self.assertFalse(unit["refus"])
        inv, back = c.inverse(unit, changes, "apres")
        self.assertEqual(inv["facteur"], "0.1")
        self.assertEqual(inv["stock"][0]["apres"], "236.5")
        self.assertEqual(sum(p["after"] is None for p in back), 1)
        carton = next(p for p in back if p["name"] == "j")["after"]
        self.assertEqual(carton["conversion_factor"], "10")
        self.assertNotIn("uom", carton)
        self.assertEqual([(p["dt"], p["name"], p["before"]) for p in changes],
                         [(p["dt"], p["name"], p["after"]) for p in reversed(back)])

    def test_refus_serie_lot_modele_variante(self):
        for key in c.SERIAL:
            state = fixture()
            state["rows"]["Item"]["A-C"][key] = 1
            self.assertTrue(c.make_plan(state, request())[0]["refus"], key)
        state = fixture()
        state["rows"]["Stock Ledger Entry"]["l"]["batch_no"] = "LOT"
        self.assertTrue(c.make_plan(state, request())[0]["refus"])

    def test_quantite_inexacte_et_unite_entiere(self):
        state = fixture()
        state["rows"]["Sales Invoice Item"]["i"]["qty"] = "0.001"
        self.assertTrue(any("i · qty" in msg for msg in c.make_plan(state, request())[0]["refus"]))
        state = fixture()
        state["whole"] = 1
        self.assertTrue(any("actual_qty" in msg for msg in c.make_plan(state, request())[0]["refus"]))
        with self.assertRaises(ValueError):
            c.exact(1, Fraction(1, 3), 9)

    def test_facteurs_invalides_et_sac_25_kg(self):
        for value in (True, 0, -1, "NaN", "Infinity", "", "1e9999"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                c.request("Article", "Kg", value, "Motif")
        self.assertEqual(c.request("A-C-25kg", "Sac-25 Kg", 1, "Unité mal saisie")["facteur"], "1")

    def test_libelle_seul_ne_recalcule_aucune_valeur(self):
        state = fixture()
        state["rows"]["Item"]["A-C"]["custom_sync_avec_woocommerce"] = 1
        state["alertes"] = [c.WOO_SCALE]
        state["rows"]["Stock Ledger Entry"]["l"]["stock_queue"] = "[[ 236.50, 0.540 ]]"
        state["rows"]["Item Price"]["p"]["price_list_rate"] = "1.700012345"
        state["precision"]["Item Price"]["price_list_rate"] = 3
        state["rows"]["Sales Invoice Item"]["i"]["conversion_factor"] = "0"
        unit, changes = c.make_plan(state, dict(request(), facteur="1"))
        self.assertFalse(unit["refus"])
        self.assertFalse(unit["alertes"])
        for p in changes:
            self.assertIsNotNone(p["before"])
            self.assertTrue(p["after"].keys() <= {"uom", "stock_uom", "purchase_uom", "sales_uom"})
        self.assertEqual(next(p["after"] for p in changes if p["name"] == "u1"), {"uom": "Kg"})
        self.assertEqual(unit["prix"][0]["avant"], unit["prix"][0]["apres"])
        self.assertEqual(unit["stock"][0]["taux_avant"], unit["stock"][0]["taux_apres"])
        self.assertTrue(any("WooCommerce" in s for s in c.make_plan(state, request())[0]["alertes"]))

    def test_empreinte_deterministe_et_mouvement_concurrent(self):
        state = fixture()
        head = c.make_plan(state, request())[0]
        self.assertEqual(head, c.make_plan(copy.deepcopy(state), request())[0])
        for table, field in (("Stock Ledger Entry", "stock_value_difference"), ("Sales Invoice Item", "amount")):
            newer = copy.deepcopy(state)
            next(iter(newer["rows"][table].values()))[field] = "21"
            self.assertNotEqual(head["empreinte"], c.make_plan(newer, request())[0]["empreinte"])
        state["rows"]["Stock Ledger Entry"]["recent"] = dict(name="recent", stock_uom="100 Gram", actual_qty="0")
        self.assertNotEqual(head["empreinte"], c.make_plan(state, request())[0]["empreinte"])

    def test_prix_existant_dans_la_nouvelle_unite(self):
        state = fixture()
        state["rows"]["Item Price"]["p"]["packing_unit"] = 10
        state["rows"]["Item Price"]["autre"] = dict(state["rows"]["Item Price"]["p"], name="autre", uom="Kg", packing_unit=1)
        self.assertTrue(any("double" in s for s in c.make_plan(state, request())[0]["refus"]))

    def test_autres_quantites_et_taux_par_unite(self):
        f = Fraction(10)
        def convert(dt, **values):
            return c.row_changes(dt, values, "g100", "Kg", f, {}, False)
        stock = convert("Stock Entry Detail", uom="Carton", stock_uom="g100", transfer_qty="100", qty="2",
                        conversion_factor="50", basic_rate="0.5", valuation_rate="0.54", basic_amount="50")
        self.assertEqual(stock, dict(stock_uom="Kg", transfer_qty="10", basic_rate="5", valuation_rate="5.4", conversion_factor="5"))
        self.assertEqual(convert("Pricing Rule", min_qty=20, max_qty=100, min_amt=15), dict(min_qty="2", max_qty="10"))
        self.assertEqual(convert("Stock Cible Ligne", qte_cible="35"), dict(qte_cible="3.5"))
        rec = convert("Stock Reconciliation Item", qty="110", current_qty="120", quantity_difference="-10",
                      valuation_rate="0.54", current_valuation_rate="0.5", amount="59.4")
        self.assertEqual(rec, dict(qty="11", current_qty="12", quantity_difference="-1",
                                   valuation_rate="5.4", current_valuation_rate="5"))
        pick = convert("Pick List Item", uom="Carton", conversion_factor="50", stock_qty="100", picked_qty="75", qty="2")
        self.assertEqual(pick, dict(conversion_factor="5", stock_qty="10", picked_qty="7.5"))

    def test_pas_de_float_sur_les_decimales_longues(self):
        self.assertEqual(c.exact("12345678901.234567890", Fraction(10), 9), "123456789012.3456789")
        self.assertEqual(c.stock_queue("[[0.10,0.123456789]]", Fraction(10), 3), "[[0.01,1.23456789]]")
        for q in ("{}", "[[1]]", "[[1,2,3]]", '[["NaN",1]]'):
            with self.assertRaises(ValueError):
                c.stock_queue(q, Fraction(10), 3)


class TestParcours(unittest.TestCase):
    def test_outil_uniquement_dans_les_sessions(self):
        for enabled in (False, True):
            with patch.object(mcp_articles.T, "enabled", return_value=enabled), patch.object(mcp_articles.mcp_dev, "actif", return_value=False):
                schemas = {t["name"]: t["inputSchema"] for t in mcp_articles.liste()}
            self.assertEqual("preparer_changement_unite" in schemas, enabled)
            if enabled:
                self.assertEqual(set(schemas["preparer_changement_unite"]["required"]),
                                 {"session", "article", "nouvelle_unite", "motif", "facteur"})

    def test_copie_refusee_avant_ecriture(self):
        from customization_app.sessions_articles import runner, sandbox
        state = fixture()
        state["whole"] = 1
        with patch.object(sandbox, "active", return_value=True), patch.object(sandbox, "ensure_open"), patch.object(unites.frappe, "only_for"), \
                patch.object(unites, "copy_state", return_value={}), \
                patch.object(runner, "changes_in_copy", return_value=dict(operations=[], renames=[])), \
                patch.object(unites, "snapshot", return_value=state), patch.object(unites, "apply") as write:
            self.assertTrue(unites.prepare_copy(request())["refus"])
            write.assert_not_called()

    def test_publication_refuse_conflit_sans_ecriture(self):
        unit = c.make_plan(fixture(), request())[0]
        changed = fixture()
        changed["rows"]["Stock Ledger Entry"]["l"]["actual_qty"] = "-25"
        args = dict(review=unites.unit_plan(unit), session="AS-test")
        db = Mock()
        with patch.object(unites, "snapshot", return_value=changed), patch.object(unites, "apply") as apply, \
                patch.object(publication, "frappe", SimpleNamespace(db=db)), self.assertRaisesRegex(Exception, "source diffère"):
            publication._publish_unit(args)
        apply.assert_not_called()
        db.rollback.assert_called_once()
        db.commit.assert_not_called()

    def test_annulation_refuse_tout_changement_posterieur(self):
        state = fixture()
        unit, changes = c.make_plan(state, request())
        audit = dict(unite=unit, changements=changes, apres=plan.digest(state))
        state["headers"]["Sales Invoice"]["F1"]["modified"] = "autre"
        with patch.object(unites, "snapshot", return_value=state), self.assertRaisesRegex(Exception, "Annulation refusée"):
            publication._inverse_unit(audit)


class SiteSimule(unittest.TestCase):
    def setUp(self):
        self.state = fixture()
        self.receipts, self.notes = {}, []
        self.site = SimpleNamespace(session=SimpleNamespace(user="Responsable"), local=SimpleNamespace(site="source"))
        self.db = self.site.db = Mock()
        self.db.sql.return_value = [[1]]
        self.db.get_value.side_effect = lambda dt, name, *a, **kw: self.receipts.get(name)
        self.db.set_value.side_effect = self.set_value
        self.db.delete.side_effect = lambda dt, filters: self.state["rows"][dt].pop(filters["name"])
        self.db.commit.side_effect = self.checkpoint
        self.db.rollback.side_effect = self.rollback
        self.site.get_doc = self.get_doc
        self.checkpoint()
        for mod in (publication, unites):
            self.enterContext(patch.object(mod, "frappe", self.site))
        self.enterContext(patch.object(publication, "_target_enabled"))
        self.enterContext(patch.object(publication, "_validator"))
        self.enterContext(patch.object(publication, "_receipt", side_effect=self.receipt))
        self.enterContext(patch.object(unites, "snapshot", side_effect=lambda *a: copy.deepcopy(self.state)))
        req = request()
        self.unit = unites.prepare(req)[0]
        self.review = dict(unites.unit_plan(self.unit), source="source", snapshot_at="12/12")
        self.args = dict(session="AS-" + "7"*24, review=self.review, review_hash=plan.review_hash(self.review), approved_by="Responsable")

    def get_doc(self, dt, name=None):
        if isinstance(dt, dict):
            row = dict(dt)
            table = self.state["rows"][row.pop("doctype")]
            return SimpleNamespace(name=row["name"], db_insert=lambda: table.update({row["name"]: row}))
        return SimpleNamespace(check_permission=lambda action: None, add_comment=lambda type_, text: self.notes.append((dt, name, text)))

    def set_value(self, dt, name, values, *args, update_modified=True):
        row = self.state["rows"].get(dt, {}).get(name) or self.state["headers"][dt][name]
        if isinstance(values, dict):
            # Comme frappe.db.set_value, le pilote ajoute ses champs au dictionnaire reçu.
            if update_modified:
                values.update(modified="modification", modified_by="Responsable")
            row.update(values)
        else:
            row[values] = args[0]
            row["modified"] = "modification"

    def checkpoint(self):
        self.committed = copy.deepcopy((self.state, self.receipts, self.notes))

    def rollback(self):
        self.state, self.receipts, self.notes = copy.deepcopy(self.committed)

    def receipt(self, args, stored):
        self.receipts[args["session"]] = SimpleNamespace(review_hash=args["review_hash"], result_json=plan.canonical(stored))


class TestPublicationComplete(SiteSimule):
    def test_publier_relancer_et_annuler(self):
        original = copy.deepcopy(self.state)
        first = publication.publish(self.args)
        self.assertEqual(self.state["rows"]["Bin"]["b"]["actual_qty"], "23.65")
        self.assertEqual(self.state["headers"]["Sales Invoice"]["F1"]["grand_total"], "200")
        self.assertEqual(len(self.receipts), 1)
        self.assertTrue(all("validée par Responsable" in n[2] for n in self.notes))
        self.assertEqual(len(self.notes), first["documents"])
        self.assertTrue(publication.publish(self.args)["deja_publie"])
        self.assertEqual(len(self.notes), first["documents"])
        review = publication.inverse_review(self.args["session"], self.args["review_hash"], "Responsable")
        args = dict(self.args, review=review, review_hash=plan.review_hash(review),
                    session="AS-" + plan.digest(["annulation", self.args["session"]])[:24])
        self.assertEqual(publication.publish(args)["annulation_de"], self.args["session"])
        for group in ("rows", "headers"):
            for dt, records in original[group].items():
                current = self.state[group][dt]
                self.assertEqual(current.keys(), records.keys())
                for name, row in records.items():
                    self.assertEqual({k: current[name][k] for k in row}, row)
        self.assertEqual(len(self.receipts), 2)

    def test_panne_apres_les_ecritures_annule_tout(self):
        original = copy.deepcopy(self.state)
        with patch.object(publication, "_receipt", side_effect=RuntimeError("panne du reçu")), self.assertRaises(RuntimeError):
            publication.publish(self.args)
        self.assertEqual(self.state, original)
        self.assertFalse(self.notes)
        self.assertFalse(self.receipts)
        self.assertFalse(publication.publish(self.args)["deja_publie"])

    def test_corriger_par_chat_apres_reprise(self):
        from customization_app.sessions_articles import runner, sandbox, service
        self.site.clear_document_cache = Mock()
        self.site.only_for = Mock()
        self.enterContext(patch.object(sandbox, "active", return_value=True))
        self.site.conf = SimpleNamespace(articles_session_id="copie")
        saved = {}
        def set_value(dt, name, values, *args, **kwargs):
            if dt == service.DT:
                saved.clear()
                if args[0]:
                    import json
                    saved.update(json.loads(args[0]))
            else:
                self.set_value(dt, name, values, *args, **kwargs)
        self.db.set_value.side_effect = set_value
        self.enterContext(patch.object(sandbox, "ensure_open"))
        self.enterContext(patch.object(unites, "copy_state", side_effect=lambda: dict(saved)))
        self.enterContext(patch.object(runner, "changes_in_copy", return_value=dict(operations=[], renames=[])))
        original = copy.deepcopy(self.state)
        unit = unites.prepare_copy(request())
        self.assertEqual(unit, unites.prepare_copy(request()))
        self.assertEqual(unites.copy_review(saved)["plan"]["unite"], unit)
        self.assertEqual(self.state["rows"]["Item"]["A-C"]["stock_uom"], "Kg")
        identifier = service._unit_change("copie", unit)["changements"][0]["id"]
        unites.withdraw_copy(saved, identifier)
        self.assertFalse(saved)
        self.assertEqual(original, self.state)
        self.assertFalse(unites.prepare_copy(dict(request(), facteur="5"))["refus"])
