/**
 * Sales Order — groupe « Avoir » : rendre un article ou créer un avoir, puis l'utiliser.
 *
 * 1. BL de retour — la marchandise revient.
 * 2. « Retour ou avoir » sur la commande d'origine (reglement_retour.js) : les articles rendus diminuent
 *    d'abord la dette du client ; le reste devient un avoir (Journal Entry flottant).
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

function ouvrir_reglement(frm, bl_retour) {
  aqua.regler_retour({
    commande: frm.doc.name,
    bl_retour,
    articles: frm.doc.items || [],
    apres: () => frm.reload_doc(),        // rappel, échéancier et solde d'avoir se remettent à jour
  });
}

// Un retour récent qui n'est pas réglé (dette à diminuer ou avoir) : on le dit sur la commande, avec le geste.
function rappeler_retours_sans_avoir(frm) {
  frm.layout.wrapper.find(".so-retour-sans-avoir").remove();
  lire_retours(frm, (ctx) => {
    frm.layout.wrapper.find(".so-retour-sans-avoir").remove();
    if (ctx.bureau) {
      frm.add_custom_button(__("Retour ou avoir"), () => ouvrir_reglement(frm), __("Avoir"));
    }
    const a_faire = (ctx.retours || []).filter((r) => (ctx.rappels || []).includes(r.name) || (r.attend && !r.libres.length));
    if (!a_faire.length) return;
    const esc = frappe.utils.escape_html;
    const lignes = a_faire
      .map(
        (r) => `<div style="margin-bottom:2px;">
          ↩ ${__("Retour")} <a href="/app/delivery-note/${encodeURIComponent(r.name)}" style="font-weight:700;">${esc(r.name)}</a>
          <span style="color:#6b7280;">(${esc(frappe.datetime.str_to_user(r.date) || r.date)} · ${esc(r.articles || "")})</span> :
          ${r.a_regler ? `${__("À régler")} <b>${format_currency(r.a_regler, frm.doc.currency)}</b>` : ""}
          ${r.attend ? `⏳ <b>${format_currency(r.attend, frm.doc.currency)}</b> ${__("à l’encaissement du chèque ou de la traite")}` : ""}
          ${ctx.bureau && r.a_regler ? `&nbsp;<a href="#" class="so-retour-creer" data-bl="${esc(r.name)}" style="font-weight:700;">${__("Régler le retour")}</a>` : ""}
        </div>`
      )
      .join("");
    const $bandeau = $(`<div class="so-retour-sans-avoir" style="margin:8px 0 4px;">
      <div style="padding:6px 12px; border:1px solid var(--border-color,#e4e8ee);
                  border-left:4px solid #1677ff; border-radius:8px;
                  font-size:12.5px; background:var(--card-bg,#fff);">${lignes}</div></div>`);
    $bandeau.on("click", ".so-retour-creer", (e) => {
      e.preventDefault();
      ouvrir_reglement(frm, $(e.currentTarget).attr("data-bl"));
    });
    const $tabs = frm.layout.wrapper.find(".form-tabs-list").first();
    if ($tabs.length) $bandeau.insertBefore($tabs);
    else $bandeau.prependTo(frm.layout.wrapper);
  });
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
          2. ${__("« Retour ou avoir » sur la commande d'origine")} &nbsp;→&nbsp;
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
