"""Recette HTTP DEV n° 138. Le dossier synthétique, préparé selon le guide, reste sur DEV pour relecture."""

import argparse
import copy
from pathlib import Path

import frappe

from customization_app.sessions_articles import fiches, service
from customization_app.tests.check_fiches_directes_dev import SITE, apercu, client

MANUEL = "Manuel d'utilisation"
TEST = "Test local de 5 L."
ALERTE = "Attention au test."
TITRES = ["Présentation", "Sécurité", "Installation", "Mise en service", "Utilisation", "Entretien", "Dépannage"]
ANGLAIS = ["Overview", "Safety", "Installation", "Commissioning", "Use", "Maintenance", "Troubleshooting"]


def verifier(appel, code):
    opts = dict(type_document=MANUEL)
    d = appel("dossier_redaction", code=code, **opts)
    fiche = appel("dossier_redaction", code=code)
    assert d["article"]["name"] == code and d["dossier"] and not d["versions"] and not fiche["versions"]
    assert d["selection"] and d["illustrations"] and not fiche["plan"] and not fiche["format_applique"]
    assert not d["illustrations"][0]["article"] and not d["sources"][0]["article"]
    source = appel("voir_media_fiche", code=code, media="S1", page=1)
    assert TEST in source["texte"] and ALERTE in source["texte"], "Vérifier le PDF synthétique."
    appel("voir_media_fiche", code=code, media="I1")
    for action in ("traduire", "manuel"):
        appel("lancer_document_produit", dossier=d["dossier"], action=action, refus="ia_du_site=1")
    ref = next(f["id"] for f in appel("formats_fiche", **opts)["formats"] if f["nom"] == MANUEL)
    choix = dict(code=code, valeurs={"format_manuel": ref}, modifie_le=d["modifie_le"], **opts)
    assert not appel("preparer_dossier_produit", **choix)["applique"]
    assert appel("preparer_dossier_produit", **choix, appliquer=1)["applique"]
    d = appel("dossier_redaction", code=code, **opts)
    assert [p["titre"] for p in d["plan"]] == TITRES and not d["modele"]
    assert appel("dossier_redaction", code=code)["plan"] == fiche["plan"]
    sections = [dict(titre=t, texte=ALERTE if t == "Sécurité" else TEST, source="S1 p.1") for t in TITRES]
    sections[0].update(image="I1")
    sections[2].update(article=d["selection"][0], image="S1 p.1")
    manuel = dict(titre="Notice de recette", sections=sections)
    appel("apercu_fiche", code=code, contenu=manuel, modele="une_page", refus="1 page", **opts)
    appel("enregistrer_fiches", code=code, variantes=[{"code": d["selection"][0]}], refus="gamme", **opts)
    faux = copy.deepcopy(manuel)
    faux["sections"][1]["texte"] = "Attention au test de 88 L."
    r = appel("enregistrer_fiches", code=code, contenu=faux, appliquer=1, **opts)
    assert {"nombre_absent", "securite"} <= {p["code"] for p in r["constats"]}
    vue = apercu(appel, document=r["document"], **opts)
    appel("valider_fiches", document=r["document"], empreinte=vue["empreinte"], refus="Constats", **opts)

    def enregistrer(contenu, genre, **options):
        demande = dict(code=code, contenu=contenu, type_document=genre, **options)
        assert not appel("enregistrer_fiches", **demande)["constats"]
        doc = appel("enregistrer_fiches", appliquer=1, **demande)["document"]
        vue = apercu(appel, document=doc, type_document=genre, modele="actuel")
        assert len(vue["compositions"]) == 1 and not vue["compositions"][0]["constats"]
        appel("valider_fiches", document=doc, type_document=genre, empreinte="0" * 64, refus="Empreinte")
        assert appel("valider_fiches", document=doc, type_document=genre, empreinte=vue["empreinte"])["statut"] == "Validé"
        appel("telecharger_document_produit", document=doc)
        return doc

    guide = enregistrer(manuel, MANUEL, precedente=r["document"])
    exemples = appel("documents_produit", code=code, validees=1, **opts)["fiches"]
    assert any(e["document"] == guide for e in exemples)
    simple = dict(titre="Fiche de recette", sections=[dict(titre="Utilisation", texte=TEST, source="S1 p.1")])
    produit = enregistrer(simple, "Fiche technique")
    for nom, genre in ((guide, MANUEL), (produit, "Fiche technique")):
        fr = appel("lire_document_produit", document=nom, exemple=1, type_document=genre)["contenu"]
        en = copy.deepcopy(fr)
        en["titre"] = "Test guide" if genre == MANUEL else "Test sheet"
        for section in en["sections"]:
            section["titre"] = ANGLAIS[TITRES.index(section["titre"])]
            if section["texte"] == TEST:
                section["texte"] = "Local test of 5 L."
        tr = dict(source_fr=nom, langue="en")
        faux = copy.deepcopy(en)
        faux["sections"][0]["texte"] = "Local test of 5 V."
        appel("enregistrer_fiches", code=code, contenu=faux, type_document=genre, refus="unité", **tr)
        if genre == MANUEL:
            faux = copy.deepcopy(en)
            faux["sections"][1]["texte"] = "OK"
            appel("enregistrer_fiches", code=code, contenu=faux, refus="avertissement", **tr, **opts)
        assert apercu(appel, code=code, contenu=en, type_document=genre, modele="actuel", **tr)["langue"] == "en"
        traduction = enregistrer(en, genre, **tr)
        lu = appel("lire_document_produit", document=traduction, type_document=genre)
        assert lu["doc"]["source_fr"] == nom and lu["contenu"] == en and lu["pages"] and not lu["constats"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("modele", help="Modèle synthétique DEV avec dossier sans version, une photo et un PDF de test.")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Exécuter sans optimisation Python.")
    frappe.init(site=SITE, sites_path=str(Path.cwd()))
    try:
        cfg = service.config()
        if (frappe.local.site != SITE or not frappe.conf.get("developer_mode") or not service.enabled()
                or not fiches.actif() or cfg.get("source_site") != SITE
                or Path(cfg.get("source_bench") or "..").resolve() != Path.cwd().parent):
            raise RuntimeError("Recette réservée au coordinateur et à la source sur le même site DEV local.")
        frappe.connect()
        appel = client()
        avant = frappe.db.count("Journal IA")
        frappe.db.rollback()
        try:
            verifier(appel, args.modele)
        finally:
            frappe.db.rollback()
            assert frappe.db.count("Journal IA") == avant, "Journal IA modifié pendant la recette."
        print("OK · manuel, fiche, illustrations, corrections, traductions, validation et PDF, Journal IA inchangé")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
