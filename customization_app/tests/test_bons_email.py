"""E-mail des bons et des offres, en plus du SMS (05/12/2026)."""
from __future__ import annotations

import unittest
from unittest.mock import patch

from customization_app import bons_email as E
from customization_app import bons_reduction as B


class TestContenu(unittest.TestCase):
    def test_le_bon_est_dans_la_page(self):
        for motif, mot in ((B.MOTIF_EXCUSE, "excuses"), (B.MOTIF_FIDELITE, "fidélité"), (B.MOTIF_RELANCE, "offre")):
            sujet, page = E.contenu_bon(motif, "Sami  Essai", "10 DT de réduction", "2027-09-04", "AWABC12",
                                        "https://exemple.tn/rdv", "71 000 000", "Aqua World")
            self.assertIn(mot, (sujet + page).lower(), motif)
            for attendu in ("AWABC12", "10 DT de réduction", "04/09/2027", "Bonjour Sami Essai,", "https://exemple.tn/rdv",
                            "Prendre rendez-vous", "Aqua World"):
                self.assertIn(attendu, page, (motif, attendu))
            self.assertNotIn("{", page)

    def test_sans_portail_nos_numeros(self):
        _s, page = E.contenu_bon(B.MOTIF_RELANCE, "Sami", "10 DT de réduction", "2027-09-04", "AWABC12", "", "71 000 000")
        self.assertNotIn("Prendre rendez-vous", page)
        self.assertIn("appelez-nous au 71 000 000", page)

    def test_un_nom_bizarre_ne_casse_pas_la_page(self):
        _s, page = E.contenu_bon(B.MOTIF_RELANCE, "<b>Sami</b> & fils", "10 DT de réduction", "2027-09-04", "AWABC12")
        self.assertNotIn("<b>Sami</b>", page)
        self.assertIn("&lt;b&gt;Sami&lt;/b&gt; &amp; fils", page)

    def test_rappel_avec_et_sans_bon(self):
        sujet, page = E.contenu_relance("Sami", "votre osmoseur", "15 DT de réduction", "2027-02-01", "AWABC12", "https://x.tn/rdv")
        self.assertIn("bon", sujet)
        for attendu in ("votre osmoseur attend toujours", "AWABC12", "15 DT de réduction", "01/02/2027"):
            self.assertIn(attendu, page)
        sujet, page = E.contenu_relance("Sami", "votre osmoseur", lien_rdv="https://x.tn/rdv")
        self.assertNotIn("bon", sujet)
        self.assertNotIn("Votre bon", page)
        self.assertIn("votre osmoseur attend toujours", page)


class TestAdresse(unittest.TestCase):
    def test_premiere_adresse_valable(self):
        import frappe
        frappe.set_user("Administrator")
        self.assertEqual(E.premiere_adresse("sami@exemple.tn"), "sami@exemple.tn")
        self.assertEqual(E.premiere_adresse(" pas une adresse ; sami@exemple.tn, autre@exemple.tn"), "sami@exemple.tn")
        for mauvais in (None, "", "sami", "sami@", "22 333 444"):
            self.assertIsNone(E.premiere_adresse(mauvais), mauvais)


