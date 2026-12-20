"""Parcours fournisseur et client sans site. Le seul accès en écriture est « Retenir »."""
from base64 import b64decode
from inspect import unwrap
import json
import unittest
from unittest.mock import Mock, patch

import frappe
import pymupdf

from customization_app import traites as T
from customization_app.tests.test_traites_impression import CHAMPS, EFFET, RIB


FOURNISSEUR = dict(type="fournisseur", nom="F-ESSAI")
CLIENT = dict(type="Sales Order", nom="SO-ESSAI")
ORDRES = dict(type="ordres", ordres=["B", "A"])


def ordre(nom, montant, **autres):
    return dict({"ordre": nom, "etat": "annuler", "numero": "000100" + nom, "fournisseur": "F-ESSAI",
                 "montant": montant, "emise_le": "2026-12-01", "echeance": "2027-01-05"}, **autres)


def lire(resultat):
    with pymupdf.open(stream=b64decode(resultat["pdf"]), filetype="pdf") as pdf:
        return [page.get_text() for page in pdf]


class TestTraites(unittest.TestCase):
    def setUp(self):
        def refus(texte):
            raise frappe.ValidationError(texte)

        self.enterContext(patch.object(frappe, "throw", side_effect=refus))
        self.roles = self.enterContext(patch.object(frappe, "only_for"))
        self.vente = frappe._dict(doctype="Sales Order", name="SO-ESSAI", customer="C-ESSAI", docstatus=0,
                                  check_permission=Mock(), currency="TND", company=T.depenses.COMPANY,
                                  delivery_date="2027-02-01", grand_total=100.001, advance_paid=15)
        self.client = frappe._dict(name="C-ESSAI", customer_name="Client test", check_permission=Mock(),
                                   has_permission=Mock(return_value=True))
        self.documents = self.enterContext(patch.object(frappe, "get_doc",
            side_effect=lambda dt, nom: {"Sales Order": self.vente, "Sales Invoice": self.vente,
                                         "Customer": self.client}[dt]))
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.compte = {"bank": "Zitouna", "branch_code": "Agence test", "bank_account_no": RIB}
        self.db.get_value.side_effect = lambda dt, *a, **k: {"Bank Account": self.compte, "Supplier": "Magasin"}[dt]
        self.enterContext(patch.object(T, "nowdate", return_value="2026-12-05"))
        self.enterContext(patch.object(T, "_adresse", return_value=("Rue exemple", "Ville")))
        self.memoire = self.enterContext(patch.object(T, "get_decrypted_password", return_value=None))
        self.ecrire = self.enterContext(patch.object(T, "set_encrypted_password"))
        self.ordres = self.enterContext(patch.object(T.depenses, "traites_en_attente", return_value=[
            ordre("A", 12), ordre("B", 15.375, emise_le="2026-12-03"), ordre("C", 85, etat="depense"),
            ordre("D", 21, etat="retirer"), ordre("E", 55, fournisseur="Autre")]))
        self.creer = self.enterContext(patch.object(frappe, "new_doc"))

    def tearDown(self):
        self.creer.assert_not_called()
        self.db.commit.assert_not_called()
        self.db.set_value.assert_not_called()
        for appel in self.db.method_calls:
            self.assertEqual(appel[0], "get_value")

    def preparer(self, source):
        return unwrap(T.preparer)(json.dumps(source))

    def imprimer(self, source, champs):
        return unwrap(T.imprimer)(json.dumps(source), json.dumps(champs))

    def test_trois_fournisseur_avant_numero_et_photo(self):
        donnees = self.preparer(FOURNISSEUR)
        self.roles.assert_called_with(T.depenses.ROLES)
        self.assertEqual(donnees["tire"], T.depenses.COMPANY)
        self.assertEqual(donnees["beneficiaire"], "Magasin")
        self.assertEqual(donnees["banque"], "Zitouna Agence test")
        self.assertEqual(donnees["rib"], RIB)
        self.assertEqual(self.db.get_value.call_args.args[1], {
            "company": T.depenses.COMPANY, "account": T.depenses.COMPTE_ZITOUNA, "disabled": 0, "is_company_account": 1})
        donnees["lignes"] = [dict(montant=123, echeance=f"2027-0{i}-05") for i in [1, 2, 3]]
        res = self.imprimer(FOURNISSEUR, donnees)
        self.assertEqual(len(res["apercus"]), 3)
        pages = lire(res)
        self.assertEqual(len(pages), 3)
        for i, texte in enumerate(pages, 1):
            self.assertEqual(texte.count(f"05/0{i}/2027"), 2)
            self.assertIn("Magasin", texte)
        self.ecrire.assert_not_called()

    def test_rib_fiche_absent_ou_perime(self):
        self.compte.clear()
        donnees = self.preparer(FOURNISSEUR)
        self.assertEqual(donnees["rib"], "")
        donnees["lignes"] = [EFFET]
        with self.assertRaisesRegex(frappe.ValidationError, "20 chiffres"):
            self.imprimer(FOURNISSEUR, donnees)
        donnees["rib"] = RIB
        self.assertEqual(len(lire(self.imprimer(FOURNISSEUR, donnees))), 1)
        self.compte["bank_account_no"] = "0" * 18 + "97"
        with self.assertRaisesRegex(frappe.ValidationError, "changé"):
            self.imprimer(FOURNISSEUR, donnees)
        self.assertEqual(T._rib_compte({"iban": "TN59 " + RIB}), RIB)
        self.assertEqual(T._rib_compte({"iban": "XX59 " + RIB}), "")
        self.ecrire.assert_not_called()

    def test_relire_les_ordres_et_garder_leur_ordre(self):
        donnees = self.preparer(ORDRES)
        b, a = lire(self.imprimer(ORDRES, donnees))
        self.assertIn("Magasin", a)
        self.assertIn("#12,000#", a)
        self.assertIn("#15,375#", b)
        self.assertIn("03/12/2026", b)
        self.assertNotIn("000100B", b)
        self.assertEqual(self.ordres.call_count, 2)
        with self.assertRaisesRegex(frappe.ValidationError, "bénéficiaire"):
            self.imprimer(ORDRES, dict(donnees, beneficiaire="Inconnu"))
        donnees["lignes"][0]["montant"] = 25
        with self.assertRaisesRegex(frappe.ValidationError, "série"):
            self.imprimer(ORDRES, donnees)
        self.ordres.return_value = []
        with self.assertRaisesRegex(frappe.ValidationError, "retirée"):
            self.imprimer(ORDRES, donnees)

    def test_ordres_invalides_et_depense(self):
        for noms in [["A", "A"], ["A", "D"], ["A", "E"], [], ["absent"], [["A"]]]:
            with self.subTest(noms=noms), self.assertRaises(frappe.ValidationError):
                self.preparer(dict(ORDRES, ordres=noms))
        source = dict(ORDRES, ordres=["C"])
        self.assertIn("#85,000#", lire(self.imprimer(source, self.preparer(source)))[0])

    def test_commande_avec_avance_et_deux_echeances(self):
        donnees = self.preparer(CLIENT)
        self.roles.assert_called_once_with(T.encaissements.ROLES)
        self.vente.check_permission.assert_called_once_with("read")
        self.client.check_permission.assert_called_once_with("read")
        self.assertEqual(donnees["lignes"], [{"montant": 85.001, "echeance": "2027-02-01"}])
        self.assertEqual(donnees["beneficiaire"], T.depenses.COMPANY)
        self.assertEqual(donnees["tire"], self.client.customer_name)
        self.assertFalse(donnees["rib"])
        donnees.update(rib=RIB, banque="Banque du client", beneficiaire="Inconnu",
                       lignes=[dict(EFFET, montant=50), dict(EFFET, montant=35.001)])
        a, b = lire(self.imprimer(CLIENT, donnees))
        self.assertIn(T.depenses.COMPANY, a)
        self.assertIn("Client test", b)
        self.assertIn("#35,001#", b)
        self.assertIn("Banque du client", b)
        self.ecrire.assert_not_called()

    def test_reste_facture_et_dette_de_commande(self):
        self.vente.docstatus = 1
        self.vente.advance_paid = self.vente.grand_total
        with patch("customization_app.facture_demandee.reste_du", return_value=31.987) as reste:
            self.assertEqual(self.preparer(CLIENT)["lignes"][0]["montant"], 31.987)
            reste.return_value = 0
            self.vente.per_billed = 100
            self.assertEqual(self.preparer(CLIENT)["lignes"][0]["montant"], "")
        self.vente.update(doctype="Sales Invoice", outstanding_amount=27.888, due_date="2027-02-10")
        source = dict(CLIENT, type="Sales Invoice")
        self.assertEqual(self.preparer(source)["lignes"], [dict(montant=27.888, echeance="2027-02-10")])
        self.vente.outstanding_amount = 0
        self.vente.due_date = "2026-10-12"
        self.assertEqual(self.preparer(source)["lignes"], [dict(montant="", echeance="")])

    def test_retenir_seulement_sur_action_explicite(self):
        self.assertTrue(unwrap(T.retenir)(CLIENT, self.client.name, RIB, "Banque fictive"))
        self.client.check_permission.assert_called_with("write")
        dt, nom, contenu, champ = self.ecrire.call_args.args
        self.assertEqual((dt, nom, champ), ("Customer", self.client.name, T.CHAMP_CLIENT))
        self.memoire.return_value = contenu
        donnees = self.preparer(CLIENT)
        self.assertEqual((donnees["rib"], donnees["banque"]), (RIB, "Banque fictive"))
        self.memoire.assert_called_once_with("Customer", nom, champ, raise_exception=False)

    def test_autorisation_refusee_avant_lecture(self):
        self.roles.side_effect = frappe.PermissionError
        for source in (CLIENT, FOURNISSEUR, ORDRES):
            with self.assertRaises(frappe.PermissionError):
                self.preparer(source)
            with self.assertRaises(frappe.PermissionError):
                self.imprimer(source, CHAMPS)
        self.documents.assert_not_called()
        self.db.get_value.assert_not_called()
        self.ordres.assert_not_called()
        self.memoire.assert_not_called()

    def test_client_inaccessible_change_ou_rib_invalide(self):
        self.client.check_permission.side_effect = frappe.PermissionError
        with self.assertRaises(frappe.PermissionError):
            self.preparer(CLIENT)
        self.memoire.assert_not_called()
        self.client.check_permission.side_effect = None
        with self.assertRaises(frappe.ValidationError):
            self.imprimer(CLIENT, dict(CHAMPS, client="Autre"))
        for nom, rib in [("Autre", RIB), (self.client.name, RIB[:-1] + "1")]:
            with self.assertRaises(frappe.ValidationError):
                unwrap(T.retenir)(CLIENT, nom, rib, "Banque")
        self.client.check_permission.side_effect = [None, frappe.PermissionError]
        with self.assertRaises(frappe.PermissionError):
            unwrap(T.retenir)(CLIENT, self.client.name, RIB, "Banque")
        self.ecrire.assert_not_called()

    def test_document_interdit(self):
        for source in (dict(CLIENT, type="User"), dict(CLIENT, nom=["!=", ""]), "invalide", []):
            with self.assertRaises(frappe.ValidationError):
                self.preparer(source)
        self.documents.assert_not_called()
        for attribut, valeur in (("currency", "EUR"), ("company", "Autre"), ("docstatus", 2), ("is_return", 1)):
            with patch.dict(self.vente, {attribut: valeur}), self.assertRaises(frappe.ValidationError):
                self.preparer(CLIENT)
