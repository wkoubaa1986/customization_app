"""Recette hors site du premier clic sur Espèces après une sélection dans le Link Frappe.

Depuis le dépôt, ../../env/bin/python -B customization_app/tests/check_caisse_dettes_ui.py
"""
from pathlib import Path

from playwright.sync_api import sync_playwright


APP = Path(__file__).resolve().parents[1]
DIST = APP.parents[1] / "frappe/frappe/public/dist"
CAISSE = APP / "customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"


def ouvrir(page):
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


if __name__ == "__main__":
    with sync_playwright() as pw:
        navigateur = pw.chromium.launch()
        verifier(navigateur, 1040, 690)
        verifier(navigateur, 390, 800)
        navigateur.close()
