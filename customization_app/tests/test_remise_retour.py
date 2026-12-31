import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import frappe

from customization_app import paiement_commande_remisee as P, remise_retour as RR


def _u(cle, montant, avoir="", document="SO"):
    return dict(cle=cle, montant=montant, avoir=avoir, document=document)


class TestDecisions(unittest.TestCase):
    def test_facture_par_articles(self):
        self.assertTrue(RR.par_articles([{"sales_order": "A"}, {"so_detail": "x"}]))
        # Facturation Auto : la commande seulement.
        self.assertFalse(RR.par_articles([{"sales_order": "A"}]))
        self.assertFalse(RR.par_articles(None))

    def test_un_reglement_nomme_son_avoir_les_autres_du_plus_ancien(self):
        sources = [dict(name="VIEUX", montant=100), dict(name="R1", montant=30), dict(name="R2", montant=20)]
        parts = RR.repartir_sources([_u("a", 60), _u("b", 45, avoir="R1")], sources, {"R1": ["R1", "R2"]})
        self.assertEqual(parts, {"b": [("R1", 30), ("R2", 15)], "a": [("VIEUX", 60)]})

    def test_ce_qui_depasse_les_avoirs_est_de_l_argent_recu(self):
        self.assertEqual(RR.repartir_sources([_u("a", 60)], [dict(name="J", montant=50)], {}), {"a": [("J", 50)]})
        self.assertEqual(RR.repartir_sources([_u("a", 60)], [], {}), {})

    def test_part_facturee(self):
        ligne = [dict(so_detail="L", amount=-100)]
        for livre, rendu, facture, paiement, attendu in [
            (3, 1, 3, False, 1),        # facturé en entier, puis rendu
            (3, 1, 2, False, 0),        # l'article rendu n'a pas été facturé
            (3, 2, 2, False, 0.5),      # un des deux seulement
            (3, 1, 0, False, 0),        # vente jamais facturée
            (3, 1, 0, True, 1),         # vente facturée sur ses paiements
        ]:
            with self.subTest(livre=livre, rendu=rendu, facture=facture):
                self.assertEqual(RR.part_facturee(ligne, {"L": livre}, {"L": rendu}, {"L": facture}, paiement), attendu)
        self.assertEqual(RR.part_facturee([], {}, {}, {}, True), 0)

    def test_jamais_plus_que_l_avoir_ni_que_la_facture(self):
        candidats = [dict(avoir="J", montant=50), dict(avoir="J", montant=50), dict(avoir="K", montant=80)]
        parts = RR.composer(candidats, {"J": 70, "K": 80}, 100)
        self.assertEqual([p["montant"] for p in parts], [50, 20, 30])
        self.assertEqual(RR.composer(candidats, {"J": 0}, 100), [])

    def test_avance_deja_en_remise_retiree(self):
        doc = frappe._dict({RR.CHAMP: json.dumps({"regles_ailleurs": {"JV": 40}})})
        avances = [frappe._dict(reference_type="Journal Entry", reference_name="JV", amount=100),
                   frappe._dict(reference_type="Journal Entry", reference_name="AUTRE", amount=10),
                   frappe._dict(reference_type="Payment Entry", reference_name="JV", amount=5)]
        self.assertEqual([a.amount for a in RR.sans_les_avoirs_deduits(doc, avances)], [60, 10, 5])
        entiere = [frappe._dict(reference_type="Journal Entry", reference_name="JV", advance_amount=40, allocated_amount=40)]
        self.assertEqual(RR.sans_les_avoirs_deduits(doc, entiere), [])
        self.assertIs(RR.sans_les_avoirs_deduits(frappe._dict(), avances), avances)

    def test_mention(self):
        self.assertEqual(RR.texte_mention({}), "")
        texte = RR.texte_mention(dict(montant=343, parts=[dict(bl="BL-R", montant=343), dict(bl=None, montant=0)]))
        self.assertIn("343,000 TND (BL-R)", texte)

    def test_avoir_en_remise_ne_s_annule_pas(self):
        doc = SimpleNamespace(name="JV", accounts=[frappe._dict(party_type="Customer", party="C")])
        with patch.object(RR, "factures_qui_deduisent", return_value=["F1"]), \
                patch.object(frappe.utils, "get_link_to_form", return_value="F1"), \
                patch.object(frappe, "throw") as refus:
            RR.proteger_avoir(doc)
        self.assertIn("sur la facture F1. Annulez d’abord", refus.call_args[0][0])
        with patch.object(RR, "factures_qui_deduisent", return_value=[]):
            RR.proteger_avoir(doc)


class TestPaiementRefait(unittest.TestCase):
    """Une commande facturée avec remise garde une part de son paiement : elle doit pouvoir être refaite."""

    def _acceptee(self, montant=343, factures=((1,),), **so):
        etat = frappe._dict(docstatus=1, status="Completed", per_billed=100, grand_total=795, advance_paid=0, **{})
        etat.update(so)
        with patch.object(P.frappe, "db", Mock(get_value=Mock(return_value=etat), sql=Mock(return_value=factures))):
            return P.acceptee("SO", montant)

    def test_seulement_une_commande_facturee_avec_remise(self):
        self.assertTrue(self._acceptee())
        self.assertFalse(self._acceptee(factures=()))
        self.assertFalse(self._acceptee(per_billed=60))
        self.assertFalse(self._acceptee(status="Closed"))
        self.assertFalse(self._acceptee(docstatus=2))

    def test_jamais_au_dela_du_total(self):
        self.assertFalse(self._acceptee(montant=500, advance_paid=300))
        self.assertTrue(self._acceptee(montant=495, advance_paid=300))

    def test_les_autres_lignes_gardent_leur_controle(self):
        so, facture = frappe._dict(reference_doctype="Sales Order", reference_name="SO", allocated_amount=343), \
            frappe._dict(reference_doctype="Sales Invoice", reference_name="F", allocated_amount=452)
        piece, vues = SimpleNamespace(references=[so, facture]), []
        controle = lambda doc: vues.append(list(doc.references))
        with patch.object(P.EmployeePaymentEntry, "validate_allocated_amount_with_latest_data", controle), \
                patch.object(P, "super", create=True, new=lambda: SimpleNamespace(
                    validate_allocated_amount_with_latest_data=lambda: controle(piece))):
            for accord, attendu in [(True, [facture]), (False, [so, facture])]:
                with patch.object(P, "acceptee", return_value=accord):
                    P.PaymentEntryRemise.validate_allocated_amount_with_latest_data(piece)
                self.assertEqual(vues.pop(), attendu)
                self.assertEqual(piece.references, [so, facture])


if __name__ == "__main__":
    unittest.main()
