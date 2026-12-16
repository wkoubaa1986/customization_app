"""Commande, devis et formulaire, hors site et sans écriture."""

import unittest
from unittest.mock import patch

import frappe

from customization_app import marge_minimale as M

CONFIG = dict(actif=1, taux=15, base=M.BASE_PRIX, source_cout=M.SOURCE_MOYENNE, arrondi=0.5,
              ignorer_prix_zero=1, ignorer_web=1, groupes_exclus={"Services"})
PALIERS = [dict(min_qty=q, pct=p, regle=str(q), mixte=1, cumul="famille")
           for q, p in ((10, 5), (30, 10), (70, 15))]
TAXES = [dict(included_in_print_rate=1, rate=19, account_head="TVA")]


class Ligne(frappe._dict):
    meta = frappe._dict(has_field=lambda champ: True)

    def precision(self, champ):
        return 3

    def set(self, champ, valeur):
        self[champ] = valeur


def article(qte=30, **champs):
    valeurs = dict(name="L", item_code="P-E-1an-5", item_group="G", qty=qte, uom="U",
                   rate=29.7, price_list_rate=33, pricing_rules='["30"]')
    return Ligne({**valeurs, **champs})


class Document(frappe._dict):
    def __init__(self, *lignes, **champs):
        super().__init__(doctype="Sales Order", items=lignes, taxes=TAXES, selling_price_list="Compte Pro",
                         conversion_rate=1, docstatus=0)
        self.update(champs)
        self.calculate_taxes_and_totals()
        self.payment_schedule = [Ligne(payment_amount=self.grand_total, outstanding=self.grand_total)]

    def calculate_taxes_and_totals(self):
        self.grand_total = round(sum(l.qty * l.rate for l in self["items"]), 3)


