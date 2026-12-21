"""Depuis frappe-bench/sites, ../env/bin/python -B -m customization_app.tests.test_traites_site"""

from base64 import b64decode
from contextlib import ExitStack
from inspect import unwrap
import unittest
from unittest.mock import patch

import frappe
import pymupdf

from customization_app import traites as T
from customization_app.tests.test_traites_impression import RIB
from customization_app.tests.test_traites_rib import photo


def temoins():
    return tuple(frappe.db.count(dt) for dt in (
        "Journal Entry", "GL Entry", "Payment Entry", "Encaissement Paiement", "BRS Ordre de Paiement", "File"))


class TestSite(unittest.TestCase):
    def setUp(self):
        if (getattr(frappe.local, "site", None) != "mysite.localhost" or not frappe.conf.developer_mode
                or not frappe.flags.recette_traites_104):
            self.skipTest("Réservé à la recette locale du n° 104")
        self.addCleanup(frappe.db.rollback)

    def verifier_pdf(self, source, donnees, pages):
        donnees["lieu"] = donnees["lieu"] or "Ville"
        donnees["adresse"] = ""
        donnees["rib"] = donnees["rib"] or RIB
        avant = temoins()
        for papier, dimensions in (("traite", (175, 115)), ("a4", (297, 210)), ("vertical", (210, 297))):
            rendu = unwrap(T.imprimer)(source, dict(donnees, format_papier=papier))
            self.assertEqual((rendu["largeur_mm"], rendu["hauteur_mm"]), dimensions)
            with pymupdf.open(stream=b64decode(rendu["pdf"]), filetype="pdf") as doc:
                self.assertEqual(len(doc), pages)
                for page in doc:
                    self.assertFalse(page.get_images())
                    self.assertAlmostEqual(page.rect.width * 25.4 / 72, dimensions[0], places=3)
                    self.assertAlmostEqual(page.rect.height * 25.4 / 72, dimensions[1], places=3)
        self.assertEqual(avant, temoins())

    def test_trois_fournisseur(self):
        for banque in T.depenses.BANQUES_SOCIETE:
            source = dict(type="fournisseur", nom=frappe.db.get_value("Supplier", {"disabled": 0}), banque=banque)
            donnees = unwrap(T.preparer)(source)
            self.assertEqual(donnees["adresse"], "")
            self.assertEqual(donnees["banque"], banque)
            donnees["lignes"] = [dict(montant=100 + i, echeance=f"2027-0{i}-05") for i in [1, 2, 3]]
            self.verifier_pdf(source, donnees, 3)

    def test_memoire_societe_sans_effet_sur_autre_compte(self):
        source = dict(type="fournisseur", nom="", banque="Zitouna")
        autre = dict(source, banque="BIAT")
        avant = unwrap(T.preparer)(source)
        biat = unwrap(T.preparer)(autre)
        self.assertTrue(avant["peut_retenir"] and not avant["rib"])
        unwrap(T.retenir_compte)(source, "Zitouna", RIB, "Agence fictive")
        apres = unwrap(T.preparer)(source)
        self.assertTrue(apres["rib"] == RIB and apres["agence"] == "Agence fictive")
        self.assertFalse(apres["peut_retenir"])
        self.assertTrue(unwrap(T.preparer)(autre) == biat)
        frappe.db.rollback()
        self.assertTrue(unwrap(T.preparer)(source) == avant)

    def test_commande_et_memoire_chiffree(self):
        vente = frappe.db.get_value(
            "Sales Order", {"company": T.depenses.COMPANY, "currency": "TND", "docstatus": 1},
            ["name", "customer"], as_dict=True, order_by="creation desc")
        source = dict(type="Sales Order", nom=vente.name)
        avant = T.get_decrypted_password("Customer", vente.customer, T.CHAMP_CLIENT, raise_exception=False)
        donnees = unwrap(T.preparer)(source)
        self.assertTrue(donnees["client"] == vente.customer)
        donnees.update(rib=RIB, banque="Banque fictive", lignes=[dict(montant="0.500", echeance="2027-03-01")])
        self.verifier_pdf(source, donnees, 1)
        self.assertTrue(avant == T.get_decrypted_password("Customer", vente.customer, T.CHAMP_CLIENT,
                                                          raise_exception=False))
        unwrap(T.retenir)(source, vente.customer, RIB, donnees["banque"])
        self.assertTrue(unwrap(T.preparer)(source)["rib"] == RIB)
        frappe.db.rollback()
        self.assertTrue(avant == T.get_decrypted_password("Customer", vente.customer, T.CHAMP_CLIENT,
                                                          raise_exception=False))

    def client_avec_dette(self):
        return frappe.db.sql("""
            SELECT pe.party FROM `tabPayment Entry` pe
            JOIN `tabCustomer` c ON c.name = pe.party
            WHERE pe.docstatus = 1 AND pe.party_type = 'Customer' AND pe.paid_to = %s
              AND pe.company = %s AND c.disabled = 0 AND IFNULL(c.default_currency, '') IN ('', 'TND')
            ORDER BY pe.creation DESC LIMIT 1
        """, (T.encaissements.COMPTE_DETTES, T.depenses.COMPANY), pluck=True)[0]

    def test_liste_de_banques_des_traites_clients(self):
        config = frappe.get_doc("Config Caisse")
        initial = config.banques_traites_clients
        banques = unwrap(T.encaissements.banques)()
        client = self.client_avec_dette()
        source = dict(type="client", nom=client)
        avant = temoins()
        config.banques_traites_clients = " Banque B \n\nBanque A\nbanque b "
        config.save()
        fiche = unwrap(T.preparer)(source)
        self.assertEqual(fiche["banques"], ["Banque B", "Banque A"])
        self.assertEqual(unwrap(T.encaissements.banques)(), banques)
        donnees = dict(fiche, banque=fiche["banques"][1], agence="Agence test", rib=RIB,
                       lieu="Tunis", adresse="", tire="Client test",
                       lignes=[dict(montant="3329.664", echeance="2027-01-21")])
        rendu = unwrap(T.imprimer)(source, donnees)
        with pymupdf.open(stream=b64decode(rendu["pdf"]), filetype="pdf") as doc:
            self.assertIn("Banque A Agence test", doc[0].get_text())
        unwrap(T.retenir)(source, client, RIB, "Banque A", "Agence test")
        config.banques_traites_clients = ""
        config.save()
        relu = unwrap(T.preparer)(source)
        self.assertEqual(relu["banques"], banques)
        self.assertEqual((relu["banque"], relu["agence"]), ("Banque A", "Agence test"))
        frappe.db.rollback()
        self.assertTrue(frappe.get_doc("Config Caisse").banques_traites_clients == initial)
        self.assertEqual(temoins(), avant)

    def test_caisse_client_sans_encaissement(self):
        client = self.client_avec_dette()
        source = dict(type="client", nom=client)
        dettes = unwrap(T.encaissements.dettes_client)(client)
        self.assertGreater(dettes["total"], 0)
        avant = temoins()
        fiche = unwrap(T.preparer)(source)
        self.assertTrue(fiche["client"] == client and fiche["beneficiaire"] == T.depenses.COMPANY)
        donnees = dict(fiche, rib=RIB, banque="Banque fictive", lignes=[
            dict(montant="10.125", echeance="2027-02-01"), dict(montant="15", echeance="2027-03-01")])
        self.verifier_pdf(source, donnees, 2)
        self.assertTrue(unwrap(T.preparer)(source) == fiche)
        self.assertTrue(unwrap(T.encaissements.dettes_client)(client) == dettes)
        self.assertEqual(temoins(), avant)
        unwrap(T.retenir)(source, client, RIB, donnees["banque"])
        self.assertTrue(unwrap(T.preparer)(source)["rib"] == RIB)
        frappe.db.rollback()
        self.assertTrue(unwrap(T.preparer)(source) == fiche)
        self.assertEqual(temoins(), avant)

    def test_lecture_simulee_et_correction_du_tirage_sans_ecriture(self):
        source = dict(type="client", nom=self.client_avec_dette())
        initial = unwrap(T.preparer)(source)
        avant = temoins()
        avec_ia = dict(lisible=True, rib=RIB, banque="BIAT", agence="Agence test")
        with patch.object(T.traites_rib, "_extraire", return_value=avec_ia) as ia:
            proposition = unwrap(T.lire_rib)(source, initial["client"], photo())
        ia.assert_called_once()
        self.assertEqual(proposition, dict(rib=RIB, banque="BIAT", agence="Agence test"))
        tirage = dict(initial, **proposition, lieu="Tunis", adresse="", tire="Client test",
                      lignes=[dict(montant="3329.664", echeance="2027-01-21")])
        rendu = unwrap(T.imprimer)(source, tirage)
        with pymupdf.open(stream=b64decode(rendu["pdf"]), filetype="pdf") as doc:
            self.assertIn("BIAT Agence test", doc[0].get_text())
        self.assertTrue(unwrap(T.preparer)(source) == initial)

        source = dict(type="fournisseur", nom="", banque="BIAT")
        compte = unwrap(T.preparer)(source)
        donnees = dict(compte, saisie_manuelle=True, agence="Agence test", beneficiaire="Fournisseur test",
                       lignes=tirage["lignes"])
        self.verifier_pdf(source, donnees, 1)
        self.assertTrue(unwrap(T.preparer)(source) == compte)
        self.assertEqual(temoins(), avant)


def main():
    frappe.init(site="mysite.localhost", sites_path=".")
    try:
        if frappe.local.site != "mysite.localhost" or not frappe.conf.developer_mode or not frappe.conf.encryption_key:
            raise RuntimeError("Réservé au DEV local déjà configuré.")
        frappe.connect()
        with ExitStack() as controles:
            for cible in ("frappe.db.commit", "frappe.sendmail", "frappe.enqueue", "requests.sessions.Session.request",
                          "urllib.request.urlopen"):
                controles.enter_context(patch(cible, side_effect=AssertionError(cible)))
            try:
                frappe.set_user("Administrator")
                frappe.flags.recette_traites_104 = True
                suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestSite)
                resultat = unittest.TextTestRunner(verbosity=2).run(suite)
                if not resultat.wasSuccessful() or resultat.skipped:
                    raise SystemExit(1)
            finally:
                frappe.db.rollback()
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
