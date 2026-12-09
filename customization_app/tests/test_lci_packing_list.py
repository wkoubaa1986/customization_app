"""Packing list du fournisseur → conteneurs (lci_packing_list.py, 09/12/2026).

Hors `bench run-tests` (qui vide tabItem Price sur le site de dev) : lancer avec le script de rollback, par exemple
    python run_tests.py customization_app.tests.test_lci_packing_list
"""

import json
import unittest
from unittest import mock

import frappe

from customization_app import lci_packing_list as PL


class TestLecture(unittest.TestCase):
    def test_nombres_imprimes(self):
        self.assertEqual(PL.nombre("1,250"), 1250)
        self.assertEqual(PL.nombre("1.250,5"), 1250.5)
        self.assertEqual(PL.nombre("1,250.5"), 1250.5)
        self.assertEqual(PL.nombre("0,5"), 0.5)
        self.assertEqual(PL.nombre("12 CTNS"), 12)
        self.assertEqual(PL.nombre(None), 0)
        self.assertEqual(PL.nombre(3), 3)

    def test_conteneur_et_gabarit(self):
        self.assertEqual(PL.cle_conteneur("Container No.: MSKU 123456-7"), "MSKU1234567")
        self.assertEqual(PL.cle_conteneur("tgbu9876543"), "TGBU9876543")
        self.assertEqual(PL.cle_conteneur("CONTAINER #2"), "2")
        self.assertEqual(PL.gabarit("40HQ"), "40' HC")
        self.assertEqual(PL.gabarit("40' HC"), "40' HC")
        self.assertEqual(PL.gabarit("20GP"), "20'")
        self.assertIsNone(PL.gabarit("LCL"))

    def test_pages_normalisees(self):
        pages = [
            {"containers": [{"label": "Container No.: MSKU1234567", "seal": "SL1", "type": "40HQ"}],
             "rows": [{"marks": "MODEL A", "description": "RO 75G", "quantity": "1,200", "cartons": 100, "per_carton": 12,
                       "cbm": "5.5"},
                      {"description": "TOTAL", "quantity": 1200},
                      {"marks": "", "code": "", "description": "", "quantity": 5}]},
            # page 2 : la ligne n'a pas de conteneur → celui d'au-dessus ; puis un second conteneur
            {"rows": [{"marks": "MODEL B", "quantity": 50},
                      {"container": "TGBU9876543", "marks": "MODEL C", "quantity": 0},
                      {"container": "TGBU9876543", "marks": "MODEL C", "quantity": 30}]},
        ]
        lu = PL.normaliser_lecture(pages)
        self.assertEqual([c["cle"] for c in lu["conteneurs"]], ["MSKU1234567", "TGBU9876543"])
        self.assertEqual(lu["conteneurs"][0]["scelle"], "SL1")
        self.assertEqual(lu["conteneurs"][0]["type"], "40' HC")
        self.assertEqual([(l["marque"], l["conteneur"], l["qty"]) for l in lu["lignes"]],
                         [("MODEL A", "MSKU1234567", 1200), ("MODEL B", "MSKU1234567", 50), ("MODEL C", "TGBU9876543", 30)])
        self.assertEqual(lu["lignes"][0]["page"], 1)
        self.assertEqual(lu["lignes"][1]["page"], 2)

    def test_sans_conteneur_un_seul_groupe(self):
        lu = PL.normaliser_lecture([{"rows": [{"marks": "X1", "quantity": 3}]}])
        self.assertEqual([c["cle"] for c in lu["conteneurs"]], [PL.SANS_CONTENEUR])
        self.assertEqual(lu["lignes"][0]["conteneur"], PL.SANS_CONTENEUR)


class TestRapprochement(unittest.TestCase):
    CANDIDATS = [
        {"row": "h1", "code": "AP-C+-EP-7", "marque": "MODEL H-1", "noms": ["Osmoseur compact+ (4)"]},
        {"row": "h2", "code": "AP-C+-EP-7", "marque": "MODEL H-2", "noms": ["Osmoseur compact+"]},
        {"row": "c1", "code": "ACC021-C", "marque": "ACC021-C", "noms": ["Vanne de mélange 1/4"]},
        {"row": "c2", "code": "ACC021-C", "marque": "ACC021-C", "noms": ["Vanne de mélange 3/8"]},
        {"row": "m", "code": "M-6-V", "marque": "M-6-V", "noms": ["Manomètre vertical 0-6 bar"]},
        {"row": "f", "code": "C-4", "marque": "C-4", "noms": ["Citerne 15 L"]},
    ]

    def _r(self, **l):
        return PL.apparier_sans_ia([l], self.CANDIDATS)[0]

    def test_la_marque_departage_un_meme_code(self):
        self.assertEqual(self._r(marque="MODEL H-2", code="AP-C+-EP-7")["row"], "h2")
        self.assertEqual(self._r(marque="MODEL H-1")["methode"], "marque")
        self.assertIsNone(self._r(marque="MODEL H-12")["row"])            # jamais un morceau de marque
        self.assertIsNone(self._r(code="AP-C+-EP-7")["row"])              # code de deux lignes : ne décide pas

    def test_marque_partagee_ne_decide_pas(self):
        self.assertIsNone(self._r(marque="ACC021-C")["row"])

    def test_code_dans_la_designation(self):
        self.assertEqual(self._r(designation="PRESSURE GAUGE M-6-V 0-6BAR")["row"], "m")
        self.assertIsNone(self._r(designation="TANK AP-C-4 BLUE")["row"])  # « C-4 » au milieu d'un autre code

    def test_designation_quasi_identique(self):
        self.assertEqual(self._r(designation="Manometre vertical 0-6 bar")["row"], "m")
        self.assertIsNone(self._r(designation="Filtre à sédiments 10 pouces")["row"])


