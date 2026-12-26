import unittest
from unittest.mock import patch

import frappe
from aquaworld_ia.documents_produit import agent
from customization_app import assistant_documents_produit as outils


class TestFichesAgentMCP(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="auteur")))
        self.enterContext(patch.object(frappe, "conf", frappe._dict()))

    def test_paquet(self):
        variantes = [{"code": "V", "specificites": {"resume": "Bleu"}}]
        with patch.object(agent, "enregistrer") as sauvegarde:
            outils.enregistrer_fiches("M", variantes=variantes, appliquer=1)
            sauvegarde.assert_called_once_with("M", None, None, 1, variantes, None)

    def test_apercu_et_refus_de_copie(self):
        self.assertTrue(outils.OUTILS["enregistrer_fiches"][2])
        with patch.object(agent, "enregistrer", return_value={"applique": False}) as enregistrer:
            self.assertFalse(outils.enregistrer_fiches("M", {"titre": "Filtre"})["applique"])
            enregistrer.assert_called_once_with("M", {"titre": "Filtre"}, None, 0, None, None)
            frappe.conf.articles_session_id = "copie"
            with self.assertRaisesRegex(ValueError, "hors copie"):
                outils.enregistrer_fiches("M", {}, appliquer=1)
            enregistrer.assert_called_once()

    def test_suivi_et_planche(self):
        from aquaworld_ia.documents_produit import gamme_agent as gamme
        with patch.object(gamme, "suivi", return_value={"reste": {}}) as suivi:
            self.assertEqual(outils.suivre_documents_produit(["D"], gamme=1)["reste"], {})
            suivi.assert_called_once_with("D")
        with patch.object(gamme, "planche", return_value=({"planche": []}, b"\x89PNG\r\n\x1a\n")) as composer:
            image = outils.apercu_fiche(planche=["F1", "F2"])
            self.assertEqual(len(image.images), 1)
            composer.assert_called_once_with(["F1", "F2"], outils._fichier_pdf)
            with self.assertRaises(ValueError):
                outils.apercu_fiche(document="F", planche=["F1"])

    def test_suivi_pdf_local_ne_change_pas_les_copies(self):
        import json
        from unittest.mock import Mock
        from customization_app.sessions_articles import catalogue as C

        dt = "Document Produit"
        meta = frappe._dict(fields=[frappe._dict(fieldname="titre", fieldtype="Data")])
        doc = frappe._dict(doctype=dt, name="D", meta=meta, titre="Filtre")
        db = Mock()
        db.exists.return_value = True
        with patch.object(C.plan, "DOCTYPES", (dt,)), patch.object(frappe, "db", db), \
                patch.object(frappe, "get_meta", return_value=meta), patch.object(frappe, "as_json", json.dumps):
            schema, avant = C.schema(), C.document(doc)
            for k in C.SUIVI_PDF:
                meta.fields.append(frappe._dict(fieldname=k, fieldtype="Data"))
                doc[k] = "local"
            self.assertEqual(C.schema(), schema)
            self.assertEqual(C.document(doc), avant)
            self.assertEqual(avant, {"name": "D", "titre": "Filtre"})
