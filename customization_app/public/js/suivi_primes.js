/**
 * Onglet « Primes » du Suivi d'activité (ex-page « Rapport Prime » de l'onglet Banque).
 *
 * Chargé à la demande par la page suivi-activite (frappe.require), dessiné dans #sa-vue-primes
 * avec le gabarit suivi_primes.html du dossier de la page.
 *
 * Rendu pur : tous les montants (prime, versé, reste, cumuls) viennent de
 * customization_app.rapport_prime.get_data, qui décide aussi de ce que le compte voit :
 * la direction a la synthèse de tous et les boutons ; un employé n'a que SA prime, sans bouton
 * (`global` = false dans la réponse).
 */

class RapportPrime {
  /** $zone : là où dessiner ; options : { annee, employee } pour arriver sur un employé précis. */
  constructor($zone, options) {
    $zone.html(frappe.render_template("suivi_primes", {}));
    this.$root = $zone.find(".rp-page");
    this._data = null;
    this._bind();
    this.ouvrir(options);
  }

  /** (Ré)affiche l'onglet ; sans option, on garde l'année et l'employé déjà choisis. */
  ouvrir(options) {
    const o = options || {};
    this.annee = String(o.annee || this.annee || new Date().getFullYear());
    if (o.employee !== undefined) this.employee = o.employee || "";
    this.employee = this.employee || "";
    return this._fetch();
  }

  _bind() {
    this.$root.find("#rp-annee").on("change", (e) => { this.annee = e.target.value; this._fetch(); });
    this.$root.find("#rp-employe").on("change", (e) => { this.employee = e.target.value; this._fetch(); });
    this.$root.find("[data-action='refresh']").on("click", () => this._fetch());
    this.$root.find("[data-action='print']").on("click", () => window.print());
    this.$root.find("[data-action='config']").on("click", () => frappe.set_route("Form", "Config Prime"));
    this.$root.find("[data-action='ajouter']").on("click", () => this._dialog_versement({}));
    this.$root.on("click", "tr.rp-emp", (e) => {
      if (!this._data || !this._data.global) return;
      this.employee = $(e.currentTarget).data("employee");
      this.$root.find("#rp-employe").val(this.employee);
      this._fetch();
    });
    this.$root.on("click", ".rp-del", (e) => this._supprimer($(e.currentTarget).data("name")));
    // Prime de construction : retirer à la main une machine livrée (la direction), ou la remettre.
    this.$root.on("click", ".rp-machine-retirer", (e) => {
      const $b = $(e.currentTarget);
      frappe.prompt({ fieldname: "remarque", fieldtype: "Small Text", reqd: 1, label: __("Pourquoi cette machine ne donne pas de prime ?") },
        (v) => frappe.call({ method: "customization_app.rapport_prime.retirer_machine", args: { bl: $b.data("bl"), item_code: $b.data("item"), remarque: v.remarque },
          freeze: true, callback: () => this._fetch() }),
        __("Retirer {0} de la prime de construction", [$b.data("item")]), __("Retirer"));
    });
    this.$root.on("click", ".rp-machine-remettre", (e) => {
      const $b = $(e.currentTarget);
      frappe.call({ method: "customization_app.rapport_prime.remettre_machine", args: { bl: $b.data("bl"), item_code: $b.data("item") },
        freeze: true, callback: () => this._fetch() });
    });
    this.$root.on("click", ".rp-appr", (e) => {
      e.preventDefault();
      this._dialog_appreciation($(e.currentTarget).data("trimestre"));
    });
    this.$root.on("click", ".rp-coef", (e) => {
      e.preventDefault();
      const $a = $(e.currentTarget);
      this._dialog_coefficient($a.data("trimestre"), $a.data("coef"), $a.data("remarque"));
    });
    this.$root.on("click", ".rp-rattacher", (e) => {
      const $b = $(e.currentTarget);
      this._dialog_versement({
        journal_entry: $b.data("name"), montant: $b.data("montant"),
        total_ecriture: $b.data("total"), deja_rattache: $b.data("deja"),
        date_versement: $b.data("date"), remarque: $b.data("remarque"),
      });
    });
    this.$root.on("click", "[data-action='simuler']", async (e) => {
      const $b = $(e.currentTarget).prop("disabled", true);
      try { await this._simuler(); $b.hide(); } finally { $b.prop("disabled", false); }
    });
    // Intervention suivie d'une réparation : la direction peut lui laisser sa prime (raison écrite), ou la lui retirer.
    this.$root.on("click", ".rp-compter-retour", (e) => {
      e.preventDefault();
      const commande = $(e.currentTarget).data("commande");
      frappe.prompt({ fieldname: "remarque", fieldtype: "Small Text", reqd: 1, label: "Pourquoi cette intervention garde sa prime ?",
                      description: "Par exemple : la réparation portait sur une autre machine." },
        (v) => frappe.call({ method: "customization_app.rapport_prime.compter_retour", args: { commande, remarque: v.remarque } })
          .then(() => { frappe.show_alert({ message: "L’intervention garde sa prime", indicator: "green" }); this._fetch(); }),
        `Compter quand même — ${commande}`, "Enregistrer");
    });
    this.$root.on("click", ".rp-retirer-compte", (e) => {
      e.preventDefault();
      const commande = $(e.currentTarget).data("commande");
      frappe.confirm(`${commande} : retirer de nouveau la prime de cette intervention ?`, () =>
        frappe.call({ method: "customization_app.rapport_prime.ne_plus_compter_retour", args: { commande } })
          .then(() => { frappe.show_alert({ message: "Prime retirée", indicator: "orange" }); this._fetch(); }));
    });
    this.$root.on("click", ".rp-toggle", (e) => {
      const t = $(e.currentTarget).data("trimestre");
      this.$root.find(`tr[data-trim='${t}']`).toggle();
    });
  }

  async _fetch() {
    this.$root.find("#rp-synthese").html('<div class="rp-loading">⏳ Calcul en cours…</div>');
    try {
      const r = await frappe.call({
        method: "customization_app.rapport_prime.get_data",
        args: { annee: this.annee, employee: this.employee || null },
        freeze: false,
      });
      this._data = r.message;
    } catch (err) {
      if (err && err.exc_type === "PermissionError") {
        this.$root.find("#rp-main").hide();
        this.$root.find("#rp-denied").show();
      }
      throw err;
    }
    this._render();
  }

  // Montants sans symbole (« د.ت » sur ce site) : la synthèse tient en largeur et se lit
  // comme un tableau de chiffres ; la devise est rappelée dans la ligne de règle.
  _fmt(v) {
    return format_number(v || 0, null, 3);
  }

  _reste(v) {
    const n = flt(v);
    const cls = n > 0.0005 ? "rp-pos" : n < -0.0005 ? "rp-neg" : "rp-zero";
    return `<span class="${cls}">${this._fmt(n)}</span>`;
  }

  _render() {
    const d = this._data;
    // Filtres
    const $a = this.$root.find("#rp-annee").empty();
    d.annees.forEach((y) => $a.append(`<option value="${y}">${y}</option>`));
    $a.val(String(d.annee));
    const $e = this.$root.find("#rp-employe").empty().append('<option value="">Tous (synthèse)</option>');
    d.employes.forEach((e) => $e.append(`<option value="${e.employee}">${frappe.utils.escape_html(e.employee_name)}</option>`));
    if (d.detail && !d.employes.some((e) => e.employee === d.detail.employee)) {
      $e.append(`<option value="${d.detail.employee}">${frappe.utils.escape_html(d.detail.employee_name)}</option>`);
    }
    $e.val(this.employee || "");
    // Un employé ne voit que sa prime : pas de choix d'employé, pas de synthèse, pas de réglages.
    this.$root.find("#rp-champ-employe, #rp-carte-synthese, [data-action='config']").toggle(!!d.global);

    this.$root.find("#rp-regle").html(
      `Ventes : <b>${flt(d.taux_vente * 100, 2)} %</b> du HT éligible (hors main-d'œuvre et livraison). ` +
      `Main-d'œuvre : <b>${flt(d.taux_mo * 100, 2)} %</b> du HT de main-d'œuvre des commandes dont l'employé a réalisé la tâche (partagé si plusieurs techniciens). ` +
      `Commandes livrées du <b>${frappe.datetime.str_to_user(d.periode.debut)}</b> au ` +
      `<b>${frappe.datetime.str_to_user(d.periode.fin)}</b> (fin du ${d.periode.libelle}), ` +
      `rangées dans le trimestre de leur première livraison. Reste à verser = calculé − versé. Montants en ${d.currency}.` +
      this._phrase_regles(d) + this._phrase_construction(d)
    );

    if (d.global) this._render_synthese();
    if (d.detail) {
      this.$root.find("#rp-detail").show();
      this._render_detail();
    } else {
      this.$root.find("#rp-detail").hide();
    }
  }

  // Nouvelles règles des ventes (Config Prime) : dites en clair, avec leur date de départ.
  _phrase_regles(d) {
    const r = d.regles || {};
    const pertes = r.pertes_depuis
      ? `<br>Vente non payée : une commande dont la <b>perte de non paiement</b> dépasse ${this._fmt(r.perte_toleree)} sort de la prime, au trimestre de la perte (pertes passées à partir du <b>${frappe.datetime.str_to_user(r.pertes_depuis)}</b>).`
      : "";
    const au_paiement = r.au_paiement_depuis
      ? `<br><b>Prime au paiement</b> (ventes livrées à partir du <b>${frappe.datetime.str_to_user(r.au_paiement_depuis)}</b>) : chaque paiement compte sa part de la prime au trimestre où il est reçu (jamais avant la livraison) ; ce qui reste dû est affiché à zéro et compte quand il est payé, l’année suivante si le paiement arrive l’année suivante.`
      : "";
    if (!r.depuis) return au_paiement + pertes;
    const groupes = (r.groupes || []).map((g) => frappe.utils.escape_html(g)).join(", ");
    return `<br>Livraisons à partir du <b>${frappe.datetime.str_to_user(r.depuis)}</b> : ` +
      (groupes ? `<b>${flt(r.taux_nouveau * 100, 2)} %</b> pour un nouveau client pro (${groupes}) pendant ses 12 premiers mois — premier achat, ou retour après plus d’un an sans achat ; ` : "") +
      `un retour retire sa prime dans le trimestre du retour` +
      (flt(r.part_traite) || flt(r.part_affecte)
        ? ` ; client affecté à un autre vendeur : <b>${flt(r.part_traite * 100, 2)} % de la commande</b> pour celui qui l’a traitée (${flt(r.taux_traite * 100, 2)} %), <b>${flt(r.part_affecte * 100, 2)} %</b> pour le vendeur du client (${flt(r.taux_affecte * 100, 2)} %).`
        : ".") + au_paiement + pertes;
  }

  // Prime de construction de machines (Config Prime, onglet « Construction de machines »).
  // La direction lit qui touche quoi ; un employé ne lit que son propre pourcentage.
  _phrase_construction(d) {
    const esc = frappe.utils.escape_html;
    const depuis = (c) => (c.depuis ? `, livraisons à partir du <b>${frappe.datetime.str_to_user(c.depuis)}</b>` : " — <b>pas de date de départ : non calculée</b>");
    const degressif_de = (c) => "la prime baisse avec le délai entre la commande et la livraison"
      + (c.degression_depuis ? ` (livraisons à partir du <b>${frappe.datetime.str_to_user(c.degression_depuis)}</b> ; avant : prime entière, quel que soit le délai)` : "")
      + (flt(c.prix_public) ? ` ; machine livrée sans achat ni fabrication saisis : coût = <b>${flt(c.prix_public * 100, 0)} %</b> de son prix public HT` : "");
    if (d.construction && (d.construction.parts || []).length) {
      const c = d.construction;
      const qui = c.parts.map((p) => `${esc(p.employee_name)} <b>${flt(p.taux * 100, 2)} %</b> (${esc(p.role || "")})`).join(", ");
      const quoi = (c.machines || []).map((m) => esc(m.nom) + (m.transformee ? " si transformée chez nous" : "") + this._delais_txt(m.delais)).join(", ");
      return `<br>Construction de machines : ${qui} du <b>coût</b> des machines construites chez nous et livrées — ${quoi || "aucune machine réglée"} ; ${degressif_de(c)}${depuis(c)}.`;
    }
    const mien = d.detail && d.detail.construction;
    if (!d.global && mien) {
      return `<br>Construction de machines : <b>${flt(mien.taux * 100, 2)} %</b> du coût des machines construites chez nous et livrées ; ${degressif_de(mien)}${depuis(mien)}.`;
    }
    return "";
  }

