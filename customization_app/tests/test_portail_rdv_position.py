"""Portail /rdv : position Google Maps exacte de l'adresse choisie (12/12/2026).

Une adresse sans position exacte affiche un message NON BLOQUANT ; le client colle son lien Google Maps ou envoie son
GPS sur place, on l'enregistre comme la page /position (collecte_position). Une adresse déjà exacte n'affiche rien.
À lancer dans le contexte du site (unittest simple), jamais par `bench run-tests` sur le site de dev : tout ce qui est
écrit en base est annulé (commit neutralisé + rollback)."""
import unittest
from unittest import mock

import frappe

from customization_app import geocodage_adresses as geo
from customization_app import geocodage_liens as liens
from customization_app import portail_rdv as P
from customization_app import tournee_optimisation as tournee

PRECIS = (36.8521234, 10.1912345)          # un vrai point de la Marsa, hors grille réseau
PRECIS6 = (36.852123, 10.191235)           # le même, tel que la base le garde (6 décimales)
LIEN_PRECIS = "https://maps.google.com/?q=36.8521234,10.1912345"
LIEN_GRILLE = "https://maps.google.com/?q=36.86486486486486,10.269593759846"   # position réseau du téléphone
LIEN_COURT = "https://maps.app.goo.gl/AbCdEfGhIjKlMnOp9"
CENTRES = {"Secteur Essai": (36.85, 10.20)}


def adresse(**kw):
    return frappe._dict(dict({"name": "ADR-X", "custom_lien_google_map": None, "custom_geocode_motif": None}, **kw))


class TestPositionExacte(unittest.TestCase):
    """Le jugement « exacte » : celui de la collecte J−2 de Codex (position mémorisée, sinon le point des tournées),
    puis le lien court relu en ligne."""

    def juger(self, a, source=None, **kw):
        with mock.patch.object(P, "_source_tournee", return_value=source) as appel:
            return P._position_exacte(a, centres=CENTRES, **kw), appel

    def test_position_retenue_par_les_tournees(self):
        with mock.patch.object(geo, "position_memorisee", return_value=PRECIS):
            r, appel = self.juger(adresse())
        self.assertIs(r, True)
        appel.assert_not_called()

    def test_validee_par_un_employe(self):
        self.assertIs(self.juger(adresse(custom_geocode_valide_par="x@y.tn"))[0], True)

    def test_meme_definition_que_la_collecte(self):
        # Point des tournées exact → rien ; absent ou approximatif (tournee.position_estimee) → on demande.
        for source in ("adresse", "Google Maps", "tâche"):
            with self.subTest(source=source):
                self.assertIs(self.juger(adresse(), source)[0], True)
        for source in (None, "secteur", tournee.GROSSIERE, "texte estimé", "Google Maps estimé"):
            with self.subTest(source=source):
                self.assertIs(self.juger(adresse(), source)[0], False)

    def test_sans_lien_ou_lien_etranger(self):
        for lien in (None, "", "https://example.com/?q=36.85,10.19", "Rue des Jasmins"):
            with self.subTest(lien=lien):
                self.assertIs(self.juger(adresse(custom_lien_google_map=lien), "secteur")[0], False)

    def test_position_reseau_du_telephone_pas_exacte(self):
        self.assertTrue(tournee.position_grossiere((36.86486486486486, 10.269593759846)))
        self.assertIs(self.juger(adresse(custom_lien_google_map=LIEN_GRILLE), tournee.GROSSIERE)[0], False)

    def test_texte_modifie_apres_le_lien(self):
        a = adresse(custom_lien_google_map=LIEN_COURT, custom_geocode_motif=P.MOTIF_TEXTE_MODIFIE)
        with mock.patch.object(liens, "resoudre_lien", return_value={"point": list(PRECIS)}):
            self.assertIs(self.juger(a, "secteur", reseau=True)[0], False)

    def test_lien_court_relu_en_ligne_au_choix(self):
        a = adresse(custom_lien_google_map=LIEN_COURT)
        with mock.patch.object(liens, "resoudre_lien", return_value=None):
            self.assertIsNone(self.juger(a, "secteur")[0])                  # à l'ouverture : on ne sait pas encore
            self.assertIs(self.juger(a, "secteur", reseau=True)[0], False)  # relu : pas un lieu précis
        with mock.patch.object(liens, "resoudre_lien", return_value={"point": list(PRECIS)}):
            self.assertIs(self.juger(a, "secteur", reseau=True)[0], True)

    def test_erreur_chez_nous_pas_de_message(self):
        with mock.patch.object(geo, "position_memorisee", side_effect=RuntimeError("panne")), \
                mock.patch.object(frappe, "log_error"):
            self.assertIs(P._position_exacte(adresse(), centres=CENTRES), True)


