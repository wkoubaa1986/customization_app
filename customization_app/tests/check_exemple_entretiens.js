// node tests/check_exemple_entretiens.js — aucune base ni connexion au réseau.
const assert = require("node:assert/strict");
const vm = require("node:vm");
const fs = require("node:fs");
const path = require("node:path");
const source = fs.readFileSync(path.join(__dirname, "../blocs_html/priorites_appels.js"), "utf8");

async function chargerBloc(dev, recherche, active = false) {
  const appels = [], elements = {};
  const resultat = {appels, elements};
  const zone = {
    html(html) { resultat.contenu = html; },
    find() { return { on(_, fn) { resultat.choisir = (verdict, ligne = 0) =>
      fn.call({dataset: {verdict, ligne}}); } }; }
  };
  const frappe = {
    boot: {developer_mode: dev},
    utils: {escape_html: String},
    datetime: {
      get_today: () => "2026-12-12",
      add_days(jour, delai) {
        assert.equal(delai, 2);
        return "2026-12-14T00:00:00+01:00";
      },
      str_to_user: String
    },
    ui: {Dialog: class {
      constructor() { this.fields_dict = {liste: {$wrapper: zone}}; }
      set_secondary_action(fn) { resultat.recommencer = fn; }
      set_secondary_action_label() {}
      show() {}
    }},
    async call({method}) {
      appels.push(method);
      return {message: {files: [], autres: [], entretiens: active ? [] : null}};
    }
  };
  const root = {
    querySelector(s) { return elements[s] ??= {}; },
    addEventListener() {}
  };
  vm.runInNewContext(source, {
    frappe, root_element: root, URLSearchParams, window: {location: {search: recherche}},
    setInterval() { resultat.minuterie = true; }
  });
  await new Promise(resolve => setImmediate(resolve));
  return resultat;
}

(async () => {
  const lien = "?exemple_entretiens=1";
  const essai = await chargerBloc(1, lien);
  assert.match(essai.contenu, /Clients fictifs/);
  assert.match(essai.elements[".pa-actions"].innerHTML, /Rendez-vous à confirmer · 3/);
  for (const type of ["Entretien", "Installation", "Réparation"]) assert.ok(essai.contenu.includes(type));
  assert.match(essai.contenu, /2026-12-14 à 14:00/);
  assert.doesNotMatch(essai.contenu, /href=|tel:/);
  for (const verdict of ["À déplacer", "Ne répond pas", "Annule"]) {
    await essai.choisir(verdict);
    assert.ok(essai.contenu.includes("✓ " + verdict));
    assert.match(essai.elements[".pa-actions"].innerHTML, /confirmer · 3/);
  }
  await essai.choisir("Confirmé");
  assert.doesNotMatch(essai.contenu, /Inès/);
  assert.match(essai.elements[".pa-actions"].innerHTML, /confirmer · 2/);
  await essai.choisir("Confirmé");
  await essai.choisir("Confirmé");
  assert.match(essai.contenu, /Aucun rendez-vous/);
  essai.recommencer();
  assert.match(essai.contenu, /Inès/);
  assert.deepEqual(essai.appels, []);
  assert.ok(!essai.minuterie);
  for (const [dev, recherche, active] of [[0, lien, false], [1, "", false], [1, "", true]]) {
    const bloc = await chargerBloc(dev, recherche, active);
    assert.deepEqual(bloc.appels, ["customization_app.tableau_appels.get_priorites"]);
    assert.equal(bloc.contenu, undefined);
    const boutons = bloc.elements[".pa-actions"].innerHTML;
    assert.equal(boutons.includes('data-act="exemple"'), Boolean(dev && !active));
    assert.equal(boutons.includes('data-act="entretiens"'), active);
  }
  console.log("OK — essai isolé, samedi pour lundi, quatre résultats, réinitialisation et bloc habituel.");
})().catch(err => { console.error(err); process.exitCode = 1; });
