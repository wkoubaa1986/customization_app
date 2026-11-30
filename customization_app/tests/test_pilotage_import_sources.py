"""Sources import et gardes logistiques ; fixtures DEV annulées par savepoint."""
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

import frappe

from customization_app import pilotage_import_sources as I


class TestImportNativePermissions(unittest.TestCase):
    def test_guest_et_system_manager_hors_perimetre_refuses(self):
        for user, roles in (("Guest", ["Guest"]), ("autre-manager@example.invalid", ["System Manager"]),
                            ("koubaawassim@gmail.com", ["System Manager"])):
            with self.subTest(user=user), patch.object(frappe, "get_roles", return_value=roles):
                self.assertEqual(I.permission_query_conditions(user), "1=0")
                for ptype in ("read", "report", "write", "create", "delete"):
                    self.assertFalse(I.has_permission({"owner": user}, ptype=ptype, user=user))

    def test_role_pilotage_lecture_seule_meme_proprietaire(self):
        with patch.object(frappe, "get_roles", return_value=[I.ROLE, "System Manager"]):
            for user in ("hedi.ibidhi@gmail.com", "aquaworld.servicing@gmail.com", "autre@example.invalid"):
                self.assertEqual(I.permission_query_conditions(user), "")
                for ptype in ("read", "report", "select"):
                    self.assertTrue(I.has_permission({"owner": user}, ptype=ptype, user=user))
                for ptype in ("write", "create", "delete", "submit", "cancel", "amend", "import", "share"):
                    self.assertFalse(I.has_permission({"owner": user}, ptype=ptype, user=user))

    def test_gestion_identites_et_role_ensemble_admin_excepte(self):
        with patch.object(frappe, "get_roles", return_value=[I.ROLE, "System Manager"]):
            self.assertTrue(I.has_permission({}, ptype="write", user="koubaawassim@gmail.com"))
            self.assertTrue(I.has_permission({}, ptype="create", user="koubaawassim@gmail.com"))
        with patch.object(frappe, "get_roles", side_effect=AssertionError("Administrator est explicite")):
            self.assertEqual(I.permission_query_conditions("Administrator"), "")
            self.assertTrue(I.has_permission({}, ptype="delete", user="Administrator"))


class TestImportListSummaries(unittest.TestCase):
    def test_conteneurs_distincts_non_consecutifs_meme_sans_lot(self):
        header = {"name": "LCI", "supplier": "FRN", "statut": "Réponse reçue",
            "date_commande": "2026-10-01", "source_line_count": 2, "item_count": 1,
            "containers": [{"no": 3, "departure_date": None}, {"no": 1, "departure_date": "2026-12-01"}, {"no": 3}]}
        lines = [{"source_key": "a", "source_list": "LCI", "source_line": "L1", "container_no": 1,
            "item_code": "A", "plannable": True, "tracking_name": "TRACK", "status": "Confirmé"},
            {"source_key": "b", "source_list": "LCI", "source_line": "L1", "container_no": 0,
             "item_code": "A", "plannable": True, "tracking_name": None, "status": "À confirmer"},
            {"source_key": "c", "source_list": "LCI", "source_line": "L2", "container_no": 0,
             "item_code": None, "plannable": False, "tracking_name": None, "status": "À confirmer"}]
        summary = I.build_list_summaries([header], lines + [lines[0]], {"FRN": "Nom fournisseur"})[0]
        self.assertEqual(summary["supplier"], "FRN")
        self.assertEqual(summary["supplier_name"], "Nom fournisseur")
        self.assertEqual(summary["container_count"], 2)
        self.assertEqual([entry["no"] for entry in summary["containers"]], [1, 3])
        self.assertEqual(summary["source_line_count"], 2)
        self.assertEqual(summary["item_count"], 1)
        self.assertEqual(summary["allocation_count"], 3)
        self.assertEqual(summary["unallocated_line_count"], 2)
        self.assertEqual(summary["tracked_count"], 1)
        self.assertEqual(summary["status_counts"]["Confirmé"], 1)
        self.assertEqual(summary["status_counts"]["À confirmer"], 2)
        self.assertEqual(summary["status_counts"]["Réceptionné"], 0)

    def test_plan_invalide_inconnu_et_plan_absent_zero(self):
        data = I.build_list_summaries([{"name": "INVALIDE", "invalid_plan": 1}, {"name": "SANS_PLAN"}], [], {})
        self.assertIsNone(data[0]["container_count"])
        self.assertEqual(data[1]["container_count"], 0)
        self.assertIsNone(data[1]["supplier"])
        self.assertIsNone(data[1]["supplier_name"])


