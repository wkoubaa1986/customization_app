"""Bon de fidélité (05/12/2026) : un client « Fiable » de nos secteurs qui paie un entretien reçoit un bon de 10 DT ;
rien avant le 02/01/2027. Règle du 06/12/2026 : après un entretien à plein tarif, valable 7 mois après CET entretien,
gardé par un rendez-vous pris à temps, réservé au grand entretien annuel — chaque condition est un réglage."""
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

    def test_les_refus_de_la_regle_du_06_12(self):
        self.assertEqual(BF.decision(dict(OUI, avec_bon=True)), "avec_bon")              # payé avec un bon : pas le plein tarif
        self.assertEqual(BF.decision(dict(OUI, petit_entretien=True)), "petit_entretien")
        self.assertEqual(BF.decision(dict(OUI, avec_bon=True, badge="À relancer")), "pas_fiable")   # « les fidèles seulement » d'abord
        self.assertEqual(BF.decision(dict(OUI, petit_entretien=True, bon_en_cours=True)), "bon_en_cours")
        for motif in ("avec_bon", "petit_entretien"):
            self.assertIn(motif, BF.MOTIFS)

    def test_la_date_limite_se_compte_depuis_l_entretien(self):
        self.assertEqual(str(BF.date_de_fin("2027-01-04", 7)), "2027-08-04")
        self.assertEqual(str(BF.date_de_fin("2027-01-04", 8)), "2027-09-04")
        self.assertEqual(str(BF.date_de_fin("2027-06-30", 8)), "2028-02-29")          # fin de mois : le dernier jour
        self.assertEqual(str(BF.date_de_fin("2027-01-04", 0)), "2027-02-04")          # réglage vidé : un mois, jamais zéro

    def test_un_rendez_vous_pris_a_temps_garde_le_bon(self):
        fin = "2027-08-04"
        rdv = lambda pris, prevu: {"pris_le": pris, "prevu_le": prevu}
        # pris avant la limite, pour un jour d'après : le bon tient jusqu'à ce jour
        self.assertEqual(str(BF.rendez_vous_a_temps(fin, [rdv("2027-07-28", "2027-08-12")])), "2027-08-12")
        self.assertEqual(str(BF.rendez_vous_a_temps(fin, [rdv("2027-08-04", "2027-08-09")])), "2027-08-09")   # le dernier jour compte
        # pris trop tard : rien
        self.assertIsNone(BF.rendez_vous_a_temps(fin, [rdv("2027-08-05", "2027-08-12")]))
        # prévu avant la limite : le bon est déjà valable ce jour-là, rien à prolonger
        self.assertIsNone(BF.rendez_vous_a_temps(fin, [rdv("2027-07-20", "2027-08-02")]))
        # plusieurs : le plus proche
        self.assertEqual(str(BF.rendez_vous_a_temps(fin, [rdv("2027-07-01", "2027-09-01"), rdv("2027-08-01", "2027-08-10")])), "2027-08-10")
        self.assertIsNone(BF.rendez_vous_a_temps(fin, []))
        self.assertIsNone(BF.rendez_vous_a_temps(fin, [{"pris_le": None, "prevu_le": "2027-08-12"}]))

    def test_reglages_par_defaut(self):
        self.assertEqual((B.DEFAUTS["fidelite_actif"], B.DEFAUTS["fidelite_montant"], B.DEFAUTS["fidelite_a_temps_mois"]), (1, 10.0, 7))
        # chaque condition de la règle du 06/12/2026 est un réglage (« garde les détails paramétrables »)
        self.assertEqual([B.DEFAUTS[k] for k in ("fidelite_plein_tarif", "fidelite_grand_entretien", "fidelite_rdv_prolonge",
                                                 "complet_fidelite")], [1, 1, 1, 1])
        self.assertEqual(sorted(B.DEFAUTS["zone_gouvernorats"].split("\n")),
                         ["Ariana", "Ben Arous", "Bizerte", "Manouba", "Nabeul", "Tunis"])
        self.assertEqual(BF.MOTIF, B.MOTIF_FIDELITE)

    def test_les_reglages_sont_sur_l_ecran(self):
        import json, os
        chemin = os.path.join(os.path.dirname(B.__file__), "customize_erpnext", "doctype", "config_bons_reduction",
                              "config_bons_reduction.json")
        champs = {f["fieldname"]: f for f in json.load(open(chemin, encoding="utf-8"))["fields"]}
        for cle in ("fidelite_a_temps_mois", "fidelite_plein_tarif", "fidelite_grand_entretien", "fidelite_rdv_prolonge",
                    "complet_fidelite", "retour_mois", "retour_une_fois", "retour_type", "retour_montant", "complet_retour",
                    "seul_actif", "seul_mois", "offre_site_fait_seul"):
            self.assertIn(cle, champs, cle)
            self.assertIn(cle, B.DEFAUTS, cle)
            self.assertFalse(champs[cle].get("hidden"), cle)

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
    CFG = {"date_debut": "2027-01-02", "fidelite_actif": 1, "fidelite_montant": 10.0, "fidelite_a_temps_mois": 7,
           "fidelite_plein_tarif": 1, "fidelite_grand_entretien": 1, "fidelite_rdv_prolonge": 1, "complet_fidelite": 1,
           "zone_gouvernorats": "Ariana\nBen Arous\nManouba\nTunis"}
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

    def _candidats(self, badges=None, exclus=(), paiement=None, payes=None, annuel=None, cfg=None):
        from customization_app import badges_client as BC
        from customization_app import entretien_complet as EC
        from customization_app import fiabilite_paiement as FP

        badges = badges or {}
        annuel = annuel or {}                            # {client: False} = aucun filtre annuel dû d'ici la date limite
        cfg = cfg or self.cfg
        with patch.object(BF, "_entretiens_payes", return_value=payes if payes is not None else self.payes), \
                patch.object(EC, "etat_client", side_effect=lambda c, jour=None: {"annuel": annuel.get(c, True)}), \
                patch.object(BC, "mesures_entretien", side_effect=lambda cl, *a, **k: {c: {"c": c} for c in cl}), \
                patch.object(BC, "badge_entretien", side_effect=lambda m, *a, **k: {"badge": badges.get((m or {}).get("c"), FIABLE)}), \
                patch.object(B, "_client_exclu", side_effect=lambda c, cfg: "Client du partenaire" if c in exclus else None), \
                patch.object(FP, "etat", side_effect=lambda c, cfg: {"niveau": (paiement or {}).get(c, FP.OK)}), \
                patch.object(B, "reglages", return_value=cfg):
            return self._vrais_candidats(self.JOUR, cfg)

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

    def test_plein_tarif_et_grand_entretien(self):
        import frappe

        a, b, c, d = self.clients[:4]
        frappe.db.delete(B.DOCTYPE, {"client": ["in", self.clients]})
        payes = {k: dict(self.payes[k]) for k in (a, b, c, d)}
        payes[b]["avec_bon"] = True                      # il a payé avec un bon : celui-ci ne compte pas
        retenus, ecartes = self._candidats(payes=payes, annuel={c: False, d: None})
        self.assertEqual([r["client"] for r in retenus], [a, d])                    # d : aucun filtre annuel connu → il l'a
        self.assertEqual((ecartes["avec_bon"], ecartes["petit_entretien"]), (1, 1))
        self.assertEqual(str(retenus[0]["fin"]), "2027-08-11")                      # 7 mois après l'entretien du 11/01
        # les deux conditions se décochent dans le réglage
        libre = dict(self.cfg, fidelite_plein_tarif=0, fidelite_grand_entretien=0, fidelite_a_temps_mois=8)
        retenus, ecartes = self._candidats(payes=payes, annuel={c: False}, cfg=libre)
        self.assertEqual([r["client"] for r in retenus], [a, b, c, d])
        self.assertEqual(str(retenus[0]["fin"]), "2027-09-11")

    def test_le_bon_est_garde_jusqu_au_rendez_vous_pris_a_temps(self):
        import frappe

        a, b, c = self.clients[:3]
        frappe.db.delete(B.DOCTYPE, {"client": ["in", self.clients]})
        noms = {}
        for client, fin in ((a, "2027-08-11"), (b, "2027-08-11"), (c, "2027-08-08")):
            noms[client] = frappe.get_doc({"doctype": B.DOCTYPE, "client": client, "motif": BF.MOTIF, "type_reduction": B.MONTANT_FIXE,
                                           "montant": 10, "valable_jusquau": fin}).insert(ignore_permissions=True).name
        frappe.db.set_value(B.DOCTYPE, noms[c], "statut", B.EXPIRE)                  # expiré avant-hier : repris
        rdv = {a: [{"pris_le": "2027-08-05", "prevu_le": "2027-08-20"}],             # pris à temps
               b: [{"pris_le": "2027-08-12", "prevu_le": "2027-08-20"}],             # pris trop tard
               c: [{"pris_le": "2027-08-01", "prevu_le": "2027-08-14"}]}
        with patch.object(BF, "_rendez_vous_ouverts", return_value=rdv), patch("frappe.db.commit"), patch.object(B, "_trace_client") as trace:
            r = BF.garder_pour_rendez_vous("2027-08-10")
        self.assertEqual(r, {"gardes": 1, "repris": 1})
        lus = {k: frappe.db.get_value(B.DOCTYPE, v, ["valable_jusquau", "statut"]) for k, v in noms.items()}
        self.assertEqual((str(lus[a][0]), lus[a][1]), ("2027-08-20", B.EMIS))
        self.assertEqual(str(lus[b][0]), "2027-08-11")
        self.assertEqual((str(lus[c][0]), lus[c][1]), ("2027-08-14", B.EMIS))
        self.assertEqual(trace.call_count, 2)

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
                                                                     "type_reduction", "statut", "note", B.CHAMP_COMPLET])[0]
        # valable 7 mois après l'entretien du 11/01 (et non plus 8 mois après le jour de l'envoi)
        self.assertEqual((bon.motif, bon.montant, str(bon.valable_jusquau), bon.liste_appel, bon.type_reduction, bon.statut),
                         (BF.MOTIF, 10.0, "2027-08-11", BF.ORIGINE, B.MONTANT_FIXE, B.EMIS))
        self.assertEqual(bon[B.CHAMP_COMPLET], 1)                                   # il demande l'entretien complet
        self.assertTrue(sms.call_args.kwargs.get("complet") or bon[B.CHAMP_COMPLET])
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
        gardes = {"gardes": 0, "repris": 0}
        with patch.object(B, "reglages", return_value=dict(self.cfg, date_debut="2999-01-01")), patch.object(BF, "envoyer") as envoi, \
                patch.object(BF, "garder_pour_rendez_vous", return_value=gardes):
            r = BF.passage_du_matin()
        self.assertTrue(r["attente"])
        envoi.assert_not_called()
        # éteint : plus de nouveau bon, mais un bon déjà offert reste gardé pour le rendez-vous pris à temps
        with patch.object(B, "reglages", return_value=dict(self.cfg, date_debut="2020-01-01", fidelite_actif=0)), patch.object(BF, "envoyer") as envoi, \
                patch.object(BF, "garder_pour_rendez_vous", return_value=gardes) as garde:
            self.assertEqual(BF.passage_du_matin(), {"actif": False, "rendez_vous": gardes})
        envoi.assert_not_called()
        garde.assert_called_once()
        with patch.object(B, "reglages", return_value=dict(self.cfg, fidelite_actif=0, fidelite_rdv_prolonge=0)), \
                patch.object(BF, "garder_pour_rendez_vous") as garde:
            BF.passage_du_matin()
        garde.assert_not_called()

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
