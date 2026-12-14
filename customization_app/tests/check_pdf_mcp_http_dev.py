"""Téléchargement HTTP MCP d'un PDF synthétique ; fixtures créées puis supprimées.

Aucun document métier n'est téléchargé, aucune copie locale n'est conservée.
Depuis frappe-bench : env/bin/python apps/customization_app/customization_app/tests/check_pdf_mcp_http_dev.py
"""
import base64
import contextlib
import hashlib
import io
import json
import uuid

import frappe
import pymupdf
import requests
from frappe.utils.password import get_decrypted_password

USER = "assistant.chatgpt@aquaworld.local"
SITE = "mysite.localhost"
ENDPOINT = "http://127.0.0.1:8000/api/method/customization_app.mcp_chatgpt.serveur"


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        frappe.init(site=SITE, sites_path="/workspace/development/frappe-bench/sites")
        frappe.connect()
    from customization_app import mcp_dev as D
    from aquaworld_ia.documents_produit import service as API, contexte as C
    assert frappe.local.site == SITE and D.actif() and not frappe.flags.in_test
    suffix = uuid.uuid4().hex[:12]
    code = "MCP-PDF-HTTP-" + suffix
    dossier = version = None
    try:
        frappe.set_user("Administrator")
        frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": "Fixture PDF MCP HTTP",
                        "item_group": "Coudes", "stock_uom": "Pièce", "is_stock_item": 0,
                        "taxes": [{"item_tax_template": "TVA 19% - A&S"}],
                        "description": "Article temporaire de recette HTTP", "custom_sync_avec_woocommerce": 0}).insert()
        frappe.set_user(USER)
        dossier = API.creer(code)["name"]
        v = API.nouvelle_version(dossier, "Fiche technique", {"titre": "PDF MCP de test", "resume": "Contenu synthétique sans données métier", "points_a_verifier": []}, C.contexte(API.dossier(dossier)))
        version = v.name
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((30, 40), "PDF synthetique - recette HTTP MCP - " + suffix)
            octets = pdf.tobytes()
        f = frappe.get_doc({"doctype": "File", "file_name": code + ".pdf", "content": octets,
                            "attached_to_doctype": "Document Produit", "attached_to_name": version, "is_private": 1}).insert()
        v.db_set("pdf", f.file_url)
        frappe.db.commit()

        cle = frappe.db.get_value("User", USER, "api_key") + ":" + get_decrypted_password("User", USER, "api_secret")
        session = requests.Session()
        session.trust_env = False
        session.headers.update({"X-Frappe-Site-Name": SITE, "X-Cle": cle})

        def appeler(method, params):
            r = session.post(ENDPOINT, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=20, allow_redirects=False)
            assert r.status_code == 200, r.status_code
            resultat = r.json()
            assert "error" not in resultat, resultat.get("error")
            resultat = resultat["result"]
            assert not resultat.get("isError"), resultat.get("structuredContent")
            return resultat

        identite = appeler("initialize", {})["serverInfo"]
        catalogue = appeler("tools/list", {})["tools"]
        telecharger = lambda arguments: appeler("tools/call", {"name": "telecharger_document_produit", "arguments": arguments})
        resultat = telecharger({"document": version})
        info = resultat["structuredContent"]
        ressource = next(b["resource"] for b in resultat["content"] if b["type"] == "resource")
        assert ressource["mimeType"] == "application/pdf"
        recu = base64.b64decode(ressource["blob"], validate=True)
        assert recu == octets
        assert hashlib.sha256(recu).hexdigest() == info["sha256"]
        assert info["prive"] and info["statut"] == "Brouillon"
        with pymupdf.open(stream=recu, filetype="pdf") as pdf:
            assert suffix in pdf[0].get_text()
        assemble, debut, morceaux = b"", 0, 0
        while debut is not None:
            r = telecharger({"document": version, "mode": "base64", "debut": debut, "taille": 256,
                             "sha256_attendu": info["sha256"]})["structuredContent"]
            assemble += base64.b64decode(r["contenu_base64"], validate=True)
            debut = r["debut_suivant"]
            morceaux += 1
        assert assemble == octets and morceaux > 1
        sans_cle = requests.post(ENDPOINT, headers={"X-Frappe-Site-Name": SITE}, json={"jsonrpc": "2.0", "id": 1,
                                "method": "tools/call", "params": {"name": "telecharger_document_produit", "arguments": {"document": version}}}, timeout=20)
        assert sans_cle.status_code == 401
        print(json.dumps({"serveur": identite, "outils": len(catalogue), "pdf_synthetique": True,
                          "octets": len(recu), "morceaux": morceaux, "integrite": "OK", "sans_authentification": 401}, ensure_ascii=False))
    finally:
        frappe.db.rollback()
        frappe.set_user("Administrator")
        if version:
            for nom in frappe.get_all("File", filters={"attached_to_doctype": "Document Produit", "attached_to_name": version}, pluck="name"):
                frappe.delete_doc("File", nom, delete_permanently=True)
            if frappe.db.exists("Document Produit", version):
                frappe.delete_doc("Document Produit", version, delete_permanently=True)
        if dossier and frappe.db.exists("Dossier Produit", dossier):
            frappe.delete_doc("Dossier Produit", dossier, delete_permanently=True)
        if frappe.db.exists("Item", code):
            frappe.delete_doc("Item", code, delete_permanently=True)
        frappe.db.commit()
        assert not frappe.db.exists("Item", code)
        assert not version or not frappe.db.exists("Document Produit", version)
        assert not dossier or not frappe.db.exists("Dossier Produit", dossier)
        frappe.destroy()
        print("Fixtures HTTP supprimées ; aucun PDF métier lu ou copié.")


if __name__ == "__main__":
    main()
