"""Contrat public historique et séparation des trois configurations Articles."""
import unittest
from unittest.mock import Mock, patch

import frappe
from customization_app import mcp_articles as mcp
from customization_app.sessions_articles import plan


class TestContratArticles(unittest.TestCase):
    nouveaux = ("renommer_article", "creer_fiche_article", "editer_article", "creer_champ_article",
                "modifier_champ_article", "creer_attribut", "modifier_attribut", "enregistrer_tarif",
                "enregistrer_promotion")

    def test_contrat_historique_17c9c96(self):
        for conf in ({}, {"developer_mode": 1}, {"assistant_catalogue_dev": 1},
                     {"developer_mode": "0", "assistant_catalogue_dev": "1"}):
            with self.subTest(conf=conf), patch.object(frappe, "conf", conf), patch.object(mcp.T, "enabled", return_value=False):
                serveur = mcp.CATALOGUE
                self.assertEqual(serveur["version"], "1.0.0")
                schemas = {o["name"]: o["inputSchema"] for o in mcp.liste()}
                self.assertEqual(len(schemas), 23)
                # Empreinte des noms et des schémas complets extraits du commit historique.
                self.assertEqual(plan.digest(schemas), "2481e41924f2377009e39554a59f2e101adfbc5376a90f2eb94ba6297f97d0c5")
                self.assertEqual(set(serveur["outils"]), set(schemas))
                for nom in (*self.nouveaux, *mcp.D.OUTILS, *mcp.T.OUTILS):
                    appel = Mock()
                    reponse = mcp.M.traiter({"method": "tools/call", "params": {"name": nom}}, appel, serveur)
                    self.assertEqual(reponse["error"]["code"], -32602)
                    appel.assert_not_called()
                    with self.assertRaisesRegex(mcp.M.ArgumentsInvalides, "inconnu"):
                        mcp._appeler(nom, {})

    def test_les_neuf_exigent_une_session(self):
        with patch.object(mcp.T, "enabled", return_value=True):
            schemas = {o["name"]: o["inputSchema"] for o in mcp.liste()}
            for nom in self.nouveaux:
                self.assertIn("session", schemas[nom]["required"])
            self.assertNotIn("approuver", schemas)


