"""Qui relance la dette de quel client (customization_app.relance_responsable).

Lancer DANS le contexte du site, sans `bench run-tests` (qui vide des tables du site de dev).
"""

from __future__ import annotations

import unittest

from customization_app import relance_responsable as RR


class TestReglesPures(unittest.TestCase):
    EMPLOYES = {"Jamel Aloui": "E-JAMEL", "Sadok Bouziri": "E-SADOK", "Nejib Koubaa": "E-NEJIB"}
    RENVOIS = {"Nejib Koubaa": "E-SALMA"}

    def test_le_vendeur_relance_ses_clients_sauf_ceux_confies(self):
        f = lambda vendeurs: RR.responsable_de(vendeurs, self.RENVOIS, self.EMPLOYES, "E-SALMA")
        self.assertEqual(f(["Jamel Aloui"]), {"employee": "E-JAMEL", "vendeur": "Jamel Aloui", "raison": "vendeur"})
        # Sa règle du 07/12/2026 : les clients de Néjib, c'est Salma qui les relance.
        self.assertEqual(f(["Nejib Koubaa"]), {"employee": "E-SALMA", "vendeur": "Nejib Koubaa", "raison": "confie"})
        # Client sans vendeur : la personne réglée.
        self.assertEqual(f([]), {"employee": "E-SALMA", "vendeur": None, "raison": "sans_vendeur"})
        self.assertEqual(f(None)["raison"], "sans_vendeur")
        # Vendeur parti (plus de fiche Employé active) : la personne réglée aussi, et on le dit.
        self.assertEqual(f(["Akram"]), {"employee": "E-SALMA", "vendeur": "Akram", "raison": "vendeur_parti"})
        # Deux vendeurs : le premier qui mène à quelqu'un.
        self.assertEqual(f(["Akram", "Sadok Bouziri"])["employee"], "E-SADOK")
        # Rien de réglé : personne, la page le montre en rouge.
        self.assertIsNone(RR.responsable_de([], {}, {}, None)["employee"])

    def test_a_relancer_selon_le_rythme(self):
        self.assertIsNone(RR.jours_sans_relance(None, "2026-12-07"))
        self.assertEqual(RR.jours_sans_relance("2026-11-30 10:00:00", "2026-12-07"), 7)
        self.assertEqual(RR.jours_sans_relance("2026-12-07 18:00:00", "2026-12-07"), 0)
        self.assertEqual([RR.a_relancer(j, 15) for j in (None, 0, 15, 16)], [True, False, False, True])

    def test_resume_par_responsable(self):
        clients = [
            {"responsable": "E-SALMA", "responsable_nom": "Salma", "total": 1000.0, "a_relancer": True, "jours_sans_relance": None},
            {"responsable": "E-SALMA", "responsable_nom": "Salma", "total": 500.0, "a_relancer": False, "jours_sans_relance": 3},
            {"responsable": "E-JAMEL", "responsable_nom": "Jamel", "total": 2000.0, "a_relancer": True, "jours_sans_relance": 40},
            {"responsable": "", "responsable_nom": "", "total": 10.0, "a_relancer": True, "jours_sans_relance": None},
        ]
        r = RR.resume_par_responsable(clients)
        self.assertEqual([x["employee"] for x in r], ["E-JAMEL", "E-SALMA", ""])              # la plus grosse dette d'abord
        salma = r[1]
        self.assertEqual((salma["dette"], salma["clients"], salma["a_relancer"], salma["dette_a_relancer"], salma["jamais"]),
                         (1500.0, 2, 1, 1000.0, 1))
        self.assertEqual((r[0]["a_relancer"], r[0]["jamais"]), (1, 0))
        self.assertEqual(r[2]["employee_name"], RR.SANS_RESPONSABLE)
        self.assertEqual(RR.resume_par_responsable([]), [])


class TestSurLeSite(unittest.TestCase):
    """La page « Relance paiements » porte le responsable de chaque client (lecture seule)."""

    def test_la_page_rend_le_responsable_et_le_resume(self):
        import frappe
        from customization_app import api
        frappe.set_user("Administrator")
        d = api.get_relance_clients()
        self.assertIn("suivi", d)
        if not d["clients"]:
            self.skipTest("aucune dette à relancer sur ce site")
        for c in d["clients"]:
            self.assertIn("responsable", c)
            self.assertIn(c["responsable_raison"], ("vendeur", "confie", "sans_vendeur", "vendeur_parti"))
            self.assertEqual(c["a_relancer"], RR.a_relancer(c["jours_sans_relance"], d["suivi"]["jours"]))
        resume = d["suivi"]["responsables"]
        self.assertEqual(sum(r["clients"] for r in resume), len(d["clients"]))
        self.assertAlmostEqual(sum(r["dette"] for r in resume), d["kpi"]["total_a_relancer"], places=1)
        # Le réglage décide : un renvoi posé à la main change le responsable des clients de ce vendeur.
        avec_vendeur = next((c for c in d["clients"] if c["vendeur"]), None)
        autre = frappe.db.get_value("Employee", {"status": "Active", "name": ["!=", (avec_vendeur or {}).get("responsable") or ""]}, "name")
        if avec_vendeur and autre:
            frappe.db.savepoint("renvoi")
            try:
                cfg = frappe.get_doc("Config Prime")
                cfg.set("paiements_renvois", [{"sales_person": avec_vendeur["vendeur"], "employee": autre}])
                cfg.save()
                frappe.clear_cache(doctype="Config Prime")
                apres = next(c for c in api.get_relance_clients()["clients"] if c["customer"] == avec_vendeur["customer"])
                self.assertEqual((apres["responsable"], apres["responsable_raison"]), (autre, "confie"))
            finally:
                frappe.db.rollback(save_point="renvoi")
                frappe.clear_cache(doctype="Config Prime")


if __name__ == "__main__":
    unittest.main()
