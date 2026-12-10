"""Tests de la ventilation dans la politique, sans écriture de pièces comptables."""
import unittest
from copy import deepcopy
from unittest.mock import patch

from customization_app import politique_paiement as PP

REGLES = {"groupes": {"Technicien": {"jours_dette": 15, "jours_echeance": 45}}, "accords": {}, "defaut": None}
FICHE = {"groupe": "Technicien", "mensuel": False}


def ventilation(**kw):
    v = {"commande": "SO", "client": "C", "total": 700, "livree": 100, "non_livree": 600,
         "a_rapprocher": 0, "anomalies": [], "livraisons": [
             {"bl": "BL-A", "jour": "2026-11-01", "montant": 100, "piece": "PE", "methode": "fifo"}]}
    v.update(kw)
    return v


class TestVentilationPolitique(unittest.TestCase):
    def test_commande_livree_reconnue_sans_date_reste_a_verifier(self):
        affectation = {"commande": "SO", "piece": "PE", "montant": 34.720,
                       "methode": "commande_ttc_rapprochee", "preuve": "TTC rapproché"}
        v = ventilation(total=34.720, livree=34.720, livree_non_datee=34.720,
                        non_livree=0, livraisons=[], affectations_commandes=[affectation])
        s = PP._situation_ventilee(v, FICHE, REGLES, "2026-12-10")
        self.assertEqual((s["etat"], s["motif"], s["retard"], s["montant_hors"]),
                         ("a_verifier", "livree_non_datee", 0, 0))
        self.assertNotIn("limite", s)
        self.assertNotIn("depart", s)
        self.assertEqual(v["livraisons"], [])
        self.assertEqual(v["affectations_commandes"], [affectation])
        self.assertEqual(PP.resume([s])["total"], 0)
        self.assertEqual(PP.clients_hors_regle([{"client": "C", "montant": 34.720, "situation": s}]), {})

    def test_part_non_datee_ne_devient_pas_conforme_avec_bl_dans_delai(self):
        v = ventilation(total=134.720, livree=134.720, livree_non_datee=34.720, non_livree=0,
            livraisons=[{"bl": "A", "jour": "2026-12-01", "montant": 100, "piece": "P"}])
        s = PP._situation_ventilee(v, FICHE, REGLES, "2026-12-10")
        self.assertEqual((s["etat"], s["montant_hors"]), ("a_verifier", 0))
        self.assertEqual(v["livraisons"][0]["situation"]["etat"], PP.DELAI)
        self.assertEqual(sum(l["montant"] for l in v["livraisons"]), 100)
        self.assertEqual(v["livree"], 134.720)

    def test_part_non_datee_ne_gonfle_pas_le_retard_prouve(self):
        v = ventilation(total=134.720, livree=134.720, livree_non_datee=34.720, non_livree=0)
        s = PP._situation_ventilee(v, FICHE, REGLES, "2026-12-10")
        self.assertEqual((s["etat"], s["montant_hors"]), (PP.HORS, 100))
        self.assertEqual(PP.clients_hors_regle([{"client": "C", "montant": 134.720, "situation": s}])["C"]["montant"], 100)

    def test_non_datee_ne_fait_pas_depasser_le_seuil_des_bl_dates(self):
        v = ventilation(total=36.720, livree=36.720, livree_non_datee=32.720, non_livree=0,
            livraisons=[{"bl": "A", "jour": "2026-11-01", "montant": 4, "piece": "P"}])
        s = PP._situation_ventilee(v, FICHE, REGLES, "2026-12-10")
        self.assertEqual((s["etat"], s["montant_hors"]), ("a_verifier", 0))

    def test_ambiguite_non_reconnue_reste_prioritaire_sur_part_reconnue(self):
        v = ventilation(total=40, livree=30, livree_non_datee=30, non_livree=0,
                        a_rapprocher=10, livraisons=[])
        self.assertEqual(PP._situation_ventilee(v, FICHE, REGLES, "2026-12-10")["etat"], "a_rapprocher")

    def test_relance_propage_affectations_sans_dupliquer_les_bl(self):
        affectation = {"commande": "SO", "piece": "P", "montant": 34.720,
                       "methode": "commande_ttc_rapprochee", "preuve": "TTC rapproché"}
        v = ventilation(total=134.720, livree=134.720, livree_non_datee=34.720, non_livree=0,
                        affectations_commandes=[affectation])
        vente = {"client": "C", "commande": "SO", "montant": 134.720, "ventilation": v,
                 "situation": {"etat": PP.HORS, "retard": 1, "montant_hors": 100}}
        clients = [{"customer": "C", "total": 134.720}]
        with patch.object(PP, "regles", return_value=REGLES), \
             patch.object(PP, "ventes_en_dette", return_value=[deepcopy(vente)]), \
             patch.object(PP, "_clients", return_value={"C": FICHE}):
            PP.completer_relance(clients)
        resultat = clients[0]["dette_livree"]
        self.assertEqual(resultat["livree_non_datee"], 34.720)
        self.assertEqual(resultat["affectations_commandes"], [affectation])
        self.assertEqual(sum(l["montant"] for l in resultat["livraisons"]), 100)
        self.assertEqual(resultat["total"], sum(resultat[k] for k in ("livree", "non_livree", "a_rapprocher")))
        self.assertEqual(clients[0]["hors_regle"]["montant"], 100)

    def test_credit_non_affecte_retire_aussi_affectation_commande_non_datee(self):
        v = ventilation(total=34.720, livree=34.720, livree_non_datee=34.720, non_livree=0,
                        livraisons=[], affectations_commandes=[{"commande": "SO", "montant": 34.720}])
        vente = {"client": "C", "commande": "SO", "montant": 34.720, "ventilation": v,
                 "situation": {"etat": "a_verifier"}}
        clients = [{"customer": "C", "total": 30}]
        with patch.object(PP, "regles", return_value=REGLES), patch.object(PP, "ventes_en_dette", return_value=[vente]), \
             patch.object(PP, "_clients", return_value={"C": FICHE}):
            PP.completer_relance(clients)
        resultat = clients[0]["dette_livree"]
        self.assertEqual((resultat["livree"], resultat["livree_non_datee"], resultat["a_rapprocher"]), (0, 0, 30))
        self.assertEqual(resultat["affectations_commandes"], [])

    def test_vente_reconnue_sans_regle_ne_perd_pas_etat_a_verifier(self):
        v = ventilation(total=34.720, livree=34.720, livree_non_datee=34.720, non_livree=0,
                        livraisons=[], affectations_commandes=[])
        source = {"SO": {"commande": "SO", "client": "C", "livraisons": []}}
        with patch("customization_app.dette_livree_lecture.lire_commandes", return_value=source), \
             patch("customization_app.dette_livree_moteur.ventiler_commande", return_value=v), \
             patch("customization_app.echeances_paiement.contexte_par_bl", return_value={}), \
             patch("customization_app.accord_commande.accords_valides", return_value={}), \
             patch.object(PP, "_clients", return_value={"C": FICHE}):
            resultat = PP.dettes_livrees(r={"groupes": {}, "defaut": None, "accords": {}},
                                       aujourdhui="2026-12-10")["SO"]
        self.assertEqual(resultat["situation"]["etat"], "a_verifier")
        self.assertEqual(resultat["montant"], 34.720)

    def test_seule_la_part_livree_echue_est_hors_regle(self):
        v = ventilation(total=900, livree=300, livraisons=[
            {"bl": "BL-A", "jour": "2026-11-01", "montant": 100, "piece": "P1", "methode": "reference_bl"},
            {"bl": "BL-B", "jour": "2026-12-01", "montant": 200, "piece": "P2", "methode": "reference_bl"}])
        s = PP._situation_ventilee(v, FICHE, REGLES, "2026-12-08")
        self.assertEqual((s["etat"], s["montant_hors"]), (PP.HORS, 100))
        self.assertEqual([x["situation"]["limite"] for x in v["livraisons"]], ["2026-11-16", "2026-12-16"])
        client = PP.clients_hors_regle([{"client": "C", "montant": 900, "situation": s}])["C"]
        self.assertEqual(client["montant"], 100)

    def test_plusieurs_petits_bl_ne_contournent_pas_le_seuil(self):
        v = ventilation(total=8, livree=8, non_livree=0, livraisons=[
            {"bl": "A", "jour": "2026-11-01", "montant": 4, "piece": "P1"},
            {"bl": "B", "jour": "2026-11-02", "montant": 4, "piece": "P2"}])
        s = PP._situation_ventilee(v, FICHE, REGLES, "2026-12-08")
        self.assertEqual((s["etat"], s["montant_hors"]), (PP.HORS, 8))

    def test_dette_partiellement_inconnue_ne_devient_pas_conforme(self):
        v = ventilation(total=200, livree=100, non_livree=0, a_rapprocher=100, livraisons=[
            {"bl": "A", "jour": "2026-12-01", "montant": 100, "piece": "P"}])
        s = PP._situation_ventilee(v, FICHE, REGLES, "2026-12-08")
        self.assertEqual(s["etat"], "a_rapprocher")
        self.assertEqual(v["livraisons"][0]["situation"]["etat"], PP.DELAI)

    def test_inconnu_et_non_livre_ne_sont_pas_conformes(self):
        for k, etat in (("a_rapprocher", "a_rapprocher"), ("non_livree", "non_livree")):
            v = ventilation(livree=0, non_livree=0, a_rapprocher=0, livraisons=[])
            v[k] = 700
            s = PP._situation_ventilee(v, FICHE, REGLES, "2026-12-08")
            self.assertEqual(s["etat"], etat)
            self.assertEqual(s["montant_hors"], 0)
            self.assertEqual(PP.resume([s])["total"], 0)

    def test_accord_verifie_pour_chaque_date_de_livraison(self):
        regles = dict(REGLES, accords={"C": {"jours_dette": 90, "jours_echeance": 100, "valable_jusqu_au": "2026-11-10"}})
        v = ventilation(livraisons=[
            {"bl": "A", "jour": "2026-11-01", "montant": 50, "piece": "P1"},
            {"bl": "B", "jour": "2026-11-11", "montant": 50, "piece": "P2"}])
        PP._situation_ventilee(v, FICHE, regles, "2026-12-08")
        self.assertEqual([x["situation"]["etat"] for x in v["livraisons"]], [PP.DELAI, PP.HORS])
        self.assertEqual([x["situation"]["accord"] for x in v["livraisons"]], [True, False])

    def test_espèces_comptent_a_la_reception(self):
        s = PP.juger(REGLES["groupes"]["Technicien"], "2026-11-01", reglements=[("2026-11-10", 100)], aujourdhui="2026-12-08")
        self.assertEqual(s["etat"], PP.OK)

    def test_client_sans_commande_et_credit_non_affecte(self):
        v = ventilation()
        vente = {"client": "C", "commande": "SO", "montant": 100, "ventilation": v,
                 "situation": {"etat": PP.HORS, "retard": 1, "montant_hors": 100}}
        for total, attendu in ((750, (100, 600, 50)), (650, (0, 0, 650))):
            import copy
            clients = [{"customer": "C", "total": total}]
            with patch.object(PP, "regles", return_value=REGLES), patch.object(PP, "ventes_en_dette", return_value=[copy.deepcopy(vente)]), patch.object(PP, "_clients", return_value={"C": FICHE}):
                PP.completer_relance(clients)
            resultat = clients[0]["dette_livree"]
            self.assertEqual(tuple(resultat[k] for k in ("livree", "non_livree", "a_rapprocher")), attendu)
            self.assertEqual(resultat["total"], total)
            if total == 650:
                self.assertIsNone(clients[0]["hors_regle"])

    def test_accord_expire_sans_regle_ne_devient_pas_sous_seuil(self):
        regles = {"groupes": {}, "defaut": None, "accords": {"C": {
            "jours_dette": 15, "jours_echeance": 45, "valable_jusqu_au": "2026-09-30"}}}
        donnees = {"SO": {"commande": "SO", "client": "C", "total": 100, "montant_non_livre": 0,
            "complet": True, "dettes": [{"piece": "P", "montant": 100, "cibles": ["BL"]}],
            "livraisons": [{"bl": "BL", "jour": "2026-10-01", "montant": 100}], "couvertures": []}}
        with patch("customization_app.dette_livree_lecture.lire_commandes", return_value=donnees), patch.object(PP, "_clients", return_value={"C": FICHE}):
            v = PP.dettes_livrees(r=regles, aujourdhui="2026-12-08")["SO"]
        self.assertIsNone(v["situation"])
        self.assertEqual(v["ventilation"]["livree"], 100)

    def test_source_incoherente_reste_visible(self):
        donnees = {"SO": {"commande": "SO", "client": "C", "total": 100, "dettes": [
            {"piece": "P", "montant": 100}, {"piece": "P", "montant": 100}]}}
        with patch("customization_app.dette_livree_lecture.lire_commandes", return_value=donnees), patch.object(PP, "_clients", return_value={"C": FICHE}), patch("customization_app.rapport_prime._dettes_ouvertes", return_value={"SO": {"montant": 100}}):
            v = PP.dettes_livrees(r=REGLES, aujourdhui="2026-12-08")["SO"]
        self.assertEqual(v["ventilation"]["a_rapprocher"], 100)
        self.assertEqual(v["situation"]["etat"], "a_rapprocher")
        self.assertTrue(v["ventilation"]["anomalies"])
