"""Marge des tarifs, entièrement hors site."""

import unittest
from unittest.mock import patch

import frappe

from customization_app import marge_minimale as M, rapport_marge_affichage as R, tarifs_affichage as T


CONFIG = dict(actif=1, taux=15, base=M.BASE_PRIX, source_cout=M.SOURCE_MOYENNE, arrondi=0.5,
              groupes_exclus={"Services"})
PALIERS = [dict(min_qty=q, pct=p, regle=str(q), mixte=1) for q, p in ((10, 5), (30, 10), (70, 15))]


def calcul(prix=33, cout=22.376, paliers=PALIERS, r=CONFIG, **kw):
    return M.prix_affichables("A", "Pro", prix, 19, cout, paliers, r, **kw)


class TestAffichage(unittest.TestCase):
    def test_mixte_par_article_et_sans_modifier_la_regle(self):
        a = calcul()
        self.assertEqual(a["paliers"], PALIERS[:1])
        self.assertEqual([p["pct"] for p in a["caches"]], [10, 15])
        self.assertAlmostEqual(a["caches"][0]["marge"], 10.3, delta=0.1)
        self.assertEqual(calcul(cout=12)["paliers"], PALIERS)
        self.assertEqual(calcul(cout=23)["paliers"], [])
        self.assertEqual(a["prix_ttc"], 33)
        self.assertFalse(a["releve"])

    def test_exact_et_arrondi_seulement_si_insuffisant(self):
        p = [{"montant": 1.7}, {"montant": 1.70001}, {"fixe": 119}]
        self.assertEqual(calcul(120.7, 85, p)["paliers"], [p[0], p[2]])
        self.assertEqual(calcul(31.33)["prix_ttc"], 31.33)
        self.assertEqual(calcul(31.32)["prix_ttc"], 31.5)
        self.assertTrue(calcul(31.32)["releve"])
        self.assertEqual(calcul(31.32)["paliers"], [])

    def test_exceptions(self):
        for d in (calcul(cout=0), calcul(cout=None), calcul(prix=0), calcul(prix=None),
                  calcul(groupe="Services"), calcul(r={"actif": 0})):
            self.assertFalse(d["releve"])
            self.assertEqual(d["paliers"], PALIERS)
            self.assertFalse(d["caches"])

    def test_autre_base_et_autre_pas(self):
        r = dict(CONFIG, taux=20, base=M.BASE_COUT, arrondi=0.25)
        self.assertEqual(calcul(13, 10, r=r)["prix_ttc"], 14.5)
        self.assertEqual(calcul(14.28, 10, r=r)["prix_ttc"], 14.28)

    def test_ensemble_en_lot_et_source(self):
        def lignes(dt, **kw):
            if dt == "Item":
                return [frappe._dict(name=c, is_stock_item=c in "AB", stock_uom="U",
                                     valuation_rate=2, last_purchase_rate=3) for c in ("A", "B", "P", "S", "Q")]
            self.assertEqual(dt, "Bin")
            return [frappe._dict(item_code="B", actual_qty=q, stock_value=v) for q, v in [(1, 4), (3, 16), (-1, -8)]]
        composants = [frappe._dict(article=a, item_code=c, qty=q) for a, c, q in
                       [("P", "A", 2), ("P", "B", 3), ("Q", "B", 1), ("Q", "S", 1)]]
        with patch.object(M, "frappe") as f:
            f.db.sql.side_effect = [composants, [], composants, []]
            f.get_all.side_effect = lignes
            f.db.get_value.return_value = 10
            a = M.Affichage(["P", "Q"], CONFIG)
            self.assertEqual(a.cout("P"), 19)
            self.assertEqual(a.cout("A", "carton"), 20)
            self.assertEqual(a.cout("Q"), 0)
            self.assertEqual(a.prix("Q", "Pro", 1, 19, PALIERS)["paliers"], PALIERS)
            self.assertEqual(M.Affichage(["P", "Q"], dict(CONFIG, source_cout=M.SOURCE_ACHAT)).cout("P"), 15)

    def test_regles_groupe_parent_et_article_sans_doublon(self):
        with patch.object(T, "frappe") as f, patch.object(T, "today", return_value="2026-12-16"):
            f.db.sql.return_value = [
                frappe._dict(name="R", apply_on="Item Group", mixed_conditions=1, min_qty=10,
                             rate_or_discount="Discount Percentage", discount_percentage=5),
                frappe._dict(name="M", apply_on="Item Code", rate_or_discount="Discount Amount", discount_amount=1)]
            f.get_all.side_effect = [[frappe._dict(parent="M", item_code="A")],
                                     [frappe._dict(parent="R", item_group=g) for g in ("G", "F")], [("F", "G")]]
            regles = T.paliers([dict(item_code=c, item_group="F") for c in "AB"], "Pro")
            self.assertEqual([x["regle"] for x in regles["A"]], ["M", "R"])
            self.assertEqual(regles["A"][0]["montant"], 1)
            self.assertEqual(regles["B"][0]["mixte"], 1)
            self.assertEqual(regles["B"][0]["pct"], 5)


class TestRapport(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("frappe.local.flags", frappe._dict(), create=True))


    def test_refus_avant_lecture(self):
        with patch.object(R, "frappe") as f, patch.object(M, "reglage") as lire:
            f.get_roles.return_value = ["Sales User"]
            f.throw.side_effect = PermissionError
            with self.assertRaises(PermissionError):
                R.rapport()
            lire.assert_not_called()

    def test_deux_acces_et_diagnostic(self):
        a = M.Affichage([], CONFIG)
        a.couts = {"A": 22.376, "B": 30}
        lignes = [frappe._dict(item_code=c, price_list="Pro", price_list_rate=33, stock_uom="U") for c in "AB"]
        with patch.object(R, "frappe") as f, patch.object(M, "reglage", return_value=CONFIG), \
                patch.object(M, "Affichage", return_value=a), patch.object(T, "prix_en_vigueur", return_value=lignes), \
                patch.object(T, "taux_tva", return_value={}), patch.object(T, "paliers", return_value={"A": PALIERS}):
            f.get_all.return_value = ["B"]
            for utilisateur, roles in [(R.ALLOWED_USER, []), ("test", ["System Manager"])]:
                f.session.user = utilisateur
                f.get_roles.return_value = roles
                x, y = R.rapport()["listes"]["Pro"]
                self.assertFalse(x["prix_releve"] or x["sur_le_site"])
                self.assertEqual(len(x["paliers_caches"]), 2)
                self.assertTrue(y["prix_releve"] and y["sur_le_site"])
                self.assertEqual(y["plancher"], 42)
            f.db.set_value.assert_not_called()
            f.db.commit.assert_not_called()
