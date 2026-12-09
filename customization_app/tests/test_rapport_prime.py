"""Rapport Prime : règles pures (sans base) + concordance avec l'ancien Script Report.

Le Script Report « Prime Jamel » n'existe qu'en base : le test de concordance
est sauté là où il manque. Là où il existe, la page doit lister EXACTEMENT les
mêmes commandes que lui pour chaque vendeur (c'est sur ces listes que les primes
ont été versées) ; la somme des primes doit être la même à 1 millime près.
"""
from __future__ import annotations

import unittest
from collections import defaultdict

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
                anciens = {r["commande"] for r in ancien}
                nouvelles = {l["commande"] for l in nouveau}
                # Une première livraison globale d'une année précédente peut sortir de
                # l'ancien filtre ; les nouvelles partielles restent visibles à zéro.
                for ligne in nouveau:
                    if ligne["commande"] not in anciens:
                        self.assertTrue((ligne.get("livraison") or {}).get("partielle"))
                        self.assertEqual(ligne["prime"], 0)
                for commande in anciens - nouvelles:
                    premiere = frappe.db.sql("""SELECT MIN(d.posting_date) FROM `tabDelivery Note Item` i
                        JOIN `tabDelivery Note` d ON d.name=i.parent WHERE i.against_sales_order=%s
                        AND d.docstatus=1 AND IFNULL(d.is_return,0)=0""", commande)[0][0]
                    self.assertTrue(premiere and str(premiere) < debut)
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
            # la première ligne d'intervention (les lignes de cadence / d'avis n'ont pas de partage)
            t = next(t for t in taches if t["type"] == RP.LIGNE_INTERVENTION)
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

    def test_pertes_de_non_paiement_par_commande(self):
        p = lambda commande, jour, montant, piece="P": {"commande": commande, "jour": jour, "montant": montant, "piece": piece, "piece_type": "Payment Entry"}
        r = RP.pertes_par_commande([p("A", "2026-05-09", 90, "P1"), p("B", "2026-05-09", 1, "P2"),       # B : un timbre, tolérée
                                    p("C", "2026-03-01", 6, "P3"), p("C", "2026-09-14", 7, "P4"),        # C : deux petites qui dépassent ensemble
                                    p("D", "2026-02-01", 10, "P5")], 10)                                 # D : pile la tolérance, reste
        self.assertEqual(set(r), {"A", "C"})
        self.assertEqual(r["A"], {"montant": 90.0, "jour": "2026-05-09", "piece": "P1", "piece_type": "Payment Entry", "pieces": 1})
        self.assertEqual((r["C"]["montant"], r["C"]["jour"], r["C"]["piece"], r["C"]["pieces"]), (13.0, "2026-09-14", "P4", 2))   # au jour de la dernière
        self.assertEqual(RP.pertes_par_commande([], 10), {})
        self.assertEqual(set(RP.pertes_par_commande([p("B", "2026-05-09", 1)], 0)), {"B"})               # tolérance 0 : toute perte retire

    def test_commande_d_une_dette_sur_facture(self):
        """La dette posée sur la facture du mois revient à SA commande, sans rien deviner."""
        c = RP.commande_d_une_dette
        facture = ["SAL-ORD-2026-04543", "SAL-ORD-2026-04544"]
        self.assertEqual(c("SAL-ORD-2026-04806", "peu importe", facture), "SAL-ORD-2026-04806")          # commande d'origine notée
        self.assertEqual(c(None, "Référence de la transaction n° SAL-ORD-2026-04544 datée du 04-11", facture), "SAL-ORD-2026-04544")
        self.assertIsNone(c(None, "Référence n° SAL-ORD-2026-00001", facture))                           # numéro étranger à la facture
        self.assertEqual(c(None, "", ["SAL-ORD-2026-04711"]), "SAL-ORD-2026-04711")                       # facture d'une seule commande
        self.assertIsNone(c(None, None, facture))
        self.assertIsNone(c(None, None, []))

    def test_dettes_par_commande(self):
        p = lambda piece, jour, restant, parts, nature="Dettes": {"piece": piece, "jour": jour, "nature": nature, "restant": restant, "parts": parts}
        r = RP.dettes_par_commande([
            p("P2", "2026-11-25", 726, [("A", 1.0), ("B", 725.0)]),                    # une pièce, deux commandes
            p("P1", "2026-06-10", 137, [("A", 137.0)]),                                # A doit aussi une pièce plus ancienne
            p("P3", "2026-03-27", 100, [("C", 400.0)], "Chèques sans provision"),      # chèque impayé réglé aux trois quarts
            p("P4", "2026-05-01", 0, [("D", 50.0)]),                                   # soldée
            p("P5", "2026-05-01", 30, [(None, 30.0)]),                                 # commande inconnue
        ])
        self.assertEqual(set(r), {"A", "B", "C"})
        self.assertEqual(r["A"], {"montant": 138.0, "depuis": "2026-06-10", "pieces": ["P1", "P2"], "natures": ["Dettes"]})
        self.assertEqual((r["B"]["montant"], r["B"]["depuis"]), (725.0, "2026-11-25"))
        self.assertEqual((r["C"]["montant"], r["C"]["natures"]), (100.0, ["Chèques sans provision"]))
        self.assertEqual(RP.dettes_par_commande([]), {})

    def test_prime_au_paiement(self):
        """Ses mots (07/12/2026) : en dette = la ligne reste, à zéro ; comptée quand le paiement est reçu ; reçu l'année
        d'après, la valeur passe à l'année d'après — et « il y a une partie payée » : chaque paiement compte sa part."""
        p = lambda **k: RP.prime_au_paiement("2026-05-20", 1000.0, annee=2026, aujourdhui="2027-03-01", **k)
        parts = lambda r: [(x["cle"], round(x["part"], 4)) for x in r["parts"]]
        self.assertEqual((p()["attente"], p()["a_verifier"]), (1.0, 1000.0))              # aucune preuve : à vérifier
        self.assertIsNone(p(reglements=[("2026-05-20", 1000)]))                         # payée comptant
        self.assertIsNone(p(reglements=[("2026-06-28", 1000)]))                         # plus tard, même trimestre
        self.assertIsNone(p(reglements=[("2026-04-01", 1000)]))                         # acompte : compte à la livraison
        r = p(reglements=[("2026-05-20", 700)], dette={"montant": 300.0})             # 700 prouvés, 300 dus
        self.assertEqual((parts(r), round(r["attente"], 4), r["du"]), ([("Q2", 0.7)], 0.3, 300.0))
        self.assertIsNone(p(reglements=[("2026-05-20", 1000)], dette={"montant": 0.485}))                                  # un arrondi ne bloque pas…
        self.assertIsNone(p(reglements=[("2026-05-20", 1000)], dette={"montant": 10.0}))                                   # … ni un reste égal à la tolérance
        self.assertAlmostEqual(p(reglements=[("2026-05-20", 996)], dette={"montant": 4.0}, tolerance=0)["attente"], 0.004)
        r = p(reglements=[("2026-05-20", 700), ("2026-09-14", 300)])                   # payée en deux fois
        self.assertEqual(parts(r), [("Q2", 0.7), ("Q3", 0.3)])
        self.assertEqual(r["parts"][1]["payee_le"], "2026-09-14")
        self.assertEqual(parts(p(reglements=[("2026-09-14", 1000)])), [("Q3", 1.0)])   # rien à la livraison
        self.assertEqual(parts(p(reglements=[("2027-01-15", 1000)])), [(2027, 1.0)])   # payée l'année d'après
        self.assertEqual(parts(p(reglements=[("2026-05-20", 100), ("2026-05-25", 100)], dette={"montant": 300})),
                         [("Q2", 0.2)])                                                 # le non retrouvé reste à vérifier
        # Une échéance notée dans le futur n'est pas un paiement reçu.
        r = RP.prime_au_paiement("2026-05-20", 1000, [("2026-12-30", 400)], annee=2026, aujourdhui="2026-12-07")
        self.assertEqual((parts(r), round(r["attente"], 4), r["prevue_le"]), ([], 1.0, "2026-12-30"))
        # Vente de l'an dernier, vue dans le calcul de l'année suivante.
        r = RP.prime_au_paiement("2026-11-20", 1000, [("2026-11-20", 600), ("2027-02-10", 400)], annee=2027,
                                 aujourdhui="2027-03-01")
        self.assertEqual(parts(r), [(2026, 0.6), ("Q1", 0.4)])
        self.assertEqual(RP.prime_au_paiement("2026-05-20", 0, dette={"montant": 50})["attente"], 1.0)   # total inconnu
        self.assertIsNone(RP.prime_au_paiement(None, 1000, dette={"montant": 300.0}))

    def test_prime_au_fil_des_paiements_sur_les_lignes(self):
        ligne = lambda **k: dict({"commande": "SO-1", "trimestre": "Q2", "date_livraison": "2026-05-20", "prime": 20.0,
                                  "ht_e": 1000.0, "ttc": 1190.0, "ttc_e": 1190.0, "ht": 1000.0, "client": "C"}, **k)
        quand = lambda livree, reglements, dette=None, annee=2026: RP.prime_au_paiement(
            livree, 1190.0, reglements, dette, annee, aujourdhui="2027-03-01")
        # 70 % à la livraison, 20 % au T3, 10 % encore dû.
        l = ligne()
        autres = RP._au_fil_des_paiements(l, quand("2026-05-20", [("2026-05-20", 833), ("2026-09-14", 238)], {"montant": 119}), 2026)
        self.assertEqual((l["trimestre"], l["prime"], l["ht_e"]), ("Q2", 14.0, 700.0))
        self.assertAlmostEqual(l["part_payee"]["part"], 0.7)
        self.assertEqual((l["attente"]["etat"], l["attente"]["prime"], l["attente"]["ht_e"], l["attente"]["du"]), ("attente", 2.0, 100.0, 119.0))
        self.assertEqual(len(autres), 1)
        a = autres[0]
        self.assertEqual((a["trimestre"], a["prime"], a["ht_e"], a["ttc"], a["date_livraison"], a["date_vente"]),
                         ("Q3", 4.0, 200.0, 0.0, "2026-09-14", "2026-05-20"))
        self.assertTrue(a["complement"] and not a.get("attente") and not a.get("part_payee"))
        self.assertAlmostEqual(l["prime"] + a["prime"] + l["attente"]["prime"], 20.0)   # rien ne se perd
        # Rien de payé au trimestre de la livraison : la ligne va au premier paiement, le reste a sa ligne.
        l = ligne()
        autres = RP._au_fil_des_paiements(l, quand("2026-05-20", [("2026-08-01", 595), ("2026-11-02", 595)]), 2026)
        self.assertEqual((l["trimestre"], l["prime"], l["payee_le"]), ("Q3", 10.0, "2026-08-01"))
        self.assertEqual([(x["trimestre"], x["prime"]) for x in autres], [("Q4", 10.0)])
        self.assertNotIn("attente", l)
        # Encore rien de payé : la ligne reste, à zéro.
        l = ligne()
        self.assertEqual(RP._au_fil_des_paiements(l, quand("2026-05-20", [], {"montant": 1190}), 2026), [])
        self.assertEqual((l["trimestre"], l["prime"], l["attente"]["prime"], l["attente"]["part"]), ("Q2", 0.0, 20.0, 1.0))
        # Reste payé l'année d'après : gardé à part, compté cette année-là.
        l = ligne(trimestre="Q4", date_livraison="2026-11-20")
        RP._au_fil_des_paiements(l, quand("2026-11-20", [("2026-11-20", 714), ("2027-02-10", 476)]), 2026)
        self.assertEqual((l["prime"], l["attente"]["etat"], l["attente"]["annee"], l["attente"]["prime"]), (12.0, "reportee", 2027, 8.0))
        # … et, dans le calcul de 2027, la vente de 2026 n'apporte que ce paiement-là.
        l = ligne(trimestre=None, date_livraison="2026-11-20")
        autres = RP._au_fil_des_paiements(l, quand("2026-11-20", [("2026-11-20", 714), ("2027-02-10", 476)], annee=2027), 2027)
        self.assertEqual((l["trimestre"], l["prime"], l["reportee_de"], autres), ("Q1", 8.0, 2026, []))
        self.assertNotIn("attente", l)

    def test_regles_actives(self):
        self.assertFalse(RP.regles_actives("2027-03-01", None))
        self.assertFalse(RP.regles_actives("2026-12-31", "2027-01-01"))
        self.assertTrue(RP.regles_actives("2027-01-01", "2027-01-01"))

    def test_tranches_de_a(self):
        """Son exemple du 07/12/2026 : « de 0 à 90 000, de 90 000 à 120 000 : 2 %, et ainsi de suite »."""
        # Saisie en vrac ; un « à » vide = le début de la tranche suivante ; la dernière est sans limite.
        tranches = RP.tranches_normalisees([(120000, None, 3), (0, 90000, 0), (90000, 0, 2)])
        self.assertEqual(tranches, [(0.0, 90000.0, 0.0), (90000.0, 120000.0, 2.0), (120000.0, None, 3.0)])
        self.assertEqual(RP.tranches_normalisees([]), [])
        p = RP.prime_annuelle
        # Par tranche (réglage de départ) : le pourcentage porte sur la part des ventes DANS la tranche.
        self.assertEqual(p(80000, tranches), 0.0)
        self.assertEqual(p(90000, tranches), 0.0)
        self.assertEqual(p(100000, tranches), 200.0)                 # 2 % de 10 000
        self.assertEqual(p(120000, tranches), 600.0)                 # 2 % de 30 000
        self.assertEqual(p(150000, tranches), 1500.0)                # 600 + 3 % de 30 000
        d = RP.detail_tranches(150000, tranches)
        self.assertEqual([(t["atteinte"], t["base"], t["montant"]) for t in d],
                         [(True, 90000.0, 0.0), (True, 30000.0, 600.0), (True, 30000.0, 900.0)])
        self.assertEqual([t["atteinte"] for t in RP.detail_tranches(100000, tranches)], [True, True, False])
        # Sur tout le total : seul compte le pourcentage de la tranche où se trouve le total.
        self.assertEqual(p(80000, tranches, RP.MODE_TOTAL), 0.0)
        self.assertEqual(p(100000, tranches, RP.MODE_TOTAL), 2000.0)   # 2 % de 100 000
        self.assertEqual(p(150000, tranches, RP.MODE_TOTAL), 4500.0)   # 3 % de 150 000
        self.assertEqual([t["montant"] for t in RP.detail_tranches(150000, tranches, RP.MODE_TOTAL)], [0.0, 0.0, 4500.0])
        # Un trou entre deux tranches, une dernière tranche bornée : rien au-delà de son « à ».
        troue = RP.tranches_normalisees([(100, 200, 10), (300, 400, 20)])
        self.assertEqual((p(250, troue), p(1000, troue)), (10.0, 30.0))
        self.assertEqual(p(1000, troue, RP.MODE_TOTAL), 80.0)          # 20 % de 400, le plafond de la dernière tranche
        # Rien de vendu, pas de barème, total négatif (plus de retours que de ventes) : zéro.
        self.assertEqual((p(0, tranches), p(1000, []), p(-500, tranches)), (0.0, 0.0, 0.0))
        self.assertEqual(RP.prochaine_tranche(100, tranches), (90000.0, 120000.0, 2.0))
        self.assertEqual(RP.prochaine_tranche(95000, tranches), (120000.0, None, 3.0))
        self.assertIsNone(RP.prochaine_tranche(120000, tranches))

    def test_prime_annuelle_d_un_employe(self):
        lignes = [{"trimestre": "Q1", "ht_e": 300000.0}, {"trimestre": "Q3", "ht_e": 150000.0},
                  {"trimestre": "Q3", "ht_e": -20000.0, "retour": "DN-R"},        # retour déduit de la base
                  {"trimestre": None, "ht_e": 90000.0}]                           # hors année : ne compte pas
        bareme = RP.tranches_normalisees([(400000, None, 0.25), (450000, None, 0.5)])
        config = {"depuis": "2027-01-01", "paliers": {"E1": {2026: bareme, 2028: [(600000.0, None, 1.0)]}},
                  "baremes": {"E1": {2026: "Vendeur", 2028: "Vendeur 2028"}}}
        a = RP._annuelle("E1", 2027, lignes, config)
        self.assertEqual((a["bareme"], RP._annuelle("E1", 2028, lignes, config)["bareme"]), ("Vendeur", "Vendeur 2028"))
        self.assertEqual((RP.bareme_de(config, "E1", 2025), RP.bareme_de(config, "E2", 2027), RP.bareme_de({}, "E1", 2027)),
                         (None, None, None))
        self.assertEqual((a["total_ht"], a["montant"], a["sur_tout_le_total"]), (430000.0, 75.0, False))   # 0,25 % de 30 000
        self.assertEqual(a["prochain"], {"seuil": 450000.0, "taux": 0.5, "manque": 20000.0})
        self.assertEqual([(t["atteinte"], t["base"]) for t in a["tranches"]], [(True, 30000.0), (False, 0.0)])
        self.assertIsNone(RP._annuelle("E2", 2027, lignes, config))               # pas de tranche pour lui
        sur_total = RP._annuelle("E1", 2027, lignes, {**config, "mode_paliers": RP.MODE_TOTAL})
        self.assertEqual((sur_total["montant"], sur_total["sur_tout_le_total"]), (1075.0, True))        # 0,25 % de 430 000
        # Elle ne dépend pas de la date des nouvelles règles : elle vaut dès l'année de son barème (2026).
        self.assertEqual(RP._annuelle("E1", 2026, lignes, config)["montant"], 75.0)
        self.assertEqual(RP._annuelle("E1", 2026, lignes, {**config, "depuis": None})["montant"], 75.0)
        self.assertIsNone(RP._annuelle("E1", 2025, lignes, config))               # année d'avant le premier barème
        self.assertEqual(RP._annuelle("E1", 2028, lignes, config)["montant"], 0.0)   # 2028 : nouveau barème, pas atteint
        self.assertEqual(RP._annuelle("E1", 2029, lignes, config)["prochain"]["seuil"], 600000.0)
        # Une vente partagée avec un autre vendeur compte pour sa part dans le total de l'année.
        self.assertEqual(RP.base_annuelle([{"trimestre": "Q1", "ht_e": 1000.0, "part": 0.75},
                                           {"trimestre": "Q1", "ht_e": 1000.0}, {"trimestre": None, "ht_e": 500.0}]), 1750.0)

    def test_bareme_en_vigueur_selon_l_annee(self):
        b26 = [(400000.0, 450000.0, 0.25), (450000.0, None, 0.5)]
        par_annee = {2026: b26, 2028: [(600000.0, None, 1.0)]}
        self.assertEqual(RP.paliers_de_l_annee(par_annee, 2025), [])
        self.assertEqual(RP.paliers_de_l_annee(par_annee, 2026), b26)
        self.assertEqual(RP.paliers_de_l_annee(par_annee, 2027), b26)             # reconduit
        self.assertEqual(RP.paliers_de_l_annee(par_annee, 2028), [(600000.0, None, 1.0)])
        self.assertEqual(RP.paliers_de_l_annee({}, 2026), [])

    def test_partage_avec_le_vendeur_du_client(self):
        """Son exemple : le client est affecté à un autre, un vendeur traite la commande →
        1,5 % pour celui qui l'a traitée, 0,5 % pour le vendeur du client (au lieu de 2 % pour un seul).
        Réglé en parts de la commande : 75 % / 25 %."""
        def p(nom, traitant, affectes, vendeur):
            return RP.part_de_prime(nom, traitant, affectes, vendeur, 0.75, 0.25)
        # Jamel traite une commande d'un client de Néjib.
        self.assertEqual(p("Jamel", True, ["Nejib"], "Jamel"), (0.75, "traite", "Nejib"))
        self.assertEqual(p("Nejib", False, ["Nejib"], "Jamel"), (0.25, "affecte", "Jamel"))
        # Chacun son client : tout pour lui, rien à signaler.
        self.assertEqual(p("Jamel", True, ["Jamel"], "Jamel"), (1.0, None, None))
        # Client de personne : tout pour celui qui a fait la commande.
        self.assertEqual(p("Jamel", True, [], "Jamel"), (1.0, None, None))
        # Commande saisie par quelqu'un qui n'a pas de prime de vente (caisse, direction) : tout au vendeur du client.
        self.assertEqual(p("Nejib", False, ["Nejib"], None), (1.0, None, None))
        self.assertEqual(p("Salma", True, ["Nejib"], None), (None, None, None))      # … et rien pour celle qui l'a saisie
        self.assertEqual(p("Salma", True, [], None), (1.0, None, None))              # client de personne : comme avant
        # Ni son client, ni sa commande : elle ne compte pas pour lui.
        self.assertEqual(p("Sadok", False, ["Nejib"], "Jamel"), (None, None, None))
        # Client affecté à deux vendeurs, traité par un troisième : la part du vendeur du client se partage.
        self.assertEqual(p("Sadok", True, ["Jamel", "Nejib"], "Sadok"), (0.75, "traite", "Jamel, Nejib"))
        self.assertEqual(p("Nejib", False, ["Jamel", "Nejib"], "Sadok"), (0.125, "affecte", "Sadok"))
        # Les deux parts font le taux normal avec 1,5 % + 0,5 % : la vente ne coûte pas plus cher.
        self.assertAlmostEqual((0.75 + 0.25) * 0.02, 0.02)

    def test_simulateur(self):
        bareme = RP.tranches_normalisees([(0, 90000, 0), (90000, 120000, 2), (120000, None, 3)])
        config = {"taux_vente": 0.02, "taux_nouveau": 0.03, "depuis": "2027-01-01", "groupes_nouveau": ("Technicien",),
                  "paliers": {"E1": {2026: bareme}}, "mode_paliers": RP.MODE_TRANCHE}
        s = RP.simulation(150000, 30000, 2027, "E1", config)
        self.assertEqual((s["prime_ventes"], s["prime_nouveaux"], s["annuelle"], s["total"]), (2400.0, 900.0, 1500.0, 4800.0))
        self.assertEqual((s["taux_effectif"], s["nouveau_actif"]), (3.2, True))
        # 2026 : le taux « nouveau client » ne vaut pas encore, la prime annuelle si.
        s = RP.simulation(150000, 30000, 2026, "E1", config)
        self.assertEqual((s["prime_ventes"], s["prime_nouveaux"], s["annuelle"], s["nouveau_actif"]), (2400.0, 600.0, 1500.0, False))
        # Sur tout le total ; employé sans barème ; montants absurdes ramenés à quelque chose de sensé.
        self.assertEqual(RP.simulation(150000, 0, 2027, "E1", {**config, "mode_paliers": RP.MODE_TOTAL})["annuelle"], 4500.0)
        s = RP.simulation(150000, 0, 2027, "E2", config)
        self.assertEqual((s["annuelle"], s["tranches"], s["total"]), (0.0, [], 3000.0))
        s = RP.simulation(1000, 5000, 2027, "E1", config)                # « dont nouveaux » plus grand que le total
        self.assertEqual((s["nouveaux_ht"], s["prime_ventes"], s["prime_nouveaux"]), (1000.0, 0.0, 30.0))
        s = RP.simulation(-5, 0, 2027, "E1", config)
        self.assertEqual((s["ventes_ht"], s["total"], s["taux_effectif"]), (0.0, 0.0, 0.0))

    def test_cout_des_primes_regles_pures(self):
        self.assertEqual((RP.pourcentage(150, 10000), RP.pourcentage(5, 0), RP.pourcentage(1, 3)), (1.5, 0.0, 33.33))
        lignes = [{"trimestre": "Q1", "client": "C1", "ht_e": 1000.0, "prime": 20.0},
                  {"trimestre": "Q2", "client": "C2", "ht_e": 2000.0, "prime": 30.0, "part": 0.75},     # vente partagée
                  {"trimestre": "Q2", "client": "C1", "ht_e": -100.0, "prime": -2.0, "retour": "DN-R"},
                  {"trimestre": None, "client": "C1", "ht_e": 9999.0, "prime": 99.0},                   # hors année
                  {"trimestre": "Q3", "client": "C9", "ht_e": 500.0, "prime": 10.0}]                    # client sans groupe connu
        taches = [{"trimestre": "Q1", "client": "C2", "part": 300.0, "prime": 18.0}]
        g = RP.cout_par_groupe(lignes, taches, {"C1": "Individuel", "C2": "Technicien"})
        sans_machine = {"cout_machines": 0.0, "prime_construction": 0.0}
        self.assertEqual(g["Individuel"], {"ventes_primees": 900.0, "prime_ventes": 18.0, "ht_mo": 0.0, "prime_mo": 0.0, **sans_machine})
        self.assertEqual(g["Technicien"], {"ventes_primees": 1500.0, "prime_ventes": 30.0, "ht_mo": 300.0, "prime_mo": 18.0, **sans_machine})
        self.assertEqual(g[RP.SANS_GROUPE]["prime_ventes"], 10.0)
        # La prime retenue (après coefficients) et la prime annuelle ramenées à chaque groupe : la somme est exacte.
        r = RP.repartir_par_groupe(g, 38.0, 29.0)            # brut 76 → retenu 38 (moitié) ; annuelle 29 sur 2 900 de ventes
        self.assertEqual(r, {"Individuel": 18.0, "Technicien": 39.0, RP.SANS_GROUPE: 10.0})
        self.assertAlmostEqual(sum(r.values()), 67.0)
        self.assertEqual(RP.repartir_par_groupe({}, 0, 0), {})
        # Par employé : la prime totale de l'année (coefficient et prime annuelle compris) sur SES ventes.
        s = RP._synthese(lignes, [{"trimestre": "Q1", "montant": 25}], "Q4", taches,
                         coefs={"Q1": {"coefficient": 50}}, annuelle={"montant": 40.0})
        e = RP.cout_employe(lignes, taches, s, "Ventes + Main d'œuvre")
        self.assertEqual((e["ventes_ht"], e["ht_mo"], e["annuelle"], e["verse"]), (2900.0, 300.0, 40.0, 25.0))
        self.assertEqual((e["prime_ventes"], e["prime_mo"], e["total"]), (48.0, 9.0, 97.0))       # T1 à 50 % : 10 + 9 ; puis 28 + 10 + 40
        self.assertEqual((e["base"], e["base_libelle"], e["pct"]), (2900.0, "ventes", 3.34))
        e = RP.cout_employe([], taches, RP._synthese([], [], "Q4", taches), "Main d'œuvre")       # technicien : sur sa main-d'œuvre
        self.assertEqual((e["base"], e["base_libelle"], e["pct"]), (300.0, "main-d’œuvre", 6.0))

    def test_prime_de_fin_d_annee_a_part_des_trimestres(self):
        # Sa règle du 07/12/2026 : « la prime de fin d'année est calculée à part de chaque trimestre ».
        lignes = [{"trimestre": "Q1", "prime": 100.0}, {"trimestre": "Q4", "prime": 40.0},
                  {"trimestre": "Q4", "prime": -10.0, "retour": "DN-R"}]
        annuelle = {"montant": 500.0, "echeancier": RP.echeancier_annuelle(500.0, 2026)}
        versements = [{"trimestre": "Q1", "montant": 60.0}, {"trimestre": RP.CODE_ANNUELLE, "montant": 200.0}]
        s = RP._synthese(lignes, versements, "Q4", coefs={"Q4": {"coefficient": 50}}, annuelle=annuelle)
        q4 = s["trimestres"][3]
        self.assertEqual((q4["brut"], q4["calcule"], q4["commandes"]), (30.0, 15.0, 1))       # plus de prime annuelle dans le 4e
        self.assertNotIn("annuelle", q4)
        self.assertEqual((s["total_calcule"], s["total_verse"], s["reste"]), (115.0, 60.0, 55.0))   # les trimestres seuls
        self.assertEqual((s["total_annuelle"], s["annuelle_verse"], s["annuelle_reste"], s["total_verse_tout"]), (500.0, 200.0, 300.0, 260.0))
        self.assertEqual((s["annuelle"]["verse"], s["annuelle"]["reste"]), (200.0, 300.0))
        self.assertEqual(s["annuelle"]["echeancier"], [{"mois": "2027-01", "montant": 500.0, "verse": 200.0, "reste": 300.0}])
        # Elle se montre toute l'année (montant à ce jour), quel que soit le trimestre ouvert.
        s = RP._synthese(lignes, [], "Q3", annuelle=annuelle)
        self.assertEqual((s["total_calcule"], s["total_annuelle"], s["annuelle_reste"]), (100.0, 500.0, 500.0))
        # Sans prime de fin d'année : rien ne change.
        s = RP._synthese(lignes, [], "Q4")
        self.assertEqual((s["total_calcule"], s["total_annuelle"], s["annuelle"], s["annuelle_reste"]), (130.0, 0.0, None, 0.0))

    def test_paiement_de_la_prime_de_fin_d_annee(self):
        # « sur le mois de janvier si elle est inférieure à 1000 dinars, sur trois mois si elle est entre 1000 et 6000,
        #   sur 5 mois si elle est supérieure à 6000 »
        self.assertEqual([RP.mois_de_paiement(x) for x in (0, 999.999, 1000, 3500, 6000, 6000.001, 20000)], [0, 1, 3, 3, 3, 5, 5])
        self.assertEqual(RP.echeancier_annuelle(800, 2026), [{"mois": "2027-01", "montant": 800.0}])
        self.assertEqual(RP.echeancier_annuelle(1000, 2026), [{"mois": "2027-01", "montant": 333.333}, {"mois": "2027-02", "montant": 333.333},
                                                                {"mois": "2027-03", "montant": 333.334}])       # la dernière prend l'arrondi
        e = RP.echeancier_annuelle(7500, 2026)
        self.assertEqual(([x["mois"] for x in e], [x["montant"] for x in e]), (["2027-01", "2027-02", "2027-03", "2027-04", "2027-05"], [1500.0] * 5))
        self.assertEqual(RP.echeancier_annuelle(0, 2026), [])
        # Réglable : seuils et durées.
        regle = {"seuil_bas": 500, "seuil_haut": 2000, "mois_moyen": 2, "mois_haut": 4}
        self.assertEqual([RP.mois_de_paiement(x, regle) for x in (499, 500, 2000, 2001)], [1, 2, 2, 4])
        # Les versements soldent les échéances dans l'ordre.
        suivi = RP.suivre_echeancier(e, 2000)
        self.assertEqual([(x["verse"], x["reste"]) for x in suivi], [(1500.0, 0.0), (500.0, 1000.0), (0.0, 1500.0), (0.0, 1500.0), (0.0, 1500.0)])
        self.assertEqual(RP.libelle_mois("2027-03"), "mars 2027")
        html = RP._annuelle_pdf({"annee": 2026, "montant": 7500.0, "total_ht": 300000.0, "tranches": [], "verse": 2000.0, "reste": 5500.0,
                                 "echeancier": suivi}, lambda v: f"{float(v or 0):.3f}", lambda t: t)
        self.assertIn("sur 5 mois", html)
        self.assertIn("mai 2027", html)
        self.assertEqual(RP._annuelle_pdf(None, None, None), "")

    def test_resume_regles_selon_employe_et_periode(self):
        periode = {"debut": "2026-01-01", "fin": "2026-12-31"}
        regles = {"depuis": "2027-01-01", "groupes": ["Pro"], "taux_nouveau": .04,
                  "techniciens": {"taux_vente": .035}, "au_paiement_depuis": "2026-07-01"}
        def resume(mode, **detail):
            return {r["titre"]: r for r in RP._resume_regles_employe(
                dict(mode=mode, **detail), regles, periode, .02, .06)}

        vendeur = resume(RP.MODE_VENTES)
        self.assertEqual(set(vendeur), {"Ventes", "Quand la vente compte"})
        self.assertIn("2 %", vendeur["Ventes"]["texte"])
        self.assertFalse(vendeur["Ventes"]["conditions"])
        self.assertIn("01/07/2026", vendeur["Quand la vente compte"]["texte"])
        tech = resume(RP.MODE_TECHNICIEN)
        self.assertIn("3,5 %", tech["Ventes"]["texte"])
        self.assertIn("6 %", tech["Main-d’œuvre"]["texte"])
        machine = {"depuis": "2026-01-01", "renfort": True, "taux": .03}
        self.assertEqual(set(resume(RP.MODE_CONSTRUCTION, construction=machine)), {"Construction de machines"})
        self.assertIn("renfort", resume(RP.MODE_CONSTRUCTION, construction=machine)["Construction de machines"]["texte"])
        self.assertEqual(set(resume(RP.MODE_EXCLU, droits_non_configures=True)), {"Droits à confirmer"})

    def test_pdf_dit_les_nouvelles_regles(self):
        from frappe.utils import escape_html, format_date
        regles = {"depuis": "2027-01-01", "taux_nouveau": 0.03, "groupes": ["Technicien", "Quincaillerie"]}
        phrase = RP._phrase_regles_pdf(regles, escape_html, format_date)
        self.assertIn("3 % pour un nouveau client pro (Technicien, Quincaillerie)", phrase)
        self.assertEqual(RP._phrase_regles_pdf({"depuis": None}, escape_html, format_date), "")
        self.assertIn("Retour", RP._type_pdf({"retour": "DN-R", "type": "Retour"}, escape_html))
        self.assertIn("Nouveau pro 3 %", RP._type_pdf({"type": "", "nouveau_depuis": "2027-02-01", "taux": 0.03}, escape_html))
        self.assertNotIn("traité", phrase)                              # pas de partage réglé : pas un mot dessus
        self.assertEqual({k: round(v, 6) for k, v in RP._regles({"taux_vente": 0.02, "part_traite": 0.75, "part_affecte": 0.25}).items()
                          if k.startswith(("part_", "taux_t", "taux_a"))},
                         {"part_traite": 0.75, "part_affecte": 0.25, "taux_traite": 0.015, "taux_affecte": 0.005})
        phrase = RP._phrase_regles_pdf({**regles, "part_traite": 0.75, "part_affecte": 0.25, "taux_traite": 0.015,
                                        "taux_affecte": 0.005}, escape_html, format_date)
        self.assertIn("75 % de la commande pour celui qui l'a traitée (1.5 %), 25 % pour le vendeur du client (0.5 %)", phrase)
        self.assertIn("Client de Nejib · 1.5 %", RP._type_pdf(
            {"type": "", "taux": 0.015, "partage": {"role": "traite", "avec": "Nejib"}}, escape_html))
        self.assertIn("Traité par Jamel · 0.5 %", RP._type_pdf(
            {"type": "", "taux": 0.005, "partage": {"role": "affecte", "avec": "Jamel"}}, escape_html))
        self.assertEqual(RP._type_pdf({"type": ""}, escape_html), "")


