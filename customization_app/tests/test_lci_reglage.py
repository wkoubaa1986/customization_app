"""« 🔧 Régler » une Liste Commande Import avant ses commandes d'achat (lci_reglage.py, 09/12/2026).

Hors `bench run-tests` (qui vide tabItem Price sur le site de dev) : lancer avec le script de rollback, par exemple
    python run_tests.py customization_app.tests.test_lci_reglage
"""

import itertools
import unittest
from unittest import mock

import frappe

from customization_app import lci_reglage as G


class TestPur(unittest.TestCase):
    def test_norm_colle_nombre_et_unite(self):
        self.assertEqual(G.norm("UV lamp 6 W - 4pins"), "uv lamp 6w 4pins")
        self.assertEqual(G.norm("Lamp UV -6W"), "lamp uv 6w")
        self.assertEqual(G.norm("Réservoir acier 2,8 G"), "reservoir acier 28g")
        self.assertEqual(G.mots("Contrôleur osmoseur AR05-A, 24 V"), {"controleur", "osmoseur", "ar05", "24v"})

    def test_classer_le_premier_mot_compte(self):
        cands = [{"item_code": "AP-C+-EP-5", "item_name": "Osmoseur Domestique, compact+, avec pompe, ecoPurium"},
                 {"item_code": "C-TDS-A", "item_name": "Contrôleur osmoseur avec TDS - 24 V"},
                 {"item_code": "VT-5", "item_name": "Réservoir à pression vertical – 5 L"}]
        r = G.classer(["Contrôleur osmoseur Ecopurium AR05-A Compact+"], cands)
        self.assertEqual(r[0]["item_code"], "C-TDS-A")
        lampes = [{"item_code": "L-UV-16w", "item_name": "Lamp UV -16W"}, {"item_code": "L-UV-6w", "item_name": "Lamp UV -6W"}]
        self.assertEqual(G.classer(["UV lamp 6 W - 4pins"], lampes)[0]["item_code"], "L-UV-6w")
        self.assertEqual(G.classer(["Clé porte-filtre"], [{"item_code": "X", "item_name": "Membrane 75 GPD"}]), [])

    def test_code_suivant(self):
        self.assertEqual(G.code_suivant(["C-TDS-A", "C-TDS-B", "C-D-TDS-A"]), "C-TDS-C")
        self.assertEqual(G.code_suivant(["M-6", "M-16", "M-30-F"]), "M-17")
        self.assertEqual(G.code_suivant(["VT-5", "VT-12"], existants=["VT-5", "VT-12", "VT-13"]), "VT-14")
        self.assertIsNone(G.code_suivant(["ABC"]))
        self.assertEqual(G.nettoyer_code("  RT 2.8 G "), "RT-2.8-G")


