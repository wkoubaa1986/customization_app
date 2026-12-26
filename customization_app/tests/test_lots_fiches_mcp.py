import unittest
from unittest.mock import patch

import frappe
from aquaworld_ia.documents_produit import lots_fiches
from customization_app import assistant_documents_produit as F, mcp_articles, mcp_dev
from customization_app.sessions_articles import fiches, worker
from customization_app.tests import test_fiches_directes as direct


class LotsMCP(unittest.TestCase):
    def setUp(self):
        t = direct.TestFichesDirectes()
        t.setUp()
        self.addCleanup(t.doCleanups)

    def verifier(self, nom, args, lecture=False):
        with patch.object(fiches, "verifier_sessions") as controle, patch.object(
                lots_fiches, nom, return_value={"suivant": "test"}) as outil:
            for serveur, appeler in ((mcp_articles, mcp_articles._appeler), (mcp_dev, mcp_dev.appeler)):
                schema = next(o for o in serveur.liste() if o["name"] == nom)
                self.assertEqual(schema["annotations"]["readOnlyHint"], lecture)
                self.assertFalse(schema["inputSchema"]["additionalProperties"])
                self.assertNotIn("session", schema["inputSchema"]["properties"])
                self.assertEqual(appeler(nom, args)["resultat"], {"suivant": "test"})
                self.assertEqual(worker.source_rpc.call_args.args, ("read_tool" if lecture else "write_fiche",))
                if args.get("appliquer"):
                    controle.assert_called_with(nom, args, {})
                else:
                    controle.assert_not_called()
            self.assertEqual(outil.call_count, 2)

    def test_actualiser_fiche(self):
        self.verifier("actualiser_fiche", dict(code="M", domaines=["donnees"]))
        self.verifier("actualiser_fiche", dict(document="D", appliquer=1))
        with patch.object(fiches, "actif", return_value=False), self.assertRaises(frappe.PermissionError):
            F.actualiser_fiche("M")

    def test_synchroniser_variantes(self):
        self.verifier("synchroniser_variantes", dict(code="M", variantes=[], appliquer=1))

    def test_valider_fiches_lot(self):
        self.verifier("valider_fiches_lot", dict(code="M", toutes=1))
        self.verifier("valider_fiches_lot", dict(documents=["V1"], appliquer=1, jeton_lot="a" * 64))

    def test_regenerer_pdf_lot(self):
        self.verifier("regenerer_pdf_lot", dict(documents=["V1"]))
        self.verifier("regenerer_pdf_lot", dict(code="M", toutes=1, appliquer=1))

    def test_suivre_lot_fiches(self):
        self.verifier("suivre_lot_fiches", dict(lot="L"), lecture=True)
        with patch.object(fiches, "actif", return_value=False), self.assertRaises(frappe.PermissionError):
            direct.TestFichesDirectes.source("read_tool", tool="suivre_lot_fiches", arguments={}, user="auteur")

    def test_parcours_direct_et_compatibilite(self):
        for serveur, version in ((mcp_articles, "2.5.0"), (mcp_dev, "1.5.0")):
            self.assertEqual(serveur.CATALOGUE["version"], version)
            directes = serveur.CATALOGUE["instructions"]()
            parcours = directes.split("Pour actualiser une gamme,")[1].split("Détails des autres opérations")[0]
            for nom in ("dossier_redaction", "diagnostiquer_fiche", "actualiser_fiche", "enregistrer_fiches",
                        "confirmer_fiche", "apercu_fiche", "valider_fiches(", "synchroniser_variantes",
                        "enregistrer_fiches", "valider_fiches_lot", "jeton_lot", "regenerer_pdf_lot", "suivre_lot_fiches"):
                self.assertIn(nom, parcours)
                parcours = parcours.split(nom, 1)[1]
            outils = {o["name"]: o["inputSchema"] for o in serveur.liste()}
            for nom in ("dossier_redaction", "apercu_fiche", "enregistrer_fiches", "valider_fiches", "formats_fiche"):
                contrat = F.OUTILS_DIRECTS.get(nom) or F.OUTILS[nom]
                self.assertEqual(set(outils[nom]["properties"]), set(contrat[1]))
                self.assertEqual(set(outils[nom].get("required", [])), set(contrat[3]))
            with patch.dict(frappe.conf, articles_fiches_directes=0):
                self.assertFalse(set(serveur.CATALOGUE["outils"]) & F.OUTILS_LOTS)
                self.assertNotIn("valider_fiches_lot", serveur.CATALOGUE["instructions"]())


