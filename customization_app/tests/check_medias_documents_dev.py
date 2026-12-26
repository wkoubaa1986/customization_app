"""Recette DEV sous le vrai compte MCP. Fixtures annulées, IA/réseau simulés.

env/bin/python apps/customization_app/customization_app/tests/check_medias_documents_dev.py
"""
import base64
import contextlib
import io
import json
import unittest
import uuid
from unittest.mock import patch

import frappe
from customization_app import assistant_medias as P, assistant_documents_produit as F, mcp_dev as D, mcp_chatgpt as M
from customization_app.tests.test_assistant_medias_documents import photo

USER = "assistant.chatgpt@aquaworld.local"


class TestMediasDocumentsDEV(unittest.TestCase):
    def setUp(self):
        # Error Log peut être écrit hors de la transaction annulée par cette recette.
        self.enterContext(patch.object(frappe, "log_error"))
        with contextlib.redirect_stdout(io.StringIO()):
            frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
            frappe.connect()
        assert frappe.local.site == "mysite.localhost" and D.actif() and not frappe.flags.in_test
        self.suffix = uuid.uuid4().hex[:10]
        self.codes = []
        self.fichiers = []
        self.user = USER
        self.addCleanup(self.cleanup)
        frappe.set_user("Administrator")
        self.code = self.item("A")
        self.autre = self.item("B")
        frappe.set_user(USER)
        self.user = USER
        if not (frappe.has_permission("Item", "write") and frappe.has_permission("Dossier Produit", "create")):
            # Alternative non persistante tant que l'activation du vrai compte n'est pas autorisée.
            frappe.set_user("Administrator")
            self.user = "mcp-doc-test-" + self.suffix + "@example.invalid"
            frappe.get_doc({"doctype": "User", "email": self.user, "first_name": "Recette MCP documents",
                            "send_welcome_email": 0, "roles": [{"role": "Item Manager"}, {"role": "Assistant Articles"}]}).insert()
            frappe.set_user(self.user)

    def item(self, suffixe, **kw):
        code = "MCP-MEDIA-" + self.suffix + "-" + suffixe
        frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": "Fixture MCP documents " + suffixe,
                        "item_group": "Coudes", "stock_uom": "Pièce", "is_stock_item": 0,
                        "taxes": [{"item_tax_template": "TVA 19% - A&S"}],
                        "description": "Description de la fixture DEV.", "custom_sync_avec_woocommerce": 0, **kw}).insert()
        self.codes.append(code)
        return code

    def cleanup(self):
        frappe.db.rollback()
        for code in self.codes:
            self.assertFalse(frappe.db.exists("Item", code))
        if self.user != USER:
            self.assertFalse(frappe.db.exists("User", self.user))
            frappe.clear_cache(user=self.user)
        frappe.destroy()

    def appel(self, nom, args, erreur=False):
        r = M.traiter({"id": 1, "method": "tools/call", "params": {"name": nom, "arguments": args}}, D.appeler, D.CATALOGUE)["result"]
        self.assertEqual(r["isError"], erreur, r)
        return r["structuredContent"]

    def image(self, couleur, nom="test.png"):
        return {"contenu_base64": base64.b64encode(photo(couleur)).decode(), "nom": self.suffix + nom}

    def test_plusieurs_images_choix_principale_reprise_et_aperçu(self):
        args = {"code": self.code, "images": [self.image("red"), self.image("blue")], "principale": 1}
        self.appel("ajouter_images_article", args)
        self.assertEqual(P.images_article(self.code)["total"], 0)
        r = self.appel("ajouter_images_article", dict(args, appliquer=1))
        self.assertEqual(P.images_article(self.code)["total"], 2, frappe.get_all("File", filters={"attached_to_name": self.code}, fields=["name", "file_name", "file_url", "attached_to_field", "content_hash"]))
        self.assertEqual(frappe.db.get_value("Item", self.code, "image"), r["images"][0]["url"])
        self.appel("ajouter_images_article", dict(args, appliquer=1))
        self.assertEqual(P.images_article(self.code)["total"], 2)
        P.ajouter_images_article(self.code, [self.image("green")], appliquer=1)
        self.assertEqual(frappe.db.get_value("Item", self.code, "image"), r["images"][0]["url"])
        P.definir_image_principale(self.code, r["images"][1]["fichier"], appliquer=1)
        self.assertEqual(P.images_article(self.code)["total"], 3)
        self.assertEqual(frappe.db.get_value("Item", self.code, "image"), r["images"][1]["url"])
        with self.assertRaises(frappe.ValidationError):
            P.definir_image_principale(self.autre, r["images"][0]["fichier"], appliquer=1)
        from aquaworld_ia.documents_produit import service as API
        nom = F.preparer_dossier_produit(self.code, appliquer=1)["dossier"]
        self.assertEqual(len(API.dossier(nom).images), 3)

    def test_validation_du_lot_avant_la_premiere_piece_jointe(self):
        with self.assertRaises(frappe.ValidationError):
            P.ajouter_images_article(self.code, [self.image("red"), {"contenu_base64": base64.b64encode(b"not image").decode()}], appliquer=1)
        self.assertEqual(P.images_article(self.code)["total"], 0)

    def test_jpeg_exif_reutilise_et_photo_privee_reste_privee(self):
        from PIL import Image
        out = io.BytesIO()
        im = Image.new("RGB", (6, 4), "purple")
        exif = im.getexif(); exif[274] = 6
        im.save(out, format="JPEG", exif=exif)
        spec = {"contenu_base64": base64.b64encode(out.getvalue()).decode(), "nom": self.suffix + ".jpg"}
        original = frappe.get_system_settings
        with patch.object(frappe, "get_system_settings", side_effect=lambda field=None: 1 if field == "strip_exif_metadata_from_uploaded_images" else original(field)):
            P.ajouter_images_article(self.code, [spec], appliquer=1)
            r = P.ajouter_images_article(self.code, [spec], appliquer=1)
            self.assertTrue(r["images"][0]["reutilise"])
            self.assertEqual(P.images_article(self.code)["total"], 1)
        f = frappe.get_doc({"doctype": "File", "file_name": self.suffix + "-prive.png", "content": photo("pink"),
                            "attached_to_doctype": "Item", "attached_to_name": self.autre, "is_private": 1}).insert()
        r = P.ajouter_images_article(self.code, [{"fichier": f.name}], appliquer=1)
        self.assertTrue(r["images"][0]["prive"])
        self.assertTrue(r["images"][0]["url"].startswith("/private/files/"))

    def test_permissions_refus_sans_contournement(self):
        frappe.set_user("Guest")
        for fn, kw in [(P.images_article, {"code": self.code}), (P.ajouter_images_article, {"code": self.code, "images": [self.image("red")], "appliquer": 1}),
                       (F.articles_sans_fiche_technique, {}), (F.generer_fiches_techniques, {"ia_du_site": 1, "codes": [self.code], "appliquer": 1})]:
            with self.assertRaises(frappe.PermissionError):
                fn(**kw)

    def test_comptage_distinct_versions_pdf_langue_et_pagination(self):
        from aquaworld_ia.documents_produit import service as API, contexte as C
        nom = F.preparer_dossier_produit(self.code, appliquer=1)["dossier"]
        ctx = C.contexte(API.dossier(nom))
        contenu = {"titre": "Fiche technique de test", "resume": "Fixture.", "points_a_verifier": []}
        v = API.nouvelle_version(nom, "Fiche technique", contenu, ctx)
        API.nouvelle_version(nom, "Fiche technique", contenu, ctx)
        API.nouvelle_version(nom, "Manuel d'utilisation", contenu, ctx)
        r = F.articles_sans_fiche_technique(texte=self.suffix, limite=1)
        self.assertEqual((r["total_articles"], r["avec_fiche"], r["sans_fiche"]), (2, 1, 1))
        self.assertEqual(r["articles"][0].name, self.autre)
        self.assertEqual(F.articles_sans_fiche_technique(texte=self.suffix, langue="en")["sans_fiche"], 2)
        self.assertEqual(F.articles_sans_fiche_technique(texte=self.suffix, critere="pdf")["sans_fiche"], 2)
        # Un simple PDF joint n'est pas assimilé à une fiche.
        frappe.get_doc({"doctype": "File", "file_name": self.suffix + "-manuel.pdf", "file_url": "https://example.com/manuel.pdf", "attached_to_doctype": "Item", "attached_to_name": self.autre}).insert()
        r = F.articles_sans_fiche_technique(texte=self.suffix, nature="simples")
        self.assertEqual(r["sans_fiche"], 1)
        self.assertEqual(len(r["articles"][0].pdf_joints_a_examiner), 1)
        v.db_set("pdf", "/private/files/test.pdf")
        self.assertEqual(F.articles_sans_fiche_technique(texte=self.suffix, critere="pdf")["sans_fiche"], 1)
        self.assertEqual(F.articles_sans_fiche_technique(texte=self.suffix, critere="validee")["sans_fiche"], 2)

    def test_preparation_version_et_lot_reentrant(self):
        with patch.object(frappe, "enqueue") as queue:
            prev = F.generer_fiches_techniques([self.code, self.autre], ia_du_site=1)
            self.assertFalse(prev["applique"])
            queue.assert_not_called()
            self.assertFalse(frappe.db.exists("Dossier Produit", {"article": self.code}))
            r = F.generer_fiches_techniques([self.code, self.autre], ia_du_site=1, appliquer=1)
            self.assertEqual(queue.call_count, 2)
            for call in queue.call_args_list:
                self.assertTrue(call.kwargs["enqueue_after_commit"])
                self.assertEqual(call.kwargs["utilisateur"], self.user)
            noms = [t["dossier"] for t in r["travaux"]]
            F.generer_fiches_techniques([self.code, self.autre], ia_du_site=1, appliquer=1)
            self.assertEqual(queue.call_count, 2)
            self.assertEqual(len(F.suivre_documents_produit(noms)["dossiers"]), 2)
        with self.assertRaises(frappe.ValidationError):
            F.preparer_dossier_produit(self.code, {"consignes": "nouveau"}, appliquer=1)

    def test_pipeline_native_creation_pdf_et_reprise_sans_ia(self):
        from aquaworld_ia.documents_produit import service as API, traitement as T, latex as L
        # Appel IA seulement simulé ; dossiers/versions/permissions et PDF LaTeX sont réels.
        with patch.object(frappe, "enqueue"):
            r = F.generer_fiches_techniques([self.code], ia_du_site=1, appliquer=1)["travaux"][0]
        def generer(d, genre, ctx):
            return {"titre": "Fiche technique de test", "resume": "Produit temporaire de recette DEV.", "points_a_verifier": []}
        with patch.object(frappe.db, "commit"), patch.object(T, "generer", side_effect=generer) as ia:
            F.executer_lot(r["dossier"], r["token"], [self.code], utilisateur=self.user)
            d = API.dossier(r["dossier"])
            self.assertEqual(d.etat_traitement, "Terminé", d.message_traitement)
            docs = F._versions({"dossier": d.name})
            self.assertEqual(len(docs), 1)
            self.assertEqual(docs[0].statut, "Brouillon")
            self.assertTrue(docs[0].pdf)
            ia.assert_called_once()
            with patch.object(frappe, "enqueue"):
                r2 = F.generer_fiches_techniques([self.code], ia_du_site=1, appliquer=1)["travaux"][0]
            F.executer_lot(r2["dossier"], r2["token"], [self.code], utilisateur=self.user)
            ia.assert_called_once()
            self.assertEqual(len(F._versions({"dossier": d.name})), 1)

    def test_parent_et_variante_fiches_distinctes_et_un_seul_travail(self):
        from aquaworld_ia.documents_produit import service as API, traitement as T, contexte as C, variantes as V
        from erpnext.controllers.item_variant import create_variant
        frappe.set_user("Administrator")
        attr = frappe.get_doc({"doctype": "Item Attribute", "attribute_name": "MCP-DOC-" + self.suffix,
                              "item_attribute_values": [{"attribute_value": "Option A", "abbr": "A"}]}).insert()
        parent = self.item("MODELE", has_variants=1, attributes=[{"attribute": attr.name}])
        variante = create_variant(parent, {attr.name: "Option A"})
        variante.insert()
        self.codes.append(variante.name)
        frappe.set_user(self.user)
        nom = F.preparer_dossier_produit(variante.name, appliquer=1)["dossier"]
        ctx = C.contexte(API.dossier(nom))
        API.nouvelle_version(nom, "Fiche technique", {"titre": "Fiche mère", "resume": "Fixture", "points_a_verifier": []}, ctx)
        compteur = F.articles_sans_fiche_technique(texte=self.suffix, nature="variantes")
        self.assertEqual((compteur["total_articles"], compteur["sans_fiche"]), (1, 1))
        # Images possibles aussi sur la variante, sans toucher au parent.
        P.ajouter_images_article(variante.name, [self.image("yellow")], principale=1, appliquer=1)
        self.assertFalse(frappe.db.get_value("Item", parent, "image"))
        # Ne pas déclencher d'analyse IA de cette photo pendant la recette de documents.
        from aquaworld_ia.documents_produit import observations as O
        with patch.object(frappe, "enqueue") as queue:
            r = F.generer_fiches_techniques([parent, variante.name], ia_du_site=1, appliquer=1)["travaux"]
            self.assertEqual(len(r), 1)
            queue.assert_called_once()
        def specificites(d, taches, *args):
            return ({t["article"]: V.normaliser_specificites({"specificites": {"texte": "Option A de recette"}}, t["article"], []) for t in taches}, {})
        with patch.object(frappe.db, "commit"), patch.object(T, "generer", return_value={"titre": "Fiche mère", "resume": "Fixture", "points_a_verifier": []}), patch.object(O, "lire_manquantes", return_value=(0, [])), patch.object(V, "_rediger_specificites", side_effect=specificites):
            F.executer_lot(nom, r[0]["token"], [parent, variante.name], utilisateur=self.user)
            d = API.dossier(nom)
            self.assertEqual(d.etat_traitement, "Terminé", d.message_traitement)
            fiches = V.dernieres_fiches(nom)
            self.assertIn(variante.name, fiches)
            self.assertTrue(fiches[variante.name].pdf)
            self.assertEqual(F.articles_sans_fiche_technique(texte=self.suffix, nature="variantes")["sans_fiche"], 0)

    def test_echec_pdf_conserve_version_et_etat_echec(self):
        from aquaworld_ia.documents_produit import service as API, traitement as T, latex as L
        with patch.object(frappe, "enqueue"):
            r = F.generer_fiches_techniques([self.code], ia_du_site=1, appliquer=1)["travaux"][0]
        rollback = frappe.db.rollback
        frappe.db.savepoint("recette_commit")
        with patch.object(frappe.db, "commit", side_effect=lambda: frappe.db.savepoint("recette_commit")), patch.object(frappe.db, "rollback", side_effect=lambda: rollback(save_point="recette_commit")), patch.object(T, "generer", return_value={"titre": "Fiche test", "resume": "Fixture", "points_a_verifier": []}), patch.object(L, "generer_pdf", side_effect=ValueError("PDF de test impossible")):
            F.executer_lot(r["dossier"], r["token"], [self.code], utilisateur=self.user)
            d = API.dossier(r["dossier"])
            self.assertEqual(d.etat_traitement, "Échec")
            self.assertIn("Versions conservées", d.message_traitement)
            docs = F._versions({"dossier": d.name})
            self.assertEqual(len(docs), 1)
            self.assertFalse(docs[0].pdf)

    def test_compte_sans_role_document_refuse_et_version_stale(self):
        with self.assertRaises(frappe.TimestampMismatchError):
            P.ajouter_images_article(self.code, [self.image("red")], appliquer=1, modifie_le="2000-01-01")
        from aquaworld_ia.documents_produit import service as API
        nom = F.preparer_dossier_produit(self.code, appliquer=1)["dossier"]
        with self.assertRaises(frappe.TimestampMismatchError):
            F.preparer_dossier_produit(self.code, {"consignes": "Ne pas écrire"}, appliquer=1, modifie_le="2000-01-01")
        self.assertNotEqual(API.dossier(nom).consignes, "Ne pas écrire")
        # Utilisateur authentifié sans droit Article ou Document ; ni aperçu ni génération.
        frappe.set_user("Administrator")
        user = "mcp-doc-refus-" + self.suffix + "@example.invalid"
        frappe.get_doc({"doctype": "User", "email": user, "first_name": "Refus test", "send_welcome_email": 0}).insert()
        frappe.set_user(user)
        for fn, kw in [(F.articles_sans_fiche_technique, {}), (F.generer_fiches_techniques, {"ia_du_site": 1, "codes": [self.code]}), (P.images_article, {"code": self.code})]:
            with self.assertRaises(frappe.PermissionError):
                fn(**kw)

    def version_pdf(self, compiler=False):
        from aquaworld_ia.documents_produit import service as API, contexte as C, latex as L
        import pymupdf
        nom = F.preparer_dossier_produit(self.code, appliquer=1)["dossier"]
        v = API.nouvelle_version(nom, "Fiche technique", {"titre": "Fiche PDF MCP", "resume": "Document de recette temporaire", "points_a_verifier": []}, C.contexte(API.dossier(nom)))
        if compiler:
            L.generer_pdf(v)
        else:
            with pymupdf.open() as pdf:
                pdf.new_page().insert_text((30, 30), "Recette telechargement MCP")
                b = pdf.tobytes()
            f = frappe.get_doc({"doctype": "File", "file_name": self.suffix + "-pdf.pdf", "content": b,
                                "attached_to_doctype": "Document Produit", "attached_to_name": v.name, "is_private": 1}).insert()
            v.db_set("pdf", f.file_url)
        return v

    def test_telechargement_pdf_reel_ressource_et_morceaux_identiques(self):
        import hashlib
        v = self.version_pdf(compiler=True)
        from aquaworld_ia.documents_produit.contexte import octets
        attendu = octets(v.pdf)
        avant = (str(v.modified), v.statut, frappe.db.count("Document Produit"))
        reponse = M.traiter({"id": 1, "method": "tools/call", "params": {"name": "telecharger_document_produit", "arguments": {"document": v.name}}}, D.appeler, D.CATALOGUE)["result"]
        self.assertFalse(reponse["isError"], reponse)
        self.assertEqual(base64.b64decode(reponse["content"][1]["resource"]["blob"]), attendu)
        info = reponse["structuredContent"]
        self.assertEqual(info["sha256"], hashlib.sha256(attendu).hexdigest())
        self.assertEqual(info["taille_octets"], len(attendu))
        self.assertEqual(info["statut"], "Brouillon")
        self.assertTrue(info["prive"])
        self.assertTrue(info["nom_fichier"].endswith(".pdf"))
        assemble = b""
        debut = 0
        while debut is not None:
            morceau = self.appel("telecharger_document_produit", {"document": v.name, "mode": "base64", "debut": debut,
                                 "taille": 4096, "sha256_attendu": info["sha256"]})
            assemble += base64.b64decode(morceau["contenu_base64"])
            self.assertLessEqual(morceau["octets_retournes"], 4096)
            debut = morceau["debut_suivant"]
        self.assertEqual(assemble, attendu)
        v.reload()
        self.assertEqual((str(v.modified), v.statut, frappe.db.count("Document Produit")), avant)

    def test_telechargement_erreurs_et_aucune_lecture_sans_droits(self):
        v = self.version_pdf()
        with self.assertRaises(frappe.TimestampMismatchError):
            F.telecharger_document_produit(v.name, mode="base64", sha256_attendu="0" * 64)
        for kw in ({"mode": "url"}, {"debut": -1}, {"debut": 1}, {"mode": "base64", "taille": 262145},
                   {"mode": "base64", "debut": 99_999_999}, {"sha256_attendu": "invalide"}):
            with self.assertRaises(frappe.ValidationError):
                F.telecharger_document_produit(v.name, **kw)
        pdf = v.pdf
        v.db_set("pdf", None)
        r = self.appel("telecharger_document_produit", {"document": v.name}, erreur=True)
        self.assertEqual(r["error_code"], "VALIDATION_ERROR")
        v.db_set("pdf", pdf)
        frappe.set_user("Guest")
        with patch("builtins.open") as ouvrir:
            r = self.appel("telecharger_document_produit", {"document": v.name}, erreur=True)
            self.assertEqual(r["error_code"], "PERMISSION_DENIED")
            ouvrir.assert_not_called()

    def test_telechargement_refuse_pdf_d_autre_document_ou_fichier_non_pdf(self):
        import pymupdf
        v = self.version_pdf()
        with pymupdf.open() as autre_pdf:
            autre_pdf.new_page().insert_text((30, 30), "Autre document sans rapport avec la version demandee")
            contenu = autre_pdf.tobytes()
        f = frappe.get_doc({"doctype": "File", "file_name": self.suffix + "-intrus.pdf", "content": contenu,
                            "attached_to_doctype": "Item", "attached_to_name": self.autre, "is_private": 1}).insert()
        v.db_set("pdf", f.file_url)
        with self.assertRaises(frappe.PermissionError):
            F.telecharger_document_produit(v.name)
        f = frappe.get_doc({"doctype": "File", "file_name": self.suffix + "-pas-pdf.txt", "content": b"un texte quelconque",
                            "attached_to_doctype": "Document Produit", "attached_to_name": v.name, "is_private": 1}).insert()
        v.db_set("pdf", f.file_url)
        with self.assertRaises(frappe.ValidationError):
            F.telecharger_document_produit(v.name)

    def test_telechargement_gros_pdf_borne_avec_repli_par_morceaux(self):
        v = self.version_pdf()
        with patch.object(F, "MAX_PDF_INTEGRE", 10):
            with self.assertRaises(frappe.ValidationError):
                F.telecharger_document_produit(v.name)
            morceau = F.telecharger_document_produit(v.name, mode="base64", taille=20)
            self.assertEqual(len(base64.b64decode(morceau["contenu_base64"])), 20)
            self.assertEqual(morceau["debut_suivant"], 20)
        with patch.object(F, "MAX_PDF", 10):
            with self.assertRaises(frappe.ValidationError):
                F.telecharger_document_produit(v.name, mode="base64")


if __name__ == "__main__":
    unittest.main(verbosity=2)
