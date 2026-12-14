"""Recette DEV : création article/prix/pièce jointe, panne au milieu du lot et reprise.

Exécuter avec le Python du bench, sans connexion ni configuration de production.
"""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import uuid
from unittest.mock import patch

import frappe

from customization_app.sessions_articles import catalogue, plan, publication as P


def main():
    frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
    frappe.connect()
    assert frappe.local.site == "mysite.localhost" and frappe.conf.developer_mode
    frappe.set_user("Administrator")
    frappe.conf.articles_sessions_publication_enabled = True
    # Éviter les jobs WooCommerce pour ces fixtures ; les validations ERPNext restent actives.
    frappe.flags.in_test = True
    suffix = uuid.uuid4().hex[:12]
    session = "AS-" + uuid.uuid4().hex[:24]
    code, price, file = "MCP-PUBLISH-TEST-" + suffix, "MCP-PRICE-TEST-" + suffix, "MCP-FILE-TEST-" + suffix
    url = "/files/mcp-publication-test-" + suffix + ".txt"
    target = Path(frappe.get_site_path("public", url.lstrip("/")))
    content = b"Piece jointe de recette des sessions articles.\n"
    try:
        signature, links = catalogue.schema()
        base = {"schema": signature, "links": links, "documents": {dt: {} for dt in plan.DOCTYPES},
                "identities": {dt: {} for dt in plan.DOCTYPES}}
        proposed = copy.deepcopy(base)
        item = frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": "Recette publication",
                               "description": "Création validée", "stock_uom": "Pièce", "item_group": "Coudes",
                               "is_stock_item": 0, "custom_sync_avec_woocommerce": 0,
                               "taxes": [{"item_tax_template": "TVA 19% - A&S"}]}).insert()
        price_list = frappe.db.get_value("Price List", {"enabled": 1, "selling": 1}, "name")
        tariff = frappe.get_doc({"doctype": "Item Price", "item_code": code, "price_list": price_list,
                                 "price_list_rate": 123.45}).insert(set_name=price)
        target.write_bytes(content)
        attachment = frappe.get_doc({"doctype": "File", "file_name": target.name, "file_url": url,
                                    "attached_to_doctype": "Item", "attached_to_name": code,
                                    "is_private": 0}).insert(set_name=file)
        original_target = target
        url = attachment.file_url
        target = Path(frappe.get_site_path("public", url.lstrip("/")))
        # Capturer des valeurs réellement acceptées par ERPNext, puis annuler la préparation.
        for doc in (item, tariff, attachment):
            doc.reload()
            proposed["documents"][doc.doctype][doc.name] = catalogue.document(doc)
        frappe.db.rollback()
        target.unlink(missing_ok=True)
        original_target.unlink(missing_ok=True)
        review = {"plan": plan.build(base, proposed), "source": frappe.local.site, "snapshot_at": "recette",
                  "files": [{"url": url, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}]}
        with tempfile.TemporaryDirectory(prefix="articles-publication-test-") as directory:
            root = Path(directory)
            (root / "site_config.json").write_text(json.dumps({"articles_session_id": session}))
            (root / "public/files").mkdir(parents=True)
            (root / "public" / url.lstrip("/")).write_bytes(content)
            args = {"session": session, "review": review, "review_hash": plan.digest(review),
                    "approved_by": "Administrator", "session_directory": directory}
            setter = P._set_values
            def interrupted(doc, values):
                if doc.doctype == "Item Price":
                    raise RuntimeError("Panne simulée après création de l'article")
                return setter(doc, values)
            with patch.object(P, "_set_values", side_effect=interrupted):
                try:
                    P.publish(args)
                    raise AssertionError("La panne simulée a été ignorée")
                except RuntimeError as exc:
                    assert "Panne simulée" in str(exc)
            assert not frappe.db.exists("Item", code)
            assert not frappe.db.exists(P.RECEIPT, session)
            assert not target.exists()
            assert plan.digest(review) == args["review_hash"]
            print("Panne au milieu du lot : article, reçu et fichier annulés.", flush=True)
            try:
                result = P.publish(args)
            except frappe.ValidationError as exc:
                print(getattr(exc, "mcp_detail", {}), flush=True)
                raise
            assert result["documents"] == 3 and not result["deja_publie"]
            assert frappe.db.get_value("Item", code, "description") == "Création validée"
            assert frappe.db.get_value("Item Price", price, "price_list_rate") == 123.45
            assert frappe.db.get_value("File", file, "attached_to_name") == code
            assert target.read_bytes() == content
            assert P.publish(args)["deja_publie"]
            print("Création article + prix + pièce jointe : publication et reprise sans doublon OK.", flush=True)
    finally:
        frappe.db.rollback()
        for dt, name in (("File", file), ("Item Price", price), ("Item", code)):
            if frappe.db.exists(dt, name):
                frappe.delete_doc(dt, name, force=True, ignore_permissions=True)
        frappe.db.delete(P.RECEIPT, {"name": session})
        frappe.db.commit()
        target.unlink(missing_ok=True)
        frappe.destroy()


if __name__ == "__main__":
    main()
