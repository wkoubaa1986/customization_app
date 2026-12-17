"""Recette Playwright hors site avec la barre et le CSS du Desk et un jeu fictif.

Depuis le dépôt, ../../env/bin/python customization_app/tests/check_ma_caisse_ui.py [dossier des captures]
"""
from base64 import b64encode
from pathlib import Path
import sys

from playwright.sync_api import sync_playwright

APP = Path(__file__).resolve().parents[1]
BENCH = APP.parents[2]
FRAPPE = BENCH / "apps/frappe/frappe/public"
MODULES = BENCH / "apps/frappe/node_modules"
SORTIE = Path(sys.argv[1]) if len(sys.argv) > 1 else None
PAGE = """
<!doctype html><meta charset="utf-8">
<header></header>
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
window.__ = (t, args) => t === "Help" ? "Aidez-moi" : args ? t.replace("{0}", args[0]) : t;
window.strip_html = t => t;
window.temps = Date.now();
Date.now = () => temps;
window.plein = {
    caisse: "Caisse de démonstration", du: "2026-12-15", au: "2026-12-16", collecte_le: "2026-12-15 08:52",
    comptage: "2026-12-14", compte: null, ecarts: [],
    collecteur: "Responsable", fond: 25, recu: 605.5, apports: 50, depenses: 45.5, especes: 635,
    cheques: {nb: 3, total: 2190.5}, traites: {nb: 1, total: 500}
};
window.vide = {...plein, du: "2026-12-16", comptage: "2026-12-16", compte: 0,
    ecarts: [{date: "2026-12-11", montant: -1040}], collecte_le: null, caisse: "Autre caisse", especes: 0, fond: 0,
    recu: 0, apports: 0, depenses: 0, cheques: {nb: 0, total: 0}, traites: {nb: 0, total: 0}};
window.jeu = {restreint: true, caisses: [plein], a_verifier: []};
window.direction = {restreint: false, caisses: [plein, {...vide, caisse: "Caisse <test>"}],
    a_verifier: [{name:"EXEMPLE", mode:"Espèces", amount:15, motif:"Origine <inconnue>"}]};
window.appels = 0;
window.panne = false;
$.ajax = opts => {
    if (opts.url !== "/api/method/customization_app.ma_caisse.resume" || opts.data || opts.global !== false
        || opts.type !== "POST" || opts.headers["X-Frappe-CSRF-Token"] !== frappe.csrf_token)
        throw Error("Appel inattendu");
    appels++;
    return panne ? Promise.reject(Error("panne")) : Promise.resolve({message: jeu});
};
window.allerPage = (route, delai = 0) => {
    temps += delai;
    history.replaceState(null, "", route);
    if (route === "/app/sales-order") {
        const liste = new frappe.views.ListView();
        liste.doctype = "Sales Order";
        liste.page = {inner_toolbar: $(".custom-actions")};
        liste.after_render();
    }
    const fil = route.split("/").slice(2);
    $("#navbar-breadcrumbs").empty();
    if (fil.length) {
        for (const nom of ["Ventes", "Commande client", fil[1]].filter(Boolean))
            $("<li><a href='#'></a></li>").appendTo("#navbar-breadcrumbs").find("a").text(nom);
    }
    $(frappe.router).trigger("change");
};
let numero = 0;
window.frappe = {
    boot: {user: {name: "test"}, ma_caisse_visible: true}, csrf_token: "exemple",
    views: {ListView: class { after_render() {} }},
    router: {on(nom, fn) {$(this).on(nom, fn);}},
    session: {user: "test"}, provide() {}, pages: {"caisse-journaliere": {}},
    search: {utils: {setup_recent() {}, get_frequent_links: () => [],
        get_recent_pages: () => [{value: "Commande client", route: "/app/sales-order"}]}},
    get_route: () => ["List", "Sales Order"], set_route: nom => window.destination = nom,
    datetime: {
        get_today: () => "2026-12-16",
        add_days: (jour, n) => new Date(Date.parse(jour) + n * 86400000).toISOString().slice(0, 10)
    },
    utils: {is_mac: () => false, get_random: () => "id" + numero++, icon: () => "", debounce: f => f,
        escape_html: s => $("<div>").text(s).html()},
    call(opts) {
        if (opts.method === "customization_app.planning_employe.ma_journee") {
            opts.callback({message: {lignes: [], employe_nom: "Équipe démo", caisse_collecte: {a_collecter: 1}}});
            return;
        }
        throw Error("Méthode inattendue");
    },
    ui: {Dialog: class {
        constructor(opts) {
            this.$wrapper = $('<div class="modal show"><div class="modal-dialog"><div class="modal-content">' +
              '<div class="modal-header"><h4></h4><button class="btn btn-default">×</button></div>' +
              '<div class="modal-body"></div></div></div></div>');
            this.$wrapper.find("h4").text(opts.title);
            this.$wrapper.find("button").click(() => this.hide());
            this.fields_dict = {[opts.fields[0].fieldname]: {$wrapper: this.$wrapper.find(".modal-body")}};
        }
        show() {
            this.$wrapper.css({display: "block", background: "#18232e61"});
            // Comme Bootstrap, attacher la fenêtre après le début du chargement de la journée.
            const attacher = () => {
                if (this.$wrapper.find(".mj-en-main button").length) throw Error("Zone remplie avant affichage");
                this.$wrapper.appendTo("body").trigger("shown.bs.modal");
            };
            requestAnimationFrame(() => this.fondu ? requestAnimationFrame(attacher) : attacher());
        }
        hide() {this.$wrapper.trigger("hidden.bs.modal").remove();}
    }}
};
"""
BARRE = """
({modele, logo, icones}) => {
    frappe.boot.app_logo_url = logo;
    $("header").replaceWith(frappe.render(modele, {
        avatar: '<span class="avatar avatar-medium"><span class="avatar-frame standard-image">A</span></span>',
        navbar_settings: {help_dropdown: [], settings_dropdown: [], announcement_widget: ""}
    }));
    document.body.insertAdjacentHTML("beforeend", icones);
    Awesomplete.prototype.get_item = function(v) { return this._list.find(i => i.value === v); };
    new frappe.search.AwesomeBar().setup("#navbar-search");
    frappe.ui.Notifications.prototype.make_tab_view = function(item) { this.tabs[item.id] = item.el; };
    new frappe.ui.Notifications();
    $(".notifications-unseen").hide();
}
"""
BOUTON = "header.navbar .aw-mc-entete button"


