import unittest
from decimal import Decimal
from unittest.mock import patch
import frappe
from customization_app import plafonds_b2b as P, plafond_commandes as C, plafond_ristourne as R

class TestCalculPlafonds(unittest.TestCase):
    def ligne(self, groupe='Compte Pro', a=1800, b=3600, dette=0, manuel=None, inconnu=0):
        return P.calculer_ligne({'name':'C','customer_group':groupe},a,b,60 if groupe=='Compte Pro' else 15,{'livree':dette,'a_rapprocher':inconnu},manuel)
    def test_arrondis_et_zeros(self):
        for p in (500,300,200):
            self.assertEqual(P.arrondir_plafond(0,p),0)
            self.assertEqual(P.arrondir_plafond(p,p),p)
            self.assertEqual(P.arrondir_plafond(Decimal(str(p)) + Decimal('.001'),p),2*p)
        self.assertEqual(P.arrondir_plafond(1200,500),1500)
    def test_moyenne_la_plus_elevee(self):
        for enc90, enc180 in ((5700, 9000), (4500, 11400)):
            with self.subTest(enc90=enc90, enc180=enc180):
                ligne = self.ligne(a=enc90, b=enc180)
                self.assertEqual(ligne['base_mensuelle'], 1900)
                self.assertEqual(ligne['plafond_brut'], 3800)
                self.assertEqual(ligne['plafond_calcule'], 4000)
    def test_groupes(self):
        self.assertEqual(self.ligne('Quincaillerie')['plafond_calcule'],300)
        self.assertEqual(self.ligne('Technicien')['plafond_calcule'],400)
        self.assertEqual(self.ligne('Pro Grand Rayon')['plafond_calcule'],400)
    def test_manual_zero_et_reprise_auto(self):
        self.assertEqual(self.ligne(manuel={'manuel_actif':1,'plafond_manuel':0})['plafond_effectif'],0)
        self.assertEqual(self.ligne(manuel={'manuel_actif':0,'plafond_manuel':0})['plafond_effectif'],1500)
        self.assertEqual(self.ligne(manuel={'manuel_actif':1,'plafond_manuel':123.456})['plafond_effectif'],123.456)
    def test_100_pourcent_et_reactivation(self):
        self.assertFalse(self.ligne(dette=1499.999)['ristourne_suspendue'])
        self.assertTrue(self.ligne(dette=1500)['ristourne_suspendue'])
        self.assertTrue(self.ligne(dette=1500.001)['depasse'])
        self.assertEqual(self.ligne(dette=1499)['marge'],1)
    def test_aucun_historique_ou_remboursements(self):
        self.assertEqual(self.ligne(a=0,b=0)['plafond_calcule'],0)
        self.assertFalse(self.ligne(a=0,b=0)['ristourne_suspendue'])
        self.assertTrue(self.ligne(a=0,b=0,dette=.001)['ristourne_suspendue'])
        self.assertEqual(self.ligne(a=-50,b=6000)['plafond_calcule'],2000)
    def test_inconnu_visible_pas_faux_blocage(self):
        l=self.ligne(inconnu=20,dette=300)
        self.assertEqual(l['etat'],'a_rapprocher');self.assertFalse(l['ristourne_suspendue'])
    def test_invalides(self):
        for x in ('NaN','Infinity',-1,'erreur'):
            with self.assertRaises(ValueError):P.arrondir_plafond(x,500)
    def test_seul_livre_consomme(self):
        l=P.calculer_ligne({'name':'C','customer_group':'Compte Pro'},1800,3600,60,{'livree':100,'non_livree':10000,'a_rapprocher':50,'total':10150})
        self.assertEqual(l['marge'],1400);self.assertFalse(l['ristourne_suspendue'])

    def test_reliquat_commande_livree_consomme_plafond_une_seule_fois(self):
        v={'total':2083.362,'livree':2083.362,'livree_non_datee':34.72,'non_livree':0,'a_rapprocher':0}
        l=P.calculer_ligne({'name':'C','customer_group':'Compte Pro'},1800,3600,30,v,
                          {'manuel_actif':1,'plafond_manuel':7500})
        self.assertEqual(l['dette_livree'],2083.362)
        self.assertEqual(l['dette_livree_non_datee'],34.72)
        self.assertEqual(l['marge'],5416.638)
        self.assertEqual(l['a_rapprocher'],0)
        self.assertTrue(l['calcul_fiable'])
        self.assertEqual(C.instruction_commande(l)['dette_livree_non_datee'],34.72)

