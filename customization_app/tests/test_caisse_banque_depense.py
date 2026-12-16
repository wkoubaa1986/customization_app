"""La banque d'un règlement de dépense : Zitouna OU BIAT, jamais Zitouna par défaut (16/12/2026).

Cas d'origine : ACC-JV-2026-01202, virement de 1 667 payé par la BIAT, passé sur Zitouna — la
fenêtre de dépense mettait TOUJOURS Zitouna au crédit des modes bancaires. Décision du
propriétaire : « si c'est virement ou carte, demande autre question sur la banque » ; le chèque
prend la banque sur laquelle il est tiré ; traite et espèces ne changent pas.

Convention : `unittest.TestCase` pur, aucune base (jamais `bench run-tests`). `_()`, `flt()` et
`frappe.throw` ont besoin d'un site : ils sont neutralisés, seule la LOGIQUE se teste. Hors site,
la lecture des fiches Bank Account échoue et les deux constantes servent de repli — exactement le
repli de production.
"""
from __future__ import annotations

import inspect
import os
import unittest

import frappe

from customization_app import assistant_chatgpt as A
from customization_app import caisse_depenses as CD
from customization_app import rapport_caisse_journaliere as RCJ

DIALOGUE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "customize_erpnext", "page", "caisse_journaliere",
                        "caisse_journaliere.js")

ZITOUNA, BIAT = "STE430127B - Zitouna - A&S", "BIAT - A&S"


class Refus(Exception):
    """Ce que `frappe.throw` lève ici — hors site, il ne lève rien d'exploitable."""


class _SansSite(unittest.TestCase):
    def setUp(self):
        self._vrais = (CD._, CD.flt, A._, A.flt, frappe.throw)
        CD._ = A._ = lambda message: message
        CD.flt = A.flt = lambda valeur, precision=None: round(float(valeur or 0), 3)
        frappe.throw = lambda message, *a, **k: (_ for _ in ()).throw(Refus(message))
        # Les comptes se relisent à chaque test (repli sur les constantes hors site).
        if hasattr(frappe.local, "caisse_comptes_banque"):
            del frappe.local.caisse_comptes_banque

    def tearDown(self):
        CD._, CD.flt, A._, A.flt, frappe.throw = self._vrais
        if hasattr(frappe.local, "caisse_comptes_banque"):
            del frappe.local.caisse_comptes_banque


class TestReconnaitreLaBanque(unittest.TestCase):
    def test_les_noms_de_la_biat(self):
        for texte in ("BIAT", "biat", "Compte BIAT - BIAT", "BIAT - A&S", "BIAT - Agence Soukra",
                      "Banque Internationale Arabe de Tunisie", "البنك العربي الدولي لتونس"):
            self.assertEqual(CD.banque_societe(texte), "BIAT", texte)

    def test_les_noms_de_zitouna(self):
        for texte in ("Zitouna", "Banque Zitouna", "STE430127B - Zitouna - A&S", "Compte Zitouna - Zitouna",
                      "Zittouna", "بنك الزيتونة"):
            self.assertEqual(CD.banque_societe(texte), "Zitouna", texte)

    def test_ni_l_une_ni_l_autre(self):
        for texte in ("", None, "Amen Bank", "BT", "Attijari Bank", "BIATX", "Zitouna ou BIAT"):
            self.assertEqual(CD.banque_societe(texte), "", texte)


class TestComptesDesFichesBankAccount(unittest.TestCase):
    """Le compte se lit sur les fiches Bank Account de la société, repli sur les constantes."""

    FICHES = [{"name": "Compte BIAT - BIAT", "bank": "BIAT", "account_name": "Compte BIAT", "account": BIAT},
              {"name": "Compte Zitouna - Zitouna", "bank": "Zitouna", "account_name": "Compte Zitouna",
               "account": ZITOUNA}]

    def test_les_fiches_de_la_societe(self):
        self.assertEqual(CD.choisir_comptes_banque(self.FICHES), {"Zitouna": ZITOUNA, "BIAT": BIAT})

    def test_un_compte_renomme_est_suivi(self):
        fiches = [dict(self.FICHES[0], account="BIAT 2 - A&S"), self.FICHES[1]]
        self.assertEqual(CD.choisir_comptes_banque(fiches)["BIAT"], "BIAT 2 - A&S")

    def test_sans_fiche_les_constantes(self):
        self.assertEqual(CD.choisir_comptes_banque([]), {"Zitouna": CD.COMPTE_ZITOUNA, "BIAT": CD.COMPTE_BIAT})
        self.assertEqual(CD.choisir_comptes_banque([{"name": "Carte", "bank": "Amen Bank", "account": "X"}]),
                         {"Zitouna": ZITOUNA, "BIAT": BIAT})

    def test_deux_fiches_zitouna_le_compte_historique_l_emporte(self):
        fiches = [{"name": "Compte TAWFIR", "bank": "Zitouna", "account": "Compte TAWFIR - Banque Zitouna - A&S"},
                  self.FICHES[1]]
        self.assertEqual(CD.choisir_comptes_banque(fiches)["Zitouna"], ZITOUNA)