  // « (100 % jusqu’à 4 j, 50 % jusqu’à 7 j, 20 % jusqu’à 14 j) » ; rien si aucun délai n'est réglé.
  _delais_txt(delais) {
    const parts = [100, 50, 20];
    const t = (delais || []).map((j, i) => (cint(j) > 0 ? `${parts[i]} % jusqu’à ${cint(j)} j` : "")).filter(Boolean);
    return t.length ? ` (${t.join(", ")}, rien après)` : "";
  }

  _render_synthese() {
    const d = this._data;
    if (!d.synthese.length) {
      this.$root.find("#rp-synthese").html('<div class="rp-empty">Aucun vendeur pour cette année.</div>');
      return;
    }
    // Seuls les trimestres déjà ouverts : les suivants sont à zéro et repousseraient
    // la colonne « Total à ce jour » hors de l'écran.
    const trims = d.synthese[0].trimestres.filter((t) => t.ouvert);
    let h = '<table class="rp-tbl"><thead><tr><th rowspan="2">Employé</th>';
    trims.forEach((t) => { h += `<th class="grp" colspan="3">${t.libelle}</th>`; });
    // La prime de fin d'année a ses colonnes à elle, après le total des trimestres, s'il y en a une.
    const fin_annee = d.synthese.some((s) => s.annuelle);
    h += `<th class="grp" colspan="3">Total à ce jour${fin_annee ? " (trimestres)" : ""}</th>${fin_annee ? '<th class="grp" colspan="3">Prime de fin d’année</th>' : ""}</tr><tr>`;
    for (let i = 0; i <= trims.length + (fin_annee ? 1 : 0); i++) h += '<th class="num first">Calculé</th><th class="num">Versé</th><th class="num">Reste</th>';
    h += "</tr></thead><tbody>";
    const tot = { t: trims.map(() => ({ c: 0, v: 0, r: 0 })), c: 0, v: 0, r: 0, ac: 0, av: 0, ar: 0 };
    d.synthese.forEach((s) => {
      const actif = s.employee === this.employee ? " actif" : "";
      h += `<tr class="rp-emp${actif}" data-employee="${s.employee}"><td><b>${frappe.utils.escape_html(s.employee_name)}</b>
        <div class="rp-muted" style="font-size:10.5px">${frappe.utils.escape_html(s.mode || "Ventes")}</div></td>`;
      s.trimestres.filter((t) => t.ouvert).forEach((t, i) => {
        const coef = flt(t.coefficient, 2) !== 100 ? ` <span class="rp-muted" title="brut ${this._fmt(t.brut)}">×${flt(t.coefficient, 2)} %</span>` : "";
        h += `<td class="num first">${this._fmt(t.calcule)}${coef}</td><td class="num">${this._fmt(t.verse)}</td><td class="num">${this._reste(t.reste)}</td>`;
        tot.t[i].c += t.calcule; tot.t[i].v += t.verse; tot.t[i].r += t.reste;
      });
      h += `<td class="num first">${this._fmt(s.total_calcule)}</td><td class="num">${this._fmt(s.total_verse)}</td><td class="num">${this._reste(s.reste)}</td>`;
      if (fin_annee) {
        h += s.annuelle
          ? `<td class="num first" title="${(s.annuelle.echeancier || []).length > 1 ? `payée sur ${s.annuelle.echeancier.length} mois` : "payée en une fois, en janvier"}">${this._fmt(s.total_annuelle)}</td><td class="num">${this._fmt(s.annuelle_verse)}</td><td class="num">${this._reste(s.annuelle_reste)}</td>`
          : '<td class="num first rp-muted">—</td><td class="num rp-muted">—</td><td class="num rp-muted">—</td>';
        tot.ac += flt(s.total_annuelle); tot.av += flt(s.annuelle_verse); tot.ar += flt(s.annuelle_reste);
      }
      h += "</tr>";
      tot.c += s.total_calcule; tot.v += s.total_verse; tot.r += s.reste;
    });
    h += '<tr class="rp-total"><td>Total</td>';
    tot.t.forEach((t) => { h += `<td class="num first">${this._fmt(t.c)}</td><td class="num">${this._fmt(t.v)}</td><td class="num">${this._reste(t.r)}</td>`; });
    h += `<td class="num first">${this._fmt(tot.c)}</td><td class="num">${this._fmt(tot.v)}</td><td class="num">${this._reste(tot.r)}</td>`;
    if (fin_annee) h += `<td class="num first">${this._fmt(tot.ac)}</td><td class="num">${this._fmt(tot.av)}</td><td class="num">${this._reste(tot.ar)}</td>`;
    h += "</tr>";
    h += "</tbody></table>";
    this.$root.find("#rp-synthese").html(h);
  }

  _render_detail() {
    const d = this._data, det = d.detail;
    this.$root.find("#rp-det-nom").html(
      `${frappe.utils.escape_html(det.employee_name)} <span class="rp-sub">${det.employee} · ${d.annee} · <span class="rp-badge">${frappe.utils.escape_html(det.mode || "Ventes")}</span></span>
       <button class="btn btn-default btn-xs" data-action="pdf" style="margin-left:auto" title="PDF de cet employé : trimestres, versements, commandes">📄 PDF</button>`);
    this.$root.find("[data-action='pdf']").on("click", () => {
      const params = new URLSearchParams({ annee: d.annee, employee: det.employee });
      window.open(`/api/method/customization_app.rapport_prime.telecharger_pdf?${params}`);
    });

    // KPI par trimestre + total
    let k = "";
    det.trimestres.forEach((t) => {
      k += `<div class="rp-kpi${t.ouvert ? "" : " ferme"}">
        <div class="k-lbl">${t.libelle}${t.ouvert ? "" : " · à venir"}</div>
        <div class="k-val">${this._fmt(t.calcule)}</div>
        ${this._coef_line(det, t, d)}
        ${this._ventilation(det, t.calcule_vente, t.calcule_mo, t.commandes, t.taches, t.calcule_construction, t.machines, t.calcule_objectifs)}
        <div class="k-line"><span>Versé</span><b>${this._fmt(t.verse)}</b></div>
        <div class="k-line"><span>Reste</span>${t.ouvert ? this._reste(t.reste) : "—"}</div>
        <div class="k-line rp-muted"><span>Cumul reste</span><span>${t.ouvert ? this._fmt(t.cumul_reste) : "—"}</span></div>
        ${this._appreciation_bloc(t, d)}
      </div>`;
    });
    k += `<div class="rp-kpi total">
        <div class="k-lbl">Total à ce jour${det.annuelle ? " · trimestres" : ""}</div>
        <div class="k-val">${this._reste(det.reste)}</div>
        <div class="k-line"><span>Calculé</span><b>${this._fmt(det.total_calcule)}</b></div>
        ${flt(det.total_brut, 3) !== flt(det.total_calcule, 3) ? `<div class="k-line rp-muted"><span>brut avant coefficient</span><span>${this._fmt(det.total_brut)}</span></div>` : ""}
        ${this._ventilation(det, det.total_vente, det.total_mo, undefined, undefined, det.total_construction, undefined, det.total_objectifs)}
        <div class="k-line"><span>Versé</span><b>${this._fmt(det.total_verse)}</b></div>
        <div class="k-line rp-muted"><span>reste à verser${det.annuelle ? " — la prime de fin d’année est comptée à part" : ""}</span></div>
      </div>`;
    k += this._carte_annuelle(det, d);
    if (det.hors_annee) {
      k += `<div class="rp-kpi"><div class="k-lbl">Hors année</div><div class="k-val rp-muted">${this._fmt(det.hors_annee)}</div>
        <div class="k-line rp-muted"><span>commandes livrées avant ${d.annee}, non comptées</span></div></div>`;
    }
    this.$root.find("#rp-kpis").html(k);

    // Versements
    let v = "";
    if (!det.versements.length) {
      v = '<div class="rp-empty">Aucun versement enregistré pour cette année.</div>';
    } else {
      v = '<table class="rp-tbl"><thead><tr><th>Date</th><th>Trimestre</th><th class="num">Montant</th><th>Écriture de caisse</th><th>Remarque</th><th></th></tr></thead><tbody>';
      det.versements.forEach((x) => {
        v += `<tr><td>${frappe.datetime.str_to_user(x.date_versement)}</td><td><span class="rp-badge">${x.trimestre === "Annuelle" ? "Fin d’année" : x.trimestre}</span></td>
          <td class="num"><b>${this._fmt(x.montant)}</b></td>
          <td>${x.journal_entry ? `${d.global ? `<a href="/app/journal-entry/${x.journal_entry}" target="_blank">${x.journal_entry}</a>` : frappe.utils.escape_html(x.journal_entry)}${cint(x.ecriture_soldee) ? ' <span class="rp-muted" title="Le reste de l\'écriture est une autre prime">(part)</span>' : ""}` : '<span class="rp-muted">—</span>'}</td>
          <td class="rp-muted">${frappe.utils.escape_html(x.remarque || "")}</td>
          <td>${d.peut_modifier ? `<span class="rp-del" data-name="${x.name}" title="Supprimer">🗑️</span>` : ""}</td></tr>`;
      });
      v += `<tr class="rp-total"><td colspan="2">Total versé</td><td class="num">${this._fmt(det.total_verse_tout !== undefined ? det.total_verse_tout : det.total_verse)}</td><td colspan="3"></td></tr></tbody></table>`;
    }
    this.$root.find("#rp-versements").html(v);
    this.$root.find("[data-action='ajouter']").toggle(!!d.peut_modifier);

    // Écritures de caisse « prime » non rattachées (tous employés : c'est à l'utilisateur de dire à qui)
    let c = "";
    if (d.peut_modifier && d.ecritures_candidates.length) {
      c = `<div class="rp-title" style="font-size:12.5px">Écritures de caisse « prime » de ${d.annee} pas entièrement rattachées
        <span class="rp-sub">« Rattacher » affecte le reste à ${frappe.utils.escape_html(det.employee_name)} — réduisez le montant si la prime n'en est qu'une part (écriture partagée entre deux vendeurs, ou qui contient autre chose)</span></div>
        <table class="rp-tbl rp-cand"><thead><tr><th>Date</th><th>Écriture</th><th class="num">Montant</th><th class="num">Déjà rattaché</th><th class="num">Reste</th><th>Remarque</th><th></th></tr></thead><tbody>`;
      d.ecritures_candidates.forEach((x) => {
        c += `<tr><td>${frappe.datetime.str_to_user(x.date)}</td><td><a href="/app/journal-entry/${x.name}" target="_blank">${x.name}</a></td>
          <td class="num">${this._fmt(x.montant)}</td><td class="num${x.deja_rattache ? "" : " rp-muted"}">${this._fmt(x.deja_rattache)}</td>
          <td class="num"><b>${this._fmt(x.reste)}</b></td><td class="rp-muted">${frappe.utils.escape_html(x.remarque)}</td>
          <td><button class="btn btn-default btn-xs rp-rattacher" data-name="${x.name}" data-montant="${x.reste}" data-total="${x.montant}"
              data-deja="${x.deja_rattache}" data-date="${x.date}" data-remarque="${frappe.utils.escape_html(x.remarque)}">Rattacher</button></td></tr>`;
      });
      c += "</tbody></table>";
    }
    this.$root.find("#rp-candidates").html(c);

    this._render_simulateur(det);
    this._render_toile(det, d);

    // Interventions mois par mois (prime d'intervention des techniciens), puis main-d'œuvre réalisée (tâches)
    this._render_interventions(det, d);
    this._render_stock_achats(det, d);
    this._render_taches(det, d);
    // Machines construites chez nous et livrées
    this._render_machines(det, d);

    // Ventes : un onglet par trimestre
    this._render_lignes(det, d);
  }

