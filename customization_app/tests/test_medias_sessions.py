from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import frappe
import httpx
from customization_app import mcp_articles as mcp, mcp_dev
from customization_app.sessions_articles import annulation, fournisseur, medias, plan


class MediasSessions(unittest.TestCase):
    def test_historiques_et_routage_de_tous_les_outils(self):
        media = set(mcp.OUTILS_MEDIAS)
        with patch.object(mcp_dev, "actif", return_value=False), patch.object(mcp.T, "enabled", return_value=False):
            self.assertEqual(len(mcp.liste()), 23)
            self.assertFalse(media & mcp.CATALOGUE["outils"].keys())
        with patch.object(mcp_dev, "actif", return_value=True), patch.object(mcp.T, "enabled", return_value=True), \
                patch.object(frappe, "throw", side_effect=ValueError), patch.object(mcp.T, "call_worker") as worker:
            for endpoint, call in ((mcp, mcp._appeler), (mcp_dev, mcp_dev.appeler)):
                schemas = {r["name"]: r["inputSchema"] for r in endpoint.liste()}
                for tool in media:
                    self.assertIn("session", schemas[tool]["required"])
                    with self.assertRaises(ValueError):
                        call(tool, {})
            worker.assert_not_called()

    def test_client_ia_simule_et_hote_exact(self):
        with tempfile.TemporaryDirectory() as work:
            key = Path(work) / "cle"
            key.write_text("test-simule")
            key.chmod(0o600)
            def envoyer(transport, request):
                return httpx.Response(200, json={"choices": [{"message": {"content": "fiche simulée"}}]})
            import openai
            from aquaworld_ia.ia import client
            with patch.object(httpx.HTTPTransport, "handle_request", autospec=True, side_effect=envoyer) as transport:
                with fournisseur.client_document(dict(document_ai_host="ia.example.test", document_ai_key_file=str(key))):
                    sdk = openai.OpenAI(api_key=client.cle_api())
                    res = sdk.chat.completions.create(model="modele-simule", messages=[])
                    self.assertEqual(res.choices[0].message.content, "fiche simulée")
                    self.assertEqual(transport.call_args.args[1].url.host, "ia.example.test")
                self.assertEqual(transport.call_count, 1)
        for url in ("http://ia.example.test", "https://ia.example.test.autre.test",
                    "https://ia.example.test:8443", "https://user@ia.example.test"):
            with self.assertRaises(ValueError):
                fournisseur.verifier_requete(httpx.Request("POST", url + "/v1/chat/completions"), "ia.example.test")

    def test_pdf_reconstitue_en_ressource_mcp(self):
        result = medias.fichier_mcp({"informations": dict(uri="aquaworld://f", nom_fichier="fiche.pdf",
                                   mime_type="application/pdf"), "blob": "JVBERg=="}, "S")
        self.assertEqual(result.contenu, b"%PDF")
        self.assertEqual(result.informations["session"], "S")

    def test_worker_fige_refuse_generation_avant_fournisseur(self):
        with patch.object(medias.sandbox, "active", return_value=True), \
             patch.object(frappe, "conf", frappe._dict(articles_session_id="S")), \
             patch.object(medias.sandbox, "ensure_catalogue_open", side_effect=ValueError), \
             patch.object(fournisseur, "client_document") as client:
            for session, method in [("S", medias.NATIF), ("autre", medias.LOT), ("S", "hors.liste")]:
                with self.assertRaises(ValueError):
                    medias.traiter(method, session, action="fiche")
            client.assert_not_called()

    def test_inverse_pdf_et_dossier_conservent_les_references_externes(self):
        docs = {"Document Produit": {"V": {"name": "V", "dossier": "D", "pdf": "/private/files/f"}},
                "Dossier Produit": {"D": {"name": "D"}}, "File": {"F": {"name": "F", "attached_to_name": "V"}}}
        audit = {"before": {"documents": {}}, "after": {"documents": docs}, "renames": []}
        def obstacle(dt, name, projected):
            if name == "V":
                return "référence externe"
            if ("Document Produit", "V") not in projected:
                return "Document Produit V"
            return ""
        self.assertTrue(all(annulation.media_obstacles(audit, obstacle).values()))
        self.assertFalse(any(annulation.media_obstacles(audit, lambda *args: "").values()))

    def test_renommage_ne_deplace_pas_un_pdf_de_version_homonyme(self):
        snap = dict(documents={"File": {"F": {"attached_to_doctype": "Document Produit", "attached_to_name": "V"}}},
                    links={"File": {"fields": ["attached_to_name"]}})
        projected = plan.renamed_snapshot(snap, [{"old": "V", "new": "Autre"}])
        self.assertEqual(snap, projected)

    def test_lot_photo_document_et_pdf_revu_transfere_puis_inverse(self):
        import json
        from copy import deepcopy
        from customization_app.sessions_articles import publication, runner
        from customization_app.assistant_editeur_articles import ErreurEdition
        photo, pdf = "/files/photo.png", "/private/files/fiche.pdf"
        base = dict(schema="s", links={}, identities={}, documents={"Item": {"A": {"name": "A", "image": None}}})
        copy = deepcopy(base)
        copy["documents"].update({
            "Dossier Produit": {"D": {"name": "D", "article": "A", "images": [{"name": "i", "image": photo}]}},
            "Document Produit": {"V": {"name": "V", "dossier": "D", "pdf": pdf}},
            "File": {"F": {"name": "F", "file_url": pdf, "attached_to_doctype": "Document Produit", "attached_to_name": "V"},
                     "P": {"name": "P", "file_url": photo, "attached_to_doctype": "Item", "attached_to_name": "A"}}})
        copy["documents"]["Item"]["A"]["image"] = photo
        changes = plan.build(base, copy)
        with tempfile.TemporaryDirectory() as work:
            clone, source = (Path(work) / s for s in ("copie", "source"))
            clone.mkdir()
            source.mkdir()
            (clone / "site_config.json").write_text(json.dumps({"articles_session_id": "S"}))
            for folder, name, data in [("public/files", "photo.png", b"photo"), ("private/files", "fiche.pdf", b"%PDF-1.6")]:
                (clone / folder).mkdir(parents=True)
                (clone / folder / name).write_bytes(data)
            with patch.object(frappe, "get_site_path", return_value=str(clone)):
                files = runner.image_files(changes)
            self.assertEqual({f["url"]: f["size"] for f in files}, {photo: 5, pdf: 8})
            args = dict(session="S", session_directory=str(clone), review=dict(plan=changes, files=files))
            with patch.object(frappe, "get_site_path", return_value=str(source)):
                publication._copy_files(args, [])
                self.assertEqual((source / "private/files/fiche.pdf").read_bytes(), b"%PDF-1.6")
                (clone / "private/files/fiche.pdf").write_bytes(b"remplace")
                with self.assertRaises(ErreurEdition):
                    publication._copy_files(args, [])
            inverse, obstacles = annulation.build(dict(before=base, after=copy, renames=[]), lambda *args: "")
            self.assertFalse(obstacles)
            self.assertEqual({op["name"] for op in inverse["operations"] if op["action"] == "delete"}, {"D", "V", "F", "P"})
            self.assertEqual(inverse["operations"][0]["changes"]["image"]["after"], None)

    def test_lancement_confie_uniquement_le_job_natif_a_la_copie(self):
        from unittest.mock import Mock
        queue = Mock()
        flags = frappe._dict()
        def lancer(dossier, action):
            self.assertTrue(flags.articles_document_tool)
            frappe.enqueue(medias.NATIF, name=dossier, action=action, token="test", enqueue_after_commit=True)
        with patch.object(frappe, "flags", flags), patch.object(frappe, "conf", frappe._dict(articles_session_id="S")), \
                patch.object(frappe, "only_for"), patch.object(frappe, "enqueue", queue), \
                patch.object(medias.documents, "lancer_document_produit", lancer):
            medias.appeler("lancer_document_produit", dict(dossier="D", action="fiche"))
        queue.assert_called_once_with(medias.WORKER, traitement=medias.NATIF, session="S", name="D",
                                      action="fiche", token="test", enqueue_after_commit=True)
        self.assertFalse(flags.articles_document_tool)

    def test_selection_inverse_interdit_de_garder_un_pdf_qui_reference_la_version_supprimee(self):
        from customization_app.sessions_articles import selection
        plan_inverse = {"renames": [], "operations": [
            {"action": "delete", "doctype": "Document Produit", "name": "V", "before": {"pdf": "/private/files/f"}},
            {"action": "delete", "doctype": "File", "name": "F", "before": {"file_url": "/private/files/f",
              "attached_to_doctype": "Document Produit", "attached_to_name": "V"}}]}
        def refs(dt, values):
            return [("Document Produit", values["attached_to_name"])] if dt == "File" else []
        version, pdf = selection.lines(plan_inverse)
        for line in (version, pdf):
            with self.assertRaisesRegex(ValueError, "référence"):
                selection.select(plan_inverse, [line["id"]], refs)
