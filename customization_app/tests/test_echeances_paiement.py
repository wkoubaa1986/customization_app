"""Trois tiers déclaratifs : conservation, preuves, calendrier et compatibilité."""
from copy import deepcopy
from decimal import Decimal
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe

from customization_app import echeances_paiement as E, politique_paiement as P
from customization_app.dette_livree_moteur import ventiler_commande
from customization_app.profils_paiement import appliquer_profil


def regle(profil='tiers_livraison'):
    return appliquer_profil({'jours_dette': 30, 'jours_echeance': 100, 'profil_paiement': profil})


def donnees():
    return {'commande': 'SO', 'client': 'C', 'total': 900, 'montant_non_livre': 0, 'complet': True,
            'livraisons': [{'bl': 'BL', 'jour': '2026-10-01', 'montant': 900}],
            'dettes': [{'piece': 'D', 'montant': 600}], 'couvertures': [{'piece': 'P', 'montant': 300}]}


class TestProjectionPure(TestCase):
    def test_trois_tiers_conservent_tous_les_millimes(self):
        for total in (0, .001, .002, .004, 100.001, 900):
            with self.subTest(total=total):
                resultat = E.projeter_tiers(regle(), '2026-10-01', total, total, fiable=True, aujourdhui='2026-10-02')
                for field in ('montant_initial', 'montant_restant'):
                    self.assertEqual(sum(Decimal(str(l[field])) for l in resultat['echeances']), Decimal(str(total)))
                self.assertTrue(all(l['montant_restant'] >= 0 for l in resultat['echeances']))

    def test_solde_zero_est_couvert_et_non_sous_seuil(self):
        resultat = E.projeter_tiers(regle(), '2026-10-01', 900, 0, fiable=True, aujourdhui='2026-12-08')
        self.assertEqual(resultat['etat'], 'couverte')
        self.assertTrue(all(l['etat'] == 'couverte' for l in resultat['echeances']))

    def test_900_dont_300_couverts_ne_devient_pas_trois_dettes_de_200(self):
        resultat = E.projeter_tiers(regle(), '2026-10-01', 900, 600, fiable=True, aujourdhui='2026-11-15')
        self.assertEqual([l['montant_restant'] for l in resultat['echeances']], [0, 300, 300])
        self.assertEqual([l['etat'] for l in resultat['echeances']], ['couverte', 'delai', 'delai'])
        self.assertEqual(resultat['montant_hors'], 0)
        plus_tard = E.projeter_tiers(regle(), '2026-10-01', 900, 600, fiable=True, aujourdhui='2026-12-01')
        self.assertEqual((plus_tard['etat'], plus_tard['montant_hors']), ('hors', 300))

    def test_fin_de_mois_bissextile_plus_jours_et_non_plus_mois(self):
        resultat = E.projeter_tiers(regle('tiers_fin_mois'), '2024-02-05', 900, 900,
                                   fiable=True, aujourdhui='2024-03-30')
        self.assertEqual(resultat['date_base_echeances'], '2024-02-29')
        self.assertEqual([l['limite'] for l in resultat['echeances']], ['2024-03-30', '2024-04-29', '2024-05-29'])
        self.assertEqual(resultat['montant_hors'], 0)
        lendemain = E.projeter_tiers(regle('tiers_fin_mois'), '2024-02-05', 900, 900,
                                     fiable=True, aujourdhui='2024-03-31')
        self.assertEqual((lendemain['montant_hors'], lendemain['retard']), (300, 1))

    def test_sans_preuve_le_solde_des_tranches_reste_inconnu(self):
        for initial in (None, 900):
            resultat = E.projeter_tiers(regle(), '2026-01-01', initial, 600, aujourdhui='2026-12-08')
            self.assertEqual(resultat['etat'], 'a_rapprocher')
            self.assertEqual(resultat['montant_hors'], 0)
            self.assertFalse(resultat['echeances_fiables'])
            self.assertTrue(all(l['montant_restant'] is None for l in resultat['echeances']))
        impossible = E.projeter_tiers(regle(), '2026-01-01', 900, 1000, fiable=True, aujourdhui='2026-12-08')
        self.assertFalse(impossible['echeances_fiables'])

    def test_date_absente_ou_future_n_invente_pas_de_depart(self):
        for livraison in (None, '2027-01-01'):
            resultat = E.projeter_tiers(regle(), livraison, 900, 900, fiable=True, aujourdhui='2026-12-08')
            self.assertEqual(resultat['etat'], 'a_rapprocher')
            self.assertTrue(all(l['montant_restant'] is None for l in resultat['echeances']))
        self.assertIsNone(E.projeter_tiers(regle(), None, 900, 900)['date_base_echeances'])

    def test_contexte_rapproche_et_purete(self):
        source = donnees()
        original = deepcopy(source)
        ventilation = ventiler_commande(source, '2026-12-08')
        contexte = E.contexte_par_bl(source, ventilation)
        self.assertTrue(contexte['BL']['fiable'])
        self.assertEqual(contexte['BL']['montant_initial'], 900)
        self.assertEqual(source, original)
        source['couvertures'] = []
        self.assertFalse(E.contexte_par_bl(source, ventilation)['BL']['fiable'])

    def test_un_retour_ne_choisit_pas_l_echeance_qu_il_annule(self):
        source = dict(donnees(), bls_avec_retour=['BL'])
        ventilation = ventiler_commande(source, '2026-12-08')
        self.assertFalse(E.contexte_par_bl(source, ventilation)['BL']['fiable'])
        self.assertEqual(ventilation['livree'], 600)

    def test_couverture_cheque_ne_prouve_pas_la_banque(self):
        source = donnees()
        source['couvertures'][0]['nature'] = 'Chèque en portefeuille'
        ventilation = ventiler_commande(source, '2026-12-08')
        contexte = E.contexte_par_bl(source, ventilation)['BL']
        resultat = E.projeter_tiers(regle(), '2026-10-01', contexte['montant_initial'], 600,
                                   fiable=contexte['fiable'], aujourdhui='2026-12-08')
        self.assertEqual(resultat['echeances'][0]['etat'], 'couverte')
        self.assertIsNone(resultat['limite_banque'])
        self.assertNotIn('payee', str(resultat))