  // Ventes — commandes prises en compte : un onglet par trimestre (le trimestre en cours d'abord),
  // « Toute l'année » en dernier. Les lignes retirées (retour, vente non payée) sont en rouge.
  _render_lignes(det, d) {
    const esc = frappe.utils.escape_html;
    const pertes = det.lignes.filter((l) => l.type === "Perte").length;
    const nb_retours = det.lignes.filter((l) => l.retour && l.type !== "Perte").length;
    const nb_cdes = det.lignes.filter((l) => !l.retour && !l.complement).length;
    this.$root.find("#rp-det-sub").text(`${nb_cdes} commande${nb_cdes > 1 ? "s" : ""}`
      + (nb_retours ? ` · ${nb_retours} retour${nb_retours > 1 ? "s" : ""} déduit${nb_retours > 1 ? "s" : ""}` : "")
      + (pertes ? ` · ${pertes} vente${pertes > 1 ? "s" : ""} non payée${pertes > 1 ? "s" : ""} retirée${pertes > 1 ? "s" : ""}` : ""));
    this.$root.find("#rp-card-lignes").toggle(!!(det.lignes.length || this._compte_ventes(det.mode)));
    if (!det.lignes.length) {
      this.$root.find("#rp-lignes").html('<div class="rp-empty">Aucune commande livrée sur la période.</div>');
      return;
    }
    const groupes = {};
    det.lignes.forEach((l) => { (groupes[l.trimestre || "hors"] = groupes[l.trimestre || "hors"] || []).push(l); });
    const somme = (ls) => ls.reduce((a, l) => ({ ttc: a.ttc + l.ttc, ttc_e: a.ttc_e + l.ttc_e, ht: a.ht + l.ht, ht_e: a.ht_e + l.ht_e, p: a.p + l.prime }),
      { ttc: 0, ttc_e: 0, ht: 0, ht_e: 0, p: 0 });
    const ouverts = det.trimestres.filter((t) => t.ouvert).map((t) => t.code);
    // Onglet ouvert : celui choisi tant qu'on reste sur le même employé et la même année, sinon le trimestre en cours.
    const cle = `${det.employee}|${d.annee}`;
    if (this._onglet_cle !== cle || !this._onglet_ventes) {
      this._onglet_cle = cle;
      this._onglet_ventes = ouverts[ouverts.length - 1] || "Q1";
      this._filtre_ventes = "";
    }
    const actif = this._onglet_ventes;
    let onglets = det.trimestres.map((t) => {
      const tot = somme(groupes[t.code] || []);
      return `<button type="button" class="rp-onglet${actif === t.code ? " actif" : ""}${t.ouvert ? "" : " ferme"}" data-onglet="${t.code}">${t.libelle}
        <span>${(groupes[t.code] || []).length ? this._fmt(tot.p) : t.ouvert ? "aucune vente" : "à venir"}</span></button>`;
    }).join("");
    if (groupes.hors) onglets += `<button type="button" class="rp-onglet${actif === "hors" ? " actif" : ""}" data-onglet="hors">Hors ${d.annee}<span>non comptées</span></button>`;
    onglets += `<button type="button" class="rp-onglet${actif === "tout" ? " actif" : ""}" data-onglet="tout">Toute l’année<span>${this._fmt(somme(det.lignes.filter((l) => l.trimestre)).p)}</span></button>`;

    const entete = `<table class="rp-tbl"><thead><tr><th>Commande</th><th>Date commande</th><th>Livraison</th><th>Client</th>
      <th class="num">TTC</th><th class="num">TTC éligible</th><th class="num">HT</th><th class="num">HT éligible</th><th class="num">Prime</th><th>Type</th></tr></thead><tbody>`;
    // Prime comptée au paiement : la ligne garde ce qui est payé ; ce que vaudra le reste est écrit dessous, en petit.
    const attend = (l, champ) => (l.attente ? `<div class="rp-attend" title="${l.attente.etat === "reportee" ? "Sera comptée dans l’année du paiement" : "Sera comptée quand le reste sera payé"}">${l.attente.etat === "reportee" ? "en " + l.attente.annee : "en attente"} : ${this._fmt(l.attente[champ])}</div>` : "");
    const ligne = (l) => {
      const piece = l.type === "Perte"
        ? `<div class="rp-muted" style="font-size:10.5px">✖ <a href="/app/${l.perte.piece_type === "Journal Entry" ? "journal-entry" : "payment-entry"}/${l.retour}" target="_blank">${l.retour}</a> · vente du ${frappe.datetime.str_to_user(l.date_vente)}</div>`
        : l.retour ? `<div class="rp-muted" style="font-size:10.5px">↩ <a href="/app/delivery-note/${l.retour}" target="_blank">${l.retour}</a></div>`
        : l.complement ? `<div class="rp-muted" style="font-size:10.5px">↳ paiement reçu le ${frappe.datetime.str_to_user(l.complement.payee_le)} : ${this._fmt(l.complement.montant)} DT</div>` : "";
      return `<tr${l.retour ? ' class="rp-retour"' : l.complement ? ' class="rp-complement"' : l.perte ? ' class="rp-perdue"' : (l.paiement && l.paiement.etat === "hors") ? ' class="rp-hors"' : l.dette ? ' class="rp-dette"' : ""}><td><a href="/app/sales-order/${l.commande}" target="_blank">${l.commande}</a>${piece}</td>
        <td>${frappe.datetime.str_to_user(l.date_commande)}</td><td>${frappe.datetime.str_to_user(l.complement ? l.date_vente : l.date_livraison)}</td>
        <td><a href="/app/customer/${encodeURIComponent(l.client)}" target="_blank">${esc(l.client_nom || l.client)}</a></td>
        <td class="num">${this._fmt(l.ttc)}</td><td class="num">${this._fmt(l.ttc_e)}</td><td class="num">${this._fmt(l.ht)}</td><td class="num">${this._fmt(l.ht_e)}${attend(l, "ht_e")}</td>
        <td class="num"><b>${this._fmt(l.prime)}</b>${attend(l, "prime")}</td><td>${this._badges_ligne(l)}</td></tr>`;
    };
    const total = (lib, ls, cls) => {
      const tot = somme(ls);
      return `<tr class="${cls}"><td colspan="4">${lib}</td>
        <td class="num">${this._fmt(tot.ttc)}</td><td class="num">${this._fmt(tot.ttc_e)}</td><td class="num">${this._fmt(tot.ht)}</td><td class="num">${this._fmt(tot.ht_e)}</td><td class="num">${this._fmt(tot.p)}</td><td></td></tr>`;
    };
    const compte = (ls) => {
      const r = ls.filter((l) => l.retour && l.type !== "Perte").length, p = ls.filter((l) => l.type === "Perte").length, c = ls.filter((l) => !l.retour && !l.complement).length;
      const k = ls.filter((l) => l.complement).length;
      return `${c} commande${c > 1 ? "s" : ""} prise${c > 1 ? "s" : ""} en compte${k ? ` · ${k} paiement${k > 1 ? "s" : ""} reçu${k > 1 ? "s" : ""} sur des ventes d’un autre trimestre` : ""}${r ? ` · ${r} retour${r > 1 ? "s" : ""} déduit${r > 1 ? "s" : ""}` : ""}${p ? ` · ${p} vente${p > 1 ? "s" : ""} non payée${p > 1 ? "s" : ""} retirée${p > 1 ? "s" : ""}` : ""}`;
    };
    // Ventes encore en dette aujourd’hui : en jaune, comptées dans la prime (rien n’est retiré).
    const en_dette = (ls) => {
      const dues = ls.filter((l) => l.dette && !l.retour && !l.perte);
      if (!dues.length) return "";
      const du = dues.reduce((a, l) => a + l.dette.montant, 0), prime = dues.reduce((a, l) => a + l.prime, 0);
      const attente = dues.reduce((a, l) => a + (l.attente ? l.attente.prime : 0), 0);
      const hors = dues.filter((l) => l.paiement && l.paiement.etat === "hors").length;
      return `<div class="rp-dette-resume"><b>${dues.length} vente${dues.length > 1 ? "s" : ""} encore en dette</b> (en jaune${hors ? ", en orange si le délai est dépassé" : ""}) : ${this._fmt(du)} restent à payer`
        + (attente ? ` · <b>prime en attente : ${this._fmt(attente)}</b>, comptée quand le reste sera payé` : "")
        + (prime > 0.0005 ? ` · prime comptée dessus : ${this._fmt(prime)}` : "") + `</div>`;
    };
    // Politique de paiement (Config Prime, par groupe de clients) : la mesure des ventes jugées. Rien n’est retiré.
    const politique = (ls) => {
      const j = ls.filter((l) => l.paiement && !l.retour && !l.perte);
      if (!j.length) return "";
      const n = (e) => j.filter((l) => l.paiement.etat === e).length;
      const dans = n("ok") + n("delai"), hors = n("hors"), tard = n("retard");
      return `<div class="rp-politique"><b>Politique de paiement</b> : ${dans} vente${dans > 1 ? "s" : ""} sur ${j.length} dans la règle (<b>${flt(100 * dans / j.length, 1)} %</b>)`
        + (hors ? ` · <span class="rp-badge hors">${hors} hors règle</span>` : "")
        + (tard ? ` · <span class="rp-badge tard">${tard} payée${tard > 1 ? "s" : ""} en retard</span>` : "")
        + ` <span class="rp-muted">— clients dont le groupe a un délai de paiement (compté depuis la facture pour un client facturé au mois) ; la prime n’est pas modifiée</span></div>`;
    };
    // Filtres « où ça ne marche pas » : ne garder que les ventes à problème de l’onglet ouvert. Un filtre sans vente
    // n’est pas proposé ; le total sous le tableau est alors celui des lignes affichées.
    const vente = (l) => !l.retour && !l.perte;
    const FILTRES = [
      { cle: "attente", titre: "Prime en attente", aide: "Ventes qui doivent encore de l’argent : la part de prime de ce qui reste dû attend son paiement", test: (l) => !!l.attente,
        valeur: (ls) => ls.reduce((a, l) => a + l.attente.prime, 0) },
      { cle: "hors", titre: "Hors règle de paiement", aide: "En dette après le délai de leur groupe de clients, ou chèque / traite impayé", test: (l) => vente(l) && l.paiement && l.paiement.etat === "hors" },
      { cle: "dette", titre: "En dette", aide: "Toutes les ventes qui doivent encore de l’argent aujourd’hui", test: (l) => vente(l) && !!l.dette,
        valeur: (ls) => ls.reduce((a, l) => a + l.dette.montant, 0) },
      { cle: "tard", titre: "Payées en retard", aide: "Soldées, mais après le délai de leur groupe de clients", test: (l) => vente(l) && l.paiement && l.paiement.etat === "retard" },
      { cle: "deplacee", titre: "Payées un autre trimestre", aide: "Payées, en tout ou en partie, un autre trimestre que celui de la livraison : chaque paiement compte au trimestre où il est reçu", test: (l) => vente(l) && (!!l.payee_le || !!l.part_payee) },
      { cle: "retiree", titre: "Retours et ventes non payées", aide: "Retours déduits et ventes retirées pour perte de non paiement", test: (l) => !!l.retour || !!l.perte },
    ];
    const base = actif === "tout" ? det.lignes.filter((l) => l.trimestre) : (groupes[actif] || []);
    if (this._filtre_ventes && !FILTRES.some((f) => f.cle === this._filtre_ventes)) this._filtre_ventes = "";
    const filtre = FILTRES.find((f) => f.cle === this._filtre_ventes);
    const garde = (ls) => (filtre ? ls.filter(filtre.test) : ls);
    const puces = FILTRES.map((f) => ({ f, ls: base.filter(f.test) })).filter((x) => x.ls.length || x.f === filtre);
    const filtres = puces.length
      ? `<div class="rp-filtres"><span class="rp-filtres-titre">Voir seulement :</span>
          <button type="button" class="rp-filtre${filtre ? "" : " actif"}" data-filtre="">Tout <span>${base.length}</span></button>`
        + puces.map(({ f, ls }) => `<button type="button" class="rp-filtre ${f.cle}${filtre === f ? " actif" : ""}" data-filtre="${f.cle}" title="${f.aide}">${f.titre}
            <span>${ls.length}${f.valeur && ls.length ? " · " + this._fmt(f.valeur(ls)) : ""}</span></button>`).join("") + "</div>"
      : "";
    let h = `<div class="rp-onglets">${onglets}</div>${filtres}`;
    const vide = `<div class="rp-empty">Aucune vente « ${filtre ? filtre.titre : ""} » ici. <a href="#" class="rp-filtre-retirer">Tout afficher</a></div>`;
    if (actif === "tout") {
      if (filtre && !garde(base).length) {
        h += vide;
      } else {
        h += entete;
        ["Q1", "Q2", "Q3", "Q4"].forEach((t) => {
          const ls = garde(groupes[t] || []);
          if (!ls.length) return;
          const trim = det.trimestres.find((x) => x.code === t);
          h += total(`${trim ? trim.libelle : t} <span class="rp-muted">· ${filtre ? `${ls.length} ligne${ls.length > 1 ? "s" : ""} affichée${ls.length > 1 ? "s" : ""}` : compte(ls)}</span>`, ls, "rp-trim") + ls.map(ligne).join("");
        });
        h += total(filtre ? "Total des lignes affichées" : "Total de l’année", garde(base), "rp-total") + "</tbody></table>";
        h += politique(garde(base)) + en_dette(garde(base));
      }
    } else {
      const tous = groupes[actif] || [], ls = garde(tous);
      const trim = det.trimestres.find((x) => x.code === actif);
      if (!tous.length) {
        h += `<div class="rp-empty">${trim && !trim.ouvert ? "Trimestre à venir." : "Aucune vente prise en compte sur ce trimestre."}</div>`;
      } else if (!ls.length) {
        h += vide;
      } else {
        h += `<div class="rp-onglet-resume">${compte(tous)}${actif === "hors" ? " — livrées avant l’année, non comptées" : ""}${filtre ? ` — <b>${ls.length} affichée${ls.length > 1 ? "s" : ""}</b> (${filtre.titre})` : ""}</div>`
          + entete + ls.map(ligne).join("")
          + total(filtre ? "Total des lignes affichées" : actif === "hors" ? "Total (non compté)" : `Total ${trim ? trim.libelle : ""}`, ls, "rp-total") + "</tbody></table>";
        h += politique(ls) + en_dette(ls);
      }
    }
    this.$root.find("#rp-lignes").html(h);
    this.$root.find("#rp-lignes .rp-onglet").on("click", (e) => {
      this._onglet_ventes = $(e.currentTarget).attr("data-onglet");
      this._render_lignes(det, d);
    });
    this.$root.find("#rp-lignes .rp-filtre").on("click", (e) => {
      this._filtre_ventes = $(e.currentTarget).attr("data-filtre") || "";
      this._render_lignes(det, d);
    });
    this.$root.find("#rp-lignes .rp-filtre-retirer").on("click", (e) => {
      e.preventDefault();
      this._filtre_ventes = "";
      this._render_lignes(det, d);
    });
  }

