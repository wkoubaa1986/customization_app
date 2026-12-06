"""Rythme des SMS (06/12/2026, son « oui ») : le code filtres 30 jours après un rappel resté sans réponse (3e SMS ou
SMS de réveil), une fois par an, sans retirer personne des listes d'appel ; et le SMS de réveil des « À requalifier »
qui porte la remise en service quand le client y a droit."""
from __future__ import annotations

import datetime
import unittest
from unittest.mock import patch

from customization_app import badges_client as BC
from customization_app import bons_reduction as B
from customization_app import suite_filtres as SF
from customization_app.Maintenance import sms_reveil as SR

JOUR = datetime.date(2027, 3, 1)


class TestFenetre(unittest.TestCase):
    def test_trente_a_soixante_jours_apres_le_rappel(self):
        du, au = SF.fenetre(JOUR, 30, 60)
        self.assertEqual((str(du), str(au)), ("2026-12-31", "2027-01-30"))

    def test_un_reglage_vide_ou_absurde_ne_donne_jamais_le_jour_meme(self):
        du, au = SF.fenetre(JOUR, 0, 0)                      # 0 jour : le code partirait avec le rappel
        self.assertEqual((str(du), str(au)), ("2027-02-28", "2027-02-28"))
        du, au = SF.fenetre(JOUR, 30, 10)                    # âge maximum sous le délai : la fenêtre d'un jour
        self.assertEqual(du, au)


class TestDernierRappel(unittest.TestCase):
    def test_le_plus_recent_des_deux(self):
        r = SF.dernier_rappel([("C1", "2027-01-10"), ("C2", "2027-01-05")], [("C2", "2027-01-20"), ("C3", "2027-01-02")])
        self.assertEqual(r["C1"], {"le": datetime.date(2027, 1, 10), "source": SF.SMS3})
        self.assertEqual(r["C2"], {"le": datetime.date(2027, 1, 20), "source": SF.REVEIL})
        self.assertEqual(r["C3"]["source"], SF.REVEIL)

    def test_lignes_vides_ignorees(self):
        self.assertEqual(SF.dernier_rappel([(None, "2027-01-10"), ("C1", None)], None), {})


class TestDecision(unittest.TestCase):
    RAPPEL = "2027-01-15"

    def test_sans_reponse_il_recoit_le_code(self):
        self.assertIsNone(SF.decision(self.RAPPEL, numero="98511119"))
        # une commande d'AVANT le rappel ne compte pas : c'est depuis le rappel qu'il n'a rien fait
        self.assertIsNone(SF.decision(self.RAPPEL, revenu_le="2027-01-14", numero="98511119"))

    def test_revenu_depuis_le_rappel(self):
        self.assertEqual(SF.decision(self.RAPPEL, revenu_le="2027-01-15", numero="98511119"), "revenu")
        self.assertEqual(SF.decision(self.RAPPEL, revenu_le="2027-02-01", numero="98511119"), "revenu")

    def test_chaque_motif(self):
        base = {"numero": "98511119"}
        for cle, motif in (("rendez_vous", "rendez_vous"), ("perdu", "perdu"), ("refus_sms", "refus_sms"), ("exclu", "exclu"),
                           ("zone_partenaire", "zone_partenaire"), ("sms_recent", "sms_recent"),
                           ("bon_en_cours", "bon_en_cours"), ("deja_recu", "deja_recu")):
            self.assertEqual(SF.decision(self.RAPPEL, **dict(base, **{cle: True})), motif)
            self.assertIn(motif, SF.MOTIFS)
        self.assertEqual(SF.decision(self.RAPPEL), "sans_mobile")
        self.assertIn("paiement", SF.MOTIFS)

    def test_un_bon_encore_valable_fait_attendre_pas_renoncer(self):
        """Le bon de remise en service du 3e SMS vaut 30 jours : le code part quand il a expiré, pas avec lui."""
        self.assertEqual(SF.decision(self.RAPPEL, numero="98511119", bon_en_cours=True), "bon_en_cours")
        self.assertIsNone(SF.decision(self.RAPPEL, numero="98511119", bon_en_cours=False))

    def test_les_appels_continuent(self):
        """Sa décision : « n'arrête pas de les appeler ». Le code ne touche ni statut de relance ni liste d'appel."""
        import inspect

        source = inspect.getsource(SF)
        for interdit in ("set_value(\"Customer\"", "Liste Appelle Entretien", "relance_reportee"):
            self.assertNotIn(interdit, source, interdit)


class TestReglages(unittest.TestCase):
    def test_defauts(self):
        for champ, valeur in (("suite_actif", 1), ("suite_delai_jours", 30), ("suite_age_max_jours", 60),
                              ("suite_max_par_jour", 20), ("suite_redite_mois", 12), ("reveil_remise", 1)):
            self.assertEqual(B.DEFAUTS[champ], valeur, champ)

    def test_les_champs_sont_dans_le_reglage(self):
        import json
        import os

        chemin = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "customize_erpnext", "doctype",
                              "config_bons_reduction", "config_bons_reduction.json")
        with open(chemin, encoding="utf-8") as f:
            doc = json.load(f)
        champs = {c["fieldname"]: c for c in doc["fields"]}
        for champ in ("suite_actif", "suite_delai_jours", "suite_age_max_jours", "suite_max_par_jour", "suite_redite_mois",
                      "reveil_remise"):
            self.assertIn(champ, champs)
            self.assertIn(champ, doc["field_order"])
            self.assertEqual(str(champs[champ].get("default")), str(B.DEFAUTS[champ]), champ)

    def test_origines_du_bilan(self):
        from customization_app import bons_bilan as BB

        self.assertEqual(BB.ORIGINE_SUITE, SF.ORIGINE)
        self.assertEqual(BB.ORIGINE_REVEIL, SR.ORIGINE_REMISE)
        self.assertIn(SF.ORIGINE, BB.ORIGINES)

    def test_le_passage_du_matin_le_lance(self):
        import inspect

        from customization_app import relance_bon as RB

        self.assertIn("suite_filtres.passage_du_matin", inspect.getsource(RB.run_cron))


