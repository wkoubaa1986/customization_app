"""Recette n° 54, depuis frappe-bench/sites, sans copie ni écriture en base.

../env/bin/python ../apps/customization_app/customization_app/tests/check_lectures_directes_dev.py
"""
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.utils import cint

from customization_app import mcp_articles as mcp
from customization_app.assistant_editeur_articles import ErreurEdition
from customization_app.sessions_articles import plan, service, worker

SITE = "mysite.localhost"
SITES = Path("/workspace/development/frappe-bench/sites")


def appeler(nom, erreur=None, **arguments):
    requete = {"method": "tools/call", "params": {"name": nom, "arguments": arguments}}
    reponse = mcp.M.traiter(requete, mcp._appeler, mcp.CATALOGUE)["result"]
    contenu = reponse["structuredContent"]
    assert reponse["isError"] == bool(erreur), (nom, contenu.get("error_code"))
    if erreur:
        assert contenu["error_code"] == erreur, (nom, contenu["error_code"])
    return contenu


def session_active():
    # Une ligne fictive suffit pour tester l'erreur MCP et la reprise sans
    # verrouiller de compte ni consulter les sessions réelles du coordinateur.
    doc = frappe._dict(name="AS-" + "0" * 24, titre="Recette", etat="En revue",
                       owner=frappe.session.user, site_session="copie-simulee")
    cle = plan.digest([frappe.session.user, "recette"])

    def valeur(dt, filtres, *args, **kwargs):
        if dt == "User":
            return doc.owner
        assert dt == service.DT
        return doc.name if filtres == {"request_key": cle} else None

    with patch.object(frappe.db, "get_value", valeur), patch.object(frappe.db, "get_values", return_value=[doc]), \
            patch.object(service, "load", return_value=doc):
        refus = appeler("ouvrir_session_articles", erreur="ACTIVE_SESSION_LIMIT", demande="autre")
        active, = refus["sessions_actives"]
        assert active["session"] == doc.name and "reprendre_session_articles" in active["action"]
        assert active["url_revue"].endswith("?session=" + doc.name)
        assert appeler("ouvrir_session_articles", demande="recette")["session"] == doc.name
    print("Session en revue simulée, refus structuré et reprise par demande OK.")


def lectures():
    def lire(nom, **args):
        reponse = appeler(nom, **args)
        assert reponse["environnement"] == "Source publiée" and "session" not in reponse, nom
        return reponse["resultat"]

    code = lire("rechercher_articles", limite=1)["articles"][0]["name"]
    assert lire("chercher_article", texte=code, limite=1)
    assert lire("fiche_article", code=code)["code"] == code
    assert lire("lire_fiche_article", code=code, champs=["item_name"], tables=[])["code"] == code
    assert lire("listes_prix")["listes"]
    assert "tarifs" in lire("rechercher_tarifs", article=code, limite=1)
    assert lire("images_article", code=code)["code"] == code
    assert lire("voir_garantie", article=code)["article"] == code
    assert "anomalies" in lire("detecter_erreurs_catalogue", article=code, categories=["prix"], limite=1)
    print("Neuf lectures de la source DEV par les RPC réels OK.")

    appeler("editer_article", erreur="VALIDATION_ERROR", code=code)
    try:
        worker.source_rpc("read_tool", user=frappe.session.user, tool="editer_article", arguments={}, writing=False)
    except ErreurEdition as exc:
        assert "Seuls les outils de lecture" in str(exc)
    else:
        raise AssertionError("Le RPC source a accepté un outil d’écriture.")
    print("Écriture sans session refusée par le serveur et par le RPC de lecture OK.")


def main():
    if not __debug__ or Path.cwd().resolve() != SITES or worker.bench() != SITES.parent:
        raise ValueError("Lancer sans -O depuis frappe-bench/sites dans le DEV Aqua World.")
    frappe.init(site=SITE, sites_path=str(SITES))
    try:
        if frappe.local.site != SITE or not cint(frappe.conf.developer_mode) or frappe.conf.articles_session_id:
            raise ValueError("Cette recette exige le site de développement de référence.")
        frappe.connect()
        frappe.flags.read_only = True
        frappe.db.begin(read_only=True)
        # Configuration du seul processus de recette. Aucun chemin de provisionnement utilisable.
        frappe.conf.articles_sessions = dict(enabled=True, source_site=SITE, source_bench=str(SITES.parent),
                                             db_admin_file="inutilisé", url_template="http://{site}:8000")
        with patch.object(frappe, "enqueue", side_effect=AssertionError("Travail en file inattendu")), \
                patch.object(worker, "session_rpc", side_effect=AssertionError("Appel de copie inattendu")):
            session_active()
            lectures()
    finally:
        if getattr(frappe.local, "db", None):
            frappe.db.rollback()
        frappe.destroy()


if __name__ == "__main__":
    main()
