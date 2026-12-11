from datetime import date
from unittest import TestCase
from unittest.mock import patch

import frappe
from customization_app import accord_commande as A, badge_compte_pro as B, profils_paiement as P
from customization_app import credit_facture as F
from customization_app.tests.test_credit_facture import facture


class TestAccordsCommande(TestCase):
    def test_derogation_historique_particulier_avec_et_sans_copie_figee(self):
        choix = P.PROFILS["livraison_30"]["nom"]
        rows = [frappe._dict({"name":"SANS-COPIE", A.CHAMP:choix}),
                frappe._dict({"name":"HISTORIQUE", A.CHAMP:P.ANCIENS_PROFILS["30_100"]["nom"]}),
                frappe._dict({"name":"AVEC-COPIE", A.CHAMP:choix, A.FIGE:'{"profil_paiement":"2_7","accord_commande":true}'})]
        with patch.object(frappe, "get_meta"), patch.object(frappe, "get_all", side_effect=[rows, []]):
            accords = A.accords_valides([r.name for r in rows])
        for commande, identifiant in (("SANS-COPIE","livraison_30"), ("HISTORIQUE","30_100"), ("AVEC-COPIE","2_7")):
            regle = B.PP.regle_vente({}, "Particulier", "Individuel", "2026-12-10", accords[commande])
            self.assertEqual((regle["profil_paiement"], regle["accord_commande"]), (identifiant, True))

    def test_cheque_livraison_reception_j2_et_banque_j7_depuis_le_meme_bl(self):
        doc = frappe._dict({A.CHAMP: P.PROFILS["2_7"]["nom"]})
        regle = A.regle_choisie(doc, P.regle_comptant())
        self.assertEqual(P.presentation_condition(regle)["condition_paiement"], "Chèque ou traite à la livraison")
        self.assertEqual((regle["jours_dette"], regle["jours_echeance"], regle["depart_delai"]), (2, 7, "livraison"))
        echeance = B.echeances_bl({"bl": "BL", "jour": "2026-12-10", "montant": 100}, regle)[0]
        self.assertEqual((str(echeance["limite"]), str(echeance["banque"])), ("2026-12-12", "2026-12-17"))
        pp = B.PP
        dans = pp.juger(regle, "2026-12-10", dette={"montant": 100}, aujourdhui="2026-12-12")
        hors = pp.juger(regle, "2026-12-10", dette={"montant": 100}, aujourdhui="2026-12-13")
        self.assertEqual((dans["etat"], hors["etat"], hors["retard"]), (pp.DELAI, pp.HORS, 1))
        for remise, banque, etat, motif in (
                ("2026-12-12", "2026-12-17", pp.OK, None),
                ("2026-12-13", "2026-12-17", pp.RETARD, "remise_tardive"),
                ("2026-12-12", "2026-12-18", pp.RETARD, "banque_tard")):
            with self.subTest(remise=remise, banque=banque):
                situation = pp.juger(regle, "2026-12-10", entrees_banque=[(banque, 100, remise)],
                                      aujourdhui="2026-12-19")
                self.assertEqual((situation["etat"], situation["motif"]), (etat, motif))

    def test_modele_transporteur_par_vente_et_dette_distincte(self):
        doc = frappe._dict(payment_terms_template="Modèle de livraison dédié")
        groupe = P.appliquer_profil({"profil_paiement": "30_100"})
        with patch.object(frappe, "get_cached_value", return_value=1):
            regle = A.regle_choisie(doc, groupe)
        self.assertTrue(regle["aramex"])
        self.assertNotIn("aramex", groupe)
        self.assertIsNone(B.PP.juger(regle, "2026-01-01", reglements=[("2026-05-01", 100)]))
        rejet = B.PP.juger(regle, "2026-01-01", dette={"montant": 100, "natures": ["Chèque sans provision"]})
        self.assertEqual(rejet["motif"], "impaye")
        with patch.object(frappe, "get_cached_value", return_value=0):
            self.assertEqual(A.regle_choisie(doc, groupe), groupe)

    def test_client_sans_groupe_accord_individuel_choix_commande_et_expiration(self):
        config = {"accords": {"CLIENT": {"profil_paiement": "facture_30", "valable_jusqu_au": "2026-12-10"}},
                  "defaut": {"profil_paiement": "15_60"}}
        self.assertEqual(B.PP.regle_vente(config, "CLIENT", None, "2026-12-10", None)["profil"], "facture_30")
        comptant = B.PP.regle_vente(config, "CLIENT", None, "2026-12-11", None)
        self.assertEqual(comptant["profil"], "comptant")
        commande = frappe._dict({A.CHAMP: P.PROFILS["livraison_7"]["nom"], "customer":"CLIENT"})
        accord = A.regle_choisie(commande, comptant)
        self.assertTrue(accord["accord_commande"])
        self.assertEqual(B.PP.regle_vente(config, "CLIENT", None, "2026-12-11", accord)["profil"], "livraison_7")

    def test_facture_retrouve_accord_par_ligne_de_commande_et_de_livraison(self):
        from types import SimpleNamespace
        doc = SimpleNamespace(customer="CLIENT", items=[{"so_detail":"S1"}, {"dn_detail":"D2"}])
        lignes = [frappe._dict(so_detail="S2")]
        accords = {"SO-1":{"profil_paiement":"facture_30"}, "SO-2":{"profil_paiement":"facture_30"}}
        with patch.object(frappe, "get_all", side_effect=[lignes, ["SO-1", "SO-2"]]) as get, \
                patch.object(A, "accords_valides", return_value=accords) as lire:
            self.assertEqual(A.accords_pour_facture(doc), list(accords.values()))
        self.assertEqual(set(get.call_args_list[1].kwargs["filters"]["name"][1]), {"S1","S2"})
        lire.assert_called_once_with(set(accords), customer="CLIENT")

    def test_remise_du_transporteur_et_date_du_reliquat(self):
        aramex = A.condition_aramex()
        vente = dict(commande="SO", client="Client", livree=10, livraisons=[
            dict(bl="BL", jour="2026-09-01", montant=10, piece="PE", jour_dette="2026-09-20")])
        situation = B.PP._situation_ventilee(vente, {}, {}, "2026-09-21", aramex)
        self.assertEqual((situation["montant_hors"], situation["retard"]), (10, 1))

    def test_anciens_modeles_et_bordereau_cod_cree_apres_validation(self):
        rows = [frappe._dict({"name":"historique", "payment_terms_template":A.TERMES_ARAMEX,
                              A.FIGE:"{}", A.CHAMP:P.PROFILS["livraison_7"]["nom"]}),
                frappe._dict(name="autre", payment_terms_template="Cash"),
                frappe._dict({"name": "bascule", A.FIGE: '{"profil_paiement":"comptant"}'})]
        with patch.object(frappe, "get_meta"), patch.object(frappe, "get_all", side_effect=[rows, ["bascule"]]) as get:
            accords = A.accords_valides([r.name for r in rows])
        self.assertEqual(set(accords), {"historique", "bascule"})
        self.assertTrue(all(regle["aramex"] for regle in accords.values()))
        self.assertEqual(get.call_args.kwargs["filters"]["cod"], [">", 0])

    def test_derogation_et_aramex(self):
        defaut = P.regle_comptant()
        commande = frappe._dict({A.CHAMP:P.PROFILS["facture_30"]["nom"]})
        self.assertEqual(A.regle_choisie(commande, defaut)["profil"], "facture_30")
        self.assertEqual(defaut["profil"], "comptant")
        commande.payment_terms_template = "Livraison Aramex"
        self.assertTrue(A.regle_choisie(commande, defaut)["aramex"])

    def test_accord_commande_sur_facture_prioritaire(self):
        doc = facture()
        with patch.object(frappe, "get_cached_doc"), patch.object(frappe, "get_cached_value"), \
             patch.object(F, "_regle_actuelle", return_value=P.regle_comptant()), \
             patch.object(A, "accords_pour_facture", return_value=[{"profil_paiement":"facture_60"}]):
            F.appliquer_echeance(doc)
        self.assertEqual(str(doc.due_date), "2027-01-29")

    def test_prestation_sans_accord_exigible_le_jour_meme(self):
        doc = facture()
        with patch.object(frappe, "get_cached_doc"), patch.object(frappe, "get_cached_value"), \
             patch.object(F, "_regle_actuelle", return_value=P.regle_comptant()):
            F.appliquer_echeance(doc)
        self.assertEqual(doc.due_date, doc.posting_date)


