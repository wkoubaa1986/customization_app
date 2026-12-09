/**
 * Toile d'araignée des comportements d'un employé — carte de l'onglet « Primes » du Suivi d'activité.
 *
 * Axes notés sur 100, pour
 * l'année et pour chaque trimestre. Tout est calculé par customization_app.comportements ; ici,
 * du rendu, et pour la direction la saisie de sa note à la main (1 à 5) et, à partir de l'année
 * de départ, le bouton qui reprend la note du trimestre comme coefficient de la prime.
 *
 * Chargé à la demande par suivi_primes.js (frappe.require).
 */
class ToileComportements {
  /** options : { apres_coefficient() } — rappelé quand un coefficient vient d'être posé. */
  constructor($zone, options) {
    this.$root = $zone;
    this.options = options || {};
    this.periode = "annee";
    $zone.on("click", "[data-periode]", (e) => { this.periode = $(e.currentTarget).attr("data-periode"); this.dessiner(); });
    $zone.on("click", "[data-action='noter']", () => this.noter());
    $zone.on("click", "[data-action='appliquer']", () => this.appliquer());
  }

  async ouvrir(employee, annee) {
    this.employee = employee; this.annee = annee;
    const d = (await frappe.call({ method: "customization_app.comportements.toile_employe", args: { employee, annee } })).message;
    if (this.employee !== employee || String(this.annee) !== String(annee)) return;     // on a changé d'employé entre-temps
    this.d = d;
    if (!d.visible) { this.$root.hide().empty(); return; }
    if (this.periode !== "annee" && !d.periodes[this.periode].ouvert) this.periode = "annee";
    this.dessiner();
    this.$root.show();
  }

  // Répartir les axes autour du centre, avec un repère tous les 25 points.
  _svg(axes) {
    // Plus large que haut : les libellés de gauche et de droite (« Qualité », « Rapidité ») doivent tenir en entier.
    const L = 340, T = 250, cx = L / 2, cy = T / 2, R = 84;
    const point = (i, v) => {
      const a = -Math.PI / 2 + i * 2 * Math.PI / axes.length, r = R * v / 100;
      return [cx + r * Math.cos(a), cy + r * Math.sin(a)];
    };
    const poly = (v) => axes.map((_, i) => point(i, v).map((n) => n.toFixed(1)).join(",")).join(" ");
    let s = `<svg viewBox="0 0 ${L} ${T}" width="${L}" height="${T}" style="max-width:100%;height:auto" role="img" aria-label="Toile des comportements">`;
    [25, 50, 75, 100].forEach((v) => { s += `<polygon points="${poly(v)}" fill="none" stroke="#e2e8f0" stroke-width="1"/>`; });
    axes.forEach((_, i) => { const [x, y] = point(i, 100); s += `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="#e2e8f0" stroke-width="1"/>`; });
    const pts = axes.map((a, i) => a.note === null ? null : point(i, a.note));
    if (pts.filter(Boolean).length >= 3) s += `<polygon points="${pts.filter(Boolean).map((p) => p.map((n) => n.toFixed(1)).join(",")).join(" ")}" fill="rgba(37,99,235,.18)" stroke="#2563eb" stroke-width="2"/>`;
    axes.forEach((a, i) => {
      if (pts[i]) s += `<circle cx="${pts[i][0].toFixed(1)}" cy="${pts[i][1].toFixed(1)}" r="3.5" fill="#2563eb"/>`;
      const [lx, ly] = point(i, 100);
      const cote = Math.abs(lx - cx) < 1 ? 0 : Math.sign(lx - cx);
      const ancre = cote > 0 ? "start" : cote < 0 ? "end" : "middle";
      const dx = 6 * cote, dy = ly < cy - R + 1 ? -20 : ly > cy ? 12 : -4;
      const court = {rapidite: "Rapidité", direction: "Direction"}[a.cle] || a.libelle;
      s += `<text x="${(lx + dx).toFixed(1)}" y="${(ly + dy).toFixed(1)}" text-anchor="${ancre}" font-size="11" font-weight="600" fill="#334155">${frappe.utils.escape_html(court)}</text>`;
      s += `<text x="${(lx + dx).toFixed(1)}" y="${(ly + dy + 13).toFixed(1)}" text-anchor="${ancre}" font-size="11" fill="${a.note === null ? "#94a3b8" : "#2563eb"}">${a.note === null ? "non mesuré" : Math.round(a.note)}</text>`;
    });
    return s + "</svg>";
  }

  _couleur(n) { return n === null ? "#94a3b8" : n >= 80 ? "#15803d" : n >= 60 ? "#b45309" : "#b91c1c"; }

