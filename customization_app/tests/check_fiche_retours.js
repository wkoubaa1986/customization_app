// Hors site, avec le Client Script de la fixture et le vrai panneau d’historique.
const assert = require("node:assert/strict");
const vm = require("node:vm");
const lire = (f) => require("node:fs").readFileSync(require.resolve("../" + f), "utf8");
const script = JSON.parse(lire("fixtures/client_script.json")).find((r) => r.name === "Update Dashbord Client");
const retour = { name: 'R/<1>', date: "2026-12-30", commandes: ["A/B", "C"], rendu: 110,
  articles: "1 × <Filtre>", verdict: "Rien à rendre (non payée)" };
const donnees = { retours: [retour], total: 110, non_payes: 110 };
const appels = {};
let refresh, panneau, fil, filtrer;
const div = {
  0: { addEventListener() {} }, val() {}, each() {}, remove() {},
  html(v) { panneau = v; },
  find(selecteur) { return selecteur === "[data-hc-evenements]" ? { html(v) { fil = v; } } : this; },
  on(_, selecteur, fn) { if (selecteur === "[data-hc-filtre]") filtrer = fn; },
};
const contexte = {
  window: {}, document: { getElementById: () => true }, $: () => div, setTimeout() {}, flt: Number,
  frappe: {
    ui: { form: { on(dt, actions) { if (dt === "Customer") refresh = actions.refresh; } },
      Dialog: class { show() {} get_field() { return { $wrapper: div }; } } },
    router: { slug: (s) => s.toLowerCase().replaceAll(" ", "-") },
    utils: { escape_html: (s) => String(s).replaceAll("<", "&lt;").replaceAll(">", "&gt;") },
    datetime: { str_to_user: String }, format: (v) => Number(v).toFixed(3) + " DT",
    call(opts) {
      if (opts.method.endsWith("get_historique")) return Promise.resolve({ message: {
        retours: [retour], total_retours: 110, appels: [{ genre: "appel", date: "2026-12-01", titre: "Appel initial" }],
      } });
      appels[opts.method.split(".").pop()] = opts;
    },
  },
};
vm.runInNewContext(lire("public/js/historique_client.js"), contexte);
vm.runInNewContext(script.script, contexte);
const section = contexte.window.historique_retours_html;
assert.equal(section([], 0), "");
const six = Array.from({ length: 6 }, (_, i) => ({ ...retour, name: "R" + i }));
assert.doesNotMatch(section(six.slice(0, 5), 550), /<details/);
const html = section(six, 660);
assert.match(html, /Retours accordés \(6\).*660,000 TND/s);
assert.match(html, /BL de retour R4.*<details>.*BL de retour R5.*<\/details>/s);
assert.doesNotMatch(html, /<Filtre>|<details open/);

function fiche(ventes, paiements, reponse, inverser = false) {
  const vue = { indicateurs: [] };
  const frm = { doc: { name: "X" }, is_new: () => false, dashboard: {
    clear_headline() { vue.html = ""; }, set_headline_alert(v) { vue.html = v; },
    add_indicator(v) { vue.indicateurs.push(v); },
  } };
  refresh(frm);
  assert.equal(appels.pour_fiche.args.client, "X");
  const info = () => appels.get_customer_info.callback({ result: [{
    "Total des ventes": ventes, "Total des paiements": paiements, "Total des paiements en Espèces": paiements,
    avoir_used_list: [{ reference: "VENTE-1", amount: 30 }],
  }] });
  const retours = () => appels.pour_fiche.always(reponse);
  for (const fn of inverser ? [retours, info] : [info, retours]) fn();
  assert.equal(vue.indicateurs.filter((v) => v.startsWith("Total des ventes")).length, 1);
  return vue;
}

for (const ordre of [false, true]) {
  const v = fiche(150, 40, { message: donnees }, ordre);
  assert.match(v.html, /Articles rendus non payés.*-110\.000 DT/s);
  assert.match(v.html, /Totaux cohérents/);
  assert.match(v.html, /Avoirs utilisés \(1\).*VENTE-1/s);
  assert.doesNotMatch(v.html, /Montant non couvert|Solde créditeur|<Filtre>|<1>/);
  assert.ok(v.indicateurs.includes("Total des ventes: 40 د.ت"));
  assert.match(v.html, /delivery-note\/R%2F%3C1%3E/);
  assert.match(v.html, /sales-order\/A%2FB.*sales-order\/C/);
}
assert.doesNotMatch(fiche(100, 100, { message: { retours: [] } }).html, /Retours accordés/);
assert.doesNotMatch(fiche(110, 110, { message: donnees }).html, /Articles rendus non payés|Solde créditeur/);
const reste = fiche(210, 40, { message: donnees });
assert.equal((reste.html.match(/Montant non couvert/g) || []).length, 2);
assert.match(reste.html, /Montant non couvert.*60\.000 DT/s);
const panne = fiche(110, 0, null);
assert.match(panne.html, /vérification des ventes indisponible.*Détail des paiements/s);
assert.doesNotMatch(panne.html, /Montant non couvert|Totaux cohérents/);
const partiel = fiche(110, 0, { message: { retours: [retour], total: 110, indisponible: true } });
assert.match(partiel.html, /Retours accordés.*indisponible.*Détail des paiements/s);
assert.doesNotMatch(partiel.html, /Montant non couvert/);

const autre = { doc: { name: "X" }, is_new: () => false, dashboard: { clear_headline() {} } };
refresh(autre);
autre.doc.name = "Y";
appels.pour_fiche.always({ message: donnees });
appels.get_customer_info.callback({ result: [{}] }); // aucune écriture sur la nouvelle fiche

async function historique() {
  await contexte.window.ouvrir_historique_client("X");
  assert.match(panneau, /data-hc-filtre="retours"/);
  assert.ok(panneau.includes(section([retour], 110)));
  assert.match(fil, /Retour · 110,000 TND.*Rien à rendre.*Appel initial/s);
  filtrer({ currentTarget: { dataset: { hcFiltre: "retours" } } });
  assert.match(fil, /1 × &lt;Filtre&gt;.*delivery-note\/R%2F%3C1%3E/s);
  assert.doesNotMatch(fil, /Appel initial|<Filtre>/);
}
historique().catch((e) => { console.error(e); process.exitCode = 1; });
