"""Recette navigateur locale. Nécessite Playwright et un navigateur Chromium.

ARTICLES_TEST_SESSION désigne une session de recette existante.
PLAYWRIGHT_SITE_PACKAGES et CHROMIUM_EXECUTABLE permettent de réutiliser un navigateur installé.
L'activation des sessions reste limitée à ce processus de test ; aucun site_config n'est modifié.
"""
import json
import os
from pathlib import Path
import sys
import threading
from unittest.mock import patch

import frappe
import frappe.app
from frappe.sessions import Session, delete_session
from werkzeug.serving import make_server, WSGIRequestHandler
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from customization_app.sessions_articles import service, worker


def main():
    if os.environ.get("PLAYWRIGHT_SITE_PACKAGES"):
        sys.path.append(os.environ["PLAYWRIGHT_SITE_PACKAGES"])
    from playwright.sync_api import sync_playwright
    sites = "/workspace/development/frappe-bench/sites"
    os.chdir(sites)  # Les assets Frappe sont résolus relativement au répertoire sites.
    session_id = os.environ["ARTICLES_TEST_SESSION"]
    frappe.init(site="mysite.localhost", sites_path=sites); frappe.connect()
    assert frappe.conf.developer_mode
    frappe.local.request = Request(EnvironBuilder(path="/", base_url="http://127.0.0.1").get_environ())
    frappe.local.request_ip = "127.0.0.1"
    login = Session(user="Administrator", user_type="System User", full_name="Recette navigateur")
    sid = login.sid
    doc = frappe.get_doc(service.DT, session_id)
    assert doc.titre == "Recette automatisée des sessions"
    clone = doc.site_session
    token = worker.session_rpc(doc, "login", user="Administrator")["token"]
    with patch.object(service, "enabled", return_value=True):
        fixture = service.voir_session_articles(session_id)
    frappe.db.commit(); frappe.destroy()
    frappe.app._sites_path = sites
    app = frappe.app.application_with_statics()
    app.debug = False; app.config = {"SERVER_NAME": None}
    class Quiet(WSGIRequestHandler):
        def log(self, *args, **kwargs):
            pass  # Ne jamais journaliser le jeton temporaire du test.
    server = make_server("127.0.0.1", 0, app, threaded=True, request_handler=Quiet)
    url = "http://127.0.0.1:" + str(server.server_port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    try:
        with patch.object(service, "enabled", side_effect=lambda: frappe.local.site == "mysite.localhost"):
            thread.start()
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True, executable_path=os.environ.get("CHROMIUM_EXECUTABLE"),
                                            args=["--no-sandbox", "--disable-dev-shm-usage"])
                context = browser.new_context(viewport={"width": 1280, "height": 1050},
                                              extra_http_headers={"X-Frappe-Site-Name": "mysite.localhost"})
                context.add_cookies([{"name": "sid", "value": sid, "url": url, "httpOnly": True}])
                page = context.new_page()
                response = page.goto(url + "/sessions-articles?session=" + session_id)
                assert response.status == 200
                page.locator("#as-diff tbody tr").first.wait_for()
                assert "Publiée" in page.locator("#as-status").inner_text()
                assert page.locator("#as-diff tbody tr").count() == 2
                assert page.get_by_role("button", name="Valider ce lot").count() == 0
                page.screenshot(path="/tmp/articles-session-review.png", full_page=True)
                print("Écran de revue : session réelle, renommage et avant/après affichés.", flush=True)

                clone_context = browser.new_context(extra_http_headers={"X-Frappe-Site-Name": clone})
                clone_page = clone_context.new_page()
                assert clone_context.request.get(url + "/api/method/frappe.auth.get_logged_user").status == 403
                clone_page.goto(url + "/api/method/customization_app.sessions_articles.sandbox.login?token=" + token)
                clone_page.wait_for_function("window.frappe && frappe.csrf_token")
                auth = clone_context.request.get(url + "/api/method/frappe.auth.get_logged_user")
                assert auth.json()["message"] == "Administrator"
                assert clone_context.request.get(url + "/api/method/customization_app.sessions_articles.sandbox.login?token=" + token).status == 403
                code = fixture["revue"]["plan"]["renames"][0]["new"]
                result = clone_context.request.post(url + "/api/method/frappe.client.set_value",
                    headers={"X-Frappe-CSRF-Token": clone_page.evaluate("frappe.csrf_token")},
                    form={"doctype": "Item", "name": code, "fieldname": "description", "value": "Écriture interdite"})
                assert result.status == 403 and "figée" in result.json().get("exception", ""), result.status
                print("Copie : accès anonyme refusé, lien unique, écriture native refusée après gel.", flush=True)

                # Hôte MCP Apps local : tester initialisation, résultat, actualisation et ouverture du lien.
                widget = Path(__file__).parents[1] / "sessions_articles/session_widget.html"
                fixture_json = json.dumps(fixture, ensure_ascii=False).replace("<", "\\u003c")
                host = """<!doctype html><meta charset='utf-8'><iframe id='widget' src='/test-widget' style='width:100%;height:700px;border:0'></iframe>
<script>const data=FIXTURE; window.calls=[];
addEventListener('message',e=>{const m=e.data;if(!m||m.jsonrpc!=='2.0')return;
 const send=value=>e.source.postMessage({jsonrpc:'2.0',...value},'*');
 if(m.method==='ui/initialize')send({id:m.id,result:{protocolVersion:m.params.protocolVersion,hostInfo:{name:'Recette locale',version:'1'},hostCapabilities:{openLinks:{},serverTools:{}},hostContext:{theme:'light',displayMode:'inline'}}});
 else if(m.method==='ui/notifications/initialized')send({method:'ui/notifications/tool-result',params:{content:[],structuredContent:data}});
 else if(m.method==='tools/call'){window.calls.push(m);send({id:m.id,result:{content:[],structuredContent:data}});}
 else if(m.method==='ui/open-link'){window.calls.push(m);send({id:m.id,result:{}});}
});</script>""".replace("FIXTURE", fixture_json)
                context.route("**/test-host", lambda route: route.fulfill(content_type="text/html", body=host))
                context.route("**/test-widget", lambda route: route.fulfill(content_type="text/html", body=widget.read_text()))
                page.goto(url + "/test-host")
                frame = page.frame_locator("#widget")
                frame.get_by_role("button", name="Actualiser la session").wait_for()
                page.wait_for_function("document.querySelector('iframe').contentDocument.body.innerText.includes('Publiée')")
                assert frame.get_by_role("heading").inner_text() == fixture["titre"]
                frame.get_by_role("button", name="Actualiser la session").click()
                page.wait_for_function("window.calls.some(c=>c.method==='tools/call')")
                frame.get_by_role("link", name="Voir la revue et valider").click()
                page.wait_for_function("window.calls.some(c=>c.method==='ui/open-link')")
                page.screenshot(path="/tmp/articles-session-widget.png", full_page=True)
                print("Carte MCP Apps : affichage, actualisation et lien de revue OK dans l'hôte local.", flush=True)
                browser.close()
    finally:
        server.shutdown(); server.server_close()
        frappe.init(site="mysite.localhost", sites_path=sites); frappe.connect()
        delete_session(sid=sid, reason="Fin de recette navigateur")
        frappe.db.commit(); frappe.destroy()


if __name__ == "__main__":
    main()
