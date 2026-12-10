/**
 * « Clients B2B » — le tableau de bord du commercial : qui achète quoi, à quel rythme, qui se sert de sa fiche client,
 * et qui voir cette semaine. Tout est calculé côté serveur (customization_app.clients_b2b) ; ici on filtre, on trie, on
 * ouvre la fiche d'un client, on note une visite, on rattache un commercial.
 */
frappe.pages["clients-b2b"].on_page_load = function (wrapper) {
  frappe.ui.make_app_page({ parent: wrapper, title: "Clients B2B", single_column: true });
  $(wrapper).find(".layout-main-section").html(frappe.render_template("clients_b2b", {}));
  // Vers la page Ristournes (barèmes, gains, cagnottes) — elle a déjà son bouton « Clients B2B » pour revenir.
  if (b2b_voit_ristournes()) wrapper.page.add_inner_button("💰 Ristournes", () => frappe.set_route("ristournes"));
  wrapper.b2b = new ClientsB2B(wrapper);
};
frappe.pages["clients-b2b"].on_page_show = function (wrapper) {
  if (wrapper.b2b && frappe.route_options && frappe.route_options.onglet_b2b === "conditions") {
    delete frappe.route_options.onglet_b2b;
    wrapper.b2b.ouvrir_onglet("conditions");
    if (frappe.route_options.factures_client) {
      wrapper.b2b.conditions.voir_factures(frappe.route_options.factures_client);
      delete frappe.route_options.factures_client;
    } else {
      wrapper.b2b.$root.find("#b2b-panel-plafonds")[0].scrollIntoView({block:"start"});
    }
    return;
  }
  if (wrapper.b2b && wrapper.b2b.pret) wrapper.b2b.actualiser();
};