class TestRepartition(unittest.TestCase):
    PARTS = {"a": [{"no": 1, "qty": 50, "pos": 1}, {"no": 2, "qty": 100, "pos": 1}],
             "b": [{"no": 1, "qty": 20, "pos": 2}],
             "c": [{"no": 2, "qty": 50, "pos": 2}, {"no": 3, "qty": 50, "pos": 1}]}
    QRET = {"a": 150, "b": 20, "c": 100}

    def test_reliquat_au_conteneur_suivant(self):
        r = PL.nouvelle_repartition(self.PARTS, self.QRET, {1: {"a": 30, "b": 20}}, [1, 2, 3])
        self.assertEqual(r["parts"]["a"], [{"no": 1, "qty": 30, "pos": 1}, {"no": 2, "qty": 120, "pos": 1}])
        self.assertEqual(r["reliquats"], [{"row": "a", "qty": 20, "vers": 2}])
        self.assertIsNone(r["nouveau"])

    def test_ligne_prevue_absente_part_au_suivant(self):
        r = PL.nouvelle_repartition(self.PARTS, self.QRET, {1: {"a": 50}}, [1, 2, 3])
        self.assertEqual(r["parts"]["b"], [{"no": 2, "qty": 20, "pos": 0}])

    def test_reliquat_reduit(self):
        r = PL.nouvelle_repartition(self.PARTS, self.QRET, {1: {"a": 30, "b": 20}}, [1, 2, 3], reliquat="reduire")
        self.assertEqual(r["parts"]["a"], [{"no": 1, "qty": 30, "pos": 1}, {"no": 2, "qty": 100, "pos": 1}])
        self.assertEqual(r["reductions"], [{"row": "a", "qty_retenue": 150, "chargee": 130}])
        self.assertEqual(r["reliquats"], [])

    def test_charge_en_avance_retire_du_dernier(self):
        r = PL.nouvelle_repartition(self.PARTS, self.QRET, {2: {"a": 100, "c": 80}}, [1, 2, 3])
        self.assertEqual(r["parts"]["c"], [{"no": 2, "qty": 80, "pos": 2}, {"no": 3, "qty": 20, "pos": 1}])
        self.assertEqual(r["retraits"], [{"row": "c", "qty": 30, "de": 3}])

    def test_au_dela_de_la_quantite_retenue(self):
        r = PL.nouvelle_repartition(self.PARTS, self.QRET, {1: {"b": 25}}, [1, 2, 3])
        self.assertEqual(r["depassements"], [{"row": "b", "qty_retenue": 20, "chargee": 25}])

    def test_dernier_conteneur_reliquat_dans_un_de_plus(self):
        r = PL.nouvelle_repartition(self.PARTS, self.QRET, {3: {"c": 10}}, [1, 2, 3])
        self.assertEqual(r["nouveau"], 4)
        self.assertEqual(r["reliquats"], [{"row": "c", "qty": 40, "vers": 4}])
        self.assertEqual(r["parts"]["c"][-1], {"no": 4, "qty": 40, "pos": 0})

    def test_conteneur_deja_charge_intouchable(self):
        # C1 a déjà sa packing list ; C2 en reçoit une où « a » dépasse : rien n'est repris à C1
        r = PL.nouvelle_repartition(self.PARTS, self.QRET, {2: {"a": 120}}, [1, 2, 3], fixes=[1])
        self.assertEqual(r["parts"]["a"], [{"no": 1, "qty": 50, "pos": 1}, {"no": 2, "qty": 120, "pos": 1}])
        self.assertEqual(r["depassements"], [{"row": "a", "qty_retenue": 150, "chargee": 170}])

    def test_reliquat_saute_les_conteneurs_charges(self):
        r = PL.nouvelle_repartition(self.PARTS, self.QRET, {1: {"a": 40}}, [1, 2, 3], fixes=[2])
        self.assertEqual(r["reliquats"][0]["vers"], 3)

    def test_affectation_par_defaut(self):
        self.assertEqual(PL.affectation_par_defaut(["X", "Y"], [1, 2, 3], [1]), {"X": 2, "Y": 3})
        self.assertEqual(PL.affectation_par_defaut(["X", "Y"], [1], [1]), {"X": 2, "Y": 3})

    def test_cartons(self):
        cd = PL.cartons_de_ligne([{"cartons": 10, "par_carton": 60, "cbm": 0.5},
                                  {"cartons": 2, "par_carton": 60, "cbm": 0.1},
                                  {"cartons": 1, "par_carton": 25, "cbm": 0.02}])
        self.assertEqual(cd["qty_par_carton"], 60)
        self.assertAlmostEqual(cd["volume_carton_m3"], 0.05)
        self.assertEqual(cd["cartons"], 13)
        self.assertNotIn("qty_par_carton", PL.cartons_de_ligne([{"cartons": 3, "cbm": 1}]))


