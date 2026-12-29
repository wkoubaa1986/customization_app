"""Recette hors site du premier clic sur Espèces après une sélection dans le Link Frappe.

Depuis le dépôt, ../../env/bin/python -B customization_app/tests/check_caisse_dettes_ui.py
"""
from pathlib import Path

from playwright.sync_api import sync_playwright


APP = Path(__file__).resolve().parents[1]
DIST = APP.parents[1] / "frappe/frappe/public/dist"
CAISSE = APP / "customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"


def ouvrir(page, technicien=False):
    page.route("**/*", lambda route: route.abort())
    page.route("**/file_uploader.bundle.js", lambda route: route.fulfill(
        path=next(DIST.glob("js/file_uploader.bundle.*.js"))))
    page.route("**/assets/frappe/css/fonts/**", lambda route: route.fulfill(
        path=DIST.parent / "css/fonts" / route.request.url.split("/fonts/")[1].split("?")[0]))
    url = "http://caisse.test/app/caisse-journaliere"
    page.route(url, lambda route: route.fulfill(
        body='<!doctype html><html data-theme="light"><body></body></html>', content_type="text/html"))
    page.goto(url)
    page.add_style_tag(path=next(DIST.glob("css/desk.bundle.*.css")))
    page.evaluate("""() => {
        window.app = true;
        window.frappe = {_messages: {}, boot: {
            lang: "fr", sysdefaults: {currency: "TND", date_format: "dd-mm-yyyy"},
            user: {name: "Test", defaults: {}, roles: [], last_selected_values: {}},
            docs: [], assets_json: {}, versions: {}, currencies: {}, link_title_doctypes: ["Customer"],
            time_zone: {system: "UTC", user: "UTC"}
        }};
    }""")
    for nom in ("libs", "desk", "list", "form", "controls"):
        script = next(DIST.glob(f"js/{nom}.bundle.*.js")).read_text()
        page.add_script_tag(content=script + "\n;frappe.start_app=()=>{};")
    page.evaluate("""() => {
        frappe.get_route = () => ["caisse-journaliere"];
        frappe.pages = {"caisse-journaliere": {}};
        frappe.session.user = "Test";
        frappe.user_roles = [];
        frappe.sys_defaults = frappe.boot.sysdefaults;
        frappe.user_defaults = {};
        Object.assign(frappe.boot.user, {can_select: [], can_read: [], can_create: [], can_write: []});
        frappe.ui.keys.setup();
        window.format_currency = v => v.toFixed(3) + " DT";
        frappe.datetime.str_to_user = String;
        window.validations = [];
        window.chargements = [];
        frappe.xcall = async (method, args) => {
            if (method !== "frappe.client.validate_link") throw Error(method);
            validations.push(args.docname);
            return {name: args.docname};
        };
        frappe.call = ({method, args, callback}) => {
            if (method.endsWith(".banques")) return callback({message: ["BIAT"]});
            if (method.endsWith(".search_link")) return callback({message: [
                {value: "C-1", label: "Client Alpha"}, {value: "C-2", label: "Client Beta"}
            ]});
            if (!method.endsWith(".dettes_client")) throw Error(method);
            chargements.push(args.client);
            const n = args.client === "C-1" ? 8 : 1;
            const dettes = Array.from({length: n}, (_, i) => ({
                paiement: args.client + "-" + i, montant: 10, date: "2026-12-01",
            }));
            callback({message: {dettes, total: n * 10, banques: ["BIAT"]}});
        };
    }""")
    page.add_script_tag(path=CAISSE)
    if technicien:
        page.evaluate("""() => {
            frappe.boot.ecran_simplifie = {sous_traitant: false};
            frappe.realtime = {on() {}};
            frappe.datetime.get_today = () => "2026-12-29";
            frappe.user_roles = ["Sales User", "Technicien"];
            frappe.show_alert = m => window.verdict = m.message;
            $("body").append('<button id="rcj-btn-dettes"></button><button id="rcj-btn-impayes"></button>');
            window.rapport = Object.create(RapportCaisseJournaliere.prototype);
            rapport._brancher_caisses = () => {};
            rapport._fetch = periode => window.actualise = periode;
            rapport._init_defaults();
            rapport._bind();
        }""")
        assert not page.locator("#rcj-btn-impayes").count()
        page.get_by_text("Encaisser une dette en espèces", exact=True).click()
    else:
        page.evaluate("rcj_encaissement_dettes()")
    page.wait_for_function("!!window.cur_dialog")