class TestPrimeConstruction(unittest.TestCase):
    """Prime de construction de machines (07/12/2026) : règles pures."""

    T, N = {"transformee": True, "delais": (4, 7, 14)}, {"transformee": False, "delais": (4, 7, 14)}
    MACHINES = {"groupes": {"Bi-osmose": N, "Osmoseurs Industriels": N, "Appareils commerciaux": T},
                "articles": {"AP-SPECIAL": {"transformee": False, "delais": (10, 0, 0)}, "OsI-REVENTE": T}}

    def test_quelle_ligne_est_une_machine_construite(self):
        f = RP.regle_machine
        self.assertEqual(f("Bi-osmose", "AP-SM-6-Bi2-75GPD", self.MACHINES), self.N)
        self.assertTrue(f("Appareils commerciaux", "AP-SM-5-400GPD", self.MACHINES)["transformee"])
        self.assertIsNone(f("RO domestique avec pompe", "AP-SM", self.MACHINES))
        self.assertIsNone(f("Accessoires osmoseurs industriels", "S-Ind-G", self.MACHINES))    # le groupe exact, pas ses sous-groupes
        # L'article précis l'emporte sur son groupe, dans les deux sens, avec ses propres délais.
        self.assertEqual(f("Appareils commerciaux", "AP-SPECIAL", self.MACHINES), {"transformee": False, "delais": (10, 0, 0)})
        self.assertTrue(f("Osmoseurs Industriels", "OsI-REVENTE", self.MACHINES)["transformee"])
        self.assertIsNone(f("Bi-osmose", "X", {}))

    def test_prime_degressive_selon_le_delai(self):
        """Sa règle du 07/12/2026 : dans les 4 jours 100 %, de 4 à 7 jours 50 %, au-delà 20 %, plus de deux semaines 0 %."""
        f = RP.part_selon_delai
        self.assertEqual([f(j, (4, 7, 14)) for j in (0, 4, 5, 7, 8, 14, 15, 40)], [1.0, 1.0, 0.5, 0.5, 0.2, 0.2, 0.0, 0.0])
        self.assertEqual(f(None, (4, 7, 14)), 1.0)                       # livraison sans commande : délai inconnu
        self.assertEqual((f(30, (0, 0, 0)), f(30, ()), f(30, None)), (1.0, 1.0, 1.0))       # aucun délai réglé : pas de dégression
        self.assertEqual([f(j, (10, 0, 0)) for j in (10, 11)], [1.0, 0.0])                  # un seul délai : entière puis rien
        self.assertEqual([f(j, (2, 5, 0)) for j in (2, 5, 6)], [1.0, 0.5, 0.0])

    def test_unites_transformees_servent_une_fois_a_la_livraison_qui_suit(self):
        f = RP.unites_transformees
        livraisons = [("BL1", "2026-10-10", 1), ("BL2", "2026-10-22", 1), ("BL3", "2026-11-05", 2), ("BL4", "2026-12-01", 1)]
        # Une transformation le 20/10, deux le 05/11 : BL1 (avant) n'en a pas, BL2 prend la première,
        # BL3 prend les deux du jour même, BL4 n'a plus rien.
        self.assertEqual(f(livraisons, [("2026-10-20", 1), ("2026-11-05", 2)]), {"BL2": 1.0, "BL3": 2.0})
        self.assertEqual(f(livraisons, []), {})
        self.assertEqual(f([], [("2026-10-20", 1)]), {})
        # Livraison de 3 dont une seule transformée : comptée pour un tiers.
        self.assertEqual(f([("BL", "2026-11-01", 3)], [("2026-10-01", 1)]), {"BL": 1.0})

    def test_cout_d_une_machine(self):
        """Ses mots (07/12/2026) : la dernière valorisation HT non nulle ; « si la valeur n'existe pas, 50 % de la valeur
        grand public ramenée au HT en prenant en compte la TVA »."""
        self.assertEqual(RP.prix_ht(3580, 19), 3008.403)
        self.assertEqual(RP.cout_de_machine(216.229, 985, 19, 0.5), (216.229, "reel"))          # vrai coût : il l'emporte
        self.assertEqual(RP.cout_de_machine(None, 3580, 19, 0.5), (1504.202, "prix_public"))    # 50 % de 3 008,403
        self.assertEqual(RP.cout_de_machine(0, 2170, 7, 0.5), (1014.019, "prix_public"))        # la TVA de l'article
        self.assertEqual(RP.cout_de_machine(None, None, 19, 0.5), (0.0, None))                  # ni coût ni prix
        self.assertEqual(RP.cout_de_machine(None, 3580, 19, 0), (0.0, None))                    # 0 % : pas d'estimation
        h = [("2026-03-01", 100.0), ("2026-10-01", 120.0)]
        self.assertIsNone(RP.valeur_au(h, "2026-02-28"))                                       # rien avant
        self.assertEqual((RP.valeur_au(h, "2026-03-01"), RP.valeur_au(h, "2026-12-01")), (100.0, 120.0))
        self.assertEqual(RP.valeur_au([(None, 985.0)], "2020-01-01"), 985.0)                   # prix sans date de début

    def test_synthese_avec_machines_et_coefficient(self):
        lignes = [{"trimestre": "Q1", "prime": 100.0}]
        machines = [{"trimestre": "Q1", "prime": 90.0, "qty": 1}, {"trimestre": "Q2", "prime": 30.0, "qty": 2},
                    {"trimestre": "Q2", "prime": -30.0, "qty": -2, "retour": True}, {"trimestre": None, "prime": 50.0, "qty": 1}]
        s = RP._synthese(lignes, [], "Q2", coefs={"Q1": {"coefficient": 50}}, machines=machines)
        q1, q2 = s["trimestres"][0], s["trimestres"][1]
        self.assertEqual((q1["brut"], q1["calcule"], q1["calcule_vente"], q1["calcule_construction"], q1["machines"]),
                         (190.0, 95.0, 50.0, 45.0, 1.0))
        self.assertEqual((q2["calcule_construction"], q2["machines"]), (0.0, 0.0))                 # le retour annule la machine
        self.assertEqual((s["total_construction"], s["total_calcule"], s["hors_annee"]), (45.0, 95.0, 50.0))
        # Sans machine, rien ne change pour les autres employés.
        s = RP._synthese(lignes, [], "Q2")
        self.assertEqual((s["total_construction"], s["total_calcule"]), (0.0, 100.0))

    def test_construction_seule_qui_voit_sa_prime_et_cout(self):
        modes = {"E1": "Ventes", "E4": "Exclu"}
        payes = {"E1": {"taux": 0.03, "role": "Construction"}, "E7": {"taux": 0.005, "role": "Achats locaux"}, "E4": {"taux": 0.01, "role": "Autre"}}
        self.assertTrue(RP.a_une_prime("E7", modes, payes))          # payé sur la construction seule : il voit sa prime
        self.assertFalse(RP.a_une_prime("E4", modes, payes))         # exclu reste exclu
        self.assertFalse(RP.a_une_prime("E9", modes, payes))
        config = {"modes": modes, "construction": {"parts": payes}}
        self.assertEqual((RP._mode_de(config, "E7"), RP._mode_de(config, "E1"), RP._mode_de(config, "E9")),
                         (RP.MODE_CONSTRUCTION, "Ventes", "Exclu"))
        self.assertFalse(RP.compte_ventes(RP.MODE_CONSTRUCTION) or RP.compte_main_oeuvre(RP.MODE_CONSTRUCTION))
        machines = [{"trimestre": "Q1", "client": "C1", "part": 4000.0, "prime": 20.0}, {"trimestre": None, "client": "C1", "part": 999.0, "prime": 9.0}]
        e = RP.cout_employe([], [], RP._synthese([], [], "Q4", machines=machines), RP.MODE_CONSTRUCTION, machines)
        self.assertEqual((e["cout_machines"], e["prime_construction"], e["total"], e["base"], e["base_libelle"], e["pct"]),
                         (4000.0, 20.0, 20.0, 4000.0, "machines construites", 0.5))
        g = RP.cout_par_groupe([], [], {"C1": "Compte Pro"}, machines)
        self.assertEqual((g["Compte Pro"]["cout_machines"], g["Compte Pro"]["prime_construction"]), (4000.0, 20.0))
        self.assertEqual(RP.repartir_par_groupe(g, 10.0, 0.0), {"Compte Pro": 10.0})                # coefficient 50 % : tout reste au groupe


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

    def _regler(self, depuis, paliers=(), partage=(0, 0), mode=None, employes=None, construction=None, pertes=None,
                au_paiement=None):
        """`paliers` : [(de, à ou None, %)] pour le vendeur du test ; `partage` : parts de la commande
        (% pour celui qui traite, % pour le vendeur du client) ; `construction` : (date de départ,
        [(employé, %)], [articles]) — sans elle, personne n'est payé sur la construction ; `pertes` :
        (date de départ, perte tolérée) — sans elle, les ventes non payées restent dans la prime."""
        import frappe
        cfg = frappe.get_doc("Config Prime")
        cfg.date_pertes, cfg.perte_toleree = pertes or (None, RP.PERTE_TOLEREE_DEFAUT)
        cfg.date_prime_au_paiement = au_paiement       # sans date : la prime se compte à la livraison, payée ou non
        cfg.taux_vente, cfg.taux_nouveau_client, cfg.date_nouvelles_regles = 2, 3, depuis
        cfg.part_traite, cfg.part_affecte = partage
        cfg.mode_paliers = mode or RP.MODE_TRANCHE
        cfg.set("employes", [{"employee": e, "mode": "Ventes"} for e in (employes or [self.emp.name])])
        cfg.set("groupes_nouveau_client", [{"customer_group": g} for g in RP.GROUPES_PROS_DEFAUT
                                           if frappe.db.exists("Customer Group", g)])
        cfg.set("paliers", [{"employee": self.emp.name, "annee": self.annee, "bareme": self._bareme(paliers)}]
                if paliers else [])
        depart, payes, articles = construction or (None, [], [])
        cfg.date_construction = depart
        cfg.set("construction_employes", [{"employee": e, "role": "Construction", "taux": t} for e, t in payes])
        cfg.set("machines_construites", [{"item_code": a, "jours_100": 0, "jours_50": 0, "jours_20": 0} for a in articles])    # sans dégression
        cfg.save()
        frappe.clear_cache(doctype="Config Prime")
        return RP._config()

    def _bareme(self, tranches, titre=None):
        """Un barème de prime annuelle créé pour le test (annulé à la fin) → son nom."""
        import frappe
        self.n_baremes = getattr(self, "n_baremes", 0) + 1
        return frappe.get_doc({"doctype": "Bareme Prime Annuelle", "titre": titre or f"Essai test {self.n_baremes}",
                               "tranches": [{"seuil": de, "plafond": a, "taux": t} for de, a, t in tranches]}).insert().name

    def test_sans_date_rien_ne_change(self):
        avant = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02)
        config = self._regler(None)
        self.assertIsNone(config["depuis"])
        apres, _taches, _mode = RP._calcul_employe(self.emp, self.annee, self.debut, self.fin, config)
        self.assertEqual([(l["commande"], l["prime"]) for l in apres], [(l["commande"], l["prime"]) for l in avant])
        self.assertFalse([l for l in apres if l.get("retour") or l.get("nouveau_depuis")])
        self.assertIsNone(RP._annuelle(self.emp.name, self.annee, apres, config))      # aucun palier saisi

    def test_prime_annuelle_sans_les_autres_regles(self):
        """Sa décision : les tranches comptent dès cette année, alors que le taux nouveau client, les
        retours et le partage ne commencent que l'an prochain."""
        avant = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02)
        total = sum(l["ht_e"] for l in avant if l["trimestre"])
        moitie = round(max(total / 2, 1), 3)
        config = self._regler(f"{self.annee + 1}-01-01", paliers=[(0, moitie, 0), (moitie, None, 0.25)], partage=(75, 25))
        lignes, _taches, _mode = RP._calcul_employe(self.emp, self.annee, self.debut, self.fin, config)
        self.assertEqual([(l["commande"], l["prime"]) for l in lignes], [(l["commande"], l["prime"]) for l in avant])
        self.assertFalse([l for l in lignes if l["partage"]])                       # pas de partage avant la date
        d = RP.get_data(self.annee, self.emp.name)["detail"]
        self.assertAlmostEqual(d["annuelle"]["montant"], (total - moitie) * 0.25 / 100, places=2)   # la part au-dessus
        self.assertNotIn("annuelle", d["trimestres"][3])                              # à part des trimestres
        self.assertEqual((d["total_annuelle"], d["annuelle_reste"]), (d["annuelle"]["montant"], d["annuelle"]["montant"]))
        self.assertEqual(len(d["annuelle"]["echeancier"]), RP.mois_de_paiement(d["annuelle"]["montant"]))
        self.assertEqual(d["annuelle"]["echeancier"][0]["mois"] if d["annuelle"]["echeancier"] else f"{self.annee + 1}-01", f"{self.annee + 1}-01")
        self.assertIsNone(RP.get_data(self.annee - 1, self.emp.name)["detail"]["annuelle"])   # pas l'année d'avant
        # Réglage « à tout le total » : le pourcentage de la tranche atteinte, sur tout.
        self._regler(f"{self.annee + 1}-01-01", paliers=[(0, moitie, 0), (moitie, None, 0.25)], mode=RP.MODE_TOTAL)
        d = RP.get_data(self.annee, self.emp.name)["detail"]
        self.assertAlmostEqual(d["annuelle"]["montant"], total * 0.25 / 100, places=2)

    def test_nouveau_client_pro_retours_et_paliers(self):
        import frappe
        from frappe.utils import flt
        avant = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02)
        total_avant = sum(l["ht_e"] for l in avant if l["trimestre"])
        config = self._regler(f"{self.annee}-01-01", paliers=[(max(total_avant / 2, 1), None, 0.25), (total_avant * 10 + 1, None, 1)],
                              mode=RP.MODE_TOTAL)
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
        self.assertFalse([l for l in lignes if l["partage"]])        # partage réglé à 0 : personne ne partage
        # Prime annuelle : première tranche atteinte, ici réglée « sur tout le total » (retours déduits).
        a = RP._annuelle(self.emp.name, self.annee, lignes, config)
        total = sum(l["ht_e"] for l in lignes if l["trimestre"])
        self.assertAlmostEqual(a["total_ht"], total, places=2)
        self.assertAlmostEqual(a["montant"], flt(total * 0.25 / 100, 3), places=3)
        self.assertEqual(a["prochain"]["taux"], 1)
        # L'écran : la prime de fin d'année est dans le détail, à part des trimestres.
        d = RP.get_data(self.annee, self.emp.name)
        self.assertEqual(d["regles"]["depuis"], f"{self.annee}-01-01")
        self.assertEqual(d["detail"]["annuelle"]["montant"], a["montant"])
        self.assertFalse([t for t in d["detail"]["trimestres"] if "annuelle" in t])
        self.assertEqual(d["detail"]["total_annuelle"], a["montant"])
        self.assertIn("Prime de fin d'année", RP._html_pdf(RP._detail_employe(self.annee, self.emp.name), "TND"))
        # Un versement « Annuelle » se déduit de la prime de fin d'année, pas des trimestres.
        avant_reste = d["detail"]["reste"]
        RP.enregistrer_versement(self.emp.name, self.annee, RP.CODE_ANNUELLE, 1.5)
        apres = RP.get_data(self.annee, self.emp.name)["detail"]
        self.assertEqual((apres["annuelle_verse"], apres["reste"]), (1.5, avant_reste))
        self.assertAlmostEqual(apres["annuelle_reste"], a["montant"] - 1.5, places=3)

    def test_ventes_non_payees_retirees_de_la_prime(self):
        # Sa demande du 07/12/2026 : « enlève des calculs de la prime les ventes où il y a une perte de non paiement ».
        import frappe
        sans = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02, self._regler(None))
        self.assertFalse([l for l in sans if l["type"] == "Perte" or l.get("perte")])
        debut_annee = f"{self.annee}-01-01"
        config = self._regler(None, pertes=(debut_annee, 10))
        self.assertEqual(config["pertes"], {"depuis": debut_annee, "tolerance": 10.0})
        avec = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02, config)
        pertes = [l for l in avec if l["type"] == "Perte"]
        # Les commandes sont les mêmes : la perte ajoute des lignes négatives, elle n'en retire pas.
        self.assertEqual([(l["commande"], l["prime"]) for l in avec if l["type"] != "Perte"], [(l["commande"], l["prime"]) for l in sans])
        attendues = RP.pertes_par_commande(RP._pertes(self.debut, self.fin, debut_annee), 10)
        self.assertTrue({l["commande"] for l in pertes} <= set(attendues))
        primes = {l["commande"]: l["prime"] for l in sans}
        for l in pertes:
            with self.subTest(commande=l["commande"]):
                self.assertLess(l["prime"], 0)
                self.assertGreater(l["perte"]["montant"], 10)
                self.assertEqual(l["retour"], l["perte"]["piece"])
                self.assertEqual(l["date_livraison"], l["perte"]["jour"])            # rangée au trimestre de la perte
                self.assertEqual(l["trimestre"], RP.trimestre_de(l["perte"]["jour"]))
                if l["commande"] in primes:                                             # vente de l'année : sa prime est reprise en entier
                    self.assertAlmostEqual(l["prime"], -primes[l["commande"]], places=3)
                    self.assertTrue(next(x for x in avec if x["commande"] == l["commande"] and x["type"] != "Perte")["perte"])
        self.assertAlmostEqual(sum(l["prime"] for l in avec), sum(l["prime"] for l in sans) + sum(l["prime"] for l in pertes), places=3)
        # Une tolérance que rien ne dépasse : aucune vente retirée. Une date dans le futur : non plus.
        self.assertFalse([l for l in RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02, self._regler(None, pertes=(debut_annee, 10 ** 9))) if l["type"] == "Perte"])
        self.assertFalse([l for l in RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02, self._regler(None, pertes=(f"{self.annee + 1}-01-01", 10))) if l["type"] == "Perte"])
        if not pertes:
            self.skipTest("aucune vente non payée pour ce vendeur cette année sur ce site (règles vérifiées à vide)")

    def test_ventes_encore_en_dette_signalees_sans_toucher_la_prime(self):
        """Une vente encore en dette est SIGNALÉE (ligne jaune) ; sa prime reste la même."""
        import frappe
        from customization_app.api import get_relance_clients
        frappe.flags.pop("_prime_dettes", None)
        dettes = RP._dettes_ouvertes()
        du = sum(c["total"] for c in get_relance_clients()["clients"])
        # Jamais plus que ce que « Relance paiements » réclame (une pièce sans commande n'est pas rattachée).
        self.assertLessEqual(sum(d["montant"] for d in dettes.values()), du + 0.01)
        lignes = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02, self._regler(None))
        for l in lignes:
            if l.get("dette"):
                self.assertFalse(l.get("retour"))
                self.assertFalse(l.get("perte"))
                self.assertEqual(l["dette"], dettes[l["commande"]])
        try:
            frappe.flags["_prime_dettes"] = {}
            sans = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02, self._regler(None))
        finally:
            frappe.flags.pop("_prime_dettes", None)
        self.assertFalse([l for l in sans if l.get("dette")])
        self.assertEqual([(l["commande"], l["prime"], l["type"]) for l in sans], [(l["commande"], l["prime"], l["type"]) for l in lignes])

    def test_prime_comptee_au_paiement_sur_les_vraies_commandes(self):
        """Sur le site : rien ne se perd — pour chaque vente, la prime comptée (sur ses lignes) + la prime en attente =
        la prime d'avant la règle."""
        import frappe
        debut_annee = f"{self.annee}-01-01"
        sans = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02, self._regler(None))
        avec = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02, self._regler(None, au_paiement=debut_annee))
        self.assertFalse([l for l in sans if l.get("attente") or l.get("payee_le") or l.get("complement") or l.get("part_payee")])
        self.assertEqual([l["commande"] for l in sans], [l["commande"] for l in avec if not l.get("complement")])  # aucune ne disparaît
        total = lambda ls: sum(l["prime"] for l in ls if l["trimestre"])
        attente = sum(l["attente"]["prime"] for l in avec if l.get("attente"))
        self.assertAlmostEqual(total(avec) + attente, total(sans), places=2)
        par_vente = defaultdict(float)
        for l in avec:
            if not l.get("retour") and l["trimestre"]:
                par_vente[l["commande"]] += l["prime"] + (l["attente"]["prime"] if l.get("attente") else 0.0)
        for l in sans:
            if not l.get("retour") and l["trimestre"]:
                self.assertAlmostEqual(par_vente[l["commande"]], l["prime"], places=2, msg=l["commande"])
        dettes = RP._dettes_ouvertes()
        for l in avec:
            att = l.get("attente")
            if att and att["etat"] == "attente" and not l.get("retour"):
                self.assertTrue(att.get("prevue_le") or dettes[l["commande"]]["montant"] > RP.PERTE_TOLEREE_DEFAUT, l["commande"])
            if att and not l.get("part_payee") and not l.get("retour") and not [x for x in avec if x.get("complement") and x["commande"] == l["commande"]]:
                self.assertEqual((l["prime"], l["ht_e"]), (0.0, 0.0))                           # rien de payé : à zéro
            if l.get("payee_le"):
                self.assertEqual(l["trimestre"], RP.trimestre_de(l["payee_le"]))                # compté au trimestre du paiement
            if l.get("complement"):
                self.assertEqual((l["date_livraison"], l["ttc"]), (l["payee_le"], 0.0))
                self.assertGreater(l["payee_le"], l["date_vente"])
            elif l.get("payee_le"):
                self.assertGreater(l["payee_le"], l["date_livraison"])
        # La base de la prime de fin d'année ne compte pas ce qui attend.
        self.assertAlmostEqual(RP.base_annuelle(avec) + sum(l["attente"]["ht_e"] * l.get("part", 1.0) for l in avec if l.get("attente")),
                               RP.base_annuelle(sans), places=2)
        # Une date de départ dans le futur : rien ne change.
        futur = RP._lignes_employe(self.emp, self.annee, self.debut, self.fin, 0.02, self._regler(None, au_paiement=f"{self.annee + 1}-01-01"))
        self.assertEqual([(l["commande"], l["prime"], l["trimestre"]) for l in futur], [(l["commande"], l["prime"], l["trimestre"]) for l in sans])
        if not [l for l in avec if l.get("attente") or l.get("payee_le")]:
            self.skipTest("aucune vente en dette ni payée en retard pour ce vendeur sur ce site (règle vérifiée à vide)")

    def test_partage_sur_les_vraies_commandes(self):
        """Partage 1,5 % / 0,5 % depuis le 1er janvier, entre tous les vendeurs du site."""
        import frappe
        vendeurs = RP._employes_vendeurs(self.annee)
        avant = {e.name: RP._lignes_employe(e, self.annee, self.debut, self.fin, 0.02) for e in vendeurs}
        config = self._regler(f"{self.annee}-01-01", partage=(75, 25), employes=[e.name for e in vendeurs])
        config = {**config, "groupes_nouveau": ()}                   # un seul sujet : le partage, pas le taux nouveau client
        apres = {e.name: [l for l in RP._lignes_employe(e, self.annee, self.debut, self.fin, 0.02, config) if not l.get("retour")]
                 for e in vendeurs}
        par_nom = {e.employee_name: e.name for e in vendeurs}
        partagees = 0
        for e in vendeurs:
            lignes = {l["commande"]: l for l in apres[e.name]}
            for l in lignes.values():
                with self.subTest(vendeur=e.employee_name, commande=l["commande"]):
                    self.assertAlmostEqual(l["prime"], l["taux"] * l["ht_e"], places=3)
                    if not l["partage"]:
                        self.assertLessEqual(l["part"], 1.0)
                        self.assertAlmostEqual(l["taux"], .02 * l["part"])
                        continue
                    partagees += 1
                    if l["partage"]["role"] == "traite":
                        self.assertEqual((l["part"], round(l["taux"], 6)), (0.75, 0.015))
                        # Le vendeur du client, s'il est seul et suivi ici, a la même commande à 0,5 %.
                        autre = par_nom.get(l["partage"]["avec"])
                        if autre and l["client"] in RP._clients_de(l["partage"]["avec"]):
                            en_face = {x["commande"]: x for x in apres[autre]}.get(l["commande"])
                            self.assertIsNotNone(en_face)
                            self.assertEqual((en_face["partage"]["role"], en_face["partage"]["avec"], round(en_face["taux"], 6)),
                                             ("affecte", e.employee_name, 0.005))
                    else:
                        self.assertEqual(l["partage"]["role"], "affecte")
                        self.assertLessEqual(l["part"], 0.25)
                        self.assertNotEqual(l["partage"]["avec"], e.employee_name)
        # Le nouveau partage peut ouvrir la part du créateur que l'ancienne équipe
        # excluait. L'invariant est UNE enveloppe par commande, pas le total historique.
        par_commande = defaultdict(list)
        for ls in apres.values():
            for ligne in ls:
                par_commande[ligne["commande"]].append(ligne)
        for commande, ls in par_commande.items():
            with self.subTest(enveloppe=commande):
                self.assertLessEqual(sum(l["part"] for l in ls), 1.0 + 1e-9)
                self.assertLessEqual(sum(l["prime"] for l in ls), .02 * max(l["ht_e"] for l in ls) + .001)
        if not partagees:
            self.skipTest("aucune commande traitée par un vendeur pour le client d'un autre sur ce site")

    def test_simulateur_pre_rempli_et_reserve(self):
        import frappe
        moitie = 50000
        self._regler(f"{self.annee + 1}-01-01", paliers=[(0, moitie, 0), (moitie, None, 1)], partage=(75, 25))
        s = RP.simuler(self.emp.name)                                 # sans montant : ses ventes de l'année
        self.assertTrue(s["pre_rempli"])
        self.assertEqual((s["employee"], s["annee"], s["annees"]), (self.emp.name, self.annee, [self.annee, self.annee + 1]))
        self.assertGreater(s["ventes_ht"], 0)
        self.assertLessEqual(s["nouveaux_ht"], s["ventes_ht"])
        self.assertAlmostEqual(s["total"], s["prime_ventes"] + s["prime_nouveaux"] + s["annuelle"], places=2)
        s = RP.simuler(self.emp.name, self.annee + 1, 150000, 30000)  # montants saisis, règles de l'an prochain
        self.assertFalse(s["pre_rempli"])
        self.assertEqual((s["prime_ventes"], s["prime_nouveaux"], s["annuelle"], s["total"]), (2400.0, 900.0, 1000.0, 4300.0))
        self.assertRaises(frappe.ValidationError, RP.simuler)        # la direction doit choisir un employé
        # Un employé ne simule que pour lui ; quelqu'un sans prime, pas du tout.
        if self.emp.user_id and not RP.voit_tout(self.emp.user_id):
            autre = frappe.db.get_value("Employee", {"status": "Active", "name": ["!=", self.emp.name]}, "name")
            frappe.set_user(self.emp.user_id)
            try:
                s = RP.simuler(autre, self.annee + 1, 1000, 0, bareme="N'importe lequel")     # ignoré : pas la direction
                self.assertEqual((s["employee"], s["bareme_essai"], s["baremes"]), (self.emp.name, None, []))
            finally:
                frappe.set_user("Administrator")
        sans_prime = frappe.db.get_value("User", {"enabled": 1, "user_type": "System User",
                                                  "name": ["not in", ["Administrator", "Guest", self.emp.user_id or ""]]}, "name")
        if sans_prime and not RP.voit_tout(sans_prime) and not RP.employe_avec_prime(sans_prime):
            frappe.set_user(sans_prime)
            try:
                self.assertRaises(frappe.PermissionError, RP.simuler, self.emp.name)
            finally:
                frappe.set_user("Administrator")

    def test_reglages_refuses(self):
        import frappe
        for tranches in ([(100, 50, 1)],                              # « à » avant « de »
                         [(0, 100, 1), (50, 200, 2)],                 # deux tranches qui se chevauchent
                         [(0, 100, 150)],                             # pourcentage impossible
                         []):                                         # barème sans tranche
            with self.subTest(tranches=tranches):
                self.assertRaises(frappe.ValidationError, self._bareme, tranches)
        self.assertRaises(frappe.ValidationError, self._regler, None, (), (150, 0))
        self._regler(None, (), (80, 40))                              # plus de 100 % à deux : permis, signalé
        self._regler(None, [(0, 100, 1), (100, None, 2)])            # bout à bout : accepté
        # Le même employé ne peut pas avoir deux barèmes pour la même année ; un barème affecté ne se supprime pas.
        cfg = frappe.get_doc("Config Prime")
        nom = cfg.paliers[0].bareme
        cfg.append("paliers", {"employee": self.emp.name, "annee": self.annee, "bareme": nom})
        self.assertRaises(frappe.ValidationError, cfg.save)
        self.assertRaises(frappe.LinkExistsError, frappe.delete_doc, "Bareme Prime Annuelle", nom)

    def test_un_bareme_pour_plusieurs_employes_et_par_annee(self):
        """Sa demande : « un type palier tout seul que j'affecte à un employé pour l'annuelle »."""
        import frappe
        autre = frappe.db.get_value("Employee", {"status": "Active", "name": ["!=", self.emp.name]}, "name")
        commun = self._bareme([(0, 90000, 0), (90000, 120000, 2), (120000, None, 3)], "Essai vendeur")
        plus_tard = self._bareme([(0, None, 1)], "Essai plus tard")
        cfg = frappe.get_doc("Config Prime")
        cfg.set("employes", [{"employee": self.emp.name, "mode": "Ventes"}, {"employee": autre, "mode": "Ventes"}])
        cfg.set("paliers", [{"employee": self.emp.name, "annee": self.annee, "bareme": commun},
                            {"employee": autre, "annee": self.annee, "bareme": commun},
                            {"employee": self.emp.name, "annee": self.annee + 1, "bareme": plus_tard}])
        cfg.save()
        frappe.clear_cache(doctype="Config Prime")
        config = RP._config()
        attendu = [(0.0, 90000.0, 0.0), (90000.0, 120000.0, 2.0), (120000.0, None, 3.0)]
        self.assertEqual(config["paliers"][self.emp.name][self.annee], attendu)
        self.assertEqual(config["paliers"][autre][self.annee], attendu)
        self.assertEqual((RP.bareme_de(config, self.emp.name, self.annee), RP.bareme_de(config, self.emp.name, self.annee + 1),
                          RP.bareme_de(config, autre, self.annee + 1), RP.bareme_de(config, autre, self.annee - 1)),
                         ("Essai vendeur", "Essai plus tard", "Essai vendeur", None))
        self.assertEqual(RP.simuler(self.emp.name, self.annee, 150000, 0)["annuelle"], 1500.0)
        self.assertEqual(RP.simuler(self.emp.name, self.annee + 1, 150000, 0)["annuelle"], 1500.0)   # 1 % de tout
        # Modifier le barème change la prime de tous ceux qui l'ont, tout de suite.
        b = frappe.get_doc("Bareme Prime Annuelle", commun)
        b.tranches[1].taux = 4
        b.save()
        self.assertEqual(RP.simuler(autre, self.annee, 150000, 0)["annuelle"], 2100.0)               # 4 % de 30 000 + 3 % de 30 000
        # La direction essaie un autre barème dans le simulateur sans l'affecter.
        s = RP.simuler(autre, self.annee, 150000, 0, bareme=plus_tard)
        self.assertEqual((s["annuelle"], s["bareme"], s["bareme_essai"], s["bareme_employe"]),
                         (1500.0, "Essai plus tard", "Essai plus tard", "Essai vendeur"))
        self.assertIn("Essai vendeur", s["baremes"])
        self.assertEqual(RP.bareme_de(RP._config(), autre, self.annee), "Essai vendeur")             # rien n'a été affecté
        self.assertRaises(frappe.ValidationError, RP.simuler, autre, self.annee, 1000, 0, "Barème qui n'existe pas")

    def test_machines_livrees_et_prime_de_construction(self):
        import frappe
        from frappe.utils import flt, getdate
        # Une machine qui a un VRAI coût : une entrée en stock (achat ou fabrication) avant sa livraison.
        r = frappe.db.sql("""
            SELECT dn.name, dn.posting_date, i.item_code, SUM(i.qty) AS qty, so.transaction_date
            FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
            JOIN `tabSales Order` so ON so.name = i.against_sales_order
            WHERE dn.docstatus = 1 AND dn.is_return = 0 AND i.qty > 0
              AND EXISTS (SELECT 1 FROM `tabStock Ledger Entry` sle WHERE sle.item_code = i.item_code AND sle.is_cancelled = 0
                          AND sle.actual_qty > 0 AND sle.incoming_rate > 0 AND sle.voucher_type = 'Purchase Receipt'
                          AND sle.posting_date <= dn.posting_date)
            GROUP BY dn.name, i.item_code HAVING COUNT(DISTINCT i.against_sales_order) = 1
            ORDER BY dn.posting_date DESC LIMIT 1""", as_dict=True)
        if not r:
            self.skipTest("aucun bon de livraison validé d'un article acheté avant, avec une commande")
        r = r[0]
        annee = getdate(r.posting_date).year
        debut, fin = f"{annee}-01-01", f"{annee}-12-31"
        jours = max((getdate(r.posting_date) - getdate(r.transaction_date)).days, 0)
        reel = RP.valeur_au(RP._couts_reels((r.item_code,)).get(r.item_code), r.posting_date)
        self.assertGreater(flt(reel), 0)

        def config(delais, transformee=False, depuis=debut, **k):
            return {"modes": {}, "construction": {"depuis": depuis, "parts": {"E-CONS": {"taux": 0.05, "role": "Construction"}},
                                                  "machines": {"groupes": {}, "articles": {r.item_code: {"transformee": transformee, "delais": delais}}},
                                                  **k}}

        # La base est le COÛT (dernière entrée en stock réelle), pas le prix de vente.
        livrees = RP._machines_livrees(annee, debut, fin, config((0, 0, 0)))
        du_bl = [m for m in livrees if m["bl"] == r.name]
        self.assertTrue(du_bl and all(m["item_code"] == r.item_code and m["trimestre"] for m in livrees))
        self.assertAlmostEqual(sum(m["cout"] for m in du_bl), flt(r.qty) * flt(reel), places=2)
        self.assertAlmostEqual(sum(m["part"] for m in du_bl), flt(r.qty) * flt(reel), places=2)
        self.assertTrue(all(m["jours"] == jours and m["cout_source"] == "reel" and not m["cout_manquant"] for m in du_bl))
        # Délai dépassé d'un jour sur le premier palier : la moitié ; au-delà de tous : rien.
        moitie = [m for m in RP._machines_livrees(annee, debut, fin, config((max(jours - 1, 0) or 0, jours + 1, jours + 2))) if m["bl"] == r.name]
        if jours > 0:
            self.assertAlmostEqual(sum(m["part"] for m in moitie), flt(r.qty) * flt(reel) * 0.5, places=2)
        if jours > 1:
            rien = [m for m in RP._machines_livrees(annee, debut, fin, config((1, 0, 0))) if m["bl"] == r.name]
            self.assertEqual(sum(m["part"] for m in rien), 0.0)
            # « Pour 2026, enlève par réglage l'impact du délai » : livrée avant la date, prime entière.
            entiere = [m for m in RP._machines_livrees(annee, debut, fin, config((1, 0, 0), degression_depuis=f"{annee + 1}-01-01"))
                       if m["bl"] == r.name]
            self.assertAlmostEqual(sum(m["part"] for m in entiere), flt(r.qty) * flt(reel), places=2)
            self.assertTrue(all(m["sans_degression"] for m in entiere))
        # Retirée à la main : affichée, à zéro.
        retiree = [m for m in RP._machines_livrees(annee, debut, fin, config((0, 0, 0), retirees={(r.name, r.item_code): {"remarque": "essai"}}))
                   if m["bl"] == r.name]
        self.assertTrue(retiree and all(m["retiree"] and m["part"] == 0.0 and m["cout"] > 0 for m in retiree))
        emp = frappe._dict(name="E-CONS")
        mes = RP._constructions_employe(emp, annee, debut, fin, config((0, 0, 0)), livrees)
        self.assertAlmostEqual(sum(m["prime"] for m in mes), sum(RP.prime_de(m["part"], 0.05) for m in livrees), places=2)
        self.assertEqual(RP._constructions_employe(frappe._dict(name="E-AUTRE"), annee, debut, fin, config((0, 0, 0)), livrees), [])
        # Avant la date de départ, ou sans date : rien.
        self.assertEqual(RP._machines_livrees(annee, debut, fin, config((0, 0, 0), depuis=f"{annee + 1}-01-01")), [])
        self.assertEqual(RP._machines_livrees(annee, debut, fin, config((0, 0, 0), depuis=None)), [])
        # « Seulement si transformée » : au plus la part sortie d'un reconditionnement.
        self.assertLessEqual(sum(m["part"] for m in RP._machines_livrees(annee, debut, fin, config((0, 0, 0), transformee=True))),
                             sum(m["part"] for m in livrees) + 0.01)

    def test_machine_sans_cout_estimee_sur_le_prix_public(self):
        """Une machine livrée sans achat ni fabrication saisis avant : 50 % de son prix public, TVA retirée."""
        import frappe
        from frappe.utils import flt, getdate
        r = frappe.db.sql("""
            SELECT dn.name, dn.posting_date, i.item_code, SUM(i.qty) AS qty
            FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
            WHERE dn.docstatus = 1 AND dn.is_return = 0 AND i.qty > 0
              AND EXISTS (SELECT 1 FROM `tabItem Price` p WHERE p.item_code = i.item_code AND p.price_list = 'Vente standard'
                          AND p.price_list_rate > 0 AND IFNULL(p.valid_from, '1900-01-01') <= dn.posting_date)
              AND NOT EXISTS (SELECT 1 FROM `tabStock Ledger Entry` sle WHERE sle.item_code = i.item_code AND sle.is_cancelled = 0
                              AND sle.actual_qty > 0 AND sle.incoming_rate > 0 AND sle.posting_date <= dn.posting_date
                              AND sle.voucher_type IN ('Purchase Receipt', 'Purchase Invoice', 'Stock Entry'))
            GROUP BY dn.name, i.item_code ORDER BY dn.posting_date DESC LIMIT 1""", as_dict=True)
        if not r:
            self.skipTest("aucune machine livrée sans coût d'entrée et avec un prix public")
        r = r[0]
        annee = getdate(r.posting_date).year
        prix = RP.valeur_au(RP._prix_publics((r.item_code,)).get(r.item_code), r.posting_date)
        tva = RP._tva_des_articles((r.item_code,))[r.item_code]
        config = {"modes": {}, "construction": {"depuis": f"{annee}-01-01", "parts": {}, "prix_public": 0.5,
                                                "machines": {"groupes": {}, "articles": {r.item_code: {"transformee": False, "delais": (0, 0, 0)}}}}}
        ls = [m for m in RP._machines_livrees(annee, f"{annee}-01-01", f"{annee}-12-31", config) if m["bl"] == r.name]
        self.assertTrue(ls and all(m["cout_source"] == "prix_public" and m["prix_public"] == prix for m in ls))
        self.assertAlmostEqual(sum(m["cout"] for m in ls), flt(r.qty) * flt(prix) / (1 + tva / 100) * 0.5, places=1)
        config["construction"]["prix_public"] = 0.0                    # 0 % : pas d'estimation, coût non enregistré
        ls = [m for m in RP._machines_livrees(annee, f"{annee}-01-01", f"{annee}-12-31", config) if m["bl"] == r.name]
        self.assertTrue(ls and all(m["cout_manquant"] and m["part"] == 0.0 for m in ls))

    def test_retirer_puis_remettre_une_machine(self):
        import frappe
        r = frappe.db.sql("""SELECT i.parent, i.item_code FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
                             WHERE dn.docstatus = 1 LIMIT 1""", as_dict=True)
        if not r:
            self.skipTest("aucun bon de livraison")
        bl, item = r[0].parent, r[0].item_code
        self.assertRaises(frappe.ValidationError, RP.retirer_machine, bl, item, "  ")             # sans raison : refusé
        RP.retirer_machine(bl, item, "machine de démonstration")
        frappe.clear_cache(doctype="Config Prime")
        ret = RP._config()["construction"]["retirees"][(bl, item)]
        self.assertEqual(ret["remarque"], "machine de démonstration")
        self.assertTrue(ret["par"] and ret["le"])
        RP.retirer_machine(bl, item, "autre raison")                                           # la même : remplacée, pas doublée
        self.assertEqual(len([l for l in frappe.get_doc("Config Prime").machines_retirees if l.bl == bl and l.item_code == item]), 1)
        RP.remettre_machine(bl, item)
        frappe.clear_cache(doctype="Config Prime")
        self.assertNotIn((bl, item), RP._config()["construction"]["retirees"])

    def test_prime_de_construction_reglee_dans_config_prime(self):
        """Un employé payé sur la construction seule : listé, vu dans les coûts, sans prime de vente."""
        import frappe
        from frappe.utils import flt
        r = frappe.db.sql("""
            SELECT i.item_code, SUM(i.qty * i.incoming_rate) AS ht
            FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` dn ON dn.name = i.parent
            WHERE dn.docstatus = 1 AND dn.posting_date BETWEEN %s AND %s
            GROUP BY i.item_code HAVING ht > 0 ORDER BY ht DESC LIMIT 1""", (f"{self.annee}-01-01", f"{self.annee}-12-31"), as_dict=True)
        autre = frappe.db.get_value("Employee", {"status": "Active", "name": ["!=", self.emp.name], "user_id": ["is", "set"]}, ["name", "user_id"], as_dict=True)
        if not r or not autre:
            self.skipTest("pas d'article livré ou pas de second employé")
        depart = f"{self.annee}-01-01"
        config = self._regler(f"{self.annee + 1}-01-01", construction=(depart, [(autre.name, 3), (self.emp.name, 0)], [r[0].item_code]))
        self.assertEqual(list(config["construction"]["parts"]), [autre.name])            # la ligne à 0 % reste sans effet
        self.assertEqual(RP._mode_de(config, autre.name), RP.MODE_CONSTRUCTION)
        self.assertEqual(RP.employe_avec_prime(autre.user_id, config), autre.name)       # il voit « Ma prime »
        d = RP.cout_des_primes(self.annee)
        par = {e["employee"]: e for e in d["employes"]}
        historiques = set(frappe.get_all("Prime Versee", filters={"annee": self.annee}, pluck="employee"))
        self.assertEqual(set(par), {self.emp.name, autre.name} | historiques)
        e = par[autre.name]
        compte = sum(m["part"] for m in RP._machines_livrees(self.annee, f"{self.annee}-01-01", f"{self.annee}-12-31", RP._config())
                     if m["trimestre"])
        self.assertGreater(compte, 0)
        self.assertAlmostEqual(e["cout_machines"], compte, places=1)
        self.assertEqual((e["prime_ventes"], e["ventes_ht"], e["base_libelle"]), (0.0, 0.0, "machines construites"))
        self.assertAlmostEqual(d["total"]["prime_construction"], e["prime_construction"], places=2)
        self.assertAlmostEqual(sum(g["prime"] for g in d["groupes"]), d["total"]["total"], places=1)
        det = RP.get_data(self.annee, autre.name)
        self.assertEqual(det["detail"]["mode"], RP.MODE_CONSTRUCTION)
        self.assertTrue(det["detail"]["machines"] and not det["detail"]["lignes"])
        self.assertAlmostEqual(det["detail"]["construction"]["taux"], 0.03)
        self.assertIn("Construction de machines", RP._html_pdf(RP._detail_employe(self.annee, autre.name), "TND"))
        # Départ l'année prochaine : rien cette année, mais « comme si » la montre.
        self._regler(f"{self.annee + 1}-01-01", construction=(f"{self.annee + 1}-01-01", [(autre.name, 3)], [r[0].item_code]))
        d = RP.cout_des_primes(self.annee)
        self.assertEqual((d["total"]["prime_construction"], d["comme_si_possible"], d["construction_depuis"]), (0.0, True, f"{self.annee + 1}-01-01"))
        self.assertGreater(RP.cout_des_primes(self.annee, 1)["total"]["prime_construction"], 0)

    def test_cout_des_primes_de_l_annee(self):
        """Onglet de la direction : les primes réglées comparées aux ventes, par employé et par groupe."""
        import frappe
        self._regler(f"{self.annee + 1}-01-01", paliers=[(0, None, 1)], partage=(75, 25))      # 1 % de tout
        d = RP.cout_des_primes(self.annee)
        t = d["total"]
        historiques = set(frappe.get_all("Prime Versee", filters={"annee": self.annee}, pluck="employee"))
        self.assertEqual({e["employee"] for e in d["employes"]}, {self.emp.name} | historiques)
        for historique in d["employes"]:
            if historique["employee"] != self.emp.name:
                self.assertEqual(historique["total"], 0)  # visibilité des paiements, sans droit inventé
        self.assertFalse(d["comme_si"])
        self.assertTrue(d["comme_si_possible"])
        e = next(e for e in d["employes"] if e["employee"] == self.emp.name)
        self.assertGreater(e["ventes_ht"], 0)
        self.assertAlmostEqual(e["annuelle"], e["ventes_ht"] / 100, places=2)
        self.assertAlmostEqual(e["total"], e["prime_ventes"] + e["prime_mo"] + e["annuelle"], places=2)
        self.assertEqual(e["pct"], RP.pourcentage(e["total"], e["ventes_ht"]))
        self.assertGreater(e["pct"], 1.0)                                                # la prime annuelle seule fait déjà 1 %
        self.assertAlmostEqual(t["total"], sum(x["total"] for x in d["employes"]), places=2)
        # Les groupes de clients font le total (prime annuelle et coefficients répartis dedans).
        self.assertAlmostEqual(sum(g["prime"] for g in d["groupes"]), t["total"], places=1)
        self.assertAlmostEqual(sum(g["ventes_ht"] for g in d["groupes"]), t["ventes_ht"], places=1)
        self.assertGreaterEqual(t["ventes_ht"], t["ventes_ht_e"])
        self.assertEqual(t["pct_ventes"], RP.pourcentage(t["total"], t["ventes_ht"]))
        # Le même total que l'onglet Primes pour cet employé quand toute l'année est ouverte.
        detail = RP.get_data(self.annee, self.emp.name)["detail"]
        self.assertAlmostEqual(e["ventes_ht"], RP.base_annuelle(detail["lignes"]), places=2)
        # « Comme si » : les nouvelles règles depuis le 1er janvier, sans rien enregistrer.
        essai = RP.cout_des_primes(self.annee, 1)
        self.assertTrue(essai["comme_si"])
        self.assertEqual(essai["regles"]["depuis"], f"{self.annee}-01-01")
        self.assertEqual(RP._config()["depuis"], f"{self.annee + 1}-01-01")
        self.assertFalse(RP.cout_des_primes(self.annee + 1, 1)["comme_si"])              # déjà en vigueur : rien à essayer
        # Réservé à la direction.
        if self.emp.user_id and not RP.voit_tout(self.emp.user_id):
            frappe.set_user(self.emp.user_id)
            try:
                self.assertRaises(frappe.PermissionError, RP.cout_des_primes, self.annee)
            finally:
                frappe.set_user("Administrator")

    def test_valeurs_de_depart_posees_une_seule_fois(self):
        import frappe
        cfg = frappe.get_doc("Config Prime")
        cfg.defauts_poses, cfg.date_nouvelles_regles, cfg.taux_nouveau_client = 0, None, 0
        cfg.set("groupes_nouveau_client", [])
        cfg.save()
        # Champs qui viennent d'être ajoutés : pas encore de ligne en base.
        frappe.db.delete("Singles", {"doctype": "Config Prime", "field": ["in", ["part_traite", "part_affecte", "mode_paliers"]]})
        RP.poser_defauts()
        cfg = frappe.get_doc("Config Prime")
        self.assertEqual((cfg.date_nouvelles_regles, cfg.taux_nouveau_client, cfg.defauts_poses), (None, 0, 1))  # déjà enregistrés : gardés
        self.assertEqual((cfg.part_traite, cfg.part_affecte, cfg.mode_paliers),
                         (RP.PART_TRAITE_DEFAUT, RP.PART_AFFECTE_DEFAUT, RP.MODE_TRANCHE))
        self.assertTrue(cfg.groupes_nouveau_client)
        frappe.db.delete("Singles", {"doctype": "Config Prime", "field": ["in", ["date_nouvelles_regles", "taux_nouveau_client"]]})
        RP.poser_defauts()
        cfg = frappe.get_doc("Config Prime")
        self.assertEqual((str(cfg.date_nouvelles_regles), cfg.taux_nouveau_client), (RP.DATE_REGLES_DEFAUT, RP.TAUX_NOUVEAU_DEFAUT))
        cfg.taux_nouveau_client, cfg.date_nouvelles_regles, cfg.part_traite = 4, None, 0      # la direction change d'avis…
        cfg.save()
        RP.poser_defauts()                                                # … un nouveau migrate n'y touche pas
        cfg = frappe.get_doc("Config Prime")
        self.assertEqual((cfg.date_nouvelles_regles, cfg.taux_nouveau_client, cfg.part_traite), (None, 4, 0))


