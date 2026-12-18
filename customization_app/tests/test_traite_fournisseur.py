"""Traites de « Factures à payer ». Exerce la saisie et la répartition sans site."""
from inspect import unwrap
import json
import sqlite3
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import caisse_depenses as C, caisse_pieces as pieces
from customization_app import ma_caisse, rapport_caisse_journaliere as rapport


def traite(**champs):
    return {"mode": C.MODE_TRAITE, "n_piece": "0123456", "echeance": "2027-01-03",
            "photo": "photo-test", "montant": 90.123, **champs}


class TestTraite(unittest.TestCase):
    def setUp(self):
        def refus(message, *args, **kwargs):
            raise frappe.ValidationError(message)

        self.enterContext(patch.object(frappe, "throw", side_effect=refus))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(patch.object(C, "_", lambda texte: texte))
        self.enterContext(patch.object(pieces, "_", lambda texte: texte))

    def test_numero_et_echeance(self):
        for numero in ("", "123", "12a34", "0" * 21):
            with self.subTest(numero=numero), self.assertRaisesRegex(frappe.ValidationError, "4 à 20"):
                C._valider_reglements([traite(n_piece=numero)])
        for jour in (None, "", "2026-02-29", "0000-00-00", "2026", "inconnu"):
            with self.subTest(jour=jour), self.assertRaisesRegex(frappe.ValidationError, "échéance"):
                C._valider_reglements([traite(echeance=jour)])
        for numero in ("0001", "9" * 20):
            ligne, = C._valider_reglements([traite(n_piece=numero, banque="BIAT")])
            self.assertEqual((ligne["numero"], ligne["banque"]), (numero, "Zitouna"))

    def test_photo_ou_dispense_seulement_pour_les_factures(self):
        with self.assertRaisesRegex(frappe.ValidationError, "photo"):
            C._valider_reglements([traite(photo=None)])
        self.assertTrue(C._valider_reglements([traite(photo=None)], dispense=True))
        self.assertEqual(C.motif_refus_reglement(C.MODE_TRAITE, "0123456", "", None, "2027-01-03"), "")

    def test_doublon_meme_si_la_banque_change(self):
        with self.assertRaisesRegex(frappe.ValidationError, "deux fois"):
            C._valider_reglements([traite(), traite(n_piece=" 0123456 ", banque="BIAT")])
        cheque = dict(mode="Chèque", montant=20, n_piece="0123456", banque="Zitouna", photo="photo-test")
        self.assertEqual(len(C._valider_reglements([traite(), cheque])), 2)

    def _preparer(self):
        self.documents = []

        def creer(dt):
            doc = frappe._dict(doctype=dt, name=f"DOC-{len(self.documents)}", flags=frappe._dict(),
                               accounts=[], references=[], insert=Mock(), submit=Mock(), _submit=Mock())
            doc.append = lambda champ, ligne: doc[champ].append(frappe._dict(ligne))
            doc.set = doc.__setitem__
            self.documents.append(doc)
            return doc

        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.sql.return_value = [frappe._dict(name=nom, supplier="Test", outstanding_amount=mt,
                                                 posting_date="2026-12-" + jour, company="Test")
                                    for nom, mt, jour in (("A", 30, "02"), ("B", 40.123, "03"), ("C", 20, "01"))]
        self.enterContext(patch.object(frappe, "get_meta"))
        self.enterContext(patch.object(frappe, "new_doc", side_effect=creer))
        self.enterContext(patch.object(frappe, "only_for"))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="Test")))
        self.enterContext(patch.object(C, "nowdate", return_value="2026-12-18"))
        self.enterContext(patch.object(pieces, "_code_attendu", return_value="test"))
        self.enterContext(patch.object(pieces, "avertissements", return_value=[]))
        self.trace = self.enterContext(patch.object(pieces, "tracer_dispense"))
        self.photo = self.enterContext(patch.object(C, "_attacher"))
        self.ordre = self.enterContext(patch("bank_retenue_sync.expenses.ordres.creer_ordre",
                                             return_value=frappe._dict(name="OP-1")))

    def _payer(self, lignes, code=None):
        return unwrap(C.payer_factures)("Test", '["B","C","A"]', json.dumps(lignes), code)

    def test_une_traite_trois_factures_fifo_une_photo_un_ordre(self):
        self._preparer()
        resultat = self._payer([traite()])
        je, = self.documents
        self.assertEqual((je.doctype, je.cheque_no, je.cheque_date, je.mode_of_payment),
                         ("Journal Entry", "0123456", "2027-01-03", C.MODE_PAIEMENT_TRAITE))
        je.submit.assert_called_once()
        self.assertEqual(je.posting_date, "2026-12-18")
        self.assertEqual([(a.reference_name, a.debit_in_account_currency) for a in je.accounts[:-1]],
                         [("C", 20), ("A", 30), ("B", 40.123)])
        for ligne in je.accounts[:-1]:
            self.assertEqual((ligne.account, ligne.party_type, ligne.party, ligne.reference_type),
                             (C.COMPTE_CREDITEURS, "Supplier", "Test", "Purchase Invoice"))
        self.assertEqual(je.accounts[-1], {"account": C.COMPTE_DECOUVERT, "credit_in_account_currency": 90.123})
        self.assertIn("Règlement fournisseur depuis la caisse (Traite bancaire n° 0123456) — C, A, B", je.user_remark)
        self.assertIn("Saisie caisse par Test", je.user_remark)
        self.assertEqual(C.parser_traites(je.user_remark), [
            dict(numero="0123456", banque="Zitouna", montant=90.123, echeance="2027-01-03")])
        self.photo.assert_called_once_with("photo-test", "traite-0123456.jpg", "Journal Entry", je.name)
        self.trace.assert_not_called()
        self.ordre.assert_called_once()
        ordre = self.ordre.call_args.kwargs
        self.assertEqual((ordre["compte_banque"], ordre["journal_entry"], ordre["type_depense"],
                          ordre["date_prevue"], ordre["beneficiaire"], ordre["montant"]),
                         (C.COMPTE_ZITOUNA, je.name, C.MODE_TRAITE, je.cheque_date, "Test", 90.123))
        self.assertEqual(resultat["pieces"][0]["ordres_traites"], ["OP-1"])
        self.assertEqual(resultat["restant"], 0)

    def test_mixte_et_dispense_sur_la_bonne_piece(self):
        self._preparer()
        resultat = self._payer([{"mode": "Espèces", "montant": 10}, traite(montant=80.123, photo=None)], "test")
        pe, je = self.documents
        self.assertEqual((pe.doctype, pe.paid_from, pe.paid_amount, pe[C.CHAMP_REGLEMENT]),
                         ("Payment Entry", C.COMPTE_ESPECES, 10, 1))
        self.assertEqual(pe.references[0].reference_name, "C")
        self.assertEqual(je.accounts[0].debit_in_account_currency, 10)
        self.assertEqual(je.accounts[-1].credit_in_account_currency, 80.123)
        self.trace.assert_called_once_with("Journal Entry", je.name)
        self.photo.assert_not_called()
        self.assertEqual([p["mode"] for p in resultat["pieces"]], ["Espèces", C.MODE_TRAITE])
        self.db.commit.assert_called_once()

    def test_grande_selection_soumise_dans_la_transaction(self):
        self._preparer()
        self.db.sql.return_value = [frappe._dict(name=str(i), supplier="Test", outstanding_amount=1,
                                                 posting_date="2026-12-01", company="Test") for i in range(100)]
        unwrap(C.payer_factures)("Test", [str(i) for i in range(100)], [traite(montant=100)])
        self.assertEqual(len(self.documents[0].accounts), 101)
        self.documents[0]._submit.assert_called_once()
        self.documents[0].submit.assert_not_called()

    def test_dispense_refusee_avant_toute_ecriture(self):
        self._preparer()
        with patch.object(frappe, "log_error"), self.assertRaisesRegex(frappe.ValidationError, "incorrect"):
            self._payer([traite(photo=None)], "invalide")
        self.assertFalse(self.documents)
        self.db.commit.assert_not_called()

    def test_pas_de_commit_si_l_ordre_manque(self):
        self._preparer()
        self.ordre.return_value = None
        with self.assertRaisesRegex(frappe.ValidationError, "ordre"):
            self._payer([traite()])
        self.db.commit.assert_not_called()

    def test_rapport_traite_emise_hors_especes(self):
        self._preparer()
        self._payer([traite()])
        je, = self.documents
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript("""
            CREATE TABLE `tabJournal Entry`(name, posting_date, owner, cheque_no, user_remark,
                                           mode_of_payment, docstatus, creation, pay_to_recd_from);
            CREATE TABLE `tabJournal Entry Account`(parent, account, credit_in_account_currency, idx);
        """)
        for nom, remarque, compte, statut in (
                (je.name, je.user_remark, C.COMPTE_DECOUVERT, 1),
                ("annulée", je.user_remark, C.COMPTE_DECOUVERT, 2),
                ("hors caisse", C.libelle_traite(traite(n_cheque=je.cheque_no)), C.COMPTE_DECOUVERT, 1),
                ("transfert", "Débit de la traite", C.COMPTE_ZITOUNA, 1)):
            db.execute("INSERT INTO `tabJournal Entry` VALUES (?, ?, 'Test', ?, ?, ?, ?, 1, 'Fournisseur test')",
                       (nom, je.posting_date, je.cheque_no, remarque, je.mode_of_payment, statut))
            db.execute("INSERT INTO `tabJournal Entry Account` VALUES (?, ?, ?, 1)", (nom, compte, 90.123))

        def executer(sql, params, **kwargs):
            if "tabJournal Entry" not in sql:
                return []
            return [frappe._dict(r) for r in db.execute(sql.replace("%s", "?").replace("%%", "%"), params)]

        self.db.sql.side_effect = executer
        with patch.object(frappe, "get_all", return_value=[]):
            lignes = rapport._depenses_caisse(je.posting_date, je.posting_date, {})
        self.assertEqual([(l["type"], l["mode"], l["montant"]) for l in lignes],
                         [(C.TYPE_REGLEMENT, C.MODE_TRAITE, 90.123)])
        self.assertIn("Fournisseur test", lignes[0]["description"])
        periode = dict(comptage=None, remise=None, debut=je.posting_date, en_main=[], ecarts=[])
        solde = ma_caisse._especes("Test", periode, {"depenses": {"lignes": lignes}}, [], je.posting_date)
        self.assertEqual((solde["depenses"], solde["especes"]), (0, 0))
