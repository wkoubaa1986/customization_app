"""Passage de nuit et regroupement, sans site, avec documents en mémoire."""
from copy import deepcopy
from datetime import date
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import annulation_commande as annulation
from customization_app import relances_config as RC
from customization_app.Maintenance import accessoires as A
from customization_app.Maintenance import choix_entretien as B
from customization_app.Maintenance import echeancier_hooks as H
from customization_app.Maintenance import relance_maintenance_sms as SMS
from customization_app.Maintenance import update_schedule as U
from customization_app.patches import regrouper_uv_osmoseur as P

RO, UV, PF = "AP-5", A.UV, "P-F-10'-O"
PORTE_FILTRE = "P-F-T-10'-T-SC"
GROUPES = {RO: "RO flux direct", UV: "Filtres UV", PF: "Porte-filtres", "F-UV-25w": "Filtres UV",
           PORTE_FILTRE: "Porte-filtres", "M-E-OD": "Main d’œuvre", "M-E-OC": "Main d’œuvre", "L-UV-6w": "Accessoires UV"}
FAMS = RC.familles()
CFG = dict(familles=FAMS, delai_sms2_jours=7, jours_entre_deux_appels=60, groupes_b2b_liste=[], visites_ajoutees=2,
           delai_apres_sms2_jours=2, jours_apres_intervention=160)
JOUR = date(2026, 12, 17)


def article(code, cache=None):
    return frappe._dict(item_code=code, item_group=GROUPES[code], item_name=code)


class Fiche:
    def __init__(self, code, nom):
        self.name, self.customer, self.docstatus = nom, "CLIENT", 1
        self.items, self.schedules, self.flags = [], [], frappe._dict()
        self.ajouter(code)
        self.cancel = Mock(side_effect=lambda: setattr(self, "docstatus", 2))
        self.add_comment = Mock()
        self.memoriser()

    def ajouter(self, code, commande=None):
        self.append("items", dict(article(code), sales_order=commande or "SO-" + code, start_date=date(2025, 6, 1),
                                  end_date=date(2030, 6, 1), periodicity="Half Yearly", no_of_visits=10))
        for d in (date(2026, 6, 1), date(2026, 12, 1), date(2027, 6, 1)):
            self.append("schedules", dict(item_code=code, scheduled_date=d, completion_status="Pending"))

    def append(self, champ, valeurs):
        lignes = getattr(self, champ)
        ligne = frappe._dict(valeurs, idx=len(lignes)+1, name=f"{self.name}-{champ}-{len(lignes)}")
        lignes.append(ligne)
        return ligne

    def memoriser(self):
        self.avant = SimpleNamespace(schedules=deepcopy(self.schedules))

    def get_doc_before_save(self):
        return self.avant

    def get(self, cle):
        return getattr(self, cle, None)

    def save(self, **kw):
        H.before_update_after_submit(self)
        self.memoriser()


