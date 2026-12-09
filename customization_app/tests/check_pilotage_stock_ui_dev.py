"""Recette navigateur DEV du pilotage stock, sans enregistrement métier.

Crée une session Hédi temporaire en mémoire, supprimée dans finally. Aucun
jeton n'est affiché ni écrit dans un fichier. Lance une instance WSGI locale,
sans réutiliser ni modifier les sessions d'articles ou la configuration du site.

Depuis frappe-bench : env/bin/python apps/customization_app/customization_app/tests/check_pilotage_stock_ui_dev.py
"""
from __future__ import annotations

import json
import os
import threading

import frappe
import frappe.app
from frappe.sessions import Session, delete_session
from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request


SITE = "mysite.localhost"
SITES = "/workspace/development/frappe-bench/sites"
USER = "hedi.ibidhi@gmail.com"
PAGE = 'frappe.pages["pilotage-stock-achats"].psa'


def business_snapshot():
    """Empreinte agrégée : détecter une écriture involontaire sans exporter de données."""
    result = {}
    for doctype in ("Stock Entry", "Stock Ledger Entry", "Purchase Order", "Sales Order", "Delivery Note", "Regle Pilotage Stock"):
        result[doctype] = frappe.db.sql(
            f"select count(*), max(modified) from `tab{doctype}`"
        )[0]
    return result


