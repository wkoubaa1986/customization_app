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
  get: el => el.choix ?? el.querySelector("option[selected]")?.value ?? el.querySelector("option")?.value,
  set: (el, valeur) => (el.choix = valeur),
};
window.HTMLElement.prototype.scrollIntoView = () => {};
Object.defineProperty(window.HTMLElement.prototype, "dataset", {get() { return {i: this.getAttribute("data-i")}; }});

let dialogue, dernier, alerte, attente, ancienClient, dialogueCaisse, encaissement, retenu;
let repondreLecture;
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
  if (action === "banques") return callback({message: ["ATB", "BIAT"]});
  if (action === "factures_a_payer") return Promise.resolve({message: {traites}});
  if (action === "encaisser") {
    encaissement = args;
    return;
  }
  if (action === "dettes_client") {
    if (args.client === "Ancien") {
      ancienClient = () => callback({message: {dettes: [], total: 0}});
      return;
    }
    const dettes = args.client === "C" ? [10.1, 25.002, 0.2].map((montant, i) => ({
      paiement: "P" + i, montant, date: "2026-12-01",
    })) : [];
    return callback({message: {dettes, total: dettes.length ? 35.302 : 0, banques: ["Banque test"]}});
  }
  const source = JSON.parse(args.source);
  if (action === "lire_rib") {
    assert.equal(args.client, "C");
    assert.deepEqual(Object.keys(args).sort(), ["client", "photo", "source"]);
    assert.equal(args.photo, "data:image/jpeg;base64,ESSAI");
    repondreLecture = message => callback({message});
    return;
  }
  if (source.type === "client") {
    assert.deepEqual(source, {type: "client", nom: dialogueCaisse.get_value("client")});
    if (action === "preparer") return callback({message: {
      client: source.nom, tire: "Client " + source.nom, beneficiaire: "Société", peut_retenir: source.nom === "C",
      banques: ["ATB", "BIAT"], banque: "Agence retenue", rib: "99001000000000000165",
      creation: "2026-12-05", max_pages: 24,
      lignes: [{montant: "", echeance: ""}],
    }});
  }
  if (action === "preparer") {
    const client = source.type.startsWith("Sales");
    return callback({message: {
      tire: "A & <b>Essai</b>", banques: client ? ["BIAT", "Banque <b>test</b>"] : undefined,
      banque: client ? "" : source.banque ||
        traites.find(t => t.ordre === source.ordres[0]).banque, creation: "2026-12-05", max_pages: 24,
      beneficiaire: "Ordre", client: client ? "C" : null, peut_retenir: true,
      lignes: client ? [{montant: 100.001, echeance: "2027-01-01"}]
        : (source.ordres || []).map(n => traites.find(t => t.ordre === n)),
    }});
  }
  if (action === "retenir") {
    assert.equal(args.client, "C");
    retenu = args;
    return callback({message: true});
  }
  if (action === "retenir_compte") {
    assert.equal(args.banque, "BIAT");
    assert.equal(args.agence, "Agence A");
    return callback({message: true});
  }
  assert.equal(action, "imprimer");
  dernier = JSON.parse(args.donnees);
  const [largeur_mm, hauteur_mm] = {a4: [297, 210], traite: [175, 115], vertical: [210, 297]}[dernier.format_papier];
  const message = {pdf: btoa("%PDF-test"), largeur_mm, hauteur_mm,
    apercus: dernier.lignes.map((_, i) => btoa("page" + i))};
  if (attente) attente = modif => callback({message: {...message, ...modif}});
  else callback({message});
}
const frappe = {
  user_roles: ["Sales User"], pages: {"caisse-journaliere": {}}, call,
  model: {can_write: dt => dt === "Config Caisse" && frappe.user_roles.includes("System Manager")},
  utils: {escape_html: String}, datetime: {add_months: () => "2027-02-01T00:00:00Z", str_to_user: String},
  ui: {Dialog, form: {on(type, fonctions) { formulaires[type] = fonctions; }}},
  show_alert() {}, msgprint(t) { alerte = t; },
};
const env = vm.createContext({window, $, frappe, atob, URL, Blob, format_currency: String, flt: Number, cint: Number,
  FileReader: class { readAsDataURL(photo) { this.result = photo.url; this.onload(); } },
  localStorage: {getItem: k => stockage.get(k), setItem: (k, v) => stockage.set(k, v)},
  __: (t, a) => t.replace(/\{(\d+)\}/g, (_, i) => a[i]),
});
for (const fichier of ["public/js/traites.js", "customize_erpnext/page/caisse_journaliere/caisse_journaliere.js",
                       "customize_erpnext/doctype/config_caisse/config_caisse.js"]) {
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

function photographier() {
  const photo = trouver(".aw-lecture-rib input");
  Object.defineProperty(photo[0], "files", {configurable: true, value: [
    {type: "image/jpeg", size: 1024, url: "data:image/jpeg;base64,ESSAI"}]});
  photo.trigger("change");
  assert.equal(appels.at(-1), "lire_rib");
  return repondreLecture;
}

function verifierLecture() {
  client("Sales Order")();
  const banque = trouver('select[data-champ="banque"]');
  const agence = trouver('[data-champ="agence"]');
  const rib = trouver('[data-champ="rib"]');
  const libre = trouver(".aw-banque-libre");
  const lecture = {banque: "BIAT", agence: "Agence test", rib: "99001000000000000165"};
  const premiere = photographier();
  photographier()(lecture);
  premiere({erreur: "réponse trop tardive"});
  assert.equal(banque.val(), "BIAT");
  assert.equal(agence.val(), lecture.agence);
  assert.equal(rib.val(), lecture.rib);
  assert.match(trouver(".aw-lecture-rib [role=status]").text(), /Vérifiez/);
  dialogue.primary_action();
  assert.equal(dernier.photo, undefined);
  assert.equal(dernier.banque, "BIAT");
  assert.match(trouver(".aw-pdf").attr("href"), /^blob:/);
  photographier()({...lecture, banque: "Banque hors liste", agence: ""});
  assert.equal(banque.val(), "BIAT");
  trouver(".aw-utiliser-rib").trigger("click");
  assert.equal(trouver(".aw-pdf").attr("href"), undefined);
  assert.equal(libre.parent().prop("hidden"), false);
  assert.equal(libre.val(), "Banque hors liste");
  assert.equal(agence.val(), "");
  const retard = photographier();
  libre.val("Manuelle").trigger("input");
  retard(lecture);
  assert.equal(trouver(".aw-utiliser-rib").length, 0);
  photographier()({erreur: "Vérifiez la clé du RIB"});
  assert.equal(libre.val(), "Manuelle");
  assert.match(trouver(".aw-lecture-rib [role=status]").text(), /clé/);
  dialogue.primary_action();
  assert.equal(dernier.banque, "Manuelle");
  assert(!appels.includes("retenir"));
  const apres = photographier();
  dialogue.hide();
  apres(lecture);
  assert.equal(trouver(".aw-utiliser-rib").length, 0);
}

function verifierDettes() {
  env.rcj_encaissement_dettes();
  dialogueCaisse = dialogue;
  const caisse = selecteur => dialogueCaisse.$wrapper.find(selecteur);
  const choisir = nom => {
    dialogueCaisse.get_value = () => nom;
    dialogueCaisse.fields.find(f => f.fieldname === "client").onchange();
  };
  function ouvrir(montant, echeance = "") {
    caisse(".rcj-creer-traite").trigger("click");
    assert.equal(appels.at(-1), "preparer");
    assert.equal(trouver(".aw-echeances input[type=number]").first().val(), montant);
    assert.equal(trouver(".aw-echeances input[type=date]").first().val(), echeance);
    assert.equal(trouver('[data-champ="tire"]').val(), "Client " + dialogueCaisse.get_value("client"));
    assert.equal(trouver('select[data-champ="banque"]').val(), "Agence retenue");
    assert.equal(trouver('select[data-champ="banque"] option').last().text(), "Agence retenue (fiche client)");
    assert.equal(trouver('[data-champ="agence"]').val(), "");
    assert.equal(trouver('[data-champ="beneficiaire"]').prop("readOnly"), true);
  }
  assert.equal(caisse(".rcj-creer-traite").length, 0);
  choisir("Ancien");
  choisir("C");
  ancienClient();
  assert.equal(caisse(".rcj-creer-traite").length, 1);
  assert.equal(caisse(".rcj-dette").length, 3);
  caisse(".rcj-dette").eq(1).prop("checked", false).trigger("change");
  ouvrir("10.3");
  photographier()({banque: "BIAT", rib: "99001000000000000262", agence: "Agence X"});
  assert.equal(trouver('[data-champ="rib"]').val(), "99001000000000000165");
  trouver(".aw-utiliser-rib").trigger("click");
  assert.equal(trouver('[data-champ="rib"]').val(), "99001000000000000262");
  assert.equal(trouver('[data-champ="banque"]').val(), "BIAT");
  assert.equal(caisse(".rcj-p-banque").length, 0);
  dialogue.hide();
  caisse(".rcj-dette").prop("checked", false).trigger("change");
  ouvrir("35.302");
  dialogue.hide();

  caisse(".rcj-dette").eq(1).prop("checked", true).trigger("change");
  const mode = caisse(".rcj-p-mode"), montant = caisse(".rcj-p-montant");
  const nbAppels = appels.length;
  mode.val("Carte de crédit").trigger("change");
  assert(caisse(".rcj-p-mode")[0] === mode[0], "Le menu actif doit rester en place");
  assert(caisse(".rcj-p-montant")[0] === montant[0]);
  assert.equal(caisse(".rcj-p-numero").attr("placeholder"), "N° ticket TPE");
  assert.equal(caisse(".rcj-p-banque").length, 0);
  assert.match(caisse(".rcj-p-photo").parent().text(), /facultative/);
  mode.val("Virement").trigger("change");
  assert.equal(caisse(".rcj-p-numero").attr("placeholder"), "Réf. virement");
  assert.equal(caisse(".rcj-p-banque").length, 1);
  mode.val("Espèces").trigger("change");
  assert.equal(caisse(".rcj-p-numero, .rcj-p-banque, .rcj-p-photo, .rcj-p-echeance").length, 0);
  mode.val("Traite bancaire").trigger("change");
  assert.equal(appels.length, nbAppels);
  assert.match(caisse(".rcj-p-photo").parent().text(), /requise/);
  caisse(".rcj-p-echeance").val("2027-01-05").trigger("change");
  ouvrir("25.002", "2027-01-05"); // Le total prérempli en espèces n’est pas une saisie.
  dialogue.hide();
  caisse(".rcj-p-montant").val("15.123").trigger("input");
  caisse(".rcj-p-numero").val("000123").trigger("input");
  caisse(".rcj-p-banque").val("Banque test").trigger("change");
  mode.val("Espèces").trigger("change");
  assert.equal(caisse(".rcj-p-echeance").length, 0);
  mode.val("Traite bancaire").trigger("change");
  assert.equal(montant.val(), "15.123");
  ouvrir("15.123", "2027-01-05");
  trouver(".aw-echeances input[type=number]").val("10").trigger("input");
  trouver(".aw-ajout").trigger("click");
  dialogue.primary_action();
  assert.equal(dernier.client, "C");
  assert.deepEqual(dernier.lignes, [
    {montant: "10", echeance: "2027-01-05"}, {montant: 5.123, echeance: "2027-02-01"},
  ]);
  assert.match(trouver(".aw-pdf").attr("href"), /^blob:/);
  trouver('select[data-champ="banque"]').val("ATB").trigger("change");
  assert.equal(trouver(".aw-pdf").attr("href"), undefined);
  assert.equal(trouver('[data-champ="rib"]').val(), "");
  trouver('[data-champ="rib"]').val("99001000000000000165").trigger("input");
  trouver('[data-champ="agence"]').val("Agence A").trigger("input");
  trouver(".aw-retenir").trigger("click");
  assert.equal(retenu.banque, "ATB");
  assert.equal(retenu.agence, "Agence A");
  trouver('select[data-champ="banque"]').val("BIAT").trigger("change");
  assert.equal(trouver('[data-champ="agence"]').val(), "");
  trouver('select[data-champ="banque"]').val("ATB").trigger("change");
  assert.equal(trouver('[data-champ="agence"]').val(), "Agence A");
  assert.equal(trouver('[data-champ="rib"]').val(), "99001000000000000165");
  assert.deepEqual(appels.slice(-3), ["preparer", "imprimer", "retenir"]);
  dialogue.hide();
  assert.equal(caisse(".rcj-dette:checked").attr("data-pe"), "P1");
  assert.equal(caisse(".rcj-p-numero").val(), "000123");
  assert.equal(caisse(".rcj-p-banque").val(), "Banque test");
  assert.equal(caisse(".rcj-p-montant").val(), "15.123");
  assert.equal(caisse(".rcj-p-echeance").val(), "2027-01-05");

  // Seul le clic explicite sur Encaisser appelle la caisse, avec les contrôles d’origine.
  assert(!appels.includes("encaisser"));
  dialogueCaisse.primary_action({client: "C"});
  assert.match(alerte, /photo/);
  assert.equal(encaissement, undefined);
  dialogueCaisse.primary_action({client: "C", code_sans_photo: "essai"});
  assert.deepEqual(JSON.parse(encaissement.dettes), ["P1"]);
  assert.deepEqual(JSON.parse(encaissement.paiements), [{mode: "Traite bancaire", montant: 15.123,
    n_piece: "000123", banque: "Banque test", photo: null, photo_nom: null}]);

  caisse(".rcj-p-ajouter").trigger("click");
  const premierePiece = caisse(".rcj-p-numero").first();
  const secondMode = caisse(".rcj-p-mode").last();
  assert.equal(caisse(".rcj-p-numero").last().attr("placeholder"), "7 chiffres");
  secondMode.val("Traite bancaire").trigger("change");
  assert(caisse(".rcj-p-numero")[0] === premierePiece[0]);
  assert.equal(premierePiece.val(), "000123");
  assert.equal(caisse(".rcj-dette:checked").attr("data-pe"), "P1");
  caisse(".rcj-p-montant").last().val("9.879").trigger("input");
  caisse(".rcj-p-echeance").last().val("2027-02-05").trigger("change");
  ouvrir("15.123", "2027-01-05");
  dialogue.primary_action();
  assert.deepEqual(dernier.lignes, [
    {montant: 15.123, echeance: "2027-01-05"}, {montant: 9.879, echeance: "2027-02-05"},
  ]);
  dialogue.hide();
  choisir("Sans dette");
  ouvrir("");
  assert.equal(trouver(".aw-retenir").length, 0);
  dialogue.hide();
  choisir("");
  assert.equal(caisse(".rcj-creer-traite").length, 0);
  assert.equal(appels.filter(a => a === "encaisser").length, 1);
  dialogueCaisse.hide();
}

function verifierPapier() {
  const x = () => trouver('[data-champ="x"]');
  const choisir = papier => trouver(".aw-papier").val(papier).trigger("change");
  stockage.set("aw.traites.decalage.mm.175x115", '{"x":"2","y":"0"}');
  client("Sales Order")();
  assert.equal(trouver(".aw-papier").val(), "vertical");
  assert.match(trouver(".aw-mode").text(), /A4 portrait/);
  x().val("0.5").trigger("input");
  dialogue.primary_action();
  assert.equal(dernier.format_papier, "vertical");
  assert.match(trouver(".aw-essai").text(), /montants en premier/);
  assert(trouver(".aw-feuille").hasClass("aw-vertical"));
  dialogue.hide();
  client("Sales Order")();
  assert.equal(trouver(".aw-papier").val(), "vertical");
  assert.equal(x().val(), "0.5");
  choisir("a4");
  assert.equal(x().val(), "0");
  x().val("-1").trigger("input");
  dialogue.primary_action();
  assert.equal(dernier.format_papier, "a4");
  assert(!trouver(".aw-feuille").hasClass("aw-vertical"));
  assert.equal(trouver(".aw-feuille").prop("hidden"), false);
  assert.match(trouver(".aw-essai").text(), /supérieur et droit/);
  choisir("traite");
  assert.equal(trouver(".aw-pdf").attr("href"), undefined);
  assert.equal(x().val(), "2");
  x().val("3").trigger("input");
  dialogue.primary_action();
  assert.equal(dernier.format_papier, "traite");
  assert.match(trouver(".aw-format").text(), /175 × 115 mm/);
  assert.equal(trouver(".aw-feuille").prop("hidden"), true);
  dialogue.hide();

  client("Sales Order")();
  assert.equal(trouver(".aw-papier").val(), "traite");
  assert.equal(x().val(), "3");
  choisir("a4");
  assert.equal(x().val(), "-1");
  attente = true;
  dialogue.primary_action();
  attente({largeur_mm: 175, hauteur_mm: 115});
  assert.match(alerte, /format du PDF/);
  assert.equal(trouver(".aw-pdf").attr("href"), undefined);
  assert.equal(stockage.get("aw.traites.format_papier"), "traite");
  attente = false;
  dialogue.primary_action();
  dialogue.hide();
}

async function verifier() {
  const config = {doc: {}, set_value(k, v) { this.doc[k] = v; }};
  formulaires["Config Caisse"].copier_banques_caisse(config);
  assert.equal(config.doc.banques_traites_clients, "ATB\nBIAT");
  config.doc.banques_traites_clients = "Ma banque";
  formulaires["Config Caisse"].copier_banques_caisse(config);
  assert.equal(config.doc.banques_traites_clients, "Ma banque");
  frappe.user_roles = [];
  assert.equal(client("Sales Order"), undefined);
  frappe.user_roles = ["Sales User"];
  verifierLecture();
  verifierPapier();
  for (const type of ["Sales Order", "Sales Invoice"]) {
    frappe.user_roles = type === "Sales Order" ? ["Sales User"] : ["System Manager"];
    client(type)();
    assert.equal(trouver('[data-champ="tire"]').val(), "A & <b>Essai</b>");
    assert.equal(trouver(".aw-parties b").length, 0);
    assert.equal(trouver('a[href="/app/config-caisse#banques_traites_clients"]').length, type === "Sales Order" ? 0 : 1);
    const banque = trouver('select[data-champ="banque"]');
    assert.equal(banque.val(), "");
    assert.deepEqual(banque.find("option").map((_, o) => o.textContent).get(),
      ["Choisir une banque", "Autre banque · saisie manuelle", "BIAT", "Banque <b>test</b>"]);
    trouver('[data-champ="rib"]').val("99001000000000000165").trigger("input");
    banque.val("BIAT").trigger("change");
    trouver('[data-champ="agence"]').val("Agence B").trigger("input");
    trouver('.aw-echeances input[type=number]').val("60").trigger("input");
    trouver(".aw-ajout").trigger("click");
    trouver('[data-champ="x"]').val("-1.5").trigger("input");
    const scan = trouver(".aw-scan");
    Object.defineProperty(scan[0], "files", {value: [new Blob(["local"], {type: "image/png"})]});
    scan.trigger("change");
    assert.match(trouver(".aw-fond").attr("src"), /^blob:/);
    const fond = trouver(".aw-fond");
    Object.defineProperty(fond[0], "naturalWidth", {value: 1240, configurable: true});
    Object.defineProperty(fond[0], "naturalHeight", {value: 1753, configurable: true});
    fond.trigger("load");
    assert.equal(fond.prop("hidden"), true);
    assert.match(trouver(".aw-avis-scan").text(), /Recadrez/);
    Object.defineProperty(fond[0], "naturalWidth", {value: 2067});
    Object.defineProperty(fond[0], "naturalHeight", {value: 1358});
    fond.trigger("load");
    assert.equal(fond.prop("hidden"), false);
    assert.equal(trouver(".aw-avis-scan").text(), "");
    dialogue.primary_action();
    assert.match(trouver(".aw-format").text(), /A4 paysage/);
    assert.equal(dernier.format_papier, "a4");
    assert.match(trouver(".aw-resultat").text(), /Taille réelle \(100 %\)/);
    assert.equal(dernier.banque, "BIAT");
    assert.equal(dernier.agence, "Agence B");
    assert.equal(dernier.rib, "99001000000000000165");
    assert.equal(dernier.lignes.length, 2);
    assert.equal(dernier.lignes[1].montant, 40.001);
    assert.equal(dernier.lignes[1].echeance, "2027-02-01");
    assert.equal(trouver(".aw-select option").length, 2);
    trouver(".aw-select").val("1").trigger("change");
    assert.equal(trouver(".aw-page").attr("src"), "data:image/png;base64," + btoa("page1"));
    assert.match(trouver(".aw-pdf").attr("href"), /^blob:/);
    assert.equal(stockage.get("aw.traites.format_papier"), "a4");
    assert.equal(stockage.get("aw.traites.decalage.mm.a4-paysage"), '{"x":"-1.5","y":"0"}');
    assert.equal(stockage.get("aw.traites.decalage.mm.a4-portrait"), '{"x":"0.5","y":"0"}');
    assert.equal(stockage.get("aw.traites.decalage.mm.175x115"), '{"x":"3","y":"0"}');
    assert.equal(dernier.fond, undefined);
    trouver(".aw-retirer").last().trigger("click");
    assert.equal(trouver(".aw-pdf").attr("href"), undefined);
    attente = true;
    dialogue.primary_action();
    banque.val(banque.find("option").eq(1).val()).trigger("change");
    trouver(".aw-banque-libre").val("Autre").trigger("input");
    attente();
    attente = false;
    assert.equal(trouver(".aw-pdf").attr("href"), undefined);
    assert.equal(appels.at(-1), "imprimer");
    trouver(".aw-retenir").trigger("click");
    assert.equal(appels.at(-1), "retenir");
    assert.equal(retenu.banque, "Autre");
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
  assert.equal(trouver(".aw-lecture-rib").length, 0);
  assert.equal(trouver('[data-champ="banque"]').val(), "BIAT");
  assert.equal(trouver('[data-champ="adresse"]').val(), "");
  trouver('[data-champ="agence"]').val("Agence A");
  trouver('[data-champ="rib"]').val("99 001-0000000000001 65");
  assert.equal(appels.at(-1), "preparer");
  trouver(".aw-retenir-compte").trigger("click");
  assert.equal(appels.at(-1), "retenir_compte");
  dialogue.primary_action();
  assert.equal(dernier.rib, "99001000000000000165");
  trouver(".aw-saisie-compte").trigger("click");
  assert.equal(trouver('[data-champ="rib"]').prop("readOnly"), false);
  assert.equal(trouver('[data-champ="banque"]').prop("readOnly"), false);
  trouver('[data-champ="banque"]').val("Banque BIAT").trigger("input");
  trouver('[data-champ="rib"]').val("99001000000000000262").trigger("input");
  dialogue.primary_action();
  assert.equal(dernier.saisie_manuelle, true);
  assert.equal(dernier.banque, "BIAT");
  assert.equal(dernier.nom_banque_imprime, "Banque BIAT");
  assert.equal(dernier.rib, "99001000000000000262");
  trouver(".aw-saisie-compte").trigger("click");
  assert.equal(trouver('[data-champ="banque"]').val(), "BIAT");
  assert.equal(trouver('[data-champ="rib"]').val(), "99001000000000000165");
  assert.equal(trouver('[data-champ="rib"]').prop("readOnly"), true);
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
  verifierDettes();
  console.log("Traites OK · commande, facture, dettes, dépense, règlement mixte, ordres, exclusion, aperçu périmé et mémorisation explicite");
}
verifier().catch(e => { console.error(e); process.exitCode = 1; });
