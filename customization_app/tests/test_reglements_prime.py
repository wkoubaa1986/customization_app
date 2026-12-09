"""Preuves de prime : conservation et absence de paiement/date inventés. Sans écritures DB."""
import unittest
from copy import deepcopy
from unittest.mock import patch

import frappe
from customization_app import reglements_prime as RP


ORDERS = {"SAL-ORD-2026-00001": {"customer": "C", "currency": "TND"},
          "SAL-ORD-2026-00002": {"customer": "C", "currency": "TND"}}
A, B = ORDERS


def mouvement(**kw):
    return dict({"doctype": "Payment Entry", "piece": "PE-1", "ligne": "REF-1", "client": "C",
                 "jour": "2026-04-02", "date_comptable": "2026-04-02", "creation": "2026-04-02", "devise": "TND",
                 "reference_doctype": "Sales Order", "reference_name": A, "mode": "Espèces",
                 "compte": "Espèces - A&S", "type": "especes", "montant": 300, "montant_piece": 900}, **kw)


class TestPreuvesPures(unittest.TestCase):
    def test_paiement_global_jamais_recopie_et_egalite_montant_pas_preuve(self):
        factures = {"SI": {"customer": "C", "commandes": [A, B]}}
        original = mouvement(reference_doctype="Sales Invoice", reference_name="SI", montant=900)
        r = RP.repartir(ORDERS, [original], factures)
        self.assertEqual(sum(sum(m["montant"] for m in e["reglements"]) for e in r.values()), 0)
        for c in ORDERS:
            self.assertEqual(r[c]["a_verifier"][0]["code"], "facture_multi_commandes")
            self.assertIsNone(r[c]["a_verifier"][0]["montant"])
            self.assertEqual(r[c]["a_verifier"][0]["preuves"][0]["montant_source"], 900)
        self.assertEqual(original["montant"], 900)

    def test_affectation_explicite_et_mentions_uniques(self):
        factures = {"SI": {"customer": "C", "commandes": [A, B]}}
        for selection in ({"source": A}, {"remarque": "Règlement " + A}):
            with self.subTest(selection=selection):
                m = mouvement(reference_doctype="Sales Invoice", reference_name="SI", montant=900, **selection)
                r = RP.repartir(ORDERS, [m], factures)
                self.assertEqual([x["montant"] for x in r[A]["reglements"]], [900])
                self.assertEqual(r[B]["reglements"], [])
        m["source"], m["remarque"] = None, A + " / " + B
        self.assertFalse(RP.repartir(ORDERS, [m], factures)[A]["fiable"])

    def test_reference_facture_unique_prime_sur_origine_globale_obsolete(self):
        f = {"SI": {"customer": "C", "commandes": [A]}}
        m = mouvement(reference_doctype="Sales Invoice", reference_name="SI")
        self.assertEqual(RP.repartir(ORDERS, [m], f)[A]["reglements"][0]["montant"], 300)
        m["source"] = B
        r = RP.repartir(ORDERS, [m], f)[A]
        self.assertEqual(r["reglements"][0]["montant"], 300)
        self.assertEqual(r["a_verifier"], [])

    def test_affectations_multiples_conservent_montant_piece(self):
        rows = [mouvement(montant=300), mouvement(ligne="REF-2", reference_name=B, montant=600)]
        r = RP.repartir(ORDERS, rows)
        self.assertEqual(sum(m["montant"] for c in r.values() for m in c["reglements"]), 900)
        rows[1]["montant"] = 601
        r = RP.repartir(ORDERS, rows)
        self.assertTrue(all(not c["reconnaissance_bloquee"] for c in r.values()))
        self.assertTrue(all(c["a_verifier"][0]["code"] == "affectations_excessives" for c in r.values()))
        self.assertTrue(all(not c["reglements"] for c in r.values()))

    def test_ligne_sql_en_double_ne_double_pas_reglement(self):
        m = mouvement()
        r = RP.repartir(ORDERS, [m, deepcopy(m)])
        self.assertEqual([x["montant"] for x in r[A]["reglements"]], [300])

    def test_ordre_des_preuves_et_diagnostics_reproductible(self):
        rows = [mouvement(piece="PE-2", jour=None), mouvement(piece="PE-1", montant=10),
                mouvement(piece="PE-3", jour="2026-03-01", montant=20),
                mouvement(piece="PE-4", devise="EUR")]
        e = [{"parent": A, "mode_of_payment": "Espèces", "payment_amount": 900},
             {"parent": A, "mode_of_payment": "Chèque", "payment_amount": 100}]
        self.assertEqual(RP.repartir(ORDERS, rows, echeanciers=e),
                         RP.repartir(dict(reversed(list(ORDERS.items()))), list(reversed(rows)), echeanciers=list(reversed(e))))

    def test_echeancier_ne_cree_ni_montant_ni_date(self):
        e = [{"parent": A, "mode_of_payment": "Espèces", "payment_amount": 900, "due_date": "2026-01-01"}]
        r = RP.repartir(ORDERS, [], echeanciers=e)[A]
        self.assertEqual(r["reglements"], [])
        self.assertEqual(r["a_verifier"][0]["code"], "echeancier_sans_preuve")
        r = RP.repartir(ORDERS, [mouvement()], echeanciers=e)[A]
        self.assertEqual(r["reglements"][0]["jour"], "2026-04-02")
        self.assertEqual(r["a_verifier"][0]["montant"], 600)
        self.assertFalse(r["reconnaissance_bloquee"])

    def test_echeancier_deja_couvert_pas_de_double_comptage(self):
        e = [{"parent": A, "mode_of_payment": "Espèces", "payment_amount": 300}]
        r = RP.repartir(ORDERS, [mouvement()], echeanciers=e)[A]
        self.assertTrue(r["fiable"])
        self.assertEqual(len(r["reglements"]), 1)

    def test_papier_portefeuille_recu_sans_attendre_date_echeance(self):
        self.assertEqual(RP._date_reception({"mode": "Chèque", "compte": "Chèques - A&S",
            "creation": "2026-03-30", "date_comptable": "2026-07-01", "date_piece": "2026-07-01"}), "2026-03-30")
        self.assertEqual(RP._date_reception({"mode": "Traite bancaire LC", "compte": "Traite Bancaire - A&S",
            "creation": "2026-03-30", "date_comptable": "2026-07-01", "date_piece": "2026-07-01"}), "2026-03-30")

    def test_depot_banque_conserve_date_reception_retrouvee(self):
        self.assertEqual(RP._date_reception({"mode": "Chèque", "compte": "Banque",
            "date_comptable": "2026-07-01", "date_piece": "2026-07-01", "creation": "2026-07-02",
            "date_reception": "2026-03-30"}), "2026-03-30")
        r = RP.repartir(ORDERS, [mouvement(type="papier", jour=None)])[A]
        self.assertEqual(r["reglements"], [])
        self.assertEqual(r["a_verifier"][0]["code"], "date_reception_inconnue")

    def test_regularisations_identifiees_ne_sont_pas_du_cash(self):
        rows = [mouvement(type="retenue_source", mode=RP.RETENUE),
                mouvement(doctype="Journal Entry", piece="JE", type="compensation", mode=None)]
        r = RP.repartir(ORDERS, rows)[A]
        self.assertEqual(r["reglements"], [])
        self.assertEqual([x["type"] for x in r["regularisations"]], ["compensation", "retenue_source"])

    def test_remboursement_bloque_sans_effacer_preuves(self):
        r = RP.repartir(ORDERS, [mouvement(), mouvement(piece="PAY", type="remboursement", montant=100)])[A]
        self.assertTrue(r["reconnaissance_bloquee"])
        self.assertEqual(r["reglements"][0]["montant"], 300)
        self.assertEqual(r["a_verifier"][0]["code"], "remboursement")

    def test_avoir_n_est_pas_un_second_paiement(self):
        r = RP.repartir(ORDERS, [mouvement(type="avoir", mode="Avoir client")])[A]
        self.assertFalse(r["reglements"] or r["regularisations"])
        self.assertEqual(r["a_verifier"][0]["code"], "avoir")

    def test_devise_client_et_montant_invalides(self):
        for kwargs, code in (({"devise": "EUR"}, "devise_incoherente"),
                             ({"client": "AUTRE"}, "client_incoherent"),
                             ({"montant": "NaN"}, "montant_invalide")):
            with self.subTest(code=code):
                r = RP.repartir(ORDERS, [mouvement(**kwargs)])[A]
                self.assertEqual(r["reglements"], [])
                self.assertEqual(r["a_verifier"][0]["code"], code)
        r = RP.repartir(ORDERS, [mouvement(reference_doctype="Sales Invoice", reference_name="SI")],
                        {"SI": {"customer": "AUTRE", "commandes": [A]}})[A]
        self.assertEqual(r["a_verifier"][0]["code"], "client_incoherent")


