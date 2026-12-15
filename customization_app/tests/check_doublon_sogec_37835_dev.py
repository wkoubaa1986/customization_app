"""Recette n° 51 depuis frappe-bench/sites, sur la copie DEV du 12/12.

../env/bin/python ../apps/customization_app/customization_app/tests/check_doublon_sogec_37835_dev.py

Deux passages dans la même transaction, jamais validée. Les PDF sont aussi
contrôlés après le rollback, qui à lui seul ne protège pas le disque.
"""
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.utils import cint

from customization_app import caisse_defaire
from customization_app.patches import doublon_sogec_37835 as P

SITES = Path("/workspace/development/frappe-bench/sites")


def _lignes(doctype, **filtres):
    return frappe.db.get_values(doctype, filtres, "*", as_dict=True, order_by="name asc")


def _piece(nom):
    return {
        "entete": _lignes(P.JE, name=nom),
        "comptes": _lignes("Journal Entry Account", parent=nom, parenttype=P.JE),
        "grand_livre": _lignes("GL Entry", voucher_type=P.JE, voucher_no=nom),
        "fichiers": _lignes("File", attached_to_doctype=P.JE, attached_to_name=nom),
    }


def _etat():
    noms = [P.ORIGINALE, P.DOUBLON, P.FICHE, P.FILE_DAP, P.FILE_JE]
    return {
        "originale": _piece(P.ORIGINALE),
        "doublon": _piece(P.DOUBLON),
        "fiche": _lignes(P.DEPENSE, name=P.FICHE),
        "pieces_fiche": _lignes("File", attached_to_doctype=P.DEPENSE, attached_to_name=P.FICHE),
        "dossier": _lignes("BRS Dossier Mensuel", name="2026-08"),
        "commentaires": _lignes("Comment", reference_name=["in", noms]),
        "journal": _lignes("Error Log", method=P.TITRE),
        "corbeille": _lignes("Deleted Document", deleted_name=["in", noms]),
    }


def _verifier_correction(avant, apres):
    assert apres["originale"] == avant["originale"], "L’écriture payée ou ses pièces ont changé."
    assert apres["dossier"] == avant["dossier"], "Le dossier mensuel a changé."
    assert not apres["fiche"] and not apres["pieces_fiche"] and not frappe.db.exists("File", P.FILE_DAP)
    doublon = apres["doublon"]
    assert doublon["entete"][0].docstatus == 2 and doublon["fichiers"] == avant["doublon"]["fichiers"]
    # Contrôle indépendant du drapeau is_cancelled. Chaque débit initial doit
    # retrouver son crédit du même montant sur le même compte, et inversement.
    initiales = avant["doublon"]["grand_livre"]
    noms = {ligne.name for ligne in initiales}
    nouvelles = [ligne for ligne in doublon["grand_livre"] if ligne.name not in noms]
    inverses = Counter((r.account, r.credit, r.debit) for r in initiales if not r.is_cancelled)
    assert inverses and inverses == Counter((r.account, r.debit, r.credit) for r in nouvelles), (
        "Contrepassation incomplète."
    )

    for nom, mentions in ((P.DOUBLON, (P.ORIGINALE, "4001011", "Zitouna")), (P.ORIGINALE, (P.DOUBLON, P.FICHE))):
        infos = [c.content for c in apres["commentaires"] if c.reference_doctype == P.JE and c.reference_name == nom
                 and c.comment_type == "Info" and P.MARQUE in (c.content or "")]
        assert len(infos) == 1 and all(m in infos[0] for m in mentions), f"Commentaire incorrect sur {nom}."
    anciens = {r.name for r in avant["journal"]}
    bilan, = [r.error for r in apres["journal"] if r.name not in anciens]
    assert "prévenir le comptable" in bilan and "119,419" in bilan


def _verifier_pdf(fichiers):
    for chemin, contenu in fichiers.items():
        assert Path(chemin).read_bytes() == contenu, "Contenu d’un PDF modifié."
    scan = frappe.get_doc("File", P.FILE_JE)
    assert (scan.attached_to_doctype, scan.attached_to_name, scan.file_url) == (P.JE, P.DOUBLON, P.SCAN)
    assert scan.get_content() == fichiers[frappe.get_site_path(P.SCAN.lstrip("/"))], "Scan illisible depuis la JE."


def recette():
    avant = _etat()
    assert avant["dossier"][0].statut == "Envoyé"
    assert avant["originale"]["entete"][0].docstatus == avant["doublon"]["entete"][0].docstatus == 1
    assert avant["fiche"][0].statut == "À payer" and avant["pieces_fiche"][0].name == P.FILE_DAP
    fichiers = caisse_defaire._fichiers({"je": P.DOUBLON, "depense": {"name": P.FICHE}})
    fichiers.update(caisse_defaire._fichiers({"je": P.ORIGINALE}))
    assert len(fichiers) == 4 and all(pdf.startswith(b"%PDF-") for pdf in fichiers.values())
    _verifier_pdf(fichiers)
    try:
        P.execute()
        apres = _etat()
        _verifier_correction(avant, apres)
        _verifier_pdf(fichiers)
        P.execute()
        assert _etat() == apres, "Le second passage a eu un effet."
        _verifier_pdf(fichiers)
    finally:
        frappe.db.rollback()
        remis = caisse_defaire._remettre(fichiers)
        _verifier_pdf(fichiers)
        assert not remis, "Un PDF avait disparu du disque et a dû être restauré."
        assert _etat() == avant, "État initial non retrouvé après rollback."
    print("OK · Annulation, grand livre, dette, commentaires, dossier et quatre PDF contrôlés.")
    print("OK · Second passage sans effet et état initial retrouvé après rollback.")


def main():
    if getattr(frappe.local, "initialised", False) or Path.cwd() != SITES or not __debug__:
        raise RuntimeError("Lancer dans un processus neuf depuis frappe-bench/sites, assertions activées.")
    frappe.init(site="mysite.localhost", sites_path=str(SITES))
    try:
        if not cint(frappe.conf.developer_mode) or frappe.conf.articles_session_id:
            raise RuntimeError("Recette réservée au DEV de référence.")
        frappe.connect()
        with (
            patch.object(frappe.local.db, "commit", return_value=None),
            patch.dict(frappe.local.flags, in_patch=True),
            patch("frappe.model.document.Document.run_notifications"),
            patch("frappe.model.document.run_webhooks"),
            patch("frappe.utils.sentry.capture_exception"),
            patch.object(frappe, "enqueue"),
            patch.object(frappe, "sendmail"),
            patch.object(frappe, "publish_realtime"),
            patch("requests.sessions.Session.request", side_effect=AssertionError("Appel HTTP interdit en recette.")),
        ):
            try:
                recette()
            finally:
                frappe.db.rollback()
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
