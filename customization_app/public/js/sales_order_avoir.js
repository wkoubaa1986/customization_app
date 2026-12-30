/**
 * Sales Order — groupe « Avoir » : créer un avoir, puis l'utiliser.
 *
 * 1. BL de retour — la marchandise revient.
 * 2. « Créer un avoir » sur la commande d'origine : Journal Entry flottant,
 *    crédit « Débiteurs - A&S » (client) / débit « Compte temporaire ».
 * 3. « Utiliser un avoir » sur une AUTRE commande : ajoute à son échéancier une
 *    ligne au mode « Avoir client » et diminue d'autant une autre ligne. Les
 *    Server Scripts existants créent alors l'écriture d'utilisation.
 *
 * L'étape 3 ne se voyait nulle part : d'où le bandeau qui annonce le solde
 * d'avoir du client dès l'ouverture de la commande.
 */

frappe.ui.form.on("Sales Order", {
  // Sur une commande NEUVE, l'avoir du client s'annonce dès que le client est choisi (17/11/2026 :
  // « lorsque j'ouvre un client MH2C j'ai pas son avoir ») — c'est le moment où le vendeur décide
  // du mode de paiement.
  customer(frm) {
    if (frm.is_new()) charger_contexte_avoir(frm);
  },
  refresh(frm) {
    charger_contexte_avoir(frm);

    if (frm.doc.docstatus !== 1) return;

    rappeler_retours_sans_avoir(frm);
  },
});

// ───────────────────── Avoir lié à un BL de retour (29/12/2026) ─────────────
// Les BL de retour validés de la commande : ce qui a été rendu, l'avoir déjà fait, le reste.
function lire_retours(frm, suite) {
  const commande = frm.doc.name;
  frappe.call({
    method: "customization_app.avoir_retour.retours_de_la_commande",
    args: { sales_order: commande },
    callback: (r) => {
      if (frm.doc.name !== commande) return;       // navigation pendant l'appel
      if (r.message) suite(r.message);
    },
  });
}

function ouvrir_creation_avoir(frm, bl_choisi) {
  lire_retours(frm, (ctx) => {
    if (!ctx.bureau) return;
    if (bl_choisi && !ctx.rappels.includes(bl_choisi)) {
      frappe.msgprint(__("Ce retour a changé. Actualisez la commande."));
      return;
    }
    open_avoir_dialog(frm, ctx, bl_choisi);
  });
}

// Un retour payé et récent qui n'a donné aucun avoir : on le dit sur la commande, avec le geste.
function rappeler_retours_sans_avoir(frm) {
  frm.layout.wrapper.find(".so-retour-sans-avoir").remove();
  lire_retours(frm, (ctx) => {
    frm.layout.wrapper.find(".so-retour-sans-avoir").remove();
    if (ctx.bureau) {
      frm.add_custom_button(__("Créer un avoir"), () => ouvrir_creation_avoir(frm), __("Avoir"));
    }
    const a_faire = (ctx.retours || []).filter((r) => (ctx.rappels || []).includes(r.name));
    if (!a_faire.length) return;
    const esc = frappe.utils.escape_html;
    const lignes = a_faire
      .map(
        (r) => `<div style="margin-bottom:2px;">
          ↩ ${__("Retour")} <a href="/app/delivery-note/${encodeURIComponent(r.name)}" style="font-weight:700;">${esc(r.name)}</a>
          <span style="color:#6b7280;">(${esc(frappe.datetime.str_to_user(r.date) || r.date)} · ${esc(r.articles || "")})</span> :
          ${__("Avoir à faire")} <b>${format_currency(r.propose, frm.doc.currency)}</b>
          ${r.dette ? ` · ${__("Dette à diminuer de")} ${format_currency(r.dette, frm.doc.currency)}` : ""}
          ${ctx.bureau ? `&nbsp;<a href="#" class="so-retour-creer" data-bl="${esc(r.name)}" style="font-weight:700;">${__("Créer l’avoir")}</a>` : ""}
        </div>`
      )
      .join("");
    const $bandeau = $(`<div class="so-retour-sans-avoir" style="margin:8px 0 4px;">
      <div style="padding:6px 12px; border:1px solid var(--border-color,#e4e8ee);
                  border-left:4px solid #1677ff; border-radius:8px;
                  font-size:12.5px; background:var(--card-bg,#fff);">${lignes}</div></div>`);
    $bandeau.on("click", ".so-retour-creer", (e) => {
      e.preventDefault();
      ouvrir_creation_avoir(frm, $(e.currentTarget).attr("data-bl"));
    });
    const $tabs = frm.layout.wrapper.find(".form-tabs-list").first();
    if ($tabs.length) $bandeau.insertBefore($tabs);
    else $bandeau.prependTo(frm.layout.wrapper);
  });
}

