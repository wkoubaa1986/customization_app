"""Reçus, inverses et refus atomique sur une source simulée."""
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app.assistant_editeur_articles import ErreurEdition
from customization_app.sessions_articles import annulation, plan, publication as pub, service
from customization_app.tests.test_sessions_articles import snapshot


class TestAnnulation(unittest.TestCase):
    def setUp(self):
        before = snapshot()
        events = [{"old": "A", "new": "Z"}]
        after = plan.renamed_snapshot(before, events)
        after["documents"]["Item"]["Z"].update(description="Publication", barcodes=[{"name": "b", "barcode": "123"}])
        for dt, name, fields in (("Item", "N", {"disabled": 0}), ("Item Price", "T", {"item_code": "N"}),
                                 ("Price List", "L", {"enabled": 1}), ("Pricing Rule", "R", {"disable": 0}),
                                 ("File", "F", {"file_url": "/files/f", "attached_to_name": "N"})):
            after["documents"].setdefault(dt, {})[name] = dict(fields, name=name)
            after["identities"].setdefault(dt, {})[name] = "creation-test"
        self.audit = dict(before=before, after=after, renames=events, blobs={"F": "digest"},
                          targets={"renames": events, "operations": []})
        self.source = "AS-" + "0" * 24
        self.id = "AS-" + plan.digest(["annulation", self.source])[:24]

    def test_inverse_apres_renommage_et_statuts_natifs(self):
        changes, skipped = annulation.build(self.audit, lambda dt, name: "Facture test" if dt == "Item Price" else "")
        self.assertEqual([(r["old"], r["new"]) for r in changes["renames"]], [("Z", "A")])
        ops = {(o["doctype"], o["name"]): o for o in changes["operations"]}
        self.assertEqual(ops["Item", "A"]["changes"]["description"], {"before": "Publication", "after": "Ancienne"})
        self.assertEqual(ops["Item", "A"]["changes"]["barcodes"]["after"], [])
        self.assertEqual(ops["Item", "N"]["changes"]["disabled"]["after"], 1)
        self.assertEqual(ops["Price List", "L"]["changes"]["enabled"]["after"], 0)
        self.assertEqual(ops["Pricing Rule", "R"]["changes"]["disable"]["after"], 1)
        self.assertEqual(ops["File", "F"]["action"], "delete")
        self.assertNotIn(("Item Price", "T"), ops)
        self.assertEqual(skipped, [{"doctype": "Item Price", "name": "T", "motif": "Facture test"}])
        self.assertFalse(plan.conflicts(changes, self.audit["after"]))

    def test_chaque_document_compare_en_entier_identite_comprise(self):
        post = self.audit["after"]
        live = deepcopy(post)
        live["documents"]["Item"]["Z"]["brand"] = "Modification indépendante"
        del live["documents"]["Item Price"]["T"]
        live["identities"]["File"]["F"] = "recréée"
        self.assertEqual({e["name"] for e in annulation.conflicts(post, live)}, {"Z", "T", "F"})
        self.assertEqual(annulation.conflicts(post, deepcopy(post)), [])

    def source_simulee(self):
        self.db = Mock()
        self.db.sql.return_value = [[1]]
        origin = frappe._dict(review_hash="initial", result_json=plan.canonical({"audit": self.audit}))
        self.db.get_value.side_effect = lambda dt, name, *a, **k: origin if name == self.source else None
        self.enterContext(patch.object(frappe, "db", self.db))
        self.enterContext(patch.object(frappe, "local", SimpleNamespace(site="source", flags=SimpleNamespace(in_test=False))))
        self.enterContext(patch.object(pub, "_target_enabled"))
        self.enterContext(patch.object(pub, "_validator"))
        self.live = self.enterContext(patch.object(pub, "_live", return_value=self.audit["after"]))
        self.enterContext(patch.object(pub, "_file_hashes", return_value={"F": "digest"}))
        self.enterContext(patch.object(pub.references, "obstacle", return_value=""))
        return pub.inverse_review(self.source, "initial", "Responsable")

    def test_conflit_apres_approbation_refuse_avant_premiere_ecriture(self):
        review = self.source_simulee()
        current = deepcopy(self.audit["after"])
        current["documents"]["Item"]["N"]["disabled"] = 1
        current["documents"]["Item"]["Z"]["brand"] = "Après la revue"
        self.live.return_value = current
        with patch.object(frappe, "rename_doc") as rename, patch.object(frappe, "delete_doc") as delete, \
             patch.object(frappe, "get_doc") as document, self.assertRaises(ErreurEdition) as error:
            pub.publish(dict(session=self.id, approved_by="Responsable", review=review, review_hash=plan.review_hash(review)))
        self.assertEqual({r["name"] for r in error.exception.mcp_detail["conflits"]}, {"N", "Z"})
        for write in (rename, delete, document, self.db.commit):
            write.assert_not_called()

    def test_rejeu_lit_le_recu_avant_les_controles_de_conflit(self):
        review = self.source_simulee()
        fingerprint = plan.review_hash(review)
        self.db.get_value.side_effect = None
        self.db.get_value.return_value = frappe._dict(review_hash=fingerprint, result_json='{"annulation_de":"origine"}')
        self.live.reset_mock()
        result = pub.publish(dict(session=self.id, approved_by="Responsable", review=review, review_hash=fingerprint))
        self.assertTrue(result["deja_publie"])
        self.live.assert_not_called()
        self.db.commit.assert_not_called()

    def test_publication_inverse_applique_et_conserve_son_propre_recu(self):
        review = self.source_simulee()
        docs = deepcopy(self.audit["after"]["documents"])
        receipts = {}
        def rename(dt, old, new, **kwargs):
            nonlocal docs
            docs = plan.renamed_snapshot(dict(documents=docs, links=self.audit["after"]["links"]),
                                         [{"old": old, "new": new}])["documents"]
        def get_doc(dt, name=None, **kwargs):
            if isinstance(dt, dict):
                return SimpleNamespace(insert=lambda **opts: receipts.update({opts["set_name"]: dt}))
            data = docs[dt][name]
            return SimpleNamespace(doctype=dt, data=data, meta=SimpleNamespace(fields=[]), flags=frappe._dict(),
                                   save=Mock(), add_comment=Mock())
        self.db.exists.side_effect = lambda dt, name: name in docs[dt]
        fingerprint = plan.review_hash(review)
        with patch.object(frappe, "rename_doc", side_effect=rename), patch.object(frappe, "get_doc", side_effect=get_doc), \
             patch.object(frappe, "enqueue"), patch.object(frappe, "session", frappe._dict(user="Responsable")), \
             patch.object(pub, "internal", nullcontext), patch.object(pub.catalogue, "document", lambda doc: doc.data), \
             patch.object(pub, "_set_values", lambda doc, values: doc.data.update(values)), \
             patch.object(pub.references, "delete_unreferenced", lambda dt, name, comment: docs[dt].pop(name)):
            result = pub.publish(dict(session=self.id, approved_by="Responsable", review=review, review_hash=fingerprint))
        self.assertEqual(docs["Item"]["A"], self.audit["before"]["documents"]["Item"]["A"])
        self.assertEqual(docs["Item"]["N"]["disabled"], 1)
        self.assertNotIn("Z", docs["Item"])
        self.assertNotIn("F", docs["File"])
        self.assertNotIn("T", docs["Item Price"])
        self.assertEqual(result["annulation_de"], self.source)
        self.assertEqual(receipts[self.id]["result_json"], plan.canonical(result))
        self.db.commit.assert_called_once()

    def test_suppression_ne_peut_pas_etre_ajoutee_au_lot_inverse(self):
        review = self.source_simulee()
        review["plan"]["operations"].append({"action": "delete", "doctype": "Item", "name": "A"})
        with patch.object(frappe, "delete_doc") as delete, self.assertRaises(ErreurEdition):
            pub.publish(dict(session=self.id, approved_by="Responsable", review=review, review_hash=plan.review_hash(review)))
        delete.assert_not_called()

    def test_suppression_dans_lot_ordinaire_refusee(self):
        review = self.source_simulee()
        del review["inverse_of"]
        with patch.object(frappe, "delete_doc") as delete, self.assertRaises(ErreurEdition):
            pub.publish(dict(session=self.id, approved_by="Responsable", review=review, review_hash=plan.review_hash(review)))
        delete.assert_not_called()

    def test_preparer_exige_le_validateur_et_ne_publie_pas(self):
        review = self.source_simulee()
        original = frappe._dict(etat="Publiee", result_json="{}", titre="Test", site_source="source", review_hash="initial")
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="Responsable")))
        self.db.get_values.return_value = []
        with patch.object(service, "reviewer", side_effect=PermissionError), patch.object(service, "load") as load:
            with self.assertRaises(PermissionError):
                service.preparer_annulation_publication(self.source)
            load.assert_not_called()
        with patch.object(service, "reviewer"), patch.object(service, "load", return_value=original), \
             patch.object(service, "_inverse_review", return_value=review), patch.object(service, "internal", nullcontext), \
             patch.object(service, "view"), patch.object(frappe, "get_doc") as doc, patch.object(frappe, "enqueue") as enqueue:
            service.preparer_annulation_publication(self.source)
            fields = doc.call_args.args[0]
            self.assertEqual(fields["etat"], "En revue")
            self.assertIsNone(fields["approved_by"])
            self.assertEqual(fields["review_hash"], plan.review_hash(review))
            doc.return_value.insert.assert_called_once_with(ignore_permissions=True, set_name=self.id)
            enqueue.assert_not_called()

    def test_plafond_avant_nouvelle_annulation_mais_pas_au_rejeu(self):
        review = self.source_simulee()
        original = frappe._dict(etat="Publiee", result_json="{}", titre="Test", site_source="source", review_hash="initial")
        inverse = frappe._dict(name=self.id, etat="En revue", titre="Annulation", review_json=plan.canonical(review))
        self.db.get_values.return_value = [frappe._dict(inverse, name="AS-" + "f" * 24)]
        with patch.object(frappe, "session", frappe._dict(user="Responsable")), patch.object(service, "reviewer"), \
                patch.object(service, "load", side_effect=[original, original, inverse]), patch.object(service, "get_url", str), \
                patch.object(service, "_inverse_review", return_value=review) as verifier, patch.object(service, "view") as view:
            with self.assertRaises(ErreurEdition) as refus:
                service.preparer_annulation_publication(self.source)
            self.assertEqual(refus.exception.mcp_detail["error_code"], "ACTIVE_SESSION_LIMIT")
            self.assertNotIn("reprendre_session_articles", str(refus.exception))
            verifier.assert_not_called()
            self.db.get_value.side_effect = None
            self.db.get_value.return_value = self.id
            service.preparer_annulation_publication(self.source)
            view.assert_called_once_with(inverse, details=True)
            self.db.get_values.assert_called_once()

    def test_reference_exclue_par_delete_doc_bloque_aussi_la_suppression(self):
        # ToDo est normalement détaché par Frappe. Une telle référence doit conserver le document.
        db = Mock()
        db.has_column.return_value = True
        db.get_value.side_effect = lambda dt, *a, **k: "Suivi" if dt == "ToDo" else None
        incoming = [("Comment", {"reference_name": "T"}), ("ToDo", {"reference_type": "Item Price", "reference_name": "T"})]
        with patch.object(frappe, "db", db), patch.object(frappe, "get_meta", return_value=frappe._dict(is_virtual=0, issingle=0)), \
             patch.object(pub.references, "_incoming", return_value=incoming), patch.object(frappe, "delete_doc") as delete:
            with self.assertRaisesRegex(ErreurEdition, "ToDo Suivi"):
                pub.references.delete_unreferenced("Item Price", "T", "commentaire-du-lot")
            self.assertTrue(db.get_value.call_args.kwargs["for_update"])
            self.assertEqual(db.get_value.call_args_list[0].args[1]["name"], ["!=", "commentaire-du-lot"])
            delete.assert_not_called()

    def test_fichier_physique_supprime_seulement_apres_commit(self):
        from frappe.core.doctype.file.file import File
        file = Mock(spec=File)
        db = Mock()
        with patch.object(frappe, "db", db), patch.object(pub.references, "obstacle", return_value=""), \
             patch.object(File, "_delete_file_on_disk") as remove, \
             patch.object(frappe, "delete_doc", side_effect=lambda *a, **kw: File._delete_file_on_disk(file)):
            pub.references.delete_unreferenced("File", "F")
            remove.assert_not_called()
            db.after_commit.add.call_args.args[0]()
            remove.assert_called_once_with(file)

    def test_ancien_recu_sans_preuve_refuse(self):
        self.source_simulee()
        self.db.get_value.side_effect = None
        self.db.get_value.return_value = frappe._dict(review_hash="initial", result_json='{"documents": 2}')
        with self.assertRaisesRegex(ErreurEdition, "reçu"):
            pub.inverse_review(self.source, "initial", "Responsable")


if __name__ == "__main__":
    unittest.main()
