// Lancé par check_prospection.py. Desk en mémoire, vrai service Python sur les deux flux de Node.
const assert = require("node:assert/strict");
const readline = require("node:readline");
const domino = require("../../../raven/node_modules/@mixmark-io/domino");
const entrees = readline.createInterface({input: process.stdin})[Symbol.asyncIterator]();
const lire = async () => JSON.parse((await entrees.next()).value);
const w = global.window = domino.createWindow('<!doctype html><main><div class="layout-main-section"></div></main>');
global.document = w.document;
global.$ = require("../../../frappe/node_modules/jquery");
const el = s => document.querySelector(s);
const valeur = (nom, v) => { el(`[name="${nom}"]`).value = v; };

// Les quelques propriétés du navigateur absentes de Domino.
Object.defineProperty(w.HTMLElement.prototype, "dataset", {get() {
	return new Proxy({}, {get: (_, k) => this.getAttribute("data-" + k)});
}});
Object.defineProperty(w.HTMLSelectElement.prototype, "value", {
	get() { return this.choix ?? this.querySelector("option").value; },
	set(v) { this.choix = v; }
});
w.HTMLElement.prototype.scrollIntoView = () => {};
w.HTMLElement.prototype.focus = () => {};
w.NodeList.prototype.forEach = Array.prototype.forEach;
global.FileReader = class {
	readAsDataURL(f) { this.result = "data:;base64," + f; this.onload(); }
};
const frappe = global.frappe = w.frappe = {
	pages: {prospection: {}}, templates: {}, user_roles: ["Responsable B2B"],
	ui: {make_app_page() {}, form: {on() {}}},
	utils: {escape_html: v => $("<span>").text(v).html().replace(/"/g, "&quot;")},
	datetime: {get_today: () => "2026-12-12"},
	render_template: name => frappe.templates[name],
	set_route: (nom, opts) => { frappe.route_options = opts; },
	show_alert() {},
	msgprint: msg => { throw new Error(msg); },
	call: async ({method, args}) => {
		const donnees = Object.fromEntries(Object.entries(args).map(([k, v]) =>
			[k, typeof v === "object" ? JSON.stringify(v) : v]));
		console.log(JSON.stringify([method.split(".").pop(), donnees]));
		return {message: await lire()};
	}
};

(async () => {
	const {template, fichier} = await lire();
	new Function("frappe", template)(frappe);
	require("../public/js/carte_appel.js");
	require("../public/js/prospection.js");
	require("../customize_erpnext/page/prospection/prospection.js");
	const wrapper = el("main"), page = frappe.pages.prospection;
	page.on_page_load(wrapper);
	const vue = wrapper.prospection;
	const attendre = async s => {
		for (let i=0; i<100 && !el(s); i++) await new Promise(resolve => setTimeout(resolve, 10));
		assert.ok(el(s), s);
	};
	w.aw_prospection.preparer(["C"]);
	page.on_page_show(wrapper);
	await attendre(".pr-fiches input");
	assert.ok(el(".pr-fiches input").checked);
	valeur("employe", "E");
	vue.ajouter();
	valeur("nom", "Exemple");
	valeur("telephone", "99000000");
	el('[name="fichier"]').files = [fichier];
	await vue.apercu();
	assert.match(el(".pr-error").textContent, /ligne 3/);
	vue.modifier();
	await vue.apercu();
	await vue.creer();
	await attendre(".lae-card");
	assert.equal(el("a.lae-tel").getAttribute("href"), "tel:71000000");
	const choisir = titre => Array.from(document.querySelectorAll(".lae-choix-btn")).find(b => b.textContent === titre).click();
	choisir("Oui");
	choisir("À rappeler");
	assert.equal(el(".pr-rappel").hidden, false);
	valeur("rappel", "2026-12-15");
	choisir("Filtres");
	choisir("Entretien");
	valeur("ca", "125,15");
	valeur("note", "<b>Essai</b>");
	await vue.noter();
	assert.equal(el(".lae-nom").textContent, "Exemple");
	choisir("Ne répond pas");
	await vue.noter();
	assert.ok(el('a[href="tel:45000000"]'));
	choisir("Faux numéro");
	await vue.noter();
	assert.match(el('[name="rapport"]').value, /125,150 DT/);
	valeur("rapport", "Bilan modifié");
	await vue.cloturer();
	assert.match(el(".pr-note").textContent, /Bilan modifié/);
	assert.ok(!el('[data-pr="noter"]'));
	await vue.accueil();
	await vue.preparer();
	valeur("type", "rappel");
	vue.filtrer();
	assert.equal(document.querySelectorAll(".pr-fiches input").length, 1);
	process.exit(0);
})().catch(err => { console.error(err); process.exit(1); });
