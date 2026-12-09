// Frais d'approche d'un conteneur d'import (09/12/2026, frais_approche.py).
//
// « D'habitude j'ai des frais locaux et bancaires que j'intègre dans le prix d'achat ; lors de la création de la
// commande d'achat, un module qui me permet facilement de faire ça, comme droit de douane, frais de transport. »
// La commande reste au prix du fournisseur ; ses frais (estimés puis réels) sont posés ici, répartis sur les articles,
// et versés dans la valeur du stock quand la direction valide la réception. Le comptage (Hedi) et sa validation
// (Nejib) ne voient ni prix ni frais.
//
// Chargé sur la commande d'achat, la réception et la Liste Commande Import (doctype_js) : `aw_frais_approche(commande)`
// ouvre la fenêtre.

(function () {
  const API = "customization_app.frais_approche.";
  const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
  const MODE_UI = { montant: "DT", pct: "%" };
  const MODE_SRV = { DT: "montant", "%": "pct" };
  const REP_UI = { valeur: "valeur", volume: "volume", quantite: "quantité" };
  const REP_SRV = { valeur: "valeur", volume: "volume", "quantité": "quantite" };
  const n3 = (v) => format_number(v || 0, null, 3);
  const dt = (v) => `${n3(v)} DT`;
  const coef = (c) => (c ? `×${format_number(c, null, 3)}` : "—");

  function vers_grille(frais) {
    return (frais || []).map((f, i) => ({
      idx: i + 1, type: f.type, libelle: f.libelle || "", mode: MODE_UI[f.mode] || "DT", valeur: f.valeur || 0, reel: f.reel || 0,
      repartition: REP_UI[f.repartition] || "valeur", famille: f.famille || "", compte: f.compte || "",
      ecritures: JSON.stringify(f.ecritures || []),
    }));
  }

  function depuis_grille(rows) {
    return (rows || []).filter((r) => r.type).map((r) => {
      let ecritures = [];
      try { ecritures = JSON.parse(r.ecritures || "[]"); } catch (e) { ecritures = []; }
      return {
        type: r.type, libelle: r.libelle || "", mode: MODE_SRV[r.mode] || "montant", valeur: flt(r.valeur), reel: flt(r.reel),
        repartition: REP_SRV[r.repartition] || "valeur", famille: r.famille || "", compte: r.compte || "", ecritures,
      };
    });
  }

  window.aw_frais_approche = async function (commande, opts) {
    opts = opts || {};
    const v0 = (await frappe.call({ method: API + "etat", args: { commande }, freeze: true })).message;
    let vue = null;
    let minuterie = null;
    let modifie = false;                 // l'écran appelant n'est rafraîchi qu'à la fermeture, et seulement si besoin
    const plus_tard = () => { clearTimeout(minuterie); minuterie = setTimeout(apercu, 400); };
    // Changer le type d'une ligne : sa répartition et son compte suivent (sauf compte choisi à la main).
    const type_change = function () {
      const row = this.doc;
      if (row && row.type) {
        row.repartition = REP_UI[v0.repartitions_defaut[row.type]] || "valeur";
        if (!row.compte || Object.values(v0.comptes_defaut).includes(row.compte)) row.compte = v0.comptes_defaut[row.type] || "";
        grille().refresh();
      }
      plus_tard();
    };
    const d = new frappe.ui.Dialog({
      title: __("💰 Frais d’approche") + " — " + commande,
      size: "extra-large",
      fields: [
        { fieldtype: "HTML", fieldname: "entete" },
        {
          fieldtype: "Table", fieldname: "frais", label: __("Frais du conteneur (HT, en dinars)"), in_place_edit: true,
          data: [], fields: [
            { fieldtype: "Select", fieldname: "type", label: __("Frais"), options: v0.types.join("\n"), in_list_view: 1, columns: 2, reqd: 1, onchange: type_change },
            { fieldtype: "Data", fieldname: "libelle", label: __("Précision"), in_list_view: 1, columns: 2 },
            { fieldtype: "Select", fieldname: "mode", label: __("En"), options: "DT\n%", default: "DT", in_list_view: 1, columns: 1, onchange: plus_tard },
            { fieldtype: "Float", fieldname: "valeur", label: __("Estimé"), precision: 3, in_list_view: 1, columns: 1, onchange: plus_tard },
            { fieldtype: "Float", fieldname: "reel", label: __("Réel (DT)"), precision: 3, in_list_view: 1, columns: 1, onchange: plus_tard },
            { fieldtype: "Select", fieldname: "repartition", label: __("Réparti"), options: "valeur\nvolume\nquantité", default: "valeur", in_list_view: 1, columns: 1, onchange: plus_tard },
            { fieldtype: "Link", fieldname: "famille", label: __("Famille"), options: "Item Group", in_list_view: 1, columns: 1, onchange: plus_tard },
            { fieldtype: "Select", fieldname: "compte", label: __("Compte"), options: [""].concat(v0.comptes).join("\n"), in_list_view: 1, columns: 1 },
            { fieldtype: "Data", fieldname: "ecritures", hidden: 1 },
          ],
        },
        { fieldtype: "HTML", fieldname: "apercu" },
        { fieldtype: "HTML", fieldname: "stock" },
      ],
      primary_action_label: __("Enregistrer"),
      primary_action: () => enregistrer().then(() => frappe.show_alert({ message: __("Frais d’approche enregistrés"), indicator: "green" }, 4)),
    });
    const grille = () => d.fields_dict.frais.grid;
    const lignes = () => depuis_grille(d.fields_dict.frais.df.data);
    d.onhide = () => { if (modifie && opts.apres) opts.apres(); };

    const remplir = (frais) => {
      d.fields_dict.frais.df.data = vers_grille(frais);
      grille().refresh();
    };

    const peindre = (v) => {
      vue = v;
      const c = v.commande;
      const k = v.calcul;
      const etrangere = c.currency !== v.devise_societe;
      const lc = v.frais_lc_banque || {};
      const enregistre = v.enregistre_le
        ? `${__("Enregistrés le")} ${frappe.datetime.str_to_user(v.enregistre_le)}`
        : (v.propose_de ? `<b>${__("Proposés d’après")} <a href="/app/purchase-order/${encodeURIComponent(v.propose_de)}">${esc(v.propose_de)}</a></b> ${__("(le réel de ce conteneur devient l’estimé) : vérifiez, puis enregistrez.")}`
          : `<b>${__("Premier conteneur avec ce module")}</b> : ${__("mettez les frais que vous connaissez, même estimés ; les lignes vides sont ignorées.")}`);
      let blocLc = "";
      if ((lc.ecritures || []).length) {
        const refs = lc.ecritures.map((e) => `${esc(e.ref)} ${n3(e.ht)} DT${e.prise_par ? ` (${__("repris par")} ${esc(e.prise_par)})` : e.ici ? " ✓" : ""}`).join(" · ");
        blocLc = `<div class="alert alert-info small" style="margin:6px 0">🏦 ${__("Frais de LC déjà classés par l’outil bancaire pour ce fournisseur depuis le")} ${frappe.datetime.str_to_user(lc.depuis)} : ${refs}
          ${lc.disponible > 0 ? ` <button class="btn btn-default btn-xs" data-action="reprendre-lc">${__("Reprendre")} ${dt(lc.disponible)} ${__("dans « Frais LC »")}</button>` : ""}</div>`;
      }
      d.fields_dict.entete.$wrapper.html(`
        <div class="small" style="margin-bottom:6px">
          <b>${esc(c.supplier)}</b>${c.lci ? ` · <a href="/app/liste-commande-import/${encodeURIComponent(c.lci)}">${esc(c.lci)}</a>${c.conteneur ? ` · ${__("conteneur")} ${c.conteneur}` : ""}` : ""}
          ${etrangere ? ` · 1 ${esc(c.currency)} = ${format_number(c.conversion_rate, null, 4)} ${esc(v.devise_societe)}` : ""}
          ${c.docstatus === 0 ? ` · <span class="text-warning">${__("commande en brouillon")}</span>` : ""}
        </div>
        <div class="text-muted small">${enregistre}<br>
          ${__("Montants HT : la TVA (douane, transitaire, banque) se déduit, elle n’entre pas dans le prix de revient. « Droits de douane » = les droits seuls. En % : pourcentage de la marchandise (de sa famille si la ligne en a une). Le réel, quand il est saisi, remplace l’estimé.")}
        </div>${blocLc}`);
      d.fields_dict.entete.$wrapper.find("[data-action=reprendre-lc]").on("click", () => reprendre_lc());

      const fraisRows = (v.frais || []).filter((f) => f.montant > 0).map((f) => `<tr>
          <td>${esc(f.type)}${f.libelle ? ` <span class="text-muted">— ${esc(f.libelle)}</span>` : ""}${f.famille ? ` <span class="badge">${esc(f.famille)}</span>` : ""}</td>
          <td class="text-right">${dt(f.montant)}${f.reel > 0 ? ` <span class="text-success" title="${__("réel")}">●</span>` : ` <span class="text-muted" title="${__("estimé")}">○</span>`}</td>
          <td>${esc(v.libelles_repartition[f.cle] || f.cle)}${f.mode === "pct" ? ` · ${format_number(f.valeur, null, 2)} % ${__("de")} ${dt(f.base)}` : ""}</td>
          <td class="text-warning">${esc(f.alerte || "")}</td></tr>`).join("");
      const art = (k.articles || []).map((a) => `<tr>
          <td>${esc(a.item_code)}<div class="text-muted" style="font-size:11px">${esc(a.item_name || "")}</div></td>
          <td class="text-right">${format_number(a.qty, null, 0)}</td>
          ${etrangere ? `<td class="text-right">${format_number(a.rate, null, 3)} ${esc(c.currency)}</td>` : ""}
          <td class="text-right">${n3(a.qty ? a.valeur / a.qty : 0)}</td>
          <td class="text-right">${n3(a.qty ? a.frais / a.qty : 0)}</td>
          <td class="text-right"><b>${n3(a.revient_unitaire)}</b></td>
          <td class="text-right">${coef(a.coefficient)}</td>
          <td class="text-right text-muted">${a.volume ? format_number(a.volume, null, 3) : "—"}</td></tr>`).join("");
      d.fields_dict.apercu.$wrapper.html(`
        <div style="display:flex;gap:18px;flex-wrap:wrap;margin:8px 0;font-size:13px">
          <div>${__("Marchandise")}<br><b>${dt(k.valeur)}</b></div>
          <div>${__("Frais d’approche")}<br><b>${dt(k.total_frais)}</b></div>
          <div>${__("Prix de revient")}<br><b>${dt(k.valeur + k.total_frais)}</b></div>
          <div>${__("Coefficient")}<br><b style="font-size:16px">${coef(k.coefficient)}</b></div>
        </div>
        ${k.non_reparti > 0.0005 ? `<div class="alert alert-warning small">${dt(k.non_reparti)} ${__("de frais ne sont répartis sur aucun article (voir les alertes).")}</div>` : ""}
        ${fraisRows ? `<table class="table table-condensed small" style="margin-bottom:6px"><thead><tr><th>${__("Frais")}</th><th class="text-right">${__("Montant")}</th><th>${__("Réparti")}</th><th></th></tr></thead><tbody>${fraisRows}</tbody></table>` : ""}
        <div style="max-height:320px;overflow:auto;border:1px solid var(--border-color);border-radius:6px">
          <table class="table table-condensed small" style="margin:0"><thead style="position:sticky;top:0;background:var(--card-bg)"><tr>
            <th>${__("Article")}</th><th class="text-right">${__("Qté")}</th>${etrangere ? `<th class="text-right">${__("Prix fournisseur")}</th>` : ""}
            <th class="text-right">${__("En DT / u")}</th><th class="text-right">${__("Frais / u")}</th><th class="text-right">${__("Prix de revient / u")}</th>
            <th class="text-right">${__("Coef.")}</th><th class="text-right">m³</th></tr></thead><tbody>${art}</tbody></table>
        </div>`);
      peindre_stock(v);
    };

    const peindre_stock = (v) => {
      const a = v.applique;
      const recs = v.receptions || [];
      let html = `<div style="margin-top:10px"><b>${__("Stock")}</b> — `;
      if (!recs.length) {
        html += `<span class="text-muted">${__("pas encore de réception : les frais seront versés dans le stock quand vous validerez la réception du conteneur (après le comptage de Hedi et la validation de Nejib).")}</span>`;
      } else {
        html += recs.map((r) => {
          const lien = `<a href="/app/purchase-receipt/${encodeURIComponent(r.name)}">${esc(r.name)}</a>`;
          return r.docstatus === 0
            ? `${lien} <span class="text-warning">${__("brouillon")}</span> <button class="btn btn-primary btn-xs" data-action="valider" data-pr="${esc(r.name)}">${__("✅ Valider la réception avec ses frais")}</button>`
            : `${lien} ${__("validée le")} ${frappe.datetime.str_to_user(r.posting_date)}`;
        }).join(" · ");
        const validees = recs.some((r) => r.docstatus === 1);
        if (a && a.a_jour) {
          html += `<div class="text-success small">✅ ${__("Frais versés dans le stock le")} ${frappe.datetime.str_to_user(a.le)} : ${dt(a.total)} (${(a.bons || []).map((b) => `<a href="/app/landed-cost-voucher/${encodeURIComponent(b.lcv)}">${esc(b.lcv)}</a>`).join(", ")})
            <button class="btn btn-default btn-xs" data-action="retirer">${__("↩ Retirer du stock")}</button></div>`;
        } else if (a) {
          html += `<div class="text-danger small">⚠ ${__("Le stock n’est plus à jour : les frais ou les réceptions ont changé depuis le")} ${frappe.datetime.str_to_user(a.le)}.
            <button class="btn btn-primary btn-xs" data-action="appliquer">${__("🔁 Mettre à jour le stock")}</button></div>`;
        } else if (validees) {
          html += `<div class="text-danger small">⚠ ${__("Réception validée, frais pas encore versés dans le stock.")}
            <button class="btn btn-primary btn-xs" data-action="appliquer">${__("💰 Verser les frais dans le stock")}</button></div>`;
        }
      }
      html += "</div>";
      d.fields_dict.stock.$wrapper.html(html);
      const $w = d.fields_dict.stock.$wrapper;
      $w.find("[data-action=valider]").on("click", (e) => {
        const pr = $(e.currentTarget).attr("data-pr");
        frappe.confirm(`${__("Valider la réception")} <b>${esc(pr)}</b> ${__("et verser")} <b>${dt(vue.calcul.total_frais)}</b> ${__("de frais d’approche dans la valeur du stock ?")}<br><span class="text-muted small">${__("Le stock entre aux quantités comptées ; abîmées et manquantes ne portent pas de frais.")}</span>`,
          () => enregistrer().then(() => frappe.call({ method: API + "valider_reception", args: { reception: pr }, freeze: true, freeze_message: __("Validation de la réception…") }))
            .then(() => { frappe.show_alert({ message: __("Réception validée, frais versés dans le stock"), indicator: "green" }, 6); return recharger(); }));
      });
      $w.find("[data-action=appliquer]").on("click", () => enregistrer()
        .then(() => frappe.call({ method: API + "appliquer", args: { commande }, freeze: true, freeze_message: __("Frais versés dans le stock…") }))
        .then((r) => { frappe.show_alert({ message: __("Stock à jour"), indicator: "green" }, 5); apres(r.message); }));
      $w.find("[data-action=retirer]").on("click", () => frappe.confirm(__("Annuler les bons de frais d’approche ? Le stock revient au prix du fournisseur (les frais restent enregistrés)."),
        () => frappe.call({ method: API + "retirer", args: { commande }, freeze: true }).then((r) => apres(r.message))));
    };

    const apres = (v, change = true) => {
      remplir(v.frais);
      peindre(v);
      if (change) modifie = true;
    };

    const recharger = () => frappe.call({ method: API + "etat", args: { commande } }).then((r) => apres(r.message));

    const enregistrer = () => frappe.call({ method: API + "enregistrer", args: { commande, frais: JSON.stringify(lignes()) }, freeze: true })
      .then((r) => { apres(r.message); return r.message; });

    const reprendre_lc = () => {
      const lc = vue.frais_lc_banque || {};
      const rows = d.fields_dict.frais.df.data;
      let r = rows.find((x) => x.type === "Frais LC");
      if (!r) {
        r = { idx: rows.length + 1, type: "Frais LC", libelle: "", mode: "DT", valeur: 0, reel: 0, repartition: "valeur", famille: "", compte: vue.comptes_defaut["Frais LC"] || "", ecritures: "[]" };
        rows.push(r);
      }
      let deja = [];
      try { deja = JSON.parse(r.ecritures || "[]"); } catch (e) { deja = []; }
      const noms = Array.from(new Set(deja.concat(lc.noms_disponibles || [])));   // déjà repris ici + encore libres
      const total = (lc.ecritures || []).filter((e) => noms.includes(e.name)).reduce((s, e) => s + flt(e.ht), 0);
      r.ecritures = JSON.stringify(noms);
      r.reel = Math.round(total * 1000) / 1000;
      r.mode = "DT";
      if (!flt(r.valeur)) r.valeur = r.reel;
      grille().refresh();
      apercu();
    };

    const apercu = () => frappe.call({ method: API + "apercu", args: { commande, frais: JSON.stringify(lignes()) } })
      .then((r) => peindre(r.message));

    d.show();
    apres(v0, false);
    if (!v0.enregistre_le) {
      // Comptes proposés sur les lignes qui n'en ont pas (Frais LC → compte d'attente de la banque).
      d.fields_dict.frais.df.data.forEach((x) => { if (!x.compte) x.compte = v0.comptes_defaut[x.type] || ""; });
      grille().refresh();
    }
    return d;
  };

  // ── Commande d'achat : bouton + ligne de résumé ─────────────────────────────────────────────────────────────────
  frappe.ui.form.on("Purchase Order", {
    refresh(frm) {
      if (frm.is_new() || !frm.fields_dict.custom_frais_approche) return;
      if (!frm.doc.custom_lci && !frm.doc.custom_frais_approche) return;
      frappe.call({ method: API + "pour_commande", args: { commande: frm.doc.name } }).then((r) => {
        const m = r.message || {};
        if (!m.direction) return;
        frm.add_custom_button(__("💰 Frais d’approche"), () => aw_frais_approche(frm.doc.name, { apres: () => frm.reload_doc() }));
        const s = m.resume;
        if (s) {
          const etat = { estimes: __("estimés, pas encore dans le stock"), appliques: __("versés dans le stock"), a_mettre_a_jour: __("stock à mettre à jour") }[s.statut];
          frm.dashboard.add_comment(`💰 ${__("Frais d’approche")} : <b>${dt(s.total)}</b> (${coef(s.coefficient)}) — ${etat}`, s.statut === "a_mettre_a_jour" ? "red" : "blue", true);
        }
      });
    },
  });

  // ── Réception : valider avec les frais, ou les verser après coup ─────────────────────────────────────────────────
  frappe.ui.form.on("Purchase Receipt", {
    refresh(frm) {
      if (frm.is_new() || frm.doc.docstatus === 2) return;
      if (!(frm.doc.items || []).some((it) => it.purchase_order)) return;
      frappe.call({ method: API + "pour_reception", args: { reception: frm.doc.name } }).then((r) => {
        const cdes = (r.message || {}).commandes || [];
        if (!cdes.length) return;
        const total = cdes.reduce((s, c) => s + flt(c.total), 0);
        cdes.forEach((c) => frm.add_custom_button(`💰 ${c.commande}`, () => aw_frais_approche(c.commande, { apres: () => frm.reload_doc() }), __("Frais d’approche")));
        if (frm.doc.docstatus === 0) {
          frm.dashboard.add_comment(`💰 ${__("Ce conteneur a")} <b>${dt(total)}</b> ${__("de frais d’approche : validez avec « ✅ Valider avec les frais d’approche » pour qu’ils entrent dans la valeur du stock.")}`, "orange", true);
          frm.add_custom_button(__("✅ Valider avec les frais d’approche"), () => frappe.confirm(
            `${__("Valider la réception et verser")} <b>${dt(total)}</b> ${__("de frais d’approche dans la valeur du stock ?")}`,
            () => frappe.call({ method: API + "valider_reception", args: { reception: frm.doc.name }, freeze: true, freeze_message: __("Validation…") })
              .then(() => { frappe.show_alert({ message: __("Réception validée, frais versés dans le stock"), indicator: "green" }, 6); frm.reload_doc(); }),
          )).addClass("btn-primary");
          return;
        }
        const manque = cdes.filter((c) => c.statut !== "appliques");
        if (!manque.length) {
          frm.dashboard.add_comment(`💰 ${__("Frais d’approche versés dans le stock")} : <b>${dt(total)}</b>`, "green", true);
          return;
        }
        frm.dashboard.add_comment(`⚠ ${__("Frais d’approche pas encore (ou plus) dans la valeur du stock")} : ${manque.map((c) => `${esc(c.commande)} ${dt(c.total)}`).join(", ")}`, "red", true);
        manque.forEach((c) => frm.add_custom_button(`${c.statut === "estimes" ? "💰 " + __("Verser") : "🔁 " + __("Mettre à jour")} — ${c.commande}`, () =>
          frappe.call({ method: API + "appliquer", args: { commande: c.commande }, freeze: true, freeze_message: __("Frais versés dans le stock…") })
            .then(() => { frappe.show_alert({ message: __("Stock à jour"), indicator: "green" }, 5); frm.reload_doc(); }), __("Frais d’approche")));
      });
    },
  });
})();
