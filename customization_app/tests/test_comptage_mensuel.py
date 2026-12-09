import json
import random
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import comptage_mensuel as C
from customization_app import prime_stock_achats as P


class TestControleMensuel(unittest.TestCase):
    def test_tirage_valeur_rotation_et_accessoires_sans_doublon(self):
        def case(zone, code, valeur, depot):
            return dict(zone=zone, code=code, libelle=code, attendu=valeur, taux=1,
                        groupe="Accessoires", entrepot=depot)
        magasin = [case(z, z, valeur, "Mag") for z, valeur in (("A", 10), ("B", 75), ("C", 15))]
        hall = [case("H" + str(i % 4), str(i), 1, "Hall") for i in range(10)]
        f = C._choisir(magasin, hall, {"Accessoires"}, {("Mag", "A"): 1, ("Mag", "B"): 2}, random.Random(17), C.TRIMESTRIEL)
        self.assertEqual(f["magasin"][0], "C")
        self.assertGreaterEqual(f["couverture"], .7 * f["valeur"])
        self.assertEqual((len(set(f["hall"])), len(set(f["accessoires"]))), (3, 5))
        attendu = [l for l in hall if l["zone"] in f["hall"] or l["code"] in f["accessoires"]]
        self.assertCountEqual([l for l in f["lignes"] if l["entrepot"] == "Hall"], attendu)

    def test_publication_stable_et_ouverte_apres_le_25(self):
        for m in range(1, 13):
            mois = f"2027-{m:02d}-01"
            date = C.date_publication("EMP", mois)
            if m == 12:
                self.assertEqual(date.isoformat(), "2027-12-13")
            else:
                self.assertTrue(20 <= date.day <= 25)
            self.assertEqual(date, C.date_publication("EMP", mois))
            for jour, visible in ((date.day - 1, False), (date.day, True), (27, True)):
                with patch.object(C, "nowdate", return_value=f"2027-{m:02d}-{jour}"):
                    self.assertEqual(C._publie("EMP", mois), visible)

    def test_calendrier_et_exception_2026(self):
        attendu = [C.MENSUEL, C.MENSUEL, C.TRIMESTRIEL] * 3 + [C.MENSUEL, C.MENSUEL, C.ANNUEL]
        self.assertEqual([C.type_comptage(f"2027-{m:02d}-01") for m in range(1, 13)], attendu)
        self.assertEqual(C.type_comptage("2026-12-01"), C.TRIMESTRIEL)
        self.assertEqual(C.date_publication("EMP", "2029-12-01").isoformat(), "2029-12-10")
        self.assertTrue(20 <= C.date_publication("EMP", "2026-12-01").day <= 25)

    def test_mensuel_trimestriel_et_annuel_integral(self):
        def case(depot, i, qte):
            return dict(entrepot=depot, zone=f"Z{i}", code=f"A{i}", libelle=str(i), attendu=qte,
                        taux=1, groupe="Accessoires")

        mag = [case("Mag", i, 10) for i in range(10)]
        hall = [case("Hall", i, 2) for i in range(6)]
        historique = {("Mag", f"A{i}"): 100 for i in range(7)}
        for regime, nb in [(C.MENSUEL, 3), (C.TRIMESTRIEL, 7)]:
            f = C._choisir(mag, hall, {"Accessoires"}, historique, random.Random(4), regime)
            self.assertEqual((len(f["magasin"]), f["couverture"]), (nb, nb * 10))
            self.assertEqual(set(f["magasin"][:3]), {"Z7", "Z8", "Z9"})
            self.assertEqual((len(f["hall"]), len(f["accessoires"])), (3, 5))
        mag += [case("Mag", 10, 0), case("Mag", 11, -1)]
        hall = [case("Hall", 0, 0), dict(case("Hall", 1, -2), zone=C.inventaire.SANS_ZONE)]
        f = C._choisir(mag, hall, set(), {}, random.Random(4), C.ANNUEL)
        self.assertCountEqual(f["lignes"], mag + hall)
        self.assertEqual(f["objectif"], 100)
        self.assertEqual(f["couverture"], f["valeur"])

    def test_publication_immediate_limitee_a_la_fiche(self):
        with patch.object(C, "nowdate", return_value="2026-12-09"):
            self.assertTrue(C._publie("EMP", "2026-12-01", "2026-12-09"))
            self.assertFalse(C._publie("AUTRE", "2026-12-01"))
            self.assertFalse(C._publie("EMP", "2027-01-01"))

    def test_publication_notifie_une_fois_et_conserve_le_validateur_designe(self):
        from unittest.mock import Mock
        doc = frappe._dict(employee="E", statut=C.OUVERT, validateur="Jamel", save=Mock())
        with patch.object(C, "_alerter") as alerte:
            C._publier_fiche(doc)
            C._publier_fiche(doc)
            alerte.assert_called_once_with(doc, "E", "compter")
        self.assertEqual(doc.validateur, "Jamel")

    def test_negatifs_hors_tirage_et_zone_seule(self):
        def case(code, depot, zone, qte, solde):
            return dict(code=code, entrepot=depot, zone=zone, attendu=qte, solde_depot=solde)
        a = case("A", "Hall", "H1", 1, -2)
        b = case("A", "Hall", "H2", -3, -2)
        c = case("C", "Magasin", "M1", -1, 5)
        positif = case("D", "Magasin", "M2", 2, 2)
        feuille = {"lignes": [dict(a, compte=2)]}
        with patch.object(C, "_passage_negatif", return_value={"numero": "BL-1"}) as trace:
            self.assertTrue(C._completer_negatifs(feuille, [a,b,c,positif]))
            self.assertFalse(C._completer_negatifs(feuille, [a,b,c,positif]))
            trace.assert_called_once_with("Hall", "A")
        self.assertEqual(len(feuille["lignes"]), 3)
        self.assertEqual(feuille["lignes"][0]["compte"], 2)
        self.assertIsNone(feuille["lignes"][2]["negatif"]["piece"])

    @patch.object(C.defectueux, "completer", return_value=False)
    def test_autres_zones_du_meme_article_et_du_meme_depot(self, completer):
        def case(depot, zone, code):
            return dict(entrepot=depot, zone=zone, code=code, attendu=3, solde_depot=6)

        cases = [case("Magasin", "A", "X"), case("Magasin", "B", "X"), case("Hall", "H", "X"),
                 case("Magasin", "B", "Y"), case("Magasin", "C", "Y")]
        feuille = {"lignes": [dict(cases[0], compte=0)]}
        self.assertTrue(C._completer_emplacements(feuille, cases))
        self.assertEqual(feuille["lignes"], [dict(cases[0], compte=0), cases[1]])
        self.assertFalse(C._completer_emplacements(feuille, cases))
        self.assertNotIn("compte", feuille["lignes"][1])

    def test_zone_oubliee_a_la_soumission_et_a_la_validation(self):
        a = dict(entrepot="Magasin", code="C-3.2", zone="B3", attendu=5, taux=1)
        b = dict(a, zone="MAG-ZON-03", attendu=3)
        doc = frappe._dict(mois="2026-12-01", modified="v1", statut=C.OUVERT, employee="E",
                           save=Mock(), feuille=json.dumps({"lignes": [dict(a, compte=8), b]}))
        with patch.object(C, "_charger", return_value=(doc, {"compteur": True, "validateur": True})), \
                patch.object(C, "_cases_controle", return_value=([a, b], [])), patch.object(C, "_alerter") as alerte:
            with self.assertRaises(frappe.ValidationError):
                C.enregistrer("test", "v1", {}, soumettre=1)
            doc.save.assert_not_called()
            # Ancienne fiche soumise sans la seconde zone.
            doc.statut = C.SOUMIS
            doc.feuille = json.dumps({"lignes": [dict(a, compte=8)]})
            C.verifier("test", "v1", 1)
            self.assertEqual(doc.statut, C.OUVERT)
            lignes = json.loads(doc.feuille)["lignes"]
            self.assertEqual(lignes, [dict(a, compte=8), b])
            self.assertIsNone(doc.ecart_net)
            alerte.assert_called_once_with(doc, "E", "reprendre")
            # Zéro saisi explicitement : huit pièces comptées et huit attendues dans le dépôt.
            lignes[1]["compte"] = 0
            doc.statut, doc.feuille = C.SOUMIS, json.dumps({"lignes": lignes})
            C.verifier("test", "v1", 1)
            self.assertEqual((doc.statut, doc.valeur_comptee, doc.ecart_net), (C.VALIDE, 8, 0))

    def test_articles_du_recomptage_par_depot(self):
        lignes = [
            dict(code="A", entrepot="Magasin", ecart=-3),
            dict(code="A", entrepot="Magasin", ecart=3),
            dict(code="A", entrepot="Hall", ecart=-1),
            dict(code="B", entrepot="Magasin", ecart=2),
            dict(code="C", entrepot="Défectueux", ecart=-5, defectueux=True),
        ]
        selection = C.inventaires_comptage.articles_en_ecart(lignes)
        self.assertEqual(selection, {"Hall": {"A": [lignes[2]]}, "Magasin": {"B": [lignes[3]]}})

    def test_perte_defectueux_reservee_et_apres_validation(self):
        D = C.defectueux
        with patch.object(frappe, "session", frappe._dict(user="Administrator")):
            with self.assertRaises(frappe.PermissionError):
                D.creer("controle", "v1", {"A": 1})
        for etat in (C.OUVERT, C.SOUMIS):
            with patch.object(frappe, "session", frappe._dict(user=D.DECIDEUR)), \
                    patch.object(C, "_charger", return_value=(frappe._dict(statut=etat), {})):
                with self.assertRaises(frappe.ValidationError):
                    D.creer("controle", "v1", {"A": 1})

    def test_defectueux_limite_aux_articles_comptes_et_pertes_effectives(self):
        feuille = {"lignes": [{"code": "A", "compte": 6, "defectueux": True},
                              {"code": "A", "compte": 100}, {"code": "B", "compte": 10}],
                   "pertes_defectueux": [{"piece": "P", "quantites": {"A": 2}},
                                         {"piece": "ANNULEE", "quantites": {"A": 1}}]}
        with patch.object(frappe, "get_all", return_value=["P"]):
            self.assertEqual(C.defectueux.reste_valide(feuille), {"A": 4})

    def test_prime_seulement_apres_validation(self):
        sa = dict(bloc_stock=60, ecart_max=.01, verifications_min=.9)
        for statut, ecart, total in ((C.SOUMIS, 0, 0), (C.VALIDE, -1, 60), (C.VALIDE, -1.01, 40)):
            doc = frappe._dict(statut=statut, ecart_net=ecart, valeur_comptee=100)
            with self.subTest(statut=statut, ecart=ecart), patch.object(frappe.db, "get_value", return_value=doc), \
                    patch.object(P, "_verifications", return_value={"faites": 9, "prevues": 10}):
                ligne = P._bloc_stock_mensuel("E", "2026-12-01", "2026-12-31", "Q4", sa, True)
                self.assertEqual(ligne["prime"], total)

