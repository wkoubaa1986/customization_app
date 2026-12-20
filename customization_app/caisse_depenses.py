"""
Dépenses saisies depuis la caisse journalière.

TROIS TYPES (décisions utilisateur 19/08) :
  - « Dépense non facturée »  : saisie directe, compte de charge au choix ;
  - « Dépense avec facture »  : PHOTO obligatoire ; OpenAI CLASSIFIE la dépense
                                parmi les comptes de Charges Indirectes autorisés
                                (exclusions ci-dessous), et l'écriture se fait
                                Cr mode de paiement / Dr TVA / Dr compte classé ;
  - « Facture d'achat »       : PHOTO obligatoire ; la facture entre dans la file
                                « Facture Achat a Saisir » (le comptable la
                                transformera en vraie Purchase Invoice). Si elle
                                est PAYÉE, l'écriture va du compte de paiement
                                vers le FOURNISSEUR (Créditeurs) — la facture
                                saisie plus tard viendra la solder ; « Pas payé »
                                ne crée AUCUNE écriture, la dette naîtra avec la
                                facture.

MODES DE PAIEMENT ET COMPTES (deux banques : Zitouna et BIAT — 16/12/2026) :
  - Espèces         -> Cr « Espèces - A&S » (la caisse) ;
  - Chèque          -> Cr la banque SUR LAQUELLE LE CHÈQUE EST TIRÉ (sa banque :
                       Zitouna ou BIAT, rien d'autre — c'est notre chèque),
                       n° à 7 CHIFFRES + banque + PHOTO du chèque ;
                       le n° cité en remarque est celui que lit l'identification
                       bancaire au débit « REGLEMENT CHEQUE nnnnnnn » ;
  - Carte de crédit -> Cr la banque RÉPONDUE à « Payé depuis : Zitouna / BIAT »
                       (obligatoire, aucun défaut), remarque dédiée
                       (rapprochement montant+date) ;
  - Virement        -> Cr la banque répondue à « Payé depuis », référence
                       bancaire en remarque si on l'a (demande utilisateur 16/09/2026) ;
                       La réponse est gardée en remarque (« Payé depuis : BIAT »).
                       Cas d'origine : ACC-JV-2026-01202, virement de 1 667 payé
                       par la BIAT, passé sur Zitouna par le défaut silencieux ;
  - Traite bancaire -> Cr « Compte de découvert bancaire » et NON la banque : la
                       traite n'est débitée qu'à son ÉCHÉANCE. Un ordre de paiement
                       (bank_retenue_sync) porte cette attente ; l'identification
                       bancaire, quand le débit paraît, recrée l'écriture sur la banque choisie
                       pour une dépense. Pour une facture déjà saisie, un transfert
                       séparé préserve son règlement. Remarque « Traite N° … —
                       échéance … » = la mémoire de la traite, lue par le rapport ;
  - Pas payé        -> réservé à « Facture d'achat », aucune écriture.

RETENUE À LA SOURCE ACHAT (types facturés, décision utilisateur 30/10/2026) :
  la fenêtre PART DU PAIEMENT. Pour un chèque ou un virement, l'opérateur voit
  le net proposé (TTC − retenue, hors timbre) et peut saisir le montant que
  porte réellement le chèque : la retenue en découle et est contrôlée (elle
  doit valoir le taux sur une assiette admissible). Une dépense assujettie qui
  part SANS retenue exige une confirmation explicite (fournisseur non
  assujetti), tracée dans la remarque. Cas d'origine : chèque 4001060 émis net
  de 1 %, écriture passée au brut, écart −47,134 à l'identification bancaire.

Les écritures sont SOUMISES, les photos attachées.
"""

import base64
import json
import re

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

COMPTE_ESPECES = "Espèces - A&S"
# LES DEUX BANQUES DE LA SOCIÉTÉ (décision utilisateur 16/12/2026 : « si c'est virement ou carte, demande autre
# question sur la banque »). Un règlement bancaire part de Zitouna OU de la BIAT : le compte crédité vient de la
# réponse de l'employé (virement, carte, traite) ou de la banque du chèque — JAMAIS d'un défaut. C'est le défaut silencieux
# sur Zitouna qui a passé ACC-JV-2026-01202 (virement de 1 667 payé par la BIAT) sur le mauvais compte.
# Les comptes se lisent sur les fiches Bank Account de la société (`comptes_banque_societe`) ; ces deux-là sont le repli.
COMPTE_ZITOUNA = "STE430127B - Zitouna - A&S"
COMPTE_BIAT = "BIAT - A&S"
BANQUE_ZITOUNA, BANQUE_BIAT = "Zitouna", "BIAT"
BANQUES_SOCIETE = (BANQUE_ZITOUNA, BANQUE_BIAT)
#: Les comptes bancaires qu'une relecture d'écriture de caisse doit reconnaître (cf. `est_compte_banque`).
COMPTES_BANQUE = (COMPTE_ZITOUNA, COMPTE_BIAT)
#: Nom historique du compte Zitouna, importé par d'anciens patchs.
COMPTE_BANQUE = COMPTE_ZITOUNA
COMPTE_CREDITEURS = "Créditeurs - A&S"
COMPTE_DEPENSE_DEFAUT = "Dépenses non déclarées - A&S"
COMPANY = "Aquaworld & Servicing"
CC = "Principal - A&S"

# La TVA de la facture va sur le compte du taux lu (7 % ou, par défaut, 19 %).
COMPTE_TVA_19 = "TVA 19% - A&S"
COMPTE_TVA_7 = "TVA 7% - A&S"

TYPES = ("Dépense non facturée", "Dépense avec facture", "Facture d'achat")

# Retenue à la source achat : la règle, le seuil et le taux vivent dans bank_retenue_sync
# (`achat/retenue_depense`), avec ceux des factures d'achat. Ici on ne fait que les appliquer.
COMPTE_RETENUE_ACHAT = "Retenue a la source achat - A&S"


def _retenue_proposee(type_depense, montant, timbre=0):
    """Le montant que la règle propose, ou 0. Ne lève jamais : l'app doit rester utilisable
    même si bank_retenue_sync n'est pas installée sur ce bench."""
    try:
        from bank_retenue_sync.achat import retenue_depense as R

        return flt(R.retenue_due(montant, timbre, type_depense), 3)
    except Exception:
        return 0.0


def _compte_retenue():
    try:
        from bank_retenue_sync.achat import retenue_depense as R

        return R.compte()
    except Exception:
        return COMPTE_RETENUE_ACHAT


#: Les types pour lesquels la fenêtre PART DU PAIEMENT : l'opérateur saisit ce que porte le
#: chèque ou l'ordre de virement, et la retenue en découle (TTC − payé). Décision utilisateur
#: 30/10/2026 (chèque 4001060 : retenue déduite sur le chèque, écriture passée au brut).
TYPES_PAIEMENT_NET = ("Dépense avec facture", "Facture d'achat")
MODES_PAIEMENT_NET = ("Chèque", "Virement")


def _controle_retenue(type_depense, montant, retenue=None, paye=None, timbre=0):
    """La retenue à comptabiliser et ce qu'il faut signaler (cf. `retenue_depense.controle`).
    Sans bank_retenue_sync : la valeur saisie telle quelle, aucun avertissement."""
    try:
        from bank_retenue_sync.achat import retenue_depense as R

        return R.controle(type_depense, montant, retenue=retenue, paye=paye, timbre=timbre)
    except Exception:
        r = flt(retenue, 3) if retenue not in (None, "") else 0.0
        if paye not in (None, "") and 0 < flt(paye) < flt(montant):
            r = flt(flt(montant) - flt(paye), 3)
        return {"retenue": r, "net": flt(flt(montant) - r, 3), "origine": "saisie",
                "assujettie": False, "alerte_sans_retenue": False, "avertissements": []}
MODES = ("Espèces", "Chèque", "Carte de crédit", "Virement", "Traite bancaire")
MODE_PAS_PAYE = "Pas payé"

#: Les modes qui vont DIRECTEMENT à la banque (Zitouna ou BIAT) au jour de la saisie.
MODES_BANQUE = ("Chèque", "Carte de crédit", "Virement")
#: La traite ne sort de la banque qu'à son échéance : elle attend sur le découvert.
MODE_TRAITE = "Traite bancaire"
#: Les modes où la fenêtre pose la question « Payé depuis : Zitouna / BIAT » — obligatoire, sans défaut. Le chèque,
#: lui, porte déjà sa banque (le champ « Banque » du chèque) : elle dit le compte.
MODES_BANQUE_A_CHOISIR = ("Carte de crédit", "Virement", MODE_TRAITE)
#: La mention de remarque qui garde la réponse (« Payé depuis : BIAT ») : `lire_saisie` la relit pour reproposer la
#: banque à la correction. Une ligne À PART : les mentions « Réglé par … » que lit bank_retenue_sync restent intactes.
MENTION_BANQUE = "Payé depuis : "
#: Le marqueur de la remarque qui porte la traite (n°, banque, montant, échéance) — lu par
#: `parser_traites`, donc par le rapport de caisse et par bank_retenue_sync.
MARQUEUR_TRAITE = "Traite N°"
#: Le mode ERPNext de la traite (Mode of Payment existant, compte Traite Bancaire).
MODE_PAIEMENT_TRAITE = "Traite bancaire LC"
#: Identifiant de la règle des ordres de paiement créés pour une traite de caisse.
SOURCE_ORDRE_TRAITE = "caisse_traite"

# Dépense avec facture NON PAYÉE : la charge est comptabilisée tout de suite
# CONTRE LE DÉCOUVERT (décision utilisateur 24/08) — la dette reste visible
# jusqu'au règlement, généré par `solder_depense`.
COMPTE_DECOUVERT = "Compte de découvert bancaire - A&S"

# Préfixes des écritures de caisse. Le rapport de caisse ne lit QUE le premier :
# une dépense « à payer » n'y entre qu'au jour de son règlement.
PREFIXE_CAISSE = "Dépense caisse — "
PREFIXE_A_PAYER = "Dépense à payer — "

ROLES = ("System Manager", "Accounts Manager", "Accounts User",
         "Sales Manager", "Sales User")

# Classification OpenAI : les feuilles de « Charges Indirectes », SAUF les comptes
# techniques/pilotés (liste utilisateur 19/08) — jamais une dépense de caisse.
PARENT_CLASSIFICATION = "Charges Indirectes - A&S"
COMPTES_EXCLUS_CLASSIFICATION = {
    "Amortissement - A&S",
    "Arrondi - A&S",
    "Commission sur les ventes - A&S",
    "Déclaration comptable mensuelle - A&S",   # groupe : ses enfants avec lui
    "Dépenses non déclarées - A&S",
    "Gain/Perte sur Cessions des Immobilisations - A&S",
    "Perte de non paiement - A&S",
    "Profits / Pertes sur Change - A&S",
    "Reprise - A&S",
    "Salaire - A&S",
}


def _decoder(photo):
    """dataURL -> (bytes, mimetype)."""
    entete, _sep, contenu = (photo or "").partition(",")
    mimetype = "image/jpeg"
    m = re.match(r"data:([^;]+);", entete)
    if m:
        mimetype = m.group(1)
    return base64.b64decode(contenu or entete), mimetype


def _est_pdf(contenu, mimetype=None):
    """Le justificatif est-il DÉJÀ un PDF ? (fournisseurs qui envoient des PDF)

    ⚠️ UN PDF N'EST PAS UNE PHOTO. Pillow ne sait pas l'ouvrir (« cannot identify
    image file », vu le 20/08/2026 sur « Fac N° 2026-0312 -TELE TRACK.pdf ») :
    pas de cadrage, pas de redressement, et l'analyse passe par la voie PDF du
    modèle. Un PDF est déjà un document propre — il s'attache tel quel."""
    return (contenu or b"").startswith(b"%PDF") or (mimetype or "") == "application/pdf"


def _bloc_document(contenu, mimetype):
    """Le bloc d'entrée du modèle pour ce justificatif : image ou PDF.

    L'API Responses refuse un PDF en `input_image` et une image en `input_file` —
    c'est le contenu qui décide, jamais l'appelant."""
    b64 = base64.b64encode(contenu).decode()
    if _est_pdf(contenu, mimetype):
        return {"type": "input_file", "filename": "justificatif.pdf",
                "file_data": "data:application/pdf;base64,%s" % b64}
    return {"type": "input_image",
            "image_url": "data:%s;base64,%s" % (mimetype or "image/jpeg", b64)}


def _consigne_matricule():
    """La phrase qui empêche le modèle de rendre NOTRE matricule au lieu de celui
    du fournisseur."""
    notre = (frappe.db.get_value("Company", COMPANY, "tax_id") or "").strip()
    if not notre:
        return ""
    return (" Le matricule %s est celui du CLIENT (%s) : ne le rends jamais comme "
            "matricule du fournisseur." % (notre, COMPANY))


def comptes_classifiables():
    return [r[0] for r in frappe.db.sql(
        """SELECT name FROM `tabAccount`
           WHERE parent_account = %s AND is_group = 0 AND disabled = 0
             AND name NOT IN %s ORDER BY name""",
        (PARENT_CLASSIFICATION, tuple(COMPTES_EXCLUS_CLASSIFICATION)))]


CONSIGNE_EMETTEUR = (
    "Identifie le fournisseur par la raison sociale du cachet et le matricule fiscal de l’émetteur. "
    "Même en tête de facture, la banque indiquée à côté du RIB, de l’IBAN ou du numéro de compte "
    "est la banque du fournisseur. Ne la prends jamais pour le fournisseur et n’en déduis pas "
    "des frais bancaires. Décris les biens ou services d’après les lignes facturées.")


#: La consigne de lecture des BL qu'une FACTURE regroupe — la même pour « Dépense avec facture » (_classifier) et pour
#: « Facture d'achat » (_decrire, 26/11/2026).
CONSIGNE_BLS_CITES = (
    "\"bls_cites\": <si c'est une FACTURE : la liste des bons de livraison qu'elle regroupe ou "
    "cite (rubriques « TOTAL BL N° … DU … », « BL… » suivi d'une date au-dessus de ses lignes, « Selon BL n° … », "
    "« Vos BL … »), chacun {\"numero\": <tel qu'écrit>, \"date\": <AAAA-MM-JJ ou null>, \"total_ht\": <sous-total "
    "HT du BL ou null>, \"total_ttc\": <sous-total TTC du BL ou null>} ; [] si aucun ; "
    "JAMAIS le numéro de la facture elle-même ; montants en dinars, « 8,750 » vaut 8.75>")


def _bls_cites_lus(lu) -> list:
    """Les BL cités, normalisés : [{numero, date, total_ht, total_ttc}]. PURE."""
    cites = []
    for c in (lu or {}).get("bls_cites") or []:
        if isinstance(c, dict) and str(c.get("numero") or "").strip():
            cites.append({"numero": str(c["numero"]).strip(), "date": c.get("date") or None,
                          "total_ht": flt(c.get("total_ht"), 3) or None, "total_ttc": flt(c.get("total_ttc"), 3) or None})
    return cites


def _classifier(image_bytes, mimetype, extraction):
    """Demande au modèle LE compte de charge de la dépense ET sa description lue
    sur la photo (même appel : pas de latence en plus), le type de pièce, et — pour
    une facture — les BL qu'elle regroupe (25/11/2026, caisse_bl). -> dict :
    {compte (None si hors liste), description, matricule, type_document, numero_bl,
    bls_cites: [{numero, date, total_ht, total_ttc}]}."""
    from bank_retenue_sync.ai.invoice_extract import _get_client_model_temp

    comptes = comptes_classifiables()
    client, model, _t = _get_client_model_temp()
    res = client.responses.create(
        model=model,
        instructions=(
            "Tu classes une dépense d'entreprise tunisienne dans un plan comptable et tu la "
            "résumes. Réponds STRICTEMENT en JSON : "
            "{\"compte\": <un nom EXACT de la liste>, "
            "\"description\": <ce qui a été acheté, lu sur le document, en français, "
            "3 à 10 mots, sans montant ni date>, "
            "\"matricule\": <le matricule fiscal de l'ÉMETTEUR de la facture "
            "(le fournisseur), tel qu'écrit ; null si absent>, "
            "\"type_document\": <\"facture\" ou \"bon_de_livraison\" — un bon "
            "de livraison porte la mention BL / Bon de livraison / Delivery "
            "note et n'a pas de numéro de facture ni de mention TVA à payer>, "
            "\"numero_bl\": <le numéro du bon de livraison s'il s'agit d'un "
            "BL, tel qu'écrit ; null sinon>, "
            + CONSIGNE_BLS_CITES + "}. "
            + CONSIGNE_EMETTEUR
            + _consigne_matricule()
            + " Liste des comptes autorisés : " + json.dumps(comptes, ensure_ascii=False)),
        input=[{"role": "user", "content": [
            _bloc_document(image_bytes, mimetype),
            {"type": "input_text",
             "text": "Facture : %s" % json.dumps(
                 {k: extraction.get(k) for k in ("supplier_name", "invoice_no", "total_ttc")},
                 ensure_ascii=False, default=str)}]}])
    texte = (res.output_text or "").strip().strip("`")
    if texte.lower().startswith("json"):
        texte = texte.split("\n", 1)[1]
    vide = {"compte": None, "description": "", "matricule": "", "type_document": "", "numero_bl": "",
            "bls_cites": []}
    try:
        lu = json.loads(texte)
    except Exception:
        return vide
    if not isinstance(lu, dict):
        return vide
    compte = (lu.get("compte") or "").strip()
    cites = _bls_cites_lus(lu)
    return {"compte": compte if compte in comptes else None,
            "description": (lu.get("description") or "").strip(),
            "matricule": (lu.get("matricule") or "").strip(),
            "type_document": (lu.get("type_document") or "").strip(),
            "numero_bl": (lu.get("numero_bl") or "").strip(),
            "bls_cites": cites}


def _decrire(image_bytes, mimetype):
    """La description de la dépense ET le matricule fiscal du FOURNISSEUR, lus sur
    le document. -> (description, matricule, type de pièce, n° de BL, BL cités) — vides si le modèle est muet.
    Les BL qu'une FACTURE regroupe sont lus aussi (26/11/2026) : en « Facture d'achat », ceux déjà reçus sont reconnus
    et facturés depuis leur réception (caisse_facture_bl) au lieu d'entrer en stock une 2e fois.

    ⚠️ LE MATRICULE DU FOURNISSEUR, JAMAIS CELUI DU CLIENT. Une facture porte les
    deux : celui de l'émetteur et le nôtre. Confondre les deux rapprocherait
    toutes les factures sur une seule fiche."""
    from bank_retenue_sync.ai.invoice_extract import _get_client_model_temp

    client, model, _t = _get_client_model_temp()
    res = client.responses.create(
        model=model,
        instructions=(
            "Tu lis le document photographié d'une dépense d'entreprise "
            "tunisienne : facture, reçu, ou BON DE LIVRAISON. Réponds "
            "STRICTEMENT en JSON : "
            "{\"description\": <ce qui a été acheté, en français, 3 à 10 mots, "
            "sans montant ni date>, "
            "\"matricule\": <le matricule fiscal de l'ÉMETTEUR du document "
            "(le fournisseur), tel qu'écrit ; null si absent>, "
            "\"type_document\": <\"facture\" ou \"bon_de_livraison\" — un bon "
            "de livraison porte la mention BL / Bon de livraison / Delivery "
            "note et N'A PAS de numéro de facture ni de mention TVA à payer>, "
            "\"numero_bl\": <le numéro du bon de livraison s'il s'agit d'un "
            "BL, tel qu'écrit ; null sinon>, "
            + CONSIGNE_BLS_CITES + "}. "
            + CONSIGNE_EMETTEUR
            + _consigne_matricule()),
        input=[{"role": "user", "content": [
            _bloc_document(image_bytes, mimetype),
            {"type": "input_text",
             "text": "Décris la dépense, lis le matricule, dis si c'est une facture ou un bon de livraison, "
                     "et liste les BL qu'une facture regroupe."}]}])
    texte = (res.output_text or "").strip().strip("`")
    if texte.lower().startswith("json"):
        texte = texte.split("\n", 1)[1]
    try:
        lu = json.loads(texte)
        return ((lu.get("description") or "").strip(),
                (lu.get("matricule") or "").strip(),
                (lu.get("type_document") or "").strip(),
                (lu.get("numero_bl") or "").strip(),
                _bls_cites_lus(lu))
    except Exception:
        return "", "", "", "", []


@frappe.whitelist()
def analyser(photo, type_depense=None):
    """Lecture OpenAI de la photo -> préremplissage. Pour « Dépense avec facture »,
    ajoute la CLASSIFICATION dans les Charges Indirectes autorisées.
    L'employé garde la main : rien n'est créé ici."""
    frappe.only_for(ROLES)
    if not photo:
        frappe.throw(_("Aucune photo à analyser."))
    try:
        from bank_retenue_sync.ai.invoice_extract import (extract_invoice_image,
                                                          extract_invoice_scan)
    except ImportError:
        frappe.throw(_("Le module d'extraction (bank_retenue_sync) n'est pas installé."))
    contenu, mimetype = _decoder(photo)
    consigne = ("Facture d’achat locale, TND. " + CONSIGNE_EMETTEUR
                + " Si l’émetteur reste incertain, renseigne supplier_name à null.")
    # Un PDF part TEL QUEL au modèle (voie « scan ») : l'API refuse un PDF en
    # image, et rien n'est installé ici pour le rasteriser.
    if _est_pdf(contenu, mimetype):
        d = extract_invoice_scan(contenu, extra_hint=consigne)
    else:
        d = extract_invoice_image(contenu, mimetype=mimetype, extra_hint=consigne)
    out = {
        "fournisseur": d.get("supplier_name") or "",
        "montant": flt(d.get("total_ttc"), 3),
        "tva": flt(d.get("total_tva"), 3),
        "taux_tva": flt(d.get("vat_rate"), 3),
        "numero": d.get("invoice_no") or "",
        "date": d.get("invoice_date") or "",
        "coherent": bool(d.get("_balanced")),
        # Le timbre fiscal lu : l'assiette de la retenue l'exclut (cf. retenue_depense).
        "timbre": flt(d.get("stamp_duty"), 3),
        "compte_suggere": None,
        "description": "",
        "matricule": "",
        # Rapprochement fournisseur : rempli pour la FACTURE D'ACHAT seulement —
        # c'est le seul type qui crée ou rattache une fiche fournisseur
        # (décision utilisateur 2026-08-20).
        "fournisseur_certain": None,
        "fournisseur_motif": "",
        "fournisseur_candidats": [],
        # Détection BL (décision utilisateur 24/08) : c'est l'ANALYSE qui dit si
        # le document est une facture ou un bon de livraison — la fiche est
        # marquée BL et la facture qui le couvre sera rattachée plus tard.
        "est_bl": False,
        "numero_bl": "",
        # BL DÉJÀ REÇUS que la facture couvre (25/11/2026, caisse_bl) : les n° qu'elle cite, et — fournisseur
        # connu — le rapprochement avec ses BL ouverts.
        "bls_cites": [],
        "bls": None,
    }
    if type_depense == "Dépense avec facture":
        try:
            lu = _classifier(contenu, mimetype, d)
            out["compte_suggere"], out["description"], out["matricule"] = (
                lu["compte"], lu["description"], lu["matricule"])
            # BL aussi pour les dépenses facturées (décision utilisateur 24/08) :
            # la trace « BL n°X » suit la dépense dans description et remarques.
            if lu["type_document"] == "bon_de_livraison":
                out["est_bl"] = True
                out["numero_bl"] = lu["numero_bl"]
            else:
                out["bls_cites"] = lu["bls_cites"]
        except Exception:
            out["compte_suggere"] = None   # la classification est une aide, jamais un blocage
    else:
        # Pas de classification pour une facture d'achat, mais la description lue
        # sur la photo sert autant (décision utilisateur 2026-08-20).
        try:
            desc, matricule, type_doc, numero_bl, cites = _decrire(contenu, mimetype)
            out["description"], out["matricule"] = desc, matricule
            if type_depense == "Facture d'achat" and type_doc == "bon_de_livraison":
                out["est_bl"] = True
                out["numero_bl"] = numero_bl
            elif type_depense == "Facture d'achat":
                out["bls_cites"] = cites
        except Exception:
            pass
    # ⚠️ FOURNISSEUR ET N° DE FACTURE TOUJOURS DANS LA DESCRIPTION (décision
    # utilisateur 2026-08-20) : elle devient le « N° de référence » de l'écriture
    # de journal (« Dépense caisse — … ») — c'est par elle qu'on retrouve la pièce.
    morceaux = [m for m in (out["description"], out["fournisseur"]) if m]
    if out["est_bl"] and out["numero_bl"]:
        morceaux.append(_("BL n°{0}").format(out["numero_bl"]))
    elif out["numero"]:
        morceaux.append(_("Fact. n°{0}").format(out["numero"]))
    out["description"] = " — ".join(morceaux)

    # Aussi pour la dépense avec facture (10/11/2026) : une part mise en stock crée une commande
    # d'achat, donc exige la fiche fournisseur ; l'écran ne fait choisir que si un article est coché.
    # Le matricule lu par l'extraction sert de repli quand la classification n'en rend pas (jamais le nôtre).
    if not out["matricule"] and d.get("supplier_tax_id"):
        mf = str(d.get("supplier_tax_id") or "").strip()
        if cle_matricule(mf) and cle_matricule(mf) != cle_matricule(frappe.db.get_value("Company", COMPANY, "tax_id")):
            out["matricule"] = mf
    if type_depense in ("Facture d'achat", "Dépense avec facture") and out["fournisseur"]:
        r = _rapprocher_fournisseur(out["fournisseur"], out["matricule"])
        out["fournisseur_certain"] = r["certain"]
        out["fournisseur_motif"] = r["motif"]
        out["fournisseur_candidats"] = r["candidats"]
    if type_depense in ("Dépense avec facture", "Facture d'achat") and not out["est_bl"]:
        from customization_app import caisse_bl as B
        try:
            # Le nom ne donne que des candidats : le BL cité, trouvé chez UN seul d'entre eux, tranche.
            if not out["fournisseur_certain"] and out["fournisseur_candidats"] and out["bls_cites"]:
                par_bl = B.fournisseur_par_bl(out["fournisseur_candidats"], out["bls_cites"])
                if par_bl:
                    out["fournisseur_certain"], out["fournisseur_motif"] = par_bl, "bl"
            if out["fournisseur_certain"]:
                # « Facture d'achat » (26/11/2026) : les BL reconnus seront FACTURÉS depuis leur réception.
                out["bls"] = B.rapprocher_pour(out["fournisseur_certain"], out["bls_cites"],
                                               pour="achat" if type_depense == "Facture d'achat" else "depense")
        except Exception:
            frappe.log_error(title="Caisse : BL cités par une facture", message=frappe.get_traceback())
            out["bls"] = None   # une aide, jamais un blocage de l'analyse
    return out


