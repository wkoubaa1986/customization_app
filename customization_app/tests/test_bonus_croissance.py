"""Bonus de croissance des clients affectés (bonus_croissance.py, décisions du 09/12/2026).

Hors `bench run-tests` (qui vide tabItem Price sur le site de dev) : lancer avec le script de rollback, par exemple
    python run_tests.py customization_app.tests.test_bonus_croissance
TestReglesPur ne lit rien ; TestSurLeSite lit la base et écrit dans une transaction annulée à la fin.
"""

import unittest
from datetime import date

import frappe

from customization_app import bonus_croissance as B


class TestReglesPur(unittest.TestCase):
    def test_bonus_client(self):
        # « le 1 % de plus de delta de chiffre d'affaires qui a augmenté » : 10 000 → 14 000 = 40 DT
        self.assertEqual(B.bonus_client(10000, 14000, 0.01)["bonus"], 40.0)
        self.assertEqual(B.bonus_client(10000, 14000, 0.01, part=0.5)["bonus"], 20.0)
        baisse = B.bonus_client(10000, 8000, 0.01)
        self.assertEqual((baisse["bonus"], baisse["raison"]), (0.0, B.RAISON_SANS_HAUSSE))   # pas de malus
        nouveau = B.bonus_client(0, 9000, 0.01)                   # rien l'année d'avant : déjà payé 3 % s'il est pro
        self.assertEqual((nouveau["bonus"], nouveau["raison"]), (0.0, B.RAISON_SANS_REFERENCE))
        self.assertEqual(B.bonus_client(0, 0, 0.01)["raison"], B.RAISON_SANS_ACHAT)
        self.assertEqual(B.bonus_client(-50, 3000, 0.01)["bonus"], 0.0)                   # que des retours avant

    def test_bonus_employe(self):
        r = B.bonus_employe({"A": {"avant": 10000, "apres": 14000}, "B": {"avant": 5000, "apres": 4000},
                             "C": {"avant": 0, "apres": 7000}, "D": {"avant": 2000, "apres": 3000, "part": 0.5}}, 0.01)
        self.assertEqual((r["total"], r["hausse"], r["clients"], r["en_hausse"]), (45.0, 4500.0, 4, 2))
        self.assertEqual([l["client"] for l in r["lignes"]][:2], ["A", "D"])

    def test_parts_equipe(self):
        self.assertEqual(B.parts_equipe([100]), [1.0])
        self.assertEqual(B.parts_equipe([0, 0]), [0.5, 0.5])
        self.assertEqual(B.parts_equipe([60, 20]), [0.75, 0.25])
        self.assertEqual(B.parts_equipe([]), [])

    def test_a_partir_de_2027(self):
        regles = B.config(None)
        self.assertEqual(regles, {"taux_croissance": 0.01, "depuis_croissance": "2027-01-01"})
        self.assertFalse(B.actif(2026, regles))
        self.assertTrue(B.actif(2027, regles))
        self.assertFalse(B.actif(2027, {"taux_croissance": 0, "depuis_croissance": "2027-01-01"}))
        self.assertFalse(B.actif(2027, {"taux_croissance": 0.01, "depuis_croissance": None}))

    def test_periodes(self):
        fini = B.periodes(2027, "2028-01-15")
        self.assertEqual((fini["debut"], fini["fin"], fini["debut_ref"], fini["fin_ref"], fini["en_cours"]),
                         (date(2027, 1, 1), date(2027, 12, 31), date(2026, 1, 1), date(2026, 12, 31), False))
        cours = B.periodes(2027, "2027-06-10")                   # même période de l'année d'avant
        self.assertEqual((cours["fin"], cours["fin_ref"], cours["en_cours"]), (date(2027, 6, 10), date(2026, 6, 10), True))
        self.assertEqual(B.periodes(2028, "2028-02-29")["fin_ref"], date(2027, 2, 28))


class TestSurLeSite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        frappe.set_user("Administrator")

    def tearDown(self):
        frappe.db.rollback()

    def test_seuls_les_clients_affectes(self):
        jamel = "HR-EMP-00002"
        if not frappe.db.exists("Employee", jamel):
            self.skipTest("pas de fiche de Jamel")
        parts = B.clients_affectes(jamel)
        nom = frappe.db.get_value("Employee", jamel, "employee_name")
        for client in parts:
            self.assertTrue(frappe.db.exists("Sales Team", {"parenttype": "Customer", "parent": client, "sales_person": nom}))
        # un client affecté à un autre (Néjib) n'entre pas
        autres = frappe.get_all("Sales Team", filters={"parenttype": "Customer", "sales_person": ["!=", nom]}, pluck="parent")
        seuls_aux_autres = set(autres) - set(frappe.get_all("Sales Team", filters={"parenttype": "Customer", "sales_person": nom}, pluck="parent"))
        self.assertFalse(seuls_aux_autres & set(parts))
        # 2026 : rien avant 2027 ; le même calcul « comme si » donne un bonus positif ou nul, borné par la hausse
        self.assertFalse(B.bonus_croissance(jamel, 2026)["actif"])
        r = B.bonus_croissance(jamel, 2026, {"taux_croissance": 0.01, "depuis_croissance": "2026-01-01"})
        self.assertTrue(r["actif"])
        self.assertGreaterEqual(r["total"], 0)
        self.assertAlmostEqual(r["total"], round(r["hausse"] * 0.01, 3), places=2)

    def test_partage_entre_deux_vendeurs(self):
        jamel, client = "HR-EMP-00002", frappe.db.get_value("Sales Team", {"parenttype": "Customer"}, "parent")
        if not client or not frappe.db.exists("Sales Person", "Nejib Koubaa"):
            self.skipTest("pas de client affecté")
        doc = frappe.get_doc("Customer", client)
        doc.sales_team = []
        doc.append("sales_team", {"sales_person": frappe.db.get_value("Employee", jamel, "employee_name"), "allocated_percentage": 60})
        doc.append("sales_team", {"sales_person": "Nejib Koubaa", "allocated_percentage": 40})
        doc.flags.ignore_validate = True
        doc.save(ignore_permissions=True)
        self.assertEqual(B.clients_affectes(jamel)[client], 0.6)


if __name__ == "__main__":
    unittest.main()