class TestCompteCredite(_SansSite):
    def test_virement_biat(self):
        self.assertEqual(CD.compte_credit("Virement", "BIAT"), BIAT)
        self.assertEqual(CD.compte_banque("BIAT"), BIAT)

    def test_carte_zitouna(self):
        self.assertEqual(CD.compte_credit("Carte de crédit", "Zitouna"), ZITOUNA)

    def test_virement_ou_carte_sans_banque_refuse(self):
        for mode in ("Virement", "Carte de crédit"):
            with self.assertRaises(Refus, msg=mode) as levee:
                CD.compte_credit(mode)
            self.assertIn("Zitouna ou BIAT", str(levee.exception))
            with self.assertRaises(Refus, msg=mode):
                CD.compte_credit(mode, "Amen Bank")

    def test_cheque_prend_sa_banque(self):
        self.assertEqual(CD.compte_credit("Chèque", "BIAT"), BIAT)
        self.assertEqual(CD.compte_credit("Chèque", "Banque Zitouna"), ZITOUNA)

    def test_cheque_tire_ailleurs_refuse(self):
        with self.assertRaises(Refus) as levee:
            CD.compte_credit("Chèque", "Amen Bank")
        self.assertIn("tiré sur Zitouna ou sur la BIAT", str(levee.exception))

    def test_traite_inchangee(self):
        """Découvert, puis Zitouna à l'échéance — quelle que soit la banque écrite sur la traite."""
        self.assertEqual(CD.compte_credit("Traite bancaire"), CD.COMPTE_DECOUVERT)
        self.assertEqual(CD.compte_credit("Traite bancaire", "BIAT"), CD.COMPTE_DECOUVERT)
        self.assertEqual(CD.compte_credit("Traite bancaire", "Amen Bank"), CD.COMPTE_DECOUVERT)
        src = inspect.getsource(CD._ordres_traites)
        self.assertIn("compte_banque=COMPTE_ZITOUNA", src)

    def test_especes_inchangees(self):
        self.assertEqual(CD.compte_credit("Espèces"), CD.COMPTE_ESPECES)
        self.assertEqual(CD.compte_credit("Espèces", "BIAT"), CD.COMPTE_ESPECES)


class TestRegleDeSaisie(unittest.TestCase):
    def test_virement_et_carte_exigent_la_banque(self):
        self.assertIn("Choisissez la banque", CD.motif_refus_reglement("Virement", "FT1", "", None))
        self.assertIn("Choisissez la banque", CD.motif_refus_reglement("Carte de crédit", "", None, None))
        self.assertIn("inconnue", CD.motif_refus_reglement("Virement", "", "Amen Bank", None))
        self.assertEqual(CD.motif_refus_reglement("Virement", "", "BIAT", None), "")
        self.assertEqual(CD.motif_refus_reglement("Carte de crédit", "", "Zitouna", None), "")

    def test_le_cheque_de_la_societe(self):
        self.assertIn("tiré sur Zitouna ou sur la BIAT",
                      CD.motif_refus_reglement("Chèque", "1234567", "Attijari Bank", "p"))
        self.assertEqual(CD.motif_refus_reglement("Chèque", "1234567", "Banque Zitouna", "p"), "")

    def test_traite_et_especes_sans_question(self):
        self.assertEqual(CD.motif_refus_reglement("Traite bancaire", "4521", "Amen Bank", None, "2026-12-30"), "")
        self.assertEqual(CD.motif_refus_reglement("Traite bancaire", "4521", "", None, "2026-12-30"), "")
        self.assertEqual(CD.motif_refus_reglement("Espèces", "", "", None), "")


