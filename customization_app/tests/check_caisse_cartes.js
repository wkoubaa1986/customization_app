// Hors site, avec le vrai dialogue de clôture et des réponses de caisse simulées.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const source = fs.readFileSync(require.resolve("../customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"), "utf8");
const ticket = { name: "ACC-PAY-2026-00123", caisse: "A", client: "<Client>", date: "2026-11-23",
  ticket: "001234", montant: 15.125 };
const etat = { caisse: "A", total_cheques: 30, total_traites: 10, total_autres_modes: 65.135,
  solde_theorique: 50, mode_validation: "double", total_cartes: 35.125, cartes: [ticket,
    { ...ticket, name: "PE2", ticket: "<script>", montant: 20 }] };
let dialogue, html, rapportHtml, affiche = false;
const wrapper = {
  html(valeur) { html = valeur; },
  find(selecteur) {
    return {
      show() { if (selecteur === ".rcj-etat-cache") affiche = true; },
      text() { return this; }, css() {}, hide() {}, on() {},
    };
  },
};
const fmt = m => Number(m).toFixed(3) + " DT";
const contexte = {
  __: (message, args) => message.replace(/\{(\d+)\}/g, (_, i) => args[i]),
  flt: Number, format_currency: fmt,
  $: id => ({
    val: () => id === "#rcj-employe" ? "A" : ticket.date,
    empty() { rapportHtml = ""; return this; },
    append(s) { rapportHtml += s; },
    html(s) { rapportHtml = s; },
  }),
  frappe: {
    pages: { "caisse-journaliere": {} }, boot: {}, datetime: { str_to_user: String },
    utils: { escape_html: s => String(s).replaceAll("<", "&lt;").replaceAll(">", "&gt;") },
    call({ method, callback }) {
      assert.equal(method, "customization_app.caisse_cloture.etat");
      callback({ message: etat });
    },
    ui: { Dialog: class {
      constructor({ fields }) {
        dialogue = this;
        this.fields_dict = { etat: { $wrapper: wrapper }, photo: { $wrapper: wrapper } };
        this.comptees = fields.find(f => f.fieldname === "comptees");
      }
      show() {}
      get_value() { return this.valeur; }
      set_df_property(...args) { assert.deepEqual(args, ["comptees", "read_only", 1]); }
    } },
  },
};
const rapport = vm.runInNewContext(source + "\nObject.create(RapportCaisseJournaliere.prototype)", contexte);
contexte.rcj_cloture(rapport);
assert.match(html, /rcj-etat-cache" style="display:none"[\s\S]*Cartes du jour/);
dialogue.comptees.onchange();
assert.equal(affiche, false);
dialogue.valeur = 0;
dialogue.comptees.onchange();
assert.equal(affiche, true);
assert.match(html, /<details><summary[^>]*><b>Cartes du jour<\/b> · 2 tickets · .*35.125 DT/);
assert.match(html, /Autres modes<\/td>\s*<td[^>]*>[^<]*30.010 DT/);
assert.doesNotMatch(html, /65.135 DT|<script>|<Client>|undefined/);
assert.match(html, /&lt;Client&gt;.*[\s\S]*Ticket n° 001234/);
assert.match(html, /payment-entry\/ACC-PAY-2026-00123/);
assert.match(html, /&lt;script&gt;/);
const modes = contexte.rcj_html_modes_cloture;
assert.match(modes({ ...etat, cartes: [ticket], total_cartes: 15.125 }, fmt), /1 ticket ·/);
assert.doesNotMatch(modes({ ...etat, cartes: [], total_cartes: 0 }, fmt), /<details>/);
const ancien = modes({ total_autres_modes: 42 }, fmt);
assert.doesNotMatch(ancien, /Cartes du jour/);
assert.match(ancien, /42.000 DT/);

rapport._data = { cartes: [ticket] };
rapport._render_employees();
assert.match(rapportHtml, /Cartes hors des commandes.*[\s\S]*Déjà en banque, rien dans le tiroir/);
assert.doesNotMatch(rapportHtml, /Aucune donnée/);
rapport._emp_block = () => "vente";
rapport._data.employees = [{ employe: "A", orders: [{ paiements_ailleurs: [ticket] }] }];
rapport._render_employees();
assert.equal(rapportHtml, "vente");
rapport._data.employees[0].employe = "B";
rapport._render_employees();
assert.match(rapportHtml, /Ticket n° 001234/);
