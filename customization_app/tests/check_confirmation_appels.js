// Aperçu avant sauvegarde de Config Portail RDV, sans Desk ni réseau.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const source = path.join(__dirname, "../customize_erpnext/doctype/config_portail_rdv/config_portail_rdv.js");
const boutons = {};
const doc = {confirmation_premier_jours: "3", confirmation_second_jours: "2", confirmation_appels_jours: "1"};
let html;
const frappe = {
    ui: {form: {on(nom, actions) {
        assert.equal(nom, "Config Portail RDV");
        actions.refresh({doc, add_custom_button(titre, fn) { boutons[titre] = fn; }});
    }}},
    utils: {escape_html: String},
    async call({method, args}) {
        assert.equal(method, "customization_app.confirmation_entretien.apercu");
        assert.deepEqual({...args}, {premier: "3", second: "2", appels: "1", appels_actifs: doc.confirmation_appels_active});
        const actif = Boolean(args.appels_actifs);
        return {message: {appels_actifs: actif, appels: actif ? ["APPEL-1"] : [],
            sms: [{tache: "SMS-1", texte: "Confirmation"}], sautes: [], erreurs: 0, jour: "15/12/2026"}};
    },
    msgprint(r) { html = r.message; }
};

vm.runInNewContext(fs.readFileSync(source, "utf8"), {frappe, __: texte => texte});
(async () => {
    for (const active of [1, 0, 1]) {
        doc.confirmation_appels_active = active;
        await boutons["Aperçu des confirmations"]();
        assert.equal(html.includes("Appels du jour"), Boolean(active));
        assert.equal(html.includes("APPEL-1"), Boolean(active));
        assert.match(html, /SMS avec lien à 20 h · 1/);
        assert.match(html, /SMS-1/);
    }
    console.log("OK · Aperçu des appels avant sauvegarde et SMS conservé.");
})().catch(err => { console.error(err); process.exitCode = 1; });
