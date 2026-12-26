// Fenêtre de discussion Raven en bas à gauche du Desk, sur ordinateur (26/12/2026).
// Raven 3 a retiré la sienne (« show_raven_on_desk ») ; l'équipe l'utilise pendant qu'elle travaille dans ERPNext.
// Un onglet « 💬 Raven » avec le nombre de conversations non lues ; un clic ouvre Raven dans un cadre, sans quitter la page.
// Raven 2 a encore sa propre fenêtre : ce script ne fait alors rien. Téléphone : rien non plus, comme avant.
//
// À gauche, comme l'ancienne : les pastilles « Caisse » et « Atelier » sont à droite, « Accorder » est au-dessus d'elle.
// La classe `raven-chat` est gardée exprès : les fenêtres de document et l'optimisation la masquent déjà.
(() => {
  const API = "raven.api.raven_message.get_unread_count_for_channels";
  let $f = null, dernier = 0;

  const style = `<style id="rf-style">
    .raven-chat.rf { position: fixed; left: 18px; bottom: 0; z-index: 1021; width: 230px; box-shadow: 0 0 14px rgba(0,0,0,.18);
      border-radius: 10px 10px 0 0; background: var(--card-bg, #fff); border: 1px solid var(--border-color, #e2e8f0); border-bottom: 0; }
    .raven-chat.rf.ouvert { width: 400px; z-index: 1031; }
    .rf-tete { display: flex; align-items: center; gap: 8px; height: 38px; padding: 0 12px; cursor: pointer; font-weight: 600; user-select: none; }
    .rf-tete .rf-n { background: #dc2626; color: #fff; border-radius: 999px; padding: 0 8px; font-size: 12px; line-height: 20px; }
    .rf-tete .rf-grand { margin-left: auto; font-size: 12px; font-weight: 500; color: var(--text-muted); display: none; }
    .rf.ouvert .rf-grand { display: inline; }
    .rf-cadre { display: none; width: 100%; height: min(600px, calc(100vh - 140px)); border: 0; border-top: 1px solid var(--border-color, #e2e8f0); }
    .rf.ouvert .rf-cadre { display: block; }
  </style>`;

  const compter = () => {
    const appel = ++dernier;
    frappe.xcall(API).then((r) => {
      if (appel !== dernier || !$f) return;
      const n = (r || []).filter((c) => c.unread_count).length;      // des conversations, comme les pastilles de Raven 3
      $f.find(".rf-n").text(n > 99 ? "99+" : n).toggle(n > 0);
    }).catch(() => {});
  };

  const basculer = () => {
    const ouvert = $f.toggleClass("ouvert").hasClass("ouvert");
    const cadre = $f.find(".rf-cadre")[0];
    if (ouvert && !cadre.getAttribute("src")) cadre.setAttribute("src", "/raven");
    if (!ouvert) setTimeout(compter, 1500);
  };

  $(document).on("app_ready", () => {
    const version = parseInt(((frappe.boot.versions || {}).raven || "0").split(".")[0], 10);
    if (version < 3 || window.self !== window.top || frappe.is_mobile() || !frappe.user.has_role("Raven User") || $f) return;
    if (!document.getElementById("rf-style")) $("head").append(style);
    $f = $(`<div class="raven-chat rf">
      <div class="rf-tete"><span>💬 Raven</span><span class="rf-n" style="display:none"></span>
        <a class="rf-grand" href="/raven" target="_blank" rel="noopener">${__("Ouvrir en grand")} ↗</a></div>
      <iframe class="rf-cadre" title="Raven" allow="microphone; clipboard-write"></iframe></div>`).appendTo(document.body);
    $f.find(".rf-tete").on("click", (e) => { if (!$(e.target).closest(".rf-grand").length) basculer(); });
    compter();
    frappe.realtime.on("raven:unread_channel_count_updated", (e) => {
      if (e && e.play_sound && e.sent_by !== frappe.session.user && !$f.hasClass("ouvert")) frappe.utils.play_sound("raven_notification");
      compter();
    });
  });
})();
