"""Décisions sur pertes : droits, historique immuable, aperçu et absence de doublon.

Le choix HT moins perte accepte un crédit et fige sa base annuelle et sa prime
cible. Les autres choix gardent une base annuelle nulle. Un arrêté trimestriel
ou annuel bloque toute nouvelle décision. Les insertions de test sont annulées
au savepoint ; aucune pièce comptable ni aucun versement n'est créé.
"""
import copy
import json
import unittest
from contextlib import ExitStack
from unittest.mock import patch

import frappe
from customization_app import decision_perte_prime as DP


def contexte(employee="EMP-TEST", commande="SO-TEST"):
    return {"employee": employee, "employee_name": "Test décision", "annee": 2026, "commande": commande,
            "source_empreinte": "source-A", "perte": {"montant": 175, "jour": "2026-07-31",
                "pieces": [{"piece": "PERTE-TEST", "piece_type": "Journal Entry", "montant": 175,
                             "jour": "2026-07-31"}]}, "trimestre": "Q3", "periodes_affectees": ["Q3", "Annuelle"],
            "periodes_bloquees": [], "decision_actuelle": None, "prime_commande": 2.786,
            "choix": [{"code": code, "libelle": code, "deduction": deduction,
                       "montant_avant": 100, "montant_apres": 100 - deduction,
                       "base_annuelle": 100 if code == "ht_moins_perte" else 0,
                       "prime_cible": 2 if code == "ht_moins_perte" else 0}
                      for code, deduction in (("ht_moins_perte", -1), ("annuler_prime", 2.786), ("deduire_perte", 177.786))]}


class TestDecisionPertePrimeCalcul(unittest.TestCase):
    def test_empreinte_stable_et_sensible_aux_sources_ou_effets(self):
        a = contexte()
        self.assertEqual(DP.empreinte(a), DP.empreinte(dict(reversed(list(a.items())))))
        b = copy.deepcopy(a)
        b["perte"]["pieces"][0]["piece"] = "AUTRE"
        self.assertNotEqual(DP.empreinte(a), DP.empreinte(b))
        b = copy.deepcopy(a)
        b["choix"][1]["montant_apres"] = 90
        self.assertNotEqual(DP.empreinte(a), DP.empreinte(b))

    def test_perimetre_rejette_annee_ambigue_et_identifiants_vides(self):
        for annee in ("2026.5", "2026xx", 1999, 2201, None):
            with self.subTest(annee=annee), self.assertRaises(frappe.ValidationError):
                DP._perimetre("EMP", annee, "SO")
        for employee, commande in (("", "SO"), ("EMP", "  "), (None, "SO")):
            with self.subTest(employee=employee, commande=commande), self.assertRaises(frappe.ValidationError):
                DP._perimetre(employee, 2026, commande)

    def test_lecture_ne_reactive_pas_ancienne_decision_matching_sources(self):
        rows = [frappe._dict(name="RECENT", commande="SO", source_empreinte="B", decision="sans_effet"),
                frappe._dict(name="ANCIEN", commande="SO", source_empreinte="A", decision="deduire_perte")]
        with patch.object(frappe.db, "table_exists", return_value=True), \
                patch.object(frappe, "get_all", return_value=rows):
            self.assertEqual(DP.lire_decisions("EMP", 2026)["SO"]["name"], "RECENT")

    def test_api_exige_direction_et_permission_native(self):
        with patch("customization_app.rapport_prime._verifier_acces", side_effect=frappe.PermissionError), \
                self.assertRaises(frappe.PermissionError):
            DP.preparer("EMP", 2026, "SO")
        with patch("customization_app.rapport_prime._verifier_acces"), \
                patch.object(frappe, "has_permission", return_value=False), \
                self.assertRaises(frappe.PermissionError):
            DP.preparer("EMP", 2026, "SO")

    def test_arrete_autre_trimestre_ne_bloque_pas_mais_annuel_et_trimestre_bloquent(self):
        rows = [frappe._dict(name="A-Q1", periode="Q1")]
        with patch.object(frappe.db, "table_exists", return_value=True), \
                patch.object(frappe.db, "sql", return_value=rows) as sql:
            DP._verifier_arretes_courants(contexte())
            self.assertIn("FOR UPDATE", sql.call_args.args[0])
        for periode in ("Q3", "Annuelle"):
            ancien_contexte = contexte()
            ancien_contexte["periodes_affectees"] = ["Q3"]
            with self.subTest(periode=periode), patch.object(frappe.db, "table_exists", return_value=True), \
                    patch.object(frappe.db, "sql", return_value=[frappe._dict(name="ARRETE", periode=periode)]), \
                    self.assertRaises(frappe.ValidationError):
                DP._verifier_arretes_courants(ancien_contexte)