const B2B_API = "customization_app.clients_b2b";
/** Les rôles de la page Ristournes (booking_ristourne) : sans eux, pas de bouton qui mène à un refus. */
const b2b_voit_ristournes = () => ["System Manager", "Sales Manager"].some((r) => frappe.user.has_role(r));
const b2b_esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
const b2b_m = (v) => (v == null ? "—" : format_currency(v, "TND", 0));
const b2b_j = (n) => (n == null ? "—" : n === 0 ? "aujourd’hui" : n === 1 ? "hier" : `il y a ${n} j`);
const b2b_date = (d) => (d ? frappe.datetime.str_to_user(String(d).slice(0, 10)) : "—");
const B2B_SANS_SECTEUR = "Sans secteur";
const b2b_secteur = (l) => ((l.geo || {}).secteur || B2B_SANS_SECTEUR);
/** Distance à vol d'oiseau en km (haversine) — assez précise pour « autour de ce client ». */
const b2b_km = (a, b) => {
  if (a.lat == null || b.lat == null) return null;
  const r = Math.PI / 180, R = 6371;
  const dLat = (b.lat - a.lat) * r, dLng = (b.lng - a.lng) * r;
  const h = Math.sin(dLat / 2) ** 2 + Math.cos(a.lat * r) * Math.cos(b.lat * r) * Math.sin(dLng / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
};
const B2B_ACTIONS = {
  connexion: "connexion", recherche: "recherche", photo: "photo", apercu_site: "article vu", liste_prix: "liste de prix",
  pdf_liste: "PDF", rapport_ristourne: "rapport ristourne", familles: "familles",
};

class ClientsB2B {
  constructor(wrapper) {
    this.$root = $(wrapper).find(".b2b-page");
    this.groupes = [];          // groupes cochés ([] = tous)
    this.alerte = null;         // filtre sur une alerte
    this.tri = { cle: "score", asc: false };
    this.donnees = null;
    this.pret = true;
    this.onglet = "activite";
    this.plafonds = new PlafondsB2B(this.$root);
    this.conditions = new ConditionsPaiementB2B(this.$root);
    this.$root.on("accord-modifie", () => { this.plafonds.selection.clear(); this.plafonds.charger(); });
    this.$root.on("click", ".b2b-onglet", (e) => this.ouvrir_onglet(e.currentTarget.dataset.onglet));
    this.$root.on("keydown", ".b2b-onglet", (e) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
      e.preventDefault();
      const noms = ["activite", "plafonds"], index = noms.indexOf(this.onglet);
      const nom = e.key === "Home" ? noms[0] : e.key === "End" ? noms[noms.length - 1] : noms[(index + (e.key === "ArrowRight" ? 1 : -1) + noms.length) % noms.length];
      this.ouvrir_onglet(nom);
      this.$root.find(`#b2b-tab-${nom}`).trigger("focus");
    });
    this.$root.find("#b2b-rafraichir").on("click", () => this.charger());
    this.$root.find("#b2b-commercial, #b2b-periode").on("change", () => this.charger());
    this.$root.find("#b2b-recherche").on("input", () => this.rendre_liste());
    this.$root.on("click", ".b2b-chip.groupe", (e) => {
      const g = $(e.currentTarget).data("groupe");
      const i = this.groupes.indexOf(g);
      i >= 0 ? this.groupes.splice(i, 1) : this.groupes.push(g);
      this.rendre();
    });
    this.$root.on("click", ".b2b-kpi", (e) => {
      const g = $(e.currentTarget).data("groupe");
      this.groupes = this.groupes.length === 1 && this.groupes[0] === g ? [] : [g];
      this.rendre();
    });
    this.$root.on("click", ".b2b-chip.alerte", (e) => {
      const a = $(e.currentTarget).data("alerte");
      this.alerte = this.alerte === a ? null : a;
      this.rendre();
    });
    this.$root.on("click", ".b2b-table th[data-cle]", (e) => {
      const cle = $(e.currentTarget).data("cle");
      this.tri = { cle, asc: this.tri.cle === cle ? !this.tri.asc : false };
      this.rendre_liste();
    });
    this.$root.on("click", "tr.b2b-ligne", (e) => {
      if ($(e.target).closest("button, a").length) return;
      this.ouvrir_fiche($(e.currentTarget).data("client"));
    });
    this.$root.on("click", ".b2b-visite", (e) => { e.stopPropagation(); this.visite($(e.currentTarget).data("client")); });
    this.$root.on("click", ".b2b-commercial-btn", (e) => { e.stopPropagation(); this.rattacher($(e.currentTarget).data("client")); });
    this.$root.on("click", ".b2b-historique", (e) => {
      e.stopPropagation();
      if (window.ouvrir_historique_client) window.ouvrir_historique_client($(e.currentTarget).data("client"));
    });
    // Sélection pour la tournée : les cases cochées survivent au tri et aux filtres (this.selection).
    this.selection = new Set();
    this.$root.on("click", "td.coche, th.coche", (e) => e.stopPropagation());
    this.$root.on("change", "input.b2b-coche", (e) => {
      const c = e.currentTarget.dataset.client;
      e.currentTarget.checked ? this.selection.add(c) : this.selection.delete(c);
      this.maj_selection();
    });
    this.$root.on("change", "#b2b-coche-tout", (e) => {
      this.lignes_visibles().forEach((l) => (e.currentTarget.checked ? this.selection.add(l.client) : this.selection.delete(l.client)));
      this.rendre_liste();
    });
    this.$root.find("#b2b-planifier").on("click", () => this.planifier([...this.selection]));
    // Zone : secteurs cochés, ville, regroupement, rayon autour d'un client.
    this.secteurs = [];
    this.autour = null;           // { client, nom, km, lat, lng }
    this.$root.on("click", ".b2b-chip.secteur", (e) => {
      const s = $(e.currentTarget).data("secteur");
      const i = this.secteurs.indexOf(s);
      i >= 0 ? this.secteurs.splice(i, 1) : this.secteurs.push(s);
      this.rendre();
    });
    this.$root.find("#b2b-ville").on("change", () => this.rendre_liste());
    this.$root.find("#b2b-grouper").on("change", () => this.rendre_liste());
    this.$root.on("click", ".b2b-autour-off", () => { this.autour = null; this.rendre(); });
    this.$root.on("change", "input.b2b-coche-secteur", (e) => {
      const s = e.currentTarget.dataset.secteur;
      this.lignes_visibles().filter((l) => b2b_secteur(l) === s)
        .forEach((l) => (e.currentTarget.checked ? this.selection.add(l.client) : this.selection.delete(l.client)));
      this.rendre_liste();
    });
    // Relances automatiques des pros et demandes reçues du site (customization_app.relances_pro) : deux encarts repliés,
    // construits ici (jamais dans le gabarit .html : une apostrophe droite y rend la page blanche).
    $(`<details class="b2b-card b2b-aide" id="b2b-relances"><summary>📩 Relances automatiques</summary><div class="corps"></div></details>
       <details class="b2b-card b2b-aide" id="b2b-demandes"><summary>📥 Demandes reçues du site</summary><div class="corps"></div></details>`)
      .insertBefore(this.$root.find("#b2b-kpis"));
    this.$root.on("click", ".b2b-regler", (e) => { e.preventDefault(); this.regler_relances(); });
    this.$root.on("click", ".b2b-demande-appelee", (e) => this.demande_appelee($(e.currentTarget).data("doctype"), $(e.currentTarget).data("nom")));
    this.charger();
  }

  ouvrir_onglet(nom) {
    if (nom === "conditions") nom = "plafonds";
    if (!["activite", "plafonds"].includes(nom)) return;
    this.onglet = nom;
    this.$root.find(".b2b-onglet").each((_i, el) => {
      const actif = el.dataset.onglet === nom;
      $(el).toggleClass("actif", actif).attr("aria-selected", String(actif)).attr("tabindex", actif ? "0" : "-1");
    });
    this.$root.find("#b2b-panel-activite").prop("hidden", nom !== "activite");
    this.$root.find("#b2b-panel-plafonds").prop("hidden", nom !== "plafonds");
    if (nom === "plafonds" && !this.conditions.donnees) this.conditions.charger();
    if (nom === "plafonds" && !this.plafonds.donnees) this.plafonds.charger();
  }

  actualiser() {
    if (this.onglet === "plafonds") return Promise.all([this.plafonds.charger(), this.conditions.charger()]);
    return this.charger();
  }

  maj_selection() {
    const n = this.selection.size;
    this.$root.find("#b2b-planifier").prop("disabled", !n).text(n ? `🧭 Mettre en tournée (${n})` : "🧭 Mettre en tournée");
    this.$root.find("#b2b-selection").text(n ? "" : "cochez des clients pour les mettre dans une tournée");
  }

  async charger() {
    this.$root.find("#b2b-liste").html('<div class="b2b-vide">Chargement…</div>');
    try {
      this.donnees = (await frappe.call({
        method: B2B_API + ".tableau",
        args: { commercial: this.$root.find("#b2b-commercial").val() || null, periode: this.$root.find("#b2b-periode").val() },
      })).message || {};
    } catch (e) {
      this.$root.find("#b2b-liste").html(`<div class="b2b-vide">Erreur : ${b2b_esc(e.message || e)}</div>`);
      return;
    }
    const $c = this.$root.find("#b2b-commercial");
    const val = $c.val();
    $c.find("option:not(:first)").remove();
    $c.append('<option value="(aucun)">Sans commercial</option>');
    (this.donnees.commerciaux || []).forEach((n) => $c.append(`<option value="${b2b_esc(n)}">${b2b_esc(n)}</option>`));
    $c.val(val || "");
    this.rendre();
    this.charger_relances();
    this.charger_demandes();
  }

  lignes_visibles() {
    const d = this.donnees || {};
    const rech = (this.$root.find("#b2b-recherche").val() || "").trim().toLowerCase();
    const ville = this.$root.find("#b2b-ville").val() || "";
    return (d.lignes || []).filter((l) =>
      (!this.groupes.length || this.groupes.includes(l.groupe)) &&
      (!this.alerte || (l.alertes || []).includes(this.alerte)) &&
      (!this.secteurs.length || this.secteurs.includes(b2b_secteur(l))) &&
      (!ville || (l.geo || {}).ville === ville) &&
      (!this.autour || (() => { const k = b2b_km(this.autour, l.geo || {}); l._km = k; return k != null && k <= this.autour.km; })()) &&
      (!rech || [l.nom, l.client, l.telephone, (l.geo || {}).ville].some((x) => (x || "").toLowerCase().includes(rech))));
  }

  rendre() {
    const d = this.donnees || {};
    const periode = d.periode === "annee" ? "depuis le 1er janvier" : "sur les 12 derniers mois";
    this.$root.find("#b2b-intro").html(
      `Ventes = <b>bons de livraison validés</b> (HT, retours déduits), ${periode}. Le <b>rythme</b> est le nombre de jours entre deux ` +
      `achats du client ; un client est <b>en retard</b> quand son silence dépasse 1,5 × son rythme. La colonne <b>fiche client</b> lit ` +
      `les connexions et les actions sur /fiche_client. Cliquer sur une ligne ouvre le détail.`);

    this.$root.find("#b2b-roles").text((d.roles || []).join(" ou "));
    this.$root.find("#b2b-acces").html((d.acces || []).length
      ? d.acces.map((a) => `<b>${b2b_esc(a.nom)}</b> <span class="b2b-muted">(${b2b_esc(a.roles)})</span>`).join(", ")
      : "personne pour l’instant");

    this.$root.find("#b2b-groupes").html((d.groupes || []).map((g) => {
      const k = (d.kpis || {})[g] || {};
      return `<span class="b2b-chip groupe ${this.groupes.includes(g) ? "actif" : ""}" data-groupe="${b2b_esc(g)}">${b2b_esc(g)}<span class="n">${k.clients || 0}</span></span>`;
    }).join(" "));

    this.$root.find("#b2b-kpis").html((d.groupes || []).map((g) => {
      const k = (d.kpis || {})[g];
      if (!k) return "";
      return `<div class="b2b-kpi ${this.groupes.length === 1 && this.groupes[0] === g ? "actif" : ""}" data-groupe="${b2b_esc(g)}">
        <div class="t">${b2b_esc(g)} · ${k.actifs}/${k.clients} actifs</div>
        <div class="v">${b2b_m(k.ca_ht)} <span class="b2b-muted">HT</span></div>
        <div class="d">panier <b>${b2b_m(k.panier)}</b> · rythme <b>${k.rythme ? k.rythme + " j" : "—"}</b><br>
          connectés <b>${k.connectes}</b> · silencieux <b>${k.silencieux}</b> · impayé <b>${b2b_m(k.impaye)}</b><br>
          <span class="avoir">${k.a_voir} à voir</span></div></div>`;
    }).join(""));

    // Zone : pastilles de secteurs (comptées sur les groupes cochés), villes, rayon.
    const base_zone = (d.lignes || []).filter((l) => !this.groupes.length || this.groupes.includes(l.groupe));
    const par_secteur = {};
    base_zone.forEach((l) => { const s = b2b_secteur(l); par_secteur[s] = (par_secteur[s] || 0) + 1; });
    const desc = {};
    (d.secteurs || []).forEach((s) => { desc[s.nom] = s.description; });
    const ordre = (d.secteurs || []).map((s) => s.nom).concat(Object.keys(par_secteur).filter((s) => !(s in desc)).sort());
    this.$root.find("#b2b-secteurs").html(ordre.filter((s) => par_secteur[s]).map((s) =>
      `<span class="b2b-chip secteur ${this.secteurs.includes(s) ? "actif" : ""}" data-secteur="${b2b_esc(s)}" title="${b2b_esc(desc[s] || "")}">${b2b_esc(s)}<span class="n">${par_secteur[s]}</span></span>`).join(" "));
    const $v = this.$root.find("#b2b-ville");
    const ville = $v.val() || "";
    const villes = {};
    base_zone.filter((l) => !this.secteurs.length || this.secteurs.includes(b2b_secteur(l)))
      .forEach((l) => { const x = (l.geo || {}).ville; if (x) villes[x] = (villes[x] || 0) + 1; });
    $v.find("option:not(:first)").remove();
    Object.keys(villes).sort((a, b) => a.localeCompare(b)).forEach((x) => $v.append(`<option value="${b2b_esc(x)}">${b2b_esc(x)} (${villes[x]})</option>`));
    $v.val(villes[ville] ? ville : "");
    this.$root.find("#b2b-autour").html(this.autour
      ? `<span class="b2b-chip autour">📍 à moins de ${this.autour.km} km de ${b2b_esc(this.autour.nom)} <a class="b2b-autour-off" style="margin-left:6px;cursor:pointer;">✕</a></span>` : "");

    const visibles_sans_alerte = base_zone;
    const comptes = {};
    visibles_sans_alerte.forEach((l) => (l.alertes || []).forEach((a) => { comptes[a] = (comptes[a] || 0) + 1; }));
    this.$root.find("#b2b-alertes").html(Object.entries(d.alertes || {})
      .sort((a, b) => b[1].poids - a[1].poids)
      .map(([code, a]) => `<span class="b2b-chip alerte ${this.alerte === code ? "actif" : ""}" data-alerte="${code}"
          title="${b2b_esc(a.explication)}">${b2b_esc(a.libelle)}<span class="n">${comptes[code] || 0}</span></span>`).join(" "));

    this.rendre_liste();
  }

  rendre_liste() {
    const d = this.donnees || {};
    const lignes = this.lignes_visibles();
    const { cle, asc } = this.tri;
    const val = (l) => {
      if (cle === "nom") return (l.nom || "").toLowerCase();
      if (cle === "tendance") return (l.tendance || {}).variation;
      if (cle === "connexion") return l.jours_depuis_connexion;
      if (cle === "visite") return l.jours_depuis_visite;
      if (cle === "zone") return ((l.geo || {}).ville || "").toLowerCase();
      if (cle === "km") return l._km;
      return l[cle];
    };
    lignes.sort((a, b) => {
      const x = val(a), y = val(b);
      if (x == null && y == null) return 0;
      if (x == null) return 1;
      if (y == null) return -1;
      const c = typeof x === "string" ? x.localeCompare(y) : x - y;
      return asc ? c : -c;
    });
    const th = (label, k, cls = "") => `<th data-cle="${k}" class="${cls} ${cle === k ? "tri" + (asc ? " asc" : "") : ""}">${label}</th>`;
    const alertes = d.alertes || {};
    const grouper = this.$root.find("#b2b-grouper").is(":checked");
    if (grouper) {
      // Une section par secteur (ordre des secteurs), puis par ville, puis par urgence.
      const ordre = (d.secteurs || []).map((s) => s.nom);
      const rang = (l) => { const i = ordre.indexOf(b2b_secteur(l)); return i < 0 ? 999 : i; };
      lignes.sort((a, b) => rang(a) - rang(b) || ((a.geo || {}).ville || "").localeCompare((b.geo || {}).ville || "") || b.score - a.score);
    }
    const desc = {};
    (d.secteurs || []).forEach((s) => { desc[s.nom] = s.description; });
    let secteur_courant = null;
    const ligne_html = (l) => {
      const t = l.tendance || {};
      const tend = t.variation == null ? '<span class="b2b-muted">—</span>'
        : `<span class="b2b-tend ${t.variation >= 0 ? "up" : "down"}">${t.variation >= 0 ? "▲" : "▼"} ${Math.round(Math.abs(t.variation) * 100)} %</span>`;
      const acts = Object.entries(l.actions_90 || {}).map(([a, n]) => `${B2B_ACTIONS[a] || a} ×${n}`).join(", ");
      const fiche = l.derniere_connexion
        ? `${b2b_j(l.jours_depuis_connexion)} <span class="b2b-muted">· ${l.connexions_90} / 90 j</span>` +
          (acts ? `<br><span class="b2b-muted">${b2b_esc(acts)}</span>` : "")
        : `<span class="b2b-muted">${l.acces_fiche ? "jamais" : "accès désactivé"}</span>`;
      const r = l.ristourne || {};
      const p = r.palier;
      const rist = p ? `${p.taux} %` + (p.prochain ? `<br><span class="b2b-muted">+${b2b_m(p.prochain.manque)} → ${p.prochain.taux} %</span>` : "")
        : '<span class="b2b-muted">—</span>';
      const badges = (l.alertes || []).map((a) => `<span class="b2b-badge a${(alertes[a] || {}).poids || 1}" title="${b2b_esc((alertes[a] || {}).explication)}">${b2b_esc((alertes[a] || {}).libelle || a)}</span>`).join(" ")
        || '<span class="b2b-badge ok">RAS</span>';
      // Badge Paiement (badges_client) sous le nom ; dernière relance automatique (relances_pro) sous les alertes.
      const bp = l.badge_paiement || {};
      const ra = l.relance_auto;
      const relance = ra ? `<br><span class="b2b-visite-res" title="${b2b_esc(ra.detail || "")}">📩 ${b2b_esc(ra.type)} · ${b2b_date(ra.le)}${ra.livre_le ? ` → livré le ${b2b_date(ra.livre_le)}` : ""}</span>` : "";
      const v = l.visite || {};
      let visite = l.derniere_visite ? b2b_j(l.jours_depuis_visite) : '<span class="b2b-muted">jamais</span>';
      if (v.derniere) {
        visite += `<br><span class="b2b-visite-res">${b2b_esc(v.derniere.resultat || "réalisée")}${v.derniere.date_relance ? ` · relance ${b2b_date(v.derniere.date_relance)}` : ""}</span>`;
      }
      if (v.prochaine) {
        visite += `<br><span class="b2b-badge ok" title="Tournée ${b2b_esc(v.prochaine.tournee)}">🧭 ${b2b_date(v.prochaine.date)}</span>`;
      }
      const g = l.geo || {};
      const zone = g.ville || g.gouvernorat
        ? `${b2b_esc(g.ville)}${g.gouvernorat && g.gouvernorat !== g.ville ? ` <span class="b2b-muted">(${b2b_esc(g.gouvernorat)})</span>` : ""}`
        : '<span class="b2b-muted">—</span>';
      const km = this.autour && l._km != null ? `<br><span class="b2b-muted">${l._km < 1 ? "< 1" : Math.round(l._km)} km</span>` : "";
      return `<tr class="b2b-ligne" data-client="${b2b_esc(l.client)}">
        <td class="coche"><input type="checkbox" class="b2b-coche" data-client="${b2b_esc(l.client)}" ${this.selection.has(l.client) ? "checked" : ""}></td>
        <td><div class="b2b-nom">${b2b_esc(l.nom)}</div>
            ${bp.badge && window.aw_badges ? window.aw_badges.pastille(bp.badge, bp.detail) + "<br>" : ""}
            ${l.retour_aramex && window.aw_badges ? window.aw_badges.pastille(l.retour_aramex.badge, l.retour_aramex.detail) + "<br>" : ""}
            <span class="b2b-badge groupe">${b2b_esc(l.groupe)}</span>
            <span class="b2b-muted">${b2b_esc(l.commercial || "sans commercial")}${l.telephone ? " · " + b2b_esc(l.telephone) : ""}</span></td>
        <td>${zone}${!grouper ? `<br><span class="b2b-muted">${b2b_esc(b2b_secteur(l))}</span>` : ""}${g.lien ? ` <a href="${b2b_esc(g.lien)}" target="_blank" title="Google Maps">🗺</a>` : ""}${km}</td>
        <td class="num"><b>${b2b_m(l.ca_ht)}</b></td>
        <td class="num">${l.nb_bl}</td>
        <td class="num">${b2b_m(l.panier)}</td>
        <td class="num">${l.rythme ? l.rythme + " j" : '<span class="b2b-muted">—</span>'}</td>
        <td>${b2b_j(l.jours_depuis_bl)}<br><span class="b2b-muted">${b2b_date(l.derniere_bl)}</span></td>
        <td>${tend}</td>
        <td class="num">${l.impaye > 1 ? `<b style="color:#b91c1c">${b2b_m(l.impaye)}</b>` : '<span class="b2b-muted">—</span>'}</td>
        <td>${fiche}</td>
        <td>${rist}</td>
        <td>${visite}</td>
        <td>${badges}${relance}</td>
        <td class="b2b-actions" style="white-space:nowrap;">
          <button class="btn btn-xs btn-default b2b-historique" data-client="${b2b_esc(l.client)}" title="Historique client">📜</button>
          <button class="btn btn-xs btn-default b2b-visite" data-client="${b2b_esc(l.client)}" title="Noter une visite">🤝</button>
          <button class="btn btn-xs btn-default b2b-commercial-btn" data-client="${b2b_esc(l.client)}" title="Rattacher un commercial">👤</button>
          <a class="btn btn-xs btn-default" href="/app/customer/${encodeURIComponent(l.client)}" target="_blank" title="Ouvrir la fiche">↗</a>
        </td></tr>`;
    };
    const html = lignes.map((l) => {
      let entete = "";
      if (grouper && b2b_secteur(l) !== secteur_courant) {
        secteur_courant = b2b_secteur(l);
        const du_secteur = lignes.filter((x) => b2b_secteur(x) === secteur_courant);
        const tous_coches = du_secteur.every((x) => this.selection.has(x.client));
        entete = `<tr class="b2b-secteur"><td class="coche"><input type="checkbox" class="b2b-coche-secteur" data-secteur="${b2b_esc(secteur_courant)}" ${tous_coches ? "checked" : ""} title="Tout cocher ce secteur"></td>
          <td colspan="14">${b2b_esc(secteur_courant)} <span class="b2b-muted">· ${du_secteur.length} client(s)</span><span class="desc">${b2b_esc(desc[secteur_courant] || "")}</span></td></tr>`;
      }
      return entete + ligne_html(l);
    }).join("");
    const tous = lignes.length && lignes.every((l) => this.selection.has(l.client));
    this.$root.find("#b2b-liste").html(lignes.length ? `<table class="b2b-table"><thead><tr>
        <th class="coche"><input type="checkbox" id="b2b-coche-tout" ${tous ? "checked" : ""} title="Tout cocher"></th>
        ${th("Client", "nom")}${th(this.autour ? "Zone · km" : "Zone", this.autour ? "km" : "zone")}${th("CA HT", "ca_ht", "num")}${th("BL", "nb_bl", "num")}${th("Panier", "panier", "num")}
        ${th("Rythme", "rythme", "num")}${th("Dernier BL", "jours_depuis_bl")}${th("Tendance 6 m", "tendance")}
        ${th("Impayé", "impaye", "num")}${th("Fiche client", "connexion")}${th("Ristourne", "ca_ht_annee")}
        ${th("Visite", "visite")}${th("Alertes", "score")}<th></th></tr></thead><tbody>${html}</tbody></table>
        <div class="b2b-muted" style="padding:6px 8px;">${lignes.length} client(s)</div>`
      : '<div class="b2b-vide">Aucun client pour ces filtres.</div>');
    this.maj_selection();
  }

  // ---------------------------------------------------------------- relances automatiques des pros

  async charger_relances(etat) {
    const $d = this.$root.find("#b2b-relances");
    let r = etat;
    try {
      r = r || (await frappe.call({ method: "customization_app.relances_pro.etat" })).message || {};
    } catch (e) {
      $d.find(".corps").html('<div class="b2b-vide">Les relances automatiques n’ont pas pu être lues.</div>');
      return;
    }
    this.relances = r;
    const rg = r.reglage || {}, pt = r.par_type || {}, e = r.ecartes || {};
    const etat_txt = !r.actif ? "Éteintes" : r.attente ? "En attente" : "En marche";
    const repartition = Object.entries(pt).filter(([, n]) => n).map(([t, n]) => `${n} « ${b2b_esc(t)} »`).join(", ");
    $d.find("summary").html(`📩 Relances automatiques <span class="b2b-badge ${r.actif && !r.attente ? "ok" : "a1"}">${etat_txt}</span>
      <span class="b2b-muted" style="font-weight:400;"> ${r.attente ? b2b_esc(r.attente) + " " : ""}Au prochain passage : ${r.candidats || 0} message(s)${e.en_attente ? `, ${e.en_attente} autres les jours suivants` : ""}.</span>`);
    const motifs = [["paiement", "titre impayé ou mauvais payeur"], ["refus_sms", "refusent les SMS"], ["sans_mobile", "sans numéro de mobile"],
      ["recent", `déjà relancés depuis moins de ${rg.jours_entre_messages} jours`], ["deja_dit", "déjà prévenus pour cette situation"], ["bon_en_cours", "ont déjà un code en cours"]]
      .filter((m) => e[m[0]]).map((m) => `${e[m[0]]} ${m[1]}`).join(" · ");
    const oui = (v) => (Number(v) ? "✅" : "⛔");
    const code = (p) => (Number(p) > 0 ? `avec un code de ${Number(p)} %, hors installation` : "sans code");
    const bilan = (r.bilan || []).map((b) => `« ${b2b_esc(b.type)} » : ${b.envoyes} envoyé(s), ${b.livres} client(s) livré(s) ensuite`).join(" · ");
    $d.find(".corps").html(`<div style="font-size:12.5px;margin-top:10px;line-height:1.55;">
      Chaque matin (10 h 15), un pro des groupes <b>${b2b_esc((r.groupes || []).join(", ") || "aucun")}</b> reçoit un SMS, et un e-mail s’il a une adresse, selon sa situation dans ce tableau.
      Un seul message à la fois, jamais deux en moins de <b>${rg.jours_entre_messages} jours</b>, <b>${rg.max_par_jour}</b> par jour au plus (les plus gros clients d’abord), rien pour un client au badge « Attention impayé » ou « Mauvais payeur ».
      <ul style="padding-left:18px;margin:8px 0;">
        <li>${oui(rg.palier_actif)} <b>Palier de ristourne</b> : il lui manque au plus ${Number(rg.palier_part)} % du palier suivant — « Il vous manque 521 DT… ». Sans remise.</li>
        <li>${oui(rg.bienvenue_actif)} <b>Jamais acheté</b> : présentation de son espace pro, ${code(rg.bienvenue_pourcent)}.</li>
        <li>${oui(rg.perdu_actif)} <b>Perdu</b> : a déjà acheté, rien depuis 12 mois, ${code(rg.perdu_pourcent)}.</li>
        <li>${oui(rg.retard_actif)} <b>En retard</b> : silence plus long que 1,5 × son rythme et d’au moins ${rg.retard_jours_min} jours — « Cela fait N jours sans commande ». Sans remise.</li>
      </ul>
      <b>Au prochain passage : ${r.candidats || 0} message(s)</b>${repartition ? ` (${repartition})` : ""}${e.en_attente ? ` — ${e.en_attente} autres attendent les jours suivants` : ""}.
      ${motifs ? `<br>Écartés : ${motifs}.` : ""}
      ${bilan ? `<br><b>Bilan</b> — ${bilan}.` : ""}
      ${r.simules ? '<br><span class="b2b-muted">Sur ce poste de développement, rien ne part : les envois sont simulés.</span>' : ""}
      <div style="margin-top:8px;">
        ${r.peut_regler ? '<button class="btn btn-default btn-xs b2b-regler">⚙ Régler</button> <a class="btn btn-default btn-xs" href="/app/config-modeles-sms" target="_blank">✏️ Textes des SMS</a>' : ""}
        <a class="btn btn-default btn-xs" href="/app/relance-pro" target="_blank">📜 Journal des relances</a>
      </div>
      ${(r.exemples || []).length ? `<h6 style="margin-top:12px;">Les messages du prochain passage</h6>` : ""}
      ${(r.exemples || []).slice(0, 8).map((x) => `<div class="b2b-note" style="background:var(--bg-light-gray,#f8fafc);border-color:var(--border-color,#e2e8f0);white-space:pre-wrap;"><b>${b2b_esc(x.nom)}</b> <span class="b2b-muted">· ${b2b_esc(x.groupe)} · ${b2b_esc(x.type)} · ${b2b_esc(x.detail || "")}</span>\n${b2b_esc(x.sms)}</div>`).join("")}
    </div>`);
  }

  regler_relances() {
    const r = this.relances || {}, rg = r.reglage || {};
    const tous = (this.donnees || {}).groupes || [];
    const coches = String(rg.groupes || "").split("\n").map((g) => g.trim());
    const dlg = new frappe.ui.Dialog({
      title: "Régler les relances automatiques des pros",
      fields: [
        { fieldname: "actif", fieldtype: "Check", label: "Relances en marche", default: Number(rg.actif) ? 1 : 0 },
        { fieldname: "date_debut", fieldtype: "Date", label: "Les envois commencent le", default: rg.date_debut, reqd: 1 },
        { fieldtype: "Column Break" },
        { fieldname: "jours_entre_messages", fieldtype: "Int", label: "Jours au moins entre deux messages au même client", default: rg.jours_entre_messages },
        { fieldname: "max_par_jour", fieldtype: "Int", label: "Messages par jour au plus", default: rg.max_par_jour },
        { fieldtype: "Section Break", label: "Groupes concernés" },
        ...tous.map((g, i) => ({ fieldname: "groupe_" + i, fieldtype: "Check", label: g, default: coches.includes(g) ? 1 : 0 })),
        { fieldtype: "Section Break", label: "Palier de ristourne — sans remise" },
        { fieldname: "palier_actif", fieldtype: "Check", label: "Prévenir le client proche du palier suivant", default: Number(rg.palier_actif) ? 1 : 0 },
        { fieldtype: "Column Break" },
        { fieldname: "palier_part", fieldtype: "Float", label: "Proche = il manque au plus (% du palier)", default: rg.palier_part },
        { fieldtype: "Section Break", label: "En retard sur son rythme — sans remise" },
        { fieldname: "retard_actif", fieldtype: "Check", label: "Relancer le client en retard", default: Number(rg.retard_actif) ? 1 : 0 },
        { fieldtype: "Column Break" },
        { fieldname: "retard_jours_min", fieldtype: "Int", label: "Pas avant (jours sans livraison)", default: rg.retard_jours_min },
        { fieldtype: "Section Break", label: "Jamais acheté, et perdu (rien depuis 12 mois)" },
        { fieldname: "bienvenue_actif", fieldtype: "Check", label: "Écrire au pro qui n’a jamais acheté", default: Number(rg.bienvenue_actif) ? 1 : 0 },
        { fieldname: "bienvenue_pourcent", fieldtype: "Float", label: "Code offert (%), 0 = sans code", default: rg.bienvenue_pourcent },
        { fieldtype: "Column Break" },
        { fieldname: "perdu_actif", fieldtype: "Check", label: "Écrire au pro perdu", default: Number(rg.perdu_actif) ? 1 : 0 },
        { fieldname: "perdu_pourcent", fieldtype: "Float", label: "Code offert (%), 0 = sans code", default: rg.perdu_pourcent },
        { fieldtype: "Column Break" },
        { fieldname: "code_validite_jours", fieldtype: "Int", label: "Code valable (jours)", default: rg.code_validite_jours },
        { fieldname: "redite_mois", fieldtype: "Int", label: "Pas deux fois en moins de (mois)", default: rg.redite_mois },
        { fieldtype: "Section Break" },
        { fieldname: "lien_fiche", fieldtype: "Data", label: "Lien de l’espace pro dans les messages", default: rg.lien_fiche,
          description: "Vide : " + (r.lien || "") },
      ],
      primary_action_label: "Enregistrer",
      primary_action: async (v) => {
        const valeurs = Object.assign({}, v, { groupes: tous.filter((g, i) => v["groupe_" + i]) });
        ["actif", "palier_actif", "retard_actif", "bienvenue_actif", "perdu_actif"].forEach((k) => { valeurs[k] = v[k] ? 1 : 0; });
        ["bienvenue_pourcent", "perdu_pourcent", "max_par_jour"].forEach((k) => { valeurs[k] = v[k] || 0; });
        valeurs.lien_fiche = v.lien_fiche || "";
        const res = await frappe.call({ method: "customization_app.relances_pro.regler", type: "POST", args: { valeurs }, freeze: true });
        dlg.hide();
        frappe.show_alert({ message: "Réglage enregistré", indicator: "green" });
        this.charger_relances(res.message);
      },
    });
    dlg.show();
  }

  // ---------------------------------------------------------------- demandes reçues du site

  async charger_demandes(donnees) {
    const $d = this.$root.find("#b2b-demandes");
    let r = donnees;
    try {
      r = r || (await frappe.call({ method: "customization_app.relances_pro.demandes" })).message || {};
    } catch (e) {
      $d.find(".corps").html('<div class="b2b-vide">Les demandes du site n’ont pas pu être lues.</div>');
      return;
    }
    const liste = r.demandes || [];
    $d.find("summary").html(`📥 Demandes reçues du site <span class="b2b-badge ${r.nouvelles ? "a3" : "ok"}">${r.nouvelles ? r.nouvelles + " à appeler" : "aucune en attente"}</span>
      <span class="b2b-muted" style="font-weight:400;"> ${liste.length} demande(s) sur ${r.jours} jours : « Devenir client pro » et candidatures de techniciens partenaires.</span>`);
    if (r.nouvelles) $d.attr("open", "open");
    $d.find(".corps").html(liste.length ? `<div class="b2b-scroll" style="margin-top:10px;"><table class="b2b-table"><thead><tr>
        <th>Reçue</th><th>Demande</th><th>Qui</th><th>Téléphone</th><th>Lieu</th><th>État</th><th></th></tr></thead><tbody>
        ${liste.map((d) => `<tr>
          <td>${b2b_j(d.jours)}<br><span class="b2b-muted">${b2b_date(d.recu_le)}</span></td>
          <td><span class="b2b-badge groupe">${b2b_esc(d.genre)}</span>${d.aussi_client_pro ? '<br><span class="b2b-muted">veut aussi être client pro</span>' : ""}</td>
          <td><div class="b2b-nom">${b2b_esc(d.qui)}</div><span class="b2b-muted">${b2b_esc(d.contact || "")}</span>
            ${d.client ? `<br><span class="b2b-badge ok" title="Ce numéro est déjà sur une fiche client">déjà client : ${b2b_esc(d.client)}${d.client_groupe ? " (" + b2b_esc(d.client_groupe) + ")" : ""}</span>` : ""}</td>
          <td>${d.telephone ? `<a href="tel:${b2b_esc(d.telephone)}">${b2b_esc(d.telephone)}</a>` : "—"}</td>
          <td>${b2b_esc(d.lieu || "—")}</td>
          <td><span class="b2b-badge ${d.nouvelle ? "a3" : "a1"}">${d.nouvelle ? "À appeler" : b2b_esc(d.statut)}</span></td>
          <td style="white-space:nowrap;">${d.nouvelle ? `<button class="btn btn-xs btn-default b2b-demande-appelee" data-doctype="${b2b_esc(d.doctype)}" data-nom="${b2b_esc(d.nom)}">✅ Appelé</button>` : ""}
            <a class="btn btn-xs btn-default" href="/app/${d.doctype === "Lead" ? "lead" : "candidature-partenaire"}/${encodeURIComponent(d.nom)}" target="_blank" title="Ouvrir la demande">↗</a></td>
        </tr>`).join("")}</tbody></table></div>`
      : '<div class="b2b-vide">Aucune demande reçue du site sur la période.</div>');
  }

  async demande_appelee(doctype, nom) {
    const r = await frappe.call({ method: "customization_app.relances_pro.demande_appelee", type: "POST", args: { doctype, nom }, freeze: true });
    this.charger_demandes(r.message);
  }

  // ---------------------------------------------------------------- tournée commerciale

  planifier(clients) {
    if (!clients.length) return;
    const d = this.donnees || {};
    const tournees = d.tournees || [];
    const opt_t = [""].concat(tournees.map((t) => t.name));
    const libelle_t = (n) => { const t = tournees.find((x) => x.name === n); return t ? `${t.name} — ${b2b_date(t.date)} · ${t.commercial || "?"} · ${t.nb_visites} visite(s)` : n; };
    const employes = d.commerciaux_employes || [];
    const dlg = new frappe.ui.Dialog({
      title: `Mettre ${clients.length} client(s) en tournée`,
      fields: [
        { fieldname: "mode", fieldtype: "Select", label: "Tournée", options: ["Nouvelle tournée"].concat(tournees.length ? ["Tournée existante"] : []).join("\n"), default: "Nouvelle tournée", reqd: 1 },
        { fieldname: "tournee", fieldtype: "Select", label: "Tournée existante (en cours)", options: opt_t.join("\n"),
          depends_on: "eval:doc.mode=='Tournée existante'", description: tournees.map((t) => libelle_t(t.name)).join("<br>") },
        { fieldname: "commercial", fieldtype: "Select", label: "Commercial", options: [""].concat(employes.map((e) => e.employee)).join("\n"),
          depends_on: "eval:doc.mode=='Nouvelle tournée'", description: employes.map((e) => `${e.employee} = ${e.nom}`).join(" · ") },
        { fieldname: "date_tournee", fieldtype: "Date", label: "Date de la tournée", default: frappe.datetime.add_days(frappe.datetime.get_today(), 1), depends_on: "eval:doc.mode=='Nouvelle tournée'" },
        { fieldname: "objectif", fieldtype: "Small Text", label: "Objectif (facultatif)", depends_on: "eval:doc.mode=='Nouvelle tournée'" },
        { fieldname: "liste", fieldtype: "HTML", options: `<div class="b2b-muted" style="font-size:12px">${clients.map((c) => b2b_esc(((d.lignes || []).find((l) => l.client === c) || {}).nom || c)).join(" · ")}</div>` },
      ],
      primary_action_label: "Planifier",
      primary_action: async (v) => {
        const existante = v.mode === "Tournée existante";
        if (existante && !v.tournee) { frappe.msgprint("Choisissez la tournée."); return; }
        if (!existante && !v.commercial) { frappe.msgprint("Choisissez le commercial."); return; }
        dlg.hide();
        const r = (await frappe.call({ method: B2B_API + ".planifier_visites", args: {
          clients, tournee: existante ? v.tournee : null, commercial: existante ? null : v.commercial,
          date_tournee: existante ? null : v.date_tournee, objectif: existante ? null : v.objectif || "" } })).message || {};
        this.selection.clear();
        frappe.msgprint({
          title: "Tournée planifiée", indicator: "green",
          message: `Tournée <b>${b2b_esc(r.tournee)}</b> du ${b2b_date(r.date)} : ${(r.ajoutes || []).length} client(s) ajouté(s)` +
            ((r.deja || []).length ? `, ${r.deja.length} déjà dedans` : "") +
            `.<br>${frappe.utils.get_form_link("Tache de travail", r.tache, true)} · ` +
            `<a href="/app/ma-tournee?tache=${encodeURIComponent(r.tache)}">🧭 Ouvrir Ma Tournée</a>`,
        });
        this.charger();
      },
    });
    dlg.show();
  }

  // ---------------------------------------------------------------- fiche d'un client

  async ouvrir_fiche(client) {
    let f;
    try {
      f = (await frappe.call({ method: B2B_API + ".fiche", args: { client } })).message || {};
    } catch (e) { return; }
    const l = f.ligne || {};
    const dlg = new frappe.ui.Dialog({ title: `${l.nom || client} — ${l.groupe || ""}`, size: "extra-large" });
    const maxCa = Math.max(1, ...(f.mois || []).map((m) => m.ca_ht));
    const maxConn = Math.max(1, ...(f.mois || []).map((m) => m.connexions + m.actions));
    const mois = (f.mois || []).map((m) => `<tr><td>${b2b_esc(m.mois)}</td>
      <td class="num">${b2b_m(m.ca_ht)}</td><td><span class="b2b-barre-mois" style="width:${Math.round(120 * m.ca_ht / maxCa)}px"></span></td>
      <td class="num">${m.nb_bl}</td>
      <td class="num">${m.connexions}${m.actions ? ` <span class="b2b-muted">+${m.actions} actions</span>` : ""}</td>
      <td><span class="b2b-barre-mois conn" style="width:${Math.round(80 * (m.connexions + m.actions) / maxConn)}px"></span></td></tr>`).join("");
    const familles = (f.familles || []).map((x) => `<tr><td>${b2b_esc(x.famille)}</td><td class="num">${b2b_m(x.ht)}</td><td class="num">${x.qte}</td></tr>`).join("")
      || '<tr><td colspan="3" class="b2b-muted">Aucune livraison sur 12 mois.</td></tr>';
    const articles = (f.articles || []).map((x) => `<tr><td>${b2b_esc(x.item_name || x.item_code)}</td><td class="num">${b2b_m(x.ht)}</td><td class="num">${x.qte}</td><td>${b2b_date(x.dernier)}</td></tr>`).join("");
    const bls = (f.bls || []).map((b) => `<tr><td>${frappe.utils.get_form_link("Delivery Note", b.name, true)}</td><td>${b2b_date(b.posting_date)}</td>
      <td class="num">${b2b_m(b.base_net_total)}</td><td>${b.is_return ? '<span class="b2b-badge a2">retour</span>' : b2b_esc(b.status)}</td></tr>`).join("")
      || '<tr><td colspan="4" class="b2b-muted">Aucun bon de livraison.</td></tr>';
    const actions = (f.actions || []).map((a) => `<tr><td>${frappe.datetime.str_to_user(String(a.logging_time).slice(0, 16))}</td>
      <td>${b2b_esc(B2B_ACTIONS[a.action || "connexion"] || a.action)}</td><td>${b2b_esc(a.detail || "")}</td></tr>`).join("")
      || '<tr><td colspan="3" class="b2b-muted">Jamais connecté à sa fiche client.</td></tr>';
    const listes = (f.listes || []).map((x) => `<tr><td>${frappe.utils.get_form_link("Liste prix documents", x.name, true)}</td>
      <td>${frappe.datetime.str_to_user(String(x.creation).slice(0, 16))}</td><td>${b2b_esc(x.liste_des_prix)}</td></tr>`).join("");
    const comm = (f.commentaires || []).map((c) => `<tr><td style="white-space:nowrap">${frappe.datetime.str_to_user(String(c.creation).slice(0, 10))}</td>
      <td>${b2b_esc(c.comment_by || c.comment_email)}</td><td>${b2b_esc(c.content)}</td></tr>`).join("");
    const visites = (f.visites || []).map((v) => `<tr><td style="white-space:nowrap">${b2b_date(v.date_tournee)}</td>
      <td>${b2b_esc(v.commercial || "")}</td><td><span class="b2b-badge ${v.statut === "Réalisée" ? "ok" : v.statut === "Annulée" ? "a1" : "groupe"}">${b2b_esc(v.statut)}</span></td>
      <td>${b2b_esc(v.resultat || "")}${v.niveau_interet ? ` <span class="b2b-muted">(intérêt ${b2b_esc(v.niveau_interet)})</span>` : ""}
        ${v.montant_potentiel ? `<br><span class="b2b-muted">potentiel ${b2b_m(v.montant_potentiel)}</span>` : ""}</td>
      <td>${b2b_esc(v.resume_discussion || "")}${v.prochaine_action ? `<br><b>→ ${b2b_esc(v.prochaine_action)}</b>` : ""}
        ${v.date_relance ? `<br><span class="b2b-muted">relance ${b2b_date(v.date_relance)}${v.tache_relance ? " · " + frappe.utils.get_form_link("Tache de travail", v.tache_relance, true) : ""}</span>` : ""}
        ${v.opportunite ? `<br>${frappe.utils.get_form_link("Opportunity", v.opportunite, true)}` : ""}</td>
      <td><a href="/app/ma-tournee?tache=${encodeURIComponent(v.tache_de_travail || "")}" title="Ouvrir dans Ma Tournée">🧭</a></td></tr>`).join("");
    const r = l.ristourne || {};
    const p = r.palier;
    const alertes = (l.alertes || []).map((a) => `<div>• <b>${b2b_esc((f.alertes[a] || {}).libelle || a)}</b> — ${b2b_esc((f.alertes[a] || {}).explication || "")}</div>`).join("");
    const t = l.tendance || {};
    dlg.$body.html(`<div class="b2b-fiche">
      ${alertes ? `<div class="b2b-note">${alertes}</div>` : ""}
      <div class="grille">
        <div class="case"><div class="t">CA HT 12 mois</div><div class="v">${b2b_m(l.ca_ht)}</div><div class="b2b-muted">${l.nb_bl} BL · panier ${b2b_m(l.panier)}</div></div>
        <div class="case"><div class="t">Rythme</div><div class="v">${l.rythme ? l.rythme + " j" : "—"}</div><div class="b2b-muted">dernier BL ${b2b_j(l.jours_depuis_bl)}</div></div>
        <div class="case"><div class="t">Tendance 6 m</div><div class="v">${t.variation == null ? "—" : (t.variation >= 0 ? "▲ " : "▼ ") + Math.round(Math.abs(t.variation) * 100) + " %"}</div><div class="b2b-muted">${b2b_m(t.avant)} → ${b2b_m(t.recent)}</div></div>
        <div class="case"><div class="t">Impayé</div><div class="v">${b2b_m(l.impaye)}</div></div>
        <div class="case"><div class="t">Fiche client</div><div class="v">${l.derniere_connexion ? b2b_j(l.jours_depuis_connexion) : "jamais"}</div><div class="b2b-muted">${l.connexions_90} connexions / 90 j</div></div>
        <div class="case"><div class="t">Ristourne ${new Date().getFullYear()}</div><div class="v">${p ? p.taux + " %" : "—"}</div>
          <div class="b2b-muted">CA année ${b2b_m(l.ca_ht_annee)}${p && p.prochain ? ` · +${b2b_m(p.prochain.manque)} pour ${p.prochain.taux} %` : ""}${r.acquise != null ? ` · acquise ${b2b_m(r.acquise)}, utilisée ${b2b_m(r.utilisee)}` : ""}</div>
          ${(r.comptes_lies || []).length ? `<div class="b2b-muted">Compté avec ${b2b_esc(r.comptes_lies.join(", "))} : ${b2b_m(r.ca_commun)} d’achats à eux tous, une seule cagnotte.</div>` : ""}
          ${b2b_voit_ristournes() ? '<div style="margin-top:4px;"><a class="btn btn-xs btn-default" href="/app/ristournes" target="_blank" title="Barèmes, gains et cagnottes">💰 Ristournes</a></div>' : ""}</div>
        <div class="case"><div class="t">Commercial</div><div class="v" style="font-size:13px">${b2b_esc(l.commercial || "—")}</div><div class="b2b-muted">visite ${l.derniere_visite ? b2b_date(l.derniere_visite) : "jamais"}</div></div>
        <div class="case"><div class="t">Zone</div><div class="v" style="font-size:13px">${b2b_esc(b2b_secteur(l))}</div>
          <div class="b2b-muted">${b2b_esc((l.geo || {}).ville || "")}${(l.geo || {}).gouvernorat ? ` (${b2b_esc(l.geo.gouvernorat)})` : ""}${(l.geo || {}).ligne ? `<br>${b2b_esc(l.geo.ligne)}` : ""}${(l.geo || {}).lien ? ` <a href="${b2b_esc(l.geo.lien)}" target="_blank">🗺 carte</a>` : ""}</div>
          ${(l.geo || {}).lat != null ? `<div style="margin-top:4px;">${[5, 10, 20].map((k) => `<button class="btn btn-xs btn-default b2b-autour-btn" data-km="${k}">📍 Autour ${k} km</button>`).join(" ")}</div>` : '<div class="b2b-muted">pas de position GPS</div>'}</div>
      </div>
      <h5>Mois par mois</h5>
      <table><thead><tr><th>Mois</th><th class="num">CA HT</th><th></th><th class="num">BL</th><th class="num">Connexions</th><th></th></tr></thead><tbody>${mois}</tbody></table>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;">
        <div><h5>Familles achetées (12 mois)</h5><table><thead><tr><th>Famille</th><th class="num">HT</th><th class="num">Qté</th></tr></thead><tbody>${familles}</tbody></table></div>
        <div><h5>Articles les plus achetés</h5><table><thead><tr><th>Article</th><th class="num">HT</th><th class="num">Qté</th><th>Dernier</th></tr></thead><tbody>${articles || '<tr><td colspan="4" class="b2b-muted">—</td></tr>'}</tbody></table></div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;">
        <div><h5>Dernières livraisons</h5><table><tbody>${bls}</tbody></table></div>
        <div><h5>Sur sa fiche client</h5><table><tbody>${actions}</tbody></table>
          ${listes ? `<h5>Listes de prix</h5><table><tbody>${listes}</tbody></table>` : ""}</div>
      </div>
      <h5>Visites commerciales (tournées)</h5>
      ${visites ? `<table><thead><tr><th>Date</th><th>Commercial</th><th>Statut</th><th>Résultat</th><th>Compte rendu · suite</th><th></th></tr></thead><tbody>${visites}</tbody></table>`
        : '<div class="b2b-muted">Aucune visite dans une tournée commerciale. « 🧭 Mettre en tournée » pour en planifier une.</div>'}
      ${comm ? `<h5>Commentaires</h5><table><tbody>${comm}</tbody></table>` : ""}
    </div>`);
    dlg.$body.on("click", ".b2b-autour-btn", (e) => {
      const g = l.geo || {};
      this.autour = { client, nom: l.nom || client, km: Number(e.currentTarget.dataset.km), lat: g.lat, lng: g.lng };
      this.secteurs = [];
      this.$root.find("#b2b-ville").val("");
      dlg.hide();
      this.rendre();
    });
    dlg.set_primary_action("🧭 Mettre en tournée", () => { dlg.hide(); this.planifier([client]); });
    dlg.set_secondary_action_label("🤝 Visite faite (hors tournée)");
    dlg.set_secondary_action(() => { dlg.hide(); this.visite(client); });
    dlg.show();
  }

  // ---------------------------------------------------------------- actions

  visite(client) {
    const d = new frappe.ui.Dialog({
      title: "Visite commerciale",
      fields: [{ fieldname: "note", fieldtype: "Small Text", label: "Ce qui s’est dit (facultatif)" }],
      primary_action_label: "Enregistrer la visite d’aujourd’hui",
      primary_action: async (v) => {
        d.hide();
        await frappe.call({ method: B2B_API + ".visite_faite", args: { client, note: v.note || "" } });
        frappe.show_alert({ message: "Visite enregistrée sur la fiche client.", indicator: "green" });
        this.charger();
      },
    });
    d.show();
  }

  rattacher(client) {
    const options = [""].concat((this.donnees || {}).commerciaux || []);
    const d = new frappe.ui.Dialog({
      title: "Commercial du client",
      fields: [{ fieldname: "sales_person", fieldtype: "Select", label: "Commercial", options: options.join("\n") }],
      primary_action_label: "Rattacher",
      primary_action: async (v) => {
        d.hide();
        await frappe.call({ method: B2B_API + ".rattacher_commercial", args: { client, sales_person: v.sales_person || null } });
        frappe.show_alert({ message: v.sales_person ? `Rattaché à ${v.sales_person}.` : "Plus de commercial rattaché.", indicator: "green" });
        this.charger();
      },
    });
    d.show();
  }
}

