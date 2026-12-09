"""Frais d'approche d'un conteneur d'import (frais_approche.py) : répartition, prix de revient, bons de frais
d'approche à la réception.

Dans le site, sans `bench run-tests` (qui vide tabItem Price sur le dev) : un module unittest lancé avec frappe
connecté, commit neutralisé et rollback à la fin.
"""

import json
import unittest

import frappe
from frappe.utils import add_days, flt, nowdate

from customization_app import frais_approche as F
from customization_app import reception_conteneur as R


def article(cle, qty, valeur, volume=0.0, groupes=("Tout",)):
    return {"cle": cle, "item_code": cle, "qty": qty, "valeur": valeur, "volume": volume, "groupes": list(groupes)}


def frais(type_, valeur, mode="montant", reel=0, repartition=None, famille=None, compte=None):
    return F.normaliser([{"type": type_, "valeur": valeur, "mode": mode, "reel": reel, "repartition": repartition,
                          "famille": famille, "compte": compte}], garder_vides=True)[0]


class TestPur(unittest.TestCase):
    def test_normaliser(self):
        lignes = F.normaliser([{"type": "Douane ?", "valeur": 5}, {"type": "Transitaire", "valeur": 0, "reel": 0},
                               {"type": "Transport maritime", "valeur": 900, "mode": "pct?"}])
        self.assertEqual([(l["type"], l["mode"], l["repartition"]) for l in lignes],
                         [("Autre", "montant", "valeur"), ("Transport maritime", "montant", "volume")])
        vides = F.normaliser([{"type": t} for t in F.TYPES], garder_vides=True)
        self.assertEqual(len(vides), len(F.TYPES))
        self.assertEqual(F.normaliser([{"type": "Frais LC", "valeur": -3, "reel": 10}])[0]["valeur"], 0)

    def test_repartir(self):
        p = F.repartir(100, [1, 1, 1])
        self.assertAlmostEqual(sum(p), 100, places=9)                  # l'arrondi retombe juste
        self.assertEqual(sorted(p), [33.333, 33.333, 33.334])
        self.assertIsNone(F.repartir(50, [0, 0]))
        self.assertEqual(F.repartir(10, [0, 4, 1]), [0.0, 8.0, 2.0])

    def test_montants_pourcentage_reel_et_famille(self):
        arts = [article("A", 10, 1000, groupes=("Tout", "Pompes")), article("B", 5, 3000)]
        m = F.montants([frais("Droits de douane", 10, "pct"), frais("Droits de douane", 20, "pct", famille="Pompes"),
                        frais("Transitaire", 500, reel=620)], arts)
        self.assertEqual([x["montant"] for x in m], [400, 200, 620])   # 10 % de tout, 20 % des pompes, le réel
        self.assertEqual(m[2]["estime"], 500)

    def test_ventiler_volume_et_replis(self):
        arts = [article("A", 10, 1000, volume=2), article("B", 5, 3000, volume=0), article("C", 1, 1000, volume=6)]
        f = [frais("Transport maritime", 800)]
        parts, infos = F.ventiler(f, F.montants(f, arts), arts)
        self.assertEqual(parts[0], [200.0, 0.0, 600.0])                 # au volume
        self.assertIn("sans volume", infos[0]["alerte"])                # B ne porte rien : signalé
        sans = [article("A", 10, 1000), article("B", 5, 3000)]
        parts, infos = F.ventiler(f, F.montants(f, sans), sans)
        self.assertEqual(parts[0], [200.0, 600.0])                      # aucun volume : à la valeur
        self.assertEqual(infos[0]["cle"], "valeur")
        self.assertTrue(infos[0]["alerte"])
        g = [frais("Droits de douane", 100, famille="Filtres")]
        parts, infos = F.ventiler(g, F.montants(g, sans), sans)
        self.assertFalse(infos[0]["reparti"])                            # aucun article de la famille

    def test_calculer_prix_de_revient(self):
        # Elestar, mars 2026, en raccourci : 61 006,277 DT de marchandise, 7 355,174 DT de frais.
        arts = [article("P1", 100, 40000, volume=8), article("P2", 50, 21006.277, volume=2)]
        lignes = [frais("Droits de douane", 5493.717), frais("Transitaire", 1461.293),
                  frais("Frais LC", 400.164), frais("Transport maritime", 0)]
        c = F.calculer(arts, lignes)
        self.assertAlmostEqual(c["total_frais"], 7355.174, places=6)
        self.assertAlmostEqual(c["valeur"] + c["total_frais"], sum(a["revient"] for a in c["articles"]), places=6)
        self.assertAlmostEqual(c["coefficient"], 1.1206, places=4)
        p1 = c["articles"][0]
        self.assertAlmostEqual(p1["revient_unitaire"], (40000 + p1["frais"]) / 100, places=3)
        self.assertEqual(c["non_reparti"], 0)

    def test_bons_un_par_compte(self):
        arts = [article("A", 10, 1000, volume=1), article("B", 10, 3000, volume=3)]
        lignes = [frais("Droits de douane", 400), frais("Transport maritime", 800), frais("Frais LC", 100)]
        m = F.montants(lignes, arts)
        parts, _infos = F.ventiler(lignes, m, arts)
        b = F.bons(lignes, m, parts, {"Droits de douane": "CIV", "Transport maritime": "CIV", "Frais LC": "LC"})
        self.assertEqual([(x["compte"], x["montant"]) for x in b], [("CIV", 1200), ("LC", 100)])
        self.assertEqual(b[0]["parts"], [300.0, 900.0])                 # 100 + 200 / 300 + 600
        self.assertAlmostEqual(sum(b[0]["parts"]), b[0]["montant"], places=9)
        self.assertEqual(len(b[0]["detail"]), 2)

    def test_empreinte(self):
        a = [{"type": "Transitaire", "valeur": 500}]
        self.assertEqual(F.empreinte(a), F.empreinte(F.normaliser(a)))
        self.assertNotEqual(F.empreinte(a), F.empreinte([{"type": "Transitaire", "valeur": 500, "reel": 480}]))

    def test_volume_des_lignes_de_commande(self):
        rows = [{"name": "a", "item_code": "X", "item_name": "X", "qty": 500, "qty_cible": 0, "prix_fournisseur": 1.0,
                 "prix_cible_negocie": 0, "qty_par_carton": 100, "decision": "Accepté", "volume_ligne_m3": 5.0,
                 "repartition_conteneurs": json.dumps([{"no": 1, "qty": 300}, {"no": 2, "qty": 200}])}]
        c1 = R.lignes_du_conteneur(rows, 1, True)
        self.assertAlmostEqual(c1[0]["volume"], 3.0)                    # 300 / 500 du volume de la ligne
        lignes = [{"ligne": "l2", "item_code": "P-QF", "qty": 10, "rate": 4.0, "qte_par_carton": 0, "cartons": 0,
                   "volume": 1.0}]
        compo = {"P-QF": [("PP", 1.0, 1.0), ("UDF", 1.0, 3.0)]}
        out = R.lignes_de_commande(lignes, compo, {}, 3)
        self.assertAlmostEqual(sum(x["volume"] for x in out), 1.0)
        self.assertAlmostEqual(out[0]["volume"], 0.25)                  # au prorata du montant des composants


