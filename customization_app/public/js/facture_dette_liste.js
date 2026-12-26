// Listes des factures de vente et d'achat : « Payé », mais combien reste-t-il en dette ? (26/12/2026)
//
// Vente : la facture est soldée par une dette accordée au client (ou un chèque revenu impayé). Achat : par une traite que
// la banque n'a pas encore prise. La pastille orange, sous la ligne, donne ce qui reste dû (customization_app.facture_dette).
// « Payé » ne change pas.
//
// ⚠️ ON ÉTEND, ON NE REMPLACE PAS : ERPNext (et bank_retenue_sync pour les achats) posent déjà leurs réglages sur ces
// listes. Le même fichier sert aux deux : chaque liste le charge, d'où la marque `__dette_posee`.
(() => {
  let appel = 0;

  function css() {
    if (document.getElementById("fd-css")) return;
    $(`<style id="fd-css">
      .list-row-container.fd-avec-dette .list-row { height: auto; min-height: 40px; position: relative; padding-top: 4px; padding-bottom: 24px; }
      .fd-ligne2 { position: absolute; left: 41px; right: 15px; bottom: 4px; line-height: 1; min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
      .fd-pastille { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 11px; font-weight: 600; background: #ffedd5; color: #c2410c; }
    </style>`).appendTo(document.head);
  }

  function poser(listview) {
    const lignes = {};
    listview.$result.find(".list-row-container").each((_, el) => {
      const nom = $(el).find(".list-row-checkbox").attr("data-name");
      if (nom) lignes[nom] = $(el);
      $(el).removeClass("fd-avec-dette").find(".fd-ligne2").remove();
    });
    const noms = Object.keys(lignes);
    if (!noms.length) return;
    const moi = ++appel;
    // Pas de `freeze` : la liste n'attend jamais une décoration.
    frappe.call({ method: "customization_app.facture_dette.dettes", args: { doctype: listview.doctype, factures: noms } }).then((r) => {
      if (moi !== appel) return;
      const dettes = r.message || {};
      if (!Object.keys(dettes).length) return;
      css();
      Object.entries(dettes).forEach(([nom, d]) => {
        const $ligne = lignes[nom];
        if (!$ligne) return;
        const $pastille = $('<span class="fd-pastille"></span>').text("💳 " + __("Dette restante : {0} DT", [d.total_texte]) + " · " + d.resume)
          .attr("title", (d.lignes || []).map((x) => x.texte).concat(d.reste_texte || []).join("\n"));
        $ligne.find(".fd-ligne2").remove();
        $ligne.addClass("fd-avec-dette").find(".list-row").first().append($('<div class="fd-ligne2"></div>').append($pastille));
      });
    });
  }

  ["Sales Invoice", "Purchase Invoice"].forEach((doctype) => {
    const reglages = (frappe.listview_settings[doctype] = frappe.listview_settings[doctype] || {});
    if (reglages.__dette_posee) return;
    reglages.__dette_posee = true;
    const precedent = reglages.refresh;
    reglages.refresh = function (listview) {
      if (precedent) precedent.call(this, listview);
      if (listview.doctype === doctype) poser(listview);
    };
  });
})();
