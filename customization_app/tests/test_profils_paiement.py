"""Catalogue et APIs de profils : aucun enregistrement sur le site de tests."""
from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from customization_app import profils_paiement as p


class ConfigMemoire(frappe._dict):
    def __init__(self):
        super().__init__(modified="2026-12-08 10:00:00.000000", politique_paiement=[
            frappe._dict(customer_group="Compte Pro", jours_dette=30, jours_echeance=100),
            frappe._dict(customer_group="Technicien", jours_dette=15, jours_echeance=45),
        ], accords_paiement=[])
        self.saves = 0

    def append(self, field, values):
        row = frappe._dict(values)
        self[field].append(row)
        return row

    def set(self, field, value):
        self[field] = value

    def save(self, *args, **kwargs):
        if args or kwargs:
            raise AssertionError("save doit conserver les permissions normales")
        self.saves += 1
        self.modified = "2026-12-08 10:01:00.000000"


class TestCatalogueProfils(TestCase):
    def test_grilles_natives_sans_identifiants_techniques_ni_delais_ambigus(self):
        root = Path(p.__file__).parent / "customize_erpnext" / "doctype"
        for slug in ("config_prime_politique_paiement", "config_prime_accord_paiement"):
            schema = json.loads((root / slug / (slug + ".json")).read_text())
            champs = {f["fieldname"]: f for f in schema["fields"]}
            self.assertTrue(champs["profil_paiement"]["hidden"])
            self.assertTrue(champs["profil_paiement"]["read_only"])
            self.assertFalse(champs["profil_paiement"]["in_list_view"])
            for field in ("jours_dette", "jours_echeance"):
                self.assertEqual(champs[field]["depends_on"], "eval:!doc.profil_paiement")
                self.assertEqual(champs[field]["read_only_depends_on"], "eval:!!doc.profil_paiement")
            self.assertIn("Plafond de dette et accord de paiement", champs["profil_paiement_notice"]["options"])
            self.assertLessEqual(sum(f.get("columns", 0) for f in champs.values()
                                     if f.get("in_list_view") and not f.get("hidden")), 10)

    def test_profils_et_copies_independantes(self):
        rows = p.catalogue()
        self.assertCountEqual([r["id"] for r in rows], ["comptant", "2_7", "15_30", "15_60", "15_90",
            "tiers_livraison", "tiers_fin_mois", "facture_30", "facture_60", "livraison_7", "livraison_15",
            "livraison_30", "facture_15_30", "facture_15_60", "facture_15_90"])
        rows[0]["jours_remise"] = 999
        rows[-1]["delais"].append(999)
        self.assertEqual(p.catalogue()[0]["jours_remise"], 0)
        self.assertEqual(p.catalogue()[-1]["delais"], [])

    def test_cheque_livraison_disponible_dans_les_deux_types_accord(self):
        root = Path(p.__file__).parent / "customize_erpnext" / "doctype"
        for slug in ("config_prime_politique_paiement", "config_prime_accord_paiement"):
            schema = json.loads((root / slug / (slug + ".json")).read_text())
            field = next(f for f in schema["fields"] if f["fieldname"] == "profil_paiement")
            self.assertIn("2_7", field["options"].split("\n"))
        profil = next(r for r in p.catalogue() if r["id"] == "2_7")
        self.assertEqual(profil["libelle"], "Chèque ou traite à la livraison")
        self.assertEqual((profil["jours_remise"], profil["jours_banque"], profil["depart"]), (2, 7, "livraison"))
        self.assertNotIn("2_7", p.MODELES_FACTURE)

    def test_simple_normalise_15_60_sans_muter_source(self):
        source = {"profil_paiement": "15_60", "jours_dette": 30, "jours_echeance": 100, "remarque": "accord"}
        avant = deepcopy(source)
        result = p.appliquer_profil(source)
        self.assertEqual(source, avant)
        self.assertEqual((result["jours_dette"], result["jours_echeance"]), (15, 60))
        self.assertEqual((result["type_profil"], result["depart_delai"], result["profil"]), ("simple", "livraison", "15_60"))
        self.assertEqual(result["delais_tranches"], [])

    def test_tiers_garde_horizon_plafond_sans_inventer_delai_remise(self):
        for profile, depart in (("tiers_livraison", "livraison"), ("tiers_fin_mois", "fin_mois")):
            result = p.appliquer_profil({"profil_paiement": profile, "jours_dette": 15, "jours_echeance": 45})
            self.assertEqual(result["jours_dette"], 15)
            self.assertEqual(result["jours_echeance"], 45)
            self.assertEqual(result["depart_delai"], depart)
            self.assertEqual(result["delais_tranches"], [30, 60, 90])
            self.assertNotIn("jours_plafond", result)
            self.assertNotIn("jours_remise", result)

    def test_legacy_inchange_et_profil_inconnu_refuse(self):
        source = {"jours_dette": 60, "jours_echeance": 100}
        self.assertEqual(p.appliquer_profil(source), source)
        self.assertIsNot(p.appliquer_profil(source), source)
        self.assertIsNone(p.appliquer_profil(None))
        with self.assertRaises(ValueError):
            p.appliquer_profil({"profil_paiement": "inconnu"})


