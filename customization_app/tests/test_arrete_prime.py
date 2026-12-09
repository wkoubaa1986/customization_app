import copy
import json
import unittest
from unittest.mock import patch

import frappe
from customization_app import arrete_prime as AP


def detail(employee="EMP-TEST"):
    ts = []
    for q in ("Q1", "Q2", "Q3", "Q4"):
        value = 100 if q == "Q1" else 0
        ts.append(dict(code=q, ouvert=True, brut=value, coefficient=100, calcule=value,
                       calcule_vente=value, calcule_mo=0, calcule_construction=0,
                       calcule_objectifs=0, commandes=1 if value else 0, taches=0, machines=0,
                       verse=20 if value else 0, reste=value-20 if value else 0,
                       controle={"nb_a_verifier": 0, "prime_attente": 0, "prime_a_verifier": 0}))
    return dict(employee=employee, employee_name="Test Prime", mode="Ventes", trimestres=ts,
                total_calcule=100, total_brut=100, total_vente=100, total_mo=0,
                total_construction=0, total_objectifs=0, total_verse=20, total_verse_tout=20,
                reste=80, total_annuelle=300, annuelle_verse=0, annuelle_reste=300,
                annuelle={"montant": 300, "echeancier": [{"mois": "2027-01", "montant": 300}],
                          "verse": 0, "reste": 300},
                controle={"nb_a_verifier": 0}, lignes=[{"commande": "CMD-TEST", "trimestre": "Q1", "prime": 100,
                    "preuves_paiement": [{"piece": "PAY-TEST", "montant": 5000}]}], taches=[], machines=[])


def arrete(d, periode="Q1"):
    snapshot = AP._capture(d, 2026, periode, {})
    return {"name": "TEST-ARRETE", "periode": periode, "valide_le": "2026-04-02 12:00:00",
            "valide_par": "Administrator", "montant": 300 if periode == "Annuelle" else 100,
            "calcul_json": json.dumps(snapshot)}


class TestArretePrimeCalcul(unittest.TestCase):
    def test_droits_figes_versements_actualises_et_ecart_visible(self):
        before = detail()
        snapshot = arrete(before)
        courant = copy.deepcopy(before)
        courant["trimestres"][0].update(calcule=150, brut=150, calcule_vente=150, verse=50)
        courant["total_verse"] = 50
        result = AP.appliquer_arretes(courant, [snapshot])
        self.assertEqual(result["total_calcule"], 100)
        self.assertEqual(result["reste"], 50)
        self.assertEqual(result["trimestres"][0]["validation"]["ecart"], 50)
        self.assertEqual(courant["trimestres"][0]["calcule"], 150)

    def test_annuelle_figee_mais_paiement_actualise(self):
        d = detail()
        snapshot = arrete(d, "Annuelle")
        d.update(total_annuelle=450, annuelle_verse=75)
        d["annuelle"]["montant"] = 450
        d["annuelle"]["controle"] = {"nb_a_verifier": 1}
        result = AP.appliquer_arretes(d, [snapshot])
        self.assertEqual(result["total_annuelle"], 300)
        self.assertEqual(result["annuelle_reste"], 225)
        self.assertEqual(result["annuelle"]["echeancier"][0]["verse"], 75)
        self.assertEqual(result["annuelle"]["validation"]["ecart"], 150)
        self.assertEqual(result["annuelle"]["controle"]["nb_a_verifier"], 1)

    def test_empreinte_contient_preuves_meme_si_montant_identique(self):
        a = AP._capture(detail(), 2026, "Q1", {})
        b = copy.deepcopy(a)
        b["preuves"]["lignes"][0]["preuves_paiement"][0]["piece"] = "AUTRE-PIECE"
        self.assertNotEqual(AP.empreinte(a), AP.empreinte(b))

    def test_fin_periode_et_periode_invalide(self):
        self.assertEqual(AP.fin_periode(2026, "Q2"), "2026-06-30")
        with self.assertRaises(frappe.ValidationError):
            AP.fin_periode(2026, "Q5")


