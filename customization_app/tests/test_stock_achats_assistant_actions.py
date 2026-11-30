"""Propositions opérationnelles : droits, formulaires natifs et absence de rejeu.

Aucun site, écriture métier, permission ajoutée ni appel IA : toutes les dépendances
métier, documents et transactions sont simulés.
"""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import stock_achats_assistant_actions as A
from customization_app import stock_entrepots as S
from customization_app import transformation_articles as T
from customization_app import analyse_famille as F
from customization_app import inventaire_magasin as I
from customization_app.tests.test_pilotage_assistant_actions import Cache, ValidationError, PermissionError


class Document:
    def __init__(self, **values):
        self.values = {"modified": "2026-11-30 10:00:00", "docstatus": 0, **values}
        self.check_permission = Mock()
        self.run_method = Mock()
        self.insert = Mock(return_value=self)
        self.save = Mock(return_value=self)
        self.submit = Mock(return_value=self)

    def __getattr__(self, key):
        if key in self.values:
            return self.values[key]
        raise AttributeError(key)

    def __setattr__(self, key, value):
        if key == "values" or key in {"check_permission", "run_method", "insert", "save", "submit"}:
            object.__setattr__(self, key, value)
        else:
            self.values[key] = value

    def get(self, key, default=None):
        return self.values.get(key, default)

    def update(self, values):
        self.values.update(values)

    def append(self, key, value):
        self.values.setdefault(key, []).append(deepcopy(value))

    def as_dict(self):
        return deepcopy(self.values)

    def is_new(self):
        return not self.values.get("name")


