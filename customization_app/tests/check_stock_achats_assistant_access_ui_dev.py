"""DEV: real boot policy for three allowed users and two denied users.

Assistant responses are mocked; no question or business write is allowed.
Native Pilotage reads and dialogs remain real. Temporary sessions are removed.
Run from frappe-bench with env/bin/python and a DEV server on localhost:8000.
"""
from __future__ import annotations

import json
import os
from urllib.request import Request as URLRequest, urlopen

import frappe
from frappe.sessions import Session, delete_session
from playwright.sync_api import expect, sync_playwright
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

SITE = "mysite.localhost"
SITES = "/workspace/development/frappe-bench/sites"
URL = "http://127.0.0.1:8000"
CASES = [("hedi.ibidhi@gmail.com", True), ("koubaawassim@gmail.com", True),
         ("sadokaquaworld@gmail.com", True), ("aquaworld.servicing@gmail.com", False),
         ("Administrator", False)]


def snapshot():
    return {dt: frappe.db.sql(f"select count(*),max(modified) from `tab{dt}`")[0]
            for dt in ("Stock Entry", "Purchase Order", "Purchase Receipt", "Purchase Invoice",
                       "Liste Commande Import", "Arrivage Import Pilotage", "Conteneur Import Pilotage", "Regle Pilotage Stock")}


def connect():
    frappe.init(site=SITE, sites_path=SITES)
    frappe.connect()


