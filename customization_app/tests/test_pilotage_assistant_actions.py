"""Confirmation humaine : droits, versions, transactions et absence de rejeu.

Toutes les écritures et tous les accès au site sont simulés dans ces tests.
"""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe

from customization_app import pilotage_assistant_actions as A


class ValidationError(Exception):
    pass


class PermissionError(ValidationError):
    pass


class Cache:
    def __init__(self):
        self.values = {}
        self.ttls = {}
        self.busy = False
        self.fail_store = False

    def set_value(self, key, value, expires_in_sec=None):
        if not self.fail_store:
            self.values[key] = deepcopy(value)
            self.ttls[key] = expires_in_sec

    def get_value(self, key, **kwargs):
        return deepcopy(self.values.get(key))

    def make_key(self, key):
        return "DEV|" + key

    def lock(self, key, **kwargs):
        cache = self

        class Lock:
            def __enter__(self):
                if cache.busy:
                    raise A.LockError("busy")
                return self

            def __exit__(self, *args):
                return False

        return Lock()


class Document:
    def __init__(self, **values):
        self.__dict__.update(values)
        self.check_permission = Mock()
        self.comment = SimpleNamespace(name="COMMENT-AUDIT", db_set=Mock())
        self.add_comment = Mock(return_value=self.comment)

    def update(self, values):
        self.__dict__.update(values)