class TestStockAchatsActions(unittest.TestCase):
    def setUp(self):
        missing = object()
        previous = getattr(frappe.local, "flags", missing)
        def restore_flags():
            if previous is missing:
                if hasattr(frappe.local, "flags"):
                    delattr(frappe.local, "flags")
            else:
                frappe.local.flags = previous
        self.addCleanup(restore_flags)
        frappe.local.flags = frappe._dict(in_test=False)
        self.cache = Cache()
        self.db = Mock()
        self.db.get_value.return_value = None
        self.docs = {}
        self.created = []
        for doctype, name, values in [
            ("Supplier", "SUP", {}), ("Company", "COMP", {}),
            ("Item", "A", {"is_stock_item": 1, "is_purchase_item": 1}),
            ("Item", "B", {"is_stock_item": 1, "is_purchase_item": 1}),
            ("Warehouse", "WH-A", {}), ("Warehouse", "WH-B", {}),
            ("Item Group", "Famille", {}),
            ("Purchase Order", "PO-1", {"docstatus": 1, "status": "To Receive and Bill"}),
            ("Purchase Receipt", "PR-1", {"docstatus": 1}),
            ("Facture Achat a Saisir", "CAP-1", {"statut": "À saisir", "supplier": "SUP", "est_bl": 1}),
            ("Inventaire Magasin", "INV-1", {}),
            ("Stock Entry", "STE-1", {}),
        ]:
            self.docs[(doctype, name)] = Document(doctype=doctype, name=name, **values)
        self.frappe = SimpleNamespace(
            session=SimpleNamespace(user="employee@example.test"), local=SimpleNamespace(site="DEV"),
            cache=self.cache, db=self.db, has_permission=Mock(return_value=True),
            get_doc=Mock(side_effect=self.get_doc), new_doc=Mock(side_effect=self.new_doc),
            ValidationError=ValidationError, PermissionError=PermissionError,
            throw=lambda message, exception: self.throw(message, exception),
        )
        self.enterContext(patch.object(A, "frappe", self.frappe))
        self.enterContext(patch.object(A, "_", side_effect=lambda value: value))
        self.access = self.enterContext(patch.object(A, "_access"))
        self.enabled = self.enterContext(patch.object(A, "_ensure_enabled"))
        self.imposed = self.enterContext(patch.object(A, "_imposed_warehouse", return_value=None))
        self.enterContext(patch.object(A.time, "time", return_value=1000))
        self.native = {}
        for module, name, value in [
            (S, "_responsable", None), (S, "est_responsable", True), (S, "_verifier_entrepot", None),
            (S, "regle_trajet", {"permis": True, "double": False}), (S, "_refuser_trajet", None),
            (S, "_employe_du_trajet", SimpleNamespace(name="EMP-1")), (S, "_champs_validation", True),
            (S, "_quantites", {("A", "WH-A"): 12, ("A", "WH-B"): 3}),
            (S, "creer_transfert", {"name": "STE-1"}), (S, "magasin", "WH-A"),
            (T, "_verifier_acces", None), (T, "simuler", self.simulation()), (T, "valider", {"name": "STE-2"}),
            (F, "_acces", None), (F, "analyser_famille", {"analyse": "AN-1"}), (I, "_acces", None),
        ]:
            self.native[name] = self.enterContext(patch.object(module, name, return_value=value))
        self.mapped = Document(doctype="Purchase Receipt", supplier="SUP", items=[{"item_code": "A", "qty": 2, "rate": 5}])
        self.mapper = self.enterContext(patch.object(A, "_purchase_map", return_value=self.mapped))

    @staticmethod
    def throw(message, exception):
        raise exception(message)

    @staticmethod
    def simulation():
        return {"valide": True, "consommes": [{"item_code": "A", "qty": 2, "warehouse": "WH-A", "stock": 12, "taux": 5}],
                "obtenus": [{"item_code": "B", "qty": 1, "warehouse": "WH-A", "stock": 0, "taux": 10}],
                "total_consomme": 10, "total_obtenu": 10, "alertes": []}

    def get_doc(self, doctype, name=None):
        if isinstance(doctype, dict):
            doc = Document(**doctype)
            self.created.append(doc)
            return doc
        return self.docs[(doctype, name)]

    def new_doc(self, doctype):
        doc = Document(doctype=doctype, items=[])
        self.created.append(doc)
        return doc

    def transfer(self, **overrides):
        return {"source": "WH-A", "target": "WH-B", "items": [{"item_code": "A", "qty": 2}], **overrides}

    def transformation(self):
        return {"warehouse": "WH-A", "consumed": [{"item_code": "A", "qty": 2}], "produced": [{"item_code": "B", "qty": 1}]}

    def po(self):
        return {"supplier": "SUP", "company": "COMP", "schedule_date": "2026-12-15", "items": [{"item_code": "A", "qty": 2}]}

    def prepare_transfer(self):
        return A.prepare("prepare_transfer", self.transfer())

    def record(self, proposal):
        return self.cache.values[A._key(proposal["token"])]

    def test_catalogue_ferme_sans_methode_doctype_ou_sql_libre(self):
        catalogue = A.catalog()
        self.assertEqual(len(catalogue), 8)
        for entry in catalogue:
            self.assertFalse(entry["parameters"]["additionalProperties"])
            self.assertFalse(set(entry["parameters"]["properties"]) & {"method", "doctype", "sql", "ignore_permissions"})
        with self.assertRaises(ValidationError):
            A.prepare("execute_sql", {"sql": "delete"})

    def test_aucune_action_ni_document_enregistre_a_la_preparation(self):
        for name, args in [("prepare_transfer", self.transfer()), ("prepare_transformation", self.transformation()),
                           ("launch_family_analysis", {"item_group": "Famille"}), ("open_inventory", {})]:
            proposal = A.prepare(name, args)
            self.assertEqual(proposal["kind"], A.KIND)
            self.assertEqual(proposal["expires_at"], 1600)
            self.assertTrue(proposal["changes"])
        for name in ("creer_transfert", "valider", "analyser_famille"):
            self.native[name].assert_not_called()
        self.assertFalse(self.created)
        self.db.commit.assert_not_called()

    def test_parametres_arbitraires_quantites_invalides_et_doublons_refuses(self):
        for qty in (True, 0, -1, float("nan"), float("inf"), 0.1234567, "2"):
            with self.subTest(qty=qty), self.assertRaises(ValidationError):
                A.prepare("prepare_transfer", self.transfer(items=[{"item_code": "A", "qty": qty}]))
        for items in ([{"item_code": "A", "qty": 2, "rate": 99}],
                      [{"item_code": "A", "qty": 1}, {"item_code": "A", "qty": 2}],
                      [{"item_code": "A", "qty": 1, "warehouse": "WH-B"}]):
            with self.assertRaises(ValidationError):
                A.prepare("prepare_transfer", self.transfer(items=items))
        with self.assertRaises(ValidationError):
            A.prepare("launch_family_analysis", {"item_group": "Famille", "ia": 1})
        self.assertFalse(self.cache.values)

    def test_commande_en_memoire_prix_calcules_nativement_sans_sauvegarde(self):
        proposal = A.prepare("prepare_purchase_order", self.po())
        self.assertEqual(proposal["confirmation_label"], "Vérifier le brouillon")
        receipt = A.confirm(proposal["token"])
        self.assertEqual(receipt["kind"], "open_form")
        self.assertEqual(receipt["open_form"]["doc"]["items"][0]["qty"], 2)
        self.assertEqual(receipt["open_form"]["doc"]["__islocal"], 1)
        self.assertIn("aucune écriture", receipt["message"])
        for doc in self.created:
            doc.insert.assert_not_called()
            doc.save.assert_not_called()
            doc.submit.assert_not_called()
        self.created[-1].run_method.assert_any_call("set_missing_values")
        self.created[-1].run_method.assert_any_call("calculate_taxes_and_totals")
        self.db.commit.assert_not_called()

    def test_reception_mapping_natif_et_source_soumise(self):
        proposal = A.prepare("prepare_purchase_receipt", {"purchase_order": "PO-1"})
        A.confirm(proposal["token"])
        self.mapper.assert_called_with("Purchase Receipt", "Purchase Order", "PO-1")
        self.mapped.insert.assert_not_called()
        self.docs[("Purchase Order", "PO-1")].docstatus = 0
        with self.assertRaises(ValidationError):
            A.prepare("prepare_purchase_receipt", {"purchase_order": "PO-1"})

    def test_facture_une_source_unique_et_mapping_du_recu(self):
        self.mapped.doctype = "Purchase Invoice"
        proposal = A.prepare("prepare_purchase_invoice", {"purchase_receipt": "PR-1"})
        A.confirm(proposal["token"])
        self.mapper.assert_called_with("Purchase Invoice", "Purchase Receipt", "PR-1")
        for args in ({}, {"purchase_order": "PO-1", "purchase_receipt": "PR-1"}):
            with self.assertRaises(ValidationError):
                A.prepare("prepare_purchase_invoice", args)

    def test_capture_bl_prefill_commande_et_facture_prefill_facture(self):
        proposal = A.prepare("open_purchase_capture", {"name": "CAP-1"})
        result = A.confirm(proposal["token"])["open_form"]
        self.assertEqual(result["doctype"], "Purchase Order")
        self.assertEqual(result["doc"]["custom_fiche_caisse"], "CAP-1")
        source = self.docs[("Facture Achat a Saisir", "CAP-1")]
        source.update({"est_bl": 0, "numero_facture": "F-TEST", "date_facture": "2026-11-29"})
        proposal = A.prepare("open_purchase_capture", {"name": "CAP-1"})
        result = A.confirm(proposal["token"])["open_form"]
        self.assertEqual(result["doctype"], "Purchase Invoice")
        self.assertEqual(result["doc"]["bill_no"], "F-TEST")
        self.assertEqual(result["doc"]["bill_date"], "2026-11-29")
        self.assertNotIn("paid_amount", result["doc"])
        source.save.assert_not_called()

    def test_capture_deja_liee_ouvre_piece_existante(self):
        self.docs[("Facture Achat a Saisir", "CAP-1")].purchase_order = "PO-1"
        proposal = A.prepare("open_purchase_capture", {"name": "CAP-1"})
        result = A.confirm(proposal["token"])
        self.assertEqual(result["route"], ["Form", "Purchase Order", "PO-1"])
        self.frappe.new_doc.assert_not_called()

    def test_inventaire_conserve_parcours_natif_sans_comptage_ni_cloture(self):
        proposal = A.prepare("open_inventory", {})
        result = A.confirm(proposal["token"])
        self.assertEqual(result["route_options"], {"onglet": "inventaire"})
        self.assertFalse(self.created)
        with self.assertRaises(ValidationError):
            A.prepare("open_inventory", {"name": "INV-1", "comptes": {"A": 0}})

    def test_droits_retires_entre_preparation_et_confirmation(self):
        proposal = self.prepare_transfer()
        self.frappe.has_permission.return_value = False
        with self.assertRaises(PermissionError):
            A.confirm(proposal["token"])
        self.native["creer_transfert"].assert_not_called()
        self.assertFalse(self.created)

    def test_garde_commune_bloque_tout_acces_direct(self):
        self.access.side_effect = PermissionError("disabled")
        with self.assertRaises(PermissionError):
            A.prepare("prepare_transfer", self.transfer())
        with self.assertRaises(PermissionError):
            A.confirm("x" * 40)
        self.native["_responsable"].assert_not_called()

    def test_user_site_expiration_et_annulation(self):
        proposal = self.prepare_transfer()
        self.frappe.session.user = "other@example.test"
        with self.assertRaises(PermissionError):
            A.confirm(proposal["token"])
        self.frappe.session.user = "employee@example.test"
        self.frappe.local.site = "OTHER"
        with self.assertRaises(PermissionError):
            A.confirm(proposal["token"])
        self.frappe.local.site = "DEV"
        with patch.object(A.time, "time", return_value=1601), self.assertRaises(ValidationError):
            A.confirm(proposal["token"])
        self.assertEqual(A.cancel(proposal["token"])["status"], "cancelled")
        with self.assertRaises(ValidationError):
            A.confirm(proposal["token"])
        self.native["creer_transfert"].assert_not_called()

    def test_stock_ou_version_change_exige_nouvelle_proposition(self):
        proposal = self.prepare_transfer()
        self.native["_quantites"].return_value = {("A", "WH-A"): 11}
        with self.assertRaisesRegex(ValidationError, "changé"):
            A.confirm(proposal["token"])
        self.native["creer_transfert"].assert_not_called()
        self.native["_quantites"].return_value = {("A", "WH-A"): 12, ("A", "WH-B"): 3}
        self.docs[("Item", "A")].modified = "2026-11-30 11:00:00"
        with self.assertRaisesRegex(ValidationError, "changé"):
            A.confirm(proposal["token"])

    def test_tarif_mapping_modifie_exige_nouvelle_proposition(self):
        proposal = A.prepare("prepare_purchase_receipt", {"purchase_order": "PO-1"})
        self.mapped.values["items"][0]["rate"] = 6
        with self.assertRaisesRegex(ValidationError, "changé"):
            A.confirm(proposal["token"])
        self.db.commit.assert_not_called()

    def test_transfert_natif_avec_double_validation_preservee(self):
        self.native["regle_trajet"].return_value = {"permis": True, "double": True}
        self.native["creer_transfert"].return_value = {"name": "STE-1", "en_attente": True}
        proposal = self.prepare_transfer()
        self.assertIn("double validation", str(proposal["changes"]))
        result = A.confirm(proposal["token"])
        self.assertTrue(result["pending_validation"])
        self.native["creer_transfert"].assert_called_once_with("WH-A", "WH-B", [{"item_code": "A", "qte": 2}], remarque=None)
        self.assertEqual(self.db.commit.call_count, 2)

    def test_double_validation_incomplete_ne_peut_pas_devenir_soumission_directe(self):
        self.native["regle_trajet"].return_value = {"permis": True, "double": True}
        self.native["_champs_validation"].return_value = False
        with self.assertRaisesRegex(ValidationError, "double validation"):
            self.prepare_transfer()
        self.native["creer_transfert"].assert_not_called()

    def test_double_validation_controlee_apres_appel_natif_aussi(self):
        self.native["regle_trajet"].return_value = {"permis": True, "double": True}
        proposal = self.prepare_transfer()
        # Changement concurrent de configuration dans le service natif.
        self.native["creer_transfert"].return_value = {"name": "STE-1"}
        with self.assertRaisesRegex(ValidationError, "double validation"):
            A.confirm(proposal["token"])
        self.db.rollback.assert_called_once()
        self.assertEqual(self.record(proposal)["status"], "pending")

    def test_recu_cache_ne_contourne_pas_droits_document_revoques(self):
        proposal = self.prepare_transfer()
        A.confirm(proposal["token"])
        self.docs[("Stock Entry", "STE-1")].check_permission.side_effect = PermissionError("révoqué")
        with self.assertRaises(PermissionError):
            A.confirm(proposal["token"])
        self.native["creer_transfert"].assert_called_once()

    def test_rejeu_confirme_est_idempotent_et_annulation_impossible(self):
        proposal = self.prepare_transfer()
        first = A.confirm(proposal["token"])
        second = A.confirm(proposal["token"])
        self.assertEqual(first["name"], second["name"])
        self.assertTrue(second["already_applied"])
        self.native["creer_transfert"].assert_called_once()
        with self.assertRaises(ValidationError):
            A.cancel(proposal["token"])

    def test_erreur_native_annule_transaction_sans_recu_applique(self):
        proposal = self.prepare_transfer()
        self.native["creer_transfert"].side_effect = ValidationError("stock")
        with self.assertRaises(ValidationError):
            A.confirm(proposal["token"])
        self.db.rollback.assert_called_once()
        self.db.commit.assert_called_once()  # engagement durable, pas de reçu de succès
        self.assertEqual(self.record(proposal)["status"], "pending")

    def test_recu_sql_recupere_si_redis_perdu_apres_commit(self):
        proposal = self.prepare_transfer()
        self.cache.fail_store = True
        result = A.confirm(proposal["token"])
        audit = self.created[-1]
        self.assertEqual(json.loads(audit.content)["receipt"]["name"], result["name"])
        self.docs[("Comment", "AUDIT-1")] = audit
        self.db.get_value.return_value = "AUDIT-1"
        result = A.confirm(proposal["token"])
        self.assertTrue(result["already_applied"])
        self.native["creer_transfert"].assert_called_once()

    def test_operation_engagee_sans_recu_ne_peut_pas_etre_rejouee(self):
        proposal = A.prepare("launch_family_analysis", {"item_group": "Famille"})
        self.docs[("Comment", "AUDIT-1")] = Document(content=json.dumps({"status": "started"}))
        self.db.get_value.return_value = "AUDIT-1"
        with self.assertRaisesRegex(ValidationError, "ne sera pas rejouée"):
            A.confirm(proposal["token"])
        self.native["analyser_famille"].assert_not_called()

    def test_transformation_simule_puis_valide_nativement_sans_taux_arbitraire(self):
        proposal = A.prepare("prepare_transformation", self.transformation())
        result = A.confirm(proposal["token"])
        self.assertEqual(result["name"], "STE-2")
        self.assertEqual(self.native["simuler"].call_count, 2)
        self.native["valider"].assert_called_once_with([{"item_code": "A", "qty": 2}], [{"item_code": "B", "qty": 1}], warehouse="WH-A", remarque=None)

    def test_transformation_invalide_ou_stock_change_est_refusee(self):
        proposal = A.prepare("prepare_transformation", self.transformation())
        sim = self.simulation()
        sim["consommes"][0]["stock"] = 11
        self.native["simuler"].return_value = sim
        with self.assertRaisesRegex(ValidationError, "changé"):
            A.confirm(proposal["token"])
        self.native["simuler"].return_value = {"valide": False}
        with self.assertRaises(ValidationError):
            A.prepare("prepare_transformation", self.transformation())
        self.native["valider"].assert_not_called()

    def test_analyse_famille_force_sans_ia(self):
        proposal = A.prepare("launch_family_analysis", {"item_group": "Famille", "months": 6, "end_date": "2026-11-30"})
        result = A.confirm(proposal["token"])
        self.native["analyser_famille"].assert_called_once_with(groupe="Famille", entrepot="WH-A", mois=6, fin="2026-11-30", ia=0)
        self.assertEqual(result["doctype"], "Analyse Famille Stock")

    def test_catalogue_filtre_droits_sans_message_utilisateur(self):
        self.frappe.local.message_log = ["message antérieur"]
        def denied():
            self.frappe.local.message_log.append("permission refusée")
            raise PermissionError("refus")
        self.native["_responsable"].side_effect = denied
        names = {entry["name"] for entry in A.catalog()}
        self.assertNotIn("prepare_transfer", names)
        self.assertIn("prepare_purchase_order", names)
        self.assertEqual(self.frappe.local.message_log, ["message antérieur"])

    def test_reglage_desactive_bloque_prepare_et_confirm_mais_pas_annuler(self):
        proposal = self.prepare_transfer()
        self.enabled.side_effect = ValidationError("désactivé")
        with self.assertRaises(ValidationError):
            A.prepare("open_inventory", {})
        with self.assertRaises(ValidationError):
            A.confirm(proposal["token"])
        self.assertEqual(A.cancel(proposal["token"])["status"], "cancelled")
        self.native["creer_transfert"].assert_not_called()

    def test_entrepot_impose_refuse_sources_hors_perimetre_et_capture_sans_piece(self):
        self.imposed.return_value = "WH-B"
        for name, args in [("prepare_transfer", self.transfer()), ("prepare_transformation", self.transformation()),
                           ("prepare_purchase_receipt", {"purchase_order": "PO-1"}), ("open_purchase_capture", {"name": "CAP-1"})]:
            with self.subTest(name=name), self.assertRaises(PermissionError):
                A.prepare(name, args)
        self.mapper.assert_not_called()
        self.native["creer_transfert"].assert_not_called()

    def test_source_achat_verifie_articles_et_entrepots_lies(self):
        source = self.docs[("Purchase Order", "PO-1")]
        source.values["items"] = [{"item_code": "A", "warehouse": "WH-A"}]
        self.docs[("Warehouse", "WH-A")].check_permission.side_effect = PermissionError("entrepôt")
        with self.assertRaises(PermissionError):
            A.prepare("prepare_purchase_receipt", {"purchase_order": "PO-1"})
        self.mapper.assert_not_called()

    def test_transformation_ne_revele_pas_valorisation_hors_responsable(self):
        self.native["est_responsable"].return_value = False
        proposal = A.prepare("prepare_transformation", self.transformation())
        self.assertNotIn("Valeur consommée estimée", [change["label"] for change in proposal["changes"]])
        self.assertNotIn("simulation", proposal)

    def test_cache_indisponible_et_verrou_empechent_confirmation(self):
        self.cache.fail_store = True
        with self.assertRaises(ValidationError):
            self.prepare_transfer()
        self.cache.fail_store = False
        proposal = self.prepare_transfer()
        self.cache.busy = True
        with self.assertRaisesRegex(ValidationError, "déjà en cours"):
            A.confirm(proposal["token"])
        self.native["creer_transfert"].assert_not_called()


if __name__ == "__main__":
    unittest.main()