class TestConditionsVente(TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(in_test=False), create=True))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="vendeur@example.test")))
        self.permission = self.enterContext(patch.object(frappe, "has_permission", return_value=True))
        self.client = MagicMock()
        self.client.get.return_value = "Non"
        self.get_doc = self.enterContext(patch.object(frappe, "get_doc", return_value=self.client))
        self.enterContext(patch.object(frappe, "throw", side_effect=frappe.PermissionError))

    def test_commande_neuve_sans_client_decrit_tous_les_profils(self):
        choix = p.conditions_vente()
        self.assertEqual(len(choix), len(p.PROFILS))
        self.assertTrue(all(c["nom"] and c["description"] for c in choix))
        self.get_doc.assert_not_called()

    def test_client_non_mensuel_ne_propose_pas_les_profils_mensuels(self):
        choix = p.conditions_vente("CLIENT")
        self.get_doc.assert_called_once_with("Customer", "CLIENT")
        self.client.check_permission.assert_called_once_with("read")
        self.assertFalse(any("facture mensuelle" in c["nom"] for c in choix))
        self.assertTrue(any("après facture" in c["nom"] for c in choix))

    def test_client_mensuel_propose_aussi_les_profils_mensuels(self):
        self.client.get.return_value = "Oui"
        self.assertEqual(len(p.conditions_vente("CLIENT")), len(p.PROFILS))

    def test_acces_commandes_et_client_requis(self):
        self.permission.return_value = False
        with self.assertRaises(frappe.PermissionError):
            p.conditions_vente()
        self.permission.return_value = True
        self.client.check_permission.side_effect = frappe.PermissionError
        with self.assertRaises(frappe.PermissionError):
            p.conditions_vente("CLIENT")

    def test_guest_refuse_meme_sans_client(self):
        frappe.session.user = "Guest"
        with self.assertRaises(frappe.PermissionError):
            p.conditions_vente()
        self.get_doc.assert_not_called()


