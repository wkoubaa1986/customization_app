/** Plafond sur dette livrée : état actuel et hypothèse de nouvelle livraison à crédit. */
(function () {
  const API = "customization_app.plafond_commandes.etat_commande";
  const CLASS = "so-plafond-livre";
  const esc = (x) => frappe.utils.escape_html(x == null ? "" : String(x));
  const montant = (x) => format_currency(Number(x) || 0, "TND", 3);

  function panneau(frm) {
    let $p = frm.layout.wrapper.find("." + CLASS);
    if ($p.length) return $p;
    $p = $(`<div class="${CLASS} frappe-control" aria-live="polite" style="display:none;margin:12px 0;padding:12px;border:1px solid var(--border-color);border-radius:8px"></div>`);
    const field = frm.fields_dict.customer;
    if (field && field.wrapper) $p.insertAfter(field.wrapper);
    else frm.layout.wrapper.prepend($p);
    return $p;
  }

  async function actualiser(frm) {
    const $p = panneau(frm);
    const seq = (frm.__plafond_seq || 0) + 1;
    frm.__plafond_seq = seq;
    const client = frm.doc.customer;
    if (!client || Number(frm.doc.docstatus || 0) !== 0) { $p.hide().empty(); return; }
    $p.show().html('<span class="text-muted">Vérification du plafond de dette livrée…</span>');
    try {
      const args = { customer: client, montant_commande: Math.max(0, Number(frm.doc.base_grand_total) || 0) };
      if (!frm.is_new()) args.commande = frm.doc.name;
      const response = await frappe.call({ method: API, args, freeze: false });
      if (seq !== frm.__plafond_seq || client !== frm.doc.customer) return;
      const r = response.message || {};
      if (!r.concerne) { $p.hide().empty(); return; }
      const couleur = r.niveau === "red" ? "var(--red-600,#c53030)" : r.niveau === "orange" ? "var(--orange-600,#ad5d00)" : "var(--text-color)";
      $p.html(`<div style="font-weight:600">Plafond de dette livrée</div>
        <div>Plafond : <b>${esc(montant(r.plafond_effectif))}</b> · Dette livrée : <b>${esc(montant(r.dette_livree))}</b> · Disponible : <b>${esc(montant(r.marge))}</b></div>
        ${r.instruction ? `<div style="margin-top:7px;color:${couleur}">${esc(r.instruction)}</div>` : ""}
        ${Number(r.montant_commande) > 0 ? `<div class="text-muted" style="font-size:12px;margin-top:5px">Si cette commande est entièrement livrée à crédit : ${esc(montant(r.encours_si_livree_a_credit))} d’encours. Le montant de cette commande n’est pas encore ajouté à la dette livrée.</div>` : ""}
        <button type="button" class="btn btn-xs btn-default so-plafond-revoir" style="margin-top:6px">Actualiser après un règlement</button>`);
      $p.find(".so-plafond-revoir").on("click", () => {
        // Le script de ristourne relit aussi sa disponibilité et sa suspension.
        frm.trigger("refresh");
      });
    } catch (e) {
      if (seq !== frm.__plafond_seq || client !== frm.doc.customer) return;
      $p.show().html('<span class="text-warning">Le plafond n’a pas pu être vérifié. Réessayer avant une nouvelle livraison à crédit.</span>');
    }
  }

  function planifier(frm) {
    clearTimeout(frm.__plafond_timer);
    frm.__plafond_timer = setTimeout(() => actualiser(frm), 300);
  }
  frappe.ui.form.on("Sales Order", {
    refresh: actualiser,
    customer: planifier,
    base_grand_total: planifier,
    grand_total: planifier,
    after_save: actualiser,
  });
})();
