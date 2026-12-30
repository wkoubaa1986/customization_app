"""Entrée sans tiers et dialogue d'encaissement du technicien, hors site."""
import json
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
    photo = ("data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk"
             "+A8AAQUBAScY42YAAAAASUVORK5CYII=")
    jour = "2026-12-29"

    def setUp(self):
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.get_value.return_value = None
        self.db.sql.return_value = [("D",)]
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="tech")))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        def refuser(message, *args):
            raise ValueError(message)

        self.enterContext(patch.object(frappe, "throw", side_effect=refuser))
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(), create=True))
        self.enterContext(patch.object(frappe.local, "message_log", [], create=True))
        self.journal = self.enterContext(patch.object(frappe, "log_error"))
        self.enterContext(patch.object(D, "nowdate", return_value=self.jour))
        self.roles = self.enterContext(patch.object(frappe, "only_for"))
        self.enterContext(patch.object(D, "_", str))
        self.enterContext(patch.object(sous_traitant, "employe_courant",
                                       return_value=frappe._dict(name="T", employee_name="Technicien")))
        self.externe = self.enterContext(patch.object(sous_traitant, "est_sous_traitant", return_value=False))
        self.lignes = [{"mode": "Espèces", "montant": 35}]
        self.especes = frappe._dict(name="PE", mode_of_payment="Espèces", paid_to="Espèces - A&S",
                                    paid_amount=35, received_amount=35, reference_no="ENC")
        self.lire = self.enterContext(patch.object(frappe, "get_all", return_value=[self.especes]))
        self.liens = self.enterContext(patch.object(caisse_paiements, "liens", return_value={}))
        self.decision = dict(caisse="Technicien", reception=self.jour, jour=self.jour)
        self.attributions = self.enterContext(patch.object(caisse_garde, "attributions",
                                                          return_value={"PE": self.decision}))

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
                                           ([], ["D"], 1), (self.lignes * 2, ["D"], 1),
                                           ([{"mode": "Virement"}], ["D"], 1),
                                           ([*self.lignes, {"mode": "Carte de crédit"}], ["D"], 1),
                                           (self.lignes, ["D", "D"], 1)):
            with self.assertRaises(ValueError):
                D._caisse_technicien("2026-12-29", lignes, selection, submit)
        self.db.sql.return_value = []
        with self.assertRaises(ValueError):
            D._caisse_technicien("2026-12-29", self.lignes, ["D"], 1)

    def test_chaque_piece_verifiee_meme_si_deux_cheques_de_meme_montant(self):
        lignes = [dict(mode="Chèque", montant=10, numero=n, banque="BIAT") for n in ("0123456", "0123457")]
        a = frappe._dict(name="A", mode_of_payment="Chèque", paid_to="Chèques - A&S", reference_no="0123456 - BIAT",
                         paid_amount=10, received_amount=10)
        b = frappe._dict(a, name="B", reference_no="0123457 - BIAT")
        self.lire.return_value = [b, a]
        self.attributions.return_value = {"A": self.decision, "B": self.decision}

        def verifier(noms):
            D._verifier_reception("ENC", "C", lignes, "Technicien", self.jour, noms)

        verifier(["A", "B"])
        self.journal.assert_not_called()
        self.assertEqual(self.lire.call_args.kwargs["filters"], dict(
            name=["in", ["A", "B"]], party_type="Customer", party="C", docstatus=1,
            payment_type="Receive", posting_date=self.jour, owner="tech"))
        self.db.rollback.assert_not_called()
        for noms, motif in (([], "nombre"), (["A"], "nombre"), (["A", "A"], "double"), (["A", "B", "C"], "nombre")):
            with self.assertRaisesRegex(ValueError, "Encaissement annulé"):
                verifier(noms)
            self.assertIn(motif, self.journal.call_args.kwargs["message"])
        for modif, motif in ((dict(reference_no=a.reference_no), "référence"), (dict(paid_to="Banque"), "compte"),
                             (dict(mode_of_payment="Espèces"), "mode"), (dict(paid_amount=9.999), "montant payé"),
                             (dict(received_amount=10.001), "montant reçu")):
            self.lire.return_value = [a, frappe._dict(b, **modif)]
            with self.subTest(modif=modif), self.assertRaisesRegex(ValueError, "Encaissement annulé"):
                verifier(["A", "B"])
            self.assertEqual(self.journal.call_args.kwargs["message"], f"Client C · ENC · {motif} non conforme")
        self.lire.return_value = [a]
        with self.assertRaises(ValueError):
            verifier(["A", "B"])
        self.assertIn("relecture", self.journal.call_args.kwargs["message"])
        self.lire.return_value = [a, b]
        self.liens.return_value = {"B": {"cloture": "CLO"}}
        with self.assertRaises(ValueError):
            verifier(["A", "B"])
        self.assertIn("clôture", self.journal.call_args.kwargs["message"])
        self.liens.return_value = {}
        for modif in (dict(caisse="Bureau"), dict(reception="hier"), dict(jour="demain"), dict(caisse=None)):
            self.attributions.return_value["B"] = dict(self.decision, **modif)
            with self.assertRaises(ValueError):
                verifier(["A", "B"])
            self.assertIn(next(iter(modif)), self.journal.call_args.kwargs["message"])
        del self.attributions.return_value["B"]
        with self.assertRaises(ValueError):
            verifier(["A", "B"])
        self.assertIn("attribution", self.journal.call_args.kwargs["message"])
        self.assertEqual(self.journal.call_count, self.db.rollback.call_count)

    def test_montants_intervertis_entre_deux_pieces(self):
        lignes = [dict(mode="Espèces", montant=10), dict(mode="Traite bancaire", montant=35, numero="1234", banque="")]
        traite = frappe._dict(name="TR", mode_of_payment="Traite bancaire LC", paid_to="Traite Bancaire - A&S",
                              reference_no="1234", paid_amount=10, received_amount=10)
        self.lire.return_value = [self.especes, traite]
        with self.assertRaisesRegex(ValueError, "Encaissement annulé"):
            D._verifier_reception("ENC", "C", lignes, "Technicien", self.jour, ["PE", "TR"])
        self.assertIn("association", self.journal.call_args.kwargs["message"])
        self.attributions.assert_not_called()
        self.db.rollback.assert_called_once()

    def test_trace_courte_sur_exception_et_annulation_meme_si_le_journal_echoue(self):
        self.especes.reference_no = "ENC-01"
        self.attributions.side_effect = RuntimeError("détail confidentiel")
        secours = self.enterContext(self.assertLogs(D.__name__, level="ERROR"))
        for panne in (None, OSError("journal indisponible")):
            self.journal.side_effect = panne
            frappe.local.message_log.append(dict(message="Message du script"))
            with self.assertRaisesRegex(ValueError, "^Encaissement annulé"):
                D._verifier_reception("ENC-01", "C-02", self.lignes, "Technicien", self.jour, ["PE"])
            trace = self.journal.call_args.kwargs["message"]
            for attendu in ("ENC-01", "C-02", "RuntimeError"):
                self.assertIn(attendu, trace)
            self.assertNotIn("confidentiel", trace)
            self.assertFalse(frappe.local.message_log)
        self.assertEqual(len(secours.output), 1)
        self.assertNotIn("confidentiel", secours.output[0])
        self.assertEqual(self.db.rollback.call_count, 2)
        self.db.commit.assert_not_called()

    def test_recherche_client_reservee_aux_roles_de_la_caisse(self):
        self.roles.side_effect = frappe.PermissionError
        with self.assertRaises(frappe.PermissionError):
            D.recherche_client("Customer", "client", "name", 0, 10, {})
        self.roles.assert_called_once_with(D.ROLES)
        self.db.sql.assert_not_called()

    def test_sans_drapeau_pas_de_dispense_ni_de_mode_du_bureau_ni_de_sous_traitant(self):
        args = dict(client="C", dettes=["D"], soumettre=1, montant=10, code_sans_photo="essai")
        with patch("customization_app.caisse_pieces.dispense_photo", return_value=True) as dispense:
            with self.assertRaisesRegex(ValueError, "photo"):
                D.encaisser(mode="Chèque", banque="B", n_cheque="1234567", **args)
            with self.assertRaisesRegex(ValueError, "Ma caisse"):
                D.encaisser(mode="Virement", n_cheque="ABC", **args)
            self.db.get_value.return_value = "CLO"
            with self.assertRaisesRegex(ValueError, "déjà comptée"):
                D.encaisser(mode="Espèces", **args)
            with self.assertRaisesRegex(ValueError, "Sélectionnez"):
                D.encaisser(mode="Espèces", **dict(args, soumettre=0))
            self.externe.return_value = True
            with self.assertRaisesRegex(ValueError, "internes"):
                D.encaisser(mode="Espèces", **args)
            dispense.assert_not_called()
        with patch.object(sous_traitant, "employe_courant", return_value=None):
            with self.assertRaisesRegex(ValueError, "internes"):
                D.encaisser(mode="Espèces", technicien=1, **args)
        self.db.commit.assert_not_called()

    def test_sans_image_valide_aucun_papier(self):
        for photo in ("data:application/pdf;base64,QQ==", "data:image/jpeg;base64,", "data:image/png;base64,QQ=="):
            with self.assertRaisesRegex(ValueError, "Ligne 2"):
                D._photo_technicien(photo, 2)

    def test_bureau_dispense_et_cinq_modes_sans_controle_de_caisse_mobile(self):
        doc = Mock(flags=frappe._dict())
        doc.name = "ENC"
        frappe.local.message_log.append(dict(message="Message du bureau"))
        lignes = [dict(mode="Espèces", montant=2),
                  dict(mode="Chèque", montant=2, n_piece="1234567", banque="B"),
                  dict(mode="Traite bancaire", montant=2, n_piece="0123"),
                  dict(mode="Virement", montant=2, n_piece="VIR"),
                  dict(mode="Carte de crédit", montant=2, n_piece="TPE")]
        with patch.object(sous_traitant, "employe_courant", return_value=None), \
                patch("customization_app.caisse_pieces.dispense_photo", return_value=True) as dispense, \
                patch("customization_app.caisse_pieces.tracer_dispense") as tracer, \
                patch.object(D, "_preparer", return_value=(doc, [], 10, 10)) as preparer:
            res = D.encaisser(client="C", paiements=lignes, soumettre=1, code_sans_photo="essai")
        dispense.assert_called_once_with("essai")
        tracer.assert_called_once_with("Encaissement Paiement", doc.name)
        self.assertEqual(preparer.call_args.kwargs["tolerance"], 0.001)
        self.assertIsNone(res["caisse"])
        self.assertNotIn("messages_techniques", res)
        self.assertEqual(frappe.local.message_log, [dict(message="Message du bureau")])
        doc.submit.assert_called_once()
        self.attributions.assert_not_called()
        self.db.commit.assert_called_once()

    def test_script_absent_ou_interrompu_pas_de_commit_ni_de_suivi_residuel(self):
        doc = Mock(flags=frappe._dict())
        self.enterContext(patch.object(D, "_preparer", return_value=(doc, [], 35, 35)))
        args = dict(client="C", dettes=["D"], soumettre=1, technicien=1, paiements=self.lignes)
        with self.assertRaisesRegex(ValueError, "Encaissement annulé"):
            D.encaisser(**args)
        self.db.rollback.assert_called_once()
        self.lire.assert_not_called()
        doc.submit.side_effect = RuntimeError("interruption")
        with self.assertRaisesRegex(RuntimeError, "interruption"):
            D.encaisser(**args)
        self.assertIsNone(D._pieces_creees.get())
        self.db.commit.assert_not_called()

    def test_encaissement_complet_client_distinct_du_nom_affiche(self):
        messages = frappe.local.message_log
        messages.extend([dict(message="Modification de l'ancienne Dette : D"), dict(message="Alerte")])
        appels = []
        jour = "2026-12-29"
        doc = frappe._dict(name="ENC", flags=frappe._dict(), dette_client=[], dettes_a_encaisser=[])
        doc.append = lambda champ, ligne: doc[champ].append(frappe._dict(ligne))
        doc.insert = lambda **kw: appels.append("insert")
        def soumettre():
            appels.append("submit")
            D.paiement_insere(self.especes)
        doc.submit = soumettre
        dette = frappe._dict(name="D", montant=35, motif="", party_name="Nom affiché", posting_date=jour)
        self.enterContext(patch.object(D, "_dettes", return_value=[dette]))
        self.enterContext(patch.object(frappe, "new_doc", return_value=doc))
        self.attributions.side_effect = lambda noms: appels.append("rapport") or {"PE": self.decision}
        self.db.commit.side_effect = lambda: appels.append("commit")
        args = dict(client="C", montant=35, mode="Espèces", dettes='["D"]', technicien=1, soumettre=1)
        res = D.encaisser(**args)
        self.roles.assert_called_once_with(D.ROLES)
        self.assertEqual(appels, ["insert", "submit", "rapport", "commit"])
        self.assertEqual(res["messages_techniques"], ["Alerte"])
        self.assertFalse(frappe.local.message_log)
        self.assertEqual((res["jour"], res["caisse"], res["valide"]), (jour, "Technicien", True))
        self.assertEqual(doc.dette_client[0].client, "C")
        self.assertEqual(doc.dettes_a_encaisser[0].emmeteur, "C")
        self.decision["caisse"] = "Bureau"
        with self.assertRaises(ValueError):
            D.encaisser(**args)
        self.db.commit.assert_called_once()
        self.db.rollback.assert_called_once()

    def test_mixte_partiel_photos_privees_et_avertissements_apres_commit(self):
        lignes = [dict(mode="Espèces", montant=35),
                  dict(mode="Traite bancaire", montant=5.125, n_piece="0012", photo=self.photo),
                  dict(mode="Chèque", montant=10, n_piece="0001234", banque="BIAT", photo=self.photo)]
        cheque = frappe._dict(name="CH", mode_of_payment="Chèque", paid_to="Chèques - A&S",
                              reference_no="0001234 - BIAT", paid_amount=10, received_amount=10)
        traite = frappe._dict(name="TR", mode_of_payment="Traite bancaire LC", paid_to="Traite Bancaire - A&S",
                              reference_no="0012", paid_amount=5.125, received_amount=5.125)
        self.lire.return_value = [cheque, traite, self.especes]
        self.attributions.return_value = {p.name: self.decision for p in self.lire.return_value}
        doc = frappe._dict(name="ENC", flags=frappe._dict(), dette_client=[], dettes_a_encaisser=[], insert=Mock())
        doc.append = lambda champ, ligne: doc[champ].append(frappe._dict(ligne))
        dette = frappe._dict(name="D", montant=60, motif="", posting_date=self.jour)
        self.enterContext(patch.object(D, "_dettes", return_value=[dette]))
        self.enterContext(patch.object(frappe, "new_doc", return_value=doc))
        fichier = self.enterContext(patch("frappe.utils.file_manager.save_file"))
        def soumettre():
            for i in range(67):
                frappe.local.message_log.append(frappe._dict(
                    message=f"Paiement <b>{i}</b> réaffecté", primary_action={"label": "Action"}))
            for p in self.lire.return_value:
                D.paiement_insere(p)
            D.paiement_insere(frappe._dict(name="DET", mode_of_payment="Dette non payée", paid_to=D.COMPTE_DETTES))
            D.paiement_insere(frappe._dict(cheque, name="COPIE", amended_from="ORIGINAL"))
        doc.submit = soumettre
        args = dict(client="C", dettes=["D"], soumettre=1, technicien=1, paiements=json.dumps(lignes))
        appels = []
        self.db.commit.side_effect = lambda: appels.append("commit")
        def verifier(p):
            appels.append(p["numero"])
            frappe.local.message_log.append(dict(message="Message après le commit"))
            return ["À contrôler"]
        self.enterContext(patch.object(D, "_verifier_photo", side_effect=verifier))
        res = D.encaisser(**args)
        self.assertEqual(appels, ["commit", "0012", "0001234"])
        self.assertEqual(res["avertissements"], ["À contrôler"] * 2)
        self.assertEqual(res["messages_techniques"], [f"Paiement {i} réaffecté" for i in range(67)]
                         + ["Message après le commit"] * 2)
        self.assertFalse(frappe.local.message_log)
        self.assertEqual((res["total_paiements"], res["restant"]), (50.125, 9.875))
        self.assertEqual([p["piece"] for p in res["allocation"]], ["", "0012", "0001234 - BIAT"])
        self.assertEqual(fichier.call_count, 2)
        for appel in fichier.call_args_list:
            self.assertEqual(appel.args[2:], ("Encaissement Paiement", "ENC"))
            self.assertEqual(appel.kwargs, {"is_private": 1})
        self.assertIsNone(D._pieces_creees.get())
        self.attributions.return_value["TR"] = dict(self.decision, caisse="Autre")
        with self.assertRaisesRegex(ValueError, "Encaissement annulé"):
            D.encaisser(**args)
        self.db.rollback.assert_called_once()
        self.assertEqual(appels, ["commit", "0012", "0001234"])
        self.assertIsNone(D._pieces_creees.get())
        lignes[0]["montant"] += 9.876
        with self.assertRaisesRegex(ValueError, "dépasse"):
            D.encaisser(**dict(args, paiements=lignes))
        lignes[0]["montant"] = 35
        lignes[2]["photo"] = "data:image/jpeg;base64,"
        with self.assertRaisesRegex(ValueError, "Ligne 3"):
            D.encaisser(**dict(args, paiements=lignes))
        self.assertEqual(doc.insert.call_count, 2)
