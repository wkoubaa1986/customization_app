"""Conservation des paiements lors de leur ventilation sur factures/commandes."""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
import json
import unittest
from unittest.mock import patch

import frappe

from customization_app import affectations_factures_prime as AF
from customization_app import reglements_prime as REG


A, B, C, D = [f'SAL-ORD-2026-{n:05d}' for n in range(1, 5)]


def facture(poids, couvertures=None, **kw):
    return dict({'customer': 'CLIENT', 'currency': 'TND', 'total': sum(poids.values()),
                 'poids': poids, 'couvertures': couvertures or {}, 'erreurs': [],
                 'commandes': [c for c in poids if c != AF.HORS_COMMANDE]}, **kw)


def mouvement(**kw):
    return dict({'doctype': 'Payment Entry', 'piece': 'PE-1', 'ligne': 'REF-1',
                 'reference_doctype': 'Sales Invoice', 'reference_name': 'SI-1',
                 'montant': 900, 'montant_piece': 900, 'jour': '2026-03-31',
                 'client': 'CLIENT', 'devise': 'TND', 'type': 'papier', 'mode': 'Chèque'}, **kw)


def sommes(rows, cle):
    out = defaultdict(Decimal)
    for r in rows:
        out[r[cle]] += Decimal(str(r['montant']))
    return dict(out)