class TestFractionneMixte(_SansSite):
    """Virement BIAT + chèque Zitouna : deux lignes créditées sur deux comptes, chacune sa pièce."""

    PAIEMENTS = [{"mode": "Virement", "montant": 1000, "n_cheque": "FT26350ABCDE", "banque": "BIAT"},
                 {"mode": "Chèque", "montant": 667, "n_cheque": "4001070", "banque": "Banque Zitouna",
                  "photo_cheque": "data:image/jpeg;base64,xx"}]

    def test_deux_lignes_sur_deux_comptes(self):
        regs = CD._paiements_normalises(1667, None, paiements=list(self.PAIEMENTS))
        self.assertEqual([(l["account"], l["credit_in_account_currency"]) for l in CD._lignes_credit(regs)],
                         [(BIAT, 1000.0), (ZITOUNA, 667.0)])

    def test_les_remarques_lues_par_la_banque_ne_changent_pas(self):
        regs = CD._paiements_normalises(1667, None, paiements=list(self.PAIEMENTS))
        remarques = CD._remarques_paiements([], regs)
        self.assertEqual(remarques, ["Réglé par virement | Réf de paiement : FT26350ABCDE", "Payé depuis : BIAT",
                                     "Chq N° 4001070 - Bq Banque Zitouna"])
        self.assertEqual(CD.pieces_bancaires("\n".join(remarques)),
                         [("Virement", "FT26350ABCDE"), ("Chèque", "4001070")])

    def test_la_carte_garde_sa_mention(self):
        regs = CD._paiements_normalises(50, "Carte de crédit", banque="zitouna")
        self.assertEqual(regs[0]["banque"], "Zitouna")
        self.assertEqual(CD._remarques_paiements([], regs), ["Réglé par carte bancaire", "Payé depuis : Zitouna"])

    def test_une_ligne_virement_sans_banque_refuse_tout(self):
        paiements = [dict(self.PAIEMENTS[0], banque=""), self.PAIEMENTS[1]]
        with self.assertRaises(Refus) as levee:
            CD._paiements_normalises(1667, None, paiements=paiements)
        self.assertIn("Zitouna ou BIAT", str(levee.exception))

    def test_mono_mode_virement_sans_banque_refuse(self):
        with self.assertRaises(Refus):
            CD._paiements_normalises(1667, "Virement", n_cheque="FT1")

    def test_especes_et_traite_ne_demandent_rien(self):
        regs = CD._paiements_normalises(300, None, paiements=[
            {"mode": "Espèces", "montant": 100},
            {"mode": "Traite bancaire", "montant": 200, "n_cheque": "4521", "banque": "Amen Bank",
             "echeance": "2026-12-30"}])
        self.assertEqual([l["account"] for l in CD._lignes_credit(regs)], [CD.COMPTE_ESPECES, CD.COMPTE_DECOUVERT])


class TestRelectures(_SansSite):
    """Toute relecture reconnaît une ligne BIAT comme une ligne bancaire."""

    def test_piece_de_ligne_biat(self):
        pieces = [("Virement", "FT1"), ("Chèque", "4001070")]
        self.assertEqual(CD.piece_de_ligne(BIAT, 1000, pieces, []), ("Virement", "FT1"))
        self.assertEqual(CD.piece_de_ligne(ZITOUNA, 667, pieces, []), ("Chèque", "4001070"))
        self.assertEqual(pieces, [])

    def test_est_compte_banque(self):
        self.assertTrue(CD.est_compte_banque(BIAT))
        self.assertTrue(CD.est_compte_banque(ZITOUNA))
        for compte in (CD.COMPTE_ESPECES, CD.COMPTE_DECOUVERT, "Chèques - A&S", "", None):
            self.assertFalse(CD.est_compte_banque(compte), compte)
        self.assertEqual(CD.banque_du_compte(BIAT), "BIAT")
        self.assertEqual(CD.banque_du_compte(CD.COMPTE_ESPECES), "")

    def test_lire_saisie_virement_biat(self):
        remarque = "\n".join(["Loyer décembre", "Type : Dépense avec facture", "Facture n° 12",
                              "Réglé par virement | Réf de paiement : FT26350ABCDE", "Payé depuis : BIAT",
                              "Saisie caisse par x"])
        lignes = [{"account": BIAT, "debit": 0, "credit": 1667},
                  {"account": "Loyer du Bureau - A&S", "debit": 1667, "credit": 0}]
        s = CD.lire_saisie(CD.PREFIXE_CAISSE + "Loyer décembre", remarque, lignes)
        self.assertEqual((s["mode"], s["n_cheque"], s["banque"], s["paye_banque"], s["montant_paye"]),
                         ("Virement", "FT26350ABCDE", "BIAT", 1667.0, 1667.0))

    def test_ancienne_saisie_sans_reponse_la_question_est_reposee(self):
        """Avant le 16/12/2026, Zitouna était posée d'office : la correction ne la reprend pas en silence."""
        lignes = [{"account": ZITOUNA, "debit": 0, "credit": 1667},
                  {"account": "Loyer du Bureau - A&S", "debit": 1667, "credit": 0}]
        s = CD.lire_saisie(CD.PREFIXE_CAISSE + "x", "Type : Dépense avec facture\nRéglé par virement", lignes)
        self.assertEqual((s["mode"], s["banque"], s["paye_banque"]), ("Virement", "", 1667.0))

    def test_lire_saisie_fractionne_mixte(self):
        remarque = "Type : Facture d'achat\nRéglé par virement\nPayé depuis : BIAT\nChq N° 4001070 - Bq Banque Zitouna"
        lignes = [{"account": BIAT, "debit": 0, "credit": 1000}, {"account": ZITOUNA, "debit": 0, "credit": 667},
                  {"account": CD.COMPTE_CREDITEURS, "debit": 1667, "credit": 0}]
        s = CD.lire_saisie(CD.PREFIXE_CAISSE + "x", remarque, lignes)
        self.assertEqual([(r["mode"], r.get("banque", ""), r["montant"]) for r in s["reglements"]],
                         [("Virement", "BIAT", 1000.0), ("Chèque", "", 667.0)])
        self.assertEqual((s["paye_banque"], s["fractionne"]), (1667.0, 1))

    def test_le_rapport_lit_le_mode_d_une_ligne_biat(self):
        self.assertEqual(RCJ._mode_depense(BIAT, "Réglé par virement\nPayé depuis : BIAT", 5), "Virement")
        self.assertEqual(RCJ._mode_depense(BIAT, "Réglé par carte bancaire\nPayé depuis : BIAT", 5),
                         "Carte de crédit")
        self.assertEqual(RCJ._mode_depense(BIAT, "Chq N° 1234567 - Bq BIAT", 5), "Chèque")

    def test_le_paiement_qui_remplace_l_ecriture_garde_son_compte(self):
        """`_avances_en_paiements` reprend le compte de la ligne : un virement BIAT reste sur la BIAT."""
        src = inspect.getsource(CD._avances_en_paiements)
        self.assertIn("pe.paid_from = compte_paiement", src)
        self.assertIn("piece_de_ligne(compte, montant, banque, traites)", src)


