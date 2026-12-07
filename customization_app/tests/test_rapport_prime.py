"""Rapport Prime : règles pures (sans base) + concordance avec l'ancien Script Report.

Le Script Report « Prime Jamel » n'existe qu'en base : le test de concordance
est sauté là où il manque. Là où il existe, la page doit lister EXACTEMENT les
mêmes commandes que lui pour chaque vendeur (c'est sur ces listes que les primes
ont été versées) ; la somme des primes doit être la même à 1 millime près.
"""
from __future__ import annotations

import unittest

from customization_app import rapport_prime as RP


class TestRegles(unittest.TestCase):
    def test_trimestre_de(self):
        self.assertEqual(RP.trimestre_de("2026-01-01"), "Q1")
        self.assertEqual(RP.trimestre_de("2026-03-31"), "Q1")
        self.assertEqual(RP.trimestre_de("2026-04-01"), "Q2")
        self.assertEqual(RP.trimestre_de("2026-09-30"), "Q3")
        self.assertEqual(RP.trimestre_de("2026-12-31"), "Q4")

    def test_trimestre_courant_et_periode(self):
        self.assertEqual(RP.trimestre_courant(2026, "2026-09-30"), "Q3")
        self.assertEqual(RP.periode(2026, "2026-09-30"), ("2026-01-01", "2026-09-30"))
        self.assertEqual(RP.periode(2026, "2026-10-01"), ("2026-01-01", "2026-12-31"))
        # Année passée : tout ; année future : rien encore (Q1 sans commandes).
        self.assertEqual(RP.periode(2025, "2026-09-30"), ("2025-01-01", "2025-12-31"))
        self.assertEqual(RP.trimestre_courant(2027, "2026-09-30"), "Q1")

    def test_eligibilite(self):
        self.assertTrue(RP.ligne_eligible("RO domestique avec pompe", "AP-M"))
        # Nom RÉEL du groupe : apostrophe typographique + « œ ». L'ancien rapport
        # comparait à « Main d'oeuvre » et ne l'excluait jamais.
        self.assertFalse(RP.ligne_eligible("Main d’œuvre", "M-I-OD"))
        self.assertFalse(RP.ligne_eligible("Livraison", "F-km"))
        self.assertFalse(RP.ligne_eligible("Divers", "Liv"))
        self.assertFalse(RP.ligne_eligible(None, "A-D"))

    def test_groupes_exclus_existent_en_base(self):
        import frappe
        for g in RP.GROUPES_NON_ELIGIBLES:
            self.assertTrue(frappe.db.exists("Item Group", g), f"groupe introuvable : {g!r}")

    def test_prime_et_reste(self):
        self.assertEqual(RP.prime_de(1000), 20.0)
        self.assertEqual(RP.reste(935.0, 1008.0), -73.0)
        self.assertEqual(RP.reste(2066.667, 1790), 276.667)

    def test_appartient(self):
        self.assertTrue(RP.appartient([], "Jamel Aloui"))
        self.assertTrue(RP.appartient(["Jamel Aloui", "X"], "Jamel Aloui"))
        self.assertFalse(RP.appartient(["Nejib Koubaa"], "Jamel Aloui"))

    def test_synthese_cumuls(self):
        lignes = [
            {"trimestre": "Q1", "prime": 100.0}, {"trimestre": "Q2", "prime": 50.0},
            {"trimestre": "Q3", "prime": 10.0}, {"trimestre": None, "prime": 7.0},
        ]
        versements = [{"trimestre": "Q1", "montant": 60}, {"trimestre": "Q1", "montant": 60},
                      {"trimestre": "Q2", "montant": 20}]
        s = RP._synthese(lignes, versements, "Q2")
        q1, q2, q3, q4 = s["trimestres"]
        self.assertEqual((q1["calcule"], q1["verse"], q1["reste"]), (100.0, 120.0, -20.0))
        self.assertEqual((q2["calcule"], q2["verse"], q2["reste"]), (50.0, 20.0, 30.0))
        self.assertEqual(q2["cumul_reste"], 10.0)
        self.assertFalse(q3["ouvert"])
        self.assertEqual(q3["calcule"], 10.0)  # visible, mais hors cumul « à ce jour »
        self.assertFalse(q4["ouvert"])
        self.assertEqual(s["total_calcule"], 150.0)
        self.assertEqual(s["total_verse"], 140.0)
        self.assertEqual(s["reste"], 10.0)
        self.assertEqual(s["hors_annee"], 7.0)