class TestVentilationFactures(unittest.TestCase):
    def test_paiement_900_affecte_600_et_300_sans_duplication(self):
        faits = {'SI-1': facture({A: 400, B: 200}), 'SI-2': facture({C: 100, D: 200})}
        rows = [mouvement(montant=600), mouvement(ligne='REF-2', reference_name='SI-2', montant=300)]
        copie = deepcopy(rows)
        out = AF.ventiler(rows, faits)
        self.assertEqual(sommes(out, 'reference_name'), {'SI-1': Decimal(600), 'SI-2': Decimal(300)})
        self.assertEqual(sommes(out, 'cible_facture'), {A: Decimal(400), B: Decimal(200), C: Decimal(100), D: Decimal(200)})
        self.assertEqual(rows, copie)

    def test_plus_forts_restes_conservent_millime_et_part_hors_commande(self):
        poids = {A: 1, B: 1, AF.HORS_COMMANDE: 1}
        normal = AF.repartir_montant('.002', poids)
        inverse = AF.repartir_montant('.002', dict(reversed(list(poids.items()))))
        self.assertEqual(normal, inverse)
        self.assertEqual(sum(normal.values()), Decimal('.002'))
        out = AF.ventiler([mouvement(montant=1)], {'SI-1': facture(poids)})
        self.assertEqual(sum(Decimal(str(r['montant'])) for r in out), Decimal(1))
        hors = next(r for r in out if r['cible_facture'] == AF.HORS_COMMANDE)
        self.assertGreater(hors['montant'], 0)
        self.assertIsNone(hors['ventilation']['commande'])

    def test_mentions_614_et_29_5_prioritaires_sur_prorata(self):
        m = mouvement(montant=643.5, remarque=f'Montant TND 614 pour Sales Order {A}\nAmount TND 29.5 allocated to Sales Order {B}')
        out = AF.ventiler([m], {'SI-1': facture({A: 1000, B: 200})})
        self.assertEqual(sommes(out, 'cible_facture'), {A: Decimal(614), B: Decimal('29.5')})
        self.assertTrue(all(r['ventilation']['methode'] == 'affectation_explicite' for r in out))

    def test_mentions_avec_separateur_de_milliers_ne_font_pas_echouer_calcul(self):
        m = mouvement(montant=1000, remarque=f'Amount TND 1,000.00 allocated to Sales Order {A}')
        out = AF.ventiler([m], {'SI-1': facture({A: 2000, B: 1000})})
        self.assertEqual(sommes(out, 'cible_facture'), {A: Decimal(1000)})

    def test_source_globale_obsolete_ne_bloque_pas_facture_ventilable(self):
        out = AF.ventiler([mouvement(source=C)], {'SI-1': facture({A: 600, B: 400})})
        self.assertEqual(sommes(out, 'cible_facture'), {A: Decimal(540), B: Decimal(360)})
        self.assertTrue(all(r['source'] is None for r in out))

    def test_prix_facture_vs_commande_couverture_distincte_encaissement(self):
        out = AF.ventiler([mouvement(montant=300)], {'SI-1': facture({A: 100, B: 200}, {A: 120, B: 240})})
        a = next(r for r in out if r['cible_facture'] == A)
        self.assertEqual((a['montant'], a['montant_couvert']), (100, 120))
        out = AF.ventiler([mouvement(montant=75)], {'SI-1': facture({A: 100, B: 200}, {A: 120, B: 240}, status='Paid')})
        a = next(r for r in out if r['cible_facture'] == A)
        self.assertEqual((a['montant'], a['montant_couvert']), (25, 30))

    def test_facture_commande_unique_garde_montant_reel_historique(self):
        original = mouvement(montant=4504)
        out = AF.ventiler([original], {'SI-1': facture({A: 4503.5}, {A: 4600})})
        self.assertEqual(out, [original])

    def test_paiements_trimestres_distincts_ne_reconnaissent_pas_facture_deux_fois(self):
        rows = [mouvement(montant=400), mouvement(piece='PE-2', montant=600, jour='2026-04-01')]
        out = AF.ventiler(rows, {'SI-1': facture({A: 600, B: 400})})
        self.assertEqual(sommes(out, 'jour'), {'2026-03-31': Decimal(400), '2026-04-01': Decimal(600)})
        self.assertEqual(sommes(out, 'cible_facture'), {A: Decimal(600), B: Decimal(400)})

    def test_excedent_facture_conserve_hors_commande_sans_gonfler_prime(self):
        premier = mouvement(piece='PE-EXCEDENT', montant=1100, montant_piece=1100, jour='2026-01-01')
        suivant = mouvement(piece='PE-SUIVANT', montant=300, jour='2026-02-01')
        out = AF.ventiler([premier, suivant], {'SI-1': facture({A: 600, B: 400})})
        self.assertEqual(sommes(out, 'cible_facture'),
                         {A: Decimal(600), B: Decimal(400), AF.HORS_COMMANDE: Decimal(400)})
        self.assertEqual(sommes(out, 'piece'), {'PE-EXCEDENT': Decimal(1100), 'PE-SUIVANT': Decimal(300)})
        self.assertTrue(all(r['montant_couvert'] == 0 for r in out if r['cible_facture'] == AF.HORS_COMMANDE))

    def test_reglement_invalide_ou_sans_date_ne_consomme_pas_capacite(self):
        for kwargs in ({'jour': None}, {'client': 'AUTRE'}, {'devise': 'EUR'},
                       {'erreur_cycle': 'instrument_duplique'}, {'type': 'remboursement'}, {'type': 'dette_aramex'}):
            with self.subTest(kwargs=kwargs):
                mauvais = mouvement(**dict({'piece': 'PE-ECARTEE', 'montant': 500, 'jour': '2026-01-01'}, **kwargs))
                bon = mouvement(piece='PE-BON', montant=1000)
                out = AF.ventiler([mauvais, bon], {'SI-1': facture({A: 600, B: 400})})
                self.assertEqual(sum(r['montant'] for r in out if r.get('cible_facture')), 1000)
                self.assertEqual(len([r for r in out if r['piece'] == 'PE-ECARTEE']), 1)