const PLAFONDS_API = "customization_app.plafonds_b2b";
const plafond_m = (v) => format_currency(Number(v) || 0, "TND", 3);

function plafond_ligne_html(l, modification, selectionne = false) {
  const d = modification || { actif: !!l.manuel_actif, montant: l.plafond_manuel, remarque: l.remarque || "" };
  const e = b2b_esc;
  const label = l.depasse ? "Dépassé" : l.atteint ? "Atteint" : l.a_rapprocher > 0.001 ? "À rapprocher" : !l.plafond_effectif ? "Paiement avant livraison" : "Disponible";
  const badge = window.aw_badges?.pastille(l.badge_paiement, l.detail_badge) || e(l.badge_paiement || "Sans badge");
  return `<tr class="b2b-plafond-ligne" data-client="${e(l.client)}">
    <td>${l.peut_modifier_accord ? `<input type="checkbox" class="bp-selection" aria-label="Sélectionner ${e(l.nom)}" ${selectionne ? "checked" : ""}> ` : ""}<b>${e(l.nom)}</b><br><span class="b2b-muted">${e(l.groupe)}${l.facture_mensuelle ? " · Facturation mensuelle" : ""}</span>
      ${l.detail_badge ? `<details class="bp-badge"><summary>${badge}</summary>${e(l.detail_badge)}</details>` : `<div class="bp-badge b2b-muted">${badge}</div>`}
      ${l.retour_aramex && window.aw_badges ? "<br>" + window.aw_badges.pastille(l.retour_aramex.badge, l.retour_aramex.detail) : ""}
      <details style="margin-top:7px"><summary>Détail du calcul</summary>
      <div style="min-width:250px;font-size:12px;margin:6px 0">90 jours : ${e(plafond_m(l.encaissements_90))} ÷ 3 = ${e(plafond_m(l.mensuel_90))}<br>
      180 jours : ${e(plafond_m(l.encaissements_180))} ÷ 6 = ${e(plafond_m(l.mensuel_180))}<br>
      Moyenne mensuelle la plus élevée · <b>${e(plafond_m(l.base_mensuelle))}</b><br>
      Plafond brut : ${e(plafond_m(l.base_mensuelle))} × ${e(l.jours_dette)} ÷ 30 = ${e(plafond_m(l.plafond_brut))}<br>
      Arrondi au palier supérieur de ${e(l.palier)} DT : <b>${e(plafond_m(l.plafond_calcule))}</b></div></details>
      ${(l.anomalies || []).length ? `<details><summary>Montants à vérifier</summary><div style="max-width:320px;white-space:normal">${l.anomalies.map(e).join("<br>")}</div></details>` : ""}</td>
    <td>${e(l.condition_paiement)}<br><span class="b2b-muted">${e(l.source_condition)}</span>
      ${l.peut_modifier_accord ? `<br><button type="button" class="btn btn-xs btn-default b2b-profil-client" data-client="${e(l.client)}">Régler l’accord</button>` : ""}</td>
    <td class="num">${e(plafond_m(l.plafond_calcule))}</td>
    <td style="min-width:210px"><label><input type="checkbox" class="bp-manuel" ${d.actif ? "checked" : ""}> Montant manuel</label>
      <input type="number" class="form-control bp-montant" step="0.001" min="0" value="${e(d.montant == null ? "" : d.montant)}" ${d.actif ? "" : "disabled"} aria-label="Plafond manuel de ${e(l.nom)}">
      <input class="form-control bp-remarque" value="${e(d.remarque || "")}" placeholder="Motif (facultatif)" aria-label="Motif pour ${e(l.nom)}" style="margin-top:4px">
      <button class="btn btn-xs btn-primary bp-enregistrer" style="margin-top:5px">Enregistrer</button>
      <button class="btn btn-xs btn-default bp-auto" style="margin-top:5px">Revenir au calcul</button>
      <div class="bp-message b2b-muted" role="status" style="margin-top:4px">${modification ? "Modification non enregistrée" : ""}</div>
      ${l.manuel_modifie_par ? `<div class="b2b-muted" style="font-size:11px">Réglage par ${e(l.manuel_modifie_par)} · ${e(l.manuel_modifie_le)}</div>` : ""}</td>
    <td class="num"><b>${e(plafond_m(l.plafond_effectif))}</b><br><span class="b2b-muted">${l.manuel_actif ? "manuel" : "calculé"}</span></td>
    <td class="num">${e(plafond_m(l.dette_livree))}<br><span class="b2b-muted">${l.taux_utilisation == null ? "—" : e(l.taux_utilisation) + " %"}</span></td>
    <td class="num">${e(plafond_m(l.marge))}</td>
    <td style="min-width:220px"><span class="b2b-badge ${l.atteint ? "a3" : l.a_rapprocher > 0.001 ? "a2" : "ok"}">${label}</span>
      <div style="margin-top:5px">Ristourne : <b>${l.ristourne_suspendue ? "suspendue" : "utilisable si disponible"}</b></div>
      <div class="b2b-muted" style="white-space:normal;margin-top:5px">${e(l.instruction || "")}</div>
      ${l.dette_non_livree ? `<div>Non livré : ${e(plafond_m(l.dette_non_livree))}</div>` : ""}
      ${l.a_rapprocher ? `<div>À rapprocher : ${e(plafond_m(l.a_rapprocher))}</div>` : ""}</td>
  </tr>`;
}