def verifier_barre(page, largeur, nom):
    controle(page, largeur, nom, BOUTON)
    assert page.locator(".aw-mc-entete + .dropdown-notifications").count() == 1
    assert page.locator(".aw-mc-liste, .page-head .aw-mc-btn").count() == 0
    assert page.locator(".aw-mc-libelle").is_visible() == (largeur >= 992)
    assert page.evaluate("""() => {
        const barre = document.querySelector("header.navbar").getBoundingClientRect();
        const zones = [".navbar-home", "#navbar-search", ".aw-mc-entete button",
            ".dropdown-notifications button", ".dropdown-navbar-user button"]
            .map(s => document.querySelector(s).getBoundingClientRect());
        return zones[1].width >= 100 && zones.every((r, i) => r.width > 0 && r.height > 0 &&
            r.left >= (i ? zones[i-1].right : 0) && r.right <= innerWidth &&
            r.top >= barre.top && r.bottom <= barre.bottom);
    }""")
    page.click("#navbar-search")
    page.wait_for_selector(".awesomplete li")
    page.keyboard.press("Escape")
    page.click(".dropdown-notifications button")
    page.wait_for_selector(".notifications-list.show")
    page.click(".dropdown-notifications button")
    page.wait_for_selector(".notifications-list.show", state="hidden")


def controle(page, largeur, nom, selecteur):
    cible = page.locator(selecteur)
    cible.wait_for(state="visible")
    assert cible.count() == 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert cible.evaluate("""el => [el, ...el.querySelectorAll('span, a, b, small')].every(
        e => e.getBoundingClientRect().right <= innerWidth + 1 && e.scrollWidth <= e.clientWidth + 1)""")
    if SORTIE:
        page.screenshot(path=SORTIE / f"{nom}-{largeur}.png")


