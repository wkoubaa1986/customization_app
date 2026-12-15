// node tests/check_caisse_prevention_doublons.js — dialogue et appels simulés, sans site.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname,
  "../customize_erpnext/page/caisse_journaliere/caisse_journaliere.js"), "utf8");
const debut = source.indexOf("const envoyer = (confirme, ecarts)");
const fin = source.indexOf("const sans_recu =", debut);
assert.ok(debut > 0 && fin > debut);

for (const action of ["creer", "corriger", "refaire"]) {
  const appels = [];
  let dialogue;
  const frappe = {
    pages: { "caisse-journaliere": {} },
    utils: { escape_html: (s) => s.replaceAll("<", "&lt;") },
    datetime: { str_to_user: String },
    call: (r) => appels.push(r),
    warn: (titre, html, confirmer, bouton) => { dialogue = { titre, html, confirmer, bouton }; },
  };
  const context = {
    frappe, __: (s) => s, format_currency: (m) => m.toFixed(3) + " DT", flt: Number,
    API: "customization_app.caisse_depenses",
    initial: action === "corriger" ? { name: "ORIG" } : null,
    refaire: action === "refaire" ? { name: "ORIG" } : null,
    v: { type_depense: action === "creer" ? "Facture d'achat" : "Dépense avec facture",
      montant: 748.94, mode: "Chèque", retenue: 5, montant_paye: 743.94 },
    etat: { numero: "37835", date_facture: "2026-08-14", facture: "scan", cheque: "photo" },
    bls_coches: ["FAS-BL"], achat_bl: false, paiements: null,
    retenue_touchee: true, paye_touche: true, paye_net: true,
  };
  vm.runInNewContext(source + "\n" + source.slice(debut, fin) + "\nenvoyer(1, 1);", context);
  const alerter = (empreinte) => appels.at(-1).error_handlers.DoublonFacturePossible({
    doublon_facture: { empreinte, pieces: [
      { name: "JE-A", lien: "/app/journal-entry/JE-A", jour: "2026-08-14", montant: 748.94,
        indices: ["ttc", "fichier"] },
      { name: "JE-<b>", lien: "/app/journal-entry/JE-%3Cb%3E", jour: "2026-08-26", montant: 748.94,
        indices: ["remarque", "reference"] },
    ] },
  });
  alerter("première");
  assert.equal(appels.length, 1); // aucune suite sans clic
  assert.equal(appels[0].args.confirmation_doublon, undefined);
  assert.equal(dialogue.bouton, "C’est une autre facture");
  assert.match(dialogue.html, /href="\/app\/journal-entry\/JE-A" target="_blank"/);
  assert.match(dialogue.html, /748\.940 DT/);
  assert.match(dialogue.html, /fichier joint/);
  assert.ok(!dialogue.html.includes("JE-<b>"));
  dialogue.confirmer();
  dialogue.confirmer();
  assert.equal(appels.length, 2);
  assert.equal(appels[1].method, action === "refaire" ? "customization_app.caisse_defaire.refaire"
    : context.API + "." + action);
  assert.deepEqual({ ...appels[1].args }, { ...appels[0].args, confirmation_doublon: "première" });
  alerter("seconde");
  assert.equal(appels.length, 2);
  dialogue.confirmer();
  assert.equal(appels[2].args.confirmation_doublon, "seconde");
  console.log(action, "OK");
}
