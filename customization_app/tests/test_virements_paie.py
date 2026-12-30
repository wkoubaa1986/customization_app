"""Lecture du net et isolation de la banque, sans site."""
from datetime import date
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import hooks, paie, paie_calcul as calcul

MOIS = date(2026, 12, 1)


def fiche(net, statut=1):
    return frappe._dict(employee="E", employee_name="Un Employé", name="F", docstatus=statut,
                        net_pay=net, rounded_total=round(net), modified=MOIS)


class TestSalairesAVirer(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.droits = self.enterContext(patch.object(paie, "est_responsable", return_value=True))

    def test_sans_droit_aucune_lecture_ni_methode_http(self):
        self.droits.return_value = False
        self.assertEqual(paie.salaires_a_virer(MOIS), [])
        self.db.get_values.assert_not_called()
        self.assertNotIn(paie.salaires_a_virer, frappe.whitelisted)

    def test_brouillon_validee_et_exclusions(self):
        self.db.get_values.return_value = [fiche(546.154), fiche(0.35, 0), fiche(0), fiche(-8), fiche(999, 2)]
        refusees = []
        lignes = paie.salaires_a_virer(date(2026, 12, 26), exclues=refusees)
        self.assertEqual(self.db.get_values.call_args.args[1], {"start_date": MOIS})
        self.assertEqual([(r["docstatus"], r["a_payer"]) for r in lignes], [(1, 546), (0, 0.35)])
        self.assertEqual([r["a_payer"] for r in refusees], [0, -8, 999])
        self.assertEqual((lignes[0]["employe"], lignes[0]["nom"], lignes[0]["fiche"]), ("E", "Un Employé", "F"))

    def test_net_imprime_apres_absences_prorata_prime_avance_et_retenue(self):
        for jours, prime, avance, retenue, attendu in [(24, 0, 100, 0, 546), (5, 0, 0, 0, 135),
                                                        (23, 100, 20, 40, 659), (26, 0, 0, 15, 685)]:
            b = calcul.bulletin(calcul.CIVP, 700, jours=jours, autres_gains=prime, autres_retenues=avance + retenue)
            self.db.get_values.return_value = [fiche(b["net"])]
            self.assertEqual(paie.salaires_a_virer(MOIS)[0]["a_payer"], attendu)

    def test_sauvegarde_et_annulation_conservent_les_decisions(self):
        evenements = hooks.doc_events["Salary Slip"]
        self.assertEqual(evenements["on_update"], "customization_app.paie.synchroniser_virement")
        self.assertEqual(evenements["on_submit"], "customization_app.avance_salaire.fiche_validee")
        self.assertEqual(evenements["on_cancel"], ["customization_app.avance_salaire.fiche_annulee",
                                                   evenements["on_update"]])

    def test_echec_banque_signale_sans_bloquer_la_fiche(self):
        with patch.object(frappe, "get_installed_apps", return_value=["bank_retenue_sync"]), \
                patch("bank_retenue_sync.expenses.calendrier.synchroniser_fiche", side_effect=ValueError("Période fermée")), \
                patch.object(frappe, "log_error") as log, patch.object(frappe, "msgprint") as message, \
                patch.object(paie, "_", str):
            paie.synchroniser_virement(frappe._dict(fiche(100), start_date=MOIS))
            self.assertEqual(log.call_args.kwargs["reference_name"], "F")
            self.assertIn("période comptable", message.call_args.args[0])
            log.side_effect = message.side_effect = RuntimeError()
            paie.synchroniser_virement(frappe._dict(fiche(100), start_date=MOIS))
            self.db.commit.assert_not_called()

    def test_total_avec_vire_et_prevu_sans_parti_ni_ligne_desactivee(self):
        etats = {"A": dict(texte="Viré", montant=700), "B": dict(texte="Prévu", montant=530),
                 "C": dict(texte="Parti", montant=111), "D": dict(texte="Désactivée", montant=0)}
        lignes = [dict(employe=e, parti=e == "C") for e in etats]
        with patch("bank_retenue_sync.expenses.calendrier.virements_du_controle", return_value=etats):
            self.assertEqual(paie._virements_controle(MOIS, lignes, MOIS), 1230)
            self.assertEqual([l["virement"] for l in lignes], ["Viré", "Prévu", "Parti", "Désactivée"])
