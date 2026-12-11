"""Grille de paiement du dev recopiée en prod (patch grille_paiement_prod_20261211, sa décision du 11/12/2026)."""
import os
import unittest
from unittest import mock

from customization_app.patches import grille_paiement_prod_20261211 as G
from customization_app.profils_paiement import PROFILS

ICI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# La Config Prime de la prod au 11/12/2026 09:42 (copie de ce matin).
GRILLE_PROD = [
    {"customer_group": "Compte Pro", "profil_paiement": "15_90", "jours_dette": 30, "jours_echeance": 90},
    {"customer_group": "Quincaillerie", "profil_paiement": "15_90", "jours_dette": 15, "jours_echeance": 90},
    {"customer_group": "Technicien", "profil_paiement": "15_60", "jours_dette": 15, "jours_echeance": 60},
    {"customer_group": "Pro Grand Rayon", "profil_paiement": "15_60", "jours_dette": 15, "jours_echeance": 60},
]


class TestDonnees(unittest.TestCase):
    def test_grille_relevee_sur_le_dev(self):
        d = G.donnees()
        self.assertEqual(len(d["politique_paiement"]), 5)
        self.assertEqual(len(d["accords_paiement"]), 48)
        self.assertEqual(len({a["customer"] for a in d["accords_paiement"]}), 48)
        for ligne in d["politique_paiement"] + d["accords_paiement"]:
            self.assertIn(ligne["profil_paiement"], PROFILS)

    def test_pose_avant_le_figement_de_l_historique(self):
        with open(os.path.join(ICI, "patches.txt"), encoding="utf-8") as f:
            lignes = [l.strip() for l in f if l.strip() and not l.startswith("#")]
        self.assertLess(lignes.index("customization_app.patches.grille_paiement_prod_20261211"),
                        lignes.index("customization_app.patches.profils_initiaux_historique"))

    def test_le_dev_n_est_pas_touche(self):
        with mock.patch.object(G.frappe, "local", mock.Mock(site="mysite.localhost")), \
                mock.patch.object(G, "appliquer") as appliquer:
            G.execute()
        appliquer.assert_not_called()


class TestSurLeSite(unittest.TestCase):
    """SANS TRACE : la Config Prime remise comme en prod, puis la grille du dev posée par-dessus."""

    def setUp(self):
        import frappe
        if not getattr(frappe.local, "site", None) or not frappe.db \
                or not frappe.db.exists("DocType", "Config Prime Accord Paiement"):
            self.skipTest("site absent")
        frappe.db.savepoint("grille_prod")
        self.addCleanup(frappe.db.rollback, save_point="grille_prod")
        d = G.donnees()
        manquants = {a["customer"] for a in d["accords_paiement"]} - set(
            frappe.get_all("Customer", filters={"name": ["in", [a["customer"] for a in d["accords_paiement"]]]},
                           pluck="name"))
        if manquants:
            self.skipTest("clients de la grille absents de ce site")
        cfg = frappe.get_doc("Config Prime")
        cfg.set("politique_paiement", [dict(l) for l in GRILLE_PROD])
        cfg.set("accords_paiement", [])
        cfg.save(ignore_permissions=True)

    def _lignes(self):
        import frappe
        cfg = frappe.get_doc("Config Prime")
        groupes = {(l.customer_group or None): (l.profil_paiement, l.jours_dette, l.jours_echeance)
                   for l in cfg.politique_paiement}
        accords = {l.customer: (l.profil_paiement, l.jours_dette, l.jours_echeance, l.remarque or None)
                   for l in cfg.accords_paiement}
        return groupes, accords

    def test_la_prod_prend_la_grille_du_dev(self):
        r = G.appliquer()
        self.assertEqual(r["absents"], [])
        self.assertEqual(r["accords"], 48)
        self.assertEqual(r["groupes"], 4)  # Quincaillerie est déjà la même en prod
        d = G.donnees()
        groupes, accords = self._lignes()
        self.assertEqual(groupes, {l["customer_group"]: (l["profil_paiement"], l["jours_dette"], l["jours_echeance"])
                                   for l in d["politique_paiement"]})
        self.assertEqual(accords, {a["customer"]: (a["profil_paiement"], a["jours_dette"], a["jours_echeance"],
                                                   a["remarque"] or None) for a in d["accords_paiement"]})

    def test_rejoue_sans_rien_changer(self):
        G.appliquer()
        self.assertEqual(G.appliquer(), {"groupes": 0, "accords": 0, "absents": []})

    def test_client_absent_saute_sans_bloquer(self):
        d = G.donnees()
        d["accords_paiement"].append(dict(d["accords_paiement"][0], customer="Client inexistant 11-12-2026"))
        r = G.appliquer(d)
        self.assertEqual(r["absents"], ["Client inexistant 11-12-2026"])
        self.assertEqual(r["accords"], 48)
