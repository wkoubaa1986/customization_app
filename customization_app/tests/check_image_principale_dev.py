"""Recette n° 47. Depuis frappe-bench, avec ARTICLES_TEST_DB_ADMIN_FILE défini :
env/bin/python apps/customization_app/customization_app/tests/check_image_principale_dev.py

Une copie neuve est conservée. Le provisionneur et les outils MCP utilisent cette
copie. Avec la publication déjà activée sur le DEV, le worker appelle la source
par RPC. Sinon, le même moteur de publication utilise la connexion DEV de la
recette avec le réglage en mémoire.
"""
import base64
from contextlib import nullcontext
from io import BytesIO
import os
from pathlib import Path
import uuid
from unittest.mock import patch

import frappe
from PIL import Image

from customization_app import assistant_medias, mcp_articles
from customization_app.sessions_articles import publication, service, worker


def photo(nom):
    # Octets propres à cet essai pour que la déduplication ne reprenne aucun fichier du DEV.
    stream = BytesIO()
    Image.frombytes("RGB", (4, 4), os.urandom(48)).save(stream, format="PNG")
    return {"contenu_base64": base64.b64encode(stream.getvalue()).decode(), "nom": nom + ".png"}


def pieces(code):
    rows = frappe.get_all("File", filters={"attached_to_doctype": "Item", "attached_to_name": code},
                          fields=["name", "file_url", "attached_to_field", "is_private"])
    return {r.name: (r.file_url, r.attached_to_field, r.is_private) for r in rows}


def publier(revue):
    ident, empreinte = revue["session"], revue["review_hash"]
    service.approuver(ident, empreinte)
    with patch.object(frappe, "enqueue"):
        service.publier_session_articles(ident, empreinte)
        frappe.db.commit()
    worker.publier(ident)
    etat = service.voir_session_articles(ident)
    assert etat["etat"] == "Publiee", etat["message"]


def source_dev(operation, **args):
    if operation == "inverse_review":
        return publication.inverse_review(**args)
    assert operation == "publish"
    return publication.publish(args)


def main():
    admin = os.environ["ARTICLES_TEST_DB_ADMIN_FILE"]
    sites = Path("/workspace/development/frappe-bench/sites")
    frappe.init(site="mysite.localhost", sites_path=str(sites))
    frappe.connect()
    assert frappe.local.site == "mysite.localhost" and frappe.conf.developer_mode and not frappe.conf.articles_session_id
    frappe.set_user("Administrator")
    frappe.flags.in_test = True
    frappe.conf.articles_sessions = dict(enabled=True, source_site=frappe.local.site, source_label="DEV recette 47",
                                        db_admin_file=admin, url_template="http://{site}:8000", site_suffix=".localhost",
                                        max_sessions_per_user=20)
    rpc_actif = frappe.conf.get("articles_sessions_publication_enabled")
    appels_source = nullcontext() if rpc_actif else patch.object(worker, "source_rpc", source_dev)
    frappe.conf.articles_sessions_publication_enabled = True
    prefix = "MCP-IMAGE-47-" + uuid.uuid4().hex
    ajout, choix = prefix + "-A", prefix + "-B"
    codes = (ajout, choix)
    initial = {}
    crees = []
    try:
        for code in codes:
            frappe.get_doc(dict(doctype="Item", item_code=code, item_name=code, description=code, item_group="Coudes",
                                stock_uom="Pièce", is_stock_item=0, custom_sync_avec_woocommerce=0,
                                taxes=[{"item_tax_template": "TVA 19% - A&S"}])).insert()
            crees.append(code)
            initial[code] = assistant_medias.ajouter_images_article(
                code, [photo(code + "-initiale")], principale=1, appliquer=1)["image_principale"]
        autre = assistant_medias.ajouter_images_article(choix, [photo(choix + "-existante")], appliquer=1)["images"][0]
        avant = {code: pieces(code) for code in codes}
        with patch.object(frappe, "enqueue"):
            session = service.ouvrir_session_articles("Recette image principale " + prefix, demande=prefix)["session"]
            frappe.db.commit()
        worker.preparer(session)
        etat = service.voir_session_articles(session)
        assert etat["etat"] == "Ouverte", etat["message"]

        def outil(nom, code, **args):
            return mcp_articles._appeler(nom, dict(session=session, code=code, **args))["resultat"]

        spec = photo(ajout + "-nouvelle")
        nouvelle = outil("ajouter_images_article", ajout, images=[spec], principale=1, appliquer=1)["images"][0]
        outil("definir_image_principale", choix, fichier=autre["fichier"], appliquer=1)
        for code, image in ((ajout, nouvelle), (choix, autre)):
            copie = outil("images_article", code)
            assert copie["image_principale"] == image["url"] and copie["total"] == 2
            assert frappe.db.get_value("Item", code, "image") == initial[code] and pieces(code) == avant[code]

        revue = service.preparer_revue_articles(session)
        lignes = revue["changements"]
        assert {(r["name"], r["before"], r["after"]) for r in lignes if r.get("field") == "image"} == {
            (ajout, initial[ajout], nouvelle["url"]), (choix, initial[choix], autre["url"])}
        assert {(r["kind"], r["name"]) for r in lignes if r["doctype"] == "File"} == {
            ("create", nouvelle["fichier"]), ("field", autre["fichier"])}
        assert len(lignes) == 4, lignes
        with appels_source:
            publier(revue)
            for code, image in ((ajout, nouvelle), (choix, autre)):
                assert frappe.db.get_value("Item", code, "image") == image["url"]
                assert pieces(code) == {**avant[code], image["fichier"]: (image["url"], "image", 0)}
            chemin = Path(frappe.get_doc("File", nouvelle["fichier"]).get_full_path())
            assert chemin.read_bytes() == base64.b64decode(spec["contenu_base64"])
            inverse = service.preparer_annulation_publication(session)
            assert not inverse["revue"]["obstacles"], inverse["revue"]["obstacles"]
            publier(inverse)
        assert not chemin.exists()
        for code in codes:
            assert frappe.db.get_value("Item", code, "image") == initial[code] and pieces(code) == avant[code]
        print("OK · publication et annulation", "par RPC" if rpc_actif else "dans le processus DEV",
              "· deux images principales, zéro doublon · copie conservée", session)
    finally:
        frappe.db.rollback()
        # Chaque File appartient à l'un des deux noms complets de cette exécution,
        # y compris un éventuel doublon créé par un hook au cours d'une recette en échec.
        for code in crees:
            for name in pieces(code):
                frappe.delete_doc("File", name, force=True, ignore_permissions=True)
            if frappe.db.exists("Item", code):
                frappe.delete_doc("Item", code, force=True, ignore_permissions=True)
        frappe.db.commit()
        frappe.destroy()


if __name__ == "__main__":
    main()