class TestCommandeEtFormulaire(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("frappe.local.flags", frappe._dict(), create=True))
        self.enterContext(patch("frappe.get_system_settings", return_value="Banker's Rounding"))
        self.enterContext(patch.object(M, "reglage", return_value=CONFIG))
        self.alerte = self.enterContext(patch.object(M, "_prevenir"))
        self.cout = self.enterContext(patch.object(M, "cout_ligne", return_value=22.376))
        self.regles = self.enterContext(patch.object(M.tarifs, "paliers", return_value={"P-E-1an-5": PALIERS}))
        self.enterContext(patch.object(frappe, "has_permission", return_value=True))
        self.enterContext(patch.object(frappe, "get_doc", side_effect=lambda d: frappe._dict(d)))

    def test_commande_devis_formulaire_et_fiche(self):
        for dt in ("Sales Order", "Quotation"):
            for q, entree, attendu in [(5, 33, 33), (10, 31.35, 31.35), (30, 29.7, 31.35), (70, 28.05, 31.35)]:
                with self.subTest(dt=dt, q=q):
                    l = article(q, rate=entree, pricing_rules='["%d"]' % q if q >= 10 else "")
                    doc = Document(l, doctype=dt)
                    affichage = M.prix_affichables(l.item_code, "Compte Pro", 33, 19, 22.376, PALIERS, CONFIG)
                    palier, _ = M.palier_pour(affichage["paliers"], q, prix=33)
                    self.assertAlmostEqual(M.prix_palier(affichage["prix_ttc"], palier or {}), attendu)
                    self.assertEqual(M.plancher_ligne(dict(l, price_list="Compte Pro"), TAXES)["cible"], attendu)
                    self.assertEqual(M.planchers_commande(doc)["lignes"][0]["cible"], attendu)
                    self.assertEqual(l.rate, entree)
                    M.sales_order_validate(doc)
                    self.assertEqual(l.rate, attendu)
                    self.assertEqual(doc.grand_total, round(attendu * q, 3))
                    self.assertAlmostEqual(doc.payment_schedule[0].payment_amount, doc.grand_total)
                    self.assertEqual(bool(l.get(M.CHAMP_FLAG)), q >= 30)
                    if q >= 30:
                        self.assertEqual(l.discount_percentage, 5)
                        self.assertEqual(l[M.CHAMP_AVANT], entree)
                        self.assertEqual(l[M.CHAMP_POSE], 31.35)
                        self.assertIn("−5 %", l[M.CHAMP_MOTIF])
                        self.assertIn("−10 %" if q == 30 else "−15 %", l[M.CHAMP_MOTIF])
                        self.assertEqual(M.appliquer(doc), [])
                        self.assertEqual(l[M.CHAMP_AVANT], entree)

    def test_cumul_du_groupe_avant_filtrage_par_article(self):
        a, b = article(4), article(13, item_code="B", stock_qty=26, pricing_rules="", rate=33)
        self.regles.return_value["B"] = PALIERS
        self.cout.side_effect = lambda doc, l, src, **kw: 24 if l.item_code == "B" else 22.376
        doc = Document(a, b)
        self.assertEqual([x["cible"] for x in M.analyser(doc)], [31.35, 34])
        self.regles.assert_called_once()
        self.assertEqual(M.plancher_ligne(dict(a, price_list="Compte Pro", autres_lignes=[b]), TAXES)["cible"], 31.35)
        self.regles.return_value["B"] = [dict(p, cumul="autre") for p in PALIERS]
        self.assertEqual(M.analyser(doc)[0]["cible"], 33)
        self.regles.return_value["B"] = PALIERS
        self.regles.return_value[a.item_code] = [dict(p, mixte=0) for p in PALIERS]
        self.assertEqual(M.analyser(doc)[0]["cible"], 33)

    def test_aucun_palier_ou_remise_reservee(self):
        l = article()
        self.cout.return_value = 23
        M.appliquer(Document(l))
        self.assertEqual((l.rate, l.discount_percentage), (33, 0))
        self.assertIn("sans remise", l[M.CHAMP_MOTIF])
        self.cout.return_value = 22.376
        self.regles.return_value[l.item_code] = [dict(PALIERS[0], restrictions={"customer_group": "Autre"}), PALIERS[1]]
        self.assertEqual(M.analyser(Document(article()))[0]["cible"], 33)

    def test_promotion_des_une_unite_et_prix_fixe_erp(self):
        l = article(1, price_list_rate=29.7, pricing_rules="fixe")
        self.regles.return_value[l.item_code] = [dict(regle="fixe", fixe=29.7, min_qty=1),
                                                 dict(regle="promo", montant=1, min_qty=1)]
        with patch.object(M.tarifs, "prix_en_vigueur", return_value=[
                frappe._dict(item_code=l.item_code, uom="U", price_list_rate=33)]):
            M.appliquer(Document(l))
        self.assertEqual(l.rate, 32)
        self.assertEqual(l.margin_type, "Amount")

    def test_liste_insuffisante_ou_juste_au_dessus_du_seuil(self):
        l = article(item_code="P-P-400-L", price_list_rate=375, rate=337.5, item_tax_rate='{"TVA": 7}')
        self.cout.return_value = 350.009
        M.appliquer(Document(l, selling_price_list="Vente standard"))
        self.assertEqual((l.rate, l.discount_percentage, l.margin_rate_or_amount), (441, 0, 66))
        self.cout.return_value = 22.376
        l = article(rate=31.33, price_list_rate=31.33, pricing_rules="")
        self.assertEqual(M.appliquer(Document(l)), [])
        self.assertEqual(l.rate, 31.33)

    def test_pp_tous_les_paliers_passent(self):
        self.cout.return_value = 4
        self.regles.return_value["PP"] = [dict(min_qty=q, regle=str(q), pct=p)
                                          for q, p in [(10, 10), (30, 15), (70, 20)]]
        for q, prix in [(10, 9), (30, 8.5), (70, 8)]:
            l = article(q, item_code="PP", rate=prix, price_list_rate=10, pricing_rules=str(q))
            self.assertEqual(M.appliquer(Document(l, selling_price_list="Vente standard")), [])
            self.assertEqual(l.rate, prix)

    def test_prix_manuel_y_compris_apres_correction(self):
        for regles in ("", "[]", '["30"]'):
            l = article(rate=30, pricing_rules=regles)
            M.appliquer(Document(l))
            self.assertEqual(l.rate, 31.5)
            self.assertEqual(l[M.CHAMP_AVANT], 30)
        l = article()
        doc = Document(l)
        M.appliquer(doc)
        l.rate = 31.4
        M.appliquer(doc)
        self.assertEqual(l.rate, 31.5)
        self.assertEqual(l[M.CHAMP_AVANT], 31.4)

    def test_arrondi_du_prix_unitaire_et_trace_du_taux(self):
        l = article(price_list_rate=4.75, rate=4.275)
        doc = Document(l)
        self.cout.return_value = 3.2
        M.appliquer(doc)
        self.assertEqual((l.rate, doc.grand_total), (4.513, 135.39))
        self.assertIn("−5 %", l[M.CHAMP_MOTIF])
        self.assertEqual(M.appliquer(doc), [])
        for prix in (4.037, 4.038):
            l = article(100, price_list_rate=4.75, rate=prix, pricing_rules='["70"]')
            M.appliquer(Document(l))
            self.assertEqual(l.rate, 4.513)

    def test_baisse_de_cout_et_carte_apres_marge(self):
        l = article(rate=30.294, custom_prix_avant_carte=29.7, custom_prix_avec_carte=30.294)
        doc = Document(l, additional_discount_percentage=20)
        M.appliquer(doc)
        self.assertEqual((l.rate, l[M.CHAMP_AVANT]), (31.35, 29.7))
        self.cout.return_value = 20
        M.appliquer(doc)
        self.assertEqual(l.rate, 29.7)
        self.assertFalse(l[M.CHAMP_FLAG] or l[M.CHAMP_MOTIF])

    def test_retour_de_trente_a_dix_et_regle_retiree(self):
        l = article()
        doc = Document(l)
        M.appliquer(doc)
        l.qty, l.pricing_rules = 10, '["10"]'
        M.appliquer(doc)
        self.assertEqual(l.rate, 31.35)
        self.assertFalse(l[M.CHAMP_FLAG] or l[M.CHAMP_MOTIF])
        doc.ignore_pricing_rule = 1
        l.rate = 29
        M.appliquer(doc)
        self.assertEqual(l.rate, 31.5)

    def test_plancher_exonere_distinct_du_prix_conserve(self):
        with patch.object(M, "taux_tva_article", return_value=19):
            rep = M.plancher_ligne(article(rate=31), [dict(included_in_print_rate=0)])
        self.assertEqual(rep["cible"], 31)
        self.assertEqual(rep["plancher"], round(31.5 / 1.19, 3))

    def test_exceptions_et_exoneration(self):
        for doc in (Document(article(), woocommerce_id="42"), Document(article(is_free_item=1)),
                    Document(article(rate=0)), Document(article(item_group="Services"))):
            self.assertEqual(M.appliquer(doc), [])
        self.cout.assert_not_called()
        self.cout.return_value = 0
        self.assertEqual(M.appliquer(Document(article())), [])
        self.cout.return_value = 22.376
        with patch.object(M, "taux_tva_article", return_value=19):
            l = article(rate=25)
            M.appliquer(Document(l, taxes=[dict(included_in_print_rate=0)]))
            self.assertEqual(l.rate, round(31.5 / 1.19, 3))


