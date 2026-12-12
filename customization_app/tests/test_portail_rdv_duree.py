"""Portail /rdv : une intervention plus longue qu'une demi-journée ne se réserve pas en ligne (12/12/2026)."""
import unittest
from unittest import mock

import frappe

from customization_app import portail_rdv as P
from customization_app import portail_rdv_planning as PL

FENETRES = {"matin": ("09:30:00", "12:30:00"), "apres_midi": ("13:30:00", "17:30:00")}


class TestTropLong(unittest.TestCase):

    def setUp(self):
        self.p = mock.patch.object(PL, "fenetres", lambda: FENETRES)
        self.p.start()

    def tearDown(self):
        self.p.stop()

    def test_tient_dans_l_apres_midi(self):
        self.assertIsNone(P._trop_long(PL, 240))
        self.assertIsNone(P._trop_long(PL, 75))
        self.assertIsNone(P._trop_long(PL, None))

    def test_plus_long_que_l_apres_midi(self):
        self.assertEqual(P._trop_long(PL, 360), "6 h")
        self.assertEqual(P._trop_long(PL, 245), "4 h 05")

    def test_refus_avec_le_numero(self):
        with self.assertRaises(frappe.ValidationError) as e:
            P._refuser_en_ligne({"tel_support": "70 000 000"}, P._refus_en_ligne(PL, 420))
        frappe.local.message_log = []
        self.assertIn("7 h", str(e.exception))
        self.assertIn("70 000 000", str(e.exception))
        P._refuser_en_ligne({}, None)          # rien à refuser : rien


class TestMachinesEnLigne(unittest.TestCase):
    """Colonne « RDV en ligne » de « Règles d'installation » > Durée par machine (12/12/2026) : le domestique sans
    les adoucisseurs, pour le moment — réglable là, avec les temps de main d'œuvre."""

    REGLAGE = {"Osmoseur domestique": True, 'Osmoseur commercial 20"': False}

    def test_reglage_vide_aucune_restriction(self):
        self.assertEqual(PL.machines_refusees(['Osmoseur commercial 20"'], reglage=None), [])
        self.assertEqual(PL.machines_refusees(['Osmoseur commercial 20"'], reglage={}), [])

    def test_decochee_refusee_cochee_acceptee(self):
        self.assertEqual(PL.machines_refusees(["Osmoseur domestique"], reglage=self.REGLAGE), [])
        self.assertEqual(PL.machines_refusees(["Osmoseur domestique", 'Osmoseur commercial 20"'], reglage=self.REGLAGE),
                         ['Osmoseur commercial 20"'])

    def test_machine_ajoutee_depuis_refusee(self):
        self.assertEqual(PL.machines_refusees(["Nouvelle machine"], reglage=self.REGLAGE), ["Nouvelle machine"])

    def test_machine_inconnue_du_client_acceptee(self):
        self.assertEqual(PL.machines_refusees([], reglage=self.REGLAGE), [])

    def test_lu_dans_les_durees(self):
        from customization_app import duree_tache as DT
        lignes = [DT.ligne("Osmoseur domestique", (), (), 75, 30, 45, 1),
                  DT.ligne("Adoucisseur monobloc", (), (), 240, 105, 150, 0)]
        with mock.patch.object(DT, "reglage", lambda: {"lignes": lignes, "part": 25}):
            self.assertEqual(PL.machines_en_ligne(), {"Osmoseur domestique": True, "Adoucisseur monobloc": False})
            self.assertEqual(PL.machines_refusees(["Adoucisseur monobloc"]), ["Adoucisseur monobloc"])
        # Aucune case cochée : aucune restriction (la colonne vient d'arriver, le patch n'est pas passé).
        lignes = [DT.ligne("Osmoseur domestique", (), (), 75, 30, 45, 0)]
        with mock.patch.object(DT, "reglage", lambda: {"lignes": lignes, "part": 25}):
            self.assertIsNone(PL.machines_en_ligne())
            self.assertEqual(PL.machines_refusees(["Osmoseur domestique"]), [])

    def test_domestique_sans_adoucisseur_par_defaut(self):
        from customization_app import duree_tache as DT
        defaut = {DT.ligne(*d)["categorie"]: DT.ligne(*d)["en_ligne"] for d in DT.DEFAUT}
        self.assertEqual(set(DT.EN_LIGNE_DEFAUT) - set(defaut), set())       # toutes existent dans les durées
        self.assertEqual({c for c, e in defaut.items() if e}, set(DT.EN_LIGNE_DEFAUT))
        self.assertFalse([c for c in DT.EN_LIGNE_DEFAUT if "doucisseur" in c])
        self.assertFalse(defaut["Adoucisseur monobloc"])
        self.assertTrue(defaut["Osmoseur domestique"])
        self.assertFalse(defaut['Osmoseur commercial 20"'])

    def test_refus_de_l_app(self):
        with mock.patch.object(PL, "fenetres", lambda: FENETRES), \
                mock.patch.object(PL, "machines_en_ligne", lambda: self.REGLAGE):
            self.assertIsNone(P._refus_en_ligne(PL, 30, ["Osmoseur domestique"]))
            self.assertIn('Osmoseur commercial 20"', P._refus_en_ligne(PL, 105, ['Osmoseur commercial 20"']))
            # Le magasin impose un technicien : l'appareil passe, pas la durée.
            self.assertIsNone(P._refus_en_ligne(PL, 105, ['Osmoseur commercial 20"'], employe_fixe="HR-EMP-1"))
            self.assertIn("6 h", P._refus_en_ligne(PL, 360, ["Osmoseur domestique"], employe_fixe="HR-EMP-1"))
