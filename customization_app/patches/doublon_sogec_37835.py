"""SOGEC n° 37835 du 14/08/2026, déjà payée par chèque (décision du 15/12/2026).

La banque du RIB a été prise pour le fournisseur lors de la seconde saisie. Conserver
l’écriture payée et le scan du doublon. L’annulation et le retrait de la dette sont
indissociables. Le dossier d’août déjà envoyé au comptable reste intact.
"""
from collections import defaultdict
from pathlib import Path

import frappe
from frappe.utils import flt
from frappe.utils.file_manager import get_content_hash

JE = "Journal Entry"
DEPENSE = "Depense A Payer"
ORIGINALE = "ACC-JV-2026-00563"
DOUBLON = "ACC-JV-2026-00646"
FICHE = "DAP-0315"
DECOUVERT = "Compte de découvert bancaire - A&S"
TTC = 748.940
SCAN = "/private/files/facture-ACC-JV-2026-00646d947d8.pdf"
FILE_JE, FILE_DAP = "5c16440d9d", "b8b2693448"
TITRE = "Doublon SOGEC 37835"
MARQUE = "Correction du doublon SOGEC n° 37835 (15/12/2026)"
POINT = "doublon_sogec_37835"


def _commentee(nom):
    return frappe.db.exists("Comment", {
        "reference_doctype": JE, "reference_name": nom, "comment_type": "Info",
        "content": ["like", f"%{MARQUE}%"],
    })


def _ecriture(nom, date, mention):
    doc = frappe.get_doc(JE, nom, for_update=True)
    if doc.docstatus != 1 or str(doc.posting_date) != date:
        raise ValueError(f"{nom} non validée ou date modifiée")
    if flt(doc.total_debit) != TTC or flt(doc.total_credit) != TTC:
        raise ValueError(f"{nom} ne porte plus 748,940 DT au débit et au crédit")
    if mention not in (doc.user_remark or doc.remark or ""):
        raise ValueError(f"{nom} ne mentionne plus {mention}")
    return doc


def _soldes_doublon():
    """En grand livre immuable, les lignes d’origine et leur inverse restent actives."""
    lignes = frappe.db.get_values(
        "GL Entry", {"voucher_type": JE, "voucher_no": DOUBLON, "is_cancelled": 0},
        ["account", "debit", "credit"], as_dict=True, for_update=True,
    )
    soldes = defaultdict(float)
    for ligne in lignes:
        soldes[ligne.account] += flt(ligne.debit) - flt(ligne.credit)
    return {compte: round(solde, 3) for compte, solde in soldes.items()}


def _scan_ecriture():
    return frappe.db.get_value("File", {
        "name": FILE_JE, "attached_to_doctype": JE, "attached_to_name": DOUBLON,
        "file_url": SCAN, "is_private": 1,
    }, "content_hash", for_update=True)


def _scan_partage():
    # delete_doc appelle remove_all puis File.on_trash. En v15 le PDF n’est conservé
    # que grâce à l’autre content_hash identique. La vignette serait effacée même alors.
    fichiers = frappe.db.get_values(
        "File", {"attached_to_doctype": DEPENSE, "attached_to_name": FICHE},
        ["name", "file_url", "is_private", "content_hash", "thumbnail_url"], as_dict=True, for_update=True,
    )
    if len(fichiers) != 1 or fichiers[0].name != FILE_DAP:
        raise ValueError(f"pièces jointes de {FICHE} modifiées")
    f = fichiers[0]
    if (not f.is_private or f.file_url != SCAN or f.thumbnail_url
            or not f.content_hash or f.content_hash != _scan_ecriture()):
        raise ValueError(f"partage du scan entre {FICHE} et {DOUBLON} non confirmé")
    chemin = Path(frappe.get_site_path(SCAN.lstrip("/")))
    contenu = chemin.read_bytes()
    if not contenu.startswith(b"%PDF-") or get_content_hash(contenu) != f.content_hash:
        raise ValueError("PDF absent ou différent du scan enregistré")
    return chemin, contenu