  dessiner() {
    const d = this.d, t = d.periodes[this.periode], esc = frappe.utils.escape_html;
    const pastilles = ["annee", "Q1", "Q2", "Q3", "Q4"].map((p) => {
      const pp = d.periodes[p];
      const nom = p === "annee" ? "Année" : "T" + p.slice(1);
      return `<span class="tc-pastille${p === this.periode ? " actif" : ""}${pp.ouvert ? "" : " ferme"}" ${pp.ouvert ? `data-periode="${p}"` : ""}>${nom}${pp.note === null ? "" : ` · ${Math.round(pp.note)}`}</span>`;
    }).join("");
    const etat = d.prime_active === false ? "" : d.compte
      ? `<span class="tc-etat compte">Compte pour la prime depuis ${d.depart}</span>`
      : `<span class="tc-etat info">Pour information — comptera à partir de ${d.depart}${d.direction ? " ; l’employé ne la voit pas encore" : ""}</span>`;
    const axes = t.axes.map((a) => {
      const lignes = a.indicateurs.map((i) =>
        `<div class="tc-ind${i.note === null ? " faible" : ""}" title="${esc(i.aide)}"><span>${esc(i.libelle)}</span><span>${esc(i.texte)}${i.note === null ? (i.total ? " · trop peu de cas" : "") : ` · <b>${Math.round(i.note)}</b>`}</span></div>`).join("");
      const main = a.note_main
        ? `<div class="tc-ind"><span>Note de la direction${t.remarques[a.cle] ? " — " + esc(t.remarques[a.cle]) : ""}</span><span>${a.note_main.toLocaleString("fr-FR", {maximumFractionDigits: 2})} / ${d.note_max}</span></div>` : "";
      return `<div class="tc-axe"><div class="tc-axe-tete"><span>${esc(a.libelle)}</span><span style="color:${this._couleur(a.note)}">${a.note === null ? "non mesuré" : Math.round(a.note) + " / 100"}</span></div>
        ${lignes}${a.cle === "discipline" && t.frequence_reprises ? `<div class="tc-ind" title="Entretiens, réparations et visites réalisés, y compris les interventions closes pour reprise. Fréquence informative."><span>Interventions avec reprise</span><span>${esc(t.frequence_reprises)}</span></div>` : ""}${main}${!lignes && !main ? `<div class="tc-ind faible"><span>${a.cle === "direction" ? "Aucune note saisie" : "Aucune mesure sur cette période"}</span></div>` : ""}</div>`;
    }).join("");
    let pied = `<div class="tc-note">Note globale <b style="color:${this._couleur(t.note)}">${t.note === null ? "—" : Math.round(t.note) + " / 100"}</b>
        <span class="tc-gris">moyenne des ${t.mesures} comportement${t.mesures > 1 ? "s" : ""} mesuré${t.mesures > 1 ? "s" : ""}</span></div>`;
    if (d.direction) {
      pied += `<div class="tc-actions"><button class="btn btn-default btn-sm" data-action="noter">Noter les comportements</button>`;
      if (t.coefficient_propose !== null && t.coefficient_propose !== undefined) {
        pied += ` <button class="btn btn-primary btn-sm" data-action="appliquer">Reprendre ${t.coefficient_propose} % comme coefficient du ${esc(t.libelle)}</button>`;
      }
      pied += `</div>`;
    } else if (t.coefficient_propose !== null && t.coefficient_propose !== undefined) {
      pied += `<div class="tc-gris" style="margin-top:6px">Cette note est proposée à la direction comme coefficient de votre prime du ${esc(t.libelle)}.</div>`;
    }
    this.$root.html(`<style>
        .tc-tete { display: flex; flex-wrap: wrap; gap: 8px 12px; align-items: center; margin-bottom: 10px; }
        .tc-titre { font-weight: 700; font-size: 14px; }
        .tc-pastille { padding: 3px 10px; border-radius: 999px; background: #f1f5f9; color: #475569; font-size: 12px; font-weight: 600; cursor: pointer; white-space: nowrap; }
        .tc-pastille.actif { background: #1e293b; color: #fff; }
        .tc-pastille.ferme { opacity: .45; cursor: default; }
        .tc-etat { font-size: 11.5px; padding: 2px 8px; border-radius: 6px; }
        .tc-etat.info { background: #fef3c7; color: #92400e; }
        .tc-etat.compte { background: #dcfce7; color: #166534; }
        .tc-corps { display: flex; flex-wrap: wrap; gap: 8px 24px; align-items: flex-start; }
        .tc-dessin { flex: 0 1 auto; max-width: 100%; margin: 0 auto; }
        .tc-axes { flex: 1 1 320px; min-width: 0; }
        .tc-axe { border-bottom: 1px solid var(--border-color,#eef1f5); padding: 6px 0; }
        .tc-axe-tete { display: flex; justify-content: space-between; gap: 8px; font-weight: 700; font-size: 13px; }
        .tc-ind { display: flex; justify-content: space-between; gap: 10px; font-size: 12px; color: #475569; padding: 1px 0 1px 10px; }
        .tc-ind span:last-child { white-space: nowrap; }
        .tc-ind.faible { color: #94a3b8; }
        .tc-note { margin-top: 10px; font-size: 14px; }
        .tc-gris { color: #94a3b8; font-size: 11.5px; margin-left: 6px; }
        .tc-actions { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px; }
        @media print { .tc-actions, .tc-pastille:not(.actif) { display: none !important; } }
      </style>
      <div class="tc-tete"><span class="tc-titre">🕸️ Comportements</span>${pastilles}${etat}</div>
      <div class="tc-corps"><div class="tc-dessin">${this._svg(t.axes)}</div><div class="tc-axes">${axes}${pied}</div></div>`);
  }

