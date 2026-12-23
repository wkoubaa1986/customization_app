// Réponses locales communes aux tests Node et Chromium.
if (typeof window !== "undefined") {

  window.calls = [];
  window.timers = new Map();
  let number = 0;
  window.setTimeout = (fn, delay) => { timers.set(++number, {fn, delay}); return number; };
  window.clearTimeout = id => timers.delete(id);
  window.tick = async () => {
    const [[id, {fn}]] = timers;
    timers.delete(id);
    await fn();
  };
  window.unit = {article: "A", facteur: "10", ancienne_unite: "100 Gram", nouvelle_unite: "Kg",
    motif: "Correction", historique_equivalent: {"Unité": 2}, alertes: ["Attention"], refus: [],
    lignes: {"Facture": 1}, stock: [{entrepot: "Principal", avant: "10", apres: "1"}],
    prix: [{liste: "Vente", avant: "1.5", apres: "15"}]};
  window.current = {session: "AS-1", titre: "Lot", source: "Test", etat: "En revue", revision: 1, review_hash: "1",
    compte_partage: true, peut_valider: true, peut_reprendre: true, peut_abandonner: true,
    changements: [{doctype:"Item", name:"A", field:"description", id:"a"}],
    revue: {plan: {unites: [unit, {...unit, article: "B", facteur:"1"}]}}};
  window.confirm = () => true;
  window.frappe = {
    ready: fn => fn(),
    call: async ({method, args}) => {
      const name = method.split(".").pop();
      calls.push(name);
      if (name === "mes_sessions_articles") return {message: [structuredClone(current)]};
      if (name === "voir_session_articles") {
        if (window.unavailable) throw Error("Lecture impossible");
        const message = structuredClone(current);
        if (window.waitNext) {
          window.waitNext = false;
          await new Promise(resolve => { window.release = resolve; });
        }
        return {message};
      }
      if (name === "reprendre_session_articles") {
        current.etat = "Ouverte"; current.peut_reprendre = false;
        throw Error("Échec simulé");
      }
      if (name === "preparer_revue_articles") {
        current.etat = "En revue"; current.peut_reprendre = true;
        return {message: current};
      }
      if (name === "abandonner_session_articles" && current.peut_abandonner && args.session === current.session) {
        current.etat = "Abandonnee"; current.peut_abandonner = current.peut_reprendre = false;
        return {message: current};
      }
      throw Error("Appel inattendu");
    }
  };

}
// Node uniquement — node tests/check_sessions_articles_refresh.js
async function test() {
  const assert = require("node:assert/strict");
  const vm = require("node:vm");
  const fs = require("node:fs");
  const path = require("node:path");
  class Element {
    constructor(tag) {
      this.tag = tag;
      this.children = [];
      this.style = {};
    }
    append(...items) { this.children.push(...items); }
    replaceChildren(...items) { this.children = items; }
    insertCell() { const cell = new Element("td"); this.append(cell); return cell; }
    insertRow() { const row = new Element("tr"); this.append(row); return row; }
    createTHead() { return new Element("thead"); }
    createTBody() { return new Element("tbody"); }
    createCaption() { return new Element("caption"); }
    setAttribute() {}
    querySelector(tag) { return this.children.find(e => e.tag === tag); }
    addEventListener(name, fn) { this[name] = fn; }
  }
  const template = fs.readFileSync(path.join(__dirname, "../www/sessions-articles.html"), "utf8");
  const nodes = Object.fromEntries([...template.matchAll(/id="(as-[a-z-]+)"/g)].map(m => [m[1], new Element(m[1])]));
  nodes["as-diff"].append(new Element("tbody"));
  const doc = Object.assign(new Element("document"), {getElementById: id => nodes[id], createElement: tag => new Element(tag)});
  const context = vm.createContext({document: doc, structuredClone, URLSearchParams, location:{search:"?session=AS-1"},
    addEventListener(name, fn) { context[name] = fn; },
    Option: class { constructor(text, value) { this.textContent = text; this.value = value; } }});
  context.window = context;
  const mock = fs.readFileSync(__filename, "utf8");
  const script = fs.readFileSync(path.join(__dirname, "../public/js/sessions_articles.js"), "utf8");
  const wait = () => new Promise(resolve => setImmediate(resolve));
  vm.runInContext(mock, context);
  vm.runInContext(script, context);
  await wait();
  const status = nodes["as-status"], blocks = nodes["as-unit-data"], actions = nodes["as-actions"];
  const button = label => actions.children.find(b => b.textContent.startsWith(label));
  const option = () => nodes["as-list"].children[0].children[1].textContent;
  const {current, timers} = context;
  assert.match(option(), /Compte partagé/);
  assert.match(status.textContent, /Compte partagé/);
  assert.ok(button("Valider") && button("Reprendre") && button("Abandonner"));
  assert.ok(!button("Partager") && !button("Purger"));
  current.peut_valider = false;
  await context.tick();
  assert.ok(!button("Valider"));
  current.peut_valider = true;
  await context.tick();
  assert.equal(blocks.children.length, 2);
  assert.ok(blocks.children.every(b => b.open));
  assert.match(blocks.children[0].children[0].textContent, /2 lignes historiques/);
  assert.equal([...timers.values()][0].delay, 15000);
  const box = nodes["as-diff"].children[0].children[0].children[0].children[0];
  box.checked = false;
  box.onchange();
  await context.tick();
  assert.ok(button("Valider").disabled);
  current.etat = "Approuvee";
  await context.tick();
  assert.match(option(), /Approuvée/);
  assert.match(status.textContent, /Approuvée/);
  assert.ok(button("Abandonner"));
  current.peut_abandonner = false;
  await context.tick();
  assert.ok(!button("Abandonner") && button("Publier"));
  current.etat = "Ouverte";
  current.peut_abandonner = true;
  current.peut_reprendre = false;
  await button("Publier").onclick();
  assert.ok(!button("Publier") && !context.calls.includes("publier_session_articles"));
  assert.ok(button("Abandonner"));
  assert.match(status.textContent, /Ouverte/);
  await button("Préparer la revue").onclick();
  assert.match(option(), /En revue/);
  await button("Reprendre").onclick();
  assert.match(nodes["as-message"].textContent, /Échec simulé/);
  assert.match(option(), /Ouverte/);
  assert.match(status.textContent, /Ouverte/);
  current.etat = "Approuvee";
  current.revue.plan = {unite:context.unit};
  doc.visibilitychange();
  await wait();
  assert.equal(blocks.children.length, 1);
  assert.ok(button("Publier") && !button("Reprendre"));
  context.unavailable = true;
  context.focus();
  await wait();
  assert.ok(!button("Publier") && nodes["as-detail"].hidden);
  context.unavailable = false;
  current.revue.plan = {unites:Array.from({length:20}, (_,i) => ({...context.unit, article:"Lot "+i}))};
  context.focus();
  await wait();
  assert.equal(blocks.children.length, 20);
  assert.ok(blocks.children.every(b => !b.open));
  context.waitNext = true;
  context.focus();
  current.etat = "Publiee";
  current.peut_abandonner = false;
  context.focus();
  context.release();
  await wait();
  assert.match(status.textContent, /Publiée/);
  assert.match(option(), /Publiée/);
  assert.ok(button("Préparer l’annulation") && !button("Purger"));
  assert.ok(!button("Publier") && !button("Abandonner") && !timers.size);
  current.etat = "Approuvee";
  current.peut_abandonner = true;
  context.focus();
  await wait();
  context.confirm = () => false;
  await button("Abandonner").onclick();
  assert.ok(!context.calls.includes("abandonner_session_articles"));
  context.confirm = () => true;
  await button("Abandonner").onclick();
  assert.match(status.textContent, /Abandonnée/);
  assert.ok(!button("Abandonner") && !timers.size);
  console.log("OK · 1, 2 et 20 articles, sélection, échec, retour, réponse tardive, arrêt, publication et abandon humain.");
}
if (typeof window === "undefined") test().catch(error => { console.error(error); process.exitCode = 1; });
