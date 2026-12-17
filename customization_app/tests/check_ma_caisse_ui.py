"""Recette Playwright hors site avec le CSS du Desk et un jeu fictif.

Depuis le dépôt, ../../env/bin/python customization_app/tests/check_ma_caisse_ui.py [dossier des captures]
"""
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parents[1]
BENCH = APP.parents[2]
FRAPPE = BENCH / "apps/frappe/frappe/public"
SORTIE = Path(sys.argv[1]) if len(sys.argv) > 1 else None
PAGE = """
<div class="navbar"><div class="container"><b>Aqua World</b> Commande client</div></div>
<div class="page-head flex"><div class="container">
  <div class="row flex align-center page-head-content justify-between">
    <div class="col page-title"><h3 class="title-text">Commande client</h3></div>
    <div class="flex col page-actions justify-content-end">
      <div class="custom-actions hidden-xs hidden-md">
        <button class="btn btn-default">Actualiser Aramex</button>
        <button class="btn btn-default">SMS / E-mail</button>
        <button class="btn btn-default">RDV au calendrier</button>
      </div>
      <button class="btn btn-primary">+ Ajouter</button>
    </div>
  </div>
</div></div>
<div class="container page-body"><div class="layout-main-section frappe-card">
  <div class="list-row-head"><b class="col">Commande</b><b class="col">Client</b><b class="col">Statut</b></div>
  <div class="list-row"><span class="col">CMD-001</span><span class="col">Client démo</span>
      <span class="col"><span class="indicator-pill green">Terminée</span></span></div>
</div></div>
"""
DOUBLURES = """
window.__ = t => t;
window.plein = {
    caisse: "Caisse de démonstration", du: "2026-12-15", au: "2026-12-16", collecte_le: "2026-12-15 08:52",
    collecteur: "Responsable", fond: 25, recu: 605.5, apports: 50, depenses: 45.5, especes: 635,
    cheques: {nb: 3, total: 2190.5}, traites: {nb: 1, total: 500}
};
window.vide = {...plein, collecte_le: null, caisse: "Autre caisse", especes: 0, fond: 0,
    recu: 0, apports: 0, depenses: 0, cheques: {nb: 0, total: 0}, traites: {nb: 0, total: 0}};
window.jeu = {restreint: true, caisses: [plein], a_verifier: []};
window.appels = 0;
window.frappe = {
    views: {ListView: class { after_render() {window.affichee = true;} }},
    session: {user: "test"}, provide() {}, pages: {"caisse-journaliere": {}},
    get_route: () => ["List", "Sales Order"], set_route: nom => window.destination = nom,
    datetime: {get_today: () => "2026-12-16"},
    utils: {escape_html: s => $("<div>").text(s).html()},
    call(opts) {
        if (opts.method === "customization_app.planning_employe.ma_journee") {
            opts.callback({message: {lignes: [], employe_nom: "Équipe démo", caisse_collecte: {a_collecter: 1}}});
            return;
        }
        if (opts.method !== "customization_app.ma_caisse.resume" || opts.args || !opts.silent)
            throw Error("Appel inattendu");
        appels++;
        return window.panne ? Promise.reject(Error("panne")) : Promise.resolve({message: jeu});
    },
    ui: {Dialog: class {
        constructor(opts) {
            this.$wrapper = $('<div class="modal show"><div class="modal-dialog"><div class="modal-content">' +
              '<div class="modal-header"><h4></h4><button class="btn btn-default">×</button></div>' +
              '<div class="modal-body"></div></div></div></div>').appendTo("body");
            this.$wrapper.find("h4").text(opts.title);
            this.$wrapper.find("button").click(() => this.hide());
            this.fields_dict = {[opts.fields[0].fieldname]: {$wrapper: this.$wrapper.find(".modal-body")}};
        }
        show() {this.$wrapper.css({display: "block", background: "#18232e61"});}
        hide() {this.$wrapper.trigger("hidden.bs.modal").remove();}
    }}
};
window.liste = new frappe.views.ListView();
liste.doctype = "Sales Order";
liste.page = {inner_toolbar: $(".custom-actions")};
"""