class TestConcordanceAncienRapport(unittest.TestCase):
    """Même liste de commandes que le Script Report « Prime Jamel », vendeur par vendeur.

    La prime, elle, est INFÉRIEURE ou égale : l'ancien rapport comptait la
    main-d'œuvre et la livraison (voir test_eligibilite)."""

    def test_memes_commandes_et_prime_au_plus_egale(self):
        import frappe
        from frappe.utils import flt, getdate, nowdate

        if not frappe.db.exists("Report", "Prime Jamel"):
            self.skipTest("Script Report « Prime Jamel » absent de ce site")
        from frappe.desk.query_report import run

        annee = getdate(nowdate()).year
        debut, fin = RP.periode(annee)
        for emp in RP._employes_vendeurs(annee)[:4]:
            ancien = run("Prime Jamel", {"annee": str(annee), "employee": emp.name},
                         ignore_prepared_report=True)["result"]
            nouveau = RP._lignes_employe(emp, annee, debut, fin)
            with self.subTest(employe=emp.employee_name):
                self.assertEqual({r["commande"] for r in ancien}, {l["commande"] for l in nouveau})
                self.assertLessEqual(sum(l["prime"] for l in nouveau),
                                     sum(flt(r["Prime"]) for r in ancien) + 0.01)


class TestEcriturePartagee(unittest.TestCase):
    """Une écriture de caisse peut porter plusieurs versements, jusqu'à son montant.
    Tout est annulé par rollback, rien n'est conservé."""

    def setUp(self):
        import frappe
        frappe.db.savepoint("prime_partagee")
        # Une écriture « prime » réelle : c'est sur celles-là que porte la proposition de rattachement.
        self.je = frappe.db.get_value("Journal Entry", {"docstatus": 1, "total_debit": [">", 100],
                                                        "user_remark": ["like", "%prime%"]},
                                      ["name", "total_debit", "posting_date"], as_dict=True)
        self.emp = frappe.db.get_value("Employee", {"status": "Active"}, "name")
        if not self.je or not self.emp:
            self.skipTest("pas d'écriture validée ou d'employé sur ce site")

    def tearDown(self):
        import frappe
        frappe.db.rollback(save_point="prime_partagee")

    def _versement(self, montant):
        import frappe
        return frappe.get_doc({"doctype": "Prime Versee", "employee": self.emp, "annee": 2026,
                               "trimestre": "Q1", "date_versement": "2026-03-31", "montant": montant,
                               "journal_entry": self.je.name}).insert()

    def test_deux_parts_puis_plafond(self):
        import frappe
        from customization_app.customize_erpnext.doctype.prime_versee.prime_versee import deja_rattache
        total = float(self.je.total_debit)
        self._versement(total * 0.4)
        self._versement(total * 0.6)              # la même écriture, deux vendeurs : accepté
        self.assertAlmostEqual(deja_rattache(self.je.name), total, places=2)
        with self.assertRaises(frappe.ValidationError):
            self._versement(1)                     # au-delà du montant de l'écriture : refusé
        # Plus rien à proposer pour cette écriture
        candidates = RP.ecritures_prime_non_rattachees(self.je.posting_date.year)
        self.assertFalse(any(c["name"] == self.je.name for c in candidates))

    def test_reste_declare_autre_prime(self):
        """Écriture qui contient d'autres primes : on ne prend qu'une part et on la solde."""
        import frappe
        total = float(self.je.total_debit)
        doc = self._versement(total * 0.3)
        annee = self.je.posting_date.year
        self.assertTrue(any(c["name"] == self.je.name and abs(c["reste"] - total * 0.7) < 0.01
                            for c in RP.ecritures_prime_non_rattachees(annee)))
        doc.ecriture_soldee = 1
        doc.save()
        self.assertFalse(any(c["name"] == self.je.name for c in RP.ecritures_prime_non_rattachees(annee)))


class TestPdfEmploye(unittest.TestCase):
    """Le PDF d'un vendeur ne contient QUE lui : trimestres, versements, commandes."""

    def test_html_ne_parle_que_de_lui(self):
        d = {
            "employee": "HR-EMP-00002", "employee_name": "Jamel Aloui", "annee": 2026,
            "periode": {"debut": "2026-01-01", "fin": "2026-09-30", "libelle": "3e trimestre"},
            "lignes": [{"commande": "SAL-ORD-2026-00001", "date_commande": "2026-02-01", "date_livraison": "2026-02-03",
                        "trimestre": "Q1", "client": "C1", "client_nom": "Client Un", "ttc": 119.0, "ttc_e": 119.0,
                        "ht": 100.0, "ht_e": 100.0, "prime": 2.0, "type": "E/R"}],
            "versements": [{"date_versement": "2026-04-29", "trimestre": "Q1", "montant": 733.0,
                            "journal_entry": "ACC-JV-2026-00298", "remarque": "1ère tranche", "ecriture_soldee": 1}],
        }
        d.update(RP._synthese(d["lignes"], d["versements"], "Q3"))
        html = RP._html_pdf(d, "TND")
        for attendu in ("Jamel Aloui", "SAL-ORD-2026-00001", "Client Un", "ACC-JV-2026-00298", "(part)",
                        "1er trimestre", "Total à ce jour", "E/R"):
            self.assertIn(attendu, html)
        for exclu in ("Nejib", "Synthèse par employé", "non rattachées", "Rattacher"):
            self.assertNotIn(exclu, html)


