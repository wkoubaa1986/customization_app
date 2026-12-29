import json
import random
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

import frappe

from customization_app import comptage_mensuel as C
from customization_app import prime_stock_achats as P


class SansBase(unittest.TestCase):
    def setUp(self):
        for cle, valeur in dict(site="test.invalid", flags=frappe._dict(mute_messages=True),
                                system_settings={"time_zone": "Africa/Tunis", "rounding_method": "Banker's Rounding"},
                                session=frappe._dict(user="compteur"), db=Mock()).items():
            self.enterContext(patch.object(frappe.local, cle, valeur, create=not hasattr(frappe.local, cle)))


class TestControleMensuel(SansBase):
    def test_saisie_ciblee_conserve_la_repartition_du_depot(self):
        zones = [frappe._dict(name=z) for z in ("A", "B")]
        liens = [frappe._dict(parent="X", zone=z.name) for z in zones]
        precedent = {("X", "Mag"): dict(zones=[dict(zone="B", qte=3)], total_compte=3)}
        frappe.db.sql.return_value = [frappe._dict(code="X", qte=11, valeur=22)]
        with patch.object(C.inventaire, "zones_de_l_espace", return_value=zones), \
                patch.object(frappe, "get_all", return_value=liens) as emplacements, \
                patch.object(C.inventaire, "derniers_comptages_par_zone", return_value=precedent):
            depot = C._stock_par_case("Mag", "Magasin")
            cible = C._stock_par_case("Mag", "Magasin", codes={"X"})
        self.assertEqual(cible, depot)
        self.assertEqual([r["attendu"] for r in cible], [8, 3])
        self.assertEqual(emplacements.call_args.kwargs["filters"]["parent"], ["in", ["X"]])
        self.assertEqual(frappe.db.sql.call_args.args[1][-2:], (0, ("X",)))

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


