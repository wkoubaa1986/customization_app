"""Recette des travaux 58 et 59, après migration du DEV et configuration du rôle MCP.

Depuis frappe-bench/sites avec ARTICLES_TEST_DB_ADMIN_FILE défini :
../env/bin/python ../apps/customization_app/customization_app/tests/check_variante_modele_dev.py

Le montage du n° 57 crée une copie unique, neutralise les commits des outils et des
workers, annule leurs transactions et détruit uniquement cette copie en sortie.
"""
from collections import Counter
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from threading import Lock
from unittest.mock import patch

import frappe
from frappe.utils import cint
import httpx

from aquaworld_ia.documents_produit import variantes as V
from customization_app.tests.check_fiche_technique_mcp_dev import (
    HOTE, SITE, SITES, appeler, copie_neuve, droits, fournisseur, mcp, medias, service, verifier_droits, worker,
)

PARENT = "AP-P"
EXEMPLE = "AP-P-EP-8-MAUA-SM"
ORIGINE = "Équipements communs"
RENOMMEE = "Équipements communs et spécifiques à la variante"
# Deux valeurs de recette distinctes des chiffres des articles, des options et des noms de photos.
CONSIGNES_MERE = "Puissance de la pompe d’essai de 30,125 W."
CONSIGNES_VARIANTES = "Spécificités en un paragraphe. Puissance du module d’essai de 6,875 W."
TEMOIN = 987654321


def fournisseur_simule(appels, cibles):
    verrou = Lock()

    def repondre(transport, request):
        fournisseur.verifier_requete(request, HOTE)
        messages = json.loads(request.content)["messages"]
        contenu = messages[-1]["content"]
        if isinstance(contenu, list):
            with verrou:
                appels["photo"] += 1
            sortie = dict(vue="face", legende="Vue observée", description="Vue du produit")
        else:
            requete = json.loads(contenu)
            if "type_document" in requete:
                assert requete["contexte"]["article"]["name"] == PARENT
                assert requete["contexte"]["consignes"] == CONSIGNES_MERE
                assert not {"variante_modele", "consignes_variantes"} & requete["contexte"].keys()
                appels["mere"] += 1
                sortie = dict(titre="Gamme", resume="Osmoseurs.",
                              sections=[dict(titre=t, texte=t, source="Article " + PARENT)
                                        for t in ("Application", ORIGINE, "Étapes de filtration", "Entretien")])
            else:
                code = requete["variante"]["reference"]
                assert requete["consignes"] == CONSIGNES_MERE
                with verrou:
                    appels[code] += 1
                    numero = appels[code]
                sortie = dict(resume="Fiche de recette.", specificites="Configuration propre.",
                              rubriques_adaptees=[dict(titre=ORIGINE, texte="Équipement adapté.")])
                if code == EXEMPLE:
                    assert "variante_modele" not in requete
                    assert requete["consignes_variantes"] == ""
                else:
                    assert code in cibles and requete["consignes_variantes"] == CONSIGNES_VARIANTES
                    forme = requete["variante_modele"]
                    assert forme["titre"] == "Titre court"
                    assert forme["legendes"][0] == "Vue de face corrigée"
                    assert forme["rubriques_adaptees"][0]["titre"] == RENOMMEE
                    assert forme["caracteristiques"][0]["nom"] == "Commande"
                    connus = V.nombres_connus(requete)
                    assert str(TEMOIN) in forme["specificites"] and TEMOIN not in connus
                    assert {30.125, 6.875} <= connus
                    assert 30.125 not in V.nombres_connus(dict(requete, consignes=""))
                    assert 6.875 not in V.nombres_connus(dict(requete, consignes_variantes=""))
                    assert "variante_modele" in messages[0]["content"]
                    sortie.update(titre="Osmoseur adapté", legendes=["Vue du filtre"] * len(requete["photos"]))
                    sortie["caracteristiques"] = [
                        dict(nom="Pompe d’essai", valeur="30,125", unite="W", source="Fiche du produit — consignes"),
                        dict(nom="Module d’essai", valeur="6,875", unite="W", source="Consignes des variantes — Article " + code),
                    ]
                    if code == cibles[0] and numero == 1:
                        # Le vrai traitement doit refuser ce premier essai et redemander la variante.
                        sortie["resume"] = f"Membrane de {TEMOIN} GPD"
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(sortie)}}],
                                         "usage": {"prompt_tokens": 1, "completion_tokens": 1}})
    return repondre


