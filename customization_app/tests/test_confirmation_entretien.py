"""Confirmation des rendez-vous à domicile, dates civiles, appels et passage de 20 h."""
import datetime as dt
import json
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import frappe

from customization_app import confirmation_entretien as E
from customization_app import collecte_position as G, rappel_rdv as R
from customization_app import portail_rdv_planning as planning
from customization_app.patches import confirmation_appels_active

VENDREDI = dt.date(2026, 12, 11)
LUNDI = dt.date(2026, 12, 14)
FENETRES = {"matin": ("10:00:00", "13:00:00"), "apres_midi": ("14:00:00", "18:00:00")}


def tache(**kw):
    t = frappe._dict(name="T1", custom_client="C1", custom_type_dintervention="Entretien",
                     starts_on="2026-12-14 11:30:00", creation="2026-12-10 23:59:59", status="Open",
                     modified="2026-12-10 23:59:59", nom_client="Client", select_address="A")
    t.update(kw)
    return t


class TestRegles(unittest.TestCase):
    def test_interrupteur_reellement_eteint(self):
        cfg = E.reglages({})
        self.assertFalse(cfg.actif)
        self.assertEqual((cfg.premier, cfg.second, cfg.appels), (3, 1, 1))
        self.assertEqual(E.liste_appels(cfg, VENDREDI), [])
        dossier = Path(E.__file__).parent / "customize_erpnext" / "doctype"
        for dt in ("tache_de_travail", "demande_position_client", "config_portail_rdv"):
            d = json.loads((dossier / dt / (dt + ".json")).read_text())
            self.assertCountEqual(d["field_order"], [f["fieldname"] for f in d["fields"]])
        champs = {f["fieldname"]: f for f in d["fields"]}
        self.assertEqual(champs["confirmation_entretien_active"]["default"], "0")
        case, jours = "confirmation_appels_active", "confirmation_appels_jours"
        self.assertEqual(d["field_order"].index(case) + 1, d["field_order"].index(jours))
        self.assertEqual((champs[case]["fieldtype"], champs[case]["default"]), ("Check", "1"))
        self.assertEqual(champs[jours]["depends_on"], case)
        for cle, valeur in (("premier", "3"), ("second", "1"), ("appels", "1")):
            self.assertEqual(champs["confirmation_" + cle + "_jours"]["default"], valeur)

    def test_patch_initialise_le_single_et_respecte_le_choix_enregistre(self):
        with patch.object(frappe, "db", MagicMock()) as db:
            db.get_singles_dict.return_value = {"confirmation_entretien_active": "0"}
            confirmation_appels_active.execute()
            db.set_single_value.assert_called_once_with(G.CONFIG, "confirmation_appels_active", 1,
                                                        update_modified=False)
            db.set_single_value.reset_mock()
            for case in ("0", 0, "1", 1):
                db.get_singles_dict.return_value["confirmation_appels_active"] = case
                confirmation_appels_active.execute()
                self.assertEqual(E.reglages().appels_actifs, bool(int(case)))
            db.set_single_value.assert_not_called()

    def test_delai_masque_sans_effet_sur_la_validation_des_sms(self):
        config = dict(confirmation_entretien_active=1, confirmation_appels_active=0, confirmation_appels_jours=8)
        with patch.object(frappe.local, "flags", frappe._dict(mute_messages=True), create=True):
            self.assertTrue(E.reglages(config).actif)
            with self.assertRaises(frappe.ValidationError):
                E.reglages(dict(config, confirmation_appels_active=1))
            with self.assertRaises(frappe.ValidationError):
                E.reglages(dict(config, confirmation_second_jours=3))

    def test_liste_decochee_refuse_un_verdict_meme_depuis_un_onglet_ouvert(self):
        cfg = E.reglages({"confirmation_entretien_active": "1", "confirmation_appels_active": "0"})
        self.assertTrue(cfg.actif)
        with (
            patch.object(E, "reglages", return_value=cfg),
            patch.object(frappe.local, "flags", frappe._dict(in_test=False, mute_messages=True), create=True),
            patch.object(frappe, "only_for"),
            patch.object(frappe, "get_list") as liste,
            patch.object(frappe, "get_doc") as lire,
            patch.object(frappe, "get_all", return_value=[tache(confirmation_entretien="Ne répond pas")]),
        ):
            self.assertEqual(E.liste_appels(cfg, VENDREDI), [])
            with self.assertRaisesRegex(frappe.ValidationError, "Résultat d’appel indisponible"):
                E.noter_appel("T1", tache().modified, "Confirmé")
            liste.assert_not_called()
            lire.assert_not_called()
            self.assertEqual(E.etats(["T1"]), {"T1": "Ne répond pas"})

    def test_jours_entiers_et_types(self):
        for nature in ("Entretien", "Réparation", "Installation"):
            with self.subTest(nature=nature):
                t = tache(custom_type_dintervention=nature)
                self.assertTrue(E.eligible(t))
                t.creation = "2026-12-11 19:59:59"
                self.assertTrue(E.eligible(t))
                self.assertTrue(E.a_appeler(t, dt.date(2026, 12, 12), 1))
                t.creation = "2026-12-12 00:00:00"
                self.assertFalse(E.eligible(t))
                self.assertFalse(E.a_appeler(t, dt.date(2026, 12, 12), 1))
                t.update(creation="2026-12-10", dans_local="Oui")
                self.assertFalse(E.eligible(t))
        for autre in ("Visite", "Livraison", "Autre", "Formation", None):
            self.assertFalse(E.eligible(tache(custom_type_dintervention=autre)))
        for champs in (dict(creation=None), dict(starts_on=None),
                       dict(status="Cancelled"), dict(status="Completed"), dict(dans_local="Oui"),
                       dict(custom_client="")):
            self.assertFalse(E.eligible(tache(**champs)), champs)

    def test_samedi_pour_lundi_et_dimanche(self):
        self.assertEqual(E.jour_appel(LUNDI, 1), dt.date(2026, 12, 12))
        self.assertEqual(E.jour_appel("2026-12-13", 1), dt.date(2026, 12, 12))
        self.assertEqual(E.jour_appel("2026-12-15", 1), LUNDI)
        self.assertEqual(E.jour_appel("2026-12-15", 2), dt.date(2026, 12, 12))
        self.assertEqual(E.jour_appel("2027-01-01", 1), dt.date(2026, 12, 31))
        self.assertFalse(E.a_appeler(tache(), dt.date(2026, 12, 13), 1))
        self.assertTrue(E.a_appeler(tache(), dt.date(2026, 12, 12), 1))
        self.assertFalse(E.a_appeler(tache(confirmation_entretien="Confirmé"), dt.date(2026, 12, 12), 1))

    def test_file_avec_demande_prioritaire_et_client_sans_mobile(self):
        lignes = [tache(custom_type_dintervention="Installation"), tache(name="T2", confirmation_entretien="Confirmé"),
                  tache(name="T3", custom_type_dintervention="Réparation",
                        deplacement_demande_le="2026-12-11", confirmation_entretien="Ne répond pas")]
        with patch.object(frappe, "get_list", return_value=lignes), patch.object(frappe, "get_all", return_value=[]):
            appels = E.liste_appels(E.reglages({"confirmation_entretien_active": 1}), dt.date(2026, 12, 12))
        self.assertEqual([l["tache"] for l in appels], ["T3", "T1"])
        self.assertEqual([l["type"] for l in appels], ["Réparation", "Installation"])
        self.assertTrue(appels[0]["demande"])
        self.assertEqual(appels[1]["telephone"], "")

    def test_deplacement_et_copie(self):
        def enregistrer(avant, **valeurs):
            doc = tache(confirmation_entretien="Confirmé", **valeurs)
            doc.set = doc.__setitem__
            doc.get_doc_before_save = lambda: avant
            E.avant_enregistrement(doc)
            return doc

        ancien = tache(confirmation_entretien="Confirmé", confirmation_le="2026-12-12", cycle_entretien="a")
        self.assertIsNone(enregistrer(None).confirmation_entretien)
        for modification in (dict(starts_on="2026-12-15 11:30:00"), dict(custom_client="C2"),
                             dict(custom_type_dintervention="Réparation"),
                             dict(select_address="B"), dict(status="Cancelled")):
            doc = enregistrer(ancien, **modification)
            self.assertFalse(doc.confirmation_entretien or doc.confirmation_le)
            self.assertNotEqual(doc.cycle_entretien, "a")
        ancien.demi_journee_promise = "Matin"
        doc = enregistrer(ancien, starts_on="2026-12-14 10:00:00", demi_journee_promise="Matin")
        self.assertEqual(doc.confirmation_entretien, "Confirmé")
        self.assertEqual(doc.cycle_entretien, "a")

    def test_verdict_telephone_sans_deplacement_automatique(self):
        with patch.object(frappe, "db", MagicMock()) as db, patch.object(frappe, "get_doc") as creer, \
                patch.object(frappe, "session", frappe._dict(user="Agent")), \
                patch.object(E, "now_datetime", return_value=dt.datetime(2026, 12, 12, 9)):
            for verdict in E.VERDICTS:
                E._noter(tache(), verdict, client=False)
                valeurs = db.set_value.call_args.args[2]
                self.assertEqual(valeurs["confirmation_entretien"], verdict)
                self.assertEqual(valeurs["confirmation_par"], "Agent")
                self.assertEqual(valeurs["confirmation_moyen"], "Téléphone")
                self.assertTrue({"status", "starts_on", "ends_on"}.isdisjoint(valeurs))
                self.assertEqual(db.set_value.call_args.args[0], G.TACHE)
                trace = creer.call_args.args[0]
                self.assertEqual((trace["doctype"], trace["comment_type"], trace["reference_doctype"]),
                                 ("Comment", "Info", "Customer"))
                self.assertIn("Appel", trace["content"])
                self.assertIn(verdict, trace["content"])

    def test_reponse_client_idempotente(self):
        with patch.object(E, "_noter") as noter:
            t = tache(confirmation_entretien="Confirmé")
            self.assertTrue(E.repondre(t, "confirmer")["confirme"])
            self.assertIn("erreur", E.repondre(t, "annuler"))
            noter.assert_not_called()
            self.assertFalse(E.repondre(tache(), "deplacer")["confirme"])
            self.assertEqual(noter.call_args.args[1], "À déplacer")

    def test_code_remplace_pendant_la_lecture(self):
        # Le premier SELECT a trouvé un lien. La relance en a réservé un autre entre-temps.
        ref = frappe._dict(name="D1", tache="T1")
        demande = frappe._dict(tache="T1", empreinte="remplacée", etat_sms="Simulation")
        ordre = []

        def lire(dt, nom, for_update):
            self.assertTrue(for_update)
            ordre.append(dt)
            return tache() if dt == G.TACHE else demande

        with patch.object(frappe, "db", MagicMock()) as db, patch.object(frappe, "get_doc", side_effect=lire), \
                patch.object(G, "_mobile", side_effect=lambda *a: ordre.append("Customer") or "20000000"), \
                patch.object(G, "_dev", return_value=True):
            db.get_value.return_value = ref
            self.assertIsNone(G._invitation("x" * 22, verrou=True))
            self.assertEqual(ordre, [G.TACHE, "Customer", G.DEMANDE])

    @patch.object(planning, "fenetres", return_value=FENETRES)
    def test_plage_du_portail_ou_vers(self, _):
        self.assertEqual(E.annonce(tache()), "matin 10h-13h")
        self.assertEqual(E.annonce(tache(demi_journee_promise="Après-midi")), "après-midi 14h-18h")
        self.assertEqual(E.annonce(tache(custom_tournee_fixe=1)), "vers 11:30")

    def test_deux_segments_meme_avec_un_modele_unicode_long(self):
        url = "https://exemple.invalid/position#" + "x" * 22
        with patch.object(R, "_technicien", return_value=("Nom", "20000000")), \
                patch.object(R, "message_rendez_vous", return_value="漢" * 320):
            texte = E.message(tache(), True, url)
        self.assertIn("vers 11:30", texte)
        self.assertIn("20000000", texte)
        self.assertTrue(texte.endswith(url))
        self.assertFalse(E.modeles_sms.analyser(texte)["unicode"])
        self.assertLessEqual(E.modeles_sms.analyser(texte)["segments"], 2)

    def test_rappel_veille_document_frappe_sans_acces_par_crochets(self):
        from types import SimpleNamespace

        t = SimpleNamespace(**tache(custom_choix_du_staff="EMP"))
        t.get = vars(t).get
        with patch.object(frappe, "db", MagicMock()) as db, patch.object(frappe, "get_doc") as creer, \
                patch.object(E.modeles_sms, "textes", return_value=E.modeles_sms.DEFAUTS):
            db.get_value.return_value = dict(employee_name="Intervenant", cell_number="20000000")
            texte = E.message(t, True, "https://exemple.invalid/position#" + "x" * 22)
            self.assertIn("vers 11:30", texte)
            self.assertIn("Intervenant", texte)
            R._tracer(t, "2026-12-13", "Trace", [], True)
            self.assertEqual(creer.call_args.args[0]["reference_name"], t.name)

    def test_code_stable_sans_position_et_caduc_si_visite_ou_mobile_change(self):
        with patch.object(frappe, "conf", {"encryption_key": "test"}):
            code = E.code_pour(tache(), "20000000")
            self.assertEqual(len(code), 22)
            self.assertEqual(code, E.code_pour(tache(google_map="actualisé"), "20000000"))
            for champs in (dict(starts_on="2026-12-15 11:30:00"), dict(select_address="B"),
                           dict(custom_type_dintervention="Installation"), dict(custom_type_dintervention="Réparation"),
                           dict(custom_client="C2"), dict(cycle_entretien="autre")):
                self.assertNotEqual(code, E.code_pour(tache(**champs), "20000000"))
            self.assertNotEqual(code, E.code_pour(tache(), "20000001"))


