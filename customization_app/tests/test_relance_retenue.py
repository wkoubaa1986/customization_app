"""Retenue à la source attendue : la dette de 1 % marquée dans Relance paiements (fonctions pures)."""
import unittest

from customization_app import relance_retenue as RR


class TestRessembleAUneRetenue(unittest.TestCase):
    def test_un_pour_cent_exact(self):
        """Enda Tamwil : 111,820 DT restés sur une commande de 11 182 DT."""
        self.assertTrue(RR.ressemble_a_une_retenue(11182.0, 111.820))

    def test_un_pour_cent_a_peu_pres(self):
        """The delights of sea : 209,770 DT pour 20 582 DT, soit 1,019 % — le client a calculé sur une autre base."""
        self.assertTrue(RR.ressemble_a_une_retenue(20582.0, 209.770))

    def test_le_timbre_ne_gene_pas(self):
        self.assertTrue(RR.ressemble_a_une_retenue(4414.113, 44.130))

    def test_une_vraie_dette_n_est_pas_une_retenue(self):
        self.assertFalse(RR.ressemble_a_une_retenue(11182.0, 500.0))
        self.assertFalse(RR.ressemble_a_une_retenue(11182.0, 90.0))       # 0,80 %
        self.assertFalse(RR.ressemble_a_une_retenue(11182.0, 130.0))      # 1,16 %

    def test_sous_mille_dinars_pas_de_retenue(self):
        self.assertFalse(RR.ressemble_a_une_retenue(800.0, 8.0))

    def test_piece_qui_porte_deja_sa_retenue(self):
        """La retenue est déjà logée : ce qui reste dû est une vraie dette."""
        self.assertFalse(RR.ressemble_a_une_retenue(11182.0, 111.820, deja_retenue=True))

    def test_rien_du(self):
        self.assertFalse(RR.ressemble_a_une_retenue(11182.0, 0))


class TestRetenir(unittest.TestCase):
    DETTES = [
        {"customer": "Enda Tamwil", "doctype": "Sales Order", "name": "SO-1", "dette": 111.820},
        {"customer": "Enda Tamwil", "doctype": "Sales Order", "name": "SO-2", "dette": 300.0},
        {"customer": "Autre", "doctype": "Sales Invoice", "name": "SI-1", "dette": 50.0},
        {"customer": "Autre", "doctype": "Sales Invoice", "name": "SI-2", "dette": 50.0},
        {"customer": "Inconnu", "doctype": "Sales Order", "name": "SO-9", "dette": 10.0},
    ]
    TTC = {"SO-1": 11182.0, "SO-2": 11182.0, "SI-1": 5000.0, "SI-2": 5000.0}

    def test_seules_les_dettes_de_un_pour_cent_sont_marquees(self):
        r = RR.retenir(self.DETTES, self.TTC)
        self.assertEqual([p["piece"] for p in r["Enda Tamwil"]], ["SO-1"])
        self.assertEqual(r["Enda Tamwil"][0]["montant"], 111.820)
        self.assertEqual(sorted(p["piece"] for p in r["Autre"]), ["SI-1", "SI-2"])
        self.assertNotIn("Inconnu", r)                   # pièce sans TTC connu (annulée) : rien

    def test_piece_qui_a_deja_sa_retenue_ecartee(self):
        r = RR.retenir(self.DETTES, self.TTC, pieces_avec_retenue={"SI-1"})
        self.assertEqual([p["piece"] for p in r["Autre"]], ["SI-2"])

    def test_certificat_deja_arrive(self):
        r = RR.retenir(self.DETTES, self.TTC, certificats={"SO-1": "CERT-7"})
        self.assertEqual(r["Enda Tamwil"][0]["certificat_recu"], "CERT-7")
        self.assertIsNone(r["Autre"][0]["certificat_recu"])


if __name__ == "__main__":
    unittest.main()