class TestAssistantActions(unittest.TestCase):
    def setUp(self):
        from customization_app import stock_achats_assistant_access
        self.enterContext(patch.object(stock_achats_assistant_access, "_magasinier", return_value=None))
        missing = object()
        original_flags = getattr(frappe.local, "flags", missing)

        def restore_flags():
            if original_flags is missing:
                if hasattr(frappe.local, "flags"):
                    delattr(frappe.local, "flags")
            else:
                frappe.local.flags = original_flags

        self.addCleanup(restore_flags)
        frappe.local.flags = frappe._dict(in_test=False)
        self.cache = Cache()
        self.db = Mock()
        self.db.get_value.return_value = None
        self.current = {
            "source_list": "LCI-2026-00295", "container_no": 2,
            "tracking_name": "CIP-EXISTING", "modified": "2026-11-29 12:00:00",
            "source_version": "source-version", "warehouse": "Magasins - A&S",
            "status": "Confirmé", "arrival_date": "2027-02-20",
            "available_date": "2027-03-27", "included_in_analysis": True,
        }
        self.saved = dict(self.current, available_date="2027-04-05", modified="2026-11-29 12:01:00")
        self.doc = Document(**self.current)
        self.frappe = SimpleNamespace(
            session=SimpleNamespace(user="koubaawassim@gmail.com"),
            local=SimpleNamespace(site="mysite.localhost"),
            cache=self.cache, db=self.db, ValidationError=ValidationError,
            PermissionError=PermissionError, get_doc=Mock(return_value=self.doc),
            new_doc=Mock(return_value=Document()),
            throw=lambda message, exception: self._throw(message, exception),
        )
        self.enterContext(patch.object(A, "frappe", self.frappe))
        self.enterContext(patch.object(A, "_", side_effect=lambda value: value))
        self.enterContext(patch.object(A.time, "time", return_value=1000))
        self.manage = self.enterContext(patch.object(A.S, "_manage"))
        self.access = self.enterContext(patch.object(A.S, "_access"))
        self.enabled = self.enterContext(patch.object(A, "_ensure_enabled"))
        self.read = self.enterContext(patch.object(A.C, "get_import_container", return_value=self.current))
        self.save = self.enterContext(patch.object(A.C, "save_import_container", return_value=self.saved))
        self.validate = self.enterContext(patch.object(A.C, "validate_container"))

    @staticmethod
    def _throw(message, exception):
        raise exception(message)

    def action(self, **changes):
        return {"kind": "update_container", "source_list": "LCI-2026-00295", "container_no": 2,
                "changes": changes or {"available_date": "2027-04-05"}}

    def prepare(self, **changes):
        return A.prepare_container_update(self.action(**changes))

    def record(self, proposal):
        return self.cache.values[A._token_key(proposal["token"])]

    def test_preparation_preserve_autres_champs_et_ne_sauvegarde_rien(self):
        original = deepcopy(self.current)
        proposal = self.prepare()
        self.assertEqual(proposal["changes"], [{"field": "available_date", "label": "Disponibilité magasin",
            "before": "2027-03-27", "after": "2027-04-05"}])
        self.assertEqual(proposal["expires_in"], 600)
        record = self.record(proposal)
        self.assertEqual(set(record["values"]), set(A.C.EDITABLE) | {
            "source_list", "container_no", "modified", "source_version"})
        self.assertEqual(record["values"]["arrival_date"], original["arrival_date"])
        self.assertEqual(record["values"]["warehouse"], original["warehouse"])
        self.assertEqual(record["values"]["modified"], original["modified"])
        self.assertEqual(record["user"], self.frappe.session.user)
        self.assertEqual(record["site"], "mysite.localhost")
        self.assertEqual(self.current, original)
        self.doc.check_permission.assert_called_once_with("write")
        self.validate.assert_called_once_with(self.doc)
        self.save.assert_not_called()
        self.db.commit.assert_not_called()
        self.doc.add_comment.assert_not_called()

    def test_nouveau_suivi_exige_permission_creation(self):
        self.current.update(tracking_name=None, modified=None, status="À confirmer")
        self.prepare(status="Confirmé")
        doc = self.frappe.new_doc.return_value
        doc.check_permission.assert_called_once_with("create")
        self.assertEqual(doc.name, A.C.container_name("LCI-2026-00295", 2))
        self.save.assert_not_called()

    def test_proposition_signale_la_portee_et_la_revalidation_des_lots(self):
        self.current.update(counts={"total": 34}, requires_revalidation=True)
        proposal = self.prepare()
        self.assertIn("34 lots", proposal["summary"])
        self.assertIn("revalidé", proposal["summary"])

    def test_champs_hors_perimetre_et_valeurs_invalides_refuses(self):
        bad = [dict(qty=100), dict(source_version="spoof"), dict(available_date="5 avril"),
               dict(arrival_date="2027-02-30"), dict(available_date=True),
               dict(included_in_analysis="0"), dict(included_in_analysis=2),
               dict(status="Réceptionné"), dict(warehouse=" Magasins - A&S ")]
        for changes in bad:
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.prepare(**changes)
        self.read.assert_not_called()
        self.save.assert_not_called()
        self.assertFalse(self.cache.values)

    def test_aucun_jeton_pour_action_inconnue_ou_sans_changement(self):
        action = self.action()
        action["kind"] = "create_purchase"
        with self.assertRaises(ValidationError):
            A.prepare_container_update(action)
        with self.assertRaises(ValidationError):
            self.prepare(available_date=self.current["available_date"])
        self.assertFalse(self.cache.values)

    def test_droits_et_validation_native_refusent_avant_proposition(self):
        self.manage.side_effect = PermissionError("Lecture seule")
        with self.assertRaises(PermissionError):
            self.prepare()
        self.read.assert_not_called()
        self.manage.side_effect = None
        self.doc.check_permission.side_effect = PermissionError("Droit natif retiré")
        with self.assertRaises(PermissionError):
            self.prepare()
        self.doc.check_permission.side_effect = None
        self.validate.side_effect = ValidationError("Date avant départ")
        with self.assertRaises(ValidationError):
            self.prepare()
        self.assertFalse(self.cache.values)
        self.save.assert_not_called()

    def test_confirmation_utilise_payload_serveur_et_trace_auteur(self):
        proposal = self.prepare()
        expected = deepcopy(self.record(proposal)["values"])
        proposal["changes"][0]["after"] = "2030-01-01"  # Le retour UI n'est pas l'autorité.
        result = A.confirm_action(proposal["token"])
        self.save.assert_called_once_with(expected)
        self.db.commit.assert_called_once()
        self.assertEqual(result["status"], "applied")
        self.assertFalse(result["already_applied"])
        audit = self.doc.add_comment.call_args.kwargs["text"]
        self.assertIn("koubaawassim@gmail.com", audit)
        self.assertIn("2027-03-27 → 2027-04-05", audit)
        self.doc.comment.db_set.assert_called_once_with(
            "subject", A._marker(proposal["token"]), update_modified=False)
        self.assertEqual(result["audit_name"], "COMMENT-AUDIT")
        self.assertEqual(self.cache.ttls[A._token_key(proposal["token"])], A.RECEIPT_TTL)

    def test_rejeu_renvoie_recu_sans_seconde_ecriture(self):
        proposal = self.prepare()
        first = A.confirm_action(proposal["token"])
        second = A.confirm_action(proposal["token"])
        self.assertTrue(second["already_applied"])
        self.assertEqual(first["audit_name"], second["audit_name"])
        self.save.assert_called_once()
        self.db.commit.assert_called_once()
        self.assertEqual(self.manage.call_count, 3)

    def test_utilisateur_site_expiration_et_role_reverifies(self):
        proposal = self.prepare()
        token = proposal["token"]
        self.frappe.session.user = "hedi.ibidhi@gmail.com"
        with self.assertRaises(PermissionError):
            A.confirm_action(token)
        self.frappe.session.user = "koubaawassim@gmail.com"
        self.frappe.local.site = "another.localhost"
        with self.assertRaises(PermissionError):
            A.confirm_action(token)
        self.frappe.local.site = "mysite.localhost"
        self.record(proposal)["expires_at"] = 999
        with self.assertRaises(ValidationError):
            A.confirm_action(token)
        self.record(proposal)["expires_at"] = 1600
        self.manage.side_effect = PermissionError("Rôle retiré")
        with self.assertRaises(PermissionError):
            A.confirm_action(token)
        self.save.assert_not_called()

    def test_confirmation_inconnue_ou_deja_en_cours_ne_sauvegarde_pas(self):
        with self.assertRaises(ValidationError):
            A.confirm_action("invalide")
        with self.assertRaises(ValidationError):
            A.confirm_action("x" * 43)
        proposal = self.prepare()
        self.cache.busy = True
        with self.assertRaisesRegex(ValidationError, "déjà en cours"):
            A.confirm_action(proposal["token"])
        self.save.assert_not_called()

    def test_version_perimee_ou_audit_en_echec_annule_transaction(self):
        proposal = self.prepare()
        self.save.side_effect = ValidationError("Version périmée")
        with self.assertRaises(ValidationError):
            A.confirm_action(proposal["token"])
        self.db.commit.assert_not_called()
        self.doc.add_comment.assert_not_called()
        self.db.rollback.assert_called_once()
        self.save.side_effect = None
        self.doc.add_comment.side_effect = ValidationError("Audit indisponible")
        with self.assertRaises(ValidationError):
            A.confirm_action(proposal["token"])
        self.db.commit.assert_not_called()
        self.assertEqual(self.db.rollback.call_count, 2)
        self.assertEqual(self.record(proposal)["status"], "pending")

    def test_reprise_apres_commit_sql_et_echec_cache_ne_rejoue_pas(self):
        proposal = self.prepare()
        self.cache.fail_store = True
        first = A.confirm_action(proposal["token"])
        self.assertEqual(first["status"], "applied")
        self.assertEqual(self.record(proposal)["status"], "pending")
        self.cache.fail_store = False
        self.db.get_value.return_value = "COMMENT-AUDIT"
        second = A.confirm_action(proposal["token"])
        self.assertTrue(second["already_applied"])
        self.save.assert_called_once()
        self.db.commit.assert_called_once()

    def test_annulation_proposition_empeche_confirmation(self):
        proposal = self.prepare()
        result = A.cancel_action(proposal["token"])
        self.assertEqual(result["status"], "cancelled")
        with self.assertRaises(ValidationError):
            A.confirm_action(proposal["token"])
        self.save.assert_not_called()
        self.db.commit.assert_not_called()

    def test_annulation_ne_defait_pas_action_deja_enregistree(self):
        proposal = self.prepare()
        A.confirm_action(proposal["token"])
        with self.assertRaisesRegex(ValidationError, "déjà enregistrée"):
            A.cancel_action(proposal["token"])
        self.save.assert_called_once()

    def test_cache_indisponible_ne_presente_pas_confirmation_fantome(self):
        self.cache.fail_store = True
        with self.assertRaisesRegex(ValidationError, "conservée"):
            self.prepare()
        self.save.assert_not_called()

    def test_routes_legacy_refusent_hors_liste_avant_roles_cache_et_ecriture(self):
        self.frappe.get_roles = Mock(return_value=["System Manager", "Pilotage stock achats"])
        with patch.object(A, "_token_key") as token_key, patch.object(A, "_load") as load:
            for user in ("Administrator", "Guest", "nejib@example.test", "sadokaquaworld@gmail.com.attacker.test"):
                self.frappe.session.user = user
                for call in (self.prepare, lambda: A.confirm_action("x" * 43), lambda: A.cancel_action("x" * 43)):
                    with self.subTest(user=user, endpoint=call), self.assertRaises(PermissionError):
                        call()
            token_key.assert_not_called()
            load.assert_not_called()
        self.manage.assert_not_called()
        self.access.assert_not_called()
        self.enabled.assert_not_called()
        self.read.assert_not_called()
        self.save.assert_not_called()
        self.assertFalse(self.cache.values)

    def test_liste_nominative_ne_donne_pas_le_droit_de_gerer_les_imports(self):
        self.manage.side_effect = PermissionError("Gestion import interdite")
        for user in ("hedi.ibidhi@gmail.com", "sadokaquaworld@gmail.com"):
            self.frappe.session.user = user
            with self.subTest(user=user), self.assertRaisesRegex(PermissionError, "Gestion import interdite"):
                self.prepare()
        self.assertEqual(self.manage.call_count, 2)
        self.read.assert_not_called()
        self.save.assert_not_called()

    def test_desactivation_apres_proposition_bloque_ecriture_mais_pas_annulation(self):
        proposal = self.prepare()
        self.enabled.side_effect = ValidationError("Assistant désactivé")
        with self.assertRaisesRegex(ValidationError, "désactivé"):
            A.confirm_action(proposal["token"])
        self.assertEqual(A.cancel_action(proposal["token"])["status"], "cancelled")
        self.save.assert_not_called()
        self.db.commit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
