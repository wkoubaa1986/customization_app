"""« Nouveau magasinier » (31/12/2026) — essai SUR LE SITE, sans trace : commit neutralisé, tout annulé."""
import unittest
from unittest import mock

import frappe

from customization_app import arrivee_magasinier as M, sorties_magasin as SM

EMAIL = "essai.magasinier.site@example.com"


class TestRolesDuPoste(unittest.TestCase):
    def test_le_modele(self):
        tous = set(M.ROLES_MAGASINIER) | M.ROLES_DIRECTION | {"Nouveau droit"}
        hedi = list(M.ROLES_MAGASINIER)
        # Un droit donné depuis au titulaire suit le poste ; un droit qu'on lui a retiré aussi.
        self.assertIn("Nouveau droit", M.choisir_roles(hedi + ["Nouveau droit"], tous))
        self.assertNotIn("Item Manager", M.choisir_roles([r for r in hedi if r != "Item Manager"], tous))
        # Quelqu'un de la direction par intérim, un poste vide ou un titulaire sans le rôle : la liste relevée.
        for portes in (hedi + ["System Manager"], [], ["Employee"]):
            self.assertEqual(M.choisir_roles(portes, tous), sorted(hedi))
        self.assertFalse(M.ROLES_DIRECTION & set(M.ROLES_MAGASINIER))
        self.assertEqual(M.choisir_roles([], {"Employee"}), ["Employee"])


class TestNouveauMagasinierSite(unittest.TestCase):
    def setUp(self):
        frappe.set_user("Administrator")
        self.commit = mock.patch.object(frappe.db, "commit", lambda *a, **k: None)
        self.commit.start()
        frappe.db.savepoint("magasinier")
        self.avant = SM.magasinier_en_titre()

    def tearDown(self):
        frappe.set_user("Administrator")
        frappe.db.rollback(save_point="magasinier")
        self.commit.stop()
        frappe.clear_document_cache(M.CONFIG, M.CONFIG)
        frappe.clear_cache(user=EMAIL)
        self.assertEqual(SM.magasinier_en_titre(), self.avant)

    def creer(self, **k):
        return M.nommer_magasinier(**{"nom": "Essai Magasinier Site", "email": EMAIL, "mot_de_passe": "Aqua-Essai-2026!x",
                                      "date_entree": frappe.utils.nowdate(), **k})

    def test_une_nouvelle_personne_prend_le_poste(self):
        if not self.avant:
            self.skipTest("pas de titulaire sur cette copie")
        attendus, anciens = set(M.roles_du_poste()), set(frappe.get_roles(self.avant))
        r = self.creer()
        self.assertEqual(SM.magasinier_en_titre(), EMAIL)
        self.assertEqual(SM.alertes_pour(), [EMAIL])
        portes = set(frappe.get_all("Has Role", filters={"parent": EMAIL, "parenttype": "User"}, pluck="role"))
        self.assertEqual(portes, attendus)
        self.assertFalse(portes & M.ROLES_DIRECTION)
        # Celui qui part garde ses droits jusqu'à son départ, et personne ne lui écrit.
        self.assertEqual(set(frappe.get_roles(self.avant)), anciens)
        self.assertFalse(frappe.db.exists("Notification Log", {"for_user": self.avant, "document_name": r["employe"]}))
        self.assertFalse(any("⚠️" in j for j in r["journal"]), r["journal"])
        for enfant, champ in (("Config Suivi Activite Employe", "employee"), ("Config Optimisation Tournees Exclu", "employe")):
            self.assertTrue(frappe.db.exists(enfant, {champ: r["employe"]}), enfant)
        self.assertFalse(frappe.db.exists("Config Prime Employe", {"employee": r["employe"]}))

    def test_les_droits_sans_le_poste_puis_le_poste(self):
        r = self.creer(titulaire=0)
        self.assertEqual(SM.magasinier_en_titre(), self.avant)
        self.assertTrue(SM.est_principal(EMAIL))
        r2 = M.nommer_magasinier(employe=r["employe"])
        self.assertEqual((r2["employe"], SM.magasinier_en_titre()), (r["employe"], EMAIL))

    def test_un_employe_deja_la_garde_ses_autres_droits(self):
        emp = next((e for e in M.options_magasinier()["employes"]
                    if not SM.est_principal(frappe.db.get_value("Employee", e["value"], "user_id"))), None)
        if not emp:
            self.skipTest("personne à nommer")
        user = frappe.db.get_value("Employee", emp["value"], "user_id")
        avant = set(frappe.get_roles(user))
        M.nommer_magasinier(employe=emp["value"])
        self.assertTrue(avant | set(M.roles_du_poste()) <= set(frappe.get_roles(user)))
        self.assertEqual(SM.magasinier_en_titre(), user)

    def test_conges_de_l_annee_et_arrivee_un_31_decembre(self):
        r = self.creer(date_entree="2026-12-01", conges_payes="1,5".replace(",", "."), titulaire=0)
        self.assertEqual(frappe.db.get_value("Leave Allocation", {"employee": r["employe"], "docstatus": 1},
                                             "new_leaves_allocated"), 1.5)
        r = self.creer(nom="Essai Autre Magasinier", email="autre." + EMAIL, date_entree="2026-12-31", titulaire=0)
        self.assertFalse(frappe.db.exists("Leave Allocation", {"employee": r["employe"]}))

    def test_refus(self):
        with self.assertRaises(frappe.ValidationError):
            self.creer(email="")
        if self.avant:
            frappe.set_user(self.avant)
            for appel in (M.options_magasinier, self.creer):
                with self.assertRaises(frappe.PermissionError):
                    appel()


if __name__ == "__main__":
    unittest.main()
