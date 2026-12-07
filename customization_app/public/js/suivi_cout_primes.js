/**
 * Onglet « Coût des primes » du Suivi d'activité — direction seulement.
 *
 * Ce que les primes réglées coûtent sur l'année, comparé aux ventes : par employé (prime / ses
 * ventes) et par groupe de clients (prime / ventes de la société à ce groupe). Tout est calculé
 * par customization_app.rapport_prime.cout_des_primes ; ici, du rendu seulement.
 *
 * Chargé à la demande par la page suivi-activite (frappe.require), dessiné dans #sa-vue-cout.
 * Fichier à part de suivi_primes.js : un navigateur qui garde l'ancien suivi_primes.js en cache
 * n'y trouverait pas cette classe.
 */
class CoutPrimes {
  /** options.ouvrir_employe(annee, employee) : montrer le détail d'un employé (onglet Primes). */
  constructor($zone, options) {
    this.$root = $zone;
    this.options = options || {};
    this.annee = String(new Date().getFullYear());
    this.comme_si = 0;
    $zone.html(`<style>
        .cp-page { font-size: 13px; }
        .cp-filtres { display: flex; flex-wrap: wrap; gap: 10px 16px; align-items: center; margin-bottom: 12px; }
        .cp-filtres label { margin: 0; font-weight: 600; color: #4b5563; }
        .cp-cartes { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; margin-bottom: 14px; }
        .cp-carte { border: 1px solid var(--border-color,#e4e8ee); border-radius: 10px; padding: 10px 12px; background: #fff; }
        .cp-carte.fort { background: #f4f8ff; border-color: #c9dbf7; }
        .cp-carte .l { font-size: 11px; text-transform: uppercase; color: #6b7280; font-weight: 600; letter-spacing: .3px; }
        .cp-carte .v { font-size: 20px; font-weight: 800; margin: 4px 0 2px; }
        .cp-carte .d { font-size: 12px; color: #4b5563; display: flex; justify-content: space-between; gap: 8px; }
        .cp-bloc { border: 1px solid var(--border-color,#e4e8ee); border-radius: 12px; padding: 14px 16px; background: #fff; margin-bottom: 14px; }
        .cp-titre { font-weight: 700; font-size: 14px; margin-bottom: 8px; }
        .cp-titre small { font-weight: 400; color: #6b7280; margin-left: 6px; }
        .cp-defile { overflow-x: auto; }
        table.cp-tbl { width: 100%; border-collapse: collapse; font-size: 12.5px; }
        table.cp-tbl th { text-align: left; padding: 7px 10px; background: var(--bg-light-gray,#f6f8fa); color: #6b7280; font-size: 11px; text-transform: uppercase; }
        table.cp-tbl td { padding: 6px 10px; border-bottom: 1px solid var(--border-color,#eef1f5); }
        table.cp-tbl th.n, table.cp-tbl td.n { text-align: right; white-space: nowrap; }
        table.cp-tbl tr.tot > td { font-weight: 700; background: var(--bg-light-gray,#f6f8fa); }
        table.cp-tbl td.pct { font-weight: 700; color: #1d4ed8; }
        table.cp-tbl tr.emp { cursor: pointer; }
        table.cp-tbl tr.emp:hover > td { background: rgba(0,0,0,.025); }
        .cp-gris { color: #8a93a0; }
        .cp-note { font-size: 11.5px; color: #6b7280; margin-top: 8px; }
      </style>
      <div class="cp-page">
        <div class="cp-filtres">
          <label>Année</label><select class="form-control" id="cp-annee" style="width:100px"></select>
          <label id="cp-comme-si-zone" style="display:none;font-weight:400"><input type="checkbox" id="cp-comme-si"> <span id="cp-comme-si-txt"></span></label>
          <button class="btn btn-default btn-sm" id="cp-rafraichir">↻ Recalculer</button>
        </div>
        <div id="cp-corps"><div class="cp-gris">⏳ Calcul en cours…</div></div>
      </div>`);
    $zone.find("#cp-annee").on("change", (e) => { this.annee = e.target.value; this.charger(); });
    $zone.find("#cp-comme-si").on("change", (e) => { this.comme_si = e.target.checked ? 1 : 0; this.charger(); });
    $zone.find("#cp-rafraichir").on("click", () => this.charger());
    $zone.on("click", "tr.emp", (e) => {
      if (this.options.ouvrir_employe) this.options.ouvrir_employe(this.annee, $(e.currentTarget).attr("data-employee"));
    });
    this.charger();
  }

