// Liste « Liste prix documents » : le bouton « Ajouter » ouvre l'assistant (page liste-prix-assistant),
// le formulaire d'origine reste accessible par « Formulaire classique » (11/11/2026).
// En app_include_js : le doctype est personnalisé (en base), doctype_list_js ne le charge pas.
// `primary_action` et non `page.set_primary_action` dans onload : la liste repose son propre bouton après.
frappe.listview_settings["Liste prix documents"] = Object.assign(frappe.listview_settings["Liste prix documents"] || {}, {
  primary_action() {
    frappe.set_route("liste-prix-assistant");
  },
  onload(listview) {
    if (!frappe.model.can_create("Liste prix documents")) return;
    listview.page.add_inner_button(__("Formulaire classique"), () => frappe.new_doc("Liste prix documents"));
  },
});

// « 🔗 Lien à envoyer » (06/12/2026) : les listes de prix ne s’ouvrent plus sans connexion. Pour en envoyer une à un
// client, l’équipe copie un lien à clé (page en ligne ou PDF), valable 90 jours — booking_ristourne.listes_prix.
// Sert au formulaire de la liste et à la fin de l’assistant.
window.aw_liens_liste_prix = function (name) {
  frappe.call({ method: "booking_ristourne.listes_prix.liens", args: { name } }).then((r) => {
    const m = r.message || {};
    const esc = frappe.utils.escape_html;
    const d = new frappe.ui.Dialog({ title: "Lien à envoyer au client", fields: [{ fieldtype: "HTML", fieldname: "corps" }] });
    d.fields_dict.corps.$wrapper.html(`
      <p><b>${esc(m.name || name)}</b></p>
      ${(m.formats || []).map((f, i) => `
        <div style="border:1px solid var(--border-color);border-radius:8px;padding:10px 12px;margin-bottom:10px">
          <div style="font-weight:600;margin-bottom:8px">${esc(f.libelle)}</div>
          <div style="display:flex;flex-wrap:wrap;gap:8px">
            <button type="button" class="btn btn-primary btn-sm" data-aw-lien="${i}:page">Copier le lien</button>
            <button type="button" class="btn btn-default btn-sm" data-aw-lien="${i}:pdf">Copier le lien du PDF</button>
            <a class="btn btn-default btn-sm" target="_blank" rel="noopener" href="${esc(f.pdf)}">Ouvrir le PDF</a>
          </div>
        </div>`).join("")}
      <p class="text-muted">Ces liens s’ouvrent sans connexion jusqu’au <b>${esc(m.expire_le || "")}</b>.
        Toute personne qui reçoit le lien voit ces prix : envoyez-le seulement au client concerné.</p>`);
    d.$wrapper.on("click", "[data-aw-lien]", (e) => {
      const [i, quoi] = String(e.currentTarget.dataset.awLien).split(":");
      frappe.utils.copy_to_clipboard(((m.formats || [])[cint(i)] || {})[quoi] || "");
    });
    d.show();
  });
};

frappe.ui.form.on("Liste prix documents", {
  refresh(frm) {
    if (frm.is_new() || frm.doc.docstatus !== 1) return;
    frm.add_custom_button("🔗 Lien à envoyer", () => window.aw_liens_liste_prix(frm.doc.name));
  },
});