  // Type d'une ligne de vente : retour déduit, nouveau client pro (avec son taux), entretien / réparation.
  _badges_ligne(l) {
    const b = [];
    if (l.type === "Perte") b.push(`<span class="rp-badge retour" title="Perte de non paiement de ${this._fmt(l.perte.montant)} passée le ${frappe.datetime.str_to_user(l.perte.jour)} : la vente sort de la prime">Vente non payée</span>`);
    else if (l.retour) b.push('<span class="rp-badge retour">Retour</span>');
    else if (l.perte) b.push(`<span class="rp-badge perdue" title="Perte de non paiement de ${this._fmt(l.perte.montant)} : sa prime est retirée le ${frappe.datetime.str_to_user(l.perte.jour)}">Non payée · retirée le ${frappe.datetime.str_to_user(l.perte.jour)}</span>`);
    else if (l.type) b.push(`<span class="rp-badge">${l.type}</span>`);
    const pp = !l.retour && !l.perte ? l.paiement : null;
    // Client facturé au mois : le délai part de sa facture (fin du mois tant qu’elle n’est pas faite).
    const depuis = !pp ? "" : !pp.mensuel ? "la livraison"
      : `${pp.facturee ? "la facture du mois" : "la fin du mois (facture du mois à venir)"} du ${frappe.datetime.str_to_user(pp.depart)}`;
    if (pp && pp.etat === "hors") {
      const regle = `${pp.accord ? "Accord de paiement avec ce client" : `Règle du groupe ${frappe.utils.escape_html(pp.groupe || "")}`} : dette acceptée ${pp.jours_dette} jour${pp.jours_dette > 1 ? "s" : ""} après ${depuis}, soit jusqu’au ${frappe.datetime.str_to_user(pp.limite)}`;
      b.push(pp.motif === "impaye"
        ? `<span class="rp-badge hors" title="${regle}. Chèque ou traite revenu impayé.">Hors règle · impayé</span>`
        : `<span class="rp-badge hors" title="${regle}">Hors règle · ${pp.retard} j de retard</span>`);
    } else if (pp && pp.etat === "retard") {
      b.push(pp.motif === "banque_tard"
        ? `<span class="rp-badge tard" title="Chèque ou traite entré en banque après le ${frappe.datetime.str_to_user(pp.limite_banque)} (${pp.jours_echeance} jours après ${depuis})">Chèque / traite tardif · ${pp.retard} j</span>`
        : `<span class="rp-badge tard" title="Réglée après le ${frappe.datetime.str_to_user(pp.limite)} (${pp.jours_dette} jour${pp.jours_dette > 1 ? "s" : ""} après ${depuis})">Payée en retard · ${pp.retard} j</span>`);
    }
    if (pp && pp.accord && pp.etat !== "ok") b.push(`<span class="rp-badge accord" title="Ce client a un accord de paiement : dette acceptée ${pp.jours_dette} jour${pp.jours_dette > 1 ? "s" : ""} après ${depuis}">Accord</span>`);
    const pc = (x) => `${flt(100 * x, 1)} %`;
    if (l.complement) {
      b.push(`<span class="rp-badge paye" title="Vente livrée le ${frappe.datetime.str_to_user(l.date_vente)} : ce paiement de ${this._fmt(l.complement.montant)} DT, reçu le ${frappe.datetime.str_to_user(l.complement.payee_le)}, compte sa part de la prime (${pc(l.complement.part)}) dans ce trimestre">${l.reportee_de ? `Vente de ${l.reportee_de} · ` : ""}paiement du ${frappe.datetime.str_to_user(l.complement.payee_le)} · ${pc(l.complement.part)}</span>`);
    } else if (l.part_payee) {
      b.push(`<span class="rp-badge paye" title="${this._fmt(l.part_payee.montant)} DT payés${l.payee_le ? ` jusqu’au ${frappe.datetime.str_to_user(l.part_payee.payee_le)}` : " dans le trimestre de la livraison"} : la prime de cette part est comptée ici ; le reste compte au trimestre de son paiement">${l.reportee_de ? `Vente de ${l.reportee_de} · ` : ""}comptée à ${pc(l.part_payee.part)}${l.payee_le ? ` · payée le ${frappe.datetime.str_to_user(l.payee_le)}` : ""}</span>`);
    } else if (l.reportee_de && !l.retour) {
      b.push(`<span class="rp-badge paye" title="Vente livrée le ${frappe.datetime.str_to_user(l.date_livraison)}, payée le ${frappe.datetime.str_to_user(l.payee_le)} : elle compte au trimestre du paiement">Vente de ${l.reportee_de} · payée le ${frappe.datetime.str_to_user(l.payee_le)}</span>`);
    } else if (l.payee_le && !l.retour) {
      b.push(`<span class="rp-badge paye" title="Vente livrée le ${frappe.datetime.str_to_user(l.date_livraison)}, payée le ${frappe.datetime.str_to_user(l.payee_le)} : elle compte au trimestre du paiement">Payée le ${frappe.datetime.str_to_user(l.payee_le)}</span>`);
    }
    if (l.attente && l.attente.etat === "reportee") {
      b.push(`<span class="rp-badge attente" title="Reste payé le ${frappe.datetime.str_to_user(l.attente.payee_le)} : sa part de prime (${this._fmt(l.attente.prime)}) compte en ${l.attente.annee}">Reste payé en ${l.attente.annee} · compté en ${l.attente.annee}</span>`);
    } else if (l.attente && l.retour) {
      b.push(`<span class="rp-badge attente" title="La vente attend une partie de son paiement : ce retour ne reprend que sur la part déjà comptée">Vente en attente</span>`);
    } else if (l.attente) {
      b.push(`<span class="rp-badge attente" title="${l.attente.du ? `${this._fmt(l.attente.du)} DT restent dus` : `Échéance du ${frappe.datetime.str_to_user(l.attente.prevue_le)} pas encore reçue`} : leur part de prime (${this._fmt(l.attente.prime)}) sera comptée au trimestre où ils seront payés">Prime en attente${l.attente.part < 0.9995 ? ` · ${pc(l.attente.part)}` : ""}</span>`);
    }
    if (l.dette && !l.retour && !l.perte) {
      b.push(`<span class="rp-badge dette" title="${frappe.utils.escape_html((l.dette.natures || []).join(", "))} depuis le ${frappe.datetime.str_to_user(l.dette.depuis)}${pp && pp.etat === "delai" ? ` — dans le délai jusqu’au ${frappe.datetime.str_to_user(pp.limite)}` : ""}${l.attente ? "" : " : la prime de cette vente reste comptée"}">En dette · ${this._fmt(l.dette.montant)}</span>`);
    }
    if (l.nouveau_depuis && !l.partage) {
      b.push(`<span class="rp-badge nouveau" title="Nouveau client pro depuis le ${frappe.datetime.str_to_user(l.nouveau_depuis)}">Nouveau pro · ${flt(l.taux * 100, 2)} %</span>`);
    } else if (l.nouveau_depuis) {
      b.push(`<span class="rp-badge nouveau" title="Nouveau client pro depuis le ${frappe.datetime.str_to_user(l.nouveau_depuis)}">Nouveau pro</span>`);
    }
    if (l.entretien_complet) {
      // mode « Technicien » (08/12/2026) : il a mis tout ce qui était proposé — seules ces ventes comptent pour lui
      b.push(`<span class="rp-badge nouveau" title="Tout ce qui était dû chez le client y est : ${frappe.utils.escape_html((l.entretien_complet || []).join(", "))}">🔧 Entretien complet · ${flt(l.taux * 100, 2)} %</span>`);
    }
    if (l.partage && !l.entretien_complet) {
      const avec = frappe.utils.escape_html(l.partage.avec || "");
      b.push(l.partage.role === "traite"
        ? `<span class="rp-badge partage" title="Client affecté à ${avec} : vous avez traité la commande">Client de ${avec} · ${flt(l.taux * 100, 2)} %</span>`
        : `<span class="rp-badge partage" title="Votre client, commande traitée par ${avec}">Traité par ${avec} · ${flt(l.taux * 100, 2)} %</span>`);
    }
    return b.join(" ");
  }

  // Une tranche du barème annuel : « de 90,000 à 120,000 · 2 % ».
  _tranche(t) {
    return `${this._fmt0(t.de)} → ${t.a ? this._fmt0(t.a) : "et plus"}`;
  }

  _fmt0(v) {
    return format_number(v || 0, null, 0);
  }

  // Prime annuelle par tranches : où il en est, ce que rapporte chaque tranche, ce qui manque pour la suivante.
  _carte_annuelle(det, d) {
    const a = det.annuelle;
    if (!a) return "";
    const pct = (v) => `${flt(v, 3)} %`;
    const tranches = (a.tranches || []).map((t) =>
      `<div class="k-line tranche${t.atteinte ? "" : " rp-muted"}"><span>${t.atteinte ? "✅" : "▫️"} ${this._tranche(t)} · ${pct(t.taux)}</span><span>${flt(t.montant) ? this._fmt(t.montant) : ""}</span></div>`).join("");
    const suite = a.prochain
      ? `<div class="k-line" style="margin-top:4px"><span>Il manque</span><b>${this._fmt(a.prochain.manque)}</b></div>
         <div class="k-line rp-muted"><span>pour la tranche à ${pct(a.prochain.taux)}</span></div>`
      : `<div class="k-line rp-muted" style="margin-top:4px"><span>Dernière tranche atteinte</span></div>`;
    // Paiement : à part des trimestres, à partir de janvier de l'année suivante, en une fois ou sur plusieurs mois.
    const ech = a.echeancier || [];
    const r = a.regle_paiement || {};
    const quand = !ech.length ? ""
      : ech.length === 1 ? `Payée en <b>${this._mois(ech[0].mois)}</b>, en une fois`
        : `Payée sur <b>${ech.length} mois</b>, de ${this._mois(ech[0].mois)} à ${this._mois(ech[ech.length - 1].mois)}`;
    const echeances = ech.map((e) =>
      `<div class="k-line tranche"><span>${flt(e.reste) <= 0.0005 ? "✅" : flt(e.verse) ? "◐" : "▫️"} ${this._mois(e.mois)}</span><span>${this._fmt(e.montant)}${flt(e.verse) && flt(e.reste) > 0.0005 ? ` <span class="rp-muted">(versé ${this._fmt(e.verse)})</span>` : ""}</span></div>`).join("");
    const regle = r.seuil_bas
      ? `<div class="k-line rp-muted" style="white-space:normal"><span>Règle : en janvier si elle fait moins de ${this._fmt(r.seuil_bas)} ; sur ${r.mois_moyen} mois jusqu’à ${this._fmt(r.seuil_haut)} ; sur ${r.mois_haut} mois au-dessus.</span></div>` : "";
    const paiement = ech.length
      ? `<div class="k-line" style="margin-top:8px;border-top:1px dashed #f3d9a4;padding-top:6px"><span>${quand}</span></div>
         ${echeances}
         <div class="k-line"><span>Versé</span><b>${this._fmt(a.verse)}</b></div>
         <div class="k-line"><span>Reste</span>${this._reste(a.reste)}</div>${regle}`
      : `<div class="k-line rp-muted" style="margin-top:8px"><span>Rien à payer pour l’instant.</span></div>${regle}`;
    return `<div class="rp-kpi annuelle">
        <div class="k-lbl">Prime de fin d’année ${d.annee}</div>
        <div class="k-val">${this._fmt(a.montant)}</div>
        <div class="k-line rp-muted"><span>à ce jour — arrêtée au 31 décembre · à part des trimestres · hors coefficient</span></div>
        ${a.bareme ? `<div class="k-line rp-muted"><span>Barème « ${frappe.utils.escape_html(a.bareme)} »</span></div>` : ""}
        <div class="k-line"><span>${a.base ? frappe.utils.escape_html(a.base.libelle.charAt(0).toUpperCase() + a.base.libelle.slice(1)) : "Ventes HT de l’année"}</span><b>${this._fmt(a.total_ht)}</b></div>
        ${a.base ? `<div class="k-line rp-muted"><span>Hall ${this._fmt(a.base.hall)} · Aramex ${this._fmt(a.base.aramex)}</span></div>` : ""}
        <div class="k-line rp-muted"><span>${a.base ? frappe.utils.escape_html(a.base.note) : "hors main-d’œuvre et livraison"} · ${a.sur_tout_le_total ? "% sur tout le total" : "% sur la part dans la tranche"}</span></div>
        ${tranches}
        ${suite}
        ${paiement}
      </div>`;
  }

