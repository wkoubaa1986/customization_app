"""Valorisation et preuves de livraison, sans connexion ni écriture de base."""
import json
import unittest
from collections import defaultdict
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from customization_app import dette_livree_lecture as lecture
from customization_app import rapport_prime
from customization_app.dette_livree_moteur import ventiler_commande


def row(**kw):
    return frappe._dict(kw)


def document(name, total, **kw):
    return row(name=name, customer="CLIENT", company="A&S", currency="TND", jour="2026-11-01", base_grand_total=total,
               conversion_rate=1, **kw)


def item(name, net, **kw):
    return row(name=name, item_code=kw.pop("item_code", "ARTICLE"), base_net_amount=net,
               base_amount=net, **kw)


def tax(amount, detail=None, kind="On Net Total"):
    return row(charge_type=kind, base_tax_amount_after_discount_amount=amount,
               item_wise_tax_detail=json.dumps(detail or {}))


class ReaderTestCase(unittest.TestCase):
    def setUp(self):
        rounding = patch("frappe.get_system_settings", return_value="Banker's Rounding (legacy)")
        rounding.start()
        self.addCleanup(rounding.stop)


class TestValorisationLivraison(ReaderTestCase):
    def test_ttc_apres_remise_et_frais_fixes_isoles(self):
        ligne = item("L", 90)
        ligne.base_amount = 120  # Prix TTC avant remise, inutilisable ici.
        values, total, frais, errors = lecture._valoriser(document("BL", 109), [ligne],
            [tax(18, {"ARTICLE": [20, 18]}), tax(1, kind="Actual")])
        self.assertEqual((values, total, frais, errors), ({"L": 108}, 108, 1, []))

    def test_tva_article_partagee_entre_deux_lignes(self):
        values, total, _, errors = lecture._valoriser(document("BL", 119),
            [item("A", 40), item("B", 60)], [tax(19, {"ARTICLE": [19, 19]})])
        self.assertEqual(values, {"A": 47.6, "B": 71.4})
        self.assertEqual((total, errors), (119, []))

    def test_arrondis_conservent_exactement_le_total(self):
        values, total, _, errors = lecture._valoriser(document("BL", .004),
            [item("A", .001), item("B", .001), item("C", .001)],
            [tax(.001, {"ARTICLE": [19, .00057]})])
        self.assertAlmostEqual(sum(values.values()), total, places=9)
        self.assertEqual(errors, [])

    def test_taxe_ambigue_ne_devient_pas_une_repartition_inventee(self):
        for taxes in ([tax(19)], [tax(19, kind="On Previous Row Amount")]):
            values, _, _, errors = lecture._valoriser(document("BL", 119), [item("A", 100)], taxes)
            self.assertTrue(errors)
            self.assertEqual(values, {"A": 100})
        self.assertEqual(lecture._json('[]'), {})

    def test_devise_et_retour_conservent_le_signe(self):
        header = document("RETOUR", -120)
        header.conversion_rate = 2
        values, total, _, errors = lecture._valoriser(header, [item("A", -100)],
            [tax(-20, {"ARTICLE": [20, -10]})])
        self.assertEqual((values, total, errors), ({"A": -120}, -120, []))


