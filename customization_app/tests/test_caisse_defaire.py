"""« 🔁 Refaire » une dépense de caisse (28/11/2026) — fonctions pures de caisse_defaire.

Le cas d'origine : Jamel saisit la facture CITERNES PLAST n° 2254 en « Dépense avec facture / En partie achat »
(écriture, commande, réception, fiche, écriture de solde) au lieu de « Facture d'achat ». Nejib annule l'écriture de
solde à la main, puis la commande refuse (liée à la réception) et la réception refuse (commande fermée).
"""
import unittest

from customization_app import caisse_defaire as D


def saisie(**plus):
    """L'inventaire d'une dépense avec facture simple, payée par chèque, que rien n'empêche de défaire."""
    inv = {"je": "ACC-JV-1", "docstatus": 1, "origine": True, "date": "2026-11-28", "auteur": "jamel@x", "caisse": "Jamel",
           "infos": {"type_depense": "Dépense avec facture", "montant": 136.214, "fractionne": 0},
           "fiche": None, "depense": None, "part": None, "bls": [], "achat": None, "ordre_traite": False,
           "certificat": None, "dossier_envoye": None, "mouvements": [], "accord": None, "cloture": None}
    inv.update(plus)
    return inv


RECEPTION = {"name": "MAT-PRE-1", "docstatus": 1, "status": "Closed", "per_billed": 0, "manque": [], "purchase_order": "PUR-ORD-1"}


class TestAutreType(unittest.TestCase):
    def test_les_deux_types_factures_s_echangent(self):
        self.assertEqual(D.autre_type("Dépense avec facture"), "Facture d'achat")
        self.assertEqual(D.autre_type("Facture d'achat"), "Dépense avec facture")

    def test_une_depense_non_facturee_devient_une_depense_avec_facture(self):
        self.assertEqual(D.autre_type("Dépense non facturée"), "Dépense avec facture")
        self.assertEqual(D.autre_type(None), "Dépense avec facture")


class TestDroit(unittest.TestCase):
    def test_un_responsable_peut_toujours(self):
        self.assertEqual(D.motif_droit(True, False, False, "CLO-1", "Jamel"), "")

    def test_l_auteur_le_jour_meme_tant_que_sa_caisse_n_est_pas_comptee(self):
        self.assertEqual(D.motif_droit(False, True, True, None, "Jamel"), "")

    def test_un_collegue_ne_refait_pas_la_saisie_d_un_autre(self):
        self.assertIn("Jamel", D.motif_droit(False, False, True, None, "Jamel"))

    def test_l_auteur_ne_refait_pas_une_saisie_d_un_autre_jour(self):
        self.assertIn("pas d'aujourd'hui", D.motif_droit(False, True, False, None, "Jamel"))

    def test_l_auteur_ne_refait_pas_une_saisie_d_une_caisse_deja_comptee(self):
        self.assertIn("CLO-9", D.motif_droit(False, True, True, "CLO-9", "Jamel"))


