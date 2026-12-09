"""Regroupement par commande : vue, périodes et totaux préservés."""
from copy import deepcopy
import unittest
from customization_app.presentation_pertes_prime import MONTANTS, regrouper

COMMANDE = 'SAL-ORD-2026-01265'


def vente(**kw):
    ligne = dict(commande=COMMANDE, type='', trimestre='Q2', date_commande='2026-04-20',
                 date_livraison='2026-04-21', ttc=1190, ttc_e=1190, ht=1000, ht_e=1000, prime=20,
                 montants_commande={'ttc': 1191, 'ht': 1000, 'ht_eligible': 1000},
                 etat_calcul='calculee', a_verifier=[], part=.75, taux=.015,
                 preuves_paiement={'reglements': [{'piece': 'PE-1', 'montant': 1191}]})
    ligne.update(kw)
    return ligne


def perte(**kw):
    ligne = dict(commande=COMMANDE, type='Perte', retour='JE-1', trimestre='Q3',
                 date_vente='2026-04-21', date_livraison='2026-07-26',
                 ttc=0, ttc_e=0, ht=0, ht_e=0, prime=0,
                 perte={'piece': 'JE-1', 'piece_type': 'Journal Entry', 'jour': '2026-07-26', 'montant': 50},
                 decision_perte={'actionnable': True, 'decision': None, 'bloquee': False},
                 a_verifier=[{'code': 'perte_a_decider', 'montant': 50}], etat_calcul='a_verifier')
    ligne.update(kw)
    return ligne


def totaux(lignes):
    return {champ: sum(ligne[champ] for ligne in lignes) for champ in MONTANTS}


