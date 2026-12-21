"""Une traite de 175 × 115 mm par page, sur mesure ou sur A4 à taille réelle."""

from datetime import date
from decimal import Decimal
from html import escape
import math
import re

from num2words import num2words
import pymupdf as pdf


def montant_tnd(valeur):
    texte = str(valeur).strip().replace(",", ".")
    if not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,3})?", texte) or Decimal(texte) <= 0:
        raise ValueError("Indiquez un montant positif en dinars, avec trois décimales au maximum.")
    return Decimal(texte)


def montant_en_lettres(valeur):
    dinars, millimes = divmod(int(montant_tnd(valeur) * 1000), 1000)
    termes = []
    if dinars:
        liaison = " de " if dinars % 1_000_000 == 0 else " "
        termes.append(num2words(dinars, lang="fr") + liaison + ("dinar" if dinars == 1 else "dinars"))
    if millimes:
        termes.append(num2words(millimes, lang="fr") + (" millime" if millimes == 1 else " millimes"))
    return " et ".join(termes).capitalize()


def decouper_rib(valeur):
    """RIB tunisien, banque / agence / compte / clé. Conserver tous les zéros."""
    rib = re.sub(r"[\s-]", "", valeur) if isinstance(valeur, str) else ""
    if not re.fullmatch("[0-9]{20}", rib):
        raise ValueError("Le RIB doit comporter 20 chiffres.")
    if int(rib[-2:]) != 97 - int(rib[:18] + "00") % 97:
        raise ValueError("La clé du RIB est incorrecte.")
    return rib[:2], rib[2:5], rib[5:18], rib[18:]


def _jour(valeur):
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", str(valeur)):
            raise ValueError
        return date.fromisoformat(str(valeur)).strftime("%d/%m/%Y")
    except ValueError:
        raise ValueError("Vérifiez la date de création et l’échéance de chaque traite.") from None


def _decalage(valeur):
    try:
        mm = float(valeur)
        if math.isfinite(mm) and abs(mm) <= 20:
            return mm * MM
    except (ValueError, TypeError, OverflowError):
        pass
    raise ValueError("Le décalage doit être compris entre −20 et +20 mm.")


MM = 72 / 25.4
LARGEUR_MM, HAUTEUR_MM = 175, 115
MAX_PAGES = 24


def dimensions_papier(donnees):
    # Les fenêtres ouvertes avant le choix du papier attendent le PDF du carnet seul.
    papier = donnees.get("format_papier", "traite")
    if papier == "traite":
        return LARGEUR_MM, HAUTEUR_MM
    if papier == "a4":
        return 297, 210
    if papier == "vertical":
        return 210, 297
    raise ValueError("Choisissez le format A4 portrait, A4 paysage ou le format de la traite.")


def _case(page, zone, origine, boite, texte, gras=False):
    """Centrage dans la case, réduction si besoin, jamais de troncature."""
    gauche, haut, droite, bas, corps = boite
    dx, dy = zone.x0 + origine[0], zone.y0 + origine[1]
    cadre = pdf.Rect(gauche * MM + dx, haut * MM + dy, droite * MM + dx, bas * MM + dy)
    if not zone.contains(cadre):
        raise ValueError("Réduisez le décalage. Une case sortirait de la traite.")
    if not texte or len(texte) > 250 or not texte.isprintable():
        raise ValueError("Vérifiez le lieu, les noms et la domiciliation. Chaque champ renseigné accepte 250 caractères.")
    police = "hebo" if gras else "helv"
    largeur = pdf.get_text_length(texte, fontname=police, fontsize=1)
    taille = min(corps, cadre.width / largeur)
    if taille >= 7 and all(ord(c) <= 255 for c in texte):
        x = cadre.x0 + (cadre.width - largeur * taille) / 2
        y = cadre.y0 + cadre.height / 2 + taille * 0.34
        page.insert_text((x, y), texte, fontname=police, fontsize=taille)
        return
    # Adresses sur plusieurs lignes, arabe et caractères hors de la police latine.
    sens = "rtl" if re.search(r"[\u0600-\u06ff]", texte) else "ltr"
    html = f'<div dir="{sens}">{escape(texte)}</div>'
    css = f"* {{margin:0; text-align:center; font-family:sans-serif; font-size:{corps}pt; line-height:1.1}}"
    libre, _ = page.insert_htmlbox(cadre, html, css=css, scale_low=7 / corps)
    if libre < 0:
        raise ValueError("Un texte dépasse sa case. Abrégez le nom, l’adresse ou la domiciliation.")