class TestModesEtMainOeuvre(unittest.TestCase):
    """Taux configurables, mode par employé, main-d'œuvre partagée entre techniciens."""

    def test_regles_pures(self):
        self.assertEqual(RP.prime_de(1000, 0.03), 30.0)
        self.assertEqual(RP.part_main_oeuvre(300, 3), 100.0)
        self.assertEqual(RP.part_main_oeuvre(300, 0), 300.0)   # jamais de division par zéro
        self.assertTrue(RP.compte_ventes("Ventes") and RP.compte_ventes("Ventes + Main d'œuvre"))
        self.assertFalse(RP.compte_ventes("Main d'œuvre") or RP.compte_ventes("Exclu"))
        self.assertTrue(RP.compte_main_oeuvre("Main d'œuvre") and RP.compte_main_oeuvre("Ventes + Main d'œuvre"))
        self.assertFalse(RP.compte_main_oeuvre("Ventes") or RP.compte_main_oeuvre("Exclu"))

    def test_synthese_additionne_les_deux_sources(self):
        lignes = [{"trimestre": "Q1", "prime": 100.0}]
        taches = [{"trimestre": "Q1", "prime": 40.0}, {"trimestre": "Q2", "prime": 5.0}, {"trimestre": None, "prime": 1.0}]
        s = RP._synthese(lignes, [], "Q2", taches)
        q1, q2 = s["trimestres"][:2]
        self.assertEqual((q1["calcule"], q1["calcule_vente"], q1["calcule_mo"], q1["commandes"], q1["taches"]),
                         (140.0, 100.0, 40.0, 1, 1))
        self.assertEqual((q2["calcule"], q2["calcule_mo"]), (5.0, 5.0))
        self.assertEqual((s["total_calcule"], s["total_vente"], s["total_mo"], s["hors_annee"]), (145.0, 100.0, 45.0, 1.0))

    def test_config_appliquee(self):
        """Un technicien en « Main d'œuvre » n'a que des tâches ; un « Exclu » disparaît ; les taux suivent la config."""
        import frappe
        from frappe.utils import getdate, nowdate
        frappe.db.savepoint("config_prime")
        try:
            annee = getdate(nowdate()).year
            tech = frappe.db.get_value("Tache de travail", {"status": "Completed", "custom_type_dintervention": "Installation",
                                                             "custom_choix_du_staff": ["is", "set"]}, "custom_choix_du_staff")
            vendeur = frappe.db.get_value("Sales Person", {"employee": ["is", "set"], "employee": ["!=", tech or ""]}, "employee")
            if not tech or not vendeur:
                self.skipTest("pas de technicien ou de vendeur sur ce site")
            cfg = frappe.get_doc("Config Prime")
            cfg.taux_vente, cfg.taux_main_oeuvre = 3, 5
            cfg.set("employes", [])
            cfg.append("employes", {"employee": tech, "mode": "Main d'œuvre"})
            cfg.append("employes", {"employee": vendeur, "mode": "Exclu"})
            cfg.save()
            frappe.clear_cache(doctype="Config Prime")

            config = RP._config()
            self.assertEqual((config["taux_vente"], config["taux_mo"]), (0.03, 0.05))
            noms = [e.name for e in RP._employes_vendeurs(annee, config)]
            self.assertIn(tech, noms)
            self.assertNotIn(vendeur, noms)

            debut, fin = RP.periode(annee)
            emp = frappe.db.get_value("Employee", tech, ["name", "employee_name", "user_id"], as_dict=True)
            lignes, taches, mode = RP._calcul_employe(emp, annee, debut, fin, config)
            self.assertEqual(mode, "Main d'œuvre")
            self.assertEqual(lignes, [])
            self.assertTrue(taches)
            t = taches[0]
            self.assertAlmostEqual(t["prime"], 0.05 * t["part"], places=3)
            self.assertAlmostEqual(t["part"], t["ht_mo"] / t["nb_techniciens"], places=2)
        finally:
            frappe.db.rollback(save_point="config_prime")
            frappe.clear_cache(doctype="Config Prime")


