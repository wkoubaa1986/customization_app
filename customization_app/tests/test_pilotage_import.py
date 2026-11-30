"""Déduplication import/PO, garde d'accès et fixture DEV intégralement annulée."""
from copy import deepcopy
from collections import defaultdict
from datetime import timedelta
from uuid import uuid4
import unittest
from unittest.mock import patch

from customization_app import pilotage_import as I


class NoDatabaseTest(unittest.TestCase):
    def setUp(self):
        # flt(..., precision) lit normalement System Settings. La méthode
        # d'arrondi et les flags suffisent ici ; aucun site ni DB n'est requis.
        self.enterContext(patch.object(I.frappe, "get_system_settings", return_value="Banker's Rounding"))
        # Werkzeug Local stocke les attributs dans son contexte, pas dans
        # __dict__. patch.object les croit absents et peut effacer les flags
        # initiaux à la sortie, cassant la suite DB exécutée ensuite.
        missing = object()
        original_flags = getattr(I.frappe.local, "flags", missing)

        def restore_flags():
            if original_flags is missing:
                if hasattr(I.frappe.local, "flags"):
                    delattr(I.frappe.local, "flags")
            else:
                setattr(I.frappe.local, "flags", original_flags)

        self.addCleanup(restore_flags)
        setattr(I.frappe.local, "flags", I.frappe._dict(in_test=False))