#: Les formes juridiques et abréviations qui ne distinguent pas deux fournisseurs :
#: « STE TOTAL TUNISIE SARL » et « Total Tunisie » sont le même.
_FORMES_JURIDIQUES = ("STE", "SOCIETE", "SARL", "SUARL", "SA", "SNC", "ETS",
                      "ETABLISSEMENT", "ETABLISSEMENTS", "EURL", "SPA", "SASU", "SAS")


def _sans_accents(txt):
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", txt or "")
                   if unicodedata.category(c) != "Mn")


def cle_matricule(valeur):
    """La partie DISCRIMINANTE d'un matricule fiscal tunisien. Fonction pure.

    « 1137847 D/B/M 000 », « 1137847D/B/M/000 » et « 1137847 » désignent le même
    contribuable : ce sont les 7 premiers chiffres qui identifient, le reste est
    la clé, le code catégorie et le numéro d'établissement. Comparer les chaînes
    brutes ferait passer le même fournisseur pour deux."""
    chiffres = re.sub(r"\D", "", str(valeur or ""))
    return chiffres[:7] if len(chiffres) >= 7 else ""


def cle_nom(nom):
    """Le nom d'un fournisseur réduit à ce qui le distingue. Fonction pure."""
    txt = _sans_accents(str(nom or "")).upper()
    txt = re.sub(r"[^A-Z0-9 ]+", " ", txt)
    mots = [m for m in txt.split() if m and m not in _FORMES_JURIDIQUES]
    return " ".join(mots)


# ── Idempotence : une facture fournisseur ne se saisit (et ne se paie) qu'une fois (24/11/2026) ─────────────────────
# Le 16/11/2026 à 09:17, Jamel (FAS-1619) et Sadok (FAS-1620, devenue ACC-PINV-2026-00129) ont saisi à 24 secondes
# d'écart la même facture CITERNES PLAST n° 2174 (87,537 DT), payée en espèces DEUX fois — une sortie dans chaque
# caisse. Rien ne comparait le fournisseur et le numéro. Maintenant : un contrôle avant toute écriture, et une clé
# unique en base sur la fiche (`cle_facture`) pour deux saisies à la même seconde.

def cle_numero_facture(numero) -> str:
    """Le numéro d'une facture réduit à ce qui l'identifie. PURE. « N° 2174 », « 2174 » et « 02174 » sont la même
    facture ; « FA-2174 » et « FA 2174 » aussi."""
    txt = _sans_accents(str(numero or "")).upper().strip()
    txt = re.sub(r"^N\s*[°º]\s*", "", txt)
    txt = re.sub(r"[^A-Z0-9]", "", txt)
    return txt.lstrip("0") or txt


def cle_facture(supplier, numero) -> str | None:
    """La clé unique d'une fiche « Facture Achat a Saisir » : fournisseur + numéro normalisé. PURE."""
    n = cle_numero_facture(numero)
    return ("%s|%s" % (supplier, n))[:140] if supplier and n else None


def facture_deja_saisie(numero, supplier=None, fournisseur=None, sauf_fiche=None, sauf_ecriture=None,
                        exclure=()) -> dict | None:
    """La saisie existante de CETTE facture (même fournisseur, même numéro), où qu'elle soit : fiche de la file des
    factures d'achat, facture d'achat ERPNext, ou dépense avec facture passée en caisse. None si elle est nouvelle."""
    n = cle_numero_facture(numero)
    if not n or not (supplier or fournisseur):
        return None
    cible_nom = cle_nom(fournisseur)
    filtres = {"numero_facture": ["is", "set"], "name": ["!=", sauf_fiche or ""]}
    if supplier:
        filtres["supplier"] = supplier
    for f in frappe.get_all("Facture Achat a Saisir", filters=filtres, order_by="creation",
                            fields=["name", "numero_facture", "fournisseur", "saisi_par", "owner", "creation",
                                    "mode_paiement", "journal_entry", "purchase_invoice"]):
        if ("Facture Achat a Saisir", f.name) in exclure:
            continue
        if cle_numero_facture(f.numero_facture) == n and (supplier or cle_nom(f.fournisseur) == cible_nom):
            return {"doctype": "Facture Achat a Saisir", "name": f.name, "par": f.saisi_par or f.owner,
                    "le": f.creation, "mode": f.mode_paiement, "piece": f.purchase_invoice or f.journal_entry}
    if supplier:
        for f in frappe.get_all("Purchase Invoice", filters={"supplier": supplier, "docstatus": ["<", 2],
                                                             "bill_no": ["is", "set"]},
                                fields=["name", "bill_no", "owner", "creation"], order_by="creation"):
            if ("Purchase Invoice", f.name) not in exclure and cle_numero_facture(f.bill_no) == n:
                return {"doctype": "Purchase Invoice", "name": f.name, "par": f.owner, "le": f.creation, "mode": None,
                        "piece": f.name}
    # La remarque structurée est la même pour une dépense payée et pour une dette.
    if cible_nom:
        for je in frappe.db.sql("""select name, owner, creation, user_remark from `tabJournal Entry`
                                   where docstatus = 1 and (cheque_no like %s or cheque_no like %s)
                                     and user_remark like %s and name != %s
                                     and posting_date >= date_sub(curdate(), interval 400 day)""",
                                (PREFIXE_CAISSE.rstrip() + "%", PREFIXE_A_PAYER.rstrip() + "%",
                                 "%Facture n°%", sauf_ecriture or ""),
                                as_dict=True):
            if ("Journal Entry", je.name) in exclure:
                continue
            fo = re.search(r"Fournisseur : (.+)", je.user_remark or "")
            nu = re.search(r"Facture n° (.+)", je.user_remark or "")
            if fo and nu and cle_nom(fo.group(1)) == cible_nom and cle_numero_facture(nu.group(1)) == n:
                return {"doctype": "Journal Entry", "name": je.name, "par": je.owner, "le": je.creation,
                        "mode": None, "piece": je.name}
    return None


# ── « Payée de la caisse de… » (24/11/2026) ─────────────────────────────────────────────────────────────────────
# Une dépense compte dans la caisse de celui qui la SAISIT ; quand un collègue a payé de SA caisse (l'un paie, l'autre
# saisit), on le dit à la saisie : la dépense part dans la caisse du payeur, qui la confirme à son comptage
# (point de contrôle « depense_collegue »). La remarque de l'écriture le garde (« Payée de la caisse de : … ») ;
# la fiche de la file aussi (`caisse_payeur`), car le comptable remplace l'écriture par un paiement.
MENTION_PAYEUR = "Payée de la caisse de : "


def caisse_de_l_utilisateur(user=None):
    user = user or frappe.session.user
    return (frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "employee_name")
            or frappe.db.get_value("User", user, "full_name"))


@frappe.whitelist()
def caisses_payeuses():
    """Les caisses qu'on peut désigner comme payeuses : les employés actifs avec un compte (la sienne d'abord)."""
    frappe.only_for(ROLES)
    from customization_app.rapport_caisse_journaliere import noms_caisses
    from customization_app.caisse_collecte import caisses_partenaires
    possibles = set(noms_caisses()) - caisses_partenaires()       # le partenaire n'a pas de caisse d'employé
    actifs = [n for n in frappe.get_all("Employee", filters={"status": "Active", "user_id": ["is", "set"]},
                                        pluck="employee_name", order_by="employee_name") if n in possibles]
    moi = caisse_de_l_utilisateur()
    return {"moi": moi, "caisses": ([moi] if moi else []) + [n for n in actifs if n != moi]}


def caisse_payeuse_valide(caisse_payeur):
    """None si c'est sa propre caisse (ou rien) ; sinon le nom, vérifié."""
    nom = (caisse_payeur or "").strip()
    if not nom or nom == caisse_de_l_utilisateur():
        return None
    if nom not in caisses_payeuses()["caisses"]:
        frappe.throw(_("« {0} » n'est pas une caisse d'employé actif.").format(nom))
    return nom


def payeur_de_remarque(remarque) -> str | None:
    """La caisse payeuse écrite dans la remarque d'une écriture de caisse. PURE."""
    m = re.search(re.escape(MENTION_PAYEUR) + r"(.+)", remarque or "")
    return m.group(1).strip() if m else None


def message_doublon(deja, fournisseur, numero) -> str:
    qui = frappe.utils.get_fullname(deja["par"]) if deja.get("par") else "?"
    quand = frappe.utils.format_datetime(deja["le"], "dd/MM/yyyy à HH:mm") if deja.get("le") else ""
    paye = (_(" — payée en {0} sur la caisse de {1}").format(deja["mode"].lower(), qui)
            if deja.get("mode") and deja["mode"] != "Pas payé" else "")
    return _("Cette facture est déjà saisie : {0} n° {1}, par {2} le {3} ({4}{5}{6}). Elle ne se saisit et ne se paie "
             "qu'une fois. Si c'est une autre facture, vérifiez son numéro.").format(
        frappe.bold(fournisseur or ""), frappe.bold(numero), qui, quand, deja["name"],
        ", " + deja["piece"] if deja.get("piece") and deja["piece"] != deja["name"] else "", paye)


def _rapprocher_fournisseur(nom, matricule=None):
    """Le fournisseur de cette facture, parmi ceux qui existent. -> dict.

    ⚠️ LE MATRICULE FISCAL TRANCHE, LE NOM SUGGÈRE. Deux fiches pour le même
    fournisseur, c'est un solde éclaté sur deux comptes auxiliaires et une TVA
    déductible qu'on ne sait plus rattacher. Le matricule identifie le
    contribuable : quand il concorde, c'est certain. Le nom, lui, s'écrit de dix
    façons — il ne donne qu'une CERTITUDE quand il est identique une fois
    normalisé, et sinon des CANDIDATS que l'utilisateur tranche.

    -> {certain: nom de la fiche ou None, motif, candidats: [...], matricule}
    """
    from difflib import SequenceMatcher

    nom = (nom or "").strip()
    cle_m = cle_matricule(matricule)
    fiches = frappe.get_all("Supplier", fields=["name", "supplier_name", "tax_id"],
                            filters={"disabled": 0}, limit_page_length=0)

    if cle_m:
        for f in fiches:
            if cle_matricule(f.tax_id) == cle_m:
                return {"certain": f.name, "motif": "matricule", "candidats": [],
                        "matricule": matricule}

    cible = cle_nom(nom)
    if not cible:
        return {"certain": None, "motif": "", "candidats": [], "matricule": matricule}

    candidats = []
    for f in fiches:
        cle_f = cle_nom(f.supplier_name or f.name)
        if not cle_f:
            continue
        if cle_f == cible:
            return {"certain": f.name, "motif": "nom", "candidats": [],
                    "matricule": matricule}
        score = SequenceMatcher(None, cible, cle_f).ratio()
        if cle_f in cible or cible in cle_f:
            score = max(score, 0.9)
        if score >= 0.7:
            candidats.append({"name": f.name, "supplier_name": f.supplier_name or f.name,
                              "tax_id": f.tax_id or "", "score": round(score, 3)})
    candidats.sort(key=lambda c: c["score"], reverse=True)
    return {"certain": None, "motif": "", "candidats": candidats[:5],
            "matricule": matricule}


@frappe.whitelist()
def fournisseurs_candidats(nom, matricule=None):
    """Le rapprochement, pour que l'écran demande à l'utilisateur en cas de doute."""
    frappe.only_for(ROLES)
    return _rapprocher_fournisseur(nom, matricule)


def _poser_matricule(supplier, matricule):
    """Complète le matricule fiscal d'une fiche qui n'en a pas. N'écrase jamais."""
    cle_m = cle_matricule(matricule)
    if not (supplier and cle_m):
        return
    actuel = frappe.db.get_value("Supplier", supplier, "tax_id")
    if not (actuel or "").strip():
        frappe.db.set_value("Supplier", supplier, "tax_id", (matricule or "").strip(),
                            update_modified=False)


def _supplier(nom, matricule=None, supplier=None, nouveau=False):
    """La fiche fournisseur de cette facture : celle choisie, celle rapprochée avec
    certitude, ou une NOUVELLE — jamais un doublon créé en silence.

    ⚠️ EN CAS DE DOUTE ON REFUSE, ON NE CRÉE PAS (décision utilisateur
    2026-08-20). Des fiches proches existent : c'est à l'utilisateur de dire si
    c'est l'une d'elles ou un fournisseur nouveau. L'écran le lui demande ; ce
    garde-fou est là pour les appels qui ne passeraient pas par lui.
    `nouveau` : l'utilisateur a répondu « ➕ Nouveau fournisseur » à cette question — on crée."""
    nom = (nom or "").strip()
    if supplier:
        if not frappe.db.exists("Supplier", supplier):
            frappe.throw(_("Le fournisseur {0} n'existe pas.").format(supplier))
        _poser_matricule(supplier, matricule)
        return supplier
    if not nom:
        return None

    r = _rapprocher_fournisseur(nom, matricule)
    if r["certain"]:
        _poser_matricule(r["certain"], matricule)
        return r["certain"]
    if r["candidats"] and not nouveau:
        frappe.throw(_("Fournisseur à confirmer : « {0} » ressemble à {1}. "
                       "Choisissez la fiche existante ou confirmez la création "
                       "d'un nouveau fournisseur.")
                     .format(nom, ", ".join(c["supplier_name"] for c in r["candidats"])))

    doc = frappe.get_doc({"doctype": "Supplier", "supplier_name": nom})
    if cle_matricule(matricule):
        doc.tax_id = (matricule or "").strip()
    doc.insert(ignore_permissions=True)
    return doc.name


def fournisseur_pour_retenue(fournisseur, matricule=None, supplier=None, nouveau=False):
    """La fiche fournisseur d'une « Dépense avec facture » qui porte une retenue. -> (fiche ou None, créée?).

    Sans fiche, le certificat de retenue ne peut pas partir (le portail TEJ exige le matricule
    fiscal) : la fiche se crée donc à l'enregistrement, comme pour une facture d'achat (demande
    utilisateur 10/12/2026), avec les MÊMES garde-fous :
    - fiche choisie à l'écran, ou rapprochée avec certitude (matricule, nom identique) : c'est elle,
      et le matricule lu complète une fiche qui n'en a pas ;
    - AUCUN MATRICULE LU : pas de fiche — elle ne servirait pas au certificat ;
    - des fiches PROCHES existent et l'employé n'a pas dit « Nouveau fournisseur » : pas de
      création (jamais de doublon en silence, 20/08/2026) — et pas de refus non plus : la retenue
      est posée, la caisse ne s'arrête pas pour une fiche (04/09/2026).
    """
    if supplier and frappe.db.exists("Supplier", supplier):
        _poser_matricule(supplier, matricule)
        return supplier, False
    nom = (fournisseur or "").strip()
    if not nom:
        return None, False
    r = _rapprocher_fournisseur(nom, matricule)
    if r["certain"]:
        _poser_matricule(r["certain"], matricule)
        return r["certain"], False
    if not cle_matricule(matricule) or (r["candidats"] and not nouveau):
        return None, False
    return _supplier(nom, matricule=matricule, nouveau=True), True


def _preparer_certificat(journal_entry, supplier):
    """La ligne du certificat de retenue de cette écriture, fournisseur rattaché : elle naît « À émettre »
    au lieu d'attendre qu'on ouvre l'écriture. Jamais bloquant — la file sait se remplir seule."""
    try:
        from bank_retenue_sync.tej import emis_journal as E

        E.preparer_ligne(journal_entry, supplier=supplier)
    except Exception:
        frappe.log_error(title="Caisse : ligne du certificat de retenue non préparée",
                         message=frappe.get_traceback())


def _paiements_normalises(montant, mode, n_cheque=None, banque=None,
                          photo_cheque=None, photo_cheque_nom=None, paiements=None,
                          dispense=False):
    """La liste normalisée des règlements d'une dépense.

    `paiements` (JSON) permet le PAIEMENT FRACTIONNÉ (plusieurs chèques, ou
    espèces + chèque — décision utilisateur 24/08) ; sans lui, l'ancien chemin
    mono-mode est reconstruit à l'identique. Valide : somme = montant, et
    chaque chèque complet (7 chiffres, banque, photo)."""
    if isinstance(paiements, str) and paiements.strip():
        paiements = json.loads(paiements)
    if not paiements:
        paiements = [{"mode": mode, "montant": montant, "n_cheque": n_cheque,
                      "banque": banque, "photo_cheque": photo_cheque,
                      "photo_cheque_nom": photo_cheque_nom}]
    lignes = []
    total = 0.0
    for p in paiements:
        m = p.get("mode")
        # « Pas payé » accepté COMME LIGNE (paiement partiel, décision 24/08) :
        # la part payée sort de la caisse, le reste part en dette.
        if m not in MODES and m != MODE_PAS_PAYE:
            frappe.throw(_("Mode de paiement inconnu : {0}.").format(m))
        mt = flt(p.get("montant"), 3)
        if mt <= 0:
            frappe.throw(_("Chaque règlement doit avoir un montant positif."))
        nc = (p.get("n_cheque") or "").strip()
        motif = motif_refus_reglement(m, nc, p.get("banque"), p.get("photo_cheque"),
                                      p.get("echeance"), dispense=dispense)
        if motif:
            frappe.throw(_(motif))
        total += mt
        banque = (p.get("banque") or "").strip()
        if m in MODES_BANQUE_A_CHOISIR:
            banque = banque_societe(banque)       # « Zitouna » / « BIAT » : la réponse, sous son nom
        lignes.append({"mode": m, "montant": mt, "n_cheque": nc,
                       "banque": banque,
                       "echeance": str(getdate(p.get("echeance"))) if p.get("echeance") else "",
                       "photo_cheque": p.get("photo_cheque"),
                       "photo_cheque_nom": p.get("photo_cheque_nom")})
    if abs(total - flt(montant, 3)) > 0.001:
        frappe.throw(_("La somme des règlements ({0}) doit égaler le montant TTC ({1}).")
                     .format(flt(total, 3), flt(montant, 3)))
    return lignes


def motif_refus_reglement(mode, numero, banque, photo, echeance=None, dispense=False):
    """Pourquoi cette ligne de règlement est refusée — "" si elle passe.

    ⚠️ FONCTION PURE (aucune base) : c'est LA règle de saisie par mode, et elle se teste.
      - Chèque : 7 chiffres + banque + photo (règles historiques) ; la banque est Zitouna ou
        BIAT — un chèque émis par la société est tiré sur l'une des deux (16/12/2026) ;
      - Virement, Carte de crédit : la banque d'où part le paiement (« Payé depuis ») est
        OBLIGATOIRE, Zitouna ou BIAT (16/12/2026) ; la référence du virement est FACULTATIVE
        (le relevé l'apporte plus tard), mais si elle est donnée elle a une forme (3 à 30
        lettres/chiffres) ;
      - Traite émise : n° de 4 à 20 chiffres, échéance et banque obligatoires.
        La dépense accepte une traite sans photo.
    """
    numero = (numero or "").strip()
    if mode == "Chèque":
        if not re.fullmatch(r"\d{7}", numero):
            return "Le numéro de chèque doit comporter exactement 7 chiffres."
        if not (banque or "").strip():
            return "Pour un chèque, la banque est obligatoire."
        if motif_banque(mode, banque):
            return motif_banque(mode, banque)
        if not photo and not dispense:
            return "Pour un chèque, la photo du chèque est obligatoire (ou le code de dispense)."
    elif mode == MODE_TRAITE:
        if not re.fullmatch(r"\d{4,20}", numero):
            return "Le numéro de traite doit comporter de 4 à 20 chiffres."
        if not echeance:
            return "Pour une traite, la date d'échéance est obligatoire."
        try:
            getdate(echeance)
        except Exception:
            return "Date d'échéance de la traite invalide."
    if mode in MODES_BANQUE_A_CHOISIR:
        if motif_banque(mode, banque):
            return motif_banque(mode, banque)
        if mode == "Virement" and numero and not re.fullmatch(r"[A-Za-z0-9/\-]{3,30}", numero):
            return "La référence du virement doit comporter de 3 à 30 lettres ou chiffres."
    return ""


_ALIAS_BIAT_AR = ("العربي الدولي", "بيات")
_ALIAS_ZITOUNA = ("ZITOUNA", "ZITTOUNA", "ZEITOUNA")
_ALIAS_ZITOUNA_AR = ("الزيتونة", "زيتونة")


def banque_societe(texte) -> str:
    """Laquelle des deux banques de la société ce texte désigne : « Zitouna », « BIAT », ou "".

    ⚠️ FONCTION PURE. Le texte peut être la réponse de la fenêtre (« BIAT »), un nom de la liste des
    banques (« Banque Zitouna »), une banque lue sur la photo d'un chèque, le nom d'un compte
    (« STE430127B - Zitouna - A&S », « BIAT - A&S ») ou d'une fiche Bank Account (« Compte BIAT -
    BIAT »). « BIAT » se cherche en MOT ENTIER ; un texte qui nomme les deux, ou aucune, rend ""."""
    import unicodedata

    brut = str(texte or "")
    plat = unicodedata.normalize("NFKD", brut).encode("ascii", "ignore").decode().upper()
    plat = " ".join(re.sub(r"[^A-Z0-9]+", " ", plat).split())
    biat = ("BIAT" in plat.split() or "BANQUE INTERNATIONALE ARABE" in plat
            or any(a in brut for a in _ALIAS_BIAT_AR))
    zitouna = any(a in plat for a in _ALIAS_ZITOUNA) or any(a in brut for a in _ALIAS_ZITOUNA_AR)
    if biat == zitouna:
        return ""
    return BANQUE_BIAT if biat else BANQUE_ZITOUNA


def choisir_comptes_banque(fiches) -> dict:
    """{« Zitouna »: compte, « BIAT »: compte} d'après les fiches Bank Account de la société
    ([{name, bank, account_name, account}]), complété par les deux constantes. FONCTION PURE.

    La banque d'une fiche se reconnaît à son champ `bank`, puis à son nom, puis à son compte. Deux
    fiches pour la même banque : celle du compte historique (la constante) l'emporte, sinon la première."""
    defaut = {BANQUE_ZITOUNA: COMPTE_ZITOUNA, BANQUE_BIAT: COMPTE_BIAT}
    trouves = {}
    for f in fiches or []:
        compte = (f.get("account") or "").strip()
        if not compte:
            continue
        banque = next((b for b in (banque_societe(f.get(c)) for c in ("bank", "account_name", "name", "account"))
                       if b), "")
        if banque and (banque not in trouves or compte == defaut[banque]):
            trouves[banque] = compte
    return dict(defaut, **trouves)


def comptes_banque_societe() -> dict:
    """{« Zitouna »: compte, « BIAT »: compte}, lus une fois par requête sur les fiches Bank Account de
    la société (`is_company_account`), repli sur les constantes si la lecture échoue."""
    cache = getattr(frappe.local, "caisse_comptes_banque", None)
    if cache is None:
        try:
            fiches = frappe.get_all("Bank Account", filters={"is_company_account": 1, "disabled": 0},
                                    fields=["name", "bank", "account_name", "account"])
        except Exception:
            fiches = []
        cache = choisir_comptes_banque(fiches)
        try:
            frappe.local.caisse_comptes_banque = cache
        except Exception:
            pass
    return cache


def compte_banque(banque) -> str | None:
    """LE compte comptable de la banque désignée (« BIAT », « Banque Zitouna », « Zitouna »…), None si
    le texte ne désigne ni Zitouna ni la BIAT. Seule porte d'entrée pour poser un règlement en banque."""
    b = banque_societe(banque)
    return comptes_banque_societe().get(b) if b else None


def est_compte_banque(compte) -> bool:
    """Ce compte est-il l'une des deux banques de la société ? Toute RELECTURE d'une écriture de caisse
    (pièce d'une ligne, montant payé, correction) passe par ici, jamais par un test « == Zitouna »."""
    if not compte:
        return False
    return compte in COMPTES_BANQUE or compte in comptes_banque_societe().values()


def banque_du_compte(compte) -> str:
    """« Zitouna » / « BIAT » d'un compte bancaire de la société, "" pour tout autre compte."""
    if not est_compte_banque(compte):
        return ""
    return next((b for b, c in comptes_banque_societe().items() if c == compte), "") or banque_societe(compte)


def motif_banque(mode, banque) -> str:
    """Pourquoi la banque de ce règlement est refusée — "" si elle va. FONCTION PURE.

      - Virement, carte de crédit, traite : « Payé depuis » est OBLIGATOIRE et vaut Zitouna ou BIAT — aucune
        valeur par défaut (c'est le défaut silencieux qui a produit l'erreur du 16/12/2026) ;
      - Chèque : c'est NOTRE chèque, tiré sur Zitouna ou sur la BIAT ; sa banque dit le compte
        (banque vide : refusée à part, cf. `motif_refus_reglement`) ;
      - Espèces : rien.
    """
    banque = (banque or "").strip()
    if mode in MODES_BANQUE_A_CHOISIR and not banque_societe(banque):
        quoi = {"Virement": "le virement", MODE_TRAITE: "la traite", "Carte de crédit": "le paiement par carte"}[mode]
        if not banque:
            return "Choisissez la banque d'où part %s : Zitouna ou BIAT." % quoi
        return "Banque « %s » inconnue : %s part de Zitouna ou de la BIAT." % (banque, quoi)
    if mode == "Chèque" and banque and not banque_societe(banque):
        return ("Un chèque émis par la société est tiré sur Zitouna ou sur la BIAT (banque choisie : %s) : "
                "corrigez la banque du chèque." % banque)
    return ""