  ouvrir() { return this.charger(); }

  async charger() {
    const $c = this.$root.find("#cp-corps").html('<div class="cp-gris">⏳ Calcul en cours…</div>');
    try {
      this.d = (await frappe.call({ method: "customization_app.rapport_prime.cout_des_primes",
                                    args: { annee: this.annee, comme_si: this.comme_si } })).message;
    } catch (err) {
      $c.html('<div class="cp-gris">Cet onglet est réservé à la direction.</div>');
      throw err;
    }
    this.dessiner();
  }

  m(v) { return format_number(v || 0, null, 3); }
  m0(v) { return format_number(v || 0, null, 0); }
  p(v) { return `${format_number(v || 0, null, 2)} %`; }

  dessiner() {
    const d = this.d, t = d.total, esc = frappe.utils.escape_html;
    const $a = this.$root.find("#cp-annee").empty();
    d.annees.forEach((y) => $a.append(`<option value="${y}">${y}</option>`));
    $a.val(String(d.annee));
    this.$root.find("#cp-comme-si-zone").toggle(!!d.comme_si_possible);
    this.$root.find("#cp-comme-si").prop("checked", !!d.comme_si);
    if (d.comme_si_possible) {
      const quoi = [], dates = [];
      if (d.regles_depuis) { quoi.push("nouveau client pro, retours, partage"); dates.push(d.regles_depuis); }
      if (d.construction_depuis) { quoi.push("prime de construction de machines"); dates.push(d.construction_depuis); }
      const quand = [...new Set(dates)].map((x) => frappe.datetime.str_to_user(x)).join(" et le ");
      this.$root.find("#cp-comme-si-txt").text(`Comme si les nouvelles règles (${quoi.join(", ")}) valaient depuis le 1er janvier ${d.annee} — elles commencent le ${quand}`);
    }

    let h = `<div class="cp-cartes">
        <div class="cp-carte fort"><div class="l">Les primes pèsent</div><div class="v">${this.p(t.pct_ventes)}</div>
          <div class="d"><span>des ventes HT de la société</span></div>
          <div class="d cp-gris"><span>${this.p(t.pct_ventes_e)} hors main-d’œuvre et livraison</span></div></div>
        <div class="cp-carte"><div class="l">Primes ${d.annee}</div><div class="v">${this.m(t.total)}</div>
          <div class="d"><span>sur les ventes</span><b>${this.m(t.prime_ventes)}</b></div>
          <div class="d"><span>prime annuelle</span><b>${this.m(t.annuelle)}</b></div>
          <div class="d"><span>main-d’œuvre</span><b>${this.m(t.prime_mo)}</b></div>
          ${flt(t.prime_construction) ? `<div class="d"><span>construction de machines</span><b>${this.m(t.prime_construction)}</b></div>` : ""}</div>
        <div class="cp-carte"><div class="l">Ventes de la société ${d.annee}</div><div class="v">${this.m0(t.ventes_ht)}</div>
          <div class="d"><span>HT, bons de livraison validés</span></div>
          <div class="d cp-gris"><span>dont ${this.m0(t.ventes_ht_e)} hors main-d’œuvre et livraison</span></div></div>
        <div class="cp-carte"><div class="l">Déjà versé</div><div class="v">${this.m(t.verse)}</div>
          <div class="d"><span>reste</span><b>${this.m(t.total - t.verse)}</b></div></div>
      </div>`;

    // ── Par employé ────────────────────────────────────────────────────────────
    h += `<div class="cp-bloc"><div class="cp-titre">Par employé <small>ce que sa prime pèse dans ses propres ventes — cliquez sur une ligne pour son détail</small></div>
      <div class="cp-defile"><table class="cp-tbl"><thead><tr><th>Employé</th><th class="n">Ses ventes HT</th><th class="n">Prime sur ventes</th>
        <th class="n">Prime annuelle</th><th class="n">Main-d’œuvre</th><th class="n">Construction</th><th class="n">Prime totale</th><th class="n">% de ses ventes</th><th class="n">Versé</th></tr></thead><tbody>`;
    d.employes.forEach((e) => {
      h += `<tr class="emp" data-employee="${esc(e.employee)}"><td><b>${esc(e.employee_name)}</b>
          <div class="cp-gris" style="font-size:11px">${esc(e.mode)}${e.bareme ? " · barème « " + esc(e.bareme) + " »" : ""}</div></td>
        <td class="n">${this.m0(e.ventes_ht)}</td><td class="n">${this.m(e.prime_ventes)}</td>
        <td class="n">${flt(e.annuelle) ? this.m(e.annuelle) : '<span class="cp-gris">—</span>'}</td>
        <td class="n">${flt(e.prime_mo) ? this.m(e.prime_mo) : '<span class="cp-gris">—</span>'}</td>
        <td class="n">${flt(e.prime_construction) ? this.m(e.prime_construction) : '<span class="cp-gris">—</span>'}</td>
        <td class="n"><b>${this.m(e.total)}</b></td>
        <td class="n pct">${flt(e.base) ? this.p(e.pct) : "—"}${e.base_libelle !== "ventes" && flt(e.base) ? `<div class="cp-gris" style="font-size:11px;font-weight:400">${e.base_libelle === "machines construites" ? "des machines construites" : "de sa main-d’œuvre"}</div>` : ""}</td>
        <td class="n">${this.m(e.verse)}</td></tr>`;
    });
    h += `<tr class="tot"><td>Total</td><td class="n">${this.m0(t.ventes_primees)}</td><td class="n">${this.m(t.prime_ventes)}</td>
        <td class="n">${this.m(t.annuelle)}</td><td class="n">${this.m(t.prime_mo)}</td><td class="n">${this.m(t.prime_construction)}</td><td class="n">${this.m(t.total)}</td>
        <td class="n pct">${this.p(flt(t.ventes_primees) ? t.total / t.ventes_primees * 100 : 0)}</td><td class="n">${this.m(t.verse)}</td></tr></tbody></table></div>`;
    if (!d.employes.length) h += `<div class="cp-note">Aucun employé n’est listé dans les réglages des primes.</div>`;
    if ((d.non_listes || []).length) {
      h += `<div class="cp-note">Non comptés, car absents de la liste des réglages (calcul par défaut, que personne n’a décidé) : ${d.non_listes.map((n) => `${esc(n.employee_name)} ${this.m(n.total)}`).join(" · ")}. Pour les compter, ajoutez-les dans ⚙️ Réglages.</div>`;
    }
    h += `</div>`;

    // ── Par groupe de clients ──────────────────────────────────────────────────
    h += `<div class="cp-bloc"><div class="cp-titre">Par groupe de clients <small>ce que les primes pèsent dans les ventes de chaque groupe</small></div>
      <div class="cp-defile"><table class="cp-tbl"><thead><tr><th>Groupe</th><th class="n">Ventes HT société</th><th class="n">Part des ventes</th>
        <th class="n">Ventes primées</th><th class="n">Primes</th><th class="n">% des ventes du groupe</th><th class="n">% des ventes primées</th></tr></thead><tbody>`;
    d.groupes.forEach((g) => {
      h += `<tr><td><b>${esc(g.groupe)}</b></td><td class="n">${this.m0(g.ventes_ht)}</td><td class="n cp-gris">${this.p(g.part_ventes)}</td>
        <td class="n">${this.m0(g.ventes_primees)}</td><td class="n">${this.m(g.prime)}</td><td class="n pct">${this.p(g.pct)}</td><td class="n cp-gris">${flt(g.ventes_primees) > 0 ? this.p(g.pct_primees) : "—"}</td></tr>`;
    });
    h += `<tr class="tot"><td>Total</td><td class="n">${this.m0(t.ventes_ht)}</td><td class="n">100 %</td><td class="n">${this.m0(t.ventes_primees)}</td>
        <td class="n">${this.m(t.total)}</td><td class="n pct">${this.p(t.pct_ventes)}</td><td class="n cp-gris">${this.p(flt(t.ventes_primees) ? t.total / t.ventes_primees * 100 : 0)}</td></tr></tbody></table></div>
      <div class="cp-note">« Ventes primées » : la part des ventes du groupe qui a donné une prime à un employé listé (hors main-d’œuvre et livraison). Le reste a été vendu par le site ou par des personnes sans prime. La prime annuelle de chaque employé est répartie entre les groupes selon ses ventes. Montants en ${esc(d.currency)}, toute l’année ${d.annee}, coefficients appliqués${d.comme_si ? ", nouvelles règles appliquées depuis le 1er janvier (essai, rien n’est enregistré)" : ""}.</div></div>`;
    this.$root.find("#cp-corps").html(h);
  }
}

window.CoutPrimes = CoutPrimes;