class TestPassageDuMatin(unittest.TestCase):
    def _cfg(self, **k):
        return dict(B.DEFAUTS, **k)

    def test_eteint(self):
        with patch.object(B, "reglages", return_value=self._cfg(suite_actif=0)), \
                patch.object(SF, "envoyer", side_effect=AssertionError("rien ne part")):
            self.assertEqual(SF.passage_du_matin(), {"actif": False})

    def test_attend_le_jour_de_l_offre_du_site(self):
        from customization_app import offre_site as OS

        with patch.object(B, "reglages", return_value=self._cfg()), \
                patch.object(OS, "pas_commencee", return_value="L’offre du site commence le 02/01/2027."), \
                patch.object(SF, "envoyer", side_effect=AssertionError("rien ne part")):
            r = SF.passage_du_matin()
        self.assertTrue(r["actif"])
        self.assertIn("02/01/2027", r["attente"])

    def test_commence(self):
        from customization_app import offre_site as OS

        with patch.object(B, "reglages", return_value=self._cfg()), patch.object(OS, "pas_commencee", return_value=None), \
                patch.object(SF, "envoyer", return_value={"codes": 3}) as envoi:
            self.assertEqual(SF.passage_du_matin(), {"codes": 3})
        envoi.assert_called_once_with()


class TestReveilAvecRemise(unittest.TestCase):
    """Le réveil porte la remise en service seulement pour qui pourrait recevoir un technicien avec un bon."""

    def _motif(self, **k):
        faits = dict(actif=True, commence=True, badge=BC.COUTEUX, en_secteur=True, hors_zone=False, sous_plafond=True,
                     sans_entretien=True, deja_remis=False, bon_en_cours=False, exclu=False, paiement_ok=True)
        faits.update(k)
        return SR.motif_sans_remise(**faits)

    def test_il_y_a_droit(self):
        self.assertIsNone(self._motif())
        self.assertIsNone(self._motif(badge=""))
        self.assertIsNone(self._motif(badge=BC.NOUVEAU))

    def test_chaque_motif(self):
        for faits, motif in (({"actif": False}, "eteint"), ({"commence": False}, "pas_commence"),
                             ({"badge": BC.HORS}, "hors_service"), ({"badge": BC.FAIT_SEUL}, "fait_lui_meme"),
                             ({"en_secteur": False}, "hors_secteur"), ({"hors_zone": True}, "hors_zone"),
                             ({"sous_plafond": False}, "main_oeuvre_chere"), ({"sans_entretien": False}, "entretien_recent"),
                             ({"deja_remis": True}, "deja_remis"), ({"bon_en_cours": True}, "bon_en_cours"),
                             ({"exclu": True}, "exclu"), ({"paiement_ok": False}, "paiement")):
            self.assertEqual(self._motif(**faits), motif)
            self.assertIn(motif, SR.SANS_REMISE)

    def test_la_case_decochee_passe_avant_tout(self):
        self.assertEqual(self._motif(actif=False, commence=False, badge=BC.HORS), "eteint")

    def test_les_compteurs_de_l_entonnoir(self):
        resume = {"candidats": 3, "envoyes": 2, "sans_numero": 1, "echecs": 0, "simules": True, "remises": 0}
        self.assertNotIn("remises", SR.compteurs_entonnoir(resume, 180))          # rien de changé tant qu'aucune ne part
        self.assertEqual(SR.compteurs_entonnoir(dict(resume, remises=2), 180)["remises"], 2)


if __name__ == "__main__":
    unittest.main()


class TestDateDeDepart(unittest.TestCase):
    """07/12/2026 : « comment je peux paramétrer les dates de mise en service ? » — la date générale se change depuis
    la page « Bilan des bons », comme celle de l'offre du site ; direction seule."""

    def test_la_direction_change_la_date_generale(self):
        import frappe

        with patch.object(frappe, "only_for") as garde, patch.object(frappe.db, "set_single_value") as ecrit, \
                patch.object(frappe, "clear_cache"), patch.object(B, "nowdate", return_value="2026-12-07"):
            r = B.changer_la_date("2027-02-01")
        garde.assert_called_once_with("System Manager")
        ecrit.assert_called_once_with(B.CONFIG, "date_debut", datetime.date(2027, 2, 1))
        self.assertEqual(r["debut"], "2027-02-01")
        self.assertIn("01/02/2027", r["attente"])

    def test_une_date_passee_met_en_marche(self):
        import frappe

        with patch.object(frappe, "only_for"), patch.object(frappe.db, "set_single_value"), patch.object(frappe, "clear_cache"), \
                patch.object(B, "nowdate", return_value="2026-12-07"):
            self.assertIsNone(B.changer_la_date("2026-12-07")["attente"])

    def test_elle_ne_touche_ni_l_offre_du_site_ni_l_avis(self):
        from customization_app import avis_entretien as AV
        from customization_app import offre_site as OS

        cfg = {"date_debut": "2026-12-07", "offre_site_date_debut": "2027-01-02", "avis_date_debut": "2027-01-02"}
        self.assertIsNone(B.pas_commence(cfg, "2026-12-07"))
        self.assertTrue(OS.pas_commencee(cfg, "2026-12-07"))
        self.assertTrue(AV.pas_commence(cfg, "2026-12-07"))
