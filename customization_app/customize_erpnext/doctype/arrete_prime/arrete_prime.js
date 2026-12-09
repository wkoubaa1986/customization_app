/* Calcul approuvé : lecture des preuves conservées, indépendante des documents actuels. */
frappe.ui.form.on("Arrete Prime", {
  refresh(frm) {
    const host = frm.fields_dict.resume_calcul?.$wrapper;
    if (!host) return;
    let data;
    try { data = JSON.parse(frm.doc.calcul_json || "{}"); }
    catch (_) { host.html('<p class="text-danger">Le calcul conservé ne peut pas être affiché.</p>'); return; }
    const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
    const money = (v) => `${Number(v || 0).toLocaleString("fr-FR", {minimumFractionDigits: 3, maximumFractionDigits: 3})} ${esc(data.currency || "TND")}`;
    const link = (dt, name) => typeof name === "string" && name
      ? `<a href="/app/${dt}/${encodeURIComponent(name)}">${esc(name)}</a>` : "—";
    const amounts = data.montants || {}, annual = data.periode === "Annuelle";
    const parts = annual
      ? [["Base annuelle retenue", amounts.total_ht], ["Prime annuelle validée", amounts.montant]]
      : [["Ventes", amounts.calcule_vente], ["Interventions", amounts.calcule_mo],
         ["Construction", amounts.calcule_construction], ["Objectifs par métier", amounts.calcule_objectifs],
         ["Total validé", amounts.calcule]];
    let html = `<div class="alert alert-info">Ce calcul et ces pièces ont été conservés lors de la validation.
      Les versements enregistrés et le solde actualisé se consultent dans Primes.
      ${frm.doc.statut === "Réouvert" ? "Cette validation a été réouverte ; elle reste consultable dans l’historique." : ""}</div>
      <table class="table table-bordered"><tbody>${parts.map(([label, amount]) =>
        `<tr><th>${esc(label)}</th><td class="text-right">${money(amount)}</td></tr>`).join("")}</tbody></table>`;
    if (!annual) html += `<p>Coefficient validé : <b>${esc(amounts.coefficient ?? 100)} %</b>.</p>`;
    if (annual && amounts.tranches?.length) html += `<details><summary>Barème annuel conservé</summary>
      <table class="table table-bordered"><thead><tr><th>À partir de</th><th>Taux</th><th>Base dans la tranche</th><th>Prime</th></tr></thead><tbody>
      ${amounts.tranches.map(t => `<tr><td>${money(t.de)}</td><td>${esc(t.taux)} %</td><td>${money(t.base)}</td><td>${money(t.montant)}</td></tr>`).join("")}</tbody></table></details>`;
    const piece = (p) => p?.doctype === "Payment Entry" ? link("payment-entry", p.piece)
      : p?.doctype === "Journal Entry" ? link("journal-entry", p.piece)
      : p?.doctype === "Sales Order" ? link("sales-order", p.piece) : esc(p?.piece || "Pièce conservée");
    const preuves = (l) => {
      const pp = l.preuves_paiement || l.attente_details?.preuves_paiement || {};
      const rows = [...(pp.reglements || []), ...(pp.regularisations || [])];
      let out = rows.map(r => `<div>${esc(r.jour)} · ${money(r.montant)} · ${piece(r.preuve)}
        ${r.type === "retenue_source" ? "(retenue à la source)" : r.type === "compensation" ? "(compensation)" : ""}</div>`).join("");
      if (l.tolerance_paiement) out += `<div>${money(l.tolerance_paiement.montant)} : petit solde connu toléré pour la prime, sans encaissement.</div>`;
      return out || "—";
    };
    for (const [key, title] of [["lignes", "Ventes"], ["taches", "Interventions et objectifs"], ["machines", "Construction"]]) {
      const rows = data.preuves?.[key] || [];
      if (!rows.length) continue;
      html += `<details style="margin:16px 0"><summary><b>${title} : ${rows.length} ligne(s) conservée(s)</b></summary>
        <div style="overflow-x:auto"><table class="table table-bordered"><thead><tr><th>Commande</th><th>Date retenue</th>
        <th>Client / article</th><th>Prime</th><th>Règlements et régularisations justifiés</th></tr></thead><tbody>${rows.map(l =>
          `<tr><td>${link("sales-order", l.commande)}</td><td>${esc(l.date_livraison || l.date_tache || l.date || "—")}</td>
          <td>${esc(l.client_nom || l.client || l.item_code || l.article || l.type || "—")}</td>
          <td style="white-space:nowrap">${money(l.prime)}</td><td>${preuves(l)}</td></tr>`).join("")}</tbody></table></div></details>`;
    }
    host.html(html);
  }
});
