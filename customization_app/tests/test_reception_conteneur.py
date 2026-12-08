"""Réception d'un conteneur d'import (reception_conteneur.py) : liste → commande d'achat par conteneur, entrée en
magasin, comptage par carton, validation, prime du conteneur.

Dans le site, sans `bench run-tests` (qui vide tabItem Price sur le dev) : un module unittest lancé avec frappe
connecté, commit neutralisé et rollback à la fin.
"""

import json
import unittest

import frappe
from frappe.utils import add_days, flt, nowdate

from customization_app import reception_conteneur as R


def ligne_lci(name, item, qty, prix, qpc=0, parts=None, decision="Accepté"):
    return {"name": name, "item_code": item, "item_name": item, "qty": qty, "qty_cible": 0, "prix_fournisseur": prix,
            "prix_cible_negocie": 0, "qty_par_carton": qpc, "decision": decision,
            "repartition_conteneurs": json.dumps(parts) if parts is not None else None}


class TestPur(unittest.TestCase):
    def test_cartons_et_cartons_a_ouvrir(self):
        self.assertEqual(R.cartons(100, 90), 2)
        self.assertEqual(R.cartons(180, 90), 2)
        self.assertEqual(R.cartons(100, 0), 0)
        self.assertEqual(R.a_ouvrir(0), 0)
        self.assertEqual(R.a_ouvrir(1), 1)
        self.assertEqual(R.a_ouvrir(10), 1)
        self.assertEqual(R.a_ouvrir(11), 2)
        self.assertEqual(R.a_ouvrir(40), 4)

    def test_lignes_du_conteneur(self):
        rows = [ligne_lci("a", "X", 500, 1.0, 200, [{"no": 1, "qty": 300}, {"no": 2, "qty": 200}]),
                ligne_lci("b", "Y", 50, 2.0, 0, [{"no": 2, "qty": 50}]),
                ligne_lci("c", "Z", 10, 3.0, 5, [{"no": 1, "qty": 10}], decision="Abandonné")]
        c1 = R.lignes_du_conteneur(rows, 1, True)
        self.assertEqual([(l["item_code"], l["qty"], l["cartons"]) for l in c1], [("X", 300, 2)])
        c2 = R.lignes_du_conteneur(rows, 2, True)
        self.assertEqual([(l["item_code"], l["qty"], l["cartons"]) for l in c2], [("X", 200, 1), ("Y", 50, 0)])
        sans_plan = R.lignes_du_conteneur(rows, 1, False)
        self.assertEqual([(l["item_code"], l["qty"]) for l in sans_plan], [("X", 500), ("Y", 50)])

    def test_hors_plan(self):
        rows = [ligne_lci("a", "X", 5, 1, parts=[{"no": 1, "qty": 5}]), ligne_lci("b", "Y", 5, 1, parts=[]),
                ligne_lci("c", "Z", 5, 1, parts=[], decision="Abandonné")]
        self.assertEqual(R.hors_plan(rows), ["Y"])

    def test_saisie(self):
        self.assertEqual(R.quantite_comptee(3, 95, 10), 295)
        self.assertEqual(R.quantite_comptee(0, 0, 7), 7)
        self.assertIsNone(R.controler_saisie(3, 95, 10, 2))
        self.assertTrue(R.controler_saisie(3, 0, 0, 0))            # un carton sans ses pièces
        self.assertTrue(R.controler_saisie(1, 5, 0, 6))            # plus d'abîmées que de pièces
        self.assertTrue(R.controler_saisie(-1, 5, 0, 0))

    def test_bilan_et_reste_a_faire(self):
        lignes = [{"marque": "A", "compte": 1, "qte_comptee": 10, "ecart": -2, "zone": "Z1", "abimees": 0},
                  {"marque": "B", "compte": 1, "qte_comptee": 5, "ecart": 1, "zone": None, "abimees": 1},
                  {"marque": "C", "compte": 1, "qte_comptee": 0, "ecart": -4, "zone": None, "abimees": 0},
                  {"marque": "D", "compte": 0}]
        b = R.bilan(lignes)
        self.assertEqual((b["nb_lignes"], b["nb_comptees"], b["nb_rangees"], b["nb_ecarts"]), (4, 3, 2, 3))
        self.assertEqual((b["manquants"], b["surplus"], b["abimees"]), (6, 1, 1))
        reste = R.reste_a_faire(lignes)
        self.assertEqual(len(reste), 2)                              # B pas rangé, D pas compté (C : rien reçu)
        self.assertTrue(reste[0].startswith("B"))
        self.assertTrue(reste[1].startswith("D"))

    def test_echeances(self):
        e = R.echeances("2027-03-01", 300, (7, 10, 14))
        self.assertEqual([(x["jusqu_au"], x["prime"]) for x in e],
                         [("2027-03-08", 300), ("2027-03-11", 150), ("2027-03-15", 60)])
        self.assertEqual(R.echeances(None, 300, (7, 10, 14)), [])

    def test_repartir_prix(self):
        comps = [("PP", 1, 3.092), ("UDF", 1, 3.724), ("CTO", 1, 3.724)]
        p = R.repartir_prix(4.3, comps, 3)
        self.assertAlmostEqual(sum(p), 4.3, places=9)               # le pack retombe juste
        self.assertLess(p[0], p[1])                                  # au prorata du dernier prix d'achat
        egal = R.repartir_prix(3.0, [("A", 1, 0), ("B", 2, 5)])     # un poids manque : parts égales
        self.assertAlmostEqual(egal[0], 1.0)
        self.assertAlmostEqual(1 * egal[0] + 2 * egal[1], 3.0)
        self.assertEqual(R.repartir_prix(5, []), [])

    def test_lignes_de_commande(self):
        lignes = [{"ligne": "l1", "item_code": "AP-X-SM", "qty": 10, "rate": 40, "qte_par_carton": 0, "cartons": 0},
                  {"ligne": "l2", "item_code": "P-QF", "qty": 500, "rate": 4.3, "qte_par_carton": 50, "cartons": 10}]
        compo = {"AP-X-SM": [("AP-X", 1.0, 0)], "P-QF": [("PP", 1.0, 3.092), ("UDF", 1.0, 3.724), ("CTO", 1.0, 3.724)]}
        out = R.lignes_de_commande(lignes, compo, {"l1": "MODEL A", "l2": "AQUAWORLD · P-QF"}, 3)
        self.assertEqual([(x["item_code"], x["qty"], x["marque"]) for x in out],
                         [("AP-X", 10, "MODEL A"), ("PP", 500, "AQUAWORLD · P-QF"), ("UDF", 500, "AQUAWORLD · P-QF"),
                          ("CTO", 500, "AQUAWORLD · P-QF")])
        self.assertEqual(out[0]["rate"], 40)
        self.assertAlmostEqual(sum(x["qty"] * x["rate"] for x in out), 10 * 40 + 500 * 4.3, places=6)
        self.assertEqual(out[1]["qte_par_carton"], 50)
        self.assertEqual(out[1]["de"], "P-QF")


