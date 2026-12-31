// Dialogue « Facturer maintenant ». Hors site, sans navigateur et sans envoi.
const assert = require("node:assert/strict");
const fs = require("node:fs"), path = require("node:path"), vm = require("node:vm");
const source = fs.readFileSync(path.join(__dirname, "../customize_erpnext/page/clients_b2b/clients_b2b.js"), "utf8");
const escape_html = s => String(s).replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll('"', "&quot;");
const appels = [], messages = [];
let dialogue, apercu, retour;
class Dialogue {
  constructor({fields}) {
    this.fields_dict = {apercu: {$wrapper: {html: h => { this.html = h; }}}};
    const caseEnvoi = fields.find(f => f.fieldname === "envoyer");
    if (caseEnvoi) {
      this.envoyer = caseEnvoi.default;
      this.fields_dict.envoyer = {$input: {on: (ev, fn) => { this.changer = fn; }}};
    }
  }
  show() { dialogue = this; }
  hide() { this.ferme = true; }
  get_value(k) { return this[k]; }
  set_primary_action(libelle, action) { this.libelle = libelle; this.confirmer = action; }
  get_primary_btn() { return {prop: (cle, v) => { this[cle] = v; }, text: v => { this.libelle = v; }}; }
}
const ctx = vm.createContext({window: {}, format_currency: n => n.toFixed(3) + " TND",
  frappe: {pages: {"clients-b2b": {}}, ui: {Dialog: Dialogue}, utils: {escape_html},
    datetime: {str_to_user: s => s.split("-").reverse().join("/")}, msgprint: m => messages.push(m),
    call: async o => {
      appels.push(o);
      assert.equal(o.type, "POST");
      if (o.method.endsWith(".apercu_facture_mensuelle")) return {message: apercu};
      if (retour instanceof Error) throw retour;
      return {message: retour};
    }
  }});
vm.runInContext(source, ctx);
const client = "Nom <client>";
const exemple = {client, date: "2027-01-03", pris: [{bl: "BL1", date: "2027-01-02", montant: 60}],
  ecartes: [{bl: "BL2", date: "2027-01-01", motif: "Commande clôturée"}],
  remise: 5, ttc: 55, paye: 25, reste: 30, credit: 10, email: "pro@example.com", mobiles: ["20000000"], empreinte: "version"};
const ouvrir = async changements => {
  dialogue = null;
  apercu = {...exemple, ...changements};
  await ctx.facturer_client_pro(client);
  return dialogue;
};
(async () => {
  for (const valeur of [true, "Oui", false, "Non", null]) {
    const ligne = ctx.plafond_ligne_html({client, facture_mensuelle: valeur});
    assert.equal(ligne.includes("🧾 Facturer maintenant"), valeur === "Oui" || valeur === true);
    assert(!ligne.includes("<client>"));
  }
  const aucun = await ouvrir({pris: [], empreinte: null});
  assert.match(aucun.html, /Rien à facturer/);
  assert.match(aucun.html, /Commande clôturée/);
  assert(!aucun.confirmer);
  const avec = await ouvrir();
  assert.equal(avec.envoyer, 1);
  assert.equal(avec.libelle, "Valider et envoyer");
  assert(avec.html.indexOf("55.000 TND") < avec.html.indexOf("<details"));
  assert(!avec.html.includes("details open") && !avec.html.includes("<client>"));
  for (const t of ["BL1", "02/01/2027", "60.000", "BL2", "Remise", "Déjà payé", "Reste à payer", "deuxième facture",
    "20000000", "pro@example.com", "définitivement"]) assert(avec.html.includes(t), t);
  retour = {facture: "INV/1", numero: "FAC-01-2027-00001", ttc: 55, email: exemple.email, mobiles: exemple.mobiles};
  await Promise.all([avec.confirmer({envoyer: 1}), avec.confirmer({envoyer: 1})]);
  assert.equal(appels.filter(o => o.method.endsWith(".facturer_maintenant")).length, 1);
  assert.deepEqual({...appels.at(-1).args}, {client, empreinte: "version", envoyer: 1});
  assert.match(messages.at(-1).message, /sales-invoice\/INV%2F1/);
  assert.match(messages.at(-1).message, /20000000/);
  const sansAdresse = await ouvrir({email: ""});
  assert(!sansAdresse.fields_dict.envoyer);
  assert.match(sansAdresse.html, /Aucun SMS/);
  retour = {...retour, email: "", mobiles: []};
  await sansAdresse.confirmer({});
  assert.equal(appels.at(-1).args.envoyer, 0);
  assert.match(messages.at(-1).message, /sans envoi/);
  const sansEnvoi = await ouvrir();
  sansEnvoi.envoyer = 0;
  sansEnvoi.changer();
  assert.equal(sansEnvoi.libelle, "Valider sans envoi");
  retour = {erreur: "Aperçu périmé"};
  await sansEnvoi.confirmer({envoyer: 0});
  assert.equal(appels.at(-1).args.envoyer, 0);
  assert.equal(messages.at(-1).message, "Aperçu périmé");
  retour = new Error("Trace technique");
  await (await ouvrir()).confirmer({envoyer: 1});
  assert(!messages.at(-1).message.includes("technique"));
  assert.match(messages.at(-1).message, /Vérifiez les factures/);
  console.log("Clients Pro · dialogue de facturation mensuelle OK");
})().catch(err => { console.error(err); process.exitCode = 1; });
