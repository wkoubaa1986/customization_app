"""Patch d'accès au pilotage : exécutable sans site ni écriture réelle."""

import ast
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from customization_app.patches import attribuer_role_pilotage_stock_achats as migration


COMPTES = {
    "sadokaquaworld@gmail.com",
    "hedi.ibidhi@gmail.com",
    "koubaawassim@gmail.com",
    "aquaworld.servicing@gmail.com",
}


class TestPilotageAccessPatch(unittest.TestCase):
    def setUp(self):
        self.roles = {migration.ROLE}
        self.users = {name: {"name": name, "enabled": 1, "user_type": "System User"} for name in COMPTES}
        self.grants = []
        self.inserted = []
        self.frappe = SimpleNamespace(
            db=SimpleNamespace(exists=Mock(side_effect=self.exists)),
            get_doc=Mock(side_effect=self.get_doc),
            clear_cache=Mock(),
        )
        context = patch.object(migration, "frappe", self.frappe)
        context.start()
        self.addCleanup(context.stop)

    def grant(self, user, role=None, parenttype="User"):
        return {"parent": user, "parenttype": parenttype, "parentfield": "roles", "role": role or migration.ROLE}

    def exists(self, doctype, filters):
        if doctype == "Role":
            return filters in self.roles
        if doctype == "User":
            row = self.users.get(filters["name"], {})
            return all(row.get(key) == value for key, value in filters.items())
        if doctype == "Has Role":
            return any(all(row.get(key) == value for key, value in filters.items()) for row in self.grants)
        self.fail(f"Lecture imprévue : {doctype}")

    def get_doc(self, values):
        def insert(ignore_permissions=False):
            self.assertTrue(ignore_permissions)
            self.inserted.append(dict(values))
            if values["doctype"] == "Role":
                self.roles.add(values["role_name"])
            elif values["doctype"] == "Has Role":
                self.grants.append({key: value for key, value in values.items() if key != "doctype"})
            else:
                self.fail(f"Écriture imprévue : {values['doctype']}")
        return SimpleNamespace(insert=insert)

    def holders(self):
        return {row["parent"] for row in self.grants
                if row["role"] == migration.ROLE and row["parenttype"] == "User"}

    def test_existing_role_grants_exactly_four_accounts_and_preserves_other_rights(self):
        self.users["autre@example.com"] = {"name": "autre@example.com", "enabled": 1, "user_type": "System User"}
        preserved = [self.grant("koubaawassim@gmail.com"), self.grant("autre@example.com", "Stock User")]
        self.grants.extend(preserved)
        migration.execute()
        self.assertEqual(self.holders(), COMPTES)
        self.assertEqual(len(self.inserted), 3)
        for row in preserved:
            self.assertIn(row, self.grants)
        for user in COMPTES:
            self.frappe.clear_cache.assert_any_call(user=user)
        self.frappe.clear_cache.assert_any_call()

    def test_rerunning_does_not_duplicate_roles_or_revoke_existing_access(self):
        self.grants.append(self.grant("ancien@example.com"))
        migration.execute()
        first = list(self.inserted)
        migration.execute()
        self.assertEqual(self.inserted, first)
        self.assertEqual(self.holders(), COMPTES | {"ancien@example.com"})
        self.assertEqual(len(self.grants), 5)

    def test_missing_role_is_created_with_desk_access(self):
        self.roles.clear()
        migration.execute()
        migration.execute()
        created = [row for row in self.inserted if row["doctype"] == "Role"]
        self.assertEqual(created, [{"doctype": "Role", "role_name": migration.ROLE, "desk_access": 1}])
        self.assertEqual(self.holders(), COMPTES)

    def test_missing_disabled_and_website_accounts_are_not_activated_or_granted(self):
        del self.users["sadokaquaworld@gmail.com"]
        self.users["hedi.ibidhi@gmail.com"]["enabled"] = 0
        self.users["aquaworld.servicing@gmail.com"]["user_type"] = "Website User"
        before = {key: dict(value) for key, value in self.users.items()}
        migration.execute()
        self.assertEqual(self.holders(), {"koubaawassim@gmail.com"})
        self.assertEqual(self.users, before)

    def test_role_on_another_parent_type_does_not_hide_missing_user_grant(self):
        self.grants.append(self.grant("hedi.ibidhi@gmail.com", parenttype="Role Profile"))
        migration.execute()
        self.assertEqual(self.holders(), COMPTES)
        self.assertEqual(len(self.inserted), 4)

    def test_registered_once_after_schema_sync_and_not_as_recurring_hook(self):
        root = Path(__file__).resolve().parents[1]
        lines = [line.split("#", 1)[0].strip() for line in (root / "patches.txt").read_text().splitlines()]
        name = "customization_app.patches.attribuer_role_pilotage_stock_achats"
        self.assertEqual(lines.count(name), 1)
        self.assertGreater(lines.index(name), lines.index("[post_model_sync]"))
        hooks = ast.parse((root / "hooks.py").read_text())
        after_migrate = next(ast.literal_eval(node.value) for node in hooks.body if isinstance(node, ast.Assign)
                             and any(isinstance(target, ast.Name) and target.id == "after_migrate" for target in node.targets))
        self.assertNotIn(name + ".execute", after_migrate)
        self.assertIn("customization_app.patches.ensure_pilotage_stock_achats.execute", after_migrate)


if __name__ == "__main__":
    unittest.main()
