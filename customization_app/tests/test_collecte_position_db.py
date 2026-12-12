"""Parcours sur le DEV, sans SMS ni géocodage externe. Toutes les lignes sont annulées."""
import unittest
from datetime import timedelta
from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import now_datetime

from customization_app import collecte_position as C


class TestInvitation(unittest.TestCase):
    def setUp(self):
        if frappe.local.site != "mysite.localhost" or not C._dev():
            self.skipTest("Réservé au DEV")
        frappe.set_user("Administrator")
        frappe.db.savepoint("essai_position_client")
        self.addCleanup(self.annuler)
        self.enterContext(patch("requests.sessions.Session.send", side_effect=AssertionError("HTTP interdit")))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("SMS interdit")))
        self.centres = {"Secteur 1": (36.826, 10.186)}
        self.enterContext(patch.object(C.tournee, "_centres_secteurs", return_value=self.centres))
        self.jour = now_datetime().date() + timedelta(days=2)
        self.nom = "ESSAI-GPS-" + frappe.generate_hash(length=12)
        self.creer("Customer", customer_name=self.nom, custom_liste_telephone="20000000")
        self.creer("Address", address_title=self.nom, address_type="Billing", city="Tunis", country="Tunisia",
                   address_line1="Essai", custom_secteur="Secteur 1")
        self.creer("Dynamic Link", parenttype="Address", parentfield="links", parent=self.nom,
                   link_doctype="Customer", link_name=self.nom)
        self.t = self.creer(C.TACHE, status="Open", custom_client=self.nom, select_address=self.nom,
                            custom_type_dintervention="Entretien", starts_on=f"{self.jour} 10:00:00", secteur="Secteur 1")
        frappe.db.savepoint("avant_invitation")
        self.c = C._candidat(self.t, self.centres)
        self.identifiant, self.code = C._preparer(self.c)
        frappe.db.set_value(C.DEMANDE, self.identifiant, "etat_sms", "Simulation")

    def creer(self, doctype, **valeurs):
        doc = frappe.get_doc(dict(doctype=doctype, name=self.nom, **valeurs))
        doc.db_insert()
        return doc

    def annuler(self):
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="essai_position_client")

    def invitation_pour(self, **champs):
        frappe.db.rollback(save_point="avant_invitation")
        frappe.db.set_value(C.TACHE, self.nom, champs)
        lignes, erreurs = C._selection(self.jour)
        self.assertNotIn(self.nom, erreurs)
        candidat, = [c for c in lignes if c["tache"] == self.nom]
        self.assertFalse(candidat["motif"])
        self.identifiant, self.code = C._preparer(candidat)
        frappe.db.set_value(C.DEMANDE, self.identifiant, "etat_sms", "Simulation")
        return candidat

    def test_sans_position_sans_secteur_collecte_et_controle(self):
        c = self.invitation_pour(secteur=None, select_address=None, custom_type_dintervention="Autre")
        self.assertEqual(c["source"], "Sans position")
        self.assertIn("jour", C.etat(self.code))
        frappe.set_user("Guest")
        self.assertTrue(C.confirmer(self.code, 36.82, 10.19, "gps", 25)["a_verifier"])
        d = frappe.get_doc(C.DEMANDE, self.identifiant)
        self.assertIn("36.8200000,10.1900000", d.point)
        self.assertEqual(d.etat_position, "À vérifier")
        self.assertFalse(frappe.db.get_value(C.TACHE, self.nom, "google_map"))

    def test_sans_adresse_seule_la_tache_est_modifiee(self):
        self.invitation_pour(select_address="", custom_type_dintervention="Construction")
        self.assertFalse(C.confirmer(self.code, 36.82, 10.19, "carte")["a_verifier"])
        self.assertIn("36.8200000,10.1900000", frappe.db.get_value(C.TACHE, self.nom, "google_map"))
        self.assertFalse(frappe.db.get_value("Address", self.nom, "custom_latitude"))
        self.assertIsNone(C._candidat(frappe.get_doc(C.TACHE, self.nom), self.centres))

    def test_sans_point_avec_adresse_secteur_de_l_adresse(self):
        c = self.invitation_pour(secteur="", custom_type_dintervention="Tournée commerciale")
        self.assertEqual(c["source"], "Sans position")
        self.assertFalse(C.confirmer(self.code, 36.82, 10.19, "carte")["a_verifier"])
        self.assertEqual(C.geo.position_memorisee(frappe.get_doc("Address", self.nom)), (36.82, 10.19))

    def test_ajout_adresse_invalide_lien_sans_adresse(self):
        self.invitation_pour(select_address=None)
        frappe.db.set_value(C.TACHE, self.nom, "select_address", self.nom)
        self.assertIn("erreur", C.etat(self.code))

    def test_reaffectation_ne_change_pas_le_lien_ni_le_nombre_de_demandes(self):
        c = self.invitation_pour(custom_choix_du_staff="EMP-A", custom_type_dintervention="Autre")
        frappe.db.set_value(C.TACHE, self.nom, "custom_choix_du_staff", "EMP-B")
        self.assertIn("jour", C.etat(self.code))
        self.assertIsNone(C._preparer(c))
        self.assertTrue(C.confirmer(self.code, 36.82, 10.19, "gps", 25)["ok"])
        self.assertEqual(frappe.db.count(C.DEMANDE, {"tache": self.nom}), 1)

    def test_deux_visites_sans_adresse_ne_sont_pas_le_meme_lieu(self):
        self.invitation_pour(select_address=None)
        frappe.get_doc(dict(doctype=C.TACHE, name=self.nom + "-B", status="Open", custom_client=self.nom,
            custom_type_dintervention="Autre", starts_on=f"{self.jour} 14:00:00")).db_insert()
        self.assertIn("erreur", C.etat(self.code))

    def candidat_avec_lien(self, adresse=True):
        frappe.db.rollback(save_point="avant_invitation")
        self.court = "https://maps.app.goo.gl/Essai123"
        frappe.db.set_value(C.TACHE, self.nom, dict(google_map=self.court, select_address=self.nom if adresse else None))
        if adresse:
            frappe.db.set_value("Address", self.nom, "custom_lien_google_map", self.court)
        lignes, erreurs = C._selection(self.jour)
        self.assertNotIn(self.nom, erreurs)
        c, = [c for c in lignes if c["tache"] == self.nom]
        self.assertFalse(c["motif"])
        self.assertEqual(c["lien"], self.court)
        return c

    def test_repere_precis_relit_et_evite_la_demande(self):
        c = self.candidat_avec_lien()
        cible = "https://www.google.com/maps/place/x/data=!3d36.82127!4d10.19265"
        with patch.object(C.liens.requests, "head", return_value=MagicMock(status_code=302, headers={"location":cible})):
            p = C._relire(c, self.centres, reseau=True)
        self.assertEqual(p, (36.82127, 10.19265))
        self.assertTrue(C._reprendre_repere(c, p))
        a = frappe.get_doc("Address", self.nom)
        self.assertEqual(C.geo.position_memorisee(a), p)
        self.assertEqual(a.custom_geocode_statut, "Fiable")
        self.assertEqual(a.custom_lien_google_map, self.court)
        self.assertFalse(a.custom_geocode_valide_par)
        self.assertIsNone(C._preparer(c))
        self.assertFalse(frappe.db.exists(C.DEMANDE, {"tache": self.nom}))
        self.assertIsNone(C._candidat(frappe.get_doc(C.TACHE, self.nom), self.centres))

    def test_relire_sans_adresse_ne_change_que_la_tache(self):
        c = self.candidat_avec_lien(adresse=False)
        self.assertTrue(C._reprendre_repere(c, (36.82127, 10.19265)))
        self.assertIn("36.8212700,10.1926500", frappe.db.get_value(C.TACHE, self.nom, "google_map"))
        self.assertFalse(frappe.db.get_value("Address", self.nom, "custom_latitude"))

    def test_lecture_hors_secteur_ne_supprime_pas_la_demande(self):
        c = self.candidat_avec_lien()
        with patch.object(C.liens, "relire_repere", return_value=(35.80987, 10.69234)):
            self.assertIsNone(C._relire(c, self.centres, reseau=True))
        self.assertFalse(C._reprendre_repere(c, (35.80987, 10.69234)))
        self.assertFalse(frappe.db.get_value("Address", self.nom, "custom_latitude"))
        self.assertIsNotNone(C._preparer(c))

    def test_position_client_recue_pendant_la_lecture_prioritaire(self):
        c = self.candidat_avec_lien()
        frappe.db.set_value("Address", self.nom, dict(custom_geocode_source="lien adresse",
            custom_latitude=36.82345, custom_longitude=10.19876))
        self.assertFalse(C._reprendre_repere(c, (36.82127, 10.19265)))
        self.assertEqual(frappe.db.get_value("Address", self.nom, "custom_latitude"), 36.82345)
        self.assertIsNone(C._preparer(c))

    def test_lecture_apres_modification_ou_annulation(self):
        c = self.candidat_avec_lien()
        frappe.db.set_value("Address", self.nom, "custom_geocode_motif", "Adresse modifiée : position à vérifier.")
        self.assertFalse(C._reprendre_repere(c, (36.82127, 10.19265)))
        frappe.db.set_value("Address", self.nom, "custom_geocode_motif", "")
        frappe.db.set_value(C.TACHE, self.nom, "status", "Cancelled")
        self.assertFalse(C._reprendre_repere(c, (36.82127, 10.19265)))
        self.assertFalse(frappe.db.exists(C.DEMANDE, {"tache": self.nom}))

    def test_mobile_change_pendant_la_lecture_aucune_ecriture(self):
        c = self.candidat_avec_lien()
        frappe.db.set_value("Customer", self.nom, "custom_liste_telephone", "20000001")
        self.assertFalse(C._reprendre_repere(c, (36.82127, 10.19265)))
        self.assertIsNone(C._preparer(c))
        self.assertFalse(frappe.db.get_value("Address", self.nom, "custom_latitude"))

    def test_apercu_sans_reseau_sans_ecriture_ni_lien_prive(self):
        self.candidat_avec_lien()
        with patch.object(C.liens.requests, "head") as head:
            r = C.apercu(2)
            head.assert_not_called()
        ligne, = [x for x in r["lignes"] if x["tache"] == self.nom]
        self.assertTrue(ligne["a_relire"])
        self.assertNotIn(self.court, str(r))
        self.assertFalse(frappe.db.exists(C.DEMANDE, {"tache": self.nom}))
        self.assertFalse(frappe.db.get_value("Address", self.nom, "custom_latitude"))

    def test_confirmation_anonyme_une_fois_seulement(self):
        frappe.set_user("Guest")
        self.assertEqual(set(C.etat(self.code)), {"jour", "precision_max"})
        self.assertEqual(C.confirmer(self.code, 36.83642, 10.20304, "gps", 12), {"ok": True, "a_verifier": False})
        self.assertIn("erreur", C.confirmer(self.code, 36.85, 10.20, "carte"))
        self.assertIn("erreur", C.etat(self.code))
        a = frappe.get_doc("Address", self.nom)
        t = frappe.get_doc(C.TACHE, self.nom)
        self.assertEqual(C.geo.position_memorisee(a), (36.83642, 10.20304))
        self.assertEqual(a.custom_lien_google_map, t.google_map)
        self.assertEqual(t.status, "Open")
        self.assertEqual(str(t.starts_on), f"{self.jour} 10:00:00")
        self.assertIsNone(C._candidat(t, self.centres))
        d = frappe.get_doc(C.DEMANDE, self.identifiant)
        self.assertEqual(d.etat_position, "Confirmée")
        self.assertNotIn(self.code, str(d.as_dict()))

    def test_refus_position_reseau_sans_consommer_le_lien(self):
        self.assertIn("erreur", C.confirmer(self.code, 36.82, 10.19, "gps", 2500))
        self.assertIn("jour", C.etat(self.code))
        self.assertTrue(C.confirmer(self.code, 36.82127, 10.19265, "carte")["ok"])

    def test_point_lointain_conserve_pour_controle_sans_remplacer_adresse(self):
        self.assertTrue(C.confirmer(self.code, 35.8, 10.69, "lien")["a_verifier"])
        self.assertFalse(frappe.db.get_value("Address", self.nom, "custom_latitude"))
        self.assertFalse(frappe.db.get_value(C.TACHE, self.nom, "google_map"))
        self.assertEqual(frappe.db.get_value(C.DEMANDE, self.identifiant, "etat_position"), "À vérifier")
        self.assertIn("erreur", C.etat(self.code))

    def test_refus_apres_annulation(self):
        frappe.db.set_value(C.TACHE, self.nom, "status", "Cancelled")
        self.assertIn("erreur", C.confirmer(self.code, 36.82, 10.19, "carte"))

    def test_sans_centre_de_secteur_controle_humain(self):
        self.centres.clear()
        with patch.object(C, "_estimation", return_value="Google Maps estimé"):
            self.assertTrue(C.confirmer(self.code, 36.82345, 10.19876, "carte")["a_verifier"])
        self.assertIn("sans centre", frappe.db.get_value(C.DEMANDE, self.identifiant, "motif"))
        self.assertFalse(frappe.db.get_value("Address", self.nom, "custom_latitude"))
        self.assertFalse(frappe.db.get_value(C.TACHE, self.nom, "google_map"))

    def test_refus_apres_ajout_autre_visite_avec_point_fiable(self):
        autre = self.nom + "-B"
        frappe.get_doc(dict(doctype=C.TACHE, name=autre, status="Open", custom_client=self.nom,
            select_address=autre, google_map="https://maps.google.com/?q=36.82345,10.19876",
            custom_type_dintervention="Entretien", starts_on=f"{self.jour} 14:00:00")).db_insert()
        self.assertIn("erreur", C.etat(self.code))
        self.assertIn("erreur", C.confirmer(self.code, 36.82, 10.19, "carte"))

    def test_refus_adresse_desormais_partagee_avec_autre_client(self):
        frappe.get_doc(dict(doctype="Dynamic Link", parenttype="Address", parentfield="links", parent=self.nom,
            link_doctype="Customer", link_name=self.nom + "-B")).db_insert()
        self.assertIn("erreur", C.confirmer(self.code, 36.82, 10.19, "carte"))

    def test_refus_apres_deplacement(self):
        frappe.db.set_value(C.TACHE, self.nom, "starts_on", f"{self.jour + timedelta(days=1)} 09:00:00")
        self.assertIn("erreur", C.etat(self.code))

    def test_refus_changement_adresse_ou_numero(self):
        frappe.db.set_value("Address", self.nom, "city", "Ariana")
        self.assertIn("erreur", C.etat(self.code))
        frappe.db.set_value("Address", self.nom, "city", "Tunis")
        frappe.db.set_value("Customer", self.nom, "custom_liste_telephone", "20000001")
        self.assertIn("erreur", C.etat(self.code))

    def test_pas_de_remplacement_d_un_point_devenu_fiable(self):
        frappe.db.set_value("Address", self.nom, dict(custom_geocode_source="lien adresse",
            custom_latitude=36.82345, custom_longitude=10.19876))
        self.assertIn("erreur", C.confirmer(self.code, 36.82, 10.19, "carte"))
        self.assertEqual(frappe.db.get_value("Address", self.nom, "custom_latitude"), 36.82345)

    def test_expiration_et_code_inconnu(self):
        self.assertIn("erreur", C.etat("x" * 22))
        frappe.db.set_value(C.DEMANDE, self.identifiant, "expire_le", now_datetime() - timedelta(minutes=1))
        self.assertIn("erreur", C.etat(self.code))

    def test_aucun_doublon(self):
        self.assertIsNone(C._preparer(self.c))
        self.assertEqual(frappe.db.count(C.DEMANDE, {"tache": self.nom}), 1)

    def test_lien_de_production_inutilisable_sur_le_dev(self):
        frappe.db.set_value(C.DEMANDE, self.identifiant, "etat_sms", "Envoyé")
        self.assertIn("erreur", C.etat(self.code))
