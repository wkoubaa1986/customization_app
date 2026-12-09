"""Régressions de fiabilité des primes, sans écriture métier."""
import unittest
from copy import deepcopy
from contextlib import ExitStack
from unittest.mock import patch

import frappe
from customization_app import rapport_prime as RP


class TestPrimeFiabilite(unittest.TestCase):
    def test_aucun_reglement_ne_prouve_pas_un_paiement(self):
        q = RP.prime_au_paiement('2026-01-12', 1190, [], None, 2026, aujourdhui='2026-12-08')
        self.assertEqual((q['parts'], q['attente'], q['a_verifier']), ([], 1, 1190))

    def test_prorata_certain_dette_et_inconnu_separes(self):
        q = RP.prime_au_paiement('2026-01-12', 1000, [('2026-01-12', 200)],
                                 {'montant': 300}, 2026, aujourdhui='2026-12-08')
        self.assertEqual((q['parts'][0]['part'], q['attente'], q['du'], q['a_verifier']), (.2, .8, 300, 500))
        ligne = dict(commande='SO1', trimestre='Q1', date_livraison='2026-01-12', ht_e=1000, prime=20,
                     a_verifier=[{'code': 'solde_sans_preuve'}])
        RP._au_fil_des_paiements(ligne, q, 2026)
        self.assertEqual((ligne['prime'], RP.base_annuelle([ligne])), (4, 200))
        self.assertEqual(RP._controle_calcul([ligne]), {'nb_a_verifier': 1, 'prime_a_verifier': 10, 'prime_attente': 6})

    def test_tolerance_connue_distincte_solde_inexplique(self):
        q = RP.prime_au_paiement('2026-01-12', 1000, [('2026-01-12', 995)],
                                 {'montant': 5}, 2026, tolerance=10, aujourdhui='2026-12-08')
        self.assertEqual((q['attente'], q['a_verifier'], q['tolerance_paiement']['montant']), (0, 0, 5))
        self.assertEqual(q['parts'][0]['part'], 1)
        q = RP.prime_au_paiement('2026-01-12', 1000, [('2026-01-12', 995)],
                                 None, 2026, tolerance=10, aujourdhui='2026-12-08')
        self.assertEqual((q['a_verifier'], q['tolerance_paiement']), (5, None))
        q = RP.prime_au_paiement('2026-01-12', 5, [], {'montant': 5}, 2026,
                                 tolerance=10, aujourdhui='2026-12-08')
        self.assertEqual(q['a_verifier'], 5)  # tolérance seule ne crée jamais une réception

    def test_petite_reception_prouvee_et_acompte(self):
        q = RP.prime_au_paiement('2026-04-02', 1000, [('2026-03-10', 2)], None, 2026,
                                 aujourdhui='2026-12-08')
        self.assertEqual((q['parts'][0]['cle'], q['parts'][0]['montant'], q['a_verifier']), ('Q2', 2, 998))

    def test_partage_ne_depasse_jamais_enveloppe(self):
        for affectes, createur, nom_createur in [(['A', 'B'], 'A', 'A'), (['A', 'B', 'B'], 'C', 'C'),
                                                (['A', 'B'], 'C', None), ([], 'C', 'C')]:
            with self.subTest(affectes=affectes, createur=createur):
                parts = [RP.part_de_prime(n, n == createur, affectes, nom_createur, .75, .25)[0] or 0
                         for n in ('A', 'B', 'C')]
                self.assertAlmostEqual(sum(parts), 1)
        self.assertEqual(RP.part_de_prime('B', False, ['A', 'B'], 'A', .75, .25)[0], None)
        self.assertEqual(RP.part_de_prime('A', False, ['A', 'B'], None, .75, .25)[0], .5)
        parts = [RP.part_de_prime(n, n == 'C', ['A', 'B'], 'C', .9, .8)[0] or 0 for n in ('A', 'B', 'C')]
        self.assertAlmostEqual(sum(parts), 1)

    def test_reparation_planifiee_ne_retire_pas_la_prime(self):
        rows = [{'tache': 'Planifiee', 'jour': '2026-03-05', 'status': 'Open'},
                {'tache': 'Annulee', 'jour': '2026-03-06', 'status': 'Cancelled'},
                {'tache': 'Terminee', 'jour': '2026-03-07', 'status': 'Completed'}]
        self.assertEqual(RP.retour_apres('2026-03-01', rows, 30)['tache'], 'Terminee')
        self.assertIsNone(RP.retour_apres('2026-03-01', rows[:2], 30))

    def test_non_configure_aucun_droit_automatique(self):
        self.assertEqual(RP._mode_de({'modes': {}, 'construction': {}}, 'EMP'), RP.MODE_EXCLU)

    def _lignes(self, preuves, annee=2026, partielle=False, perte=False, retour_ambigu=False,
                dette=None, total=1190, ht_eligible=1000, total_arrondi=0, arrondi_desactive=0):
        emp = frappe._dict(name='EMP', employee_name='Vendeur', user_id='vendeur@example.invalid')
        so = frappe._dict(name='SO1', owner=emp.user_id, customer='C1', customer_name='Client',
                          transaction_date='2026-05-01', delivery_date='2026-05-20', date_livraison='2026-05-20',
                          grand_total=total, rounded_total=total_arrondi, disable_rounded_total=arrondi_desactive,
                          livraison_partielle=partielle, ht_livre=400, ht_eligible_livre=400)
        def commandes(user, clients, debut, fin, *args, **kwargs):
            return [so] if debut <= so.date_livraison <= fin else []
        mocks = {'_clients_de': ('C1',), '_dettes_ouvertes': {'SO1': dette} if dette else {}, '_equipes_de_vente': {},
                 '_montants': {'SO1': {'ttc': total, 'ht': ht_eligible, 'ttc_e': total, 'ht_e': ht_eligible}},
                 '_commandes_er': set(), '_retours': [], '_livraisons_des_pros': {}, '_equipes_des_clients': {},
                 '_vendeurs_par_compte': {}, '_pertes': ([{'commande': 'SO1', 'jour': '2026-07-01', 'montant': 476,
                                                          'piece': 'PERTE', 'piece_type': 'Payment Entry'}] if perte else []),
                 '_retours_a_verifier': ([frappe._dict(retour='RET-1', jour='2026-08-01', client='C1',
                                                       client_nom='Client', bl_origine='BL-MULTI', ht_retour=-400)]
                                          if retour_ambigu else [])}
        with ExitStack() as stack:
            for nom, resultat in mocks.items():
                stack.enter_context(patch.object(RP, nom, return_value=resultat))
            stack.enter_context(patch.object(RP, '_commandes_livrees', side_effect=commandes))
            stack.enter_context(patch.object(RP, 'nowdate', return_value=f'{annee}-12-08'))
            stack.enter_context(patch('customization_app.reglements_prime.lire', return_value={'SO1': preuves}))
            stack.enter_context(patch('customization_app.politique_paiement.situations', return_value={}))
            return RP._lignes_employe(emp, annee, f'{annee}-01-01', f'{annee}-12-31', .02,
                                     {'depuis': '2026-01-01' if retour_ambigu else None,
                                      'au_paiement': '2026-01-01', 'groupes_nouveau': (), 'part_traite': 0,
                                      'part_affecte': 0, 'pertes': {'depuis': '2026-01-01', 'tolerance': 10}})

    def test_especes_soldent_le_total_exigible_arrondi_sans_reduire_le_ht(self):
        preuve = {'reglements': [{'jour': '2026-05-20', 'montant': 1331, 'mode': 'Espèces'}]}
        l = self._lignes(preuve, total=1331.2, total_arrondi=1331, ht_eligible=981.681)[0]
        self.assertEqual((l['ht_e'], round(l['prime'], 3), l['etat_calcul']), (981.681, 19.634, 'calculee'))
        self.assertFalse(l['a_verifier'])
        self.assertNotIn('attente', l)
        self.assertEqual(l['preuves_paiement']['reglements'][0]['montant'], 1331)

    # La règle historique des écarts < 5 DT masque une alerte sans octroyer de
    # prime. On l'isole de la nouvelle règle d'octroi des primes < 1 DT.
    @patch('customization_app.prime_verification_toleree.appliquer', new=lambda lignes: lignes)
    def test_arrondi_natif_ne_masque_pas_un_reliquat_reel(self):
        for arrondi, desactive in ((0, 0), (1331, 1)):
            with self.subTest(arrondi=arrondi, desactive=desactive):
                l = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 1331}]},
                    total=1331.2, total_arrondi=arrondi, arrondi_desactive=desactive)[0]
                self.assertEqual(l['ecart_ignore']['montant'], .2)
                self.assertFalse(l['a_verifier'])
                self.assertLess(l['ht_e'], 1000)
                self.assertEqual(l['preuves_paiement']['reglements'][0]['montant'], 1331)
        l = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 5000}]},
            total=9654.5, total_arrondi=9654, dette={'montant': 4654})[0]
        self.assertEqual((l['attente']['du'], l['attente']['montant_a_verifier']), (4654, 0))
        self.assertFalse(l['a_verifier'])

    @patch('customization_app.prime_verification_toleree.appliquer', new=lambda lignes: lignes)
    def test_arrondi_superieur_ne_solde_pas_un_paiement_au_total_brut(self):
        l = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 1331.8}]},
            total=1331.8, total_arrondi=1332)[0]
        self.assertEqual(l['ecart_ignore']['montant'], .2)
        self.assertFalse(l['a_verifier'])
        self.assertLess(l['ht_e'], 1000)
        self.assertEqual(l['preuves_paiement']['reglements'][0]['montant'], 1331.8)

    @patch('customization_app.prime_verification_toleree.appliquer', new=lambda lignes: lignes)
    def test_ecart_ignore_seulement_strictement_sous_cinq_sans_changer_prime(self):
        for ecart, ignore in ((4.999, True), (5, False), (5.001, False)):
            with self.subTest(ecart=ecart):
                preuve = {'reglements': [{'jour': '2026-05-20', 'montant': round(1000 - ecart, 3),
                                         'preuve': {'doctype': 'Payment Entry', 'piece': 'PE-1'}}]}
                copie = deepcopy(preuve)
                with patch.object(RP, '_ignorer_petits_ecarts', return_value=None):
                    avant = self._lignes(preuve, total=1000)[0]
                apres = self._lignes(preuve, total=1000)[0]
                for champ in ('prime', 'ht_e', 'part_payee', 'preuves_paiement'):
                    self.assertEqual(apres.get(champ), avant.get(champ), champ)
                self.assertEqual(preuve, copie)
                if ignore:
                    self.assertEqual((apres['ecart_ignore']['montant'], apres['ecart_ignore']['seuil']), (ecart, 5))
                    self.assertEqual(apres['ecart_ignore']['diagnostics'], avant['a_verifier'])
                    self.assertEqual(apres['etat_calcul'], 'calculee')
                    self.assertNotIn('attente', apres)
                    self.assertEqual(RP._controle_calcul([apres]),
                                     {'nb_a_verifier': 0, 'prime_a_verifier': 0, 'prime_attente': 0})
                else:
                    self.assertNotIn('ecart_ignore', apres)
                    self.assertEqual(apres['etat_calcul'], 'a_verifier')
                    self.assertEqual(apres['attente'], avant['attente'])

    @patch('customization_app.prime_verification_toleree.appliquer', new=lambda lignes: lignes)
    def test_ecarts_echeanciers_cumules_et_solde_sans_double_compte(self):
        preuve = {'reglements': [{'jour': '2026-05-20', 'montant': 997}],
                  'a_verifier': [{'code': 'echeancier_sans_preuve', 'montant': 3, 'motif': 'Espèces'}]}
        l = self._lignes(preuve, total=1000)[0]
        self.assertEqual(l['ecart_ignore']['montant'], 3)
        self.assertEqual({d['code'] for d in l['ecart_ignore']['diagnostics']},
                         {'solde_sans_preuve', 'echeancier_sans_preuve'})
        preuve['a_verifier'].append({'code': 'echeancier_sans_preuve', 'montant': 3, 'motif': 'Virement'})
        l = self._lignes(preuve, total=1000)[0]
        self.assertNotIn('ecart_ignore', l)
        self.assertEqual(l['etat_calcul'], 'a_verifier')
        self.assertEqual(len(l['a_verifier']), 3)

    def test_absence_de_preuve_ne_devient_pas_petit_ecart(self):
        l = self._lignes({'reglements': []}, total=4)[0]
        self.assertNotIn('ecart_ignore', l)
        self.assertEqual((l['prime'], l['ht_e'], l['etat_calcul']), (0, 0, 'a_verifier'))
        self.assertTrue(l['a_verifier'])

    def test_prime_incertitude_inferieure_un_accordee_sans_liberer_reglement_futur(self):
        preuve = {'reglements': [{'jour': '2027-01-10', 'montant': 997}]}
        copie = deepcopy(preuve)
        l = self._lignes(preuve, total=1000)[0]
        self.assertEqual((l['prime'], l['ht_e'], l['etat_calcul']), (.06, 3, 'attente'))
        self.assertEqual((l['prime_accordee_automatiquement']['prime'],
                          l['prime_accordee_automatiquement']['montant']), (.06, 3))
        self.assertEqual((l['attente']['prime'], l['attente']['ht_e'], l['attente']['du']),
                         (19.94, 997, 0))
        self.assertAlmostEqual(l['attente']['part'], .997)
        self.assertEqual(l['attente']['prevue_le'], '2027-01-10')
        self.assertEqual(l['attente']['prime_a_verifier'], 0)
        self.assertFalse(l['a_verifier'])
        self.assertNotIn('ecart_ignore', l)
        self.assertEqual(l['preuves_paiement']['reglements'], preuve['reglements'])
        self.assertEqual(preuve, copie)
        self.assertEqual(RP.base_annuelle([l]), 3)
        self.assertEqual(RP._controle_calcul([l]),
                         {'nb_a_verifier': 0, 'prime_a_verifier': 0, 'prime_attente': 19.94})

    def test_petit_ecart_ne_masque_pas_diagnostic_documentaire_ni_montant_inconnu(self):
        diagnostics = [
            {'code': code, 'montant': 2, 'motif': code}
            for code in ('date_reception_inconnue', 'client_incoherent', 'devise_incoherente',
                         'facture_non_ventilable', 'remboursement')]
        diagnostics += [{'code': 'echeancier_sans_preuve', 'montant': montant}
                        for montant in (None, 0)]
        for diagnostic in diagnostics:
            with self.subTest(diagnostic=diagnostic):
                l = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 997}],
                                  'a_verifier': [diagnostic]}, total=1000)[0]
                self.assertNotIn('ecart_ignore', l)
                self.assertIn(diagnostic, l['a_verifier'])
                self.assertEqual(l['etat_calcul'], 'a_verifier')

    @patch('customization_app.prime_verification_toleree.appliquer', new=lambda lignes: lignes)
    def test_petit_ecart_extrait_sans_masquer_dette_connue(self):
        preuve = {'reglements': [{'jour': '2026-05-20', 'montant': 898}]}
        l = self._lignes(preuve, total=1000, dette={'montant': 100})[0]
        self.assertEqual((l['prime'], l['ht_e'], l['etat_calcul']), (17.96, 898, 'attente'))
        self.assertEqual((l['ecart_ignore']['montant'], l['ecart_ignore']['prime'],
                          l['ecart_ignore']['ht_e']), (2, .04, 2))
        self.assertEqual((l['attente']['du'], l['attente']['prime'], l['attente']['ht_e']), (100, 2, 100))
        self.assertAlmostEqual(l['attente']['part'], .1)
        self.assertEqual((l['attente']['montant_a_verifier'], l['attente']['prime_a_verifier']), (0, 0))
        self.assertEqual(RP._controle_calcul([l]),
                         {'nb_a_verifier': 0, 'prime_a_verifier': 0, 'prime_attente': 2})

    @patch('customization_app.prime_verification_toleree.appliquer', new=lambda lignes: lignes)
    def test_petit_ecart_conserve_report_de_reglement_futur(self):
        preuve = {'reglements': [{'jour': '2026-05-20', 'montant': 898},
                                 {'jour': '2027-01-10', 'montant': 100}]}
        l = self._lignes(preuve, total=1000)[0]
        self.assertEqual((l['prime'], l['ht_e'], l['ecart_ignore']['montant']), (17.96, 898, 2))
        self.assertEqual((l['attente']['prime'], l['attente']['ht_e'], l['attente']['du']), (2, 100, 0))
        self.assertEqual(l['attente']['prevue_le'], '2027-01-10')
        self.assertFalse(l['a_verifier'])
        self.assertNotEqual(l['attente']['etat'], 'a_verifier')

    @patch('customization_app.prime_verification_toleree.appliquer', new=lambda lignes: lignes)
    def test_amri_petits_centimes_ne_changent_pas_repartition_entre_trimestres(self):
        preuve = {'reglements': [{'jour': '2026-05-12', 'montant': 700},
                                 {'jour': '2026-06-22', 'montant': 500},
                                 {'jour': '2026-07-13', 'montant': 347}]}
        lignes = self._lignes(preuve, total=1547.05, ht_eligible=1302.398)
        self.assertEqual([(l['trimestre'], l['prime']) for l in lignes], [('Q2', 20.205), ('Q3', 5.843)])
        self.assertTrue(all(l['ecart_ignore']['montant'] == .05 and not l['a_verifier'] for l in lignes))
        self.assertTrue(all(l['preuves_paiement']['reglements'] == preuve['reglements'] for l in lignes))
        self.assertEqual(RP._controle_calcul(lignes),
                         {'nb_a_verifier': 0, 'prime_a_verifier': 0, 'prime_attente': 0})

    def test_petit_ecart_sur_perte_ou_livraison_partielle_reste_visible(self):
        preuve = {'reglements': [{'jour': '2026-05-20', 'montant': 997}]}
        for options in ({'perte': True}, {'partielle': True}):
            with self.subTest(options=options):
                lignes = self._lignes(preuve, total=1000, **options)
                self.assertTrue(all('ecart_ignore' not in l for l in lignes))
                self.assertTrue(any(l['a_verifier'] for l in lignes))

    def test_tolerance_alerte_vente_ne_modifie_pas_intervention_tout_ou_rien(self):
        l = RP._paiement_intervention(
            dict(commande='SO1', date_tache='2026-05-20', trimestre='Q2', prime=6),
            1000, {'reglements': [{'jour': '2026-05-20', 'montant': 998}]}, None, 10, '2026-12-08')
        self.assertEqual((l['prime'], l['attente'], l['etat_calcul']), (0, 6, 'a_verifier'))
        self.assertNotIn('ecart_ignore', l)

    def test_reprise_de_perte_utilise_le_total_exigible(self):
        lignes = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 1190}]},
            total=1190.4, total_arrondi=1190, perte=True)
        reprise = next(l for l in lignes if l.get('type') == 'Perte')
        self.assertEqual(reprise['prime'], -20)
        self.assertFalse(reprise['a_verifier'])

    def test_livraison_partielle_n_est_pas_assiette_integrale(self):
        lignes = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 1190}]}, partielle=True)
        self.assertEqual((lignes[0]['prime'], lignes[0]['ht_e']), (0, 0))
        self.assertEqual(lignes[0]['livraison']['ht_eligible_livre'], 400)
        self.assertEqual(lignes[0]['attente']['etat'], 'a_verifier')
        self.assertGreater(RP._controle_calcul(lignes)['nb_a_verifier'], 0)

    def test_paiement_ancien_reporte_2027_sans_recompter_2026(self):
        preuves = {'reglements': [{'jour': '2026-05-20', 'montant': 714}, {'jour': '2027-02-10', 'montant': 476}]}
        lignes = self._lignes(preuves, 2027)
        self.assertEqual(len(lignes), 1)
        self.assertEqual((lignes[0]['prime'], lignes[0]['ht_e'], lignes[0]['reportee_de'], lignes[0]['trimestre']),
                         (8, 400, 2026, 'Q1'))
        self.assertEqual(RP.base_annuelle(lignes), 400)

    def test_blocage_remboursement_ne_detruit_pas_preuves(self):
        preuves = {'reglements': [{'jour': '2026-05-20', 'montant': 1190}],
                   'reconnaissance_bloquee': True, 'a_verifier': [{'code': 'remboursement', 'motif': 'Contrôler le net'}]}
        ligne = self._lignes(preuves)[0]
        self.assertEqual(ligne['prime'], 0)
        self.assertEqual(ligne['preuves_paiement']['reglements'], preuves['reglements'])
        self.assertEqual(ligne['etat_calcul'], 'a_verifier')

    def test_montant_certain_reste_compte_malgre_diagnostic(self):
        ligne = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 714}], 'fiable': False,
                             'a_verifier': [{'code': 'papier_sans_reception', 'motif': 'Réception à contrôler'}]})[0]
        self.assertEqual((ligne['prime'], ligne['ht_e']), (12, 600))
        self.assertEqual(ligne['attente']['prime'], 8)

    def test_perte_ne_promet_aucun_paiement(self):
        lignes = self._lignes({'reglements': []}, perte=True)
        self.assertEqual(sum(l['prime'] for l in lignes), 0)
        reprise = next(l for l in lignes if l.get('type') == 'Perte')
        self.assertEqual(reprise['prime'], 0)
        self.assertTrue(reprise['a_verifier'])
        lignes = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 714}]}, perte=True)
        self.assertAlmostEqual(sum(l['prime'] for l in lignes), 0)
        self.assertEqual(next(l['prime'] for l in lignes if l.get('type') == 'Perte'), -12)

    def test_retour_ambigu_reste_visible_sans_reprise_arbitraire(self):
        lignes = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 1190}]}, retour_ambigu=True)
        retour = next(l for l in lignes if l.get('retour') == 'RET-1')
        self.assertEqual((retour['prime'], retour['commande'], retour['etat_calcul']), (0, '', 'a_verifier'))
        self.assertGreater(RP._controle_calcul(lignes)['nb_a_verifier'], 0)

    def test_intervention_tout_ou_rien_sur_preuves(self):
        def ligne():
            return dict(commande='SO1', date_tache='2026-05-20', trimestre='Q2', mois='2026-05', prime=6, part=100)
        l = RP._paiement_intervention(ligne(), 1190, {'reglements': [{'jour': '2026-05-20', 'montant': 714}]}, None, 10, '2026-12-08')
        self.assertEqual((l['prime'], l['attente'], l['attente_details']['etat'], l['trimestre']), (0, 6, 'a_verifier', 'Q2'))
        mois = RP.interventions_par_mois([l])[0]
        self.assertEqual((mois['a_verifier_n'], mois['a_verifier'], mois['attente_n']), (1, 6, 0))
        l = RP._paiement_intervention(ligne(), 1190, {'reglements': [{'jour': '2026-09-01', 'montant': 1190}]}, None, 10, '2026-12-08')
        self.assertEqual((l['prime'], l['trimestre']), (6, 'Q2'))
        self.assertNotIn('attente', l)
        l = RP._paiement_intervention(ligne(), 1190, {}, {'montant': 1190}, 10, '2026-12-08')
        self.assertEqual((l['prime'], l['attente_details']['etat'], RP._controle_calcul([l])['prime_attente']), (0, 'attente', 6))
        l = RP._paiement_intervention(ligne(), 1190, {'reglements': [{'jour': '2027-01-01', 'montant': 1190}]}, None, 10, '2026-12-08')
        self.assertEqual((l['prime'], l['attente_details']['etat']), (0, 'attente'))
        self.assertNotIn('dette', l)

    def _preuve_aramex(self, montant=542, ligne='REF-1'):
        return {'jour': '2026-05-20', 'montant': montant, 'type': 'dette_aramex',
                'libelle': 'Dette chez Aramex — non comptée dans la prime',
                'preuve': {'doctype': 'Payment Entry', 'piece': 'PE-ARAMEX', 'ligne': ligne,
                           'reference_doctype': 'Sales Order', 'reference_name': 'SO1',
                           'mode': 'Dette non payée', 'compte': 'Livraison Aramex - A&S'}}

    def test_aramex_542_est_dette_connue_sans_prime_ni_anomalie_inventee(self):
        preuve = {'reglements': [], 'regularisations': [], 'dettes': [self._preuve_aramex()]}
        avant = deepcopy(preuve)
        l = self._lignes(preuve, total=542, ht_eligible=496.262)[0]
        self.assertEqual((l['prime'], l['ht_e'], l['etat_calcul']), (0, 0, 'attente'))
        self.assertEqual((l['attente']['du'], l['attente']['prime_a_verifier'], l['attente']['etat']),
                         (542, 0, 'attente'))
        self.assertEqual(l['a_verifier'], [])
        self.assertEqual(l['preuves_paiement']['dettes'], preuve['dettes'])
        self.assertEqual(l['preuves_paiement']['reglements'], [])
        self.assertEqual(l['dette_paiement'], {'montant': 542,
                         'libelle': 'Dette chez Aramex — non comptée dans la prime',
                         'pieces': [preuve['dettes'][0]['preuve']]})
        self.assertEqual(RP._controle_calcul([l]), {'nb_a_verifier': 0, 'prime_a_verifier': 0,
                                                  'prime_attente': 9.925})
        self.assertEqual(preuve, avant)

    def test_aramex_et_stock_dette_ne_sont_pas_additionnes(self):
        stock = {'montant': 542, 'pieces': ['PE-ARAMEX'], 'natures': ['Aramex'], 'depuis': '2026-05-20'}
        avant = deepcopy(stock)
        preuve = {'dettes': [self._preuve_aramex()]}
        fusion = RP._dette_connue_paiement(stock, preuve)
        self.assertEqual(fusion['montant'], 542)
        self.assertEqual(fusion['pieces'], ['PE-ARAMEX'])
        self.assertEqual(stock, avant)
        l = self._lignes(preuve, dette=stock, total=542, ht_eligible=496.262)[0]
        self.assertEqual((l['attente']['du'], l['attente']['prime_a_verifier']), (542, 0))
        self.assertEqual(RP._dette_connue_paiement(dict(stock, montant=600), preuve)['montant'], 600)

    def test_aramex_dedoublonne_vue_repetee_pas_allocations_distinctes(self):
        a, b = self._preuve_aramex(200, 'REF-1'), self._preuve_aramex(342, 'REF-2')
        preuve = {'dettes': [a, deepcopy(a), b]}
        self.assertEqual(RP._dette_connue_paiement(None, preuve)['montant'], 542)
        ligne = {}
        RP._preuves_paiement_ligne(ligne, preuve)
        self.assertEqual(len(ligne['preuves_paiement']['dettes']), 2)

    def test_encaissement_bancaire_remplace_aramex_sans_dette_residuelle(self):
        l = self._lignes({'dettes': [], 'reglements': [{'jour': '2026-05-20', 'montant': 542,
                          'type': 'virement', 'preuve': {'doctype': 'Payment Entry', 'piece': 'PE-BANQUE'}}]},
                          total=542, ht_eligible=496.262)[0]
        self.assertAlmostEqual(l['prime'], 9.92524)
        self.assertEqual(l['ht_e'], 496.262)
        self.assertEqual(l['etat_calcul'], 'calculee')
        self.assertIsNone(l['dette'])
        self.assertNotIn('dette_paiement', l)
        self.assertNotIn('attente', l)
        self.assertEqual(l['preuves_paiement']['dettes'], [])

    def test_aramex_petit_solde_ne_devient_pas_tolerance_encaissee(self):
        preuve = {'dettes': [self._preuve_aramex(3)]}
        dette = RP._dette_connue_paiement(None, preuve)
        q = RP.prime_au_paiement('2026-05-20', 120, [('2026-05-20', 117)], dette, 2026,
                                 tolerance=10, aujourdhui='2026-12-08')
        self.assertEqual((q['du'], q['a_verifier'], q['tolerance_paiement']), (3, 0, None))
        self.assertEqual(q['parts'][0]['part'], .975)

    def test_intervention_aramex_attente_connue_et_pieces_visibles(self):
        def ligne():
            return dict(commande='SO1', date_tache='2026-05-20', trimestre='Q2', mois='2026-05', prime=6, part=100)
        preuve = {'reglements': [], 'dettes': [self._preuve_aramex()]}
        l = RP._paiement_intervention(ligne(), 542, preuve, None, 10, '2026-12-08')
        self.assertEqual((l['prime'], l['attente'], l['etat_calcul']), (0, 6, 'attente'))
        self.assertEqual((l['attente_details']['du'], l['attente_details']['prime_a_verifier']), (542, 0))
        self.assertEqual(l['a_verifier'], [])
        self.assertEqual(l['preuves_paiement']['dettes'], preuve['dettes'])
        self.assertEqual(l['dette_paiement']['montant'], 542)
        mois = RP.interventions_par_mois([l])[0]
        self.assertEqual((mois['attente_n'], mois['a_verifier_n']), (1, 0))

    def test_couverture_facture_distincte_montant_reel_vente_et_intervention(self):
        preuve = {'reglements': [{'jour': '2026-05-20', 'montant': 100, 'montant_couvert': 120,
                                 'preuve': {'doctype': 'Payment Entry', 'piece': 'PE-100'}}]}
        l = self._lignes(preuve, total=120, ht_eligible=100)[0]
        self.assertEqual((l['prime'], l['ht_e'], l['etat_calcul']), (2, 100, 'calculee'))
        self.assertEqual(l['preuves_paiement']['reglements'][0]['montant'], 100)
        self.assertNotIn('attente', l)
        l = RP._paiement_intervention(dict(commande='SO1', date_tache='2026-05-20', prime=6),
                                      120, preuve, None, 10, '2026-12-08')
        self.assertEqual((l['prime'], l['etat_calcul']), (6, 'calculee'))
        self.assertEqual(l['preuves_paiement']['reglements'][0]['montant'], 100)

    def test_couverture_facture_conservee_pour_reprise_de_perte(self):
        lignes = self._lignes({'reglements': [{'jour': '2026-05-20', 'montant': 1000,
                                             'montant_couvert': 1190}]}, perte=True)
        reprise = next(l for l in lignes if l.get('type') == 'Perte')
        self.assertEqual(reprise['prime'], -20)
        self.assertEqual(reprise['preuves_paiement']['reglements'][0]['montant'], 1000)

    def test_simulation_ignore_arrete(self):
        emp = frappe._dict(name='EMP')
        with patch('customization_app.arrete_prime.appliquer', return_value={'fige': True}) as figer:
            s = RP._synthese_employe(emp, 2026, [], [], 'Q4', config={'modes': {'EMP': RP.MODE_VENTES}},
                                    appliquer_arretes=False)
            self.assertEqual(s['total_calcule'], 0)
            figer.assert_not_called()


