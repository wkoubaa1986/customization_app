"""Bon de fidélité (05/12/2026) : un client « Fiable » du Grand Tunis qui paie un entretien reçoit un bon de 10 DT
valable 8 mois ; rien avant le 02/01/2027."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from customization_app import bon_fidelite as BF
from customization_app import bons_reduction as B
from customization_app.badges_client import FIABLE

OUI = {"deja_remercie": False, "badge": FIABLE, "dans_la_zone": True, "exclu": None, "paiement_ok": True, "bon_en_cours": False}


class TestDecision(unittest.TestCase):
    def test_le_client_fiable_du_grand_tunis_a_son_bon(self):
        self.assertIsNone(BF.decision(OUI))

    def test_chaque_refus(self):
        for cle, valeur, motif in (("deja_remercie", True, "deja_remercie"), ("badge", "À relancer", "pas_fiable"),
                                   ("badge", "", "pas_fiable"), ("dans_la_zone", False, "hors_zone"),
                                   ("exclu", "Client du partenaire", "exclu"), ("paiement_ok", False, "paiement"),
                                   ("bon_en_cours", True, "bon_en_cours")):
            self.assertEqual(BF.decision(dict(OUI, **{cle: valeur})), motif, cle)
            self.assertIn(motif, BF.MOTIFS)

    def test_huit_mois(self):
        self.assertEqual(str(BF.date_de_fin("2027-01-04", 8)), "2027-09-04")
        self.assertEqual(str(BF.date_de_fin("2027-06-30", 8)), "2028-02-29")          # fin de mois : le dernier jour
        self.assertEqual(str(BF.date_de_fin("2027-01-04", 0)), "2027-02-04")          # réglage vidé : un mois, jamais zéro

    def test_reglages_par_defaut(self):
        self.assertEqual((B.DEFAUTS["fidelite_actif"], B.DEFAUTS["fidelite_montant"], B.DEFAUTS["fidelite_validite_mois"]), (1, 10.0, 8))
        self.assertEqual(sorted(B.DEFAUTS["fidelite_gouvernorats"].split("\n")), ["Ariana", "Ben Arous", "Manouba", "Tunis"])
        self.assertEqual(BF.MOTIF, B.MOTIF_FIDELITE)

    def test_origine_commune_avec_le_bilan(self):
        from customization_app import bons_bilan as BB

        self.assertEqual(BB.ORIGINE_FIDELITE, BF.ORIGINE)
        motifs, personnes = BB.resumer_bons([
            {"motif": "Fidélité", "statut": B.EMIS, "valable_jusquau": "2027-09-01", "offert_par": "Administrator", "origine": BF.ORIGINE},
            {"motif": "Fidélité", "statut": B.EMIS, "valable_jusquau": "2027-09-01", "offert_par": "Salma"},
            {"motif": "Relance d’entretien", "statut": B.EMIS, "valable_jusquau": "2027-09-01", "offert_par": "Administrator", "auto": True},
        ], "2027-01-05")
        self.assertEqual({m["titre"] for m in motifs}, {BF.ORIGINE, "Fidélité", BB.ORIGINE_AUTO})
        self.assertEqual([p["titre"] for p in personnes], ["Salma"])                  # la machine n'est pas une personne


class TestZone(unittest.TestCase):
    ZONE = ["Ariana", "Ben Arous", "Manouba", "Tunis"]

    def test_grand_tunis_quelle_que_soit_l_ecriture(self):
        import frappe
        frappe.set_user("Administrator")
        self.assertTrue(BF.dans_la_zone(["Tunis"], self.ZONE))
        self.assertTrue(BF.dans_la_zone(["BEN AROUS "], self.ZONE))
        self.assertTrue(BF.dans_la_zone(["Sousse", "ariana"], self.ZONE))            # une de ses adresses suffit
        self.assertFalse(BF.dans_la_zone(["Nabeul"], self.ZONE))
        self.assertFalse(BF.dans_la_zone([], self.ZONE))                              # adresse inconnue : pas de bon
        self.assertFalse(BF.dans_la_zone([None, ""], self.ZONE))

    def test_zone_vide_partout(self):
        self.assertTrue(BF.dans_la_zone(["Nabeul"], []))
        self.assertTrue(BF.dans_la_zone([], ["  "]))


class TestSms(unittest.TestCase):
    def test_le_sms_remercie_et_porte_le_bon(self):
        import frappe
        frappe.set_user("Administrator")
        texte = B.message_sms(BF.MOTIF, "Sami Essai", B.MONTANT_FIXE, 10, "2027-09-04", "AWABC12")
        self.assertIn("Merci", texte)
        self.assertIn("AWABC12", texte)
        self.assertIn("04/09/2027", texte)
        self.assertIn("10", texte)
        self.assertNotIn("{", texte)

    def test_modele_reglable(self):
        from customization_app import modeles_sms as M

        self.assertIn("bon_fidelite", M.DEFAUTS)
        self.assertIn("bon_fidelite", M.BALISES)
        import json, os
        chemin = os.path.join(os.path.dirname(M.__file__), "customize_erpnext", "doctype", "config_modeles_sms", "config_modeles_sms.json")
        champs = [f["fieldname"] for f in json.load(open(chemin))["fields"]]
        self.assertIn("bon_fidelite", champs)


class TestPassage(unittest.TestCase):
    """En base, sur de faux entretiens : qui est retenu, et le bon créé."""

    JOUR = "2027-01-12"
    CFG = {"date_debut": "2027-01-02", "fidelite_actif": 1, "fidelite_montant": 10.0, "fidelite_validite_mois": 8,
           "fidelite_gouvernorats": "Ariana\nBen Arous\nManouba\nTunis"}
    _vrais_candidats = staticmethod(BF.candidats)      # gardée : `envoyer` est essayé avec `candidats` remplacée

    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("fidelite")
        self.cfg = dict(B.reglages(), **self.CFG)
        self.clients = [c.name for c in frappe.get_all("Customer", filters={"disabled": 0}, fields=["name"], limit=6)]
        self.payes = {c: {"bl": "ESSAI-BL-%d" % i, "le": frappe.utils.getdate("2027-01-11"), "gouvernorat": "Tunis"}
                      for i, c in enumerate(self.clients)}

    def tearDown(self):
        import frappe
        frappe.db.rollback(save_point="fidelite")

    def _candidats(self, badges=None, exclus=(), paiement=None, payes=None):
        from customization_app import badges_client as BC
        from customization_app import fiabilite_paiement as FP

        badges = badges or {}
        with patch.object(BF, "_entretiens_payes", return_value=payes if payes is not None else self.payes), \
                patch.object(BC, "mesures_entretien", side_effect=lambda cl, *a, **k: {c: {"c": c} for c in cl}), \
                patch.object(BC, "badge_entretien", side_effect=lambda m, *a, **k: {"badge": badges.get((m or {}).get("c"), FIABLE)}), \
                patch.object(B, "_client_exclu", side_effect=lambda c, cfg: "Client du partenaire" if c in exclus else None), \
                patch.object(FP, "etat", side_effect=lambda c, cfg: {"niveau": (paiement or {}).get(c, FP.OK)}), \
                patch.object(B, "reglages", return_value=self.cfg):
            return self._vrais_candidats(self.JOUR, self.cfg)

    def test_qui_est_retenu(self):
        import frappe
        from customization_app import fiabilite_paiement as FP

        a, b, c, d, e, f = self.clients
        frappe.db.delete(B.DOCTYPE, {"client": ["in", self.clients]})
        self.payes[b]["gouvernorat"] = "Sousse"
        frappe.get_doc({"doctype": B.DOCTYPE, "client": e, "motif": B.MOTIF_EXCUSE, "type_reduction": B.MONTANT_FIXE,
                        "montant": 10, "valable_jusquau": "2027-06-01"}).insert(ignore_permissions=True)
        retenus, ecartes = self._candidats(badges={c: "À relancer"}, exclus={d}, paiement={f: FP.DETTE})
        self.assertEqual([r["client"] for r in retenus], [a])
        self.assertEqual({k: v for k, v in ecartes.items() if v},
                         {"hors_zone": 1, "pas_fiable": 1, "exclu": 1, "bon_en_cours": 1, "paiement": 1})

    def test_le_passage_cree_le_bon_et_ne_remercie_qu_une_fois(self):
        import frappe
        from customization_app import relances_config as RC

        a = self.clients[0]
        frappe.db.delete(B.DOCTYPE, {"client": a})
        payes = {a: self.payes[a]}
        with patch.object(RC, "clients_refus_sms", return_value=set()), patch("frappe.db.commit"), \
                patch.object(B, "envoyer_sms", return_value={"etat": "simulé (dev) vers 20000000"}) as sms, \
                patch.object(BF, "candidats", side_effect=lambda *x, **k: self._candidats(payes=payes)), \
                patch.object(B, "reglages", return_value=self.cfg):
            r = BF.envoyer(today=self.JOUR)
        self.assertEqual((r["bons"], r["sms"], r["echecs"]), (1, 1, 0))
        bon = frappe.get_all(B.DOCTYPE, filters={"client": a}, fields=["motif", "montant", "valable_jusquau", "liste_appel",
                                                                     "type_reduction", "statut", "note"])[0]
        self.assertEqual((bon.motif, bon.montant, str(bon.valable_jusquau), bon.liste_appel, bon.type_reduction, bon.statut),
                         (BF.MOTIF, 10.0, "2027-09-12", BF.ORIGINE, B.MONTANT_FIXE, B.EMIS))
        self.assertIn("ESSAI-BL-0", bon.note)
        self.assertEqual(sms.call_count, 1)
        # le lendemain, le même entretien est encore dans la fenêtre : déjà remercié (et le bon est en cours)
        retenus, ecartes = self._candidats(payes=payes)
        self.assertEqual(retenus, [])
        # le bon est né aujourd'hui (vraie date) : il compte comme remerciement d'un entretien antérieur ou du jour
        self.assertEqual(ecartes["deja_remercie"] + ecartes["bon_en_cours"], 1)

    def test_refus_des_sms_le_bon_sans_sms(self):
        import frappe
        from customization_app import relances_config as RC

        a = self.clients[0]
        frappe.db.delete(B.DOCTYPE, {"client": a})
        payes = {a: self.payes[a]}
        with patch.object(RC, "clients_refus_sms", return_value={a}), patch("frappe.db.commit"), \
                patch.object(B, "envoyer_sms") as sms, \
                patch.object(BF, "candidats", side_effect=lambda *x, **k: self._candidats(payes=payes)), \
                patch.object(B, "reglages", return_value=self.cfg):
            r = BF.envoyer(today=self.JOUR)
        self.assertEqual((r["bons"], r["sms"]), (1, 0))
        sms.assert_not_called()

    def test_rien_avant_le_jour_regle_ni_si_eteint(self):
        with patch.object(B, "reglages", return_value=dict(self.cfg, date_debut="2999-01-01")), patch.object(BF, "envoyer") as envoi:
            r = BF.passage_du_matin()
        self.assertTrue(r["attente"])
        envoi.assert_not_called()
        with patch.object(B, "reglages", return_value=dict(self.cfg, date_debut="2020-01-01", fidelite_actif=0)), patch.object(BF, "envoyer") as envoi:
            self.assertEqual(BF.passage_du_matin(), {"actif": False})
        envoi.assert_not_called()

    def test_un_entretien_d_avant_le_demarrage_ne_compte_pas(self):
        with patch.object(BF, "_entretiens_payes", return_value={}) as lus:
            BF.candidats("2027-01-04", self.cfg)
            self.assertEqual(str(lus.call_args[0][0]), "2027-01-02")                  # pas le 28/12 : rien de rétroactif
            BF.candidats("2027-01-04", self.cfg, avant_le_debut=True)                # l'aperçu, lui, regarde la semaine
            self.assertEqual(str(lus.call_args[0][0]), "2026-12-28")

    def test_le_cron_du_matin_le_lance(self):
        from customization_app import relance_bon as RB

        with patch.object(BF, "passage_du_matin", return_value={}) as fidelite, patch.object(RB, "passage_du_matin", return_value={}):
            RB.run_cron()
        fidelite.assert_called_once()
