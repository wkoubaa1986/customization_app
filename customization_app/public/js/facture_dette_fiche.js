// Fiche d'une facture de vente ou d'achat : « Payé », plus ce qui reste en dette (26/12/2026).
// Vente : dette accordée au client, chèque revenu impayé. Achat : traite pas encore prise par la banque
// (customization_app.facture_dette). La pastille orange se pose à côté du statut, le détail en tête de fiche.
// « Payé » ne change pas. Le même fichier sert aux deux fiches.
(() => {
  if (window.__facture_dette_fiche) return;
  window.__facture_dette_fiche = true;
  const STYLE = "background:#ffedd5;color:#c2410c";

  function oter(frm) {
    frm.page.wrapper.find(".fd-pastille-fiche").remove();
    $(frm.wrapper).find(".fd-detail").remove();
  }

  function montrer(frm) {
    oter(frm);
    if (frm.is_new() || frm.doc.docstatus !== 1) return;
    const nom = frm.doc.name;
    const moi = (frm.__fd_appel = (frm.__fd_appel || 0) + 1);
    frappe.call({ method: "customization_app.facture_dette.dettes", args: { doctype: frm.doctype, factures: [nom] } }).then((r) => {
      const d = (r.message || {})[nom];
      if (moi !== frm.__fd_appel || frm.doc.name !== nom) return;
      oter(frm);
      if (!d) return;
      const $statut = frm.page.wrapper.find(".page-head .indicator-pill").first();
      const $pastille = $(`<span class="indicator-pill no-indicator-dot fd-pastille-fiche" style="${STYLE};font-weight:600;margin-left:6px;white-space:nowrap"></span>`)
        .text("💳 " + __("Dette restante : {0} DT", [d.total_texte]));
      // Sur téléphone l'en-tête n'a pas la place (la pastille passait sous les boutons) : le bloc du dessous suffit.
      if (!frappe.is_mobile()) {
        if ($statut.length) $statut.after($pastille); else frm.page.wrapper.find(".page-head .title-area").first().append($pastille);
      }
      // Une facture soldée par beaucoup de petites pièces : les six premières, puis le compte des autres.
      const toutes = d.lignes || [];
      const lignes = toutes.slice(0, 6).map((l) => `<li>${frappe.utils.escape_html(l.texte)}</li>`).join("")
        + (toutes.length > 6 ? `<li>${__("… et {0} autres pièces", [toutes.length - 6])}</li>` : "");
      $(`<div class="fd-detail" style="margin:10px 15px 0;padding:10px 12px;border-radius:10px;${STYLE}">
          <div>💳 ${d.phrase}</div><ul style="margin:6px 0 0;padding-left:18px">${lignes}</ul>
          ${d.reste_texte ? `<div>${frappe.utils.escape_html(d.reste_texte)}</div>` : ""}</div>`).prependTo($(frm.wrapper).find(".form-layout").first());
    });
  }

  ["Sales Invoice", "Purchase Invoice"].forEach((doctype) => frappe.ui.form.on(doctype, { refresh: montrer }));
})();
