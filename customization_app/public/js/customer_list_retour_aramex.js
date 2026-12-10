// Enrichit les colonnes de badges visibles et affiche les retours à côté du nom.
(() => {
  const settings = frappe.listview_settings.Customer ||= {};
  const refresh = settings.refresh;
  settings.refresh = async function (listview) {
    if (refresh) refresh.call(this, listview);
    const liens = listview.$result.find(".list-subject a[data-name]").toArray();
    for (let debut = 0; debut < liens.length; debut += 500) {
      const lot = liens.slice(debut, debut + 500);
      const clients = lot.map(lien => lien.dataset.name);
      const badges = await frappe.xcall("customization_app.badges_client.pour_clients", {clients});
      for (const lien of lot) {
        const client = lien.dataset.name, b = badges[client];
        if (!b || !lien.isConnected) continue;
        const nom = lien.textContent.trim() || client;
        const $ligne = $(lien).closest(".list-row");
        for (const famille of ["paiement", "entretien"]) {
          const champ = "custom_badge_" + famille;
          const $pill = $ligne.find(`.indicator-pill[data-filter^="${champ},=,"]`);
          if (!$pill.length || !b[famille]?.badge) continue;
          const filtre = $pill.attr("data-filter");
          const $cell = $pill.parent().removeAttr("title");
          $cell.html(window.aw_badges.afficher(b[famille], {famille, client, nom, compact: true}));
          $("<button>", {type: "button", class: "btn btn-xs btn-link filterable", "data-filter": filtre,
            title: __("Filtrer sur ce badge"), "aria-label": __("Filtrer sur ce badge")})
            .html(frappe.utils.icon("filter", "xs")).appendTo($cell);
        }
        if (b.retour_aramex && !lien.nextElementSibling?.classList.contains("aw-retour-liste")) {
          $("<span>", {class: "aw-retour-liste"}).html(window.aw_badges.afficher(b.retour_aramex, {nom})).insertAfter(lien);
        }
      }
    }
  };
})();
