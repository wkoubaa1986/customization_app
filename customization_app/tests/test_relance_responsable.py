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

    def test_un_client_affecte_a_la_main_passe_avant_la_regle(self):
        # Sa demande du 07/12/2026 : affecter chaque client à quelqu'un, pour la dette comme pour la retenue.
        f = lambda vendeurs, affecte=None: RR.responsable_de(vendeurs, self.RENVOIS, self.EMPLOYES, "E-SALMA", affecte)
        self.assertEqual(f(["Jamel Aloui"], "E-HEDI"), {"employee": "E-HEDI", "vendeur": "Jamel Aloui", "raison": "client"})
        self.assertEqual(f([], "E-HEDI"), {"employee": "E-HEDI", "vendeur": None, "raison": "client"})
        # Retenue à la source : le client affecté garde sa personne ; sinon la personne réglée pour les
        # retenues ; sans personne réglée, la règle de la dette.
        self.assertEqual(RR.responsable_ras(f(["Jamel Aloui"], "E-HEDI"), "E-SALMA")["employee"], "E-HEDI")
        self.assertEqual(RR.responsable_ras(f(["Jamel Aloui"]), "E-SALMA"), {"employee": "E-SALMA", "vendeur": "Jamel Aloui", "raison": "ras"})
        self.assertEqual(RR.responsable_ras(f(["Jamel Aloui"]), None)["employee"], "E-JAMEL")

    def test_les_personnes_du_filtre(self):
        par_client = {"C1": {"employee": "E-SALMA", "nom": "Salma"}, "C2": {"employee": "E-SALMA", "nom": "Salma"},
                      "C3": {"employee": "E-JAMEL", "nom": "Jamel"}, "C4": {"employee": "", "nom": ""}}
        self.assertEqual(RR.resume_personnes(par_client),
                         [{"employee": "E-SALMA", "nom": "Salma", "clients": 2}, {"employee": "E-JAMEL", "nom": "Jamel", "clients": 1},
                          {"employee": "", "nom": RR.SANS_RESPONSABLE, "clients": 1}])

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
            self.assertIn(c["responsable_raison"], ("client", "vendeur", "confie", "sans_vendeur", "vendeur_parti"))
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

    def test_affecter_un_client_change_son_responsable_dette_et_retenue(self):
        import frappe
        from customization_app import api, retenue_source
        frappe.set_user("Administrator")
        if not frappe.db.has_column("Customer", RR.CHAMP_CLIENT):
            self.skipTest("champ d'affectation absent (patch client_relance_par non joué)")
        clients = api.get_relance_clients()["clients"]
        if not clients:
            self.skipTest("aucune dette à relancer sur ce site")
        c = clients[0]
        autre = frappe.db.get_value("Employee", {"status": "Active", "name": ["!=", c["responsable"] or ""]}, "name")
        frappe.db.savepoint("affectation")
        try:
            r = RR.affecter(c["customer"], autre)
            self.assertEqual((r["dette"]["employee"], r["dette"]["raison"]), (autre, "client"))
            self.assertEqual((r["ras"]["employee"], r["ras"]["raison"]), (autre, "client"))
            apres = next(x for x in api.get_relance_clients()["clients"] if x["customer"] == c["customer"])
            self.assertEqual((apres["responsable"], apres["responsable_raison"]), (autre, "client"))
            self.assertEqual(RR.pour_clients([c["customer"]], "ras")["clients"][c["customer"]]["employee"], autre)
            # Retirer l'affectation : le client revient à la règle.
            r = RR.affecter(c["customer"], "")
            self.assertEqual((r["dette"]["employee"], r["dette"]["raison"]), (c["responsable"], c["responsable_raison"]))
            # Un employé parti ne peut pas recevoir de client.
            parti = frappe.db.get_value("Employee", {"status": "Left"}, "name")
            if parti:
                self.assertRaises(frappe.ValidationError, RR.affecter, c["customer"], parti)
        finally:
            frappe.db.rollback(save_point="affectation")
        # La page des retenues porte le responsable de chaque facture et les personnes du filtre.
        d = retenue_source.get_data()
        self.assertIn("personnes", d["suivi"])
        for i in d["invoices"]:
            self.assertIn("responsable", i)
        self.assertEqual(sum(p["clients"] for p in d["suivi"]["personnes"]), len({i["customer"] for i in d["invoices"]}))


if __name__ == "__main__":
    unittest.main()