class TestLecteurFactures(unittest.TestCase):
    def _totaux(self, documents, overrides=None):
        def all_(doctype, **kwargs):
            self.assertIn(doctype, ('Sales Order', 'Sales Invoice'))
            self.assertEqual(kwargs['filters']['docstatus'], 1)
            self.assertEqual(kwargs['fields'], ['name', 'grand_total', 'rounded_total', 'disable_rounded_total'])
            headers, _items, _taxes = documents(doctype, kwargs['filters']['name'][1])
            rows = []
            for name in kwargs['filters']['name'][1]:
                h = headers.get(name)
                if not h:
                    continue
                valeurs = (overrides or {}).get(name, {})
                if valeurs is None:
                    continue
                rows.append(frappe._dict(dict(name=name, grand_total=h.base_grand_total / (h.conversion_rate or 1),
                                               rounded_total=0, disable_rounded_total=1)))
                rows[-1].update(valeurs)
            return rows
        return all_

    def _documents(self, manque_origine=False):
        def entete(nom, total, net, taxe, **kw):
            return frappe._dict(dict(name=nom, customer='CLIENT', currency='TND', conversion_rate=1,
                                    base_grand_total=total, base_net_total=net,
                                    base_total_taxes_and_charges=taxe, is_return=0, **kw))
        def article(nom, parent, code, net, **kw):
            return frappe._dict(dict(name=nom, parent=parent, item_code=code, qty=1, stock_qty=1,
                                    conversion_factor=1, base_amount=net, base_net_amount=net, **kw))
        def taxe(montant, detail):
            return frappe._dict(charge_type='On Net Total', base_tax_amount_after_discount_amount=montant,
                                item_wise_tax_detail=json.dumps(detail))
        frais = frappe._dict(charge_type='Actual', base_tax_amount_after_discount_amount=1)
        si = ({'SI-1': entete('SI-1', 277, 250, 27)},
              {'SI-1': [article('SI-A', 'SI-1', 'ART-A', 100, sales_order=A, so_detail=None if manque_origine else 'SO-A'),
                        article('SI-B', 'SI-1', 'ART-B', 100, sales_order=B, so_detail='SO-B'),
                        article('SI-HORS', 'SI-1', 'ART-HORS', 50)]},
              {'SI-1': [taxe(26, {'ART-A': [19, 19], 'ART-B': [7, 7]}), frais]})
        so = ({A: entete(A, 120, 100, 20), B: entete(B, 107, 100, 7)},
              {A: [article('SO-A', A, 'ART-A', 100)], B: [article('SO-B', B, 'ART-B', 100)]},
              {A: [taxe(19, {'ART-A': [19, 19]}), frais], B: [taxe(7, {'ART-B': [7, 7]})]})
        return lambda doctype, names: deepcopy(si if doctype == 'Sales Invoice' else so)

    def test_tva_mixte_timbre_et_part_hors_commande_restent_dans_prorata(self):
        documents = self._documents()
        with patch('customization_app.dette_livree_lecture._documents', side_effect=documents), \
                patch.object(frappe, 'get_all', side_effect=self._totaux(documents)):
            f = AF.lire_factures(['SI-1'])['SI-1']
        self.assertEqual(f['erreurs'], [])
        self.assertEqual(sum(Decimal(str(v)) for v in f['poids'].values()), Decimal(277))
        self.assertEqual(f['poids'], {A: 119.431, B: 107.388, AF.HORS_COMMANDE: 50.181})
        self.assertEqual(f['couvertures'], {A: 120, B: 107})
        out = AF.ventiler([mouvement(montant=277)], {'SI-1': f})
        self.assertEqual(sum(r['montant'] for r in out), 277)

    def test_origine_absente_retrouvee_par_article_unique_dans_commande(self):
        documents = self._documents(True)
        with patch('customization_app.dette_livree_lecture._documents', side_effect=documents), \
                patch.object(frappe, 'get_all', side_effect=self._totaux(documents)):
            f = AF.lire_factures(['SI-1'])['SI-1']
        self.assertFalse(f['erreurs'])
        self.assertEqual(f['couvertures'], {A: 120, B: 107})

    def test_origine_explicitement_incoherente_ne_permet_pas_couverture_inventee(self):
        documents = self._documents()
        def incorrects(doctype, names):
            h, i, t = documents(doctype, names)
            if doctype == 'Sales Invoice':
                i['SI-1'][0].so_detail = 'LIGNE-ABSENTE'
            return h, i, t
        with patch('customization_app.dette_livree_lecture._documents', side_effect=incorrects), \
                patch.object(frappe, 'get_all', side_effect=self._totaux(documents)):
            f = AF.lire_factures(['SI-1'])['SI-1']
        self.assertTrue(f['erreurs'])
        out = AF.ventiler([mouvement(montant=277)], {'SI-1': f})
        self.assertFalse(any(r.get('cible_facture') for r in out))
        commandes = {A: {'customer': 'CLIENT', 'currency': 'TND'}, B: {'customer': 'CLIENT', 'currency': 'TND'}}
        out = REG.repartir(commandes, [mouvement(montant=277)], {'SI-1': f})
        self.assertTrue(all(not e['reglements'] for e in out.values()))
        self.assertTrue(all(any(d['code'] == 'facture_non_ventilable' for d in e['a_verifier']) for e in out.values()))

    def _documents_arrondis(self, conversion=1):
        commandes = {A: (100, 100.2), B: (100, 100.4), C: (50, 50.2), D: (50, 50.4)}
        def documents(doctype, names):
            headers, items, taxes = {}, {}, {}
            for name in names:
                if doctype == 'Sales Invoice':
                    sources = (A, B) if name == 'SI-1' else (C, D)
                    net = sum(commandes[c][0] for c in sources)
                    grand = net + .6
                else:
                    sources = (name,)
                    net, grand = commandes[name]
                headers[name] = frappe._dict(name=name, customer='CLIENT', currency='TND' if conversion == 1 else 'EUR',
                    conversion_rate=conversion, base_grand_total=grand * conversion,
                    base_net_total=net * conversion, base_total_taxes_and_charges=(grand-net)*conversion, is_return=0)
                items[name] = [frappe._dict(name=(name + ':' + c if doctype == 'Sales Invoice' else 'LIGNE-' + c),
                    parent=name, item_code='ARTICLE-' + c, qty=1, stock_qty=1, conversion_factor=1,
                    base_amount=commandes[c][0] * conversion, base_net_amount=commandes[c][0] * conversion,
                    sales_order=c if doctype == 'Sales Invoice' else None,
                    so_detail='LIGNE-' + c if doctype == 'Sales Invoice' else None) for c in sources]
                taxes[name] = [frappe._dict(charge_type='Actual', base_tax_amount_after_discount_amount=(grand-net)*conversion)]
            return headers, items, taxes
        arrondis = {name: {'disable_rounded_total': 0, 'rounded_total': montant}
                    for name, montant in {A: 100, B: 100, C: 50, D: 50, 'SI-1': 201, 'SI-2': 101}.items()}
        return documents, arrondis

    def test_deux_factures_arrondies_conservent_paiement_et_couvertures_exigibles(self):
        documents, arrondis = self._documents_arrondis()
        with patch('customization_app.dette_livree_lecture._documents', side_effect=documents), \
                patch.object(frappe, 'get_all', side_effect=self._totaux(documents, arrondis)) as lecture:
            factures = AF.lire_factures(['SI-1', 'SI-2'])
        self.assertEqual(lecture.call_count, 2)  # une lecture SO, une lecture SI, jamais par ligne
        self.assertEqual(factures['SI-1']['total'], 201)
        self.assertEqual(factures['SI-1']['poids'], {A: 100.5, B: 100.5})
        self.assertEqual(factures['SI-1']['couvertures'], {A: 100, B: 100})
        self.assertEqual(factures['SI-2']['total'], 101)
        rows = [mouvement(montant=201, montant_piece=302),
                mouvement(reference_name='SI-2', ligne='REF-2', montant=101, montant_piece=302)]
        out = AF.ventiler(rows, factures)
        self.assertEqual(sommes(out, 'reference_name'), {'SI-1': Decimal(201), 'SI-2': Decimal(101)})
        self.assertEqual(sum(r['montant_couvert'] for r in out), 300)
        self.assertTrue(all(not f['erreurs'] for f in factures.values()))

    def test_paiement_partiel_facture_arrondie_couvre_seulement_sa_fraction(self):
        documents, arrondis = self._documents_arrondis()
        with patch('customization_app.dette_livree_lecture._documents', side_effect=documents), \
                patch.object(frappe, 'get_all', side_effect=self._totaux(documents, arrondis)):
            factures = AF.lire_factures(['SI-1'])
        out = AF.ventiler([mouvement(montant=100.5)], factures)
        self.assertEqual(sommes(out, 'cible_facture'), {A: Decimal('50.25'), B: Decimal('50.25')})
        self.assertEqual([r['montant_couvert'] for r in out], [50, 50])

    def test_arrondi_desactive_ou_absent_conserve_total_non_arrondi(self):
        for disabled in (0, 1):
            with self.subTest(disabled=disabled):
                documents, arrondis = self._documents_arrondis()
                for valeurs in arrondis.values():
                    valeurs['disable_rounded_total'] = disabled
                    if not disabled:
                        valeurs['rounded_total'] = 0
                with patch('customization_app.dette_livree_lecture._documents', side_effect=documents), \
                        patch.object(frappe, 'get_all', side_effect=self._totaux(documents, arrondis)):
                    factures = AF.lire_factures(['SI-1'])
                self.assertEqual(factures['SI-1']['total'], 200.6)
                self.assertEqual(factures['SI-1']['couvertures'], {A: 100.2, B: 100.4})
                out = AF.ventiler([mouvement(montant=200.6)], factures)
                self.assertEqual(sum(r['montant'] for r in out), 200.6)
                self.assertAlmostEqual(sum(r['montant_couvert'] for r in out), 200.6)

    def test_exigible_en_devise_document_sans_deuxieme_conversion(self):
        documents, arrondis = self._documents_arrondis(conversion=3)
        with patch('customization_app.dette_livree_lecture._documents', side_effect=documents), \
                patch.object(frappe, 'get_all', side_effect=self._totaux(documents, arrondis)):
            factures = AF.lire_factures(['SI-1'])
        self.assertEqual(factures['SI-1']['total'], 201)
        self.assertEqual(factures['SI-1']['couvertures'], {A: 100, B: 100})
        out = AF.ventiler([mouvement(montant=201, devise='EUR')], factures)
        self.assertEqual(sum(r['montant'] for r in out), 201)
        self.assertEqual(sum(r['montant_couvert'] for r in out), 200)

    def test_exigible_introuvable_signale_sans_repli_silencieux(self):
        documents, arrondis = self._documents_arrondis()
        arrondis['SI-1'] = None
        with patch('customization_app.dette_livree_lecture._documents', side_effect=documents), \
                patch.object(frappe, 'get_all', side_effect=self._totaux(documents, arrondis)):
            f = AF.lire_factures(['SI-1'])['SI-1']
        self.assertIn('Montant exigible de facture introuvable.', f['erreurs'])
        self.assertEqual(f['poids'], {})


