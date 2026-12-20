"""Tests des modes « Virement » et « Traite bancaire » des dépenses de caisse
(demande utilisateur 16/09/2026).

Convention : `unittest.TestCase` pur, aucune base. Ce qui se teste : la règle de
saisie par mode, le COMPTE crédité (la traite attend sur le découvert, jamais la
banque), la mention de remarque de la traite et sa relecture (rapport de caisse,
bank_retenue_sync), et la lecture du mode par le rapport.
"""
from __future__ import annotations

import os
import unittest

from customization_app import caisse_depenses as CD
from customization_app import rapport_caisse_journaliere as RCJ

DIALOGUE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "customize_erpnext", "page", "caisse_journaliere",
                        "caisse_journaliere.js")


class TestReglesDeSaisie(unittest.TestCase):
    def test_les_modes(self):
        self.assertEqual(CD.MODES, ("Espèces", "Chèque", "Carte de crédit", "Virement",
                                    "Traite bancaire"))

    def test_le_cheque_garde_ses_regles(self):
        self.assertIn("7 chiffres", CD.motif_refus_reglement("Chèque", "12", "BIAT", "p"))
        self.assertIn("banque", CD.motif_refus_reglement("Chèque", "1234567", "", "p"))
        self.assertIn("photo", CD.motif_refus_reglement("Chèque", "1234567", "BIAT", None))
        self.assertEqual(CD.motif_refus_reglement("Chèque", "1234567", "BIAT", "p"), "")

    def test_le_virement_accepte_une_reference_vide(self):
        # La banque d'où il part, elle, est exigée (16/12/2026, cf. test_caisse_banque_depense).
        self.assertEqual(CD.motif_refus_reglement("Virement", "", "BIAT", None), "")
        self.assertEqual(CD.motif_refus_reglement("Virement", "FT26260ABCDE", "Zitouna", None), "")
        self.assertIn("3 à 30", CD.motif_refus_reglement("Virement", "a b", "BIAT", None))

    def test_la_traite_exige_numero_et_echeance(self):
        self.assertIn("4 à 20", CD.motif_refus_reglement("Traite bancaire", "12", "", None,
                                                          "2026-10-30"))
        self.assertIn("échéance", CD.motif_refus_reglement("Traite bancaire", "4521", "", None))
        self.assertEqual(CD.motif_refus_reglement("Traite bancaire", "4521", "Zitouna", None,
                                                  "2026-10-30"), "")

    def test_especes_et_carte_sans_contrainte(self):
        self.assertEqual(CD.motif_refus_reglement("Espèces", "", "", None), "")
        # La carte : rien d'autre que la banque d'où part le paiement (16/12/2026).
        self.assertEqual(CD.motif_refus_reglement("Carte de crédit", "", "Zitouna", None), "")
        self.assertIn("Zitouna ou BIAT", CD.motif_refus_reglement("Carte de crédit", "", "", None))


class TestComptes(unittest.TestCase):
    def test_la_traite_attend_sur_le_decouvert(self):
        self.assertEqual(CD.compte_credit("Traite bancaire"), CD.COMPTE_DECOUVERT)

    def test_les_autres_modes_bancaires_vont_a_leur_banque(self):
        """Plus de Zitouna par défaut (16/12/2026) : chaque règlement va au compte de SA banque."""
        for mode in ("Chèque", "Carte de crédit", "Virement"):
            self.assertEqual(CD.compte_credit(mode, "Zitouna"), CD.COMPTE_ZITOUNA, mode)
            self.assertEqual(CD.compte_credit(mode, "BIAT"), CD.COMPTE_BIAT, mode)

    def test_les_especes_sortent_de_la_caisse(self):
        self.assertEqual(CD.compte_credit("Espèces"), CD.COMPTE_ESPECES)

    def test_lignes_credit(self):
        regs = [{"mode": "Espèces", "montant": 10}, {"mode": "Traite bancaire", "montant": 90},
                {"mode": "Pas payé", "montant": 5}]
        self.assertEqual([(l["account"], l["credit_in_account_currency"])
                          for l in CD._lignes_credit(regs)],
                         [(CD.COMPTE_ESPECES, 10), (CD.COMPTE_DECOUVERT, 90)])