  // « 2027-01 » → « janvier 2027 »
  _mois(m) {
    const noms = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"];
    const [an, mo] = String(m).split("-");
    return `${noms[cint(mo) - 1]} ${an}`;
  }

  // ── Toile d'araignée des comportements : dessinée par suivi_toile.js, chargé à la demande ────
  async _render_toile(det, d) {
    const $c = this.$root.find("#rp-card-toile");
    if (!$c.length) return;                               // ancien gabarit encore en cache : pas de carte
    await frappe.require("/assets/customization_app/js/suivi_toile.js");
    if (!window.ToileComportements) return;
    if (!this._toile) this._toile = new window.ToileComportements($c, { apres_coefficient: () => this._fetch() });
    this._toile.ouvrir(det.employee, d.annee);
  }

  // ── Simulateur des deux primes de vente (prime sur les ventes + prime annuelle) ──────────────
  // Le calcul est fait par le serveur (rapport_prime.simuler) avec les règles de l'année choisie.
  _render_simulateur(det) {
    const $c = this.$root.find("#rp-card-simu");
    if (!this._compte_ventes(det.mode)) { $c.hide(); return; }
    $c.show();
    if (this._simu_employe !== det.employee) {            // autre employé : on repart de ses ventes
      this._simu_employe = det.employee;
      this._simu = null;
      $c.find("#rp-simu").hide().empty();
      $c.find("[data-action='simuler']").show();
    }
  }

  async _simuler(saisie) {
    const det = this._data.detail, $z = this.$root.find("#rp-simu");
    const args = { employee: det.employee };
    if (saisie) Object.assign(args, saisie);
    const r = (await frappe.call({ method: "customization_app.rapport_prime.simuler", args })).message;
    if (!this._data.detail || this._data.detail.employee !== r.employee) return;      // on a changé d'employé entre-temps
    const premiere = !this._simu;
    this._simu = r;
    if (premiere || !saisie) {
      $z.html(`<div class="rp-simu-saisie">
          <div class="rp-field"><label>Règles de l’année</label>
            <select class="form-control" id="rp-simu-annee" style="width:110px">${r.annees.map((y) => `<option value="${y}">${y}</option>`).join("")}</select></div>
          <div class="rp-field"><label>Ventes HT sur l’année</label>
            <input type="number" class="form-control" id="rp-simu-ventes" min="0" step="1000"></div>
          <div class="rp-field"><label>dont nouveaux clients pros</label>
            <input type="number" class="form-control" id="rp-simu-nouveaux" min="0" step="1000"></div>
          ${(r.baremes || []).length ? `<div class="rp-field"><label>Barème annuel</label>
            <select class="form-control" id="rp-simu-bareme" style="width:230px">
              <option value="">${r.bareme_employe ? "Le sien : " + frappe.utils.escape_html(r.bareme_employe) : "Le sien (aucun)"}</option>
              ${r.baremes.map((b) => `<option value="${frappe.utils.escape_html(b)}">Essayer : ${frappe.utils.escape_html(b)}</option>`).join("")}
            </select></div>` : ""}
          <button class="btn btn-default btn-sm" data-action="simu-reprendre" title="Remettre ses ventes de l’année">↺ Ses ventes ${r.annee_reference}</button>
        </div>
        <div class="rp-muted" style="font-size:11.5px;margin:6px 0 10px">Pré-rempli avec les ventes de ${frappe.utils.escape_html(det.employee_name)} en ${r.annee_reference} (hors main-d’œuvre et livraison). Changez les montants : rien n’est enregistré.</div>
        <div id="rp-simu-resultat"></div>`).show();
      $z.find("#rp-simu-annee").val(String(r.annee));
      $z.find("#rp-simu-ventes").val(Math.round(r.ventes_ht));
      $z.find("#rp-simu-nouveaux").val(Math.round(r.nouveaux_ht));
      let attente = null;
      const relancer = () => {
        clearTimeout(attente);
        attente = setTimeout(() => this._simuler({
          annee: $z.find("#rp-simu-annee").val(), ventes_ht: $z.find("#rp-simu-ventes").val() || 0,
          nouveaux_ht: $z.find("#rp-simu-nouveaux").val() || 0, bareme: $z.find("#rp-simu-bareme").val() || "" }), 350);
      };
      $z.find("#rp-simu-ventes, #rp-simu-nouveaux").on("input", relancer);
      $z.find("#rp-simu-annee, #rp-simu-bareme").on("change", relancer);
      $z.find("[data-action='simu-reprendre']").on("click", () => { this._simu = null; this._simuler(); });
    }
    const pct = (v) => `<span class="rp-taux">${flt(v, 3)} %</span>`;
    let h = `<div class="rp-table-wrap"><table class="rp-tbl rp-simu-tbl"><thead><tr><th>Prime</th><th class="num">Ventes HT</th><th class="num">Montant</th></tr></thead><tbody>
      <tr><td>Prime sur les ventes ${pct(r.taux_vente * 100)}</td><td class="num">${this._fmt0(r.ventes_ht - r.nouveaux_ht)}</td><td class="num"><b>${this._fmt(r.prime_ventes)}</b></td></tr>
      <tr><td>Nouveaux clients pros ${pct(r.taux_nouveau * 100)}${r.nouveau_actif ? "" : `<div class="rp-muted" style="font-size:11.5px">taux majoré ${r.regles_depuis ? "seulement à partir du " + frappe.datetime.str_to_user(r.regles_depuis) : "non réglé"}</div>`}</td>
        <td class="num">${this._fmt0(r.nouveaux_ht)}</td><td class="num"><b>${this._fmt(r.prime_nouveaux)}</b></td></tr>`;
    if (!(r.tranches || []).length) {
      h += `<tr><td colspan="3" class="rp-muted">Prime annuelle : aucun barème affecté à cet employé en ${r.annee} (⚙️ Réglages).</td></tr>`;
    }
    (r.tranches || []).forEach((t) => {
      h += `<tr class="${t.atteinte ? "" : "rp-muted"}"><td>Prime annuelle · ${this._tranche(t)} ${pct(t.taux)}</td>
        <td class="num">${this._fmt0(t.base)}</td><td class="num">${t.atteinte ? `<b>${this._fmt(t.montant)}</b>` : "—"}</td></tr>`;
    });
    h += `<tr class="rp-total"><td>Total des primes de vente <span class="rp-taux" style="white-space:normal">soit ${flt(r.taux_effectif, 2)} % des ventes</span></td><td class="num">${this._fmt0(r.ventes_ht)}</td>
        <td class="num">${this._fmt(r.total)}</td></tr></tbody></table></div>
      <div class="rp-muted" style="font-size:11.5px;margin-top:6px">dont prime annuelle <b>${this._fmt(r.annuelle)}</b>${r.bareme ? ` — barème « ${frappe.utils.escape_html(r.bareme)} »${r.bareme_essai ? " à l’essai, non affecté" : ""}` : ""} (${r.mode_paliers === "À tout le total de l’année" ? "pourcentage appliqué à tout le total" : "pourcentage appliqué à la part des ventes dans chaque tranche"}). Avant coefficient du trimestre, sans les retours ni les ventes partagées avec un autre vendeur.</div>`;
    $z.find("#rp-simu-resultat").html(h);
  }

  // Coefficient du trimestre : « 100 % » cliquable (✏️) ; si ≠ 100 %, on montre le brut.
  _coef_line(det, t, d) {
    if (!t.ouvert) return "";
    const coef = flt(t.coefficient, 2);
    const btn = d.peut_modifier
      ? `<a href="#" class="rp-coef" data-trimestre="${t.code}" data-coef="${coef}" data-remarque="${frappe.utils.escape_html(t.coefficient_remarque || "")}" title="Modifier le coefficient">${coef} % ✏️</a>`
      : `<span>${coef} %</span>`;
    let h = `<div class="k-line"><span>Coefficient</span>${btn}</div>`;
    if (coef !== 100) h += `<div class="k-line rp-muted"><span>brut</span><span>${this._fmt(t.brut)}</span></div>`;
    if (t.coefficient_remarque) h += `<div class="k-line rp-muted" style="font-size:11px"><span>${frappe.utils.escape_html(t.coefficient_remarque)}</span></div>`;
    return h;
  }

  // Appréciation du responsable sous le trimestre (rouge dans le PDF), modifiable.
  _appreciation_bloc(t, d) {
    if (!t.ouvert) return "";
    const texte = (t.appreciation || "").trim();
    const lien = d.peut_modifier
      ? `<a href="#" class="rp-appr" data-trimestre="${t.code}" title="Appréciation du trimestre">${texte ? "✏️ modifier" : "✏️ Ajouter une appréciation"}</a>`
      : "";
    return `<div class="rp-appr-bloc" data-trimestre="${t.code}">
      ${texte ? `<div class="rp-appr-txt">${frappe.utils.escape_html(texte)}</div>` : ""}
      ${lien ? `<div class="k-line" style="font-size:11px">${lien}</div>` : ""}
    </div>`;
  }

  _dialog_appreciation(trimestre) {
    const det = this._data.detail;
    const t = det.trimestres.find((x) => x.code === trimestre);
    const dlg = new frappe.ui.Dialog({
      title: `Appréciation — ${det.employee_name}, ${t.libelle} ${this._data.annee}`,
      fields: [
        { fieldname: "appreciation", fieldtype: "Small Text", label: "Votre appréciation", default: t.appreciation || "",
          description: "Imprimée en rouge sous le trimestre dans le PDF. Vide = aucune appréciation." },
        { fieldname: "ia", fieldtype: "Button", label: "✨ Améliorer la formulation avec l'IA",
          click: async () => {
            const brut = dlg.get_value("appreciation");
            if (!brut || brut.trim().length < 3) { frappe.show_alert({ message: "Écrivez d'abord quelques mots.", indicator: "orange" }); return; }
            dlg.get_field("ia").$input.prop("disabled", true).text("⏳ Reformulation…");
            try {
              const r = await frappe.call({
                method: "customization_app.rapport_prime.ameliorer_appreciation",
                args: { texte: brut, employee: det.employee, annee: this._data.annee, trimestre,
                        contexte: { brut: t.brut, coefficient: t.coefficient, commandes: t.commandes, taches: t.taches } },
              });
              if (r.message) {
                dlg.set_value("appreciation", r.message);
                frappe.show_alert({ message: "Texte reformulé — relisez avant d'enregistrer", indicator: "blue" });
              }
            } finally {
              dlg.get_field("ia").$input.prop("disabled", false).text("✨ Améliorer la formulation avec l'IA");
            }
          } },
      ],
      primary_action_label: "Enregistrer",
      primary_action: async (values) => {
        await frappe.call({
          method: "customization_app.rapport_prime.enregistrer_appreciation",
          args: { employee: det.employee, annee: this._data.annee, trimestre, appreciation: values.appreciation || "" },
        });
        dlg.hide();
        frappe.show_alert({ message: "Appréciation enregistrée", indicator: "green" });
        this._fetch();
      },
    });
    dlg.show();
  }