class TestReglementDesFacturesDAchat(_SansSite):
    """« 💸 Factures à payer » : chaque virement porte sa banque, chaque chèque est tiré sur l'une des deux."""

    def test_virement_sans_banque_refuse(self):
        with self.assertRaises(Refus) as levee:
            CD._valider_reglements([{"mode": "Virement", "montant": 500, "n_piece": "VIR-1"}])
        self.assertIn("Zitouna ou BIAT", str(levee.exception))

    def test_virement_biat(self):
        lignes = CD._valider_reglements([{"mode": "Virement", "montant": 500, "n_piece": "VIR-1", "banque": "biat"}])
        self.assertEqual(lignes[0]["banque"], "BIAT")
        self.assertEqual(CD.compte_credit(lignes[0]["mode"], lignes[0]["banque"]), BIAT)

    def test_cheque_tire_ailleurs_refuse(self):
        with self.assertRaises(Refus):
            CD._valider_reglements([{"mode": "Chèque", "montant": 500, "n_piece": "1234567",
                                     "banque": "Attijari Bank", "photo": "data:image/jpeg;base64,xx"}])

    def test_le_paiement_sort_du_compte_de_sa_banque(self):
        src = inspect.getsource(CD.payer_factures)
        self.assertIn('pe.paid_from = compte_credit(p["mode"], p.get("banque"))', src)
        self.assertNotIn("else COMPTE_BANQUE", src)


class TestReglementDUneDepenseAPayer(unittest.TestCase):
    def test_solder_depense_passe_par_les_memes_regles(self):
        src = inspect.getsource(CD.solder_depense)
        self.assertIn("_paiements_normalises(", src)
        self.assertIn("_lignes_credit(regs)", src)


