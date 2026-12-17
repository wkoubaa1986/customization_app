// Le lien ouvre le rapport sur la période choisie, même au premier chargement, sans lancer le comptage.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

// L’en-tête et Ma journée partagent le résumé. Seul le détail explique les écarts.
const script = fs.readFileSync(require.resolve("../public/js/ma_caisse.js"), "utf8");
const contexte = {
    window: {}, document: {}, $: () => ({ one() {} }),
    frappe: { utils: { escape_html: s => s } },
};
vm.runInNewContext(script.replace("window.aw_ma_caisse = {", "window.aw_ma_caisse = { modes, detail,"), contexte);
const { modes, detail } = contexte.window.aw_ma_caisse;
const vide = {
    caisse: "A", du: "2026-12-16", au: "2026-12-16", comptage: "2026-12-16", compte: 0,
    especes: 0, cheques: { nb: 0 }, traites: { nb: 0 }, ecarts: [{ date: "2026-12-11", montant: -1040 }],
};
assert.match(modes([vide]), /rien en main/);
assert.doesNotMatch(modes([vide]), /040|Écart/);
const individuel = detail(vide, 0, true).replaceAll("\u202f", " ");
assert.match(individuel, /Dernier comptage du 16\/12\/2026/);
assert.match(individuel, /Compté 0,000 DT/);
assert.match(individuel, /Écart −1 040,000 DT au comptage du 11\/12\/2026/);
assert.doesNotMatch(individuel, /Reçu|NaN/);
const pleine = { ...vide, comptage: "2026-12-15", compte: null, collecte_le: "2026-12-16 08:52",
    fond: 55, recu: 11, depenses: 2, especes: 64, ecarts: [{ date: "2026-12-15", montant: 5 }] };
const direction = detail(pleine, 1, false);
assert.match(direction, /Fond gardé 55,000 DT · Reçu 11,000 DT · dépenses 2,000 DT/);
assert.match(direction, /Écart \+5,000 DT au comptage du 15\/12\/2026/);
assert.doesNotMatch(direction.split("</summary>")[0], /Écart/);
assert.match(modes([vide, pleine]), /64,000 DT/);
assert.doesNotMatch(detail({ ...pleine, tiroir: true }, 0, false), /Écart|Fond gardé/);

const chemin = require.resolve("../customize_erpnext/page/caisse_journaliere/caisse_journaliere.js");
const source = fs.readFileSync(chemin, "utf8");
const page = source.slice(0, source.indexOf("\n}", source.indexOf("class RapportCaisseJournaliere")) + 2);
const valeurs = {};
const appels = [];
const frappe = {
    pages: { "caisse-journaliere": {} },
    call: async options => { appels.push(options); return { message: {} }; },
};
const $ = cle => ({ val: valeur => valeur ? valeurs[cle] = valeur : valeurs[cle] });
const rapport = vm.runInNewContext(page + "\nObject.create(RapportCaisseJournaliere.prototype)", { frappe, $ });
Object.assign(rapport, {
    _loading() {}, _peupler_filtre_employe() {}, _render() {}, _afficher_cloture() {}, _afficher_collecte() {},
});
for (const caisse of ["A", "B"]) {
    rapport._choix = ["X", "Y"];
    rapport._charge_une_fois = caisse === "B";
    frappe.route_options = { voir_caisse: caisse, du: "2026-12-10", au: "2026-12-16" };
    assert.equal(rapport._depuis_rappel(), true);
    assert.equal(rapport._depuis_rappel(), false);
    assert.equal(rapport._choix, null);
    const appel = appels.pop();
    assert.equal(appel.method, "customization_app.rapport_caisse_journaliere.get_data");
    assert.deepEqual({ ...appel.args }, { employe: caisse, d1: "2026-12-10", d2: "2026-12-16" });
}