  _dialog_coefficient(trimestre, coef, remarque) {
    const det = this._data.detail;
    const t = det.trimestres.find((x) => x.code === trimestre);
    const dlg = new frappe.ui.Dialog({
      title: `Coefficient — ${det.employee_name}, ${t.libelle} ${this._data.annee}`,
      fields: [
        { fieldname: "coefficient", fieldtype: "Percent", label: "Coefficient (%)", reqd: 1, default: coef,
          description: `Prime brute du trimestre : ${this._fmt(t.brut)}. 100 = tout, 50 = la moitié, 0 = rien.` },
        { fieldname: "remarque", fieldtype: "Small Text", label: "Motif", default: remarque || "" },
      ],
      primary_action_label: "Enregistrer",
      primary_action: async (values) => {
        await frappe.call({
          method: "customization_app.rapport_prime.enregistrer_coefficient",
          args: { employee: det.employee, annee: this._data.annee, trimestre, ...values },
        });
        dlg.hide();
        frappe.show_alert({ message: "Coefficient enregistré", indicator: "green" });
        this._fetch();
      },
    });
    dlg.show();
  }

  _compte_ventes(mode) { return !mode || mode === "Ventes" || mode === "Ventes + Main d'œuvre" || mode === "Technicien"; }
  _compte_mo(mode) { return mode === "Main d'œuvre" || mode === "Ventes + Main d'œuvre" || mode === "Technicien"; }

  // Sous-lignes « ventes / main-d'œuvre / construction » d'une carte, seulement si l'employé a
  // plusieurs sortes de prime.
  _ventilation(det, vente, mo, commandes, taches, construction, machines, objectifs) {
    const a_ventes = this._compte_ventes(det.mode), a_mo = this._compte_mo(det.mode);
    const a_cons = !!det.construction || !!flt(construction);
    const a_obj = det.mode === "Stock & achats" || !!flt(objectifs);
    const nb = [];
    if (a_ventes && commandes !== undefined) nb.push(`${commandes} commande${commandes > 1 ? "s" : ""}`);
    if (a_mo && taches !== undefined) nb.push(`${taches} tâche${taches > 1 ? "s" : ""}`);
    if (a_cons && machines !== undefined) nb.push(`${flt(machines, 2)} machine${machines > 1 ? "s" : ""}`);
    let h = nb.length ? `<div class="k-line"><span>${nb.join(" · ")}</span></div>` : "";
    if ([a_ventes, a_mo, a_cons, a_obj].filter(Boolean).length > 1) {
      if (a_ventes) h += `<div class="k-line rp-muted"><span>dont ventes</span><span>${this._fmt(vente)}</span></div>`;
      if (a_mo) h += `<div class="k-line rp-muted"><span>dont main-d'œuvre</span><span>${this._fmt(mo)}</span></div>`;
      if (a_obj) h += `<div class="k-line rp-muted"><span>dont stock &amp; achats</span><span>${this._fmt(flt(objectifs))}</span></div>`;
      if (a_cons) h += `<div class="k-line rp-muted"><span>dont construction</span><span>${this._fmt(flt(construction))}</span></div>`;
    }
    return h;
  }

  // Carte « Construction de machines » : les machines livrées qui donnent la prime de construction.
  _render_machines(det, d) {
    const $card = this.$root.find("#rp-card-machines");
    if (!$card.length) return;                            // ancien gabarit encore en cache : pas de carte
    const machines = det.machines || [], c = det.construction;
    if (!c && !machines.length) { $card.hide(); return; }
    $card.show();
    const esc = frappe.utils.escape_html;
    // Les délais de la prime de construction, en courbes (une par famille de machines), au-dessus du tableau.
    const courbes = this._courbes_delais((c && c.machines) || (d.construction && d.construction.machines) || [],
      (c || d.construction || {}).degression_depuis);
    const nb = machines.filter((m) => !m.retour).length;
    this.$root.find("#rp-machines-sub").text(`${nb} ligne${nb > 1 ? "s" : ""}` + (c ? ` · ${flt(c.taux * 100, 2)} % du coût de la machine (${c.role || "Construction"}), selon le délai` : "")
      + (c && c.renfort ? " — seulement les machines où il était en renfort sur une tâche de la commande" : ""));
    if (!machines.length) {
      const avant = c && c.depuis && d.periode.fin < c.depuis;
      this.$root.find("#rp-machines").html(courbes + `<div class="rp-empty">${avant
        ? `La prime de construction commence le ${frappe.datetime.str_to_user(c.depuis)} : rien à compter avant.`
        : "Aucune machine construite livrée sur la période."}</div>`);
      this._bind_courbes();
      return;
    }
    const sans_cout = machines.filter((m) => m.cout_manquant && !m.retiree).length;
    const estimes = machines.filter((m) => m.cout_source === "prix_public" && !m.retiree).length;
    const direction = !!d.global;
    let h = courbes + (sans_cout ? `<div class="rp-empty" style="color:#b02a37;text-align:left;padding:6px 0">⚠️ ${sans_cout} machine${sans_cout > 1 ? "s" : ""} sans coût : ni achat ni fabrication saisis, et pas de prix public — pas de prime calculée dessus.</div>` : "");
    if (estimes) h += `<div class="rp-empty" style="color:#92400e;text-align:left;padding:6px 0">${estimes} machine${estimes > 1 ? "s" : ""} sans achat ni fabrication saisis avant la livraison : coût <b>estimé</b> sur le prix public HT (badge « coût estimé »). Une fabrication saisie (Reconditionnement) donne le vrai coût.</div>`;
    h += `<table class="rp-tbl"><thead><tr><th>Bon de livraison</th><th>Commande</th><th>Livraison</th><th>Client</th><th>Machine</th>
      <th class="num">Qté</th><th class="num">Coût</th><th class="num">Délai</th><th class="num">Coût compté</th><th class="num">Prime</th>${direction ? "<th></th>" : ""}</tr></thead><tbody>`;
    const groupes = {};
    machines.forEach((m) => { (groupes[m.trimestre || "hors"] = groupes[m.trimestre || "hors"] || []).push(m); });
    ["Q1", "Q2", "Q3", "Q4", "hors"].forEach((q) => {
      const ls = groupes[q];
      if (!ls) return;
      const trim = det.trimestres.find((x) => x.code === q);
      const lib = trim ? trim.libelle : `Hors ${d.annee} (non comptées)`;
      const tot = ls.reduce((a, m) => ({ cout: a.cout + m.cout, part: a.part + m.part, p: a.p + m.prime }), { cout: 0, part: 0, p: 0 });
      h += `<tr class="rp-trim"><td colspan="6"><span class="rp-toggle" data-trimestre="m${q}">▾ ${lib}</span> <span class="rp-muted">· ${ls.length} ligne${ls.length > 1 ? "s" : ""}</span></td>
        <td class="num">${this._fmt(tot.cout)}</td><td></td><td class="num">${this._fmt(tot.part)}</td><td class="num">${this._fmt(tot.p)}</td>${direction ? "<td></td>" : ""}</tr>`;
      ls.forEach((m) => {
        const marque = (m.retour ? ' <span class="rp-badge" style="background:#fde2e2;color:#b02a37">↩ retour</span>' : m.transformee ? ' <span class="rp-badge">transformée</span>' : "")
          + (m.cout_manquant ? ' <span class="rp-badge" style="background:#fde2e2;color:#b02a37">coût non enregistré</span>' : "")
          + (m.cout_source === "prix_public" ? ` <span class="rp-badge attente" title="Ni achat ni fabrication saisis avant la livraison : ${flt((det.construction || d.construction || {}).prix_public * 100, 0)} % de ${this._fmt(m.prix_public)} TTC (prix public), TVA ${flt(m.tva, 2)} % retirée = ${this._fmt(m.cout_unitaire)} HT par machine">coût estimé</span>` : "")
          + (m.retiree ? ` <span class="rp-badge" style="background:#e5e7eb;color:#374151" title="Retirée par ${esc(m.retiree.par || "")} le ${frappe.datetime.str_to_user(m.retiree.le)}">Retirée · ${esc(m.retiree.remarque || "")}</span>` : "");
        const pct = Math.round(flt(m.part_delai) * 100);
        const couleur = pct >= 100 ? "#1e7e34" : pct > 0 ? "#b45309" : "#b02a37";
        const delai = m.jours === null || m.jours === undefined ? '<span class="rp-muted">sans commande</span>'
          : m.sans_degression ? `${m.jours} j <span class="rp-muted" title="La baisse selon le délai ne compte qu’à partir des livraisons du ${frappe.datetime.str_to_user((det.construction || d.construction || {}).degression_depuis)}">→ 100 % (délai non appliqué)</span>`
          : `${m.jours} j <b style="color:${couleur}">→ ${pct} %</b>`;
        const bouton = !direction ? "" : m.retiree
          ? `<td><button type="button" class="btn btn-xs btn-default rp-machine-remettre" data-bl="${esc(m.bl)}" data-item="${esc(m.item_code)}" title="Elle compte de nouveau dans la prime">↺ Remettre</button></td>`
          : `<td><button type="button" class="btn btn-xs btn-default rp-machine-retirer" data-bl="${esc(m.bl)}" data-item="${esc(m.item_code)}" title="Ne pas compter cette machine dans la prime de construction">✕ Retirer</button></td>`;
        h += `<tr data-trim="m${q}"${m.retiree ? ' style="opacity:.55;text-decoration:line-through"' : ""}><td><a href="/app/delivery-note/${encodeURIComponent(m.bl)}" target="_blank">${esc(m.bl)}</a></td>
          <td>${m.commande ? `<a href="/app/sales-order/${encodeURIComponent(m.commande)}" target="_blank">${frappe.datetime.str_to_user(m.date_commande)}</a>` : "—"}</td>
          <td>${frappe.datetime.str_to_user(m.date)}</td>
          <td><a href="/app/customer/${encodeURIComponent(m.client)}" target="_blank">${esc(m.client_nom || m.client)}</a></td>
          <td>${esc(m.item_code)} <span class="rp-muted">${esc((m.item_name || "").slice(0, 50))}</span>${marque}</td>
          <td class="num">${flt(m.qty, 2)}</td><td class="num" title="${m.cout_source === "reel" ? "Dernière entrée en stock (achat ou fabrication) avant la livraison" : ""}">${this._fmt(m.cout)}</td><td class="num">${delai}</td>
          <td class="num">${this._fmt(m.part)}</td><td class="num"><b>${this._fmt(m.prime)}</b></td>${bouton}</tr>`;
      });
    });
    h += "</tbody></table>";
    this.$root.find("#rp-machines").html(h);
    this._bind_courbes();
  }

