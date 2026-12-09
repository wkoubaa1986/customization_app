/** Pilotage des stocks : lecture consolidée et réglages, sans mouvement automatique. */
frappe.pages["pilotage-stock-achats"].on_page_load = function (wrapper) {
  const page = frappe.ui.make_app_page({ parent: wrapper, title: "Pilotage stock & achats", single_column: true });
  $(wrapper).find(".layout-main-section").html(frappe.render_template("pilotage_stock_achats", {}));
  wrapper.psa = new PilotageStockAchats(wrapper, page);
};
frappe.pages["pilotage-stock-achats"].on_page_show = function (wrapper) {
  frappe.breadcrumbs.add({ type: "Custom", label: "Stock", route: "/app/stock" });
  if (wrapper.psa) {
    wrapper.psa.assistant.activate();
    const linked = wrapper.psa.queueAssistantRoute();
    if (wrapper.psa.data && !wrapper.psa.loading && !linked) wrapper.psa.load();
  }
};

const PSA_API = "customization_app.pilotage_stock.";
const PSA_SUPPLIERS_API = "customization_app.pilotage_fournisseurs.";
const PSA_IMPORT_API = "customization_app.pilotage_import.";
const PSA_IMPORT_SOURCES_API = "customization_app.pilotage_import_sources.";
const PSA_IMPORT_CONTAINERS_API = "customization_app.pilotage_import_containers.";
const PSA_ASSISTANT_TABS = {
  analysis: "Analyse", priorities: "Priorités", stocks: "Stocks", bundles: "Ensembles / bundles",
  purchases: "Achats en cours", imports: "Import & achat local", settings: "Réglages & contrôles", rules: "Réglages & contrôles"
};
const PSA_LIMIT = 60;
const PSA_STATUS = {
  rupture: ["Rupture", "danger"], critique: ["Critique", "danger"],
  a_anticiper: ["À anticiper", "warning"], a_regler: ["À régler", ""],
  a_verifier: ["À vérifier", "warning"], ok: ["Couvert", "good"]
};
const psaEsc = (value) => frappe.utils.escape_html(value == null ? "" : String(value));
const psaNum = (value) => value == null || value === "" || !Number.isFinite(Number(value)) ? "—" : Number(value).toLocaleString("fr-FR", { maximumFractionDigits: 3 });
const psaQty = (value, uom) => `${psaNum(value)}${uom ? ` ${psaEsc(uom)}` : ""}`;
const psaPrix = value => value == null ? "—" : Number(value).toLocaleString("fr-FR", {minimumFractionDigits:3, maximumFractionDigits:6});
const psaStockQty = (value, uom) => Number.isFinite(Number(value)) && Number(value) < 0
  ? `<span class="ps-negative-stock">${psaQty(value, uom)}</span>` : psaQty(value, uom);
const psaCommitQty = (value, uom) => {
  const number = value == null || value === "" ? NaN : Number(value);
  const text = `${Number.isFinite(number) ? number.toLocaleString("fr-FR", { maximumFractionDigits: 6 }) : "—"}${uom ? ` ${psaEsc(uom)}` : ""}`;
  return number < 0 ? `<span class="ps-negative-stock">${text}</span>` : text;
};
const psaStockCheckDetail = (kind, detail) => {
  const text = psaEsc(detail);
  if (!["negative", "hall_unassigned_demand", "blocked_stock"].includes(kind)) return text;
  return text.replace(/(^|[\s(])(-\d+(?:[.,]\d+)?(?:e[+-]?\d+)?)(?=\s|[.,;)]|$)/gi, (match, prefix, value) =>
    Number(value.replace(",", ".")) < 0 ? `${prefix}<span class="ps-negative-stock">${value}</span>` : match);
};
const psaDate = (value) => value ? psaEsc(frappe.datetime.str_to_user(String(value).slice(0, 10))) : "—";
const psaShort = (value) => String(value || "").replace(/ - [^-]+$/, "");
const psaImageURL = (value) => {
  if (typeof value !== "string" || !value.trim() || /[\u0000-\u001f]/.test(value)) return "";
  try {
    const url = new URL(value.trim(), window.location.origin);
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password ? url.href : "";
  } catch (_) { return ""; }
};
const psaLink = (doctype, name, label) => name ? `<a href="${psaEsc(frappe.utils.get_form_link(doctype, name))}">${psaEsc(label || name)}</a>` : "—";
const psaStatus = (status, label) => {
  const descriptor = label === "Hors assortiment Hall" ? [label, ""] : PSA_STATUS[status] || [label || status || "À vérifier", ""];
  return `<span class="ps-status${descriptor[1] ? ` ps-status-${descriptor[1]}` : ""}">${psaEsc(label || descriptor[0])}</span>`;
};


class PilotageStockAchats {
  constructor(wrapper, page) {
    this.$wrapper = $(wrapper);
    this.$root = this.$wrapper.find(".ps-page");
    this.page = page;
    this.data = null;
    this.loading = false;
    this.sequence = 0;
    this.tab = "analysis";
    this.pendingAssistantRoute = null;
    this.pages = {};
    this.photoItems = new Map();
    this.photoKeys = new Map();
    this.bundleView = { key: null, warehouse: "", state: "all", component: "" };
    this.imports = { data: null, loading: false, error: null, sequence: 0, delay: 0, lead: "" };
    this.localSuppliers = { data: null, error: null, loading: false, opened: new Set(), closed: new Set() };
    this.filters = { search: "", warehouse: "", group: "", status: "", period: 90, alertDays: 14 };
    const assistantBridge = window.customization_app?.stock_achats_assistant;
    this.assistant = (assistantBridge?.isAllowed?.() === true ? assistantBridge.registerPilotage?.(this) : null) || {
      onPage: () => false, activate() {}, syncChrome() {}, refreshContext() {}, open() {}, minimize() {}, viewEpoch: 0
    };
    page.set_primary_action("Actualiser", () => this.load(), "refresh");
    this.bind();
    this.queueAssistantRoute();
    this.load();
  }

  assistantAllowed() { return window.customization_app?.stock_achats_assistant?.isAllowed?.() === true; }

  part(name) { return this.$root.find(`[data-ps="${name}"]`); }
  panel(name) { return this.$root.find(`[data-panel="${name}"]`); }

  queueAssistantRoute() {
    const options = frappe.route_options;
    if (!options || String(options.pilotage_link) !== "1") return false;
    frappe.route_options = null;
    const tab = typeof options.tab === "string" && Object.hasOwn(PSA_ASSISTANT_TABS, options.tab) ? options.tab : "analysis";
    this.pendingAssistantRoute = {
      tab: tab === "rules" ? "settings" : tab,
      action: ["sources", "simulation", "filter"].includes(options.action) ? options.action : null,
      item_code: typeof options.item_code === "string" && options.item_code.length <= 140 ? options.item_code : null,
      warehouse: typeof options.warehouse === "string" && options.warehouse.length <= 140 ? options.warehouse : null
    };
    if (this.data && !this.loading) this.applyAssistantRoute();
    return true;
  }

  async applyAssistantRoute() {
    const link = this.pendingAssistantRoute;
    if (!link || !this.data) return;
    this.pendingAssistantRoute = null;
    if (!this.assistant.onPage()) return;
    const epoch = this.assistant.viewEpoch;
    this.tab = link.tab;
    if (link.item_code && ["filter", "simulation"].includes(link.action)) {
      this.filters.search = link.item_code;
      this.$root.find('[data-filter="search"]').val(link.item_code);
      this.pages = {};
    }
    if (!["sources", "simulation"].includes(link.action)) { this.render(); return; }
    // loadImports affiche déjà son état de chargement ; ne pas lancer un second appel via renderImports.
    if (!this.imports.data) await this.loadImports();
    if (!this.assistant.onPage() || epoch !== this.assistant.viewEpoch || !this.imports.data) return;
    this.render(); this.assistant.minimize();
    if (link.action === "sources") this.showImportSources();
    else {
      const row = this.imports.data.rows.find((entry) => entry.item_code === link.item_code && (!link.warehouse || entry.warehouse === link.warehouse));
      if (row) this.showImportDetail(row);
    }
  }