class TestImportSourceCalculs(unittest.TestCase):
    def setUp(self):
        self.headers = {"LCI": {"name": "LCI", "statut": "Réponse reçue", "docstatus": 0, "modified": "2026-11-27 10:00:00"}}
        self.row = {"parent": "LCI", "name": "LIGNE", "item_code": "A", "item_name": "Article", "uom": "Pièce", "qty": 10,
            "qty_cible": 0, "decision": "Accepté", "modified": "2026-11-27 10:00:00"}
        self.items = {"A": {"item_name": "Article", "stock_uom": "Pièce", "is_stock_item": 1, "disabled": 0, "whole": True}}

    def build(self, row=None, conversions=None, bundles=(), containers=None):
        return I.build_source_lines(self.headers, [row or self.row], self.items, conversions or {}, set(bundles), containers or {})

    def test_repartition_et_reliquat_convertis_une_fois(self):
        row = dict(self.row, uom="Carton", repartition_conteneurs='[{"no":1,"qty":4},{"no":2,"qty":3}]')
        lines = self.build(row, {("A", "Carton"): 12}, containers={"LCI": {1: "2026-12-01", 2: "2027-01-01"}})
        self.assertEqual({line["container_no"]: line["planned_qty"] for line in lines}, {0: 36, 1: 48, 2: 36})
        self.assertEqual(sum(line["planned_qty"] for line in lines), 120)
        self.assertEqual(lines[1]["departure_date"], "2026-12-01")
        self.assertNotIn("available_date", lines[1])

    def test_repartition_excessive_ou_inconnue_ne_cree_pas_stock(self):
        for parts in ('[{"no":1,"qty":11}]', '[{"no":2,"qty":5}]', 'invalide'):
            lines = self.build(dict(self.row, repartition_conteneurs=parts), containers={"LCI": {1: None}})
            self.assertFalse(lines[0]["plannable"])
            self.assertIsNone(lines[0]["planned_qty"])

    def test_code_et_unite_non_devines_additionnels_exclus(self):
        for changes in ({"item_code": None}, {"uom": "Unité inconnue"}, {"decision": "Abandonné"}):
            self.assertFalse(self.build(dict(self.row, **changes))[0]["plannable"])
        self.assertFalse(self.build(bundles={"A"})[0]["plannable"])
        line = self.build(dict(self.row, has_additional=1))[0]
        self.assertTrue(line["plannable"])
        self.assertEqual(line["planned_qty"], 10)
        self.assertTrue(any("additionnels exclus" in issue for issue in line["issues"]))

    def test_version_change_sans_changer_identite(self):
        before = self.build()[0]
        after = self.build(dict(self.row, qty=11))[0]
        self.assertEqual(before["source_key"], after["source_key"])
        self.assertNotEqual(before["source_version"], after["source_version"])
        self.headers["LCI"]["modified"] = "2026-12-01 11:00:00"
        self.headers["LCI"]["supplier"] = "Nom fournisseur changé"
        unchanged = self.build(dict(self.row, modified="2026-12-01 11:00:00"))[0]
        self.assertEqual(before["source_version"], unchanged["source_version"])

    def test_dates_impossibles_ou_depassees_ne_sont_pas_projetees(self):
        source = self.build()[0]
        source["departure_date"] = "2027-03-01"
        tracking = {"name": "AIP-" + source["source_key"], "modified": "now", "source_version": source["source_version"],
            "item_code": "A", "warehouse": "Magasin", "status": "Confirmé", "confirmed_qty": 10, "received_qty": 0,
            "available_date": "2027-02-01", "purchase_order": None, "purchase_order_item": None}
        with patch.object(I, "_warehouse_valid", return_value=True):
            self.assertFalse(I._merge_tracking(source, tracking)["receipt_eligible"])
            source["departure_date"] = None
            tracking["available_date"] = "2020-01-01"
            self.assertFalse(I._merge_tracking(source, tracking)["receipt_eligible"])

    def test_cloture_cotation_ne_devient_pas_reception(self):
        self.headers["LCI"]["statut"] = "Clôturée"
        row = I._merge_tracking(self.build()[0], None)
        self.assertTrue(row["plannable"])
        self.assertEqual(row["status"], "À confirmer")
        self.assertEqual(row["remaining_qty"], 0)
        self.assertFalse(row["receipt_eligible"])

    def test_source_modifiee_et_po_recu_restent_exclus(self):
        source = self.build()[0]
        tracking = {"name": "AIP-" + source["source_key"], "modified": "now", "source_version": source["source_version"],
            "item_code": "A", "warehouse": "Magasin", "status": "Confirmé", "confirmed_qty": 10, "received_qty": 0,
            "available_date": "2026-12-20", "purchase_order": "PO", "purchase_order_item": "PO-L"}
        with patch.object(I, "_warehouse_valid", return_value=True), patch.object(I, "_po_line", return_value=frappe._dict(remaining_qty=0)):
            line = I._merge_tracking(source, tracking)
        self.assertEqual(line["remaining_qty"], 0)
        self.assertFalse(line["receipt_eligible"])
        tracking.update(purchase_order=None, purchase_order_item=None, source_version="ancienne")
        with patch.object(I, "_warehouse_valid", return_value=True):
            self.assertFalse(I._merge_tracking(source, tracking)["receipt_eligible"])

    def test_quantites_non_finies_refusees(self):
        for value in (-1, "NaN", "Infinity", "texte"):
            with self.assertRaises(frappe.ValidationError):
                I._number(value)


