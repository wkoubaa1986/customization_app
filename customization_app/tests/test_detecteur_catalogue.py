"""Contrôles du catalogue sur des données synthétiques, sans site ni écriture."""
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app import detecteur_catalogue as audit
from customization_app import detecteur_prix as prix
from customization_app import lecture_detecteur_catalogue as lecture
from customization_app import marge_minimale as marge


def article(code="A", **champs):
    valeurs = dict(name=code, item_name=code, item_group="Feuille", stock_uom="Kg", is_sales_item=1,
                   is_stock_item=1, brand="Marque", description="Texte", image="/f.png", weight_per_unit=1)
    return dict(valeurs, **champs)


def tarif(nom="T1", **champs):
    return dict(dict(name=nom, modified="2026-12-01 10:00:00", price_list="Vente standard", price_list_rate=20,
                     uom="Kg", selling=1, currency="TND"), **champs)


class TestDetecteur(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "get_system_settings", return_value="Commercial Rounding"))
        self.item = article()
        self.d = dict(items={"A": self.item}, groupes={"Parent": {"is_group": 1},
                      "Feuille": {"parent_item_group": "Parent"}}, jour="2026-12-14",
                      fournisseurs=[], composants={}, attributs={}, articles_garantis=set(), groupes_garantis={"Parent"},
                      tarifs={"A": [tarif()]}, facteurs={"A": {"Kg": 1}}, devise="TND", marge={}, bins={},
                      taxes={"A": {"template": "TVA 19", "tva": 19}}, standards=[
                          dict(category="Mass", from_uom="Kg", to_uom="Gram", value=1000),
                          dict(category="Volume", from_uom="Litre", to_uom="Millilitre", value=1000)])
    def anomalies(self, categorie, **args):
        return audit.analyser(self.d, [categorie], **args)["anomalies"]

    def codes(self, categorie, **args):
        return [a["code"] for a in self.anomalies(categorie, **args)]

    def test_dates_inclusives_et_seul_tarif_de_la_liste(self):
        for champ, date, attendu in (("valid_upto", "2026-12-13", ["prix_expire"]),
                                     ("valid_from", "2026-12-15", ["prix_futur"]),
                                     ("valid_from", self.d["jour"], []), ("valid_upto", self.d["jour"], [])):
            with self.subTest(champ=champ, date=date):
                self.d["tarifs"]["A"] = [tarif(**{champ: date})]
                self.assertEqual(self.codes("prix"), attendu)
        self.d["tarifs"]["A"] = [tarif(valid_upto="2025-01-01"), tarif("T2", valid_from="2025-01-02")]
        self.assertEqual(self.codes("prix"), [])

    def test_doublons_de_tarifs_portee_native(self):
        self.d["tarifs"]["A"] = [tarif(), tarif("T2")]
        self.assertEqual(self.codes("prix"), ["prix_doublon"])
        for champ, valeur in dict(customer="C", supplier="F", batch_no="B", packing_unit=10,
                                 uom="Carton", price_list="Autre", valid_from="2025-01-02").items():
            with self.subTest(champ=champ):
                self.d["tarifs"]["A"][1] = tarif("T2", **{champ: valeur})
                self.assertNotIn("prix_doublon", self.codes("prix"))

    def test_conversion_du_tarif_et_vente_standard_absente(self):
        self.d["tarifs"]["A"] = [tarif(price_list="Autre", uom="Boîte")]
        self.assertCountEqual(self.codes("prix"), ["prix_unite_sans_conversion", "prix_vente_standard_absent"])
        self.d["facteurs"]["A"]["Boîte"] = 12
        self.item["disabled"] = 1
        self.assertEqual(self.codes("prix"), [])
        self.item.update(disabled=0, has_variants=1)
        self.assertEqual(self.codes("prix"), [])
        self.item.update(has_variants=0, is_sales_item=0)
        self.assertEqual(self.codes("prix"), [])
        self.item["is_sales_item"] = 1
        self.d["tarifs"]["A"] = [tarif(customer="C")]
        self.assertEqual(self.codes("prix"), ["prix_vente_standard_absent"])

    def test_cout_par_unite_ht_et_proposition_versionnee(self):
        self.d["facteurs"]["A"]["Boîte"] = 10
        self.item["valuation_rate"] = 2
        self.d["tarifs"]["A"] = [tarif(uom="Boîte", price_list_rate=22)]
        ligne, = self.anomalies("prix")
        self.assertEqual((ligne["code"], ligne["proposition"]), ("prix_sous_cout", "décision humaine"))
        self.d["marge"] = dict(actif=1, taux=20, base=marge.BASE_PRIX, arrondi=0.5)
        self.d["tarifs"]["A"][0]["price_list_rate"] = 24
        ligne, = self.anomalies("prix")
        self.assertEqual(ligne["code"], "prix_sous_marge")
        self.assertEqual(ligne["proposition"], {"outil": "enregistrer_tarif", "arguments": {
            "session": "<session>", "nom": "T1", "valeurs": {"price_list_rate": 30},
            "appliquer": 1, "modifie_le": tarif()["modified"]}})
        self.d["marge"]["groupes_exclus"] = {"Feuille"}
        self.assertEqual(self.codes("prix"), [])
        self.d["marge"].update(groupes_exclus=set(), base=marge.BASE_COUT)
        self.d["tarifs"]["A"][0]["price_list_rate"] = 28.6
        self.assertEqual(self.codes("prix"), [])

    def test_pas_de_comparaison_sans_devise_cout_ou_prix_de_vente_courant(self):
        self.item["valuation_rate"] = 10
        for champs in (dict(currency="EUR"), dict(selling=0), dict(valid_from="2027-01-01"), dict(valid_upto="2025-01-01")):
            with self.subTest(champs=champs):
                self.d["tarifs"]["A"] = [tarif(price_list_rate=1, **champs)]
                self.assertNotIn("prix_sous_cout", self.codes("prix"))
        self.item["valuation_rate"] = 0
        self.d["tarifs"]["A"] = [tarif(price_list_rate=1)]
        self.assertEqual(self.codes("prix"), [])

    def test_source_et_cout_complet_des_ensembles(self):
        self.d["items"]["B"] = article("B", valuation_rate=2, last_purchase_rate=5)
        self.d["facteurs"]["B"] = {"Kg": 1, "Carton": 10}
        self.item["is_stock_item"] = 0
        self.d["composants"]["A"] = [dict(item_code="B", uom="Carton", qty=1)]
        self.assertEqual(self.codes("prix", article="A"), ["prix_sous_cout"])
        self.d["tarifs"]["A"] = [tarif(price_list_rate=25)]
        self.assertEqual(self.codes("prix", article="A"), [])
        self.d["marge"]["source_cout"] = marge.SOURCE_ACHAT
        self.assertEqual(self.codes("prix", article="A"), ["prix_sous_cout"])
        self.d["marge"]["source_cout"] = marge.SOURCE_MOYENNE
        self.d["bins"]["B"] = [dict(actual_qty=2, stock_value=8), dict(actual_qty=1, stock_value=4)]
        self.assertEqual(prix.couts_stock(self.d["items"], self.d["marge"], self.d["bins"])["B"], 4)
        self.d["composants"]["A"].append(dict(item_code="Introuvable", qty=1))
        self.assertEqual(self.codes("prix", article="A"), [])

    def test_tva_et_groupe_parent(self):
        for taux in (7, 19, 0, None, 12):
            with self.subTest(taux=taux):
                self.d["taxes"]["A"]["tva"] = taux
                self.assertEqual(bool(self.codes("tva")), taux not in (7, 19))
        self.assertEqual(self.codes("groupe"), [])
        self.item["item_group"] = "Parent"
        self.assertEqual(self.codes("groupe"), ["groupe_parent"])

    def test_lecture_tva_heritee_et_deuxieme_modele_incorrect(self):
        tables = {
            "Item": [article("A"), article("B", item_group="Autre")],
            "Item Group": [dict(name="Autre"), dict(name="Parent"), dict(name="Feuille", parent_item_group="Parent")],
            "Item Tax": [
                dict(parenttype="Item Group", parent="Parent", item_tax_template="Sept"),
                dict(parenttype="Item Group", parent="Autre", item_tax_template="Dix"),
                dict(parenttype="Item", parent="B", item_tax_template="Dix"),
                dict(parenttype="Item", parent="B", item_tax_template="Dix-neuf", valid_from="2025-01-01")],
            "Item Tax Template Detail": [dict(parent=m, tax_rate=t) for m, t in (("Sept", 7), ("Dix", 10), ("Dix-neuf", 19))]
        }
        def lire(dt, **kwargs):
            return [frappe._dict(r) for r in tables[dt]]
        with patch.object(frappe, "get_all", side_effect=lire), patch.object(lecture, "nowdate", return_value=self.d["jour"]), \
                patch.object(lecture.analyse_articles, "nowdate", return_value=self.d["jour"]):
            donnees = lecture.charger(["tva"])
        self.assertEqual(donnees["taxes"]["A"]["tva"], 7)
        self.assertEqual(donnees["taxes"]["B"]["tva"], 19)
        ligne, = audit.analyser(donnees, ["tva"])["anomalies"]
        self.assertEqual(ligne["articles"], ["B"])
        self.assertIn("modèle Dix ", ligne["constat"])

    def test_fiche_et_poids_sync(self):
        self.assertEqual(self.codes("fiche_incomplete"), [])
        self.item.update(description="<p>&nbsp;</p>", brand=None, image=" ", weight_per_unit=0)
        self.assertCountEqual(self.codes("fiche_incomplete"), ["fiche_sans_image", "fiche_sans_description", "fiche_sans_marque"])
        self.item["custom_sync_avec_woocommerce"] = 1
        self.assertIn("fiche_sans_poids", self.codes("fiche_incomplete"))
        self.item["weight_per_unit"] = 0.1
        self.assertNotIn("fiche_sans_poids", self.codes("fiche_incomplete"))

    def test_doublons_entre_groupes_et_homonymie_fournisseurs(self):
        self.item["item_name"] = "ÉCROU-12"
        self.d["items"]["B"] = article("B", item_name="ecrou 12", item_group="Autre")
        self.d["fournisseurs"] = [dict(parent=c, supplier="F", supplier_part_no="X") for c in ("A", "B", "B")]
        for filtres in ({}, {"article": "A"}, {"groupe": "Parent"}):
            lignes = self.anomalies("doublons", **filtres)
            self.assertCountEqual([a["code"] for a in lignes], ["doublon_nom", "doublon_fournisseur"])
            self.assertTrue(all(a["articles"] == ["A", "B"] for a in lignes))
        self.d["items"]["B"]["item_name"] += "0"
        self.d["fournisseurs"][0]["supplier"] = "Autre"
        self.assertEqual(self.codes("doublons"), [])

    def test_unites_physiques_et_piece_a_confirmer(self):
        self.d["facteurs"]["A"] = {"100 Gram": 1, "Pièce": 1}
        self.assertEqual(self.codes("unites"), ["unites_piece_mesure"])
        self.assertEqual(self.anomalies("unites")[0]["gravite"], "à vérifier")
        self.d["facteurs"]["A"] = {"100 Gram": 1, "Kg": 1}
        self.assertEqual(self.codes("unites"), ["unites_facteur_identique"])
        self.d["facteurs"]["A"]["100 Gram"] = 0.1
        self.assertEqual(self.codes("unites"), [])
        self.d["facteurs"]["A"] = {"Kg": 1, "Litre": 1}
        self.assertEqual(self.codes("unites"), [])
        self.d["facteurs"]["A"] = {"Kg": 3, "Gram": 3}
        self.assertCountEqual(self.codes("unites"), ["unites_facteur_stock", "unites_facteur_identique"])

    def test_contenance_et_quantite_en_base(self):
        self.item["item_name"] = "Acide -25kg"
        self.assertEqual(self.codes("unites"), ["unites_contenance_absente"])
        self.d["facteurs"]["A"]["Sac"] = 25
        self.assertEqual(self.codes("unites"), [])
        self.item["item_name"] = "Bidon 2,5 L"
        self.d["facteurs"]["A"] = {"Pièce": 1, "Litre": 0.4}
        self.assertEqual(self.codes("unites"), [])
        self.d["facteurs"]["A"] = {"Pièce": 1}
        self.assertEqual(self.codes("unites"), ["unites_contenance_absente"])
        self.item["item_name"] = "Machine 25 L"
        self.assertEqual(self.codes("unites"), [])

    def test_ensembles_composant_supprime_desactive_actif(self):
        self.d["composants"]["A"] = [dict(item_code="B")]
        for etat in ("absent", "desactive", "actif"):
            with self.subTest(etat=etat):
                if etat != "absent":
                    self.d["items"]["B"] = article("B", disabled=int(etat == "desactive"))
                lignes = self.anomalies("ensembles")
                self.assertEqual(len(lignes), int(etat != "actif"))
                if lignes:
                    self.assertEqual(lignes[0]["gravite"], "bloquant")

    def test_variantes_valeur_vide_ou_ligne_absente_du_modele(self):
        self.item["variant_of"] = "M"
        self.d["attributs"] = {"M": {"Couleur": None, "Longueur": None}, "A": {"Couleur": " "}}
        self.assertEqual(len(self.codes("variantes")), 2)
        self.d["attributs"]["A"].update(Couleur="Noir", Longueur="0")
        self.assertEqual(self.codes("variantes"), [])
        self.item["variant_based_on"] = "Manufacturer"
        self.d["attributs"]["A"] = {}
        self.assertEqual(self.codes("variantes"), [])

    def test_garantie_article_groupe_ancetre_et_non_vendable(self):
        for groupe in ("Parent", "Feuille"):
            self.d["groupes_garantis"] = {groupe}
            self.assertEqual(self.codes("garanties"), [])
        self.d["groupes_garantis"] = {"Autre"}
        self.assertEqual(self.anomalies("garanties")[0]["gravite"], "à vérifier")
        self.d["articles_garantis"].add("A")
        self.assertEqual(self.codes("garanties"), [])
        self.d["articles_garantis"].clear()
        self.item["disabled"] = 1
        self.assertEqual(self.codes("garanties"), [])

    def test_pagination_apres_filtrage_totaux_stables(self):
        self.item.update(image="", brand=None, description=None)
        self.d["composants"]["A"] = [dict(item_code="B")]
        categories = ["fiche_incomplete", "ensembles", "garanties"]
        result = audit.analyser(self.d, categories, groupe="Parent", limite=2)
        self.assertEqual(result["totaux"], {"fiche_incomplete": 3, "ensembles": 1, "garanties": 0})
        self.assertEqual(result["anomalies"][0]["gravite"], "bloquant")
        suite = audit.analyser(self.d, categories, debut=result["debut_suivant"], limite=2)
        self.assertEqual(suite["totaux"], result["totaux"])
        self.assertIsNone(suite["debut_suivant"])
        self.assertEqual(result["anomalies"] + suite["anomalies"], audit.analyser(self.d, categories)["anomalies"])
        self.assertEqual(audit.analyser(self.d, categories, article="B")["total"], 0)

    def test_filtres_invalides_refuses_avant_lecture(self):
        for categories, limite, debut in (("tva", 50, 0), (["inconnue"], 50, 0), ([], 50, 0),
                                          (None, True, 0), (None, 5, -1), (None, 201, 0)):
            with self.subTest(categories=categories, limite=limite, debut=debut), self.assertRaises(ValueError):
                audit.filtres(categories, None, None, limite, debut)
        self.assertEqual(audit.filtres(["prix", "prix"], None, None, 1, 0), ["prix"])

    def test_lecture_par_table_independante_du_nombre_d_articles(self):
        def simuler(n):
            lignes = [frappe._dict(article(str(i))) for i in range(n)]
            def lire(dt, **kwargs):
                return lignes if dt == "Item" else []
            with patch.object(frappe, "get_all", side_effect=lire) as lectures, patch.object(lecture, "nowdate", return_value="2026-12-14"), \
                    patch.object(frappe, "get_meta", return_value=Mock()), patch.object(frappe, "db", Mock()) as db, \
                    patch.object(lecture.analyse_articles, "_tax_rate_map", return_value={}), \
                    patch.object(lecture, "get_default_currency", return_value="TND"), \
                    patch.object(marge, "reglage", return_value={}):
                db.sql.return_value = []
                lecture.charger(audit.CATEGORIES)
                return [c.args[0] for c in lectures.call_args_list], db.sql.call_count
        lectures, sql = simuler(1)
        self.assertEqual((lectures, sql), simuler(1330))
        self.assertEqual(len(lectures), len(set(lectures)))
        self.assertEqual(sql, 1)