// Ce que la fenêtre dit du retour choisi : articles, avoir déjà fait, mises en garde.
function detail_retour_html(frm, ctx, r) {
  const esc = frappe.utils.escape_html;
  const devise = frm.doc.currency;
  if (!r) {
    return `<div style="color:#6b7280;font-size:12px;margin-bottom:6px;">
      ${__("Avoir sans retour de marchandise (geste commercial) : il ne sera lié à aucun bon de livraison.")}</div>`;
  }
  const lien = (doctype, nom) =>
    `<a href="/app/${doctype}/${encodeURIComponent(nom)}" target="_blank">${esc(nom)}</a>`;
  const morceaux = [
    `${__("Rendu")} : <b>${esc(r.articles || "—")}</b> — ${lien("delivery-note", r.name)}`,
    `${__("Articles rendus")} : <b>${format_currency(r.rendu, devise)}</b>` +
      (flt(r.plafond) > flt(r.rendu)
        ? ` <span style="color:#6b7280;">(${__("{0} avec le timbre du BL — c’est le maximum", [format_currency(r.plafond, devise)])})</span>`
        : ""),
  ];
  if ((r.avoirs || []).length) {
    morceaux.push(
      `${__("Avoir déjà créé pour ce retour")} : ` +
        r.avoirs.map((a) => `${lien("journal-entry", a.journal_entry)} (${format_currency(a.montant, devise)})`).join(", ") +
        ` — ${__("reste")} <b>${format_currency(r.reste, devise)}</b>`
    );
  }
  const alertes = [];
  if (r.etat === "Avant le suivi") alertes.push(__("Avant le suivi des avoirs liés aux retours."));
  if (r.dette) alertes.push(__("Dette à diminuer de {0}. Aucun règlement ne sera modifié.", [format_currency(r.dette, devise)]));
  if ((r.libres || []).length) {
    alertes.push(
      __("Ce client a déjà reçu, depuis ce retour, un avoir qui n’est lié à aucun retour : {0}. Vérifiez que ce n’est pas celui-ci avant d’en créer un autre.", [
        r.libres.map((a) => `${lien("journal-entry", a.journal_entry)} (${format_currency(a.montant, devise)})`).join(", "),
      ])
    );
  }
  if (flt(ctx.paye) <= 0) {
    alertes.push(__("Rien n’a été encaissé sur cette commande : un avoir donnerait au client un crédit pour un argent qu’il n’a pas versé."));
  }
  if (flt(r.reste) <= 0) {
    alertes.push(__("Ce retour a déjà donné tout son avoir."));
  }
  return `<div style="font-size:12.5px;margin-bottom:6px;">${morceaux.map((m) => `<div>${m}</div>`).join("")}
    ${alertes.map((a) => `<div style="margin-top:4px;padding:4px 8px;border-left:3px solid #d46b08;background:#fff7e6;color:#874d00;">⚠ ${a}</div>`).join("")}
  </div>`;
}