class TestArretePrimeAPI(unittest.TestCase):
    def setUp(self):
        if not frappe.db.table_exists(AP.DOCTYPE):
            self.skipTest("Schéma Arrete Prime non installé")
        self.user = frappe.session.user
        frappe.set_user("Administrator")
        frappe.db.savepoint("test_arrete_prime")
        self.emp = frappe.db.get_value("Employee", {}, "name")
        if not self.emp:
            self.skipTest("Employé nécessaire au test")
        self.d = detail(self.emp)
        self.mock_data = patch("customization_app.rapport_prime._detail_employe", side_effect=lambda *args: copy.deepcopy(self.d))
        self.mock_data.start()
        self.mock_date = patch.object(AP, "nowdate", return_value="2026-12-08")
        self.mock_date.start()

    def tearDown(self):
        if hasattr(self, "mock_data"):
            self.mock_data.stop()
            self.mock_date.stop()
        frappe.db.rollback(save_point="test_arrete_prime")
        frappe.set_user(self.user)

    def test_cycle_validation_reouverture_garde_preuves(self):
        preview = AP.preparer(self.emp, 2026, "Q1")
        self.assertTrue(preview["peut_valider"])
        valid = AP.valider(self.emp, 2026, "Q1", preview["empreinte"], "Vérifié")
        self.assertEqual(valid["montant"], 100)
        stored = frappe.get_doc(AP.DOCTYPE, valid["name"])
        preuves = stored.calcul_json
        with self.assertRaises(frappe.ValidationError):
            AP.valider(self.emp, 2026, "Q1", preview["empreinte"])
        with self.assertRaises(frappe.ValidationError):
            AP.reouvrir(stored.name, " ")
        AP.reouvrir(stored.name, "Nouveau justificatif reçu")
        stored.reload()
        self.assertEqual(stored.statut, "Réouvert")
        self.assertEqual(stored.calcul_json, preuves)
        self.assertEqual(stored.reouvert_par, "Administrator")
        self.assertTrue(AP.preparer(self.emp, 2026, "Q1")["peut_valider"])

    def test_validation_obsolete_et_donnees_ambiguës_refusees(self):
        p = AP.preparer(self.emp, 2026, "Q1")
        self.d["lignes"][0]["preuves_paiement"][0]["piece"] = "CORRECTION"
        with self.assertRaises(frappe.ValidationError):
            AP.valider(self.emp, 2026, "Q1", p["empreinte"])
        self.d["trimestres"][0]["controle"]["nb_a_verifier"] = 1
        self.assertFalse(AP.preparer(self.emp, 2026, "Q1")["peut_valider"])
        self.assertFalse(AP.preparer(self.emp, 2026, "Q4")["peut_valider"])
        self.assertFalse(AP.preparer(self.emp, 2026, "Annuelle")["peut_valider"])

    def test_contournement_document_et_suppression_refuses(self):
        p = AP.preparer(self.emp, 2026, "Q1")
        valid = AP.valider(self.emp, 2026, "Q1", p["empreinte"])
        doc = frappe.get_doc(AP.DOCTYPE, valid["name"])
        doc.montant = 9999
        doc.flags.action_arrete_prime = "valider"
        with self.assertRaises(frappe.PermissionError):
            doc.save()
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc(AP.DOCTYPE, valid["name"])

    def test_guest_ne_peut_pas_valider(self):
        frappe.set_user("Guest")
        with self.assertRaises(frappe.PermissionError):
            AP.preparer(self.emp, 2026, "Q1")

    def test_salarie_non_configure_bloque(self):
        self.d["droits_non_configures"] = True
        self.assertFalse(AP.preparer(self.emp, 2026, "Q1")["peut_valider"])

    def test_validation_concurrente_detectee_par_lecture_courante(self):
        # La lecture ordinaire pourrait appartenir à une vue transactionnelle antérieure.
        with patch.object(AP, "_verrouiller"), \
                patch.object(frappe.db, "sql", return_value=[("VALIDATION-CONCURRENTE",)]) as sql, \
                patch.object(AP, "_preparer") as preview:
            with self.assertRaises(frappe.ValidationError):
                AP.valider(self.emp, 2026, "Q1", "ancienne-empreinte")
            self.assertIn("FOR UPDATE", sql.call_args.args[0])
            preview.assert_not_called()


class TestRattachementVersement(unittest.TestCase):
    def test_ecriture_non_validee_refusee(self):
        from customization_app.customize_erpnext.doctype.prime_versee.prime_versee import verifier_plafond_ecriture
        with patch.object(frappe.db, "sql", return_value=[frappe._dict(total_debit=100, docstatus=0)]):
            with self.assertRaises(frappe.ValidationError):
                verifier_plafond_ecriture("JE-DRAFT", 50)

    def test_somme_rattachements_depassement_refuse(self):
        from customization_app.customize_erpnext.doctype.prime_versee.prime_versee import verifier_plafond_ecriture
        with patch.object(frappe.db, "sql", side_effect=[[frappe._dict(total_debit=100, docstatus=1)], [(70,)]]), \
                patch.object(frappe, "format_value", side_effect=lambda value, kind: str(value)):
            with self.assertRaises(frappe.ValidationError):
                verifier_plafond_ecriture("JE-SUBMITTED", 40)