class TestValideurs(unittest.TestCase):
    def test_moi_ou_nejib(self):
        self.assertTrue(R.peut_valider("aquaworld.servicing@gmail.com"))
        self.assertTrue(R.peut_valider("Administrator"))
        self.assertFalse(R.direction_autorisee("aquaworld.servicing@gmail.com"))   # il valide, il ne lance pas
        self.assertEqual(R._actions(frappe._dict(statut=R.A_VALIDER), False, True), ["valider", "renvoyer"])
        self.assertEqual(R._actions(frappe._dict(statut=R.A_VALIDER), False, False), [])
        self.assertEqual(R._actions(frappe._dict(statut=R.A_VALIDER), True, True), ["valider", "renvoyer", "annuler"])


class TestModeleSeulementALImport(unittest.TestCase):
    """« Ces trucs-là sont autorisés que pour les imports » : un modèle (AP-C…) sur un achat d'import passe, ailleurs non."""

    def _commande(self, fournisseur):
        from customization_app.stock_entrepots import magasin

        po = frappe.new_doc("Purchase Order")
        po.supplier, po.transaction_date, po.schedule_date = fournisseur, nowdate(), nowdate()
        po.flags.dont_auto_add_taxes = True
        po.append("items", {"item_code": self.modele, "qty": 1, "rate": 10, "warehouse": magasin(), "schedule_date": nowdate()})
        return po

    def setUp(self):
        self.modele = frappe.db.get_value("Item", {"has_variants": 1, "is_stock_item": 1, "is_purchase_item": 1, "disabled": 0})
        def fournisseur(condition):
            r = frappe.db.sql(f"""select name from tabSupplier where disabled = 0 and {condition}
                                  and ifnull(default_currency, '') in ('', 'TND') order by name limit 1""")
            return r[0][0] if r else None

        self.import_ = fournisseur("supplier_group = 'Importation'")
        self.local = fournisseur("ifnull(supplier_group, '') != 'Importation'")
        if not (self.modele and self.import_ and self.local):
            self.skipTest("données absentes")

    def test_import_oui_local_non(self):
        from customization_app.patches.override_get_item_details import achat_import

        self.assertTrue(achat_import(frappe._dict(doctype="Purchase Order", supplier=self.import_)))
        self.assertFalse(achat_import(frappe._dict(doctype="Purchase Order", supplier=self.local)))
        self.assertFalse(achat_import(frappe._dict(doctype="Sales Order", supplier=self.import_)))
        self._commande(self.import_).insert()
        with self.assertRaises(frappe.ValidationError) as e:
            self._commande(self.local).insert()
        self.assertIn("template", str(e.exception))


