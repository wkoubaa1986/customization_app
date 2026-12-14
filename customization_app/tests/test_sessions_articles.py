import copy
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch, Mock

from customization_app.sessions_articles import plan, service, worker
from customization_app import mcp_articles as M, mcp_dev as D


def snapshot():
    return {"schema": "schema1", "links": {"Item": {"fields": ["variant_of"], "tables": {}},
            "Item Price": {"fields": ["item_code"], "tables": {}}},
            "identities": {"Item": {"A": "original"}},
            "documents": {"Item": {"A": {"name": "A", "item_code": "A", "item_name": "Article",
                                        "description": "Ancienne", "brand": "Marque", "barcodes": []}},
                          "Item Price": {"P": {"name": "P", "item_code": "A", "price_list_rate": 10}}}}


class TestPlans(unittest.TestCase):
    def test_aucune_difference(self):
        base = snapshot()
        self.assertEqual(plan.build(base, base)["operations"], [])

    def test_conflit_champ_modifie_en_prod(self):
        base = snapshot(); dev = copy.deepcopy(base); live = copy.deepcopy(base)
        dev["documents"]["Item"]["A"]["description"] = "Proposée"
        live["documents"]["Item"]["A"]["description"] = "Prod récente"
        changes = plan.build(base, dev)
        error = plan.conflicts(changes, live)
        self.assertEqual(error[0]["field"], "description")
        self.assertEqual(error[0]["live"], "Prod récente")

    def test_modification_independante_conservee(self):
        base = snapshot(); dev = copy.deepcopy(base); live = copy.deepcopy(base)
        dev["documents"]["Item"]["A"]["description"] = "Proposée"
        live["documents"]["Item"]["A"]["brand"] = "Nouvelle marque en prod"
        changes = plan.build(base, dev)
        self.assertEqual(plan.conflicts(changes, live), [])
        self.assertEqual(set(changes["operations"][0]["changes"]), {"description"})

    def test_table_enfant_concurrente(self):
        base = snapshot(); dev = copy.deepcopy(base); live = copy.deepcopy(base)
        dev["documents"]["Item"]["A"]["barcodes"] = [{"name": "d", "barcode": "111"}]
        live["documents"]["Item"]["A"]["barcodes"] = [{"name": "p", "barcode": "222"}]
        self.assertEqual(plan.conflicts(plan.build(base, dev), live)[0]["field"], "barcodes")

    def test_suppression_et_schema_refuses(self):
        base = snapshot(); dev = copy.deepcopy(base)
        del dev["documents"]["Item"]["A"]
        with self.assertRaises(ValueError): plan.build(base, dev)
        dev = copy.deepcopy(base); dev["schema"] = "schema2"
        with self.assertRaises(ValueError): plan.build(base, dev)

    def test_creation_et_collision(self):
        base = snapshot(); dev = copy.deepcopy(base)
        dev["documents"]["Item"]["B"] = {"name": "B", "item_code": "B"}
        changes = plan.build(base, dev)
        self.assertEqual(plan.conflicts(changes, base), [])
        self.assertEqual(plan.conflicts(changes, dev)[0]["reason"], "exists")

    def test_renommage_preserve_liens_sans_republier_prix(self):
        base = snapshot()
        dev = plan.renamed_snapshot(base, [{"old": "A", "new": "B"}])
        changes = plan.build(base, dev, [{"old": "A", "new": "B"}])
        self.assertEqual(changes["operations"], [])
        self.assertEqual(plan.conflicts(changes, base), [])
        self.assertEqual(base["documents"]["Item Price"]["P"]["item_code"], "A")

    def test_renommage_puis_modification(self):
        base = snapshot()
        dev = plan.renamed_snapshot(base, [{"old": "A", "new": "C"}])
        dev["documents"]["Item"]["C"]["description"] = "Nouvelle"
        changes = plan.build(base, dev, [{"old": "A", "new": "B"}, {"old": "B", "new": "C"}])
        self.assertEqual(changes["renames"][0]["old"], "A")
        self.assertEqual(changes["operations"][0]["name"], "C")
        self.assertEqual(plan.conflicts(changes, base), [])

    def test_article_supprime_et_recree_refuse(self):
        base = snapshot(); dev = copy.deepcopy(base); live = copy.deepcopy(base)
        dev["documents"]["Item"]["A"]["description"] = "Nouvelle"
        live["identities"]["Item"]["A"] = "autre-fiche"
        self.assertEqual(plan.conflicts(plan.build(base, dev), live)[0]["reason"], "replaced")

    def test_valeurs_stock_et_systeme_exclues(self):
        cleaned = plan.clean({"name": "A", "valuation_rate": 100, "last_purchase_rate": 80,
                              "opening_stock": 2, "modified": "date", "description": "valeur"}, "Item")
        self.assertEqual(cleaned, {"name": "A", "description": "valeur"})

    def test_empreinte_depend_du_lot_et_des_fichiers(self):
        a = {"plan": {}, "files": [{"sha256": "abc"}]}
        self.assertEqual(plan.digest(a), plan.digest(copy.deepcopy(a)))
        b = copy.deepcopy(a); b["files"][0]["sha256"] = "def"
        self.assertNotEqual(plan.digest(a), plan.digest(b))


