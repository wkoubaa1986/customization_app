// Dialogue « Factures à payer » avec de fausses réponses du Desk et de la lecture de pièce.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

let dialogue, html, appel, message, lecture;
const actions = {};
const zone = {
  html(texte) { html = texte; },
  find(selecteur) {
    return {
      on(evenement, fn) { actions[selecteur + evenement] = fn; },
      html() {}, css() {},
    };
  },
};
class Dialog {
  constructor(options) {
    dialogue = options;
    this.fields_dict = { factures: { $wrapper: { html() {} } }, paiements_zone: { $wrapper: zone } };
  }
  show() {}
  hide() {}
}

const page = {
  frappe: {
    ui: { Dialog }, pages: { "caisse-journaliere": {} }, utils: { escape_html: String },
    datetime: { str_to_user: String }, show_alert() {}, msgprint(valeur) { message = valeur; },
    call(req) {
      if (req.method.endsWith(".banques")) req.callback({ message: ["Zitouna", "BIAT"] });
      else if (req.method.endsWith(".payer_factures")) appel = req;
      else throw new Error(req.method);
    },
  },
  __: (t, args) => t.replace(/\{(\d+)\}/g, (_, i) => args[i]),
  flt: (v) => Number(v) || 0, format_currency: String,
  $: (el) => ({ closest: () => ({ attr: () => el.index }), val: () => el.valeur, attr: () => el.valeur }),
  FileReader: class { readAsDataURL(f) { this.result = f.name; this.onload(); } },
};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,
  "../customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"), "utf8"), page);
page.rcj_guider_bouton = (_, obstacle) => Object.assign(() => {}, { montrer: () => !!obstacle() });
page.rcj_photo_piece_ajoutee = (photo, nom, mode, appliquer) => appliquer(lecture);

function saisir(champ, valeur, index = 0) {
  const evenement = ["montant", "numero"].includes(champ) ? "input" : "change";
  actions[".rcj-r-" + champ + evenement].call({ index, valeur });
}
function payer(code = "") {
  message = appel = null;
  dialogue.primary_action({ code_sans_photo: code });
  return message;
}
function choisir(valeur, index = 0) {
  actions[".rcj-banque-btnclick"].call({ index, valeur });
}
function ouvrir() {
  page.rcj_reglement_fournisseur("Test", [{ nom: "PI-1", reste: 120 }]);
}

ouvrir();
assert.match(html, /selected>Espèces/);
assert.match(html, /Chèque[\s\S]+Virement[\s\S]+Traite bancaire/);
saisir("mode", "Traite bancaire");
assert.match(html, /Payé depuis :[\s\S]+Zitouna[\s\S]+BIAT[\s\S]+Échéance/);
assert.doesNotMatch(html, /rcj-r-banque|aria-pressed="true"/);
choisir("Zitouna");
assert.match(html, /requise/);
saisir("numero", "123");
assert.match(payer(), /4 à 20/);
saisir("numero", "012345");
assert.match(payer(), /échéance/);
saisir("echeance", "2027-01-03");
assert.match(payer(), /photo de la traite/);
payer("test");
assert.equal(appel.args.code_sans_photo, "test");
assert.equal(JSON.parse(appel.args.paiements)[0].banque, "Zitouna");
saisir("montant", 60);
actions[".rcj-r-ajouterclick"]();
saisir("mode", "Traite bancaire", 1);
choisir("BIAT", 1);
saisir("numero", "012345", 1);
saisir("echeance", "2027-01-04", 1);
saisir("montant", 60, 1);
assert.match(payer("test"), /deux fois/);

ouvrir();
saisir("mode", "Traite bancaire");
lecture = { numero: "000123", banque: "BIAT", montant: 95.123, echeance: "2027-01-06" };
actions["input[type=file]change"].call({ index: 0, files: [{ name: "test.jpg" }] });
payer();
assert.equal(appel, null);
choisir("BIAT");
payer();
const [traite] = JSON.parse(appel.args.paiements);
assert.deepEqual(traite, { mode: "Traite bancaire", montant: 95.123, n_piece: "000123", banque: "BIAT",
                           echeance: "2027-01-06", photo: "test.jpg", photo_nom: "test.jpg" });
appel.callback({ message: { pieces: [{ ...traite, journal_entry: "JE-1" }], total_paiements: 95.123 } });
assert.match(message.message, /JE-1[\s\S]+Échéance 2027-01-06/);
assert.doesNotMatch(message.message, /undefined/);

ouvrir();
saisir("montant", 25);
actions[".rcj-r-ajouterclick"]();
lecture = { ...lecture, mode_propose: "Traite bancaire", montant: 95 };
actions["input[type=file]change"].call({ index: 1, files: [{ name: "test.jpg" }] });
choisir("Zitouna", 1);
payer();
assert.deepEqual(JSON.parse(appel.args.paiements).map((p) => [p.mode, p.montant, p.banque]),
                 [["Espèces", 25, ""], ["Traite bancaire", 95, "Zitouna"]]);
console.log("Dialogue fournisseur OK · contrôles, dispense, doublon, lecture simulée, compte rendu et mixte");