class TestRefus(unittest.TestCase):
    def test_une_saisie_simple_se_defait(self):
        self.assertEqual(D.motif_refus(saisie()), "")

    def test_le_cas_de_jamel_se_defait_meme_a_moitie_defait(self):
        """Part en stock, commande et réception fermées, écriture de solde déjà annulée à la main."""
        inv = saisie(depense={"name": "DAP-1950", "reglement_journal_entry": "ACC-JV-1", "purchase_order": "PUR-ORD-1"},
                     part={"fiche": "FAS-1951", "purchase_order": "PUR-ORD-1", "journal_entry": "ACC-JV-2",
                           "purchase_invoice": None, "receptions": [RECEPTION]})
        self.assertEqual(D.motif_refus(inv), "")

    def test_pas_une_ecriture_de_la_caisse(self):
        self.assertIn("pas été saisie depuis la caisse", D.motif_refus(saisie(origine=False)))

    def test_deja_annulee(self):
        self.assertIn("pas validée", D.motif_refus(saisie(docstatus=2)))

    def test_paiement_fractionne(self):
        self.assertIn("fractionné", D.motif_refus(saisie(infos={"type_depense": "Dépense avec facture", "fractionne": 1})))

    def test_traite(self):
        self.assertIn("traite", D.motif_refus(saisie(ordre_traite=True)))

    def test_certificat_de_retenue_emis(self):
        self.assertIn("TEJ", D.motif_refus(saisie(certificat="Émis")))
        self.assertEqual(D.motif_refus(saisie(certificat="À émettre")), "")

    def test_dossier_du_mois_parti_chez_le_comptable(self):
        self.assertIn("2026-09", D.motif_refus(saisie(dossier_envoye="2026-09")))

    def test_depense_reglee_depuis(self):
        inv = saisie(depense={"name": "DAP-1", "reglement_journal_entry": "ACC-JV-99"})
        self.assertIn("ACC-JV-99", D.motif_refus(inv))

    def test_article_deja_sorti_du_stock(self):
        recu = dict(RECEPTION, manque=[{"item_code": "C-100", "warehouse": "Magasins", "qty": 1, "reste": 0}])
        inv = saisie(depense={"name": "DAP-1"}, part={"fiche": "FAS-1", "purchase_order": "PUR-ORD-1", "receptions": [recu]})
        motif = D.motif_refus(inv)
        self.assertIn("C-100", motif)
        self.assertIn("sorti du stock", motif)

    def test_reception_deja_facturee(self):
        inv = saisie(depense={"name": "DAP-1"}, part={"fiche": "FAS-1", "receptions": [dict(RECEPTION, per_billed=100)]})
        self.assertIn("déjà facturée", D.motif_refus(inv))

    def test_part_stock_deja_sur_une_facture_d_achat(self):
        inv = saisie(depense={"name": "DAP-1"}, part={"fiche": "FAS-1", "purchase_invoice": "ACC-PINV-1", "receptions": []})
        self.assertIn("ACC-PINV-1", D.motif_refus(inv))

    def test_facture_d_achat_validee_par_le_comptable(self):
        inv = saisie(infos={"type_depense": "Facture d'achat"},
                     fiche={"name": "FAS-1", "paiements": [], "ecritures": ["ACC-JV-1"]},
                     achat={"purchase_invoice": "ACC-PINV-1", "docstatus": 1, "preparee_par_caisse": True})
        self.assertIn("déjà validée", D.motif_refus(inv))

    def test_brouillon_commence_par_le_comptable(self):
        inv = saisie(infos={"type_depense": "Facture d'achat"},
                     fiche={"name": "FAS-1", "paiements": [], "ecritures": ["ACC-JV-1"]},
                     achat={"purchase_invoice": "ACC-PINV-1", "docstatus": 0, "preparee_par_caisse": False})
        self.assertIn("Le comptable a commencé", D.motif_refus(inv))

    def test_brouillon_prepare_par_la_caisse_se_defait(self):
        inv = saisie(infos={"type_depense": "Facture d'achat"},
                     fiche={"name": "FAS-1", "paiements": [], "ecritures": ["ACC-JV-1"]},
                     achat={"purchase_invoice": "ACC-PINV-1", "docstatus": 0, "preparee_par_caisse": True,
                            "nouveaux": [RECEPTION], "fiches_bl": []})
        self.assertEqual(D.motif_refus(inv), "")

    def test_facture_deja_payee(self):
        inv = saisie(infos={"type_depense": "Facture d'achat"},
                     fiche={"name": "FAS-1", "paiements": ["ACC-PAY-1"], "ecritures": []})
        self.assertIn("ACC-PAY-1", D.motif_refus(inv))

    def test_fiche_qui_a_deja_sa_commande(self):
        inv = saisie(infos={"type_depense": "Facture d'achat"},
                     fiche={"name": "FAS-1", "paiements": [], "ecritures": ["ACC-JV-1"], "purchase_order": "PUR-ORD-7"})
        self.assertIn("PUR-ORD-7", D.motif_refus(inv))


class TestPhrases(unittest.TestCase):
    def test_le_cas_de_jamel(self):
        inv = saisie(depense={"name": "DAP-1950"},
                     part={"fiche": "FAS-1951", "purchase_order": "PUR-ORD-1", "receptions": [RECEPTION]})
        texte = " ".join(D.phrases(inv))
        for mot in ("ACC-JV-1", "136,214", "PUR-ORD-1", "MAT-PRE-1", "DAP-1950"):
            self.assertIn(mot, texte)

    def test_les_bl_couverts_et_la_banque(self):
        inv = saisie(depense={"name": "DAP-1"}, bls=[{"name": "FAS-0319", "numero_bl": "B26001723"}], mouvements=["m1"])
        texte = " ".join(D.phrases(inv))
        self.assertIn("B26001723", texte)
        self.assertIn("banque", texte)

    def test_la_facture_preparee(self):
        inv = saisie(infos={"type_depense": "Facture d'achat", "montant": 207.158}, fiche={"name": "FAS-1907"},
                     achat={"purchase_invoice": "ACC-PINV-1", "fiches_bl": [{"name": "FAS-0317", "numero_bl": "BL2615138"}],
                            "nouveaux": [RECEPTION]})
        texte = " ".join(D.phrases(inv))
        for mot in ("ACC-PINV-1", "BL2615138", "MAT-PRE-1"):
            self.assertIn(mot, texte)


if __name__ == "__main__":
    unittest.main()
