/** Async widget regressions using mocked API promises; no site or network access.
 * Real Desk route visibility and DOM interactions are covered by
 * check_pilotage_assistant_ui_dev.py. Run this file directly with Node.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const sourcePath = path.resolve(__dirname, '../public/js/stock_achats_assistant.js');
const source = fs.readFileSync(sourcePath, 'utf8');
let requests = [];
const frappe = { boot: { stock_achats_assistant_allowed: true }, call(options) { let resolve, reject; const promise = new Promise((done, fail) => { resolve = done; reject = fail; }); requests.push({ options, resolve, reject, promise }); return promise; } };
const window = { customization_app: {} };
vm.runInNewContext(source, { frappe, window, $() {}, URLSearchParams, URL });
const Assistant = window.customization_app.StockAchatsAssistant;
function setup() {
  requests = [];
  const a = Object.create(Assistant.prototype);
  Object.assign(a, { dashboard: { data: {}, imports: { data: null } }, selection: {}, expanded: false, unread: false, status: null, statusBusy: false, statusPromise: null, busy: false, confirming: false, viewEpoch: 0, routeActive: true, asks: [], focused: 0,
    routeKey: "pilotage", activate() {}, context() { return { screen: "pilotage", ...this.selection }; }, onPage() { return this.routeActive; }, isVisible() { return this.routeActive && this.expanded; }, syncChrome() {}, render() {}, focusInput() { this.focused++; },
    async ask(question) { this.asks.push({ question, selection: { ...this.selection } }); }
  });
  return a;
}
function leaveAndReturn(a) { a.routeActive = false; a.viewEpoch++; a.routeActive = true; }
function resolveStatus() { assert.equal(requests.length, 1); assert.equal(requests[0].options.silent, true); requests[0].resolve({ message: { enabled: true, available: true } }); }
(async () => {
  {
    const a = setup(); const loading = a.loadStatus();
    const opening = a.open({ item_code: 'DEMO-A' }, 'Explain A');
    assert.equal(a.selection.item_code, 'DEMO-A');
    assert.equal(requests.length, 1);
    resolveStatus(); await Promise.all([loading, opening]);
    assert.equal(a.asks.length, 0); assert.equal(a.draft, 'Explain A');
    assert.equal(a.statusBusy, false); assert.equal(a.statusPromise, null);
    console.log('PASS: initial status request is shared and selected draft is preserved without an AI request');
  }
  {
    const a = setup(); const opening = a.open({ item_code: 'DEMO-A' }, 'Explain A');
    leaveAndReturn(a); resolveStatus(); await opening;
    assert.equal(a.asks.length, 0); assert.equal(a.focused, 0);
    console.log('PASS: leave/return invalidates pending automatic question');
  }
  {
    const a = setup(); const opening = a.open();
    leaveAndReturn(a); resolveStatus(); await opening;
    assert.equal(a.focused, 0);
    console.log('PASS: leave/return invalidates pending focus');
  }
  {
    const a = setup(); const first = a.open({ item_code: 'DEMO-A' }, 'Explain A');
    const last = a.open({ item_code: 'DEMO-B' }, 'Explain B');
    resolveStatus(); await Promise.all([first, last]);
    assert.equal(a.asks.length, 0); assert.equal(a.draft, 'Explain B'); assert.equal(a.selection.item_code, 'DEMO-B');
    console.log('PASS: latest explicit selection wins without a second status request');
  }
  {
    const a = setup(); const first = a.open({ item_code: 'DEMO-A' }, 'Explain A');
    a.minimize(); const latest = a.open();
    resolveStatus(); await Promise.all([first, latest]);
    assert.equal(a.asks.length, 0); assert.equal(a.focused, 1);
    console.log('PASS: minimize/reopen does not revive an earlier automatic question');
  }
  {
    const a = setup(); a.expanded = true;
    let resolve, opened = 0;
    a.dashboard.loadImports = () => new Promise(done => resolve = done);
    a.dashboard.showImportSources = () => opened++;
    const nav = a.navigate({ kind: 'navigate', target: 'sources' });
    leaveAndReturn(a); a.dashboard.imports.data = {}; resolve(); await nav;
    assert.equal(opened, 0);
    console.log('PASS: delayed navigation is discarded after leave/return');
  }
  {
    const a = setup();
    a.messages = [{ role: 'user', text: 'Explique ce stock' },
      { role: 'assistant', text: 'Réponse déjà reçue', cost: { estimated_usd: 0.0012, usage_unknown: false } }];
    const savedMessages = JSON.stringify(a.messages), savedHistory = JSON.stringify(a.history());
    const initial = a.loadStatus();
    requests[0].resolve({ message: { enabled: true, available: true,
      usage: { currency: 'USD', month: { scope: 'user', accounted_usd: 0.12 } } } });
    await initial;
    assert.equal(a.costsSummary(), 'Mes appels ce mois : 0,1200 USD');
    const refresh = a.loadStatus();
    assert.equal(requests.length, 2); assert.equal(a.statusBusy, true);
    requests[1].reject(new Error('Status refresh unavailable')); await refresh;
    assert.equal(a.status, null); assert.equal(a.usage, null);
    assert.equal(a.costsSummary(), 'Coût indisponible');
    assert.equal(a.statusBusy, false); assert.equal(a.statusPromise, null);
    assert.ok(a.error.includes('réessayer'));
    assert.equal(JSON.stringify(a.messages), savedMessages);
    assert.equal(JSON.stringify(a.history()), savedHistory);
    const retry = a.loadStatus();
    assert.equal(requests.length, 3); assert.equal(a.statusBusy, true);
    requests[2].resolve({ message: { enabled: true, available: true,
      usage: { currency: 'USD', month: { scope: 'user', accounted_usd: 0.15 } } } });
    await retry;
    assert.equal(a.available(), true); assert.equal(a.error, '');
    assert.equal(a.costsSummary(), 'Mes appels ce mois : 0,1500 USD');
    assert.equal(a.statusBusy, false); assert.equal(a.statusPromise, null);
    assert.equal(JSON.stringify(a.messages), savedMessages);
    console.log('PASS: failed status refresh clears stale totals, preserves message costs and permits retry');
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