class TestSoiree(unittest.TestCase):
    def setUp(self):
        from customization_app.customize_erpnext.doctype.compagne_sms import compagne_sms

        self.cfg = E.reglages({"confirmation_entretien_active": 1})
        self.db = self.enterContext(patch.object(frappe, "db", MagicMock()))
        self.db.get_value.return_value = None
        self.enterContext(patch.object(frappe, "conf", {"encryption_key": "test"}))
        self.enterContext(patch.object(frappe.utils, "get_url", return_value="https://erp.example.invalid"))
        self.enterContext(patch.object(frappe, "log_error"))
        self.t = tache()
        self.docs = []
        self.enterContext(patch.object(frappe, "get_doc", side_effect=self.doc))
        self.enterContext(patch.object(R, "nowdate", return_value=str(VENDREDI)))
        self.enterContext(patch.object(R, "simulation", return_value=False))
        self.enterContext(patch.object(R, "_deja_envoye", return_value=False))
        self.enterContext(patch.object(R, "_technicien", return_value=("", "")))
        self.enterContext(patch.object(R, "message_rendez_vous", return_value="Rappel demain vers 11:30."))
        self.trace = self.enterContext(patch.object(R, "_tracer"))
        self.envoi = self.enterContext(patch.object(compagne_sms, "envoyer_sms_verifie"))
        self.enterContext(patch.object(planning, "fenetres", return_value=FENETRES))
        # La traduction du créneau ne doit pas interroger Redis avec la fausse configuration du test.
        self.enterContext(patch("customization_app.portail_rdv._", side_effect=lambda texte: texte))
        self.enterContext(patch.object(G, "_dev", return_value=True))
        self.enterContext(patch.object(G, "_mobile", return_value="20000000"))
        self.enterContext(patch.object(G, "_visites", return_value=[]))
        self.demain = self.enterContext(patch.object(R, "rendez_vous_de_demain", return_value=[]))
        self.enterContext(patch.object(R, "remises_aramex_du_jour", return_value=[]))
        self.plus_tard = self.enterContext(patch.object(R, "_taches", return_value=[self.t]))

    def doc(self, cle, *args, **kw):
        if isinstance(cle, dict):
            self.docs.append(cle)
            return frappe._dict(name="D1", insert=MagicMock())
        return self.t

    def test_apercu_sans_ecriture_ni_code(self):
        r = R.executer(False, self.cfg)
        self.assertEqual(len(r["envoyes"]), 1, r)
        self.assertNotIn("/position#", str(r))
        self.assertIn("matin 10h-13h", r["envoyes"][0]["message"])
        self.assertEqual(self.docs, [])
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()
        self.envoi.assert_not_called()

    def test_apercu_suit_la_case_avant_enregistrement_et_conserve_les_sms(self):
        self.db.get_singles_dict.side_effect = lambda dt: {"confirmation_appels_active": "0"}
        with (
            patch.object(frappe.local, "flags", frappe._dict(in_test=False), create=True),
            patch.object(frappe, "only_for"),
            patch.object(E, "now_datetime", return_value=dt.datetime(2026, 12, 11, 9)),
            patch.object(frappe, "get_list", return_value=[self.t]) as liste,
            patch.object(frappe, "get_all", return_value=[]),
        ):
            sans = E.apercu(appels=3)
            avec = E.apercu(appels=3, appels_actifs="1")
            self.assertEqual(E.apercu(appels=3, appels_actifs=0), sans)
            liste.assert_called_once()
        self.assertEqual((sans["appels_actifs"], sans["appels"]), (False, []))
        self.assertEqual((avec["appels_actifs"], avec["appels"]), (True, ["T1"]))
        self.assertEqual(len(sans["sms"]), 1)
        self.assertEqual(avec["sms"], sans["sms"])
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()
        self.envoi.assert_not_called()

    def test_premier_sms_relance_et_veille_identiques_sans_appels(self):
        self.db.get_value.side_effect = lambda dt, *a, **k: "20000000" if dt == "Customer" else None
        self.plus_tard.side_effect = lambda filtres: (
            [self.t] if filtres["starts_on"][1][0][:10] == self.t.starts_on[:10] else [])
        for delai, relance in ((3, 2), (2, 2), (1, 2), (1, 1)):
            with self.subTest(delai=delai, relance=relance):
                visite = VENDREDI + dt.timedelta(days=delai)
                self.t.update(starts_on=f"{visite} 11:30:00", creation="2026-12-05")
                self.demain.return_value = [self.t] if delai == 1 else []
                config = dict(confirmation_entretien_active=1, confirmation_second_jours=relance)
                avec, sans = [R.executer(envoyer=False, confirmation=E.reglages(
                    dict(config, confirmation_appels_active=case))) for case in (1, 0)]
                self.assertEqual(avec, sans)
                sms, = sans["envoyes"]
                self.assertEqual("[lien personnel]" in sms["message"], delai > 1 or relance == 1)
        self.envoi.assert_not_called()

    def test_j_moins_trois_inclus_nom_du_service_et_rappel_court(self):
        for nature in ("Entretien", "Réparation", "Installation"):
            with self.subTest(nature=nature):
                self.t.update(custom_type_dintervention=nature, creation="2026-12-11 19:59:59")
                r = R.executer(False, self.cfg)
                sms, = r["envoyes"]
                self.assertIn("votre " + nature.lower() + " du 14/12", sms["message"])
                self.assertEqual(self.plus_tard.call_args.args[0]["custom_type_dintervention"],
                                 ["in", E.TYPES_CONFIRMATION])
                with patch.object(R, "message_rendez_vous", return_value="漢" * 320):
                    court = E.message(self.t, True, "https://exemple.invalid/position#" + "x" * 22)
                self.assertIn(nature + " demain", court)
                self.assertLessEqual(E.modeles_sms.analyser(court)["segments"], 2)
        self.envoi.assert_not_called()

    def test_type_modifie_avant_la_relecture(self):
        self.plus_tard.return_value = [tache(custom_type_dintervention="Installation")]
        self.t.custom_type_dintervention = "Réparation"
        r = R.executer(False, self.cfg)
        self.assertFalse(r["envoyes"])
        self.assertEqual(r["sautes"][0]["motif"], "Rendez-vous modifié")

    def test_aucun_envoi_dev_meme_avec_derogation(self):
        r = R.executer(True, self.cfg)
        self.assertEqual(len(r["envoyes"]), 1, r)
        self.assertTrue(r["simulation"])
        self.assertEqual(self.docs[0]["etat_position"], "Non demandée")
        self.assertNotIn(E.code_pour(self.t, "20000000"), str(self.docs))
        self.assertEqual(self.db.set_value.call_args.args[2]["etat_sms"], "Simulation")
        self.trace.assert_not_called()
        self.envoi.assert_not_called()

    def test_interrupteur_eteint(self):
        r = R.executer(True, E.reglages({}))
        self.assertFalse(r["envoyes"])
        self.plus_tard.assert_not_called()
        self.envoi.assert_not_called()

    def test_veille_une_seule_fois_et_trace_sans_lien(self):
        self.t.starts_on = "2026-12-12 11:30:00"
        self.t.creation = "2026-12-05"
        self.demain.return_value = [self.t]
        self.plus_tard.return_value = [tache(name="autre")]
        r = R.executer(True, self.cfg)
        self.assertEqual(len(r["envoyes"]), 1, r)
        self.assertTrue(r["envoyes"][0]["confirmation"])
        self.assertIn("vers 11:30", r["envoyes"][0]["message"])
        self.assertEqual(len(r["sautes"]), 1)
        self.trace.assert_called_once()
        self.assertNotIn("/position#", str(self.trace.call_args))
        self.envoi.assert_not_called()

    def test_veille_client_confirme_garde_le_rappel_sans_lien(self):
        self.t.update(starts_on="2026-12-12 11:30:00", creation="2026-12-05", confirmation_entretien="Confirmé")
        self.demain.return_value = [self.t]
        self.plus_tard.return_value = []
        self.db.get_value.return_value = "20000000"
        r = R.executer(True, self.cfg)
        self.assertEqual(r["envoyes"][0]["message"], "Rappel demain vers 11:30.")
        self.assertEqual([d["doctype"] for d in self.docs], ["Comment"])
        self.assertIn("SMS · Rappel du rendez-vous", self.docs[0]["content"])
        self.envoi.assert_not_called()

    def test_relance_avancee_et_pas_de_gps_le_meme_soir(self):
        self.cfg.second = 2
        self.plus_tard.side_effect = [[self.t], []]
        demain = tache(custom_client="C2", starts_on="2026-12-12 11:30:00", creation="2026-12-05")
        self.assertEqual(E.clients_du_soir(self.cfg, VENDREDI, [demain]), {"C1", "C2"})
        dates = [a.args[0]["starts_on"][1][0][:10] for a in self.plus_tard.call_args_list]
        self.assertEqual(dates, ["2026-12-13", "2026-12-14"])

    def test_aucun_renvoi_apres_timeout(self):
        self.db.get_value.return_value = frappe._dict(tache=self.t.name, soir_rdv=VENDREDI)
        r = R.executer(True, self.cfg)
        self.assertIn("déjà préparée", r["sautes"][0]["motif"])
        self.assertFalse(r["envoyes"])
        self.envoi.assert_not_called()

    def test_relance_avancee_garde_le_rappel_de_veille_sans_lien(self):
        self.cfg.second = 2
        self.t.update(starts_on="2026-12-12 11:30:00", creation="2026-12-05")
        self.demain.return_value = [self.t]
        self.plus_tard.return_value = []
        self.db.get_value.return_value = "20000000"
        r = R.executer(True, self.cfg)
        self.assertEqual([e["message"] for e in r["envoyes"]], ["Rappel demain vers 11:30."])
        self.assertEqual([d["doctype"] for d in self.docs], ["Comment"])
        self.envoi.assert_not_called()

    def test_erreur_isolee(self):
        self.plus_tard.return_value = [tache(name="T2", custom_client="C2"), self.t]
        with patch.object(R, "_deja_envoye", side_effect=[RuntimeError("Information privée"), False]):
            r = R.executer(True, self.cfg)
        self.assertEqual([l["tache"] for l in r["envoyes"]], ["T1"])
        self.assertEqual([l["tache"] for l in r["echecs"]], ["T2"])
        self.assertNotIn("privée", str(r))
        self.envoi.assert_not_called()
