/** Vérifie les deux choix d’appareil dans les scripts livrés, sans navigateur ni site. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const lire = nom => fs.readFileSync(path.resolve(__dirname, "..", nom), "utf8");

const ecran = { window: {}, frappe: { utils: { escape_html: String } } };
vm.runInNewContext(lire("public/js/commande_technicien.js").replace(
    "window.commande_technicien =", "window.Commande = Commande; window.commande_technicien ="
), ecran);
const panier = Object.create(ecran.window.Commande.prototype);
const a = { ms: "E1", code: "A", unique: true }, b = { ms: "E2", code: "A" };
panier.panier = [{ item_code: "MO", qty: 1 }];
panier.appareils = {};
panier.ctx = { appareils: { MO: [a] } };
assert.match(panier.choix_appareils(), /selected>A .*E1/);
assert.equal(JSON.stringify(panier.appareils.MO), '[["E1","A"]]');
panier.appareils.MO[0] = null;
assert.doesNotMatch(panier.choix_appareils(), / selected/);
panier.appareils = {};
panier.ctx.appareils.MO = [{ ...a, unique: false }, b];
assert.doesNotMatch(panier.choix_appareils(), / selected/);
assert.equal(JSON.stringify(panier.appareils.MO), "[null]");
panier.appareils.MO[0] = ["E2", "A"];
assert.match(panier.choix_appareils(), /selected>A .*E2/);
panier.panier[0].qty = 2;
assert.equal(panier.choix_appareils().match(/<select /g).length, 2);
assert.equal(JSON.stringify(panier.appareils.MO), '[["E2","A"],null]');
panier.panier[0].qty = 3;
assert.match(panier.choix_appareils(), /Quantité à contrôler/);

const ui = JSON.parse(lire("fixtures/client_script.json")).find(d => d.name === "Liste Appelle Entretien UI").script;
new vm.Script(ui);
const liste = { lae_esc: String };
vm.runInNewContext(ui.slice(ui.indexOf("function lae_appareils("), ui.indexOf("function lae_carte(")), liste);
const r = { resume_appel: "Fait lui-même", custom_appareils_relance: '[["E1","A"],["E2","A"]]' };
const cases = () => [...liste.lae_confirmation(r, false).matchAll(/data-appareil='(\d+)' checked/g)].map(m => m[1]);
assert.deepEqual(cases(), ["0"]);
r.custom_appareils_confirmes = '[["E2","A"]]';
assert.deepEqual(cases(), ["1"]);
assert.match(liste.lae_confirmation(r, true), /checked disabled/);
r.custom_appareils_confirmes = r.custom_appareils_relance;
assert.deepEqual(cases(), ["0", "1"]);
r.resume_appel = "Rendez-vous pris";
assert.equal(liste.lae_confirmation(r, false), "");
const ancien = { "échéancier_dentretien": "E3", detail_articles: '{"A":"2026-03-01","B":"2025-01-01"}' };
assert.equal(JSON.stringify(liste.lae_appareils(ancien)), '[["E3","B"],["E3","A"]]');