  // La direction donne sa note (1 à 5) par comportement, pour un trimestre.
  noter() {
    const d = this.d;
    const trimestre = this.periode === "annee" ? d.trimestre_courant : this.periode;
    const choix = ["", "1", "2", "3", "4", "5"];
    let dlg;
    const champs = [{ fieldname: "trimestre", fieldtype: "Select", label: "Trimestre", options: ["Q1", "Q2", "Q3", "Q4"].filter(q => d.periodes[q].ouvert), default: trimestre, reqd: 1,
                      change: () => remplir() },
                    { fieldtype: "HTML", options: `<p class="text-muted" style="font-size:12px">De 1 (insuffisant) à 5 (excellent). La note de la direction compte comme un axe de la moyenne. Les notes par comportement sont facultatives.</p>` }];
    [...d.axes].sort((a, b) => Number(b.cle === "direction") - Number(a.cle === "direction")).forEach((a) => {
      champs.push({ fieldtype: "Section Break", label: a.libelle });
      champs.push({ fieldname: "n_" + a.cle, fieldtype: "Select", label: "Note", options: choix });
      champs.push({ fieldtype: "Column Break" });
      champs.push({ fieldname: "r_" + a.cle, fieldtype: "Data", label: "Remarque" });
    });
    const remplir = () => {
      if (!dlg) return;
      const t = d.periodes[dlg.get_value("trimestre")] || { axes: [], remarques: {} };
      t.axes.forEach((a) => {
        dlg.set_value("n_" + a.cle, a.note_main ? String(a.note_main) : "");
        dlg.set_value("r_" + a.cle, (t.remarques || {})[a.cle] || "");
      });
    };
    dlg = new frappe.ui.Dialog({
      title: `Notes de la direction — ${frappe.utils.escape_html(d.employee_name)}`, fields: champs, primary_action_label: "Enregistrer",
      primary_action: async (v) => {
        const notes = {}, remarques = {};
        const origine = d.periodes[v.trimestre];
        origine.axes.forEach(a => {
          const note = v["n_" + a.cle] || "", remarque = (v["r_" + a.cle] || "").trim();
          if (note !== String(a.note_main || "") || remarque !== (origine.remarques[a.cle] || "")) {
            notes[a.cle] = note;
            remarques[a.cle] = remarque;
          }
        });
        const r = await frappe.call({ method: "customization_app.comportements.enregistrer_note",
                                      args: { employee: d.employee, annee: d.annee, trimestre: v.trimestre, notes, remarques } });
        dlg.hide();
        if (this.options.apres_note) this.options.apres_note();
        if (this.employee === d.employee && String(this.annee) === String(d.annee)) {
          this.d = r.message; this.periode = v.trimestre; this.dessiner();
        }
      },
    });
    dlg.show();
    remplir();
  }

  // À partir de l'année de départ : la note du trimestre devient le coefficient de la prime, si la direction le veut.
  appliquer() {
    const d = this.d, t = d.periodes[this.periode];
    frappe.confirm(`Poser ${t.coefficient_propose} % comme coefficient de la prime de ${frappe.utils.escape_html(d.employee_name)} pour le ${t.libelle} ?`, async () => {
      await frappe.call({ method: "customization_app.rapport_prime.enregistrer_coefficient",
                          args: { employee: d.employee, annee: d.annee, trimestre: this.periode, coefficient: t.coefficient_propose,
                                  remarque: `Note de la toile des comportements : ${Math.round(t.note)} / 100` } });
      frappe.show_alert({ message: "Coefficient enregistré", indicator: "green" });
      if (this.options.apres_coefficient) this.options.apres_coefficient();
    });
  }
}

window.ToileComportements = ToileComportements;