def verifier(navigateur, largeur, hauteur):
    page = navigateur.new_page(viewport={"width": largeur, "height": hauteur}, locale="fr-FR")
    page.set_default_timeout(4000)
    erreurs = []
    page.on("pageerror", lambda erreur: erreurs.append(str(erreur)))
    ouvrir(page)
    client = page.locator(".modal input[data-fieldname=client]")
    mode = page.locator(".rcj-p-mode")
    montant = page.locator(".rcj-p-montant")
    for i, nom in enumerate(("Alpha", "Beta"), 1):
        client.fill(nom)
        page.locator(".awesomplete [role=option]").filter(has_text=nom).click()
        page.locator(f'.rcj-dette[data-pe="C-{i}-0"]').wait_for()
        assert client.evaluate("el => el === document.activeElement")
        assert montant.input_value() == ("80" if i == 1 else "10")
        page.evaluate("""() => {
            window.menu = document.querySelector(".rcj-p-mode");
            window.fenetre = menu.closest(".modal");
            fenetre.scrollTop = fenetre.scrollHeight;
            window.positionAvant = fenetre.scrollTop;
        }""")
        mode.click()
        page.keyboard.press("Escape")
        attendus = ["C-1", "C-2"][:i]
        assert page.evaluate("validations") == attendus, (page.evaluate("validations"), erreurs)
        assert page.evaluate("chargements") == attendus, page.evaluate("chargements")
        assert page.evaluate("menu.isConnected && document.activeElement === menu")
        assert page.evaluate("fenetre.scrollTop === positionAvant")
        mode.press("ArrowDown")
        assert mode.input_value() == "Chèque"
        montant.fill("5.125")
        mode.select_option(label="Traite bancaire")
        assert montant.input_value() == "5.125"
        assert page.locator(".rcj-p-echeance").is_visible()
        assert page.evaluate("chargements") == attendus
    assert not erreurs, erreurs
    page.close()
    print(f"{largeur}px OK · deux clients, une validation et un chargement par client")


def verifier_technicien(navigateur):
    page = navigateur.new_page(viewport={"width": 360, "height": 720}, locale="fr-FR", has_touch=True)
    page.set_default_timeout(4000)
    erreurs = []
    page.on("pageerror", lambda erreur: erreurs.append(str(erreur)))
    ouvrir(page, technicien=True)
    page.evaluate("""() => {
        const appel = frappe.call;
        window.envois = [];
        frappe.call = opts => {
            if (opts.method.endsWith(".dettes_client")) {
                if (opts.args.client === "C-1") { window.premier = opts; return; }
                return opts.callback({message: {dettes: [
                    {paiement:"PE1", commande:"FACT-1", date:"2026-12-01", montant:35, encaissable:true},
                    {paiement:"PE2", commande:"FACT-2", date:"2026-12-02", montant:25, encaissable:true},
                    {paiement:"PE3", commande:"<b>test</b>", date:"2026-12-03", montant:7,
                     motif:"facture annulée", encaissable:false},
                ]}});
            }
            if (!opts.method.endsWith(".encaisser")) return appel(opts);
            envois.push(opts.args);
            window.requete = opts;
        };
    }""")
    client = page.locator(".modal input[data-fieldname=client]")
    for nom in ("Alpha", "Beta"):
        client.fill(nom)
        page.locator(".awesomplete [role=option]").filter(has_text=nom).tap()
    recu = page.locator(".rcj-recu")
    recu.wait_for()
    page.evaluate("premier.callback({message:{dettes:[]}})")
    assert not page.locator(".rcj-p-mode").count()
    assert page.locator('[data-dette="2"]').is_disabled()
    assert page.get_by_text("<b>test</b>").count() == 1
    assert page.evaluate("document.querySelector('.modal').scrollWidth <= innerWidth")
    page.locator('[data-dette="1"]').uncheck()
    valider = page.locator(".modal-footer .btn-primary:visible")
    for invalide in ("0", "35,001", "4,7892", "-5"):
        recu.fill(invalide)
        assert valider.is_disabled()
    recu.fill("12,250")
    assert "22.750" in page.locator(".rcj-verdict").inner_text()
    recu.fill("35")
    assert "soldée" in page.locator(".rcj-verdict").inner_text()
    valider.tap()
    assert valider.is_disabled()
    assert page.evaluate("envois") == [dict(client="C-2", mode="Espèces", montant=35, dettes='["PE1"]',
                                           technicien=1, soumettre=1)]
    page.evaluate("requete.error()")
    assert not recu.input_value() and valider.is_disabled()
    recu.fill("60")
    valider.tap()
    page.evaluate("""requete.callback({message:{valide:true, name:"ENC-1", total_paiements:60,
                     caisse:"Technicien", jour:"2026-12-29"}})""")
    assert "60.000" in page.evaluate("verdict")
    assert page.evaluate("actualise") == dict(caisse="Technicien", du="2026-12-29", au="2026-12-29")
    assert not erreurs, erreurs
    page.close()
    print("360px OK · technicien, saisie, refus, actualisation de sa caisse")


if __name__ == "__main__":
    with sync_playwright() as pw:
        navigateur = pw.chromium.launch()
        verifier(navigateur, 1040, 690)
        verifier(navigateur, 390, 800)
        verifier_technicien(navigateur)
        navigateur.close()
