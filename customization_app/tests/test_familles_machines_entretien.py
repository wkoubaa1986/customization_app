"""Ventes, parc suivi et migration du réglage, sans site."""
from datetime import date
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import relances_config as RC
from customization_app.Maintenance import appareils as AP, update_schedule as U
from customization_app.Maintenance import creation_liste_appelle as L, relance_maintenance_sms as R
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
        self.articles["M-E-OD"] = frappe._dict(item_code="M-E-OD", item_group="Entretien")
        self.articles["RO"] = frappe._dict(item_code="RO", item_group="RO flux direct")
        self.vente = dict(customer="C", delivery_date="2026-12-17", sales_order="VENTE", items=",,".join(pieces))
        if "M-E-OD" in pieces:
            self.vente["quantites_livrees"] = {"M-E-OD": 1}
        self.client = frappe._dict(name="C", customer_group=groupe, custom_intéressé_par_le_service_entretien=accord)
        self.enterContext(patch.object(U, "_client", return_value=self.client))
        self.commenter = self.enterContext(patch.object(U, "_commenter"))
        self.enterContext(patch.object(U, "_item", side_effect=lambda code, cache=None: self.articles.get(code)))
        self.enterContext(patch.object(U, "log"))
        lignes = [dict(parent=c, item_code=c, start_date="2026-01-01", sales_order="POSE", famille=f)
                  for c, f in parc]
        self.enterContext(patch.object(AP.ACC, "parc", return_value=lignes))
        self.docs = {c: fiche(c, c, date(2027, 1, 1)) for c, _ in parc}
        self.docs["TYPE"] = fiche("TYPE", "FF-5-Mini-75GPD", date(2027, 6, 17))
        self.enterContext(patch.object(frappe, "get_doc", side_effect=lambda dt, nom, **kw: self.docs[nom]))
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

    def test_f8_main_oeuvre_solde_osmoseur_et_piece_tracee_sur_la_fontaine(self):
        self.preparer_achat(["M-E-OD", "B-P-F", "CHARBON"], [("RO", "RO_DOM")])
        self.docs["RO"].add_comment = Mock()
        with patch.object(U, "extend_schedule_for_sms"), patch.object(U, "_reactiver_client"):
            self.assertEqual(U.traiter_commande(self.vente, self.cfg, self.fams, {}), (False, "update"))
        self.creer.assert_called_once()
        self.assertEqual(self.creer.call_args.args[2][0]["item_code"], "FF-5-Mini-75GPD")
        self.assertEqual(self.vente["custom_suivi_entretien"], AP.SOLDE)
        osmoseur = self.docs["RO"].schedules[0]
        self.assertEqual(osmoseur.custom_sales_order, "VENTE")
        self.assertFalse(osmoseur.custom_pieces_achetees)
        fontaine = self.docs["TYPE"].schedules[0]
        self.assertIn(AP.PIECES, fontaine.custom_pieces_achetees)
        self.assertFalse(fontaine.actual_date)

    def test_f9_piece_avant_main_oeuvre_sans_machine_controle_sans_solde(self):
        for accord in ("Oui", "Non"):
            for piece in P.PIECES:
                with self.subTest(accord=accord, piece=piece):
                    self.preparer_achat([piece, "M-E-OD"], accord=accord)
                    cfg = dict(self.cfg, echeancier_non_avec_entretien=0)
                    stats = {}
                    self.assertEqual(U.traiter_commande(self.vente, cfg, self.fams, {}, stats=stats), (False, "controle"))
                    self.creer.assert_called_once()
                    self.assertEqual(self.creer.call_args.args[2][0]["item_code"], "FF-5-Mini-75GPD")
                    self.assertEqual(self.vente["custom_suivi_entretien"], AP.CONTROLE)
                    self.assertNotIn("custom_appareils_entretien", self.vente)
                    self.assertFalse(self.docs["TYPE"].schedules[0].actual_date)
                    self.assertEqual(stats["pieces_achetees"], 1)
                    self.assertEqual(stats["entretiens_a_controler"], 1)
                    self.assertEqual(stats.get("devines_non_interesses", 0), int(accord == "Non"))
                    self.assertEqual(self.client.custom_intéressé_par_le_service_entretien, accord)

    def test_piece_avec_main_oeuvre_pas_de_deuxieme_fontaine(self):
        self.preparer_achat(["M-E-OD", "C-F-Froid"], [("B-P-F", "FONTAINE")])
        for _ in range(2):
            self.assertEqual(U.traiter_commande(self.vente, self.cfg, self.fams, {}), (False, "controle"))
        self.creer.assert_not_called()
        visite = self.docs["B-P-F"].schedules[0]
        self.assertEqual(visite.custom_pieces_achetees.count(AP.PIECES), 1)
        self.assertFalse(visite.actual_date)
        self.assertEqual(self.vente["custom_suivi_entretien"], AP.CONTROLE)

    def test_non_chaque_piece_suffit_meme_sans_entretien(self):
        for piece in P.PIECES:
            for relancer in (0, 1):
                with self.subTest(piece=piece, relancer=relancer):
                    self.preparer_achat([piece], accord="Non")
                    cfg = dict(self.cfg, relancer_non_interesses=relancer, echeancier_non_avec_entretien=0)
                    stats = {}
                    self.assertEqual(U.traiter_commande(self.vente, cfg, self.fams, {}, stats=stats), (False, "pieces"))
                    self.creer.assert_called_once()
                    self.assertEqual(self.creer.call_args.args[2][0]["item_code"], "FF-5-Mini-75GPD")
                    self.assertEqual(stats, {"devines_non_interesses": 1, "pieces_achetees": 1})
                    self.assertFalse(self.docs["TYPE"].schedules[0].actual_date)
                    self.assertEqual(self.client.custom_intéressé_par_le_service_entretien, "Non")
                    self.commenter.assert_called_once()
                    doctype, nom, texte = self.commenter.call_args.args
                    self.assertEqual((doctype, nom), ("Maintenance Schedule", "TYPE"))
                    self.assertIn("reste « Non »", texte)
                    self.assertEqual("ni SMS ni appel" in texte, not relancer)

    def test_non_relances_sms_et_appels_selon_le_reglage_sur_la_meme_fontaine(self):
        self.preparer_achat(["B-P-F"], accord="Non")
        self.assertEqual(U.traiter_commande(self.vente, self.cfg, self.fams, {}), (False, "pieces"))
        # La première visite est échue. Simuler aussi sa candidature à l’appel après les deux SMS.
        ms = self.creer.return_value
        secteur = "Secteur 1"
        self.db.sql.return_value = [dict(customer=ms.customer, schedule_name=ms.name, secteurs=secteur)]
        self.db.get_value.return_value = "Fontaines"
        self.db.has_column.return_value = False
        candidats = {ms.customer: dict(secteurs=secteur, dernier_appel=None)}

        def clients(doctype, filters, pluck=None, fields=None):
            if fields and filters == {"name": ["in", [ms.customer]]}:
                return [self.client]  # Motif d’exclusion dans le journal des appels.
            self.assertEqual((doctype, pluck), ("Customer", "name"))
            return [ms.customer] if all(self.client[k] == v for k, v in filters.items()) else []

        jour = "2027-06-18"
        with (
            patch.object(frappe, "get_all", clients),
            patch.object(L.partenaire_clients, "clients_geres", return_value=set()),
            patch.object(L.partenaire_clients, "zones_partenaires", return_value=[]),
            patch.object(RC, "clients_avec_rdv", return_value=set()),
            patch.object(R.contacts, "occupes", return_value=set()),
            patch.object(R, "nowdate", return_value=jour), patch.object(R, "log"),
            patch.object(R, "envoyer_et_marquer_sms", return_value=([], {})),
            patch.object(L, "get_urgence_context", return_value=dict(secteur_urgence=[], gener_urgence=False)),
            patch.object(L, "echeances_a_appeler", return_value=candidats), patch.object(L, "log"),
        ):
            for relancer in (0, 1, 0):
                with self.subTest(relancer=relancer):
                    self.cfg["relancer_non_interesses"] = relancer
                    sms = R.envoyer_relances_maintenance(dry_run=True)["summary"]
                    self.assertEqual((sms["erreurs"], sms["total_sms_prevus"]), (0, relancer))
                    self.assertEqual(sms["exclus_par_motif"]["non_interesse"], 1 - relancer)
                    appels = L._generate_normal_urgence_list(jour, set(), create_normal=False, ignore_draft_normal=True)
                    self.assertEqual(appels["repartition"]["normal"], relancer)
                    self.assertEqual(appels["ecartes"]["non_interesse"], 1 - relancer)
                    self.assertEqual(ms.customer in L.clients_exclus_du_2e_appel(self.cfg), not relancer)

    def test_non_cartouche_seule_ou_fontaine_deja_suivie(self):
        for code in (None, "FF-5-75GPD", *P.PIECES):
            with self.subTest(code=code):
                parc = [(code, "FONTAINE")] if code else []
                self.preparer_achat(["B-P-F", "CHARBON"] if code else ["CHARBON"], parc, accord="Non")
                stats = {}
                resultat = U.traiter_commande(self.vente, dict(self.cfg, relancer_non_interesses=1),
                                              self.fams, {}, stats=stats)
                self.assertEqual(resultat, (False, "pieces" if code else "rien"))
                self.creer.assert_not_called()
                self.commenter.assert_not_called()
                self.assertNotIn("devines_non_interesses", stats)

    def test_pas_de_devinette_si_b2b_passager_annulation_ou_creation_interdite(self):
        for accord in ("Oui", "Non"):
            for articles, sans_creation in ((["B-P-F"], "rien"), (["M-E-OD", "B-P-F"], "controle")):
                for groupe, nom, options in (("Compte Pro", "C", {}), ("Particulier", "PASSAGER", {}),
                                             ("Particulier", "C", {"annule_le": "2026-12-17"}),
                                             ("Particulier", "C", {"creer": False})):
                    with self.subTest(accord=accord, articles=articles, groupe=groupe, nom=nom, options=options):
                        self.preparer_achat(articles, accord=accord, groupe=groupe)
                        self.vente["customer"] = nom
                        cree, resultat = U.traiter_commande(self.vente, self.cfg, self.fams, {}, **options)
                        self.assertFalse(cree)
                        self.assertEqual(resultat, sans_creation if options else "skip")
                        self.creer.assert_not_called()
                        self.commenter.assert_not_called()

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
