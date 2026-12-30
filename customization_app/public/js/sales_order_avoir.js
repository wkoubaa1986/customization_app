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

const RAISON_RETOUR = "retour";
const RAISON_SANS = "sans";

// Un avoir dit d'abord POUR QUOI : un article rendu (le retour donne les articles et le montant), ou autre
// chose, et alors on montre les articles de la commande (31/12/2026, « par rapport à quel article, c'est flou »).
function open_avoir_dialog(frm, ctx, bl_choisi) {
  const esc = frappe.utils.escape_html;
  const montant = (v) => format_currency(v, frm.doc.currency);
  const paid = flt(ctx.paye);
  const factures = ctx.factures || [];
  const retours = ctx.retours.filter((r) => !r.facturee);
  const par_nom = Object.fromEntries(retours.map((r) => [r.name, r]));
  // Retour proposé d'office : celui demandé par le rappel, sinon le seul qui attend encore un avoir.
  const en_attente = retours.filter((r) => r.etat === "Avoir à faire");
  const d_office = bl_choisi && par_nom[bl_choisi] ? bl_choisi : en_attente.length === 1 ? en_attente[0].name : "";
  const libelle = (r) =>
    `${r.name} · ${frappe.datetime.str_to_user(r.date) || r.date} · ${montant(r.rendu).replace(/<[^>]*>/g, "")}` +
    (flt(r.deja) > 0 ? ` · ${__("avoir déjà fait")}` : "");
  const motif_auto = (nom) => (nom ? `Retour ${nom} · commande ${frm.doc.name}` : "");
  const articles = frm.doc.items || [];
  const SAISIE = "eval:doc.raison=='sans' || (doc.raison=='retour' && doc.bl_retour)";
  let d = null;                 // déclarée avant les champs : leur « onchange » s'en sert

  const detail_retour = (nom) => {
    if (nom) return detail_retour_html(frm, ctx, par_nom[nom]);
    if (retours.length) return `<p style="color:#6b7280;">${__("Choisissez le retour concerné.")}</p>`;
    if (factures.length) {
      return `<p><b>${__("Commande facturée")}</b> (${factures.map(esc).join(", ")}).
        ${__("Un article rendu se corrige sur la facture : pas d’avoir ici, le client serait crédité deux fois.")}</p>`;
    }
    return `<p><b>${__("Aucun retour enregistré pour cette commande.")}</b><br>
      ${__("Enregistrez d’abord les articles rendus. Le montant de l’avoir sera proposé tout seul.")}</p>
      ${ctx.recevoir
        ? `<button type="button" class="btn btn-default btn-sm so-avoir-stock">↩ ${__("Enregistrer le retour dans Stock")}</button>`
        : `<p>${__("Demandez au magasin de le faire dans « Stock par entrepôt », onglet Retours.")}</p>`}`;
  };
  const liste_articles = `<div style="margin-bottom:4px;">${__("Article concerné, s’il y en a un")}</div>
    <div style="max-height:240px;overflow:auto;border:1px solid var(--border-color);border-radius:8px;margin-bottom:6px;">
    ${articles.map((l, i) => {
      const image = (ctx.images || {})[l.item_code];
      return `<label style="display:flex;align-items:center;gap:8px;padding:6px 8px;margin:0;cursor:pointer;border-bottom:1px solid var(--border-color);">
        <input type="checkbox" class="so-avoir-article" data-i="${i}" style="flex:none;">
        ${image ? `<img src="${esc(image)}" loading="lazy" style="width:40px;height:40px;object-fit:contain;flex:none;">`
          : `<span style="width:40px;text-align:center;flex:none;">📦</span>`}
        <span style="flex:1;min-width:0;"><b>${esc(l.item_name || l.item_code)}</b><br>
          <span style="color:#6b7280;font-size:12px;">${esc(l.item_code)} · ${flt(l.qty)} × ${montant(l.rate)}</span></span>
        <span style="white-space:nowrap;">${montant(l.amount)}</span></label>`;
    }).join("")}</div>
    <div class="so-avoir-valeur" style="color:#6b7280;font-size:12px;margin-bottom:8px;"></div>`;
  const coches = () => d.fields_dict.articles.$wrapper.find(".so-avoir-article:checked").toArray()
    .map((el) => articles[el.dataset.i]);

  // Le bouton reste éteint tant qu'il n'y a rien à créer (article rendu, mais retour pas encore enregistré).
  const actualiser = () => {
    const rendu = d.get_value("raison") === RAISON_RETOUR;
    const nom = d.get_value("bl_retour") || "";
    d.fields_dict.detail_retour.$wrapper.html(detail_retour(nom));
    d.get_primary_btn().prop("disabled", rendu && !nom);
  };

  const champs = [
    {
      fieldname: "info",
      fieldtype: "HTML",
      options: `<div style="margin-bottom:8px;color:#6b7280;font-size:12px;">
        <b>${esc(frm.doc.customer || "")}</b> · ${esc(frm.doc.name)}<br>
        ${factures.length
          ? __("Commande facturée ({0}) : ses paiements se lisent sur la facture.", [factures.map(esc).join(", ")])
          : `${__("Reçu sur la commande")} : <b>${montant(paid)}</b>`}<br>
        ${__("L’avoir est un crédit que le client utilise sur une prochaine commande.")}</div>`,
    },
    {
      fieldname: "raison",
      label: __("Pourquoi cet avoir ?"),
      fieldtype: "Select",
      reqd: 1,
      options: [
        { value: "", label: "" },
        { value: RAISON_RETOUR, label: __("Le client a rendu un article") },
        { value: RAISON_SANS, label: __("Sans retour : erreur de prix, trop-payé, geste commercial") },
      ],
      default: d_office ? RAISON_RETOUR : "",
      onchange() {
        if (!d) return;
        if (d.get_value("raison") === RAISON_SANS && d.get_value("bl_retour")) d.set_value("bl_retour", "");
        actualiser();
      },
    },
  ];
  if (retours.length) {
    champs.push({
      fieldname: "bl_retour",
      label: __("Retour concerné"),
      fieldtype: "Select",
      depends_on: "eval:doc.raison=='retour'",
      options: [{ value: "", label: "" }].concat(retours.map((r) => ({ value: r.name, label: libelle(r) }))),
      default: d_office,
      onchange() {
        if (!d) return;
        const nom = d.get_value("bl_retour") || "";
        d.set_value("amount", nom ? par_nom[nom].propose || null : null);
        // Le motif suit le retour tant que personne ne l'a réécrit.
        const actuel = d.get_value("remark") || "";
        if (!actuel || /^Retour \S+ · commande /.test(actuel)) d.set_value("remark", motif_auto(nom));
        actualiser();
      },
    });
  }
  champs.push(
    { fieldname: "detail_retour", fieldtype: "HTML", depends_on: "eval:doc.raison=='retour'" },
    { fieldname: "articles", fieldtype: "HTML", depends_on: "eval:doc.raison=='sans'", options: liste_articles },
    {
      fieldname: "amount",
      label: __("Montant de l'avoir"),
      fieldtype: "Currency",
      depends_on: SAISIE,
      default: d_office ? par_nom[d_office].propose || null : null,
    },
    { fieldname: "remark", label: __("Motif"), fieldtype: "Small Text", depends_on: SAISIE, default: motif_auto(d_office) },
    { fieldname: "posting_date", label: __("Date"), fieldtype: "Date", depends_on: SAISIE, default: frappe.datetime.get_today() }
  );
  if (frappe.user.has_role("Accounts Manager")) {
    champs.push(
      { fieldname: "compta", fieldtype: "Section Break", label: __("Comptabilité"), collapsible: 1 },
      {
        fieldname: "debit_account",
        label: __("Compte de contrepartie (débit)"),
        fieldtype: "Link",
        options: "Account",
        default: "Compte temporaire - compte  d'overture - A&S",
        get_query: () => ({ filters: { is_group: 0, company: frm.doc.company } }),
      },
      { fieldname: "reference", label: __("Référence"), fieldtype: "Data", default: "Avoir " + (frm.doc.customer || "") }
    );
  }

  d = new frappe.ui.Dialog({
    title: __("Créer un avoir client"),
    fields: champs,
    primary_action_label: __("Créer l'avoir"),
    primary_action(values) {
      const refuser = (message) => frappe.msgprint({ title: __("Avoir refusé"), indicator: "red", message });
      const r = values.raison === RAISON_RETOUR ? par_nom[values.bl_retour || ""] : null;
      if (values.raison === RAISON_RETOUR && !r) return;
      if (!(flt(values.amount) > 0)) return refuser(__("Indiquez le montant de l’avoir."));
      values.bl_retour = r ? r.name : null;
      values.deja_vu = r ? r.deja : null;
      values.propose_vu = r ? r.propose : null;
      if (r && flt(values.amount) > flt(r.reste) + 0.0005) {
        return refuser(
          __("L’avoir ({0}) dépasse ce qui reste à rendre pour le retour {1} : {2}.", [montant(values.amount), r.name, montant(r.reste)])
        );
      }
      if (!r) {
        const motif = (values.remark || "").trim();
        if (!motif) return refuser(__("Indiquez le motif : erreur de prix, trop-payé, geste commercial…"));
        const noms = coches().map((l) => `${flt(l.qty)} × ${l.item_code}`).join(", ");
        values.remark = ["Sans retour", noms, motif, `commande ${frm.doc.name}`].filter(Boolean).join(" · ");
      }
      if (flt(values.amount) > paid && paid > 0) {
        frappe.confirm(
          __("Le montant ({0}) dépasse le total payé ({1}). Continuer ?", [montant(values.amount), montant(paid)]),
          () => submit_avoir(frm, d, values)
        );
      } else {
        submit_avoir(frm, d, values);
      }
    },
  });
  d.fields_dict.articles.$wrapper.on("change", ".so-avoir-article", () => {
    const choisis = coches();
    d.fields_dict.articles.$wrapper.find(".so-avoir-valeur").html(choisis.length
      ? `${__("Valeur des articles cochés")} : <b>${montant(choisis.reduce((s, l) => s + flt(l.amount), 0))}</b>` : "");
  });
  d.fields_dict.detail_retour.$wrapper.on("click", ".so-avoir-stock", () => {
    d.hide();
    frappe.route_options = { retour_de: frm.doc.name };
    frappe.set_route("stock-entrepots");
  });
  actualiser();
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
          frappe.model.can_read("Journal Entry")
            ? `<a href="/app/journal-entry/${encodeURIComponent(je)}" target="_blank">${je}</a>` : je,
        ]),
      });
    },
  });
}
