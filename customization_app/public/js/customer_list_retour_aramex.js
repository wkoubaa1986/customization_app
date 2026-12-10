// Afficher les retours constatés à côté du nom, sur la page courante de la liste.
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
        const retour = badges[lien.dataset.name]?.retour_aramex;
        if (retour && lien.isConnected && !lien.nextElementSibling?.classList.contains("aw-badge-client")) {
          $(lien).after(window.aw_badges.pastille(retour.badge, retour.detail));
        }
      }
    }
  };
})();
