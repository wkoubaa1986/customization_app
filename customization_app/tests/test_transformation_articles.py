"""Transformation d'articles : règles pures + une vraie écriture Reconditionnement (annulée par rollback)."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import transformation_articles as TA


class TestRegles(unittest.TestCase):
    def setUp(self):
        # Hors site, flt(x, 3) ne peut pas lire le mode d'arrondi et renvoie zéro.
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))

    def test_repartition_prorata(self):
        taux = TA.repartir_valeur(1218.1, [
            {"qty": 2, "taux_fixe": None, "taux_ref": 52.6},
            {"qty": 2, "taux_fixe": None, "taux_ref": 61.8},
            {"qty": 1, "taux_fixe": None, "taux_ref": 980.0},
        ])
        self.assertAlmostEqual(2 * taux[0] + 2 * taux[1] + taux[2], 1218.1, places=2)
        # même proportion que les taux de référence
        self.assertAlmostEqual(taux[0] / taux[1], 52.6 / 61.8, places=3)

    def test_taux_fixe_respecte(self):
        taux = TA.repartir_valeur(1218.1, [
            {"qty": 2, "taux_fixe": 52.6, "taux_ref": 52.6},
            {"qty": 2, "taux_fixe": 61.8, "taux_ref": 61.8},
            {"qty": 1, "taux_fixe": None, "taux_ref": 980.0},
        ])
        self.assertEqual(taux[:2], [52.6, 61.8])
        self.assertAlmostEqual(taux[2], 1218.1 - 2 * 52.6 - 2 * 61.8, places=2)

    def test_sans_reference_parts_egales_et_un_seul_obtenu(self):
        self.assertEqual(TA.repartir_valeur(300, [{"qty": 1, "taux_fixe": None, "taux_ref": 0},
                                                  {"qty": 2, "taux_fixe": None, "taux_ref": 0}]), [100.0, 100.0])
        self.assertEqual(TA.repartir_valeur(285, [{"qty": 1, "taux_fixe": None, "taux_ref": 999}]), [285.0])
        # tout fixé au-delà du total : les libres tombent à 0, jamais négatifs
        self.assertEqual(TA.repartir_valeur(100, [{"qty": 1, "taux_fixe": 150, "taux_ref": 1},
                                                  {"qty": 1, "taux_fixe": None, "taux_ref": 1}]), [150.0, 0.0])

    def test_article_nouveau_prend_le_reste_les_connus_gardent_leur_taux(self):
        """MAT-STE-2026-00171 : osmoseur jamais stocké (référence 0) + 2 coudes à 0,097 + raccord fixé
        à 6,279, pour 1 224,474 consommés. Avant : coudes à 609,097, osmoseur à 0."""
        taux = TA.repartir_valeur(1224.474, [
            {"qty": 1, "taux_fixe": None, "taux_ref": 0},
            {"qty": 2, "taux_fixe": None, "taux_ref": 0.097},
            {"qty": 1, "taux_fixe": 6.279, "taux_ref": 6.279},
        ])
        self.assertEqual(taux[1:], [0.097, 6.279])
        self.assertAlmostEqual(taux[0], 1224.474 - 2 * 0.097 - 6.279, places=3)
        # deux articles nouveaux : le reste à parts égales par unité
        taux = TA.repartir_valeur(100, [{"qty": 1, "taux_fixe": None, "taux_ref": 0},
                                        {"qty": 3, "taux_fixe": None, "taux_ref": 0},
                                        {"qty": 2, "taux_fixe": None, "taux_ref": 5}])
        self.assertEqual(taux, [22.5, 22.5, 5.0])
        # pas assez de valeur pour les lignes connues : prorata, l'inconnue au taux moyen connu
        taux = TA.repartir_valeur(10, [{"qty": 1, "taux_fixe": None, "taux_ref": 0},
                                       {"qty": 1, "taux_fixe": None, "taux_ref": 20}])
        self.assertEqual(taux, [5.0, 5.0])

    def test_reprise_de_l_ecriture_du_14_10(self):
        """Patch reprise_transformation_00171 : mêmes consommés, osmoseur libre vers Magasins,
        coudes et raccord à leur taux habituel."""
        import os
        from customization_app.patches import reprise_transformation_00171 as P
        rows = [{"item_code": "AP-BF-TDS-5-1200GPD", "qty": 1, "s_warehouse": "Hall - A&S", "t_warehouse": None},
                {"item_code": "Acc001-F", "qty": 2, "s_warehouse": "Hall - A&S", "t_warehouse": None},
                {"item_code": "AP-BF-TDS2-5-1500GPD", "qty": 1, "s_warehouse": None, "t_warehouse": "Hall - A&S"},
                {"item_code": "Acc001-B", "qty": 2, "s_warehouse": None, "t_warehouse": "Hall - A&S"},
                {"item_code": "Acc008-K", "qty": 1, "s_warehouse": None, "t_warehouse": "Hall - A&S"}]
        conso, obt = P.lignes_de_reprise(rows)
        self.assertEqual([(c["item_code"], c["qty"], c["warehouse"]) for c in conso],
                         [("AP-BF-TDS-5-1200GPD", 1.0, "Hall - A&S"), ("Acc001-F", 2.0, "Hall - A&S")])
        self.assertEqual(obt, [{"item_code": "AP-BF-TDS2-5-1500GPD", "qty": 1.0, "warehouse": "Magasins - A&S", "taux_fixe": None},
                               {"item_code": "Acc001-B", "qty": 2.0, "warehouse": "Hall - A&S", "taux_fixe": 0.097},
                               {"item_code": "Acc008-K", "qty": 1.0, "warehouse": "Hall - A&S", "taux_fixe": 0.001}])
        taux = TA.repartir_valeur(1224.474, [{"qty": o["qty"], "taux_fixe": o["taux_fixe"], "taux_ref": 5.416} for o in obt])
        self.assertEqual(taux, [round(1224.474 - 2 * 0.097 - 0.001, 3), 0.097, 0.001])
        self.assertEqual((P.DATE, P.HEURE), ("2026-10-14", "15:32:28"))
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(base, "patches.txt"), encoding="utf-8") as f:
            self.assertIn("customization_app.patches.reprise_transformation_00171", f.read())

    def test_alertes(self):
        self.assertEqual(TA.alertes_stock([{"item_code": "A", "qty": 2, "stock": 3}]), [])
        self.assertEqual(len(TA.alertes_stock([{"item_code": "A", "qty": 4, "stock": 3}])), 1)
        self.assertEqual(TA.ecart_taux(113.8, 46.6), 144.2)
        self.assertIsNone(TA.ecart_taux(10, 0))


class TestReferencesTransformation(unittest.TestCase):
    """Aperçu et validation, sans site. Les requêtes et l'écriture de stock sont simulées."""

    def setUp(self):
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(in_test=False), create=True))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(patch.object(TA, "_verifier_acces"))
        self.sorties = self.enterContext(patch.object(TA, "_sorties_principales", return_value={}))
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.sql.side_effect = self.lire
        self.nouveau = self.enterContext(patch.object(frappe, "new_doc"))
        self.bins, self.achats, self.prix = [], [], []
        self.conso = [{"item_code": "CONS", "qty": 1}]

    def lire(self, requete, params, as_dict):
        if "`tabBin`" in requete:
            return self.bins
        if "`tabPurchase Invoice Item`" in requete:
            return self.achats
        if "`tabItem Price`" in requete:
            return self.prix
        self.assertIn("`tabItem`", requete)
        # Le taux de la fiche ne doit jamais devenir la référence d'un obtenu.
        return [frappe._dict(name=c, stock_uom="Unité", taux_article=999) for c in params["codes"]]

    def stock(self, code, taux, qte=1, entrepot="M"):
        self.bins.append(frappe._dict(item_code=code, warehouse=entrepot, actual_qty=qte,
                                      valuation_rate=taux, stock_value=taux * qte))

    def test_00295_machine_prend_le_reste(self):
        self.stock("CONS", 1906.164)
        self.stock("M-400-B-FR", 21.941, 4)
        self.stock("PO-400", 46.897, 2, "Hall")
        obt = [{"item_code": "M-400-B-FR", "qty": 2}, {"item_code": "PO-400", "qty": 2},
               {"item_code": "AP-BF-TDS-5-1200GPD", "qty": 1}]
        sim = TA.simuler(self.conso, obt, "M")
        self.assertTrue(sim["valide"], sim["alertes"])
        self.assertEqual([(l["taux"], l["source_ref"]) for l in sim["obtenus"]],
                         [(21.941, "stock M"), (46.897, "moyenne"), (1768.488, "")])
        self.assertEqual(sim["ecart_valeur"], 0)
        self.assertEqual(self.db.sql.call_count, 4)
        self.sorties.assert_called_once()

    def test_00334_prorata_sur_achats_apres_inventaire_a_zero(self):
        self.stock("CONS", 474.827)
        self.stock("R-L", 22.611, 0)
        self.achats = [frappe._dict(item_code=c, facture="ACC-PINV-1", posting_date="2023-02-01",
                                    net_rate=t, conversion_factor=f)
                       for c, t, f in [("R-L", 147, 20), ("Ad-MB-30L", 766.966, 1)]]
        obt = [{"item_code": "R-L", "qty": 20}, {"item_code": "Ad-MB-30L", "qty": 1}]
        sim = TA.simuler(self.conso, obt, "M")
        self.assertTrue(sim["valide"], sim["alertes"])
        self.assertEqual([(l["taux_ref"], l["taux"]) for l in sim["obtenus"]],
                         [(7.35, 3.818), (766.966, 398.457)])
        self.assertEqual(sim["obtenus"][0]["source_ref"], "achat ACC-PINV-1 du 01/02/2023")
        self.assertEqual(sim["ecart_valeur"], 0.010)  # arrondi du taux au millime × 20 L
        self.assertEqual(self.db.sql.call_count, 3)

    def test_aucun_partage_aveugle_meme_en_validation_directe(self):
        self.stock("CONS", 150)
        self.prix = [frappe._dict(item_code="B", price_list_rate=20)]
        obt = [{"item_code": "A", "qty": 1}, {"item_code": "B", "qty": 1}, {"item_code": "C", "qty": 1}]
        sim = TA.simuler(self.conso, obt, "M")
        self.assertFalse(sim["valide"])
        self.assertIsNone(sim["total_obtenu"])
        self.assertIsNone(sim["obtenus"][0]["taux"])
        self.assertEqual(len(sim["alertes"]), 1)
        self.assertIn("1. A (M), 3. C (M)", sim["alertes"][0])
        with patch.object(frappe, "throw", side_effect=ValueError) as refus, self.assertRaises(ValueError):
            TA.valider(self.conso, obt, "M")
        refus.assert_called_once_with(sim["alertes"][0])
        self.nouveau.assert_not_called()
        # Le taux fixé précède l'inconnue, il ne décale pas les poids des lignes libres.
        obt[0]["taux_fixe"] = 30
        sim = TA.simuler(self.conso, obt, "M")
        self.assertTrue(sim["valide"], sim["alertes"])
        self.assertEqual([l["taux"] for l in sim["obtenus"]], [30, 20, 100])
        self.assertEqual(sim["obtenus"][1]["source_ref"], "Achat standard")

    def test_trois_inconnues_exigent_deux_taux_et_ignorent_les_references_du_navigateur(self):
        self.stock("CONS", 150)
        obt = [{"item_code": code, "qty": 1, "taux_ref": 99, "taux_fixe": "0.000"} for code in "ABC"]
        obt[0]["taux_fixe"] = 20
        sim = TA.simuler(self.conso, obt, "M")
        self.assertFalse(sim["valide"])
        self.assertIn("2. B (M), 3. C (M)", sim["alertes"][0])
        obt[1]["taux_fixe"] = 30
        sim = TA.simuler(self.conso, obt, "M")
        self.assertTrue(sim["valide"], sim["alertes"])
        self.assertEqual([l["taux"] for l in sim["obtenus"]], [20, 30, 100])

    def test_meme_article_deux_entrepots_reference_et_controle_par_ligne(self):
        self.stock("CONS", 200)
        self.stock("A", 10, entrepot="Hall")
        self.stock("A", 100)
        self.sorties.return_value = {"A": "Hall"}
        obt = [{"item_code": "A", "qty": 1, "taux_fixe": 100},
               {"item_code": "A", "qty": 1, "warehouse": "M"}]
        sim = TA.simuler(self.conso, obt, "M")
        self.assertEqual([l["taux_ref"] for l in sim["obtenus"]], [10, 100])
        self.assertFalse(sim["valide"])
        self.assertIn("stock Hall", sim["alertes"][0])
        self.assertEqual(self.db.sql.call_count, 2)

    def test_validation_reutilise_les_references_meme_apres_recalage(self):
        self.stock("CONS", 110)
        self.achats = [frappe._dict(item_code="A", facture="F", posting_date="2026-01-02",
                                    net_rate=20, conversion_factor=2)]
        obt = [{"item_code": "A", "qty": 1}, {"item_code": "B", "qty": 1}]
        doc = self.nouveau.return_value
        doc.items, doc.flags = [], frappe._dict()
        doc.update.side_effect = lambda champs: doc.__dict__.update(champs)
        doc.get.side_effect = lambda cle: getattr(doc, cle)
        doc.append.side_effect = lambda cle, l: doc.items.append(frappe._dict(l))

        def valider_ecriture():
            doc.items[0].basic_amount = 120  # coût réel du grand livre
            TA.repack.stock_entry_validate(doc)

        doc.insert.side_effect = doc.save.side_effect = doc.submit.side_effect = valider_ecriture
        with patch.object(TA, "_assurer_type_ecriture", return_value="Repack"):
            res = TA.valider(self.conso, obt, "M", posting_date="2026-01-02")
        self.assertEqual(res["total_obtenu"], 120)
        self.assertEqual([d.basic_rate for d in doc.items[1:]], [10, 110])
        self.assertEqual(self.db.sql.call_count, 4)  # stocks, articles, factures et liste, une fois chacun
        doc.submit.assert_called_once()