class TestCoefficient(unittest.TestCase):
    """Coefficient par employé et par trimestre : prime retenue = brut × coef."""

    def test_regle_pure(self):
        self.assertEqual(RP.applique_coefficient(200, None), 200.0)
        self.assertEqual(RP.applique_coefficient(200, 50), 100.0)
        self.assertEqual(RP.applique_coefficient(200, 0), 0.0)

    def test_synthese_avec_coefficient(self):
        lignes = [{"trimestre": "Q1", "prime": 100.0}, {"trimestre": "Q2", "prime": 80.0}]
        s = RP._synthese(lignes, [{"trimestre": "Q1", "montant": 30}], "Q2",
                         coefs={"Q1": {"coefficient": 50, "remarque": "objectif non atteint"}})
        q1, q2 = s["trimestres"][:2]
        self.assertEqual((q1["brut"], q1["coefficient"], q1["calcule"], q1["reste"]), (100.0, 50.0, 50.0, 20.0))
        self.assertEqual((q2["brut"], q2["coefficient"], q2["calcule"]), (80.0, 100.0, 80.0))
        self.assertEqual((s["total_brut"], s["total_calcule"], s["reste"]), (180.0, 130.0, 100.0))

    def test_enregistrer_puis_retour_a_100(self):
        import frappe
        frappe.db.savepoint("coef")
        try:
            emp = frappe.db.get_value("Employee", {"status": "Active"}, "name")
            nom = RP.enregistrer_coefficient(emp, 2026, "Q1", 50, "essai")
            self.assertTrue(nom)
            self.assertEqual(RP._coefficients(2026)[(emp, "Q1")]["coefficient"], 50.0)
            nom2 = RP.enregistrer_coefficient(emp, 2026, "Q1", 75)     # remplace, pas de doublon
            self.assertEqual(nom2, nom)
            self.assertIsNone(RP.enregistrer_coefficient(emp, 2026, "Q1", 100))  # 100 % sans motif = fiche supprimée
            self.assertNotIn((emp, "Q1"), RP._coefficients(2026))
            with self.assertRaises(frappe.ValidationError):
                RP.enregistrer_coefficient(emp, 2026, "Q1", 150)
        finally:
            frappe.db.rollback(save_point="coef")


class TestAppreciation(unittest.TestCase):
    """Commentaire du responsable sous le trimestre : stockage, PDF en rouge, prompt IA."""

    def test_prompt_garde_le_fond_et_la_langue(self):
        system, user = RP.prompt_appreciation("bon travail mais retards", "Jamel Aloui", "Q1", 2026,
                                              {"brut": 885.6, "coefficient": 100, "commandes": 196, "taches": 0})
        self.assertIn("N'invente aucun chiffre", system)
        self.assertIn("langue du texte", system)
        self.assertIn("bon travail mais retards", user)
        self.assertIn("1er trimestre 2026", user)
        self.assertIn("Jamel Aloui", user)

    def test_pdf_appreciation_en_rouge(self):
        d = {"employee": "E", "employee_name": "Jamel Aloui", "annee": 2026,
             "periode": {"debut": "2026-01-01", "fin": "2026-09-30", "libelle": "3e trimestre"},
             "lignes": [], "versements": []}
        d.update(RP._synthese([{"trimestre": "Q1", "prime": 10.0}], [], "Q3",
                              coefs={"Q1": {"coefficient": 100, "appreciation": "Très bon trimestre, à confirmer."}}))
        html = RP._html_pdf(d, "TND")
        self.assertIn("Appréciation 1er trimestre : Très bon trimestre, à confirmer.", html)
        self.assertIn("color:#b02a37", html)

    def test_enregistrer_appreciation(self):
        import frappe
        frappe.db.savepoint("appr")
        try:
            emp = frappe.db.get_value("Employee", {"status": "Active"}, "name")
            nom = RP.enregistrer_appreciation(emp, 2026, "Q2", "  Bon travail.  ")
            self.assertTrue(nom)
            fiche = RP._coefficients(2026)[(emp, "Q2")]
            self.assertEqual((fiche["coefficient"], fiche["appreciation"]), (100.0, "Bon travail."))
            # Le coefficient à 100 % ne supprime pas la fiche tant qu'il y a une appréciation.
            self.assertEqual(RP.enregistrer_coefficient(emp, 2026, "Q2", 100), nom)
            # Vider l'appréciation, coefficient 100 %, sans motif : fiche supprimée.
            self.assertIsNone(RP.enregistrer_appreciation(emp, 2026, "Q2", ""))
            self.assertNotIn((emp, "Q2"), RP._coefficients(2026))
        finally:
            frappe.db.rollback(save_point="appr")