class TestInstructions(unittest.TestCase):
    def etat(self,dette=100,cap=500):
        return {'client':'C','groupe':'Compte Pro','dette_livree':dette,'plafond_effectif':cap,'ristourne_suspendue':dette>0 and dette>=cap,'marge':max(0,cap-dette)}
    def test_projection_separee(self):
        e=self.etat();r=C.instruction_commande(e,450)
        self.assertEqual((r['dette_livree'],r['encours_si_livree_a_credit'],r['depassement_si_livree_a_credit']),(100,550,50))
        self.assertIn('si elle était entièrement livrée à crédit',r['instruction']);self.assertFalse(r['ristourne_suspendue'])
        self.assertEqual(e['dette_livree'],100)
    def test_depassement_reel(self):
        r=C.instruction_commande(self.etat(600),200)
        self.assertEqual(r['depassement_actuel'],100);self.assertIn('Ristourne suspendue',r['instruction'])
    def test_zero_sans_dette(self):
        r=C.instruction_commande(self.etat(0,0),100)
        self.assertFalse(r['ristourne_suspendue']);self.assertEqual(r['depassement_si_livree_a_credit'],100)
    def test_non_b2b(self):self.assertFalse(C.instruction_commande(None,500)['concerne'])
    def test_invalide(self):
        with self.assertRaises(ValueError):C.instruction_commande(self.etat(),'NaN')
    def test_pas_de_donnees_encaissements_exposees(self):
        e=dict(self.etat(),encaissements_90=9000,encaissements_180=19000)
        r=C.instruction_commande(e,100)
        self.assertNotIn('encaissements_90',r);self.assertNotIn('encaissements_180',r)

class TestSuspensionRistourne(unittest.TestCase):
    def doc(self,**kw):
        from types import SimpleNamespace
        d=frappe._dict(doctype='Sales Order',customer='C',docstatus=0,custom_appliquer_ristourne='Oui',discount_amount=30)
        d.update(kw)
        d.get_doc_before_save=lambda:None
        return d
    def test_non_est_reellement_non(self):
        for v in ('Non','0',0,False,None):self.assertFalse(R.applique(v))
        for v in ('Oui',1,True,'1'):self.assertTrue(R.applique(v))
    def test_bloque_appli_mais_pas_commande_sans_ristourne(self):
        with patch.object(P,'etat_client',return_value={'ristourne_suspendue':True,'dette_livree':500,'plafond_effectif':500}):
            with self.assertRaises(frappe.ValidationError):R.verifier_commande(self.doc())
            R.verifier_commande(self.doc(custom_appliquer_ristourne='Non',discount_amount=0))
    def test_soumission_docstatus_un_est_controlee(self):
        with patch.object(P,'etat_client',return_value={'ristourne_suspendue':True,'dette_livree':500,'plafond_effectif':500}):
            with self.assertRaises(frappe.ValidationError):R.verifier_commande(self.doc(docstatus=1))
    def test_doc_deja_valide_preserve(self):
        d=self.doc(docstatus=1);d.get_doc_before_save=lambda:frappe._dict(docstatus=1)
        with patch.object(P,'etat_client',side_effect=AssertionError('historique relu')):R.verifier_commande(d)
    def test_decocher_ne_convertit_pas_remise_automatique(self):
        d=self.doc(custom_appliquer_ristourne='Non',custom_ristourne_applied_amount=0)
        d.get_doc_before_save=lambda:frappe._dict(docstatus=0,customer='C',custom_appliquer_ristourne='Oui',custom_ristourne_applied_amount=30,discount_amount=30)
        with patch.object(P,'etat_client',return_value={'ristourne_suspendue':True,'dette_livree':500,'plafond_effectif':500}):
            with self.assertRaises(frappe.ValidationError):R.verifier_commande(d)
    def test_remise_manuelle_independante_preservee(self):
        with patch.object(P,'etat_client',side_effect=AssertionError('ristourne verifiee sans choix')):
            d=self.doc(custom_appliquer_ristourne='Non',discount_amount=15);R.verifier_commande(d)
            self.assertEqual(d.discount_amount,15)
    def test_cagnotte_preservee_et_reactivation(self):
        original={'available_to_date':80,'used_so_far':20,'allowed_to_date':100,'note_html':'note'}
        with patch.object(P,'etat_client',return_value={'ristourne_suspendue':True,'dette_livree':500,'plafond_effectif':500}):
            r=R.limiter_disponibilite('C',original)
        self.assertEqual((r['available_to_date'],r['available_before_credit_limit'],r['used_so_far']),(0,80,20))
        self.assertEqual(original['available_to_date'],80)
        with patch.object(P,'etat_client',return_value={'ristourne_suspendue':False,'dette_livree':499,'plafond_effectif':500}):
            self.assertEqual(R.limiter_disponibilite('C',original)['available_to_date'],80)
    def test_erreur_n_autorise_pas_ristourne(self):
        with patch.object(P,'etat_client',side_effect=RuntimeError('lecture indisponible')):
            with self.assertRaises(RuntimeError):R.verifier_commande(self.doc())
    def test_submit_core_non_ne_consomme_pas_remise_manuelle(self):
        from booking_ristourne import sales_order as S
        with patch.object(S,'_find_active_n1',side_effect=AssertionError('aucune consommation')):
            self.assertEqual(S._submit_core(self.doc(custom_appliquer_ristourne='Non'))['status'],'SKIPPED')