class TestCatalogueSessions(unittest.TestCase):
    def test_sans_configuration_articles(self):
        import frappe
        from customization_app import mcp_chatgpt
        from customization_app.sessions_articles import sandbox
        from importlib import reload
        from requests import Session

        site = SimpleNamespace(conf={}, flags=SimpleNamespace(in_test=False))
        requete = Session.request
        with patch.object(frappe, "local", site), patch.object(frappe, "conf", {}), \
                patch.object(Session, "request", requete):
            reload(sandbox)
            self.assertFalse(sandbox.active())
            self.assertFalse(service.enabled())
            sandbox.before_request()
            sandbox.before_job()
            sandbox.guard_document(None)
            sandbox.record_rename(None, None, "A", "B")
            self.assertIs(Session.request, requete)
            self.assertFalse(service.OUTILS.keys() & {t["name"] for t in M.liste()})
            self.assertEqual(M.UI.resources(), [])
            with patch.object(mcp_chatgpt, "servir") as servir:
                mcp_chatgpt.serveur()
                self.assertIs(servir.call_args.args[-1], mcp_chatgpt.CATALOGUE)
                M.serveur()
                self.assertIs(servir.call_args.args[-1], M.CATALOGUE)

    def test_isolation_http_dans_un_worker_partage(self):
        import frappe
        from requests import Session
        from customization_app.sessions_articles import sandbox

        def requete(session, method, url, **kwargs):
            return "réponse simulée"

        conf = {"articles_session_id": "copie"}
        with patch.object(Session, "request", requete), patch.object(sandbox, "lock"), \
                patch.object(frappe, "local", SimpleNamespace(conf=conf)), \
                patch.object(frappe, "flags", SimpleNamespace(articles_session_image=False)), \
                patch.object(frappe, "throw", side_effect=frappe.PermissionError):
            sandbox.before_job()
            with self.assertRaises(frappe.PermissionError):
                Session().get("https://example.invalid")
            conf.clear()
            self.assertEqual(Session().get("https://example.invalid"), "réponse simulée")

    def test_instructions_sessions_uniquement_si_activees(self):
        for enabled in (False, True):
            with patch.object(service, "enabled", return_value=enabled):
                for module in (M, D):
                    self.assertEqual("SESSIONS ARTICLES" in module.CATALOGUE["instructions"](), enabled)

    def test_session_obligatoire_et_validation_humaine_non_exposee(self):
        with patch.object(service, "enabled", return_value=True):
            for module in (M, D):
                tools = {t["name"]: t for t in module.liste()}
                self.assertIn("ouvrir_session_articles", tools)
                self.assertIn("session", tools["renommer_article"]["inputSchema"]["required"])
                self.assertNotIn("approuver", tools)
                if module is D:
                    self.assertNotIn("creer_champ_article", tools)
                else:
                    self.assertIn("session", tools["creer_champ_article"]["inputSchema"]["required"])
        self.assertNotIn("session", M.OUTILS_METIER["renommer_article"][3])

    def test_aucun_repli_sur_ecriture_directe(self):
        with patch.object(service, "enabled", return_value=True), patch.object(service, "dispatch", side_effect=ValueError("Session manquante")), patch.object(M, "_appeler_direct") as direct:
            with self.assertRaises(ValueError): M._appeler("renommer_article", {"code": "A", "nouveau_code": "B"})
            direct.assert_not_called()


class TestReprisePublication(unittest.TestCase):
    def test_reponse_perdue_conserve_le_gel(self):
        from customization_app.assistant_editeur_articles import ErreurEdition
        for error, expected in ((TimeoutError(), "Publication"),
                                (ErreurEdition("Conflit", code="PUBLICATION_CONFLICT"), "Approuvee")):
            review = {"plan": {}, "files": []}
            doc = SimpleNamespace(name="AS-" + "a" * 24, etat="Publication", approved_by="Administrator",
                                  review_json=plan.canonical(review), review_hash=plan.digest(review),
                                  site_source="source", site_session="articles-as-test.localhost", reload=Mock())
            db = Mock()
            with patch.object(worker, "frappe", SimpleNamespace(get_doc=lambda *a, **k: doc, db=db, ValidationError=ValueError)), \
                    patch.object(worker, "config", return_value={"source_site": "source"}), \
                    patch.object(worker, "session_rpc", return_value=review), \
                    patch.object(worker, "bench", return_value=Path("/tmp")), \
                    patch.object(worker, "source_rpc", side_effect=error), \
                    patch.object(worker, "save") as save:
                worker.publier(doc.name)
                self.assertEqual(save.call_args.kwargs["etat"], expected)


if __name__ == "__main__":
    unittest.main()
