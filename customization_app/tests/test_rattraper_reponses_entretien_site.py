"""Recette sur une copie DEV migrée. Chaque essai est annulé, sans envoi ni création de liste."""
from datetime import date
import unittest
from unittest.mock import patch

import frappe
from frappe.utils import getdate

from customization_app import liste_appels as LA, relances_config as RC
from customization_app.Maintenance import creation_liste_appelle as CL, relance_maintenance_sms as SMS
from customization_app.Maintenance import update_schedule as U
from customization_app.patches import rattraper_reponses_entretien as P

JOUR = date(2026, 10, 7)
LISTE = "LIST-ESSAI-RATTRAPAGE-100"


class TestRepriseSite(unittest.TestCase):
    def setUp(self):
        if getattr(frappe.local, "site", None) != "mysite.localhost":
            self.skipTest("Recette réservée à la copie DEV locale")
        frappe.db.savepoint("reprise_appels")
        self.addCleanup(frappe.db.rollback, save_point="reprise_appels")
        self.enterContext(patch.dict(frappe.local.conf, disable_global_search=1))
        self.enterContext(patch.object(RC, "journal"))
        for objet, nom in ((frappe.db, "commit"), (frappe, "sendmail"), (frappe, "log_error"),
                           (SMS, "envoyer_sms_winsms"), (CL, "_create_liste_appel_doc")):
            interdit = self.enterContext(patch.object(objet, nom, side_effect=AssertionError(nom)))
            self.addCleanup(interdit.assert_not_called)
        self.cfg = RC.config()
        # Trois cycles complets sur une fiche soumise sans intervention passée.
        self.client, self.ms = frappe.db.sql("""
            select ms.customer, ms.name from `tabMaintenance Schedule` ms
            join `tabMaintenance Schedule Detail` d on ms.name = d.parent
            join tabCustomer c on c.name = ms.customer
            where ms.docstatus = 1 and ms.creation < '2026-10-01' and c.disabled = 0
              and c.custom_intéressé_par_le_service_entretien = 'Oui' and c.customer_group not in %s
              and ifnull(c.custom_statut_relance, '') = '' and c.custom_relance_reportee_au is null
              and d.item_code = 'AP-5' and d.scheduled_date <= %s and d.completion_status = 'Pending'
              and ifnull(d.custom_sales_order, '') = ''
              and not exists (select 1 from `tabMaintenance Schedule Detail` x
                              join `tabMaintenance Schedule` m on m.name = x.parent
                              where m.customer = ms.customer and x.actual_date is not null)
            group by ms.name, ms.customer having count(distinct d.scheduled_date) >= 3
            order by ms.name limit 1""", (tuple(self.cfg["groupes_b2b_liste"]), JOUR))[0]
        self.ligne = frappe._dict(client=self.client, name="L100", parent=LISTE, docstatus=1,
                                  creation="2026-10-06 07:00:00", jour=JOUR, resume_appel=LA.FAIT_LUI_MEME,
                                  échéancier_dentretien=self.ms, detail_articles='{"AP-5":"2026-01-01"}')
        self.enterContext(patch.object(P, "_appels", self.appels))

    def appels(self):
        c = frappe.db.get_value("Customer", self.client, ["custom_statut_relance",
            "custom_intéressé_par_le_service_entretien", "custom_relance_reportee_au"], as_dict=True)
        self.ligne.statut = c.custom_statut_relance
        self.ligne.interesse = c.custom_intéressé_par_le_service_entretien
        self.ligne.report = c.custom_relance_reportee_au
        return [self.ligne]

    def visites(self):
        return frappe.db.sql("""
            select name, scheduled_date, actual_date, completion_status, custom_sales_order,
                   custom_sms_1, custom_sms_2, custom_appelle from `tabMaintenance Schedule Detail`
            where parent = %s and item_code = 'AP-5' order by scheduled_date, idx""", (self.ms,), as_dict=True)

    def test_A_solde_decale_et_reste_actif_la_nuit_suivante(self):
        frappe.db.set_value("Customer", self.client, "custom_statut_relance", LA.A_REQUALIFIER)
        for v in self.visites()[:3]:
            frappe.db.set_value("Maintenance Schedule Detail", v.name, {
                k: v.scheduled_date for k in ("custom_sms_1", "custom_sms_2", "custom_appelle")})
        self.assertGreaterEqual(U.cycles_sans_reponse_par_client(self.cfg, LA.A_REQUALIFIER)[self.client], 3)
        avant = self.visites()
        bilan = P.execute()
        self.assertEqual((bilan["reactives"], bilan["A"]["visites"]), (1, 1))
        apres = self.visites()
        self.assertEqual((apres[0].actual_date, apres[0].scheduled_date, apres[0].completion_status),
                         (JOUR, JOUR, "Fully Completed"))
        self.assertEqual(apres[1].scheduled_date, JOUR + (avant[1].scheduled_date - avant[0].scheduled_date))
        self.assertFalse(apres[1].custom_appelle or apres[1].custom_sms_1 or apres[1].custom_sms_2)
        self.assertTrue(LA._deja_traite(self.client, LA.TRACE_FAIT_LUI_MEME, LISTE))
        self.assertTrue(frappe.db.exists("Comment", {"reference_doctype": "Maintenance Schedule",
            "reference_name": self.ms, "content": ["like", "%07/10/2026%liste " + LISTE + "%rattrapage%"]}))
        self.assertFalse(self.appels()[0].statut)
        self.assertEqual(P.execute()["B"]["visites"], 0)
        self.assertEqual(self.visites(), apres)
        self.assertNotIn(self.client, U.cycles_sans_reponse_par_client(self.cfg))
        U.requalifier_clients_silencieux(self.cfg)
        self.assertFalse(self.appels()[0].statut)

    def test_B_le_26_novembre_une_seule_fois(self):
        self.ligne.jour = date(2026, 11, 26)
        bilan = P.execute()
        self.assertEqual(bilan["B"], {"visites": 1, "lignes": 1, "clients": 1})
        self.assertEqual(bilan["reactives"], 0)
        apres = self.visites()
        self.assertEqual(apres[0].actual_date, self.ligne.jour)
        second = P.execute()
        self.assertEqual(second["B"]["visites"], 0)
        self.assertEqual(second["ecarts"], {"réponse déjà traitée": 1})
        self.assertEqual(self.visites(), apres)

    def test_trace_impossible_annule_le_decalage(self):
        avant = self.visites()
        with patch.object(LA, "_commenter_client", side_effect=RuntimeError("témoin impossible")):
            with self.assertRaisesRegex(RuntimeError, "témoin impossible"):
                P.execute()
        self.assertEqual(self.visites(), avant)
        self.assertFalse(frappe.db.exists("Comment", {"reference_doctype": "Maintenance Schedule",
            "reference_name": self.ms, "content": ["like", "%liste " + LISTE + "%"]}))

    def test_magasin_repris_puis_consomme(self):
        frappe.db.set_value("Customer", self.client, "custom_statut_relance", LA.A_REQUALIFIER)
        self.ligne.resume_appel = LA.MAGASIN
        self.ligne.jour = date(2026, 11, 26)
        avant = self.visites()
        self.assertEqual(P.execute()["magasins"], 1)
        self.assertEqual(getdate(self.appels()[0].report), date(2026, 12, 11))
        self.assertEqual(P.execute()["ecarts"], {"report existant": 1})
        self.assertEqual(self.ligne.statut, LA.A_REQUALIFIER)
        self.assertIn(self.client, RC.clients_reportes_echus(statut=LA.A_REQUALIFIER))
        self.assertIn(self.client, CL.clients_requalification_a_lister())
        CL._solder_rappels([self.client], "2026-12-17")
        bilan = P.execute()
        self.assertEqual(bilan["magasins"], 0)
        self.assertEqual(bilan["ecarts"], {"report désactivé ou déjà traité": 1})
        self.assertFalse(self.appels()[0].report)
        self.assertEqual(self.visites(), avant)

    def test_achat_depuis_intact(self):
        frappe.db.set_value("Maintenance Schedule Detail", self.visites()[0].name, {
            "scheduled_date": "2026-11-02", "actual_date": "2026-11-02",
            "completion_status": "Fully Completed", "custom_sales_order": "ESSAI-ACHAT"})
        avant = self.visites()
        self.assertEqual(P.execute()["ecarts"], {"achat déjà inscrit": 1})
        self.assertEqual(self.visites(), avant)
        self.assertFalse(LA._deja_traite(self.client, LA.TRACE_FAIT_LUI_MEME, LISTE))

    def test_perdu_et_magasin_non_intacts(self):
        avant = self.visites()
        for statut, choix, reponse in (("Perdu", "Oui", LA.FAIT_LUI_MEME), (LA.A_REQUALIFIER, "Non", LA.MAGASIN)):
            self.ligne.resume_appel = reponse
            frappe.db.set_value("Customer", self.client, {"custom_statut_relance": statut,
                "custom_intéressé_par_le_service_entretien": choix})
            bilan = P.execute()
            self.assertEqual((bilan["magasins"], bilan["reactives"]), (0, 0))
            a = self.appels()[0]
            self.assertEqual((a.statut, a.interesse), (statut, choix))
            self.assertFalse(a.report)
            self.assertEqual(self.visites(), avant)
            self.assertFalse(LA._deja_traite(self.client, LA.TRACE_FAIT_LUI_MEME, LISTE))
            self.assertFalse(LA._deja_traite(self.client, LA.TRACE_MAGASIN, LISTE))

    def verifier_non(self, groupe):
        statut = LA.A_REQUALIFIER if groupe == "A" else ""
        frappe.db.set_value("Customer", self.client, {"custom_statut_relance": statut,
            "custom_intéressé_par_le_service_entretien": "Non", "custom_envoi_sms": "Non"})
        bilan = P.execute()
        self.assertEqual(bilan["dont_non"][groupe], {"visites": 1, "lignes": 1, "clients": 1})
        self.assertEqual(bilan[groupe], bilan["dont_non"][groupe])
        self.assertEqual(bilan["reactives"], int(groupe == "A"))
        apres = self.visites()
        self.assertEqual(apres[0].actual_date, JOUR)
        for doctype, nom in (("Customer", self.client), ("Maintenance Schedule", self.ms)):
            self.assertTrue(frappe.db.exists("Comment", {"reference_doctype": doctype, "reference_name": nom,
                "content": ["like", "%liste " + LISTE + "%reste « Non »%" + P.TRACES[groupe]]}))
        second = P.execute()
        self.assertFalse(any(second[g]["visites"] for g in ("A", "B")))
        self.assertEqual(self.visites(), apres)
        U.requalifier_clients_silencieux(self.cfg)
        a = self.appels()[0]
        self.assertFalse(a.statut or a.report)
        self.assertEqual(a.interesse, "Non")
        self.assertEqual(frappe.db.get_value("Customer", self.client, "custom_envoi_sms"), "Non")
        self.assertIn(self.client, RC.clients_exclus_relance(dict(self.cfg, relancer_non_interesses=0)))

    def test_A_non_reactivation_sans_lever_le_refus(self):
        self.verifier_non("A")

    def test_B_non_inscription_sans_lever_le_refus(self):
        self.verifier_non("B")
