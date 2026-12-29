// Dialogue de « Ma caisse » hors site, y compris les réponses arrivées dans le désordre.
const assert = require("node:assert/strict");
const vm = require("node:vm");
const page = require("node:fs").readFileSync(
  require.resolve("../customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"), "utf8");

const champs = new Map(), appels = [], retraits = [];
const $ = id => {
  if (!champs.has(id)) champs.set(id, {
    on(event, fn) { this[event] = fn; return this; },
    val(v) { if (v === undefined) return this.valeur; this.valeur = v; return this; },
    prop(k, v) { if (v === undefined) return this[k]; this[k] = v; return this; },
    remove() { retraits.push(...id.split(", ")); },
    text(v) { this.texte = v; return this; },
    html(v) { this.contenu = v; return this; },
    append(v) { this.contenu += v; },
    empty() { this.contenu = ""; },
    find: cible => $(cible), removeAttr() {}, filter() { return this; },
  });
  return champs.get(id);
};

let dial, verdict, periode;
const zone = $("liste"), action = $("action");
class Dialog {
  constructor(opts) {
    Object.assign(this, opts);
    this.fields_dict = { client: { $input: $("client") }, liste: { $wrapper: zone } };
    dial = this;
  }
  get_value(id) { return $(id).val(); }
  get_primary_btn() { return action; }
  show() {}
  hide() { this.ferme = true; }
}
const frappe = {
  boot: { ecran_simplifie: { sous_traitant: false } }, pages: { "caisse-journaliere": {} },
  model: { can_create: () => false, can_read: () => false }, user: { has_role: () => false },
  realtime: { on() {} }, datetime: { str_to_user: String, get_today: () => "2026-12-29" },
  ui: { Dialog }, utils: { escape_html: s => s.replaceAll("<", "&lt;") },
  call(o) { appels.push(o); return Promise.resolve({}); }, show_alert(o) { verdict = o.message; },
};
const rapport = vm.runInNewContext(page + "\nObject.create(RapportCaisseJournaliere.prototype)", {
  $, frappe, window: { innerWidth: 360 }, format_currency: n => n.toFixed(3) + " DT",
  __: (s, args) => s.replace(/\{(\d+)\}/g, (_, i) => args[i]),
});
rapport._brancher_caisses = () => {};
rapport._fetch = p => { periode = p; };
rapport._init_defaults();
rapport._bind();
assert(!retraits.includes("#rcj-btn-dettes"));
$("#rcj-btn-dettes").click();
assert(action.disabled);
const choisir = nom => { $("client").val(nom).input(); dial.fields[0].onchange(); return appels.pop(); };
const avant = choisir("A");
const dettes = [{ paiement: "P1", commande: "SO", date: "29/12", montant: 35, encaissable: true },
  { paiement: "P2", commande: "<test>", date: "28/12", montant: 10, encaissable: false, motif: "annulée" }];
choisir("B").callback({ message: { dettes } });
avant.callback({ message: { dettes: [] } });
assert.match(zone.contenu, /disabled/);
assert.match(zone.contenu, /&lt;test>/);
assert.doesNotMatch(zone.contenu, /<test>|Chèque/);
$('[data-dette="0"]').checked = true;
for (const v of ["", "-1", "35,001", "0", "1.8888", "NaN"]) {
  $(".rcj-recu").val(v).input();
  assert(action.disabled);
}
$(".rcj-recu").val("5,125").input();
assert.match($(".rcj-verdict").texte, /29.875/);
$(".rcj-recu").val("35").input();
assert(!action.disabled);
dial.primary_action({client: "A"});
assert.equal(appels.length, 0);
dial.primary_action({client: "B"});
dial.primary_action({client: "B"});
assert.equal(appels.length, 1);
const appel = appels.pop();
assert.equal(appel.method, "customization_app.caisse_encaissement_dettes.encaisser");
assert.deepEqual({...appel.args}, {client: "B", montant: 35, mode: "Espèces", dettes: '["P1"]', soumettre: 1, technicien: 1});
appel.error();
assert(action.disabled && !verdict);
appels.pop().callback({ message: { dettes } });
$(".rcj-recu").val("35").input();
dial.primary_action({client: "B"});
appels.pop().callback({message: {valide: true, jour: "2026-12-29", caisse: "Moi", name: "ENC", total_paiements: 35}});
assert(dial.ferme);
assert.match(verdict, /35.000/);
assert.deepEqual({...periode}, {du: "2026-12-29", au: "2026-12-29", caisse: "Moi"});
frappe.boot.sous_traitant = {};
rapport._init_defaults();
assert(retraits.includes("#rcj-btn-dettes"));