class TestEnsemble(unittest.TestCase):
    def test_composants_du_formulaire_vides_ou_perimes_et_validation(self):
        l = article()
        doc = Document(l)
        composants = [frappe._dict(item_code="A", qty=2), frappe._dict(item_code="B", qty=1)]
        couts = {"A": 10, "B": 2.376}
        with patch.object(frappe, "get_cached_value", return_value=0), \
                patch("erpnext.stock.doctype.packed_item.packed_item.get_product_bundle_items", return_value=composants), \
                patch.object(M, "_cout_article", side_effect=lambda c, *args: couts[c]), \
                patch.object(M.tarifs, "paliers", return_value={l.item_code: PALIERS}):
            self.assertEqual(M.analyser(doc, CONFIG, formulaire=True)[0]["cible"], 31.35)
            doc.packed_items = [frappe._dict(p, parent_detail_docname=l.name, qty=p.qty * 10) for p in composants]
            self.assertEqual(M.analyser(doc, CONFIG, formulaire=True)[0]["cible"], 31.35)
            for p in doc.packed_items:
                p.qty *= 3
            self.assertEqual(M.analyser(doc, CONFIG)[0]["cible"], 31.35)
            couts["B"] = 0
            self.assertFalse(M.analyser(doc, CONFIG)[0]["eligible"])
            self.assertFalse(M.analyser(doc, CONFIG, formulaire=True)[0]["eligible"])