class TestLecturesDirectes(unittest.TestCase):
    def test_schemas_et_routage_de_tout_le_catalogue(self):
        from customization_app.sessions_articles import worker
        doc = frappe._dict(name="AS-" + "a" * 24, etat="En revue")
        self.enterContext(patch.object(frappe.local, "site", "dev", create=True))
        self.enterContext(patch.object(mcp.mcp_dev.A, "moi", autospec=True, return_value={"utilisateur": "lecteur"}))
        with patch.object(mcp.T, "enabled", return_value=True), patch.object(mcp.mcp_dev, "actif", return_value=True), \
                patch.object(frappe, "session", frappe._dict(user="lecteur")), patch.object(frappe, "throw", side_effect=ValueError), \
                patch.object(mcp.T, "access") as acces, patch.object(mcp.T, "load", return_value=doc) as load, \
                patch.object(worker, "source_rpc", return_value={"source": True}) as source, \
                patch.object(mcp.T, "call_worker", return_value={"anomalies": []}) as copie:
            for serveur, appeler in ((mcp, mcp._appeler), (mcp.mcp_dev, mcp.mcp_dev.appeler)):
                outils = {o["name"]: o for o in serveur.liste()}
                exclus = mcp.T.OUTILS_NON_TRANSFERABLES | {"definir_garantie"} if serveur is mcp.mcp_dev else set()
                self.assertEqual(mcp.OUTILS_COPIE.keys() - outils.keys(), exclus)
                for nom, (_, _, ecriture, _) in mcp.OUTILS_COPIE.items():
                    if nom in exclus:
                        continue
                    with self.subTest(serveur=serveur.__name__, nom=nom):
                        for mock in (acces, source, load, copie):
                            mock.reset_mock()
                        self.assertIn(nom, serveur.CATALOGUE["outils"])
                        schema = outils[nom]["inputSchema"]
                        self.assertIn("session", schema["properties"])
                        self.assertEqual("session" in schema["required"], ecriture)
                        self.assertEqual(outils[nom]["annotations"]["readOnlyHint"], not ecriture)
                        if ecriture:
                            with self.assertRaises(ValueError):
                                appeler(nom, {})
                            source.assert_not_called()
                            copie.assert_not_called()
                            load.assert_not_called()
                            continue
                        publie = appeler(nom, {})
                        self.assertEqual(publie["environnement"], "Source publiée")
                        self.assertEqual(publie["resultat"], {"source": True})
                        self.assertNotIn("session", publie)
                        if nom == "moi" and serveur is mcp.mcp_dev:
                            self.assertEqual((publie["site"], publie["utilisateur"]), ("dev", "lecteur"))
                            self.assertIn("chercher_client", publie["actions"])
                        acces.assert_called_once()
                        load.assert_not_called()
                        copie.assert_not_called()
                        source.assert_called_once_with("read_tool", tool=nom, arguments={}, user="lecteur")
                        reponse = appeler(nom, {"session": doc.name})
                        self.assertEqual(reponse["environnement"], "Session " + doc.name)
                        self.assertEqual(reponse["session"], doc.name)
                        load.assert_called_once_with(doc.name, lock=True)
                        copie.assert_called_once_with(doc, "tool", tool=nom, arguments={}, writing=False, user="lecteur")
                        source.assert_called_once()

    def test_ni_repli_sur_session_invalide_ni_lecture_sans_droits(self):
        from customization_app.sessions_articles import worker
        with patch.object(mcp.T, "enabled", return_value=True), patch.object(frappe, "throw", side_effect=ValueError), \
                patch.object(mcp.T, "access", side_effect=frappe.PermissionError), patch.object(worker, "source_rpc") as source, \
                patch.object(mcp.T, "call_worker") as copie:
            for valeur in ("", None):
                with self.assertRaises(ValueError):
                    mcp._appeler("chercher_article", {"session": valeur})
            for args in ({}, {"session": "AS-" + "a" * 24}):
                with self.assertRaises(frappe.PermissionError):
                    mcp._appeler("chercher_article", args)
            source.assert_not_called()
            copie.assert_not_called()

    def test_rpc_refuse_toutes_les_ecritures_meme_si_annoncees_comme_lectures(self):
        from customization_app.sessions_articles import runner, medias
        interdits = {nom for nom, spec in mcp.OUTILS_COPIE.items() if spec[2]} | set(mcp.T.OUTILS) | {"inconnu"}
        with patch.object(frappe, "set_user") as ident, patch.object(mcp, "_appeler_direct") as direct, \
                patch.object(medias, "appeler") as media, patch.object(runner, "_warranty_tool") as garantie:
            for nom in interdits:
                with self.subTest(nom=nom), self.assertRaises(frappe.PermissionError):
                    runner.execute(dict(operation="read_tool", tool=nom, writing=False, user="auteur", arguments={}))
            for mock in (ident, direct, media, garantie):
                mock.assert_not_called()

    def test_site_source_avec_sessions_garde_le_verrou_des_appels_directs_et_les_roles(self):
        from customization_app.sessions_articles import runner, sandbox
        args = dict(operation="read_tool", tool="chercher_article", user="lecteur", arguments={"texte": "sel"})
        db = Mock()
        db.get_value.return_value = True
        with patch.object(mcp.T, "enabled", return_value=True), patch.object(sandbox, "active", return_value=False), \
                patch.object(frappe, "db", db), patch.object(frappe, "set_user") as ident, \
                patch.object(frappe, "flags", frappe._dict()), patch.object(frappe, "throw", side_effect=frappe.PermissionError), \
                patch.object(frappe, "only_for") as role, patch.object(mcp.R, "chercher_article", autospec=True, return_value=[]) as lire:
            for transaction, rpc in ((False, False), (True, False), (False, True)):
                frappe.flags.update(read_only=transaction, articles_source_read=rpc)
                with self.assertRaises(frappe.PermissionError):
                    mcp._appeler_direct("chercher_article", {})
            lire.assert_not_called()
            frappe.flags.update(read_only=True, articles_source_read=True)
            self.assertEqual(runner.execute(args), [])
            ident.assert_called_once_with("lecteur")
            role.assert_called_once_with((mcp.R.ROLE, "System Manager"), message=True)
            lire.assert_called_once_with(texte="sel")
            role.side_effect = frappe.PermissionError
            with self.assertRaises(frappe.PermissionError):
                runner.execute(args)
            lire.assert_called_once()


