"""Résumé de session, sans connexion ni écriture."""
import inspect
import json
import unittest
from datetime import date
from unittest.mock import Mock, patch

import frappe

from customization_app import ma_caisse as M

JOUR = date(2026, 12, 16)
FIN = str(JOUR)


def remise(caisse="A", jour="2026-12-14", **kw):
    c = frappe._dict(name="C-" + caisse, caisse=caisse, date_cloture=jour, docstatus=1,
                     collecte_par="u", collecte_le="2026-12-15 09:14:08", fond_conserve=12.3)
    c.update(kw)
    return c


def comptage(jour=FIN, compte=0, ecart=0, remis=0, statut=None, **kw):
    return remise(jour=jour, name="C-" + jour, collecte_par=None, collecte_le=None,
                  docstatus=0 if statut else 1, statut=statut or M.CC.STATUT_VALIDEE,
                  validation_seule=not statut, especes_comptees=compte, solde_theorique=compte - ecart,
                  fond_conserve=compte - remis, especes_remises=remis, ecart=ecart, **kw)


def paiement(nom, caisse="A", mode="Chèque", **kw):
    return dict(name=nom, saisi_par=caisse, mode=mode, amount=50, **kw)


def papier(nom, type_piece="Chèque", montant=50, **kw):
    p = dict(name=nom, type=type_piece, montant=montant, numero="", chez_principal=False,
             depose_le=None, sans_caisse=False)
    p.update(kw)
    return p