class PlafondsB2B {
  constructor($root) {
    this.$root = $root; this.donnees = null; this.modifications = new Map(); this.sauvegardes = new Set(); this.sequence = 0;
    this.selection = new Set();
    this.visibles = [];
    $root.find("#b2b-plafonds-rafraichir").on("click", () => this.charger());
    const filtrer = () => { this.selection.clear(); this.rendre(); };
    $root.find("#b2b-plafonds-groupe, #b2b-plafonds-etat, #b2b-filtre-mensuel, #b2b-filtre-badge").on("change", filtrer);
    $root.find("#b2b-plafonds-recherche").on("input", filtrer);
    $root.on("change", ".bp-selection", e => {
      const client = e.target.closest("tr").dataset.client;
      if (e.target.checked) this.selection.add(client);
      else this.selection.delete(client);
      this.etat_selection();
    });
    $root.find("#b2b-cocher-tous").on("change", e => {
      this.selection = new Set(e.target.checked ? this.visibles : []);
      $root.find(".bp-selection").prop("checked", e.target.checked);
      this.etat_selection();
    });
    $root.find("#b2b-affecter-selection").on("click", () => {
      if (this.selection.size) $root.trigger("choisir-profil-selection", [Array.from(this.selection)]);
    });
    $root.on("input change", ".bp-manuel, .bp-montant, .bp-remarque", (ev) => {
      const $row = $(ev.currentTarget).closest(".b2b-plafond-ligne"), client = $row.attr("data-client");
      const actif = $row.find(".bp-manuel").prop("checked");
      $row.find(".bp-montant").prop("disabled", !actif);
      this.modifications.set(client, { actif, montant: $row.find(".bp-montant").val(), remarque: $row.find(".bp-remarque").val() });
      $row.find(".bp-message").text("Modification non enregistrée");
    });
    $root.on("click", ".bp-enregistrer, .bp-auto", (ev) => this.enregistrer($(ev.currentTarget).closest(".b2b-plafond-ligne").attr("data-client"), $(ev.currentTarget).hasClass("bp-auto")));
  }
  async charger() {
    const seq = ++this.sequence;
    this.$root.find("#b2b-actions-selection, #b2b-defaut-groupe").prop("hidden", true);
    this.$root.find("#b2b-plafonds-liste").html('<div class="b2b-vide">Calcul des plafonds et lecture des dettes livrées…</div>');
    try {
      const { message } = await frappe.call({ method: PLAFONDS_API + ".tableau" });
      if (seq !== this.sequence) return;
      this.donnees = message || { lignes: [], groupes: [] };
      const $b = this.$root.find("#b2b-filtre-badge"), badge = $b.val();
      $b.html('<option value="">Tous les badges de paiement</option><option value="aucun">Sans badge</option>' +
        (this.donnees.badges || []).map(x => `<option value="${b2b_esc(x)}">${b2b_esc(x)}</option>`).join("")).val(badge || "");
      const guide = this.donnees.guide_badges;
      if (guide) this.$root.find("#b2b-legende-paiement").html(`<p>${b2b_esc(guide.sous_titre)}</p>` +
        guide.badges.map(b => `<p><b>${b2b_esc(b.badge)}</b> · ${b2b_esc(b.phrase)}</p>`).join(""));
      const $g = this.$root.find("#b2b-plafonds-groupe"), choix = $g.val();
      $g.html('<option value="">Tous les groupes</option>' + this.donnees.groupes.map(g => `<option value="${b2b_esc(g)}">${b2b_esc(g)}</option>`).join("")).val(choix || "");
      this.$root.find("#b2b-plafonds-date").text("Calcul au " + b2b_date(this.donnees.date));
      this.rendre();
    } catch (e) {
      if (seq === this.sequence) this.$root.find("#b2b-plafonds-liste").html('<div class="b2b-vide">Le calcul des plafonds est indisponible. Cliquez sur « Rafraîchir les plafonds » pour réessayer.</div>');
    }
  }
  rendre() {
    if (!this.donnees) return;
    const groupe = this.$root.find("#b2b-plafonds-groupe").val(), etat = this.$root.find("#b2b-plafonds-etat").val();
    const mensuel = this.$root.find("#b2b-filtre-mensuel").val(), badge = this.$root.find("#b2b-filtre-badge").val();
    const recherche = String(this.$root.find("#b2b-plafonds-recherche").val() || "").toLocaleLowerCase();
    const rows = this.donnees.lignes.filter(l => (!groupe || groupe === l.groupe) && (!recherche || `${l.nom} ${l.client}`.toLocaleLowerCase().includes(recherche)) &&
      (!mensuel || l.facture_mensuelle === (mensuel === "oui")) && (!badge || l.badge_paiement === badge || l.retour_aramex?.badge === badge || (badge === "aucun" && !l.badge_paiement && !l.retour_aramex)) &&
      (!etat || (etat === "manuel" ? l.manuel_actif : etat === "atteint" ? l.atteint : etat === "a_rapprocher" ? l.a_rapprocher > .001 : etat === "comptant" ? l.plafond_effectif === 0 : l.etat === etat)));
    this.$root.find("#b2b-plafonds-stats").text(`${rows.length} client(s) · ${rows.filter(l => l.atteint).length} plafond(s) atteint(s) · ${rows.filter(l => l.manuel_actif).length} réglage(s) manuel(s)`);
    this.visibles = rows.filter(l => l.peut_modifier_accord).map(l => l.client);
    this.selection = new Set(this.visibles.filter(c => this.selection.has(c)));
    this.$root.find("#b2b-plafonds-liste").html(rows.length ? `<table class="b2b-table"><thead><tr><th>Client et badge de paiement</th><th>Accord de paiement</th><th>Calculé</th><th>Réglage manuel</th><th>Plafond retenu</th><th>Dette livrée</th><th>Disponible</th><th>Situation</th></tr></thead><tbody>${rows.map(l => plafond_ligne_html(l, this.modifications.get(l.client), this.selection.has(l.client))).join("")}</tbody></table>` : '<div class="b2b-vide">Aucun client pour ces filtres.</div>');
    this.$root.find("#b2b-defaut-groupe").prop("hidden", !groupe || !this.donnees.lignes.some(l => l.peut_modifier_accord));
    this.etat_selection();
  }
  etat_selection() {
    const n = this.selection.size;
    this.$root.find("#b2b-actions-selection").prop("hidden", !this.visibles.length);
    this.$root.find("#b2b-cocher-tous").prop("checked", n > 0 && n === this.visibles.length).prop("indeterminate", n > 0 && n < this.visibles.length);
    this.$root.find("#b2b-affecter-selection").prop("disabled", !n);
    this.$root.find("#b2b-total-selection").text(n === 1 ? "1 client sélectionné" : `${n} clients sélectionnés`);
  }
  async enregistrer(client, automatique) {
    if (this.sauvegardes.has(client)) return;
    const l = this.donnees.lignes.find(x => x.client === client);
    const d = this.modifications.get(client) || { actif: l.manuel_actif, montant: l.plafond_manuel, remarque: l.remarque };
    const actif = automatique ? false : !!d.actif;
    const montant = Number(String(d.montant == null ? "" : d.montant).replace(",", "."));
    const ligne = () => this.$root.find(".b2b-plafond-ligne").filter((_i, el) => el.dataset.client === client);
    if (actif && (d.montant === "" || !Number.isFinite(montant) || montant < 0)) {
      ligne().find(".bp-message").text("Saisissez un montant positif ou zéro."); return;
    }
    this.sauvegardes.add(client); ligne().find("button").prop("disabled", true);
    try {
      const { message } = await frappe.call({ method: PLAFONDS_API + ".enregistrer_manuel", type: "POST", args: {
        client, actif: actif ? 1 : 0, montant: Number.isFinite(montant) ? montant : 0,
        modifie_le: l.manuel_modifie_le || "", remarque: d.remarque || "",
      }});
      this.donnees.lignes[this.donnees.lignes.findIndex(x => x.client === client)] = message;
      this.modifications.delete(client);
      ligne().replaceWith(plafond_ligne_html(message, null, this.selection.has(client)));
      ligne().find(".bp-message").text("Réglage enregistré");
    } catch (e) { ligne().find(".bp-message").text("Non enregistré. Vérifiez le message puis rafraîchissez si le plafond a changé."); }
    finally { this.sauvegardes.delete(client); ligne().find("button").prop("disabled", false); }
  }
}