class TestQuiVoitQuoi(unittest.TestCase):
    """Onglet « Primes » du Suivi d'activité : la direction voit tout, l'employé listé voit SA prime
    en lecture seule, les autres ne voient rien."""

    def test_regle_pure(self):
        modes = {"E1": "Ventes", "E2": "Main d'œuvre", "E3": "Ventes + Main d'œuvre", "E4": "Exclu"}
        for employe in ("E1", "E2", "E3"):
            self.assertTrue(RP.a_une_prime(employe, modes))
        self.assertFalse(RP.a_une_prime("E4", modes))        # exclu
        self.assertFalse(RP.a_une_prime("E9", modes))        # absent de la liste : rien, même si le calcul par défaut le compte
        self.assertFalse(RP.a_une_prime(None, modes))        # compte sans fiche Employé

    def test_le_raccourci_quitte_la_banque(self):
        from customization_app.patches import ensure_raccourci_rapport_prime as P
        blocs = [{"id": "a", "type": "header", "data": {"text": "Banque"}},
                 {"id": "b", "type": "shortcut", "data": {"shortcut_name": "Rapport Prime"}},
                 {"id": "c", "type": "shortcut", "data": {"shortcut_name": "Reglages"}}]
        self.assertEqual([b["id"] for b in P.sans_le_raccourci(blocs)], ["a", "c"])
        self.assertEqual(P.sans_le_raccourci(P.sans_le_raccourci(blocs)), P.sans_le_raccourci(blocs))

    def test_un_employe_ne_voit_que_sa_prime(self):
        import frappe
        from frappe.utils import getdate, nowdate
        annee = getdate(nowdate()).year
        employes = [e for e in frappe.get_all("Employee", filters={"status": "Active", "user_id": ["is", "set"]},
                                              fields=["name", "user_id"])
                    if frappe.db.exists("User", {"name": e.user_id, "enabled": 1}) and not RP.voit_tout(e.user_id)]
        if len(employes) < 2:
            self.skipTest("il faut deux employés hors direction sur ce site")
        moi, autre = employes[0], employes[1]
        frappe.db.savepoint("qui_voit_quoi")
        try:
            cfg = frappe.get_doc("Config Prime")
            cfg.set("employes", [])
            cfg.append("employes", {"employee": moi.name, "mode": "Ventes"})
            cfg.append("employes", {"employee": autre.name, "mode": "Exclu"})
            cfg.save()
            frappe.clear_cache(doctype="Config Prime")

            frappe.set_user(moi.user_id)
            self.assertEqual(RP.acces(), {"global": False, "employee": moi.name})
            d = RP.get_data(annee, autre.name)               # il demande la prime d'un autre : il reçoit la sienne
            self.assertFalse(d["global"])
            self.assertEqual([s["employee"] for s in d["synthese"]], [moi.name])
            self.assertEqual(d["detail"]["employee"], moi.name)
            self.assertEqual([e["employee"] for e in d["employes"]], [moi.name])
            self.assertFalse(d["peut_modifier"])
            self.assertEqual(d["ecritures_candidates"], [])
            self.assertEqual(RP._employe_autorise(autre.name), moi.name)     # le PDF suit la même règle
            for ecrire in (lambda: RP.enregistrer_coefficient(moi.name, annee, "Q1", 50),
                           lambda: RP.enregistrer_versement(moi.name, annee, "Q1", 10),
                           lambda: RP.enregistrer_appreciation(moi.name, annee, "Q1", "bravo"),
                           lambda: RP.supprimer_versement("PV-inexistant")):
                self.assertRaises(frappe.PermissionError, ecrire)

            frappe.set_user(autre.user_id)                   # exclu : ni onglet, ni chiffres
            self.assertEqual(RP.acces(), {"global": False, "employee": None})
            self.assertRaises(frappe.PermissionError, RP.get_data, annee)
            self.assertRaises(frappe.PermissionError, RP.telecharger_pdf, annee, moi.name)

            frappe.set_user("Administrator")                 # la direction : tout le monde, et les boutons
            self.assertEqual(RP.acces(), {"global": True, "employee": None})
            d = RP.get_data(annee, moi.name)
            self.assertTrue(d["global"])
            self.assertEqual(d["detail"]["employee"], moi.name)
            self.assertIn(moi.name, [s["employee"] for s in d["synthese"]])
        finally:
            frappe.set_user("Administrator")
            frappe.db.rollback(save_point="qui_voit_quoi")
            frappe.clear_cache(doctype="Config Prime")


