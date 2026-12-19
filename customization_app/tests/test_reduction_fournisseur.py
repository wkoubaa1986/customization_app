"""« Remise obtenue » / « Retour de produit » dans « Factures à payer » (19/12/2026). Sans site."""
from inspect import unwrap
import json
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import caisse_depenses as C, caisse_pieces as pieces


def reduction(**champs):
    return {"mode": C.MODE_REMISE, "montant": 20, "note": "  arrondi   convenu ", **champs}


class TestReductionFournisseur(unittest.TestCase):
    def setUp(self):
        def refus(message, *args, **kwargs):
            raise frappe.ValidationError(message)

        self.enterContext(patch.object(frappe, "throw", side_effect=refus))
        self.enterContext(patch.object(frappe, "get_system_settings", return_value=None))
        self.enterContext(patch.object(C, "_", lambda texte: texte))
        self.enterContext(patch.object(pieces, "_", lambda texte: texte))

    def test_ni_piece_ni_banque_ni_photo(self):
        for mode in C.MODES_SANS_PAIEMENT:
            ligne, = C._valider_reglements([reduction(mode=mode, n_piece="123", banque="BIAT", photo="x",
                                                      photo_nom="x.jpg")])
            self.assertEqual((ligne["mode"], ligne["numero"], ligne["banque"], ligne["photo"], ligne["photo_nom"],
                              ligne["note"]), (mode, "", "", None, None, "arrondi convenu"))
        with self.assertRaisesRegex(frappe.ValidationError, "positif"):
            C._valider_reglements([reduction(montant=0)])
        # La note ne vaut que pour ces types ; elle est bornée.
        self.assertEqual(C._valider_reglements([dict(mode="Espèces", montant=5, note="x")])[0]["note"], "")
        self.assertEqual(len(C._valider_reglements([reduction(note="a" * 300)])[0]["note"]), 140)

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
                                    for nom, mt, jour in (("A", 30, "02"), ("B", 40.123, "03"))]
        self.enterContext(patch.object(frappe, "get_meta"))
        self.enterContext(patch.object(frappe, "new_doc", side_effect=creer))
        self.enterContext(patch.object(frappe, "only_for"))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="Test")))
        self.enterContext(patch.object(C, "nowdate", return_value="2026-12-19"))
        self.enterContext(patch.object(pieces, "avertissements", return_value=[]))
        self.photo = self.enterContext(patch.object(C, "_attacher"))
        self.ordre = self.enterContext(patch("bank_retenue_sync.expenses.ordres.creer_ordre"))

    def _payer(self, lignes):
        return unwrap(C.payer_factures)("Test", '["B","A"]', json.dumps(lignes), None)

    def test_remise_seule_solde_la_plus_ancienne_d_abord(self):
        self._preparer()
        resultat = self._payer([reduction(montant=35)])
        je, = self.documents
        self.assertEqual((je.doctype, je.posting_date, je.cheque_no), ("Journal Entry", "2026-12-19",
                                                                       "Remise obtenue — Test"))
        je.submit.assert_called_once()
        self.assertEqual([(a.account, a.party, a.reference_type, a.reference_name, a.debit_in_account_currency)
                          for a in je.accounts[:-1]],
                         [(C.COMPTE_CREDITEURS, "Test", "Purchase Invoice", "A", 30),
                          (C.COMPTE_CREDITEURS, "Test", "Purchase Invoice", "B", 5)])
        self.assertEqual(je.accounts[-1], {"account": "Dépenses non déclarées - A&S", "cost_center": C.CC,
                                           "credit_in_account_currency": 35})
        remarque = je.user_remark.split("\n")
        self.assertEqual(remarque[0], "Réduction fournisseur depuis la caisse (Remise obtenue) — A, B")
        self.assertEqual(remarque[1:4], ["Type : Remise obtenue", "Fournisseur : Test", "Note : arrondi convenu"])
        self.assertIn("Sans sortie d'argent", remarque[-1])
        # Ni traite, ni dépense de caisse, ni photo, ni ordre de paiement.
        self.assertFalse(C.est_traite_fournisseur(je.user_remark))
        self.assertFalse(je.cheque_no.startswith((C.PREFIXE_CAISSE, C.PREFIXE_A_PAYER)))
        self.photo.assert_not_called()
        self.ordre.assert_not_called()
        piece, = resultat["pieces"]
        self.assertEqual((piece["journal_entry"], piece["mode"], piece["sans_paiement"], piece["montant"]),
                         (je.name, "Remise obtenue", True, 35))
        self.assertEqual(resultat["restant"], 35.123)

    def test_paiement_reel_puis_retour_de_produit(self):
        self._preparer()
        resultat = self._payer([dict(mode="Espèces", montant=60), reduction(mode=C.MODE_RETOUR, montant=10.123, note="")])
        paiement, je = self.documents
        self.assertEqual((paiement.doctype, paiement.paid_amount), ("Payment Entry", 60))
        self.assertEqual([(r.reference_name, r.allocated_amount) for r in paiement.references], [("A", 30), ("B", 30)])
        self.assertEqual([(a.reference_name, a.debit_in_account_currency) for a in je.accounts[:-1]], [("B", 10.123)])
        self.assertIn("Type : Retour de produit", je.user_remark)
        self.assertNotIn("Note :", je.user_remark)
        self.assertEqual(resultat["restant"], 0)

    def test_total_plafonne_au_reste_a_payer(self):
        self._preparer()
        with self.assertRaises(frappe.ValidationError):
            self._payer([reduction(montant=80)])
        self.assertEqual(self.documents, [])