class TestMaCaisse(unittest.TestCase):
    def setUp(self):
        def simuler(module, nom, resultat):
            return self.enterContext(patch.object(module, nom, return_value=resultat))

        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.get_value.return_value = "Collecteur"
        self.db.sql.return_value = [remise()]
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="a")))
        simuler(frappe, "get_system_settings", None)
        simuler(M, "nowdate", FIN)
        simuler(M.CC, "config", {"date_depart": "2026-12-01", "departs": {"B": "2026-12-15"}})
        self.toutes = simuler(M.CC, "peut_voir_toutes_les_caisses", False)
        simuler(M.CL, "_est_direction", False)
        simuler(M.CC, "caisses_partenaires", {"Partenaire"})
        simuler(M.rapport, "_personnel", (
            [frappe._dict(employee_name=n, user_email=n.lower()) for n in ("A", "B", "Partenaire")],
            [frappe._dict(name="sans-role", full_name="A")]))
        simuler(M.rapport, "_avec_role_caisse", set())
        self.rapport = simuler(M.rapport, "_rapport", {})
        self.sous_traitants = simuler(M.CC, "caisses_sous_traitants", set())
        simuler(M.AL, "_employes", [])
        self.apports = simuler(M.AL, "apports", [])
        self.portefeuille = simuler(M.AL, "_portefeuille", {"pieces": []})
        self.liens = simuler(M.CP, "liens", {})
        self.cles = simuler(M.PP, "_cles_aramex", {})
        self.principal = simuler(M.CT, "principal", (None, None))
        simuler(M.CT, "en_service", True)
        self.tiroir = simuler(M.CT, "etat_tiroir", {"attendu": 150.25})
        self.cache = Mock()
        self.cache.get_value.return_value = None
        simuler(frappe, "cache", self.cache)
        self.log = simuler(frappe, "log_error", None)
        simuler(frappe, "get_traceback", "trace")

    def resume(self):
        v = inspect.unwrap(M.resume)()
        self.log.assert_not_called()
        return v

    def test_remise_tardive_avec_fond_garde_et_mouvements_depuis_le_comptage(self):
        self.db.sql.return_value = [remise(especes_comptees=112.3, especes_remises=100, ecart=2)]
        self.rapport.return_value = {
            "recap": {"par_employe": [{"employe": "A", "par_mode": {"Espèces": 100.234, "Virement": 200}}]},
            "depenses": {"lignes": [
                dict(mode="Espèces", caisse="A", saisi_par="B", montant=3.334),
                dict(mode="Espèces", caisse="B", saisi_par="A", montant=20),
                dict(mode="Espèces", saisi_par="A", montant=0.1),
                dict(mode="Chèque", saisi_par="A", montant=300)]},
            "a_verifier": [{"name": "privé"}]}
        self.apports.return_value = [dict(date=FIN, caisse="A", montant=10),
                                     dict(date=FIN, caisse="B", montant=80)]
        d = self.resume()
        self.assertTrue(d["restreint"])
        self.assertEqual(d["a_verifier"], [])
        c, = d["caisses"]
        self.assertEqual(c["collecte_le"], "2026-12-15 09:14")
        self.assertEqual(c["collecteur"], "Collecteur")
        self.assertEqual((c["comptage"], c["compte"]), ("2026-12-14", None))
        self.assertEqual(c["ecarts"], [{"date": "2026-12-14", "montant": 2}])
        self.assertEqual((c["fond"], c["recu"], c["apports"], c["depenses"]), (12.3, 100.234, 10, 3.434))
        self.assertEqual(c["especes"], 119.1)
        self.rapport.assert_called_once_with("2026-12-15", FIN, employe="A", sans_detail_ventes=True)

    def test_ecart_negatif_valide_puis_comptage_a_zero_sans_collecte(self):
        self.db.sql.return_value = [
            comptage(), comptage("2026-12-11", ecart=-1040),
            remise(jour="2026-12-03"), comptage("2026-12-02", ecart=12)]
        c, = self.resume()["caisses"]
        self.assertEqual((c["comptage"], c["du"], c["au"]), (FIN, FIN, FIN))
        self.assertEqual((c["compte"], c["especes"]), (0, 0))
        self.assertEqual(c["ecarts"], [{"date": "2026-12-11", "montant": -1040}])
        self.rapport.assert_not_called()
        self.apports.assert_not_called()

    def test_ecart_positif_valide_et_mouvements_du_lendemain_seulement(self):
        self.db.sql.return_value = [comptage("2026-12-15", compte=55.25, ecart=5.25), remise()]
        self.rapport.return_value = {
            "recap": {"par_employe": [{"employe": "A", "par_mode": {"Espèces": 12}}]},
            "depenses": {"lignes": [dict(mode="Espèces", caisse="A", montant=3.125)]}}
        self.apports.return_value = [dict(date="2026-12-15", caisse="A", montant=70),
                                     dict(date=FIN, caisse="A", montant=4)]
        c, = self.resume()["caisses"]
        self.assertEqual((c["du"], c["compte"], c["especes"]), (FIN, 55.25, 68.125))
        self.assertEqual(c["ecarts"], [{"date": "2026-12-15", "montant": 5.25}])
        self.rapport.assert_called_once_with(FIN, FIN, employe="A", sans_detail_ventes=True)

    def test_comptage_en_attente_avec_ecart_et_deux_enveloppes(self):
        for statut in M.CC.STATUTS_EN_ATTENTE:
            with self.subTest(statut=statut):
                self.db.sql.return_value = [
                    comptage(compte=105, ecart=-14.1, remis=85, statut=statut),
                    comptage("2026-12-15", compte=42, remis=30, statut=M.CC.STATUT_A_COLLECTER), remise()]
                c, = self.resume()["caisses"]
                self.assertEqual((c["compte"], c["attente"], c["especes"]), (105, 30, 135))
                self.assertEqual(c["ecarts"], [{"date": FIN, "montant": -14.1}])
        self.rapport.assert_not_called()

    def test_brouillon_hors_comptage_ignore(self):
        self.db.sql.return_value = [comptage(compte=100, ecart=50, statut="Brouillon"), remise()]
        c, = self.resume()["caisses"]
        self.assertEqual((c["comptage"], c["especes"], c["ecarts"]), ("2026-12-14", 12.3, []))

    def test_sans_remise_depuis_la_date_de_depart_propre(self):
        frappe.session.user = "b"
        self.db.sql.return_value = [remise("B")]
        c, = self.resume()["caisses"]
        self.assertEqual((c["du"], c["especes"], c["collecte_le"]), ("2026-12-15", 0, None))
        self.assertEqual(c["cheques"], {"nb": 0, "total": 0})

    def test_remise_du_jour_ne_reprend_pas_les_recettes_du_jour(self):
        self.db.sql.return_value = [remise(jour=FIN, collecte_le=FIN + " 15:00:00", fond_conserve=None,
                                            especes_comptees=40, especes_remises=25)]
        self.assertEqual(self.resume()["caisses"][0]["especes"], 15)
        self.rapport.assert_not_called()

    def test_ancienne_enveloppe_en_attente_et_validation_sans_collecte(self):
        self.db.sql.return_value = [
            comptage(compte=2.3, ecart=-10), remise(),
            comptage("2026-12-13", compte=20, remis=20, statut=M.CC.STATUT_ECART)]
        c, = self.resume()["caisses"]
        self.assertEqual((c["especes"], c["attente"]), (22.3, 20))
        self.assertEqual(c["ecarts"], [{"date": FIN, "montant": -10}])

    def test_direction_toutes_triees_meme_periode_un_seul_rapport(self):
        self.toutes.return_value = True
        self.rapport.return_value = {"anciens": {"paiements": [paiement("p", "B"), paiement("p", "B")]},
                                    "a_verifier": [{"name": "sans-caisse", "amount": 82}]}
        self.portefeuille.return_value["pieces"] = [papier("p"), papier("sans-caisse", sans_caisse=True)]
        d = self.resume()
        self.rapport.assert_called_once_with("2026-12-15", FIN, employe="", sans_detail_ventes=True)
        b, a = d["caisses"]
        self.assertEqual((b["caisse"], b["cheques"], a["especes"]), ("B", {"nb": 1, "total": 50}, 12.3))
        self.assertEqual(d["a_verifier"], [{"name": "sans-caisse", "amount": 82}])

    def test_prise_figee_avant_auteur_et_regroupement_aramex(self):
        self.rapport.return_value = {"anciens": {"paiements": [
            paiement("p1"), paiement("p2"), paiement("tr", mode="Traite bancaire LC"),
            paiement("exclu", exclu=True), paiement("depose")]}}
        self.portefeuille.return_value["pieces"] = [
            papier("p1", numero="Aramex 1", chez_principal=True), papier("p2", numero="Aramex 2"),
            papier("tr", "Traite"), papier("exclu"), papier("depose", depose_le=FIN)]
        self.cles.return_value = {"p1": "commun", "p2": "commun"}
        c, = self.resume()["caisses"]
        self.assertEqual(c["cheques"], {"nb": 1, "total": 100})
        self.assertEqual(c["traites"], {"nb": 1, "total": 50})

    def test_pointage_valide_et_nouvelles_pieces_sans_doublon_chez_le_principal(self):
        self.toutes.return_value = True
        self.principal.return_value = ("b", "B")
        pointage = M.PP.pointer({"Chèque": [50], "Traite": [90]}, {"Chèque": [], "Traite": [80]})
        dernier = comptage("2026-12-15", pointage_pieces=json.dumps(pointage))
        self.db.sql.return_value = [dernier, remise()]
        self.portefeuille.return_value["pieces"] = [
            papier("manquant", chez_principal=True), papier("ancien", "Traite", 90, chez_principal=True),
            papier("nouveau", montant=65), papier("autre", "Traite", 120)]
        self.liens.return_value = {p: {"cloture": dernier.name} for p in ("manquant", "ancien")}
        self.rapport.return_value = {"anciens": {"paiements": [
            paiement("nouveau"), paiement("autre", mode="Traite bancaire LC")]}}
        a, b = self.resume()["caisses"]
        self.assertEqual(a["caisse"], "A")
        self.assertEqual(a["cheques"], {"nb": 1, "total": 65})
        self.assertEqual(a["traites"], {"nb": 2, "total": 200})
        self.assertEqual((b["cheques"]["nb"], b["traites"]["nb"]), (0, 0))

    def test_pointage_en_attente_depot_et_ancienne_enveloppe_sans_pointage(self):
        pointage = M.PP.pointer({"Chèque": [50, 50]}, {"Chèque": [50, 50], "Traite": [85]})
        hier = comptage("2026-12-15", statut=M.CC.STATUT_A_COLLECTER, pointage_pieces=json.dumps(pointage))
        avant = comptage("2026-12-14", statut=M.CC.STATUT_ECART)
        self.db.sql.return_value = [hier, avant]
        self.portefeuille.return_value["pieces"] = [
            papier("garde"), papier("depose", depose_le=FIN), papier("vieille", "Traite", 30)]
        self.liens.return_value = {"garde": {"cloture": hier.name}, "depose": {"cloture": hier.name},
                                   "vieille": {"cloture": avant.name}}
        c, = self.resume()["caisses"]
        self.assertEqual(c["cheques"], {"nb": 1, "total": 50})
        self.assertEqual(c["traites"], {"nb": 2, "total": 115})

    def test_tiroir_garde_le_solde_et_le_portefeuille_actuels(self):
        self.toutes.return_value = True
        self.principal.return_value = ("a", "A")
        pointage = M.PP.pointer({"Traite": [90]}, {"Traite": [90]})
        self.db.sql.return_value = [comptage(compte=998, ecart=20, pointage_pieces=json.dumps(pointage))]
        self.portefeuille.return_value["pieces"] = [
            papier("depose", "Traite", 90, chez_principal=True, depose_le=FIN),
            papier("reste", montant=15, chez_principal=True)]
        a, _ = self.resume()["caisses"]
        self.assertTrue(a["tiroir"])
        self.assertEqual(a["ecarts"], [])
        self.tiroir.assert_called_once()
        self.assertEqual((a["especes"], a["cheques"]["total"], a["traites"]["nb"]), (150.25, 15, 0))

    def test_tiroir_papiers_gardes_et_remis_separes_sans_doublon(self):
        self.toutes.return_value = True
        self.principal.return_value = ("b", "B")
        self.db.sql.return_value = [remise(nb_cheques_recus=1, detail_cheques_recus="40",
            pointage_pieces=json.dumps({"Chèque": {"attendues": [40, 50]}}))]
        self.portefeuille.return_value["pieces"] = [
            papier("pris", montant=40, chez_principal=True), papier("garde", chez_principal=True),
            papier("tr", "Traite", chez_principal=True), papier("x", chez_principal=True, depose_le=FIN)]
        self.liens.return_value = {p: {"cloture": "C-A"} for p in ("pris", "garde", "tr")}
        b, a = self.resume()["caisses"]
        self.assertEqual((b["especes"], b["cheques"]["total"], b["traites"]["nb"]), (150.25, 40, 0))
        self.assertEqual((a["cheques"]["total"], a["traites"]["total"]), (50, 50))

    def test_cache_par_session_et_droits_relus_avant_le_cache(self):
        entrees = {}
        self.cache.set_value.side_effect = lambda k, v, **kw: entrees.update({k: v})
        self.cache.get_value.side_effect = entrees.get
        self.toutes.return_value = True
        self.assertEqual(len(self.resume()["caisses"]), 2)
        self.assertEqual(len(self.resume()["caisses"]), 2)
        self.assertEqual(self.rapport.call_count, 1)
        self.assertEqual(self.cache.set_value.call_args.kwargs, {"expires_in_sec": 60})
        self.toutes.return_value = False
        self.assertEqual([x["caisse"] for x in self.resume()["caisses"]], ["A"])
        frappe.session.user = "b"
        self.db.sql.return_value = []
        self.assertEqual([x["caisse"] for x in self.resume()["caisses"]], ["B"])

    def test_cheques_de_meme_montant_dont_un_depose(self):
        c = remise(nb_cheques_recus=1, detail_cheques_recus="40",
                   pointage_pieces=json.dumps({"Chèque": {"attendues": [40, 40]}}))
        self.assertEqual(M._gardes(c, "Chèque", [40]), [40])

    def test_sous_traitant_compte_propre_hors_portefeuille_societe(self):
        self.sous_traitants.return_value = {"A"}
        self.rapport.return_value = {"anciens": {"paiements": [paiement("ch")]}}
        c, = self.resume()["caisses"]
        self.assertEqual(c["cheques"], {"nb": 1, "total": 50})
        self.assertFalse(self.rapport.call_args.kwargs["sans_detail_ventes"])

    def test_sous_traitant_pieces_pointees_encore_en_attente_et_nouvelles(self):
        self.sous_traitants.return_value = {"A"}
        pointage = M.PP.pointer({}, {"Chèque": [110], "Traite": [70]})
        self.db.sql.return_value = [comptage("2026-12-15", statut=M.CC.STATUT_A_COLLECTER,
                                              pointage_pieces=json.dumps(pointage))]
        self.rapport.return_value = {"anciens": {"paiements": [paiement("ch")]}}
        c, = self.resume()["caisses"]
        self.assertEqual(c["cheques"], {"nb": 2, "total": 160})
        self.assertEqual(c["traites"], {"nb": 1, "total": 70})

    def test_sans_date_de_depart_une_remise_existante_reste_valable(self):
        with patch.object(M.CC, "config", return_value={}):
            c, = self.resume()["caisses"]
        self.assertEqual(c["fond"], 12.3)
        self.assertEqual(c["du"], "2026-12-15")

    def test_pas_de_caisse(self):
        for user in ("Guest", "robot@aquaworld.local", "partenaire", "sans-role", "inconnu"):
            frappe.session.user = user
            boot = {}
            M.extend_bootinfo(boot)
            self.assertEqual(boot, {"ma_caisse_visible": False})
            self.assertIsNone(self.resume())
        self.rapport.assert_not_called()
        self.cache.get_value.assert_not_called()

    def test_demarrage_sans_solde_ni_nom_et_fin_de_delegation(self):
        boot = {}
        M.extend_bootinfo(boot)
        self.assertEqual(boot, {"ma_caisse_visible": True})
        frappe.session.user = "Administrator"
        self.toutes.return_value = True
        M.extend_bootinfo(boot)
        self.assertEqual(boot, {"ma_caisse_visible": True})
        frappe.session.user = "delegue"
        M.extend_bootinfo(boot)
        self.assertTrue(boot["ma_caisse_visible"])
        self.toutes.return_value = False
        M.extend_bootinfo(boot)
        self.assertFalse(boot["ma_caisse_visible"])
        self.rapport.assert_not_called()
        self.cache.get_value.assert_not_called()
        self.log.assert_not_called()

    def test_erreur_acces_ne_bloque_pas_le_bureau(self):
        self.toutes.side_effect = RuntimeError()
        boot = {"ma_caisse_visible": True}
        M.extend_bootinfo(boot)
        self.assertFalse(boot["ma_caisse_visible"])
        self.log.assert_called_once()
        self.log.side_effect = RuntimeError()
        M.extend_bootinfo(boot)
        self.assertFalse(boot["ma_caisse_visible"])

    def test_erreur_journalisee_rien_affiche(self):
        self.rapport.side_effect = RuntimeError()
        self.assertIsNone(inspect.unwrap(M.resume)())
        self.log.assert_called_once()
        self.cache.set_value.assert_not_called()
