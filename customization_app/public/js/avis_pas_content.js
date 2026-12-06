// Barre « client pas content de son entretien » (demande du 06/12/2026), sur toutes les pages du Desk des personnes du
// réglage « Qui est prévenu d'un client pas content » (Config Bons Reduction : lui, Nejib, Salma). Le client a répondu
// « Pas content » sur la page du SMS d'avis (customization_app.avis_entretien) : la barre reste en haut de l'écran
// tant que personne n'a noté ce qui a été fait. Un clic ouvre la liste : appeler, offrir un bon, « C'est traité ».
// Rafraîchie par l'événement temps réel `avis_pas_content` et toutes les 3 minutes. Pour les autres utilisateurs,
// l'API répond null : rien n'est affiché. L'empilement avec les autres barres est fait par reunion_barre.js.
(() => {
  const API = "customization_app.avis_entretien.";
  const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
  const jj = (iso) => { const p = String(iso || "").slice(0, 10).split("-"); return p.length === 3 ? p[2] + "/" + p[1] : ""; };
  let dernier = -1, $b = null, actif = true, fenetre = null;
  const style = `<style id="av-style">
    .av-bandeau { position: fixed; top: 0; left: 0; right: 0; z-index: 1035; background: #be123c; color: #fff; height: 40px;
      box-sizing: border-box; padding: 0 14px; font-weight: 700; font-size: 14px; cursor: pointer; box-shadow: 0 2px 8px rgba(0,0,0,.2);
      display: flex; justify-content: center; align-items: center; gap: 10px; white-space: nowrap; overflow: hidden; }
    .av-bandeau .av-txt { overflow: hidden; text-overflow: ellipsis; }
    .av-bandeau .av-bt { background: #fff; color: #9f1239; border-radius: 999px; padding: 3px 12px; font-size: 13px; }
    @media (max-width: 768px) { .av-bandeau { font-size: 13px; } .av-bandeau .av-detail { display: none; } }
    .av-carte { border: 1px solid #fecdd3; background: #fff1f2; border-radius: 12px; padding: 12px 14px; margin-bottom: 12px; }
    .av-carte .av-nom { font-size: 16px; font-weight: 800; }
    .av-carte .av-quoi { color: var(--text-muted); font-size: 13px; margin: 2px 0 8px; }
    .av-carte .av-mot { background: #fff; border-radius: 8px; padding: 8px 10px; font-size: 14px; white-space: pre-wrap; margin-bottom: 10px; }
    .av-carte .av-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    .av-carte .av-tel { font-size: 17px; font-weight: 800; color: #9f1239; text-decoration: none; }
  </style>`;

  const texte = (c) => {
    const a = c.apercu[0];
    return { court: c.n > 1 ? __("{0} clients pas contents de leur entretien", [c.n]) : __("1 client pas content de son entretien"),
      detail: a ? ` — ${a.nom}${a.technicien ? " (" + a.technicien + ")" : ""}${c.n > 1 ? " …" : ""}` : "" };
  };

  const carte = (l, peut_offrir) => `<div class="av-carte" data-avis="${esc(l.avis)}">
      <div class="av-nom">${esc(l.nom)}</div>
      <div class="av-quoi">${__("Entretien du {0}", [esc(jj(l.le))])}${l.technicien ? " — " + esc(l.technicien) : ""}${l.repondu_le ? " · " + __("répondu le {0}", [esc(jj(l.repondu_le))]) : ""}</div>
      <div class="av-mot">${l.commentaire ? esc(l.commentaire) : `<i>${__("Il n’a rien écrit.")}</i>`}</div>
      <div class="av-actions">
        ${l.telephone ? `<a class="av-tel" href="tel:${esc(l.telephone)}">📞 ${esc(l.telephone)}</a>` : `<span class="text-muted">${__("Pas de numéro sur la fiche")}</span>`}
        ${peut_offrir && window.bon_reduction_html ? window.bon_reduction_html(l.client, { motif: "Excuse pour un retard", tache: l.tache }) : ""}
        ${window.historique_bouton_html ? window.historique_bouton_html(l.client) : ""}
        <button type="button" class="btn btn-primary btn-sm av-traiter">✅ ${__("C’est traité")}</button>
      </div></div>`;

  const ouvrir = async () => {
    const r = await frappe.xcall(API + "a_traiter");
    if (fenetre) fenetre.hide();
    fenetre = new frappe.ui.Dialog({ title: __("Clients pas contents de leur entretien"), size: "large",
      fields: [{ fieldtype: "HTML", fieldname: "liste" }] });
    const $l = fenetre.fields_dict.liste.$wrapper;
    $l.html((r.lignes || []).length ? `<div class="text-muted" style="margin-bottom:10px">${__("Appelez le client, puis touchez « C’est traité » et notez ce que vous avez fait.")}</div>`
      + r.lignes.map((l) => carte(l, r.peut_offrir)).join("") : `<div class="text-muted">${__("Plus aucun client à rappeler.")}</div>`);
    $l.on("click", ".av-traiter", function () {
      const avis = $(this).closest(".av-carte").data("avis");
      frappe.prompt([{ fieldname: "suite", fieldtype: "Small Text", label: __("Qu’avez-vous fait pour ce client ?"), reqd: 1 }],
        async (v) => {
          await frappe.xcall(API + "traiter", { avis, suite: v.suite });
          frappe.show_alert({ message: __("C’est noté sur la fiche du client."), indicator: "green" });
          charger();
          ouvrir();
        }, __("C’est traité"), __("Enregistrer"));
    });
    fenetre.show();
  };

  const notifier = (txt) => {
    try {
      if (!("Notification" in window)) return;
      if (Notification.permission === "default") Notification.requestPermission();
      if (Notification.permission === "granted") {
        const n = new Notification("😟 " + __("Client pas content"), { body: txt, tag: "av-avis", renotify: true });
        n.onclick = () => { window.focus(); ouvrir(); n.close(); };
      }
    } catch (e) { /* ignoré */ }
  };

  const peindre = (c) => {
    const n = c ? c.n || 0 : 0;
    if (!n) { if ($b) { $b.remove(); $b = null; } dernier = 0; return; }
    const t = texte(c);
    if (!$b) {
      if (!document.getElementById("av-style")) $("head").append(style);
      $b = $(`<div class="av-bandeau" title="${__("Voir les clients à rappeler")}"><span>😟</span><span class="av-txt"><span class="av-court"></span><span class="av-detail"></span></span><span class="av-bt">${__("Voir et rappeler")}</span></div>`).appendTo("body");
      $b.on("click", ouvrir);
    }
    $b.find(".av-court").text(t.court);
    $b.find(".av-detail").text(t.detail);
    if (dernier >= 0 && n > dernier) notifier(t.court + t.detail);
    dernier = n;
  };

  const charger = () => {
    if (!actif) return;
    frappe.xcall(API + "compteur").then((c) => { if (c === null || c === undefined) { actif = false; return; } peindre(c); }).catch(() => {});
  };

  $(document).on("app_ready", () => {
    if (window.frameElement) return;   // fiche ouverte en fenêtre (ouvrir_document.js) : l'alerte est déjà dessous
    if (!frappe.session || frappe.session.user === "Guest") return;
    charger();
    setInterval(charger, 180000);
    frappe.realtime.on("avis_pas_content", charger);
  });
})();