def compte_credit(mode, banque=None):
    """Le compte crédité par un règlement de ce mode. La TRAITE n'est pas de l'argent sorti :
    elle attend sur le découvert jusqu'à son échéance (décision utilisateur 16/09/2026).
    Chèque, carte, virement : le compte de SA banque (`banque` : Zitouna ou BIAT, 16/12/2026) —
    sans banque reconnue, on REFUSE au lieu de supposer Zitouna."""
    if mode == "Espèces":
        return COMPTE_ESPECES
    if mode == MODE_TRAITE:
        return COMPTE_DECOUVERT
    if mode not in MODES_BANQUE:
        frappe.throw(_("Mode de paiement inconnu : {0}.").format(mode))
    compte = compte_banque(banque)
    if not compte:
        frappe.throw(_(motif_banque(mode, banque)
                       or "Pour un chèque, la banque est obligatoire : Zitouna ou BIAT."))
    return compte


def libelle_traite(reg):
    """La mention de remarque qui porte une traite émise — n°, banque, MONTANT et échéance.

    Le montant y figure exprès : une écriture peut porter deux traites (ou une traite et une
    part « pas payé », toutes deux sur le découvert), et c'est lui qui rattache chaque ligne
    de crédit à SA traite (cf. `parser_traites` / rapport de caisse).
    """
    texte = "%s %s" % (MARQUEUR_TRAITE, reg["n_cheque"])
    if reg.get("banque"):
        texte += " - Bq %s" % reg["banque"]
    texte += " - %.3f DT - échéance %s" % (round(float(reg["montant"] or 0), 3),
                                          reg.get("echeance") or "")
    return texte


_RX_TRAITE = re.compile(
    r"Traite N°\s*(?P<numero>\d{4,20})(?:\s*-\s*Bq\s*(?P<banque>[^-\n]+?))?"
    r"\s*-\s*(?P<montant>[0-9]+(?:[.,][0-9]+)?)\s*DT\s*-\s*échéance\s*(?P<echeance>\d{4}-\d{2}-\d{2})")


def parser_traites(remarque, banque_emission=False):
    """Les traites que porte une remarque d'écriture -> [{numero, banque, montant, echeance}].
    Par défaut, relit la mention brute. Pour le rapport, seule une réponse
    « Payé depuis » sur la ligne suivante change la banque historique Zitouna.
    L'ancienne banque facultative pouvait venir de la photo de la traite.
    """
    out = []
    for m in _RX_TRAITE.finditer(remarque or ""):
        banque = (m.group("banque") or "").strip()
        if banque_emission and (banque not in BANQUES_SOCIETE or not remarque.startswith(
                "\n" + MENTION_BANQUE + banque, m.end())):
            banque = BANQUE_ZITOUNA
        out.append({"numero": m.group("numero"), "banque": banque,
                    "montant": round(float(m.group("montant").replace(",", ".")), 3),
                    "echeance": m.group("echeance")})
    return out


def _lignes_credit(regs):
    """Les lignes CRÉDITÉES de l'écriture : une par règlement PAYÉ, chacune sur le compte de SA banque
    (un fractionné virement BIAT + chèque Zitouna donne deux lignes sur deux comptes)."""
    return [{"account": compte_credit(p["mode"], p.get("banque")),
             "credit_in_account_currency": p["montant"], "cost_center": CC}
            for p in regs if p["mode"] != MODE_PAS_PAYE]


def _partage_paiements(regs):
    """(lignes payées, total non payé) d'une liste de règlements."""
    paid = [p for p in regs if p["mode"] != MODE_PAS_PAYE]
    unpaid = flt(sum(p["montant"] for p in regs if p["mode"] == MODE_PAS_PAYE), 3)
    return paid, unpaid


def _remarques_paiements(remarques, regs):
    """Complète les remarques avec chaque chèque (convention « Chq N° » lue par
    l'identification bancaire) et la mention carte.

    Virement, carte et traite : la banque répondue suit, sur sa PROPRE ligne (« Payé depuis : BIAT ») —
    les lignes « Réglé par … » que lit bank_retenue_sync ne changent pas d'un caractère."""
    for p in regs:
        if p["mode"] == "Chèque":
            remarques.append("Chq N° %s - Bq %s" % (p["n_cheque"], p["banque"]))
        elif p["mode"] == "Carte de crédit":
            remarques.append(_("Réglé par carte bancaire"))
        elif p["mode"] == "Virement":
            # « Réf de paiement : » est la forme que bank_retenue_sync lit pour marquer une
            # référence bancaire déjà consommée par une écriture.
            remarques.append(_("Réglé par virement") + (
                " | Réf de paiement : %s" % p["n_cheque"] if p.get("n_cheque") else ""))
        elif p["mode"] == MODE_TRAITE:
            remarques.append(libelle_traite(p))
        if p["mode"] in MODES_BANQUE_A_CHOISIR and p.get("banque"):
            remarques.append(MENTION_BANQUE + p["banque"])
    return remarques


_RX_PIECE_BANQUE = re.compile(
    r"Chq N° (?P<cheque>\d+)"
    r"|Réglé par carte bancaire"
    r"|Réglé par virement(?: \| Réf de paiement : (?P<virement>[A-Za-z0-9/\-]+))?")


def pieces_bancaires(remarque):
    """Les règlements PASSÉS PAR LA BANQUE qu'écrit `_remarques_paiements`, dans leur
    ordre -> [(mode, numéro)]. Fonction pure : c'est aussi l'ordre des lignes créditées
    sur la banque (`_lignes_credit`), d'où l'appariement ligne à ligne."""
    out = []
    for m in _RX_PIECE_BANQUE.finditer(remarque or ""):
        if m.group("cheque"):
            out.append(("Chèque", m.group("cheque")))
        elif m.group(0).startswith("Réglé par carte"):
            out.append(("Carte de crédit", None))
        else:
            out.append(("Virement", m.group("virement")))
    return out


def piece_de_ligne(compte, montant, banque, traites):
    """(mode, numéro) du règlement porté par une ligne créditée de l'écriture de caisse.
    `banque` / `traites` sont CONSOMMÉS (une pièce ne sert qu'à une ligne). Une ligne sur Zitouna
    OU sur la BIAT prend la pièce suivante : les lignes bancaires suivent l'ordre des règlements."""
    if est_compte_banque(compte) and banque:
        return banque.pop(0)
    if compte == COMPTE_DECOUVERT:
        t = next((t for t in traites if abs(t["montant"] - flt(montant, 3)) < 0.0005), None)
        if t:
            traites.remove(t)
            return (None, t["numero"])
    return (None, None)


def _attacher_cheques(regs, je_nom, dispense=False):
    """Attache la photo de chaque chèque (ou traite) à l'écriture ; trace la dispense."""
    for p in regs:
        if p.get("photo_cheque"):
            prefixe = "traite" if p["mode"] == MODE_TRAITE else "cheque"
            _attacher(p["photo_cheque"],
                      p.get("photo_cheque_nom") or f"{prefixe}-{p['n_cheque']}.jpg",
                      "Journal Entry", je_nom)
    if dispense and any(p["mode"] in ("Chèque", MODE_TRAITE) and not p.get("photo_cheque")
                        for p in regs):
        from customization_app import caisse_pieces

        caisse_pieces.tracer_dispense("Journal Entry", je_nom)


def _avertissements_pieces(regs):
    """Lecture OpenAI des photos de chèques / traites (après commit) -> avertissements."""
    from customization_app import caisse_pieces

    return caisse_pieces.avertissements([
        {"mode": p["mode"], "numero": p.get("n_cheque"), "montant": p["montant"],
         "photo": p.get("photo_cheque")} for p in regs])


def _ordres_traites(regs, je, description, fournisseur=None):
    """Un ordre de paiement bank_retenue_sync PAR TRAITE émise : c'est lui qui porte
    l'attente jusqu'à l'échéance sur la banque choisie pour cette ligne.

    Ne lève JAMAIS : sans bank_retenue_sync (ou si l'ordre échoue), l'écriture et sa remarque
    restent la mémoire de la traite. Pour une facture déjà saisie, l'appelant exige l'ordre.
    """
    faits = []
    for p in regs:
        if p["mode"] != MODE_TRAITE:
            continue
        try:
            from bank_retenue_sync.expenses import ordres

            o = ordres.creer_ordre(
                libelle=("%s — %s" % (libelle_traite(p), description))[:140],
                montant=p["montant"], date_prevue=p["echeance"], journal_entry=je.name,
                type_depense=MODE_TRAITE, beneficiaire=(fournisseur or "").strip() or None,
                compte_banque=compte_banque(p["banque"]), source_regle=SOURCE_ORDRE_TRAITE,
                periode="%s|%s" % (je.name, p["n_cheque"]))
            if o:
                faits.append(o.name)
        except Exception:
            frappe.log_error(title="Caisse : ordre de paiement de traite non créé",
                             message=frappe.get_traceback())
    return faits


def _mode_global(regs):
    """Le mode affiché sur la fiche : le mode unique, sinon « Mixte »."""
    modes = {p["mode"] for p in regs}
    if not modes:
        return MODE_PAS_PAYE
    return regs[0]["mode"] if len(modes) == 1 else "Mixte"


@frappe.whitelist()
def proposition_retenue(type_depense=None, montant=0, timbre=0, fournisseur=None,
                        supplier=None, paye=None, retenue=None, matricule=None, nouveau_fournisseur=0):
    """Ce que la fenêtre doit pré-remplir : la retenue, le net, et ce qui manque pour le
    certificat. N'écrit rien.

    ⚠️ ON POSE LA RETENUE MÊME SANS MATRICULE, ET ON LE DIT (décision utilisateur 04/09/2026).
    Bloquer la saisie sur une fiche fournisseur incomplète arrêterait la caisse pour une raison
    administrative ; taire le problème laisserait une retenue qu'on ne pourrait jamais déclarer.
    Le certificat part par la file, une fois la fiche complétée.

    La fiche manquante se crée à l'enregistrement (facture d'achat ; dépense avec facture dont le
    matricule est lu, 10/12/2026) : `infos` le dit, `avertissements` dit ce qui l'empêcherait.
    """
    frappe.only_for(ROLES)
    montant = flt(montant, 3)
    # Le montant PAYÉ (chèque / virement) prime : c'est ce que la banque verra. À défaut, la
    # retenue corrigée à la main ; à défaut, la proposition de la règle (30/10/2026).
    ctrl = _controle_retenue(type_depense, montant, retenue=retenue, paye=paye,
                             timbre=flt(timbre, 3))
    retenue = ctrl["retenue"]
    out = {"retenue": retenue, "net": ctrl["net"], "origine": ctrl["origine"],
           "assujettie": ctrl["assujettie"], "alerte_sans_retenue": ctrl["alerte_sans_retenue"],
           "compte": _compte_retenue(), "avertissements": list(ctrl["avertissements"]),
           "infos": [], "supplier": supplier or None}
    if retenue <= 0:
        return out

    nom = (fournisseur or "").strip()
    mf = (matricule or "").strip() if cle_matricule(matricule) else ""
    if not out["supplier"] and nom:
        r = _rapprocher_fournisseur(nom, mf or None)
        out["supplier"] = r.get("certain")
        out["fournisseur_candidats"] = r.get("candidats") or []
    if not out["supplier"]:
        candidats = out.get("fournisseur_candidats") or []
        if nom and candidats and not cint(nouveau_fournisseur):
            out["avertissements"].append(
                _("« {0} » ressemble à une fiche fournisseur existante ({1}) : choisissez-la, ou "
                  "confirmez un nouveau fournisseur — sinon le certificat de retenue ne pourra pas partir.")
                .format(nom, ", ".join(c["supplier_name"] for c in candidats[:3])))
            return out
        if nom and (mf or type_depense == "Facture d'achat"):
            out["fiche_a_creer"] = True
            out["infos"].append(
                _("La fiche fournisseur « {0} » sera créée à l'enregistrement, avec le matricule {1}.")
                .format(nom, mf) if mf else
                _("La fiche fournisseur « {0} » sera créée à l'enregistrement.").format(nom))
            if not mf:
                out["avertissements"].append(
                    _("Matricule fiscal non lu sur la facture : complétez-le sur la fiche « {0} », "
                      "sinon le certificat de retenue ne pourra pas partir.").format(nom))
            return out
        out["avertissements"].append(
            _("Aucune fiche fournisseur ne correspond à « {0} » : la retenue sera bien posée, "
              "mais le certificat ne pourra pas être émis tant que le fournisseur n'existe pas.")
            .format(nom or "?")
            + ((" " + _("Le matricule fiscal n'a pas été lu sur la facture : la fiche ne peut pas "
                        "être créée sans lui.")) if nom else ""))
        return out

    mat = frappe.db.get_value("Supplier", out["supplier"], "tax_id")
    out["matricule"] = mat or ""
    if not (mat or "").strip():
        if mf:
            out["matricule"] = mf
            out["infos"].append(_("Le matricule {0} lu sur la facture sera ajouté à la fiche {1}.")
                                .format(mf, out["supplier"]))
        else:
            out["avertissements"].append(
                _("Le fournisseur {0} n'a pas de matricule fiscal : la retenue sera posée, mais le "
                  "certificat TEJ ne pourra pas être émis avant que sa fiche soit complétée.")
                .format(out["supplier"]))
    return out


class _Reprise(dict):
    """Seuls Corriger et Refaire ont déjà contrôlé les doublons avant de toucher à l’original."""


