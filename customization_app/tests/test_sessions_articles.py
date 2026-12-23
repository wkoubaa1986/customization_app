import copy
import unittest
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch, Mock

import frappe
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


class TestOuverture(unittest.TestCase):
    def setUp(self):
        self.cfg = dict(source_site="dev", db_admin_file="test", url_template="http://{site}")
        self.db = Mock()
        self.db.get_values.return_value = []
        self.db.get_value.return_value = None
        self.enterContext(patch.object(service, "config", return_value=self.cfg))
        self.enterContext(patch.object(service, "enabled", return_value=True))
        self.enterContext(patch.object(service, "access"))
        self.enterContext(patch.object(service, "get_url", lambda path: "https://dev.test" + path))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="auteur")))
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(in_test=False), create=True))
        self.enterContext(patch.object(frappe, "get_roles", return_value=[]))
        self.enterContext(patch.object(frappe, "db", self.db))
        self.doc = self.enterContext(patch.object(frappe, "get_doc"))
        self.creation = self.doc.return_value.insert
        self.creation.return_value = self.session("Preparation")
        self.queue = self.enterContext(patch.object(frappe, "enqueue"))

    def session(self, etat, numero=1):
        return frappe._dict(name=f"AS-{numero:024x}", owner="auteur", titre=f"Travail {numero}", etat=etat,
                            site_session=None if etat == "Preparation" else "copie", membres="[]")

    def refus(self):
        request = {"method": "tools/call", "params": {"name": "ouvrir_session_articles"}}
        result = M.M.traiter(request, M._appeler, M.CATALOGUE)["result"]
        self.assertTrue(result["isError"])
        detail = result["structuredContent"]
        self.assertEqual(detail["error_code"], "ACTIVE_SESSION_LIMIT")
        self.assertEqual(result["content"][0]["text"], detail["message"])
        for ligne in detail["sessions_actives"]:
            for valeur in ligne.values():
                self.assertIn(valeur, detail["message"])
        return detail

    def test_defaut_un_et_refus_detaille_sans_seconde_copie(self):
        premiere = service.ouvrir_session_articles()
        self.db.get_value.assert_called_once_with("User", "auteur", "name", for_update=True)
        self.db.get_values.return_value = [self.creation.return_value]
        detail = self.refus()
        self.assertEqual(detail["limite"], 1)
        self.assertIn("Tout validateur Sessions Articles", detail["message"])
        ligne, = detail["sessions_actives"]
        self.assertEqual(ligne["session"], premiere["session"])
        self.assertEqual(ligne["url_revue"], premiere["url_revue"])
        self.assertEqual((ligne["titre"], ligne["etat"]), ("Travail 1", "Preparation"))
        self.assertIn("voir_session_articles", ligne["action"])
        self.assertIn("abandonner_session_articles", ligne["action"])
        requete = self.db.get_values.call_args
        self.assertEqual(requete.args[1], {"owner": "auteur", "etat": ["not in", ["Abandonnee", "Publiee"]]})
        self.assertTrue(requete.kwargs["for_update"])
        self.creation.assert_called_once()
        self.queue.assert_called_once()

    def test_demande_rejouee_avant_le_plafond(self):
        premiere = service.ouvrir_session_articles(demande="reprise")
        doc = self.creation.return_value
        doc.etat = "En revue"
        self.db.get_values.reset_mock()
        self.db.get_values.return_value = [doc]
        self.db.get_value.return_value = doc.name
        self.doc.return_value = doc
        self.assertEqual(service.ouvrir_session_articles(demande="reprise")["session"], premiere["session"])
        self.db.get_value.assert_called_with(service.DT, {"request_key": plan.digest(["auteur", "reprise"])},
                                             "name", for_update=True)
        self.db.get_values.assert_not_called()
        self.queue.assert_called_once()

    def test_reglage_trois_et_consignes_par_etat(self):
        self.cfg["max_sessions_per_user"] = 3
        actives = [self.session("Ouverte"), self.session("En revue", 2)]
        self.db.get_values.return_value = actives
        self.creation.return_value = self.session("Preparation", 3)
        service.ouvrir_session_articles()
        actives.append(self.session("Erreur", 3))
        detail = self.refus()
        self.assertEqual(detail["limite"], 3)
        ouverte, revue, erreur = detail["sessions_actives"]
        self.assertIn("Continuer", ouverte["action"])
        for mot in ("reprendre_session_articles", "validation humaine", "abandonner_session_articles"):
            self.assertIn(mot, revue["action"])
        self.assertIn("voir_session_articles", erreur["action"])
        self.assertIn("abandonner_session_articles", erreur["action"])
        self.queue.assert_called_once()

    def test_ma_session_active_reste_visible_avant_les_recentes_sans_doublon(self):
        docs = [self.session("Publication"), self.session("Ouverte", 2), self.session("Publiee", 3)]
        active, autre, recente = [d.name for d in docs]
        with patch.object(frappe, "get_all", side_effect=[[active, autre], [recente, autre]]) as liste, \
                patch.object(service, "load", side_effect=docs):
            resultat = service.mes_sessions_articles()
        self.assertEqual([ligne["session"] for ligne in resultat], [active, autre, recente])
        self.assertEqual(liste.call_args_list[0].kwargs["filters"]["owner"], "auteur")
        self.db.get_values.return_value = [docs[0]]
        action = self.refus()["sessions_actives"][0]["action"]
        self.assertIn("Attendre", action)
        self.assertNotIn("abandonner", action)

    def test_plafond_apres_validation_renvoie_vers_une_action_humaine(self):
        doc = self.session("Approuvee")
        self.db.get_values.return_value = [doc]
        action = self.refus()["sessions_actives"][0]["action"]
        self.assertIn("Reprendre les modifications", action)
        self.assertIn("l’abandonner lui-même", action)
        self.assertNotIn("abandonner_session_articles", action)
        doc.site_session = None  # Lot inverse sans copie à rouvrir.
        self.assertNotIn("Reprendre", self.refus()["sessions_actives"][0]["action"])


