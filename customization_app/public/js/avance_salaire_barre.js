// Barre « avance sur salaire » (demande du 26/12/2026), en haut de toutes les pages du Desk, pour celui qui doit agir :
// le gérant a une demande à accorder, l'employé doit confirmer l'argent reçu, la direction décide si l'avance va sur la
// fiche de paie. Une seule barre, la plus urgente (customization_app.avance_salaire.barre) ; un clic ouvre la bonne page.
// Rafraîchie par l'événement temps réel `avance_salaire` et toutes les 2 minutes. Empilée par reunion_barre.js.
(() => {
  const API = "customization_app.avance_salaire.barre";
  let $b = null, cle = null, premier = true;
  const style = `<style id="as-style">
    .as-bandeau { position: fixed; top: 0; left: 0; right: 0; z-index: 1034; background: #0f766e; color: #fff; height: 40px;
      box-sizing: border-box; padding: 0 14px; font-weight: 700; font-size: 14px; cursor: pointer; box-shadow: 0 2px 8px rgba(0,0,0,.2);
      display: flex; justify-content: center; align-items: center; gap: 10px; white-space: nowrap; overflow: hidden; }
    .as-bandeau .as-txt { overflow: hidden; text-overflow: ellipsis; }
    .as-bandeau .as-bt { background: #fff; color: #0f766e; border-radius: 999px; padding: 3px 12px; font-size: 13px; flex: none; }
    /* Sur un téléphone, la phrase entière compte (qui, combien) : deux lignes plutôt que des points de suspension. */
    @media (max-width: 768px) { .as-bandeau { font-size: 12.5px; height: 48px; justify-content: flex-start; }
      .as-bandeau .as-txt { white-space: normal; line-height: 1.25; max-height: 34px; flex: 1; } }
  </style>`;
  const peindre = (a) => {
    if (!a) { if ($b) { $b.remove(); $b = null; } cle = null; premier = false; return; }
    if (!$b) {
      if (!document.getElementById("as-style")) $("head").append(style);
      $b = $('<div class="as-bandeau"><span>💶</span><span class="as-txt"></span><span class="as-bt"></span></div>').appendTo("body");
      $b.on("click", () => frappe.set_route($b.data("lien")));
    }
    $b.data("lien", a.lien);
    $b.find(".as-txt").text(a.texte);
    $b.find(".as-bt").text(a.bouton);
    if (!premier && cle !== a.cle) notifier(a);
    cle = a.cle; premier = false;
  };
  const notifier = (a) => {
    try {
      if (!("Notification" in window)) return;
      if (Notification.permission === "default") Notification.requestPermission();
      if (Notification.permission === "granted") {
        const n = new Notification("💶 Avance sur salaire", { body: a.texte, tag: "as-avance", renotify: true });
        n.onclick = () => { window.focus(); frappe.set_route(a.lien); n.close(); };
      }
    } catch (e) { /* ignoré */ }
  };
  const charger = () => frappe.xcall(API).then(peindre).catch(() => {});
  $(document).on("app_ready", () => {
    if (window.frameElement) return;   // fiche ouverte en fenêtre : l'alerte est déjà dessous
    if (!frappe.session || frappe.session.user === "Guest") return;
    charger();
    setInterval(charger, 120000);
    frappe.realtime.on("avance_salaire", charger);
  });
})();
