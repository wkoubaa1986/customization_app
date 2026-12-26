"""Dette restante d'une facture « Payé » (26/12/2026) : les règles pures, vente et achat."""
import unittest

from customization_app import facture_dette as D

DETTES, IMPAYES = "Dettes - A&S", "Chèques sans provision - A&S"


def ref(facture, piece, net, paye, alloue, compte=DETTES, date="2026-11-12", numero=""):
    return {"facture": facture, "piece": piece, "date": date, "compte": compte, "net": net, "paye": paye, "alloue": alloue,
            "numero": numero}


def ordre(je, montant, echeance, numero="T1"):
    return {"journal_entry": je, "montant": montant, "echeance": echeance, "numero": numero}


def ligne(je, facture, montant):
    return {"journal_entry": je, "facture": facture, "montant": montant}


class TestVente(unittest.TestCase):
    def test_dette_accordee_sur_une_facture(self):
        d = D.dettes_vente([ref("F1", "P1", 350, 350, 350)])
        self.assertEqual(d["F1"]["montant"], 350)
        self.assertEqual(d["F1"]["lignes"][0]["texte"], "Dette accordée le 12/11/2026 : 350,000 DT")

    def test_une_dette_sur_deux_factures_et_deux_dettes_sur_une(self):
        d = D.dettes_vente([ref("F1", "P1", 500, 500, 200), ref("F2", "P1", 500, 500, 300), ref("F1", "P2", 80, 80, 80)])
        self.assertEqual((d["F1"]["montant"], d["F2"]["montant"]), (280, 300))

    def test_cheque_impaye_regularise_en_partie_puis_en_entier(self):
        r = [ref("F1", "CH1", 1000, 1000, 600, IMPAYES, numero="0012345")]
        d = D.dettes_vente(r, {"CH1": 400})
        self.assertEqual(d["F1"]["montant"], 360, "il reste 600 sur 1 000 : la facture en porte sa part")
        self.assertIn("Chèque impayé n° 0012345", d["F1"]["lignes"][0]["texte"])
        self.assertEqual(D.dettes_vente(r, {"CH1": 1000}), {})

    def test_petites_pieces_du_meme_jour_en_une_ligne(self):
        d = D.dettes_vente([ref("F1", "P%d" % i, 10, 10, 10) for i in range(61)] + [ref("F1", "Q1", 5, 5, 5, date="2026-12-01")])
        self.assertEqual([l["texte"] for l in d["F1"]["lignes"]],
                         ["Dette accordée le 12/11/2026 : 610,000 DT (61 pièces)", "Dette accordée le 01/12/2026 : 5,000 DT"])
        self.assertEqual(d["F1"]["montant"], 615)

    def test_piece_passee_en_perte(self):
        self.assertEqual(D.dettes_vente([ref("F1", "P1", 350, 350, 350)], soldees={"P1"}), {})

    def test_montant_a_la_francaise(self):
        self.assertEqual([D.dt(x) for x in (350, 1253.5, 19388.88)], ["350,000", "1 253,500", "19 388,880"])


class TestAchat(unittest.TestCase):
    def test_une_traite_solde_deux_factures(self):
        d = D.dettes_achat([ordre("JE1", 3476.772, "2026-12-31")], [ligne("JE1", "F132", 476.772), ligne("JE1", "F114", 3000)])
        self.assertEqual((d["F132"]["montant"], d["F114"]["montant"]), (476.772, 3000))
        self.assertEqual(d["F114"]["lignes"][0]["texte"], "Traite n° T1 : 3 000,000 DT, échéance du 31/12/2026")

    def test_une_facture_sur_plusieurs_traites(self):
        d = D.dettes_achat([ordre("JE2", 3600, "2027-02-28", "T3"), ordre("JE1", 3600, "2027-01-31", "T2")],
                           [ligne("JE1", "F140", 2528.854), ligne("JE1", "F132", 1071.146), ligne("JE2", "F140", 3600)])
        self.assertEqual(d["F140"]["montant"], 6128.854)
        self.assertEqual(D.resume(D.ACHAT, d["F140"]["lignes"]), "2 traites, la dernière le 28/02/2027")

    def test_traite_passee_ou_ecriture_annulee(self):
        self.assertEqual(D.dettes_achat([], [ligne("JE1", "F1", 100)]), {})
        self.assertEqual(D.dettes_achat([ordre("JE9", 100, "2027-01-01")], []), {})

    def test_ecriture_a_deux_traites_dont_une_passee(self):
        d = D.dettes_achat([ordre("JE1", 500, "2027-02-01", "T2")], [ligne("JE1", "F1", 1000)])
        self.assertEqual(d["F1"]["montant"], 500)
