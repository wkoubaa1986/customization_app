"""Recette UI DEV des imports : lectures réelles, scénarios interceptés, aucun save.

Les scénarios de graphique sont explicitement fictifs et calculés par le vrai
moteur pur. Ils n'existent que dans les réponses navigateur interceptées.
Sessions Hédi/Wassim temporaires en mémoire, supprimées dans finally.
Depuis frappe-bench : env/bin/python apps/customization_app/customization_app/tests/check_pilotage_import_ui_dev.py
Résumé seul : préfixer la commande par PILOTAGE_IMPORT_SUMMARY_ONLY=1.
Stock global seul (compte technique) : PILOTAGE_IMPORT_GLOBAL_STOCK_ONLY=1.
Confirmation de conteneur (sauvegarde interceptée) : PILOTAGE_IMPORT_CONTAINER_ONLY=1.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, timedelta
import json
import os
import re
import threading
from urllib.parse import parse_qs

import frappe
import frappe.app
from frappe.sessions import Session, delete_session
from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from customization_app.pilotage_import_calcul import bridge_plan

SITE = "mysite.localhost"
SITES = "/workspace/development/frappe-bench/sites"
GLOBAL_STOCK_ONLY = os.environ.get("PILOTAGE_IMPORT_GLOBAL_STOCK_ONLY") == "1"
USERS = ("Administrator",) if GLOBAL_STOCK_ONLY else ("hedi.ibidhi@gmail.com", "koubaawassim@gmail.com")
API = "**/api/method/customization_app.pilotage_import."
CONTAINER_API = "**/api/method/customization_app.pilotage_import_containers."


def snapshot():
    doctypes = ["Stock Entry", "Stock Ledger Entry", "Purchase Order", "Purchase Order Item",
                "Sales Order", "Delivery Note", "Regle Pilotage Stock",
                "Arrivage Import Pilotage", "Liste Commande Import", "Liste Commande Import Article"]
    if frappe.db.table_exists("Conteneur Import Pilotage"):
        doctypes.append("Conteneur Import Pilotage")
    return {doctype: frappe.db.sql(f"select count(*),max(modified) from `tab{doctype}`")[0]
            for doctype in doctypes}


def main():
    from playwright.sync_api import sync_playwright

    os.chdir(SITES)
    sessions, server, before = {}, None, None
    try:
        frappe.init(site=SITE, sites_path=SITES)
        frappe.connect()
        assert frappe.conf.developer_mode, "Recette réservée à DEV."
        before = snapshot()
        expected_stock = {}
        if GLOBAL_STOCK_ONLY:
            from customization_app.stock_entrepots import entrepots, categorie
            allowed = [w["name"] for w in entrepots() if categorie(w["name"]) != "Articles défectueux"]
            expected_stock = dict(frappe.db.sql("""select item_code,sum(actual_qty) from tabBin
                where warehouse in %(warehouses)s group by item_code""", {"warehouses": allowed}))
        for user in USERS:
            assert frappe.db.get_value("User", user, "enabled")
            assert user == "Administrator" or "Pilotage stock achats" in frappe.get_roles(user)
            frappe.local.request = Request(EnvironBuilder(path="/", base_url="http://127.0.0.1").get_environ())
            frappe.local.request_ip = "127.0.0.1"
            sessions[user] = Session(user=user, user_type="System User", full_name="Recette imports DEV").sid
        frappe.db.commit()
        frappe.destroy()
        frappe.app._sites_path, frappe.app._site = SITES, SITE
        app = frappe.app.application_with_statics()
        app.debug, app.config = False, {"SERVER_NAME": None}

        class Quiet(WSGIRequestHandler):
            def log(self, *args, **kwargs):
                pass

        server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=Quiet)
        url = "http://127.0.0.1:" + str(server.server_port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        errors, writes, requests = [], [], []
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=os.environ.get("CHROMIUM_EXECUTABLE"), args=["--no-sandbox", "--disable-dev-shm-usage"])
            page = None
            try:
                def open_page(user):
                    context = browser.new_context(viewport={"width": 1440, "height": 1050}, extra_http_headers={"X-Frappe-Site-Name": SITE})
                    context.add_cookies([{"name": "sid", "value": sessions[user], "url": url, "httpOnly": True}])
                    current = context.new_page()
                    current.set_default_timeout(60000)
                    current.on("pageerror", lambda error: errors.append(str(error)))

                    def guard(route):
                        name = route.request.url.split("/api/method/")[-1].split("?")[0]
                        if any(part in name for part in ("save_import_tracking", "save_import_container", "pilotage_stock.save_rule", "frappe.client.save", "frappe.client.insert", "frappe.desk.form.save")):
                            writes.append(name)
                            route.abort()
                        else:
                            route.continue_()

                    context.route("**/api/method/**", guard)
                    current.on("request", lambda request: requests.append(request.url) if "pilotage_import.get_dashboard" in request.url else None)
                    current.goto(url + "/app/pilotage-stock-achats", wait_until="domcontentloaded")
                    current.locator('.ps-page [data-ps="content"]').wait_for(state="visible")
                    return context, current

                def close_dialog():
                    page.wait_for_function("window.cur_dialog && cur_dialog.display")
                    page.evaluate("cur_dialog.hide()")
                    page.locator(".modal:visible").wait_for(state="hidden")
                    page.locator(".modal-backdrop").wait_for(state="detached")

                def settled():
                    page.wait_for_function("""() => {
                        const modal=document.querySelector('.modal.show');
                        const dialog=modal && modal.querySelector('.modal-dialog');
                        return window.cur_dialog && cur_dialog.display && modal && dialog
                            && getComputedStyle(modal).opacity==='1'
                            && getComputedStyle(dialog).transform==='none';
                    }""")

                def ready():
                    page.locator('[data-panel="imports"] [data-import-state="ready"]').wait_for(state="visible")

                def check_summary(data, manager=False, captures=False):
                    """Comparer le résumé visible à ses sources, sans ouvrir de fiche commerciale."""
                    assert bool(data["can_manage"]) == manager
                    page.locator('[data-import-sources]').click()
                    dialog = page.locator('.modal.show [data-import-sources-state="ready"]')
                    dialog.wait_for(state="visible")
                    cards = dialog.locator('.ps-import-list-card[data-import-list]')
                    assert cards.count() == len(data["lists"])
                    for entry in data["lists"]:
                        name = entry.get("source_list") or entry["name"]
                        # Utiliser l'identité DOM plutôt que la recherche textuelle pour les LCI proches.
                        card = dialog.locator(f'.ps-import-list-card[data-import-list="{name}"]')
                        assert card.count() == 1
                        summary = card.locator('[data-import-list-summary]')
                        source_link = summary.locator('a[href*="liste-commande-import"]')
                        assert source_link.count() == int(bool(entry.get("can_open_source")))
                        if entry.get("can_open_source"):
                            assert source_link.inner_text() == name
                            assert source_link.get_attribute("href") == page.evaluate(
                                'name => frappe.utils.get_form_link("Liste Commande Import", name)', name)
                        text = re.sub(r"\s+", " ", summary.inner_text())
                        card_text = re.sub(r"\s+", " ", card.inner_text())
                        supplier = re.sub(r"\s+", " ", entry.get("supplier_name") or entry.get("supplier") or "Fournisseur non renseigné")
                        assert supplier in card_text, f"Fournisseur absent du résumé {name}."
                        allocations = [source for source in data["sources"] if source["source_list"] == name]
                        line_count = len({source["source_line"] for source in allocations})
                        item_count = len({source["item_code"] for source in allocations if source.get("item_code")})
                        assert entry["source_line_count"] == line_count
                        assert entry["item_count"] == item_count
                        assert entry["allocation_count"] == len(allocations)
                        if entry.get("container_count") is None:
                            assert re.search(r"vérifier|inconnu|illisible", card_text, re.I), card_text
                        else:
                            assert re.search(rf"\b{entry['container_count']}\s+conteneur", card_text, re.I), card_text
                        assert re.search(rf"\b{item_count}\s+article", text, re.I), text
                        assert re.search(rf"\b{line_count}\s+ligne", text, re.I), text
                        assert re.search(rf"\b{len(allocations)}\s+(lot|répartition)", text, re.I), text
                        if entry.get("status"):
                            assert entry["status"] in card_text
                        if entry.get("date"):
                            assert page.evaluate("value=>frappe.datetime.str_to_user(value)", str(entry["date"])[:10]) in text
                        assert re.search(rf"Suivi renseigné\s*:\s*{entry['tracked_count']}\s*/\s*{len(allocations)}\s+lots", text), text
                        groups = card.locator('details.ps-import-source-group[data-import-container]')
                        actual_order = [int(value) for value in groups.evaluate_all("els=>els.map(el=>el.dataset.importContainer)")]
                        positive = {int(container["no"]) for container in entry.get("containers", [])}
                        positive.update(int(source["container_no"]) for source in allocations if source.get("container_no"))
                        expected_order = sorted(positive) + ([0] if any(not source.get("container_no") for source in allocations) else [])
                        assert actual_order == expected_order, (name, actual_order, expected_order)
                        for number in expected_order:
                            group = card.locator(f'details.ps-import-source-group[data-import-container="{number}"]')
                            group_text = re.sub(r"\s+", " ", group.locator('summary').first.inner_text())
                            own = [source for source in allocations if int(source.get("container_no") or 0) == number]
                            lot_count = len(own)
                            if number:
                                assert re.search(rf"Conteneur\s*{number}\b", group_text, re.I), group_text
                            else:
                                assert "Non réparti" in group_text and not re.search(r"Conteneur\s*0\b", group_text, re.I)
                            assert re.search(rf"\b{lot_count}\s+(lot|ligne)", group_text, re.I), group_text
                            tracked = sum(bool(source.get("tracking_name") or source.get("container_tracking_name")) for source in own)
                            assert re.search(rf"Suivi renseigné\s*:\s*{tracked}\s*/\s*{lot_count}\s+lots", group_text), group_text
                            planned = next((container for container in entry.get("containers", []) if int(container["no"]) == number), {})
                            departures = [planned["departure_date"]] if planned.get("departure_date") else [source.get("departure_date") for source in own]
                            active = [source for source in own if source.get("status") != "Annulé"]
                            availability = [source.get("available_date") for source in active]
                            for dates in (departures, availability):
                                known = sorted({str(value)[:10] for value in dates if value})
                                if known:
                                    for value in (known[0], known[-1]):
                                        assert page.evaluate("value=>frappe.datetime.str_to_user(value)", value) in group_text
                            assert all(label in group_text for label in ("Départ prévu", "Disponibilité magasin", "Destination"))
                            for warehouse in {source.get("warehouse") for source in active if source.get("warehouse")}:
                                assert re.sub(r" - [^-]+$", "", warehouse) in group_text
                            if active and any(not source.get("warehouse") for source in active):
                                assert "confirmer" in group_text.lower()
                    if manager:
                        assert dialog.locator('[data-import-config]').count() > 0
                    else:
                        assert not dialog.locator('[data-import-config]').count()
                        assert not dialog.locator('a[href*="liste-commande-import"]').count()
                    settled()
                    if captures:
                        page.screenshot(path="/tmp/pilotage-import-dev-summary.png", full_page=False)
                    page.set_viewport_size({"width": 320, "height": 780})
                    assert dialog.evaluate("el=>el.scrollWidth<=el.clientWidth+1"), "Le résumé déborde sur mobile."
                    if captures:
                        page.screenshot(path="/tmp/pilotage-import-dev-summary-mobile.png", full_page=False)
                    close_dialog()
                    page.set_viewport_size({"width": 1440, "height": 1050})

                def summary_fixture(data):
                    """Deux articles/lignes, trois lots, plage de dates, conteneur vide et fournisseur absent."""
                    code = "LCI-RECETTE-RESUME-FICTIF"
                    first = deepcopy(data["sources"][0])
                    first.update(source_key="resume-fictif-conteneur", source_list=code, source_line="ligne-fictive-unique",
                                 container_no=1, item_code="RECETTE-FICTIVE", item_name="RECETTE résumé fictif", planned_qty=1,
                                 warehouse=data["warehouses"][0]["name"], tracking_name="AIP-RECETTE-FICTIF-1", container_tracking_name=None, confirmed_qty=1, received_qty=0, remaining_qty=1,
                                 available_date=(date.today() + timedelta(days=5)).isoformat(), status="Confirmé", purchase_order=None, purchase_order_item=None)
                    second = {**first, "source_key": "resume-fictif-autre-ligne", "source_line": "seconde-ligne-fictive", "item_code": "RECETTE-FICTIVE-2",
                              "tracking_name": "AIP-RECETTE-FICTIF-2", "available_date": (date.today() + timedelta(days=7)).isoformat()}
                    third = {**first, "source_key": "resume-fictif-non-reparti", "container_no": 0, "departure_date": None,
                             "warehouse": None, "tracking_name": None, "confirmed_qty": 0, "remaining_qty": 0, "available_date": None, "status": "À confirmer"}
                    return {**data, "rows": [], "sources": [first, second, third], "lists": [{
                        "name": code, "source_list": code, "supplier": None, "supplier_name": None,
                        "container_count": 2, "containers": [{"no": 1, "departure_date": first.get("departure_date")}, {"no": 3, "departure_date": None}],
                        "source_line_count": 2, "item_count": 2, "allocation_count": 3, "line_count": 3,
                        "unallocated_line_count": 1, "tracked_count": 2, "status_counts": {"À confirmer": 1, "Confirmé": 2},
                        "status": "Brouillon", "date": None}], "warnings": ["Résumé fictif de recette, aucune donnée enregistrée."]}

                def check_container_controls(readonly):
                    """Une action logistique par conteneur ; aucune sauvegarde n'atteint le serveur."""
                    nonlocal context, page
                    assert not readonly["can_manage"]
                    page.locator('[data-import-sources]').click()
                    sources_dialog = page.locator('.modal.show [data-import-sources-state="ready"]')
                    sources_dialog.wait_for(state="visible")
                    assert not sources_dialog.locator('[data-import-container-config]').count()
                    close_dialog()
                    context.close()

                    context, page = open_page(USERS[1])
                    with page.expect_response(lambda response: "pilotage_import.get_dashboard" in response.url) as response_info:
                        page.locator('[data-tab="imports"]').click()
                    managed = response_info.value.json()["message"]
                    ready()
                    assert managed["can_manage"]
                    planned = {(entry.get("source_list") or entry["name"], int(container["no"]))
                               for entry in managed["lists"] for container in entry.get("containers", [])
                               if int(container.get("no") or 0) > 0}
                    assert planned
                    own_sources = {key: [source for source in managed["sources"]
                                         if source["source_list"] == key[0] and int(source.get("container_no") or 0) == key[1]]
                                   for key in planned}
                    selected = max(planned, key=lambda key: len(own_sources[key]))
                    source_list, number = selected
                    selector = f'[data-import-container-config][data-source-list="{source_list}"][data-container-no="{number}"]'

                    def open_container():
                        page.locator('[data-import-sources]').click()
                        dialog = page.locator('.modal.show [data-import-sources-state="ready"]')
                        dialog.wait_for(state="visible")
                        buttons = dialog.locator('[data-import-container-config]')
                        keys = {(button.get_attribute("data-source-list"), int(button.get_attribute("data-container-no")))
                                for button in buttons.all()}
                        assert keys == planned and buttons.count() == len(planned)
                        assert not dialog.locator('[data-import-container-config][data-container-no="0"]').count()
                        button = dialog.locator(selector)
                        if not button.is_visible():
                            group = button.locator('xpath=ancestor::details')
                            assert group.count() == 1
                            group.locator('summary').first.click()
                        assert button.is_visible()
                        with page.expect_response(lambda response: "pilotage_import_containers.get_import_container" in response.url) as response_info:
                            button.click()
                        data = response_info.value.json()["message"]
                        popup = page.locator('.modal.show [data-import-container-dialog]')
                        popup.wait_for(state="visible")
                        settled()
                        return data, popup

                    data, popup = open_container()
                    assert data["source_list"] == source_list and int(data["container_no"]) == number
                    assert data["counts"]["total"] == len(own_sources[selected])
                    assert str(data["counts"]["total"]) in page.locator('.modal.show').inner_text()
                    assert source_list in page.locator('.modal.show').inner_text()
                    assert "conteneur" in page.locator('.modal.show .modal-title').inner_text().lower()
                    assert not page.locator('.modal.show [data-fieldname="confirmed_qty"] input').count()
                    assert not page.locator('.modal.show [data-fieldname="received_qty"] input').count()

                    departure = date.fromisoformat(str(data.get("departure_date") or date.today().isoformat())[:10])
                    arrival = max(date.today() + timedelta(days=20), departure + timedelta(days=1))
                    available = arrival + timedelta(days=5)
                    warehouse = next((entry["name"] for entry in managed["warehouses"] if entry.get("category") == "Magasin"), managed["warehouses"][0]["name"])
                    common = {"warehouse": warehouse, "status": "Confirmé", "arrival_date": arrival.isoformat(),
                              "available_date": available.isoformat(), "included_in_analysis": 1}
                    page.evaluate("async values=>{for (const [key,value] of Object.entries(values)) await cur_dialog.set_value(key,value);}", common)
                    settled()
                    page.screenshot(path="/tmp/pilotage-import-container-config.png", full_page=False)
                    page.set_viewport_size({"width": 320, "height": 780})
                    assert page.locator('.modal.show .modal-body').evaluate("el=>el.scrollWidth<=el.clientWidth+1"), "Le formulaire conteneur déborde sur mobile."
                    page.screenshot(path="/tmp/pilotage-import-container-config-mobile.png", full_page=False)
                    page.set_viewport_size({"width": 1440, "height": 1050})

                    intercepted = []
                    saved = deepcopy(data)

                    def fake_save(route):
                        params = parse_qs(route.request.post_data or "", keep_blank_values=True)
                        payload = json.loads(params["values"][0])
                        assert isinstance(payload, dict), "La confirmation doit transmettre un réglage commun, pas une liste d'articles."
                        assert payload["source_list"] == source_list and int(payload["container_no"]) == number
                        assert not {"confirmed_qty", "received_qty", "purchase_order", "purchase_order_item", "lines", "sources"}.intersection(payload)
                        assert payload["source_version"]
                        intercepted.append(payload)
                        saved.update(payload)
                        saved.update(name="CIP-RECETTE-FICTIVE", tracking_name="CIP-RECETTE-FICTIVE", modified="2026-11-27 12:00:00.000001")
                        route.fulfill(status=200, content_type="application/json", body=json.dumps({"message": saved}))

                    page.route(CONTAINER_API + "save_import_container", fake_save)
                    with page.expect_response(lambda response: "pilotage_import.get_dashboard" in response.url):
                        page.locator('.modal.show .modal-footer .btn-primary').click()
                    page.locator('.modal:visible').wait_for(state="hidden")
                    ready()
                    assert len(intercepted) == 1
                    for key, value in common.items():
                        assert (bool(intercepted[0][key]) == bool(value) if key == "included_in_analysis"
                                else intercepted[0][key] == value), (key, intercepted[0])

                    # Réouvrir un suivi déjà configuré prouve que la replanification reste
                    # au niveau conteneur ; les données fictives n'existent que dans l'UI.
                    page.route(CONTAINER_API + "get_import_container", lambda route: route.fulfill(
                        status=200, content_type="application/json", body=json.dumps({"message": saved})), times=1)
                    again, popup = open_container()
                    assert again["modified"] == saved["modified"]
                    values = page.evaluate("cur_dialog.get_values()")
                    assert values["available_date"] == available.isoformat()
                    assert values["warehouse"] == warehouse
                    revised = (available + timedelta(days=7)).isoformat()
                    page.evaluate("async value=>{await cur_dialog.set_value('available_date',value);await cur_dialog.set_value('included_in_analysis',0);}", revised)
                    with page.expect_response(lambda response: "pilotage_import.get_dashboard" in response.url):
                        page.locator('.modal.show .modal-footer .btn-primary').click()
                    page.locator('.modal:visible').wait_for(state="hidden")
                    ready()
                    assert len(intercepted) == 2
                    assert intercepted[1]["modified"] == "2026-11-27 12:00:00.000001"
                    assert intercepted[1]["available_date"] == revised
                    assert not int(intercepted[1]["included_in_analysis"])
                    assert intercepted[1]["status"] == "Confirmé", "Exclure de l'analyse ne doit pas annuler le conteneur."
                    assert not writes and not errors, (writes, errors)
                    context.close()
                    print("OK : Hédi lecture, Wassim confirmation directe de tout le conteneur, données communes uniques, replanification/exclusion sans annulation, mobile320 ; deux saves fictifs interceptés, aucun save réel.", flush=True)

                context, page = open_page(USERS[0])
                assert not requests, "Les imports doivent être chargés au clic seulement."
                with page.expect_response(lambda response: "pilotage_import.get_dashboard" in response.url) as response_info:
                    page.locator('[data-tab="imports"]').click()
                actual = response_info.value.json()["message"]
                ready()
                if os.environ.get("PILOTAGE_IMPORT_CONTAINER_ONLY") == "1":
                    check_container_controls(actual)
                    return
                if GLOBAL_STOCK_ONLY:
                    assert actual["rows"] and len(actual["rows"]) == len({row["item_code"] for row in actual["rows"]})
                    for row in actual["rows"]:
                        assert row["stock_scope"] == "all_non_defective"
                        assert abs(row["qty"] - expected_stock.get(row["item_code"], 0)) < 1e-6
                        assert abs(row["available_qty"] - (row["qty"] - row["reserved_qty"])) < 1e-6
                        assert abs(sum(position["qty"] for position in row["stock_by_warehouse"]) - row["qty"]) < 1e-6
                    assert "Tous entrepôts · hors défectueux" in page.locator('[data-import-stock-total]').first.inner_text()
                    assert "Stock affiché :" not in page.locator('[data-panel="imports"]').inner_text()
                    sample = next(row for row in actual["rows"] if row["item_code"] == "Ad-MB-15L")
                    page.locator('[data-filter="search"]').fill(sample["item_code"])
                    page.wait_for_timeout(250)
                    assert page.locator('[data-import-row]').count() == 1
                    page.screenshot(path="/tmp/pilotage-import-global-stock.png", full_page=True)
                    with page.expect_response(lambda response: "pilotage_import.get_detail" in response.url) as response_info:
                        page.locator('[data-import-detail]').click()
                    detail = response_info.value.json()["message"]
                    popup = page.locator('.modal.show [data-import-detail-state="ready"]')
                    popup.wait_for(state="visible")
                    assert detail["row"]["qty"] == sample["qty"]
                    assert detail["row"]["available_qty"] == sample["available_qty"]
                    breakdown = popup.locator('[data-import-stock-breakdown]')
                    breakdown.locator('summary').click()
                    assert breakdown.locator('tbody tr').count() == len(sample["stock_by_warehouse"]) + 1
                    negative_count = sum(value < 0 for position in sample["stock_by_warehouse"] for value in (position["qty"], position["available_qty"]))
                    assert breakdown.locator('.ps-negative-stock').count() >= negative_count
                    settled()
                    page.screenshot(path="/tmp/pilotage-import-global-stock-detail.png", full_page=False)
                    page.set_viewport_size({"width": 320, "height": 780})
                    assert popup.evaluate("el=>el.scrollWidth<=el.clientWidth+1")
                    close_dialog()
                    assert not writes and not errors, (writes, errors)
                    context.close()
                    print("OK : stock physique natif hors défectueux, engagé/disponible global, article unique, détail par entrepôt, négatifs rouges, mobile320 ; aucun save.", flush=True)
                    return
                if os.environ.get("PILOTAGE_IMPORT_SUMMARY_ONLY") == "1":
                    check_summary(actual, captures=True)
                    fictive = summary_fixture(actual)
                    page.route(API + "get_dashboard", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps({"message": fictive})), times=1)
                    page.locator('[data-import-delay]').select_option("7")
                    ready()
                    check_summary(fictive)
                    context.close()
                    context, page = open_page(USERS[1])
                    with page.expect_response(lambda response: "pilotage_import.get_dashboard" in response.url) as response_info:
                        page.locator('[data-tab="imports"]').click()
                    managed = response_info.value.json()["message"]
                    ready()
                    check_summary(managed, manager=True)
                    source = next(entry for entry in managed["lists"] if entry.get("can_open_source"))
                    source_name = source["source_list"]
                    page.locator('[data-import-sources]').click()
                    source_link = page.locator(
                        f'.modal.show [data-import-list="{source_name}"] [data-import-list-summary] a')
                    source_link.click()
                    page.wait_for_function(
                        'name => window.cur_frm && cur_frm.doctype === "Liste Commande Import" && cur_frm.doc.name === name',
                        arg=source_name)
                    page.locator('.modal:visible').wait_for(state="hidden")
                    assert not writes and not errors, (writes, errors)
                    context.close()
                    print("OK : résumé Hédi/Wassim, fournisseur, conteneurs ordonnés et vides, non réparti dernier, articles/lignes/lots distincts, mobile320 ; aucun save.", flush=True)
                    return
                assert actual["rows"] and actual["sources"] and not actual["can_manage"]
                assert all(row["plan"]["local_qty"] is None for row in actual["rows"]), "La recette attend les sources DEV encore non confirmées."
                assert "Besoin indéterminé" in page.locator('[data-panel="imports"]').inner_text()
                assert "Tous entrepôts · hors défectueux" in page.locator('[data-panel="imports"]').inner_text()
                page.screenshot(path="/tmp/pilotage-import-dev-pending.png", full_page=True)
                sample = actual["rows"][0]
                page.locator('[data-filter="warehouse"]').select_option(sample["destinations"][0]["name"] if sample["destinations"] else "")
                page.locator('[data-filter="group"]').select_option(sample["item_group"])
                page.locator('[data-filter="status"]').select_option(sample["status"])
                page.locator('[data-filter="search"]').fill(sample["item_code"])
                page.wait_for_timeout(250)
                assert page.locator('[data-import-row]').count() >= 1
                page.locator('[data-import-detail]').first.click()
                popup = page.locator('.modal.show [data-import-detail-state="ready"]')
                popup.wait_for(state="visible")
                assert popup.locator('[data-import-curve="indeterminate"]').is_visible()
                assert not popup.locator('[data-import-config]').count()
                assert not popup.locator('a[href*="liste-commande-import"]').count()
                close_dialog()
                page.locator('[data-import-sources]').click()
                sources_dialog = page.locator('.modal.show [data-import-sources-state="ready"]')
                sources_dialog.wait_for(state="visible")
                assert not sources_dialog.locator('[data-import-config]').count()
                assert not sources_dialog.locator('a[href*="liste-commande-import"]').count()
                close_dialog()
                print("OK : Hédi, lecture réelle, import lazy, filtres conservés, besoins indéterminés et suivi sans données commerciales.", flush=True)

                # Échec puis reprise réelle, sans conserver des chiffres d'un ancien scénario.
                page.route(API + "get_dashboard", lambda route: route.fulfill(status=503, content_type="application/json", body='{"message":"Erreur fictive de recette"}'), times=1)
                page.locator('[data-import-delay]').select_option("7")
                page.locator('[data-import-state="error"]').wait_for(state="visible")
                page.locator('[data-import-retry]').click()
                ready()
                for key in ("warehouse", "group", "status"):
                    page.locator(f'[data-filter="{key}"]').select_option("")
                page.locator('[data-filter="search"]').fill("")
                page.wait_for_timeout(250)

                # Scénarios FICTIFS : calcul réel du moteur pur, réponses interceptées uniquement.
                today = date.today()
                base_row = deepcopy(sample)
                base_row.update(item_code="RECETTE-IMPORT-FICTIF", item_name="RECETTE UI · données fictives", image=None,
                                image_source=None, image_source_item=None, qty=0, reserved_qty=0, available_qty=0,
                                planned_import_qty=100, confirmed_import_qty=100, dated_import_qty=100,
                                destination_pending=False, internal_action=None)
                held, fixture_calls = [], []
                hold = {"enabled": False}

                def fixture(request):
                    params = parse_qs(request.post_data or "", keep_blank_values=True)
                    delay = int(params.get("delay_days", [0])[0])
                    lead = params.get("local_lead_days", [""])[0]
                    lead = None if lead in ("", "null", "None") else int(lead)
                    fixture_calls.append((delay, lead, int(params.get("period_days", [90])[0])))
                    receipt = {"kind": "import", "qty": 100, "date": (today + timedelta(days=20)).isoformat(),
                               "item_code": base_row["item_code"], "warehouse": base_row["warehouse"], "source_list": "LCI-RECETTE-FICTIVE", "container_no": 1, "name": None}
                    plan = bridge_plan(qty=0, avg_daily=2, commitments=[], receipts=[receipt], today=today, safety=5, delay_days=delay, local_lead_days=lead)
                    row = {**base_row, "plan": plan, "next_import_date": plan["first_import_date"], "decision": "late" if plan["uncovered_days"] else "urgent"}
                    detail = {"row": row, "sources": [], "receipts": [receipt], "plan": plan,
                              "variant_effects": [{"item_code": "VARIANTE-FICTIVE", "item_name": "Variante fictive", "variant_of": "MODELE-FICTIF", "before_capacity": 3, "after_capacity": 5}],
                              "warnings": ["Scénario de recette fictif, aucune donnée enregistrée."]}
                    dashboard = {"as_of": today.isoformat() + " 12:00:00", "can_manage": False, "warehouses": actual["warehouses"], "lists": [], "sources": [], "rows": [row], "warnings": detail["warnings"]}
                    return detail if request.url.endswith("get_detail") else dashboard

                def fulfill(route):
                    payload = fixture(route.request)
                    if hold["enabled"] and fixture_calls[-1][0] == 14 and route.request.url.endswith("get_dashboard"):
                        held.append((route, payload))
                        return
                    route.fulfill(status=200, content_type="application/json", body=json.dumps({"message": payload}))

                page.route(API + "get_dashboard", fulfill)
                page.route(API + "get_detail", fulfill)
                page.locator('[data-import-delay]').select_option("0")
                ready()
                assert "45" in page.locator('[data-import-row]').inner_text()
                page.locator('[data-import-detail]').click()
                popup.wait_for(state="visible")
                assert popup.locator('[data-import-curve="calculated"]').is_visible()
                assert "disponibilité immédiate supposée" in popup.inner_text()
                assert "dates d’achat et d’arrivée à renseigner" in popup.inner_text()
                assert "non additionnables" in popup.inner_text()
                settled()
                page.screenshot(path="/tmp/pilotage-import-dev-curve-fictif.png", full_page=False)
                close_dialog()
                page.locator('[data-import-delay]').select_option("7")
                ready()
                assert "59" in page.locator('[data-import-row]').inner_text()
                page.locator('[data-import-lead]').fill("3")
                page.locator('[data-import-lead]').press("Tab")
                ready()
                assert "Période non couverte" in page.locator('[data-import-row]').inner_text()
                page.locator('[data-import-detail]').click()
                popup.wait_for(state="visible")
                assert "2 jour(s)" in popup.inner_text()
                popup.locator('.ps-import-curve-values summary').click()
                assert "-54" in popup.locator('.ps-import-curve-values').inner_text()
                page.set_viewport_size({"width": 320, "height": 780})
                assert popup.evaluate("el=>el.scrollWidth<=el.clientWidth+1"), "La fenêtre déborde sur mobile."
                settled()
                page.screenshot(path="/tmp/pilotage-import-dev-mobile-fictif.png", full_page=False)
                close_dialog()
                assert page.locator('.ps-page').evaluate("el=>el.scrollWidth<=el.clientWidth+1")
                page.evaluate("document.documentElement.setAttribute('data-theme','dark')")
                page.screenshot(path="/tmp/pilotage-import-dev-dark-fictif.png", full_page=True)
                page.set_viewport_size({"width": 1440, "height": 1050})

                # Une ancienne réponse +14 ne doit pas écraser le scénario +0 plus récent.
                hold["enabled"] = True
                page.locator('[data-import-delay]').select_option("14")
                page.wait_for_timeout(150)
                assert held
                page.locator('[data-import-delay]').select_option("0")
                ready()
                held[0][0].fulfill(status=200, content_type="application/json", body=json.dumps({"message": held[0][1]}))
                page.wait_for_timeout(200)
                assert "45" in page.locator('[data-import-row]').inner_text() and "73" not in page.locator('[data-import-row]').inner_text()
                old_calls = len(fixture_calls)
                page.locator('[data-filter="period"]').select_option("30")
                ready()
                assert len(fixture_calls) > old_calls and fixture_calls[-1][2] == 30
                context.close()
                print("OK : erreur/reprise, scénarios fictifs moteur45/59, creux avant réception, délai trop long, mobile/sombre et réponse obsolète ignorée.", flush=True)

                context, page = open_page(USERS[1])
                with page.expect_response(lambda response: "pilotage_import.get_dashboard" in response.url) as response_info:
                    page.locator('[data-tab="imports"]').click()
                managed = response_info.value.json()["message"]
                ready()
                assert managed["can_manage"]
                source = next(s for s in managed["sources"] if s["plannable"] and s["container_no"] and not s.get("tracking_name"))
                page.locator('[data-import-sources]').click()
                button = page.locator(f'.modal.show [data-import-config="{source["source_key"]}"]')
                group = button.locator('xpath=ancestor::details')
                if group.get_attribute("open") is None:
                    group.locator('summary').click()
                button.click()
                config = page.locator('.modal.show [data-import-config-dialog]')
                config.wait_for(state="visible")
                assert "réception" in page.locator('.modal.show').inner_text().lower()
                batch = page.locator('.modal.show input[data-fieldname="apply_container"]')
                if batch.is_visible():
                    batch.check()
                    assert not page.locator('.modal.show .frappe-control[data-fieldname="purchase_order"]').is_visible()
                    batch.uncheck()
                assert page.locator('.modal.show .frappe-control[data-fieldname="purchase_order"]').is_visible()
                settled()
                page.screenshot(path="/tmp/pilotage-import-dev-config.png", full_page=False)
                close_dialog()
                assert not writes, "Tentative d’écriture détectée et bloquée : " + ", ".join(writes)
                assert not errors, "Erreur JavaScript : " + "; ".join(errors)
                context.close()
                print("OK : Wassim, suivi et configuration individuelle/conteneur visibles, aucun enregistrement appelé.", flush=True)
            except Exception:
                if page and not page.is_closed():
                    page.screenshot(path="/tmp/pilotage-import-dev-failure.png", full_page=True)
                raise
            finally:
                browser.close()
    finally:
        if server:
            server.shutdown()
            server.server_close()
        frappe.init(site=SITE, sites_path=SITES)
        frappe.connect()
        try:
            after = snapshot() if before is not None else None
            for sid in sessions.values():
                delete_session(sid=sid, reason="Fin de recette imports DEV")
            frappe.db.commit()
            if before is not None:
                assert before == after, "L’empreinte métier a changé pendant la recette."
            print("OK : sessions temporaires supprimées, stocks/achats/suivis/LCI inchangés.", flush=True)
        finally:
            frappe.destroy()


if __name__ == "__main__":
    main()
