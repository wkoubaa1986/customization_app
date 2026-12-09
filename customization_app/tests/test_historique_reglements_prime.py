"""Le cycle réception → copie bancaire conserve une seule prime, au bon trimestre."""
import unittest

from customization_app import historique_reglements_prime as H
from customization_app.rapport_prime import prime_au_paiement


def paiement(**kw):
    return dict({'piece': 'PE-ORIGINE', 'company': 'A', 'client': 'C', 'mode': 'Chèque',
                 'reference_no': '123', 'date_piece': '2026-07-30', 'devise': 'TND',
                 'montant_piece': 1190, 'compte': 'Chèques - A&S',
                 'creation': '2026-03-30 14:00:00', 'date_comptable': '2026-07-30'}, **kw)


class TestCycleReglements(unittest.TestCase):
    def test_creation_initiale_sans_attendre_echeance(self):
        for mode, compte in [('Chèque', 'Chèques - A&S'), ('Traite bancaire LC', 'Traite Bancaire - A&S')]:
            r = paiement(mode=mode, compte=compte)
            preuve = H.resoudre([r], [])[r['piece']]
            self.assertEqual(preuve['date_reception'], '2026-03-30')
            self.assertIsNone(preuve['date_encaissement'])

    def test_encaissement_supprime_original_sans_decaler_prime(self):
        original = paiement()
        copie = paiement(piece='PE-BANQUE', reference_no='123 / BR:900', compte='Banque', compte_type='Bank',
                         creation='2026-08-03', date_comptable='2026-07-31')
        preuve = H.resoudre([copie], [original])['PE-BANQUE']
        self.assertEqual(preuve['date_reception'], '2026-03-30')
        self.assertEqual(preuve['date_encaissement'], '2026-07-31')
        self.assertEqual(preuve['origine_reception'], 'PE-ORIGINE')
        # Le montant vient uniquement de la copie ; un acompte n'est acquis
        # qu'à la livraison, ici en T2 malgré l'encaissement en T3.
        resultat = prime_au_paiement('2026-04-04', 1190, [(preuve['date_reception'], 1190)],
                                    annee=2026, aujourdhui='2026-12-08')
        self.assertIsNone(resultat)  # entier à la livraison, aucune seconde tranche

    def test_regeneration_retrouve_premiere_creation(self):
        premier = paiement(creation='2026-02-04', date_piece='2026-02-04')
        regenere = paiement(piece='PE-REGEN', creation='2026-02-16', date_piece='2026-02-04')
        banque = paiement(piece='PE-BANQUE', creation='2026-02-17', date_piece='2026-02-04',
                          date_comptable='2026-02-05', reference_no='123 / BR:900', compte='Banque')
        preuve = H.resoudre([banque], [regenere, premier])['PE-BANQUE']
        self.assertEqual(preuve['date_reception'], '2026-02-04')

    def test_reception_annee_precedente_livraison_annee_courante(self):
        original = paiement(creation='2025-12-30')
        banque = paiement(piece='PE-BANQUE', creation='2026-08-03', reference_no='123 / RE:900', compte='Banque')
        date = H.resoudre([banque], [original])['PE-BANQUE']['date_reception']
        self.assertEqual(date, '2025-12-30')
        self.assertIsNone(prime_au_paiement('2026-01-03', 1190, [(date, 1190)],
                                          annee=2026, aujourdhui='2026-12-08'))

    def test_meme_montant_ne_suffit_pas_et_origine_absente_reste_explicite(self):
        banque = paiement(piece='PE-BANQUE', creation='2026-08-03', reference_no='123 / BR:900', compte='Banque')
        for kwargs in ({'reference_no': 'AUTRE'}, {'client': 'AUTRE'}, {'company': 'AUTRE'},
                       {'date_piece': '2026-07-31'}, {'devise': 'EUR'}, {'montant_piece': 1200}):
            preuve = H.resoudre([banque], [paiement(**kwargs)])['PE-BANQUE']
            self.assertNotIn('date_reception', preuve)
            self.assertEqual(preuve['erreur_cycle'], 'origine_reception_introuvable')

    def test_deux_pieces_actives_identiques_ne_comptent_pas_deux_fois(self):
        resultat = H.resoudre([paiement(), paiement(piece='PE-COPIE', reference_no='123 / BR:900')], [])
        self.assertTrue(all(r['erreur_cycle'] == 'instrument_duplique' for r in resultat.values()))

    def test_compte_impaye_ne_prouve_pas_la_reception_du_remplacement(self):
        original = paiement(compte='Chèques sans provision - A&S', creation='2026-01-01')
        banque = paiement(piece='PE-BANQUE', creation='2026-08-03', reference_no='123 / BR:900', compte='Banque')
        self.assertNotIn('date_reception', H.resoudre([banque], [original])['PE-BANQUE'])

    def test_date_conservee_ne_change_pas_a_la_copie(self):
        banque = paiement(piece='PE-BANQUE', reception_conservee='2026-03-30', origine_conservee='PE-ORIGINE',
                          creation='2026-08-03', reference_no='123 / BR:900', compte='Banque')
        p = H.resoudre([banque], [])['PE-BANQUE']
        self.assertEqual(p['date_reception'], '2026-03-30')
        self.assertEqual(p['source_date_reception'], 'conservee')
        banque.update(compte_type='Bank', date_comptable='2026-03-29')
        self.assertIn('Date bancaire antérieure', H.resoudre([banque], [])['PE-BANQUE']['note_reception'])

    def test_cache_limite_a_un_calcul_et_libere_meme_sur_erreur(self):
        from unittest.mock import patch
        calls = []
        def lecture(rows):
            calls.append(tuple(rows))
            return {p: {'date_reception': '2026-03-30'} for p in rows}
        @H.avec_cache_cycles
        def calcul(erreur=False):
            H.lire([paiement()])
            H.lire([paiement()])
            if erreur:
                raise ValueError('fin de calcul')
        with patch.object(H, '_lire_origines', side_effect=lecture):
            calcul()
            self.assertEqual(len(calls), 1)
            with self.assertRaises(ValueError):
                calcul(True)
            self.assertIsNone(H._CACHE.get())
            calcul()
            self.assertEqual(len(calls), 3)

    def test_client_renomme_identifie_par_uid_et_commande_verifiee(self):
        original = paiement(client='Ancien nom', source_sales_order='SO', source_uid='UID')
        banque = paiement(piece='PE-BANQUE', creation='2026-08-03', reference_no='123 / BR:900',
                          compte='Banque', source_sales_order='SO', source_uid='UID')
        p = H.resoudre([banque], [original], {'SO': 'C'})['PE-BANQUE']
        self.assertEqual(p['date_reception'], '2026-03-30')
        self.assertNotIn('date_reception', H.resoudre([banque], [original], {'SO': 'AUTRE'})['PE-BANQUE'])
        self.assertNotIn('date_reception', H.resoudre([banque], [dict(original, source_uid='AUTRE')],
                                                     {'SO': 'C'})['PE-BANQUE'])

    def test_recouvrement_ne_reprend_jamais_date_du_cheque_impaye(self):
        ancien = paiement(creation='2026-01-01')
        recuperation = paiement(piece='PE-RECU', impaye_origine='IMPAYE', creation='2026-09-22')
        banque = paiement(piece='PE-BANQUE', impaye_origine='IMPAYE', creation='2026-09-23',
                          reference_no='123 / BR:900', compte='Banque', compte_type='Bank', date_comptable='2026-09-21')
        p = H.resoudre([banque], [ancien, recuperation])['PE-BANQUE']
        self.assertEqual(p['date_reception'], '2026-09-22')
        self.assertEqual(p['origine_reception'], 'PE-RECU')
        self.assertIn('Date bancaire antérieure', p['note_reception'])