@frappe.whitelist()
def creer(type_depense, montant, mode, compte=None, description=None, fournisseur=None,
          tva=0, taux_tva=0, numero_facture=None, date_facture=None,
          n_cheque=None, banque=None, photo_facture=None, photo_facture_nom=None,
          photo_cheque=None, photo_cheque_nom=None, coins_facture=None,
          supplier=None, matricule=None, paiements=None, est_bl=0, numero_bl=None,
          retenue=None, code_sans_photo=None, montant_paye=None, timbre=0,
          sans_retenue_confirme=0, reprise=None, articles_stock=None, caisse_payeur=None,
          bls_couverts=None, bls_cites=None, confirme_ecarts=0, lignes_lues=None,
          nouveau_fournisseur=0, confirmation_doublon=None):
    """Crée la dépense selon son type (voir l'en-tête du module). Retourne les noms
    des pièces créées (écriture et/ou fiche de la file des factures d'achat).

    `nouveau_fournisseur` : à « Quel fournisseur ? », l'employé a répondu « ➕ Nouveau fournisseur » —
    la fiche se crée malgré les fiches proches. Une « Dépense avec facture » qui porte une retenue
    crée elle aussi sa fiche fournisseur (cf. `fournisseur_pour_retenue`, 10/12/2026).

    `bls_couverts` (« Dépense avec facture » seulement, 25/11/2026) : les fiches des BL DÉJÀ REÇUS que la facture
    couvre (cochées à l'écran). Aucun rachat : chaque réception est soldée contre le compte de charge, sa fiche passe
    « Saisie » (caisse_bl). `bls_cites` : les BL lus sur la facture (contrôle des montants) ; `confirme_ecarts` :
    l'employé a confirmé un écart de montant entre la facture et la fiche d'un BL coché. `lignes_lues` : toutes les
    lignes lues sur la facture (« En partie achat ») — la mémoire des articles apprend des BL couverts
    (correspondance_articles) ; sans elles, une tâche de fond les relit sur le scan.

    `articles_stock` (« Dépense avec facture » seulement, décision utilisateur 10/11/2026) : les
    articles de la pièce qui partent EN STOCK, [{item_code, qty, rate}]. Leur part devient une
    avance sur une commande d'achat créée dans la foulée ; le reste est la dépense. Voir
    caisse_stock_partiel.

    `montant_paye` : ce que porte le chèque ou l'ordre de virement (mono-mode, types facturés).
    Quand il est là, la retenue en découle (TTC − payé) — c'est le montant que la banque
    débitera, donc celui que l'identification bancaire retrouvera (30/10/2026).
    `sans_retenue_confirme` : l'opérateur a confirmé qu'une dépense assujettie part sans
    retenue (fournisseur non assujetti). Sans cette confirmation, on refuse, et on le dit.
    `reprise` (interne, cf. `corriger`) : {origine, fiche, depense, dispense} — l'écriture
    remplace `origine` ; la fiche de la file / la dépense à payer existante est MISE À JOUR au
    lieu d'être recréée, et la dispense de photo de chèque d'origine est reconduite.
    `reprise.defait` (cf. caisse_defaire.refaire, 28/11/2026) : TOUT ce que la saisie d'origine avait créé est déjà
    défait (fiches, part stock, BL rouverts) — c'est une saisie neuve, part stock et BL compris, qui garde seulement
    la mention « Corrige l'écriture » et ne redemande pas l'accord préalable. `reprise.par` : qui l'a refaite."""
    frappe.only_for(ROLES)
    montant = flt(montant, 3)
    tva = flt(tva, 3)
    description = (description or "").strip()
    # Le cadrage validé à l'écran (4 coins, pixels pleine taille) — voir
    # `detecter_contour` : quand il est là, il fait foi sur la détection.
    if isinstance(coins_facture, str) and coins_facture.strip():
        coins_facture = json.loads(coins_facture)
    if not coins_facture:
        coins_facture = None
    if type_depense not in TYPES:
        frappe.throw(_("Type de dépense inconnu : {0}.").format(type_depense))
    if mode == MODE_PAS_PAYE and type_depense == "Dépense non facturée":
        frappe.throw(_("« Pas payé » est réservé aux dépenses facturées."))
    if mode not in MODES and mode != MODE_PAS_PAYE:
        frappe.throw(_("Mode de paiement inconnu : {0}.").format(mode))
    if montant <= 0:
        frappe.throw(_("Le montant doit être positif."))
    if not description:
        frappe.throw(_("La description est obligatoire."))
    if type_depense != "Dépense non facturée" and not photo_facture:
        frappe.throw(_("Pour « {0} », la photo de la facture est obligatoire.")
                     .format(type_depense))
    if type_depense == "Facture d'achat" and not (fournisseur or "").strip():
        frappe.throw(_("Pour une facture d'achat, le fournisseur est obligatoire."))
    if tva < 0 or tva >= montant:
        frappe.throw(_("La TVA ({0}) doit rester inférieure au montant TTC ({1}).")
                     .format(tva, montant))
    if reprise is None:
        from customization_app import caisse_doublon_facture

        caisse_doublon_facture.verifier(type_depense, montant, numero_facture, date_facture,
                                         fournisseur, supplier, matricule, confirmation_doublon)
        reprise = {}
    elif not isinstance(reprise, _Reprise):
        # Un dictionnaire fourni par le navigateur ne peut pas exclure des pièces.
        frappe.throw(_("Pour remplacer une dépense, utilisez « Corriger » ou « Refaire »."))

    # RETENUE À LA SOURCE ACHAT (décision utilisateur 04/09/2026). Elle n'est pas un moyen de
    # paiement : c'est la part que l'on NE verse PAS au fournisseur et qui reste due au Trésor.
    # Les règlements doivent donc couvrir le TTC MOINS la retenue, pas le TTC.
    #
    # ⚠️ LE MONTANT SEUL NE DÉCLENCHE RIEN. Trois des quatre écritures de plus de 1 000 DT
    # passées en caisse depuis le 01/09 sont des primes de salariés : y retenir 1 % serait faux.
    # C'est `retenue_depense.assujettie` qui tranche, sur le TYPE autant que sur le montant.
    #
    # Le montant PAYÉ prime (30/10/2026) : il n'a de sens qu'en mono-mode chèque / virement sur
    # un type facturé — en fractionné, chaque ligne porte déjà son montant.
    paye = None
    if (montant_paye not in (None, "") and not (isinstance(paiements, str) and paiements.strip())
            and type_depense in TYPES_PAIEMENT_NET and mode in MODES_PAIEMENT_NET):
        paye = flt(montant_paye, 3)
        if paye <= 0 or paye > montant:
            frappe.throw(_("Le montant payé ({0}) doit être positif et au plus égal au TTC ({1}).")
                         .format(paye, montant))
    ctrl = _controle_retenue(type_depense, montant,
                             retenue=retenue if retenue not in (None, "") else None,
                             paye=paye, timbre=flt(timbre, 3))
    retenue = flt(ctrl["retenue"], 3)
    if retenue < 0 or retenue >= montant:
        frappe.throw(_("La retenue ({0}) doit rester inférieure au montant TTC ({1}).")
                     .format(retenue, montant))
    # Garde-fou (décision utilisateur 30/10/2026) : une dépense assujettie sans retenue n'est
    # enregistrée qu'avec la confirmation explicite de l'opérateur — jamais en silence.
    if ctrl["alerte_sans_retenue"] and not cint(sans_retenue_confirme):
        frappe.throw(_("Cette dépense de {0} TTC est au-dessus du seuil de retenue à la source "
                       "et part sans retenue. Saisissez le montant réellement payé (chèque / "
                       "virement) ou confirmez que le fournisseur n'est pas assujetti.")
                     .format(montant))
    a_regler = flt(montant - retenue, 3)
    # FICHE FOURNISSEUR D'UNE DÉPENSE AVEC RETENUE (demande utilisateur 10/12/2026) : sans elle, le
    # certificat restait « Incomplet » jusqu'à ce que quelqu'un crée la fiche à la main.
    fournisseur_cree = None
    if type_depense == "Dépense avec facture" and retenue > 0:
        supplier, cree = fournisseur_pour_retenue(fournisseur, matricule, supplier,
                                                  nouveau=cint(nouveau_fournisseur))
        fournisseur_cree = supplier if cree else None
    # Les règlements (mono-mode ou fractionnés). Une ligne « Pas payé » dans le
    # fractionné = paiement PARTIEL : la part payée sort de la caisse, le reste
    # part en dette (découvert pour une dépense, Créditeurs différés pour une
    # facture d'achat).
    from customization_app import caisse_pieces

    dispense = caisse_pieces.dispense_photo(code_sans_photo) or bool(reprise.get("dispense"))
    if mode == MODE_PAS_PAYE:
        regs, paid, unpaid = [], [], a_regler
    else:
        regs = _paiements_normalises(a_regler, mode, n_cheque, banque,
                                     photo_cheque, photo_cheque_nom, paiements,
                                     dispense=dispense)
        paid, unpaid = _partage_paiements(regs)
    if unpaid > 0 and type_depense == "Dépense non facturée":
        frappe.throw(_("« Pas payé » est réservé aux dépenses facturées."))
    # ACCORD PRÉALABLE (24/11/2026) : au-delà du seuil de Config Caisse, la part ESPÈCES attend l'accord d'un
    # responsable ; sans accord, refus (AccordDepenseRequis) et la page propose de le demander. Pas pour une correction.
    accord = None
    if not reprise:
        from customization_app import caisse_accord
        accord = caisse_accord.exiger(sum(flt(p["montant"]) for p in paid if p["mode"] == "Espèces"))

    remarques = [description, _("Type : {0}").format(type_depense)]
    if fournisseur:
        remarques.append(_("Fournisseur : {0}").format(fournisseur.strip()))
    if numero_facture:
        remarques.append(_("Facture n° {0}").format(numero_facture))
    if cint(est_bl) and (numero_bl or "").strip():
        remarques.append(_("BL n° {0}").format((numero_bl or "").strip()))
    if retenue > 0:
        # ⚠️ C'EST CETTE MENTION QUE LA FILE DES CERTIFICATS LIT. Sans champ dédié sur l'écriture,
        # la remarque est la seule mémoire de la retenue et de sa base — comme la convention
        # « Chq N° » que l'identification bancaire lit déjà.
        remarques.append(_("Retenue à la source achat : {0} sur {1} TTC")
                         .format(retenue, montant))
        if paye is not None:
            remarques.append(_("Retenue déduite du montant payé ({0})").format(paye))
    elif ctrl["alerte_sans_retenue"]:
        # La trace de la décision : qui a dit « pas de retenue » sur une dépense assujettie.
        remarques.append(_("Sans retenue à la source : fournisseur non assujetti, confirmé par {0}")
                         .format(frappe.session.user))
    _remarques_paiements(remarques, paid)
    if unpaid > 0 and paid:
        remarques.append(_("Reste à payer : {0}").format(unpaid))
    if reprise.get("origine"):
        remarques.append(_("Corrige l'écriture {0}").format(reprise["origine"]))
    if reprise.get("par"):
        remarques.append(_("Saisie refaite par {0}").format(reprise["par"]))
    payeur = caisse_payeuse_valide(caisse_payeur)
    if payeur:
        # C'EST CETTE MENTION QUE LE RAPPORT DE CAISSE LIT (rapport_caisse_journaliere._depenses_caisse).
        remarques.append(MENTION_PAYEUR + payeur)
    remarques.append(_("Saisie caisse par {0}").format(frappe.session.user))

    # PART MISE EN STOCK (10/11/2026) : la dépense reste ENTIÈRE (tout le HT, toute la TVA, un seul
    # paiement) ; la commande d'achat sans TVA et son avance financée par le compte de charge se
    # créent après la fiche de dépense (caisse_stock_partiel).
    stock = None
    if type_depense == "Dépense avec facture" and articles_stock:
        from customization_app import caisse_stock_partiel as S
        if reprise and not reprise.get("defait"):
            frappe.throw(_("Une dépense avec part en stock ne se corrige pas ici : utilisez « 🔁 Refaire » "
                           "(la saisie est défaite puis refaite)."))
        stock = S.preparer(articles_stock, montant, tva)
        if stock:
            remarques.append(S.remarque(stock, len(stock["lignes"])))

    # BL DÉJÀ REÇUS que la facture couvre (25/11/2026) : contrôlés SOUS VERROU avant toute écriture ; soldés après la
    # fiche de dépense (caisse_bl.couvrir_par_depense), dans cette même transaction.
    from customization_app import caisse_bl as B
    bls = []
    # « FACTURE D'ACHAT » qui couvre des BL (26/11/2026, caisse_facture_bl) : les BL cochés seront FACTURÉS depuis leur
    # réception, les lignes jamais reçues (`articles_stock`) reçues ici, et la facture d'achat préparée en brouillon —
    # après la fiche de la facture, dans cette même transaction.
    achat_bls = B._liste(bls_couverts) if type_depense == "Facture d'achat" else []
    achat_lignes = B._liste(articles_stock) if type_depense == "Facture d'achat" else []
    if achat_bls or achat_lignes:
        if reprise and not reprise.get("defait"):
            frappe.throw(_("Une facture d'achat qui couvre des BL ne se corrige pas ici : utilisez « 🔁 Refaire »."))
        if cint(est_bl):
            frappe.throw(_("Cette pièce est un BL : un BL ne couvre pas d'autres BL, seule une facture le peut."))
    if B._liste(bls_couverts) and type_depense != "Facture d'achat":
        if type_depense != "Dépense avec facture":
            frappe.throw(_("Seule une pièce facturée (« Dépense avec facture », « Facture d'achat ») peut couvrir des BL déjà reçus."))
        if reprise and not reprise.get("defait"):
            frappe.throw(_("Une dépense qui couvre des BL ne se corrige pas ici : utilisez « 🔁 Refaire »."))
        if cint(est_bl):
            frappe.throw(_("Cette pièce est un BL : un BL ne couvre pas d'autres BL, seule une facture le peut."))
        connu = (supplier if supplier and frappe.db.exists("Supplier", supplier)
                 else _rapprocher_fournisseur(fournisseur, matricule).get("certain"))
        bls = B.valider(bls_couverts, connu, stock["lignes"] if stock else [], stock["stock_ht"] if stock else 0,
                        round(montant - tva, 3), confirme_ecarts=confirme_ecarts, cites=bls_cites)
        if bls:
            supplier = connu
            remarques.append(B.remarque_bls(bls))

    je = None
    if type_depense == "Facture d'achat":
        supplier = _supplier(fournisseur, matricule=matricule, supplier=supplier,
                             nouveau=cint(nouveau_fournisseur))
        paid_total = flt(sum(p["montant"] for p in paid), 3)
        if paid:
            # Le paiement va au FOURNISSEUR (Créditeurs) : la facture saisie plus
            # tard le soldera — jamais de charge ici, elle naîtra avec la facture.
            # Avec une part « Pas payé », l'avance ne couvre QUE la part payée :
            # le reste de la dette naîtra avec la facture.
            credits = _lignes_credit(paid)
            if retenue > 0:
                credits.append({"account": _compte_retenue(),
                                "credit_in_account_currency": retenue, "cost_center": CC})
            je = _ecriture(credits + [
                {"account": COMPTE_CREDITEURS, "party_type": "Supplier",
                 "party": supplier,
                 "debit_in_account_currency": flt(paid_total + retenue, 3),
                 "cost_center": CC},
            ], description, remarques)
        valeurs_fiche = {
            "fournisseur": (fournisseur or "").strip(),
            "supplier": supplier,
            "montant": montant,
            "numero_facture": (numero_facture or "").strip(),
            "date_facture": date_facture or None,
            "est_bl": cint(est_bl),
            "numero_bl": (numero_bl or "").strip(),
            "mode_paiement": _mode_global(regs) if unpaid == 0 else
                             ("Pas payé" if not paid else "Mixte"),
            "journal_entry": je.name if je else None,
            "description": description,
            # Clé UNIQUE en base : deux saisies de la même facture à la même seconde — la seconde échoue, et son
            # écriture de caisse avec elle (même transaction).
            "cle_facture": cle_facture(supplier, numero_facture),
            "caisse_payeur": payeur,
        }
        if reprise.get("fiche"):
            # Correction : la fiche garde son nom, ses commentaires et son scan ; seule
            # l'écriture qu'elle désigne change.
            fiche = frappe.get_doc("Facture Achat a Saisir", reprise["fiche"])
            fiche.update(dict(valeurs_fiche, journal_entries="", payment_entry="",
                              payment_entries=""))
            fiche.flags.ignore_permissions = True
            fiche.save()
        else:
            fiche = frappe.get_doc(dict(valeurs_fiche, doctype="Facture Achat a Saisir",
                                        saisi_par=frappe.session.user))
            try:
                fiche.insert(ignore_permissions=True)
            except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
                deja = facture_deja_saisie(numero_facture, supplier=supplier, fournisseur=fournisseur)
                frappe.throw(message_doublon(deja, fournisseur, numero_facture) if deja else
                             _("Cette facture vient d'être saisie par quelqu'un d'autre."), title=_("Facture déjà saisie"))
            _attacher_scan(photo_facture, "facture-%s" % fiche.name,
                           "Facture Achat a Saisir", fiche.name, coins=coins_facture)
        if je:
            _attacher_scan(photo_facture, "facture-%s" % fiche.name,
                           "Journal Entry", je.name, coins=coins_facture)
        resultat = {"name": je.name if je else None, "fiche": fiche.name}
        if achat_bls or achat_lignes:
            from customization_app import caisse_facture_bl as FB
            achat = FB.traiter(fiche.name, supplier, achat_bls, achat_lignes, {
                "fournisseur": fournisseur, "numero_facture": numero_facture, "date_facture": date_facture,
                "montant": montant, "tva": tva, "taux_tva": taux_tva, "timbre": flt(timbre, 3),
                "description": description, "photo": photo_facture, "coins": coins_facture,
                "cites": B._liste(bls_cites), "mode": valeurs_fiche["mode_paiement"],
            })
            resultat["achat"] = achat
            # La mémoire des articles : l'article choisi pour chaque ligne reçue ici, et ce que les BL facturés
            # apprennent (leurs lignes ↔ leur réception). Jamais bloquant.
            from customization_app import correspondance_articles as CA
            resultat["appris"] = CA.apprendre_de_la_saisie(supplier, achat_lignes, B._liste(lignes_lues),
                                                           achat.get("bls_factures"), fiche.name)
        elif not cint(est_bl) and not reprise and B._liste(bls_cites):
            # Enregistrée SANS ses BL (lignes illisibles à la caisse, bouton « Sans les BL ») : le comptable est prévenu
            # sur la fiche — s'il saisit la facture sans « Rattacher des BL », un BL déjà reçu entrerait en stock 2 fois.
            numeros = ", ".join(str((c or {}).get("numero") or "?") for c in B._liste(bls_cites) if isinstance(c, dict))
            if numeros:
                fiche.add_comment("Comment", _("⚠ Cette facture cite des BL ({0}) et a été enregistrée à la caisse sans eux. "
                                               "Avant de la saisir : « Rattacher des BL » — sinon les articles d'un BL déjà "
                                               "reçu entreraient en stock une 2e fois.").format(numeros))
                resultat["bls_a_rattacher"] = numeros
    else:
        compte = (compte or "").strip()
        if not compte:
            if type_depense == "Dépense avec facture":
                # Jamais de repli silencieux ici : le compte vient de la
                # classification (ou d'un choix explicite de l'employé).
                frappe.throw(_("Choisissez le compte de charge — le bouton "
                               "« Analyser la facture » le propose."))
            compte = COMPTE_DEPENSE_DEFAUT
        meta = frappe.db.get_value("Account", compte, ["root_type", "is_group"], as_dict=True)
        if not meta or meta.is_group or meta.root_type != "Expense":
            frappe.throw(_("{0} n'est pas un compte de charge utilisable.").format(compte))
        # Crédits : la part payée sort de la caisse/banque ; la part « pas
        # payé » est portée par le DÉCOUVERT (la dette reste visible jusqu'au
        # règlement par `solder_depense`).
        lignes = _lignes_credit(paid)
        if retenue > 0:
            # La retenue n'est versée à personne : elle reste due au Trésor, et c'est nous qui
            # la déclarerons. Elle vient donc en CRÉDIT à côté du paiement, jamais en charge.
            lignes.append({"account": _compte_retenue(),
                           "credit_in_account_currency": retenue, "cost_center": CC})
        if unpaid > 0:
            lignes.append({"account": COMPTE_DECOUVERT,
                           "credit_in_account_currency": unpaid, "cost_center": CC})
        if type_depense == "Dépense avec facture" and tva > 0:
            # Règle utilisateur (19/08) : la TVA va sur le compte de son taux — 7 % sur
            # « TVA 7% », TOUT AUTRE taux (19, 13, inconnu, mixte) sur « TVA 19% ».
            # Le TIMBRE FISCAL et toute autre charge hors TVA restent dans le compte de
            # charges indirectes classé : Dr charge = TTC − TVA, jamais TTC − TVA − timbre.
            compte_tva = COMPTE_TVA_7 if flt(taux_tva) == 7 else COMPTE_TVA_19
            lignes.append({"account": compte_tva, "debit_in_account_currency": tva,
                           "cost_center": CC})
            lignes.append({"account": compte,
                           "debit_in_account_currency": round(montant - tva, 3),
                           "cost_center": CC})
        else:
            lignes.append({"account": compte, "debit_in_account_currency": montant,
                           "cost_center": CC})
        # Sans aucune part payée, l'écriture ne touche pas la caisse : préfixe
        # « à payer » → invisible du rapport jusqu'au règlement.
        je = _ecriture(lignes, description, remarques,
                       prefixe=PREFIXE_A_PAYER if not paid else None)
        if photo_facture:
            _attacher_scan(photo_facture, "facture-%s" % je.name,
                           "Journal Entry", je.name, coins=coins_facture)
        resultat = {"name": je.name, "fiche": None}
        # Une fiche naît s'il reste à payer OU si le justificatif est un BL —
        # même payée intégralement (décision utilisateur 24/08) : c'est elle qui
        # rend les dépenses sur BL LISTABLES (la dépense payée cash n'a sinon
        # qu'une écriture, invisible des listes).
        if unpaid > 0 or (cint(est_bl) and type_depense == "Dépense avec facture") \
                or reprise.get("depense") or stock or bls:
            paye = unpaid <= 0
            valeurs_depense = {
                "statut": "Payée" if paye else "À payer",
                "description": description,
                "montant": montant if paye else unpaid,
                "tva": tva if not paid else 0,
                "taux_tva": flt(taux_tva),
                "compte_charge": compte,
                "fournisseur": (fournisseur or "").strip(),
                "numero_facture": (numero_facture or "").strip(),
                "date_facture": date_facture or None,
                "est_bl": cint(est_bl),
                "numero_bl": (numero_bl or "").strip(),
                "journal_entry": je.name,
                "reglement_journal_entry": je.name if paye else None,
                "date_reglement": nowdate() if paye else None,
            }
            if reprise.get("depense"):
                fiche = frappe.get_doc("Depense A Payer", reprise["depense"])
                fiche.update(valeurs_depense)
                fiche.flags.ignore_permissions = True
                fiche.save()
            else:
                fiche = frappe.get_doc(dict(valeurs_depense, doctype="Depense A Payer",
                                            saisi_par=frappe.session.user))
                fiche.insert(ignore_permissions=True)
                _attacher_scan(photo_facture, "facture-%s" % fiche.name,
                               "Depense A Payer", fiche.name, coins=coins_facture)
            resultat = {"name": je.name, "fiche": fiche.name,
                        "a_payer": not paye, "reste": unpaid if not paye else 0}
            if stock:
                part = S.creer_part_stock(stock, {
                    "fournisseur": fournisseur, "matricule": matricule, "supplier": supplier,
                    "description": description, "remarques": [description, _("Type : {0}").format(type_depense)],
                    "compte": compte, "est_bl": cint(est_bl),
                    "numero_facture": numero_facture, "date_facture": date_facture,
                    "numero_bl": numero_bl, "photo": photo_facture, "coins": coins_facture,
                    "depense": fiche.name,
                })
                frappe.db.set_value("Depense A Payer", fiche.name, {
                    "purchase_order": part["purchase_order"], "fiche_achat": part["fiche_achat"],
                    "part_stock_ht": stock["stock_ht"], "part_stock_tva": 0,
                    "articles_stock": json.dumps(stock["lignes"], ensure_ascii=False),
                }, update_modified=False)
                resultat.update(part)
                resultat["part_stock"] = stock["stock_ht"]
            if bls:
                resultat["bls_soldes"] = B.couvrir_par_depense(bls, {
                    "compte": compte, "numero_facture": numero_facture, "depense": fiche.name,
                    "fournisseur": fournisseur, "photo": photo_facture, "coins": coins_facture,
                })
            # LA MÉMOIRE DES ARTICLES (25/11/2026) : l'article choisi pour chaque ligne mise en stock, et ce que les BL
            # couverts apprennent (leurs lignes ↔ leur réception). Jamais bloquant (point de reprise, journal).
            if stock or bls:
                from customization_app import correspondance_articles as CA
                sup = supplier if supplier and frappe.db.exists("Supplier", supplier) else \
                    frappe.db.get_value("Facture Achat a Saisir", resultat.get("fiche_achat"), "supplier") \
                    if resultat.get("fiche_achat") else None
                lues = B._liste(lignes_lues)
                resultat["appris"] = CA.apprendre_de_la_saisie(sup, stock["lignes"] if stock else [], lues,
                                                               resultat.get("bls_soldes"), fiche.name)
                # Tâche de fond seulement si un BL couvert a une RÉCEPTION (sinon rien d'apprenable) et si aucune
                # lecture n'a été envoyée (une lecture faite mais vide n'est pas refaite).
                if sup and lignes_lues in (None, "") and any(b.get("recu_doc") for b in resultat.get("bls_soldes") or []):
                    frappe.enqueue("customization_app.correspondance_articles.apprendre_en_fond", queue="long",
                                   enqueue_after_commit=True, depense=fiche.name, supplier=sup,
                                   bls=resultat.get("bls_soldes"))

    if je:
        _attacher_cheques(regs, je.name, dispense=dispense)
        ordres_traites = _ordres_traites(regs, je, description, fournisseur)
        if ordres_traites:
            resultat["ordres_traites"] = ordres_traites
        if type_depense == "Dépense avec facture" and retenue > 0 and supplier:
            _preparer_certificat(je.name, supplier)
    if fournisseur_cree:
        resultat["fournisseur_cree"] = fournisseur_cree
    if accord:
        caisse_accord.utiliser(accord, resultat.get("name"))
    frappe.db.commit()
    # Ce que la fenêtre (et la trace d'une correction) veulent relire : la retenue posée et ce
    # qui est réellement sorti de la caisse ou de la banque.
    resultat["retenue"] = retenue
    resultat["paye"] = flt(sum(p["montant"] for p in paid), 3)
    resultat["avertissements"] = (_avertissements_pieces(regs) if je else []) \
        + [str(a) for a in ctrl["avertissements"] if not ctrl["alerte_sans_retenue"]
           or "aucune retenue" not in a]
    return resultat


def _ecriture(lignes, description, remarques, prefixe=None, date=None):
    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Journal Entry"
    je.company = COMPANY
    je.posting_date = date or nowdate()
    je.cheque_no = ((prefixe or PREFIXE_CAISSE) + description)[:140]
    je.cheque_date = je.posting_date
    je.user_remark = "\n".join(remarques)
    for ligne in lignes:
        je.append("accounts", ligne)
    je.insert(ignore_permissions=True)
    je.submit()
    return je


@frappe.whitelist()
def depenses_a_payer():
    """La file des dépenses avec facture pas encore payées (bouton « Payer »),
    chacune avec sa pièce jointe (aperçu du justificatif)."""
    frappe.only_for(ROLES)
    rows = frappe.get_all(
        "Depense A Payer",
        filters={"statut": "À payer"},
        fields=["name", "description", "montant", "tva", "fournisseur",
                "numero_facture", "date_facture", "compte_charge",
                "journal_entry", "est_bl", "numero_bl", "creation"],
        order_by="creation desc")
    if rows:
        piece = {}
        for f in frappe.get_all(
                "File",
                filters={"attached_to_doctype": "Depense A Payer",
                         "attached_to_name": ["in", [r.name for r in rows]]},
                fields=["attached_to_name", "file_url"], order_by="creation"):
            piece.setdefault(f.attached_to_name, f.file_url)
        for r in rows:
            r["piece"] = piece.get(r.name)
    return rows


@frappe.whitelist()
def depenses_bl():
    """TOUTES les dépenses facturées dont le justificatif est un BL — même
    anciennes, payées ou non. Un BL avec `numero_facture` rempli est déjà
    « facturé » (la facture reçue lui a été attachée)."""
    frappe.only_for(ROLES)
    rows = frappe.get_all(
        "Depense A Payer",
        filters={"est_bl": 1},
        fields=["name", "statut", "description", "montant", "fournisseur",
                "numero_bl", "numero_facture", "date_facture", "journal_entry",
                "reglement_journal_entry", "creation"],
        order_by="creation desc")
    if rows:
        piece = {}
        for f in frappe.get_all(
                "File",
                filters={"attached_to_doctype": "Depense A Payer",
                         "attached_to_name": ["in", [r.name for r in rows]]},
                fields=["attached_to_name", "file_url"], order_by="creation"):
            piece.setdefault(f.attached_to_name, f.file_url)
        for r in rows:
            r["piece"] = piece.get(r.name)
            r["date"] = str(r.creation)[:10]
    return rows


@frappe.whitelist()
def attacher_facture_bl(fiches, numero_facture, date_facture=None,
                        photo_facture=None, photo_facture_nom=None,
                        coins_facture=None):
    """La FACTURE reçue couvre un ou plusieurs BL de dépenses : elle s'attache
    à chaque fiche (et à son écriture), et le n° de facture est posé — le BL
    devient « facturé ». AUCUNE écriture n'est modifiée (la charge est déjà
    comptabilisée par chaque dépense)."""
    frappe.only_for(ROLES)
    fiches = json.loads(fiches) if isinstance(fiches, str) else (fiches or [])
    numero_facture = (numero_facture or "").strip()
    if not fiches:
        frappe.throw(_("Cochez au moins un BL."))
    if not numero_facture:
        frappe.throw(_("Le numéro de la facture est obligatoire."))
    if isinstance(coins_facture, str) and coins_facture.strip():
        coins_facture = json.loads(coins_facture)
    if not coins_facture:
        coins_facture = None

    faits = []
    for nom in fiches:
        f = frappe.db.get_value("Depense A Payer", nom,
                                ["est_bl", "journal_entry"], as_dict=True)
        if not f or not f.est_bl:
            continue
        frappe.db.set_value("Depense A Payer", nom,
                            {"numero_facture": numero_facture,
                             "date_facture": date_facture or None},
                            update_modified=False)
        fiche_achat = frappe.db.get_value("Depense A Payer", nom, "fiche_achat")
        if fiche_achat and frappe.db.exists("Facture Achat a Saisir", fiche_achat):
            frappe.db.set_value("Facture Achat a Saisir", fiche_achat,
                                {"numero_facture": numero_facture,
                                 "date_facture": date_facture or None},
                                update_modified=False)
        if photo_facture:
            _attacher_scan(photo_facture, "facture-%s-%s" % (numero_facture, nom),
                           "Depense A Payer", nom, coins=coins_facture)
            if f.journal_entry and frappe.db.exists("Journal Entry", f.journal_entry):
                _attacher_scan(photo_facture, "facture-%s-%s" % (numero_facture, nom),
                               "Journal Entry", f.journal_entry, coins=coins_facture)
        frappe.get_doc("Depense A Payer", nom).add_comment(
            "Comment",
            _("🧾 Facture n° {0} reçue{1} — couvre ce BL.").format(
                numero_facture,
                _(" (du {0})").format(date_facture) if date_facture else ""))
        faits.append(nom)
    frappe.db.commit()
    return {"factures": faits}


@frappe.whitelist()
def solder_depense(fiche, date_reglement=None, mode=None, n_cheque=None,
                   banque=None, photo_cheque=None, photo_cheque_nom=None,
                   paiements=None, code_sans_photo=None):
    """Règle une dépense « à payer » : NOUVELLE écriture découvert → caisse/banque
    au jour du paiement — c'est ce jour-là qu'elle entre au rapport de caisse.
    Accepte le paiement fractionné (`paiements`)."""
    frappe.only_for(ROLES)
    f = frappe.get_doc("Depense A Payer", fiche)
    if f.statut != "À payer":
        frappe.throw(_("La fiche {0} est déjà payée.").format(fiche))
    from customization_app import caisse_pieces

    dispense = caisse_pieces.dispense_photo(code_sans_photo)
    regs = _paiements_normalises(f.montant, mode, n_cheque, banque,
                                 photo_cheque, photo_cheque_nom, paiements, dispense=dispense)
    if any(p["mode"] == MODE_PAS_PAYE for p in regs):
        frappe.throw(_("Le règlement d'une dette ne peut pas contenir « Pas payé »."))
    date = date_reglement or nowdate()

    # ⚠️ DEUX ÉCRITURES, JAMAIS DE MODIFICATION RÉTROACTIVE (décision
    # utilisateur 24/08 — « cela créerait des problèmes de caisse ») :
    # l'écriture de dette reste à SA date, le règlement est une écriture
    # distincte au jour du paiement (découvert → caisse/banque). Le compte de
    # découvert revient à zéro une fois la dette réglée.
    remarques = [f.description,
                 _("Type : {0}").format("Dépense avec facture (règlement)")]
    if f.fournisseur:
        remarques.append(_("Fournisseur : {0}").format(f.fournisseur))
    if f.numero_facture:
        remarques.append(_("Facture n° {0}").format(f.numero_facture))
    if f.date_facture:
        remarques.append(_("Facture du {0}, payée le {1}").format(f.date_facture, date))
    _remarques_paiements(remarques, regs)
    remarques.append(_("Règlement de la dette {0} ({1})").format(
        f.name, f.journal_entry or ""))
    remarques.append(_("Saisie caisse par {0}").format(frappe.session.user))

    # TRAÇABILITÉ : la ligne découvert du règlement RÉFÉRENCE l'écriture de
    # dette (champs standard reference_type/name — lien cliquable et
    # requêtable), et la dette reçoit un commentaire « réglée par … ».
    ligne_decouvert = {"account": COMPTE_DECOUVERT,
                       "debit_in_account_currency": flt(f.montant, 3),
                       "cost_center": CC}
    if f.journal_entry and frappe.db.exists("Journal Entry", f.journal_entry):
        ligne_decouvert["reference_type"] = "Journal Entry"
        ligne_decouvert["reference_name"] = f.journal_entry

    try:
        je = _ecriture(_lignes_credit(regs) + [ligne_decouvert],
                       f.description, remarques, date=date)
    except Exception:
        # la référence JE→JE peut être refusée selon les validations ERPNext —
        # la remarque et la fiche portent déjà le lien, on ne bloque jamais.
        ligne_decouvert.pop("reference_type", None)
        ligne_decouvert.pop("reference_name", None)
        je = _ecriture(_lignes_credit(regs) + [ligne_decouvert],
                       f.description, remarques, date=date)
    _attacher_cheques(regs, je.name, dispense=dispense)
    ordres_traites = _ordres_traites(regs, je, f.description, f.fournisseur)
    _copier_justificatifs(f.name, "Journal Entry", je.name,
                          source_doctype="Depense A Payer")
    if f.journal_entry and frappe.db.exists("Journal Entry", f.journal_entry):
        frappe.get_doc("Journal Entry", f.journal_entry).add_comment(
            "Comment",
            _("💸 Dette réglée le {0} par l'écriture {1} (fiche {2}).").format(
                date, frappe.utils.get_link_to_form("Journal Entry", je.name),
                frappe.utils.get_link_to_form("Depense A Payer", f.name)))
    f.db_set({"statut": "Payée", "reglement_journal_entry": je.name,
              "date_reglement": date},
             update_modified=False)
    frappe.db.commit()
    return {"name": je.name, "ordres_traites": ordres_traites,
            "avertissements": _avertissements_pieces(regs)}