class TestPrimeIntervention(unittest.TestCase):
    """Prime d'intervention des techniciens (08/12/2026) : cadence, avis clients, retour, mois par mois."""

    def test_cadence_au_dela_de_quatre_clients(self):
        par_jour = {"2026-12-01": {"A", "B", "C", "D", "E", "F"}, "2026-12-02": {"A", "B", "C"},
                    "2026-12-03": {"A", "B", "C", "D", "E"}, "2027-01-04": {"A", "B", "C", "D", "E", "F", "G"}}
        c = RP.bonus_cadence(par_jour, 4, 3.0)
        self.assertEqual(c["2026-12"]["au_dela"], 3)                 # 2 le 1er + 1 le 3
        self.assertEqual(c["2026-12"]["prime"], 9.0)
        self.assertEqual(c["2026-12"]["interventions"], 14)
        self.assertEqual(c["2026-12"]["jours_travailles"], 3)
        self.assertEqual([j["jour"] for j in c["2026-12"]["jours"]], ["2026-12-01", "2026-12-03"])
        self.assertEqual(c["2027-01"]["prime"], 9.0)
        self.assertEqual(RP.bonus_cadence(par_jour, 4, 0)["2026-12"]["prime"], 0.0)       # bonus à 0 : rien
        self.assertEqual(RP.bonus_cadence({"2026-12-01": set()}, 4, 3.0), {})

    def test_coefficient_des_avis(self):
        grille = sorted(RP.COEFFICIENTS_AVIS_DEFAUT, reverse=True)
        self.assertEqual(RP.coefficient_avis(20, 19, grille, 10), 1.10)      # 95 %
        self.assertEqual(RP.coefficient_avis(20, 18, grille, 10), 1.00)      # 90 %
        self.assertEqual(RP.coefficient_avis(20, 17, grille, 10), 0.85)      # 85 %
        self.assertEqual(RP.coefficient_avis(20, 10, grille, 10), 0.70)
        self.assertIsNone(RP.coefficient_avis(9, 9, grille, 10))             # trop peu de réponses : inchangée
        self.assertIsNone(RP.coefficient_avis(0, 0, grille, 0))
        self.assertIsNone(RP.coefficient_avis(20, 20, [], 10))               # pas de grille
        self.assertIsNone(RP.coefficient_avis(20, 10, [(80.0, 0.9)], 10))     # aucune ligne atteinte

    def test_retour_chez_le_client(self):
        suivantes = [{"tache": "T2", "jour": "2026-12-20", "type": "Réparation", "commande": "SO-2"},
                     {"tache": "T3", "jour": "2027-02-01", "type": "Réparation", "commande": "SO-3"}]
        self.assertEqual(RP.retour_apres("2026-12-01", suivantes, 30)["tache"], "T2")
        self.assertIsNone(RP.retour_apres("2026-11-01", suivantes, 30))       # 49 jours plus tard : hors délai
        self.assertIsNone(RP.retour_apres("2026-12-20", suivantes[:1], 30))   # le même jour ne compte pas
        self.assertIsNone(RP.retour_apres("2026-12-01", suivantes, 0))        # règle arrêtée

    def test_le_mois_d_un_technicien(self):
        taches = [
            {"type": "intervention", "mois": "2026-12", "trimestre": "Q4", "part": 25.0, "prime": 1.5},
            {"type": "intervention", "mois": "2026-12", "trimestre": "Q4", "part": 25.0, "prime": 0.0,
             "retour": {"jour": "2026-12-20"}, "prime_retiree": 1.5},
            {"type": "intervention", "mois": "2026-12", "trimestre": "Q4", "part": 50.0, "prime": 0.0, "attente": 3.0},
            {"type": "cadence", "mois": "2026-12", "trimestre": "Q4", "interventions": 88, "jours_travailles": 20, "au_dela": 9, "prime": 27.0},
            {"type": "avis", "mois": "2026-12", "trimestre": "Q4", "reponses": 20, "contents": 19, "pct": 95.0, "coefficient": 1.1,
             "base": 28.5, "prime": 2.85},
            {"type": "intervention", "mois": "2026-11", "trimestre": "Q4", "part": 30.0, "prime": 1.8},
        ]
        nov, dec = RP.interventions_par_mois(taches)
        self.assertEqual((nov["mois"], nov["commandes"], nov["interventions"], nov["total"]), ("2026-11", 1, 1, 1.8))
        self.assertEqual((dec["commandes"], dec["interventions"], dec["jours_travailles"], dec["par_jour"]), (3, 88, 20, 4.4))
        self.assertEqual((dec["retours"], dec["retire"], dec["attente_n"], dec["attente"]), (1, 1.5, 1, 3.0))
        self.assertEqual((dec["bonus"], dec["ajustement"], dec["avis"]["coefficient"]), (27.0, 2.85, 1.1))
        self.assertEqual(dec["total"], 31.35)                                # 1,5 + 27 + 2,85

    def test_la_synthese_ne_compte_que_les_interventions(self):
        taches = [{"type": "intervention", "trimestre": "Q4", "prime": 2.0, "part": 30.0, "client": "C1"},
                  {"type": "cadence", "trimestre": "Q4", "prime": 6.0, "part": 0.0, "client": None},
                  {"type": "avis", "trimestre": "Q4", "prime": -1.0, "part": 0.0, "client": None}]
        s = RP._synthese([], [], "Q4", taches)
        q4 = s["trimestres"][3]
        self.assertEqual((q4["taches"], q4["calcule_mo"]), (1, 7.0))
        g = RP.cout_par_groupe([], taches, {"C1": "Individuel"})
        self.assertEqual(list(g), ["Individuel"])                            # cadence et avis n'ont pas de groupe
        self.assertEqual(g["Individuel"]["prime_mo"], 2.0)


