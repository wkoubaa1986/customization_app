"""Une pièce, une ligne : un paiement qui règle plusieurs commandes n'est compté qu'une fois (16/12/2026, audit n° 76).

Cas réel : FM WATER PLUS, ACC-PAY-2026-09024, UN chèque de 1 700,500 = 1 275 sur SAL-ORD-2026-05106 (du jour) +
425,500 sur SAL-ORD-2026-04966 (du 09/12). Avant : la commande du jour portait le chèque entier (trop-payé affiché),
l'autre part était invisible, et deux commandes de la même caisse auraient attendu 3 401 pour un seul chèque.

Tests purs (aucune écriture). Lancer dans le site, jamais `bench run-tests` : `unittest
customization_app.tests.test_caisse_piece_plusieurs_commandes` depuis frappe-bench/sites, commit neutralisé."""
import json
import unittest
from unittest import mock

import frappe

from customization_app import caisse_paiements as CP
from customization_app import rapport_caisse_journaliere as R

FM = {"lignes": [
    {"doctype": "Sales Order", "name": "SO-05106", "date": "2026-12-16", "montant": 1275.0, "commandes": ["SO-05106"]},
    {"doctype": "Sales Order", "name": "SO-04966", "date": "2026-12-09", "montant": 425.5, "commandes": ["SO-04966"]},
], "non_affecte": 0.0}


def paiement(nom, montant, part, mode="Chèque", auteur="Jamel Aloui", **kw):
    return dict({"name": nom, "mode": mode, "amount": montant, "part": part, "auteur": auteur,
                 "hors_periode": False}, **kw)


class TestPart(unittest.TestCase):
    def test_part_de_chaque_commande(self):
        self.assertEqual(R.part_de_la_commande(FM, "SO-05106", 1700.5), 1275.0)
        self.assertEqual(R.part_de_la_commande(FM, "SO-04966", 1700.5), 425.5)

    def test_sans_ventilation_lisible_la_piece_entiere(self):
        self.assertEqual(R.part_de_la_commande(None, "SO-1", 80), 80.0)
        self.assertEqual(R.part_de_la_commande({"lignes": []}, "SO-1", 80), 80.0)
        # Aucune ligne sur cette commande (ne devrait pas arriver) : la pièce, plutôt qu'un paiement à zéro.
        self.assertEqual(R.part_de_la_commande(FM, "SO-AUTRE", 1700.5), 1700.5)

    def test_facture_de_deux_commandes(self):
        rep = {"lignes": [{"doctype": "Sales Invoice", "name": "SINV-1", "date": "", "montant": 300.0,
                           "commandes": ["SO-1", "SO-2"]}]}
        # Aucune ventilation plus fine n'existe : chaque commande lit la ligne de sa facture.
        self.assertEqual(R.part_de_la_commande(rep, "SO-1", 300), 300.0)
        self.assertEqual(R.part_de_la_commande(rep, "SO-2", 300), 300.0)


class TestPorteur(unittest.TestCase):
    def test_caisse_de_l_auteur(self):
        occ = [{"employe": "Salma", "sales_order": "A", "part": 900, "auteur": "Jamel"},
               {"employe": "Jamel", "sales_order": "B", "part": 100, "auteur": "Jamel"}]
        self.assertEqual(R.choisir_porteur(occ), 1)

    def test_sinon_la_plus_grosse_part_puis_la_premiere(self):
        occ = [{"employe": "Salma", "sales_order": "A", "part": 100, "auteur": "Administrator"},
               {"employe": "Badis", "sales_order": "B", "part": 900, "auteur": "Administrator"}]
        self.assertEqual(R.choisir_porteur(occ), 1)
        occ[1]["part"] = 100
        self.assertEqual(R.choisir_porteur(occ), 0)