class TestMentionTraite(unittest.TestCase):
    REG = {"mode": "Traite bancaire", "montant": 1250.5, "n_cheque": "4521",
           "banque": "Amen Bank", "echeance": "2026-11-15"}

    def setUp(self):
        # `_()` a besoin d'un site : seule la LOGIQUE se teste ici.
        self._vrai = CD._
        CD._ = lambda message: message

    def tearDown(self):
        CD._ = self._vrai

    def test_libelle_et_relecture(self):
        texte = CD.libelle_traite(self.REG)
        self.assertEqual(texte, "Traite N° 4521 - Bq Amen Bank - 1250.500 DT - échéance 2026-11-15")
        lu = CD.parser_traites("Fournisseur : X\n" + texte + "\nSaisie caisse par a@b")
        self.assertEqual(lu, [{"numero": "4521", "banque": "Amen Bank", "montant": 1250.5,
                               "echeance": "2026-11-15"}])

    def test_sans_banque(self):
        reg = dict(self.REG, banque="")
        lu = CD.parser_traites(CD.libelle_traite(reg))
        self.assertEqual(lu[0]["banque"], "")
        self.assertEqual(lu[0]["numero"], "4521")

    def test_deux_traites_dans_une_remarque(self):
        texte = CD.libelle_traite(self.REG) + "\n" + CD.libelle_traite(
            dict(self.REG, n_cheque="4522", montant=300, echeance="2026-12-15"))
        self.assertEqual([t["numero"] for t in CD.parser_traites(texte)], ["4521", "4522"])

    def test_ancienne_traite_et_virement_biat_sur_la_meme_depense(self):
        texte = CD.libelle_traite(dict(self.REG, banque="BIAT")) + "\nRéglé par virement\nPayé depuis : BIAT"
        self.assertEqual(CD.parser_traites(texte, banque_emission=True)[0]["banque"], "Zitouna")

    def test_les_remarques_de_paiement(self):
        remarques = CD._remarques_paiements([], [
            {"mode": "Virement", "montant": 10, "n_cheque": "FT1"},
            {"mode": "Virement", "montant": 10, "n_cheque": ""},
            self.REG])
        self.assertEqual(remarques[0], "Réglé par virement | Réf de paiement : FT1")
        self.assertEqual(remarques[1], "Réglé par virement")
        self.assertTrue(remarques[2].startswith("Traite N° 4521"))


class TestLectureParLeRapport(unittest.TestCase):
    def test_especes(self):
        self.assertEqual(RCJ._mode_depense("Espèces - A&S", "", 10), "Espèces")

    def test_traite_sur_le_decouvert_du_meme_montant(self):
        remarque = CD.libelle_traite({"mode": "Traite bancaire", "montant": 90, "n_cheque": "4521",
                                      "banque": "", "echeance": "2026-11-15"})
        self.assertEqual(RCJ._mode_depense(CD.COMPTE_DECOUVERT, remarque, 90), "Traite bancaire")

    def test_une_part_pas_payee_sur_le_decouvert_n_est_pas_un_reglement(self):
        self.assertEqual(RCJ._mode_depense(CD.COMPTE_DECOUVERT, "Reste à payer : 40", 40), "")

    def test_virement_cheque_carte(self):
        self.assertEqual(RCJ._mode_depense(CD.COMPTE_BANQUE, "Chq N° 1234567 - Bq BIAT", 5), "Chèque")
        self.assertEqual(RCJ._mode_depense(CD.COMPTE_BANQUE, "Réglé par virement", 5), "Virement")
        self.assertEqual(RCJ._mode_depense(CD.COMPTE_BANQUE, "Réglé par carte bancaire", 5),
                         "Carte de crédit")