const PROFILS_API = "customization_app.profils_paiement";
const profil_tiers = (p) => p && p.type === "tiers";
const profil_libelle = p => p?.libelle || p?.nom || "Profil à vérifier";
const profil_description = p => p?.description || "Conditions à vérifier";
function profil_date_exemple(jour, jours, fin_mois) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(jour || "") || !Number.isFinite(Number(jours))) return "—";
  const d = new Date(jour + "T00:00:00Z");
  if (fin_mois) { d.setUTCMonth(d.getUTCMonth() + 1, 0); }
  d.setUTCDate(d.getUTCDate() + Number(jours));
  return b2b_date(d.toISOString().slice(0, 10));
}
class ConditionsPaiementB2B {
  constructor($root) {
    this.$root = $root; this.donnees = null; this.sequence = 0;
    this.$root.find("#b2b-suivi-factures").on("toggle", e => {
      if (e.currentTarget.open) this.charger_factures();
    });
    $root.find("#b2b-conditions-actualiser").on("click", () => this.charger());
    $root.find("#b2b-conditions-recherche").on("input", () => this.rendre_clients());
    $root.find("#b2b-conditions-ajouter").on("click", () => this.dialogue("client"));
    $root.on("choisir-profil-selection", async (_event, noms) => {
      if (!this.donnees) await this.charger();
      this.dialogue("selection", noms);
    });
    $root.find("#b2b-defaut-groupe").on("click", async () => {
      if (!this.donnees) await this.charger();
      this.dialogue("groupe", $root.find("#b2b-plafonds-groupe").val());
    });
    $root.on("click", ".b2b-profil-groupe", e => this.dialogue("groupe", e.currentTarget.dataset.groupe));
    $root.on("click", ".b2b-profil-client", async e => {
      const client = e.currentTarget.dataset.client;
      if (!this.donnees) await this.charger();
      this.dialogue("client", client);
    });
    $root.on("click", ".b2b-profil-retirer", e => this.retirer(e.currentTarget.dataset.client));
  }
  async charger() {
    const sequence = ++this.sequence;
    if (this.$root.find("#b2b-suivi-factures").prop("open")) this.charger_factures();
    this.$root.find("#b2b-conditions-message").text("Chargement des profils et des affectations…");
    this.$root.find("#b2b-conditions-actualiser, #b2b-conditions-ajouter").prop("disabled", true);
    try {
      const {message} = await frappe.call({method:PROFILS_API + ".tableau", type:"POST"});
      if (sequence !== this.sequence) return;
      if (!message || !Array.isArray(message.profils) || !Array.isArray(message.groupes) || !Array.isArray(message.accords)) throw new Error("Données indisponibles");
      this.donnees = message; this.rendre();
    } catch (error) {
      if (sequence !== this.sequence) return;
      this.donnees = null;
      this.$root.find("#b2b-modeles-commandes, #b2b-conditions-catalogue").text("Chargement impossible. Actualisez pour réessayer.");
      this.$root.find("#b2b-conditions-groupes, #b2b-conditions-clients").empty();
      this.$root.find("#b2b-conditions-ajouter").prop("hidden", true);
      this.$root.find("#b2b-conditions-message").text("Conditions momentanément indisponibles. Actualisez pour réessayer.");
    } finally { if (sequence === this.sequence) this.$root.find("#b2b-conditions-actualiser").prop("disabled", false); }
  }
  async charger_factures() {
    const zone = this.$root.find("#b2b-factures-credit");
    const sequence = this.sequenceFactures = (this.sequenceFactures || 0) + 1;
    zone.text("Chargement des factures…");
    try {
      const rows = await frappe.xcall("customization_app.credit_facture.suivi", {client:this.clientFactures || ""});
      if (sequence !== this.sequenceFactures) return;
      if (!rows.length) { zone.text("Aucune facture validée avec ces modèles."); return; }
      const etats = {delai:"Dans le délai", hors:"À relancer", ok:"Encaissée à temps", retard:"Encaissée en retard", a_rapprocher:"À rapprocher", soldee_avec_ajustement:"Soldée avec ajustement"};
      const lignes = rows.map(r => {
        const montant = x => x == null ? "À vérifier" : b2b_esc(Number(x).toLocaleString("fr-FR", {minimumFractionDigits:3}) + " " + r.devise);
        const etat = (r.etat === "retard" && r.limite_remise ? "Échéance dépassée" : etats[r.etat] || "À vérifier") + (r.retard ? " · " + r.retard + " j" : "");
        return `<tr><td><a href="${b2b_esc(frappe.utils.get_form_link("Sales Invoice",r.facture))}">${b2b_esc(r.facture)}</a><br>${b2b_esc(r.client)}</td>
          <td>${b2b_date(r.depart)}</td><td>${r.limite_remise ? "Remise le " + b2b_date(r.limite_remise) + "<br>Banque le " : ""}${b2b_date(r.limite)}</td><td>${montant(r.a_couvrir)}</td><td>${montant(r.a_temps)}${r.avances ? "<br><small>dont avances " + montant(r.avances) + "</small>" : ""}</td><td>${montant(r.tardif)}</td><td>${montant(r.ajustements)}</td><td>${montant(r.solde)}</td><td>${b2b_esc(etat)}</td></tr>`;
      });
      zone.html('<table class="b2b-table"><thead><tr><th>Facture / Client</th><th>Émission</th><th>Échéance</th><th>Montant à couvrir</th><th>Encaissé à temps</th><th>Encaissé en retard</th><th>Avoirs et ajustements</th><th>Reste à encaisser</th><th>État</th></tr></thead><tbody>'+lignes.join("")+'</tbody></table>');
    } catch {
      if (sequence === this.sequenceFactures) zone.text("Suivi indisponible. Cliquez sur Actualiser pour réessayer.");
    }
  }
  voir_factures(client) {
    this.clientFactures = client;
    const bloc = this.$root.find("#b2b-suivi-factures");
    const filtre = bloc.find(".b2b-client-factures").empty();
    if (client) {
      $("<strong>").text(client + " ").appendTo(filtre);
      $('<button type="button" class="btn btn-default btn-xs">').text("Voir tous les clients")
        .on("click", () => this.voir_factures("")).appendTo(filtre);
    }
    if (bloc.prop("open")) this.charger_factures();
    else bloc.prop("open", true);
    bloc[0].scrollIntoView({block:"start"});
  }
  profil(ligne) {
    if (!ligne || !this.donnees) return null;
    const regle = ligne.regle || {};
    const id = ligne.profil_paiement || regle.profil;
    return this.donnees.profils.find(p => p.id === id) || this.donnees.profils.find(p => p.type === "simple" && p.jours_remise === regle.jours_dette && p.jours_banque === regle.jours_echeance) || null;
  }
  regle_html(ligne) {
    const p = this.profil(ligne);
    if (p) return `<b>${b2b_esc(profil_libelle(p))}</b><span class="b2b-profil-label">${b2b_esc(profil_description(p))}</span>`;
    const r = ligne && ligne.regle;
    return r ? `<span>Conditions personnalisées : remise sous ${b2b_esc(r.jours_dette)} j ; banque sous ${b2b_esc(r.jours_echeance)} j.</span>` : '<span class="b2b-muted">Aucune règle renseignée</span>';
  }
  rendre() {
    const d = this.donnees;
    const modeles = this.$root.find("#b2b-modeles-commandes").empty();
    for (const m of d.modeles_commande || []) {
      $("<a>").addClass("btn btn-default btn-xs").attr("href", "/app/payment-terms-template/" + encodeURIComponent(m.name))
        .text(m.name + (m.custom_contre_remboursement_aramex ? " · contre-remboursement" : "")).appendTo(modeles);
    }
    if (!modeles.children().length) modeles.text("Aucun modèle de commande accessible.");
    this.$root.find("#b2b-conditions-message").text(d.peut_modifier ? "Sélectionner un profil ne change aucune affectation avant enregistrement." : "Consultation des conditions. Leur modification est réservée aux personnes habilitées.");
    this.$root.find("#b2b-conditions-ajouter").prop("hidden", !d.peut_modifier).prop("disabled", !d.peut_modifier);
    this.$root.find("#b2b-conditions-catalogue").html(d.profils.map(p => `<article class="b2b-profil-card"><h5>${b2b_esc(profil_libelle(p))}</h5><small><i>${b2b_esc(profil_description(p))}</i></small></article>`).join(""));
    this.$root.find("#b2b-conditions-groupes").html('<table class="b2b-table b2b-conditions-table"><thead><tr><th>Groupe</th><th>Profil applicable</th><th>Action</th></tr></thead><tbody>' + d.groupes.map(g => `<tr><td data-label="Groupe"><b>${b2b_esc(g.customer_group || "Tous les autres groupes")}</b></td><td data-label="Profil"><div>${this.regle_html(g)}</div></td><td data-label="Action"><div>${g.comptant_par_defaut ? "Accord par client uniquement" : d.peut_modifier ? `<button type="button" class="btn btn-default btn-xs b2b-profil-groupe" data-groupe="${b2b_esc(g.customer_group || "")}">Choisir le profil</button>` : "Consultation"}</div></td></tr>`).join("") + '</tbody></table>');
    this.rendre_clients();
  }
  rendre_clients() {
    if (!this.donnees) return;
    const d = this.donnees, search = (this.$root.find("#b2b-conditions-recherche").val() || "").toLocaleLowerCase().trim();
    const accords = d.accords.filter(a => !search || [a.customer,a.customer_name,a.customer_group].some(v => String(v || "").toLocaleLowerCase().includes(search)));
    if (!accords.length) { this.$root.find("#b2b-conditions-clients").html(`<p class="b2b-intro">${search ? "Aucun accord ne correspond à cette recherche." : "Aucun accord particulier enregistré. Les clients suivent la règle de leur groupe."}</p>`); return; }
    this.$root.find("#b2b-conditions-clients").html('<table class="b2b-table b2b-conditions-table"><thead><tr><th>Client</th><th>Accord</th><th>Validité</th><th>Actions</th></tr></thead><tbody>' + accords.map(a => `<tr><td data-label="Client"><div><b>${b2b_esc(a.customer_name || a.customer)}</b><span class="b2b-profil-label">${b2b_esc(a.customer_group)}</span></div></td><td data-label="Accord"><div>${this.regle_html(a)}<span class="b2b-profil-label">${a.actif ? "Accord client prioritaire" : "Accord expiré — règle du groupe applicable"}</span></div></td><td data-label="Validité"><div>${a.valable_jusqu_au ? "Jusqu’au " + b2b_esc(b2b_date(a.valable_jusqu_au)) : "Sans date de fin"}${a.remarque ? `<span class="b2b-profil-label">${b2b_esc(a.remarque)}</span>` : ""}</div></td><td data-label="Actions"><div>${d.peut_modifier ? `<button type="button" class="btn btn-default btn-xs b2b-profil-client" data-client="${b2b_esc(a.customer)}">Modifier</button> <button type="button" class="btn btn-default btn-xs b2b-profil-retirer" data-client="${b2b_esc(a.customer)}">Revenir au groupe</button>` : "Consultation"}</div></td></tr>`).join("") + '</tbody></table>');
  }
  contexte(type, nom) {
    const d = this.donnees;
    if (type === "groupe") { const groupe = d.groupes.find(g => (g.customer_group || "") === (nom || "")); return {groupe,actuel:groupe}; }
    const client = (d.clients || []).find(c => c.name === nom);
    const accord = d.accords.find(a => a.customer === nom);
    const groupe = d.groupes.find(g => g.customer_group === (client || accord || {}).customer_group) || d.groupes.find(g => !g.customer_group);
    return {client,accord,groupe,actuel:accord && accord.actif ? accord : groupe};
  }
  dialogue(type, nom) {
    if (!this.donnees || !this.donnees.peut_modifier) return;
    const donnees = this.donnees, version = donnees.modified, lot = type === "selection";
    const clients = lot ? nom.map(c => this.contexte("client", c)) : [];
    const initial = lot ? {} : this.contexte(type,nom);
    const baseManquante = ctx => lot ? clients.some(c => c.actuel?.jours_base_plafond == null) : ctx.actuel?.jours_base_plafond == null;
    const optionsProfils = ctx => [
      {label:"Choisir un profil", value:""},
      ...donnees.profils.filter(p => !p.mensuel || (lot ? clients.every(c => c.client?.custom_generation_facture_mensuelle === "Oui") : ctx.client?.custom_generation_facture_mensuelle === "Oui"))
        .map(p => ({label:profil_libelle(p), value:p.id}))
    ];
    let d, enregistrement = false, dernier_client = nom || "";
    const maj = () => {
      if (!d) return;
      const contexte = lot ? initial : this.contexte(type,type === "client" ? d.get_value("customer") : nom);
      const p = donnees.profils.find(p => p.id === d.get_value("profil_paiement"));
      const base = contexte.actuel && contexte.actuel.jours_base_plafond;
      const besoin_base = profil_tiers(p) && baseManquante(contexte);
      d.set_df_property("jours_base_plafond", "hidden", !besoin_base);
      d.set_df_property("jours_base_plafond", "reqd", besoin_base);
      const jour = d.get_value("livraison_exemple");
      d.set_df_property("livraison_exemple", "label", p?.type === "facture" ? "Date de facture pour l’aperçu" : "Date de livraison pour l’aperçu");
      if (type !== "groupe") d.set_df_property("valable_jusqu_au", "description", p?.type === "facture"
        ? "Facultatif. L’accord s’applique aux factures émises jusqu’à cette date incluse."
        : "Facultatif. Les livraisons après cette date suivent à nouveau le profil du groupe.");
      let aperçu = type === "client" ? `<p>${contexte.accord && contexte.accord.actif ? "Accord client actuellement prioritaire." : "Hérité du groupe " + b2b_esc((contexte.client || {}).customer_group || "à sélectionner") + "."}</p>` : '';
      if (p) {
        aperçu += `<p><b>${b2b_esc(profil_libelle(p))}</b><br>${b2b_esc(profil_description(p))}</p>`;
        if (jour) {
          aperçu += `<p>Exemple pour une ${p.type === "facture" ? "facture" : "livraison"} du ${b2b_esc(b2b_date(jour))}<br>`;
          aperçu += (p.type === "facture" && !p.mensuel) || p.paiement_unique || p.id === "comptant" ? `Paiement au plus tard le ${b2b_esc(profil_date_exemple(jour,p.jours_banque,false))}` : profil_tiers(p) ? p.delais.map((jours,i) => `${i === 2 ? "Solde" : "1/3"} : ${b2b_esc(profil_date_exemple(jour,jours,p.depart === "fin_mois"))}`).join("<br>")
            : `Remise du chèque ou de la traite : ${b2b_esc(profil_date_exemple(jour,p.jours_remise,false))}<br>Encaissement : ${b2b_esc(profil_date_exemple(jour,p.jours_banque,false))}`;
          aperçu += '</p>';
        }
        if (p.type === "facture") aperçu += "<p>Le délai s’applique au solde de la facture. Le plafond en dinars se consulte dans l’onglet Plafonds pour les groupes professionnels concernés.</p>";
        if (profil_tiers(p)) aperçu += `<p>${besoin_base ? "Indiquez le délai de référence des clients sans base de plafond." : lot ? "Chaque client conserve sa base de plafond." : "Base du plafond conservée · " + b2b_esc(base) + " jours."}</p>`;
      } else aperçu += '<p>Choisissez un profil pour afficher ses échéances.</p>';
      d.fields_dict.apercu.$wrapper.html('<div class="b2b-profil-note">' + aperçu + '</div>');
    };
    const fields = [];
    if (lot) {
      const accords = clients.filter(c => c.accord?.actif).length;
      fields.push({fieldtype:"HTML", options:`<details><summary>${nom.length} client(s) sélectionné(s)</summary><div>${clients.map((c,i) => b2b_esc(c.client?.customer_name || nom[i])).join(" · ")}</div></details>
        ${accords ? `<p>${accords} accord(s) individuel(s) actif(s) seront remplacés.</p>` : ""}`});
    }
    if (type === "client") fields.push({fieldname:"customer",fieldtype:"Link",options:"Customer",label:"Client",reqd:1,default:nom || "",read_only:!!nom,onchange:() => {
      if (!d || d.get_value("customer") === dernier_client) return;
      dernier_client = d.get_value("customer");
      const ctx = this.contexte("client",dernier_client), profil = this.profil(ctx.actuel);
      d.set_df_property("profil_paiement", "options", optionsProfils(ctx));
      d.set_value("profil_paiement",profil ? profil.id : ""); maj();
    }});
    fields.push({fieldname:"profil_paiement",fieldtype:"Select",label:"Profil de paiement",options:optionsProfils(initial),reqd:1,default:(this.profil(initial.actuel) || {}).id || "",onchange:maj},
      {fieldname:"livraison_exemple",fieldtype:"Date",label:"Date de livraison pour l’aperçu",default:frappe.datetime.get_today(),onchange:maj},
      {fieldname:"apercu",fieldtype:"HTML"},
      {fieldname:"jours_base_plafond",fieldtype:"Int",label:"Délai de référence du plafond (jours)",hidden:1,description:"Sert uniquement au calcul du plafond de dette. Zéro donne un plafond automatique nul."});
    if (type !== "groupe") fields.push({fieldname:"valable_jusqu_au",fieldtype:"Date",label:"Accord valable jusqu’au",default:initial.accord && initial.accord.valable_jusqu_au || "",description:"Facultatif. Les livraisons après cette date suivent à nouveau le profil du groupe."},
      {fieldname:"remarque",fieldtype:"Small Text",label:"Ce qui a été convenu",reqd:1,default:initial.accord && initial.accord.remarque || ""});
    fields.push({fieldname:"message",fieldtype:"HTML"});
    const titre = lot ? "Affecter un profil aux clients sélectionnés" : type === "groupe" ? "Profil du groupe — " + (nom || "Tous les autres groupes") : "Profil de paiement du client";
    d = new frappe.ui.Dialog({title:titre,fields,primary_action_label:"Enregistrer le profil",primary_action:async values => {
      if (enregistrement) return;
      enregistrement = true; d.get_primary_btn().prop("disabled",true); d.fields_dict.message.$wrapper.empty();
      const args = {profil_paiement:values.profil_paiement,expected_modified:version};
      const ctx = lot ? initial : this.contexte(type,type === "client" ? values.customer : nom), profil = donnees.profils.find(p => p.id === values.profil_paiement);
      if (profil_tiers(profil) && baseManquante(ctx)) args.jours_base_plafond = values.jours_base_plafond;
      if (type !== "groupe") Object.assign(args,lot ? {customers:nom} : {customer:values.customer},{valable_jusqu_au:values.valable_jusqu_au || null,remarque:values.remarque});
      else args.customer_group = nom || "";
      try {
        const methode = lot ? ".affecter_clients" : type === "client" ? ".affecter_client" : ".affecter_groupe";
        const {message} = await frappe.call({method:PROFILS_API + methode,type:"POST",args});
        if (!message || !message.modified) throw new Error("Réponse indisponible");
        this.sequence++; this.donnees = message; this.rendre(); d.hide(); this.$root.trigger("accord-modifie");
        frappe.show_alert({message:"Profil enregistré. Les conditions sont actualisées.",indicator:"green"});
      } catch (error) {
        d.fields_dict.message.$wrapper.html('<p class="b2b-profil-message" role="alert">Enregistrement impossible. Les réglages ont peut-être changé : fermez ce dialogue, actualisez les conditions puis vérifiez votre choix avant de réessayer.</p>');
      } finally { enregistrement = false; d.get_primary_btn().prop("disabled",false); }
    }});
    d.show(); maj();
  }
  retirer(customer) {
    if (!this.donnees || !this.donnees.peut_modifier) return;
    const version = this.donnees.modified, contexte = this.contexte("client",customer);
    let enregistrement = false;
    const d = new frappe.ui.Dialog({title:"Revenir au profil du groupe",fields:[{fieldtype:"HTML",options:`<p>Pour <b>${b2b_esc((contexte.client || {}).customer_name || customer)}</b>, l’accord particulier sera retiré. Le profil suivant s’appliquera :</p><div class="b2b-profil-note">${this.regle_html(contexte.groupe)}</div>`},{fieldtype:"HTML",fieldname:"message"}],primary_action_label:"Rétablir le profil du groupe",primary_action:async () => {
      if (enregistrement) return;
      enregistrement = true; d.get_primary_btn().prop("disabled",true);
      try {
        const {message} = await frappe.call({method:PROFILS_API + ".retirer_client",type:"POST",args:{customer,expected_modified:version}});
        if (!message || !message.modified) throw new Error("Réponse indisponible");
        this.sequence++; this.donnees = message; this.rendre(); d.hide(); this.$root.trigger("accord-modifie");
        frappe.show_alert({message:"Le client suit à nouveau le profil de son groupe.",indicator:"green"});
      } catch (error) { d.fields_dict.message.$wrapper.html('<p class="b2b-profil-message" role="alert">Retrait impossible. Actualisez les conditions puis vérifiez le profil du groupe avant de réessayer.</p>'); }
      finally { enregistrement = false; d.get_primary_btn().prop("disabled",false); }
    }}); d.show();
  }
}
