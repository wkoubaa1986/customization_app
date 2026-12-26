from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import frappe
import httpx
from customization_app import mcp_articles as mcp, mcp_dev
from customization_app.sessions_articles import annulation, fournisseur, medias, plan


class MediasSessions(unittest.TestCase):
    def test_dossier_neuf_et_modele_du_meme_lot_dans_les_deux_sens(self):
        from customization_app.sessions_articles import publication

        dossier = dict(doctype="Dossier Produit", name="D", action="create", after={"variante_modele": "V"})
        variante = dict(doctype="Document Produit", name="V", action="create", after={"dossier": "D"})

        def liens(dt, champs):
            if champs.get("variante_modele"):
                yield "Document Produit", champs["variante_modele"]
            if champs.get("dossier"):
                yield "Dossier Produit", champs["dossier"]
        with patch.object(publication.references, "outgoing", side_effect=liens), patch.object(frappe, "db", Mock()) as db:
            self.assertEqual(list(publication._ordered_creations([variante, dossier])), [dossier, variante])
            self.assertEqual(dossier["after"]["variante_modele"], "V")
            inverse = [dict(op, action="delete", before=op["after"]) for op in (dossier, variante)]
            self.assertEqual([o["name"] for o in publication._delete_media(inverse)], ["V", "D"])
            db.set_value.assert_called_once_with("Dossier Produit", "D", "variante_modele", None, update_modified=False)

    def test_dossier_complet_droits_du_role_et_filtrage_des_manuels(self):
        from aquaworld_ia.documents_produit import service as api, couts
        from customization_app.configurer_medias_documents_dev import DROITS

        dossier = frappe._dict(name="D", article="A", variantes=[], as_dict=lambda: {"name": "D"},
                               has_permission=lambda droit: droit in DROITS["Dossier Produit"])
        lus = set()
        def liste(dt, **options):
            self.assertIn("read", DROITS[dt])
            lus.add(dt)
            if dt == "Format Fiche":
                return [frappe._dict(name="Test · v1", nom="Test", actif=1)]
            if dt == "Manuel Article":
                self.assertEqual(options["filters"], {"article": ["in", ["A"]]})
                return [frappe._dict(article="A", titre=t, pdf_source="/private/files/" + t + ".pdf")
                        for t in ("lisible", "interdit")]
            return []
        with patch.object(frappe.local, "flags", frappe._dict(), create=True), \
                patch.object(frappe, "session", frappe._dict(user="agent")), patch.object(frappe, "only_for"), \
                patch.object(frappe, "db", Mock()), patch.object(frappe, "get_meta"), \
                patch.object(frappe, "get_all", return_value=[]), patch.object(frappe, "get_list", side_effect=liste), \
                patch.object(frappe, "has_permission", side_effect=lambda dt, droit: droit in DROITS[dt]), \
                patch.object(api, "dossier", return_value=dossier), patch.object(api.C, "contexte", return_value={}), \
                patch.object(api.C, "lien_woocommerce", return_value={}), patch.object(couts, "bilan", return_value={}), \
                patch.object(api.C, "fichier_lisible", side_effect=[True, frappe.PermissionError()]) as verifier:
            resultat = medias.appeler("documents_produit", {"dossier": "D"})
        self.assertEqual(lus, {"Item", "Document Produit", "Manuel Article", "Letter Head", "Brand", "Format Fiche"})
        self.assertEqual(resultat["formats"][0]["id"], "Test · v1")
        self.assertEqual(verifier.call_count, 2)
        self.assertEqual([s["nom"] for s in resultat["sources_disponibles"]], ["lisible"])
        self.assertFalse(resultat["peut_creer_entete"] or resultat["peut_creer_marque"])

    def test_suivi_refus_du_worker_natif_et_du_lot(self):
        from aquaworld_ia.documents_produit import traitement
        db = Mock()
        db.get_value.return_value = "jeton"
        with patch.object(frappe, "db", db), patch.object(frappe, "session", frappe._dict(user="agent")), \
                patch.object(frappe, "set_user"), patch.object(frappe, "log_error"), patch.object(frappe, "get_traceback"), \
                patch.object(traitement.API, "dossier", side_effect=frappe.PermissionError()), \
                patch.object(traitement, "_progres") as suivi:
            traitement.executer("D", "jeton", "pdf", utilisateur="agent")
            medias.documents.executer_lot("D", "jeton", ["A"], utilisateur="agent")
            self.assertEqual(suivi.call_count, 2)
            for appel, action in zip(suivi.call_args_list, ("pdf", "generer_fiches_techniques")):
                self.assertIn("PermissionError", appel.args[2])
                self.assertIn(action, appel.args[2])
                self.assertEqual(appel.args[3:], (100, "Échec"))

    def test_historiques_et_session_obligatoire_pour_modifier_les_medias(self):
        media = set(mcp.OUTILS_MEDIAS)
        with patch.object(mcp_dev, "actif", return_value=False), patch.object(mcp.T, "enabled", return_value=False):
            self.assertEqual(len(mcp.liste()), 23)
            self.assertFalse(media & mcp.CATALOGUE["outils"].keys())
        with patch.object(mcp_dev, "actif", return_value=True), patch.object(mcp.T, "enabled", return_value=True), \
                patch.object(frappe, "throw", side_effect=ValueError), patch.object(mcp.T, "call_worker") as worker:
            for endpoint, call in ((mcp, mcp._appeler), (mcp_dev, mcp_dev.appeler)):
                schemas = {r["name"]: r["inputSchema"] for r in endpoint.liste()}
                for tool in media:
                    if not mcp.OUTILS_MEDIAS[tool][2]:
                        self.assertNotIn("session", schemas[tool]["required"])
                        continue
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
        self.assertEqual(result.informations["environnement"], "Session S")

    def test_pdf_publie_transmis_sans_session_ni_lancement_de_travail(self):
        from customization_app.sessions_articles import runner, worker
        infos = dict(uri="aquaworld://f", nom_fichier="fiche.pdf", mime_type="application/pdf")
        pdf = medias.FichierMCP(b"%PDF", infos["nom_fichier"], infos["uri"], infos["mime_type"], infos)
        def source(operation, **args):
            return runner.execute(dict(operation=operation, **args))
        with patch.object(mcp.T, "enabled", return_value=True), patch.object(mcp.T, "access"), \
                patch.object(frappe, "session", frappe._dict(user="lecteur")), patch.object(frappe, "set_user"), \
                patch.object(frappe, "only_for"), patch.object(frappe, "db", Mock()) as db, patch.object(frappe, "enqueue") as queue, \
                patch.object(worker, "source_rpc", source), patch.object(medias.sandbox, "active", return_value=False), \
                patch.object(medias.documents, "telecharger_document_produit", autospec=True, return_value=pdf) as lire:
            db.get_value.return_value = True
            result = mcp._appeler("telecharger_document_produit", {"document": "D"})
            lire.assert_called_once_with(document="D")
            self.assertEqual(result.contenu, b"%PDF")
            self.assertEqual(result.informations, dict(infos, environnement="Source publiée"))
            self.assertEqual(result.blocs(), pdf.blocs())
            queue.assert_not_called()

    def test_worker_fige_refuse_generation_avant_fournisseur(self):
        with patch.object(medias.sandbox, "active", return_value=True), \
             patch.object(frappe, "conf", frappe._dict(articles_session_id="S")), \
             patch.object(medias.sandbox, "ensure_catalogue_open", side_effect=ValueError), \
             patch.object(fournisseur, "client_document") as client:
            for session, method in [("S", medias.NATIF), ("autre", medias.LOT), ("S", "hors.liste")]:
                with self.assertRaises(ValueError):
                    medias.traiter(method, session, action="fiche")
            client.assert_not_called()

    def test_echec_avant_le_traitement_type_et_outil_sans_configuration(self):
        from aquaworld_ia.documents_produit import traitement
        db = Mock()
        db.get_value.return_value = "jeton"
        with patch.object(medias.sandbox, "active", return_value=True), patch.object(frappe, "db", db), \
                patch.object(frappe, "conf", frappe._dict(articles_session_id="S")), patch.object(frappe, "flags", frappe._dict()), \
                patch.object(medias.sandbox, "ensure_catalogue_open"), patch.object(traitement, "_progres") as suivi, \
                patch.object(fournisseur, "client_document", side_effect=ValueError("privé")):
            for method, nom in ((medias.LOT, "generer_fiches_techniques"), (medias.NATIF, "lancer_document_produit")):
                with self.assertRaises(ValueError):
                    medias.traiter(method, "S", name="D", action="fiche", token="jeton")
                message = suivi.call_args.args[2]
                self.assertIn("ValueError", message)
                self.assertIn(nom, message)
                self.assertNotIn("privé", message)
                self.assertFalse(frappe.flags.articles_document_job)
            self.assertEqual(suivi.call_count, 2)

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

    def test_garde_photo_sur_le_meme_article_et_retrait(self):
        from customization_app.sessions_articles import sandbox
        old = frappe._dict(doctype="File", name="F", attached_to_doctype="Item", attached_to_name="A",
                           file_name="vue.png", file_url="/private/files/vue.png", is_private=1, attached_to_field=None)
        doc = frappe._dict(old, is_new=lambda: False, attached_to_field="image")
        flags = frappe._dict()
        with patch.object(sandbox, "active", return_value=True), patch.object(sandbox, "ensure_catalogue_open"), \
                patch.object(frappe, "flags", flags), patch.object(frappe, "get_doc", return_value=old), \
                patch.object(frappe, "throw", side_effect=ValueError):
            sandbox.guard_document(doc)
            for field, value in (("attached_to_name", "B"), ("attached_to_doctype", "Document Produit"),
                                 ("file_url", "/files/autre.png"), ("is_private", 0), ("attached_to_field", "pdf")):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    sandbox.guard_document(frappe._dict(doc, **{field: value}))
            old.attached_to_field, doc.attached_to_field = "image", None
            with self.assertRaises(ValueError):
                sandbox.guard_document(doc)
            flags.articles_withdraw_image_field = ("File", "F")
            sandbox.guard_document(doc)
            old.attached_to_doctype = doc.attached_to_doctype = "Document Produit"
            with self.assertRaises(ValueError):
                sandbox.guard_document(doc)

    def test_revue_photo_existante_selection_conflits_et_inverse(self):
        from copy import deepcopy
        from customization_app.assistant_editeur_articles import ErreurEdition
        from customization_app.sessions_articles import publication, selection
        photo = dict(name="F", file_name="photo.png", file_url="/private/files/photo.png", is_private=1,
                     attached_to_doctype="Item", attached_to_name="A", attached_to_field="")
        base = dict(schema="s", links={}, identities={"File": {"F": "origine"}},
                    documents={"Item": {"A": {"image": "/files/avant.png"}}, "File": {"F": photo}})
        copie = deepcopy(base)
        copie["documents"]["Item"]["A"]["image"] = photo["file_url"]
        copie["documents"]["File"]["F"]["attached_to_field"] = "image"
        changes = plan.build(base, copie)
        item, fichier = changes["operations"]
        self.assertEqual(item["changes"]["image"], {"before": "/files/avant.png", "after": photo["file_url"]})
        self.assertEqual(fichier["changes"], {"attached_to_field": {"before": "", "after": "image"}})
        publication._check_file_update(fichier, inverse=False)
        self.assertFalse(plan.conflicts(changes, base))
        for field, value in (("attached_to_name", "B"), ("attached_to_doctype", "Dossier Produit"),
                             ("file_url", "/files/autre.png"), ("is_private", 0)):
            live = deepcopy(base)
            live["documents"]["File"]["F"][field] = value
            self.assertEqual(plan.conflicts(changes, live)[0]["reason"], "attachment")
            forged = dict(fichier, changes={**fichier["changes"], field: {"before": photo[field], "after": value}})
            with self.assertRaises(ErreurEdition):
                publication._check_file_update(forged, inverse=False)
        with self.assertRaises(ErreurEdition):
            publication._check_file_update(dict(fichier, attachment={}), inverse=False)
        with self.assertRaisesRegex(ValueError, "Garder ensemble"):
            selection.select(changes, [selection.lines(changes)[0]["id"]], lambda *args: [])
        inverse, obstacles = annulation.build(dict(before=base, after=copie, renames=[]), lambda *args: "")
        self.assertFalse(obstacles)
        item, fichier = inverse["operations"]
        self.assertEqual(item["changes"]["image"]["after"], "/files/avant.png")
        self.assertEqual(fichier["changes"]["attached_to_field"], {"before": "image", "after": ""})
        publication._check_file_update(fichier, inverse=True)
        with self.assertRaises(ErreurEdition):
            publication._check_file_update(fichier, inverse=False)
        with self.assertRaisesRegex(ValueError, "Garder ensemble"):
            selection.select(inverse, [selection.lines(inverse)[1]["id"]], lambda *args: [])

    def test_hook_attach_image_reutilise_la_piece_revue(self):
        from unittest.mock import Mock
        from frappe.core.doctype.file import utils
        from customization_app.sessions_articles import publication
        doc = Mock(doctype="Item")
        doc.name = "A"
        valeurs = {"image": "/files/a.png", "notice": "/files/notice.pdf"}
        doc.meta.fields = [frappe._dict(fieldname=k, fieldtype="Attach") for k in valeurs]
        doc.get = valeurs.get
        doc.set = valeurs.__setitem__
        doc.update = valeurs.update
        photo = dict(attached_to_doctype="Item", attached_to_name="A", file_url=valeurs["image"])
        item = dict(doctype="Item", name="A", action="update", changes={"image": {}})
        operations = [dict(doctype="File", action="create", after=photo),
                      dict(doctype="File", action="update", attachment=photo)]
        def hook(doc, method):
            self.assertIsNone(doc.get("image"))
            self.assertEqual(doc.get("notice"), "/files/notice.pdf")
        for op, inverse in (([operations[0]], False), ([operations[1]], False), ([item], True)):
            with patch.object(utils, "attach_files_to_document", hook), publication._attachment_hooks(op, {}, inverse):
                utils.attach_files_to_document(doc, "on_update")
            self.assertEqual(valeurs["image"], "/files/a.png")

    def test_retrait_du_rattachement_retablit_le_champ_initial(self):
        from unittest.mock import Mock
        from customization_app.sessions_articles import publication, runner, sandbox
        photo = frappe._dict(name="F", doctype="File", attached_to_doctype="Item", attached_to_name="A",
                             file_name="vue.png", file_url="/files/vue.png", is_private=0, attached_to_field="image")
        doc = frappe._dict(photo, is_new=lambda: False, check_permission=Mock())
        doc.save = lambda: sandbox.guard_document(doc)
        changes = dict(renames=[], operations=[dict(doctype="File", name="F", action="update",
                       attachment=plan.file_attachment(photo), changes={"attached_to_field": {"before": "", "after": "image"}})])
        line = runner.selection.lines(changes)[0]
        flags = frappe._dict()
        with patch.object(frappe, "flags", flags), patch.object(sandbox, "active", return_value=True), \
                patch.object(sandbox, "ensure_open"), patch.object(sandbox, "ensure_catalogue_open"), \
                patch.object(runner, "changes_in_copy", side_effect=[changes, dict(changes, operations=[])]), \
                patch.object(frappe, "get_doc", side_effect=[doc, photo]), \
                patch.object(publication, "_set_values", side_effect=lambda d, values: d.update(values)):
            self.assertEqual(runner.withdraw(line["id"]), {"retire": line["id"]})
        self.assertEqual(doc.attached_to_field, "")
        self.assertIsNone(flags.articles_withdraw_image_field)