def _detecter_quad(img):
    """Les 4 coins du document sur l'image OpenCV, en pixels PLEINE TAILLE, ou None.

    Détection Canny + contours sur une miniature (700 px) : le plus grand
    quadrilatère franc couvrant au moins un quart de l'image."""
    import cv2
    import numpy as np

    h, w = img.shape[:2]
    echelle = min(1.0, 700.0 / max(h, w))
    petit = cv2.resize(img, None, fx=echelle, fy=echelle) if echelle < 1 else img
    gris = cv2.cvtColor(petit, cv2.COLOR_BGR2GRAY)
    bords = cv2.Canny(cv2.GaussianBlur(gris, (5, 5), 0), 50, 150)
    bords = cv2.dilate(bords, np.ones((3, 3), np.uint8))
    contours, _rien = cv2.findContours(bords, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    aire_min = 0.25 * petit.shape[0] * petit.shape[1]
    for c in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
        if cv2.contourArea(c) < aire_min:
            break
        approx = cv2.approxPolyDP(c, 0.02 * cv2.arcLength(c, True), True)
        if len(approx) == 4:
            return approx.reshape(4, 2).astype("float32") / echelle
    return None


def _redresser_document(image_bytes, coins=None):
    """Le VRAI scan : OpenCV détecte le quadrilatère de la feuille (Canny +
    contours) et REDRESSE la perspective (warpPerspective) — rendu CamScanner,
    même sur une photo prise de biais.

    `coins` : les 4 coins VALIDÉS À L'ÉCRAN (pixels pleine taille, ordre
    quelconque) — quand l'employé a ajusté le cadrage, ils font foi et la
    détection est sautée : c'est tout l'intérêt de l'aperçu (décision
    utilisateur 2026-08-20, la détection seule délimitait mal).

    Rend les octets JPEG de l'image redressée, ou None quand aucun quadrilatère
    franc ne se détache (l'appelant retombe alors sur le rognage Pillow —
    jamais de justificatif perdu). Dépendance : opencv-python-headless,
    déclarée dans le pyproject de l'app (entre dans l'image de prod au build)."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    if coins is not None:
        quad = np.array(coins, dtype="float32")
        if quad.shape != (4, 2):
            return None
    else:
        quad = _detecter_quad(img)
    if quad is None:
        return None
    somme = quad.sum(axis=1)
    diff = np.diff(quad, axis=1).ravel()
    tl, br = quad[np.argmin(somme)], quad[np.argmax(somme)]
    tr, bl = quad[np.argmin(diff)], quad[np.argmax(diff)]
    largeur = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    hauteur = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
    # Des coins choisis par l'employé font foi même sur un petit document
    # (ticket, reçu) ; seule la détection automatique garde le garde-fou large.
    minimum = 80 if coins is not None else 200
    if largeur < minimum or hauteur < minimum:
        return None
    src = np.array([tl, tr, br, bl], dtype="float32")
    dst = np.array([[0, 0], [largeur - 1, 0], [largeur - 1, hauteur - 1],
                    [0, hauteur - 1]], dtype="float32")
    redresse = cv2.warpPerspective(img, cv2.getPerspectiveTransform(src, dst),
                                   (largeur, hauteur))
    ok, buf = cv2.imencode(".jpg", redresse, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    return buf.tobytes() if ok else None


@frappe.whitelist()
def detecter_contour(photo):
    """Les 4 coins proposés pour le cadrage, à afficher sur la photo. -> dict.

    L'écran les montre en poignées déplaçables ; l'employé ajuste puis valide,
    et `creer` reçoit les coins retenus. Sans détection possible, on propose le
    plein cadre (léger retrait) : l'employé recadre lui-même."""
    frappe.only_for(ROLES)
    contenu, mimetype = _decoder(photo)
    if _est_pdf(contenu, mimetype):
        # Un PDF est déjà un document cadré : l'écran saute l'étape.
        return {"pdf": True, "largeur": 0, "hauteur": 0, "coins": [], "detecte": False}
    largeur = hauteur = 0
    quad = None
    try:
        import cv2
        import numpy as np

        img = cv2.imdecode(np.frombuffer(contenu, np.uint8), cv2.IMREAD_COLOR)
        if img is not None:
            hauteur, largeur = img.shape[:2]
            quad = _detecter_quad(img)
    except ImportError:
        pass
    if not largeur:
        # Sans OpenCV, Pillow donne au moins les dimensions.
        import io

        from PIL import Image
        im = Image.open(io.BytesIO(contenu))
        largeur, hauteur = im.size
    if quad is not None:
        coins = [[float(x), float(y)] for x, y in quad.tolist()]
        detecte = True
    else:
        rx, ry = largeur * 0.03, hauteur * 0.03
        coins = [[rx, ry], [largeur - rx, ry], [largeur - rx, hauteur - ry],
                 [rx, hauteur - ry]]
        detecte = False
    return {"largeur": largeur, "hauteur": hauteur, "coins": coins, "detecte": detecte}


def _rogner_document(img):
    """Rogne la photo au CONTOUR du document : la feuille (claire) se détache du
    fond (plus sombre) — seuillage sur miniature floutée, boîte englobante de la
    zone claire, remontée à l'échelle avec une marge.

    Sans OpenCV, donc sans correction de PERSPECTIVE : on coupe les bords, on ne
    redresse pas. Détection douteuse (zone trop petite, ou rien à couper) ->
    image d'origine, jamais un justificatif amputé."""
    from PIL import ImageFilter, ImageStat

    g = img.convert("L")
    petit = g.copy()
    petit.thumbnail((400, 400))
    flou = petit.filter(ImageFilter.GaussianBlur(3))
    seuil = ImageStat.Stat(flou).mean[0]
    boite = flou.point(lambda p: 255 if p > seuil else 0).getbbox()
    if not boite:
        return img
    sx, sy = img.width / petit.width, img.height / petit.height
    marge = 12
    l = max(0, int(boite[0] * sx) - marge)
    t = max(0, int(boite[1] * sy) - marge)
    r = min(img.width, int(boite[2] * sx) + marge)
    b = min(img.height, int(boite[3] * sy) + marge)
    aire = (r - l) * (b - t)
    if aire < 0.25 * img.width * img.height or aire > 0.96 * img.width * img.height:
        return img
    return img.crop((l, t, r, b))


def _scan_pdf(image_bytes, coins=None):
    """La photo du justificatif devient un PDF façon SCANNER : niveaux de gris,
    contraste étiré, netteté, taille bornée — lisible et léger, sans dépendance
    nouvelle (Pillow est déjà dans Frappe ; le recadrage de perspective exigerait
    OpenCV, écarté pour ne pas reconstruire l'image de prod).
    Rend les octets du PDF, ou None si l'image est illisible (on garde alors la
    photo brute)."""
    import io

    # Déjà un PDF : rien à convertir, il part tel quel.
    if _est_pdf(image_bytes):
        return image_bytes
    try:
        from PIL import Image, ImageFilter, ImageOps
        # D'abord le redressement OpenCV (perspective corrigée) ; à défaut, le
        # rognage Pillow (bords coupés, pas de redressement).
        redresse = _redresser_document(image_bytes, coins=coins)
        img = Image.open(io.BytesIO(redresse or image_bytes))
        if not redresse:
            img = ImageOps.exif_transpose(img)      # la photo de téléphone arrive tournée
            img = _rogner_document(img)             # ne garder que le document
        if max(img.size) > 2200:
            img.thumbnail((2200, 2200))
        img = ImageOps.autocontrast(img.convert("L"), cutoff=1)
        img = img.filter(ImageFilter.SHARPEN)
        sortie = io.BytesIO()
        img.save(sortie, format="PDF", resolution=150.0)
        return sortie.getvalue()
    except Exception:
        return None


def _attacher_scan(photo, nom_base, doctype, name, coins=None):
    """Attache le justificatif en PDF scanné ; repli sur la photo brute si la
    conversion échoue. `coins` : le cadrage validé à l'écran, prioritaire."""
    from frappe.utils.file_manager import save_file

    contenu, _mt = _decoder(photo)
    pdf = _scan_pdf(contenu, coins=coins)
    if pdf:
        _restaurer_fichier_absent(pdf)
        save_file("%s.pdf" % nom_base, pdf, doctype, name, is_private=1)
    else:
        _restaurer_fichier_absent(contenu)
        save_file("%s.jpg" % nom_base, contenu, doctype, name, is_private=1)


def _restaurer_fichier_absent(contenu: bytes) -> None:
    """Frappe réutilise l'enregistrement d'un fichier au contenu identique (même hash) sans rien
    réécrire sur le disque ; si ce fichier n'y est plus — copie de base sans les fichiers, ménage —,
    l'insertion de la nouvelle pièce jointe relit un fichier absent et tout s'écroule (10/11/2026,
    scan d'une facture déjà connue). On remet le fichier à sa place avant de laisser Frappe faire."""
    import os
    from frappe.core.doctype.file.utils import get_content_hash

    for url in frappe.get_all("File", filters={"content_hash": get_content_hash(contenu), "is_private": 1},
                              pluck="file_url", distinct=True):
        if not url or not url.startswith("/private/files/"):
            continue
        chemin = frappe.get_site_path(url.lstrip("/"))
        if not os.path.exists(chemin):
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "wb") as fh:
                fh.write(contenu)


def _attacher(photo, nom, doctype, name):
    from frappe.utils.file_manager import save_file
    contenu, _mt = _decoder(photo)
    _restaurer_fichier_absent(contenu)
    save_file(nom, contenu, doctype, name, is_private=1)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def comptes_depense(doctype, txt, searchfield, start, page_len, filters):
    """Les comptes de CHARGE feuilles de la société, pour le champ compte du dialogue."""
    return frappe.db.sql(
        """
        SELECT name, account_name FROM `tabAccount`
        WHERE root_type = 'Expense' AND is_group = 0 AND disabled = 0
          AND company = %(company)s AND name LIKE %(txt)s
        ORDER BY name LIMIT %(start)s, %(page_len)s
        """,
        {"company": COMPANY, "txt": f"%{txt}%", "start": start, "page_len": page_len},
    )


# ------------------------------------------------------------------ rattachement des
# vraies Purchase Invoice aux fiches de caisse (hooks Purchase Invoice)

def _copier_justificatifs(fiche_nom, doctype, name,
                          source_doctype="Facture Achat a Saisir"):
    """Fait suivre le justificatif scanné en caisse sur une pièce comptable.

    Idempotent : un fichier déjà présent (même URL) n'est pas recopié — sinon
    chaque enregistrement de la facture empilerait une pièce jointe de plus."""
    for f in frappe.get_all("File",
                            filters={"attached_to_doctype": source_doctype,
                                     "attached_to_name": fiche_nom},
                            fields=["file_url", "file_name", "is_private"]):
        if not f.file_url or frappe.db.exists("File", {
                "attached_to_doctype": doctype, "attached_to_name": name,
                "file_url": f.file_url}):
            continue
        try:
            _inserer_piece_jointe({"doctype": "File", "file_url": f.file_url,
                                   "file_name": f.file_name, "is_private": f.is_private,
                                   "attached_to_doctype": doctype, "attached_to_name": name})
        except (FileNotFoundError, OSError):
            # Le fichier n'est plus sur le disque (copie de base sans les fichiers, ménage) : la
            # pièce se crée quand même, le justificatif manque dessus et on le dit — un scan absent
            # ne doit pas empêcher une commande ou un reçu de naître (10/11/2026).
            frappe.log_error(title="Caisse : justificatif introuvable sur le disque",
                             message="%s -> %s %s : %s" % (fiche_nom, doctype, name, f.file_url))
            frappe.msgprint(_("Justificatif {0} introuvable sur le disque : non recopié sur {1}.")
                            .format(f.file_name, name), indicator="orange", alert=True)


def _inserer_piece_jointe(valeurs: dict):
    """Insère une pièce jointe qui pointe un fichier DÉJÀ présent, sous identité système.

    Frappe (File.validate_private_file_access) relit la PREMIÈRE pièce portant cette URL et exige que
    l'utilisateur puisse la lire : quand le scan est aussi joint à l'écriture de caisse (Journal Entry),
    un employé sans droit comptable est refusé — « You do not have permission to access this file »
    (Sadok, FAS-1204 → ACC-JV-2026-00973, 31/10/2026). `ignore_permissions` n'y change rien, seule
    l'identité compte. La pièce reste au nom de l'utilisateur réel."""
    utilisateur = frappe.session.user
    frappe.set_user("Administrator")
    try:
        doc = frappe.get_doc(valeurs).insert(ignore_permissions=True)
    finally:
        frappe.set_user(utilisateur)
    if utilisateur not in ("Administrator", "Guest"):
        frappe.db.set_value("File", doc.name, "owner", utilisateur, update_modified=False)
    return doc


def _joindre(fichier, doctype, name):
    """Une pièce jointe de plus pointant le MÊME fichier, sauf si `name` l'a déjà (même URL
    ou même contenu). `content_hash` recopié : c'est lui qui dit à Frappe que le fichier
    est partagé et qu'il ne faut pas l'effacer du disque si l'une des pièces disparaît."""
    if frappe.db.exists("File", {"attached_to_doctype": doctype, "attached_to_name": name,
                                 "file_url": fichier.file_url}):
        return False
    if fichier.content_hash and frappe.db.exists("File", {
            "attached_to_doctype": doctype, "attached_to_name": name,
            "content_hash": fichier.content_hash}):
        return False
    _inserer_piece_jointe({"doctype": "File", "file_url": fichier.file_url,
                           "file_name": fichier.file_name, "is_private": fichier.is_private,
                           "content_hash": fichier.content_hash,
                           "attached_to_doctype": doctype, "attached_to_name": name})
    return True


def _sauver_pieces_jointes(je_nom, ref_dt, ref_name):
    """Les pièces jointes de l'écriture de caisse (photo du chèque / de la traite, scans)
    passent sur la facture d'achat (ou la commande) qu'elle règle — demande utilisateur
    22/10/2026 — et rend la liste, que l'appelant joint aussi au paiement.

    La pièce est DÉPLACÉE (rattachée à la facture), pas copiée : elle ne pointe plus
    l'écriture, donc sa suppression ne l'emporte plus. Un document que la facture porte
    déjà (le scan de la facture, recopié depuis la fiche) n'est pas doublé."""
    sauves = []
    for f in frappe.get_all("File",
                            filters={"attached_to_doctype": "Journal Entry",
                                     "attached_to_name": je_nom, "is_folder": 0},
                            fields=["name", "file_url", "file_name", "is_private",
                                    "content_hash"]):
        if not f.file_url:
            continue
        deja = frappe.db.exists("File", {"attached_to_doctype": ref_dt,
                                         "attached_to_name": ref_name,
                                         "file_url": f.file_url}) or (
            f.content_hash and frappe.db.exists("File", {
                "attached_to_doctype": ref_dt, "attached_to_name": ref_name,
                "content_hash": f.content_hash}))
        if deja:
            # La facture a déjà ce contenu : la pièce de l'écriture peut partir avec
            # elle, le fichier reste sur le disque (partagé) — mais le paiement le reçoit.
            sauves.append(f)
            continue
        frappe.db.set_value("File", f.name, {"attached_to_doctype": ref_dt,
                                             "attached_to_name": ref_name},
                            update_modified=False)
        sauves.append(f)
    return sauves


def _fiche_de(doc):
    """La fiche de caisse de cette facture d'achat, ou None.

    D'abord le lien déjà posé, sinon l'appariement (fournisseur, n° de facture)
    sur une fiche encore « À saisir » — c'est le n° que le comptable recopie du
    justificatif, la clé naturelle des deux côtés."""
    # est_bl=0 : ne jamais confondre la fiche « facture » avec un BL déjà
    # rattaché à la main — les deux peuvent pointer la même facture.
    nom = frappe.db.get_value(
        "Facture Achat a Saisir",
        {"purchase_invoice": doc.name, "est_bl": 0}, "name")
    if nom:
        return nom
    numero = (doc.get("bill_no") or "").strip()
    if not (doc.get("supplier") and numero):
        return None
    return frappe.db.get_value(
        "Facture Achat a Saisir",
        {"supplier": doc.supplier, "numero_facture": numero, "statut": "À saisir",
         "est_bl": 0, "purchase_invoice": ["is", "not set"]}, "name")


def _fiches_de(doc):
    """TOUTES les fiches de caisse rattachées à cette facture — la fiche
    « facture » appariée par n°, plus les BL rattachés à la main."""
    return frappe.get_all("Facture Achat a Saisir",
                          filters={"purchase_invoice": doc.name}, pluck="name")


def _pieces_fas(rows):
    """Complète chaque fiche FAS d'une liste avec sa 1re pièce jointe."""
    if not rows:
        return rows
    piece = {}
    for f in frappe.get_all(
            "File",
            filters={"attached_to_doctype": "Facture Achat a Saisir",
                     "attached_to_name": ["in", [r.name for r in rows]]},
            fields=["attached_to_name", "file_url"], order_by="creation"):
        piece.setdefault(f.attached_to_name, f.file_url)
    for r in rows:
        r["piece"] = piece.get(r.name)
        r["date"] = str(r.creation)[:10]
    return rows


#: Période de suivi des achats (décision utilisateur 24/08) : rien d'antérieur.
DATE_SUIVI_ACHATS = "2026-01-01"


@frappe.whitelist()
def factures_a_payer():
    """Deux groupes (décision utilisateur 24/08) :
    - TOUTES les factures d'achat soumises pas totalement payées (encours > 0),
      sans plancher de date, chacune avec sa pièce jointe ;
    - les CAPTURES de caisse « Pas payé » / « Mixte » encore à saisir."""
    frappe.only_for(ROLES)
    factures = frappe.db.sql("""
        SELECT name, supplier, posting_date, bill_no, due_date,
               grand_total, rounded_total, outstanding_amount
        FROM `tabPurchase Invoice`
        WHERE docstatus = 1 AND outstanding_amount > 0.001
        ORDER BY posting_date DESC""", as_dict=True)
    piece = {}
    if factures:
        for f in frappe.get_all(
                "File",
                filters={"attached_to_doctype": "Purchase Invoice",
                         "attached_to_name": ["in", [x.name for x in factures]]},
                fields=["attached_to_name", "file_url"], order_by="creation"):
            piece.setdefault(f.attached_to_name, f.file_url)
    for f in factures:
        f["montant"] = flt(f.rounded_total or f.grand_total, 3)
        f["piece"] = piece.get(f.name)
    fiches = _pieces_fas(frappe.get_all(
        "Facture Achat a Saisir",
        filters={"statut": "À saisir",
                 "mode_paiement": ["in", ["Pas payé", "Mixte"]]},
        fields=["name", "statut", "fournisseur", "supplier", "montant",
                "numero_facture", "date_facture", "mode_paiement", "est_bl",
                "numero_bl", "journal_entry", "purchase_invoice", "creation"],
        order_by="creation desc"))
    return {"factures": factures, "fiches": fiches, "traites": traites_en_attente()}


# ------------------------------------------------------ règlement des factures
# d'achat depuis la caisse (« 💸 Factures à payer » -> bouton « Payer »)
#
# UNE PIÈCE = UN DOCUMENT (Payment Entry, ou Journal Entry pour une traite). Un
# chèque de 500 qui couvre deux factures donne UN paiement de 500 portant DEUX
# lignes de référence (une par facture, avec son `allocated_amount`), JAMAIS un
# paiement par facture : c'est ce qu'attend l'identification bancaire de
# bank_retenue_sync (un débit = un paiement, montant du débit = `paid_amount`,
# n° du chèque en `reference_no`). À l'inverse, une facture couverte par deux
# pièces apparaît dans DEUX paiements.
#
# L'affectation est FIFO : les factures de la sélection de la PLUS ANCIENNE à la
# plus récente, les pièces dans l'ordre de saisie. Un règlement partiel est
# accepté — la facture la plus récente reste partiellement due.
#
# Le règlement est TOUJOURS daté d'aujourd'hui (décision utilisateur 24/08 : pas
# de rétroactivité en caisse).

#: Réductions convenues avec le fournisseur SANS changer sa facture (décision utilisateur 19/12/2026) :
#: aucune sortie d'argent. La facture est diminuée (Dr Créditeurs) et le montant vient EN MOINS des
#: « Dépenses non déclarées » (Cr) — compte de gestion, hors dossier du comptable. Le type choisi
#: est écrit en tête de la remarque de l'écriture. Un retour de produit ne sort PAS le stock.
MODE_REMISE = "Remise obtenue"
MODE_RETOUR = "Retour de produit"
MODES_SANS_PAIEMENT = (MODE_REMISE, MODE_RETOUR)
PREFIXE_REDUCTION_FOURNISSEUR = "Réduction fournisseur depuis la caisse ("

MODES_REGLEMENT = ("Espèces", "Chèque", "Virement", MODE_TRAITE) + MODES_SANS_PAIEMENT

# Le numéro de référence doit rester celui de la traite. Le rapport reconnaît
# donc ces écritures à la première ligne de leur remarque.
PREFIXE_TRAITE_FOURNISSEUR = "Règlement fournisseur depuis la caisse (Traite bancaire n° "

#: Le type affiché dans les dépenses du rapport de caisse pour ces paiements.
TYPE_REGLEMENT = "Règlement fournisseur"

#: Le type affiché pour un paiement fait sur une COMMANDE d'achat (avance
#: fournisseur). Ceux-là ne portent ni fiche ni drapeau — c'est leur référence
#: « Purchase Order » qui les fait entrer dans les dépenses (ticket #16).
TYPE_AVANCE_COMMANDE = "Avance commande d'achat"

#: Le drapeau qui désigne un paiement SORTI DE LA CAISSE — sans lui, le rapport
#: ne saurait pas distinguer ces règlements de ceux saisis ailleurs.
CHAMP_REGLEMENT = "custom_reglement_caisse"

#: Les refus opposés à une sélection de factures (mêmes conventions que
#: `caisse_encaissement_dettes._trier_selection`).
REFUS_AUCUNE = "aucune"
REFUS_PERIMEE = "perimee"
REFUS_MULTI = "multi"


def _valider_reglements(paiements, dispense=False):
    """Contrôle chaque ligne de règlement du dialogue et rend la liste normalisée.

    Chèque : n° à 7 chiffres + banque + photo (mêmes règles que
    `_paiements_normalises`, et (n°, banque) jamais saisi deux fois) ; la banque est
    Zitouna ou BIAT (notre chèque), c'est elle qui donne le compte payeur.
    Virement : la RÉFÉRENCE est obligatoire — le paiement sort d'un compte
    bancaire et ERPNext exige `reference_no` ; la photo, elle, est facultative ;
    la banque d'où il part (« Payé depuis ») est obligatoire, Zitouna ou BIAT.
    Traite : numéro unique, échéance, banque de la société, photo ou dispense.
    """
    if isinstance(paiements, str):
        paiements = json.loads(paiements or "[]")
    lignes = []
    vus = set()
    for i, p in enumerate(paiements or [], start=1):
        mode = (p.get("mode") or "").strip()
        if mode not in MODES_REGLEMENT:
            frappe.throw(_("Ligne {0} : mode de règlement inconnu ({1}).")
                         .format(i, mode or _("vide")))
        montant = flt(p.get("montant"), 3)
        if montant <= 0:
            frappe.throw(_("Ligne {0} : le montant doit être positif.").format(i))
        numero = (p.get("n_piece") or p.get("n_cheque") or p.get("reference") or "").strip()
        banque = (p.get("banque") or "").strip()
        echeance = None
        if mode == "Chèque":
            if not re.fullmatch(r"\d{7}", numero):
                frappe.throw(_("Ligne {0} : le numéro de chèque doit comporter exactement "
                               "7 chiffres (reçu : « {1} »).")
                             .format(i, numero or _("vide")))
            if not banque:
                frappe.throw(_("Ligne {0} : pour un chèque, la banque est obligatoire.")
                             .format(i))
            if motif_banque(mode, banque):
                frappe.throw(_("Ligne {0} : {1}").format(i, _(motif_banque(mode, banque))))
            if not p.get("photo") and not dispense:
                frappe.throw(_("Ligne {0} : la photo du chèque est obligatoire (ou saisissez "
                               "le code de dispense).").format(i))
            if (numero, banque) in vus:
                frappe.throw(_("Ligne {0} : le chèque {1} ({2}) est saisi deux fois.")
                             .format(i, numero, banque))
            vus.add((numero, banque))
        elif mode == MODE_TRAITE:
            banque = banque_societe(banque)
            echeance = str(p.get("echeance") or "").strip()
            motif = motif_refus_reglement(mode, numero, banque, p.get("photo"), echeance, dispense)
            if motif:
                frappe.throw(_("Ligne {0} : {1}").format(i, _(motif)))
            # getdate accepte aussi les dates partielles et peut rendre None.
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", echeance) or not getdate(echeance):
                frappe.throw(_("Ligne {0} : date d’échéance de la traite invalide.").format(i))
            if not (p.get("photo") or "").strip() and not dispense:
                frappe.throw(_("Ligne {0} : la photo de la traite ou le code de dispense est obligatoire.")
                             .format(i))
            if (mode, numero) in vus:
                frappe.throw(_("Ligne {0} : la traite {1} est saisie deux fois.").format(i, numero))
            vus.add((mode, numero))
        elif mode == "Virement":
            if not numero:
                frappe.throw(_("Ligne {0} : la référence du virement est obligatoire.").format(i))
            if motif_banque(mode, banque):
                frappe.throw(_("Ligne {0} : {1}").format(i, _(motif_banque(mode, banque))))
            banque = banque_societe(banque)
        elif mode in MODES_SANS_PAIEMENT:
            # Pas une sortie d'argent : ni pièce, ni banque, ni photo — une note libre, facultative.
            numero, banque = "", ""
        lignes.append({"mode": mode, "montant": montant, "numero": numero,
                       "banque": banque, "echeance": echeance,
                       "photo": None if mode in MODES_SANS_PAIEMENT else p.get("photo"),
                       "photo_nom": None if mode in MODES_SANS_PAIEMENT else p.get("photo_nom"),
                       "note": " ".join(str(p.get("note") or "").split())[:140]
                       if mode in MODES_SANS_PAIEMENT else ""})
    if not lignes:
        frappe.throw(_("Ajoutez au moins un règlement."))
    return lignes


def _trier_factures(lues, selection, supplier):
    """(factures retenues, refus) pour une sélection de factures à payer.

    `lues` : ce que la BASE dit maintenant — factures SOUMISES dont l'encours est
    encore positif. Une facture cochée qui n'y est plus a été soldée entre-temps :
    la liste affichée est PÉRIMÉE et on refuse tout, comme pour les dettes
    (ticket #8) — on ne devine pas ce que l'employé voulait payer.

    Le paiement étant par fournisseur, une sélection qui en mélange plusieurs est
    refusée elle aussi (le dialogue l'empêche déjà, un appel direct non).
    """
    if not selection:
        return [], (REFUS_AUCUNE, [])
    par_nom = {f["name"]: f for f in lues}
    manquantes = [n for n in selection if n not in par_nom]
    if manquantes:
        return [], (REFUS_PERIMEE, manquantes)
    retenues = [par_nom[n] for n in selection]
    if not supplier:
        return [], (REFUS_MULTI, sorted({f["supplier"] for f in retenues}))
    autres = sorted({f["supplier"] for f in retenues if f["supplier"] != supplier})
    if autres:
        return [], (REFUS_MULTI, autres)
    return retenues, None


def _controler_champ_reglement():
    """Refuse TOUT règlement tant que `custom_reglement_caisse` n'existe pas.

    ⚠️ SANS CE GARDE-FOU, LA CAISSE SE FAUSSE EN SILENCE. Frappe n'enregistre que
    les champs connus du DocType : avant le patch `ensure_reglement_caisse_field`,
    poser le drapeau sur le Payment Entry ne le persiste pas. Le paiement partirait
    quand même — argent réellement sorti du tiroir — mais sans marqueur, et le
    rapport de caisse ne le compterait JAMAIS, même après le `bench migrate` (la
    colonne naît à 0). Le solde théorique de la clôture serait surévalué d'autant,
    sans rien pour le rattraper. On préfère refuser l'opération : elle se
    recommencera après la migration, aucune écriture n'a été faite.
    """
    champ = frappe.get_meta("Payment Entry").get_field(CHAMP_REGLEMENT)
    if champ and frappe.db.has_column("Payment Entry", CHAMP_REGLEMENT):
        return
    frappe.throw(_("Le règlement des factures depuis la caisse n'est pas encore actif "
                   "sur ce site : le champ « {0} » du paiement manque (la mise à jour "
                   "n'a pas été terminée — bench migrate). RIEN n'a été enregistré ; "
                   "prévenez l'administrateur avant de régler quoi que ce soit.")
                 .format(CHAMP_REGLEMENT))


def _controler_total(total, total_selection):
    """Refuse un règlement qui dépasse le reste à payer de la sélection.

    On ne crée JAMAIS d'avance ici : l'excédent resterait non alloué sur le compte
    du fournisseur, invisible en caisse. L'employé coche une facture de plus ou
    réduit le montant."""
    if total > total_selection + 0.001:
        frappe.throw(_("Le total des règlements ({0}) dépasse le reste à payer des "
                       "factures sélectionnées ({1}) : cochez plus de factures ou "
                       "réduisez les montants.").format(total, total_selection))


