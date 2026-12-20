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
            "photo": "photo-test", "banque": "Zitouna", "montant": 90.123, **champs}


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
            self.assertEqual((ligne["numero"], ligne["banque"]), (numero, "BIAT"))

    def test_banque_obligatoire_pour_chaque_traite(self):
        for banque in ("", None, "Autre", "BIAT ou Zitouna"):
            with self.subTest(banque=banque), self.assertRaisesRegex(frappe.ValidationError, "Zitouna ou BIAT"):
                C._valider_reglements([traite(), traite(n_piece="1234", banque=banque)])

    def test_photo_ou_dispense_seulement_pour_les_factures(self):
        with self.assertRaisesRegex(frappe.ValidationError, "photo"):
            C._valider_reglements([traite(photo=None)])
        self.assertTrue(C._valider_reglements([traite(photo=None)], dispense=True))
        self.assertEqual(C.motif_refus_reglement(C.MODE_TRAITE, "0123456", "BIAT", None, "2027-01-03"), "")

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
        # Base simulée : aucune traite déjà enregistrée sous ce numéro (cf. TestAnnulationTraite).
        self.deja = self.enterContext(patch.object(C, "traite_deja_emise", return_value=None))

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

    def test_fractionnement_des_traites_de_depense_par_banque(self):
        self._preparer()
        regs = C._paiements_normalises(60, None, paiements=[
            traite(montant=30, n_cheque="00101", banque="biat"),
            traite(montant=30, n_cheque="00102", banque="Banque Zitouna")])
        self.assertEqual([r["banque"] for r in regs], ["BIAT", "Zitouna"])
        self.assertEqual([l["account"] for l in C._lignes_credit(regs)], [C.COMPTE_DECOUVERT] * 2)
        mentions = C._remarques_paiements([], regs)
        self.assertEqual(mentions[1::2], ["Payé depuis : BIAT", "Payé depuis : Zitouna"])
        C._ordres_traites(regs, frappe._dict(name="JE"), "Test")
        self.assertEqual([a.kwargs["compte_banque"] for a in self.ordre.call_args_list],
                         [C.COMPTE_BIAT, C.COMPTE_ZITOUNA])
        credits = [frappe._dict(
            name="JE", compte_credit=C.COMPTE_DECOUVERT, user_remark="\n".join(mentions),
            credit=30, cheque_no="Dépense caisse — Test")] * 3
        self.db.sql.side_effect = lambda sql, *a, **k: credits if "tabJournal Entry" in sql else []
        with patch.object(frappe, "get_all", return_value=[]):
            lignes = rapport._depenses_caisse("2026-12-01", "2026-12-01", {})
        self.assertEqual([l["banque"] for l in lignes], ["BIAT", "Zitouna"])

    def test_rapport_traite_emise_hors_especes(self):
        self._preparer()
        self._payer([traite(banque="BIAT")])
        je, = self.documents
        self.assertIn("Payé depuis : BIAT", je.user_remark)
        self.assertEqual(self.ordre.call_args.kwargs["compte_banque"], C.COMPTE_BIAT)
        self.assertIn("Bq BIAT", self.ordre.call_args.kwargs["libelle"])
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
        self.assertIn("BIAT", lignes[0]["description"])
        periode = dict(comptage=None, remise=None, debut=je.posting_date, en_main=[], ecarts=[])
        solde = ma_caisse._especes("Test", periode, {"depenses": {"lignes": lignes}}, [], je.posting_date)
        self.assertEqual((solde["depenses"], solde["especes"]), (0, 0))


