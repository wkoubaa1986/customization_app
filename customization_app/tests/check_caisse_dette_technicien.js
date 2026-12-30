// Dialogue « Ma caisse » hors site, sans navigateur. Les deux bibliothèques sont dans le bench DEV.
const assert = require("node:assert/strict");
const vm = require("node:vm");
const { parseDocument, DomUtils } = require("../../../raven/node_modules/htmlparser2");
const { selectAll } = require("../../../frappe/node_modules/css-select");
const page = require("node:fs").readFileSync(
  require.resolve("../customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"), "utf8");

const corps = parseDocument('<button id="rcj-btn-dettes"></button><input id="client"><div id="liste"></div>'
  + '<div id="bureau"></div><button id="action"></button>');
// Façade jQuery minimale sur les éléments du vrai gabarit. Chaque ligne garde ses événements propres.
function $(s, racine = corps) {
  const elements = typeof s !== "string" ? [s] : s.startsWith("<") ? parseDocument(s).children : selectAll(s, racine);
  const el = elements[0];
  return {
    el, elements,
    on(evt, fn) { for (const e of elements) e[evt] = fn; return this; },
    each(fn) { elements.forEach((e, i) => fn.call(e, i, e)); },
    attr(k) { return el.attribs[k]; },
    css() {},
    val(v) { return this.prop("value", v); },
    prop(k, v) {
      if (v === undefined) return el[k] ?? (k in el.attribs);
      if (el) el[k] = v;
      return this;
    },
    text(v) { if (el) el.texte = v; return this; },
    empty() { el.children = []; return this; },
    html(v) { return this.empty().append(v); },
    append(v) { for (const e of [...parseDocument(v).children]) DomUtils.appendChild(el, e); return this; },
    appendTo(cible) { DomUtils.appendChild(cible.el, el); return this; },
    prependTo(cible) { DomUtils.prependChild(cible.el, el); return this; },
    remove() { elements.forEach(DomUtils.removeElement); },
    find: cible => $(cible, el), removeAttr() {}, filter() { return this; },
  };
}

let dial, verdict, avertissement, periode;
const appels = [], action = $("#action").el;
class Dialog {
  constructor(opts) {
    Object.assign(this, opts);
    this.fields_dict = { client: { $input: $("#client") }, liste: { $wrapper: $("#liste") },
      paiements_zone: { $wrapper: $("#bureau") } };
    dial = this;
  }
  get_value() { return $("#client").val(); }
  get_primary_btn() { return $("#action"); }
  show() {}
  hide() { this.ferme = true; }
}
class FileReader {
  readAsDataURL(f) { this.result = "data:image/jpeg;base64," + f.nom; this.onload(); }
}
const frappe = {
  boot: { ecran_simplifie: { sous_traitant: false } }, pages: { "caisse-journaliere": {} },
  model: { can_create: () => false, can_read: () => false }, user: { has_role: () => false },
  realtime: { on() {} }, datetime: { str_to_user: String, get_today: () => "2026-12-29" },
  ui: { Dialog }, utils: { escape_html: s => s.replaceAll("<", "&lt;").replaceAll('"', "&quot;") },
  call(o) { appels.push(o); return Promise.resolve({}); }, show_alert(o) { verdict = o.message; },
  msgprint(o) { avertissement = o; },
};
const rapport = vm.runInNewContext(page + "\nObject.create(RapportCaisseJournaliere.prototype)", {
  $, frappe, FileReader, window: { innerWidth: 360 }, format_currency: n => n.toFixed(3) + " DT",
  __: (s, args) => s.replace(/\{(\d+)\}/g, (_, i) => args[i]),
});
rapport._brancher_caisses = () => {};
rapport.wrapper = "#caisse";
rapport._fetch = p => { periode = p; };
rapport._init_defaults();
rapport._bind();
const choisir = nom => { $("#client").val(nom).el.input(); dial.fields[0].onchange(); return appels.pop(); };
const dettes = [{ paiement: "P1", commande: "SO", date: "29/12", montant: 35, encaissable: true },
  { paiement: "P2", commande: "<test>", date: "28/12", montant: 10, encaissable: false, motif: "annulée" }];