class TestErreursSession(unittest.TestCase):
    def test_refus_manuel_article_depuis_les_deux_serveurs_et_les_deux_sites(self):
        from customization_app.sessions_articles import runner, worker
        from customization_app import mcp_dev
        session = frappe._dict(name="AS-" + "0" * 24, etat="Ouverte", site_session="articles-as-recette")
        flags = frappe._dict(error_message="No permission for Manuel Article")
        def simuler_rpc(cmd, input, **options):
            import json
            args = json.loads(input)
            self.assertEqual(args["operation"], "tool" if args.get("session") else "read_tool")
            return Mock(stdout=worker.PREFIX + json.dumps(runner.erreur_rpc(frappe.PermissionError(), args)))
        with patch.object(frappe, "local", frappe._dict(flags=flags)), patch.object(frappe, "_", lambda s: s), \
                patch.object(frappe, "session", frappe._dict(user="privé")), patch.object(mcp_dev, "actif", return_value=True), \
                patch.object(worker, "config", return_value=dict(source_site="dev", enabled=True)), \
                patch.object(mcp.T, "enabled", return_value=True), patch.object(mcp.T, "access"), \
                patch.object(mcp.T, "load", return_value=session), patch.object(worker, "bench", return_value="/tmp"), \
                patch.object(worker.subprocess, "run", side_effect=simuler_rpc) as rpc:
            for serveur, appeler in ((mcp, mcp._appeler), (mcp_dev, mcp_dev.appeler)):
                for args in ({"dossier": "privé"}, {"dossier": "privé", "session": session.name}):
                    with self.subTest(serveur=serveur.__name__, copie="session" in args):
                        requete = {"method": "tools/call", "params": {"name": "documents_produit", "arguments": args}}
                        reponse = mcp.M.traiter(requete, appeler, serveur.CATALOGUE)["result"]
                        self.assertTrue(reponse["isError"])
                        detail = reponse["structuredContent"]
                        self.assertEqual((detail["error_code"], detail["origine"]), ("PERMISSION_DENIED", "permission"))
                        self.assertEqual(reponse["content"][0]["text"], detail["message"])
                        for terme in ("PermissionError", "documents_produit", "Manuel Article"):
                            self.assertIn(terme, detail["message"])
                        self.assertNotIn("privé", str(reponse))
            self.assertEqual(rpc.call_count, 4)

    def test_repli_sans_arguments_ni_diagnostics_internes(self):
        from customization_app.assistant_editeur_articles import ErreurEdition
        from customization_app.sessions_articles import runner, worker
        args = dict(operation="tool", tool="lancer_document_produit", arguments={"action": "privé"})
        with patch.object(frappe, "local", frappe._dict(flags={"error_message": "No permission for Item privé"})), \
                patch.object(frappe, "_", lambda s: s):
            for exc in (frappe.PermissionError("privé"), ValueError("  "), frappe.ValidationError(),
                        ErreurEdition(" "), RuntimeError("privé")):
                with self.subTest(exc=exc):
                    r = runner.erreur_rpc(exc, args)
                    self.assertIn(type(exc).__name__, r["message"])
                    self.assertIn(args["tool"], r["message"])
                    self.assertNotIn("privé", str(r))
                    self.assertTrue(worker._message(exc).strip())
            r = runner.erreur_rpc(ErreurEdition("Conflit", code="PUBLICATION_CONFLICT", conflits=["article"]), args)
            self.assertEqual(r, dict(ok=False, error_code="PUBLICATION_CONFLICT", message="Conflit",
                                     details={"origine": "connecteur", "conflits": ["article"]}))


