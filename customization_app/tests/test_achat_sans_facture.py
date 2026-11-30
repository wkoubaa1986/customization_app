"""Bouton « Achat sans facture » de la commande d'achat (30/11/2026) : contrôles, marquer / remettre, et l'assistant
Stock & achats qui ne rappelle plus la commande ni sa réception. La partie sur une vraie commande tourne dans un
savepoint : tout est annulé."""
from __future__ import annotations

import unittest

from customization_app import achat_sans_facture as A


def _commande(**k):
    c = {"docstatus": 1, "status": "To Bill", "per_received": 100, "per_billed": 0, A.CHAMP: 0}
    c.update(k)
    return c


def _recu(nom="MAT-PRE-1", **k):
    r = {"name": nom, "docstatus": 1, "status": "To Bill", "per_billed": 0, "is_return": 0, "autres_commandes": False}
    r.update(k)
    return r


class TestControle(unittest.TestCase):
    def test_commande_recue_non_facturee(self):
        v = A.controle(_commande(), [_recu("R1"), _recu("R2")])
        self.assertEqual((v["possible"], v["a_fermer"], v["laissees"]), (True, ["R1", "R2"], []))

    def test_refus(self):
        for commande, mot in ((_commande(docstatus=0), "validée"), (_commande(status="Closed"), "déjà fermée"),
                              (_commande(per_billed=100, status="Completed"), "entièrement facturée"),
                              (_commande(per_received=40, status="To Receive and Bill"), "40 %"),
                              (_commande(**{A.CHAMP: 1}), "déjà marquée")):
            v = A.controle(commande, [_recu()])
            self.assertFalse(v["possible"])
            self.assertIn(mot, v["motif"])
            self.assertEqual(v["a_fermer"], [])

    def test_receptions_laissees(self):
        recus = [_recu("R1"), _recu("R2", status="Closed"), _recu("R3", per_billed=100, status="Completed"),
                 _recu("R4", autres_commandes=True), _recu("R5", is_return=1), _recu("R6", docstatus=2)]
        v = A.controle(_commande(per_billed=30), recus)       # facturée en partie : le reste n'est plus attendu
        self.assertEqual(v["a_fermer"], ["R1"])
        self.assertEqual([n for n, _pourquoi in v["laissees"]], ["R2", "R3", "R4"])

    def test_sans_reception(self):
        self.assertEqual(A.controle(_commande(), [])["a_fermer"], [])


class TestSurUneCommande(unittest.TestCase):
    def setUp(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.savepoint("achat_sans_facture")
        if not A.champs_poses():
            self.skipTest("champs « Achat sans facture » pas encore installés sur ce site")
        noms = frappe.db.sql_list("""select name from `tabPurchase Order` where docstatus = 1 and status = 'To Bill'
                                     and per_received >= 100 and per_billed < 100 and transaction_date >= '2026-08-01'
                                     and ifnull(custom_achat_sans_facture, 0) = 0 order by transaction_date desc limit 1""")
        if not noms:
            self.skipTest("aucune commande reçue non facturée sur ce site")
        self.commande = noms[0]

    def tearDown(self):
        import frappe
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="achat_sans_facture")

    def _rappels(self):
        from customization_app import stock_achats_assistant_tools as T
        return {(r["doctype"], r["name"]) for r in T.reminders({})["items"]}

    def test_marquer_puis_remettre(self):
        import frappe
        apercu = A.apercu(self.commande)
        self.assertTrue(apercu["possible"])
        recus = apercu["a_fermer"]
        self.assertIn(("Purchase Order", self.commande), self._rappels())
        gl = frappe.db.count("GL Entry")

        r = A.marquer(self.commande, motif="achat  au comptant\nsans facture")
        self.assertEqual(r["receptions_fermees"], recus)
        self.assertEqual(frappe.db.get_value("Purchase Order", self.commande, ["status", A.CHAMP]), ("Closed", 1))
        for nom in recus:
            self.assertEqual(frappe.db.get_value("Purchase Receipt", nom, "status"), "Closed")
        self.assertEqual(frappe.db.count("GL Entry"), gl)                    # aucune écriture
        rappels = self._rappels()
        self.assertNotIn(("Purchase Order", self.commande), rappels)
        self.assertFalse({("Purchase Receipt", n) for n in recus} & rappels)
        commentaire = frappe.get_all("Comment", filters={"reference_doctype": "Purchase Order", "reference_name": self.commande,
                                                         "comment_type": "Comment"}, pluck="content", order_by="creation desc")[0]
        self.assertIn("achat au comptant sans facture", commentaire)
        with self.assertRaises(frappe.ValidationError):                      # pas deux fois
            A.marquer(self.commande)
        # rouverte à la main dans ERPNext : toujours « sans facture » pour l'assistant
        frappe.get_doc("Purchase Order", self.commande).update_status("Submitted")
        self.assertNotIn(("Purchase Order", self.commande), self._rappels())
        frappe.get_doc("Purchase Order", self.commande).update_status("Closed")

        r = A.remettre(self.commande)
        self.assertEqual(r["receptions_rouvertes"], recus)
        self.assertEqual(frappe.db.get_value("Purchase Order", self.commande, ["status", A.CHAMP]), ("To Bill", 0))
        for nom in recus:
            self.assertEqual(frappe.db.get_value("Purchase Receipt", nom, "status"), "To Bill")
        self.assertIn(("Purchase Order", self.commande), self._rappels())
        with self.assertRaises(frappe.ValidationError):
            A.remettre(self.commande)

    def test_reserve_a_qui_peut_modifier_la_commande(self):
        import frappe
        frappe.set_user("Guest")
        for fn in (A.apercu, A.marquer, A.remettre):
            with self.assertRaises(frappe.PermissionError):
                fn(self.commande)


if __name__ == "__main__":
    unittest.main()
