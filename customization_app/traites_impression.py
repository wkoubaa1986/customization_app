"""Lettres de change sur préimprimé. Une page A4 par effet, en mémoire, sans fond."""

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
A4 = (210 * MM, 297 * MM)
# Cases mesurées sur le scan A4 à 150 ppp (1240 × 1753). Coordonnées en pixels
# depuis l’angle haut gauche de la feuille. La dernière valeur est le corps en points.
X, Y = A4[0] / 1240, A4[1] / 1753
HAUTEUR_APERCU = 155  # mm, inclut le décalage maximal et le bas du formulaire
MAX_PAGES = 24


def _case(page, origine, boite, texte, gras=False):
    """Centrage dans la case, réduction si besoin, jamais de troncature."""
    gauche, haut, droite, bas, corps = boite
    dx, dy = origine
    cadre = pdf.Rect(gauche * X + dx, haut * Y + dy, droite * X + dx, bas * Y + dy)
    if not texte or len(texte) > 250 or not texte.isprintable():
        raise ValueError("Vérifiez le lieu, les noms et la domiciliation. Chaque champ renseigné accepte 250 caractères.")
    police = "hebo" if gras else "helv"
    largeur = pdf.get_text_length(texte, fontname=police, fontsize=1)
    taille = min(corps, cadre.width / largeur)
    if taille >= 7 and all(ord(c) <= 255 for c in texte):
        x = cadre.x0 + (cadre.width - largeur * taille) / 2
        y = cadre.y0 + cadre.height / 2 + taille * 0.34
        if x < 0 or x + largeur * taille > page.rect.width:
            raise ValueError("Le décalage horizontal fait sortir le texte de la feuille.")
        page.insert_text((x, y), texte, fontname=police, fontsize=taille)
        return
    # Adresses sur plusieurs lignes, arabe et caractères hors de la police latine.
    sens = "rtl" if re.search(r"[\u0600-\u06ff]", texte) else "ltr"
    html = f'<div dir="{sens}">{escape(texte)}</div>'
    css = f"* {{margin:0; text-align:center; font-family:sans-serif; font-size:{corps}pt; line-height:1.1}}"
    libre, _ = page.insert_htmlbox(cadre, html, css=css, scale_low=7 / corps)
    if libre < 0:
        raise ValueError("Un texte dépasse sa case. Abrégez le nom, l’adresse ou la domiciliation.")


def _remplir(page, origine, donnees, ligne, rib):
    montant = montant_tnd(ligne.get("montant"))
    chiffres = f"#{montant:.3f}#".replace(".", ",")
    creation = _jour(ligne.get("creation") or donnees.get("creation"))
    echeance = _jour(ligne.get("echeance"))

    def champ(nom):
        return " ".join(str(donnees.get(nom) or "").split())

    def poser(boite, texte, gras=False):
        _case(page, origine, boite, texte, gras)

    # La souche. Le numéro, les signatures et le code-barres appartiennent au carnet.
    poser((416, 175, 596, 207, 11), echeance)
    poser((630, 151, 793, 176, 10), champ("lieu"))
    poser((630, 179, 793, 205, 10), creation)
    poser((900, 236, 1130, 269, 12), chiffres, True)
    poser((900, 326, 1130, 355, 12), chiffres, True)
    for valeurs, haut, bas in [((413, 476, 544, 803, 853), 233, 264),
                               ((144, 184, 245, 519, 560), 489, 513)]:
        for i, partie in enumerate(rib):
            poser((valeurs[i] + 3, haut, valeurs[i + 1] - 3, bas, 10), partie)

    # Laisser libres les trois flèches du préimprimé, même avec un bénéficiaire en capitales.
    poser((396, 350, 880, 370, 9), champ("beneficiaire"), True)
    lettres = montant_en_lettres(montant)
    # La ligne ne peut jamais déborder sur le lieu et la date de création.
    if pdf.get_text_length(lettres, fontsize=7) > (1075 - 220) * X:
        raise ValueError("Le montant en lettres dépasse la place disponible sur le formulaire.")
    poser((220, 373, 1075, 395, 10), lettres)
    poser((147, 422, 297, 455, 10), champ("lieu"))
    poser((307, 422, 453, 455, 10), creation)
    poser((463, 424, 616, 457, 10), echeance)
    poser((575, 526, 793, 569, 9.5), champ("tire"), True)
    if champ("adresse"):
        poser((575, 570, 793, 628, 8.5), champ("adresse"))
    poser((815, 495, 1127, 553, 10), champ("banque"))


def generer(donnees, lignes):
    """Renvoie le PDF et les aperçus transparents rasterisés depuis ses propres pages."""
    if not isinstance(lignes, list) or not 1 <= len(lignes) <= MAX_PAGES:
        raise ValueError(f"Préparez entre 1 et {MAX_PAGES} traites par série.")
    origine = (_decalage(donnees.get("x", 0)), _decalage(donnees.get("y", 0)))
    rib = decouper_rib(donnees.get("rib"))
    apercus = []
    with pdf.open() as document:
        for ligne in lignes:
            if not isinstance(ligne, dict):
                raise ValueError("Chaque traite doit avoir un montant et une échéance.")
            page = document.new_page(width=A4[0], height=A4[1])
            _remplir(page, origine, donnees, ligne, rib)
            zone = pdf.Rect(0, 0, A4[0], HAUTEUR_APERCU * MM)
            apercus.append(page.get_pixmap(clip=zone, dpi=150, alpha=True).tobytes("png"))
        document.subset_fonts()
        return document.tobytes(garbage=4, deflate=True), apercus
