/** Formatting and navigation regressions against the real widget classes.
 * Frappe, document links and route data are mocked; no site/network access.
 * Real browser clicks and Desk visibility remain covered by the DEV UI recipe.
 */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const pageDir = path.resolve(__dirname, '../customize_erpnext/page/pilotage_stock_achats');
const source = fs.readFileSync(path.join(pageDir, 'pilotage_stock_achats.js'), 'utf8');
const template = fs.readFileSync(path.join(pageDir, 'pilotage_stock_achats.html'), 'utf8');
const tabStart = source.indexOf('const PSA_ASSISTANT_TABS =');
const tabEnd = source.indexOf('const PSA_LIMIT =', tabStart);
const classStart = source.indexOf('class PilotageStockAchats {');
const sharedSource = fs.readFileSync(path.resolve(__dirname, '../public/js/stock_achats_assistant.js'), 'utf8');
assert.ok(tabStart >= 0 && tabEnd > tabStart && classStart > tabEnd);
const escapeHTML = value => String(value == null ? '' : value).replace(/[&<>"']/g,
  char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[char]);
const frappe = { boot: { stock_achats_assistant_allowed: true }, route_options: null, utils: { escape_html: escapeHTML,
  // Same native URL contract: slugged DocType and encoded document name.
  get_form_link: (doctype, name) => `/app/${encodeURIComponent(doctype.toLowerCase().replace(/ /g, '-'))}/${encodeURIComponent(name)}`
} };
const sharedWindow = { customization_app: {}, location: { origin: 'https://dev.invalid' } };
vm.runInNewContext(sharedSource, { frappe, window: sharedWindow, $() {}, URLSearchParams, URL });
const classes = vm.runInNewContext(source.slice(tabStart, tabEnd) + '\n' + source.slice(classStart)
  + '\n({ Dashboard: PilotageStockAchats, tabs: PSA_ASSISTANT_TABS })', { frappe });
classes.Assistant = sharedWindow.customization_app.StockAchatsAssistant;

const navigate = (target, extra = {}) => ({ kind: 'navigate', target, ...extra });
function assistant() {
  return Object.assign(Object.create(classes.Assistant.prototype), {
    dashboard: { tab: 'analysis' }, busy: false, confirming: false
  });
}
function message(text, actions = [], role = 'assistant') {
  return assistant().messageHTML({ role, text, actions }, 2);
}
function dashboard(link) {
  const effects = { searches: [], renders: 0, sources: 0, details: [], minimized: 0 };
  const d = Object.assign(Object.create(classes.Dashboard.prototype), {
    pendingAssistantRoute: link, data: {}, loading: false, tab: 'analysis', filters: {}, pages: {},
    imports: { data: { rows: [] } }, assistant: { onPage: () => true, viewEpoch: 0, minimize: () => effects.minimized++ },
    $root: { find: () => ({ val: value => effects.searches.push(value) }) },
    render: () => effects.renders++, showImportSources: () => effects.sources++,
    showImportDetail: row => { assert.equal(effects.minimized, 1); effects.details.push({ item_code: row.item_code, warehouse: row.warehouse }); }
  });
  return { d, effects };
}

test('bold and code formatting use limited markup; user text remains literal', () => {
  assert.equal(message('**Stock faible** et __commande__'), '<strong>Stock faible</strong> et <strong>commande</strong>');
  assert.equal(message('`Stocks`', [navigate('stocks')]), '<code>Stocks</code>');
  assert.equal(message('**Stocks** <b>test</b>', [navigate('stocks')], 'user'), '**Stocks** &lt;b&gt;test&lt;/b&gt;');
});

test('raw HTML, quoted attributes and markup inside bold are escaped', () => {
  const text = '<img src=x onerror="alert(1)"> & <script>alert(2)</script>';
  assert.equal(message(text), escapeHTML(text));
  assert.equal(message('**<img src=x onerror=alert(1)>**'), '<strong>&lt;img src=x onerror=alert(1)&gt;</strong>');
});

test('marked and unmarked known labels link only through returned navigation actions', () => {
  const html = message('Ouvrez **Stocks**, [Ensembles](https://evil.invalid) puis Achats en cours.',
    [navigate('stocks'), navigate('bundles'), navigate('purchases')]);
  assert.equal((html.match(/<a /g) || []).length, 3);
  for (const tab of ['stocks', 'bundles', 'purchases']) assert.ok(html.includes(`&amp;tab=${tab}`));
  assert.match(html, /<strong><a [^>]+>Stocks<\/a><\/strong>/);
  assert.ok(!html.includes('evil.invalid'));
  assert.ok(!html.includes('**'));
});

test('page names and Pilotage settings become direct links inside the answer', () => {
  const actions = [navigate('page', { page: 'pilotage-stock-achats', label: 'Ouvrir Pilotage stock & achats', aliases: ['Pilotage stock & achats', 'Pilotage stock et achats'] }),
    navigate('settings'), navigate('page', { page: 'stock-entrepots', aliases: ['Stock par entrepôt'] })];
  const html = message('Ouvre **Pilotage stock & achats**, puis **Réglages**. Consulte aussi Stock par entrepôt.', actions);
  assert.equal((html.match(/<a /g) || []).length, 3);
  assert.match(html, /href="\/app\/pilotage-stock-achats"[^>]*>Pilotage stock &amp; achats<\/a>/);
  assert.match(html, /href="\/app\/pilotage-stock-achats\?pilotage_link=1&amp;tab=settings"[^>]*>Réglages<\/a>/);
  assert.match(html, /href="\/app\/stock-entrepots"[^>]*>Stock par entrepôt<\/a>/);
  assert.ok(!message('Pilotage stock & achats et Réglages').includes('<a '));
});

test('page aliases remain bounded literal text and cannot inject HTML or links', () => {
  const html = message('**<img src=x>** et Pilotage', [navigate('page', { page: 'stock-entrepots',
    aliases: ['<img src=x>', null, {}, 'x'.repeat(141)] }), navigate('page', { page: 'https://evil.invalid', aliases: ['Pilotage'] })]);
  assert.equal((html.match(/<a /g) || []).length, 1);
  assert.ok(html.includes('&lt;img src=x&gt;')); assert.ok(!html.includes('<img'));
  assert.ok(!html.includes('evil.invalid')); assert.ok(html.endsWith(' et Pilotage'));
});

test('arbitrary model URLs never become clickable and unapproved targets stay plain', () => {
  const html = message('[Stocks](javascript:alert(1)) [Site](https://evil.invalid) Priorités',
    [navigate('url', { url: 'javascript:alert(2)' }), navigate('__proto__')]);
  assert.ok(!html.includes('<a '));
  assert.ok(!html.includes('href='));
  const onlyStock = message('Stocks et Priorités', [navigate('stocks')]);
  assert.equal((onlyStock.match(/<a /g) || []).length, 1);
  assert.ok(onlyStock.endsWith(' et Priorités'));
});

test('Unicode word boundaries prevent partial-label links', () => {
  const html = message('préStocks Stocks2 Stocks_ ÉStocks Stocksé Stocks', [navigate('stocks')]);
  assert.equal((html.match(/<a /g) || []).length, 1);
  assert.ok(html.startsWith('préStocks Stocks2 Stocks_ ÉStocks Stocksé '));
});

test('document labels with regexp punctuation remain literal and native IDs are encoded', () => {
  const code = 'AP-C+ (100)[A].*?\\^$|';
  const action = navigate('item', { item_code: code, url: 'javascript:alert(1)' });
  const html = message(code, [action]);
  assert.equal((html.match(/<a /g) || []).length, 1);
  assert.ok(html.includes('/app/item/' + encodeURIComponent(code)));
  assert.ok(html.endsWith(escapeHTML(code) + '</a>'));
  const name = 'LCI/"<img src=x>?a=1&b=#';
  assert.equal(assistant().navigationHref(navigate('source_list', { source_list: name })),
    '/app/liste-commande-import/' + encodeURIComponent(name));
});

test('link labels cannot inject HTML and arbitrary action.url is ignored', () => {
  const a = assistant();
  const html = a.navigationLink(navigate('stocks', { url: 'https://evil.invalid' }), 0, 2,
    '<img src=x onerror="alert(1)">');
  assert.ok(html.includes('&lt;img'));
  assert.ok(!html.includes('<img') && !html.includes('evil.invalid'));
  assert.equal(a.navigationHref({ kind: 'execute', target: 'stocks' }), '');
  assert.equal(a.navigationHref(navigate('https://evil.invalid')), '');
});

test('tab actions map to actual page tabs and rules maps to settings', () => {
  const actualTabs = new Set([...template.matchAll(/data-tab="([^"]+)"/g)].map(match => match[1]));
  for (const target of Object.keys(classes.tabs)) {
    const url = new URL(assistant().navigationHref(navigate(target)), 'https://dev.invalid');
    const tab = target === 'rules' ? 'settings' : target;
    assert.equal(url.pathname, '/app/pilotage-stock-achats');
    assert.equal(url.searchParams.get('pilotage_link'), '1');
    assert.equal(url.searchParams.get('tab'), tab);
    assert.ok(actualTabs.has(tab), `Missing actual tab ${tab}`);
  }
});

test('simulation and filter links preserve encoded article and warehouse selectors', () => {
  const a = assistant(); a.dashboard.tab = 'stocks';
  const code = 'REF +/?&#"'; const warehouse = 'Magasins & Hall / A&S';
  const url = new URL(a.navigationHref(navigate('simulation', { item_code: code, warehouse })), 'https://dev.invalid');
  assert.equal(url.searchParams.get('tab'), 'imports');
  assert.equal(url.searchParams.get('action'), 'simulation');
  assert.equal(url.searchParams.get('item_code'), code);
  assert.equal(url.searchParams.get('warehouse'), warehouse);
  const filter = new URL(a.navigationHref(navigate('filter', { item_code: code })), 'https://dev.invalid');
  assert.equal(filter.searchParams.get('tab'), 'stocks');
  assert.equal(filter.searchParams.get('item_code'), code);
});

test('route options are consumed only for marked links and invalid selectors are rejected', () => {
  const { d } = dashboard(null); d.data = null;
  frappe.route_options = { tab: 'stocks' };
  assert.equal(d.queueAssistantRoute(), false); assert.equal(frappe.route_options.tab, 'stocks');
  frappe.route_options = { pilotage_link: '1', tab: 'rules', action: 'execute', item_code: ['bad'], warehouse: 'x'.repeat(141) };
  assert.equal(d.queueAssistantRoute(), true); assert.equal(frappe.route_options, null);
  assert.equal(d.pendingAssistantRoute.tab, 'settings');
  assert.equal(d.pendingAssistantRoute.action, null);
  assert.equal(d.pendingAssistantRoute.item_code, null);
  assert.equal(d.pendingAssistantRoute.warehouse, null);
});

test('simulation deep link opens only its matching article and warehouse', async () => {
  const { d, effects } = dashboard({ tab: 'imports', action: 'simulation', item_code: 'REF-1', warehouse: 'Hall' });
  d.imports.data.rows = [{ item_code: 'REF-1', warehouse: 'Magasins' }, { item_code: 'REF-1', warehouse: 'Hall' }];
  await d.applyAssistantRoute();
  assert.equal(d.tab, 'imports'); assert.equal(d.filters.search, 'REF-1');
  assert.deepEqual(effects.searches, ['REF-1']);
  assert.deepEqual(effects.details, [{ item_code: 'REF-1', warehouse: 'Hall' }]);
  assert.equal(effects.minimized, 1);
  assert.equal(d.pendingAssistantRoute, null);
});

test('deep links wait for one imports read before rendering or opening a dialog', async () => {
  const { d, effects } = dashboard({ tab: 'imports', action: 'sources' });
  d.imports.data = null;
  let resolve, reads = 0;
  d.loadImports = () => { reads++; return new Promise(done => { resolve = done; }); };
  d.render = () => { assert.ok(d.imports.data, 'Rendering without data would trigger another imports read'); effects.renders++; };
  d.showImportSources = () => { assert.equal(effects.minimized, 1); effects.sources++; };
  const applying = d.applyAssistantRoute();
  // A repeated route callback must not process the same pending link twice.
  await d.applyAssistantRoute();
  assert.equal(reads, 1); assert.equal(effects.renders, 0);
  assert.equal(effects.minimized, 0); assert.equal(effects.sources, 0);
  d.imports.data = { rows: [] }; resolve(); await applying;
  assert.equal(reads, 1); assert.equal(effects.renders, 1);
  assert.equal(effects.minimized, 1); assert.equal(effects.sources, 1);
});

test('delayed deep-link navigation cannot open a dialog after leaving and returning', async () => {
  const { d, effects } = dashboard({ tab: 'imports', action: 'sources' });
  d.imports.data = null;
  let resolve;
  d.loadImports = () => new Promise(done => { resolve = done; });
  const applying = d.applyAssistantRoute();
  d.assistant.viewEpoch++;
  d.imports.data = { rows: [] }; resolve(); await applying;
  assert.equal(effects.sources, 0); assert.equal(effects.renders, 0); assert.equal(effects.minimized, 0);
});

function mountedLinkHandler() {
  const handlers = [];
  const chain = { appendTo() { return this; }, find() { return this; },
    on(event, selector, handler) { handlers.push({ event, selector, handler }); return this; } };
  const mountedWindow = { customization_app: {} };
  vm.runInNewContext(sharedSource, { frappe: { boot: { stock_achats_assistant_allowed: true }, router: { on() {} } }, window: mountedWindow,
    document: { body: {} }, $: value => typeof value === 'function' ? undefined : chain });
  const scoped = mountedWindow.customization_app.StockAchatsAssistant;
  let navigations = 0;
  const a = Object.assign(Object.create(scoped.prototype), {
    // Pointer geometry belongs to browser coverage; this fixture captures link handlers only.
    dashboard: { $root: chain, $wrapper: chain }, render() {}, bindDrag() {},
    messages: [{ actions: [navigate('sources')] }], navigate: () => navigations++
  });
  a.mount();
  return { handler: handlers.find(entry => entry.selector === '[data-assistant-navigation]').handler,
    navigations: () => navigations };
}

test('ordinary link clicks stop Desk global routing after assistant handles navigation', () => {
  const captured = mountedLinkHandler();
  let prevented = false, stopped = false;
  captured.handler({ currentTarget: { dataset: { message: '0', assistantNavigation: '0' } },
    preventDefault() { prevented = true; }, stopPropagation() { stopped = true; } });
  assert.equal(captured.navigations(), 1);
  assert.equal(prevented, true);
  // Frappe's body anchor router does not inspect defaultPrevented.
  assert.equal(stopped, true, 'Otherwise both assistant.navigate and the Desk href router execute');
});

test('modified link clicks preserve the browser link action without assistant navigation', () => {
  for (const modifier of ['ctrlKey', 'metaKey', 'shiftKey', 'altKey']) {
    const captured = mountedLinkHandler();
    let stopped = false;
    captured.handler({ [modifier]: true, currentTarget: { dataset: { message: '0', assistantNavigation: '0' } },
      preventDefault() { assert.fail('Modified click must preserve link behavior'); },
      stopPropagation() { stopped = true; } });
    assert.equal(captured.navigations(), 0);
    assert.equal(stopped, true, 'Desk only exempts ctrl/meta itself; shift/alt must also retain native behavior');
  }
});


test('cost amounts preserve numeric zero and reject absent, invalid or injected values', () => {
  const a = assistant();
  assert.equal(a.costAmount(0.0008), '0,0008 USD');
  assert.equal(a.costAmount(0), '0,0000 USD');
  for (const invalid of [null, undefined, '', '0.01', NaN, Infinity, -1, '<img src=x>']) {
    assert.equal(a.costAmount(invalid), null);
  }
  assert.match(a.requestCostHTML({ estimated_usd: 0 }), /Coût estimé : 0,0000 USD/);
  assert.match(a.requestCostHTML({ estimated_usd: null }), /Coût indisponible/);
  assert.ok(!a.requestCostHTML({ estimated_usd: null }).includes('0,0000'));
});

test('mixed request usage separates known estimates from provisional reservations', () => {
  const a = assistant();
  const html = a.requestCostHTML({ usage_unknown: true, estimated_usd: 123, provisional_usd: 0.01 });
  assert.match(html, /Réservation provisoire : 0,0100 USD/);
  assert.match(html, /Coût estimé : 123,0000 USD/);
  assert.match(a.requestCostHTML({ usage_unknown: true }), /Coût indisponible/);
  assert.equal(a.requestCostHTML(null), '');
});

test('monthly summary preserves user scope, provisional status and unavailable totals', () => {
  const a = assistant();
  a.usage = { currency: 'USD', month: { scope: 'user', accounted_usd: 0.015, provisional_count: 1 } };
  assert.equal(a.costsSummary(), 'Mes appels ce mois : 0,0150 USD · provisoire inclus');
  a.usage.month = { scope: 'assistant', accounted_usd: 0 };
  assert.equal(a.costsSummary(), 'Assistant ce mois : 0,0000 USD');
  a.usage.month.accounted_usd = null;
  assert.equal(a.costsSummary(), 'Coût indisponible');
  a.usage = { currency: 'TND', month: { accounted_usd: 1 } };
  assert.equal(a.costsSummary(), 'Coût indisponible');
});

test('cost metadata can link only to same-origin journal or assistant settings', () => {
  const a = assistant();
  assert.equal(a.costLink('/app/journal-ia?feature=Pilotage%20stock', 'journal'), '/app/journal-ia?feature=Pilotage%20stock');
  assert.equal(a.costLink('https://dev.invalid/app/journal-ia/LOG%2F123#section', 'journal'), '/app/journal-ia/LOG%2F123');
  assert.equal(a.costLink('/app/assistant-pilotage-reglages', 'settings'), '/app/assistant-pilotage-reglages');
  for (const invalid of [null, {}, 'javascript:alert(1)', 'data:text/html,<script>alert(1)</script>',
    'https://evil.invalid/app/journal-ia', '//evil.invalid/app/journal-ia',
    'https://user:pass@dev.invalid/app/journal-ia', '/app/journal-ia-other', '/app/user',
    '/app/journal-ia/../../user']) {
    assert.equal(a.costLink(invalid, 'journal'), '', String(invalid));
  }
  assert.equal(a.costLink('/app/journal-ia', 'settings'), '');
  assert.equal(a.costLink('/app/assistant-pilotage-reglages/extra', 'settings'), '');
});
