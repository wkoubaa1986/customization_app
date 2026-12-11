"""Patch des deux profils « 30 jours après facture » : qui reçoit le profil (fonction pure)."""
import unittest

from customization_app.patches import profil_facture_30_enda_delights as P


class TestAPoser(unittest.TestCase):
    def test_les_deux_clients_connus_et_sans_accord(self):
        self.assertEqual(P.a_poser(P.CLIENTS, set(), set(P.CLIENTS)), list(P.CLIENTS))

    def test_un_client_qui_a_deja_un_accord_est_laisse(self):
        self.assertEqual(P.a_poser(P.CLIENTS, {"Enda Tamwil"}, set(P.CLIENTS)), ["The delights of sea"])

    def test_un_client_absent_de_la_base_est_saute(self):
        self.assertEqual(P.a_poser(P.CLIENTS, set(), {"Enda Tamwil"}), ["Enda Tamwil"])

    def test_rejoue_sans_effet(self):
        self.assertEqual(P.a_poser(P.CLIENTS, set(P.CLIENTS), set(P.CLIENTS)), [])


if __name__ == "__main__":
    unittest.main()
