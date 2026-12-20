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

    def test_serie_a4_champs_doubles_et_zones_vides(self):
        lignes = [dict(EFFET, montant=m, numero="123456789012") for m in (3200, "0.500", "3476.772")]
        rendu, apercus = impr.generer(CHAMPS, lignes)
        self.assertEqual(len(apercus), 3)
        with pymupdf.open(stream=rendu, filetype="pdf") as doc:
            self.assertEqual(len(doc), 3)
            for i, page in enumerate(doc):
                self.assertAlmostEqual(page.rect.width / impr.MM, 210, places=3)
                self.assertAlmostEqual(page.rect.height / impr.MM, 297, places=3)
                self.assertFalse(page.get_images())
                self.assertFalse(page.get_drawings())
                texte = page.get_text()
                self.assertNotIn("123456789012", texte)
                for valeur in ("01/12/2026", "31/01/2027", "Ville", "99", "001", "0000000000001", "65",
                               ["#3200,000#", "#0,500#", "#3476,772#"][i]):
                    self.assertEqual(texte.splitlines().count(valeur), 2)
                self.assertIn(impr.montant_en_lettres(lignes[i]["montant"]), texte)
                # Coordonnées des cases contrôlées directement en pixels du scan A4.
                def contenu(x, y, droite, bas):
                    rect = pymupdf.Rect(x * impr.X, y * impr.Y, droite * impr.X, bas * impr.Y)
                    return page.get_text(clip=rect).strip()

                self.assertIn("31/01/2027", contenu(410, 158, 600, 215))
                self.assertIn("01/12/2026", contenu(300, 410, 459, 461))
                self.assertIn("Ordre fictif", contenu(390, 330, 890, 371))
                self.assertIn("Tiré fictif", contenu(568, 510, 801, 641))
                self.assertIn("Rue des essais", contenu(568, 510, 801, 641))
                self.assertIn("Banque exemple", contenu(809, 484, 1135, 560))
                for zone in [(862, 140, 1138, 220), (140, 155, 390, 280), (808, 562, 1136, 647),
                             (140, 546, 562, 643), (120, 657, 1160, 758), (624, 422, 1133, 465)]:
                    self.assertFalse(contenu(*zone))
                self.assertTrue(pymupdf.Pixmap(apercus[i]).alpha)

    def test_fleches_preimprimees_libres(self):
        _, images = impr.generer(dict(CHAMPS, beneficiaire="FOURNISSEUR FICTIF"), [EFFET])
        image = pymupdf.Pixmap(images[0])
        for gauche, haut, droite, bas in [(694, 338, 703, 349), (204, 366, 215, 378), (1079, 373, 1092, 389)]:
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

    def test_adresse_facultative_sans_deplacer_le_nom(self):
        rendu, _ = impr.generer(dict(CHAMPS, adresse="  "), [EFFET])
        with pymupdf.open(stream=rendu, filetype="pdf") as doc:
            page = doc[0]
            self.assertIn("Tiré fictif", page.get_text())
            cadre = pymupdf.Rect(575 * impr.X, 570 * impr.Y, 793 * impr.X, 628 * impr.Y)
            self.assertFalse(page.get_text(clip=cadre).strip())

    def test_texte_sur_plusieurs_lignes_et_ponctuation(self):
        rendu, _ = impr.generer(dict(CHAMPS, tire="Société d’essai & Fils",
                                     adresse="Rue des essais, résidence des tests, ville fictive"), [EFFET])
        with pymupdf.open(stream=rendu, filetype="pdf") as doc:
            self.assertIn("ville fictive", normalize("NFKC", " ".join(doc[0].get_text().split())))
            self.assertIn("Société d’essai & Fils", doc[0].get_text())
