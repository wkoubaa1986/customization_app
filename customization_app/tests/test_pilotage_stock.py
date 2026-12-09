"""Calculs du pilotage et sécurité : fixtures métier annulées par savepoint."""
from __future__ import annotations

import unittest
from collections import defaultdict
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import frappe

from customization_app import pilotage_stock as P
from customization_app import pilotage_fournisseurs as F


class TestFournisseursLocaux(unittest.TestCase):
    def test_derniere_facture_unite_avoirs_et_solde_ouverture(self):
        frappe.db.savepoint("prix_fournisseur")
        try:
            societe = F._societe()
            nom = frappe.generate_hash(length=12)
            fournisseur = frappe.get_doc(dict(doctype="Supplier", name=nom, supplier_name=nom, country="Tunisia"))
            fournisseur.db_insert()
            def facture(jour, lignes, avoir=0, ouverture="No"):
                p = frappe.get_doc(dict(doctype="Purchase Invoice", name=frappe.generate_hash(length=14),
                                        supplier=nom, company=societe, posting_date=jour, docstatus=1,
                                        is_opening=ouverture, is_return=avoir))
                p.db_insert()
                for idx, (qty, stock_qty, uom, net) in enumerate(lignes, 1):
                    frappe.get_doc(dict(doctype="Purchase Invoice Item", parent=p.name, parenttype=p.doctype,
                                   parentfield="items", idx=idx, item_code=nom, item_name="Essai", uom=uom,
                                   qty=qty, stock_qty=stock_qty, stock_uom="Nos", base_net_amount=net)).db_insert()
                return p.name
            facture("2024-01-01", [(3,3,"Nos",27)])
            dernier = facture("2024-01-03", [(1,10,"Box",100), (5,5,"Nos",60)])
            facture("2024-01-04", [(-2,-2,"Nos",-22)], avoir=1)
            facture("2024-01-05", [(1,1,"Nos",999)], ouverture="Yes")
            lignes = F._achats(societe, [nom])
            fournisseurs = F._catalogue([frappe._dict(name=nom), frappe._dict(name="Sans achat")], lignes)
            article = fournisseurs[0]["articles"][0]
            self.assertEqual((article["facture"], article["unite"], article["quantite"], article["montant"]),
                             (dernier, "Nos", 16, 165))
            self.assertAlmostEqual(article["prix"], 160/15)
            self.assertEqual(fournisseurs[1]["articles"], [])
            historique = F.historique(nom, nom, "Essai", "Nos")
            self.assertEqual(len(historique), 3)
            self.assertEqual(historique[0]["quantite"], -2)
        finally:
            frappe.db.rollback(save_point="prix_fournisseur")


