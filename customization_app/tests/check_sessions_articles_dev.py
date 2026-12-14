"""Parcours réel sur une nouvelle copie DEV ; aucune connexion à la production.

ARTICLES_TEST_DB_ADMIN_FILE=/chemin/prive.json env/bin/python apps/customization_app/customization_app/tests/check_sessions_articles_dev.py
Le JSON privé fournit host/user/password de MariaDB DEV. La copie et son journal sont conservés pour inspection.
Les articles techniques créés sur la source DEV sont supprimés en fin de test.
"""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import uuid
from unittest.mock import patch

import frappe

from customization_app import mcp_articles as M
from customization_app.sessions_articles import service as S, worker as W, publication as P, plan


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
        frappe.connect()
    assert frappe.conf.developer_mode and frappe.local.site == "mysite.localhost"
    frappe.set_user("Administrator")
    cfg = {"enabled": True, "source_site": "mysite.localhost", "source_label": "DEV — recette, aucune production",
           "db_admin_file": os.environ["ARTICLES_TEST_DB_ADMIN_FILE"], "url_template": "http://{site}:8000",
           "site_suffix": ".localhost", "max_sessions_per_user": 20}
    frappe.conf.articles_sessions = cfg
    frappe.conf.articles_sessions_publication_enabled = True
    reuse = os.environ.get("ARTICLES_TEST_SESSION")
    original_creation = None
    if reuse:
        existing = S.load(reuse)
        assert existing.titre == "Recette automatisée des sessions"
        base = json.loads((W.bench() / "sites" / existing.site_session / "private/articles-session/base.json").read_text())
        candidates = [n for n in base["documents"]["Item"] if n.startswith("MCP-SESSION-TEST-")]
        assert len(candidates) == 1
        code = candidates[0]
        original_creation = base["identities"]["Item"][code]
    else:
        code = "MCP-SESSION-TEST-" + uuid.uuid4().hex[:10]
    new_code = code + "-RENOMME"
    session = None
    try:
        item = frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": "Fixture sessions",
                               "item_group": "Coudes", "stock_uom": "Pièce", "is_stock_item": 0,
                               "description": "Description initiale", "custom_sync_avec_woocommerce": 0,
                               "creation": original_creation,
                               "taxes": [{"item_tax_template": "TVA 19% - A&S"}]}).insert()
        if original_creation:
            # La fixture précédente a été nettoyée ; rétablir son identité pour réutiliser la copie de recette.
            frappe.db.set_value("Item", code, "creation", original_creation, update_modified=False)
            item.reload()
        frappe.db.commit()
        if reuse:
            session = reuse
            S.reprendre_session_articles(session)
            frappe.db.commit()
        else:
            with patch.object(frappe, "enqueue"):
                first = S.ouvrir_session_articles("Recette automatisée des sessions", demande=code)
                session = first["session"]
                assert S.ouvrir_session_articles("Même demande", demande=code)["session"] == session
                frappe.db.commit()
            print("Session créée sans doublon :", session, flush=True)
            W.preparer(session)
        view = S.voir_session_articles(session)
        assert view["etat"] == "Ouverte", view
        print("Copie MariaDB + fichiers prête ; source DEV conservée.", flush=True)
        def tool(name, **arguments):
            return M._appeler(name, {"session": session, **arguments})["resultat"]
        if reuse:
            preview = tool("renommer_article", code=new_code, nouveau_code=code)
            tool("renommer_article", code=new_code, nouveau_code=code, appliquer=1, modifie_le=preview["modifie_le"])
            preview = tool("editer_article", code=code, valeurs={"description": "Description initiale"})
            tool("editer_article", code=code, valeurs={"description": "Description initiale"}, appliquer=1, modifie_le=preview["modifie_le"])
        preview = tool("editer_article", code=code, valeurs={"description": "Description validée"})
        tool("editer_article", code=code, valeurs={"description": "Description validée"}, appliquer=1, modifie_le=preview["modifie_le"])
        preview = tool("renommer_article", code=code, nouveau_code=new_code)
        tool("renommer_article", code=code, nouveau_code=new_code, appliquer=1, modifie_le=preview["modifie_le"])
        assert frappe.db.exists("Item", code) and not frappe.db.exists("Item", new_code)
        assert frappe.db.get_value("Item", code, "description") == "Description initiale"
        print("Édition + renommage isolés ; source inchangée.", flush=True)
        review = S.preparer_revue_articles(session)
        assert review["revue"]["plan"]["renames"][0]["new"] == new_code
        assert len(review["revue"]["plan"]["operations"]) == 1, review["revue"]["plan"]
        try:
            tool("modifier_article", code=new_code, description="Interdit après revue")
            raise AssertionError("Écriture autorisée pendant la revue")
        except frappe.ValidationError:
            pass
        frappe.set_user("assistant.chatgpt@aquaworld.local")
        try:
            S.approuver(session, review["review_hash"])
            raise AssertionError("Le compte technique a approuvé")
        except frappe.PermissionError:
            pass
        frappe.set_user("Administrator")
        S.approuver(session, review["review_hash"])
        frappe.db.commit()
        print("Revue figée ; validation technique refusée ; validation humaine enregistrée.", flush=True)
        # Une modification concurrente de la même description doit bloquer tout le lot, renommage inclus.
        item.reload(); item.description = "Modification concurrente"; item.save(); frappe.db.commit()
        args = {"session": session, "review": review["revue"], "review_hash": review["review_hash"],
                "approved_by": "Administrator", "session_directory": str(W.bench() / "sites" / S.load(session).site_session)}
        try:
            P.publish(args)
            raise AssertionError("Conflit de production ignoré")
        except frappe.ValidationError as exc:
            assert exc.mcp_detail["error_code"] == "PUBLICATION_CONFLICT", exc
            assert any(c.get("field") == "description" for c in exc.mcp_detail.get("conflits", [])), exc.mcp_detail
        frappe.db.rollback()
        assert frappe.db.exists("Item", code) and not frappe.db.exists("Item", new_code)
        item.reload(); item.description = "Description initiale"; item.save(); frappe.db.commit()
        # Une modification sur un autre champ doit être conservée.
        item.description = "Description initiale"; item.weight_per_unit = 2.75; item.save(); frappe.db.commit()
        result = P.publish(args)
        assert not result["deja_publie"]
        assert frappe.db.get_value("Item", new_code, "description") == "Description validée"
        assert frappe.db.get_value("Item", new_code, "weight_per_unit") == 2.75
        assert P.publish(args)["deja_publie"]
        print("Conflit refusé sans renommage partiel ; publication native réussie ; champ indépendant conservé ; reprise sans doublon.", flush=True)
        with patch.object(frappe, "enqueue"):
            S.publier_session_articles(session, review["review_hash"])
            frappe.db.commit()
        # Simuler la réception d'un reçu après une réponse perdue avec le vrai chemin coordinateur.
        with patch.object(W, "source_rpc", side_effect=lambda operation, **kwargs: P.publish(kwargs)):
            W.publier(session)
        assert S.voir_session_articles(session)["etat"] == "Publiee"
        print(json.dumps({"session": session, "site": S.load(session).site_session, "etat": "Publiee", "recette": "OK"}), flush=True)
    finally:
        frappe.db.rollback()
        frappe.set_user("Administrator")
        # Nettoyage limité aux deux noms techniques générés par ce test.
        for name in (new_code, code):
            if frappe.db.exists("Item", name):
                frappe.delete_doc("Item", name, force=True, ignore_permissions=True)
        frappe.db.commit()
        frappe.destroy()


if __name__ == "__main__":
    main()