def _repartir_fifo(factures, reglements):
    """Affecte les règlements aux factures : « un paiement -> plusieurs (facture,
    montant) ».

    Les factures sont servies de la PLUS ANCIENNE à la plus récente (date de
    comptabilisation, puis nom pour départager), les règlements pris dans l'ordre
    de saisie. Fonction PURE — aucun accès à la base, c'est elle qui se teste.

    ⚠️ ARRONDI LIGNE PAR LIGNE (3 décimales) : ERPNext vérifie chaque
    `allocated_amount` contre l'encours de sa facture et leur somme contre
    `paid_amount` — un arrondi global ferait échouer la soumission sur des millimes.
    """
    file_factures = [{"name": f["name"], "reste": round(float(f["reste"]), 3)}
                     for f in sorted(factures,
                                     key=lambda f: (str(f.get("posting_date") or ""),
                                                    f["name"]))]
    i = 0
    repartition = []
    for p in reglements:
        reste_piece = round(float(p["montant"]), 3)
        references = []
        while reste_piece > 0.0005 and i < len(file_factures):
            f = file_factures[i]
            if f["reste"] <= 0.0005:
                i += 1
                continue
            portion = round(min(f["reste"], reste_piece), 3)
            f["reste"] = round(f["reste"] - portion, 3)
            reste_piece = round(reste_piece - portion, 3)
            references.append({"facture": f["name"], "montant": portion})
        repartition.append({"paiement": p, "references": references,
                            "alloue": round(float(p["montant"]) - reste_piece, 3),
                            "non_alloue": reste_piece})
    return repartition


def _traite_fournisseur(supplier, company, date, repartition, dispense):
    """Solde les factures à l'émission. Seul le découvert attend le débit bancaire."""
    p = repartition["paiement"]
    refs = repartition["references"]
    reg = dict(p, n_cheque=p["numero"], photo_cheque=p["photo"], photo_cheque_nom=p["photo_nom"])
    description = PREFIXE_TRAITE_FOURNISSEUR + p["numero"] + ") — " + ", ".join(
        ref["facture"] for ref in refs)
    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Journal Entry"
    je.company = company
    je.posting_date = date
    je.mode_of_payment = MODE_PAIEMENT_TRAITE
    je.cheque_no = p["numero"]
    je.cheque_date = p["echeance"]
    je.user_remark = "\n".join([description, libelle_traite(reg), MENTION_BANQUE + p["banque"],
                                "Fournisseur : " + supplier,
                                "Saisie caisse par " + frappe.session.user])
    for ref in refs:
        je.append("accounts", {
            "account": COMPTE_CREDITEURS, "party_type": "Supplier", "party": supplier,
            "reference_type": "Purchase Invoice", "reference_name": ref["facture"],
            "debit_in_account_currency": ref["montant"],
        })
    je.append("accounts", {"account": COMPTE_DECOUVERT, "credit_in_account_currency": repartition["alloue"]})
    je.insert(ignore_permissions=True)
    # JournalEntry.submit met les écritures de plus de 100 lignes en file.
    # Ici toutes les pièces du règlement doivent réussir dans la même transaction.
    if len(je.accounts) > 100:
        je._submit()
    else:
        je.submit()
    ordres = _ordres_traites([reg], je, description, supplier)
    if not ordres:
        frappe.throw(_("Impossible de créer l’ordre de paiement de la traite. Règlement annulé."))
    _attacher_cheques([reg], je.name, dispense=dispense)
    return {"journal_entry": je.name, "ordres_traites": ordres, "echeance": p["echeance"],
            "mode": p["mode"], "piece": p["numero"], "banque": p["banque"],
            "montant": repartition["alloue"], "references": refs}


def _reduction_fournisseur(supplier, company, date, repartition):
    """« Remise obtenue » / « Retour de produit » : la facture baisse sans sortie d'argent.

    Dr Créditeurs (fournisseur, facture par facture) / Cr « Dépenses non déclarées ». Le type est la
    première ligne de la remarque. Ni caisse, ni banque, ni ordre de paiement, ni stock.
    """
    p = repartition["paiement"]
    refs = repartition["references"]
    description = PREFIXE_REDUCTION_FOURNISSEUR + p["mode"] + ") — " + ", ".join(
        ref["facture"] for ref in refs)
    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Journal Entry"
    je.company = company
    je.posting_date = date
    je.cheque_no = ("%s — %s" % (p["mode"], supplier))[:140]
    je.cheque_date = date
    je.user_remark = "\n".join(l for l in [
        description, "Type : " + p["mode"], "Fournisseur : " + supplier,
        ("Note : " + p["note"]) if p.get("note") else "",
        "Sans sortie d'argent — saisie caisse par " + frappe.session.user] if l)
    for ref in refs:
        je.append("accounts", {
            "account": COMPTE_CREDITEURS, "party_type": "Supplier", "party": supplier,
            "reference_type": "Purchase Invoice", "reference_name": ref["facture"],
            "debit_in_account_currency": ref["montant"],
        })
    je.append("accounts", {"account": COMPTE_DEPENSE_DEFAUT, "cost_center": CC,
                           "credit_in_account_currency": repartition["alloue"]})
    je.insert(ignore_permissions=True)
    if len(je.accounts) > 100:
        je._submit()
    else:
        je.submit()
    return {"journal_entry": je.name, "mode": p["mode"], "piece": "", "banque": "",
            "note": p.get("note") or "", "sans_paiement": True,
            "montant": repartition["alloue"], "references": refs}


@frappe.whitelist()
def payer_factures(supplier, factures, paiements, code_sans_photo=None):
    """Règle en caisse les factures d'achat cochées d'UN fournisseur.

    Un document soumis par pièce, avec sa photo et ses affectations FIFO.
    """
    frappe.only_for(ROLES)
    # AVANT TOUT : sans le drapeau, un paiement créé ici échapperait pour toujours
    # au rapport de caisse (voir `_controler_champ_reglement`).
    _controler_champ_reglement()
    selection = json.loads(factures) if isinstance(factures, str) else (factures or [])
    selection = [str(n) for n in selection if n]
    from customization_app import caisse_pieces

    dispense = caisse_pieces.dispense_photo(code_sans_photo)
    lignes = _valider_reglements(paiements, dispense=dispense)
    for p in lignes:
        if p["mode"] == MODE_TRAITE:
            _refuser_traite_deja_emise(p["numero"])

    # ⚠️ ON RELIT LA BASE, on ne fait pas confiance à ce que l'écran a envoyé :
    # l'encours a pu bouger depuis l'affichage (autre caissier, règlement saisi
    # ailleurs). `FOR UPDATE` verrouille les factures jusqu'au commit — deux
    # caissiers ne peuvent pas payer la même facture en même temps.
    lues = []
    if selection:
        lues = frappe.db.sql("""
            SELECT name, supplier, posting_date, company, outstanding_amount
            FROM `tabPurchase Invoice`
            WHERE docstatus = 1 AND outstanding_amount > 0.001
              AND name IN %(noms)s
            FOR UPDATE""", {"noms": tuple(selection)}, as_dict=True)
        for f in lues:
            f["reste"] = flt(f.outstanding_amount, 3)
    retenues, refus = _trier_factures(lues, selection, (supplier or "").strip())
    if refus and refus[0] == REFUS_PERIMEE:
        frappe.throw(_("Ces factures ne sont plus à payer : {0}. La liste a changé "
                       "depuis son affichage — elles viennent peut-être d'être réglées. "
                       "RIEN n'a été enregistré : rouvrez « Factures à payer » pour "
                       "recharger la liste.").format(", ".join(refus[1])))
    if refus and refus[0] == REFUS_MULTI:
        frappe.throw(_("Un règlement porte sur UN SEUL fournisseur : la sélection "
                       "contient aussi {0}.").format(", ".join(refus[1]) or _("un autre")))
    if refus:
        frappe.throw(_("Cochez au moins une facture à payer."))

    total_selection = round(sum(f["reste"] for f in retenues), 3)
    total = round(sum(p["montant"] for p in lignes), 3)
    _controler_total(total, total_selection)

    repartition = _repartir_fifo(retenues, lignes)
    # Impossible après le contrôle du total — mais on ne crée JAMAIS un paiement
    # qui ne solderait rien : l'argent sortirait de la caisse sans se rattacher à
    # aucune facture, et resterait en avance invisible sur le fournisseur.
    if any(r["non_alloue"] > 0.0005 for r in repartition):
        frappe.throw(_("Ces règlements ne peuvent pas être affectés en totalité aux "
                       "factures sélectionnées — rien n'a été enregistré."))

    date = nowdate()
    company = retenues[0].get("company") or COMPANY
    pieces = []
    for r in repartition:
        p = r["paiement"]
        if p["mode"] == MODE_TRAITE:
            pieces.append(_traite_fournisseur(supplier, company, date, r, dispense))
            continue
        if p["mode"] in MODES_SANS_PAIEMENT:
            pieces.append(_reduction_fournisseur(supplier, company, date, r))
            continue
        pe = frappe.new_doc("Payment Entry")
        pe.payment_type = "Pay"
        pe.party_type = "Supplier"
        pe.party = supplier
        pe.company = company
        pe.posting_date = date
        pe.mode_of_payment = p["mode"]
        # Le compte de SA banque (16/12/2026) : un virement « Payé depuis BIAT », un chèque tiré sur la BIAT
        # sortent de « BIAT - A&S », jamais de Zitouna par défaut.
        pe.paid_from = compte_credit(p["mode"], p.get("banque"))
        pe.paid_to = COMPTE_CREDITEURS
        # `paid_amount` = la SOMME DES ALLOCATIONS de la pièce : le contrôle du
        # total garantit qu'elle vaut le montant saisi.
        pe.paid_amount = r["alloue"]
        pe.received_amount = r["alloue"]
        pe.source_exchange_rate = 1
        pe.target_exchange_rate = 1
        if p["mode"] != "Espèces":
            # Compte bancaire : ERPNext exige référence + date. Le n° de chèque à
            # 7 chiffres doit s'y trouver — l'identification bancaire l'y cherche.
            pe.reference_no = p["numero"]
            pe.reference_date = date
        pe.remarks = _("Règlement fournisseur depuis la caisse ({0}{1}) — {2}").format(
            p["mode"], " n° %s" % p["numero"] if p["numero"] else "",
            ", ".join(x["facture"] for x in r["references"]))
        pe.set(CHAMP_REGLEMENT, 1)     # champ garanti présent (contrôle en entrée)
        for ref in r["references"]:
            pe.append("references", {"reference_doctype": "Purchase Invoice",
                                     "reference_name": ref["facture"],
                                     "allocated_amount": ref["montant"]})
        pe.flags.ignore_permissions = True
        pe.insert()
        if p.get("photo"):
            _attacher(p["photo"],
                      p.get("photo_nom") or "cheque-%s.jpg" % (p["numero"] or pe.name),
                      "Payment Entry", pe.name)
        pe.submit()
        pieces.append({"payment_entry": pe.name, "mode": p["mode"],
                       "piece": p["numero"], "banque": p["banque"],
                       "montant": r["alloue"], "references": r["references"]})

    alloue_par_facture = {}
    for r in repartition:
        for ref in r["references"]:
            alloue_par_facture[ref["facture"]] = round(
                alloue_par_facture.get(ref["facture"], 0) + ref["montant"], 3)
    detail_factures = [{"facture": f["name"], "reste_avant": f["reste"],
                        "alloue": alloue_par_facture.get(f["name"], 0),
                        "reste_apres": round(
                            f["reste"] - alloue_par_facture.get(f["name"], 0), 3)}
                       for f in retenues]

    if dispense:
        for ligne, pce in zip(lignes, pieces):
            if ligne["mode"] == "Chèque" and not ligne.get("photo"):
                caisse_pieces.tracer_dispense("Payment Entry", pce["payment_entry"])
    frappe.db.commit()
    return {"supplier": supplier, "pieces": pieces, "factures": detail_factures,
            "total_paiements": total, "total_selection": total_selection,
            "restant": round(total_selection - total, 3), "date": date,
            "avertissements": caisse_pieces.avertissements([
                {"mode": l["mode"], "numero": l["numero"], "montant": l["montant"],
                 "photo": l.get("photo")} for l in lignes])}


# ------------------------------------------- traites émises : liste et annulation
#
# Cas d'origine (18-19/12/2026, AQUA SERVICE) : une traite émise depuis « Factures à payer »
# devait être refaite. L'outil ne savait pas l'annuler : l'écriture a été annulée depuis sa
# fiche (ACC-JV-2026-01231), son ordre de paiement est resté « En attente » sur une écriture
# annulée — le débit de l'échéance n'aurait plus été reconnu — puis la traite a été ressaisie à
# la main sans lien aux factures, qui restaient « à payer ».
#
# Désormais : « Factures à payer » liste les traites émises en attente de débit ; « ↩ Annuler »
# annule l'écriture ET l'ordre ensemble, les factures redeviennent dues et la traite se refait
# par le même outil. Une annulation faite depuis la fiche de l'écriture annule aussi l'ordre
# (`je_annuler_ordre_traite`). Un numéro de traite déjà enregistré est refusé.

DOCTYPE_ORDRE = "BRS Ordre de Paiement"
STATUT_ORDRE_ATTENTE = "En attente"
STATUT_ORDRE_ANNULE = "Annule"

#: Ce que « ↩ Annuler » fera d'une traite en attente (fonction pure `etat_traite`).
TRAITE_A_ANNULER = "annuler"      # écriture validée d'un règlement de factures : écriture + ordre
TRAITE_A_RETIRER = "retirer"      # écriture déjà annulée ou disparue : l'ordre seul reste à annuler
TRAITE_DEPENSE = "depense"        # traite d'une dépense de caisse : ne s'annule pas ici


def est_traite_fournisseur(remarque) -> bool:
    """L'écriture d'une traite émise par « Factures à payer » (cf. `_traite_fournisseur`)."""
    return (remarque or "").startswith(PREFIXE_TRAITE_FOURNISSEUR)


def numero_de_l_ordre(periode, cheque_no=None) -> str:
    """Le n° de la traite : la fin de `periode` (« écriture|numéro »), sinon la référence de l'écriture."""
    morceaux = (periode or "").split("|", 1)
    return (morceaux[1] if len(morceaux) == 2 else "").strip() or (cheque_no or "").strip()


def etat_traite(docstatus, remarque) -> str:
    """Fonction pure. `docstatus` None = l'écriture n'existe plus."""
    if docstatus is None or cint(docstatus) != 1:
        return TRAITE_A_RETIRER
    return TRAITE_A_ANNULER if est_traite_fournisseur(remarque) else TRAITE_DEPENSE


def _factures_de_l_ecriture(journal_entry) -> list:
    lignes = frappe.get_all(
        "Journal Entry Account",
        filters={"parent": journal_entry, "parenttype": "Journal Entry", "reference_type": "Purchase Invoice"},
        fields=["reference_name", "debit_in_account_currency"], order_by="idx")
    numeros = {}
    if lignes:
        numeros = dict(frappe.get_all("Purchase Invoice",
                                      filters={"name": ["in", [l.reference_name for l in lignes]]},
                                      fields=["name", "bill_no"], as_list=True))
    return [{"facture": l.reference_name, "bill_no": numeros.get(l.reference_name) or "",
             "montant": flt(l.debit_in_account_currency, 3)} for l in lignes]


def traites_en_attente() -> list:
    """Les traites émises depuis la caisse dont la banque n'a pas encore pris le montant."""
    if not frappe.db.table_exists(DOCTYPE_ORDRE):
        return []
    ordres = frappe.get_all(
        DOCTYPE_ORDRE,
        filters={"source_regle": SOURCE_ORDRE_TRAITE, "type_depense": MODE_TRAITE,
                 "statut": STATUT_ORDRE_ATTENTE},
        fields=["name", "montant", "date_prevue", "beneficiaire", "journal_entry", "periode", "compte_banque"],
        order_by="date_prevue asc, creation asc")
    out = []
    for o in ordres:
        je = frappe.db.get_value("Journal Entry", o.journal_entry,
                                 ["docstatus", "cheque_no", "posting_date", "owner", "user_remark"],
                                 as_dict=True) if o.journal_entry else None
        etat = etat_traite(je.docstatus if je else None, je.user_remark if je else None)
        out.append({
            "ordre": o.name, "journal_entry": o.journal_entry, "etat": etat,
            "banque": banque_du_compte(o.compte_banque or COMPTE_ZITOUNA),
            "fournisseur": o.beneficiaire or "", "numero": numero_de_l_ordre(o.periode, je and je.cheque_no),
            "echeance": o.date_prevue, "montant": flt(o.montant, 3),
            "emise_le": je.posting_date if je else None,
            "par": frappe.utils.get_fullname(je.owner) if je else "",
            "factures": _factures_de_l_ecriture(o.journal_entry) if je else [],
        })
    return out


def traite_deja_emise(numero):
    """L'ordre vivant ou l'écriture validée qui porte déjà ce n° de traite émise — sinon None."""
    numero = (numero or "").strip()
    if not numero:
        return None
    if frappe.db.table_exists(DOCTYPE_ORDRE):
        o = frappe.db.get_value(
            DOCTYPE_ORDRE,
            {"source_regle": SOURCE_ORDRE_TRAITE, "periode": ["like", "%|" + numero],
             "statut": ["!=", STATUT_ORDRE_ANNULE]},
            ["name", "journal_entry", "statut"], as_dict=True)
        if o:
            return {"ordre": o.name, "journal_entry": o.journal_entry, "statut": o.statut}
    # Une traite saisie à la main (hors outil) : même n° en référence, crédit sur le découvert.
    je = frappe.db.sql("""
        SELECT je.name FROM `tabJournal Entry` je
          JOIN `tabJournal Entry Account` a ON a.parent = je.name AND a.parenttype = 'Journal Entry'
         WHERE je.docstatus = 1 AND je.cheque_no = %s
           AND a.account = %s AND a.credit_in_account_currency > 0
         LIMIT 1""", (numero, COMPTE_DECOUVERT))
    return {"ordre": None, "journal_entry": je[0][0], "statut": None} if je else None


def message_traite_deja_emise(numero, deja) -> str:
    """Fonction pure."""
    ou = _("écriture {0}").format(deja.get("journal_entry") or "?")
    if deja.get("ordre"):
        ou += _(", ordre de paiement {0}").format(deja["ordre"])
    if deja.get("statut") and deja["statut"] != STATUT_ORDRE_ATTENTE:
        return _("La traite n° {0} est déjà enregistrée et déjà débitée par la banque ({1}). "
                 "Rien n'a été enregistré.").format(numero, ou)
    if deja.get("ordre"):
        return _("La traite n° {0} est déjà enregistrée ({1}). Pour la refaire, annulez-la d'abord : "
                 "« Factures à payer » → « Traites émises en attente » → « ↩ Annuler ». "
                 "Rien n'a été enregistré.").format(numero, ou)
    return _("La traite n° {0} est déjà enregistrée par une écriture saisie à la main ({1}). Annulez cette "
             "écriture avant de refaire la traite ici. Rien n'a été enregistré.").format(numero, ou)


def _refuser_traite_deja_emise(numero):
    deja = traite_deja_emise(numero)
    if deja:
        frappe.throw(message_traite_deja_emise(numero, deja))


@frappe.whitelist()
def annuler_traite(ordre):
    """Annule une traite émise en attente : son écriture ET son ordre de paiement.

    Les factures qu'elle réglait redeviennent dues et rejoignent « Factures à payer » ; la traite se
    refait ensuite par le même outil (même numéro accepté). Une traite déjà débitée par la banque
    ne s'annule pas ici. Si l'écriture a déjà été annulée depuis sa fiche, seul l'ordre est annulé.
    """
    frappe.only_for(ROLES)
    if not frappe.db.table_exists(DOCTYPE_ORDRE):
        frappe.throw(_("Les ordres de paiement ne sont pas disponibles sur ce site."))
    o = frappe.get_doc(DOCTYPE_ORDRE, ordre, for_update=True)
    if o.source_regle != SOURCE_ORDRE_TRAITE or o.type_depense != MODE_TRAITE:
        frappe.throw(_("{0} n'est pas une traite émise depuis la caisse.").format(o.name))
    if o.statut == STATUT_ORDRE_ANNULE:
        frappe.throw(_("Cette traite est déjà annulée."))
    if o.statut != STATUT_ORDRE_ATTENTE:
        frappe.throw(_("Cette traite a déjà été débitée par la banque : elle ne s'annule plus ici."))

    je = frappe.get_doc("Journal Entry", o.journal_entry) \
        if o.journal_entry and frappe.db.exists("Journal Entry", o.journal_entry) else None
    etat = etat_traite(je.docstatus if je else None, je.user_remark if je else None)
    if etat == TRAITE_DEPENSE:
        frappe.throw(_("Cette traite règle une dépense de caisse, pas des factures d'achat : "
                       "elle ne s'annule pas ici (voir le comptable)."))
    numero = numero_de_l_ordre(o.periode, je and je.cheque_no)
    factures = _factures_de_l_ecriture(je.name) if je else []
    if etat == TRAITE_A_ANNULER:
        je.flags.ignore_permissions = True
        je.cancel()            # `je_annuler_ordre_traite` passe l'ordre à « Annule »
    frappe.db.set_value(DOCTYPE_ORDRE, o.name, "statut", STATUT_ORDRE_ANNULE)

    trace = _("↩ Traite n° {0} ({1}, {2} DT, échéance {3}) annulée depuis la caisse par {4}.").format(
        numero or "?", o.beneficiaire or "?", "%.3f" % flt(o.montant, 3), o.date_prevue,
        frappe.utils.get_fullname(frappe.session.user))
    if etat == TRAITE_A_RETIRER:
        trace += " " + _("L'écriture était déjà annulée : seul l'ordre de paiement restait.")
    o.add_comment("Info", trace)
    if je:
        je.add_comment("Info", trace)
    return {"ordre": o.name, "journal_entry": je.name if je else None, "numero": numero,
            "fournisseur": o.beneficiaire or "", "montant": flt(o.montant, 3),
            "ecriture_annulee": etat == TRAITE_A_ANNULER, "factures": factures}


def je_annuler_ordre_traite(doc, method=None):
    """Journal Entry · on_cancel — l'écriture d'une traite de « Factures à payer » annulée depuis sa
    fiche emporte son ordre de paiement en attente : sinon l'ordre attendrait pour toujours le débit
    d'une traite qui n'existe plus (OP-2026-02535, 18/12/2026).

    Seules ces écritures-là : une dépense réglée par traite est annulée puis RECRÉÉE par d'autres
    circuits (facture saisie, débit bancaire), et son ordre doit lui survivre.
    """
    if not est_traite_fournisseur(doc.get("user_remark")) or not frappe.db.table_exists(DOCTYPE_ORDRE):
        return
    for nom in frappe.get_all(DOCTYPE_ORDRE,
                              filters={"journal_entry": doc.name, "source_regle": SOURCE_ORDRE_TRAITE,
                                       "statut": STATUT_ORDRE_ATTENTE}, pluck="name"):
        frappe.db.set_value(DOCTYPE_ORDRE, nom, "statut", STATUT_ORDRE_ANNULE)
        frappe.get_doc(DOCTYPE_ORDRE, nom).add_comment(
            "Info", _("↩ Écriture {0} annulée par {1} : ordre de paiement annulé avec elle.").format(
                doc.name, frappe.utils.get_fullname(frappe.session.user)))


@frappe.whitelist()
def factures_sans_justificatif():
    """Les factures d'achat soumises depuis le 01-01-2026 SANS AUCUNE pièce
    jointe — la preuve scannée manque, à compléter."""
    frappe.only_for(ROLES)
    return frappe.db.sql("""
        SELECT pi.name, pi.supplier, pi.posting_date, pi.bill_no,
               pi.grand_total, pi.rounded_total, pi.outstanding_amount
        FROM `tabPurchase Invoice` pi
        WHERE pi.docstatus = 1 AND pi.posting_date >= %s
          AND NOT EXISTS (SELECT 1 FROM `tabFile` f
                          WHERE f.attached_to_doctype = 'Purchase Invoice'
                            AND f.attached_to_name = pi.name)
        ORDER BY pi.posting_date DESC""", DATE_SUIVI_ACHATS, as_dict=True)


@frappe.whitelist()
def factures_bl():
    """TOUS les achats capturés sur bon de livraison (fiches est_bl), quel que
    soit leur statut — pour la fusion en facture globale."""
    frappe.only_for(ROLES)
    rows = _pieces_fas(frappe.get_all(
        "Facture Achat a Saisir",
        filters={"est_bl": 1},
        fields=["name", "statut", "fournisseur", "supplier", "montant",
                "numero_facture", "date_facture", "mode_paiement",
                "numero_bl", "journal_entry", "journal_entries",
                "purchase_order", "purchase_receipt", "purchase_invoice",
                "creation"],
        order_by="creation desc"))
    # la facture ne peut naître que de commandes SOUMISES : le dialogue ne
    # rend cochables que celles-là (brouillon = badge distinct).
    pos = [r.purchase_order for r in rows if r.purchase_order]
    docstatus = {}
    if pos:
        docstatus = {p.name: p.docstatus for p in frappe.get_all(
            "Purchase Order", filters={"name": ["in", pos]},
            fields=["name", "docstatus"])}
    for r in rows:
        r["po_docstatus"] = docstatus.get(r.purchase_order)
    return rows


# --------------------------------------------- BL -> reçu d'achat -> facture
#
# Décision utilisateur 24/08 : un achat SANS facture (BL) devient un REÇU
# D'ACHAT ERPNext (le comptable y saisit les articles depuis la photo — le
# stock entre à la réception), et la facture d'achat se crée nativement depuis
# UN OU PLUSIEURS reçus (« Obtenir les articles depuis > Reçu d'achat »).
# Un paiement ne peut PAS référencer un reçu (pas d'encours) : l'avance de
# caisse reste sur la fiche BL, et devient un paiement DE LA FACTURE à sa
# soumission (mécanisme _remplacer_avance_par_paiement).