class TestPilotageCalculs(unittest.TestCase):
    today = "2026-11-27"
    item = {"item_code": "TEST", "item_name": "Article", "item_group": "Tests", "stock_uom": "Pièce", "whole": True}

    def row(self, qty=10, avg=1, commitments=None, receipts=None, rule=None, **kwargs):
        return P.calculate_row(self.item, "Magasin", qty, avg, commitments or [], receipts or [], rule,
                               self.today, **kwargs)

    def test_cadence_et_commandes_ne_sont_pas_comptees_deux_fois(self):
        # 10 déjà commandés sur 10 jours couvrent toute la cadence 1/j.
        p = P.projection(20, 1, [{"qty": 10, "date": "2026-12-07"}], [], self.today, 10)
        self.assertEqual(p["end"], 10)
        self.assertEqual(p["reserved"], 10)
        # Au-delà, seule la demande supplémentaire historique s'ajoute.
        self.assertEqual(P.projection(20, 1, [{"qty": 10, "date": self.today}], [], self.today, 20)["end"], 0)

    def test_projection_sans_entree_ne_peut_pas_creer_du_stock(self):
        p = P.projection(100, 10, [{"qty": 50, "date": "2026-12-07"}], [], self.today, 20)
        self.assertTrue(all(after <= before for before, after in zip(p["values"], p["values"][1:])))
        self.assertEqual(p["values"][9], 10)
        self.assertEqual(p["values"][10], 0)

    def test_reception_retard_ou_sans_date_ne_resout_pas_rupture(self):
        receipts = [{"qty": 100, "date": "2026-11-26"}, {"qty": 100, "date": None},
                    {"qty": 5, "date": "2026-11-29"}]
        p = P.projection(0, 1, [], receipts, self.today, 3)
        self.assertEqual(p["values"], [0, -1, 3, 2])
        self.assertEqual(p["first_negative"], 1)
        self.assertEqual(p["minimum"], -1)

    def test_reservation_ferme_non_additionnee_a_commande(self):
        # L'API ne lit pas reserved_stock : ce test fixe le seul engagement client.
        r = self.row(qty=15, commitments=[{"qty": 5, "date": self.today}])
        self.assertEqual(r["reserved_qty"], 5)
        self.assertEqual(r["available_qty"], 10)

    def test_article_attendu_sans_bin_est_en_rupture(self):
        r = self.row(qty=0, avg=0, rule={"minimum_qty": 2, "target_qty": 10, "lead_time_days": 0})
        self.assertEqual(r["status"], "rupture")
        self.assertEqual(r["suggested_purchase_qty"], 10)
        self.assertIsNone(r["order_by"])
        self.assertIsNone(r["coverage_days"])

    def test_zero_non_suivi_et_stock_engage_ne_sont_pas_rupture_physique(self):
        empty = self.row(qty=0, avg=0, expected=False)
        self.assertEqual(empty["status"], "a_regler")
        self.assertEqual(empty["status_label"], "Assortiment à confirmer")
        committed = self.row(qty=5, avg=0, commitments=[{"qty": 5, "date": self.today}])
        self.assertEqual(committed["status"], "critique")
        self.assertEqual(committed["status_label"], "Stock entièrement engagé")
        overcommitted = self.row(qty=5, avg=0, commitments=[{"qty": 6, "date": self.today}])
        self.assertEqual(overcommitted["status"], "critique")
        self.assertEqual(overcommitted["status_label"], "Engagements supérieurs au stock")

    def test_sans_delai_et_sans_cible_pas_quantite_achat_inventee(self):
        r = self.row(qty=0)
        self.assertEqual(r["status"], "rupture")
        self.assertEqual(r["suggested_purchase_qty"], 0)
        self.assertIsNone(r["order_by"])
        self.assertEqual(r["action"]["kind"], "configure")

    def test_stock_negatif_et_defectueux_a_verifier(self):
        for kwargs in ({"qty": -1}, {"qty": 0, "category": "Articles défectueux"}):
            r = self.row(rule={"minimum_qty": 2, "target_qty": 10, "lead_time_days": 5}, **kwargs)
            self.assertEqual(r["status"], "a_verifier")
            self.assertEqual(r["suggested_purchase_qty"], 0)
            self.assertEqual(r["action"]["kind"], "check")

    def test_reception_apres_rupture_signale_urgence_sans_achat_en_double(self):
        r = self.row(qty=2, avg=1, receipts=[{"qty": 100, "date": "2026-12-07"}],
                     rule={"minimum_qty": 1, "target_qty": 5, "lead_time_days": 5, "coverage_days": 10})
        self.assertEqual(r["status"], "critique")
        self.assertGreater(r["shortage_qty"], 0)
        self.assertEqual(r["suggested_purchase_qty"], 0)
        self.assertEqual(r["action"]["kind"], "check")
        self.assertEqual(r["incoming_on_time_qty"], 0)
        self.assertLess(r["order_by"], self.today)

    def test_po_en_retard_declenche_relance_et_achat_net_seulement(self):
        rule = {"minimum_qty": 2, "target_qty": 10, "lead_time_days": 0}
        covered = self.row(qty=0, avg=0, receipts=[{"qty": 12, "date": "2026-11-26"}], rule=rule)
        self.assertEqual(covered["projected_qty"], 0)
        self.assertEqual(covered["suggested_purchase_qty"], 0)
        self.assertEqual(covered["action"]["kind"], "check")
        partial = self.row(qty=0, avg=0, receipts=[{"qty": 3, "date": "2026-11-26"}], rule=rule)
        self.assertEqual(partial["suggested_purchase_qty"], 7)

    def test_quantites_unite_stock_et_arrondi(self):
        self.assertEqual(P.remaining_qty(5, 2, 12), 36)
        self.assertEqual(P.remaining_qty(5, 2, 12, 1), 24)
        self.assertEqual(P.remaining_qty(1, 3, 12), 0)
        self.assertEqual(P._round_qty(1.2, True), 2)
        self.assertEqual(P._round_qty(1.2, False), 1.2)

    def test_capacite_ensemble_par_entrepot_et_composants_repetes(self):
        components = [{"item_code": "A", "required_qty": 2}, {"item_code": "A", "required_qty": 1},
                      {"item_code": "B", "required_qty": 2}]
        result = P.bundle_capacity(components, {"A": 10, "B": 5}, {"A", "B"})
        self.assertEqual(result["capacity"], 2)
        self.assertEqual(result["limiting_components"], ["B"])
        elsewhere = P.bundle_capacity(components, {"A": 0, "B": 100}, {"A", "B"})
        self.assertEqual(elsewhere["capacity"], 0)

    def test_composant_desactive_ou_imbrication_bloque_capacite(self):
        for comp, valid, nested in [([{"item_code": "A", "required_qty": 1, "disabled": True}], {"A"}, ()),
                                    ([{"item_code": "KIT", "required_qty": 1}], set(), {"KIT"})]:
            result = P.bundle_capacity(comp, {"A": 100, "KIT": 100}, valid, nested)
            self.assertIsNone(result["capacity"])
            self.assertEqual(result["status"], "a_verifier")
            self.assertTrue(result["issues"])

    def test_echange_capacite_sortante_sans_compter_reprise(self):
        result = P.bundle_capacity([{"item_code": "A", "required_qty": -1},
                                    {"item_code": "B", "required_qty": 1}], {"A": 0, "B": 5}, {"A", "B"})
        self.assertEqual(result["capacity"], 5)
        self.assertEqual(result["issues"], [])

    def test_bl_cumules_et_bl_isole_ne_sont_pas_comptes_deux_fois(self):
        def doc(**values):
            return frappe._dict(values)
        direct = [doc(name="D1", parent="BL1", item_code="A", stock_qty=6, warehouse="M", so_detail="SOI"),
                  doc(name="D2", parent="BL2", item_code="A", stock_qty=7, warehouse="M", so_detail="SOI"),
                  doc(name="D3", parent="BL3", item_code="B", stock_qty=4, warehouse="M", so_detail=None),
                  doc(name="D4", parent="BL3", item_code="KIT", stock_qty=1, warehouse="M", so_detail="SOIK")]
        packed = [doc(parent_detail_docname="D4", item_code="C", warehouse="M", qty=2)]
        def get_all(doctype, **kwargs):
            return {"Delivery Note": ["BL1", "BL2", "BL3"], "Delivery Note Item": direct, "Packed Item": packed}[doctype]
        commitments = defaultdict(list, {("A", "M"): [{"qty": 10, "detail": "SOI", "name": "SO1"}],
                                         ("C", "M"): [{"qty": 2, "detail": "SOIK", "name": "SO2"}]})
        with patch.object(P.frappe, "get_all", side_effect=get_all):
            count, issues = P._pending_deliveries("Company", {"A", "B", "C"}, {"M"}, commitments)
        self.assertEqual(count, 3)
        self.assertEqual(sum(c["qty"] for c in commitments[("A", "M")]), 13)
        self.assertEqual(sum(c["qty"] for c in commitments[("B", "M")]), 4)
        self.assertEqual(sum(c["qty"] for c in commitments[("C", "M")]), 2)
        self.assertEqual(len(issues), 2)
        group = next(c for c in commitments[("A", "M")] if c.get("kind") == "delivery_note_extra")
        self.assertEqual(group["qty"], 3)
        self.assertEqual(group["requested_qty"], 13)
        self.assertEqual(group["covered_qty"], 10)
        self.assertEqual(group["references"], [{"doctype": "Delivery Note", "name": "BL1"}, {"doctype": "Delivery Note", "name": "BL2"}])
        details = P.commitment_breakdown({**self.item, "item_code": "A"}, "M", {"actual_qty": 15},
                                          commitments[("A", "M")], [], self.today, self.today)
        self.assertEqual(details["reserved_qty"], 13)
        self.assertEqual(sum(l["qty"] for l in details["lines"]), 13)
        group_line = next(l for l in details["lines"] if l["is_aggregate"])
        self.assertEqual(group_line["qty"], 3)
        self.assertIsNone(group_line["doctype"])
        self.assertIsNone(group_line["name"])
        self.assertEqual(len(group_line["references"]), 2)

    def test_system_manager_seul_est_refuse_avant_lecture(self):
        with patch.object(P.frappe, "session", SimpleNamespace(user="nonautorise@example.test")), \
             patch.object(P.frappe, "get_roles", return_value=["System Manager"]), \
             patch.object(P.frappe, "get_all") as read:
            with self.assertRaises(frappe.PermissionError):
                P.get_dashboard()
            # Frappe peut charger la traduction du refus à froid ; aucune donnée
            # de stock ou de catalogue ne doit être consultée avant l'autorisation.
            for call in read.call_args_list:
                self.assertEqual(call.args[0], "Translation")

    def test_transfert_protege_source_et_ne_devine_pas_son_minimum(self):
        destination = self.row(qty=0, avg=0, rule={"minimum_qty": 2, "target_qty": 10})
        source = P.calculate_row(self.item, "Hall", 8, 0, [], [],
                                 {"name": "rule", "minimum_qty": 2, "target_qty": 5}, self.today)
        warehouses = [{"name": "Magasin", "category": "Magasin"}, {"name": "Hall", "category": "Hall"}]
        with patch("customization_app.stock_entrepots.regle_trajet", return_value={"permis": True}):
            P._suggest_actions([destination, source], warehouses, [], {"TEST": self.item}, {}, "Magasin")
        self.assertEqual(destination["action"]["kind"], "transfer")
        self.assertEqual(destination["action"]["qty"], 3)
        destination = self.row(qty=0, avg=0, rule={"minimum_qty": 2, "target_qty": 10})
        source = P.calculate_row(self.item, "Hall", 8, 0, [], [], None, self.today)
        with patch("customization_app.stock_entrepots.regle_trajet", return_value={"permis": True}):
            P._suggest_actions([destination, source], warehouses, [], {"TEST": self.item}, {}, "Magasin")
        self.assertNotEqual(destination["action"]["kind"], "transfer")

    def test_hall_hors_affectation_garde_stock_sans_recommandation(self):
        row = P.calculate_row(self.item, "Hall", 2, 1, [], [], None, self.today)
        P.apply_assignment(row, "Hall", "Magasin")
        self.assertFalse(row["recommendation_eligible"])
        self.assertEqual(row["qty"], 2)
        self.assertEqual(row["avg_daily"], 1)
        self.assertEqual(row["suggested_purchase_qty"], 0)
        self.assertEqual(row["action"]["kind"], "none")
        self.assertEqual(row["assignment_sources"], [])
        self.assertEqual(row["assignment_label"], "Hors assortiment Hall")

    def test_hall_affecte_zero_attendu_sans_historique(self):
        expected = P.expected_item("Hall", "Hall", "Hall", False, False, 0, 0, 0, [])
        self.assertTrue(expected)
        row = P.calculate_row(self.item, "Hall", 0, 0, [], [], None, self.today, expected=expected)
        P.apply_assignment(row, "Hall", "Hall")
        self.assertTrue(row["recommendation_eligible"])
        self.assertEqual(row["assignment_sources"], ["sortie_principale"])
        self.assertEqual(row["status"], "rupture")
        self.assertFalse(P.expected_item("Magasin", "Magasin", "Magasin", False, False, 0, 0, 0, []))

    def test_regle_et_cible_hall_sont_des_affectations_explicites(self):
        for rule, target, source in ((True, False, "regle_pilotage"), (False, True, "stock_cible")):
            row = P.calculate_row(self.item, "Hall", 0, 0, [], [], None, self.today)
            P.apply_assignment(row, "Hall", "Magasin", has_rule=rule, has_target=target)
            self.assertTrue(row["recommendation_eligible"])
            self.assertIn(source, row["assignment_sources"])
            self.assertTrue(P.expected_item("Hall", "Magasin", "Hall", rule, target, 0, 0, 0, []))

    def test_demande_ponctuelle_hall_hors_assortiment_reste_a_controler(self):
        row = P.calculate_row(self.item, "Hall", 2, 0, [{"qty": 3, "date": self.today}], [], None, self.today)
        P.apply_assignment(row, "Hall", "Magasin")
        self.assertFalse(row["recommendation_eligible"])
        self.assertEqual(row["reserved_qty"], 3)
        self.assertEqual(row["available_qty"], -1)
        self.assertEqual(row["status"], "a_verifier")
        self.assertEqual(row["action"]["kind"], "none")
        self.assertEqual(row["suggested_purchase_qty"], 0)

    def test_article_desactive_hall_hors_assortiment_reste_anomalie(self):
        item = {**self.item, "disabled": True}
        row = P.calculate_row(item, "Hall", 2, 0, [], [], None, self.today)
        self.assertEqual(row["status"], "a_verifier")
        P.apply_assignment(row, "Hall", "Magasin")
        self.assertFalse(row["recommendation_eligible"])
        self.assertEqual(row["status"], "a_verifier")
        self.assertEqual(row["status_label"], "Article désactivé hors assortiment Hall")
        self.assertEqual(row["qty"], 2)
        self.assertEqual(row["suggested_purchase_qty"], 0)
        self.assertEqual(row["action"]["kind"], "none")

    def test_surplus_hall_hors_assortiment_reste_source_autorisee(self):
        destination = self.row(qty=0, avg=0, rule={"minimum_qty": 2, "target_qty": 10})
        source = P.calculate_row(self.item, "Hall", 8, 0, [{"qty": 2, "date": self.today}], [], None, self.today)
        P.apply_assignment(source, "Hall", "Magasin")
        warehouses = [{"name": "Magasin", "category": "Magasin"}, {"name": "Hall", "category": "Hall"}]
        with patch("customization_app.stock_entrepots.regle_trajet", return_value={"permis": True}):
            P._suggest_actions([destination, source], warehouses, [], {"TEST": self.item}, {}, "Magasin")
        self.assertEqual(destination["action"]["kind"], "transfer")
        self.assertEqual(destination["action"]["qty"], 6)
        self.assertEqual(source["action"]["kind"], "none")

    def test_photo_article_prioritaire_et_repli_modele_explicite(self):
        model = {"item_code": "MODELE", "image": "/files/modele.jpg"}
        variant = {"item_code": "VAR", "variant_of": "MODELE", "image": "/files/variante.jpg"}
        images = {"MODELE": model, "VAR": variant}
        direct = P.resolve_image(variant, images)
        self.assertEqual(direct, {"image": "/files/variante.jpg", "image_source": "article", "image_source_item": "VAR"})
        variant["image"] = None
        fallback = P.resolve_image(variant, images)
        self.assertEqual(fallback, {"image": "/files/modele.jpg", "image_source": "modele", "image_source_item": "MODELE"})
        self.assertIsNone(P.resolve_image({"item_code": "SANS", "variant_of": "INCONNU"}, images)["image"])

    def test_bundle_variante_utilise_lien_natif_attributs_ordonnes_et_photo_parent(self):
        item = {"item_code": "CODE-SANS-PREFIXE", "variant_of": "BASE"}
        parent = {"item_code": "BASE", "item_name": "Base stockée", "item_group": "Osmoseurs",
                  "has_variants": 1, "is_stock_item": 1, "disabled": 0, "image": "/files/base.jpg"}
        attributes = [
            {"parent": item["item_code"], "idx": 2, "attribute": "Configuration", "attribute_value": "5 stages"},
            {"parent": "AUTRE", "idx": 0, "attribute": "Ignoré", "attribute_value": "Autre variante"},
            {"parent": item["item_code"], "idx": 1, "attribute": "Membrane", "attribute_value": "75 GPD"},
        ]
        metadata = P.bundle_variant_metadata(item, {"BASE": parent}, attributes)
        self.assertEqual(metadata["variant_of"], "BASE")
        self.assertEqual(metadata["variant_attributes"], [{"attribute": "Membrane", "value": "75 GPD"},
                                                           {"attribute": "Configuration", "value": "5 stages"}])
        self.assertEqual(metadata["model"], {"item_code": "BASE", "item_name": "Base stockée", "item_group": "Osmoseurs",
                                              "image": "/files/base.jpg", "image_source": "article", "image_source_item": "BASE"})

    def test_bundle_autonome_ou_parent_invalide_ne_devine_pas_de_modele(self):
        valid = {"item_code": "AP-C+", "has_variants": 1, "disabled": 0}
        # Un code ressemblant à une variante n'est pas un lien variant_of.
        standalone = P.bundle_variant_metadata({"item_code": "AP-C+-AUTONOME"}, {"AP-C+": valid}, [])
        self.assertIsNone(standalone["variant_of"])
        self.assertIsNone(standalone["model"])
        self.assertEqual(standalone["variant_attributes"], [])
        for parents in ({}, {"AP-C+": {**valid, "has_variants": 0}}, {"AP-C+": {**valid, "disabled": 1}}):
            broken = P.bundle_variant_metadata({"item_code": "VAR", "variant_of": "AP-C+"}, parents, [])
            self.assertEqual(broken["variant_of"], "AP-C+")
            self.assertIsNone(broken["model"])

    def test_metadata_modele_ne_modifie_pas_capacite_ni_echange(self):
        item = {"item_code": "E-BASE-VAR", "variant_of": None}
        items = {"BASE": {"item_code": "BASE", "has_variants": 1, "disabled": 0}}
        components = [{"item_code": "ENTRANT", "required_qty": -1}, {"item_code": "SORTANT", "required_qty": 2}]
        original = deepcopy((item, items, components))
        before = P.bundle_capacity(components, {"ENTRANT": 0, "SORTANT": 7}, {"ENTRANT", "SORTANT"})
        metadata = P.bundle_variant_metadata(item, items, [])
        after = P.bundle_capacity(components, {"ENTRANT": 0, "SORTANT": 7}, {"ENTRANT", "SORTANT"})
        self.assertEqual(before, after)
        self.assertEqual(after["capacity"], 3)
        self.assertIsNone(metadata["model"])
        self.assertEqual((item, items, components), original)

    def test_detail_engagements_mixte_concilie_sources_et_protections(self):
        commitments = [
            {"name": "SO1", "detail": "L1", "source_detail": "L1", "qty": 2, "date": "2026-11-01", "kind": "sales_order"},
            {"name": "SO1", "detail": "L2", "source_detail": "L2", "qty": 3, "date": "2026-12-01", "kind": "sales_order"},
            {"name": "SO1", "detail": "L3", "source_detail": "P1", "qty": 4, "date": None, "kind": "bundle_component",
             "parent_item": "KIT", "parent_remaining_qty": 1, "parent_uom": "Pièce"},
            {"name": "BL1, BL2", "detail": None, "qty": 3, "kind": "delivery_note_extra", "group_key": "L1",
             "requested_qty": 5, "covered_qty": 2, "references": [{"doctype": "Delivery Note", "name": "BL1"}, {"doctype": "Delivery Note", "name": "BL2"}]},
        ]
        bin_row = {"actual_qty": 50, "reserved_qty_for_production": 5,
                   "reserved_qty_for_sub_contract": 6, "reserved_qty_for_production_plan": 7}
        returns = [{"item_code": "TEST", "warehouse": "M", "name": "SO-REPRISE", "qty": 100,
                    "date": "2026-11-01", "detail": "Reprise attendue"}]
        data = P.commitment_breakdown(self.item, "M", bin_row, commitments, returns, self.today, "2026-11-27 10:00:00")
        self.assertEqual(data["totals"], {"sales_orders": 9, "delivery_notes_uncovered": 3, "production": 5, "subcontract": 6, "production_plan": 7})
        self.assertEqual(data["reserved_qty"], 30)
        self.assertEqual(sum(l["qty"] for l in data["lines"]), data["reserved_qty"])
        self.assertEqual(data["available_qty"], 20)
        self.assertEqual(len([l for l in data["lines"] if l["name"] == "SO1"]), 3)
        self.assertEqual(len({l["key"] for l in data["lines"]}), len(data["lines"]))
        self.assertEqual(data["pending_returns"][0]["qty"], 100)
        for line in data["lines"]:
            if line["key"].startswith("protection:"):
                self.assertTrue(line["is_aggregate"])
                self.assertIsNone(line["doctype"])
                self.assertIsNone(line["name"])
                self.assertEqual(line["references"], [])
        component = next(l for l in data["lines"] if l["nature"] == "Composant d'ensemble")
        self.assertEqual(component["qty"], 4)
        self.assertIn("parent 1", component["detail"])
        self.assertTrue(next(l for l in data["lines"] if l["key"].endswith(":L1"))["overdue"])
        self.assertFalse(next(l for l in data["lines"] if l["key"].endswith(":L2"))["overdue"])

    def test_detail_zero_et_petites_quantites_concilies(self):
        empty = P.commitment_breakdown(self.item, "M", {}, [], [], self.today, self.today)
        self.assertEqual((empty["qty"], empty["reserved_qty"], empty["available_qty"]), (0, 0, 0))
        self.assertEqual(empty["lines"], [])
        small = P.commitment_breakdown(self.item, "M", {"actual_qty": 0, "reserved_qty_for_production": 0.000001}, [], [], self.today, self.today)
        self.assertEqual(small["reserved_qty"], 0.000001)
        self.assertEqual(sum(l["qty"] for l in small["lines"]), small["reserved_qty"])

    def test_detail_refuse_role_avant_lecture_metier(self):
        with patch.object(P.frappe, "session", SimpleNamespace(user="nonautorise@example.test")), \
             patch.object(P.frappe, "get_roles", return_value=["System Manager"]), \
             patch.object(P.frappe.db, "get_value") as read:
            with self.assertRaises(frappe.PermissionError):
                P.get_commitments("TEST", "M")
            # La traduction du message peut lire ses métadonnées ; aucune donnée métier.
            self.assertFalse(any(call.args and call.args[0] in ("Item", "Warehouse", "Bin", "Sales Order", "Delivery Note")
                                 for call in read.call_args_list))

    def test_detail_refuse_parametres_structures_avant_lecture(self):
        with patch.object(P, "_access"), patch.object(P.frappe.db, "get_value") as read:
            for code, warehouse in (({"name": ["like", "%"]}, "M"), ("TEST", ["in", "M"]), ("", "M"), ("TEST", " " * 2)):
                with self.assertRaises(frappe.ValidationError):
                    P.get_commitments(code, warehouse)
            # Une traduction chargée à froid peut lire ses métadonnées ; aucun
            # code article, entrepôt ou document métier ne doit être consulté.
            self.assertFalse(any(call.args and call.args[0] in ("Item", "Warehouse", "Bin", "Sales Order", "Delivery Note")
                                 for call in read.call_args_list))


    def test_seuil_historique_critique_sans_delai_invente(self):
        row = self.row(qty=10, avg=2, auto_days=14)
        self.assertEqual(row["historical_threshold_qty"], 28)
        self.assertEqual(row["status"], "critique")
        self.assertEqual(row["suggested_purchase_qty"], 18)
        self.assertIsNone(row["order_by"])
        self.assertIsNone(row["lead_time_days"])
        self.assertEqual(row["minimum_qty"], 0)
        self.assertEqual(self.row(qty=10, avg=0.001, auto_days=14)["status"], "ok")

    def test_historique_respecte_regle_et_absence_de_consommation(self):
        manual = self.row(qty=10, avg=2, auto_days=14, rule={"minimum_qty": 0, "target_qty": 0, "lead_time_days": 0})
        self.assertIsNone(manual["historical_threshold_qty"])
        self.assertNotEqual(manual["status"], "critique")
        for row in (self.row(qty=0, avg=0, auto_days=14), self.row(qty=10, avg=2, auto_days=14, legacy_minimum=2)):
            self.assertIsNone(row["historical_threshold_qty"])
        self.assertEqual(self.row(qty=-1, avg=2, auto_days=14)["suggested_purchase_qty"], 0)

    def test_besoin_historique_net_des_achats_ouverts(self):
        row = self.row(qty=10, avg=2, auto_days=14, receipts=[{"qty": 20, "date": "2026-11-01"}])
        self.assertEqual(row["suggested_purchase_qty"], 0)
        self.assertEqual(row["action"]["kind"], "check")
        row = self.row(qty=10, avg=2, auto_days=7, commitments=[{"qty": 3, "date": self.today}])
        self.assertEqual(row["available_qty"], 7)
        self.assertEqual(row["suggested_purchase_qty"], 7)

    def test_transfert_protege_le_seuil_historique_de_la_source(self):
        destination = self.row(qty=0, avg=1, auto_days=14)
        source = P.calculate_row(self.item, "Hall", 40, 2, [], [], None, self.today, auto_days=14)
        warehouses = [{"name": "Magasin", "category": "Magasin"}, {"name": "Hall", "category": "Hall"}]
        with patch("customization_app.stock_entrepots.regle_trajet", return_value={"permis": True}):
            P._suggest_actions([destination, source], warehouses, [], {"TEST": self.item}, {}, "Magasin")
        self.assertEqual(destination["action"]["kind"], "transfer")
        self.assertEqual(destination["action"]["qty"], 12)

    def test_arborescence_garde_les_parents_et_ordre_natif(self):
        groups = [
            {"name": "Racine", "parent_item_group": None, "lft": 1, "rgt": 8},
            {"name": "Parent", "parent_item_group": "Racine", "lft": 2, "rgt": 5},
            {"name": "Enfant", "parent_item_group": "Parent", "lft": 3, "rgt": 4},
            {"name": "Autre", "parent_item_group": "Racine", "lft": 6, "rgt": 7},
        ]
        tree = P.family_tree(list(reversed(groups)), {"Enfant"})
        self.assertEqual([g["name"] for g in tree], ["Racine", "Parent", "Enfant"])
        self.assertEqual([g["depth"] for g in tree], [0, 1, 2])
        self.assertEqual(tree[-1]["parent"], "Parent")

    def test_cohorte_2026_inclut_premier_janvier_selon_date_commande(self):
        pair = ("TEST", "M")
        commitments = {pair: [
            {"name": "SO-ANCIENNE", "qty": 185, "order_date": "2025-12-31", "date": "2026-06-01"},
            {"name": "SO-LIMITE", "qty": 2, "order_date": "2026-01-01", "date": "2026-01-02"},
            {"name": "SO-RECENTE", "qty": 3, "order_date": "2026-05-11", "date": "2026-05-12"},
        ]}
        recent, excluded, recent_returns, excluded_returns = P.split_commitment_period(commitments, [])
        self.assertEqual(P.COMMITMENTS_SINCE, "2026-01-01")
        self.assertEqual([c["name"] for c in recent[pair]], ["SO-LIMITE", "SO-RECENTE"])
        self.assertEqual([c["name"] for c in excluded[pair]], ["SO-ANCIENNE"])
        self.assertEqual(sum(c["qty"] for c in recent[pair]), 5)
        self.assertEqual(sum(c["qty"] for c in excluded[pair]), 185)
        self.assertEqual(recent_returns, [])
        self.assertEqual(excluded_returns, [])

    def test_cohorte_classe_reprises_sans_modifier_sources_ni_physique(self):
        pair = ("TEST", "M")
        commitments = {pair: [
            {"name": "SO-2024", "qty": 185, "order_date": "2024-03-14", "date": "2026-01-01"},
            {"name": "SO-2026", "qty": 2, "order_date": "2026-05-11", "date": "2026-05-11"},
        ]}
        returns = [
            {"item_code": "TEST", "warehouse": "M", "name": "RET-ANCIEN", "qty": 8, "order_date": "2025-12-31"},
            {"item_code": "TEST", "warehouse": "M", "name": "RET-RECENT", "qty": 1, "order_date": "2026-01-01"},
        ]
        original = deepcopy((commitments, returns))
        recent, excluded, recent_returns, excluded_returns = P.split_commitment_period(commitments, returns)
        self.assertEqual((commitments, returns), original)
        self.assertEqual([r["name"] for r in recent_returns], ["RET-RECENT"])
        self.assertEqual([r["name"] for r in excluded_returns], ["RET-ANCIEN"])
        self.assertEqual(sum(c["qty"] for c in excluded[pair]), 185)
        before = self.row(qty=0, avg=0, commitments=commitments[pair])
        after = self.row(qty=0, avg=0, commitments=recent[pair])
        self.assertEqual(before["qty"], after["qty"])
        self.assertEqual(before["available_qty"], -187)
        self.assertEqual(after["available_qty"], -2)

    def test_commande_partiellement_livree_garde_reliquat_dans_cohorte(self):
        order_line = frappe._dict(name="SO-2026", detail="SOI", item_code="TEST", warehouse="M",
            qty=6, stock_qty=6, uom="Pièce", delivered_qty=4, returned_qty=0,
            date="2026-06-01", order_date="2026-01-01", transaction_date="2026-01-01")
        with patch.object(P.frappe.db, "get_single_value", return_value=0), \
             patch.object(P.frappe.db, "sql", side_effect=[[order_line], []]):
            all_commitments, missing, returns = P._commitments("Company", {"TEST"}, {"TEST": "M"}, {"M"})
        recent, excluded, recent_returns, excluded_returns = P.split_commitment_period(all_commitments, returns)
        self.assertEqual(sum(c["qty"] for c in recent[("TEST", "M")]), 2)
        self.assertEqual(recent[("TEST", "M")][0]["order_date"], "2026-01-01")
        self.assertFalse(excluded.get(("TEST", "M")))
        self.assertEqual(missing, [])
        self.assertEqual(recent_returns, [])
        self.assertEqual(excluded_returns, [])

    def test_cohorte_sans_date_commande_n_est_pas_incluse_par_echeance(self):
        pair = ("TEST", "M")
        source = {pair: [{"name": "SO-SANS-DATE", "qty": 3, "order_date": None, "date": "2026-12-01"}]}
        recent, excluded, _, _ = P.split_commitment_period(source, [])
        self.assertFalse(recent.get(pair))
        self.assertEqual(sum(c["qty"] for c in excluded[pair]), 3)

    def test_bl_recent_ne_reintroduit_pas_ancienne_commande_ni_composants(self):
        def doc(**values):
            return frappe._dict(values)
        direct = [
            doc(name="OLD", parent="BL1", item_code="A", stock_qty=10, warehouse="M", so_detail="SOI-OLD", against_sales_order="SO-OLD"),
            doc(name="NEW", parent="BL2", item_code="A", stock_qty=4, warehouse="M", so_detail="SOI-NEW", against_sales_order="SO-NEW"),
            doc(name="FREE", parent="BL3", item_code="B", stock_qty=2, warehouse="M", so_detail=None, against_sales_order=None),
            doc(name="UNKNOWN", parent="BL4", item_code="C", stock_qty=7, warehouse="M", so_detail="SOI-MISSING", against_sales_order="SO-MISSING"),
            doc(name="KIT-OLD", parent="BL1", item_code="KIT", stock_qty=1, warehouse="M", so_detail="SOI-KIT-OLD", against_sales_order="SO-KIT-OLD"),
            doc(name="KIT-NEW", parent="BL2", item_code="KIT", stock_qty=1, warehouse="M", so_detail="SOI-KIT-NEW", against_sales_order="SO-KIT-NEW"),
        ]
        packed = [doc(parent_detail_docname="KIT-OLD", item_code="C", warehouse="M", qty=20),
                  doc(parent_detail_docname="KIT-NEW", item_code="D", warehouse="M", qty=5)]
        dates = [doc(name="OLD", order_date="2025-12-31"), doc(name="NEW", order_date="2026-01-01"),
                 doc(name="KIT-OLD", order_date="2025-12-31"), doc(name="KIT-NEW", order_date="2026-01-01")]
        def get_all(doctype, **kwargs):
            if doctype == "Delivery Note":
                self.assertEqual(kwargs["filters"]["posting_date"], [">=", "2026-01-01"])
                return ["BL1", "BL2", "BL3", "BL4"]
            return {"Delivery Note Item": direct, "Packed Item": packed}[doctype]
        commitments = defaultdict(list, {("A", "M"): [{"qty": 3, "detail": "SOI-NEW", "name": "SO-NEW"}],
                                         ("D", "M"): [{"qty": 5, "detail": "SOI-KIT-NEW", "name": "SO-KIT-NEW"}]})
        with patch.object(P.frappe, "get_all", side_effect=get_all), patch.object(P.frappe.db, "sql", return_value=dates):
            _, issues = P._pending_deliveries("Company", {"A", "B", "C", "D"}, {"M"}, commitments, since=P.COMMITMENTS_SINCE)
        self.assertEqual(sum(c["qty"] for c in commitments[("A", "M")]), 4)
        self.assertEqual(sum(c["qty"] for c in commitments[("B", "M")]), 2)
        self.assertEqual(sum(c["qty"] for c in commitments.get(("C", "M"), [])), 0)
        self.assertEqual(sum(c["qty"] for c in commitments[("D", "M")]), 5)
        self.assertEqual(len(issues), 2)


