"""Une pièce de remise Aramex, plusieurs paiements. Hors site, sans photo ni appel externe."""
import unittest
from unittest import mock

import frappe

from customization_app import argent_liquide as AL
from customization_app import caisse_cloture as CL
from customization_app import caisse_collecte as CC
from customization_app import caisse_encaissement_aramex as AR
from customization_app import caisse_paiements as CP
from customization_app import caisse_pieces
from customization_app import caisse_pointage as PP


def portion(nom, bordereau="10000001", **champs):
    pe = frappe._dict(name=nom, company="Test", subject=None, reference_date="2026-12-15",
                      reference_no=AR.libelle_reference("Chèque", "0000123", "Banque A", bordereau),
                      content_hash="photo")
    pe.update(champs)
    return pe


def rapport():
    ref = portion("PE1").reference_no
    return {
        "employees": [{"employe": "A", "orders": [{"payments": [
            {"name": "PE1", "mode": "Chèque", "amount": 60, "reference_no": ref},
            {"name": "PE3", "mode": "Chèque", "amount": 5, "hors_periode": True, "reference_no": ref},
        ]}]}],
        "anciens": {"paiements": [
            {"name": "PE2", "mode": "Chèque", "amount": 40, "saisi_par": "A",
             "reference_no": portion("PE2", "10000002").reference_no},
            {"name": "PE4", "mode": "Chèque", "amount": 10, "saisi_par": "B", "reference_no": ref},
            {"name": "PE5", "mode": "Chèque", "amount": 15, "saisi_par": "A", "exclu": True},
            {"name": "PE6", "mode": "Chèque", "amount": 20, "saisi_par": "A", "deja_compte": {"cloture": "X"}},
        ]},
        "recap": {"par_mode": {"Chèque": 100}, "grand_total": 100},
    }