class TestAbandon(unittest.TestCase):
    def setUp(self):
        self.doc = frappe._dict(name="AS-" + "a" * 24, etat="Approuvee", site_session="copie",
                                approved_by="Responsable", review_hash="empreinte")
        self.agent = next(iter(service.TECHNIQUES - {"Guest"}))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user=self.agent)))
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(in_test=False), create=True))
        self.enterContext(patch.object(frappe, "get_roles", return_value=[]))
        self.enterContext(patch.object(service, "get_url", lambda path: path))
        self.enterContext(patch.object(service, "enabled", return_value=True))
        self.enterContext(patch.object(D, "actif", return_value=True))
        self.load = self.enterContext(patch.object(service, "load", return_value=self.doc))
        self.worker = self.enterContext(patch.object(service, "call_worker"))
        self.save = self.enterContext(patch.object(service, "save", side_effect=lambda doc, **kw: doc.update(kw)))

        def throw(message, exc=frappe.ValidationError):
            raise exc(message)

        self.enterContext(patch.object(frappe, "throw", side_effect=throw))

    def test_validation_protegee_avant_gel_ou_ecriture_meme_sans_copie(self):
        for user in service.TECHNIQUES:
            frappe.session.user = user
            for site in ("copie", None):
                with self.subTest(user=user, site=site):
                    self.doc.site_session = site
                    with self.assertRaisesRegex(frappe.PermissionError, "validée par Responsable.*l’abandonner lui-même"):
                        service.abandonner_session_articles(self.doc.name)
                    self.load.assert_called_with(self.doc.name, lock=True)
                    self.assertFalse(service.view(self.doc)["peut_abandonner"])
        self.worker.assert_not_called()
        self.save.assert_not_called()

    def test_mcp_meme_avec_un_compte_individuel_puis_ecran_humain(self):
        for user in (self.agent, "humain"):
            frappe.session.user = user
            for appeler, catalogue in ((M._appeler, M.CATALOGUE), (D.appeler, D.CATALOGUE)):
                with self.subTest(user=user, serveur=appeler.__module__):
                    args = {"session": self.doc.name}
                    vue = appeler("voir_session_articles", args)
                    self.assertFalse(vue["peut_abandonner"])
                    self.assertFalse(vue["peut_reprendre"])
                    with self.assertRaises(frappe.PermissionError):
                        appeler("reprendre_session_articles", args)
                    requete = {"method": "tools/call", "params": {"name": "abandonner_session_articles", "arguments": args}}
                    resultat = M.M.traiter(requete, appeler, catalogue)["result"]
                    self.assertTrue(resultat["isError"])
                    self.assertEqual(resultat["structuredContent"]["error_code"], "PERMISSION_DENIED")
                    self.assertEqual(resultat["content"][0]["text"],
                                     "La session est validée par Responsable. Demander à l’utilisateur de la publier, "
                                     "ou de l’abandonner lui-même sur l’écran de revue.")
        self.worker.assert_not_called()
        self.save.assert_not_called()
        self.assertTrue(service.view(self.doc)["peut_reprendre"])
        self.assertTrue(service.view(self.doc)["peut_abandonner"])
        self.assertEqual(service.abandonner_session_articles(self.doc.name)["etat"], "Abandonnee")
        self.worker.assert_called_once_with(self.doc, "freeze", review_hash="abandonnee")
        self.save.assert_called_once_with(self.doc, etat="Abandonnee", site_session="copie")

    def test_autres_outils_ne_perdent_pas_la_validation(self):
        for nom, args in (
            ("preparer_revue_articles", {}),
            ("retirer_changement_session", {"changement": "ligne"}),
            ("preparer_changement_unite", dict(article="A", nouvelle_unite="Kg", facteur=1, motif="Test")),
            ("editer_article", {"code": "A"}),
            ("publier_session_articles", {"empreinte": "périmée"}),
        ):
            with self.subTest(nom=nom), self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
                M._appeler(nom, dict(session=self.doc.name, **args))
        self.worker.assert_not_called()
        self.save.assert_not_called()
        with patch.object(frappe, "enqueue") as enqueue:
            vue = M._appeler("publier_session_articles", dict(session=self.doc.name, empreinte="empreinte"))
            self.assertEqual(vue["etat"], "Publication")
            enqueue.assert_called_once()

    def test_abandon_mcp_avant_validation_et_rejeu(self):
        from customization_app.sessions_articles import provision
        for etat in ("Preparation", "Ouverte", "En revue", "Erreur"):
            with self.subTest(etat=etat), patch.object(provision, "site_interrompu", return_value=None), \
                    patch.object(service, "config", return_value={}):
                site = None if etat in {"Preparation", "Erreur"} else "copie"
                self.doc.update(etat=etat, site_session=site, approved_by=None)
                self.worker.reset_mock()
                self.save.reset_mock()
                self.assertTrue(service.view(self.doc)["peut_abandonner"])
                for _ in range(2):
                    vue = M._appeler("abandonner_session_articles", {"session": self.doc.name})
                    self.assertEqual(vue["etat"], "Abandonnee")
                    self.assertFalse(vue["peut_abandonner"])
                self.save.assert_called_once_with(self.doc, etat="Abandonnee", site_session=site)
                if site:
                    self.worker.assert_called_once_with(self.doc, "freeze", review_hash="abandonnee")
                else:
                    self.worker.assert_not_called()

    def test_publication_en_cours_ou_terminee_reste_protegee(self):
        frappe.session.user = "humain"
        for etat in ("Publication", "Publiee"):
            self.doc.etat = etat
            self.assertFalse(service.view(self.doc)["peut_abandonner"])
            with self.assertRaises(frappe.ValidationError):
                service.abandonner_session_articles(self.doc.name)
        self.worker.assert_not_called()
        self.save.assert_not_called()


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
            self.assertEqual(len(M.liste()), 23)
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
                    texte = module.CATALOGUE["instructions"]()
                    self.assertEqual("SESSIONS ARTICLES" in texte, enabled)
                    if enabled:
                        descriptions = {t["name"]: t["description"] for t in module.liste()}
                        for consigne in (texte, descriptions["abandonner_session_articles"]):
                            self.assertIn("Ne jamais abandonner une session validée", consigne)
                            self.assertIn("écran de revue", consigne)
                        for consigne in (texte, descriptions["ouvrir_session_articles"], descriptions["mes_sessions_articles"]):
                            self.assertIn("mes_sessions_articles", consigne)
                            self.assertIn("Une seule session active", consigne)
                            self.assertIn("Ne jamais en ouvrir une seconde", consigne)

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
