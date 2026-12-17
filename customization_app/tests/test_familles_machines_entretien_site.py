"""Recette des n° 97, 99 et 101 sur le DEV uniquement, dans la transaction annulée des tests de nuit."""
from datetime import datetime
import json
from unittest.mock import patch

import frappe
from frappe.utils import getdate

from customization_app import relances_config as RC
from customization_app.Maintenance import appareils as AP, choix_entretien as B, update_schedule as U
from customization_app.patches import familles_machines_entretien as migration
from customization_app.tests import test_nuit_lots_4_5_site as nuit

JOUR = getdate("2026-12-17")
FONTAINE = "FF-5-75GPD"
SERVICE = "M-E-OD"
LIVREES = AP.livrees


class TestFamillesSite(nuit._SansTrace):
    def setUp(self):
        if getattr(frappe.local, "site", None) != "mysite.localhost":
            self.skipTest("Recette réservée au DEV local.")
        super().setUp()

    def vente(self, client, commande, items=SERVICE):
        return frappe._dict(customer=client, sales_order=commande, delivery_date=JOUR, items=items,
                            quantites_livrees={SERVICE: 1})

    def test_trois_commandes_sans_choix(self):
        for numero in ("04180", "01834", "04711"):
            with self.subTest(numero=numero):
                commande = "SAL-ORD-2026-" + numero
                so = frappe.get_doc("Sales Order", commande)
                vente = self.vente(so.customer, commande, ",,".join(i.item_code for i in so.items))
                avant = self.photo([so.customer])
                self.assertEqual(U.update_maintenance_schedule(vente), "controle")
                self.assertEqual(vente.custom_suivi_entretien, AP.CONTROLE)
                self.assertEqual(self.photo([so.customer]), avant)
                self.assertEqual(U.update_maintenance_schedule(vente), "controle")
                self.assertEqual(self.photo([so.customer]), avant)

    def test_bureau_sur_commande_livree(self):
        # La machine type de cette ancienne commande n’est pas une machine vendue.
        # Rouvrir dans le savepoint uniquement la visite portée par cette commande.
        commande = "SAL-ORD-2026-01834"
        so = frappe.get_doc("Sales Order", commande)
        frappe.db.sql("""update `tabMaintenance Schedule Detail` set actual_date=null, custom_sales_order=null,
                         completion_status='Pending' where custom_sales_order=%s""", (commande,))
        vente = self.vente(so.customer, commande)
        vente.delivery_date = so.delivery_date
        self.assertEqual(U.update_maintenance_schedule(vente), "controle")
        with patch.object(U, "debut_suivi", return_value=datetime(2026, 1, 1)), patch.object(AP, "livrees", LIVREES):
            ligne, = B.proposer(commande)
            fontaine, nouveau = ligne["options"]
            self.assertEqual(fontaine["code"], "FF-5-Mini-75GPD")
            self.assertIsNone(nouveau["ms"])
            choix = {SERVICE: [[fontaine["ms"], fontaine["code"]]]}
            self.assertEqual(B.enregistrer(commande, choix), AP.SOLDE)
        self.assertEqual(self.premiere(fontaine["ms"], fontaine["code"]).custom_sales_order, commande)
        self.assertEqual(self.commentaires("Sales Order", commande, "Appareils choisis au bureau"), 1)

    def test_bureau_cree_une_seule_machine_type(self):
        commande = "SAL-ORD-2026-04180"
        so = frappe.get_doc("Sales Order", commande)
        frappe.db.sql("""update `tabMaintenance Schedule Detail` set actual_date=null, custom_sales_order=null,
                         completion_status='Pending' where custom_sales_order=%s""", (commande,))
        avant = self.photo([so.customer])[0]
        vente = self.vente(so.customer, commande)
        vente.delivery_date = so.delivery_date
        self.assertEqual(U.update_maintenance_schedule(vente), "controle")
        code = RC.famille("RO_DOM", self.fams)["article_type"]
        with patch.object(U, "debut_suivi", return_value=datetime(2026, 1, 1)), patch.object(AP, "livrees", LIVREES):
            self.assertEqual(B.enregistrer(commande, {SERVICE: [[None, code]]}), AP.SOLDE)
        so.reload()
        (ms, article), = json.loads(so.custom_appareils_entretien)[SERVICE]
        self.assertEqual(article, code)
        self.assertEqual(self.premiere(ms, code).custom_sales_order, commande)
        self.assertEqual(len(self.photo([so.customer])[0]), len(avant) + 1)
        self.assertEqual(U.traiter_commande(dict(vente, livraison_creee_le=datetime(2026, 12, 17)), self.cfg,
                                            self.fams, {}, activation=datetime(2026, 1, 1)), (False, "rien"))
        self.assertEqual(len(self.photo([so.customer])[0]), len(avant) + 1)

    def test_technicien_choisit_la_fontaine_puis_automatisme_sur_osmoseur(self):
        client = self.client()
        pose, choix, auto = self.commandes(3)
        ms = self.echeancier(client, "2026-02-01", [FONTAINE, nuit.OSMOSEUR], pose)
        so = frappe.get_doc("Sales Order", choix)
        so.customer = client
        so.set("items", [dict(item_code=SERVICE, qty=1)])
        AP.memoriser(so, {SERVICE: [[ms.name, FONTAINE]]}, JOUR)
        vente = self.vente(client, choix)
        vente.custom_appareils_entretien = so.custom_appareils_entretien
        self.assertEqual(U.update_maintenance_schedule(vente), "update")
        self.assertEqual(self.premiere(ms.name, FONTAINE).custom_sales_order, choix)
        self.assertFalse(self.premiere(ms.name, nuit.OSMOSEUR).actual_date)
        self.assertEqual(U.update_maintenance_schedule(self.vente(client, auto)), "update")
        self.assertEqual(self.premiere(ms.name, nuit.OSMOSEUR).custom_sales_order, auto)

    def test_sans_machine_avec_ou_sans_accord(self):
        oui, non = self.client(), self.client("Non")
        a, b, c = self.commandes(3)
        self.assertEqual(U.update_maintenance_schedule(self.vente(oui, a)), "guess")
        cfg = dict(self.cfg, echeancier_non_avec_entretien=0)
        self.assertEqual(U.update_maintenance_schedule(self.vente(non, b), cfg), "skip")
        self.assertFalse(self.ms_de(b))
        cfg["echeancier_non_avec_entretien"] = 1
        self.assertEqual(U.update_maintenance_schedule(self.vente(non, c), cfg), "guess")
        self.assertEqual(frappe.db.get_value("Customer", non, "custom_intéressé_par_le_service_entretien"), "Non")

    def test_patch_rejouable_et_ventes(self):
        client = self.client()
        a, b = self.commandes(2)
        migration.execute()
        cfg = RC.config()
        self.assertEqual((cfg["nb_visites"], cfg["periodicite_defaut"]),
                         (self.cfg["nb_visites"], self.cfg["periodicite_defaut"]))
        self.assertTrue(set(migration.PIECES).issubset(cfg["pieces_indiquant_une_machine_liste"]))
        self.assertIn(migration.GROUPE, RC.famille("ADOUCISSEUR", cfg["familles"])["groupes_machines"])
        avant = frappe.db.get_singles_dict(RC.DOCTYPE)
        migration.execute()
        self.assertEqual(frappe.db.get_singles_dict(RC.DOCTYPE), avant)
        self.assertEqual(U.traiter_commande(self.vente(client, a, "B-P-F"), cfg, cfg["familles"], {}),
                         (False, "pieces"))
        devinee = self.ms_de(a)
        code_type = RC.famille("FONTAINE", cfg["familles"])["article_type"]
        self.assertEqual(frappe.db.get_value("Maintenance Schedule Item", {"parent": devinee}, "item_code"), code_type)
        self.verifier_achat_sans_visite(devinee, a)
        code = "Ad-FRP-1465-100L-R6"
        self.assertTrue(U.create_maintenance_for_machines(self.vente(client, b, code)))
        self.assertEqual(frappe.db.get_value("Maintenance Schedule Item", {"parent": self.ms_de(b)}, "item_code"), code)
        for piece in migration.PIECES:
            self.assertEqual(frappe.db.get_value("Item", piece, "item_group"), "Fontaines")

    def test_remplacement_de_la_fontaine_devinee_et_rachat(self):
        client = self.client()
        a, b, c = self.commandes(3, sans_famille="FONTAINE")
        # L’origine doit effectivement contenir la pièce pour tester le retrait de la devinette.
        ligne = frappe.db.get_value("Sales Order Item", {"parent": a}, "name")
        frappe.db.set_value("Sales Order Item", ligne, "item_code", "B-P-F", update_modified=False)
        vente = self.vente(client, a, "B-P-F")
        vente.delivery_date = getdate("2026-07-01")
        self.assertEqual(U.traiter_commande(vente, self.cfg, self.fams, {}), (False, "pieces"))
        devinee = self.ms_de(a)
        self.assertTrue(U.traiter_commande(self.vente(client, b, FONTAINE), self.cfg, self.fams, {})[0])
        self.assertEqual(frappe.db.get_value("Maintenance Schedule", devinee, "docstatus"), 2)
        self.assertEqual(U.traiter_commande(self.vente(client, c, "B-P-F"), self.cfg, self.fams, {}), (False, "pieces"))
        self.assertFalse(self.ms_de(c))
        self.verifier_achat_sans_visite(self.ms_de(b), c)

    def test_ancienne_piece_compte_toujours_comme_fontaine(self):
        nom = "MAT-MSH-2026-01289"
        client = frappe.db.get_value("Maintenance Schedule", nom, "customer")
        avant = self.photo([client])
        vente = self.vente(client, self.commandes(1)[0], "B-P-F")
        self.assertEqual(U.traiter_commande(vente, self.cfg, self.fams, {}), (False, "pieces"))
        self.assertEqual(self.photo([client]), avant)
        self.verifier_achat_sans_visite(nom, vente.sales_order)

    def test_piece_pour_un_non_et_changement_du_reglage_de_relance(self):
        cfg = dict(self.cfg, relancer_non_interesses=0, echeancier_non_avec_entretien=0)
        actif = dict(cfg, relancer_non_interesses=1)
        client = self.client("Non", sms="Oui", sauf=RC.clients_exclus_relance(actif))
        achat, rachat = self.commandes(2)
        stats = {}
        vente = self.vente(client, achat, "B-P-F")
        self.assertEqual(U.traiter_commande(vente, cfg, self.fams, {}, stats=stats), (False, "pieces"))
        ms = self.ms_de(achat)
        self.assertEqual(frappe.db.get_value("Maintenance Schedule Item", {"parent": ms}, "item_code"), "FF-5-Mini-75GPD")
        self.assertEqual(frappe.db.get_value("Maintenance Schedule", ms, ["docstatus", "customer"]), (1, client))
        self.verifier_achat_sans_visite(ms, achat)
        self.assertEqual(self.commentaires("Maintenance Schedule", ms, "ni SMS ni appel"), 1)
        self.assertEqual(frappe.db.get_value("Customer", client, "custom_intéressé_par_le_service_entretien"), "Non")
        self.assertIn(client, RC.clients_exclus_relance(cfg))
        self.assertNotIn(client, RC.clients_exclus_relance(actif))
        avant = self.photo([client])
        self.assertEqual(U.traiter_commande(self.vente(client, rachat, "RI-C-F"), actif, self.fams, {},
                                            stats=stats), (False, "pieces"))
        self.verifier_achat_sans_visite(ms, rachat)
        self.assertEqual(self.photo([client]), avant)
        self.assertEqual(stats, {"devines_non_interesses": 1, "pieces_achetees": 2})

    def test_piece_client_exclu_ou_annulation(self):
        clients = [self.client("Non", b2b=True), "PASSAGER", self.client("Non")]
        for client, so in zip(clients, self.commandes(3)):
            avant = self.photo([client])
            annule_le = JOUR if client == clients[-1] else None
            cree, r = U.traiter_commande(self.vente(client, so, "B-P-F"), self.cfg, self.fams, {}, annule_le=annule_le)
            self.assertFalse(cree)
            self.assertIn(r, ("rien", "skip"))
            self.assertEqual(self.photo([client]), avant)

    def test_f8_osmoseur_solde_et_fontaine_devinee(self):
        client = self.client()
        pose, commande = self.commandes(2, sans_famille="FONTAINE")
        osmoseur = self.echeancier(client, "2026-02-01", [nuit.OSMOSEUR], pose)
        vente = self.vente(client, commande, "M-E-OD,,B-P-F")
        self.assertEqual(U.traiter_commande(vente, self.cfg, self.fams, {}), (False, "update"))
        self.assertEqual(frappe.db.get_value("Sales Order", commande, "custom_suivi_entretien"), AP.SOLDE)
        self.assertEqual(self.premiere(osmoseur.name, nuit.OSMOSEUR).custom_sales_order, commande)
        ms = self.ms_de(commande)
        self.assertEqual(frappe.db.get_value("Maintenance Schedule Item", {"parent": ms}, "item_code"), "FF-5-Mini-75GPD")
        self.assertFalse(self.premiere(ms, "FF-5-Mini-75GPD").actual_date)
        self.assertTrue(frappe.db.exists("Maintenance Schedule Detail", {"parent": ms,
            "custom_pieces_achetees": ["like", "% · " + commande + " · " + AP.PIECES + "%"]}))
        self.assertEqual(len(self.photo([client])[0]), 2)

    def test_f9_fontaine_devinee_puis_choix_du_bureau(self):
        client = self.client()
        commande, = self.commandes(1, sans_famille="FONTAINE")
        vente = self.vente(client, commande, "M-E-OD,,B-P-F")
        stats = {}
        for _ in range(2):
            self.assertEqual(U.traiter_commande(vente, self.cfg, self.fams, {}, stats=stats), (False, "controle"))
        self.assertEqual(stats, {"pieces_achetees": 1, "entretiens_a_controler": 1})
        ms = self.ms_de(commande)
        fiches, visites, _ = self.photo([client])
        self.assertEqual(list(fiches), [(ms, 1)])
        self.assertFalse(visites)
        so = frappe.get_doc("Sales Order", commande)
        self.assertEqual(so.custom_suivi_entretien, AP.CONTROLE)
        # La commande empruntée fournit le lien. Présenter au bureau la même livraison simulée.
        so.customer, so.delivery_date = client, JOUR
        so.set("items", [dict(item_code=code, qty=1) for code in (SERVICE, "B-P-F")])
        vente.livraison_creee_le = JOUR
        get_doc = frappe.get_doc

        def lire(*args, **kwargs):
            return so if args == ("Sales Order", commande) else get_doc(*args, **kwargs)

        with patch.object(frappe, "get_doc", side_effect=lire), patch.object(U, "debut_suivi", return_value=JOUR), \
                patch.object(U, "commandes_a_traiter", return_value=[vente]):
            ligne, = B.proposer(commande)
            fontaine, nouveau = ligne["options"]
            self.assertEqual((fontaine["ms"], fontaine["code"]), (ms, "FF-5-Mini-75GPD"))
            self.assertEqual((nouveau["ms"], nouveau["code"]), (None, RC.famille("RO_DOM", self.fams)["article_type"]))
            self.assertEqual(B.enregistrer(commande, {SERVICE: [[ms, fontaine["code"]]]}), AP.SOLDE)
        visite = self.premiere(ms, fontaine["code"])
        self.assertEqual(visite.custom_sales_order, commande)
        trace = frappe.db.get_value("Maintenance Schedule Detail", visite.name, "custom_pieces_achetees")
        self.assertEqual(trace.count(AP.PIECES), 1)