class TestMergeImportReceipts(NoDatabaseTest):
    def purchase(self, **changes):
        purchase = {"name": "PO-1", "purchase_order_item": "PO-LINE-1", "item_code": "COMP-1",
                    "warehouse": "Magasins", "qty": 100, "date": "2027-01-10"}
        purchase.update(changes)
        return purchase

    def source(self, key="LOT-1", **changes):
        source = {"source_key": key, "item_code": "COMP-1", "warehouse": "Magasins",
                  "status": "Confirmé", "plannable": True, "receipt_eligible": True,
                  "remaining_qty": 100, "tracked_remaining_qty": 100, "planned_qty": 100,
                  "purchase_order": "PO-1", "purchase_order_item": "PO-LINE-1",
                  "available_date": "2027-01-20", "source_list": "LCI-1", "container_no": 1,
                  "issues": [], "blocking_issues": []}
        source.update(changes)
        return source

    def test_po_100_repartie_30_70_une_seule_fois_aux_dates_des_lots(self):
        sources = [self.source("LOT-1", remaining_qty=30, tracked_remaining_qty=30, planned_qty=30),
                   self.source("LOT-2", remaining_qty=70, tracked_remaining_qty=70, planned_qty=70,
                               container_no=2, available_date="2027-02-20")]
        receipts, annotated = I.merge_import_receipts([self.purchase()], sources)
        self.assertEqual(sum(r["qty"] for r in receipts), 100)
        self.assertEqual([(r["kind"], r["qty"], r["date"]) for r in receipts],
                         [("import", 30, "2027-01-20"), ("import", 70, "2027-02-20")])
        self.assertEqual({r["purchase_order_item"] for r in receipts}, {"PO-LINE-1"})
        self.assertEqual([s["_receipt"]["qty"] for s in annotated], [30, 70])

    def test_reception_native_partielle_non_repartie_suspend_tous_les_lots(self):
        sources = [self.source("LOT-1", remaining_qty=30, tracked_remaining_qty=30, planned_qty=30),
                   self.source("LOT-2", remaining_qty=40, tracked_remaining_qty=70, planned_qty=70)]
        receipts, annotated = I.merge_import_receipts([self.purchase(qty=40)], sources)
        self.assertEqual(len(receipts), 1)
        self.assertEqual((receipts[0]["kind"], receipts[0]["qty"], receipts[0]["date"]),
                         ("purchase", 40, None))
        self.assertTrue(all(not s["receipt_eligible"] and s["_receipt"] is None for s in annotated))
        self.assertTrue(all(s["issues"] for s in annotated))

    def test_receptions_partielles_reparties_reliquat40_compte40(self):
        sources = [self.source("LOT-1", planned_qty=30, received_qty=20,
                               tracked_remaining_qty=10, remaining_qty=10),
                   self.source("LOT-2", planned_qty=70, received_qty=40,
                               tracked_remaining_qty=30, remaining_qty=30)]
        receipts, annotated = I.merge_import_receipts([self.purchase(qty=40)], sources)
        self.assertEqual(sum(r["qty"] for r in receipts), 40)
        self.assertEqual([r["qty"] for r in receipts], [10, 30])
        self.assertTrue(all(s["receipt_eligible"] for s in annotated))

    def test_reliquat_po_non_affecte_reste_une_seule_reception_sans_date(self):
        receipts, annotated = I.merge_import_receipts([self.purchase()], [
            self.source(remaining_qty=30, tracked_remaining_qty=30, planned_qty=30)])
        self.assertEqual([(r["kind"], r["qty"], r["date"]) for r in receipts],
                         [("import", 30, "2027-01-20"), ("purchase", 70, None)])
        self.assertEqual(sum(r["qty"] for r in receipts), 100)
        self.assertTrue(annotated[0]["receipt_eligible"])

    def test_po_fermee_ou_recue_absente_ne_devient_pas_import_autonome(self):
        receipts, annotated = I.merge_import_receipts([], [self.source()])
        self.assertEqual(receipts, [])
        self.assertFalse(annotated[0]["receipt_eligible"])
        self.assertIsNone(annotated[0]["_receipt"])
        self.assertTrue(annotated[0]["issues"])

    def test_import_non_lie_et_po_meme_couple_ambiguite_pas_double_arrivee(self):
        source = self.source(purchase_order=None, purchase_order_item=None)
        receipts, annotated = I.merge_import_receipts([self.purchase()], [source])
        self.assertEqual(len(receipts), 1)
        self.assertEqual((receipts[0]["kind"], receipts[0]["qty"], receipts[0]["date"]),
                         ("purchase", 100, "2027-01-10"))
        self.assertFalse(annotated[0]["receipt_eligible"])
        self.assertTrue(annotated[0]["issues"])

    def test_import_autonome_valide_sans_po_correspondante(self):
        source = self.source(purchase_order=None, purchase_order_item=None)
        for purchases in ([], [self.purchase(warehouse="Hall")], [self.purchase(item_code="COMP-2")]):
            with self.subTest(purchases=purchases):
                receipts, annotated = I.merge_import_receipts(purchases, [source])
                imports = [r for r in receipts if r["kind"] == "import"]
                self.assertEqual(len(imports), 1)
                self.assertEqual(imports[0]["qty"], 100)
                self.assertTrue(annotated[0]["receipt_eligible"])

    def test_po_sans_ligne_ne_permet_pas_repli_autonome(self):
        receipts, annotated = I.merge_import_receipts([], [self.source(purchase_order_item=None)])
        self.assertEqual(receipts, [])
        self.assertFalse(annotated[0]["receipt_eligible"])

    def test_liaison_article_entrepot_ou_commande_incoherente_bloquee(self):
        for changes in ({"item_code": "COMP-2"}, {"warehouse": "Hall"}, {"purchase_order": "PO-2"}):
            with self.subTest(changes=changes):
                receipts, annotated = I.merge_import_receipts([self.purchase()], [self.source(**changes)])
                self.assertEqual(len(receipts), 1)
                self.assertEqual((receipts[0]["kind"], receipts[0]["qty"], receipts[0]["date"]),
                                 ("purchase", 100, None))
                self.assertFalse(annotated[0]["receipt_eligible"])
                self.assertTrue(annotated[0]["issues"])

    def test_lot_en_attente_sans_date_article_libre_ou_termine_sans_arrivee(self):
        cases = [{"status": "À confirmer", "receipt_eligible": False},
                 {"available_date": None, "receipt_eligible": False},
                 {"item_code": None, "plannable": False, "receipt_eligible": False},
                 {"status": "Réceptionné"}, {"status": "Annulé"}]
        for changes in cases:
            with self.subTest(changes=changes):
                receipts, annotated = I.merge_import_receipts([], [self.source(
                    purchase_order=None, purchase_order_item=None, **changes)])
                self.assertEqual(receipts, [])
                self.assertIsNone(annotated[0]["_receipt"])

    def test_lot_annule_n_invalide_pas_reliquat_actif(self):
        receipts, annotated = I.merge_import_receipts([self.purchase(qty=40)], [
            self.source("LOT-1", tracked_remaining_qty=20, remaining_qty=20, planned_qty=20),
            self.source("LOT-2", status="Annulé", planned_qty=100)])
        self.assertEqual([(r["kind"], r["qty"]) for r in receipts], [("import", 20), ("purchase", 20)])
        self.assertTrue(annotated[0]["receipt_eligible"])
        self.assertIsNone(annotated[1]["_receipt"])

    def test_lots_non_confirmes_reservent_repartition_po_sans_arrivee_datee(self):
        receipts, annotated = I.merge_import_receipts([self.purchase()], [
            self.source("LOT-1", remaining_qty=30, tracked_remaining_qty=30, planned_qty=30),
            self.source("LOT-2", remaining_qty=70, tracked_remaining_qty=70, planned_qty=70,
                        status="À confirmer", receipt_eligible=False)])
        self.assertEqual([(r["kind"], r["qty"], r["date"]) for r in receipts],
                         [("import", 30, "2027-01-20"), ("purchase", 70, None)])
        self.assertIsNone(annotated[1]["_receipt"])

    def test_sources_absentes_conservent_les_po_distinctes(self):
        purchases = [self.purchase(), self.purchase(name="PO-2", purchase_order_item="PO-LINE-2", qty=40)]
        receipts, annotated = I.merge_import_receipts(purchases, [])
        self.assertEqual(len(receipts), 2)
        self.assertEqual(sum(r["qty"] for r in receipts), 140)
        self.assertEqual(annotated, [])

    def test_source_dupliquee_bloquee_sans_gonfler_arrivee_autonome(self):
        source = self.source(purchase_order=None, purchase_order_item=None)
        receipts, annotated = I.merge_import_receipts([], [source, deepcopy(source)])
        self.assertEqual(receipts, [])
        self.assertTrue(all(not s["receipt_eligible"] and s["issues"] for s in annotated))

    def test_source_dupliquee_liee_conserve_unique_reliquat_po_non_date(self):
        source = self.source(remaining_qty=30, tracked_remaining_qty=30, planned_qty=30)
        receipts, annotated = I.merge_import_receipts([self.purchase()], [source, deepcopy(source)])
        self.assertEqual(len(receipts), 1)
        self.assertEqual((receipts[0]["kind"], receipts[0]["qty"], receipts[0]["date"]),
                         ("purchase", 100, None))
        self.assertTrue(all(not s["receipt_eligible"] for s in annotated))

    def test_entrees_et_listes_issues_ne_sont_pas_modifiees(self):
        purchases = [self.purchase(qty=40)]
        sources = [self.source(issues=["Alerte existante"])]
        originals = deepcopy((purchases, sources))
        receipts, annotated = I.merge_import_receipts(purchases, sources)
        self.assertEqual((purchases, sources), originals)
        self.assertGreater(len(annotated[0]["issues"]), len(sources[0]["issues"]))
        receipts[0]["qty"] = 0
        self.assertEqual(purchases[0]["qty"], 40)

    def test_public_source_ne_retourne_pas_interne(self):
        source = self.source(_receipt={"qty": 100}, _internal="privé")
        public = I._public_source(source)
        self.assertNotIn("_receipt", public)
        self.assertNotIn("_internal", public)
        self.assertEqual(public["source_key"], source["source_key"])
        self.assertIn("_receipt", source)