def controle(page, largeur, nom, selecteur):
    cible = page.locator(selecteur)
    cible.wait_for(state="visible")
    assert cible.count() == 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert cible.evaluate("""el => [el, ...el.querySelectorAll('span, a, b, small')].every(
        e => e.getBoundingClientRect().right <= innerWidth + 1 && e.scrollWidth <= e.clientWidth + 1)""")
    if SORTIE:
        page.screenshot(path=SORTIE / f"{nom}-{largeur}.png")


def verifier(navigateur, largeur):
    page = navigateur.new_page(viewport={"width": largeur, "height": 844 if largeur == 390 else 660})
    page.set_default_timeout(3000)
    erreurs = []
    page.on("pageerror", lambda exc: erreurs.append(str(exc)))
    page.route("**/*", lambda route: route.abort())
    page.set_content(PAGE)
    page.add_style_tag(path=next((BENCH / "sites/assets/frappe/dist/css").glob("desk.bundle.*.css")))
    page.add_script_tag(path=FRAPPE / "js/lib/jquery/jquery.min.js")
    page.add_script_tag(content=DOUBLURES)
    for script in ("ma_caisse.js", "ma_journee.js"):
        page.add_script_tag(path=APP / "public/js" / script)

    page.evaluate("frappe.listview_settings = {'Sales Order': {}}; liste.after_render(); liste.after_render()")
    assert page.evaluate("affichee && appels === 1")
    bouton = ".aw-mc-liste button"
    controle(page, largeur, "commandes", bouton)
    texte = page.locator(bouton).inner_text().replace("\u202f", " ")
    assert all(t in texte for t in ("635,000", "Chèques 3 = 2 190,500", "Traites 1 = 500,000")), texte
    page.click(bouton)
    controle(page, largeur, "detail", ".aw-mc-detail")
    assert "15/12/2026 à 08:52 à Responsable" in page.locator(".aw-mc-detail").inner_text()
    page.click("[data-ouvrir-mc]")
    assert page.evaluate("destination") == "caisse-journaliere"
    assert page.evaluate("frappe.route_options") == {"voir_caisse": "Caisse de démonstration",
                                                     "du": "2026-12-15", "au": "2026-12-16"}

    page.evaluate("maJournee_ouvrir('2026-12-01')")
    controle(page, largeur, "journee", ".mj-en-main button")
    assert page.locator(".mj-en-main button").inner_text().replace("\u202f", " ") == texte
    page.click(".mj-en-main button")
    controle(page, largeur, "journee-detail", ".aw-mc-detail")
    page.click("[data-ouvrir-mc]")
    assert page.locator(".modal").count() == 0

    page.evaluate("""jeu = {restreint: false, caisses: [plein, {...vide, caisse: "Caisse <test>"}],
        a_verifier: [{name:"EXEMPLE", mode:"Espèces", amount:15, motif:"Origine <inconnue>"}]};
        liste.after_render()""")
    page.click(bouton)
    page.locator("summary").first.click()
    controle(page, largeur, "direction", ".aw-mc-card[open]")
    assert "rien en main" in page.locator("summary").last.inner_text()
    assert "<inconnue>" in page.locator(".aw-mc-alerte").inner_text()
    assert page.locator("test, inconnue").count() == 0
    page.click(".aw-mc-card[open] [data-ouvrir-mc]")

    page.evaluate("jeu = {restreint:true, caisses:[vide], a_verifier:[]}; liste.after_render()")
    assert "rien en main" in page.locator(bouton).inner_text()
    page.evaluate("jeu.caisses = [{...vide, especes:12}]; liste.after_render()")
    assert "Chèques" not in page.locator(bouton).inner_text()
    page.evaluate("panne = true; liste.after_render(); maJournee_ouvrir()")
    page.wait_for_selector(".mj-bar")
    assert page.locator(".aw-mc-btn").count() == 0
    assert not erreurs, erreurs
    page.close()
    print(f"{largeur} px · liste, détail, journée, direction, panne OK")


if __name__ == "__main__":
    if SORTIE:
        SORTIE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for largeur in (390, 1440):
            verifier(browser, largeur)
        browser.close()