class TestPilotageIntegration(unittest.TestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        frappe.db.savepoint("pilotage_stock_test")

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="pilotage_stock_test")

    def test_dashboard_scope_et_reservations_natives(self):
        data = P.get_dashboard(90)
        self.assertTrue(data["rows"])
        parents = set(frappe.get_all("Product Bundle", filters={"disabled": 0}, pluck="new_item_code"))
        self.assertFalse(parents & {r["item_code"] for r in data["rows"]})
        for row in data["rows"]:
            self.assertAlmostEqual(row["available_qty"], row["qty"] - row["reserved_qty"], places=5)
            if not row["lead_time_days"]:
                self.assertIsNone(row["order_by"])
            native = frappe.db.get_value("Bin", {"item_code": row["item_code"], "warehouse": row["warehouse"]},
                ["reserved_qty", "reserved_qty_for_production", "reserved_qty_for_sub_contract", "reserved_qty_for_production_plan"])
            if native:
                # Les reprises d'échange SO négatives sont déduites par Bin ;
                # elles ne sont pas reçues, donc le pilotage ne les rend pas libres.
                # Bin garde toutes les années : retirer les engagements antérieurs
                # et neutraliser leurs reprises permet de retrouver la cohorte 2026.
                expected = (sum(float(v or 0) for v in native) + row.get("pending_returns_qty", 0)
                            + row.get("excluded_returns_qty", 0) + row.get("uncovered_delivery_qty", 0)
                            - row.get("excluded_commitment_qty", 0))
                self.assertAlmostEqual(row["reserved_qty"], max(expected, 0), places=4)
        for b in data["bundles"]:
            self.assertEqual(len(b["by_warehouse"]), len(data["warehouses"]))
            self.assertNotIn("total_capacity", b)

    def test_regle_zero_sans_bin_version_et_refus_valeurs_invalides(self):
        from customization_app.stock_entrepots import magasin
        warehouse = magasin()
        candidates = frappe.db.sql_list("""select i.name from tabItem i where i.is_stock_item=1
            and i.disabled=0 and i.has_variants=0
            and not exists(select 1 from `tabProduct Bundle` p where p.new_item_code=i.name and p.disabled=0)
            and not exists(select 1 from `tabBin` b where b.item_code=i.name and b.warehouse=%s)
            and not exists(select 1 from `tabRegle Pilotage Stock` r where r.item_code=i.name and r.warehouse=%s)
            limit 1""", (warehouse, warehouse))
        if not candidates:
            self.skipTest("Aucun article actif sans Bin disponible pour la fixture.")
        code = candidates[0]
        result = P.save_rule(code, warehouse, 2, 10, 5, 1)
        row = next(r for r in P.get_dashboard()["rows"] if r["item_code"] == code and r["warehouse"] == warehouse)
        self.assertEqual(row["qty"], 0)
        self.assertEqual(row["status"], "rupture")
        self.assertEqual(row["rule_name"], result["name"])
        with self.assertRaises(frappe.TimestampMismatchError):
            P.save_rule(code, warehouse, 2, 12, 5, 1)
        new = P.save_rule(code, warehouse, 2, 12, 5, 1, modified=result["modified"])
        with self.assertRaises(frappe.TimestampMismatchError):
            P.save_rule(code, warehouse, 2, 13, 5, 1, modified=result["modified"])
        for bad in ("NaN", "xxx", -2, 1.2):
            with self.assertRaises(frappe.ValidationError):
                P.save_rule(code, warehouse, 2, 12, bad, 1, modified=new["modified"])

    def test_periode_refusee(self):
        with self.assertRaises(frappe.ValidationError):
            P.get_dashboard(31)
        with self.assertRaises(frappe.ValidationError):
            P.get_dashboard(alert_days=0)

    def test_hall_affectations_images_et_impact_des_composants(self):
        data = P.get_dashboard()
        scope = data["meta"]["scope_info"]
        hall = scope["hall_warehouse"]
        if not hall:
            self.skipTest("Aucun Hall configuré.")
        defaults = set(frappe.get_all("Item Default", filters={"default_warehouse": hall, "parenttype": "Item"}, pluck="parent"))
        rules = set(frappe.get_all(P.RULE, filters={"warehouse": hall}, pluck="item_code"))
        targets = set(frappe.db.sql_list("""select l.item_code from `tabStock Cible Ligne` l
            join `tabStock Cible` c on c.name=l.parent where l.parenttype='Stock Cible' and c.entrepot=%s""", hall))
        usage = defaultdict(set)
        for bundle in data["bundles"]:
            self.assertIn("image", bundle)
            for component in bundle["components"]:
                self.assertIn("image_source", component)
                if component["required_qty"] > 0:
                    usage[component["item_code"]].add(bundle["item_code"])
        assigned = 0
        for row in data["rows"]:
            self.assertIn("image_source_item", row)
            self.assertEqual(row["bundle_usage_count"], len(usage[row["item_code"]]))
            if row["warehouse"] != hall:
                continue
            eligible = row["item_code"] in defaults | rules | targets
            self.assertEqual(row["recommendation_eligible"], eligible)
            if eligible and not row["disabled"]:
                assigned += 1
            if not eligible:
                self.assertIsNone(row["historical_threshold_qty"])
                self.assertEqual(row["suggested_purchase_qty"], 0)
                self.assertEqual(row["action"]["kind"], "none")
                self.assertIsNone(row["order_by"])
        self.assertEqual(scope["hall_assigned_count"], assigned)
        for purchase in data["purchases"]:
            self.assertIn("image", purchase)

    def test_detail_engagements_reels_reconcilie_dashboard(self):
        data = P.get_dashboard()
        sample = next((r for r in data["rows"] if r["item_code"] == "Acc009-A" and r["warehouse"] == "Magasins - A&S"), None)
        if not sample:
            sample = next(r for r in data["rows"] if r["reserved_qty"] > 0)
        with patch.object(P, "get_dashboard", side_effect=AssertionError("Le détail ne doit pas recharger le dashboard")):
            details = P.get_commitments(sample["item_code"], sample["warehouse"])
        for field in ("qty", "reserved_qty", "available_qty"):
            self.assertAlmostEqual(details[field], sample[field], places=6)
        self.assertEqual(details["commitments_since"], P.COMMITMENTS_SINCE)
        self.assertAlmostEqual(details["excluded_qty"], sample["excluded_commitment_qty"], places=6)
        self.assertAlmostEqual(sum(l["qty"] for l in details["excluded_lines"]), details["excluded_qty"], places=6)
        self.assertAlmostEqual(sum(l["qty"] for l in details["lines"]), details["reserved_qty"], places=6)
        self.assertAlmostEqual(details["qty"] - details["reserved_qty"], details["available_qty"], places=6)
        self.assertNotIn("customer", details)
        self.assertNotIn("amount", details)
        diagnostic = next((r for r in data["rows"] if r["disabled"]), None)
        if diagnostic:
            disabled_details = P.get_commitments(diagnostic["item_code"], diagnostic["warehouse"])
            self.assertEqual(disabled_details["qty"], diagnostic["qty"])

    def test_detail_refuse_article_inexistant_et_entrepot_exclu(self):
        with patch.object(P, "_commitments") as read:
            with self.assertRaises(frappe.DoesNotExistError):
                P.get_commitments("Acc009-A' OR '1'='1", "Magasins - A&S")
            read.assert_not_called()
        from customization_app.stock_entrepots import entrepots, categorie
        blocked = next((w["name"] for w in entrepots() if categorie(w["name"]) == "Articles défectueux"), None)
        code = frappe.db.get_value("Item", {"is_stock_item": 1, "disabled": 0}, "name")
        if blocked and code:
            with patch.object(P, "_commitments") as read:
                with self.assertRaises(frappe.ValidationError):
                    P.get_commitments(code, blocked)
                read.assert_not_called()

    def test_modele_reellement_stocke_est_physique_et_parametrable(self):
        from customization_app.stock_entrepots import magasin
        warehouse = magasin()
        code = frappe.db.get_value("Item", {"is_stock_item": 1, "has_variants": 1, "disabled": 0}, "name")
        if not code:
            self.skipTest("Aucune base modèle réellement stockée.")
        existing = frappe.db.get_value(P.RULE, {"item_code": code, "warehouse": warehouse}, ["name", "modified"], as_dict=True)
        result = P.save_rule(code, warehouse, 1, 5, 3, 1, modified=str(existing.modified) if existing else None)
        data = P.get_dashboard()
        row = next(r for r in data["rows"] if r["item_code"] == code and r["warehouse"] == warehouse)
        self.assertEqual(row["rule_name"], result["name"])
        self.assertTrue(row["is_template"])
        self.assertEqual(row["qty"], float(frappe.db.get_value("Bin", {"item_code": code, "warehouse": warehouse}, "actual_qty") or 0))
        self.assertGreater(data["meta"]["counts"]["stock_templates"], 0)

    def test_bundles_metadata_natives_en_lot_et_capacites_inchangees(self):
        with patch.object(P.frappe, "get_all", wraps=frappe.get_all) as reads:
            data = P.get_dashboard()
        attribute_reads = [call for call in reads.call_args_list if call.args and call.args[0] == "Item Variant Attribute"]
        self.assertEqual(len(attribute_reads), 1)
        self.assertEqual(attribute_reads[0].kwargs["filters"]["parenttype"], "Item")
        self.assertEqual(attribute_reads[0].kwargs["filters"]["parentfield"], "attributes")
        native = {i.item_code: i for i in frappe.get_all("Item", fields=["name as item_code", "item_name", "item_group",
                    "variant_of", "has_variants", "is_stock_item", "disabled", "image"])}
        definitions = set(frappe.get_all("Product Bundle", filters={"disabled": 0}, pluck="new_item_code"))
        physical = {code for code, item in native.items() if item.is_stock_item and code not in definitions}
        attributes = defaultdict(list)
        for row in frappe.get_all("Item Variant Attribute", filters={"parenttype": "Item", "parentfield": "attributes"},
                                  fields=["parent", "attribute", "attribute_value"], order_by="parent, idx"):
            attributes[row.parent].append({"attribute": row.attribute, "value": row.attribute_value})
        available = {(r["item_code"], r["warehouse"]): r["available_qty"] for r in data["rows"]}
        for bundle in data["bundles"]:
            item = native[bundle["item_code"]]
            self.assertEqual(bundle["variant_of"], item.variant_of or None)
            self.assertEqual(bundle["variant_attributes"], attributes[bundle["item_code"]])
            parent = native.get(item.variant_of)
            if parent and parent.has_variants and not parent.disabled:
                self.assertEqual(bundle["model"]["item_code"], item.variant_of)
                self.assertEqual(bundle["model"]["item_name"], parent.item_name)
                self.assertEqual(bundle["model"]["image"], P.resolve_image(parent, native)["image"])
            else:
                self.assertIsNone(bundle["model"])
            for warehouse in bundle["by_warehouse"]:
                expected = P.bundle_capacity(bundle["components"],
                    {c["item_code"]: available.get((c["item_code"], warehouse["warehouse"]), 0) for c in bundle["components"]},
                    physical, definitions)
                self.assertEqual({key: warehouse[key] for key in expected}, expected)
        base = native.get("AP-C+")
        if base and base.is_stock_item and not base.disabled:
            self.assertTrue(any(r["item_code"] == "AP-C+" for r in data["rows"]))
            self.assertFalse(any(b["item_code"] == "AP-C+" for b in data["bundles"]))
