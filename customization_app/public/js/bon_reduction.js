// 🎁 Bons de réduction (04/12/2026) — fenêtre « Offrir un bon », appelée depuis la liste d'appel, une intervention ou
// la fiche client. Toute la règle est côté serveur (customization_app.bons_reduction) : droit, plafond, client exclu,
// un seul bon en cours par client, SMS.
(function () {
  const M = "customization_app.bons_reduction.";
  const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
  const dt = (v) => (v ? frappe.datetime.str_to_user(v) : "");

  async function offrir(opts) {
    opts = opts || {};
    if (!opts.client) return;
    const motif0 = opts.motif || "Relance d’entretien";
    const p = (await frappe.call({ method: M + "preparer", args: { client: opts.client, motif: motif0 } })).message || {};
    if (!p.autorise) {
      frappe.msgprint({ title: __("Bon de réduction"), indicator: "orange",
        message: __("Vous n'êtes pas dans la liste des personnes qui peuvent offrir un bon. Demandez à la direction.") });
      return;
    }
    // Les bons n'ont pas encore commencé (réglage « Les bons commencent le »).
    if (p.pas_commence) { frappe.msgprint({ title: __("Bon de réduction"), indicator: "orange", message: esc(p.pas_commence) }); return; }
    if (p.exclu) { frappe.msgprint({ title: __("Bon de réduction"), indicator: "orange", message: esc(p.exclu) }); return; }
    // Mauvais payeur (fiabilite_paiement) : il doit de l'argent, ou il est « à surveiller » et ce n'est pas la direction.
    if (p.refus) { frappe.msgprint({ title: __("Pas de bon pour ce client"), indicator: "red", message: esc(p.refus) }); return; }
    if ((p.en_cours || []).length) {
      const b = p.en_cours[0];
      frappe.msgprint({ title: __("Ce client a déjà un bon"), indicator: "blue",
        message: `<b>${esc(b.name)}</b> — ${esc(b.motif)} : ${b.type_reduction === "Montant fixe" ? format_currency(b.montant) : esc(b.type_reduction)},
          ${__("valable jusqu'au")} ${dt(b.valable_jusquau)}.<br>${__("Il sera retiré tout seul de la main d’œuvre de son prochain entretien.")}
          <br><a href="/app/bon-de-reduction/${encodeURIComponent(b.name)}">${__("Ouvrir le bon")}</a>` });
      return;
    }

    const d = new frappe.ui.Dialog({
      title: __("🎁 Offrir un bon à {0}", [p.nom_client || opts.client]),
      fields: [
        { fieldname: "paiement", fieldtype: "HTML" },
        { fieldname: "motif", fieldtype: "Select", label: __("Pourquoi"), options: (p.motifs || []).join("\n"), default: motif0, reqd: 1 },
        { fieldname: "main_oeuvre_offerte", fieldtype: "Check", label: __("Main d’œuvre de l'entretien offerte (au lieu d'un montant)") },
        { fieldname: "montant", fieldtype: "Currency", label: __("Montant en dinars"), default: p.montant,
          depends_on: "eval:!doc.main_oeuvre_offerte", description: __("Au maximum {0} DT. Retiré de la main d’œuvre du prochain entretien.", [p.montant_max]) },
        { fieldname: "valable_jusquau", fieldtype: "Date", label: __("Valable jusqu'au"), default: p.valable_jusquau, reqd: 1 },
        { fieldname: "sms", fieldtype: "Check", label: p.telephone ? __("Prévenir le client par SMS ({0})", [p.telephone]) : __("Pas de numéro de mobile sur la fiche : aucun SMS"),
          default: p.telephone ? 1 : 0, read_only: p.telephone ? 0 : 1 },
        { fieldname: "apercu", fieldtype: "HTML" },
        { fieldname: "note", fieldtype: "Small Text", label: __("Note (facultatif)") },
      ],
      primary_action_label: __("Offrir le bon"),
      primary_action: async (v) => {
        d.disable_primary_action();
        try {
          const r = (await frappe.call({ method: M + "offrir", type: "POST", args: {
            client: opts.client, motif: v.motif, montant: v.main_oeuvre_offerte ? null : v.montant,
            main_oeuvre_offerte: v.main_oeuvre_offerte ? 1 : 0, valable_jusquau: v.valable_jusquau,
            tache: opts.tache || null, liste_appel: opts.liste_appel || null, sms: v.sms ? 1 : 0, note: v.note || null } })).message;
          d.hide();
          frappe.msgprint({ title: __("Bon offert"), indicator: "green",
            message: `<b>${esc(r.bon)}</b> : ${esc(r.reduction)}, ${__("valable jusqu'au")} ${dt(r.valable_jusquau)}.<br>
              ${__("SMS")} : ${esc((r.sms || {}).etat || "")}.<br>
              ${__("Rien d'autre à faire : il sera retiré tout seul de la main d’œuvre de son prochain entretien.")}` });
          if (opts.apres) opts.apres(r);
        } finally { d.enable_primary_action(); }
      },
    });

    // Bandeau « ce client doit … » : rouge = ce motif est refusé (le bouton s'éteint), orange = à savoir.
    const bandeau = (q) => {
      const t = q.refus || q.avertissement || "";
      d.fields_dict.paiement.$wrapper.html(t ? `<div style="margin:0 0 10px;padding:8px 10px;border-radius:8px;font-size:13px;font-weight:600;
        ${q.refus ? "background:#fee2e2;border:1px solid #fca5a5;color:#7f1d1d" : "background:#ffedd5;border:1px solid #fdba74;color:#7c2d12"}">${esc(t)}</div>` : "");
      d.get_primary_btn().prop("disabled", !!q.refus);
    };

    let jeton = 0;
    const apercu = async () => {
      const v = d.get_values(true) || {}, moi = ++jeton;
      if (!v.sms) { d.fields_dict.apercu.$wrapper.html(""); return; }
      const r = (await frappe.call({ method: M + "apercu_sms", args: { client: opts.client, motif: v.motif, montant: v.montant,
        main_oeuvre_offerte: v.main_oeuvre_offerte ? 1 : 0, valable_jusquau: v.valable_jusquau } })).message || {};
      if (moi !== jeton) return;
      d.fields_dict.apercu.$wrapper.html(`<div style="margin:-4px 0 10px;padding:8px 10px;border-radius:8px;background:var(--bg-light-gray,#f4f5f6);
        font-size:12.5px;white-space:pre-wrap"><div style="font-size:11px;color:var(--text-muted);margin-bottom:3px">${__("Le SMS qui partira")}
        — ${r.segments || 1} SMS</div>${esc(r.texte || "")}</div>`);
    };
    const motif_change = async () => {
      const m = d.get_value("motif");
      const q = (await frappe.call({ method: M + "preparer", args: { client: opts.client, motif: m } })).message || {};
      d.set_value("montant", q.montant);
      d.set_value("valable_jusquau", q.valable_jusquau);
      bandeau(q);
      apercu();
    };
    d.fields_dict.motif.df.onchange = motif_change;
    ["main_oeuvre_offerte", "montant", "valable_jusquau", "sms"].forEach((f) => { d.fields_dict[f].df.onchange = apercu; });
    d.show();
    bandeau(p);
    apercu();
  }

  // Bouton des cartes de la liste d'appel (script « Liste Appelle Entretien UI ») et de la Liste Appels Rattrapage.
  // opts : { motif, tache } — sans motif, « Relance d’entretien ».
  window.bon_reduction_html = function (client, opts) {
    opts = opts || {};
    return client ? `<button type="button" class="btn btn-xs aw-bon-btn" data-bon-client="${esc(client)}"
      data-bon-motif="${esc(opts.motif || "")}" data-bon-tache="${esc(opts.tache || "")}"
      style="background:#fff;border:1px solid #16a34a;color:#15803d;font-weight:600;white-space:nowrap"
      title="${__("Offrir un bon de réduction sur la main d’œuvre de son prochain entretien")}">🎁 Offrir un bon</button>` : "";
  };
  $(document).on("click", ".aw-bon-btn", function (e) {
    e.preventDefault(); e.stopPropagation();
    const frm = window.cur_frm;
    offrir({ client: this.dataset.bonClient, motif: this.dataset.bonMotif || "Relance d’entretien",
      tache: this.dataset.bonTache || null,
      liste_appel: frm && frm.doctype === "Liste Appelle Entretien" ? frm.doc.name : null });
  });

  window.aw_bon = { offrir };

  frappe.ui.form.on("Tache de travail", {
    refresh(frm) {
      if (frm.is_new() || !frm.doc.custom_client) return;
      frm.add_custom_button(__("🎁 Offrir un bon"), () => offrir({ client: frm.doc.custom_client, tache: frm.doc.name, motif: "Excuse pour un retard" }));
    },
  });
  frappe.ui.form.on("Customer", {
    refresh(frm) {
      if (frm.is_new()) return;
      frm.add_custom_button(__("🎁 Offrir un bon"), () => offrir({ client: frm.doc.name, motif: "Geste commercial" }));
    },
  });
  frappe.ui.form.on("Sales Order", {
    setup(frm) {
      frm.set_query("custom_bon_de_reduction", () => ({ filters: { client: frm.doc.customer || "", statut: "Émis" } }));
    },
  });
})();
