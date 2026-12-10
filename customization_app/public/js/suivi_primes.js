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
    this._request = 0;
    this._simu_request = 0;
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
    this.$root.on("click", ".rp-volet-direction", (e) => {
      if (!this._data?.global) return;
      const $bouton = $(e.currentTarget);
      const ouvrir = $bouton.attr("aria-expanded") !== "true";
      $bouton.attr("aria-expanded", String(ouvrir));
      this.$root.find("#" + $bouton.attr("aria-controls")).toggle(ouvrir);
    });

    const $onglets = this.$root.find("#rp-onglets-metier");
    $onglets.on("click", "[data-metier]", (e) => {
      this._onglet_metier = e.currentTarget.dataset.metier;
      this._afficher_onglets_metier(this._data.detail);
    });
    $onglets.on("keydown", "[data-metier]", (e) => {
      const $boutons = $onglets.find("[data-metier]");
      const suivant = { Home: 0, End: 1, ArrowLeft: 1 - $boutons.index(e.currentTarget), ArrowRight: 1 - $boutons.index(e.currentTarget) }[e.key];
      if (suivant === undefined) return;
      e.preventDefault();
      $boutons.eq(suivant).trigger("click").trigger("focus");
    });
    this.$root.find("#rp-annee").on("change", (e) => { this.annee = e.target.value; this._fetch(); });
    this.$root.find("#rp-employe").on("change", (e) => { this.employee = e.target.value; this._fetch(); });
    this.$root.find("[data-action='refresh']").on("click", () => this._fetch());
    this.$root.on("click", "[data-action='retry']", () => this._fetch());
    this.$root.on("click", ".rp-verifier-periode", (e) => this._dialog_validation($(e.currentTarget).data("periode")));
    this.$root.on("click", ".rp-reouvrir-periode", (e) => this._dialog_reouverture($(e.currentTarget).data("name")));
    this.$root.on("click", ".rp-decider-perte", (e) => {
      e.preventDefault();
      this._dialog_decision_perte($(e.currentTarget).attr("data-commande"));
    });
    this.$root.on("click", ".rp-detail-prime", (e) => {
      e.preventDefault();
      this._dialog_prime_commande($(e.currentTarget).attr("data-commande"));
    });
    this.$root.find("[data-action='print']").on("click", () => window.print());
    this.$root.find("[data-action='evaluer']").on("click", () => this._evaluer_employe());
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
      try { if (await this._simuler()) $b.hide(); } finally { $b.prop("disabled", false); }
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
    const request = ++this._request;
    ++this._simu_request;
    this._data = null;
    this.$root.attr("aria-busy", "true");
    this.$root.find("#rp-main").show();
    this.$root.find("#rp-denied, #rp-detail, #rp-carte-synthese").hide();
    this.$root.find("#rp-regle").empty();
    this.$root.find("[data-action='print']").prop("disabled", true);
    this.$root.find("#rp-statut").attr("role", "status").text("Calcul en cours…").show();
    try {
      const r = await frappe.call({
        method: "customization_app.rapport_prime.get_data",
        args: { annee: this.annee, employee: this.employee || null },
        freeze: false,
      });
      if (request !== this._request) return;
      if (!r.message || !Array.isArray(r.message.employes)) throw new Error("Réponse incomplète");
      this._data = r.message;
      this._render();
      this.$root.find("#rp-statut").hide().empty();
      this.$root.find("[data-action='print']").prop("disabled", false);
    } catch (err) {
      if (request !== this._request) return;
      this._data = null;
      this.$root.find("#rp-detail, #rp-carte-synthese").hide();
      if (this._erreur_acces(err)) {
        this.$root.find("#rp-main").hide();
        this.$root.find("#rp-denied").show();
        this.$root.find("#rp-statut").hide().empty();
      } else {
        this.$root.find("#rp-statut").attr("role", "alert").html('Chargement impossible. Vérifiez votre connexion, puis réessayez. Aucun montant ne peut être confirmé. <button class="btn btn-default btn-sm" data-action="retry">Réessayer</button>').show();
      }
    } finally {
      if (request === this._request) this.$root.attr("aria-busy", "false");
    }
  }

  _erreur_acces(err) {
    return !!err && (err.exc_type === "PermissionError" || (err.responseJSON || {}).exc_type === "PermissionError" || err.status === 403);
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

  _montant_connu(v) {
    return v === null || v === undefined ? "À vérifier" : this._fmt(v);
  }

  _droits_inconnus(s, periode) {
    if (!s.droits_non_configures) return false;
    return periode ? !periode.validation : (s.trimestres || []).some((t) => t.ouvert && !t.validation);
  }

  _indet(solde = false) {
    return `<span class="rp-indet">${solde ? "Indéterminé" : "Droits à confirmer"}</span>`;
  }

  _controle(controle) {
    if (!controle) return "";
    return `<div class="rp-controle"><div>Prime en attente : <b>${this._montant_connu(controle.prime_attente)}</b></div>`
      + (Number(controle.nb_a_verifier) > 0 ? `<div class="rp-a-verifier"><b>À vérifier : ${cint(controle.nb_a_verifier)} ligne(s)</b> · prime estimée ${this._montant_connu(controle.prime_a_verifier)}. La validation attend ce contrôle.</div>` : "") + `</div>`;
  }

  _validation_bloc(periode, valeur, d) {
    if (valeur.ouvert === false && !valeur.validation) return '<div class="rp-validation">Période à venir</div>';
    const v = valeur.validation, esc = frappe.utils.escape_html;
    const direction = !!(d.detail && d.detail.peut_valider);
    let h = v ? `<div class="rp-validation"><span class="rp-badge paye">Montant validé et figé</span><div>Le ${esc(v.date || "date à vérifier")}${v.par ? ` · ${esc(v.par)}` : ""}</div>`
      + (d.detail && d.detail.droits_non_configures ? '<div>Calcul actuel et écart indéterminés : droits à confirmer.</div>' : `<div>Calcul actuel : ${this._montant_connu(v.calcul_actuel)} · écart : ${this._montant_connu(v.ecart)}</div>`)
      + `<div>Les détails ci-dessous décrivent le calcul actuel ; ils ne justifient pas le montant figé. Les versements enregistrés restent actualisés.</div>`
      + (d.global && v.name ? `<a href="/app/arrete-prime/${encodeURIComponent(v.name)}" target="_blank" rel="noopener">Consulter la validation</a>` : "")
      + (direction && v.name ? `<br><button type="button" class="btn btn-default btn-xs rp-reouvrir-periode" data-name="${esc(v.name)}">Rouvrir le calcul</button>` : "") + `</div>`
      : `<div class="rp-validation"><span class="rp-badge">${d.detail && d.detail.droits_non_configures ? "Droits à confirmer" : "Calculée · non validée"}</span>`
        + (direction ? `<br><button type="button" class="btn btn-default btn-xs rp-verifier-periode" data-periode="${esc(periode)}">Vérifier et valider</button>` : "") + `</div>`;
    return h;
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
    this.$root.find("#rp-champ-employe, #rp-carte-synthese, [data-action='config'], [data-action='evaluer']").toggle(!!d.global);

    this._render_regles(d);

    if (d.global) this._render_synthese();
    if (d.detail) {
      this.$root.find("#rp-detail").show();
      this._render_detail();
    } else {
      this.$root.find("#rp-detail").hide();
    }
  }

  _libelle_profil(employe, d) {
    const mode = employe.mode || "Ventes";
    if (mode === "Exclu" || mode === "Construction seule") return mode;
    const construction = employe.construction || d.construction;
    if (!construction || !construction.depuis || construction.depuis > d.periode.fin) return mode;
    const part = employe.construction || (construction.parts || []).find(p => p.employee === employe.employee);
    if (!part) return mode;
    return mode + (part.renfort ? " + Renfort construction" : " + Construction de machines");
  }

  _render_regles(d) {
    const $zone = this.$root.find("#rp-regle");
    if (!d.detail) {
      $zone.text(d.global ? "Sélectionnez un employé pour voir ses taux et ses conditions de prime." : "");
      return;
    }
    const esc = frappe.utils.escape_html;
    const regles = d.detail.resume_regles || [];
    const titre = d.global ? `Règles de prime de ${esc(d.detail.employee_name)}` : "Mes règles de prime";
    const lignes = regles.map(r => `<li><strong>${esc(r.titre)}</strong><span>${esc(r.texte)}</span></li>`).join("");
    const conditions = regles.filter(r => r.conditions.length).map(r =>
      `<strong>${esc(r.titre)}</strong><ul>${r.conditions.map(t => `<li>${esc(t)}</li>`).join("")}</ul>`
    ).join("");
    $zone.html(`<h3>${titre} · ${esc(String(d.annee))}</h3>`
      + (lignes ? `<ul class="rp-regles-liste">${lignes}</ul>` : "Aucune règle de prime applicable sur cette période.")
      + (conditions ? `<details class="rp-regles-detail"><summary>Voir les conditions de calcul</summary>${conditions}</details>` : ""));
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
    for (let i = 0; i <= trims.length + (fin_annee ? 1 : 0); i++) h += '<th class="num first">Montant retenu</th><th class="num" title="Versements enregistrés, avec ou sans écriture liée">Versements</th><th class="num">Solde</th>';
    h += "</tr></thead><tbody>";
    const tot = { t: trims.map(() => ({ c: 0, v: 0, r: 0, inconnu: false })), c: 0, v: 0, r: 0, ac: 0, av: 0, ar: 0, inconnu: false, annuel_inconnu: false };
    d.synthese.forEach((s) => {
      const actif = s.employee === this.employee ? " actif" : "";
      h += `<tr class="rp-emp${actif}" data-employee="${s.employee}"><td><b>${frappe.utils.escape_html(s.employee_name)}</b>
        <div class="rp-muted" style="font-size:10.5px">${frappe.utils.escape_html(this._libelle_profil(s, d))}</div></td>`;
      s.trimestres.filter((t) => t.ouvert).forEach((t, i) => {
        const inconnu = this._droits_inconnus(s, t);
        const coef = flt(t.coefficient, 2) !== 100 ? ` <span class="rp-muted" title="brut ${this._fmt(t.brut)}">×${flt(t.coefficient, 2)} %</span>` : "";
        h += `<td class="num first">${inconnu ? this._indet() : `${this._fmt(t.calcule)}${coef}<div class="rp-muted">${t.validation ? "Validé et figé" : "Calculé"}</div>${flt(t.deduction_pertes) ? `<div class="rp-muted">${t.deduction_pertes < 0 ? "Ajouts décidés" : "Déductions décidées"} : ${this._ajustement_perte(t.deduction_pertes)}</div>` : ""}${this._controle(t.controle)}`}</td><td class="num">${this._fmt(t.verse)}</td><td class="num">${inconnu ? this._indet(true) : this._reste(t.reste)}</td>`;
        tot.t[i].c += t.calcule; tot.t[i].v += t.verse; tot.t[i].r += t.reste;
        tot.t[i].inconnu ||= inconnu;
      });
      const inconnu = this._droits_inconnus(s);
      tot.inconnu ||= inconnu;
      h += `<td class="num first">${inconnu ? this._indet() : this._fmt(s.total_calcule)}</td><td class="num">${this._fmt(s.total_verse)}</td><td class="num">${inconnu ? this._indet(true) : this._reste(s.reste)}</td>`;
      if (fin_annee) {
        const annuel_inconnu = !!s.droits_non_configures && !(s.annuelle || {}).validation;
        tot.annuel_inconnu ||= annuel_inconnu;
        h += annuel_inconnu
          ? `<td class="num first">${this._indet()}</td><td class="num">${this._fmt(s.annuelle_verse)}</td><td class="num">${this._indet(true)}</td>`
          : s.annuelle
          ? `<td class="num first" title="${s.annuelle.ecarts_stock?.attente || ((s.annuelle.echeancier || []).length > 1 ? `Versements prévus sur ${s.annuelle.echeancier.length} mois` : "Versement prévu en une fois, en janvier")}">${this._fmt(s.total_annuelle)}<div class="rp-muted">${s.annuelle.validation ? "Validé et figé" : s.annuelle.ecarts_stock?.attente ? "Part stock en attente" : "Calculé"}</div></td><td class="num">${this._fmt(s.annuelle_verse)}</td><td class="num">${this._reste(s.annuelle_reste)}</td>`
          : '<td class="num first rp-muted">—</td><td class="num rp-muted">—</td><td class="num rp-muted">—</td>';
        tot.ac += flt(s.total_annuelle); tot.av += flt(s.annuelle_verse); tot.ar += flt(s.annuelle_reste);
      }
      h += "</tr>";
      tot.c += s.total_calcule; tot.v += s.total_verse; tot.r += s.reste;
    });
    h += `<tr class="rp-total"><td>Total${tot.inconnu || tot.annuel_inconnu ? '<div class="rp-indet">Droits à confirmer</div>' : ""}</td>`;
    tot.t.forEach((t) => { h += `<td class="num first">${t.inconnu ? this._indet() : this._fmt(t.c)}</td><td class="num">${this._fmt(t.v)}</td><td class="num">${t.inconnu ? this._indet(true) : this._reste(t.r)}</td>`; });
    h += `<td class="num first">${tot.inconnu ? this._indet() : this._fmt(tot.c)}</td><td class="num">${this._fmt(tot.v)}</td><td class="num">${tot.inconnu ? this._indet(true) : this._reste(tot.r)}</td>`;
    if (fin_annee) h += `<td class="num first">${tot.annuel_inconnu ? this._indet() : this._fmt(tot.ac)}</td><td class="num">${this._fmt(tot.av)}</td><td class="num">${tot.annuel_inconnu ? this._indet(true) : this._reste(tot.ar)}</td>`;
    h += "</tr>";
    h += "</tbody></table>";
    this.$root.find("#rp-synthese").html(h);
  }

  _render_detail() {
    const d = this._data, det = d.detail;
    this.$root.find("#rp-det-nom").html(
      `${frappe.utils.escape_html(det.employee_name)} <span class="rp-sub">${det.employee} · ${d.annee} · <span class="rp-badge">${frappe.utils.escape_html(this._libelle_profil(det, d))}</span></span>
       <button class="btn btn-default btn-xs" data-action="pdf" style="margin-left:auto" title="PDF de cet employé : trimestres, versements, commandes">📄 PDF</button>`);
    this.$root.find("[data-action='pdf']").on("click", () => {
      const params = new URLSearchParams({ annee: d.annee, employee: det.employee });
      window.open(`/api/method/customization_app.rapport_prime.telecharger_pdf?${params}`);
    });

    // KPI par trimestre + total
    let k = det.droits_non_configures ? '<div class="rp-politique" style="grid-column:1/-1"><b>Droits à confirmer</b> : des versements historiques existent, mais les droits de calcul ne sont pas configurés. Le montant de prime et le solde restent indéterminés en dehors des périodes déjà validées. Un versement historique ne prouve pas un trop-perçu.</div>' : "";
    let cumul_inconnu = false;
    det.trimestres.forEach((t) => {
      const inconnu = this._droits_inconnus(det, t);
      if (t.ouvert && inconnu) cumul_inconnu = true;
      k += `<div class="rp-kpi${t.ouvert ? "" : " ferme"}">
        <div class="k-lbl">${t.libelle}${t.ouvert ? "" : " · à venir"}</div>
        <div class="k-val">${inconnu ? this._indet() : this._fmt(t.calcule)}</div>
        ${this._validation_bloc(t.code, t, d)}
        ${inconnu ? "" : this._controle(t.controle) + this._coef_line(det, t, d) + this._ventilation(det, t.calcule_vente, t.calcule_mo, t.commandes, t.taches, t.calcule_construction, t.machines, t.calcule_objectifs)}
        ${!inconnu && flt(t.deduction_pertes) ? `<div class="k-line"><span>${t.deduction_pertes < 0 ? "Ajouts décidés" : "Déductions décidées"}</span><b>${this._ajustement_perte(t.deduction_pertes)}</b></div>` : ""}
        <div class="k-line"><span>Versements enregistrés</span><b>${this._fmt(t.verse)}</b></div>
        <div class="k-line"><span>Solde</span>${t.ouvert ? inconnu ? this._indet(true) : this._reste(t.reste) : "—"}</div>
        <div class="k-line rp-muted"><span>Cumul reste</span><span>${t.ouvert ? cumul_inconnu ? this._indet(true) : this._fmt(t.cumul_reste) : "—"}</span></div>
        ${this._appreciation_bloc(t, d)}
      </div>`;
    });
    const total_inconnu = this._droits_inconnus(det);
    k += `<div class="rp-kpi total">
        <div class="k-lbl">Total à ce jour${det.annuelle ? " · trimestres" : ""}</div>
        <div class="k-val">${total_inconnu ? this._indet(true) : this._reste(det.reste)}</div>
        <div class="k-line"><span>Montant retenu</span><b>${total_inconnu ? this._indet() : this._fmt(det.total_calcule)}</b></div>
        ${total_inconnu ? "" : this._controle(det.controle)}
        ${!total_inconnu && flt(det.total_deduction_pertes) ? `<div class="k-line"><span>${det.total_deduction_pertes < 0 ? "Ajouts décidés" : "Déductions décidées"}</span><b>${this._ajustement_perte(det.total_deduction_pertes)}</b></div>` : ""}
        ${!total_inconnu && flt(det.total_brut, 3) !== flt(det.total_calcule, 3) ? `<div class="k-line rp-muted"><span>brut avant coefficient</span><span>${this._fmt(det.total_brut)}</span></div>` : ""}
        ${total_inconnu ? "" : this._ventilation(det, det.total_vente, det.total_mo, undefined, undefined, det.total_construction, undefined, det.total_objectifs)}
        <div class="k-line"><span>Versements enregistrés</span><b>${this._fmt(det.total_verse)}</b></div>
        <div class="k-line rp-muted"><span>solde du montant retenu${det.annuelle ? " — la prime de fin d’année est comptée à part" : ""}</span></div>
      </div>`;
    k += this._carte_annuelle(det, d);
    if (det.hors_annee) {
      k += `<div class="rp-kpi"><div class="k-lbl">Hors année</div><div class="k-val rp-muted">${this._fmt(det.hors_annee)}</div>
        <div class="k-line rp-muted"><span>commandes livrées avant ${d.annee}, non comptées</span></div></div>`;
    }
    this.$root.find("#rp-kpis").html(k);

    const direction = !!d.global;
    const $volet = this.$root.find("#rp-volet-versements").toggle(direction);
    this.$root.find("#rp-titre-versements-perso").toggle(!direction);
    this.$root.find("#rp-versements-contenu").toggle(!direction || $volet.attr("aria-expanded") === "true");
    // Versements
    let v = "";
    if (!det.versements.length) {
      v = '<div class="rp-empty">Aucun versement enregistré pour cette année.</div>';
    } else {
      const colonnes = direction ? "<th>Écriture de caisse</th><th>Remarque</th><th></th>" : "";
      v = `<table class="rp-tbl"><thead><tr><th>Date</th><th>Trimestre</th><th class="num">Montant</th>${colonnes}</tr></thead><tbody>`;
      det.versements.forEach((x) => {
        v += `<tr><td>${frappe.datetime.str_to_user(x.date_versement)}</td><td><span class="rp-badge">${x.trimestre === "Annuelle" ? "Fin d’année" : x.trimestre}</span></td>
          <td class="num"><b>${this._fmt(x.montant)}</b></td>`;
        if (direction) {
          const piece = x.journal_entry
            ? `<a href="/app/journal-entry/${encodeURIComponent(x.journal_entry)}" target="_blank" rel="noopener">${frappe.utils.escape_html(x.journal_entry)}</a>${cint(x.ecriture_soldee) ? " (part)" : ""}`
            : "Sans écriture liée";
          v += `<td>${piece}</td><td class="rp-muted">${frappe.utils.escape_html(x.remarque || "")}</td>
            <td>${d.peut_modifier ? `<span class="rp-del" data-name="${x.name}" title="Supprimer">🗑️</span>` : ""}</td>`;
        }
        v += "</tr>";
      });
      v += `<tr class="rp-total"><td colspan="2">Total enregistré</td><td class="num">${this._fmt(det.total_verse_tout ?? det.total_verse)}</td>${direction ? '<td colspan="3"></td>' : ""}</tr></tbody></table>`;
    }
    this.$root.find("#rp-versements").html(v);
    this.$root.find("[data-action='ajouter']").toggle(direction && !!d.peut_modifier);

    // Écritures de caisse « prime » non rattachées (tous employés : c'est à l'utilisateur de dire à qui)
    let c = "";
    if (direction && d.peut_modifier && d.ecritures_candidates.length) {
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
    this.$root.find("#rp-candidates").addClass("rp-table-wrap").html(c);

    this._render_simulateur(det);
    this._render_toile(det, d);

    // Interventions mois par mois (prime d'intervention des techniciens), puis main-d'œuvre réalisée (tâches)
    this._render_reprises_magasin(det, d);
    this._render_interventions(det, d);
    this._render_stock_achats(det, d);
    this.$root.find("#rp-card-relation-client").toggle(!!det.relation_client);
    this.$root.find("#rp-relation-client").html(det.relation_client?.html || "");
    this._render_taches(det, d);
    // Machines construites chez nous et livrées
    this._render_machines(det, d);

    // Ventes : un onglet par trimestre
    this._render_lignes(det, d);
    this._afficher_onglets_metier(det);
  }

  _afficher_onglets_metier(det) {
    const mixte = this._compte_mo(det.mode) && this._compte_ventes(det.mode);
    if (this._employe_onglet_metier !== det.employee) {
      this._employe_onglet_metier = det.employee;
      this._onglet_metier = "mo";
    }
    const actif = this._onglet_metier;
    const $onglets = this.$root.find("#rp-onglets-metier").toggle(mixte);
    $onglets.find("[data-metier]").each((_, bouton) => {
      const selection = bouton.dataset.metier === actif;
      $(bouton).toggleClass("actif", selection).attr("aria-selected", String(selection)).prop("tabIndex", selection ? 0 : -1);
    });
    this.$root.find("[data-panneau-metier]").each((_, panneau) => {
      const nom = panneau.dataset.panneauMetier;
      const $panneau = $(panneau).toggle(!mixte || nom === actif);
      if (mixte) $panneau.attr({role: "tabpanel", "aria-labelledby": "rp-tab-" + nom});
      else $panneau.removeAttr("role aria-labelledby");
    });
  }

  // Ventes — commandes prises en compte : un onglet par trimestre (le trimestre en cours d'abord),
  // « Toute l'année » en dernier. Les lignes retirées (retour, vente non payée) sont en rouge.
  _regrouper_pertes(lignes, lignes_contexte = null) {
    const copie = (valeur) => JSON.parse(JSON.stringify(valeur));
    const brutes = (ls) => (ls || []).flatMap((l) => l.regroupement_perte && l.lignes_sources ? brutes(l.lignes_sources) : [l]);
    const vue = copie(brutes(lignes)), contexte = copie(brutes(lignes_contexte || lignes));
    const stable = (valeur) => {
      if (Array.isArray(valeur)) return valeur.map(stable);
      if (valeur && typeof valeur === "object") return Object.fromEntries(Object.keys(valeur).sort().map((k) => [k, stable(valeur[k])]));
      return valeur;
    };
    const union = (ls) => [...new Map(ls.map((x) => [JSON.stringify(stable(x)), x])).values()];
    const somme = (ls, champ) => ls.every((l) => typeof l[champ] === "number" && Number.isFinite(l[champ]))
      ? ls.reduce((total, l) => total + l[champ], 0) : null;
    const champs = ["ttc", "ttc_e", "ht", "ht_e", "prime"];
    const monetaire = (objets) => {
      if (!objets.length) return null;
      const objet = { ...objets[0] };
      ["prime", "ht_e", "du", "prime_livraison", "ht_livraison", "prime_reglement", "ht_reglement", "prime_a_verifier", "ht_a_verifier", "montant_a_verifier"].forEach((champ) => {
        const presents = objets.filter((o) => Object.prototype.hasOwnProperty.call(o, champ));
        if (presents.length) objet[champ] = somme(presents, champ);
      });
      const etats = new Set(objets.map((o) => o.etat));
      objet.etat = etats.has("a_verifier") ? "a_verifier" : etats.size === 1 && etats.has("reportee") ? "reportee" : "attente";
      if (objets.length > 1) {
        delete objet.part; delete objet.part_a_verifier;
        for (const champ of ["annee", "prevue_le", "payee_le"]) if (new Set(objets.map((o) => o[champ])).size > 1) delete objet[champ];
      }
      return objet;
    };
    const est_perte = (l) => l.type === "Perte" || l.perte || l.decision_perte;
    const commandes_perdues = new Set([...contexte, ...vue].filter(est_perte).map((l) => l.commande).filter(Boolean));
    const groupes_vue = new Map(), groupes_contexte = new Map();
    for (const [ls, groupes] of [[vue, groupes_vue], [contexte, groupes_contexte]]) ls.forEach((l) => {
      if (commandes_perdues.has(l.commande)) groupes.set(l.commande, [...(groupes.get(l.commande) || []), l]);
    });
    const faites = new Set();
    return vue.flatMap((l) => {
      if (!commandes_perdues.has(l.commande)) return [l];
      if (faites.has(l.commande)) return [];
      faites.add(l.commande);
      const sources = groupes_vue.get(l.commande), toutes = [...(groupes_contexte.get(l.commande) || []), ...sources];
      const origine = (x) => !["Perte", "Retour"].includes(x.type) && !x.retour && !x.complement;
      const originale = sources.find(origine) || toutes.find(origine);
      const canonique = originale || sources[0], ligne = copie(canonique);
      if (!ligne.montants_commande) {
        const reference = toutes.find((x) => x.montants_commande);
        ligne.montants_commande = reference ? copie(reference.montants_commande) : { ttc: originale ? this._ttc_commande(originale) : null };
      }
      champs.forEach((champ) => { ligne[champ] = somme(sources, champ); });
      ligne.regroupement_perte = true;
      ligne.regroupement = { nb_lignes: sources.length };
      ligne.lignes_sources = copie(sources);
      ligne.trimestres = [...new Set(sources.map((x) => x.trimestre || null))];
      ligne.trimestre = ligne.trimestres.length === 1 ? ligne.trimestres[0] : "multi";
      ligne.ventilation_trimestres = Object.fromEntries(ligne.trimestres.map((q) => [q, Object.fromEntries(champs.map((champ) => [champ, somme(sources.filter((x) => (x.trimestre || null) === q), champ)]))]));
      if (!origine(canonique) && ligne.date_vente) ligne.date_livraison = ligne.date_vente;
      const decisions = toutes.filter((x) => x.decision_perte).sort((a, b) => {
        const da = a.decision_perte, db = b.decision_perte;
        return Number(!!db.actionnable) - Number(!!da.actionnable)
          || String((b.perte || {}).jour || db.jour || b.date_livraison || "").localeCompare(String((a.perte || {}).jour || da.jour || a.date_livraison || ""))
          || String(db.decide_le || "").localeCompare(String(da.decide_le || ""))
          || String(db.decision_name || "").localeCompare(String(da.decision_name || ""));
      });
      if (decisions.length) ligne.decision_perte = copie(decisions[0].decision_perte);
      const source_perte = decisions.find((x) => x.perte) || toutes.find((x) => x.perte);
      if (source_perte) ligne.perte = copie(source_perte.perte);
      const pieces = new Map();
      toutes.forEach((x) => {
        const p = x.perte || {};
        const justificatifs = [...(p.justificatifs || [])];
        if (p.piece || x.type === "Perte") justificatifs.push({ piece: p.piece || x.retour, piece_type: p.piece_type, jour: p.jour || x.date_livraison });
        justificatifs.forEach((j) => {
          if (j.piece) pieces.set(JSON.stringify([j.piece_type || null, j.piece]), {
            piece: j.piece, piece_type: j.piece_type || null, jour: j.jour || null,
            date_vente: x.date_vente || canonique.date_vente || canonique.date_livraison || null,
          });
        });
      });
      ligne.pertes_liees = [...pieces.values()].sort((a, b) => String(a.jour || "").localeCompare(String(b.jour || "")) || String(a.piece).localeCompare(String(b.piece)));
      ligne.perte_liee = ligne.pertes_liees[ligne.pertes_liees.length - 1] || null;
      ligne.a_verifier = union(toutes.flatMap((x) => x.a_verifier || []));
      ligne.preuves_paiement = {};
      toutes.forEach((x) => Object.entries(x.preuves_paiement || {}).forEach(([champ, valeur]) => {
        if (Array.isArray(valeur)) ligne.preuves_paiement[champ] = union([...(ligne.preuves_paiement[champ] || []), ...valeur]);
        else if (!(champ in ligne.preuves_paiement)) ligne.preuves_paiement[champ] = valeur;
      }));
      for (const champ of ["attente", "blocage_perte", "complement", "part_payee", "payee_le", "part_perdue", "tolerance_paiement", "ecart_ignore", "dette", "dette_paiement", "paiement"]) {
        delete ligne[champ];
        if (sources.length === 1 && Object.prototype.hasOwnProperty.call(sources[0], champ) && !["attente", "blocage_perte"].includes(champ)) ligne[champ] = copie(sources[0][champ]);
      }
      const blocages = sources.map((x) => x.blocage_perte).filter(Boolean);
      if (blocages.length) {
        ligne.blocage_perte = { prime: somme(blocages, "prime"), ht_e: somme(blocages, "ht_e") };
        const attente = monetaire(blocages.map((x) => x.attente).filter(Boolean));
        if (attente) ligne.blocage_perte.attente = attente;
      }
      const attente = monetaire(sources.map((x) => x.attente).filter(Boolean));
      if (attente) ligne.attente = attente;
      if (sources.some((x) => x.etat_calcul === "bloquee") || this._perte_bloquee(ligne)) ligne.etat_calcul = "bloquee";
      else if (ligne.a_verifier.length) ligne.etat_calcul = "a_verifier";
      else if (attente) ligne.etat_calcul = "attente";
      else ligne.etat_calcul = "calculee";
      return [ligne];
    });
  }

  _render_lignes(det, d) {
    const esc = frappe.utils.escape_html;
    const lignes = this._regrouper_pertes(det.lignes);
    const pertes = lignes.filter((l) => l.type === "Perte" || l.perte_liee).length;
    const nb_retours = lignes.filter((l) => l.retour && l.type !== "Perte").length;
    const nb_cdes = lignes.filter((l) => l.regroupement_perte || (!l.retour && !l.complement)).length;
    this.$root.find("#rp-det-sub").text(`${nb_cdes} commande${nb_cdes > 1 ? "s" : ""}`
      + (nb_retours ? ` · ${nb_retours} retour${nb_retours > 1 ? "s" : ""} déduit${nb_retours > 1 ? "s" : ""}` : "")
      + (pertes ? ` · ${pertes} perte${pertes > 1 ? "s" : ""} enregistrée${pertes > 1 ? "s" : ""}` : ""));
    this.$root.find("#rp-card-lignes").toggle(!!(lignes.length || this._compte_ventes(det.mode)));
    if (!lignes.length) {
      this.$root.find("#rp-lignes").html('<div class="rp-empty">Aucune commande livrée sur la période.</div>');
      return;
    }
    const groupes = {};
    det.lignes.forEach((l) => { (groupes[l.trimestre || "hors"] = groupes[l.trimestre || "hors"] || []).push(l); });
    const somme = (ls) => {
      const commandes = new Map();
      const tot = ls.reduce((a, l, index) => {
        const cle = l.commande || `ligne-${index}`, ttc = this._ttc_commande(l);
        if (!commandes.has(cle) || commandes.get(cle) == null) commandes.set(cle, ttc);
        const prime = this._prime_affichee(l, det);
        return { ttc_e: a.ttc_e + l.ttc_e, ht: a.ht + l.ht, ht_e: a.ht_e + l.ht_e, p: a.p + flt(prime), p_inconnu: a.p_inconnu || prime == null };
      }, { ttc_e: 0, ht: 0, ht_e: 0, p: 0, p_inconnu: false });
      tot.ttc = [...commandes.values()].reduce((total, montant) => total + flt(montant), 0);
      tot.ttc_inconnu = [...commandes.values()].some((montant) => montant == null);
      return tot;
    };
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
      const tot = somme(this._regrouper_pertes(groupes[t.code] || [], det.lignes));
      return `<button type="button" class="rp-onglet${actif === t.code ? " actif" : ""}${t.ouvert ? "" : " ferme"}" data-onglet="${t.code}">${t.libelle}
        <span>${(groupes[t.code] || []).length ? this._montant_connu(tot.p_inconnu ? null : tot.p) : t.ouvert ? "aucune vente" : "à venir"}</span></button>`;
    }).join("");
    if (groupes.hors) onglets += `<button type="button" class="rp-onglet${actif === "hors" ? " actif" : ""}" data-onglet="hors">Hors ${d.annee}<span>non comptées</span></button>`;
    const total_annee = somme(this._regrouper_pertes(det.lignes.filter((l) => l.trimestre), det.lignes));
    onglets += `<button type="button" class="rp-onglet${actif === "tout" ? " actif" : ""}" data-onglet="tout">Toute l’année<span>${this._montant_connu(total_annee.p_inconnu ? null : total_annee.p)}</span></button>`;

    const entete = `<table class="rp-tbl"><thead><tr><th>Commande</th><th>Date commande</th><th>Livraison</th><th>Client</th>
      <th class="num" title="Montant TTC de la commande ; chaque commande est comptée une seule fois dans chaque total">TTC commande</th><th class="num">TTC éligible</th><th class="num">HT</th><th class="num">HT retenu pour prime</th><th class="num" title="Contribution nette après coefficient courant et décisions sur les pertes">Prime nette</th><th>Type</th></tr></thead><tbody>`;
    // Prime comptée au paiement : la ligne garde ce qui est payé ; ce que vaudra le reste est écrit dessous, en petit.
    const attend = (l, champ) => this._attente_vente_html(l, champ);
    const ligne = (l) => {
      const source = l.montants_commande;
      const perte = l.type === "Perte";
      const bloquee = this._perte_bloquee(l);
      const annulee = !bloquee && this._prime_annulee(l.decision_perte);
      const prime_nette = this._prime_affichee(l, det, true);
      const base_commande = source && source.ht_eligible != null && (perte || l.complement || l.ht_e == null || Math.abs(flt(source.ht_eligible) - flt(l.ht_e)) > 0.0005)
        ? `<div class="rp-attend">HT éligible commande : ${this._montant_connu(source.ht_eligible)} DT</div>` : "";
      const montant_ligne = (champ) => !l.regroupement_perte && ((perte && l.decision_perte) || ((perte || l.complement) && l[champ] != null && flt(l[champ]) === 0))
        ? '<span class="rp-muted" title="Cette ligne ne rajoute pas de vente">—</span>' : this._montant_connu(l[champ]);
      const piece = l.regroupement_perte ? "" : l.type === "Perte"
        ? `<div class="rp-muted" style="font-size:10.5px">${l.decision_perte ? "Pièce" : "✖"} <a href="/app/${l.perte.piece_type === "Journal Entry" ? "journal-entry" : "payment-entry"}/${l.retour}" target="_blank">${l.retour}</a> · vente du ${frappe.datetime.str_to_user(l.date_vente)}</div>`
        : l.retour ? `<div class="rp-muted" style="font-size:10.5px">↩ <a href="/app/delivery-note/${l.retour}" target="_blank">${l.retour}</a></div>`
        : l.complement ? (bloquee
          ? `<div class="rp-muted" style="font-size:10.5px">Part de prime bloquée · ${frappe.datetime.str_to_user(l.complement.payee_le)}</div>`
          : l.complement.declencheur
          ? `<div class="rp-muted" style="font-size:10.5px">↳ Part comptée le ${frappe.datetime.str_to_user(l.complement.payee_le)} · ${{ livraison: "livraison", reglement: "règlement", livraison_et_reglement: "livraison et règlement" }[l.complement.declencheur] || "livraison / règlement"}</div>`
          : `<div class="rp-muted" style="font-size:10.5px">↳ part comptée le ${frappe.datetime.str_to_user(l.complement.payee_le)} : ${this._fmt(l.complement.montant)} DT</div>`) : "";
      const pertes_liees = l.pertes_liees || (l.perte_liee ? [l.perte_liee] : []);
      const piece_perte = pertes_liees.map((liee) => {
        const route = { "Journal Entry": "journal-entry", "Payment Entry": "payment-entry" }[liee.piece_type];
        return `<div class="rp-muted" style="font-size:10.5px">Perte du ${esc(frappe.datetime.str_to_user(liee.jour))} · ${route && liee.piece ? `<a href="/app/${route}/${encodeURIComponent(liee.piece)}" target="_blank" rel="noopener">${esc(liee.piece)}</a>` : esc(liee.piece || "Pièce à identifier")}</div>`;
      }).join("");
      const ventilation = (l.trimestres || []).length > 1
        ? `<details class="rp-preuves"><summary>Répartition par trimestre</summary>${l.trimestres.map((q) => {
          const v = (l.ventilation_trimestres || {})[q] || {};
          return `<div>${esc(q || "Hors année")} : HT retenu ${this._montant_connu(v.ht_e)} DT · prime ${this._montant_connu(v.prime)} DT</div>`;
        }).join("")}</details>` : "";
      const retours = (l.lignes_sources || []).filter((x) => x.retour && x.type !== "Perte");
      const pieces_retour = retours.length ? `<details class="rp-preuves"><summary>${retours.length} retour${retours.length > 1 ? "s" : ""} inclus</summary>${retours.map((x) => `<div><a href="/app/delivery-note/${encodeURIComponent(x.retour)}" target="_blank" rel="noopener">${esc(x.retour)}</a> · prime ${this._montant_connu(x.prime)} DT</div>`).join("")}</details>` : "";
      const classe = bloquee ? ' class="rp-bloquee"' : l.decision_perte
        ? (["annuler_prime", "deduire_perte"].includes(l.decision_perte.decision) || flt(l.decision_perte.deduction) > 0 ? ' class="rp-retour"' : "")
        : l.retour ? ' class="rp-retour"' : l.complement ? ' class="rp-complement"' : l.perte ? ' class="rp-perdue"' : (l.paiement && l.paiement.etat === "hors") ? ' class="rp-hors"' : l.dette ? ' class="rp-dette"' : "";
      const detail_prime = `<div><button type="button" class="btn btn-default btn-xs rp-detail-prime" data-commande="${esc(l.commande)}">Détail de la prime</button></div>`;
      return `<tr${classe}><td><a href="/app/sales-order/${l.commande}" target="_blank">${l.commande}</a>${detail_prime}${piece}${piece_perte}${ventilation}${pieces_retour}</td>
        <td>${frappe.datetime.str_to_user(l.date_commande)}</td><td>${frappe.datetime.str_to_user(l.complement ? l.date_vente : l.date_livraison)}${this._livraison_vente_html(l)}</td>
        <td><a href="/app/customer/${encodeURIComponent(l.client)}" target="_blank">${esc(l.client_nom || l.client)}</a></td>
        <td class="num">${this._montant_connu(this._ttc_commande(l))}</td><td class="num">${montant_ligne("ttc_e")}</td><td class="num">${montant_ligne("ht")}</td><td class="num">${this._montant_connu(l.ht_e)}${base_commande}${attend(l, "ht_e")}</td>
        <td class="num"><b>${this._montant_connu(prime_nette)}</b>${attend(l, "prime")}${annulee ? `<div class="rp-attend">Prime de la commande annulée : 0.000 DT</div>${l.decision_perte.decision === "deduire_perte" ? `<div class="rp-attend">Perte retirée du total : ${this._montant_connu(l.decision_perte.montant)} DT</div>` : ""}` : ""}</td><td>${this._badges_ligne(l)}${this._bouton_decision_perte(l, d)}</td></tr>`;
    };
    const total = (lib, ls, cls) => {
      const tot = somme(ls);
      return `<tr class="${cls}"><td colspan="4">${lib}</td>
        <td class="num">${this._montant_connu(tot.ttc_inconnu ? null : tot.ttc)}</td><td class="num">${this._fmt(tot.ttc_e)}</td><td class="num">${this._fmt(tot.ht)}</td><td class="num">${this._fmt(tot.ht_e)}</td><td class="num">${this._montant_connu(tot.p_inconnu ? null : tot.p)}</td><td></td></tr>`;
    };
    const compte = (ls) => {
      const r = ls.filter((l) => l.retour && l.type !== "Perte").length, p = ls.filter((l) => l.type === "Perte" || l.regroupement_perte || l.perte_liee).length, c = ls.filter((l) => l.regroupement_perte || (!l.retour && !l.complement)).length;
      const k = ls.filter((l) => l.complement).length;
      return `${c} commande${c > 1 ? "s" : ""} prise${c > 1 ? "s" : ""} en compte${k ? ` · ${k} complément${k > 1 ? "s" : ""} de prime` : ""}${r ? ` · ${r} retour${r > 1 ? "s" : ""} déduit${r > 1 ? "s" : ""}` : ""}${p ? ` · ${p} perte${p > 1 ? "s" : ""} enregistrée${p > 1 ? "s" : ""}` : ""}`;
    };
    // Ventes encore en dette aujourd’hui : en jaune, comptées dans la prime (rien n’est retiré).
    const en_dette = (ls) => {
      const dues = ls.filter((l) => l.dette && !l.retour && !l.perte);
      if (!dues.length) return "";
      const du = dues.reduce((a, l) => a + l.dette.montant, 0), prime = dues.reduce((a, l) => a + flt(this._prime_affichee(l, det)), 0);
      const attente = dues.reduce((a, l) => a + this._prime_attente_connue(l), 0);
      const livraison_attendue = dues.some((l) => this._attente_vente_detaillee(l) && flt(l.attente.prime_livraison) > 0);
      const hors = dues.filter((l) => l.paiement && l.paiement.etat === "hors").length;
      const ventilees = dues.filter((l) => l.paiement && l.paiement.ventilation);
      const somme_ventilee = (champ) => ventilees.reduce((a, l) => a + Number(l.paiement.ventilation[champ] || 0), 0);
      const rapprochement = ventilees.filter((l) => !l.paiement.rapprochement_ignore).reduce((a, l) => a + Number(l.paiement.ventilation.a_rapprocher || 0), 0);
      const ecarts_ignores = ventilees.reduce((a, l) => a + Number((l.paiement.rapprochement_ignore || {}).montant || 0), 0);
      return `<div class="rp-dette-resume"><b>${dues.length} vente${dues.length > 1 ? "s" : ""} avec un solde client ouvert : ${this._fmt(du)} DT</b> (en jaune${hors ? ", en orange pour une part livrée hors délai" : ""})`
        + (ventilees.length ? `<br>Dette livrée : <b>${this._fmt(somme_ventilee("livree"))}</b> · non livrée : ${this._fmt(somme_ventilee("non_livree"))} · à rapprocher : ${this._fmt(rapprochement)}${ecarts_ignores ? ` · écarts de ventilation ignorés : ${this._fmt(ecarts_ignores)}` : ""}${ventilees.length < dues.length ? ` (sur ${ventilees.length} ventes analysées)` : ""}` : "")
        + (attente ? ` · <b>prime en attente sur ces ventes avec solde client : ${this._fmt(attente)} DT</b>, ${livraison_attendue ? "selon les livraisons et les règlements" : "comptée quand le reste sera payé"}` : "")
        + (prime > 0.0005 ? ` · prime comptée dessus : ${this._fmt(prime)}` : "") + `</div>`;
    };
    // Politique de paiement (Config Prime, par groupe de clients) : la mesure des ventes jugées. Rien n’est retiré.
    const politique = (ls) => {
      const j = ls.filter((l) => l.paiement && !l.retour && !l.perte);
      if (!j.length) return "";
      const n = (e) => j.filter((l) => l.paiement.etat === e).length;
      const dans = n("ok") + n("delai"), hors = n("hors"), tard = n("retard");
      const jugees = dans + hors + tard, rapprochement = j.filter((l) => this._rapprochement_a_verifier(l.paiement)).length, non_livrees = n("non_livree"), sous_seuil = n("sous_seuil");
      return `<div class="rp-politique"><b>Politique de paiement</b> : `
        + (jugees ? `${dans} vente${dans > 1 ? "s" : ""} dans la règle sur ${jugees} évaluée${jugees > 1 ? "s" : ""} (<b>${flt(100 * dans / jugees, 1)} %</b>)` : "aucune vente évaluable")
        + (hors ? ` · <span class="rp-badge hors">${hors} avec dette livrée hors règle</span>` : "")
        + (tard ? ` · <span class="rp-badge tard">${tard} payée${tard > 1 ? "s" : ""} en retard</span>` : "")
        + (rapprochement ? ` · <span class="rp-badge attente">${rapprochement} à rapprocher</span>` : "")
        + (non_livrees ? ` · <span class="rp-badge attente">${non_livrees} avec dette non livrée</span>` : "")
        + (sous_seuil ? ` · <span class="rp-badge attente">${sous_seuil} sous le seuil d’alerte</span>` : "")
        + ` <span class="rp-muted">— délai calculé pour chaque part livrée selon son profil : depuis la livraison ou la fin du mois de livraison. Les ventes non évaluables sont exclues du pourcentage. Ces indicateurs de délai ne modifient pas la prime ; les règlements reçus et leur vérification sont suivis séparément.</span></div>`;
    };
    // Filtres « où ça ne marche pas » : ne garder que les ventes à problème de l’onglet ouvert. Un filtre sans vente
    // n’est pas proposé ; le total sous le tableau est alors celui des lignes affichées.
    const vente = (l) => !l.retour && !l.perte;
    const prime_comptee_vue = (l) => {
      const repartition = (det.repartition_commandes || {})[l.commande];
      if (!repartition) return null;
      return actif === "tout" ? repartition.total_compte : ((repartition.trimestres || []).find((t) => t.code === actif) || {}).prime_comptee;
    };
    const retour_ou_perte = (l) => !!(l.retour || l.type === "Perte" || l.perte || l.regroupement_perte || l.decision_perte);
    const FILTRES = [
      { cle: "attente", titre: "Prime en attente", aide: "Part de prime en attente de livraison ou de règlement, hors montants à vérifier", test: (l) => this._vente_en_attente(l),
        valeur: (ls) => ls.reduce((a, l) => a + this._prime_attente_connue(l), 0) },
      { cle: "hors", titre: "Hors règle de paiement", aide: "Part livrée en dette après le délai de son groupe de clients, ou chèque / traite impayé", test: (l) => vente(l) && l.paiement && l.paiement.etat === "hors" },
      { cle: "a_verifier", titre: "Prime à vérifier", aide: "Règlement ou attribution à contrôler avant de retenir la prime", test: (l) => !retour_ou_perte(l) && ((l.a_verifier || []).length > 0 || (l.attente || {}).etat === "a_verifier") },
      { cle: "a_rapprocher", titre: "Dette à rapprocher", aide: "Solde dont la livraison ou l’attribution reste à vérifier, hors petits écarts de ventilation ignorés", test: (l) => vente(l) && this._rapprochement_a_verifier(l.paiement) },
      { cle: "non_livree", titre: "Dette non livrée", aide: "Part du solde non livrée : le délai de paiement n’a pas commencé", test: (l) => vente(l) && l.paiement && (l.paiement.etat === "non_livree" || Number((l.paiement.ventilation || {}).non_livree) > 0.0005) },
      { cle: "sous_seuil", titre: "Sous le seuil d’alerte", aide: "Solde encore ouvert, sous le seuil d’alerte ; ces ventes ne sont pas classées payées", test: (l) => vente(l) && l.paiement && l.paiement.etat === "sous_seuil" },
      { cle: "tard", titre: "Payées en retard", aide: "Soldées, mais après le délai de leur groupe de clients", test: (l) => vente(l) && l.paiement && l.paiement.etat === "retard" },
      { cle: "deplacee", titre: "Primes comptées", aide: "Commandes dont la prime nette comptée est positive dans la période affichée, après coefficient et décision de perte", test: (l) => prime_comptee_vue(l) != null && Number(prime_comptee_vue(l)) > 0,
        compter: (ls) => new Set(ls.map((l) => l.commande)).size },
      { cle: "retiree", titre: "Retours et pertes", aide: "Retours et pertes de non-paiement, y compris les pertes à décider par la direction", test: retour_ou_perte },
    ];
    const scope = actif === "tout" ? det.lignes.filter((l) => l.trimestre) : (groupes[actif] || []);
    const base = this._regrouper_pertes(scope, det.lignes);
    // L'ancien filtre de solde doublonnait l'attente de prime ; conserver une seule entrée.
    if (this._filtre_ventes === "dette") this._filtre_ventes = "attente";
    if (this._filtre_ventes === "perte_a_decider") this._filtre_ventes = "retiree";
    if (this._filtre_ventes && !FILTRES.some((f) => f.cle === this._filtre_ventes)) this._filtre_ventes = "";
    const filtre = FILTRES.find((f) => f.cle === this._filtre_ventes);
    const garde = (ls) => (filtre ? ls.filter(filtre.test) : ls);
    const puces = FILTRES.map((f) => ({ f, ls: base.filter(f.test) })).filter((x) => x.ls.length || x.f === filtre);
    const filtres = puces.length
      ? `<div class="rp-filtres"><span class="rp-filtres-titre">Voir seulement :</span>
          <button type="button" class="rp-filtre${filtre ? "" : " actif"}" data-filtre="">Tout <span>${base.length}</span></button>`
        + puces.map(({ f, ls }) => `<button type="button" class="rp-filtre ${f.cle}${filtre === f ? " actif" : ""}" data-filtre="${f.cle}" title="${f.aide}">${f.titre}
            <span>${f.compter ? f.compter(ls) : ls.length}${f.valeur && ls.length ? " · " + this._fmt(f.valeur(ls)) : ""}</span></button>`).join("") + "</div>"
      : "";
    let h = `<div class="rp-onglets">${onglets}</div>${filtres}<div class="rp-muted" style="font-size:11px;margin:6px 0">Tout affiche aussi les primes en attente, bloquées et les déductions. Montants nets du calcul courant ; les totaux validés restent ceux des arrêtés.</div>`;
    const vide = `<div class="rp-empty">Aucune vente « ${filtre ? filtre.titre : ""} » ici. <a href="#" class="rp-filtre-retirer">Tout afficher</a></div>`;
    if (actif === "tout") {
      if (filtre && !garde(base).length) {
        h += vide;
      } else {
        h += entete;
        ["Q1", "Q2", "Q3", "Q4"].forEach((t) => {
          const ls = garde(base.filter((l) => l.trimestre === t));
          if (!ls.length) return;
          const trim = det.trimestres.find((x) => x.code === t);
          h += total(`${trim ? trim.libelle : t} <span class="rp-muted">· ${filtre ? `${ls.length} ligne${ls.length > 1 ? "s" : ""} affichée${ls.length > 1 ? "s" : ""}` : compte(ls)}</span>`, ls, "rp-trim") + ls.map(ligne).join("");
        });
        const multiples = garde(base.filter((l) => l.trimestre === "multi"));
        if (multiples.length) h += total("Commandes avec perte — plusieurs trimestres", multiples, "rp-trim") + multiples.map(ligne).join("");
        h += total(filtre ? "Total des lignes affichées" : "Total de l’année", garde(base), "rp-total") + "</tbody></table>";
        h += politique(garde(base)) + en_dette(garde(base));
      }
    } else {
      const tous = base, ls = garde(tous);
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

  _ttc_commande(ligne) {
    if (ligne.montants_commande && Object.prototype.hasOwnProperty.call(ligne.montants_commande, "ttc")) {
      return ligne.montants_commande.ttc;
    }
    return ligne.type === "Perte" || ligne.complement || ligne.retour ? null : ligne.ttc;
  }

  _prime_affichee(ligne, detail, pour_affichage = false) {
    // Garder la précision des sources pour les totaux ; l'arrondi intervient à l'affichage.
    // La perte regroupée prend le net serveur sur sa ligne, et son ajustement une seule fois dans les sommes.
    const info = (detail.repartition_commandes || {})[ligne.commande];
    if (ligne.regroupement_perte) {
      const codes = (ligne.trimestres || [ligne.trimestre]).filter((q) => ["Q1", "Q2", "Q3", "Q4"].includes(q));
      if (!codes.length) return 0;
      if (!info) return null;
      const valeurs = codes.map((code) => {
        const t = (info.trimestres || []).find((t) => t.code === code);
        if (!t) return null;
        if (pour_affichage) return t.prime_comptee;
        const sources = (ligne.lignes_sources || []).filter((l) => l.trimestre === code);
        const brutes = sources.length ? sources.map((l) => l.prime) : [t.prime_brute];
        if ([...brutes, t.coefficient, t.ajustement_perte].some((v) => v == null || !Number.isFinite(Number(v)))) return null;
        return brutes.reduce((somme, prime) => somme + Number(prime), 0) * Number(t.coefficient) / 100 + Number(t.ajustement_perte);
      });
      if (valeurs.some((v) => v == null || !Number.isFinite(Number(v)))) return null;
      return valeurs.reduce((total, v) => total + Number(v), 0);
    }
    if (ligne.prime == null || !Number.isFinite(Number(ligne.prime))) return null;
    if (!ligne.trimestre) return 0;
    const coefficient = ((info || {}).trimestres || []).find((t) => t.code === ligne.trimestre)?.coefficient
      ?? (detail.trimestres || []).find((t) => t.code === ligne.trimestre)?.coefficient ?? 100;
    return Number(ligne.prime) * Number(coefficient) / 100;
  }

  _perte_bloquee(ligne) {
    return !!(ligne.blocage_perte || (ligne.decision_perte || {}).bloquee);
  }

  _attente_vente_detaillee(ligne) {
    const attente = ligne.attente;
    return !!attente && ["prime_livraison", "ht_livraison", "prime_reglement", "ht_reglement"]
      .some((champ) => Object.prototype.hasOwnProperty.call(attente, champ));
  }

  _prime_attente_connue(ligne) {
    if (this._perte_bloquee(ligne)) return 0;
    const attente = ligne.attente;
    if (!attente) return 0;
    if (attente.etat !== "reportee" && this._attente_vente_detaillee(ligne)) {
      return flt(attente.prime_livraison) + flt(attente.prime_reglement);
    }
    return attente.etat === "a_verifier" ? 0 : flt(attente.prime);
  }

  _vente_en_attente(ligne) {
    if (this._perte_bloquee(ligne)) return false;
    const attente = ligne.attente;
    if (!attente) return false;
    return attente.etat !== "reportee" && this._attente_vente_detaillee(ligne)
      ? this._prime_attente_connue(ligne) > 0.0005 : attente.etat !== "a_verifier";
  }

  _attente_vente_html(ligne, champ) {
    if (this._perte_bloquee(ligne)) {
      const montant = (ligne.blocage_perte || {})[champ];
      return montant != null && Math.abs(flt(montant)) > 0.0005
        ? `<div class="rp-attend">${champ === "prime" ? "Prime bloquée" : "HT bloqué"} : ${this._montant_connu(montant)} · non compté</div>` : "";
    }
    const attente = ligne.attente;
    if (!attente) return "";
    if (attente.etat !== "reportee" && this._attente_vente_detaillee(ligne)) {
      const base = champ === "ht_e" ? "ht" : "prime";
      let html = ["livraison", "reglement"].map((motif) => {
        const montant = attente[`${base}_${motif}`];
        return montant != null && flt(montant) > 0.0005
          ? `<div class="rp-attend">attente ${motif === "livraison" ? "livraison" : "règlement"} : ${this._montant_connu(montant)}</div>` : "";
      }).join("");
      const incertain = attente[`${base}_a_verifier`];
      if (flt(incertain) > 0.0005 || (attente.etat === "a_verifier" && incertain == null)) {
        html += `<div class="rp-attend" title="Pièces à contrôler avant de retenir cette part">à vérifier : ${this._montant_connu(incertain)}</div>`;
      }
      return html;
    }
    const esc = frappe.utils.escape_html;
    return `<div class="rp-attend" title="${attente.etat === "a_verifier" ? "Règlement à vérifier avant de compter cette prime" : attente.etat === "reportee" ? "Comptée dans l’année du règlement reçu" : "Part restant en attente de règlement"}">${attente.etat === "a_verifier" ? "à vérifier" : attente.etat === "reportee" ? "en " + esc(String(attente.annee || "année à vérifier")) : "en attente"} : ${this._montant_connu(attente[champ])}</div>`;
  }

  _livraison_vente_html(ligne) {
    const livraison = ligne.livraison;
    if (!livraison || livraison.part_livree == null || !Number.isFinite(Number(livraison.part_livree))) return "";
    const esc = frappe.utils.escape_html;
    const pourcentage = String(flt(100 * livraison.part_livree, 2)).replace(".", ",");
    return `<div class="rp-muted" style="font-size:10.5px" title="${esc(livraison.libelle_base || "Avancement de la livraison")}">Commande livrée à ${pourcentage} %</div>`
      + (livraison.montant_livre != null && livraison.montant_commande != null
        ? `<div class="rp-muted" style="font-size:10.5px">Montant livré : ${this._montant_connu(livraison.montant_livre)} / ${this._montant_connu(livraison.montant_commande)} DT</div>` : "")
      + (flt(livraison.frais_fixes_exclus) > 0
        ? `<div class="rp-muted" style="font-size:10.5px">Hors frais fixes : ${this._montant_connu(livraison.frais_fixes_exclus)} DT</div>` : "");
  }

  _ajustement_perte(deduction) {
    if (deduction == null) return "À vérifier";
    return `${flt(deduction) < 0 ? "+" : flt(deduction) > 0 ? "−" : ""}${this._fmt(Math.abs(flt(deduction)))}`;
  }

  _variation_prime(variation) {
    if (variation == null) return "À vérifier";
    return `${flt(variation) > 0 ? "+" : flt(variation) < 0 ? "−" : ""}${this._fmt(Math.abs(flt(variation)))}`;
  }

  _prime_annulee(decision) {
    return !!decision && (decision.decision === "annuler_prime"
      || (decision.decision === "deduire_perte" && !(Number(decision.prime_cible_confirmee) > 0)));
  }

  _badge_decision_perte(decision, bloquee = false) {
    const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
    const libelles = { ht_moins_perte: "Prime recalculée sur HT moins perte", sans_effet: "Ancienne décision sans effet", annuler_prime: "Prime annulée · base annuelle nulle", deduire_perte: "Prime annulée et perte déduite du total · base annuelle nulle" };
    const libelle = decision.source_modifiee ? "Pièces modifiées — décision à revoir"
      : decision.decision === "deduire_perte" && Number(decision.prime_cible_confirmee) > 0
      ? "Ancienne décision : perte déduite" : libelles[decision.decision] || "À décider par la direction";
    const classe = decision.source_modifiee || !decision.decision ? " attente" : ["ht_moins_perte", "sans_effet"].includes(decision.decision) ? "" : " retour";
    const trace = [decision.decide_par, decision.decide_le ? frappe.datetime.str_to_user(decision.decide_le) : null].filter(Boolean).join(" · ");
    return (bloquee
      ? `<div class="rp-muted" style="font-size:10.5px">Perte : ${this._montant_connu(decision.montant)} DT${decision.source_modifiee ? " · Pièces modifiées — décision à revoir" : ""}</div>`
      : `<span class="rp-badge${classe}">Perte : ${this._montant_connu(decision.montant)} DT · ${esc(libelle)}</span>`)
      + (trace ? `<div class="rp-muted" style="font-size:10.5px">Décision : ${esc(trace)}</div>` : "")
      + (!bloquee && decision.actionnable && ["ht_moins_perte", "annuler_prime", "deduire_perte"].includes(decision.decision) && decision.calcul_evolue && !decision.source_modifiee
        ? `<div class="rp-muted" style="font-size:10.5px">Le calcul actuel de cette commande a changé ; l’ajustement confirmé reste ${this._ajustement_perte(decision.deduction)} DT.</div>` : "")
      + (decision.remarque ? `<div class="rp-muted" style="font-size:10.5px">${esc(decision.remarque)}</div>` : "");
  }

  _bouton_decision_perte(ligne, d) {
    const decision = ligne.decision_perte;
    if (!d || !d.global || !d.peut_decider_pertes || !decision || !decision.actionnable) return "";
    const commande = decision.commande || ligne.commande;
    if (!commande) return "";
    return `<div style="margin-top:5px"><button type="button" class="btn btn-default btn-xs rp-decider-perte" data-commande="${frappe.utils.escape_html(String(commande))}">${decision.decision && !this._perte_bloquee(ligne) ? "Modifier la décision" : "Décider de l’effet sur la prime"}</button></div>`;
  }

  _dialog_prime_commande(commande) {
    const d = this._data, det = d && d.detail;
    if (!det || !(det.lignes || []).some((l) => l.commande === commande)) return;
    const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
    const info = (det.repartition_commandes || {})[commande];
    const dlg = new frappe.ui.Dialog({ title: `Détail de la prime — ${commande}`, size: "large",
      fields: [{ fieldname: "repartition", fieldtype: "HTML" }] });
    dlg.show();
    if (!info) {
      dlg.fields_dict.repartition.$wrapper.html('<p role="alert">Répartition indisponible. Actualisez le rapport pour obtenir les montants à jour.</p>');
      return;
    }
    const montant = (v) => `${this._montant_connu(v)} DT`;
    const a_preciser = (t) => [
      ["prime_attente", "En attente (avant coefficient)"], ["prime_a_verifier", "À vérifier (avant coefficient)"], ["prime_bloquee", "Bloquée, non comptée (avant coefficient)"],
    ].filter(([champ]) => t[champ] == null || Math.abs(Number(t[champ])) > 0.0005)
      .map(([champ, libelle]) => `<div>${libelle} : <b>${montant(t[champ])}</b></div>`).join("");
    const trimestres = ["Q1", "Q2", "Q3", "Q4"].map((code) => {
      const t = (info.trimestres || []).find((t) => t.code === code);
      if (!t) return `<tr><td>${esc((det.trimestres || []).find((q) => q.code === code)?.libelle || code)}</td><td class="num">0.000 DT</td><td class="rp-muted">Aucune contribution</td></tr>`;
      const coefficient = t.coefficient == null ? "À vérifier" : `${esc(String(flt(t.coefficient, 2)).replace(".", ","))} %`;
      const accord = t.accord_auto_prime;
      const trace_accord = accord && Number(accord.montant) > 0
        ? `<div class="rp-muted">Prime accordée automatiquement : <b>${montant(accord.montant)}</b> (${Number(accord.montant) < Number(accord.seuil) ? "inférieure à" : "seuil individuel strict de"} ${esc(String(accord.seuil))} DT).</div>` : "";
      return `<tr><td><b>${esc((det.trimestres || []).find((q) => q.code === code)?.libelle || code)}</b>${t.ouvert === false ? '<div class="rp-muted">À venir</div>' : ""}${t.calcul_arrete ? '<div class="rp-muted">Période arrêtée</div>' : ""}</td><td class="num"><b>${montant(t.prime_comptee)}</b></td><td>`
        + a_preciser(t) + `<details class="rp-preuves" style="min-width:0;max-width:100%"><summary>Calcul</summary><div>Prime avant coefficient : ${montant(t.prime_brute)} · coefficient ${coefficient}</div>`
        + trace_accord
        + (t.ajustement_perte == null || Math.abs(Number(t.ajustement_perte)) > 0.0005
          ? `<div>Ajustement de perte : <b>${this._variation_prime(t.ajustement_perte)} DT</b></div>` : "")
        + `</details></td></tr>`;
    }).join("");
    const decision = info.decision_perte;
    dlg.fields_dict.repartition.$wrapper.html(`<p><b>${esc(commande)}</b> · TTC commande : <b>${montant(info.ttc)}</b></p>`
      + `<p>Où est comptée cette prime en ${esc(d.annee)} ?</p>`
      + `<div class="rp-table-wrap"><table class="rp-tbl rp-repartition-commande" style="table-layout:fixed;overflow-wrap:anywhere"><thead><tr><th style="width:24%;white-space:normal">Trimestre</th><th class="num" style="width:29%;white-space:normal">Prime comptée</th><th style="width:47%;white-space:normal">À suivre</th></tr></thead><tbody>${trimestres}</tbody></table></div>`
      + `<p style="margin-top:12px">Cumul compté dans les trimestres ouverts : <b>${montant(info.total_compte)}</b></p>`
      + (info.total_compte_tous_trimestres != null && Math.abs(Number(info.total_compte_tous_trimestres) - Number(info.total_compte)) > 0.0005 ? `<p>Tous trimestres : <b>${montant(info.total_compte_tous_trimestres)}</b></p>` : "")
      + `<div>${a_preciser(info)}</div>`
      + (decision ? `<p>${this._badge_decision_perte(decision, !!decision.bloquee)}</p>` : "")
      + ((info.trimestres || []).some((t) => t.calcul_arrete) ? '<p>Calcul courant ; le total validé reste celui de l’arrêté.</p>' : "")
      + '<p class="rp-muted" style="margin-top:12px">Montants courants après coefficient et décision sur les pertes, hors prime annuelle et versements. Chaque contribution de cette commande est comptée une seule fois. Les arrondis par commande peuvent créer un écart avec la synthèse.</p>');
  }

  async _dialog_decision_perte(commande) {
    const d = this._data;
    if (!d || !d.detail || !d.global || !d.peut_decider_pertes || !commande) return;
    const args = { employee: d.detail.employee, annee: d.annee, commande };
    const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
    const libelles = { ht_moins_perte: "Recalculer sur le HT moins la perte", annuler_prime: "Annuler la prime de la commande", deduire_perte: "Annuler la prime et déduire toute la perte" };
    let apercu = null, saving = false;
    const choisir = () => {
      if (!apercu) return;
      const choix = apercu.choix.find((c) => c.code === dlg.get_value("decision"));
      const trimestres = choix && (choix.trimestres || []).length > 1
        ? `<div class="rp-muted">${choix.trimestres.map((t) => `${esc(t.code)} : ${this._montant_connu(t.montant_avant)} → ${this._montant_connu(t.montant_apres)} DT (${this._variation_prime(t.variation)} DT)`).join("<br>")}</div>` : "";
      const mecanisme = choix && choix.code === "deduire_perte"
        ? `<p class="rp-muted">La prime de cette commande est annulée. La perte de ${this._montant_connu((apercu.perte || {}).montant)} DT est retirée en plus du total des primes.</p>` : "";
      dlg.fields_dict.effet.$wrapper.html(choix
        ? `<p><b>${esc(libelles[choix.code])}</b><br>Prime de cette commande après choix : <b>${this._montant_connu(choix.prime_cible)} DT</b><br>Total des primes : <b>${this._montant_connu(choix.total_primes_avant)} → ${this._montant_connu(choix.total_primes_apres)} DT</b><br>Variation du total : <b>${this._variation_prime(choix.variation_totale)} DT</b></p>${trimestres}${mecanisme}<p>Base annuelle apportée par cette commande : <b>${this._montant_connu(choix.base_annuelle)} DT HT</b><br>${(apercu.annuelle || {}).disponible === false ? "Prime annuelle : <b>Non applicable</b> (aucun barème défini)." : `Base annuelle totale après choix : <b>${this._montant_connu(choix.base_annuelle_apres)} DT HT</b><br>Prime annuelle totale après choix : <b>${this._montant_connu(choix.prime_annuelle_apres)} DT</b>`}</p><p class="rp-muted">Le choix s’applique à ${esc(apercu.employee_name || d.detail.employee_name)}.</p>`
        : '<p class="rp-muted">Choisissez le traitement de cette perte pour voir son effet.</p>');
      dlg.get_primary_btn().prop("disabled", saving || !choix || (apercu.periodes_bloquees || []).length > 0);
    };
    const dlg = new frappe.ui.Dialog({
      title: `Décision sur la perte — ${commande}`,
      size: "large",
      fields: [
        { fieldname: "apercu", fieldtype: "HTML", options: '<div role="status">Vérification en cours…</div>' },
        { fieldname: "manques_confirmes", fieldtype: "Check", hidden: 1,
          label: "J’ai vérifié les BL et les transferts et je confirme les manques retenus." },
        { fieldname: "decision", fieldtype: "Select", label: "Effet sur la prime", options: [""], reqd: 1, onchange: choisir },
        { fieldname: "effet", fieldtype: "HTML" },
        { fieldname: "remarque", fieldtype: "Small Text", label: "Motif (facultatif)" },
        { fieldname: "erreur", fieldtype: "HTML" },
      ],
      primary_action_label: "Enregistrer cette décision",
      primary_action: async (values) => {
        if (saving || !apercu || !apercu.empreinte || (apercu.periodes_bloquees || []).length ||
            !apercu.choix.some((c) => c.code === values.decision)) return;
        saving = true;
        dlg.get_primary_btn().prop("disabled", true);
        dlg.fields_dict.erreur.$wrapper.empty();
        try {
          await frappe.call({ method: "customization_app.decision_perte_prime.enregistrer", type: "POST",
            args: { ...args, decision: values.decision, empreinte: apercu.empreinte, remarque: (values.remarque || "").trim() } });
          dlg.hide();
          frappe.show_alert({ message: "Décision sur la perte enregistrée", indicator: "green" });
          await this._fetch();
        } catch (err) {
          apercu = null;
          dlg.fields_dict.erreur.$wrapper.html(`<div role="alert">${this._erreur_acces(err) ? "Vous n’avez pas accès à cette décision." : "Décision non confirmée. Fermez puis rouvrez cette fenêtre pour obtenir les montants à jour."}</div>`);
        } finally { saving = false; }
      },
    });
    dlg.show();
    dlg.get_primary_btn().prop("disabled", true);
    try {
      apercu = (await frappe.call({ method: "customization_app.decision_perte_prime.preparer", args })).message;
      const montant_valide = (v) => v != null && Number.isFinite(Number(v));
      const annuelle_disponible = (apercu && apercu.annuelle || {}).disponible !== false;
      if (!apercu || !apercu.empreinte || !Array.isArray(apercu.choix) ||
          Object.keys(libelles).some((code) => !apercu.choix.some((c) => c.code === code)) ||
          apercu.choix.some((c) => c.code === "deduire_perte" && Number(c.prime_cible) !== 0) ||
          apercu.choix.some((c) => ["deduction", "montant_avant", "montant_apres", "total_primes_avant", "total_primes_apres", "variation_totale", "prime_cible", "base_annuelle", ...(annuelle_disponible ? ["base_annuelle_apres", "prime_annuelle_apres"] : [])].some((champ) => !montant_valide(c[champ])) || !Array.isArray(c.trimestres) || c.trimestres.some((t) => ["montant_avant", "montant_apres", "variation"].some((champ) => !montant_valide(t[champ])))) ||
          ["prime_bloquee", "total_primes_actuel"].some((champ) => !montant_valide(apercu[champ])) ||
          ["ht_eligible", "perte", "base_reduite"].some((champ) => !montant_valide((apercu.calcul_reduit || {})[champ])) ||
          (annuelle_disponible && ["base_avant", "montant_avant"].some((champ) => !montant_valide((apercu.annuelle || {})[champ])))) throw new Error("Aperçu incomplet");
      const perte = apercu.perte || {}, bloquees = apercu.periodes_bloquees || [], calcul = apercu.calcul_reduit || {}, annuelle = apercu.annuelle || {};
      const pieces = Array.isArray(perte.pieces) ? perte.pieces : [];
      const routes = { "Payment Entry": "payment-entry", "Journal Entry": "journal-entry" };
      const sources = pieces.map((piece) => {
        const nom = typeof piece === "string" ? piece : piece.piece || piece.name;
        const route = routes[piece.piece_type || piece.doctype];
        return route && nom ? `<a href="/app/${route}/${encodeURIComponent(nom)}" target="_blank" rel="noopener">${esc(nom)}</a>` : esc(nom);
      }).filter(Boolean).join(" · ");
      dlg.fields_dict.apercu.$wrapper.html(`<p><b>${esc(apercu.employee_name || d.detail.employee_name)}</b> · ${esc(commande)} · ${esc(apercu.trimestre || "")} ${esc(d.annee)}</p>`
        + `<p>Perte enregistrée : <b>${this._montant_connu(perte.montant)} DT</b>${perte.jour ? ` · ${esc(frappe.datetime.str_to_user(perte.jour))}` : ""}${sources ? `<br>Pièces : ${sources}` : ""}</p>`
        + (flt(apercu.prime_bloquee) ? `<p>Prime bloquée, non comptée : <b>${this._montant_connu(apercu.prime_bloquee)} DT</b>.</p>` : "")
        + `<p>Total actuel des primes : <b>${this._montant_connu(apercu.total_primes_actuel)} DT</b>.</p>`
        + `<p>HT éligible moins perte : <b>max(0 ; ${this._montant_connu(calcul.ht_eligible)} − ${this._montant_connu(calcul.perte)}) = ${this._montant_connu(calcul.base_reduite)} DT HT</b>.</p>`
        + '<p>Les trois choix sont distincts et ne se cumulent pas. La base annuelle de cette commande reste nulle avant décision et pour les choix 2 et 3.</p>'
        + `<div class="rp-table-wrap"><table class="rp-tbl rp-perte-choix" style="table-layout:fixed"><thead><tr><th style="width:44%;white-space:normal">Choix</th><th class="num" style="width:22%;white-space:normal">Variation totale (DT)</th><th class="num" style="width:34%;white-space:normal">Total des primes après choix (DT)</th></tr></thead><tbody>${apercu.choix.filter((c) => libelles[c.code]).map((c) => `<tr><td>${esc(libelles[c.code])}<div class="rp-muted" style="font-size:11px">Prime commande : ${this._montant_connu(c.prime_cible)} DT<br>Base annuelle commande : ${this._montant_connu(c.base_annuelle)} DT HT</div></td><td class="num">${this._variation_prime(c.variation_totale)}</td><td class="num">${this._montant_connu(c.total_primes_apres)}</td></tr>`).join("")}</tbody></table></div>`
        + (annuelle_disponible ? `<p class="rp-muted">Hors cette commande : base annuelle ${this._montant_connu(annuelle.base_avant)} DT HT · prime annuelle ${this._montant_connu(annuelle.montant_avant)} DT.</p>` : '<p class="rp-muted">Prime annuelle : Non applicable (aucun barème défini).</p>')
        + (bloquees.length ? `<div role="alert"><b>Période déjà validée : décision indisponible</b><ul>${bloquees.map((p) => `<li>${esc(typeof p === "string" ? p : p.libelle || p.periode || p.name || "Période validée")}</li>`).join("")}</ul><p>La période concernée doit être rouverte avant de modifier ce montant.</p></div>` : "")
        + '<p class="rp-muted">Le choix, son auteur et sa date seront conservés dans l’historique.</p>');
      dlg.set_df_property("decision", "options", [{ label: "Choisir…", value: "" }, ...apercu.choix.filter((c) => libelles[c.code]).map((c) => ({ label: libelles[c.code], value: c.code }))]);
      dlg.set_df_property("decision", "read_only", bloquees.length > 0);
      const decision_actuelle = (apercu.decision_actuelle || {}).decision;
      const commande_bloquee = (d.detail.lignes || []).some((l) => l.commande === commande && this._perte_bloquee(l));
      await dlg.set_value("decision", !commande_bloquee && libelles[decision_actuelle] ? decision_actuelle : "");
      await dlg.set_value("remarque", (apercu.decision_actuelle || {}).remarque || "");
      choisir();
    } catch (err) {
      apercu = null;
      dlg.fields_dict.apercu.$wrapper.html(`<div role="alert">${this._erreur_acces(err) ? "Vous n’avez pas accès à cette décision." : "Aperçu indisponible. Fermez cette fenêtre puis réessayez."}</div>`);
    }
  }

  // Type d'une ligne de vente : retour déduit, nouveau client pro (avec son taux), entretien / réparation.
  _badges_ligne(l) {
    const b = [];
    const bloquee = this._perte_bloquee(l);
    const annulee = !bloquee && this._prime_annulee(l.decision_perte);
    const part_unique = (!l.regroupement_perte || (l.regroupement || {}).nb_lignes <= 1)
      && !(Number((l.prime_accordee_automatiquement || {}).prime) > 0);
    if (bloquee) b.push('<span class="rp-badge attente">Prime bloquée · décision direction</span>');
    const etat = l.etat_calcul || ((l.a_verifier || []).length ? "a_verifier" : null);
    const attente_avec_solde = this._vente_en_attente(l) && l.attente.etat !== "reportee"
      && (etat !== "a_verifier" || this._attente_vente_detaillee(l)) && l.dette && !l.retour && !l.perte;
    if (l.dette_paiement && !attente_avec_solde && !bloquee) b.push(`<span class="rp-badge dette">Dette · ${this._montant_connu(l.dette_paiement.montant)} DT</span><div class="rp-attend">${frappe.utils.escape_html(l.dette_paiement.libelle || "Dette chez Aramex — non comptée dans la prime")}</div>`);
    if (l.sans_prime && !bloquee) b.push(`<span class="rp-badge">Sans prime</span><div class="rp-attend">${frappe.utils.escape_html(l.sans_prime.motif || "Commande sans montant éligible à la prime")}</div>`);
    if (!bloquee && !annulee && l.type !== "Retour Aramex" && etat && (!l.sans_prime || etat === "a_verifier")) {
      const titre = (l.a_verifier || []).map((a) => a.motif || a.code || "À vérifier").join(" · ");
      const texte = { calculee: "Prime calculée", attente: "Prime en attente", a_verifier: "Prime à vérifier" }[etat];
      if (texte && !(etat === "attente" && l.attente)) b.push(`<span class="rp-badge${etat === "calculee" ? "" : " attente"}" title="${frappe.utils.escape_html(titre)}">${texte}</span>`);
    }
    if (l.decision_perte) b.push(this._badge_decision_perte(l.decision_perte, bloquee));
    else if (l.type === "Perte") b.push(`<span class="rp-badge retour" title="Perte de non paiement de ${this._fmt(l.perte.montant)} passée le ${frappe.datetime.str_to_user(l.perte.jour)} : la vente sort de la prime">Vente non payée</span>`);
    else if (l.retour) b.push(`<span class="rp-badge retour">${l.type === "Retour Aramex" ? "Retour Aramex" : "Retour"}</span>`);
    else if (l.perte) b.push(`<span class="rp-badge perdue" title="Perte de non paiement de ${this._fmt(l.perte.montant)} : sa prime est retirée le ${frappe.datetime.str_to_user(l.perte.jour)}">Non payée · retirée le ${frappe.datetime.str_to_user(l.perte.jour)}</span>`);
    else if (l.type) b.push(`<span class="rp-badge">${l.type}</span>`);
    const pp = !l.retour && !l.perte ? l.paiement : null;
    const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
    const date = (v) => v ? frappe.datetime.str_to_user(v) : "date à vérifier";
    // La synthèse reprend la part livrée la plus en retard ; chaque BL garde son propre délai dans le détail.
    const depuis = pp && pp.depart ? `la livraison du ${date(pp.depart)}` : "chaque livraison";
    if (pp?.etat === "suivi_facture") b.push('<span class="rp-badge attente">Délai suivi sur la facture</span>');
    if (pp && pp.etat === "hors") {
      const regle = pp.type_profil === "tiers"
        ? `${pp.libelle_profil || "Trois échéances"} : 1/3, 1/3, puis solde à ${(pp.delais_tranches || []).join(" / ")} jours depuis ${pp.depart_delai === "fin_mois" ? "la fin du mois de chaque livraison" : "chaque livraison"}. Le détail distingue les échéances de chaque BL.`
        : `${pp.accord ? "Accord de paiement avec ce client" : `Règle du groupe ${pp.groupe || ""}`} : ${Number(pp.jours_dette) || 0} jours pour la remise du chèque ou de la traite après ${depuis}`
        + (pp.limite ? `, jusqu’au ${date(pp.limite)}` : "")
        + (pp.limite_banque ? ` ; reçu en banque au plus tard le ${date(pp.limite_banque)}` : "")
        + ". Retard maximal des parts livrées ; le détail distingue chaque BL.";
      b.push(`<span class="rp-badge hors" title="${esc(regle)}">Hors règle${pp.montant_hors !== undefined ? ` · ${this._fmt(pp.montant_hors)}` : ""} · ${pp.motif === "impaye" ? "impayé" : `${Number(pp.retard) || 0} j max.`}</span>`);
    } else if (pp && pp.etat === "retard") {
      b.push(pp.type_profil === "tiers"
        ? `<span class="rp-badge tard" title="${esc(pp.libelle_profil || "Échéances du profil de paiement")}">Retard constaté · ${Number(pp.retard) || 0} j</span>`
        : pp.motif === "banque_tard"
        ? `<span class="rp-badge tard" title="${esc(`Chèque ou traite entré en banque après le ${date(pp.limite_banque)} (${Number(pp.jours_echeance) || 0} jours après ${depuis})`)}">Chèque / traite tardif · ${Number(pp.retard) || 0} j</span>`
        : `<span class="rp-badge tard" title="${esc(`Réglée après le ${date(pp.limite)} (${Number(pp.jours_dette) || 0} jours après ${depuis})`)}">Payée en retard · ${Number(pp.retard) || 0} j</span>`);
    }
    if (this._rapprochement_a_verifier(pp)) b.push('<span class="rp-badge attente" title="Montant à attribuer ou livraison à vérifier : aucun délai fiable n’est calculé sur cette part">À rapprocher</span>');
    if (pp && (pp.etat === "non_livree" || Number((pp.ventilation || {}).non_livree) > 0.0005)) b.push('<span class="rp-badge attente" title="Le délai commence à la livraison : cette part n’est pas encore livrée">Dette non livrée</span>');
    if (pp && pp.etat === "sous_seuil") b.push('<span class="rp-badge attente" title="Solde encore ouvert, sous le seuil d’alerte : ce statut ne signifie pas que la vente est payée">Sous le seuil d’alerte</span>');
    if (pp && pp.accord && pp.etat !== "ok" && pp.type_profil !== "facture") b.push(`<span class="rp-badge accord" title="${esc(pp.type_profil === "tiers" ? `Accord : ${pp.libelle_profil || "trois échéances"}, 1/3, 1/3, solde à ${(pp.delais_tranches || []).join(" / ")} jours depuis ${pp.depart_delai === "fin_mois" ? "la fin du mois de chaque livraison" : "chaque livraison"}` : `Ce client a un accord : ${Number(pp.jours_dette) || 0} jours pour la remise du chèque ou de la traite à partir de chaque livraison${pp.jours_echeance ? `, ${Number(pp.jours_echeance)} jours pour la réception en banque` : ""}`)}">Accord</span>`);
    const pc = (x) => `${flt(100 * x, 1)} %`;
    if (!bloquee && !annulee && part_unique && l.complement) {
      const declencheur = { livraison: "à la livraison", reglement: "au règlement", livraison_et_reglement: "après livraison et règlement" }[l.complement.declencheur];
      b.push(declencheur
        ? `<span class="rp-badge paye" title="Part de prime effectivement comptée selon les montants livrés et les règlements prouvés. Cette date n’indique pas un nouvel encaissement.">${l.reportee_de ? `Vente de ${l.reportee_de} · ` : ""}Prime débloquée ${declencheur} · comptée le ${frappe.datetime.str_to_user(l.complement.payee_le)} · ${String(flt(100 * l.complement.part, 2)).replace(".", ",")} %</span>`
        : `<span class="rp-badge paye" title="Vente livrée le ${frappe.datetime.str_to_user(l.date_vente)} : règlement de ${this._fmt(l.complement.montant)} DT retenu pour cette part de prime (${pc(l.complement.part)}). La date de calcul ne précède jamais la livraison ; la réception figure dans le détail des règlements.">${l.reportee_de ? `Vente de ${l.reportee_de} · ` : ""}Comptée le ${frappe.datetime.str_to_user(l.complement.payee_le)} · ${pc(l.complement.part)}</span>`);
    } else if (!bloquee && !annulee && part_unique && l.part_payee) {
      b.push(l.part_payee.declencheur
        ? `<span class="rp-badge paye" title="Part de prime effectivement acquise selon les montants livrés et les règlements prouvés.">${l.reportee_de ? `Vente de ${l.reportee_de} · ` : ""}Part de prime comptée : ${String(flt(100 * l.part_payee.part, 2)).replace(".", ",")} %${l.payee_le ? ` · comptée le ${frappe.datetime.str_to_user(l.payee_le)}` : ""}</span>`
        : `<span class="rp-badge paye" title="${this._fmt(l.part_payee.montant)} DT de règlements retenus pour cette part de prime. La date de calcul ne précède jamais la livraison ; les dates de réception figurent dans le détail.">${l.reportee_de ? `Vente de ${l.reportee_de} · ` : ""}Comptée à ${pc(l.part_payee.part)}${l.payee_le ? ` · comptée le ${frappe.datetime.str_to_user(l.payee_le)}` : ""}</span>`);
    } else if (!bloquee && !annulee && part_unique && l.reportee_de && !l.retour) {
      b.push(`<span class="rp-badge paye" title="Date de calcul de la prime, jamais avant la livraison. La date de réception du règlement figure dans le détail.">Vente de ${l.reportee_de} · comptée le ${frappe.datetime.str_to_user(l.payee_le)}</span>`);
    } else if (!bloquee && !annulee && part_unique && l.payee_le && !l.retour) {
      b.push(`<span class="rp-badge paye" title="Date de calcul de la prime, jamais avant la livraison. La date de réception du règlement figure dans le détail.">Comptée le ${frappe.datetime.str_to_user(l.payee_le)}</span>`);
    }
    if (bloquee) {
      // Les montants antérieurs sont visibles comme bloqués dans les colonnes ; aucune attente supplémentaire.
    } else if (l.attente && l.attente.etat === "reportee") {
      b.push(`<span class="rp-badge attente" title="Part de prime (${this._fmt(l.attente.prime)}) comptée le ${frappe.datetime.str_to_user(l.attente.payee_le)} ; la réception du règlement est détaillée séparément.">Solde compté en ${l.attente.annee}</span>`);
    } else if (l.attente && l.retour) {
      b.push(`<span class="rp-badge attente" title="La vente attend une partie de son paiement : ce retour ne reprend que sur la part déjà comptée">Vente en attente</span>`);
    } else if (this._attente_vente_detaillee(l)) {
      const motifs = [];
      if (flt(l.attente.prime_livraison) > 0.0005) motifs.push("livraison");
      if (flt(l.attente.prime_reglement) > 0.0005) motifs.push("règlement");
      if (motifs.length) b.push(`<span class="rp-badge attente">Prime en attente · ${motifs.join(" et ")}${attente_avec_solde ? ` · reste client : ${this._montant_connu(l.dette.montant)} DT` : ""}</span>`);
      if (l.attente.etat === "a_verifier" && etat !== "a_verifier") b.push('<span class="rp-badge attente">Prime à vérifier</span>');
    } else if (l.attente && l.attente.etat === "a_verifier") {
      if (etat !== "a_verifier") b.push('<span class="rp-badge attente">Prime à vérifier</span>');
    } else if (attente_avec_solde) {
      b.push(`<span class="rp-badge attente" title="La part de prime (${this._montant_connu(l.attente.prime)} DT) attend la réception du règlement, jamais avant la livraison. Le reste client correspond au solde ouvert aujourd’hui.">Prime en attente · reste client : ${this._montant_connu(l.dette.montant)} DT</span>`);
    } else if (l.attente) {
      b.push(`<span class="rp-badge attente" title="${l.attente.du ? `${this._fmt(l.attente.du)} DT restent dus` : `Échéance du ${frappe.datetime.str_to_user(l.attente.prevue_le)} pas encore reçue`} : leur part de prime (${this._fmt(l.attente.prime)}) attend la réception du règlement, jamais avant la livraison">Prime en attente${l.attente.part < 0.9995 ? ` · ${pc(l.attente.part)}` : ""}</span>`);
    }
    if (l.dette && !l.retour && !l.perte && !attente_avec_solde) {
      b.push(`<span class="rp-badge dette" title="${esc(`Solde comptable ouvert : ${(l.dette.natures || []).join(", ")}${l.attente || bloquee ? "" : " ; la prime de cette vente reste comptée"}`)}">Solde client · ${this._montant_connu(l.dette.montant)} DT</span>`);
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
    if (pp && pp.ventilation) b.push(this._ventilation_dette_html(pp.ventilation, pp.rapprochement_ignore));
    b.push(this._preuves_ligne(l));
    return b.join(" ");
  }

  _preuves_ligne(l) {
    const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
    const p = l.preuves_paiement || {}, anomalies = l.a_verifier || [], tolerance = l.tolerance_paiement, dette = l.dette_paiement, ecart = l.ecart_ignore;
    if (!anomalies.length && !(p.reglements || []).length && !(p.regularisations || []).length && !(p.dettes || []).length && !tolerance && !dette && !ecart) return "";
    const routes = { "Sales Order": "sales-order", "Sales Invoice": "sales-invoice", "Delivery Note": "delivery-note", "Payment Entry": "payment-entry", "Journal Entry": "journal-entry" };
    const piece = (preuve) => {
      const pr = preuve || {}, route = routes[pr.doctype];
      if (typeof pr === "string") return esc(pr);
      if (!pr.piece) return "Pièce à identifier";
      return route ? `<a href="/app/${route}/${encodeURIComponent(pr.piece)}" target="_blank" rel="noopener">${esc(pr.piece)}</a>` : esc(pr.piece);
    };
    const ventilation = (pr) => {
      const v = pr.ventilation;
      if (!v) return "";
      const methode = { prorata_facture: "Répartition selon le TTC des lignes facturées", affectation_explicite: "Affectation explicite" }[v.methode] || "Répartition du règlement";
      const pourcentage = v.pourcentage > 0 && v.pourcentage < 0.01 ? "< 0,01" : flt(v.pourcentage, 2);
      return `<div>${methode}${v.facture ? ` · facture ${piece({ doctype: "Sales Invoice", piece: v.facture })}` : ""}<br>Part du règlement affectée${v.commande ? ` à ${piece({ doctype: "Sales Order", piece: v.commande })}` : " à cette commande"} : ${this._montant_connu(v.montant_affecte)} DT${v.pourcentage != null ? ` (${esc(pourcentage)} %)` : ""}<br>Couverture de la commande calculée sur les lignes facturées.</div>`;
    };
    const types = { especes: "Espèces", cheque: "Chèque", traite: "Traite", virement: "Virement", retenue_source: "Retenue à la source", compensation: "Compensation", dette_aramex: "Dette" };
    const reglements = (ls, regularisation = false) => `<ul>${ls.map((r) => {
      const pr = r.preuve || {}, source = pr.source_date_reception;
      if (r.type === "dette_aramex") return `<li><b>Dette · ${this._montant_connu(r.montant)} DT</b> · ${piece(pr)}<div>${esc(r.libelle || "Dette chez Aramex — non comptée dans la prime")}</div>${r.jour ? `<div>Dette enregistrée le ${esc(frappe.datetime.str_to_user(r.jour))}</div>` : ""}${ventilation(pr)}</li>`;
      const initiale = ["creation_initiale", "historique", "conservee"].includes(source);
      const reception = pr.date_reception || (!pr.date_encaissement ? r.jour : null);
      const date = reception ? esc(frappe.datetime.str_to_user(reception)) : "à vérifier";
      const date_reception = reception
        ? `${regularisation ? "Régularisation datée du" : source === "historique" ? "Enregistrement retrouvé le" : initiale ? "Enregistrement initial le" : "Règlement reçu le"} ${date}${initiale && !regularisation ? " — date retenue pour la réception" : ""}`
        : regularisation ? "Date de régularisation à vérifier" : source === "historique" ? "Date de l’enregistrement retrouvé à vérifier" : initiale ? "Date d’enregistrement initial à vérifier" : "Date de réception à vérifier";
      const origine = pr.origine_reception && pr.origine_reception !== pr.piece ? `<div>${source === "historique" ? "Référence retrouvée" : "Référence de réception d’origine"} : ${esc(pr.origine_reception)}</div>` : "";
      return `<li><b>${esc(types[r.type] || r.type || "Règlement")} · ${this._montant_connu(r.montant)}</b> · ${piece(pr)}`
        + `<div>${date_reception}</div>`
        + (pr.date_encaissement ? `<div>Encaissé en banque le ${esc(frappe.datetime.str_to_user(pr.date_encaissement))} — aucune deuxième prime.</div>` : "")
        + (source === "historique" ? "<div>Premier enregistrement retrouvé dans l’historique.</div>" : source === "conservee" ? "<div>Date de réception conservée lors de l’encaissement.</div>" : "")
        + (pr.note_reception ? `<div>Note sur les dates : ${esc(pr.note_reception)}</div>` : "")
        + origine + ventilation(pr) + `</li>`;
    }).join("")}</ul>`;
    return `<details class="rp-preuves"><summary>${anomalies.length ? `Contrôler ${anomalies.length} point(s)` : tolerance || dette || (p.dettes || []).length ? "Consulter le détail du calcul" : "Consulter les règlements retenus"}</summary>`
      + (l.commande ? `<div>Commande : ${piece({ doctype: "Sales Order", piece: l.commande })}</div>` : "")
      + (ecart ? `<p>Écart de règlement ignoré : ${this._montant_connu(ecart.montant)} DT (inférieur à ${this._montant_connu(ecart.seuil)} DT). ${this._perte_bloquee(l) ? "Le blocage par perte reste applicable." : "Prime calculée inchangée."}</p>` : "")
      + (anomalies.length ? `<p>Un montant à vérifier n’est pas considéré comme impayé pour cette seule raison. Sa prime attend le contrôle des pièces.</p><ul>${anomalies.map((a) => `<li><b>${esc(a.motif || a.code || "Attribution à vérifier")}</b>${a.montant != null ? ` · montant concerné ${this._montant_connu(a.montant)}` : ""}${(a.preuves || []).length ? `<div>Pièces : ${a.preuves.map(piece).join(" · ")}</div>` : ""}</li>`).join("")}</ul>` : "")
      + ((p.reglements || []).length ? `<b>Règlements reçus identifiés</b>${reglements(p.reglements)}` : "")
      + ((p.dettes || []).length ? `<b>Dettes non comptées dans la prime</b>${reglements(p.dettes)}` : dette ? `<p><b>Dette · ${this._montant_connu(dette.montant)} DT</b><br>${esc(dette.libelle || "Dette chez Aramex — non comptée dans la prime")}${(dette.pieces || []).length ? `<br>Pièces : ${dette.pieces.map(piece).join(" · ")}` : ""}</p>` : "")
      + (tolerance ? `<p><b>Petit solde toléré pour la prime : ${this._montant_connu(tolerance.montant)}</b>${tolerance.jour ? ` · ${esc(frappe.datetime.str_to_user(tolerance.jour))}` : ""}<br>${esc(tolerance.libelle || "Petit solde de dette connu toléré pour la prime, sans encaissement.")}</p>` : "")
      + ((p.regularisations || []).length ? `<b>Régularisations identifiées</b>${reglements(p.regularisations, true)}` : "") + `</details>`;
  }

  _rapprochement_a_verifier(paiement) {
    return !!paiement && !paiement.rapprochement_ignore
      && (paiement.etat === "a_rapprocher" || Number((paiement.ventilation || {}).a_rapprocher) > 0.0005);
  }

  _ventilation_dette_html(v, ecart_ignore) {
    const esc = (x) => frappe.utils.escape_html(x == null ? "" : String(x));
    const jour = (x) => x ? esc(frappe.datetime.str_to_user(x)) : "—";
    const lien = (route, nom) => nom ? `<a href="/app/${route}/${esc(encodeURIComponent(nom))}" target="_blank" rel="noopener">${esc(nom)}</a>` : "—";
    const methodes = { reference_bl: "Référence BL explicite", facture_bl: "Facture liée au BL", bl_unique: "Seul BL de la commande", fifo: "FIFO — livraisons les plus anciennes" };
    const lots = (v.livraisons || []).map((l) => {
      const s = l.situation;
      const etat = !s ? "Règle non évaluée" : s.etat === "hors"
        ? (s.motif === "impaye" ? "Hors règle · impayé" : `Hors règle · ${Number(s.retard) || 0} j`)
        : ({ suivi_facture: "Délai suivi sur la facture", couverte: "Échéances couvertes", delai: "Délai en cours", ok: s.type_profil === "tiers" ? "Couverture constatée" : "Réglée dans le délai", retard: s.type_profil === "tiers" ? "Retard constaté" : "Réglée en retard", a_rapprocher: "À rapprocher", non_livree: "Non livrée", sous_seuil: "Sous le seuil d’alerte" })[s.etat] || "À vérifier";
      const limites = s && s.type_profil === "tiers" ? (s.echeances || []).map((e,i) => {
        const montant = s.echeances_fiables && e.montant_restant != null ? this._fmt(e.montant_restant) + " DT" : "à vérifier";
        const statut = ({couverte:"Échéance couverte",delai:"Délai en cours",hors:"À régulariser",a_rapprocher:"À vérifier",sous_seuil:"Petit solde à régler"})[e.etat] || "À vérifier";
        return `${i === 2 ? "Solde" : "1/3"} : ${jour(e.limite)} · reste ${esc(montant)} · ${esc(statut)}`;
      }).join("<br>") || "Échéances à vérifier" : s ? [s.limite ? `Chèque ou traite à remettre : ${jour(s.limite)}` : "", s.limite_banque ? `Banque : ${jour(s.limite_banque)}` : ""].filter(Boolean).join(" · ") : "";
      return `<div style="padding:6px 0;border-top:1px solid #e2e8f0">${lien("delivery-note", l.bl)} · ${jour(l.jour)} : <b>${this._fmt(l.montant)} DT</b>
        <br>${esc(l.nature || "")}${l.piece ? ` · ${esc(l.piece)}` : ""} · ${esc(methodes[l.methode] || l.methode || "À vérifier")}
        ${l.preuve ? `<br><span class="rp-muted">${esc(l.preuve)}</span>` : ""}
        <br>${esc(etat)}${limites ? `<br>${limites}` : ""}</div>`;
    }).join("");
    const anomalies = (ecart_ignore && (v.anomalies || []).length ? '<div class="rp-muted" style="margin-top:4px">Détail de l’écart ignoré</div>' : "")
      + (v.anomalies || []).map((a) => `<div${ecart_ignore ? ' class="rp-muted"' : ""} style="margin-top:4px${ecart_ignore ? "" : ";color:#92400e"}">${esc(a)}</div>`).join("");
    return `<details style="margin-top:5px;font-size:11px;white-space:normal"><summary style="cursor:pointer">Dette livrée : <b>${this._fmt(v.livree)}</b> · détail BL</summary>
      <div style="min-width:290px;max-width:460px;padding:6px 0">Solde comptable analysé : ${this._fmt(v.total)} DT<br>
        Livrée : ${this._fmt(v.livree)} · non livrée : ${this._fmt(v.non_livree)} · ${ecart_ignore ? "écart ignoré" : "à rapprocher"} : ${this._fmt(v.a_rapprocher)} DT
        ${ecart_ignore ? `<div class="rp-muted" style="margin:5px 0">Écart de ventilation ignoré : ${this._montant_connu(ecart_ignore.montant)} DT (inférieur à ${this._montant_connu(ecart_ignore.seuil)} DT). Le solde comptable reste inchangé.</div>` : ""}
        <div class="rp-muted" style="margin:5px 0">Chaque BL suit le départ de délai prévu par son profil : livraison ou fin du mois de livraison. Les parts non livrées ou à rapprocher n’ont pas de délai fiable calculé. Les espèces sont encaissées à leur réception.</div>
        ${anomalies}${lots || '<div class="rp-muted">Aucune dette attribuée à une livraison.</div>'}</div></details>`;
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
    if (this._droits_inconnus(det, a)) return `<div class="rp-kpi annuelle"><div class="k-lbl">Prime de fin d’année ${d.annee}</div><div class="k-val">${this._indet()}</div>${this._validation_bloc("Annuelle", a, d)}<div class="k-line"><span>Versements enregistrés</span><b>${this._fmt(a.verse)}</b></div><div class="k-line"><span>Solde</span>${this._indet(true)}</div></div>`;
    const pct = (v) => `${flt(v, 3)} %`;
    const stock = a.ecarts_stock;
    const enAttente = stock && stock.montant == null;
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
      : ech.length === 1 ? `Versement prévu en <b>${this._mois(ech[0].mois)}</b>, en une fois`
        : `Versements prévus sur <b>${ech.length} mois</b>, de ${this._mois(ech[0].mois)} à ${this._mois(ech[ech.length - 1].mois)}`;
    const echeances = ech.map((e) =>
      `<div class="k-line tranche"><span>${flt(e.reste) <= 0.0005 ? "✅" : flt(e.verse) ? "◐" : "▫️"} ${this._mois(e.mois)}</span><span>${this._fmt(e.montant)}${flt(e.verse) && flt(e.reste) > 0.0005 ? ` <span class="rp-muted">(versé ${this._fmt(e.verse)})</span>` : ""}</span></div>`).join("");
    const regle = r.seuil_bas
      ? `<div class="k-line rp-muted" style="white-space:normal"><span>Règle : en janvier si elle fait moins de ${this._fmt(r.seuil_bas)} ; sur ${r.mois_moyen} mois jusqu’à ${this._fmt(r.seuil_haut)} ; sur ${r.mois_haut} mois au-dessus.</span></div>` : "";
    const paiement = ech.length
      ? `<div class="k-line" style="margin-top:8px;border-top:1px dashed #f3d9a4;padding-top:6px"><span>${quand}</span></div>
         ${echeances}
         <div class="k-line"><span>Versements enregistrés</span><b>${this._fmt(a.verse)}</b></div>
         <div class="k-line"><span>Solde</span>${this._reste(a.reste)}</div>${regle}`
      : `<div class="k-line rp-muted" style="margin-top:8px"><span>Rien à payer pour l’instant.</span></div>${regle}`;
    return `<div class="rp-kpi annuelle">
        <div class="k-lbl">Prime de fin d’année ${d.annee}</div>
        <div class="k-val">${enAttente && !a.montant ? "En attente" : this._fmt(a.montant)}</div>
        ${this._validation_bloc("Annuelle", a, d)}
        <div class="k-line rp-muted"><span>année du 1er janvier au 31 décembre · à part des trimestres · hors coefficient</span></div>
        ${a.bareme ? `<div class="k-line rp-muted"><span>Barème « ${frappe.utils.escape_html(a.bareme)} »</span></div>` : ""}
        ${(a.tranches || []).length ? `<div class="k-line"><span>${a.base ? frappe.utils.escape_html(a.base.libelle.charAt(0).toUpperCase() + a.base.libelle.slice(1)) : "Ventes HT de l’année"}</span><b>${this._fmt(a.total_ht)}</b></div>
        ${a.base?.bl_au_cout_sortie ? `<div class="k-line rp-muted"><span>Sorties ${this._fmt(a.base.sorties)} DT · retours ${this._fmt(a.base.retours)} DT</span></div>`
          : a.base?.hall != null ? `<div class="k-line rp-muted"><span>Hall ${this._fmt(a.base.hall)} · Aramex ${this._fmt(a.base.aramex)}</span></div>` : ""}
        <div class="k-line rp-muted"><span>${a.base ? frappe.utils.escape_html(a.base.note) : "hors main-d’œuvre et livraison"} · ${a.sur_tout_le_total ? "% sur tout le total" : "% sur la part dans la tranche"}</span></div>
        ${tranches}
        ${suite}` : ""}
        ${stock?.precision_stock ? `<div class="k-line"><span>Prime sur le volume des BL</span><b>${this._fmt(a.montant_tranches)} DT</b></div>
          <div class="k-line"><span>Bonus de précision</span><b>${enAttente ? "En attente" : "+" + this._fmt(stock.bonus) + " DT"}</b></div>
          <div class="k-line"><span>Déduction sur les manques · 1 %</span><b>${enAttente ? "En attente" : "−" + this._fmt(stock.deduction) + " DT"}</b></div>
          <div class="k-line rp-muted"><span>${enAttente ? frappe.utils.escape_html(stock.attente) : "Surplus " + this._fmt(stock.surplus) + " DT + manques " + this._fmt(stock.manques) + " DT = " + pct(stock.taux) + " de la valeur gérée"}</span></div>
          <div class="k-line rp-muted"><span>${stock.paliers.map(p => "≤ " + pct(p.seuil) + " → " + this._fmt(p.montant) + " DT").join(" · ")} · au-delà → 0 DT de bonus</span></div>
          ${stock.scenarios?.length ? `<details class="rp-preuves"><summary>Scénarios au volume actuel (DT)</summary>
            <table><thead><tr><th>Surplus</th><th>Manques</th><th>Bonus</th><th>Déduction</th><th>Prime annuelle</th></tr></thead>
            <tbody>${stock.scenarios.map(s => "<tr>" + [s.surplus,s.manques,s.bonus,s.deduction,s.annuelle].map(v => "<td>" + this._fmt(v) + "</td>").join("") + "</tr>").join("")}</tbody></table></details>` : ""}
          ${stock.preuves?.length ? `<details class="rp-preuves"><summary>Écarts de quantité retenus · ${stock.preuves.length} lignes</summary>
            <table><thead><tr><th>Article</th><th>Inventaire</th><th>Réconciliation</th><th>Écart retenu (DT)</th></tr></thead>
            <tbody>${stock.preuves.map(l => `<tr><td>${frappe.utils.escape_html(l.article)}</td><td>${frappe.utils.escape_html(l.inventaire)}</td><td><a href="/app/stock-reconciliation/${encodeURIComponent(l.piece)}">${frappe.utils.escape_html(l.piece)}</a></td><td>${this._fmt(l.valeur)}${l.justifie ? "<small> · justifié " + this._fmt(l.justifie) + "</small>" : ""}</td></tr>`).join("")}</tbody></table></details>` : ""}`
        : stock ? `<div class="k-line"><span>Prime annuelle de stock</span><b>${enAttente ? "En attente" : this._fmt(stock.montant) + " DT"}</b></div>
          <div class="k-line rp-muted"><span>${frappe.utils.escape_html(stock.libelle)} · ${enAttente ? frappe.utils.escape_html(stock.attente) : pct(stock.taux)}</span></div>
          <div class="k-line rp-muted"><span>${stock.paliers.map(p => "≤ " + pct(p.seuil) + " → " + this._fmt(p.montant) + " DT").join(" · ")} · au-delà → 0 DT</span></div>` : ""}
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
  async _evaluer_employe() {
    const d = this._data;
    if (!d || !d.global) return;
    const { message: employes } = await frappe.call({method: "customization_app.comportements.employes_a_evaluer"});
    if (this._data !== d) return;
    const choix = employes.map(e => ({value: e.name, label: e.employee_name + " · " + e.name}));
    frappe.prompt({fieldname: "employee", fieldtype: "Autocomplete", label: "Employé",
      options: choix, reqd: 1, default: d.detail?.employee}, async ({ employee }) => {
      const employe = employes.find(e => e.name === employee);
      if (!employe) { frappe.msgprint("Sélectionnez un employé dans la liste."); return; }
      await frappe.require("/assets/customization_app/js/suivi_toile.js");
      const dlg = new frappe.ui.Dialog({title: `Comportements · ${frappe.utils.escape_html(employe.employee_name)} · ${d.annee}`,
        size: "large", fields: [{fieldtype: "HTML", fieldname: "graphique"}]});
      const toile = new window.ToileComportements(dlg.fields_dict.graphique.$wrapper, {
        apres_coefficient: () => this._fetch(),
        apres_note: () => {
          if (this._data?.detail?.employee === employee && this._data.annee === d.annee) this._render_toile(this._data.detail, d);
        },
      });
      dlg.show();
      await toile.ouvrir(employee, d.annee);
    }, "Évaluer un employé", "Afficher");
  }

  async _render_toile(det, d) {
    const $c = this.$root.find("#rp-card-toile");
    if (!$c.length) return;                               // ancien gabarit encore en cache : pas de carte
    const request = this._request;
    try {
      await frappe.require("/assets/customization_app/js/suivi_toile.js");
      if (request !== this._request || !window.ToileComportements) return;
      if (!this._toile) this._toile = new window.ToileComportements($c, { apres_coefficient: () => this._fetch() });
      await this._toile.ouvrir(det.employee, d.annee);
    } catch (err) {
      if (request === this._request) $c.text("Les appréciations sont momentanément indisponibles.").show();
    }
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
    if (!this._data || !this._data.detail) return false;
    const request = ++this._simu_request, context = this._request;
    const det = this._data.detail, $z = this.$root.find("#rp-simu");
    const args = { employee: det.employee };
    if (saisie) Object.assign(args, saisie);
    let r;
    $z.find("#rp-simu-resultat").text("Simulation en cours…");
    try { r = (await frappe.call({ method: "customization_app.rapport_prime.simuler", args })).message; }
    catch (err) {
      if (request === this._simu_request && context === this._request) {
        $z.show();
        if (!$z.find("#rp-simu-resultat").length) $z.html('<div id="rp-simu-resultat"></div>');
        $z.find("#rp-simu-resultat").attr("role", "alert").text(this._erreur_acces(err) ? "Vous n’avez pas accès à cette simulation." : "Simulation indisponible. Réessayez après avoir vérifié votre connexion.");
      }
      return false;
    }
    if (request !== this._simu_request || context !== this._request || !this._data || !this._data.detail || this._data.detail.employee !== r.employee) return false;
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
    return true;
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
    const a_obj = ["Stock & achats", "Relation client"].includes(det.mode) || !!flt(objectifs);
    const nb = [];
    if (a_ventes && commandes !== undefined) nb.push(`${commandes} commande${commandes > 1 ? "s" : ""}`);
    if (a_mo && taches !== undefined) nb.push(`${taches} tâche${taches > 1 ? "s" : ""}`);
    if (a_cons && machines !== undefined) nb.push(`${flt(machines, 2)} machine${machines > 1 ? "s" : ""}`);
    let h = nb.length ? `<div class="k-line"><span>${nb.join(" · ")}</span></div>` : "";
    if ([a_ventes, a_mo, a_cons, a_obj].filter(Boolean).length > 1) {
      if (a_ventes) h += `<div class="k-line rp-muted"><span>dont ventes</span><span>${this._fmt(vente)}</span></div>`;
      if (a_mo) h += `<div class="k-line rp-muted"><span>dont main-d'œuvre</span><span>${this._fmt(mo)}</span></div>`;
      if (a_obj) h += `<div class="k-line rp-muted"><span>dont ${det.mode === "Relation client" ? "relation client" : "stock &amp; achats"}</span><span>${this._fmt(flt(objectifs))}</span></div>`;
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
        // D'où vient le délai (10/12/2026) : la clôture de la tâche « Construction », une machine construite d'avance, ou la livraison.
        const mesure = m.mesure_delai === "tache"
          ? ` <span class="rp-muted" title="De la commande à la fin de la construction : ${esc(m.tache_construction || "")} close le ${frappe.datetime.str_to_user(m.fin_construction)}">🔧</span>`
          : m.mesure_delai === "stock"
            ? ` <span class="rp-badge" title="Construite d’avance pour le stock (${esc(m.tache_construction || "")}, finie le ${frappe.datetime.str_to_user(m.fin_construction)}) : prête à la commande">prête en stock</span>`
            : m.jours === null || m.jours === undefined ? "" : ' <span class="rp-muted" title="Pas de tâche « Construction » close : délai compté jusqu’à la livraison">jusqu’à la livraison</span>';
        const delai = m.jours === null || m.jours === undefined ? '<span class="rp-muted">sans commande</span>'
          : m.sans_degression ? `${m.jours} j <span class="rp-muted" title="La baisse selon le délai ne compte qu’à partir des livraisons du ${frappe.datetime.str_to_user((det.construction || d.construction || {}).degression_depuis)}">→ 100 % (délai non appliqué)</span>`
          : `${m.jours} j <b style="color:${couleur}">→ ${pct} %</b>${mesure}`;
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
  // selon le nombre de jours entre la commande et la fin de la construction (à défaut la livraison). Les familles aux mêmes délais partagent une courbe.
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
      ? "<b>Délais de la prime de construction</b> : part de la prime selon le nombre de jours entre la commande et la fin de la construction (à défaut la livraison)."
      : degression_depuis > aujourdhui
        ? `<b>Délais appliqués à partir du ${frappe.datetime.str_to_user(degression_depuis)}</b> : part de la prime selon le nombre de jours entre la commande et la fin de la construction (à défaut la livraison). Livraisons d’avant : prime entière, quel que soit le délai.`
        : `<b>Délais appliqués depuis le ${frappe.datetime.str_to_user(degression_depuis)}</b> : part de la prime selon le nombre de jours entre la commande et la fin de la construction (à défaut la livraison).`;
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
  _render_reprises_magasin(det, d) {
    const periodes = det.reprises_magasin;
    this.$root.find("#rp-mesures-technicien").toggle(!!periodes);
    if (!periodes) return;
    const libelle = ({deposees, reprises, frequence_taches}) => {
      const depot = reprises ? `${deposees} sur ${reprises} · ${flt(100 * deposees / reprises, 1).toLocaleString("fr-FR")} %` : "Aucune machine reprise";
      return `<div>Dépôts confirmés au magasin · ${depot}</div><div>Interventions avec reprise · ${frappe.utils.escape_html(frequence_taches || "—")}</div>`;
    };
    const trimestres = det.trimestres.filter(t => t.ouvert).map(t =>
      `<div>${frappe.utils.escape_html(t.libelle)}${libelle(periodes[t.code])}</div>`
    ).join("");
    this.$root.find("#rp-reprises-magasin").html(`<div>${d.annee}${libelle(periodes.annee)}</div>
      <details><summary>Par trimestre</summary>${trimestres}</details>`);
  }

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
      regle.push("la prime d’intervention attend le règlement complet identifié ; un justificatif incertain reste à vérifier");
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
      if (m.attente_n) h += l("attente", `${m.a_verifier_n === undefined ? "En attente de règlement ou de vérification" : "En attente de règlement"} : ${m.attente_n}`, f(m.attente));
      if (m.a_verifier_n) h += l("attente", `À vérifier : ${m.a_verifier_n}`, this._montant_connu(m.a_verifier));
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
    // Les blocs viennent du serveur (stock, achats, puis factures saisies et validation des BL depuis le 10/12/2026).
    const types = r.types_blocs || ["bloc_stock", "bloc_achats"];
    const blocs = taches.filter((t) => types.includes(t.type));
    const conteneurs = taches.filter((t) => t.type === "conteneur");
    const total = taches.reduce((a, t) => a + (t.trimestre && (types.includes(t.type) || t.type === "conteneur") ? flt(t.prime) : 0), 0);
    this.$root.find("#rp-sa-sub").text(`${f(total)} sur l’année · avant coefficient`);
    const regle = [`bloc stock ${f(r.bloc_stock)} par mois`, `bloc achats locaux ${f(r.bloc_achats)} par mois`,
      "stock mensuel après validation du comptage, chaque condition vaut un tiers"];
    if (r.depuis_factures_bl) regle.push(`factures saisies ${f(r.bloc_factures)} par mois, tout ou rien`,
      `validation des BL ${flt(r.bloc_bl) ? `${f(r.bloc_bl)} par mois, un tiers par condition` : "montant à fixer (suivi sans paiement)"}`);
    regle.push(`conteneur ${f(r.conteneur_montant)} s’il est compté et rangé en ${delais[0]} jours, 50 % jusqu’à ${delais[1]} jours, 20 % jusqu’à ${delais[2]} jours, ensuite rien`,
      "chaque bloc mensuel a un minimum de 0 DT");
    this.$root.find("#rp-sa-regle").html(esc(regle.join(" · ")) +
      (r.depuis_stock ? ` · Stock depuis le ${jour(r.depuis_stock)} · <a href="/app/comptage-mensuel">Comptage du stock</a>` : "") +
      (r.depuis ? ` · Achats depuis le ${jour(r.depuis)}` : "") +
      (r.depuis_factures_bl ? ` · Factures et BL depuis le ${jour(r.depuis_factures_bl)}` : ""));
    const l = (cls, gauche, droite) => `<div class="rp-mois-l ${cls}"><span>${gauche}</span><span>${droite}</span></div>`;
    const noms = r.noms_blocs || { bloc_stock: "Stock", bloc_achats: "Achats locaux" };
    const h_ouv = (v) => `${String(flt(v, 1)).replace(".", ",")} h ouvrées`;
    const bl = (e) => `<a href="/app/delivery-note/${encodeURIComponent(e.name)}">${esc(e.name)}</a> (${e.attend ? "en attente, " : ""}${h_ouv(e.heures)})`;
    // Pour une condition manquée : ce qu'il faut regarder.
    const pourquoi = (c) => {
      const x = c.detail || {};
      if (c.cle === "verifications") return (x.non_faites || []).slice(0, 6).map((v) => `${jour(v.date)} (${esc(v.statut)})`).join(", ");
      if (c.cle === "ruptures") return (x.pires || []).slice(0, 6).map((a) => `${esc(a.item_name || a.item_code)} (${a.jours} j)`).join(", ");
      if (c.cle === "saisies") return (x.en_retard || []).slice(0, 6).map((e) => `${esc(e.name)} (${e.fichiers ? `${e.jours} j` : "sans pièce"})`).join(", ");
      if (c.cle === "prix") return ((x.hausses || []).filter((y) => !y.explique)).slice(0, 6).map((y) => `${esc(y.item_name || y.item_code)} +${String(y.hausse).replace(".", ",")} % (${esc(y.facture)})`).join(", ");
      if (c.cle === "bl_delai" || c.cle === "bl_verifs") return (x.en_retard || []).slice(0, 6).map(bl).join(", ");
      if (c.cle === "bl_bloques") return (x.bloques || []).slice(0, 6).map(bl).join(", ");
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
        <div class="rp-mois-sous">${bs.map((b) => `${noms[b.type]}${b.mois ? " " + esc(b.mois) : ""} ${b.conditions.filter((c) => c.ok).length}/${b.conditions.length}`).join(" · ")}${en_cours ? " · à ce jour, arrêté à la fin du trimestre" : ""}</div>`;
      bs.forEach((b) => {
        h += l("", `<b>${noms[b.type]}${b.mois ? " " + esc(b.mois) : ""}</b>`, flt(b.plein) || b.type !== "bloc_bl"
          ? `<b>${f(b.prime)}</b> <span class="rp-muted">/ ${f(b.plein)}</span>` : '<span class="rp-muted">montant à fixer</span>');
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
    if (mv.bl_au_cout_sortie) {
      h += `<div class="rp-mois"><div class="rp-mois-tete"><span>BL gérés au coût de sortie</span><span class="rp-mois-total">${f(mv.total)} DT</span></div>
        <div class="rp-mois-sous">Magasin et Hall · cumul net au ${jour(mv.fin)}</div>`;
      h += l("", "Marchandises sorties sur BL", f(mv.sorties) + " DT");
      h += l("", "Retours à déduire", f(mv.retours) + " DT");
      if (mv.mois.length) h += "<details><summary>Détail par mois</summary>";
    } else {
      h += `<div class="rp-mois"><div class="rp-mois-tete"><span>🏬 Mouvement géré ${d.annee}</span><span class="rp-mois-total">${f(mv.total)}</span></div>
      <div class="rp-mois-sous">ventes HT${(mv.regles || {}).hall ? " sorties du Hall" : ""}${(mv.regles || {}).hall && (mv.regles || {}).aramex ? " et" : ""}${(mv.regles || {}).aramex ? " des commandes Aramex" : ""}, retours en moins, hors main-d’œuvre et livraison</div>`;
      h += l("", `Hall · ${mv.bl_hall || 0} bon${mv.bl_hall > 1 ? "s" : ""} de livraison`, f(mv.hall));
      h += l("", `Aramex · ${mv.bl_aramex || 0} bon${mv.bl_aramex > 1 ? "s" : ""} de livraison`, f(mv.aramex));
    }
    (mv.mois || []).slice().reverse().forEach((m) => {
      h += l("", `<span class="rp-muted">${esc(this._mois(m.mois))}</span>`, `<span class="rp-muted">${f(m.total)}</span>`);
    });
    if (mv.bl_au_cout_sortie && mv.mois.length) h += "</details>";
    h += a && (a.tranches || []).length ? l("plus", "Prime annuelle sur le volume", f(a.montant_tranches ?? a.montant) + " DT")
      : l("attente", "Aucun barème affecté au volume", "");
    h += "</div>";
    const reconciliations = sa.reconciliations_stock;
    if (reconciliations) {
      h += `<div class="rp-mois"><div class="rp-mois-tete"><span>Réconciliations du stock · ${d.annee}</span><span class="rp-mois-total">${reconciliations.compte_lie ? reconciliations.nombre : "—"}</span></div>`;
      if (reconciliations.compte_lie) {
        h += '<div class="rp-mois-sous">Pièces créées par l’employé et validées · tous dépôts</div>';
        const valeurs = reconciliations.montants.map(r => f(r.ecart_net) + " " + esc(r.devise));
        h += l("", "Écart net tous dépôts", valeurs.join(" · ") || f(0));
      } else {
        h += '<div class="rp-mois-sous">Aucun compte utilisateur lié à cet employé.</div>';
      }
      h += "</div>";
    }
    const indicateurs = sa.indicateurs_stock;
    if (indicateurs) {
      const argent = v => v == null ? "—" : f(v) + " DT";
      const taux = v => v == null ? "—" : v.toLocaleString("fr-FR", {minimumFractionDigits:2, maximumFractionDigits:2}) + " %";
      h += `<div class="rp-mois"><div class="rp-mois-tete"><span>Magasin et Hall · écarts au ${jour(indicateurs.au)}</span></div>`;
      h += l("", "Bons de livraison au prix de revient, retours déduits", argent(indicateurs.bl));
      h += l("", "Stock restant au prix de revient", argent(indicateurs.restant));
      h += l("", "Base de comparaison · BL + stock restant", argent(indicateurs.base));
      h += l("", `Valeur totale corrigée · ${indicateurs.nombre} réconciliations`, argent(indicateurs.total_corrige) + " · " + taux(indicateurs.taux_total));
      h += l("", "Dont corrections à la baisse", argent(indicateurs.baisse) + " · " + taux(indicateurs.taux_baisse));
      const rec = indicateurs.recomptages;
      if (rec?.nombre) {
        h += l("", "Variations issues des comptages validés · " + rec.nombre + " inventaire(s) avec écriture",
          "Hausse " + argent(rec.hausse) + " · Baisse " + argent(rec.baisse) + " · Net " + argent(rec.net));
      } else {
        h += l("", "Variations issues des comptages validés", "Aucune écriture comptabilisée");
      }
      h += "</div>";
      const delta = indicateurs.delta_inventaires;
      if (delta) {
        const signe = v => (v > 0 ? "+" : "") + argent(v);
        const titre = delta.exercice_en_cours ? "Delta annuel estimé des inventaires" : "Delta annuel des inventaires clôturés";
        h += `<div class="rp-mois"><div class="rp-mois-tete"><span>${titre}</span><b>${delta.estime == null ? "À établir" : signe(delta.estime)}</b></div>`;
        h += l("", "Inventaires clôturés", delta.clotures);
        h += l("", "Hausse comptabilisée", signe(delta.hausse));
        h += l("", "Baisse comptabilisée", signe(-delta.baisse));
        h += l("", "Variation nette comptabilisée", signe(delta.comptabilise));
        if (delta.exercice_en_cours) {
          h += l("", "Écarts recomptés en attente d’écriture · " + delta.articles_recomptes + " article(s)", signe(delta.provisoire));
          if (delta.controles_en_cours) h += l("", "Comptages à terminer ou à valider", delta.controles_en_cours);
          if (delta.articles_en_attente) h += l("", "Articles à recompter ou à valoriser", delta.articles_en_attente);
        }
        if (delta.estime != null && indicateurs.base > 0)
          h += l("", "Part du delta dans la valeur des BL et du stock restant", taux(100 * delta.estime / indicateurs.base));
        h += "</div>";
      }
    }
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
      <th class="num">Tâches</th><th class="num">HT main-d'œuvre</th><th class="num">Techniciens</th><th class="num">Part HT individuelle</th><th class="num">Prime</th></tr></thead><tbody>`;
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
          <td class="num">${this._fmt(t.ht_mo)}</td><td class="num">${t.nb_techniciens}${t.nb_techniciens > 1 ? `<div class="rp-muted">${flt(100 * d.taux_mo / t.nb_techniciens, 2)} % chacun</div>` : ""}</td>
          <td class="num">${this._fmt(t.part)}</td><td class="num"><b>${this._fmt(t.prime)}</b></td></tr>`;
      });
    });
    h += "</tbody></table>";
    this.$root.find("#rp-taches").html(h);
  }

  // Sous le client d'une intervention : retour chez le client (prime retirée, ou comptée quand même) ou attente du paiement.
  _note_tache(t, d) {
    const esc = frappe.utils.escape_html, direction = d.global && d.peut_modifier;
    const note = () => {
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
    if ((t.attente_details || {}).etat === "a_verifier" || t.etat_calcul === "a_verifier") return `<div><span class="rp-badge attente">Prime à vérifier · ${this._montant_connu((t.attente_details || {}).prime_a_verifier ?? t.attente)}</span></div>`;
    if (t.attente) return `<div><span class="rp-badge dette">En attente de règlement · prime ${this._montant_connu(t.attente)}${Number(t.dette) > 0 ? ` · ${this._fmt(t.dette)} dû` : ""}</span></div>`;
    // 08/12/2026 : revenu réparer le travail d'un autre sous 30 jours — la prime de l'intervention est pour lui
    if (t.reprise) return `<div><span class="rp-badge partage">🔧 Réparé le ${frappe.datetime.str_to_user(t.reprise.jour)} après ${esc((t.reprise.de || []).join(", "))} : prime pour lui</span></div>`;
    if (t.equipe && t.equipe.length > 1) return `<div class="rp-muted">🤝 ${esc(t.equipe.join(", "))}</div>`;
    return "";
    };
    const dette = t.dette_paiement ? `<div><span class="rp-badge dette">Dette · ${this._montant_connu(t.dette_paiement.montant)} DT</span><div>${esc(t.dette_paiement.libelle || "Dette chez Aramex — non comptée dans la prime")}</div></div>` : "";
    return note() + dette + this._preuves_ligne(t);
  }

  async _dialog_validation(periode) {
    const d = this._data;
    if (!d || !d.detail || !d.detail.peut_valider) return;
    const args = { employee: d.detail.employee, annee: d.annee, periode };
    const esc = frappe.utils.escape_html;
    let apercu = null, saving = false;
    const dlg = new frappe.ui.Dialog({
      title: `Validation — ${d.detail.employee_name} · ${periode} ${d.annee}`,
      fields: [
        { fieldname: "apercu", fieldtype: "HTML", options: '<div role="status">Vérification en cours…</div>' },
        { fieldname: "commentaire", fieldtype: "Small Text", label: "Commentaire (facultatif)" },
        { fieldname: "erreur", fieldtype: "HTML" },
      ],
      primary_action_label: "Confirmer et figer ce montant",
      primary_action: async (values) => {
        if (saving || !apercu || !apercu.peut_valider || (apercu.bloquants || []).length || !apercu.empreinte) return;
        saving = true;
        dlg.get_primary_btn().prop("disabled", true);
        dlg.fields_dict.erreur.$wrapper.empty();
        try {
          await frappe.call({ method: "customization_app.arrete_prime.valider", args: { ...args, empreinte: apercu.empreinte, commentaire: values.commentaire || "", manques_confirmes: values.manques_confirmes || 0 } });
          dlg.hide();
          frappe.show_alert({ message: "Montant validé et figé", indicator: "green" });
          await this._fetch();
        } catch (err) {
          apercu = null;
          dlg.fields_dict.erreur.$wrapper.html('<div role="alert">Validation non confirmée. Fermez puis relancez la vérification pour obtenir un aperçu à jour.</div>');
        } finally { saving = false; }
      },
    });
    dlg.show();
    dlg.get_primary_btn().prop("disabled", true);
    try {
      apercu = (await frappe.call({ method: "customization_app.arrete_prime.preparer", args })).message;
      if (!apercu) throw new Error("Aperçu absent");
      const raisons = apercu.bloquants || [];
      if (apercu.manques_a_confirmer > 0) {
        dlg.set_df_property("manques_confirmes", "hidden", 0);
        dlg.set_df_property("manques_confirmes", "reqd", 1);
        dlg.set_df_property("manques_confirmes", "label", "Après vérification des BL et transferts, je confirme " + this._fmt(apercu.manques_a_confirmer) + " DT de manques.");
      }
      dlg.fields_dict.apercu.$wrapper.html(`<p><b>${esc(periode)} ${esc(String(d.annee))}</b> · période terminée le ${esc(apercu.fin || "date à vérifier")}</p>`
        + `<p>Montant proposé : <b>${this._montant_connu(apercu.montant)} ${esc(d.currency)}</b></p>`
        + `<p>La confirmation fige ce montant. Les changements ultérieurs du calcul resteront visibles comme un écart ; les versements enregistrés resteront actualisés. Cette validation ne crée aucun paiement.</p>`
        + (raisons.length ? `<div role="alert"><b>Validation impossible pour le moment</b><ul>${raisons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></div>` : "")
        + (apercu.validation ? '<p>Cette période possède déjà une validation.</p>' : ""));
      dlg.get_primary_btn().prop("disabled", !apercu.peut_valider || raisons.length > 0 || !apercu.empreinte || apercu.montant == null);
    } catch (err) {
      apercu = null;
      dlg.fields_dict.apercu.$wrapper.html(`<div role="alert">${this._erreur_acces(err) ? "Vous n’avez pas accès à la validation de cette période." : "Vérification indisponible. Fermez cette fenêtre puis réessayez."}</div>`);
    }
  }

  _dialog_reouverture(name) {
    if (!this._data || !this._data.detail || !this._data.detail.peut_valider || !name) return;
    let saving = false;
    const dlg = new frappe.ui.Dialog({
      title: "Rouvrir le calcul de la prime",
      fields: [
        { fieldname: "annonce", fieldtype: "HTML", options: "<p>Le montant figé sera remplacé par le calcul actuel. La validation précédente et le motif seront conservés dans l’historique. Les versements enregistrés ne changent pas.</p>" },
        { fieldname: "motif", fieldtype: "Small Text", label: "Motif de réouverture", reqd: 1 },
        { fieldname: "erreur", fieldtype: "HTML" },
      ],
      primary_action_label: "Confirmer la réouverture",
      primary_action: async (values) => {
        if (saving || !(values.motif || "").trim()) return;
        saving = true;
        dlg.get_primary_btn().prop("disabled", true);
        try {
          await frappe.call({ method: "customization_app.arrete_prime.reouvrir", args: { name, motif: values.motif.trim() } });
          dlg.hide();
          frappe.show_alert({ message: "Calcul rouvert", indicator: "orange" });
          await this._fetch();
        } catch (err) {
          dlg.fields_dict.erreur.$wrapper.html('<div role="alert">Réouverture non confirmée. Actualisez la page avant de réessayer.</div>');
        } finally { saving = false; }
      },
    });
    dlg.show();
  }

  _dialog_versement(pre) {
    if (!this._data || !this._data.detail || !this._data.peut_modifier) return;
    const det = this._data.detail;
    const annee = this._data.annee;
    let saving = false;
    const trims = det.trimestres.filter((t) => t.ouvert);
    const defaut = trims.length ? trims[trims.length - 1].code : "Q1";
    const dlg = new frappe.ui.Dialog({
      title: `Enregistrer un versement — ${det.employee_name}`,
      fields: [
        { fieldname: "annonce", fieldtype: "HTML", options: "<p>Déclarez un versement déjà effectué. Cet enregistrement ne crée ni paiement, ni écriture comptable, ni fiche de paie. Sans écriture liée, il apparaîtra comme un versement déclaré.</p>" },
        { fieldname: "trimestre", fieldtype: "Select", label: "Trimestre", reqd: 1,
          options: det.trimestres.map((t) => ({ value: t.code, label: `${t.libelle} (solde ${this._droits_inconnus(det, t) ? "indéterminé — droits à confirmer" : this._fmt(t.reste)})` }))
            .concat(det.annuelle ? [{ value: "Annuelle", label: `Prime de fin d’année (solde ${this._droits_inconnus(det, det.annuelle) ? "indéterminé — droits à confirmer" : this._fmt(det.annuelle.reste)})` }] : []),
          default: pre.trimestre || defaut },
        { fieldname: "date_versement", fieldtype: "Date", label: "Date du versement", reqd: 1,
          default: pre.date_versement || frappe.datetime.get_today() },
        { fieldname: "montant", fieldtype: "Currency", label: "Montant du versement effectué", reqd: 1, default: pre.montant || 0,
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
        { fieldname: "erreur", fieldtype: "HTML" },
      ],
      primary_action_label: "Enregistrer",
      primary_action: async (values) => {
        if (saving) return;
        saving = true;
        dlg.get_primary_btn().prop("disabled", true);
        try {
          await frappe.call({
            method: "customization_app.rapport_prime.enregistrer_versement",
            args: { employee: det.employee, annee, ...values },
          });
          dlg.hide();
          frappe.show_alert({ message: "Versement enregistré", indicator: "green" });
          await this._fetch();
        } catch (err) {
          dlg.fields_dict.erreur.$wrapper.html('<div role="alert">Enregistrement non confirmé. Fermez puis actualisez les versements avant de réessayer pour éviter un doublon.</div>');
        } finally { saving = false; }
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