class TestEntrepotParLigne(unittest.TestCase):
    """Règles pures de l'entrepôt par ligne (demande du 20/10/2026)."""

    def test_resoudre_entrepot(self):
        self.assertEqual(TA.resoudre_entrepot({"warehouse": "Hall - A&S"}, "Magasins - A&S", "X"), "Hall - A&S")
        self.assertEqual(TA.resoudre_entrepot({}, "Magasins - A&S", "X"), "Magasins - A&S")
        self.assertEqual(TA.resoudre_entrepot({"warehouse": "  "}, "", "X"), "X")
        self.assertEqual(TA.resoudre_entrepot({"warehouse": None}, None, "X"), "X")

    def test_options_entrepot_sans_doublon_et_sans_perte(self):
        self.assertEqual(TA.options_entrepot(["Magasins - A&S", "Hall - A&S"], "Magasins - A&S", "Stock Hedi - A&S"),
                         ["Magasins - A&S", "Hall - A&S", "Stock Hedi - A&S"])
        self.assertEqual(TA.options_entrepot([], "X", None), ["X"])


class TestEcriture(unittest.TestCase):
    """Une vraie transformation sur le site, dans un savepoint : 2 unités d'un article
    en stock deviennent 1 unité d'un autre ; l'écriture est soumise puis tout est annulé."""

    def setUp(self):
        import frappe
        frappe.db.savepoint("transfo")
        frappe.set_user("Administrator")
        rows = frappe.db.sql("""
            SELECT b.item_code, b.actual_qty, b.valuation_rate FROM `tabBin` b
            JOIN `tabItem` i ON i.name = b.item_code AND i.is_stock_item = 1 AND i.disabled = 0
              AND i.has_batch_no = 0 AND i.has_serial_no = 0
            WHERE b.warehouse = %s AND b.actual_qty >= 2 AND b.valuation_rate > 0
            ORDER BY b.actual_qty DESC LIMIT 2
        """, (TA.MAGASIN_DEFAUT,), as_dict=True)
        if len(rows) < 2:
            self.skipTest("pas deux articles en stock dans le magasin par défaut")
        self.a, self.b = rows

    def tearDown(self):
        import frappe
        frappe.db.rollback(save_point="transfo")

    def test_simuler_puis_valider_puis_annuler(self):
        import frappe
        from frappe.utils import flt
        # Entrepôt fixé sur chaque ligne : sans cela, un article partirait de sa sortie principale.
        conso = [{"item_code": self.a.item_code, "qty": 2, "warehouse": TA.MAGASIN_DEFAUT}]
        obt = [{"item_code": self.b.item_code, "qty": 1, "warehouse": TA.MAGASIN_DEFAUT}]
        sim = TA.simuler(conso, obt, TA.MAGASIN_DEFAUT)
        self.assertTrue(sim["valide"], sim["alertes"])
        self.assertAlmostEqual(sim["total_consomme"], sim["total_obtenu"], places=2)
        self.assertAlmostEqual(sim["obtenus"][0]["taux"], 2 * flt(self.a.valuation_rate), places=1)
        # stock insuffisant → refus
        self.assertFalse(TA.simuler([{"item_code": self.a.item_code, "qty": flt(self.a.actual_qty) + 1, "warehouse": TA.MAGASIN_DEFAUT}], obt)["valide"])

        res = TA.valider(conso, obt, TA.MAGASIN_DEFAUT)
        se = frappe.get_doc("Stock Entry", res["name"])
        self.assertEqual((se.docstatus, se.purpose), (1, "Repack"))
        self.assertAlmostEqual(res["total_consomme"], res["total_obtenu"], places=2)
        qa = frappe.db.get_value("Bin", {"item_code": self.a.item_code, "warehouse": TA.MAGASIN_DEFAUT}, "actual_qty")
        qb = frappe.db.get_value("Bin", {"item_code": self.b.item_code, "warehouse": TA.MAGASIN_DEFAUT}, "actual_qty")
        self.assertAlmostEqual(flt(qa), flt(self.a.actual_qty) - 2, places=3)
        self.assertAlmostEqual(flt(qb), flt(self.b.actual_qty) + 1, places=3)
        hist = TA.historique(5)
        self.assertEqual(hist[0]["name"], res["name"])
        self.assertEqual([l["item_code"] for l in hist[0]["obtenus"]], [self.b.item_code])

        TA.annuler(res["name"])
        qa2 = frappe.db.get_value("Bin", {"item_code": self.a.item_code, "warehouse": TA.MAGASIN_DEFAUT}, "actual_qty")
        self.assertAlmostEqual(flt(qa2), flt(self.a.actual_qty), places=3)
        self.assertEqual(frappe.db.get_value("Stock Entry", res["name"], "docstatus"), 2)


    def test_entrepot_par_ligne_et_sortie_principale(self):
        """b entre dans le Hall (choisi sur la ligne) ; puis, sans choix, dans sa sortie principale."""
        import frappe
        from frappe.utils import flt
        hall = "Hall - A&S"
        if not frappe.db.exists("Warehouse", hall):
            self.skipTest("pas de Hall sur ce site")
        conso = [{"item_code": self.a.item_code, "qty": 2, "warehouse": TA.MAGASIN_DEFAUT}]
        obt = [{"item_code": self.b.item_code, "qty": 1, "warehouse": hall}]
        sim = TA.simuler(conso, obt, TA.MAGASIN_DEFAUT)
        self.assertEqual((sim["consommes"][0]["warehouse"], sim["obtenus"][0]["warehouse"]), (TA.MAGASIN_DEFAUT, hall))
        # même article des deux côtés mais entrepôts différents : permis (c'est un transfert valorisé)
        sim2 = TA.simuler([{"item_code": self.a.item_code, "qty": 1, "warehouse": TA.MAGASIN_DEFAUT}],
                          [{"item_code": self.a.item_code, "qty": 1, "warehouse": hall}])
        self.assertTrue(sim2["valide"], sim2["alertes"])
        qb0 = flt(frappe.db.get_value("Bin", {"item_code": self.b.item_code, "warehouse": hall}, "actual_qty"))
        res = TA.valider(conso, obt, TA.MAGASIN_DEFAUT)
        se = frappe.get_doc("Stock Entry", res["name"])
        self.assertEqual([(d.s_warehouse, d.t_warehouse) for d in se.items], [(TA.MAGASIN_DEFAUT, None), (None, hall)])
        self.assertAlmostEqual(flt(frappe.db.get_value("Bin", {"item_code": self.b.item_code, "warehouse": hall}, "actual_qty")), qb0 + 1, places=3)
        self.assertEqual(TA.historique(1)[0]["warehouse"], f"{hall}, {TA.MAGASIN_DEFAUT}")
        TA.annuler(res["name"])
        # sortie principale : l'article b réglé sur le Hall y va tout seul, et la recherche le montre
        from customization_app.zones_magasin import _societe
        item = frappe.get_doc("Item", self.b.item_code)
        ligne = next((d for d in item.item_defaults if d.company == _societe()), None)
        if ligne:
            ligne.default_warehouse = hall
        else:
            item.append("item_defaults", {"company": _societe(), "default_warehouse": hall})
        item.flags.ignore_permissions = True
        item.save()
        sim3 = TA.simuler(conso, [{"item_code": self.b.item_code, "qty": 1}], TA.MAGASIN_DEFAUT)
        self.assertEqual((sim3["obtenus"][0]["warehouse"], sim3["obtenus"][0]["sortie"]), (hall, hall))
        trouve = next((r for r in TA.rechercher(self.b.item_code, TA.MAGASIN_DEFAUT) if r["item_code"] == self.b.item_code), None)
        self.assertIsNotNone(trouve)
        self.assertEqual((trouve["warehouse"], trouve["sortie"]), (hall, hall))
        # le choix explicite de la ligne prime sur la sortie principale
        sim4 = TA.simuler(conso, [{"item_code": self.b.item_code, "qty": 1, "warehouse": TA.MAGASIN_DEFAUT}], TA.MAGASIN_DEFAUT)
        self.assertEqual(sim4["obtenus"][0]["warehouse"], TA.MAGASIN_DEFAUT)