class TestSurLeSite(unittest.TestCase):
    """Sur LCI-2026-00295 (sautée si elle manque) : IA remplacée, rien n'est gardé (rollback)."""

    LISTE = "LCI-2026-00295"

    def setUp(self):
        from customization_app.liste_commande_import import ALLOWED_USER

        if not frappe.db.exists("Liste Commande Import", self.LISTE) or not frappe.db.exists("User", ALLOWED_USER):
            self.skipTest("liste ou utilisateur absent")
        self.user = frappe.session.user
        frappe.db.savepoint("reglage")
        frappe.set_user(ALLOWED_USER)

    def tearDown(self):
        frappe.db.rollback(save_point="reglage")
        frappe.set_user(self.user)

    def _row(self, idx):
        return next(r for r in frappe.get_doc("Liste Commande Import", self.LISTE).articles if r.idx == idx)

    def _c(self, no):
        import customization_app.reception_conteneur as R

        return next(c for c in R.commandes_de_la_liste(self.LISTE)["conteneurs"] if c["no"] == no)

    def test_fenetre_du_conteneur_1(self):
        e = G.a_regler(self.LISTE, 1)
        par_idx = {c["idx"]: c for c in e["sans_article"]}
        if set(par_idx) != {15, 149}:
            self.skipTest("lignes libres de la liste changées")
        self.assertEqual(e["bloquants"], 2)
        self.assertEqual(par_idx[149]["suggestions"][0]["item_code"], "L-UV-6w")
        self.assertIn(90, [p["idx"] for p in e["sans_prix"]])
        self.assertTrue(any(o["code"] == "AP-M-AJ-7-MA-SM" and o["machine"] == "AP-M" for o in e["ensembles"]))
        self.assertEqual(G.compter(self.LISTE), G.a_regler(self.LISTE)["bloquants"])

    def test_rattacher_puis_creer(self):
        if self._row(149).item_code or self._row(15).item_code:
            self.skipTest("lignes libres de la liste changées")
        G.rattacher(self.LISTE, self._row(149).name, "L-UV-6w")
        r = self._row(149)
        self.assertEqual((r.item_code, r.item_name), ("L-UV-6w", "UV lamp 6 W - 4pins"))   # le nom de la liste reste
        self.assertEqual(self._c(1)["sans_article"], ["Réservoir acier 2,8 G compatible AR-05"])

        ligne = self._row(15)
        with self.assertRaises(frappe.ValidationError):                     # code déjà pris
            G.creer_article(self.LISTE, ligne.name, item_code="VT-5", item_group="Réservoirs pressurisés verticaux")
        G.creer_article(self.LISTE, ligne.name, item_code="VT-ESSAI-28G", item_name="Réservoir acier 2,8 G AR-05",
                        item_group="Réservoirs pressurisés verticaux", reference="VT-5")
        it = frappe.get_doc("Item", "VT-ESSAI-28G")
        self.assertEqual((it.is_purchase_item, it.is_stock_item, it.custom_sync_avec_woocommerce), (1, 1, 0))
        self.assertEqual([t.item_tax_template for t in it.taxes], [t.item_tax_template for t in frappe.get_doc("Item", "VT-5").taxes])
        self.assertEqual([d.default_warehouse for d in it.item_defaults],
                         [d.default_warehouse for d in frappe.get_doc("Item", "VT-5").item_defaults])
        self.assertEqual(it.image, ligne.image)
        self.assertAlmostEqual(it.custom_volume_m3, ligne.volume_unitaire_m3)
        self.assertEqual(self._row(15).item_code, "VT-ESSAI-28G")
        c1 = self._c(1)
        self.assertEqual((c1["sans_article"], c1["problemes"]), ([], []))   # le conteneur 1 peut être commandé
        self.assertEqual(G.a_regler(self.LISTE, 1)["bloquants"], 0)

    def test_variante_d_un_modele(self):
        from erpnext.controllers.item_variant import get_variant

        ligne = self._row(149)
        if ligne.item_code:
            self.skipTest("ligne 149 rattachée")
        existant = {"Marque de membrane": "ecoPurium", "Configuration de filtration": "Minérale + Alcaline 7 Stages",
                    "Système de mélange (eau osmosée/ eau filtrée)": "Sans mixage"}
        with self.assertRaises(frappe.ValidationError):                     # elle existe : on la choisit
            G.creer_article(self.LISTE, ligne.name, modele="AP-C", attributs=existant)
        valeurs = G.attributs_modele("AP-C")["attributs"]
        nouveau = next((dict(zip([a["attribute"] for a in valeurs], combi))
                        for combi in itertools.product(*[a["valeurs"] for a in valeurs])
                        if not get_variant("AP-C", dict(zip([a["attribute"] for a in valeurs], combi)))), None)
        if not nouveau:
            self.skipTest("toutes les variantes d'AP-C existent")
        r = G.creer_article(self.LISTE, ligne.name, modele="AP-C", attributs=nouveau)
        it = frappe.get_doc("Item", r["item_code"])
        self.assertEqual((it.variant_of, it.is_purchase_item, it.custom_sync_avec_woocommerce), ("AP-C", 1, 0))
        self.assertEqual(self._row(149).item_code, it.name)

    def test_osmoseur_avec_tous_ses_composants(self):
        from customization_app.reception_conteneur import compositions

        self.assertEqual([a for a, _q, _w in compositions(["AP-M-AJ-7-MA-SM"])[0]["AP-M-AJ-7-MA-SM"]], ["AP-M"])
        G.choix_ensemble("AP-M-AJ-7-MA-SM", "Tous les composants")
        compo = compositions(["AP-M-AJ-7-MA-SM"])[0]["AP-M-AJ-7-MA-SM"]
        self.assertEqual([a for a, _q, _w in compo][:2], ["AP-M", "Acc001-B"])
        self.assertEqual(len(compo), 6)
        e = next(o for o in G.a_regler(self.LISTE)["ensembles"] if o["code"] == "AP-M-AJ-7-MA-SM")
        self.assertEqual((e["choix"], e["effectif"]), ("Tous les composants", "composants"))
        G.choix_ensemble("AP-M-AJ-7-MA-SM", "")
        self.assertEqual(len(compositions(["AP-M-AJ-7-MA-SM"])[0]["AP-M-AJ-7-MA-SM"]), 1)

    def test_prix_gratuit_abandon(self):
        r8, r90 = self._row(8), self._row(90)
        if (r8.item_code, r90.item_code) != ("AP-C+-EP-7-MA-SM", "JT-PF") or r8.prix_fournisseur or r90.prix_fournisseur:
            self.skipTest("lignes sans prix changées")
        G.regler_prix(self.LISTE, r8.name, gratuit=1)
        c2 = self._c(2)
        self.assertEqual((c2["sans_prix"], c2["gratuites"]), (0, 1))
        G.regler_prix(self.LISTE, r90.name, prix="0.1")
        self.assertEqual(self._row(90).prix_fournisseur, 0.1)
        self.assertNotIn(90, [p["idx"] for p in G.a_regler(self.LISTE)["sans_prix"]])
        G.regler_prix(self.LISTE, r90.name, abandonner=1)
        self.assertEqual(self._row(90).decision, "Abandonné")

    def test_article_pas_d_achat(self):
        G.rattacher(self.LISTE, self._row(149).name, "L-UV-6w")
        frappe.db.set_value("Item", "L-UV-6w", "is_purchase_item", 0)
        a = G.a_regler(self.LISTE, 1)["articles"]
        self.assertEqual([(x["type"], x["article"]) for x in a], [("achat", "L-UV-6w")])
        G.regler_article("L-UV-6w", "achat")
        self.assertEqual(frappe.db.get_value("Item", "L-UV-6w", "is_purchase_item"), 1)
        self.assertEqual(G.a_regler(self.LISTE, 1)["articles"], [])

    def test_ia_et_code_propose(self):
        ligne = self._row(149)
        if ligne.item_code:
            self.skipTest("ligne 149 rattachée")
        with mock.patch("customization_app.liste_commande_import._chat_json",
                        return_value={"item_code": "L-UV-6w", "raison": "même lampe 6 W"}):
            self.assertEqual(G.suggerer_ia(self.LISTE, ligne.name)["item_code"], "L-UV-6w")
        with mock.patch("customization_app.liste_commande_import._chat_json", return_value={"item_code": "INVENTÉ-1"}):
            self.assertIsNone(G.suggerer_ia(self.LISTE, ligne.name)["item_code"])
        with mock.patch("customization_app.liste_commande_import._chat_json", return_value={"code": "VT-5"}):
            p = G.proposer_code("Réservoirs pressurisés verticaux", "Réservoir acier 2,8 G")
        self.assertTrue(p["code"] and not frappe.db.exists("Item", p["code"]))   # l'IA propose un code pris : la suite
        self.assertTrue(frappe.db.exists("Item", p["reference"]))

    def test_reserve_a_la_direction(self):
        frappe.set_user("Administrator")
        self.assertEqual(G.compter(self.LISTE), 0)                           # en silence
        with self.assertRaises(frappe.PermissionError):
            G.a_regler(self.LISTE)