class TestAffectationsProfils(TestCase):
    def test_enregistrement_et_retrait_depuis_la_fiche(self):
        affecte = p.affecter_client("CLIENT-A", "15_60", self.cfg.modified, remarque="Accord individuel", retour_fiche=1)
        self.assertEqual(affecte, {"modified": str(self.cfg.modified)})
        self.assertEqual(self.cfg.accords_paiement[-1].profil_paiement, "15_60")
        retire = p.retirer_client("CLIENT-A", self.cfg.modified, retour_fiche=1)
        self.assertEqual(retire, {"modified": str(self.cfg.modified)})
        self.assertFalse(any(l.customer == "CLIENT-A" for l in self.cfg.accords_paiement))

    def setUp(self):
        self.cfg = ConfigMemoire()
        self.customers = [frappe._dict(name="CLIENT-A", customer_name="Client A", customer_group="Compte Pro"),
                          frappe._dict(name="CLIENT-B", customer_name="Client B", customer_group="Technicien"),
                          frappe._dict(name="CLIENT-C", customer_name="Client C", customer_group="Autres")]
        self.permission = self._patch("customization_app.relance_responsable.peut_affecter", return_value=True)
        self.guard = self._patch("customization_app.clients_b2b._guard")
        self.meta = self._patch("frappe.get_meta", return_value=MagicMock(has_field=lambda field: True))
        self.get_doc = self._patch("frappe.get_doc", side_effect=self._doc)
        self.sql = self._patch("frappe.db.sql", return_value=[])
        self._patch("frappe.db.exists", side_effect=self._exists)
        self._patch("frappe.db.get_value", side_effect=self._value)
        self._patch("frappe.get_all", side_effect=self._all)
        self.lecture_modeles = self._patch("frappe.has_permission", return_value=True)
        self.modeles = self._patch("frappe.get_list", return_value=[
            frappe._dict(name="Livraison Aramex", custom_contre_remboursement_aramex=1)])
        self._patch("frappe.clear_document_cache")
        self._patch("frappe.utils.get_fullname", return_value="Direction")
        self._patch("customization_app.profils_paiement.nowdate", return_value="2026-12-08")
        self.before = deepcopy(self.cfg)

    def _patch(self, *args, **kwargs):
        patcher = patch(*args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def _doc(self, doctype):
        self.assertEqual(doctype, "Config Prime")
        return self.cfg

    def _exists(self, doctype, name):
        return name in (["Compte Pro", "Technicien", "Autres", "Quincaillerie"] if doctype == "Customer Group" else [c.name for c in self.customers])

    def _value(self, doctype, name, field):
        self.assertEqual((doctype, field), ("Customer", "customer_group"))
        return next(c.customer_group for c in self.customers if c.name == name)

    def _all(self, doctype, **kwargs):
        self.assertEqual(kwargs["limit_page_length"], 0)
        return self.customers if doctype == "Customer" else ["Compte Pro", "Technicien", "Autres", "Quincaillerie"]

    def test_tableau_lecture_seule_et_base_actuelle(self):
        result = p.tableau()
        self.assertEqual(result["modified"], self.before.modified)
        self.assertEqual(result["clients"], self.customers)
        self.assertEqual(result["modeles_commande"], self.modeles.return_value)
        compte = next(g for g in result["groupes"] if g["customer_group"] == "Compte Pro")
        autre = next(g for g in result["groupes"] if g["customer_group"] == "Autres")
        self.assertEqual(compte["jours_base_plafond"], 30)
        self.assertEqual(autre["regle"]["profil_paiement"], "comptant")
        self.assertEqual(self.cfg, self.before)
        self.sql.assert_not_called()

    def test_modele_sans_permission_de_lecture(self):
        self.lecture_modeles.return_value = False
        self.assertEqual(p.tableau()["modeles_commande"], [])
        self.modeles.assert_not_called()

    def test_responsable_b2b_lecture_seule_et_vendeur_refuse(self):
        self.permission.return_value = False
        self.assertFalse(p.tableau()["peut_modifier"])
        self.guard.assert_called_once()
        with self.assertRaises(frappe.PermissionError):
            p.affecter_groupe("Compte Pro", "15_60", self.cfg.modified)
        self.assertEqual(self.cfg.saves, 0)
        self.guard.side_effect = frappe.PermissionError
        with self.assertRaises(frappe.PermissionError):
            p.tableau()

    def test_schema_absent_necrit_rien(self):
        self.meta.return_value.has_field = lambda field: False
        with self.assertRaises(frappe.ValidationError):
            p.affecter_groupe("Compte Pro", "15_60", self.cfg.modified)
        self.sql.assert_not_called()
        self.assertEqual(self.cfg.saves, 0)

    def test_affectation_simple_groupe_et_sauvegarde_normale(self):
        result = p.affecter_groupe("Compte Pro", "15_60", self.cfg.modified)
        row = self.cfg.politique_paiement[0]
        self.assertEqual((row.profil_paiement, row.jours_dette, row.jours_echeance), ("15_60", 30, 60))
        self.assertEqual(self.cfg.saves, 1)
        self.assertNotEqual(result["modified"], self.before.modified)
        self.assertIn("FOR UPDATE", self.sql.call_args.args[0])

    def test_concurrence_et_expected_modified_obligatoire(self):
        for version in (None, "", "version-obsolete"):
            with self.subTest(version=version), self.assertRaises(frappe.TimestampMismatchError):
                p.affecter_groupe("Compte Pro", "15_60", version)
        self.assertEqual(self.cfg.saves, 0)
        self.assertEqual(self.cfg.politique_paiement, self.before.politique_paiement)

    def test_remise_sur_facture_mensuelle_par_client_uniquement(self):
        with self.assertRaises(frappe.ValidationError):
            p.affecter_groupe("Compte Pro", "facture_15_60", self.cfg.modified)
        with patch.object(frappe, "get_cached_value", return_value="Non"), self.assertRaises(frappe.ValidationError):
            p.affecter_client("CLIENT-A", "facture_15_60", self.cfg.modified, remarque="Facture mensuelle")
        with patch.object(frappe, "get_cached_value", return_value="Oui"):
            p.affecter_client("CLIENT-A", "facture_15_60", self.cfg.modified, remarque="Facture mensuelle")
        regle = p._regle(self.cfg.accords_paiement[0])
        self.assertEqual((regle["depart_delai"], regle["jours_dette"], regle["jours_echeance"],
                          p.base_plafond(regle)), ("facture", 15, 60, 30))

    def test_selection_mensuelle_atomique_et_sans_doublons(self):
        noms = ["CLIENT-A", "CLIENT-B", "CLIENT-A"]
        with patch.object(frappe, "get_cached_value", side_effect=["Oui", "Non"]), self.assertRaises(frappe.ValidationError):
            p.affecter_clients(noms, "facture_15_60", self.cfg.modified, remarque="Facturation mensuelle")
        self.assertEqual(self.cfg.accords_paiement, [])
        self.assertEqual(self.cfg.saves, 0)
        with patch.object(frappe, "get_cached_value", return_value="Oui"):
            p.affecter_clients(json.dumps(noms), "facture_15_60", self.cfg.modified, remarque="Même accord mensuel")
        self.assertEqual([r.customer for r in self.cfg.accords_paiement], ["CLIENT-A", "CLIENT-B"])
        self.assertTrue(all(r.profil_paiement == "facture_15_60" for r in self.cfg.accords_paiement))
        self.assertEqual(self.cfg.saves, 1)

    def test_tiers_conserve_base_existante_et_refuse_changement_cache(self):
        p.affecter_groupe("Compte Pro", "tiers_fin_mois", self.cfg.modified)
        row = self.cfg.politique_paiement[0]
        self.assertEqual((row.jours_dette, row.jours_echeance), (30, 100))
        with self.assertRaises(frappe.ValidationError):
            p.affecter_groupe("Compte Pro", "tiers_livraison", self.cfg.modified, jours_base_plafond=90)
        self.assertEqual(self.cfg.saves, 1)

    def test_tiers_sans_regle_exige_base_explicite_zero_possible(self):
        with self.assertRaises(frappe.ValidationError):
            p.affecter_groupe("Quincaillerie", "tiers_livraison", self.cfg.modified)
        self.assertEqual(self.cfg.saves, 0)
        p.affecter_groupe("Quincaillerie", "tiers_livraison", self.cfg.modified, jours_base_plafond=0)
        row = self.cfg.politique_paiement[-1]
        self.assertEqual((row.jours_dette, row.jours_echeance), (0, 0))

    def test_client_prime_et_retrait_retablit_heritage(self):
        p.affecter_client("CLIENT-A", "15_60", self.cfg.modified, remarque="Accord confirmé")
        rule = p._regle_actuelle(self.cfg, "CLIENT-A", "Compte Pro", "2026-12-08")
        self.assertEqual(rule["jours_dette"], 15)
        p.affecter_client("CLIENT-A", "tiers_livraison", self.cfg.modified, remarque="Trois tiers")
        self.assertEqual(p._regle_actuelle(self.cfg, "CLIENT-A", "Compte Pro", "2026-12-08")["jours_dette"], 30)
        p.retirer_client("CLIENT-A", self.cfg.modified)
        self.assertEqual(p._regle_actuelle(self.cfg, "CLIENT-A", "Compte Pro", "2026-12-08")["jours_dette"], 30)
        self.assertEqual(self.cfg.accords_paiement, [])

    def test_fin_inclusive_et_ancien_accord_expire_utilise_groupe(self):
        p.affecter_client("CLIENT-A", "15_60", self.cfg.modified, valable_jusqu_au="2026-12-08", remarque="Accord limité")
        self.assertEqual(p._regle_actuelle(self.cfg, "CLIENT-A", "Compte Pro", "2026-12-08")["jours_dette"], 15)
        self.assertEqual(p._regle_actuelle(self.cfg, "CLIENT-A", "Compte Pro", "2026-12-09")["jours_dette"], 30)
        self.cfg.accords_paiement[0].valable_jusqu_au = "2026-12-07"
        p.affecter_client("CLIENT-A", "tiers_livraison", self.cfg.modified, remarque="Nouvel accord")
        self.assertEqual(self.cfg.accords_paiement[0].jours_dette, 30)

    def test_nouvelle_regle_herite_defaut_et_nouveau_client_base_explicite(self):
        p.affecter_groupe("", "15_30", self.cfg.modified)
        p.affecter_groupe("Quincaillerie", "tiers_livraison", self.cfg.modified)
        self.assertEqual(self.cfg.politique_paiement[-1].jours_dette, 15)
        self.cfg.politique_paiement = self.cfg.politique_paiement[:2]
        self.customers[2].customer_group = "Quincaillerie"
        with self.assertRaises(frappe.ValidationError):
            p.affecter_client("CLIENT-C", "tiers_livraison", self.cfg.modified, remarque="Sans règle")
        p.affecter_client("CLIENT-C", "tiers_livraison", self.cfg.modified, remarque="Base explicite", jours_base_plafond=20)
        self.assertEqual(self.cfg.accords_paiement[-1].jours_dette, 20)

    def test_references_profils_dates_et_note_valides_avant_save(self):
        for kwargs in ({"customer": "absent"}, {"profil_paiement": "inconnu"}, {"remarque": "  "},
                       {"valable_jusqu_au": "2026-02-31"}, {"valable_jusqu_au": "2026-12-07"},
                       {"valable_jusqu_au": "12/12/2026"}, {"remarque": "x" * 1001}):
            args = dict(customer="CLIENT-A", profil_paiement="15_60", expected_modified=self.cfg.modified, remarque="Accord")
            args.update(kwargs)
            with self.subTest(kwargs=kwargs), self.assertRaises(frappe.ValidationError):
                p.affecter_client(**args)
        with self.assertRaises(frappe.ValidationError):
            p.affecter_groupe("absent", "15_60", self.cfg.modified)
        self.assertEqual(self.cfg.saves, 0)

    def test_aucun_mouvement_comptable_commit_sms_ou_schedule(self):
        with patch("frappe.db.commit") as commit, patch("frappe.db.set_value") as update, patch("frappe.new_doc") as new_doc:
            p.affecter_client("CLIENT-B", "tiers_fin_mois", self.cfg.modified, remarque="Accord")
        for mock in (commit, update, new_doc):
            mock.assert_not_called()
        self.assertEqual(self.get_doc.call_args.args, ("Config Prime",))
