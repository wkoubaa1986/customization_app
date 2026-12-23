"""Fiche 1 page via le MCP, sans site, sans envoi et sans création de version."""
import base64
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import frappe
import pymupdf
from aquaworld_ia.documents_produit import latex, mise_en_page as M, service as api, structure as S, une_page as UP
from customization_app import assistant_documents_produit as F


class FicheMCP(unittest.TestCase):
    def setUp(self):
        self.d = frappe._dict(name="D", article="A", images=[], variantes=[], modified="2026-12-01 10:00:00",
                              mises_en_page=json.dumps({"fiche": {"qr_url": "https://exemple.invalid/a", "couleur": "#008822"},
                                                        "manuel": {"largeur_photo": 44}}))
        self.ctx = {"article": {"name": "A", "item_name": "Filtre"}, "variantes": [], "images": [], "sources": []}
        self.contenu = S.normaliser({"titre": "A — Filtre", "sous_titre": "Eau de boisson", "points_cles": ["Compact"]}, self.ctx)
        self.v = frappe._dict(name="V", dossier="D", type_document=F.GENRE, langue="fr", rtl=0, numero=3, statut="Brouillon",
                              contexte_json=json.dumps(self.ctx), contenu_json=json.dumps(self.contenu))
        self.enterContext(patch.object(frappe, "session", frappe._dict(user="lecteur")))
        self.enterContext(patch.object(frappe.local, "flags", frappe._dict(), create=True))
        self.enterContext(patch.object(frappe, "throw", side_effect=refuser))
        self.enterContext(patch.object(api.C, "article_lisible", return_value=frappe._dict(name="A")))
        self.document = self.enterContext(patch.object(api, "document", return_value=self.v))
        self.dossier = self.enterContext(patch.object(api, "dossier", return_value=self.d))
        self.creer = self.enterContext(patch.object(api, "creer", return_value={"name": "D"}))
        self.enregistrer = self.enterContext(patch.object(api, "enregistrer"))
        self.version = self.enterContext(patch.object(api, "nouvelle_version"))

    def test_modele_seul_apres_creation_et_retour_au_detail_sans_perte(self):
        avant = M.configuration(self.d.mises_en_page)
        with patch.object(frappe, "db", MagicMock()) as db, patch.object(frappe, "has_permission"), patch.object(F, "get_url"):
            for existant, modele in ((None, UP.CLE), ("D", "")):
                db.get_value.return_value = existant
                valeurs = {"modele_fiche": modele, "consignes": "Essai"}
                apercu = F.preparer_dossier_produit("A", valeurs)
                self.assertFalse(apercu["applique"])
                self.creer.assert_not_called()
                self.enregistrer.assert_not_called()
                if existant:
                    with self.assertRaisesRegex(ValueError, "modifie_le"):
                        F.preparer_dossier_produit("A", valeurs, appliquer=1)
                    with self.assertRaises(frappe.TimestampMismatchError):
                        F.preparer_dossier_produit("A", valeurs, appliquer=1, modifie_le="2026-12-01 09:00:00")
                F.preparer_dossier_produit("A", valeurs, appliquer=1, modifie_le=apercu["modifie_le"])
                self.assertEqual(self.enregistrer.call_args.kwargs["modified"], self.d.modified)
                data = self.enregistrer.call_args.args[1]
                self.assertEqual(set(data), {"mises_en_page", "consignes"})
                pages = M.configuration(data["mises_en_page"])
                self.d.mises_en_page = json.dumps(pages)
                self.assertEqual(pages["fiche"].pop("modele", ""), modele)
                self.assertEqual(pages, avant)
                self.assertEqual(valeurs["modele_fiche"], modele)
                self.creer.reset_mock()
                self.enregistrer.reset_mock()

    def test_reglages_refuses_des_l_apercu(self):
        for valeurs in ({"modele_fiche": "inconnu"}, {"modele_fiche": False}, {"modele_fiche": None},
                        {"modele_fiche": "", "mises_en_page": {}}, {"mises_en_page": {"manuel": {"modele": UP.CLE}}}):
            with self.subTest(valeurs=valeurs), self.assertRaises(ValueError):
                F.preparer_dossier_produit("A", valeurs)
        self.creer.assert_not_called()

    def test_gabarit_lit_les_cotes_la_consigne_et_les_limites_natives(self):
        with patch.object(UP, "TEXTE_TETE", 305), patch.object(UP, "CONSIGNE", "Consigne adaptée"):
            g = F.gabarit_fiche_une_page()
        self.assertEqual(g["consigne_redaction"], "Consigne adaptée")
        self.assertEqual(g["zones"]["titre"]["largeur_avec_photo"], 305)
        self.assertEqual(g["zones"]["titre"]["tailles"], list(UP.TAILLES_TITRE))
        self.assertEqual(g["zones"]["points_cles"]["nombre_max"], S.POINTS_CLES_MAX)
        self.assertEqual(g["zones"]["sous_titre"]["caracteres_max"], S.LIMITE_SOUS_TITRE)
        self.assertIn("points_a_verifier", g["non_imprime"])
        self.assertIn("zh", g["langues"]["codes_fiche_detaillee"])
        self.assertEqual(F.gabarit_fiche_une_page()["consigne_redaction"], UP.CONSIGNE.strip())

    def test_essai_normalise_comme_la_correction_et_renvoie_le_total_sans_images(self):
        contenu = dict(self.contenu, sous_titre="  Nature   du filtre ", points_cles=["  Très   court ", ""])
        attendu = F.corriger_document_produit("V", contenu)["contenu"]
        avant = self.d.mises_en_page
        with patch.object(api, "apercu_document", return_value={"total": 22, "pages": ["png"] * 20,
                                                               "alerte": "Débordement"}) as apercu:
            r = F.essayer_fiche_une_page("V", contenu)
            self.document.assert_called_with("V")
            self.assertEqual(r, {"pages": 22, "alerte": "Débordement", "modele": UP.CLE})
            self.assertEqual(apercu.call_args.kwargs["contenu"], attendu)
            self.assertEqual(apercu.call_args.kwargs["mise_en_page"], dict(M.pour_document(self.d, F.GENRE), modele=UP.CLE))
            self.assertEqual(self.d.mises_en_page, avant)
            with self.assertRaises(ValueError):
                F.essayer_fiche_une_page("V", dict(contenu, points_cles=["x"] * (S.POINTS_CLES_MAX + 1)))
            apercu.assert_called_once()
        self.enregistrer.assert_not_called()
        self.version.assert_not_called()

    def test_essai_refuse_manuel_document_interdit_et_image_non_lisible(self):
        with patch.object(latex, "composer") as composer:
            with self.assertRaisesRegex(ValueError, "identifiant"):
                F.essayer_fiche_une_page({})
            self.document.assert_not_called()
            self.v.type_document = S.TYPES[1]
            with self.assertRaisesRegex(ValueError, "fiches techniques"):
                F.essayer_fiche_une_page("V")
            self.v.type_document = F.GENRE
            contenu = dict(self.contenu, sections=[{"titre": "Vue", "image": "/private/files/vue.png"}])
            with patch.object(api.C, "fichier_lisible", side_effect=frappe.PermissionError):
                with self.assertRaises(frappe.PermissionError):
                    F.essayer_fiche_une_page("V", contenu)
            self.document.side_effect = frappe.PermissionError
            with self.assertRaises(frappe.PermissionError):
                F.essayer_fiche_une_page("V")
            composer.assert_not_called()

    def test_repli_de_langue_avec_alerte_native(self):
        self.v.langue, self.v.rtl = "ar", 1
        with patch.object(latex, "composer", return_value=("", pdf_essai(1), b"")):
            r = F.essayer_fiche_une_page("V")
        self.assertEqual(r, {"pages": 1, "modele": "", "alerte": UP.alerte({"modele": UP.CLE}, "ar", True, 1)})

    @unittest.skipUnless(shutil.which("xelatex"), "XeLaTeX requis")
    def test_composition_reelle_du_contenu_enregistre_puis_du_texte_trop_long(self):
        long = dict(self.contenu, sections=[{"titre": f"Partie {i}", "texte": "Texte de la rubrique. " * 25}
                                           for i in range(10)])
        with patch("aquaworld_ia.ia.client.reglages", return_value={}), patch.object(latex, "save_file") as sauver:
            self.assertEqual(F.essayer_fiche_une_page("V"), {"pages": 1, "alerte": "", "modele": UP.CLE})
            r = F.essayer_fiche_une_page("V", long)
            self.assertGreater(r["pages"], 1)
            self.assertIn(f'{r["pages"]} pages', r["alerte"])
            sauver.assert_not_called()
        self.enregistrer.assert_not_called()
        self.version.assert_not_called()

    def test_pdf_reel_de_la_version_et_droits_communs_avec_le_telechargement(self):
        fichier = MagicMock(file_size=0, is_private=1)
        fichier.has_permission.return_value = False
        self.v.pdf = "/private/files/fiche.pdf"
        resultat = {"doc": self.v, "contexte": {"mise_en_page": {"modele": UP.CLE}}, "contenu": self.contenu}
        with tempfile.TemporaryDirectory() as dossier, patch.object(api, "lire_document", return_value=resultat), \
                patch.object(frappe, "get_all", return_value=["F"]) as recherche, patch.object(frappe, "get_doc", return_value=fichier), \
                patch.object(api.C, "lisible_par_rattachement", return_value=False) as droit, \
                patch.object(frappe.local, "site", "essai", create=True):
            chemin = Path(dossier) / "fiche.pdf"
            fichier.get_full_path.return_value = str(chemin)
            pdf = pdf_essai(2)
            chemin.write_bytes(pdf)
            self.assertIsNone(F.lire_document_produit("V")["pages"])
            self.dossier.assert_not_called()
            with self.assertRaises(frappe.PermissionError):
                F.telecharger_document_produit("V")
            fichier.get_full_path.assert_not_called()
            droit.return_value = True
            r = F.lire_document_produit("V")
            recherche.assert_called_with("File", filters={"file_url": self.v.pdf, "attached_to_doctype": "Document Produit",
                                                        "attached_to_name": "V", "is_folder": 0}, pluck="name")
            fichier.validate_file_path.assert_called_once()
            self.assertEqual(r["pages"], 2)
            self.assertIn("2 pages", r["alerte"])
            transfert = F.telecharger_document_produit("V", mode="base64")
            self.assertEqual(base64.b64decode(transfert["contenu_base64"]), pdf)
            resultat["contexte"] = {}
            self.assertEqual(F.lire_document_produit("V")["alerte"], "")
            chemin.write_bytes(b"illisible")
            invalide = F.lire_document_produit("V")
            self.assertIsNone(invalide["pages"])
            self.assertTrue(invalide["alerte"])
            self.assertEqual(invalide["contenu"], self.contenu)

    def test_sans_pdf_et_url_externe_aucune_ouverture(self):
        with patch.object(api, "lire_document", return_value={"doc": self.v, "contexte": {}}), patch.object(frappe, "get_all") as recherche:
            self.assertIsNone(F.lire_document_produit("V")["pages"])
            self.v.pdf = "https://exemple.invalid/document.pdf"
            self.assertTrue(F.lire_document_produit("V")["alerte"])
            recherche.assert_not_called()


def refuser(message):
    raise ValueError(message)


def pdf_essai(nombre):
    with pymupdf.open() as pdf:
        for _ in range(nombre):
            pdf.new_page()
        return pdf.tobytes()
