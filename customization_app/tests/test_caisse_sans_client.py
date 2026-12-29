"""Entrée sans tiers et dialogue d'encaissement du technicien, hors site."""
import re
import sqlite3
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import argent_liquide as AL, caisse_collecte as CC, caisse_regularisations as REG
from customization_app import caisse_encaissement_dettes as D, caisse_garde, caisse_paiements, caisse_sans_client as SC
from customization_app import rapport_caisse_journaliere as rapport, sous_traitant


class TestApport(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(patch.object(frappe.utils, "get_fullname", side_effect=str))

    def test_sens_et_absence_de_tiers(self):
        self.assertEqual(SC.lignes(58.335), [
            {"account": "Espèces - A&S", "debit_in_account_currency": 58.335},
            {"account": "Compte temporaire - compte  d'overture - A&S", "credit_in_account_currency": 58.335},
        ])
        for valeur in (0, -1, 1.0001, "nan", "inf", "abc"):
            with self.subTest(valeur=valeur), self.assertRaises(ValueError):
                SC.lignes(valeur)

    def test_outil_et_reference_reservee(self):
        self.enterContext(patch.object(CC, "_caisse_de", return_value="Caisse A"))
        self.enterContext(patch.object(CC, "caisses_partenaires", return_value=set()))
        self.enterContext(patch.object(CC, "caisses_sous_traitants", return_value=set()))
        self.enterContext(patch.object(CC, "config", return_value={}))
        self.enterContext(patch.object(rapport, "noms_caisses", return_value=["Caisse A"]))
        self.enterContext(patch.object(AL, "apports_depuis", return_value=frappe.utils.getdate("2026-11-26")))
        self.db.get_value.side_effect = lambda dt, *a, **k: 1 if dt == "User" else None
        je = frappe._dict(name="JE", flags=frappe._dict(), accounts=[], insert=Mock(), submit=Mock())
        je.append = lambda k, ligne: je[k].append(ligne)
        with patch.object(frappe, "new_doc", return_value=je):
            self.assertEqual(SC.enregistrer("a", "2026-12-29", 10, "Motif"), "JE")
        self.assertEqual((je.user_remark, je.cheque_no, str(je.posting_date)),
                         ("Motif", SC.PREFIXE + "Caisse A", "2026-12-29"))
        self.assertEqual(je.accounts, SC.lignes(10))
        je.submit.assert_called_once()
        self.db.commit.assert_not_called()
        REG.controler_ecriture_especes(je)
        je.flags.clear()
        with patch.object(frappe, "throw", side_effect=ValueError), self.assertRaises(ValueError):
            REG.controler_ecriture_especes(je)
        with self.assertRaises(ValueError):
            SC.enregistrer("a", "2026-12-29", 10, " ")
        self.db.get_value.side_effect = lambda dt, *a, **kw: 1 if dt == "User" else "CLO"
        with self.assertRaisesRegex(ValueError, "comptée"):
            SC.enregistrer("a", "2026-12-29", 10, "Motif")

    def test_relecture_par_jour_et_caisse_sans_confondre_les_autres_ecritures(self):
        # Exécuter les deux requêtes d'apports, même quand la création est le lendemain.
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.create_function("GREATEST", 2, max)
        db.executescript("""
            CREATE TABLE `tabJournal Entry` (name, posting_date, creation, docstatus, company, owner, cheque_no);
            CREATE TABLE `tabJournal Entry Account` (parent, account, debit_in_account_currency, credit_in_account_currency, party);
        """)
        for nom in ("JE", "manuelle", "annulée", "tiers", "banque"):
            db.execute("INSERT INTO `tabJournal Entry` VALUES (?,?,?,?,?,?,?)",
                       (nom, "2026-12-29", "2026-12-30", 2 if nom == "annulée" else 1, SC.COMPANY, "B",
                        "" if nom in ("manuelle", "banque") else SC.PREFIXE + "A"))
            db.executemany("INSERT INTO `tabJournal Entry Account` VALUES (?,?,?,?,?)", [
                (nom, AL.COMPTE_ESPECES, 58.335, 0, None),
                (nom, "BIAT - A&S" if nom == "banque" else SC.DEFAULT_DEBIT_ACCOUNT, 0, 58.335,
                 "Client" if nom == "tiers" else None),
            ])

        def sql(req, params, **kwargs):
            req = re.sub(r"%\((\w+)\)s", r":\1", req)
            return [frappe._dict(r) for r in db.execute(req, {k: str(v) for k, v in params.items()})]

        self.db.sql.side_effect = sql
        self.enterContext(patch.object(AL, "apports_depuis", return_value=frappe.utils.getdate("2026-11-26")))
        self.enterContext(patch.object(CC, "caisses_partenaires", return_value=set()))
        self.enterContext(patch.object(CC, "_caisse_de", side_effect=str))
        self.enterContext(patch.object(rapport, "noms_caisses", return_value=["A", "B"]))
        jour = AL.apports("2026-12-29", "2026-12-29")
        self.assertEqual([(a["name"], a["caisse"], a["montant"]) for a in jour], [("JE", "A", 58.335)])
        lendemain = AL.apports("2026-12-30", "2026-12-30")
        self.assertEqual([(a["name"], a["caisse"]) for a in lendemain], [("banque", "B")])
        activite = CC.activite_par_caisse({}, jour)["A"]
        self.assertTrue(CC.caisse_active(activite))
        self.assertIn("sans client", CC.resume_activite(activite))
        self.assertFalse(activite["par_mode"])

    def test_pas_de_seconde_entree_ni_anomalie_chez_le_collecteur(self):
        je = frappe._dict(name="JE", sortie=-58.335, contre=SC.DEFAULT_DEBIT_ACCOUNT, posting_date="2026-12-29")
        collecte = frappe._dict(collecte_par="R", collecte_le="2026-12-29", especes_recues=2334.6)
        self.db.sql.side_effect = [[collecte], [], [], [je]]
        with patch.object(CC, "_caisse_de", return_value="Responsable"), patch.object(AL, "_reglage", return_value=10000):
            lignes, _, _ = AL._collecteurs("2026-12-30", {"responsable": "R"}, {"JE"})
        self.assertEqual(lignes[0]["detient"], 2334.6)
        self.assertFalse(lignes[0].get("entrees_manuelles"))


class TestTechnicien(unittest.TestCase):
    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.get_value.return_value = None
        self.db.sql.return_value = [("D",)]
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="tech")))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(patch.object(frappe, "throw", side_effect=ValueError))
        self.enterContext(patch.object(D, "_", str))
        self.enterContext(patch.object(sous_traitant, "employe_courant",
                                       return_value=frappe._dict(name="T", employee_name="Technicien")))
        self.externe = self.enterContext(patch.object(sous_traitant, "est_sous_traitant", return_value=False))
        self.lignes = [{"mode": "Espèces", "montant": 35}]

    def test_sa_caisse_du_jour_uniquement(self):
        self.assertEqual(D._caisse_technicien("2026-12-29", self.lignes, '["D"]', 1), "Technicien")
        self.db.get_value.return_value = "CLO"
        with self.assertRaises(ValueError):
            D._caisse_technicien("2026-12-29", self.lignes, ["D"], 1)
        self.db.get_value.return_value = None
        self.externe.return_value = True
        with self.assertRaises(ValueError):
            D._caisse_technicien("2026-12-29", self.lignes, ["D"], 1)

    def test_ni_brouillon_ni_selection_perimee_ni_autre_mode(self):
        for lignes, selection, submit in ((self.lignes, ["D"], 0), (self.lignes, [], 1),
                                           ([{"mode": "Chèque"}], ["D"], 1), (self.lignes, ["D", "D"], 1)):
            with self.assertRaises(ValueError):
                D._caisse_technicien("2026-12-29", lignes, selection, submit)
        self.db.sql.return_value = []
        with self.assertRaises(ValueError):
            D._caisse_technicien("2026-12-29", self.lignes, ["D"], 1)

    def test_verdict_seulement_si_paiement_unique_dans_sa_caisse(self):
        jour = "2026-12-29"
        with patch.object(frappe, "get_all", return_value=["P"]) as lire, \
                patch.object(caisse_paiements, "liens", return_value={}), \
                patch.object(caisse_garde, "attributions", return_value={"P": {"caisse": "T", "reception": jour}}):
            D._verifier_reception("ENC", "C", 35, "T", jour)
            self.assertEqual(lire.call_args.kwargs["filters"]["owner"], "tech")
            with self.assertRaises(ValueError):
                D._verifier_reception("ENC", "C", 35, "Bureau", jour)
            lire.return_value = []
            with self.assertRaises(ValueError):
                D._verifier_reception("ENC", "C", 35, "T", jour)

    def test_encaissement_complet_client_distinct_du_nom_affiche(self):
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(), create=True))
        messages = [dict(message="Modification de l'ancienne Dette : D"), dict(message="Alerte")]
        self.enterContext(patch.object(frappe.local, "message_log", messages, create=True))
        appels = []
        jour = "2026-12-29"
        doc = frappe._dict(name="ENC", flags=frappe._dict(), dette_client=[], dettes_a_encaisser=[])
        doc.append = lambda champ, ligne: doc[champ].append(frappe._dict(ligne))
        doc.insert = lambda **kw: appels.append("insert")
        doc.submit = lambda: appels.append("submit")
        dette = frappe._dict(name="D", montant=35, motif="", party_name="Nom affiché", posting_date=jour)
        self.enterContext(patch.object(D, "nowdate", return_value=jour))
        self.enterContext(patch.object(D, "_dettes", return_value=[dette]))
        self.enterContext(patch.object(frappe, "new_doc", return_value=doc))
        roles = self.enterContext(patch.object(frappe, "only_for"))
        self.enterContext(patch.object(frappe, "get_all", return_value=["PE"]))
        self.enterContext(patch.object(caisse_paiements, "liens", return_value={}))
        decision = dict(caisse="Technicien", reception=jour)
        self.enterContext(patch.object(caisse_garde, "attributions",
                                       side_effect=lambda noms: appels.append("rapport") or {"PE": decision}))
        self.db.commit.side_effect = lambda: appels.append("commit")
        args = dict(client="C", montant=35, mode="Espèces", dettes='["D"]', technicien=1, soumettre=1)
        res = D.encaisser(**args)
        roles.assert_called_once_with(D.ROLES)
        self.assertEqual(appels, ["insert", "submit", "rapport", "commit"])
        self.assertEqual(messages, [dict(message="Alerte")])
        self.assertEqual((res["jour"], res["caisse"], res["valide"]), (jour, "Technicien", True))
        self.assertEqual(doc.dette_client[0].client, "C")
        self.assertEqual(doc.dettes_a_encaisser[0].emmeteur, "C")
        decision["caisse"] = "Bureau"
        with self.assertRaises(ValueError):
            D.encaisser(**args)
        self.db.commit.assert_called_once()