def _remplir(page, zone, origine, donnees, ligne, rib):
    montant = montant_tnd(ligne.get("montant"))
    chiffres = f"#{montant:.3f}#".replace(".", ",")
    creation = _jour(ligne.get("creation") or donnees.get("creation"))
    echeance = _jour(ligne.get("echeance"))

    def champ(nom):
        return " ".join(str(donnees.get(nom) or "").split())

    def poser(boite, texte, gras=False):
        _case(page, zone, origine, boite, texte, gras)

    # Cases en mm depuis le coin supérieur gauche de la traite, corps en points.
    # Mesures du carnet redressées sur ses bords, hors marges du scan.
    poser((50.2, 16, 80.6, 21.4, 11), echeance)
    poser((86.3, 11.5, 113.8, 15.7, 10), champ("lieu"))
    poser((86.3, 16.2, 113.8, 20.6, 10), creation)
    poser((132, 25.1, 170.8, 30.7, 12), chiffres, True)
    poser((132, 40.3, 170.8, 45.3, 12), chiffres, True)
    # Deux RIB, avec un demi-millimètre de marge de chaque côté des séparateurs.
    for bornes, haut, bas in [((49.8, 60.5, 71.9, 115.6, 124.1), 25.5, 30.7),
                              ((5, 11.7, 22, 68.3, 75.2), 69.4, 73.5)]:
        for gauche, droite, partie in zip(bornes, bornes[1:], rib):
            poser((gauche + 0.5, haut, droite - 0.5, bas, 10), partie)

    # Laisser libres les trois flèches du préimprimé, même avec un bénéficiaire en capitales.
    poser((47.2, 45.3, 128.9, 48.6, 9), champ("beneficiaire"), True)
    lettres = montant_en_lettres(montant)
    # La ligne ne peut jamais déborder sur le lieu et la date de création.
    ligne_lettres = (17.5, 49.1, 161.8, 52.8, 10)
    if pdf.get_text_length(lettres, fontsize=7) > (ligne_lettres[2] - ligne_lettres[0]) * MM:
        raise ValueError("Le montant en lettres dépasse la place disponible sur le formulaire.")
    poser(ligne_lettres, lettres)
    poser((5.4, 58, 30.7, 63.6, 10), champ("lieu"))
    poser((32.4, 58, 57, 63.6, 10), creation)
    poser((58.7, 58, 84.5, 63.6, 10), echeance)
    poser((77.8, 74.9, 114.6, 82.1, 9.5), champ("tire"), True)
    if champ("adresse"):
        poser((77.8, 82.3, 114.6, 92.1, 8.5), champ("adresse"))
    poser((118.3, 69, 170.9, 78.8, 10), champ("banque"))


def _exporter(document):
    document.xref_set_key(document.pdf_catalog(), "ViewerPreferences",
                          "<< /PrintScaling /None /PickTrayByPDFSize true >>")
    document.subset_fonts()
    return document.tobytes(garbage=4, deflate=True)


def generer(donnees, lignes):
    """PDF à taille réelle et aperçus transparents limités au préimprimé."""
    if not isinstance(lignes, list) or not 1 <= len(lignes) <= MAX_PAGES:
        raise ValueError(f"Préparez entre 1 et {MAX_PAGES} traites par série.")
    origine = (_decalage(donnees.get("x", 0)), _decalage(donnees.get("y", 0)))
    rib = decouper_rib(donnees.get("rib"))
    largeur, hauteur = dimensions_papier(donnees)
    vertical = donnees.get("format_papier") == "vertical"
    # Les corrections et l’aperçu restent dans le sens de lecture de la traite.
    # En paysage A4 uniquement, la traite est calée sur le bord droit du PDF.
    fond_x, fond_y = (LARGEUR_MM, HAUTEUR_MM) if vertical else (largeur, hauteur)
    zone = pdf.Rect(fond_x - LARGEUR_MM, 0, fond_x, HAUTEUR_MM) * MM
    apercus = []
    with pdf.open() as document:
        for ligne in lignes:
            if not isinstance(ligne, dict):
                raise ValueError("Chaque traite doit avoir un montant et une échéance.")
            page = document.new_page(width=fond_x * MM, height=fond_y * MM)
            _remplir(page, zone, origine, donnees, ligne, rib)
            apercus.append(page.get_pixmap(clip=zone, dpi=150, alpha=True).tobytes("png"))
        if not vertical:
            return _exporter(document), apercus
        # Le bord des montants entre en premier. Le coin supérieur droit du
        # formulaire devient le coin supérieur gauche de l’A4 portrait.
        cible = pdf.Rect(0, 0, HAUTEUR_MM, LARGEUR_MM) * MM
        with pdf.open() as portrait:
            for i in range(len(document)):
                page = portrait.new_page(width=largeur * MM, height=hauteur * MM)
                page.show_pdf_page(cible, document, i, rotate=90)
            return _exporter(portrait), apercus