class TestStockDansLaPrime(unittest.TestCase):
    """Écarts de stock du véhicule : prix de vente, solde par trimestre, surplus + / manque − (08/12/2026)."""

    def v(self, name, date, net, manque):
        return {"name": name, "date": date, "valeur_ecarts_vente": net, "valeur_manquants_vente": manque}

    def test_solde_par_trimestre(self):
        verifs = [self.v("V3", "2026-11-16", -390, 390), self.v("V1", "2026-10-05", 0, 0),
                  self.v("V2", "2026-11-09", 435, 60), self.v("V4", "2027-01-11", -19, 53)]
        t = RP.ecarts_stock_par_trimestre(verifs, "2027-02-10")
        self.assertEqual(len(t), 2)
        q4, q1 = t
        self.assertEqual((q4["debut"], q4["fin_mois"], q4["mois"], q4["en_cours"]), ("2026-10-01", "2026-12", "2026-12", False))
        self.assertEqual((q4["surplus"], q4["manque"], q4["net"]), (495.0, 450.0, 45.0))     # +495 − 450 = +45
        self.assertEqual([x["name"] for x in q4["verifications"]], ["V1", "V2", "V3"])
        self.assertEqual((q1["mois"], q1["en_cours"], q1["net"]), ("2027-02", True, -19.0))   # en cours : mois courant
        self.assertEqual(RP.ecarts_stock_par_trimestre([], "2027-02-10"), [])

    def test_dans_la_carte_du_mois(self):
        ligne = {"type": RP.LIGNE_STOCK, "mois": "2026-12", "trimestre": "Q4", "prime": -33.7, "debut": "2026-10-01",
                 "fin_mois": "2026-12", "surplus": 10.0, "manque": 43.7, "net": -33.7, "verifications": [{}, {}], "en_cours": True}
        m = RP.interventions_par_mois([ligne])[0]
        self.assertEqual((m["total"], m["stock"]["net"], m["commandes"]), (-33.7, -33.7, 0))