def parcours(page, largeur, prefixe=""):
    verifier_barre(page, largeur, prefixe + "accueil")
    page.evaluate("allerPage('/app/sales-order')")
    verifier_barre(page, largeur, prefixe + "commandes")
    page.evaluate("allerPage('/app/sales-order/CMD-DEMO-00000000001', 59999)")
    verifier_barre(page, largeur, prefixe + "formulaire")


def verifier_journee(page, largeur, prefixe=""):
    appels = page.evaluate("appels")
    texte = "💰 " + page.locator(BOUTON).get_attribute("aria-label")
    for froid in (False, True):
        if froid:
            page.click(".mj-modal .modal-header button")
            page.evaluate("temps += 60000")
            appels += 1
        assert page.evaluate("""froid => {
            const j = maJournee_ouvrir("2026-12-01");
            if (froid) {
                // Deux rendus avant la fin du fondu, seule la nouvelle zone doit se remplir.
                j.dialog.fondu = true;
                window.ancienneZone = j.$corps.find(".mj-en-main")[0];
                j.charger();
            }
            return !j.$corps.find(".mj-en-main")[0].isConnected;
        }""", froid)
        controle(page, largeur, prefixe + ("journee-froid" if froid else "journee"), ".mj-en-main button")
        if froid:
            assert page.evaluate("!ancienneZone.isConnected && !ancienneZone.hasChildNodes()")
        for action, jour in ((None, "2026-12-01"), ("[data-recharger]", "2026-12-01"),
                             ('[data-decaler="-1"]', "2026-11-30"), ('[data-decaler="1"]', "2026-12-01")):
            if action:
                page.click(action)
            assert page.locator("[data-jour]").input_value() == jour
            assert page.locator(".mj-en-main button").text_content() == texte
            assert page.evaluate("appels") == appels