class TestAnnulationTraite(unittest.TestCase):
    """Liste des traites en attente, « ↩ Annuler », numéro déjà enregistré (19/12/2026)."""

    REMARQUE = C.PREFIXE_TRAITE_FOURNISSEUR + "0123456) — A, B\nTraite N° 0123456 - Bq Zitouna"

    def setUp(self):
        def refus(message, *args, **kwargs):
            raise frappe.ValidationError(message)

        self.enterContext(patch.object(frappe, "throw", side_effect=refus))
        self.enterContext(patch.object(C, "_", lambda texte: texte))
        self.enterContext(patch.object(frappe, "only_for"))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="Test")))
        self.enterContext(patch.object(frappe.utils, "get_fullname", return_value="Test"))
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.enterContext(patch.object(C, "_factures_de_l_ecriture",
                                       return_value=[dict(facture="A", bill_no="1", montant=30.0)]))

    def test_fonctions_pures(self):
        self.assertTrue(C.est_traite_fournisseur(self.REMARQUE))
        self.assertFalse(C.est_traite_fournisseur("Dépense caisse — achat\nTraite N° 0123456"))
        self.assertFalse(C.est_traite_fournisseur(None))
        self.assertEqual(C.numero_de_l_ordre("ACC-JV-1|0123456"), "0123456")
        self.assertEqual(C.numero_de_l_ordre("", " 0999 "), "0999")
        self.assertEqual(C.numero_de_l_ordre(None), "")
        self.assertEqual(C.etat_traite(1, self.REMARQUE), C.TRAITE_A_ANNULER)
        self.assertEqual(C.etat_traite(1, "Dépense caisse — achat"), C.TRAITE_DEPENSE)
        for docstatus in (None, 0, 2):
            self.assertEqual(C.etat_traite(docstatus, self.REMARQUE), C.TRAITE_A_RETIRER)

    def test_attente_lit_la_banque_de_l_ordre_meme_si_la_photo_dit_autre_chose(self):
        lignes = [self._ordre(compte_banque=C.COMPTE_BIAT), self._ordre(name="OP-2", compte_banque=C.COMPTE_ZITOUNA),
                  self._ordre(name="OP-3", compte_banque=None)]
        self.db.get_value.return_value = self._ecriture()
        with patch.object(frappe, "get_all", return_value=lignes) as lecture, \
                patch.object(C, "comptes_banque_societe", return_value=C.choisir_comptes_banque([])):
            self.assertEqual([t["banque"] for t in C.traites_en_attente()], ["BIAT", "Zitouna", "Zitouna"])
        self.assertIn("compte_banque", lecture.call_args.kwargs["fields"])
        self.db.set_value.assert_not_called()

    def test_messages_du_numero_deja_enregistre(self):
        vivant = C.message_traite_deja_emise("0123456", dict(ordre="OP-1", journal_entry="JV-1", statut="En attente"))
        self.assertIn("↩ Annuler", vivant)
        self.assertIn("OP-1", vivant)
        debitee = C.message_traite_deja_emise("0123456", dict(ordre="OP-1", journal_entry="JV-2", statut="Vire"))
        self.assertIn("déjà débitée", debitee)
        main = C.message_traite_deja_emise("0123456", dict(ordre=None, journal_entry="JV-3", statut=None))
        self.assertIn("saisie à la main", main)
        self.assertIn("JV-3", main)

    def test_numero_deja_enregistre_refuse_avant_toute_ecriture(self):
        self.enterContext(patch.object(C, "_controler_champ_reglement"))
        self.enterContext(patch.object(pieces, "_code_attendu", return_value="test"))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(patch.object(pieces, "_", lambda texte: texte))
        nouveau = self.enterContext(patch.object(frappe, "new_doc"))
        self.enterContext(patch.object(C, "traite_deja_emise",
                                       return_value=dict(ordre="OP-1", journal_entry="JV-1", statut="En attente")))
        with self.assertRaisesRegex(frappe.ValidationError, "déjà enregistrée"):
            unwrap(C.payer_factures)("Test", '["A"]', json.dumps([traite()]), None)
        nouveau.assert_not_called()
        self.db.sql.assert_not_called()

    def _ordre(self, **champs):
        ordre = frappe._dict(name="OP-1", source_regle=C.SOURCE_ORDRE_TRAITE, type_depense=C.MODE_TRAITE,
                             statut="En attente", journal_entry="JV-1", periode="JV-1|0123456",
                             beneficiaire="Test", montant=30.0, date_prevue="2027-01-03", add_comment=Mock())
        ordre.update(champs)
        return ordre

    def _ecriture(self, docstatus=1, remarque=None):
        return frappe._dict(name="JV-1", docstatus=docstatus, cheque_no="0123456", flags=frappe._dict(),
                            user_remark=self.REMARQUE if remarque is None else remarque,
                            cancel=Mock(), add_comment=Mock())

    def _annuler(self, ordre, ecriture):
        self.db.exists.return_value = ecriture is not None
        docs = {C.DOCTYPE_ORDRE: ordre, "Journal Entry": ecriture}
        with patch.object(frappe, "get_doc", side_effect=lambda dt, *a, **k: docs[dt]):
            return unwrap(C.annuler_traite)("OP-1")

    def test_annuler_annule_l_ecriture_et_l_ordre(self):
        ordre, ecriture = self._ordre(), self._ecriture()
        resultat = self._annuler(ordre, ecriture)
        ecriture.cancel.assert_called_once()
        self.assertTrue(ecriture.flags.ignore_permissions)
        self.db.set_value.assert_called_once_with(C.DOCTYPE_ORDRE, "OP-1", "statut", "Annule")
        ordre.add_comment.assert_called_once()
        ecriture.add_comment.assert_called_once()
        self.assertEqual((resultat["numero"], resultat["ecriture_annulee"], resultat["factures"][0]["facture"]),
                         ("0123456", True, "A"))

    def test_ecriture_deja_annulee_seul_l_ordre_part(self):
        for ecriture in (self._ecriture(docstatus=2), None):
            with self.subTest(ecriture=bool(ecriture)):
                self.db.set_value.reset_mock()
                ordre = self._ordre()
                resultat = self._annuler(ordre, ecriture)
                if ecriture:
                    ecriture.cancel.assert_not_called()
                self.db.set_value.assert_called_once_with(C.DOCTYPE_ORDRE, "OP-1", "statut", "Annule")
                self.assertFalse(resultat["ecriture_annulee"])
                self.assertIn("déjà annulée", ordre.add_comment.call_args.args[1])

    def test_refus(self):
        cas = ((self._ordre(statut="Vire"), self._ecriture(), "débitée"),
               (self._ordre(statut="Annule"), self._ecriture(), "déjà annulée"),
               (self._ordre(source_regle="calendrier"), self._ecriture(), "pas une traite"),
               (self._ordre(type_depense="Loyer"), self._ecriture(), "pas une traite"),
               (self._ordre(), self._ecriture(remarque="Dépense caisse — achat"), "dépense de caisse"))
        for ordre, ecriture, motif in cas:
            with self.subTest(motif=motif), self.assertRaisesRegex(frappe.ValidationError, motif):
                self._annuler(ordre, ecriture)
            ecriture.cancel.assert_not_called()
            self.db.set_value.assert_not_called()

    def test_annulation_depuis_la_fiche_de_l_ecriture(self):
        ordre = self._ordre()
        with patch.object(frappe, "get_all", return_value=["OP-1"]) as lus, \
                patch.object(frappe, "get_doc", return_value=ordre):
            C.je_annuler_ordre_traite(frappe._dict(name="JV-1", user_remark=self.REMARQUE))
            self.assertEqual(lus.call_args.kwargs["filters"],
                             {"journal_entry": "JV-1", "source_regle": C.SOURCE_ORDRE_TRAITE, "statut": "En attente"})
            self.db.set_value.assert_called_once_with(C.DOCTYPE_ORDRE, "OP-1", "statut", "Annule")
            # Une dépense réglée par traite est recréée par d'autres circuits : son ordre lui survit.
            self.db.set_value.reset_mock()
            lus.reset_mock()
            C.je_annuler_ordre_traite(frappe._dict(name="JV-9", user_remark="Dépense caisse — achat"))
            lus.assert_not_called()
            self.db.set_value.assert_not_called()


if __name__ == "__main__":
    unittest.main()
