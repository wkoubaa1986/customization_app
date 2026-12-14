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
                for nom in (*self.nouveaux, *mcp.T.OUTILS):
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
