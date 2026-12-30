// Hors site, avec le code des deux pages et des réponses Frappe simulées.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const lire = (f) => fs.readFileSync(require.resolve("../" + f), "utf8");
const livraison = { name: "BL1", version: "-", client: "<Client>", date: "2026-12-30", commandes: ["C"],
  lignes: [{ name: "L1", maximum: 1.25, item_name: "<Filtre>", item_code: "F", uom: "m", impose: "Magasin",
    image: "/files/F-10%22.jpg" }] };
const retour = { name: "R", commande: "C", date: livraison.date, client: livraison.client, etat: "Avoir à faire",
  bl_rendu: "BL1", articles: "<Filtre>", rendu: 100, paye: 450, dette: 50, propose: 30, deja: 20,
  plafond: 101, reste: 81, libres: [], avoirs: [{ journal_entry: "J", montant: 20 }] };
let confirmation, dialogue, erreur, bandeau, bouton, valeurs, eteint, coches = [];
const appels = [];
let detail;
const div = { find() { return this; }, html() {}, toArray: () => coches, remove() {}, first() { return this; },
  on() {}, prependTo() {}, val() { return this; } };
const reponse = { retours: [retour], paye: 450, rappels: ["R"], bureau: false, recevoir: true, factures: [], images: {} };
const contexte = {
  $: (html) => { bandeau = html; return div; },
  __: (t, args) => t.replace(/\{(\d+)\}/g, (_, i) => args[i]),
  format_currency: (v) => Number(v).toFixed(3) + " DT", flt: Number,
  frappe: {
    pages: { "stock-entrepots": {} }, model: { can_read: () => false },
    utils: { get_form_link: (_, nom) => "/app/" + nom, escape_html: (v) => String(v).replaceAll("<", "&lt;") },
    user: { has_role: () => false },
    datetime: { str_to_user: String, get_today: () => "2026-12-30" },
    ui: { form: { on() {} }, Dialog: class {
      constructor(options) {
        dialogue = options;
        this.fields_dict = { articles: { $wrapper: div }, detail_retour: { $wrapper: { on() {}, html(h) { detail = h; } } } };
        valeurs = Object.fromEntries(options.fields.map((f) => [f.fieldname, f.default]));
      }
      get_value(champ) { return valeurs[champ]; }
      get_primary_btn() { return { prop: (_, v) => { eteint = v; } }; }
      show() {}
      hide() {}
    } },
    confirm(...args) { confirmation = args; }, show_alert() {}, msgprint(s) { erreur = s; },
    call({ method, args, callback }) {
      if (method.endsWith("retours_de_la_commande")) return callback({ message: reponse });
      appels.push({ method, args });
      return Promise.resolve({ message: { name: "R", journal_entry: "J2" } });
    },
  },
};
const page = vm.runInNewContext(lire("customize_erpnext/page/stock_entrepots/stock_entrepots.js") +
  "\nObject.create(StockEntrepots.prototype)", contexte);
vm.runInNewContext(lire("public/js/sales_order_avoir.js"), contexte);
page.ctx = { bureau: false };
page.$r = div;
page.quitterLivraison = page.ouvrirRetours = page.chargerSuivi = () => {};
const frm = { layout: { wrapper: div }, doc: { name: "C", advance_paid: 500, customer: livraison.client,
  items: [{ item_code: "F", item_name: "<Filtre>", qty: 2, rate: 10, amount: 20 }] },
  add_custom_button(label, action) { bouton = action; } };

