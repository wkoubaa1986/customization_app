"""Contrôles de sélection et de saisie, sans site ni passerelle."""
import datetime
import unittest
from unittest.mock import MagicMock, patch

import frappe

from customization_app import collecte_position as C, modeles_sms


def ligne(c="A", a="Lieu", n="20000000"):
    return dict(client=c, adresse=a, numero=n, cle=c)


class TestCollecte(unittest.TestCase):
    def test_mobile_unique_et_une_seule_demande_par_client(self):
        lignes = C._filtrer([ligne(), ligne(), ligne("B", n=None)], set(), set())
        self.assertEqual([x["motif"] for x in lignes], ["", "Déjà demandé", "Mobile absent ou multiple"])

    def test_lieux_differents_ou_mobile_partage(self):
        visites = [frappe._dict(custom_client=c, select_address=a) for c, a in
                   [("A", "Rue 1"), ("A", "Rue 2"), ("B", "Rue 3"), ("C", "Rue 4")]]
        contacts = [frappe._dict(name=c, custom_liste_telephone=n) for c, n in
                    [("A", "20000000"), ("B", "20000001"), ("C", "20000002,20000001")]]
        with patch.object(C, "_terrain", return_value=True), patch.object(frappe, "get_all", return_value=contacts):
            conflits = C._conflits(visites)
        self.assertEqual(conflits, {"A", "B", "C"})
        self.assertTrue(C._filtrer([ligne()], set(), conflits)[0]["motif"])

    def test_pas_de_second_sms_apres_une_relance_du_cron(self):
        self.assertTrue(C._filtrer([ligne()], {"A"}, set())[0]["motif"])

    def test_un_seul_passage_par_jour_a_19h45(self):
        from customization_app.hooks import scheduler_events

        passages = [horaire for horaire, methodes in scheduler_events["cron"].items()
                    for methode in methodes if methode == "customization_app.collecte_position.cron"]
        self.assertEqual(passages, ["45 19 * * *"])

    def test_parametre_et_format_du_sms(self):
        self.assertEqual([C._delai(x) for x in (None, 0, "2", 7, 8)], [2, 2, 2, 7, 2])
        url = "https://aquaworldservicing.opssync.pro/position#" + "x" * 22
        sms = C._sms(datetime.date(2026, 12, 14), url)
        self.assertIn("14/12", sms)
        self.assertNotIn("/rdv", sms)
        self.assertEqual(modeles_sms.analyser(sms)["segments"], 1)

    def test_gps_exige_une_precision_declaree_et_bornee(self):
        for prec in (None, "", 0, -1, 150.01, float("nan"), float("inf"), 2500):
            self.assertIsNone(C._point(36.82, 10.2, "gps", prec))
        self.assertEqual(C._point(36.82, 10.2, "gps", 150), (36.82, 10.2))

    def test_zone_et_positions_grossieres(self):
        for q in ((36.810811, 10.19), (0, 0), (50, 10), (36.8, None), (float("inf"), 10)):
            self.assertIsNone(C._point(*q, "carte", None))
        self.assertIsNone(C._point(36.82, 10.19, "inconnu", 20))
        self.assertEqual(C._point(36.82123, 10.19234, "lien", None), (36.82123, 10.19234))

    def test_visites_seulement(self):
        t = frappe._dict(status="Open", custom_client="C", select_address="A", starts_on="2027-01-03 10:00:00",
                         custom_type_dintervention="Entretien")
        with patch.object(C, "now_datetime", return_value=datetime.datetime(2027, 1, 1)):
            self.assertTrue(C._terrain(t))
            for change in (dict(status="Cancelled"), dict(status="Completed"), dict(dans_local="Oui"),
                           dict(custom_type_dintervention="Congé"), dict(custom_type_dintervention="Jour de récupération"),
                           dict(custom_client=""), dict(starts_on=None), dict(starts_on="2026-01-01 09:00:00")):
                self.assertFalse(C._terrain(frappe._dict({**t, **change})))
            t.custom_type_dintervention = "Livraison"
            with patch.object(C.rappels, "_est_aramex", return_value=True):
                self.assertFalse(C._terrain(t))

    def test_tous_les_employes_et_tous_les_types_de_visites_meme_sans_adresse(self):
        with patch.object(C, "now_datetime", return_value=datetime.datetime(2027, 1, 1)):
            for employe in (None, "A", "B"):
                for typ in ("Entretien", "Installation", "Livraison", "Visite", "Réparation", "Autre",
                            "Construction", "Tournée commerciale", "Nouveau type"):
                    t = frappe._dict(status="Open", custom_client="C", starts_on="2027-01-03 10:00:00",
                                     custom_type_dintervention=typ, custom_choix_du_staff=employe)
                    self.assertTrue(C._terrain(t), (typ, employe))

    def test_point_absent_ou_estime_avec_restauration_des_drapeaux(self):
        with patch.object(frappe, "flags", frappe._dict(tournee_sans_reseau=False)):
            with patch.object(C.tournee, "coordonnees_tache", return_value=None):
                self.assertEqual(C._estimation({}, {}), "Sans position")
            for source in ("tâche", "adresse", "Google Maps", "dépôt"):
                with patch.object(C.tournee, "coordonnees_tache", return_value=(1, 2, source)):
                    self.assertIsNone(C._estimation({}, {}))
            for source in ("secteur", "grossière", "Google Maps estimé", "texte estimé"):
                with patch.object(C.tournee, "coordonnees_tache", return_value=(1, 2, source)):
                    self.assertEqual(C._estimation({}, {}), source)
            self.assertFalse(frappe.flags.tournee_sans_reseau)

    def test_aucun_envoi_en_dev_meme_avec_derogation(self):
        with patch.object(frappe, "conf", frappe._dict(developer_mode=1, sms_groupe_reel_en_dev=1)), \
                patch.object(C, "_preparer") as preparer, patch.object(C, "_selection") as selection:
            C.cron()
            C._envoyer(ligne())
            preparer.assert_not_called()
            selection.assert_not_called()

    def test_option_desactivee_par_defaut(self):
        with patch.object(C, "_dev", return_value=False), patch.object(frappe, "db", MagicMock()) as db, \
                patch.object(C, "_selection") as selection:
            db.get_single_value.return_value = None
            C.cron()
            selection.assert_not_called()

    def test_repere_recupere_ou_fiche_modifiee_aucune_passerelle(self):
        from customization_app.customize_erpnext.doctype.compagne_sms import compagne_sms

        c = dict(ligne(), motif="", secteur="Centre", lien="https://maps.app.goo.gl/Essai123")
        with patch.object(compagne_sms, "envoyer_sms_verifie") as envoi, patch.object(C, "_dev", return_value=False), \
                patch.object(frappe, "db", MagicMock()) as db, patch.object(C, "_preparer") as preparer, \
                patch.object(C.tournee, "_centres_secteurs", return_value={"Centre": (36.82, 10.19)}), \
                patch.object(C.liens, "relire_repere", return_value=(36.82345, 10.19456)) as lire, \
                patch.object(C, "_reprendre_repere", side_effect=[True, False]):
            db.get_single_value.return_value = "1"
            C._envoyer(c)
            lire.assert_called_once_with(c["lien"], reseau=True)
            db.commit.assert_called_once()
            C._envoyer(c)
            db.rollback.assert_called_once()
            preparer.assert_not_called()
            envoi.assert_not_called()

    def test_pas_de_relecture_si_deux_liens_differents_ou_secteur_inconnu(self):
        t = frappe._dict(google_map="https://maps.app.goo.gl/Autre")
        a = frappe._dict(custom_lien_google_map="https://maps.app.goo.gl/Essai")
        self.assertIsNone(C._lien_a_relire(t, a))
        with patch.object(C.liens, "relire_repere") as lire:
            self.assertIsNone(C._relire(dict(lien=t.google_map, secteur="Hors Secteur"), {}, reseau=True))
            lire.assert_not_called()

    def test_passerelle_simulee_lien_personnel_et_pas_de_nouvel_essai(self):
        from customization_app.customize_erpnext.doctype.compagne_sms import compagne_sms

        c = dict(ligne(), motif="", jour=datetime.date(2026, 12, 14))
        with patch.object(compagne_sms, "envoyer_sms_verifie") as envoi, \
                patch.object(C, "_dev", return_value=False), patch.object(frappe, "db", MagicMock()) as db, \
                patch.object(frappe, "local", frappe._dict(site="erp.example.invalid")), \
                patch.object(frappe.utils, "get_url", return_value="https://erp.example.invalid"), \
                patch.object(C, "now_datetime", return_value=datetime.datetime(2026, 12, 12, 19, 45)), \
                patch.object(C, "_preparer", side_effect=[("D1", "a" * 22), ("D2", "b" * 22)]):
            db.get_single_value.return_value = "1"
            db.get_value.return_value = None
            C._envoyer(c)
            self.assertEqual(db.set_value.call_args.args[2]["etat_sms"], "Envoyé")
            envoi.side_effect = TimeoutError()
            # Un lien court sans repère exploitable conserve la demande de position.
            with patch.object(C.tournee, "_centres_secteurs", return_value={"Centre": (36.82, 10.19)}), \
                    patch.object(C.liens, "relire_repere", return_value=None) as lire:
                C._envoyer(dict(c, client="B", numero="20000001", secteur="Centre", lien="https://maps.app.goo.gl/Essai123"))
                lire.assert_called_once()
            db.set_value.assert_called_with(C.DEMANDE, "D2", {"etat_sms": "À contrôler"})
            self.assertEqual(envoi.call_count, 2)
            for appel, numero, lettre in zip(envoi.call_args_list, ("20000000", "20000001"), ("a", "b")):
                self.assertEqual(appel.args[0], numero)
                self.assertTrue(appel.args[1].endswith("https://erp.example.invalid/position#" + lettre * 22))
                self.assertEqual(appel.kwargs["tentatives"], 1)

    def test_pas_de_lecture_si_code_mal_forme(self):
        with patch.object(frappe, "db", MagicMock()) as db:
            for code in (None, "", "test", {}, ["x"], "?" * 22):
                self.assertIsNone(C._ouvrir(code))
            db.get_value.assert_not_called()