class TestMotifAVerifier(unittest.TestCase):
    """Le refus d'écrire de collecte_position.confirmer, repris tel quel."""

    def test_secteur_sans_centre_ou_hors_secteur(self):
        centres = dict(CENTRES, **{"Hors Secteur": (36.0, 10.0)})
        for secteur in (None, "", "Secteur inconnu", "Hors Secteur"):
            with self.subTest(secteur=secteur):
                self.assertIn("sans centre connu", P._motif_a_verifier(PRECIS, secteur, centres))

    def test_point_loin_du_centre(self):
        self.assertIn("éloigné", P._motif_a_verifier((35.8256, 10.6369), "Secteur Essai", CENTRES))

    def test_point_plausible(self):
        self.assertEqual(P._motif_a_verifier(PRECIS, "Secteur Essai", CENTRES), "")


class TestPointEnvoye(unittest.TestCase):
    def test_lien_qui_n_est_pas_google_refuse(self):
        for lien in ("https://pirate.tn/maps?q=36.85,10.19", "javascript:alert(1)",
                     "https://www.google.com/maps/dir/A/B", "https://maps.app.goo.gl/" + "x" * 2100):
            with self.subTest(lien=lien[:50]), self.assertRaises(frappe.ValidationError):
                P._point_envoye(lien, None, None, None)

    def test_lien_sans_lieu_precis_refuse(self):
        with mock.patch.object(liens, "resoudre_lien", return_value=None), self.assertRaises(frappe.ValidationError):
            P._point_envoye("https://www.google.com/maps/search/rue+des+jasmins", None, None, None)
        with self.assertRaises(frappe.ValidationError):
            P._point_envoye(LIEN_GRILLE, None, None, None)

    def test_lien_a_coordonnees_enregistre_comme_la_collecte(self):
        # Le point en coordonnées → le lien de collecte_position.confirmer, quel que soit le lien collé.
        point, lien, _ = P._point_envoye("  https://maps.google.com/?q=36.85212344,10.19123449&z=17 ", None, None, None)
        self.assertEqual(point, PRECIS)
        self.assertEqual(lien, LIEN_PRECIS)

    def test_lieu_google_garde_le_lien_d_origine(self):
        detail = {"point": list(PRECIS), "choix": {"service": "google", "obtenu_le": "2026-12-12 10:00:00"}}
        with mock.patch.object(liens, "resoudre_lien", return_value=detail):
            point, lien, _ = P._point_envoye("https://maps.app.goo.gl/LieuGoogle12345", None, None, None)
        self.assertEqual((point, lien), (PRECIS, "https://maps.app.goo.gl/LieuGoogle12345"))

    def test_gps_precis(self):
        point, lien, detail = P._point_envoye(None, "36.85212344", "10.19123449", "18.5")
        self.assertEqual(point, PRECIS)
        self.assertEqual(lien, LIEN_PRECIS)
        self.assertEqual(detail, {})

    def test_gps_imprecis_ou_absent_refuse(self):
        for lat, lng, precision in (("36.85", "10.19", "151"), ("36.85", "10.19", None), ("36.85", "10.19", "0"),
                                    ("36.85", "10.19", "abc"), ("48.85", "2.35", "10"), (None, None, "10"),
                                    ("36.86486486486486", "10.2695937", "10")):
            with self.subTest(lat=lat, precision=precision), self.assertRaises(frappe.ValidationError):
                P._point_envoye(None, lat, lng, precision)


