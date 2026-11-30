"""Confirmation globale : quantités conservées, versions et droits, rollback DEV."""
from copy import deepcopy
from datetime import timedelta
from uuid import uuid4
import unittest
from unittest.mock import patch

import frappe

from customization_app import pilotage_import_containers as C
from customization_app import pilotage_import_sources as S


class TestContainerDefaults(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "get_system_settings", return_value="Banker's Rounding"))
        self.enterContext(patch.object(S, "_warehouse_valid", return_value=True))
        self.enterContext(patch.object(S, "nowdate", return_value="2026-11-27"))
        self.enterContext(patch.object(C, "nowdate", return_value="2026-11-27"))
        self.headers = [{"name": "LCI", "statut": "Réponse reçue", "docstatus": 0,
            "containers": [{"no": 1, "departure_date": "2026-11-20"}]}]
        self.sources = [self.source("A", 5), self.source("B", 50), self.source("BUNDLE", 100, False)]
        self.tracking = {}

    def source(self, code, quantity, plannable=True):
        return {"source_key": code, "source_list": "LCI", "container_no": 1, "source_line": "line-" + code,
            "source_version": "version-" + code, "item_code": code, "item_name": code,
            "planned_qty": quantity, "departure_date": "2026-11-20", "plannable": plannable,
            "blocking_issues": [] if plannable else ["Non stocké"], "issues": [] if plannable else ["Non stocké"]}

    def actual(self, code="A", **changes):
        row = {"name": "AIP-" + code, "source_key": code, "source_list": "LCI", "container_no": 1,
            "source_line": "line-" + code, "item_code": code, "source_version": "version-" + code,
            "modified": "2026-11-26 10:00:00", "warehouse": "Magasin", "status": "Confirmé",
            "confirmed_qty": 4, "received_qty": 1, "available_date": "2026-12-01",
            "purchase_order": None, "purchase_order_item": None}
        row.update(changes)
        return row

    def record(self, **changes):
        context = C._context("LCI", 1, self.sources, self.headers, self.tracking)
        row = frappe._dict(name=C.container_name("LCI", 1), source_list="LCI", container_no=1,
            source_version=context["source_version"], warehouse="Magasin", status="Confirmé",
            available_date="2026-12-10", arrival_date="2026-12-05", included_in_analysis=1,
            modified="2026-11-27 11:00:00")
        row.update(changes)
        return row

    def apply(self, record):
        with patch.object(C, "_records", return_value=[record] if record else []):
            return C.apply_container_tracking(self.sources, self.headers, self.tracking)

    def test_confirmation_globale_date_toutes_lignes_avec_quantites_distinctes(self):
        rows, summaries = self.apply(self.record())
        self.assertEqual([row["confirmed_qty"] for row in rows], [5, 50, 0])
        self.assertEqual([row["receipt_eligible"] for row in rows], [True, True, False])
        self.assertTrue(all(row["available_date"] == "2026-12-10" for row in rows))
        self.assertTrue(all(row["status"] == "Confirmé" for row in rows))
        self.assertTrue(all(row["tracking_name"] is None and row["modified"] is None for row in rows))
        self.assertTrue(all(row["container_tracking_name"] for row in rows))
        self.assertEqual(summaries[("LCI", 1)]["counts"], {"total": 3, "plannable": 2, "blocked": 1, "completed": 0, "tracked": 0})

    def test_replanification_conserve_quantites_recues_et_liaison_po(self):
        self.tracking["A"] = self.actual(purchase_order="PO", purchase_order_item="POL")
        original = deepcopy(self.tracking)
        with patch.object(S, "_po_line", return_value=frappe._dict(remaining_qty=3)):
            rows, _ = self.apply(self.record())
        row = rows[0]
        self.assertEqual((row["confirmed_qty"], row["received_qty"], row["remaining_qty"]), (4, 1, 3))
        self.assertEqual((row["purchase_order"], row["purchase_order_item"]), ("PO", "POL"))
        self.assertEqual(row["tracking_name"], "AIP-A")
        self.assertEqual(row["modified"], original["A"]["modified"])
        self.assertEqual(row["available_date"], "2026-12-10")
        self.assertEqual(self.tracking, original)

    def test_lignes_terminees_ne_sont_pas_rouvertes(self):
        for status in ("Annulé", "Réceptionné"):
            with self.subTest(status=status):
                self.tracking["A"] = self.actual(status=status, received_qty=4)
                rows, _ = self.apply(self.record())
                self.assertEqual(rows[0]["status"], status)
                self.assertEqual(rows[0]["received_qty"], 4)
                self.assertEqual(rows[0]["available_date"], "2026-12-01")
                self.assertEqual(rows[0]["remaining_qty"], 0)

    def test_source_modifiee_ne_confirme_pas_nouvelles_quantites(self):
        record = self.record()
        self.sources[0].update(source_version="nouvelle-version", planned_qty=100)
        rows, summaries = self.apply(record)
        self.assertTrue(summaries[("LCI", 1)]["requires_revalidation"])
        self.assertTrue(all(not row["receipt_eligible"] for row in rows))
        self.assertEqual(rows[0]["confirmed_qty"], 0)
        self.assertTrue(rows[0]["container_requires_revalidation"])

    def test_suivi_individuel_recent_non_masque_par_conteneur(self):
        self.tracking["A"] = self.actual()
        record = self.record()
        self.tracking["A"].update(modified="2026-11-27 12:00:00", available_date="2026-12-15", confirmed_qty=3)
        rows, _ = self.apply(record)
        self.assertEqual(rows[0]["available_date"], "2026-12-15")
        self.assertEqual(rows[0]["confirmed_qty"], 3)
        self.assertTrue(all(not row["receipt_eligible"] for row in rows))

    def test_exclusion_conserve_suivi_sans_alimenter_projection(self):
        rows, _ = self.apply(self.record(included_in_analysis=0))
        self.assertTrue(all(not row["analysis_included"] and not row["receipt_eligible"] for row in rows))
        self.assertEqual(rows[0]["confirmed_qty"], 5)
        self.assertEqual(rows[0]["status"], "Confirmé")

    def test_article_remplace_ne_reutilise_pas_confirmation_autre_article(self):
        self.tracking["A"] = self.actual(item_code="ANCIEN-ARTICLE")
        rows, _ = self.apply(self.record())
        self.assertFalse(rows[0]["receipt_eligible"])
        self.assertTrue(any("Confirmation incompatible" in issue for issue in rows[0]["issues"]))

    def test_version_suivi_ancienne_ne_reinterprete_pas_ancienne_unite(self):
        self.tracking["A"] = self.actual(source_version="ancienne-unite")
        rows, _ = self.apply(self.record())
        self.assertFalse(rows[0]["receipt_eligible"])
        self.assertEqual(rows[0]["confirmed_qty"], 4)
        self.assertTrue(any("Source LCI modifiée" in issue for issue in rows[0]["issues"]))

    def test_nouveau_conteneur_ne_reconfirme_pas_quantites_anciennes_deja_recues(self):
        source = self.source("NOUVEAU-LOT", 100)
        source["source_line"] = "LIGNE-COMMANDE"
        previous = self.actual(source_key="ANCIEN-LOT", source_line="LIGNE-COMMANDE",
                               confirmed_qty=100, received_qty=20, container_no=2)
        context = {"lines": [source]}
        with patch.object(frappe, "throw", side_effect=frappe.ValidationError):
            with self.assertRaises(frappe.ValidationError):
                C._check_new_quantities(context, [source], {"ANCIEN-LOT": previous})
        # Après rapprochement explicite de l'ancien lot, seule la nouvelle
        # répartition est confirmable ; aucun ancien suivi n'est modifié ici.
        previous["status"] = "Annulé"
        C._check_new_quantities(context, [source], {"ANCIEN-LOT": previous})

    def test_sans_conteneur_suivi_ligne_conserve(self):
        self.tracking["A"] = self.actual()
        rows, _ = self.apply(None)
        self.assertEqual(rows[0]["available_date"], "2026-12-01")
        self.assertEqual(rows[0]["confirmed_qty"], 4)
        self.assertEqual(rows[1]["confirmed_qty"], 0)
        self.assertTrue(all(row["analysis_included"] for row in rows))

    def test_conteneur_vide_reste_configurable(self):
        self.sources = []
        rows, summaries = self.apply(self.record())
        self.assertEqual(rows, [])
        self.assertEqual(summaries[("LCI", 1)]["counts"]["total"], 0)
        self.assertEqual(summaries[("LCI", 1)]["available_date"], "2026-12-10")

    def test_conteneur_supprime_exclusion_conservee_pour_suivi_orphelin(self):
        record = self.record(included_in_analysis=0)
        self.headers[0]["containers"] = []
        self.sources = []
        rows, summaries = self.apply(record)
        orphan = C.decorate_orphan({"source_list": "LCI", "container_no": 1,
            "receipt_eligible": False, "issues": []}, summaries)
        self.assertFalse(orphan["analysis_included"])
        self.assertEqual(orphan["container_tracking_name"], record["name"])
        self.assertTrue(orphan["container_requires_revalidation"])


