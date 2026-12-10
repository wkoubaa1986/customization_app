import json
from unittest import TestCase

import frappe
from frappe.utils import getdate

from customization_app import accord_commande as A, credit_facture as F
from customization_app.badge_compte_pro import montant_en_attente_facture
from customization_app.patches import profils_initiaux_historique as initial


class TestPremierParametrage(TestCase):
    config = {"groupes": {"Compte Pro": {"profil_paiement": "livraison_7"}},
              "accords": {"FM": {"profil_paiement": "facture_15_30", "accorde_le": "2026-12-10"}}}

    def commande(self, client, **champs):
        commande = frappe._dict(customer=client, transaction_date="2025-01-08", payment_terms_template="Dette")
        commande.update(champs)
        return commande

    def test_premier_accord_anterieur_a_la_saisie_puis_fige(self):
        commande = self.commande("FM", **{A.FIGE: '{"groupe_avant_grille":true,"jours_dette":30}'})
        accord = initial.accord_initial(commande, self.config, "Compte Pro", False)
        self.assertEqual((accord["profil_paiement"], accord["accord"]), ("facture_15_30", True))
        commande[A.FIGE] = json.dumps(accord)
        self.assertEqual(initial.accord_initial(commande, {}, "Individuel", False), accord)
        for groupe, profil in [("Compte Pro", "livraison_7"), ("Individuel", "comptant")]:
            self.assertEqual(initial.accord_initial(self.commande("C"), self.config, groupe, False)["profil_paiement"], profil)

    def test_priorite_du_choix_vendeur_et_du_contre_remboursement(self):
        vente = self.commande("FM", **{A.CHAMP: "Paiement à 7 jours après livraison"})
        accord = initial.accord_initial(vente, self.config, "Compte Pro", False)
        self.assertEqual((accord["profil_paiement"], accord["accord_commande"]), ("livraison_7", True))
        self.assertTrue(initial.accord_initial(vente, self.config, "Compte Pro", True)["aramex"])

    def test_facture_groupee_autonome_mixte_et_echeance_explicite(self):
        f = frappe._dict(customer="FM", posting_date="2026-07-31", due_date="2026-07-31", payment_terms_template="Dette")
        accords = {"A": {"profil_paiement":"facture_15_30"}, "B": {"profil_paiement":"facture_15_30"},
                   "C": {"profil_paiement":"livraison_7"}, "D": {"aramex":True}}
        for commandes, attendu in [(["A","B"], "facture_15_30"), ([], "facture_15_30"), (["A","C"], None), (["A","D"], None)]:
            self.assertEqual(initial.profil_sur_facture(f, commandes, accords, self.config, "Compte Pro"), attendu)
        f[F.PROFIL_INITIAL] = "facture_15_30"
        suivi = F.facture_pour_suivi(f)
        self.assertEqual((getdate(suivi.due_date), f.due_date), (getdate("2026-08-30"), "2026-07-31"))
        f.payment_terms_template = F.MODELES_FACTURE["facture_60"]
        self.assertIsNone(initial.profil_sur_facture(f, ["A","B"], accords, self.config, "Compte Pro"))
        self.assertIs(F.facture_pour_suivi(f), f)

    def test_bl_en_attente_de_facture_sans_echeance_inventee(self):
        vente = {"pourcentage_facture": 0}
        ventilation = {"livraisons": [dict(montant=50, bl="BL-1", jour="2026-12-03"),
                                      dict(montant=15, bl=None, jour=None)]}
        def mensualise(jour):
            return {"type_profil": "facture"}
        self.assertEqual(montant_en_attente_facture(vente, ventilation, mensualise), 50)
        for taux in (None, 20, 100):
            self.assertEqual(montant_en_attente_facture({"pourcentage_facture": taux}, ventilation, mensualise), 0)
        self.assertEqual(montant_en_attente_facture(vente, ventilation, lambda _: {"type_profil": "simple"}), 0)
        self.assertEqual(montant_en_attente_facture(vente, dict(ventilation, anomalies=["BL incertain"]), mensualise), 0)
