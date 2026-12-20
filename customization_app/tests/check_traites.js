// Node, sans site. Le DOM de test et jQuery sont déjà présents dans le bench DEV.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const domino = require(require.resolve("@mixmark-io/domino", {paths: [path.resolve(__dirname, "../../../raven")]}));
const window = domino.createWindow("<!doctype html><body></body>", "http://localhost/");
const $ = require("../../../frappe/node_modules/jquery")(window);
// Domino ne simule ni la sélection native du navigateur ni le défilement.
$.valHooks.select = {
  get: el => el.choix ?? el.querySelector("option")?.value,
  set: (el, valeur) => (el.choix = valeur),
};
window.HTMLElement.prototype.scrollIntoView = () => {};
Object.defineProperty(window.HTMLElement.prototype, "dataset", {get() { return {i: this.getAttribute("data-i")}; }});

let dialogue, dernier, alerte, attente;
const formulaires = {}, stockage = new Map(), appels = [];
class Dialog {
  constructor(options) {
    Object.assign(this, options);
    this.$wrapper = $("<section>").appendTo("body");
    this.fields_dict = {};
    for (const f of this.fields) this.fields_dict[f.fieldname] = {$wrapper: $("<div>").appendTo(this.$wrapper)};
    this.principal = $("<button>").appendTo(this.$wrapper);
  }
  get_primary_btn() { return this.principal; }
  show() { dialogue = this; }
  hide() { this.onhide?.(); this.$wrapper.remove(); }
}
const traites = ["A", "A", "A", "B", "A", "A"].map((fournisseur, i) => ({
  banque: i === 5 ? "BIAT" : "Zitouna",
  fournisseur, ordre: "O" + i, etat: i === 4 ? "retirer" : i === 3 ? "depense" : "annuler",
  montant: 50 + i, echeance: "2027-01-15", numero: "00010" + i, creation: "2026-12-01",
}));
function call({method, args, callback}) {
  const action = method.split(".").pop();
  appels.push(action);
  if (action === "banques") return callback({message: []});
  if (action === "factures_a_payer") return Promise.resolve({message: {traites}});
  const source = JSON.parse(args.source);
  if (action === "preparer") {
    const client = source.type.startsWith("Sales");
    return callback({message: {
      tire: "A & <b>Essai</b>", banque: client ? "Banque" : source.banque ||
        traites.find(t => t.ordre === source.ordres[0]).banque, creation: "2026-12-05", max_pages: 24,
      beneficiaire: "Ordre", client: client ? "C" : null, peut_retenir: true,
      lignes: client ? [{montant: 100.001, echeance: "2027-01-01"}]
        : (source.ordres || []).map(n => traites.find(t => t.ordre === n)),
    }});
  }
  if (action === "retenir") {
    assert.equal(args.client, "C");
    return callback({message: true});
  }
  if (action === "retenir_compte") {
    assert.equal(args.banque, "BIAT");
    assert.equal(args.agence, "Agence A");
    return callback({message: true});
  }
  assert.equal(action, "imprimer");
  dernier = JSON.parse(args.donnees);
  const message = {pdf: btoa("%PDF-test"), hauteur_mm: 155, apercus: dernier.lignes.map((_, i) => btoa("page" + i))};
  if (attente) attente = () => callback({message});
  else callback({message});
}
const frappe = {
  user_roles: ["Sales User"], pages: {"caisse-journaliere": {}}, call,
  utils: {escape_html: String}, datetime: {add_months: () => "2027-02-01T00:00:00Z"},
  ui: {Dialog, form: {on(type, fonctions) { formulaires[type] = fonctions; }}},
  show_alert() {}, msgprint(t) { alerte = t; },
};
const env = vm.createContext({window, $, frappe, atob, URL, Blob, format_currency: String, flt: Number, cint: Number,
  localStorage: {getItem: k => stockage.get(k), setItem: (k, v) => stockage.set(k, v)},
  __: (t, a) => t.replace(/\{(\d+)\}/g, (_, i) => a[i]),
});
for (const fichier of ["public/js/traites.js", "customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname, "..", fichier), "utf8"), env);
}
env.rcj_guider_bouton = () => () => {};
const trouver = selecteur => dialogue.$wrapper.find(selecteur);
function client(type) {
  let bouton;
  formulaires[type].refresh({doc: {name: "TEST", currency: "TND", customer: "C"}, is_new: () => false,
    is_dirty: () => false, remove_custom_button() {}, add_custom_button(titre, action) { bouton = action; }});
  return bouton;
}

async function verifier() {
  frappe.user_roles = [];
  assert.equal(client("Sales Order"), undefined);
  frappe.user_roles = ["Sales User"];
  for (const type of ["Sales Order", "Sales Invoice"]) {
    client(type)();
    assert.equal(trouver('[data-champ="tire"]').val(), "A & <b>Essai</b>");
    assert.equal(trouver(".aw-parties b").length, 0);
    trouver('[data-champ="rib"]').val("99001000000000000165").trigger("input");
    trouver('.aw-echeances input[type=number]').val("60").trigger("input");
    trouver(".aw-ajout").trigger("click");
    trouver('[data-champ="x"]').val("-1.5").trigger("input");
    const scan = trouver(".aw-scan");
    Object.defineProperty(scan[0], "files", {value: [new Blob(["local"], {type: "image/png"})]});
    scan.trigger("change");
    assert.match(trouver(".aw-fond").attr("src"), /^blob:/);
    dialogue.primary_action();
    assert.equal(dernier.lignes.length, 2);
    assert.equal(dernier.lignes[1].montant, 40.001);
    assert.equal(dernier.lignes[1].echeance, "2027-02-01");
    assert.equal(trouver(".aw-select option").length, 2);
    trouver(".aw-select").val("1").trigger("change");
    assert.equal(trouver(".aw-page").attr("src"), "data:image/png;base64," + btoa("page1"));
    assert.match(trouver(".aw-pdf").attr("href"), /^blob:/);
    assert.deepEqual([...stockage.values()], ['{"x":"-1.5","y":"0"}']);
    assert.equal(dernier.fond, undefined);
    trouver(".aw-retirer").last().trigger("click");
    assert.equal(trouver(".aw-pdf").attr("href"), undefined);
    attente = true;
    dialogue.primary_action();
    trouver('[data-champ="banque"]').val("Autre").trigger("input");
    attente();
    attente = false;
    assert.equal(trouver(".aw-pdf").attr("href"), undefined);
    assert.equal(appels.at(-1), "imprimer");
    trouver(".aw-retenir").trigger("click");
    assert.equal(appels.at(-1), "retenir");
    dialogue.hide();
  }

  env.rcj_reglement_fournisseur("A", [{nom: "PI", reste: 120}]);
  const payer = dialogue;
  assert.equal(trouver(".rcj-imprimer-traites").length, 0);
  trouver(".rcj-r-mode").val("Traite bancaire").trigger("change");
  trouver(".rcj-imprimer-traites").trigger("click");
  assert.match(alerte, /échéance/);
  trouver(".rcj-r-echeance").val("2027-01-15").trigger("change");
  trouver(".rcj-imprimer-traites").trigger("click");
  assert.match(alerte, /banque/);
  assert.equal(dialogue, payer);
  trouver('.rcj-banque-btn[data-banque="BIAT"]').trigger("click");
  trouver(".rcj-r-ajouter").trigger("click");
  trouver(".rcj-r-mode").last().val("Traite bancaire").trigger("change");
  trouver(".rcj-r-echeance").last().val("2027-02-15").trigger("change");
  trouver(".rcj-r-montant").last().val("25").trigger("input");
  trouver('.rcj-banque-btn[data-banque="Zitouna"]').last().trigger("click");
  assert.equal(trouver(".rcj-imprimer-traites").length, 2);
  trouver('.rcj-imprimer-traites[data-banque="BIAT"]').trigger("click");
  assert.equal(trouver('[data-champ="banque"]').val(), "BIAT");
  assert.equal(trouver('[data-champ="adresse"]').val(), "");
  trouver('[data-champ="agence"]').val("Agence A");
  trouver('[data-champ="rib"]').val("99 001-0000000000001 65");
  assert.equal(appels.at(-1), "preparer");
  trouver(".aw-retenir-compte").trigger("click");
  assert.equal(appels.at(-1), "retenir_compte");
  dialogue.primary_action();
  assert.equal(dernier.rib, "99001000000000000165");
  assert.deepEqual(dernier.lignes, [{montant: 120, echeance: "2027-01-15", numero: ""}]);
  assert.equal(dernier.x, "-1.5");
  dialogue.hide();
  payer.hide();

  const valeurs = {mode: "Traite bancaire", echeance: "2027-02-10", montant: 123, retenue: 2};
  env.rcj_bouton_traite_depense(() => ({get_value: cle => valeurs[cle]}), {banque_paiement: "Zitouna"}).click();
  dialogue.primary_action();
  assert.equal(dernier.banque, "Zitouna");
  assert.equal(dernier.lignes[0].montant, 121);
  dialogue.hide();

  // Deux traites de dépense. Un changement de mode efface la réponse précédente.
  const zone = $("<div>").appendTo("body");
  const depense = {fields_dict: {zone_paiements: {$wrapper: zone}},
    get_value: cle => ({fractionne: 1, fournisseur: "A"})[cle]};
  const etat = {paiements: ["Virement", "Traite bancaire"].map((mode, i) => ({
    mode, montant: 50, saisi: true, n_cheque: "0010" + i, echeance: "2027-02-10",
    banque_paiement: i ? "" : "Zitouna",
  }))};
  env.rcj_zone_paiements(depense, etat, () => 100)();
  zone.find(".rcj-pay-mode").first().val("Traite bancaire").trigger("change");
  assert.equal(zone.find(".rcj-pay-banque").length, 0);
  assert.equal(zone.find('.rcj-banque-btn[aria-pressed="true"]').length, 0);
  assert.equal(env.rcj_collecter_paiements(etat, 100), null);
  zone.find('.rcj-banque-btn[data-banque="BIAT"]').first().trigger("click");
  zone.find('.rcj-banque-btn[data-banque="Zitouna"]').last().trigger("click");
  assert.deepEqual(Array.from(env.rcj_collecter_paiements(etat, 100), p => p.banque), ["BIAT", "Zitouna"]);
  zone.find('.rcj-imprimer-traites[data-banque="Zitouna"]').trigger("click");
  dialogue.primary_action();
  assert.equal(dernier.banque, "Zitouna");
  assert.deepEqual(dernier.lignes.map(l => l.numero), ["00101"]);
  dialogue.hide();
  zone.remove();

  env.rcj_factures_a_payer();
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(trouver(".rcj-traite-imprimer").length, 5);
  const liste = dialogue;
  trouver(".rcj-serie-choix").slice(0, 3).prop("checked", true).trigger("change");
  assert.equal(trouver(".rcj-serie-choix").last().prop("disabled"), true);
  assert.equal(trouver(".rcj-serie-choix").eq(3).prop("disabled"), true);
  trouver(".rcj-serie-imprimer").trigger("click");
  const creation = trouver(".aw-echeances input[type=date]").first();
  assert.equal(creation.prop("readOnly"), false);
  creation.val("2026-12-29").trigger("change");
  dialogue.primary_action();
  assert.equal(dernier.lignes[0].creation, "2026-12-29");
  assert.deepEqual(dernier.lignes.map(l => l.ordre), ["O0", "O1", "O2"]);
  dialogue.hide();
  liste.$wrapper.find(".rcj-traite-imprimer").last().trigger("click");
  dialogue.primary_action();
  assert.deepEqual(dernier.lignes.map(l => l.ordre), ["O5"]);
  assert.equal(dernier.banque, "BIAT");
  dialogue.hide();
  assert.equal(appels.filter(a => a === "retenir").length, 2);
  console.log("Traites OK · commande, facture, dépense, règlement mixte, ordres, exclusion, aperçu périmé et mémorisation explicite");
}
verifier().catch(e => { console.error(e); process.exitCode = 1; });