// ─────────────────────────── Bandeau « avoir disponible » ───────────────────
// Injection DOM directe au-dessus du formulaire (comme le bandeau des tâches) :
// la zone dashboard est repliable et vidée par le cycle de refresh.
function charger_contexte_avoir(frm) {
  const $ancien = frm.layout.wrapper.find(".so-avoir-bandeau");
  if (frm.is_new()) {
    // Commande pas encore enregistrée : on ne peut rien imputer, mais on DIT ce que le client a.
    const client = frm.doc.customer;
    if (!client) {
      $ancien.remove();
      return;
    }
    frappe.call({
      method: "customization_app.avoir_client.avoirs_disponibles",
      args: { customer: client },
      callback: (r) => {
        if (!frm.is_new() || frm.doc.customer !== client) return;   // le client a changé entre-temps
        frm.layout.wrapper.find(".so-avoir-bandeau").remove();
        const a = r.message;
        if (!a || flt(a.disponible) <= 0) return;
        afficher_bandeau_avoir(frm, {
          disponible: a.disponible, cree: a.cree, utilise: a.utilise, ecritures: a.ecritures,
          imputable: false,
          empechement: __("Enregistrez et validez la commande : vous pourrez alors l'utiliser avec « Avoir > Utiliser un avoir ». Prévoyez une échéance « Dette non payée », chèque ou traite du montant à déduire."),
        });
      },
    });
    return;
  }
  const commande = frm.doc.name;
  frappe.call({
    method: "customization_app.avoir_client.contexte_avoir",
    args: { sales_order: commande },
    callback: (r) => {
      // le doc peut avoir changé pendant l'appel (navigation SPA)
      if (frm.doc.name !== commande) return;
      frm.layout.wrapper.find(".so-avoir-bandeau").remove();
      const ctx = r.message;
      if (!ctx || flt(ctx.disponible) <= 0) return;

      afficher_bandeau_avoir(frm, ctx);
      if (ctx.imputable) {
        frm.add_custom_button(
          __("Utiliser un avoir"),
          () => open_utiliser_avoir_dialog(frm, ctx),
          __("Avoir")
        );
      }
    },
  });
}

function afficher_bandeau_avoir(frm, ctx) {
  const esc = frappe.utils.escape_html;
  const ecritures = (ctx.ecritures || [])
    .map(
      // Un avoir classique est une écriture de journal ; un avoir né d'une retenue à la source est
      // porté par le règlement du client (e.doctype / e.name), et on le dit.
      (e) => `<a href="/app/${e.journal_entry ? "journal-entry" : frappe.router.slug(e.doctype || "Journal Entry")}/${encodeURIComponent(e.journal_entry || e.name)}"
                 style="font-weight:700;">${esc(e.journal_entry || e.name)}</a>
              <span style="color:#6b7280;">(${e.libelle ? esc(e.libelle) + " · " : ""}${esc(frappe.datetime.str_to_user(e.date) || e.date)} ·
              ${format_currency(e.montant, frm.doc.currency)})</span>`
    )
    .join(" &nbsp;·&nbsp; ");

  const rappel = ctx.imputable
    ? __("Utilisez « Avoir > Utiliser un avoir » pour l'imputer sur cette commande.")
    : esc(ctx.empechement || "");

  const $bandeau = $(`<div class="so-avoir-bandeau" style="margin:8px 0 4px;">
    <div style="padding:6px 12px; border:1px solid var(--border-color,#e4e8ee);
                border-left:4px solid #d46b08; border-radius:8px;
                font-size:12.5px; background:var(--card-bg,#fff);">
      <div style="margin-bottom:3px;">
        🧾 ${__("Avoir disponible pour ce client")} :
        <b>${format_currency(ctx.disponible, frm.doc.currency)}</b>
        <span style="color:#6b7280;">
          (${__("créés")} ${format_currency(ctx.cree, frm.doc.currency)} ·
           ${__("utilisés")} ${format_currency(ctx.utilise, frm.doc.currency)})</span>
      </div>
      ${ecritures ? `<div style="margin-bottom:3px;">${ecritures}</div>` : ""}
      <div style="color:#6b7280;">${rappel}</div>
    </div>
  </div>`);

  // SOUS le message bleu (« Valider ce document… »), AU-DESSUS de la barre
  // d'onglets Détails / Adresse & Contact.
  const $tabs = frm.layout.wrapper.find(".form-tabs-list").first();
  if ($tabs.length) {
    $bandeau.insertBefore($tabs);
  } else {
    $bandeau.prependTo(frm.layout.wrapper);
  }
}