class TestPresentationPertesPrime(unittest.TestCase):
    def test_cfp_vente_q2_perte_q3_une_ligne_sans_deplacer_les_montants(self):
        lignes = [vente(), perte()]
        groupe = regrouper(lignes)[0]
        self.assertEqual(len(regrouper(lignes)), 1)
        self.assertEqual(totaux([groupe]), totaux(lignes))
        self.assertEqual((groupe['trimestre'], groupe['trimestres']), ('multi', ['Q2', 'Q3']))
        self.assertEqual(groupe['ventilation_trimestres'], {'Q2': totaux([lignes[0]]), 'Q3': totaux([lignes[1]])})
        self.assertEqual(groupe['date_livraison'], '2026-04-21')
        self.assertEqual(groupe['perte_liee']['jour'], '2026-07-26')
        self.assertTrue(groupe['decision_perte']['actionnable'])

    def test_tous_complements_retours_et_pertes_financieres_inclus(self):
        lignes = [vente(), vente(complement={'part': .1}, part_payee={'part': .1}, trimestre='Q3',
                                  ttc=0, ttc_e=0, ht=0, ht_e=100, prime=2),
                  vente(type='Retour', retour='RET-1', trimestre='Q4', ttc=-119, ttc_e=-119, ht=-100, ht_e=-100, prime=-2),
                  perte(ttc=-59.5, ttc_e=-59.5, ht=-50, ht_e=-50, prime=-1)]
        groupe = regrouper(lignes)[0]
        self.assertEqual(totaux([groupe]), totaux(lignes))
        self.assertEqual(groupe['regroupement']['nb_lignes'], 4)
        self.assertEqual(groupe['lignes_sources'][2]['retour'], 'RET-1')
        self.assertNotIn('complement', groupe)
        self.assertNotIn('part_payee', groupe)
        self.assertEqual(groupe['montants_commande']['ttc'], 1191)

    def test_vue_q3_nimporte_aucun_montant_ni_attente_du_contexte_q2(self):
        origine = vente(part_payee={'part': .5, 'montant': 595}, payee_le='2026-04-21',
                        attente={'prime': 10, 'ht_e': 500}, blocage_perte={'prime': 20, 'ht_e': 1000})
        evenement = perte()
        groupe = regrouper([evenement], [origine, evenement])[0]
        self.assertEqual(totaux([groupe]), totaux([evenement]))
        self.assertEqual(groupe['trimestre'], 'Q3')
        self.assertEqual(groupe['date_livraison'], origine['date_livraison'])
        self.assertEqual(groupe['montants_commande'], origine['montants_commande'])
        for champ in ('attente', 'blocage_perte', 'part_payee', 'complement', 'payee_le'):
            self.assertNotIn(champ, groupe)

    def test_perte_hors_vue_bouton_et_pieces_sans_chiffres(self):
        origine, evenement = vente(), perte(prime=-50, ht_e=-2500)
        groupe = regrouper([origine], [origine, evenement])[0]
        self.assertEqual(totaux([groupe]), totaux([origine]))
        self.assertEqual(groupe['trimestre'], 'Q2')
        self.assertTrue(groupe['decision_perte']['actionnable'])
        self.assertEqual(groupe['pertes_liees'][0]['piece'], 'JE-1')
        self.assertEqual(len(groupe['lignes_sources']), 1)

    def test_plusieurs_pertes_justificatifs_dedup_et_decision_plus_recente(self):
        justificatifs = [{'piece': f'JE-{i}', 'piece_type': 'Journal Entry', 'jour': f'2026-07-{20+i}'} for i in range(1, 5)]
        recente = perte(date_livraison='2026-10-12', trimestre='Q4', retour='JE-4',
                        perte={'piece': 'JE-4', 'piece_type': 'Journal Entry', 'jour': '2026-10-12',
                               'montant': 75, 'justificatifs': justificatifs},
                        decision_perte={'actionnable': True, 'decision': 'ht_moins_perte', 'decision_name': 'DEC-2'})
        groupe = regrouper([perte(), vente(), recente])[0]
        self.assertEqual({p['piece'] for p in groupe['pertes_liees']}, {'JE-1', 'JE-2', 'JE-3', 'JE-4'})
        self.assertEqual(groupe['perte_liee']['piece'], 'JE-4')
        self.assertEqual(groupe['decision_perte']['decision_name'], 'DEC-2')

    def test_blocage_et_attentes_sommes_de_vue_uniquement(self):
        origine = vente(prime=0, ht_e=0, blocage_perte={'prime': 20, 'ht_e': 1000})
        complement = vente(prime=0, ht_e=0, ttc=0, ttc_e=0, ht=0, trimestre='Q3', complement={'part': .1},
                           blocage_perte={'prime': 2, 'ht_e': 100, 'attente': {'prime': 4, 'ht_e': 200, 'part': .2}})
        retour = vente(type='Retour', retour='RET-1', prime=0, ht_e=0, ttc=-119, ttc_e=-119, ht=-100, trimestre='Q3',
                       blocage_perte={'prime': -2, 'ht_e': -100, 'attente': {'prime': -2, 'ht_e': -100, 'part': .2}})
        evenement = perte(blocage_perte={'prime': 0, 'ht_e': 0}, decision_perte={'actionnable': True, 'bloquee': True})
        groupe = regrouper([complement, retour, evenement], [origine, complement, retour, evenement])[0]
        self.assertEqual((groupe['blocage_perte']['prime'], groupe['blocage_perte']['ht_e']), (0, 0))
        self.assertEqual(groupe['blocage_perte']['attente']['prime'], 2)
        self.assertNotIn('part', groupe['blocage_perte']['attente'])
        self.assertEqual((groupe['prime'], groupe['ht_e'], groupe['etat_calcul']), (0, 0, 'bloquee'))

    def test_union_preuves_anomalies_et_historique_sans_vente(self):
        anomalie = {'code': 'solde_sans_preuve', 'montant': 5}
        p = perte(date_vente='2025-11-15', a_verifier=[anomalie],
                  preuves_paiement={'reglements': [{'piece': 'PE-1', 'montant': 1191}]})
        copie = deepcopy(p)
        copie['a_verifier'] = [{'montant': 5.0, 'code': 'solde_sans_preuve'}]
        copie['preuves_paiement']['reglements'].append({'piece': 'PE-2', 'montant': 5})
        groupe = regrouper([p], [p, copie])[0]
        self.assertEqual(groupe['a_verifier'], [anomalie])
        self.assertEqual(len(groupe['preuves_paiement']['reglements']), 2)
        self.assertEqual(groupe['date_livraison'], '2025-11-15')
        self.assertEqual(groupe['perte_liee']['jour'], '2026-07-26')

    def test_pas_de_mutation_idempotence_et_commandes_normales_inchangees(self):
        normale = vente(commande='NORMALE')
        vue, contexte = [vente(), perte(), normale], [vente(), perte(), normale]
        avant = deepcopy((vue, contexte))
        resultat = regrouper(vue, contexte)
        self.assertEqual(resultat[1], normale)
        self.assertEqual(regrouper(resultat, contexte), resultat)
        resultat[0]['decision_perte']['actionnable'] = False
        resultat[0]['lignes_sources'][0]['montants_commande']['ttc'] = 0
        resultat[0]['preuves_paiement']['reglements'].clear()
        self.assertEqual((vue, contexte), avant)
