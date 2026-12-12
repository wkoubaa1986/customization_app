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
	get() { return this.choix ?? this.querySelector("option")?.getAttribute("value") ?? ""; },
	set(v) { this.choix = v; }
});
$.valHooks.select.get = select => select.value;
w.HTMLElement.prototype.scrollIntoView = () => {};
w.HTMLElement.prototype.focus = () => {};
w.NodeList.prototype.forEach = Array.prototype.forEach;
global.FileReader = class {
	readAsDataURL(f) { this.result = "data:;base64," + f; this.onload(); }
};
const frappe = global.frappe = w.frappe = {
	pages: {prospection: {}, "clients-b2b": {}}, templates: {}, user_roles: ["Responsable B2B"],
	user: {has_role: role => frappe.user_roles.includes(role)},
	ui: {make_app_page() {}, form: {on() {}}},
	utils: {escape_html: v => $("<span>").text(v).html().replace(/"/g, "&quot;")},
	datetime: {get_today: () => "2026-12-12"},
	set_route: (nom, opts) => { frappe.route_options = opts; },
	show_alert() {},
	msgprint: msg => { throw new Error(msg); },
	call: async ({method, args}) => {
		if (method === "customization_app.clients_b2b.tableau") {
			return {message: {lignes: [{client: "C", nom: "Fictif"}, {client: "D", nom: "Autre"}]}};
		}
		if (["clients_b2b.badges_paiement", "relances_pro.etat", "relances_pro.demandes"]
			.includes(method.replace("customization_app.", ""))) return {message: {}};
		const donnees = Object.fromEntries(Object.entries(args).map(([k, v]) =>
			[k, typeof v === "object" ? JSON.stringify(v) : v]));
		console.log(JSON.stringify([method.split(".").pop(), donnees]));
		return {message: await lire()};
	}
};

(async () => {
	const {template, fichier, longue} = await lire();
	require("../../../frappe/frappe/public/js/frappe/microtemplate.js");
	new Function("frappe", template)(frappe);
	require("../public/js/carte_appel.js");
	require("../public/js/prospection.js");
	require("../customize_erpnext/page/clients_b2b/clients_b2b.js");
	require("../customize_erpnext/page/prospection/prospection.js");
	const wrapper = el("main"), page = frappe.pages.prospection;
	const attendre = async s => {
		for (let i=0; i<100 && !el(s); i++) await new Promise(resolve => setTimeout(resolve, 10));
		assert.ok(el(s), s);
	};
	frappe.pages["clients-b2b"].on_page_load(wrapper);
	await attendre(".b2b-coche");
	const bouton = el("#b2b-panel-activite #b2b-prospection");
	assert.ok(bouton.disabled);
	const cocher = (client, etat) => $(`.b2b-coche[data-client="${client}"]`).prop("checked", etat).trigger("change");
	cocher("C", true);
	cocher("D", true);
	assert.match(bouton.textContent, /Prospection \(2\)/);
	cocher("D", false);
	cocher("C", false);
	assert.ok(bouton.disabled);
	cocher("C", true);
	assert.ok(el(".rep-prospection").disabled);
	bouton.click();
	page.on_page_load(wrapper);
	const vue = wrapper.prospection;
	page.on_page_show(wrapper);
	await attendre(".pr-fiches input");
	assert.ok(el(".pr-fiches input").checked);
	assert.equal(vue.selection.size, 1);
	const duree = () => el('[name="duree"]');
	const apercu = () => el(".pr-apercu").textContent;
	assert.equal(duree().value, "");
	valeur("employe", "E");
	el('[name="fichier"]').files = [];
	await vue.apercu();
	assert.equal(duree().value, "15");
	assert.match(apercu(), /1 appel retenu · durée estimée 15 min/);
	duree().value = "75";
	duree().dispatchEvent(new w.Event("input"));
	vue.modifier();
	assert.equal(duree().value, "75");
	vue.ajouter();
	valeur("nom", "Exemple");
	valeur("telephone", "99000000");
	valeur("email", "invalide");
	valeur("groupe_liste", "Pro");
	valeur("groupe", "Industriel");
	el('[name="fichier"]').files = [fichier];
	await vue.apercu();
	assert.equal(duree().value, "75");
	assert.match(apercu(), /3 appels retenus · durée estimée 30 min/);
	assert.match(apercu(), /environ 4 min par appel/);
	assert.match(el(".pr-error").textContent, /ligne 3/);
	assert.match(el(".pr-apercu").textContent, /E-mail invalide ignoré/);
	assert.match(el(".pr-apercu").textContent, /info@example.org/);
	assert.match(apercu(), /Nouveau prospect · Industriel/);
	assert.match(apercu(), /Nouveau prospect · Atelier/);
	vue.modifier();
	valeur("groupe", "");
	await vue.apercu();
	assert.match(apercu(), /Nouveau prospect · Pro/);
	assert.equal(duree().value, "75");
	await vue.creer();
	await attendre(".lae-card");
	assert.equal(el("a.lae-tel").getAttribute("href"), "tel:71000000");
	assert.match(el(".lae-lab").textContent, /Client · Pro/);
	assert.ok(!el('[data-groupe="groupe"]'));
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
	assert.doesNotMatch(el(".lae-card").textContent, /invalide/);
	const actif = () => el('[data-groupe="groupe"] .on');
	assert.equal(actif().textContent, "Pro");
	choisir("Ne répond pas");
	assert.ok(el(".pr-qualification").hidden);
	await vue.noter();
	assert.deepEqual(Array.from(document.querySelectorAll("a.lae-tel"), a => a.getAttribute("href")),
		["tel:45000000", "tel:99000001", "tel:31000000"]);
	assert.equal(el(".lae-nom").textContent, "Contact Test");
	for (const texte of ["Entreprise", "Rue <test>", "info@example.org"]) {
		assert.ok(el(".lae-card").textContent.includes(texte));
	}
	choisir("Oui");
	assert.equal(actif().textContent, "Atelier");
	assert.equal(actif().getAttribute("aria-pressed"), "true");
	choisir("Atelier");
	await assert.rejects(vue.noter(), /groupe du prospect/);
	choisir("Industriel");
	choisir("À rappeler");
	choisir("Machines industrielles");
	await vue.noter();
	assert.match(el(".pr-bilan").textContent, /\n2 Pro · 1 Industriel/);
	assert.match(el('[name="rapport"]').value, /125,150 DT/);
	assert.match(el('[name="rapport"]').value, /2 Pro · 1 Industriel/);
	valeur("rapport", "Bilan modifié");
	await vue.cloturer();
	assert.match(el(".pr-note").textContent, /Bilan modifié/);
	assert.ok(!el('[data-pr="noter"]'));
	await vue.accueil();
	await vue.preparer();
	assert.doesNotMatch(el(".pr-groupe").textContent, /Industriel/);
	valeur("type", "lead");
	vue.filtrer();
	assert.equal(el(".pr-groupe").hidden, false);
	assert.match(el(".pr-groupe").textContent, /Industriel/);
	valeur("filtre_groupe", "Industriel");
	vue.filtrer();
	assert.equal(vue.visibles.length, 1);
	assert.equal(vue.visibles[0].nom, "Contact Test");
	valeur("type", "lead_rappel");
	vue.filtrer();
	assert.equal(vue.visibles.length, 1);
	valeur("filtre_groupe", "Pro");
	vue.filtrer();
	assert.equal(vue.visibles.length, 0);
	valeur("type", "rappel");
	vue.filtrer();
	assert.equal(document.querySelectorAll(".pr-fiches input").length, 1);
	assert.equal(duree().value, "");
	valeur("employe", "E");
	el('[name="fichier"]').files = [];
	vue.ajouter();
	valeur("nom", "Sans numéro");
	await vue.apercu();
	assert.match(apercu(), /Aucun appel retenu/);
	assert.equal(duree().value, "");
	assert.ok(!el('[data-pr="creer"]'));
	vue.modifier();
	el('[data-pr="retirer"]').click();
	el('[name="fichier"]').files = [longue];
	await vue.apercu();
	assert.equal(duree().value, "240");
	assert.match(apercu(), /57 appels retenus · durée estimée 4 h/);
	assert.doesNotMatch(apercu(), /Liste longue/);
	vue.modifier();
	assert.equal(duree().value, "");
	vue.cocher();
	await vue.apercu();
	assert.equal(duree().value, "255");
	assert.match(apercu(), /58 appels retenus · durée estimée 4 h 15/);
	assert.match(apercu(), /Liste longue/);
	assert.ok(!el('[data-pr="creer"]').disabled);
	duree().value = "";
	duree().dispatchEvent(new w.Event("input"));
	await vue.creer();
	assert.equal(vue.d.bilan.total, 58);
	process.exit(0);
})().catch(err => { console.error(err); process.exit(1); });
