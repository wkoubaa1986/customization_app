"""Recette du chatbot flottant DEV ; réponses IA et écritures interceptées.

Aucun appel OpenAI ni enregistrement métier. Les sessions temporaires sont
supprimées. Serveur DEV actif sur le port 8000 (PILOTAGE_UI_URL pour le changer).
Depuis frappe-bench : env/bin/python apps/customization_app/
customization_app/tests/check_pilotage_assistant_ui_dev.py
"""
from __future__ import annotations

import json
import os
from urllib.parse import parse_qs, urlparse

import frappe
from frappe.sessions import Session, delete_session
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request


SITE = "mysite.localhost"
SITES = "/workspace/development/frappe-bench/sites"
USER = os.environ.get("STOCK_ASSISTANT_UI_USER", "koubaawassim@gmail.com")


def snapshot():
    return {dt: frappe.db.sql(f"select count(*),max(modified) from `tab{dt}`")[0]
            for dt in ("Stock Entry", "Purchase Order", "Purchase Receipt", "Purchase Invoice", "Liste Commande Import",
                       "Arrivage Import Pilotage", "Conteneur Import Pilotage", "Regle Pilotage Stock")}


def main():
    from playwright.sync_api import expect, sync_playwright

    os.chdir(SITES)
    sid, before = None, None
    try:
        frappe.init(site=SITE, sites_path=SITES)
        frappe.connect()
        assert frappe.conf.developer_mode
        assert "Pilotage stock achats" in frappe.get_roles(USER)
        before = snapshot()
        frappe.local.request = Request(EnvironBuilder(path="/", base_url="http://127.0.0.1").get_environ())
        frappe.local.request_ip = "127.0.0.1"
        sid = Session(user=USER, user_type="System User", full_name="Recette assistant pilotage DEV").sid
        frappe.db.commit()
        frappe.destroy()

        url = os.environ.get("PILOTAGE_UI_URL", "http://127.0.0.1:8000")
        asks, confirms, cancels, errors, writes = [], [], [], [], []
        retry_failed = False
        usage_available = True

        def usage(request=None):
            return {"currency": "USD", "request": request,
                "month": {"period": "2026-11", "scope": "assistant", "estimated_usd": 0.0124,
                    "provisional_usd": 0.01, "accounted_usd": 0.0224, "request_count": 3,
                    "provisional_count": 1, "budget_usd": 5},
                "links": {"journal_url": None, "settings_url": None}}

        recorded_request = {"estimated_usd": 0.0008, "provisional_usd": 0,
            "accounted_usd": 0.0008, "usage_unknown": False, "status": "recorded", "journal_url": None}

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=os.environ.get("CHROMIUM_EXECUTABLE"),
                                        args=["--no-sandbox", "--disable-dev-shm-usage"])
            try:
                context = browser.new_context(viewport={"width": 1440, "height": 1050},
                    extra_http_headers={"X-Frappe-Site-Name": SITE})
                context.add_cookies([{"name": "sid", "value": sid, "url": url, "httpOnly": True}])
                page = context.new_page()
                page.set_default_timeout(45000)
                page.on("pageerror", lambda error: errors.append(str(error)))

                def reply(route, value):
                    if "usage" not in value and ("answer" in value or "enabled" in value):
                        value = {**value, "usage": usage(recorded_request if "answer" in value else None)
                                 if usage_available else None}
                    route.fulfill(status=200, content_type="application/json", body=json.dumps({"message": value}))

                fixture_company = None

                def intercept(route):
                    nonlocal retry_failed
                    method = route.request.url.split("/api/method/")[-1].split("?")[0]
                    payload = {key: value[0] for key, value in parse_qs(route.request.post_data or "").items()}
                    if method == "customization_app.stock_achats_assistant.status":
                        reply(route, {"enabled": True, "available": True, "can_manage": True,
                                      "model": "modele-fictif", "starters": ["Je débute, guide-moi.", "Explique les besoins indéterminés."]})
                    elif method == "customization_app.stock_achats_assistant.reminders":
                        reply(route, {"items": [{"id": "fixture-invoice", "doctype": "Purchase Invoice", "name": "FACTURE-RECETTE",
                            "label": "Facture à vérifier", "detail": "Pièce fictive de recette", "kind": "draft"}],
                            "counts": {"draft": 1}, "limited": True, "count_scope": "shown"})
                    elif method == "customization_app.stock_achats_assistant.ask":
                        asks.append(payload)
                        selected_context = json.loads(payload.get("context") or "{}")
                        if payload["question"] == "Essai limite":
                            route.fulfill(status=417, content_type="application/json", body=json.dumps({
                                "exception": "frappe.exceptions.ValidationError",
                                "_server_messages": json.dumps([json.dumps({"message": "La limite mensuelle de l’assistant est atteinte."})])}))
                        elif payload["question"] == "Essai coût provisoire":
                            reply(route, {"answer": "Le fournisseur n’a pas transmis les compteurs. Réessayez plus tard.",
                                "actions": [], "proposal": None, "retryable": True,
                                "usage": usage({"estimated_usd": None, "provisional_usd": 0.01,
                                    "accounted_usd": 0.01, "usage_unknown": True,
                                    "status": "provisional", "journal_url": None})})
                        elif payload["question"] == "Essai coût indisponible":
                            reply(route, {"answer": "Les données de coût sont temporairement indisponibles.",
                                "actions": [], "proposal": None, "usage": None})
                        elif payload["question"] == "Essai reprise" and not retry_failed:
                            retry_failed = True
                            reply(route, {"answer": "Réponse temporairement indisponible.", "actions": [], "proposal": None, "retryable": True})
                        elif payload["question"] in ("Prépare une commande fictive", "Ouvre l’inventaire fictif"):
                            draft = payload["question"].startswith("Prépare")
                            reply(route, {"answer": "Vérifiez ce parcours simulé avant de confirmer.", "actions": [],
                                "proposal": {"kind": "stock_achats_operation", "token": "recette-draft" if draft else "recette-inventory",
                                    "summary": "Commande non enregistrée" if draft else "Ouvrir le comptage natif",
                                    "confirmation_label": "Vérifier le brouillon" if draft else "Confirmer", "expires_in": 600,
                                    "changes": [{"label": "Parcours", "before": None, "after": "Brouillon" if draft else "Inventaire"}]}})
                        elif payload["question"].startswith("Décale"):
                            reply(route, {"answer": "Voici la modification proposée. Vérifiez les valeurs avant de confirmer.", "actions": [],
                                "proposal": {"kind": "update_container", "token": f"recette-{len(asks)}", "source_list": "LCI-2026-00295",
                                    "container_no": 2, "summary": "LCI-2026-00295 · conteneur 2", "expires_in": 600,
                                    "changes": [{"field": "available_date", "label": "Disponibilité magasin", "before": "2027-03-27", "after": "2027-04-05"}]}})
                        elif payload["question"] == "Ouvre la fiche de cet article":
                            code = selected_context["item_code"]
                            reply(route, {"answer": f"Ouvrez la fiche **{code}** pour consulter ses données.",
                                "actions": [{"kind": "navigate", "target": "item", "item_code": code,
                                             "label": "Ouvrir l’article : " + code}], "proposal": None})
                        else:
                            answer = "Consultez **Analyse** pour les alertes, **Stocks** pour comparer les entrepôts et **Import & achat local** pour les besoins."
                            actions = [{"kind": "navigate", "target": "analysis", "label": "Ouvrir Analyse"},
                                       {"kind": "navigate", "target": "stocks", "label": "Ouvrir Stocks"},
                                       {"kind": "navigate", "target": "imports", "label": "Ouvrir Import & achat local"}]
                            if selected_context.get("item_code"):
                                answer += " Pour cet article, **Voir la simulation** permet de comprendre le besoin."
                                actions.append({"kind": "navigate", "target": "simulation",
                                    "item_code": selected_context["item_code"], "warehouse": selected_context.get("warehouse"),
                                    "label": "Voir la simulation : " + selected_context["item_code"]})
                            else:
                                answer += " Le **Suivi des arrivages** donne les étapes logistiques."
                                actions.append({"kind": "navigate", "target": "sources", "label": "Ouvrir le suivi des arrivages"})
                            answer += "\n<img src=x onerror=window.__assistant_injected=1>"
                            actions.append({"kind": "navigate", "target": "url", "label": "Lien interdit", "url": "javascript:alert(1)"})
                            reply(route, {"answer": answer, "actions": actions, "proposal": None})
                    elif method == "customization_app.stock_achats_assistant.confirm":
                        confirms.append(payload)
                        if payload["token"] == "recette-draft":
                            reply(route, {"status": "applied", "message": "Brouillon fictif à vérifier, non enregistré.",
                                "open_form": {"doctype": "Purchase Order", "doc": {"doctype": "Purchase Order", "__islocal": 1, "__unsaved": 1,
                                    "docstatus": 0, "company": fixture_company, "currency": "TND", "conversion_rate": 1,
                                    "transaction_date": "2026-11-30", "schedule_date": "2026-12-07", "items": []}}})
                        elif payload["token"] == "recette-inventory":
                            reply(route, {"status": "applied", "message": "Parcours d’inventaire natif ouvert.",
                                "route": ["stock-entrepots"], "route_options": {"onglet": "inventaire"}})
                        else:
                            reply(route, {"status": "applied", "message": "Modification fictive vérifiée, aucun enregistrement réel.",
                                          "source_list": "LCI-2026-00295", "container_no": 2, "changes": []})
                    elif method == "customization_app.stock_achats_assistant.cancel":
                        cancels.append(payload)
                        reply(route, {"status": "cancelled", "message": "Proposition fictive annulée."})
                    elif any(part in method for part in ("save_import", "pilotage_stock.save_rule", "frappe.client.save", "frappe.client.insert", "frappe.desk.form.save")):
                        writes.append(method)
                        route.abort()
                    else:
                        route.continue_()

                context.route("**/api/method/**", intercept)
                print("Ouverture du workspace Stock DEV pour la recette.", flush=True)
                page.goto(url + "/app/stock", wait_until="domcontentloaded", timeout=45000)
                page.wait_for_function("() => window.frappe && frappe.set_route && frappe.get_route().length")
                assert not page.locator('[data-assistant-widget]:visible').count()
                assert not asks, "Ouvrir un autre écran ne doit pas interroger le modèle."
                page.evaluate("frappe.set_route('pilotage-stock-achats')")
                page.locator('[data-ps="content"]').wait_for(state="visible")
                fixture_company = page.evaluate("frappe.defaults.get_user_default('Company')")
                print("OK : page DEV chargée pour " + USER + ".", flush=True)
                widget = page.locator('[data-assistant-widget]')
                expanded = widget.locator('[data-assistant-panel]')
                launcher = widget.locator('[data-assistant-launcher]')
                panel = expanded.locator('.ps-assistant')
                expect(widget).to_have_count(1)
                expect(expanded).not_to_be_visible()
                expect(launcher).to_be_visible()
                launcher.click()
                expect(expanded).to_be_visible()
                panel.locator('[data-assistant-starter]').first.wait_for(state="visible")
                assert not page.locator('.modal.show, .modal-backdrop').count(), "Le chatbot ne doit pas ouvrir une modale."
                assert not asks, "L’affichage initial du chatbot ne doit pas interroger le modèle."
                page.screenshot(path="/tmp/pilotage-assistant-widget-dev-welcome.png", full_page=False)

                draft = "Brouillon conservé pendant la navigation"
                panel.locator('[data-assistant-question]').fill(draft)
                widget.locator('[data-assistant-minimize]').click()
                expect(expanded).not_to_be_visible()
                expect(launcher).to_be_visible()
                page.evaluate("frappe.set_route('stock')")
                expect(widget).not_to_be_visible()
                assert not page.locator('[data-assistant-widget]:visible').count()
                page.evaluate("frappe.set_route('pilotage-stock-achats')")
                page.locator('[data-ps="content"]').wait_for(state="visible")
                expect(widget).to_have_count(1)
                expect(launcher).to_be_visible()
                expect(expanded).not_to_be_visible()
                launcher.click()
                expect(expanded).to_be_visible()
                expect(panel.locator('[data-assistant-question]')).to_have_value(draft)
                assert not asks, "Réduire, rouvrir ou changer de route ne doit pas interroger le modèle."
                print("OK : widget unique, fermé par défaut, ouverture sur clic sans IA et brouillon conservé.", flush=True)
                for route_name, screen in [("stock-entrepots", "stock"), ("transformation-articles", "transformation"),
                                           ("analyse-articles", "analyse_articles"), ("caisse-journaliere", "caisse")]:
                    if route_name == "analyse-articles" and USER != "koubaawassim@gmail.com":
                        continue
                    page.evaluate("route => frappe.set_route(route)", route_name)
                    expect(widget).to_be_visible()
                    page.wait_for_function("screen => customization_app.stock_achats_assistant.get().context().screen === screen && customization_app.stock_achats_assistant.get().onPage()", arg=screen)
                    expect(widget).to_have_count(1)
                    expect(expanded).not_to_be_visible()
                    launcher.click()
                    expect(panel.locator('[data-assistant-question]')).to_have_value(draft)
                    assert not asks, "Navigation inter-outils sans appel IA"
                panel.locator('[data-assistant-reminders]').click()
                expect(panel.locator('.ps-assistant-reminder-list')).to_contain_text("Sélection de pièces à traiter")
                expect(panel.locator('.ps-assistant-reminder-list')).to_contain_text("pas un total global")
                panel.locator('[data-assistant-reminder-guide]').first.click()
                assert 'FACTURE-RECETTE' in panel.locator('[data-assistant-question]').input_value()
                assert not asks, "Guide-moi prépare un message sans interroger l’IA"
                panel.locator('[data-assistant-question]').fill(draft)
                page.evaluate("frappe.set_route('pilotage-stock-achats')")
                page.wait_for_function("() => customization_app.stock_achats_assistant.get().context().screen === 'pilotage'")
                launcher.click()


                def send(question):
                    count = len(asks)
                    panel.locator('[data-assistant-question]').fill(question)
                    panel.locator('[data-assistant-send]').click()
                    page.wait_for_function("() => !document.querySelector('.ps-assistant-thinking')")
                    panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                    assert len(asks) == count + 1

                def check_native_paths():
                    send("Prépare une commande fictive")
                    panel.locator('[data-assistant-confirm]').click()
                    page.wait_for_function("() => window.cur_frm && cur_frm.doc?.doctype === 'Purchase Order' && cur_frm.doc.__islocal && !cur_frm.doc.docstatus")
                    page.locator('.form-layout:visible [data-fieldname="supplier"]').first.wait_for(state="visible")
                    page.wait_for_function("() => customization_app.stock_achats_assistant.get().onPage()")
                    expect(widget).to_have_count(1)
                    expect(launcher).to_be_visible()
                    local_name = page.evaluate("cur_frm.doc.name")
                    assert page.evaluate("() => !!locals['Purchase Order'][cur_frm.doc.name].__islocal")
                    launcher.click()
                    expect(panel.locator('[data-assistant-proposal="applied"]').last).to_contain_text("Brouillon à vérifier")
                    assert "Modification enregistrée" not in panel.locator('[data-assistant-proposal="applied"]').last.inner_text()
                    panel.locator('[data-assistant-open-draft]').click()
                    assert page.evaluate("cur_frm.doc.name") == local_name
                    page.evaluate("frappe.set_route('pilotage-stock-achats')")
                    page.wait_for_function("() => customization_app.stock_achats_assistant.get().context().screen === 'pilotage'")
                    launcher.click()
                    panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                    send("Ouvre l’inventaire fictif")
                    panel.locator('[data-assistant-confirm]').click()
                    page.wait_for_function("() => frappe.get_route()[0] === 'stock-entrepots' && frappe.pages['stock-entrepots'].se?.onglet === 'inventaire'")
                    expect(widget).to_have_count(1)
                    expect(launcher).to_be_visible()
                    page.evaluate("frappe.set_route('pilotage-stock-achats')")
                    page.wait_for_function("() => customization_app.stock_achats_assistant.get().context().screen === 'pilotage'")
                    launcher.click()
                    panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                    print("OK : brouillon natif non enregistré réouvert à l’identique, inventaire natif en cache, aucun appel d’écriture.", flush=True)

                if os.environ.get("STOCK_ASSISTANT_UI_SMOKE") == "1":
                    send("Je débute, guide-moi.")
                    assert json.loads(asks[-1]["context"])["screen"] == "pilotage"
                    check_native_paths()
                    page.evaluate("frappe.set_route('studio-emballage')")
                    page.wait_for_function("() => frappe.get_route()[0] === 'studio-emballage'")
                    expect(widget).not_to_be_visible()
                    assert not errors and not writes, (errors, writes)
                    context.close()
                    print("OK : recette Hedi, navigation/contextes/rappels sans IA automatique, question simulée, brouillon natif, inventaire en cache et absence sur Studio.", flush=True)
                    return

                send("Je débute, guide-moi.")
                print("OK : première question interceptée.", flush=True)
                assert not panel.locator('.ps-assistant-text img').count()
                assert not page.evaluate("Boolean(window.__assistant_injected)")
                assert not panel.get_by_text("Lien interdit", exact=True).count()
                assert "<img" in panel.locator('.ps-assistant-text').last.inner_text()
                reply_text = panel.locator('.ps-assistant-reply .ps-assistant-text').last
                assert "**" not in reply_text.inner_text(), "Les marqueurs gras ne doivent pas rester visibles."
                for label in ("Analyse", "Stocks", "Import & achat local"):
                    expect(reply_text.locator("strong").filter(has_text=label)).to_have_count(1)
                    expect(reply_text.get_by_role("link", name=label, exact=True)).to_have_count(1)
                stocks_href = reply_text.get_by_role("link", name="Stocks", exact=True).get_attribute("href")
                stocks_url = urlparse(stocks_href)
                assert stocks_url.path == "/app/pilotage-stock-achats" and not stocks_url.netloc
                assert parse_qs(stocks_url.query) == {"pilotage_link": ["1"], "tab": ["stocks"]}

                messages_before = panel.locator('.ps-assistant-message').all_text_contents()
                panel.locator('[data-assistant-question]').fill(draft)
                asks_before = len(asks)
                page.evaluate("frappe.set_route('stock')")
                expect(widget).not_to_be_visible()
                assert not page.locator('[data-assistant-widget]:visible').count()
                page.evaluate("frappe.set_route('pilotage-stock-achats')")
                page.locator('[data-ps="content"]').wait_for(state="visible")
                expect(widget).to_have_count(1)
                expect(expanded).not_to_be_visible()
                launcher.click()
                expect(expanded).to_be_visible()
                expect(panel.locator('[data-assistant-question]')).to_have_value(draft)
                assert panel.locator('.ps-assistant-message').all_text_contents() == messages_before
                assert len(asks) == asks_before
                print("OK : chatbot absent sur workspace général ; conversation et brouillon conservés au retour.", flush=True)

                reply_text.get_by_role("link", name="Stocks", exact=True).click()
                expect(page.locator('[data-tab="stocks"]')).to_have_attribute("aria-selected", "true")
                expect(page.locator('[data-panel="stocks"]')).to_be_visible()
                expect(expanded).not_to_be_visible()
                asks_before = len(asks)
                fresh_page = context.new_page()
                fresh_page.on("pageerror", lambda error: errors.append(str(error)))
                try:
                    fresh_page.goto(url + stocks_href, wait_until="domcontentloaded", timeout=45000)
                    fresh_page.locator('[data-ps="content"]').wait_for(state="visible")
                    expect(fresh_page.locator('[data-tab="stocks"]')).to_have_attribute("aria-selected", "true")
                    expect(fresh_page.locator('[data-assistant-widget]')).to_have_count(1)
                    assert len(asks) == asks_before, "Un lien direct ne doit pas interroger le modèle."
                finally:
                    fresh_page.close()
                widget.evaluate("el => { el.dataset.recipeRetained = 'yes'; }")
                page.locator('[data-tab="analysis"]').click()
                expect(page.locator('[data-tab="analysis"]')).to_have_attribute("aria-selected", "true")
                page.evaluate("frappe.set_route('stock')")
                expect(widget).not_to_be_visible()
                # Passer par le gestionnaire natif de liens Frappe, avec l’URL réellement rendue.
                page.evaluate("""href => {
                    const link = document.createElement('a');
                    link.href = href; document.body.appendChild(link); link.click(); link.remove();
                }""", stocks_href)
                expect(page.locator('[data-tab="stocks"]')).to_have_attribute("aria-selected", "true")
                expect(page.locator('[data-panel="stocks"]')).to_be_visible()
                expect(widget).to_have_count(1)
                expect(widget).to_have_attribute("data-recipe-retained", "yes")
                assert len(asks) == asks_before
                launcher.click()
                panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                print("OK : gras rendu, lien Stocks intégré, URL réelle, entrée directe et route en cache.", flush=True)

                panel.get_by_role("link", name="Ouvrir Import & achat local", exact=True).last.click()
                page.locator('[data-panel="imports"] [data-import-state="ready"]').wait_for(state="visible")
                expect(expanded).not_to_be_visible()
                expect(launcher).to_be_visible()
                assert not page.locator('.modal.show').count()
                page.locator('[data-import-assistant]').first.click()
                panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                send(panel.locator('[data-assistant-question]').input_value())
                selected_article = json.loads(asks[-1]["context"])
                assert selected_article["item_code"]
                reply_text = panel.locator('.ps-assistant-reply .ps-assistant-text').last
                for label in ("Analyse", "Stocks", "Import & achat local", "Voir la simulation"):
                    expect(reply_text.locator("strong").filter(has_text=label)).to_have_count(1)
                    expect(reply_text.get_by_role("link", name=label, exact=True)).to_have_count(1)
                simulation_link = reply_text.get_by_role("link", name="Voir la simulation", exact=True)
                simulation_query = parse_qs(urlparse(simulation_link.get_attribute("href")).query)
                assert simulation_query["action"] == ["simulation"]
                assert simulation_query["item_code"] == [selected_article["item_code"]]
                assert simulation_query["warehouse"] == [selected_article["warehouse"]]
                simulation_link.click()
                expect(expanded).not_to_be_visible()
                page.locator('.modal.show [data-import-detail-state="ready"]').wait_for(state="visible")
                page.locator('.modal.show [data-assistant-detail]').click()
                panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                assert json.loads(asks[-1]["context"])["item_code"] == selected_article["item_code"]
                send("Ouvre la fiche de cet article")
                item_link = panel.locator('.ps-assistant-reply .ps-assistant-text').last.get_by_role("link", name=selected_article["item_code"], exact=True)
                assert urlparse(item_link.get_attribute("href")).path.startswith("/app/item/")
                item_link.click()
                expect(expanded).not_to_be_visible()
                page.wait_for_function("() => frappe.get_route()[0] === 'Form' && frappe.get_route()[1] === 'Item'")
                page.wait_for_function("code => window.cur_frm && cur_frm.doctype === 'Item' && cur_frm.doc && cur_frm.doc.name === code",
                                       arg=selected_article["item_code"])
                page.locator('.form-layout:visible [data-fieldname="item_name"] input').wait_for(state="visible")
                page.evaluate("() => new Promise(resolve => frappe.after_ajax(resolve))")
                page.evaluate("frappe.set_route('pilotage-stock-achats')")
                page.locator('[data-ps="content"]').wait_for(state="visible")
                launcher.click()
                panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                asks_before = len(asks)
                messages_before = panel.locator('.ps-assistant-message').all_text_contents()
                # The selection is reset automatically when changing route.
                expect(panel.locator('[data-assistant-context-reset]')).not_to_be_visible()
                assert len(asks) == asks_before
                assert panel.locator('.ps-assistant-message').all_text_contents() == messages_before
                send("Explique cet écran")
                current = json.loads(asks[-1]["context"])
                assert current["tab"] == "imports"
                assert not any(current.get(field) for field in ("item_code", "source_list", "container_no"))
                assert json.loads(asks[-1]["history"]), "Revenir à l’écran conserve la conversation."
                sources_link = panel.get_by_role("link", name="Ouvrir le suivi des arrivages", exact=True).last
                assert parse_qs(urlparse(sources_link.get_attribute("href")).query)["action"] == ["sources"]
                sources_link.click()
                expect(expanded).not_to_be_visible()
                page.locator('.modal.show [data-assistant-container]').first.click()
                panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                assert not page.locator('.modal.show').count()
                send(panel.locator('[data-assistant-question]').input_value())
                selected = json.loads(asks[-1]["context"])
                assert selected["source_list"] and selected["container_no"]
                assert not selected.get("item_code")
                print("OK : liens article, simulation et suivi ; contextes article et conteneur.", flush=True)

                send("Décale la disponibilité du conteneur 2 au 5 avril 2027.")
                assert panel.locator('[data-assistant-proposal="pending"]').count() == 1
                assert "2027-03-27" in panel.locator('[data-assistant-proposal="pending"]').inner_text()
                assert "2027-04-05" in panel.locator('[data-assistant-proposal="pending"]').inner_text()
                assert not confirms
                send("oui")
                assert not confirms, "Un oui textuel ne doit pas confirmer une action."
                assert panel.locator('[data-assistant-proposal="superseded"]').count() == 1
                send("Décale la disponibilité du conteneur 2 au 5 avril 2027.")
                panel.locator('[data-assistant-cancel]').click()
                panel.locator('[data-assistant-proposal="cancelled"]').wait_for(state="visible")
                assert len(cancels) == 1 and not confirms
                send("Décale la disponibilité du conteneur 2 au 5 avril 2027.")
                page.evaluate("() => { const button = document.querySelector('[data-assistant-confirm]'); button.click(); button.click(); }")
                panel.locator('[data-assistant-proposal="applied"]').wait_for(state="visible")
                panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                assert len(confirms) == 1
                assert set(confirms[0]) == {"token", "kind"}, confirms[0]
                assert "aucun enregistrement réel" in panel.locator('.ps-assistant-receipt').inner_text()
                print("OK : propositions, annulation et confirmation unique simulées.", flush=True)
                send("Essai reprise")
                panel.locator('[data-assistant-retry]').click()
                panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                assert asks[-1]["question"] == "Essai reprise" and asks[-2]["question"] == "Essai reprise"
                assert not panel.locator('.ps-assistant-error').count()
                assert len(json.loads(asks[-1]["history"])) <= 6
                send("Essai limite")
                assert "limite mensuelle" in panel.locator('.ps-assistant-error').inner_text()
                assert panel.locator('[data-assistant-retry]').count() == 1
                assert not page.locator('.modal.show, .modal-backdrop').count(), "Une erreur du chatbot doit rester dans son panneau."
                send("Comment continuer à utiliser cet outil ?")
                reply_cost = panel.locator('.ps-assistant-reply').last.locator('.ps-assistant-request-cost')
                assert "0.0008" in reply_cost.inner_text().replace(",", ".")
                assert "USD" in reply_cost.inner_text()
                widget.locator('[data-assistant-costs]').click()
                cost_detail = page.locator('.modal.show .ps-assistant-cost-detail')
                cost_detail.wait_for(state="visible")
                cost_text = cost_detail.inner_text().replace(",", ".")
                assert all(amount in cost_text for amount in ("0.0124", "0.0100", "0.0224")), cost_text
                assert "provis" in cost_text.lower() and "estim" in cost_text.lower(), cost_text
                assert not cost_detail.locator('a').count(), "Aucun lien journal/réglages sans URL autorisée."
                page.screenshot(path="/tmp/pilotage-assistant-costs-dev.png", full_page=False, animations="disabled")
                page.locator('.modal.show .btn-modal-close').last.click()
                cost_detail.wait_for(state="hidden")

                send("Essai coût provisoire")
                assert "compteurs" in panel.locator('.ps-assistant-error').inner_text()
                provisional = panel.locator('.ps-assistant-request-cost').filter(has_text="provisoire").last
                assert "0.0100" in provisional.inner_text().replace(",", ".")
                assert "USD" in provisional.inner_text()
                send("Essai coût indisponible")
                assert not panel.locator('.ps-assistant-reply').last.locator('.ps-assistant-request-cost').count()
                usage_available = False
                widget.locator('[data-assistant-minimize]').click()
                launcher.click()
                panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                expect(widget.locator('[data-assistant-cost-summary]')).to_contain_text("indisponible")
                widget.locator('[data-assistant-costs]').click()
                cost_detail.wait_for(state="visible")
                assert "indisponible" in cost_detail.inner_text().lower()
                assert "0.0000" not in cost_detail.inner_text().replace(",", ".")
                assert not cost_detail.locator('a').count()
                page.locator('.modal.show .btn-modal-close').last.click()
                cost_detail.wait_for(state="hidden")
                usage_available = True
                widget.locator('[data-assistant-minimize]').click()
                launcher.click()
                panel.locator('[data-assistant-question]:not([disabled])').wait_for(state="visible")
                send("Comment continuer à utiliser cet outil ?")
                print("OK : coût par réponse, montants mensuels estimés/provisoires, erreur avec coût provisoire et métadonnées indisponibles sans faux zéro.", flush=True)
                check_native_paths()
                page.screenshot(path="/tmp/pilotage-assistant-widget-dev.png", full_page=False)
                page.set_viewport_size({"width": 320, "height": 780})
                assert panel.evaluate("el => el.scrollWidth <= el.clientWidth + 1"), "Assistant trop large sur mobile."
                mobile_bounds = expanded.evaluate("""el => {
                    const rect = el.getBoundingClientRect();
                    return {left:rect.left, top:rect.top, right:rect.right, bottom:rect.bottom,
                        viewportWidth:innerWidth, viewportHeight:innerHeight, documentWidth:document.documentElement.clientWidth};
                }""")
                print("Position mobile 320x780 : " + json.dumps(mobile_bounds), flush=True)
                assert (mobile_bounds["left"] >= -1 and mobile_bounds["top"] >= -1 and
                        mobile_bounds["right"] <= mobile_bounds["viewportWidth"] + 1 and
                        mobile_bounds["bottom"] <= mobile_bounds["viewportHeight"] + 1), mobile_bounds
                widget.locator('[data-assistant-minimize]').click()
                expect(launcher).to_be_visible()
                expect(expanded).not_to_be_visible()
                launcher.click()
                expect(expanded).to_be_visible()
                page.screenshot(path="/tmp/pilotage-assistant-widget-dev-mobile.png", full_page=False)

                page.set_viewport_size({"width": 320, "height": 360})
                geometry = widget.evaluate("""el => {
                    const result = {};
                    for (const [name, selector] of Object.entries({panel:'[data-assistant-panel]',
                        conversation:'.ps-assistant-conversation', question:'[data-assistant-question]', send:'[data-assistant-send]'})) {
                        const node = el.querySelector(selector), rect = node.getBoundingClientRect();
                        result[name] = {top:rect.top, bottom:rect.bottom, left:rect.left, right:rect.right,
                            clientHeight:node.clientHeight, scrollHeight:node.scrollHeight};
                    }
                    return result;
                }""")
                print("Géométrie mobile 320x360 : " + json.dumps(geometry, ensure_ascii=False), flush=True)
                page.screenshot(path="/tmp/pilotage-assistant-widget-dev-mobile-short.png", full_page=False)
                for control in ('[data-assistant-question]', '[data-assistant-send]'):
                    locator = panel.locator(control)
                    locator.scroll_into_view_if_needed()
                    assert locator.evaluate("""el => {
                        const rect = el.getBoundingClientRect();
                        const x = (rect.left + rect.right) / 2, y = (rect.top + rect.bottom) / 2;
                        const hit = document.elementFromPoint(x, y);
                        return rect.top >= 0 && rect.bottom <= innerHeight && rect.left >= 0 && rect.right <= innerWidth &&
                            hit && (hit === el || el.contains(hit));
                    }"""), f"Commande du chatbot inaccessible à 320x360 : {control} ; {geometry}"
                assert panel.locator('.ps-assistant-conversation').evaluate("""el => {
                    el.scrollTop = el.scrollHeight;
                    const last = el.querySelector('.ps-assistant-message:last-child');
                    return el.clientHeight > 0 && el.scrollTop > 0 && last &&
                        last.getBoundingClientRect().bottom <= el.getBoundingClientRect().bottom + 1;
                }"""), "L’historique doit rester déroulant et accessible à 320x360."
                page.set_viewport_size({"width": 320, "height": 780})

                asks_before = len(asks)
                widget.locator('[data-assistant-reset]').click()
                assert not panel.locator('.ps-assistant-message').count()
                expect(panel.locator('[data-assistant-question]')).to_have_value("")
                assert len(asks) == asks_before, "Nouvelle discussion ne doit pas envoyer de question."
                send("Explique cet écran")
                current = json.loads(asks[-1]["context"])
                assert current["tab"] == "imports"
                assert not any(current.get(field) for field in ("item_code", "source_list", "container_no"))
                assert json.loads(asks[-1]["history"]) == []
                expect(widget).to_have_count(1)
                assert not errors and not writes, (errors, writes)
                context.close()
                print("OK : widget partagé limité aux écrans stock/achats autorisés, réduction, brouillon/historique conservés, retour au contexte écran, nouvelle discussion, article/conteneur, texte échappé, navigation autorisée, annulation, confirmation unique, reprise, limite mensuelle, mobile320 ; IA et écritures interceptées.", flush=True)
            except Exception:
                if "page" in locals() and not page.is_closed():
                    page.screenshot(path="/tmp/pilotage-assistant-widget-dev-failure.png", full_page=False)
                    print("Diagnostic widget : " + json.dumps(page.evaluate("""() => {
                        const a = window.customization_app?.stock_achats_assistant?.get();
                        return a ? {route:frappe.get_route(), ready:a.onPage(), expanded:a.expanded, busy:a.busy,
                            confirming:a.confirming, error:a.error, proposals:a.messages.filter(m=>m.proposal).map(m=>({state:m.proposal.state,kind:m.proposal.kind}))} : null;
                    }"""), ensure_ascii=False), flush=True)
                    print("Confirmations simulées : " + str(len(confirms)), flush=True)
                raise
            finally:
                browser.close()
    finally:
        frappe.init(site=SITE, sites_path=SITES)
        frappe.connect()
        try:
            after = snapshot() if before is not None else None
            if sid:
                delete_session(sid=sid, reason="Fin recette assistant pilotage DEV")
            frappe.db.commit()
            if before is not None:
                assert before == after, "Données métier modifiées par la recette."
            print("OK : session temporaire supprimée, données métier inchangées.", flush=True)
        finally:
            frappe.destroy()


if __name__ == "__main__":
    main()