class TestReglementFactureGroupee(ReaderTestCase):
    a, b, autre = ("SAL-ORD-2026-00001", "SAL-ORD-2026-00002", "SAL-ORD-2026-00003")

    def setUp(self):
        super().setUp()
        self.p = row(payment_type="Receive", party="CLIENT", company="A&S", paid_from_account_currency="TND",
                     remarks=f"Montant TND 12,300 pour Sales Order {self.a}\nAmount TND 8.200 allocated to Sales Order {self.b}")
        self.f = {f: document(f, 80) for f in ("F", "AUTRE")}
        self.orders = {"F": {self.a, self.b}, "AUTRE": {self.autre}}
        self.refs = [row(reference_doctype="Sales Invoice", reference_name=f, allocated_amount=m)
                     for f, m in (("F", 18.5), ("F", 2), ("AUTRE", 7))]
        self.fiables = dict.fromkeys(self.f, True)

    def parts(self):
        return lecture._parts_explicites_factures(self.p, self.refs, self.f, self.orders, self.fiables)

    def test_repere_les_parts_par_facture_meme_si_la_source_est_sur_une_autre_facture(self):
        self.p.custom_source_sales_order = self.autre
        parts = self.parts()
        self.assertEqual(list(parts), ["F"])
        self.assertEqual({c: float(m) for c, m in parts["F"].items()}, {self.a: 12.3, self.b: 8.2})
        self.p.custom_source_sales_order = self.a
        self.assertEqual(self.parts(), {})

    def test_ambiguite_commandes_sur_deux_factures_ou_reference_directe(self):
        self.orders["AUTRE"].add(self.b)
        self.assertEqual(self.parts(), {})
        self.orders["AUTRE"].remove(self.b)
        self.refs.append(row(reference_doctype="Sales Order", reference_name=self.b, allocated_amount=3))
        self.assertEqual(self.parts(), {})
        self.refs[-1].allocated_amount = 0
        self.assertEqual(float(self.parts()["F"][self.b]), 8.2)

    def test_sous_total_explicite_autre_facture_preserve_les_parts_par_commande(self):
        self.fiables["AUTRE"] = False
        self.assertEqual(self.parts(), {})
        self.p.remarks += "\nMontant TND 7 pour Sales Invoice AUTRE"
        self.assertEqual(float(self.parts()["F"][self.a]), 12.3)
        self.refs[-1].allocated_amount = 6.999
        self.assertEqual(self.parts(), {})

    def test_exige_montants_exacts_et_references_fiables(self):
        for objet, champ, valeur in ((self.p, "custom_remarks", 1), (self.p, "payment_type", "Pay"),
                                    (self.refs[0], "allocated_amount", 18.499), (self.refs[2], "allocated_amount", -7),
                                    (self.f["F"], "currency", "EUR"), (self.f["F"], "is_return", 1),
                                    (self.f["F"], "company", "AUTRE"), (self.f["F"], "customer", "AUTRE"),
                                    (self.fiables, "F", False)):
            with self.subTest(champ=champ), patch.dict(objet, {champ: valeur}):
                self.assertEqual(self.parts(), {})


class LectureFixture:
    """Documents fiscaux et requêtes de lecture contrôlés ; aucune méthode d'écriture."""
    def __init__(self):
        self.order = document("SO", 1000, per_delivered=100)
        self.order_items = [item("SO-L", 1000, qty=10, stock_qty=10, conversion_factor=1)]
        self.bl = document("BL", 400, is_return=0)
        self.bl_items = [item("BL-L", 400, qty=4, stock_qty=4, conversion_factor=1,
                              against_sales_order="SO", so_detail="SO-L")]
        self.payments = [row(name="D", party="CLIENT", company="A&S", payment_type="Receive", posting_date="2026-11-02",
                             paid_to="Dettes - A&S", paid_from="Clients", source_exchange_rate=1,
                             custom_source_sales_order="SO", reference_no="SO", mode_of_payment="Dettes"),
                         row(name="P", party="CLIENT", company="A&S", payment_type="Receive", posting_date="2026-10-25",
                             paid_to="Espèces - A&S", paid_from="Clients", source_exchange_rate=1,
                             custom_source_sales_order="SO", reference_no="SO", mode_of_payment="Espèces")]
        self.refs = [row(name="REF-D", parent="D", reference_doctype="Sales Order", reference_name="SO", allocated_amount=700),
                     row(name="REF-P", parent="P", reference_doctype="Sales Order", reference_name="SO", allocated_amount=300)]
        self.debts = {"SO": {"montant": 700}}
        self.components = {"SO": [{"piece": "D", "montant": 700, "nature": "Dettes", "jour": "2026-11-02"}]}
        self.missing = False
        self.invoices = ({}, {}, {})
        self.known_bls = {"BL", "BL-EXTERNE"}
        self.returns = {}
        self.return_items = {}
        self.order_taxes = []
        self.bl_taxes = defaultdict(list)
        self.journals = []

    def documents(self, kind, names):
        if kind == "Sales Order":
            return ({}, {}, {}) if self.missing else ({"SO": self.order}, {"SO": self.order_items}, {"SO": self.order_taxes})
        if kind == "Delivery Note":
            return {"BL": self.bl, **self.returns}, {"BL": self.bl_items, **self.return_items}, self.bl_taxes
        if kind == "Sales Invoice":
            return self.invoices
        raise AssertionError(kind)

    def sql(self, query, args=None, **kw):
        if "SELECT name, customer FROM `tabSales Order`" in query:
            return [("SO", "CLIENT")]
        if "FROM `tabPayment Entry` WHERE" in query:
            return self.payments
        if "FROM `tabPayment Entry Reference`" in query:
            return self.refs
        if "FROM `tabJournal Entry`" in query:
            return self.journals
        raise AssertionError(query)

    def sql_list(self, query, args=None):
        if "SELECT DISTINCT parent FROM `tabDelivery Note Item`" in query:
            return ["BL"]
        if "return_against IN" in query:
            return sorted(self.returns)
        if "SELECT name FROM `tabDelivery Note` WHERE name IN" in query:
            return sorted(self.known_bls & set(args[0]))
        raise AssertionError(query)

    def read(self):
        with ExitStack() as stack:
            stack.enter_context(patch.object(lecture, "_documents", side_effect=self.documents))
            stack.enter_context(patch.object(lecture, "charger_liens_factures", return_value=getattr(self, "liens", {})))
            stack.enter_context(patch.object(lecture.frappe, "db", SimpleNamespace(sql=self.sql, sql_list=self.sql_list), create=True))
            stack.enter_context(patch.object(rapport_prime, "_dettes_ouvertes", return_value=self.debts))
            stack.enter_context(patch.object(rapport_prime, "_pieces_dettes_ouvertes", return_value=self.components))
            return lecture.lire_commandes("SO", "2026-12-08")["SO"]