class TestContainerAccess(unittest.TestCase):
    def test_permissions_verifiees_avant_lecture_et_enregistrement(self):
        with patch.object(S, "_access", side_effect=frappe.PermissionError), patch.object(S, "_read_sources") as read:
            with self.assertRaises(frappe.PermissionError):
                C.get_import_container("LCI", 1)
            read.assert_not_called()
        with patch.object(S, "_manage", side_effect=frappe.PermissionError), patch.object(S, "_read_sources") as read:
            with self.assertRaises(frappe.PermissionError):
                C.save_import_container({})
            read.assert_not_called()


class TestContainerIntegration(unittest.TestCase):
    def setUp(self):
        if not getattr(frappe.local, "db", None) or not frappe.db.table_exists(C.DOCTYPE):
            self.skipTest("Recette DEV avec DocType conteneur installé.")
        self.user = frappe.session.user
        frappe.set_user("Administrator")
        self.point = "container_" + uuid4().hex
        frappe.db.savepoint(self.point)
        self.addCleanup(self.rollback)

    def rollback(self):
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point=self.point)
        frappe.set_user(self.user)

    def fixture(self):
        sources, headers = S._read_sources()
        existing = {(r.source_list, r.container_no) for r in C._records()}
        for header in headers:
            for container in header.get("containers", []):
                if (header.name, container["no"]) not in existing:
                    value = C.get_import_container(header.name, container["no"])
                    from customization_app.stock_entrepots import entrepots, categorie
                    value["warehouse"] = next(w["name"] for w in entrepots() if categorie(w["name"]) == "Magasin")
                    date = max(frappe.utils.getdate() + timedelta(days=25),
                               frappe.utils.getdate(value["departure_date"]) + timedelta(days=1)
                               if value["departure_date"] else frappe.utils.getdate())
                    value.update(status="Confirmé", arrival_date=str(date), available_date=str(date + timedelta(days=3)))
                    return value
        self.skipTest("Aucun conteneur non configuré pour fixture annulée.")

    def test_confirmation_replanification_exclusion_et_concurrence_sans_stock(self):
        values = self.fixture()
        monitored = ("Stock Entry", "Stock Ledger Entry", "Purchase Order", "Purchase Receipt", S.DOCTYPE)
        before = {doctype: frappe.db.sql(f"select count(*),max(modified) from `tab{doctype}`")[0] for doctype in monitored}
        saved = C.save_import_container(values)
        self.assertTrue(saved["tracking_name"])
        lines = [line for line in S.load_import_sources()["lines"] if line["source_list"] == values["source_list"] and line["container_no"] == values["container_no"]]
        self.assertTrue(all(line["available_date"] == saved["available_date"] for line in lines))
        self.assertEqual(len(lines), saved["counts"]["total"])
        with self.assertRaises(frappe.TimestampMismatchError):
            C.save_import_container(values)
        later = str(frappe.utils.getdate(saved["available_date"]) + timedelta(days=7))
        replanned = C.save_import_container({**saved, "available_date": later})
        self.assertEqual(replanned["available_date"], later)
        excluded = C.save_import_container({**replanned, "included_in_analysis": 0})
        self.assertFalse(excluded["included_in_analysis"])
        with self.subTest("reader-cannot-write"):
            frappe.set_user("hedi.ibidhi@gmail.com")
            try:
                self.assertEqual(C.get_import_container(values["source_list"], values["container_no"])["available_date"], later)
                with self.assertRaises(frappe.PermissionError):
                    C.save_import_container(excluded)
            finally:
                frappe.set_user("Administrator")
        after = {doctype: frappe.db.sql(f"select count(*),max(modified) from `tab{doctype}`")[0] for doctype in monitored}
        self.assertEqual(before, after)

    def test_dates_et_etat_reception_globale_invalides_refuses(self):
        values = self.fixture()
        for changes in ({"available_date": "2000-01-01"}, {"arrival_date": "2099-12-31"},
                        {"status": "Réceptionné"}, {"warehouse": None}, {"source_version": "stale"}):
            with self.subTest(changes=changes), self.assertRaises(frappe.ValidationError):
                C.save_import_container({**values, **changes})

    def test_exclusion_sans_dates_ne_confirme_pas_d_arrivage_et_reinclusion_exige_dates(self):
        values = self.fixture()
        values.update(included_in_analysis=0, available_date=None, arrival_date=None, warehouse=None)
        excluded = C.save_import_container(values)
        self.assertFalse(excluded["included_in_analysis"])
        self.assertIsNone(excluded["available_date"])
        with self.assertRaises(frappe.ValidationError):
            C.save_import_container({**excluded, "included_in_analysis": 1})