class TestPilotageImportAccess(NoDatabaseTest):
    def test_role_verifie_avant_contexte_dans_les_deux_api(self):
        class AccessDenied(Exception):
            pass

        for endpoint, args in ((I.get_dashboard, {}),
                               (I.get_detail, {"item_code": "COMP-1", "warehouse": "Magasins"})):
            with self.subTest(endpoint=endpoint.__name__):
                with patch.object(I.P, "_access", side_effect=AccessDenied), patch.object(I, "_context") as context:
                    with self.assertRaises(AccessDenied):
                        endpoint(**args)
                    context.assert_not_called()

    def test_identifiants_invalides_refuses_avant_lecture_du_contexte(self):
        for code, warehouse in ((None, "Magasins"), ({"name": "COMP-1"}, "Magasins"),
                                ("", "Magasins"), ("COMP-1", None), ("COMP-1", []),
                                ("x" * 141, "Magasins"), ("COMP-1", "x" * 141)):
            with self.subTest(code=code, warehouse=warehouse):
                with patch.object(I.P, "_access"), patch.object(I, "_context") as context, \
                     patch.object(I, "_", side_effect=lambda text: text), \
                     patch.object(I.frappe, "throw", side_effect=ValueError):
                    with self.assertRaises(ValueError):
                        I.get_detail(item_code=code, warehouse=warehouse)
                    context.assert_not_called()

    def test_couple_hors_perimetre_refuse_sans_resultat_fictif(self):
        with patch.object(I.P, "_access"), patch.object(I, "_context", return_value={}), \
             patch.object(I, "_pairs", return_value={}), patch.object(I, "_make_row") as make_row, \
             patch.object(I, "_", side_effect=lambda text: text), \
             patch.object(I.frappe, "throw", side_effect=ValueError):
            with self.assertRaises(ValueError):
                I.get_detail(item_code="INCONNU", warehouse="Magasins")
            make_row.assert_not_called()

    def test_contexte_protege_bl_une_fois_et_garde_le_filtre_commandes_2026(self):
        pair = ("COMP-1", "Magasins")
        commitments = defaultdict(list, {pair: [
            {"qty": 7, "date": "2027-01-01", "order_date": "2026-01-01", "detail": "SO-LINE-1"},
            {"qty": 20, "date": "2027-01-01", "order_date": "2025-12-31", "detail": "SO-OLD"},
        ]})
        base = {"warehouses": [{"name": "Magasins", "category": "Magasin", "label": "Magasins"}],
                "purchases": [], "bundles": [], "rows": []}

        def get_all(doctype, **kwargs):
            if doctype == "Item":
                return [I.frappe._dict(item_code="COMP-1", item_name="Composant", item_group="Pièces",
                                       is_stock_item=1, disabled=0, has_variants=0, stock_uom="Pièce")]
            if doctype == "Item Default":
                return [I.frappe._dict(parent="COMP-1", default_warehouse="Magasins")]
            if doctype == "Bin":
                return [I.frappe._dict(item_code="COMP-1", warehouse="Magasins", actual_qty=10)]
            if doctype == "UOM":
                return []
            raise AssertionError(f"Lecture inattendue : {doctype}")

        def pending(company, physical, whs, current, since=None):
            self.assertEqual(since, "2026-01-01")
            current[pair].append({"qty": 3, "date": "2026-11-27", "kind": "delivery_note_extra"})
            return 1, []  # Interface native : nombre/contrôles, pas un dict d'engagements.

        with patch.object(I.P, "get_dashboard", return_value=base), \
             patch.object(I.P, "_commitments", return_value=(commitments, [], [])), \
             patch.object(I.P, "_pending_deliveries", side_effect=pending) as pending_call, \
             patch("customization_app.pilotage_import_sources.load_import_sources", return_value={"lines": []}), \
             patch("customization_app.stock_entrepots._societe", return_value="Société"), \
             patch.object(I.frappe, "get_all", side_effect=get_all), \
             patch.object(I, "nowdate", return_value="2026-11-27"):
            context = I._context()
        pending_call.assert_called_once()
        self.assertEqual([c["qty"] for c in context["commitments"][pair]], [7, 3])
        self.assertEqual(context["bins"][pair]["actual_qty"], 10)
        self.assertEqual(context["receipts"], [])


