"""Vérification sur le site DEV, transaction annulée à la fin.

Depuis frappe-bench : env/bin/python apps/customization_app/customization_app/tests/check_catalogue_dev.py
"""
import uuid

import frappe


def main():
    frappe.init(site="mysite.localhost", sites_path="/workspace/development/frappe-bench/sites")
    frappe.connect()
    from customization_app import assistant_catalogue as C, assistant_articles as R, assistant_valorisation as W
    try:
        assert frappe.conf.developer_mode, "DEV uniquement"
        user = frappe.get_doc("User", "assistant.chatgpt@aquaworld.local")
        assert R.ROLE in frappe.get_roles(user.name), "Le compte MCP DEV doit déjà porter Assistant Articles ; le test ne répare pas ses droits."
        frappe.set_user(user.name)
        position = frappe.db.sql("""select b.item_code,b.warehouse from tabBin b join tabWarehouse w on w.name=b.warehouse
            join tabItem i on i.name=b.item_code where b.actual_qty>0 and b.valuation_rate>0 and i.is_stock_item=1
            and w.company=%s order by b.stock_value desc limit 1""", R.CD.COMPANY, as_dict=True)[0]
        valorisation = W.valorisation_article(position.item_code, position.warehouse)
        bin_value = frappe.db.get_value("Bin", {"item_code": position.item_code, "warehouse": position.warehouse}, "stock_value")
        assert abs(valorisation["valeur_stock_enregistree"] - bin_value) < 0.001
        assert valorisation["cout_reference_ht"]["source"] == "stock_positif_pondere"
        assert len(valorisation["positions"]) == 1
        assert valorisation["methode"] == "Moving Average"
        historique = W.historique_valorisation(position.item_code, position.warehouse, limite=2)
        assert historique["total"] == frappe.db.count("Stock Ledger Entry", {"item_code": position.item_code,
            "warehouse": position.warehouse, "company": R.CD.COMPANY, "is_cancelled": 0})
        assert all(m.warehouse == position.warehouse for m in historique["mouvements"])
        global_stock = W.valorisation_stock(limite=1)
        attendu = frappe.db.sql("select sum(b.stock_value) from tabBin b join tabWarehouse w on w.name=b.warehouse where w.company=%s", R.CD.COMPANY)[0][0]
        assert abs(global_stock["total_valeur_stock"] - attendu) < 0.001
        assert global_stock["debut_suivant"] == 1 and global_stock["nombre_positions"] > 1
        assert W.valorisation_stock(limite=2)["total_valeur_stock"] == global_stock["total_valeur_stock"]
        print("Valorisation : valeurs ERPNext, méthode, périmètre entrepôt, historique et total indépendant de la pagination vérifiés")
        r = C.rechercher_articles(sans_image=1, exclure_groupes=["Services & Interventions"], limite=3)
        assert r["total"] > 3 and r["debut_suivant"] == 3
        assert all(not (x.image or "").strip() for x in r["articles"])
        page2 = C.rechercher_articles(sans_image=1, exclure_groupes=["Services & Interventions"], limite=3, debut=3)
        assert not {x.name for x in r["articles"]} & {x.name for x in page2["articles"]}
        services = frappe.db.sql("""select i.name from tabItem i join `tabItem Group` g on g.name=i.item_group
            join `tabItem Group` root on root.name='Services & Interventions'
            where g.lft>=root.lft and g.rgt<=root.rgt""", as_dict=True)
        all_rows = []
        offset = 0
        while offset is not None:
            p = C.rechercher_articles(sans_image=1, exclure_groupes=["Services & Interventions"], limite=100, debut=offset)
            all_rows.extend(p["articles"])
            offset = p["debut_suivant"]
        assert not {x.name for x in services} & {x.name for x in all_rows}
        assert len(all_rows) == r["total"]
        print("Recherche sans photo hors services :", r["total"], "articles ; pagination vérifiée")
        assert C.rechercher_ensembles(limite=1)["ensembles"]
        assert C.schema_promotions()["champs"]
        assert C.rechercher_promotions(limite=1)["promotions"]
        assert C.rechercher_articles(inclure_desactives=1, limite=1)["total"] == frappe.db.count("Item")
        assert {"Vente standard", "Compte Pro"} <= {p.name for p in C.listes_prix(type_liste="vente")["listes"]}

        suffix = uuid.uuid4().hex[:10]
        code = "MCP-TEST-" + suffix
        created_item = R.creer_article(code, "Test MCP catalogue", "Coudes", stock_suivi=0,
                                      prix={"Vente standard": 100, "Compte Pro": 80}, code_barres="MCPBAR-" + suffix)
        assert created_item["cree"]
        item = frappe.get_doc("Item", code)
        assert C.rechercher_articles(texte="MCPBAR-" + suffix)["articles"][0].name == code
        assert C.rechercher_tarifs(article=code)["total"] == 2
        tarif_values = {"item_code": code, "price_list": "Vente standard", "price_list_rate": 45,
                        "valid_from": "2000-01-01", "valid_upto": "2000-02-01"}
        assert not C.enregistrer_tarif(tarif_values)["applique"]
        assert C.rechercher_tarifs(article=code)["total"] == 2
        dated = C.enregistrer_tarif(tarif_values, appliquer=1)
        R.definir_prix(code, {"Vente standard": 110})
        assert frappe.db.get_value("Item Price", dated["nom"], "price_list_rate") == 45
        assert C.rechercher_tarifs(article=code, liste_prix="Vente standard", date=frappe.utils.nowdate())["tarifs"][0].price_list_rate == 110
        C.enregistrer_tarif({"price_list_rate": 47}, nom=dated["nom"], appliquer=1, modifie_le=dated["modifie_le"])
        assert frappe.db.get_value("Item Price", dated["nom"], "price_list_rate") == 47
        assert R._prix(code)["Vente standard"] == 110
        assert C.rechercher_tarifs(article=code, liste_prix="Vente standard", prix_max=50)["total"] == 1
        client = frappe.get_all("Customer", pluck="name", limit_page_length=1)[0]
        specific = C.enregistrer_tarif({"item_code": code, "price_list": "Vente standard", "price_list_rate": 60,
                                        "customer": client}, appliquer=1)
        R.definir_prix(code, {"Vente standard": 110})
        assert frappe.db.get_value("Item Price", specific["nom"], "price_list_rate") == 60
        assert C.rechercher_tarifs(article=code, liste_prix="Vente standard", client=client)["total"] == 1
        assert specific["nom"] not in {p.name for p in C.rechercher_tarifs(article=code, inclure_specifiques=0)["tarifs"]}
        assert R._prix(code)["Vente standard"] == 110
        print("Création article et code-barres : OK ; tarifs multi-listes, aperçu et modification précise vérifiés")
        original = item.item_name
        ops = [{"outil": "modifier_champs", "arguments": {"code": item.name, "valeurs": {"item_name": "Nom test modifié"}}}]
        assert not C.modifier_catalogue_lot(ops)["applique"]
        assert frappe.db.get_value("Item", item.name, "item_name") == original
        assert C.modifier_catalogue_lot(ops, appliquer=1)["applique"]
        ops[0]["arguments"]["valeurs"]["item_name"] = "Ne doit pas rester"
        ops.append({"outil": "modifier_champs", "arguments": {"code": item.name, "valeurs": {"name": "interdit"}}})
        try:
            C.modifier_catalogue_lot(ops, appliquer=1)
            raise AssertionError("Le lot invalide devait être refusé")
        except frappe.ValidationError:
            pass
        assert frappe.db.get_value("Item", item.name, "item_name") == "Nom test modifié"
        print("Lots : aperçu sans écriture, application, rollback après échec vérifiés")

        values = {"title": "MCP promotion test " + suffix, "apply_on": "Item Code",
                  "items": [{"item_code": item.name}], "rate_or_discount": "Discount Percentage",
                  "discount_percentage": 12, "has_priority": 1, "priority": "20", "disable": 0,
                  "for_price_list": "Compte Pro"}
        before = frappe.db.count("Pricing Rule")
        assert not C.enregistrer_promotion(values)["applique"]
        assert frappe.db.count("Pricing Rule") == before
        created = C.enregistrer_promotion(values, appliquer=1)
        assert created["applique"]
        simulated = C.simuler_promotions([{"code": item.name, "quantite": 2}], liste_prix="Compte Pro")
        result = simulated["resultats_erpnext"][0]
        assert result.discount_percentage == 12, result
        assert created["nom"] in result.pricing_rules
        assert simulated["lignes"][0]["price_list_rate"] == 80
        standard = C.simuler_promotions([{"code": item.name, "quantite": 2}], liste_prix="Vente standard")
        assert created["nom"] not in (standard["resultats_erpnext"][0].pricing_rules or "")
        assert standard["lignes"][0]["price_list_rate"] == 110
        assert created["nom"] in {p.name for p in C.rechercher_promotions(article=code, liste_prix="Compte Pro", inclure_generales=0)["promotions"]}
        assert created["nom"] not in {p.name for p in C.rechercher_promotions(article=code, liste_prix="Vente standard")["promotions"]}
        general = C.enregistrer_promotion(dict(values, title="MCP promotion test générale " + suffix,
                                               for_price_list=None, disable=1), appliquer=1)
        assert general["nom"] in {p.name for p in C.rechercher_promotions(article=code, liste_prix="Vente standard")["promotions"]}
        assert general["nom"] not in {p.name for p in C.rechercher_promotions(article=code, liste_prix="Vente standard", inclure_generales=0)["promotions"]}
        print("Promotions par liste : remise Compte Pro appliquée, Vente standard inchangée, règles générales distinguées")
        C.enregistrer_promotion({"rate_or_discount": "Rate", "rate": 75}, nom=created["nom"], appliquer=1)
        assert C.simuler_promotions([{"code": item.name, "prix": 100}], liste_prix="Compte Pro")["resultats_erpnext"][0].price_list_rate == 75
        C.enregistrer_promotion({"price_or_product_discount": "Product", "same_item": 1,
                                  "free_qty": 1, "min_qty": 2}, nom=created["nom"], appliquer=1)
        gift = C.simuler_promotions([{"code": item.name, "quantite": 2, "prix": 100}], liste_prix="Compte Pro")["resultats_erpnext"][0]
        assert gift.free_item_data[0]["item_code"] == item.name and gift.free_item_data[0]["qty"] == 1
        C.enregistrer_promotion({"disable": 1}, nom=created["nom"], appliquer=1)
        assert frappe.db.get_value("Pricing Rule", created["nom"], "disable") == 1
        print("Promotions : aperçu, création, remise 12 %, prix fixe, article offert et désactivation vérifiés")
        composants = frappe.get_all("Item", filters={"is_stock_item": 1, "has_variants": 0, "disabled": 0},
                                    pluck="name", limit_page_length=2, order_by="name")
        R.creer_ensemble(item.name, {composants[0]: 2})
        cout_bundle = W.valorisation_article(item.name)
        assert cout_bundle["valeur_stock_enregistree"] == 0
        assert cout_bundle["cout_reference_ht"]["source"] == "somme_composants"
        assert cout_bundle["ensemble"]["composants"][0]["quantite"] == 2
        assert C.rechercher_ensembles(composant=composants[0], texte=item.name)["total"] == 1
        assert not C.remplacer_composant(composants[0], composants[1], [item.name], facteur=2)["applique"]
        pb = frappe.db.get_value("Product Bundle", {"new_item_code": item.name}, "name")
        assert frappe.get_doc("Product Bundle", pb).items[0].item_code == composants[0]
        C.remplacer_composant(composants[0], composants[1], [item.name], facteur=2, appliquer=1)
        child = frappe.get_doc("Product Bundle", pb).items[0]
        assert child.item_code == composants[1] and child.qty == 4
        assert C.rechercher_articles(nature="ensemble", filtres=[{"champ": "name", "operateur": "=", "valeur": item.name}],
                                     exclure_groupes=["Services & Interventions"])["total"] == 1
        print("Ensembles : recherche par composant, remplacement, quantité et exclusion des services vérifiés")
        R.modifier_article(code, desactive=1, motif="Vérification du filtre des articles désactivés")
        assert C.rechercher_articles(texte=code)["total"] == 0
        assert C.rechercher_articles(texte=code, inclure_desactives=1)["total"] == 1
        print("Recherche globale : articles désactivés inclus uniquement sur demande")
        frappe.set_user("Guest")
        for outil, args in ((W.valorisation_article, (code,)), (W.historique_valorisation, (code,)), (W.valorisation_stock, ())):
            try:
                outil(*args)
                raise AssertionError("La valorisation doit refuser Guest")
            except frappe.PermissionError:
                pass
        try:
            C.rechercher_articles(limite=1)
            raise AssertionError("Guest devait être refusé")
        except frappe.PermissionError:
            pass
        print("Contrôle d'accès : utilisateur non autorisé refusé")
    finally:
        frappe.db.rollback()
        frappe.clear_cache(user="assistant.chatgpt@aquaworld.local")
        frappe.destroy()
        print("Transaction de test annulée")


if __name__ == "__main__":
    main()
