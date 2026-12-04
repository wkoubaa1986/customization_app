"""Trace d'une relance de paiement : sur quelles dettes, et la dette du jour (04/12/2026).

Tests purs : `python -m unittest customization_app.tests.test_relance_trace` dans le contexte du site.
"""
import unittest

from customization_app import relance_trace as RT


class TestNombre(unittest.TestCase):
    def test_format_francais(self):
        self.assertEqual(RT.nombre(5985.46), "5 985,460")
        self.assertEqual(RT.nombre(72), "72,000")
        self.assertEqual(RT.nombre(1234567.891), "1 234 567,891")
        self.assertEqual(RT.nombre(0), "0,000")


class TestDettesDuDetail(unittest.TestCase):
    DETAIL = [
        {"voucher_no": "ACC-PAY-1", "posting_date": "2026-10-06", "account_label": "Dettes", "debit": 72, "credit": 0,
         "restant_impaye": None, "references": [{"reference_doctype": "Sales Order", "reference_name": "SAL-ORD-1"},
                                                {"reference_doctype": "Sales Order", "reference_name": "SAL-ORD-1"}]},
        {"voucher_no": "ACC-PAY-2", "posting_date": "2026-10-20", "debit": 0, "credit": 72, "restant_impaye": None},   # un règlement
        {"voucher_no": "ACC-PAY-3", "posting_date": "2026-11-02", "account_label": "Chèques impayés", "debit": 500, "credit": 0,
         "restant_impaye": 120.5, "references": [{"reference_doctype": "Payment Entry", "reference_name": "ACC-PAY-0"}]},
        {"voucher_no": "ACC-PAY-4", "debit": 300, "credit": 0, "restant_impaye": 0},                                    # impayé soldé
    ]

    def test_seules_les_dettes_encore_dues(self):
        d = RT.dettes_du_detail(self.DETAIL)
        self.assertEqual([x["piece"] for x in d], ["ACC-PAY-1", "ACC-PAY-3"])
        self.assertEqual(d[0]["refs"], ["SAL-ORD-1"])              # la commande une seule fois
        self.assertEqual(d[1]["montant"], 120.5)                   # le RESTANT de l'impayé, pas son montant d'origine
        self.assertEqual(d[1]["refs"], [])                         # le paiement d'origine n'est pas une facture


class TestComposerLire(unittest.TestCase):
    DETTES = [{"piece": "ACC-PAY-1", "refs": ["SAL-ORD-1", "ACC-SINV-9"], "montant": 72.0},
              {"piece": "ACC-PAY-3", "refs": [], "montant": 1120.5}]

    def test_aller_retour(self):
        t = RT.composer("Téléphone", "il passera samedi", self.DETTES, 5985.46)
        self.assertEqual(t, "[RELANCE-PAIEMENT] | Téléphone | il passera samedi | Sur : ACC-PAY-1 (SAL-ORD-1, ACC-SINV-9) "
                            "72,000 ; ACC-PAY-3 1 120,500 | Dette ce jour : 5 985,460")
        r = RT.lire(t)
        self.assertEqual((r["type"], r["note"], r["total"]), ("Téléphone", "il passera samedi", 5985.46))
        self.assertEqual(r["dettes"], self.DETTES)

    def test_ancienne_trace_lue_comme_avant(self):
        r = RT.lire("[RELANCE-PAIEMENT] | Téléphone | LE CLIENT NE REPOND PAS")
        self.assertEqual(r, {"type": "Téléphone", "note": "LE CLIENT NE REPOND PAS", "dettes": [], "total": None})
        r = RT.lire("[RELANCE-PAIEMENT] | SMS | Envoyé au 29412198 — ACC-SINV-2026-01087")
        self.assertEqual((r["type"], r["note"], r["dettes"]), ("SMS", "Envoyé au 29412198 — ACC-SINV-2026-01087", []))

    def test_ancienne_note_avec_une_barre_gardee_entiere(self):
        self.assertEqual(RT.lire("[RELANCE-PAIEMENT] | Téléphone | rappeler lundi | ou mardi")["note"], "rappeler lundi | ou mardi")

    def test_sans_dette_composer_reste_l_ancien_format(self):
        self.assertEqual(RT.composer("SMS", "Envoyé au 98"), "[RELANCE-PAIEMENT] | SMS | Envoyé au 98")

    def test_aucune_dette_cochee_la_dette_du_jour_reste(self):
        t = RT.composer("Téléphone", "appel général", [], 300)
        self.assertEqual(t, "[RELANCE-PAIEMENT] | Téléphone | appel général | Dette ce jour : 300,000")
        self.assertEqual(RT.lire(t), {"type": "Téléphone", "note": "appel général", "dettes": [], "total": 300.0})

    def test_barre_tapee_dans_la_note_ne_casse_pas_la_trace(self):
        r = RT.lire(RT.composer("Téléphone", "promis | avant le 30", self.DETTES[:1], 72))
        self.assertEqual((r["note"], len(r["dettes"]), r["total"]), ("promis / avant le 30", 1, 72.0))

    def test_note_sur_plusieurs_lignes(self):
        r = RT.lire(RT.composer("Téléphone", "ligne 1\nligne 2", self.DETTES[:1], 72))
        self.assertEqual(r["note"], "ligne 1 ligne 2")


if __name__ == "__main__":
    unittest.main()
