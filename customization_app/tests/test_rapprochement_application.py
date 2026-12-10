"""Références administratives : simulation intégrale, aucune connexion ERP."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

from customization_app import rapprochement_application as a


def graphe():
    entete = dict(modified="2026-12-10 10:00:00", customer="CLIENT", company="SOCIETE", currency="TND", docstatus=1)
    ligne = dict(modified="2026-12-10 10:00:00", parentfield="items", idx=1, item_code="ARTICLE")
    g = {dt: {} for dt in a.CHAMPS}
    g["Sales Invoice"] = {"FACTURE": dict(entete, name="FACTURE", is_return=0)}
    g["Sales Invoice Item"] = {"LIGNE-FACTURE": dict(ligne, name="LIGNE-FACTURE", parent="FACTURE",
        parenttype="Sales Invoice", sales_order="", so_detail="LIGNE-COMMANDE", delivery_note="", dn_detail="")}
    g["Sales Order"] = {"COMMANDE": dict(entete, name="COMMANDE", per_billed=0,
        billing_status="Not Billed", status="To Bill", per_delivered=100, skip_delivery_note=0)}
    g["Sales Order Item"] = {"LIGNE-COMMANDE": dict(ligne, name="LIGNE-COMMANDE", parent="COMMANDE",
        parenttype="Sales Order", amount=100, billed_amt=100)}
    return g


class DocumentMemoire(frappe._dict):
    def check_permission(self, action):
        if action in (self.get("interdit") or []):
            raise frappe.PermissionError(action)

    def add_comment(self, genre, contenu):
        self.setdefault("commentaires", []).append((genre, contenu))

    def _update_percent_field_in_targets(self, args, **kwargs):
        self.setdefault("actualisations", []).append(("SO", args, kwargs))

    def update_billing_percentage(self, **kwargs):
        self.setdefault("actualisations", []).append(("DN", kwargs))


class TestApplicationLiens(TestCase):
    def setUp(self):
        self.g = graphe()
        self.docs = {
            ("Customer", "CLIENT"): DocumentMemoire(name="CLIENT"),
            ("Sales Invoice", "FACTURE"): DocumentMemoire(name="FACTURE", customer="CLIENT", docstatus=1, is_return=0),
            ("Sales Order", "COMMANDE"): DocumentMemoire(name="COMMANDE", customer="CLIENT", docstatus=1),
        }
        self.doc_calls = []
        self.versions = []
        self.db = MagicMock()
        self.db.get_value.side_effect = lambda dt, nom, champs, **kwargs: {
            champ: self.docs[dt, nom].get("indicateurs_apres", self.g[dt][nom]).get(champ) for champ in champs}
        self.enterContext(patch.object(frappe, "db", self.db))
        # werkzeug.Local n'expose pas __dict__ : patch.object effacerait les
        # vrais flags en sortie au lieu de les rétablir dans une suite avec site.
        local_avant = getattr(frappe.local, "flags", None)
        def restaurer_flags():
            if local_avant is None:
                try:
                    del frappe.local.flags
                except AttributeError:
                    pass
            else:
                frappe.local.flags = local_avant
        self.addCleanup(restaurer_flags)
        frappe.local.flags = frappe._dict(in_test=False)
        self.enterContext(patch.object(frappe, "flags", frappe._dict(_prime_dettes={"avant": 1}, _plafonds_b2b_test={"avant": 1})))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="comptabilite@example.test")))
        self.roles = self.enterContext(patch.object(frappe, "get_roles", return_value=["Accounts Manager"]))
        self.perm = self.enterContext(patch.object(frappe, "has_permission", return_value=True))
        self.enterContext(patch.object(frappe, "get_doc", side_effect=self.doc))
        self.enterContext(patch.object(frappe, "get_list", return_value=["FACTURE"]))
        self.enterContext(patch.object(frappe, "throw", side_effect=self.throw))
        self.enterContext(patch.object(frappe, "generate_hash", return_value="TEST"))
        self.cache = self.enterContext(patch.object(frappe, "clear_document_cache"))
        self.enterContext(patch.object(a, "now", return_value="2026-12-10 11:00:00"))
        self.reader = self.enterContext(patch.object(a, "_graphe", side_effect=self.read))
        self.native_lock = a._verrouiller_graphe
        self.lock = self.enterContext(patch.object(a, "_verrouiller_graphe", side_effect=lambda g: g))

    def throw(self, message, exception=frappe.ValidationError, **kwargs):
        raise exception(message)

    def doc(self, dt, nom=None, **kwargs):
        if isinstance(dt, dict):
            self.assertEqual(dt["doctype"], "Version")
            version = MagicMock(name="version")
            version.name = "VERSION-1"
            version.insert.side_effect = lambda **kwargs: self.record_version(dt, version)
            return version
        self.doc_calls.append((dt, nom, kwargs))
        return self.docs[dt, nom]

    def record_version(self, data, version):
        self.versions.append(data)
        return version

    def read(self, noms):
        return deepcopy(self.g) if noms else {dt: {} for dt in a.CHAMPS}

    def apercu(self):
        return a.preparer_liens("CLIENT")

    def apply(self, plan):
        return a.appliquer_liens("CLIENT", plan["empreinte"], plan["factures"])

    def ajouter_bl(self):
        self.g["Delivery Note"]["BL"] = dict(self.g["Sales Invoice"]["FACTURE"], name="BL",
            per_billed=0, status="To Bill", per_returned=0, grand_total=100)
        self.g["Delivery Note Item"]["LIGNE-BL"] = dict(self.g["Sales Order Item"]["LIGNE-COMMANDE"],
            name="LIGNE-BL", parent="BL", parenttype="Delivery Note", against_sales_order="COMMANDE",
            so_detail="LIGNE-COMMANDE", returned_qty=0, rate=100)
        self.g["Sales Invoice Item"]["LIGNE-FACTURE"]["dn_detail"] = "LIGNE-BL"
        self.docs["Delivery Note", "BL"] = DocumentMemoire(name="BL", customer="CLIENT", docstatus=1)

    def test_apercu_sans_ecriture_et_empreinte_stable(self):
        plan = self.apercu()
        self.assertEqual(plan["factures"], ["FACTURE"])
        self.assertTrue(plan["peut_appliquer"])
        self.assertEqual([(p["champ"], p["avant"], p["apres"]) for p in plan["propositions"]],
                         [("sales_order", "", "COMMANDE")])
        self.assertEqual(plan, self.apercu())
        self.assertEqual([(s["doctype"], s["nom"]) for s in plan["statuts_a_actualiser"]], [("Sales Order", "COMMANDE")])
        self.assertIn("statuts de facturation", plan["information_application"])
        self.db.set_value.assert_not_called()
        self.db.commit.assert_not_called()

    def test_application_liens_uniquement_et_preuve_persistante(self):
        plan = self.apercu()
        result = self.apply(plan)
        self.assertEqual(result, {"champs_completes": 1, "factures_modifiees": ["FACTURE"]})
        updates = self.db.set_value.call_args_list
        self.assertEqual(len(updates), 2)
        self.assertEqual(updates[0].args, ("Sales Invoice Item", "LIGNE-FACTURE", {"sales_order": "COMMANDE"}))
        self.assertEqual(set(updates[1].args[2]), {"modified", "modified_by"})
        self.assertEqual(updates[1].args[:2], ("Sales Invoice", "FACTURE"))
        journal = json.loads(self.versions[0]["data"])
        self.assertEqual(journal["row_changed"], [["items", 0, "LIGNE-FACTURE", [["sales_order", "", "COMMANDE"]]]])
        self.assertEqual(journal["rapprochement"]["empreinte"], plan["empreinte"])
        self.assertEqual(journal["rapprochement"]["preuves"], plan["propositions"])
        self.assertEqual(self.docs["Sales Invoice", "FACTURE"].commentaires[0][0], "Info")
        self.assertEqual([c.args for c in self.cache.call_args_list], [("Sales Invoice", "FACTURE"), ("Sales Order", "COMMANDE")])
        methode, args, kwargs = self.docs["Sales Order", "COMMANDE"].actualisations[0]
        self.assertEqual(methode, "SO")
        self.assertEqual(args["percent_join_field_parent"], "name")
        self.assertEqual(args["target_field"], "billed_amt")
        self.assertEqual(kwargs, {"update_modified": True})
        self.assertNotIn("_prime_dettes", frappe.flags)
        self.assertNotIn("_plafonds_b2b_test", frappe.flags)
        self.db.commit.assert_not_called()

    def test_version_source_modifiee_refusee_avant_ecriture(self):
        plan = self.apercu()
        self.g["Sales Order"]["COMMANDE"]["modified"] = "2026-12-10 10:01:00"
        with self.assertRaises(frappe.TimestampMismatchError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_compteur_source_change_sans_modified_invalide_empreinte(self):
        plan = self.apercu()
        self.g["Sales Order Item"]["LIGNE-COMMANDE"]["billed_amt"] = 80
        with self.assertRaises(frappe.TimestampMismatchError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_statuts_source_changes_sans_modified_invalident_empreinte(self):
        plan = self.apercu()
        self.g["Sales Order"]["COMMANDE"]["status"] = "Closed"
        with self.assertRaises(frappe.TimestampMismatchError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_identifiant_ligne_manquant_reste_lecture_seule(self):
        self.ajouter_bl()
        self.g["Sales Invoice Item"]["LIGNE-FACTURE"].update(so_detail="", delivery_note="BL")
        plan = self.apercu()
        self.assertFalse(plan["peut_appliquer"])
        self.assertEqual(plan["propositions"], [])
        self.assertEqual(plan["statuts_a_actualiser"], [])
        self.assertEqual({p["champ"] for p in plan["liens_lecture_seule"]}, {"sales_order", "so_detail"})
        self.assertTrue(all(p["motif"].startswith("Consultation uniquement") for p in plan["liens_lecture_seule"]))
        self.assertEqual(self.apply(plan), {"champs_completes": 0, "factures_modifiees": []})
        self.db.set_value.assert_not_called()

    def test_parent_bl_manquant_complete_depuis_ligne_bl_existante(self):
        self.ajouter_bl()
        plan = self.apercu()
        self.assertEqual({p["champ"] for p in plan["propositions"]}, {"sales_order", "delivery_note"})
        self.assertEqual(self.apply(plan)["champs_completes"], 2)
        self.assertEqual(self.db.set_value.call_args_list[0].args[2], {"delivery_note": "BL", "sales_order": "COMMANDE"})
        self.assertEqual(self.docs["Delivery Note", "BL"].actualisations, [("DN", {"update_modified": True})])

    def test_parent_bl_possible_mais_ligne_commande_reste_lecture_seule(self):
        self.ajouter_bl()
        self.g["Sales Invoice Item"]["LIGNE-FACTURE"]["so_detail"] = ""
        plan = self.apercu()
        self.assertEqual([p["champ"] for p in plan["propositions"]], ["delivery_note"])
        self.assertEqual({p["champ"] for p in plan["liens_lecture_seule"]}, {"sales_order", "so_detail"})
        self.apply(plan)
        self.assertEqual(self.db.set_value.call_args_list[0].args[2], {"delivery_note": "BL"})
        self.assertIsNone(self.docs["Sales Order", "COMMANDE"].get("actualisations"))

    def test_lien_rempli_entre_apercu_et_verrouillage_ne_secrase_pas(self):
        plan = self.apercu()
        def modifier(g):
            g["Sales Invoice Item"]["LIGNE-FACTURE"]["sales_order"] = "COMMANDE"
            return g
        self.lock.side_effect = modifier
        with self.assertRaises(frappe.TimestampMismatchError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_ligne_ajoutee_entre_apercu_et_verrouillage_refusee(self):
        plan = self.apercu()
        def modifier(g):
            g["Sales Invoice Item"]["LIGNE-AJOUTEE"] = dict(g["Sales Invoice Item"]["LIGNE-FACTURE"], name="LIGNE-AJOUTEE")
            return g
        self.lock.side_effect = modifier
        with self.assertRaises(frappe.TimestampMismatchError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_une_ligne_non_fiable_exclut_facture_entiere(self):
        self.g["Sales Invoice Item"]["LIGNE-INCONNUE"] = dict(self.g["Sales Invoice Item"]["LIGNE-FACTURE"],
                                                                  name="LIGNE-INCONNUE", so_detail="")
        plan = self.apercu()
        self.assertEqual(plan["propositions"], [])
        self.assertFalse(plan["peut_appliquer"])
        self.assertEqual(self.apply(plan), {"champs_completes": 0, "factures_modifiees": []})
        self.db.set_value.assert_not_called()

    def test_role_vendeur_peut_voir_mais_pas_appliquer(self):
        self.roles.return_value = ["Sales User"]
        plan = self.apercu()
        self.assertFalse(plan["peut_appliquer"])
        with self.assertRaises(frappe.PermissionError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_droits_ecriture_client_et_facture_obligatoires(self):
        plan = self.apercu()
        for key in (("Customer", "CLIENT"), ("Sales Invoice", "FACTURE")):
            with self.subTest(key=key):
                self.docs[key]["interdit"] = ["write"]
                with self.assertRaises(frappe.PermissionError):
                    self.apply(plan)
                self.docs[key]["interdit"] = []
        self.db.set_value.assert_not_called()

    def test_droits_ecriture_sources_obligatoires_pour_actualiser_statuts(self):
        self.ajouter_bl()
        self.perm.side_effect = lambda dt, **kwargs: dt != "Delivery Note"
        plan = self.apercu()
        self.assertFalse(plan["peut_appliquer"])
        self.docs["Delivery Note", "BL"]["interdit"] = ["write"]
        with self.assertRaises(frappe.PermissionError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_droit_ecriture_source_revoque_sous_verrou_refuse(self):
        plan = self.apercu()
        def modifier(g):
            self.docs["Sales Order", "COMMANDE"]["interdit"] = ["write"]
            return g
        self.lock.side_effect = modifier
        with self.assertRaises(frappe.PermissionError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_preuves_non_exposees_sans_lecture_commande_source(self):
        self.docs["Sales Order", "COMMANDE"]["interdit"] = ["read"]
        with self.assertRaises(frappe.PermissionError):
            self.apercu()
        self.db.set_value.assert_not_called()

    def test_permissions_revalidees_apres_verrouillage(self):
        plan = self.apercu()
        def modifier(g):
            self.docs["Sales Invoice", "FACTURE"]["interdit"] = ["write"]
            return g
        self.lock.side_effect = modifier
        with self.assertRaises(frappe.PermissionError):
            self.apply(plan)
        self.assertIn(("Sales Invoice", "FACTURE", {"for_update": True}), self.doc_calls)
        self.db.set_value.assert_not_called()

    def test_permissions_sources_revalidees_apres_verrouillage(self):
        plan = self.apercu()
        def modifier(g):
            self.docs["Sales Order", "COMMANDE"]["interdit"] = ["read"]
            return g
        self.lock.side_effect = modifier
        with self.assertRaises(frappe.PermissionError):
            self.apply(plan)
        self.assertIn(("Sales Order", "COMMANDE", {"for_update": True}), self.doc_calls)
        self.db.set_value.assert_not_called()

    def test_guest_et_facture_autre_client_refuses(self):
        plan = self.apercu()
        frappe.session.user = "Guest"
        with self.assertRaises(frappe.PermissionError):
            self.apply(plan)
        frappe.session.user = "comptabilite@example.test"
        self.docs["Sales Invoice", "FACTURE"].customer = "AUTRE"
        with self.assertRaises(frappe.PermissionError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_retour_et_facture_non_validee_refuses(self):
        plan = self.apercu()
        doc = self.docs["Sales Invoice", "FACTURE"]
        doc.is_return = 1
        with self.assertRaises(frappe.ValidationError):
            self.apply(plan)
        doc.is_return = 0
        doc.docstatus = 0
        with self.assertRaises(frappe.ValidationError):
            self.apply(plan)
        self.db.set_value.assert_not_called()

    def test_identifiant_lie_mais_article_different_nest_pas_une_preuve(self):
        self.g["Sales Order Item"]["LIGNE-COMMANDE"]["item_code"] = "AUTRE-ARTICLE"
        self.assertEqual(self.apercu()["propositions"], [])

    def test_erreur_journal_annule_toute_application_sans_commit(self):
        plan = self.apercu()
        with patch.object(a, "_journaliser", side_effect=RuntimeError("Journal indisponible")):
            with self.assertRaises(RuntimeError):
                self.apply(plan)
        self.db.savepoint.assert_called_once_with("rapprochement_liens_TEST")
        self.db.rollback.assert_called_once_with(save_point="rapprochement_liens_TEST")
        self.db.commit.assert_not_called()
        self.cache.assert_not_called()

    def test_statuts_modifies_journalises_avant_apres(self):
        doc = self.docs["Sales Order", "COMMANDE"]
        doc["indicateurs_apres"] = dict(per_billed=100, billing_status="Fully Billed", status="Completed")
        plan = self.apercu()
        self.apply(plan)
        self.assertEqual(len(self.versions), 2)
        journal = self.versions[1]
        self.assertEqual((journal["ref_doctype"], journal["docname"]), ("Sales Order", "COMMANDE"))
        donnees = json.loads(journal["data"])
        self.assertEqual(donnees["changed"], [["per_billed", 0, 100], ["billing_status", "Not Billed", "Fully Billed"],
                                            ["status", "To Bill", "Completed"]])
        self.assertEqual(donnees["rapprochement"]["empreinte"], plan["empreinte"])
        self.assertIn("Montants facturés conservés", doc.commentaires[0][1])

    def test_erreur_actualisation_statuts_annule_liens_et_journal(self):
        plan = self.apercu()
        with patch.object(a, "_actualiser_statuts", side_effect=RuntimeError("Statut indisponible")):
            with self.assertRaises(RuntimeError):
                self.apply(plan)
        self.assertEqual(self.db.set_value.call_count, 2)
        self.db.rollback.assert_called_once_with(save_point="rapprochement_liens_TEST")
        self.db.commit.assert_not_called()
        self.cache.assert_not_called()

    def test_verrous_stables_parents_puis_enfants_et_lecture_courante(self):
        with patch.object(a, "_lire", side_effect=lambda dt, **kw: deepcopy(self.g[dt])) as lire:
            actual = self.native_lock(self.g)
        self.assertEqual(actual, self.g)
        self.assertEqual([c.args[0] for c in lire.call_args_list],
                         ["Delivery Note", "Sales Invoice", "Sales Order", "Delivery Note Item", "Sales Invoice Item", "Sales Order Item"])
        self.assertTrue(all(c.kwargs["verrou"] for c in lire.call_args_list))
        for call in lire.call_args_list[3:]:
            self.assertIn("parents", call.kwargs)

    def test_lecture_verrouillee_sql_uniquement_constantes_et_parametres(self):
        self.db.sql.return_value = [frappe._dict(name="FACTURE", modified="VERSION")]
        self.assertEqual(a._lire("Sales Invoice", noms=["FACTURE"], verrou=True)["FACTURE"]["modified"], "VERSION")
        sql, params = self.db.sql.call_args.args
        self.assertTrue(sql.endswith("ORDER BY name FOR UPDATE"))
        self.assertNotIn("'FACTURE'", sql)
        self.assertEqual(params, (("FACTURE",),))