class TestPilotageImportDecision(NoDatabaseTest):
    def context(self):
        pair = ("COMP-1", "Magasins")
        item = I.frappe._dict(item_code=pair[0], item_name="Composant", item_group="Pièces",
                             stock_uom="Pièce", disabled=0, is_stock_item=1)
        receipt = {"kind": "import", "qty": 100, "date": "2026-12-17"}
        source = {"source_key": "LOT-1", "warehouse": pair[1], "status": "Confirmé",
                  "planned_qty": 100, "remaining_qty": 100, "_receipt": receipt}
        context = {"physical": {pair[0]: item}, "items": {pair[0]: item},
                   "stock_rows": {pair: {"avg_daily": 2, "minimum_qty": 0, "safety_qty": 5}},
                   "bins": {pair: {"actual_qty": 0}}, "commitments": {},
                   "receipt_map": {pair: [receipt]}, "today": "2026-11-27",
                   "delay": 0, "local_lead": None, "whole": {"Pièce"},
                   "base": {"warehouses": [{"name": pair[1], "label": pair[1], "category": "Magasin"}]}}
        return context, pair, [source]

    def test_achat_local_arrondi_au_superieur_meme_si_unite_fractionnable(self):
        for shortage, expected in ((0.1, 1), (3.5, 4), (4, 4), (0, 0), (-0.4, 0)):
            with self.subTest(shortage=shortage):
                context, pair, sources = self.context()
                context["whole"] = set()  # Pièce autorise les décimales sur DEV.
                context["stock_rows"][pair].update(avg_daily=0, safety_qty=5)
                context["bins"][pair]["actual_qty"] = 5 - shortage
                summary = I._make_row(context, pair, sources)
                detail = I._make_row(context, pair, sources, include_curve=True)
                self.assertEqual(summary["plan"]["local_qty"], expected)
                self.assertEqual(detail["plan"]["local_qty"], expected)
                self.assertAlmostEqual(detail["plan"]["after_import_qty"], 105 - shortage + expected)
                for point in detail["plan"]["curve"]:
                    self.assertAlmostEqual(point["with_local"] - point["without_local"], expected)
                    self.assertAlmostEqual(
                        point["before_receipts_with_local"] - point["before_receipts"], expected)

    def test_proposition_interne_non_realisee_ne_reduit_pas_achat_local(self):
        context, pair, sources = self.context()
        context["stock_rows"][pair]["action"] = {"kind": "transfer", "qty": 100, "source": "Hall"}
        context["commitments"][pair] = [{"qty": 2, "date": "2026-11-27"}]
        row = I._make_row(context, pair, sources, include_curve=True)
        self.assertEqual((row["qty"], row["reserved_qty"], row["available_qty"]), (0, 2, -2))
        self.assertEqual(row["plan"]["local_qty"], 45)
        self.assertEqual(row["plan"]["after_import_qty"], 105)
        self.assertIsNone(row["internal_action"])
        self.assertEqual(row["decision"], "urgent")

    def test_absence_de_demande_reste_indeterminee_pas_faussement_couverte(self):
        context, pair, sources = self.context()
        context["stock_rows"][pair].update(avg_daily=0, safety_qty=0)
        row = I._make_row(context, pair, sources, include_curve=True)
        self.assertEqual(row["decision"], "pending")
        self.assertEqual(row["plan"]["state"], "indeterminate")
        self.assertIsNone(row["plan"]["local_qty"])
        self.assertEqual(row["plan"]["curve"], [])

    def test_hors_assortiment_ou_article_desactive_sans_proposition(self):
        for disabled in (False, True):
            with self.subTest(disabled=disabled):
                context, pair, sources = self.context()
                if disabled:
                    context["physical"][pair[0]].disabled = 1
                else:
                    context["base"]["warehouses"][0]["category"] = "Hall"
                    context["stock_rows"][pair]["recommendation_eligible"] = False
                row = I._make_row(context, pair, sources, include_curve=True)
                self.assertEqual(row["decision"], "outside_scope")
                self.assertIsNone(row["plan"]["local_qty"])
                self.assertIsNone(row["plan"]["order_by"])
                self.assertEqual(row["plan"]["curve"], [])

    def test_quantite_planifiee_sans_conversion_connue_reste_inconnue(self):
        context, pair, sources = self.context()
        sources[0]["planned_qty"] = None
        row = I._make_row(context, pair, sources)
        self.assertIsNone(row["planned_import_qty"])
        self.assertNotIn("curve", row["plan"])


