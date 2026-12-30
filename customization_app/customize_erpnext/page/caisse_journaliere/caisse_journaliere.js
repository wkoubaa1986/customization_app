frappe.pages["caisse-journaliere"].on_page_load = function (wrapper) {
  frappe.ui.make_app_page({
    parent: wrapper,
    title: "Rapport Caisse Journalière",
    single_column: true,
  });
  $(wrapper).find(".layout-main-section").html(
    frappe.render_template("caisse_journaliere", {})
  );
  wrapper.rcj = new RapportCaisseJournaliere(wrapper);
};

// Le rappel « caisses non comptées » (public/js/caisse_rappel.js) ouvre la page sur le jour à compter.
frappe.pages["caisse-journaliere"].on_page_show = function (wrapper) {
  if (wrapper.rcj) wrapper.rcj._depuis_rappel();
};

const RCJ_MODE = {
  "Espèces":                   { bg: "#d4edda", fg: "#155724" },
  "Chèque":                    { bg: "#cce5ff", fg: "#004085" },
  "Virement":                  { bg: "#d1f2f0", fg: "#0c5460" },
  "Carte de crédit":           { bg: "#dfe2ff", fg: "#2b2f77" },
  "Traite bancaire LC":        { bg: "#e2d4f0", fg: "#4a235a" },
  "Dette non payée":           { bg: "#f8d7da", fg: "#721c24" },
  "Retenue a la source vente": { bg: "#fff3cd", fg: "#856404" },
  "Perte de paiement":         { bg: "#f5c6cb", fg: "#491217" },
};
// Écart (DT) sous lequel le montant LU sur un chèque / une traite est tenu pour égal au montant
// saisi : la lecture ne se fait pas au millime (4 666,246 lu pour 4 666,266 écrit, 30/10/2026).
const RCJ_TOLERANCE_LECTURE = 0.05;

// Formule tapée dans un champ Montant -> valeur (3 décimales) ou null si illisible.
// « 1% » seul = 1 % de `base` ; sinon « 4891*1% », « 4891-1% » (= 4891 − 1 % de 4891),
// « (4891-1)/100 ». Jamais d'eval libre : seuls chiffres, opérateurs, parenthèses et « % ».
function rcj_formule_montant(texte, base) {
  let t = String(texte || "").trim().replace(/\s+/g, "");
  // « 1,758.136 » (montant recopié de l'écran) : la virgule y sépare les milliers ; seule, elle est
  // la virgule décimale (« 58,136 »).
  t = /,/.test(t) && /\./.test(t) ? t.replace(/,/g, "") : t.replace(/,/g, ".");
  if (!t) return null;
  if (/^[0-9.]+%$/.test(t)) return flt(flt(base) * parseFloat(t) / 100, 3);
  // « a-b% » / « a+b% » : b % DE a (usage courant : 4891-1%).
  t = t.replace(/^([0-9.]+)([-+])([0-9.]+)%$/, (_m, a, op, b) => `${a}${op}(${a}*${b}/100)`);
  t = t.replace(/([0-9.]+)%/g, "($1/100)");
  if (!/^[0-9+\-*/().]+$/.test(t)) return null;
  try {
    const v = Function('"use strict";return (' + t + ")")();
    return isFinite(v) ? flt(v, 3) : null;
  } catch (e) {
    return null;
  }
}

const RCJ_KPI_BG = {
  "Espèces": "#2e9e5b", "Chèque": "#2b6cb0", "Virement": "#12908a", "Carte de crédit": "#4b52b0",
  "Traite bancaire LC": "#7a4bb0", "Dette non payée": "#c0392b",
  "Retenue a la source vente": "#b8901f", "Perte de paiement": "#7b241c",
};
const RCJ_STATUS = {
  "Brouillon":            { bg: "#fff3cd", fg: "#856404" },
  "À facturer":           { bg: "#e1ecff", fg: "#2b4c7e" },
  "À livrer":             { bg: "#e1ecff", fg: "#2b4c7e" },
  "À livrer et facturer": { bg: "#e1ecff", fg: "#2b4c7e" },
  "Terminé":              { bg: "#d4edda", fg: "#155724" },
  "Fermé":                { bg: "#e2e3e5", fg: "#41464b" },
  "Annulé":               { bg: "#f8d7da", fg: "#721c24" },
  "En attente":           { bg: "#ffe5d0", fg: "#8a4b1f" },
};
const RCJ_TASK = {
  "Completed": { bg: "#d4edda", fg: "#155724" },
  "Open":      { bg: "#f8d7da", fg: "#a01722" },
  "Cancelled": { bg: "#e2e3e5", fg: "#41464b" },
};
const RCJ_MODE_ORDER = [
  "Espèces", "Chèque", "Virement", "Carte de crédit",
  "Traite bancaire LC", "Dette non payée", "Retenue a la source vente", "Perte de paiement",
];

class RapportCaisseJournaliere {
  constructor(wrapper) {
    this.wrapper = wrapper;
    this._data = null;
    this._all_collapsed = false;
    this._init_defaults();
    this._bind();
    if (!this._depuis_rappel()) this._fetch();
  }

  /** Venu du rappel « caisses non comptées » : la page se place sur CETTE caisse, CE jour, et ouvre le comptage.
   *  -> true si la demande a été prise (elle charge la page elle-même). */
  _depuis_rappel() {
    const o = frappe.route_options || {};
    if (o.voir_caisse && o.du && o.au) {
      frappe.route_options = null;
      this._choix = null;
      this._fetch({ caisse: o.voir_caisse, du: o.du, au: o.au });
      return true;
    }
    if (!o.compter_caisse || !o.compter_date) return false;
    frappe.route_options = null;
    rcj_aller_caisse(this, o.compter_caisse, o.compter_date, () => rcj_cloture(this));
    return true;
  }

  _init_defaults() {
    // Au premier chargement : aujourd'hui. L'utilisateur peut ensuite changer et actualiser.
    const today = frappe.datetime.get_today();
    $("#rcj-d1").val(today);
    $("#rcj-d2").val(today);
    const simple = frappe.boot.ecran_simplifie;
    if (frappe.boot.sous_traitant) this._ecran_sous_traitant();
    else if (simple && simple.sous_traitant === false) this._ecran_technicien();
  }

  /** Technicien interne : même entrée « Ma caisse », avec les règlements remis en main propre. */
  _ecran_technicien() {
    $("#rcj-suivi-depenses, #rcj-suivi-achats, #rcj-btn-impayes, #rcj-btn-aramex, "
      + "#rcj-btn-etat, #rcj-btn-argent, #rcj-btn-config").remove();
    this._dette_technicien = true;
    $("#rcj-btn-dettes").text(__("Encaisser une dette"));
  }

  /** Sous-traitant (décision utilisateur 31/10/2026) : SA caisse, rien d'autre — ni suivi des dépenses
   *  facturées ni des achats fournisseurs, ni chèques impayés, dettes, Aramex, dépense, état des caisses.
   *  Le détail (chaque vente et ses règlements) reste : c'est le sien, sous le titre « Mes ventes et
   *  encaissements ». Et sa période court depuis le lendemain de sa dernière remise : il compte et remet
   *  quand on le voit, chaque semaine. */
  _ecran_sous_traitant() {
    $("#rcj-suivi-depenses, #rcj-suivi-achats, #rcj-btn-impayes, #rcj-btn-dettes, #rcj-btn-aramex, #rcj-btn-depense, "
      + "#rcj-btn-etat, #rcj-btn-argent, #rcj-btn-config").remove();
    $(".rcj-section-title").filter((_, el) => $(el).text().includes("Détail par employé"))
      .text("🧾 " + __("Mes ventes et encaissements"));
    this._periode_sous_traitant = frappe.call({ method: "customization_app.caisse_cloture.periode_sous_traitant" })
      .then((r) => {
        const p = r.message;
        if (!p) return;
        $("#rcj-d1").val(p.debut);
        $("#rcj-d2").val(p.fin);
        $("#rcj-caisse-nom").text(p.caisse);
      });
  }

  _bind() {
    $("#rcj-refresh").on("click", () => this._fetch());
    // La caisse unique (pilotée aussi par « Ma journée » et les bascules) : elle remplace la sélection multiple.
    $("#rcj-employe").on("change", () => { this._choix = null; this._fetch(); });
    this._brancher_caisses();
    // Encaissement des anciennes dettes : le dialogue fabrique un « Encaissement
    // Paiement » et laisse les scripts maison faire (allocation FIFO, échéanciers,
    // reliquat de dette, création du paiement).
    $("#rcj-btn-impayes").on("click", () => customization_app.encaisser_impaye({on_success: () => this._fetch()}));
    $("#rcj-btn-dettes").on("click", () => rcj_encaissement_dettes(this, this._dette_technicien));
    $("#rcj-btn-aramex").on("click", () => rcj_encaissement_aramex(this));
    // Bordereaux de remise (16/11/2026) : le caissier range ici le scan du bordereau remis à la banque (BIAT ou
    // Zitouna) ; l'identification bancaire s'en sert ensuite. Le bouton n'apparaît que si l'app bancaire est là.
    if (frappe.model.can_create("BRS Bordereau Remise")) {
      $("#rcj-btn-bordereaux").show().on("click", () => rcj_bordereaux());
    }
    if (!frappe.boot.sous_traitant && frappe.model.can_read("Demande Sourcing")) {
      $("#rcj-btn-sourcing").show().on("click", async () => {
        await frappe.require(["/assets/customization_app/css/demandes_sourcing.css", "/assets/customization_app/js/demandes_sourcing.js"]);
        customization_app.sourcing.caisse();
      });
    }
    $("#rcj-btn-depense").on("click", () => rcj_depense(this));
    $("#rcj-btn-a-payer").on("click", () => rcj_depenses_a_payer(this));
    $("#rcj-btn-bl").on("click", () => rcj_depenses_bl(this));
    $("#rcj-btn-fa-payer").on("click", () => rcj_factures_a_payer(this));
    $("#rcj-btn-fa-bl").on("click", () => rcj_factures_bl(this));
    $("#rcj-btn-fa-sans-justif").on("click", () => rcj_factures_sans_justif());
    $("#rcj-btn-fa-saisir").on("click", () =>
      frappe.set_route("List", "Facture Achat a Saisir", { statut: "À saisir" }));
    $("#rcj-btn-cloture").on("click", () => rcj_cloture(this));
    // Double validation : collecte par le responsable / un délégué, passation délégué -> titulaire.
    $("#rcj-btn-collecte").on("click", () => rcj_collecte(this));
    $("#rcj-btn-passation").on("click", () => rcj_passation(this));
    // État de toutes les caisses, jour par jour depuis la date de départ (06/10/2026).
    $("#rcj-btn-etat").on("click", () => rcj_etat_caisses(this));
    // « Où est l'argent liquide » (24/11/2026) : montré à ceux qui peuvent ouvrir la page (contexte.argent_liquide).
    $("#rcj-btn-argent").on("click", () => frappe.set_route("argent-liquide"));
    $("#rcj-collecte-banner").on("click", "[data-ecart]", (e) => {
      const $b = $(e.currentTarget);
      rcj_repondre_ecart($b.attr("data-ecart"), $b.attr("data-accepter") === "1", () => this._fetch());
    });
    $("#rcj-cloture-banner").on("click", "[data-ecart]", (e) => {
      const $b = $(e.currentTarget);
      rcj_repondre_ecart($b.attr("data-ecart"), $b.attr("data-accepter") === "1", () => this._fetch());
    });
    $("#rcj-cloture-banner").on("click", "[data-rouvrir-comptage]", (e) => {
      rcj_cloture(this, { rouvrir: $(e.currentTarget).attr("data-rouvrir-comptage") });
    });
    // Justifications contestées (bandeau du haut, toutes dates) : la page bascule sur la caisse et le
    // jour du comptage, puis rouvre le comptage pré-rempli pour corriger.
    $("#rcj-collecte-banner").on("click", "[data-rouvrir-justifs]", (e) => {
      const $b = $(e.currentTarget);
      const caisse = $b.attr("data-caisse"), date = $b.attr("data-date");
      $("#rcj-d1").val(date); $("#rcj-d2").val(date);
      this._choix = null;
      const $sel = $("#rcj-employe");
      if (!$sel.find("option").filter(function () { return $(this).val() === caisse; }).length) {
        $sel.append($("<option>").val(caisse).text(caisse));
      }
      $sel.val(caisse);
      Promise.resolve(this._fetch()).then(() => rcj_cloture(this, { rouvrir: $b.attr("data-rouvrir-justifs") }));
    });
    $("#rcj-cloture-banner").on("click", "[data-annuler-comptage]", (e) => {
      const name = $(e.currentTarget).attr("data-annuler-comptage");
      frappe.confirm(__("Annuler votre comptage {0} et recommencer ?", [name]), () => {
        frappe.call({ method: "customization_app.caisse_collecte.annuler_comptage", args: { name },
                      freeze: true, callback: () => this._fetch() });
      });
    });
    frappe.realtime.on("caisse_collecte", () => this._afficher_collecte());
    // Exclure / réintégrer un paiement d'ancienne commande (correction de saisie).
    $(this.wrapper).on("click", ".rcj-exclure", (e) => {
      const $b = $(e.currentTarget);
      frappe.call({
        method: "customization_app.rapport_caisse_journaliere.exclure_ancien_paiement",
        args: { pe: $b.attr("data-pe"), exclure: $b.attr("data-exclure") },
        freeze: true,
        callback: () => this._fetch(),
      });
    });
    $("#rcj-toggle-all").on("click", () => this._toggle_all());
    $("#rcj-chart-btn").on("click", () => this._toggle_chart());
    $("#rcj-chart-close").on("click", () => $("#rcj-chart-section").hide());
    // Réglages de la caisse (Config Caisse) : responsable de collecte, délégués, date de départ, photo.
    if (frappe.user.has_role("System Manager")) {
      $("#rcj-btn-config").show().on("click", () => frappe.set_route("Form", "Config Caisse"));
    }
    // Sur téléphone, l'aide reste repliée : la caisse et ses boutons doivent arriver au premier écran.
    if (window.innerWidth < 768) $(this.wrapper).find("details.rcj-note").removeAttr("open");

    const $emp = $("#rcj-employees");
    // collapse employee
    $emp.on("click", ".rcj-emp-head", (e) => {
      $(e.currentTarget).closest(".rcj-emp").toggleClass("collapsed");
    });
    // toggle order detail
    $emp.on("click", ".rcj-more", (e) => {
      e.stopPropagation();
      const $tr = $(e.currentTarget).closest("tr.rcj-order");
      const $det = $tr.nextAll("tr.rcj-detail").first();
      const shown = $det.is(":visible");
      $det.toggle(!shown);
      $(e.currentTarget).text(shown ? "▸ détail" : "▾ masquer");
    });

    // open document (Sales Order / Tache) in a modal; refresh report on close/save
    $(this.wrapper).on("click", ".rcj-doc-link", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const $a = $(e.currentTarget);
      this._open_doc_modal($a.attr("data-dt"), $a.attr("data-dn"));
    });
  }

  // ── Modale document (iframe du vrai formulaire) ─────────────────────
  _open_doc_modal(doctype, name) {
    if (!doctype || !name) return;
    const slug = frappe.router.slug ? frappe.router.slug(doctype) : doctype.toLowerCase().replace(/ /g, "-");
    const url = `/app/${slug}/${encodeURIComponent(name)}`;

    const d = new frappe.ui.Dialog({
      title: `${doctype} — ${name}`,
      size: "extra-large",
      primary_action_label: "Fermer & actualiser",
      primary_action: () => d.hide(),
    });
    d.$body.html(
      `<iframe src="${url}" style="width:100%; height:78vh; border:0; border-radius:6px;"></iframe>`
    );

    let refreshed = false;
    let poll = null;
    const cleanup = () => { if (poll) { clearInterval(poll); poll = null; } };

    d.onhide = () => {
      cleanup();
      if (!refreshed) { refreshed = true; this._fetch(); }
    };
    d.show();
    d.$wrapper.find(".modal-dialog").css("max-width", "95vw");

    // Bouton "Fermer & actualiser" : actif seulement quand le document est enregistré (pas "Non Sauvegardé").
    const $btn = d.get_primary_btn();
    const set_btn = (enabled) => {
      $btn.prop("disabled", !enabled)
          .css({ opacity: enabled ? 1 : 0.45, cursor: enabled ? "pointer" : "not-allowed" })
          .attr("title", enabled ? "" : "Enregistrez (ou annulez) les modifications avant de fermer");
    };
    set_btn(false);

    // Surveille l'iframe (même origine) : hook after_save + état "dirty" en continu.
    const iframe = d.$body.find("iframe")[0];
    let hooked = false;
    poll = setInterval(() => {
      try {
        const w = iframe.contentWindow;
        if (w && w.frappe && w.cur_frm) {
          if (!hooked && w.frappe.ui && w.frappe.ui.form) {
            w.frappe.ui.form.on(doctype, "after_save", () => setTimeout(() => d.hide(), 500));
            hooked = true;
          }
          const dirty = w.cur_frm.is_dirty
            ? w.cur_frm.is_dirty()
            : !!(w.cur_frm.doc && w.cur_frm.doc.__unsaved);
          set_btn(!dirty);
        } else {
          set_btn(false);
        }
      } catch (err) { /* iframe pas prête */ }
    }, 400);
  }

  async _fetch(periode) {
    if (this._periode_sous_traitant) { await this._periode_sous_traitant; this._periode_sous_traitant = null; }
    if (periode?.caisse) {
      $("#rcj-d1").val(periode.du);
      $("#rcj-d2").val(periode.au);
    }
    const d1 = $("#rcj-d1").val(), d2 = $("#rcj-d2").val();
    if (!d1 || !d2) { frappe.msgprint("Veuillez saisir les dates."); return; }
    this._loading(true);
    try {
      const args = { d1, d2 };
      if (periode?.caisse) {
        args.employe = periode.caisse;
      } else if (this._charge_une_fois) {
        // Plusieurs caisses cochées (26/11/2026) : la liste ; sinon la caisse unique (vide = tous les employés).
        if ((this._choix || []).length > 1) args.employes = JSON.stringify(this._choix);
        else args.employe = $("#rcj-employe").val() || "";
      }
      const r = await frappe.call({
        method: "customization_app.rapport_caisse_journaliere.get_data",
        args,
      });
      this._charge_une_fois = true;
      this._data = r.message || {};
      this._peupler_filtre_employe();
      this._render();
      this._afficher_cloture();
      this._afficher_collecte();
    } catch (e) {
      frappe.msgprint({ title: "Erreur", message: String(e), indicator: "red" });
    } finally {
      this._loading(false);
    }
  }

  _afficher_cloture() {
    // Bannière « caisse validée » : visible dès l'ouverture, sans passer par le bouton.
    const $b = $("#rcj-cloture-banner").hide().empty();
    // Sous-traitant : la clôture est datée du dernier jour de la période affichée (31/10/2026).
    const d1 = frappe.boot.sous_traitant ? $("#rcj-d2").val() : $("#rcj-d1").val(), d2 = $("#rcj-d2").val();
    if (!d1 || d1 !== d2) return;   // la clôture porte sur une journée
    if (this._caisses_choisies().length > 1) return;   // plusieurs caisses affichées : pas de bandeau d'UNE caisse
    const caisse = $("#rcj-employe").val() || "Tous les employés";
    frappe.call({
      method: "customization_app.caisse_cloture.cloture_info",
      args: { caisse, date: d1 },
      callback: (r) => {
        const c = r.message;
        if (!c) return;
        const esc = frappe.utils.escape_html;
        const lien = `<a href="/app/cloture-caisse/${encodeURIComponent(c.name)}">${c.name}</a>`;
        if (c.docstatus === 1) {
          const ecart = c.ecart || 0;
          const qui = c.validation_seule
            ? `${__("validée seule par")} ${esc(c.valide_par)}`
            : `${__("comptée par")} ${esc(c.valide_par)} · ${__("collectée par")} ${esc(c.collecte_par || "?")}${
                c.par_delegation ? ` (${__("par délégation")})` : ""}`;
          const remise = (!c.validation_seule && Math.abs(c.ecart_remise || 0) >= 0.0005)
            ? ` · <span style="color:#c0392b">${__("écart de remise")} ${rcj_dt(c.ecart_remise)}</span>` : "";
          $b.css({ background: "#e6f4ea", borderColor: "#b7dfc2", borderLeftColor: "#1d6f42", color: "#1d6f42" })
            .html(`✅ ${__("Caisse validée")} — ${lien} · ${qui} · ${__("écart")} ${rcj_dt(ecart)}${remise}${
              c.pdf_url ? ` · <a href="${c.pdf_url}" target="_blank"><b>📄 ${__("PDF du comptage initial")}</b></a>` : ""}${
              c.apports_especes && c.echanges ? `<div style="white-space:pre-wrap">${esc(c.echanges)}</div>` : ""}`)
            .show();
          return;
        }
        // En attente de collecte / écart de remise / justifications contestées (double validation).
        if (c.statut === "Justification contestée") {
          $b.css({ background: "#fdecea", borderColor: "#e0b4b4", borderLeftColor: "#a93226", color: "#a93226" })
            .html(`📋 ${__("Justifications contestées par le responsable")} — ${lien}${
              c.mienne ? `<div style="margin-top:6px">
                  <button class="btn btn-xs btn-primary" data-rouvrir-comptage="${esc(c.name)}">✏️ ${__("Rouvrir et corriger mes justifications")}</button>
                </div>` : ` · ${__("en attente de")} ${esc(c.valide_par)}`}${
              c.echanges ? `<pre style="font-size:11px;margin:6px 0 0;white-space:pre-wrap">${esc(c.echanges)}</pre>` : ""}`)
            .show();
          return;
        }
        if (c.statut === "Écart de remise") {
          $b.css({ background: "#fdecea", borderColor: "#e0b4b4", borderLeftColor: "#a93226", color: "#a93226" })
            .html(`⚠️ ${__("Remise contestée")} — ${lien} · ${esc(c.collecte_par || "?")} ${__("a reçu")} <b>${
                rcj_dt(c.especes_recues)}</b> ${__("au lieu de")} <b>${rcj_dt(c.especes_remises)}</b>${
              c.mienne ? `<div style="margin-top:6px">
                  <button class="btn btn-xs btn-success" data-ecart="${esc(c.name)}" data-accepter="1">✅ ${__("Accepter le chiffre du responsable")}</button>
                  <button class="btn btn-xs btn-default" data-ecart="${esc(c.name)}" data-accepter="0" style="margin-left:6px">✋ ${__("Maintenir mon comptage")}</button>
                  <button class="btn btn-xs btn-primary" data-rouvrir-comptage="${esc(c.name)}" style="margin-left:6px">✏️ ${__("Rouvrir et recompter")}</button>
                </div>` : ` · ${__("en attente de la réponse de")} ${esc(c.valide_par)}`}${
              c.echanges ? `<pre style="font-size:11px;margin:6px 0 0;white-space:pre-wrap">${esc(c.echanges)}</pre>` : ""}`)
            .show();
          return;
        }
        $b.css({ background: "#fffbeb", borderColor: "#f59e0b", borderLeftColor: "#b45309", color: "#92400e" })
          .html(`⏳ ${__("Caisse comptée, en attente de collecte")} — ${lien} · ${__("comptée par")} ${esc(c.valide_par)} · ${
              __("espèces remises")} <b>${rcj_dt(c.especes_remises)}</b>${
            c.mienne
              ? ` · <button class="btn btn-xs btn-primary" data-rouvrir-comptage="${esc(c.name)}">✏️ ${__("Rouvrir et modifier")}</button>${
                  !c.tours_ecart ? ` <button class="btn btn-xs btn-default" data-annuler-comptage="${esc(c.name)}">🗑 ${__("Annuler")}</button>` : ""}`
              : ""}${c.echanges ? `<pre style="font-size:11px;margin:6px 0 0;white-space:pre-wrap">${esc(c.echanges)}</pre>` : ""}`)
          .show();
      },
    });
  }

  _afficher_collecte() {
    // Bandeau du responsable de collecte / délégué : caisses à collecter, passations ; et pour
    // chacun, ses remises contestées (même quand la page affiche une autre caisse). Depuis le
    // 06/10/2026 : les caisses qui ont eu une action sans être comptées, depuis la date de départ.
    const $b = $("#rcj-collecte-banner").hide().empty();
    $("#rcj-btn-collecte, #rcj-btn-passation, #rcj-btn-argent").hide();
    const date = $("#rcj-d2").val() || frappe.datetime.get_today();
    frappe.call({
      method: "customization_app.caisse_collecte.contexte",
      args: { date },
      callback: (r) => {
        const c = r.message || {};
        this._collecte = c;
        const esc = frappe.utils.escape_html;
        const bouts = [];
        if (c.argent_liquide) $("#rcj-btn-argent").show();
        if (c.role) {
          $("#rcj-btn-collecte").show();
          if (c.passations_a_remettre || c.passations_a_recevoir || c.role !== "titulaire") $("#rcj-btn-passation").show();
          if (c.a_collecter) bouts.push(`📥 <b>${c.a_collecter}</b> ${__("caisse(s) à collecter")} — <a href="#" data-ouvrir="collecte">${__("ouvrir la collecte")}</a>`);
          if (c.passations_a_recevoir) bouts.push(`🤝 <b>${c.passations_a_recevoir}</b> ${__("passation(s) à recevoir")} — <a href="#" data-ouvrir="passation">${__("ouvrir")}</a>`);
          if (c.passations_a_remettre) bouts.push(`🤝 ${__("votre passation est ouverte")} — <a href="#" data-ouvrir="passation">${__("remettre au responsable")}</a>`);
        }
        (c.mes_ecarts || []).forEach((e) => bouts.push(
          `⚠️ ${__("Remise contestée")} ${esc(e.caisse)} ${__("du")} ${esc(e.date)} : ${esc(e.collecte_par || "?")} ${__("a reçu")} <b>${
            rcj_dt(e.especes_recues)}</b> ${__("au lieu de")} <b>${rcj_dt(e.especes_remises)}</b>
           <button class="btn btn-xs btn-success" data-ecart="${esc(e.name)}" data-accepter="1" style="margin-left:6px">✅ ${__("Accepter")}</button>
           <button class="btn btn-xs btn-default" data-ecart="${esc(e.name)}" data-accepter="0" style="margin-left:4px">✋ ${__("Maintenir")}</button>`));
        (c.mes_justifs || []).forEach((j) => bouts.push(
          `📋 ${__("Justifications contestées")} — ${__("caisse")} ${esc(j.caisse)} ${__("du")} ${esc(frappe.datetime.str_to_user(j.date))}
           <button class="btn btn-xs btn-primary" data-rouvrir-justifs="${esc(j.name)}" data-caisse="${esc(j.caisse)}" data-date="${esc(j.date)}" style="margin-left:6px">✏️ ${__("Corriger")}</button>`));
        (c.mes_passations_ecart || []).forEach((p) => bouts.push(
          `⚠️ ${__("Passation contestée")} ${esc(p.name)} : ${__("reçu")} <b>${rcj_dt(p.especes_recues)}</b> ${__("au lieu de")} <b>${
            rcj_dt(p.total_especes)}</b> — <a href="#" data-ouvrir="passation">${__("répondre")}</a>`));
        const afficher = () => {
          if (!bouts.length) return;
          $b.html(bouts.map((x) => `<div style="margin:2px 0">${x}</div>`).join("")).show();
          $b.find("[data-ouvrir]").on("click", (e) => {
            e.preventDefault();
            const quoi = $(e.currentTarget).attr("data-ouvrir");
            (quoi === "collecte" ? rcj_collecte : quoi === "etat" ? rcj_etat_caisses : rcj_passation)(this);
          });
          $b.find("[data-compter-caisse]").on("click", (e) => {
            const $x = $(e.currentTarget);
            rcj_aller_caisse(this, $x.attr("data-compter-caisse"), $x.attr("data-date"), () => rcj_cloture(this));
          });
        };
        // Les jours passés jamais comptés (toute action, dette comprise) : le collecteur les voit
        // pour toutes les caisses, l'employé pour la sienne.
        frappe.call({
          method: "customization_app.caisse_collecte.etat_caisses", args: { date },
          callback: (re) => {
            const e = re.message || {};
            const retards = (e.a_regler || []).filter((x) => x.etat === "non_comptee");
            if (retards.length && e.restreint) {
              bouts.push(`❌ ${__("Votre caisse n'a pas été comptée depuis votre date de départ ({0}) :",
                [esc(frappe.datetime.str_to_user(e.mon_depart || e.debut))])}`);
              retards.slice(0, 5).forEach((x) => bouts.push(
                `&nbsp;&nbsp;• ${__("le")} <b>${esc(frappe.datetime.str_to_user(x.date))}</b> — ${esc(x.resume)}
                 <button class="btn btn-xs btn-primary" data-compter-caisse="${esc(x.caisse)}" data-date="${esc(x.date)}" style="margin-left:6px">📝 ${__("Compter")}</button>`));
              if (retards.length > 5) bouts.push(`&nbsp;&nbsp;• … ${__("et {0} autre(s) jour(s)", [retards.length - 5])} — <a href="#" data-ouvrir="etat">${__("voir l'état")}</a>`);
            } else if (retards.length) {
              // Groupé par date de départ : chaque caisse est comptée à partir de SA date de départ.
              const par_depart = {};
              retards.forEach((x) => {
                const dep = x.depart || e.debut;
                const g = (par_depart[dep] = par_depart[dep] || {});
                (g[x.caisse] = g[x.caisse] || []).push(frappe.datetime.str_to_user(x.date).slice(0, 5));
              });
              Object.keys(par_depart).sort().forEach((dep) => bouts.push(
                `❌ ${__("Pas comptées depuis la date de départ du {0}", [esc(frappe.datetime.str_to_user(dep))])} : ${
                  Object.keys(par_depart[dep]).map((k) => `<b>${esc(k)}</b> (${par_depart[dep][k].join(", ")})`).join(" · ")}`));
              bouts.push(`<a href="#" data-ouvrir="etat">📊 ${__("voir l'état des caisses")}</a>`);
            }
            afficher();
          },
          error: afficher,
        });
      },
    });
  }

  // ── Sélection de plusieurs caisses (demande du 26/11/2026) ───────────────────────────────────────────────────────
  // Une liste à cases : « Tous les employés », ou une, ou plusieurs caisses. `this._choix` : les noms cochés (null =
  // la caisse unique du <select> caché). Le comptage, lui, porte toujours sur UNE caisse (rcj_cloture le dit).
  _caisses_choisies() {
    if ((this._choix || []).length > 1) return this._choix.slice();
    const v = $("#rcj-employe").val() || "";
    return v ? [v] : [];
  }

  _brancher_caisses() {
    const $box = $("#rcj-caisses");
    const $liste = $box.find(".rcj-caisses-liste");
    const fermer = (appliquer) => {
      if (!$liste.is(":visible")) return;
      $liste.hide();
      if (!appliquer) return;
      const coches = $liste.find("input.rcj-caisse-cb:checked").toArray().map((x) => $(x).val());
      const avant = JSON.stringify(this._caisses_choisies());
      if (JSON.stringify(coches) === avant) return;
      if (coches.length > 1) {
        this._choix = coches;
        $("#rcj-employe").val("");
      } else {
        this._choix = null;
        const $sel = $("#rcj-employe");
        if (coches[0] && !$sel.find("option").filter(function () { return $(this).val() === coches[0]; }).length) {
          $sel.append($("<option>").val(coches[0]).text(coches[0]));
        }
        $sel.val(coches[0] || "");
      }
      this._fetch();
    };
    this._fermer_caisses = fermer;
    $box.on("click", ".rcj-caisses-btn", (e) => {
      e.preventDefault();
      if ($liste.is(":visible")) { fermer(true); return; }
      this._remplir_caisses();
      $liste.show();
    });
    // « Tous les employés » décoche les caisses ; une caisse cochée décoche « Tous ».
    $liste.on("change", "input.rcj-caisse-tous", (e) => {
      if (e.currentTarget.checked) $liste.find("input.rcj-caisse-cb").prop("checked", false);
      else if (!$liste.find("input.rcj-caisse-cb:checked").length) e.currentTarget.checked = true;
    });
    $liste.on("change", "input.rcj-caisse-cb", () => {
      $liste.find("input.rcj-caisse-tous").prop("checked", !$liste.find("input.rcj-caisse-cb:checked").length);
    });
    $liste.on("click", ".rcj-caisses-ok", (e) => { e.preventDefault(); fermer(true); });
    $liste.on("click", ".rcj-caisses-seul", (e) => {
      // « Seulement » : un clic, une caisse.
      e.preventDefault(); e.stopPropagation();
      $liste.find("input.rcj-caisse-cb").prop("checked", false);
      $(e.currentTarget).closest("label").find("input.rcj-caisse-cb").prop("checked", true);
      $liste.find("input.rcj-caisse-tous").prop("checked", false);
      fermer(true);
    });
    // Un clic ailleurs applique le choix.
    $(document).on("mousedown.rcj_caisses", (e) => {
      if ($liste.is(":visible") && !$(e.target).closest("#rcj-caisses").length) fermer(true);
    });
  }

  _remplir_caisses() {
    const esc = frappe.utils.escape_html;
    const noms = (this._data && this._data.employes) || [];
    const choisis = new Set(this._caisses_choisies());
    const restreint = !!(this._data && this._data.restreint);
    const lignes = noms.map((n) => `<label><input type="checkbox" class="rcj-caisse-cb" value="${esc(n)}" ${choisis.has(n) ? "checked" : ""}>
        <span style="flex:1">${esc(n)}</span>
        <a href="#" class="rcj-caisses-seul text-muted" style="font-size:11px">${__("seulement")}</a></label>`).join("");
    $("#rcj-caisses .rcj-caisses-liste").html(
      (restreint ? "" : `<label class="rcj-caisses-tous"><input type="checkbox" class="rcj-caisse-tous" ${choisis.size ? "" : "checked"}>
         ${__("Tous les employés")}</label>`)
      + lignes
      + `<div class="rcj-caisses-pied"><button type="button" class="btn btn-xs btn-primary rcj-caisses-ok">${__("Afficher")}</button></div>`);
  }

  _maj_libelle_caisses() {
    const choisis = this._caisses_choisies();
    const libelle = !choisis.length ? __("Tous les employés")
      : choisis.length === 1 ? choisis[0]
        : __("{0} caisses : {1}", [choisis.length, choisis.join(", ")]);
    $("#rcj-caisses .rcj-caisses-libelle").text(libelle);
    $("#rcj-caisses .rcj-caisses-btn").attr("title", libelle)
      .prop("disabled", !!(this._data && this._data.restreint) && ((this._data.employes || []).length <= 1));
    $("#rcj-caisse-nom").text(libelle);
  }

  _peupler_filtre_employe() {
    // La liste vient du serveur (tous les noms, même quand on filtre) ; la sélection
    // courante est conservée d'un rafraîchissement à l'autre.
    const $sel = $("#rcj-employe");
    const courant = this._data.employe || $sel.val() || "";
    const noms = this._data.employes || [];
    const cle = (this._data.restreint ? "R|" : "") + noms.join("|");
    if ($sel.data("peuple") !== cle) {
      $sel.data("peuple", cle);
      $sel.empty();
      // Vue restreinte (ni responsable de collecte, ni délégué en période) : sa caisse, rien d'autre.
      if (!this._data.restreint) $sel.append(`<option value="">${__("Tous les employés")}</option>`);
      noms.forEach((n) => $sel.append(
        `<option value="${frappe.utils.escape_html(n)}">${frappe.utils.escape_html(n)}</option>`));
    }
    $sel.val(courant);
    $sel.prop("disabled", !!this._data.restreint && noms.length <= 1);
    // La sélection que le serveur a retenue (une vue restreinte la ramène à sa caisse).
    const retenus = this._data.employes_choisis || [];
    this._choix = retenus.length > 1 ? retenus.slice() : null;
    if (retenus.length > 1) $sel.val("");
    this._maj_libelle_caisses();
  }

  _render() {
    this._render_warn_banner();
    this._render_kpis();
    this._render_employees();
    this._render_recap();
    this._render_anciens();
    this._render_depenses();
    if ($("#rcj-chart-section").is(":visible")) this._render_chart();
  }

  _render_warn_banner() {
    let orders = 0, count = 0;
    (this._data.employees || []).forEach(emp => {
      (emp.orders || []).forEach(o => {
        if (o.warnings && o.warnings.length) { orders += 1; count += o.warnings.length; }
      });
    });
    const $b = $("#rcj-warn-banner").empty();
    const sansCaisse = this._data.a_verifier || [];
    if (sansCaisse.length) {
      const esc = frappe.utils.escape_html;
      const lignes = sansCaisse.map(p => `<div>${esc(p.date || "")} · ${this._link("Payment Entry", p.name, true)}
        · ${esc(p.mode)} ${this._fmt(p.amount)} DT · ${esc(p.motif)}</div>`);
      $b.append(`<div class="rcj-warn-banner"><b>À vérifier · Paiements sans caisse, hors total</b>${lignes.join("")}</div>`);
    }
    const comptages = this._data.comptages || [];
    if (comptages.length) {
      const esc = frappe.utils.escape_html;
      const lignes = comptages.flatMap(c => {
        const detail = (titre, p) => `<div>${esc(c.caisse)} · ${esc(c.cloture)} · ${titre} · ${esc(p.name)} · ${esc(p.mode)} ${this._fmt(p.montant)} DT</div>`;
        return c.figes.map(p => detail("Au comptage", p)).concat(c.relus.map(p => detail("Relu, hors total", p)));
      });
      $b.append(`<div class="rcj-muted" style="padding:6px 0">Pour les journées comptées, les totaux des paiements reprennent le comptage. Les commandes et dépenses sont relues.
        ${lignes.length ? `<details><summary>Différences depuis le comptage</summary>${lignes.join("")}</details>` : ""}</div>`);
    }
    if (orders > 0) {
      $b.append(`<div class="rcj-warn-banner">⚠️ ${orders} commande(s) validée(s) avec incohérence (${count} avertissement(s)) : total des paiements ≠ Total TTC, ou total des BL ≠ total des factures. Repérez le ⚠️ dans le tableau et ouvrez « ▸ détail ».</div>`);
    }
  }

  // ── KPIs ────────────────────────────────────────────────────────────
  _render_kpis() {
    const recap = this._data.recap || {};
    const modes = this._ordered_modes(recap.modes || []);
    const $k = $("#rcj-kpis").empty();
    $k.append(this._kpi_card("Total encaissé", recap.grand_total || 0, "#2b4c7e",
      (recap.par_employe || []).length + " employé(s)"));
    modes.forEach(m => {
      const horsTotal = (recap.modes_non_encaisses || []).includes(m);
      $k.append(this._kpi_card(m, (recap.par_mode || {})[m] || 0, RCJ_KPI_BG[m] || "#5b6472",
        horsTotal ? "DT · hors total encaissé" : ""));
    });
    // La caisse dépense aussi : total des dépenses saisies, et solde espèces NET
    // (espèces encaissées − dépenses en espèces) — le liquide réellement en caisse.
    const dep = this._data.depenses || { total: 0, par_mode: {}, lignes: [] };
    if (dep.lignes.length) {
      $k.append(this._kpi_card("Dépenses caisse", dep.total, "#7b241c",
        dep.lignes.length + " dépense(s)"));
    }
    const esp_in = (recap.par_mode || {})["Espèces"] || 0;
    const esp_out = (dep.par_mode || {})["Espèces"] || 0;
    if (esp_in || esp_out) {
      $k.append(this._kpi_card("Solde espèces (net)", esp_in - esp_out, "#1d6f42",
        this._fmt(esp_in) + " reçus − " + this._fmt(esp_out) + " dépensés"));
    }
  }

  _kpi_card(label, value, bg, sub) {
    return `<div class="rcj-kpi" style="background:${bg};">
      <div class="lbl">${frappe.utils.escape_html(label)}</div>
      <div class="val">${this._fmt(value)}</div>
      <div class="sub">${sub ? frappe.utils.escape_html(sub) : "DT"}</div>
    </div>`;
  }

  // ── Employees ───────────────────────────────────────────────────────
  _render_employees() {
    const $c = $("#rcj-employees").empty();
    const emps = this._data.employees || [];
    // Une dette ou une visite décalée peut n’avoir aucune vente chez la personne qui a passé la carte.
    // Les pièces déjà visibles dans sa caisse restent sur leur ligne habituelle.
    const horsCommandes = new Map((this._data.cartes || []).map(p => [p.name, p]));
    const deja = (p, caisse) => {
      if (horsCommandes.get(p.name)?.caisse === caisse) horsCommandes.delete(p.name);
    };
    for (const e of emps) {
      for (const o of e.orders || []) {
        for (const p of [...(o.payments || []), ...(o.paiements_ailleurs || [])]) deja(p, e.employe);
      }
    }
    for (const p of this._data.anciens?.paiements || []) deja(p, p.saisi_par);
    if (horsCommandes.size) {
      $c.append(`<div class="rcj-recap" style="padding:10px;margin-bottom:12px">
        <b>${__("Cartes hors des commandes de cette caisse")}</b>
        ${rcj_html_tickets([...horsCommandes.values()], rcj_dt, true)}</div>`);
    }
    if (!emps.length && !horsCommandes.size) {
      $c.html('<div class="rcj-muted" style="padding:20px; text-align:center;">Aucune donnée pour cette période.</div>');
      return;
    }
    emps.forEach(emp => $c.append(this._emp_block(emp)));
  }

  _emp_block(emp) {
    const modes = this._ordered_modes(Object.keys(emp.totaux_par_mode || {}));
    const mtags = modes
      .filter(m => Math.abs(emp.totaux_par_mode[m]) > 0.001)
      .map(m => `<span class="mtag">${frappe.utils.escape_html(m)}: ${this._fmt(emp.totaux_par_mode[m])}</span>`)
      .join("");

    const rows = (emp.orders || []).map(o => this._order_rows(o, emp.employe)).join("");

    return `<div class="rcj-emp">
      <div class="rcj-emp-head">
        <span class="caret">▾</span>
        <span class="name">${frappe.utils.escape_html(emp.employe || "—")}</span>
        <span class="count">${emp.nb_commandes} cmd · ${this._fmt(emp.total)} DT</span>
        <span class="modes">${mtags}</span>
      </div>
      <div class="rcj-emp-body">
        <table class="rcj-tbl">
          <thead><tr>
            <th>Commande</th><th>Client</th><th>Date</th><th class="num">Total TTC</th>
            <th>Statut</th><th>Mode paiement</th><th>Info paiement</th>
            <th>Intervention</th><th>Statut tâche</th><th></th>
          </tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>`;
  }

  _destination_paiement(p) {
    const sous = p.compte_sous || {};
    if (sous.banque && p.mode === "Carte de crédit" && this._data?.cartes) return __("déjà en banque, rien dans le tiroir");
    if (sous.banque) return __("en banque, hors caisse");
    if (!sous.caisse) return __("hors caisse");
    const compte = __("compté chez {0}", [frappe.utils.escape_html(sous.caisse)]);
    return p.hors_periode ? `${compte} · ${__("hors période")}` : compte;
  }

  _order_rows(o, caisse) {
    const du_jour = (o.payments || []).filter(p => !p.hors_periode && !p.deja_compte && !p.hors_comptage);
    const modes = [...new Set(du_jour.map(p => p.mode).filter(Boolean))];
    let modeChips = modes.map(m => this._chip(m, RCJ_MODE[m])).join(" ");
    // Paiement entré dans CETTE caisse après son comptage du jour (commande rattachée à la tâche du technicien une
    // fois sa caisse comptée, 26/12/2026) : hors du total compté, il fait l'écart du comptage. Sans étiquette la
    // ligne affichait « — », comme si rien n'avait été payé.
    (o.payments || []).filter(p => p.hors_comptage && !p.hors_periode && !p.deja_compte).forEach(p => {
      modeChips += ` <span class="rcj-chip" style="background:#eceff1;color:#546e7a" title="${
        __("Hors du total compté : ce paiement est entré dans cette caisse après le comptage {0}.",
          [frappe.utils.escape_html(p.hors_comptage)])}">${frappe.utils.escape_html(p.mode || "?")} ${
        this._fmt(p.part != null ? p.part : p.amount)} · ${__("arrivé après le comptage")}</span>`;
    });
    if (!modeChips) modeChips = '<span class="rcj-empty">—</span>';
    (o.paiements_ailleurs || []).forEach(p => {
      modeChips += ` <span class="rcj-chip" style="background:#e8f0fb;color:#1d4e89">🔗 ${
        frappe.utils.escape_html(p.mode || "?")} ${this._fmt(p.part)} · ${this._destination_paiement(p)}</span>`;
    });
    (o.payments || []).filter(p => p.deja_compte && p.deja_compte.caisse !== caisse).forEach(p => {
      modeChips += ` <span class="rcj-chip">${this._destination_paiement({compte_sous: p.deja_compte})}</span>`;
    });
    const av = o.avance_anterieure || {};
    if (av.total) {
      modeChips += ` <span class="rcj-chip" style="background:#fff3cd;color:#8a6d1f"
        title="${__("Avance reçue avant la période — n'entre pas dans la caisse du jour")}">⏪ ${
        __("Avance")} ${this._fmt(av.total)} (${frappe.utils.escape_html((av.modes || []).join(", "))})</span>`;
    }
    const infos = [...new Set((o.payments || []).map(p => p.reference_no).filter(Boolean))];
    const infoTxt = infos.length ? frappe.utils.escape_html(infos.join(" · ")) : '<span class="rcj-empty">—</span>';

    const statut = o.status ? this._badge(o.status, RCJ_STATUS[o.status]) : "";
    const tstat = o.tache_status ? this._badge(o.tache_status, RCJ_TASK[o.tache_status]) : '<span class="rcj-empty">—</span>';

    const warns = o.warnings || [];
    const warnBadge = warns.length
      ? `<span class="rcj-warn" title="${frappe.utils.escape_html(warns.map(w => w.message).join(" | "))}">⚠️</span>`
      : "";

    const cls = ["rcj-order"];
    if (o.task_open) cls.push("open-task");
    if (o.alert) cls.push("alert-" + o.alert);
    if (warns.length) cls.push("has-warning");

    const main = `<tr class="${cls.join(" ")}">
      <td>${warnBadge}${this._link("Sales Order", o.sales_order, true)}</td>
      <td>${o.customer ? this._link("Customer", o.customer) : '<span class="rcj-empty">—</span>'}</td>
      <td class="rcj-muted">${o.date || ""}</td>
      <td class="num">${this._fmt(o.grand_total)}</td>
      <td>${statut}</td>
      <td>${modeChips}</td>
      <td style="font-size:11px;">${infoTxt}</td>
      <td>${o.intervention ? frappe.utils.escape_html(o.intervention) : '<span class="rcj-empty">—</span>'}</td>
      <td>${tstat}</td>
      <td><span class="rcj-more">▸ détail</span></td>
    </tr>`;

    const warnRow = warns.length
      ? `<tr class="rcj-order-warn"><td colspan="10"><div class="rcj-warn-line">${warns.map(w => `⚠️ ${frappe.utils.escape_html(w.message)}`).join("<br>")}</div></td></tr>`
      : "";

    const detail = `<tr class="rcj-detail" style="display:none;"><td colspan="10">
      <div class="rcj-detail-inner">
        <div>
          <h6>💳 Paiements — payé ${this._fmt(o.total_paid)} / ${this._fmt(o.grand_total)} DT</h6>
          ${this._payments_table(o.payments, o, caisse)}
        </div>
        <div>
          <h6>🚚 Bons de livraison</h6>
          ${this._doc_list(o.delivery_notes, "Delivery Note")}
          <h6 style="margin-top:10px;">🧾 Factures</h6>
          ${this._doc_list(o.sales_invoices, "Sales Invoice")}
        </div>
        <div>
          <h6>🛠️ Tâche</h6>
          ${this._task_detail(o)}
        </div>
      </div>
    </td></tr>`;

    return main + warnRow + detail;
  }

  _payments_table(pays, o, caisse) {
    const ailleurs = (o && o.paiements_ailleurs) || [];
    if ((!pays || !pays.length) && !ailleurs.length) return '<div class="rcj-empty">Aucun paiement</div>';
    pays = pays || [];
    const so = o && o.sales_order;
    // Une AVANCE reçue hors période reste visible (elle explique le solde de la
    // commande) mais grisée et marquée : elle ne compte pas dans la caisse du jour.
    // Un paiement déjà PRIS par la clôture d'une autre caisse ou d'un autre jour (25/11/2026) : visible, grisé, hors
    // des totaux de cette vue — il compte dans sa clôture à lui.
    const rows = pays.map(p => `<tr${p.hors_periode || p.deja_compte || p.hors_comptage ? ' style="opacity:.55"' : ""}>
      <td>${this._link("Payment Entry", p.name, true)}${this._saisi_par(p.auteur, caisse)}</td>
      <td class="rcj-muted">${p.date || ""}${p.hors_comptage ? " · relu, hors comptage" : ""}${p.hors_periode
        ? ' <span style="color:#b9770e;font-size:10px;font-weight:700">hors période</span>' : ""}${p.deja_compte
        ? ` <span style="color:#6c757d;font-size:10px;font-weight:700">${__("déjà compté : caisse de {0} du {1}", [
            frappe.utils.escape_html(p.deja_compte.caisse), frappe.datetime.str_to_user(p.deja_compte.date)])}</span>` : ""}${p.antidate
        ? ` <span style="color:#c0392b;font-size:10px;font-weight:700">⚠ saisi le ${
            frappe.datetime.str_to_user(p.creation_date)}</span>` : ""}</td>
      <td>${this._chip(p.mode || "?", RCJ_MODE[p.mode])}</td>
      <td class="num">${this._fmt(p.amount)}</td>
      <td style="font-size:10.5px;">${frappe.utils.escape_html(p.reference_no || "")}</td>
    </tr>${this._repartition_row(p, so)}`).join("");
    // La part de cette commande dans une pièce comptée sous une autre commande : visible, jamais comptée ici.
    const rows_ailleurs = ailleurs.map(p => {
      const sous = p.compte_sous || {};
      return `<tr style="opacity:.6">
      <td>${this._link("Payment Entry", p.name, true)}${this._saisi_par(p.auteur, caisse)}</td>
      <td colspan="2" style="font-size:10.5px;font-weight:700;color:#1d4e89">🔗 ${frappe.utils.escape_html(p.mode || "")}
        · ${this._destination_paiement(p)}${sous.commande ? " · " + this._link("Sales Order", sous.commande, true) : ""}</td>
      <td class="num">${this._fmt(p.part)}</td>
      <td style="font-size:10.5px;">${__("part de cette commande")}</td>
    </tr>`;
    }).join("");
    return `<table class="rcj-sub">
      <thead><tr><th>Réf.</th><th>Date</th><th>Mode</th><th class="num">Montant</th><th>Info</th></tr></thead>
      <tbody>${rows}${rows_ailleurs}</tbody></table>`;
  }

  // Le bureau peut saisir une intervention pour le technicien.
  _saisi_par(auteur, caisse) {
    if (!auteur || !caisse || auteur === caisse) return "";
    return `<div style="font-size:10px;color:#6c757d">${__("saisi par {0}", [frappe.utils.escape_html(auteur)])}</div>`;
  }

  // Une pièce qui règle plusieurs commandes ou factures (FM WATER PLUS, 16/12/2026) : sa répartition, sous sa ligne.
  _repartition_row(p, so) {
    const lignes = p.repartition || [];
    const non_affecte = parseFloat(p.non_affecte) || 0;
    const part = parseFloat(p.part), montant = parseFloat(p.amount) || 0;
    if (lignes.length < 2 && !(non_affecte > 0.0005) && !(Math.abs((isNaN(part) ? montant : part) - montant) > 0.0005)) return "";
    const morceaux = lignes.map(l => {
      const ici = (l.commandes || []).includes(so);
      return `${this._fmt(l.montant)} ${this._link(l.doctype, l.name, true)}${
        l.date ? ` <span class="rcj-muted">(${frappe.datetime.str_to_user(l.date)})</span>` : ""}${
        ici ? ` <b>${__("cette commande")}</b>` : ""}`;
    });
    if (non_affecte > 0.0005) morceaux.push(`${this._fmt(non_affecte)} ${__("non affecté")}`);
    return `<tr><td colspan="5" style="font-size:10.5px;color:#1d4e89;padding-left:16px">↳ ${
      __("Cette pièce de {0} règle :", [this._fmt(montant)])} ${morceaux.join(" + ")}</td></tr>`;
  }

  _doc_list(list, doctype) {
    if (!list || !list.length) return '<div class="rcj-empty">Aucun</div>';
    return list.map(d =>
      `<div style="display:flex; justify-content:space-between; gap:8px; padding:2px 0;">
        <span>${this._link(doctype, d.name, true)}</span>
        <span class="num" style="color:#555;">${this._fmt(d.grand_total)}</span>
      </div>`).join("");
  }

  _task_detail(o) {
    if (!o.tache_reference && !o.tache_employee) return '<div class="rcj-empty">Aucune tâche liée</div>';
    let html = "";
    if (o.tache_reference) html += `<div style="padding:2px 0;">Réf : ${this._link("Tache de travail", o.tache_reference, true)}</div>`;
    if (o.tache_employee) html += `<div style="padding:2px 0;">Employé : ${frappe.utils.escape_html(o.tache_employee)}</div>`;
    if (o.intervention) html += `<div style="padding:2px 0;">Intervention : ${frappe.utils.escape_html(o.intervention)}</div>`;
    return html;
  }

  // ── Recap ───────────────────────────────────────────────────────────
  _render_recap() {
    const recap = this._data.recap || {};
    const modes = this._ordered_modes(recap.modes || []);
    const $c = $("#rcj-recap").empty();
    const list = recap.par_employe || [];
    if (!list.length) {
      $c.html('<div class="rcj-muted" style="padding:16px; text-align:center;">Aucun encaissement.</div>');
      return;
    }

    const has_anciens = ((this._data.anciens || {}).paiements || []).length > 0;
    const head = `<tr><th>Employé</th>${modes.map(m => `<th>${frappe.utils.escape_html(m)}${
      (recap.modes_non_encaisses || []).includes(m) ? " (hors total)" : ""}</th>`).join("")}<th>Total encaissé</th></tr>`;
    const body = list.map(e => `<tr>
      <td>${frappe.utils.escape_html(e.employe)}
        ${e.anciens ? `<div style="font-size:10.5px;color:#8a4b1f;">dont hors commandes affichées · ${this._fmt(e.anciens)}</div>` : ""}</td>
      ${modes.map(m => `<td>${this._recap_cell(e.par_mode[m], m)}</td>`).join("")}
      <td style="font-weight:700;">${this._fmt(e.total)}</td>
    </tr>`).join("");
    const totals = `<tr class="total-row">
      <td>TOTAL</td>
      ${modes.map(m => `<td>${this._fmt((recap.par_mode || {})[m] || 0)}</td>`).join("")}
      <td>${this._fmt(recap.grand_total || 0)}</td>
    </tr>`;

    $c.html(`<div class="rcj-recap">
      <div class="rcj-recap-head">🧾 Encaissements par employé et par mode${has_anciens ? " — paiements hors commandes affichées inclus" : ""}</div>
      <div style="overflow-x:auto;">
        <table class="rcj-recap-tbl">
          <thead>${head}</thead>
          <tbody>${body}${totals}</tbody>
        </table>
      </div>
    </div>`);
  }

  // ── Paiements encaissés sur la période mais hors commandes du rapport
  //    (= règlements d'anciennes commandes) — données de get_data().anciens
  _render_anciens() {
    const esc = frappe.utils.escape_html;
    const anciens = this._data.anciens || {};
    const rows = anciens.paiements || [];
    const $c = $("#rcj-anciens").empty();
    if (!rows.length) return;

    const par_mode = Object.entries(anciens.par_mode || {})
      .map(([m, v]) => `${esc(m)} : <b>${this._fmt(v)}</b>`).join(" · ");

    const body = rows.map(p => {
      const mode_style = RCJ_MODE[p.mode] || { bg: "#eee", fg: "#333" };
      const exclu = !!p.exclu || !!p.deja_compte || !!p.hors_comptage;
      const pieces = (p.pieces || []).length
        ? p.pieces.map(x =>
            `<a href="/app/${frappe.router.slug(x.doctype)}/${encodeURIComponent(x.name)}" target="_blank">${esc(x.name)}</a>` +
            (x.date ? ` <span class="rcj-muted">(${frappe.datetime.str_to_user(x.date)})</span>` : "") +
            ((p.pieces || []).length > 1 && x.montant ? ` <b>${this._fmt(x.montant)}</b>` : "")
          ).join("<br>")
        : '<span class="rcj-empty">aucune pièce liée</span>';
      return `<tr${exclu ? ' style="opacity:.5"' : ""}>
        <td style="white-space:nowrap">${p.date ? frappe.datetime.str_to_user(p.date) : "—"}
          ${p.antidate ? `<br><span style="color:#c0392b;font-size:11px">⚠ saisi le ${frappe.datetime.str_to_user(p.creation_date)}</span>` : ""}</td>
        <td>${esc(p.saisi_par || "")}${p.tache_technicien ? "" : this._saisi_par(p.saisi_par_reel, p.saisi_par)}${p.tache_technicien ? `<div style="font-size:10.5px;color:#8a4b1f">${__("validé par le système : rangé chez le technicien de la tâche {0}", [esc(p.tache_technicien)])}</div>` : ""}</td>
        <td>${esc(p.customer_name || "")}</td>
        <td><span class="rcj-badge" style="background:${mode_style.bg};color:${mode_style.fg}">${esc(p.mode)}</span></td>
        <td>${esc(p.compte || "")}</td>
        <td style="text-align:right;font-weight:700">${this._fmt(p.amount)}</td>
        <td>${esc(p.reference_no || "")}</td>
        <td>${p.fige ? `${esc(p.name)}<br>Au comptage · ${esc(p.fige)}`
          : `<a href="/app/payment-entry/${encodeURIComponent(p.name)}" target="_blank">${esc(p.name)}</a>`}${
          p.hors_comptage ? "<br>Relu, hors comptage" : ""}${
          p.exclu ? '<br><span class="rcj-chip" style="background:#e2e3e5;color:#41464b">exclu de la caisse</span>' : ""}${
          p.deja_compte ? `<br><span class="rcj-chip" style="background:#e2e3e5;color:#41464b">${__("déjà compté : caisse de {0} du {1}", [
            esc(p.deja_compte.caisse), frappe.datetime.str_to_user(p.deja_compte.date)])}</span>` : ""}${
          p.repris ? `<br><span class="rcj-chip" style="background:#fff3cd;color:#8a6d1f">${p.repris.deplace
            ? __("compté dans cette clôture ({0}) ; le rapport le range aujourd'hui ailleurs", [esc(p.repris.cloture || "")])
            : __("repris : saisi après le comptage de son jour")}</span>` : ""}</td>
        <td>${pieces}</td>
        <td>${p.vente_collegue || p.fige || p.hors_comptage || p.deja_compte ? "—" : `<button class="btn btn-xs ${exclu ? "btn-default" : "btn-warning"} rcj-exclure"
              data-pe="${esc(p.name)}" data-exclure="${exclu ? 0 : 1}"
              title="${exclu ? __("Réintégrer dans les totaux de la caisse")
                             : __("Écarter des totaux (correction de saisie)")}">${
              exclu ? __("Réintégrer") : __("Exclure")}</button>`}</td>
      </tr>`;
    }).join("");

    $c.html(`<div class="rcj-recap" style="border-color:#c98a2b;">
      <div class="rcj-recap-head" style="background:linear-gradient(90deg,#8a4b1f,#c96f2b);">
        💰 Paiements hors des commandes de cette caisse (${rows.length})
        <span style="float:right">Total : ${this._fmt(anciens.total || 0)}</span>
      </div>
      <div style="padding:8px 16px;font-size:12.5px;background:#fff6ec;color:#7a4b10;">
        Paiements retenus en dehors des commandes affichées. ${par_mode}
      </div>
      <div style="overflow-x:auto;">
        <table class="rcj-recap-tbl">
          <thead><tr>
            <th style="text-align:left">Date</th><th style="text-align:left">Caisse</th>
            <th style="text-align:left">Client</th><th style="text-align:left">Mode</th>
            <th style="text-align:left">Compte</th><th>Montant</th>
            <th style="text-align:left">Référence</th><th style="text-align:left">Paiement</th>
            <th style="text-align:left">Ancienne(s) pièce(s)</th><th></th>
          </tr></thead>
          <tbody>${body}</tbody>
        </table>
      </div>
    </div>`);
  }

  _recap_cell(v, mode) {
    v = parseFloat(v) || 0;
    if (!v) return '<span class="rcj-empty">—</span>';
    const c = RCJ_MODE[mode] || { fg: "#333" };
    return `<span style="color:${c.fg}; font-weight:600;">${this._fmt(v)}</span>`;
  }

  // ── Chart ───────────────────────────────────────────────────────────
  _toggle_chart() {
    const $s = $("#rcj-chart-section");
    if ($s.is(":visible")) { $s.hide(); return; }
    $s.show();
    this._render_chart();
  }

  _render_chart() {
    const recap = this._data.recap || {};
    const modes = this._ordered_modes(recap.modes || []);
    const list = recap.par_employe || [];
    if (!list.length) { $("#rcj-chart").html('<div class="rcj-muted">Aucune donnée.</div>'); return; }
    const labels = list.map(e => e.employe);
    const datasets = modes.map(m => ({
      name: m,
      values: list.map(e => parseFloat(e.par_mode[m]) || 0),
      chartType: "bar",
    }));
    $("#rcj-chart").empty();
    new frappe.Chart("#rcj-chart", {
      data: { labels, datasets },
      type: "bar",
      height: 300,
      barOptions: { stacked: 1 },
      colors: modes.map(m => RCJ_KPI_BG[m] || "#888"),
      tooltipOptions: { formatTooltipY: v => this._fmt(v) + " DT" },
      axisOptions: { shortenYAxisNumbers: 1 },
    });
  }

  // ── Interactions ────────────────────────────────────────────────────
  _toggle_all() {
    this._all_collapsed = !this._all_collapsed;
    $(".rcj-emp").toggleClass("collapsed", this._all_collapsed);
    $("#rcj-toggle-all").text(this._all_collapsed ? "Tout déplier" : "Tout replier");
  }

  // ── Helpers ─────────────────────────────────────────────────────────
  _ordered_modes(modes) {
    const set = new Set(modes);
    const ordered = RCJ_MODE_ORDER.filter(m => set.has(m));
    modes.forEach(m => { if (ordered.indexOf(m) === -1) ordered.push(m); });
    return ordered;
  }

  _chip(text, c) {
    c = c || { bg: "#eef1f5", fg: "#555" };
    return `<span class="rcj-chip" style="background:${c.bg}; color:${c.fg};">${frappe.utils.escape_html(text)}</span>`;
  }
  _badge(text, c) {
    c = c || { bg: "#eef1f5", fg: "#555" };
    return `<span class="rcj-badge" style="background:${c.bg}; color:${c.fg};">${frappe.utils.escape_html(text)}</span>`;
  }
  _link(doctype, name, modal) {
    if (!name) return "";
    if (modal) {
      return `<a href="#" class="rcj-doc-link" data-dt="${frappe.utils.escape_html(doctype)}" data-dn="${frappe.utils.escape_html(name)}" style="font-weight:600;">${frappe.utils.escape_html(name)} 🔍</a>`;
    }
    const slug = frappe.router.slug ? frappe.router.slug(doctype) : doctype.toLowerCase().replace(/ /g, "-");
    return `<a href="/app/${slug}/${encodeURIComponent(name)}" target="_blank" style="font-weight:600;">${frappe.utils.escape_html(name)}</a>`;
  }
  _fmt(val) {
    const n = parseFloat(val) || 0;
    return n.toLocaleString("fr-TN", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
  }
  _loading(show) {
    $("#rcj-loading").css("display", show ? "flex" : "none");
  }
}

// ⚠️ LE SYMBOLE « د.ت » EST ÉCRIT DE DROITE À GAUCHE. Collé à un chiffre, l'algorithme
// bidirectionnel du navigateur absorbe ce chiffre dans le sens inverse et le déplace :
// « 1 colis pour 687.885 د.ت, 1 paiement(s) » s'affichait « 1 colis pour 1 687.885 د.ت
// paiement(s) » (constat en prod le 16/09/2026) — un montant faux à la lecture, sur un
// dialogue qui demande de confirmer une écriture comptable. Les isolants Unicode FSI/PDI
// enferment le montant : il garde son sens, le texte autour garde le sien.
function rcj_dt(valeur) {
  return "\u2068" + format_currency(valeur, "TND") + "\u2069";
}

// ── Pièces papier : avertissements OpenAI et code de dispense ────────────────
// Après tout enregistrement d'un chèque / d'une traite avec photo, le serveur
// rend des AVERTISSEMENTS (numéro ou montant lus ≠ saisis). L'opération est déjà
// faite : on informe, l'employé tranche. Le champ « Code sans photo » lève
// l'obligation de photo (code dans Config Cloture Tache, trace nominative).
function rcj_afficher_avertissements(res, titre) {
  const avert = (res && res.avertissements) || [];
  if (!avert.length) return;
  frappe.msgprint({
    title: titre || __("Vérification des photos"), indicator: "orange",
    message: `<ul style="margin:6px 0 0 18px">${avert.map((a) =>
        `<li>${frappe.utils.escape_html(a)}</li>`).join("")}</ul>
      <div class="text-muted" style="font-size:11px">${
        __("Simple avertissement : contrôlez la pièce — l'opération est déjà enregistrée.")}</div>`,
  });
}
// ⚠️ PAS un champ « Password » : le navigateur y collerait le mot de passe enregistré du
// site (et l'e-mail dans le champ texte qui précède), et Frappe y ajoute sa jauge de
// robustesse. Un champ texte MASQUÉ PAR CSS, sans autocomplétion, suffit : le code n'est
// pas un mot de passe, c'est une clé courte de dispense.
function rcj_champ_code_sans_photo(depends_on) {
  return { fieldtype: "Data", fieldname: "code_sans_photo",
           label: __("Code sans photo (chèque / traite)"),
           description: __("Saisi et correct, la photo de la pièce n'est plus exigée. Chaque usage est tracé."),
           depends_on: depends_on || undefined };
}
function rcj_masquer_code(d) {
  const f = d.fields_dict && d.fields_dict.code_sans_photo;
  if (!f || !f.$input) return;
  f.$input.attr({ autocomplete: "off", autocorrect: "off", autocapitalize: "off",
                  spellcheck: "false", name: "rcj-code-" + Math.random().toString(36).slice(2),
                  placeholder: "••••" })
    .css({ "-webkit-text-security": "disc", "text-security": "disc" });
  // Les champs de numéro ne sont pas des identifiants : on le dit au navigateur.
  d.$wrapper.find("input[data-fieldname=n_cheque], input[data-fieldname=n_piece]")
    .attr("autocomplete", "off");
}

// ── Encaissement des anciennes dettes ────────────────────────────────────────
// Le serveur (customization_app.caisse_encaissement_dettes) construit l'allocation
// sur la SÉLECTION de l'employé (dettes en FIFO par date, paiements dans l'ordre
// de saisie), plafonne le total à la somme sélectionnée, exige numéro + banque +
// photo pour chaque chèque (7 chiffres) et chaque traite bancaire, puis passe par
// l'Outil d'encaissement (échéanciers, reliquat, paiements). PLUSIEURS pièces
// peuvent couvrir la même sélection : chaque ligne devient son propre paiement.
// Carte de crédit (ticket TPE) et Virement (référence bancaire) — demande
// utilisateur 16/09/2026 : l'argent va directement en banque, la référence
// est obligatoire, la photo facultative (aucun papier à remettre).
function rcj_encaissement_dettes(rapport, technicien = false) {
  const API = "customization_app.caisse_encaissement_dettes";
  const PAPIER = ["Chèque", "Traite bancaire"];
  const MODES = ["Espèces", ...PAPIER];
  if (!technicien) MODES.push("Carte de crédit", "Virement");
  const RX_NUMERO = { "Chèque": /^\d{7}$/, "Traite bancaire": /^\d{4,20}$/,
                      "Carte de crédit": /^[A-Za-z0-9/-]{3,30}$/, "Virement": /^[A-Za-z0-9/-]{3,30}$/ };
  const PLACEHOLDER = { "Chèque": __("7 chiffres"), "Traite bancaire": __("N° traite"),
                        "Carte de crédit": __("N° ticket TPE"), "Virement": __("Réf. virement") };
  // Même contrôle des pièces au bureau et sur téléphone. Le bureau seul peut lever la photo.
  function erreur_paiements(paiements, dispense = false) {
    if (!paiements.length) return __("Ajoutez au moins un paiement.");
    const doublons = new Set();
    for (const [i, p] of paiements.entries()) {
      const no = __("Paiement {0}", [i + 1]);
      if (!(p.montant > 0)) return __("{0} : le montant doit être positif.", [no]);
      if (p.mode === "Espèces") continue;
      const num = (p.n_piece || "").trim();
      if (!RX_NUMERO[p.mode].test(num)) {
        if (p.mode === "Chèque") return __("{0} : le numéro de chèque doit comporter exactement 7 chiffres.", [no]);
        if (p.mode === "Traite bancaire") return __("{0} : le numéro de traite doit comporter de 4 à 20 chiffres.", [no]);
        return __("{0} : {1} obligatoire (3 à 30 lettres ou chiffres).", [no, PLACEHOLDER[p.mode]]);
      }
      if (p.mode === "Chèque" && !(p.banque || "").trim()) {
        return __("{0} : pour un chèque, la banque est obligatoire.", [no]);
      }
      if (PAPIER.includes(p.mode) && !p.photo && !dispense) {
        return technicien ? __("{0} : prenez la photo de la pièce.", [no])
          : __("{0} : prenez la photo de la pièce avant d'encaisser (ou saisissez le code sans photo).", [no]);
      }
      const cle = p.mode + "|" + num + "|" + p.banque;
      if (doublons.has(cle)) return __("{0} : le numéro {1} ({2}) est saisi deux fois.", [no, num, p.banque]);
      doublons.add(cle);
    }
    return "";
  }

  if (technicien) return rcj_dette_technicien(rapport, API, MODES, erreur_paiements);

  let etat = { total: 0, banques: [], dettes: [], paiements: [] };

  const d = new frappe.ui.Dialog({
    title: __("Encaissement de dettes"),
    size: "large",
    fields: [
      {
        fieldtype: "Link", fieldname: "client", options: "Customer",
        label: __("Client (nom ou n° de téléphone)"), reqd: 1,
        get_query: () => ({ query: API + ".recherche_client" }),
        onchange: () => charger(),
      },
      { fieldtype: "HTML", fieldname: "liste" },
      { fieldtype: "Section Break", label: __("Paiements reçus") },
      { fieldtype: "HTML", fieldname: "paiements_zone" },
      rcj_champ_code_sans_photo(),
    ],
    primary_action_label: __("Encaisser"),
    primary_action(v) {
      const dispense = !!(v.code_sans_photo || "").trim();
      const choisies = selection();
      const total_sel = choisies.reduce((s, x) => s + x.montant, 0);
      if (!choisies.length) {
        frappe.msgprint(__("Sélectionnez au moins une dette."));
        return;
      }
      const erreur = erreur_paiements(etat.paiements, dispense);
      if (erreur) {
        frappe.msgprint(erreur);
        return;
      }
      const total = etat.paiements.reduce((s, p) => s + (p.montant || 0), 0);
      if (total > total_sel + 0.001) {
        frappe.msgprint(__("Le total des paiements dépasse la somme des dettes sélectionnées ({0}).",
          [rcj_dt(total_sel)]));
        return;
      }
      // UN SEUL GESTE (décision utilisateur 09/09/2026) : le serveur crée ET valide
      // l'encaissement dans la même transaction. Plus de confirmation intermédiaire,
      // donc plus jamais de brouillon abandonné — en cas d'échec, il ne reste rien.
      // ⚠️ `soumettre` est passé EXPLICITEMENT : le défaut du serveur reste l'ancien
      // enchaînement en deux temps, pour les dialogues restés ouverts au déploiement.
      frappe.call({
        method: API + ".encaisser",
        args: { client: v.client, soumettre: 1, code_sans_photo: v.code_sans_photo || null,
                paiements: JSON.stringify(etat.paiements.map((p) => ({
                  mode: p.mode, montant: p.montant, n_piece: p.n_piece,
                  banque: p.banque, photo: p.photo, photo_nom: p.photo_nom }))),
                dettes: JSON.stringify(choisies.map((x) => x.paiement)) },
        freeze: true, freeze_message: __("Encaissement…"),
        callback: (r) => resultat(r.message),
      });
    },
  });

  // Le Link du dialogue n'a pas de document. Comparer à l'identifiant déjà
  // validé pour que le change natif puis le blur suivant l'autocomplétion
  // ne relancent pas charger() au premier clic sur le mode de paiement.
  const champClient = d.fields_dict.client;
  champClient.get_model_value = () => champClient.value;

  function selection() {
    const cochees = [];
    d.fields_dict.liste.$wrapper.find("input.rcj-dette:checked").each(function () {
      const nom = $(this).attr("data-pe");
      const x = etat.dettes.find((dd) => dd.paiement === nom);
      if (x) cochees.push(x);
    });
    return cochees;
  }

  function maj_total_selection() {
    const t = selection().reduce((s, x) => s + x.montant, 0);
    d.fields_dict.liste.$wrapper.find(".rcj-total-sel")
      .text(rcj_dt(t));
  }

  function lien_commande(x) {
    if (!x.commande) return "—";
    if (!x.commande_doctype) return frappe.utils.escape_html(x.commande);
    const slug = frappe.router.slug(x.commande_doctype);
    return `<a href="/app/${slug}/${encodeURIComponent(x.commande)}" target="_blank">${
      frappe.utils.escape_html(x.commande)}</a>`;
  }

  function charger() {
    const client = d.get_value("client");
    d.fields_dict.liste.$wrapper.empty();
    etat.dettes = []; etat.total = 0;
    if (!client) return;
    frappe.call({
      method: API + ".dettes_client", args: { client },
      callback: (r) => {
        if (d.get_value("client") !== client) return;
        const m = r.message || { dettes: [], total: 0, banques: [] };
        etat.dettes = m.dettes || []; etat.total = m.total || 0;
        // Les banques alimentent les selects des lignes de paiement (plus de champ
        // « banque » au niveau du dialogue depuis le multi-pièces).
        if (m.banques && m.banques.length) etat.banques = m.banques;
        // Une dette dont la commande (ou la facture) est ANNULÉE n'est pas encaissable :
        // le paiement porterait un lien vers un document annulé et Frappe le refuse
        // (« Impossible de lier le document annulé »), après coup. On la montre grisée
        // avec son motif — décocher ne suffirait pas, il ne faut pas pouvoir la cocher.
        const encaissable = (x) => x.encaissable !== false;
        // Le document qui bloque n'est pas toujours celui affiché en face de la dette :
        // une dette facturée montre sa FACTURE, alors que c'est sa COMMANDE d'origine
        // qui est annulée. On le nomme dès qu'il diffère.
        const motif = (x) => (x.motif || "") + (x.document_bloquant
          && x.document_bloquant !== x.commande ? ` (${x.document_bloquant})` : "");
        const total_encaissable = etat.dettes.filter(encaissable)
          .reduce((s, x) => s + x.montant, 0);
        const lignes = etat.dettes.map((x) => {
          const bloquee = !encaissable(x);
          return `
          <tr style="${bloquee ? "opacity:.6" : ""}">
              <td style="text-align:center"><input type="checkbox" class="rcj-dette"
                     ${bloquee ? "disabled" : "checked"}
                     data-pe="${frappe.utils.escape_html(x.paiement)}"></td>
              <td>${frappe.utils.escape_html(x.paiement)}</td>
              <td>${lien_commande(x)}${bloquee ? `<br><span class="text-danger"
                    style="font-size:11px">${frappe.utils.escape_html(motif(x))}</span>` : ""}</td>
              <td style="text-align:right">${x.commande_ttc
                ? rcj_dt(x.commande_ttc) : "—"}</td>
              <td>${x.commande_date ? frappe.datetime.str_to_user(x.commande_date) : "—"}</td>
              <td>${frappe.datetime.str_to_user(x.date)}</td>
              <td style="text-align:right">${rcj_dt(x.montant)}</td></tr>`;
        }).join("");
        d.fields_dict.liste.$wrapper.html(etat.dettes.length ? `
          <div style="overflow-x:auto">
          <table class="table table-bordered" style="margin-top:8px;font-size:12px;min-width:640px">
            <thead><tr><th></th><th>${__("Dette")}</th><th>${__("Commande")}</th>
                       <th style="text-align:right">${__("TTC commande")}</th>
                       <th>${__("Date commande")}</th>
                       <th>${__("Date dette")}</th>
                       <th style="text-align:right">${__("Montant dû")}</th></tr></thead>
            <tbody>${lignes}</tbody>
            <tfoot>
              <tr><th colspan="6">${__("Total des dettes")}</th>
                  <th style="text-align:right">${rcj_dt(m.total)}</th></tr>
              <tr><th colspan="6">${__("Total sélectionné")}</th>
                  <th style="text-align:right" class="rcj-total-sel">${
                    rcj_dt(total_encaissable)}</th></tr>
            </tfoot>
          </table></div>
          <div class="text-muted" style="font-size:11px">${
            __("Décochez une dette pour l'écarter — l'allocation suit la sélection (FIFO par date de commande).")}</div>
          ${etat.dettes.some((x) => !encaissable(x)) ? `<div class="text-danger" style="font-size:11px">${
            __("Les dettes grisées ne sont pas encaissables : leur document est annulé et ne peut plus recevoir de paiement.")}</div>` : ""}`
          : `<div class="text-muted" style="margin-top:8px">${
            __("Aucune dette encaissable pour ce client.")}</div>`);
        $('<button type="button" class="btn btn-default btn-sm rcj-creer-traite">')
          .text(__("🖨 Créer une traite")).prependTo(d.fields_dict.liste.$wrapper)
          .on("click", () => window.aw_traites.client(client, etat.paiements, selection(), etat.total));
        d.fields_dict.liste.$wrapper.find("input.rcj-dette")
          .on("change", () => { maj_total_selection(); maj_total_paiements(); });
        // Une seule ligne Espèces préremplie au total ENCAISSABLE (les dettes grisées
        // ne sont pas cochées) : le cas le plus fréquent reste à un clic, les pièces
        // multiples s'ajoutent par le bouton.
        etat.paiements = [{ mode: "Espèces", montant: total_encaissable, n_piece: "",
                            banque: "", photo: null, photo_nom: null }];
        render_paiements();
      },
    });
  }

  function ligne_de(el) {
    return etat.paiements[parseInt($(el).closest("tr").attr("data-i"), 10)];
  }

  function options_banque(banque) {
    return ["", ...etat.banques].map((x) =>
      `<option ${x === banque ? "selected" : ""}>${frappe.utils.escape_html(x)}</option>`).join("");
  }

  // Garder le sélecteur actif, le montant et les autres lignes en place pendant le choix.
  function maj_champs_mode($ligne, p) {
    const piece = p.mode !== "Espèces";
    const esc = frappe.utils.escape_html;
    $ligne.find(".rcj-p-date").html(p.mode === "Traite bancaire" ? `
      <label class="small" style="display:block;margin:4px 0 0">${__("Échéance pour l’impression")}
        <input type="date" class="form-control input-sm rcj-p-echeance" value="${esc(p.echeance || "")}">
      </label>` : "");
    $ligne.find(".rcj-p-piece").html(piece ? `
      <input type="text" autocomplete="off" class="form-control input-sm rcj-p-numero"
             placeholder="${esc(PLACEHOLDER[p.mode] || "")}" value="${esc(p.n_piece || "")}">` : "—");
    $ligne.find(".rcj-p-etablissement").html(piece && p.mode !== "Carte de crédit" ? `
      <select class="form-control input-sm rcj-p-banque">${options_banque(p.banque)}</select>` : "—");
    $ligne.find(".rcj-p-justificatif").html(piece ? `
      <button type="button" class="btn btn-default btn-xs rcj-p-photo">📷</button>
      <span class="text-muted" style="font-size:11px">${p.photo
        ? `<a href="#" class="rcj-p-voir">✓ ${esc(p.photo_nom || "photo")}</a>`
        : (PAPIER.includes(p.mode) ? __("requise") : __("facultative"))}</span>
      <input type="file" accept="image/*,application/pdf" style="display:none">` : "—");
  }

  function render_paiements() {
    const $z = d.fields_dict.paiements_zone.$wrapper;
    const lignes = etat.paiements.map((p, i) => `
      <tr data-i="${i}">
        <td><select class="form-control input-sm rcj-p-mode">${MODES.map((m) =>
          `<option ${m === p.mode ? "selected" : ""}>${m}</option>`).join("")}</select>
          <div class="rcj-p-date"></div></td>
        <td><input type="number" step="0.001" min="0" class="form-control input-sm rcj-p-montant"
                   value="${p.montant || ""}"></td>
        <td class="rcj-p-piece"></td>
        <td class="rcj-p-etablissement"></td>
        <td class="rcj-p-justificatif" style="overflow-wrap:anywhere"></td>
        <td><button type="button" class="btn btn-default btn-xs rcj-p-suppr">✕</button></td>
      </tr>`).join("");
    $z.html(`
      <div style="overflow-x:auto">
      <table class="table table-bordered" style="table-layout:fixed;min-width:710px;font-size:12px;margin:4px 0 6px">
        <thead><tr><th style="width:160px">${__("Mode")}</th>
                   <th style="width:17%;text-align:right">${__("Montant")}</th>
                   <th style="width:18%">${__("N° pièce")}</th>
                   <th>${__("Banque")}</th>
                   <th style="width:124px">${__("Photo")}</th><th style="width:48px"></th></tr></thead>
        <tbody>${lignes}</tbody>
      </table></div>
      <button type="button" class="btn btn-default btn-sm rcj-p-ajouter">＋ ${
        __("Ajouter un paiement")}</button>
      <span class="rcj-p-total text-muted" style="margin-left:12px"></span>`);

    const $corps = $z.find("tbody");
    $corps.find("tr").each((i, tr) => maj_champs_mode($(tr), etat.paiements[i]));
    $z.find(".rcj-p-mode").on("change", function () {
      const p = ligne_de(this);
      p.mode = $(this).val();
      maj_champs_mode($(this).closest("tr"), p);
    });
    $z.find(".rcj-p-montant").on("input", function () {
      const p = ligne_de(this);
      p.montant = parseFloat($(this).val()) || 0;
      p.saisi = true; // distinguer la saisie du total prérempli avant le choix des dettes
      maj_total_paiements();
    });
    $corps.on("change", ".rcj-p-echeance", function () { ligne_de(this).echeance = $(this).val(); });
    $corps.on("input", ".rcj-p-numero", function () { ligne_de(this).n_piece = $(this).val(); });
    $corps.on("change", ".rcj-p-banque", function () { ligne_de(this).banque = $(this).val(); });
    $corps.on("click", ".rcj-p-photo", function () {
      $(this).closest("td").find("input[type=file]").trigger("click");
    });
    $corps.on("click", ".rcj-p-voir", function (e) {
      e.preventDefault();
      const p = ligne_de(this);
      rcj_apercu_fichier(p.photo, p.photo_nom);
    });
    $corps.on("change", "input[type=file]", function () {
      const f = this.files && this.files[0];
      if (!f) return;
      const p = ligne_de(this);
      const lecteur = new FileReader();
      lecteur.onload = () => {
        p.photo = lecteur.result; p.photo_nom = f.name; render_paiements();
        rcj_photo_piece_ajoutee(p.photo, p.photo_nom, p.mode, (lu) => {
          if (lu.mode_propose && !(p.n_piece || "").trim()) p.mode = lu.mode_propose;
          if (lu.numero) p.n_piece = lu.numero;
          if (lu.banque) p.banque = lu.banque;
          if (lu.montant && !(p.montant > 0)) { p.montant = lu.montant; p.saisi = true; }
          if (lu.echeance && p.mode === "Traite bancaire" && !p.echeance) p.echeance = lu.echeance;
          render_paiements();
        }, () => flt(p.montant));
      };
      lecteur.readAsDataURL(f);
    });
    $z.find(".rcj-p-suppr").on("click", function () {
      etat.paiements.splice(parseInt($(this).closest("tr").attr("data-i"), 10), 1);
      render_paiements();
    });
    $z.find(".rcj-p-ajouter").on("click", () => {
      // Une pièce supplémentaire est presque toujours un chèque ou une traite.
      etat.paiements.push({ mode: "Chèque", montant: 0, n_piece: "", banque: "",
                            photo: null, photo_nom: null });
      render_paiements();
    });
    maj_total_paiements();
  }

  function maj_total_paiements() {
    const total = etat.paiements.reduce((s, p) => s + (p.montant || 0), 0);
    const total_sel = selection().reduce((s, x) => s + x.montant, 0);
    const $t = d.fields_dict.paiements_zone.$wrapper.find(".rcj-p-total");
    $t.html(__("Total paiements : {0} / sélectionné : {1}",
      [rcj_dt(total), rcj_dt(total_sel)]));
    $t.css("color", total > total_sel + 0.001 ? "#c0392b" : "");
  }

  frappe.call({
    method: API + ".banques",
    callback: (r) => {
      // La liste peut déjà être arrivée avec les dettes du client.
      if (etat.banques.length) return;
      etat.banques = r.message || [];
      d.fields_dict.paiements_zone.$wrapper.find(".rcj-p-banque").each(function () {
        $(this).html(options_banque(ligne_de(this).banque));
      });
    },
  });

  // L'encaissement est FAIT quand on arrive ici : on rend compte de ce qui a été
  // enregistré (répartition, reliquat) et des avertissements sur les photos.
  function resultat(res) {
    d.hide();
    const lignes = (res.allocation || []).map((a) => `
      <tr><td>${frappe.utils.escape_html(a.paiement)}</td>
          <td>${a.commande ? frappe.utils.escape_html(a.commande) : "—"}</td>
          <td>${frappe.utils.escape_html(a.mode || "")}${
            a.piece ? " " + frappe.utils.escape_html(a.piece) : ""}</td>
          <td style="text-align:right">${rcj_dt(a.montant)}</td>
          <td style="text-align:right">${rcj_dt(a.dette_totale)}</td></tr>`).join("");
    // Vérification OpenAI des photos : de simples AVERTISSEMENTS — l'employé tranche.
    const avert = (res.avertissements || []).length ? `
      <div style="background:#fff8e1;border:1px solid #f0c36d;border-radius:6px;
                  padding:8px 12px;margin-bottom:10px">
        <strong>⚠️ ${__("Vérification des photos")}</strong>
        <ul style="margin:6px 0 0 18px">${res.avertissements.map((a) =>
          `<li>${frappe.utils.escape_html(a)}</li>`).join("")}</ul>
        <div class="text-muted" style="font-size:11px">${
          __("Simple avertissement : contrôle la pièce — l'encaissement est déjà enregistré.")}</div>
      </div>` : "";
    const corps = `
      ${avert}
      <p>${__("Total reçu {0} — répartition sur les dettes sélectionnées :",
        [rcj_dt(res.total_paiements)])}</p>
      <div style="overflow-x:auto"><table class="table table-bordered" style="font-size:12px">
        <thead><tr><th>${__("Dette consommée")}</th><th>${__("Commande")}</th>
                   <th>${__("Pièce")}</th>
                   <th style="text-align:right">${__("Encaissé")}</th>
                   <th style="text-align:right">${__("Dette totale")}</th></tr></thead>
        <tbody>${lignes}</tbody></table></div>
      ${res.restant > 0.001 ? `<p class="text-muted">${
        __("Reliquat non couvert : {0} — une dette a été recréée sur la commande concernée.",
          [rcj_dt(res.restant)])}</p>` : ""}`;
    frappe.msgprint({ title: __("Dettes encaissées ({0})", [res.name]),
                      message: corps, indicator: "green" });
    frappe.show_alert(
      { message: __("Dettes encaissées ({0}).", [res.name]), indicator: "green" });
    // La caisse reflète l'encaissement sans geste supplémentaire.
    if (rapport && rapport._fetch) rapport._fetch();
  }

  d.show();
  rcj_masquer_code(d);
  render_paiements();
}


// Une photo de téléphone pèse 5 à 10 Mo : on la ramène à 2600 px avant l'envoi (largement de quoi lire
// l'écriture), pour ne pas attendre sur une connexion mobile. Un PDF, ou une image que le navigateur
// ne sait pas ouvrir, part tel quel.
const rcj_alleger_photo = (fichier) => new Promise((ok) => {
  if (!/^image\//.test(fichier.type) || fichier.size < 1500000) return ok(fichier);
  const adresse = URL.createObjectURL(fichier);
  const image = new Image();
  image.onerror = () => { URL.revokeObjectURL(adresse); ok(fichier); };
  image.onload = () => {
    const echelle = Math.min(1, 2600 / Math.max(image.width, image.height));
    const toile = document.createElement("canvas");
    toile.width = Math.round(image.width * echelle); toile.height = Math.round(image.height * echelle);
    toile.getContext("2d").drawImage(image, 0, 0, toile.width, toile.height);
    URL.revokeObjectURL(adresse);
    toile.toBlob((blob) => ok(blob ? new File([blob], fichier.name.replace(/\.\w+$/, "") + ".jpg", { type: "image/jpeg" }) : fichier),
                 "image/jpeg", 0.9);
  };
  image.src = adresse;
});

// Depuis « Ma caisse » sur téléphone. Le serveur fixe le jour et le titulaire.
function rcj_dette_technicien(rapport, API, modes, erreur_paiements) {
  const esc = frappe.utils.escape_html;
  let tour = 0, client = "", dettes = [], envoi = false, paiements = [], banques = [];
  const d = new frappe.ui.Dialog({
    title: __("Encaisser une dette"),
    fields: [
      { fieldtype: "Link", fieldname: "client", options: "Customer", reqd: 1,
        label: __("Client (nom ou téléphone)"),
        get_query: () => ({ query: API + ".recherche_client" }), onchange: charger },
      { fieldtype: "HTML", fieldname: "liste" },
    ],
    primary_action_label: __("Encaisser"),
    primary_action(v) {
      const { selection, lignes, erreur } = saisie();
      if (erreur || envoi || client !== v.client) return;
      envoi = true;
      bouton.prop("disabled", true);
      frappe.call({
        method: API + ".encaisser",
        args: { client, paiements: JSON.stringify(lignes), dettes: JSON.stringify(selection.map(x => x.paiement)),
                technicien: 1, soumettre: 1 },
        freeze: true, freeze_message: __("Encaissement…"),
        callback: r => {
          if (!r.message?.valide) {
            envoi = false;
            charger();
            return;
          }
          d.hide();
          const res = r.message;
          const message = __("{0} encaissés dans ma caisse · {1}", [rcj_dt(res.total_paiements), esc(res.name)]);
          const avertissements = res.avertissements || [];
          const details = res.messages_techniques || [];
          if (avertissements.length || details.length) {
            const liste = textes => `<ul style="padding-left:18px;overflow-wrap:anywhere">${textes.map(t =>
              `<li style="margin:8px 0">${esc(t)}</li>`).join("")}</ul>`;
            frappe.msgprint({
              title: __("Encaissement enregistré"), indicator: avertissements.length ? "orange" : "green", clear: true,
              message: `<b>${message}</b>
                ${avertissements.length ? `<p style="margin-top:12px">${__("Contrôlez les pièces sans encaisser à nouveau.")}</p>
                  ${liste(avertissements)}` : ""}
                ${details.length ? `<details style="margin-top:12px">
                  <summary>${__("Détail technique")}</summary>${liste(details)}</details>` : ""}`,
            });
          } else {
            frappe.show_alert({ indicator: "green", message }, 8);
          }
          rapport._choix = null;
          rapport._fetch({ caisse: res.caisse, du: res.jour, au: res.jour });
        },
        error: () => { envoi = false; charger(); },
      });
    },
  });
  const lien = d.fields_dict.client;
  lien.get_model_value = () => client || null;
  const zone = d.fields_dict.liste.$wrapper;
  const bouton = d.get_primary_btn().prop("disabled", true);

  function saisie() {
    const selection = dettes.filter((x, i) => x.encaissable && zone.find(`[data-dette="${i}"]`).prop("checked"));
    const total = selection.reduce((s, x) => s + Math.round(1000 * x.montant), 0);
    let recu = 0;
    const lignes = paiements.map(p => {
      const texte = p.texte.trim().replace(",", ".");
      const millimes = /^\d+(?:\.\d{1,3})?$/.test(texte) ? Math.round(Number(texte) * 1000) : 0;
      recu += millimes;
      const ligne = { mode: p.mode, montant: millimes / 1000 };
      if (p.mode === "Espèces") return ligne;
      return { ...ligne, n_piece: p.numero || "", banque: p.banque || "", photo: p.photo, photo_nom: p.nom };
    });
    const erreur = !total ? __("Cochez une dette.")
      : recu > total ? __("Le total dépasse les dettes cochées ({0}).", [rcj_dt(total / 1000)])
      : paiements.length === 1 && !paiements[0].texte ? __("Saisissez le montant reçu.")
      : paiements.some(p => p.lecture) ? __("Préparation de la photo…")
      : paiements.some(p => p.echec) ? __("Photo illisible. Reprenez la photo.")
      : erreur_paiements(lignes);
    return { selection, lignes, total, recu, erreur };
  }

  function actualiser() {
    const { selection, total, recu, erreur } = saisie();
    zone.find("summary").text(__("Dettes cochées ({0}/{1}) · {2}", [selection.length, dettes.length, rcj_dt(total / 1000)]));
    zone.find(".rcj-verdict").text(erreur || (total > recu
      ? __("Reste à payer sur la sélection · {0}", [rcj_dt((total - recu) / 1000)]) : __("La sélection sera soldée.")));
    bouton.prop("disabled", envoi || !!erreur).text(erreur ? __("Encaisser") : __("Encaisser {0}", [rcj_dt(recu / 1000)]));
  }

  function photo(p, fichier) {
    if (!fichier) return;
    p.photo = p.nom = null;
    p.lecture = true;
    afficher_paiements();
    function terminer(donnees, nom) {
      // Une autre ligne peut avoir pris sa place, ou le client peut avoir changé.
      if (!paiements.includes(p)) return;
      p.lecture = false;
      p.echec = !donnees;
      p.photo = donnees;
      p.nom = nom;
      afficher_paiements();
    }
    if (!fichier.type.startsWith("image/")) return terminer(null);
    rcj_alleger_photo(fichier).then(f => {
      const lecteur = new FileReader();
      lecteur.onerror = lecteur.onabort = () => terminer(null);
      lecteur.onload = () => terminer(lecteur.result, f.name);
      lecteur.readAsDataURL(f);
    }).catch(() => terminer(null));
  }

  function afficher_paiements() {
    const champs = zone.find(".rcj-paiements");
    const champ = 'class="form-control" style="height:44px;font-size:16px"';
    const colonnes = "display:grid;grid-template-columns:minmax(0, 1.35fr) minmax(0, 1fr);gap:10px";
    const avec_especes = paiements.some(p => p.mode === "Espèces");
    champs.empty();
    paiements.forEach((p, i) => {
      const ligne = $(`<div class="rcj-paiement" style="border-top:1px solid var(--border-color);padding:10px 0">
        ${paiements.length > 1 ? `<div style="display:flex;align-items:center;justify-content:space-between">
          <strong>${__("Paiement {0}", [i + 1])}</strong>
          <button type="button" class="btn btn-link rcj-enlever" style="min-height:40px">${__("Retirer")}</button></div>` : ""}
        <div style="${colonnes}">
          <label style="min-width:0">${__("Mode")}<select class="form-control rcj-p-mode" style="height:44px;font-size:16px">
            ${modes.map(m => `<option ${m === p.mode ? "selected" : m === "Espèces" && avec_especes ? "disabled" : ""}>${m}</option>`).join("")}
          </select></label>
          <label style="min-width:0">${__("Montant (DT)")}<input type="text" inputmode="decimal" autocomplete="off"
            class="form-control rcj-recu" style="height:44px;font-size:18px" value="${esc(p.texte)}"></label>
        </div>
      </div>`).appendTo(champs);
      ligne.find(".rcj-p-mode").on("change", function () {
        paiements[i] = { mode: this.value, texte: p.texte };
        afficher_paiements();
      });
      ligne.find(".rcj-recu").on("input", function () { p.texte = this.value; actualiser(); });
      ligne.find(".rcj-enlever").on("click", () => { paiements.splice(i, 1); afficher_paiements(); });
      if (p.mode === "Espèces") return;
      const cheque = p.mode === "Chèque";
      ligne.append(`<div class="rcj-papier" style="${colonnes};margin-top:4px">
        <label style="min-width:0">${cheque ? __("N° de chèque") : __("N° de traite")}
          <input type="text" inputmode="numeric" autocomplete="off" ${champ}
                 placeholder="${cheque ? __("7 chiffres") : __("4 à 20 chiffres")}" value="${esc(p.numero || "")}">
        </label>
        <label style="min-width:0">${__("Banque")}<select ${champ}>
          <option value="">${cheque ? __("Choisir") : __("Facultative")}</option>
          ${banques.map(b => `<option ${b === p.banque ? "selected" : ""}>${esc(b)}</option>`).join("")}
        </select></label>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:6px">
        <input type="file" accept="image/*" capture="environment" hidden>
        <button type="button" class="btn btn-default rcj-p-photo" style="flex:1;min-height:44px" ${p.lecture ? "disabled" : ""}>
          ${p.lecture ? __("Préparation…") : p.photo ? __("Reprendre la photo") : __("Prendre la photo")}</button>
        ${p.photo ? `<button type="button" class="btn btn-link rcj-p-voir">${__("Voir la photo")}</button>` : ""}
      </div>`);
      ligne.find(".rcj-papier input").on("input", function () { p.numero = this.value; actualiser(); });
      ligne.find(".rcj-papier select").on("change", function () { p.banque = this.value; actualiser(); });
      const fichier = ligne.find("input[type=file]").on("change", function () { photo(p, this.files[0]); });
      ligne.find(".rcj-p-photo").on("click", () => fichier.trigger("click"));
      ligne.find(".rcj-p-voir").on("click", () => rcj_apercu_fichier(p.photo, __("Photo du paiement")));
    });
    actualiser();
  }

  function charger() {
    const appel = ++tour;
    client = d.get_value("client");
    dettes = [];
    paiements = [];
    bouton.prop("disabled", true);
    zone.text(client ? __("Recherche des dettes…") : "");
    if (!client) return;
    frappe.call({
      method: API + ".dettes_client", args: { client },
      callback: r => {
        if (tour !== appel || client !== d.get_value("client")) return;
        dettes = r.message?.dettes || [];
        if (!dettes.length) return zone.text(__("Aucune dette pour ce client."));
        banques = r.message.banques || [];
        const detail = dettes.map((x, i) => `
          <label style="display:flex;align-items:center;gap:12px;min-height:48px;border-bottom:1px solid var(--border-color)">
            <input type="checkbox" data-dette="${i}" ${x.encaissable ? "checked" : "disabled"}>
            <span style="flex:1;overflow-wrap:anywhere">${esc(x.commande || x.paiement)}<br>
              <small>${esc(frappe.datetime.str_to_user(x.commande_date || x.date))}${x.motif ? " · " + esc(x.motif) : ""}</small>
            </span><b>${rcj_dt(x.montant)}</b>
          </label>`).join("");
        if (!dettes.some(x => x.encaissable)) return zone.html(detail);
        zone.html(`<details><summary style="cursor:pointer;font-weight:600;line-height:44px"></summary>${detail}</details>
          <div class="rcj-paiements"></div>
          <button type="button" class="btn btn-link rcj-ajouter" style="padding-left:0;min-height:40px">${__("+ un autre paiement")}</button>
          <div class="rcj-verdict" role="status" style="margin:6px 0;overflow-wrap:anywhere"></div>`);
        zone.find("[data-dette]").on("change", actualiser);
        zone.find(".rcj-ajouter").on("click", () => {
          paiements.push({ mode: "Chèque", texte: "" });
          afficher_paiements();
        });
        paiements = [{ mode: "Espèces", texte: "" }];
        afficher_paiements();
      },
      error: () => { if (tour === appel) zone.text(__("Dettes indisponibles. Sélectionnez à nouveau le client.")); },
    });
  }

  // Dès la frappe, invalider aussi une réponse encore en vol pour le client précédent.
  lien.$input.on("input", () => {
    ++tour; client = ""; dettes = []; paiements = []; zone.empty(); bouton.prop("disabled", true);
  });
  d.show();
}


// ── Aperçu d'un justificatif encore en mémoire (avant enregistrement) ────────
// La pièce n'est pas encore sur le serveur : on la relit depuis son dataURL.
// ⚠️ PAR UN BLOB, PAS PAR LE dataURL DIRECT : Chrome refuse d'ouvrir un
// « data:application/pdf » dans un onglet ou une iframe (protection anti-
// phishing) — le justificatif resterait invisible au moment où on veut le
// vérifier.
// ── Encaissement des colis Aramex livrés ─────────────────────────────────────
// Le serveur (customization_app.caisse_encaissement_aramex) liste les paiements
// d'attente « Aramex N: … » dont le colis est LIVRÉ ; l'employé en coche
// plusieurs et saisit LES PIÈCES de la remise d'Aramex — plusieurs paiements,
// chacun avec son montant : virement (référence), chèque (7 chiffres + banque +
// photo), traite (n° + photo). Répartition dans l'ordre (colis puis pièces) ;
// ce qui manque devient une DETTE RESTANTE du client, ce qui dépasse un AVOIR
// CLIENT (paiement non affecté). Chaque colis garde son montant ; son paiement
// d'attente est remplacé, l'échéancier de la commande suit.
// ── Bordereaux de remise ─────────────────────────────────────────────────────
// Demande du 16/11/2026 : « un truc qui collecte les bordereaux de remise, pour BIAT ou Zitouna ; l'accès peut se
// faire de ma caisse ; juste collecter ». On range le scan avec sa banque, son numéro et sa date — rien n'est lu
// ni rapproché ici (app bank_retenue_sync, DocType « BRS Bordereau Remise »).
function rcj_bordereaux() {
  // On donne le scan — photo ou fichier — et c'est tout : l'IA y lit la banque, le numéro, la date, la
  // nature et les pièces, collecte le bordereau et cherche ses chèques ou ses traites dans ERPNext, en
  // arrière-plan. La saisie à la main n'est que le repli, quand l'IA ne peut pas identifier le bordereau.
  const API = "bank_retenue_sync.api.bordereaux";
  const esc = frappe.utils.escape_html;
  const MANUEL = ["sb_manuel", "fichier", "banque", "nature", "numero", "date_remise", "montant_total", "nombre"];
  const d = new frappe.ui.Dialog({
    title: __("Bordereaux de remise"),
    size: "extra-large",
    fields: [
      { fieldtype: "HTML", fieldname: "depot" },
      { fieldtype: "Section Break", fieldname: "sb_manuel", label: __("Saisie à la main"), hidden: 1 },
      { fieldtype: "Attach", fieldname: "fichier", label: __("Scan ou photo du bordereau"), hidden: 1,
        onchange: () => lire_nom() },
      { fieldtype: "Select", fieldname: "banque", label: __("Banque"), options: "\nBIAT\nZitouna", hidden: 1 },
      { fieldtype: "Select", fieldname: "nature", label: __("Nature"), options: "Chèques\nTraites\nEspèces", default: "Chèques", hidden: 1 },
      { fieldtype: "Column Break" },
      { fieldtype: "Data", fieldname: "numero", label: __("N° du bordereau"), hidden: 1,
        description: __("Le numéro imprimé sur le bordereau.") },
      { fieldtype: "Date", fieldname: "date_remise", label: __("Date de la remise"), default: frappe.datetime.get_today(), hidden: 1 },
      { fieldtype: "Column Break" },
      { fieldtype: "Currency", fieldname: "montant_total", label: __("Montant total (facultatif)"), hidden: 1 },
      { fieldtype: "Int", fieldname: "nombre", label: __("Nombre de pièces (facultatif)"), hidden: 1 },
      { fieldtype: "Section Break", label: __("Derniers bordereaux collectés") },
      { fieldtype: "HTML", fieldname: "liste" },
      { fieldtype: "HTML", fieldname: "detail" },
    ],
    primary_action_label: __("Collecter ce bordereau"),
    primary_action: () => {
      const v = d.get_values(true) || {};
      const manque = [["fichier", __("le scan")], ["banque", __("la banque")], ["numero", __("le numéro du bordereau")],
                      ["date_remise", __("la date")]].filter(([champ]) => !v[champ]).map(([, nom]) => nom);
      if (manque.length) { frappe.msgprint(__("Il manque : {0}.", [manque.join(", ")])); return; }
      frappe.call({ method: API + ".ajouter", args: v, freeze: true, freeze_message: __("Enregistrement…") }).then((r) => {
        const m = r.message || {};
        message(m.deja ? "orange" : "vert", m.deja ? __("Ce bordereau était déjà enregistré.")
          : __("Bordereau enregistré. La vérification se fait en arrière-plan : le résultat s’affichera dans la liste."));
        manuel(false);
        liste();
      });
    },
  });

  // ── Le dépôt : deux gros boutons, et ce qui se passe ensuite ────────────────────────────────────
  const $depot = d.fields_dict.depot.$wrapper;
  $depot.html(`
    <div style="display:flex;gap:10px;flex-wrap:wrap">
      <button class="btn btn-primary btn-lg" data-depot="photo" style="flex:1 1 230px;white-space:normal">📷 ${__("Prendre une photo")}</button>
      <button class="btn btn-default btn-lg" data-depot="fichier" style="flex:1 1 230px;white-space:normal">📎 ${__("Choisir un fichier")}</button>
      <input type="file" data-entree="photo" accept="image/*" capture="environment" style="display:none">
      <input type="file" data-entree="fichier" accept="image/jpeg,image/png,application/pdf" style="display:none">
    </div>
    <div class="rcj-muted" style="margin-top:6px;font-size:12px">${__("Donnez seulement le bordereau (chèques, traites ou espèces) : il est enregistré et vérifié tout seul, et l’écran vous dit si tout est bon.")}
      <a href="#" data-depot="manuel">${__("Saisir à la main")}</a></div>
    <div data-zone="message" style="margin-top:8px"></div>`);
  const TEINTES = { vert: ["#eaf7ee", "#9bd3a8", "#1a7f37"], orange: ["#fff6e9", "#f0c58a", "#b35900"],
                    rouge: ["#fdecea", "#f1a9a0", "#c0392b"], bleu: ["#eef6ff", "#b6d4fe", "#1f4e8c"] };
  const message = (teinte, html) => {
    const [fond, bord, texte] = TEINTES[teinte] || TEINTES.bleu;
    $depot.find("[data-zone=message]").html(html
      ? `<div style="background:${fond};border:1px solid ${bord};color:${texte};border-radius:6px;padding:8px 10px;font-size:13px">${html}</div>` : "");
  };
  const manuel = (oui, valeurs) => {
    MANUEL.forEach((champ) => { if (d.fields_dict[champ]) d.set_df_property(champ, "hidden", oui ? 0 : 1); });
    d.get_primary_btn().toggle(!!oui);
    if (!oui) { ["fichier", "numero", "montant_total", "nombre"].forEach((champ) => d.set_value(champ, "")); return; }
    Object.entries(valeurs || {}).forEach(([champ, valeur]) => {
      if (valeur != null && valeur !== "" && d.fields_dict[champ]) d.set_value(champ, valeur);
    });
  };

  const televerser = (fichier) => {
    const envoi = new FormData();
    envoi.append("file", fichier, fichier.name);
    envoi.append("is_private", "1");
    envoi.append("folder", "Home/Attachments");
    return fetch("/api/method/upload_file", { method: "POST", body: envoi,
        headers: { "X-Frappe-CSRF-Token": frappe.csrf_token, Accept: "application/json" } })
      .then((r) => r.json().catch(() => ({})).then((j) => {
        if (!r.ok || !j.message || !j.message.file_url) throw new Error(__("Le fichier n’a pas pu être envoyé."));
        return j.message.file_url;
      }));
  };

  let depose = null;      // l'adresse du scan que l'IA est en train de lire
  let garde = null;       // relance de l'état du dépôt
  const deposer = (fichier) => {
    manuel(false);
    message("bleu", `⏫ ${__("Envoi du bordereau…")}`);
    rcj_alleger_photo(fichier).then(televerser).then((adresse) => {
      depose = adresse;
      message("bleu", `⏳ ${__("Vérification du bordereau… (une vingtaine de secondes). Vous pouvez fermer cette fenêtre : il apparaîtra dans la liste.")}`);
      return frappe.call({ method: API + ".deposer", args: { fichier: adresse } });
    }).then(() => suivre()).catch((e) => {
      message("rouge", `✖ ${esc((e && e.message) || __("Envoi impossible."))}`);
    });
  };
  const suivre = () => {
    clearTimeout(garde);
    if (!depose || !d.display) return;
    frappe.call({ method: API + ".etat_depot", args: { fichier: depose } }).then((r) => {
      if (!resultat(depose, r.message || {})) garde = setTimeout(suivre, 4000);
    });
  };
  // Ce que l'IA a rendu pour le scan déposé. -> vrai quand c'est fini.
  const resultat = (fichier, m) => {
    if (fichier !== depose || !m.etat || m.etat === "en_cours" || m.etat === "inconnu") return false;
    depose = null; clearTimeout(garde);
    if (m.etat === "collecte" || m.etat === "deja") {
      const deja = m.etat === "deja" ? `<div style="margin-bottom:4px">${__("Ce bordereau était déjà enregistré.")}</div>` : "";
      frappe.call({ method: API + ".detail", args: { name: m.name } }).then((r) => {
        const [teinte, html] = verdict(r.message || {});
        message(teinte, deja + html);
        $depot[0].scrollIntoView({ behavior: "smooth", block: "start" });
      });
      liste();
    } else {
      // L'IA n'a pas pu l'identifier (ou n'a pas répondu) : on complète à la main, rien n'est perdu.
      message(m.etat === "echec" ? "rouge" : "orange", `⚠ ${esc(m.message || __("Complétez puis collectez."))}`);
      manuel(true, Object.assign({}, m.propose || {}, { fichier }));
    }
    return true;
  };
  $depot.on("click", "[data-depot]", (e) => {
    e.preventDefault();
    const quoi = $(e.currentTarget).attr("data-depot");
    if (quoi === "manuel") { message(null, ""); manuel(true); return; }
    $depot.find(`[data-entree=${quoi}]`).val("").trigger("click");
  });
  $depot.on("change", "[data-entree]", (e) => {
    const fichier = e.currentTarget.files && e.currentTarget.files[0];
    if (fichier) deposer(fichier);
  });

  // Saisie à la main : le nom du fichier dit souvent tout, on complète les champs encore vides.
  const lire_nom = () => {
    const url = d.get_value("fichier");
    if (!url) return;
    const nom = decodeURIComponent(String(url).split("/").pop());
    frappe.call({ method: API + ".lire_nom", args: { nom } }).then((r) => {
      const lu = r.message || {};
      if (lu.banque && !d.get_value("banque")) d.set_value("banque", lu.banque);
      if (lu.numero && !d.get_value("numero")) d.set_value("numero", lu.numero);
      if (lu.nature) d.set_value("nature", lu.nature);
      if (lu.date_remise) d.set_value("date_remise", lu.date_remise);
    });
  };

  // ── Les bordereaux collectés : ce que l'IA y a lu, et le détail de celui qu'on ouvre ──────────────
  const COULEUR = { "Trouvé": "#1a7f37", "À vérifier": "#b35900", "Introuvable": "#c0392b" };
  let ouvert = null;      // le bordereau dont le détail est affiché
  let montrer = false;    // faire descendre l'écran jusqu'au détail au prochain affichage
  let veille = null;      // relance tant qu'une lecture est en cours
  const etroit = () => window.innerWidth < 768;
  // LE VERDICT. La personne qui remet le bordereau n'a qu'une chose à savoir : tout est bon, ou il y a
  // quelque chose à signaler. Le détail (pièce par pièce, écarts tolérés) est réservé au contrôle.
  const signalements = (b) => (b.a_signaler || "").split("\n").filter(Boolean);
  const bon = (b) => b.nature === "Espèces" || (b.lecture_statut === "Lue" && !signalements(b).length);
  const combien = (b) => {
    const n = b.nombre_lu || (b.pieces || []).length;
    const mot = b.nature === "Traites" ? __("traite") : __("chèque");
    const total = b.montant_total || b.total_lu;
    return [n ? `${n} ${mot}${n > 1 ? "s" : ""}` : "", total ? rcj_dt(total) : ""].filter(Boolean).join(" · ");
  };
  const pastille = (b) => {
    if (b.nature === "Espèces") return `<span style="color:#1a7f37;font-weight:600">✔ ${__("Enregistré")}</span>`;
    if (b.lecture_statut === "En attente") return `<span style="color:#666">⏳ ${__("vérification en cours…")}</span>`;
    if (b.lecture_statut === "Échec") return `<span style="color:#b35900;font-weight:600">⚠ ${__("Non vérifié")}</span>`;
    if (b.lecture_statut !== "Lue") return `<span class="rcj-muted">${__("non vérifié")}</span>`;
    return bon(b) ? `<span style="color:#1a7f37;font-weight:600">✔ ${__("Tout est bon")}</span>`
      : `<span style="color:#b35900;font-weight:600">⚠ ${__("À signaler")}</span>`;
  };
  // Le verdict en clair, pour le bandeau et pour le détail.
  const verdict = (b) => {
    if (b.nature === "Espèces") return ["vert", `✔ <b>${__("Bordereau enregistré.")}</b>`];
    if (b.lecture_statut === "En attente") return ["bleu", `⏳ ${__("Vérification en cours… (une vingtaine de secondes)")}`];
    if (b.lecture_statut === "Échec" || b.lecture_statut !== "Lue") {
      return ["orange", `⚠ <b>${__("Bordereau enregistré, mais pas vérifié.")}</b> ${__("L’IA n’a pas pu le lire : signalez-le à votre responsable.")}`];
    }
    if (bon(b)) return ["vert", `✔ <b>${__("Tout est bon.")}</b> ${esc(combien(b))} — ${__("tout est retrouvé dans ERPNext.")}`];
    return ["orange", `⚠ <b>${__("Bordereau enregistré. À signaler à votre responsable :")}</b>
        <ul style="margin:4px 0 0;padding-left:18px">${signalements(b).map((l) => `<li>${esc(l)}</li>`).join("")}</ul>`];
  };
  const liste = () => {
    frappe.call({ method: API + ".recents" }).then((r) => {
      const recus = r.message || [];
      const montant = (b) => ((b.montant_total || b.total_lu) ? rcj_dt(b.montant_total || b.total_lu) : "");
      let html;
      if (!recus.length) {
        html = `<div class="rcj-muted">${__("Aucun bordereau collecté pour l'instant.")}</div>`;
      } else if (etroit()) {
        // Sur téléphone, un tableau de sept colonnes déborde : une carte par bordereau, qu'on touche pour l'ouvrir.
        html = recus.map((b) => `<div data-bordereau="${esc(b.name)}" style="cursor:pointer;border:1px solid ${b.name === ouvert ? "#8fb4f0" : "#e2e6e9"};
              background:${b.name === ouvert ? "#f4f8ff" : "#fff"};border-radius:6px;padding:8px 10px;margin-bottom:6px;font-size:12px">
            <div style="display:flex;justify-content:space-between;gap:8px"><b>${esc(b.banque)} · ${esc(b.nature)} · n° ${esc(b.numero)}</b><b>${montant(b)}</b></div>
            <div style="display:flex;justify-content:space-between;gap:8px;margin-top:2px">
              <span>${pastille(b)}</span><span class="rcj-muted" style="white-space:nowrap">${esc(frappe.datetime.str_to_user(b.date_remise) || "")}</span></div>
          </div>`).join("") + `<div><a href="/app/brs-bordereau-remise" target="_blank">${__("Voir tous les bordereaux")}</a></div>`;
      } else {
        const lignes = recus.map((b) => `<tr${b.name === ouvert ? ' style="background:#f4f8ff"' : ""}>
            <td>${esc(frappe.datetime.str_to_user(b.date_remise) || "")}</td><td>${esc(b.banque)}</td><td>${esc(b.nature)}</td>
            <td><a href="/app/brs-bordereau-remise/${encodeURIComponent(b.name)}" target="_blank">${esc(b.numero)}</a></td>
            <td style="text-align:right">${montant(b)}</td>
            <td><a href="#" data-bordereau="${esc(b.name)}" style="text-decoration:none">${pastille(b)}</a></td>
            <td>${b.fichier ? `<a href="${esc(b.fichier)}" target="_blank">📎 ${__("ouvrir")}</a>` : ""}</td></tr>`).join("");
        html = `<table class="table table-bordered" style="font-size:12px;margin:0"><thead><tr><th>${__("Date")}</th><th>${__("Banque")}</th><th>${
            __("Nature")}</th><th>${__("N° du bordereau")}</th><th style="text-align:right">${__("Montant")}</th><th>${
            __("Vérification")}</th><th>${__("Bordereau")}</th></tr></thead><tbody>${lignes}</tbody></table>
          <div style="margin-top:6px"><a href="/app/brs-bordereau-remise" target="_blank">${__("Voir tous les bordereaux")}</a></div>`;
      }
      d.fields_dict.liste.$wrapper.html(html);
      if (ouvert) detail(ouvert);
      // Tant qu'une lecture est en cours, on regarde à nouveau dans quelques secondes (le signal temps réel
      // suffit d'ordinaire ; ceci couvre une connexion coupée).
      clearTimeout(veille);
      if (recus.some((b) => b.lecture_statut === "En attente") && d.display) veille = setTimeout(liste, 5000);
    });
  };
  // Le contrôle (comptabilité, direction) peut déplier le détail pièce par pièce ; la personne qui remet
  // le bordereau ne voit que le verdict.
  const CONTROLE = ["System Manager", "Accounts Manager", "Accounts User"].some((role) => frappe.user.has_role(role));
  let deplie = false;
  const pieces_html = (b) => {
    if (!(b.pieces || []).length) return "";
    const remarques = (b.lecture_message || "").split("\n").filter(Boolean)
      .map((l) => `<div class="rcj-muted" style="font-size:11px">• ${esc(l)}</div>`).join("");
    const cartes = b.pieces.map((p) => `<div style="border:1px solid #e2e6e9;border-left:4px solid ${COULEUR[p.etat] || "#999"};border-radius:6px;padding:8px;margin-top:6px;font-size:12px">
        <div style="display:flex;justify-content:space-between;gap:8px"><b>${__("N° {0}", [esc(p.numero || "?")])}</b>
          <b>${p.montant != null ? rcj_dt(p.montant) : ""}</b></div>
        <div class="rcj-muted">${esc([p.banque, p.tireur].filter(Boolean).join(" · "))}</div>
        <div style="margin-top:4px"><span style="color:${COULEUR[p.etat] || "#666"};font-weight:600">${esc(p.etat || "")}</span>
          ${p.paiement ? ` · <a href="/app/payment-entry/${encodeURIComponent(p.paiement)}" target="_blank">${esc(p.paiement)}</a> · ${esc(p.client || "")} · ${rcj_dt(p.montant_erp)}` : ""}</div>
        ${p.remarque ? `<div style="font-size:11px" class="rcj-muted">${esc(p.remarque)}</div>` : ""}</div>`).join("");
    return `<div style="${etroit() ? "" : "display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:0 8px"}">${cartes}</div>
      <div style="margin-top:6px">${remarques}</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
        ${b.modifiable ? `<button class="btn btn-xs btn-default" data-action="verifier">${__("Revérifier dans ERPNext")}</button>
        <button class="btn btn-xs btn-default" data-action="relire">${__("Relire avec l’IA")}</button>` : ""}
        <a class="btn btn-xs btn-default" href="/app/brs-bordereau-remise/${encodeURIComponent(b.name)}" target="_blank">${__("Ouvrir la fiche")}</a>
      </div>`;
  };
  const detail = (name) => {
    frappe.call({ method: API + ".detail", args: { name } }).then((r) => {
      const b = r.message;
      if (!b || name !== ouvert) return;
      const $z = d.fields_dict.detail.$wrapper;
      const [teinte, html] = verdict(b);
      const [fond, bord, texte] = TEINTES[teinte];
      const controle = CONTROLE && b.nature !== "Espèces" && b.lecture_statut !== "En attente";
      $z.html(`<div style="margin-top:12px;border:1px solid #d1d8dd;border-radius:6px;padding:10px">
          <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-bottom:8px">
            <b>${esc(b.banque)} — ${esc(b.nature)} — ${__("bordereau n° {0}", [esc(b.numero)])}</b>
            <span class="rcj-muted">${esc(frappe.datetime.str_to_user(b.date_remise) || "")}</span>
            <span style="flex:1"></span>
            ${b.fichier ? `<a class="btn btn-xs btn-default" href="${esc(b.fichier)}" target="_blank">📎 ${__("Voir le bordereau")}</a>` : ""}
            <button class="btn btn-xs btn-default" data-action="fermer">✕</button>
          </div>
          <div style="background:${fond};border:1px solid ${bord};color:${texte};border-radius:6px;padding:8px 10px;font-size:13px">${html}</div>
          ${controle ? `<div style="margin-top:8px"><a href="#" data-action="deplier">${deplie ? "▾ " + __("Masquer le détail") : "▸ " + __("Détail pour le contrôle")}</a></div>
            ${deplie ? (pieces_html(b) || `<div class="rcj-muted" style="margin-top:6px">${esc(b.lecture_message || __("Aucune pièce lue."))}</div>
              <div style="margin-top:8px">${b.modifiable ? `<button class="btn btn-xs btn-default" data-action="relire">${__("Relire avec l’IA")}</button>` : ""}
              <a class="btn btn-xs btn-default" href="/app/brs-bordereau-remise/${encodeURIComponent(b.name)}" target="_blank">${__("Ouvrir la fiche")}</a></div>`) : ""}` : ""}
        </div>`);
      if (montrer) {
        montrer = false;
        $z[0].scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  };
  d.fields_dict.liste.$wrapper.on("click", "[data-bordereau]", (e) => {
    if ($(e.target).closest("a[target]").length) return;      // un vrai lien (fiche, scan) s'ouvre normalement
    e.preventDefault();
    ouvert = $(e.currentTarget).attr("data-bordereau"); montrer = etroit();
    liste();
  });
  d.fields_dict.detail.$wrapper.on("click", "[data-action]", (e) => {
    const action = $(e.currentTarget).attr("data-action");
    if (action === "fermer") { ouvert = null; d.fields_dict.detail.$wrapper.empty(); liste(); return; }
    if (action === "deplier") { e.preventDefault(); deplie = !deplie; detail(ouvert); return; }
    frappe.call({ method: `${API}.${action}`, args: { name: ouvert }, freeze: action === "verifier" }).then(() => liste());
  });
  const signal = (m) => {
    if (!d.display) return;
    if (m && m.fichier) { resultat(m.fichier, m); return; }
    liste();
  };
  frappe.realtime.on("brs_bordereau_lu", signal);
  d.onhide = () => { clearTimeout(veille); clearTimeout(garde); frappe.realtime.off("brs_bordereau_lu", signal); };
  d.get_primary_btn().hide();
  liste();
  d.show();
}

function rcj_encaissement_aramex(rapport) {
  const API = "customization_app.caisse_encaissement_aramex";
  const esc = frappe.utils.escape_html;
  const MODES = ["Virement", "Chèque", "Traite bancaire"];
  const PAPIER = ["Chèque", "Traite bancaire"];
  const RX = { "Virement": /^[A-Za-z0-9/-]{3,30}$/, "Chèque": /^\d{7}$/,
               "Traite bancaire": /^\d{4,20}$/ };
  const PLACEHOLDER = { "Virement": __("Réf. virement"), "Chèque": __("7 chiffres"),
                        "Traite bancaire": __("N° traite") };
  let etat = { colis: [], banques: [], tous: false, paiements: [] };
  const nouvelle_piece = (mode, montant) => ({ mode: mode || "Virement", montant: montant || 0,
    n_piece: "", banque: "", date: frappe.datetime.get_today(), photo: null, photo_nom: null });

  const d = new frappe.ui.Dialog({
    title: __("Encaissement des colis Aramex livrés"),
    size: "large",
    fields: [
      { fieldtype: "HTML", fieldname: "liste" },
      { fieldtype: "Section Break", label: __("Remise d'Aramex — paiements reçus") },
      { fieldtype: "HTML", fieldname: "paiements_zone" },
      rcj_champ_code_sans_photo(),
    ],
    primary_action_label: __("Encaisser"),
    primary_action(v) {
      const dispense = !!(v.code_sans_photo || "").trim();
      const choisis = selection();
      if (!choisis.length) {
        frappe.msgprint(__("Cochez au moins un colis."));
        return;
      }
      if (!etat.paiements.length) {
        frappe.msgprint(__("Ajoutez au moins un paiement."));
        return;
      }
      const doublons = new Set();
      for (let i = 0; i < etat.paiements.length; i++) {
        const p = etat.paiements[i];
        const no = __("Paiement {0}", [i + 1]);
        const num = (p.n_piece || "").trim();
        if (!(p.montant > 0)) {
          frappe.msgprint(__("{0} : le montant doit être positif.", [no]));
          return;
        }
        if (!RX[p.mode].test(num)) {
          frappe.msgprint(p.mode === "Chèque"
            ? __("{0} : le numéro de chèque doit comporter exactement 7 chiffres.", [no])
            : p.mode === "Traite bancaire"
              ? __("{0} : le numéro de traite doit comporter de 4 à 20 chiffres.", [no])
              : __("{0} : la référence du virement est obligatoire (3 à 30 lettres ou chiffres).", [no]));
          return;
        }
        if (p.mode === "Chèque" && !(p.banque || "").trim()) {
          frappe.msgprint(__("{0} : pour un chèque, la banque est obligatoire.", [no]));
          return;
        }
        if (PAPIER.includes(p.mode) && !p.photo && !dispense) {
          frappe.msgprint(__("{0} : prenez la photo de la pièce (ou saisissez le code sans photo).", [no]));
          return;
        }
        if (!p.date) {
          frappe.msgprint(__("{0} : indiquez la date de la remise.", [no]));
          return;
        }
        const cle = p.mode + "|" + num + "|" + (p.banque || "");
        if (doublons.has(cle)) {
          frappe.msgprint(__("{0} : la pièce n° {1} est saisie deux fois.", [no, num]));
          return;
        }
        doublons.add(cle);
      }
      const total_sel = choisis.reduce((s, c) => s + c.montant, 0);
      const total_p = etat.paiements.reduce((s, p) => s + flt(p.montant), 0);
      const ecart = flt(total_p - total_sel, 3);
      const clients = new Set(choisis.map((c) => c.client));
      if (ecart > 0.0005 && clients.size > 1) {
        frappe.msgprint(__("Le total reçu dépasse le total des colis et la sélection mêle plusieurs clients : l'avoir ne saurait à qui aller. Ne cochez que les colis d'un seul client."));
        return;
      }
      let suite = __("{0} colis pour {1}, {2} paiement(s) pour {3}.",
        [choisis.length, rcj_dt(total_sel), etat.paiements.length,
         rcj_dt(total_p)]);
      if (ecart < -0.0005) suite += " " + __("Le reste ({0}) deviendra une DETTE RESTANTE du client.", [rcj_dt(-ecart)]);
      if (ecart > 0.0005) suite += " " + __("L'excédent ({0}) deviendra un AVOIR CLIENT (paiement non affecté).", [rcj_dt(ecart)]);
      frappe.confirm(suite + " " + __("Les paiements d'attente seront remplacés. Continuer ?"),
        () => frappe.call({
          method: API + ".encaisser",
          args: { colis: JSON.stringify(choisis.map((c) => c.paiement)),
                  paiements: JSON.stringify(etat.paiements.map((p) => ({
                    mode: p.mode, montant: flt(p.montant), n_piece: (p.n_piece || "").trim(),
                    banque: p.mode === "Virement" ? "" : (p.banque || ""), date: p.date,
                    photo: p.photo, photo_nom: p.photo_nom }))),
                  code_sans_photo: v.code_sans_photo || null },
          freeze: true, freeze_message: __("Encaissement des colis…"),
          callback: (r) => resultat(r.message),
        }));
    },
  });

  function selection() {
    const cochees = [];
    d.fields_dict.liste.$wrapper.find("input.rcj-colis:checked").each(function () {
      const nom = $(this).attr("data-pe");
      const c = etat.colis.find((x) => x.paiement === nom);
      if (c) cochees.push(c);
    });
    return cochees;
  }
  const total_selection = () => selection().reduce((s, c) => s + c.montant, 0);

  function maj_totaux() {
    const t = total_selection();
    d.fields_dict.liste.$wrapper.find(".rcj-total-colis").text(rcj_dt(t));
    // Une seule pièce dont le montant suivait la sélection : elle continue de la suivre.
    if (etat.paiements.length === 1 && etat.paiements[0]._suit) etat.paiements[0].montant = flt(t, 3);
    render_paiements();
  }

  function lien(doctype, nom) {
    if (!nom) return "—";
    if (!doctype) return esc(nom);
    return `<a href="/app/${frappe.router.slug(doctype)}/${encodeURIComponent(nom)}" target="_blank">${esc(nom)}</a>`;
  }

  function charger() {
    const $l = d.fields_dict.liste.$wrapper;
    $l.html(`<div class="text-muted" style="padding:8px">${__("Chargement…")}</div>`);
    frappe.call({
      method: API + ".colis", args: { tous: etat.tous ? 1 : 0 },
      callback: (r) => {
        const m = r.message || { colis: [], total: 0, banques: [] };
        etat.colis = m.colis || [];
        if (m.banques && m.banques.length) etat.banques = m.banques;
        const lignes = etat.colis.map((c) => `
          <tr style="${c.en_cours ? "opacity:.55" : ""}">
            <td style="text-align:center"><input type="checkbox" class="rcj-colis"
                   ${c.en_cours ? "disabled" : (c.livre ? "checked" : "")}
                   data-pe="${esc(c.paiement)}"></td>
            <td>${esc(c.bordereau)}</td>
            <td>${esc(c.client_nom || c.client)}</td>
            <td>${lien(c.commande_doctype, c.commande)}</td>
            <td>${c.livre ? `<span style="background:#e6f4ea;color:#1d6f42;padding:1px 6px;border-radius:8px">✅ ${__("livré")}</span>`
                          : `<span style="color:#a8071a">${esc(c.statut || __("non livré"))}</span>`}
                ${c.livre_le ? `<div class="text-muted" style="font-size:11px">${esc(c.livre_le)}</div>` : ""}
                ${c.en_cours ? `<div class="text-muted" style="font-size:11px">${__("rapprochement bancaire en cours")}</div>` : ""}</td>
            <td>${frappe.datetime.str_to_user(c.date_paiement)}</td>
            <td style="text-align:right">${rcj_dt(c.montant)}</td></tr>`).join("");
        const total = etat.colis.filter((c) => c.livre && !c.en_cours)
          .reduce((s, c) => s + c.montant, 0);
        $l.html(`
          <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px">
            <div class="text-muted" style="font-size:12px">${
              __("Colis dont Aramex a encaissé le contre-remboursement ; cochez ceux que couvre la remise reçue (répartition dans cet ordre).")}</div>
            <label style="font-size:12px;margin:0"><input type="checkbox" class="rcj-tous" ${etat.tous ? "checked" : ""}>
              ${__("Afficher aussi les colis non livrés")}</label>
          </div>
          ${etat.colis.length ? `<div style="overflow-x:auto">
          <table class="table table-bordered" style="margin-top:8px;font-size:12px;min-width:680px">
            <thead><tr><th></th><th>${__("Bordereau")}</th><th>${__("Client")}</th>
                       <th>${__("Commande")}</th><th>${__("Suivi")}</th>
                       <th>${__("Paiement du")}</th>
                       <th style="text-align:right">${__("Montant")}</th></tr></thead>
            <tbody>${lignes}</tbody>
            <tfoot><tr><th colspan="6">${__("Total sélectionné")}</th>
                       <th style="text-align:right" class="rcj-total-colis">${rcj_dt(total)}</th></tr></tfoot>
          </table></div>`
          : `<div class="text-muted" style="margin-top:8px">${__("Aucun colis Aramex livré en attente d'encaissement.")}</div>`}`);
        $l.find("input.rcj-colis").on("change", maj_totaux);
        $l.find("input.rcj-tous").on("change", function () {
          etat.tous = $(this).is(":checked");
          charger();
        });
        if (!etat.paiements.length) {
          const p = nouvelle_piece("Virement", flt(total, 3));
          p._suit = true;
          etat.paiements = [p];
        }
        render_paiements();
      },
    });
  }

  // Les pièces de la remise : mode, MONTANT, n°, banque, date, photo — par pièce.
  function render_paiements() {
    const $z = d.fields_dict.paiements_zone.$wrapper;
    const opts_banque = (b) => [""].concat(etat.banques).map((x) =>
      `<option ${x === b ? "selected" : ""}>${esc(x)}</option>`).join("");
    const lignes = etat.paiements.map((p, i) => `
      <tr data-i="${i}">
        <td><select class="form-control input-sm rcj-a-mode">${MODES.map((m) =>
          `<option ${m === p.mode ? "selected" : ""}>${m}</option>`).join("")}</select></td>
        <td><input type="number" step="0.001" min="0" class="form-control input-sm rcj-a-montant"
                   value="${p.montant || ""}"></td>
        <td><input type="text" autocomplete="off" class="form-control input-sm rcj-a-numero"
                   placeholder="${PLACEHOLDER[p.mode] || ""}" value="${esc(p.n_piece || "")}"></td>
        <td>${p.mode !== "Virement" ? `<select class="form-control input-sm rcj-a-banque">${
                   opts_banque(p.banque)}</select>` : "—"}</td>
        <td><input type="date" class="form-control input-sm rcj-a-date" value="${esc(p.date || "")}"></td>
        <td style="white-space:nowrap">
          <button type="button" class="btn btn-default btn-xs rcj-a-photo">📷</button>
          <span class="text-muted" style="font-size:11px">${p.photo
            ? `<a href="#" class="rcj-a-voir">✓ ${esc(p.photo_nom || "photo")}</a>`
            : (PAPIER.includes(p.mode) ? __("requise") : __("facultative"))}</span>
          <input type="file" accept="image/*,application/pdf" style="display:none"></td>
        <td><button type="button" class="btn btn-default btn-xs rcj-a-suppr">✕</button></td>
      </tr>`).join("");
    const total_sel = total_selection();
    const total_p = etat.paiements.reduce((s, p) => s + flt(p.montant), 0);
    const ecart = flt(total_p - total_sel, 3);
    let bilan = `<span style="color:#135200">${__("Le total reçu couvre exactement les colis sélectionnés.")}</span>`;
    if (ecart < -0.0005) bilan = `<span style="color:#a8071a">${__("Reste non couvert : {0} → dette restante du client sur la commande.", [rcj_dt(-ecart)])}</span>`;
    if (ecart > 0.0005) bilan = `<span style="color:#0958d9">${__("Excédent : {0} → avoir client (paiement non affecté, à imputer sur sa prochaine facture).", [rcj_dt(ecart)])}</span>`;
    $z.html(`
      <div style="overflow-x:auto">
      <table class="table table-bordered" style="font-size:12px;margin:4px 0 6px">
        <thead><tr><th style="min-width:120px">${__("Mode")}</th>
                   <th style="min-width:110px;text-align:right">${__("Montant")}</th>
                   <th style="min-width:120px">${__("N° pièce")}</th>
                   <th style="min-width:130px">${__("Banque")}</th>
                   <th style="min-width:130px">${__("Date remise")}</th>
                   <th>${__("Photo")}</th><th></th></tr></thead>
        <tbody>${lignes}</tbody>
      </table></div>
      <button type="button" class="btn btn-default btn-sm rcj-a-ajouter">＋ ${__("Ajouter un paiement")}</button>
      <span class="text-muted" style="margin-left:12px">${__("Total paiements : {0} / colis sélectionnés : {1}",
        [rcj_dt(total_p), rcj_dt(total_sel)])}</span>
      <div style="margin-top:6px;font-size:12.5px">${bilan}</div>`);

    const ligne_de = (el) => etat.paiements[parseInt($(el).closest("tr").attr("data-i"), 10)];
    $z.find(".rcj-a-mode").on("change", function () { ligne_de(this).mode = $(this).val(); render_paiements(); });
    $z.find(".rcj-a-montant").on("input", function () {
      const p = ligne_de(this); p.montant = parseFloat($(this).val()) || 0; p._suit = false;
      // Le bilan suit la frappe sans re-rendre la table (le champ garderait le focus).
      const tp = etat.paiements.reduce((s, x) => s + flt(x.montant), 0);
      $z.find(".text-muted").last().text(__("Total paiements : {0} / colis sélectionnés : {1}",
        [rcj_dt(tp), rcj_dt(total_selection())]));
    });
    $z.find(".rcj-a-montant").on("change", () => render_paiements());
    $z.find(".rcj-a-numero").on("input", function () { ligne_de(this).n_piece = $(this).val(); });
    $z.find(".rcj-a-banque").on("change", function () { ligne_de(this).banque = $(this).val(); });
    $z.find(".rcj-a-date").on("change", function () { ligne_de(this).date = $(this).val(); });
    $z.find(".rcj-a-photo").on("click", function () {
      $(this).closest("td").find("input[type=file]").trigger("click");
    });
    $z.find(".rcj-a-voir").on("click", function (e) {
      e.preventDefault();
      const p = ligne_de(this);
      rcj_apercu_fichier(p.photo, p.photo_nom);
    });
    $z.find("input[type=file]").on("change", function () {
      const f = this.files && this.files[0];
      if (!f) return;
      const p = ligne_de(this);
      const lecteur = new FileReader();
      lecteur.onload = () => {
        p.photo = lecteur.result; p.photo_nom = f.name; render_paiements();
        rcj_photo_piece_ajoutee(p.photo, p.photo_nom, p.mode, (lu) => {
          // Le mode suit la pièce tant que la ligne n'a pas de numéro saisi à la main.
          if (lu.mode_propose && !(p.n_piece || "").trim()) p.mode = lu.mode_propose;
          if (lu.numero && !(p.n_piece || "").trim()) p.n_piece = lu.numero;
          if (lu.banque && p.mode !== "Virement") p.banque = lu.banque;
          if (lu.montant && !(flt(p.montant) > 0)) { p.montant = lu.montant; p._suit = false; }
          if (lu.echeance && !p.date) p.date = lu.echeance;
          render_paiements();
        }, () => flt(p.montant));
      };
      lecteur.readAsDataURL(f);
    });
    $z.find(".rcj-a-suppr").on("click", function () {
      etat.paiements.splice(parseInt($(this).closest("tr").attr("data-i"), 10), 1);
      render_paiements();
    });
    $z.find(".rcj-a-ajouter").on("click", () => {
      // La pièce ajoutée prend ce qui reste à couvrir — le plus souvent le bon montant.
      const reste = Math.max(0, flt(total_selection() - total_p, 3));
      etat.paiements.push(nouvelle_piece("Chèque", reste));
      render_paiements();
    });
  }

  function resultat(res) {
    d.hide();
    rcj_afficher_avertissements(res);
    const lignes = (res.conversions || []).map((c) => `
      <tr><td>${esc(c.bordereau)}</td><td>${esc(c.client || "")}</td>
          <td>${esc(c.commande || "")}</td>
          <td>${(c.paiements || []).map((x) =>
            `<a href="/app/payment-entry/${encodeURIComponent(x.nom)}" target="_blank">${esc(x.nom)}</a> — ${esc(x.piece)} : ${rcj_dt(x.montant)}`).join("<br>")}
            ${c.reliquat ? `<br><span style="color:#a8071a">${__("Dette restante {0} ({1})", [rcj_dt(c.reliquat), esc(c.dette)])}</span>` : ""}</td>
          <td style="text-align:right">${rcj_dt(c.montant)}</td></tr>`).join("");
    const avoirs = (res.avoirs || []).map((a) =>
      `<li>${__("Avoir client {0} — {1} : {2}", [rcj_dt(a.montant), esc(a.piece),
        `<a href="/app/payment-entry/${encodeURIComponent(a.nom)}" target="_blank">${esc(a.nom)}</a>`])}</li>`).join("");
    frappe.msgprint({
      title: __("Colis Aramex encaissés"), indicator: "green",
      message: `<p>${__("{0} colis pour {1} — {2} paiement(s) pour {3}.",
        [(res.conversions || []).length, rcj_dt(res.total_colis),
         (res.pieces || []).length, rcj_dt(res.total_pieces)])}</p>
        <div style="overflow-x:auto"><table class="table table-bordered" style="font-size:12px">
          <thead><tr><th>${__("Bordereau")}</th><th>${__("Client")}</th><th>${__("Commande")}</th>
                     <th>${__("Paiements créés")}</th><th style="text-align:right">${__("Colis")}</th></tr></thead>
          <tbody>${lignes}</tbody></table></div>
        ${avoirs ? `<ul style="margin:6px 0 0 18px;color:#0958d9">${avoirs}</ul>` : ""}`,
    });
    if (rapport && rapport._fetch) rapport._fetch();
  }

  d.show();
  rcj_masquer_code(d);
  charger();
}

// `options.verrou` : la fenêtre ne peut pas être fermée (ni croix, ni Échap, ni clic dehors)
// tant que l'appelant n'a pas appelé `liberer()` — le temps qu'une lecture automatique aboutisse
// (demande utilisateur 30/10/2026 : l'aperçu du chèque se fermait avant la fin de la lecture).
function rcj_apercu_fichier(dataUrl, nom, info_html, options) {
  options = options || {};
  const virgule = (dataUrl || "").indexOf(",");
  if (virgule < 0) return null;
  const entete = dataUrl.slice(0, virgule);
  const b64 = dataUrl.slice(virgule + 1);
  const mt = (entete.match(/data:([^;]+)/) || [])[1] || "application/octet-stream";
  let url;
  try {
    const bin = atob(b64);
    const buf = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) buf[i] = bin.charCodeAt(i);
    url = URL.createObjectURL(new Blob([buf], { type: mt }));
  } catch (e) {
    frappe.msgprint(__("Ce fichier ne peut pas être affiché."));
    return null;
  }
  const d = new frappe.ui.Dialog({
    title: nom || __("Justificatif"),
    size: "large",
    static: !!options.verrou,
    fields: [{ fieldtype: "HTML", fieldname: "zone" }],
    primary_action_label: __("Ouvrir dans un onglet"),
    primary_action: () => window.open(url, "_blank"),
    onhide: () => setTimeout(() => URL.revokeObjectURL(url), 60000),
  });
  let verrouille = !!options.verrou;
  const liberer = () => {
    if (!verrouille) return;
    verrouille = false;
    d.get_close_btn().show();
    try {
      const m = d.$wrapper.data("bs.modal");
      if (m && m._config) { m._config.backdrop = true; m._config.keyboard = true; }
    } catch (e) { /* le bouton Fermer suffit */ }
    d.set_secondary_action_label(__("Fermer"));
    d.set_secondary_action(() => d.hide());
  };
  d.fields_dict.zone.$wrapper.html(`<div class="rcj-apercu-info">${info_html || ""}</div>` + (mt === "application/pdf"
    ? `<iframe src="${url}" style="width:100%;height:70vh;border:1px solid #ddd"></iframe>`
    : `<img src="${url}" style="max-width:100%;max-height:70vh;display:block;margin:0 auto">`));
  d.show();
  return { dialogue: d, $info: d.fields_dict.zone.$wrapper.find(".rcj-apercu-info"), liberer };
}

// ── Photo d'un chèque / d'une traite ajoutée : APERÇU + LECTURE OpenAI ───────
// Dans tous les dialogues où la pièce se photographie (demande utilisateur 16/09/2026) :
// la photo s'ouvre aussitôt en aperçu pour contrôle, et le serveur la lit
// (customization_app.caisse_pieces.lire_piece). `appliquer(lu)` pré-remplit les champs
// du dialogue appelant — n°, montant, banque, échéance — l'employé vérifie et corrige.
// Une panne de lecture n'empêche rien : saisie manuelle.
// ⚠️ LA PIÈCE DIT CE QU'ELLE EST, PAS LE MODE CHOISI. On ne lisait que si la ligne était déjà
// réglée sur Chèque ou Traite : une traite photographiée sur une ligne restée « Virement » ne
// déclenchait RIEN, sans un mot, et la lecture passait pour cassée (constat en prod le
// 16/09/2026). On lit dès qu'une photo est jointe, quel que soit le mode, et ce qui est lu peut
// corriger le mode — tant que l'employé n'a pas saisi de numéro à la main.
// `attendu()` rend le montant que la ligne / le dialogue porte déjà : s'il est renseigné, le
// montant LU est confronté (RCJ_TOLERANCE_LECTURE) et l'écart est dit dans l'aperçu, puis posé
// dans `lu.ecart_montant` pour que l'appelant le montre à sa façon (30/10/2026).
// ⚠️ UNE LECTURE QUI N'ABOUTIT PAS NE PRÉ-REMPLIT RIEN (décision utilisateur 30/10/2026) : panne,
// photo illisible ou pièce vide -> la main revient à l'employé, saisie manuelle seule.
function rcj_photo_piece_ajoutee(photo, nom, mode, appliquer, attendu) {
  const esc = frappe.utils.escape_html;
  const ap = rcj_apercu_fichier(photo, nom,
    `<div class="text-muted" style="margin-bottom:8px">🤖 ${__("Lecture de la pièce en cours… la fenêtre se libère à la fin de la lecture.")}</div>`,
    { verrou: true });
  const dire = (html) => { if (ap && ap.$info) ap.$info.html(html); };
  const liberer = () => { if (ap && ap.liberer) ap.liberer(); };
  const manuel = (texte) => {
    dire(`<div class="rcj-warn-banner" style="margin-bottom:8px">⚠️ ${esc(texte)} — ${__("saisie manuelle, aucun champ pré-rempli.")}</div>`);
    liberer();
    frappe.show_alert({ message: __("Lecture impossible : saisie manuelle."), indicator: "orange" }, 6);
  };
  frappe.call({
    method: "customization_app.caisse_pieces.lire_piece",
    args: { photo, mode },
    callback: (r) => {
      const lu = r.message || {};
      if (lu.erreur) return manuel(lu.erreur);
      if (lu.lisible === false || (!lu.numero && !lu.montant)) return manuel(__("Photo peu lisible."));
      let bascule = "";
      if (lu.type_lu && lu.type_lu !== mode) {
        bascule = lu.type_lu;
        lu.mode_propose = lu.type_lu;   // `appliquer` tranche : il connaît la ligne
      }
      // Le montant attendu se lit AVANT d'appliquer : une ligne encore vide prend le montant lu,
      // elle n'a rien à comparer.
      const att = typeof attendu === "function" ? flt(attendu()) : 0;
      let compar = "";
      if (att > 0 && lu.montant) {
        lu.ecart_montant = flt(flt(lu.montant) - att, 3);
        compar = Math.abs(lu.ecart_montant) <= RCJ_TOLERANCE_LECTURE
          ? `<div style="margin-top:4px">✅ ${__("Le montant lu concorde avec le montant saisi ({0}).", [rcj_dt(att)])}</div>`
          : `<div class="rcj-warn-banner" style="margin-top:6px">⚠️ ${
              __("Le montant lu sur la pièce ({0}) diffère du montant saisi ({1}) : écart {2}. Vérifiez la pièce avant d'enregistrer.",
                 [rcj_dt(lu.montant), rcj_dt(att), rcj_dt(lu.ecart_montant)])}</div>`;
      }
      try { appliquer(lu); } catch (e) { console.error(e); }
      const bouts = [];
      if (lu.numero) bouts.push(`${__("n°")} <b>${esc(lu.numero)}</b>`);
      if (lu.montant) bouts.push(`${__("montant")} <b>${rcj_dt(lu.montant)}</b>`);
      if (lu.banque) bouts.push(`${__("banque")} <b>${esc(lu.banque)}</b>`);
      else if (lu.banque_lue) bouts.push(`${__("banque lue")} « ${esc(lu.banque_lue)} » (${__("hors liste")})`);
      if (lu.echeance) bouts.push(`${__("échéance")} <b>${frappe.datetime.str_to_user(lu.echeance)}</b>`);
      dire(`<div style="background:#e6f4ea;border-radius:6px;padding:8px 12px;margin-bottom:8px;font-size:12.5px">
          ✅ ${__("Lu sur la pièce : {0} — champs pré-remplis, vérifiez avant d'enregistrer.", [bouts.join(", ")])}
          ${bascule ? `<div style="margin-top:4px">${
            __("La pièce est un(e) {0} : le mode de la ligne suit.", [esc(bascule)])}</div>` : ""}${compar}</div>`);
      liberer();
      frappe.show_alert({ message: bascule
        ? __("Pièce lue : {0}, mode corrigé.", [bascule])
        : __("Pièce lue : champs pré-remplis."), indicator: "green" });
    },
    error: () => manuel(__("Lecture automatique indisponible.")),
  });
}


// ── Cadrage du scan : les 4 coins détectés, ajustables à la main ─────────────
// Le serveur (detecter_contour) propose le quadrilatère ; l'employé déplace les
// poignées sur la photo (souris ou doigt) puis valide — ces coins font foi pour
// le redressement (warpPerspective côté serveur). « Photo entière » = pas de
// recadrage imposé, le serveur garde son comportement automatique.
function rcj_cadrage(photo, onDone) {
  frappe.call({
    method: "customization_app.caisse_depenses.detecter_contour",
    args: { photo },
    freeze: true, freeze_message: __("Détection du document…"),
    callback: (r) => {
      const m = r.message || {};
      // Un PDF est déjà un document cadré : pas d'étape de cadrage (et un
      // <img> ne saurait pas l'afficher — il resterait bloqué sur onload).
      if (m.pdf) { onDone(null); return; }
      const img = new Image();
      img.onload = () => ouvrir(img, m);
      img.onerror = () => onDone(null);   // fichier illisible : on n'impose rien
      img.src = photo;
    },
  });

  function ouvrir(img, m) {
    const maxW = Math.min(700, window.innerWidth - 80);
    const maxH = 480;
    const k = Math.min(maxW / img.width, maxH / img.height, 1);
    const W = Math.round(img.width * k), H = Math.round(img.height * k);
    let coins = (m.coins || []).map((c) => [c[0] * k, c[1] * k]);
    if (coins.length !== 4) {
      coins = [[10, 10], [W - 10, 10], [W - 10, H - 10], [10, H - 10]];
    }
    const d = new frappe.ui.Dialog({
      title: __("Cadrage du document — ajuste les 4 coins"),
      size: "large",
      fields: [{ fieldtype: "HTML", fieldname: "zone" }],
      primary_action_label: __("Valider ce cadrage"),
      primary_action() {
        d.hide();
        onDone(coins.map((c) => [c[0] / k, c[1] / k]));
      },
      secondary_action_label: __("Photo entière"),
      secondary_action() { d.hide(); onDone(null); },
    });
    d.fields_dict.zone.$wrapper.html(`
      <div class="text-muted" style="font-size:11px;margin-bottom:4px">${m.detecte
        ? __("Contour détecté automatiquement — déplace les coins si besoin.")
        : __("Aucun contour net détecté — place les coins toi-même.")}</div>
      <canvas class="rcj-cadre" width="${W}" height="${H}"
              style="max-width:100%;touch-action:none;cursor:crosshair;border:1px solid #ddd"></canvas>`);
    const canvas = d.fields_dict.zone.$wrapper.find("canvas.rcj-cadre")[0];
    const ctx = canvas.getContext("2d");
    function dessiner() {
      ctx.drawImage(img, 0, 0, W, H);
      // Voile sombre HORS de la zone retenue : on voit ce qui sera coupé.
      ctx.save();
      ctx.fillStyle = "rgba(0,0,0,0.45)";
      ctx.beginPath();
      ctx.rect(0, 0, W, H);
      ctx.moveTo(coins[0][0], coins[0][1]);
      for (let i = 3; i >= 0; i--) ctx.lineTo(coins[i][0], coins[i][1]);
      ctx.closePath();
      ctx.fill("evenodd");
      ctx.restore();
      ctx.strokeStyle = "#2e7d32"; ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(coins[0][0], coins[0][1]);
      for (let i = 1; i < 4; i++) ctx.lineTo(coins[i][0], coins[i][1]);
      ctx.closePath(); ctx.stroke();
      coins.forEach((c) => {
        ctx.beginPath(); ctx.arc(c[0], c[1], 7, 0, 2 * Math.PI);
        ctx.fillStyle = "#fff"; ctx.fill(); ctx.stroke();
      });
    }
    let actif = -1;
    const pos = (ev) => {
      const r = canvas.getBoundingClientRect();
      const p = ev.touches ? ev.touches[0] : ev;
      // max-width:100% peut réduire l'affichage : reconvertir en pixels canvas.
      return [(p.clientX - r.left) * (W / r.width), (p.clientY - r.top) * (H / r.height)];
    };
    const debut = (ev) => {
      const [x, y] = pos(ev);
      let best = -1, bd = 1e9;
      coins.forEach((c, i) => {
        const dd = Math.hypot(c[0] - x, c[1] - y);
        if (dd < bd) { bd = dd; best = i; }
      });
      if (bd <= 28) { actif = best; ev.preventDefault(); }
    };
    const bouge = (ev) => {
      if (actif < 0) return;
      const [x, y] = pos(ev);
      coins[actif] = [Math.max(0, Math.min(W, x)), Math.max(0, Math.min(H, y))];
      dessiner();
      ev.preventDefault();
    };
    const fin = () => { actif = -1; };
    canvas.addEventListener("mousedown", debut);
    canvas.addEventListener("mousemove", bouge);
    window.addEventListener("mouseup", fin);
    canvas.addEventListener("touchstart", debut, { passive: false });
    canvas.addEventListener("touchmove", bouge, { passive: false });
    canvas.addEventListener("touchend", fin);
    d.show();
    dessiner();
  }
}


// ── Fournisseur douteux : on demande, on ne crée jamais un doublon en silence ─
// Le serveur rapproche par MATRICULE FISCAL d'abord (il identifie le
// contribuable), puis par nom normalisé. Quand rien n'est certain mais que des
// fiches ressemblent, c'est l'utilisateur qui tranche.
function rcj_choisir_fournisseur(m, onChoix) {
  const esc = frappe.utils.escape_html;
  const lu = m.fournisseur || "";
  const options = (m.fournisseur_candidats || []).map((c, i) => `
    <label style="display:block;padding:6px 8px;border:1px solid #eee;border-radius:6px;margin-bottom:4px">
      <input type="radio" name="rcj-four" value="${esc(c.name)}" ${i === 0 ? "checked" : ""}>
      <strong>${esc(c.supplier_name)}</strong>
      ${c.tax_id ? `<span class="text-muted"> — ${__("MF")} ${esc(c.tax_id)}</span>` : ""}
      <span class="text-muted" style="font-size:11px"> (${Math.round(c.score * 100)} %)</span>
    </label>`).join("");
  const d = new frappe.ui.Dialog({
    title: __("Quel fournisseur ?"),
    fields: [{ fieldtype: "HTML", fieldname: "zone" }],
    primary_action_label: __("Utiliser cette fiche"),
    primary_action() {
      const choix = d.$wrapper.find("input[name=rcj-four]:checked").val();
      d.hide();
      onChoix(choix || null);
    },
    secondary_action_label: __("➕ Nouveau fournisseur"),
    secondary_action() { d.hide(); onChoix(null); },
  });
  d.fields_dict.zone.$wrapper.html(`
    <p>${__("Lu sur la facture : <strong>{0}</strong>{1}.", [esc(lu),
      m.matricule ? __(" (MF {0})", [esc(m.matricule)]) : ""])}</p>
    <p class="text-muted" style="font-size:12px">${
      __("Des fiches existantes ressemblent — choisis la bonne pour éviter un doublon, ou crée un nouveau fournisseur.")}</p>
    ${options}`);
  d.show();
}


// ── Part mise en stock d'une dépense (10/11/2026) ────────────────────────────
// Les lignes lues sur la pièce ; l'employé coche celles qui partent en stock et confirme
// l'article, la quantité, le prix HT. Le serveur (caisse_stock_partiel) ventile, crée l'avance
// et la commande d'achat pour la part cochée ; le reste est la dépense.
function rcj_articles_coches(etat) {
  const infos = rcj_bls_coches_infos(etat);
  return (etat.articles || [])
    .filter((a) => a.coche && a.item_code && flt(a.qty) > 0 && !rcj_ligne_deja_recue(a, infos))
    .map((a) => ({ item_code: a.item_code, qty: flt(a.qty), rate: flt(a.rate), designation: a.designation,
                   bl_cle: a.bl_cle || "", code: a.code || "",
                   // La mémoire des articles (25/11/2026) : ce que la lecture avait proposé, pour apprendre le choix.
                   suggestion_item: a.suggestion_item || null, suggestion_source: a.suggestion_source || "",
                   suggestion_cle: a.suggestion_cle || null }));
}

// D'où vient l'article d'une ligne (mémoire des articles du fournisseur, 25/11/2026) : appris, deviné, ou choisi
// par l'employé — un choix est retenu à l'enregistrement.
// `art` : l'article REÇU d'une ligne de la rubrique d'un BL coché (rcj_article_recu) — c'est lui que la ligne montre.
function rcj_source_article(a, recue, art) {
  const esc = frappe.utils.escape_html;
  if (art) {
    // Ce que l'enregistrement fera, dit par le SERVEUR avec la règle de l'apprentissage (caisse_bl.issues_apprentissage :
    // la première clé de la ligne, le code s'il existe) — pas deviné d'après la proposition (relecture du 25/11/2026).
    if (!art.item_code) {
      return `<span class="text-muted">${__("ligne couverte par le BL, sans certitude sur l'article : rien n'est retenu")}</span>`;
    }
    if (art.ambigu) {
      return `<span class="text-muted">${__("deux articles reçus pour le même libellé : rien n'est retenu")}</span>`;
    }
    if (art.issue === "creer") {
      return `<span style="color:#1a7f37">📦 ${__("article de la réception du BL — retenu pour les prochaines factures")}</span>`;
    }
    if (art.issue === "confirmer") {
      return `<span style="color:#1a7f37">🧠 ${__("déjà appris ({0}) — confirmé par la réception", [art.fois || 1])}</span>`;
    }
    if (art.issue === "corriger") {
      return `<span style="color:#b35900">⚠ ${__("la mémoire dit {0} pour cette ligne : elle est gardée, à vérifier", [esc(art.ancien || "?")])}</span>`;
    }
    return `<span class="text-muted">${__("article de la réception du BL")}</span>`;
  }
  if (!a.item_code) return "";
  if (recue) return `<span class="text-muted">${__("ligne couverte par le BL : rien n'est retenu")}</span>`;
  if (a.item_code !== (a.suggestion_item || null)) {
    return `<span style="color:#1f4e8c">✎ ${__("votre choix — sera retenu")}</span>`;
  }
  if (a.suggestion_source === "appris") {
    return `<span style="color:#1a7f37">🧠 ${__("appris ({0})", [a.suggestion_fois || 1])}</span>`;
  }
  if (a.suggestion_source === "devine") return `<span style="color:#b35900">? ${__("deviné — vérifiez")}</span>`;
  return "";
}

// ── BL déjà reçus que la facture couvre (25/11/2026) ─────────────────────────
// Le serveur (customization_app.caisse_bl) lit les BL cités par la facture et les range face aux BL OUVERTS du
// fournisseur : « reconnu » (le n° imprimé est celui de la fiche) coché d'office ; « même montant » ou « mêmes
// articles » proposés ; les autres BL ouverts, cochables à la main. Un BL coché n'est PAS racheté : sa réception est
// soldée, sa fiche close. L'état vit dans `etat.bls` (réponse du serveur) et `etat.bls_coches` (noms des fiches).
// L'empreinte des lignes lues (quantité, code, désignation, rubrique), telles que charger_bls les a envoyées.
function rcj_empreinte_lignes(articles) {
  return JSON.stringify((articles || []).map((a) => [flt(a.qty), a.code || "", a.designation || "", a.bl_cle || ""]));
}

function rcj_bls_coches_infos(etat) {
  const coches = new Set(etat.bls_coches || []);
  // `appariees` (rang de la ligne → article reçu) ne vaut que pour les lignes telles que le serveur les a vues : une
  // quantité corrigée depuis (en place) ou une lecture refaite la rend caduque (relecture du 25/11/2026).
  const pour_ces_lignes = !!etat.bls_empreinte && etat.bls_empreinte === rcj_empreinte_lignes(etat.articles);
  return ((etat.bls && etat.bls.bls) || []).filter((b) => coches.has(b.name))
    .map((b) => ({ numero_bl: b.numero_bl, cles: b.cles || [], items: b.items || [], recu: flt(b.recu) > 0,
                   valeur: flt(b.recu), recus: b.recus || [], appariees: pour_ces_lignes ? (b.appariees || []) : [] }));
}

// L'article REÇU pour la ligne `i`, imprimée sous la rubrique d'un BL coché et reçu en stock (25/11/2026 : la ligne
// grisée montrait la devinette, pas l'article de la réception) -> {bl, item_code, item_name} quand le serveur l'a
// apparié à sa réception (caisse_bl.articles_de_la_rubrique), {bl, recus} sinon ; null hors d'une telle rubrique.
function rcj_article_recu(i, a, infos) {
  if (!a.bl_cle) return null;
  const b = infos.find((x) => x.cles.includes(a.bl_cle));
  if (!b || !b.recu) return null;
  const p = b.appariees.find((x) => x.i === i);
  if (!p) return { bl: b.numero_bl || "?", item_code: null, recus: b.recus };
  // Même clé (code, sinon libellé) appariée à un AUTRE article sur un BL coché : l'enregistrement n'apprend rien
  // (correspondance_articles.paires_sures) — l'écran le dit aussi.
  const ambigu = !!p.cle && infos.some((x) => x.recu && x.appariees.some((q) => q.cle === p.cle && q.item_code !== p.item_code));
  return { bl: b.numero_bl || "?", item_code: p.item_code, item_name: p.item_name || "", issue: p.issue || "",
           ancien: p.ancien || "", fois: p.fois || 0, ambigu };
}

// La case « Article ERPNext » d'une telle ligne : l'article reçu, en lecture seule — la ligne n'est pas rachetée.
function rcj_cellule_article_recu(art) {
  const esc = frappe.utils.escape_html;
  if (art.item_code) {
    return `<div class="rcj-art-recu-item" style="padding:4px 0"><b>${esc(art.item_code)}</b>${
      art.item_name && art.item_name !== art.item_code ? `<div class="text-muted" style="font-size:11px">${esc(art.item_name)}</div>` : ""}</div>`;
  }
  const liste = (art.recus || []).map((r) => `${esc(r.item_code)} × ${String(flt(r.qty)).replace(".", ",")}`).join(" · ");
  return `<div class="rcj-art-recu-item text-muted" style="font-size:11.5px;padding:4px 0">${
    liste ? __("Reçu sur le BL {0} : {1}", [esc(art.bl), liste]) : __("Reçu sur le BL {0}", [esc(art.bl)])}</div>`;
}

// Miroir de caisse_bl.ligne_deja_recue : la ligne lue sous la rubrique d'un BL coché est reçue ; sans rubrique, une
// ligne dont l'article est dans la réception d'un BL coché aussi. -> le n° du BL, ou null.
function rcj_ligne_deja_recue(a, infos) {
  const cle = a.bl_cle || "";
  // Un BL sans réception (commande pas encore faite) n'a rien fait entrer en stock : ses lignes restent libres.
  if (cle) {
    const b = infos.find((x) => x.cles.includes(cle));
    return b && b.recu ? (b.numero_bl || "?") : null;
  }
  for (const b of infos) if (b.recu && a.item_code && b.items.includes(a.item_code)) return b.numero_bl || "?";
  return null;
}

// ── « Facture d'achat » qui couvre des BL (26/11/2026, customization_app.caisse_facture_bl) ─────────────────────────
// Le même bloc « BL de cette facture » qu'en dépense, mais le BL reconnu est FACTURÉ depuis sa réception (rien racheté,
// rien en charge), les lignes jamais reçues sont reçues en stock à l'enregistrement, et la facture d'achat part en
// brouillon chez le comptable. Demande du 26/11/2026 : la facture SCPS FT26080301, toute en marchandise, avait dû être
// saisie en dépense — seul ce type reconnaissait le BL déjà reçu.
function rcj_type_avec_bls(d) {
  const t = d.get_value("type_depense") || "";
  return t === "Dépense avec facture" || t === "Facture d'achat";
}
function rcj_achat_bl(d, etat) {
  return (d.get_value("type_depense") || "") === "Facture d'achat" && !etat.est_bl && !etat.sans_choix_stock;
}
// Des BL sont en jeu (cités par la facture, ou cochés à la main) : les lignes d'articles sont alors lues. `achat_sans_bl` :
// l'employé a renoncé (lignes illisibles) — la facture part sans BL, le comptable les rattachera comme avant.
// `achat_avec_lignes` : la pièce vient de « Dépense avec facture » par le bouton « Saisir en Facture d'achat », ses
// lignes déjà lues et choisies sont gardées (elles seront reçues), même sans BL.
function rcj_achat_bl_en_jeu(d, etat) {
  return rcj_achat_bl(d, etat) && !!etat.analyse_faite && !etat.achat_sans_bl
    && ((etat.bls_cites || []).length > 0 || (etat.bls_coches || []).length > 0 || !!etat.achat_avec_lignes);
}
// Les lignes à recevoir (pas sous un BL coché déjà reçu) qui n'ont pas encore d'article ou de quantité.
function rcj_achat_lignes_sans_article(etat) {
  const infos = rcj_bls_coches_infos(etat);
  return (etat.articles || []).filter((a) => !rcj_ligne_deja_recue(a, infos) && !(a.item_code && flt(a.qty) > 0)).length;
}

// En facture d'achat : les BL dont des lignes À RECEVOIR portent la rubrique alors qu'ils ont DÉJÀ leur fiche — pas
// cochée (le BL reconnu décoché), bloquée, ou déjà couverte. Les recevoir ferait entrer leurs articles en stock une
// 2e fois : l'enregistrement attend (le serveur refuse aussi, caisse_facture_bl.bls_en_double). -> [{numero, motif, a_cocher}]
function rcj_achat_bls_en_double(etat) {
  const infos = rcj_bls_coches_infos(etat);
  const cles = new Set((etat.articles || []).filter((a) => a.bl_cle && !rcj_ligne_deja_recue(a, infos)).map((a) => a.bl_cle));
  if (!cles.size) return [];
  const coches = new Set(etat.bls_coches || []);
  const out = [];
  ((etat.bls && etat.bls.bls) || []).forEach((b) => {
    if (coches.has(b.name) || !(b.cles || []).some((c) => cles.has(c))) return;
    out.push({ numero: b.numero_bl || "?", motif: b.bloquant ? (b.motif || "") : "", a_cocher: !b.bloquant });
  });
  ((etat.bls && etat.bls.deja_couverts) || []).forEach((c) => {
    if (c.cle && cles.has(c.cle)) {
      out.push({ numero: c.numero || "?", motif: __("déjà couvert par {0}", [c.couvert_par || c.fiche || "?"]), a_cocher: false });
    }
  });
  return out;
}

// Le contrôle du total en facture d'achat, AVANT d'enregistrer (demande du 26/11/2026 : « le total de la facture par
// rapport à ce qui est écrit est vérifié ? »). Miroir de caisse_facture_bl.partage_hors_ht / ecart_admis : réceptions
// (BL déjà reçus + lignes à recevoir) + TVA + timbre face au TTC lu ; quelques millimes = arrondi ; au-delà de
// max(1 DT, 1 % du TTC) le serveur refuse. -> {recalcule, ttc, timbre, arrondi, ecart, refuse}
function rcj_achat_controle_total(etat, montant, montant_tva) {
  const ttc = flt(montant), tva = flt(montant_tva);
  const ht = rcj_articles_coches(etat).reduce((t, a) => t + a.qty * a.rate, 0)
    + rcj_bls_coches_infos(etat).filter((b) => b.recu).reduce((t, b) => t + b.valeur, 0);
  const reste = Math.round((ttc - tva - ht) * 1000) / 1000;
  const tol = 0.02 + 0.005 * (etat.articles || []).length;
  const lu = Math.max(0, flt(etat.timbre));
  const timbre = lu > 0 && reste >= lu - tol ? lu : 0;
  const apres = Math.round((reste - timbre) * 1000) / 1000;
  const juste = Math.abs(apres) <= tol;
  return { recalcule: Math.round((ht + tva + timbre) * 1000) / 1000, ttc, timbre, arrondi: juste ? apres : 0,
           ecart: juste ? 0 : apres, refuse: !juste && Math.abs(apres) > Math.max(1, 0.01 * Math.abs(ttc)) };
}

// « Sans les BL » : la facture d'achat part comme avant le 26/11/2026 (fiche pour le comptable, qui rattachera les BL).
function rcj_achat_sans_bl(d, etat, sinon) {
  etat.achat_sans_bl = true; etat.achat_avec_lignes = false; etat.bls_coches = [];
  if (d.rcj_maj_bls) d.rcj_maj_bls(); else if (sinon) sinon();
}

function rcj_zone_bls(d, etat, apres) {
  const $z = d.fields_dict.zone_bls && d.fields_dict.zone_bls.$wrapper;
  if (!$z) return;
  const esc = frappe.utils.escape_html;
  const cites = etat.bls_cites || [];
  const r = etat.bls;
  const achat = rcj_achat_bl(d, etat);
  if (etat.sans_choix_stock || !etat.analyse_faite || etat.est_bl || (achat && etat.achat_sans_bl)
      || !rcj_type_avec_bls(d) || (!r && !cites.length && !etat.bls_chargement)) {
    $z.empty(); return;
  }
  const cadre = (html) => `<div style="border:1px solid #c7d2fe;background:#eef2ff;border-radius:8px;padding:8px 10px;margin:6px 0">
      <div style="font-size:13px;margin-bottom:2px">📦 <b>${__("BL de cette facture")}</b></div>${html}</div>`;
  const jour = (x) => (x ? frappe.datetime.str_to_user(String(x).slice(0, 10)) : "");
  if (etat.bls_chargement) {
    $z.html(cadre(`<div class="text-muted" style="font-size:12px">🔎 ${__("Recherche des BL déjà reçus du fournisseur…")}</div>`));
    return;
  }
  if (!r) {
    // Des BL sont cités mais le fournisseur n'est pas encore confirmé : on ne sait pas encore lesquels sont reçus.
    $z.html(cadre(`<div style="font-size:12.5px">${__("La facture cite : {0}.", [cites.map((c) => esc(c.numero)).join(", ")])}
        ${etat.fournisseur_candidats ? `<button type="button" class="btn btn-xs btn-default rcj-bl-four" style="margin-left:6px">${__("Confirmer le fournisseur")}</button>`
          : `<span class="text-muted">${__("Fournisseur inconnu : aucun BL n'est encore saisi chez lui.")}</span>`}</div>`));
    $z.find(".rcj-bl-four").on("click", () => rcj_choisir_fournisseur(etat.fournisseur_candidats, (choix) => {
      etat.supplier = choix;
      etat.nouveau_fournisseur = !choix;
      if (d.rcj_charger_bls) d.rcj_charger_bls();
    }));
    return;
  }
  const cartes = r.bls || [];
  if (!cartes.length && !(r.inconnus || []).length && !(r.deja_couverts || []).length) { $z.empty(); return; }
  const coches = new Set(etat.bls_coches || []);
  const NIVEAU = { trouve: __("reconnu : son n° est imprimé sur la facture"), possible: __("même montant qu'un BL de la facture"),
                   probable: __("mêmes articles et quantités que la facture"), autre: __("autre BL ouvert du fournisseur") };
  const CONTROLE = { conforme: `<span style="color:#1a7f37">✔ ${__("montant conforme")}</span>`,
                     timbre: `<span style="color:#1a7f37">✔ ${__("montant conforme au timbre près")}</span>`,
                     a_verifier: `<span style="color:#b35900">⚠ ${__("montant différent : à vérifier")}</span>` };
  const carte = (b) => {
    const pris = coches.has(b.name);
    return `<div style="border:1px solid ${pris ? "#9bd3a8" : "#e2e6e9"};background:${pris ? "#f3faf5" : "#fff"};border-radius:8px;padding:7px 9px;margin-top:6px">
      <label style="display:flex;gap:8px;align-items:flex-start;margin:0;font-weight:normal;cursor:${b.bloquant ? "default" : "pointer"}">
        <input type="checkbox" class="rcj-bl-coche" data-bl="${esc(b.name)}" ${pris ? "checked" : ""} ${b.bloquant ? "disabled" : ""} style="margin-top:3px">
        <span style="flex:1;font-size:13px"><b>BL ${esc(b.numero_bl || "?")}</b>${b.date ? ` ${__("du")} ${esc(jour(b.date))}` : ""} — ${rcj_dt(b.montant)}
          <div class="text-muted" style="font-size:11.5px">${esc(NIVEAU[b.niveau] || "")}${b.controle ? " · " + CONTROLE[b.controle] : ""}</div>
          ${b.bloquant ? `<div style="color:#c0392b;font-size:12px">⛔ ${esc(b.motif)}</div>` : ""}
          ${b.niveau === "trouve" && !b.bloquant && !pris ? `<div style="color:#b35900;font-size:12px">${achat
            ? __("Décoché : ses articles sont déjà en stock — recochez-le pour enregistrer.")
            : __("Décoché : ce BL restera ouvert, et la facture sera payée sans le solder.")}</div>` : ""}
          ${achat && b.paye_livraison && !b.bloquant ? `<div style="color:#b35900;font-size:12px">⚠ ${
            __("Déjà payé à la livraison : ce paiement sera repris par la facture d'achat — ne payez ici que le reste de la facture.")}</div>` : ""}
          ${!b.bloquant && !(flt(b.recu) > 0) ? `<div style="color:#1f4e8c;font-size:12px">${achat
            ? __("Pas encore entré en stock (aucune réception) : ses articles sont reçus avec cette facture.")
            : __("Pas encore entré en stock (aucune réception) : la facture le clôt ; mettez ses articles en stock avec « En partie achat ».")}</div>` : ""}
        </span>
      </label>
      <details style="font-size:11.5px;margin:4px 0 0 24px"><summary class="text-muted" style="cursor:pointer">${__("Détail")}</summary>
        <div class="text-muted">${__("Fiche")} ${esc(b.name)} · ${__("reçu en stock : {0} HT", [rcj_dt(b.recu)])}${b.cite && b.cite.total_ttc ? ` · ${__("facture : {0} TTC", [rcj_dt(b.cite.total_ttc)])}` : ""}${b.cite && b.ecart_ht !== null && b.ecart_ht !== undefined ? ` · ${__("facturé {0} HT, écart {1}", [rcj_dt(b.cite.total_ht), rcj_dt(b.ecart_ht)])}` : ""}</div>
      </details></div>`;
  };
  const principaux = cartes.filter((b) => b.niveau !== "autre");
  const autres = cartes.filter((b) => b.niveau === "autre");
  const n = coches.size;
  const verdict = n
    ? `✅ <b>${n > 1 ? __("{0} BL déjà reçus, couverts par cette facture", [n]) : __("1 BL déjà reçu, couvert par cette facture")}</b> — ${achat
      ? __("rien n'est racheté : sa réception est facturée par cette facture d'achat.")
      : __("rien n'est racheté : sa réception est soldée, le BL est clos.")}`
    : principaux.length ? `ℹ️ ${__("Un BL de ce fournisseur pourrait être couvert par cette facture : cochez-le s'il l'est.")}`
      : autres.length ? `ℹ️ ${__("Ce fournisseur a des BL ouverts : cochez celui que la facture couvre, s'il y en a un.")}` : "";
  const deja = (r.deja_couverts || []).map((c) => `<div style="color:#c0392b;font-size:12px;margin-top:5px">⚠ ${
    __("BL {0} déjà couvert ({1}) : cette facture est peut-être déjà saisie.", [esc(c.numero), esc(c.couvert_par || c.fiche)])}</div>`).join("");
  const inconnus = (r.inconnus || []).map((c) => `<div class="text-muted" style="font-size:12px;margin-top:5px">○ BL ${esc(c.numero)}${
    c.date ? ` ${__("du")} ${esc(jour(c.date))}` : ""}${c.total_ttc ? ` — ${rcj_dt(c.total_ttc)}` : ""} : ${
    achat ? __("jamais saisi — ses articles sont reçus en stock avec cette facture.")
      : __("jamais saisi — reste en dépense (ou en stock si vous cochez ses articles).")}</div>`).join("");
  const plus = autres.length ? `<details style="margin-top:6px" ${autres.some((b) => coches.has(b.name)) ? "open" : ""}>
      <summary style="cursor:pointer;font-size:12px">${__("Autres BL ouverts du fournisseur ({0})", [autres.length])}</summary>
      ${autres.map(carte).join("")}</details>` : "";
  $z.html(cadre(`<div style="font-size:12.5px">${verdict}</div>${principaux.map(carte).join("")}${deja}${inconnus}${plus}`));
  $z.find(".rcj-bl-coche").on("change", (e) => {
    const nom = $(e.currentTarget).attr("data-bl");
    const s = new Set(etat.bls_coches || []);
    if (e.currentTarget.checked) s.add(nom); else s.delete(nom);
    etat.bls_coches = [...s];
    // Lignes changées depuis le calcul de l'appariement (une quantité corrigée) : on le redemande, les cases restent.
    if (e.currentTarget.checked && etat.articles_lus && (etat.articles || []).length && d.rcj_charger_bls
        && etat.bls_empreinte !== rcj_empreinte_lignes(etat.articles)) {
      d.rcj_charger_bls();
      return;
    }
    rcj_zone_bls(d, etat, apres);
    if (apres) apres();
  });
}

// Le partage n'est JAMAIS lancé d'office (demande utilisateur 11/11/2026) : une fois la facture
// analysée, l'employé choisit « Seulement dépense » ou « En partie achat ». C'est ce second bouton
// qui lance la lecture des lignes d'articles ; « Enregistrer » reste verrouillé tant que le choix
// n'est pas fait (cf. maj_bouton). `etat.choix_stock` : null (pas choisi) | "depense" | "achat".
function rcj_zone_articles(d, etat, API, apres) {
  const $z = d.fields_dict.zone_articles && d.fields_dict.zone_articles.$wrapper;
  if (!$z) return;
  const maj = () => { if (apres) apres(); };
  const redessiner = () => rcj_zone_articles(d, etat, API, apres);
  // Hors « Dépense avec facture » analysée (et en correction : une part stock ne se corrige pas),
  // il n'y a rien à choisir.
  const achat = rcj_achat_bl(d, etat);
  if (etat.sans_choix_stock || !etat.analyse_faite
      || ((d.get_value("type_depense") || "") !== "Dépense avec facture" && !achat)) {
    $z.empty(); maj(); return;
  }
  if (achat) {
    // « Facture d'achat » : rien à choisir, tout est marchandise. Les lignes ne sont lues que si des BL sont en jeu ;
    // sinon la facture part telle quelle chez le comptable, comme avant le 26/11/2026.
    if (!rcj_achat_bl_en_jeu(d, etat)) {
      if (etat.choix_stock) { etat.choix_stock = null; etat.articles = []; etat.articles_lus = false; etat.lecture_articles = false; }
      $z.empty(); maj(); return;
    }
    etat.choix_stock = "achat";
  }
  const changer = `<button type="button" class="btn btn-xs btn-default rcj-choix-changer" style="margin-left:8px">${__("Changer")}</button>`;
  const brancher_changer = () => $z.find(".rcj-choix-changer").on("click", () => {
    etat.choix_stock = null; etat.articles = []; etat.lecture_articles = false; redessiner();
  });
  if (!etat.choix_stock) {
    $z.html(`<div style="font-size:12.5px;margin:6px 0 4px"><b>${__("Cette pièce est-elle…")}</b>
        <span class="text-muted">— ${__("choisissez pour pouvoir enregistrer")}</span></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:6px">
        <button type="button" class="btn btn-default btn-sm rcj-choix-depense">💸 ${__("Seulement dépense")}</button>
        <button type="button" class="btn btn-default btn-sm rcj-choix-achat">📦 ${__("En partie achat (articles en stock)")}</button>
      </div>`);
    $z.find(".rcj-choix-depense").on("click", () => { etat.choix_stock = "depense"; redessiner(); });
    $z.find(".rcj-choix-achat").on("click", () => { etat.choix_stock = "achat"; etat.articles = []; etat.articles_lus = false; redessiner(); });
    maj(); return;
  }
  if (etat.choix_stock === "depense") {
    $z.html(`<div style="font-size:12.5px;margin:6px 0">💸 <b>${__("Seulement dépense")}</b>
      <span class="text-muted">— ${__("rien ne part en stock")}</span>${changer}</div>`);
    brancher_changer(); maj(); return;
  }
  // Lecture en cours (le bloc des BL se redessine pendant qu'elle tourne) : on ne la relance pas.
  if (etat.lecture_articles && !etat.articles_lus && $z.find(".rcj-art-liste").length) { maj(); return; }
  // « En partie achat » : lecture des lignes de la pièce, lancée par ce choix.
  $z.html(achat
    ? `<div style="font-size:12.5px;margin:6px 0">🧾 <b>${__("Facture d'achat sur BL")}</b>
        <span class="text-muted">— ${__("les lignes déjà reçues sont facturées, les autres sont reçues en stock")}</span></div>
      <div class="rcj-art-liste"></div>`
    : `<div style="font-size:12.5px;margin:6px 0">📦 <b>${__("En partie achat")}</b>${changer}</div>
    <div class="rcj-art-liste"></div>`);
  brancher_changer();
  const $l = $z.find(".rcj-art-liste");
  if (etat.articles_lus) { rcj_rendre_articles(d, etat, $l); maj(); return; }
  etat.lecture_articles = true;
  maj();
  $l.html(`<div class="text-muted" style="font-size:12px;padding:6px 0">🔎 ${__("Lecture des articles de la pièce…")}</div>`);
  const photo = etat.facture;
  const sup_lu = etat.supplier || null;   // la mémoire des articles propose pour CE fournisseur
  // Réponse périmée (choix changé ou photo reprise entre-temps) : on l'ignore.
  const perime = () => etat.choix_stock !== "achat" || etat.facture !== photo || !$l.closest("body").length;
  frappe.call({
    method: API.replace("caisse_depenses", "caisse_stock_partiel") + ".lire_articles",
    args: { photo, supplier: sup_lu },
    callback: (r) => {
      if (perime()) return;
      // Depuis le 25/11/2026 : {lignes, remise_globale, …} (prix NETS des remises) ; une liste avant.
      const lu = r.message || [];
      etat.lecture = Array.isArray(lu) ? {} : lu;
      etat.articles = (Array.isArray(lu) ? lu : (lu.lignes || [])).map((a) => ({ ...a, coche: false }));
      // Fournisseur confirmé PENDANT la lecture : propose_pour ≠ supplier, et charger_bls (plus bas) repropose.
      etat.propose_pour = sup_lu;
      etat.articles_lus = true;
      etat.lecture_articles = false;
      rcj_rendre_articles(d, etat, $l);
      maj();
      if (etat.supplier && d.rcj_charger_bls) d.rcj_charger_bls();
    },
    error: () => {
      if (perime()) return;
      etat.lecture_articles = false;
      $l.html(`<div class="text-danger" style="font-size:12px">${achat
          ? __("Lignes d'articles illisibles : relancez la lecture, ou enregistrez la facture sans ses BL (le comptable les rattachera).")
          : __("Lignes d'articles illisibles. Choisissez « Seulement dépense », ou relancez la lecture.")}
        <button type="button" class="btn btn-xs btn-default rcj-art-relire" style="margin-left:8px">${__("Relire")}</button>${achat
          ? `<button type="button" class="btn btn-xs btn-default rcj-art-sans-bl" style="margin-left:8px">${__("Sans les BL")}</button>` : ""}</div>`);
      $l.find(".rcj-art-relire").on("click", redessiner);
      $l.find(".rcj-art-sans-bl").on("click", () => rcj_achat_sans_bl(d, etat, redessiner));
      maj();
    },
  });
}

function rcj_rendre_articles(d, etat, $z) {
  const esc = frappe.utils.escape_html;
  const achat = rcj_achat_bl(d, etat);
  if (!(etat.articles || []).length) {
    if (achat) {
      const n = (etat.bls_coches || []).length;
      $z.html(`<div class="text-muted" style="font-size:12px">${n
        ? __("Aucune ligne à recevoir lue sur la facture : seuls les BL cochés sont facturés, depuis leur réception.")
        : __("Aucune ligne d'article lue sur la facture : cochez le BL qu'elle couvre, ou enregistrez-la sans BL (le comptable la saisira).")}
        ${n ? "" : `<button type="button" class="btn btn-xs btn-default rcj-art-sans-bl" style="margin-left:8px">${__("Sans les BL")}</button>`}</div>`);
      $z.find(".rcj-art-sans-bl").on("click", () => rcj_achat_sans_bl(d, etat, null));
      return;
    }
    $z.html(`<div class="text-muted" style="font-size:12px">${__("Aucune ligne d'article lue sur la pièce : choisissez « Seulement dépense ».")}</div>`);
    return;
  }
  // La part stock est valorisée HT : commande d'achat sans TVA, financée par le compte de charge.
  // La dépense, elle, reste entière (tout le HT, toute la TVA, un seul paiement).
  const totaux = () => {
    const ht = rcj_articles_coches(etat).reduce((s, a) => s + a.qty * a.rate, 0);
    const montant = flt(d.get_value("montant"));
    const ht_total = montant - flt(d.get_value("tva"));
    // Remises (25/11/2026) : la remise globale répartie sur les lignes est dite ; et si toutes les lignes lues ne
    // font pas le HT de la facture (au timbre près), on le signale — une remise ou une ligne a pu échapper.
    const lecture = etat.lecture || {};
    const toutes = (etat.articles || []).reduce((s, a) => s + flt(a.qty) * flt(a.rate), 0);
    const notes = [];
    if (flt(lecture.remise_globale) > 0) {
      notes.push(`🏷️ ${__("Remise globale de {0} HT répartie sur les lignes (prix nets affichés)", [rcj_dt(lecture.remise_globale)])}`);
    }
    if (ht_total > 0 && Math.abs(toutes - ht_total) > Math.max(2, 0.01 * ht_total)) {
      notes.push(`<span class="text-warning">⚠ ${__("Les lignes lues font {0} HT, la facture {1} (montant moins TVA) : vérifiez les prix — remise ou ligne oubliée ?", [rcj_dt(toutes), rcj_dt(ht_total)])}</span>`);
    }
    $z.find(".rcj-art-notes").html(notes.map((n) => `<div>${n}</div>`).join(""));
    // Le partage du HT (25/11/2026, « il ne me montre pas combien part en HT ») : la part stock NOUVELLE, la valeur des
    // BL déjà reçus que la facture solde (caisse_bl : Dr « Stock reçus non facturés » / Cr compte de charge, à la
    // valeur de la réception), et ce qui reste en charge. La dépense, elle, est toujours une écriture entière.
    const bls = rcj_bls_coches_infos(etat).filter((b) => b.recu);
    const deja = bls.reduce((s, b) => s + b.valeur, 0);
    if (achat) {
      // « Facture d'achat sur BL » : ce qui est déjà en stock est facturé, le reste est reçu à l'enregistrement.
      const manque = rcj_achat_lignes_sans_article(etat);
      const m = [];
      if (deja > 0) {
        m.push(`✅ ${__("Déjà en stock")} (${bls.map((b) => "BL " + esc(b.numero_bl || "?")).join(", ")}) : <b>${rcj_dt(deja)}</b> HT → ${
          __("facturé depuis sa réception, rien racheté")}`);
      }
      if (ht > 0) m.push(`📦 ${__("Reçu en stock à l'enregistrement")} : <b>${rcj_dt(ht)}</b> HT → ${__("commande et réception créées")}`);
      const doubles = rcj_achat_bls_en_double(etat);
      doubles.forEach((x) => m.push(`<span class="text-danger">⛔ ${x.a_cocher
        ? __("Le BL {0} est déjà saisi : cochez-le ci-dessus — sinon ses articles entreraient en stock une 2e fois.", [esc(x.numero)])
        : __("Le BL {0} ne peut pas être facturé ici ({1}) : enregistrez « Sans les BL », le comptable s'en charge.", [esc(x.numero), esc(x.motif)])}</span>`));
      if (doubles.some((x) => !x.a_cocher)) {
        m.push(`<button type="button" class="btn btn-xs btn-default rcj-art-sans-bl">${__("Sans les BL")}</button>`);
      }
      if (manque) {
        m.push(`<span class="text-danger">⚠ ${__("{0} ligne(s) sans article : choisissez l'article de chaque ligne. Si une ligne n'est pas de la marchandise, saisissez la pièce en « Dépense avec facture ».", [manque])}</span>`);
      }
      if (!doubles.length && !manque) {
        const c = rcj_achat_controle_total(etat, montant, d.get_value("tva"));
        m.push(c.refuse
          ? `<span class="text-danger">⛔ ${__("Total NON vérifié : {0} recalculé (réceptions + TVA + timbre) pour {1} écrit sur la facture — écart {2}. Vérifiez les quantités, les prix et les BL cochés.", [rcj_dt(c.recalcule), rcj_dt(c.ttc), rcj_dt(c.ecart)])}</span>`
          : c.ecart
            ? `<span style="color:#b35900">⚠ ${__("Total à vérifier : {0} recalculé pour {1} écrit sur la facture — écart {2}, signalé au comptable.", [rcj_dt(c.recalcule), rcj_dt(c.ttc), rcj_dt(c.ecart)])}</span>`
            : `<span style="color:#1a7f37">✔ ${__("Total vérifié : {0} recalculé (réceptions + TVA + timbre) pour {1} écrit sur la facture", [rcj_dt(c.recalcule), rcj_dt(c.ttc)])}${
              Math.abs(c.arrondi) >= 0.0005 ? " — " + __("arrondi {0}", [rcj_dt(c.arrondi)]) : ""}</span>`);
      }
      if (!doubles.length) {
        m.push(`🧾 ${__("Facture d'achat de {0} TTC préparée en brouillon pour le comptable ; votre paiement devient le sien à la validation.", [`<b>${rcj_dt(montant)}</b>`])}`);
      }
      $z.find(".rcj-art-totaux").html(m.map((x) => `<div>${x}</div>`).join(""));
      $z.find(".rcj-art-totaux .rcj-art-sans-bl").on("click", () => rcj_achat_sans_bl(d, etat, null));
      return;
    }
    if (!(ht > 0) && !(deja > 0)) {
      $z.find(".rcj-art-totaux").html(`<span class="text-muted">${__("Rien de coché : cochez au moins un article, ou choisissez « Seulement dépense ».")}</span>`);
      return;
    }
    const morceaux = [];
    if (ht > 0) {
      morceaux.push(`📦 ${__("Part stock")} : <b>${rcj_dt(ht)}</b> HT → ${__("commande d'achat sans TVA, financée par le compte de charge")}`);
    }
    if (deja > 0) {
      morceaux.push(`✅ ${__("Déjà en stock")} (${bls.map((b) => "BL " + esc(b.numero_bl || "?")).join(", ")}) : <b>${rcj_dt(deja)}</b> HT → ${
        __("réception soldée, pas rachetée")}`);
    }
    const charge = ht_total - ht - deja;
    // Même tolérance que caisse_bl.controle_total (1 DT par BL — le timbre réparti dans le prix — et 1 %).
    const trop = bls.length && ht + deja > ht_total + bls.length + 0.01 * ht_total + 0.0005;
    morceaux.push(`💸 ${__("Dépense")} : <b>${rcj_dt(montant)}</b> TTC ${__("en une écriture")} (${__("dont")} <b>${rcj_dt(charge)}</b> HT ${__("hors stock")})${
      trop ? ` <span class="text-danger">— ${__("le stock dépasse le HT de la facture : un BL n'en fait sans doute pas partie")}</span>` : ""}`);
    if (!(ht > 0)) morceaux.push(`<span class="text-muted">${__("Rien d'autre à mettre en stock ? Enregistrez tel quel.")}</span>`);
    // TOUT EST MARCHANDISE (26/11/2026) : la part stock nouvelle ET les BL déjà reçus couvrent le HT, au timbre près —
    // c'est une facture d'achat, pas une dépense. Avant, seule la part NOUVELLE comptait : la facture SCPS FT26080301
    // (un BL déjà reçu + un BL jamais saisi) n'était pas signalée, et « Facture d'achat » ne connaissait pas les BL.
    // (TTC − TVA porte le timbre : 1 DT de « charge » est normal ; 1 DT de plus par BL dont le prix reçu porte le sien.)
    const infos_t = rcj_bls_coches_infos(etat);
    const en_charge = (etat.articles || []).filter((a) => !a.coche && !rcj_ligne_deja_recue(a, infos_t)).length;
    if (!en_charge && Math.abs(charge) <= Math.max(1.5, 0.01 * ht_total) + bls.length) {
      morceaux.push(`<div style="border:1px solid #f5c26b;background:#fff8e6;border-radius:8px;padding:7px 9px;margin-top:6px">🧾 <b>${
        __("Tout le HT est de la marchandise")}</b> : ${__("c'est une facture d'achat, pas une dépense — rien ne doit passer en charge.")}
        <button type="button" class="btn btn-xs btn-primary rcj-vers-achat" style="margin-left:6px">${__("Saisir en « Facture d'achat »")}</button></div>`);
    }
    $z.find(".rcj-art-totaux").html(morceaux.map((m) => `<div>${m}</div>`).join(""));
    $z.find(".rcj-vers-achat").on("click", () => { if (d.rcj_vers_facture_achat) d.rcj_vers_facture_achat(); });
  };
  // Une ligne d'un BL déjà reçu et coché « couvert » ne repart pas en stock (25/11/2026) : grisée, non cochable.
  const infos = rcj_bls_coches_infos(etat);
  const recues = etat.articles.map((a) => rcj_ligne_deja_recue(a, infos));
  // En facture d'achat, toute ligne qui n'est pas déjà reçue EST à recevoir : la case n'est pas un choix.
  etat.articles.forEach((a, i) => { a.coche = recues[i] ? false : (achat ? true : a.coche); });
  // Ligne de la rubrique d'un BL reçu : elle montre l'article de la réception, en lecture seule (quantité et prix
  // aussi — elle n'est pas rachetée, et l'apprentissage apparie sur ces quantités).
  const arts = etat.articles.map((a, i) => (recues[i] ? rcj_article_recu(i, a, infos) : null));
  // Une ligne dont l'article change : « déjà reçue » recalculé pour elle seule (le focus de l'employé reste où il est).
  const maj_ligne_recue = (i, $tr) => {
    const a = etat.articles[i];
    const bl = rcj_ligne_deja_recue(a, infos);
    if (bl) { a.coche = false; }
    $tr.css("opacity", bl ? ".55" : "");
    if (!bl && achat) { a.coche = true; }
    $tr.find(".rcj-art-coche").prop("disabled", !!bl || achat).prop("checked", !!a.coche);
    $tr.find(".rcj-art-recue").remove();
    if (bl) $tr.find("td").eq(1).append(`<div class="rcj-art-recue" style="color:#1a7f37;font-size:11px">✔ ${__("déjà reçue (BL {0}) : couverte, pas rachetée", [esc(bl)])}</div>`);
  };
  const rows = etat.articles.map((a, i) => `<tr data-i="${i}" style="${recues[i] ? "opacity:.55" : ""}">
      <td><input type="checkbox" class="rcj-art-coche" ${a.coche ? "checked" : ""} ${recues[i] || achat ? "disabled" : ""}></td>
      <td style="max-width:220px">${esc(a.designation || "")}${flt(a.remise_pct) > 0 && flt(a.rate_brut) > flt(a.rate)
        ? `<div class="text-muted" style="font-size:11px">${__("brut {0} − remise {1} %", [rcj_dt(a.rate_brut), String(a.remise_pct).replace(".", ",")])}</div>` : ""}${recues[i]
        ? `<div class="rcj-art-recue" style="color:#1a7f37;font-size:11px">✔ ${__("déjà reçue (BL {0}) : couverte, pas rachetée", [esc(recues[i])])}</div>` : ""}</td>
      <td class="rcj-art-item">${arts[i] ? rcj_cellule_article_recu(arts[i]) : `<div class="rcj-art-ctrl"></div>`}<div class="rcj-art-source" style="font-size:10.5px;margin-top:2px">${rcj_source_article(a, recues[i], arts[i])}</div></td>
      <td><input type="number" step="any" class="form-control input-sm rcj-art-qty" style="width:70px" value="${a.qty || 1}" ${arts[i] ? "disabled" : ""}></td>
      <td><input type="number" step="any" class="form-control input-sm rcj-art-rate" style="width:90px" value="${a.rate || 0}" ${arts[i] ? "disabled" : ""}></td>
      <td class="rcj-art-ht text-right">${rcj_dt((a.qty || 0) * (a.rate || 0))}</td>
    </tr>`).join("");
  $z.html(`<div style="font-size:12px;margin-bottom:4px"><b>📦 ${achat ? __("Articles de la facture") : __("Articles à mettre en stock")}</b>
      <span class="text-muted">— ${achat ? __("choisissez l'article de chaque ligne à recevoir ; une ligne déjà reçue est facturée telle quelle")
        : __("cochez ce qui entre en stock ; le reste est la dépense")}</span></div>
    <table class="table table-bordered table-sm" style="font-size:12px;margin-bottom:6px">
      <thead><tr><th></th><th>${__("Sur la pièce")}</th><th>${__("Article ERPNext")}</th><th>${__("Qté")}</th><th>${__("PU HT")}</th><th>${__("HT")}</th></tr></thead>
      <tbody>${rows}</tbody></table>
    <div class="rcj-art-notes" style="font-size:12px;margin-bottom:4px"></div>
    <div class="rcj-art-totaux" style="font-size:12.5px"></div>`);
  etat.articles.forEach((a, i) => {
    if (arts[i]) return;   // rien à saisir : la ligne change seulement si l'on décoche son BL (tableau redessiné)
    const $tr = $z.find(`tr[data-i="${i}"]`);
    const ctrl = frappe.ui.form.make_control({
      df: { fieldtype: "Link", options: "Item", fieldname: "item_" + i, placeholder: __("Article"),
            get_query: () => ({ filters: { is_stock_item: 1, disabled: 0 } }) },
      parent: $tr.find(".rcj-art-ctrl"), render_input: true,
    });
    ctrl.$wrapper.find(".control-label").hide();
    if (a.item_code) ctrl.set_value(a.item_code);
    ctrl.$input.on("change blur", () => {
      const avant = a.item_code || null;
      a.item_code = ctrl.get_value() || null;
      // Jamais sur une ligne déjà reçue : un simple passage dans la case la montrait cochée (grisée) — 25/11/2026.
      if (a.item_code && !a.coche && !rcj_ligne_deja_recue(a, infos)) { a.coche = true; $tr.find(".rcj-art-coche").prop("checked", true); }
      // BL couverts : l'article décide si la ligne est « déjà reçue » — seule cette ligne est remise à jour.
      if (a.item_code !== avant && infos.length) maj_ligne_recue(i, $tr);
      $tr.find(".rcj-art-source").html(rcj_source_article(a, rcj_ligne_deja_recue(a, infos)));
      totaux();
      if (d.rcj_maj_bouton) d.rcj_maj_bouton();
    });
    $tr.find(".rcj-art-coche").on("change", (e) => {
      a.coche = e.currentTarget.checked;
      if (a.coche && !a.item_code) frappe.show_alert({ message: __("Choisissez l'article ERPNext de cette ligne."), indicator: "orange" });
      // Un fournisseur est nécessaire pour la commande : s'il est ambigu, on le fait choisir ici.
      if (a.coche && !etat.supplier && etat.fournisseur_candidats) {
        rcj_choisir_fournisseur(etat.fournisseur_candidats, (choix) => {
          etat.supplier = choix;
          etat.nouveau_fournisseur = !choix;
          if (d.rcj_charger_bls) d.rcj_charger_bls();   // le fournisseur connu, ses BL ouverts aussi
        });
      }
      totaux();
      if (d.rcj_maj_bouton) d.rcj_maj_bouton();
    });
    $tr.find(".rcj-art-qty").on("change input", (e) => { a.qty = flt(e.currentTarget.value); $tr.find(".rcj-art-ht").text(rcj_dt(a.qty * flt(a.rate))); totaux(); if (d.rcj_maj_bouton) d.rcj_maj_bouton(); });
    $tr.find(".rcj-art-rate").on("change input", (e) => { a.rate = flt(e.currentTarget.value); $tr.find(".rcj-art-ht").text(rcj_dt(flt(a.qty) * a.rate)); totaux(); if (d.rcj_maj_bouton) d.rcj_maj_bouton(); });
  });
  totaux();
}

function rcj_confirmer_autre_facture(alerte, continuer) {
  if (!alerte || !alerte.empreinte || !(alerte.pieces || []).length) {
    frappe.msgprint(__("Impossible d’afficher les pièces à vérifier. La saisie reste en attente."));
    return;
  }
  const esc = frappe.utils.escape_html;
  const motifs = {
    ttc: __("Même TTC à 30 jours près"),
    remarque: __("Numéro dans la remarque"),
    reference: __("Numéro dans la référence"),
    fichier: __("Numéro dans le nom du fichier joint"),
  };
  const pieces = alerte.pieces.map((p) => `
    <li style="margin-bottom:8px">
      <a href="${esc(p.lien)}" target="_blank" rel="noopener noreferrer">${esc(p.name)} ↗</a>
      · ${esc(frappe.datetime.str_to_user(p.jour))} · ${rcj_dt(p.montant)}
      <br><small>${p.indices.map((i) => esc(motifs[i])).join(" · ")}</small>
    </li>`).join("");
  const message = `<p>${__("Vérifiez les pièces ci-dessous avant d’enregistrer. Si la facture est déjà saisie, annulez pour revenir au formulaire.")}</p>
    <ul style="max-height:40vh;overflow:auto;padding-left:20px">${pieces}</ul>`;
  // Fermer ou annuler garde la saisie ouverte. Un double clic ne doit pas l’envoyer deux fois.
  let transmis = false;
  frappe.warn(__("Doublon possible"), message, () => {
    if (transmis) return;
    transmis = true;
    continuer(alerte.empreinte);
  }, __("C’est une autre facture"));
}

// ── La banque d'un règlement bancaire (16/12/2026) ─────────────────────────────
// La société a deux banques, Zitouna et la BIAT. Virement et carte : « Payé depuis » est une question
// OBLIGATOIRE, sans valeur par défaut — c'est le défaut silencieux sur Zitouna qui a passé ACC-JV-2026-01202
// (virement de 1 667 payé par la BIAT) sur le mauvais compte (décision : « si c'est virement ou carte, demande autre
// question sur la banque »). Le chèque, lui, porte sa banque : c'est NOTRE chèque, tiré sur Zitouna ou sur la BIAT.
// Miroir de caisse_depenses.banque_societe / motif_banque — le serveur fait foi.
const RCJ_BANQUES_SOCIETE = ["Zitouna", "BIAT"];
const RCJ_MODES_BANQUE_A_CHOISIR = ["Virement", "Carte de crédit", "Traite bancaire"];

// « Zitouna », « BIAT » ou "" : laquelle des deux banques de la société ce texte désigne (« Banque Zitouna »,
// « BIAT - Agence Soukra »…). « BIAT » en mot entier ; un texte qui nomme les deux, ou aucune, rend "".
function rcj_banque_societe(texte) {
  const brut = String(texte || "");
  const plat = brut.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toUpperCase()
    .replace(/[^A-Z0-9]+/g, " ").trim();
  const biat = plat.split(" ").includes("BIAT") || plat.includes("BANQUE INTERNATIONALE ARABE")
    || /العربي الدولي|بيات/.test(brut);
  const zitouna = /ZITOUNA|ZITTOUNA|ZEITOUNA/.test(plat) || /الزيتونة|زيتونة/.test(brut);
  if (biat === zitouna) return "";
  return biat ? "BIAT" : "Zitouna";
}

// La banque que porte une ligne de règlement : la réponse « Payé depuis » (virement, carte, traite), sinon le champ
// banque du chèque. Deux champs distincts : passer d'un chèque BIAT à un virement ne répond pas à sa place.
function rcj_banque_de_ligne(p) {
  return RCJ_MODES_BANQUE_A_CHOISIR.includes(p.mode) ? (p.banque_paiement || "") : (p.banque || "");
}

// Une réponse donnée pour un autre mode ne préremplit jamais une traite, et inversement.
function rcj_changement_mode(d, etat) {
  const mode = d.get_value("mode");
  if (mode !== etat.mode_precedent && [mode, etat.mode_precedent].includes("Traite bancaire")) {
    etat.banque_paiement = null;
  }
  etat.mode_precedent = mode;
}

// Pourquoi la banque de ce règlement est refusée — "" si elle va.
function rcj_motif_banque(mode, banque) {
  const b = String(banque || "").trim();
  if (RCJ_MODES_BANQUE_A_CHOISIR.includes(mode) && !rcj_banque_societe(b)) {
    const quoi = mode === "Traite bancaire" ? __("la traite") : mode === "Virement" ? __("le virement") : __("le paiement par carte");
    return b ? __("Banque « {0} » inconnue : {1} part de Zitouna ou de la BIAT.", [b, quoi])
      : __("Choisissez la banque d’où part {0} : Zitouna ou BIAT.", [quoi]);
  }
  if (mode === "Chèque" && b && !rcj_banque_societe(b)) {
    return __("Un chèque émis par la société est tiré sur Zitouna ou sur la BIAT (banque choisie : {0}) : corrigez la banque du chèque.", [b]);
  }
  return "";
}

// Le premier règlement dont la banque manque ou ne va pas -> { raison, cible }, null si tout va.
// `paiement` : { mode, fractionne, banque_paiement, banque, lignes } ; `cible_ligne(i)` : le sélecteur d'une ligne
// du fractionné. Une ligne à 0 ne part pas : elle n'est pas exigée.
function rcj_obstacle_banque(paiement, cible_ligne) {
  if (!paiement) return null;
  if (!paiement.fractionne) {
    const choix = RCJ_MODES_BANQUE_A_CHOISIR.includes(paiement.mode);
    const raison = rcj_motif_banque(paiement.mode, choix ? paiement.banque_paiement : paiement.banque);
    if (!raison) return null;
    return { raison, cible: choix ? '[data-fieldname="zone_banque_paiement"]' : '[data-fieldname="banque"]' };
  }
  const lignes = paiement.lignes || [];
  for (let i = 0; i < lignes.length; i++) {
    if (!(flt(lignes[i].montant) > 0)) continue;
    const raison = rcj_motif_banque(lignes[i].mode, rcj_banque_de_ligne(lignes[i]));
    if (raison) {
      return { raison: __("Règlement {0} : {1}", [i + 1, raison]),
               cible: cible_ligne ? cible_ligne(i) : `.rcj-pay-l[data-i="${i}"]` };
    }
  }
  return null;
}

// Les deux gros boutons « Payé depuis : Zitouna / BIAT » — rien de choisi d'avance. Lisibles sur téléphone :
// moitié de largeur chacun, 48 px de haut. `compact` : dans une cellule de tableau (40 px, sans titre).
function rcj_html_choix_banque(choisie, compact) {
  const bouton = (b) => {
    const actif = choisie === b;
    return `<button type="button" class="rcj-banque-btn" data-banque="${b}" aria-pressed="${actif ? "true" : "false"}"
      style="flex:1 1 0;min-width:${compact ? "64px" : "0"};min-height:${compact ? "40px" : "48px"};padding:6px 8px;
             font-size:${compact ? "14px" : "17px"};font-weight:700;border-radius:10px;cursor:pointer;
             border:2px solid ${actif ? "#1f5fbf" : "#c9d1db"};background:${actif ? "#1f5fbf" : "#fff"};
             color:${actif ? "#fff" : "#1f2933"}">${actif ? "✓ " : ""}${b}</button>`;
  };
  const titre = compact ? "" : `<div style="font-weight:600;margin-bottom:6px">${__("Payé depuis :")}${
    choisie ? "" : ` <span style="color:#934000;font-weight:500">${__("à choisir")}</span>`}</div>`;
  return `<div class="rcj-banque-choix" style="margin:${compact ? "0" : "6px 0 10px"}">${titre}
    <div style="display:flex;gap:${compact ? "6px" : "10px"}">${RCJ_BANQUES_SOCIETE.map(bouton).join("")}</div></div>`;
}

// La ligne orange « ↑ Pour enregistrer — … » des fenêtres de paiement, même geste que la dépense (cf. maj_bouton
// de rcj_depense) : tant que `obstacle()` rend { raison, cible }, le bouton reste désactivé et un clic sur la ligne
// amène au champ. Retourne maj() ; maj.montrer() renvoie true (et montre) s'il reste un obstacle.
function rcj_guider_bouton(d, obstacle) {
  const $raison = $(`<button type="button" class="rcj-raison-depense" aria-live="polite"
    style="display:none;flex:0 0 100%;margin-bottom:8px;padding:7px 10px;text-align:left;white-space:normal;
           font-size:13px;font-weight:500;color:#934000;background:#fff4e5;border:1px solid #ffc787;border-radius:6px;cursor:pointer"></button>`)
    .prependTo(d.footer);
  const $bouton = d.get_primary_btn();
  const $acces = $bouton.wrap('<span style="display:inline-block"></span>').parent();
  const maj = () => {
    const o = obstacle();
    const raison = o ? o.raison : "";
    $bouton.prop("disabled", !!o).attr("title", raison).css("pointer-events", o ? "none" : "");
    $acces.attr("title", raison).css("cursor", o ? "pointer" : "");
    $raison.text(o ? "↑ " + __("Pour enregistrer") + " — " + raison : "").toggle(!!o);
    return o;
  };
  maj.montrer = () => {
    const o = maj();
    if (!o) return false;
    const element = d.$wrapper.find(o.cible).filter(":visible")[0];
    if (element) {
      const reduit = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      element.scrollIntoView({ behavior: reduit ? "instant" : "smooth", block: "center", inline: "nearest" });
      element.animate?.([{ outline: "3px solid #ef8300" }, { outline: "3px solid transparent" }],
        { duration: reduit ? 1200 : 650, iterations: reduit ? 1 : 2 });
    }
    return true;
  };
  $raison.on("click", maj.montrer);
  $acces.on("click", (e) => { if (e.target === e.currentTarget) maj.montrer(); });
  return maj;
}

// Le premier obstacle détermine à la fois le verrou, le texte et la cible du clic.
// La retenue à zéro se confirme à l'enregistrement, elle ne verrouille jamais le bouton.
// `paiement` (16/12/2026) : le règlement à l'écran ({ mode, fractionne, banque_paiement, banque, lignes }) — sa
// banque passe après la facture, dans l'ordre de la fenêtre (cf. rcj_obstacle_banque).
function rcj_etat_bouton_depense(etat, { type, avec_bls, achat, montant, tva, paiement }) {
  const bloquer = (raison, cible) => ({ bloque: true, raison, cible });
  const articles = '[data-fieldname="zone_articles"]';
  const bls = '[data-fieldname="zone_bls"]';
  if (type !== "Dépense non facturée" && !etat.analyse_faite) {
    return bloquer(__("Analysez d'abord la facture (bouton 🤖)."), ".rcj-analyser");
  }
  if (avec_bls && (etat.bls_chargement || etat.reproposition)) {
    return bloquer(__("Recherche des BL déjà reçus du fournisseur…"), bls);
  }
  // Le partage est un choix explicite, sauf en correction (11/11/2026).
  const depense = type === "Dépense avec facture";
  const avec_choix = depense && !etat.sans_choix_stock;
  if (avec_choix && !etat.choix_stock) {
    return bloquer(__("Choisissez d'abord « Seulement dépense » ou « En partie achat »."), articles);
  }
  if ((depense || (achat && !etat.articles_lus)) && etat.lecture_articles) {
    return bloquer(__("Lecture des articles de la pièce en cours…"), articles);
  }
  // Facture d'achat sur BL : les lignes doivent être lues, identifiées et le total vérifié.
  if (achat) {
    const achat_non_lu = !etat.articles_lus;
    if (achat_non_lu) return bloquer(__("Les articles de la facture ne sont pas lus : « Relire », ou « Sans les BL »."), articles);
    const achat_double = rcj_achat_bls_en_double(etat).length > 0;
    if (achat_double) return bloquer(__("Un BL de la facture est déjà saisi : cochez-le (ses articles sont déjà en stock), ou « Sans les BL »."), bls);
    const achat_sans_article = rcj_achat_lignes_sans_article(etat) > 0;
    if (achat_sans_article) return bloquer(__("Choisissez l'article de chaque ligne à recevoir."), articles);
    if (!(etat.articles || []).length && !(etat.bls_coches || []).length) {
      return bloquer(__("Rien à facturer : cochez le BL que la facture couvre, ou « Sans les BL »."), bls);
    }
    const achat_ecart = rcj_achat_controle_total(etat, montant, tva).refuse;
    if (achat_ecart) return bloquer(__("Le total recalculé ne tombe pas sur le TTC de la facture : vérifiez les quantités, les prix et les BL cochés."), ".rcj-art-totaux");
  }
  if (avec_choix && etat.choix_stock === "achat" && !rcj_articles_coches(etat).length && !(etat.bls_coches || []).length) {
    return bloquer(__("Cochez au moins un article à mettre en stock, ou choisissez « Seulement dépense »."), articles);
  }
  const banque = rcj_obstacle_banque(paiement);
  if (banque) return bloquer(banque.raison, banque.cible);
  return { bloque: false, raison: "", cible: "" };
}

// ── Dépenses de caisse ───────────────────────────────────────────────────────
// Trois types (non facturée / avec facture / facture d'achat), photo de la
// facture obligatoire dès qu'il y a facture, analyse OpenAI pour préremplir,
// mode Espèces / Chèque (7 chiffres + photo) / Carte. Le serveur
// (customization_app.caisse_depenses) fait foi sur toutes les règles.
// `initial` (facultatif) : la dépense à CORRIGER, relue par caisse_depenses.details_depense —
// la fenêtre s'ouvre pré-remplie et l'enregistrement passe par `corriger` (30/10/2026).
// `refaire` (facultatif, 28/11/2026) : la dépense à REFAIRE, relue par caisse_defaire.etat — mauvais type choisi
// (dépense ↔ facture d'achat), ou saisie que « Corriger » refuse (part en stock, BL couverts). La fenêtre se comporte
// comme pour une saisie NEUVE (analyse, choix du partage, BL), avec la photo d'origine déjà en place ; à
// l'enregistrement, le serveur défait l'ancienne saisie EN ENTIER puis enregistre la nouvelle, tout ou rien.
function rcj_depense(rapport, initial, refaire) {
  const API = "customization_app.caisse_depenses";
  initial = initial || null;
  refaire = (!initial && refaire) || null;
  // Types où la fenêtre PART DU PAIEMENT (30/10/2026) : l'opérateur saisit ce que porte le
  // chèque ou le virement, la retenue en découle. Miroir de caisse_depenses.TYPES_PAIEMENT_NET.
  const TYPES_PAIEMENT_NET = ["Dépense avec facture", "Facture d'achat"];
  const MODES_PAIEMENT_NET = ["Chèque", "Virement"];
  let etat = { facture: null, facture_nom: null, facture_coins: null,
               supplier: null, matricule: null, timbre: 0, assujettie: false,
               cheque: null, cheque_nom: null,
               numero: null, date_facture: null, analyse_faite: false,
               est_bl: false, numero_bl: null,
               paiements: [], banques: [],
               // Part mise en stock (10/11/2026) : les lignes lues sur la pièce, cochées ou non.
               articles: [], fournisseur_candidats: null, lecture_articles: false,
               // Choix explicite « Seulement dépense » / « En partie achat » (11/11/2026).
               choix_stock: null, articles_lus: false, sans_choix_stock: !!initial,
               // BL déjà reçus que la facture couvre (25/11/2026) : ceux qu'elle cite, le rapprochement du serveur
               // (caisse_bl), et les fiches cochées « couvert ».
               bls_cites: [], bls: null, bls_coches: [], bls_chargement: false, reproposition: false,
               achat_sans_bl: false, achat_avec_lignes: false,
               // « Payé depuis » d'un virement / d'une carte (16/12/2026) : null tant que l'employé n'a pas répondu.
               banque_paiement: null };

  const d = new frappe.ui.Dialog({
    title: initial ? __("✏️ Corriger la dépense {0}", [initial.name])
      : refaire ? __("🔁 Refaire la dépense {0}", [refaire.name]) : __("Dépense de caisse"),
    size: "large",
    fields: [
      // Accord préalable (25/11/2026) : le seuil et l'état de MES demandes, avant de saisir.
      { fieldtype: "HTML", fieldname: "zone_accord" },
      // Correction : l'écriture d'origine, sa fiche, ses pièces et le paiement vu par la banque.
      { fieldtype: "HTML", fieldname: "zone_correction" },
      {
        fieldtype: "Select", fieldname: "type_depense", label: __("Type de dépense"),
        options: "Dépense non facturée\nDépense avec facture\nFacture d'achat",
        default: "Dépense non facturée", reqd: 1,
      },
      { fieldtype: "Data", fieldname: "description", label: __("Description"), reqd: 1 },
      { fieldtype: "Column Break" },
      { fieldtype: "Currency", fieldname: "montant", label: __("Montant"), reqd: 1 },
      {
        fieldtype: "Link", fieldname: "compte", options: "Account",
        label: __("Compte de charge"), default: "Dépenses non déclarées - A&S",
        depends_on: 'eval:doc.type_depense!="Facture d\'achat"',
        mandatory_depends_on: 'eval:doc.type_depense!="Facture d\'achat"',
        get_query: () => ({ query: API + ".comptes_depense" }),
      },
      {
        fieldtype: "Currency", fieldname: "tva", label: __("dont TVA"),
        depends_on: 'eval:doc.type_depense=="Dépense avec facture"',
        description: __("Renseignée par l'analyse — l'écriture fera Cr paiement / Dr TVA / Dr compte classé."),
      },
      { fieldtype: "Float", fieldname: "taux_tva", hidden: 1 },
      {
        fieldtype: "Data", fieldname: "fournisseur", label: __("Fournisseur"),
        depends_on: 'eval:doc.type_depense!="Dépense non facturée"',
        mandatory_depends_on: 'eval:doc.type_depense=="Facture d\'achat"',
      },
      // ⚠️ `depends_on` ET NON un toggle jQuery : Frappe réaffiche les champs à
      // chaque rafraîchissement du dialogue (set_df_property, set_value…), et la
      // section « Facture » revenait sur une dépense NON facturée, qui n'a pas
      // de justificatif à joindre.
      {
        fieldtype: "Section Break", label: __("Facture"),
        depends_on: 'eval:doc.type_depense!="Dépense non facturée"',
      },
      {
        fieldtype: "HTML", fieldname: "zone_facture",
        depends_on: 'eval:doc.type_depense!="Dépense non facturée"',
      },
      // Les BL déjà reçus que la facture couvre : cochés, ils ne sont pas rachetés (25/11/2026, caisse_bl).
      {
        fieldtype: "HTML", fieldname: "zone_bls",
        // Aussi en « Facture d'achat » (26/11/2026) : le BL reconnu y est facturé depuis sa réception.
        depends_on: "eval:doc.type_depense==\"Dépense avec facture\" || doc.type_depense==\"Facture d'achat\"",
      },
      // Les articles de la pièce qui partent EN STOCK : leur part devient une avance sur une
      // commande d'achat, le reste est la dépense (décision utilisateur 10/11/2026).
      {
        fieldtype: "HTML", fieldname: "zone_articles",
        depends_on: "eval:doc.type_depense==\"Dépense avec facture\" || doc.type_depense==\"Facture d'achat\"",
      },
      { fieldtype: "Section Break", label: __("Paiement") },
      {
        // La retenue n-est PAS un moyen de paiement : c-est la part qu-on ne verse pas au
        // fournisseur et qui reste due au Tresor. Elle se pose donc AVANT les reglements, et
        // ceux-ci ne couvrent que le net.
        fieldtype: "Currency", fieldname: "retenue",
        label: __("Retenue à la source achat"),
        depends_on: 'eval:doc.type_depense!="Dépense non facturée"',
        description: __("Proposée dès le seuil, hors timbre. Formule acceptée : « 1% » (du TTC hors timbre), « 4891*1% », « (4891-1)/100 ». Mettez 0 seulement si le fournisseur n’est pas assujetti : il vous sera demandé de le confirmer."),
      },
      {
        // Ce que porte le CHÈQUE ou l'ordre de VIREMENT : c'est ce que la banque débitera,
        // donc ce que l'identification bancaire retrouvera. Pré-rempli avec le net ; si
        // l'opérateur y met le montant réel du chèque, la retenue en découle (30/10/2026 :
        // chèque 4001060 émis net de 1 %, écriture passée au brut faute de retenue proposée).
        fieldtype: "Currency", fieldname: "montant_paye",
        label: __("Montant du chèque / virement (réellement payé)"),
        depends_on: 'eval:["Dépense avec facture","Facture d\'achat"].includes(doc.type_depense) && ["Chèque","Virement"].includes(doc.mode) && !doc.fractionne',
        description: __("Pré-rempli avec le net (TTC − retenue). Si le chèque porte un autre montant, saisissez-le : la retenue sera déduite et contrôlée. Formule acceptée : « 4891-1% », « 4891*99% »."),
      },
      { fieldtype: "HTML", fieldname: "zone_retenue" },
      {
        fieldtype: "Check", fieldname: "fractionne",
        label: __("Paiement fractionné (plusieurs chèques, ou espèces + chèque…)"),
        depends_on: 'eval:doc.type_depense!="Dépense non facturée" && doc.mode!="Pas payé"',
      },
      {
        fieldtype: "Select", fieldname: "mode", label: __("Mode de paiement"),
        options: "Espèces\nChèque\nCarte de crédit\nVirement\nTraite bancaire", default: "Espèces", reqd: 1,
        depends_on: "eval:!doc.fractionne",
        // Aussi quand le mode est posé par programme (photo lue, correction) : la question de la banque suit.
        onchange: () => { if (etat.apres_mode) etat.apres_mode(); },
      },
      // Virement, carte ou traite : « Payé depuis : Zitouna / BIAT », obligatoire, rien de choisi d'avance (16/12/2026).
      {
        fieldtype: "HTML", fieldname: "zone_banque_paiement",
        depends_on: 'eval:["Virement","Carte de crédit","Traite bancaire"].includes(doc.mode) && !doc.fractionne',
      },
      // L'un paie, l'autre saisit (24/11/2026) : la dépense compte dans la caisse de celui qui a PAYÉ, qui la
      // confirme à son comptage. Par défaut : sa propre caisse.
      {
        fieldtype: "Select", fieldname: "caisse_payeur", label: __("Payée de la caisse de"),
        depends_on: 'eval:doc.mode=="Espèces" || doc.fractionne',
        description: __("Un collègue a payé de sa caisse ? Choisissez-le : la dépense sortira de SA caisse."),
        onchange: () => { etat.payeur_touche = true; },
      },
      { fieldtype: "Column Break" },
      // Le même champ porte le n° de chèque, le n° de traite ou la référence du virement
      // (facultative) : son libellé suit le mode (cf. maj_libelles_mode).
      {
        fieldtype: "Data", fieldname: "n_cheque", label: __("N° de chèque (7 chiffres)"),
        depends_on: 'eval:["Chèque","Traite bancaire","Virement"].includes(doc.mode) && !doc.fractionne',
        mandatory_depends_on: 'eval:["Chèque","Traite bancaire"].includes(doc.mode) && !doc.fractionne',
      },
      {
        // Chèque : la banque sur laquelle NOTRE chèque est tiré — Zitouna ou BIAT — et donc le compte débité.
        fieldtype: "Select", fieldname: "banque", label: __("Banque"),
        depends_on: 'eval:doc.mode=="Chèque" && !doc.fractionne',
        mandatory_depends_on: 'eval:doc.mode=="Chèque" && !doc.fractionne',
        onchange: () => { if (etat.apres_banque) etat.apres_banque(); },
      },
      // Traite : l'ÉCHÉANCE est ce que l'identification bancaire suit — elle est obligatoire.
      {
        fieldtype: "Date", fieldname: "echeance", label: __("Échéance de la traite"),
        depends_on: 'eval:doc.mode=="Traite bancaire" && !doc.fractionne',
        mandatory_depends_on: 'eval:doc.mode=="Traite bancaire" && !doc.fractionne',
        description: __("La traite reste sur le compte de découvert jusqu'à cette date ; le débit bancaire la soldera."),
      },
      rcj_bouton_traite_depense(() => d, etat),
      { fieldtype: "HTML", fieldname: "zone_cheque" },
      { fieldtype: "HTML", fieldname: "zone_paiements" },
      rcj_champ_code_sans_photo('eval:doc.fractionne || ["Chèque","Traite bancaire"].includes(doc.mode)'),
    ],
    primary_action_label: initial ? __("Enregistrer la correction")
      : refaire ? __("Défaire l'ancienne et enregistrer") : __("Enregistrer la dépense"),
    primary_action(v) {
      // Frappe peut aussi déclencher le clic par programme, même sur un bouton désactivé.
      if (montrer_etape_manquante()) return;
      const dispense = !!(v.code_sans_photo || "").trim();
      if (v.type_depense !== "Dépense non facturée") {
        // En correction, la photo d'origine est reconduite par le serveur si on n'en reprend pas.
        if (!etat.facture && !initial) {
          frappe.msgprint(__("Prenez la photo de la facture avant d'enregistrer."));
          return;
        }
        // L'analyse est OBLIGATOIRE (décision 19/08) : c'est elle qui garantit
        // montant, TVA, fournisseur et compte cohérents avec la pièce.
        if (!etat.analyse_faite) {
          frappe.msgprint(__("Analysez la facture (bouton 🤖) avant d'enregistrer."));
          return;
        }
      }
      // Dépense avec retenue (10/12/2026) : la fiche fournisseur se crée à l'enregistrement. Si des fiches
      // PROCHES existent, l'employé tranche d'abord — jamais de doublon en silence — puis l'enregistrement repart.
      if (v.type_depense === "Dépense avec facture" && flt(v.retenue) > 0 && !etat.supplier
          && !etat.nouveau_fournisseur && (etat.retenue_candidats || []).length) {
        rcj_choisir_fournisseur({ fournisseur: v.fournisseur, matricule: etat.matricule,
                                  fournisseur_candidats: etat.retenue_candidats }, (choix) => {
          etat.supplier = choix;
          etat.nouveau_fournisseur = !choix;
          d.get_primary_btn().trigger("click");
        });
        return;
      }
      // Les reglements couvrent le TTC MOINS la retenue — c-est ce que le serveur validera.
      const a_regler = flt(v.montant) - flt(v.retenue || 0);
      let paiements = null;
      if (v.fractionne && v.mode !== "Pas payé") {
        paiements = rcj_collecter_paiements(etat, a_regler, dispense);
        if (!paiements) return;   // message déjà affiché
      } else if (v.mode === "Chèque") {
        if (!/^\d{7}$/.test((v.n_cheque || "").trim())) {
          frappe.msgprint(__("Le numéro de chèque doit comporter exactement 7 chiffres."));
          return;
        }
        if (!etat.cheque && !dispense && !initial && !refaire) {
          frappe.msgprint(__("Prenez la photo du chèque avant d'enregistrer (ou saisissez le code sans photo)."));
          return;
        }
      } else if (v.mode === "Traite bancaire") {
        if (!/^\d{4,20}$/.test((v.n_cheque || "").trim())) {
          frappe.msgprint(__("Le numéro de traite doit comporter de 4 à 20 chiffres."));
          return;
        }
        if (!v.echeance) {
          frappe.msgprint(__("Indiquez l'échéance de la traite."));
          return;
        }
      }
      // Sans fractionnement, la ligne unique est envoyée dans `paiements` dès qu'un mode
      // porte une échéance (traite) : l'ancien chemin mono-mode ne la transporte pas.
      if (!paiements && v.mode === "Traite bancaire") {
        paiements = [{ mode: v.mode, montant: a_regler, n_cheque: (v.n_cheque || "").trim(),
                       banque: etat.banque_paiement || null, echeance: v.echeance,
                       photo_cheque: etat.cheque || null, photo_cheque_nom: etat.cheque_nom || null }];
      }
      // Le montant payé ne voyage qu'en mono-mode chèque / virement sur un type facturé, et
      // seulement si l'opérateur l'a saisi : sinon il n'est que l'écho du net proposé.
      const paye_net = !paiements && paye_touche
        && TYPES_PAIEMENT_NET.includes(v.type_depense) && MODES_PAIEMENT_NET.includes(v.mode)
        && flt(v.montant_paye) > 0;
      // Un BL coché dont le montant diffère de celui que la facture lui donne : l'employé confirme (25/11/2026).
      // « Facture d'achat sur BL » (26/11/2026) : les BL cochés sont facturés depuis leur réception, les autres lignes
      // sont reçues — toute ligne qui n'est pas déjà reçue part, la case n'est pas un choix.
      const achat_bl = !initial && v.type_depense === "Facture d'achat" && rcj_achat_bl_en_jeu(d, etat) && !!etat.articles_lus;
      if (achat_bl) {
        const infos = rcj_bls_coches_infos(etat);
        (etat.articles || []).forEach((a) => { a.coche = !rcj_ligne_deja_recue(a, infos); });
      }
      const bls_coches = !initial && (v.type_depense === "Dépense avec facture" || achat_bl) ? (etat.bls_coches || []) : [];
      const a_verifier = ((etat.bls && etat.bls.bls) || [])
        .filter((b) => bls_coches.includes(b.name) && b.controle === "a_verifier");
      const envoyer = (confirme, ecarts) => {
        const args = {
          journal_entry: (initial || refaire) ? (initial || refaire).name : undefined,
          type_depense: v.type_depense, montant: v.montant, mode: v.mode,
          compte: v.compte, description: v.description, fournisseur: v.fournisseur,
          tva: v.tva || 0, taux_tva: v.taux_tva || 0,
          numero_facture: etat.numero, date_facture: etat.date_facture,
          // Virement, carte ou traite : la réponse « Payé depuis ». Le chèque porte sa banque.
          n_cheque: v.n_cheque, banque: RCJ_MODES_BANQUE_A_CHOISIR.includes(v.mode) ? (etat.banque_paiement || null) : v.banque,
          photo_facture: etat.facture, photo_facture_nom: etat.facture_nom,
          coins_facture: etat.facture_coins ? JSON.stringify(etat.facture_coins) : null,
          supplier: etat.supplier || null, matricule: etat.matricule || null,
          nouveau_fournisseur: etat.nouveau_fournisseur ? 1 : 0,
          photo_cheque: !paiements && v.mode === "Chèque" ? etat.cheque : null,
          photo_cheque_nom: etat.cheque_nom,
          paiements: paiements ? JSON.stringify(paiements) : null,
          // Vide tant que l'opérateur n'a rien touché : le serveur propose alors lui-même.
          // Il ne reçoit plus « 0 » par défaut — c'est ce qui a laissé passer le chèque
          // 4001060 au brut (30/10/2026). En fractionné, les lignes ont été ventilées sur
          // la retenue affichée : on l'envoie telle quelle.
          retenue: (retenue_touchee || paye_touche || paiements) ? flt(v.retenue || 0) : null,
          montant_paye: paye_net ? flt(v.montant_paye) : null,
          timbre: etat.timbre || 0,
          sans_retenue_confirme: confirme ? 1 : 0,
          est_bl: v.type_depense !== "Dépense non facturée" && etat.est_bl ? 1 : 0,
          numero_bl: etat.numero_bl || null,
          code_sans_photo: v.code_sans_photo || null,
          articles_stock: (v.type_depense === "Dépense avec facture" || achat_bl) && etat.choix_stock === "achat"
            ? JSON.stringify(rcj_articles_coches(etat)) : null,
          // Correction : sans choix explicite, le serveur garde la caisse payeuse d'origine.
          // (De même quand on refait une saisie : la caisse d'origine est gardée.)
          caisse_payeur: (initial || refaire) && !etat.payeur_touche ? null : (v.caisse_payeur || null),
          bls_couverts: bls_coches.length ? JSON.stringify(bls_coches) : null,
          lignes_lues: (bls_coches.length || achat_bl) && etat.choix_stock === "achat" && etat.articles_lus
            ? JSON.stringify((etat.articles || []).map((a) => ({ code: a.code || "", designation: a.designation || "",
                bl_cle: a.bl_cle || "", qty: flt(a.qty), item_code: a.item_code || null }))) : null,
          // En facture d'achat, les BL cités voyagent toujours : reçus ici, ou signalés au comptable (« Sans les BL »).
          bls_cites: (bls_coches.length || v.type_depense === "Facture d'achat") && !etat.est_bl && (etat.bls_cites || []).length
            ? JSON.stringify(etat.bls_cites) : null,
          confirme_ecarts: ecarts ? 1 : 0,
        };
        return enregistrer(args);
      };
      const enregistrer = (args) => frappe.call({
        method: refaire ? "customization_app.caisse_defaire.refaire" : API + (initial ? ".corriger" : ".creer"),
        args,
        freeze: true, freeze_message: initial ? __("Correction de la dépense…")
          : refaire ? __("L'ancienne saisie est défaite, la nouvelle enregistrée…") : __("Enregistrement de la dépense…"),
        // Accord préalable (24/11/2026) : au-delà du seuil en espèces, le serveur refuse sans accord ; on propose de
        // le demander, la fenêtre de dépense reste ouverte pour l'enregistrer dès l'accord reçu.
        // (error_handlers : Frappe n'affiche alors pas son propre message, la fenêtre de demande le reprend.)
        error_handlers: {
          DoublonFacturePossible: (r) => rcj_confirmer_autre_facture(r.doublon_facture, (empreinte) =>
            enregistrer({ ...args, confirmation_doublon: empreinte })),
          AccordDepenseRequis: (r) => {
            // Le montant que le SERVEUR exige (part espèces nette de retenue) ; à défaut, le calcul de la page.
            const especes = (r && r.accord_requis && r.accord_requis.montant) || (paiements
              ? paiements.filter((p) => p.mode === "Espèces").reduce((s, p) => s + flt(p.montant), 0)
              : (v.mode === "Espèces" ? a_regler : 0));
            let message = "";
            try { message = JSON.parse(JSON.parse(r._server_messages)[0]).message || ""; } catch (e) { /* ignoré */ }
            rcj_demander_accord({ montant: especes, objet: v.description || v.type_depense, message,
                                  fournisseur: v.fournisseur || etat.supplier || "", caisse: v.caisse_payeur || "" });
          },
        },
        callback: (r) => {
          d.hide();
          rcj_afficher_avertissements(r.message);
          if (r.message.fournisseur_cree) {
            frappe.show_alert({ message: __("Fiche fournisseur créée : {0}. Le certificat de retenue est dans la file.",
              [frappe.utils.escape_html(r.message.fournisseur_cree)]), indicator: "green" }, 10);
          }
          if (initial) {
            frappe.show_alert({ message: __("Dépense corrigée : {0} remplace {1}.",
              [r.message.name || "—", r.message.ancienne || initial.name]), indicator: "green" }, 8);
            if (rapport && rapport._fetch) rapport._fetch();
            return;
          }
          if (refaire) {
            frappe.show_alert({ message: __("🔁 Saisie refaite : {0} ({1}) remplace {2} ({3}).",
              [r.message.name || r.message.fiche || "—", frappe.utils.escape_html(v.type_depense),
               r.message.ancienne || refaire.name, frappe.utils.escape_html(r.message.ancien_type || "")]), indicator: "green" }, 12);
          }
          if ((r.message.ordres_traites || []).length) {
            frappe.show_alert({
              message: __("Traite enregistrée sur le compte de découvert — suivie jusqu'à son échéance ({0}).",
                [r.message.ordres_traites.join(", ")]),
              indicator: "blue",
            }, 8);
          }
          if ((r.message.appris || []).length) {
            frappe.show_alert({ message: __("🧠 {0} correspondance(s) d'articles retenue(s) pour ce fournisseur.", [r.message.appris.length]),
                                indicator: "blue" }, 6);
          }
          if (r.message.achat) {
            const ac = r.message.achat;
            const noms = (l) => frappe.utils.escape_html(l.map((b) => b.numero_bl || b.fiche).join(", "));
            frappe.show_alert({
              message: __("🧾 Facture d'achat {0} préparée en brouillon pour le comptable ({1} TTC).", [ac.purchase_invoice, rcj_dt(ac.ttc)])
                + ((ac.bls_factures || []).length ? "<br>" + __("✅ BL déjà reçu(s), facturé(s) sans rien racheter : {0}.", [noms(ac.bls_factures)]) : "")
                + ((ac.bls_recus || []).length ? "<br>" + __("📦 Reçu en stock maintenant : {0} HT ({1}).",
                    [rcj_dt(ac.bls_recus.reduce((t, b) => t + flt(b.ht), 0)), ac.bls_recus.map((b) => b.purchase_receipt).join(", ")]) : "")
                + (flt(ac.ecart) ? "<br>" + __("⚠ Écart de {0} avec le TTC de la facture : le comptable vérifiera.", [rcj_dt(ac.ecart)]) : ""),
              indicator: flt(ac.ecart) ? "orange" : "green",
            }, 15);
          }
          if ((r.message.bls_soldes || []).length) {
            frappe.show_alert({
              message: __("📦 BL déjà reçu(s) couvert(s) : {0} — rien racheté, réception soldée, BL clos.",
                [frappe.utils.escape_html(r.message.bls_soldes.map((b) => b.numero_bl || b.fiche).join(", "))]),
              indicator: "green",
            }, 10);
          }
          if (r.message.purchase_order) {
            frappe.show_alert({
              message: __("📦 Part stock {0} HT : commande {1}{2}, payée par le compte de charge — la facture d'achat se crée depuis « Achats BL » quand vous voulez.",
                [rcj_dt(r.message.part_stock), r.message.purchase_order,
                 r.message.purchase_receipt ? __(", reçu {0} (stock entré)", [r.message.purchase_receipt]) : ""]),
              indicator: "blue",
            }, 12);
          }
          if (r.message.a_payer) {
            frappe.show_alert({
              message: __("Dépense enregistrée EN DETTE ({0}) — à régler via « 💸 Dépenses à payer ».",
                [r.message.fiche]),
              indicator: "orange",
            }, 8);
          } else {
            frappe.show_alert({ message: __("Dépense enregistrée ({0}).", [r.message.name || r.message.fiche]),
                                indicator: "green" });
          }
          if (rapport && rapport._fetch) rapport._fetch();
        },
      });
      const sans_recu = ((etat.bls && etat.bls.bls) || [])
        .filter((b) => bls_coches.includes(b.name) && !(flt(b.recu) > 0));
      const lancer_bls = (confirme) => (a_verifier.length
        ? frappe.confirm((achat_bl
            ? __("La facture et la fiche du BL {0} ne donnent pas le même montant. Le facturer quand même avec cette facture ?",
                [frappe.utils.escape_html(a_verifier.map((b) => b.numero_bl).join(", "))])
            : __("La facture et la fiche du BL {0} ne donnent pas le même montant. Le solder quand même avec cette facture ?",
                [frappe.utils.escape_html(a_verifier.map((b) => b.numero_bl).join(", "))])), () => envoyer(confirme, 1))
        : envoyer(confirme, 0));
      const lancer = (confirme) => (!achat_bl && sans_recu.length && !rcj_articles_coches(etat).length
        ? frappe.confirm(__("Le BL {0} n'est pas encore entré en stock : clos par cette facture, ses articles n'y entreront pas. Continuer ? (Sinon : « En partie achat » et cochez ses articles.)",
            [frappe.utils.escape_html(sans_recu.map((b) => b.numero_bl).join(", "))]), () => lancer_bls(confirme))
        : lancer_bls(confirme));
      // Garde-fou (30/10/2026) : une dépense assujettie qui part SANS retenue n'est jamais
      // enregistrée en silence — l'opérateur confirme que le fournisseur n'est pas assujetti,
      // et l'écriture en garde la trace. Le serveur refuse de toute façon sans confirmation.
      // (Un montant payé égal au TTC ramène aussi la retenue à 0 : même confirmation.)
      if (TYPES_PAIEMENT_NET.includes(v.type_depense) && etat.assujettie
          && flt(v.retenue || 0) <= 0) {
        frappe.confirm(
          __("Cette dépense de {0} TTC est au-dessus du seuil de retenue à la source et part SANS retenue.<br><br>"
             + "Si le chèque ou le virement a été fait net de 1 %, annulez et saisissez le montant réellement payé.<br>"
             + "Confirmer que le fournisseur n'est PAS assujetti ?", [rcj_dt(v.montant)]),
          () => lancer(1));
        return;
      }
      lancer(0);
    },
  });

  function zone_photo(champ, cle, cle_nom, libelle, apres) {
    const $z = d.fields_dict[champ].$wrapper;
    $z.html(`
      <div style="margin:4px 0">
        <button type="button" class="btn btn-default btn-sm rcj-ph-btn">📷 ${libelle}</button>
        <span class="rcj-ph-nom text-muted" style="margin-left:8px"></span>
        <input type="file" accept="image/*,application/pdf" style="display:none">
      </div>`);
    const $input = $z.find("input[type=file]");
    $z.find(".rcj-ph-btn").on("click", () => $input.trigger("click"));
    // Le nom du fichier ouvre son aperçu : on vérifie ce qu'on joint avant
    // d'enregistrer, sans quitter la saisie.
    $z.on("click", ".rcj-ph-voir", (e) => {
      e.preventDefault();
      rcj_apercu_fichier(etat[cle], etat[cle_nom]);
    });
    $input.on("change", function () {
      const f = this.files && this.files[0];
      if (!f) return;
      const lecteur = new FileReader();
      lecteur.onload = () => {
        etat[cle] = lecteur.result;
        etat[cle_nom] = f.name;
        $z.find(".rcj-ph-nom").html(
          `<a href="#" class="rcj-ph-voir">✓ ${frappe.utils.escape_html(f.name)}</a>`);
        if (apres) apres();
      };
      lecteur.readAsDataURL(f);
    });
    return $z;
  }

  // ⚠️ À l'ouverture du dialogue, la valeur par défaut du Select n'est posée
  // qu'APRÈS le premier basculer_facture() : get_value renvoie undefined et le
  // verrou croyait être sur un type facturé — bouton mort sur une dépense non
  // facturée. Le repli sur le défaut du champ corrige la course.
  const type_depense_courant = () =>
    d.get_value("type_depense") || "Dépense non facturée";

  // La retenue à la source achat : le SERVEUR décide, l-écran ne fait qu-afficher. Elle se
  // recalcule quand le montant, le type ou le fournisseur bougent — et elle DIT ce qui
  // manquerait pour émettre le certificat, sans jamais bloquer la saisie (décision
  // utilisateur 04/09/2026 : on pose la retenue et on signale).
  let retenue_touchee = false;   // la retenue a été corrigée à la main
  let paye_touche = false;       // le montant payé a été saisi à la main : il prime
  const paiement_net_visible = () =>
    TYPES_PAIEMENT_NET.includes(type_depense_courant())
    && MODES_PAIEMENT_NET.includes(d.get_value("mode")) && !d.get_value("fractionne");
  const maj_retenue = frappe.utils.debounce(async () => {
    const $z = d.fields_dict.zone_retenue.$wrapper;
    const type = type_depense_courant();
    const montant = flt(d.get_value("montant"));
    if (type === "Dépense non facturée" || !montant) {
      $z.empty();
      etat.assujettie = false;
      return;
    }
    // Ce que le serveur doit prendre en compte, par priorité : le montant payé saisi, puis
    // la retenue corrigée, sinon rien (il propose). Il tranche ; l'écran affiche.
    const paye = paye_touche && paiement_net_visible() ? flt(d.get_value("montant_paye")) : null;
    const retenue = !paye && retenue_touchee ? flt(d.get_value("retenue") || 0) : null;
    let r;
    try {
      r = (await frappe.call({
        method: `${API}.proposition_retenue`,
        args: { type_depense: type, montant, timbre: etat.timbre || 0,
                paye: paye || null, retenue,
                fournisseur: d.get_value("fournisseur") || "",
                supplier: etat.supplier || null, matricule: etat.matricule || null,
                nouveau_fournisseur: etat.nouveau_fournisseur ? 1 : 0 },
      })).message;
    } catch (e) {
      return;
    }
    etat.assujettie = !!r.assujettie;
    // On ne réécrit JAMAIS une valeur que l-opérateur a corrigée à la main : la proposition
    // sert de point de départ, pas de verdict. Le montant payé saisi fait exception dans
    // l'autre sens : il RECALCULE la retenue.
    if (!retenue_touchee || paye) await d.set_value("retenue", r.retenue || 0);
    if (!paye_touche) d.set_value("montant_paye", r.net || 0);
    // En paiement fractionné, le reste reporté sur les lignes suit la retenue posée.
    rendre_paiements.recalculer();
    // Fiches proches du nom lu : l'employé choisira (ici, ou au moment d'enregistrer).
    etat.retenue_candidats = r.supplier ? [] : (r.fournisseur_candidats || []);
    const avert = (r.avertissements || []).map((a) => {
      // Garder les montants du serveur et les autres avertissements (ex. chèque supérieur au TTC).
      const texte = r.alerte_sans_retenue ? a.replace(
        "Confirmez que le fournisseur n'est pas assujetti, ou saisissez le montant du chèque.",
        __("Il vous sera demandé de confirmer à l’enregistrement que le fournisseur n’est pas assujetti. Sinon, saisissez le montant du chèque.")
      ) : a;
      return `<div class="rcj-warn-banner" style="margin-top:6px">⚠️ ${frappe.utils.escape_html(texte)}</div>`;
    }).join("") + (r.infos || []).map(
      (a) => `<div style="margin-top:6px;padding:6px 10px;border-radius:6px;background:#e6f4ea;color:#135200;font-size:12.5px">✅ ${
        frappe.utils.escape_html(a)}</div>`
    ).join("") + (etat.retenue_candidats.length && !etat.nouveau_fournisseur
      ? `<button type="button" class="btn btn-xs btn-default rcj-ret-four" style="margin-top:6px">${__("Choisir le fournisseur")}</button>` : "");
    const brancher_choix = () => $z.find(".rcj-ret-four").on("click", () => rcj_choisir_fournisseur(
      { fournisseur: d.get_value("fournisseur") || "", matricule: etat.matricule,
        fournisseur_candidats: etat.retenue_candidats }, (choix) => {
        etat.supplier = choix;
        etat.nouveau_fournisseur = !choix;
        maj_retenue();
      }));
    if (!r.retenue) {
      $z.html(avert);
      brancher_choix();
      return;
    }
    const origine = r.origine === "paiement"
      ? __("retenue déduite du montant payé") : __("la retenue reste due au Trésor et fera l’objet d’un certificat");
    $z.html(`<div style="font-size:12.5px;color:var(--text-muted)">
        Net à régler : <b>${rcj_dt(r.net)}</b> — ${origine}.</div>${avert}`);
    brancher_choix();
  }, 350);

  // Dans le pied fixe, au-dessus des actions, le motif reste accessible sur téléphone.
  const $raison = $(`<button type="button" class="rcj-raison-depense" aria-live="polite"
    style="display:none;flex:0 0 100%;margin-bottom:8px;padding:7px 10px;text-align:left;white-space:normal;
           font-size:13px;font-weight:500;color:#934000;background:#fff4e5;border:1px solid #ffc787;border-radius:6px;cursor:pointer"></button>`)
    .prependTo(d.footer);
  // Le bouton reste réellement désactivé. Son enveloppe reçoit alors le clic et le survol.
  const $bouton = d.get_primary_btn();
  const $acces = $bouton.wrap('<span style="display:inline-block"></span>').parent();
  const maj_bouton = () => {
    const etape = rcj_etat_bouton_depense(etat, {
      type: type_depense_courant(), avec_bls: rcj_type_avec_bls(d), achat: rcj_achat_bl_en_jeu(d, etat),
      montant: d.get_value("montant"), tva: d.get_value("tva"),
      paiement: { mode: d.get_value("mode"), fractionne: !!d.get_value("fractionne") && d.get_value("mode") !== "Pas payé",
                  banque_paiement: etat.banque_paiement, banque: d.get_value("banque"), lignes: etat.paiements },
    });
    const { bloque, raison } = etape;
    $bouton.prop("disabled", bloque).attr("title", raison).css("pointer-events", bloque ? "none" : "");
    $acces.attr("title", raison).css("cursor", bloque ? "pointer" : "");
    $raison.text(bloque ? "↑ " + __("Pour enregistrer") + " — " + raison : "").toggle(bloque);
    return etape;
  };
  const montrer_etape_manquante = () => {
    const { bloque, cible } = maj_bouton();
    if (!bloque) return false;
    // Le contenu des zones est remplacé après chaque lecture. Sans BL affiché ou sans
    // ligne de total, « Sans les BL » et le détail de la lecture sont dans les articles.
    const element = d.$wrapper.find(cible).filter(":visible:not(:empty)")[0] || d.fields_dict.zone_articles.$wrapper[0];
    const reduit = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    // Même avec un long tableau, le choix « Changer » doit rester à portée de main.
    const repere = element.querySelector(".rcj-choix-changer") || element;
    repere.scrollIntoView({ behavior: reduit ? "instant" : "smooth", block: "center", inline: "nearest" });
    element.animate?.([{ outline: "3px solid #ef8300" }, { outline: "3px solid transparent" }],
      { duration: reduit ? 1200 : 650, iterations: reduit ? 1 : 2 });
    return true;
  };
  $raison.on("click", montrer_etape_manquante);
  $acces.on("click", (e) => { if (e.target === e.currentTarget) montrer_etape_manquante(); });
  d.rcj_maj_bouton = maj_bouton;
  const raz_choix_stock = () => {
    etat.choix_stock = null; etat.articles = []; etat.articles_lus = false; etat.lecture_articles = false;
    etat.achat_avec_lignes = false;
  };
  // Le bloc des BL, et le tableau des articles qu'il grise — seulement une fois les articles LUS : redessiner
  // pendant leur lecture détacherait la zone et la réponse serait ignorée.
  const articles_lus = () => etat.choix_stock === "achat" && etat.articles_lus;
  // En « Facture d'achat », la zone des lignes suit TOUJOURS le bloc des BL : c'est un BL coché ou cité qui lance leur
  // lecture (rcj_zone_articles ne relance pas une lecture en cours).
  const redessiner_articles = () => {
    if (articles_lus() || rcj_achat_bl(d, etat)) rcj_zone_articles(d, etat, API, maj_bouton);
  };
  const maj_bls = () => {
    rcj_zone_bls(d, etat, () => { redessiner_articles(); maj_bouton(); });
    redessiner_articles();
    maj_bouton();
  };
  d.rcj_maj_bls = maj_bls;
  // Les BL ouverts du fournisseur, face à la facture (après un choix de fournisseur, ou la lecture des articles).
  // Les cases que l'employé a touchées survivent ; sinon, ce que le serveur coche d'office (n° imprimé).
  const reproposer_articles = () => {
    // Une fois par fournisseur : la lecture des lignes a déjà proposé pour celui qu'elle connaissait.
    if (!etat.supplier || !articles_lus() || etat.propose_pour === etat.supplier) return;
    const sup = etat.supplier;
    const lignes = (etat.articles || []).filter((a) => !a.item_code || a.item_code === (a.suggestion_item || null));
    if (!lignes.length) { etat.propose_pour = sup; return; }
    etat.reproposition = true;
    maj_bouton();
    frappe.call({
      method: "customization_app.correspondance_articles.proposer_lignes",
      args: { supplier: sup, lignes: JSON.stringify(lignes.map((a) => ({ code: a.code || "", designation: a.designation || "" }))) },
      callback: (r) => {
        etat.reproposition = false;
        // Fournisseur changé, ou lignes relues entre-temps : la réponse ne vaut plus.
        if (etat.supplier !== sup || !lignes.every((a) => (etat.articles || []).includes(a))) { maj_bouton(); return; }
        etat.propose_pour = sup;
        (r.message || []).forEach((p, i) => {
          const a = lignes[i];
          if (!a || (a.item_code && a.item_code !== (a.suggestion_item || null))) return;   // l'employé a choisi entre-temps
          Object.assign(a, { item_code: p.item_code || null, suggestion_item: p.suggestion_item || null,
                             suggestion_source: p.suggestion_source || "", suggestion_fois: p.suggestion_fois || 0,
                             suggestion_cle: p.suggestion_cle || null });
        });
        redessiner_articles();
        maj_bouton();
      },
      error: () => { etat.reproposition = false; maj_bouton(); },   // propose_pour inchangé : on retentera
    });
  };
  const charger_bls = () => {
    reproposer_articles();
    if (!etat.supplier || !rcj_type_avec_bls(d) || etat.est_bl || initial || (rcj_achat_bl(d, etat) && etat.achat_sans_bl)) {
      maj_bls(); return;
    }
    // « achat » : les BL seront FACTURÉS (un BL payé à la livraison l'est aussi) ; « depense » : soldés contre la charge.
    const pour = rcj_achat_bl(d, etat) ? "achat" : "depense";
    const meme_four = !!etat.bls && etat.bls.supplier === etat.supplier;
    const meme = meme_four && (etat.bls.pour || "depense") === pour;
    const avant = new Set(etat.bls_coches || []);
    // TOUTES les lignes, dans l'ordre de l'écran : le serveur apparie celles de la rubrique d'un BL à sa réception
    // (carte.appariees, par rang) ; le niveau « probable » ne lit que celles qui ont un article.
    const lignes = etat.articles || [];
    const empreinte = rcj_empreinte_lignes(lignes);
    etat.bls_chargement = true;
    maj_bls();
    frappe.call({
      method: "customization_app.caisse_bl.bls_ouverts",
      args: { supplier: etat.supplier, bls_cites: JSON.stringify(etat.bls_cites || []), pour,
              lignes: JSON.stringify(lignes.map((a) => ({ item_code: a.item_code || null, qty: flt(a.qty),
                code: a.code || "", designation: a.designation || "", bl_cle: a.bl_cle || "" }))) },
      callback: (r) => {
        etat.bls_chargement = false;
        etat.bls = r.message || null;
        etat.bls_empreinte = empreinte;   // l'appariement vaut pour CES lignes (rcj_bls_coches_infos)
        const noms = new Set(((etat.bls && etat.bls.bls) || []).map((b) => b.name));
        const libres = new Set(((etat.bls && etat.bls.bls) || []).filter((b) => !b.bloquant).map((b) => b.name));
        const d_office = (etat.bls && etat.bls.coches) || [];
        // Même fournisseur, autre usage (la pièce vient de passer en « Facture d'achat », ou l'inverse) : les cases de
        // l'employé restent, et ce que le serveur coche d'office pour ce nouvel usage s'y ajoute.
        etat.bls_coches = meme ? [...avant].filter((n) => noms.has(n))
          : meme_four ? [...new Set([...[...avant].filter((n) => libres.has(n)), ...d_office])] : d_office;
        maj_bls();
      },
      error: () => { etat.bls_chargement = false; maj_bls(); },
    });
  };
  d.rcj_charger_bls = charger_bls;

  // Facture : photo + bouton d'analyse OpenAI (préremplit, l'employé confirme).
  const $zf = zone_photo("zone_facture", "facture", "facture_nom",
    __("Photo ou PDF de la facture"),
    () => {
      etat.analyse_faite = false;   // nouvelle photo -> nouvelle analyse exigée
      etat.facture_coins = null;
      raz_choix_stock();
      etat.achat_sans_bl = false;
      etat.bls_cites = []; etat.bls = null; etat.bls_coches = []; etat.bls_chargement = false; etat.bls_empreinte = null;
      rcj_zone_bls(d, etat, null);
      rcj_zone_articles(d, etat, API, maj_bouton);
      $zf.find(".rcj-analyser").prop("disabled", false);
      // Cadrage à valider AVANT tout : les coins retenus font foi pour le scan.
      rcj_cadrage(etat.facture, (coins) => { etat.facture_coins = coins; });
    });
  $zf.children().first().append(
    `<button type="button" class="btn btn-default btn-sm rcj-analyser"
             style="margin-left:8px" disabled>🤖 ${__("Analyser la facture")}</button>`);
  $zf.find(".rcj-analyser").on("click", () => {
    frappe.call({
      method: API + ".analyser",
      args: { photo: etat.facture, type_depense: d.get_value("type_depense") },
      freeze: true, freeze_message: __("Lecture de la facture…"),
      callback: (r) => {
        const m = r.message || {};
        if (m.montant) d.set_value("montant", m.montant);
        if (m.tva) d.set_value("tva", m.tva);
        if (m.taux_tva) d.set_value("taux_tva", m.taux_tva);
        if (m.compte_suggere) d.set_value("compte", m.compte_suggere);
        if (m.fournisseur) d.set_value("fournisseur", m.fournisseur);
        etat.numero = m.numero || null;
        etat.date_facture = m.date || null;
        etat.timbre = flt(m.timbre || 0);
        etat.analyse_faite = true;
        etat.analyse_type = d.get_value("type_depense");
        // ⚠️ `set_value` ne déclenche PAS l'événement `change` du champ : sans cet appel, le
        // montant lu sur la facture ne recalculait jamais la retenue (chèque 4001060, 30/10).
        maj_retenue();
        // Détection BL : la fiche sera marquée « Bon de livraison » et la
        // facture qui la couvre sera rattachée plus tard (bouton sur la
        // facture d'achat), éventuellement avec d'autres BL du fournisseur.
        etat.est_bl = !!m.est_bl;
        etat.numero_bl = m.numero_bl || null;
        if (m.est_bl && d.get_value("type_depense") !== "Dépense non facturée") {
          frappe.show_alert({
            message: __("📦 BON DE LIVRAISON détecté{0} — la facture sera rattachée plus tard.",
              [m.numero_bl ? " (n° " + frappe.utils.escape_html(m.numero_bl) + ")" : ""]),
            indicator: "orange",
          }, 8);
        }
        maj_bouton();
        // La description LUE sur la photo d'abord ; à défaut, le gabarit
        // « Facture n° — fournisseur ». On ne touche jamais une saisie déjà faite.
        if (!d.get_value("description")) {
          if (m.description) {
            d.set_value("description", m.description);
          } else if (m.numero) {
            d.set_value("description", __("Facture {0} — {1}", [m.numero, m.fournisseur || ""]));
          }
        }
        frappe.show_alert({
          message: m.coherent
            ? __("Lecture cohérente (HT + TVA + timbre = TTC).")
            : __("Lecture à VÉRIFIER : les totaux ne tombent pas juste."),
          indicator: m.coherent ? "green" : "orange",
        });
        // Rapprochement fournisseur : uniquement pour la FACTURE D'ACHAT — c'est
        // le seul type qui rattache ou crée une fiche fournisseur.
        etat.matricule = m.matricule || null;
        etat.supplier = m.fournisseur_certain || null;
        etat.nouveau_fournisseur = false;
        etat.fournisseur_candidats = (m.fournisseur_candidats || []).length ? m : null;
        // BL déjà reçus que la facture couvre (25/11/2026) : le serveur a lu ceux qu'elle cite et, fournisseur
        // connu, les a rapprochés de ses BL ouverts. S'il reste un doute sur le fournisseur et que des BL sont
        // cités, on le fait trancher tout de suite : c'est lui qui dit quels BL sont déjà reçus.
        etat.bls_cites = m.bls_cites || [];
        etat.bls = m.bls || null;
        etat.bls_empreinte = null;   // l'analyse ne voit pas les lignes : rien d'apparié
        etat.bls_coches = (m.bls && m.bls.coches) || [];
        etat.bls_chargement = false;
        if (d.get_value("type_depense") === "Dépense avec facture" && !m.est_bl) {
          if (m.fournisseur_motif === "bl" && m.fournisseur_certain) {
            frappe.show_alert({ message: __("Fournisseur reconnu par le BL cité : {0}", [m.fournisseur_certain]),
                                indicator: "green" });
          } else if (!m.fournisseur_certain && etat.bls_cites.length && (m.fournisseur_candidats || []).length) {
            rcj_choisir_fournisseur(m, (choix) => { etat.supplier = choix; etat.nouveau_fournisseur = !choix; charger_bls(); });
          }
        }
        // Dépense avec facture : l'employé choisit « Seulement dépense » ou « En partie achat » ;
        // la lecture des lignes d'articles ne part que sur ce second choix.
        // Facture d'achat (26/11/2026) : rien à choisir — si elle cite des BL (ou qu'un BL est coché), ses lignes sont lues.
        raz_choix_stock();
        etat.achat_sans_bl = false;
        rcj_zone_bls(d, etat, () => { redessiner_articles(); maj_bouton(); });
        rcj_zone_articles(d, etat, API, maj_bouton);
        if (d.get_value("type_depense") === "Facture d'achat") {
          if (m.fournisseur_certain) {
            frappe.show_alert({
              message: __("Fournisseur reconnu par le {0} : {1}",
                [m.fournisseur_motif === "matricule" ? __("matricule fiscal")
                  : m.fournisseur_motif === "bl" ? __("BL cité") : __("nom"),
                 m.fournisseur_certain]),
              indicator: "green",
            });
          } else if ((m.fournisseur_candidats || []).length) {
            // Le fournisseur choisi dit aussi quels BL de la facture sont déjà reçus chez lui.
            rcj_choisir_fournisseur(m, (choix) => { etat.supplier = choix; etat.nouveau_fournisseur = !choix; charger_bls(); });
          }
        }
      },
    });
  });
  const basculer_facture = () => {
    const type = type_depense_courant();
    // Le masquage est porté par `depends_on` (cf. la définition des champs) ;
    // ce toggle ne fait que suivre immédiatement, sans attendre un refresh.
    $zf.toggle(type !== "Dépense non facturée");
    // « Pas payé » : facture d'achat (aucune écriture, dette avec la facture)
    // ET dépense avec facture (charge immédiate contre le découvert, réglée
    // plus tard via « 💸 Dépenses à payer » — décision utilisateur 24/08).
    const modes = type !== "Dépense non facturée"
      ? "Espèces\nChèque\nCarte de crédit\nVirement\nTraite bancaire\nPas payé"
      : "Espèces\nChèque\nCarte de crédit\nVirement\nTraite bancaire";
    const mode_courant = d.get_value("mode");
    d.set_df_property("mode", "options", modes);
    // set_df_property vide la valeur : on la repose (repli Espèces).
    d.set_value("mode",
      modes.split("\n").includes(mode_courant) ? mode_courant : "Espèces");
    // Le compte par défaut (Dépenses non déclarées) n'a de sens que pour une
    // dépense NON facturée ; avec facture, c'est la CLASSIFICATION (ou un choix
    // manuel) qui le donne — un pré-remplissage tromperait l'employé.
    if (type === "Dépense avec facture"
        && d.get_value("compte") === "Dépenses non déclarées - A&S") {
      d.set_value("compte", "");
    }
    if (type === "Dépense non facturée" && !d.get_value("compte")) {
      d.set_value("compte", "Dépenses non déclarées - A&S");
    }
    // Le choix du partage n'existe que pour « Dépense avec facture » : la zone suit le type.
    if (type === "Dépense avec facture" && etat.analyse_faite && etat.analyse_type && etat.analyse_type !== type && !initial) {
      // Analyse faite sous un autre type : elle n'a lu ni les BL cités ni le compte — on la redemande (relecture du
      // 25/11/2026 : sinon le BL n'était pas reconnu et la réduction était rachetée).
      etat.analyse_faite = false;
      etat.bls_cites = []; etat.bls = null; etat.bls_coches = []; etat.bls_chargement = false; etat.bls_empreinte = null;
      raz_choix_stock();
      $zf.find(".rcj-analyser").prop("disabled", !etat.facture);
      frappe.show_alert({ message: __("Ré-analysez la facture (bouton 🤖) : en « Dépense avec facture », l'analyse lit aussi les BL cités et le compte."),
                          indicator: "orange" }, 8);
    } else if (type === "Facture d'achat" && etat.analyse_faite && etat.analyse_type === "Dépense avec facture" && !initial) {
      // Dans l'autre sens (26/11/2026), l'analyse a déjà tout ce qu'il faut (fournisseur, BL cités) : elle est gardée.
      // Les lignes déjà lues et choisies aussi (elles seront reçues) ; les BL sont relus « pour une facture d'achat ».
      etat.analyse_type = type;
      etat.achat_sans_bl = false;
      if (etat.choix_stock === "achat" && etat.articles_lus && (etat.articles || []).length) etat.achat_avec_lignes = true;
      else raz_choix_stock();
      charger_bls();
    }
    rcj_zone_bls(d, etat, () => { redessiner_articles(); maj_bouton(); });
    rcj_zone_articles(d, etat, API, maj_bouton);
    maj_retenue();
  };
  d.fields_dict.type_depense.$input.on("change", basculer_facture);
  // Le bouton « Saisir en Facture d'achat » de l'alerte « tout le HT est de la marchandise » : un clic, rien à refaire.
  // (`set_value` est asynchrone et ne déclenche pas `change` : on attend, puis on bascule.)
  d.rcj_vers_facture_achat = async () => {
    await d.set_value("type_depense", "Facture d'achat");
    basculer_facture();
    frappe.show_alert({ message: __("Pièce passée en « Facture d'achat » : BL et articles gardés. Vérifiez, puis enregistrez."),
                        indicator: "blue" }, 7);
  };
  // Le montant et le fournisseur decident aussi de la retenue : l-analyse de la facture les
  // remplit toute seule, d-ou l-ecoute sur `change` en plus de la frappe.
  d.fields_dict.montant.$input.on("change input", () => maj_retenue());
  d.fields_dict.fournisseur.$input.on("change input", () => maj_retenue());
  // Formules : Frappe évalue déjà « 4891*0.01 » dans un champ Montant, mais pas le « % » — il
  // vide alors le champ. On garde le texte tapé et on l'évalue nous-mêmes au change ; « 1% »
  // seul = 1 % du TTC hors timbre (demande utilisateur 30/10/2026).
  const brut = { retenue: "", montant_paye: "" };
  const base_formule = () => flt(d.get_value("montant")) - flt(etat.timbre || 0);
  const appliquer_formule = (champ) => {
    if (!/%/.test(brut[champ])) return false;
    const v = rcj_formule_montant(brut[champ], base_formule());
    brut[champ] = "";
    if (v === null) { frappe.show_alert({ message: __("Formule illisible : saisissez un montant."), indicator: "orange" }); return false; }
    return d.set_value(champ, v).then(() => true);   // promesse : la valeur posée, la suite peut la lire
  };
  d.fields_dict.retenue.$input.on("input", (e) => {
    brut.retenue = $(e.currentTarget).val();
    retenue_touchee = true;
    paye_touche = false;            // la retenue corrigée redonne le net à payer
    maj_retenue();
  });
  d.fields_dict.retenue.$input.on("change", async () => {
    await appliquer_formule("retenue");
    rendre_paiements.recalculer();     // le net change : le reste des règlements fractionnés aussi
  });
  d.fields_dict.montant_paye.$input.on("input", (e) => {
    brut.montant_paye = $(e.currentTarget).val();
    paye_touche = true;
    maj_retenue();
  });
  d.fields_dict.montant_paye.$input.on("change", () => { appliquer_formule("montant_paye"); });

  // Chèque : photo obligatoire, même patron que l'encaissement. Traite : la même
  // zone, photo facultative.
  const $zc = zone_photo("zone_cheque", "cheque", "cheque_nom", __("Photo du chèque / de la traite"),
    () => rcj_photo_piece_ajoutee(etat.cheque, etat.cheque_nom, d.get_value("mode"), (lu) => {
      if (lu.mode_propose && !(d.get_value("n_cheque") || "").trim()) d.set_value("mode", lu.mode_propose);
      if (lu.numero && !(d.get_value("n_cheque") || "").trim()) d.set_value("n_cheque", lu.numero);
      if (lu.banque) d.set_value("banque", lu.banque);
      if (lu.echeance && d.get_value("mode") === "Traite bancaire" && !d.get_value("echeance")) {
        d.set_value("echeance", lu.echeance);
      }
      // Le chèque dit ce qui sort de la banque. S'il ne porte pas le net à payer affiché, on le
      // dit ici aussi, et on offre de reprendre le montant lu comme montant payé (la retenue
      // en découlera). Jamais imposé : la lecture n'est pas au millime (30/10/2026).
      if (lu.ecart_montant !== undefined && Math.abs(lu.ecart_montant) > RCJ_TOLERANCE_LECTURE) {
        const $z = d.fields_dict.zone_retenue.$wrapper;
        const brut = Math.abs(flt(lu.montant) - flt(d.get_value("montant"))) <= RCJ_TOLERANCE_LECTURE
          && flt(d.get_value("retenue")) > 0;
        $z.append(`<div class="rcj-warn-banner rcj-ecart-lu" style="margin-top:6px">⚠️ ${
          __("Le chèque lu porte {0}, le net à payer est {1} (écart {2}).",
             [rcj_dt(lu.montant), rcj_dt(attendu_piece()), rcj_dt(lu.ecart_montant)])}${
          brut ? " " + __("Le chèque semble au BRUT : la retenue n'a pas été déduite.") : ""}
          ${paiement_net_visible() ? `<button type="button" class="btn btn-xs btn-default rcj-reprendre-lu" style="margin-left:8px">${
            __("Reprendre le montant lu ({0})", [rcj_dt(lu.montant)])}</button>` : ""}</div>`);
        $z.find(".rcj-reprendre-lu").on("click", () => {
          d.set_value("montant_paye", flt(lu.montant));
          paye_touche = true;
          maj_retenue();
        });
      }
    }, attendu_piece));
  // Ce que le chèque / le virement doit porter : le montant payé saisi, sinon le net affiché.
  function attendu_piece() {
    return paiement_net_visible() && flt(d.get_value("montant_paye")) > 0
      ? flt(d.get_value("montant_paye"))
      : flt(d.get_value("montant")) - flt(d.get_value("retenue") || 0);
  }
  const basculer_cheque = () =>
    $zc.toggle(["Chèque", "Traite bancaire"].includes(d.get_value("mode")) && !d.get_value("fractionne"));
  const maj_libelles_mode = () => {
    const mode = d.get_value("mode");
    d.set_df_property("n_cheque", "label",
      mode === "Traite bancaire" ? __("N° de traite")
        : mode === "Virement" ? __("Référence du virement (facultatif)")
          : __("N° de chèque (7 chiffres)"));
  };
  d.fields_dict.mode.$input.on("change", () => { basculer_cheque(); maj_libelles_mode(); maj_retenue(); });

  // « Payé depuis : Zitouna / BIAT » (16/12/2026) : deux gros boutons, aucun choisi d'avance ; tant qu'il manque,
  // la ligne orange du pied le dit et amène ici (maj_bouton).
  const rendre_banque_paiement = () => {
    const $z = d.fields_dict.zone_banque_paiement.$wrapper;
    $z.html(rcj_html_choix_banque(etat.banque_paiement));
    $z.find(".rcj-banque-btn").on("click", (e) => {
      etat.banque_paiement = $(e.currentTarget).attr("data-banque");
      rendre_banque_paiement();
      maj_bouton();
    });
  };
  etat.apres_mode = () => { rcj_changement_mode(d, etat); rendre_banque_paiement(); maj_bouton(); };
  etat.apres_banque = () => maj_bouton();
  rendre_banque_paiement();

  // Paiement fractionné : lignes de règlement rendues dans zone_paiements.
  // « Pas payé » possible par ligne pour les DEUX types facturés (paiement
  // partiel — la part non payée part en dette).
  // La cible est le NET : TTC − retenue, exactement ce que l'enregistrement exige des lignes
  // (`a_regler`). Elle visait le TTC : « Somme : 1 700 / 1 775,885 » pour un net de 1 758,136
  // (10/12/2026) — le reste affiché aurait été faux de la retenue.
  const rendre_paiements = rcj_zone_paiements(d, etat,
    () => flt(d.get_value("montant")) - flt(d.get_value("retenue") || 0),
    ["Espèces", "Chèque", "Carte de crédit", "Virement", "Traite bancaire", "Pas payé"]);
  d.fields_dict.fractionne.$input.on("change", () => { basculer_cheque(); rendre_paiements(); maj_retenue(); });
  d.fields_dict.fractionne.$input.on("change", () => maj_bouton());   // la banque attendue change de place
  d.fields_dict.montant.$input.on("change", () => rendre_paiements.recalculer());

  frappe.call({
    method: "customization_app.caisse_encaissement_dettes.banques",
    callback: (r) => {
      etat.banques = r.message || [];
      d.set_df_property("banque", "options",
        [""].concat(etat.banques).join("\n"));
      // La banque d'un virement / d'une carte va à « Payé depuis » (pré-remplissage), jamais au champ du chèque.
      const origine = initial || refaire;
      if (origine && origine.banque && !RCJ_MODES_BANQUE_A_CHOISIR.includes(origine.mode)) d.set_value("banque", origine.banque);
    },
  });

  // Les caisses qu'on peut désigner comme payeuses (24/11/2026) : la sienne en premier, sélectionnée.
  frappe.call({
    method: API + ".caisses_payeuses",
    callback: (r) => {
      const c = r.message || {};
      d.set_df_property("caisse_payeur", "options", (c.caisses || []).join("\n"));
      Promise.resolve(d.set_value("caisse_payeur", (initial && initial.caisse) || (refaire && refaire.caisse) || c.moi || ""))
        .then(() => { etat.payeur_touche = false; });
    },
  });

  d.show();
  if (!initial && !refaire) rcj_zone_accord(d);
  rcj_masquer_code(d);
  basculer_facture();
  basculer_cheque();
  maj_libelles_mode();
  if (initial) pre_remplir(initial);
  if (refaire) pre_remplir_refaire(refaire);

  // Refaire (28/11/2026) : la pièce d'origine est déjà là (photo de la facture, du chèque), l'autre type est proposé,
  // le paiement repris. L'ANALYSE EST À REFAIRE : c'est elle qui lit le compte, les BL cités et les lignes selon le
  // type choisi. Rien n'est défait tant que l'employé n'a pas enregistré.
  async function pre_remplir_refaire(x) {
    const esc = frappe.utils.escape_html;
    etat.supplier = x.supplier || null;
    etat.numero = x.numero_facture || null;
    etat.date_facture = x.date_facture || null;
    await d.set_value("type_depense", x.type_propose || "Dépense avec facture");
    basculer_facture();
    await d.set_values({ description: x.description || "", montant: x.montant || 0,
                         fournisseur: x.fournisseur || "", tva: x.tva || 0, taux_tva: x.taux_tva || 0 });
    await d.set_value("mode", x.mode || "Espèces");
    basculer_cheque();
    maj_libelles_mode();
    await d.set_value("n_cheque", x.n_cheque || "");
    // Virement / carte : la banque n'est reprise que si elle avait été RÉPONDUE (le serveur ne la rend pas sinon) —
    // une ancienne saisie passée d'office sur Zitouna repose la question.
    if (RCJ_MODES_BANQUE_A_CHOISIR.includes(x.mode)) etat.banque_paiement = rcj_banque_societe(x.banque) || null;
    else if (x.banque) await d.set_value("banque", x.banque);
    rendre_banque_paiement();
    if (x.echeance) await d.set_value("echeance", x.echeance);
    if (flt(x.retenue) > 0) { retenue_touchee = true; await d.set_value("retenue", x.retenue); }
    if (x.montant_paye) { await d.set_value("montant_paye", x.montant_paye); paye_touche = true; }
    if (x.photo_facture) {
      etat.facture = x.photo_facture;
      etat.facture_nom = /^data:application\/pdf/.test(x.photo_facture) ? "facture-origine.pdf" : "facture-origine.jpg";
      $zf.find(".rcj-ph-nom").html(`<a href="#" class="rcj-ph-voir">✓ ${__("facture d'origine")}</a>`);
      $zf.find(".rcj-analyser").prop("disabled", false);
    }
    if (x.photo_cheque) {
      etat.cheque = x.photo_cheque;
      etat.cheque_nom = "cheque-origine.jpg";
      $zc.find(".rcj-ph-nom").html(`<a href="#" class="rcj-ph-voir">✓ ${__("photo d'origine")}</a>`);
    }
    const lignes = (x.a_defaire || []).map((t) => `<li>${esc(t)}</li>`).join("");
    d.fields_dict.zone_correction.$wrapper.html(`
      <div class="rcj-recap" style="padding:10px 12px;margin-bottom:8px;font-size:12.5px;background:#fff7e6;border:1px solid #ffd591;border-radius:6px">
        <div style="font-weight:700">🔁 ${__("Vous refaites la saisie {0} — {1}, saisie par {2}.",
          [esc(x.name), esc(x.type_depense || ""), esc(x.auteur || "")])}</div>
        <div style="margin-top:4px">${__("1. Choisissez le bon type. 2. Analysez la facture (bouton 🤖). 3. Vérifiez, puis enregistrez.")}
          <b>${__("Rien n'est défait tant que vous n'avez pas enregistré.")}</b></div>
        <div style="margin-top:6px">${__("À l'enregistrement :")}<ul style="margin:2px 0 0 18px;padding:0">${lignes}</ul></div>
      </div>`);
    maj_bouton();
    maj_retenue();
  }

  // Correction : tout ce que l'écriture d'origine portait, tel que la fenêtre l'aurait saisi.
  // La facture est déjà lue (pas de nouvelle analyse exigée) ; sa photo et celle du chèque sont
  // reconduites par le serveur, sauf si l'opérateur en reprend une.
  async function pre_remplir(i) {
    const esc = frappe.utils.escape_html;
    etat.analyse_faite = true;
    etat.supplier = i.supplier || null;
    etat.numero = i.numero_facture || null;
    etat.date_facture = i.date_facture || null;
    etat.est_bl = !!i.est_bl;
    etat.numero_bl = i.numero_bl || null;
    // ⚠️ `set_value` est asynchrone : sans `await`, `basculer_facture` relisait l'ancien type
    // (« Dépense non facturée »), cachait la section Facture et remettait le mode à Espèces.
    await d.set_value("type_depense", i.type_depense);
    basculer_facture();
    await d.set_values({ description: i.description || "", montant: i.montant || 0,
                         fournisseur: i.fournisseur || "", tva: i.tva || 0, taux_tva: i.taux_tva || 0 });
    if (i.compte) await d.set_value("compte", i.compte);
    await d.set_value("mode", i.mode || "Espèces");
    basculer_cheque();
    maj_libelles_mode();
    await d.set_value("n_cheque", i.n_cheque || "");
    // Virement / carte : la banque répondue à la saisie (mention « Payé depuis ») ; sans elle (saisie d'avant le
    // 16/12/2026, Zitouna posée d'office), la question est reposée.
    if (RCJ_MODES_BANQUE_A_CHOISIR.includes(i.mode)) etat.banque_paiement = rcj_banque_societe(i.banque) || null;
    else if (i.banque) await d.set_value("banque", i.banque);
    rendre_banque_paiement();
    if (i.echeance) await d.set_value("echeance", i.echeance);
    // La retenue d'origine est tenue pour une saisie (elle ne sera pas écrasée par la
    // proposition) ; le montant réellement payé d'origine prime, comme à la saisie.
    retenue_touchee = true;
    await d.set_value("retenue", i.retenue || 0);
    if (i.montant_paye) { await d.set_value("montant_paye", i.montant_paye); paye_touche = true; }

    // Le bandeau : ce qu'on corrige, et tout ce qui y est rattaché.
    const lien = (dt, nom) => nom
      ? `<a href="/app/${frappe.router.slug(dt)}/${encodeURIComponent(nom)}" target="_blank">${esc(nom)}</a>` : "—";
    const photos = (i.photos || []).map((p) =>
      `<a href="#" class="rcj-photo-origine" data-url="${esc(p.url)}">📎 ${esc(p.nom)}</a>`).join(" · ");
    const mouvements = (i.mouvements || []).map((m) =>
      `<div>🏦 <a href="/app/identification-bancaire" target="_blank">${esc(m.operation || "")}</a>
         ${__("du")} ${frappe.datetime.str_to_user(m.date)} — <b>${rcj_dt(flt(m.debit) || flt(m.credit))}</b>
         (${esc(m.reference || "")}, ${esc(m.statut || "")}${flt(m.ecart) ? ", " + __("écart") + " " + rcj_dt(m.ecart) : ""})</div>`).join("");
    d.fields_dict.zone_correction.$wrapper.html(`
      <div class="rcj-recap" style="padding:8px 12px;margin-bottom:8px;font-size:12.5px;background:#f6f7f9;border-radius:6px">
        <div>✏️ ${__("Écriture corrigée :")} ${lien("Journal Entry", i.name)}
          ${i.corrige ? `<span class="text-muted">(${__("corrigeait déjà")} ${esc(i.corrige)})</span>` : ""}
          · ${__("Fiche :")} ${i.fiche_doctype ? lien(i.fiche_doctype, i.fiche || i.depense) : "—"}</div>
        <div>${__("Pièces :")} ${photos || "—"}</div>
        ${mouvements || `<div class="text-muted">🏦 ${__("Aucun mouvement bancaire rattaché à cette écriture pour l'instant.")}</div>`}
      </div>`);
    d.fields_dict.zone_correction.$wrapper.find(".rcj-photo-origine").on("click", (e) => {
      e.preventDefault(); rcj_apercu_url($(e.currentTarget).data("url"));
    });
    $zf.find(".rcj-ph-nom").html(`<span class="text-muted">✓ ${__("facture d'origine reconduite (bandeau ci-dessus)")}</span>`);
    $zc.find(".rcj-ph-nom").html(`<span class="text-muted">✓ ${__("photo d'origine reconduite (reprenez-en une si le chèque a changé)")}</span>`);
    maj_bouton();
    maj_retenue();
  }
}


RapportCaisseJournaliere.prototype._render_depenses = function () {
  const esc = frappe.utils.escape_html;
  const dep = this._data.depenses || {};
  let rows = dep.lignes || [];
  const $c = $("#rcj-depenses").empty();
  if (!rows.length) return;

  // Filtre « BL seulement » : la description porte « BL n°X » (posé par
  // l'analyse) pour toute dépense dont le justificatif est un bon de livraison.
  const est_bl = (l) => /BL n°/i.test(l.description || "");
  const nb_bl = rows.filter(est_bl).length;
  if (this._depenses_bl_seulement) rows = rows.filter(est_bl);

  const par_mode = Object.entries(dep.par_mode || {})
    .map(([m, v]) => `${esc(m)} : <b>${this._fmt(v)}</b>`).join(" · ");
  const body = rows.map((l) => {
    const style = RCJ_MODE[l.mode] || { bg: "#eee", fg: "#333" };
    return `<tr>
      <td style="white-space:nowrap">${frappe.datetime.str_to_user(l.date)}</td>
      <td>${esc(l.saisi_par || "")}</td>
      <td>${esc(l.type || "")}</td>
      <td>${est_bl(l) ? '<span class="rcj-badge" style="background:#fff7e6;color:#ad6800;border:1px solid #ffd591">📦 BL</span> ' : ""}${esc(l.description || "")}</td>
      <td><span class="rcj-badge" style="background:${style.bg};color:${style.fg}">${esc(l.mode)}</span></td>
      <td style="text-align:right;font-weight:700">${this._fmt(l.montant)}</td>
      <td style="text-align:center">${l.piece
        ? `<a href="#" class="rcj-piece" data-url="${esc(l.piece)}" title="${__("Voir le justificatif")}">📎</a>`
        : '<span style="opacity:.25">📎</span>'}</td>
      <td><a href="/app/${frappe.router.slug(l.doctype || "Journal Entry")}/${
        encodeURIComponent(l.name)}" target="_blank">${esc(l.name)}</a></td>
      <td style="white-space:nowrap">${["Dépense avec facture", "Facture d'achat"].includes(l.type) && (l.doctype || "Journal Entry") === "Journal Entry"
        ? `<button type="button" class="btn btn-xs btn-default rcj-corriger" data-je="${esc(l.name)}" title="${__("Corriger cette dépense (montant, retenue, chèque…)")}">✏️ ${__("Corriger")}</button>`
        : ""}${["Dépense non facturée", "Dépense avec facture", "Facture d'achat"].includes(l.type) && (l.doctype || "Journal Entry") === "Journal Entry"
        ? ` <button type="button" class="btn btn-xs btn-default rcj-refaire" data-je="${esc(l.name)}" title="${__("Mauvais type choisi (dépense ↔ facture d’achat), ou saisie à reprendre en entier : elle est défaite puis refaite")}">🔁 ${__("Refaire")}</button>`
        : ""}</td>
    </tr>`;
  }).join("");

  $c.html(`
    <div class="rcj-recap">
      <div class="rcj-recap-head" style="background:linear-gradient(90deg,#7b241c,#a93226)">
        🧾 Dépenses de la caisse — ${this._fmt(dep.total)} DT
        <span style="font-weight:400;font-size:12px;margin-left:10px">${par_mode}</span>
        ${nb_bl ? `<button type="button" class="btn btn-xs rcj-filtre-bl"
          style="float:right;background:${this._depenses_bl_seulement ? "#ffd591" : "#fff"};font-weight:700">
          📦 BL seulement (${nb_bl})</button>` : ""}
      </div>
      <div style="overflow-x:auto"><table class="rcj-recap-tbl" style="min-width:760px">
        <thead><tr><th style="text-align:left">Date</th><th style="text-align:left">Saisie par</th>
          <th style="text-align:left">Type</th><th style="text-align:left">Description</th>
          <th style="text-align:left">Mode</th><th>Montant</th><th>Pièce</th>
          <th style="text-align:left">Écriture</th><th></th></tr></thead>
        <tbody>${body}</tbody>
      </table></div>
    </div>`);
  $c.find(".rcj-filtre-bl").on("click", () => {
    this._depenses_bl_seulement = !this._depenses_bl_seulement;
    this._render_depenses();
  });
  $c.find(".rcj-piece").on("click", (e) => {
    e.preventDefault();
    rcj_apercu_url($(e.currentTarget).data("url"));
  });
  // ✏️ Corriger une dépense facturée a posteriori (30/10/2026) : la fenêtre de saisie se
  // rouvre pré-remplie depuis l'écriture ; le serveur dit d'abord si la correction est possible.
  $c.find(".rcj-corriger").on("click", (e) => {
    const je = $(e.currentTarget).data("je");
    frappe.call({
      method: "customization_app.caisse_depenses.details_depense",
      args: { journal_entry: je },
      freeze: true, freeze_message: __("Lecture de l'écriture…"),
      callback: (r) => {
        const i = r.message || {};
        if (i.motif_refus) {
          frappe.msgprint({ title: __("Correction impossible"), indicator: "orange",
                            message: frappe.utils.escape_html(i.motif_refus) });
          return;
        }
        rcj_depense(this, i);
      },
    });
  });
  // 🔁 Refaire (28/11/2026) : mauvais type choisi, ou saisie que « Corriger » refuse (part en stock, BL couverts).
  // Le serveur dit d'abord si la saisie peut être défaite, et ce qui le sera ; rien n'est touché avant l'enregistrement.
  $c.find(".rcj-refaire").on("click", (e) => {
    const je = $(e.currentTarget).data("je");
    frappe.call({
      method: "customization_app.caisse_defaire.etat",
      args: { journal_entry: je },
      freeze: true, freeze_message: __("Lecture de la saisie…"),
      callback: (r) => {
        const x = r.message || {};
        if (x.motif_refus) {
          frappe.msgprint({ title: __("Cette saisie ne se refait pas ici"), indicator: "orange",
                            message: frappe.utils.escape_html(x.motif_refus) });
          return;
        }
        rcj_depense(this, null, x);
      },
    });
  });
};


// ── Validation (clôture) de la caisse ────────────────────────────────────────
// État AVANT (report de la clôture précédente) -> mouvements du jour -> APRÈS
// (théorique), espèces comptées et écart — figé dans un document soumis avec
// son PDF instantané. Chaque employé valide SA caisse ; la direction valide
// n'importe laquelle et la globale « Tous les employés ».
const RCJ_COMMENTAIRE_MIN = 10;
// Motifs qui se suffisent (caisse_cloture.MOTIFS_SANS_COMMENTAIRE) : confirmer une dépense payée pour un collègue.
const RCJ_MOTIFS_SANS_COMMENTAIRE = ["Je confirme l'avoir payée de ma caisse"];

// Un point de contrôle à justifier : motif (liste propre au type de point) + commentaire.
// `precedente` = « motif — commentaire » relu d'une réouverture (ou un ancien texte libre).
function rcj_html_point_a_justifier(c, precedente) {
  const esc = frappe.utils.escape_html;
  const motifs = c.motifs || ["Autre"];
  let motif = "", commentaire = precedente || "";
  motifs.forEach((m) => {
    if (precedente && precedente.indexOf(m + " — ") === 0) { motif = m; commentaire = precedente.slice(m.length + 3); }
  });
  // Ce que le point veut dire, ses documents et le détail de la tâche (25/11/2026 : « qu'il comprenne rapidement de
  // quoi il s'agit »). Les documents s'ouvrent dans une FENÊTRE par-dessus le comptage (sa demande : « en popup, pas
  // nouvelle fenêtre ») — `rcj_ouvrir_lien_point`, branché sur la fenêtre de comptage.
  const liens = (c.liens || []).map((l) => `<a class="btn btn-xs btn-default" href="${esc(l.url)}"
      style="margin:6px 6px 0 0">🔎 ${esc(l.label)}</a>`).join("");
  const details = (c.details || []).length ? `
    <details style="margin-top:6px;font-size:12.5px">
      <summary style="cursor:pointer;color:#7a5d10">${__("Voir le détail")}</summary>
      <table style="margin-top:4px;width:100%">${c.details.map(([nom, valeur]) => `<tr>
        <td style="color:#8a7a4a;padding:2px 8px 2px 0;vertical-align:top;white-space:nowrap">${esc(nom)}</td>
        <td style="padding:2px 0">${esc(valeur)}</td></tr>`).join("")}</table>
    </details>` : "";
  return `<div class="rcj-just-bloc" data-cle="${esc(c.cle)}" data-libelle="${esc(c.libelle)}"
      style="border:1px solid #e6d9a8;background:#fffbe9;border-radius:6px;padding:8px 10px;margin-bottom:6px">
    <div style="color:#7a5d10;font-weight:600">⚠️ ${rcj_lier_documents(esc(c.libelle))}</div>
    ${c.aide ? `<div style="font-size:12.5px;color:#6b5a1e;margin-top:3px">${esc(c.aide)}</div>` : ""}
    ${liens}${details}
    <select class="form-control input-sm rcj-just-motif" style="margin-top:4px">
      <option value="">${__("— Motif (obligatoire) —")}</option>
      ${motifs.map((m) => `<option value="${esc(m)}"${m === motif ? " selected" : ""}>${esc(m)}</option>`).join("")}
    </select>
    <input class="form-control input-sm rcj-just" style="margin-top:4px" value="${esc(commentaire)}"
           placeholder="${__("Expliquez : qui, quand, pourquoi ({0} caractères minimum)", [RCJ_COMMENTAIRE_MIN])}">
    <div class="rcj-just-err" style="display:none;color:#c0392b;font-size:12px;margin-top:2px"></div>
  </div>`;
}

// Un document cité par un point de contrôle, ouvert dans une FENÊTRE par-dessus le comptage (25/11/2026) : la fenêtre
// de comptage reste ouverte dessous, avec tout ce qui est saisi. Les liens du libellé et les boutons « Ouvrir… »
// passent par ici ; un lien qu'on ne reconnaît pas garde son comportement normal.
const RCJ_DOCUMENT_DU_LIEN = {
  "tache-de-travail": ["Tache de travail", "Tâche"], "sales-order": ["Sales Order", "Commande"],
  "delivery-note": ["Delivery Note", "Bon de livraison"], "payment-entry": ["Payment Entry", "Paiement"],
};
function rcj_ouvrir_lien_point(ev) {
  const m = String($(this).attr("href") || "").match(/^\/app\/([^/?#]+)\/([^/?#]+)/);
  const doc = m && RCJ_DOCUMENT_DU_LIEN[m[1]];
  if (!doc) return;
  // ⚠️ LES DEUX. Sans stopPropagation, le routeur de Frappe (clic sur un lien « /app/… », écouté sur <body>) change
  // AUSSI de page : la fenêtre de comptage se ferme et tout ce qui était saisi est perdu (vu à l'essai du 25/11/2026).
  ev.preventDefault();
  ev.stopPropagation();
  const nom = decodeURIComponent(m[2]);
  frappe.require("/assets/customization_app/js/ouvrir_document.js",
    () => customization_app.ouvrir_document(doc[0], nom, { titre: `${__(doc[1])} · ${nom}` }));
}

// Un libellé de point de contrôle avec ses documents cliquables (commande, tâche, paiement) : le
// collecteur ouvre la fiche, où la justification est aussi posée en commentaire (06/10/2026).
function rcj_lier_documents(texte_echappe) {
  return texte_echappe
    .replace(/\b(SAL-ORD-\d{4}-\d+)\b/g, '<a href="/app/sales-order/$1" target="_blank">$1</a>')
    .replace(/\b(Tache-\d+)\b/g, '<a href="/app/tache-de-travail/$1" target="_blank">$1</a>')
    .replace(/\b(ACC-PAY-\d{4}-\d+)\b/g, '<a href="/app/payment-entry/$1" target="_blank">$1</a>');
}

// Les points justifiés par l'employé, tels que le collecteur les lit sur sa carte.
// Accord préalable d'une dépense en espèces au-delà du seuil (24/11/2026) : la demande part aux responsables de collecte.
// Accord préalable dans la fenêtre de dépense (25/11/2026, « rendre le circuit lisible ») : le seuil est dit AVANT de
// saisir, et les demandes de l'employé (7 derniers jours) y sont avec leur état ; la zone se met à jour en direct à la
// décision d'un responsable (événement caisse_accord), et une demande se retire d'un clic.
function rcj_zone_accord(d) {
  const $z = d.fields_dict.zone_accord.$wrapper;
  const esc = frappe.utils.escape_html;
  const quand = (v) => (v ? frappe.datetime.str_to_user(String(v).slice(0, 16)) : "");
  const ETATS = {
    "En attente": ["#fff7ed", "#9a3412", "⏳", __("en attente de réponse")],
    "Accordé": ["#ecfdf5", "#065f46", "✅", __("accordée")],
    "Refusé": ["#fdecea", "#a93226", "❌", __("refusée")],
    "Utilisé": ["#eef1f4", "#5b6470", "✔", __("utilisée")],
    "Annulé": ["#eef1f4", "#5b6470", "↩", __("retirée")],
    "Expiré": ["#eef1f4", "#5b6470", "⌛", __("expirée")],
  };
  const maj = () => frappe.call({
    method: "customization_app.caisse_accord.etat_accords",
    callback: (r) => {
      const e = r.message || {};
      if (e.dispense || !e.seuil) { $z.html(""); return; }
      const lignes = (e.demandes || []).map((a) => {
        const [bg, fg, ic, lib] = ETATS[a.statut] || ["#eef1f4", "#333", "•", a.statut];
        let detail = "";
        if (a.statut === "Accordé") detail = __("par {0} — enregistrez votre dépense (valable jusqu'au {1})", [esc(a.decide_par_nom), quand(a.valable_jusqu_au)]);
        else if (a.statut === "Refusé") detail = __("par {0}", [esc(a.decide_par_nom)]) + (a.commentaire ? " : « " + esc(a.commentaire) + " »" : "");
        else if (a.statut === "En attente") detail = __("demandée le {0}", [quand(a.demande_le)]);
        else if (a.statut === "Utilisé") detail = a.journal_entry ? __("pour {0}", [esc(a.journal_entry)]) : "";
        const retirable = ["En attente", "Accordé"].includes(a.statut);
        return `<div style="display:flex;justify-content:space-between;gap:8px;align-items:center;background:${bg};color:${fg};border-radius:6px;padding:5px 8px;margin-top:4px">
          <span>${ic} <b>${rcj_dt(a.montant)}</b> — ${esc(a.objet || "")} · ${lib} ${detail}</span>
          ${retirable ? `<button class="btn btn-xs btn-default rcj-accord-retirer" data-name="${esc(a.name)}">${__("Retirer")}</button>` : ""}</div>`;
      }).join("");
      $z.html(`<div style="border:1px solid #bfdbfe;background:#eff6ff;color:#1e3a8a;border-radius:8px;padding:8px 10px;font-size:12.5px;margin-bottom:6px">
          💰 ${__("Au-delà de {0} payés en espèces, l'accord de {1} est nécessaire avant de payer.", [rcj_dt(e.seuil), esc((e.approbateurs || []).join(" ou "))])}
          ${lignes ? `<div style="margin-top:4px;font-weight:600">${__("Vos demandes")}</div>${lignes}` : ""}</div>`);
      $z.find(".rcj-accord-retirer").on("click", function () {
        const name = $(this).attr("data-name");
        frappe.confirm(__("Retirer cette demande ? Les responsables ne la verront plus."), () => frappe.call({
          method: "customization_app.caisse_accord.retirer", args: { name }, freeze: true,
          callback: () => { frappe.show_alert({ message: __("Demande retirée."), indicator: "orange" }); maj(); },
        }));
      });
    },
  });
  const sur_evenement = () => maj();
  frappe.realtime.on("caisse_accord", sur_evenement);
  window.rcj_accord_maj = maj;
  const avant = d.onhide;
  d.onhide = function () {
    frappe.realtime.off("caisse_accord", sur_evenement);
    if (window.rcj_accord_maj === maj) window.rcj_accord_maj = null;
    if (avant) avant.apply(this, arguments);
  };
  maj();
}

function rcj_demander_accord(info) {
  const d = new frappe.ui.Dialog({
    title: __("Accord nécessaire avant de payer"),
    fields: [
      { fieldtype: "HTML", fieldname: "explication" },
      { fieldtype: "Currency", fieldname: "montant", label: __("Montant à payer en espèces"), default: info.montant, reqd: 1 },
      { fieldtype: "Small Text", fieldname: "objet", label: __("Ce que vous allez payer"), default: info.objet || "", reqd: 1 },
      { fieldtype: "Data", fieldname: "fournisseur", label: __("Fournisseur"), default: info.fournisseur || "" },
    ],
    primary_action_label: __("Demander l'accord"),
    primary_action: (v) => frappe.call({
      method: "customization_app.caisse_accord.demander",
      args: { montant: v.montant, objet: v.objet, fournisseur: v.fournisseur, caisse: info.caisse || null },
      freeze: true,
      callback: (r) => {
        d.hide();
        const res = r.message || {};
        if (window.rcj_accord_maj) window.rcj_accord_maj();
        frappe.msgprint({
          title: res.deja ? __("Demande déjà envoyée") : __("Demande envoyée"),
          indicator: "blue",
          message: __("{0} ({1}) : {2} sont prévenus. Vous recevrez une notification ; une fois accordée, enregistrez la dépense (la fenêtre reste ouverte).",
                      [res.name, rcj_dt(v.montant), (res.approbateurs || []).join(", ")]),
        });
      },
    }),
  });
  d.fields_dict.explication.$wrapper.html(`<div style="background:#eff6ff;border:1px solid #bfdbfe;color:#1e3a8a;border-radius:8px;padding:9px 11px;font-size:13px">
    💰 ${info.message ? frappe.utils.escape_html(info.message) + "<br>" : ""}${__("Demandez-le ici, puis enregistrez la dépense quand il est accordé.")}</div>`);
  d.show();
}

// Revue des dépenses à la collecte (24/11/2026) : chaque dépense de la caisse, avec sa photo et ses signaux
// (doublon possible, payée par un collègue, montant élevé, sans facture, sans photo), à marquer « vu » ou à contester.
function rcj_html_revue_depenses(c, rv) {
  const deps = c.depenses || [];
  if (!deps.length) return "";
  const esc = frappe.utils.escape_html;
  rv = rv || {};
  const faites = deps.filter((l) => rv[l.name] && rv[l.name].verdict).length;
  const lignes = deps.map((l) => {
    const r = rv[l.name] || {};
    const photo = (l.photos || [])[0];
    const lien = `/app/${l.doctype === "Payment Entry" ? "payment-entry" : "journal-entry"}/${encodeURIComponent(l.name)}`;
    const img = !photo ? `<div class="rcj-rv-sansphoto">∅</div>`
      : /\.(jpe?g|png|webp|gif)$/i.test(photo.url) ? `<a href="${esc(photo.url)}" target="_blank"><img class="rcj-rv-photo" src="${esc(photo.url)}" alt=""></a>`
      : `<a class="rcj-rv-sansphoto" href="${esc(photo.url)}" target="_blank">📄</a>`;
    const etat = r.verdict === "vu" ? " rcj-rv-ok" : r.verdict === "conteste" ? " rcj-rv-ko" : "";
    return `<div class="rcj-rv-ligne${etat}" data-dep="${esc(l.name)}">
        <div class="rcj-rv-haut">${img}
          <div class="rcj-rv-info"><span class="rcj-rv-mt">${rcj_dt(l.montant)}</span> · ${esc(l.description || l.fournisseur || "")}
            <div class="text-muted">${esc(l.type || "")} · ${esc(l.mode || "")} · ${__("saisie par")} ${esc(l.saisi_par || "?")}${
              l.numero_facture ? " · " + __("fact.") + " " + esc(l.numero_facture) : ""} · <a href="${lien}" target="_blank">${esc(l.name)}</a></div>
            ${(l.signaux || []).map((s) => `<span class="rcj-rv-sig rcj-rv-sig-${esc(s.niveau)}">${s.niveau === "rouge" ? "⚠️ " : ""}${esc(s.texte)}</span>`).join("")}
          </div>
          <div class="rcj-rv-btns">
            <button class="btn btn-xs btn-default rcj-rv-vu">👁 ${__("Vu")}</button>
            <button class="btn btn-xs btn-default rcj-rv-ko-btn">✋ ${__("Contester")}</button>
          </div>
        </div>
        <input type="text" class="form-control rcj-rv-comm" value="${esc(r.commentaire || "")}"
          placeholder="${__("Pourquoi ? (son auteur et les responsables seront prévenus)")}" style="${r.verdict === "conteste" ? "" : "display:none"}">
      </div>`;
  }).join("");
  return `<div class="rcj-rv">
      <div class="rcj-rv-titre"><span>🧾 ${__("Dépenses de la caisse")} — <span class="rcj-rv-compte">${faites}/${deps.length}</span> ${__("passée(s) en revue")}</span>
        <a href="#" class="rcj-rv-tout">${__("Tout marquer vu")}</a></div>
      ${lignes}
    </div>`;
}

function rcj_html_controles_justifies(controles) {
  if (!controles || !controles.length) return "";
  const esc = frappe.utils.escape_html;
  return `<div class="rcj-cc-controles">
    <div class="rcj-cc-controles-titre">📋 ${__("Points de contrôle justifiés")} (${controles.length})
      <span class="rcj-cc-controles-note">${__("aussi en commentaire sur la commande / la tâche")}</span></div>
    ${controles.map((p) => `<div class="rcj-cc-controle"><div>${rcj_lier_documents(esc(p.libelle))}</div>
      <div class="rcj-cc-justif">→ ${esc(p.justification || "—")}</div></div>`).join("")}
  </div>`;
}

// Bascule la page sur une caisse et un jour, puis `ensuite` (compter, revoir…).
function rcj_aller_caisse(rapport, caisse, date, ensuite) {
  if (rapport) rapport._choix = null;
  $("#rcj-d1").val(date); $("#rcj-d2").val(date);
  const $sel = $("#rcj-employe");
  if (!$sel.find("option").filter(function () { return $(this).val() === caisse; }).length) {
    $sel.append($("<option>").val(caisse).text(caisse));
  }
  $sel.val(caisse);
  return Promise.resolve(rapport && rapport._fetch ? rapport._fetch() : null).then(() => { if (ensuite) ensuite(); });
}

function rcj_html_tickets(cartes, fmt, avecCaisse) {
  const esc = frappe.utils.escape_html;
  return `<div class="text-muted" style="font-size:12px;margin:4px 0">${__("Déjà en banque, rien dans le tiroir.")}</div>`
    + cartes.map(p => `<div style="border-top:1px solid #dfe4ea;padding:6px 0;word-break:break-word;overflow-wrap:anywhere">
      ${avecCaisse ? `<div class="text-muted">${esc(p.caisse)} · ${frappe.datetime.str_to_user(p.date)}</div>` : ""}
      <div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:2px 8px">
        <b style="min-width:0">${esc(p.client || "—")}</b> <b style="white-space:nowrap">${fmt(p.montant)}</b>
      </div>
      <span>${__("Ticket n° {0}", [esc(p.ticket || "—")])}</span> ·
      <a target="_blank" rel="noopener" href="/app/payment-entry/${encodeURIComponent(p.name)}">${esc(p.name)}</a>
    </div>`).join("");
}

function rcj_html_modes_cloture(e, fmt) {
  const ligne = (libelle, montant) => `<tr><td class="text-muted">${libelle}</td>
    <td class="text-muted" style="text-align:right">${fmt(montant)}</td></tr>`;
  if (e.total_cartes == null) {
    return `<tr><td class="text-muted">${__("Chèques du jour")} · ${__("Traites du jour")} · ${__("Autres modes")}</td>
      <td style="text-align:right" class="text-muted">${fmt(e.total_cheques)} · ${fmt(e.total_traites || 0)} · ${fmt(e.total_autres_modes)}</td></tr>`;
  }
  const cartes = e.cartes || [];
  const autres = Math.round(((e.total_autres_modes || 0) - e.total_cartes) * 1000) / 1000;
  const nombre = cartes.length === 1 ? __("1 ticket") : __("{0} tickets", [cartes.length]);
  const titre = `<b>${__("Cartes du jour")}</b> · ${nombre} · <b style="white-space:nowrap">${fmt(e.total_cartes)}</b>`;
  const detail = cartes.length
    ? `<details><summary style="cursor:pointer">${titre}</summary>${rcj_html_tickets(cartes, fmt, e.caisse === "Tous les employés")}</details>`
    : titre;
  return ligne(__("Chèques du jour"), e.total_cheques) + ligne(__("Traites du jour"), e.total_traites || 0)
    + `<tr><td colspan="2" class="rcj-cartes-jour" style="background:#f3f4ff;color:#2b2f77">${detail}</td></tr>`
    + ligne(__("Autres modes"), autres);
}

function rcj_cloture(rapport, opts) {
  const API = "customization_app.caisse_cloture";
  opts = opts || {};   // { rouvrir: <nom du brouillon> } : réouverture du comptage de l'employé
  // Sous-traitant : la clôture est datée du dernier jour affiché et couvre la période depuis sa dernière
  // remise (le serveur la calcule : e.debut) — il compte et remet chaque semaine (31/10/2026).
  const sous_traitant = !!frappe.boot.sous_traitant;
  const d1 = sous_traitant ? $("#rcj-d2").val() : $("#rcj-d1").val(), d2 = $("#rcj-d2").val();
  if (d1 !== d2) {
    frappe.msgprint(__("La clôture porte sur UNE journée : mettez « De » = « À »."));
    return;
  }
  if (rapport && rapport._caisses_choisies && rapport._caisses_choisies().length > 1) {
    frappe.msgprint(__("Plusieurs caisses sont affichées : choisissez-en UNE dans la liste « Caisse » pour la compter."));
    return;
  }
  const caisse = $("#rcj-employe").val() || "Tous les employés";
  const periode = (e) => (sous_traitant && e.debut && e.debut !== d1
    ? __("du {0} au {1}", [frappe.datetime.str_to_user(e.debut), frappe.datetime.str_to_user(d1)])
    : frappe.datetime.str_to_user(d1));

  frappe.call({
    method: API + ".etat", args: { caisse, date: d1 },
    freeze: true,
    callback: (r) => {
      const e = r.message || {};
      const reprise = (e.en_attente && opts.rouvrir === e.en_attente.name) ? e.en_attente : null;
      if (e.en_attente && !reprise) {
        const lien = `<a href="/app/cloture-caisse/${encodeURIComponent(e.en_attente.name)}">${e.en_attente.name}</a>`;
        const msg = frappe.msgprint({
          title: __("Caisse déjà comptée"),
          indicator: "orange",
          message: __("La caisse « {0} » du {1} est comptée ({2}, {3}) : elle attend la collecte du responsable.",
            [caisse, frappe.datetime.str_to_user(d1), lien, e.en_attente.statut])
            + (e.en_attente.rouvrable
              ? `<div style="margin-top:10px">${__("Tant qu'elle n'est pas collectée, vous pouvez la rouvrir et corriger votre comptage.")}</div>`
              : ""),
          primary_action: e.en_attente.rouvrable ? {
            label: __("↩ Rouvrir et modifier mon comptage"),
            action: () => { msg.hide(); rcj_cloture(rapport, { rouvrir: e.en_attente.name }); },
          } : undefined,
        });
        return;
      }
      if (e.deja_validee) {
        frappe.msgprint({
          title: __("Caisse déjà validée"),
          indicator: "green",
          message: __("La caisse « {0} » du {1} est validée : {2}{3}",
            [caisse, frappe.datetime.str_to_user(d1),
             `<a href="/app/cloture-caisse/${encodeURIComponent(e.deja_validee)}">${e.deja_validee}</a>`,
             e.pdf_url
               ? ` — <a href="${e.pdf_url}" target="_blank"><b>📄 ${__("Ouvrir le PDF")}</b></a>`
               : ""]),
        });
        return;
      }
      if (e.ordre) {
        // Compter dans l'ordre (25/11/2026) : sinon le fond de départ est faux.
        frappe.msgprint({ title: __("Compter dans l'ordre"), indicator: "red", message: frappe.utils.escape_html(e.ordre) });
        return;
      }
      const fmt = (v) => rcj_dt(v || 0);
      // Solde théorique négatif (une dépense dépasse les encaissements : saisie pour un collègue, le plus
      // souvent) : on ne pré-remplit jamais un montant négatif — la remise négative était refusée sans
      // explication et le comptage semblait impossible (Hedi, 09/11/2026). On part de 0 et on explique.
      const negatif = (e.solde_theorique || 0) < -0.0005;
      let remises_touche = !!reprise;
      // Le compte saisi, gardé ICI (26/11/2026, Hedi : caisse vide, « Saisissez les espèces réellement comptées » en
      // boucle). Depuis le comptage à l'aveugle la case se fige après la saisie, et Frappe rend `undefined` pour une
      // case en lecture seule qui vaut 0 (`this.value || undefined`) : un compte de 0 n'arrivait jamais.
      let compte_fige = null;
      const d = new frappe.ui.Dialog({
        title: reprise
          ? __("Rouvrir le comptage — {0} ({1}) — {2}", [caisse, periode(e), reprise.name])
          : __("Valider la caisse — {0} ({1})", [caisse, periode(e)]),
        fields: [
          { fieldtype: "HTML", fieldname: "controles" },
          { fieldtype: "HTML", fieldname: "etat" },
          {
            fieldtype: "Currency", fieldname: "comptees",
            label: __("Espèces comptées (physique)"),
            description: e.tiroir
              ? __("Tout votre tiroir : votre caisse ET l'argent collecté pas encore versé, billets et pièces.")
              : __("Tout l'argent de votre caisse : billets et pièces, fond de la veille compris."),
            // COMPTAGE À L'AVEUGLE (24/11/2026) : la case n'est plus pré-remplie avec le montant attendu — Jamel et
            // Sadok « comptaient » au millime le théorique. Le montant attendu et l'écart s'affichent une fois le
            // compte saisi, et la case se fige.
            default: reprise ? reprise.especes_comptees : null,
            onchange: () => {
              const saisi = d.get_value("comptees");
              if (saisi !== null && saisi !== undefined && saisi !== "") {
                compte_fige = flt(saisi);
                d.fields_dict.etat.$wrapper.find(".rcj-etat-voile").hide();
                d.fields_dict.etat.$wrapper.find(".rcj-etat-cache").show();
                if (!reprise) d.set_df_property("comptees", "read_only", 1);
                if (d.fields_dict.remises && !remises_touche) d.set_value("remises", Math.max(0, saisi || 0));
              }
              const ecart = (d.get_value("comptees") || 0) - e.solde_theorique;
              d.fields_dict.etat.$wrapper.find(".rcj-clo-ecart")
                .text(fmt(ecart))
                .css("color", Math.abs(ecart) < 0.005 ? "#1d6f42" : "#c0392b");
            },
          },
          ...(e.mode_validation === "double" ? [
            { fieldtype: "Section Break", fieldname: "sb_remise", label: __("Remise au responsable de collecte") },
            {
              fieldtype: "Currency", fieldname: "remises", label: __("Espèces remises au responsable"),
              default: reprise ? reprise.especes_remises : null, reqd: 1,
              description: __("Ce que vous donnez ce soir. Le reste est votre fond de caisse pour demain."),
              onchange: () => {
                if (document.activeElement && $(document.activeElement).closest('[data-fieldname="remises"]').length) remises_touche = true;
                const fond = (d.get_value("comptees") || 0) - (d.get_value("remises") || 0);
                d.fields_dict.etat.$wrapper.find(".rcj-clo-fond").text(fmt(fond))
                  .css("color", fond < -0.0005 ? "#c0392b" : "#333");
              },
            },
            { fieldtype: "Column Break", fieldname: "cb_remise" },
            // Chèques et traites (25/11/2026) : le MONTANT de chaque pièce, « 455+955 » — le nombre et la somme
            // s'affichent dessous ; le serveur relit la même saisie (caisse_cloture.lire_montants).
            { fieldtype: "Data", fieldname: "cheques", label: __("Chèques remis — montant de chacun"),
              default: reprise ? (reprise.detail_cheques_remis || "") : "",
              description: __("Un montant par chèque, séparés par + (ex. 455+955). Vide si aucun.") },
            { fieldtype: "HTML", fieldname: "cheques_apercu" },
            { fieldtype: "Data", fieldname: "traites", label: __("Traites remises — montant de chacune"),
              default: reprise ? (reprise.detail_traites_remis || "") : "",
              description: __("Une traite par montant, séparés par + . Vide si aucune.") },
            { fieldtype: "HTML", fieldname: "traites_apercu" },
            { fieldtype: "Section Break", fieldname: "sb_photo" },
            { fieldtype: "HTML", fieldname: "photo",
              options: `<label style="font-weight:600">📷 ${__("Photo de la remise")}${e.photo_obligatoire ? " *" : ` <span class="text-muted">(${__("facultative")})</span>`}</label>
                        <input type="file" accept="image/*" capture="environment" class="form-control input-sm rcj-photo-remise">
                        <div class="rcj-photo-remise-nom text-muted" style="font-size:11px;margin-top:2px"></div>` },
          ] : (e.pieces_a_pointer ? [
            // POINTAGE DES PIÈCES en validation seule (27/11/2026) : le collecteur principal déclare les chèques et
            // traites qu'il a EN MAIN ; la direction, ceux qu'elle a encaissés dans la journée.
            { fieldtype: "Section Break", fieldname: "sb_pieces",
              label: e.pieces_a_pointer.source === "main" ? __("Chèques et traites que vous avez en main") : __("Chèques et traites encaissés aujourd'hui") },
            { fieldtype: "Data", fieldname: "cheques", label: __("Chèques — montant de chacun"),
              description: e.pieces_a_pointer.source === "main"
                ? __("Tous les chèques pas encore déposés en banque, un montant par chèque, séparés par + (ex. 3000+562+654). Vide si aucun. Ce qui est attendu vous est dit après la validation.")
                : __("Un montant par chèque, séparés par + (ex. 455+955). Vide si aucun.") },
            { fieldtype: "HTML", fieldname: "cheques_apercu" },
            { fieldtype: "Column Break", fieldname: "cb_pieces" },
            { fieldtype: "Data", fieldname: "traites", label: __("Traites — montant de chacune"),
              description: e.pieces_a_pointer.source === "main"
                ? __("Toutes les traites pas encore déposées, un montant par traite, séparés par + . Vide si aucune.")
                : __("Un montant par traite, séparés par + . Vide si aucune.") },
            { fieldtype: "HTML", fieldname: "traites_apercu" },
            { fieldtype: "Section Break", fieldname: "sb_note" },
          ] : [])),
          { fieldtype: "Small Text", fieldname: "note", label: __("Note"), default: reprise ? reprise.note : "" },
        ],
        primary_action_label: reprise ? __("Enregistrer mon nouveau comptage")
          : (e.mode_validation === "double" ? __("Compter et remettre") : __("Valider et figer")),
        primary_action(v) {
          // Un BL en brouillon bloque ; chaque autre point exige sa justification.
          if ((e.controles || []).some((c) => c.bloquant)) {
            // Machine reprise chez un client et pas encore réceptionnée au magasin (23/11/2026) : la caisse attend.
            frappe.msgprint((e.controles || []).some((c) => c.bloquant && c.machine)
              ? __("Réceptionnez d'abord au magasin la ou les machines reprises, signalées en rouge (post-it et photo), puis revenez compter votre caisse.")
              : __("Validez d'abord le(s) bon(s) de livraison signalés en rouge."));
            return;
          }
          // Chaque point : un motif de SA liste + un commentaire d'au moins 10 caractères (05/10/2026).
          // Erreurs affichées DANS le dialogue : un msgprint par-dessus vide les montants saisis à sa fermeture.
          const justifications = {};
          let premier = null;
          d.fields_dict.controles.$wrapper.find(".rcj-just-bloc").each(function () {
            const motif = $(this).find("select.rcj-just-motif").val() || "";
            const commentaire = ($(this).find("input.rcj-just").val() || "").replace(/\s+/g, " ").trim();
            const erreur = !motif ? __("Choisissez un motif.")
              : commentaire.length < RCJ_COMMENTAIRE_MIN && !RCJ_MOTIFS_SANS_COMMENTAIRE.includes(motif)
                ? __("Commentaire trop court ({0} caractères minimum).", [RCJ_COMMENTAIRE_MIN]) : "";
            $(this).find(".rcj-just-err").text(erreur).toggle(!!erreur);
            $(this).css("border-color", erreur ? "#c0392b" : "#e6d9a8");
            if (erreur && !premier) premier = this;
            justifications[$(this).attr("data-cle")] = { motif, commentaire };
          });
          if (premier) {
            // Frappe vide un montant à 0 au clic refusé (« Espèces remises » manquante au clic suivant) : on le remet.
            setTimeout(() => ["comptees", "remises", "cheques", "traites"].forEach((f) => {
              if (d.fields_dict[f] && v[f] !== undefined && d.get_value(f) !== v[f]) d.set_value(f, v[f]);
            }), 0);
            premier.scrollIntoView({ block: "center" });
            frappe.show_alert({ message: __("Justifiez chaque point : un motif et un commentaire."), indicator: "orange" });
            return;
          }
          const double = e.mode_validation === "double";
          // Case figée à 0 : Frappe ne la rend pas (cf. compte_fige) — on reprend le compte saisi.
          if ((v.comptees === undefined || v.comptees === null || v.comptees === "") && compte_fige !== null) v.comptees = compte_fige;
          if (double && (v.remises === undefined || v.remises === null || v.remises === "") && compte_fige === 0) v.remises = 0;
          if (v.comptees === undefined || v.comptees === null || v.comptees === "") {
            frappe.msgprint(__("Saisissez les espèces réellement comptées (0 si la caisse est vide).")); return;
          }
          if (double) {
            if ((v.remises || 0) < 0 || (v.remises || 0) - (v.comptees || 0) > 0.0005) {
              frappe.msgprint(__("Les espèces remises ne peuvent pas dépasser les espèces comptées.")); return;
            }
            if (e.photo_obligatoire && !photo.data) {
              frappe.msgprint(__("La photo de la remise est obligatoire.")); return;
            }
            for (const [champ, nom] of [["cheques", __("Chèques")], ["traites", __("Traites")]]) {
              const lu = rcj_lire_montants(v[champ]);
              if (lu.erreur !== null) {
                frappe.msgprint(__("{0} : « {1} » n'est pas un montant. Un montant par pièce, séparés par + (ex. 455+955).", [nom, frappe.utils.escape_html(lu.erreur)]));
                return;
              }
            }
          }
          if (e.pour_autrui) {
            if ((v.note || "").replace(/\s+/g, " ").trim().length < (e.commentaire_min || RCJ_COMMENTAIRE_MIN)) {
              frappe.msgprint(__("Vous comptez la caisse de {0} à sa place : écrivez pourquoi dans la note.", [e.pour_autrui])); return;
            }
          }
          if (window.flotte_position_capturer) window.flotte_position_capturer("caisse", null, null);
          frappe.call({
            method: API + ".valider",
            args: { caisse, date: d1, especes_comptees: v.comptees, note: v.note,
                    justifications: JSON.stringify(justifications),
                    especes_remises: double ? v.remises : null,
                    cheques_montants: v.cheques || "",
                    traites_montants: v.traites || "",
                    photo: photo.data, photo_nom: photo.nom,
                    rouvrir: reprise ? reprise.name : null },
            freeze: true, freeze_message: double ? __("Enregistrement du comptage…") : __("Clôture et génération du PDF…"),
            callback: (rr) => {
              d.hide();
              const lien = `<a href="/app/cloture-caisse/${encodeURIComponent(rr.message.name)}">${rr.message.name}</a>`;
              frappe.msgprint(rr.message.rouverte
                ? __("Comptage modifié : {0} — le responsable est prévenu et recollectera sur ces nouveaux chiffres.", [lien])
                : rr.message.mode === "double"
                  ? __("Comptage enregistré : {0} — remettez la caisse au responsable, qui confirmera la réception.", [lien])
                  : __("Caisse validée : {0} — le PDF instantané est attaché.", [lien]));
              if (rr.message.pointage) {
                frappe.msgprint({ title: __("Chèques et traites : à vérifier"), indicator: "orange",
                  message: __("Ce que vous avez déclaré ne correspond pas à ce qui est attendu : {0}. C'est noté sur le comptage ; vérifiez les pièces.", [frappe.utils.escape_html(rr.message.pointage)]) });
              }
              if (rapport && rapport._fetch) rapport._fetch();
              // Le rappel « caisses non comptées » suit tout de suite : la pastille rouge affiche les jours qui restent
              // (ou disparaît), sans attendre un changement d'écran.
              if (window.caisse_rappel_actualiser) window.caisse_rappel_actualiser();
            },
          });
        },
      });
      const pts = e.controles || [];
      if (pts.length) {
        const lignes = pts.map((c) => c.bloquant && c.machine
          ? `<div style="border:1px solid #e0b4b4;background:#fdecea;border-radius:6px;
                padding:8px 10px;margin-bottom:6px">
               <b style="color:#a93226">⛔ ${frappe.utils.escape_html(c.libelle)}</b>
               <div style="font-size:12px;color:#7b241c;margin:4px 0 6px">${__("Déposez la machine au magasin, collez le post-it et photographiez-la : la caisse se compte ensuite.")}</div>
               <a class="btn btn-xs btn-danger" target="_blank"
                  href="/app/reparation-osmoseurs?dossier=${encodeURIComponent(c.machine)}">📷 ${__("Réceptionner la machine")}</a>
             </div>`
          : c.bloquant
          ? `<div style="border:1px solid #e0b4b4;background:#fdecea;border-radius:6px;
                padding:8px 10px;margin-bottom:6px">
               <b style="color:#a93226">⛔ ${frappe.utils.escape_html(c.libelle)}</b>
               <button class="btn btn-xs btn-danger rcj-valider-bl" style="margin-left:8px"
                       data-bl="${frappe.utils.escape_html(c.bl)}">${__("Valider le BL")}</button>
             </div>`
          : rcj_html_point_a_justifier(c, (reprise && reprise.justifications_precedentes || {})[c.libelle])).join("");
        d.fields_dict.controles.$wrapper.html(
          `<div style="margin-bottom:6px;font-weight:700">${__("Points de contrôle")}</div>${lignes}`);
        d.fields_dict.controles.$wrapper.on("click", ".rcj-just-bloc a[href^='/app/']", rcj_ouvrir_lien_point);
        d.fields_dict.controles.$wrapper.find(".rcj-valider-bl").on("click", function () {
          const bl = $(this).attr("data-bl");
          frappe.call({
            method: API + ".valider_bl", args: { bl },
            freeze: true, freeze_message: __("Validation du BL…"),
            callback: () => {
              frappe.show_alert({ message: __("BL {0} validé.", [bl]), indicator: "green" });
              d.hide();
              rcj_cloture(rapport);   // recharger l'état et les contrôles
            },
          });
        });
      }
      // Comptée à la place du titulaire (24/11/2026) : motif écrit et photo des espèces obligatoires, il est prévenu.
      const autrui = e.pour_autrui ? `
        <div class="alert alert-danger" style="font-size:12.5px;padding:8px 10px;margin-bottom:8px">
          <b>${__("Vous comptez la caisse de {0} à sa place.", [frappe.utils.escape_html(e.pour_autrui)])}</b>
          ${__("Écrivez pourquoi dans la note (absent, parti…) : {0} sera prévenu(e) et pourra contester tant que la caisse n'est pas collectée.", [frappe.utils.escape_html(e.pour_autrui)])}
        </div>` : "";
      const voile = reprise ? "" : `
        <div class="rcj-etat-voile" style="border:1px dashed #9aa5b1;background:#f7f9fb;border-radius:6px;padding:10px 12px;margin-bottom:8px;font-size:13px">
          🔒 <b>${__("Comptage à l'aveugle")}</b> — ${e.tiroir
            ? __("comptez TOUT votre tiroir : votre caisse ET l'argent collecté pas encore versé au coffre ou en banque. Saisissez d'abord un versement qui ne serait pas encore enregistré. Le montant attendu et l'écart s'affichent ensuite ; le montant compté ne se modifie plus.")
            : __("comptez les billets et les pièces, puis saisissez le montant ci-dessous. Le montant attendu et l'écart s'affichent ensuite ; le montant compté ne se modifie plus.")}
        </div>`;
      // TIROIR UNIQUE (27/11/2026) : le collecteur principal n'a qu'un tiroir. L'attendu part de son dernier comptage
      // (ou du compte « Espèces » la première fois), plus les collectes, moins les versements au coffre.
      const tir = e.tiroir;
      const lignes_tiroir = !tir ? "" : (tir.mode === "chaine" && tir.base && tir.depuis ? `
          <tr><td>${__("Dernier comptage du tiroir")}
              <div class="text-muted" style="font-size:11px">${frappe.utils.escape_html((tir.base.par || "") + " · " + frappe.datetime.str_to_user(String(tir.base.quand || "").slice(0, 16)))}</div></td>
              <td style="text-align:right;font-weight:700">${fmt(tir.base.compte)}</td></tr>
          <tr><td>${__("Collecté depuis")}</td><td style="text-align:right">+ ${fmt(tir.depuis.collecte)}</td></tr>
          <tr><td>${__("Versé au coffre ou en banque depuis")}</td><td style="text-align:right">− ${fmt(tir.depuis.sorties)}</td></tr>
          <tr><td>${__("Mes encaissements, mes dépenses, autres mouvements")}</td>
              <td style="text-align:right">${tir.depuis.autres < 0 ? "−" : "+"} ${fmt(Math.abs(tir.depuis.autres))}</td></tr>` : `
          <tr><td>${__("Compte « Espèces » (toutes les caisses)")}</td><td style="text-align:right;font-weight:700">${fmt(tir.compte_especes)}</td></tr>
          <tr><td>${__("Chez les autres employés")}</td><td style="text-align:right">− ${fmt(tir.autres)}</td></tr>
          <tr><td colspan="2" class="text-muted" style="font-size:11px">${__("Premier comptage du tiroir en entier : il est comparé au compte. Les suivants partiront de ce que vous aurez compté.")}</td></tr>`);
      d.fields_dict.etat.$wrapper.html(autrui + voile + `<div class="rcj-etat-cache"${reprise ? "" : ' style="display:none"'}>` + `${negatif ? `
        <div class="alert alert-warning" style="font-size:12.5px;padding:8px 10px;margin-bottom:8px">
          <b>${__("Solde théorique négatif ({0})", [fmt(e.solde_theorique)])}</b> — ${e.tiroir
          ? __("d'après les écritures, il est sorti du tiroir plus qu'il ne contenait : un versement dépasse ce qui avait été compté.")
          : __("une dépense dépasse les encaissements de cette caisse : le plus souvent, une dépense payée par un collègue a été saisie ici.")} ${
          __("Comptez ce qu'il y a réellement dans la caisse (0 si rien) : l'écart sera positif, expliquez-le dans la note.")}
        </div>` : ""}
        <table class="table table-bordered" style="font-size:12.5px">
          ${tir ? lignes_tiroir : `<tr><td>${__("Solde d'ouverture (avant)")}</td>
              <td style="text-align:right;font-weight:700">${fmt(e.solde_ouverture)}</td></tr>
          <tr><td>${sous_traitant && e.debut !== d1 ? __("Encaissements espèces de la période") : __("Encaissements espèces du jour")}</td>
              <td style="text-align:right">+ ${fmt(e.encaissements_especes)}</td></tr>${rcj_html_repris(e.repris, fmt)}
          ${(e.apports_especes || 0) > 0.0005 ? `<tr><td>${__("Apports en espèces")}
              <div class="text-muted" style="font-size:11px">${(e.apports || []).map((x) => frappe.utils.escape_html(x.name + " · " + (x.depuis || ""))).join(" ; ")}</div></td>
              <td style="text-align:right">+ ${fmt(e.apports_especes)}</td></tr>` : ""}
          <tr><td>${sous_traitant && e.debut !== d1 ? __("Dépenses espèces de la période") : __("Dépenses espèces du jour")}</td>
              <td style="text-align:right">− ${fmt(e.depenses_especes)}</td></tr>`}
          <tr><td><b>${tir ? __("Attendu dans le tiroir") : __("Solde théorique (après)")}</b></td>
              <td style="text-align:right;font-weight:800">${fmt(e.solde_theorique)}</td></tr>
          <tr><td>${__("Écart (compté − théorique)")}</td>
              <td style="text-align:right;font-weight:700" ><span class="rcj-clo-ecart"
                  style="color:${negatif ? "#c0392b" : "#1d6f42"}">${fmt(negatif ? -e.solde_theorique : 0)}</span></td></tr>
          ${e.mode_validation === "double" ? `
          <tr><td>${__("Fond de caisse conservé (compté − remis)")}</td>
              <td style="text-align:right;font-weight:700"><span class="rcj-clo-fond">${fmt(0)}</span></td></tr>` : ""}
          ${e.mode_validation === "double" ? rcj_html_pieces_attendues(e.pieces_attendues, fmt) : ""}
          ${rcj_html_modes_cloture(e, fmt)}
        </table>${e.date_depart && d1 >= e.date_depart && e.solde_ouverture === 0
          ? `<div class="text-muted" style="font-size:11px;margin:-4px 0 8px">${__("Caisses remises à zéro depuis le {0} (Config Caisse).",
              [frappe.datetime.str_to_user(e.date_depart)])}</div>` : ""}${rcj_html_rapprochement(e.rapprochement, fmt)}` + "</div>");
      const photo = { data: null, nom: null };
      if (e.mode_validation === "double") {
        d.fields_dict.photo.$wrapper.find("input[type=file]").on("change", function () {
          const f = this.files && this.files[0];
          if (!f) { photo.data = null; photo.nom = null; return; }
          const lecteur = new FileReader();
          lecteur.onload = () => {
            photo.data = lecteur.result; photo.nom = f.name;
            d.fields_dict.photo.$wrapper.find(".rcj-photo-remise-nom").text(f.name);
          };
          lecteur.readAsDataURL(f);
        });
      }
      d.show();
      if (e.mode_validation === "double") {
        // Le fond conservé part de « tout remis » (0) : l'employé ajuste s'il garde de la monnaie.
        d.fields_dict.etat.$wrapper.find(".rcj-clo-fond").text(fmt(0));
      }
      if (d.fields_dict.cheques) {
        // « 455+955 » → « 2 chèques · 1 410,000 DT », à chaque touche (remise d'un employé, ou pointage en validation seule).
        [["cheques", "chèque(s)"], ["traites", "traite(s)"]].forEach(([champ, unite]) => {
          const maj = () => d.fields_dict[champ + "_apercu"].$wrapper.html(rcj_apercu_pieces(d.get_value(champ), __(unite), fmt));
          d.fields_dict[champ].$input.on("input change", maj);
          maj();
        });
      }
    },
  });
}


// ── Chèques et traites : un montant par pièce (25/11/2026) ───────────────────
// « 455+955 », « 455,500 + 955 » : la virgule est la décimale ; « + », « ; » et les retours à la ligne séparent les
// pièces. Même lecture que le serveur (caisse_cloture.lire_montants). -> {montants, total, erreur (morceau fautif)}.
function rcj_lire_montants(texte) {
  const t = String(texte || "").trim();
  if (!t) return { montants: [], total: 0, erreur: null };
  const montants = [];
  for (const brut of t.split(/[+;\n]/)) {
    let m = brut.trim().replace(/[\s\u202f\u00a0]/g, "");
    if (!m) continue;
    if ((m.match(/,/g) || []).length === 1 && !m.includes(".")) m = m.replace(",", ".");
    if (!/^\d+(\.\d+)?$/.test(m) || !(Number(m) > 0)) return { montants, total: 0, erreur: brut.trim() };
    montants.push(Math.round(Number(m) * 1000) / 1000);
  }
  return { montants, total: Math.round(montants.reduce((a, b) => a + b, 0) * 1000) / 1000, erreur: null };
}

function rcj_apercu_pieces(texte, unite, fmt) {
  const lu = rcj_lire_montants(texte);
  if (lu.erreur !== null) {
    return `<div style="color:#c0392b;font-size:12px;margin:-6px 0 8px">⚠ « ${frappe.utils.escape_html(lu.erreur)} » ${__("n'est pas un montant")}</div>`;
  }
  if (!lu.montants.length) return "";
  return `<div style="font-size:12.5px;margin:-6px 0 8px"><b>${lu.montants.length} ${unite}</b> · ${__("total")} <b>${fmt(lu.total)}</b></div>`;
}

// Ce que la caisse doit remettre en chèques / traites d'après ses encaissements (montré avec le montant attendu des
// espèces, donc APRÈS le comptage).
function rcj_html_pieces_attendues(pa, fmt) {
  if (!pa) return "";
  const ligne = (lib, x) => (x && x.nb ? `<tr><td>${lib}</td><td style="text-align:right">${x.nb} · ${fmt(x.total)}</td></tr>` : "");
  return ligne(__("Chèques encaissés, à remettre"), pa["Chèque"]) + ligne(__("Traites encaissées, à remettre"), pa["Traite"]);
}

// Les paiements REPRIS dans ce comptage : saisis après le comptage de leur jour (caisse_paiements.orphelins).
function rcj_html_repris(repris, fmt) {
  if (!(repris || []).length) return "";
  const esc = frappe.utils.escape_html;
  return `<tr><td colspan="2" style="font-size:12px;background:#fff8e1">↪ ${__("Dont repris : saisis après le comptage de leur jour, ils comptent ici")} :
    ${repris.map((p) => `<div>${esc(p.name)} — ${esc(p.client || "")} — <b>${fmt(p.montant)}</b> ${esc(p.mode)}${
      p.saisi_le ? ` (${__("saisi le {0}", [frappe.datetime.str_to_user(p.saisi_le)])}${p.saisi_par ? " " + __("par {0}", [esc(p.saisi_par)]) : ""})` : ""}</div>`).join("")}</td></tr>`;
}


// ── Double validation : collecte (responsable / délégué) ─────────────────────
// Chaque clôture « À collecter » : montant déclaré par l'employé, ce que le
// responsable a reçu ; identique -> validée (deux signatures) ; différent ->
// « Écart de remise » renvoyé à l'employé ; après un tour, le responsable tranche.
function rcj_html_echanges(txt) {
  return txt ? `<pre style="font-size:11px;margin:4px 0 0;white-space:pre-wrap;background:#fafafa;border:1px solid #eee;padding:4px 6px">${
    frappe.utils.escape_html(txt)}</pre>` : "";
}

function rcj_repondre_ecart(name, accepter, on_done) {
  const d = new frappe.ui.Dialog({
    title: accepter ? __("Accepter le chiffre du responsable") : __("Maintenir mon comptage"),
    fields: [{ fieldtype: "Small Text", fieldname: "commentaire", label: __("Commentaire"),
               reqd: accepter ? 0 : 1 }],
    primary_action_label: accepter ? __("Accepter") : __("Maintenir"),
    primary_action(v) {
      frappe.call({
        method: "customization_app.caisse_collecte.repondre_ecart",
        args: { name, accepter: accepter ? 1 : 0, commentaire: v.commentaire },
        freeze: true,
        callback: (r) => {
          d.hide();
          frappe.show_alert({ message: `${name} : ${r.message.statut}`, indicator: accepter ? "green" : "orange" });
          if (on_done) on_done();
        },
      });
    },
  });
  d.show();
}

function rcj_collecte(rapport) {
  const API = "customization_app.caisse_collecte";
  const esc = frappe.utils.escape_html;
  const date = $("#rcj-d2").val() || frappe.datetime.get_today();
  frappe.call({
    method: API + ".a_collecter", args: { date }, freeze: true,
    callback: (r) => {
      const m = r.message || {};
      const d = new frappe.ui.Dialog({
        title: __("Collecte des caisses — {0}", [frappe.datetime.str_to_user(date)]),
        size: "large",
        fields: [{ fieldtype: "HTML", fieldname: "corps" }],
      });
      // Revue des dépenses (24/11/2026) : {clôture: {pièce: {verdict, commentaire}}}, gardée entre deux rafraîchissements.
      const revues = {};
      const init_revues = () => (m.clotures || []).forEach((c) => {
        if (revues[c.name]) return;
        revues[c.name] = {};
        Object.keys(c.revue || {}).forEach((k) => {
          revues[c.name][k] = { verdict: c.revue[k].verdict, commentaire: c.revue[k].commentaire || "" };
        });
      });
      // Avant de recevoir l'argent : chaque dépense vue ou contestée (avec un commentaire). null = pas prête.
      const revue_prete = (c) => {
        const rv = revues[c.name] || {};
        const deps = c.depenses || [];
        const manquantes = deps.filter((l) => !rv[l.name] || !["vu", "conteste"].includes(rv[l.name].verdict));
        if (manquantes.length) {
          frappe.msgprint(__("Passez en revue chaque dépense de la caisse avant de recevoir l'argent : {0} restante(s).", [manquantes.length]));
          return null;
        }
        if (deps.some((l) => rv[l.name].verdict === "conteste" && (rv[l.name].commentaire || "").replace(/\s+/g, " ").trim().length < 10)) {
          frappe.msgprint(__("Expliquez chaque dépense contestée (10 caractères minimum)."));
          return null;
        }
        return JSON.stringify(rv);
      };
      // Une CARTE par caisse : ce que l'employé déclare en gros, puis un seul geste quand c'est
      // conforme (« ✅ Reçu conforme ») ; « ✏️ Autre montant » ouvre la saisie du reçu.
      const carte = (c) => {
        const contestee = c.statut === "Écart de remise";
        const justifs_contestees = c.statut === "Justification contestée";
        const maintenue = !contestee && !justifs_contestees && c.tours_ecart > 0;
        const entete = `
          <div class="rcj-cc-tete">
            <div>
              <div class="rcj-cc-nom">${esc(c.caisse)}</div>
              <div class="rcj-cc-sous">${__("comptée par")} <b>${esc(c.valide_par_nom || c.valide_par)}</b> · ${esc(c.compte_le)} ·
                <a href="/app/cloture-caisse/${encodeURIComponent(c.name)}" target="_blank">${esc(c.name)}</a></div>
            </div>
            ${contestee ? `<span class="rcj-cc-badge rcj-cc-badge-rouge">⚠️ ${__("écart signalé")}</span>`
              : justifs_contestees ? `<span class="rcj-cc-badge rcj-cc-badge-rouge">📋 ${__("justifications contestées")}</span>`
              : maintenue ? `<span class="rcj-cc-badge rcj-cc-badge-orange">✋ ${__("comptage maintenu")}</span>`
              : `<span class="rcj-cc-badge">⏳ ${__("à recevoir")}</span>`}
          </div>`;
        const declare = `
          <div class="rcj-cc-declare">
            <div class="rcj-cc-montant">${rcj_dt(c.especes_remises)}</div>
            <div class="rcj-cc-detail">${__("espèces à recevoir")} · ${c.nb_cheques_remis} ${__("chèque(s)")}${
              c.montant_cheques_remis ? ` (${esc(c.detail_cheques_remis)} = ${rcj_dt(c.montant_cheques_remis)})` : ""} · ${c.nb_traites_remis} ${__("traite(s)")}${
              c.montant_traites_remis ? ` (${esc(c.detail_traites_remis)} = ${rcj_dt(c.montant_traites_remis)})` : ""}</div>
            ${c.pointage_pieces ? `<div class="rcj-cc-detail" style="color:#b45309;font-weight:600">⚠️ ${__("Chèques et traites : ce qu'il déclare ne correspond pas à ce qu'il a encaissé — {0}", [esc(c.pointage_pieces)])}</div>` : ""}
            <div class="rcj-cc-detail text-muted">${__("comptées")} ${rcj_dt(c.especes_comptees)} · ${__("fond conservé")} ${rcj_dt(c.fond_conserve)} · ${__("écart caisse")} ${rcj_dt(c.ecart)}${
              c.note ? ` · <i>${esc(c.note)}</i>` : ""}</div>
            ${c.photo_remise ? `<a href="${c.photo_remise}" target="_blank"><img class="rcj-cc-photo" src="${c.photo_remise}" alt="photo"></a>` : ""}
          </div>`;
        let actions = "";
        if (contestee) {
          actions = `<div class="rcj-cc-attente">⚠️ ${__("Vous avez reçu")} <b>${rcj_dt(c.especes_recues)}</b> ${__("au lieu de")} <b>${rcj_dt(c.especes_remises)}</b> — ${__("en attente de la réponse de")} ${esc(c.valide_par)}.</div>`;
        } else if (justifs_contestees) {
          actions = `<div class="rcj-cc-attente">📋 ${__("Justifications contestées : en attente de")} ${esc(c.valide_par)}. ${
              __("Vous pouvez aussi collecter : les justifications sont alors acceptées en l'état.")}</div>
            <div class="rcj-cc-actions">
              <button class="btn btn-success rcj-cc-ok" data-name="${esc(c.name)}">✅ ${__("Reçu conforme quand même")} — ${rcj_dt(c.especes_remises)}</button>
            </div>`;
        } else if (c.validation_directe) {
          actions = `
            <div class="rcj-cc-attente">${__("Vous avez compté cette caisse vous-même : validation directe, sans seconde signature.")}</div>
            <div class="rcj-cc-actions">
              <button class="btn btn-success btn-lg rcj-cc-ok" data-name="${esc(c.name)}">✅ ${__("Valider directement")} — ${rcj_dt(c.especes_remises)}</button>
            </div>`;
        } else if (c.auto_passation) {
          actions = `
            <div class="rcj-cc-attente">${__("Votre propre caisse, en l'absence du titulaire : elle entre telle quelle dans votre passation.")}</div>
            <button class="btn btn-success rcj-cc-ok" data-name="${esc(c.name)}">🤝 ${__("Verser dans ma passation")}</button>`;
        } else {
          actions = `
            <div class="rcj-cc-actions">
              <button class="btn btn-success btn-lg rcj-cc-ok" data-name="${esc(c.name)}">✅ ${__("Reçu conforme")} — ${rcj_dt(c.especes_remises)}</button>
              <button class="btn btn-default rcj-cc-autre" data-name="${esc(c.name)}">✏️ ${__("J'ai reçu un autre montant")}</button>
              ${(c.controles || []).length ? `<button class="btn btn-default rcj-cc-contester" data-name="${esc(c.name)}">📋 ${__("Contester les justifications")}</button>` : ""}
            </div>
            <div class="rcj-cc-saisie" style="display:none">
              <label>${__("Espèces reçues")}</label>
              <input type="number" step="0.001" min="0" inputmode="decimal" class="form-control rcj-col-especes" value="${c.especes_recues !== null && c.especes_recues !== undefined ? c.especes_recues : c.especes_remises}">
              <div class="rcj-cc-deux">
                ${c.detail_cheques_remis
                  ? `<div><label>${__("Chèques reçus — montants")}</label><input type="text" class="form-control rcj-col-cheques-mt" value="${esc(c.detail_cheques_remis)}" placeholder="455+955"></div>`
                  : `<div><label>${__("Chèques reçus")}</label><input type="number" step="1" min="0" inputmode="numeric" class="form-control rcj-col-cheques" value="${c.nb_cheques_remis}"></div>`}
                ${c.detail_traites_remis
                  ? `<div><label>${__("Traites reçues — montants")}</label><input type="text" class="form-control rcj-col-traites-mt" value="${esc(c.detail_traites_remis)}" placeholder="455+955"></div>`
                  : `<div><label>${__("Traites reçues")}</label><input type="number" step="1" min="0" inputmode="numeric" class="form-control rcj-col-traites" value="${c.nb_traites_remis}"></div>`}
              </div>
              <label>${__("Commentaire pour l'employé")}</label>
              <input type="text" class="form-control rcj-col-comm" placeholder="${__("ex. : il manque 50 DT, enveloppe ouverte…")}">
              <div class="rcj-cc-actions">
                <button class="btn btn-warning rcj-cc-ecart" data-name="${esc(c.name)}">⚠️ ${__("Signaler l'écart à l'employé")}</button>
                ${c.forcable ? `<button class="btn btn-danger rcj-cc-forcer" data-name="${esc(c.name)}">⚖️ ${__("Trancher : retenir mon chiffre")}</button>` : ""}
              </div>
            </div>`;
        }
        return `<div class="rcj-cc-carte${contestee || justifs_contestees ? " rcj-cc-contestee" : ""}" data-name="${esc(c.name)}">
            ${entete}${declare}${rcj_html_revue_depenses(c, revues[c.name])}${rcj_html_controles_justifies(c.controles)}${rcj_html_echanges(c.echanges)}${actions}</div>`;
      };
      const rendre = () => {
        init_revues();
        const cartes = (m.clotures || []).map(carte).join("");
        // Depuis la date de départ, toute caisse qui a eu la moindre action (dette comprise) sans
        // comptage ; les jours passés en rouge, aujourd'hui en attente.
        const manquantes = (m.non_comptees || []).map((n) =>
          `<div class="rcj-cc-manque${n.aujourdhui ? "" : " rcj-cc-manque-retard"}">${n.aujourdhui ? "⏳" : "❌"} <b>${esc(n.caisse)}</b>
             · ${n.aujourdhui ? __("aujourd'hui") : esc(frappe.datetime.str_to_user(n.date))} : ${esc(n.resume)}${
               n.depart ? ` <span class="text-muted">(${__("départ le {0}", [esc(frappe.datetime.str_to_user(n.depart))])})</span>` : ""}
             <button class="btn btn-xs btn-default rcj-cc-compter" data-caisse="${esc(n.caisse)}" data-date="${esc(n.date)}" style="margin-left:6px">📝 ${__("Compter cette caisse")}</button></div>`).join("");
        d.fields_dict.corps.$wrapper.html(`
          ${m.par_delegation ? `<div class="rcj-cc-info">🤝 ${__("Vous collectez par délégation : chaque caisse confirmée entre dans votre passation, à remettre au responsable.")}</div>` : ""}
          ${cartes || `<div class="rcj-cc-vide">✅ ${__("Aucune caisse en attente de collecte.")}</div>`}
          ${manquantes ? `<div class="rcj-cc-titre">${__("Pas encore comptées depuis la date de départ")}${
            m.date_depart ? " " + __("du {0}", [frappe.datetime.str_to_user(m.date_depart)]) : ""}${
            Object.keys(m.departs || {}).length ? " — " + Object.keys(m.departs).map((k) => `${esc(k)} : ${esc(frappe.datetime.str_to_user(m.departs[k]))}`).join(", ") : ""}</div>${manquantes}` : ""}
          <div style="margin-top:10px"><a href="#" class="rcj-cc-etat">📊 ${__("État de toutes les caisses, jour par jour")}</a>
            · <a href="/app/argent-liquide">💵 ${__("Où est l'argent liquide")}</a></div>`);
        const $w = d.fields_dict.corps.$wrapper;
        // Compter à la place d'un employé absent : la page bascule sur sa caisse et ouvre le
        // comptage ; le responsable validera ensuite directement depuis cette collecte.
        $w.find(".rcj-cc-compter").on("click", function () {
          d.hide();
          rcj_aller_caisse(rapport, $(this).attr("data-caisse"), $(this).attr("data-date") || date, () => rcj_cloture(rapport));
        });
        $w.find(".rcj-cc-etat").on("click", (e) => { e.preventDefault(); d.hide(); rcj_etat_caisses(rapport); });
        // Revue des dépenses : « Vu », « Contester » (+ commentaire), « Tout marquer vu ».
        const maj_compte = ($carte, name) => {
          const c = (m.clotures || []).find((x) => x.name === name) || {};
          const rv = revues[name] || {};
          $carte.find(".rcj-rv-compte").text(`${(c.depenses || []).filter((l) => rv[l.name] && rv[l.name].verdict).length}/${(c.depenses || []).length}`);
        };
        $w.find(".rcj-rv-vu, .rcj-rv-ko-btn").on("click", function () {
          const $l = $(this).closest(".rcj-rv-ligne");
          const $carte = $(this).closest(".rcj-cc-carte");
          const name = $carte.attr("data-name");
          const rv = (revues[name] = revues[name] || {});
          if ($(this).hasClass("rcj-rv-vu")) {
            rv[$l.attr("data-dep")] = { verdict: "vu", commentaire: "" };
            $l.removeClass("rcj-rv-ko").addClass("rcj-rv-ok");
            $l.find(".rcj-rv-comm").hide();
          } else {
            rv[$l.attr("data-dep")] = { verdict: "conteste", commentaire: $l.find(".rcj-rv-comm").val() || "" };
            $l.removeClass("rcj-rv-ok").addClass("rcj-rv-ko");
            $l.find(".rcj-rv-comm").show().focus();
          }
          maj_compte($carte, name);
        });
        $w.find(".rcj-rv-comm").on("input", function () {
          const $l = $(this).closest(".rcj-rv-ligne");
          const rv = revues[$(this).closest(".rcj-cc-carte").attr("data-name")] || {};
          if (rv[$l.attr("data-dep")]) rv[$l.attr("data-dep")].commentaire = $(this).val() || "";
        });
        $w.find(".rcj-rv-tout").on("click", function (e) {
          e.preventDefault();
          const $carte = $(this).closest(".rcj-cc-carte");
          const name = $carte.attr("data-name");
          const rv = (revues[name] = revues[name] || {});
          $carte.find(".rcj-rv-ligne").each(function () {
            const dep = $(this).attr("data-dep");
            if (rv[dep] && rv[dep].verdict) return;      // une contestation déjà faite reste
            rv[dep] = { verdict: "vu", commentaire: "" };
            $(this).addClass("rcj-rv-ok");
          });
          maj_compte($carte, name);
        });
        $w.find(".rcj-cc-autre").on("click", function () {
          const $c = $(this).closest(".rcj-cc-carte");
          $c.find(".rcj-cc-saisie").slideDown(150);
          $(this).hide();
          $c.find(".rcj-col-especes").focus().select();
        });
        const envoyer = (name, args, confirmer) => {
          const go = () => frappe.call({
            method: API + ".collecter", args: Object.assign({ name }, args), freeze: true, freeze_message: __("Collecte…"),
            callback: (rr) => {
              const res = rr.message || {};
              frappe.show_alert({ message: res.statut === "Validée"
                  ? __("Caisse {0} validée.", [name]) : __("Écart signalé à l'employé ({0}).", [name]),
                indicator: res.statut === "Validée" ? "green" : "orange" });
              frappe.call({ method: API + ".a_collecter", args: { date },
                            callback: (r2) => { Object.assign(m, r2.message || {}); rendre(); } });
              if (rapport && rapport._fetch) rapport._fetch();
            },
          });
          if (confirmer) frappe.confirm(confirmer, go); else go();
        };
        $w.find(".rcj-cc-ok").on("click", function () {
          // Conforme : on confirme exactement ce que l'employé déclare — un seul geste.
          const c = (m.clotures || []).find((x) => x.name === $(this).attr("data-name"));
          const revue = revue_prete(c);
          if (revue === null) return;
          envoyer(c.name, { especes_recues: c.especes_remises, nb_cheques_recus: c.nb_cheques_remis,
                            nb_traites_recus: c.nb_traites_remis, forcer: 0, revue,
                            cheques_recus: c.detail_cheques_remis || null, traites_recus: c.detail_traites_remis || null });
        });
        $w.find(".rcj-cc-contester").on("click", function () {
          const name = $(this).attr("data-name");
          frappe.prompt([{ fieldtype: "Small Text", fieldname: "commentaire", reqd: 1,
                           label: __("Ce qui ne va pas (l'employé le lira)") }],
            (v) => frappe.call({
              method: API + ".contester_justifications", args: { name, commentaire: v.commentaire },
              freeze: true,
              callback: () => {
                frappe.show_alert({ message: __("Justifications renvoyées à l'employé ({0}).", [name]), indicator: "orange" });
                frappe.call({ method: API + ".a_collecter", args: { date },
                              callback: (r2) => { Object.assign(m, r2.message || {}); rendre(); } });
                if (rapport && rapport._fetch) rapport._fetch();
              },
            }),
            __("Contester les justifications"), __("Renvoyer à l'employé"));
        });
        $w.find(".rcj-cc-ecart, .rcj-cc-forcer").on("click", function () {
          const $c = $(this).closest(".rcj-cc-carte");
          const forcer = $(this).hasClass("rcj-cc-forcer") ? 1 : 0;
          const revue = revue_prete((m.clotures || []).find((x) => x.name === $(this).attr("data-name")) || {});
          if (revue === null) return;
          const args = { forcer, revue,
            especes_recues: $c.find(".rcj-col-especes").val() || 0,
            nb_cheques_recus: $c.find(".rcj-col-cheques").val() || 0,
            nb_traites_recus: $c.find(".rcj-col-traites").val() || 0,
            // Les montants reçus quand l'employé a écrit ceux des pièces (25/11/2026) : le nombre en découle.
            cheques_recus: $c.find(".rcj-col-cheques-mt").length ? ($c.find(".rcj-col-cheques-mt").val() || "") : null,
            traites_recus: $c.find(".rcj-col-traites-mt").length ? ($c.find(".rcj-col-traites-mt").val() || "") : null,
            commentaire: $c.find(".rcj-col-comm").val() || "" };
          envoyer($(this).attr("data-name"), args,
                  forcer ? __("Trancher : l'écart de remise est retenu tel que vous l'avez saisi. Continuer ?") : null);
        });
      };
      rendre();
      d.show();
    },
  });
}


// ── État des caisses, jour par jour depuis la date de départ (06/10/2026) ────
// Une caisse est à collecter dès la moindre action dans le rapport du jour, dette comprise.
const RCJ_ETAT = {
  validee:     { ico: "✅", lib: "Validée (collectée)" },
  a_collecter: { ico: "📥", lib: "Comptée, à collecter" },
  ecart:       { ico: "⚠️", lib: "Écart de remise" },
  justif:      { ico: "📋", lib: "Justifications contestées" },
  non_comptee: { ico: "❌", lib: "Pas comptée" },
  a_compter:   { ico: "⏳", lib: "Aujourd'hui, pas encore comptée" },
  vide:        { ico: "·", lib: "Aucune action" },
  avant:       { ico: "", lib: "Avant la date de départ" },
};
const RCJ_JOURS_COURTS = ["dim.", "lun.", "mar.", "mer.", "jeu.", "ven.", "sam."];

function rcj_etat_caisses(rapport) {
  const API = "customization_app.caisse_collecte";
  const esc = frappe.utils.escape_html;
  const date = $("#rcj-d2").val() || frappe.datetime.get_today();
  const role = (rapport && rapport._collecte && rapport._collecte.role) || null;
  frappe.call({
    method: API + ".etat_caisses", args: { date }, freeze: true, freeze_message: __("État des caisses…"),
    callback: (r) => {
      const m = r.message || {};
      // Compter pour un autre : le titulaire et la direction seulement (même règle que le serveur).
      const peut_compter = m.restreint || role === "titulaire" || role === "direction" || frappe.user.has_role("System Manager");
      const d = new frappe.ui.Dialog({
        title: m.restreint ? __("Ma caisse — jour par jour") : __("État des caisses — jour par jour"),
        size: "extra-large",
        fields: [{ fieldtype: "HTML", fieldname: "corps" }],
      });
      const jour_court = (j) => {
        const o = frappe.datetime.str_to_obj(j);
        return `${RCJ_JOURS_COURTS[o.getDay()]}<br>${frappe.datetime.str_to_user(j).slice(0, 5)}`;
      };
      const infobulle = (c) => [__(RCJ_ETAT[c.etat].lib), c.resume, c.cloture,
        c.valide_par ? __("comptée par {0}", [c.valide_par]) : "", c.collecte_par ? __("collectée par {0}", [c.collecte_par]) : "",
        c.validation_seule ? __("validation seule") : ""].filter(Boolean).join(" · ");
      const cpt = m.compteurs || {};
      const tete = `
        <div class="rcj-etat-resume">
          <span class="rcj-etat-pastille rcj-etat-non_comptee">❌ ${cpt.non_comptee || 0} ${__("pas comptée(s)")}</span>
          <span class="rcj-etat-pastille rcj-etat-a_collecter">📥 ${cpt.a_collecter || 0} ${__("comptée(s), pas collectée(s)")}</span>
          <span class="rcj-etat-pastille rcj-etat-a_compter">⏳ ${cpt.a_compter || 0} ${__("aujourd'hui")}</span>
        </div>
        <div class="rcj-etat-note">${m.restreint
            ? __("Depuis votre date de départ : {0}", [frappe.datetime.str_to_user(m.mon_depart || m.debut)])
            : __("Depuis la date de départ : {0}", [frappe.datetime.str_to_user(m.date_depart || m.debut)]) + (
                Object.keys(m.departs || {}).length ? " ; " + Object.keys(m.departs).map((k) =>
                  `${esc(k)} : ${frappe.datetime.str_to_user(m.departs[k])}`).join(", ") : "")}${
          m.tronque ? " — " + __("limité aux 62 derniers jours") : ""}. ${__("Avant la date de départ d'une caisse : case hachurée, rien ne compte.")} ${
          __("Une caisse est à compter et à collecter dès la moindre action dans le rapport du jour : encaissement (dette comprise), commande, dépense.")}
          ${__("Cliquez sur une case pour ouvrir la caisse ce jour-là.")}</div>`;
      const grille = (m.caisses || []).length ? `
        <div class="rcj-etat-wrap"><table class="rcj-etat">
          <thead><tr><th class="rcj-etat-nom">${__("Caisse")}</th>${(m.jours || []).map((j) =>
            `<th class="${j === m.aujourdhui ? "rcj-etat-auj" : ""}">${jour_court(j)}</th>`).join("")}</tr></thead>
          <tbody>${m.caisses.map((c) => `<tr>
            <th class="rcj-etat-nom">${esc(c.caisse)}${c.depart ? `<div class="rcj-etat-depart">${__("départ le {0}", [frappe.datetime.str_to_user(c.depart)])}</div>` : ""}${c.non_comptees ? ` <span class="rcj-etat-compte rcj-etat-non_comptee">${c.non_comptees} ❌</span>` : ""}${
              c.en_attente ? ` <span class="rcj-etat-compte rcj-etat-a_collecter">${c.en_attente} 📥</span>` : ""}</th>
            ${(m.jours || []).map((j) => {
              const x = c.cellules[j] || { etat: "vide" };
              return `<td class="rcj-etat-c rcj-etat-${x.etat}" data-caisse="${esc(c.caisse)}" data-date="${esc(j)}"
                          title="${esc(infobulle(x))}">${RCJ_ETAT[x.etat] ? RCJ_ETAT[x.etat].ico : ""}</td>`;
            }).join("")}</tr>`).join("")}</tbody>
        </table></div>
        <div class="rcj-etat-legende">${["validee", "a_collecter", "ecart", "justif", "non_comptee", "a_compter", "vide", "avant"].map((k) =>
          `<span><span class="rcj-etat-mini rcj-etat-${k}">${RCJ_ETAT[k].ico}</span> ${__(RCJ_ETAT[k].lib)}</span>`).join("")}</div>`
        : `<div class="rcj-cc-vide">✅ ${__("Aucune action de caisse sur la période.")}</div>`;
      const action = (x) => {
        if (x.etat === "non_comptee" || x.etat === "a_compter") {
          return peut_compter
            ? `<button class="btn btn-xs btn-primary rcj-etat-compter" data-caisse="${esc(x.caisse)}" data-date="${esc(x.date)}">📝 ${__("Compter")}</button>`
            : `<button class="btn btn-xs btn-default rcj-etat-voir" data-caisse="${esc(x.caisse)}" data-date="${esc(x.date)}">👁 ${__("Voir")}</button>`;
        }
        return role && !m.restreint
          ? `<button class="btn btn-xs btn-dark rcj-etat-collecter">📥 ${__("Collecter")}</button>`
          : `<button class="btn btn-xs btn-default rcj-etat-voir" data-caisse="${esc(x.caisse)}" data-date="${esc(x.date)}">👁 ${__("Voir")}</button>`;
      };
      const liste = (m.a_regler || []).length ? `
        <div class="rcj-cc-titre">${__("À régulariser")} (${m.a_regler.length})</div>
        ${m.a_regler.map((x) => `<div class="rcj-etat-ligne rcj-etat-ligne-${x.etat}">
          <div class="rcj-etat-ligne-txt">
            <span class="rcj-etat-mini rcj-etat-${x.etat}">${RCJ_ETAT[x.etat].ico}</span>
            <b>${esc(x.caisse)}</b> · ${esc(frappe.datetime.str_to_user(x.date))} · ${__(RCJ_ETAT[x.etat].lib)}${
              x.cloture ? ` (<a href="/app/cloture-caisse/${encodeURIComponent(x.cloture)}" target="_blank">${esc(x.cloture)}</a>)` : ""}
            <div class="rcj-etat-ligne-resume">${esc(x.resume || "")}</div>
          </div>
          <div class="rcj-etat-ligne-act">${action(x)}</div></div>`).join("")}` : "";
      d.fields_dict.corps.$wrapper.html(tete + grille + liste);
      const $w = d.fields_dict.corps.$wrapper;
      // Les jours les plus récents à droite : une fois le dialogue affiché, la grille défile jusqu'au bout.
      const $wrap = $w.find(".rcj-etat-wrap");
      d.$wrapper.one("shown.bs.modal", () => $wrap.scrollLeft($wrap[0] ? $wrap[0].scrollWidth : 0));
      const aller = (caisse, jour, ensuite) => { d.hide(); rcj_aller_caisse(rapport, caisse, jour, ensuite); };
      $w.find(".rcj-etat-c").on("click", function () {
        const etat = this.className.match(/rcj-etat-(\w+)$/);
        if (etat && (etat[1] === "vide" || etat[1] === "avant")) return;
        aller($(this).attr("data-caisse"), $(this).attr("data-date"));
      });
      $w.find(".rcj-etat-voir").on("click", function () { aller($(this).attr("data-caisse"), $(this).attr("data-date")); });
      $w.find(".rcj-etat-compter").on("click", function () {
        aller($(this).attr("data-caisse"), $(this).attr("data-date"), () => rcj_cloture(rapport));
      });
      $w.find(".rcj-etat-collecter").on("click", () => { d.hide(); rcj_collecte(rapport); });
      d.show();
    },
  });
}

// ── Passation délégué -> titulaire ───────────────────────────────────────────
function rcj_passation(rapport) {
  const API = "customization_app.caisse_collecte";
  const esc = frappe.utils.escape_html;
  frappe.call({
    method: API + ".passations", freeze: true,
    callback: (r) => {
      const m = r.message || {};
      const d = new frappe.ui.Dialog({
        title: __("Passations de caisse"), size: "extra-large",
        fields: [{ fieldtype: "HTML", fieldname: "corps" }],
      });
      const bloc = (p, recevoir) => {
        const lignes = p.lignes.map((l) =>
          `<tr><td>${esc(l.caisse)}</td><td>${esc(l.date)}</td><td>${esc(l.employe_nom || l.employe || "")}</td>
               <td style="text-align:right">${rcj_dt(l.especes)}</td><td style="text-align:right">${l.nb_cheques}</td>
               <td style="text-align:right">${l.nb_traites}</td>
               <td><a href="/app/cloture-caisse/${encodeURIComponent(l.cloture)}" target="_blank">${esc(l.cloture)}</a></td></tr>`).join("");
        let actions = "";
        if (recevoir && p.statut !== "Écart") {
          actions = `
            <div class="rcj-cc-actions">
              <button class="btn btn-success btn-lg rcj-pas-conforme" data-name="${esc(p.name)}">✅ ${__("Reçu conforme")} — ${rcj_dt(p.total_especes)}</button>
              <button class="btn btn-default rcj-pas-autre">✏️ ${__("J'ai reçu un autre montant")}</button>
            </div>
            <div class="rcj-cc-saisie" style="display:none">
              <label>${__("Espèces reçues")}</label>
              <input type="number" step="0.001" min="0" inputmode="decimal" class="form-control rcj-pas-especes"
                     value="${p.especes_recues !== null && p.especes_recues !== undefined ? p.especes_recues : p.total_especes}">
              <div class="rcj-cc-deux">
                <div><label>${__("Chèques reçus")}</label><input type="number" step="1" min="0" class="form-control rcj-pas-cheques" value="${p.total_cheques}"></div>
                <div><label>${__("Traites reçues")}</label><input type="number" step="1" min="0" class="form-control rcj-pas-traites" value="${p.total_traites}"></div>
              </div>
              <label>${__("Commentaire pour le délégué")}</label>
              <input type="text" class="form-control rcj-pas-comm" placeholder="${__("ex. : il manque 100 DT")}">
              <div class="rcj-cc-actions">
                <button class="btn btn-warning rcj-pas-ok" data-name="${esc(p.name)}">⚠️ ${__("Signaler l'écart au délégué")}</button>
                ${p.forcable ? `<button class="btn btn-danger rcj-pas-forcer" data-name="${esc(p.name)}">⚖️ ${__("Trancher : retenir mon chiffre")}</button>` : ""}
              </div>
            </div>`;
        } else if (recevoir) {
          actions = `<div class="text-muted" style="margin-top:4px">⚠️ ${__("Écart signalé — en attente de la réponse de")} ${esc(p.delegue)}</div>`;
        } else if (p.statut === "Écart") {
          actions = `
            <div style="margin-top:6px">⚠️ ${esc(p.responsable || "?")} ${__("a reçu")} <b>${rcj_dt(p.especes_recues)}</b> ${__("au lieu de")} <b>${rcj_dt(p.total_especes)}</b>
              <button class="btn btn-xs btn-success rcj-pas-rep" data-name="${esc(p.name)}" data-accepter="1" style="margin-left:6px">✅ ${__("Accepter")}</button>
              <button class="btn btn-xs btn-default rcj-pas-rep" data-name="${esc(p.name)}" data-accepter="0" style="margin-left:4px">✋ ${__("Maintenir")}</button>
            </div>`;
        } else {
          actions = `
            <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;margin-top:6px">
              <input type="text" class="form-control input-sm rcj-pas-note" style="width:260px" placeholder="${__("Note (facultative)")}">
              <button class="btn btn-sm btn-primary rcj-pas-remettre" data-name="${esc(p.name)}" ${p.statut === "À remettre" ? "disabled" : ""}>
                🤝 ${p.statut === "À remettre" ? __("Remise annoncée, en attente du responsable") : __("Remettre au responsable")}</button>
            </div>`;
        }
        return `
          <div class="rcj-pas-bloc" data-name="${esc(p.name)}" style="border:1px solid #e4e8ee;border-radius:8px;padding:8px 10px;margin-bottom:10px">
            <div><b>${esc(p.name)}</b> · ${__("délégué")} <b>${esc(p.delegue_nom || p.delegue)}</b> · ${esc(p.date_debut)} → ${esc(p.date_fin)} · <b>${esc(p.statut)}</b></div>
            <table class="table table-bordered table-sm" style="font-size:12px;margin:6px 0">
              <tr style="background:#f6f6f6"><th>${__("Caisse")}</th><th>${__("Date")}</th><th>${__("Comptée par")}</th>
                  <th style="text-align:right">${__("Espèces")}</th><th style="text-align:right">${__("Chèques")}</th>
                  <th style="text-align:right">${__("Traites")}</th><th></th></tr>
              ${lignes}
              <tr style="font-weight:700"><td colspan="3">${__("Total à remettre")}</td><td style="text-align:right">${rcj_dt(p.total_especes)}</td>
                  <td style="text-align:right">${p.total_cheques}</td><td style="text-align:right">${p.total_traites}</td><td></td></tr>
            </table>
            ${rcj_html_echanges(p.echanges)}
            ${actions}
          </div>`;
      };
      const rendre = () => {
        const a_rem = (m.a_remettre || []).map((p) => bloc(p, false)).join("");
        const a_rec = (m.a_recevoir || []).map((p) => bloc(p, true)).join("");
        d.fields_dict.corps.$wrapper.html(`
          ${a_rem ? `<div style="font-weight:700;margin-bottom:6px">${__("À remettre au responsable (vous)")}</div>${a_rem}` : ""}
          ${a_rec ? `<div style="font-weight:700;margin-bottom:6px">${__("À recevoir des délégués")}</div>${a_rec}` : ""}
          ${!a_rem && !a_rec ? `<div class="text-muted">${__("Aucune passation en cours.")}</div>` : ""}`);
        const recharger = () => frappe.call({ method: API + ".passations",
          callback: (r2) => { Object.assign(m, r2.message || {}); rendre(); if (rapport && rapport._fetch) rapport._fetch(); } });
        const $w = d.fields_dict.corps.$wrapper;
        $w.find(".rcj-pas-remettre").on("click", function () {
          const $b = $(this).closest(".rcj-pas-bloc");
          frappe.call({ method: API + ".remettre_passation",
                        args: { name: $(this).attr("data-name"), note: $b.find(".rcj-pas-note").val() || "" },
                        freeze: true, callback: recharger });
        });
        $w.find(".rcj-pas-autre").on("click", function () {
          const $b = $(this).closest(".rcj-pas-bloc");
          $b.find(".rcj-cc-saisie").slideDown(150); $(this).hide();
          $b.find(".rcj-pas-especes").focus().select();
        });
        $w.find(".rcj-pas-conforme, .rcj-pas-ok, .rcj-pas-forcer").on("click", function () {
          const $b = $(this).closest(".rcj-pas-bloc");
          const forcer = $(this).hasClass("rcj-pas-forcer") ? 1 : 0;
          const conforme = $(this).hasClass("rcj-pas-conforme");
          const p = (m.a_recevoir || []).find((x) => x.name === $(this).attr("data-name")) || {};
          const args = conforme
            ? { name: p.name, forcer: 0, especes_recues: p.total_especes, nb_cheques_recus: p.total_cheques,
                nb_traites_recus: p.total_traites, commentaire: "" }
            : { name: $(this).attr("data-name"), forcer,
                especes_recues: $b.find(".rcj-pas-especes").val() || 0,
                nb_cheques_recus: $b.find(".rcj-pas-cheques").val() || 0,
                nb_traites_recus: $b.find(".rcj-pas-traites").val() || 0,
                commentaire: $b.find(".rcj-pas-comm").val() || "" };
          const envoyer = () => frappe.call({ method: API + ".valider_passation", args, freeze: true,
            callback: (rr) => {
              frappe.show_alert({ message: `${args.name} : ${rr.message.statut}`,
                                  indicator: rr.message.statut === "Validée" ? "green" : "orange" });
              recharger();
            } });
          if (forcer) frappe.confirm(__("Trancher : l'écart est retenu tel que saisi. Continuer ?"), envoyer);
          else envoyer();
        });
        $w.find(".rcj-pas-rep").on("click", function () {
          const name = $(this).attr("data-name"), accepter = $(this).attr("data-accepter") === "1";
          const dd = new frappe.ui.Dialog({
            title: accepter ? __("Accepter le chiffre du responsable") : __("Maintenir mes totaux"),
            fields: [{ fieldtype: "Small Text", fieldname: "commentaire", label: __("Commentaire"), reqd: accepter ? 0 : 1 }],
            primary_action_label: accepter ? __("Accepter") : __("Maintenir"),
            primary_action(v) {
              frappe.call({ method: API + ".repondre_ecart_passation",
                            args: { name, accepter: accepter ? 1 : 0, commentaire: v.commentaire },
                            freeze: true, callback: () => { dd.hide(); recharger(); } });
            },
          });
          dd.show();
        });
      };
      rendre();
      d.show();
    },
  });
}


// ── Rapprochement chèques / traites / dettes (caisse globale) ────────────────
// Rendu dans le dialogue de clôture : portefeuille avant + reçus − remis =
// après, et l'encours des dettes (comptable, rien à compter).
function rcj_html_rapprochement(rap, fmt) {
  if (!rap) return "";
  const l = (nom, r) => `
    <tr><td>${nom}</td>
      <td style="text-align:right">${fmt(r.avant)}</td>
      <td style="text-align:right">+ ${fmt(r.recus)}</td>
      <td style="text-align:right">− ${fmt(r.remis)}</td>
      <td style="text-align:right;font-weight:700">${fmt(r.apres)}</td></tr>`;
  return `
    <div style="margin:6px 0 4px;font-weight:700">${__("Rapprochement — chèques, traites, dettes")}</div>
    <table class="table table-bordered" style="font-size:12px">
      <tr style="background:#f6f6f6;font-weight:600"><td></td>
        <td style="text-align:right">${__("Avant")}</td>
        <td style="text-align:right">${__("Entrées")}</td>
        <td style="text-align:right">${__("Sorties")}</td>
        <td style="text-align:right">${__("Après")}</td></tr>
      ${l(__("Chèques en portefeuille"), rap.cheques)}
      ${l(__("Traites en portefeuille"), rap.traites)}
      <tr><td>${__("Encours dettes (comptable)")}</td>
        <td style="text-align:right">${fmt(rap.dettes.avant)}</td>
        <td style="text-align:right" colspan="2">${__("variation")} ${fmt(rap.dettes.variation)}</td>
        <td style="text-align:right;font-weight:700">${fmt(rap.dettes.apres)}</td></tr>
    </table>
    <div class="text-muted" style="font-size:11px;margin-bottom:6px">
      ${__("Les pièces encore en portefeuille sont listées nominativement dans le PDF — à compter physiquement.")}
    </div>`;
}


// ------------------------------------------------- paiement fractionné (UI)

// Rend les lignes de règlement dans `zone_paiements` du dialogue. `etat` porte
// `paiements` (les lignes) et `banques` ; `get_cible` rend le montant à régler (le net, si
// une retenue est posée). Retourne la fonction de rendu (à appeler après show / au changement
// du Check) ; sa propriété `recalculer` remet le reste à jour sans redessiner les lignes,
// quand la cible bouge (montant, retenue).
//
// Le reste (demande utilisateur 10/12/2026) : une ligne dont le montant n'a pas été TAPÉ porte
// d'elle-même ce qui reste à régler — la première ligne non tapée prend tout le reste, les
// suivantes 0. Taper un montant le fixe ; vider la case rend la ligne au calcul. La case
// accepte une formule : « 1700+58,136 », « 50% » (la moitié de la cible), « 4891-1% ».
function rcj_zone_paiements(d, etat, get_cible, modes_lignes, fiche) {
  const esc = frappe.utils.escape_html;
  const $w = () => d.fields_dict.zone_paiements.$wrapper;
  // « Pas payé » comme LIGNE = paiement partiel (la part payée sort de la
  // caisse, le reste part en dette) — offert à la saisie, pas au règlement.
  const MODES_L = modes_lignes || ["Espèces", "Chèque", "Carte de crédit", "Virement", "Traite bancaire"];

  // Le reste à régler tombe sur la première ligne dont le montant n'a pas été tapé.
  function repartir() {
    const fixe = etat.paiements.filter((p) => p.saisi).reduce((s, p) => s + flt(p.montant), 0);
    let reste = flt(Math.max(0, flt(get_cible()) - fixe), 3);
    etat.paiements.forEach((p) => {
      if (!p.saisi) { p.montant = reste; reste = 0; }
    });
  }
  const valeur_case = (p) => (flt(p.montant) ? String(flt(p.montant, 3)) : "");
  const style_case = (p) => (!p.saisi && flt(p.montant) ? "background:#f6ffed;color:#135200;" : "");
  const titre_case = (p) => (p.saisi ? __("Montant tapé. Videz la case pour qu'elle reprenne le reste.")
    : __("Calculé : ce qui reste à régler. Tapez un montant (ou une formule) pour le fixer."));
  function bilan() {
    const cible = flt(get_cible());
    const somme = flt(etat.paiements.reduce((s, p) => s + flt(p.montant), 0), 3);
    const ecart = flt(cible - somme, 3);
    const ok = Math.abs(ecart) <= 0.001;
    const detail = ok ? "" : ecart > 0 ? ` — ${__("reste {0}", [rcj_dt(ecart)])}`
      : ` — ${__("dépasse de {0}", [rcj_dt(-ecart)])}`;
    return `<span class="rcj-pay-somme" style="margin-left:10px;font-weight:700;color:${ok ? "#135200" : "#a8071a"}">
          ${__("Somme")} : ${rcj_dt(somme)} / ${rcj_dt(cible)}${detail}</span>`;
  }
  // Sans redessiner (le curseur reste où il est) : montants calculés et somme seulement.
  function recalculer() {
    if (!d.get_value("fractionne") || !etat.paiements.length) return;
    repartir();
    etat.paiements.forEach((p, i) => {
      const $c = $w().find(`.rcj-pay-l[data-i="${i}"] .rcj-pay-montant`);
      if (!p.saisi) $c.val(valeur_case(p));
      $c.attr("style", "width:110px;text-align:right;" + style_case(p)).attr("title", titre_case(p));
    });
    $w().find(".rcj-pay-somme").replaceWith(bilan());
    if (d.rcj_maj_bouton) d.rcj_maj_bouton();   // une ligne passée de 0 à un montant doit avoir sa banque
  }

  function rendre() {
    const actif = !!d.get_value("fractionne");
    $w().toggle(actif);
    if (!actif) return;
    if (!etat.paiements.length) {
      etat.paiements = [{ mode: "Espèces", montant: 0 }, { mode: "Chèque", montant: 0 }];
    }
    repartir();
    const banques = etat.banques || [];
    const lignes = etat.paiements.map((p, i) => `
      <div class="rcj-pay-l" data-i="${i}"
           style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-bottom:6px;
                  border:1px solid var(--border-color,#e4e8ee);border-radius:8px;padding:6px 8px;">
        <select class="form-control input-sm rcj-pay-mode" style="width:130px">
          ${MODES_L.map((m) =>
            `<option ${p.mode === m ? "selected" : ""}>${m}</option>`).join("")}
        </select>
        <input type="text" autocomplete="off" class="form-control input-sm rcj-pay-montant"
               style="width:110px;text-align:right;${style_case(p)}" value="${valeur_case(p)}"
               title="${esc(titre_case(p))}" placeholder="${__("Montant")}">
        ${p.mode === "Chèque" ? `
          <input type="text" autocomplete="off" maxlength="7" class="form-control input-sm rcj-pay-cheque"
                 style="width:110px" value="${esc(p.n_cheque || "")}" placeholder="${__("N° chèque")}">
          <select class="form-control input-sm rcj-pay-banque" style="width:130px">
            <option value=""></option>
            ${banques.map((b) => `<option ${p.banque === b ? "selected" : ""}>${esc(b)}</option>`).join("")}
          </select>
          <button type="button" class="btn btn-default btn-xs rcj-pay-photo">📷</button>
          <span class="text-muted" style="font-size:11px">${p.photo ? "✓ " + esc(p.photo_nom || __("photo")) : __("photo du chèque")}</span>
        ` : ""}
        ${p.mode === "Virement" ? `
          <input type="text" autocomplete="off" maxlength="30" class="form-control input-sm rcj-pay-cheque"
                 style="width:150px" value="${esc(p.n_cheque || "")}" placeholder="${__("Réf. virement (facultatif)")}">
        ` : ""}
        ${p.mode === "Traite bancaire" ? `
          <input type="text" autocomplete="off" maxlength="20" class="form-control input-sm rcj-pay-cheque"
                 style="width:120px" value="${esc(p.n_cheque || "")}" placeholder="${__("N° traite")}">
          <input type="date" class="form-control input-sm rcj-pay-echeance" style="width:150px"
                 value="${esc(p.echeance || "")}" title="${__("Échéance de la traite")}">
          <button type="button" class="btn btn-default btn-xs rcj-pay-photo">📷</button>
          <span class="text-muted" style="font-size:11px">${p.photo ? "✓ " + esc(p.photo_nom || __("photo")) : __("échéance obligatoire, photo facultative")}</span>
        ` : ""}
        <button type="button" class="btn btn-default btn-xs rcj-pay-suppr" title="${__("Retirer")}">🗑</button>
        ${RCJ_MODES_BANQUE_A_CHOISIR.includes(p.mode) ? `
          <div style="flex:1 1 100%">${rcj_html_choix_banque(p.banque_paiement)}</div>` : ""}
      </div>`).join("");
    $w().html(`
      <div style="margin:4px 0">
        ${lignes}
        <button type="button" class="btn btn-default btn-xs rcj-pay-ajout">➕ ${__("Ajouter un règlement")}</button>
        ${rcj_bouton_serie_traites(etat.paiements)}
        ${bilan()}
        <div class="text-muted" style="font-size:11px;margin-top:4px">${
          __("Le reste se reporte tout seul sur la ligne suivante. Formules acceptées : « 1700+58,136 », « 50% » (la moitié du total à régler).")}</div>
      </div>`);

    const ligne_de = (e) => cint($(e.currentTarget).closest(".rcj-pay-l").data("i"));
    $w().find(".rcj-pay-mode").on("change", (e) => {
      const p = etat.paiements[ligne_de(e)];
      const mode = $(e.currentTarget).val();
      if ([p.mode, mode].includes("Traite bancaire")) p.banque_paiement = null;
      p.mode = mode;
      rendre();
    });
    $w().find(".rcj-pay-montant").on("change", (e) => {
      const p = etat.paiements[ligne_de(e)];
      const texte = String($(e.currentTarget).val() || "").trim();
      if (!texte) {
        p.saisi = false;          // case vidée : la ligne reprend le reste
      } else {
        const v = rcj_formule_montant(texte, get_cible());
        if (v === null || v < 0) {
          frappe.show_alert({ message: __("Montant illisible : « {0} ». Tapez un nombre ou une formule (1700+58,136 · 50%).",
            [texte]), indicator: "orange" }, 7);
          $(e.currentTarget).val(valeur_case(p));
          return;
        }
        p.montant = v;
        p.saisi = true;
        $(e.currentTarget).val(valeur_case(p));
      }
      recalculer();
    });
    $w().find(".rcj-pay-cheque").on("change", (e) => {
      etat.paiements[ligne_de(e)].n_cheque = $(e.currentTarget).val().trim();
    });
    $w().find(".rcj-pay-banque").on("change", (e) => {
      etat.paiements[ligne_de(e)].banque = $(e.currentTarget).val();
      if (d.rcj_maj_bouton) d.rcj_maj_bouton();
    });
    // Virement / carte : « Payé depuis » de CETTE ligne (16/12/2026), obligatoire.
    $w().find(".rcj-banque-btn").on("click", (e) => {
      etat.paiements[ligne_de(e)].banque_paiement = $(e.currentTarget).attr("data-banque");
      rendre();
    });
    $w().find(".rcj-pay-echeance").on("change", (e) => {
      etat.paiements[ligne_de(e)].echeance = $(e.currentTarget).val();
    });
    $w().find(".rcj-pay-photo").on("click", (e) => {
      const i = ligne_de(e);
      const input = document.createElement("input");
      input.type = "file"; input.accept = "image/*";
      input.onchange = () => {
        const f = input.files && input.files[0];
        if (!f) return;
        const lecteur = new FileReader();
        lecteur.onload = () => {
          const p = etat.paiements[i];
          p.photo = lecteur.result;
          p.photo_nom = f.name;
          rendre();
          rcj_photo_piece_ajoutee(p.photo, p.photo_nom, p.mode, (lu) => {
            if (lu.mode_propose && !(p.n_cheque || "").trim() && lu.mode_propose !== p.mode) {
              p.banque_paiement = null;
              p.mode = lu.mode_propose;
            }
            if (lu.numero) p.n_cheque = lu.numero;
            if (lu.banque) p.banque = lu.banque;
            if (lu.echeance && p.mode === "Traite bancaire" && !p.echeance) p.echeance = lu.echeance;
            // Le montant lu ne remplace que le reste calculé, et seulement s'il s'en écarte
            // au-delà de la précision de lecture (qui n'est pas au millime).
            if (lu.montant && !p.saisi && Math.abs(flt(lu.montant) - flt(p.montant)) > RCJ_TOLERANCE_LECTURE) {
              p.montant = flt(lu.montant, 3);
              p.saisi = true;
            }
            rendre();
          }, () => flt(p.montant));
        };
        lecteur.readAsDataURL(f);
      };
      input.click();
    });
    $w().find(".rcj-pay-suppr").on("click", (e) => {
      etat.paiements.splice(ligne_de(e), 1); rendre();
    });
    $w().find(".rcj-imprimer-traites").on("click", e =>
      rcj_imprimer_depense(d, rcj_serie_traites(etat.paiements, e.currentTarget), fiche));
    $w().find(".rcj-pay-ajout").on("click", () => {
      etat.paiements.push({ mode: "Chèque", montant: 0 });
      rendre();
    });
    if (d.rcj_maj_bouton) d.rcj_maj_bouton();
  }
  rendre.recalculer = recalculer;
  return rendre;
}

// Valide et retourne les lignes prêtes pour le serveur, ou null (message montré).
function rcj_collecter_paiements(etat, montant, dispense) {
  const lignes = (etat.paiements || []).filter((p) => flt(p.montant) > 0);
  if (!lignes.length) {
    frappe.msgprint(__("Ajoutez au moins un règlement avec un montant."));
    return null;
  }
  const somme = lignes.reduce((s, p) => s + flt(p.montant), 0);
  if (Math.abs(somme - flt(montant)) > 0.001) {
    frappe.msgprint(__("La somme des règlements ({0}) doit égaler le montant ({1}).",
      [rcj_dt(somme), rcj_dt(flt(montant))]));
    return null;
  }
  for (const p of lignes) {
    if (p.mode === "Chèque") {
      if (!/^\d{7}$/.test((p.n_cheque || "").trim())) {
        frappe.msgprint(__("Chaque chèque doit avoir un numéro de 7 chiffres."));
        return null;
      }
      if (!p.banque) {
        frappe.msgprint(__("Choisissez la banque de chaque chèque."));
        return null;
      }
      if (!p.photo && !dispense) {
        frappe.msgprint(__("Prenez la photo de chaque chèque (ou saisissez le code sans photo)."));
        return null;
      }
    } else if (p.mode === "Traite bancaire") {
      if (!/^\d{4,20}$/.test((p.n_cheque || "").trim())) {
        frappe.msgprint(__("Chaque traite doit avoir un numéro de 4 à 20 chiffres."));
        return null;
      }
      if (!p.echeance) {
        frappe.msgprint(__("Indiquez l'échéance de chaque traite."));
        return null;
      }
    } else if (p.mode === "Virement" && p.n_cheque
               && !/^[A-Za-z0-9/-]{3,30}$/.test((p.n_cheque || "").trim())) {
      frappe.msgprint(__("La référence d'un virement comporte de 3 à 30 lettres ou chiffres."));
      return null;
    }
    // La banque (16/12/2026) : « Payé depuis » de chaque virement / carte, Zitouna ou BIAT pour chaque chèque.
    const motif = rcj_motif_banque(p.mode, rcj_banque_de_ligne(p));
    if (motif) {
      frappe.msgprint(__("Règlement {0} : {1}", [etat.paiements.indexOf(p) + 1, motif]));
      return null;
    }
  }
  return lignes.map((p) => ({
    mode: p.mode, montant: flt(p.montant), n_cheque: p.n_cheque || null,
    banque: rcj_banque_de_ligne(p) || null, echeance: p.echeance || null,
    photo_cheque: p.photo || null, photo_cheque_nom: p.photo_nom || null,
  }));
}

// --------------------------------------------- dépenses à payer (découvert)

function rcj_depenses_a_payer(rapport) {
  const API = "customization_app.caisse_depenses";
  const esc = frappe.utils.escape_html;
  frappe.call({ method: API + ".depenses_a_payer" }).then((r) => {
    const rows = r.message || [];
    if (!rows.length) {
      frappe.msgprint(__("Aucune dépense en attente de paiement — tout est réglé. ✅"));
      return;
    }
    const d = new frappe.ui.Dialog({
      title: __("💸 Dépenses à payer ({0})", [rows.length]),
      size: "extra-large",
      fields: [{ fieldtype: "HTML", fieldname: "liste" }],
    });
    d.fields_dict.liste.$wrapper.html(`
      <table class="table table-bordered" style="font-size:12.5px">
        <thead><tr>
          <th>${__("Date facture")}</th><th>${__("Description")}</th>
          <th>${__("Fournisseur")}</th><th>${__("N° facture")}</th>
          <th style="text-align:right">${__("Montant")}</th>
          <th>${__("Pièce")}</th><th></th>
        </tr></thead>
        <tbody>
          ${rows.map((f) => `
            <tr>
              <td>${esc(f.date_facture || "")}</td>
              <td>${f.est_bl ? '<span class="rcj-badge" style="background:#fff7e6;color:#ad6800;border:1px solid #ffd591">📦 BL' + (f.numero_bl ? " n°" + esc(f.numero_bl) : "") + "</span> " : ""}${esc(f.description || "")}
                <div class="text-muted" style="font-size:11px">
                  <a href="/app/depense-a-payer/${encodeURIComponent(f.name)}" target="_blank">${esc(f.name)}</a>
                  ${f.journal_entry ? ` · <a href="/app/journal-entry/${encodeURIComponent(f.journal_entry)}" target="_blank">${esc(f.journal_entry)}</a>` : ""}
                </div></td>
              <td>${esc(f.fournisseur || "")}</td>
              <td>${esc(f.numero_facture || "")}</td>
              <td style="text-align:right;font-weight:700">${rcj_dt(f.montant)}</td>
              <td style="text-align:center">${f.piece
                ? `<a href="#" class="rcj-piece" data-url="${esc(f.piece)}" title="${__("Voir le justificatif")}">📎</a>`
                : '<span style="opacity:.25">📎</span>'}</td>
              <td><button class="btn btn-danger btn-xs rcj-payer" data-fiche="${esc(f.name)}">💸 ${__("Payer")}</button></td>
            </tr>`).join("")}
        </tbody>
      </table>
      <div class="text-muted" style="font-size:11px">
        ${__("La charge est déjà comptabilisée contre le compte de découvert — le paiement génère l'écriture de règlement au jour choisi, et la dépense entre au rapport de caisse ce jour-là.")}
      </div>`);
    d.fields_dict.liste.$wrapper.find(".rcj-payer").on("click", (e) => {
      const fiche = rows.find((f) => f.name === $(e.currentTarget).data("fiche"));
      if (!fiche) return;
      d.hide();
      rcj_payer_depense(fiche, rapport);
    });
    d.fields_dict.liste.$wrapper.find(".rcj-piece").on("click", (e) => {
      e.preventDefault();
      rcj_apercu_url($(e.currentTarget).data("url"));
    });
    d.show();
  });
}

function rcj_imprimer_depense(d, paiements, fiche) {
  const nom = fiche ? fiche.fournisseur : d.get_value("fournisseur");
  window.aw_traites.fournisseur(nom, paiements, fiche && d.get_value("date_reglement"));
}

function rcj_bouton_traite_depense(dialogue, etat, fiche) {
  return {
    fieldtype: "Button", fieldname: "imprimer_traite", label: __("🖨 Imprimer la traite"),
    depends_on: 'eval:doc.mode=="Traite bancaire" && !doc.fractionne',
    click() {
      const d = dialogue();
      const net = fiche ? flt(fiche.montant) : flt(d.get_value("montant")) - flt(d.get_value("retenue"));
      rcj_imprimer_depense(d, [{mode: d.get_value("mode"), montant: flt(net, 3),
        banque_paiement: etat.banque_paiement, n_cheque: d.get_value("n_cheque"), echeance: d.get_value("echeance")}], fiche);
    },
  };
}

function rcj_bouton_serie_traites(paiements) {
  const lignes = paiements.filter(p => p.mode === "Traite bancaire");
  if (!lignes.length) return "";
  const banques = lignes.every(p => p.banque_paiement)
    ? RCJ_BANQUES_SOCIETE.filter(b => lignes.some(p => p.banque_paiement === b)) : [""];
  return banques.map(b => {
    const nombre = b ? lignes.filter(p => p.banque_paiement === b).length : lignes.length;
    return `<button type="button" class="btn btn-default btn-sm rcj-imprimer-traites" data-banque="${b}">
      🖨 ${__("Imprimer les traites ({0})", [nombre])} ${b}</button>`;
  }).join(" ");
}

function rcj_serie_traites(paiements, bouton) {
  const banque = bouton.getAttribute("data-banque");
  return paiements.filter(p => p.mode === "Traite bancaire" && (!banque || p.banque_paiement === banque));
}

function rcj_payer_depense(fiche, rapport) {
  const API = "customization_app.caisse_depenses";
  // `banque_paiement` : « Payé depuis » d'un virement / d'une carte (16/12/2026), null tant que pas répondu.
  const etat = { cheque: null, cheque_nom: null, paiements: [], banques: [], banque_paiement: null };
  const d = new frappe.ui.Dialog({
    title: __("💸 Payer — {0}", [fiche.description || fiche.name]),
    size: "large",
    fields: [
      { fieldtype: "Date", fieldname: "date_reglement", label: __("Date du paiement"),
        default: frappe.datetime.get_today(), reqd: 1 },
      { fieldtype: "Column Break" },
      { fieldtype: "Currency", fieldname: "montant", label: __("Montant"),
        default: fiche.montant, read_only: 1 },
      { fieldtype: "Section Break", label: __("Règlement") },
      { fieldtype: "Check", fieldname: "fractionne",
        label: __("Paiement fractionné (plusieurs chèques, ou espèces + chèque…)") },
      { fieldtype: "Select", fieldname: "mode", label: __("Mode de paiement"),
        options: "Espèces\nChèque\nCarte de crédit\nVirement\nTraite bancaire", default: "Espèces", reqd: 1,
        depends_on: "eval:!doc.fractionne",
        onchange: () => { if (etat.apres_mode) etat.apres_mode(); } },
      // Virement, carte ou traite : « Payé depuis : Zitouna / BIAT », obligatoire, rien de choisi d'avance (16/12/2026).
      { fieldtype: "HTML", fieldname: "zone_banque_paiement",
        depends_on: 'eval:["Virement","Carte de crédit","Traite bancaire"].includes(doc.mode) && !doc.fractionne' },
      { fieldtype: "Column Break" },
      { fieldtype: "Data", fieldname: "n_cheque", label: __("N° de chèque (7 chiffres)"),
        depends_on: 'eval:["Chèque","Traite bancaire","Virement"].includes(doc.mode) && !doc.fractionne' },
      { fieldtype: "Select", fieldname: "banque", label: __("Banque"),
        depends_on: 'eval:doc.mode=="Chèque" && !doc.fractionne',
        onchange: () => { if (etat.apres_mode) etat.apres_mode(); } },
      { fieldtype: "Date", fieldname: "echeance", label: __("Échéance de la traite"),
        depends_on: 'eval:doc.mode=="Traite bancaire" && !doc.fractionne',
        mandatory_depends_on: 'eval:doc.mode=="Traite bancaire" && !doc.fractionne' },
      rcj_bouton_traite_depense(() => d, etat, fiche),
      { fieldtype: "HTML", fieldname: "zone_cheque" },
      { fieldtype: "HTML", fieldname: "zone_paiements" },
      rcj_champ_code_sans_photo('eval:doc.fractionne || ["Chèque","Traite bancaire"].includes(doc.mode)'),
    ],
    primary_action_label: __("💸 Enregistrer le paiement"),
    primary_action(v) {
      // La banque du règlement manque (ou ne va pas) : la ligne orange amène au champ.
      if (d.rcj_maj_bouton && d.rcj_maj_bouton.montrer()) return;
      const dispense = !!(v.code_sans_photo || "").trim();
      let paiements = null;
      if (v.fractionne) {
        paiements = rcj_collecter_paiements(etat, fiche.montant, dispense);
        if (!paiements) return;
      } else if (v.mode === "Chèque") {
        if (!/^\d{7}$/.test((v.n_cheque || "").trim())) {
          frappe.msgprint(__("Le numéro de chèque doit comporter exactement 7 chiffres."));
          return;
        }
        if (!v.banque) {
          frappe.msgprint(__("Pour un chèque, la banque est obligatoire."));
          return;
        }
        if (!etat.cheque && !dispense) {
          frappe.msgprint(__("Prenez la photo du chèque avant d'enregistrer (ou saisissez le code sans photo)."));
          return;
        }
      } else if (v.mode === "Traite bancaire") {
        if (!/^\d{4,20}$/.test((v.n_cheque || "").trim())) {
          frappe.msgprint(__("Le numéro de traite doit comporter de 4 à 20 chiffres."));
          return;
        }
        if (!v.echeance) {
          frappe.msgprint(__("Indiquez l'échéance de la traite."));
          return;
        }
        // L'échéance ne voyage que dans `paiements` : ligne unique.
        paiements = [{ mode: v.mode, montant: flt(fiche.montant), n_cheque: (v.n_cheque || "").trim(),
                       banque: etat.banque_paiement || null, echeance: v.echeance,
                       photo_cheque: etat.cheque || null, photo_cheque_nom: etat.cheque_nom || null }];
      }
      frappe.call({
        method: API + ".solder_depense",
        args: {
          fiche: fiche.name, date_reglement: v.date_reglement,
          // Virement, carte ou traite : la réponse « Payé depuis ». Le chèque porte sa banque.
          mode: v.mode, n_cheque: v.n_cheque,
          banque: RCJ_MODES_BANQUE_A_CHOISIR.includes(v.mode) ? (etat.banque_paiement || null) : v.banque,
          photo_cheque: !paiements && v.mode === "Chèque" ? etat.cheque : null,
          photo_cheque_nom: etat.cheque_nom,
          paiements: paiements ? JSON.stringify(paiements) : null,
          code_sans_photo: v.code_sans_photo || null,
        },
        freeze: true, freeze_message: __("Enregistrement du paiement…"),
        callback: (r) => {
          d.hide();
          rcj_afficher_avertissements(r.message);
          frappe.show_alert({
            message: __("Dépense payée — écriture {0}.", [r.message.name]),
            indicator: "green",
          });
          if (rapport && rapport._fetch) rapport._fetch();
        },
      });
    },
  });

  // photo du chèque (mode simple)
  const $zc = d.fields_dict.zone_cheque.$wrapper;
  $zc.html(`
    <div style="margin:4px 0">
      <button type="button" class="btn btn-default btn-sm rcj-ph-btn">📷 ${__("Photo du chèque")}</button>
      <span class="rcj-ph-nom text-muted" style="margin-left:8px"></span>
      <input type="file" accept="image/*" style="display:none">
    </div>`);
  const $input = $zc.find("input[type=file]");
  $zc.find(".rcj-ph-btn").on("click", () => $input.trigger("click"));
  $input.on("change", function () {
    const f = this.files && this.files[0];
    if (!f) return;
    const lecteur = new FileReader();
    lecteur.onload = () => {
      etat.cheque = lecteur.result;
      etat.cheque_nom = f.name;
      $zc.find(".rcj-ph-nom").text("✓ " + f.name);
      rcj_photo_piece_ajoutee(etat.cheque, etat.cheque_nom, d.get_value("mode"), (lu) => {
        if (lu.mode_propose && !(d.get_value("n_cheque") || "").trim()) d.set_value("mode", lu.mode_propose);
        if (lu.numero && !(d.get_value("n_cheque") || "").trim()) d.set_value("n_cheque", lu.numero);
        if (lu.banque) d.set_value("banque", lu.banque);
        if (lu.echeance && d.get_value("mode") === "Traite bancaire" && !d.get_value("echeance")) {
          d.set_value("echeance", lu.echeance);
        }
      }, () => flt(d.get_value("montant")));
    };
    lecteur.readAsDataURL(f);
  });
  const basculer_cheque = () =>
    $zc.toggle(["Chèque", "Traite bancaire"].includes(d.get_value("mode")) && !d.get_value("fractionne"));
  const maj_libelles_mode = () => {
    const mode = d.get_value("mode");
    d.set_df_property("n_cheque", "label",
      mode === "Traite bancaire" ? __("N° de traite")
        : mode === "Virement" ? __("Référence du virement (facultatif)")
          : __("N° de chèque (7 chiffres)"));
  };

  // La banque du règlement (16/12/2026) : même ligne orange que la dépense, tant qu'elle manque.
  d.rcj_maj_bouton = rcj_guider_bouton(d, () => rcj_obstacle_banque({
    mode: d.get_value("mode"), fractionne: !!d.get_value("fractionne"), banque_paiement: etat.banque_paiement,
    banque: d.get_value("banque"), lignes: etat.paiements }));
  const rendre_banque_paiement = () => {
    const $z = d.fields_dict.zone_banque_paiement.$wrapper;
    $z.html(rcj_html_choix_banque(etat.banque_paiement));
    $z.find(".rcj-banque-btn").on("click", (e) => {
      etat.banque_paiement = $(e.currentTarget).attr("data-banque");
      rendre_banque_paiement();
      d.rcj_maj_bouton();
    });
  };
  etat.apres_mode = () => { rcj_changement_mode(d, etat); rendre_banque_paiement(); d.rcj_maj_bouton(); };

  const rendre_paiements = rcj_zone_paiements(d, etat, () => flt(fiche.montant), null, fiche);
  d.fields_dict.mode.$input.on("change", () => { basculer_cheque(); maj_libelles_mode(); d.rcj_maj_bouton(); });
  d.fields_dict.fractionne.$input.on("change", () => { basculer_cheque(); rendre_paiements(); d.rcj_maj_bouton(); });

  frappe.call({
    method: "customization_app.caisse_encaissement_dettes.banques",
    callback: (r) => {
      etat.banques = r.message || [];
      d.set_df_property("banque", "options", [""].concat(etat.banques).join("\n"));
    },
  });

  d.show();
  rcj_masquer_code(d);
  basculer_cheque();
  rendre_banque_paiement();
  rendre_paiements();
  d.rcj_maj_bouton();
}


// ------------------------------------------------ aperçu pièce jointe (popup)

function rcj_apercu_url(url, titre) {
  if (!url) return;
  const esc = frappe.utils.escape_html;
  const d = new frappe.ui.Dialog({
    title: titre || __("📎 Justificatif"),
    size: "extra-large",
    fields: [{ fieldtype: "HTML", fieldname: "zone" }],
  });
  const est_pdf = /\.pdf($|\?)/i.test(url);
  d.fields_dict.zone.$wrapper.html(`
    ${est_pdf
      ? `<iframe src="${esc(url)}" style="width:100%;height:72vh;border:1px solid var(--border-color,#e4e8ee);border-radius:8px"></iframe>`
      : `<div style="text-align:center"><img src="${esc(url)}"
           style="max-width:100%;max-height:72vh;border:1px solid var(--border-color,#e4e8ee);border-radius:8px"></div>`}
    <div style="margin-top:6px;text-align:right">
      <a href="${esc(url)}" target="_blank">${__("Ouvrir dans un onglet")} ↗</a>
    </div>`);
  d.show();
}

// ------------------------------------ dépenses BL (toutes périodes, facture)

function rcj_depenses_bl(rapport) {
  const API = "customization_app.caisse_depenses";
  const esc = frappe.utils.escape_html;
  frappe.call({ method: API + ".depenses_bl" }).then((r) => {
    const rows = r.message || [];
    if (!rows.length) {
      frappe.msgprint(__("Aucune dépense sur bon de livraison."));
      return;
    }
    const etat = { facture: null, facture_nom: null };
    const sans_facture = rows.filter((f) => !f.numero_facture).length;
    const d = new frappe.ui.Dialog({
      title: __("📦 Dépenses sur BL ({0} — dont {1} sans facture)", [rows.length, sans_facture]),
      size: "extra-large",
      fields: [
        { fieldtype: "HTML", fieldname: "liste" },
        { fieldtype: "Section Break", label: __("🧾 Facture reçue (couvre les BL cochés)") },
        { fieldtype: "Data", fieldname: "numero_facture", label: __("N° de la facture"), reqd: 1 },
        { fieldtype: "Column Break" },
        { fieldtype: "Date", fieldname: "date_facture", label: __("Date de la facture") },
        { fieldtype: "Column Break" },
        { fieldtype: "HTML", fieldname: "zone_photo" },
      ],
      primary_action_label: __("🧾 Attacher la facture aux BL cochés"),
      primary_action(v) {
        const choisis = d.fields_dict.liste.$wrapper
          .find(".rcj-bl-choix:checked").map((_, el) => $(el).val()).get();
        if (!choisis.length) {
          frappe.msgprint(__("Cochez au moins un BL."));
          return;
        }
        if (!(v.numero_facture || "").trim()) {
          frappe.msgprint(__("Saisissez le numéro de la facture reçue."));
          return;
        }
        frappe.call({
          method: API + ".attacher_facture_bl",
          args: {
            fiches: JSON.stringify(choisis),
            numero_facture: v.numero_facture,
            date_facture: v.date_facture || null,
            photo_facture: etat.facture,
            photo_facture_nom: etat.facture_nom,
          },
          freeze: true, freeze_message: __("Rattachement de la facture…"),
          callback: (res) => {
            d.hide();
            frappe.show_alert({
              message: __("Facture n° {0} attachée à {1} BL. ✅",
                [v.numero_facture, (res.message.factures || []).length]),
              indicator: "green",
            }, 7);
            rcj_depenses_bl(rapport);   // rouvrir la liste mise à jour
          },
        });
      },
    });

    const maj_total = () => {
      let total = 0;
      d.fields_dict.liste.$wrapper.find(".rcj-bl-choix:checked").each((_, el) => {
        total += flt($(el).data("montant"));
      });
      d.fields_dict.liste.$wrapper.find(".rcj-bl-total").text(rcj_dt(total));
    };

    d.fields_dict.liste.$wrapper.html(`
      <div style="max-height:46vh;overflow-y:auto">
      <table class="table table-bordered" style="font-size:12.5px">
        <thead><tr>
          <th style="width:30px"><input type="checkbox" class="rcj-bl-tout" title="${__("Cocher les BL sans facture")}"></th>
          <th>${__("Date")}</th><th>${__("Description")}</th>
          <th>${__("Statut")}</th><th>${__("N° BL")}</th>
          <th>${__("Facture")}</th>
          <th style="text-align:right">${__("Montant")}</th><th>${__("Pièce")}</th>
        </tr></thead>
        <tbody>
          ${rows.map((f) => `
            <tr>
              <td><input type="checkbox" class="rcj-bl-choix" value="${esc(f.name)}"
                         data-montant="${f.montant}" data-sf="${f.numero_facture ? 0 : 1}"></td>
              <td style="white-space:nowrap">${esc(f.date || "")}</td>
              <td>${esc(f.description || "")}
                <div class="text-muted" style="font-size:11px">
                  <a href="/app/depense-a-payer/${encodeURIComponent(f.name)}" target="_blank">${esc(f.name)}</a>
                  ${f.journal_entry ? ` · <a href="/app/journal-entry/${encodeURIComponent(f.journal_entry)}" target="_blank">${esc(f.journal_entry)}</a>` : ""}
                </div></td>
              <td><span class="rcj-badge" style="${f.statut === "Payée"
                    ? "background:#f6ffed;color:#135200;border:1px solid #b7eb8f"
                    : "background:#fff1f0;color:#a8071a;border:1px solid #ffa39e"}">${esc(f.statut)}</span></td>
              <td>${esc(f.numero_bl || "")}</td>
              <td>${f.numero_facture
                    ? `<span class="rcj-badge" style="background:#e6f4ff;color:#0958d9;border:1px solid #91caff">🧾 ${esc(f.numero_facture)}</span>`
                    : `<span class="rcj-badge" style="background:#fff7e6;color:#ad6800;border:1px solid #ffd591">${__("sans facture")}</span>`}</td>
              <td style="text-align:right;font-weight:700">${rcj_dt(f.montant)}</td>
              <td style="text-align:center">${f.piece
                    ? `<a href="#" class="rcj-piece" data-url="${esc(f.piece)}" title="${__("Voir le justificatif")}">📎</a>`
                    : '<span style="opacity:.25">📎</span>'}</td>
            </tr>`).join("")}
        </tbody>
      </table></div>
      <div style="font-weight:700;margin-top:4px">${__("Total sélectionné")} :
        <span class="rcj-bl-total">0</span></div>
      <div class="text-muted" style="font-size:11px">
        ${__("Cochez le ou les BL couverts par la facture reçue : un seul = le BL devient la facture ; plusieurs = facture globale. Rien n'est modifié en comptabilité — la facture s'attache aux fiches et aux écritures comme preuve.")}
      </div>`);
    const $w = d.fields_dict.liste.$wrapper;
    $w.find(".rcj-bl-choix").on("change", maj_total);
    $w.find(".rcj-bl-tout").on("change", function () {
      $w.find('.rcj-bl-choix[data-sf="1"]').prop("checked", this.checked);
      maj_total();
    });
    $w.find(".rcj-piece").on("click", (e) => {
      e.preventDefault();
      rcj_apercu_url($(e.currentTarget).data("url"));
    });

    // photo / PDF de la facture reçue
    const $zp = d.fields_dict.zone_photo.$wrapper;
    $zp.html(`
      <div style="margin:4px 0">
        <button type="button" class="btn btn-default btn-sm rcj-ph-btn">📷 ${__("Photo ou PDF de la facture")}</button>
        <span class="rcj-ph-nom text-muted" style="margin-left:8px"></span>
        <input type="file" accept="image/*,application/pdf" style="display:none">
      </div>`);
    const $input = $zp.find("input[type=file]");
    $zp.find(".rcj-ph-btn").on("click", () => $input.trigger("click"));
    $input.on("change", function () {
      const f = this.files && this.files[0];
      if (!f) return;
      const lecteur = new FileReader();
      lecteur.onload = () => {
        etat.facture = lecteur.result;
        etat.facture_nom = f.name;
        $zp.find(".rcj-ph-nom").text("✓ " + f.name);
      };
      lecteur.readAsDataURL(f);
    });

    d.show();
  });
}


// ---------------------------------------- achats fournisseurs (fiches FAS)

function rcj_factures_a_payer(rapport) {
  const API = "customization_app.caisse_depenses";
  const esc = frappe.utils.escape_html;
  frappe.call({ method: API + ".factures_a_payer" }).then((r) => {
    const m = r.message || {};
    const factures = m.factures || [];
    const fiches = m.fiches || [];
    // Traites émises depuis la caisse, pas encore débitées par la banque (19/12/2026).
    const traites = m.traites || [];
    if (!factures.length && !fiches.length && !traites.length) {
      frappe.msgprint(__("Rien à payer côté fournisseurs. ✅"));
      return;
    }
    const d = new frappe.ui.Dialog({
      title: __("💸 Factures à payer ({0} factures · {1} captures)", [factures.length, fiches.length]),
      size: "extra-large",
      fields: [{ fieldtype: "HTML", fieldname: "liste" }],
      // Le bouton n'apparaît qu'avec au moins une facture cochée (cf. maj_selection).
      primary_action_label: __("💸 Payer"),
      primary_action() {
        const sel = selection();
        if (!sel.length) return;
        d.hide();
        rcj_reglement_fournisseur(sel[0].supplier, sel, rapport);
      },
    });
    // La sélection est PAR FOURNISSEUR : dès la première coche, les factures des
    // autres fournisseurs se grisent — un règlement ne peut porter que sur un seul
    // fournisseur (le serveur le refuse aussi).
    const selection = () =>
      d.fields_dict.liste.$wrapper.find(".rcj-fp-choix:checked").map((_i, el) => ({
        nom: $(el).attr("data-nom"),
        supplier: $(el).attr("data-supplier"),
        bill_no: $(el).attr("data-bill"),
        date: $(el).attr("data-date"),
        reste: flt($(el).attr("data-reste")),
      })).get();
    const maj_selection = () => {
      const $w = d.fields_dict.liste.$wrapper;
      const sel = selection();
      const fournisseur = sel.length ? sel[0].supplier : null;
      $w.find(".rcj-fp-choix").each(function () {
        const autre = !!fournisseur && $(this).attr("data-supplier") !== fournisseur;
        $(this).prop("disabled", autre);
        $(this).closest("tr").css("opacity", autre ? 0.45 : "");
      });
      const total = sel.reduce((s2, x) => s2 + x.reste, 0);
      $w.find(".rcj-fp-total").text(rcj_dt(total));
      const $btn = d.get_primary_btn();
      $btn.toggle(sel.length > 0);
      $btn.text(__("💸 Payer ({0}) — {1}", [sel.length, rcj_dt(total)]));
    };
    const total_encours = factures.reduce((s2, f) => s2 + flt(f.outstanding_amount), 0);
    const total_traites = traites.reduce((s2, t) => s2 + flt(t.montant), 0);
    const factures_traite = (t) => t.etat === "retirer"
      ? `<span class="rcj-badge" style="background:#fff1f0;color:#a8071a;border:1px solid #ffa39e">${__("écriture déjà annulée")}</span>`
      : (t.factures || []).map((f) => `${esc(f.bill_no || f.facture)} <span class="text-muted">(${rcj_dt(f.montant)})</span>`).join(", ");
    d.fields_dict.liste.$wrapper.html(`
      <div style="max-height:60vh;overflow-y:auto">
      ${factures.length ? `
      <div style="font-weight:700;margin-bottom:4px;color:#a8071a">
        🧾 ${__("Factures d’achat non soldées")} — ${__("encours")} : ${rcj_dt(total_encours)}</div>
      <table class="table table-bordered" style="font-size:12.5px">
        <thead><tr>
          <th style="width:30px" title="${__("Cochez les factures d’UN fournisseur à régler")}"></th>
          <th>${__("Date")}</th><th>${__("Fournisseur")}</th><th>${__("N° facture")}</th>
          <th>${__("Échéance")}</th>
          <th style="text-align:right">${__("Total")}</th>
          <th style="text-align:right">${__("Reste à payer")}</th>
          <th>${__("Pièce")}</th>
        </tr></thead>
        <tbody>
          ${factures.map((f) => `
            <tr>
              <td style="text-align:center"><input type="checkbox" class="rcj-fp-choix"
                    data-nom="${esc(f.name)}" data-supplier="${esc(f.supplier || "")}"
                    data-bill="${esc(f.bill_no || "")}" data-date="${esc(f.posting_date || "")}"
                    data-reste="${f.outstanding_amount}"></td>
              <td style="white-space:nowrap">${esc(f.posting_date || "")}
                <div class="text-muted" style="font-size:11px">
                  <a href="/app/purchase-invoice/${encodeURIComponent(f.name)}" target="_blank">${esc(f.name)}</a></div></td>
              <td>${esc(f.supplier || "")}</td>
              <td>${esc(f.bill_no || "")}</td>
              <td>${esc(f.due_date || "")}</td>
              <td style="text-align:right">${rcj_dt(f.montant)}</td>
              <td style="text-align:right;font-weight:700;color:#a8071a">${rcj_dt(f.outstanding_amount)}</td>
              <td style="text-align:center">${f.piece
                ? `<a href="#" class="rcj-piece" data-url="${esc(f.piece)}" title="${__("Voir le justificatif")}">📎</a>`
                : '<span style="opacity:.25">📎</span>'}</td>
            </tr>`).join("")}
        </tbody>
      </table>` : ""}
      ${fiches.length ? `
      <div style="font-weight:700;margin:8px 0 4px;color:#ad6800">
        📷 ${__("Captures caisse non payées (à comptabiliser)")}</div>
      <table class="table table-bordered" style="font-size:12.5px">
        <thead><tr>
          <th>${__("Date")}</th><th>${__("Fournisseur")}</th>
          <th>${__("N° facture / BL")}</th><th>${__("Mode")}</th>
          <th style="text-align:right">${__("Montant")}</th><th>${__("Pièce")}</th>
        </tr></thead>
        <tbody>
          ${fiches.map((f) => `
            <tr>
              <td style="white-space:nowrap">${esc(f.date || "")}
                <div class="text-muted" style="font-size:11px">
                  <a href="/app/facture-achat-a-saisir/${encodeURIComponent(f.name)}" target="_blank">${esc(f.name)}</a>
                  ${f.est_bl ? ' <span class="rcj-badge" style="background:#fff7e6;color:#ad6800;border:1px solid #ffd591">📦 BL</span>' : ""}</div></td>
              <td>${esc(f.fournisseur || f.supplier || "")}</td>
              <td>${esc(f.numero_facture || f.numero_bl || "")}</td>
              <td><span class="rcj-badge" style="background:#fff1f0;color:#a8071a;border:1px solid #ffa39e">${esc(f.mode_paiement || "")}</span></td>
              <td style="text-align:right;font-weight:700">${rcj_dt(f.montant)}</td>
              <td style="text-align:center">${f.piece
                ? `<a href="#" class="rcj-piece" data-url="${esc(f.piece)}">📎</a>`
                : '<span style="opacity:.25">📎</span>'}</td>
            </tr>`).join("")}
        </tbody>
      </table>` : ""}
      ${traites.length ? `
      <div style="font-weight:700;margin:8px 0 4px;color:#4a235a">
        📄 ${__("Traites émises en attente de débit")} — ${rcj_dt(total_traites)}
        <button type="button" class="btn btn-xs btn-default rcj-serie-imprimer" disabled>🖨 ${__("Imprimer la sélection")}</button></div>
      <table class="table table-bordered" style="font-size:12.5px">
        <thead><tr>
          <th>${__("Échéance")}</th><th>${__("Fournisseur")}</th><th>${__("Banque")}</th><th>${__("N° traite")}</th>
          <th>${__("Factures réglées")}</th>
          <th style="text-align:right">${__("Montant")}</th><th></th>
        </tr></thead>
        <tbody>
          ${traites.map((t, i) => `
            <tr>
              <td style="white-space:nowrap">${esc(t.echeance || "")}
                <div class="text-muted" style="font-size:11px">${t.journal_entry
                  ? `<a href="/app/journal-entry/${encodeURIComponent(t.journal_entry)}" target="_blank">${esc(t.journal_entry)}</a>` : ""}</div></td>
              <td>${esc(t.fournisseur || "")}</td>
              <td>${esc(t.banque || "")}</td>
              <td>${t.etat === "retirer" ? "" : `<input type="checkbox" class="rcj-serie-choix"
                aria-label="${__("Inclure dans la série")}" data-i="${i}">`} ${esc(t.numero || "")}</td>
              <td>${factures_traite(t)}</td>
              <td style="text-align:right;font-weight:700">${rcj_dt(t.montant)}</td>
              <td style="text-align:center;white-space:nowrap">
                ${t.etat === "retirer" ? "" : `<button type="button" class="btn btn-xs btn-default rcj-traite-imprimer" data-i="${i}">🖨 ${__("Imprimer")}</button>`}
                ${t.etat === "depense"
                ? `<span class="text-muted" style="font-size:11px">${__("dépense de caisse")}</span>`
                : `<button class="btn btn-xs btn-default rcj-traite-annuler" data-i="${i}">↩ ${__("Annuler")}</button>`}</td>
            </tr>`).join("")}
        </tbody>
      </table>
      <div class="text-muted" style="font-size:11px">
        ${__("« ↩ Annuler » annule la traite et son ordre de paiement : ses factures reviennent dans la liste, pour la refaire par « Payer ».")}
      </div>` : ""}
      </div>
      ${factures.length ? `
      <div style="font-weight:700;margin-top:4px">${__("Total sélectionné")} :
        <span class="rcj-fp-total">${rcj_dt(0)}</span></div>
      <div class="text-muted" style="font-size:11px">
        ${__("Cochez les factures à régler — d’UN SEUL fournisseur : les autres se grisent. Le règlement s’affecte de la facture la plus ancienne à la plus récente ; un paiement partiel laisse la plus récente partiellement due.")}
      </div>` : ""}`);
    const $w = d.fields_dict.liste.$wrapper;
    $w.find(".rcj-piece").on("click", (e) => {
      e.preventDefault();
      rcj_apercu_url($(e.currentTarget).data("url"));
    });
    $w.find(".rcj-fp-choix").on("change", maj_selection);
    const serie = () => $w.find(".rcj-serie-choix:checked").map((_, el) => traites[el.dataset.i]).get();
    $w.find(".rcj-serie-choix").on("change", () => {
      const [premiere] = serie();
      $w.find(".rcj-serie-imprimer").prop("disabled", !premiere);
      $w.find(".rcj-serie-choix").each(function () {
        const t = traites[this.dataset.i];
        this.disabled = !!premiere && t !== premiere && (!t.fournisseur || t.fournisseur !== premiere.fournisseur || t.banque !== premiere.banque);
      });
    });
    $w.find(".rcj-serie-imprimer").on("click", () => window.aw_traites.ordres(serie().map(t => t.ordre)));
    $w.find(".rcj-traite-imprimer").on("click", e => window.aw_traites.ordres([traites[e.currentTarget.dataset.i].ordre]));
    $w.find(".rcj-traite-annuler").on("click", (e) => {
      const t = traites[cint($(e.currentTarget).attr("data-i"))];
      if (!t) return;
      const question = t.etat === "retirer"
        ? __("L’écriture de la traite n° {0} ({1}, {2}) est déjà annulée. La retirer des traites en attente ?",
            [t.numero || "?", t.fournisseur || "?", rcj_dt(t.montant)])
        : __("Annuler la traite n° {0} de {1} ({2}, échéance {3}) ? Son écriture et son ordre de paiement sont annulés ; ses factures redeviennent à payer et vous pourrez refaire la traite par « Payer ».",
            [t.numero || "?", t.fournisseur || "?", rcj_dt(t.montant), t.echeance || "?"]);
      frappe.confirm(question, () => {
        frappe.call({
          method: API + ".annuler_traite", args: { ordre: t.ordre },
          freeze: true, freeze_message: __("Annulation de la traite…"),
        }).then((r2) => {
          const res = r2.message || {};
          frappe.show_alert({ message: __("Traite n° {0} annulée.", [res.numero || t.numero || "?"]), indicator: "green" });
          d.hide();
          if (rapport && rapport._fetch) rapport._fetch();
          rcj_factures_a_payer(rapport);     // la liste rechargée : les factures sont revenues
        });
      });
    });
    d.show();
    maj_selection();          // rien de coché : le bouton « Payer » reste caché
  });
}


// ── Règlement des factures d'achat sélectionnées ─────────────────────────────
// Le serveur (customization_app.caisse_depenses.payer_factures) affecte les
// pièces aux factures en FIFO — de la plus ancienne à la plus récente — et crée
// un document par pièce (écriture de journal pour la traite). Un chèque couvrant deux factures donne un
// paiement portant DEUX lignes de référence, jamais un paiement par facture.
// Ici on saisit les pièces (espèces, chèques, virements ou traites)
// et on plafonne leur total au reste à payer de la sélection.
function rcj_reglement_fournisseur(supplier, factures, rapport) {
  const API = "customization_app.caisse_depenses";
  // « Remise obtenue » / « Retour de produit » (19/12/2026) : la facture baisse SANS sortie d’argent,
  // le montant vient en moins des dépenses non déclarées. Ni pièce, ni banque, ni photo — une note.
  const SANS_PAIEMENT = ["Remise obtenue", "Retour de produit"];
  const MODES = ["Espèces", "Chèque", "Virement", "Traite bancaire"].concat(SANS_PAIEMENT);
  const esc = frappe.utils.escape_html;
  const total_sel = flt(factures.reduce((s, f) => s + flt(f.reste), 0), 3);
  const etat = {
    banques: [],
    // Le cas le plus fréquent reste à un clic : une ligne Espèces au reste à payer.
    paiements: [{ mode: "Espèces", montant: total_sel, n_piece: "", banque: "",
                  photo: null, photo_nom: null }],
  };
  let guide = null;   // la ligne orange de la banque (posée sous la fenêtre, cf. plus bas)

  const d = new frappe.ui.Dialog({
    title: __("💸 Payer {0} ({1} facture(s))", [supplier, factures.length]),
    size: "large",
    fields: [
      { fieldtype: "HTML", fieldname: "factures" },
      { fieldtype: "Section Break", label: __("Règlements") },
      { fieldtype: "HTML", fieldname: "paiements_zone" },
      rcj_champ_code_sans_photo(),
    ],
    primary_action_label: __("💸 Payer"),
    primary_action(v) {
      // La banque d'un virement / d'un chèque manque ou ne va pas : la ligne orange amène à la ligne.
      if (guide && guide.montrer()) return;
      const dispense = !!((v && v.code_sans_photo) || "").trim();
      if (!etat.paiements.length) {
        frappe.msgprint(__("Ajoutez au moins un règlement."));
        return;
      }
      const doublons = new Set();
      for (let i = 0; i < etat.paiements.length; i++) {
        const p = etat.paiements[i];
        const no = __("Règlement {0}", [i + 1]);
        const num = (p.n_piece || "").trim();
        if (!(p.montant > 0)) {
          frappe.msgprint(__("{0} : le montant doit être positif.", [no]));
          return;
        }
        if (p.mode === "Chèque") {
          if (!/^\d{7}$/.test(num)) {
            frappe.msgprint(__("{0} : le numéro de chèque doit comporter exactement 7 chiffres.", [no]));
            return;
          }
          if (!(p.banque || "").trim()) {
            frappe.msgprint(__("{0} : pour un chèque, la banque est obligatoire.", [no]));
            return;
          }
          if (!p.photo && !dispense) {
            frappe.msgprint(__("{0} : prenez la photo du chèque avant de payer (ou saisissez le code sans photo).", [no]));
            return;
          }
          const cle = num + "|" + p.banque;
          if (doublons.has(cle)) {
            frappe.msgprint(__("{0} : le chèque {1} ({2}) est saisi deux fois.", [no, num, p.banque]));
            return;
          }
          doublons.add(cle);
        }
        if (p.mode === "Traite bancaire") {
          if (!/^\d{4,20}$/.test(num)) {
            frappe.msgprint(__("{0} : le numéro de traite doit comporter de 4 à 20 chiffres.", [no]));
            return;
          }
          if (!p.echeance) {
            frappe.msgprint(__("{0} : indiquez l’échéance de la traite.", [no]));
            return;
          }
          if (!p.photo && !dispense) {
            frappe.msgprint(__("{0} : prenez la photo de la traite ou saisissez le code sans photo.", [no]));
            return;
          }
          if (doublons.has(num)) {
            frappe.msgprint(__("{0} : la traite {1} est saisie deux fois.", [no, num]));
            return;
          }
          doublons.add(num);
        }
        // Virement : la référence est exigée par ERPNext (paiement bancaire) ;
        // la photo, elle, reste facultative.
        if (p.mode === "Virement" && !num) {
          frappe.msgprint(__("{0} : la référence du virement est obligatoire.", [no]));
          return;
        }
        // La banque (16/12/2026) : « Payé depuis » du virement, Zitouna ou BIAT pour le chèque.
        const motif = rcj_motif_banque(p.mode, rcj_banque_de_ligne(p));
        if (motif) {
          frappe.msgprint(__("{0} : {1}", [no, motif]));
          return;
        }
      }
      const total = etat.paiements.reduce((s, p) => s + (p.montant || 0), 0);
      if (total > total_sel + 0.001) {
        frappe.msgprint(__("Le total des règlements dépasse le reste à payer des factures sélectionnées ({0}).",
          [rcj_dt(total_sel)]));
        return;
      }
      frappe.call({
        method: API + ".payer_factures",
        args: {
          supplier: supplier,
          factures: JSON.stringify(factures.map((f) => f.nom)),
          paiements: JSON.stringify(etat.paiements.map((p) => ({
            mode: p.mode, montant: p.montant, n_piece: p.n_piece,
            banque: rcj_banque_de_ligne(p),
            echeance: p.mode === "Traite bancaire" ? p.echeance : undefined,
            note: SANS_PAIEMENT.includes(p.mode) ? (p.note || "") : undefined,
            photo: p.photo, photo_nom: p.photo_nom }))),
          code_sans_photo: (v && v.code_sans_photo) || null,
        },
        freeze: true, freeze_message: __("Règlement des factures…"),
        callback: (r) => { rcj_afficher_avertissements(r.message); resultat(r.message); },
      });
    },
  });

  d.fields_dict.factures.$wrapper.html(`
    <div style="overflow-x:auto">
    <table class="table table-bordered" style="font-size:12px;margin-bottom:4px">
      <thead><tr><th>${__("Facture")}</th><th>${__("Date")}</th>
                 <th>${__("N° fournisseur")}</th>
                 <th style="text-align:right">${__("Reste à payer")}</th></tr></thead>
      <tbody>${factures.map((f) => `
        <tr><td>${esc(f.nom)}</td><td>${esc(f.date || "")}</td>
            <td>${esc(f.bill_no || "")}</td>
            <td style="text-align:right">${rcj_dt(f.reste)}</td></tr>`).join("")}
      </tbody>
      <tfoot><tr><th colspan="3">${__("Total à régler")}</th>
                 <th style="text-align:right">${rcj_dt(total_sel)}</th></tr></tfoot>
    </table></div>`);

  // Les lignes de règlement : mode, montant, n° de pièce (chèque) ou référence
  // (virement), banque et photo PAR PIÈCE — même saisie que l'encaissement des
  // dettes, pour que la caisse n'ait qu'un seul geste à apprendre.
  function render_paiements() {
    const $z = d.fields_dict.paiements_zone.$wrapper;
    const opts_banque = (b) => [""].concat(etat.banques).map((x) =>
      `<option ${x === b ? "selected" : ""}>${esc(x)}</option>`).join("");
    const lignes = etat.paiements.map((p, i) => {
      const sans = SANS_PAIEMENT.includes(p.mode);
      const piece = p.mode !== "Espèces" && !sans;
      const traite = p.mode === "Traite bancaire";
      return `
      <tr data-i="${i}">
        <td><select class="form-control input-sm rcj-r-mode">${MODES.map((m) =>
          `<option ${m === p.mode ? "selected" : ""}>${m}</option>`).join("")}</select></td>
        <td><input type="number" step="0.001" min="0" class="form-control input-sm rcj-r-montant"
                   value="${p.montant || ""}"></td>
        <td>${sans ? `<input type="text" autocomplete="off" maxlength="140" class="form-control input-sm rcj-r-note"
                   placeholder="${__("Note (facultative)")}" value="${esc(p.note || "")}">`
          : piece ? `<input type="text" autocomplete="off" class="form-control input-sm rcj-r-numero"
                   placeholder="${traite ? __("N° de traite") : p.mode === "Chèque" ? __("7 chiffres") : __("Référence")}"
                   ${traite ? 'inputmode="numeric" maxlength="20"' : ""}
                   value="${esc(p.n_piece || "")}">` : "—"}</td>
        <td>${p.mode === "Chèque" ? `<select class="form-control input-sm rcj-r-banque">${
                   opts_banque(p.banque)}</select>`
          : p.mode === "Virement" ? rcj_html_choix_banque(p.banque_paiement, true)
          : traite ? `${__("Payé depuis :")}${rcj_html_choix_banque(p.banque_paiement, true)}${__("Échéance")}
            <input type="date" class="form-control input-sm rcj-r-echeance" required
                   aria-label="${__("Échéance de la traite")}" value="${esc(p.echeance || "")}">`
          : sans ? `<span class="text-muted" style="font-size:11px">${__("sans sortie d’argent")}</span>` : "—"}</td>
        <td style="white-space:nowrap">${piece ? `
          <button type="button" class="btn btn-default btn-xs rcj-r-photo">📷</button>
          <span class="text-muted" style="font-size:11px">${p.photo
            ? `<a href="#" class="rcj-r-voir">✓ ${esc(p.photo_nom || "photo")}</a>`
            : (p.mode === "Chèque" || traite ? __("requise") : __("facultative"))}</span>
          <input type="file" accept="image/*,application/pdf" style="display:none">` : "—"}</td>
        <td><button type="button" class="btn btn-default btn-xs rcj-r-suppr">✕</button></td>
      </tr>`;
    }).join("");
    $z.html(`
      <div style="overflow-x:auto">
      <table class="table table-bordered" style="font-size:12px;margin:4px 0 6px">
        <thead><tr><th style="min-width:130px">${__("Mode")}</th>
                   <th style="min-width:110px;text-align:right">${__("Montant")}</th>
                   <th style="min-width:120px">${__("N° / référence")}</th>
                   <th style="min-width:160px">${__("Banque")}</th>
                   <th>${__("Photo")}</th><th></th></tr></thead>
        <tbody>${lignes}</tbody>
      </table></div>
      <button type="button" class="btn btn-default btn-sm rcj-r-ajouter">＋ ${
        __("Ajouter un paiement")}</button>
      ${rcj_bouton_serie_traites(etat.paiements)}
      <span class="rcj-r-total text-muted" style="margin-left:12px"></span>
      ${etat.paiements.some((p) => SANS_PAIEMENT.includes(p.mode)) ? `
      <div class="text-muted" style="font-size:11px;margin-top:6px">
        ${__("« Remise obtenue » / « Retour de produit » : aucune sortie d’argent. La facture est diminuée de ce montant, qui vient en moins des dépenses non déclarées. Un retour de produit ne sort pas le stock : faites la sortie à part.")}
      </div>` : ""}`);

    const ligne_de = (el) => etat.paiements[parseInt($(el).closest("tr").attr("data-i"), 10)];
    $z.find(".rcj-r-mode").on("change", function () {
      const p = ligne_de(this);
      const mode = $(this).val();
      if (p.mode === "Traite bancaire" || mode === "Traite bancaire") {
        Object.assign(p, { n_piece: "", banque: "", banque_paiement: "",
                           echeance: "", photo: null, photo_nom: null });
      }
      if (SANS_PAIEMENT.includes(mode)) {
        Object.assign(p, { n_piece: "", banque: "", banque_paiement: "", echeance: "", photo: null, photo_nom: null });
      }
      p.mode = mode;
      render_paiements();          // les colonnes n°/banque/photo suivent le mode
    });
    $z.find(".rcj-r-montant").on("input", function () {
      const p = ligne_de(this);
      p.montant = parseFloat($(this).val()) || 0;
      p.montant_saisi = p.montant > 0;
      maj_total();
    });
    $z.find(".rcj-r-numero").on("input", function () { ligne_de(this).n_piece = $(this).val(); });
    $z.find(".rcj-r-note").on("input", function () { ligne_de(this).note = $(this).val(); });
    $z.find(".rcj-r-echeance").on("change", function () { ligne_de(this).echeance = $(this).val(); });
    $z.find(".rcj-r-banque").on("change", function () { ligne_de(this).banque = $(this).val(); if (guide) guide(); });
    // Virement : « Payé depuis » de CETTE ligne (16/12/2026), obligatoire, rien de choisi d'avance.
    $z.find(".rcj-banque-btn").on("click", function () {
      ligne_de(this).banque_paiement = $(this).attr("data-banque");
      render_paiements();
    });
    $z.find(".rcj-r-photo").on("click", function () {
      $(this).closest("td").find("input[type=file]").trigger("click");
    });
    $z.find(".rcj-r-voir").on("click", function (e) {
      e.preventDefault();
      const p = ligne_de(this);
      rcj_apercu_fichier(p.photo, p.photo_nom);
    });
    $z.find("input[type=file]").on("change", function () {
      const f = this.files && this.files[0];
      if (!f) return;
      const p = ligne_de(this);
      const lecteur = new FileReader();
      lecteur.onload = () => {
        p.photo = lecteur.result; p.photo_nom = f.name; render_paiements();
        rcj_photo_piece_ajoutee(p.photo, p.photo_nom, p.mode, (lu) => {
          if (MODES.includes(lu.mode_propose) && !(p.n_piece || "").trim()) {
            if (p.mode !== lu.mode_propose) p.banque_paiement = "";
            p.mode = lu.mode_propose;
          }
          if (lu.numero) p.n_piece = lu.numero;
          if (p.mode === "Traite bancaire") {
            p.banque = "";
            if (lu.echeance && !p.echeance) p.echeance = lu.echeance;
          } else if (lu.banque) p.banque = lu.banque;
          if (lu.montant && (!(p.montant > 0) || (p.mode === "Traite bancaire" && !p.montant_saisi))) {
            p.montant = lu.montant;
          }
          render_paiements();
        }, () => flt(p.montant));
      };
      lecteur.readAsDataURL(f);
    });
    $z.find(".rcj-r-suppr").on("click", function () {
      etat.paiements.splice(parseInt($(this).closest("tr").attr("data-i"), 10), 1);
      render_paiements();
    });
    $z.find(".rcj-imprimer-traites").on("click", e =>
      window.aw_traites.fournisseur(supplier, rcj_serie_traites(etat.paiements, e.currentTarget)));
    $z.find(".rcj-r-ajouter").on("click", () => {
      // Une pièce supplémentaire est presque toujours un chèque.
      etat.paiements.push({ mode: "Chèque", montant: 0, n_piece: "", banque: "",
                            photo: null, photo_nom: null });
      render_paiements();
    });
    maj_total();
    if (guide) guide();
  }

  function maj_total() {
    const total = etat.paiements.reduce((s, p) => s + (p.montant || 0), 0);
    const $t = d.fields_dict.paiements_zone.$wrapper.find(".rcj-r-total");
    $t.html(__("Total réglé : {0} / à payer : {1}",
      [rcj_dt(total), rcj_dt(total_sel)]));
    $t.css("color", total > total_sel + 0.001 ? "#c0392b" : "");
  }

  // Le règlement est FAIT quand on arrive ici : on rend compte des paiements
  // créés, de ce que chacun a soldé, et de ce qui reste dû.
  function resultat(res) {
    d.hide();
    const pieces = (res.pieces || []).map((p) => `
      <tr><td>${esc(p.payment_entry || p.journal_entry)}</td>
          <td>${esc(p.mode || "")}${p.piece ? " n° " + esc(p.piece) : ""}${
            p.sans_paiement ? " · " + __("sans sortie d’argent") + (p.note ? " — " + esc(p.note) : "") : ""}${
            p.banque ? " (" + esc(p.banque) + ")" : ""}${
            p.echeance ? " · " + __("Échéance") + " " + esc(frappe.datetime.str_to_user(p.echeance)) : ""}</td>
          <td>${(p.references || []).map((x) =>
            `${esc(x.facture)} : ${rcj_dt(x.montant)}`).join("<br>")}</td>
          <td style="text-align:right">${rcj_dt(p.montant)}</td></tr>`).join("");
    const restes = (res.factures || []).filter((f) => f.reste_apres > 0.001).map((f) =>
      `<li>${esc(f.facture)} : ${rcj_dt(f.reste_apres)}</li>`).join("");
    frappe.msgprint({
      title: __("Factures réglées ({0})", [supplier]),
      indicator: "green",
      message: `
        <p>${__("Total réglé {0} — une pièce = un paiement, réparti de la facture la plus ancienne à la plus récente :",
          [rcj_dt(res.total_paiements)])}</p>
        <div style="overflow-x:auto"><table class="table table-bordered" style="font-size:12px">
          <thead><tr><th>${__("Paiement")}</th><th>${__("Pièce")}</th>
                     <th>${__("Factures soldées")}</th>
                     <th style="text-align:right">${__("Montant")}</th></tr></thead>
          <tbody>${pieces}</tbody></table></div>
        ${restes ? `<p class="text-muted">${__("Reste dû après ce règlement :")}</p>
          <ul style="margin-left:18px">${restes}</ul>` : ""}`,
    });
    frappe.show_alert({
      message: __("{0} paiement(s) créé(s) pour {1}.", [(res.pieces || []).length, supplier]),
      indicator: "green",
    });
    // La caisse reflète le règlement sans geste supplémentaire (la part espèces
    // entre dans les dépenses du jour).
    if (rapport && rapport._fetch) rapport._fetch();
  }

  // La banque de chaque règlement (16/12/2026) : même ligne orange que la dépense, tant qu'elle manque.
  guide = rcj_guider_bouton(d, () => rcj_obstacle_banque(
    { fractionne: true, lignes: etat.paiements }, (i) => `tr[data-i="${i}"]`));

  // La MÊME liste de banques que l'encaissement des dettes — une seule source.
  frappe.call({
    method: "customization_app.caisse_encaissement_dettes.banques",
    callback: (r) => {
      etat.banques = r.message || [];
      render_paiements();
    },
  });

  d.show();
  rcj_masquer_code(d);
  render_paiements();
}

function rcj_factures_sans_justif() {
  const API = "customization_app.caisse_depenses";
  const esc = frappe.utils.escape_html;
  frappe.call({ method: API + ".factures_sans_justificatif" }).then((r) => {
    const rows = r.message || [];
    if (!rows.length) {
      frappe.msgprint(__("Toutes les factures d’achat depuis le 01-01-2026 ont un justificatif. ✅"));
      return;
    }
    const d = new frappe.ui.Dialog({
      title: __("🗂 Factures sans justificatifs ({0})", [rows.length]),
      size: "extra-large",
      fields: [{ fieldtype: "HTML", fieldname: "liste" }],
    });
    d.fields_dict.liste.$wrapper.html(`
      <div style="max-height:60vh;overflow-y:auto">
      <table class="table table-bordered" style="font-size:12.5px">
        <thead><tr>
          <th>${__("Date")}</th><th>${__("Facture")}</th><th>${__("Fournisseur")}</th>
          <th>${__("N° fournisseur")}</th>
          <th style="text-align:right">${__("Total")}</th>
          <th style="text-align:right">${__("Reste à payer")}</th>
        </tr></thead>
        <tbody>
          ${rows.map((f) => `
            <tr>
              <td style="white-space:nowrap">${esc(f.posting_date || "")}</td>
              <td><a href="/app/purchase-invoice/${encodeURIComponent(f.name)}" target="_blank">${esc(f.name)}</a></td>
              <td>${esc(f.supplier || "")}</td>
              <td>${esc(f.bill_no || "")}</td>
              <td style="text-align:right">${rcj_dt(f.rounded_total || f.grand_total)}</td>
              <td style="text-align:right">${rcj_dt(f.outstanding_amount)}</td>
            </tr>`).join("")}
        </tbody>
      </table></div>
      <div class="text-muted" style="font-size:11px">
        ${__("Ouvre la facture et joins le scan (ou capture-la en caisse : l’appariement par n° copiera le justificatif automatiquement).")}
      </div>`);
    d.show();
  });
}

function rcj_factures_bl(rapport) {
  const API = "customization_app.caisse_depenses";
  const esc = frappe.utils.escape_html;
  frappe.call({ method: API + ".factures_bl" }).then((r) => {
    const rows = r.message || [];
    if (!rows.length) {
      frappe.msgprint(__("Aucun achat sur bon de livraison."));
      return;
    }
    const sans_cmd = rows.filter((f) => !f.purchase_order && f.statut === "À saisir").length;
    const d = new frappe.ui.Dialog({
      title: __("📦 Achats sur BL ({0} — dont {1} sans commande)", [rows.length, sans_cmd]),
      size: "extra-large",
      fields: [{ fieldtype: "HTML", fieldname: "liste" }],
      primary_action_label: __("🧾 Créer la facture depuis les commandes cochées"),
      primary_action() {
        const choisis = d.fields_dict.liste.$wrapper
          .find(".rcj-fbl-choix:checked").map((_, el) => $(el).val()).get();
        if (!choisis.length) {
          frappe.msgprint(__("Cochez au moins un BL dont la commande est soumise."));
          return;
        }
        frappe.call({
          method: API + ".creer_facture_depuis_commandes",
          args: { fiches: JSON.stringify(choisis) },
          freeze: true, freeze_message: __("Création de la facture depuis les commandes…"),
          callback: (res) => {
            d.hide();
            frappe.show_alert({
              message: __("Facture {0} créée depuis {1} commande(s) — complétez le n° fournisseur puis soumettez.",
                [res.message.purchase_invoice, (res.message.commandes || []).length]),
              indicator: "green",
            }, 8);
            frappe.set_route("Form", "Purchase Invoice", res.message.purchase_invoice);
          },
        });
      },
    });
    const maj_total = () => {
      let total = 0;
      d.fields_dict.liste.$wrapper.find(".rcj-fbl-choix:checked").each((_, el) => {
        total += flt($(el).data("montant"));
      });
      d.fields_dict.liste.$wrapper.find(".rcj-fbl-total").text(rcj_dt(total));
    };
    d.fields_dict.liste.$wrapper.html(`
      <div style="max-height:52vh;overflow-y:auto">
      <table class="table table-bordered" style="font-size:12.5px">
        <thead><tr>
          <th style="width:30px" title="${__("Cochables : BL avec commande soumise, sans facture")}"></th>
          <th>${__("Date")}</th><th>${__("Fournisseur")}</th><th>${__("N° BL")}</th>
          <th>${__("Statut")}</th><th>${__("Payé")}</th>
          <th style="text-align:right">${__("Montant")}</th>
          <th>${__("Commande")}</th><th>${__("Facture")}</th><th>${__("Pièce")}</th>
        </tr></thead>
        <tbody>
          ${rows.map((f) => `
            <tr>
              <td>${f.purchase_order && f.po_docstatus === 1 && !f.purchase_invoice && f.statut === "À saisir"
                    ? `<input type="checkbox" class="rcj-fbl-choix" value="${esc(f.name)}" data-montant="${f.montant}">`
                    : ""}</td>
              <td style="white-space:nowrap">${esc(f.date || "")}
                <div class="text-muted" style="font-size:11px">
                  <a href="/app/facture-achat-a-saisir/${encodeURIComponent(f.name)}" target="_blank">${esc(f.name)}</a></div></td>
              <td>${esc(f.fournisseur || f.supplier || "")}</td>
              <td>${esc(f.numero_bl || "")}</td>
              <td><span class="rcj-badge" style="${f.statut === "Saisie"
                    ? "background:#f6ffed;color:#135200;border:1px solid #b7eb8f"
                    : "background:#fff7e6;color:#ad6800;border:1px solid #ffd591"}">${esc(f.statut)}</span></td>
              <td>${f.mode_paiement === "Pas payé" ? "—" : esc(f.mode_paiement || "")}</td>
              <td style="text-align:right;font-weight:700">${rcj_dt(f.montant)}</td>
              <td>${f.purchase_order
                    ? `<a href="/app/purchase-order/${encodeURIComponent(f.purchase_order)}" target="_blank">${esc(f.purchase_order)}</a>
                       ${f.po_docstatus !== 1 ? ` <span class="rcj-badge" style="background:#fff7e6;color:#ad6800;border:1px solid #ffd591">${__("brouillon — à soumettre")}</span>` : ""}`
                    : (f.statut === "À saisir"
                        ? `<button class="btn btn-warning btn-xs rcj-creer-cmd"
                                   data-fiche="${esc(f.name)}" data-supplier="${esc(f.supplier || "")}">➕ ${__("Commande")}</button>`
                        : "—")}</td>
              <td>${f.purchase_invoice
                    ? `<a href="/app/purchase-invoice/${encodeURIComponent(f.purchase_invoice)}" target="_blank">${esc(f.purchase_invoice)}</a>`
                    : `<span class="rcj-badge" style="background:#fff7e6;color:#ad6800;border:1px solid #ffd591">${__("sans facture")}</span>`}</td>
              <td style="text-align:center">${f.piece
                    ? `<a href="#" class="rcj-piece" data-url="${esc(f.piece)}">📎</a>`
                    : '<span style="opacity:.25">📎</span>'}</td>
            </tr>`).join("")}
        </tbody>
      </table></div>
      <div style="font-weight:700;margin-top:4px">${__("Total sélectionné")} :
        <span class="rcj-fbl-total">0</span></div>
      <div class="text-muted" style="font-size:11px">
        ${__("Chaîne : BL capturé → « ➕ Commande » (le comptable saisit les articles ; à la SOUMISSION de la commande, l’avance de caisse devient un paiement lié) → cochez une ou plusieurs commandes du même fournisseur → « Créer la facture » : les avances suivent et s’allouent à la facture.")}
      </div>`);
    const $w = d.fields_dict.liste.$wrapper;
    $w.find(".rcj-fbl-choix").on("change", maj_total);
    $w.find(".rcj-piece").on("click", (e) => {
      e.preventDefault();
      rcj_apercu_url($(e.currentTarget).data("url"));
    });
    $w.find(".rcj-creer-cmd").on("click", (e) => {
      const fiche = $(e.currentTarget).data("fiche");
      const supplier = $(e.currentTarget).data("supplier");
      d.hide();
      // la commande s ouvre pré-remplie ; à l enregistrement le hook serveur lie
      // la fiche, et à la SOUMISSION l avance devient un paiement de la commande.
      frappe.new_doc("Purchase Order", {
        supplier: supplier,
        custom_fiche_caisse: fiche,
      });
    });
    d.show();
  });
}
