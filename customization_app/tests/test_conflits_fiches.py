import json
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app.sessions_articles import annulation, catalogue, fiches as F, plan, publication, service, worker


class TestConflitsFiches(unittest.TestCase):
    def setUp(self):
        self.zone = self.enterContext(patch.object(F, "_cibles", return_value=({"A", "V"}, {"D"})))
        self.serie = self.enterContext(patch.object(publication, "_serie_produit"))
        self.enterContext(patch.object(frappe, "db", Mock()))
        self.enterContext(patch.object(frappe, "get_all", return_value=[]))

    def verifier(self, op):
        F.verifier_sessions("enregistrer_fiches", {}, {"AS-test": F.perimetre(dict(operations=[op]))})

    def test_refus_ouvertes_meme_autre_compte_et_inverse_sans_copie(self):
        op = dict(doctype=F.DOSSIER, name="D", action="update")
        zone = F.perimetre(dict(operations=[op]))
        frappe.get_all.return_value = [
            frappe._dict(name="AS-ouverte", site_session="copie"),
            frappe._dict(name="AS-inverse", review_json=json.dumps(dict(plan=dict(operations=[op])))),
            frappe._dict(name="AS-attente", etat="Preparation")]
        with patch.object(service, "config", return_value={"source_site": "source"}), \
                patch.object(worker, "session_rpc", return_value=zone) as appel:
            self.assertEqual(F.sessions_actives(), {"AS-ouverte": zone, "AS-inverse": zone})
            filtres = frappe.get_all.call_args.kwargs["filters"]
            self.assertNotIn("owner", filtres)
            self.assertEqual(filtres["etat"], ["not in", sorted(service.TERMINES)])
            appel.side_effect = RuntimeError("interne")
            with self.assertRaisesRegex(frappe.ValidationError, "AS-ouverte"):
                F.sessions_actives()

    def test_dossier_version_piece_et_article_modifie_dans_une_copie(self):
        frappe.get_all.return_value = ["D"]
        for dt, nom, valeurs in ((F.DOSSIER, "D", {}), (F.DOSSIER, "D2", {"article": "A"}),
                                 (F.DOCUMENT, "F", {"dossier": "D"}), ("Item", "V", {}),
                                 ("File", "F", {"attached_to_doctype": F.DOCUMENT, "attached_to_name": "Doc"})):
            with self.subTest(dt=dt), self.assertRaisesRegex(ValueError, "AS-test.*revue humaine"):
                self.verifier(dict(doctype=dt, name=nom, after=valeurs, action="create"))
        for changements in (dict(renames=[dict(old="A", new="B")]), dict(unites=[dict(article="V")])):
            with self.assertRaisesRegex(ValueError, "AS-test"):
                F.verifier_sessions("enregistrer_fiches", {}, {"AS-test": F.perimetre(changements)})
        self.serie.assert_not_called()

    def test_pas_de_collision_avec_un_autre_produit_ni_transfert_des_contenus(self):
        ops = [dict(doctype=dt, name=nom, action="create", after={"titre": "confidentiel"})
               for dt, nom in ((F.DOSSIER, "DPR-2026-00123"), (F.DOCUMENT, "DOC-P-2026-00456"))]
        zone = F.perimetre(dict(operations=ops))
        self.assertNotIn("confidentiel", str(zone))
        F.verifier_sessions("enregistrer_fiches", {}, {"AS-test": zone})
        self.assertEqual({c.args for c in self.serie.call_args_list}, {(o["doctype"], o["name"]) for o in ops})
        self.assertIn("lock in share mode", frappe.db.sql.call_args.args[0])

    def test_inverse_ne_detruit_pas_une_version_directe_posterieure(self):
        frappe.get_all.side_effect = [["D"], [], ["D"]]
        self.assertEqual(F.dossiers_plus_recents({"Item": {"V": {"variant_of": "A"}}}, "date"), ["D"])
        self.assertEqual(frappe.get_all.call_args.kwargs["filters"]["modified"], [">", "date"])

    def test_ancienne_signature_acceptee_uniquement_pour_la_nouvelle_colonne(self):
        dt = F.DOSSIER
        meta = frappe._dict(fields=[frappe._dict(fieldname="article", fieldtype="Link", options="Item")])
        with patch.object(plan, "DOCTYPES", (dt,)), patch.object(frappe, "get_meta", return_value=meta):
            ancienne = catalogue.schema()[0]
            meta.fields.append(frappe._dict(fieldname="format_fiche", fieldtype="Link", options="Format Fiche"))
            self.assertNotEqual(catalogue.schema()[0], ancienne)
            self.assertEqual(catalogue.schema(attendu=ancienne)[0], ancienne)
            intermediaire = catalogue.schema()[0]
            meta.fields.append(frappe._dict(fieldname="format_manuel", fieldtype="Link", options="Format Fiche"))
            for version in (ancienne, intermediaire):
                self.assertEqual(catalogue.schema(attendu=version)[0], version)
            meta.fields.append(frappe._dict(fieldname="autre", fieldtype="Data"))
            self.assertNotEqual(catalogue.schema(attendu=ancienne)[0], ancienne)
        def etat(**champs):
            return dict(schema=ancienne, documents={dt: {"D": dict(article="A", **champs)}}, identities={})
        self.assertFalse(annulation.conflicts(etat(), etat(format_fiche=None)))
        self.assertTrue(annulation.conflicts(etat(), etat(format_fiche="nouveau")))
        self.assertFalse(annulation.conflicts(etat(format_fiche="F"), etat(format_fiche="F", format_manuel=None)))
        self.assertTrue(annulation.conflicts(etat(), etat(format_manuel="M")))

    def test_copie_compare_aux_valeurs_initiales_sans_revue(self):
        from customization_app.sessions_articles import runner, unites

        doc = {"name": "F", "dossier": "D"}
        f = frappe._dict(name="piece", attached_to_doctype="Item", attached_to_name="V")
        base = {"documents": {F.DOCUMENT: {"F": doc}, "File": {"piece": f}, "Item": {}}}
        chemin = Mock()
        chemin.read_text.return_value = json.dumps(base)
        frappe.get_all.side_effect = lambda dt, **kw: {
            F.DOCUMENT: ["F", "autre"], "File": [f], "Item": [], "Renommage Session Articles": []
        }[dt]
        with patch.object(frappe, "conf", frappe._dict(articles_session_snapshot_at="date")), \
                patch.object(runner, "directory", return_value=Mock(__truediv__=Mock(return_value=chemin))), \
                patch.object(unites, "copy_state", return_value={}), patch.object(frappe, "get_doc"), \
                patch.object(catalogue, "document", side_effect=[doc, dict(name="autre", dossier="D2")]):
            zone = F.dans_copie()
        self.assertEqual(zone, dict(articles=[], dossiers=["D2"], documents=["autre"],
                                    creations=[[F.DOCUMENT, "autre"]]))

    def test_copie_ancienne_refuse_le_desk_mais_accepte_le_retrait(self):
        from customization_app.sessions_articles import sandbox

        doc = frappe._dict(doctype=F.DOSSIER, name="D")
        with patch.object(sandbox, "active", return_value=True), patch.object(sandbox, "ensure_catalogue_open"), \
                patch.object(frappe, "flags", frappe._dict()), patch.object(frappe, "throw", side_effect=ValueError), \
                patch.object(F, "copie_fermee", return_value=True):
            with self.assertRaises(ValueError):
                sandbox.guard_document(doc)
            frappe.flags.articles_withdraw_field = (doc.doctype, doc.name)
            sandbox.guard_document(doc)