async function verifier() {
  const html = page.carteLivraison(livraison, 0);
  assert.match(html, /Choisir les articles/);
  assert.match(html, /src="\/files\/F-10%22\.jpg"/);
  assert.doesNotMatch(html, /<Client>|<Filtre>/);
  for (const [cas, lien] of [[{ brouillon: "D" }, "brouillon"], [{ echange: true }, "fiche du BL"], [{ colis: true }, "Retour reçu"]]) {
    const carte = page.carteLivraison({ ...livraison, ...cas }, 0);
    assert.ok(carte.includes(lien));
    assert.doesNotMatch(carte, /data-livraison=/);
  }
  page.resumerRetour(livraison, [{ article: livraison.lignes[0], qty: 2 }], "Autre", "");
  assert.ok(erreur && !confirmation);
  page.resumerRetour(livraison, [{ article: livraison.lignes[0], qty: 0.125 }], "Autre", "<Note>");
  assert.equal(confirmation[3], "Valider le retour");
  assert.match(confirmation[0], /0,125 m.*Magasin/);
  assert.match(confirmation[0], /src="\/files\/F-10%22\.jpg"/);
  assert.doesNotMatch(confirmation[0], /<Note>|<Client>|<Filtre>|Autre/);
  await Promise.all([confirmation[1](), confirmation[1]()]);
  assert.equal(appels.length, 1);
  assert.equal(appels[0].method, "customization_app.retours_magasin.valider");
  assert.equal(JSON.stringify(appels[0].args.lignes), '[{"dn_detail":"L1","qty":0.125}]');
  assert.equal(appels[0].args.version, "-");

  contexte.rappeler_retours_sans_avoir(frm);
  assert.match(bandeau, /Avoir à faire.*30.000 DT/);
  assert.doesNotMatch(bandeau, /so-retour-creer/);
  assert.equal(bouton, undefined);
  assert.doesNotMatch(page.carteRetour(retour, 0), /data-avoir=|<Client>|<Filtre>/);
  page.creerAvoir(retour);
  assert.equal(dialogue, undefined);

  reponse.bureau = page.ctx.bureau = true;
  contexte.rappeler_retours_sans_avoir(frm);
  assert.match(bandeau, /so-retour-creer/);
  bouton();
  assert.equal(dialogue.fields.find((f) => f.fieldname === "amount").default, 30);
  assert.match(dialogue.fields.find((f) => f.fieldname === "info").options, /450.000 DT/);
  const carte = page.carteRetour(retour, 0);
  assert.match(carte, /30,000 DT/);
  assert.match(carte, /Dette à diminuer de.*50,000 DT/);
  assert.match(carte, /data-avoir=/);
  assert.match(carte, /Avoir · J · 20,000 DT/);          // sans droit comptable : le numéro, pas le lien
  contexte.frappe.model.can_read = () => true;
  assert.match(page.carteRetour(retour, 0), /href="\/app\/J"/);
  for (const etat of ["Facturée", "Avoir fait", "Rien à rendre", "Dette à diminuer", "Avant le suivi"]) {
    assert.doesNotMatch(page.carteRetour({ ...retour, etat }, 0), /data-avoir=/);
  }
  page.creerAvoir(retour);
  assert.equal(dialogue.fields.find((f) => f.fieldname === "amount").default, 30);
  await dialogue.primary_action({ amount: 82 });
  assert.equal(appels.length, 1);
  await dialogue.primary_action({ amount: 15 });
  assert.equal(appels[1].method, "customization_app.avoir_client.create_avoir_from_sales_order");
  assert.deepEqual({ ...appels[1].args }, { sales_order: "C", amount: 15, bl_retour: "R", deja_vu: 20, propose_vu: 30 });

  // La commande sans retour : le retour d'abord, et rien à créer tant qu'il n'est pas enregistré.
  reponse.retours = []; reponse.rappels = [];
  bouton();
  assert.equal(valeurs.raison, "");
  assert.equal(valeurs.amount, null);
  assert.ok(!dialogue.fields.some((f) => ["bl_retour", "debit_account"].includes(f.fieldname)));
  const choisir = (raison) => { valeurs.raison = raison; dialogue.fields.find((f) => f.fieldname === "raison").onchange(); };
  choisir("retour");
  assert.ok(eteint);
  assert.match(detail, /Aucun retour enregistré.*so-avoir-stock/s);
  dialogue.primary_action({ raison: "retour", amount: 5 });
  assert.equal(appels.length, 2);
  choisir("sans");
  assert.ok(!eteint);
  const liste = dialogue.fields.find((f) => f.fieldname === "articles").options;
  assert.match(liste, /Filtre.*2 × 10\.000 DT.*20\.000 DT/s);
  assert.doesNotMatch(liste, /<Filtre>/);
  coches = [{ dataset: { i: 0 } }];
  dialogue.primary_action({ raison: "sans", amount: 5, remark: " " });
  assert.equal(appels.length, 2);                          // sans motif, rien ne part
  dialogue.primary_action({ raison: "sans", amount: 5, remark: "Erreur de prix" });
  assert.equal(appels[2].args.remark, "Sans retour · 2 × F · Erreur de prix · commande C");
  assert.equal(appels[2].args.bl_retour, null);
  reponse.factures = ["FAC"]; reponse.recevoir = false;
  bouton();
  assert.match(dialogue.fields.find((f) => f.fieldname === "info").options, /Commande facturée \(FAC\)/);
  choisir("retour");
  assert.match(detail, /se corrige sur la facture/);
  assert.doesNotMatch(detail, /so-avoir-stock/);
  console.log("OK · recherche, renvois, récapitulatif, double clic, rôles, plafond et avoir sur les deux écrans");
}
verifier().catch((e) => { console.error(e); process.exitCode = 1; });
