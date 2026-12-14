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
            source.assert_called_once_with("published_warranty", user="lecteur", arguments={"article": "A"})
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
        args = dict(operation="published_warranty", user="lecteur", arguments={"article": "A"})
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
                source.assert_called_with("catalogue_audit", user="lecteur", arguments=args)
                self.assertEqual(appeler(self.nom, dict(session="S", **args))["session"], "S")
                self.assertEqual(proposition["arguments"]["session"], "S")
                copie.assert_called_with(doc, "tool", tool=self.nom, arguments=args, user="lecteur", writing=False)
            self.assertEqual((acces.call_count, load.call_count, source.call_count, copie.call_count), (2, 2, 2, 2))

    def test_lecture_source_refuse_compte_desactive_copie_et_absence_de_role(self):
        from customization_app.sessions_articles import runner, sandbox
        from customization_app import lecture_detecteur_catalogue as lecture
        args = dict(operation="catalogue_audit", user="lecteur", arguments={})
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

    def test_worker_audit_source_et_copie_en_transaction_lecture_seule(self):
        import io
        import json
        from customization_app.sessions_articles import runner
        for operation, tool in (("catalogue_audit", None), ("tool", self.nom)):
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
                    db.commit.assert_not_called()
                    journal.assert_not_called()