class TestOutilsGarantie(unittest.TestCase):
    def test_absents_hors_sessions_y_compris_en_combine_dev(self):
        for combine in (False, True):
            with self.subTest(combine=combine), patch.object(mcp.T, "enabled", return_value=False), \
                    patch.object(mcp.mcp_dev, "actif", return_value=combine):
                noms = {o["name"] for o in mcp.liste()}
                for outil in ("voir_garantie", "definir_garantie"):
                    self.assertNotIn(outil, noms)
                    self.assertNotIn(outil, mcp.CATALOGUE["outils"])
                    with self.assertRaises(mcp.M.ArgumentsInvalides):
                        mcp._appeler(outil, {})

    def test_schema_et_appel_de_lecture_publiee(self):
        from customization_app.sessions_articles import worker
        with patch.object(mcp.T, "enabled", return_value=True), patch.object(mcp.T, "access") as acces, \
                patch.object(frappe, "session", frappe._dict(user="lecteur")), \
                patch.object(worker, "source_rpc", return_value={"article": "A"}) as source:
            outils = {o["name"]: o for o in mcp.liste()}
            self.assertEqual(outils["voir_garantie"]["inputSchema"]["required"], ["article"])
            self.assertTrue(outils["voir_garantie"]["annotations"]["readOnlyHint"])
            self.assertIn("session", outils["definir_garantie"]["inputSchema"]["required"])
            self.assertFalse(outils["definir_garantie"]["annotations"]["readOnlyHint"])
            self.assertEqual(mcp._appeler("voir_garantie", {"article": "A"})["resultat"], {"article": "A"})
            source.assert_called_once_with("read_tool", tool="voir_garantie", user="lecteur", arguments={"article": "A"})
            acces.assert_called_once()

    def test_routage_dans_la_copie_et_gel_des_ecritures(self):
        session = frappe._dict(name="S", etat="Ouverte")
        args = dict(cible_type="Item", cible="A", actif=True, duree_mois=6)
        with patch.object(mcp.T, "enabled", return_value=True), patch.object(mcp.T, "load", return_value=session), \
                patch.object(frappe, "throw", side_effect=ValueError), patch.object(frappe, "session", frappe._dict(user="auteur")), \
                patch.object(mcp.T, "call_worker") as worker:
            with self.assertRaises(ValueError):
                mcp._appeler("definir_garantie", args)
            worker.assert_not_called()
            mcp._appeler("definir_garantie", dict(session="S", **args))
            worker.assert_called_once_with(session, "tool", tool="definir_garantie", arguments=args, writing=True, user="auteur")
            worker.reset_mock()
            session.etat = "En revue"
            with self.assertRaises(ValueError):
                mcp._appeler("definir_garantie", dict(session="S", **args))
            worker.assert_not_called()
            mcp._appeler("voir_garantie", dict(session="S", article="A"))
            worker.assert_called_once_with(session, "tool", tool="voir_garantie", arguments={"article": "A"},
                                           writing=False, user="auteur")

    def test_worker_verifie_la_copie_et_identite_avant_ecriture(self):
        from customization_app import garanties
        from customization_app.sessions_articles import runner, sandbox
        args = dict(operation="tool", tool="definir_garantie", arguments=dict(cible_type="Item", cible="A",
                    duree_mois=4, actif=True, exclusions=""), user="auteur", session="S")
        with patch.object(sandbox, "active", return_value=True), patch.object(frappe, "conf", frappe._dict(articles_session_id="S")), \
                patch.object(sandbox, "isolate_http"), patch.object(sandbox, "lock"), patch.object(frappe, "set_user") as ident, \
                patch.object(frappe, "only_for") as droit, patch.object(garanties, "definir_garantie", autospec=True, return_value={}) as ecrire:
            with self.assertRaises(ValueError):
                runner.execute(dict(args, session="Autre"))
            ecrire.assert_not_called()
            runner.execute(args)
            ident.assert_called_with("auteur")
            droit.assert_called_once()
            ecrire.assert_called_once_with(**args["arguments"])

    def test_worker_lecture_publiee_sous_les_droits_de_l_appelant(self):
        from customization_app import garanties
        from customization_app.sessions_articles import runner, sandbox
        db = Mock()
        db.get_value.side_effect = (False, True)
        args = dict(operation="read_tool", tool="voir_garantie", user="lecteur", arguments={"article": "A"})
        with patch.object(sandbox, "active", return_value=False), patch.object(frappe, "db", db), \
                patch.object(frappe, "set_user") as ident, patch.object(frappe, "only_for") as droit, \
                patch.object(garanties, "voir_garantie", autospec=True, return_value={"article": "A"}) as lire:
            with self.assertRaises(frappe.PermissionError):
                runner.execute(args)
            lire.assert_not_called()
            self.assertEqual(runner.execute(args), {"article": "A"})
            ident.assert_called_once_with("lecteur")
            droit.assert_called_once()
            lire.assert_called_once_with(article="A")