class TestLecteurSansEcriture(unittest.TestCase):
    def test_acompte_ancien_reste_lu_par_reference_sans_borne_date(self):
        def all_(dt, **kwargs):
            return [frappe._dict(name=A, **ORDERS[A])] if dt == "Sales Order" else []

        def sql(query, args=None, **kwargs):
            self.assertNotIn("posting_date >=", query)
            if "FROM `tabPayment Entry` pe" in query and "tr.custom_impaye_origine" not in query:
                self.assertIn("pr.parent=pe.name", query)
                self.assertEqual(set(args["commandes"]), {A})
                return [frappe._dict(mouvement(payment_type="Receive", montant_piece=300,
                        date_comptable="2022-03-15", jour="2022-03-15"))]
            return []

        with patch.object(frappe, "get_all", side_effect=all_), patch.object(frappe.db, "has_column", return_value=True), \
                patch.object(frappe.db, "sql", side_effect=sql):
            r = RP.lire([A], ["C"], "2025-01-01")[A]
        self.assertEqual(r["reglements"][0]["jour"], "2022-03-15")
        self.assertEqual(r["reglements"][0]["montant"], 300)

    def test_reception_et_regularisation_impaye_sans_compter_transfert_depot(self):
        def all_(dt, **kwargs):
            return [frappe._dict(name=A, **ORDERS[A])] if dt == "Sales Order" else []

        def sql(query, args=None, **kwargs):
            if "tr.custom_impaye_origine" in query:
                return [frappe._dict(mouvement(piece="RECUP", source_piece="IMPAYE", montant=200,
                        montant_piece=200, mode="Chèque", compte="Chèques - A&S", date_piece="2026-07-01"))]
            if "FROM `tabPayment Entry` pe" in query:
                return [frappe._dict(mouvement(payment_type="Receive", montant_piece=300))]
            return []

        with patch('customization_app.historique_reglements_prime.lire', return_value={}), \
                patch.object(frappe, "get_all", side_effect=all_), patch.object(frappe.db, "has_column", return_value=True), \
                patch.object(frappe.db, "sql", side_effect=sql) as read:
            r = RP.lire([A], ["C"], "2026-01-01")[A]
        self.assertEqual(sum(x["montant"] for x in r["reglements"]), 500)
        self.assertEqual(next(x for x in r["reglements"] if x["preuve"]["piece"] == "RECUP")["jour"], "2026-04-02")
        self.assertTrue(all(call.args[0].lstrip().startswith("SELECT") for call in read.call_args_list))

    def test_regularisation_impaye_partagee_ne_s_attribue_pas_a_la_selection(self):
        def all_(dt, **kwargs):
            return [frappe._dict(name=A, **ORDERS[A])] if dt == "Sales Order" else []

        def sql(query, args=None, **kwargs):
            if "tr.custom_impaye_origine" in query:
                return [frappe._dict(mouvement(piece="RECUP", source_piece="IMPAYE", montant=200,
                        montant_piece=200, reference_name=c)) for c in (A, B)]
            return []

        with patch.object(frappe, "get_all", side_effect=all_), patch.object(frappe.db, "has_column", return_value=True), \
                patch.object(frappe.db, "sql", side_effect=sql):
            r = RP.lire([A], ["C"], "2026-01-01")[A]
        self.assertEqual(r["reglements"], [])
        self.assertEqual(r["a_verifier"][0]["code"], "regularisation_impaye_multi_commandes")
        self.assertIsNone(r["a_verifier"][0]["montant"])