def verifier(session, job, cibles, appels):
    def outil(nom, **args):
        return appeler(nom, session=session, **args)

    def regler(**valeurs):
        avant = outil("preparer_dossier_produit", code=PARENT, valeurs=valeurs)
        return outil("preparer_dossier_produit", code=PARENT, valeurs=valeurs, appliquer=1,
                     modifie_le=avant["modifie_le"])["dossier"]

    dossier = regler(variantes=[dict(article=c) for c in [EXEMPLE, *cibles]], variante_modele="",
                     consignes=CONSIGNES_MERE, consignes_variantes="", sources=[], images=[], plans={})

    def versions():
        return outil("documents_produit", dossier=dossier)["documents"]

    def derniere(article=""):
        return next(v for v in versions() if (v["variante"] or "") == article
                    and v["type_document"] == V.GENRE and v["langue"] == "fr")

    def contenu(v):
        return outil("lire_document_produit", document=v["name"])["contenu"]

    def corriger(v, texte):
        return outil("corriger_document_produit", document=v["name"], contenu=texte, appliquer=1)["resultat"]["name"]

    def terminer(token, action=None):
        job(traitement=medias.NATIF if action else medias.LOT, action=action, token=token)
        suivi, = outil("suivre_documents_produit", dossiers=[dossier])["dossiers"]
        assert suivi["etat_traitement"] == "Terminé", suivi["message_traitement"]

    def valider(v):
        lancement = outil("lancer_document_produit", dossier=dossier, document=v["name"], action="valider", appliquer=1)
        terminer(lancement["token"], "valider")
        validee = derniere(v.get("variante") or "")
        assert validee["statut"] == "Validé" and validee["pdf"]
        return validee

    def lot(codes, forcer=0):
        travail, = outil("generer_fiches_techniques", ia_du_site=1, codes=codes, forcer=forcer, appliquer=1)["travaux"]
        terminer(travail["token"])

    lot([PARENT, EXEMPLE], forcer=1)
    mere, essai = derniere(), derniere(EXEMPLE)
    corriger(mere, dict(contenu(mere), titre="Gamme relue", points_a_verifier=[]))
    texte = contenu(essai)
    assert texte["legendes"] and texte["sections"][2]["origine"] == ORIGINE
    texte["titre"] = EXEMPLE + " — Titre court"
    texte["legendes"][0] = "Vue de face corrigée"
    texte["sections"][0]["texte"] = f"Membrane de {TEMOIN} GPD."
    texte["sections"][2]["titre"] = RENOMMEE
    texte["caracteristiques"].append(dict(nom="Commande", valeur="Automatique", unite="", source="Article " + EXEMPLE,
                                          article=EXEMPLE))
    corriger(essai, texte)
    mere = valider(derniere())
    a_reprendre = derniere(EXEMPLE)
    assert a_reprendre["a_actualiser"] and not a_reprendre["appel_ia"]
    avant = appels.copy()
    lot([EXEMPLE])
    assert appels == avant
    reprise = derniere(EXEMPLE)
    relue = contenu(reprise)
    assert not relue["points_a_verifier"]
    for champ in ("titre", "legendes", "sections", "caracteristiques"):
        assert relue[champ] == texte[champ], champ
    modele = valider(reprise)
    regler(variante_modele=modele["name"], consignes_variantes=CONSIGNES_VARIANTES)
    assert not derniere()["a_actualiser"]
    lot([EXEMPLE, *cibles])
    assert derniere(EXEMPLE)["name"] == modele["name"]
    assert appels["mere"] == appels[EXEMPLE] == 1
    assert (appels[cibles[0]], appels[cibles[1]]) == (2, 1)
    for code in cibles:
        v = derniere(code)
        c = contenu(v)
        assert v["pdf"] and c["titre"] == code + " — Osmoseur adapté"
        assert not c["points_a_verifier"] and str(TEMOIN) not in str(c)
        assert {(r["valeur"], r["unite"]) for r in c["caracteristiques"]} == {("30,125", "W"), ("6,875", "W")}
        assert "Vue du filtre" in c["legendes"]
    regler(consignes_variantes="Autre texte pour les variantes.")
    assert derniere()["name"] == mere["name"] and not derniere()["a_actualiser"]
    for code in cibles:
        v = derniere(code)
        assert v["a_actualiser"] and v["appel_ia"] and "consignes" in v["raison_actualisation"]

    regler(consignes="Réécriture de la mère à confirmer.")
    avant = appels.copy()
    apercu, = outil("generer_fiches_techniques", ia_du_site=1, codes=cibles)["travaux"]
    assert apercu["mere"]["forcer_requis"] and "forcer=1" in apercu["mere"]["avertissement"]
    requete = dict(method="tools/call", params=dict(name="generer_fiches_techniques",
                   arguments=dict(session=session, codes=cibles, appliquer=1, ia_du_site=1)))
    refus = mcp.M.traiter(requete, mcp._appeler, mcp.CATALOGUE)["result"]
    assert refus["isError"] and "forcer=1" in refus["structuredContent"]["message"]
    assert appels == avant and derniere()["name"] == mere["name"]