class TestContratDuDialogue(unittest.TestCase):
    def test_les_dialogues_offrent_les_modes(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        self.assertGreaterEqual(js.count('Espèces\\nChèque\\nCarte de crédit\\nVirement\\nTraite bancaire'), 3)
        self.assertIn('fieldname: "echeance"', js)
        self.assertIn("rcj-pay-echeance", js)


class TestDispenseDePhoto(unittest.TestCase):
    def test_le_cheque_passe_sans_photo_avec_dispense(self):
        self.assertEqual(CD.motif_refus_reglement("Chèque", "1234567", "BIAT", None, dispense=True), "")
        self.assertIn("photo", CD.motif_refus_reglement("Chèque", "1234567", "BIAT", None))

    def test_la_dispense_ne_leve_ni_numero_ni_banque(self):
        self.assertIn("7 chiffres", CD.motif_refus_reglement("Chèque", "1", "BIAT", None, dispense=True))
        self.assertIn("banque", CD.motif_refus_reglement("Chèque", "1234567", "", None, dispense=True))

    def test_tous_les_dialogues_portent_le_code(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        # dettes, Aramex, dépense, payer une dépense, règlement fournisseur
        self.assertGreaterEqual(js.count("rcj_champ_code_sans_photo("), 5 + 1)
        self.assertGreaterEqual(js.count("rcj_afficher_avertissements("), 4 + 1)
        self.assertIn("function rcj_collecter_paiements(etat, montant, dispense)", js)


class TestAvertissementsPieces(unittest.TestCase):
    """`caisse_pieces.avertissements` ne regarde que chèque / traite AVEC photo, et ne lève jamais."""

    def test_sans_piece_papier_rien(self):
        from customization_app import caisse_pieces as CP
        self.assertEqual(CP.avertissements([{"mode": "Virement", "numero": "FT1", "montant": 5,
                                             "photo": "data:image/png;base64,x"},
                                            {"mode": "Chèque", "numero": "1234567", "montant": 5,
                                             "photo": None}]), [])

    def test_une_panne_de_lecture_devient_un_avertissement(self):
        from customization_app import caisse_pieces as CP
        from customization_app import caisse_encaissement_dettes as CED
        vrais = (CED._verifier_photo, CP._)
        CED._verifier_photo = lambda p: (_ for _ in ()).throw(RuntimeError("panne"))
        CP._ = lambda m: m
        try:
            avert = CP.avertissements([{"mode": "Chèque", "numero": "1234567", "montant": 5,
                                        "photo": "data:image/png;base64,x"}])
        finally:
            CED._verifier_photo, CP._ = vrais
        self.assertEqual(len(avert), 1)


class TestNormalisationBanque(unittest.TestCase):
    B = ["ABC", "Amen Bank", "ATB", "Attijari Bank", "Banque Zitouna", "BH", "BIAT", "BNA",
         "BT", "BTE", "BTK", "STB", "UBCI", "UIB"]

    def test_sigle_en_mot_entier(self):
        from customization_app.caisse_pieces import normaliser_banque as N
        self.assertEqual(N("BIAT - Agence Soukra", self.B), "BIAT")
        self.assertEqual(N("BT agence Ariana", self.B), "BT")
        self.assertEqual(N("BTE", self.B), "BTE")

    def test_alias_et_accents(self):
        from customization_app.caisse_pieces import normaliser_banque as N
        self.assertEqual(N("Banque ZITOUNA", self.B), "Banque Zitouna")
        self.assertEqual(N("Attijari bank Tunisie", self.B), "Attijari Bank")
        self.assertEqual(N("Banque Internationale Arabe de Tunisie", self.B), "BIAT")
        self.assertEqual(N("Société Tunisienne de Banque", self.B), "STB")

    def test_inconnu_ou_vide(self):
        from customization_app.caisse_pieces import normaliser_banque as N
        self.assertEqual(N("", self.B), "")
        self.assertEqual(N("Banque de Mars", self.B), "")


class TestLectureDePieceDansLesDialogues(unittest.TestCase):
    """Chaque point de capture d'une photo de chèque / traite ouvre l'aperçu et lit la
    pièce : dettes, règlement fournisseur, Aramex, dépense, lignes fractionnées, payer une
    dépense."""

    def test_six_points_de_capture(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        self.assertIn("function rcj_photo_piece_ajoutee", js)
        self.assertGreaterEqual(js.count("rcj_photo_piece_ajoutee("), 6 + 1)
        self.assertIn('method: "customization_app.caisse_pieces.lire_piece"', js)


class TestZerosDeTeteDuNumero(unittest.TestCase):
    """Un numéro « 0012345 » doit ressortir tel quel — chèque ou traite (retour utilisateur
    16/09/2026 : le pré-remplissage perdait les zéros de tête)."""

    def test_chaine_conservee(self):
        from customization_app.caisse_pieces import normaliser_numero as N
        self.assertEqual(N("0012345", "Chèque"), "0012345")
        self.assertEqual(N("000451", "Traite bancaire"), "000451")
        self.assertEqual(N("N° 0012345", "Chèque"), "0012345")

    def test_nombre_json_complete_pour_un_cheque(self):
        from customization_app.caisse_pieces import normaliser_numero as N
        self.assertEqual(N(12345, "Chèque"), "0012345")
        self.assertEqual(N(12345.0, "Chèque"), "0012345")
        self.assertEqual(N(4001012, "Chèque"), "4001012")

    def test_traite_sans_longueur_fixe(self):
        from customization_app.caisse_pieces import normaliser_numero as N
        self.assertEqual(N(451, "Traite bancaire"), "451")
        self.assertEqual(N(None, "Chèque"), "")


class TestBanqueEnArabe(unittest.TestCase):
    """Sur une traite, la domiciliation est souvent imprimée en arabe."""

    B = ["Al Baraka Bank", "Amen Bank", "Attijari Bank", "Banque Zitouna", "BIAT", "BNA", "STB"]

    def test_noms_arabes(self):
        from customization_app.caisse_pieces import normaliser_banque as N
        self.assertEqual(N("بنك الزيتونة", self.B), "Banque Zitouna")
        self.assertEqual(N("بنك البركة تونس", self.B), "Al Baraka Bank")
        self.assertEqual(N("البنك التجاري", self.B), "Attijari Bank")
        self.assertEqual(N("البنك الوطني الفلاحي", self.B), "BNA")

    def test_le_latin_garde_la_priorite_quand_les_deux_sont_la(self):
        from customization_app.caisse_pieces import normaliser_banque as N
        self.assertEqual(N("BIAT بنك", self.B), "BIAT")


class TestLectureQuelQueSoitLeMode(unittest.TestCase):
    """Une traite photographiée sur une ligne restée « Virement » doit être lue quand même.

    Constat en prod le 16/09/2026 : la lecture ne se déclenchait que si le mode était déjà
    Chèque ou Traite. Rien ne se passait, sans un mot, et la lecture passait pour cassée.
    """

    def test_le_garde_par_mode_a_disparu(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        # 1 800 caractères : le verrou de l'aperçu et le repli manuel (30/10/2026) précèdent
        # désormais la lecture du type de pièce dans la fonction.
        bloc = js[js.index("function rcj_photo_piece_ajoutee"):][:1800]
        self.assertNotIn('if (!["Chèque", "Traite bancaire"].includes(mode)) return;', bloc)
        self.assertIn("lu.type_lu", bloc)
        self.assertIn("mode_propose", bloc)

    def test_chaque_point_de_capture_suit_le_mode_lu(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        # 6 points de capture + la pose dans le helper = 7 mentions minimum.
        self.assertGreaterEqual(js.count("mode_propose"), 7)
        # Jamais écrasé quand l'employé a déjà saisi un numéro.
        self.assertIn('if (lu.mode_propose && !(p.n_piece || "").trim()) p.mode = lu.mode_propose;', js)

    def test_le_lecteur_rend_le_type_de_la_piece(self):
        import inspect

        from customization_app import caisse_pieces as CP
        src = inspect.getsource(CP.lire_piece)
        self.assertIn('"type_lu"', src)
        self.assertIn("traite", src)


class TestMontantsIsolesDuSensArabe(unittest.TestCase):
    """Le symbole « د.ت » est écrit de droite à gauche : collé à un chiffre, le navigateur
    absorbe ce chiffre et le déplace. « 1 colis pour 687.885 د.ت, 1 paiement(s) » s'affichait
    « 1 colis pour 1 687.885 د.ت paiement(s) » — un montant faux à la lecture, sur un dialogue
    qui demande de confirmer une écriture comptable (constat en prod le 16/09/2026)."""

    def test_le_helper_isole_le_montant(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        self.assertIn("function rcj_dt(valeur)", js)
        self.assertIn("\\u2068", js)
        self.assertIn("\\u2069", js)

    def test_plus_aucun_montant_brut_dans_la_page(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            lignes = f.read().splitlines()
        brutes = [i + 1 for i, l in enumerate(lignes)
                  if 'format_currency(' in l and 'function rcj_dt' not in l
                  and '\\u2068' not in l]
        self.assertEqual(brutes, [], "montants non isolés aux lignes %s" % brutes)

    def test_la_confirmation_de_l_encaissement_aramex_isole_ses_montants(self):
        """La phrase de confirmation est celle qui a montré le défaut : elle met un nombre
        (le nombre de paiements) juste après un montant."""
        with open(DIALOGUE, encoding="utf-8") as f:
            js = f.read()
        bloc = js[js.index("function rcj_encaissement_aramex"):]
        phrase = bloc[bloc.index("let suite = "):][:700]
        self.assertIn("rcj_dt(total_sel)", phrase)
        self.assertIn("rcj_dt(total_p)", phrase)
        self.assertNotIn("format_currency(", phrase)
        self.assertIn("frappe.confirm(suite", phrase)


class TestPaiementQuiRemplaceLEcriture(unittest.TestCase):
    """22/10/2026, ACC-PAY-2026-08004 : la facture d'achat validée remplace l'écriture de caisse
    par un paiement dont la référence était le libellé « Dépense caisse — … » — le n° du chèque
    4001054 n'était plus nulle part, et la photo du chèque partait avec l'écriture supprimée."""

    REMARQUE = ("cuve verticale 500L — CITERNES PLAST — Fact. n°2018\nType : Facture d'achat\n"
                "Facture n° 2018\nChq N° 4001054 - Bq Banque Zitouna\nSaisie caisse par sadok")

    def test_le_cheque_est_lu_dans_la_remarque(self):
        self.assertEqual(CD.pieces_bancaires(self.REMARQUE), [("Chèque", "4001054")])

    def test_les_pieces_bancaires_restent_dans_l_ordre_des_lignes(self):
        regs = [{"mode": "Chèque", "n_cheque": "1111111", "banque": "BIAT", "montant": 100},
                {"mode": "Carte de crédit", "n_cheque": "", "banque": "", "montant": 50},
                {"mode": "Virement", "n_cheque": "FT26220ABCDE", "banque": "", "montant": 30}]
        remarque = "\n".join(CD._remarques_paiements([], regs))
        self.assertEqual(CD.pieces_bancaires(remarque),
                         [("Chèque", "1111111"), ("Carte de crédit", None), ("Virement", "FT26220ABCDE")])

    def test_chaque_ligne_banque_prend_sa_piece(self):
        banque = [("Chèque", "1111111"), ("Chèque", "2222222")]
        self.assertEqual(CD.piece_de_ligne(CD.COMPTE_BANQUE, 100, banque, []), ("Chèque", "1111111"))
        self.assertEqual(CD.piece_de_ligne(CD.COMPTE_BANQUE, 50, banque, []), ("Chèque", "2222222"))
        self.assertEqual(banque, [])

    def test_l_especes_ne_consomme_aucune_piece(self):
        banque = [("Chèque", "1111111")]
        self.assertEqual(CD.piece_de_ligne(CD.COMPTE_ESPECES, 20, banque, []), (None, None))
        self.assertEqual(banque, [("Chèque", "1111111")])

    def test_la_traite_se_reconnait_a_son_montant(self):
        traites = CD.parser_traites(CD.libelle_traite(
            {"n_cheque": "123456", "banque": "BNA", "montant": 250.5, "echeance": "2026-12-31"}))
        self.assertEqual(CD.piece_de_ligne(CD.COMPTE_DECOUVERT, 100, [], list(traites)), (None, None))
        self.assertEqual(CD.piece_de_ligne(CD.COMPTE_DECOUVERT, 250.5, [], traites), (None, "123456"))

    def test_le_paiement_garde_sa_remarque_et_les_pieces_jointes(self):
        import inspect
        source = inspect.getsource(CD._avances_en_paiements)
        self.assertIn("pe.custom_remarks = 1", source)
        self.assertIn("pe.reference_no = piece[1] or reference or ref_name", source)
        # les pièces jointes sont sauvées AVANT que l'écriture soit supprimée
        self.assertLess(source.index("_sauver_pieces_jointes(je_nom"),
                        source.index('frappe.delete_doc("Journal Entry"'))


class TestConversionEcritureEnPaiements(unittest.TestCase):
    def test_la_ligne_de_retenue_ne_devient_pas_un_paiement(self):
        """31/10/2026 : ACC-PINV-2026-00121 recevait un « chèque » de 50 DT né de la ligne de retenue de l'écriture."""
        import inspect
        from customization_app import caisse_depenses as CD
        src = inspect.getsource(CD)
        i = src.index("credits = [(l.account, flt(l.credit_in_account_currency, 3))")
        self.assertIn("l.account != compte_retenue]", src[i:i + 220])
        self.assertIn("compte_retenue = _compte_retenue()", src[i - 200:i])

