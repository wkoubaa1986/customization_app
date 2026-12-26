"""Parcours MCP complet hors base. Les appels payants sont des sentinelles, même dans les modules importateurs."""
import json
import unittest
from unittest.mock import Mock, patch

import frappe
from aquaworld_ia.ia import chat, journal
from aquaworld_ia.documents_produit import contexte as C, illustrations, latex, redaction, service, traitement, variantes as V
from customization_app import mcp_articles as M
from customization_app.sessions_articles import fiches, runner, sandbox, worker


class TestValidationMCP(unittest.TestCase):
    def setUp(self):
        self.interdits = []
        for module, noms in (
            (chat, ("chat_json", "chat_json_image", "chat_json_differe", "chat_json_image_differe")),
            (C, ("chat_json_image", "lire_sources")), (illustrations, ("chat_json",)),
            (traitement, ("chat_json", "generer")), (V.O, ("lire_manquantes",)),
            (journal, ("verifier_plafond",)),
        ):
            for nom in noms:
                interdit = Mock(side_effect=AssertionError(nom))
                self.interdits.append(interdit)
                self.enterContext(patch.object(module, nom, interdit))
        self.docs = {}
        self.d = frappe._dict(article="M", name="D", images=[], sources=[], variantes=[frappe._dict(article="V", name="ligne")])
        self.articles = {a: frappe._dict(name=a, item_name="Filtre", variant_of="M" if a == "V" else "",
            attributes=[], check_permission=Mock()) for a in ("M", "V")}
        for module, nom, valeur in (
            (frappe, "conf", frappe._dict(articles_fiches_directes=1)), (frappe, "session", frappe._dict(user="agent")),
            (frappe, "db", Mock()), (frappe, "set_user", Mock()), (frappe, "only_for", Mock()),
            (frappe, "has_permission", Mock()), (frappe, "get_doc", self.creer), (frappe, "enqueue", Mock()),
            (frappe, "get_all", lambda dt, **kw: ["D"] if dt == C.DOSSIER else ["V"]),
            (frappe, "get_system_settings", lambda *a: "UTC"), (M.T, "enabled", lambda: True), (M.T, "access", Mock()),
            (sandbox, "active", lambda: False), (fiches, "sessions_actives", Mock(return_value={})),
            (worker, "source_rpc", self.source), (C, "article_lisible", self.articles.__getitem__),
            (redaction, "ouvrir", lambda a: (self.d, self.articles[a])),
            (service, "dossier", lambda *a, **k: self.d), (service, "document", lambda nom, *a: self.docs[nom]),
            (service, "categories_caracteristiques", lambda d: []),
            (V, "mere_courante", lambda d: self.docs.get("F1")), (V, "dernieres_fiches", self.dernieres),
            (V, "logo_du_dossier", lambda d: None), (V.O, "photos_articles", lambda codes: {a: [] for a in codes}),
            (V.O, "charger", lambda photos: {}), (V, "joindre_pdf_article", Mock(return_value="pdf")),
            (latex, "save_file", Mock(return_value=frappe._dict(file_url="/private/files/test.pdf"))),
        ):
            self.enterContext(patch.object(module, nom, valeur))
        frappe.db.sql.side_effect = lambda q, *a, **k: [self.d] if "lock in share mode" in q else [(len(self.docs),)]
        frappe.db.get_value.side_effect = self.valeur

    def tearDown(self):
        for interdit in self.interdits:
            interdit.assert_not_called()
        for appel in frappe.enqueue.call_args_list:
            self.assertEqual(appel.args[0], "aquaworld_ia.documents_produit.pdf_agent.traiter")

    def valeur(self, dt, nom, champ, **options):
        if dt == "User":
            return 1
        if dt == "Dossier Produit Variante":
            return "V"
        return self.docs[nom][champ]

    def creer(self, obj):
        v = frappe._dict(obj, flags=frappe._dict(), name="F" + str(len(self.docs) + 1), check_permission=Mock(),
                         save=Mock(), add_comment=Mock())
        v.insert = lambda: self.docs.update({v.name: v})
        return v

    def dernieres(self, dossier):
        return {v.variante: v for v in self.docs.values() if v.variante}

    @staticmethod
    def source(operation, **args):
        return json.loads(json.dumps(runner.execute(dict(operation=operation, **args))))

    def outil(self, nom, **args):
        r = M.M.traiter(dict(id=1, method="tools/call", params=dict(name=nom, arguments=args)),
                        M._appeler, M.CATALOGUE)["result"]
        self.assertFalse(r["isError"], r["structuredContent"])
        info = r["structuredContent"]
        self.assertEqual(info["environnement"], "Source publiée")
        if nom == "apercu_fiche":
            self.assertEqual(r["content"][1]["type"], "image")
            self.assertFalse(info["compositions"][0]["constats"])
            return info["empreinte"]
        return info["resultat"]

    def test_produit_et_variante_avec_reprise_sans_ia(self):
        contenu = dict(titre="Filtre", sections=[dict(titre="Usage", texte="Eau", source="Article M")])
        r = self.outil("enregistrer_fiches", code="M", contenu=contenu, appliquer=1)
        self.assertEqual(r["document"], "F1")
        def lot(**demande):
            return self.outil("enregistrer_fiches", code="M", variantes=[dict(code="V", **demande)], appliquer=1)["variantes"][0]
        self.assertEqual(lot(specificites=dict(resume="Bleu"))["document"], "F2")
        with self.assertRaisesRegex(ValueError, "d’abord"):
            M._appeler("valider_fiches", dict(document="F2", empreinte="a"*64))
        def valider(n):
            e = self.outil("apercu_fiche", document=n, modele="actuel")
            return self.outil("valider_fiches", document=n, empreinte=e)
        self.assertEqual(valider("F1")["statut"], "Validé")
        self.assertEqual(lot(reprendre=1)["document"], "F3")
        self.assertTrue(valider("F3")["joint"])
        self.assertEqual(json.loads(self.docs["F3"].contenu_json)["resume"], "Bleu")
        self.assertEqual(self.docs["F2"].statut, "Brouillon")
        V.joindre_pdf_article.assert_called_once_with(self.docs["F3"])