class TestIntegrationPolitique(TestCase):
    def test_dette_et_plafond_restent_uniques_seule_la_part_echue_change(self):
        source = donnees()
        rules = {'groupes': {'Compte Pro': regle()}, 'accords': {}}
        with patch('customization_app.dette_livree_lecture.lire_commandes', return_value={'SO': source}), \
                patch.object(P, '_clients', return_value={'C': {'groupe': 'Compte Pro'}}), \
                patch.object(frappe.db, 'set_value') as ecrit, patch.object(frappe.db, 'commit') as commit:
            resultat = P.dettes_livrees(aujourdhui='2026-12-08', r=rules)['SO']
        v = resultat['ventilation']
        self.assertEqual((v['total'], v['livree'], v['non_livree'], v['a_rapprocher']), (600, 600, 0, 0))
        self.assertEqual(len(v['livraisons']), 1)
        self.assertEqual(resultat['situation']['montant_hors'], 300)
        self.assertEqual(sum(e['montant_restant'] for e in v['livraisons'][0]['situation']['echeances']), 600)
        ecrit.assert_not_called()
        commit.assert_not_called()

    def test_expiration_accord_selon_bl_reel_avant_fin_de_mois(self):
        rules = {'groupes': {'Compte Pro': {'jours_dette': 30, 'jours_echeance': 100}},
                 'accords': {'C': dict(regle('tiers_fin_mois'), valable_jusqu_au='2024-02-20')}}
        avant = P.regle_du_client(rules, 'C', 'Compte Pro', '2024-02-15')
        apres = P.regle_du_client(rules, 'C', 'Compte Pro', '2024-02-21')
        self.assertTrue(avant['accord'])
        self.assertEqual(avant['type_profil'], 'tiers')
        self.assertNotIn('type_profil', apres)
        projection = E.projeter_tiers(avant, '2024-02-15', 900, 900, fiable=True, aujourdhui='2024-03-01')
        self.assertEqual(projection['date_base_echeances'], '2024-02-29')

    def test_juger_une_vente_soldee_ne_retombe_pas_sur_l_ancienne_regle(self):
        resultat = P.juger(regle(), '2026-01-01', reglements=[('2026-02-20', 900)], aujourdhui='2026-12-08')
        self.assertEqual(resultat['etat'], 'a_rapprocher')
        self.assertEqual(resultat['retard'], 0)
        self.assertTrue(all(e['montant_restant'] is None for e in resultat['echeances']))

    def test_rapport_vente_soldee_affiche_a_verifier_sans_faux_retard(self):
        rules = {'groupes': {'Compte Pro': {'jours_dette': 30, 'jours_echeance': 100,
                                          'profil_paiement': 'tiers_livraison'}}, 'accords': {}}
        ventes = [{'commande': 'SO', 'client': 'C', 'livree_le': '2026-01-01'}]
        with patch.object(P, '_clients', return_value={'C': {'groupe': 'Compte Pro', 'mensuel': False}}), \
                patch.object(P, '_factures', return_value={}), \
                patch.object(P, '_echeancier', return_value=({'SO': [('2026-02-20', 900)]}, {})), \
                patch.object(P, '_pieces', return_value=({}, {})), \
                patch('customization_app.rapport_prime._dettes_ouvertes', return_value={}):
            resultat = P.situations(ventes, aujourdhui='2026-12-08', r=rules)['SO']
        self.assertEqual((resultat['etat'], resultat['retard']), ('a_rapprocher', 0))
        self.assertEqual(resultat['type_profil'], 'tiers')
        self.assertTrue(all(l['montant_restant'] is None for l in resultat['echeances']))

    def test_petites_tranches_ne_contournent_pas_le_seuil(self):
        data = {'commande': 'SO', 'client': 'C', 'total': 6, 'livree': 6, 'non_livree': 0, 'a_rapprocher': 0,
                'bases_echeances': {'BL': {'montant_initial': 6, 'fiable': True, 'jour': '2026-01-01'}},
                'livraisons': [{'bl': 'BL', 'jour': '2026-01-01', 'montant': 6}]}
        result = P._situation_ventilee(data, {'groupe': 'Compte Pro'}, {'groupes': {'Compte Pro': regle()}}, '2026-12-08')
        self.assertEqual(result['montant_hors'], 6)

    def test_ancien_profil_numerique_identique_y_compris_zero(self):
        for jours in (0, 15, 30):
            ancienne = {'jours_dette': jours, 'jours_echeance': 100}
            resolue = P.regle_du_client({'groupes': {'Pro': ancienne}}, 'C', 'Pro', '2026-01-01')
            self.assertEqual(resolue, ancienne)
            self.assertEqual(P.juger(ancienne, '2026-01-01', dette={'montant': 500}, aujourdhui='2026-02-08'),
                             P.juger(resolue, '2026-01-01', dette={'montant': 500}, aujourdhui='2026-02-08'))

    def test_ancien_formulaire_accord_efface_explicitement_le_profil(self):
        ligne = frappe._dict(customer='C', profil_paiement='tiers_livraison')
        cfg = Mock()
        cfg.get.return_value = [ligne]
        with patch.object(P, '_verifier_droit_accord'), patch.object(frappe.db, 'exists', return_value=True), \
                patch.object(frappe, 'get_doc', return_value=cfg), patch.object(P, 'regles', return_value={'accords': {}}):
            P.accorder('C', 15, 60, remarque='Délais particuliers')
        self.assertEqual(ligne.profil_paiement, '')
        self.assertEqual((ligne.jours_dette, ligne.jours_echeance), (15, 60))
        cfg.save.assert_called_once()