class TestIntegrationReglementsFactures(unittest.TestCase):
    def test_ligne_sql_dupliquee_dedoublonnee_avant_ventilation(self):
        commandes = {A: {'customer': 'CLIENT', 'currency': 'TND'}, B: {'customer': 'CLIENT', 'currency': 'TND'}}
        m = mouvement()
        out = REG.repartir(commandes, [m, deepcopy(m)], {'SI-1': facture({A: 600, B: 300})})
        self.assertEqual(sum(p['montant'] for e in out.values() for p in e['reglements']), 900)
        self.assertTrue(all(e['reglements'] for e in out.values()))

    def test_piece_surallouee_ne_consomme_pas_facture_du_paiement_valide(self):
        commandes = {A: {'customer': 'CLIENT', 'currency': 'TND'}, B: {'customer': 'CLIENT', 'currency': 'TND'}}
        mauvais = [mouvement(piece='PE-EXCES', ligne='R1', montant=600, montant_piece=900, jour='2026-01-01'),
                   mouvement(piece='PE-EXCES', ligne='R2', montant=400, montant_piece=900, jour='2026-01-01')]
        bon = mouvement(piece='PE-BON', montant=300, montant_piece=300)
        out = REG.repartir(commandes, mauvais + [bon], {'SI-1': facture({A: 600, B: 400})})
        self.assertEqual(sum(p['montant'] for e in out.values() for p in e['reglements']), 300)
        self.assertTrue(all(any(d['code'] == 'affectations_excessives' for d in e['a_verifier']) for e in out.values()))
        self.assertTrue(all(not e['reconnaissance_bloquee'] for e in out.values()))