class TestOutilDetecteur(unittest.TestCase):
    nom = "detecter_erreurs_catalogue"

    def test_combine_dev_et_articles_en_lecture_seule(self):
        for sessions in (False, True):
            with self.subTest(sessions=sessions), patch.object(mcp.T, "enabled", return_value=sessions), \
                    patch.object(mcp.mcp_dev, "actif", return_value=True):
                for catalogue in (mcp, mcp.mcp_dev):
                    outil = next(o for o in catalogue.liste() if o["name"] == self.nom)
                    self.assertTrue(outil["annotations"]["readOnlyHint"])
                    self.assertFalse(outil["annotations"]["destructiveHint"])
                    self.assertNotIn("session", outil["inputSchema"]["required"])
                    self.assertEqual("session" in outil["inputSchema"]["properties"], sessions)
                    self.assertIn(self.nom, catalogue.CATALOGUE["outils"])

    def test_combine_dev_sans_sessions_et_pas_de_copie_implicite(self):
        with patch.object(mcp.T, "enabled", return_value=False), patch.object(mcp.mcp_dev, "actif", return_value=True), \
                patch.object(mcp.D, self.nom, autospec=True, return_value={"total": 0}) as audit:
            for appeler in (mcp.mcp_dev.appeler, mcp._appeler):
                self.assertEqual(appeler(self.nom, {"article": "A"}), {"total": 0})
                audit.assert_called_with(article="A")
                with self.assertRaises(mcp.M.ArgumentsInvalides):
                    appeler(self.nom, {"session": "S"})
            self.assertEqual(audit.call_count, 2)

    def test_source_et_copie_depuis_les_deux_catalogues(self):
        from customization_app.sessions_articles import worker
        args = {"categories": ["prix"], "limite": 2}
        doc = frappe._dict(name="S", etat="En revue")
        proposition = {"outil": "enregistrer_tarif", "arguments": {"nom": "P", "appliquer": 0}}
        with patch.object(mcp.T, "enabled", return_value=True), patch.object(mcp.mcp_dev, "actif", return_value=True), \
                patch.object(frappe, "session", frappe._dict(user="lecteur")), patch.object(mcp.T, "access") as acces, \
                patch.object(mcp.T, "load", return_value=doc) as load, patch.object(worker, "source_rpc", return_value={}) as source, \
                patch.object(mcp.T, "call_worker", return_value={"anomalies": [
                    {"proposition": proposition}, {"proposition": "décision humaine"}]}) as copie:
            for appeler in (mcp._appeler, mcp.mcp_dev.appeler):
                self.assertEqual(appeler(self.nom, args)["environnement"], "Source publiée")
                source.assert_called_with("read_tool", tool=self.nom, user="lecteur", arguments=args)
                self.assertEqual(appeler(self.nom, dict(session="S", **args))["session"], "S")
                self.assertEqual(proposition["arguments"]["session"], "S")
                copie.assert_called_with(doc, "tool", tool=self.nom, arguments=args, user="lecteur", writing=False)
            self.assertEqual((acces.call_count, load.call_count, source.call_count, copie.call_count), (2, 2, 2, 2))

    def test_lecture_source_refuse_compte_desactive_copie_et_absence_de_role(self):
        from customization_app.sessions_articles import runner, sandbox
        from customization_app import lecture_detecteur_catalogue as lecture
        args = dict(operation="read_tool", tool=self.nom, user="lecteur", arguments={})
        for est_copie, actif, role in ((True, True, True), (False, False, True), (False, True, False)):
            db = Mock()
            db.get_value.return_value = actif
            with self.subTest(copie=est_copie, actif=actif, role=role), patch.object(frappe, "db", db), \
                    patch.object(sandbox, "active", return_value=est_copie), patch.object(frappe, "set_user") as ident, \
                    patch.object(frappe, "only_for", side_effect=None if role else frappe.PermissionError), \
                    patch.object(lecture, "charger") as lecture_tables:
                with self.assertRaises(frappe.PermissionError):
                    runner.execute(args)
                self.assertEqual(ident.call_count, int(not est_copie and actif))
                lecture_tables.assert_not_called()

    def test_lectures_source_et_audit_copie_en_transaction_lecture_seule(self):
        import io
        import json
        from customization_app.sessions_articles import runner
        for operation, tool in (("read_tool", self.nom), ("read_tool", "chercher_article"),
                                ("read_tool", "voir_garantie"), ("tool", self.nom)):
            for erreur in (False, True):
                db = Mock()
                args = dict(site="dev", operation=operation, tool=tool)
                with self.subTest(operation=operation, erreur=erreur), patch.object(frappe, "init"), patch.object(frappe, "connect"), \
                        patch.object(frappe, "destroy"), patch.object(frappe, "flags", frappe._dict()), patch.object(frappe, "db", db), \
                        patch.object(frappe.local, "db", db, create=True), patch.object(frappe, "log_error") as journal, \
                        patch.object(runner.sys, "stdin", io.StringIO(json.dumps(args))), \
                        patch.object(runner, "execute", return_value={}, side_effect=RuntimeError if erreur else None), \
                        patch("builtins.print"):
                    runner.main()
                    db.begin.assert_called_once_with(read_only=True)
                    self.assertTrue(frappe.flags.read_only)
                    self.assertEqual(frappe.flags.articles_source_read, operation == "read_tool")
                    db.commit.assert_not_called()
                    journal.assert_not_called()