class TestSaisies(SansBase):
    def setUp(self):
        super().setUp()
        self.a = dict(code="A", libelle="A", groupe="G", entrepot="Mag", zone="A1", taux=2,
                      attendu=14, solde_depot=14, unite="Unité")
        self.doc = frappe._dict(name="fiche", mois="2026-12-01", modified="v1", statut=C.OUVERT,
                                employee="E", validateur="V", save=Mock(side_effect=self.sauver))
        self.fiche(self.a)
        self.droits = dict(compteur=True, validateur=False, direction=False)
        self.charger = self.enterContext(patch.object(C, "_charger", return_value=(self.doc, self.droits)))
        self.temps = self.enterContext(patch.object(C, "now_datetime", return_value=datetime(2026, 12, 23, 9, 40)))
        self.enterContext(patch.object(C.stock, "magasin", return_value="Mag"))
        self.enterContext(patch.object(C.inventaire, "espace", return_value="Magasin"))
        self.stock = self.enterContext(patch.object(C, "_stock_par_case", return_value=[self.a]))
        self.enterContext(patch.object(C, "_cases_controle", return_value=([self.a], [])))
        self.enterContext(patch.object(C.defectueux, "completer", return_value=False))
        self.enterContext(patch.object(C, "_alerter"))
        self.enterContext(patch.object(C.inventaire, "est_autorise", return_value=False))
        self.enterContext(patch.object(C.inventaires_comptage, "detail", return_value=[]))
        self.enterContext(patch.object(frappe, "get_all", return_value=[]))
        frappe.db.get_value.return_value = "Employé"
        frappe.db.sql.return_value = []

    def fiche(self, *lignes):
        self.doc.feuille = json.dumps(dict(lignes=lignes, valeur=783, couverture=668, emplacements_complets=True,
                                           entrepot_hall="Hall"))

    def sauver(self, ignore_permissions):
        self.doc.modified = f"v{self.doc.save.call_count + 1}"

    def ligne(self):
        return json.loads(self.doc.feuille)["lignes"][0]

    def saisir(self, qte, **kwargs):
        return C.enregistrer("fiche", self.doc.modified, {"0": qte}, **kwargs)

    def test_chaque_correction_a_son_attendu_et_seule_la_derniere_fait_foi(self):
        r = self.saisir("12")
        self.charger.assert_called_once_with("fiche", True)
        self.stock.assert_called_once_with("Mag", "Magasin", False, {"A"})
        self.assertEqual(r, dict(statut=C.OUVERT, version="v2", le="2026-12-23 09:40:00", quantites={"0": 12}))
        self.temps.return_value = datetime(2026, 12, 23, 9, 52)
        self.stock.return_value = [dict(self.a, attendu=11, taux=3)]
        r = C.enregistrer("fiche", r["version"], '{"0":"10"}')
        self.assertEqual(self.ligne()["saisies"], [
            dict(compte=12, attendu=14, le="2026-12-23 09:40:00", par="compteur"),
            dict(compte=10, attendu=11, le="2026-12-23 09:52:00", par="compteur")])
        self.assertEqual(self.ligne()["compte_le"], r["le"])
        self.stock.return_value = [dict(self.a, attendu=8)]
        r = C.enregistrer("fiche", r["version"], {}, soumettre=1)
        self.assertEqual(r["statut"], C.SOUMIS)
        self.droits.update(compteur=False, validateur=True)
        with patch.object(C.inventaires_comptage, "preparer"):
            C.verifier("fiche", r["version"], 1)
        self.assertEqual((self.ligne()["ecart"], self.doc.ecart_net, self.doc.valeur_comptee), (-1, -3, 30))
        self.assertEqual(len(self.ligne()["saisies"]), 2)

    def test_ancienne_saisie_effacement_zero_et_nouvelle_saisie_identique(self):
        self.fiche(dict(self.a, compte=2, compte_le="2026-12-22 08:00:00"))
        self.stock.return_value = []
        self.saisir("")
        self.assertIsNone(self.ligne()["compte"])
        self.assertEqual(self.ligne()["saisies"][0], dict(compte=2, le="2026-12-22 08:00:00", par=None, attendu=14))
        with self.assertRaises(frappe.ValidationError):
            C.enregistrer("fiche", self.doc.modified, {}, soumettre=1)
        self.saisir(None)
        self.saisir("0")
        self.saisir(0)
        self.assertEqual([s["compte"] for s in self.ligne()["saisies"]], [2, None, None, 0, 0])
        self.assertEqual(self.ligne()["attendu"], 0)
        self.assertTrue(C._tout_compte([self.ligne()]))

    def test_reponse_perdue_reessai_identique_et_verrou_de_version(self):
        r = self.saisir(12, id_envoi="essai")
        self.assertEqual(C.enregistrer("fiche", "v1", {"0": 12}, id_envoi="essai"), r)
        for valeur, identifiant in ((13, "essai"), (12, "autre"), (12, None)):
            with self.assertRaises(frappe.ValidationError):
                C.enregistrer("fiche", "v1", {"0": valeur}, id_envoi=identifiant)
        self.doc.save.assert_called_once()
        self.stock.assert_called_once()
        self.assertEqual(len(self.ligne()["saisies"]), 1)

    def test_effacement_visible_en_revue_sans_projection_et_sans_rejouer_la_saisie(self):
        self.saisir("2.1234567", id_envoi="quantite")
        self.saisir("", id_envoi="effacement")
        with self.assertRaises(frappe.ValidationError):
            C.enregistrer("fiche", "v1", {"0": "2.1234567"}, id_envoi="quantite")
        self.droits.update(compteur=False, validateur=True)
        detail = C.detail("fiche")
        self.assertEqual(detail["suivi_articles"], [])
        self.assertEqual([s["compte"] for s in detail["lignes"][0]["saisies"]], [2.123457, None])
        frappe.db.sql.assert_not_called()

    def test_refus_sans_ecriture(self):
        for valeur in ("abc", True, "NaN", "1e13", "-Infinity"):
            with self.subTest(valeur=valeur), self.assertRaises(frappe.ValidationError):
                self.saisir(valeur)
        with self.assertRaises(frappe.ValidationError):
            C.enregistrer("fiche", "v1", {"1": ""})
        with self.assertRaises(frappe.ValidationError):
            C.enregistrer("fiche", "v1", {}, observations={"0": "note"})
        self.doc.statut = C.SOUMIS
        with self.assertRaises(frappe.ValidationError):
            self.saisir(0)
        self.doc.statut = C.OUVERT
        self.droits.update(compteur=False, direction=True)
        with self.assertRaises(frappe.PermissionError):
            self.saisir(12)
        self.doc.save.assert_not_called()

    def test_observations_horodatees_sans_deplacer_le_comptage(self):
        self.fiche(dict(self.a, negatif={"depot": -3}, observation="Avant"))
        self.saisir(7)
        self.temps.return_value = datetime(2026, 12, 23, 10)
        for note in ("  Livré  ", ""):
            C.enregistrer("fiche", self.doc.modified, {}, observations={"0": note})
        l = self.ligne()
        self.assertEqual([n["observation"] for n in l["observations"]], ["Avant", "Livré", ""])
        self.assertEqual((l["observation"], l["observation_le"]), ("", "2026-12-23 10:00:00"))
        self.assertEqual((l["compte_le"], len(l["saisies"])), ("2026-12-23 09:40:00", 1))
        self.stock.assert_called_once()

    def test_avancement_en_valeur_attendue_de_toute_la_fiche(self):
        a = dict(self.a, attendu=5, taux=2)
        b = dict(self.a, attendu=10, taux=3, entrepot="Hall")
        negatif = dict(self.a, attendu=-4, taux=10, zone="A2", compte=2)
        casse = dict(self.a, attendu=10, taux=100, entrepot="D", defectueux=True, compte=10)
        for role in ("direction", "validateur"):
            self.droits.update(compteur=False, direction=role == "direction", validateur=role == "validateur")
            for compte_a, compte_b, valeur, pct in [(None, None, 0, 0), (0, None, 10, 25), (0, 50, 40, 100)]:
                self.fiche(dict(a, compte=compte_a), dict(b, compte=compte_b), negatif, casse)
                self.assertEqual(C.detail("fiche")["avancement_valeur"],
                                 dict(saisie=valeur, total=40, pourcentage=pct))
        self.assertEqual(C._avancement_valeur([negatif, casse]), dict(saisie=0, total=0, pourcentage=None))
        self.assertEqual(C._avancement_valeur([a, b])["pourcentage"], 0)
        self.assertEqual(C._avancement_valeur([dict(a, compte=0), dict(b, taux=2)])["pourcentage"], 33.3)
        self.doc.save.assert_not_called()

    def test_aveugle_meme_en_cas_de_cumul_des_roles(self):
        self.fiche(dict(self.a, negatif=dict(depot=-12, zone=-13, piece={"numero": "piece-privee"})))
        self.saisir(5, observations={"0": "remarque"}, id_envoi="envoi-prive")
        self.droits.update(direction=True, validateur=True)
        for statut in (C.OUVERT, C.SOUMIS):
            self.doc.statut = statut
            detail = C.detail("fiche")
            l = detail["lignes"][0]
            self.assertIs(l["negatif"], True)
            self.assertEqual((l["compte"], l["observation"]), (5, "remarque"))
            for champ in ("attendu", "taux", "solde_depot", "ecart", "saisies", "observations"):
                self.assertNotIn(champ, l)
            for champ in ("suivi_articles", "dernier_envoi", "couverture", "valeur", "avancement_valeur"):
                self.assertNotIn(champ, detail)
            self.assertNotIn("piece-privee", json.dumps(detail))
        frappe.db.sql.assert_not_called()

    @staticmethod
    def mouvement(depot, heure, quantite, code="A"):
        return frappe._dict(warehouse=depot, item_code=code, creation=datetime.fromisoformat("2026-12-23 " + heure),
                            voucher_type="Stock Entry", voucher_no="P-" + heure, actual_qty=quantite)

    def test_revue_borne_stricte_apres_correction_et_lecture_seule(self):
        self.saisir(12)
        self.temps.return_value = datetime(2026, 12, 23, 9, 52, 0, 100)
        self.saisir(10)
        avant = self.doc.feuille
        frappe.db.sql.return_value = [
            self.mouvement("Mag", "09:51:00", 3), self.mouvement("Mag", "09:52:00.000100", 1),
            self.mouvement("Mag", "09:52:00.000101", -2), self.mouvement("Hall", "10:00:00", 5)]
        for role in ("direction", "validateur"):
            self.droits.update(compteur=False, direction=role == "direction", validateur=role == "validateur")
            fiche = C.detail("fiche")
            self.assertEqual([s["compte"] for s in fiche["lignes"][0]["saisies"]], [12, 10])
            s, = fiche["suivi_articles"]
            self.assertEqual((s["variation"], s["a_trouver"], s["pendant"]), (-2, 8, []))
            self.assertEqual(s["mouvements"], [dict(type="Stock Entry", libelle="Mouvement de stock",
                                                  numero="P-09:52:00.000101",
                                                  quantite=-2, le="2026-12-23 09:52:00.000101")])
        sql, params = frappe.db.sql.call_args.args
        self.assertIn("is_cancelled=0", sql)
        self.assertIn("docstatus=1", sql)
        self.assertIn("creation > %s", sql)
        self.assertEqual(params, (self.temps.return_value, ("Mag",), ("A",)))
        self.assertEqual(self.doc.feuille, avant)

    def test_zones_et_depots_distincts_une_seule_lecture_meme_si_solde_nul(self):
        a = dict(self.a, compte=6, compte_le="2026-12-23 09:00:00")
        self.fiche(a, dict(a, zone="A2", compte=4, compte_le="2026-12-23 09:10:00"),
                   dict(a, entrepot="Hall", compte=2), dict(a, code="B"), dict(self.a, code="B", zone="A2"),
                   dict(a, code="C", compte_le=None))
        frappe.db.sql.return_value = [self.mouvement("Mag", "09:03:00", 3), self.mouvement("Hall", "09:05:00", -1),
                                      self.mouvement("Mag", "09:11:00", -2), self.mouvement("Mag", "09:12:00", 2)]
        mag, hall, incomplet = C._suivi_articles(json.loads(self.doc.feuille))
        frappe.db.sql.assert_called_once()
        self.assertEqual([m["quantite"] for m in mag["pendant"]], [3])
        self.assertEqual([m["quantite"] for m in mag["mouvements"]], [-2, 2])
        self.assertEqual((mag["total"], mag["a_trouver"], hall["a_trouver"]), (10, 10, 1))
        self.assertEqual((mag["minimum"], mag["maximum"]), (10, 13))
        self.assertEqual((hall["minimum"], hall["maximum"]), (1, 1))
        self.assertIsNone(incomplet["a_trouver"])
        self.assertNotIn("minimum", incomplet)

    def test_sortie_entre_deux_zones_et_livraison_apres_la_fin(self):
        a = dict(self.a, compte=114, compte_le="2026-12-23 09:00:00")
        self.fiche(a, dict(a, zone="A2", compte=-2, compte_le="2026-12-23 10:00:00"))
        sortie = self.mouvement("Mag", "09:30:00", -25)
        sortie.stock_entry_type = "Repack"
        bon = self.mouvement("Mag", "10:01:00", -2)
        bon.update(voucher_type="Delivery Note", customer_name="Client test")
        frappe.db.sql.return_value = [sortie, bon]
        s, = C._suivi_articles(json.loads(self.doc.feuille))
        self.assertEqual((s["total"], s["variation"], s["minimum"], s["maximum"]), (112, -2, 85, 110))
        m, = s["pendant"]
        self.assertEqual((m["zones_avant"], m["zones_apres"]), (["A1"], ["A2"]))
        self.assertEqual(m["libelle"], "Mouvement de stock · Reconditionnement")
        self.assertEqual(s["mouvements"][0]["libelle"], "Bon de livraison · Client test")
        frappe.db.sql.assert_called_once()

    def test_plusieurs_mouvements_pendant_et_libelles_de_transfert_et_achat(self):
        a = dict(self.a, compte=5, compte_le="2026-12-23 09:00:00")
        self.fiche(a, dict(a, zone="A2", compte=3, compte_le="2026-12-23 09:20:00"),
                   dict(a, zone="A3", compte=2, compte_le="2026-12-23 10:00:00"))
        sortie = self.mouvement("Mag", "09:10:00", -3)
        entree = self.mouvement("Mag", "09:20:00.000001", 5)
        for m, source, cible in ((sortie, "Mag", "Hall"), (entree, "Hall", "Mag")):
            m.update(stock_entry_type="Transfer interne", s_warehouse=source, t_warehouse=cible)
        achat = self.mouvement("Mag", "10:00:00", 1)
        achat.voucher_type = "Purchase Invoice"
        frappe.db.sql.return_value = [sortie, entree, achat]
        s, = C._suivi_articles(json.loads(self.doc.feuille))
        self.assertEqual((s["minimum"], s["maximum"]), (7, 16))
        self.assertEqual([m["zones_apres"] for m in s["pendant"]], [["A2", "A3"], ["A3"], ["A3"]])
        self.assertEqual([m["libelle"] for m in s["pendant"]], [
            "Mouvement de stock · Transfert interne vers Hall",
            "Mouvement de stock · Transfert interne depuis Hall", "Facture d’achat"])

    def inventaire(self, heure, avant, apres, **champs):
        r = self.mouvement("Mag", heure, 0)
        r.update(voucher_type="Stock Reconciliation", current_qty=avant, qty=apres, auteur="Test")
        r.update(champs)
        return r

    def test_inventaires_apres_comptage_comparaison_a_chaque_instant_et_origine(self):
        self.fiche(dict(self.a, compte=10, compte_le="2026-12-23 09:00:00"))
        premiere = self.inventaire("09:10:00", 11, 8)
        seconde = self.inventaire("09:30:00", 9, 0, actual_qty=-9)
        frappe.db.sql.return_value = [self.mouvement("Mag", "09:02:00", -2), premiere,
                                      self.mouvement("Mag", "09:20:00", 1), seconde,
                                      self.mouvement("Mag", "09:40:00", 2)]
        lien = frappe._dict(name="INV", rapprochement=premiere.voucher_no, entrepot="Mag", controle_stock="fiche")
        with patch.object(frappe, "get_all", return_value=[lien]) as origines:
            s, = C._suivi_articles(json.loads(self.doc.feuille))
        origines.assert_called_once()
        self.assertCountEqual(origines.call_args.kwargs["filters"]["rapprochement"][1],
                              [premiere.voucher_no, seconde.voucher_no])
        self.assertEqual((s["variation"], s["a_trouver"], s["pendant"]), (1, 11, []))
        self.assertEqual([m["quantite"] for m in s["mouvements"]], [-2, 1, 2])
        a, b = s["inventaires"]
        self.assertEqual((a["pendant"], a["avant"], a["apres"], a["minimum"], a["concorde"]),
                         (False, 11, 8, 8, True))
        self.assertEqual((a["par"], a["inventaire"], a["recomptage"]), ("Test", "INV", True))
        self.assertEqual((b["avant"], b["apres"], b["maximum"], b["concorde"], b["inventaire"]),
                         (9, 0, 9, False, None))

    def test_inventaire_pendant_sans_mouvement_ni_changement_des_attendus(self):
        a = dict(self.a, compte=2, attendu=2, compte_le="2026-12-23 09:00:00")
        self.fiche(a, dict(a, zone="A2", compte=0, attendu=0, compte_le="2026-12-23 10:00:00"))
        avant = self.doc.feuille
        self.droits.update(compteur=False, validateur=True)
        for fixe in (2, 5):
            frappe.db.sql.return_value = [self.inventaire("09:30:00", 5, fixe)]
            s, = C.detail("fiche")["suivi_articles"]
            self.assertEqual((s["mouvements"], s["pendant"], s["a_trouver"]), ([], [], 2))
            inv, = s["inventaires"]
            self.assertTrue(inv["pendant"])
            self.assertEqual((inv["minimum"], inv["maximum"], inv["concorde"]), (2, 2, fixe == 2))
        self.assertEqual(self.doc.feuille, avant)
        self.doc.save.assert_not_called()

    def test_inventaire_entre_deux_sorties_pendant_le_comptage(self):
        a = dict(self.a, compte=6, compte_le="2026-12-23 09:00:00")
        self.fiche(a, dict(a, zone="A2", compte=4, compte_le="2026-12-23 10:00:00"))
        frappe.db.sql.return_value = [self.mouvement("Mag", "09:05:00", -3),
                                      self.inventaire("09:10:00", 10, 12),
                                      self.inventaire("09:11:00", 12, 4),
                                      self.mouvement("Mag", "09:30:00", -2)]
        s, = C._suivi_articles(json.loads(self.doc.feuille))
        self.assertEqual((s["minimum"], s["maximum"]), (5, 10))
        # La deuxième sortie a pu réduire la zone comptée à 10 h. À 9 h 10,
        # les deux pièces étaient alors encore présentes.
        a, b = s["inventaires"]
        self.assertEqual((a["minimum"], a["maximum"], a["concorde"]), (7, 12, None))
        self.assertIs(b["concorde"], False)

    def test_inventaire_sans_ligne_source_et_comptage_incomplet(self):
        self.fiche(dict(self.a, compte=4, compte_le="2026-12-23 09:00:00"), dict(self.a, zone="A2"))
        frappe.db.sql.return_value = [self.inventaire("09:02:00", None, None, qty_after_transaction=0)]
        s, = C._suivi_articles(json.loads(self.doc.feuille))
        self.assertIsNone(s["a_trouver"])
        inv, = s["inventaires"]
        self.assertEqual((inv["avant"], inv["apres"]), (None, 0))
        self.assertNotIn("minimum", inv)

    def test_defectueux_meme_trace_et_mouvements(self):
        self.fiche(dict(self.a, defectueux=True, entrepot="D", zone="D"))
        with patch.object(C.defectueux, "references", return_value=[frappe._dict(code="A", attendu=3, taux=1)]):
            with self.assertRaises(frappe.ValidationError):
                self.saisir(-1)
            self.saisir(1)
            self.saisir(None)
            self.saisir(2)
        self.assertEqual([s["compte"] for s in self.ligne()["saisies"]], [1, None, 2])
        self.assertEqual(self.ligne()["attendu"], 3)
        frappe.db.sql.return_value = [self.mouvement("D", "10:00:00", 1)]
        suivi, = C._suivi_articles(json.loads(self.doc.feuille))
        self.assertEqual(suivi["a_trouver"], 3)
