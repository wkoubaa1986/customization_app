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


class TestGrossesCommandes(unittest.TestCase):
    """Sa demande du 10/12/2026 : une commande de plus de 1 000 DT LIVRÉS est relancée par celui qui l'a créée,
    sauf Néjib (→ Salma) ; on ne relance que le livré, le « pas livré » se montre sans se relancer."""

    CONFIEES = {"E-NEJIB": "E-SALMA", "E-WASSIM": "E-SALMA"}
    SALMA_CLIENT = {"employee": "E-SALMA", "vendeur": None, "raison": "sans_vendeur"}

    def test_celui_qui_a_cree_la_commande(self):
        f = lambda createur, valeur, seuil=1000: RR.responsable_commande(createur, valeur, seuil, self.CONFIEES)
        self.assertEqual(f("E-JAMEL", 1200), {"employee": "E-JAMEL", "raison": "createur", "createur": "E-JAMEL"})
        self.assertEqual(f("E-NEJIB", 5851), {"employee": "E-SALMA", "raison": "createur_confie", "createur": "E-NEJIB"})
        # « supérieure à 1000 » : 1 000 pile reste à la règle du client ; sur la valeur LIVRÉE, pas commandée.
        self.assertIsNone(f("E-JAMEL", 1000))
        self.assertIsNone(f("E-JAMEL", 999.999))
        # Commande du site, ou créée par un employé parti : pas de créateur → la règle du client.
        self.assertIsNone(f(None, 50000))
        # Seuil à 0 : règle arrêtée.
        self.assertIsNone(f("E-JAMEL", 50000, seuil=0))

    def test_les_parts_d_un_client(self):
        commandes = [
            {"commande": "SO-1", "livree": 800.0, "valeur_livree": 3000.0, "createur": "E-JAMEL"},
            {"commande": "SO-2", "livree": 150.0, "valeur_livree": 400.0, "createur": "E-JAMEL"},   # petite : règle du client
            {"commande": "SO-3", "livree": 300.0, "valeur_livree": 2500.0, "createur": "E-NEJIB"},  # Néjib → Salma
            {"commande": "SO-4", "livree": 0.0, "valeur_livree": 9000.0, "createur": "E-SADOK"},    # rien de livré dû
        ]
        parts = RR.repartir(1260.0, commandes, self.SALMA_CLIENT, 1000, self.CONFIEES)
        # Jamel 800 (SO-1) ; Salma 300 (SO-3 de Néjib) + 160 (le reste : SO-2 et 10 à rapprocher) ; Sadok rien.
        self.assertEqual([(p["employee"], p["montant"]) for p in parts], [("E-JAMEL", 800.0), ("E-SALMA", 460.0)])
        jamel, salma = parts
        self.assertEqual((jamel["raison"], jamel["commandes"], jamel["createurs"], jamel["regle_client"]),
                         ("createur", ["SO-1"], ["E-JAMEL"], None))
        self.assertEqual((salma["raison"], salma["commandes"], salma["createurs"], salma["regle_client"]),
                         ("createur_confie", ["SO-3"], ["E-NEJIB"], "sans_vendeur"))
        self.assertAlmostEqual(sum(p["montant"] for p in parts), 1260.0, places=3)

    def test_client_affecte_a_la_main_garde_tout(self):
        commandes = [{"commande": "SO-1", "livree": 800.0, "valeur_livree": 3000.0, "createur": "E-JAMEL"}]
        affecte = {"employee": "E-HEDI", "vendeur": None, "raison": "client"}
        self.assertEqual([(p["employee"], p["montant"], p["raison"]) for p in RR.repartir(900.0, commandes, affecte, 1000, {})],
                         [("E-HEDI", 900.0, "client")])

    def test_clients_b2b_gardent_la_regle_du_client(self):
        # Sa précision du 10/12/2026 : la règle ne vaut que hors B2B.
        for groupe in ("Technicien", "Quincaillerie", "Compte Pro", "Pro Grand Rayon"):
            self.assertFalse(RR.regle_commande_applicable(groupe), groupe)
        for groupe in ("Individuel", "Autres", "", None):
            self.assertTrue(RR.regle_commande_applicable(groupe), groupe)
        commandes = [{"commande": "SO-1", "livree": 800.0, "valeur_livree": 3000.0, "createur": "E-JAMEL"}]
        self.assertEqual([(p["employee"], p["montant"], p["commandes"]) for p in RR.repartir(900.0, commandes, self.SALMA_CLIENT, 1000, {}, b2b=True)],
                         [("E-SALMA", 900.0, [])])

    def test_rien_a_relancer_et_plafond(self):
        commandes = [{"commande": "SO-1", "livree": 800.0, "valeur_livree": 3000.0, "createur": "E-JAMEL"}]
        # Tout « pas livré » : aucune part.
        self.assertEqual(RR.repartir(0.0, commandes, self.SALMA_CLIENT, 1000, {}), [])
        # La part d'une commande ne dépasse jamais ce qui se relance chez le client.
        self.assertEqual([(p["employee"], p["montant"]) for p in RR.repartir(500.0, commandes, self.SALMA_CLIENT, 1000, {})],
                         [("E-JAMEL", 500.0)])
        # Le créateur est aussi la personne du client : une seule part, qui dit les deux.
        jamel_client = {"employee": "E-JAMEL", "vendeur": "Jamel Aloui", "raison": "vendeur"}
        parts = RR.repartir(1000.0, commandes, jamel_client, 1000, {})
        self.assertEqual([(p["employee"], p["montant"], p["raison"], p["regle_client"]) for p in parts],
                         [("E-JAMEL", 1000.0, "createur", "vendeur")])

    def test_pas_livre(self):
        self.assertTrue(RR.commande_pas_livree({"livree": 0, "non_livree": 2465.0, "a_rapprocher": 0}))
        self.assertFalse(RR.commande_pas_livree({"livree": 10.0, "non_livree": 2465.0, "a_rapprocher": 0}))
        self.assertFalse(RR.commande_pas_livree({"livree": 0, "non_livree": 2465.0, "a_rapprocher": 5.0}))
        self.assertFalse(RR.commande_pas_livree({"livree": 0, "non_livree": 0, "a_rapprocher": 0}))
        pas = {"SO-1", "SO-2"}
        self.assertTrue(RR.piece_pas_livree(["SO-1"], pas))
        self.assertTrue(RR.piece_pas_livree(["SO-1", "SO-2"], pas))
        self.assertFalse(RR.piece_pas_livree(["SO-1", "SO-3"], pas))  # une commande livrée : elle se relance
        self.assertFalse(RR.piece_pas_livree([], pas))                # dette sans commande connue : elle se relance

    def test_resume_par_part(self):
        clients = [
            {"customer": "A", "a_relancer": True, "jours_sans_relance": None, "total": 1260.0,
             "parts": [{"employee": "E-JAMEL", "nom": "Jamel", "montant": 800.0}, {"employee": "E-SALMA", "nom": "Salma", "montant": 460.0}]},
            {"customer": "B", "a_relancer": False, "jours_sans_relance": 2, "total": 2465.0, "parts": []},  # tout pas livré
        ]
        r = {x["employee"]: x for x in RR.resume_par_responsable(clients)}
        self.assertEqual(set(r), {"E-JAMEL", "E-SALMA"})
        self.assertEqual((r["E-JAMEL"]["dette"], r["E-JAMEL"]["clients"], r["E-JAMEL"]["dette_a_relancer"], r["E-JAMEL"]["jamais"]),
                         (800.0, 1, 800.0, 1))
        self.assertEqual((r["E-SALMA"]["dette"], r["E-SALMA"]["clients"]), (460.0, 1))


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
        raisons = ("client", "vendeur", "confie", "sans_vendeur", "vendeur_parti", "createur", "createur_confie")
        for c in d["clients"]:
            self.assertIn("responsable", c)
            self.assertIn(c["responsable_raison"], raisons)
            self.assertEqual(c["a_relancer"], c["relancable"] > 0.009 and RR.a_relancer(c["jours_sans_relance"], d["suivi"]["jours"]))
            # Ce qui se relance + le pas livré = le solde du client (à l'arrondi près).
            self.assertAlmostEqual(c["relancable"] + c["pas_livre"], c["total"], delta=0.01)
            self.assertAlmostEqual(sum(p["montant"] for p in c["parts"]), c["relancable"], delta=0.01)
        resume = d["suivi"]["responsables"]
        self.assertEqual(sum(r["clients"] for r in resume), sum(len(c["parts"]) for c in d["clients"]))
        self.assertAlmostEqual(sum(r["dette"] for r in resume), d["kpi"]["total_relancable"], places=1)
        self.assertAlmostEqual(d["kpi"]["total_relancable"] + d["kpi"]["total_non_livre"], d["kpi"]["total_a_relancer"], delta=0.05)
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

    def test_une_grosse_commande_va_a_son_createur(self):
        import frappe
        from customization_app import api
        frappe.set_user("Administrator")
        d = api.get_relance_clients()
        r = RR.reglage()
        gros = [(c, p) for c in d["clients"] for p in c["parts"] if p["commandes"]]
        if not gros:
            self.skipTest("aucune grosse commande en dette sur ce site")
        for c, p in gros:
            self.assertTrue(RR.regle_commande_applicable(c["customer_group"]), (c["customer"], c["customer_group"]))
            for commande in p["commandes"]:
                createur = frappe.db.get_value("Employee", {"user_id": frappe.db.get_value("Sales Order", commande, "owner"),
                                                            "status": "Active"}, "name")
                self.assertEqual(p["employee"], r["renvois_createurs"].get(createur) or createur, commande)
                valeur = next(x["valeur_livree"] for x in c["dette_livree"]["commandes"] if x["commande"] == commande)
                self.assertGreater(valeur, r["seuil_createur"])
        # Seuil à 0 : plus aucune part « grosse commande ».
        frappe.db.savepoint("seuil")
        try:
            frappe.db.set_single_value("Config Prime", "seuil_commande_createur", 0)
            frappe.clear_cache(doctype="Config Prime")
            apres = api.get_relance_clients()["clients"]
            self.assertFalse([p for c in apres for p in c["parts"] if p["commandes"]])
        finally:
            frappe.db.rollback(save_point="seuil")
            frappe.clear_cache(doctype="Config Prime")

    def test_le_pas_livre_ne_se_relance_pas(self):
        import frappe
        from customization_app import api
        frappe.set_user("Administrator")
        d = api.get_relance_clients()
        tout_pas_livre = [c for c in d["clients"] if c["relancable"] <= 0.009 and c["pas_livre"] > 0.009]
        if not tout_pas_livre:
            self.skipTest("aucun client tout « pas livré » sur ce site")
        c = tout_pas_livre[0]
        self.assertFalse(c["a_relancer"])
        self.assertEqual(c["parts"], [])
        self.assertEqual(d["kpi"]["nb_pas_livre"], sum(1 for x in d["clients"] if x["pas_livre"] > 0.009))
        detail = api.get_relance_detail(c["customer"])
        dettes = [x for x in detail if x["debit"] - x["credit"] > 0.009]
        self.assertTrue(dettes and all(x["pas_livre"] for x in dettes), [x["voucher_no"] for x in dettes])
        # Sans sélection à l'écran, le client n'est pas relancé ; choisi à la main, il l'est.
        self.assertEqual(api.preparer_messages_relance([c["customer"]]), [])
        choisi = api.preparer_messages_relance([c["customer"]], {c["customer"]: [dettes[0]["voucher_no"]]})
        self.assertEqual(len(choisi), 1)

    def test_les_pertes_se_montrent_a_la_demande(self):
        # Sa demande du 10/12/2026 : pouvoir montrer les clients dont un impayé est passé en perte.
        import frappe
        from customization_app import api
        frappe.set_user("Administrator")
        sans = api.get_relance_clients()
        avec = api.get_relance_clients(avec_pertes=1)
        pertes = [c for c in avec["clients"] if c.get("perte")]
        if not pertes:
            self.skipTest("aucun impayé passé en perte sur ce site")
        noms_sans = {c["customer"] for c in sans["clients"]}
        self.assertFalse(any(c.get("perte") for c in sans["clients"]))       # sans le drapeau : rien ne change
        for c in pertes:
            self.assertGreater(c["perte"]["montant"], 0)
            self.assertTrue(all(x["je"] and x["piece"] for x in c["perte"]["pieces"]))
            if c["total"] <= 0.009:
                self.assertNotIn(c["customer"], noms_sans)                  # perte seule : cachée d'habitude
                self.assertFalse(c["a_relancer"])
                self.assertEqual(c["parts"], [])
        # Les totaux ne bougent pas : une perte ne se relance pas.
        for k in ("nb_clients", "total_a_relancer", "total_relancable"):
            self.assertAlmostEqual(avec["kpi"][k], sans["kpi"][k], places=2, msg=k)
        self.assertEqual(avec["kpi"]["nb_pertes"], len(pertes))
        self.assertAlmostEqual(avec["kpi"]["total_pertes"], sum(c["perte"]["montant"] for c in pertes), places=2)
        self.assertEqual(sum(r["clients"] for r in avec["suivi"]["responsables"]),
                         sum(r["clients"] for r in sans["suivi"]["responsables"]))