class TestUneLigneParPiece(unittest.TestCase):
    def test_deux_commandes_de_la_meme_caisse_un_seul_cheque(self):
        employes = [{"employe": "Jamel Aloui", "orders": [
            {"sales_order": "SO-05106", "payments": [paiement("PE-09024", 1700.5, 1275.0, repartition=FM["lignes"])]},
            {"sales_order": "SO-04966", "payments": [paiement("PE-09024", 1700.5, 425.5, repartition=FM["lignes"])]},
        ]}]
        R.une_ligne_par_piece(employes)
        o1, o2 = employes[0]["orders"]
        self.assertEqual([p["name"] for p in o1["payments"]], ["PE-09024"])        # la plus grosse part
        self.assertEqual(o2["payments"], [])
        self.assertEqual(o2["paiements_ailleurs"][0]["part"], 425.5)
        self.assertEqual(o2["paiements_ailleurs"][0]["compte_sous"], {"commande": "SO-05106", "caisse": "Jamel Aloui"})
        # Avant : 3 401,000 attendus pour un chèque de 1 700,500.
        self.assertEqual(R.totaux_des_commandes(employes[0]["orders"]), {"Chèque": 1700.5})

    def test_deux_caisses_compte_chez_l_auteur(self):
        employes = [
            {"employe": "Salma Ben Saïd", "orders": [{"sales_order": "A", "payments": [paiement("PE-1", 500, 400)]}]},
            {"employe": "Jamel Aloui", "orders": [{"sales_order": "B", "payments": [paiement("PE-1", 500, 100)]}]},
        ]
        R.une_ligne_par_piece(employes)
        self.assertEqual(R.totaux_des_commandes(employes[0]["orders"]), {})
        self.assertEqual(R.totaux_des_commandes(employes[1]["orders"]), {"Chèque": 500})
        self.assertEqual(employes[0]["orders"][0]["paiements_ailleurs"][0]["compte_sous"]["caisse"], "Jamel Aloui")

    def test_une_seule_commande_rien_ne_change(self):
        employes = [{"employe": "Jamel Aloui", "orders": [
            {"sales_order": "SO-05106", "payments": [paiement("PE-09024", 1700.5, 1275.0, repartition=FM["lignes"])]}]}]
        R.une_ligne_par_piece(employes)
        self.assertNotIn("paiements_ailleurs", employes[0]["orders"][0])
        # La caisse compte la PIÈCE reçue : 1 700,500, le chèque à remettre.
        self.assertEqual(R.totaux_des_commandes(employes[0]["orders"]), {"Chèque": 1700.5})

    def test_avance_hors_periode_jamais_comptee(self):
        orders = [{"payments": [paiement("PE-1", 50, 50, mode="Espèces", hors_periode=True),
                                paiement("PE-2", 20, 20, mode="Espèces")]}]
        self.assertEqual(R.totaux_des_commandes(orders), {"Espèces": 20})


class TestCompteSansCompte(unittest.TestCase):
    def test_employe_sans_compte_ne_prend_aucune_commande(self):
        with mock.patch.object(frappe.db, "sql", side_effect=AssertionError("aucune requête attendue")):
            self.assertEqual(R._unbilled_sos(None, "2026-12-16", "2026-12-16"), [])
            self.assertEqual(R._unbilled_sos("", "2026-12-16", "2026-12-16"), [])


