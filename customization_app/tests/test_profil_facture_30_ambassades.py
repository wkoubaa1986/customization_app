"""Patch du profil « 30 jours après facture » des ambassades : la liste et qui reçoit le profil."""
import unittest

from customization_app.patches import profil_facture_30_ambassades as P


class TestAmbassades(unittest.TestCase):
    def test_huit_fiches_nommees_une_a_une(self):
        self.assertEqual(len(P.CLIENTS), 8)
        self.assertEqual(len(set(P.CLIENTS)), 8)
        self.assertTrue(all("mbassade" in c for c in P.CLIENTS))

    def test_l_ambassade_americaine_garde_ses_60_jours(self):
        self.assertNotIn("AMERICAN EMBASSY TUNIS", P.CLIENTS)

    def test_une_ambassade_qui_a_deja_un_accord_le_garde(self):
        deja = {"Ambassade de Suisse en Tunisie", "Ambassade de l'Inde"}
        poses = P.a_poser(P.CLIENTS, deja, set(P.CLIENTS))
        self.assertEqual(len(poses), 6)
        self.assertFalse(deja & set(poses))

    def test_rejoue_sans_effet(self):
        self.assertEqual(P.a_poser(P.CLIENTS, set(P.CLIENTS), set(P.CLIENTS)), [])

    def test_profil_et_remarque(self):
        self.assertEqual(P.PROFIL, "facture_30")
        self.assertTrue(0 < len(P.REMARQUE) <= 1000)


if __name__ == "__main__":
    unittest.main()