def verifier(navigateur, largeur):
    mobile = largeur == 390
    page = navigateur.new_page(viewport={"width": largeur, "height": 844 if mobile else 660}, has_touch=mobile)
    page.set_default_timeout(3000)
    erreurs = []
    page.on("pageerror", lambda exc: erreurs.append(str(exc)))
    page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=PAGE)
               if route.request.resource_type == "document" else route.abort())
    page.goto("http://desk.invalid/app")
    page.add_style_tag(path=next((BENCH / "sites/assets/frappe/dist/css").glob("desk.bundle.*.css")))
    for script in ("jquery/dist/jquery.min.js", "bootstrap/dist/js/bootstrap.bundle.min.js",
                   "awesomplete/awesomplete.min.js"):
        page.add_script_tag(path=MODULES / script)
    page.add_script_tag(content=DOUBLURES)
    for script in ("microtemplate.js", "ui/toolbar/awesome_bar.js", "ui/notifications/notifications.js"):
        page.add_script_tag(path=FRAPPE / "js/frappe" / script)
    page.evaluate(BARRE, {
        "modele": (FRAPPE / "js/frappe/ui/toolbar/navbar.html").read_text(),
        "logo": "data:image/svg+xml;base64," + b64encode((FRAPPE / "images/frappe-favicon.svg").read_bytes()).decode(),
        "icones": "".join((FRAPPE / "icons" / pack / "icons.svg").read_text() for pack in ("espresso", "timeless")),
    })
    for script in ("ma_caisse.js", "ma_journee.js"):
        page.add_script_tag(path=APP / "public/js" / script)

    assert page.evaluate("$(document).trigger('app_ready'); appels") == 0
    parcours(page, largeur)
    assert page.evaluate("appels") == 1
    texte = page.locator(BOUTON).get_attribute("aria-label").replace("\u202f", " ")
    assert all(t in texte for t in ("635,000", "Chèques 3 = 2 190,500", "Traites 1 = 500,000")), texte
    toucher = page.tap if mobile else page.click
    toucher(BOUTON)
    controle(page, largeur, "detail", ".aw-mc-detail")
    detail = page.locator(".aw-mc-detail").inner_text()
    assert "Dernier comptage du 14/12/2026" in detail and "Fond gardé 25,000" in detail
    assert "15/12/2026 à 08:52 à Responsable" in detail
    page.click("[data-ouvrir-mc]")
    assert page.evaluate("destination") == "caisse-journaliere"
    assert page.evaluate("frappe.route_options") == {"voir_caisse": "Caisse de démonstration",
                                                     "du": "2026-12-15", "au": "2026-12-16"}

    verifier_journee(page, largeur)
    toucher(".mj-en-main button")
    controle(page, largeur, "journee-detail", ".aw-mc-detail")
    page.click("[data-ouvrir-mc]")
    assert page.locator(".modal").count() == 0

    page.evaluate("""frappe.session.user = frappe.boot.user.name = "Administrator";
        jeu = direction; allerPage("/app")""")
    parcours(page, largeur, "direction-")
    verifier_journee(page, largeur, "direction-")
    assert "2 caisses" in page.locator(".mj-en-main button").inner_text()
    page.click(".mj-modal .modal-header button")
    assert page.evaluate("appels") == 4
    toucher(BOUTON)
    page.locator("summary").first.click()
    controle(page, largeur, "direction", ".aw-mc-card[open]")
    assert "rien en main" in page.locator("summary").last.inner_text()
    assert "<inconnue>" in page.locator(".aw-mc-alerte").first.inner_text()
    assert page.locator("test, inconnue").count() == 0
    page.click(".aw-mc-card[open] [data-ouvrir-mc]")

    page.evaluate("jeu = {restreint:true, caisses:[vide], a_verifier:[]}; allerPage('/app', 60000)")
    etiquette = page.locator(BOUTON).get_attribute("aria-label")
    assert "rien en main" in etiquette and "040" not in etiquette and "Écart" not in etiquette
    toucher(BOUTON)
    controle(page, largeur, "ecart", ".aw-mc-detail")
    detail = page.locator(".aw-mc-detail").inner_text().replace("\u202f", " ")
    assert "Compté 0,000" in detail and "Dernier comptage du 16/12/2026" in detail
    assert "Écart −1 040,000 DT au comptage du 11/12/2026" in detail
    page.click("[data-ouvrir-mc]")
    page.evaluate("jeu.caisses = [{...vide, especes:12}]; allerPage('/app', 60000)")
    assert "Chèques" not in page.locator(BOUTON).get_attribute("aria-label")
    page.evaluate("panne = true; allerPage('/app', 60000); void maJournee_ouvrir()")
    page.wait_for_selector(".mj-bar")
    assert page.evaluate("appels") == 7
    assert page.locator(".aw-mc-btn, .aw-mc-entete").count() == 0
    page.click(".mj-modal .modal-header button")
    page.evaluate("""panne = false; frappe.boot.ma_caisse_visible = false;
        allerPage('/app', 60000); void maJournee_ouvrir()""")
    assert page.evaluate("appels") == 7
    assert page.locator(".aw-mc-btn, .aw-mc-entete").count() == 0
    page.click(".mj-modal .modal-header button")

    # Une réponse tardive de la direction ne doit pas suivre un changement de session.
    page.evaluate("""frappe.boot.ma_caisse_visible = true;
        $.ajax = () => new Promise(resolve => {appels++; window.fin = resolve;});
        allerPage('/app'); allerPage('/app/sales-order', 60000); void maJournee_ouvrir()""")
    page.wait_for_selector(".mj-bar")
    assert page.evaluate("appels") == 8
    page.evaluate("frappe.session.user = 'autre'; allerPage('/app'); fin({message: direction})")
    assert page.locator(".aw-mc-btn, .aw-mc-entete").count() == 0
    assert not erreurs, erreurs
    page.close()
    print(f"{largeur} px · barre, navigation, recherche, cloche, détail, journée (cache chaud et froid), droits, panne OK")


if __name__ == "__main__":
    if SORTIE:
        SORTIE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        for largeur in (390, 1024, 1440):
            verifier(browser, largeur)
        browser.close()
