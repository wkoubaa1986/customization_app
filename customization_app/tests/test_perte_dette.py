"""Passer une dette en perte de non paiement (perte_dette) — les règles pures, sans base."""
import unittest

from customization_app import perte_dette as PD


def piece(**kw):
    base = {"name": "ACC-PAY-1", "docstatus": 1, "payment_type": "Receive", "party_type": "Customer",
            "party": "Tarak El Abed", "mode_of_payment": PD.MODE_DETTE, "paid_to": PD.COMPTE_DETTE, "paid_amount": 196.0}
    base.update(kw)
    return base


def ligne(uid="375a8e79c089", mode=PD.MODE_DETTE, montant=196.0, **kw):
    return dict({"name": "L-" + (uid or "x"), "custom_row_uid": uid, "mode_of_payment": mode, "payment_amount": montant}, **kw)


class TestEmpreinte(unittest.TestCase):
    def test_meme_empreinte_que_le_server_script(self):
        # Empreinte réelle de ACC-PAY-2026-02857 (SAL-ORD-2026-01722, dette de 196 du 22/05/2026).
        self.assertEqual(PD.empreinte(196, PD.MODE_DETTE, "", None, "2026-05-22"),
                         "97927a5a477048e8123d4d07100716c15be14b085ea9c252e6f913471632e63b")

    def test_le_mode_et_la_date_changent_l_empreinte(self):
        dette = PD.empreinte(196, PD.MODE_DETTE, "", None, "2026-05-22")
        self.assertNotEqual(dette, PD.empreinte(196, PD.MODE_PERTE, "", None, "2026-05-22"))
        self.assertNotEqual(dette, PD.empreinte(196, PD.MODE_DETTE, "", None, "2026-12-11"))

    def test_banque_et_numero_absents_valent_vide(self):
        self.assertEqual(PD.empreinte(87, PD.MODE_PERTE, None, None, "2026-12-11"),
                         PD.empreinte(87.0, PD.MODE_PERTE, "", "", "2026-12-11"))


class TestRefus(unittest.TestCase):
    def test_une_dette_de_commande_du_client_passe(self):
        self.assertIsNone(PD.refus(piece(), "Tarak El Abed"))

    def test_piece_introuvable_annulee_ou_d_un_autre_client(self):
        self.assertIn("introuvable", PD.refus(None, "Tarak El Abed"))
        self.assertIn("plus validée", PD.refus(piece(docstatus=2), "Tarak El Abed"))
        self.assertIn("autre client", PD.refus(piece(party="Autre"), "Tarak El Abed"))

    def test_un_cheque_impaye_ne_passe_pas_par_ce_bouton(self):
        raison = PD.refus(piece(mode_of_payment="Chèque", paid_to="Chèques sans provision - A&S"), "Tarak El Abed")
        self.assertIn("Régulariser", raison)

    def test_une_dette_aramex_n_est_pas_une_dette_du_client(self):
        raison = PD.refus(piece(paid_to="Livraison Aramex - A&S"), "Tarak El Abed")
        self.assertIn("Livraison Aramex", raison)

    def test_un_paiement_fournisseur_est_refuse(self):
        self.assertIn("règlement de client", PD.refus(piece(payment_type="Pay"), "Tarak El Abed"))

    def test_le_retour_exige_une_piece_de_perte(self):
        perte = piece(mode_of_payment=PD.MODE_PERTE, paid_to=PD.COMPTE_PERTE)
        self.assertIsNone(PD.refus(perte, "Tarak El Abed", PD.MODE_PERTE, PD.COMPTE_PERTE))
        self.assertIn("n'est plus en", PD.refus(piece(), "Tarak El Abed", PD.MODE_PERTE, PD.COMPTE_PERTE))


class TestLigneASuivre(unittest.TestCase):
    def test_la_ligne_que_la_piece_memorise(self):
        lignes = [ligne("aaa", "Espèces", 100), ligne("375a8e79c089"), ligne("bbb", PD.MODE_DETTE, 196)]
        trouvee, raison = PD.ligne_a_suivre(lignes, "375a8e79c089", 196, PD.MODE_DETTE)
        self.assertIsNone(raison)
        self.assertEqual(trouvee["custom_row_uid"], "375a8e79c089")

    def test_ligne_memorisee_retouchee_depuis(self):
        trouvee, raison = PD.ligne_a_suivre([ligne(montant=150)], "375a8e79c089", 196, PD.MODE_DETTE)
        self.assertIsNone(trouvee)
        self.assertIn("à rectifier à la main", raison)

    def test_ligne_memorisee_disparue(self):
        trouvee, raison = PD.ligne_a_suivre([ligne("autre")], "375a8e79c089", 196, PD.MODE_DETTE)
        self.assertIsNone(trouvee)
        self.assertIn("introuvable", raison)

    def test_sans_identifiant_une_seule_ligne_evidente(self):
        trouvee, raison = PD.ligne_a_suivre([ligne(None), ligne(None, "Chèque", 500)], None, 196, PD.MODE_DETTE)
        self.assertIsNone(raison)
        self.assertEqual(trouvee["payment_amount"], 196.0)

    def test_sans_identifiant_deux_lignes_identiques_on_ne_devine_pas(self):
        trouvee, raison = PD.ligne_a_suivre([ligne(None), ligne(None)], None, 196, PD.MODE_DETTE)
        self.assertIsNone(trouvee)
        self.assertIn("plusieurs lignes", raison)

    def test_sans_identifiant_aucune_ligne(self):
        trouvee, raison = PD.ligne_a_suivre([ligne(None, "Chèque")], None, 196, PD.MODE_DETTE)
        self.assertIsNone(trouvee)
        self.assertIn("aucune ligne", raison)


class TestDivers(unittest.TestCase):
    def test_la_remarque_garde_l_ancienne(self):
        self.assertEqual(PD.remarque("Montant reçu\n", "Passée en perte"), "Montant reçu\nPassée en perte")
        self.assertEqual(PD.remarque(None, "Passée en perte"), "Passée en perte")

    def test_resume(self):
        self.assertEqual(PD.resume_pertes([{"montant": 196}, {"montant": 87.5}]), {"montant": 283.5, "nombre": 2})
        self.assertEqual(PD.resume_pertes([]), {"montant": 0.0, "nombre": 0})


if __name__ == "__main__":
    unittest.main()