def main():
    if not __debug__ or Path.cwd().resolve() != SITES or worker.bench() != SITES.parent:
        raise ValueError("Lancer sans -O depuis frappe-bench/sites dans le DEV Aqua World.")
    cfg = dict(enabled=True, source_site=SITE, db_admin_file=os.environ["ARTICLES_TEST_DB_ADMIN_FILE"],
               url_template="http://{site}:8000")
    frappe.init(site=SITE, sites_path=str(SITES))
    try:
        if frappe.local.site != SITE or not cint(frappe.conf.developer_mode) or frappe.conf.articles_session_id:
            raise ValueError("Cette recette exige le site de développement de référence.")
        frappe.connect()
        frappe.flags.in_test = True
        frappe.conf.articles_sessions = cfg
        frappe.set_user(droits.UTILISATEUR)
        verifier_droits()
        assert frappe.get_meta("Dossier Produit").has_field("variante_modele"), "Migration DEV requise"
        cibles = frappe.get_list("Item", filters={"variant_of": PARENT, "disabled": 0, "name": ["!=", EXEMPLE],
                                 "image": ["is", "set"]}, pluck="name", order_by="name", limit_page_length=2)
        assert len(cibles) == 2
        session, appels = "AS-" + secrets.token_hex(12), Counter()
        with TemporaryDirectory() as tmp, patch.object(frappe.local.db, "commit"), patch.object(frappe, "enqueue"), \
                patch.object(frappe, "sendmail"), patch.object(frappe, "log_error"), \
                patch.object(httpx.HTTPTransport, "handle_request", autospec=True,
                             side_effect=fournisseur_simule(appels, cibles)):
            cle = Path(tmp) / "factice"
            cle.write_text("recette-locale")
            cle.chmod(0o600)
            initial = appeler("documents_produit", code=PARENT)["dossiers"]
            with copie_neuve(session, cfg, cle) as job:
                verifier(session, job, cibles, appels)
            assert not frappe.db.exists(service.DT, session)
            assert appeler("documents_produit", code=PARENT)["dossiers"] == initial
    finally:
        if getattr(frappe.local, "db", None):
            frappe.db.rollback()
        frappe.destroy()
    print("OK · reprise sans IA, modèle protégé, chiffres des deux consignes admis, nombre du modèle refusé, mère protégée, copie nettoyée.")


if __name__ == "__main__":
    main()