  bind() {
    let timer;
    this.part("supplier-search").on("input", () => {
      this.localSuppliers.closed.clear();
      this.renderLocalSuppliers();
    });
    this.$root.on("click", "[data-local-supplier]", (event) => {
      const button = $(event.currentTarget);
      const supplier = this.localSuppliers.data.fournisseurs[Number(button.attr("data-local-supplier"))].name;
      const {opened, closed} = this.localSuppliers;
      if (button.attr("aria-expanded") === "true") { opened.delete(supplier); closed.add(supplier); }
      else { opened.add(supplier); closed.delete(supplier); }
      this.renderLocalSuppliers();
      this.part("supplier-results").find(`[data-local-supplier="${button.attr("data-local-supplier")}"]`).trigger("focus");
    });
    this.$root.on("click", "[data-local-history]", (event) => {
      const [s, a] = $(event.currentTarget).attr("data-local-history").split(":").map(Number);
      const supplier = this.localSuppliers.data.fournisseurs[s];
      this.showLocalHistory(supplier, supplier.articles[a]);
    });
    this.$root.on("click", "[data-local-retry]", () => this.loadLocalSuppliers());
    this.$root.on("click", "[data-import-assistant]", (event) => {
      const row = this.imports.data && this.imports.data.rows[Number($(event.currentTarget).attr("data-import-assistant"))];
      if (row) this.assistant.open({ item_code: row.item_code, warehouse: row.warehouse }, "Explique-moi cet article et son besoin d’achat local.");
    });
    this.$root.on("input", '[data-filter="search"]', (event) => {
      clearTimeout(timer);
      timer = setTimeout(() => { this.filters.search = $(event.currentTarget).val() || ""; this.pages = {}; this.render(); }, 180);
    });
    this.$root.on("change", "select[data-filter]", (event) => {
      const key = $(event.currentTarget).attr("data-filter");
      this.filters[key] = ["period", "alertDays"].includes(key) ? Number($(event.currentTarget).val()) : $(event.currentTarget).val();
      this.pages = {};
      if (["period", "alertDays"].includes(key)) this.load(); else this.render();
    });
    this.$root.on("click", "[data-tab]", (event) => {
      this.tab = $(event.currentTarget).attr("data-tab");
      this.render();
    });
    this.$root.on("keydown", '[role="tab"]', (event) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
      const buttons = this.$root.find('[role="tab"]').toArray();
      const index = buttons.indexOf(event.currentTarget);
      const next = event.key === "Home" ? 0 : event.key === "End" ? buttons.length - 1 : (index + (event.key === "ArrowRight" ? 1 : -1) + buttons.length) % buttons.length;
      event.preventDefault(); buttons[next].focus(); $(buttons[next]).trigger("click");
    });
    this.$root.on("click", "[data-page-step]", (event) => {
      this.pages[this.tab] = Math.max(0, (this.pages[this.tab] || 0) + Number($(event.currentTarget).attr("data-page-step")));
      this.renderTab();
    });
    this.$root.on("click", "[data-row]", (event) => {
      const row = this.data.rows[Number($(event.currentTarget).attr("data-row"))];
      if (row) this.showRow(row);
    });
    this.$root.on("click", "[data-commitments]", (event) => {
      event.stopPropagation();
      const row = this.data.rows[Number($(event.currentTarget).attr("data-commitments"))];
      if (row) this.showCommitments(row);
    });
    this.$root.on("click", "[data-chart-status]", (event) => {
      const button = $(event.currentTarget);
      this.filters.warehouse = button.attr("data-chart-warehouse");
      this.filters.status = button.attr("data-chart-status");
      this.$root.find('[data-filter="warehouse"]').val(this.filters.warehouse);
      this.$root.find('[data-filter="status"]').val(this.filters.status);
      this.tab = "priorities";
      this.pages = {};
      this.render();
    });
    this.$root.on("click", "[data-photo]", (event) => { event.stopPropagation(); this.showPhoto($(event.currentTarget).attr("data-photo")); });
    this.$root.on("click", "[data-rule]", (event) => {
      const row = this.data.rows[Number($(event.currentTarget).attr("data-rule"))];
      if (row) this.editRule(row);
    });
    this.$root.on("click", "[data-bundle]", (event) => {
      const bundle = this.data.bundles[Number($(event.currentTarget).attr("data-bundle"))];
      if (bundle) this.showBundle(bundle, this.tab === "bundles" && this.bundleView.key ? this.bundleView.warehouse : null);
    });
    this.$root.on("click", "[data-bundle-model]", (event) => {
      const button = $(event.currentTarget);
      const group = (this.bundleGroupsView || [])[Number(button.attr("data-bundle-model"))];
      if (!group) return;
      this.bundleView = { key: group.key, warehouse: button.attr("data-bundle-warehouse") || this.filters.warehouse || this.bundleView.warehouse, state: "all", component: "" };
      this.pages.bundles = 0;
      this.renderTab();
      this.panel("bundles")[0].scrollIntoView({ block: "start" });
    });
    this.$root.on("click", "[data-bundle-back]", () => {
      this.bundleView.key = null;
      this.bundleView.component = "";
      this.pages.bundles = 0;
      this.renderTab();
      this.panel("bundles")[0].scrollIntoView({ block: "start" });
    });
    this.$root.on("change", "[data-bundle-state], [data-bundle-detail-warehouse]", (event) => {
      const field = $(event.currentTarget);
      const selector = field.is("[data-bundle-state]") ? "[data-bundle-state]" : "[data-bundle-detail-warehouse]";
      if (field.is("[data-bundle-state]")) {
        this.bundleView.state = field.val();
        if (["ready", "check"].includes(this.bundleView.state)) this.bundleView.component = "";
      }
      else { this.bundleView.warehouse = field.val(); this.bundleView.component = ""; }
      this.pages.bundles = 0;
      this.renderTab();
      this.panel("bundles").find(selector).trigger("focus");
    });
    this.$root.on("click", "[data-bundle-impact]", (event) => {
      this.bundleView.component = $(event.currentTarget).attr("data-bundle-impact");
      this.bundleView.state = "blocked";
      this.pages.bundles = 0;
      this.renderTab();
    });
    this.$root.on("click", "[data-bundle-impact-clear]", () => {
      this.bundleView.component = "";
      this.pages.bundles = 0;
      this.renderTab();
    });
    this.$root.on("click", '[data-action="add-rule"]', () => this.editRule());
    this.$root.on("click", '[data-action="retry"]', () => this.load());
    this.$root.on("change", "[data-import-delay], [data-import-lead]", (event) => {
      const input = event.currentTarget;
      if (input.hasAttribute("data-import-delay")) this.imports.delay = Number(input.value);
      else {
        const value = input.value.trim();
        if (value !== "" && (!Number.isInteger(Number(value)) || Number(value) < 0 || Number(value) > 730)) {
          input.setCustomValidity("Renseigner un nombre entier de 0 à 730 jours, ou laisser vide si inconnu."); input.reportValidity(); return;
        }
        input.setCustomValidity(""); this.imports.lead = value;
      }
      this.pages.imports = 0;
      this.loadImports();
    });
    this.$root.on("click", "[data-import-retry]", () => this.loadImports());
    this.$root.on("click", "[data-import-sources]", () => this.showImportSources());
    this.$root.on("click", "[data-import-detail]", (event) => {
      const row = this.imports.data && this.imports.data.rows[Number($(event.currentTarget).attr("data-import-detail"))];
      if (row) this.showImportDetail(row);
    });
  }

  async load() {
    const current = ++this.sequence;
    Object.assign(this.localSuppliers, {data: null, loading: false, error: null});
    this.imports.sequence += 1;
    this.imports.data = null;
    this.imports.loading = false;
    this.imports.error = null;
    this.loading = true;
    this.part("content").prop("hidden", true);
    this.part("state").prop("hidden", false).attr("role", "status").html("Chargement des stocks et des achats en cours…");
    this.part("freshness").text("Actualisation en cours…");
    try {
      const result = await frappe.call({ method: PSA_API + "get_dashboard", args: { period_days: this.filters.period, alert_days: this.filters.alertDays }, type: "POST", error: () => {} });
      if (current !== this.sequence) return;
      if (!result || result.exc || !result.message || !Array.isArray(result.message.rows)) throw new Error("Réponse de tableau de bord invalide.");
      this.data = result.message;
      for (const key of ["rows", "bundles", "purchases", "warehouses", "groups", "checks"]) this.data[key] = this.data[key] || [];
      this.data.meta = this.data.meta || {};
      this.groupIndex = new Map((this.data.group_tree || []).map((group) => [group.name, group]));
      this.photoItems.clear();
      this.photoKeys.clear();
      this.data.rows.forEach((row, index) => { row._index = index; });
      this.data.bundles.forEach((bundle, index) => { bundle._index = index; });
      this.populateFilters();
      this.part("state").prop("hidden", true);
      this.part("content").prop("hidden", false);
      this.render();
      this.assistant.activate();
    } catch (error) {
      if (current !== this.sequence) return;
      this.data = null;
      this.assistant.syncChrome();
      const denied = error && (error.status === 403 || /PermissionError|Not permitted|Permission denied|Accès refusé/i.test(String(error.responseText || error.message || "")));
      this.part("freshness").text("Données indisponibles");
      this.part("state").attr("role", "alert").html(`<h3>${denied ? "Accès réservé" : "Chargement impossible"}</h3><p>${denied ? "Ce tableau de bord est réservé aux utilisateurs autorisés au pilotage stock et achats." : "Les données n’ont pas pu être chargées. Vous pouvez réessayer."}</p><button type="button" class="btn btn-default btn-sm" data-action="retry">Réessayer</button>`);
    } finally {
      if (current === this.sequence) {
        this.loading = false;
        if (this.data) this.applyAssistantRoute();
      }
    }
  }

  populateFilters() {
    const fill = (key, first, entries) => {
      const select = this.$root.find(`[data-filter="${key}"]`);
      select.html(`<option value="">${first}</option>` + entries.map(([value, label]) => `<option value="${psaEsc(value)}">${psaEsc(label)}</option>`).join(""));
      if (!entries.some(([value]) => value === this.filters[key])) this.filters[key] = "";
      select.val(this.filters[key]);
    };
    fill("warehouse", "Tous les entrepôts", this.data.warehouses.map((w) => [w.name, w.label || psaShort(w.name)]));
    fill("group", "Toutes les familles", this.data.group_tree && this.data.group_tree.length
      ? this.data.group_tree.map((group) => [group.name, `${"\u00a0\u00a0".repeat(group.depth)}${group.depth ? "↳ " : ""}${group.name}`])
      : this.data.groups.map((name) => [name, name]));
    fill("status", "Tous les états", Object.entries(PSA_STATUS).map(([value, spec]) => [value, spec[0]]));
  }

  matches(item, extra = "") {
    if (this.filters.group && item.item_group !== this.filters.group) {
      const parent = this.groupIndex && this.groupIndex.get(this.filters.group);
      const current = this.groupIndex && this.groupIndex.get(item.item_group);
      if (!parent || !current || !(current.lft > parent.lft && current.rgt < parent.rgt)) return false;
    }
    const text = [item.item_code, item.item_name, extra].join(" ").toLocaleLowerCase("fr");
    return this.filters.search.trim().toLocaleLowerCase("fr").split(/\s+/).filter(Boolean).every((word) => text.includes(word));
  }

  rows(ignoreStatus = false) {
    return this.data.rows.filter((row) => this.matches(row)
      && (!this.filters.warehouse || row.warehouse === this.filters.warehouse)
      && (ignoreStatus || !this.filters.status || row.status === this.filters.status));
  }

  eligibleRows(ignoreStatus = false) {
    const unique = new Map();
    this.rows(ignoreStatus).forEach((row) => {
      if (row.recommendation_eligible !== false && row.recommendation_eligible !== 0) unique.set(`${row.item_code}\u0000${row.warehouse}`, row);
    });
    return Array.from(unique.values());
  }

  hallWarehouse(name) {
    const configured = this.data && this.data.meta && this.data.meta.scope_info && this.data.meta.scope_info.hall_warehouse;
    if (configured) return name === configured;
    return Boolean(this.data && this.data.warehouses.some((warehouse) => warehouse.name === name && warehouse.category === "Hall"));
  }

  scopeBadge(row) {
    return this.hallWarehouse(row.warehouse) && (row.recommendation_eligible === false || row.recommendation_eligible === 0)
      && row.status_label !== "Hors assortiment Hall"
      ? '<span class="ps-status">Hors assortiment Hall</span>' : "";
  }

  render() {
    if (!this.data) return;
    this.$root.toggleClass("ps-local-buying", ["suppliers", "sourcing"].includes(this.tab));
    const meta = this.data.meta;
    const date = meta.as_of ? `${psaDate(meta.as_of)} ${psaEsc(String(meta.as_of).slice(11, 16))}` : "date non communiquée";
    this.part("freshness").html(`Actualisé le ${date}${meta.company ? ` · ${psaEsc(meta.company)}` : ""} · historique ${psaNum(meta.period_days || this.filters.period)} jours`);
    this.part("commitment-scope").prop("hidden", !meta.commitments_since).html(meta.commitments_since ? `Engagements clients : commandes datées depuis le <strong>${psaDate(meta.commitments_since)}</strong>, pour leur quantité restant à livrer. Les anciennes commandes sont exclues du calcul du pilotage et consultables en cliquant sur « Engagé ».` : "");
    const rows = this.eligibleRows();
    const hall = this.hallWarehouse(this.filters.warehouse);
    this.part("scope").prop("hidden", !hall).html(hall ? `Hall : <strong>${psaNum(new Set(this.eligibleRows(true).map((r) => r.item_code)).size)} référence(s) affectée(s)</strong> dans les filtres. Affectation par sortie principale, règle explicite ou stock cible Hall. Les zones de rangement ne définissent pas cet assortiment ; les autres stocks réels restent visibles dans Stocks et les contrôles.` : "");
    const counters = [
      ["Ruptures", rows.filter((r) => r.status === "rupture").length, "Articles / entrepôts"],
      ["Besoins critiques ou à anticiper", rows.filter((r) => ["critique", "a_anticiper"].includes(r.status)).length, "Articles / entrepôts"],
      ["Solutions internes proposées", rows.filter((r) => ["transfer", "transform"].includes((r.action || {}).kind)).length, "À examiner avant achat"],
      ["Réglages ou vérifications", rows.filter((r) => ["a_regler", "a_verifier"].includes(r.status)).length, "Qualité des prévisions"]
    ];
    this.part("summary").html(counters.map(([label, count, note]) => `<div class="ps-stat"><span class="ps-stat-label">${label}</span><strong class="ps-stat-value">${psaNum(count)}</strong><span class="ps-muted">${note}</span></div>`).join(""));
    const warnings = (meta.warnings || []).map((warning) => typeof warning === "string" ? warning : warning.message || warning.detail || warning.title || "").filter(Boolean);
    this.part("notices").html(warnings.length ? `<details class="ps-methods"><summary>Comprendre les calculs</summary><ul>${warnings.map((warning) => `<li>${psaEsc(warning)}</li>`).join("")}</ul></details>` : "");
    this.$root.find("[data-tab]").each((_, element) => {
      const active = $(element).attr("data-tab") === this.tab;
      $(element).attr("aria-selected", String(active)).toggleClass("btn-primary", active).toggleClass("btn-default", !active);
    });
    this.$root.find("[data-panel]").each((_, element) => $(element).prop("hidden", $(element).attr("data-panel") !== this.tab));
    this.renderTab();
    this.assistant.refreshContext();
  }

  renderTab() {
    if (!this.data) return;
    const renderer = { analysis: "renderAnalysis", priorities: "renderPriorities", stocks: "renderStocks", bundles: "renderBundles", purchases: "renderPurchases", suppliers: "renderLocalSuppliers", sourcing: "renderSourcing", imports: "renderImports", settings: "renderSettings" }[this.tab];
    if (renderer) { this[renderer](); this.bindPhotoErrors(this.panel(this.tab)); }
  }

  paginate(items) {
    const last = Math.max(0, Math.ceil(items.length / PSA_LIMIT) - 1);
    const index = Math.max(0, Math.min(this.pages[this.tab] || 0, last));
    this.pages[this.tab] = index;
    const start = index * PSA_LIMIT;
    return {
      items: items.slice(start, start + PSA_LIMIT),
      footer: `<div class="ps-pager"><span class="ps-muted">${items.length ? `${start + 1}–${Math.min(start + PSA_LIMIT, items.length)} sur ${psaNum(items.length)}` : "Aucun résultat"}</span><div class="ps-pager-controls"><button type="button" class="btn btn-default btn-sm" data-page-step="-1" ${index === 0 ? "disabled" : ""}>Précédent</button><button type="button" class="btn btn-default btn-sm" data-page-step="1" ${index >= last ? "disabled" : ""}>Suivant</button></div></div>`
    };
  }

  table(headers, content, options = "") {
    if (!content) return '<div class="ps-empty">Aucun résultat pour les filtres sélectionnés.</div>';
    return `<div class="ps-table-wrap"><table class="ps-table ${options}"><thead><tr>${headers.map((h) => `<th scope="col">${h}</th>`).join("")}</tr></thead><tbody>${content}</tbody></table></div>`;
  }

  photo(item, large = false) {
    const source = psaImageURL(item.image);
    const size = large ? " ps-photo-large" : "";
    if (!source) return `<span class="ps-photo${size}" role="img" aria-label="Photo indisponible"><span class="ps-photo-placeholder">Photo<br>absente</span></span>`;
    const identity = JSON.stringify([item.item_code, source, item.image_source, item.image_source_item]);
    let key = this.photoKeys.get(identity);
    if (!key) { key = String(this.photoKeys.size + 1); this.photoKeys.set(identity, key); this.photoItems.set(key, item); }
    const label = item.image_source === "modele" ? `Photo du modèle ${item.image_source_item || "associé"}, utilisée pour ${item.item_code}` : `Photo de ${item.item_name || item.item_code}`;
    return `<button type="button" class="ps-photo${size}" data-photo="${key}" aria-label="${psaEsc(`Agrandir — ${label}`)}" title="${psaEsc(label)}"><img data-photo-image src="${psaEsc(source)}" loading="lazy" decoding="async" referrerpolicy="no-referrer" alt="${psaEsc(label)}"></button>`;
  }

  bindPhotoErrors(container) {
    container.find("img[data-photo-image]").each((_, img) => {
      const fail = () => {
        const holder = img.closest(".ps-photo, .ps-photo-view");
        if (!holder) return;
        holder.innerHTML = '<span class="ps-photo-placeholder">Photo<br>indisponible</span>';
        holder.removeAttribute("data-photo");
        holder.setAttribute("aria-label", "Photo indisponible");
        holder.setAttribute("title", "Photo indisponible");
        if (holder.tagName === "BUTTON") holder.disabled = true;
      };
      $(img).one("error", fail);
      if (img.complete && !img.naturalWidth) fail();
    });
  }

  bindDialogPhotos(container) {
    container.on("click", "[data-photo]", (event) => { event.stopPropagation(); this.showPhoto($(event.currentTarget).attr("data-photo")); });
    this.bindPhotoErrors(container);
  }

  showPhoto(key) {
    const item = this.photoItems.get(String(key));
    if (!item) return;
    const source = psaImageURL(item.image);
    if (!source) return;
    const caption = item.image_source === "modele" ? `Photo reprise du modèle ${item.image_source_item || "associé"} ; l’article ${item.item_code} ne possède pas de photo propre.` : `Photo de l’article ${item.item_code}.`;
    const dialog = new frappe.ui.Dialog({ title: item.item_name || item.item_code, size: "large", fields: [{ fieldname: "photo", fieldtype: "HTML" }] });
    dialog.fields_dict.photo.$wrapper.html(`<div class="ps-dialog"><div class="ps-photo-view"><img class="ps-photo-full" data-photo-image src="${psaEsc(source)}" decoding="async" referrerpolicy="no-referrer" alt="${psaEsc(item.item_name || item.item_code)}"></div><p class="ps-photo-caption">${psaEsc(caption)}</p></div>`);
    this.bindPhotoErrors(dialog.fields_dict.photo.$wrapper);
    dialog.show();
  }

  itemCell(item) { return `<div class="ps-item-with-photo">${this.photo(item)}<div class="ps-item-text"><span class="ps-item-name">${psaEsc(item.item_name || item.item_code)}</span><span class="ps-item-code">${psaLink("Item", item.item_code)}</span>${item.is_template ? '<span class="ps-status">Base / modèle stocké</span>' : ""}${item.image_source === "modele" ? '<span class="ps-cell-note">Photo du modèle</span>' : ""}</div></div>`; }

  engagedLink(row, labelOnly = false) {
    const text = labelOnly ? "Engagé" : `Engagé ${psaNum(row.reserved_qty)}`;
    if (!(Number(row.reserved_qty) > 0) && !(Number(row.excluded_commitment_qty) > 0)) return text;
    return `<button type="button" class="ps-commitment-link" data-commitments="${row._index}" aria-label="${psaEsc(`Voir l’origine des ${psaNum(row.reserved_qty)} ${row.uom || ""} engagés pour ${row.item_code}, ${psaShort(row.warehouse)}`)}" title="Voir les documents et quantités à l’origine des engagements">${text}</button>`;
  }

  historyNote(row) {
    return row.historical_threshold_qty == null ? "" : `<span class="ps-cell-note">Seuil historique : ${psaQty(row.historical_threshold_qty, row.uom)} / ${psaNum(row.historical_alert_days)} j</span>`;
  }

  componentUsage() {
    const usage = new Map();
    this.data.bundles.forEach((bundle) => (bundle.components || []).forEach((component) => {
      if (!(Number(component.required_qty) > 0) || !component.item_code) return;
      if (!usage.has(component.item_code)) usage.set(component.item_code, new Map());
      usage.get(component.item_code).set(bundle.item_code, bundle);
    }));
    return usage;
  }

  analysisData() {
    const rows = this.eligibleRows();
    const grouped = new Map();
    rows.forEach((row) => {
      if (!grouped.has(row.warehouse)) grouped.set(row.warehouse, { warehouse: row.warehouse, total: 0, counts: {} });
      const entry = grouped.get(row.warehouse);
      const status = PSA_STATUS[row.status] ? row.status : "a_verifier";
      entry.total += 1;
      entry.counts[status] = (entry.counts[status] || 0) + 1;
    });
    const severity = { rupture: 0, critique: 1, a_anticiper: 2, a_verifier: 3, a_regler: 4, ok: 5 };
    const urgentOrder = (a, b) => (severity[a.status] ?? 9) - (severity[b.status] ?? 9)
      || (a.coverage_days ?? Infinity) - (b.coverage_days ?? Infinity)
      || String(a.warehouse).localeCompare(String(b.warehouse), "fr");
    const coverage = rows.filter((row) => Number(row.avg_daily) > 0 && row.coverage_days != null
      && Number.isFinite(Number(row.coverage_days)) && Number(row.coverage_days) >= 0)
      .sort((a, b) => Number(a.coverage_days) - Number(b.coverage_days) || urgentOrder(a, b) || String(a.item_code).localeCompare(String(b.item_code), "fr"))
      .slice(0, 8);
    const usage = this.componentUsage();
    const components = new Map();
    rows.filter((row) => ["rupture", "critique", "a_anticiper"].includes(row.status) && usage.has(row.item_code)).forEach((row) => {
      const previous = components.get(row.item_code);
      if (!previous || urgentOrder(row, previous) < 0) components.set(row.item_code, row);
    });
    const impact = Array.from(components.values()).map((row) => ({ row, count: usage.get(row.item_code).size }))
      .sort((a, b) => b.count - a.count || urgentOrder(a.row, b.row) || String(a.row.item_code).localeCompare(String(b.row.item_code), "fr"))
      .slice(0, 6);
    return { warehouses: Array.from(grouped.values()).sort((a, b) => b.total - a.total || String(a.warehouse).localeCompare(String(b.warehouse), "fr")), coverage, impact };
  }

  renderAnalysis() {
    const data = this.analysisData();
    const statuses = ["rupture", "critique", "a_anticiper", "a_verifier", "a_regler", "ok"];
    const warehouseMax = Math.max(1, ...data.warehouses.map((entry) => entry.total));
    const coverageMax = Math.max(1, ...data.coverage.map((row) => Math.max(Number(row.coverage_days), Number(row.lead_time_days) > 0 ? Number(row.lead_time_days) : 0)));
    const impactMax = Math.max(1, ...data.impact.map((entry) => entry.count));
    const width = (value, max) => (Math.max(0, Math.min(Number(value) / max * 100, 100))).toFixed(3);
    const empty = (text) => `<div class="ps-empty">${psaEsc(text)}</div>`;
    const warehouseChart = data.warehouses.map((entry) => {
      const label = (this.data.warehouses.find((warehouse) => warehouse.name === entry.warehouse) || {}).label || psaShort(entry.warehouse);
      return `<div class="ps-stack-row"><span class="ps-chart-label">${psaEsc(label)}</span><div class="ps-stack-track"><div class="ps-stack-bar" style="width:${width(entry.total, warehouseMax)}%">${statuses.filter((status) => entry.counts[status]).map((status) => {
        const count = entry.counts[status];
        const description = `${label} : ${psaNum(count)} couple(s) article / entrepôt — ${PSA_STATUS[status][0]}. Ouvrir le détail.`;
        return `<button type="button" class="ps-chart-segment ps-series-${status}" style="flex:${count}" data-chart-warehouse="${psaEsc(entry.warehouse)}" data-chart-status="${status}" aria-label="${psaEsc(description)}" title="${psaEsc(description)}">${count / warehouseMax >= 0.055 ? psaNum(count) : ""}</button>`;
      }).join("")}</div></div><span class="ps-chart-total">${psaNum(entry.total)}</span></div>`;
    }).join("");
    const coverageChart = data.coverage.map((row) => {
      const leadKnown = Number(row.lead_time_days) > 0 && Number.isFinite(Number(row.lead_time_days));
      const caption = `${row.item_code}, ${psaShort(row.warehouse)} : couverture ${psaNum(row.coverage_days)} jours ; ${leadKnown ? `délai ${psaNum(row.lead_time_days)} jours` : "délai à renseigner"}. Ouvrir l’article.`;
      return `<div class="ps-chart-photo-row">${this.photo(row)}<button type="button" class="ps-chart-entry" data-row="${row._index}" data-chart-coverage="${psaEsc(row.item_code)}" aria-label="${psaEsc(caption)}"><span class="ps-chart-entry-head"><span class="ps-chart-entry-title">${psaEsc(row.item_name || row.item_code)}<small>${psaEsc(row.item_code)} · ${psaEsc(psaShort(row.warehouse))}</small></span><span class="ps-chart-entry-value">${psaNum(row.coverage_days)} j</span></span><span class="ps-metric-track" style="display:block"><span class="ps-coverage-fill" style="display:block;width:${width(row.coverage_days, coverageMax)}%"></span>${leadKnown ? `<span class="ps-lead-marker" style="left:${width(row.lead_time_days, coverageMax)}%"></span>` : ""}</span><span class="ps-chart-entry-note">${leadKnown ? `Délai : ${psaNum(row.lead_time_days)} j` : "Délai à renseigner"} · consommation ${psaQty(row.avg_daily, row.uom)} / jour</span></button></div>`;
    }).join("");
    const impactChart = data.impact.map(({ row, count }) => `<div class="ps-chart-photo-row">${this.photo(row)}<button type="button" class="ps-chart-entry" data-row="${row._index}" data-chart-impact="${psaEsc(row.item_code)}" aria-label="${psaEsc(`${row.item_code} : utilisé par ${count} ensembles distincts. Ouvrir l’article.`)}"><span class="ps-chart-entry-head"><span class="ps-chart-entry-title">${psaEsc(row.item_name || row.item_code)}<small>${psaEsc(row.item_code)} · ${psaEsc(psaShort(row.warehouse))} · ${psaEsc(row.uom)}</small></span><span class="ps-chart-entry-value">${psaNum(count)} ensemble(s)</span></span><span class="ps-metric-track" style="display:block"><span class="ps-impact-fill" style="display:block;width:${width(count, impactMax)}%"></span></span><span class="ps-chart-entry-note">${psaEsc(row.status_label || PSA_STATUS[row.status][0])} · entrepôt le plus urgent dans les filtres</span></button></div>`).join("");
    this.panel("analysis").html(`<div class="ps-analysis">
      <section class="ps-chart ps-chart-wide" aria-labelledby="ps-chart-warehouse-title"><h3 id="ps-chart-warehouse-title">Urgences par entrepôt</h3><p class="ps-chart-intro">Nombre de couples article / entrepôt suivis, chaque couple compté une fois. Touchez une portion pour ouvrir les articles correspondants.</p><div class="ps-chart-legend">${statuses.map((status) => `<span><i class="ps-chart-swatch ps-series-${status}" aria-hidden="true"></i>${PSA_STATUS[status][0]}</span>`).join("")}</div>${warehouseChart ? `<div class="ps-chart-list">${warehouseChart}</div><div class="ps-chart-scale ps-stack-scale"><span>0</span><span>${psaNum(warehouseMax)} couples article / entrepôt</span></div>` : empty("Aucune référence suivie dans les filtres sélectionnés.")}</section>
      <section class="ps-chart" aria-labelledby="ps-chart-coverage-title"><h3 id="ps-chart-coverage-title">Couverture et délai</h3><p class="ps-chart-intro">Les huit couvertures du disponible les plus courtes, parmi les articles consommés. Touchez une ligne pour examiner l’article.</p><div class="ps-chart-legend"><span><i class="ps-chart-swatch ps-coverage-fill" aria-hidden="true"></i>Couverture du disponible (jours)</span><span>│ Délai d’approvisionnement connu</span></div>${coverageChart ? `<div class="ps-chart-list">${coverageChart}</div><div class="ps-chart-scale"><span>0 jour</span><span>${psaNum(coverageMax)} jours</span></div>` : empty("Aucune couverture calculable dans ces filtres : une consommation positive est nécessaire.")}</section>
      <section class="ps-chart" aria-labelledby="ps-chart-impact-title"><h3 id="ps-chart-impact-title">Composants communs à surveiller</h3><p class="ps-chart-intro">Impact potentiel sur le catalogue, pas des commandes bloquées. Six composants urgents, classés par nombre d’ensembles distincts qui les consomment.</p>${impactChart ? `<div class="ps-chart-list">${impactChart}</div><div class="ps-chart-scale"><span>0 ensemble</span><span>${psaNum(impactMax)} ensembles distincts</span></div>` : empty("Aucun composant urgent partagé par un ensemble dans ces filtres.")}</section>
    </div>`);
  }

  renderPriorities() {
    const order = { rupture: 0, critique: 1, a_anticiper: 2, a_verifier: 3, a_regler: 4, ok: 5 };
    const rows = this.eligibleRows().filter((row) => row.status !== "ok" || this.filters.status === "ok").sort((a, b) => (order[a.status] ?? 9) - (order[b.status] ?? 9) || (a.coverage_days ?? Infinity) - (b.coverage_days ?? Infinity) || String(a.item_name).localeCompare(String(b.item_name), "fr"));
    const page = this.paginate(rows);
    this.panel("priorities").html(`<div class="ps-panel-head"><div><h3>${this.filters.status === "ok" ? "Articles couverts" : "Priorités à examiner"}</h3><p class="ps-muted">${this.filters.status === "ok" ? "Références suivies correspondant au filtre Couvert et au graphique." : "Classement par urgence. Les transferts et transformations proposés restent à vérifier dans les outils existants."}</p></div></div>` + this.table(
      ["Article", "Entrepôt", "État", 'Disponible après engagements<span class="ps-cell-note">Physique − engagé</span>', "Couverture / délai", "Action proposée"],
      page.items.map((row) => `<tr><td class="ps-item">${this.itemCell(row)}</td><td>${psaEsc(psaShort(row.warehouse))}</td><td>${psaStatus(row.status, row.status_label)}${this.historyNote(row)}</td><td class="ps-number">${psaStockQty(row.available_qty, row.uom)}<span class="ps-cell-note">Physique ${psaStockQty(row.qty)} · ${this.engagedLink(row)}</span></td><td class="ps-number">${row.coverage_days == null ? "—" : `${psaNum(row.coverage_days)} j`}<span class="ps-cell-note">Délai ${row.lead_time_days == null ? "à renseigner" : `${psaNum(row.lead_time_days)} j`}</span></td><td><button type="button" class="btn btn-default btn-xs" data-row="${row._index}">${psaEsc((row.action || {}).label || "Voir le détail")}</button>${row.order_by ? `<span class="ps-cell-note">Commander avant le ${psaDate(row.order_by)}</span>` : ""}</td></tr>`).join("")) + page.footer);
  }

  renderStocks() {
    const rows = this.rows();
    const grouped = new Map();
    rows.forEach((row) => {
      if (!grouped.has(row.item_code)) grouped.set(row.item_code, { ...row, cells: new Map() });
      grouped.get(row.item_code).cells.set(row.warehouse, row);
    });
    const items = Array.from(grouped.values()).sort((a, b) => String(a.item_name).localeCompare(String(b.item_name), "fr"));
    const warehouses = this.data.warehouses.filter((w) => !this.filters.warehouse || w.name === this.filters.warehouse);
    const page = this.paginate(items);
    this.panel("stocks").html('<div class="ps-panel-head"><div><h3>Comparaison des entrepôts</h3><p class="ps-muted">Chaque cellule distingue le stock physique du disponible. Une case vide signifie que la ligne ne correspond pas au périmètre ou aux filtres.</p></div></div>' + this.table(
      ["Article / unité", ...warehouses.map((w) => psaEsc(w.label || psaShort(w.name)))],
      page.items.map((item) => `<tr><td class="ps-item">${this.itemCell(item)}<span class="ps-cell-note">${psaEsc(item.uom)}</span></td>${warehouses.map((warehouse) => {
        const row = item.cells.get(warehouse.name);
        if (!row) return '<td class="ps-number">—</td>';
        return `<td class="ps-number"><div>Physique ${psaStockQty(row.qty)}</div><div>${this.engagedLink(row)}</div><div title="Disponible après engagements = stock physique − quantité engagée">Disponible <strong>${psaStockQty(row.available_qty)}</strong></div>${psaStatus(row.status, row.status_label)}${this.scopeBadge(row) ? `<div>${this.scopeBadge(row)}</div>` : ""}<div style="margin-top:5px"><button type="button" class="btn btn-default btn-xs" data-row="${row._index}" aria-label="${psaEsc(`Détail ${row.item_code} — ${warehouse.label || warehouse.name}`)}">Détail</button></div></td>`;
      }).join("")}</tr>`).join(""), "ps-matrix") + page.footer);
  }

  bundleStatus(entry, exchange = false) {
    const status = entry.status;
    if (status === "ok") return psaStatus("ok", exchange ? "Sorties disponibles" : "Composants disponibles");
    if (status === "rupture") return psaStatus("rupture", "Stock composant insuffisant");
    if (PSA_STATUS[status]) return psaStatus(status);
    if ((entry.issues || []).length) return psaStatus("a_verifier");
    return entry.capacity > 0 ? psaStatus("ok", "Disponible à composer") : psaStatus("rupture", "Capacité nulle");
  }

  bundleEntry(bundle, warehouse) {
    return (bundle.by_warehouse || []).find((entry) => entry.warehouse === warehouse);
  }

  bundleState(entry) {
    if (!entry || entry.capacity == null || !Number.isFinite(Number(entry.capacity)) || entry.status === "a_verifier" || (entry.issues || []).length) return "check";
    return Number(entry.capacity) > 0 ? "ready" : "blocked";
  }

  bundleMissing(entry) {
    return this.bundleState(entry) === "blocked"
      ? [...new Set((entry.limiting_components || []).map((c) => typeof c === "string" ? c : c.item_code).filter(Boolean))] : [];
  }

  bundleCounts(bundles, warehouse) {
    const counts = { ready: 0, blocked: 0, check: 0 };
    bundles.forEach((bundle) => {
      const entry = this.bundleEntry(bundle, warehouse);
      if (!this.filters.status || (entry && entry.status === this.filters.status)) counts[this.bundleState(entry)]++;
    });
    return counts;
  }

  bundleCountLabels(counts) {
    return `<span class="ps-bundle-counts">${psaStatus("ok", `${psaNum(counts.ready)} réalisable(s)`)}${psaStatus("rupture", `${psaNum(counts.blocked)} bloquée(s)`)}${counts.check ? psaStatus("a_verifier", `${psaNum(counts.check)} à vérifier`) : ""}</span>`;
  }

  bundleFamilyPath(name) {
    const names = [], seen = new Set();
    while (name && !seen.has(name)) {
      seen.add(name); names.unshift(name);
      name = (this.groupIndex.get(name) || {}).parent;
    }
    return names.join(" › ");
  }

  groupedBundles() {
    const groups = new Map();
    this.data.bundles.forEach((bundle) => {
      const model = bundle.variant_of && bundle.model;
      const extra = [model && model.item_code, model && model.item_name,
        ...(bundle.variant_attributes || []).map((a) => `${a.attribute} ${a.value || ""}`),
        ...(bundle.components || []).map((c) => `${c.item_code} ${c.item_name}`)].filter(Boolean).join(" ");
      if (!this.matches(bundle, extra) || (this.filters.status && !(bundle.by_warehouse || []).some((entry) =>
        (!this.filters.warehouse || entry.warehouse === this.filters.warehouse) && entry.status === this.filters.status))) return;
      const key = `${model ? "model" : "bundle"}:${model ? model.item_code : bundle.item_code}`;
      if (!groups.has(key)) groups.set(key, { key, model: Boolean(model), item: model || bundle, variants: [] });
      groups.get(key).variants.push(bundle);
    });
    return [...groups.values()].sort((a, b) =>
      ((this.groupIndex.get(a.item.item_group) || {}).lft || 0) - ((this.groupIndex.get(b.item.item_group) || {}).lft || 0)
      || String(a.item.item_name).localeCompare(String(b.item.item_name), "fr"));
  }

  renderBundles() {
    const warehouses = this.data.warehouses.filter((w) => !this.filters.warehouse || w.name === this.filters.warehouse);
    const groups = this.groupedBundles();
    this.bundleGroupsView = groups;
    if (this.bundleView.key) {
      const group = groups.find((entry) => entry.key === this.bundleView.key);
      if (group) { this.renderBundleModel(group, warehouses); return; }
      this.panel("bundles").html('<button type="button" class="btn btn-default btn-sm" data-bundle-back>← Tous les modèles et ensembles</button><div class="ps-empty">Aucune variante de ce modèle ne correspond aux filtres. Modifiez les filtres ou revenez à la liste.</div>');
      return;
    }
    const page = this.paginate(groups);
    const note = "Une variante est réalisable si les composants disponibles permettent de préparer au moins un exemplaire dans cet entrepôt. Les variantes partagent des composants : leurs capacités ne s’additionnent pas.";
    this.panel("bundles").html(`<div data-bundle-view="models"><div class="ps-panel-head"><div><h3>Ensembles par modèle</h3><p class="ps-muted">${psaNum(groups.filter((g) => g.model).length)} modèle(s) · ${psaNum(groups.filter((g) => !g.model).length)} ensemble(s) autonome(s) dans les filtres. Cliquez sur un entrepôt pour examiner les variantes.</p></div></div><p class="ps-muted">${note}</p>` + this.table(
      ["Famille / modèle ou ensemble", ...warehouses.map((w) => psaEsc(w.label || psaShort(w.name)))],
      page.items.map((group) => {
        const index = groups.indexOf(group), bundle = group.variants[0];
        return `<tr data-bundle-model-code="${psaEsc(group.item.item_code)}"><td class="ps-item ps-bundle-model-cell"><span class="ps-bundle-family">${psaEsc(this.bundleFamilyPath(group.item.item_group))}</span>${this.itemCell(group.item)}<span class="ps-cell-note">${group.model ? `${psaNum(group.variants.length)} variante(s) dans les filtres` : "Ensemble autonome"}</span><button type="button" class="btn btn-default btn-xs" ${group.model ? `data-bundle-model="${index}"` : `data-bundle="${bundle._index}"`}>${group.model ? "Voir les variantes" : "Voir les composants"}</button>${bundle.is_exchange ? '<span class="ps-cell-note">Échange sous réserve de reprise</span>' : ""}</td>${warehouses.map((warehouse) => {
          if (group.model) {
            const counts = this.bundleCounts(group.variants, warehouse.name);
            return `<td><button type="button" class="ps-bundle-summary" data-bundle-model="${index}" data-bundle-warehouse="${psaEsc(warehouse.name)}" aria-label="${psaEsc(`${group.item.item_code} — ${warehouse.label || warehouse.name} : ${counts.ready} réalisables, ${counts.blocked} bloquées, ${counts.check} à vérifier`)}">${this.bundleCountLabels(counts)}<span class="ps-cell-note">Examiner les variantes →</span></button></td>`;
          }
          const entry = this.bundleEntry(bundle, warehouse.name);
          if (!entry || (this.filters.status && entry.status !== this.filters.status)) return '<td class="ps-number">—</td>';
          return `<td class="ps-number"><strong>${psaNum(entry.capacity)}</strong> ${bundle.is_exchange ? "échange(s)" : "ensemble(s)"}<div>${this.bundleStatus(entry, bundle.is_exchange)}</div></td>`;
        }).join("")}</tr>`;
      }).join(""), "ps-bundle-models") + page.footer + '</div>');
  }

  bundleImpacts(bundles, warehouse) {
    const impacts = new Map();
    bundles.forEach((bundle) => {
      const missing = this.bundleMissing(this.bundleEntry(bundle, warehouse));
      missing.forEach((code) => {
        if (!impacts.has(code)) impacts.set(code, { component: (bundle.components || []).find((c) => c.item_code === code) || { item_code: code }, variants: new Set(), sole: new Set() });
        const impact = impacts.get(code);
        impact.variants.add(bundle.item_code);
        if (missing.length === 1) impact.sole.add(bundle.item_code);
      });
    });
    return [...impacts.values()].sort((a, b) => b.variants.size - a.variants.size || a.component.item_code.localeCompare(b.component.item_code, "fr"));
  }

  renderBundleModel(group, warehouses) {
    const view = this.bundleView;
    if (!warehouses.some((w) => w.name === view.warehouse)) {
      view.warehouse = (warehouses.find((w) => w.category === "Magasin") || warehouses[0] || {}).name || "";
      view.component = "";
    }
    const warehouse = warehouses.find((w) => w.name === view.warehouse);
    const variants = group.variants.filter((b) => !this.filters.status || (this.bundleEntry(b, view.warehouse) || {}).status === this.filters.status);
    const impacts = this.bundleImpacts(variants, view.warehouse);
    const selected = impacts.find((impact) => impact.component.item_code === view.component);
    if (view.component && !selected) view.component = "";
    const shown = variants.filter((b) => (view.state === "all" || this.bundleState(this.bundleEntry(b, view.warehouse)) === view.state)
      && (!view.component || this.bundleMissing(this.bundleEntry(b, view.warehouse)).includes(view.component)));
    const page = this.paginate(shown);
    const counters = this.bundleCounts(variants, view.warehouse);
    const impactRows = impacts.map((impact) => {
      const component = impact.component;
      const row = this.data.rows.find((r) => r.item_code === component.item_code && r.warehouse === view.warehouse);
      return `<tr data-bundle-component="${psaEsc(component.item_code)}"><td>${this.itemCell(component)}</td><td class="ps-number">${psaStockQty(row ? row.available_qty : 0, component.uom)}</td><td><button type="button" class="ps-commitment-link" data-bundle-impact="${psaEsc(component.item_code)}" aria-pressed="${String(view.component === component.item_code)}">${psaNum(impact.variants.size)} variante(s)</button><span class="ps-cell-note">${psaNum(impact.sole.size)} : seul composant manquant</span></td><td>${row ? `<button type="button" class="btn btn-default btn-xs" data-row="${row._index}">Stock & engagements</button>` : '<span class="ps-muted">Aucun stock disponible</span>'}</td></tr>`;
    }).join("");
    const variantRows = page.items.map((bundle) => {
      const entry = this.bundleEntry(bundle, view.warehouse);
      const state = this.bundleState(entry), missing = this.bundleMissing(entry);
      const attributes = (bundle.variant_attributes || []).filter((a) => a.value).map((a) => `<span title="${psaEsc(a.attribute)}">${psaEsc(a.value)}</span>`).join(' <span class="ps-muted">·</span> ');
      const status = state === "ready" ? psaStatus("ok", "Réalisable") : state === "blocked" ? psaStatus("rupture", "Bloquée") : psaStatus("a_verifier", "À vérifier");
      return `<tr data-bundle-variant="${psaEsc(bundle.item_code)}"><td><div class="ps-item-with-photo">${this.photo(bundle)}<div class="ps-item-text"><span class="ps-item-name">${attributes || psaEsc(bundle.item_name)}</span><span class="ps-item-code">${psaLink("Item", bundle.item_code)}</span>${bundle.image_source === "modele" ? '<span class="ps-cell-note">Photo du modèle</span>' : ""}${bundle.is_exchange ? '<span class="ps-cell-note">Échange sous réserve de reprise</span>' : ""}</div></div></td><td class="ps-number"><strong>${psaNum(state === "check" ? null : entry.capacity)}</strong><span class="ps-cell-note">${bundle.is_exchange ? "échange(s)" : "ensemble(s)"} si préparée seule</span></td><td>${status}<span class="ps-cell-note">${state === "blocked" ? `${missing.length} composant(s) insuffisant(s) : ${psaEsc(missing.join(", "))}` : state === "check" ? psaEsc((entry && entry.issues || ["Composition à vérifier"]).join(" · ")) : "Composants disponibles"}</span></td><td><button type="button" class="btn btn-default btn-xs" data-bundle="${bundle._index}">Voir les composants</button></td></tr>`;
    }).join("");
    this.panel("bundles").html(`<div data-bundle-view="detail" data-bundle-model-code="${psaEsc(group.item.item_code)}"><button type="button" class="btn btn-default btn-sm" data-bundle-back>← Tous les modèles et ensembles</button><div class="ps-bundle-detail-head"><span class="ps-bundle-family">${psaEsc(this.bundleFamilyPath(group.item.item_group))}</span>${this.itemCell(group.item)}</div><div class="ps-bundle-toolbar"><label class="ps-field">Entrepôt analysé<select class="form-control" data-bundle-detail-warehouse ${warehouses.length === 1 ? 'disabled title="Entrepôt fixé par le filtre général"' : ""}>${warehouses.map((w) => `<option value="${psaEsc(w.name)}" ${w.name === view.warehouse ? "selected" : ""}>${psaEsc(w.label || psaShort(w.name))}</option>`).join("")}</select></label><label class="ps-field">Variantes à afficher<select class="form-control" data-bundle-state>${[["all", "Toutes"], ["ready", "Réalisables"], ["blocked", "Bloquées"], ["check", "À vérifier"]].map(([key, label]) => `<option value="${key}" ${view.state === key ? "selected" : ""}>${label}</option>`).join("")}</select></label><div class="ps-bundle-overview">${this.bundleCountLabels(counters)}<span class="ps-cell-note">${psaNum(variants.length)} variante(s) dans les filtres généraux · ${psaEsc(warehouse ? warehouse.label || psaShort(warehouse.name) : "Aucun entrepôt")}</span></div></div><p class="ps-muted">Les variantes partagent des composants. Les capacités ne s’additionnent pas et restent distinctes du stock physique du modèle.${this.hallWarehouse(view.warehouse) ? " Au Hall, cette capacité est indicative ; elle ne définit pas l’assortiment à réapprovisionner." : ""}</p>${impacts.length ? `<details class="ps-bundle-impacts" ${window.matchMedia("(max-width: 700px)").matches ? "" : "open"}><summary>Composants qui bloquent les variantes · ${psaNum(impacts.length)} référence(s)</summary><p class="ps-muted">Nombre de variantes distinctes concernées, pas une quantité à acheter. « Seul composant manquant » signifie que les autres composants permettent déjà de préparer un exemplaire. Cliquez sur un nombre pour voir les variantes concernées.</p><div class="ps-bundle-impact-scroll">${this.table(["Composant", "Disponible", "Variantes bloquées", "Détail du stock"], impactRows)}</div></details>` : ""}${view.component ? `<div class="ps-bundle-selection" role="status">Variantes bloquées par <strong>${psaEsc(view.component)}</strong><button type="button" class="btn btn-default btn-xs" data-bundle-impact-clear>Effacer ce filtre</button></div>` : ""}<div class="ps-panel-head"><h3>Variantes · ${psaNum(shown.length)} affichée(s)</h3></div>${this.table(["Variante", "Quantité réalisable", "État / blocage", "Composition"], variantRows, "ps-bundle-variants")}${page.footer}</div>`);
  }

  renderPurchases() {
    const stockItems = new Map(this.data.rows.map((row) => [row.item_code, row]));
    const selectedItems = new Set(this.rows().map((row) => `${row.item_code}\u0000${row.warehouse}`));
    const purchases = this.data.purchases.filter((purchase) => this.matches({ ...purchase, item_group: (stockItems.get(purchase.item_code) || {}).item_group }, `${purchase.name} ${purchase.supplier}`)
      && (!this.filters.warehouse || purchase.warehouse === this.filters.warehouse)
      && (!this.filters.status || selectedItems.has(`${purchase.item_code}\u0000${purchase.warehouse}`)))
      .sort((a, b) => Number(Boolean(b.overdue)) - Number(Boolean(a.overdue)) || String(a.date || "9999").localeCompare(String(b.date || "9999")));
    const page = this.paginate(purchases);
    this.panel("purchases").html('<div class="ps-panel-head"><div><h3>Réceptions attendues</h3><p class="ps-muted">Quantités restant à recevoir sur les commandes fournisseurs. Une réception attendue après le besoin ne résout pas une rupture avant cette date.</p></div></div>' + this.table(
      ["Commande / fournisseur", "Article", "Destination", "Reste à recevoir", "Date attendue", "État"],
      page.items.map((purchase) => `<tr><td>${psaLink("Purchase Order", purchase.name)}<span class="ps-cell-note">${psaEsc(purchase.supplier)}</span></td><td class="ps-item">${this.itemCell(purchase)}</td><td>${psaEsc(psaShort(purchase.warehouse))}</td><td class="ps-number">${psaQty(purchase.qty, purchase.uom)}</td><td>${psaDate(purchase.date)}</td><td>${purchase.overdue ? psaStatus("critique", "En retard") : purchase.date ? psaStatus("ok", "Attendue") : psaStatus("a_regler", "Date à préciser")}</td></tr>`).join("")) + page.footer);
  }

  async renderSourcing() {
    this.part("freshness").text("Demandes envoyées depuis les caisses");
    const panel = this.panel("sourcing");
    await frappe.require(["/assets/customization_app/css/demandes_sourcing.css", "/assets/customization_app/js/demandes_sourcing.js"]);
    if (this.tab === "sourcing") customization_app.sourcing.afficher(panel, true);
  }

  async loadLocalSuppliers() {
    const state = this.localSuppliers, current = this.sequence;
    if (state.loading) return;
    state.loading = true;
    state.error = null;
    this.renderLocalSuppliers();
    try {
      const result = await frappe.call({method: PSA_SUPPLIERS_API + "catalogue", error: () => {}});
      if (!Array.isArray(result?.message?.fournisseurs)) throw new Error();
      if (current === this.sequence) state.data = result.message;
    } catch (error) {
      if (current === this.sequence) state.error = error?.status === 403 ?
        "Vos droits ne permettent pas de consulter ces achats." : "Les fournisseurs n’ont pas pu être chargés.";
    } finally {
      if (current === this.sequence) {
        state.loading = false;
        if (this.tab === "suppliers") this.renderLocalSuppliers();
      }
    }
  }

  renderLocalSuppliers() {
    const state = this.localSuppliers, results = this.part("supplier-results");
    this.part("supplier-count").empty();
    if (state.loading) { results.html('<div class="ps-state" role="status">Chargement des fournisseurs…</div>'); return; }
    if (state.error) {
      results.html(`<div class="ps-state" role="alert">${psaEsc(state.error)} <button type="button" class="btn btn-default btn-xs" data-local-retry>Réessayer</button></div>`);
      return;
    }
    if (!state.data) { this.loadLocalSuppliers(); return; }
    this.part("freshness").text(state.data.societe + " · Historique des factures d’achat");
    const normalize = value => String(value || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
    const query = normalize(this.part("supplier-search").val()).trim();
    const devise = psaEsc(state.data.devise);
    const rows = [];
    let count = 0;
    state.data.fournisseurs.forEach((s, index) => {
      const fournisseurTrouve = normalize(s.supplier_name + " " + s.name).includes(query);
      const articles = s.articles.map((a, i) => ({a, i})).filter(({a}) =>
        fournisseurTrouve || normalize(a.nom + " " + a.code).includes(query));
      if (!fournisseurTrouve && !articles.length) return;
      count++;
      const ouvert = !state.closed.has(s.name) && (state.opened.has(s.name) || !fournisseurTrouve);
      const nom = psaEsc(s.supplier_name || s.name);
      rows.push(`<tr><th scope="row"><button type="button" class="ps-supplier-toggle" data-local-supplier="${index}" aria-expanded="${ouvert}"><span aria-hidden="true">${ouvert ? "▾" : "▸"}</span> ${nom}</button>${s.disabled ? '<span class="ps-cell-note">Désactivé</span>' : ""}</th><td class="ps-number">${psaNum(s.articles.length)}</td><td class="ps-number">${psaNum(s.montant)}</td></tr>`);
      if (!ouvert) return;
      const achats = articles.map(({a, i}) => `<tr><td>${this.itemCell({...a, item_code:a.code, item_name:a.nom || a.code})}</td>
        <td class="ps-number">${psaQty(a.quantite,a.unite)}</td><td class="ps-number">${psaPrix(a.prix)}${a.prix != null && a.unite ? ` / ${psaEsc(a.unite)}` : ""}</td>
        <td>${psaDate(a.date)}${a.facture ? `<span class="ps-cell-note">${psaLink("Purchase Invoice",a.facture)}</span>` : ""}</td>
        <td><button type="button" class="btn btn-default btn-xs" data-local-history="${index}:${i}">Historique</button></td></tr>`).join("");
      rows.push(`<tr class="ps-supplier-items"><td colspan="3">${achats ? this.table(["Article","Quantité nette","Dernier prix HT (" + devise + ")","Dernier achat",""],achats) : '<div class="ps-empty">Aucun achat facturé pour ce fournisseur.</div>'}</td></tr>`);
    });
    this.part("supplier-count").text(count + " fournisseur(s) sur " + state.data.fournisseurs.length);
    results.html(this.table(["Fournisseur","Articles du fournisseur","Total fournisseur HT (" + devise + ")"], rows.join("")));
    this.bindPhotoErrors(results);
  }

  async showLocalHistory(supplier, article) {
    const devise = psaEsc(this.localSuppliers.data.devise);
    const dialog = new frappe.ui.Dialog({title:"Historique des achats", size:"large", fields:[{fieldtype:"HTML",fieldname:"achats"}]});
    const body = dialog.fields_dict.achats.$wrapper.addClass("ps-dialog");
    body.text("Chargement de l’historique…"); dialog.show();
    try {
      const result = await frappe.call({method:PSA_SUPPLIERS_API + "historique", error:() => {},
        args:{fournisseur:supplier.name, code:article.code || "", nom:article.nom || "", unite:article.unite || ""}});
      if (!Array.isArray(result?.message)) throw new Error();
      const rows = result.message.map(r => `<tr><td>${psaDate(r.date)}</td><td>${psaLink("Purchase Invoice",r.facture)}${r.avoir ? " · Avoir" : ""}</td>
        <td class="ps-number">${psaQty(r.quantite,article.unite)}</td><td class="ps-number">${psaPrix(r.prix)}</td><td class="ps-number">${psaNum(r.montant)}</td></tr>`).join("");
      body.html(`<p><strong>${psaEsc(supplier.supplier_name || supplier.name)}</strong></p>` +
        this.itemCell({...article, item_code:article.code, item_name:article.nom || article.code}) +
        this.table(["Date","Facture","Quantité","Prix unitaire HT (" + devise + ")","Montant HT (" + devise + ")"],rows));
      this.bindDialogPhotos(body);
    } catch { body.text("L’historique n’a pas pu être chargé. Rouvrez-le pour réessayer."); }
  }

  importArgs() {
    return { period_days: this.filters.period, alert_days: this.filters.alertDays, delay_days: this.imports.delay, local_lead_days: this.imports.lead === "" ? null : Number(this.imports.lead) };
  }

  async loadImports() {
    const current = ++this.imports.sequence;
    this.imports.loading = true;
    this.imports.error = null;
    this.imports.data = null;
    if (this.tab === "imports") this.renderImports();
    try {
      const result = await frappe.call({ method: PSA_IMPORT_API + "get_dashboard", args: this.importArgs(), type: "POST", error: () => {} });
      if (current !== this.imports.sequence) return;
      if (!result || result.exc || !result.message || !Array.isArray(result.message.rows)) throw new Error("Réponse d’import invalide.");
      this.imports.data = result.message;
      this.imports.data.sources = this.imports.data.sources || [];
      this.imports.data.rows.forEach((row, index) => { row._import_index = index; });
    } catch (error) {
      if (current !== this.imports.sequence) return;
      this.imports.error = error && error.status === 403 ? "Ce suivi est réservé aux utilisateurs autorisés au pilotage stock et achats." : "Les arrivages n’ont pas pu être chargés. Vous pouvez réessayer.";
    } finally {
      if (current === this.imports.sequence) {
        this.imports.loading = false;
        if (this.tab === "imports") { this.renderImports(); this.bindPhotoErrors(this.panel("imports")); }
      }
    }
  }

  importWarnings(warnings) {
    return [...new Set((warnings || []).map((warning) => typeof warning === "string" ? warning : warning.message || warning.detail || warning.title || "").filter(Boolean))];
  }

  importDecision(decision) {
    const labels = { urgent: ["Besoin local", "critique"], covered: ["Couvert", "ok"], pending: ["À confirmer", "a_regler"], late: ["Période non couverte", "critique"], outside_scope: ["Hors assortiment suivi", "a_regler"] };
    const entry = labels[decision] || ["À vérifier", "a_verifier"];
    return psaStatus(entry[1], entry[0]);
  }

  importDestination(row) {
    const destinations = row.destinations || (row.destination_pending ? [] : [{ name: row.warehouse, label: row.warehouse_label }]);
    return destinations.map((warehouse) => `<span class="ps-cell-note">${psaEsc(warehouse.label || psaShort(warehouse.name))}</span>`).join("")
      + (row.destination_pending || !destinations.length ? psaStatus("a_regler", destinations.length ? "Autres destinations à confirmer" : "Destination à confirmer") : "");
  }

  importStockBreakdown(row) {
    const positions = row.stock_by_warehouse || [];
    if (!positions.length) return "";
    return `<details class="ps-import-stock-breakdown" data-import-stock-breakdown><summary>Détail du stock par entrepôt · hors défectueux</summary><p class="ps-muted">Disponible = physique − engagé, réservations de production et sous-traitance comprises. Les soldes négatifs restent inclus dans le total.</p>${this.table(["Entrepôt", "Physique", "Engagé", "Disponible"], positions.map((position) => `<tr><td>${psaEsc(position.warehouse_label || psaShort(position.warehouse))}</td><td class="ps-number">${psaStockQty(position.qty, row.uom)}</td><td class="ps-number">${psaQty(position.reserved_qty, row.uom)}</td><td class="ps-number">${psaStockQty(position.available_qty, row.uom)}</td></tr>`).join("") + `<tr><td><strong>Total hors défectueux</strong></td><td class="ps-number"><strong>${psaStockQty(row.qty, row.uom)}</strong></td><td class="ps-number"><strong>${psaQty(row.reserved_qty, row.uom)}</strong></td><td class="ps-number"><strong>${psaStockQty(row.available_qty, row.uom)}</strong></td></tr>`)}</details>`;
  }

  renderImports() {
    const state = this.imports;
    const controls = `<div class="ps-import-controls"><label class="ps-field">Retard import simulé<select class="form-control" data-import-delay>${[0, 7, 14].map((value) => `<option value="${value}" ${state.delay === value ? "selected" : ""}>${value ? `+ ${value} jours` : "Sans retard ajouté"}</option>`).join("")}</select></label><label class="ps-field">Délai achat local (jours)<input class="form-control" type="number" min="0" max="730" step="1" data-import-lead value="${psaEsc(state.lead)}" placeholder="Inconnu" aria-describedby="ps-import-simulation-note"></label><p class="ps-muted" id="ps-import-simulation-note">Simulation non enregistrée. Vide = délai inconnu ; 0 = disponibilité immédiate. Aucun achat n’est créé.</p></div>`;
    const heading = '<div class="ps-panel-head"><div><h3>Anticiper les besoins avant les arrivages</h3><p class="ps-muted">Stock et simulation sur tous les entrepôts, hors défectueux. Une seule estimation d’achat local par article.</p></div></div>';
    if (!state.data) {
      this.panel("imports").html(heading + controls + (state.error ? `<div class="ps-state" data-import-state="error" role="alert"><p>${psaEsc(state.error)}</p><button type="button" class="btn btn-default btn-sm" data-import-retry>Réessayer</button></div>` : '<div class="ps-state" data-import-state="loading" role="status">Chargement des arrivages et des simulations…</div>'));
      if (!state.loading && !state.error) this.loadImports();
      return;
    }
    const data = state.data;
    const rows = data.rows.filter((row) => this.matches(row) && (!this.filters.warehouse || (row.destinations || []).some((warehouse) => warehouse.name === this.filters.warehouse)) && (!this.filters.status || row.status === this.filters.status));
    const priority = { urgent: 0, late: 1, pending: 2, covered: 3, outside_scope: 4 };
    rows.sort((a, b) => (priority[a.decision] ?? 5) - (priority[b.decision] ?? 5) || String(a.item_name).localeCompare(String(b.item_name), "fr"));
    const page = this.paginate(rows);
    const warnings = this.importWarnings(data.warnings);
    this.panel("imports").html(`<div data-import-state="ready">${heading}${controls}<div class="ps-panel-head"><p class="ps-muted">Arrivages actualisés le ${psaDate(data.as_of)} ${psaEsc(String(data.as_of || "").slice(11, 16))}. Le filtre entrepôt sélectionne les destinations d’import renseignées ; le stock et la simulation restent tous entrepôts, hors défectueux.</p><button type="button" class="btn btn-default btn-sm" data-import-sources>Suivi des arrivages</button></div>${warnings.length ? `<details class="ps-methods"><summary>Points à confirmer et méthode de calcul (${warnings.length})</summary><ul>${warnings.map((warning) => `<li>${psaEsc(warning)}</li>`).join("")}</ul></details>` : ""}${this.table(
      ["Article", "Destination import", "Stock actuel · total", "Import", "Achat local estimé", "Analyse"],
      page.items.map((row) => {
        const plan = row.plan || {};
        const calculated = plan.state === "calculated" && plan.local_qty != null;
        const notes = this.importWarnings(plan.warnings);
        return `<tr data-import-row="${row._import_index}"><td class="ps-item">${this.itemCell(row)}</td><td>${this.importDestination(row)}</td><td class="ps-number" data-import-stock-total><span class="ps-cell-note">Tous entrepôts · hors défectueux</span>Physique ${psaStockQty(row.qty, row.uom)}<div>Disponible <strong>${psaStockQty(row.available_qty, row.uom)}</strong></div><span class="ps-cell-note">Engagé ${psaQty(row.reserved_qty, row.uom)}</span></td><td class="ps-number">${psaQty(row.planned_import_qty, row.uom)} prévu<span class="ps-cell-note">Confirmé ${psaQty(row.confirmed_import_qty, row.uom)}</span><span class="ps-cell-note">Retenu et daté ${psaQty(row.dated_import_qty, row.uom)}</span><span class="ps-cell-note">${row.next_import_date ? `Disponible le ${psaDate(row.next_import_date)}` : "Disponibilité magasin à confirmer"}</span></td><td class="ps-number"><strong>${calculated ? psaQty(plan.local_qty, row.uom) : "—"}</strong><span class="ps-cell-note">${calculated ? `Simulation sur ${psaNum(plan.days)} jours` : "Besoin indéterminé"}</span>${plan.order_by && calculated && Number(plan.local_qty) > 0 ? `<span class="ps-cell-note">Commander avant le ${psaDate(plan.order_by)}</span>` : ""}</td><td>${this.importDecision(row.decision)}<div style="margin-top:7px"><button type="button" class="btn btn-default btn-xs" data-import-detail="${row._import_index}">Voir la simulation</button> ${this.assistantAllowed() ? `<button type="button" class="btn btn-default btn-xs" data-import-assistant="${row._import_index}">Explique cet article</button>` : ""}</div>${notes.length ? `<span class="ps-cell-note">${notes.length} point(s) à confirmer dans le détail</span>` : ""}</td></tr>`;
      }).join(""))}${page.footer}</div>`);
  }

  showImportDetail(row) {
    let closed = false;
    let pending = false;
    let currentSources = [];
    const args = { ...this.importArgs(), item_code: row.item_code, warehouse: row.warehouse || null };
    const dialog = new frappe.ui.Dialog({ title: "Import & achat local · simulation", size: "extra-large", fields: [{ fieldtype: "HTML", fieldname: "details" }], primary_action_label: "Actualiser ce détail", primary_action: () => loadDetail() });
    const container = dialog.fields_dict.details.$wrapper;
    this.bindDialogPhotos(container);
    const loadDetail = async () => {
      if (pending || closed) return;
      pending = true; dialog.get_primary_btn().prop("disabled", true);
      container.html('<div class="ps-dialog" data-import-detail-state="loading" role="status">Calcul de la projection et lecture des arrivages…</div>');
      try {
        const response = await frappe.call({ method: PSA_IMPORT_API + "get_detail", type: "POST", args, error: () => {} });
        if (closed) return;
        const data = response && response.message;
        if (!data || response.exc || !data.row || !data.plan) throw new Error("Simulation indisponible.");
        currentSources = data.sources || [];
        container.html(this.importDetailContent(data, args));
        this.bindPhotoErrors(container);
      } catch (_) {
        if (!closed) container.html('<div class="ps-dialog" data-import-detail-state="error" role="alert"><p>Le détail n’a pas pu être chargé.</p><button type="button" class="btn btn-default btn-sm" data-import-detail-retry>Réessayer</button></div>');
      } finally {
        pending = false; if (!closed) dialog.get_primary_btn().prop("disabled", false);
      }
    };
    container.on("click", "[data-import-detail-retry]", () => loadDetail());
    container.on("click", "[data-assistant-detail]", () => {
      dialog.$wrapper.one("hidden.bs.modal", () => this.assistant.open(
        { item_code: row.item_code, warehouse: row.warehouse }, "Explique-moi cette simulation et les points à vérifier."));
      dialog.hide();
    });
    container.on("click", "[data-import-config]", (event) => {
      const sourceKey = $(event.currentTarget).attr("data-import-config");
      const source = currentSources.find((entry) => entry.source_key === sourceKey);
      if (!source) return;
      dialog.$wrapper.one("hidden.bs.modal", () => this.configureImportSource(source)); dialog.hide();
    });
    container.on("click", "a:not([data-photo])", () => dialog.hide());
    dialog.$wrapper.one("hide.bs.modal", () => { closed = true; });
    dialog.show(); loadDetail();
  }

  importDetailContent(data, args) {
    const row = data.row;
    const plan = data.plan;
    const calculated = plan.state === "calculated" && plan.local_qty != null;
    const warnings = this.importWarnings([...(data.warnings || []), ...(plan.warnings || [])]);
    const metrics = [["Disponible total hors défectueux", psaStockQty(row.available_qty, row.uom)], ["Achat local estimé", calculated ? psaQty(plan.local_qty, row.uom) : "—"], ["Après import, avec achat local", calculated ? psaStockQty(plan.after_import_qty, row.uom) : "—"]];
    const receipts = data.receipts || [];
    const effects = data.variant_effects || [];
    return `<div class="ps-dialog ps-import-detail" data-import-detail-state="ready"><div class="ps-item-with-photo">${this.photo(row, true)}<div class="ps-item-text"><p><strong>${psaEsc(row.item_name || row.item_code)}</strong><br>${psaLink("Item", row.item_code)} · Tous entrepôts · hors défectueux</p><p>Destination import : ${this.importDestination(row)}</p>${row.image_source === "modele" ? `<p class="ps-muted">Photo du modèle ${psaEsc(row.image_source_item || "associé")}.</p>` : ""}<p>${this.importDecision(row.decision)}</p>${this.assistantAllowed() ? `<button type="button" class="btn btn-default btn-sm" data-assistant-detail>Explique cette simulation</button>` : ""}</div></div><p class="ps-muted">Historique ${psaNum(args.period_days)} jours · retard import simulé ${psaNum(args.delay_days)} jours · délai local ${args.local_lead_days == null ? "inconnu" : `${psaNum(args.local_lead_days)} jour(s)`}. Simulation non enregistrée.</p><div class="ps-detail-metrics">${metrics.map(([label, value]) => `<div class="ps-detail-metric"><span class="ps-muted">${label}</span><strong>${value}</strong></div>`).join("")}</div>
      ${calculated ? `<p>Premier passage sous le seuil : <strong>${plan.first_shortage_date ? psaDate(plan.first_shortage_date) : "aucun sur l’horizon"}</strong> · premier manque projeté : <strong>${plan.first_stockout_date ? psaDate(plan.first_stockout_date) : "aucune sur l’horizon"}</strong>.</p><p>${Number(plan.local_qty) > 0 ? (args.local_lead_days == null ? "Délai local inconnu : dates d’achat et d’arrivée à renseigner. " : `Achat local à commander avant le <strong>${psaDate(plan.order_by)}</strong> ; disponibilité locale estimée le <strong>${psaDate(plan.local_arrival_date)}</strong>. `) : ""}${args.local_lead_days == null ? "Période non couverte à préciser avec le délai local." : plan.uncovered_days != null ? `${psaNum(plan.uncovered_days)} jour(s) non couvert(s).` : ""}</p>` : '<p class="ps-commitment-notice">Le besoin d’achat local ne peut pas encore être déterminé. Confirmez les dates, destinations et paramètres indiqués ci-dessous.</p>'}
      ${warnings.length ? `<div class="ps-import-warning-list"><ul>${warnings.map((warning) => `<li>${psaEsc(warning)}</li>`).join("")}</ul></div>` : ""}
      ${row.internal_action && row.internal_action.kind !== "none" ? `<div class="ps-commitment-notice"><strong>Solution interne à examiner : ${psaEsc(row.internal_action.label || "transfert / transformation")}</strong><p>${psaEsc(row.internal_action.detail || "")}${row.internal_action.qty != null ? ` · ${psaQty(row.internal_action.qty, row.uom)}` : ""}</p><span>Cette proposition n’est pas déduite de la simulation tant qu’elle n’est pas réalisée.</span></div>` : ""}
      ${this.importStockBreakdown(row)}<p class="ps-muted">Stock, engagements, consommation et seuils cumulés hors défectueux. Le stock des différents entrepôts est considéré mobilisable ; son acheminement reste à organiser si nécessaire.</p><h4>Projection du disponible total</h4>${this.importCurve(plan, row.uom, args.local_lead_days)}
      <h4>Sources d’import de cet article</h4>${this.importSourceTable(data.sources || [], Boolean(this.imports.data && this.imports.data.can_manage))}
      <h4>Arrivages et commandes déjà pris en compte</h4><p class="ps-muted">Une source liée à une commande fournisseur ne doit être comptée qu’une fois. Une date absente ou dépassée est à reconfirmer. Les dates ci-dessous sont celles du suivi, avant le retard import simulé de ${psaNum(args.delay_days)} jour(s).</p>${this.table(["Origine", "Quantité restante", "Disponibilité magasin", "Nature"], receipts.map((receipt) => `<tr><td>${receipt.name ? psaLink("Purchase Order", receipt.name) : psaEsc(receipt.source_list || "Arrivage import")}${receipt.container_no ? `<span class="ps-cell-note">Conteneur ${psaEsc(receipt.container_no)}</span>` : ""}</td><td class="ps-number">${psaQty(receipt.qty, row.uom)}</td><td>${psaDate(receipt.date)}${!receipt.date || String(receipt.date).slice(0, 10) < frappe.datetime.get_today() ? `<div>${psaStatus("a_anticiper", "À reconfirmer")}</div>` : ""}${receipt.warning ? `<p class="ps-muted">${psaEsc(receipt.warning)}</p>` : ""}</td><td>${receipt.kind === "import" ? "Import" : "Commande fournisseur"}</td></tr>`).join(""))}
      ${effects.length ? `<h4>Effet potentiel sur les variantes</h4><p class="ps-muted">Capacités isolées avec les composants de tous les entrepôts hors défectueux, à réunir si nécessaire. Chaque variante est considérée seule ; les capacités ne s’additionnent pas.</p>${this.table(["Variante", "Modèle", "Sans achat local", "Avec achat local"], effects.map((variant) => `<tr><td>${psaLink("Item", variant.item_code, variant.item_name || variant.item_code)}</td><td>${psaEsc(variant.variant_of || "Ensemble autonome")}</td><td class="ps-number">${psaNum(variant.before_capacity)}</td><td class="ps-number">${psaNum(variant.after_capacity)}</td></tr>`).join(""))}` : ""}</div>`;
  }

  importCurve(plan, uom, localLead) {
    const curve = plan.curve || [];
    const valid = plan.state === "calculated" && curve.length && curve.every((point) => point.date && [point.without_local, point.with_local, point.safety].every((value) => value != null && Number.isFinite(Number(value))));
    if (!valid) return '<div class="ps-import-no-curve" data-import-curve="indeterminate">Projection indisponible tant que les paramètres nécessaires ne sont pas confirmés.</div>';
    const width = 720, height = 260, left = 58, right = 20, top = 20, bottom = 42;
    const values = curve.flatMap((point) => [Number(point.without_local), Number(point.with_local), Number(point.safety), Number(point.before_receipts ?? point.without_local), Number(point.before_receipts_with_local ?? point.with_local)]);
    const minimum = Math.min(0, ...values), maximum = Math.max(0, ...values);
    const padding = Math.max((maximum - minimum) * 0.08, 1);
    const low = minimum - padding, high = maximum + padding;
    const x = (index) => left + index / Math.max(curve.length - 1, 1) * (width - left - right);
    const y = (value) => top + (high - Number(value)) / (high - low) * (height - top - bottom);
    const points = (key, beforeKey) => curve.flatMap((point, index) => [beforeKey && point[beforeKey] != null ? `${x(index).toFixed(2)},${y(point[beforeKey]).toFixed(2)}` : "", `${x(index).toFixed(2)},${y(point[key]).toFixed(2)}`].filter(Boolean)).join(" ");
    const labels = [...new Set([0, Math.floor((curve.length - 1) / 2), curve.length - 1])];
    const ticks = [...new Set([minimum, 0, maximum])];
    return `<div class="ps-import-chart" data-import-curve="calculated"><div class="ps-import-chart-legend"><span><i class="ps-import-line-without"></i>Sans achat local</span><span><i class="ps-import-line-with"></i>Avec achat local${localLead == null ? " · disponibilité immédiate supposée" : ""}</span><span><i class="ps-import-line-safety"></i>Seuil de sécurité</span></div><svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${psaEsc(`Projection du stock disponible en ${uom}, avec et sans achat local, du ${curve[0].date} au ${curve[curve.length - 1].date}. Les valeurs sont disponibles dans le tableau sous le graphique.`)}"><title>Projection du disponible avec et sans achat local</title>${ticks.map((value) => `<line class="ps-import-grid" x1="${left}" x2="${width - right}" y1="${y(value)}" y2="${y(value)}"/><text x="${left - 7}" y="${y(value) + 4}" text-anchor="end">${psaNum(value)}</text>`).join("")}${labels.map((index) => `<text x="${x(index)}" y="${height - 12}" text-anchor="${index === 0 ? "start" : index === curve.length - 1 ? "end" : "middle"}">${psaDate(curve[index].date)}</text>`).join("")}<polyline class="ps-import-line-safety" points="${points("safety")}"/><polyline class="ps-import-line-without" points="${points("without_local", "before_receipts")}"/><polyline class="ps-import-line-with" points="${points("with_local", "before_receipts_with_local")}"/>${curve.map((point, index) => Number(point.imports) > 0 || Number(point.other_receipts) > 0 ? `<g><line class="ps-import-receipt" x1="${x(index)}" x2="${x(index)}" y1="${top}" y2="${height - bottom}"/><circle class="ps-import-arrival-dot" cx="${x(index)}" cy="${y(point.with_local)}" r="4"><title>${psaDate(point.date)} · import ${psaQty(point.imports, uom)} · autres réceptions ${psaQty(point.other_receipts, uom)}</title></circle></g>` : "").join("")}</svg><p class="ps-muted">Les repères verticaux indiquent les réceptions retenues ; les courbes montrent aussi le creux juste avant chaque réception. Quantités en ${psaEsc(uom)} ; une projection négative représente un manque.</p></div><details class="ps-import-curve-values"><summary>Lire les valeurs et dates de la projection</summary>${this.table(["Date", "Avant réceptions, sans local", "Après réceptions, sans local", "Avant réceptions, avec local", "Après réceptions, avec local", "Import", "Autres réceptions", "Sécurité"], curve.map((point) => `<tr><td>${psaDate(point.date)}</td><td class="ps-number">${psaStockQty(point.before_receipts, uom)}</td><td class="ps-number">${psaStockQty(point.without_local, uom)}</td><td class="ps-number">${psaStockQty(point.before_receipts_with_local, uom)}</td><td class="ps-number">${psaStockQty(point.with_local, uom)}</td><td class="ps-number">${psaQty(point.imports, uom)}</td><td class="ps-number">${psaQty(point.other_receipts, uom)}</td><td class="ps-number">${psaQty(point.safety, uom)}</td></tr>`).join(""))}</details>`;
  }

  importSourceTable(sources, canManage) {
    return this.table(["Arrivage / article", "Quantités", "Départ prévu", "Disponibilité magasin", "Suivi"], sources.map((source) => {
      const issues = this.importWarnings([...(source.issues || []), ...(source.blocking_issues || [])]);
      return `<tr><td><strong>${psaEsc(source.source_list)}</strong><span class="ps-cell-note">${source.container_no ? `Conteneur ${psaEsc(source.container_no)}` : "Non réparti dans un conteneur"}</span><div>${source.item_code ? psaLink("Item", source.item_code, source.item_name || source.item_code) : psaEsc(source.item_name || "Article à rapprocher")}</div><span class="ps-cell-note">${psaEsc(source.item_code)}</span></td><td class="ps-number">Prévu ${psaQty(source.planned_qty, source.uom)}<span class="ps-cell-note">Confirmé ${psaQty(source.confirmed_qty, source.uom)}</span><span class="ps-cell-note">Réceptionné au suivi ${psaQty(source.received_qty, source.uom)}</span><span class="ps-cell-note">Reste ${psaQty(source.remaining_qty, source.uom)}</span></td><td>${psaDate(source.departure_date)}<span class="ps-cell-note">Date de départ, pas d’arrivée</span></td><td>${source.available_date ? psaDate(source.available_date) : psaStatus("a_regler", "À confirmer")}<span class="ps-cell-note">${source.warehouse ? psaEsc(psaShort(source.warehouse)) : "Destination à confirmer"}</span></td><td>${psaStatus("a_regler", source.status || "À confirmer")}${source.purchase_order ? `<span class="ps-cell-note">${psaLink("Purchase Order", source.purchase_order)}</span>` : ""}${issues.length ? `<ul class="ps-source-issues">${issues.map((issue) => `<li>${psaEsc(issue)}</li>`).join("")}</ul>` : ""}${canManage ? `<button type="button" class="btn btn-default btn-xs" data-import-config="${psaEsc(source.source_key)}">${source.container_no ? "Ajuster cet article" : source.tracking_name ? "Modifier le suivi" : "Configurer"}</button>` : ""}</td></tr>`;
    }).join(""));
  }

  importContainerSummary(sources, container) {
    const dateRange = (values) => {
      const dates = [...new Set(values.filter(Boolean).map((value) => String(value).slice(0, 10)))].sort();
      if (!dates.length) return "À confirmer";
      const label = dates.length === 1 ? psaDate(dates[0]) : `${psaDate(dates[0])} → ${psaDate(dates[dates.length - 1])}`;
      const missing = values.filter((value) => !value).length;
      return label + (missing ? ` · ${psaNum(missing)} lot(s) sans date` : "");
    };
    const itemCount = new Set(sources.map((source) => source.item_code).filter(Boolean)).size;
    const tracked = sources.filter((source) => source.tracking_name || source.container_tracking_name).length;
    const states = new Map();
    sources.forEach((source) => {
      const status = source.status || "À confirmer";
      states.set(status, (states.get(status) || 0) + 1);
    });
    const active = sources.filter((source) => source.status !== "Annulé");
    const warehouses = [...new Set(active.map((source) => source.warehouse).filter(Boolean))];
    const missingWarehouse = active.filter((source) => !source.warehouse).length;
    const destination = warehouses.length ? warehouses.map((warehouse) => psaEsc(psaShort(warehouse))).join(", ") + (missingWarehouse ? ` · ${psaNum(missingWarehouse)} lot(s) à confirmer` : "") : "À confirmer";
    const departure = container.departure_date ? psaDate(container.departure_date) : dateRange(sources.map((source) => source.departure_date));
    return `<span class="ps-import-container-heading"><strong>${container.no ? `Conteneur ${psaEsc(container.no)}` : "Non réparti"}</strong><span class="ps-muted">${psaNum(itemCount)} articles · ${psaNum(sources.length)} lots</span></span><span class="ps-import-container-facts"><span><span class="ps-muted">Départ prévu</span><span>${departure}</span></span>${container.arrival_date ? `<span><span class="ps-muted">Arrivée prévue au port</span><span>${psaDate(container.arrival_date)}</span></span>` : ""}<span><span class="ps-muted">Disponibilité magasin</span><span>${active.length ? dateRange(active.map((source) => source.available_date)) : container.available_date ? psaDate(container.available_date) : "—"}</span></span><span><span class="ps-muted">Destination</span><span>${active.length ? destination : "—"}</span></span></span><span class="ps-import-container-tracking"><span class="ps-muted">Suivi renseigné : ${psaNum(tracked)} / ${psaNum(sources.length)} lots</span><span class="ps-import-statuses">${Array.from(states, ([status, count]) => psaStatus(status === "Réceptionné" ? "ok" : "a_regler", `${status} : ${psaNum(count)}`)).join("")}</span></span>`;
  }

  importListCard(list, sources, canManage) {
    const groups = new Map((list.containers || []).map((container) => [Number(container.no), { ...container, sources: [] }]));
    sources.forEach((source) => {
      const no = Number(source.container_no || 0);
      if (!groups.has(no)) groups.set(no, { no, sources: [] });
      groups.get(no).sources.push(source);
    });
    const sorted = Array.from(groups.values()).sort((a, b) => (a.no === 0) - (b.no === 0) || a.no - b.no);
    const name = list.source_list || list.name;
    const sourceLabel = list.can_open_source ? psaLink("Liste Commande Import", name) : psaEsc(name);
    const lots = list.allocation_count ?? sources.length;
    const tracked = list.tracked_count ?? sources.filter((source) => source.tracking_name).length;
    const metrics = [
      list.container_count == null ? "Nombre de conteneurs à vérifier" : `${psaNum(list.container_count)} conteneurs planifiés`,
      `${psaNum(list.item_count ?? new Set(sources.map((source) => source.item_code).filter(Boolean)).size)} articles`,
      `${psaNum(list.source_line_count ?? new Set(sources.map((source) => source.source_line).filter(Boolean)).size)} lignes LCI`,
      `${psaNum(lots)} lots`
    ];
    return `<section class="ps-import-list-card" data-import-list="${psaEsc(name)}"><div class="ps-import-list-summary" data-import-list-summary><div class="ps-import-list-heading"><div><span class="ps-muted">Fournisseur</span><h4>${psaEsc(list.supplier_name || list.supplier || "Fournisseur non renseigné")}</h4><p class="ps-muted"><strong>${sourceLabel}</strong> · Date de la liste : ${psaDate(list.date)}</p></div><span class="ps-muted">État de la liste : ${psaEsc(list.status || "À vérifier")}</span></div><div class="ps-import-list-metrics">${metrics.map((metric) => `<span>${metric}</span>`).join("")}</div><div class="ps-import-list-tracking"><span>Suivi renseigné : <strong>${psaNum(tracked)} / ${psaNum(lots)} lots</strong></span>${list.unallocated_line_count ? `<span>${psaStatus("a_verifier", `${psaNum(list.unallocated_line_count)} ligne(s) avec un reste non réparti`)}</span>` : ""}</div><p class="ps-muted ps-import-count-note">Une ligne LCI peut être répartie en plusieurs lots, dans différents conteneurs.</p></div><div class="ps-import-containers">${sorted.length ? sorted.map((group) => this.importContainerCard(name, group, canManage)).join("") : '<p class="ps-muted">Aucun conteneur ni article à suivre dans cette liste.</p>'}</div></section>`;
  }

  importContainerCard(sourceList, group, canManage) {
    const tracked = group.tracking_name || group.sources.some((source) => source.container_tracking_name);
    const excluded = group.included_in_analysis === false || group.included_in_analysis === 0;
    return `<div class="ps-import-container-card"><details class="ps-import-source-group" data-import-container="${psaEsc(group.no)}"><summary>${this.importContainerSummary(group.sources, group)}</summary>${group.sources.length ? this.importSourceTable(group.sources, canManage) : '<p class="ps-muted">Aucun article réparti dans ce conteneur.</p>'}</details>${group.no ? `<div class="ps-import-container-actions">${canManage ? `<button type="button" class="btn btn-primary btn-sm" data-import-container-config data-source-list="${psaEsc(sourceList)}" data-container-no="${psaEsc(group.no)}">${tracked ? "Modifier l’arrivée du conteneur" : "Confirmer l’arrivée du conteneur"}</button><span class="ps-muted">Une saisie pour tous les articles du conteneur.</span>` : ""}${this.assistantAllowed() ? `<button type="button" class="btn btn-default btn-sm" data-assistant-container data-source-list="${psaEsc(sourceList)}" data-container-no="${psaEsc(group.no)}">Aide sur ce conteneur</button>` : ""}${excluded ? psaStatus("a_regler", "Exclu de l’analyse") : ""}${group.requires_revalidation ? psaStatus("a_verifier", "Arrivage à reconfirmer") : ""}</div>` : ""}</div>`;
  }

  showImportSources() {
    const data = this.imports.data;
    if (!data) return;
    const lists = new Map((data.lists || []).map((list) => [list.source_list || list.name, { ...list, sources: [] }]));
    for (const source of data.sources || []) {
      if (!lists.has(source.source_list)) lists.set(source.source_list, { source_list: source.source_list, sources: [] });
      lists.get(source.source_list).sources.push(source);
    }
    const dialog = new frappe.ui.Dialog({ title: "Suivi des arrivages", size: "extra-large", fields: [{ fieldtype: "HTML", fieldname: "sources" }] });
    const container = dialog.fields_dict.sources.$wrapper;
    container.html(`<div class="ps-dialog ps-import-sources" data-import-sources-state="ready"><p class="ps-muted">Chaque liste regroupe ses conteneurs. Départ prévu et disponibilité au magasin sont deux dates distinctes. Les réceptions déclarées ici ne modifient pas le stock.</p>${!data.can_manage ? '<p class="ps-muted">Consultation du suivi. La modification est réservée au responsable autorisé.</p>' : ""}${lists.size ? Array.from(lists.values()).map((list) => this.importListCard(list, list.sources, Boolean(data.can_manage))).join("") : '<p class="ps-muted">Aucun arrivage à suivre.</p>'}</div>`);
    container.on("click", "[data-import-config]", (event) => {
      const source = data.sources.find((entry) => entry.source_key === $(event.currentTarget).attr("data-import-config"));
      if (!source || !data.can_manage) return;
      dialog.$wrapper.one("hidden.bs.modal", () => this.configureImportSource(source)); dialog.hide();
    });
    container.on("click", "[data-import-container-config]", async (event) => {
      if (!data.can_manage) return;
      const button = $(event.currentTarget);
      button.prop("disabled", true);
      try {
        const response = await frappe.call({ method: PSA_IMPORT_CONTAINERS_API + "get_import_container", type: "POST", args: { source_list: button.attr("data-source-list"), container_no: Number(button.attr("data-container-no")) } });
        if (!response || response.exc || !response.message) return;
        dialog.$wrapper.one("hidden.bs.modal", () => this.configureImportContainer(response.message)); dialog.hide();
      } catch (_) {
        // Le message de validation ou d'accès est affiché par Frappe.
      } finally {
        button.prop("disabled", false);
      }
    });
    container.on("click", "[data-assistant-container]", (event) => {
      const button = $(event.currentTarget);
      const selection = { source_list: button.attr("data-source-list"), container_no: Number(button.attr("data-container-no")) };
      dialog.$wrapper.one("hidden.bs.modal", () => this.assistant.open(selection, "Explique-moi le suivi de ce conteneur et les prochaines étapes."));
      dialog.hide();
    });
    container.on("click", "a", () => dialog.hide());
    dialog.show();
  }

  configureImportContainer(container) {
    if (!this.imports.data || !this.imports.data.can_manage) return;
    const counts = container.counts || {};
    const blocked = container.blocked || [];
    const warehouses = (this.imports.data.warehouses || this.data.warehouses || []).map((warehouse) => typeof warehouse === "string" ? warehouse : warehouse.name);
    let saving = false, closed = false;
    const dialog = new frappe.ui.Dialog({
      title: `Arrivée du conteneur ${container.container_no}`, size: "large",
      fields: [
        { fieldtype: "HTML", fieldname: "container_info", options: `<div class="ps-dialog" data-import-container-dialog><p><strong>${psaEsc(container.source_list)} · Conteneur ${psaEsc(container.container_no)}</strong><br>${psaNum(counts.total)} lots · départ prévu : ${psaDate(container.departure_date)}</p><p>Une date, une destination et un état communs à <strong>tout le conteneur</strong>, y compris les articles déjà suivis.</p><p class="ps-muted">Les quantités déjà confirmées et réceptionnées sont conservées. Pour les nouvelles lignes, la confirmation reprend la quantité prévue de chaque article.</p>${counts.completed ? `<p class="ps-muted">${psaNum(counts.completed)} lot(s) déjà réceptionné(s) ou annulé(s) conservent leur état.</p>` : ""}${container.requires_revalidation ? '<p class="ps-commitment-notice">Le contenu, les suivis article ou la date prévue nécessitent une vérification. Vérifiez ce conteneur avant de confirmer à nouveau.</p>' : ""}${blocked.length ? `<details class="ps-import-container-blocked"><summary>${psaNum(counts.blocked ?? blocked.length)} lot(s) à vérifier pour le calcul du stock</summary><p class="ps-muted">Ils reçoivent les informations d’arrivée du conteneur. Leur stock futur reste exclu tant que leur article, composition ou unité nécessite une vérification.</p><ul>${blocked.map((line) => `<li><strong>${psaEsc(line.item_code || line.item_name || "Article à identifier")}</strong> · ${psaEsc((line.issues || line.blocking_issues || []).join(" · "))}</li>`).join("")}</ul></details>` : ""}</div>` },
        { fieldtype: "Link", fieldname: "warehouse", label: "Destination du conteneur", options: "Warehouse", default: container.warehouse || "", get_query: () => ({ filters: { name: ["in", warehouses], is_group: 0 } }) },
        { fieldtype: "Select", fieldname: "status", label: "État du conteneur", options: ["À confirmer", "Confirmé", "Expédié", "En douane"], default: container.tracking_name ? container.status : "Confirmé", reqd: 1 },
        { fieldtype: "Date", fieldname: "arrival_date", label: "Arrivée prévue au port", default: container.arrival_date || "", description: "Facultatif : date estimée annoncée par le transporteur." },
        { fieldtype: "Date", fieldname: "available_date", label: "Disponible au magasin le", default: container.available_date || "", description: "Date prévue après douane et acheminement. C’est cette date qui est utilisée pour anticiper le stock." },
        { fieldtype: "Check", fieldname: "included_in_analysis", label: "Inclure ce conteneur dans l’analyse", default: container.included_in_analysis === false || container.included_in_analysis === 0 ? 0 : 1, description: "Décochez pour le retirer du calcul tout en conservant son suivi et ses dates." },
        { fieldtype: "HTML", fieldname: "container_notice", options: '<p class="text-muted small">Cette confirmation concerne l’arrivage prévu. L’entrée réelle en stock se fait à la réception dans l’ERP.</p>' }
      ],
      primary_action_label: "Enregistrer pour tout le conteneur",
      primary_action: async () => {
        if (saving) return;
        const values = dialog.get_values();
        if (!values) return;
        if (values.included_in_analysis && ["Confirmé", "Expédié", "En douane"].includes(values.status) && (!values.warehouse || !values.available_date)) {
          frappe.msgprint("Renseignez la destination et la date de disponibilité au magasin pour confirmer le conteneur."); return;
        }
        if (values.arrival_date && container.departure_date && values.arrival_date < container.departure_date) {
          frappe.msgprint("L’arrivée prévue ne peut pas précéder le départ du conteneur."); return;
        }
        if (values.available_date && ((container.departure_date && values.available_date < container.departure_date) || (values.arrival_date && values.available_date < values.arrival_date))) {
          frappe.msgprint("La disponibilité au magasin doit être après le départ et l’arrivée prévue au port."); return;
        }
        saving = true; dialog.get_primary_btn().prop("disabled", true);
        try {
          const payload = { source_list: container.source_list, container_no: container.container_no, source_version: container.source_version, modified: container.modified || null,
            warehouse: values.warehouse || null, status: values.status, arrival_date: values.arrival_date || null, available_date: values.available_date || null, included_in_analysis: Boolean(values.included_in_analysis) };
          const response = await frappe.call({ method: PSA_IMPORT_CONTAINERS_API + "save_import_container", type: "POST", args: { values: JSON.stringify(payload) } });
          if (!response || response.exc || !response.message) return;
          dialog.$wrapper.one("hidden.bs.modal", () => this.load()); dialog.hide();
          frappe.show_alert({ message: `Arrivée du conteneur ${container.container_no} enregistrée pour tous ses articles`, indicator: "green" });
        } catch (_) {
          // Conserver le formulaire : Frappe affiche la cause du refus.
        } finally {
          saving = false; if (!closed) dialog.get_primary_btn().prop("disabled", false);
        }
      }
    });
    dialog.$wrapper.one("hide.bs.modal", () => { closed = true; });
    dialog.show();
  }

  configureImportSource(source) {
    const data = this.imports.data;
    if (!data || !data.can_manage) return;
    const warehouses = (data.warehouses || this.data.warehouses || []).map((warehouse) => typeof warehouse === "string" ? warehouse : warehouse.name);
    const candidates = (data.sources || []).filter((entry) => entry.source_list === source.source_list && String(entry.container_no || 0) === String(source.container_no || 0) && entry.plannable && Number(entry.planned_qty) > 0 && !entry.tracking_name);
    const batchAllowed = !source.tracking_name && !source.container_tracking_name && Boolean(source.plannable) && Number(source.planned_qty) > 0 && Boolean(source.container_no) && candidates.length > 1;
    const issues = this.importWarnings([...(source.issues || []), ...(source.blocking_issues || [])]);
    let saving = false, choicesLoading = false, closed = false, choiceSequence = 0, dialog;
    let orderChoices = [];
    const updatePrimary = () => dialog.get_primary_btn().prop("disabled", saving || choicesLoading);
    const fetchOrderLines = async () => {
      if (!dialog || closed) return;
      const current = ++choiceSequence;
      const order = dialog.get_value("purchase_order");
      const warehouse = dialog.get_value("warehouse");
      const selected = dialog.get_value("purchase_order_item");
      orderChoices = [];
      dialog.set_df_property("purchase_order_item", "options", [""]);
      dialog.set_value("purchase_order_item", "");
      dialog.fields_dict.order_lines.$wrapper.empty();
      if (!order || !warehouse || dialog.get_value("apply_container")) { choicesLoading = false; updatePrimary(); return; }
      choicesLoading = true; updatePrimary();
      dialog.fields_dict.order_lines.$wrapper.html('<p class="text-muted small" role="status">Lecture des lignes de commande correspondantes…</p>');
      try {
        const result = await frappe.call({ method: PSA_IMPORT_SOURCES_API + "get_purchase_order_lines", type: "POST", args: { purchase_order: order, item_code: source.item_code, warehouse }, error: () => {} });
        if (closed || current !== choiceSequence) return;
        if (!result || result.exc || !result.message || !Array.isArray(result.message.lines)) throw new Error("Lignes indisponibles.");
        orderChoices = result.message.lines;
        dialog.set_df_property("purchase_order_item", "options", [{ label: "Choisir une ligne", value: "" }, ...orderChoices.map((line) => ({ label: psaEsc(`${line.name} · reste ${psaNum(line.remaining_qty)} ${line.uom || source.uom} · ${line.date || "date à confirmer"}`), value: line.name }))]);
        const previous = selected || (order === source.purchase_order && warehouse === source.warehouse ? source.purchase_order_item : "");
        if (previous && orderChoices.some((line) => line.name === previous)) dialog.set_value("purchase_order_item", previous);
        dialog.fields_dict.order_lines.$wrapper.html(`<p class="text-muted small">${orderChoices.length ? "Choisir la ligne exacte pour éviter de compter deux fois la même arrivée." : "Aucune ligne ouverte pour cet article et cet entrepôt. Vérifiez la commande ou retirez la liaison."}</p>`);
      } catch (_) {
        if (!closed && current === choiceSequence) dialog.fields_dict.order_lines.$wrapper.html('<p class="text-danger small" role="alert">Impossible de charger les lignes. Changez ou resélectionnez la commande pour réessayer.</p>');
      } finally {
        if (!closed && current === choiceSequence) { choicesLoading = false; updatePrimary(); }
      }
    };
    dialog = new frappe.ui.Dialog({
      title: source.tracking_name ? "Modifier le suivi d’import" : "Configurer un arrivage", size: "large",
      fields: [
        { fieldtype: "HTML", fieldname: "source", options: `<div class="ps-dialog" data-import-config-dialog><p><strong>${psaEsc(source.source_list)}</strong> · ${source.container_no ? `Conteneur ${psaEsc(source.container_no)}` : "Non réparti"}<br>${psaEsc(source.item_code)} · ${psaEsc(source.item_name)}</p><p class="ps-muted">Prévu : ${psaQty(source.planned_qty, source.uom)}. Départ prévu : ${psaDate(source.departure_date)}. Les quantités ci-dessous sont en ${psaEsc(source.uom)}.</p>${issues.length ? `<ul class="ps-source-issues">${issues.map((issue) => `<li>${psaEsc(issue)}</li>`).join("")}</ul>` : ""}</div>` },
        { fieldtype: "Link", fieldname: "warehouse", label: "Entrepôt de destination", options: "Warehouse", default: source.warehouse || "", get_query: () => ({ filters: { name: ["in", warehouses], is_group: 0 } }), onchange: () => fetchOrderLines() },
        { fieldtype: "Select", fieldname: "status", label: "État logistique", options: ["À confirmer", "Confirmé", "Expédié", "En douane", "Réceptionné", "Annulé"], default: source.status || "À confirmer", reqd: 1 },
        { fieldtype: "Date", fieldname: "available_date", label: "Date de disponibilité en magasin", default: source.available_date || "", description: "Date à laquelle l’article sera utilisable dans cet entrepôt. Elle est distincte du départ du conteneur." },
        { fieldtype: "Check", fieldname: "apply_container", label: "Appliquer à toutes les lignes planifiables de ce conteneur", hidden: !batchAllowed, default: 0, description: `${candidates.length} ligne(s) nouvelles : même destination, date et état. Chaque ligne reprend sa propre quantité prévue ; les suivis déjà configurés restent inchangés.`, onchange: () => {
          if (!dialog) return;
          const batch = Boolean(dialog.get_value("apply_container"));
          for (const field of ["confirmed_qty", "received_qty", "purchase_order", "purchase_order_item", "order_lines"]) dialog.set_df_property(field, "hidden", batch);
          fetchOrderLines();
        } },
        { fieldtype: "Section Break", label: "Quantités suivies" },
        { fieldtype: "Float", fieldname: "confirmed_qty", label: "Quantité confirmée", default: source.tracking_name ? source.confirmed_qty : source.planned_qty, reqd: 1, description: "Vérifier la quantité prévue proposée avant confirmation." },
        { fieldtype: "Float", fieldname: "received_qty", label: "Quantité réceptionnée au suivi logistique", default: source.received_qty || 0, reqd: 1, description: "Ce nombre ne crée pas de réception de stock et ne modifie pas le stock physique." },
        { fieldtype: "Section Break", label: "Commande fournisseur existante (facultatif)" },
        { fieldtype: "Link", fieldname: "purchase_order", label: "Commande fournisseur", options: "Purchase Order", default: source.purchase_order || "", get_query: () => ({ filters: { docstatus: 1 } }), onchange: () => fetchOrderLines() },
        { fieldtype: "Select", fieldname: "purchase_order_item", label: "Ligne correspondant à cet article et cet entrepôt", options: [""], description: "Lier une commande existante permet de rapprocher l’import et la réception attendue sans double comptage." },
        { fieldtype: "HTML", fieldname: "order_lines" },
        { fieldtype: "HTML", fieldname: "notice", options: '<p class="text-muted small">L’enregistrement met à jour le suivi logistique uniquement. Il ne crée ni commande, ni réception, ni mouvement de stock.</p>' }
      ],
      primary_action_label: "Enregistrer le suivi",
      primary_action: async () => {
        if (saving || choicesLoading) return;
        const values = dialog.get_values();
        if (!values) return;
        const batch = Boolean(values.apply_container && batchAllowed);
        if (batch && values.status === "Réceptionné") { frappe.msgprint("La réception complète se renseigne ligne par ligne. Décochez l’application au conteneur et indiquez la quantité réceptionnée pour cet article."); return; }
        const requireDestination = ["Confirmé", "Expédié", "En douane", "Réceptionné"].includes(values.status);
        if (requireDestination && (!values.warehouse || !values.available_date)) { frappe.msgprint("Renseigner la destination et la disponibilité en magasin pour confirmer cet arrivage."); return; }
        const confirmed = Number(values.confirmed_qty), received = Number(values.received_qty || 0);
        if (!batch && (!Number.isFinite(confirmed) || !Number.isFinite(received) || confirmed < 0 || received < 0 || received > confirmed)) { frappe.msgprint("Les quantités doivent être positives ou nulles, et la quantité réceptionnée ne peut pas dépasser la quantité confirmée."); return; }
        if (!batch && values.purchase_order && (!values.purchase_order_item || !orderChoices.some((line) => line.name === values.purchase_order_item))) { frappe.msgprint("Choisir la ligne correspondante de la commande fournisseur, ou retirer la liaison."); return; }
        const common = { warehouse: values.warehouse || null, status: values.status, available_date: values.available_date || null };
        const payload = batch ? candidates.map((entry) => ({ ...common, source_key: entry.source_key, source_version: entry.source_version, modified: null, confirmed_qty: entry.planned_qty, received_qty: 0, purchase_order: null, purchase_order_item: null }))
          : { ...common, source_key: source.source_key, source_version: source.source_version, modified: source.modified || null, confirmed_qty: confirmed, received_qty: received, purchase_order: values.purchase_order || null, purchase_order_item: values.purchase_order ? values.purchase_order_item : null };
        if (batch && payload.length > 500) { frappe.msgprint("Ce conteneur dépasse la limite de 500 lignes par enregistrement. Configurez les lignes individuellement."); return; }
        saving = true; updatePrimary();
        try {
          const result = await frappe.call({ method: PSA_IMPORT_SOURCES_API + (batch ? "save_import_tracking_batch" : "save_import_tracking"), args: { values: JSON.stringify(payload) }, type: "POST" });
          if (!result || result.exc || !result.message) throw new Error("Enregistrement non confirmé.");
          dialog.$wrapper.one("hidden.bs.modal", () => this.load()); dialog.hide();
          frappe.show_alert({ message: batch ? `${psaNum(result.message.count)} suivis logistiques enregistrés` : "Suivi logistique enregistré", indicator: "green" });
        } catch (_) {
          // Frappe expose les validations serveur, notamment les changements de version.
        } finally {
          saving = false; if (!closed) updatePrimary();
        }
      }
    });
    dialog.$wrapper.one("hide.bs.modal", () => { closed = true; choiceSequence += 1; });
    dialog.show();
    if (source.purchase_order) fetchOrderLines();
  }

  renderSettings() {
    const pending = this.data.pending || {};
    const counts = this.data.meta.counts || {};
    const controls = this.data.checks.map((check) => {
      const items = (check.items || []).filter((item) => (!this.filters.warehouse || !item.warehouse || item.warehouse === this.filters.warehouse)
        && this.matches({ ...item, item_group: (this.data.rows.find((r) => r.item_code === item.item_code) || {}).item_group }));
      return `<div class="ps-control"><h4>${psaEsc(check.title)} <span class="ps-muted">(${psaNum(check.count)})</span></h4>${items.length ? `<ul>${items.slice(0, 8).map((item) => `<li>${item.item_code ? psaLink("Item", item.item_code) : ""}${item.warehouse ? ` · ${psaEsc(psaShort(item.warehouse))}` : ""}${item.detail ? ` — ${psaStockCheckDetail(check.kind, item.detail)}` : ""}</li>`).join("")}</ul>${items.length > 8 ? `<p class="ps-muted">${psaNum(items.length - 8)} autre(s) dans le périmètre sélectionné.</p>` : ""}` : '<p class="ps-muted">Aucun détail dans les filtres sélectionnés.</p>'}</div>`;
    }).join("");
    const page = this.paginate(this.rows().sort((a, b) => String(a.item_name).localeCompare(String(b.item_name), "fr") || String(a.warehouse).localeCompare(String(b.warehouse), "fr")));
    this.panel("settings").html(`<div class="ps-panel-head"><div><h3>Assortiment suivi et règles de prévention</h3><p class="ps-muted">Un réglage concerne un article et un entrepôt. Il ne modifie ni le stock ni les règles natives de réapprovisionnement.</p></div><button type="button" class="btn btn-default btn-sm" data-action="add-rule">Ajouter un article à suivre</button></div>
      <div class="ps-notice">En attente, sur tout le périmètre : ${psaNum(pending.delivery_notes)} BL · ${psaNum(pending.transfers)} transfert(s) · ${psaNum(pending.discrepancies)} écart(s). <a href="/app/stock-entrepots">Ouvrir Stock par entrepôt</a></div>
      <div class="ps-muted" style="margin-bottom:12px">Catalogue : ${psaNum(counts.stock_items)} références stockées${counts.stock_templates == null ? "" : ` (dont ${psaNum(counts.stock_templates)} modèles)`} · ${psaNum(counts.bundles)} ensembles · ${psaNum(counts.non_stock_items)} articles non stockés${counts.stock_templates == null || counts.templates == null ? "" : ` · ${psaNum(Math.max(counts.templates - counts.stock_templates, 0))} modèles non stockés`}. Les contrôles ci-dessous indiquent leurs totaux globaux.</div>
      ${controls ? `<div class="ps-controls-grid">${controls}</div>` : ""}` + this.table(
      ["Article", "Entrepôt", "Minimum / cible", "Sécurité", "Délai / horizon", "Réglage"],
      page.items.map((row) => `<tr><td class="ps-item">${this.itemCell(row)}</td><td>${psaEsc(psaShort(row.warehouse))}${this.scopeBadge(row) ? `<div>${this.scopeBadge(row)}</div>` : ""}${row.assignment_label ? `<span class="ps-cell-note">${psaEsc(row.assignment_label)}</span>` : ""}</td><td class="ps-number">${psaNum(row.minimum_qty)} / ${psaNum(row.target_qty)}<span class="ps-cell-note">${psaEsc(row.uom)}</span>${this.historyNote(row)}</td><td class="ps-number">${psaQty(row.safety_qty, row.uom)}</td><td class="ps-number">${row.lead_time_days == null ? "Délai inconnu" : `${psaNum(row.lead_time_days)} j`}<span class="ps-cell-note">Horizon ${psaNum(row.rule_coverage_days || 30)} j</span></td><td><button type="button" class="btn btn-default btn-xs" data-rule="${row._index}">${row.rule_name ? "Modifier" : "Définir"}</button></td></tr>`).join("")) + page.footer);
  }

  showCommitments(row) {
    let closed = false;
    let pending = false;
    const dialog = new frappe.ui.Dialog({
      title: "Origine de la quantité engagée", size: "extra-large",
      fields: [{ fieldtype: "HTML", fieldname: "commitments" }],
      primary_action_label: "Actualiser ce détail", primary_action: () => loadDetails()
    });
    const container = dialog.fields_dict.commitments.$wrapper;
    const loadDetails = async () => {
      if (pending || closed) return;
      pending = true;
      dialog.get_primary_btn().prop("disabled", true);
      container.html('<div class="ps-dialog ps-commitments" data-commitments-state="loading" role="status"><p>Chargement des documents et des quantités engagées…</p></div>');
      try {
        const result = await frappe.call({ method: PSA_API + "get_commitments", type: "POST", args: { item_code: row.item_code, warehouse: row.warehouse }, error: () => {} });
        if (closed) return;
        const data = result && result.message;
        const numeric = (value) => value !== null && value !== "" && Number.isFinite(Number(value));
        if (!data || result.exc || !Array.isArray(data.lines) || ![data.qty, data.reserved_qty, data.available_qty, ...data.lines.map((line) => line.qty)].every(numeric)) throw new Error("Détail des engagements invalide.");
        container.html(this.commitmentsContent(data, row));
      } catch (error) {
        if (closed) return;
        const denied = error && (error.status === 403 || /PermissionError|Not permitted|Permission denied|Accès refusé/i.test(String(error.responseText || error.message || "")));
        container.html(`<div class="ps-dialog ps-commitments" data-commitments-state="error" role="alert"><h4>${denied ? "Accès refusé" : "Détail indisponible"}</h4><p>${denied ? "Vous n’avez pas accès au détail des engagements de cet article et de cet entrepôt." : "Les documents n’ont pas pu être chargés. Réessayez pour consulter les quantités à jour."}</p><button type="button" class="btn btn-default btn-sm" data-commitments-retry>Réessayer</button></div>`);
      } finally {
        pending = false;
        if (!closed) dialog.get_primary_btn().prop("disabled", false);
      }
    };
    container.on("click", "[data-commitments-retry]", () => loadDetails());
    container.on("click", "[data-commitments-refresh-dashboard]", () => {
      dialog.$wrapper.one("hidden.bs.modal", () => this.load());
      dialog.hide();
    });
    container.on("click", "a", () => dialog.hide());
    dialog.$wrapper.one("hide.bs.modal", () => { closed = true; });
    dialog.show();
    loadDetails();
  }

  commitmentsContent(data, snapshot) {
    const lines = data.lines;
    const total = lines.reduce((sum, line) => sum + Number(line.qty), 0);
    const matchesTotal = Math.abs(total - Number(data.reserved_qty)) < 0.000001;
    const matchesAvailable = Math.abs(Number(data.qty) - Number(data.reserved_qty) - Number(data.available_qty)) < 0.000001;
    const changed = ["qty", "reserved_qty", "available_qty"].some((field) => Math.abs(Number(snapshot[field]) - Number(data[field])) >= 0.000001);
    const date = data.as_of ? `${psaDate(data.as_of)} ${psaEsc(String(data.as_of).slice(11, 19))}` : "date non communiquée";
    const metrics = [["qty", "Stock physique", data.qty], ["reserved_qty", "Engagé", data.reserved_qty], ["available_qty", "Disponible après engagements", data.available_qty]];
    const sourceRows = lines.map((line) => {
      const references = new Map();
      for (const reference of [{ doctype: line.doctype, name: line.name }, ...(line.references || [])]) {
        if (reference.doctype && reference.name) references.set(`${reference.doctype}\u0000${reference.name}`, reference);
      }
      return `<tr data-source-key="${psaEsc(line.key)}" data-source-qty="${psaEsc(line.qty)}"><td>${references.size ? Array.from(references.values()).map((reference) => `<div>${psaLink(reference.doctype, reference.name)}</div>`).join("") : '<span class="ps-muted">Protection agrégée</span>'}</td><td>${psaEsc(line.nature)}${line.is_aggregate ? `<div>${psaStatus("a_regler", "Total agrégé")}</div>` : ""}${line.detail ? `<p class="ps-muted ps-source-detail">${psaEsc(line.detail)}</p>` : ""}</td><td class="ps-number">${psaCommitQty(line.qty, data.uom)}</td><td>${line.date ? psaDate(line.date) : '<span class="ps-muted">Non renseignée</span>'}${line.overdue ? `<div>${psaStatus("critique", "En retard")}</div>` : ""}</td></tr>`;
    }).join("");
    const breakdown = [["sales_orders", "Commandes clients et composants"], ["delivery_notes_uncovered", "BL en attente non couverts"], ["production", "Production"], ["subcontract", "Sous-traitance"], ["production_plan", "Plan de production"]]
      .filter(([key]) => Number((data.totals || {})[key]) > 0)
      .map(([key, label]) => `<li>${label} : <strong>${psaCommitQty(data.totals[key], data.uom)}</strong></li>`).join("");
    const returns = data.pending_returns || [];
    const excluded = data.excluded_lines || [];
    return `<div class="ps-dialog ps-commitments" data-commitments-state="ready">
      <p><strong>${psaLink("Item", data.item_code)} · ${psaEsc(data.item_name)}</strong><br>${psaEsc(psaShort(data.warehouse))}</p>
      <p class="ps-muted">Détail recalculé le ${date}. Quantités exprimées en ${psaEsc(data.uom)}.</p>
      ${data.commitments_since ? `<p class="ps-muted" data-commitments-since="${psaEsc(data.commitments_since)}">Commandes retenues : date de commande à partir du <strong>${psaDate(data.commitments_since)}</strong>, quantités non encore livrées. Un BL partiel laisse le reliquat engagé ; un BL brouillon ne vaut pas livraison.</p>` : ""}
      ${changed ? '<div class="ps-commitment-notice" role="status" data-commitments-changed>Les quantités ont changé depuis le chargement du tableau. Ce détail présente les valeurs à jour. <button type="button" class="btn btn-default btn-xs" data-commitments-refresh-dashboard>Actualiser le tableau</button></div>' : ""}
      <div class="ps-detail-metrics">${metrics.map(([key, label, value]) => `<div class="ps-detail-metric"><span class="ps-muted">${label}</span><strong data-commitment-value="${key}" data-qty="${psaEsc(value)}">${psaCommitQty(value, data.uom)}</strong></div>`).join("")}</div>
      <div class="ps-commitment-proof" data-commitments-total="${psaEsc(total)}"><strong>Total des ${psaNum(lines.length)} ligne(s) ci-dessous : ${psaCommitQty(total, data.uom)}.</strong><br>${matchesTotal ? "Ce total correspond à la quantité engagée." : "Écart avec la quantité engagée : actualisez ce détail pour vérifier les données."}${matchesAvailable ? `<br>Disponible = physique − engagé : ${psaCommitQty(data.qty)} − ${psaCommitQty(data.reserved_qty)} = ${psaCommitQty(data.available_qty, data.uom)}.` : "<br>Le disponible doit être revérifié : il diffère du physique moins les engagements."}</div>
      ${breakdown ? `<details class="ps-commitment-breakdown"><summary>Répartition par origine</summary><ul>${breakdown}</ul></details>` : ""}
      ${lines.some((line) => line.overdue) ? '<p class="ps-commitment-notice">Des échéances sont dépassées. Vérifiez les reliquats anciens dans les documents d’origine avant de décider d’un approvisionnement.</p>' : ""}
      ${(data.warnings || []).length ? `<details class="ps-commitment-breakdown"><summary>Comprendre le calcul</summary><ul>${data.warnings.map((warning) => `<li>${psaEsc(warning)}</li>`).join("")}</ul></details>` : ""}
      <h4>Documents et protections à l’origine des engagements</h4>
      ${lines.length ? `<div class="ps-table-wrap"><table class="ps-table ps-commitment-table" data-commitments-lines><thead><tr><th scope="col">Document d’origine</th><th scope="col">Nature / explication</th><th scope="col" class="ps-number">Quantité restante</th><th scope="col">Échéance</th></tr></thead><tbody>${sourceRows}</tbody></table></div>` : '<p class="ps-muted">Aucun engagement restant pour cet article dans cet entrepôt.</p>'}
      ${excluded.length ? `<details class="ps-commitment-breakdown" data-excluded-commitments><summary>Anciennes commandes exclues du total : ${psaCommitQty(data.excluded_qty, data.uom)}</summary><p class="ps-muted">Commandes antérieures au ${psaDate(data.commitments_since)} ou sans date. Elles restent ouvertes dans ERPNext : ce filtre du pilotage ne les annule pas et ne modifie pas les réservations natives.</p>${this.table(["Commande exclue", "Date de commande", "Reliquat exclu", "Nature"], excluded.map((line) => `<tr data-excluded-source-key="${psaEsc(line.key)}"><td>${psaLink(line.doctype, line.name)}</td><td>${psaDate(line.order_date)}</td><td class="ps-number">${psaCommitQty(line.qty, data.uom)}</td><td>${psaEsc(line.nature)}</td></tr>`).join(""))}</details>` : ""}
      ${returns.length ? `<h4>Reprises attendues, exclues du disponible actuel</h4><p class="ps-muted">Ces reprises futures ne réduisent pas les engagements ci-dessus et n’ajoutent aucun stock disponible.</p>${this.table(["Document", "Reprise attendue", "Date", "Explication"], returns.map((entry) => `<tr><td>${psaLink(entry.doctype, entry.name)}</td><td class="ps-number">${psaCommitQty(entry.qty, data.uom)}</td><td>${psaDate(entry.date)}</td><td>${psaEsc(entry.detail)}</td></tr>`).join(""))}` : ""}
    </div>`;
  }

  showRow(row) {
    const action = row.action || {};
    const metrics = [
      ["Stock physique", psaStockQty(row.qty, row.uom)], [this.engagedLink(row, true), psaQty(row.reserved_qty, row.uom)], ["Disponible après engagements", psaStockQty(row.available_qty, row.uom)],
      ["Consommation / jour", psaQty(row.avg_daily, row.uom)], ["Couverture", row.coverage_days == null ? "—" : `${psaNum(row.coverage_days)} jours`], ["Délai d’apport", row.lead_time_days == null ? "À renseigner" : `${psaNum(row.lead_time_days)} jours`],
      ["Réceptions attendues", psaQty(row.incoming_qty, row.uom)], ["Réceptions à temps", row.lead_time_days ? psaQty(row.incoming_on_time_qty, row.uom) : "Délai à renseigner"], ["Réceptions en retard", psaQty(row.late_incoming_qty, row.uom)],
      [row.forecast_horizon_days == null ? "Stock projeté" : `Stock projeté à ${psaNum(row.forecast_horizon_days)} jours`, psaStockQty(row.projected_qty, row.uom)], ["Besoin calculé", psaQty(row.shortage_qty, row.uom)], ["Achat suggéré", psaQty(row.suggested_purchase_qty, row.uom)]
    ];
    const dialog = new frappe.ui.Dialog({ title: row.item_name || row.item_code, size: "extra-large", fields: [{ fieldtype: "HTML", fieldname: "details" }], primary_action_label: "Régler la prévention", primary_action: () => {
      dialog.$wrapper.one("hidden.bs.modal", () => this.editRule(row));
      dialog.hide();
    } });
    const purchaseRows = this.data.purchases.filter((p) => p.item_code === row.item_code && p.warehouse === row.warehouse);
    const usedBy = Array.from((this.componentUsage().get(row.item_code) || new Map()).values());
    dialog.fields_dict.details.$wrapper.html(`<div class="ps-dialog"><div class="ps-item-with-photo" style="margin-bottom:16px">${this.photo(row, true)}<div class="ps-item-text"><p>${psaLink("Item", row.item_code)} · ${psaEsc(psaShort(row.warehouse))}</p><p>${psaStatus(row.status, row.status_label)} ${this.scopeBadge(row)}</p>${row.assignment_label ? `<p class="ps-muted">${psaEsc(row.assignment_label)}</p>` : ""}${row.image_source === "modele" ? `<p class="ps-muted">Photo reprise du modèle ${psaEsc(row.image_source_item || "associé")}.</p>` : ""}</div></div><div class="ps-detail-metrics">${metrics.map(([label, value]) => `<div class="ps-detail-metric"><span class="ps-muted">${label}</span><strong>${value}</strong></div>`).join("")}</div>
      ${this.historyNote(row)}<h4>${psaEsc(action.label || "Analyse")}</h4><p>${psaEsc(action.detail || "Consulter les paramètres et les mouvements de cet article.")}</p>${action.source ? `<p>${action.kind === "transform" ? "Modèle proposé" : "Source proposée"} : ${psaEsc(action.kind === "transform" ? action.source : psaShort(action.source))}${action.qty != null ? ` · ${psaQty(action.qty, row.uom)}` : ""}</p>` : ""}${row.order_by ? `<p>Commander avant le ${psaDate(row.order_by)}.</p>` : ""}
      ${(row.reasons || []).length ? `<ul>${row.reasons.map((reason) => `<li>${psaEsc(reason)}</li>`).join("")}</ul>` : ""}
      <p class="ps-muted">Minimum ${psaQty(row.minimum_qty, row.uom)} · cible ${psaQty(row.target_qty, row.uom)} · sécurité ${psaQty(row.safety_qty, row.uom)}. Une couverture non calculable reste indiquée par « — ».</p>
      ${usedBy.length ? `<details><summary>Composant consommé par ${psaNum(usedBy.length)} ensemble(s) distinct(s)</summary><p class="ps-muted">Impact potentiel sur le catalogue, pas des commandes bloquées. Les reprises négatives sont exclues.</p><ul>${usedBy.slice(0, 12).map((bundle) => `<li>${psaLink("Item", bundle.item_code, bundle.item_name || bundle.item_code)}</li>`).join("")}</ul>${usedBy.length > 12 ? `<p class="ps-muted">Et ${psaNum(usedBy.length - 12)} autre(s) ensemble(s).</p>` : ""}</details>` : ""}
      <div class="ps-links"><button class="btn btn-default btn-sm" type="button" data-open-stock>Voir les mouvements / transferts</button><a class="btn btn-default btn-sm" href="/app/transformation-articles">Transformation d’articles</a><a class="btn btn-default btn-sm" href="/app/zones-magasin">Zones & sorties d’articles</a></div>
      ${purchaseRows.length ? `<h4>Commandes fournisseurs liées</h4>${this.table(["Commande", "Fournisseur", "Quantité attendue", "Date"], purchaseRows.map((p) => `<tr><td>${psaLink("Purchase Order", p.name)}</td><td>${psaEsc(p.supplier)}</td><td class="ps-number">${psaQty(p.qty, p.uom)}</td><td>${psaDate(p.date)}${p.overdue ? " · en retard" : ""}</td></tr>`).join(""))}` : ""}</div>`);
    dialog.fields_dict.details.$wrapper.find("[data-open-stock]").on("click", () => { dialog.hide(); frappe.route_options = { pilotage: 1, entrepot: row.warehouse, item_code: row.item_code, onglet: "solde" }; frappe.set_route("stock-entrepots"); });
    dialog.fields_dict.details.$wrapper.on("click", "[data-commitments]", () => {
      dialog.$wrapper.one("hidden.bs.modal", () => this.showCommitments(row));
      dialog.hide();
    });
    this.bindDialogPhotos(dialog.fields_dict.details.$wrapper);
    dialog.show();
  }

  showBundle(bundle, warehouse = null) {
    const selectedWarehouse = warehouse || this.filters.warehouse;
    const warehouses = this.data.warehouses.filter((w) => !selectedWarehouse || w.name === selectedWarehouse);
    const components = [], outgoing = new Map();
    for (const component of bundle.components || []) {
      if (Number(component.required_qty) > 0) {
        if (outgoing.has(component.item_code)) outgoing.get(component.item_code).required_qty += Number(component.required_qty);
        else { const grouped = { ...component, required_qty: Number(component.required_qty) }; outgoing.set(component.item_code, grouped); components.push(grouped); }
      } else components.push(component);
    }
    const dialog = new frappe.ui.Dialog({ title: `Composition · ${bundle.item_name || bundle.item_code}`, size: "extra-large", fields: [{ fieldtype: "HTML", fieldname: "details" }] });
    const capacity = warehouses.map((w) => {
      const entry = (bundle.by_warehouse || []).find((e) => e.warehouse === w.name);
      return `<div class="ps-detail-metric"><span class="ps-muted">${psaEsc(w.label || psaShort(w.name))}</span><strong>${entry ? psaNum(entry.capacity) : "—"} ${bundle.is_exchange ? "échange(s)" : "ensemble(s)"}</strong>${entry ? this.bundleStatus(entry, bundle.is_exchange) : ""}${entry && (entry.issues || []).length ? `<p class="ps-muted">${entry.issues.map((issue) => psaEsc(typeof issue === "string" ? issue : issue.detail || issue.message || issue.item_code)).join(" · ")}</p>` : ""}</div>`;
    }).join("");
    dialog.fields_dict.details.$wrapper.html(`<div class="ps-dialog"><div class="ps-item-with-photo" style="margin-bottom:16px">${this.photo(bundle, true)}<div class="ps-item-text"><p>${psaLink("Item", bundle.item_code)} · ${psaEsc(bundle.item_group)}</p>${bundle.image_source === "modele" ? `<p class="ps-muted">Photo reprise du modèle ${psaEsc(bundle.image_source_item || "associé")}.</p>` : ""}<p class="ps-muted">La capacité dépend du composant qui permet de préparer le moins d’ensembles dans cet entrepôt. « Stock composant insuffisant » signifie que le disponible ne couvre pas le besoin pour un ensemble. Les composants répétés sont cumulés. Un composant absent du catalogue ou désactivé relève d’une anomalie distincte.</p></div></div>${bundle.is_exchange ? `<p><strong>${psaEsc(bundle.capacity_label || "Échange sous réserve de reprise")}</strong>. Les reprises négatives sont attendues après l’échange ; elles n’augmentent pas le stock disponible ni la capacité actuelle.</p>` : ""}<div class="ps-detail-metrics">${capacity}</div>${this.table(
      ["Composant", "Besoin pour 1 ensemble", ...warehouses.map((w) => `Stock · ${psaEsc(w.label || psaShort(w.name))}`)],
      components.map((component) => `<tr><td>${this.itemCell(component)}${component.disabled ? psaStatus("a_verifier", "Désactivé") : ""}</td><td class="ps-number">${psaQty(component.required_qty, component.uom)}${component.required_qty < 0 ? '<span class="ps-cell-note">Reprise à recevoir</span>' : ""}</td>${warehouses.map((w) => {
        if (component.required_qty < 0) return '<td class="ps-number"><span class="ps-muted">Reprise future exclue</span></td>';
        const row = this.data.rows.find((r) => r.item_code === component.item_code && r.warehouse === w.name);
        const entry = (bundle.by_warehouse || []).find((e) => e.warehouse === w.name);
        const limiting = entry && (entry.limiting_components || []).some((c) => (typeof c === "string" ? c : c.item_code) === component.item_code);
        const available = row ? Number(row.available_qty) : entry && entry.capacity != null ? 0 : null;
        const missing = available == null ? null : Math.max(Number(component.required_qty) - available, 0);
        return `<td class="ps-number"><div>Physique ${psaStockQty(row ? row.qty : available, component.uom)}</div>${row ? `<div>${this.engagedLink(row)}</div>` : ""}<div>Disponible ${psaStockQty(available, component.uom)}</div>${missing > 0 ? `<div>${psaStatus("rupture", `Manque ${psaNum(missing)} ${component.uom || ""} pour 1 ensemble`)}</div>` : missing === 0 ? `<div>${psaStatus("ok", "Suffisant pour 1 ensemble")}</div>` : ""}${limiting && !(missing > 0) ? `<div>${psaStatus("a_anticiper", "Limite la capacité totale")}</div>` : ""}</td>`;
      }).join("")}</tr>`).join(""))}<div class="ps-links"><a class="btn btn-default btn-sm" href="/app/transformation-articles">Ouvrir Transformation d’articles</a></div></div>`);
    dialog.fields_dict.details.$wrapper.on("click", "[data-commitments]", (event) => {
      const row = this.data.rows[Number($(event.currentTarget).attr("data-commitments"))];
      if (!row) return;
      dialog.$wrapper.one("hidden.bs.modal", () => this.showCommitments(row));
      dialog.hide();
    });
    this.bindDialogPhotos(dialog.fields_dict.details.$wrapper);
    dialog.show();
  }

  editRule(row) {
    const warehouses = this.data.warehouses.map((w) => w.name);
    const dialog = new frappe.ui.Dialog({
      title: row ? `Prévention · ${row.item_name || row.item_code}` : "Ajouter un article à suivre",
      fields: [
        { fieldtype: "Link", fieldname: "item_code", label: "Article stocké", options: "Item", reqd: 1, read_only: Boolean(row), default: row && row.item_code, get_query: () => ({ filters: { disabled: 0, is_stock_item: 1 } }) },
        { fieldtype: "Link", fieldname: "warehouse", label: "Entrepôt", options: "Warehouse", reqd: 1, read_only: Boolean(row), default: row ? row.warehouse : this.filters.warehouse, get_query: () => ({ filters: { name: ["in", warehouses], is_group: 0 } }) },
        { fieldtype: "Section Break", label: "Quantités", description: row && row.uom ? `Unité de stock : ${psaEsc(row.uom)}` : "Utiliser l’unité de stock de l’article." },
        { fieldtype: "Float", fieldname: "minimum_qty", label: "Stock minimum", reqd: 1, default: row ? Number(row.minimum_qty) || 0 : 0 },
        { fieldtype: "Float", fieldname: "target_qty", label: "Stock cible", reqd: 1, default: row ? Number(row.target_qty) || 0 : 0 },
        { fieldtype: "Float", fieldname: "safety_qty", label: "Stock de sécurité", reqd: 1, default: row ? Number(row.safety_qty) || 0 : 0 },
        { fieldtype: "Section Break", label: "Délais" },
        { fieldtype: "Int", fieldname: "lead_time_days", label: "Délai d’approvisionnement (jours)", default: row ? Number(row.lead_time_days) || 0 : 0, description: "0 signifie délai inconnu. Renseigner le délai réel avant de s’appuyer sur une date de commande." },
        { fieldtype: "Int", fieldname: "coverage_days", label: "Horizon de couverture cible (jours)", reqd: 1, default: row ? Number(row.rule_coverage_days) || 30 : 30 },
        { fieldtype: "HTML", fieldname: "explanation", options: '<p class="text-muted small">Ce réglage indique les quantités à conserver pour cet article dans cet entrepôt. Exemple : garder au moins 2 pièces, viser 6 pièces après réapprovisionnement et prévoir 10 jours pour les recevoir. Ces valeurs sont à adapter à votre besoin. L’enregistrement ne crée aucun achat, transfert ou mouvement de stock.</p>' }
      ],
      primary_action_label: "Enregistrer le réglage",
      primary_action: async (values) => {
        if (!values || dialog._saving) return;
        for (const field of ["minimum_qty", "target_qty", "safety_qty", "lead_time_days", "coverage_days"]) {
          values[field] = Number(values[field] || 0);
          if (!Number.isFinite(values[field]) || values[field] < 0) { frappe.msgprint("Les quantités et délais doivent être des nombres positifs ou nuls."); return; }
        }
        if (values.target_qty < values.minimum_qty || values.target_qty < values.safety_qty) { frappe.msgprint("Le stock cible doit être au moins égal au minimum et au stock de sécurité."); return; }
        if (!Number.isInteger(values.lead_time_days) || !Number.isInteger(values.coverage_days) || values.coverage_days < 1 || values.coverage_days > 730 || values.lead_time_days > 730) { frappe.msgprint("Le délai doit être compris entre 0 et 730 jours, et l’horizon entre 1 et 730 jours, en jours entiers."); return; }
        dialog._saving = true;
        dialog.get_primary_btn().prop("disabled", true);
        try {
          await frappe.call({ method: PSA_API + "save_rule", type: "POST", args: {
            item_code: values.item_code, warehouse: values.warehouse, minimum_qty: values.minimum_qty,
            target_qty: values.target_qty, safety_qty: values.safety_qty, lead_time_days: values.lead_time_days,
            coverage_days: values.coverage_days, modified: row ? row.rule_modified || null : null
          }, freeze: false });
          dialog.hide();
          frappe.show_alert({ message: "Réglage de prévention enregistré", indicator: "green" });
          await this.load();
        } catch (error) {
          // Frappe affiche l'erreur serveur (droits, validation ou version devenue obsolète).
        } finally {
          dialog._saving = false;
          dialog.get_primary_btn().prop("disabled", false);
        }
      }
    });
    dialog.show();
  }
}