class TestPrime(unittest.TestCase):
    """Un conteneur « À valider » n'est pas payé ; validé, il l'est au trimestre du « Terminé »."""

    def test_a_valider_puis_valide(self):
        from customization_app import prime_stock_achats as PSA

        emp = frappe._dict(name="EMP-T")
        base = {"depuis": None, "delais_conteneur": (7, 10, 14)}
        c = {"employee": "EMP-T", "arrivee": "2026-11-02", "range_le": "2026-11-10", "montant": 300.0}
        attente = PSA.lignes(emp, 2026, "2026-01-01", "2026-12-31", {**base, "conteneurs": [{**c, "a_valider": True}]},
                             aujourd_hui="2026-11-20")
        self.assertEqual(len(attente), 1)
        self.assertEqual((attente[0]["prime"], attente[0]["termine"], attente[0]["trimestre"]), (0.0, False, None))
        self.assertEqual((attente[0]["jours"], attente[0]["part_delai"]), (8, 0.5))
        payee = PSA.lignes(emp, 2026, "2026-01-01", "2026-12-31", {**base, "conteneurs": [c]}, aujourd_hui="2026-11-20")
        self.assertEqual((payee[0]["prime"], payee[0]["trimestre"]), (150.0, "Q4"))


class TestSurLeSite(unittest.TestCase):
    """Le circuit sur une vraie liste du site (sautée si elle manque) : rien n'est gardé (rollback du lanceur)."""

    LISTE = "LCI-2026-00295"

    def setUp(self):
        if not frappe.db.exists("Liste Commande Import", self.LISTE):
            self.skipTest("liste absente")
        self.user = frappe.session.user
        frappe.set_user("Administrator")

    def tearDown(self):
        frappe.set_user(self.user)

    def _conteneur_commandable(self):
        r = R.commandes_de_la_liste(self.LISTE)
        for c in r["conteneurs"]:
            if not c["commande"] and not c["sans_article"] and not c["problemes"]:
                return c
        self.skipTest("aucun conteneur commandable")

    def test_circuit_complet(self):
        c = self._conteneur_commandable()
        po = frappe.get_doc("Purchase Order", R.creer_commande_achat(self.LISTE, c["no"], 3.0))
        self.assertEqual(po.docstatus, 0)
        self.assertEqual((po.custom_lci, po.custom_lci_conteneur), (self.LISTE, c["no"]))
        self.assertAlmostEqual(flt(po.net_total), c["montant"], places=2)   # quantités et prix retenus, packs compris
        self.assertEqual(flt(po.total_taxes_and_charges), 0)              # pas de TVA au fournisseur
        self.assertEqual(R.creer_commande_achat(self.LISTE, c["no"], 3.0), po.name)   # pas de doublon
        self.assertRaises(frappe.ValidationError, R.lancer, po.name, nowdate())       # brouillon : refusé
        po.submit()
        v = R.lancer(po.name, add_days(nowdate(), -2))
        self.assertEqual(frappe.db.get_value("Purchase Order", po.name, "custom_verification_conteneur"), v)
        fiche = frappe.get_doc(R.DOCTYPE, v)
        self.assertEqual(fiche.statut, R.EN_COURS)
        self.assertEqual(len(fiche.lignes), len(po.items))
        self.assertRaises(frappe.ValidationError, R.terminer, v)            # rien compté
        zone = R._zones()[0]["name"]
        saisies = [{"name": l.name, "cartons_recus": 0, "pieces_par_carton": 0, "pieces_en_plus": l.qte_attendue, "zone": zone}
                   for l in fiche.lignes]
        saisies[0]["pieces_en_plus"] = flt(fiche.lignes[0].qte_attendue) - 1
        saisies[0]["abimees"] = 1
        self.assertRaises(frappe.ValidationError, R.enregistrer, v,
                          json.dumps([{"name": fiche.lignes[0].name, "cartons_recus": 2, "pieces_par_carton": 0}]))
        d = R.enregistrer(v, json.dumps(saisies))
        self.assertEqual(d["bilan"]["nb_comptees"], len(fiche.lignes))
        self.assertEqual(d["bilan"]["nb_ecarts"], 1)
        self.assertEqual(R.terminer(v)["statut"], R.A_VALIDER)
        attente = [x for x in R.pour_la_prime(300) if x["verification"] == v]
        self.assertTrue(attente and attente[0]["a_valider"])
        nejib = next(iter(R.VALIDEURS))
        if frappe.db.get_value("User", nejib, "enabled"):
            frappe.set_user(nejib)                                          # « moi ou Nejib qui valide »
            self.assertRaises(frappe.PermissionError, R.annuler, v, "essai")   # annuler : la direction seulement
        res = R.valider(v)
        frappe.set_user("Administrator")
        pr = frappe.get_doc("Purchase Receipt", res["purchase_receipt"])
        self.assertEqual(pr.docstatus, 0)                                    # brouillon : le stock ne bouge pas
        self.assertAlmostEqual(flt(pr.items[0].qty), flt(fiche.lignes[0].qte_attendue) - 2)   # −1 manquant, −1 abîmé
        self.assertEqual(flt(pr.total_taxes_and_charges), 0)
        valide = [x for x in R.pour_la_prime(300) if x["verification"] == v][0]
        self.assertFalse(valide["a_valider"])
        self.assertEqual(valide["range_le"], nowdate())

    def test_aveugle_pour_celui_qui_compte(self):
        c = self._conteneur_commandable()
        po = frappe.get_doc("Purchase Order", R.creer_commande_achat(self.LISTE, c["no"], 3.0))
        po.submit()
        v = R.lancer(po.name, nowdate())
        hedi =frappe.db.get_value("Employee", R.responsable_par_defaut(), "user_id") if R.responsable_par_defaut() else None
        if not hedi:
            self.skipTest("pas d'employé en mode Stock & achats")
        frappe.set_user(hedi)
        d = R.detail(v)
        self.assertFalse(d["direction"])
        self.assertTrue(all(l["qte_attendue"] is None and l["qte_par_carton"] is None for l in d["lignes"]))
        self.assertRaises(frappe.PermissionError, R.valider, v)


if __name__ == "__main__":
    unittest.main()
