"""Ventes, parc suivi et migration du réglage, sans site."""
from datetime import date
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import relances_config as RC
from customization_app.Maintenance import appareils as AP, update_schedule as U
from customization_app.patches import familles_machines_entretien as P
from customization_app.tests.test_appareils_entretien import fiche


class TestFamillesMachines(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe.local, "_config_relances", None, create=True))
        self.db = self.enterContext(patch.object(frappe, "db", Mock()))
        self.db.table_exists.return_value = False
        self.db.sql.return_value = []
        self.fams = RC.familles()

    def test_defauts_du_formulaire_et_du_serveur(self):
        chemin = Path(RC.__file__).parent / "customize_erpnext/doctype/config_relances/config_relances.json"
        doc = json.loads(chemin.read_text())
        champ = "pieces_indiquant_une_machine"
        self.assertIn(champ, doc["field_order"])
        defaut = next(f["default"] for f in doc["fields"] if f["fieldname"] == champ)
        self.assertEqual(RC.liste(defaut), list(P.PIECES))
        for valeur in (None, "", "   ", defaut):
            frappe.local._config_relances = None
            with patch.object(RC, "_singles", return_value={champ: valeur}):
                self.assertEqual(RC.config()[champ], defaut)
        self.assertIn(P.GROUPE, RC.famille("ADOUCISSEUR", self.fams)["groupes_machines"])

    def test_liste_modifiable_pour_les_ventes_et_anciens_echeanciers_conserves(self):
        with patch.object(RC, "_singles", return_value={"pieces_indiquant_une_machine": " AUTRE, B-P-F "}):
            codes = ("AUTRE", "B-P-F", "RI-C-F", "FF-5-75GPD")
            lignes = [frappe._dict(item_code=c, item_group="Fontaines", parent=c, start_date="2026-01-01")
                      for c in codes]
            self.assertEqual([U.famille_machine_vendue(i, self.fams) for i in lignes], [None, None, "FONTAINE", "FONTAINE"])
            self.db.sql.return_value = lignes
            parc = AP.parc("Client", "2026-12-17", self.fams)
            self.assertEqual([i["item_code"] for i in parc["FONTAINE"]], list(codes))
            self.assertNotIn(None, parc)
            self.assertEqual(RC.famille_du_groupe_machine("Fontaines", self.fams), "FONTAINE")

    def test_vente_un_adoucisseur_et_trois_pieces_une_seule_machine(self):
        articles = {c: dict(item_code=c, item_name=c, item_group="Fontaines") for c in P.PIECES}
        code = "Ad-FRP-1465-100L-R6"
        articles[code] = dict(item_code=code, item_name=code, item_group=P.GROUPE)
        cfg = RC.config()
        vente = dict(customer="C", delivery_date="2026-12-17", sales_order="SO", items=",,".join(P.PIECES))
        client = frappe._dict(customer_group="Particulier", custom_intéressé_par_le_service_entretien="Oui")
        with patch.object(U, "_client", return_value=client), patch.object(U, "_nouvel_echeancier") as creer, \
                patch.object(U, "_retirer_echeancier_devine"), patch.object(U, "_reactiver_client"), patch.object(U, "log"):
            self.assertFalse(U.create_maintenance_for_machines(vente, cfg, self.fams, articles))
            creer.assert_not_called()
            vente["items"] += ",," + code
            self.assertTrue(U.create_maintenance_for_machines(vente, cfg, self.fams, articles))
            creer.assert_called_once_with("C", vente["delivery_date"],
                                          [dict(item_code=code, item_name=code, sales_order="SO")], cfg)
            self.assertEqual(U.famille_machine(articles[code], self.fams), "ADOUCISSEUR")

    def preparer_achat(self, pieces, parc=(), accord="Oui", groupe="Particulier"):
        self.cfg = RC.config()
        self.articles = {c: frappe._dict(item_code=c, item_name=c, item_group="Fontaines")
                         for c in (*P.PIECES, "FF-5-Mini-75GPD", "FF-5-75GPD")}
        self.articles["CHARBON"] = frappe._dict(item_code="CHARBON", item_group="Cartouches à charbon")
        self.vente = dict(customer="C", delivery_date="2026-12-17", sales_order="VENTE", items=",,".join(pieces))
        client = frappe._dict(customer_group=groupe, custom_intéressé_par_le_service_entretien=accord)
        self.enterContext(patch.object(U, "_client", return_value=client))
        self.enterContext(patch.object(U, "_item", side_effect=lambda code, cache=None: self.articles.get(code)))
        self.enterContext(patch.object(U, "log"))
        lignes = [dict(parent=c, item_code=c, start_date="2026-01-01", sales_order="POSE", famille=f)
                  for c, f in parc]
        self.enterContext(patch.object(AP.ACC, "parc", return_value=lignes))
        self.docs = {c: fiche(c, c, date(2027, 1, 1)) for c, _ in parc}
        self.docs["TYPE"] = fiche("TYPE", "FF-5-Mini-75GPD", date(2027, 6, 17))
        self.enterContext(patch.object(frappe, "get_doc", side_effect=lambda dt, nom: self.docs[nom]))
        self.creer = self.enterContext(patch.object(U, "_nouvel_echeancier", return_value=self.docs["TYPE"]))

    def test_pieces_seules_une_fontaine_type_sans_visite_soldee(self):
        self.preparer_achat(P.PIECES)
        self.assertEqual(U.traiter_commande(self.vente, self.cfg, self.fams, {}), (False, "pieces"))
        self.creer.assert_called_once_with("C", "2026-12-17", [dict(item_code="FF-5-Mini-75GPD",
                                          item_name="FF-5-Mini-75GPD", sales_order="VENTE")], self.cfg)
        visite = self.docs["TYPE"].schedules[0]
        self.assertIn(AP.PIECES, visite.custom_pieces_achetees)
        self.assertFalse(visite.actual_date)
        self.db.sql_list.return_value = P.PIECES
        self.assertFalse(U.commande_vend_la_famille("VENTE", "FONTAINE", self.fams))
        self.db.sql_list.return_value = ["B-P-F", "FF-5-75GPD"]
        self.assertTrue(U.commande_vend_la_famille("VENTE", "FONTAINE", self.fams))

    def test_ancienne_piece_et_vraie_fontaine_comptent_deja(self):
        for code in (*P.PIECES, "FF-5-75GPD"):
            with self.subTest(code=code):
                self.preparer_achat(["B-P-F"], [(code, "FONTAINE")])
                self.assertEqual(U.traiter_commande(self.vente, self.cfg, self.fams, {}), (False, "pieces"))
                self.creer.assert_not_called()
                visite = self.docs[code].schedules[0]
                self.assertIn(AP.PIECES, visite.custom_pieces_achetees)
                self.assertFalse(visite.actual_date)

    def test_une_autre_famille_et_une_cartouche_commune_ne_masquent_pas_la_fontaine(self):
        self.preparer_achat(["B-P-F", "CHARBON"], [("RO", "RO_DOM")])
        self.assertEqual(U.traiter_commande(self.vente, self.cfg, self.fams, {}), (False, "pieces"))
        self.assertEqual(self.creer.call_args.args[2][0]["item_code"], "FF-5-Mini-75GPD")
        self.assertFalse(self.docs["RO"].schedules[0].custom_pieces_achetees)

    def test_pas_de_devinette_si_non_b2b_passager_ou_annulation(self):
        for accord, groupe, nom, annulation in (("Non", "Particulier", "C", None), ("Oui", "Compte Pro", "C", None),
                                               ("Oui", "Particulier", "PASSAGER", None),
                                               ("Oui", "Particulier", "C", "2026-12-17")):
            with self.subTest(accord=accord, groupe=groupe, nom=nom, annulation=annulation):
                self.preparer_achat(["B-P-F"], accord=accord, groupe=groupe)
                self.vente["customer"] = nom
                cree, resultat = U.traiter_commande(self.vente, self.cfg, self.fams, {}, annule_le=annulation)
                self.assertFalse(cree)
                self.assertIn(resultat, ("skip", "rien"))
                self.creer.assert_not_called()

    def test_patch_preserve_le_reste_et_ne_reecrit_rien_au_rejeu(self):
        famille = frappe._dict(name="ligne", groupes_machines="Maisons, Entreprises")
        valeurs = {"nb_visites": "8", "periodicite_defaut": "Monthly", "echeancier_non_avec_entretien": "0",
                   "pieces_indiquant_une_machine": "AUTRE, RI-C-F"}
        self.db.get_value.return_value = famille
        self.db.sql.return_value = valeurs.items()
        P.execute()
        self.db.set_value.assert_called_once_with("Config Relances Famille", "ligne", "groupes_machines",
                                                  "Maisons, Entreprises\nAdoucisseurs Industriels")
        self.db.set_single_value.assert_called_once_with(RC.DOCTYPE, "pieces_indiquant_une_machine",
                                                         "AUTRE, RI-C-F\nB-P-F\nC-F-Froid")
        famille.groupes_machines = self.db.set_value.call_args.args[-1]
        valeurs["pieces_indiquant_une_machine"] = self.db.set_single_value.call_args.args[-1]
        self.db.reset_mock()
        P.execute()
        self.db.set_value.assert_not_called()
        self.db.set_single_value.assert_not_called()

    def test_patch_ne_cree_pas_un_single_partiel(self):
        self.db.get_value.return_value = None
        P.execute()
        self.db.set_value.assert_not_called()
        self.db.set_single_value.assert_not_called()
        self.db.sql.return_value = [("modified", "2026-01-01")]
        P.execute()
        self.db.set_single_value.assert_called_once_with(RC.DOCTYPE, "pieces_indiquant_une_machine", "\n".join(P.PIECES))
