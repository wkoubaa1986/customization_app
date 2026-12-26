"""Recette HTTP locale n° 137, réservée à un modèle de test publié sur DEV.

Depuis frappe-bench/sites, avec le serveur DEV local, les workers et les deux formats de départ :
../env/bin/python -B ../apps/customization_app/customization_app/tests/check_fiches_directes_dev.py MODELE

Les fiches et PDF du modèle de test restent sur DEV pour relecture. La copie de test est abandonnée
sans publication. Aucun compte, secret, contenu d’article ou document n’est affiché.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import time
from uuid import uuid4

import frappe
from frappe.utils.password import get_decrypted_password
import requests

from customization_app import mcp_articles
from customization_app.sessions_articles import fiches, service

SITE = "mysite.localhost"
URL = "http://127.0.0.1:8000/api/method/customization_app.mcp_articles.serveur"


def client():
    compte = mcp_articles.R.UTILISATEUR
    cle = frappe.db.get_value("User", compte, "api_key")
    secret = get_decrypted_password("User", compte, "api_secret")
    if not cle or not secret:
        raise RuntimeError("Compte MCP Articles DEV non configuré.")

    def rpc(methode, **params):
        with requests.Session() as session:
            session.trust_env = False
            reponse = session.post(URL, headers={"X-Frappe-Site-Name": SITE, "X-Cle": cle + ":" + secret},
                json={"jsonrpc": "2.0", "id": 1, "method": methode, "params": params},
                timeout=600, allow_redirects=False)
        assert reponse.status_code == 200, reponse.status_code
        return reponse.json()["result"]

    assert rpc("initialize")["serverInfo"]["name"] == mcp_articles.NOM_SERVEUR
    outils = {o["name"]: o["inputSchema"] for o in rpc("tools/list")["tools"]}
    for nom in fiches.LECTURES | fiches.ECRITURES:
        assert "session" not in outils[nom]["properties"], nom
    for nom in ("editer_article", "ajouter_images_article", "definir_garantie", "definir_prix"):
        assert "session" in outils[nom]["required"], nom

    def appel(nom, *, refus=None, **args):
        r = rpc("tools/call", name=nom, arguments=args)
        if refus:
            assert r["isError"] and refus in r["content"][0]["text"], (nom, "refus attendu")
            return
        assert not r["isError"], (nom, r.get("structuredContent", {}).get("error_code"))
        info = r["structuredContent"]
        if nom in fiches.LECTURES | fiches.ECRITURES:
            assert info["environnement"] == "Source publiée" and "session" not in info
        if nom == "apercu_fiche":
            images = [b for b in r["content"] if b["type"] == "image"]
            assert images and len(images) == len(info["images"])
            assert all(base64.b64decode(b["data"], validate=True) for b in images)
        if nom == "telecharger_document_produit":
            pdf = next(b["resource"] for b in r["content"] if b["type"] == "resource")
            octets = base64.b64decode(pdf["blob"], validate=True)
            assert octets.startswith(b"%PDF-") and hashlib.sha256(octets).hexdigest() == info["sha256"]
            assert info["prive"] and info["statut"] == "Validé"
        return info.get("resultat", info)
    return appel


def apercu(appel, **args):
    r = appel("apercu_fiche", **args)
    while r["debut_suivant"] is not None:
        r = appel("apercu_fiche", **args, debut=r["debut_suivant"], empreinte_attendue=r["empreinte_lot"])
    return r


def conflit_copie(appel, code, dossier):
    """Une session neuve ne peut plus écrire dans le dossier, mais peut préparer un changement d'article."""
    demande = "recette-137-" + uuid4().hex
    session = appel("ouvrir_session_articles", demande=demande, titre=demande)["session"]
    try:
        for _ in range(360):
            etat = appel("voir_session_articles", session=session)["etat"]
            if etat != "Preparation":
                break
            time.sleep(5)
        assert etat == "Ouverte", etat
        appel("preparer_dossier_produit", session=session, code=code, appliquer=1, refus="Omettez session")
        article = appel("lire_fiche_article", code=code, session=session, champs=["description"], tables=[])
        essai = appel("editer_article", code=code, session=session, modifie_le=article["modifie_le"],
                      valeurs={"description": "Description temporaire du modèle de recette."}, appliquer=1)
        assert essai["applique"]
        appel("preparer_dossier_produit", code=code, appliquer=1, refus=session)
        assert appel("dossier_redaction", code=code)["dossier"] == dossier
    finally:
        assert appel("abandonner_session_articles", session=session)["etat"] == "Abandonnee"