class TestPilotageImportGlobalStock(NoDatabaseTest):
    def global_context(self):
        context, pair, sources = TestPilotageImportDecision.context(self)
        for name, category in (("Hall", "Hall"), ("Véhicule", "Stock véhicule"),
                               ("Défectueux", "Articles défectueux")):
            context["base"]["warehouses"].append({"name": name, "label": name, "category": category})
        context["bins"].update({("COMP-1", "Hall"): {"actual_qty": 30, "reserved_qty_for_production": 2},
                               ("COMP-1", "Véhicule"): {"actual_qty": 0},
                               ("COMP-1", "Défectueux"): {"actual_qty": 1000}})
        context["stock_rows"].update({("COMP-1", "Hall"): {
            "avg_daily": 1, "safety_qty": 3, "recommendation_eligible": True},
            ("COMP-1", "Défectueux"): {"avg_daily": 999, "safety_qty": 999}})
        context["commitments"][("COMP-1", "Hall")] = [{"qty": 10, "date": "2026-11-27"}]
        context["commitments"][("COMP-1", "Défectueux")] = [{"qty": 500, "date": "2026-11-27"}]
        context["receipt_map"][("COMP-1", "Défectueux")] = [
            {"kind": "import", "qty": 1000, "date": "2026-12-01"}]
        return context, pair, sources

    def test_stock_engage_historique_seuil_et_plan_sur_le_meme_perimetre(self):
        context, pair, sources = self.global_context()
        row = I._make_row(context, pair, sources, include_curve=True)
        self.assertEqual((row["qty"], row["reserved_qty"], row["available_qty"]), (30, 12, 18))
        self.assertEqual((row["avg_daily"], row["safety_qty"]), (3, 8))
        self.assertEqual(row["plan"]["local_qty"], 40)  # 60 demandés + 8 sécurité - (30 - 2 protégés)
        self.assertEqual(row["plan"]["first_import_date"], "2026-12-17")
        self.assertEqual(row["stock_scope"], "all_non_defective")
        self.assertEqual({p["warehouse"] for p in row["stock_by_warehouse"]}, {"Magasins", "Hall", "Véhicule"})

    def test_stock_vehicule_inclus_et_negatif_non_ecrete(self):
        context, pair, sources = self.global_context()
        context["bins"][pair]["actual_qty"] = -3
        context["bins"][("COMP-1", "Véhicule")]["actual_qty"] = 7
        row = I._make_row(context, pair, sources, include_curve=True)
        self.assertEqual((row["qty"], row["available_qty"]), (34, 22))
        self.assertEqual(row["stock_by_warehouse"][0]["qty"], -3)
        self.assertTrue(any("négatif" in warning for warning in row["plan"]["warnings"]))

    def test_disponible_negatif_global_conserve(self):
        context, pair, sources = self.global_context()
        context["bins"][("COMP-1", "Hall")]["actual_qty"] = 1
        row = I._make_row(context, pair, sources)
        self.assertEqual(row["available_qty"], -11)
        self.assertEqual(row["status"], "critique")

    def test_deux_destinations_un_seul_article_et_meme_detail(self):
        context, pair, sources = self.global_context()
        sources[0]["item_code"] = pair[0]
        second = {**sources[0], "source_key": "LOT-2", "warehouse": "Hall", "planned_qty": 25,
                  "remaining_qty": 25, "_receipt": {"kind": "import", "qty": 25, "date": "2026-12-20"}}
        context.update(sources=[*sources, second], defaults={}, source_data={"can_manage": False})
        context["receipt_map"][(pair[0], "Hall")] = [second["_receipt"]]
        context["base"]["bundles"] = []
        with patch.object(I.P, "_access"), patch.object(I, "_context", return_value=context):
            dashboard = I.get_dashboard()
            details = [I.get_detail(item_code=pair[0], warehouse=w) for w in ("Magasins", "Hall")]
        self.assertEqual(len(dashboard["rows"]), 1)
        row = dashboard["rows"][0]
        self.assertEqual(row["planned_import_qty"], 125)
        self.assertEqual({w["name"] for w in row["destinations"]}, {"Magasins", "Hall"})
        self.assertFalse(row["destination_pending"])
        for detail in details:
            self.assertEqual(len(detail["sources"]), 2)
            self.assertEqual(len(detail["receipts"]), 2)
            self.assertEqual(detail["row"]["qty"], row["qty"])
            self.assertEqual(detail["plan"]["local_qty"], row["plan"]["local_qty"])

    def test_destination_inconnue_ne_reduit_pas_le_stock_a_magasin(self):
        context, pair, sources = self.global_context()
        sources[0]["warehouse"] = None
        row = I._make_row(context, pair, sources)
        self.assertEqual(row["qty"], 30)
        self.assertTrue(row["destination_pending"])
        self.assertEqual(row["destinations"], [])

    def test_conteneur_exclu_reste_au_suivi_mais_pas_dans_les_lignes_analyse(self):
        context, pair, sources = self.global_context()
        sources[0].update(item_code=pair[0], analysis_included=False)
        context.update(sources=sources, defaults={}, source_data={"can_manage": False})
        with patch.object(I.P, "_access"), patch.object(I, "_context", return_value=context):
            dashboard = I.get_dashboard()
        self.assertEqual(dashboard["rows"], [])
        self.assertEqual(len(dashboard["sources"]), 1)
        self.assertFalse(dashboard["sources"][0]["analysis_included"])
        self.assertEqual(context["bins"][(pair[0], "Hall")]["actual_qty"], 30)

    def test_capacite_variante_utilise_aussi_le_stock_global(self):
        context, pair, sources = self.global_context()
        context["base"]["bundles"] = [{"item_code": "KIT", "item_name": "Kit",
            "components": [{"item_code": "COMP-1", "required_qty": 1}]}]
        row = I._make_row(context, pair, sources, include_curve=True)
        effects = I._variant_effects(context, row)
        self.assertEqual(effects[0]["before_capacity"], 68)  # 30 - 2 + 100 - 60
        self.assertEqual(effects[0]["after_capacity"], 108)


