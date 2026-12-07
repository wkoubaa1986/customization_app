frappe.pages["retenue-source-vente"].on_page_load = function (wrapper) {
  frappe.ui.make_app_page({
    parent: wrapper,
    title: "Retenue à la source — Ventes",
    single_column: true,
  });
  $(wrapper).find(".layout-main-section").html(
    frappe.render_template("retenue_source_vente", {})
  );
  new RetenueSourceVente(wrapper);
};

// Rendu pur : montants, taux et agrégats viennent du backend
// customization_app.retenue_source.get_data.

const RSV_DOCTYPE_LABELS = {
  "Sales Invoice": "Facture de vente",
  "Payment Entry": "Écriture de paiement",
  Customer: "Client",
};

const RSV_PREVIEW_FIELDS = {
  "Sales Invoice": [
    ["status", "Statut", "badge"],
    ["customer_name", "Client"],
    ["posting_date", "Date", "date"],
    ["due_date", "Échéance", "date"],
    ["grand_total", "Total TTC", "currency"],
    ["outstanding_amount", "Restant dû", "currency"],
  ],
  "Payment Entry": [
    ["status", "Statut", "badge"],
    ["party_name", "Client"],
    ["posting_date", "Date", "date"],
    ["mode_of_payment", "Mode de paiement"],
    ["paid_amount", "Montant", "currency"],
    ["paid_to", "Compte encaissé"],
    ["reference_no", "Référence"],
    ["reference_date", "Date référence", "date"],
  ],
  Customer: [
    ["customer_name", "Nom"],
    ["tax_id", "Matricule fiscale"],
    ["mobile_no", "Mobile"],
    ["email_id", "E-mail"],
    ["customer_group", "Groupe"],
  ],
};

const RSV_SI_STATUS_CLASS = {
  Paid: "st-green",
  "Partly Paid": "st-orange",
  Unpaid: "st-red",
  Overdue: "st-red",
  Return: "st-gray",
  "Credit Note Issued": "st-gray",
  Cancelled: "st-gray",
};

const RSV_IMG_EXT = ["png", "jpg", "jpeg", "gif", "webp", "bmp", "svg"];

class RetenueSourceVente {
  constructor(wrapper) {
    this.$root = $(wrapper).find(".rsv-page");
    this._data = null;
    // 👤 « Relancé par » : qui réclame le certificat de chaque client (Config Prime, onglet « Suivi des
    // paiements », ou client affecté à la main). `_qui` : null = tout le monde, "" = personne.
    this._qui = null;
    this._personnes = {};
    this._peut_affecter = false;
    this._init_defaults();
    this._bind();
    this._fetch();
    // Le bloc « Mes appels par priorité » ouvre directement l'onglet « À réclamer » (file du mardi).
    const tab = (frappe.route_options || {}).tab;
    if (tab) {
      frappe.route_options = null;
      this._switch_tab(tab);
    }
  }

  _init_defaults() {
    // Par défaut : l'année civile en cours complète.
    const year = frappe.datetime.get_today().slice(0, 4);
    this.$root.find("#rsv-from").val(`${year}-01-01`);
    this.$root.find("#rsv-to").val(`${year}-12-31`);
  }

  _dates() {
    return {
      from_date: this.$root.find("#rsv-from").val() || null,
      to_date: this.$root.find("#rsv-to").val() || null,
    };
  }

  _switch_tab(tab) {
    this.$root.find(".rsv-tab").removeClass("active");
    this.$root.find(`.rsv-tab[data-tab="${tab}"]`).addClass("active");
    this.$root.find("[data-pane]").hide();
    const $pane = this.$root.find(`[data-pane="${tab}"]`).show();
    // La barre de relance ne concerne que les factures : l'afficher au-dessus des certificats
    // laisserait croire qu'elle relance les declarants.
    this.$root.find("[data-action='relance'], [data-action='toggle-all'], [data-action='excel']")
      .toggle(tab === "factures");
    this.$root.find("[data-role='qui']").toggle(tab !== "certificats");
    if (tab === "reclamer") return this._load_reclamer();
    if (tab !== "certificats") return;
    if (this._certs) return this._certs.refresh();
    // ⚠️ PAS `frappe.require` AVEC UN « ?v= ». Son `assets.extn()` prend ce qui suit le « ? » :
    // « …certificats_ras.js?v=123 » lui donne l'extension « v=123 », `_handlers[...]` vaut alors
    // undefined et l'exception tue le callback — la classe n'est jamais définie et l'onglet reste
    // figé, sans message. Constaté en réel.
    //
    // `$.getScript` ajoute lui-même un paramètre anti-cache : ce fichier est servi par symlink,
    // sans passer par `bench build`, donc sans version dans l'URL — le navigateur gardait sa copie
    // et l'onglet affichait un ancien écran des heures après la correction.
    $.getScript("/assets/bank_retenue_sync/js/certificats_ras.js")
      .done(() => {
        this._certs = new window.CertificatsRAS($pane);
      })
      .fail(() => {
        // Un onglet qui ne se charge pas doit le DIRE : c'est le silence qui a coûté le plus cher.
        $pane.html(
          `<div class="rsv-inv" style="padding:18px;text-align:center;color:var(--rsv-loss)">${__(
            "Impossible de charger l'onglet Certificats TEJ. Rechargez la page (Ctrl+Maj+R)."
          )}</div>`
        );
      });
  }

