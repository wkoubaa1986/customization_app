"""Caisse de première réception, de la saisie au pointage. Hors site et sans écriture."""
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import argent_liquide as AL
from customization_app import caisse_cloture as CL
from customization_app import caisse_collecte as CC
from customization_app import caisse_garde as G
from customization_app import caisse_paiements as CP
from customization_app import caisse_tiroir as CT
from customization_app import rapport_caisse_journaliere as R
from customization_app.avoir_client import COMPTES_PARTENAIRE

JOUR = "2026-12-16"
VEILLE = "2026-12-15"


def paiement(nom="P", auteur="b", mode="Espèces", compte="Espèces - A&S", montant=555, **kw):
    p = frappe._dict(name=nom, owner=auteur, mode_of_payment=mode, paid_to=compte, paid_amount=montant,
                     posting_date=JOUR, creation=JOUR + " 10:00:00", creation_date=JOUR, payment_type="Receive",
                     custom_source_sales_order="SO", custom_source_row_uid="U", party_type="Customer")
    p.update(kw)
    return p


class TestAttribution(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(patch.object(frappe, "flags", frappe._dict()))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="a")))
        self.enterContext(patch.object(frappe, "get_all", return_value=[]))
        self.enterContext(patch.object(frappe.utils, "get_fullname", side_effect=lambda u: u.upper()))
        self.enterContext(patch.object(R, "_depenses_caisse", return_value=[]))
        self.enterContext(patch.object(R, "_exclusions", return_value=(set(), set())))
        self.toutes = self.enterContext(patch.object(CC, "peut_voir_toutes_les_caisses", return_value=True))
        self.direction = self.enterContext(patch.object(CL, "_est_direction", return_value=True))
        self.enterContext(patch.object(CC, "perimetre_sous_traitants", return_value=set()))
        self.liens = self.enterContext(patch.object(CP, "liens", return_value={}))
        self.ventes = {"SO": dict(transaction_date=JOUR, creation=VEILLE, lignes={"U"}, owner="a")}
        self.taches = {}
        self.personnes = {"a": "A", "b": "B", "c": "C"}
        self.pes = [paiement()]
        self.refs = {"SO": 555}
        self.anciens = []
        self.db.sql.side_effect = self.sql
        self.db.get_value.side_effect = lambda dt, so, *a, **k: dict(
            customer="Client", transaction_date=JOUR, docstatus=1, grand_total=self.refs[so])
        self.enterContext(patch.object(R, "_taches", return_value=[]))
        self.enterContext(patch.object(R, "_unbilled_sos", side_effect=lambda user, *a: [
            {"name": so} for so, v in self.ventes.items() if v["owner"] == user and so in self.refs]))
        self.enterContext(patch.object(R, "_links", side_effect=lambda so: ([], [], self.pes)))
        self.enterContext(patch.object(R, "_paiements_anciennes_commandes", side_effect=lambda *a: {
            "paiements": [dict(p) for p in self.anciens]}))
        self.enterContext(patch.object(R, "_repartitions", side_effect=lambda noms: {n: {
            "lignes": [dict(doctype="Sales Order", name=so, commandes=[so], montant=m, date=JOUR)
                       for so, m in self.refs.items()]} for n in noms}))
        self.lire = self.enterContext(patch.object(G, "_receptions", side_effect=lambda noms: [
            p for p in self.pes if p.name in noms]))
        self.enterContext(patch.object(G.HIST, "lire", return_value={}))
        self.enterContext(patch.object(G, "_contexte", return_value=(
            self.ventes, self.taches, self.personnes, {}, {})))

    def sql(self, requete, *a, **kw):
        if "tabEmployee" in requete:
            return [frappe._dict(employee_id=n, employee_name=n, user_email=u) for u, n in self.personnes.items()]
        if "tabVersion" in requete:
            return [("SO", JOUR + " 10:00:01")]
        if "tabDeleted Document" in requete:
            return []
        self.assertIn("tabCloture Caisse", requete)
        return []

    def rapport(self, caisse="", **kw):
        return R._rapport(JOUR, JOUR, employe=caisse, **kw)

    def test_magasin_sans_vente_chez_l_encaisseur_et_filtre_restreint(self):
        d = self.rapport()
        self.assertEqual(d["recap"]["grand_total"], 555)
        self.assertEqual(CP.pris_par(d, "A"), [])
        self.assertEqual(CP.pris_par(d, "B"), [dict(name="P", mode="Espèces", montant=555)])
        self.assertEqual(CC.activite_par_caisse(d)["B"]["par_mode"], {"Espèces": 555})
        self.toutes.return_value = False
        vendeur = self.rapport("B")
        self.assertEqual(vendeur["recap"]["grand_total"], 0)
        self.assertEqual(vendeur["anciens"]["paiements"], [])
        vente = vendeur["employees"][0]["orders"][0]
        self.assertEqual(vente["total_paid"], 555)
        self.assertEqual(vente["paiements_ailleurs"][0]["compte_sous"], {"caisse": "B", "commande": None})
        frappe.session.user = "b"
        encaisseur = self.rapport("A", figer=False)
        self.assertEqual(encaisseur["employees"], [])
        self.assertEqual(encaisseur["recap"]["grand_total"], 555)
        self.assertEqual(encaisseur["anciens"]["paiements"][0]["pieces"][0]["name"], "SO")

    def test_dette_et_vente_du_jour_de_deux_collegues_une_piece_chez_le_troisieme(self):
        self.refs = {"SO": 1275, "DETTE": 425.5}
        self.ventes["DETTE"] = dict(self.ventes["SO"], owner="c", transaction_date=VEILLE)
        for mode, compte in zip(CP.MODES_PHYSIQUES, ("Espèces - A&S", "Chèques - A&S", "Traite Bancaire - A&S")):
            with self.subTest(mode=mode):
                self.pes = [paiement(mode=mode, compte=compte, montant=1700.5,
                                     custom_source_sales_order=None, custom_source_row_uid=None)]
                data = self.rapport()
                self.assertEqual(data["recap"]["par_mode"], {mode: 1700.5})
                self.assertEqual(CP.pris_par(data, "B"), [dict(name="P", montant=1700.5, mode=mode)])
                self.assertEqual(CP.pris_par(data, "A") + CP.pris_par(data, "C"), [])
                for e in data["employees"]:
                    o = e["orders"][0]
                    self.assertEqual(o["paiements_ailleurs"][0]["part"], self.refs[o["sales_order"]])
                self.assertEqual(self.rapport(employes=["A", "C"])["recap"]["grand_total"], 0)
                self.assertEqual(len(self.rapport("B")["anciens"]["paiements"]), 1)
                if mode == "Chèque":
                    self.assertEqual(CL.pieces_attendues(data, "B")["Chèque"], {"nb": 1, "total": 1700.5})

    def visite(self, date=JOUR):
        self.taches["SO"] = [dict(name="T", creation=VEILLE, starts_on=date, caisse="A")]

    def test_ma_caisse_meme_attribution_sans_construire_les_ventes(self):
        def lot(d1, d2, exclus):
            return {"paiements": [] if "P" in exclus else [
                dict(name="P", mode="Espèces", amount=555, date=JOUR, creation_date=JOUR, saisi_par="B")]}

        with patch.object(R, "_paiements_anciennes_commandes", side_effect=lot):
            for cas in ("magasin", "visite", "sans caisse"):
                with self.subTest(cas=cas):
                    if cas == "visite":
                        self.visite()
                    if cas == "sans caisse":
                        self.taches.clear()
                        self.pes[0].owner = "sans-role"
                    complet = self.rapport()
                    with patch.object(R, "_links", side_effect=AssertionError):
                        resume = self.rapport(sans_detail_ventes=True)
                    for caisse in ("A", "B"):
                        self.assertEqual(CP.pris_par(resume, caisse), CP.pris_par(complet, caisse))
                    self.assertEqual(resume["a_verifier"], complet["a_verifier"])

    def test_visite_bureau_puis_reparation_reglee_plus_tard_08990(self):
        self.visite()
        self.assertEqual(self.rapport("A")["recap"]["grand_total"], 555)
        self.assertEqual(self.rapport("B")["recap"]["grand_total"], 0)
        self.visite(VEILLE)
        self.pes[0].posting_date = VEILLE
        self.assertEqual(self.rapport("B")["recap"]["grand_total"], 555)
        self.assertEqual(R._rapport(VEILLE, VEILLE, "")["recap"]["grand_total"], 0)

    def test_bouton_dette_le_jour_d_une_visite(self):
        self.visite()
        self.pes[0].update(custom_source_sales_order=None, custom_source_row_uid=None, reference_no="ENC-1")
        self.assertEqual(self.rapport("B")["recap"]["grand_total"], 555)

    def test_validation_systeme_le_lendemain_08643(self):
        self.visite(VEILLE)
        self.pes[0].owner = "Administrator"
        self.assertEqual(self.rapport("A")["recap"]["grand_total"], 555)
        self.pes[0].creation = JOUR + " 12:00:03"
        self.assertEqual(self.rapport()["recap"]["grand_total"], 0)

    def test_sans_caisse_direction_seule_hors_totaux_et_pointage(self):
        for auteur in ("Administrator", "robot@aquaworld.local", "sans-role"):
            self.pes[0].owner = auteur
            data = self.rapport()
            self.assertEqual(data["recap"]["grand_total"], 0)
            self.assertEqual([x["name"] for x in data["a_verifier"]], ["P"])
            self.assertEqual(CP.pris_par(data, "A"), [])
            self.assertEqual(data["anciens"]["paiements"], [])
            self.direction.return_value = False
            self.assertEqual(self.rapport()["a_verifier"], [])
            self.direction.return_value = True
        self.refs.clear()
        self.anciens.append(dict(name="P", mode="Espèces", amount=555, date=JOUR, saisi_par="Sans rôle"))
        self.assertEqual(len(self.rapport()["a_verifier"]), 1)
        self.assertEqual(CC.activite_par_caisse(self.rapport()), {})

    def test_banque_visible_sur_vente_et_absente_du_comptage(self):
        for mode in ("Virement", "Carte de crédit", "Chèque", "Traite bancaire LC"):
            self.pes = [paiement(mode=mode, auteur="Administrator", compte="Banque")]
            data = self.rapport()
            self.assertEqual(data["a_verifier"], [])
            self.assertEqual(data["recap"]["grand_total"], 0)
            o = data["employees"][0]["orders"][0]
            self.assertEqual(o["total_paid"], 555)
            self.assertTrue(o["paiements_ailleurs"][0]["compte_sous"]["banque"])

    def test_partenaire_reste_a_part(self):
        self.pes[0].paid_to = COMPTES_PARTENAIRE[0]
        self.assertEqual(G.attributions({"P"}), {})

    def test_reemission_par_robot_suit_la_saisie_initiale(self):
        self.pes = [paiement(nom="P-1", auteur="Administrator", amended_from="P")]
        with patch.object(frappe, "get_all", return_value=[paiement(docstatus=2, received_amount=555,
                                                                   reference_date=JOUR)]):
            self.pes[0].update(received_amount=555, reference_date=JOUR)
            self.assertEqual(G.attributions({"P-1"})["P-1"]["caisse"], "B")

    def test_lien_de_cloture_prime_sur_auteur_different(self):
        self.liens.return_value = {"P": dict(caisse="A", date=JOUR, cloture="CLO")}
        self.assertEqual(self.rapport("A")["recap"]["grand_total"], 555)
        self.assertEqual(self.rapport("B")["recap"]["grand_total"], 0)
        self.lire.assert_not_called()

    def test_comptage_chez_un_tiers_reste_visible_sur_la_vente(self):
        self.liens.return_value = {"P": dict(caisse="C", date=JOUR, cloture="CLO")}
        d = self.rapport()
        self.assertEqual(CP.pris_par(d, "C"), [dict(name="P", mode="Espèces", montant=555)])
        self.assertEqual(CP.pris_par(d, "A") + CP.pris_par(d, "B"), [])
        vente = d["employees"][0]["orders"][0]
        self.assertEqual(vente["paiements_ailleurs"][0]["compte_sous"]["caisse"], "C")
        self.lire.assert_not_called()

    def test_jour_de_reception_deja_compte_meme_si_la_vente_reste_ouverte(self):
        p = dict(date=VEILLE, creation_date=JOUR, jour_reception=JOUR)
        self.assertEqual(CP._jour_compte(p, "B", {("B", JOUR): "CLO"}, VEILLE, JOUR), "CLO")
        self.assertIsNone(CP._jour_compte(p, "B", {("B", VEILLE): "CLO"}, VEILLE, JOUR))

    def test_compte_technique_meme_avec_role_et_homonyme_sans_role(self):
        users = [frappe._dict(name=u, full_name="A") for u in ("Administrator", "agent@aquaworld.local", "x", "d")]
        self.assertEqual(G.caisses_des_auteurs([], {}, users, {"Administrator", "agent@aquaworld.local", "d"}),
                         {"d": "A"})

    def test_deux_caisses_pour_un_compte_sans_choix_arbitraire(self):
        fiches = [frappe._dict(name=c, user_id="agent", status="Active") for c in ("A", "B")]
        self.assertEqual(G.caisses_des_auteurs(fiches, {"A": "A", "B": "B"}, [], set()), {})

    def test_cloture_un_autre_jour_chez_un_tiers_pour_deux_ventes(self):
        self.refs = {"SO": 505, "SO2": 50}
        self.ventes["SO2"] = dict(self.ventes["SO"], owner="b")
        self.liens.return_value = {"P": dict(caisse="C", date=VEILLE, cloture="CLO")}
        d = self.rapport()
        self.assertEqual(d["recap"]["grand_total"], 0)
        for e in d["employees"]:
            self.assertEqual(e["orders"][0]["paiements_ailleurs"][0]["compte_sous"]["caisse"], "C")

    def test_piece_sans_caisse_jamais_attendue_du_principal(self):
        self.pes = [paiement(auteur="Administrator", mode="Chèque", compte="Chèques - A&S")]
        self.db.sql.side_effect = lambda q, *a, **kw: self.pes if "tabPayment Entry" in q else self.sql(q)
        self.db.table_exists.return_value = False
        with patch.object(AL, "nowdate", return_value="2026-12-17"):
            pf = AL._portefeuille(JOUR, {"responsable": "c"})
        self.assertEqual(pf["total"], 555)
        self.assertEqual(pf["chez_employes"], [])
        self.assertFalse(pf["pieces"][0]["chez_principal"])
        self.assertTrue(pf["pieces"][0]["sans_caisse"])

    def test_cheque_de_visite_dans_le_portefeuille_du_technicien(self):
        self.visite()
        self.pes = [paiement(mode="Chèque", compte="Chèques - A&S")]
        self.db.sql.side_effect = lambda q, *a, **kw: self.pes if "tabPayment Entry" in q else self.sql(q)
        self.db.table_exists.return_value = False
        with patch.object(AL, "nowdate", return_value="2026-12-17"):
            pf = AL._portefeuille(JOUR, {"responsable": "b"})
        self.assertEqual(pf["chez_employes"][0]["chez"], "A")

    def test_especes_sans_caisse_hors_du_tiroir_jusqu_au_rattachement(self):
        self.pes = [paiement(auteur="Administrator"), paiement(nom="Q", auteur="c")]
        self.db.sql.side_effect = lambda q, *a, **kw: self.pes if "tabPayment Entry" in q else self.sql(q)
        with patch.object(CT, "paiements_rattaches", return_value={}) as rattaches:
            attente = CT._especes_sans_caisse("C", VEILLE, JOUR)
            self.assertEqual(attente, 555)
            ref = CT.reference_de(655, 0, 0, 0, attente)
            self.assertEqual(ref["absolu"], 655)
            self.assertEqual(CT.attendu_de(None, ref)["attendu"], 100)
            self.assertEqual(CT.attendu_de({"reference": 100, "compte": 100}, ref)["delta"], 0)
            rattaches.return_value = {"P": 555}
            self.assertEqual(CT._especes_sans_caisse("C", VEILLE, JOUR), 0)
