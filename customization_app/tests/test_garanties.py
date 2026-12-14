"""Priorité, publication, inverse et contrôles natifs des garanties sans base."""
import copy
from pathlib import Path
import json
import unittest
from unittest.mock import Mock, patch

import frappe
from frappe import _dict

from customization_app import garanties as g
from customization_app.customize_erpnext.doctype.garantie_produit.garantie_produit import GarantieProduit
from customization_app.sessions_articles import annulation, plan, sandbox, selection


class TestGaranties(unittest.TestCase):
    def test_resolution_article_puis_groupe_puis_ancetres(self):
        groupes = ["Feuille", "Parent", "Racine"]
        regles = [g.fiche({"article": "A", "duree_mois": 0, "conditions": "Test"}),
                  *[g.fiche({"groupe": nom, "duree_mois": i}) for i, nom in enumerate(groupes, 1)]]
        for i in range(len(regles)):
            with self.subTest(i=i):
                resultat = g.resoudre("A", groupes, list(reversed(regles[i:])))
                self.assertEqual(resultat, dict(article="A", statut="renseigné", garantie=regles[i]))
        self.assertEqual(g.resoudre("B", ["Autre"], regles), dict(article="B", statut="non renseigné", garantie=None))

    def test_recherche_limitee_aux_cibles_actives_et_ordre_de_l_arbre(self):
        db = Mock()
        db.get_value.return_value = _dict(name="A", item_group="Feuille")
        with patch.object(frappe, "db", db), patch.object(g, "get_ancestors_of", return_value=["Parent", "Racine"]), \
                patch.object(frappe, "get_all", return_value=[dict(groupe="Racine", duree_mois=6),
                                                              dict(groupe="Parent", duree_mois=3)]) as lecture:
            self.assertEqual(g.pour_article("a")["garantie"]["cible"], "Parent")
            params = lecture.call_args.kwargs
            self.assertEqual(params["filters"], {"actif": 1})
            self.assertEqual(params["or_filters"], {"article": "A", "groupe": ["in", ["Feuille", "Parent", "Racine"]]})
            self.assertEqual(g.pour_article("A", [])["statut"], "non renseigné")
            lecture.assert_called_once()

    def test_code_invalide_ou_inconnu(self):
        db = Mock()
        db.get_value.return_value = None
        with patch.object(frappe, "db", db), patch.object(frappe, "throw", side_effect=ValueError):
            for valeur in ("", None, ["in", ["a"]], "inconnu"):
                with self.subTest(valeur=valeur), self.assertRaises(ValueError):
                    g.pour_article(valeur)
            db.get_value.assert_called_once()

    def test_cible_exclusive_et_unique_en_base(self):
        schema = json.loads((Path(__file__).resolve().parents[1] /
                             "customize_erpnext/doctype/garantie_produit/garantie_produit.json").read_text())
        self.assertEqual({(f["fieldname"], f["options"]) for f in schema["fields"] if f.get("unique")},
                         {("article", "Item"), ("groupe", "Item Group")})
        with patch.object(frappe, "throw", side_effect=ValueError):
            for doc in (_dict(article="A", groupe="G"), _dict()):
                with self.assertRaises(ValueError):
                    GarantieProduit.validate(doc)
            for doc in (_dict(article="A"), _dict(groupe="G")):
                GarantieProduit.validate(doc)

    def test_definition_dans_la_copie_et_reprise_sans_doublon(self):
        doc = _dict()
        doc.set, doc.save = doc.__setitem__, Mock()
        db = Mock()
        db.get_value.side_effect = (None, "cle")
        with patch.object(sandbox, "active", return_value=True), patch.object(sandbox, "ensure_catalogue_open") as ouvert, \
                patch.object(frappe, "db", db), patch.object(frappe, "get_doc", return_value=doc) as ancien, \
                patch.object(frappe, "new_doc", return_value=doc) as nouveau:
            g.definir_garantie("Item Group", "G", 3, True, couverture="Corps", exclusions="Texte")
            resultat = g.definir_garantie("Item Group", "G", 4, False, exclusions="")
        self.assertEqual(resultat, dict(cible_type="Item Group", cible="G", duree_mois=4, actif=False, couverture="Corps"))
        nouveau.assert_called_once_with(g.DOCTYPE)
        ancien.assert_called_once_with(g.DOCTYPE, "cle", for_update=True)
        self.assertEqual(ouvert.call_count, 2)
        self.assertEqual(doc.save.call_count, 2)

    def test_hors_copie_et_arguments_invalides(self):
        with patch.object(frappe, "throw", side_effect=ValueError), patch.object(frappe, "db", Mock()) as db:
            with patch.object(sandbox, "active", return_value=False), self.assertRaises(ValueError):
                g.definir_garantie("Item", "A", 4, True)
            with patch.object(sandbox, "active", return_value=True), patch.object(sandbox, "ensure_catalogue_open"):
                for args in (("Employee", "x", 4, True), ("Item", {}, 4, True), ("Item", "", 4, True),
                             ("Item", "A", -1, True), ("Item", "A", True, True), ("Item", "A", 4, "0")):
                    with self.subTest(args=args), self.assertRaises(ValueError):
                        g.definir_garantie(*args)
            db.get_value.assert_not_called()

    def test_source_et_copie_droits_d_ecriture(self):
        for copie, roles, attendu in ((False, ["Assistant Articles"], False), (False, ["System Manager"], None),
                                     (True, ["Assistant Articles"], None)):
            with self.subTest(copie=copie, roles=roles), patch.object(sandbox, "active", return_value=copie), \
                    patch.object(frappe, "get_roles", return_value=roles):
                for droit in ("create", "write", "delete"):
                    self.assertIs(g.permission_document(None, droit, "utilisateur"), attendu)

    def test_lot_revue_conflit_et_annulation(self):
        base = {"schema": "s", "documents": {g.DOCTYPE: {"G": {"name": "G", "groupe": "Parent",
                "duree_mois": 6, "actif": 1}}}, "identities": {g.DOCTYPE: {"G": "id"}}, "links": {}}
        copie = copy.deepcopy(base)
        docs = copie["documents"][g.DOCTYPE]
        docs["G"]["duree_mois"] = 10
        docs["A"] = dict(name="A", article="Article", duree_mois=3, actif=1)
        lot = plan.build(base, copie)
        lignes = selection.lines(lot)
        self.assertEqual([(l["kind"], l["name"]) for l in lignes], [("create", "A"), ("field", "G")])
        self.assertEqual(plan.conflicts(lot, base), [])
        self.assertEqual({c["reason"] for c in plan.conflicts(lot, copie)}, {"exists", "modified"})
        inverse, ignores = annulation.build(dict(before=base, after=copie, renames=[]), Mock())
        self.assertEqual(ignores, [])
        self.assertEqual(inverse["operations"][0]["changes"], {"actif": {"before": 1, "after": 0}})
        self.assertEqual(inverse["operations"][1]["changes"], {"duree_mois": {"before": 10, "after": 6}})

    def test_schema_et_photographie_des_copies_anterieures(self):
        from customization_app.sessions_articles import catalogue
        db = Mock()
        db.exists.return_value = False
        with patch.object(frappe, "db", db), patch.object(plan, "DOCTYPES", ("Item", g.DOCTYPE)), \
                patch.object(frappe, "get_meta", return_value=_dict(fields=[])), patch.object(frappe, "get_all", return_value=[]):
            ancien = catalogue.snapshot()
            self.assertEqual(ancien["documents"], {"Item": {}})
            self.assertEqual(ancien["schema"], plan.digest({"Item": []}))
            db.exists.return_value = True
            actuel = catalogue.snapshot()
            self.assertIn(g.DOCTYPE, actuel["documents"])
            self.assertNotEqual(actuel["schema"], ancien["schema"])