class TestEnvoi(unittest.TestCase):
    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("bons_email")
        self.client = frappe.db.get_value("Customer", {"disabled": 0, "customer_group": ["not in", B.reglages()["groupes_exclus_liste"] or [""]],
                                                       "custom_gere_par_partenaire": 0}, "name")
        frappe.db.set_value("Customer", self.client, "email_id", "essai@exemple.tn", update_modified=False)
        frappe.db.delete(B.DOCTYPE, {"client": self.client})

    def tearDown(self):
        import frappe
        frappe.db.rollback(save_point="bons_email")

    def test_sur_le_dev_rien_ne_part(self):
        with patch("frappe.sendmail") as envoi:
            r = E.envoyer(self.client, "Sujet", "<p>Page</p>")
        envoi.assert_not_called()
        self.assertEqual(r, {"etat": "simulé (dev) vers essai@exemple.tn", "adresse": "essai@exemple.tn"})

    def test_en_prod_par_la_file_d_envoi_avec_desinscription(self):
        with patch.object(E, "simulation", return_value=False), patch("frappe.sendmail") as envoi:
            r = E.envoyer(self.client, "Sujet", "<p>Page</p>")
        self.assertEqual(r["etat"], "envoyé à essai@exemple.tn")
        k = envoi.call_args.kwargs
        self.assertEqual((k["recipients"], k["subject"], k["reference_doctype"], k["reference_name"]),
                         (["essai@exemple.tn"], "Sujet", "Customer", self.client))
        self.assertTrue(k["unsubscribe_message"])

    def test_un_echec_ne_leve_pas(self):
        with patch.object(E, "simulation", return_value=False), patch("frappe.sendmail", side_effect=RuntimeError("smtp")), \
                patch("frappe.log_error") as journal:
            r = E.envoyer(self.client, "Sujet", "<p>Page</p>")
        self.assertTrue(r["etat"].startswith("échec"))
        journal.assert_called_once()

    def test_sans_adresse(self):
        import frappe
        frappe.db.set_value("Customer", self.client, "email_id", "", update_modified=False)
        with patch("frappe.sendmail") as envoi:
            r = E.envoyer(self.client, "Sujet", "<p>Page</p>")
        envoi.assert_not_called()
        self.assertEqual(r, {"etat": "pas d'e-mail sur la fiche", "adresse": None})

    def _offrir(self, **k):
        from customization_app import fiabilite_paiement as FP

        with patch.object(B, "envoyer_sms", return_value={"etat": "simulé (dev) vers 20000000"}) as sms, \
                patch.object(B, "refus_paiement", return_value=None), \
                patch.object(FP, "etat", return_value={"niveau": FP.OK}):
            return B.offrir(self.client, B.MOTIF_RELANCE, montant=10, **k), sms

    def test_offrir_previent_par_sms_et_par_email(self):
        import frappe
        r, sms = self._offrir()
        self.assertEqual(sms.call_count, 1)
        self.assertEqual(r["email"]["etat"], "simulé (dev) vers essai@exemple.tn")
        envoye_le, a = frappe.db.get_value(B.DOCTYPE, r["bon"], ["email_envoye_le", "email_a"])
        self.assertTrue(envoye_le)
        self.assertEqual(a, "essai@exemple.tn")
        trace = frappe.get_all("Comment", filters={"reference_doctype": "Customer", "reference_name": self.client,
                                                   "content": ["like", "%" + r["bon"] + "%"]}, pluck="content")[0]
        self.assertIn("E-mail : simulé (dev) vers essai@exemple.tn", trace)

    def test_offrir_sans_prevenir_ni_sms_ni_email(self):
        import frappe
        r, sms = self._offrir(sms=0)
        sms.assert_not_called()
        self.assertEqual(r["email"]["etat"], "non demandé")
        self.assertFalse(frappe.db.get_value(B.DOCTYPE, r["bon"], "email_envoye_le"))

    def test_la_fenetre_connait_l_adresse(self):
        self.assertEqual(B.preparer(self.client)["email"], "essai@exemple.tn")

    def test_le_3e_rappel_double_le_sms_pour_les_deux_groupes(self):
        import frappe
        from customization_app import relance_bon as RB

        autres = frappe.get_all("Customer", filters={"disabled": 0, "name": ["!=", self.client]}, pluck="name", limit=1)
        frappe.db.delete(RB.DOCTYPE, {"client": ["in", [self.client] + autres]})
        frappe.db.delete(B.DOCTYPE, {"client": ["in", autres]})
        frappe.db.set_value("Customer", autres[0], "email_id", "", update_modified=False)
        choisis = [{"client": c, "nom": c, "numero": "20000000", "secteurs": "Secteur 1", "segment": RB.DEJA, "echeancier": None,
                    "sms2_le": frappe.utils.getdate("2026-11-10"), "appareil": "votre osmoseur"} for c in [self.client] + autres]
        with patch.object(RB, "candidats", return_value=(choisis, {m: 0 for m in RB.MOTIFS})), patch("frappe.db.commit"), \
                patch.object(RB, "tirer", return_value={self.client: RB.AVEC, autres[0]: RB.SANS}), \
                patch("customization_app.Maintenance.relance_maintenance_sms.simulation_envois", return_value=True), \
                patch("frappe.sendmail") as envoi:
            r = RB.envoyer()
        envoi.assert_not_called()                                   # dev : simulé
        self.assertEqual((r["avec_bon"], r["sans_bon"], r["echecs"]), (1, 1, 0))
        lignes = {l.client: l for l in frappe.get_all(RB.DOCTYPE, filters={"client": ["in", [self.client] + autres]},
                                                      fields=["client", "groupe", "bon", "email_etat"])}
        self.assertEqual(lignes[self.client].email_etat, "simulé (dev) vers essai@exemple.tn")
        self.assertEqual(lignes[autres[0]].email_etat, "pas d'e-mail sur la fiche")
        self.assertEqual(frappe.db.get_value(B.DOCTYPE, lignes[self.client].bon, "email_a"), "essai@exemple.tn")
