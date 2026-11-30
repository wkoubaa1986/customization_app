/** Shared assistant regressions against its real class/adapters. All APIs and Desk are mocked. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(path.resolve(__dirname, '../public/js/stock_achats_assistant.js'), 'utf8');
const esc = value => String(value == null ? '' : value).replace(/[&<>"']/g, c => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' })[c]);
function fixture(initial = ['Form', 'Purchase Invoice', 'PI-1'], allowed = true) {
  let route = initial, mounts = 0;
  const calls = [], routes = [], timers = [], opened = [];
  const document = { body: {}, documentElement: { clientWidth: 1200 } };
  const window = { customization_app: {}, locals: {}, innerHeight: 900, location: { origin: 'https://dev.invalid' } };
  const frappe = { boot: { stock_achats_assistant_allowed: allowed }, pages: {}, route_options: null, get_route: () => route,
    utils: { escape_html: esc, get_form_link: (dt, name) => '/app/' + dt.toLowerCase().replace(/ /g, '-') + '/' + encodeURIComponent(name) },
    set_route(...value) { routes.push(value); route = value; },
    model: { new_names: {}, sync(doc) { assert.equal(doc.__islocal, 1); const copy = { ...doc, name: doc.name || 'new-purchase-order-test' }; opened.push(copy); (window.locals[doc.doctype] ||= {})[copy.name] = copy; return [copy]; } },
    call(options) { return new Promise((resolve, reject) => calls.push({ options, resolve, reject })); }
  };
  const $ = value => {
    if (typeof value === 'function') return;
    return { 0: value, length: 1, is: () => !!value?.visible, find: selector => ({
      val: () => value?.values?.[selector] || '', is: () => value?.visibleSelectors?.[selector] !== false,
    }) };
  };
  vm.runInNewContext(source, { window, document, frappe, $, URL, URLSearchParams,
    setTimeout: fn => { timers.push(fn); return timers.length; } });
  const api = window.customization_app.stock_achats_assistant, Class = window.customization_app.StockAchatsAssistant;
  Class.prototype.mount = () => mounts++;
  const assistant = api.get();
  if (assistant) Object.assign(assistant, { render() {}, syncChrome() {}, focusInput() { this.focuses = (this.focuses || 0) + 1; },
    isVisible() { return this.onPage() && this.expanded; } });
  const form = (doctype, name, extra = {}) => { route = ['Form', doctype, name]; window.cur_frm = { doc: { doctype, name, ...extra }, wrapper: {} }; };
  if (initial[0] === 'Form') form(initial[1], initial[2]);
  const page = (name, extra = {}) => { route = [name]; return frappe.pages[name] = { nodeType: 1, visible: true, values: {}, ...extra }; };
  return { api, Class, assistant, calls, routes, opened, window, frappe, form, page, timers,
    route(value) { route = value; }, mounts: () => mounts,
    async settle(method, result) { const call = calls.findLast(c => c.options.method.endsWith('.' + method)); assert.ok(call); call.resolve({ message: result }); await Promise.resolve(); await Promise.resolve(); } };
}
function activated(f) { f.assistant.activate(); return f.assistant; }
const action = (target, extra = {}) => ({ kind: 'navigate', target, ...extra });

test('only stock pages and the matching loaded stock/purchase form supply context', () => {
  const f = fixture();
  f.form('Purchase Invoice', 'PI-1', { supplier: 'Fournisseur A', grand_total: 999, bank_account: 'secret' });
  let context = f.api.inspectRoute().context;
  assert.equal(context.screen, 'purchase_invoice'); assert.equal(context.supplier, 'Fournisseur A');
  assert.equal(context.grand_total, undefined); assert.equal(context.bank_account, undefined);
  f.route(['Form', 'Purchase Invoice', 'PI-2']); assert.equal(f.api.inspectRoute(), null);
  for (const route of [['studio-emballage', 'EMB-1'], ['documents-produit'], ['Form', 'Customer', 'C-1'], ['stock']]) {
    f.route(route); assert.equal(f.api.inspectRoute(), null);
  }
  f.form('Item', 'SERVICE', { is_stock_item: 0 }); assert.equal(f.api.inspectRoute(), null);
  f.form('Item', 'ARTICLE', { is_stock_item: 1 }); assert.equal(f.api.inspectRoute().context.item_code, 'ARTICLE');
});

test('stock adapter preserves warehouse/date filters and the selected inventory identity', () => {
  const f = fixture();
  const wrapper = f.page('stock-entrepots', { values: { '#se-o-recherche': 'Pompe' }, se: {
    pret: true, onglet: 'sorties', sensMvt: 'entrees', entrepot: 'Hall', periodeDates: () => ['2026-11-01', '2026-11-30'], negatifs: true, reappro: true, jamaisComptes: true
  } });
  let context = f.api.inspectRoute().context;
  assert.equal(context.filters.search, 'Pompe'); assert.equal(context.filters.warehouse, 'Hall');
  assert.equal(context.filters.direction, 'entrees');
  for (const key of ['negative_only', 'replenishment_only', 'never_counted_only']) assert.equal(context.filters[key], true); assert.equal(context.filters.date_from, '2026-11-01'); assert.equal(context.filters.status, 'negatifs');
  Object.assign(wrapper.se, { onglet: 'inventaire', feuilleInv: 'INV-1' });
  context = f.api.inspectRoute().context;
  assert.equal(context.screen, 'inventory'); assert.equal(context.doctype, 'Inventaire Magasin'); assert.equal(context.name, 'INV-1');
  wrapper.se.pret = false; assert.equal(f.api.inspectRoute().ready, false);
});

test('caisse adapter includes only the purchase guidance screen, no sales or payment contents', () => {
  const f = fixture(); f.page('caisse-journaliere', { rcj: { data: { sales: 'private', cash: 100 } }, values: { '#supplier': 'unconfirmed' } });
  assert.equal(JSON.stringify(f.api.inspectRoute().context), '{"screen":"caisse","filters":{}}');
});

test('one instance preserves discussion, draft and position while route-specific selection clears', () => {
  const f = fixture(), a = activated(f);
  a.messages.push({ role: 'user', text: 'Question conservée' }); a.draft = 'Brouillon'; a.position = { left: 50, top: 80 };
  a.selection = { item_code: 'OLD' }; const epoch = a.viewEpoch;
  f.form('Purchase Order', 'PO-1'); a.activate();
  assert.equal(f.api.get(), a); assert.equal(f.mounts(), 1); assert.ok(a.viewEpoch > epoch);
  assert.equal(a.messages[0].text, 'Question conservée'); assert.equal(a.draft, 'Brouillon'); assert.equal(a.position.left, 50);
  assert.equal(Object.keys(a.selection).length, 0); assert.equal(a.context().screen, 'purchase_order');
  f.route(['studio-emballage', 'EMB-1']); a.activate(); assert.equal(a.onPage(), false);
  assert.ok(f.calls.every(c => /\.(status|reminders)$/.test(c.options.method)), 'Route changes never ask the AI');
});

test('a status response from the previous screen cannot replace current capabilities', async () => {
  const f = fixture(), a = activated(f);
  const old = f.calls.find(c => c.options.method.endsWith('.status'));
  f.form('Purchase Order', 'PO-1'); a.activate();
  await f.settle('status', { enabled: true, available: true, capabilities: ['current'] });
  old.resolve({ message: { enabled: false, available: false, capabilities: ['old'] } }); await Promise.resolve();
  assert.equal(a.status.capabilities[0], 'current'); assert.equal(a.statusKey, a.routeKey);
  assert.equal(a.statusBusy, false);
});

test('reminders are free reads, stale results are dropped and limited results are identified', async () => {
  const f = fixture(), a = activated(f);
  const old = f.calls.find(c => c.options.method.endsWith('.reminders'));
  f.form('Purchase Receipt', 'PR-1'); a.activate();
  await f.settle('reminders', { items: [{ id: 'x', label: '<img>', detail: 'À vérifier', doctype: 'Purchase Invoice', name: 'PI-3', document_label: 'Facture fournisseur',
    metadata: [{ label: 'Fournisseur', value: '<svg onload=evil()>' }, { label: 'Date comptable', value: '30/11/2026' }] }], counts: { pending: 1 }, limited: true });
  old.resolve({ message: { items: [{ doctype: 'Purchase Invoice', name: 'OLD' }] } }); await Promise.resolve();
  assert.equal(a.reminderItems[0].name, 'PI-3'); a.remindersOpen = true;
  assert.match(a.reminderListHTML(), /Sélection de pièces à traiter/); assert.match(a.reminderListHTML(), /pas un total global/);
  assert.ok(a.reminderListHTML().includes('&lt;img&gt;')); assert.ok(!a.reminderListHTML().includes('<img>'));
  assert.match(a.reminderListHTML(), /Facture fournisseur/); assert.match(a.reminderListHTML(), /<strong>PI-3<\/strong>/);
  assert.match(a.reminderListHTML(), /Fournisseur/); assert.match(a.reminderListHTML(), /30\/11\/2026/);
  assert.ok(a.reminderListHTML().includes('&lt;svg onload=evil()&gt;')); assert.ok(!a.reminderListHTML().includes('<svg'));
  assert.match(a.reminderListHTML(), /href="\/app\/purchase-invoice\/PI-3"/);
  a.reminderItems = []; assert.ok(!a.reminderListHTML().includes('Aucune pièce à traiter'));
});

test('Guide-moi selects its document and prepares text without an AI call or inherited supplier', () => {
  const f = fixture(); f.form('Purchase Order', 'PO-1', { supplier: 'OLD-SUPPLIER' }); const a = activated(f);
  a.reminderItems = [{ doctype: 'Purchase Invoice', name: 'PI-OTHER' }]; const before = f.calls.length;
  a.guideReminder(0);
  assert.equal(a.context().name, 'PI-OTHER'); assert.equal(a.context().supplier, undefined);
  assert.equal(a.context().screen, 'purchase_invoice'); assert.match(a.draft, /PI-OTHER/); assert.equal(f.calls.length, before);
});

test('navigation validates page/doctype/name and never accepts action URLs or prototype names', () => {
  const f = fixture(), a = f.assistant;
  assert.equal(a.navigationHref(action('page', { page: 'zones-magasin' })), '/app/zones-magasin');
  for (const page of ['https://evil.invalid', 'studio-emballage', '__proto__']) assert.equal(a.navigationHref(action('page', { page })), '');
  assert.equal(a.navigationHref(action('document', { doctype: 'Purchase Invoice', name: 'PI/1?<>' })), '/app/purchase-invoice/PI%2F1%3F%3C%3E');
  assert.equal(a.navigationHref(action('document', { doctype: 'User', name: 'Administrator' })), '');
  assert.equal(a.navigationHref(action('new_document', { doctype: 'Stock Entry' })), '');
  assert.equal(a.navigationHref(action('document', { doctype: 'Purchase Order', name: 'PO-1', url: 'javascript:evil()' })), '/app/purchase-order/PO-1');
});

function proposal(a) {
  a.expanded = true; // The user opened the panel before confirming the proposal.
  a.messages = [{ role: 'assistant', text: 'Vérifier', proposal: { kind: 'stock_achats_operation', token: 'token', changes: [], expiresAt: Date.now() + 60000 } }];
  return a.messages[0].proposal;
}
test('late confirmation retains an unsaved draft without navigating a newly opened screen', async () => {
  const f = fixture(), a = activated(f), p = proposal(a);
  const confirming = a.confirm(0); const call = f.calls.find(c => c.options.method.endsWith('.confirm'));
  assert.equal(call.options.args.kind, 'stock_achats_operation');
  f.form('Purchase Receipt', 'PR-2'); a.activate();
  call.resolve({ message: { status: 'applied', open_form: { doctype: 'Purchase Order', doc: { doctype: 'Purchase Order', __islocal: 1, docstatus: 0 } } } });
  await confirming;
  assert.equal(f.routes.length, 0); assert.equal(p.state, 'applied'); assert.ok(p.openForm);
  a.openPreparedDraft(0); assert.equal(f.opened.length, 1); assert.equal(f.routes[0][1], 'Purchase Order');
  assert.match(p.receipt, /pas enregistré/);
  assert.match(a.proposalHTML(p, 0), /Brouillon à vérifier/);
  const localName = p.draftLocalName;
  f.form('Purchase Order', localName); a.activate();
  f.window.locals['Purchase Order'][localName].supplier = 'User edited';
  a.openPreparedDraft(0);
  assert.equal(f.opened.length, 1); assert.equal(f.window.locals['Purchase Order'][localName].supplier, 'User edited');
  f.frappe.model.new_names[localName] = 'PO-SAVED';
  delete f.window.locals['Purchase Order'][localName];
  a.openPreparedDraft(0);
  assert.equal(f.opened.length, 1, 'reopening never resyncs the original draft');
  assert.deepEqual(f.routes.at(-1), ['Form', 'Purchase Order', 'PO-SAVED']);
});

test('confirmation navigation permits native lists and opens cached stock inventory once', () => {
  const f = fixture(), a = activated(f);
  a.openResultRoute({ route: ['List', 'Facture Achat a Saisir'] }); assert.equal(f.routes[0][0], 'List');
  let shown = 0; f.page('stock-entrepots', { se: { pret: true, onglet: 'solde', periodeDates: () => [], montrer(tab) { shown++; this.onglet = tab; } } });
  a.activate(); a.openResultRoute({ route: ['stock-entrepots'], route_options: { onglet: 'inventaire', dangerous: 'ignored' } });
  a.activate(); a.activate(); assert.equal(shown, 1); assert.equal(f.frappe.route_options.dangerous, undefined);
  const before = f.routes.length; a.openResultRoute({ route: ['List', 'User'] }); a.openResultRoute({ route: ['https://evil.invalid'] });
  assert.equal(f.routes.length, before);
});

test('Pilotage callbacks cannot reopen its selection after moving to another stock form', async () => {
  const f = fixture(), a = f.assistant;
  const bridge = f.api.registerPilotage({});
  await bridge.open({ item_code: 'STALE' }, 'Old context');
  assert.equal(a.selection.item_code, undefined); assert.equal(f.calls.length, 0);
  assert.equal(bridge.onPage(), false); assert.equal(bridge.messages, a.messages);
});

// The operation may finish after the user has moved: preserve the approved route without a late jump.
test('a late list confirmation keeps a safe explicit reopening button and truthful outcome', async () => {
  const f = fixture(), a = activated(f), p = proposal(a);
  const pending = a.confirm(0), call = f.calls.find(c => c.options.method.endsWith('.confirm'));
  f.form('Purchase Receipt', 'PR-2'); a.activate();
  call.resolve({ message: { status: 'applied', route: ['List', 'Facture Achat a Saisir'] } });
  await pending;
  assert.equal(f.routes.length, 0); assert.match(a.proposalHTML(p, 0), /Parcours à ouvrir/);
  assert.doesNotMatch(a.proposalHTML(p, 0), /enregistrée/);
  a.openConfirmedRoute(0);
  assert.deepEqual(f.routes.at(-1), ['List', 'Facture Achat a Saisir']);
  assert.match(a.proposalHTML(p, 0), /Parcours ouvert/);
});


test('only an explicit true server boot flag can construct or activate the assistant', async () => {
  for (const allowed of [false, undefined, null, 0, 1, 'true']) {
    const f = fixture(['Form', 'Purchase Invoice', 'PI-1'], allowed === undefined ? false : allowed);
    if (allowed === undefined) delete f.frappe.boot.stock_achats_assistant_allowed;
    assert.equal(f.api.isAllowed(), false); assert.equal(f.api.get(), null);
    assert.equal(f.api.inspectRoute(), null); assert.equal(f.mounts(), 0);
    const bridge = f.api.registerPilotage({});
    for (const method of ['activate', 'refreshContext', 'syncChrome', 'open', 'minimize']) bridge[method]();
    assert.equal(bridge.onPage(), false);
    const direct = new f.Class();
    direct.activate(); await direct.loadStatus(); await direct.loadReminders(); await direct.open();
    assert.equal(f.mounts(), 0); assert.equal(f.calls.length, 0);
  }
});

test('revoking the boot decision disables existing screen entry points without a further API call', async () => {
  const f = fixture(), a = activated(f), count = f.calls.length;
  f.frappe.boot.stock_achats_assistant_allowed = false;
  assert.equal(f.api.get(), null); assert.equal(a.onPage(), false); assert.equal(a.available(), false);
  a.activate(); await a.loadStatus(); await a.loadReminders(); await a.open(); await a.ask('Must not send');
  assert.equal(f.calls.length, count);
});
