"""Parcours complet sur données fictives DEV, sans passerelle, annulé après chaque test."""
import unittest
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.utils import now_datetime

from customization_app import collecte_position as G, confirmation_entretien as E


class TestPresence(unittest.TestCase):
    def setUp(self):
        if getattr(frappe.local, "site", None) != "mysite.localhost" or not G._dev():
            self.skipTest("Réservé au DEV")
        frappe.set_user("Administrator")
        frappe.db.savepoint("essai_confirmation_entretien")
        self.addCleanup(self.annuler)
        self.enterContext(patch("requests.sessions.Session.send", side_effect=AssertionError("HTTP interdit")))
        self.enterContext(patch("urllib.request.urlopen", side_effect=AssertionError("SMS interdit")))
        self.enterContext(patch.object(G.tournee, "_centres_secteurs", return_value={"Secteur 1": (36.826, 10.186)}))
        self.cfg = E.reglages({"confirmation_entretien_active": 1, "collecte_position_active": 1})
        self.enterContext(patch.object(E, "reglages", return_value=self.cfg))
        self.nom = "ESSAI-RDV-" + frappe.generate_hash(length=12)
        self.jour = now_datetime().date()
        self.visite = self.jour + timedelta(days=3)
        self.creer("Customer", customer_name=self.nom, customer_group="Test RDV", custom_liste_telephone="20000000")
        self.creer(G.TACHE, status="Open", custom_client=self.nom, custom_type_dintervention="Entretien",
                   starts_on=f"{self.visite} 11:30:00", secteur="Secteur 1", demi_journee_promise="Matin")
        frappe.db.set_value(G.TACHE, self.nom, "creation", self.jour - timedelta(days=4))
        self.t = frappe.get_doc(G.TACHE, self.nom)
        self.code = E.code_pour(self.t, "20000000")

    def annuler(self):
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="essai_confirmation_entretien")

    def creer(self, doctype, **champs):
        frappe.get_doc(dict(doctype=doctype, name=self.nom, **champs)).db_insert()

    def inviter(self, jour=None):
        invitation, motif = E._invitation(self.t, "20000000", self.cfg, jour or self.jour, True)
        self.assertFalse(motif)
        self.assertTrue(invitation.texte.endswith("/position#" + self.code))
        self.assertNotIn(self.code, invitation.trace)
        G.confirmation_envoyee(invitation.nom, False, invitation.objet)
        self.assertNotIn(self.code, str(frappe.get_doc(G.DEMANDE, invitation.nom).as_dict()))
        return invitation.nom

    def test_presence_puis_gps(self):
        self.inviter()
        frappe.set_user("Guest")
        self.assertTrue(G.etat(self.code)["position"])
        self.assertTrue(G.repondre_entretien(self.code, "confirmer")["confirme"])
        self.assertTrue(G.etat(self.code)["confirme"])
        self.assertTrue(G.confirmer(self.code, 36.82, 10.19, "gps", 20)["ok"])
        self.assertFalse(G.etat(self.code)["position"])
        t = frappe.get_doc(G.TACHE, self.nom)
        self.assertEqual((t.confirmation_entretien, t.confirmation_par, t.confirmation_moyen),
                         ("Confirmé", "Client", "Lien SMS"))
        self.assertTrue(t.confirmation_le)
        self.assertEqual(t.status, "Open")
        self.assertEqual(t.starts_on, self.t.starts_on)

    def verifier_type_a_trois_jours(self, nature):
        frappe.db.set_value(G.TACHE, self.nom, dict(custom_type_dintervention=nature, creation=self.jour))
        self.t = frappe.get_doc(G.TACHE, self.nom)
        self.code = E.code_pour(self.t, "20000000")
        self.assertIn(self.nom, [t.name for t in E.candidats(self.cfg, self.jour)])
        self.inviter()
        self.assertEqual(G.etat(self.code)["type_intervention"], nature)
        jour_appel = E.jour_appel(self.visite, self.cfg.appels)
        self.assertIn((self.nom, nature), [(l["tache"], l["type"]) for l in E.liste_appels(self.cfg, jour_appel)])
        self.assertEqual(E.etats([self.nom])[self.nom], "Non confirmé")
        frappe.set_user("Guest")
        self.assertTrue(G.repondre_entretien(self.code, "confirmer")["confirme"])
        frappe.set_user("Administrator")
        self.assertEqual(E.etats([self.nom])[self.nom], "Confirmé")
        self.assertNotIn(self.nom, [l["tache"] for l in E.liste_appels(self.cfg, jour_appel)])

    def test_reparation_a_trois_jours(self):
        self.verifier_type_a_trois_jours("Réparation")

    def test_installation_a_trois_jours(self):
        self.verifier_type_a_trois_jours("Installation")

    def test_gps_puis_presence_et_relance_meme_code(self):
        nom = self.inviter()
        self.assertTrue(G.confirmer(self.code, 36.82, 10.19, "gps", 20)["ok"])
        self.t = frappe.get_doc(G.TACHE, self.nom)
        self.assertEqual(self.inviter(self.jour + timedelta(days=2)), nom)
        self.assertFalse(G.etat(self.code)["position"])
        self.assertIn("erreur", G.confirmer(self.code, 36.83, 10.19, "gps", 20))
        self.assertTrue(G.repondre_entretien(self.code, "confirmer")["ok"])
        self.assertEqual(frappe.db.count(G.DEMANDE, {"tache": self.nom}), 1)

    def test_gps_seul_ne_permet_pas_de_confirmer(self):
        c = G._candidat(self.t, G.tournee._centres_secteurs())
        nom, code = G._preparer(c)
        G.confirmation_envoyee(nom, False)
        self.assertEqual(code, self.code)
        self.assertIn("erreur", G.repondre_entretien(code, "confirmer"))
        self.assertEqual(self.inviter(), nom)
        self.assertTrue(G.etat(code)["entretien"])

    def test_sans_gps_et_demande_de_deplacement(self):
        self.cfg.position = False
        self.inviter()
        frappe.set_user("Guest")
        self.assertFalse(G.etat(self.code)["position"])
        self.assertIn("erreur", G.confirmer(self.code, 36.82, 10.19, "gps", 20))
        self.assertFalse(G.repondre_entretien(self.code, "deplacer")["confirme"])
        t = frappe.get_doc(G.TACHE, self.nom)
        self.assertEqual(t.confirmation_entretien, "À déplacer")
        self.assertTrue(t.deplacement_demande_le)
        self.assertEqual((t.starts_on, t.status), (self.t.starts_on, "Open"))

    def test_refus_si_desactive_expire_ou_change(self):
        nom = self.inviter()
        self.cfg.actif = False
        self.assertIn("erreur", G.repondre_entretien(self.code, "confirmer"))
        self.cfg.actif = True
        with patch.object(G, "now_datetime", return_value=self.t.starts_on):
            self.assertIn("erreur", G.repondre_entretien(self.code, "confirmer"))
        for dt, cle, champ, valeur in (
            (G.DEMANDE, nom, "etat_sms", "Envoyé"),
            ("Customer", self.nom, "custom_liste_telephone", "20000001"),
            (G.TACHE, self.nom, "status", "Cancelled"),
            (G.TACHE, self.nom, "custom_type_dintervention", "Installation"),
            (G.TACHE, self.nom, "starts_on", f"{self.visite + timedelta(days=1)} 11:30:00"),
        ):
            original = frappe.db.get_value(dt, cle, champ)
            frappe.db.set_value(dt, cle, champ, valeur)
            self.assertIn("erreur", G.repondre_entretien(self.code, "confirmer"))
            frappe.db.set_value(dt, cle, champ, original)
        self.assertFalse(frappe.db.get_value(G.TACHE, self.nom, "confirmation_entretien"))

    def test_appel_et_concurrence_client(self):
        self.inviter()
        moment = now_datetime().replace(hour=10) + timedelta(days=1 if self.visite.weekday() == 0 else 2)
        with patch.object(E, "now_datetime", return_value=moment):
            lignes = E.liste_appels(self.cfg, moment.date())
            l, = [l for l in lignes if l["tache"] == self.nom]
            self.assertTrue(E.noter_appel(self.nom, l["version"], "Ne répond pas")["ok"])
            self.assertTrue(G.repondre_entretien(self.code, "confirmer")["ok"])
            with self.assertRaises(frappe.ValidationError):
                E.noter_appel(self.nom, l["version"], "Annule")
            self.assertNotIn(self.nom, [l["tache"] for l in E.liste_appels(self.cfg, moment.date())])
            self.assertEqual(frappe.db.get_value(G.TACHE, self.nom, "confirmation_entretien"), "Confirmé")

    def test_historique_sans_relance_ni_cycle_sans_reponse(self):
        from customization_app import badges_client as badges, historique_client as historique

        # Deux SMS d’échéance, appel manquant. « Ne répond pas » ne peut pas compléter ce cycle.
        self.creer("Maintenance Schedule", docstatus=1, customer=self.nom)
        self.creer("Maintenance Schedule Detail", docstatus=1, parent=self.nom,
                   parenttype="Maintenance Schedule", parentfield="schedules", idx=1,
                   scheduled_date=self.jour - timedelta(days=14),
                   custom_sms_1=self.jour - timedelta(days=14), custom_sms_2=self.jour - timedelta(days=7))

        def mesures():
            with patch.object(badges, "_clients_du_partenaire", return_value=set()):
                m = badges.mesures_entretien([self.nom], cfg={"seul_actif": 0}, today=self.jour)[self.nom]
            return m, badges.badge_entretien(m)

        avant = mesures()
        self.assertEqual(avant[0]["relances"], 2)
        c = G._candidat(self.t, G.tournee._centres_secteurs())
        nom, code = G._preparer(c)
        G.confirmation_envoyee(nom, True)
        self.inviter()
        E._noter(self.t, "Ne répond pas", client=False)
        self.assertEqual(mesures(), avant)
        self.assertFalse(frappe.db.get_value("Maintenance Schedule Detail", self.nom, "custom_appelle"))
        self.assertFalse(frappe.db.exists("Appelle Client", {"client": self.nom}))
        self.assertTrue(G.repondre_entretien(code, "confirmer")["confirme"])
        self.assertEqual(mesures(), avant)
        contacts = historique._contacts_rdv(self.nom)
        self.assertEqual(len(contacts), 4)
        self.assertTrue(all(c["date"] and c["genre"] == "rdv" for c in contacts))
        self.assertEqual(sorted(c["moyen"] for c in contacts), ["Appel", "Lien SMS", "SMS", "SMS"])
        self.assertIn("Ne répond pas", str(contacts))
        self.assertIn("Confirmé", str(contacts))
        self.assertNotIn(code, str(contacts))
        self.assertNotIn("20000000", str(contacts))