// ──────────────────────────── Utiliser un avoir ─────────────────────────────
function open_utiliser_avoir_dialog(frm, ctx) {
  const devise = frm.doc.currency;
  const options_lignes = (ctx.lignes || []).map((l) => ({
    value: l.nom,
    label: `${__("Ligne")} ${l.idx} · ${l.mode_of_payment || __("sans mode")} · ${format_currency(
      l.payment_amount,
      devise
    )}`,
  }));

  const d = new frappe.ui.Dialog({
    title: __("Utiliser un avoir client"),
    fields: [
      {
        fieldname: "process",
        fieldtype: "HTML",
        options: `<div style="margin-bottom:8px;color:#6b7280;font-size:12px;line-height:1.6;">
          <b>${__("Le process")}</b> :
          1. ${__("BL de retour")} &nbsp;→&nbsp;
          2. ${__("« Créer un avoir » sur la commande d'origine")} &nbsp;→&nbsp;
          3. ${__("« Utiliser un avoir » ici.")}<br>
          ${__("Avoirs créés")} : <b>${format_currency(ctx.cree, devise)}</b> &nbsp;·&nbsp;
          ${__("utilisés")} : <b>${format_currency(ctx.utilise, devise)}</b> &nbsp;·&nbsp;
          ${__("disponible")} : <b>${format_currency(ctx.disponible, devise)}</b><br>
          ${__(
            "L'avoir est ajouté à l'échéancier au mode « Avoir client » ; la ligne choisie est diminuée d'autant, le total reste égal au TTC."
          )}<br>
          ${__("Seules les échéances {0} non encore encaissées peuvent être remplacées : un règlement déjà reçu se rend par la caisse.", [
            `<b>« ${(ctx.modes_reductibles || []).join(" » / « ")} »</b>`,
          ])}</div>`,
      },
      {
        fieldname: "montant",
        label: __("Montant à imputer"),
        fieldtype: "Currency",
        reqd: 1,
        default: ctx.montant_propose,
      },
      {
        // La liste ne contient que les échéances remplaçables (dette, chèque ou
        // traite non encaissés) : le serveur refuse les autres.
        fieldname: "ligne",
        label: __("Ligne d'échéancier à diminuer"),
        fieldtype: "Select",
        reqd: 1,
        options: options_lignes,
        default: ctx.ligne_par_defaut,
        change() {
          // On ne peut pas imputer plus que ce que porte la ligne choisie.
          const choisie = (ctx.lignes || []).find((l) => l.nom === d.get_value("ligne"));
          if (!choisie) return;
          d.set_value("montant", Math.min(flt(ctx.disponible), flt(choisie.payment_amount)));
        },
      },
    ],
    primary_action_label: __("Imputer l'avoir"),
    primary_action(values) {
      frappe.call({
        method: "customization_app.avoir_client.appliquer_avoir",
        args: {
          sales_order: frm.doc.name,
          montant: values.montant,
          ligne: values.ligne,
        },
        freeze: true,
        freeze_message: __("Imputation de l'avoir…"),
        callback(r) {
          if (!r.message) return;
          d.hide();
          frappe.show_alert({
            message: __("Avoir de {0} imputé sur la commande.", [
              format_currency(r.message.montant, devise),
            ]),
            indicator: "green",
          });
          frm.reload_doc();
        },
      });
    },
  });
  d.show();
}