class TestNouvellesReglesPures(unittest.TestCase):
    """Règles du 07/12/2026 : nouveau client pro, prime annuelle par paliers, retours — sans base."""

    def test_premiere_annee_d_un_client(self):
        from frappe.utils import getdate
        d = RP.depart_premiere_annee
        # Premier achat : nouveau ce jour-là et pendant 12 mois, plus après.
        self.assertEqual(d(["2027-02-10"], "2027-02-10"), getdate("2027-02-10"))
        self.assertEqual(d(["2027-02-10", "2027-06-01"], "2027-06-01"), getdate("2027-02-10"))
        self.assertEqual(d(["2027-02-10", "2028-02-09"], "2028-02-09"), getdate("2027-02-10"))   # 364 jours
        self.assertIsNone(d(["2027-02-10", "2028-02-10"], "2028-02-10"))                          # 365 : l'année est finie
        # Ancien client qui achète régulièrement : jamais nouveau.
        self.assertIsNone(d(["2024-01-05", "2024-09-01", "2025-06-01", "2026-03-01", "2027-01-15"], "2027-01-15"))
        # Ancien client revenu après PLUS d'un an sans achat : nouveau à son retour, pour 12 mois.
        dates = ["2024-01-05", "2026-03-01", "2026-08-01", "2027-04-01"]
        self.assertEqual(d(dates, "2026-03-01"), getdate("2026-03-01"))
        self.assertEqual(d(dates, "2026-08-01"), getdate("2026-03-01"))
        self.assertIsNone(d(dates, "2027-04-01"))                 # 13 mois après son retour, sans silence d'un an
        # Un an pile sans achat n'en fait pas un nouveau client (il faut PLUS d'un an).
        self.assertIsNone(d(["2025-01-10", "2026-01-10", "2026-01-11"], "2026-01-11"))
        # Les achats d'après le jour étudié ne comptent pas ; aucune livraison connue = premier achat.
        self.assertEqual(d(["2027-05-01", "2027-09-01"], "2027-05-01"), getdate("2027-05-01"))
        self.assertEqual(d([], "2027-05-01"), getdate("2027-05-01"))

    def test_regles_actives(self):
        self.assertFalse(RP.regles_actives("2027-03-01", None))
        self.assertFalse(RP.regles_actives("2026-12-31", "2027-01-01"))
        self.assertTrue(RP.regles_actives("2027-01-01", "2027-01-01"))

    def test_paliers_sur_tout_le_total(self):
        paliers = [(500000, 0.75), (400000, 0.25), (450000, 0.5)]          # ordre quelconque
        self.assertIsNone(RP.palier_atteint(399999.999, paliers))
        self.assertEqual(RP.prime_annuelle(399999.999, paliers), 0.0)
        self.assertEqual(RP.palier_atteint(400000, paliers), (400000, 0.25))
        self.assertEqual(RP.prime_annuelle(400000, paliers), 1000.0)       # 0,25 % de TOUT le total
        self.assertEqual(RP.prime_annuelle(480000, paliers), 2400.0)       # 0,5 % de 480 000, pas des 30 000 au-dessus
        self.assertEqual(RP.prime_annuelle(600000, paliers), 4500.0)
        self.assertEqual(RP.prochain_palier(100, paliers), (400000, 0.25))
        self.assertEqual(RP.prochain_palier(460000, paliers), (500000, 0.75))
        self.assertIsNone(RP.prochain_palier(500000, paliers))
        self.assertEqual(RP.prime_annuelle(1000, []), 0.0)

    def test_prime_annuelle_d_un_employe(self):
        lignes = [{"trimestre": "Q1", "ht_e": 300000.0}, {"trimestre": "Q3", "ht_e": 150000.0},
                  {"trimestre": "Q3", "ht_e": -20000.0, "retour": "DN-R"},        # retour déduit de la base
                  {"trimestre": None, "ht_e": 90000.0}]                           # hors année : ne compte pas
        config = {"depuis": "2027-01-01", "paliers": {"E1": {2026: [(400000, 0.25), (450000, 0.5)],
                                                               2028: [(600000, 1.0)]}}}
        a = RP._annuelle("E1", 2027, lignes, config)
        self.assertEqual((a["total_ht"], a["seuil"], a["taux"], a["montant"]), (430000.0, 400000, 0.25, 1075.0))
        self.assertEqual(a["prochain"], {"seuil": 450000, "taux": 0.5, "manque": 20000.0, "montant": 2250.0})
        self.assertEqual([p["atteint"] for p in a["paliers"]], [True, False])
        self.assertIsNone(RP._annuelle("E2", 2027, lignes, config))               # pas de palier pour lui
        # Elle ne dépend pas de la date des nouvelles règles : elle vaut dès l'année de son barème (2026).
        self.assertEqual(RP._annuelle("E1", 2026, lignes, config)["montant"], 1075.0)
        self.assertEqual(RP._annuelle("E1", 2026, lignes, {**config, "depuis": None})["montant"], 1075.0)
        self.assertIsNone(RP._annuelle("E1", 2025, lignes, config))               # année d'avant le premier barème
        self.assertIsNone(RP._annuelle("E1", 2028, lignes, config)["seuil"])      # 2028 : nouveau barème, pas atteint
        self.assertEqual(RP._annuelle("E1", 2029, lignes, config)["prochain"]["seuil"], 600000)

    def test_bareme_en_vigueur_selon_l_annee(self):
        par_annee = {2026: [(450000, 0.5), (400000, 0.25)], 2028: [(600000, 1.0)]}
        self.assertEqual(RP.paliers_de_l_annee(par_annee, 2025), [])
        self.assertEqual(RP.paliers_de_l_annee(par_annee, 2026), [(400000, 0.25), (450000, 0.5)])
        self.assertEqual(RP.paliers_de_l_annee(par_annee, 2027), [(400000, 0.25), (450000, 0.5)])   # reconduit
        self.assertEqual(RP.paliers_de_l_annee(par_annee, 2028), [(600000, 1.0)])
        self.assertEqual(RP.paliers_de_l_annee({}, 2026), [])

    def test_synthese_prime_annuelle_au_4e_trimestre_hors_coefficient(self):
        lignes = [{"trimestre": "Q1", "prime": 100.0}, {"trimestre": "Q4", "prime": 40.0},
                  {"trimestre": "Q4", "prime": -10.0, "retour": "DN-R"}]
        annuelle = {"montant": 500.0}
        s = RP._synthese(lignes, [], "Q4", coefs={"Q4": {"coefficient": 50}}, annuelle=annuelle)
        q4 = s["trimestres"][3]
        self.assertEqual((q4["brut"], q4["calcule"], q4["annuelle"], q4["commandes"]), (30.0, 515.0, 500.0, 1))
        self.assertEqual((s["total_calcule"], s["total_annuelle"]), (615.0, 500.0))
        # Tant que le 4e trimestre n'est pas ouvert, la prime annuelle se montre mais ne se doit pas.
        s = RP._synthese(lignes, [], "Q3", annuelle=annuelle)
        self.assertEqual((s["total_calcule"], s["total_annuelle"], s["annuelle"]), (100.0, 0.0, annuelle))
        # Sans prime annuelle : rien ne change.
        s = RP._synthese(lignes, [], "Q4")
        self.assertEqual((s["total_calcule"], s["total_annuelle"], s["annuelle"]), (130.0, 0.0, None))

    def test_pdf_dit_les_nouvelles_regles(self):
        from frappe.utils import escape_html, format_date
        regles = {"depuis": "2027-01-01", "taux_nouveau": 0.03, "groupes": ["Technicien", "Quincaillerie"]}
        phrase = RP._phrase_regles_pdf(regles, escape_html, format_date)
        self.assertIn("3 % pour un nouveau client pro (Technicien, Quincaillerie)", phrase)
        self.assertEqual(RP._phrase_regles_pdf({"depuis": None}, escape_html, format_date), "")
        self.assertIn("Retour", RP._type_pdf({"retour": "DN-R", "type": "Retour"}, escape_html))
        self.assertIn("Nouveau pro 3 %", RP._type_pdf({"type": "", "nouveau_depuis": "2027-02-01", "taux": 0.03}, escape_html))
        self.assertEqual(RP._type_pdf({"type": ""}, escape_html), "")