class TestAccessoires(unittest.TestCase):
    def setUp(self):
        self.ms = Fiche(RO, "PRINCIPAL")
        self.source = Fiche(UV, "UV")
        self.docs = {ms.name: ms for ms in (self.ms, self.source)}
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.sql_list.side_effect = lambda sql, args: ["CLIENT"] if "distinct m.customer" in sql else [UV]
        self.enterContext(patch.object(frappe, "get_doc", side_effect=lambda dt, nom, for_update=False: self.docs[nom]))
        self.enterContext(patch.object(RC, "config", return_value=CFG))
        self.enterContext(patch.object(U, "_item", side_effect=article))
        self.enterContext(patch.object(U, "log"))
        self.commenter = self.enterContext(patch.object(U, "_commenter"))
        self.enterContext(patch.object(U, "_commande_deja_portee", return_value=None))
        self.enterContext(patch.object(P, "_en_cours", return_value=[]))
        self.enterContext(patch.object(H, "nowdate", return_value=str(JOUR)))
        self.enterContext(patch.object(A, "parc", side_effect=self.parc))

    def parc(self, client, fams):
        return [dict(i, parent=ms.name, famille=U.famille_machine(i, FAMS))
                for ms in self.docs.values() if ms.docstatus == 1 for i in ms.items]

    def test_simulation_sans_ecriture_puis_application_et_rejeu(self):
        self.source.schedules[0].custom_sms_1 = date(2026, 6, 2)
        self.ms.schedules[0].actual_date = date(2026, 6, 1)
        avant = deepcopy(self.source.schedules)
        b = P.execute(jour=JOUR)
        self.assertEqual(len(b["regroupements"]), 1)
        self.assertEqual(b["regroupements"][0]["visites_communes"], ["2026-12-01", "2027-06-01"])
        self.assertEqual(b["regroupements"][0]["relances_redemarrees"], [])
        self.assertEqual(len(self.ms.items), 1)
        self.source.cancel.assert_not_called()
        self.db.savepoint.assert_not_called()
        self.commenter.assert_not_called()
        self.assertEqual(P.execute(simuler=0, jour=JOUR)["regroupements"], b["regroupements"])
        self.assertEqual(self.source.schedules, avant)
        self.assertEqual(self.source.docstatus, 2)
        self.assertEqual(self.ms.items[1].sales_order, "SO-" + UV)
        self.assertEqual(self.ms.items[1].start_date, self.source.items[0].start_date)
        self.assertEqual(len(self.ms.schedules), 5)
        self.assertTrue(all(not v.custom_sms_1 for v in A.ouvertes(self.ms, UV)))
        self.assertEqual(P.execute(simuler="0", jour=JOUR)["regroupements"], [])
        self.source.cancel.assert_called_once()
        self.assertEqual(self.commenter.call_count, 3)
        self.assertIn("🗄️", self.commenter.call_args.args[-1])

    def test_l_echec_du_rattachement_annule_toute_la_paire(self):
        with patch.object(A, "rattacher", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            P.execute(simuler=0, jour=JOUR)
        self.db.rollback.assert_called_once_with(save_point="regrouper_accessoire")
        self.commenter.assert_not_called()

    def test_pas_de_6w_devine_pour_une_lampe_55w(self):
        self.db.sql_list.side_effect = [["CLIENT"], ["L-UV-55w"]]
        self.assertIn("sans preuve", P.execute(0, JOUR)["a_controler"][0]["raison"])
        self.source.cancel.assert_not_called()

    def test_liste_vivante_et_fiche_mixte_conservees(self):
        with patch.object(P, "_en_cours", return_value=[frappe._dict(ech="UV")]):
            self.assertIn("liste", P.execute(0, JOUR)["a_controler"][0]["raison"])
        self.source.ajouter("F-UV-25w")
        self.assertIn("mixte", P.execute(0, JOUR)["a_controler"][0]["raison"])
        self.source.cancel.assert_not_called()

    def test_deux_modeles_ou_deux_exemplaires_ne_sont_pas_un_choix(self):
        self.ms.items[0].quantite = 2
        self.assertIn("plusieurs", P.execute(0, JOUR)["a_controler"][0]["raison"])
        self.ms.items[0].quantite = 1
        self.ms.ajouter(RO)
        self.assertIn("plusieurs", P.execute(0, JOUR)["a_controler"][0]["raison"])
        self.source.cancel.assert_not_called()

    def test_vente_commune_deja_suivie_dates_divergentes(self):
        del self.docs["UV"]
        self.ms.ajouter(UV, self.ms.items[0].sales_order)
        self.ms.schedules[0].actual_date = self.ms.schedules[0].scheduled_date = date(2026, 6, 8)
        self.ms.schedules[0].completion_status = "Fully Completed"
        self.assertEqual(len(P.execute(jour=JOUR)["alignements"]), 1)
        self.assertFalse(self.ms.schedules[3].actual_date)
        P.execute(0, JOUR)
        self.assertEqual(self.ms.schedules[3].actual_date, date(2026, 6, 8))
        self.assertFalse(P.execute(0, JOUR)["alignements"])
        self.ms.cancel.assert_not_called()

    def test_vente_accessoire_avec_entretien_et_prolongation(self):
        del self.docs["UV"]
        self.ms.schedules[0].actual_date = date(2026, 6, 1)
        self.ms.schedules[1].custom_sms_1 = date(2026, 12, 2)
        vente = dict(customer="CLIENT", sales_order="VENTE", delivery_date=JOUR, quantites_livrees={"M-E-OD": 1}, items=UV+",,"+PF+",,M-E-OD")
        client = frappe._dict(customer_group="Particulier", custom_intéressé_par_le_service_entretien="Oui")
        stats = {}
        with patch.object(U, "_client", return_value=client), patch.object(U, "_client_suivi", return_value=True), \
                patch.object(U, "_nouvel_echeancier") as creer, patch.object(U, "_reactiver_client"), \
                patch.object(U, "familles_des_echeanciers", return_value={"PRINCIPAL": {"RO_DOM", "UV", "PF"}}), \
                patch.object(U, "nowdate", return_value=str(JOUR)), patch.object(U, "_tracer"):
            self.assertEqual(U.traiter_commande(vente, CFG, FAMS, {}, stats=stats), (False, "update"))
            self.assertEqual(stats["accessoires_rattaches"], 2)
            self.assertEqual(U.traiter_commande(vente, CFG, FAMS, {}), (False, "rien"))
            creer.assert_not_called()
        self.assertEqual([r.item_code for r in self.ms.schedules if r.custom_sales_order == "VENTE"], [RO, UV, PF])
        self.assertEqual(U.extend_schedule_for_sms(self.ms, 2, "2028-01-01", exclus={}), 6)
        for code in (UV, PF):
            self.assertEqual([v.scheduled_date for v in A.ouvertes(self.ms, code)],
                             [v.scheduled_date for v in A.ouvertes(self.ms, RO)])
            self.assertEqual([v.actual_date for v in self.ms.schedules if v.item_code == code and v.actual_date], [JOUR])

    def test_une_unite_solde_les_accessoires_de_la_meme_fiche_une_seule_fois(self):
        self.ms.ajouter(PORTE_FILTRE)
        self.ms.ajouter(UV, self.ms.items[0].sales_order)
        self.ms.ajouter("F-UV-25w")
        self.ms.memoriser()
        self.source.ajouter(PORTE_FILTRE)
        vente = dict(customer="CLIENT", sales_order="VENTE", delivery_date=JOUR, items="M-E-OD",
                     quantites_livrees={"M-E-OD": 1})
        client = frappe._dict(customer_group="Particulier", custom_intéressé_par_le_service_entretien="Oui")
        stats = {}
        with patch.object(U, "_client", return_value=client), patch.object(U, "_reactiver_client"), \
                patch.object(U, "nowdate", return_value=str(JOUR)):
            self.assertEqual(U.update_maintenance_schedule(vente.copy(), CFG, FAMS, stats=stats), "update")
            self.assertEqual(U.update_maintenance_schedule(vente.copy(), CFG, FAMS, stats=stats), "rien")
        faites = [(r.item_code, r.actual_date, r.custom_sales_order) for r in self.ms.schedules if r.actual_date]
        self.assertEqual(faites, [(code, JOUR, "VENTE") for code in (RO, PORTE_FILTRE, UV)])
        self.assertFalse(any(r.actual_date for r in self.source.schedules))
        self.assertEqual(stats, {"porte_filtres_avec_machine": 1})
        self.assertEqual([r.scheduled_date for r in A.ouvertes(self.ms, UV)],
                         [r.scheduled_date for r in A.ouvertes(self.ms, RO)])
        # Régulariser une autre ligne au bureau accepte ces trois traces de la même intervention.
        self.db.sql.return_value = [(self.ms.name, code, jour) for code, jour, _ in faites]
        choix = {"M-E-OD": [[self.ms.name, RO]]}
        B._verifier_visites(vente, choix, FAMS)
        self.db.sql.return_value.append((self.source.name, PORTE_FILTRE, JOUR))
        with patch.object(frappe, "throw", side_effect=ValueError), self.assertRaises(ValueError):
            B._verifier_visites(vente, choix, FAMS)

    def test_main_oeuvre_commerciale_choix_domestique_avec_uv_et_porte_filtre(self):
        self.ms.ajouter(PORTE_FILTRE)
        self.ms.ajouter(UV, self.ms.items[0].sales_order)
        self.ms.memoriser()
        choix = {"M-E-OC": [[self.ms.name, RO]]}
        vente = dict(customer="CLIENT", sales_order="VENTE", delivery_date=JOUR, items="M-E-OC",
                     quantites_livrees={"M-E-OC": 1}, custom_appareils_entretien=json.dumps(choix))
        client = frappe._dict(customer_group="Particulier", custom_intéressé_par_le_service_entretien="Oui")
        with patch.object(U, "_client", return_value=client), patch.object(U, "_reactiver_client"), \
                patch.object(U, "nowdate", return_value=str(JOUR)):
            self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "update")
        faites = [r.item_code for r in self.ms.schedules if r.custom_sales_order == "VENTE"]
        self.assertEqual(faites, [RO, PORTE_FILTRE, UV])
        self.assertFalse(any(r.actual_date for r in self.source.schedules))

    def test_saisie_manuelle_et_sms_ne_repartent_pas_sur_la_piece(self):
        self.ms.ajouter(UV)
        self.ms.memoriser()
        self.ms.schedules[0].actual_date = date(2026, 6, 3)
        self.ms.schedules[1].custom_sms_1 = date(2026, 12, 5)
        self.ms.save()
        self.assertEqual(self.ms.schedules[3].actual_date, date(2026, 6, 3))
        self.assertEqual(self.ms.schedules[4].scheduled_date, date(2026, 12, 3))
        s1, s2 = SMS.calculer_sms_pour_maintenance(self.ms.name, JOUR, None, "A")
        self.assertFalse(s1)
        self.assertEqual(list(s2), [RO+"*?/*PRINCIPAL*?/*SMS2"])

    def test_vente_sans_machine_ou_plusieurs_inchangee_et_signalee(self):
        vente = dict(customer="CLIENT", sales_order="VENTE")
        for n in (0, 2):
            self.docs = {k: Fiche(RO, k) for k in range(n)}
            stats = {}
            attendues = [(article(UV), "UV")]
            self.assertEqual(U._rattacher_accessoires(vente, [article(UV)], attendues, FAMS, stats), attendues)
            self.assertEqual(stats, {"accessoires_a_controler": 1})

    def test_vente_commune_quantite_deux_sur_une_seule_ligne(self):
        vente = dict(customer="CLIENT", sales_order="VENTE")
        articles = [article(RO), article(UV)]
        attendues = [(articles[0], "RO_DOM"), (articles[1], "UV")]
        self.docs = {}
        self.db.sql.return_value = [(2,)]
        stats = {}
        self.assertEqual(U._rattacher_accessoires(vente, articles, attendues, FAMS, stats), attendues)
        self.assertEqual(stats, {"accessoires_a_controler": 1})
        self.docs["PRINCIPAL"] = self.ms
        self.ms.items[0].quantite = 2
        self.ms.ajouter(UV, self.ms.items[0].sales_order)
        self.assertFalse(A.liaison(self.ms, FAMS)[1])

    def test_une_seconde_installation_ne_defait_pas_la_premiere(self):
        self.ms.ajouter(UV, self.ms.items[0].sales_order)
        autre = Fiche(RO, "AUTRE")
        autre.items[0].start_date = JOUR
        self.docs = {ms.name: ms for ms in (self.ms, autre)}
        self.assertEqual(A.liaison(self.ms, FAMS), (RO, {UV}))
        self.assertFalse(A.cible(self.parc("CLIENT", FAMS))[0])

    def test_achat_lampe_seule_ne_cree_pas_un_uv_devine(self):
        del self.docs["UV"]
        vente = dict(customer="CLIENT", sales_order="LAMPE", items="L-UV-6w", delivery_date=JOUR)
        with patch.object(U, "_client", return_value=frappe._dict(customer_group="Particulier")), \
                patch.object(U, "create_maintenance_from_consumable_guess") as traiter:
            self.assertEqual(U.update_maintenance_schedule(vente, CFG, FAMS), "pieces")
            self.assertIn("LAMPE", self.ms.schedules[0].custom_pieces_achetees)
            self.assertFalse(any(r.actual_date for r in self.ms.schedules))
            traiter.assert_not_called()

    def test_annuler_vente_uv_ne_supprime_pas_le_suivi_principal(self):
        self.ms.ajouter(UV)
        self.db.sql.return_value = []
        with patch.object(frappe, "get_all", return_value=["PRINCIPAL"]), patch.object(annulation, "qui_agit"), \
                patch.object(annulation, "now_datetime"), patch.object(frappe.utils, "now"), \
                patch.object(annulation, "_", side_effect=lambda s: s):
            annulation._nettoyer_echeanciers(frappe._dict(name="SO-"+UV))
        self.ms.cancel.assert_not_called()
        self.db.set_value.assert_any_call("Maintenance Schedule Item", self.ms.items[1].name, "sales_order", None)