class TestLectureDetteLivree(ReaderTestCase):
    def test_timbre_sur_bl_integral_rattache_une_seule_fois_a_sa_date(self):
        fixture = LectureFixture()
        timbre = row(charge_type="Actual", base_tax_amount_after_discount_amount=1,
                     account_head="Timbre", description="Timbre fiscal")
        fixture.order_taxes = [timbre]
        fixture.bl_taxes["BL"] = [timbre.copy()]
        fixture.order.base_grand_total = fixture.bl.base_grand_total = 1001
        fixture.bl_items[0].base_amount = fixture.bl_items[0].base_net_amount = 1000
        fixture.bl_items[0].qty = fixture.bl_items[0].stock_qty = 10
        fixture.payments = fixture.payments[:1]
        fixture.debts["SO"]["montant"] = fixture.components["SO"][0]["montant"] = 1001
        source = fixture.read()
        v = ventiler_commande(source, "2026-12-10")
        self.assertEqual((source["total"], source["livraisons"][0]["montant"], source["frais_fixes"]), (1001, 1001, []))
        self.assertEqual((v["livree"], v["livree_non_datee"], v["a_rapprocher"]), (1001, 0, 0))
        self.assertEqual(v["rapprochement"]["frais_identifies"], 1)
        self.assertTrue(any("Timbre fiscal" in p["description"] for p in v["rapprochement"]["preuves"]))
        fixture.bl_taxes["BL"][0]["account_head"] = "Autre frais"
        self.assertEqual(fixture.read()["livraisons"][0]["montant"], 1000)

    def test_reliquat_refuse_si_societe_piece_dette_ou_couverture_incoherente(self):
        def scenario():
            fixture = LectureFixture()
            fixture.order.base_grand_total = 1001
            fixture.order_taxes = [row(charge_type="Actual", base_tax_amount_after_discount_amount=1,
                                       account_head="Timbre", description="Timbre")]
            fixture.bl.base_grand_total = fixture.bl_items[0].base_net_amount = 1000
            fixture.bl_items[0].qty = fixture.bl_items[0].stock_qty = 10
            fixture.payments[1].reference_no = "BL"
            fixture.refs[1].allocated_amount = 301
            return fixture

        baseline = ventiler_commande(scenario().read(), "2026-12-08")
        self.assertEqual((baseline["livree_non_datee"], baseline["a_rapprocher"]), (1, 0))
        for index in (0, 1):
            for company in ("AUTRE", "", None):
                with self.subTest(piece=index, company=company):
                    fixture = scenario()
                    fixture.payments[index].company = company
                    resultat = ventiler_commande(fixture.read(), "2026-12-08")
                    self.assertEqual((resultat["livree_non_datee"], resultat["a_rapprocher"]), (0, 1))
                    self.assertEqual(resultat["total"], baseline["total"])
                    self.assertEqual(resultat["livraisons"], baseline["livraisons"])
        fixture = scenario()
        fixture.payments[0].party = "AUTRE CLIENT"
        self.assertEqual(ventiler_commande(fixture.read(), "2026-12-08")["livree_non_datee"], 0)

    def test_societe_et_client_decriture_diverse_conserves_sans_devise_inventee(self):
        fixture = LectureFixture()
        fixture.journals = [row(piece="JE", company="AUTRE", jour="2026-11-02", voucher_type="Journal Entry",
                                ligne="JE-L", party="CLIENT", account="Clients", montant=5, dt="Sales Order", dn="SO")]
        couverture = next(p for p in fixture.read()["couvertures"] if p["piece"] == "JE")
        self.assertEqual((couverture["company"], couverture["client"], couverture["montant"]), ("AUTRE", "CLIENT", 5))
        self.assertNotIn("currency", couverture)  # credit-debit est déjà en devise société.

    def test_bl_rejete_conserve_pour_verification_des_droits(self):
        fixture = LectureFixture()
        fixture.bl.company = "AUTRE SOCIETE"
        source = fixture.read()
        self.assertEqual(source["livraisons"], [])
        self.assertIn({"doctype": "Delivery Note", "name": "BL"}, source["documents_consultes"])

    def test_bl_societe_devise_client_differents_ou_manquants_non_attribue(self):
        for champ, autres in (("customer", ("AUTRE", "", None)),
                              ("company", ("AUTRE", "", None)),
                              ("currency", ("EUR", "", None))):
            for valeur in autres:
                for explicite in (False, True):
                    with self.subTest(champ=champ, valeur=valeur, explicite=explicite):
                        fixture = LectureFixture()
                        fixture.bl[champ] = valeur
                        if not explicite:
                            fixture.bl_items[0].against_sales_order = None
                        source = fixture.read()
                        self.assertEqual(source["livraisons"], [])
                        self.assertEqual(source["preuves_rapprochement"], [])
                        self.assertFalse(source["fifo_fiable"])
                        self.assertEqual(ventiler_commande(source, "2026-12-08")["a_rapprocher"], 700)

    def test_identites_manquantes_des_deux_cotes_ne_prouvent_pas_un_lien(self):
        for champ in ("customer", "company", "currency"):
            with self.subTest(champ=champ):
                fixture = LectureFixture()
                fixture.bl[champ] = fixture.order[champ] = None
                source = fixture.read()
                self.assertEqual(source["livraisons"], [])
                self.assertFalse(source["fifo_fiable"])

    def test_retour_societe_devise_differentes_ou_manquantes_ne_diminue_pas_commande(self):
        for champ, autres in (("customer", ("AUTRE", "", None)),
                              ("company", ("AUTRE", "", None)),
                              ("currency", ("EUR", "", None))):
            for valeur in autres:
                with self.subTest(champ=champ, valeur=valeur):
                    fixture = LectureFixture()
                    retour = document("RETOUR", -100, is_return=1, return_against="BL")
                    retour[champ] = valeur
                    fixture.returns = {"RETOUR": retour}
                    fixture.return_items = {"RETOUR": [item("RETOUR-L", -100, qty=-1, stock_qty=-1,
                        conversion_factor=1, against_sales_order="SO", so_detail="SO-L", dn_detail="BL-L")]}
                    source = fixture.read()
                    self.assertEqual(source["total"], 1000)
                    self.assertEqual(source["livraisons"], [])
                    self.assertFalse(source["fifo_fiable"])
                    self.assertEqual(ventiler_commande(source, "2026-12-08")["a_rapprocher"], 700)

    def test_retour_meme_client_societe_devise_conserve_valorisation_native(self):
        fixture = LectureFixture()
        fixture.returns = {"RETOUR": document("RETOUR", -100, is_return=1, return_against="BL")}
        fixture.return_items = {"RETOUR": [item("RETOUR-L", -100, qty=-1, stock_qty=-1,
            conversion_factor=1, against_sales_order="SO", so_detail="SO-L", dn_detail="BL-L")]}
        source = fixture.read()
        self.assertEqual(source["total"], 900)
        self.assertEqual(source["livraisons"][0]["montant"], 300)
        self.assertEqual(source["montant_non_livre"], 600)

    def test_reference_native_retrouvee_utilisee_sans_modifier_facture(self):
        fixture = LectureFixture()
        ligne = item("SI-L", 400, delivery_note="BL")
        fixture.invoices = ({"SI": document("SI", 400)}, {"SI": [ligne]}, {})
        fixture.refs[0].reference_doctype = "Sales Invoice"
        fixture.refs[0].reference_name = "SI"
        preuve = {"facture": "SI", "ligne": "SI-L", "champ": "sales_order", "apres": "SO"}
        fixture.liens = {"lignes": {"SI-L": {"fiable": True, "sales_order": "SO", "so_detail": "SO-L",
                                                "delivery_note": "BL", "preuves": [preuve]}},
                         "factures_fiables": {"SI": True}}
        source = fixture.read()
        self.assertEqual(source["dettes"][0]["cibles"], ["BL"])
        self.assertEqual(source["preuves_rapprochement"], [preuve])
        self.assertEqual(source["factures"], ["SI"])
        self.assertIsNone(ligne.sales_order)
        self.assertIsNone(ligne.so_detail)

    def test_facture_partiellement_inconnue_ne_permet_pas_inference(self):
        fixture = LectureFixture()
        fixture.invoices = ({"SI": document("SI", 400)},
                            {"SI": [item("SI-L", 400, sales_order="SO", delivery_note="BL")]}, {})
        fixture.refs[0].reference_doctype = "Sales Invoice"
        fixture.refs[0].reference_name = "SI"
        fixture.liens = {"lignes": {"SI-L": {"fiable": True, "sales_order": "SO", "preuves": []}},
                         "factures_fiables": {"SI": False}}
        source = fixture.read()
        self.assertEqual(source["dettes"][0]["cibles"], ["facture_incoherente:SI"])
        self.assertEqual(ventiler_commande(source, "2026-12-08")["a_rapprocher"], 700)

    def test_acompte_deduit_une_fois_sur_quantites_reelles(self):
        data = LectureFixture().read()
        self.assertEqual(data["montant_non_livre"], 600)
        self.assertFalse(data["complet"], "Le pourcentage affiché 100 ne prouve pas les quantités livrées")
        self.assertEqual(sum(p["montant"] for p in data["couvertures"]), 300)
        result = ventiler_commande(data, "2026-12-08")
        self.assertEqual((result["total"], result["livree"], result["non_livree"]), (700, 100, 600))

    def test_cheque_devenu_impaye_ne_couvre_pas_aussi_la_commande(self):
        fixture = LectureFixture()
        fixture.payments[0].paid_to = "Chèques à encaisser - A&S"
        fixture.refs[0].allocated_amount = 1000
        data = fixture.read()
        self.assertEqual([x["piece"] for x in data["couvertures"]], ["P"])
        self.assertEqual(ventiler_commande(data, "2026-12-08")["livree"], 100)

    def test_reference_bl_externe_interdit_le_repli_bl_unique(self):
        fixture = LectureFixture()
        fixture.bl.base_grand_total = fixture.bl_items[0].base_net_amount = 1000
        fixture.bl_items[0].qty = fixture.bl_items[0].stock_qty = 10
        fixture.payments[0].reference_no = "BL-EXTERNE"
        data = fixture.read()
        self.assertTrue(data["complet"])
        self.assertEqual(data["dettes"][0]["cibles"], ["BL-EXTERNE"])
        self.assertEqual(ventiler_commande(data, "2026-12-08")["a_rapprocher"], 700)

    def test_paiement_reference_bl_externe_ne_devient_pas_fifo(self):
        fixture = LectureFixture()
        fixture.payments[1].reference_no = "BL-EXTERNE"
        data = fixture.read()
        self.assertEqual(data["couvertures"][0]["cibles"], ["BL-EXTERNE"])
        self.assertEqual(ventiler_commande(data, "2026-12-08")["a_rapprocher"], 700)

    def test_commande_absente_ou_annulee_conserve_toute_la_dette(self):
        fixture = LectureFixture()
        fixture.missing = True
        result = ventiler_commande(fixture.read(), "2026-12-08")
        self.assertEqual((result["total"], result["a_rapprocher"]), (700, 700))

    def test_ecart_de_composantes_conserve_le_solde_natif(self):
        fixture = LectureFixture()
        fixture.components["SO"][0]["montant"] = 600
        result = ventiler_commande(fixture.read(), "2026-12-08")
        self.assertEqual((result["total"], result["a_rapprocher"]), (700, 700))

    def test_facture_contradictoire_interdit_le_repli_bl_unique(self):
        fixture = LectureFixture()
        fixture.bl.base_grand_total = fixture.bl_items[0].base_net_amount = 1000
        fixture.bl_items[0].qty = fixture.bl_items[0].stock_qty = 10
        facture = document("SI", 1000)
        facture.customer = "AUTRE CLIENT"
        fixture.invoices = ({"SI": facture}, {"SI": [item("SI-L", 1000, sales_order="SO", delivery_note="BL")]}, {})
        fixture.refs[0].reference_doctype = "Sales Invoice"
        fixture.refs[0].reference_name = "SI"
        data = fixture.read()
        self.assertTrue(data["complet"])
        self.assertEqual(data["dettes"][0]["cibles"], ["facture_incoherente:SI"])
        self.assertEqual(ventiler_commande(data, "2026-12-08")["a_rapprocher"], 700)