class TestPrisParUneClotureJamaisPerdu(unittest.TestCase):
    """Audit n° 76, C2 : un paiement pris par la clôture de A, que le rapport range aujourd'hui chez B, ne comptait plus
    nulle part (« déjà compté » chez B, sauté chez A)."""

    def setUp(self):
        # Cache froid + `frappe.db.sql` simulé : remplir d'abord le cache des applications et des hooks (voir
        # test_caisse_suivi_paiements, 02/12/2026).
        frappe.get_installed_apps()
        frappe.get_hooks()

    def _appliquer(self, employes, anciens, grand, lignes_clotures, prises=None):
        lien = {"PE-1": {"cloture": "CLO-A", "caisse": "Salma", "date": "2026-12-16"}}
        clotures = [] if prises is None else [frappe._dict(
            name="CLO-A", caisse="Salma", date_cloture="2026-12-16", paiements_pris=json.dumps(prises))]
        with mock.patch.object(CP, "_champ_existe", return_value=True), \
                mock.patch.object(CP, "liens", return_value=lien), \
                mock.patch.object(frappe.db, "has_column", return_value=True), \
                mock.patch.object(frappe.db, "sql", side_effect=[clotures, lignes_clotures]), \
                mock.patch.object(frappe.utils, "get_fullname", return_value="Salma Ben Saïd"):
            CP.appliquer_clotures(employes, anciens, grand, "2026-12-16", "2026-12-16")

    def test_repris_chez_sa_cloture(self):
        employes = [{"employe": "Jamel", "total": 555.0, "totaux_par_mode": {"Espèces": 555.0}, "orders": [
            {"payments": [{"name": "PE-1", "mode": "Espèces", "amount": 555.0}]}]}]
        anciens = {"paiements": []}
        grand = {"Espèces": 555.0}
        ligne = frappe._dict(name="PE-1", posting_date="2026-12-16", creation_date="2026-12-16", owner="salma@x",
                             party="C", party_name="Client", mode_of_payment="Espèces", paid_to="Espèces - A&S",
                             paid_amount=555.0, reference_no="", cloture="CLO-A", caisse="Salma",
                             date_cloture="2026-12-16", exclu=0)
        self._appliquer(employes, anciens, grand, [ligne])
        self.assertEqual(employes[0]["totaux_par_mode"]["Espèces"], 0)          # plus chez Jamel
        self.assertEqual([p["name"] for p in anciens["paiements"]], ["PE-1"])  # mais chez Salma, sa clôture
        self.assertEqual(anciens["paiements"][0]["saisi_par"], "Salma")
        self.assertTrue(anciens["paiements"][0]["repris"]["deplace"])
        self.assertEqual(anciens["total"], 555.0)

    def test_compte_a_sa_place_pas_de_doublon(self):
        employes = [{"employe": "Salma", "total": 555.0, "totaux_par_mode": {"Espèces": 555.0}, "orders": [
            {"payments": [{"name": "PE-1", "mode": "Espèces", "amount": 555.0}]}]}]
        anciens = {"paiements": []}
        ligne = frappe._dict(name="PE-1", posting_date="2026-12-16", creation_date="2026-12-16", owner="salma@x",
                             party="C", party_name="Client", mode_of_payment="Espèces", paid_to="Espèces - A&S",
                             paid_amount=555.0, reference_no="", cloture="CLO-A", caisse="Salma",
                             date_cloture="2026-12-16", exclu=0)
        self._appliquer(employes, anciens, {"Espèces": 555.0}, [ligne])
        self.assertEqual(employes[0]["totaux_par_mode"]["Espèces"], 555.0)
        self.assertEqual(anciens["paiements"], [])

    def test_copie_datee_apres_reste_sautee_mais_original_compte(self):
        # La copie hors période reste en détail. Elle ne doit plus masquer le chèque d'origine du comptage.
        employes = [{"employe": "Salma", "total": 0.0, "totaux_par_mode": {}, "orders": [
            {"payments": [{"name": "PE-1", "mode": "Chèque", "amount": 194.0, "hors_periode": True}]}]}]
        anciens = {"paiements": []}
        ligne = frappe._dict(name="PE-1", posting_date="2026-12-17", creation_date="2026-12-18", owner="x",
                             party="C", party_name="Client", mode_of_payment="Chèque", paid_to="Zitouna",
                             paid_amount=194.0, reference_no="", cloture="CLO-A", caisse="Salma",
                             date_cloture="2026-12-16", exclu=0)
        prises = [{"name": "PE-original", "mode": "Chèque", "montant": 194.0}]
        self._appliquer(employes, anciens, {}, [ligne], prises)
        self.assertEqual(anciens["total"], 194.0)
        self.assertEqual(CP.pris_par({"employees": employes, "anciens": anciens}, "Salma"), prises)


if __name__ == "__main__":
    unittest.main()