class TestEnvoyerPosition(unittest.TestCase):
    """L'écriture, sur une vraie adresse créée dans la transaction (annulée à la fin)."""

    def setUp(self):
        frappe.set_user("Administrator")
        self.a = frappe.get_doc({"doctype": "Address", "address_title": "Essai position RDV",
                                 "address_type": "Shipping", "address_line1": "12 rue des Essais",
                                 "city": "La Marsa", "country": "Tunisia",
                                 "custom_lien_google_map": LIEN_COURT}).insert(ignore_permissions=True)
        frappe.db.set_value("Address", self.a.name, "custom_secteur", "Secteur Essai", update_modified=False)
        frappe.set_user("Guest")
        self.session = {"client": "Client essai", "telephone": "20000000"}
        self.patches = [
            mock.patch.object(frappe.db, "commit"),
            mock.patch.object(P, "_adresse_pour_position",
                              side_effect=lambda j, n: (self.session, frappe.get_doc("Address", n))),
            mock.patch.object(P, "_compteur_depasse", return_value=False),
            mock.patch.object(tournee, "_centres_secteurs", return_value=dict(CENTRES)),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        frappe.set_user("Administrator")
        frappe.db.rollback()

    def envoyer(self, **kw):
        taches_ecrites = {}
        vrai_set_value = frappe.db.set_value

        def set_value(doctype, nom, champ, valeur=None, *a, **k):
            if doctype == P.DOCTYPE_TACHE:
                taches_ecrites[nom] = valeur
                return None
            return vrai_set_value(doctype, nom, champ, valeur, *a, **k)

        taches = [frappe._dict(name="T-vide", google_map=""), frappe._dict(name="T-ancien", google_map=LIEN_COURT),
                  frappe._dict(name="T-main", google_map="https://maps.app.goo.gl/PoseParLeMagasin")]
        vrai_get_all = frappe.get_all

        def get_all(doctype, *a, **k):
            return taches if doctype == P.DOCTYPE_TACHE else vrai_get_all(doctype, *a, **k)

        with mock.patch.object(frappe.db, "set_value", side_effect=set_value), \
                mock.patch.object(frappe, "get_all", side_effect=get_all):
            res = P.envoyer_position_adresse("jeton", self.a.name, **kw)
        return res, taches_ecrites

    def test_gps_sur_place_enregistre_comme_la_page_position(self):
        res, taches = self.envoyer(latitude=PRECIS[0], longitude=PRECIS[1], precision=12)
        self.assertEqual(res, {"ok": True, "position_exacte": True, "lien_maps": LIEN_PRECIS})
        a = frappe.get_doc("Address", self.a.name)
        self.assertEqual((a.custom_lien_google_map, a.custom_geocode_statut, a.custom_geocode_source),
                         (LIEN_PRECIS, "Validée", "position validée"))
        self.assertEqual(geo.position_memorisee(a), PRECIS6)     # les tournées le prennent (6 décimales en base)
        self.assertIs(P._position_exacte(a), True)               # plus de message
        self.assertIsNone(a.custom_geocode_valide_par)           # pas un employé
        # Le lien des interventions à venir suit s'il était vide ou l'ancien ; celui posé à la main reste.
        self.assertEqual(taches, {"T-vide": LIEN_PRECIS, "T-ancien": LIEN_PRECIS})

    def test_lien_google_lieu_conserve_trente_jours(self):
        detail = {"point": list(PRECIS), "choix": {"service": "google", "obtenu_le": "2026-12-12 10:00:00"}}
        lu = lambda url, reseau=True: detail if "LieuGoogle" in (url or "") else None   # l'ancien lien court : illisible
        with mock.patch.object(liens, "resoudre_lien", side_effect=lu):
            res, _ = self.envoyer(lien="https://maps.app.goo.gl/LieuGoogle12345")
        a = frappe.get_doc("Address", self.a.name)
        self.assertEqual(res["lien_maps"], "https://maps.app.goo.gl/LieuGoogle12345")
        self.assertEqual(a.custom_geocode_source, "lien google lieu confirmé")
        self.assertEqual(str(a.custom_geocode_expire_le)[:10], "2027-01-11")
        with mock.patch.object(geo, "now_datetime", return_value=frappe.utils.get_datetime("2026-12-20")):
            self.assertEqual(geo.position_memorisee(a), PRECIS6)

    def test_point_loin_du_secteur_n_ecrase_rien(self):
        res, taches = self.envoyer(latitude=35.8256, longitude=10.6369, precision=10)   # Sousse
        self.assertEqual(res, {"ok": True, "a_verifier": True, "position_exacte": False})
        a = frappe.get_doc("Address", self.a.name)
        self.assertEqual(a.custom_lien_google_map, LIEN_COURT)
        self.assertNotEqual(a.custom_geocode_statut, "Validée")
        self.assertEqual(taches, {})
        commentaire = frappe.get_all("Comment", filters={"reference_doctype": "Address",
                                                          "reference_name": self.a.name, "comment_type": "Comment"},
                                     pluck="content")
        self.assertTrue(commentaire and "35.8256000,10.6369000" in commentaire[0], commentaire)

    def test_secteur_sans_centre_n_ecrase_rien(self):
        frappe.db.set_value("Address", self.a.name, "custom_secteur", "Hors Secteur", update_modified=False)
        res, taches = self.envoyer(latitude=PRECIS[0], longitude=PRECIS[1], precision=12)
        self.assertTrue(res.get("a_verifier"))
        self.assertEqual(taches, {})
        self.assertEqual(frappe.db.get_value("Address", self.a.name, "custom_lien_google_map"), LIEN_COURT)

    def test_adresse_sans_position_demandee_vraie_regle(self):
        # Sans mock de la règle : la vraie fonction des tournées, sur la vraie adresse créée pour l'essai.
        a = frappe.get_doc("Address", self.a.name)
        with mock.patch.object(liens, "resoudre_lien", return_value=None):
            self.assertIs(P._position_exacte(a, reseau=True, centres=dict(CENTRES)), False)
        self.envoyer(latitude=PRECIS[0], longitude=PRECIS[1], precision=12)
        self.assertIs(P._position_exacte(frappe.get_doc("Address", self.a.name), centres=dict(CENTRES)), True)

    def test_adresse_deja_exacte_conservee(self):
        self.envoyer(latitude=PRECIS[0], longitude=PRECIS[1], precision=12)
        res, taches = self.envoyer(latitude=36.8600000, longitude=10.2000000, precision=12)
        self.assertTrue(res.get("deja"))
        self.assertEqual(taches, {})
        self.assertEqual(frappe.db.get_value("Address", self.a.name, "custom_lien_google_map"), LIEN_PRECIS)

    def test_trop_d_envois(self):
        with mock.patch.object(P, "_compteur_depasse", return_value=True), self.assertRaises(frappe.ValidationError):
            self.envoyer(latitude=PRECIS[0], longitude=PRECIS[1], precision=12)


class TestPortee(unittest.TestCase):
    """La séance du lien du site (sans code SMS) n'envoie une position que pour l'adresse de SA commande."""

    def test_autre_adresse_refusee(self):
        jeton = frappe.generate_hash(length=24)
        P._cache().set_value("rdv_session:%s" % jeton, {"client": "C", "commande_seule": "SO-1",
                                                        "adresses_seules": ["ADR-1"]}, expires_in_sec=60)
        try:
            for appel in (lambda: P.etat_position_adresse(jeton, "ADR-2"),
                          lambda: P.envoyer_position_adresse(jeton, "ADR-2", lien=LIEN_PRECIS)):
                with self.assertRaises(frappe.PermissionError):
                    appel()
        finally:
            P._cache().delete_value("rdv_session:%s" % jeton)

    def test_seance_expiree(self):
        with self.assertRaises(frappe.AuthenticationError):
            P.envoyer_position_adresse("jeton-inconnu", "ADR-1", lien=LIEN_PRECIS)


if __name__ == "__main__":
    unittest.main()


class TestLienAvecConfirmation(unittest.TestCase):
    """Rendez-vous pris par le MAGASIN pour une adresse sans position exacte (12/12/2026) : l'employé en est averti, et
    le SMS de confirmation porte le lien personnel /position de la collecte J−2 — même demande, même clé client + jour :
    J−2 n'en renvoie pas un second."""

    URL = "https://aquaworldservicing.opssync.pro/position#" + "A" * 22      # longueur réelle d'un lien de prod

    def test_client_qui_reserve_lui_meme_pas_de_lien(self):
        from customization_app import collecte_position as C
        with mock.patch.object(C, "preparer_avec_confirmation") as preparer:
            self.assertIsNone(P._lien_position_confirmation({"agent": None, "telephone": "22123456"}, "T-1"))
        preparer.assert_not_called()

    def test_magasin_demande_enregistree_avant_le_sms(self):
        from customization_app import collecte_position as C
        with mock.patch.object(C, "preparer_avec_confirmation", return_value=("DPC-1", self.URL)) as preparer, \
                mock.patch.object(P.frappe.db, "commit") as commit:
            lien = P._lien_position_confirmation({"agent": "Salma", "telephone": "+216 22 123 456"}, "T-1")
        self.assertEqual(lien, ("DPC-1", self.URL))
        preparer.assert_called_once_with("T-1", "22123456")
        commit.assert_called_once()

    def test_erreur_jamais_bloquante(self):
        from customization_app import collecte_position as C
        with mock.patch.object(C, "preparer_avec_confirmation", side_effect=RuntimeError("x")), \
                mock.patch.object(P.frappe.db, "rollback"), mock.patch.object(P.frappe, "log_error") as log:
            self.assertIsNone(P._lien_position_confirmation({"agent": "Salma", "telephone": "22123456"}, "T-1"))
        log.assert_called_once()

    def test_sms_avec_lien_deux_segments_au_plus(self):
        from customization_app.modeles_sms import analyser
        from customization_app import portail_rdv_planning as PL
        # Le plus long : Installation, l'après-midi. Plages de Wassim (13h-18h, 12/12) et une demi-heure (13h30-18h).
        # Deux bornes à la demi-heure (« 13h30-18h15 », la prod au 12/12) : 307 caractères = 3 SMS, d'où ce test.
        for apres_midi, attendu in ((("13:00:00", "18:00:00"), "(après-midi 13h-18h) est enregistré"),
                                    (("13:30:00", "18:00:00"), "(après-midi 13h30-18h) est enregistré")):
            with mock.patch.object(PL, "fenetres", return_value={"matin": ("10:00:00", "13:00:00"),
                                                                 "apres_midi": apres_midi}):
                quand = P.demi_journee_annoncee("apres_midi")
            texte = ("Aqua World : votre rendez-vous %s du %s (%s) est enregistré. Nous vous confirmerons l'heure "
                     "exacte la veille." % ("Installation", "15/12/2026", quand)) + P.TEXTE_LIEN_POSITION % self.URL
            a = analyser(texte)
            self.assertIn(attendu, texte)
            self.assertIn("la veille.\nPour que le technicien", texte)          # le lien sur sa propre ligne
            self.assertLessEqual(a["segments"], 2, a)
            self.assertFalse(a.get("unicode"), a)                              # alphabet GSM : pas de SMS facturé triple

    def test_demi_journee_annoncee_avec_ses_heures(self):
        from customization_app import portail_rdv_planning as PL
        with mock.patch.object(PL, "fenetres", return_value={"matin": ("10:00:00", "13:00:00"),
                                                             "apres_midi": ("13:00:00", "18:00:00")}):
            self.assertEqual(P.demi_journee_annoncee("matin"), "matin 10h-13h")
            self.assertEqual(P.demi_journee_annoncee("apres_midi"), "après-midi 13h-18h")
            self.assertEqual(P.demi_journee_annoncee("matin", hors_zone=True), "journée réservée")
        self.assertEqual(P._heure_courte("09:05:00"), "9h05")

    def test_prevenir_dit_si_le_sms_est_parti(self):
        with mock.patch.object(P, "_envoyer_email"):
            with mock.patch.object(P, "_envoyer_sms"):
                self.assertTrue(P._prevenir({"telephone": "22123456", "client": "C"}, "t", "s", "c"))
                self.assertFalse(P._prevenir({"telephone": "", "client": "C"}, "t", "s", "c"))
            with mock.patch.object(P, "_envoyer_sms", side_effect=RuntimeError("passerelle")), \
                    mock.patch.object(P.frappe, "log_error"):
                self.assertFalse(P._prevenir({"telephone": "22123456", "client": "C"}, "t", "s", "c"))

    def test_lien_par_sms_seulement_au_mobile_unique(self):
        from customization_app import collecte_position as C
        with mock.patch.object(C.frappe.db, "get_single_value", return_value=1), \
                mock.patch.object(C, "_mobile", return_value="22123456"):
            self.assertTrue(C.lien_par_sms_possible("C", "22123456"))
            self.assertFalse(C.lien_par_sms_possible("C", "55123456"))   # le SMS partirait vers un autre numéro
            self.assertFalse(C.lien_par_sms_possible("C", None))
        with mock.patch.object(C.frappe.db, "get_single_value", return_value=0), \
                mock.patch.object(C, "_mobile", return_value="22123456"):
            self.assertFalse(C.lien_par_sms_possible("C", "22123456"))    # collecte éteinte
        with mock.patch.object(C.frappe.db, "get_single_value", return_value=1), \
                mock.patch.object(C, "_mobile", return_value=None):
            self.assertFalse(C.lien_par_sms_possible("C", "22123456"))    # plusieurs mobiles au dossier

    def _preparer(self, deja=(), conflits=frozenset(), candidat=True):
        from customization_app import collecte_position as C
        c = dict(tache="T-1", client="C", numero="22123456", jour=frappe.utils.getdate("2026-12-20"), cle="CLE-1")
        with mock.patch.object(C.frappe, "get_doc", return_value=frappe._dict(custom_client="C")), \
                mock.patch.object(C, "lien_par_sms_possible", return_value=True), \
                mock.patch.object(C.tournee, "_centres_secteurs", return_value={}), \
                mock.patch.object(C, "_candidat", return_value=c if candidat else None), \
                mock.patch.object(C.frappe, "get_all", return_value=list(deja)), \
                mock.patch.object(C, "_visites", return_value=[]), \
                mock.patch.object(C, "_conflits", return_value=set(conflits)), \
                mock.patch.object(C, "_dev", return_value=True), \
                mock.patch.object(C.frappe.utils, "get_url", return_value="http://mysite.localhost:8000/"), \
                mock.patch.object(C, "_preparer", return_value=("DPC-1", "c" * 22)) as preparer:
            return C.preparer_avec_confirmation("T-1", "22123456"), preparer

    def test_preparer_rend_le_lien_de_la_collecte(self):
        lien, preparer = self._preparer()
        self.assertEqual(lien, ("DPC-1", "http://mysite.localhost:8000/position#" + "c" * 22))
        preparer.assert_called_once()

    def test_deja_demande_ou_lieu_ambigu_ou_rien_a_demander(self):
        for kw in ({"deja": ["CLE-1"]}, {"conflits": {"C"}}, {"candidat": False}):
            lien, preparer = self._preparer(**kw)
            self.assertIsNone(lien, kw)
            preparer.assert_not_called()

    def test_j_moins_2_ne_renvoie_pas(self):
        """La demande prise à la réservation porte la clé client + jour : la sélection de J−2 la voit déjà demandée."""
        from customization_app import collecte_position as C
        c = dict(cle="CLE-1", numero="22123456", client="C")
        C._filtrer([c], {"CLE-1"}, set())
        self.assertEqual(c["motif"], "Déjà demandé")

    def test_etat_de_la_demande_apres_le_sms(self):
        from customization_app import collecte_position as C
        with mock.patch.object(C.frappe.db, "set_value") as poser:
            with mock.patch.object(C, "_dev", return_value=True):
                C.confirmation_envoyee("DPC-1", True)
            self.assertEqual(poser.call_args[0][2], {"etat_sms": "Simulation"})
            with mock.patch.object(C, "_dev", return_value=False):
                C.confirmation_envoyee("DPC-1", True)
                self.assertEqual(poser.call_args[0][2]["etat_sms"], "Envoyé")
                C.confirmation_envoyee("DPC-1", False)
                self.assertEqual(poser.call_args[0][2], {"etat_sms": "À contrôler"})

    def test_ecran_du_magasin(self):
        import os
        import customization_app
        html = open(os.path.join(os.path.dirname(customization_app.__file__), "www", "rdv.html")).read()
        bloc = html[html.index("function rendre_position()"):html.index("function position_erreur(")]
        self.assertIn("if (jeton_agent)", bloc)
        self.assertIn('$("pos-gps").style.display = "none"', bloc)        # jamais la position du magasin
        self.assertIn("seance.position_par_sms ? POS_TEXTE_MAGASIN_SMS : POS_TEXTE_MAGASIN_SANS_SMS", bloc)
        self.assertIn("res.lien_position", html)