class TestPilotageImportIntegration(unittest.TestCase):
    """Fixture sur une source LCI réelle, uniquement dans une transaction annulée."""

    def setUp(self):
        if not getattr(I.frappe.local, "db", None):
            self.skipTest("Test DEV : une connexion Frappe initialisée est nécessaire.")
        self.original_user = I.frappe.session.user
        I.frappe.set_user("Administrator")
        self.savepoint = "pilotage_import_test_" + uuid4().hex
        I.frappe.db.savepoint(self.savepoint)
        self.addCleanup(self._rollback)

    def _rollback(self):
        try:
            I.frappe.set_user("Administrator")
            I.frappe.db.rollback(save_point=self.savepoint)
        finally:
            I.frappe.set_user(self.original_user)

    def test_suivi_reel_dashboard_detail_scenario_hedi_et_rollback_sans_mouvement(self):
        from customization_app import pilotage_import_sources as S

        if not I.frappe.db.table_exists(S.DOCTYPE):
            self.skipTest("Le DocType Arrivage Import Pilotage n'est pas installé sur ce site DEV.")
        if not I.frappe.db.exists("User", "hedi.ibidhi@gmail.com"):
            self.skipTest("Le compte Hédi attendu pour la recette n'existe pas sur ce site DEV.")
        base = I.P.get_dashboard(90)
        sources = S.load_import_sources()["lines"]
        stock = {(r["item_code"], r["warehouse"]): r for r in base["rows"]}
        warehouses = [w["name"] for w in base["warehouses"] if w["category"] == "Magasin"]
        purchase_pairs = {(r["item_code"], r["warehouse"]) for r in base["purchases"]}
        tracked_lines = {s["source_line"] for s in sources if s.get("tracking_name")}
        tracked_codes = {s["item_code"] for s in sources if s.get("tracking_name")}
        today = I.getdate(I.nowdate())
        candidates = []
        for source in sources:
            if (not source.get("plannable") or source.get("tracking_name")
                    or source.get("source_line") in tracked_lines
                    or source.get("item_code") in tracked_codes
                    or (source.get("planned_qty") or 0) < 2):
                continue
            departure = I.getdate(source["departure_date"]) if source.get("departure_date") else None
            availability = max(today + timedelta(days=20),
                               departure + timedelta(days=1) if departure else today)
            if (availability - today).days > 700:
                continue
            for warehouse in warehouses:
                pair = (source["item_code"], warehouse)
                row = stock.get(pair)
                if (row and row["avg_daily"] > 0 and row["qty"] >= 0
                        and row.get("recommendation_eligible", True) and pair not in purchase_pairs):
                    candidates.append((source.get("container_no") != 0,
                                       row["qty"] / row["avg_daily"], source["source_key"],
                                       source, warehouse, availability))
        if not candidates:
            self.skipTest("Aucune source LCI physique exploitable, sans suivi ni PO ouverte, avec consommation positive au Magasin : aucun document métier artificiel créé.")
        _, _, _, source, warehouse, availability = min(candidates, key=lambda c: c[:3])
        pair = (source["item_code"], warehouse)
        original_bin = I.frappe.db.get_value("Bin", {"item_code": pair[0], "warehouse": pair[1]},
                                            ["actual_qty", "reserved_qty", "ordered_qty"], as_dict=True)
        monitored = ("Purchase Order", "Purchase Receipt", "Stock Entry", "Stock Ledger Entry", S.DOCTYPE)
        original_counts = {doctype: I.frappe.db.count(doctype) for doctype in monitored}
        original_lci_modified = I.frappe.db.get_value("Liste Commande Import", source["source_list"], "modified")
        name = "AIP-" + source["source_key"]
        self.assertFalse(I.frappe.db.exists(S.DOCTYPE, name))
        confirmed = min(float(source["planned_qty"]), 10.0)
        if source.get("whole"):
            confirmed = int(confirmed)
        received = 1
        values = {"source_key": source["source_key"], "source_version": source["source_version"],
                  "warehouse": warehouse, "status": "Confirmé", "confirmed_qty": confirmed,
                  "received_qty": received, "available_date": availability.isoformat(),
                  "purchase_order": None, "purchase_order_item": None}
        saved = S.save_import_tracking(values)
        self.assertTrue(saved["receipt_eligible"])
        self.assertEqual(saved["remaining_qty"], confirmed - received)
        self.assertEqual(saved["available_date"], availability.isoformat())
        self.assertNotEqual(saved.get("departure_date"), saved["available_date"])

        dashboard = I.get_dashboard(period_days=90, delay_days=0, local_lead_days=0)
        row = next(r for r in dashboard["rows"] if r["item_code"] == pair[0])
        detail = I.get_detail(item_code=pair[0], warehouse=pair[1], local_lead_days=0)
        delayed = I.get_detail(item_code=pair[0], warehouse=pair[1], delay_days=7, local_lead_days=0)
        self.assertEqual(row["plan"]["state"], "calculated")
        self.assertEqual(detail["plan"]["state"], "calculated")
        self.assertEqual(row["plan"]["local_qty"], detail["plan"]["local_qty"])
        self.assertEqual(detail["plan"]["first_import_date"], availability.isoformat())
        self.assertEqual(detail["plan"]["import_qty"], confirmed - received)
        self.assertEqual(delayed["plan"]["first_import_date"], (availability + timedelta(days=7)).isoformat())
        self.assertGreaterEqual(delayed["plan"]["local_qty"], detail["plan"]["local_qty"])
        self.assertAlmostEqual(row["qty"], sum(r["qty"] for p, r in stock.items() if p[0] == pair[0]), places=6)
        self.assertAlmostEqual(row["reserved_qty"], sum(r["reserved_qty"] for p, r in stock.items() if p[0] == pair[0]), places=6)

        if I.P.ROLE in I.frappe.get_roles("hedi.ibidhi@gmail.com"):
            I.frappe.set_user("hedi.ibidhi@gmail.com")
            try:
                hedi = I.get_detail(item_code=pair[0], warehouse=pair[1], local_lead_days=0)
                visible = next(s for s in hedi["sources"] if s["source_key"] == source["source_key"])
                self.assertEqual(visible["received_qty"], received)
                self.assertEqual(visible["confirmed_qty"], confirmed)
                self.assertEqual(visible["remaining_qty"], confirmed - received)
                self.assertEqual(visible["available_date"], availability.isoformat())

                def check_public(value):
                    if isinstance(value, dict):
                        for key, child in value.items():
                            self.assertFalse(key.startswith(("_", "prix", "montant")), key)
                            self.assertNotIn(key, {"rate", "amount", "currency", "devise", "total_fournisseur", "total_retenu"})
                            check_public(child)
                    elif isinstance(value, list):
                        for child in value:
                            check_public(child)

                check_public(hedi)
                with self.assertRaises(I.frappe.PermissionError):
                    S.save_import_tracking({**values, "modified": saved["modified"]})
            finally:
                I.frappe.set_user("Administrator")

            for doctype in monitored[:-1]:
                self.assertEqual(I.frappe.db.count(doctype), original_counts[doctype], doctype)
            self.assertEqual(I.frappe.db.count(S.DOCTYPE), original_counts[S.DOCTYPE] + 1)
        else:
            # Respecter une révocation : la recette ne réattribue aucun rôle.
            I.frappe.set_user("hedi.ibidhi@gmail.com")
            try:
                with self.assertRaises(I.frappe.PermissionError):
                    I.get_detail(item_code=pair[0], warehouse=pair[1])
            finally:
                I.frappe.set_user("Administrator")

        self.assertEqual(I.frappe.db.get_value("Bin", {"item_code": pair[0], "warehouse": pair[1]},
                         ["actual_qty", "reserved_qty", "ordered_qty"], as_dict=True), original_bin)
        self.assertEqual(I.frappe.db.get_value("Liste Commande Import", source["source_list"], "modified"), original_lci_modified)
        I.frappe.db.rollback(save_point=self.savepoint)
        self.assertFalse(I.frappe.db.exists(S.DOCTYPE, name))
        self.assertEqual(I.frappe.db.count(S.DOCTYPE), original_counts[S.DOCTYPE])


if __name__ == "__main__":
    unittest.main()
