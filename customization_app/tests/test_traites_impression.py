"""PDF du préimprimé. Aucune pièce réelle, coordonnées bancaires fictives."""
from decimal import Decimal
import unittest
from unicodedata import normalize

import pymupdf

from customization_app import traites_impression as impr


RIB = "99001000000000000165"
CHAMPS = dict(rib=RIB, tire="Tiré fictif", adresse="Rue des essais", lieu="Ville",
              banque="Banque exemple", beneficiaire="Ordre fictif", creation="2026-12-01")
EFFET = dict(montant="3476,772", echeance="2027-01-31")


class TestImpression(unittest.TestCase):
    def test_lettres(self):
        for valeur, attendu in [
            ("0,500", "Cinq cents millimes"),
            (0.001, "Un millime"),
            (1, "Un dinar"),
            (Decimal("1.001"), "Un dinar et un millime"),
            (80, "Quatre-vingts dinars"),
            (3200, "Trois mille deux cents dinars"),
            (3476.772, "Trois mille quatre cent soixante-seize dinars et sept cent soixante-douze millimes"),
            (1000000, "Un million de dinars"),
            (2000001, "Deux millions un dinars"),
        ]:
            with self.subTest(valeur=valeur):
                self.assertEqual(impr.montant_en_lettres(valeur), attendu)

    def test_montant_sans_arrondi_silencieux(self):
        for faux in (0, "0.000", -1, "1e2", "1.2009", None, float("nan"), "Inf", "1 000,4", True):
            with self.subTest(faux=faux), self.assertRaises(ValueError):
                impr.montant_en_lettres(faux)

    def test_decoupage_et_cle(self):
        self.assertEqual(impr.decouper_rib("99 001-0000000000001 65"), ("99", "001", "0000000000001", "65"))
        self.assertEqual("".join(impr.decouper_rib("00000000000000000097")), "0" * 18 + "97")
        for faux in (RIB[:-1], RIB + "0", RIB[:-1] + "4", RIB.replace("1", "I"), "0" * 20,
                     "0" * 18 + "98", None, 123, "٠" * 18 + "97"):
            with self.subTest(faux=faux), self.assertRaises(ValueError):
                impr.decouper_rib(faux)

    def test_serie_paysage_champs_doubles_et_zones_vides(self):
        lignes = [dict(EFFET, montant=m, numero="123456789012") for m in (3200, "0.500", "3476.772")]
        rendu, apercus = impr.generer(CHAMPS, lignes)
        self.assertEqual(len(apercus), 3)
        with pymupdf.open(stream=rendu, filetype="pdf") as doc:
            self.assertEqual(len(doc), 3)
            self.assertEqual(doc.xref_get_key(doc.pdf_catalog(), "ViewerPreferences/PrintScaling"), ("name", "/None"))
            for i, page in enumerate(doc):
                self.assertAlmostEqual(page.mediabox.width * 25.4 / 72, 175, places=3)
                self.assertAlmostEqual(page.mediabox.height * 25.4 / 72, 115, places=3)
                self.assertEqual(page.rect, page.mediabox)
                self.assertEqual(page.rotation, 0)
                self.assertFalse(page.get_images())
                self.assertFalse(page.get_drawings())
                texte = page.get_text()
                self.assertNotIn("123456789012", texte)
                for valeur in ("01/12/2026", "31/01/2027", "Ville", "99", "001", "0000000000001", "65",
                               ["#3200,000#", "#0,500#", "#3476,772#"][i]):
                    self.assertEqual(texte.splitlines().count(valeur), 2)
                self.assertIn(impr.montant_en_lettres(lignes[i]["montant"]), texte)
                def contenu(x, y, droite, bas):
                    rect = pymupdf.Rect(x, y, droite, bas) * impr.MM
                    return page.get_text(clip=rect).strip()

                # Zones physiques du carnet en mm, y compris les quatre cases de chaque RIB.
                self.assertIn("31/01/2027", contenu(49, 14, 81, 23))
                self.assertIn("01/12/2026", contenu(31, 56, 58, 65))
                self.assertIn("Ordre fictif", contenu(46, 44, 129, 49.5))
                self.assertIn("Tiré fictif", contenu(76, 73, 116, 94))
                self.assertIn("Rue des essais", contenu(76, 73, 116, 94))
                self.assertIn("Banque exemple", contenu(117, 68, 172, 80))
                for bornes, y in [((49, 60, 72, 116, 125), 24), ((4, 12, 22, 68, 76), 68)]:
                    for x, fin, partie in zip(bornes, bornes[1:], ("99", "001", "0000000000001", "65")):
                        self.assertEqual(contenu(x, y, fin, y + 8), partie)
                for zone in [(125, 9, 172, 22), (3, 13, 46, 34), (117, 80, 173, 95),
                             (4, 79, 76, 95), (0, 97, 175, 115), (86, 56, 172, 65)]:
                    self.assertFalse(contenu(*zone))
                image = pymupdf.Pixmap(apercus[i])
                self.assertTrue(image.alpha)
                self.assertEqual((image.width, image.height), (1034, 680))
                self.assertEqual(image.samples, page.get_pixmap(dpi=150, alpha=True).samples)

    def test_a4_paysage_traite_en_haut_a_droite_sans_redimensionnement(self):
        donnees = dict(CHAMPS, x=-1.5, y=2, tire="Société d’essai & Fils")
        lignes = [EFFET, dict(EFFET, montant="1.001")]
        natif, _ = impr.generer(dict(donnees, format_papier="traite"), lignes)
        a4, apercus = impr.generer(dict(donnees, format_papier="a4"), lignes)
        zone = pymupdf.Rect(122, 0, 297, 115) * impr.MM
        with pymupdf.open(stream=natif, filetype="pdf") as modele, pymupdf.open(stream=a4, filetype="pdf") as doc:
            self.assertEqual(len(doc), len(lignes))
            self.assertEqual(len(apercus), len(lignes))
            self.assertEqual(doc.xref_get_key(doc.pdf_catalog(), "ViewerPreferences/PrintScaling"), ("name", "/None"))
            for i, page in enumerate(doc):
                self.assertAlmostEqual(page.rect.width / impr.MM, 297, places=3)
                self.assertAlmostEqual(page.rect.height / impr.MM, 210, places=3)
                self.assertEqual(page.rotation, 0)
                self.assertFalse(page.get_images())
                self.assertFalse(page.get_drawings())
                avant, apres = modele[i].get_text("words"), page.get_text("words")
                self.assertEqual([m[4] for m in avant], [m[4] for m in apres])
                for a, b in zip(avant, apres):
                    self.assertTrue(zone.contains(pymupdf.Rect(b[:4])))
                    for j, mm in enumerate((122, 0, 122, 0)):
                        self.assertAlmostEqual((b[j] - a[j]) / impr.MM, mm, places=3)
                image = pymupdf.Pixmap(apercus[i])
                self.assertEqual((image.width, image.height), (1034, 680))
                self.assertEqual(image.samples, page.get_pixmap(clip=zone, dpi=150, alpha=True).samples)

    def test_insertion_verticale_bord_des_montants_en_premier(self):
        donnees = dict(CHAMPS, x=-1.5, y=2, tire="Société d’essai & Fils")
        lignes = [EFFET, dict(EFFET, montant="1.001")]
        natif, images = impr.generer(donnees, lignes)
        portrait, apercus = impr.generer(dict(donnees, format_papier="vertical"), lignes)
        self.assertEqual(apercus, images)
        zone = pymupdf.Rect(0, 0, 115, 175) * impr.MM
        with pymupdf.open(stream=natif, filetype="pdf") as modele, pymupdf.open(stream=portrait, filetype="pdf") as doc:
            self.assertEqual(len(doc), len(lignes))
            self.assertEqual(doc.xref_get_key(doc.pdf_catalog(), "ViewerPreferences/PrintScaling"), ("name", "/None"))
            for i, page in enumerate(doc):
                self.assertAlmostEqual(page.rect.width / impr.MM, 210, places=3)
                self.assertAlmostEqual(page.rect.height / impr.MM, 297, places=3)
                self.assertEqual(page.rotation, 0)
                self.assertFalse(page.get_images())
                self.assertFalse(page.get_drawings())
                avant, apres = modele[i].get_text("words"), page.get_text("words")
                self.assertEqual([m[4] for m in avant], [m[4] for m in apres])
                for a, b in zip(avant, apres):
                    self.assertTrue(zone.contains(pymupdf.Rect(b[:4])))
                    attendu = (a[1], 175 * impr.MM - a[2], a[3], 175 * impr.MM - a[0])
                    for mesure, cible in zip(b[:4], attendu):
                        self.assertAlmostEqual(mesure / impr.MM, cible / impr.MM, places=3)

    def test_fleches_preimprimees_libres(self):
        _, images = impr.generer(dict(CHAMPS, beneficiaire="FOURNISSEUR FICTIF"), [EFFET])
        image = pymupdf.Pixmap(images[0])
        for zone in [(97.4, 43.1, 99, 44.9), (14.8, 48.9, 16.7, 51), (162.5, 48.1, 164.7, 50.8)]:
            gauche, haut, droite, bas = (round(mm * 150 / 25.4) for mm in zone)
            for x in range(gauche, droite):
                for y in range(haut, bas):
                    self.assertEqual(image.pixel(x, y)[-1], 0)

    def test_decalage_mm_signe_identique_sur_toutes_les_cases(self):
        def positions(x, y):
            rendu, _ = impr.generer(dict(CHAMPS, x=x, y=y), [EFFET])
            with pymupdf.open(stream=rendu, filetype="pdf") as doc:
                return doc[0].get_text("words")

        avant, apres = positions(0, 0), positions(-3.5, 2)
        self.assertEqual(len(avant), len(apres))
        for a, b in zip(avant, apres):
            self.assertEqual(a[4], b[4])
            self.assertAlmostEqual((b[0] - a[0]) / impr.MM, -3.5, places=3)
            self.assertAlmostEqual((b[1] - a[1]) / impr.MM, 2, places=3)

    def test_refus_sans_document_partiel(self):
        for lignes in ([], [EFFET] * (impr.MAX_PAGES + 1), [EFFET, {}],
                       [dict(EFFET, echeance="2027-02-29")], [None]):
            with self.assertRaises(ValueError):
                impr.generer(CHAMPS, lignes)
        for modif in (dict(x="nan"), dict(y=21), dict(tire=""), dict(lieu="X" * 130), dict(rib="")):
            with self.assertRaises(ValueError):
                impr.generer(dict(CHAMPS, **modif), [EFFET])

    def test_decalage_hors_du_carnet_refuse(self):
        for papier in ("traite", "a4", "vertical"):
            for modif in (dict(x=-10), dict(x=10), dict(y=-15)):
                with self.subTest(papier=papier, modif=modif), self.assertRaisesRegex(ValueError, "sortirait"):
                    impr.generer(dict(CHAMPS, format_papier=papier, **modif), [EFFET])

    def test_adresse_facultative_sans_deplacer_le_nom(self):
        rendu, _ = impr.generer(dict(CHAMPS, adresse="  "), [EFFET])
        with pymupdf.open(stream=rendu, filetype="pdf") as doc:
            page = doc[0]
            self.assertIn("Tiré fictif", page.get_text())
            cadre = pymupdf.Rect(77, 82, 115, 93) * impr.MM
            self.assertFalse(page.get_text(clip=cadre).strip())

    def test_texte_sur_plusieurs_lignes_et_ponctuation(self):
        rendu, _ = impr.generer(dict(CHAMPS, tire="Société d’essai & Fils",
                                     adresse="Rue des essais, résidence des tests, ville fictive"), [EFFET])
        with pymupdf.open(stream=rendu, filetype="pdf") as doc:
            self.assertIn("ville fictive", normalize("NFKC", " ".join(doc[0].get_text().split())))
            self.assertIn("Société d’essai & Fils", doc[0].get_text())