class TestModeles(unittest.TestCase):
    """Modèle unitaire enregistré puis appliqué × N."""

    def test_multiplier(self):
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.assertEqual(TA.multiplier_lignes([{"item_code": "A", "qty": 1}, {"item_code": "B", "qty": 2.5, "warehouse": "Hall - A&S"}], 3),
                         [{"item_code": "A", "qty": 3.0, "warehouse": None}, {"item_code": "B", "qty": 7.5, "warehouse": "Hall - A&S"}])
        self.assertEqual(TA.multiplier_lignes([{"item_code": "A", "qty": 1}], 0), [{"item_code": "A", "qty": 1.0, "warehouse": None}])

    def test_enregistrer_puis_appliquer(self):
        import frappe
        frappe.db.savepoint("modele")
        try:
            a, b = frappe.get_all("Item", filters={"is_stock_item": 1, "disabled": 0}, pluck="name", limit=2)
            # saisi pour 2 applications → gardé pour 1
            nom = TA.enregistrer_modele("Essai modèle", [{"item_code": a, "qty": 4}], [{"item_code": b, "qty": 2}], facteur=2)
            m = next(x for x in TA.modeles() if x["name"] == nom)
            self.assertEqual((m["consommes"][0]["qty"], m["obtenus"][0]["qty"]), (2.0, 1.0))
            app = TA.appliquer_modele(nom, 3)
            self.assertEqual((app["consommes"][0]["qty"], app["obtenus"][0]["qty"]), (6.0, 3.0))
            # l'entrepôt d'une ligne est gardé par le modèle, l'absence aussi
            if frappe.db.exists("Warehouse", "Hall - A&S"):
                nom2 = TA.enregistrer_modele("Essai modèle Hall", [{"item_code": a, "qty": 1, "warehouse": "Hall - A&S"}], [{"item_code": b, "qty": 1}])
                app2 = TA.appliquer_modele(nom2, 2)
                self.assertEqual((app2["consommes"][0]["warehouse"], app2["obtenus"][0]["warehouse"]), ("Hall - A&S", None))
                TA.supprimer_modele(nom2)
            # même nom = remplacé, pas dupliqué
            TA.enregistrer_modele("Essai modèle", [{"item_code": a, "qty": 1}], [{"item_code": b, "qty": 1}])
            self.assertEqual(sum(1 for x in TA.modeles() if x["nom"] == "Essai modèle"), 1)
            TA.supprimer_modele(nom)
            self.assertFalse(any(x["name"] == nom for x in TA.modeles()))
        finally:
            frappe.db.rollback(save_point="modele")