def pr_lier_fiche_caisse(doc, method=None):
    """Purchase Receipt on_update/on_submit : le reçu créé depuis une fiche BL
    (champ custom_fiche_caisse, posé par la page Caisse) se lie à sa fiche et
    reçoit son justificatif."""
    nom = doc.get("custom_fiche_caisse")
    if not nom or not frappe.db.exists("Facture Achat a Saisir", nom):
        return
    frappe.db.set_value("Facture Achat a Saisir", nom,
                        "purchase_receipt", doc.name, update_modified=False)
    _copier_justificatifs(nom, "Purchase Receipt", doc.name)


def pr_detacher_fiche_caisse(doc, method=None):
    """Purchase Receipt on_cancel : la fiche BL redevient sans reçu."""
    nom = frappe.db.get_value("Facture Achat a Saisir",
                              {"purchase_receipt": doc.name}, "name")
    if nom:
        frappe.db.set_value("Facture Achat a Saisir", nom,
                            "purchase_receipt", "", update_modified=False)


def po_lier_fiche_caisse(doc, method=None):
    """Purchase Order on_update : la commande créée depuis une fiche BL
    (custom_fiche_caisse) se lie à sa fiche et reçoit son justificatif."""
    nom = doc.get("custom_fiche_caisse")
    if not nom or not frappe.db.exists("Facture Achat a Saisir", nom):
        return
    frappe.db.set_value("Facture Achat a Saisir", nom,
                        "purchase_order", doc.name, update_modified=False)
    _copier_justificatifs(nom, "Purchase Order", doc.name)


def po_convertir_avances(doc, method=None):
    """Purchase Order on_submit : l'avance de caisse du BL devient un PAIEMENT
    LIÉ À LA COMMANDE (avance fournisseur native) — « comme pour la facture
    d'achat », décision utilisateur 24/08. À la facture (créée depuis une ou
    plusieurs commandes), ces avances s'allouent automatiquement. Le REÇU
    d'achat est généré dans la foulée (la marchandise du BL est déjà livrée)."""
    po_lier_fiche_caisse(doc)
    total = flt(doc.get("rounded_total") or doc.grand_total, 3)
    from customization_app import caisse_stock_partiel as S
    for nom in frappe.get_all("Facture Achat a Saisir",
                              filters={"purchase_order": doc.name}, pluck="name"):
        if S.avance_en_journal(nom):
            continue   # part stock d'une dépense : l'avance est une écriture SUR la commande
        deja = flt(frappe.db.sql("""
            select sum(allocated_amount) from `tabPayment Entry Reference`
            where reference_doctype = 'Purchase Order' and reference_name = %s
              and docstatus = 1""", doc.name)[0][0], 3)
        _avances_en_paiements(nom, "Purchase Order", doc.name,
                              total, deja, doc.company or COMPANY)
    _po_recu_auto(doc)


def _po_recu_auto(doc):
    """Génère et soumet le reçu d'achat d'une commande née du pipeline caisse
    (décision utilisateur 24/08) : le BL prouve que la marchandise est LIVRÉE —
    le stock entre à la soumission de la commande, pas à la facture. Un échec
    ne bloque jamais la commande (avertissement + journal)."""
    nom = doc.get("custom_fiche_caisse")
    if not nom or not frappe.db.exists("Facture Achat a Saisir", nom):
        return
    if frappe.db.get_value("Facture Achat a Saisir", nom, "purchase_receipt"):
        return
    try:
        from erpnext.buying.doctype.purchase_order.purchase_order import (
            make_purchase_receipt)
        pr = make_purchase_receipt(doc.name)
        pr.custom_fiche_caisse = nom
        if frappe.db.get_value("Facture Achat a Saisir", nom, "depense_a_payer") or not flt(doc.get("total_taxes_and_charges")):
            # Part stock d'une dépense : comme sa commande, la réception est SANS TVA (25/11/2026 : MAT-PRE-2026-00010
            # avait repris 1,663 de TVA du modèle de l'article). De même pour toute commande SANS taxe (26/11/2026 : les
            # articles reçus par une facture d'achat de la caisse — la TVA est sur la facture, caisse_facture_bl).
            from customization_app import caisse_stock_partiel as S
            S._sans_taxes(pr)
        pr.flags.ignore_permissions = True
        pr.insert()
        pr.submit()   # les hooks PR lient la fiche + copient le justificatif
        frappe.msgprint(_("📦 Reçu d'achat {0} généré et soumis — le stock est "
                          "entré.").format(pr.name), alert=True, indicator="green")
    except Exception:
        frappe.log_error(title="Caisse: échec reçu auto",
                         message=frappe.get_traceback())
        frappe.msgprint(_("⚠️ Le reçu d'achat n'a pas pu être généré "
                          "automatiquement — créez-le depuis la commande "
                          "(Créer > Reçu d'achat)."), indicator="orange")


def po_detacher_fiche_caisse(doc, method=None):
    """Purchase Order on_cancel : la fiche encore « À saisir » se détache.
    Les paiements d'avance déjà créés restent (l'argent est sorti) — ils
    redeviennent des avances fournisseur non allouées."""
    for nom in frappe.get_all("Facture Achat a Saisir",
                              filters={"purchase_order": doc.name,
                                       "statut": "À saisir"}, pluck="name"):
        frappe.db.set_value("Facture Achat a Saisir", nom,
                            "purchase_order", "", update_modified=False)


@frappe.whitelist()
def creer_facture_depuis_commandes(fiches):
    """UNE facture d'achat (brouillon) née de PLUSIEURS commandes BL du même
    fournisseur — sélection faite dans « 📦 Achats BL » de la page Caisse. Les
    avances liées aux commandes sont tirées dans la facture (allocation à la
    soumission). Le comptable complète (n° facture fournisseur…) puis soumet."""
    frappe.only_for(ROLES)
    fiches = json.loads(fiches) if isinstance(fiches, str) else (fiches or [])
    pos = []
    for nom in fiches:
        # Lecture VERROUILLANTE (25/11/2026) : une dépense qui solde ce BL au même moment se sérialise avec nous, et le
        # BL qu'elle a couvert (« Saisie ») n'est jamais facturé une 2e fois.
        valeurs = frappe.db.get_value("Facture Achat a Saisir", nom, ["purchase_order", "statut"], for_update=True)
        if not valeurs:
            frappe.throw(_("La fiche {0} n'existe pas.").format(nom))
        po, statut = valeurs
        if statut != "À saisir":
            frappe.throw(_("La fiche {0} est « {1} » : sa facture est déjà saisie (dépense de caisse ou facture "
                           "d'achat).").format(nom, statut))
        if not po:
            frappe.throw(_("La fiche {0} n'a pas encore de commande d'achat.").format(nom))
        if frappe.db.get_value("Purchase Order", po, "docstatus") != 1:
            frappe.throw(_("La commande {0} doit être soumise d'abord.").format(po))
        if po not in pos:
            pos.append(po)
    if not pos:
        frappe.throw(_("Cochez au moins un BL avec commande."))
    suppliers = {frappe.db.get_value("Purchase Order", po, "supplier") for po in pos}
    if len(suppliers) > 1:
        frappe.throw(_("Toutes les commandes doivent être du même fournisseur."))

    from erpnext.buying.doctype.purchase_order.purchase_order import (
        make_purchase_invoice as pi_depuis_commande)
    from erpnext.stock.doctype.purchase_receipt.purchase_receipt import (
        make_purchase_invoice as pi_depuis_recu)
    # Quand le reçu d'achat existe (généré automatiquement à la soumission de
    # la commande), la facture se construit DEPUIS LE REÇU : le stock est déjà
    # entré, la garde BRS laissera update_stock décoché. Sinon, depuis la
    # commande (le stock entrera à la facture).
    pi = None
    for po in pos:
        pr = frappe.db.get_value(
            "Facture Achat a Saisir",
            {"purchase_order": po, "purchase_receipt": ["is", "set"]},
            "purchase_receipt")
        if pr and frappe.db.get_value("Purchase Receipt", pr, "docstatus") == 1:
            pi = pi_depuis_recu(pr, target_doc=pi)
        else:
            pi = pi_depuis_commande(po, target_doc=pi)
    # update_stock : la politique BRS (corriger_stock) tranche — coché quand la
    # facture entre la marchandise (pas de reçu), décoché si des reçus existent.
    pi.run_method("set_missing_values")
    # Sans arrondi (10/11/2026) : une avance de 71,116 sur une facture arrondie à 71,000 se coupait
    # en deux lignes, 71,000 sur la facture et 0,116 laissés sur la commande.
    pi.disable_rounded_total = 1
    pi.calculate_taxes_and_totals()
    # échéancier obligatoire sur ce site (Payment Schedule.mode_of_payment reqd)
    pi.set("payment_schedule", [])
    pi.append("payment_schedule", {
        "due_date": pi.due_date or nowdate(), "invoice_portion": 100,
        "payment_amount": flt(pi.rounded_total or pi.grand_total, 3),
        "mode_of_payment": "Espèces"})
    try:
        pi.set_advances()   # tire les avances liées aux commandes
    except Exception:
        pass
    pi.flags.ignore_permissions = True
    pi.insert()
    frappe.db.commit()
    return {"purchase_invoice": pi.name, "commandes": pos}


@frappe.whitelist()
def bls_en_attente(supplier):
    """Les BL de ce fournisseur encore en attente d'une facture — pour le bouton
    « Rattacher des BL » du formulaire Purchase Invoice."""
    frappe.only_for(ROLES)
    if not supplier:
        return []
    return frappe.get_all(
        "Facture Achat a Saisir",
        filters={"supplier": supplier, "est_bl": 1, "statut": "À saisir",
                 "purchase_invoice": ["is", "not set"]},
        fields=["name", "numero_bl", "montant", "date_facture", "description",
                "mode_paiement", "creation"],
        order_by="creation asc")


@frappe.whitelist()
def rattacher_bls(purchase_invoice, fiches):
    """Rattache des fiches BL (sélection manuelle) à une facture d'achat en
    BROUILLON. À la soumission de la facture, chaque fiche passera « Saisie » et
    chaque avance deviendra un paiement référençant la facture."""
    frappe.only_for(ROLES)
    fiches = json.loads(fiches) if isinstance(fiches, str) else (fiches or [])
    doc = frappe.get_doc("Purchase Invoice", purchase_invoice)
    if doc.docstatus != 0:
        frappe.throw(_("Le rattachement de BL se fait sur une facture en brouillon."))
    lies = []
    for nom in fiches:
        f = frappe.db.get_value(
            "Facture Achat a Saisir", nom,
            ["supplier", "statut", "purchase_invoice", "est_bl"], as_dict=True, for_update=True)
        if not f or not f.est_bl or f.statut != "À saisir" or f.purchase_invoice:
            continue
        if f.supplier != doc.supplier:
            frappe.throw(_("Le BL {0} appartient à un autre fournisseur.").format(nom))
        frappe.db.set_value("Facture Achat a Saisir", nom,
                            "purchase_invoice", doc.name, update_modified=False)
        _copier_justificatifs(nom, "Purchase Invoice", doc.name)
        lies.append(nom)
    frappe.db.commit()
    return {"rattaches": lies}


def pi_lier_fiche_caisse(doc, method=None):
    """Purchase Invoice on_update / on_submit : rattache la facture à sa fiche de
    caisse et fait SUIVRE LE JUSTIFICATIF capturé (le scan de la caisse est la
    preuve de la facture — décision utilisateur 2026-08-20). Une facture sans
    fiche passe sans bruit : toutes les factures d'achat ne viennent pas de la
    caisse.

    ⚠️ APRÈS L'ENREGISTREMENT, JAMAIS AU `validate`. Au validate la facture
    n'existe pas encore : une insertion qui échoue plus loin (un champ
    obligatoire manquant, par exemple) laissait la fiche pointer vers un numéro
    de facture qui n'a jamais été créé — le même piège que les justificatifs
    fantômes vus le 20/08/2026."""
    nom = _fiche_de(doc)
    if nom:
        frappe.db.set_value("Facture Achat a Saisir", nom, "purchase_invoice", doc.name,
                            update_modified=False)
        _copier_justificatifs(nom, "Purchase Invoice", doc.name)
    # les fiches BL dont le REÇU D'ACHAT alimente cette facture (« Obtenir les
    # articles depuis > Reçu d'achat ») se rattachent aussi : leur avance
    # deviendra un paiement de la facture à la soumission.
    prs = {it.purchase_receipt for it in (doc.get("items") or [])
           if it.get("purchase_receipt")}
    pos = {it.purchase_order for it in (doc.get("items") or [])
           if it.get("purchase_order")}
    for champ, refs in (("purchase_receipt", prs), ("purchase_order", pos)):
        if not refs:
            continue
        for fr in frappe.get_all(
                "Facture Achat a Saisir",
                filters={champ: ["in", list(refs)],
                         "statut": "À saisir",
                         "purchase_invoice": ["is", "not set"]},
                pluck="name"):
            frappe.db.set_value("Facture Achat a Saisir", fr,
                                "purchase_invoice", doc.name, update_modified=False)
            _copier_justificatifs(fr, "Purchase Invoice", doc.name)


def _remplacer_avance_par_paiement(doc, fiche_nom):
    """L'avance de la fiche devient le(s) paiement(s) de CETTE facture."""
    total = flt(doc.get("rounded_total") or doc.grand_total, 3)
    deja = flt(frappe.db.sql("""
        select sum(allocated_amount) from `tabPayment Entry Reference`
        where reference_doctype = 'Purchase Invoice' and reference_name = %s
          and docstatus = 1""", doc.name)[0][0], 3)
    return _avances_en_paiements(fiche_nom, "Purchase Invoice", doc.name,
                                 total, deja, doc.company or COMPANY)


def _avances_en_paiements(fiche_nom, ref_dt, ref_name, total, deja, company):
    """Les écritures d'avance de la fiche deviennent de VRAIS paiements
    référençant `ref_name` — une FACTURE d'achat, ou une COMMANDE d'achat
    (avance fournisseur native, décision utilisateur 24/08).

    ⚠️ POURQUOI REMPLACER PLUTÔT QU'AJOUTER (décision utilisateur 2026-08-20).
    L'écriture posée en caisse (Cr Espèces ou banque / Dr Créditeurs) constate la
    sortie d'argent mais ne se rattache à rien : la facture d'achat saisie plus
    tard restait « impayée » et l'avance « non allouée », les deux se regardant
    au solde du fournisseur sans jamais se solder. Un Payment Entry, lui, PORTE
    la référence de la facture : il l'éteint. On détruit donc l'écriture — même
    montant, même date, même compte, même mode — et on crée le paiement.

    ⚠️ ATOMIQUE PAR CONSTRUCTION : aucun commit ici. Tout se joue dans la
    transaction de soumission de la facture — si la création du paiement échoue,
    la destruction de l'écriture est annulée avec la soumission elle-même.
    """
    f = frappe.db.get_value("Facture Achat a Saisir", fiche_nom,
                            ["journal_entry", "journal_entries", "supplier",
                             "mode_paiement"], as_dict=True)
    jes = []
    if f.journal_entry:
        jes.append(f.journal_entry)
    try:
        jes += [x for x in (json.loads(f.journal_entries or "[]") or [])
                if x not in jes]
    except Exception:
        pass
    jes = [j for j in jes if frappe.db.exists("Journal Entry", j)]
    supplier = f.supplier
    if not (jes and supplier):
        return None

    # ⚠️ CE QUE LA PIÈCE DOIT ENCORE, CALCULÉ, PAS RELU (`total` − `deja`
    # fournis par l'appelant) : à la soumission `outstanding_amount` n'est pas
    # encore posé — s'y fier donnait 0 et ERPNext refusait le paiement.
    restant = max(0.0, flt(total - deja, 3))

    pes = []
    # PLUSIEURS écritures d'avance possibles (fiche née de plusieurs BL) ; dans
    # chaque écriture, PLUSIEURS lignes créditées possibles (paiement
    # fractionné) : un Payment Entry par ligne, chacun sur son compte.
    a_traiter = []
    for je_nom in jes:
        je = frappe.get_doc("Journal Entry", je_nom)
        if je.docstatus == 2:
            continue
        # ⚠️ LA LIGNE DE RETENUE N'EST PAS UN PAIEMENT. Quand la caisse a retenu à la source, l'écriture
        # crédite aussi le compte de retenue : cette part n'a pas été versée au fournisseur, et la facture
        # porte sa propre ligne de retenue (bank_retenue_sync). En faire un Payment Entry doublait le
        # règlement — ACC-PINV-2026-00121, « chèque » de 50 DT en plus du chèque de 4 841 (31/10/2026).
        compte_retenue = _compte_retenue()
        credits = [(l.account, flt(l.credit_in_account_currency, 3))
                   for l in je.accounts if flt(l.credit_in_account_currency) > 0 and l.account != compte_retenue]
        if not credits:
            continue
        date = je.posting_date
        mode = je.get("mode_of_payment") or f.mode_paiement
        reference = je.get("cheque_no") or ""
        remarque = je.get("user_remark") or ""
        je.flags.ignore_permissions = True
        je.flags.ignore_links = True
        # AVANT la suppression : `delete_doc` emporte les pièces jointes de l'écriture, et le
        # fichier du disque avec — la photo du chèque était perdue (22/10/2026, ACC-JV-2026-00924).
        fichiers = _sauver_pieces_jointes(je_nom, ref_dt, ref_name)
        je.cancel()
        frappe.delete_doc("Journal Entry", je_nom, ignore_permissions=True, force=True)
        banque, traites = pieces_bancaires(remarque), parser_traites(remarque)
        a_traiter += [(compte, montant, date, mode, reference, remarque,
                       piece_de_ligne(compte, montant, banque, traites), fichiers)
                      for compte, montant in credits]

    for (compte_paiement, montant, date, mode, reference, remarque, piece,
         fichiers) in a_traiter:
        if montant <= 0:
            continue
        alloue = min(montant, restant)
        restant = flt(restant - alloue, 3)
        pe = frappe.new_doc("Payment Entry")
        pe.payment_type = "Pay"
        pe.party_type = "Supplier"
        pe.party = supplier
        pe.company = company or COMPANY
        pe.posting_date = date
        # ⚠️ Payment Entry.mode_of_payment est OBLIGATOIRE sur ce site (property
        # setter). Ligne espèces → Espèces ; ligne banque → le mode de la fiche
        # s'il est bancaire, sinon Chèque si l'écriture en portait un, sinon carte.
        if compte_paiement == COMPTE_ESPECES:
            pe.mode_of_payment = "Espèces"
        elif piece[0]:
            pe.mode_of_payment = piece[0]
        elif mode in ("Chèque", "Carte de crédit"):
            pe.mode_of_payment = mode
        else:
            pe.mode_of_payment = "Chèque" if "Chq N°" in (remarque or "") else "Carte de crédit"
        pe.paid_from = compte_paiement
        pe.paid_to = COMPTE_CREDITEURS
        pe.paid_amount = montant
        pe.received_amount = montant
        pe.source_exchange_rate = 1
        pe.target_exchange_rate = 1
        # ⚠️ LE N° DU CHÈQUE (ou de la traite, la référence du virement), PAS LE LIBELLÉ DE
        # L'ÉCRITURE. Le libellé « Dépense caisse — … » finissait en référence et le n° de
        # chèque n'était plus nulle part : ERPNext réécrivait aussi la remarque qui le portait
        # (22/10/2026, ACC-PAY-2026-08004, chèque 4001054). L'identification bancaire cherche
        # le chèque dans la référence.
        pe.reference_no = piece[1] or reference or ref_name
        pe.reference_date = date
        pe.remarks = remarque or reference
        pe.custom_remarks = 1          # sinon ERPNext remplace la remarque par la sienne
        # Une pièce déjà soldée par ailleurs ne peut rien recevoir : le paiement
        # existe quand même (l'argent est sorti), mais il reste non alloué sur le
        # compte du fournisseur au lieu de faire échouer la soumission.
        if alloue > 0.001:
            pe.append("references", {"reference_doctype": ref_dt,
                                     "reference_name": ref_name,
                                     "allocated_amount": alloue})
        pe.flags.ignore_permissions = True
        pe.insert()
        pe.submit()
        pes.append(pe.name)
        for fichier in fichiers:
            _joindre(fichier, "Payment Entry", pe.name)

    if not pes:
        return None
    frappe.db.set_value("Facture Achat a Saisir", fiche_nom,
                        {"payment_entry": pes[0],
                         "payment_entries": json.dumps(pes),
                         "journal_entry": "", "journal_entries": ""},
                        update_modified=False)
    for pe_nom in pes:
        _copier_justificatifs(fiche_nom, "Payment Entry", pe_nom)
    return pes[0]


def pi_marquer_fiche_saisie(doc, method=None):
    """Purchase Invoice on_submit : la fiche de caisse est comptabilisée, et
    l'écriture d'avance de la caisse devient le paiement de CETTE facture.

    Le rattachement est refait ici : une facture créée ET soumise d'un trait ne
    passe pas par `on_update`."""
    pi_lier_fiche_caisse(doc)
    # TOUTES les fiches rattachées — la fiche « facture » ET les BL couverts par
    # cette facture : chacune passe « Saisie », chaque avance devient un paiement.
    from customization_app import caisse_stock_partiel as S
    for nom in _fiches_de(doc):
        frappe.db.set_value("Facture Achat a Saisir", nom, "statut", "Saisie",
                            update_modified=False)
        if S.avance_en_journal(nom):
            # Part stock d'une dépense : l'avance (écriture sur la commande) s'est imputée par
            # `set_advances`. La facture finale pose son numéro sur la dépense du BL.
            dap = frappe.db.get_value("Facture Achat a Saisir", nom, "depense_a_payer")
            if dap and frappe.db.exists("Depense A Payer", dap) and doc.get("bill_no"):
                frappe.db.set_value("Depense A Payer", dap, {"numero_facture": doc.bill_no,
                                                              "date_facture": doc.get("bill_date")},
                                    update_modified=False)
                frappe.get_doc("Depense A Payer", dap).add_comment(
                    "Comment", _("🧾 Facture d'achat {0} (n° {1}) — couvre la part stock de ce BL.")
                    .format(doc.name, doc.bill_no))
            continue
        _remplacer_avance_par_paiement(doc, nom)
    # L'ÉCRAN (26/11/2026 : « pourquoi, quand j'ai validé, c'est devenu Impayé ? »). Le paiement vient d'être posé en
    # base, APRÈS que la facture en mémoire a calculé son état : le formulaire recevait « Impayé » et ne montrait
    # « Payé » qu'après un rechargement. La facture renvoyée porte maintenant l'état d'après le paiement.
    etat = frappe.db.get_value("Purchase Invoice", doc.name, ["outstanding_amount", "status"], as_dict=True)
    if etat:
        doc.outstanding_amount = etat.outstanding_amount
        doc.status = etat.status


def pi_rouvrir_fiche(doc, method=None):
    """Purchase Invoice on_cancel : la fiche repart dans la file « À saisir ».

    ⚠️ LE PAIEMENT CRÉÉ À LA SOUMISSION EST ANNULÉ AVEC ELLE. Il ne référence
    qu'elle : le laisser vivant laisserait un règlement rattaché à une facture
    annulée, et l'argent sorti sans contrepartie. La fiche garde sa trace (le
    paiement annulé reste consultable) et repart dans la file."""
    for nom in _fiches_de(doc):
        f = frappe.db.get_value("Facture Achat a Saisir", nom,
                                ["payment_entry", "payment_entries"], as_dict=True)
        pes = []
        try:
            pes = json.loads(f.payment_entries or "[]") or []
        except Exception:
            pass
        if f.payment_entry and f.payment_entry not in pes:
            pes.append(f.payment_entry)
        for pe_nom in pes:
            if pe_nom and frappe.db.exists("Payment Entry", pe_nom):
                pe = frappe.get_doc("Payment Entry", pe_nom)
                if pe.docstatus == 1:
                    pe.flags.ignore_permissions = True
                    pe.cancel()
        frappe.db.set_value("Facture Achat a Saisir", nom,
                            {"statut": "À saisir", "purchase_invoice": ""},
                            update_modified=False)


# ------------------------------------------------ erreur de saisie : « Espèces » au lieu de « Pas payé »


def _pieces_de_fiche(f):
    """(écritures d'avance, paiements) désignés par une fiche — champs simples + listes JSON."""
    jes, pes = [], []
    for champ, liste, cible in (("journal_entry", "journal_entries", jes),
                                ("payment_entry", "payment_entries", pes)):
        if f.get(champ):
            cible.append(f.get(champ))
        try:
            cible += [x for x in (json.loads(f.get(liste) or "[]") or []) if x and x not in cible]
        except Exception:
            pass
    return jes, pes


def resume_bascule(mode, jes, pes):
    """Le texte de la trace d'une bascule vers « Pas payé » (pur)."""
    parts = [_("Mode « {0} » → « Pas payé » (erreur de saisie en caisse)").format(mode or "—")]
    if jes:
        parts.append(_("écriture(s) d'avance supprimée(s) : {0}").format(", ".join(jes)))
    if pes:
        parts.append(_("paiement(s) annulé(s) : {0}").format(", ".join(pes)))
    return " — ".join(parts)


