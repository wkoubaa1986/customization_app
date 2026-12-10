from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import Mock, patch

import frappe
from customization_app import repartition_commerciale as R


class TestAffectation(TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.docs = {}
        self.versions = {"A": "v1", "B": "v2"}
        for nom, version in self.versions.items():
            doc = Mock(name=nom, modified=version, disabled=0, docstatus=0, customer_group="Quincaillerie")
            doc.meta.get_field.return_value.read_only = 0
            doc.name = nom
            doc.sales_team = []
            doc.set.side_effect = lambda field, rows, doc=doc: setattr(doc, field, [frappe._dict(r) for r in rows])
            self.docs[nom] = doc
        stack.enter_context(patch.object(R, "_guard"))
        stack.enter_context(patch.object(frappe, "get_doc", side_effect=lambda dt, nom, **k: self.docs[nom]))
        stack.enter_context(patch.object(frappe, "clear_document_cache"))
        def refuser(message, exc=frappe.ValidationError):
            raise exc(message)
        stack.enter_context(patch.object(frappe, "throw", side_effect=refuser))
        self.db = stack.enter_context(patch.object(frappe, "db", new=Mock()))
        self.db.get_value.return_value = frappe._dict(enabled=1, is_group=0)

    def appliquer(self):
        return R.affecter(["B", "A"], "Vendeur", self.versions)

    def test_remplace_une_equipe_et_preserve_les_fiches_deja_affectees(self):
        self.docs["A"].sales_team = [frappe._dict(sales_person=n, allocated_percentage=50) for n in ("V1", "V2")]
        self.docs["B"].sales_team = [frappe._dict(sales_person="Vendeur", allocated_percentage=100)]
        res = self.appliquer()
        self.assertEqual(res["modifies"], 1)
        self.assertTrue(all(l["equipe"] == [{"nom": "Vendeur", "part": 100}] for l in res["lignes"]))
        self.docs["B"].update_child_table.assert_not_called()
        self.docs["A"].update_child_table.assert_called_once_with("sales_team")
        self.docs["A"].save_version.assert_called_once()

    def test_version_ou_permission_invalide_sur_le_second_client(self):
        self.docs["B"].modified = "autre"
        with self.assertRaises(frappe.TimestampMismatchError):
            self.appliquer()
        self.docs["B"].modified = "v2"
        self.docs["B"].has_permission.return_value = False
        with self.assertRaises(frappe.PermissionError):
            self.appliquer()
        self.docs["A"].update_child_table.assert_not_called()

    def test_echec_du_second_enregistrement_annule_le_lot(self):
        self.docs["B"].save_version.side_effect = frappe.ValidationError("Journal indisponible")
        with self.assertRaises(frappe.ValidationError):
            self.appliquer()
        self.docs["A"].update_child_table.assert_called_once()
        self.db.rollback.assert_called_once_with(save_point=self.db.savepoint.call_args.args[0])

    def test_commercial_desactive_et_client_hors_perimetre(self):
        self.db.get_value.return_value.enabled = 0
        with self.assertRaises(frappe.ValidationError):
            self.appliquer()
        self.db.get_value.return_value.enabled = 1
        self.docs["B"].customer_group = "Particulier"
        with self.assertRaises(frappe.ValidationError):
            self.appliquer()
        self.docs["A"].update_child_table.assert_not_called()
