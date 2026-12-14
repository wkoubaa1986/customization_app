"""Parcours MCP sur DEV, avec fixtures techniques intégralement annulées.

Depuis frappe-bench : env/bin/python apps/customization_app/customization_app/tests/check_mcp_variants_dev.py
Ne crée pas la gamme métier et ne répare pas les rôles avant le test.
"""
import contextlib
import io
import uuid

import frappe


def main():
    with contextlib.redirect_stdout(io.StringIO()):
        frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
        frappe.connect()
    from customization_app import assistant_chatgpt as A, assistant_articles as R, mcp_dev as D, mcp_chatgpt as M

    suffix = uuid.uuid4().hex[:10]
    attribut = "MCP-TEST-CONFIG-" + suffix
    modele = "MCP-TEST-MODELE-" + suffix

    def appeler(nom, arguments=None, erreur=None):
        reponse = M.traiter({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                            "params": {"name": nom, "arguments": arguments or {}}}, D.appeler, D.CATALOGUE)
        resultat = reponse["result"]
        if erreur:
            assert resultat["isError"] and resultat["structuredContent"]["error_code"] == erreur, resultat
        else:
            assert not resultat["isError"], resultat
        return resultat["structuredContent"]

    try:
        assert frappe.local.site == "mysite.localhost" and D.actif(), "DEV uniquement"
        assert not frappe.flags.in_test, "Les contrôles de rôle ne doivent pas être court-circuités."
        assert {A.ROLE, R.ROLE} <= set(frappe.get_roles(A.UTILISATEUR)), "Rôles MCP DEV incomplets."
        frappe.set_user(A.UTILISATEUR)
        assert not frappe.has_permission("Item", "create"), "Aucun accès général au DocType ne doit être ajouté."
        identite = appeler("moi")
        assert identite["environnement"] == "DEV" and identite["site"] == "mysite.localhost"
        appeler("attributs_articles")
        appeler("chercher_article", {"texte": "armoire", "limite": 30})
        print("Lectures MCP et identité DEV : OK, avec les rôles réels du compte.")

        valeurs = [{"valeur": "Monophasé 230 V", "abrege": "MONO230"},
                   {"valeur": "Triphasé 400 V", "abrege": "TRI400"}]
        args = {"nom": attribut, "valeurs": valeurs}
        assert not appeler("enregistrer_attribut", args)["applique"]
        assert not frappe.db.exists("Item Attribute", attribut)
        creation = appeler("enregistrer_attribut", dict(args, appliquer=1))
        assert creation["cree"] and creation["nom"] == attribut
        assert appeler("enregistrer_attribut", dict(args, appliquer=1))["reutilise"]
        assert len(frappe.get_doc("Item Attribute", attribut).item_attribute_values) == 2
        appeler("enregistrer_attribut", {"nom": attribut, "appliquer": 1,
                "valeurs": [{"valeur": "Monophasé 230 V", "abrege": "AUTRE"}]}, erreur="VALIDATION_ERROR")
        assert len(frappe.get_doc("Item Attribute", attribut).item_attribute_values) == 2

        parent_args = {"code": modele, "nom": "Fixture technique MCP", "groupe": "Coudes",
                       "attributs": [attribut], "stock_suivi": 0, "description": "Description de test conservée."}
        appeler("creer_modele", parent_args)
        for valeur in valeurs:
            args_variante = {"modele": modele, "valeurs": {attribut: valeur["valeur"]}, "stock_suivi": 1}
            appeler("creer_variante", args_variante)
            # Une reprise de la même combinaison doit refuser le doublon.
            appeler("creer_variante", args_variante, erreur="VALIDATION_ERROR")
        appeler("creer_modele", parent_args, erreur="VALIDATION_ERROR")
        variantes = frappe.get_all("Item", filters={"variant_of": modele}, pluck="name")
        assert len(variantes) == 2
        for code in [modele, *variantes]:
            fiche = appeler("fiche_article", {"code": code})
            doc = frappe.get_doc("Item", code)
            assert len(doc.attributes) == 1 and doc.attributes[0].attribute == attribut
            assert doc.is_stock_item == int(code != modele)
            assert not doc.custom_sync_avec_woocommerce
            if code == modele:
                assert fiche["attributs_modele"] == [attribut]
            if code != modele:
                assert doc.variant_of == modele
                assert doc.attributes[0].attribute_value in {v["valeur"] for v in valeurs}
                appeler("modifier_article", {"code": code, "description": "Spécification technique de test."})
                assert frappe.db.get_value("Item", code, "description") == "Spécification technique de test."
            assert not frappe.db.exists("Product Bundle", {"new_item_code": code})
            for dt in ("Item Price", "Stock Ledger Entry", "Bin"):
                assert not frappe.db.exists(dt, {"item_code": code}), (dt, code)
            assert fiche["url"].startswith("http://localhost:8000/")
        ajout = {"nom": attribut, "valeurs": [{"valeur": "Option de test", "abrege": "TEST"}]}
        assert not appeler("enregistrer_attribut", ajout)["applique"]
        assert len(frappe.get_doc("Item Attribute", attribut).item_attribute_values) == 2
        appeler("enregistrer_attribut", dict(ajout, appliquer=1))
        assert len(frappe.get_doc("Item Attribute", attribut).item_attribute_values) == 3
        assert set(frappe.get_all("Item", filters={"variant_of": modele}, pluck="name")) == set(variantes)
        print("Attribut : aperçu, création, réutilisation, ajout de valeur et refus de renommage OK.")
        print("Modèle non stocké + 2 variantes stockées, attribut unique, liens DEV et reprise sans doublon : OK.")
        print("Aucun bundle, tarif, mouvement, position de stock ou publication WooCommerce.")

        frappe.set_user("Guest")
        for nom, args in [("moi", {}), ("attributs_articles", {}), ("chercher_article", {"texte": "armoire"}),
                          ("enregistrer_attribut", {"nom": attribut, "valeurs": valeurs, "appliquer": 1}),
                          ("creer_modele", parent_args), ("creer_variante", args_variante)]:
            appeler(nom, args, erreur="PERMISSION_DENIED")
        print("Utilisateur non autorisé refusé pour toutes les lectures/écritures du parcours : OK.")
    finally:
        frappe.db.rollback()
        assert not frappe.db.exists("Item Attribute", attribut)
        assert not frappe.db.exists("Item", modele)
        assert not frappe.db.exists("Item", {"variant_of": modele})
        frappe.destroy()
        print("Transaction annulée ; aucune fixture ni article métier conservé.")


if __name__ == "__main__":
    main()
