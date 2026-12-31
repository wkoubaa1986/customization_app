"""Recette des listes multi-articles, de leurs devis et des droits de la caisse."""
import io
import os
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import frappe
from PIL import Image
from pypdf import PdfWriter

from customization_app import demandes_sourcing as S

HEDI = "hedi.ibidhi@gmail.com"          # magasinier en titre (Config Stock Entrepot) : c'est le poste qui ouvre le droit


class TestDemandesSourcing(unittest.TestCase):
    def setUp(self):
        self.utilisateur = frappe.session.user
        self.jamel = "jimmyks007@gmail.com"
        self.autre = "badissenasri123@gmail.com"
        if not all(frappe.db.exists("Employee", {"user_id": u, "status": "Active"})
                   for u in (self.jamel, self.autre, HEDI)):
            self.skipTest("Recette des profils de caisse AquaWorld.")
        frappe.db.savepoint("demande_sourcing")

    def tearDown(self):
        frappe.set_user(self.utilisateur)
        frappe.db.rollback(save_point="demande_sourcing")

    def fichier(self, extension):
        nom = frappe.generate_hash(length=16) + extension
        tampon = io.BytesIO()
        if extension in (".jpg", ".png"):
            image = Image.frombytes("RGB", (4, 4), os.urandom(48))
            image.save(tampon, "JPEG" if extension == ".jpg" else "PNG")
        else:
            pdf = PdfWriter()
            pdf.add_blank_page(width=100, height=100)
            pdf.add_metadata({"/Title": nom})
            pdf.write(tampon)
        doc = frappe.get_doc(dict(doctype="File", file_name=nom, content=tampon.getvalue(), is_private=1)).insert()
        self.addCleanup(Path(doc.get_full_path()).unlink, missing_ok=True)
        return doc.file_url

    def test_flux_caisse_et_devis(self):
        frappe.set_user(self.jamel)
        article = frappe.get_list("Item", filters={"disabled": 0}, pluck="name", limit=1)[0]
        existant = dict(article=article, quantite=3)
        designation = "Vanne inox " + frappe.generate_hash(length=16)
        self.assertIn(article, [a.name for a in S.rechercher_catalogue(article)])
        self.assertEqual(S.rechercher_catalogue(designation), [])
        nombre_articles = frappe.db.count("Item")
        nouveau = dict(designation=designation, quantite=2, unite="Pièce", description_technique="Filetage 1/2 pouce")
        cle = frappe.generate_hash(length=16)
        with self.assertRaises(frappe.ValidationError):
            S.envoyer([existant, nouveau], cle)
        nouveau["photo"] = self.fichier(".jpg")
        for champ, vide in (("description_technique", "  "), ("unite", ""), ("quantite", 0)):
            with self.subTest(champ=champ), self.assertRaises(frappe.ValidationError):
                S.envoyer([existant, {**nouveau, champ: vide}], cle)
        nouveau["marque"] = " Atelier Inox "
        demande = S.envoyer(frappe.as_json([existant, nouveau]), cle)
        self.assertEqual(demande, S.envoyer([existant, nouveau], cle))
        self.assertEqual(frappe.db.count("Item"), nombre_articles)
        self.assertFalse(frappe.db.exists("Item", {"item_name": designation}))
        debut = S.detail(demande)
        self.assertFalse(debut["articles"][1]["article"])
        self.assertEqual(debut["articles"][1]["marque"], "Atelier Inox")
        self.assertFalse(debut["articles"][0]["marque"])
        lignes = [a["id"] for a in debut["articles"]]
        self.assertEqual(debut["statut"], "À sourcer")
        self.assertIn(demande, [d.name for d in S.lister()])
        with self.assertRaises(frappe.PermissionError):
            S.deposer_devis(demande, lignes, nouveau["photo"], autre_fournisseur="Test")
        with self.assertRaises(frappe.PermissionError):
            S.noter_retour(demande, lignes[0], "Indisponible", cle, autre_fournisseur="Test")
        frappe.set_user(self.autre)
        self.assertNotIn(demande, [d.name for d in S.lister()])
        with self.assertRaises(frappe.PermissionError):
            S.detail(demande)
        with self.assertRaises(frappe.PermissionError):
            S.envoyer([nouveau], cle)
        frappe.set_user(HEDI)
        self.assertIn(demande, [d.name for d in S.lister(1)])
        self.assertIn("suggestions", S.detail(demande, 1)["articles"][0])
        self.assertNotIn("suggestions", S.detail(demande)["articles"][0])
        with self.assertRaises(frappe.ValidationError):
            S.noter_retour(demande, "autre ligne", "Indisponible", cle, autre_fournisseur="Test")
        for _ in range(2):
            S.noter_retour(demande, lignes[1], "Disponible en mars", cle, autre_fournisseur="Atelier externe")
        apres_retour = S.detail(demande)
        self.assertEqual(apres_retour["statut"], "À sourcer")
        self.assertEqual(apres_retour["devis"], [])
        self.assertEqual([(r["ligne"], r["texte"]) for r in apres_retour["retours"]],
                         [(lignes[1], "Disponible en mars")])
        offre = self.fichier(".pdf")
        fournisseur = frappe.get_list("Supplier", filters={"disabled": 0}, pluck="name", limit=1)[0]
        with self.assertRaises(frappe.ValidationError):
            S.deposer_devis(demande, ["autre ligne"], offre, fournisseur=fournisseur)
        S.deposer_devis(demande, lignes[:1], offre, fournisseur=fournisseur)
        S.deposer_devis(demande, lignes[:1], offre, fournisseur=fournisseur)
        self.assertEqual(S.detail(demande)["statut"], "Devis partiels")
        offre2 = self.fichier(".png")
        S.deposer_devis(demande, frappe.as_json(lignes), offre2, autre_fournisseur="Atelier externe")
        frappe.set_user(self.jamel)
        detail = S.detail(demande)
        self.assertEqual((detail["statut"], len(detail["devis"])), ("Devis reçus", 2))
        self.assertEqual(detail["devis"][1]["fournisseur"], "Atelier externe")
        self.assertTrue(frappe.get_doc("File", {"file_url": offre2}).is_downloadable())
        frappe.set_user(self.autre)
        self.assertFalse(frappe.get_doc("File", {"file_url": offre2}).is_downloadable())

    def test_suggestions_par_ligne(self):
        frappe.set_user(HEDI)
        fiches = [frappe._dict(name=code, item_name=code, item_group="Filtres", variant_of=None, brand="Acme")
                  for code in ("Filtre A", "Filtre B")]
        articles = [frappe._dict(name="ligne1", article="Filtre A"),
                    frappe._dict(name="ligne2", designation="Nouveau modèle", marque="Acme"),
                    frappe._dict(name="ligne3", designation="Inconnu")]
        fournisseurs = [frappe._dict(name=nom, supplier_name=nom, disabled=0) for nom in ("Exact", "Famille", "Fiche", "Avoir")]
        def achat(supplier, code, jour, quantite=1):
            return frappe._dict(supplier=supplier, code=code, jour=date(2026, 1, jour), quantite_achetee=quantite)
        achats = [achat("Exact", "Filtre B", 10), achat("Exact", "Filtre A", 5),
                  achat("Famille", "Filtre B", 11), achat("Fiche", "Filtre A", 2), achat("Avoir", "Filtre A", 12, 0)]
        with patch.object(S, "_fournisseurs", return_value=fournisseurs), patch.object(S, "_achats", return_value=achats), \
                patch.object(frappe, "get_list", side_effect=[fiches[:1], fiches]), \
                patch.object(frappe, "get_all", side_effect=[[frappe._dict(parent="Filtre A", supplier="Fiche")], ["Filtres"]]), \
                patch.object(frappe, "has_permission", return_value=True), patch.object(S, "_societe", return_value="Société"):
            par_ligne = S._suggestions(articles)
        self.assertEqual([s["id"] for s in par_ligne["ligne1"]], ["Fiche", "Exact", "Famille"])
        self.assertEqual(par_ligne["ligne1"][1]["date"], date(2026, 1, 5))
        self.assertEqual({s["motif"] for s in par_ligne["ligne2"]}, {"A fourni la marque Acme"})
        self.assertEqual(par_ligne["ligne3"], [])