def main():
    from playwright.sync_api import sync_playwright

    os.chdir(SITES)
    frappe.init(site=SITE, sites_path=SITES)
    frappe.connect()
    assert frappe.conf.developer_mode, "Recette réservée à DEV."
    assert frappe.db.get_value("User", USER, "enabled"), "Utilisateur de recette inactif."
    assert "Pilotage stock achats" in frappe.get_roles(USER), "Rôle de pilotage absent."
    before = business_snapshot()
    frappe.local.request = Request(EnvironBuilder(path="/", base_url="http://127.0.0.1").get_environ())
    frappe.local.request_ip = "127.0.0.1"
    login = Session(user=USER, user_type="System User", full_name="Recette pilotage stock DEV")
    sid = login.sid
    frappe.db.commit()
    frappe.destroy()

    server = None
    started = False
    try:
        frappe.app._sites_path = SITES
        # Le middleware /files se base sur _site/Host, pas sur X-Frappe-Site-Name.
        # Ce réglage reste local au processus de recette.
        frappe.app._site = SITE
        app = frappe.app.application_with_statics()
        app.debug = False
        app.config = {"SERVER_NAME": None}

        class Quiet(WSGIRequestHandler):
            def log(self, *args, **kwargs):
                pass

        server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=Quiet)
        url = "http://127.0.0.1:" + str(server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        started = True
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True, executable_path=os.environ.get("CHROMIUM_EXECUTABLE"),
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )
            context = browser.new_context(
                viewport={"width": 1440, "height": 1050},
                extra_http_headers={"X-Frappe-Site-Name": SITE},
            )
            context.add_cookies([{"name": "sid", "value": sid, "url": url, "httpOnly": True}])
            page = context.new_page()
            context.route("**/__pilotage_missing_image_test__.png", lambda route: route.fulfill(status=404, content_type="text/plain", body="Image absente pour recette"))
            page.set_default_timeout(45000)
            errors, writes, commitment_requests = [], [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("request", lambda request: writes.append(request.url.split("?")[0])
                    if "pilotage_stock.save_rule" in request.url else None)
            page.on("request", lambda request: commitment_requests.append(request.url.split("?")[0])
                    if "pilotage_stock.get_commitments" in request.url else None)

            def loaded():
                page.wait_for_function(f"window.frappe && frappe.pages['pilotage-stock-achats'] && {PAGE} && {PAGE}.data && !{PAGE}.loading")
                page.locator('.ps-page [data-ps="content"]').wait_for(state="visible")

            def close_dialog():
                page.wait_for_function("window.cur_dialog && cur_dialog.display")
                page.evaluate("if (window.cur_dialog) cur_dialog.hide()")
                page.locator(".modal:visible").wait_for(state="hidden")
                page.locator(".modal-backdrop").wait_for(state="detached")

            def settled_photo():
                page.wait_for_function("""() => {
                    const modal = document.querySelector('.modal.show');
                    const dialog = modal && modal.querySelector('.modal-dialog');
                    const image = modal && modal.querySelector('.ps-photo-full');
                    return window.cur_dialog && cur_dialog.display && modal && dialog
                        && getComputedStyle(modal).opacity === '1'
                        && getComputedStyle(dialog).transform === 'none'
                        && image && image.complete && image.naturalWidth > 0;
                }""")
                assert page.locator('.modal.show .modal-dialog').evaluate("el => {const r=el.getBoundingClientRect();return r.top>=0 && r.bottom<=window.innerHeight}")

            def fournisseurs_locaux():
                page.get_by_role("tab", name="Fournisseurs locaux").click()
                panel = page.locator('[data-panel="suppliers"]')
                panel.locator("[data-local-supplier]").first.wait_for()
                data = page.evaluate(f"{PAGE}.localSuppliers.data.fournisseurs")
                assert len(data) == panel.locator("[data-local-supplier]").count()
                sans_achat = next(s for s in data if not s["articles"])
                bouton = panel.get_by_role("button", name=sans_achat["supplier_name"], exact=False).first
                if bouton.get_attribute("aria-expanded") == "false":
                    bouton.click()
                assert panel.get_by_text("Aucun achat facturé pour ce fournisseur.").is_visible()
                exemple = next(a for s in data for a in s["articles"] if a["code"] and a["prix"] is not None)
                panel.get_by_role("searchbox").fill(exemple["code"])
                panel.locator(".ps-item-with-photo").first.wait_for()
                panel.locator("[data-local-history]").first.click()
                page.locator(".modal:visible a[href*='purchase-invoice']").first.wait_for()
                close_dialog()
                panel.get_by_role("searchbox").fill("")
                page.get_by_role("tab", name="Analyse", exact=True).click()

            def commitment_popup():
                """Tracer un vrai engagement, ses liens et les états réseau, sans document d'essai."""
                assert not commitment_requests, "Le détail ne doit être lu qu'au clic."
                selected = page.evaluate(f"{PAGE}.data.rows.find(r=>r.item_code==='Acc009-A' && r.reserved_qty>0 && r.recommendation_eligible) || {PAGE}.data.rows.find(r=>r.reserved_qty>0 && r.recommendation_eligible)")
                assert selected, "Un article engagé est nécessaire à la recette."
                page.locator('[data-filter="warehouse"]').select_option(selected["warehouse"])
                page.locator('[data-filter="search"]').fill(selected["item_code"])
                page.wait_for_timeout(250)
                page.locator('[data-tab="priorities"]').click()
                button = page.locator(f'[data-panel="priorities"] [data-commitments="{selected["_index"]}"]')
                with page.expect_response(lambda response: "pilotage_stock.get_commitments" in response.url) as response_info:
                    button.click()
                response = response_info.value
                assert response.status == 200
                detail = response.json()["message"]
                assert detail["commitments_since"] == "2026-01-01"
                assert all(line.get("order_date") >= detail["commitments_since"] for line in detail["lines"] if line.get("doctype") == "Sales Order")
                popup = page.locator('.modal.show .ps-commitments[data-commitments-state="ready"]')
                popup.wait_for(state="visible")
                assert detail["item_code"] == selected["item_code"] and detail["warehouse"] == selected["warehouse"]
                assert abs(sum(line["qty"] for line in detail["lines"]) - detail["reserved_qty"]) < 0.00001
                assert abs(detail["qty"] - detail["reserved_qty"] - detail["available_qty"]) < 0.00001
                displayed = popup.locator('[data-commitments-lines] tr[data-source-key]')
                assert displayed.count() == len(detail["lines"])
                assert abs(sum(float(value) for value in displayed.evaluate_all("els=>els.map(el=>el.dataset.sourceQty)")) - detail["reserved_qty"]) < 0.00001
                assert "Engagé" in popup.inner_text() or "engagé" in popup.inner_text()
                assert popup.locator('[data-commitments-since="2026-01-01"]').is_visible()
                if detail["excluded_lines"]:
                    older = popup.locator('[data-excluded-commitments]')
                    assert older.count() == 1 and older.get_attribute("open") is None
                    assert older.locator('tr[data-excluded-source-key]').count() == len(detail["excluded_lines"])
                    assert abs(sum(line["qty"] for line in detail["excluded_lines"]) - detail["excluded_qty"]) < 0.00001
                    assert all(not line.get("order_date") or line["order_date"] < detail["commitments_since"] for line in detail["excluded_lines"])
                if any(line["overdue"] for line in detail["lines"]):
                    assert "retard" in popup.inner_text().lower()
                page.wait_for_function("getComputedStyle(document.querySelector('.modal.show')).opacity === '1'")
                page.screenshot(path="/tmp/pilotage-stock-dev-engagements.png", full_page=False)
                reference = next(ref for line in detail["lines"] for ref in line["references"] if ref["doctype"] == "Sales Order")
                popup.get_by_role("link", name=reference["name"], exact=True).first.click()
                page.wait_for_function("name=>window.cur_frm && cur_frm.doc && cur_frm.doc.name===name && frappe.get_route()[1]==='Sales Order'", arg=reference["name"])
                page.evaluate("frappe.set_route('pilotage-stock-achats')")
                page.wait_for_function("frappe.get_route()[0]==='pilotage-stock-achats'")
                loaded()

                # Une erreur doit laisser un bouton de reprise ; aucun chiffre inventé.
                page.route("**/api/method/customization_app.pilotage_stock.get_commitments", lambda route: route.fulfill(status=503, content_type="application/json", body='{"message":"Indisponible pour recette"}'), times=1)
                page.locator('[data-panel="priorities"] [data-commitments]').first.click()
                failed = page.locator('.modal.show .ps-commitments[data-commitments-state="error"]')
                failed.wait_for(state="visible")
                failed.locator('[data-commitments-retry]').click()
                popup.wait_for(state="visible")
                close_dialog()

                # Un changement du chiffre mémorisé doit être signalé par rapport au détail frais.
                page.evaluate(f"const p={PAGE};const r=p.rows().find(r=>r.reserved_qty>0);r.reserved_qty+=1;p.render()")
                page.locator('[data-panel="priorities"] [data-commitments]').first.click()
                popup.wait_for(state="visible")
                popup.locator('[data-commitments-refresh-dashboard]').click()
                loaded()
                page.locator('.modal:visible').wait_for(state="hidden")

                # Même détail depuis la matrice et depuis la fiche, puis en petit écran.
                page.locator('[data-tab="stocks"]').click()
                page.locator('[data-panel="stocks"] [data-commitments]').first.click()
                popup.wait_for(state="visible")
                close_dialog()
                page.locator('[data-panel="stocks"] [data-row]').first.click()
                page.locator('.modal.show [data-commitments]').first.wait_for(state="visible")
                page.locator('.modal.show [data-commitments]').first.click()
                popup.wait_for(state="visible")
                page.set_viewport_size({"width": 390, "height": 844})
                assert popup.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
                page.screenshot(path="/tmp/pilotage-stock-dev-engagements-mobile.png", full_page=False)
                close_dialog()
                page.set_viewport_size({"width": 1440, "height": 1050})
                page.locator('[data-filter="search"]').fill("")
                page.locator('[data-filter="warehouse"]').select_option("")
                page.locator('[data-tab="analysis"]').click()
                page.wait_for_timeout(250)
                assert not writes and not errors
                print("OK : détail engagé au clic, somme des sources, ouverture commande, erreur/reprise, fraîcheur, accès matrice/fiche et mobile.", flush=True)

            def bundle_models():
                """Comparer les variantes affichées aux données, sans reprendre le filtre de l'UI."""
                panel = page.locator('[data-panel="bundles"]')
                page.locator('[data-filter="search"]').fill("")
                for key in ("warehouse", "group", "status"):
                    page.locator(f'[data-filter="{key}"]').select_option("")
                page.wait_for_timeout(250)
                page.locator('[data-tab="bundles"]').click()
                if panel.locator('[data-bundle-view="detail"]').is_visible():
                    panel.locator('[data-bundle-back]').click()
                panel.locator('[data-bundle-view="models"]').wait_for(state="visible")
                assert not page.locator('.modal:visible').count(), "Les modèles restent dans la page."
                snapshot = page.evaluate(f"""() => ({{
                    bundles: {PAGE}.data.bundles,
                    warehouses: {PAGE}.data.warehouses,
                    groups: {PAGE}.data.group_tree,
                    available: {PAGE}.data.rows.map(r=>[r.item_code,r.warehouse,r.available_qty])
                }})""")
                bundles = snapshot["bundles"]
                grouped = {}
                for bundle in bundles:
                    key = bundle.get("variant_of") or (bundle.get("model") or {}).get("item_code")
                    if key:
                        grouped.setdefault(key, []).append(bundle)
                model_code = "AP-C+" if "AP-C+" in grouped else next(
                    (key for key, variants in grouped.items() if len(variants) > 1), None)
                assert model_code, "Un modèle avec plusieurs variantes est nécessaire à la recette."
                variants = grouped[model_code]
                warehouses = snapshot["warehouses"]
                warehouse = next((w["name"] for w in warehouses if "Magasins" in w["name"]), warehouses[0]["name"])
                other_warehouse = next((w["name"] for w in warehouses if w["name"] != warehouse), None)
                available = {(code, wh): qty for code, wh, qty in snapshot["available"]}

                def model_row():
                    return panel.locator(f'tr[data-bundle-model-code={json.dumps(model_code)}]')

                def detail():
                    return panel.locator(f'[data-bundle-view="detail"][data-bundle-model-code={json.dumps(model_code)}]')

                def bundle_screenshot(path):
                    page.locator(".modal-backdrop").wait_for(state="detached")
                    panel.evaluate("el=>el.scrollIntoView({block:'start'})")
                    page.screenshot(path=path, full_page=False)

                def state(bundle, wh):
                    entry = next((entry for entry in bundle["by_warehouse"] if entry["warehouse"] == wh), None)
                    if not entry or entry.get("issues") or entry.get("status") == "a_verifier" or entry.get("capacity") is None:
                        return "check"
                    return "ready" if entry["capacity"] > 0 else "blocked"

                def expected_codes(state_filter="all", wh=warehouse, candidates=None):
                    return {b["item_code"] for b in (variants if candidates is None else candidates)
                            if state_filter == "all" or state(b, wh) == state_filter}

                def assert_variants(expected):
                    """Lire aussi les pages suivantes si un modèle dépasse la taille d'une page."""
                    found = []
                    while True:
                        found.extend(detail().locator('tr[data-bundle-variant]').evaluate_all(
                            "els=>els.map(el=>el.dataset.bundleVariant)"))
                        next_page = panel.locator('[data-page-step="1"]')
                        if not next_page.count() or next_page.first.is_disabled():
                            break
                        next_page.first.click()
                    assert len(found) == len(set(found)), "Une variante apparaît plusieurs fois."
                    assert set(found) == expected, {"expected": sorted(expected), "displayed": sorted(found)}
                    previous_page = panel.locator('[data-page-step="-1"]')
                    while previous_page.count() and not previous_page.first.is_disabled():
                        previous_page.first.click()

                model_row().wait_for(state="visible")
                page.locator('[data-filter="search"]').fill(model_code)
                page.wait_for_timeout(250)
                bundle_screenshot("/tmp/pilotage-stock-dev-bundles-modeles.png")
                page.locator('[data-filter="search"]').fill("")
                page.wait_for_timeout(250)
                model_row().locator(f'[data-bundle-warehouse={json.dumps(warehouse)}]').click()
                detail().wait_for(state="visible")
                assert not page.locator('.modal:visible').count()
                assert panel.locator('[data-bundle-detail-warehouse]').input_value() == warehouse
                assert page.locator('[data-filter="warehouse"]').input_value() == "", "Le choix local ne doit pas modifier le filtre global."
                assert panel.locator('[data-bundle-state]').input_value() == "all"
                assert_variants(expected_codes())
                for value in ("ready", "blocked", "check", "all"):
                    panel.locator('[data-bundle-state]').select_option(value)
                    assert_variants(expected_codes(value))

                # Les composants bloquants sont déduits des quantités requises et du disponible.
                impacted = {}
                for bundle in variants:
                    if state(bundle, warehouse) != "blocked":
                        continue
                    required = {}
                    for component in bundle["components"]:
                        if component["required_qty"] > 0:
                            code = component["item_code"]
                            required[code] = required.get(code, 0) + component["required_qty"]
                    for code, quantity in required.items():
                        if quantity - max(available.get((code, warehouse), 0), 0) > 0.000001:
                            impacted.setdefault(code, set()).add(bundle["item_code"])
                assert impacted, "Un composant manquant est nécessaire à la recette du filtre d'impact."
                component = "M-75-DF" if "M-75-DF" in impacted else max(impacted, key=lambda code: len(impacted[code]))
                panel.locator(f'[data-bundle-impact={json.dumps(component)}]').click()
                assert panel.locator('[data-bundle-state]').input_value() == "blocked"
                assert_variants(impacted[component])
                panel.locator('[data-bundle-state]').select_option("ready")
                assert not panel.locator('[data-bundle-impact-clear]').count(), "Réalisables doit effacer le filtre d'un composant bloquant."
                assert_variants(expected_codes("ready"))
                panel.locator('[data-bundle-state]').select_option("all")
                panel.locator(f'[data-bundle-impact={json.dumps(component)}]').click()
                panel.locator('[data-bundle-impact-clear]').click()
                assert panel.locator('[data-bundle-state]').input_value() == "blocked"
                assert_variants(expected_codes("blocked"))
                panel.locator('[data-bundle-state]').select_option("all")
                if other_warehouse:
                    panel.locator('[data-bundle-detail-warehouse]').select_option(other_warehouse)
                    for value in ("ready", "blocked", "check", "all"):
                        panel.locator('[data-bundle-state]').select_option(value)
                        assert_variants(expected_codes(value, other_warehouse))
                    panel.locator('[data-bundle-detail-warehouse]').select_option(warehouse)

                # La composition garde sa fiche existante, après navigation dans les variantes.
                detail().locator('[data-bundle]').first.click()
                page.locator('.modal:visible .ps-dialog .ps-table').wait_for(state="visible")
                assert "Composant" in page.locator('.modal:visible .ps-dialog').inner_text()
                assert page.locator('.modal:visible .ps-detail-metric').count() == 1, "La composition reprend uniquement l'entrepôt analysé."
                warehouse_label = next(w.get("label") or w["name"] for w in warehouses if w["name"] == warehouse)
                assert warehouse_label in page.locator('.modal:visible .ps-detail-metric').inner_text()
                close_dialog()
                detail().wait_for(state="visible")
                bundle_screenshot("/tmp/pilotage-stock-dev-bundles-variantes.png")
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.locator('.ps-page').evaluate("el=>el.scrollWidth<=el.clientWidth+1")
                bundle_screenshot("/tmp/pilotage-stock-dev-bundles-mobile.png")
                previous_theme = page.evaluate("document.documentElement.getAttribute('data-theme')")
                page.evaluate("document.documentElement.setAttribute('data-theme','dark')")
                bundle_screenshot("/tmp/pilotage-stock-dev-bundles-dark.png")
                page.evaluate("theme=>theme===null ? document.documentElement.removeAttribute('data-theme') : document.documentElement.setAttribute('data-theme',theme)", previous_theme)
                page.set_viewport_size({"width": 1440, "height": 1050})
                panel.locator('[data-bundle-back]').click()
                panel.locator('[data-bundle-view="models"]').wait_for(state="visible")

                # Recherche et familles globales réduisent les variantes du modèle.
                selected = variants[0]
                search = selected["item_code"]
                page.locator('[data-filter="search"]').fill(search)
                page.wait_for_timeout(250)
                searched = [b for b in variants if search.lower() in " ".join([
                    b["item_code"], b.get("item_name") or "",
                    *[f"{c['item_code']} {c.get('item_name') or ''}" for c in b["components"]],
                ]).lower()]
                model_row().locator('[data-bundle-model]').first.click()
                panel.locator('[data-bundle-state]').select_option("all")
                assert_variants(expected_codes(candidates=searched))
                panel.locator('[data-bundle-back]').click()
                page.locator('[data-filter="search"]').fill("")
                page.wait_for_timeout(250)
                family = selected["item_group"]
                groups = {group["name"]: group for group in snapshot.get("groups") or []}
                family_node = groups.get(family)
                def in_family(bundle):
                    node = groups.get(bundle["item_group"])
                    return (family_node["lft"] <= node["lft"] and node["rgt"] <= family_node["rgt"]
                            if family_node and node else bundle["item_group"] == family)
                page.locator('[data-filter="group"]').select_option(family)
                page.locator('[data-filter="warehouse"]').select_option(warehouse)
                model_row().locator('[data-bundle-model]').first.click()
                assert panel.locator('[data-bundle-detail-warehouse]').input_value() == warehouse
                panel.locator('[data-bundle-state]').select_option("all")
                assert_variants(expected_codes(candidates=[b for b in variants if in_family(b)]))
                page.locator('[data-filter="status"]').select_option("ok")
                ready_in_family = [b for b in variants if in_family(b) and any(
                    entry["warehouse"] == warehouse and entry["status"] == "ok" for entry in b["by_warehouse"])]
                assert_variants(expected_codes(candidates=ready_in_family))
                page.locator('[data-filter="status"]').select_option("")
                panel.locator('[data-bundle-back]').click()
                page.locator('[data-filter="group"]').select_option("")

                # Une composition autonome invalide conserve une capacité inconnue, jamais zéro.
                invalid = next((b for b in bundles if not b.get("variant_of") and not b.get("model") and any(
                    entry["warehouse"] == warehouse and entry["status"] == "a_verifier" and entry["capacity"] is None
                    for entry in b["by_warehouse"])), None)
                if invalid:
                    page.locator('[data-filter="status"]').select_option("a_verifier")
                    page.locator('[data-filter="search"]').fill(invalid["item_code"])
                    page.wait_for_timeout(250)
                    invalid_row = panel.locator(f'tr[data-bundle-model-code={json.dumps(invalid["item_code"])}]')
                    assert invalid_row.locator('[data-bundle]').count() == 1
                    assert invalid_row.locator('td.ps-number strong').all_text_contents() == ["—"]
                    page.locator('[data-filter="search"]').fill("")
                    page.wait_for_timeout(250)
                    page.locator('[data-filter="status"]').select_option("")
                page.locator('[data-filter="warehouse"]').select_option("")
                page.locator('[data-tab="analysis"]').click()
                assert not writes and not errors
                print("OK : modèles puis variantes dans la page, états locaux, entrepôts, impact composant, composition, filtres globaux et mobile.", flush=True)

            def open_filtered_bundle_composition():
                """Une recherche peut mener à un ensemble seul ou à son modèle."""
                panel = page.locator('[data-panel="bundles"]')
                if not panel.locator('[data-bundle]').count():
                    panel.locator('[data-bundle-model]').first.click()
                panel.locator('[data-bundle]').first.click()

            try:
                response = page.goto(url + "/app/pilotage-stock-achats")
                assert response.status == 200
                loaded()
                if os.environ.get("PILOTAGE_FOURNISSEURS_ONLY") == "1":
                    fournisseurs_locaux()
                    page.set_viewport_size({"width": 390, "height": 844})
                    fournisseurs_locaux()
                    assert not writes and not errors
                    print("OK : Hedi, fournisseurs avec et sans achats, recherche par article et factures sources sur ordinateur et mobile.")
                    return
                if os.environ.get("PILOTAGE_BUNDLES_ONLY") == "1":
                    bundle_models()
                    return
                if os.environ.get("PILOTAGE_PHOTO_ONLY") == "1":
                    sample = page.evaluate(f"{PAGE}.data.rows.find(r => r.warehouse.includes('Magasins') && r.image) || {PAGE}.data.rows.find(r=>r.image)")
                    page.locator('[data-filter="warehouse"]').select_option(sample["warehouse"])
                    page.locator('[data-filter="search"]').fill(sample["item_code"])
                    page.wait_for_timeout(250)
                    page.locator('[data-tab="stocks"]').click()
                    page.locator('[data-panel="stocks"] .ps-photo[data-photo]').first.click()
                    settled_photo()
                    page.screenshot(path="/tmp/pilotage-stock-dev-photo.png", full_page=False)
                    assert not writes and not errors
                    print("OK : photo réelle agrandie, animation terminée, opacité1 et modal entièrement dans le viewport.", flush=True)
                    return
                fournisseurs_locaux()
                commitment_popup()
                if os.environ.get("PILOTAGE_COMMITMENTS_ONLY") == "1":
                    return
                bundle_models()
                # Les parents ajoutés au filtre incluent les articles de leurs descendants.
                parent = page.evaluate(f"{PAGE}.data.group_tree.find(g=>g.depth>0 && !{PAGE}.data.groups.includes(g.name) && {PAGE}.data.rows.some(r=>{{const child={PAGE}.groupIndex.get(r.item_group);return child && child.lft>g.lft && child.rgt<g.rgt;}}))")
                assert parent, "Une famille parente est nécessaire à la recette de l'arborescence."
                page.locator('[data-filter="group"]').select_option(parent["name"])
                assert page.evaluate(f"{PAGE}.rows().length>0 && {PAGE}.rows().every(r=>{{const g={PAGE}.groupIndex.get(r.item_group),p={PAGE}.groupIndex.get({PAGE}.filters.group);return g.lft>=p.lft && g.rgt<=p.rgt;}})")
                assert page.evaluate(f"{PAGE}.rows().some(r=>r.item_group!=={PAGE}.filters.group)")
                assert page.evaluate(f"{PAGE}.analysisData().warehouses.reduce((n,w)=>n+w.total,0)==={PAGE}.eligibleRows().length")
                page.locator('[data-filter="group"]').select_option("")

                # L'horizon ajuste le seuil indicatif, pas les quantités physiques/engagées.
                historical = page.evaluate(f"{PAGE}.data.rows.find(r=>r.historical_threshold_qty>0)")
                assert historical
                page.locator('[data-filter="alertDays"]').select_option("7")
                loaded()
                assert page.evaluate(f"{PAGE}.data.meta.alert_days") == 7
                changed = page.evaluate("sample=>frappe.pages['pilotage-stock-achats'].psa.data.rows.find(r=>r.item_code===sample.item_code && r.warehouse===sample.warehouse)", historical)
                assert changed["historical_threshold_qty"] <= historical["historical_threshold_qty"]
                assert changed["qty"] == historical["qty"] and changed["reserved_qty"] == historical["reserved_qty"]
                assert changed["order_by"] is None and changed["lead_time_days"] is None
                page.locator('[data-filter="alertDays"]').select_option("14")
                loaded()

                # Exemple réel demandé : chacun des trois composants du Pack Quick-Fit est absent chez Sadok.
                kit = page.evaluate(f"{PAGE}.data.bundles.find(b=>b.item_code.startsWith('P-QF-10'))")
                warehouse = page.evaluate(f"{PAGE}.data.warehouses.find(w=>w.name.includes('Sadok')).name")
                page.locator('[data-filter="warehouse"]').select_option(warehouse)
                page.locator('[data-filter="search"]').fill(kit["item_code"])
                page.wait_for_timeout(250)
                page.locator('[data-tab="bundles"]').click()
                if not page.locator('[data-panel="bundles"] [data-bundle]').count():
                    page.locator('[data-panel="bundles"] [data-bundle-model]').first.click()
                assert "Stock composant insuffisant" in page.locator('[data-panel="bundles"]').inner_text()
                open_filtered_bundle_composition()
                page.locator('.modal.show .ps-table').wait_for(state="visible")
                assert "Besoin pour 1 ensemble" in page.locator('.modal.show .ps-table').inner_text()
                assert page.locator('.modal.show .ps-table').inner_text().count("Manque 1 Pièce pour 1 ensemble") == 3
                page.wait_for_function("getComputedStyle(document.querySelector('.modal.show')).opacity === '1'")
                page.screenshot(path="/tmp/pilotage-stock-dev-composants.png", full_page=False)
                close_dialog()
                page.locator('[data-filter="warehouse"]').select_option("")
                page.locator('[data-filter="search"]').fill("")
                page.locator('[data-tab="analysis"]').click()
                page.wait_for_timeout(250)
                print("OK : familles parentes et descendants, horizon historique réglable, besoins/manquants détaillés du bundle.", flush=True)
                assert page.evaluate(f"{PAGE}.data.rows.length") > 0
                assert page.evaluate(f"{PAGE}.tab") == "analysis"
                assert page.locator('[data-panel="analysis"] .ps-chart').count() == 3
                assert page.evaluate(f"{PAGE}.analysisData().warehouses.reduce((n,w)=>n+w.total,0) === {PAGE}.eligibleRows().length")
                assert page.evaluate(f"{PAGE}.analysisData().coverage.every(r => r.avg_daily > 0 && r.coverage_days !== null && Number.isFinite(r.coverage_days))")
                assert page.evaluate(f"new Set({PAGE}.analysisData().impact.map(e=>e.row.item_code)).size === {PAGE}.analysisData().impact.length")
                assert page.evaluate(f"{PAGE}.analysisData().impact.every(e => e.count === new Set({PAGE}.data.bundles.filter(b => b.components.some(c=>c.item_code===e.row.item_code && c.required_qty>0)).map(b=>b.item_code)).size)")
                assert page.locator('.ps-methods[open]').count() == 0
                page.screenshot(path="/tmp/pilotage-stock-dev.png", full_page=True)
                page.screenshot(path="/tmp/pilotage-stock-dev-analysis.png", full_page=True)

                # Hall : graphes et listes d'action ne comptent que l'assortiment affecté.
                hall = page.evaluate(f"{PAGE}.data.meta.scope_info.hall_warehouse")
                page.locator('[data-filter="warehouse"]').select_option(hall)
                assert page.locator('[data-ps="scope"]').is_visible()
                assert page.evaluate(f"{PAGE}.analysisData().warehouses.reduce((n,w)=>n+w.total,0) === {PAGE}.data.rows.filter(r=>r.warehouse==={PAGE}.filters.warehouse && r.recommendation_eligible).length")
                segment = page.locator('[data-panel="analysis"] [data-chart-status]').first
                clicked_status = segment.get_attribute("data-chart-status")
                segment.click()
                assert page.evaluate(f"{PAGE}.tab") == "priorities"
                assert page.locator('[data-filter="status"]').input_value() == clicked_status
                assert page.evaluate(f"Array.from(document.querySelectorAll('[data-panel=priorities] [data-row]')).every(el=>{{const r={PAGE}.data.rows[+el.dataset.row];return r.recommendation_eligible && r.warehouse==={PAGE}.filters.warehouse && r.status==={PAGE}.filters.status;}})")
                outside = page.evaluate(f"{PAGE}.data.rows.find(r=>r.warehouse==={PAGE}.filters.warehouse && !r.recommendation_eligible)")
                assert outside, "La recette attend une ligne réelle hors assortiment Hall."
                page.locator('[data-filter="status"]').select_option("")
                page.locator('[data-filter="search"]').fill(outside["item_code"])
                page.wait_for_timeout(250)
                page.locator('[data-tab="stocks"]').click()
                assert "Hors assortiment Hall" in page.locator('[data-panel="stocks"]').inner_text()
                page.screenshot(path="/tmp/pilotage-stock-dev-hall.png", full_page=True)
                page.locator('[data-filter="search"]').fill("")
                page.locator('[data-filter="warehouse"]').select_option("")
                page.wait_for_timeout(250)
                page.locator('[data-tab="analysis"]').click()
                for attribute in ("data-chart-coverage", "data-chart-impact"):
                    mark = page.locator(f'[data-panel="analysis"] [{attribute}]').first
                    if mark.count():
                        mark.click()
                        assert "Stock physique" in page.locator('.modal:visible .ps-dialog').inner_text()
                        close_dialog()

                # Images réelles, agrandissement et dégradation propre si fichier inaccessible.
                sample = page.evaluate(f"{PAGE}.data.rows.find(r => r.warehouse.includes('Magasins') && r.image) || {PAGE}.data.rows.find(r=>r.image)")
                assert sample
                page.locator('[data-filter="warehouse"]').select_option(sample["warehouse"])
                page.locator('[data-filter="search"]').fill(sample["item_code"])
                page.wait_for_timeout(250)
                page.locator('[data-tab="stocks"]').click()
                photo = page.locator('[data-panel="stocks"] .ps-photo[data-photo]').first
                photo.wait_for(state="visible")
                photo.click()
                settled_photo()
                page.screenshot(path="/tmp/pilotage-stock-dev-photo.png", full_page=False)
                close_dialog()
                image = page.locator('[data-panel="stocks"] img[data-photo-image]').first
                image.evaluate("img=>{img.src='/files/__pilotage_missing_image_test__.png'}")
                page.locator('[data-panel="stocks"] .ps-photo:disabled').first.wait_for(state="visible")
                assert "indisponible" in page.locator('[data-panel="stocks"] .ps-photo:disabled').first.inner_text()
                assert page.evaluate(f"!{PAGE}.photo({{item_code:'test',image:'javascript:alert(1)'}}).includes('<img')")
                assert page.evaluate(f"!{PAGE}.photo({{item_code:'test',image:'data:image/svg+xml,<svg/>'}}).includes('<img')")
                assert page.evaluate(f"{PAGE}.photo({{item_code:'test',image:null}}).includes('Photo indisponible')")
                print("OK : trois graphes, clics contextuels, Hall affecté/hors assortiment, photo réelle, zoom et image cassée/protocole interdit.", flush=True)

                page.locator('[data-filter="warehouse"]').select_option(sample["warehouse"])
                page.locator('[data-filter="search"]').fill(sample["item_code"])
                page.wait_for_timeout(250)
                page.locator('[data-tab="stocks"]').click()
                assert page.locator('[data-panel="stocks"] tbody tr').count() >= 1
                assert sample["item_code"] in page.locator('[data-panel="stocks"]').inner_text()
                page.locator('[data-panel="stocks"] [data-row]').first.click()
                assert "Stock physique" in page.locator('.modal:visible .ps-dialog').inner_text()
                page.get_by_role("button", name="Régler la prévention", exact=True).click()
                page.wait_for_function("window.cur_dialog && cur_dialog.fields_dict.item_code")
                assert page.evaluate("cur_dialog.get_value('item_code')") == sample["item_code"]
                assert page.evaluate("cur_dialog.get_value('warehouse')") == sample["warehouse"]
                close_dialog()  # Ne jamais enregistrer une règle dans cette recette.

                page.locator('[data-filter="search"]').fill("")
                page.locator('[data-filter="warehouse"]').select_option("")
                page.wait_for_timeout(250)
                page.locator('[data-tab="bundles"]').click()
                assert page.locator('[data-panel="bundles"] tbody tr').count() > 0
                open_filtered_bundle_composition()
                assert "Composant" in page.locator('.modal:visible .ps-dialog').inner_text()
                assert page.locator('.modal:visible .ps-dialog .ps-photo').count() > 1
                close_dialog()
                page.locator('[data-tab="purchases"]').click()
                assert page.get_by_role("heading", name="Réceptions attendues").is_visible()
                page.locator('[data-tab="settings"]').click()
                assert page.get_by_role("button", name="Ajouter un article à suivre", exact=True).is_visible()
                page.get_by_role("button", name="Ajouter un article à suivre", exact=True).click()
                assert page.locator('.modal:visible [data-fieldname="item_code"] input').input_value() == ""
                close_dialog()

                # Le changement de période déclenche une vraie lecture du serveur.
                page.locator('[data-filter="period"]').select_option("30")
                loaded()
                assert page.evaluate(f"{PAGE}.data.meta.period_days") == 30
                print("OK : chargement Hédi, filtres, six onglets, compositions et dialogues sans sauvegarde.", flush=True)

                # Première ouverture puis retour sur la page Stock déjà chargée.
                for _ in range(2):
                    page.locator('[data-tab="stocks"]').click()
                    page.locator('[data-filter="warehouse"]').select_option(sample["warehouse"])
                    page.locator('[data-filter="search"]').fill(sample["item_code"])
                    page.wait_for_timeout(250)
                    page.locator('[data-panel="stocks"] [data-row]').first.click()
                    page.locator('.modal:visible [data-open-stock]').click()
                    page.wait_for_function("frappe.get_route()[0] === 'stock-entrepots' && frappe.pages['stock-entrepots'] && frappe.pages['stock-entrepots'].se && frappe.pages['stock-entrepots'].se.pret")
                    page.wait_for_function("(s) => frappe.pages['stock-entrepots'].se.entrepot === s.warehouse && document.querySelector('#se-s-recherche').value === s.item_code", arg=sample)
                    assert page.evaluate("frappe.pages['stock-entrepots'].se.onglet") == "solde"
                    page.evaluate("frappe.set_route('pilotage-stock-achats')")
                    loaded()

                # Mobile : seul le tableau peut défiler horizontalement.
                page.locator('[data-filter="search"]').fill("")
                page.locator('[data-filter="warehouse"]').select_option("")
                page.locator('[data-tab="analysis"]').click()
                page.wait_for_timeout(250)
                page.set_viewport_size({"width": 390, "height": 844})
                assert page.evaluate("(() => { const e=document.querySelector('.ps-page'); return e.scrollWidth <= e.clientWidth + 1; })()")
                page.screenshot(path="/tmp/pilotage-stock-dev-mobile.png", full_page=True)
                page.evaluate("document.documentElement.setAttribute('data-theme','dark')")
                page.screenshot(path="/tmp/pilotage-stock-dev-dark.png", full_page=True)
                assert not writes, "Un enregistrement de règle a été appelé."
                assert not errors, "Erreur JavaScript pendant la recette : " + "; ".join(errors)
                print("OK : Hédi, données DEV, filtres, onglets, composants, réglages sans sauvegarde, période30, navigation Stock aller-retour, mobile et thème sombre.")
            except Exception:
                page.screenshot(path="/tmp/pilotage-stock-dev-failure.png", full_page=True)
                raise
            finally:
                browser.close()
    finally:
        if server:
            if started:
                server.shutdown()
            server.server_close()
        frappe.init(site=SITE, sites_path=SITES)
        frappe.connect()
        try:
            after = business_snapshot()
            delete_session(sid=sid, reason="Fin de recette navigateur pilotage stock DEV")
            frappe.db.commit()
            assert before == after, "L’empreinte métier a changé pendant la recette."
            print("OK : session temporaire supprimée ; stocks, BL, achats et réglages inchangés.")
        finally:
            frappe.destroy()


if __name__ == "__main__":
    main()