  // Une petite courbe en escalier par famille de machines (mêmes échelles pour les comparer) : la part de la prime
  // selon le nombre de jours entre la commande et la livraison. Les familles aux mêmes délais partagent une courbe.
  _courbes_delais(familles, degression_depuis) {
    const esc = frappe.utils.escape_html;
    const groupes = [];
    (familles || []).forEach((f) => {
      const cle = (f.delais || []).map((x) => cint(x)).join("/") + (f.transformee ? "/t" : "");
      const g = groupes.find((x) => x.cle === cle);
      const nom = esc(f.nom) + (f.transformee ? " <span class=\"rp-muted\">(si transformée)</span>" : "");
      if (g) g.noms.push(nom); else groupes.push({ cle, noms: [nom], delais: (f.delais || []).map((x) => cint(x)) });
    });
    if (!groupes.length) return "";
    const PARTS = [100, 50, 20];
    const paliers = (delais) => delais.map((j, i) => [j, PARTS[i]]).filter(([j]) => j > 0);
    const part_au = (delais, jour) => { const p = paliers(delais); if (!p.length) return 100; const t = p.find(([j]) => jour <= j); return t ? t[1] : 0; };
    const x_max = Math.max(10, ...groupes.map((g) => Math.max(0, ...g.delais) + 3));
    const W = 300, H = 150, ml = 38, mr = 10, mt = 12, mb = 26;
    const X = (j) => ml + (j / x_max) * (W - ml - mr), Y = (v) => mt + (1 - v / 100) * (H - mt - mb);
    this._courbes = { x_max, W, H, ml, mr, mt, mb, groupes: groupes.map((g) => g.delais), part_au };
    const aujourdhui = frappe.datetime.get_today();
    const titre = !degression_depuis
      ? "<b>Délais de la prime de construction</b> : part de la prime selon le nombre de jours entre la commande et la livraison."
      : degression_depuis > aujourdhui
        ? `<b>Délais appliqués à partir du ${frappe.datetime.str_to_user(degression_depuis)}</b> : part de la prime selon le nombre de jours entre la commande et la livraison. Livraisons d’avant : prime entière, quel que soit le délai.`
        : `<b>Délais appliqués depuis le ${frappe.datetime.str_to_user(degression_depuis)}</b> : part de la prime selon le nombre de jours entre la commande et la livraison.`;
    const svg = (g, i) => {
      const p = paliers(g.delais);
      let d = `M${X(0)},${Y(p.length ? p[0][1] : 100)}`;
      p.forEach(([j], k) => { d += ` H${X(j + 0.5)} V${Y(k + 1 < p.length ? p[k + 1][1] : 0)}`; });
      d += ` H${X(x_max)}`;
      const grille = [0, 20, 50, 100].map((v) => `<line class="rp-courbe-grille" x1="${ml}" x2="${W - mr}" y1="${Y(v)}" y2="${Y(v)}"/>
        <text class="rp-courbe-axe" x="${ml - 6}" y="${Y(v) + 3.5}" text-anchor="end">${v ? v + " %" : "0"}</text>`).join("");
      // Un repère trop près du précédent est omis (la règle sous la courbe et le survol donnent chaque valeur).
      let dernier = -Infinity;
      const ticks = [0, ...p.map(([j]) => j)].filter((j) => (X(j) - dernier >= 20 ? ((dernier = X(j)), true) : false))
        .map((j) => `<text class="rp-courbe-axe" x="${X(j)}" y="${H - 8}" text-anchor="middle">${j} j</text>`).join("");
      return `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" data-courbe="${i}"
          aria-label="Part de la prime selon le délai : ${p.map(([j, v]) => `${v} % jusqu’à ${j} jours`).join(", ") || "100 % quel que soit le délai"}${p.length ? ", rien après" : ""}">
        ${grille}${ticks}
        <path class="rp-courbe-anneau" d="${d}"/><path class="rp-courbe-ligne" d="${d}"/>
        <line class="rp-courbe-repere" x1="0" x2="0" y1="${mt}" y2="${H - mb}" style="display:none"/>
        <circle class="rp-courbe-point" r="4.5" cx="0" cy="0" style="display:none"/>
        <rect class="rp-courbe-zone" x="${ml}" y="${mt}" width="${W - ml - mr}" height="${H - mt - mb}"/>
      </svg>`;
    };
    return `<div class="rp-courbes"><div class="rp-courbes-titre">${titre}</div><div class="rp-courbes-grille">`
      + groupes.map((g, i) => `<div class="rp-courbe"><div class="rp-courbe-nom">${g.noms.join(" · ")}</div>${svg(g, i)}
          <div class="rp-courbe-bulle" style="display:none"></div>
          <div class="rp-courbe-regle">${this._delais_txt(g.delais).replace(/^ \(|\)$/g, "") || "100 % quel que soit le délai"}</div></div>`).join("")
      + "</div></div>";
  }

  // Survol d'une courbe : le jour sous la souris et la part de prime qu'il donne.
  _bind_courbes() {
    const k = this._courbes;
    if (!k) return;
    this.$root.find(".rp-courbe svg").each((_, el) => {
      const $svg = $(el), i = cint($svg.data("courbe")), $bulle = $svg.siblings(".rp-courbe-bulle");
      const X = (j) => k.ml + (j / k.x_max) * (k.W - k.ml - k.mr), Y = (v) => k.mt + (1 - v / 100) * (k.H - k.mt - k.mb);
      $svg.find(".rp-courbe-zone").on("mousemove", (e) => {
        const r = el.getBoundingClientRect();
        const x = ((e.clientX - r.left) / r.width) * k.W;
        const jour = Math.max(0, Math.min(k.x_max, Math.round(((x - k.ml) / (k.W - k.ml - k.mr)) * k.x_max)));
        const v = k.part_au(k.groupes[i], jour);
        $svg.find(".rp-courbe-repere").attr({ x1: X(jour), x2: X(jour) }).show();
        $svg.find(".rp-courbe-point").attr({ cx: X(jour), cy: Y(v) }).show();
        $bulle.html(`<b>${jour} jour${jour > 1 ? "s" : ""}</b> de délai → <b>${v} %</b> de la prime`)
          .css({ left: `${Math.max(36, Math.min(64, (X(jour) / k.W) * 100))}%` }).show();
      }).on("mouseleave", () => { $svg.find(".rp-courbe-repere, .rp-courbe-point").hide(); $bulle.hide(); });
    });
  }

  // ── Prime d'intervention (08/12/2026) : un bloc par mois, le mois en cours d'abord — interventions, jours, cadence,
  // retours, attente de paiement, avis clients et le total. Lisible sur un téléphone (« Ma prime » du technicien).
  _render_interventions(det, d) {
    const $card = this.$root.find("#rp-card-interventions");
    if (!$card.length) return;                               // ancien gabarit encore en cache : pas de carte
    const mois = (det.interventions_mois || []).slice().reverse();
    if (!this._compte_mo(det.mode) || !mois.length) { $card.hide(); return; }
    $card.show();
    const esc = frappe.utils.escape_html, f = (v) => this._fmt(v);
    const t = ((d.regles || {}).techniciens) || {};
    const total = mois.reduce((a, m) => a + (m.total || 0), 0);
    this.$root.find("#rp-int-sub").text(`${mois.length} mois · ${f(total)} au total`);
    const regle = [`${flt(d.taux_mo * 100, 2)} % de la main-d’œuvre des interventions terminées`];
    if (t.depuis) {
      if (t.montant > 0) {
        const suivant = t.suivant == null ? t.montant : t.suivant;
        regle.push(suivant === t.montant ? `+ ${f(t.montant)} par client au-delà de ${t.seuil} dans la journée`
          : `+ ${f(t.montant)} pour le 1er client au-delà de ${t.seuil} dans la journée, puis + ${f(suivant)} par client en plus`);
      }
      if ((t.grille || []).length) regle.push(`× le coefficient des avis clients du mois (dès ${t.avis_min} réponses)`);
      if (t.jours_retour > 0) regle.push(`une réparation chez le même client dans les ${t.jours_retour} jours retire la prime de l’intervention`);
      regle.push("une intervention non payée attend son paiement");
      if (t.stock) regle.push("les écarts de stock du véhicule, au prix de vente et soldés par trimestre, s’ajoutent (surplus) ou se retirent (manque)");
    }
    this.$root.find("#rp-int-regle").html(esc(regle.join(" · ")) + (t.depuis ? ` <span class="rp-muted">(règles à partir du ${frappe.datetime.str_to_user(t.depuis)})</span>` : ""));
    const courant = frappe.datetime.get_today().slice(0, 7);
    const l = (cls, gauche, droite) => `<div class="rp-mois-l ${cls}"><span>${gauche}</span><span>${droite}</span></div>`;
    this.$root.find("#rp-interventions").html(mois.map((m) => {
      const a = m.avis;
      let h = `<div class="rp-mois${m.mois === courant ? " courant" : ""}">
        <div class="rp-mois-tete"><span>${esc(this._mois(m.mois))}</span><span class="rp-mois-total">${f(m.total)}</span></div>
        <div class="rp-mois-sous">${m.interventions} intervention${m.interventions > 1 ? "s" : ""}${m.jours_travailles ? ` · ${m.jours_travailles} jour${m.jours_travailles > 1 ? "s" : ""} · ${String(m.par_jour).replace(".", ",")} par jour` : ""}</div>`;
      h += l("", `Main-d’œuvre ${f(m.ht_mo)}`, f(m.prime_mo));
      if (m.au_dela) h += l("plus", `Au-delà de ${t.seuil} par jour : ${m.au_dela} client${m.au_dela > 1 ? "s" : ""}`, `+ ${f(m.bonus)}`);
      if (a) {
        const txt = `Avis : ${a.contents}/${a.reponses} contents (${String(a.pct).replace(".", ",")} %)`;
        h += a.coefficient == null ? l("", `${esc(txt)} — trop peu de réponses`, "× 1")
          : l(m.ajustement < 0 ? "moins" : m.ajustement > 0 ? "plus" : "", `${esc(txt)} × ${String(a.coefficient).replace(".", ",")}`,
              `${m.ajustement < 0 ? "−" : "+"} ${f(Math.abs(m.ajustement))}`);
      }
      if (m.retours) h += l("moins", `Retour chez le client : ${m.retours} (prime retirée)`, `− ${f(m.retire)}`);
      if (m.attente_n) h += l("attente", `En attente du paiement : ${m.attente_n}`, f(m.attente));
      const s = m.stock;
      if (s) {
        // 📦 08/12/2026 : le solde du trimestre (surplus − manque, prix de vente), dans le dernier mois du trimestre
        const trimestre = `${this._mois(s.debut.slice(0, 7)).split(" ")[0]}–${this._mois(s.fin_mois)}`;
        const nb = (s.verifications || []).length;
        h += l(s.net < 0 ? "moins" : s.net > 0 ? "plus" : "",
          `📦 Stock du véhicule, ${esc(trimestre)}${s.en_cours ? " (en cours)" : ""} : surplus ${f(s.surplus)}, manque ${f(s.manque)} · ${nb} vérification${nb > 1 ? "s" : ""}`,
          `${s.net < 0 ? "−" : "+"} ${f(Math.abs(s.net))}`);
      }
      return h + "</div>";
    }).join(""));
  }

