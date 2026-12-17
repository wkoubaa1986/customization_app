// Le lien ouvre le rapport sur la période choisie, même au premier chargement, sans lancer le comptage.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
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
