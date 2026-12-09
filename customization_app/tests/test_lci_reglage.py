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


class TestCarton(unittest.TestCase):
    """Ce qu'on commande pour une unité : ensemble + ce que le fournisseur met en plus dans le carton (PUR)."""

    def test_composition_ligne(self):
        from customization_app.reception_conteneur import composition_ligne

        base = [("AP-M", 1, 96.6), ("M-75-AJ", 1, 10.6), ("Acc001-B", 4, 0.05)]
        adds = [([("M-75-AJ", 1, 10.6)], 1), ([("Rob-LC", 1, 9.9)], 1)]
        self.assertEqual(composition_ligne(base, adds),             # la membrane de l'ensemble n'est pas doublée
                         [("AP-M", 1, 96.6), ("M-75-AJ", 1, 10.6), ("Acc001-B", 4, 0.05), ("Rob-LC", 1, 9.9)])
        self.assertEqual(composition_ligne([("SP-M", 1, 55)], [([("M-80-V", 1, 14)], 2)]), [("SP-M", 1, 55), ("M-80-V", 2, 14)])
        pack = [("QF-PP", 1, 1.0), ("QF-UDF", 1, 1.2)]                  # un additionnel qui est un pack : ses pièces
        self.assertEqual(composition_ligne([("AP-C", 1, 50)], [(pack, 2)]), [("AP-C", 1, 50), ("QF-PP", 2, 1.0), ("QF-UDF", 2, 1.2)])
        self.assertEqual(composition_ligne([("X", 1, 1)]), [("X", 1, 1)])

    def test_sur_mesure_et_additionnels(self):
        from customization_app.reception_conteneur import adds_de, composition_sur_mesure

        self.assertEqual(composition_sur_mesure('[{"item_code": "AP-M", "qty": 1}, {"item_code": "AP-M", "qty": 1}, '
                                                '{"item_code": "F", "qty": 0}]'), [("AP-M", 2.0)])
        self.assertEqual(composition_sur_mesure("pas du json"), [])
        self.assertEqual(adds_de({"articles_additionnels": '[{"item_code": "M-80-V", "qty_par_pack": 0}, '
                                                           '{"item_name": "libre"}]'}), [("M-80-V", 1.0)])

    def test_meme_groupe(self):
        g = {"M-50-HF": "Membranes", "M-80-V": "Membranes", "AP-SM": "RO", "Rob-LC": "Robinets"}
        self.assertEqual(G.meme_groupe(["AP-SM", "M-50-HF"], ["M-80-V", "Rob-LC"], g),
                         [{"ensemble": "M-50-HF", "en_plus": "M-80-V", "groupe": "Membranes"}])
        self.assertEqual(G.meme_groupe(["M-80-V"], ["M-80-V"], g), [])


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
        self.assertTrue(any(c["item_code"] == "AP-M-AJ-7-MA-SM" and c["ensemble"]["machine"] == "AP-M" for c in e["commande"]))
        self.assertEqual(G.compter(self.LISTE), G.a_regler(self.LISTE)["bloquants"])

    def test_rattacher_puis_creer(self):
        if self._row(15).item_code:
            self.skipTest("ligne 15 rattachée")
        if not self._row(149).item_code:
            G.rattacher(self.LISTE, self._row(149).name, "L-UV-6w")
            r = self._row(149)
            self.assertEqual((r.item_code, r.item_name), ("L-UV-6w", "UV lamp 6 W - 4pins"))   # le nom de la liste reste
        self.assertEqual(self._c(1)["sans_article"], ["Réservoir acier 2,8 G compatible AR-05"])

        ligne = self._row(15)
        with self.assertRaises(frappe.ValidationError):                     # code déjà pris
            G.creer_article(self.LISTE, ligne.name, item_code="VT-5", item_group="Réservoirs pressurisés verticaux")
        marque = frappe.db.get_value("Brand", {}, "name")
        G.creer_article(self.LISTE, ligne.name, item_code="VT-ESSAI-28G", item_name="Réservoir acier 2,8 G AR-05",
                        item_group="Réservoirs pressurisés verticaux", reference="VT-5", brand=marque,
                        description="• Capacité : 2,8 G<br>• Acier")
        it = frappe.get_doc("Item", "VT-ESSAI-28G")
        self.assertEqual((it.brand, it.description), (marque, "• Capacité : 2,8 G<br>• Acier"))
        if it.meta.has_field("custom_generate_seo"):
            self.assertEqual(it.custom_generate_seo, 1)                        # textes du site à la mise en ligne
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

        G.choix_ensemble("AP-M-AJ-7-MA-SM", "")                              # réglé sur le dev : on repart du défaut
        self.assertEqual([a for a, _q, _w in compositions(["AP-M-AJ-7-MA-SM"])[0]["AP-M-AJ-7-MA-SM"]], ["AP-M"])
        G.choix_ensemble("AP-M-AJ-7-MA-SM", "Tous les composants")
        compo = compositions(["AP-M-AJ-7-MA-SM"])[0]["AP-M-AJ-7-MA-SM"]
        self.assertEqual([a for a, _q, _w in compo][:2], ["AP-M", "Acc001-B"])
        self.assertEqual(len(compo), 6)
        e = next(c["ensemble"] for c in G.a_regler(self.LISTE)["commande"] if c["item_code"] == "AP-M-AJ-7-MA-SM")
        self.assertEqual((e["choix"], e["effectif"]), ("Tous les composants", "composants"))
        G.choix_ensemble("AP-M-AJ-7-MA-SM", "")
        self.assertEqual(len(compositions(["AP-M-AJ-7-MA-SM"])[0]["AP-M-AJ-7-MA-SM"]), 1)

    def test_carton_sp_m_membrane_robinet(self):
        """SP-M + membrane + robinet dans le même carton : trois lignes de commande, le prix de la ligne réparti."""
        import customization_app.reception_conteneur as R

        r1 = self._row(1)
        if r1.item_code != "SP-M" or R.adds_de(r1) != [("M-80-V", 1.0), ("Rob-LI", 1.0)]:
            self.skipTest("ligne 1 changée")
        c = next(x for x in G.a_regler(self.LISTE, 1)["commande"] if x["row"] == r1.name)
        self.assertEqual([(l["item_code"], l["origine"]) for l in c["lignes"]],
                         [("SP-M", "article"), ("M-80-V", "en_plus"), ("Rob-LI", "en_plus")])
        self.assertAlmostEqual(sum(l["qty"] * l["prix"] for l in c["lignes"]), c["rate"], places=3)
        doc = frappe.get_doc("Liste Commande Import", self.LISTE)
        _l, a_commander, _b = R._a_commander(doc, 1, [r.as_dict() for r in doc.articles if r.idx == 1])
        mien = [x for x in a_commander if x["ligne"] == r1.name]
        self.assertEqual([x["item_code"] for x in mien], ["SP-M", "M-80-V", "Rob-LI"])
        self.assertEqual({x["cartons"] for x in mien}, {mien[0]["cartons"]})        # les mêmes cartons
        self.assertEqual({x["de"] for x in mien[1:]}, {"SP-M"})

        # le robinet n'est plus dans le carton : retiré des additionnels (les traductions de la membrane restent)
        avant = next(a for a in frappe.parse_json(r1.articles_additionnels) if a["item_code"] == "M-80-V")
        G.modifier_composition(self.LISTE, r1.name, additionnels='[{"item_code": "M-80-V", "qty": 1}]')
        apres = frappe.parse_json(self._row(1).articles_additionnels)
        self.assertEqual(apres, [{**avant, "qty_par_pack": 1.0}])
        with self.assertRaises(frappe.ValidationError):
            G.modifier_composition(self.LISTE, r1.name, additionnels='[{"item_code": "N-EXISTE-PAS", "qty": 1}]')

    def test_ensemble_sur_mesure(self):
        from customization_app.reception_conteneur import compositions

        r4 = self._row(4)
        if r4.item_code != "AP-M-AJ-7-MA-SM":
            self.skipTest("ligne 4 changée")
        with self.assertRaises(frappe.ValidationError):                     # pas de composition saisie
            G.choix_ensemble("AP-M-AJ-7-MA-SM", "")
            G.choix_ensemble("AP-M-AJ-7-MA-SM", "Sur mesure")
        with self.assertRaises(frappe.ValidationError):                     # un ensemble dans l'ensemble
            G.modifier_composition(self.LISTE, r4.name, ensemble='[{"item_code": "AP-C-EP-7-MA-SM", "qty": 1}]')
        with self.assertRaises(frappe.ValidationError):
            G.modifier_composition(self.LISTE, r4.name, ensemble="[]")
        G.modifier_composition(self.LISTE, r4.name, ensemble='[{"item_code": "AP-M", "qty": 1}, {"item_code": "F-T33-M", "qty": 1}]')
        self.assertEqual([a for a, _q, _w in compositions(["AP-M-AJ-7-MA-SM"])[0]["AP-M-AJ-7-MA-SM"]], ["AP-M", "F-T33-M"])
        c = next(x for x in G.a_regler(self.LISTE, row=r4.name)["commande"])
        self.assertEqual(c["ensemble"]["effectif"], "sur_mesure")
        self.assertEqual([l["item_code"] for l in c["lignes"]], ["AP-M", "F-T33-M", "M-75-AJ", "Rob-LC"])
        self.assertEqual({x["item_code"] for x in c["ensemble"]["hors_commande"]}, {"Acc001-B", "Acc022-A", "F-T33-A"})
        G.choix_ensemble("AP-M-AJ-7-MA-SM", "Machine seule")                 # la saisie reste pour y revenir
        G.choix_ensemble("AP-M-AJ-7-MA-SM", "Sur mesure")
        self.assertEqual(len(compositions(["AP-M-AJ-7-MA-SM"])[0]["AP-M-AJ-7-MA-SM"]), 2)

    def test_deux_membranes_signalees(self):
        r6 = self._row(6)
        if r6.item_code != "AP-SM-HF-8-MAU-SM":
            self.skipTest("ligne 6 changée")
        G.choix_ensemble("AP-SM-HF-8-MAU-SM", "Tous les composants")
        c = next(x for x in G.a_regler(self.LISTE, row=r6.name)["commande"])
        self.assertIn(("double", "M-50-HF", "M-80-V"), [(a["genre"], a["ensemble"], a["en_plus"]) for a in c["alertes"]])
        G.choix_ensemble("AP-SM-HF-8-MAU-SM", "Machine seule")
        c = next(x for x in G.a_regler(self.LISTE, row=r6.name)["commande"])
        self.assertEqual([(a["genre"], a["ensemble"]) for a in c["alertes"]], [("vente", "M-50-HF")])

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

    def test_description_par_l_ia(self):
        """Le circuit des fiches (photo → internet → paragraphe), IA remplacée ; la tâche de fond rend son résultat."""
        CE = "woocommerce_fusion.integrations.content_enrichment."
        ligne = self._row(15)
        photo = {"brand": "Aquatech", "model": "RT-28", "description": "Steel pressure tank", "specifications": {"volume": "2.8 G"}}
        web = {"bullets": ["Capacité 10,6 L", "Pression max 6,9 bar"], "sources": ["https://www.exemple.com/rt28.pdf"]}
        with mock.patch(CE + "_get_openai_client", return_value=object()), \
                mock.patch.object(G, "_images_ligne", return_value=["data:image/png;base64,AAAA"]), \
                mock.patch(CE + "_extract_description_from_images", return_value=photo) as lu, \
                mock.patch(CE + "_openai_web_search_specs", return_value=web) as cherche, \
                mock.patch("customization_app.liste_commande_import._chat_json",
                           return_value={"description": "<p>Réservoir sous pression en acier.</p>\nCapacité 10,6 L, pression < 6,9 bar > 1 bar.",
                                         "marque": "Marque Inventée"}) as ia:
            r = G.description_comme_mes_fiches(ligne, item_group="Réservoirs pressurisés verticaux", reference="VT-5")
        self.assertEqual(r["description"], "Réservoir sous pression en acier. Capacité 10,6 L, pression &lt; 6,9 bar &gt; 1 bar.")
        self.assertEqual((r["marque"], r["sources"], r["photo"], r["internet"]), ("", web["sources"], True, True))
        self.assertIn("RT-28", cherche.call_args[0][0])                       # le modèle lu sur la photo est cherché
        self.assertIn("2.8 G steel tank", lu.call_args[0][3][1])               # le texte du fournisseur aide la photo
        envoye = frappe.parse_json(ia.call_args[0][1])
        self.assertEqual(envoye["internet"], web["bullets"])
        self.assertTrue(envoye["exemple_de_style"].startswith("Réservoir hydropneumatique"))   # le style de VT-5

        with mock.patch("frappe.enqueue") as file_:
            cle = G.rediger_description(self.LISTE, ligne.name)["cle"]
        self.assertEqual(G.etat_description(cle)["etat"], "en attente")
        with mock.patch.object(G, "description_comme_mes_fiches", return_value={"description": "x"}):
            G.job_description(**{k: v for k, v in file_.call_args.kwargs.items() if k not in ("queue", "timeout")})
        frappe.local.cache.pop(frappe.cache().make_key(cle), None)       # le navigateur lit dans une autre requête
        self.assertEqual(G.etat_description(cle), {"etat": "termine", "resultat": {"description": "x"}})
        with self.assertRaises(frappe.ValidationError):
            G.etat_description("autre:cle")

    def test_suivi_garde_au_vidage_du_cache(self):
        """Un frappe.clear_cache() complet (migrate, nouvelle page…) n'efface pas le suivi des tâches de fond."""
        from customization_app import lci_packing_list

        cles = frappe.get_hooks("persistent_cache_keys")
        self.assertIn(G.PREFIXE_DESC + "*", cles)
        self.assertIn(lci_packing_list.PREFIXE + "*", cles)

    def test_reserve_a_la_direction(self):
        frappe.set_user("Administrator")
        self.assertEqual(G.compter(self.LISTE), 0)                           # en silence
        with self.assertRaises(frappe.PermissionError):
            G.a_regler(self.LISTE)
