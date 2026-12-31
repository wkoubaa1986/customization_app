"""La série des numéros de facture repart à 1 chaque 1er janvier (décision du propriétaire, 17/12/2026).

2023, 2024 et 2025 étaient repartis à 1 ; 2026 avait continué (1024 → …) parce que l'ancien script avait
l'année 2025 écrite en dur, puis la numérotation de juillet avait fait de la continuité la règle (fenêtre
glissante de 12 mois). Une facture saisie le 04/01/2027 aurait pris 2817.

Tests purs : base simulée, aucune écriture.
"""
from __future__ import annotations

import datetime
import json
import os
import types
import unittest
from unittest import mock

import frappe
import frappe.utils

from customization_app import facturation_auto as FA
from customization_app import facturation_numbering as N

ICI = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(ICI)
D = datetime.date


def _lire(*chemin):
    with open(os.path.join(APP, *chemin), encoding="utf-8") as f:
        return f.read()


def _script_facturation_auto():
    with open(os.path.join(APP, "fixtures", "server_script.json"), encoding="utf-8") as f:
        return next(s["script"] for s in json.load(f) if s.get("name") == "Facturation Auto")


class _Base:
    """Base simulée pour compute_breakdown : numéros pris par année, paiements, ventes."""

    def __init__(self, numeros_par_annee):
        self.numeros_par_annee = numeros_par_annee
        self.appels_used, self.appels_pending, self.appels_ventes = [], [], []

    def used(self, since, include_draft=True, until=None):
        self.appels_used.append((since, until))
        return set(self.numeros_par_annee.get(since.year, ()))

    def pending(self, since, until=None):
        self.appels_pending.append((since, until))
        return []

    def ventes(self, jour):
        self.appels_ventes.append(jour)
        return 0.0

    def patcher(self):
        return mock.patch.multiple(N, used_invoice_numbers=self.used,
                                   eligible_pending_payments=self.pending,
                                   unbilled_delivered_sales=self.ventes)


class TestSaisieALaMain(unittest.TestCase):
    def test_premiere_facture_de_l_annee_prend_le_1(self):
        base = _Base({2026: range(1024, 2817)})
        with base.patcher():
            r = N.compute_breakdown(today="2027-01-04")
        self.assertEqual(r["next_numero"], 1)
        self.assertEqual(r["year"], 2027)
        self.assertEqual(base.appels_used, [(D(2027, 1, 1), D(2027, 12, 31))])

    def test_la_suivante_prend_le_2(self):
        base = _Base({2027: {1}})
        with base.patcher():
            self.assertEqual(N.compute_breakdown(today="2027-01-04")["next_numero"], 2)
        self.assertEqual(base.appels_pending, [(D(2027, 1, 1), D(2027, 12, 31))])

    def test_facture_du_31_12_saisie_en_janvier_reste_dans_la_serie_de_son_annee(self):
        base = _Base({2026: {2900, 2901, 2903}, 2027: {1, 2, 3}})
        with base.patcher():
            r = N.compute_breakdown(today="2027-01-05", posting_date="2026-12-31")
        self.assertEqual(r["year"], 2026)
        self.assertEqual(r["next_numero"], 2904)
        self.assertEqual(base.appels_used, [(D(2026, 1, 1), D(2026, 12, 31))])
        # Les PASSAGER estimés sont ceux du mois de la facture, pas de janvier.
        self.assertEqual(base.appels_ventes, [D(2026, 12, 31)])

    def test_dans_l_annee_rien_ne_change(self):
        base = _Base({2026: {2814, 2815, 2816}})
        with base.patcher():
            r = N.compute_breakdown(today="2026-12-17")
        self.assertEqual(r["next_numero"], 2817)
        self.assertEqual(base.appels_ventes, [D(2026, 12, 17)])

    def test_le_hook_passe_la_date_de_la_facture(self):
        doc = frappe._dict(posting_date="2026-12-31", custom_numero_facture=None, is_opening="No")
        with mock.patch.object(N, "compute_breakdown", return_value={"next_numero": 7}) as cb:
            N.set_numero_facture(doc)
        self.assertEqual(doc.custom_numero_facture, "7")
        self.assertEqual(cb.call_args.kwargs["posting_date"], "2026-12-31")


class _Facture:
    def __init__(self, posting_date, numero, avant=None, nouvelle=False):
        self.posting_date, self.custom_numero_facture, self.is_opening = posting_date, numero, "No"
        self._avant, self._nouvelle = avant, nouvelle

    def is_new(self):
        return self._nouvelle

    def get_doc_before_save(self):
        return self._avant

    def get(self, k):
        return getattr(self, k, None)