const client = {message: { dettes, total: 45, banques: ["ATB", "BIAT"] }};
const succes = {valide: true, jour: "2026-12-29", caisse: "Moi", name: "ENC", total_paiements: 35};
const ligne = (i, s) => $(s, $(".rcj-paiement").elements[i]).el;
function saisir(i, s, valeur) {
  const el = ligne(i, s);
  el.value = valeur;
  if (el.input) el.input(); else el.change();
}
const montant = (i, v) => saisir(i, ".rcj-recu", v);
const numero = (i, v) => saisir(i, ".rcj-papier input", v);
const banque = (i, v) => saisir(i, ".rcj-papier select", v);
const mode = (i, v) => saisir(i, ".rcj-p-mode", v);
const envoyer = () => dial.primary_action({client: "B"});
const photo = async (i, nom) => {
  const el = ligne(i, "input[type=file]");
  assert.equal(el.attribs.capture, "environment");
  assert.equal(el.attribs.accept, "image/*");
  el.files = [{type:"image/jpeg", name:nom + ".jpg", nom, size: 50}];
  el.change();
  assert(action.disabled);
  await new Promise(resolve => setImmediate(resolve));
};

async function verifier() {
  assert.equal($("#rcj-btn-dettes").el.texte, "Encaisser une dette");
  $("#rcj-btn-dettes").el.click();
  assert(action.disabled);
  const avant = choisir("A");
  choisir("B").callback(client);
  avant.callback({ message: { dettes: [] } });
  assert($('[data-dette="1"]').prop("disabled"));
  assert.match(DomUtils.textContent($("#liste").el), /<test>/);
  assert(!$("#liste test").el);
  assert.deepEqual($(".rcj-p-mode option").elements.map(e => DomUtils.textContent(e)),
    ["Espèces", "Chèque", "Traite bancaire"]);
  assert(!dial.fields.some(f => f.fieldname === "code_sans_photo"));
  assert(!$(".rcj-papier").el);
  for (const v of ["", "-1", "35,001", "0", "1.8888", "NaN"]) {
    montant(0, v);
    assert(action.disabled);
  }
  montant(0, "5,125");
  assert.match($(".rcj-verdict").el.texte, /29.875/);
  montant(0, "35");
  assert(!action.disabled);
  dial.primary_action({client: "A"});
  assert.equal(appels.length, 0);
  envoyer();
  envoyer();
  assert.equal(appels.length, 1);
  const appel = appels.pop();
  assert.equal(appel.method, "customization_app.caisse_encaissement_dettes.encaisser");
  assert.deepEqual({...appel.args}, {client: "B", paiements: '[{"mode":"Espèces","montant":35}]',
    dettes: '["P1"]', soumettre: 1, technicien: 1});
  appel.error();
  assert(action.disabled && !verdict);
  appels.pop().callback(client);
  montant(0, "35");
  envoyer();
  appels.pop().callback({message: succes});
  assert(dial.ferme);
  assert.match(verdict, /35.000/);
  assert.deepEqual({...periode}, {du: "2026-12-29", au: "2026-12-29", caisse: "Moi"});

  $("#rcj-btn-dettes").el.click();
  choisir("B").callback(client);
  montant(0, "10");
  $(".rcj-ajouter").el.click();
  assert(ligne(1, "option[disabled]"));
  montant(1, "10");
  numero(1, "000012");
  assert.match($(".rcj-verdict").el.texte, /7 chiffres/);
  numero(1, "0000123");
  assert.match($(".rcj-verdict").el.texte, /banque/);
  banque(1, "BIAT");
  assert.match($(".rcj-verdict").el.texte, /photo/);
  envoyer();
  assert.equal(appels.length, 0);
  await photo(1, "CH1");
  assert(!action.disabled);
  $(".rcj-ajouter").el.click();
  montant(2, "10");
  banque(2, "BIAT");
  numero(2, "0000123");
  await photo(2, "CH2");
  assert.match($(".rcj-verdict").el.texte, /deux fois/);
  numero(2, "0000124");
  assert(!action.disabled);
  assert.match($(".rcj-verdict").el.texte, /5.000/);
  $(".rcj-ajouter").el.click();
  ligne(3, ".rcj-enlever").click();
  mode(2, "Traite bancaire");
  assert(!ligne(2, ".rcj-p-voir"));
  numero(2, "123");
  assert.match($(".rcj-verdict").el.texte, /4 à 20/);
  numero(2, "0123");
  assert(action.disabled);
  await photo(2, "TR");
  montant(2, "15.001");
  assert(action.disabled);
  montant(2, "15");
  assert(!action.disabled);
  $('[data-dette="0"]').prop("checked", false).el.change();
  assert(action.disabled);
  $('[data-dette="0"]').prop("checked", true).el.change();
  envoyer();
  envoyer();
  assert.equal(appels.length, 1);
  const mixte = appels.pop();
  assert(!("code_sans_photo" in mixte.args));
  assert.deepEqual(JSON.parse(mixte.args.paiements), [
    {mode: "Espèces", montant: 10},
    {mode: "Chèque", montant: 10, n_piece: "0000123", banque: "BIAT", photo: "data:image/jpeg;base64,CH1", photo_nom: "CH1.jpg"},
    {mode: "Traite bancaire", montant: 15, n_piece: "0123", banque: "", photo: "data:image/jpeg;base64,TR", photo_nom: "TR.jpg"},
  ]);
  verdict = null;
  mixte.callback({message: {...succes, avertissements: ["Photo <test>", "Contrôle"]}});
  assert(!verdict && dial.ferme);
  assert.match(avertissement.title, /enregistré/);
  assert.match(avertissement.message, /35.000.*[\s\S]*&lt;test>.*Contrôle/);

  // Une refacturation peut produire des dizaines de messages. Un seul verdict reste au premier plan.
  const messages_techniques = Array.from({length: 67}, (_, i) => `Paiement ${i} <img src="exemple">`);
  for (const avertissements of [[], ["Photo illisible"]]) {
    avertissement = null;
    mixte.callback({message: {...succes, avertissements, messages_techniques}});
    assert(!verdict);
    assert.equal(avertissement.indicator, avertissements.length ? "orange" : "green");
    const contenu = parseDocument(avertissement.message);
    const detail = $("details", contenu);
    assert.equal($("details[open], img", contenu).elements.length, 0);
    assert.equal(detail.elements.length, 1);
    assert.equal(DomUtils.textContent(detail.find("summary").el), "Détail technique");
    assert.deepEqual(detail.find("li").elements.map(e => DomUtils.textContent(e)), messages_techniques);
    detail.remove();
    const visible = DomUtils.textContent(contenu);
    assert.match(visible, /35\.000 DT.*encaissés dans ma caisse · ENC/);
    assert.equal(visible.includes("Photo illisible"), !!avertissements.length);
    assert(!visible.includes("Paiement"));
  }

  $("#rcj-btn-dettes").el.click();
  choisir("B").callback(client);
  mode(0, "Chèque");
  const retard = photo(0, "ancien");
  choisir("A").callback(client);
  await retard;
  assert(!$(".rcj-p-voir").el && action.disabled);
  // Le bureau conserve ses cinq modes, le total encaissable prérempli et la dispense.
  rapport._dette_technicien = false;
  $("#rcj-btn-dettes").el.click();
  assert(dial.fields.some(f => f.fieldname === "code_sans_photo"));
  assert(appels.pop().method.endsWith(".banques"));
  $("#client").val("B");
  dial.fields[0].onchange();
  appels.pop().callback(client);
  assert.deepEqual($("#bureau .rcj-p-mode option").elements.map(e => DomUtils.textContent(e)),
    ["Espèces", "Chèque", "Traite bancaire", "Carte de crédit", "Virement"]);
  dial.primary_action({client: "B", code_sans_photo: "essai"});
  const bureau = appels.pop().args;
  assert.equal(JSON.parse(bureau.paiements)[0].montant, 35);
  assert.equal(bureau.code_sans_photo, "essai");
  assert(!("technicien" in bureau));
  frappe.boot.sous_traitant = {};
  rapport._init_defaults();
  assert(!$("#rcj-btn-dettes").el);
}
verifier().catch(e => { console.error(e); process.exitCode = 1; });