class TestImportSourcesDEV(unittest.TestCase):
    def setUp(self):
        if not frappe.db.table_exists(I.DOCTYPE):
            self.skipTest("DocType logistique à recharger sur DEV.")
        self.old_user = frappe.session.user
        frappe.set_user("Administrator")
        self.point = "test_import_" + uuid4().hex
        frappe.db.savepoint(self.point)
        from customization_app.stock_entrepots import magasin, _societe
        self.warehouse, self.company = magasin(), _societe()
        self.code = "Acc009-A"
        self.uom = frappe.db.get_value("Item", self.code, "stock_uom")
        # La fixture fixe explicitement une unité entière ; annulé avec le reste.
        frappe.db.set_value("UOM", self.uom, "must_be_whole_number", 1)
        self.source = frappe.get_doc({"doctype": "Liste Commande Import", "titre": "TEST import rollback",
            "articles": [{"item_code": self.code, "item_name": "TEST", "uom": self.uom, "qty": 10, "decision": "Accepté"},
                         {"item_code": self.code, "item_name": "TEST bis", "uom": self.uom, "qty": 10, "decision": "Accepté"}]})
        self.source.insert()
        self.lines = [line for line in I.load_import_sources()["lines"] if line["source_list"] == self.source.name]
        self.assertEqual(len(self.lines), 2)

    def tearDown(self):
        if hasattr(self, "point"):
            frappe.db.rollback(save_point=self.point)
            frappe.set_user(self.old_user)

    def values(self, index=0, **changes):
        line = self.lines[index]
        return {"source_key": line["source_key"], "source_version": line["source_version"], "modified": None,
            "warehouse": self.warehouse, "status": "Confirmé", "confirmed_qty": 5, "received_qty": 0,
            "available_date": "2027-02-01", **changes}

    def make_po(self, qty=10, received=0):
        name, row = "TEST-IMPORT-" + uuid4().hex[:12], "test-po-line-" + uuid4().hex[:12]
        # Fixture SQL par Documents : aucun submit et aucun effet Bin/ledger.
        frappe.get_doc({"doctype": "Purchase Order", "name": name, "company": self.company,
            "docstatus": 1, "status": "To Receive and Bill", "transaction_date": "2026-11-27"}).db_insert()
        frappe.get_doc({"doctype": "Purchase Order Item", "name": row, "parent": name, "parenttype": "Purchase Order",
            "parentfield": "items", "idx": 1, "item_code": self.code, "warehouse": self.warehouse,
            "qty": qty, "stock_qty": qty, "received_qty": received, "conversion_factor": 1,
            "schedule_date": "2027-02-01", "delivered_by_supplier": 0}).db_insert()
        return name, row

    def test_confirmation_logistique_sans_mouvement_et_relecture(self):
        before = frappe.db.count("Stock Ledger Entry")
        saved = I.save_import_tracking(self.values())
        self.assertTrue(saved["receipt_eligible"])
        self.assertEqual(saved["remaining_qty"], 5)
        self.assertEqual(frappe.db.count("Stock Ledger Entry"), before)
        with self.assertRaises(frappe.TimestampMismatchError):
            I.save_import_tracking(self.values())
        saved = I.save_import_tracking(self.values(modified=saved["modified"], received_qty=2))
        self.assertEqual(saved["remaining_qty"], 3)

    def test_quantites_invalides_et_ancienne_source(self):
        for changes in ({"confirmed_qty": 11}, {"received_qty": 6}, {"confirmed_qty": 0.5}, {"confirmed_qty": "NaN"}):
            with self.subTest(changes=changes), self.assertRaises(frappe.ValidationError):
                I.save_import_tracking(self.values(**changes))
        frappe.db.set_value("Liste Commande Import Article", self.lines[0]["source_line"], "qty", 9)
        with self.assertRaises(frappe.TimestampMismatchError):
            I.save_import_tracking(self.values())

    def test_batch_atomique_et_limite(self):
        with self.assertRaises(frappe.ValidationError):
            I.save_import_tracking_batch([self.values(), self.values(1, confirmed_qty=11)])
        self.assertFalse(frappe.db.exists(I.DOCTYPE, {"source_list": self.source.name}))
        result = I.save_import_tracking_batch([self.values(), self.values(1)])
        self.assertEqual(result["count"], 2)

    def test_po_reliquat_cumule_et_reception_complete(self):
        po, row = self.make_po()
        values = [self.values(purchase_order=po, purchase_order_item=row, confirmed_qty=7),
            self.values(1, purchase_order=po, purchase_order_item=row, confirmed_qty=4)]
        with self.assertRaises(frappe.ValidationError):
            I.save_import_tracking_batch(values)
        self.assertFalse(frappe.db.exists(I.DOCTYPE, {"source_list": self.source.name}))
        values[1]["confirmed_qty"] = 3
        self.assertEqual(I.save_import_tracking_batch(values)["count"], 2)
        frappe.db.set_value("Purchase Order Item", row, "received_qty", 2)
        lots = [line for line in I.load_import_sources()["lines"] if line["source_list"] == self.source.name]
        self.assertTrue(all(not line["receipt_eligible"] for line in lots))
        frappe.db.set_value("Purchase Order Item", row, "received_qty", 10)
        lots = [line for line in I.load_import_sources()["lines"] if line["source_list"] == self.source.name]
        self.assertEqual(sum(line["remaining_qty"] for line in lots), 0)
        self.assertTrue(all(line["purchase_order"] == po for line in lots))

    def test_po_mauvaise_ligne_refusee(self):
        po, row = self.make_po()
        frappe.db.set_value("Purchase Order Item", row, "item_code", "AUTRE")
        with self.assertRaises(frappe.ValidationError):
            I.save_import_tracking(self.values(purchase_order=po, purchase_order_item=row))

    def test_flags_document_ne_contournent_pas_la_reservation_po(self):
        po, row = self.make_po()
        saved = I.save_import_tracking(self.values(purchase_order=po, purchase_order_item=row, confirmed_qty=7))
        line = self.lines[1]
        doc = frappe.get_doc({"doctype": I.DOCTYPE,
            **{field: line[field] for field in ("source_key", "source_list", "source_line", "container_no", "source_version", "item_code")},
            "warehouse": self.warehouse, "status": "Confirmé", "confirmed_qty": 4, "received_qty": 0,
            "available_date": "2027-02-01", "purchase_order": po, "purchase_order_item": row})
        doc.flags.import_batch_records = {saved["source_key"]: {"status": "Annulé", "confirmed_qty": 0}}
        with self.assertRaises(frappe.ValidationError):
            doc.insert()
        self.assertIsNone(getattr(frappe.local, "pilotage_import_batch_records", None))

    def test_lot_orphelin_peut_etre_annule_sans_reception(self):
        saved = I.save_import_tracking(self.values())
        frappe.db.delete("Liste Commande Import Article", {"name": saved["source_line"]})
        orphan = next(line for line in I.load_import_sources()["lines"] if line["source_key"] == saved["source_key"])
        self.assertFalse(orphan["receipt_eligible"])
        cancelled = I.save_import_tracking(self.values(modified=saved["modified"], source_version=None, status="Annulé"))
        self.assertEqual(cancelled["remaining_qty"], 0)
        self.assertFalse(cancelled["receipt_eligible"])

    def test_selecteur_lignes_po_sans_prix(self):
        po, row = self.make_po(qty=10, received=3)
        result = I.get_purchase_order_lines(po, self.code, self.warehouse)
        self.assertEqual(result["lines"][0]["name"], row)
        self.assertEqual(result["lines"][0]["remaining_qty"], 7)
        self.assertEqual(set(result["lines"][0]), {"name", "purchase_order_item", "item_code", "warehouse", "remaining_qty", "date", "uom"})

    def test_garde_avant_lecture_et_native_ignore_permissions(self):
        saved = I.save_import_tracking(self.values())
        for user in ("hedi.ibidhi@gmail.com", "aquaworld.servicing@gmail.com"):
            frappe.set_user(user)
            with patch.object(I, "_read_sources") as reader:
                with self.assertRaises(frappe.PermissionError):
                    I.save_import_tracking(self.values())
                with self.assertRaises(frappe.PermissionError):
                    I.get_purchase_order_lines("PO", self.code, self.warehouse)
                reader.assert_not_called()
            doc = frappe.get_doc(I.DOCTYPE, saved["tracking_name"])
            doc.confirmed_qty = 1
            with self.assertRaises(frappe.PermissionError):
                doc.save(ignore_permissions=True)
            with self.assertRaises(frappe.PermissionError):
                doc.on_trash()
            self.assertFalse(I.get_import_sources()["can_manage"])

    def test_lectures_autorisees_sans_cotation(self):
        forbidden = {"prix_fournisseur", "prix_cible", "montant", "notes", "reponse_plan", "description_fournisseur", "fournisseur"}
        for user in ("koubaawassim@gmail.com", "hedi.ibidhi@gmail.com", "aquaworld.servicing@gmail.com"):
            frappe.set_user(user)
            data = I.get_import_sources()
            self.assertEqual(data["can_manage"], user in I.MANAGERS)
            self.assertTrue(all(not forbidden.intersection(line) for line in data["lines"]))
            self.assertTrue(all(not forbidden.intersection(summary) for summary in data["lists"]))


if __name__ == "__main__":
    unittest.main()