class TestBrouillonRedateAValidation(unittest.TestCase):
    """ERPNext redate à la validation une facture sans « Modifier la date » : brouillon du 31/12, validé le 02/01."""

    def _lancer(self, doc):
        faux = mock.MagicMock()
        faux._.side_effect = lambda m: m
        with mock.patch.object(N, "frappe", faux), \
                mock.patch.object(N, "compute_next_numero", return_value=1) as cnn:
            N.renumeroter_si_l_annee_change(doc)
        return cnn, faux

    def test_change_d_annee_change_de_serie(self):
        avant = frappe._dict(posting_date="2026-12-31", custom_numero_facture="2900")
        doc = _Facture("2027-01-02", "2900", avant)
        cnn, faux = self._lancer(doc)
        self.assertEqual(doc.custom_numero_facture, "1")
        cnn.assert_called_once_with(doc)
        faux.msgprint.assert_called_once()

    def test_meme_annee_rien_ne_bouge(self):
        avant = frappe._dict(posting_date="2026-12-30", custom_numero_facture="2900")
        doc = _Facture("2026-12-31", "2900", avant)
        cnn, _ = self._lancer(doc)
        self.assertEqual(doc.custom_numero_facture, "2900")
        cnn.assert_not_called()

    def test_numero_retouche_a_la_main_respecte(self):
        avant = frappe._dict(posting_date="2026-12-31", custom_numero_facture="2900")
        doc = _Facture("2027-01-02", "5", avant)
        cnn, _ = self._lancer(doc)
        self.assertEqual(doc.custom_numero_facture, "5")
        cnn.assert_not_called()

    def test_facture_neuve_ignoree(self):
        doc = _Facture("2027-01-02", "2900", None, nouvelle=True)
        cnn, _ = self._lancer(doc)
        self.assertEqual(doc.custom_numero_facture, "2900")
        cnn.assert_not_called()

    def test_cablage_avant_le_dernier_rempart(self):
        hooks = _lire("hooks.py")
        bloc = hooks[hooks.index('"Sales Invoice": {'):]
        bloc = bloc[:bloc.index("},")]
        self.assertLess(bloc.index("facturation_numbering.renumeroter_si_l_annee_change"),
                        bloc.index("facturation_numbering.refuser_numero_en_double"))


class TestScriptFacturationAuto(unittest.TestCase):
    def setUp(self):
        self.script = _script_facturation_auto()

    def _fonction(self, debut, fin, sql):
        ns = {"frappe": types.SimpleNamespace(utils=frappe.utils, db=types.SimpleNamespace(sql=sql))}
        exec(self.script[self.script.index(debut):self.script.index(fin)], ns)
        return ns

    def test_version(self):
        self.assertIn('SCRIPT_VERSION = "v11-sans-articles-rendus-2026-12-31"', self.script)

    def test_janvier_part_de_zero(self):
        def sql(*a, **k):
            raise AssertionError("décembre de l'année d'avant ne doit pas être lu")
        ns = self._fonction("def get_last_previous_month_fac_num(", "def get_current_month_invoice_rows(", sql)
        self.assertEqual(ns["get_last_previous_month_fac_num"]("2027-01-01"), 0)

    def test_fevrier_part_du_dernier_de_janvier(self):
        appels = []

        def sql(q, params, as_dict=False):
            appels.append(params)
            return [{"Fac_num": 92}]
        ns = self._fonction("def get_last_previous_month_fac_num(", "def get_current_month_invoice_rows(", sql)
        self.assertEqual(ns["get_last_previous_month_fac_num"]("2027-02-01"), 92)
        self.assertEqual([str(x) for x in appels[0]], ["2027-01-01", "2027-01-31"])

    def test_numeros_hors_mois_de_la_meme_annee_seulement(self):
        appels = []

        def sql(q, params, as_dict=False):
            appels.append((q, params))
            return [{"Fac_num": 40}]
        ns = self._fonction("def get_reserved_numbers_outside_month(", "# Rempli dans le traitement principal", sql)
        self.assertEqual(ns["get_reserved_numbers_outside_month"]("2027-01-01", 0), {40})
        q, params = appels[0]
        self.assertIn("YEAR(posting_date) = YEAR(%s)", q)
        self.assertEqual([str(p) for p in params], ["2027-01-01", "2027-01-31", "2027-01-01", "0"])


class TestBilanFacturationAuto(unittest.TestCase):
    def test_apres_decembre_pas_de_plafond(self):
        with mock.patch.object(FA.frappe, "db", mock.MagicMock()) as db:
            r = FA._enrich_next_month({"date_end": "2026-12-31"})
        db.sql.assert_not_called()
        self.assertIsNone(r["first_fac_num_next_month"])
        self.assertEqual(r["next_month_start"], "2027-01-01")

    def test_doublons_cherches_dans_l_annee(self):
        appels = []

        def sql(q, params, as_dict=False):
            appels.append((q, params))
            return [{"n": 3}] if "DISTINCT CAST" in q else [frappe._dict(ttc=0, ht=0)]
        faux_db = types.SimpleNamespace(sql=sql)
        with mock.patch.object(FA.frappe, "db", faux_db):
            r = FA._enrich_result({"date_start": "2027-01-01", "date_end": "2027-01-31", "created_invoices": [
                {"invoice": "SINV-1", "custom_numero_facture": "2"},
                {"invoice": "SINV-2", "custom_numero_facture": "3"},
            ]})
        q, params = next(a for a in appels if "DISTINCT CAST" in a[0])
        self.assertIn("YEAR(posting_date) = YEAR(%s)", q)
        self.assertEqual(params[:3], ["2027-01-01", 2, 3])
        self.assertEqual(r["duplicate_numbers"], [3])


class TestFacturationMensuelleComptesPro(unittest.TestCase):
    def test_numero_pris_cherche_dans_l_annee(self):
        s = _lire("scripts", "facturation_mensuelle.py")
        self.assertIn("annee_serie = frappe.utils.getdate(today).year", s)
        bloc = s[s.index('while frappe.db.exists("Sales Invoice", {'):]
        bloc = bloc[:bloc.index("}):")]
        self.assertIn('"posting_date": ["between", [debut_serie, fin_serie]]', bloc)
        compile(s, "facturation_mensuelle", "exec")

    def test_le_script_en_base_est_remis_a_jour(self):
        patches = _lire("patches.txt").splitlines()
        self.assertIn("customization_app.patches.versionner_cron_facturation_mensuelle #2026-12-17", patches)
        self.assertLess(patches.index("customization_app.patches.versionner_cron_facturation_mensuelle #2026-12-31"),
                        patches.index("customization_app.patches.versionner_cron_facturation_mensuelle #2026-12-31-181"))


if __name__ == "__main__":
    unittest.main()
