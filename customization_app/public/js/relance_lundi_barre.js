// Barre « clients à relancer cette semaine » (sa demande du 11/12/2026) : chaque lundi, l'employé qui a une part de
// dette à relancer — tous sauf la personne du suivi de tous les jours (Salma) — la voit en haut de toutes les pages
// du Desk. BLEUE, ROUGE à partir du jeudi. Elle s'éteint TOUTE SEULE, client par client : dès qu'une relance est
// tracée depuis lundi (📞 / SMS / e-mail de « Relance paiements »), que la dette est réglée ou que le client n'est plus
// à lui. Pas de bouton « fermer » (customization_app.relance_alerte). L'empilement est fait par reunion_barre.js.
(() => {
  const API = "customization_app.relance_alerte.ma_barre";
  let $b = null, dernier = 0;

  const style = `<style id="rl-style">
    .rl-bandeau { position: fixed; top: 0; left: 0; right: 0; z-index: 1035; height: 40px; box-sizing: border-box;
      padding: 0 14px; font-weight: 700; font-size: 14px; display: flex; justify-content: center; align-items: center;
      gap: 10px; white-space: nowrap; overflow: hidden; box-shadow: 0 2px 8px rgba(0,0,0,.2); }
    .rl-bandeau.bleu { background: #1d4ed8; color: #fff; }
    .rl-bandeau.rouge { background: #dc2626; color: #fff; }
    .rl-bandeau .rl-txt { overflow: hidden; text-overflow: ellipsis; }
    .rl-bandeau .rl-fin { font-weight: 500; opacity: .9; }
    .rl-bandeau .rl-bt { border: none; border-radius: 999px; padding: 3px 14px; font-size: 13px; font-weight: 700; cursor: pointer; background: #fff; }
    .rl-bandeau.bleu .rl-bt { color: #1d4ed8; }
    .rl-bandeau.rouge .rl-bt { color: #b91c1c; }
    @media (max-width: 768px) { .rl-bandeau { font-size: 12.5px; } .rl-bandeau .rl-fin { display: none; } }
  </style>`;

  const dt = (v) => `${Math.round(Number(v) || 0).toLocaleString("fr-FR")} DT`;

  const peindre = (q) => {
    if (!q || !q.n) {
      if ($b) { $b.remove(); $b = null; }
      return;
    }
    if (!document.getElementById("rl-style")) $("head").append(style);
    if (!$b) {
      $b = $(`<div class="rl-bandeau bleu"><span>💰</span><span class="rl-txt"></span><button type="button" class="rl-bt">Relancer</button></div>`).appendTo("body");
    }
    $b.toggleClass("rouge", !!q.rouge).toggleClass("bleu", !q.rouge);
    const fait = q.faits ? ` · déjà relancés : ${q.faits} sur ${q.total}` : "";
    $b.find(".rl-txt").html(`${q.n} client${q.n > 1 ? "s" : ""} à relancer cette semaine · ${dt(q.montant)}<span class="rl-fin">${fait}</span>`);
    $b.attr("title", (q.clients || []).join(", ") + (q.n > (q.clients || []).length ? "…" : ""));
    $b.find(".rl-bt").off("click").on("click", () => {
      frappe.route_options = { relance_par: q.employee };
      frappe.set_route("relance-paiements");
    });
  };

  const charger = (rafraichir) => {
    dernier = Date.now();
    frappe.xcall(API, { rafraichir: rafraichir ? 1 : 0 }).then(peindre).catch(() => {});
  };

  $(document).on("app_ready", () => {
    if (window.frameElement) return;
    if (!frappe.session || frappe.session.user === "Guest") return;
    charger();
    setInterval(charger, 10 * 60000);
    // Une relance vient d'être notée ou envoyée, ou un client vient de changer de personne : la barre suit tout de suite.
    $(document).ajaxComplete((_e, _xhr, reglages) => {
      const url = String((reglages || {}).url || "") + " " + String((reglages || {}).data || "");
      if (/enregistrer_relance_telephone|api\.envoyer_relance/.test(url)) setTimeout(() => charger(), 800);
      else if (/relance_responsable\.affecter/.test(url)) setTimeout(() => charger(true), 800);
    });
    // En changeant de page, au plus une fois par minute.
    if (frappe.router && frappe.router.on) frappe.router.on("change", () => { if (Date.now() - dernier > 60000) charger(); });
  });
})();