class TestPieceAramex(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(frappe, "get_system_settings", return_value=None))
        self.db = self.enterContext(mock.patch.object(frappe, "db", mock.Mock()))

    def test_commande_et_ancien_paiement_une_seule_remise(self):
        data = rapport()
        self.db.sql.return_value = [portion("PE1"), portion("PE2", "10000002")]
        attendu = PP.attendu_pour("A", {"data": data})
        self.assertEqual(self.db.sql.call_args.args[1][1], ("PE1", "PE2"))
        self.assertEqual(attendu, {"Chèque": [100], "Traite": [], "source": "jour"})
        self.assertEqual(CL.pieces_attendues(data, "A")["Chèque"], {"nb": 1, "total": 100})
        self.assertEqual([p["montant"] for p in CP.pris_par(data, "A")], [60, 40])
        self.assertEqual(data, rapport())
        pointage = PP.pointer(attendu, {"Chèque": [100]})
        self.assertEqual(pointage["ecarts"], 0)
        self.assertEqual(PP.pointer(attendu, {}, {"Chèque": 1})["ecarts"], 0)
        self.assertEqual(PP.pointer(attendu, {"Chèque": [60, 40]})["Chèque"]["manquantes"], [100])
        carte = {"pointage_pieces": PP.en_texte(pointage), "pointage_ecarts": pointage["ecarts"]}
        self.assertEqual(CC._resume_pointage(carte), "")

    def test_collecte_recoit_le_cheque_entier(self):
        self.db.sql.return_value = [portion("PE1"), portion("PE2", "10000002")]
        attendu = CL.pieces_attendues(rapport(), "A")["Chèque"]
        cl = frappe._dict(name="CLO-A", caisse="A", docstatus=0, statut=CC.STATUT_A_COLLECTER,
                          valide_par="A", especes_remises=0, nb_cheques_remis=attendu["nb"],
                          montant_cheques_remis=attendu["total"], detail_cheques_remis="100,000")
        for obj, nom, resultat in ((frappe, "only_for", None), (frappe, "get_doc", cl),
                                   (CC, "_exiger_collecteur", "titulaire"), (CC, "bloque_collecte", None),
                                   (CC, "_caisse_de", "B"), (CC.CR, "appliquer_revue", None)):
            self.enterContext(mock.patch.object(obj, nom, return_value=resultat))
        with mock.patch.object(frappe, "session", frappe._dict(user="B")), mock.patch.object(CC, "finaliser") as valider:
            CC.collecter.__wrapped__(cl.name, 0, cheques_recus="100")
        valider.assert_called_once_with(cl)
        self.assertEqual((cl.nb_cheques_recus, cl.montant_cheques_recus), (1, 100))

    def test_cheques_ordinaires_de_meme_numero_aucune_recherche_aramex(self):
        data = rapport()
        data["employees"][0]["orders"][0]["payments"][0]["reference_no"] = "0000123 - Banque A"
        data["anciens"]["paiements"][0]["reference_no"] = "0000123 - Banque A"
        self.assertEqual(PP.attendu_pour("A", {"data": data})["Chèque"], [60, 40])
        self.db.sql.assert_not_called()

    def test_deux_cheques_identiques_en_apparence_restent_distincts(self):
        docs = []

        def noter(champs):
            docs.append(champs)
            return mock.Mock()

        with mock.patch.object(frappe, "get_doc", side_effect=noter), mock.patch.object(AR, "_", str):
            AR._tracer_piece({"montant": 100}, ["PE1", "PE2"])
            AR._tracer_piece({"montant": 100}, ["PE3"])
        self.assertEqual(docs[0]["subject"], docs[1]["subject"])
        self.assertNotEqual(docs[0]["subject"], docs[2]["subject"])
        self.db.sql.return_value = [portion(d["reference_name"], subject=d["subject"]) for d in docs]
        data = rapport()
        del data["employees"][0]["orders"][0]["payments"][1]["hors_periode"]
        data["employees"][0]["orders"][0]["payments"][1]["amount"] = 100
        self.assertEqual(PP.attendu_pour("A", {"data": data})["Chèque"], [100, 100])

    def test_ancienne_piece_sans_preuve_ou_avec_des_indices_contradictoires(self):
        for changement in (dict(content_hash=None), dict(content_hash="autre"), dict(company="Autre"),
                           dict(reference_date="2026-12-14"), dict(reference_date=None),
                           dict(reference_no=AR.libelle_reference("Chèque", "0000124", "Banque A", "10000002")),
                           dict(reference_no=AR.libelle_reference("Chèque", "0000123", "Banque B", "10000002")),
                           dict(reference_no="Chèque N° 0000123 - Banque A")):
            with self.subTest(changement=changement):
                self.db.sql.return_value = [portion("PE1"), portion("PE2", "10000002", **changement)]
                self.assertEqual(PP.attendu_pour("A", {"data": rapport()})["Chèque"], [60, 40])
        self.db.sql.return_value = [portion("PE1"), portion("PE2"), portion("PE2", content_hash="autre")]
        self.assertEqual(PP.attendu_pour("A", {"data": rapport()})["Chèque"], [60, 40])

    def test_portefeuille_traite_avec_avoir_et_pieces_deja_deposees_ou_non_collectees(self):
        ref = AR.libelle_reference("Traite bancaire", "0000123", "", "10000001")
        avoir = "Avoir client — excédent de la remise Aramex (10000001) / Traite N° 0000123"
        self.db.sql.return_value = [portion("T", reference_no=ref), portion("AV", reference_no=avoir)]
        pieces = [dict(name=nom, type="Traite", numero=avoir if nom == "AV" else ref,
                       montant=montant, chez_principal=nom != "E",
                       depose_le="2026-12-15" if nom == "D" else None)
                  for nom, montant in (("T", 60.001), ("AV", 39.999), ("E", 10), ("D", 10))]
        with mock.patch.object(AL, "_portefeuille", return_value={"pieces": pieces}), \
                mock.patch.object(CC, "config", return_value={}), mock.patch("frappe.utils.nowdate"):
            attendu = PP.attendu_pour("Collecteur", {}, tiroir={"attendu": 1})
        self.assertEqual(self.db.sql.call_args.args[1][1], ("T", "AV"))
        self.assertEqual(attendu, {"Chèque": [], "Traite": [100], "source": "main"})

    def test_une_meme_cle_ne_melange_pas_les_types(self):
        lignes = [dict(name=nom, type=mode, montant=50) for nom, mode in (("C", "Chèque"), ("T", "Traite"))]
        self.assertEqual(PP.par_piece(lignes, {"C": 1, "T": 1}), {"Chèque": [50], "Traite": [50]})

    def test_encaissement_sans_photo_trace_par_piece_avoir_compris(self):
        colis = [dict(paiement="P1", client="C", montant=60, bordereau="10000001"),
                 dict(paiement="P2", client="C", montant=50, bordereau="10000002")]
        pieces = [dict(mode="Chèque", numero="0000123", banque="B", montant=100, date="2026-12-15"),
                  dict(mode="Traite bancaire", numero="1234", banque="", montant=20, date="2026-12-15")]

        def convertir(c, portions, reliquat):
            return {"paiements": [{"nom": c["paiement"] + p["numero"], "piece": AR._piece_libelle(p)}
                                 for p, montant in portions], "reliquat": reliquat}

        for obj, nom, resultat in ((frappe, "only_for", None), (frappe, "get_doc", None),
                                   (AR, "_colis", colis), (AR, "_valider_pieces", pieces), (AR, "_avoir", "AV"),
                                   (caisse_pieces, "dispense_photo", True), (caisse_pieces, "tracer_dispense", None),
                                   (caisse_pieces, "avertissements", [])):
            self.enterContext(mock.patch.object(obj, nom, return_value=resultat))
        with mock.patch.object(AR, "_convertir", side_effect=convertir), mock.patch.object(AR, "_tracer_piece") as trace:
            AR.encaisser.__wrapped__(["P1", "P2"], paiements=pieces)
        self.assertEqual(trace.call_args_list, [mock.call(pieces[0], ["P10000123", "P20000123"]),
                                               mock.call(pieces[1], ["P21234", "AV"])])