class ParcoursLots(unittest.TestCase):
    """JSON-RPC, contrôles de la source, file rejouée localement et compilation XeLaTeX."""

    def setUp(self):
        from unittest.mock import Mock
        from customization_app.tests.test_validation_fiches_mcp import TestValidationMCP

        t = self.t = TestValidationMCP()
        t.setUp()
        self.addCleanup(t.doCleanups)
        self.outil = t.outil
        self.rapports = {}
        self.pdf = {}
        table = lots_fiches.R.TABLE

        def creer(obj):
            if obj["doctype"] != table:
                return t.creer(obj)
            r = frappe._dict(obj, flags=frappe._dict(), name="L" + str(len(self.rapports)), owner="agent")
            r.insert = lambda **kw: self.rapports.update({r.name: r})
            return r

        def lire(dt, nom, champ, **kw):
            if dt == table:
                return next((r for r in reversed(list(self.rapports.values()))
                             if all(r.get(k) == v for k, v in nom.items())), None)
            if dt == "Dossier Produit":
                return t.d[champ]
            return t.valeur(dt, nom, champ, **kw)

        def ecrire(dt, nom, champs, **kw):
            if dt == table:
                self.rapports[nom].update(champs)
            elif dt == "Dossier Produit":
                t.d.update(champs)

        def fichier(nom, octets, *a, **kw):
            self.pdf[nom] = octets
            return frappe._dict(file_url=nom)

        self.enterContext(patch.object(frappe, "get_doc", creer))
        self.enterContext(patch.object(frappe, "generate_hash", side_effect=lambda length: "T" + str(len(self.rapports))))
        self.enterContext(patch.object(lots_fiches.C, "octets", self.pdf.__getitem__))
        self.enterContext(patch.object(lots_fiches.validation_agent.latex, "save_file", fichier))
        self.enterContext(patch.object(frappe, "enqueue", Mock()))
        frappe.db.get_value.side_effect = lire
        frappe.db.set_value.side_effect = ecrire

    def lot(self, outil, **arguments):
        r = self.outil(outil, **arguments)
        self.assertEqual(r["suivant"], "suivre_lot_fiches")
        appel = frappe.enqueue.call_args
        self.assertEqual(appel.args[0], lots_fiches.executer.__module__ + ".executer")
        self.assertEqual(appel.kwargs["queue"], "long")
        self.assertTrue(appel.kwargs["enqueue_after_commit"])
        lots_fiches.executer(**{k: appel.kwargs[k] for k in ("name", "token", "utilisateur", "lot")})
        return self.outil(r["suivant"], **r["suite"]["arguments"])

    def test_parcours_complet(self):
        contenu = dict(titre="Filtre", sections=[dict(titre="Usage", texte="Eau", source="Article M")])
        self.outil("enregistrer_fiches", code="M", contenu=contenu, appliquer=1)
        self.assertTrue(self.outil("diagnostiquer_fiche", code="M")["pret_a_valider"])
        self.assertEqual(self.outil("actualiser_fiche", code="M")["suivant"], "apercu_fiche")
        e = self.outil("apercu_fiche", document="F1", modele="actuel")
        self.outil("valider_fiches", document="F1", empreinte=e)
        self.outil("enregistrer_fiches", code="M", variantes=[dict(code="V", specificites=dict(resume="Bleu"))], appliquer=1)
        sync = self.outil("synchroniser_variantes", code="M", appliquer=1)
        self.assertEqual(sync["classes"], {"a_jour": 1})
        sim = self.lot(sync["suivant"], **sync["suite"]["arguments"])
        self.assertEqual(sim["totaux"], {"admissible": 1})
        self.assertEqual(self.t.docs["F2"].statut, "Brouillon")
        for etat in ("validé", "déjà validé"):
            r = self.lot(sim["suivant"], **sim["suite"]["arguments"])
            self.assertEqual(r["totaux"], {etat: 1})
            self.assertTrue(r["documents"][0]["pdf"])
        self.t.docs["F2"].add_comment.assert_called_once()
        r = self.lot("regenerer_pdf_lot", documents=["F2"], appliquer=1)
        self.assertEqual(r["totaux"], {"inchangé": 1})
        self.assertEqual(self.outil("suivre_lot_fiches", code="M")["lot"], r["lot"])
        self.assertEqual(len(self.t.docs), 2)
        for interdit in self.t.interdits:
            interdit.assert_not_called()

    def test_brouillon_de_presentation_a_valider_avant_la_synchronisation(self):
        t = self.t
        contenu = dict(titre="Filtre", sections=[dict(titre="Usage", texte="Eau", source="Article M")])
        self.outil("enregistrer_fiches", code="M", contenu=contenu, appliquer=1)
        t.docs["F1"].statut = "Validé"
        self.outil("enregistrer_fiches", code="M", variantes=[dict(code="V", specificites=dict(resume="Bleu"))], appliquer=1)
        t.d.mises_en_page = '{"fiche":{"hauteur_photo":40}}'
        self.enterContext(patch.object(lots_fiches.V, "mere_courante", lambda d: t.docs.get("F3", t.docs["F1"])))
        r = self.outil("actualiser_fiche", code="M", appliquer=1)
        self.assertEqual((r["document"], r["statut"]), ("F3", "Brouillon"))
        with patch.object(lots_fiches.V, "derniere_validee", return_value=t.docs["F1"]):
            bilan = self.outil("diagnostiquer_fiche", document="F2")
            self.assertEqual(bilan["resume"], {"mere_non_validee": 1})
            self.assertEqual(bilan["suite"]["arguments"], {"document": "F3"})
            frappe.enqueue.reset_mock()
            for outil, args in (("synchroniser_variantes", {}), ("valider_fiches_lot", dict(toutes=1)),
                                ("suivre_lot_fiches", {})):
                for mode in ([{}] if outil == "suivre_lot_fiches" else [dict(appliquer=0), dict(appliquer=1)]):
                    r = self.outil(outil, code="M", **args, **mode)
                    self.assertEqual(r["mere_en_attente"]["document"], "F3")
                    self.assertEqual(r["suite"], bilan["suite"])
            frappe.enqueue.assert_not_called()
            self.assertFalse(self.rapports)
            self.assertEqual(len(t.docs), 3)
        e = self.outil("apercu_fiche", document="F3", modele="actuel")
        self.outil("valider_fiches", document="F3", empreinte=e)
        r = self.outil("synchroniser_variantes", code="M", appliquer=1)
        self.assertEqual(r["succes"], ["V"])
        self.assertEqual(t.docs["F4"].version_mere, "F3")