class TestPrimeFiabiliteLectureSeule(unittest.TestCase):
    """Utilise les documents réels du site, sans en créer ni les modifier."""
    def test_retour_aramex_total_sans_reglement(self):
        commande = "SAL-ORD-2026-03124"
        if not frappe.db.get_value("Sales Order", commande, "custom_retour_colis"):
            self.skipTest("Retour Aramex de régression absent du site")
        detail = RP._detail_employe(2026, "HR-EMP-00002")
        lignes = [l for l in detail["lignes"] if l["commande"] == commande]
        self.assertEqual(len(lignes), 1)
        retour = lignes[0]
        self.assertEqual((retour["type"], retour["retour"], retour["date_livraison"]),
                         ("Retour Aramex", "MAT-DN-2026-04510", "2026-09-11"))
        self.assertEqual(retour["montants_commande"]["ttc"], 435)
        self.assertEqual((retour["prime"], retour["ht_e"]), (0, 0))
        self.assertFalse(retour.get("a_verifier") or retour.get("attente"))
        rep = detail["repartition_commandes"][commande]
        self.assertEqual((rep["total_compte"], rep["prime_a_verifier"], rep["prime_attente"]), (0, 0, 0))

    def test_premiere_livraison_globale_une_seule_annee(self):
        so = frappe.db.get_value('Sales Order', 'SAL-ORD-2024-01917', ['name', 'owner', 'customer'], as_dict=True)
        if not so:
            self.skipTest('Commande de régression absente du site')
        rows = RP._commandes_livrees(so.owner, (so.customer,), '2024-01-01', '2024-12-31', noms=(so.name,))
        self.assertEqual(len(rows), 1)
        self.assertEqual(str(rows[0].date_livraison), '2024-10-10')
        self.assertEqual(RP._commandes_livrees(so.owner, (so.customer,), '2025-01-01', '2025-12-31', noms=(so.name,)), [])

    def test_pdf_droits_non_configures_ne_conclut_pas_trop_percu(self):
        config = RP._config()
        rows = [e for e in RP._employes_vendeurs(2026, config)
                if not RP.a_une_prime(e.name, config['modes'], RP._parts_construction(config))]
        if not rows:
            self.skipTest('Aucun historique sans droit configuré')
        d = RP._detail_employe(2026, rows[0].name)
        html = RP._html_pdf(d, 'TND')
        self.assertIn('Droits à confirmer', html)
        self.assertIn('solde de prime est indéterminé', html)
        self.assertIn('Primes versées', html)
        from frappe.utils import fmt_money
        if d['reste'] < 0 and not any(t.get('validation') for t in d['trimestres']):
            self.assertNotIn('>' + fmt_money(d['reste'], precision=3, currency=None) + '<', html)

    def test_population_configures_ou_versements_meme_si_inactifs(self):
        config = RP._config()
        verses = set(frappe.get_all('Prime Versee', filters={'annee': 2026}, pluck='employee'))
        configures = {e for e in set(config['modes']) | set(RP._parts_construction(config))
                      if RP.a_une_prime(e, config['modes'], RP._parts_construction(config))}
        rows = RP._employes_vendeurs(2026, config)
        arretes = set(frappe.get_all('Arrete Prime', filters={'annee': 2026}, pluck='employee')) if frappe.db.table_exists('Arrete Prime') else set()
        self.assertEqual({e.name for e in rows}, configures | verses | arretes)
        for employee in verses:
            self.assertIn(employee, {e.name for e in rows})