class TestNouvellesReglesSurLeSite(unittest.TestCase):
    """Sur les vraies commandes d'un vendeur, réglage changé puis annulé (rien n'est conservé)."""

    def setUp(self):
        import frappe
        from frappe.utils import getdate, nowdate
        frappe.set_user("Administrator")
        self.annee = getdate(nowdate()).year
        self.debut, self.fin = RP.periode(self.annee)
        self.emp = None
        for e in RP._employes_vendeurs(self.annee):
            if len(RP._lignes_employe(e, self.annee, self.debut, self.fin)) >= 20:
                self.emp = e
                break
        if not self.emp:
            self.skipTest("pas de vendeur avec des commandes livrées cette année sur ce site")
        frappe.db.savepoint("nouvelles_regles")

    def tearDown(self):
        import frappe
        frappe.db.rollback(save_point="nouvelles_regles")
        frappe.clear_cache(doctype="Config Prime")

    def _regler(self, depuis, paliers=()):
        import frappe
        cfg = frappe.get_doc("Config Prime")
        cfg.taux_vente, cfg.taux_nouveau_client, cfg.date_nouvelles_regles = 2, 3, depuis
        cfg.set("employes", [{"employee": self.emp.name, "mode": "Ventes"}])
        cfg.set("groupes_nouveau_client", [{"customer_group": g} for g in RP.GROUPES_PROS_DEFAUT
                                           if frappe.db.exists("Customer Group", g)])
        cfg.set("paliers", [{"employee": self.emp.name, "annee": self.annee, "seuil": s, "taux": t} for s, t in paliers])
        cfg.save()
        frappe.clear_cache(doctype="Config Prime")
        return RP._config()

    def test_sans_date_rien_ne_change(self):
        avant = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02)
        config = self._regler(None)
        self.assertIsNone(config["depuis"])
        apres, _taches, _mode = RP._calcul_employe(self.emp, self.annee, self.debut, self.fin, config)
        self.assertEqual([(l["commande"], l["prime"]) for l in apres], [(l["commande"], l["prime"]) for l in avant])
        self.assertFalse([l for l in apres if l.get("retour") or l.get("nouveau_depuis")])
        self.assertIsNone(RP._annuelle(self.emp.name, self.annee, apres, config))      # aucun palier saisi

    def test_prime_annuelle_sans_les_autres_regles(self):
        """Sa décision : les paliers comptent dès cette année, alors que le taux nouveau client et
        les retours ne commencent que l'an prochain."""
        avant = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02)
        total = sum(l["ht_e"] for l in avant if l["trimestre"])
        config = self._regler(f"{self.annee + 1}-01-01", paliers=[(max(total / 2, 1), 0.25)])
        lignes, _taches, _mode = RP._calcul_employe(self.emp, self.annee, self.debut, self.fin, config)
        self.assertEqual([(l["commande"], l["prime"]) for l in lignes], [(l["commande"], l["prime"]) for l in avant])
        d = RP.get_data(self.annee, self.emp.name)["detail"]
        self.assertAlmostEqual(d["annuelle"]["montant"], total * 0.25 / 100, places=2)
        self.assertEqual(d["trimestres"][3]["annuelle"], d["annuelle"]["montant"])
        self.assertIsNone(RP.get_data(self.annee - 1, self.emp.name)["detail"]["annuelle"])   # pas l'année d'avant

    def test_nouveau_client_pro_retours_et_paliers(self):
        import frappe
        from frappe.utils import flt
        avant = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02)
        total_avant = sum(l["ht_e"] for l in avant if l["trimestre"])
        config = self._regler(f"{self.annee}-01-01", paliers=[(max(total_avant / 2, 1), 0.25), (total_avant * 10 + 1, 1)])
        lignes, _taches, _mode = RP._calcul_employe(self.emp, self.annee, self.debut, self.fin, config)
        ventes = [l for l in lignes if not l.get("retour")]
        retours = [l for l in lignes if l.get("retour")]
        # Les commandes d'avant sont toujours là (une commande fermée par son retour revient, avec sa ligne de retour).
        self.assertTrue({l["commande"] for l in avant} <= {l["commande"] for l in ventes})
        self.assertTrue({l["commande"] for l in ventes} - {l["commande"] for l in avant} <= {l["commande"] for l in retours})
        # Nouveau client pro : seulement des clients des groupes choisis, à 3 % ; les autres à 2 %.
        groupes = dict(frappe.get_all("Customer", filters={"name": ["in", list({l["client"] for l in lignes})]},
                                      fields=["name", "customer_group"], as_list=True))
        for l in lignes:
            with self.subTest(commande=l["commande"], retour=l.get("retour")):
                if l["nouveau_depuis"]:
                    self.assertIn(groupes.get(l["client"]), config["groupes_nouveau"])
                    self.assertEqual(l["taux"], 0.03)
                else:
                    self.assertEqual(l["taux"], 0.02)
                self.assertAlmostEqual(l["prime"], l["taux"] * l["ht_e"], places=6)
        # Un retour : montant négatif, dans le trimestre du retour.
        for r in retours:
            self.assertLess(r["ht_e"], 0)
            self.assertEqual(r["type"], "Retour")
        # Prime annuelle : premier palier atteint, sur tout le total (retours déduits).
        a = RP._annuelle(self.emp.name, self.annee, lignes, config)
        total = sum(l["ht_e"] for l in lignes if l["trimestre"])
        self.assertAlmostEqual(a["total_ht"], total, places=2)
        self.assertAlmostEqual(a["montant"], flt(total * 0.25 / 100, 3), places=3)
        self.assertEqual(a["prochain"]["taux"], 1)
        # L'écran : la prime annuelle est dans le détail, et dans le 4e trimestre seulement.
        d = RP.get_data(self.annee, self.emp.name)
        self.assertEqual(d["regles"]["depuis"], f"{self.annee}-01-01")
        self.assertEqual(d["detail"]["annuelle"]["montant"], a["montant"])
        self.assertEqual([t["annuelle"] for t in d["detail"]["trimestres"]][:3], [0.0, 0.0, 0.0])
        self.assertEqual(d["detail"]["trimestres"][3]["annuelle"], a["montant"])
        if d["detail"]["trimestres"][3]["ouvert"]:
            self.assertIn("dont prime annuelle", RP._html_pdf(RP._detail_employe(self.annee, self.emp.name), "TND"))

    def test_valeurs_de_depart_posees_une_seule_fois(self):
        import frappe
        cfg = frappe.get_doc("Config Prime")
        cfg.defauts_poses, cfg.date_nouvelles_regles, cfg.taux_nouveau_client = 0, None, 0
        cfg.set("groupes_nouveau_client", [])
        cfg.save()
        RP.poser_defauts()
        cfg = frappe.get_doc("Config Prime")
        self.assertEqual((str(cfg.date_nouvelles_regles), cfg.taux_nouveau_client, cfg.defauts_poses),
                         (RP.DATE_REGLES_DEFAUT, RP.TAUX_NOUVEAU_DEFAUT, 1))
        self.assertTrue(cfg.groupes_nouveau_client)
        cfg.taux_nouveau_client, cfg.date_nouvelles_regles = 4, None      # la direction change d'avis…
        cfg.save()
        RP.poser_defauts()                                                # … un nouveau migrate n'y touche pas
        cfg = frappe.get_doc("Config Prime")
        self.assertEqual((cfg.date_nouvelles_regles, cfg.taux_nouveau_client), (None, 4))