def verifier(appel, code):
    depart = appel("dossier_redaction", code=code)
    assert depart["article"]["name"] == code and not depart["dossier"], "Choisir un modèle de test sans dossier."
    variantes = [a["name"] for a in depart["variantes"] if not a["desactive"]]
    assert len(variantes) >= 2, "Deux variantes actives sont nécessaires."
    a, b = variantes[:2]
    assert not [s for s in appel("mes_sessions_articles") if s["etat"] not in service.TERMINES]
    appel("generer_fiches_techniques", codes=[code], refus="ia_du_site=1")
    formats = appel("formats_fiche")["formats"]
    ref = next(f["id"] for f in formats if f["nom"] == "Fiche détaillée")
    choix = dict(code=code, valeurs={"format_fiche": ref})
    assert not appel("preparer_dossier_produit", **choix)["applique"]
    d = appel("preparer_dossier_produit", **choix, appliquer=1)
    dossier = d["dossier"]
    appel("preparer_dossier_produit", code=code, modifie_le=d["modifie_le"], appliquer=1,
          valeurs={"variantes": [{"article": a}, {"article": b}]})
    contenu = dict(titre="Produit de recette", sections=[dict(titre="Usage", texte="Essai local.", source="Article " + code)])
    assert len(apercu(appel, code=code, contenu=contenu)["compositions"]) == 2
    assert not appel("enregistrer_fiches", code=code, contenu=contenu)["constats"]
    mere = appel("enregistrer_fiches", code=code, contenu=contenu, appliquer=1)["document"]
    appel("lancer_document_produit", action="valider", dossier=dossier, document=mere, appliquer=1, refus="valider_fiches")
    appel("valider_fiches", document=mere, empreinte="0" * 64, refus="Empreinte")

    def lot(*entrees):
        return appel("enregistrer_fiches", code=code, variantes=list(entrees), appliquer=1)["variantes"]

    def valider(nom):
        vue = apercu(appel, document=nom, modele="actuel")
        assert not vue["compositions"][0]["constats"]
        return appel("valider_fiches", document=nom, empreinte=vue["empreinte"])

    bonne, echec = lot(dict(code=a, specificites={"resume": "Essai local."}), dict(code=b))
    assert bonne["applique"] and echec["erreur"] and not echec["applique"]
    appel("valider_fiches", document=bonne["document"], empreinte="0" * 64, refus="d’abord")
    assert valider(mere)["statut"] == "Validé"
    with ThreadPoolExecutor(max_workers=2) as pool:
        x = pool.submit(lot, dict(code=a, reprendre=1))
        y = pool.submit(lot, dict(code=b, specificites={"resume": "Essai local."}))
        ancienne, seconde = x.result()[0], y.result()[0]
        assert ancienne["document"] != bonne["document"] and seconde["applique"]
        essais = [pool.submit(lot, dict(code=a, precedente=ancienne["document"], specificites={"resume": texte}))
                  for texte in ("Essai de reprise.", "Autre essai de reprise.")]
        resultats = [t.result()[0] for t in essais]
    retenue, = [v for v in resultats if v["applique"]]
    assert sum(bool(v.get("erreur")) for v in resultats) == 1
    for _ in range(120):
        suivi = appel("suivre_documents_produit", dossiers=[dossier], gamme=1)
        if len(suivi["variantes"]) == 2 and all(v["pdf_pret"] for v in suivi["variantes"]):
            break
        time.sleep(2)
    else:
        raise RuntimeError("La file de PDF de DEV n’a pas terminé.")
    documents = [retenue["document"], seconde["document"]]
    apercu(appel, planche=documents)
    for nom in documents:
        assert valider(nom)["joint"]
    assert not appel("suivre_documents_produit", dossiers=[dossier], gamme=1)["reste"]
    for nom in [mere, *documents]:
        assert appel("lire_document_produit", document=nom)["doc"]["statut"] == "Validé"
        appel("telecharger_document_produit", document=nom)
    conflit_copie(appel, code, dossier)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("modele", help="Code d'un modèle synthétique publié, réservé à cette recette DEV.")
    parser.add_argument("--ancienne-session", help="Tester seulement le refus sur un dossier modifié dans cette copie.")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Exécuter sans optimisation Python.")
    frappe.init(site=SITE, sites_path=str(Path.cwd()))
    try:
        cfg = service.config()
        if (frappe.local.site != SITE or not frappe.conf.get("developer_mode") or not service.enabled()
                or not fiches.actif() or cfg.get("source_site") != SITE
                or Path(cfg.get("source_bench") or "..").resolve() != Path.cwd().parent):
            raise RuntimeError("Recette limitée à DEV, coordinateur et source sur le même site local.")
        frappe.connect()
        appel = client()
        avant = frappe.db.count("Journal IA")
        frappe.db.rollback()
        try:
            if args.ancienne_session:
                # Ne rien retirer, publier ni abandonner dans une copie préexistante.
                d = appel("dossier_redaction", code=args.modele)
                assert d["article"]["name"] == args.modele and d["dossier"]
                appel("preparer_dossier_produit", code=args.modele, appliquer=1, refus=args.ancienne_session)
                print("OK · écriture refusée sur le dossier modifié dans la copie")
                return
            verifier(appel, args.modele)
        finally:
            frappe.db.rollback()
            assert frappe.db.count("Journal IA") == avant, "Journal IA modifié pendant la recette."
        print("OK · produit, deux variantes, PDF, concurrence, reprise, conflit de copie, zéro appel au Journal IA")
    finally:
        frappe.destroy()


if __name__ == "__main__":
    main()
