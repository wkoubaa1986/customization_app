"""Écran réel sous Chromium avec réponses Frappe simulées, sans site ni réseau."""
from pathlib import Path

from playwright.sync_api import sync_playwright

APP = Path(__file__).parents[1]


def verifier(page):
    page.route("**/*", lambda route: route.abort())
    template = (APP / "www/sessions-articles.html").read_text()
    html = template[template.index("<main"):template.index("</main>") + 7]
    page.route("https://session.test/**", lambda route: route.fulfill(content_type="text/html", body=html))
    page.goto("https://session.test/?session=AS-1")
    page.add_script_tag(path=str(Path(__file__).with_suffix(".js")))
    page.add_script_tag(path=str(APP / "public/js/sessions_articles.js"))
    status = page.locator("#as-status")
    actions = page.locator("#as-actions")
    option = page.locator("select option:checked")
    publish = page.get_by_role("button", name="Publier les changements validés")
    abandon = page.get_by_role("button", name="Abandonner")
    blocks = page.locator("#as-unit-data details")
    assert blocks.count() == 2 and page.locator("#as-unit-data details[open]").count() == 2
    assert "2 lignes historiques" in blocks.first.inner_text()
    assert "Attention" in blocks.last.inner_text() and "Prix par Kg" in blocks.first.inner_text()
    assert page.evaluate("[...timers.values()].map(t => t.delay)") == [15000]
    checkbox = page.get_by_role("checkbox")
    checkbox.uncheck()
    page.evaluate("tick()")
    assert not checkbox.is_checked() and page.get_by_text("Valider ce lot").is_disabled()
    page.evaluate("current.etat = 'Approuvee'; tick()")
    assert "Approuvée" in status.inner_text() and "Approuvée" in option.inner_text()
    assert publish.is_visible() and abandon.is_visible()
    page.evaluate("current.peut_abandonner = false; tick()")
    assert publish.is_visible() and not abandon.count()
    page.evaluate("current.etat = 'Ouverte'; current.peut_reprendre = false; current.peut_abandonner = true")
    publish.click()
    assert "Ouverte" in status.inner_text() and not publish.count() and abandon.is_visible()
    assert "publier_session_articles" not in page.evaluate("calls")
    page.get_by_text("Préparer la revue").click()
    assert "En revue" in option.inner_text()
    page.get_by_text("Reprendre les modifications").click()
    assert "Échec simulé" in page.locator("#as-message").inner_text()
    assert "Ouverte" in option.inner_text() and "Ouverte" in status.inner_text()
    assert page.evaluate("calls.slice(-2)") == ["mes_sessions_articles", "voir_session_articles"]
    page.evaluate("""current.etat = 'Approuvee'; current.revue.plan = {unite: unit};
                     document.dispatchEvent(new Event('visibilitychange'))""")
    assert publish.is_visible() and blocks.count() == 1
    assert "Reprendre les modifications" not in actions.inner_text()
    page.evaluate("window.unavailable = true; window.dispatchEvent(new Event('focus'))")
    assert not publish.count() and not status.is_visible()
    page.evaluate("""window.unavailable = false; current.etat = 'En revue';
                     current.revue.plan = {unites:Array.from({length:20}, (_,i) => ({...unit, article:'Lot '+i}))};
                     window.dispatchEvent(new Event('focus'))""")
    assert blocks.count() == 20 and not page.locator("#as-unit-data details[open]").count()
    blocks.last.locator("summary").click()
    page.evaluate("tick()")
    assert blocks.last.evaluate("b => b.open")
    page.evaluate("current.etat = 'Approuvee'; window.waitNext = true; window.dispatchEvent(new Event('focus'))")
    page.evaluate("current.etat = 'Publiee'; current.peut_abandonner = false; window.dispatchEvent(new Event('focus'))")
    page.evaluate("release()")
    assert "Publiée" in status.inner_text() and "Publiée" in option.inner_text()
    assert not publish.count() and not abandon.count() and not page.evaluate("timers.size")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_default_timeout(3000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            verifier(page)
            assert not errors, errors
            print("OK · 1, 2 et 20 articles, actualisation, erreur, retour, réponse tardive, arrêt et sélection.")
        finally:
            browser.close()