def _corriger():
    fiche = frappe.db.get_value(DEPENSE, FICHE, "*", as_dict=True, for_update=True)
    etat = frappe.db.get_value(JE, DOUBLON, "docstatus", for_update=True)
    if not fiche:
        if etat is None and not frappe.db.exists(JE, ORIGINALE):
            return  # Site sans ces pièces.
        if etat == 2 and _commentee(DOUBLON) and _commentee(ORIGINALE):
            return  # Déjà corrigé, aucun nouveau commentaire ni compte rendu.
        raise ValueError(f"{FICHE} absente avant la correction")
    if fiche.statut != "À payer" or fiche.reglement_journal_entry or fiche.date_reglement:
        raise ValueError(f"{FICHE} déjà payée, règlement renseigné ou statut modifié")
    if fiche.docstatus != 0 or fiche.journal_entry != DOUBLON or flt(fiche.montant) != TTC:
        raise ValueError(f"{FICHE} modifiée ou détachée de {DOUBLON}")
    if fiche.purchase_order or fiche.fiche_achat:
        raise ValueError(f"{FICHE} liée à un achat")

    originale = _ecriture(ORIGINALE, "2026-08-14", "4001011")
    doublon = _ecriture(DOUBLON, "2026-08-26", "37835")
    if originale.company != doublon.company or not any(
        ligne.account == DECOUVERT and flt(ligne.credit) == TTC for ligne in doublon.accounts
    ):
        raise ValueError(f"société ou crédit sur le découvert inattendu pour {DOUBLON}")
    if _soldes_doublon().get(DECOUVERT) != -TTC:
        raise ValueError(f"crédit sur le découvert non retrouvé au grand livre pour {DOUBLON}")
    if frappe.db.exists("Journal Entry Account", {"reference_type": JE, "reference_name": DOUBLON, "docstatus": 1}):
        raise ValueError(f"une autre écriture validée référence {DOUBLON}, règlement à vérifier")
    chemin, contenu = _scan_partage()

    # « Envoyé » interdit le bouton Refaire (caisse_defaire.motif_refus). Aucun
    # hook du dossier mensuel ne s’oppose à cancel(). Conserver les contrôles ERPNext.
    doublon.flags.ignore_permissions = True
    doublon.cancel()
    if frappe.db.get_value(JE, DOUBLON, "docstatus") != 2 or any(_soldes_doublon().values()):
        raise ValueError(f"annulation ou contrepassation de {DOUBLON} incomplète")
    try:
        frappe.delete_doc(DEPENSE, FICHE, ignore_permissions=True)
    finally:
        # Le rollback SQL ne remettrait pas un fichier effacé par un hook.
        if not chemin.exists():
            from customization_app.caisse_defaire import _remettre

            _remettre({str(chemin): contenu})
    if frappe.db.exists(DEPENSE, FICHE) or frappe.db.exists("File", FILE_DAP):
        raise ValueError(f"suppression de {FICHE} incomplète")
    if _scan_ecriture() != get_content_hash(contenu) or chemin.read_bytes() != contenu:
        raise ValueError(f"scan non conservé sur {DOUBLON}")

    if not _commentee(DOUBLON):
        doublon.add_comment("Info", f"{MARQUE} — doublon de {ORIGINALE}, payée par chèque 4001011 Zitouna.")
    if not _commentee(ORIGINALE):
        originale.add_comment("Info", f"{MARQUE} — le doublon {DOUBLON} a été annulé et la fiche {FICHE} supprimée.")
    return (
        f"{DOUBLON} annulée, scan conservé, {FICHE} supprimée et {ORIGINALE} conservée. Aucun hook contourné.\n"
        "prévenir le comptable : dossier d'août, écriture 00646 annulée (TVA 119,419 comptée deux fois)"
    )


def execute():
    # Le gestionnaire de patches ouvre une transaction par patch et la valide lui-même.
    try:
        frappe.db.savepoint(POINT)
        bilan = _corriger()
        if not bilan:
            return
        frappe.log_error(title=TITRE, message=bilan)
    except Exception as erreur:
        bilan = f"ABANDON — {type(erreur).__name__} : {erreur}"
        try:
            frappe.db.rollback(save_point=POINT)
            # Un retour au point SQL seul laisserait partir les tâches de nettoyage
            # des liens de la fiche et du File au prochain commit de la migration.
            if frappe.flags.in_patch:
                frappe.db.after_commit.reset()
            bilan += "\nAucune correction appliquée."
        except Exception:
            try:
                frappe.db.rollback()
            except Exception:
                pass
            bilan += "\nPoint de sauvegarde perdu, état à vérifier manuellement."
        try:
            frappe.log_error(title=TITRE, message=bilan)
        except Exception:
            pass  # Une indisponibilité du journal ne doit pas bloquer la migration.
    print(TITRE, bilan, sep="\n")