@frappe.whitelist()
def basculer_pas_paye(fiche):
    """L'employé a saisi « Espèces » (ou chèque, carte…) alors que la facture n'était PAS payée :
    la fiche passe « Pas payé » en gardant la même fiche et la même facture d'achat.

    - fiche encore « À saisir » : l'écriture d'avance de caisse (Cr Espèces… / Dr Créditeurs) est
      annulée et supprimée — comme le fait la soumission de la facture — la sortie de caisse
      disparaît du rapport du jour, ce qui est la réalité ;
    - facture déjà saisie : le(s) paiement(s) né(s) de l'avance sont ANNULÉS (gardés en trace) ;
      la facture redevient due et rejoint « Factures à payer », où elle sera réglée le jour où
      elle le sera vraiment.
    Une traite n'est pas basculée : son ordre de paiement BRS suit sa propre vie."""
    frappe.only_for(ROLES)
    f = frappe.get_doc("Facture Achat a Saisir", fiche)
    if f.mode_paiement == MODE_PAS_PAYE:
        frappe.throw(_("La fiche est déjà « Pas payé »."))
    jes, pes = _pieces_de_fiche(f)
    jes = [j for j in jes if frappe.db.exists("Journal Entry", j)]
    pes = [p for p in pes if frappe.db.exists("Payment Entry", p)]
    if jes and frappe.db.exists("BRS Ordre de Paiement", {"source_regle": SOURCE_ORDRE_TRAITE,
                                                       "periode": ["like", "%s|%%" % jes[0]]}):
        frappe.throw(_("Cette fiche a été réglée par traite : annulez d'abord son ordre de paiement."))
    if f.purchase_order and not pes and not jes:
        frappe.throw(_("Aucune avance ni paiement à défaire sur cette fiche."))

    for je_nom in jes:
        je = frappe.get_doc("Journal Entry", je_nom)
        if je.docstatus == 1:
            je.flags.ignore_permissions = True
            je.flags.ignore_links = True
            je.cancel()
        frappe.delete_doc("Journal Entry", je_nom, ignore_permissions=True, force=True)
    for pe_nom in pes:
        pe = frappe.get_doc("Payment Entry", pe_nom)
        if pe.docstatus == 1:
            pe.flags.ignore_permissions = True
            pe.cancel()

    trace = resume_bascule(f.mode_paiement, jes, pes)
    ancien = f.mode_paiement
    frappe.db.set_value("Facture Achat a Saisir", f.name,
                        {"mode_paiement": MODE_PAS_PAYE, "journal_entry": "", "journal_entries": "",
                         "payment_entry": "", "payment_entries": ""}, update_modified=False)
    f.add_comment("Info", "🔁 " + trace)
    if f.purchase_invoice:
        frappe.get_doc("Purchase Invoice", f.purchase_invoice).add_comment(
            "Info", "🔁 " + trace + " — " + _("fiche de caisse {0}").format(f.name))
    return {"fiche": f.name, "ancien_mode": ancien, "ecritures": jes, "paiements": pes,
            "purchase_invoice": f.purchase_invoice}


# ---------------------------------------------------------------- voir le document à saisir

#: Les pièces qu'on sait afficher côté navigateur. Un .docx ne s'ouvre pas dans un onglet.
_AFFICHABLES = (".pdf", ".png", ".jpg", ".jpeg", ".webp", ".gif")

#: Où la fiche de la file range le document, selon la pièce que le comptable est en train de
#: saisir. C'est le seul chemin de retour : la fiche pointe la pièce, jamais l'inverse.
_CHAMP_FICHE = {
    "Purchase Invoice": "purchase_invoice",
    "Purchase Order": "purchase_order",
    "Purchase Receipt": "purchase_receipt",
}


@frappe.whitelist()
def scans_a_saisir(doctype, name=None, fiche=None, bill_no=None, supplier=None):
    """Les scans à consulter pendant la saisie d'une facture ou d'une commande d'achat.

    ⚠️ LE SCAN N'EST PAS SUR LA PIÈCE QU'ON SAISIT. Il a été pris en caisse et attaché à la
    fiche de la file (« Facture Achat a Saisir ») ; la facture d'achat, elle, naît vide. Sans ce
    détour, le bouton n'aurait rien à montrer au moment précis où on en a besoin — la fiche
    pointe la pièce, jamais l'inverse, d'où la recherche à l'envers.
    """
    frappe.only_for(ROLES)
    vus, out = set(), []

    def ajouter(dt, dn, origine):
        for f in frappe.get_all("File",
                                filters={"attached_to_doctype": dt, "attached_to_name": dn},
                                fields=["name", "file_name", "file_url"], order_by="creation"):
            nom = (f.file_name or "").lower()
            if not nom.endswith(_AFFICHABLES) or f.file_url in vus:
                continue
            vus.add(f.file_url)
            out.append({"nom": f.file_name, "url": f.file_url, "origine": origine,
                        "pdf": nom.endswith(".pdf")})

    if name:
        ajouter(doctype, name, _("pièce en cours"))

    fiches = []
    # 1. La fiche que la pièce désigne (le bouton « Créer la commande d'achat » la pose dans
    #    `custom_fiche_caisse`, et elle vaut même avant enregistrement).
    if fiche and frappe.db.exists("Facture Achat a Saisir", fiche):
        fiches.append(fiche)
    # 2. La fiche qui désigne la pièce, une fois celle-ci enregistrée et appariée.
    champ = _CHAMP_FICHE.get(doctype)
    if champ and name:
        fiches += frappe.get_all("Facture Achat a Saisir", filters={champ: name}, pluck="name")
    # 3. ⚠️ ET LE CAS QUI COMPTE VRAIMENT : LA FACTURE PAS ENCORE ENREGISTRÉE. Le bouton
    #    « Créer la facture d'achat » ne transmet que fournisseur, n° et date — aucun lien. Or
    #    c'est PENDANT la frappe qu'on a besoin de voir le scan, pas après. On retrouve donc la
    #    fiche par son n° de facture, celui-là même que le bouton vient de préremplir.
    if not fiches and (bill_no or "").strip():
        filtres = {"numero_facture": (bill_no or "").strip(), "statut": "À saisir"}
        if supplier:
            filtres["supplier"] = supplier
        fiches += frappe.get_all("Facture Achat a Saisir", filters=filtres, pluck="name")

    for nom in dict.fromkeys(fiches):
        ajouter("Facture Achat a Saisir", nom, _("file d'attente {0}").format(nom))
    return {"scans": out}


# ═══════════════════════════════════════════════════════════════════════════════════════════
# CORRIGER UNE DÉPENSE FACTURÉE A POSTERIORI (décision utilisateur 30/10/2026)
# ═══════════════════════════════════════════════════════════════════════════════════════════
# Cas d'origine : ACC-JV-2026-00954, chèque 4001060 émis net de retenue (4 666,266) pour une
# écriture passée au brut (4 713,400) ; et ACC-JV-2026-00937, chèque 4001056 débité 841,100 pour
# une écriture de 4 891,000. Jusqu'ici, corriger voulait dire annuler et amender l'écriture à la
# main — sans que la fiche de la file, la photo, la remarque lue par les certificats ni
# l'identification bancaire ne suivent.
#
# Le bouton « ✏️ Corriger » du rapport rouvre la fenêtre de saisie PRÉ-REMPLIE depuis l'écriture
# (relue par `lire_saisie`), et `corriger` rejoue `creer` avec les valeurs corrigées : mêmes
# contrôles de retenue, même remarque, même convention « Chq N° ». L'ancienne écriture est
# ANNULÉE PUIS SUPPRIMÉE (demande utilisateur 30/10/2026 : trois corrections d'affilée laissaient
# trois écritures annulées dans la liste) — la trace vit dans la remarque de la nouvelle
# (« Corrige l'écriture … ») et dans les commentaires de la fiche ; la fiche existante est mise à
# jour, jamais recréée ; les mouvements bancaires qui désignaient l'ancienne passent sur la nouvelle.

#: Les types que l'outil sait corriger : ceux qui portent une facture et une retenue.
TYPES_CORRIGEABLES = TYPES_PAIEMENT_NET

_RX_SAISIE_TYPE = re.compile(r"Type : (.+)")
_RX_SAISIE_FOURNISSEUR = re.compile(r"Fournisseur : (.+)")
_RX_SAISIE_FACTURE = re.compile(r"Facture n° (\S+)")
_RX_SAISIE_BL = re.compile(r"BL n° (\S+)")
_RX_SAISIE_CHEQUE = re.compile(r"Chq N° (?P<numero>\d+)(?: - Bq (?P<banque>[^\n|]+))?")
_RX_SAISIE_CORRIGE = re.compile(r"Corrige l'écriture (\S+)")
_RX_SAISIE_BANQUE = re.compile(re.escape(MENTION_BANQUE) + r"(\S+)")


def lire_saisie(cheque_no, remarque, lignes) -> dict:
    """Ce que la fenêtre de saisie a produit, RELU sur l'écriture. Fonction pure.

    `lignes` : [{account, debit, credit}] de l'écriture. Inverse de `creer` pour les champs que
    la fenêtre connaît : type, description, fournisseur, n° de facture, montant TTC, retenue,
    montant réellement payé (crédit banque), mode, n° de chèque, banque, TVA, compte de charge.
    """
    remarque = remarque or ""
    cheque_no = cheque_no or ""
    description = cheque_no
    for prefixe in (PREFIXE_CAISSE, PREFIXE_A_PAYER):
        if description.startswith(prefixe):
            description = description[len(prefixe):]
    m = _RX_SAISIE_TYPE.search(remarque)
    out = {"type_depense": m.group(1).strip() if m else "",
           "description": description.strip(), "fournisseur": "", "numero_facture": "",
           "numero_bl": "", "est_bl": 0, "corrige": ""}
    m = _RX_SAISIE_FOURNISSEUR.search(remarque)
    if m:
        out["fournisseur"] = m.group(1).strip()
    m = _RX_SAISIE_FACTURE.search(remarque)
    if m:
        out["numero_facture"] = m.group(1).strip()
    m = _RX_SAISIE_BL.search(remarque)
    if m:
        out["numero_bl"], out["est_bl"] = m.group(1).strip(), 1
    m = _RX_SAISIE_CORRIGE.search(remarque)
    if m:
        out["corrige"] = m.group(1).strip()

    compte_retenue = _compte_retenue()
    credits = [l for l in (lignes or []) if flt(l.get("credit")) > 0]
    debits = [l for l in (lignes or []) if flt(l.get("debit")) > 0]
    out["montant"] = flt(sum(flt(l.get("debit")) for l in debits), 3)
    out["retenue"] = flt(sum(flt(l.get("credit")) for l in credits
                             if l.get("account") == compte_retenue), 3)
    out["paye_banque"] = flt(sum(flt(l.get("credit")) for l in credits
                                 if est_compte_banque(l.get("account"))), 3)
    out["tva"] = flt(sum(flt(l.get("debit")) for l in debits
                         if str(l.get("account", "")).startswith("TVA")), 3)
    out["taux_tva"] = 7 if any(l.get("account") == COMPTE_TVA_7 for l in debits) else 19
    out["compte"] = next((l.get("account") for l in debits
                          if not str(l.get("account", "")).startswith("TVA")
                          and l.get("account") != COMPTE_CREDITEURS), "")

    # Le ou les règlements : une ligne créditée par règlement (hors retenue et découvert).
    reglements = [l for l in credits if l.get("account") not in (compte_retenue,)]
    pieces = pieces_bancaires(remarque)
    traites = parser_traites(remarque)
    # La banque d'un virement / d'une carte n'est reproposée que si elle a été RÉPONDUE (mention « Payé
    # depuis », 16/12/2026) : avant, Zitouna était posée d'office — la reprendre telle quelle à la
    # correction reconduirait le défaut silencieux. Sans mention, la fenêtre repose la question.
    repondue = bool(_RX_SAISIE_BANQUE.search(remarque))
    modes = []
    for l in reglements:
        compte = l.get("account")
        if compte == COMPTE_ESPECES:
            modes.append({"mode": "Espèces", "montant": flt(l.get("credit"), 3)})
        elif compte != COMPTE_DECOUVERT and est_compte_banque(compte):
            mode, numero = pieces.pop(0) if pieces else ("Carte de crédit", None)
            r = {"mode": mode, "n_cheque": numero or "", "montant": flt(l.get("credit"), 3)}
            if mode in MODES_BANQUE_A_CHOISIR:
                r["banque"] = banque_du_compte(compte) if repondue else ""
            modes.append(r)
        elif compte == COMPTE_DECOUVERT:
            t = next((t for t in traites if abs(t["montant"] - flt(l.get("credit"), 3)) < 0.0005), None)
            if t:
                traites.remove(t)
                modes.append({"mode": MODE_TRAITE, "n_cheque": t["numero"], "banque": t["banque"],
                              "echeance": t["echeance"], "montant": flt(l.get("credit"), 3)})
            else:
                modes.append({"mode": MODE_PAS_PAYE, "montant": flt(l.get("credit"), 3)})
    out["reglements"] = modes
    out["fractionne"] = 1 if len([r for r in modes if r["mode"] != MODE_PAS_PAYE]) > 1 else 0
    premier = modes[0] if modes else {"mode": MODE_PAS_PAYE}
    out["mode"] = premier["mode"]
    out["n_cheque"] = premier.get("n_cheque", "") or ""
    out["banque"] = premier.get("banque", "") or ""
    out["echeance"] = premier.get("echeance", "") or ""
    m = _RX_SAISIE_CHEQUE.search(remarque)
    if m and premier["mode"] == "Chèque":
        out["banque"] = (m.group("banque") or "").strip()
    out["montant_paye"] = out["paye_banque"] if premier["mode"] in MODES_PAIEMENT_NET \
        and not out["fractionne"] else 0.0
    return out


def motif_non_corrigeable(infos, fiche=None, depense=None, ordre_traite=False,
                          certificat_statut=None, docstatus=1, origine=True, bls_soldes=0) -> str:
    """Pourquoi cette écriture ne se corrige pas ici — "" si elle le peut. Fonction pure.

    On refuse dès qu'une pièce AVAL dépend de l'écriture : facture d'achat saisie par le
    comptable, règlement passé depuis, ordre de paiement de traite, certificat de retenue
    déjà émis (TEJ n'accepte pas de correction sans annulation).
    """
    if not origine:
        return _("Cette écriture n'a pas été saisie depuis la caisse.")
    if docstatus != 1:
        return _("L'écriture n'est pas validée (ou déjà annulée).")
    if infos.get("type_depense") not in TYPES_CORRIGEABLES:
        return _("Seules les dépenses facturées (« Dépense avec facture », « Facture d'achat ») "
                 "se corrigent ici.")
    if infos.get("fractionne"):
        return _("Paiement fractionné : corrigez l'écriture à la main.")
    if fiche and fiche.get("purchase_invoice"):
        return _("La facture d'achat {0} a déjà été saisie depuis cette fiche : corrigez-la "
                 "sur la facture.").format(fiche["purchase_invoice"])
    if depense and depense.get("reglement_journal_entry") \
            and depense.get("reglement_journal_entry") != infos.get("name"):
        return _("Cette dépense a été réglée depuis par {0} : corrigez le règlement.") \
            .format(depense["reglement_journal_entry"])
    if depense and depense.get("purchase_order"):
        return _("Cette dépense a une part mise en stock (commande {0}) : elle ne se corrige pas ici — utilisez "
                 "« 🔁 Refaire » sur la même ligne (la saisie est défaite puis refaite).").format(depense["purchase_order"])
    if bls_soldes:
        return _("Cette dépense couvre {0} BL déjà reçu(s), soldé(s) : elle ne se corrige pas ici — utilisez "
                 "« 🔁 Refaire » sur la même ligne (les BL sont rouverts, la saisie refaite).").format(bls_soldes)
    if ordre_traite:
        return _("Cette dépense a été réglée par traite : annulez d'abord son ordre de paiement.")
    if certificat_statut == "Émis":
        return _("Le certificat de retenue à la source a déjà été émis sur TEJ : il faut "
                 "l'annuler avant de corriger l'écriture.")
    return ""


def _ecriture_de_caisse(journal_entry):
    je = frappe.get_doc("Journal Entry", journal_entry)
    origine = (je.cheque_no or "").startswith((PREFIXE_CAISSE, PREFIXE_A_PAYER))
    infos = lire_saisie(je.cheque_no, je.user_remark,
                        [{"account": a.account, "debit": flt(a.debit_in_account_currency),
                          "credit": flt(a.credit_in_account_currency)} for a in je.accounts])
    infos["name"] = je.name
    infos["posting_date"] = str(je.posting_date)
    fiche = frappe.db.get_value("Facture Achat a Saisir", {"journal_entry": je.name},
                                ["name", "supplier", "purchase_invoice", "mode_paiement",
                                 "statut", "date_facture"], as_dict=True)
    depense = frappe.db.get_value("Depense A Payer",
                                  {"journal_entry": je.name},
                                  ["name", "statut", "reglement_journal_entry", "date_facture", "purchase_order"],
                                  as_dict=True)
    bls_soldes = frappe.db.count("Facture Achat a Saisir", {"depense_a_payer": depense["name"], "est_bl": 1,
                                                            "statut": "Saisie"}) if depense else 0
    ordre = bool(frappe.db.exists("BRS Ordre de Paiement",
                                  {"source_regle": SOURCE_ORDRE_TRAITE,
                                   "periode": ["like", "%s|%%" % je.name]})) \
        if frappe.db.table_exists("BRS Ordre de Paiement") else False
    certificat = None
    try:
        from bank_retenue_sync.tej import emis_journal as E

        certificat = frappe.db.get_value(E.DOCTYPE, je.name, "statut")
    except Exception:
        pass
    motif = motif_non_corrigeable(infos, fiche, depense, ordre, certificat, je.docstatus, origine, bls_soldes)
    return je, infos, fiche, depense, motif


def _pieces_jointes(doctype, name):
    """[{name, file_name, file_url}] des fichiers attachés à une pièce."""
    return frappe.get_all("File", filters={"attached_to_doctype": doctype, "attached_to_name": name},
                          fields=["name", "file_name", "file_url"], order_by="creation")


def _data_url(file_name):
    """Le contenu d'un File en dataURL, tel que la fenêtre l'aurait envoyé."""
    f = frappe.get_doc("File", file_name)
    contenu = f.get_content()
    if isinstance(contenu, str):
        contenu = contenu.encode("utf-8")
    mimetype = "application/pdf" if _est_pdf(contenu) else "image/jpeg"
    return "data:%s;base64,%s" % (mimetype, base64.b64encode(contenu).decode("ascii"))


def _photos_de_l_ecriture(je, fiche):
    """(photo de facture, photo de chèque) à reconduire : chacun en dataURL ou None.
    La facture est prise sur la fiche de la file quand elle existe (scan déjà cadré), sinon
    sur l'écriture ; le chèque est le premier fichier de l'écriture qui n'est pas la facture."""
    facture = cheque = None
    if fiche:
        for f in _pieces_jointes("Facture Achat a Saisir", fiche["name"]):
            if f.file_name.startswith("facture-"):
                facture = f.name
                break
    for f in _pieces_jointes("Journal Entry", je.name):
        if f.file_name.startswith("facture-"):
            facture = facture or f.name
        elif cheque is None:
            cheque = f.name
    return (_data_url(facture) if facture else None, _data_url(cheque) if cheque else None)


@frappe.whitelist()
def details_depense(journal_entry):
    """Ce que le bouton « ✏️ Corriger » doit pré-remplir, et pourquoi il refuserait."""
    frappe.only_for(ROLES)
    je, infos, fiche, depense, motif = _ecriture_de_caisse(journal_entry)
    infos.update({
        "motif_refus": motif,
        "fiche": fiche["name"] if fiche else None,
        "depense": depense["name"] if depense else None,
        "supplier": fiche["supplier"] if fiche else None,
        "date_facture": str((fiche or depense or {}).get("date_facture") or "") or None,
        "fiche_doctype": "Facture Achat a Saisir" if fiche else ("Depense A Payer" if depense else None),
        "photos": [{"nom": f.file_name, "url": f.file_url}
                   for f in _pieces_jointes("Journal Entry", je.name)],
        # Le paiement tel que la banque l'a vu : les mouvements du registre bancaire que
        # l'identification a rattachés à cette écriture (lien vers la page, montant, écart).
        "mouvements": frappe.get_all(
            "BRS Bank Movement", filters={"document_type": "Journal Entry", "document_name": je.name},
            fields=["name", "date", "operation", "reference", "debit", "credit", "statut", "ecart"],
            order_by="date desc") if frappe.db.table_exists("BRS Bank Movement") else [],
    })
    return infos


@frappe.whitelist()
def corriger(journal_entry, type_depense, montant, mode, compte=None, description=None,
             fournisseur=None, tva=0, taux_tva=0, numero_facture=None, date_facture=None,
             n_cheque=None, banque=None, photo_facture=None, photo_facture_nom=None,
             photo_cheque=None, photo_cheque_nom=None, coins_facture=None, supplier=None,
             matricule=None, est_bl=0, numero_bl=None, retenue=None, code_sans_photo=None,
             montant_paye=None, timbre=0, sans_retenue_confirme=0, caisse_payeur=None,
             nouveau_fournisseur=0, confirmation_doublon=None):
    """Remplace une écriture de caisse facturée par une écriture corrigée.

    Même chemin que `creer` (mêmes contrôles de retenue, même remarque, même convention
    « Chq N° »), avec : l'ancienne écriture annulée puis SUPPRIMÉE, les photos reconduites quand
    on n'en reprend pas, la fiche de la file ou la dépense à payer mise à jour, les mouvements
    bancaires reportés sur la nouvelle écriture, et une trace sur chaque pièce restante."""
    frappe.only_for(ROLES)
    je, infos, fiche, depense, motif = _ecriture_de_caisse(journal_entry)
    if motif:
        frappe.throw(motif)
    if depense and frappe.db.get_value("Depense A Payer", depense["name"], "purchase_order"):
        frappe.throw(_("Cette dépense a une part mise en stock (commande {0}) : annulez la "
                       "commande d'achat, puis ressaisissez la dépense.").format(
                           frappe.db.get_value("Depense A Payer", depense["name"], "purchase_order")))
    if type_depense not in TYPES_CORRIGEABLES:
        frappe.throw(_("Seules les dépenses facturées se corrigent ici."))

    from customization_app import caisse_doublon_facture

    supplier = supplier or (fiche["supplier"] if fiche else None)
    reprise = _Reprise(origine=je.name, fiche=fiche["name"] if fiche else None,
                       depense=depense["name"] if depense else None)
    caisse_doublon_facture.verifier(type_depense, montant, numero_facture, date_facture,
                                     fournisseur, supplier, matricule, confirmation_doublon, reprise)
    ancienne_facture, ancien_cheque = _photos_de_l_ecriture(je, fiche)
    if not photo_facture:
        photo_facture = ancienne_facture
        coins_facture = None          # scan déjà cadré : on ne recadre pas
    if not photo_cheque and mode in ("Chèque", MODE_TRAITE):
        photo_cheque = ancien_cheque
        photo_cheque_nom = photo_cheque_nom or ("%s-%s.jpg" % (
            "traite" if mode == MODE_TRAITE else "cheque", (n_cheque or "").strip()))
    # Sans photo de chèque reconductible, la dispense d’origine est reconduite.
    reprise["dispense"] = bool(mode in ("Chèque", MODE_TRAITE) and not photo_cheque)

    # L'ancienne écriture s'annule d'abord. Si l'exercice est clos, c'est ici que ça s'arrête,
    # avant toute création. Elle sera supprimée une fois la nouvelle créée (ci-dessous).
    je.flags.ignore_permissions = True
    je.flags.ignore_links = True
    je.cancel()
    if fiche:
        frappe.db.set_value("Facture Achat a Saisir", fiche["name"],
                            {"journal_entry": ""}, update_modified=False)
    if depense:
        frappe.db.set_value("Depense A Payer", depense["name"],
                            {"journal_entry": "", "reglement_journal_entry": ""},
                            update_modified=False)

    resultat = creer(type_depense, montant, mode, compte=compte, description=description,
                     fournisseur=fournisseur, tva=tva, taux_tva=taux_tva,
                     numero_facture=numero_facture, date_facture=date_facture,
                     n_cheque=n_cheque, banque=banque, photo_facture=photo_facture,
                     photo_facture_nom=photo_facture_nom, photo_cheque=photo_cheque,
                     photo_cheque_nom=photo_cheque_nom, coins_facture=coins_facture,
                     supplier=supplier,
                     matricule=matricule, paiements=None, est_bl=est_bl, numero_bl=numero_bl,
                     retenue=retenue, code_sans_photo=code_sans_photo,
                     montant_paye=montant_paye, timbre=timbre,
                     sans_retenue_confirme=sans_retenue_confirme, reprise=reprise,
                     nouveau_fournisseur=nouveau_fournisseur,
                     # La correction garde la caisse payeuse d'origine, sauf choix explicite (24/11/2026).
                     caisse_payeur=(caisse_payeur if caisse_payeur is not None else
                                    payeur_de_remarque(frappe.db.get_value("Journal Entry", journal_entry, "user_remark"))))
    nouvelle = resultat.get("name")

    # L'ancienne disparaît : sa ligne de file des certificats (jamais « Émis », cf. garde-fous),
    # puis l'écriture elle-même — comme la bascule « Pas payé », et comme le fait la saisie de
    # la facture d'achat par le comptable.
    try:
        from bank_retenue_sync.tej import emis_journal as E

        if frappe.db.exists(E.DOCTYPE, je.name):
            frappe.delete_doc(E.DOCTYPE, je.name, ignore_permissions=True, force=True)
    except ImportError:
        pass
    frappe.delete_doc("Journal Entry", je.name, ignore_permissions=True, force=True)

    # L'identification bancaire : ce qui désignait l'ancienne écriture désigne la nouvelle —
    # le rattachement automatique comme le rattachement manuel.
    if nouvelle and frappe.db.table_exists("BRS Bank Movement"):
        frappe.db.sql("""UPDATE `tabBRS Bank Movement` SET document_name = %s
                         WHERE document_type = 'Journal Entry' AND document_name = %s""",
                      (nouvelle, je.name))
        for m in frappe.get_all("BRS Bank Movement", filters={"lien_manuel": 1,
                                                             "lien_pieces": ["like", "%%%s%%" % je.name]},
                                fields=["name", "lien_pieces"]):
            frappe.db.set_value("BRS Bank Movement", m.name,
                                "lien_pieces", (m.lien_pieces or "").replace(je.name, nouvelle),
                                update_modified=False)

    trace = _("✏️ Correction par {0} : {1} remplace {2} — avant : {3} TTC, retenue {4}, "
              "payé {5} ({6} {7}) ; après : {8} TTC, retenue {9}, payé {10}.").format(
        frappe.session.user, nouvelle or "—", je.name, infos["montant"], infos["retenue"],
        infos["paye_banque"] or infos["montant"] - infos["retenue"], infos["mode"],
        infos["n_cheque"] or "", flt(montant, 3), flt(resultat.get("retenue", 0), 3),
        flt(resultat.get("paye", 0), 3))
    for dt, nom in (("Journal Entry", nouvelle),
                    ("Facture Achat a Saisir", fiche["name"] if fiche else None),
                    ("Depense A Payer", depense["name"] if depense else None)):
        if nom:
            try:
                frappe.get_doc(dt, nom).add_comment("Info", trace)
            except Exception:
                pass
    frappe.db.commit()
    resultat["ancienne"] = je.name
    resultat["trace"] = trace
    return resultat