  _bind() {
    this.$root.find("[data-action='refresh']").on("click", () => this._fetch());
    this.$root.find("#rsv-from, #rsv-to").on("change", () => this._fetch());
    this.$root.find("[data-action='print']").on("click", () => window.print());
    this.$root.find("#rsv-qui").on("change", (e) => {
      const v = $(e.currentTarget).val() || "";
      this._qui = v === "" ? null : v === "__personne__" ? "" : v;
      if (this._data) this._render();
      if (this._reclamer) this._render_reclamer(this.$root.find("[data-pane='reclamer']"), this._reclamer);
    });
    this.$root.on("click", ".rsv-qui-edit, .rsv-affecter", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const $b = $(e.currentTarget);
      this._affecter($b.attr("data-customer"), $b.attr("data-customer-name"), $b.attr("data-qui"), $b.attr("data-main") === "1");
    });
    this.$root.find("[data-action='excel']").on("click", () => {
      const d = this._dates();
      window.open(
        `/api/method/customization_app.retenue_source.download_excel?from_date=${encodeURIComponent(d.from_date || "")}&to_date=${encodeURIComponent(d.to_date || "")}`
      );
    });
    this.$root.find("[data-action='toggle-all']").on("click", (e) => {
      const $invs = this.$root.find(".rsv-inv");
      const any_closed = $invs.not(".open").length > 0;
      $invs.toggleClass("open", any_closed);
      $(e.currentTarget).text(any_closed ? "Tout replier" : "Tout déplier");
    });
    this.$root.on("click", ".rsv-inv-head", (e) => {
      if ($(e.target).closest("a").length) return;
      $(e.currentTarget).closest(".rsv-inv").toggleClass("open");
    });
    this.$root.on("click", "a[data-preview]", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const $el = $(e.currentTarget);
      this._preview($el.attr("data-doctype"), $el.attr("data-name"));
    });
    this.$root.on("click", ".rsv-att", (e) => {
      const $el = $(e.currentTarget);
      this._open_attachment($el.attr("data-url"), $el.attr("data-fname"), $el.attr("data-ext"));
    });
    this.$root.find("[data-action='relance']").on("click", () => this._open_relance_dialog(null));
    // Onglet « Certificats TEJ » : servi par bank_retenue_sync, charge a la premiere ouverture
    // seulement — il interroge le portail, inutile de le payer quand on vient lire les factures.
    this.$root.on("click", ".rsv-tab", (e) => this._switch_tab($(e.currentTarget).data("tab")));
    this.$root.on("click", ".rsv-relance-one", (e) =>
      this._open_relance_dialog([$(e.currentTarget).attr("data-customer")]));
    this.$root.on("click", ".rsv-tel", (e) =>
      this._relance_telephone($(e.currentTarget).attr("data-customer"),
                              $(e.currentTarget).attr("data-customer-name")));
    this.$root.on("click", ".rsv-histo", (e) =>
      this._show_historique($(e.currentTarget).attr("data-customer"),
                            $(e.currentTarget).attr("data-customer-name")));
  }

  // ---------------------------------------------------------------
  //  Relances certificats RAS (même mécanique que Relance Paiements)
  // ---------------------------------------------------------------
  _open_relance_dialog(customers) {
    const args = this._dates();
    if (customers) args.customers = JSON.stringify(customers);
    frappe.call({
      method: "customization_app.retenue_source.preparer_relances",
      args,
      freeze: true,
      freeze_message: __("Préparation des messages…"),
      callback: (r) => {
        const msgs = r.message || [];
        if (!msgs.length) {
          frappe.msgprint(__("Aucun certificat manquant à relancer sur la période."));
          return;
        }
        this._show_relance_dialog(msgs);
      },
    });
  }

  _show_relance_dialog(msgs) {
    const esc = frappe.utils.escape_html;
    const d = new frappe.ui.Dialog({
      title: __("Relance certificats — {0} client(s)", [msgs.length]),
      size: "large",
      fields: [
        {
          fieldname: "channel",
          label: __("Canal"),
          fieldtype: "Select",
          options: [
            { value: "sms", label: __("SMS") },
            { value: "email", label: __("Email") },
            { value: "both", label: __("SMS + Email") },
          ],
          default: "both",
          reqd: 1,
        },
        { fieldname: "cards", fieldtype: "HTML" },
      ],
      primary_action_label: __("Envoyer"),
      primary_action: () => this._send_relance(d, msgs),
    });

    const $wrap = d.fields_dict.cards.$wrapper;
    const contactBadge = (m, channel) => {
      const sms = m.telephone
        ? `📱 ${esc(m.telephone)}`
        : `<span style="color:var(--rsv-loss,#dc2626)">📱 téléphone manquant</span>`;
      const email = m.email
        ? `✉️ ${esc(m.email)}`
        : `<span style="color:var(--rsv-loss,#dc2626)">✉️ email manquant</span>`;
      if (channel === "sms") return sms;
      if (channel === "email") return email;
      return `${sms} &nbsp; ${email}`;
    };
    const renderCards = () => {
      const channel = d.get_value("channel");
      $wrap.html(msgs.map((m, i) => `
        <div class="rsv-msg-card">
          <div class="hdr">
            <span>${esc(m.customer_name)}</span>
            <span>${m.invoices.length} facture(s) · ${this._fmt(m.total_ras)}</span>
          </div>
          <textarea rows="4" data-i="${i}">${esc(m.message)}</textarea>
          <div class="meta">${contactBadge(m, channel)}</div>
        </div>`).join(""));
    };
    renderCards();
    d.fields_dict.channel.$input.on("change", renderCards);
    d.show();
  }

  _send_relance(d, msgs) {
    const channel = d.get_value("channel");
    const esc = frappe.utils.escape_html;
    const payload = msgs.map((m, i) => {
      const $ta = d.fields_dict.cards.$wrapper.find(`textarea[data-i="${i}"]`);
      return {
        customer: m.customer,
        telephone: m.telephone,
        email: m.email,
        invoices: m.invoices,
        message: $ta.length ? $ta.val() : m.message,
      };
    });

    const missing = payload.filter((p) => {
      if (channel === "sms") return !p.telephone;
      if (channel === "email") return !p.email;
      return !p.telephone && !p.email;
    });
    const proceed = () => {
      frappe.call({
        method: "customization_app.retenue_source.envoyer_relance",
        args: { payload: JSON.stringify(payload), channel },
        freeze: true,
        freeze_message: __("Envoi en cours…"),
        callback: (r) => {
          const res = r.message || { sent: [], failed: [] };
          d.hide();
          frappe.msgprint({
            title: __("Résultat de la relance"),
            indicator: res.failed.length ? "orange" : "green",
            message:
              `<b>${res.sent.length}</b> ${__("envoyé(s)")}<br>` +
              (res.failed.length
                ? `<b>${res.failed.length}</b> ${__("échec(s)")}:<br>` +
                  res.failed.map((f) => `• ${esc(f.customer)} — ${esc(f.reason)}`).join("<br>")
                : ""),
          });
        },
      });
    };

    if (missing.length) {
      frappe.confirm(
        __("{0} client(s) sans coordonnée pour ce canal seront ignorés. Continuer ?", [missing.length]),
        proceed
      );
    } else {
      proceed();
    }
  }

  // ------------------------------------------------------------------ onglet « À réclamer »
  // Là où Salma voit le problème et agit : un client par carte, ses pièces, ses téléphones, sa
  // dernière relance ; l'appel se trace ici même ([RELANCE-RAS] | Téléphone), et le tableau des appels
  // le compte dans la file « Retenue à la source » du mardi. Données : bank_retenue_sync.
  _load_reclamer() {
    const $pane = this.$root.find("[data-pane='reclamer']");
    $pane.html(`<div class="rsv-empty-state">${__("Chargement…")}</div>`);
    frappe.call({ method: "bank_retenue_sync.api.certificats.a_reclamer" })
      .then((r) => {
        const m = r.message || {};
        const clients = [...new Set((m.lignes || []).map((l) => l.customer).filter(Boolean))];
        // Le responsable est un plus : si sa lecture échoue, la liste s'affiche quand même.
        return frappe.call({ method: "customization_app.relance_responsable.pour_clients", args: { customers: clients, pour: "ras" } })
          .then((q) => q.message || {}, () => ({}))
          .then((q) => {
            const defaut = q.defaut || { employee: "", nom: "" };
            (m.lignes || []).forEach((l) => {
              const qui = (l.customer && (q.clients || {})[l.customer]) || { employee: defaut.employee, nom: defaut.nom, raison: "" };
              l.responsable = qui.employee || ""; l.responsable_nom = qui.nom || ""; l.responsable_raison = qui.raison || "";
            });
            this._peut_affecter = !!q.peut_affecter || this._peut_affecter;
            this._noter_personnes((m.lignes || []).map((l) => ({ employee: l.responsable, nom: l.responsable_nom })));
            this._reclamer = m;
            this._render_reclamer($pane, m);
          });
      })
      .catch((e) => {
        // Dire POURQUOI (serveur en redémarrage, droits, erreur) et proposer de réessayer : un message
        // muet a déjà coûté une question.
        const detail = (e && (e.statusText || e.message)) || (e && e.status ? `HTTP ${e.status}` : __("serveur injoignable"));
        $pane.html(`<div class="rsv-inv" style="padding:18px;text-align:center;color:var(--rsv-loss)">
          ${__("Impossible de lire les certificats manquants (bank_retenue_sync)")} — ${frappe.utils.escape_html(String(detail))}.
          <div style="margin-top:10px"><button class="btn btn-sm btn-default" data-rec-retry>🔄 ${__("Réessayer")}</button></div></div>`);
        $pane.find("[data-rec-retry]").on("click", () => this._load_reclamer());
      });
  }

  _render_reclamer($pane, m) {
    const esc = frappe.utils.escape_html;
    const lignes = (m.lignes || []).filter((l) => this._qui === null || (l.responsable || "") === this._qui);
    const a_appeler = lignes.filter((l) => l.a_appeler);
    const kpi = (lbl, val, cls = "") => `<div class="rsv-kpi ${cls}"><div class="lbl">${lbl}</div><div class="val">${val}</div></div>`;
    const carte = (l) => {
      const last = l.derniere_relance
        ? `${__("Dernière relance")} : <b>${esc(l.derniere_relance.type || "")}</b> ${frappe.datetime.prettyDate(l.derniere_relance.date)}${l.derniere_relance.note ? ` — ${esc(l.derniere_relance.note)}` : ""}`
        : __("Jamais relancé");
      const tels = (l.telephones || []).map((t) => `<a href="tel:${esc(t)}">${esc(t)}</a>`).join("") || `<span class="rsv-cust">${__("aucun numéro")}</span>`;
      const dans_factures = (this._data && this._data.invoices || []).some((i) => i.customer === l.customer && !i.attachments.length);
      const BADGE = { a_rectifier: ["st-red", __("Certificat à rectifier")], facture_inconnue: ["st-orange", __("Facture à préciser")], manquant: ["st-neutral", __("Certificat manquant")] };
      // Ce que la pièce permet d'ouvrir d'un clic (28/10/2026) : le PDF déposé par le client, la facture ou la
      // commande visée, l'écriture de retenue chez nous, la fiche du certificat.
      const liens = (p) => {
        const out = [];
        if (p.pdf || p.certificat) out.push(`<button type="button" class="btn btn-xs btn-default" data-rec-pdf="${esc(p.pdf || "")}" data-rec-cert="${esc(p.certificat || "")}" data-rec-nom="${esc(p.piece)}">📄 ${p.pdf ? __("PDF") : __("PDF (portail)")}</button>`);
        if (p.facture) out.push(this._doclink("Sales Invoice", p.facture, `🧾 ${p.facture}`));
        if (p.commande) out.push(this._doclink("Sales Order", p.commande, `🧾 ${p.commande}`));
        if (p.ecriture) out.push(this._doclink("Payment Entry", p.ecriture, `💳 ${__("écriture")}`));
        if (p.certificat) out.push(this._doclink("Retenue Certificate", p.certificat, `🗂 ${__("certificat")}`));
        return out.length ? `<div class="rsv-rec-liens">${out.join(" ")}</div>` : "";
      };
      const badges = (l.types || []).map((t) => `<span class="rsv-badge ${(BADGE[t] || BADGE.manquant)[0]}">${(BADGE[t] || BADGE.manquant)[1]}</span>`).join(" ");
      return `<div class="rsv-rec ${l.a_appeler ? "" : "calme"} ${(l.types || []).includes("a_rectifier") ? "erreur" : ""}" data-customer="${esc(l.customer || "")}" data-nom="${esc(l.customer_name)}">
        <div>
          <div class="rsv-rec-nom">${l.customer ? this._doclink("Customer", l.customer, l.customer_name) : `${esc(l.customer_name)} <span class="rsv-cust">(${__("fiche client à identifier")})</span>`}</div>
          <div style="margin:3px 0">${badges}</div>
          <div class="rsv-cust">${l.tax_id ? `MF ${esc(l.tax_id)}` : __("sans matricule")} · ${__("depuis le")} ${frappe.datetime.str_to_user(l.depuis)}</div>
          <div class="rsv-cust">${this._qui_html(l.customer, l.customer_name, l)}</div>
          <div class="rsv-rec-tel">${tels}</div>
          <div class="rsv-rec-last">${last}${l.a_appeler ? "" : ` · <span style="color:var(--rsv-gain)">${__("relancé il y a moins de {0} jours", [m.jours])}</span>`}</div>
        </div>
        <div><ul>${(l.pieces || []).map((p) => `<li>${esc(p.texte)}${liens(p)}</li>`).join("")}</ul></div>
        <div><div class="rsv-rec-total">${this._fmt(l.total)}</div><div class="rsv-cust">${__("de retenue en jeu")}</div></div>
        <div class="rsv-rec-actions">
          ${l.customer ? `<button class="btn btn-sm ${l.a_appeler ? "btn-primary" : "btn-default"}" data-rec="appel">📞 ${__("J'ai appelé")}</button>` : `<span class="rsv-cust">${__("identifier la fiche client d'abord (onglet Certificats TEJ)")}</span>`}
          ${dans_factures ? `<button class="btn btn-sm btn-default" data-rec="sms">✉️ ${__("SMS / e-mail")}</button>` : ""}
          ${l.customer ? `<button class="btn btn-sm btn-default" data-rec="histo">📜 ${__("Historique")}</button>` : ""}
        </div>
      </div>`;
    };
    $pane.html(`
      <div class="rsv-kpis">
        ${kpi(__("À appeler"), a_appeler.length, a_appeler.length ? "warn" : "")}
        ${kpi(__("Relancés récemment"), lignes.length - a_appeler.length)}
        ${kpi(__("Retenue sans certificat"), this._fmt(this._qui === null ? (m.total || 0) : lignes.reduce((t, l) => t + (l.total || 0), 0)), m.total > 0.001 ? "warn" : "")}
      </div>
      ${this._qui === null ? "" : `<p class="rsv-qui-note">👤 ${__("Seulement les clients relancés par")} <b>${esc(this._nom_qui())}</b> — ${lignes.length} ${__("sur")} ${(m.lignes || []).length}.</p>`}
      <p class="rsv-cust" style="margin:-8px 0 12px">${__("Trois raisons d'appeler : <b>certificat à rectifier</b> (le client a déclaré un montant faux, il doit corriger sur le portail), <b>facture à préciser</b> (il a déclaré sur une assiette qui ne correspond à aucune de nos factures), <b>certificat manquant</b> depuis plus de {0} jours (retenue chez nous sans certificat, ou 1 % laissé en dette non déclaré). Appelez, tracez ici : la fiche client garde la trace, le tableau des appels compte l'appel (file du mardi), et le client ne revient pas avant {0} jours.", [m.jours])}</p>
      ${lignes.length ? lignes.map(carte).join("") : `<div class="rsv-empty-state">${__("Aucun certificat manquant depuis plus de {0} jours.", [m.jours])}</div>`}`);
    $pane.off("click.recpdf").on("click.recpdf", "[data-rec-pdf]", (e) => {
      const $b = $(e.currentTarget);
      const nom = `${$b.data("rec-nom")}.pdf`;
      if ($b.attr("data-rec-pdf")) return this._open_attachment($b.attr("data-rec-pdf"), nom, "pdf");
      // Pas encore de PDF (certificat en anomalie ou sans pièce) : on le demande au portail, une dizaine de secondes.
      frappe.call({ method: "bank_retenue_sync.api.certificats.pdf_certificat", args: { certificat: $b.data("rec-cert") },
                    freeze: true, freeze_message: __("Téléchargement du certificat sur le portail TEJ…") })
        .then((r) => {
          const url = r.message && r.message.file_url;
          if (!url) return frappe.msgprint(__("Le portail n'a pas rendu de PDF pour ce certificat."));
          $b.attr("data-rec-pdf", url).text(`📄 ${__("PDF")}`);
          this._open_attachment(url, nom, "pdf");
        });
    });
    $pane.off("click.rec").on("click.rec", "[data-rec]", (e) => {
      const $b = $(e.currentTarget);
      const $c = $b.closest(".rsv-rec");
      const l = lignes.find((x) => (x.customer || "") === String($c.data("customer") || "") && x.customer_name === $c.data("nom"));
      if (!l) return;
      if ($b.data("rec") === "appel") this._tracer_appel_ras(l, () => this._load_reclamer());
      else if ($b.data("rec") === "sms") this._open_relance_dialog([l.customer]);
      else this._show_historique(l.customer, l.customer_name);
    });
  }

  _tracer_appel_ras(l, apres) {
    const d = new frappe.ui.Dialog({
      title: __("Appel — {0}", [l.customer_name || l.customer]),
      fields: [
        { fieldname: "resume", label: __("Résultat de l'appel"), fieldtype: "Select", reqd: 1,
          options: ["Va déposer la retenue sur le portail", "Va rectifier le certificat", "A précisé la facture", "Certificat envoyé / reçu", "Ne répond pas", "Conteste la retenue", "Autre"].join("\n") },
        { fieldname: "note", label: __("Commentaire"), fieldtype: "Small Text", description: __("Ex : promet de déposer avant la fin du mois.") },
      ],
      primary_action_label: __("Enregistrer l'appel"),
      primary_action: (v) => {
        frappe.call({ method: "bank_retenue_sync.api.certificats.tracer_appel_ras", args: { customer: l.customer, resume: v.resume, note: v.note || "" }, freeze: true })
          .then(() => { d.hide(); frappe.show_alert({ message: __("Appel enregistré."), indicator: "green" }); apres && apres(); });
      },
    });
    d.show();
  }

  _relance_telephone(customer, customer_name) {
    const d = new frappe.ui.Dialog({
      title: __("Relance téléphonique — {0}", [customer_name || customer]),
      fields: [
        { fieldname: "commentaire", label: __("Commentaire"), fieldtype: "Small Text",
          description: __("Ex : client appelé, enverra le certificat cette semaine.") },
      ],
      primary_action_label: __("Enregistrer"),
      primary_action: (values) => {
        frappe.call({
          method: "customization_app.retenue_source.enregistrer_relance_telephone",
          args: { customer, commentaire: values.commentaire || "" },
          freeze: true,
          callback: () => {
            d.hide();
            frappe.show_alert({ message: __("Relance téléphonique enregistrée."), indicator: "green" });
          },
        });
      },
    });
    d.show();
  }

  _show_historique(customer, customer_name) {
    const esc = frappe.utils.escape_html;
    frappe.call({
      method: "customization_app.retenue_source.get_historique_relances",
      args: { customer },
      freeze: true,
      callback: (r) => {
        const rows = r.message || [];
        const d = new frappe.ui.Dialog({
          title: __("Historique des relances — {0}", [customer_name || customer]),
        });
        d.$body.html(rows.length ? `
          <div class="rsv-histo">
            ${rows.map((h) => `
              <div class="rsv-histo-item">
                <span class="rsv-badge st-neutral">${esc(h.type)}</span>
                <span class="when">${esc(h.date)}</span>
                <span class="who">${esc(h.user)}</span>
                ${h.note ? `<div class="note">${esc(h.note)}</div>` : ""}
              </div>`).join("")}
          </div>` : `<div class="rsv-empty">${__("Aucune relance enregistrée pour ce client.")}</div>`);
        d.show();
      },
    });
  }

  async _fetch() {
    const r = await frappe.call({
      method: "customization_app.retenue_source.get_data",
      args: this._dates(),
      freeze: true,
      freeze_message: __("Chargement…"),
    });
    this._data = r.message;
    const suivi = this._data.suivi || {};
    this._peut_affecter = !!suivi.peut_affecter;
    this._noter_personnes(suivi.personnes || []);
    this._render();
  }

  // ------------------------------------------------------------------ 👤 qui relance
  // Les personnes du filtre : celles vues dans les factures et dans l'onglet « À réclamer ».
  _noter_personnes(liste) {
    (liste || []).forEach((p) => { this._personnes[p.employee || ""] = p.nom || __("Personne (à régler)"); });
    const $s = this.$root.find("#rsv-qui");
    const voulu = this._qui === null ? "" : this._qui === "" ? "__personne__" : this._qui;
    const cles = Object.keys(this._personnes).sort((a, b) => this._personnes[a].localeCompare(this._personnes[b]));
    $s.html(`<option value="">${__("Tout le monde")}</option>` + cles.map((k) =>
      `<option value="${frappe.utils.escape_html(k || "__personne__")}">${frappe.utils.escape_html(this._personnes[k])}</option>`).join(""));
    $s.val(voulu);
  }

  _nom_qui() {
    return this._personnes[this._qui || ""] || __("Personne (à régler)");
  }

  // « 👤 Relancé par X » d'un client, avec le crayon d'affectation pour ceux qui règlent les primes.
  _qui_html(customer, customer_name, o) {
    const esc = frappe.utils.escape_html;
    const main = o.responsable_raison === "client";
    const crayon = this._peut_affecter && customer
      ? ` <button type="button" class="rsv-qui-edit" title="${__("Affecter ce client à quelqu’un")}" data-customer="${esc(customer)}" data-customer-name="${esc(customer_name || customer)}" data-qui="${esc(o.responsable || "")}" data-main="${main ? 1 : 0}">✎</button>`
      : "";
    return `👤 <span class="rsv-qui ${o.responsable ? "" : "vide"}">${esc(o.responsable_nom || __("personne"))}</span>${main ? " 📌" : ""}${crayon}`;
  }

  // ✎ Affecter un client à une personne (retenue à la source ET dette). « Revenir à la règle » retire
  // l'affectation : le client retourne à la personne réglée dans Config Prime.
  _affecter(customer, customer_name, actuel, a_la_main) {
    const d = new frappe.ui.Dialog({
      title: __("Qui relance {0}", [customer_name]),
      fields: [
        { fieldtype: "HTML", options: `<p class="text-muted" style="margin-bottom:10px">${__("La personne choisie réclame ses certificats de retenue et relance sa dette.")}</p>` },
        { fieldname: "employee", fieldtype: "Link", options: "Employee", label: __("Relancé par"), reqd: 1,
          default: a_la_main ? actuel : "", get_query: () => ({ filters: { status: "Active" } }) },
      ],
      primary_action_label: __("Affecter"),
      primary_action: (v) => envoyer(v.employee),
    });
    const envoyer = (employee) => frappe.call({
      method: "customization_app.relance_responsable.affecter", args: { customer, employee: employee || "" }, freeze: true,
    }).then(() => {
      d.hide();
      frappe.show_alert({ message: employee ? __("Client affecté") : __("Le client revient à la règle"), indicator: "green" });
      this._fetch();
      if (this._reclamer) this._load_reclamer();
    });
    if (a_la_main) { d.set_secondary_action_label(__("Revenir à la règle")); d.set_secondary_action(() => envoyer("")); }
    d.show();
  }

  _fmt(v) {
    return format_currency(v || 0, this._data.currency);
  }

  _doclink(doctype, name, text, cls = "") {
    const esc = frappe.utils.escape_html;
    if (!name) return "";
    const route = `/app/${frappe.router.slug(doctype)}/${encodeURIComponent(name)}`;
    return `<a class="${cls}" href="${route}" data-preview data-doctype="${esc(doctype)}" data-name="${esc(name)}">${esc(text || name)}</a>`;
  }

  // ---- pièces jointes : visionneuse en pop-up (PDF / images), sinon onglet
  _open_attachment(url, fname, ext) {
    const esc = frappe.utils.escape_html;
    let body = null;
    if (ext === "pdf") {
      body = `<iframe class="rsv-file-frame" src="${esc(url)}" title="${esc(fname)}"></iframe>`;
    } else if (RSV_IMG_EXT.includes(ext)) {
      body = `<img class="rsv-file-img" src="${esc(url)}" alt="${esc(fname)}">`;
    }
    if (!body) {
      window.open(url); // format non prévisualisable → onglet / téléchargement
      return;
    }
    const dialog = new frappe.ui.Dialog({
      title: fname,
      size: "extra-large",
      secondary_action_label: __("Ouvrir dans un onglet"),
      secondary_action: () => window.open(url),
    });
    dialog.$body.html(body);
    dialog.$wrapper.find(".modal-dialog").css({ "max-width": "94vw", width: "94vw" });
    dialog.show();
  }

  async _preview(doctype, name) {
    let doc;
    try {
      doc = await frappe.db.get_doc(doctype, name);
    } catch (e) {
      frappe.msgprint(__("Impossible de charger {0} {1} (droits insuffisants ?)", [doctype, name]));
      return;
    }
    const esc = frappe.utils.escape_html;
    const rows = (RSV_PREVIEW_FIELDS[doctype] || [])
      .filter(([field]) => doc[field] !== undefined && doc[field] !== null && doc[field] !== "")
      .map(([field, label, type]) => {
        let val = doc[field];
        if (type === "currency") val = this._fmt(val);
        else if (type === "date" || type === "datetime") val = frappe.datetime.str_to_user(val);
        else val = esc(String(val));
        if (type === "badge") val = `<span class="rsv-badge st-neutral">${val}</span>`;
        return `<tr><td class="rsv-pv-label">${label}</td><td>${val}</td></tr>`;
      })
      .join("");

    const dialog = new frappe.ui.Dialog({
      title: `${RSV_DOCTYPE_LABELS[doctype] || doctype} — ${name}`,
      primary_action_label: __("Ouvrir la fiche complète"),
      primary_action: () => {
        dialog.hide();
        this._open_form_popup(doctype, name);
      },
      secondary_action_label: __("Ouvrir dans un onglet"),
      secondary_action: () => {
        window.open(`/app/${frappe.router.slug(doctype)}/${encodeURIComponent(name)}`);
      },
    });
    dialog.$body.html(`<table class="rsv-pv-table">${rows || `<tr><td>${__("Aucun détail disponible")}</td></tr>`}</table>`);
    dialog.show();
  }

  _open_form_popup(doctype, name) {
    const route = `/app/${frappe.router.slug(doctype)}/${encodeURIComponent(name)}`;
    const dialog = new frappe.ui.Dialog({
      title: `${RSV_DOCTYPE_LABELS[doctype] || doctype} — ${name}`,
      size: "extra-large",
      secondary_action_label: __("Ouvrir dans un onglet"),
      secondary_action: () => window.open(route),
    });
    dialog.$body.html(
      `<iframe class="rsv-form-frame" src="${route}" title="${frappe.utils.escape_html(name)}"></iframe>`
    );
    dialog.$wrapper.find(".modal-dialog").css({ "max-width": "94vw", width: "94vw" });
    const frame = dialog.$body.find("iframe")[0];
    frame.addEventListener("load", () => {
      try {
        const idoc = frame.contentDocument;
        idoc.documentElement.style.setProperty("--navbar-height", "0px");
        const style = idoc.createElement("style");
        style.textContent = ".navbar { display: none !important; }";
        idoc.head.appendChild(style);
      } catch (e) { /* même origine attendue */ }
    });
    dialog.show();
  }

  _render() {
    const d = this._data;
    const k = d.kpis;
    const kpi = (lbl, val, cls = "") =>
      `<div class="rsv-kpi ${cls}"><div class="lbl">${lbl}</div><div class="val">${val}</div></div>`;
    this.$root.find("[data-role='kpis']").html([
      kpi("Factures", k.invoice_count),
      kpi("Total facturé TTC", this._fmt(k.total_invoiced)),
      kpi("Total retenue", this._fmt(k.total_ras)),
      kpi("Taux moyen", `${k.avg_rate} %`),
      kpi("Factures sans justificatif", k.missing_proof, k.missing_proof > 0 ? "warn" : ""),
      kpi("Retenue sans justificatif", this._fmt(k.missing_proof_amount), k.missing_proof_amount > 0.001 ? "warn" : ""),
    ].join(""));

    const factures = d.invoices.filter((i) => this._qui === null || (i.responsable || "") === this._qui);
    const sans = factures.filter((i) => !i.attachments.length);
    const note = this._qui === null ? "" : `<p class="rsv-qui-note" style="margin-top:0">👤 ${__("Seulement les clients relancés par")} <b>${frappe.utils.escape_html(this._nom_qui())}</b> — ${factures.length} ${__("facture(s) sur")} ${d.invoices.length}, ${__("dont")} <b>${sans.length}</b> ${__("sans justificatif")}.</p>`;
    this.$root.find("[data-role='invoices']").html(note + (
      factures.length
        ? factures.map((inv) => this._invoice(inv)).join("")
        : `<div class="rsv-empty-state">Aucune facture avec retenue à la source sur la période.</div>`
    ));
    this.$root.find("[data-action='toggle-all']").text("Tout déplier");
  }

  _invoice(inv) {
    const esc = frappe.utils.escape_html;
    const nb = inv.attachments.length;
    return `
    <div class="rsv-inv">
      <button class="rsv-inv-head" type="button">
        <span class="rsv-caret">▶</span>
        <span>${this._doclink(inv.doctype || "Sales Invoice", inv.name, inv.name, "rsv-si")}${inv.doctype === "Sales Order" ? ` <span class="rsv-rate">commande</span>` : ""}</span>
        <span class="rsv-cust">
          ${this._doclink("Customer", inv.customer, inv.customer_name)}
          ${inv.tax_id ? ` · MF ${esc(inv.tax_id)}` : ""}
          <span class="rsv-date-cell"> · ${frappe.datetime.str_to_user(inv.posting_date)}</span>
          ${inv.responsable === undefined ? "" : ` · ${this._qui_html(null, null, inv)}`}
        </span>
        <span><span class="rsv-badge ${RSV_SI_STATUS_CLASS[inv.status] || "st-neutral"}">${esc(inv.status || "—")}</span></span>
        <span class="rsv-num">${this._fmt(inv.grand_total)}</span>
        <span class="rsv-num"><span class="rsv-chip">${this._fmt(inv.ras_total)}</span></span>
        <span class="rsv-num rsv-rate">${inv.ras_rate} %
          <span class="rsv-att-count ${nb ? "" : "none"}">· ${nb ? `📎 ${nb}` : "sans justif."}</span>
        </span>
      </button>
      <div class="rsv-inv-body">
        <div class="rsv-cols">
          <div>
            <h6>Écritures de retenue</h6>
            <div class="rsv-scroll">
              <table class="rsv-tbl">
                <thead><tr>
                  <th>Écriture</th><th>Date</th><th>Référence</th><th class="rsv-num">Montant alloué</th>
                </tr></thead>
                <tbody>
                  ${inv.payments.map((p) => `
                    <tr>
                      <td>${this._doclink("Payment Entry", p.payment_entry)}</td>
                      <td>${p.posting_date ? frappe.datetime.str_to_user(p.posting_date) : "—"}</td>
                      <td>${esc(p.reference_no || "")}${p.reference_date ? ` (${frappe.datetime.str_to_user(p.reference_date)})` : ""}</td>
                      <td class="rsv-num">${this._fmt(p.amount)}</td>
                    </tr>`).join("")}
                </tbody>
              </table>
            </div>
          </div>
          <div>
            <h6>Pièces jointes (${nb})</h6>
            <div class="rsv-atts">
              ${nb ? inv.attachments.map((a) => `
                <button class="rsv-att" type="button"
                        data-url="${esc(a.file_url)}" data-fname="${esc(a.file_name)}" data-ext="${esc(a.extension)}">
                  <span class="icon">${a.extension === "pdf" ? "📄" : RSV_IMG_EXT.includes(a.extension) ? "🖼️" : "📎"}</span>
                  <span class="fname">${esc(a.file_name)}</span>
                  <span class="src">${esc(a.source)} · ${esc(a.source_name)}</span>
                </button>`).join("") : `<span class="rsv-empty">Aucun justificatif attaché — pensez à joindre le certificat de retenue.</span>`}
            </div>
          </div>
        </div>
        <div class="rsv-actions">
          ${nb ? "" : `<button class="btn btn-default btn-xs rsv-relance-one" data-customer="${esc(inv.customer)}">✉️ Relancer ce client</button>`}
          <button class="btn btn-default btn-xs rsv-tel" data-customer="${esc(inv.customer)}" data-customer-name="${esc(inv.customer_name)}">📞 Relance téléphone</button>
          <button class="btn btn-default btn-xs rsv-histo" data-customer="${esc(inv.customer)}" data-customer-name="${esc(inv.customer_name)}">🗂 Historique relances</button>
          ${this._peut_affecter ? `<button class="btn btn-default btn-xs rsv-affecter" data-customer="${esc(inv.customer)}" data-customer-name="${esc(inv.customer_name)}" data-qui="${esc(inv.responsable || "")}" data-main="${inv.responsable_raison === "client" ? 1 : 0}">👤 Affecter ce client</button>` : ""}
        </div>
      </div>
    </div>`;
  }
}