class TestSurLeSite(unittest.TestCase):
    """Sur LCI-2026-00295 (sautée si elle manque) : l'IA est remplacée, rien n'est gardé (rollback)."""

    LISTE = "LCI-2026-00295"

    def setUp(self):
        from customization_app.liste_commande_import import ALLOWED_USER

        if not frappe.db.exists("Liste Commande Import", self.LISTE) or not frappe.db.exists("User", ALLOWED_USER):
            self.skipTest("liste ou utilisateur absent")
        self.direction = ALLOWED_USER
        self.user = frappe.session.user
        frappe.set_user("Administrator")
        frappe.db.savepoint("packing_list")

    def tearDown(self):
        frappe.db.rollback(save_point="packing_list")
        frappe.set_user(self.user)

    def _doc(self):
        return frappe.get_doc("Liste Commande Import", self.LISTE)

    def _ligne(self, doc, marque):
        from customization_app.reception_conteneur import _marques

        m = _marques(doc)
        return next(r for r in doc.articles if m.get(r.name) == marque)

    def _parts(self, row):
        return {p["no"]: p["qty"] for p in json.loads(row.repartition_conteneurs or "[]")}

    def _lecture(self, rows, gabarit="45HQ"):
        lu = PL.normaliser_lecture([{"containers": [{"label": "Container No.: MSKU 123456-7", "seal": "SL998877",
                                                     "type": gabarit}], "rows": rows}])
        with mock.patch.object(PL, "_apparier_ia", return_value={}):
            PL.apparier(self._doc(), lu)
        lu["file_url"] = "/private/files/PL-essai.pdf"
        return lu

    def _plan(self):
        doc = self._doc()
        if [c.get("no") for c in json.loads(doc.plan_conteneurs or "{}").get("conteneurs") or []] != [1, 2, 3, 4]:
            self.skipTest("plan de la liste changé")
        g, h2, pf = self._ligne(doc, "MODEL G"), self._ligne(doc, "MODEL H-2"), self._ligne(doc, "PF-10'-PP-UDF-CTO")
        if (self._parts(g), self._parts(h2), self._parts(pf)) != ({2: 50, 3: 50, 4: 100}, {2: 50, 3: 50, 4: 50},
                                                                   {1: 1000, 2: 1000, 3: 1000, 4: 2000}):
            self.skipTest("répartition de la liste changée")

    def test_c3_charge_commande_refaite(self):
        import customization_app.reception_conteneur as R

        self._plan()
        c3 = next(c for c in R.commandes_de_la_liste(self.LISTE)["conteneurs"] if c["no"] == 3)
        if c3["commande"] or c3["sans_article"] or c3["problemes"]:
            self.skipTest("conteneur 3 pas commandable")
        po = R.creer_commande_achat(self.LISTE, 3, 3.0)
        lu = self._lecture([
            {"marks": "MODEL G", "description": "RO compact", "quantity": 30},                     # moins que prévu
            {"marks": "MODEL H-2", "code": "AP-C+-EP-7-MA-SM", "quantity": 100},                  # en avance
            {"marks": "PF-10'-PP-UDF-CTO", "quantity": 1200, "cartons": 24, "per_carton": 50, "cbm": 2.4},
            {"marks": "ZZ-UNKNOWN", "description": "Gift box", "quantity": 7},
        ])
        self.assertEqual([l["methode"] for l in lu["lignes"]], ["marque", "marque", "marque", None])
        frappe.set_user(self.direction)

        avant = self._doc().modified
        a = PL.apercu(self.LISTE, json.dumps(lu), json.dumps({"MSKU1234567": 3}))
        self.assertEqual(self._doc().modified, avant)                                  # l'aperçu n'écrit rien
        ct = a["conteneurs"][0]
        self.assertEqual((ct["no"], ct["numero"], ct["scelle"], ct["type"]), (3, "MSKU1234567", "SL998877", "45' HC"))
        self.assertEqual(ct["commande"]["name"], po)
        self.assertEqual(ct["commande"]["docstatus"], 0)
        par_code = {l["item_code"]: l for l in ct["lignes"]}
        self.assertEqual((par_code["AP-C-EP-7-MA-SM"]["prevu"], par_code["AP-C-EP-7-MA-SM"]["charge"]), (50, 30))
        self.assertEqual(par_code["PF-10'-PP-UDF-CTO"]["cartons"], 24)
        self.assertEqual(len(a["non_reconnues"]), 1)
        self.assertIn({"row": self._ligne(self._doc(), "MODEL G").name, "qty": 20, "vers": 4},
                      [{k: x[k] for k in ("row", "qty", "vers")} for x in a["reliquats"]])
        self.assertEqual(PL.apercu(self.LISTE, json.dumps(lu))["affectation"], {"MSKU1234567": 1})   # par défaut : C1

        r = PL.appliquer(self.LISTE, json.dumps(lu), json.dumps({"MSKU1234567": 3}))
        self.assertEqual(r["conteneurs"], [3])
        self.assertEqual(r["commandes"], [{"name": po, "no": 3, "refaite": True}])
        doc = self._doc()
        g, h2, pf = self._ligne(doc, "MODEL G"), self._ligne(doc, "MODEL H-2"), self._ligne(doc, "PF-10'-PP-UDF-CTO")
        self.assertEqual(self._parts(g), {2: 50, 3: 30, 4: 120})
        self.assertEqual(self._parts(h2), {2: 50, 3: 100})
        self.assertEqual(self._parts(pf), {1: 1000, 2: 1000, 3: 1200, 4: 1800})
        self.assertEqual((pf.qty_par_carton, pf.volume_carton_m3), (50, 0.1))
        entete = {c["no"]: c for c in json.loads(doc.plan_conteneurs)["conteneurs"]}
        self.assertEqual((entete[3]["numero"], entete[3]["scelle"], entete[3]["type"], entete[3]["pl_cartons"]),
                         ("MSKU1234567", "SL998877", "45' HC", 24))
        self.assertEqual(entete[3]["packing_list"], "/private/files/PL-essai.pdf")
        from customization_app.lci_conteneurs import capacite

        self.assertAlmostEqual(entete[3]["capacite"], capacite("45' HC", json.loads(doc.plan_conteneurs).get("taux")))
        self.assertNotIn("numero", entete[4])
        # la commande du conteneur 3 suit la liste ; aucune ligne de la liste n'a changé de quantité retenue
        self.assertEqual(R.ecarts_commande(po, doc, 3), [])
        self.assertEqual(frappe.get_doc("Purchase Order", po).docstatus, 0)
        self.assertTrue(frappe.db.exists("Comment", {"reference_name": self.LISTE, "content": ["like", "%Packing list%"]}))
        # le plan relu par le dialogue garde le n° et le scellé
        from customization_app.lci_conteneurs import plan_enregistre

        self.assertEqual(next(c for c in plan_enregistre(doc)["conteneurs"] if c["no"] == 3)["numero"], "MSKU1234567")

    def test_dernier_conteneur_reduire_et_depasser(self):
        self._plan()
        lu = self._lecture([{"marks": "MODEL G", "quantity": 250}], "40HQ")   # 200 commandés en tout
        frappe.set_user(self.direction)
        r = PL.appliquer(self.LISTE, json.dumps(lu), json.dumps({"MSKU1234567": 4}), "reduire", 0)
        self.assertEqual((r["depassements"], r["nouveau"]), (1, None))
        doc = self._doc()
        g, h2, pf = self._ligne(doc, "MODEL G"), self._ligne(doc, "MODEL H-2"), self._ligne(doc, "PF-10'-PP-UDF-CTO")
        self.assertEqual((self._parts(g), g.qty_cible), ({4: 250}, 250))     # repris de C2 et C3, puis porté au chargé
        self.assertEqual((self._parts(h2), h2.qty_cible), ({2: 50, 3: 50}, 100))   # pas dans C4 : le fournisseur réduit
        self.assertEqual((self._parts(pf), pf.qty_cible), ({1: 1000, 2: 1000, 3: 1000}, 3000))
        self.assertEqual(pf.qty_par_carton, 0)                                # cartons non repris (maj_cartons=0)
        from customization_app.lci_conteneurs import capacite

        entete = json.loads(doc.plan_conteneurs)
        c4 = next(c for c in entete["conteneurs"] if c["no"] == 4)            # prévu en 45' HC, chargé en 40' HC
        self.assertEqual(c4["type"], "40' HC")
        self.assertAlmostEqual(c4["capacite"], capacite("40' HC", entete.get("taux")))