class TestSurLeSite(unittest.TestCase):
    """De la commande au stock, sur une vraie liste du site (sautée si elle manque) : rien n'est gardé (rollback)."""

    LISTE = "LCI-2026-00295"

    def setUp(self):
        if not frappe.db.exists("Liste Commande Import", self.LISTE):
            self.skipTest("liste absente")
        self.user = frappe.session.user
        frappe.set_user("Administrator")
        frappe.db.savepoint("frais_approche")          # chaque essai retrouve les conteneurs libres

    def tearDown(self):
        frappe.db.rollback(save_point="frais_approche")
        frappe.set_user(self.user)

    def _commande(self):
        for c in R.commandes_de_la_liste(self.LISTE)["conteneurs"]:
            if not c["commande"] and not c["sans_article"] and not c["problemes"]:
                return frappe.get_doc("Purchase Order", R.creer_commande_achat(self.LISTE, c["no"], 3.0))
        self.skipTest("aucun conteneur commandable")

    def _recevoir(self, po):
        v = R.lancer(po.name, add_days(nowdate(), -1))
        fiche = frappe.get_doc(R.DOCTYPE, v)
        zone = R._zones()[0]["name"]
        saisies = [{"name": l.name, "cartons_recus": 0, "pieces_par_carton": 0, "pieces_en_plus": l.qte_attendue,
                    "zone": zone} for l in fiche.lignes]
        saisies[0]["abimees"] = 1
        R.enregistrer(v, json.dumps(saisies))
        R.terminer(v)
        return R.valider(v)["purchase_receipt"]

    def test_de_la_commande_au_stock(self):
        po = self._commande()
        self.assertTrue(any(flt(it.custom_volume_m3) > 0 for it in po.items))   # volumes de la liste reportés
        e = F.etat(po.name)
        self.assertFalse(e["enregistre_le"])
        self.assertTrue(e["frais"])                                    # proposés (ou une ligne vide par type)
        lignes = [{"type": "Droits de douane", "mode": "pct", "valeur": 10},
                  {"type": "Transport maritime", "valeur": 3000},
                  {"type": "Transitaire", "valeur": 1200}]
        e = F.enregistrer(po.name, json.dumps(lignes))
        valeur = e["calcul"]["valeur"]
        attendu = flt(valeur * 0.10, 3) + 4200
        self.assertAlmostEqual(e["calcul"]["total_frais"], attendu, places=3)
        self.assertEqual(F.resume(po.name)["statut"], "estimes")
        po.reload()
        po.submit()
        pr = self._recevoir(po)
        self.assertEqual(frappe.db.get_value("Purchase Receipt", pr, "docstatus"), 0)
        self.assertRaises(frappe.ValidationError, F.appliquer, po.name)   # rien de reçu en stock encore
        F.valider_reception(pr)
        self.assertEqual(frappe.db.get_value("Purchase Receipt", pr, "docstatus"), 1)
        e = F.etat(po.name)
        self.assertTrue(e["applique"] and e["applique"]["a_jour"])
        verse = sum(flt(x) for x in frappe.get_all("Purchase Receipt Item", filters={"parent": pr},
                                                   pluck="landed_cost_voucher_amount"))
        self.assertAlmostEqual(verse, attendu, places=2)                # tout dans la valeur du stock, abîmée exclue
        # Une facture arrivée après : le réel remplace l'estimé, les bons sont refaits.
        anciens = [b["lcv"] for b in e["applique"]["bons"]]
        lignes[2]["reel"] = 1500
        e = F.enregistrer(po.name, json.dumps(lignes))
        self.assertFalse(e["applique"]["a_jour"])
        self.assertEqual(F.resume(po.name)["statut"], "a_mettre_a_jour")
        e = F.appliquer(po.name)
        self.assertTrue(e["applique"]["a_jour"])
        self.assertTrue(all(frappe.db.get_value("Landed Cost Voucher", n, "docstatus") == 2 for n in anciens))
        verse = sum(flt(x) for x in frappe.get_all("Purchase Receipt Item", filters={"parent": pr},
                                                   pluck="landed_cost_voucher_amount"))
        self.assertAlmostEqual(verse, attendu + 300, places=2)
        e = F.retirer(po.name)
        self.assertIsNone(e["applique"])
        verse = sum(flt(x) for x in frappe.get_all("Purchase Receipt Item", filters={"parent": pr},
                                                   pluck="landed_cost_voucher_amount"))
        self.assertAlmostEqual(verse, 0, places=3)

    def test_reservee_a_la_direction(self):
        po = self._commande()
        nejib = next(iter(R.VALIDEURS))
        if not frappe.db.get_value("User", nejib, "enabled"):
            self.skipTest("compte de Nejib absent")
        frappe.set_user(nejib)
        self.assertRaises(frappe.PermissionError, F.etat, po.name)
        self.assertEqual(F.pour_commande(po.name), {})

    def test_frais_lc_classes_par_la_banque(self):
        po = self._commande()
        lc = F.etat(po.name)["frais_lc_banque"]
        if not lc.get("noms_disponibles"):
            self.skipTest("aucun frais de LC classé pour ce fournisseur")
        ligne = {"type": "Frais LC", "mode": "montant", "valeur": lc["disponible"], "reel": lc["disponible"],
                 "ecritures": lc["noms_disponibles"]}
        e = F.enregistrer(po.name, json.dumps([ligne]))
        self.assertEqual(e["frais_lc_banque"]["disponible"], 0)        # repris ici : plus rien à reprendre
        self.assertTrue(all(x["ici"] for x in e["frais_lc_banque"]["ecritures"] if x["name"] in ligne["ecritures"]))
        self.assertEqual(e["frais"][0]["compte"] or F.comptes_par_defaut(po.company)["Frais LC"],
                         F.comptes_par_defaut(po.company)["Frais LC"])
        autre = self._commande()                                         # un autre conteneur du même fournisseur
        self.assertRaises(frappe.ValidationError, F.enregistrer, autre.name, json.dumps([ligne]))