class TestSitePlafonds(unittest.TestCase):
    def setUp(self):
        if not frappe.db.exists('DocType',P.DT):self.skipTest('Plafonds non installés')
        self.user=frappe.session.user
        frappe.set_user('Administrator')
        self.nb_reglages=frappe.db.count(P.DT)
        frappe.db.savepoint('plafonds_recette')
    def tearDown(self):
        if hasattr(self,'user'):
            frappe.db.rollback(save_point='plafonds_recette')
            frappe.set_user(self.user)
            for k in list(frappe.flags):
                if k.startswith('_plafonds_b2b_'):frappe.flags.pop(k,None)
    def test_manuel_zero_concurrence_retour_auto(self):
        lignes=P.tableau()['lignes']
        l=next(x for x in lignes if x['plafond_calcule']>0 and not x['manuel_modifie_le'])
        zero=P.enregistrer_manuel(l['client'],1,0,modifie_le='',remarque='test transaction annulée')
        self.assertTrue(zero['manuel_actif']);self.assertEqual(zero['plafond_effectif'],0)
        with self.assertRaises(frappe.TimestampMismatchError):P.enregistrer_manuel(l['client'],1,500,modifie_le='')
        auto=P.enregistrer_manuel(l['client'],0,0,modifie_le=zero['manuel_modifie_le'])
        self.assertFalse(auto['manuel_actif']);self.assertEqual(auto['plafond_effectif'],l['plafond_calcule'])
    def test_api_reservee_et_montants_invalides(self):
        l=P.tableau()['lignes'][0]
        for montant in (-1,'NaN','Infinity','erreur'):
            with self.assertRaises(frappe.ValidationError):P.enregistrer_manuel(l['client'],1,montant,modifie_le=l['manuel_modifie_le'])
        frappe.set_user('Guest')
        with self.assertRaises(frappe.PermissionError):P.tableau()
        with self.assertRaises(frappe.PermissionError):P.enregistrer_manuel(l['client'],1,500)
        with self.assertRaises(frappe.PermissionError):C.etat_commande(l['client'],50)
    def test_conservation_et_paliers_site(self):
        d=P.tableau();self.assertTrue(d['lignes'])
        for l in d['lignes']:
            self.assertEqual(Decimal(str(l['plafond_calcule']))%Decimal(str(l['palier'])),0)
            self.assertAlmostEqual(l['solde_comptable'],l['dette_livree']+l['dette_non_livree']+l['a_rapprocher'],places=3)
            if l['plafond_brut']==0:self.assertEqual(l['plafond_calcule'],0)
        self.assertEqual(frappe.db.count(P.DT),self.nb_reglages)

class TestEncaissements(unittest.TestCase):
    def test_cash_banque_remboursement_et_absence_de_double_depot(self):
        def row(name,kind='Receive',account='cash',amount=100,day='2026-12-01',**kw):
            d=frappe._dict(name=name,party='C',posting_date=day,payment_type=kind,paid_to=account,paid_from=account,
                          mode_of_payment='Espèces',base_received_amount=amount,base_paid_amount=amount,
                          custom_impaye_origine=None,reference_no=None)
            d.update(kw);return d
        rows=[row('recu'),row('rembourse','Pay',amount=20),row('ancien',amount=200,day='2026-07-01'),
              row('dette',account='Dettes - A&S',amount=900),row('papier',account='Chèques - A&S',amount=500),
              row('depot','Internal Transfer',account='banque',paid_from='cash'),
              row('regul','Internal Transfer',account='banque',paid_from='Chèques sans provision - A&S',amount=50,custom_impaye_origine='origine')]
        def all_(dt,**kw):
            if dt=='Account':return [frappe._dict(name='cash',account_type='Cash'),frappe._dict(name='banque',account_type='Bank')]
            if dt=='Bank Account':return ['banque']
            if dt=='Payment Entry':return [frappe._dict(name='origine',party='C',paid_to='Chèques sans provision - A&S')]
            raise AssertionError(dt)
        with patch.object(frappe,'get_all',side_effect=all_),patch.object(frappe.db,'sql',return_value=rows):
            valeurs=P._encaissements({'C'},'2026-12-08')['C']
        self.assertEqual(valeurs,[Decimal(130),Decimal(330)])