class TestBadgeComptePro(TestCase):
    def test_cheque_livraison_recu_j2_encore_en_portefeuille_a_j7(self):
        paiement = dict(piece="CH", jour="2026-01-03", montant=3000, cibles=["BL1"])
        cheque = frappe._dict(mode_of_payment="Chèque", en_banque=False, paid_to="Chèques - A&S",
                              custom_reception_reglement_le="2026-01-03", reference_date="2026-01-08")
        self.assertEqual(self.analyser(date(2026, 1, 8), [paiement], "2_7", cheque)["badge"], "Dette en cours")
        self.assertEqual(self.analyser(date(2026, 1, 13), [paiement], "2_7", cheque)["badge"], "Dette en cours")
        statut = self.analyser(date(2026, 1, 14), [paiement], "2_7", cheque)
        self.assertEqual(statut["badge"], "En retard")
        self.assertIn("6 jours.", statut["detail"])

    def analyser(self, jour, couvertures, regle="tiers_livraison", piece=None):
        verse = sum(c["montant"] for c in couvertures)
        vente = dict(total=3000, fifo_fiable=True, livraisons=[dict(bl="BL1", jour="2026-01-01", montant=3000)],
                     couvertures=couvertures, dettes=[dict(montant=3000-verse)])
        profil = P.appliquer_profil({"profil_paiement":regle, "jours_dette":30, "jours_echeance":100})
        pieces = {c["piece"]:piece or frappe._dict(mode_of_payment="Espèces") for c in couvertures}
        echeances, doute = B.evaluer_vente(vente, lambda _: profil, pieces, jour)
        return B.classer(echeances, False, doute, 3000-verse, jour)

    def test_trois_tiers_et_solde_paye_en_retard(self):
        premier = dict(piece="PE1",jour="2026-01-30",montant=1000,cibles=["BL1"])
        self.assertEqual(self.analyser(date(2026,3,2),[premier])["badge"], "Dette en cours")
        statut = self.analyser(date(2026,3,12),[premier])
        self.assertEqual(statut["badge"],"En retard")
        self.assertIn("1000.000 DT",statut["detail"])
        self.assertIn("10 jours",statut["detail"])
        solde = dict(piece="PE2",jour="2026-04-15",montant=2000,cibles=["BL1"])
        self.assertEqual(self.analyser(date(2026,4,16),[premier,solde])["badge"], "Mauvais payeur")
        self.assertEqual(self.analyser(date(2027,4,16),[premier,solde])["badge"], "")

    def test_papier_une_seule_echeance_et_rejet(self):
        ch = frappe._dict(mode_of_payment="Chèque", en_banque=True, custom_reception_reglement_le="2026-02-20",
                          clearance_date="2026-05-01")
        paiement = dict(piece="CH",jour="2026-02-20",montant=3000,cibles=[])
        self.assertEqual(self.analyser(date(2026,5,5),[paiement],"30_100",ch)["badge"],"À surveiller")
        self.assertEqual(B.classer([], 20, False, 20, date(2026,5,5), rejet_regle=True)["badge"], "Attention impayé")
        self.assertEqual(B.classer([], 0, False, 100, date(2026,5,5), rejet_regle=True)["badge"], "À surveiller")
