/** One in-memory assistant for the Stock & achats workspace. No business API is called by route adapters. */
(() => {
  "use strict";
  const namespace = window.customization_app = window.customization_app || {};
  if (namespace.stock_achats_assistant) return;
  const allowed = () => frappe.boot?.stock_achats_assistant_allowed === true;
  const disabledBridge = Object.freeze({ onPage: () => false, activate() {}, syncChrome() {}, refreshContext() {}, open() {}, minimize() {}, viewEpoch: 0 });
  const PSA_ASSISTANT_API = "customization_app.stock_achats_assistant.";
  const PSA_ASSISTANT_TABS = { analysis: "Analyse", priorities: "Priorités", stocks: "Stocks", bundles: "Ensembles / bundles", purchases: "Achats en cours", imports: "Import & achat local", settings: "Réglages & contrôles", rules: "Réglages & contrôles" };
  const PAGE_SCREENS = { "pilotage-stock-achats": "pilotage", "stock-entrepots": "stock", "transformation-articles": "transformation", "analyse-articles": "analyse_articles", "caisse-journaliere": "caisse" };
  const FORM_SCREENS = { "Purchase Order": "purchase_order", "Purchase Receipt": "purchase_receipt", "Purchase Invoice": "purchase_invoice", "Facture Achat a Saisir": "purchase_capture", "Verification Stock": "inventory", "Inventaire Magasin": "inventory", "Analyse Famille Stock": "family_analysis", Item: "item" };
  const NAV_PAGES = new Set([...Object.keys(PAGE_SCREENS), "zones-magasin"]);
  const DOC_LINKS = new Set([...Object.keys(FORM_SCREENS), "Warehouse", "Stock Entry", "Stock Reconciliation", "Delivery Note", "Sales Invoice", "Sales Order", "Supplier", "Liste Commande Import", "Arrivage Import Pilotage", "Conteneur Import Pilotage"]);
  const NEW_DOCUMENTS = new Set(["Purchase Order", "Purchase Receipt", "Purchase Invoice"]);
  const LABELS = { pilotage: "Pilotage stock & achats", stock: "Stock par entrepôt", transformation: "Transformation d’articles", analyse_articles: "Analyse Articles", caisse: "Achats depuis la caisse" };
  const psaEsc = value => frappe.utils.escape_html(value == null ? "" : String(value));
  const psaShort = value => String(value || "").replace(/ - [^-]+$/, "");
  const validName = value => typeof value === "string" && value.length > 0 && value.length <= 140 && !/[\u0000-\u001f]/.test(value);
  const slug = doctype => encodeURIComponent(doctype.toLowerCase().replace(/ /g, "-"));
  const routeKey = () => JSON.stringify(frappe.get_route() || []);
  const clean = value => typeof value === "string" ? value.slice(0, 140) : "";

  function inspectRoute(pilotage) {
    if (!allowed()) return null;
    const route = frappe.get_route() || [], key = routeKey();
    if (route[0] === "Form" && Object.hasOwn(FORM_SCREENS, route[1])) {
      const frm = window.cur_frm, doc = frm && frm.doc;
      if (!doc || doc.doctype !== route[1] || doc.name !== route[2]) return null;
      if (doc.doctype === "Item" && !doc.is_stock_item) return null;
      const screen = FORM_SCREENS[doc.doctype];
      return { key, screen, label: doc.doctype, ready: true, wrapper: frm.wrapper,
        context: { screen, doctype: doc.doctype, name: doc.__islocal ? undefined : doc.name,
          supplier: clean(doc.supplier), item_code: doc.doctype === "Item" ? doc.name : undefined,
          warehouse: clean(doc.set_warehouse || doc.warehouse || doc.entrepot), filters: {} } };
    }
    if (!Object.hasOwn(PAGE_SCREENS, route[0])) return null;
    const screen = PAGE_SCREENS[route[0]];
    const wrapper = screen === "pilotage" && pilotage ? pilotage.$wrapper[0] : frappe.pages[route[0]];
    if (!wrapper || !wrapper.nodeType) return null;
    const $root = $(wrapper), read = selector => clean($root.find(selector).val());
    const context = { screen, filters: {} };
    let ready = $root.is(":visible"), dashboard = null;
    if (screen === "pilotage") {
      dashboard = pilotage || wrapper.psa;
      if (!dashboard) return null;
      const d = dashboard;
      ready = ready && !!d.data;
      Object.assign(context, { tab: d.tab, filters: { search: d.filters.search, warehouse: d.filters.warehouse, group: d.filters.group, status: d.filters.status },
        period_days: d.filters.period, alert_days: d.filters.alertDays, delay_days: d.imports.delay,
        local_lead_days: d.imports.lead === "" ? null : Number(d.imports.lead) });
    } else if (screen === "stock") {
      const d = wrapper.se;
      ready = ready && !!(d && d.pret);
      if (d) {
        const dates = typeof d.periodeDates === "function" ? d.periodeDates() : [];
        context.tab = d.onglet; context.warehouse = clean(d.entrepot);
        context.filters = { warehouse: context.warehouse, search: read(d.onglet === "sorties" ? "#se-o-recherche" : "#se-s-recherche"),
          negative_only: !!d.negatifs, replenishment_only: !!d.reappro, never_counted_only: !!d.jamaisComptes,
          direction: d.sensMvt === "entrees" ? "entrees" : "sorties", status: d.negatifs ? "negatifs" : d.reappro ? "a_reappro" : d.jamaisComptes ? "jamais_comptes" : "", date_from: dates[0], date_to: dates[1] };
        if (d.onglet === "inventaire" && d.feuilleInv) Object.assign(context, { screen: "inventory", doctype: "Inventaire Magasin", name: d.feuilleInv });
        if (d.onglet === "verif" && d.comptage) Object.assign(context, { screen: "inventory", doctype: "Verification Stock", name: d.comptage });
      }
    } else if (screen === "analyse_articles") {
      ready = ready && $root.find("#aa-main").is(":visible");
      context.filters = { search: read("#aa-search"), group: read("#aa-group"), status: read("#aa-marge") };
    } else if (screen === "transformation") {
      ready = ready && $root.find("#ta-main").is(":visible");
      context.warehouse = read("#ta-magasin"); context.filters = { search: read("#ta-search"), warehouse: context.warehouse };
    }
    // Caisse is deliberately limited to purchase guidance: no sales, balances or payment forms are scraped.
    return { key, screen, label: LABELS[screen], context, ready, wrapper, dashboard };
  }
class StockAchatsAssistant {
  constructor() {
    this.dashboard = null; this.pilotage = null; this.routeKey = ""; this.adapter = null;
    this.reminderItems = []; this.reminderCounts = {}; this.remindersOpen = false; this.remindersError = "";
    this.messages = [];
    this.selection = {};
    this.status = null;
    this.usage = null;
    this.failedUsage = null;
    this.busy = false;
    this.statusBusy = false;
    this.confirming = false;
    this.draft = "";
    this.error = "";
    this.failedQuestion = null;
    this.expanded = false;
    this.unread = false;
    this.viewEpoch = 0;
    this.position = null;
    this.drag = null;
    this.suppressLauncherClick = false;
    if (allowed()) this.mount();
  }

  mount() {
    if (!allowed()) return;
    const icon = '<svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 11.5a8.5 8.5 0 0 1-8.5 8.5H5l-3 2V11.5A8.5 8.5 0 0 1 10.5 3h2A8.5 8.5 0 0 1 21 11.5Z"/><path d="M7 10h9M7 14h6"/></svg>';
    this.$widget = $(`<aside class="ps-assistant-widget" data-assistant-widget hidden aria-label="Assistant Stock & achats">
      <section class="ps-assistant-panel" id="ps-assistant-panel" data-assistant-panel aria-labelledby="ps-assistant-title" hidden>
        <header class="ps-assistant-widget-header" data-assistant-drag tabindex="0" aria-label="Déplacer l’assistant avec les flèches ; touche Début pour rétablir la position" title="Glissez pour déplacer · Double-cliquez pour remettre en bas à droite"><svg class="ps-assistant-grip" viewBox="0 0 10 16" fill="currentColor" aria-hidden="true"><circle cx="2" cy="2" r="1.6"/><circle cx="8" cy="2" r="1.6"/><circle cx="2" cy="8" r="1.6"/><circle cx="8" cy="8" r="1.6"/><circle cx="2" cy="14" r="1.6"/><circle cx="8" cy="14" r="1.6"/></svg><div><strong id="ps-assistant-title">Assistant</strong><span>Stock & achats</span></div><button type="button" class="ps-assistant-new" data-assistant-reset title="Effacer la discussion et repartir de zéro">Nouvelle discussion</button><button type="button" class="ps-assistant-minimize" data-assistant-minimize aria-label="Fermer l’assistant" title="Fermer l’assistant"><span aria-hidden="true">×</span></button></header>
        <div class="ps-assistant-widget-body" data-assistant-body></div>
      </section>
      <button type="button" class="ps-assistant-launcher" data-assistant-launcher aria-controls="ps-assistant-panel" aria-expanded="false" aria-label="Ouvrir l’assistant Stock & achats ; glisser ou utiliser les flèches pour déplacer" title="Glissez pour déplacer · Cliquez pour ouvrir · Flèches pour déplacer au clavier">${icon}<span data-assistant-launcher-label>Assistant</span><span class="ps-assistant-unread" data-assistant-unread hidden aria-label="Nouvelle réponse"></span></button>
    </aside>`).appendTo(document.body);
    this.$panel = this.$widget.find('[data-assistant-panel]');
    this.$body = this.$widget.find('[data-assistant-body]');
    this.bindDrag();
    this.$widget.on("click", "[data-assistant-launcher]", event => {
      const dragged = this.suppressLauncherClick && event.detail !== 0;
      this.suppressLauncherClick = false;
      if (dragged) { event.preventDefault(); event.stopPropagation(); return; }
      this.open();
    });
    this.$widget.on("click", "[data-assistant-minimize]", () => this.minimize(true));
    this.$widget.on("keydown", (event) => {
      if (event.key === "Escape" && this.expanded) { event.preventDefault(); event.stopPropagation(); this.minimize(true); }
    });
    this.$body.on("input", "[data-assistant-question]", (event) => { this.draft = event.currentTarget.value; this.resizeInput(); });
    this.$body.on("click", "[data-assistant-send]", () => this.ask());
    this.$body.on("click", "[data-assistant-costs]", () => this.showCosts());
    this.$body.on("keydown", "[data-assistant-question]", (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); this.ask(); }
    });
    this.$body.on("click", "[data-assistant-starter]", (event) => this.ask(this.starters()[Number(event.currentTarget.dataset.assistantStarter)]));
    this.$body.on("click", "[data-assistant-retry]", () => this.failedQuestion ? this.ask(this.failedQuestion.question, this.failedQuestion.context, true) : this.loadStatus());
    this.$widget.on("click", "[data-assistant-reset]", () => {
      if (this.busy || this.confirming || this.statusBusy) return;
      this.messages = []; this.selection = {}; this.error = ""; this.failedQuestion = null; this.failedUsage = null; this.draft = ""; this.remindersOpen = false;
      this.render(); this.focusInput();
    });
    this.$body.on("click", "[data-assistant-context-reset]", () => {
      if (this.busy || this.confirming || this.statusBusy) return;
      this.selection = {}; this.render(); this.focusInput();
    });
    this.$body.on("click", "[data-assistant-navigation]", (event) => {
      event.stopPropagation();
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      const message = this.messages[Number(event.currentTarget.dataset.message)];
      const action = message && message.actions && message.actions[Number(event.currentTarget.dataset.assistantNavigation)];
      if (action) this.navigate(action);
    });
    this.$body.on("click", "[data-assistant-confirm]", (event) => this.confirm(Number(event.currentTarget.dataset.assistantConfirm)));
    this.$body.on("click", "[data-assistant-open-draft]", event => this.openPreparedDraft(Number(event.currentTarget.dataset.assistantOpenDraft)));
    this.$body.on("click", "[data-assistant-open-route]", event => this.openConfirmedRoute(Number(event.currentTarget.dataset.assistantOpenRoute)));
    this.$body.on("click", "[data-assistant-cancel]", (event) => this.cancel(Number(event.currentTarget.dataset.assistantCancel)));
    this.$body.on("click", "[data-assistant-reminders]", () => { this.remindersOpen = !this.remindersOpen; this.render(); if (this.remindersOpen) this.loadReminders(true); });
    this.$body.on("click", "[data-assistant-reminder-guide]", (event) => this.guideReminder(Number(event.currentTarget.dataset.assistantReminderGuide)));
    this.$body.on("click", "[data-assistant-reminder-view]", (event) => {
      event.stopPropagation();
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      const item = this.reminderItems[Number(event.currentTarget.dataset.assistantReminderView)];
      if (item) this.navigate({ kind: "navigate", target: "document", doctype: item.doctype, name: item.name });
    });
    this.render();
  }

  bindDrag() {
    const handles = "[data-assistant-drag], [data-assistant-launcher]";
    this.$widget.on("pointerdown", handles, (event) => {
      const pointer = event.originalEvent || event;
      const handle = event.currentTarget, interactive = event.target.closest("button, a, input, textarea, select");
      if (!this.onPage() || !this.$widget.is(":visible") || this.drag || pointer.isPrimary === false || pointer.button !== 0
          || (interactive && interactive !== handle)) return;
      this.suppressLauncherClick = false;
      const rect = this.$widget[0].getBoundingClientRect();
      this.drag = { pointerId: pointer.pointerId, handle, launcher: handle.hasAttribute("data-assistant-launcher"), moved: false,
        x: pointer.clientX, y: pointer.clientY, left: rect.left, top: rect.top };
      handle.setPointerCapture(pointer.pointerId);
      // Native text/image dragging must not cancel pointer capture.
      event.preventDefault();
    });
    this.$widget.on("pointermove", handles, (event) => {
      const pointer = event.originalEvent || event, drag = this.drag;
      if (!drag || pointer.pointerId !== drag.pointerId) return;
      const dx = pointer.clientX - drag.x, dy = pointer.clientY - drag.y;
      // A small hand/touch movement remains a click; a drag must not open the panel.
      if (!drag.moved && Math.hypot(dx, dy) < 6) return;
      drag.moved = true;
      if (drag.launcher) this.suppressLauncherClick = true;
      this.$widget.addClass("ps-assistant-dragging");
      this.position = { left: drag.left + dx, top: drag.top + dy };
      this.positionWidget();
      event.preventDefault();
    });
    this.$widget.on("pointerup pointercancel lostpointercapture", handles, (event) => {
      const pointer = event.originalEvent || event, drag = this.drag;
      if (!drag || pointer.pointerId !== drag.pointerId) return;
      const touchTap = event.type === "pointerup" && pointer.pointerType === "touch" && drag.launcher && !drag.moved;
      this.finishDrag();
      // Touch browsers do not always synthesize a click after a captured pointer.
      if (touchTap) {
        event.preventDefault();
        this.suppressLauncherClick = true;
        this.open();
      }
    });
    this.$widget.on("dblclick", "[data-assistant-drag]", (event) => {
      if (event.target.closest("button, a, input, textarea, select")) return;
      event.preventDefault(); this.resetPosition();
    });
    this.$widget.on("keydown", handles, (event) => {
      if (event.target !== event.currentTarget || !this.onPage() || !this.$widget.is(":visible")) return;
      if (event.key === "Enter" || event.key === " ") this.suppressLauncherClick = false;
      const shifts = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] };
      if (event.key !== "Home" && !Object.hasOwn(shifts, event.key)) return;
      event.preventDefault(); event.stopPropagation();
      if (event.key === "Home") { this.resetPosition(); return; }
      const rect = this.$widget[0].getBoundingClientRect(), step = event.shiftKey ? 40 : 10;
      this.position = { left: rect.left + shifts[event.key][0] * step, top: rect.top + shifts[event.key][1] * step };
      this.positionWidget();
    });
    $(window).on("resize.psAssistant", () => { this.finishDrag(); this.positionWidget(); this.resizeInput(); });
    $(window).on("blur.psAssistant", () => this.finishDrag());
  }

  finishDrag() {
    const drag = this.drag;
    if (!drag) return;
    this.drag = null;
    this.$widget.removeClass("ps-assistant-dragging");
    if (drag.handle.hasPointerCapture(drag.pointerId)) drag.handle.releasePointerCapture(drag.pointerId);
  }

  positionWidget() {
    if (!this.position || !this.onPage() || !this.$widget.is(":visible")) return;
    const rect = this.$widget[0].getBoundingClientRect(), margin = 8;
    const maxLeft = Math.max(margin, document.documentElement.clientWidth - rect.width - margin);
    const maxTop = Math.max(margin, window.innerHeight - rect.height - margin);
    this.position = { left: Math.max(margin, Math.min(this.position.left, maxLeft)),
      top: Math.max(margin, Math.min(this.position.top, maxTop)) };
    this.$widget.css({ left: this.position.left + "px", top: this.position.top + "px", right: "auto", bottom: "auto" });
  }

  resetPosition() {
    this.finishDrag(); this.position = null;
    this.$widget.css({ left: "", top: "", right: "", bottom: "" });
  }

  onPage() { return allowed() && !!this.adapter && this.adapter.key === routeKey() && this.adapter.ready; }

  isVisible() { return this.onPage() && this.expanded && this.$widget.is(":visible"); }

  activate() {
    const next = inspectRoute(this.pilotage);
    const key = routeKey();
    if (this.pendingNativePage && (frappe.get_route() || [])[0] !== this.pendingNativePage.page) this.pendingNativePage = null;
    if (key !== this.routeKey) {
      this.finishDrag(); this.viewEpoch += 1; this.routeKey = key; this.selection = {};
      this.expanded = false;
      this.remindersOpen = false; this.reminderItems = []; this.reminderCounts = {}; this.remindersLimited = false;
      this.reminderKey = null; this.remindersError = "";
      if (this.costDialog) this.costDialog.hide();
    }
    this.adapter = next; this.dashboard = next && next.dashboard;
    if (!next || !next.ready) { this.syncChrome(); return; }
    if (this.pendingNativePage && next.screen === "stock") {
      const tab = this.pendingNativePage.tab, stock = next.wrapper.se;
      this.pendingNativePage = null;
      if (frappe.route_options && frappe.route_options.onglet === tab) { delete frappe.route_options.onglet; }
      if (stock && stock.onglet !== tab) stock.montrer(tab);
    }
    if (this.expanded) this.unread = false;
    this.render();
    if (this.statusKey !== key && this.statusPendingKey !== key) this.loadStatus();
    this.loadReminders();
  }

  syncChrome() {
    if (!this.$widget) return;
    this.$widget.toggleClass("ps-assistant-collapsed", !this.expanded);
    this.$widget.prop("hidden", !this.onPage());
    this.$panel.prop("hidden", !this.expanded);
    this.$widget.find('[data-assistant-launcher]').prop("hidden", this.expanded).attr("aria-expanded", String(this.expanded));
    this.$widget.find('[data-assistant-launcher-label]').text(this.busy ? "Réponse en cours…" : this.unread ? "Nouvelle réponse" : "Stock & achats");
    this.$widget.find('[data-assistant-unread]').prop("hidden", !this.unread);
    this.positionWidget();
  }

  refreshContext() {
    this.$body.find('[data-assistant-context]').text(this.contextLabel());
    this.$body.find('[data-assistant-context-reset]').prop("hidden", !Object.keys(this.selection).length);
  }

  minimize(focus = false) {
    this.finishDrag();
    this.expanded = false; this.viewEpoch += 1; this.syncChrome();
    if (focus && this.onPage()) this.$widget.find('[data-assistant-launcher]').trigger("focus");
  }

  focusInput() {
    if (this.isVisible() && !$('.modal.show, .modal.in').length) this.$body.find('[data-assistant-question]:not([disabled])').trigger("focus");
  }

  resizeInput() {
    const input = this.$body && this.$body.find('[data-assistant-question]')[0];
    if (!input) return;
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight + input.offsetHeight - input.clientHeight, 96) + "px";
  }

  async open(selection = null, question = null) {
    this.activate();
    if (!this.onPage()) return;
    this.expanded = true; this.unread = false; this.syncChrome();
    if (this.busy || this.confirming) return;
    if (selection !== null) this.selection = { ...selection };
    if (typeof question === "string") this.draft = question;
    const epoch = ++this.viewEpoch;
    this.render(); await this.loadStatus();
    if (epoch !== this.viewEpoch || !this.isVisible()) return;
    this.focusInput();
  }

  context() {
    if (this.selection.doctype && this.selection.name) return { ...this.selection, filters: { ...(this.selection.filters || {}) } };
    const current = inspectRoute(this.pilotage);
    const context = current && current.key === this.routeKey ? current.context : {};
    return { ...context, ...this.selection, filters: { ...(context.filters || {}), ...(this.selection.filters || {}) } };
  }

  contextLabel() {
    if (this.selection.source_list) return `${this.selection.source_list}${this.selection.container_no ? ` · conteneur ${this.selection.container_no}` : ""}`;
    if (this.selection.name) return `${this.selection.doctype || "Document"} · ${this.selection.name}`;
    if (this.selection.item_code) return `${this.selection.item_code}${this.selection.warehouse ? ` · ${psaShort(this.selection.warehouse)}` : ""}`;
    const context = this.context();
    return context.name ? `${context.doctype} · ${context.name}` : (this.adapter && this.adapter.label) || "Stock & achats";
  }

  available() { return allowed() && this.status && this.status.enabled && this.status.available; }

  starters() {
    const screen = this.context().screen;
    const defaults = screen === "caisse" || screen === "purchase_capture"
      ? ["Comment saisir une marchandise depuis la caisse ?", "Que reste-t-il à saisir sur les achats connus ?", "Comment distinguer un BL déjà reçu, une facture et une dépense ?"]
      : screen === "stock" || screen === "inventory"
      ? ["Explique-moi les informations de cet écran.", "Comment comprendre un écart de stock ?", "Quelle pièce dois-je vérifier en premier ?"]
      : ["Guide-moi dans cet outil.", "Explique-moi le stock et les achats de cet article.", "Quelle est la prochaine étape sur cet écran ?"];
    return this.statusKey === this.routeKey && this.status && Array.isArray(this.status.starters) && this.status.starters.length
      ? this.status.starters.filter(text => typeof text === "string").slice(0, 4) : defaults;
  }

  loadStatus() {
    if (!allowed()) return Promise.resolve();
    const key = this.routeKey;
    if (this.statusPromise && this.statusPendingKey === key) return this.statusPromise;
    const request = this.statusRequest = (this.statusRequest || 0) + 1;
    this.statusPendingKey = key; this.statusBusy = true; this.error = ""; this.render();
    const promise = (async () => {
      try {
        const response = await frappe.call({ method: PSA_ASSISTANT_API + "status", type: "POST", silent: true,
          args: { context: JSON.stringify(this.context()) }, error: () => {} });
        if (request !== this.statusRequest || key !== this.routeKey) return;
        if (!response || response.exc || !response.message) throw new Error("status");
        this.status = response.message; this.usage = response.message.usage || null; this.statusKey = key;
      } catch (_) {
        if (request !== this.statusRequest || key !== this.routeKey) return;
        this.status = null; this.usage = null; this.statusKey = key;
        this.error = "L’assistant n’est pas disponible pour le moment. Vous pouvez réessayer.";
      }
    })().finally(() => {
      if (request === this.statusRequest) {
        this.statusBusy = false; this.statusPromise = null; this.statusPendingKey = null; this.render();
      }
    });
    this.statusPromise = promise; return promise;
  }

  history() {
    return this.messages.filter((message) => ["user", "assistant"].includes(message.role) && !message.failed)
      .slice(-6).map((message) => ({ role: message.role, content: message.text }));
  }

  async ask(question = this.draft, context = this.context(), retry = false) {
    question = typeof question === "string" ? question.trim() : "";
    if (!question || !this.isVisible() || this.busy || this.confirming || this.statusBusy || !this.available()) return;
    if (question.length > 1200) { this.error = "Votre question doit rester sous 1 200 caractères."; this.render(); return; }
    this.busy = true; this.error = ""; this.failedQuestion = null; this.failedUsage = null;
    this.remindersOpen = false;
    const history = this.history();
    if (retry && this.messages.length && this.messages[this.messages.length - 1].failed) this.messages.pop();
    // Une nouvelle demande ne doit jamais confirmer une proposition précédente.
    this.messages.forEach((message) => { if (message.proposal && !message.proposal.state) message.proposal.state = "superseded"; });
    const userMessage = { role: "user", text: question, context: this.contextLabel() };
    this.messages.push(userMessage); this.draft = ""; this.render();
    try {
      const response = await frappe.call({ method: PSA_ASSISTANT_API + "ask", type: "POST", silent: true, args: {
        question, history: JSON.stringify(history), context: JSON.stringify(context)
      }, error: () => {} });
      const result = response && response.message;
      if (!result || response.exc || typeof result.answer !== "string") throw new Error("answer");
      this.usage = result.usage || null;
      if (result.retryable) {
        this.failedUsage = result.usage && result.usage.request;
        userMessage.failed = true;
        this.failedQuestion = { question, context };
        this.error = result.answer;
        return;
      }
      const targets = [...Object.keys(PSA_ASSISTANT_TABS), "sources", "simulation", "item", "source_list", "filter", "page", "document", "new_document"];
      const actions = (Array.isArray(result.actions) ? result.actions : []).filter((action) => action && action.kind === "navigate" && targets.includes(action.target) && this.navigationHref(action)).slice(0, 8);
      const supplied = result.proposal;
      const expiry = supplied && (typeof supplied.expires_at === "number" ? supplied.expires_at * (supplied.expires_at < 1e12 ? 1000 : 1) : Date.parse(supplied.expires_at));
      const proposal = supplied && ["update_container", "stock_achats_operation"].includes(supplied.kind) && typeof supplied.token === "string" && Array.isArray(supplied.changes)
        ? { ...supplied, expiresAt: Number.isFinite(expiry) ? expiry : Date.now() + Math.max(0, Number(supplied.expires_in) || 0) * 1000 } : null;
      this.messages.push({ role: "assistant", text: result.answer, actions, proposal, cost: result.usage && result.usage.request });
    } catch (error) {
      userMessage.failed = true;
      this.failedQuestion = { question, context };
      this.error = this.errorText(error, "La réponse n’a pas pu être obtenue. Votre question est conservée pour réessayer.");
    } finally {
      this.busy = false;
      if (!this.isVisible()) this.unread = true;
      this.render();
    }
  }

  errorText(error, fallback) {
    if (error && error.status === 403) return "Votre compte n’est pas autorisé à effectuer cette action.";
    if (error && error.status === 429) return "La limite de questions est atteinte. Réessayez plus tard.";
    const response = error && error.responseJSON;
    try {
      const messages = response && response._server_messages && JSON.parse(response._server_messages);
      const entry = messages && messages.length && JSON.parse(messages[0]);
      if (entry && typeof entry.message === "string") return new DOMParser().parseFromString(entry.message, "text/html").body.textContent.slice(0, 700);
    } catch (_) { /* Une erreur technique ne doit pas devenir du contenu HTML. */ }
    return fallback;
  }

  proposalValue(change, value) {
    if (value == null || value === "") return "Non renseigné";
    if (change.field === "included_in_analysis") return value ? "Inclus" : "Exclu";
    return String(value);
  }

  costAmount(value, precision = 4) {
    return typeof value === "number" && Number.isFinite(value) && value >= 0
      ? value.toLocaleString("fr-FR", { minimumFractionDigits: precision, maximumFractionDigits: precision }) + " USD" : null;
  }

  requestCostHTML(cost) {
    if (!cost || typeof cost !== "object") return "";
    const known = this.costAmount(cost.estimated_usd);
    const provisional = cost.usage_unknown === true;
    const reserved = provisional && this.costAmount(cost.provisional_usd);
    if (!known && !reserved) return '<small class="ps-assistant-request-cost">Coût indisponible</small>';
    const labels = [];
    if (known) labels.push("Coût estimé : " + known);
    if (provisional) labels.push(reserved ? "Réservation provisoire : " + reserved : "Réservation provisoire indisponible");
    return `<small class="ps-assistant-request-cost${provisional ? " ps-assistant-cost-provisional" : ""}" title="Les montants estimés sont enregistrés ; une réservation provisoire n’est pas un coût mesuré.">${psaEsc(labels.join(" · "))}</small>`;
  }

  costsSummary() {
    const month = this.usage && this.usage.currency === "USD" && this.usage.month;
    const amount = month && this.costAmount(month.accounted_usd);
    if (!amount) return "Coût indisponible";
    return `${month.scope === "user" ? "Mes appels ce mois" : "Assistant ce mois"} : ${amount}${month.provisional_count ? " · provisoire inclus" : ""}`;
  }

  costLink(value, kind) {
    if (typeof value !== "string") return "";
    try {
      const url = new URL(value, window.location.origin);
      const route = kind === "journal" ? "/app/journal-ia" : "/app/assistant-pilotage-reglages";
      if (url.origin !== window.location.origin || url.username || url.password || !(url.pathname === route || (kind === "journal" && url.pathname.startsWith(route + "/")))) return "";
      return url.pathname + url.search;
    } catch (_) { return ""; }
  }

  async showCosts() {
    if (!this.isVisible() || this.busy || this.confirming || this.statusBusy) return;
    const epoch = this.viewEpoch;
    await this.loadStatus();
    if (epoch !== this.viewEpoch || !this.isVisible()) return;
    const usage = this.usage;
    const month = usage && usage.currency === "USD" && usage.month;
    let content = '<p>Le suivi du coût est momentanément indisponible. Aucun montant nul n’est supposé.</p>';
    if (month) {
      const known = this.costAmount(month.estimated_usd), provisional = this.costAmount(month.provisional_usd);
      const accounted = this.costAmount(month.accounted_usd), budget = this.costAmount(month.budget_usd, 2);
      const period = /^\d{4}-\d{2}$/.test(month.period || "") ? ` · ${psaEsc(month.period)}` : "";
      const scope = month.scope === "user" ? "Mes appels à l’assistant" : "Tous les appels de cet assistant";
      content = `<p><strong>${scope}${period}</strong></p><dl class="ps-assistant-cost-values"><div><dt>Coût estimé enregistré</dt><dd>${psaEsc(known || "Indisponible")}</dd></div><div><dt>Réservations provisoires</dt><dd>${psaEsc(provisional || "Indisponible")}</dd></div><div><dt>Total comptabilisé</dt><dd>${psaEsc(accounted || "Indisponible")}</dd></div>${budget ? `<div><dt>Plafond mensuel de l’assistant</dt><dd>${psaEsc(budget)}</dd></div>` : ""}</dl><p class="text-muted">Les coûts sont estimés à partir de la consommation enregistrée. Ils sont affichés en USD, pas en dinars. Lorsqu’une consommation reste inconnue, sa réservation provisoire compte dans le budget ; elle ne représente pas un coût mesuré.</p>${month.scope === "user" ? '<p class="text-muted">Ce récapitulatif concerne vos appels. Le plafond global est géré par le responsable.</p>' : ""}`;
    }
    const links = usage && usage.links || {};
    const journal = this.costLink(links.journal_url, "journal"), settings = this.costLink(links.settings_url, "settings");
    content += `<div class="ps-assistant-cost-links">${journal ? `<a class="btn btn-default btn-sm" data-assistant-cost-link href="${psaEsc(journal)}">Ouvrir le journal des coûts</a>` : ""}${settings ? `<a class="btn btn-default btn-sm" data-assistant-cost-link href="${psaEsc(settings)}">Réglages de l’assistant</a>` : ""}</div>`;
    const dialog = new frappe.ui.Dialog({ title: "Coût de l’assistant", fields: [{ fieldtype: "HTML", fieldname: "costs", options: `<div class="ps-assistant-cost-detail">${content}</div>` }] });
    this.costDialog = dialog;
    dialog.$wrapper.one("hidden.bs.modal", () => { if (this.costDialog === dialog) this.costDialog = null; });
    dialog.$wrapper.on("click", "[data-assistant-cost-link]", (event) => {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) { event.stopPropagation(); return; }
      dialog.hide();
    });
    dialog.show();
  }

  navigationHref(action) {
    if (!action || action.kind !== "navigate") return "";
    if (action.target === "page") return NAV_PAGES.has(action.page) ? "/app/" + action.page : "";
    if (["document", "new_document"].includes(action.target)) {
      if (!DOC_LINKS.has(action.doctype)) return "";
      if (action.target === "new_document") return NEW_DOCUMENTS.has(action.doctype) ? "/app/" + slug(action.doctype) + "/new" : "";
      return validName(action.name) ? frappe.utils.get_form_link(action.doctype, action.name) : "";
    }
    if (action.target === "item" && validName(action.item_code)) return frappe.utils.get_form_link("Item", action.item_code);
    if (action.target === "source_list" && validName(action.source_list)) return frappe.utils.get_form_link("Liste Commande Import", action.source_list);
    const options = new URLSearchParams({ pilotage_link: "1" });
    if (Object.hasOwn(PSA_ASSISTANT_TABS, action.target)) options.set("tab", action.target === "rules" ? "settings" : action.target);
    else if (action.target === "sources") { options.set("tab", "imports"); options.set("action", "sources"); }
    else if (["simulation", "filter"].includes(action.target) && validName(action.item_code)) {
      options.set("tab", action.target === "simulation" ? "imports" : this.dashboard && this.dashboard.tab || "stocks");
      options.set("action", action.target); options.set("item_code", action.item_code);
      if (action.target === "simulation" && validName(action.warehouse)) options.set("warehouse", action.warehouse);
    } else return "";
    return "/app/pilotage-stock-achats?" + options.toString();
  }

  navigationLink(action, actionIndex, messageIndex, label, inline = false) {
    const href = this.navigationHref(action);
    if (!href) return psaEsc(label);
    const disabled = this.busy || this.confirming;
    return `<a href="${psaEsc(href)}" class="${inline ? "ps-assistant-inline-link" : "btn btn-default btn-sm"}" data-assistant-navigation="${actionIndex}" data-message="${messageIndex}"${disabled ? ' aria-disabled="true" tabindex="-1"' : ""}>${psaEsc(label)}</a>`;
  }

  messageHTML(message, messageIndex) {
    if (message.role !== "assistant") return psaEsc(message.text);
    const aliases = new Map();
    const names = {
      analysis: ["Analyse"], priorities: ["Priorités"], stocks: ["Stocks"],
      bundles: ["Ensembles / bundles", "Ensembles", "Bundles"], purchases: ["Achats en cours"],
      imports: ["Import & achat local", "Import et achat local"],
      settings: ["Réglages & contrôles", "Réglages et contrôles", "Réglages"],
      rules: ["Réglages & contrôles", "Réglages et contrôles", "Réglages"],
      sources: ["Suivi des arrivages"], simulation: ["Voir la simulation"]
    };
    (message.actions || []).forEach((action, index) => {
      if (!this.navigationHref(action)) return;
      let labels = names[action.target] || [];
      if (["page", "document", "new_document"].includes(action.target)) labels = [action.label, action.name,
        ...(action.target === "page" && Array.isArray(action.aliases) ? action.aliases.slice(0, 8) : [])]
        .filter(value => typeof value === "string" && value.length <= 140);
      if (action.target === "item") labels = [action.item_code];
      if (action.target === "source_list") labels = [action.source_list];
      labels.forEach((label) => { if (label && !aliases.has(label.toLowerCase())) aliases.set(label.toLowerCase(), { action, index, label }); });
    });
    const escapeRE = (text) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const pattern = aliases.size ? new RegExp("(?<![\\p{L}\\p{N}_])(?:" + [...aliases.values()].map((entry) => entry.label).sort((a, b) => b.length - a.length).map(escapeRE).join("|") + ")(?![\\p{L}\\p{N}_])", "giu") : null;
    const linked = (text) => {
      if (!pattern) return psaEsc(text);
      let html = "", offset = 0;
      for (const match of text.matchAll(pattern)) {
        const entry = aliases.get(match[0].toLowerCase());
        html += psaEsc(text.slice(offset, match.index)) + this.navigationLink(entry.action, entry.index, messageIndex, match[0], true);
        offset = match.index + match[0].length;
      }
      return html + psaEsc(text.slice(offset));
    };
    // Mise en forme limitée : aucun HTML ni URL du modèle n’est interprété.
    const text = String(message.text || "");
    const tokens = /\*\*([^*\n]+)\*\*|__([^_\n]+)__|`([^`\n]+)`|\[([^\]\n]+)\]\([^\n]*?\)/g;
    let html = "", offset = 0;
    for (const match of text.matchAll(tokens)) {
      html += linked(text.slice(offset, match.index));
      if (match[1] || match[2]) html += "<strong>" + linked(match[1] || match[2]) + "</strong>";
      else if (match[3]) html += "<code>" + psaEsc(match[3]) + "</code>";
      else html += linked(match[4]);
      offset = match.index + match[0].length;
    }
    return html + linked(text.slice(offset));
  }

  proposalHTML(proposal, index) {
    const expired = proposal.expiresAt <= Date.now();
    const state = proposal.state || (expired ? "expired" : "pending");
    const applied = proposal.openForm ? "Brouillon à vérifier" : proposal.routeResult ? (proposal.routeOpened ? "Parcours ouvert" : "Parcours à ouvrir") : "Opération confirmée";
    const labels = { applied, cancelled: "Proposition annulée", superseded: "Remplacée par votre nouvelle demande", expired: "Proposition expirée : demandez une nouvelle préparation", failed: "À préparer de nouveau avant confirmation" };
    return `<section class="ps-assistant-proposal" data-assistant-proposal="${psaEsc(state)}"><strong>${state === "pending" ? "Modification à confirmer" : psaEsc(labels[state] || "Proposition")}</strong><p>${psaEsc(proposal.summary || "Opération à vérifier")}</p><div class="ps-assistant-diff">${proposal.changes.map((change) => `<div><span>${psaEsc(change.label || change.field)}</span><span><del>${psaEsc(this.proposalValue(change, change.before))}</del><span aria-label="devient"> → </span><strong>${psaEsc(this.proposalValue(change, change.after))}</strong></span></div>`).join("")}</div>${state === "pending" ? `<p class="ps-assistant-note">Vérifiez l’opération, le document et les valeurs avant de confirmer.</p><div class="ps-assistant-actions"><button type="button" class="btn btn-primary btn-sm" data-assistant-confirm="${index}" ${this.confirming || this.busy ? "disabled" : ""}>${this.confirming ? "Confirmation…" : psaEsc(proposal.confirmation_label || "Confirmer la modification")}</button><button type="button" class="btn btn-default btn-sm" data-assistant-cancel="${index}" ${this.confirming || this.busy ? "disabled" : ""}>Annuler</button></div>` : ""}${proposal.receipt ? `<p class="ps-assistant-receipt" role="status">${psaEsc(proposal.receipt)}</p>` : ""}${proposal.openForm ? `<button type="button" class="btn btn-default btn-sm" data-assistant-open-draft="${index}">Ouvrir le document préparé</button>` : proposal.routeResult ? `<button type="button" class="btn btn-default btn-sm" data-assistant-open-route="${index}">Ouvrir le parcours</button>` : ""}</section>`;
  }

  render() {
    if (!allowed()) { this.syncChrome(); return; }
    if (!this.$body) return;
    const input = this.$body.find("[data-assistant-question]")[0];
    const caret = input && input === document.activeElement ? [input.selectionStart, input.selectionEnd] : null;
    const disabled = this.busy || this.confirming || this.statusBusy || !this.available();
    const waiting = this.statusBusy ? '<p role="status" class="ps-assistant-note">Connexion à l’assistant…</p>'
      : !this.available() && this.status ? `<p class="ps-assistant-unavailable" role="status">${psaEsc(this.status.message || "L’assistant est actuellement désactivé. Contactez le responsable.")}</p>` : "";
    const welcome = !this.messages.length ? `<article class="ps-assistant-welcome">Bonjour ! Je vous aide pour le stock, les achats et les inventaires. Posez votre question ou choisissez-en une.</article>${this.available() ? `<div class="ps-assistant-starters">${this.starters().map((text, index) => `<button type="button" class="btn btn-default btn-sm" data-assistant-starter="${index}" ${disabled ? "disabled" : ""}>${psaEsc(text)}</button>`).join("")}</div>` : ""}` : "";
    this.$widget.find('[data-assistant-reset]').prop("disabled", this.busy || this.confirming || this.statusBusy);
    this.$body.html(`<div class="ps-assistant" data-assistant-state="${this.statusBusy ? "loading" : this.available() ? "ready" : "unavailable"}">
      <div class="ps-assistant-context-bar"><span class="ps-assistant-eyebrow">À propos de</span><strong data-assistant-context>${psaEsc(this.contextLabel())}</strong></div>
      <button type="button" class="ps-assistant-context-reset" data-assistant-context-reset ${!Object.keys(this.selection).length ? "hidden" : ""} ${disabled ? "disabled" : ""}>Revenir à l’écran actuel</button>
      ${waiting}${this.remindersHTML()}
      <div class="ps-assistant-conversation" role="log" aria-live="polite" aria-label="Conversation avec l’assistant">${this.reminderListHTML()}${welcome}${this.messages.map((message, index) => `<article class="ps-assistant-message ps-assistant-${message.role === "user" ? "user" : "reply"}"><div class="ps-assistant-speaker">${message.role === "user" ? "Vous" : "Assistant"}${message.context ? `<span> · ${psaEsc(message.context)}</span>` : ""}</div><div class="ps-assistant-text">${this.messageHTML(message, index)}</div>${this.requestCostHTML(message.cost)}${message.actions && message.actions.length ? `<div class="ps-assistant-actions">${message.actions.map((action, actionIndex) => this.navigationLink(action, actionIndex, index, action.label || "Ouvrir")).join("")}</div>` : ""}${message.proposal ? this.proposalHTML(message.proposal, index) : ""}</article>`).join("")}${this.busy ? '<p class="ps-assistant-thinking" role="status">Lecture des informations et préparation de la réponse…</p>' : ""}</div>
      ${this.error ? `<div class="ps-assistant-error" role="alert"><p>${psaEsc(this.error)}</p>${this.requestCostHTML(this.failedUsage)}${!this.available() || this.failedQuestion ? `<button type="button" class="btn btn-default btn-sm" data-assistant-retry ${this.busy || this.confirming || this.statusBusy ? "disabled" : ""}>Réessayer</button>` : ""}</div>` : ""}
      <div class="ps-assistant-cost-strip"><span data-assistant-cost-summary>${psaEsc(this.costsSummary())}</span><button type="button" class="btn btn-default btn-xs" data-assistant-costs ${this.busy || this.confirming || this.statusBusy ? "disabled" : ""}>Coûts</button></div>
      <div class="ps-assistant-form" data-assistant-form><label class="ps-assistant-label sr-only" for="ps-assistant-question">Votre message</label><div class="ps-assistant-compose"><textarea id="ps-assistant-question" class="form-control" data-assistant-question rows="1" maxlength="1200" placeholder="Écrivez votre question…" aria-describedby="ps-assistant-compose-help" ${disabled ? "disabled" : ""}>${psaEsc(this.draft)}</textarea><button type="button" class="btn btn-primary btn-sm" data-assistant-send ${disabled ? "disabled" : ""}>${this.busy ? "En cours…" : "Envoyer"}</button></div><p class="ps-assistant-compose-help" id="ps-assistant-compose-help">Entrée pour envoyer · Maj + Entrée pour une nouvelle ligne</p></div>
    </div>`);
    this.resizeInput();
    const log = this.$body.find(".ps-assistant-conversation")[0];
    if (log) log.scrollTop = !this.remindersOpen && (this.messages.length || this.busy) ? log.scrollHeight : 0;
    this.syncChrome();
    if (caret && !disabled && this.isVisible() && !$(".modal.show, .modal.in").length) {
      const next = this.$body.find("[data-assistant-question]")[0]; next.focus(); next.setSelectionRange(...caret);
    }
  }

  async confirm(index) {
    const proposal = this.messages[index] && this.messages[index].proposal;
    if (!this.isVisible() || !proposal || proposal.state || this.confirming || this.busy) return;
    if (proposal.expiresAt <= Date.now()) { this.render(); return; }
    const epoch = this.viewEpoch;
    this.confirming = true; this.error = ""; this.render();
    try {
      const response = await frappe.call({ method: PSA_ASSISTANT_API + "confirm", type: "POST", silent: true,
        args: { token: proposal.token, kind: proposal.kind }, error: () => {} });
      const result = response && response.message;
      if (!result || response.exc || result.status !== "applied") throw new Error("confirmation");
      proposal.state = "applied"; proposal.receipt = result.message || (result.open_form ? "Brouillon à vérifier." : "Opération confirmée.");
      const form = result.open_form;
      if (form && NEW_DOCUMENTS.has(form.doctype) && form.doc && form.doc.doctype === form.doctype && form.doc.__islocal && !form.doc.docstatus) {
        proposal.openForm = form;
        proposal.receipt = result.message || "Brouillon à vérifier : il n’est pas enregistré.";
        if (epoch === this.viewEpoch && this.onPage()) this.openPreparedDraft(index, true);
      } else {
        if (result.doctype && result.name) {
          const action = { kind: "navigate", target: "document", doctype: result.doctype, name: result.name, label: "Voir le document" };
          if (this.navigationHref(action)) (this.messages[index].actions ||= []).push(action);
        }
        if (this.validResultRoute(result)) {
          proposal.routeResult = { route: result.route, route_options: result.route_options };
          if (epoch === this.viewEpoch && this.onPage()) proposal.routeOpened = this.openResultRoute(proposal.routeResult);
        }
      }
      if (proposal.kind === "update_container" && this.dashboard && epoch === this.viewEpoch) await this.dashboard.load();
      this.reminderKey = null; this.loadReminders();
    } catch (error) {
      proposal.state = "failed";
      this.error = this.errorText(error, "La confirmation n’a pas pu être vérifiée. Consultez le document avant de préparer une nouvelle opération.");
    } finally { this.confirming = false; this.render(); }
  }

  openPreparedDraft(index, confirmed = false) {
    const proposal = this.messages[index] && this.messages[index].proposal;
    const form = proposal && proposal.state === "applied" && proposal.openForm;
    if (!this.onPage() || !form || (!confirmed && (this.busy || this.confirming))) return;
    if (!NEW_DOCUMENTS.has(form.doctype) || form.doc?.doctype !== form.doctype) return;
    let name = proposal.draftLocalName;
    if (name) {
      // A native save renames the local document. Never sync the original receipt again.
      const savedName = frappe.model.new_names?.[name];
      name = savedName || name;
      if (!savedName && !window.locals?.[form.doctype]?.[name]) {
        this.error = "Ce brouillon n’est plus disponible dans cet onglet. Vérifiez vos documents avant de demander une nouvelle préparation.";
        this.render(); return;
      }
    } else {
      if (!form.doc.__islocal || form.doc.docstatus) return;
      const docs = frappe.model.sync(form.doc), doc = docs && docs[0];
      name = doc && doc.name;
      if (validName(name)) proposal.draftLocalName = name;
    }
    if (validName(name)) { this.minimize(); frappe.set_route("Form", form.doctype, name); }
  }

  openConfirmedRoute(index) {
    const proposal = this.messages[index] && this.messages[index].proposal;
    if (!this.onPage() || this.busy || this.confirming || proposal?.state !== "applied" || !proposal.routeResult) return;
    proposal.routeOpened = this.openResultRoute(proposal.routeResult);
    this.render();
  }

  validResultRoute(result) {
    const route = result && result.route;
    if (!Array.isArray(route)) return false;
    return (route.length === 3 && route[0] === "Form" && DOC_LINKS.has(route[1]) && validName(route[2])) ||
      (route.length === 2 && route[0] === "List" && DOC_LINKS.has(route[1])) ||
      (route.length === 1 && NAV_PAGES.has(route[0]));
  }

  openResultRoute(result) {
    if (!this.validResultRoute(result)) return false;
    const route = result.route, page = route.length === 1;
    const inventory = page && route[0] === "stock-entrepots" && result.route_options?.onglet === "inventaire";
    this.minimize();
    if (inventory) {
      this.pendingNativePage = { page: route[0], tab: "inventaire" };
      frappe.route_options = { onglet: "inventaire" };
    }
    frappe.set_route(...route);
    schedule();
    return true;
  }

  async cancel(index) {
    const proposal = this.messages[index] && this.messages[index].proposal;
    if (!this.isVisible() || !proposal || proposal.state || this.confirming || this.busy) return;
    this.confirming = true; this.error = ""; this.render();
    try {
      const response = await frappe.call({ method: PSA_ASSISTANT_API + "cancel", type: "POST", silent: true, args: { token: proposal.token, kind: proposal.kind }, error: () => {} });
      const result = response && response.message;
      if (!result || response.exc || result.status !== "cancelled") throw new Error("cancel");
      proposal.state = "cancelled";
    } catch (error) {
      this.error = this.errorText(error, "L’annulation n’a pas pu être vérifiée. La proposition reste en attente ; aucune confirmation n’a été envoyée.");
    } finally { this.confirming = false; this.render(); }
  }

  async navigate(action) {
    if (!this.isVisible() || this.busy || this.confirming || !this.navigationHref(action)) return;
    const epoch = this.viewEpoch;
    try {
      if (action.target === "new_document") { this.minimize(); frappe.new_doc(action.doctype); return; }
      if (["document", "item", "source_list"].includes(action.target)) {
        const doctype = action.target === "item" ? "Item" : action.target === "source_list" ? "Liste Commande Import" : action.doctype;
        const name = action.name || action.item_code || action.source_list;
        this.minimize(); frappe.set_route("Form", doctype, name); return;
      }
      if (action.target === "page") { this.minimize(); frappe.set_route(action.page); return; }
      const d = this.dashboard;
      if (d && this.context().screen === "pilotage") {
        if (["imports", "sources", "simulation"].includes(action.target) && !d.imports.data) await d.loadImports();
        if (epoch !== this.viewEpoch || !this.isVisible()) return;
        if (Object.hasOwn(PSA_ASSISTANT_TABS, action.target)) { d.tab = action.target === "rules" ? "settings" : action.target; this.minimize(); d.render(); }
        else if (action.target === "sources") { this.minimize(); d.showImportSources(); }
        else if (action.target === "simulation") {
          const row = d.imports.data && d.imports.data.rows.find(entry => entry.item_code === action.item_code && (!action.warehouse || entry.warehouse === action.warehouse));
          if (!row) throw new Error("missing row");
          this.minimize(); d.showImportDetail(row);
        } else if (action.target === "filter") {
          d.filters.search = action.item_code; d.pages = {}; d.$root.find('[data-filter="search"]').val(action.item_code); this.minimize(); d.render();
        }
        return;
      }
      const url = new URL(this.navigationHref(action), window.location.origin);
      frappe.route_options = Object.fromEntries(url.searchParams);
      this.minimize(); frappe.set_route("pilotage-stock-achats");
    } catch (_) { this.error = "L’écran demandé n’a pas pu être ouvert. Actualisez les données et réessayez."; this.render(); }
  }

  reminderContextKey() {
    const context = this.context();
    return JSON.stringify({ page: this.routeKey, screen: context.screen,
      supplier: context.supplier || null, warehouse: context.warehouse || context.filters?.warehouse || null });
  }

  async loadReminders(force = false) {
    if (!this.onPage()) return;
    const context = this.context(), key = this.reminderContextKey();
    if (!force && (this.reminderKey === key || this.reminderPendingKey === key)) return;
    const request = this.reminderRequest = (this.reminderRequest || 0) + 1;
    const page = this.routeKey;
    this.reminderPendingKey = key; this.remindersBusy = true; this.remindersError = "";
    try {
      const response = await frappe.call({ method: PSA_ASSISTANT_API + "reminders", type: "POST", silent: true,
        args: { context: JSON.stringify(context) }, error: () => {} });
      if (request !== this.reminderRequest || page !== this.routeKey || key !== this.reminderContextKey()) return;
      if (!response || response.exc || !response.message || !Array.isArray(response.message.items)) throw new Error("reminders");
      this.reminderItems = response.message.items.filter(item => item && this.navigationHref({ kind: "navigate", target: "document", doctype: item.doctype, name: item.name })).slice(0, 50);
      this.reminderCounts = response.message.counts || {}; this.remindersLimited = response.message.limited === true; this.reminderKey = key;
    } catch (_) {
      if (request === this.reminderRequest && page === this.routeKey) { this.remindersError = "Les rappels ne sont pas disponibles pour le moment."; this.reminderItems = []; this.reminderKey = key; }
    } finally {
      if (request === this.reminderRequest) { this.remindersBusy = false; this.reminderPendingKey = null; this.render(); }
    }
  }

  remindersHTML() {
    const items = this.reminderItems || [];
    return `<div class="ps-assistant-reminders"><button type="button" class="btn btn-default btn-xs" data-assistant-reminders aria-expanded="${!!this.remindersOpen}">À traiter${items.length ? " · " + items.length : ""}</button><span class="ps-assistant-note">Lecture sans IA</span></div>`;
  }

  reminderListHTML() {
    if (!this.remindersOpen) return "";
    const items = this.reminderItems || [];
    return `<div class="ps-assistant-reminder-list"><strong>Sélection de pièces à traiter</strong><p>Pièces datées du 01/08/2026 ou après, avec une étape encore ouverte.</p>${this.remindersLimited ? '<p>Liste limitée aux éléments consultés ; ce nombre n’est pas un total global.</p>' : ""}${this.remindersBusy ? '<p role="status">Lecture des pièces en attente…</p>' : this.remindersError ? `<p role="status">${psaEsc(this.remindersError)}</p>` : !items.length ? `<p>${this.remindersLimited ? 'La sélection est incomplète. Consultez les pièces dans leur écran natif.' : 'Aucune pièce à traiter parmi les éléments consultés.'}</p>` : items.map((item, index) => this.reminderItemHTML(item, index)).join("")}</div>`;
  }

  reminderItemHTML(item, index) {
    const metadata = (Array.isArray(item.metadata) ? item.metadata : []).filter(field => field
      && typeof field.label === "string" && typeof field.value === "string" && field.value).slice(0, 6);
    return `<article>
      <div class="ps-assistant-reminder-document"><span>${psaEsc(item.document_label || item.doctype)}</span><strong>${psaEsc(item.name)}</strong></div>
      ${metadata.length ? `<dl class="ps-assistant-reminder-metadata">${metadata.map(field => `<div><dt>${psaEsc(field.label)}</dt><dd>${psaEsc(field.value)}</dd></div>`).join("")}</dl>` : ""}
      <strong class="ps-assistant-reminder-action">${psaEsc(item.label || "Consulter la pièce")}</strong>
      <p>${psaEsc(item.detail || "")}</p>
      <a href="${psaEsc(this.navigationHref({kind: "navigate", target: "document", doctype: item.doctype, name: item.name}))}" data-assistant-reminder-view="${index}">Ouvrir la fiche</a>
      <button type="button" class="btn btn-link btn-xs" data-assistant-reminder-guide="${index}" ${this.busy || this.confirming ? "disabled" : ""}>Guide-moi</button>
    </article>`;
  }

  guideReminder(index) {
    const item = this.reminderItems[index];
    if (!item || this.busy || this.confirming) return;
    this.selection = { screen: (Object.hasOwn(FORM_SCREENS, item.doctype) ? FORM_SCREENS[item.doctype] : "stock"), doctype: item.doctype, name: item.name };
    this.draft = `Explique-moi ce qui reste à faire pour ${item.name} et guide-moi dans la saisie.`;
    this.remindersOpen = false; this.render(); this.focusInput();
  }

}

  let singleton = null, scheduled = null;
  function instance() { return allowed() ? singleton || (singleton = new StockAchatsAssistant()) : null; }
  function refresh() {
    scheduled = null;
    if (!allowed()) { if (singleton) singleton.activate(); return; }
    if (!singleton && !inspectRoute(null)) return;
    instance().activate();
  }
  function schedule() {
    if (!allowed()) return;
    if (scheduled !== null) return;
    scheduled = setTimeout(refresh, 40);
  }
  namespace.StockAchatsAssistant = StockAchatsAssistant;
  namespace.stock_achats_assistant = {
    get: instance, inspectRoute, isAllowed: allowed,
    registerPilotage(dashboard) {
      const assistant = instance();
      if (!assistant) return disabledBridge;
      assistant.pilotage = dashboard;
      // Old Pilotage callbacks remain scoped even when its async load ends on another allowed screen.
      return new Proxy(assistant, {
        get(target, property) {
          if (property === "onPage") return () => (frappe.get_route() || [])[0] === "pilotage-stock-achats" && target.onPage();
          if (property === "open") return (...args) => { if ((frappe.get_route() || [])[0] === "pilotage-stock-achats") return target.open(...args); };
          const value = target[property]; return typeof value === "function" ? value.bind(target) : value;
        }
      });
    }
  };
  $(function () {
    if (!allowed()) return;
    $(document).on("page-change.stockAchatsAssistant form-refresh.stockAchatsAssistant", schedule);
    $(document).on("change.stockAchatsAssistant input.stockAchatsAssistant click.stockAchatsAssistant", event => {
      if (!event.target.closest(".ps-assistant-widget, .modal")) schedule();
    });
    frappe.router.on("change", () => { if (singleton) singleton.activate(); schedule(); });
    // Custom pages finish their initial fetch after the Desk show event. Observe readiness without polling APIs.
    if (typeof MutationObserver !== "undefined") new MutationObserver(records => {
      if (records.some(record => !record.target.closest?.(".ps-assistant-widget, .modal"))) schedule();
    }).observe(document.body, { childList: true, subtree: true });
    schedule();
  });
})();