class TestAssistant(_SansSite):
    COMPTES = {"Frais de Marketing - A&S"}
    T = "2026-12-16"

    def test_sans_banque_erreur_explicite(self):
        for mode in ("Virement", "Carte de crédit", "Chèque"):
            e = A.verifier_depense("2026-12-15", "Pub", 119, "Frais de Marketing - A&S", mode, 19, self.COMPTES, self.T)
            self.assertEqual(len(e), 1, mode)
            self.assertIn("Zitouna ou BIAT", e[0])
            self.assertIn("Demandez-la", e[0])

    def test_avec_banque_accepte(self):
        self.assertEqual(A.verifier_depense("2026-12-15", "Pub", 119, "Frais de Marketing - A&S", "Virement", 19,
                                            self.COMPTES, self.T, "BIAT"), [])
        self.assertEqual(A.verifier_depense("2026-12-15", "Pub", 119, "Frais de Marketing - A&S", "Espèces", 19,
                                            self.COMPTES, self.T), [])

    def test_lignes_sur_la_banque_dite(self):
        l = A.lignes_depense(119, 19, 19, "Frais de Marketing - A&S", "Virement", "BIAT")
        self.assertEqual((l[-1]["account"], l[-1]["credit_in_account_currency"]), (BIAT, 119.0))
        with self.assertRaises(Refus):
            A.lignes_depense(119, 19, 19, "Frais de Marketing - A&S", "Carte de crédit")

    def test_l_outil_decrit_la_banque(self):
        dep = next(o for o in A.outils_mcp() if o["name"] == "saisir_depense")
        self.assertIn("banque", dep["inputSchema"]["properties"])
        self.assertIn("Zitouna ou BIAT", dep["inputSchema"]["properties"]["banque"]["description"])
        self.assertIn("banque", A.INSTRUCTIONS_GPT)
        self.assertIn("ne la devine jamais", A.INSTRUCTIONS_GPT)
        self.assertIn("banque=p.get(\"banque\")", inspect.getsource(A.corriger_ecriture))

    def test_relecture_de_la_banque_repondue(self):
        base = {"name": "ACC-JV-1", "docstatus": 1, "posting_date": "2026-12-15", "cheque_no": "Dépense caisse — Pub",
                "_banques": [BIAT, ZITOUNA], "_caisses": ["Espèces - A&S"]}
        lignes = lambda compte: [{"account": "Frais de Marketing - A&S", "debit": 119, "credit": 0},
                                 {"account": compte, "debit": 0, "credit": 119}]
        r = A.lire_ecriture(dict(base, user_remark="Pub\nSaisie via ChatGPT par x (Virement)\nPayé depuis : BIAT",
                                 accounts=lignes(BIAT)))
        self.assertEqual((r["type"], r["mode"], r["banque"]), ("depense", "Virement", "BIAT"))
        # Saisie d'avant le 16/12/2026 : Zitouna supposée — la correction redemandera la banque.
        r = A.lire_ecriture(dict(base, user_remark="Pub\nSaisie via ChatGPT par x (Virement)", accounts=lignes(ZITOUNA)))
        self.assertIsNone(r["banque"])


class TestContratDuDialogue(unittest.TestCase):
    def setUp(self):
        with open(DIALOGUE, encoding="utf-8") as f:
            self.js = f.read()

    def _bloc(self, debut, fin):
        return self.js[self.js.index(debut):self.js.index(fin)]

    def test_la_depense_pose_la_question(self):
        bloc = self._bloc("function rcj_depense(", "RapportCaisseJournaliere.prototype._render_depenses")
        self.assertIn('fieldname: "zone_banque_paiement"', bloc)
        self.assertIn("banque: RCJ_MODES_BANQUE_A_CHOISIR.includes(v.mode) ? (etat.banque_paiement || null) : v.banque",
                      bloc)
        self.assertIn("banque_paiement: null", bloc)        # rien de choisi d'avance

    def test_payer_une_depense_pose_la_question(self):
        bloc = self._bloc("function rcj_payer_depense(", "function rcj_apercu_url(")
        self.assertIn('fieldname: "zone_banque_paiement"', bloc)
        self.assertIn("RCJ_MODES_BANQUE_A_CHOISIR.includes(v.mode) ? (etat.banque_paiement || null) : v.banque", bloc)
        self.assertIn("rcj_guider_bouton(", bloc)

    def test_le_reglement_fournisseur_et_le_fractionne(self):
        bloc = self._bloc("function rcj_reglement_fournisseur(", "function rcj_factures_sans_justif(")
        self.assertIn("rcj_html_choix_banque(p.banque_paiement, true)", bloc)
        self.assertIn("banque: rcj_banque_de_ligne(p)", bloc)
        bloc = self._bloc("function rcj_zone_paiements(", "function rcj_depenses_a_payer(")
        self.assertIn("rcj_html_choix_banque(p.banque_paiement)", bloc)
        self.assertIn("banque: rcj_banque_de_ligne(p) || null", bloc)

    def test_les_encaissements_ne_changent_pas(self):
        for debut, fin in (("function rcj_encaissement_dettes(", "function rcj_bordereaux("),
                           ("function rcj_encaissement_aramex(", "function rcj_apercu_fichier(")):
            self.assertNotIn("banque_paiement", self._bloc(debut, fin))


if __name__ == "__main__":
    unittest.main()