  // ── Stock & achats (08/12/2026, Hedi) : un bloc par trimestre, le plus récent d'abord, avec ses conditions ✅ / ❌ ;
  // les conteneurs reçus ; le mouvement géré (Hall + Aramex), base de sa prime de fin d'année. Lisible sur un téléphone.
  _render_stock_achats(det, d) {
    const $card = this.$root.find("#rp-card-stock-achats");
    if (!$card.length) return;                               // ancien gabarit encore en cache : pas de carte
    const sa = det.stock_achats;
    if (!sa) { $card.hide(); return; }
    $card.show();
    const esc = frappe.utils.escape_html, f = (v) => this._fmt(v), jour = (v) => frappe.datetime.str_to_user(v);
    const r = sa.regles || {}, delais = r.delais_conteneur || [];
    const taches = det.taches || [];
    const blocs = taches.filter((t) => t.type === "bloc_stock" || t.type === "bloc_achats");
    const conteneurs = taches.filter((t) => t.type === "conteneur");
    const total = taches.reduce((a, t) => a + (t.trimestre && (t.type === "bloc_stock" || t.type === "bloc_achats" || t.type === "conteneur") ? flt(t.prime) : 0), 0);
    this.$root.find("#rp-sa-sub").text(`${f(total)} sur l’année · avant coefficient`);
    const regle = [`bloc stock ${f(r.bloc_stock)} par mois`, `bloc achats locaux ${f(r.bloc_achats)} par mois`,
      "chaque condition tenue sur le trimestre vaut un tiers de son bloc",
      `conteneur ${f(r.conteneur_montant)} s’il est compté et rangé en ${delais[0]} jours, 50 % jusqu’à ${delais[1]} jours, 20 % jusqu’à ${delais[2]} jours, ensuite rien`,
      "pas de retenue"];
    this.$root.find("#rp-sa-regle").html(esc(regle.join(" · ")) + (r.depuis
      ? ` <span class="rp-muted">(blocs à partir du ${jour(r.depuis)})</span>`
      : ' <span class="rp-muted">(pas de date de départ dans les réglages : aucun bloc compté)</span>'));
    const l = (cls, gauche, droite) => `<div class="rp-mois-l ${cls}"><span>${gauche}</span><span>${droite}</span></div>`;
    const noms = { bloc_stock: "Stock", bloc_achats: "Achats locaux" };
    // Pour une condition manquée : ce qu'il faut regarder.
    const pourquoi = (c) => {
      const x = c.detail || {};
      if (c.cle === "verifications") return (x.non_faites || []).slice(0, 6).map((v) => `${jour(v.date)} (${esc(v.statut)})`).join(", ");
      if (c.cle === "ruptures") return (x.pires || []).slice(0, 6).map((a) => `${esc(a.item_name || a.item_code)} (${a.jours} j)`).join(", ");
      if (c.cle === "saisies") return (x.en_retard || []).slice(0, 6).map((e) => `${esc(e.name)} (${e.fichiers ? `${e.jours} j` : "sans pièce"})`).join(", ");
      if (c.cle === "prix") return ((x.hausses || []).filter((y) => !y.explique)).slice(0, 6).map((y) => `${esc(y.item_name || y.item_code)} +${String(y.hausse).replace(".", ",")} % (${esc(y.facture)})`).join(", ");
      return "";
    };
    const par_q = {};
    blocs.forEach((b) => { (par_q[b.trimestre] = par_q[b.trimestre] || []).push(b); });
    let h = "";
    Object.keys(par_q).sort().reverse().forEach((q) => {
      const bs = par_q[q], trim = det.trimestres.find((x) => x.code === q);
      const en_cours = bs.some((b) => b.en_cours);
      h += `<div class="rp-mois${en_cours ? " courant" : ""}">
        <div class="rp-mois-tete"><span>${esc(trim ? trim.libelle : q)}</span><span class="rp-mois-total">${f(bs.reduce((a, b) => a + flt(b.prime), 0))}</span></div>
        <div class="rp-mois-sous">${bs.map((b) => `${noms[b.type]} ${b.conditions.filter((c) => c.ok).length}/${b.conditions.length}`).join(" · ")}${en_cours ? " · à ce jour, arrêté à la fin du trimestre" : ""}</div>`;
      bs.forEach((b) => {
        h += l("", `<b>${noms[b.type]}</b>`, `<b>${f(b.prime)}</b> <span class="rp-muted">/ ${f(b.plein)}</span>`);
        b.conditions.forEach((c) => {
          const p = c.ok ? "" : pourquoi(c);
          h += l(c.ok ? "plus" : "moins", `${c.ok ? "✅" : "❌"} ${esc(c.libelle)}<br><span class="rp-muted">${esc(c.mesure)}${p ? ` — ${p}` : ""}</span>`, "");
        });
      });
      h += "</div>";
    });
    if (!blocs.length) {
      h += `<div class="rp-mois"><div class="rp-mois-sous">${r.depuis && d.periode.fin < r.depuis
        ? `Les blocs commencent le ${jour(r.depuis)} : rien à compter avant.` : "Aucun trimestre compté sur la période."}</div></div>`;
    }
    // Conteneurs : payés au trimestre où tout est rangé ; pas encore rangé = rien de payé.
    const p_cont = conteneurs.reduce((a, c) => a + (c.trimestre ? flt(c.prime) : 0), 0);
    h += `<div class="rp-mois"><div class="rp-mois-tete"><span>🚢 Conteneurs</span><span class="rp-mois-total">${f(p_cont)}</span></div>`;
    if (!conteneurs.length) h += `<div class="rp-mois-sous">Aucun conteneur pour ${d.annee} (lancés depuis Stock › Vérif. › 🚢).</div>`;
    conteneurs.forEach((c) => {
      const pct = Math.round(flt(c.part_delai) * 100);
      h += c.termine
        ? l(pct >= 100 ? "plus" : pct > 0 ? "attente" : "moins", `Entré le ${jour(c.arrivee)}, rangé le ${jour(c.range_le)} : ${c.jours} j → ${pct} %${c.facture ? ` <span class="rp-muted">${esc(c.facture)}</span>` : ""}`, f(c.prime))
        : c.a_valider
          ? l("attente", `Entré le ${jour(c.arrivee)}, terminé le ${jour(c.range_le)} : ${c.jours} j → ${pct} % — à valider par la direction`, f(0))
          : l("attente", `Entré le ${jour(c.arrivee)} — pas encore rangé (${c.jours} j : ${pct} % s’il finit aujourd’hui)`, f(0));
    });
    h += "</div>";
    // Mouvement géré de l'année, mois par mois.
    const mv = sa.mouvement || {};
    const a = det.annuelle;
    h += `<div class="rp-mois"><div class="rp-mois-tete"><span>🏬 Mouvement géré ${d.annee}</span><span class="rp-mois-total">${f(mv.total)}</span></div>
      <div class="rp-mois-sous">ventes HT${(mv.regles || {}).hall ? " sorties du Hall" : ""}${(mv.regles || {}).hall && (mv.regles || {}).aramex ? " et" : ""}${(mv.regles || {}).aramex ? " des commandes Aramex" : ""}, retours en moins, hors main-d’œuvre et livraison</div>`;
    h += l("", `Hall · ${mv.bl_hall || 0} bon${mv.bl_hall > 1 ? "s" : ""} de livraison`, f(mv.hall));
    h += l("", `Aramex · ${mv.bl_aramex || 0} bon${mv.bl_aramex > 1 ? "s" : ""} de livraison`, f(mv.aramex));
    (mv.mois || []).slice().reverse().forEach((m) => {
      h += l("", `<span class="rp-muted">${esc(this._mois(m.mois))}</span>`, `<span class="rp-muted">${f(m.total)}</span>`);
    });
    h += a ? l("plus", `Prime de fin d’année${a.bareme ? ` (barème « ${esc(a.bareme)} »)` : ""}`, f(a.montant))
      : l("attente", "Aucun barème de fin d’année affecté pour cette année (Réglages, « Prime annuelle par tranches »)", "");
    h += "</div>";
    this.$root.find("#rp-stock-achats").html(h);
  }

  _render_taches(det, d) {
    const $card = this.$root.find("#rp-card-taches");
    // Les lignes de cadence et d'avis vivent dans la carte « Interventions », les blocs « Stock & achats » dans la leur :
    // ici, les commandes.
    const taches = (det.taches || []).filter((t) => !t.type || t.type === "intervention");
    if (!this._compte_mo(det.mode) && !taches.length) { $card.hide(); return; }
    $card.show();
    this.$root.find("#rp-taches-sub").text(`${taches.length} commande${taches.length > 1 ? "s" : ""} · ${flt(d.taux_mo * 100, 2)} % du HT de main-d'œuvre`);
    if (!taches.length) {
      this.$root.find("#rp-taches").html('<div class="rp-empty">Aucune tâche terminée sur la période.</div>');
      return;
    }
    let h = `<table class="rp-tbl"><thead><tr><th>Commande</th><th>Date commande</th><th>1re tâche</th><th>Client</th><th>Types</th>
      <th class="num">Tâches</th><th class="num">HT main-d'œuvre</th><th class="num">Techniciens</th><th class="num">Part</th><th class="num">Prime</th></tr></thead><tbody>`;
    const groupes = {};
    taches.forEach((t) => { (groupes[t.trimestre || "hors"] = groupes[t.trimestre || "hors"] || []).push(t); });
    ["Q1", "Q2", "Q3", "Q4", "hors"].forEach((q) => {
      const ls = groupes[q];
      if (!ls) return;
      const trim = det.trimestres.find((x) => x.code === q);
      const lib = trim ? trim.libelle : `Hors ${d.annee} (non comptées)`;
      const tot = ls.reduce((a, t) => ({ mo: a.mo + t.ht_mo, part: a.part + t.part, p: a.p + t.prime }), { mo: 0, part: 0, p: 0 });
      h += `<tr class="rp-trim"><td colspan="6"><span class="rp-toggle" data-trimestre="t${q}">▾ ${lib}</span> <span class="rp-muted">· ${ls.length} commande${ls.length > 1 ? "s" : ""}</span></td>
        <td class="num">${this._fmt(tot.mo)}</td><td></td><td class="num">${this._fmt(tot.part)}</td><td class="num">${this._fmt(tot.p)}</td></tr>`;
      ls.forEach((t) => {
        h += `<tr data-trim="t${q}"><td><a href="/app/sales-order/${t.commande}" target="_blank">${t.commande}</a></td>
          <td>${frappe.datetime.str_to_user(t.date_commande)}</td><td>${frappe.datetime.str_to_user(t.date_tache)}</td>
          <td><a href="/app/customer/${encodeURIComponent(t.client)}" target="_blank">${frappe.utils.escape_html(t.client_nom || t.client)}</a>${this._note_tache(t, d)}</td>
          <td class="rp-muted">${frappe.utils.escape_html(t.types || "")}</td><td class="num">${t.nb_taches}</td>
          <td class="num">${this._fmt(t.ht_mo)}</td><td class="num">${t.nb_techniciens}${t.nb_techniciens > 1 ? ' <span class="rp-muted" title="Main-d\'œuvre partagée">÷</span>' : ""}</td>
          <td class="num">${this._fmt(t.part)}</td><td class="num"><b>${this._fmt(t.prime)}</b></td></tr>`;
      });
    });
    h += "</tbody></table>";
    this.$root.find("#rp-taches").html(h);
  }

  // Sous le client d'une intervention : retour chez le client (prime retirée, ou comptée quand même) ou attente du paiement.
  _note_tache(t, d) {
    const esc = frappe.utils.escape_html, direction = d.global && d.peut_modifier;
    if (t.retour) {
      const r = t.retour, quand = frappe.datetime.str_to_user(r.jour);
      if (t.retour_compte) {
        return `<div><span class="rp-badge partage">Retour le ${quand} — compté quand même</span>
          <span class="rp-muted">${esc(t.retour_compte.remarque || "")}</span>
          ${direction ? ` <a href="#" class="rp-retirer-compte" data-commande="${esc(t.commande)}">retirer la prime</a>` : ""}</div>`;
      }
      return `<div><span class="rp-badge retour">Retour : ${esc(r.type || "réparation")} le ${quand}${r.meme_commande ? " sur la même commande" : ""} → prime retirée (${this._fmt(t.prime_retiree)})</span>
        ${direction ? ` <a href="#" class="rp-compter-retour" data-commande="${esc(t.commande)}">compter quand même</a>` : ""}</div>`;
    }
    if (t.attente) return `<div><span class="rp-badge dette">En attente du paiement · ${this._fmt(t.dette)} dû</span></div>`;
    // 08/12/2026 : revenu réparer le travail d'un autre sous 30 jours — la prime de l'intervention est pour lui
    if (t.reprise) return `<div><span class="rp-badge partage">🔧 Réparé le ${frappe.datetime.str_to_user(t.reprise.jour)} après ${esc((t.reprise.de || []).join(", "))} : prime pour lui</span></div>`;
    if (t.equipe && t.equipe.length > 1) return `<div class="rp-muted">🤝 ${esc(t.equipe.join(", "))}</div>`;
    return "";
  }

  _dialog_versement(pre) {
    const det = this._data.detail;
    const trims = det.trimestres.filter((t) => t.ouvert);
    const defaut = trims.length ? trims[trims.length - 1].code : "Q1";
    const dlg = new frappe.ui.Dialog({
      title: `Versement de prime — ${det.employee_name}`,
      fields: [
        { fieldname: "trimestre", fieldtype: "Select", label: "Trimestre", reqd: 1,
          options: det.trimestres.map((t) => ({ value: t.code, label: `${t.libelle} (reste ${this._fmt(t.reste)})` }))
            .concat(det.annuelle ? [{ value: "Annuelle", label: `Prime de fin d’année (reste ${this._fmt(det.annuelle.reste)})` }] : []),
          default: pre.trimestre || defaut },
        { fieldname: "date_versement", fieldtype: "Date", label: "Date du versement", reqd: 1,
          default: pre.date_versement || frappe.datetime.get_today() },
        { fieldname: "montant", fieldtype: "Currency", label: "Montant versé", reqd: 1, default: pre.montant || 0,
          description: pre.journal_entry
            ? `Écriture de ${this._fmt(pre.total_ecriture)}${flt(pre.deja_rattache) ? `, déjà rattaché ${this._fmt(pre.deja_rattache)}` : ""}. `
              + `Ne saisir que la part qui revient à ${frappe.utils.escape_html(det.employee_name)} ; le reste de l'écriture restera proposé.`
            : "Une prime payée en plusieurs fois = un versement par tranche, sur le même trimestre." },
        { fieldname: "journal_entry", fieldtype: "Link", label: "Écriture de caisse (facultatif)", options: "Journal Entry",
          default: pre.journal_entry || "" },
        { fieldname: "remarque", fieldtype: "Small Text", label: "Remarque", default: pre.remarque || "" },
        { fieldname: "ecriture_soldee", fieldtype: "Check", depends_on: "journal_entry",
          label: "Le reste de l'écriture est une autre prime (ne plus la proposer)",
          description: "À cocher quand l'écriture de caisse contient d'autres primes que celle des ventes : seule la part saisie est déduite." },
      ],
      primary_action_label: "Enregistrer",
      primary_action: async (values) => {
        await frappe.call({
          method: "customization_app.rapport_prime.enregistrer_versement",
          args: { employee: det.employee, annee: this._data.annee, ...values },
        });
        dlg.hide();
        frappe.show_alert({ message: "Versement enregistré", indicator: "green" });
        this._fetch();
      },
    });
    dlg.show();
  }

  _supprimer(name) {
    frappe.confirm(`Supprimer le versement ${name} ?`, async () => {
      await frappe.call({ method: "customization_app.rapport_prime.supprimer_versement", args: { name } });
      frappe.show_alert({ message: "Versement supprimé", indicator: "orange" });
      this._fetch();
    });
  }
}

window.RapportPrime = RapportPrime;
