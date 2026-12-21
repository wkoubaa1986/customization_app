"""Parcours fournisseur et client sans site. Le seul accès en écriture est « Retenir »."""
from base64 import b64decode
from inspect import unwrap
import json
import unittest
from unittest.mock import Mock, patch

import frappe
import pymupdf

from customization_app import traites as T
from customization_app.customize_erpnext.doctype.config_caisse.config_caisse import normaliser_banques
from customization_app.tests.test_traites_impression import CHAMPS, EFFET, RIB


FOURNISSEUR = dict(type="fournisseur", nom="F-ESSAI", banque="Zitouna")
CLIENT = dict(type="Sales Order", nom="SO-ESSAI")
CAISSE = dict(type="client", nom="C-ESSAI")
ORDRES = dict(type="ordres", ordres=["B", "A"])


def ordre(nom, montant, **autres):
    return dict({"ordre": nom, "etat": "annuler", "numero": "000100" + nom, "fournisseur": "F-ESSAI",
                 "montant": montant, "banque": "Zitouna", "emise_le": "2026-12-01", "echeance": "2027-01-05"}, **autres)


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
            side_effect=lambda dt, nom, **kw: {"Sales Order": self.vente, "Sales Invoice": self.vente,
                                               "Bank Account": self.compte, "Customer": self.client}[dt]))
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.config = self.enterContext(patch.object(frappe, "get_cached_doc", return_value={}))
        self.banques = self.enterContext(patch.object(T.encaissements, "banques", return_value=["ATB", "BIAT"]))
        self.compte = frappe._dict(bank="Zitouna", branch_code="Agence test", bank_account_no=RIB,
                                   company=T.depenses.COMPANY, account=T.depenses.COMPTE_ZITOUNA,
                                   is_company_account=1, disabled=0, save=Mock(), check_permission=Mock(),
                                   has_permission=Mock(return_value=True))
        self.devise = "TND"
        self.db.get_value.side_effect = lambda dt, *a, **k: {
            "Bank Account": "Compte test", "Supplier": "Magasin", "Company": self.devise}[dt]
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
        self.config.assert_not_called()
        self.banques.assert_not_called()
        self.assertNotIn("banques", donnees)
        self.roles.assert_called_with(T.depenses.ROLES)
        self.assertEqual(donnees["tire"], T.depenses.COMPANY)
        self.assertEqual(donnees["beneficiaire"], "Magasin")
        self.assertEqual((donnees["banque"], donnees["agence"]), ("Zitouna", "Agence test"))
        self.assertEqual(donnees["adresse"], "")
        self.assertFalse(donnees["peut_retenir"])
        self.assertEqual(donnees["rib"], RIB)
        self.assertEqual(self.db.get_value.call_args.args[1], {
            "company": T.depenses.COMPANY, "account": T.depenses.COMPTE_ZITOUNA, "disabled": 0, "is_company_account": 1})
        donnees["lignes"] = [dict(montant=123, echeance=f"2027-0{i}-05") for i in [1, 2, 3]]
        res = self.imprimer(FOURNISSEUR, donnees)
        self.assertEqual((res["largeur_mm"], res["hauteur_mm"]), (175, 115))
        self.assertEqual(len(res["apercus"]), 3)
        pages = lire(res)
        self.assertEqual(len(pages), 3)
        for i, texte in enumerate(pages, 1):
            self.assertEqual(texte.count(f"05/0{i}/2027"), 2)
            self.assertIn("Magasin", texte)
            self.assertIn("Zitouna Agence test", texte)
        self.compte.save.assert_not_called()
        self.ecrire.assert_not_called()

    def test_papier_demande_pour_la_caisse(self):
        donnees = dict(CHAMPS, client=self.client.name, lignes=[EFFET])
        res = self.imprimer(CAISSE, dict(donnees, format_papier="a4"))
        self.assertEqual((res["largeur_mm"], res["hauteur_mm"]), (297, 210))
        res = self.imprimer(CAISSE, dict(donnees, format_papier="vertical"))
        self.assertEqual((res["largeur_mm"], res["hauteur_mm"]), (210, 297))
        for faux in ("a5", None, ["a4"]):
            with self.subTest(papier=faux), self.assertRaisesRegex(frappe.ValidationError, "format A4"):
                self.imprimer(CAISSE, dict(donnees, format_papier=faux))
        self.ecrire.assert_not_called()

    def test_rib_fiche_absent_ou_perime(self):
        self.compte.bank_account_no = ""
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

    def test_compte_biat_et_relecture_de_la_banque(self):
        source = dict(FOURNISSEUR, banque="BIAT")
        self.compte.update(bank="BIAT", account=T.depenses.COMPTE_BIAT)
        donnees = self.preparer(source)
        self.assertEqual(self.db.get_value.call_args.args[1]["account"], T.depenses.COMPTE_BIAT)
        donnees["lignes"] = [EFFET]
        self.assertIn("BIAT Agence test", lire(self.imprimer(source, donnees))[0])
        for changement in (dict(banque="Zitouna"), dict(agence="Autre"), dict(rib="0" * 18 + "97")):
            with self.assertRaises(frappe.ValidationError):
                self.imprimer(source, dict(donnees, **changement))
        for banque in ("", "Banque inconnue", "Zitouna"):
            with self.assertRaises(frappe.ValidationError):
                self.preparer(dict(source, banque=banque))
        self.compte.save.assert_not_called()

    def test_saisie_manuelle_papier_sans_changer_le_compte_ni_les_ordres(self):
        for source in (FOURNISSEUR, ORDRES):
            initial = self.preparer(source)
            papier = dict(initial, saisie_manuelle=True, rib="99001000000000000262",
                          nom_banque_imprime="Banque Zitouna", agence="Agence B")
            if source == FOURNISSEUR:
                papier["lignes"] = [EFFET]
            for page in lire(self.imprimer(source, papier)):
                self.assertIn("Banque Zitouna Agence B", page)
                self.assertIn("0000000000002", page)
            for changement in (dict(banque="BIAT"), dict(nom_banque_imprime="BIAT"), dict(rib="98001000000000000157"),
                               dict(rib="99001000000000000263"), dict(saisie_manuelle="false")):
                with self.assertRaises(frappe.ValidationError):
                    self.imprimer(source, dict(papier, **changement))
            self.assertEqual(self.preparer(source), initial)
        self.compte.save.assert_not_called()
        self.ecrire.assert_not_called()

    def test_retenir_compte_sous_droits_et_sans_ecraser(self):
        retenir = unwrap(T.retenir_compte)
        self.compte.bank_account_no = "000"
        self.compte.has_permission.return_value = False
        self.assertFalse(self.preparer(FOURNISSEUR)["peut_retenir"])
        self.compte.check_permission.side_effect = frappe.PermissionError
        with self.assertRaises(frappe.PermissionError):
            retenir(FOURNISSEUR, "Zitouna", RIB, "Agence")
        self.compte.check_permission.assert_called_once_with("write")
        self.compte.check_permission.side_effect = None
        self.compte.has_permission.return_value = True
        for banque, rib, agence in [("BIAT", RIB, "Agence"), ("Zitouna", RIB[:-1] + "7", "Agence"),
                                    ("Zitouna", RIB, " ")]:
            with self.assertRaises(frappe.ValidationError):
                retenir(FOURNISSEUR, banque, rib, agence)
        donnees = self.preparer(FOURNISSEUR)
        self.assertTrue(donnees["peut_retenir"])
        self.imprimer(FOURNISSEUR, dict(donnees, rib=RIB, lignes=[EFFET]))
        self.compte.save.assert_not_called()
        self.assertTrue(retenir(FOURNISSEUR, "Zitouna", "99 001-0000000000001 65", " Agence A "))
        self.documents.assert_called_with("Bank Account", "Compte test", for_update=True)
        self.assertEqual((self.compte.bank_account_no, self.compte.branch_code), (RIB, "Agence A"))
        with self.assertRaisesRegex(frappe.ValidationError, "déjà"):
            retenir(FOURNISSEUR, "Zitouna", RIB, "Agence B")
        self.compte.save.assert_called_once_with()
        self.assertEqual(self.preparer(FOURNISSEUR)["agence"], "Agence A")

    def test_une_seule_banque_par_serie_et_creation_modifiable(self):
        donnees = self.preparer(ORDRES)
        donnees["lignes"][0]["creation"] = "2026-12-24"
        b, a = lire(self.imprimer(ORDRES, donnees))
        self.assertEqual(b.count("24/12/2026"), 2)
        self.assertIn("01/12/2026", a)
        self.assertEqual(self.ordres.return_value[1]["emise_le"], "2026-12-03")
        with self.assertRaisesRegex(frappe.ValidationError, "date"):
            donnees["lignes"][0]["creation"] = ""
            self.imprimer(ORDRES, donnees)
        self.ordres.return_value[0]["banque"] = "BIAT"
        with self.assertRaisesRegex(frappe.ValidationError, "seule banque"):
            self.preparer(ORDRES)
        self.ordres.return_value[1]["banque"] = "BIAT"
        with self.assertRaisesRegex(frappe.ValidationError, "banque"):
            self.imprimer(ORDRES, donnees)
        self.compte.update(bank="BIAT", account=T.depenses.COMPTE_BIAT)
        self.assertEqual(self.preparer(ORDRES)["banque"], "BIAT")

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
        self.assertEqual(donnees["adresse"], "Rue exemple")
        donnees["adresse"] = ""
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

    def test_lecture_photo_seulement_pour_le_client_accessible(self):
        lire = unwrap(T.lire_rib)
        with patch.object(T.traites_rib, "lire", return_value={"rib": RIB}) as ia:
            for source, client in [(CAISSE, "Autre"), (FOURNISSEUR, self.client.name), (ORDRES, "")]:
                with self.assertRaises(frappe.ValidationError):
                    lire(source, client, "test")
            self.client.check_permission.side_effect = frappe.PermissionError
            with self.assertRaises(frappe.PermissionError):
                lire(CAISSE, self.client.name, "test")
            self.client.check_permission.side_effect = None
            self.roles.side_effect = frappe.PermissionError
            with self.assertRaises(frappe.PermissionError):
                lire(CLIENT, self.client.name, "test")
            ia.assert_not_called()
            self.roles.side_effect = None
            for source in [CAISSE, CLIENT, dict(CLIENT, type="Sales Invoice")]:
                self.assertEqual(lire(source, self.client.name, "test"), {"rib": RIB})
                ia.assert_called_with("test", self.banques.return_value)
        self.memoire.assert_not_called()
        self.ecrire.assert_not_called()

    def test_banques_par_defaut_et_liste_personnalisee(self):
        self.assertEqual(self.preparer(CAISSE)["banques"], ["ATB", "BIAT"])
        self.config.assert_called_once_with("Config Caisse")
        saisie = "  BIAT \n\nBanque   Zitouna\r\n biat\nBanque Zitouna \n"
        noms = normaliser_banques(saisie)
        self.assertEqual(noms, ["BIAT", "Banque Zitouna"])
        self.assertEqual(normaliser_banques(" \n\t"), [])
        for invalide in ["X" * 141, "ABC\x00"]:
            with self.assertRaises(frappe.ValidationError):
                normaliser_banques(invalide)
        self.config.return_value = {"banques_traites_clients": "\n".join(noms)}
        for source in (CAISSE, CLIENT, dict(CLIENT, type="Sales Invoice")):
            infos = self.preparer(source)
            self.assertEqual(infos["banques"], noms)
            self.assertEqual((infos["banque"], infos["agence"]), ("", ""))
        self.banques.assert_called_once()
        self.ecrire.assert_not_called()

    def test_agence_facultative_memoire_et_ancienne_domiciliation(self):
        self.memoire.return_value = json.dumps(dict(rib=RIB, banque="Ancienne banque Agence A"))
        ancienne = self.preparer(CAISSE)
        self.assertEqual(ancienne["agence"], "")
        self.assertNotIn(ancienne["banque"], ancienne["banques"])
        page = lire(self.imprimer(CAISSE, dict(ancienne, lignes=[EFFET])))[0]
        self.assertIn("Ancienne banque Agence A", page)
        self.ecrire.assert_not_called()
        unwrap(T.retenir)(CAISSE, self.client.name, RIB, " BIAT ", " Agence B ")
        self.memoire.return_value = self.ecrire.call_args.args[2]
        infos = self.preparer(CLIENT)
        self.assertEqual((infos["banque"], infos["agence"], infos["rib"]), ("BIAT", "Agence B", RIB))
        page = lire(self.imprimer(CLIENT, infos))[0]
        self.assertIn("BIAT Agence B", page)
        self.ecrire.assert_called_once()

    def test_banque_obligatoire_et_agence_valide(self):
        for banque, agence in [("", "Agence A"), ("BIAT", {}), ("BIAT", "A\nB"), ("BIAT", "A" * 140)]:
            with self.assertRaises(frappe.ValidationError):
                unwrap(T.retenir)(CAISSE, self.client.name, RIB, banque, agence)
            with self.assertRaises(frappe.ValidationError):
                self.imprimer(CAISSE, dict(CHAMPS, client=self.client.name, banque=banque,
                                          agence=agence, lignes=[EFFET]))
        self.ecrire.assert_not_called()

    def test_retenir_seulement_sur_action_explicite(self):
        self.assertTrue(unwrap(T.retenir)(CLIENT, self.client.name, RIB, "Banque fictive"))
        self.client.check_permission.assert_called_with("write")
        dt, nom, contenu, champ = self.ecrire.call_args.args
        self.assertEqual((dt, nom, champ), ("Customer", self.client.name, T.CHAMP_CLIENT))
        self.memoire.return_value = contenu
        donnees = self.preparer(CLIENT)
        self.assertEqual((donnees["rib"], donnees["banque"]), (RIB, "Banque fictive"))
        self.memoire.assert_called_once_with("Customer", nom, champ, raise_exception=False)

    def test_caisse_sans_dette_montant_libre_uniquement_sur_le_papier(self):
        source = dict(CAISSE, montant=999, beneficiaire="Autre", dettes=["Inconnue"])
        self.client.has_permission.return_value = False
        donnees = self.preparer(source)
        self.roles.assert_called_once_with(T.encaissements.ROLES)
        self.documents.assert_called_once_with("Customer", CAISSE["nom"])
        self.client.check_permission.assert_called_once_with("read")
        self.db.get_value.assert_called_once_with("Company", T.depenses.COMPANY, "default_currency")
        self.assertFalse(donnees["peut_retenir"])
        self.assertEqual(donnees["tire"], self.client.customer_name)
        self.assertEqual(donnees["beneficiaire"], T.depenses.COMPANY)
        self.assertEqual(donnees["lignes"], [dict(montant="", echeance="")])
        donnees.update(rib=RIB, banque="Banque test", beneficiaire="Autre",
                       lignes=[dict(EFFET, montant=23.456), dict(EFFET, montant=50, echeance="2027-03-05")])
        a, b = lire(self.imprimer(source, donnees))
        self.assertIn(T.depenses.COMPANY, a)
        self.assertIn("Client test", a)
        self.assertIn("#23,456#", a)
        self.assertIn("#50,000#", b)
        self.assertIn("05/03/2027", b)
        self.assertEqual(self.roles.call_count, 2)
        self.assertEqual(self.client.check_permission.call_count, 2)
        self.ecrire.assert_not_called()

    def test_caisse_retenir_partage_la_fiche_avec_la_commande(self):
        self.assertTrue(self.preparer(CAISSE)["peut_retenir"])
        self.assertTrue(unwrap(T.retenir)(CAISSE, self.client.name, RIB, "Banque fictive"))
        self.client.check_permission.assert_called_with("write")
        dt, nom, contenu, champ = self.ecrire.call_args.args
        self.assertEqual((dt, nom, champ), ("Customer", CAISSE["nom"], T.CHAMP_CLIENT))
        self.memoire.return_value = contenu
        for source in (CAISSE, CLIENT):
            donnees = self.preparer(source)
            self.assertEqual((donnees["rib"], donnees["banque"]), (RIB, "Banque fictive"))
        self.ecrire.assert_called_once()

    def test_caisse_droits_et_identite_a_chaque_action(self):
        retenir = unwrap(T.retenir)
        self.client.check_permission.side_effect = frappe.PermissionError
        with self.assertRaises(frappe.PermissionError):
            self.preparer(CAISSE)
        with self.assertRaises(frappe.PermissionError):
            self.imprimer(CAISSE, dict(CHAMPS, client=self.client.name))
        with self.assertRaises(frappe.PermissionError):
            retenir(CAISSE, self.client.name, RIB, "Banque")
        self.memoire.assert_not_called()
        self.client.check_permission.side_effect = None
        with self.assertRaisesRegex(frappe.ValidationError, "changé"):
            self.imprimer(CAISSE, dict(CHAMPS, client="Autre"))
        with self.assertRaisesRegex(frappe.ValidationError, "changé"):
            retenir(CAISSE, "Autre", RIB, "Banque")
        self.client.check_permission.side_effect = [None, frappe.PermissionError]
        with self.assertRaises(frappe.PermissionError):
            retenir(CAISSE, self.client.name, RIB, "Banque")
        self.client.check_permission.assert_called_with("write")
        self.ecrire.assert_not_called()

    def test_caisse_client_invalide_ou_devise_etrangere(self):
        for nom in ("", " ", None, ["!=", ""]):
            with self.assertRaises(frappe.ValidationError):
                self.preparer(dict(CAISSE, nom=nom))
        self.documents.assert_not_called()
        with patch.dict(self.client, disabled=1), self.assertRaisesRegex(frappe.ValidationError, "actif"):
            self.preparer(CAISSE)
        for self.devise, devise_client in (("TND", "EUR"), ("EUR", "TND"), (None, None)):
            self.client.default_currency = devise_client
            with self.assertRaisesRegex(frappe.ValidationError, "TND"):
                self.preparer(CAISSE)
            with self.assertRaisesRegex(frappe.ValidationError, "TND"):
                self.imprimer(CAISSE, dict(CHAMPS, client=self.client.name))
            with self.assertRaisesRegex(frappe.ValidationError, "TND"):
                unwrap(T.retenir)(CAISSE, self.client.name, RIB, "Banque")
        self.memoire.assert_not_called()
        self.ecrire.assert_not_called()

    def test_autorisation_refusee_avant_lecture(self):
        self.roles.side_effect = frappe.PermissionError
        for source in (CLIENT, CAISSE, FOURNISSEUR, ORDRES):
            with self.assertRaises(frappe.PermissionError):
                self.preparer(source)
            with self.assertRaises(frappe.PermissionError):
                self.imprimer(source, CHAMPS)
        with self.assertRaises(frappe.PermissionError):
            unwrap(T.retenir)(CAISSE, self.client.name, RIB, "Banque")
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
