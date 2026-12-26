import json
import unittest
from unittest.mock import Mock, patch

import frappe

from aquaworld_ia.documents_produit import redaction, service, structure as S, variantes as V
from customization_app import assistant_documents_produit as outils
from customization_app.sessions_articles import catalogue


class TestDomainesMCP(unittest.TestCase):
    def test_signature_des_copies_et_lignes_de_version(self):
        meta = frappe._dict(fields=[frappe._dict(fieldname="contenu_json", fieldtype="Long Text")])
        doc = frappe._dict(doctype="Document Produit", name="F", meta=meta, contenu_json="{}")
        with patch.object(frappe, "get_meta", return_value=meta), patch.object(frappe, "db", Mock()), \
                patch.object(frappe, "as_json", json.dumps), patch.object(catalogue.plan, "DOCTYPES", (doc.doctype,)):
            signature, avant = catalogue.schema(), catalogue.document(doc)
            meta.fields.append(frappe._dict(fieldname="empreintes_domaines", fieldtype="Long Text"))
            doc.empreintes_domaines = "cache"
            self.assertEqual((catalogue.schema(), catalogue.document(doc)), (signature, avant))
            doc.contenu_json = "modification"
            self.assertNotEqual(catalogue.document(doc), avant)

    def test_suivi_et_lot_sans_reecriture_de_la_mere_corrigee(self):
        ctx = dict(article={"name": "M"}, variantes=[], images=[], sources=[])
        actuel = dict(ctx, images=[dict(image="/files/vue.png", hash="a")])
        v = frappe._dict(name="F", dossier="D", type_document=V.GENRE, langue="fr", numero=2,
                         empreinte_context=S.empreinte(ctx), contexte_json=json.dumps(ctx), contenu_json="{}")
        d = frappe._dict(name="D", article="M")
        with patch.object(outils, "_api", return_value=service), patch.object(service, "etat", return_value={}), \
                patch.object(service, "dossier", return_value=d), \
                patch.object(service, "document", return_value=v), patch.object(redaction, "contexte_fiche", return_value=actuel), \
                patch.object(V, "mere_courante", return_value=v), patch.object(outils, "get_url", return_value="url"), \
                patch.object(outils, "_versions", return_value=[frappe._dict(v)]), patch.object(frappe, "get_list", return_value=[v]):
            _, decision = outils._decision_mere(d, ["M"], 0, actuel)
            self.assertFalse(decision["reecriture"] or decision["forcer_requis"])
            self.assertEqual(decision["domaines_modifies"], ["photos"])
            suivi = outils.suivre_documents_produit(["D"])["dossiers"][0]["documents"][0]
            self.assertEqual(suivi["domaines_modifies"], ["photos"])
            self.assertFalse(suivi["appel_ia"])
            self.assertNotIn("empreinte_context", suivi)
