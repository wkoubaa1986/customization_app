/**
 * Régler un retour (31/12/2026, n° 176) : UNE fenêtre pour la commande et pour Stock par entrepôt.
 *
 * Règle de Wassim : on choisit les articles rendus, donc la valeur ; si le client a encore une dette, elle
 * diminue ; ce qui reste devient un avoir, une fois encaissé le chèque ou la traite qui a payé la vente. Le serveur (`reglement_retour.py`) calcule et écrit tout : cette
 * fenêtre ne fait que montrer son aperçu, et ne valide que l'aperçu affiché (`empreinte`).
 */
frappe.provide("aqua");

(() => {
  const API = "customization_app.reglement_retour.";
  const RETOUR = "retour", SANS = "sans", NOUVEAU = "nouveau";
  const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
  const dt = (v) => `${(+v || 0).toLocaleString("fr-FR", { minimumFractionDigits: 3, maximumFractionDigits: 3 })} DT`;
  const jour = (d) => esc(frappe.datetime.str_to_user(d) || d || "");
  const nombre = (v) => Number(String(v == null ? "" : v).trim().replace(",", "."));
  const image = (url) => (url
    ? `<img src="${esc(url)}" loading="lazy" alt="" style="width:44px;height:44px;object-fit:contain;flex:none;border:1px solid var(--border-color);border-radius:8px;background:#fff;">`
    : `<span style="width:44px;text-align:center;flex:none;">📦</span>`);
  const nom_facture = (f) => __("facture n° {0}", [esc(f.numero || f.name)]);
  const gris = "color:var(--text-muted);font-size:12px;";

  // Les choix de l'écran → les arguments du serveur. `null` : rien d'assez complet pour calculer.
  function demande(ctx, choix) {
    const base = { sales_order: ctx.commande };
    if (choix.montant !== null) {
      if (!(choix.montant > 0)) return null;
      base.montant = choix.montant;
    }
    if (choix.raison === SANS) return base.montant ? base : null;
    if (choix.raison !== RETOUR) return null;
    if (choix.source !== NOUVEAU) return choix.source ? { ...base, bl_retour: choix.source } : null;
    return choix.lignes.length ? { ...base, lignes: choix.lignes } : null;
  }

  // Une quantité fausse se dit sur sa ligne, avant tout appel.
  function erreur_quantite(l, qty) {
    if (!(qty > 0)) return __("Quantité à indiquer");
    if (qty > l.maximum) return __("Maximum {0}", [l.maximum]);
    if (l.ensemble && !Number.isInteger(qty)) return __("Un ensemble se rend entier");
    return "";
  }

  function info_html(ctx) {
    const vente = ctx.factures.length ? ctx.factures.map(nom_facture).join(", ")
      : __("reçu sur la commande {0}", [dt(ctx.recu)]);
    const papier = ctx.en_main ? ` · ${__("chèque ou traite pas encore encaissé {0}", [`<b>${dt(ctx.en_main)}</b>`])}` : "";
    return `<div style="margin-bottom:8px;"><b>${esc(ctx.client)}</b> · ${esc(ctx.commande)}
      <div style="${gris}">${vente}${papier} · ${__("dette du client {0}", [`<b>${dt(ctx.dette_client)}</b>`])}</div></div>`;
  }

  function articles_html(ctx) {
    if (!ctx.recevoir) {
      return `<p>${__("Aucun retour à régler. Le magasin enregistre d’abord les articles rendus : « Stock par entrepôt », onglet Retours.")}</p>`;
    }
    if (!ctx.livraisons.length) return `<p>${__("Cette commande n’a aucun article livré à rendre.")}</p>`;
    return ctx.livraisons.map((b, i) => `<div style="${gris}margin-top:6px;">${__("Livré le {0}", [jour(b.date)])} · ${esc(b.name)}</div>
      ${b.motif_refus ? `<p>⚠ ${esc(b.motif_refus)}</p>` : ""}
      ${b.lignes.map((l, j) => `<div style="border-top:1px solid var(--border-color);padding:7px 0;">
        <div style="display:flex;align-items:center;gap:8px;">
          <label style="display:flex;align-items:center;gap:8px;flex:1;min-width:0;margin:0;cursor:pointer;">
            <input type="checkbox" class="rr-article" data-b="${i}" data-l="${j}" ${b.motif_refus ? "disabled" : ""} style="flex:none;width:19px;height:19px;">
            ${image(l.image)}
            <span style="min-width:0;overflow-wrap:anywhere;"><b>${esc(l.item_name || l.item_code)}</b>
              <span style="display:block;${gris}">${esc(l.item_code)} · ${dt(l.prix)}${l.ensemble ? " · " + __("ensemble entier") : ""}${l.impose ? " · " + __("rentre au Magasin") : ""}</span></span></label>
          <input class="form-control rr-qte" inputmode="decimal" aria-label="${__("Quantité de {0}", [esc(l.item_code)])}"
            disabled value="${String(l.maximum).replace(".", ",")}" style="width:62px;flex:none;text-align:right;font-size:16px;padding:6px;">
          <span style="${gris}flex:none;">/ ${String(l.maximum).replace(".", ",")}</span></div>
        <div class="rr-erreur" style="color:var(--red-600,#c0392b);font-size:12px;"></div></div>`).join("")}`).join("");
  }

  // Sans retour : les articles de la vente, pour dire duquel on parle. Ils ne calculent rien.
  function concernes_html(articles) {
    if (!articles.length) return "";
    return `<div style="margin-bottom:4px;">${__("Article concerné, s’il y en a un")}</div>
      <div style="max-height:220px;overflow:auto;border:1px solid var(--border-color);border-radius:8px;margin-bottom:8px;">
      ${articles.map((l, i) => `<label style="display:flex;align-items:center;gap:8px;padding:6px 8px;margin:0;cursor:pointer;">
        <input type="checkbox" class="rr-concerne" data-i="${i}" style="flex:none;">${image(l.image)}
        <span style="flex:1;min-width:0;"><b>${esc(l.item_name || l.item_code)}</b>
        <span style="display:block;${gris}">${esc(l.item_code)} · ${+l.qty} × ${dt(l.rate)}</span></span></label>`).join("")}</div>`;
  }

  // `nouveau` : le stock peut rentrer même quand il n'y a rien à rendre au client.
  function apercu_html(a, commande, nouveau) {
    if (!a.dette_diminuee && !a.avoir) {
      const raison = a.attend
        ? `${__("la vente est payée par un chèque ou une traite pas encore encaissé.")}<div>⏳ ${__("{0} à régler dès l’encaissement : le retour reste affiché dans « Stock par entrepôt », onglet Retours.", [`<b>${dt(a.attend)}</b>`])}</div>`
        : esc(a.raison || __("aucun montant à régler."));
      return `<div style="padding:8px 10px;border-left:4px solid #d46b08;background:var(--bg-orange,#fff7e6);">
        <b>${__("Rien à rendre au client pour l’instant")}</b> : ${raison}
        ${nouveau ? `<div style="${gris}">${__("Vous pouvez quand même valider le retour : les articles rentrent en stock, sans toucher à sa dette ni créer d’avoir.")}</div>` : ""}</div>`;
    }
    const dettes = a.dettes.map((d) => `<div style="${gris}">${esc(d.commande || d.document)} · ${jour(d.date)}${[d.commande, d.document].includes(commande) ? " · " + __("cette vente")
      : d.cette_vente ? " · " + __("même facture") : ""} :
      ${dt(d.avant)} → <b>${dt(d.apres)}</b></div>`).join("");
    return `<div style="padding:10px;border-left:4px solid #1677ff;background:var(--control-bg);border-radius:6px;">
      ${a.dette_diminuee ? `<div>${__("Sa dette diminue de")} <b>${dt(a.dette_diminuee)}</b></div>${dettes}` : `<div>${__("Aucune dette à diminuer.")}</div>`}
      <div style="margin-top:6px;">${a.avoir
        ? `${__("Avoir pour une prochaine commande")} : <b>${dt(a.avoir)}</b>`
        : a.attend ? __("Pas encore d’avoir.") : __("Pas d’avoir : tout a servi à diminuer la dette.")}</div>
      ${a.attend ? `<div style="margin-top:6px;">⏳ ${__("{0} attendent l’encaissement du chèque ou de la traite. Ensuite, le retour redevient « À régler » pour ce reste.", [`<b>${dt(a.attend)}</b>`])}</div>` : ""}
      ${(a.factures || []).length ? `<div style="margin-top:6px;">⚠ ${__("Déjà facturé ({0}) : la facture ne change pas, à signaler au comptable.",
        [a.factures.map(nom_facture).join(", ")])}</div>` : ""}</div>`;
  }

  function libelle_bouton(choix, a) {
    const gestes = [];
    if (choix.raison === RETOUR && choix.source === NOUVEAU) gestes.push(__("valider le retour"));
    if (a && a.dette_diminuee) gestes.push(__("diminuer la dette"));
    if (a && a.avoir) gestes.push(__("créer l’avoir"));
    const texte = gestes.length > 1 ? `${gestes.slice(0, -1).join(", ")} ${__("et")} ${gestes[gestes.length - 1]}` : gestes[0] || __("valider");
    return texte.charAt(0).toUpperCase() + texte.slice(1);
  }

  /** options : { commande, bl_retour, articles: lignes de la commande (sans retour), apres(resultat) }. */
  function ouvrir(options, ctx) {
    const a_regler = ctx.retours.filter((r) => r.a_regler > 0);
    const impose = options.bl_retour && a_regler.find((r) => r.name === options.bl_retour);
    if (options.bl_retour && !impose) {
      frappe.msgprint(__("Ce retour a changé ou il est déjà réglé. Actualisez la page."));
      return;
    }
    const photos = {};
    ctx.livraisons.forEach((b) => b.lignes.forEach((l) => { photos[l.item_code] = l.image; }));
    const concernes = (options.articles || []).map((l) => ({ ...l, image: l.image || photos[l.item_code] }));
    const sources = a_regler.map((r) => ({ value: r.name, label: `${r.name} · ${jour(r.date)} · ${r.articles}` }));
    if (ctx.recevoir && sources.length) sources.push({ value: NOUVEAU, label: __("Un autre retour : choisir les articles") });
    const premiere = impose ? impose.name : a_regler.length ? a_regler[0].name : ctx.recevoir ? NOUVEAU : "";

    let d = null, vu = null, jeton = 0, attente, manuel = false, envoi = false;
    const $z = (champ) => d.fields_dict[champ].$wrapper;
    // `set_df_property` redessine la case et efface ce que l'employé vient d'y taper : seulement si l'état change.
    const cacher = (champ, oui) => {
      if (!!d.fields_dict[champ].df.hidden !== oui) d.set_df_property(champ, "hidden", oui ? 1 : 0);
    };

    const lignes = () => $z("articles").find(".rr-article:checked").toArray().map((el) => {
      const b = ctx.livraisons[el.dataset.b], l = b.lignes[el.dataset.l];
      const $l = $(el).closest("div").parent(), qty = nombre($l.find(".rr-qte").val());
      const erreur = erreur_quantite(l, qty);
      $l.find(".rr-erreur").text(erreur);
      return { dn_detail: l.dn_detail, qty, erreur, livraison: b };
    });
    const lire = () => {
      // Un champ caché ne rend pas toujours sa valeur : le retour imposé ne se lit pas dans la fenêtre.
      const raison = impose ? RETOUR : d.get_value("raison"), choisies = raison === RETOUR ? lignes() : [];
      return {
        raison, source: raison === RETOUR ? (impose || !sources.length ? premiere : d.get_value("source")) : "",
        fausse: choisies.some((l) => l.erreur), livraisons: [...new Set(choisies.map((l) => l.livraison))],
        lignes: choisies.map(({ dn_detail, qty }) => ({ dn_detail, qty })),
        montant: raison === SANS || manuel ? nombre(d.get_value("montant")) : null,
      };
    };
    const bouton = (actif, a) => d.get_primary_btn().prop("disabled", !actif).text(libelle_bouton(lire(), a));

    async function calculer() {
      const mien = ++jeton, choix = lire(), args = choix.fausse ? null : demande(ctx, choix);
      vu = null;
      const nouveau = choix.raison === RETOUR && choix.source === NOUVEAU;
      $z("articles").toggle(nouveau || (choix.raison === RETOUR && !choix.source));
      ["entrepot", "note"].forEach((c) => cacher(c, !(nouveau && choix.lignes.length)));
      if (nouveau && choix.lignes.length && !d.get_value("entrepot")) d.fields_dict.entrepot.set_input(ctx.magasin);
      const vide = choix.raison === RETOUR && (nouveau ? !choix.lignes.length : !choix.source);
      if (!choix.raison || vide) cacher("montant", true);
      if (choix.raison === SANS) { cacher("montant", false); d.fields_dict.montant.set_description(""); }
      bouton(false);
      if (!args) {
        $z("apercu").html(manuel && choix.raison === RETOUR && !choix.fausse && !vide
          ? `<div style="${gris}">${__("Indiquez la valeur à rendre au client pour voir le résultat.")}</div>` : "");
        return;
      }
      $z("apercu").html(`<div style="${gris}">${__("Calcul…")}</div>`);
      let a;
      try { a = (await frappe.call({ method: API + "apercu", args })).message; } catch (e) { a = null; }
      if (mien !== jeton) return;
      if (!a) { $z("apercu").empty(); return; }
      if (choix.raison === RETOUR) {
        cacher("montant", !(a.dette_diminuee || a.avoir));   // rien à rendre maintenant : la raison suffit
        d.fields_dict.montant.set_description(__("Elle diminue sa dette ; ce qui reste devient un avoir. Calculée d’après les articles, vous pouvez la baisser (article abîmé, par exemple). Maximum {0}.", [dt(a.maximum)]));
        if (!manuel) d.fields_dict.montant.set_input(a.valeur);
      }
      $z("apercu").html(apercu_html(a, ctx.commande, nouveau));
      vu = { args, empreinte: a.empreinte, choix };
      bouton(a.dette_diminuee > 0 || a.avoir > 0 || nouveau, a);
    }
    const relancer = () => { jeton++; vu = null; bouton(false); clearTimeout(attente); attente = setTimeout(calculer, 350); };
    const changer = () => { manuel = false; relancer(); };

    d = new frappe.ui.Dialog({
      title: impose ? __("Régler le retour") : __("Retour ou avoir"),
      fields: [
        { fieldname: "info", fieldtype: "HTML", options: info_html(ctx) },
        {
          fieldname: "raison", label: __("Pourquoi ?"), fieldtype: "Select", reqd: 1, hidden: impose ? 1 : 0,
          options: [{ value: "", label: "" }, { value: RETOUR, label: __("Le client rend un article") },
            { value: SANS, label: __("Sans retour : erreur de prix, trop-payé, geste commercial") }],
          default: impose || a_regler.length ? RETOUR : "", onchange: () => d && changer(),
        },
        { fieldname: "source", label: __("Retour concerné"), fieldtype: "Select", depends_on: "eval:doc.raison=='retour'",
          hidden: sources.length && !impose ? 0 : 1, options: sources, default: premiere, onchange: () => d && changer() },
        { fieldname: "articles", fieldtype: "HTML", options: articles_html(ctx) },
        { fieldname: "concernes", fieldtype: "HTML", depends_on: "eval:doc.raison=='sans'", options: concernes_html(concernes) },
        { fieldname: "entrepot", label: __("Où rentre la marchandise"), fieldtype: "Select", hidden: 1,
          options: ctx.entrepots.map((w) => ({ value: w.name, label: w.libelle })) },
        { fieldname: "note", label: __("Note facultative"), fieldtype: "Data", hidden: 1 },
        { fieldname: "montant", label: __("Valeur à rendre au client"), fieldtype: "Currency", hidden: 1 },
        { fieldname: "motif", label: __("Motif"), fieldtype: "Data", depends_on: "eval:doc.raison=='sans'" },
        { fieldname: "apercu", fieldtype: "HTML" },
      ],
      primary_action_label: __("Valider"),
      primary_action: async () => {
        if (!vu || envoi) return;
        const { args, empreinte, choix } = vu;
        const envoyer = { ...args, empreinte };
        if (choix.raison === SANS) {
          const motif = (d.get_value("motif") || "").trim();
          if (!motif) { frappe.msgprint(__("Indiquez le motif : erreur de prix, trop-payé, geste commercial…")); return; }
          const noms = $z("concernes").find(".rr-concerne:checked").toArray().map((el) => concernes[el.dataset.i])
            .map((l) => `${+l.qty} × ${l.item_code}`).join(", ");
          envoyer.motif = [noms, motif].filter(Boolean).join(" · ");
        } else if (choix.source === NOUVEAU) {
          Object.assign(envoyer, { entrepot: d.get_value("entrepot"), note: d.get_value("note") || "",
            versions: Object.fromEntries(choix.livraisons.map((b) => [b.name, b.version])) });
        }
        envoi = true;
        bouton(false);
        try {
          const { message } = await frappe.call({ method: API + "regler", args: envoyer, freeze: true, freeze_message: __("Enregistrement…") });
          if (!message) return;
          d.hide();
          const faits = [(message.bl_retours || []).length ? __("Retour {0}", [message.bl_retours.join(", ")]) : "",
            message.dette_diminuee ? __("dette diminuée de {0}", [dt(message.dette_diminuee)]) : "",
            message.avoir ? __("avoir de {0}", [dt(message.avoir)]) : "",
            message.attend ? __("{0} attendent l’encaissement", [dt(message.attend)]) : ""].filter(Boolean);
          frappe.show_alert({ indicator: "green", message: esc(faits.join(" · ")) }, 8);
          if (options.apres) options.apres(message);
        } catch (e) {                // refusé par le serveur, qui l'a dit : relire avant de réessayer
          relancer();
        } finally { envoi = false; }
      },
    });
    $z("articles").on("change", ".rr-article", (e) => {
      $(e.currentTarget).closest("div").find(".rr-qte").prop("disabled", !e.currentTarget.checked);
      changer();
    });
    $z("articles").on("input", ".rr-qte", changer);
    // Sur l'enveloppe : la case elle-même n'existe qu'une fois le champ affiché.
    $z("montant").on("input", "input", () => { manuel = true; relancer(); });
    d.get_primary_btn().css({ "white-space": "normal", "max-width": "100%" });   // le libellé dit tout : deux lignes au téléphone
    d.show();
    calculer();
  }

  /** Direction : la dette remonte, l'avoir disparaît, les articles restent rendus. */
  aqua.annuler_reglement = (journal_entry, detail, apres) => frappe.confirm(
    `${__("Annuler ce règlement ?")}<br><br>${detail}${__("Si des articles ont été rendus, ils le restent : le retour redevient « À régler ».")}`,
    async () => {
      await frappe.call({ method: API + "defaire", args: { journal_entry }, freeze: true, freeze_message: __("Annulation…") });
      frappe.show_alert({ indicator: "green", message: __("Règlement annulé") });
      apres();
    }, null, __("Annuler le règlement"), __("Fermer"));

  // Même marque que `dette_reglement_retour.TRACE`. Sert aussi aux avoirs sans retour, absents du suivi de Stock.
  frappe.ui.form.on("Journal Entry", {
    refresh(frm) {
      if (frm.doc.docstatus !== 1 || !frappe.user.has_role("Accounts Manager")
        || !(frm.doc.accounts || []).some((a) => (a.user_remark || "").startsWith("Règlement retour v1 "))) return;
      frm.add_custom_button(__("Annuler ce règlement"), () => aqua.annuler_reglement(frm.doc.name,
        `${__("La dette diminuée remonte et l’avoir disparaît.")}<br>`, () => frm.reload_doc()));
    },
  });

  aqua.regler_retour = async (options) => {
    const { message } = await frappe.call({ method: API + "preparer", args: { sales_order: options.commande }, freeze: true });
    if (message) ouvrir(options, message);
  };
  aqua.regler_retour.interne = { demande, erreur_quantite, apercu_html, articles_html, libelle_bouton };   // tests hors site
})();