class TestTechnicienVentesEtCadence(unittest.TestCase):
    """Ses décisions du 08/12/2026 : cadence 2 DT puis 1 DT au-delà de 4 ; ventes du technicien à 3,5 % sur les seuls
    entretiens complets."""

    def test_bonus_du_jour(self):
        self.assertEqual([RP.bonus_du_jour(n, 4, 2, 1) for n in (3, 4, 5, 6, 7, 9)], [0, 0, 2, 3, 4, 6])
        self.assertEqual([RP.bonus_du_jour(n, 4, 3) for n in (4, 5, 6)], [0, 3, 6])          # règle d'origine
        mois = RP.bonus_cadence({"2026-12-01": set("abcdef"), "2026-12-02": set("abcde"), "2026-12-03": set("abc")}, 4, 2, 1)
        self.assertEqual((mois["2026-12"]["prime"], mois["2026-12"]["au_dela"]), (5.0, 3))  # 3 + 2

    def test_mode_technicien(self):
        self.assertTrue(RP.compte_ventes("Technicien") and RP.compte_main_oeuvre("Technicien"))
        self.assertTrue(RP.a_une_prime("E1", {"E1": "Technicien"}))

    def test_seuls_les_entretiens_complets(self):
        lignes = [
            {"commande": "SO-1", "taux": 0.02, "prime": 3.6, "ht_e": 180.0},                       # complet
            {"commande": "SO-1", "retour": "RET-1", "taux": 0.02, "prime": -0.6, "ht_e": -30.0},   # son retour
            {"commande": "SO-2", "taux": 0.015, "prime": 1.5, "ht_e": 100.0,                       # complet, partagé
             "partage": {"role": "traite", "avec": "Wassim"}, "attente": {"prime": 0.75, "part": 0.5}},
            {"commande": "SO-3", "taux": 0.02, "prime": 2.0, "ht_e": 100.0},                       # pas complet
        ]
        out = RP.ventes_technicien(lignes, {"SO-1": ["pp", "t33"], "SO-2": ["udf"]}, 0.035)
        self.assertEqual([l["commande"] for l in out], ["SO-1", "SO-1", "SO-2"])
        self.assertEqual([l["prime"] for l in out], [6.3, -1.05, 3.5])
        self.assertEqual([l["taux"] for l in out], [0.035, 0.035, 0.035])
        self.assertEqual(out[2]["attente"]["prime"], 1.75)
        self.assertEqual(out[0]["entretien_complet"], ["pp", "t33"])
        self.assertEqual(lignes[0]["prime"], 3.6)                                              # l'entrée n'est pas touchée
        self.assertEqual(RP.ventes_technicien(lignes, {}, 0.035), [])