function open_avoir_dialog(frm, ctx, bl_choisi) {
  const paid = flt(ctx.paye);
  const retours = ctx.retours.filter((r) => !r.facturee);
  const par_nom = Object.fromEntries(retours.map((r) => [r.name, r]));
  // Retour proposé d'office : celui demandé par le rappel, sinon le seul qui attend encore un avoir.
  const en_attente = retours.filter((r) => r.etat === "Avoir à faire");
  const d_office = bl_choisi && par_nom[bl_choisi] ? bl_choisi : en_attente.length === 1 ? en_attente[0].name : "";
  const SANS = __("Aucun — avoir sans retour");
  const libelle = (r) =>
    `${r.name} · ${frappe.datetime.str_to_user(r.date) || r.date} · ${format_currency(r.rendu, frm.doc.currency).replace(/<[^>]*>/g, "")}` +
    (flt(r.deja) > 0 ? ` · ${__("avoir déjà fait")}` : "");
  const motif_auto = (nom) => (nom ? `Retour ${nom} · commande ${frm.doc.name}` : "");
  let d = null;                 // déclarée avant les champs : leur « onchange » s'en sert
  const champs_retour = retours.length
    ? [
        {
          fieldname: "bl_retour",
          label: __("BL de retour concerné"),
          fieldtype: "Select",
          options: [{ value: "", label: SANS }].concat(retours.map((r) => ({ value: r.name, label: libelle(r) }))),
          default: d_office,
          onchange() {
            if (!d) return;
            const nom = d.get_value("bl_retour") || "";
            const r = par_nom[nom];
            d.fields_dict.detail_retour.$wrapper.html(detail_retour_html(frm, ctx, r));
            d.set_value("amount", r ? r.propose || null : paid || null);
            // Le motif suit le retour tant que personne ne l'a réécrit.
            const actuel = d.get_value("remark") || "";
            if (!actuel || /^Retour \S+ · commande /.test(actuel)) d.set_value("remark", motif_auto(nom));
          },
        },
        { fieldname: "detail_retour", fieldtype: "HTML" },
      ]
    : [];
  d = new frappe.ui.Dialog({
    title: __("Créer un avoir client"),
    fields: champs_retour.concat([
      {
        fieldname: "info",
        fieldtype: "HTML",
        options: `<div style="margin-bottom:8px;color:#6b7280;font-size:12px;">
          Client : <b>${frappe.utils.escape_html(frm.doc.customer || "")}</b>
          &nbsp;·&nbsp; Total payé : <b>${format_currency(paid, frm.doc.currency)}</b><br>
          Crédite le client (Débiteurs) — avoir réutilisable comme paiement.</div>`,
      },
      {
        fieldname: "amount",
        label: __("Montant de l'avoir"),
        fieldtype: "Currency",
        reqd: 1,
        default: d_office ? par_nom[d_office].propose || null : retours.length ? null : paid || null,
      },
      {
        fieldname: "debit_account",
        label: __("Compte de contrepartie (débit)"),
        fieldtype: "Link",
        options: "Account",
        default: "Compte temporaire - compte  d'overture - A&S",
        get_query: () => ({ filters: { is_group: 0, company: frm.doc.company } }),
      },
      {
        fieldname: "reference",
        label: __("Référence"),
        fieldtype: "Data",
        default: "Avoir " + (frm.doc.customer || ""),
      },
      {
        fieldname: "remark",
        label: __("Motif"),
        fieldtype: "Small Text",
        default: motif_auto(d_office),
      },
      {
        fieldname: "posting_date",
        label: __("Date"),
        fieldtype: "Date",
        default: frappe.datetime.get_today(),
      },
    ]),
    primary_action_label: __("Créer l'avoir"),
    primary_action(values) {
      const r = par_nom[values.bl_retour || ""];
      values.deja_vu = r ? r.deja : null;
      values.propose_vu = r ? r.propose : null;
      if (r && flt(values.amount) > flt(r.reste) + 0.0005) {
        frappe.msgprint({
          title: __("Avoir refusé"),
          indicator: "red",
          message: __("L’avoir ({0}) dépasse ce qui reste à rendre pour le retour {1} : {2}.", [
            format_currency(values.amount, frm.doc.currency),
            r.name,
            format_currency(r.reste, frm.doc.currency),
          ]),
        });
        return;
      }
      if (flt(values.amount) > paid && paid > 0) {
        frappe.confirm(
          __("Le montant ({0}) dépasse le total payé ({1}). Continuer ?", [
            format_currency(values.amount, frm.doc.currency),
            format_currency(paid, frm.doc.currency),
          ]),
          () => submit_avoir(frm, d, values)
        );
      } else {
        submit_avoir(frm, d, values);
      }
    },
  });
  if (retours.length) d.fields_dict.detail_retour.$wrapper.html(detail_retour_html(frm, ctx, par_nom[d_office]));
  d.show();
}

function submit_avoir(frm, d, values) {
  frappe.call({
    method: "customization_app.avoir_client.create_avoir_from_sales_order",
    args: {
      sales_order: frm.doc.name,
      amount: values.amount,
      debit_account: values.debit_account,
      reference: values.reference,
      remark: values.remark,
      posting_date: values.posting_date,
      bl_retour: values.bl_retour || null,
      deja_vu: values.deja_vu,
      propose_vu: values.propose_vu,
    },
    freeze: true,
    freeze_message: __("Création de l'avoir…"),
    callback(r) {
      if (!r.message) return;
      d.hide();
      frm.reload_doc();          // le rappel « retour sans avoir » et le solde d'avoir se remettent à jour
      const je = r.message.journal_entry;
      frappe.msgprint({
        title: __("Avoir créé"),
        indicator: "green",
        message: __("Avoir de {0} créé pour {1} : {2}", [
          format_currency(r.message.amount, frm.doc.currency),
          frappe.utils.escape_html(r.message.customer || ""),
          `<a href="/app/journal-entry/${encodeURIComponent(je)}" target="_blank">${je}</a>`,
        ]),
      });
    },
  });
}