def main():
    os.chdir(SITES)
    sessions, business_before = {}, None
    selected = os.environ.get("STOCK_ASSISTANT_ACCESS_UI_USER", "").split(",")
    cases = [case for case in CASES if selected == [""] or case[0] in selected]
    try:
        connect()
        assert frappe.conf.developer_mode
        assert urlopen(URLRequest(URL + "/api/method/ping", headers={"X-Frappe-Site-Name": SITE}), timeout=10).status == 200
        business_before = snapshot()
        for user, _ in cases:
            assert frappe.db.get_value("User", user, "enabled"), user
            frappe.local.request = Request(EnvironBuilder(path="/", base_url=URL).get_environ())
            frappe.local.request_ip = "127.0.0.1"
            sessions[user] = Session(user=user, user_type="System User", full_name="Recette accès assistant DEV").sid
        frappe.db.commit()
        frappe.destroy()
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
            try:
                for user, allowed in cases:
                    print("Vérification de " + user, flush=True)
                    calls, writes, errors = [], [], []
                    context = browser.new_context(viewport={"width": 1400, "height": 1000}, extra_http_headers={"X-Frappe-Site-Name": SITE})
                    try:
                        context.add_cookies([{"name": "sid", "value": sessions[user], "url": URL, "httpOnly": True}])
                        context.add_init_script("""window.__assistantEverMounted = false;
                            new MutationObserver(records => {
                                for (const record of records) for (const node of record.addedNodes) {
                                    if (node.nodeType === 1 && (node.matches('[data-assistant-widget]') || node.querySelector('[data-assistant-widget]'))) window.__assistantEverMounted = true;
                                }
                            }).observe(document, {childList:true, subtree:true});""")

                        def intercept(route):
                            method = route.request.url.split("/api/method/")[-1].split("?")[0]
                            if method.startswith(("customization_app.stock_achats_assistant.", "customization_app.pilotage_assistant.")):
                                calls.append(method)
                                if allowed and method.endswith(".status"):
                                    result = {"enabled": True, "available": True, "starters": ["Question de recette"], "usage": None}
                                elif allowed and method.endswith(".reminders"):
                                    result = {"items": [], "counts": {}, "limited": False}
                                else:
                                    route.abort()
                                    return
                                route.fulfill(status=200, content_type="application/json", body=json.dumps({"message": result}))
                            elif any(part in method for part in ("save_import", "pilotage_stock.save_rule", "frappe.client.save", "frappe.client.insert", "frappe.desk.form.save")):
                                writes.append(method)
                                route.abort()
                            else:
                                route.continue_()

                        context.route("**/api/method/**", intercept)
                        page = context.new_page()
                        page.set_default_timeout(45000)
                        page.on("pageerror", lambda error: errors.append(str(error)))
                        entry = "stock-entrepots" if user == "sadokaquaworld@gmail.com" else "pilotage-stock-achats"
                        page.goto(URL + "/app/" + entry, wait_until="domcontentloaded")
                        page.wait_for_function("() => window.frappe?.boot && window.customization_app?.stock_achats_assistant")
                        assert page.evaluate("frappe.session.user") == user, "Session non isolée"
                        assert page.evaluate("frappe.boot.stock_achats_assistant_allowed") is allowed, user
                        if entry == "pilotage-stock-achats":
                            page.locator('[data-ps="content"]').wait_for(state="visible")
                        else:
                            page.wait_for_function("() => frappe.pages['stock-entrepots']?.se?.pret")
                        page.evaluate("() => new Promise(resolve => frappe.after_ajax(resolve))")
                        widget = page.locator('[data-assistant-widget]')
                        if allowed:
                            expect(widget).to_have_count(1)
                            expect(widget).to_be_visible()
                            expect(widget.locator('[data-assistant-panel]')).not_to_be_visible()
                            widget.locator('[data-assistant-launcher]').click()
                            page.locator('[data-assistant-state="ready"]').wait_for(state="visible")
                            if entry == 'pilotage-stock-achats':
                                widget.locator('[data-assistant-minimize]').click()
                            assert calls and all(call.endswith((".status", ".reminders")) for call in calls)
                        else:
                            expect(widget).to_have_count(0)
                            assert page.evaluate("customization_app.stock_achats_assistant.get()") is None
                            assert not page.evaluate("window.__assistantEverMounted"), "A denied user briefly received a widget"
                            assert not calls, (user, calls)
                        if entry == "pilotage-stock-achats":
                            # Ordinary Pilotage remains usable; all three contextual help entry points obey the same policy.
                            page.locator('[data-tab="imports"]').click()
                            page.locator('[data-import-state="ready"]').wait_for(state="visible")
                            page.locator('[data-import-detail]').first.wait_for(state="visible")
                            assert (page.locator('[data-import-assistant]').count() > 0) is allowed
                            page.locator('[data-import-detail]').first.click()
                            page.locator('.modal.show [data-import-detail-state="ready"]').wait_for(state="visible")
                            assert (page.locator('.modal.show [data-assistant-detail]').count() > 0) is allowed
                            page.locator('.modal.show .btn-modal-close').last.click()
                            page.locator('.modal-backdrop').wait_for(state="hidden")
                            page.locator('[data-import-sources]').click()
                            page.locator('.modal.show [data-import-sources-state="ready"]').wait_for(state="visible")
                            assert (page.locator('.modal.show [data-assistant-container]').count() > 0) is allowed
                            page.locator('.modal.show .btn-modal-close').last.click()
                            page.locator('.modal-backdrop').wait_for(state="hidden")
                        if entry == "pilotage-stock-achats":
                            page.evaluate("frappe.set_route('caisse-journaliere')")
                            page.wait_for_function("() => frappe.get_route()[0] === 'caisse-journaliere' && frappe.pages['caisse-journaliere']")
                            page.evaluate("() => new Promise(resolve => frappe.after_ajax(resolve))")
                            if allowed:
                                expect(widget).to_be_visible()
                                expect(widget.locator('[data-assistant-panel]')).not_to_be_visible()
                                expect(widget.locator('[data-assistant-launcher]')).to_be_visible()
                            else:
                                expect(widget).to_have_count(0)
                                assert not page.evaluate("window.__assistantEverMounted") and not calls
                        assert not writes and not errors, (user, writes, errors)
                        assert all(call.endswith((".status", ".reminders")) for call in calls), calls
                        print(f"OK : {user} — {'widget autorisé sur ' + entry if allowed else 'aucun widget, flash, aide ni appel assistant'} ; écran natif intact.", flush=True)
                    except Exception:
                        if "page" in locals() and not page.is_closed():
                            print("Diagnostic : " + json.dumps({"user": user, "calls": calls, "errors": errors,
                                "screen": page.locator('[data-ps="state"]').all_text_contents(),
                                "boot_user": page.evaluate("window.frappe?.session?.user"),
                                "widgets": page.locator('[data-assistant-widget]').count()}, ensure_ascii=False), flush=True)
                            page.screenshot(path="/tmp/stock-assistant-access-failure.png", full_page=False)
                        raise
                    finally:
                        context.close()
            finally:
                browser.close()
    finally:
        connect()
        try:
            business_after = snapshot() if business_before is not None else None
            for sid in sessions.values():
                delete_session(sid=sid, reason="Fin recette accès assistant DEV")
            frappe.db.commit()
            assert business_before is None or business_before == business_after, "Données métier modifiées pendant la recette"
            print("OK : sessions temporaires supprimées, aucun changement métier.", flush=True)
        finally:
            frappe.destroy()


if __name__ == "__main__":
    main()