class TestDecisionPertePrimeAPI(unittest.TestCase):
    def setUp(self):
        if not frappe.db.table_exists(DP.DOCTYPE):
            self.skipTest("Schéma Decision Perte Prime non installé")
        self.user = frappe.session.user
        frappe.set_user("Administrator")
        frappe.db.savepoint("test_decision_perte_prime")
        self.addCleanup(frappe.set_user, self.user)
        self.addCleanup(lambda: frappe.db.rollback(save_point="test_decision_perte_prime"))
        self.emp = frappe.db.get_value("Employee", {}, "name")
        self.commande = frappe.db.get_value("Sales Order", {}, "name")
        if not self.emp or not self.commande:
            self.skipTest("Employé et commande nécessaires au test")
        self.d = contexte(self.emp, self.commande)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("customization_app.rapport_prime._contexte_decision_perte",
                                      side_effect=self._contexte, create=True))

    def _contexte(self, *args):
        d = copy.deepcopy(self.d)
        d["decision_actuelle"] = DP.lire_decisions(self.emp, 2026).get(self.commande)
        return d

    def _enregistrer(self, choix="ht_moins_perte", remarque="Test isolé"):
        p = DP.preparer(self.emp, 2026, self.commande)
        return p, DP.enregistrer(self.emp, 2026, self.commande, choix, p["empreinte"], remarque)

    def test_apercu_sans_ecriture_et_historique_immutable_trois_choix(self):
        avant = frappe.db.count(DP.DOCTYPE)
        p = DP.preparer(self.emp, 2026, self.commande)
        self.assertEqual(frappe.db.count(DP.DOCTYPE), avant)
        self.assertEqual({c["code"] for c in p["choix"]}, set(DP.CHOIX))
        noms = []
        for choix in DP.CHOIX:
            _, r = self._enregistrer(choix)
            self.assertFalse(r["idempotent"])
            noms.append(r["name"])
        self.assertEqual(frappe.db.count(DP.DOCTYPE), avant + 3)
        docs = [frappe.get_doc(DP.DOCTYPE, n) for n in noms]
        self.assertEqual([d.decision for d in docs], list(DP.CHOIX))
        self.assertEqual([d.deduction_montant for d in docs], [-1, 2.786, 177.786])
        self.assertEqual([d.base_annuelle_montant for d in docs], [100, 0, 0])
        self.assertEqual([d.prime_cible_montant for d in docs], [2, 0, 0])
        self.assertTrue(all(d.trimestre == "Q3" for d in docs))
        self.assertEqual([d.remplace_decision for d in docs[1:]], noms[:-1])
        self.assertEqual(DP.lire_decisions(self.emp, 2026)[self.commande]["name"], noms[-1])
        self.assertTrue(all(d.decide_par == "Administrator" and d.decide_le for d in docs))
        self.assertEqual(json.loads(docs[-1].contexte_json)["perte"]["montant"], 175)
        self.assertEqual(json.loads(docs[-1].contexte_json)["periodes_affectees"], ["Q3", "Annuelle"])

    def test_double_clic_et_rejeu_identiques_ne_creent_pas_second_evenement(self):
        p, r = self._enregistrer("deduire_perte")
        n = frappe.db.count(DP.DOCTYPE)
        for fingerprint in (p["empreinte"], DP.preparer(self.emp, 2026, self.commande)["empreinte"]):
            again = DP.enregistrer(self.emp, 2026, self.commande, "deduire_perte", fingerprint)
            self.assertEqual(again["name"], r["name"])
            self.assertTrue(again["idempotent"])
            self.assertEqual(frappe.db.count(DP.DOCTYPE), n)
        with self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "deduire_perte", "inventee")

    def test_changement_sources_effet_ou_decision_concurrente_refuse_apercu_ancien(self):
        p = DP.preparer(self.emp, 2026, self.commande)
        self.d["source_empreinte"] = "source-B"
        with self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "ht_moins_perte", p["empreinte"])
        self.d["source_empreinte"] = "source-A"
        self.d["choix"][1]["deduction"] = 5
        self.d["choix"][1]["montant_apres"] = 95
        with self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "annuler_prime", p["empreinte"])
        old, _ = self._enregistrer("ht_moins_perte")
        self._enregistrer("deduire_perte")
        with self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "ht_moins_perte", old["empreinte"])

    def test_source_modifiee_demande_nouvelle_decision_sans_effacer_historique(self):
        p, ancien = self._enregistrer("ht_moins_perte")
        self.d["source_empreinte"] = "source-B"
        with self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "ht_moins_perte", p["empreinte"])
        _, nouveau = self._enregistrer("ht_moins_perte")
        self.assertNotEqual(ancien["name"], nouveau["name"])
        self.assertEqual(frappe.get_doc(DP.DOCTYPE, nouveau["name"]).remplace_decision, ancien["name"])

    def test_periode_validee_et_validation_concurrente_bloquent(self):
        p = DP.preparer(self.emp, 2026, self.commande)
        self.d["periodes_bloquees"] = ["Q3"]
        with self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "ht_moins_perte", p["empreinte"])
        self.d["periodes_bloquees"] = []
        sql_original = frappe.db.sql
        def sql(query, *args, **kwargs):
            if "SELECT name, periode FROM `tabArrete Prime`" in query:
                return [frappe._dict(name="ARRETE-CONCURRENT", periode="Q3")]
            return sql_original(query, *args, **kwargs)
        with patch.object(frappe.db, "sql", side_effect=sql), self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "ht_moins_perte", p["empreinte"])
        self.d["periodes_bloquees"] = ["Annuelle"]
        p = DP.preparer(self.emp, 2026, self.commande)
        with self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "ht_moins_perte", p["empreinte"])

    def test_trimestre_origine_q2_conserve_dans_apercu_et_contexte_confirme(self):
        self.d["periodes_affectees"] = ["Annuelle", "Q3", "Q2", "Q2"]
        p, decision = self._enregistrer("ht_moins_perte")
        self.assertEqual(p["trimestre"], "Q3")
        self.assertEqual(p["periodes_affectees"], ["Q2", "Q3", "Annuelle"])
        conserve = json.loads(frappe.get_doc(DP.DOCTYPE, decision["name"]).contexte_json)
        self.assertEqual(conserve["periodes_affectees"], ["Q2", "Q3", "Annuelle"])
        self.assertEqual(conserve["empreinte"], p["empreinte"])

    def test_arrete_q2_concurrent_bloque_confirmation_perte_q3(self):
        self.d["periodes_affectees"] = ["Q2", "Q3", "Annuelle"]
        p = DP.preparer(self.emp, 2026, self.commande)
        self.assertEqual(p["periodes_bloquees"], [])
        avant = frappe.db.count(DP.DOCTYPE)
        sql_original = frappe.db.sql
        def sql(query, *args, **kwargs):
            if "SELECT name, periode FROM `tabArrete Prime`" in query:
                self.assertIn("FOR UPDATE", query)
                return [frappe._dict(name="ARRETE-Q2-CONCURRENT", periode="Q2")]
            return sql_original(query, *args, **kwargs)
        with patch.object(frappe.db, "sql", side_effect=sql), \
                patch.object(DP, "_inserer") as insertion, self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "ht_moins_perte", p["empreinte"])
        insertion.assert_not_called()
        self.assertEqual(frappe.db.count(DP.DOCTYPE), avant)

    def test_document_direct_modification_et_suppression_interdits(self):
        _, r = self._enregistrer()
        doc = frappe.get_doc(DP.DOCTYPE, r["name"])
        copie = frappe.copy_doc(doc)
        copie.flags.action_decision_perte_prime = "enregistrer"
        with self.assertRaises(frappe.PermissionError):
            copie.insert()
        doc.remarque = "Altération"
        doc.deduction_montant = 9999
        doc.base_annuelle_montant = 9999
        doc.prime_cible_montant = 9999
        with self.assertRaises(frappe.PermissionError):
            doc.save(ignore_permissions=True)
        with self.assertRaises(frappe.PermissionError):
            frappe.delete_doc(DP.DOCTYPE, doc.name, ignore_permissions=True)

    def test_choix_invalide_perimetre_fausse_et_guest_refuses(self):
        with self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "montant_libre", "x")
        self.d["commande"] = "AUTRE-COMMANDE"
        with self.assertRaises(frappe.ValidationError):
            DP.preparer(self.emp, 2026, self.commande)
        frappe.set_user("Guest")
        with self.assertRaises(frappe.PermissionError):
            DP.preparer(self.emp, 2026, self.commande)

    def test_aucune_ecriture_comptable_ni_versement_cree(self):
        types = ("Payment Entry", "Journal Entry", "GL Entry", "Prime Versee", "Arrete Prime")
        avant = {dt: frappe.db.count(dt) for dt in types}
        self._enregistrer("deduire_perte")
        self.assertEqual({dt: frappe.db.count(dt) for dt in types}, avant)

    def test_montant_confirme_reste_fige_jusqua_nouvelle_confirmation(self):
        p, ancien = self._enregistrer("annuler_prime")
        self.assertEqual((ancien["deduction_montant"], ancien["trimestre"]), (2.786, "Q3"))
        self.d["choix"][1].update(deduction=5, montant_apres=95)
        lu = DP.lire_decisions(self.emp, 2026)[self.commande]
        self.assertEqual(lu["deduction_montant"], 2.786)
        replay = DP.enregistrer(self.emp, 2026, self.commande, "annuler_prime", p["empreinte"])
        self.assertTrue(replay["idempotent"])
        self.assertEqual(replay["deduction_montant"], 2.786)
        _, nouveau = self._enregistrer("annuler_prime")
        self.assertFalse(nouveau["idempotent"])
        self.assertEqual(nouveau["deduction_montant"], 5)
        self.assertNotEqual(nouveau["name"], ancien["name"])
        self.assertEqual(frappe.get_doc(DP.DOCTYPE, ancien["name"]).deduction_montant, 2.786)

    def test_credit_ht_moins_perte_et_montants_annuels_figes_dans_lecture_et_rejeu(self):
        p, ancien = self._enregistrer("ht_moins_perte")
        self.assertEqual((ancien["deduction_montant"], ancien["base_annuelle_montant"], ancien["prime_cible_montant"]),
                         (-1, 100, 2))
        n = frappe.db.count(DP.DOCTYPE)
        # Changer uniquement la base annuelle ou la prime cible exige un nouvel
        # événement, même si la déduction trimestrielle reste identique.
        for champ, valeur in (("base_annuelle", 150), ("prime_cible", 3)):
            with self.subTest(champ=champ):
                self.d["choix"][0][champ] = valeur
                lu = DP.lire_decisions(self.emp, 2026)[self.commande]
                self.assertEqual((lu["base_annuelle_montant"], lu["prime_cible_montant"]),
                                 (ancien["base_annuelle_montant"], ancien["prime_cible_montant"]))
                replay = DP.enregistrer(self.emp, 2026, self.commande, "ht_moins_perte", p["empreinte"])
                self.assertTrue(replay["idempotent"])
                self.assertEqual(replay[champ + "_montant"], ancien[champ + "_montant"])
                p, nouveau = self._enregistrer("ht_moins_perte")
                n += 1
                self.assertFalse(nouveau["idempotent"])
                self.assertEqual(nouveau[champ + "_montant"], valeur)
                self.assertEqual(frappe.db.count(DP.DOCTYPE), n)
                self.assertEqual(frappe.get_doc(DP.DOCTYPE, ancien["name"]).get(champ + "_montant"),
                                 ancien[champ + "_montant"])
                ancien = nouveau

    def test_nouveaux_montants_serveur_ne_peuvent_pas_differer_de_apercu(self):
        original = DP._inserer
        for champ in ("base_annuelle_montant", "prime_cible_montant", "deduction_montant"):
            def alterer(doc):
                doc.set(champ, doc.get(champ) + 1)
                return original(doc)
            n = frappe.db.count(DP.DOCTYPE)
            with self.subTest(champ=champ), patch.object(DP, "_inserer", side_effect=alterer), \
                    self.assertRaises(frappe.ValidationError):
                self._enregistrer("ht_moins_perte")
            self.assertEqual(frappe.db.count(DP.DOCTYPE), n)

    def test_sans_effet_historique_lisible_mais_interdit_en_nouveau_choix(self):
        self.assertIn("sans_effet", frappe.get_meta(DP.DOCTYPE).get_field("decision").options.splitlines())
        self.assertNotIn("sans_effet", DP.CHOIX)
        p = DP.preparer(self.emp, 2026, self.commande)
        with self.assertRaises(frappe.ValidationError):
            DP.enregistrer(self.emp, 2026, self.commande, "sans_effet", p["empreinte"])
        self.d["choix"][0]["code"] = "sans_effet"
        with self.assertRaises(frappe.ValidationError):
            DP.preparer(self.emp, 2026, self.commande)

    def test_base_annuelle_et_prime_cible_non_negatives_finies_avec_zero_autres_choix(self):
        for champ in ("base_annuelle", "prime_cible"):
            for value in (-1, float("nan"), float("inf"), -float("inf"), "invalide", None, True):
                with self.subTest(champ=champ, value=value):
                    self.d = contexte(self.emp, self.commande)
                    self.d["choix"][0][champ] = value
                    with self.assertRaises(frappe.ValidationError):
                        DP.preparer(self.emp, 2026, self.commande)
        for index in (1, 2):
            self.d = contexte(self.emp, self.commande)
            self.d["choix"][index]["base_annuelle"] = 1
            with self.subTest(index=index), self.assertRaises(frappe.ValidationError):
                DP.preparer(self.emp, 2026, self.commande)
            self.d = contexte(self.emp, self.commande)
            self.d["choix"][index]["prime_cible"] = 1
            with self.subTest(index=index, champ="prime_cible"), self.assertRaises(frappe.ValidationError):
                DP.preparer(self.emp, 2026, self.commande)
        self.d = contexte(self.emp, self.commande)
        p = DP.preparer(self.emp, 2026, self.commande)
        self.assertEqual(p["choix"][2]["prime_cible"], 0)
        self.assertEqual(p["periodes_affectees"], ["Q3", "Annuelle"])

    def test_troisieme_choix_refuse_la_perte_seule_sans_annulation(self):
        choix = self.d["choix"][2]
        choix.update(deduction=175, montant_apres=-75)
        with self.assertRaises(frappe.ValidationError):
            DP.preparer(self.emp, 2026, self.commande)

    def test_montants_invalides_et_trimestre_invalide_refuses(self):
        for value in (-1, float("nan"), float("inf"), -float("inf"), "invalide", None, True):
            with self.subTest(value=value):
                self.d = contexte(self.emp, self.commande)
                self.d["choix"][1]["deduction"] = value
                with self.assertRaises(frappe.ValidationError):
                    DP.preparer(self.emp, 2026, self.commande)
        for champ in ("montant_avant", "montant_apres"):
            self.d = contexte(self.emp, self.commande)
            self.d["choix"][1][champ] = float("nan")
            with self.subTest(champ=champ), self.assertRaises(frappe.ValidationError):
                DP.preparer(self.emp, 2026, self.commande)
        self.d = contexte(self.emp, self.commande)
        self.d["trimestre"] = "Annuelle"
        with self.assertRaises(frappe.ValidationError):
            DP.preparer(self.emp, 2026, self.commande)
