/**
 * « Clients B2B » — le tableau de bord du commercial : qui achète quoi, à quel rythme, qui se sert de sa fiche client,
 * et qui voir cette semaine. Tout est calculé côté serveur (customization_app.clients_b2b) ; ici on filtre, on trie, on
 * ouvre la fiche d'un client, on note une visite, on rattache un commercial.
 */
frappe.pages["clients-b2b"].on_page_load = function (wrapper) {
  frappe.ui.make_app_page({ parent: wrapper, title: "Clients B2B", single_column: true });
  $(wrapper).find(".layout-main-section").html(frappe.render_template("clients_b2b", {}));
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
const ENVOI_API = "customization_app.envoi_groupe_b2b";
/** Mêmes rôles de lecture que la page Ristournes (booking_ristourne). */
const b2b_voit_ristournes = () => ["System Manager", "Sales Manager"].some((r) => frappe.user.has_role(r));
const b2b_esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
const b2b_m = (v) => (v == null ? "—" : format_currency(v, "TND", 0));
const b2b_j = (n) => (n == null ? "—" : n === 0 ? "aujourd’hui" : n === 1 ? "hier" : `il y a ${n} j`);
const b2b_date = (d) => (d ? frappe.datetime.str_to_user(String(d).slice(0, 10)) : "—");
// « Impayé » expliqué (11/12/2026) : le reste ouvert d’une facture n’est pas la dette de Relance paiements.
// `impaye_detail` vient de impaye_explique.py : chaque reste a sa cause, et un verdict par client.
const b2b_m3 = (v) => (v == null ? "—" : format_currency(v, "TND", 3));
const b2b_impaye_cellule = (l) => {
  if (!(l.impaye > 1)) return '<span class="b2b-muted">—</span>';
  const d = l.impaye_detail || {};
  const explique = d.niveau === "explique";
  const titre = (d.factures || []).map((f) => `${f.name} : ${(f.parts || []).map((p) => p.texte).join(" ")}`).join("\n");
  const verdict = !d.niveau ? "" : `<br><span class="b2b-muted" style="font-size:11px;white-space:nowrap;">${explique ? "rien à réclamer" : "à vérifier : " + b2b_m3(d.a_verifier)}</span>`;
  return `<span title="${b2b_esc(titre)}"><b style="color:${explique ? "#6b7280" : "#b91c1c"}">${b2b_m(l.impaye)}</b>${verdict}</span>`;
};
const b2b_impaye_bloc = (l) => {
  const d = l.impaye_detail || {};
  const dr = l.dette_relance;
  const lignes = (d.factures || []).filter((f) => f.reste >= 0.01).map((f) => `<tr>
      <td>${frappe.utils.get_form_link("Sales Invoice", f.name, true)}<br><span class="b2b-muted">${b2b_date(f.date)}</span></td>
      <td class="num">${b2b_m3(f.total)}</td><td class="num"><b>${b2b_m3(f.reste)}</b></td>
      <td>${(f.parts || []).map((p) => `<div${p.code === "sans_reglement" ? ' style="color:#b91c1c"' : ""}>• ${b2b_esc(p.texte)}</div>`).join("")}</td></tr>`).join("");
  if (!lignes && !dr) return "";
  return `<h5>D’où vient l’impayé</h5>
      ${d.texte ? `<div class="b2b-note"><b>${b2b_esc(d.texte)}</b></div>` : ""}
      ${dr ? `<div class="b2b-note">Ce client doit aujourd’hui <b>${b2b_m3(dr.total)}</b> dans <a href="/app/relance-paiements" target="_blank">Relance paiements</a>${dr.cheques || dr.traites ? ` (dettes ${b2b_m3(dr.dettes)}, chèques ${b2b_m3(dr.cheques)}, traites ${b2b_m3(dr.traites)})` : ""}. Ces dettes ne sont pas dans « Impayé », qui ne lit que le reste des factures.</div>` : ""}
      ${lignes ? `<table><thead><tr><th>Facture</th><th class="num">Total</th><th class="num">Reste</th><th>Explication</th></tr></thead><tbody>${lignes}</tbody></table>` : ""}`;
};

function b2b_paiement_compact(paiement, nom, client) {
  if (!paiement?.badge) return `<small class="b2b-muted">${paiement === null ? "Badge indisponible" : "Calcul du badge…"}</small>`;
  return window.aw_badges.afficher(paiement, {nom, client, compact: true});
}
async function b2b_charger_badges(lignes, actualiser, encore_actif, afficher) {
  for (let i = 0; i < lignes.length && encore_actif(); i += 12) {
    const lot = lignes.slice(i, i + 12);
    let badges;
    try {
      badges = (await frappe.call({method: B2B_API + ".badges_paiement",
        args: {clients: lot.map(l => l.client), actualiser: Number(actualiser)},
        quiet: true})).message;
    } catch { /* Un lot indisponible pourra être relu en actualisant le tableau. */ }
    if (!encore_actif()) return;
    for (const l of lot) l.paiement_calcule = badges && Object.hasOwn(badges, l.client) ? badges[l.client] : null;
    afficher(lot);
  }
}

function b2b_anciennete(statut, detail = false) {
  if (!statut) return "";
  let libelle, explication;
  switch (statut.statut) {
    case "nouveau":
      libelle = "Nouveau client";
      explication = (statut.reprise ? "Reprise après plus de 365 jours sans livraison le " : "Première livraison le ")
        + b2b_date(statut.depuis) + ". Statut valable jusqu’au " + b2b_date(statut.jusqu_au) + " inclus.";
      break;
    case "existant":
      libelle = "Client existant";
      explication = "Première livraison le " + b2b_date(statut.premier_achat) + ". La période de 365 jours est terminée.";
      break;
    case "sans_livraison":
      libelle = "N’a jamais acheté";
      explication = "Le premier bon de livraison validé hors retour ouvrira la période de 365 jours.";
      break;
    default:
      return "";
  }
  const badge = `<span class="b2b-badge ${statut.statut === "nouveau" ? "ok" : statut.statut === "sans_livraison" ? "jamais" : "a1"}" title="${b2b_esc(explication)}">${libelle}</span>`;
  if (!detail) return badge;
  let regle = "Ce groupe de clients est hors du périmètre de la prime nouveau client.";
  if (statut.groupe_prime) {
    regle = statut.regle_depuis ? "Règle de prime applicable aux livraisons de ce groupe à partir du " + b2b_date(statut.regle_depuis) + "."
      : "La date d’application de cette règle de prime reste à définir.";
  }
  return `<p>${badge} ${b2b_esc(explication)}<br><small>${b2b_esc(regle)}</small></p>`;
}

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

const REPARTITION_API = "customization_app.repartition_commerciale";
const rep_equipe = ligne => ligne.equipe.map(e => `${e.nom} (${e.part} %)`).join(", ") || "Sans commercial";
const rep_capacite = m => m.capacite == null ? "Non renseignée" : Number(m.capacite).toLocaleString("fr-FR") + " " + m.unite;
const REP_PAR_PAGE = 100;

class RepartitionCommerciale {
  constructor($panel, page) {
    this.$panel = $panel;
    this.page = page;
    this.selection = new Set();
    this.visibles = [];
    this.numero = 0;
    this.tranche = [];
    this.donnees = null;
    $panel.on("click", ".rep-actualiser", () => this.charger());
    $panel.on("input", ".rep-recherche", () => this.changer_filtre());
    $panel.on("change", ".rep-filtre", () => this.changer_filtre());
    $panel.on("click", ".rep-precedent, .rep-suivant", e => {
      this.numero += e.currentTarget.classList.contains("rep-suivant") ? 1 : -1;
      this.rendre();
      $panel.find(".rep-liste").scrollTop(0);
    });
    $panel.on("change", ".rep-client", e => {
      const nom = e.target.value;
      if (e.target.checked) this.selection.add(nom); else this.selection.delete(nom);
      this.actions();
    });
    $panel.on("change", ".rep-tous", e => {
      for (const l of this.lignes_a_cocher()) {
        if (e.target.checked) this.selection.add(l.client); else this.selection.delete(l.client);
      }
      $panel.find(".rep-client").prop("checked", e.target.checked);
      this.actions();
    });
    $panel.on("click", ".rep-affecter", () => this.dialogue());
    $panel.on("click", ".rep-prospection", () => {
      if (this.selection.size) window.aw_prospection.preparer([...this.selection]);
    });
    $panel.on("click", ".rep-tournee", () => {
      if (this.selection.size) page.planifier([...this.selection], this.donnees, () => {
        this.charger();
        page.charger();
      });
    });
  }
  async charger() {
    if (this.charge || this.enregistrement) return;
    this.charge = true;
    this.selection.clear();
    this.visibles = [];
    this.tranche = []; this.numero = 0;
    this.donnees = null;
    this.actions();
    this.$panel.find(".rep-liste").empty();
    this.$panel.find(".rep-message").text("Chargement des portefeuilles…");
    try {
      this.donnees = (await frappe.call({method: REPARTITION_API + ".tableau"})).message;
      this.filtres();
      this.$panel.find(".rep-message").empty();
      this.rendre();
    } catch {
      this.donnees = null;
      this.$panel.find(".rep-message").text("Impossible de lire la répartition. Cliquez sur Actualiser pour réessayer.");
    } finally {
      this.charge = false;
      this.actions();
    }
  }
  filtres() {
    const lignes = this.donnees.lignes;
    const compteurs = new Map(this.donnees.commerciaux.map(n => [n, 0]));
    for (const l of lignes) {
      for (const nom of new Set(l.equipe.map(e => e.nom))) compteurs.set(nom, (compteurs.get(nom) || 0) + 1);
    }
    const remplir = (cle, options) => this.remplir(cle, options);
    const distincts = cle => [...new Set(lignes.map(l => l[cle]).filter(Boolean))].sort((a,b) => a.localeCompare(b, "fr")).map(v => [v,v]);
    remplir("groupe", [...distincts("groupe"), ...(lignes.some(l => !l.groupe) ? [["__sans_groupe","Sans groupe"]] : [])]);
    const familles = [...new Set(lignes.flatMap(l => (l.machines || []).map(m => m.famille)))].sort();
    remplir("famille", [["avec","Avec une machine"],["sans","Aucune machine détectée"], ...familles.map(f => [f,f])]);
    this.capacites();
    remplir("secteur", distincts("secteur"));
    remplir("commercial", [
      ["sans", `Sans commercial (${lignes.filter(l => !l.equipe.length).length})`],
      ...[...compteurs].sort(([a],[b]) => a.localeCompare(b, "fr")).map(([n,k]) => ["v:"+n, `${n} (${k})`]),
    ]);
  }
  remplir(cle, options) {
    const select = this.$panel.find(`.rep-filtre[data-cle="${cle}"]`), avant = select.val();
    select.find("option:not(:first)").remove();
    for (const [valeur, texte] of options) select.append(new Option(texte, valeur));
    select.val(options.some(([v]) => v === avant) ? avant : "");
  }
  capacites() {
    const famille = this.$panel.find('[data-cle="famille"]').val();
    const options = new Set();
    for (const l of this.donnees.lignes) for (const m of l.machines || []) {
      if (!famille || famille === "avec" || famille === m.famille) options.add(rep_capacite(m));
    }
    this.remplir("capacite", [...options].sort((a,b) => a.localeCompare(b,"fr",{numeric:true})).map(v => [v,v]));
    this.$panel.find('[data-cle="capacite"]').prop("disabled", !options.size);
  }
  changer_filtre() {
    this.$panel.find(".rep-message").text(this.selection.size ? "Sélection effacée après le changement de filtre." : "");
    this.selection.clear();
    this.numero = 0;
    if (this.donnees) this.capacites();
    this.rendre();
  }
  rendre() {
    if (!this.donnees) return;
    const filtre = cle => this.$panel.find(`.rep-filtre[data-cle="${cle}"]`).val();
    const groupe = filtre("groupe"), secteur = filtre("secteur"), commercial = filtre("commercial");
    const recherche = this.$panel.find(".rep-recherche").val().trim().toLocaleLowerCase();
    const famille = filtre("famille"), capacite = filtre("capacite");
    const correspond = m => (!famille || famille === "avec" || famille === m.famille) && (!capacite || capacite === rep_capacite(m));
    this.visibles = this.donnees.lignes.filter(l => (!groupe || groupe === (l.groupe || "__sans_groupe")) && (!secteur || secteur === l.secteur)
      && (famille === "sans" ? !l.machines?.length : (!famille && !capacite) || (l.machines || []).some(correspond))
      && (!commercial || (commercial === "sans" ? !l.equipe.length : l.equipe.some(e => "v:"+e.nom === commercial)))
      && (!recherche || [l.nom, l.client, l.ville].some(v => v.toLocaleLowerCase().includes(recherche))));
    const esc = b2b_esc;
    const pages = Math.ceil(this.visibles.length/REP_PAR_PAGE);
    this.numero = Math.max(0, Math.min(this.numero, pages-1));
    this.tranche = this.visibles.slice(this.numero*REP_PAR_PAGE, (this.numero+1)*REP_PAR_PAGE);
    this.$panel.find(".rep-pagination").prop("hidden", pages < 2);
    this.$panel.find(".rep-page").text(`Page ${this.numero+1} sur ${pages}`);
    this.$panel.find(".rep-precedent").prop("disabled", this.numero === 0);
    this.$panel.find(".rep-suivant").prop("disabled", this.numero+1 >= pages);
    const rows = this.tranche.map(l => {
      const zone = [l.secteur, l.ville].filter(Boolean).join(" · ");
      const machines = [...new Set((l.machines || []).filter(correspond).map(m => m.famille + " · " + rep_capacite(m)))];
      return `<tr><td><label><input type="checkbox" class="rep-client" value="${esc(l.client)}"${this.selection.has(l.client) ? " checked" : ""}>${esc(l.nom)}</label>
        <small class="rep-mobile">${esc([l.groupe,zone].filter(Boolean).join(" · "))}</small></td>
        <td class="rep-groupe">${esc(l.groupe || "Sans groupe")}</td><td class="rep-zone">${esc(zone || "—")}</td><td>${esc(rep_equipe(l))}</td><td>${machines.map(esc).join("<br>") || "—"}</td></tr>`;
    });
    this.$panel.find(".rep-liste").html(rows.length ? `<table class="b2b-table"><thead><tr><th>Client</th><th class="rep-groupe">Groupe</th><th class="rep-zone">Zone</th><th>Commercial actuel</th><th>Machines achetées</th></tr></thead><tbody>${rows.join("")}</tbody></table>` : "Aucun client pour ces filtres.");
    this.actions();
  }
  lignes_a_cocher() { return this.visibles.length > 500 ? this.tranche : this.visibles; }
  actions() {
    const nombre = this.selection.size, total = this.visibles.length;
    this.$panel.find(".rep-compte").text(`${total} résultat(s) · ${nombre} sélectionné(s)`);
    const cibles = this.lignes_a_cocher(), coches = cibles.filter(l => this.selection.has(l.client)).length;
    this.$panel.find(".rep-tous-libelle").text(total > 500 ? "Cocher cette page" : "Cocher les résultats");
    this.$panel.find(".rep-tous").prop("disabled", !total).prop("checked", coches > 0 && coches === cibles.length).prop("indeterminate", coches > 0 && coches < cibles.length);
    this.$panel.find(".rep-tournee, .rep-prospection").prop("disabled", !nombre || this.enregistrement === true);
    const interdit = this.visibles.some(l => this.selection.has(l.client) && !l.modifiable);
    this.$panel.find(".rep-affecter").prop("disabled", !nombre || nombre > 500 || interdit || !this.donnees?.commerciaux.length || this.enregistrement === true)
      .attr("title", nombre > 500 ? "Sélectionnez au plus 500 clients par affectation." : interdit ? "Vous ne pouvez pas modifier toutes les fiches sélectionnées." : "");
  }
  dialogue() {
    const lot = this.visibles.filter(l => this.selection.has(l.client));
    if (!lot.length || lot.some(l => !l.modifiable)) return;
    const clients = lot.map(l => l.client), versions = Object.fromEntries(lot.map(l => [l.client, l.version]));
    const liste = lot.map(l => `<li>${b2b_esc(l.nom)} · ${b2b_esc(rep_equipe(l))}</li>`).join("");
    const dlg = new frappe.ui.Dialog({
      title: "Affecter les clients sélectionnés",
      fields: [
        {fieldname:"commercial", fieldtype:"Select", label:"Nouveau commercial", reqd:1,
          options:["", ...this.donnees.commerciaux.map(n => ({label:b2b_esc(n), value:n}))]},
        {fieldtype:"HTML", options:`<p>Le commercial choisi recevra 100 % de l’affectation sur chacune des ${lot.length} fiches. Cette action remplace leur équipe commerciale actuelle.</p><details open><summary>Clients concernés et affectations actuelles</summary><ul>${liste}</ul></details>`},
        {fieldname:"message", fieldtype:"HTML"},
      ],
      primary_action_label:"Confirmer l’affectation",
      primary_action: async valeurs => {
        if (this.enregistrement) return;
        this.enregistrement = true;
        dlg.get_primary_btn().prop("disabled", true);
        try {
          const {message} = await frappe.call({method: REPARTITION_API + ".affecter", type:"POST",
            args:{clients, versions, commercial:valeurs.commercial}, freeze:true});
          const changements = new Map(message.lignes.map(l => [l.client, l]));
          for (const l of this.donnees.lignes) if (changements.has(l.client)) Object.assign(l, changements.get(l.client));
          this.selection.clear();
          this.filtres();
          this.rendre();
          dlg.hide();
          this.$panel.find(".rep-message").text(`${message.modifies} fiche(s) modifiée(s) · Commercial : ${valeurs.commercial}.`);
          this.page.charger();
        } catch (err) {
          dlg.fields_dict.message.$wrapper.text(plafond_erreur(err)).attr("role", "alert");
        } finally {
          this.enregistrement = false;
          dlg.get_primary_btn().prop("disabled", false);
          this.actions();
        }
      },
    });
    dlg.show();
  }
}

class ClientsB2B {
  constructor(wrapper) {
    this.$root = $(wrapper).find(".b2b-page");
    this.groupes = [];          // groupes cochés ([] = tous)
    this.alerte = null;         // filtre sur une alerte
    this.tri = { cle: "score", asc: false };
    this.donnees = null;
    this.pret = true;
    this.onglet = "activite";
    this.lecture_activite = 0;
    this.onglets = ["activite", "plafonds"];
    if (b2b_voit_ristournes()) {
      this.onglets.push("ristournes");
      this.$root.find("#b2b-tab-ristournes").prop("hidden", false);
      this.$root.find("#b2b-recharger-ristournes").on("click", () => this.charger_ristournes());
    }
    this.onglets.push("repartition");
    this.repartition = new RepartitionCommerciale(this.$root.find("#b2b-panel-repartition"), this);
    this.plafonds = new PlafondsB2B(this.$root);
    this.conditions = new ConditionsPaiementB2B(this.$root);
    this.$root.on("reglages-clients-modifies", () => this.conditions.charger());
    const profils_modifies = () => {
      this.activite_a_relire = true;
      this.plafonds_a_relire = true;
      this.conditions_a_relire = true;
      clearTimeout(this.delai_profils);
      this.delai_profils = setTimeout(() => {
        if (!this.$root.is(":visible")) return;
        if (this.onglet === "activite") this.charger();
        if (this.onglet === "plafonds") this.ouvrir_onglet("plafonds");
      }, 100);
    };
    $(document).on("profils-paiement-actualises", profils_modifies);
    this.$root.on("accord-modifie", () => { this.plafonds.selection.clear(); profils_modifies(); });
    this.$root.on("click", ".b2b-onglet", (e) => this.ouvrir_onglet(e.currentTarget.dataset.onglet));
    this.$root.on("keydown", ".b2b-onglet", (e) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
      e.preventDefault();
      const noms = this.onglets, index = noms.indexOf(this.onglet);
      const nom = e.key === "Home" ? noms[0] : e.key === "End" ? noms[noms.length - 1] : noms[(index + (e.key === "ArrowRight" ? 1 : -1) + noms.length) % noms.length];
      this.ouvrir_onglet(nom);
      this.$root.find(`#b2b-tab-${nom}`).trigger("focus");
    });
    this.$root.find("#b2b-rafraichir").on("click", () => this.charger(true));
    this.$root.find("#b2b-commercial, #b2b-periode").on("change", () => this.charger());
    this.$root.find("#b2b-recherche").on("input", () => this.rendre_liste());
    this.$root.find("#b2b-f-statut, #b2b-f-profil").on("change", () => this.rendre_liste());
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
      if ($(e.target).closest("button, a, .aw-info-ancre, details").length) return;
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
    this.$root.find("#b2b-prospection").on("click", () => {
      if (this.selection.size) window.aw_prospection.preparer([...this.selection]);
    });
    // Maj + clic : coche (ou décoche) toute la plage entre la dernière case cliquée et celle-ci, dans l'ordre affiché.
    this.derniere_coche = null;
    this.$root.on("click", "input.b2b-coche", (e) => {
      const cases = this.$root.find("#b2b-liste input.b2b-coche").get();
      const ici = cases.indexOf(e.currentTarget);
      const depuis = cases.findIndex((c) => c.dataset.client === this.derniere_coche);
      if (e.shiftKey && depuis >= 0 && depuis !== ici) {
        const etat = e.currentTarget.checked;
        cases.slice(Math.min(ici, depuis), Math.max(ici, depuis) + 1).forEach((c) => {
          c.checked = etat;
          etat ? this.selection.add(c.dataset.client) : this.selection.delete(c.dataset.client);
        });
        this.maj_selection();
      }
      this.derniere_coche = e.currentTarget.dataset.client;
    });
    // Actions groupées sur les clients cochés : commercial, SMS / e-mail (11/12/2026).
    this.envoi = { peut: false };
    this.$root.find("#b2b-lot-commercial").on("click", () => this.commercial_lot());
    this.$root.find("#b2b-lot-message").on("click", () => this.message_lot());
    this.$root.find("#b2b-lot-vider").on("click", () => { this.selection.clear(); this.derniere_coche = null; this.rendre_liste(); });
    frappe.call({ method: ENVOI_API + ".contexte" }).then((r) => { this.envoi = r.message || { peut: false }; this.maj_selection(); }, () => {});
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
    if (!this.onglets.includes(nom)) return;
    this.onglet = nom;
    this.$root.find(".b2b-onglet").each((_i, el) => {
      const actif = el.dataset.onglet === nom;
      $(el).toggleClass("actif", actif).attr("aria-selected", String(actif)).attr("tabindex", actif ? "0" : "-1");
    });
    this.$root.find("#b2b-panel-activite").prop("hidden", nom !== "activite");
    if (nom === "activite" && this.activite_a_relire) this.charger();
    this.$root.find("#b2b-panel-plafonds").prop("hidden", nom !== "plafonds");
    this.$root.find("#b2b-panel-repartition").prop("hidden", nom !== "repartition");
    if (nom === "repartition" && !this.repartition.donnees) this.repartition.charger();
    const $ristournes = this.$root.find("#b2b-panel-ristournes").prop("hidden", nom !== "ristournes");
    if (nom === "ristournes" && !$ristournes.find(".rs-wrap").data("charge")) this.charger_ristournes();
    if (nom === "plafonds" && (!this.conditions.donnees || this.conditions_a_relire)) {
      this.conditions_a_relire = false;
      this.conditions.charger();
    }
    if (nom === "plafonds" && (!this.plafonds.donnees || this.plafonds_a_relire)) {
      this.plafonds_a_relire = false;
      this.plafonds.charger(false, true);
    }
  }

  actualiser() {
    if (this.onglet === "repartition") return this.repartition.charger();
    if (this.onglet === "ristournes") return this.charger_ristournes();
    if (this.onglet === "plafonds") return Promise.all([this.plafonds.charger(), this.conditions.charger()]);
    return this.charger();
  }

  async charger_ristournes() {
    if (!this.onglets.includes("ristournes") || this.ristournes_en_cours) return;
    this.ristournes_en_cours = true;
    const $vue = this.$root.find("#b2b-panel-ristournes .rs-wrap");
    const $recharger = this.$root.find("#b2b-recharger-ristournes").prop("disabled", true);
    try {
      const vue = await import(`/assets/booking_ristourne/js/vue_ristournes.js?v=${encodeURIComponent(window._version_number || "")}`);
      await vue.rs_charger($vue);
    } catch (erreur) {
      $vue.text("Impossible d’ouvrir les ristournes. Cliquez sur Recharger les ristournes pour réessayer.");
    } finally {
      this.ristournes_en_cours = false;
      $recharger.prop("disabled", false);
    }
  }

  maj_selection() {
    const n = this.selection.size;
    this.$root.find("#b2b-planifier").prop("disabled", !n).text(n ? `🧭 Mettre en tournée (${n})` : "🧭 Mettre en tournée");
    this.$root.find("#b2b-prospection").prop("disabled", !n).text(n ? `📞 Prospection (${n})` : "📞 Prospection");
    this.$root.find("#b2b-lot-commercial").prop("disabled", !n).text(n ? `👤 Commercial (${n})` : "👤 Commercial");
    this.$root.find("#b2b-lot-message").prop("hidden", !(this.envoi || {}).peut).prop("disabled", !n).text(n ? `✉️ SMS / e-mail (${n})` : "✉️ SMS / e-mail");
    this.$root.find("#b2b-lot-vider").prop("hidden", !n);
    this.$root.find("#b2b-selection").text(n ? "" : "cochez des clients (Maj + clic = toute une plage) pour une tournée, une prospection, un commercial ou un message");
    // Les cases « tout cocher » suivent les lignes (utile après un Maj + clic, qui ne redessine pas le tableau).
    const cases = this.$root.find("#b2b-liste input.b2b-coche").get();
    this.$root.find("#b2b-coche-tout").prop("checked", cases.length > 0 && cases.every((c) => c.checked));
    this.$root.find("#b2b-liste input.b2b-coche-secteur").each((_i, el) => {
      const du_secteur = $(el).closest("tr").nextUntil("tr.b2b-secteur").find("input.b2b-coche").get();
      el.checked = du_secteur.length > 0 && du_secteur.every((c) => c.checked);
    });
  }

  async charger(actualiser_badges = false) {
    this.activite_a_relire = false;
    const lecture = ++this.lecture_activite;
    this.$root.find("#b2b-liste").html('<div class="b2b-vide">Chargement…</div>');
    try {
      const {message} = await frappe.call({
        method: B2B_API + ".tableau",
        args: { commercial: this.$root.find("#b2b-commercial").val() || null, periode: this.$root.find("#b2b-periode").val() },
      });
      if (lecture !== this.lecture_activite) return;
      this.donnees = message || {};
    } catch (e) {
      if (lecture !== this.lecture_activite) return;
      this.$root.find("#b2b-liste").html(`<div class="b2b-vide">Erreur : ${b2b_esc(e.message || e)}</div>`);
      return;
    }
    const $c = this.$root.find("#b2b-commercial");
    const val = $c.val();
    $c.find("option:not(:first)").remove();
    $c.append('<option value="(aucun)">Sans commercial</option>');
    (this.donnees.commerciaux || []).forEach((n) => $c.append(`<option value="${b2b_esc(n)}">${b2b_esc(n)}</option>`));
    $c.val(val || "");
    this.maj_filtres_client();
    this.rendre();
    this.charger_relances();
    this.charger_demandes();
    const lignes = this.donnees.lignes || [];
    const par_client = new Map(lignes.map(l => [l.client, l]));
    const visibles = this.$root.find("#b2b-liste tr.b2b-ligne").get().map(tr => par_client.get(tr.dataset.client));
    const ordre = [...new Set([...visibles, ...lignes])];
    b2b_charger_badges(ordre, actualiser_badges, () => lecture === this.lecture_activite, lot => {
      const lus = new Map(lot.map(l => [l.client, l]));
      this.$root.find("#b2b-liste tr.b2b-ligne").each((_, tr) => {
        const l = lus.get(tr.dataset.client);
        if (l) $(tr).find(".b2b-paiement").html(b2b_paiement_compact(l.paiement_calcule, l.nom));
      });
    });
  }

  // Filtres « type de client » et « profil de paiement » : options et compteurs relus à chaque chargement.
  maj_filtres_client() {
    const lignes = (this.donnees || {}).lignes || [];
    const statuts = {};
    lignes.forEach((l) => { const s = (l.anciennete || {}).statut; if (s) statuts[s] = (statuts[s] || 0) + 1; });
    const n = (s) => statuts[s] || 0;
    const $s = this.$root.find("#b2b-f-statut"), statut = $s.val() || "";
    $s.html([["", "Tous les types de client"], ["achete", `A déjà acheté (${n("nouveau") + n("existant")})`],
      ["nouveau", `· Nouveau client (${n("nouveau")})`], ["existant", `· Client existant (${n("existant")})`],
      ["sans_livraison", `N’a jamais acheté (${n("sans_livraison")})`]]
      .map(([v, t]) => `<option value="${v}">${b2b_esc(t)}</option>`).join("")).val(statut);
    const profils = new Map();
    let sans = 0;
    lignes.forEach((l) => {
      const p = (l.profil_paiement || {}).libelle;
      p ? profils.set(p, (profils.get(p) || 0) + 1) : sans++;
    });
    const $p = this.$root.find("#b2b-f-profil"), profil = $p.val() || "";
    $p.html('<option value="">Tous les profils de paiement</option>'
      + [...profils].sort((a, b) => b[1] - a[1]).map(([p, k]) => `<option value="${b2b_esc(p)}">${b2b_esc(p)} (${k})</option>`).join("")
      + (sans ? `<option value="(aucun)">Sans profil (${sans})</option>` : ""));
    $p.val(profil);
    if ($p.val() !== profil) $p.val("");
  }

  lignes_visibles() {
    const d = this.donnees || {};
    const rech = (this.$root.find("#b2b-recherche").val() || "").trim().toLowerCase();
    const ville = this.$root.find("#b2b-ville").val() || "";
    const statut = this.$root.find("#b2b-f-statut").val() || "";
    const profil = this.$root.find("#b2b-f-profil").val() || "";
    const statut_de = (l) => (l.anciennete || {}).statut;
    return (d.lignes || []).filter((l) =>
      (!statut || (statut === "achete" ? ["nouveau", "existant"].includes(statut_de(l)) : statut_de(l) === statut)) &&
      (!profil || (profil === "(aucun)" ? !l.profil_paiement : (l.profil_paiement || {}).libelle === profil)) &&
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
            <div class="b2b-statuts-client">${b2b_anciennete(l.anciennete)}
              <span class="b2b-paiement">${b2b_paiement_compact(l.paiement_calcule, l.nom)}</span>
              ${l.retour_aramex ? b2b_paiement_compact(l.retour_aramex, l.nom) : ""}</div>
            <span class="b2b-badge groupe">${b2b_esc(l.groupe)}</span>
            <span class="b2b-muted">${b2b_esc(l.commercial || "sans commercial")}${l.telephone ? " · " + b2b_esc(l.telephone) : ""}</span>
            <div class="b2b-actions-ligne">
              <button class="btn btn-xs btn-default b2b-historique" data-client="${b2b_esc(l.client)}" title="Historique du client">📜</button>
              <button class="btn btn-xs btn-default b2b-visite" data-client="${b2b_esc(l.client)}" title="Noter une visite">🤝</button>
              <button class="btn btn-xs btn-default b2b-commercial-btn" data-client="${b2b_esc(l.client)}" title="Changer le commercial">👤</button>
              <a class="btn btn-xs btn-default" href="/app/customer/${encodeURIComponent(l.client)}" target="_blank" title="Ouvrir la fiche client">↗</a>
            </div></td>
        <td>${zone}${!grouper ? `<br><span class="b2b-muted">${b2b_esc(b2b_secteur(l))}</span>` : ""}${g.lien ? ` <a href="${b2b_esc(g.lien)}" target="_blank" title="Google Maps">🗺</a>` : ""}${km}</td>
        <td class="num"><b>${b2b_m(l.ca_ht)}</b></td>
        <td class="num">${l.nb_bl}</td>
        <td class="num">${b2b_m(l.panier)}</td>
        <td class="num">${l.rythme ? l.rythme + " j" : '<span class="b2b-muted">—</span>'}</td>
        <td>${b2b_j(l.jours_depuis_bl)}<br><span class="b2b-muted">${b2b_date(l.derniere_bl)}</span></td>
        <td>${tend}</td>
        <td class="num">${b2b_impaye_cellule(l)}</td>
        <td>${fiche}</td>
        <td>${rist}</td>
        <td>${visite}</td>
        <td>${badges}${relance}</td></tr>`;
    };
    const html = lignes.map((l) => {
      let entete = "";
      if (grouper && b2b_secteur(l) !== secteur_courant) {
        secteur_courant = b2b_secteur(l);
        const du_secteur = lignes.filter((x) => b2b_secteur(x) === secteur_courant);
        const tous_coches = du_secteur.every((x) => this.selection.has(x.client));
        entete = `<tr class="b2b-secteur"><td class="coche"><input type="checkbox" class="b2b-coche-secteur" data-secteur="${b2b_esc(secteur_courant)}" ${tous_coches ? "checked" : ""} title="Tout cocher ce secteur"></td>
          <td colspan="13">${b2b_esc(secteur_courant)} <span class="b2b-muted">· ${du_secteur.length} client(s)</span><span class="desc">${b2b_esc(desc[secteur_courant] || "")}</span></td></tr>`;
      }
      return entete + ligne_html(l);
    }).join("");
    const tous = lignes.length && lignes.every((l) => this.selection.has(l.client));
    this.$root.find("#b2b-liste").html(lignes.length ? `<table class="b2b-table"><thead><tr>
        <th class="coche"><input type="checkbox" id="b2b-coche-tout" ${tous ? "checked" : ""} title="Tout cocher"></th>
        ${th("Client", "nom")}${th(this.autour ? "Zone · km" : "Zone", this.autour ? "km" : "zone")}${th("CA HT", "ca_ht", "num")}${th("BL", "nb_bl", "num")}${th("Panier", "panier", "num")}
        ${th("Rythme", "rythme", "num")}${th("Dernier BL", "jours_depuis_bl")}${th("Tendance 6 m", "tendance")}
        ${th("Impayé", "impaye", "num")}${th("Fiche client", "connexion")}${th("Ristourne", "ca_ht_annee")}
        ${th("Visite", "visite")}${th("Alertes", "score")}</tr></thead><tbody>${html}</tbody></table>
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

  planifier(clients, d = this.donnees || {}, apres = () => { this.selection.clear(); this.charger(); }) {
    if (!clients.length) return;
    const tournees = d.tournees || [];
    const opt_t = [""].concat(tournees.map((t) => t.name));
    const libelle_t = (n) => { const t = tournees.find((x) => x.name === n); return t ? `${t.name} — ${b2b_date(t.date)} · ${t.commercial || "?"} · ${t.nb_visites} visite(s)` : n; };
    const employes = d.commerciaux_employes || [];
    const dlg = new frappe.ui.Dialog({
      title: `Mettre ${clients.length} client(s) en tournée`,
      fields: [
        { fieldname: "mode", fieldtype: "Select", label: "Tournée", options: ["Nouvelle tournée"].concat(tournees.length ? ["Tournée existante"] : []).join("\n"), default: "Nouvelle tournée", reqd: 1 },
        { fieldname: "tournee", fieldtype: "Select", label: "Tournée existante (en cours)", options: opt_t.map(t => ({value:t, label:b2b_esc(libelle_t(t))})),
          depends_on: "eval:doc.mode=='Tournée existante'" },
        { fieldname: "commercial", fieldtype: "Select", label: "Commercial", options: [{label:"",value:""}, ...employes.map(e => ({label:b2b_esc(e.nom), value:e.employee}))],
          depends_on: "eval:doc.mode=='Nouvelle tournée'" },
        { fieldname: "date_tournee", fieldtype: "Date", label: "Date de la tournée", default: frappe.datetime.add_days(frappe.datetime.get_today(), 1), depends_on: "eval:doc.mode=='Nouvelle tournée'" },
        { fieldname: "objectif", fieldtype: "Small Text", label: "Objectif (facultatif)", depends_on: "eval:doc.mode=='Nouvelle tournée'" },
        { fieldname: "liste", fieldtype: "HTML", options: `<div class="b2b-muted" style="font-size:12px">${clients.map((c) => b2b_esc(((d.lignes || []).find((l) => l.client === c) || {}).nom || c)).join(" · ")}</div>` },
      ],
      primary_action_label: "Planifier",
      primary_action: async (v) => {
        const existante = v.mode === "Tournée existante";
        if (existante && !v.tournee) { frappe.msgprint("Choisissez la tournée."); return; }
        if (!existante && !v.commercial) { frappe.msgprint("Choisissez le commercial."); return; }
        const r = (await frappe.call({ method: B2B_API + ".planifier_visites", type: "POST", freeze: true, args: {
          clients, tournee: existante ? v.tournee : null, commercial: existante ? null : v.commercial,
          date_tournee: existante ? null : v.date_tournee, objectif: existante ? null : v.objectif || "" } })).message || {};
        dlg.hide();
        frappe.msgprint({
          title: "Tournée planifiée", indicator: "green",
          message: `Tournée <b>${b2b_esc(r.tournee)}</b> du ${b2b_date(r.date)} : ${(r.ajoutes || []).length} client(s) ajouté(s)` +
            ((r.deja || []).length ? `, ${r.deja.length} déjà dedans` : "") +
            `.<br>${frappe.utils.get_form_link("Tache de travail", r.tache, true)} · ` +
            `<a href="/app/ma-tournee?tache=${encodeURIComponent(r.tache)}">🧭 Ouvrir Ma Tournée</a>`,
        });
        this.repartition.donnees = null;
        apres();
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
      ${b2b_anciennete(l.anciennete, true)}
      ${l.badge_paiement?.badge ? `<div><b>Paiement</b> · ${b2b_paiement_compact(l.badge_paiement, l.nom || client, client)}</div>` : ""}
      ${alertes ? `<div class="b2b-note">${alertes}</div>` : ""}
      <div class="grille">
        <div class="case"><div class="t">CA HT 12 mois</div><div class="v">${b2b_m(l.ca_ht)}</div><div class="b2b-muted">${l.nb_bl} BL · panier ${b2b_m(l.panier)}</div></div>
        <div class="case"><div class="t">Rythme</div><div class="v">${l.rythme ? l.rythme + " j" : "—"}</div><div class="b2b-muted">dernier BL ${b2b_j(l.jours_depuis_bl)}</div></div>
        <div class="case"><div class="t">Tendance 6 m</div><div class="v">${t.variation == null ? "—" : (t.variation >= 0 ? "▲ " : "▼ ") + Math.round(Math.abs(t.variation) * 100) + " %"}</div><div class="b2b-muted">${b2b_m(t.avant)} → ${b2b_m(t.recent)}</div></div>
        <div class="case"><div class="t">Impayé</div><div class="v">${b2b_m(l.impaye)}</div>${(l.impaye_detail || {}).texte ? `<div class="b2b-muted">${b2b_esc(l.impaye_detail.texte)}</div>` : ""}${l.dette_relance ? `<div class="b2b-muted">Dette en cours (Relance paiements) : <b>${b2b_m3(l.dette_relance.total)}</b></div>` : ""}</div>
        <div class="case"><div class="t">Fiche client</div><div class="v">${l.derniere_connexion ? b2b_j(l.jours_depuis_connexion) : "jamais"}</div><div class="b2b-muted">${l.connexions_90} connexions / 90 j</div></div>
        <div class="case"><div class="t">Ristourne ${new Date().getFullYear()}</div><div class="v">${p ? p.taux + " %" : "—"}</div>
          <div class="b2b-muted">CA année ${b2b_m(l.ca_ht_annee)}${p && p.prochain ? ` · +${b2b_m(p.prochain.manque)} pour ${p.prochain.taux} %` : ""}${r.acquise != null ? ` · acquise ${b2b_m(r.acquise)}, utilisée ${b2b_m(r.utilisee)}` : ""}</div>
          ${(r.comptes_lies || []).length ? `<div class="b2b-muted">Compté avec ${b2b_esc(r.comptes_lies.join(", "))} : ${b2b_m(r.ca_commun)} d’achats à eux tous, une seule cagnotte.</div>` : ""}
          ${this.onglets.includes("ristournes") ? '<div style="margin-top:4px;"><button type="button" class="btn btn-xs btn-default b2b-voir-ristournes">Voir les ristournes</button></div>' : ""}</div>
        <div class="case"><div class="t">Commercial</div><div class="v" style="font-size:13px">${b2b_esc(l.commercial || "—")}</div><div class="b2b-muted">visite ${l.derniere_visite ? b2b_date(l.derniere_visite) : "jamais"}</div></div>
        <div class="case"><div class="t">Zone</div><div class="v" style="font-size:13px">${b2b_esc(b2b_secteur(l))}</div>
          <div class="b2b-muted">${b2b_esc((l.geo || {}).ville || "")}${(l.geo || {}).gouvernorat ? ` (${b2b_esc(l.geo.gouvernorat)})` : ""}${(l.geo || {}).ligne ? `<br>${b2b_esc(l.geo.ligne)}` : ""}${(l.geo || {}).lien ? ` <a href="${b2b_esc(l.geo.lien)}" target="_blank">🗺 carte</a>` : ""}</div>
          ${(l.geo || {}).lat != null ? `<div style="margin-top:4px;">${[5, 10, 20].map((k) => `<button class="btn btn-xs btn-default b2b-autour-btn" data-km="${k}">📍 Autour ${k} km</button>`).join(" ")}</div>` : '<div class="b2b-muted">pas de position GPS</div>'}</div>
      </div>
      ${b2b_impaye_bloc(l)}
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
    dlg.$body.on("click", ".b2b-voir-ristournes", () => {
      dlg.hide();
      this.ouvrir_onglet("ristournes");
      this.$root.find("#b2b-tab-ristournes").trigger("focus");
    });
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

  // Le même commercial sur tous les clients cochés (comme « Mettre en tournée »).
  commercial_lot() {
    const clients = [...this.selection];
    if (!clients.length) return;
    const AUCUN = "— Aucun commercial —";
    const par_client = new Map(((this.donnees || {}).lignes || []).map((l) => [l.client, l]));
    const liste = clients.map((c) => {
      const l = par_client.get(c) || {};
      return `<li>${b2b_esc(l.nom || c)} <span class="b2b-muted">· ${b2b_esc(l.commercial || "sans commercial")}</span></li>`;
    }).join("");
    const d = new frappe.ui.Dialog({
      title: `Commercial de ${clients.length} client(s)`,
      fields: [
        { fieldname: "sales_person", fieldtype: "Select", label: "Nouveau commercial", reqd: 1,
          options: [""].concat((this.donnees || {}).commerciaux || [], [AUCUN]).join("\n") },
        { fieldtype: "HTML", options: `<p class="b2b-muted">Le commercial choisi remplace celui de chacune des fiches cochées (100 %).</p>
          <details><summary>Les ${clients.length} client(s) cochés, et leur commercial actuel</summary><ul>${liste}</ul></details>` },
      ],
      primary_action_label: "Rattacher",
      primary_action: async (v) => {
        const sales_person = v.sales_person === AUCUN ? null : v.sales_person;
        d.get_primary_btn().prop("disabled", true);
        try {
          const { message } = await frappe.call({ method: B2B_API + ".rattacher_commercial_lot", type: "POST",
            args: { clients, sales_person }, freeze: true });
          d.hide();
          this.repartition.donnees = null;
          this.selection.clear();
          frappe.show_alert({ message: `${message.modifies} fiche(s) modifiée(s) sur ${message.clients} · ${sales_person || "plus de commercial"}.`, indicator: "green" });
          this.charger();
        } finally {
          d.get_primary_btn().prop("disabled", false);
        }
      },
    });
    d.show();
  }

  // SMS et / ou e-mail aux clients cochés. Le SMS passe par une campagne SMS en brouillon, à relire puis envoyer ;
  // l'e-mail part après confirmation, aux seuls clients qui ont une adresse.
  async message_lot() {
    const clients = [...this.selection];
    if (!clients.length) return;
    const max = this.envoi.max_clients || 500;
    if (clients.length > max) { frappe.msgprint(`Au plus ${max} clients à la fois : ${clients.length} sont cochés.`); return; }
    let ap;
    try {
      ap = (await frappe.call({ method: ENVOI_API + ".apercu", type: "POST", args: { clients }, freeze: true })).message;
    } catch (e) { return; }
    const bloc = (titre, p) => `<div style="margin-bottom:6px;"><b>${titre} : ${p.retenus} client(s)</b>${(p.ecartes || []).length
      ? `<ul class="b2b-muted" style="margin:2px 0 0;padding-left:18px;">${p.ecartes.map((x) =>
        `<li>${x.nombre} ${b2b_esc(x.libelle)} : ${b2b_esc(x.noms.join(", "))}${x.nombre > x.noms.length ? "…" : ""}</li>`).join("")}</ul>` : ""}</div>`;
    const recap = bloc("📱 SMS", ap.sms) + bloc("✉️ E-mail", ap.email);
    const canaux = [];
    if (ap.sms.retenus) canaux.push("SMS");
    if (ap.email.retenus) canaux.push("E-mail");
    if (ap.sms.retenus && ap.email.retenus) canaux.push("SMS + e-mail");
    if (!canaux.length) { frappe.msgprint({ title: "Personne à qui écrire", message: recap }); return; }
    const d = new frappe.ui.Dialog({
      title: `Écrire à ${clients.length} client(s) cochés`,
      fields: [
        { fieldtype: "HTML", options: recap + (this.envoi.simulation
          ? '<p class="b2b-muted">🧪 Site de test : les envois sont simulés, rien ne part.</p>' : "") },
        { fieldname: "canal", fieldtype: "Select", label: "Envoyer par", reqd: 1, options: canaux.join("\n"), default: canaux[0] },
        { fieldname: "sujet", fieldtype: "Data", label: "Objet de l’e-mail", depends_on: "eval:doc.canal !== \"SMS\"",
          mandatory_depends_on: "eval:doc.canal !== \"SMS\"" },
        { fieldname: "message", fieldtype: "Small Text", label: "Message", reqd: 1 },
        { fieldname: "balises", fieldtype: "HTML" },
        { fieldname: "compteur", fieldtype: "HTML" },
        { fieldname: "apercu", fieldtype: "HTML" },
      ],
      primary_action_label: "Continuer",
      primary_action: async (v) => {
        const sms = v.canal !== "E-mail", email = v.canal !== "SMS";
        if (email && !(v.sujet || "").trim()) { frappe.msgprint("Écrivez l’objet de l’e-mail."); return; }
        const faire = async () => {
          d.get_primary_btn().prop("disabled", true);
          const lignes = [];
          let campagne = null;
          try {
            if (sms) {
              const r = (await frappe.call({ method: ENVOI_API + ".campagne_sms", type: "POST",
                args: { clients, message: v.message }, freeze: true })).message;
              campagne = r.campagne;
              lignes.push(`📱 Campagne SMS <b>${b2b_esc(campagne)}</b> préparée pour ${r.retenus} client(s)${sans_valeur(r)}. <b>Rien n’est encore parti</b> : ouvrez-la pour voir l’aperçu, faire un SMS de test, puis envoyer.`);
            }
            if (email) {
              const r = (await frappe.call({ method: ENVOI_API + ".emails", type: "POST",
                args: { clients, sujet: v.sujet, message: v.message }, freeze: true })).message;
              lignes.push(`✉️ ${r.partis} e-mail(s) ${r.simulation ? "simulé(s) (site de test, rien n’est parti)" : "envoyé(s)"}${sans_valeur(r)}`
                + ((r.echecs || []).length ? ` · échec pour : ${b2b_esc(r.echecs.join(", "))}` : "") + ".");
            }
          } catch (e) {
            if (!lignes.length) { d.get_primary_btn().prop("disabled", false); return; }
            lignes.push("⚠️ La suite a échoué : voyez le message d’erreur.");
          }
          d.hide();
          // L'assistant « Campagne SMS » : aperçu par client, coût, SMS de test, envoi suivi numéro par numéro.
          const ouvrir = campagne ? { label: "Ouvrir la campagne SMS", action: () => { frappe.hide_msgprint(); frappe.route_options = { campagne }; frappe.set_route("campagne-sms"); } } : null;
          frappe.msgprint(Object.assign({ title: "Message aux clients cochés", message: lignes.join("<br><br>"), indicator: "green" },
            ouvrir ? { primary_action: ouvrir } : {}));
        };
        if (email) frappe.confirm(`Envoyer cet e-mail maintenant à <b>${dernier && dernier.email ? dernier.email.clients : ap.email.retenus}</b> client(s) ?`
          + (sms ? " Le SMS, lui, sera seulement préparé." : ""), faire);
        else faire();
      },
    });
    const compter = () => {
      const n = (d.get_value("message") || "").length;
      const max_m = this.envoi.max_message || 1000;
      // Le nombre de SMS par client se lit dans l'aperçu : il dépend des valeurs qui remplacent les balises.
      d.fields_dict.compteur.$wrapper.html(`<span class="b2b-muted">${n} caractère(s) écrits sur ${max_m}</span>`);
    };
    const sans_valeur = (r) => {
      const x = (r.ecartes || []).find((e) => e.motif === "valeur_absente");
      return x ? ` · <b>${x.nombre}</b> écarté(s), ${b2b_esc(x.libelle)}` : "";
    };
    // Balises : une valeur propre à chaque client (nom, commercial, palier de ristourne…) ou un article à SON prix.
    // La liste vient du serveur (customization_app.balises_message), la même que dans l'assistant Campagne SMS.
    const bal = this.envoi.balises || { valeurs: [], articles: [] };
    d.fields_dict.balises.$wrapper.html(`<div class="b2b-balises"><span class="b2b-muted">Insérer une valeur du client :</span>`
      + bal.valeurs.map((b) => `<span class="b2b-balise" data-b="${b2b_esc(b.balise)}" title="${b2b_esc(b.balise)}">${b2b_esc(b.libelle)}</span>`).join("")
      + `<span class="b2b-balise article" title="Le nom d’un article et son prix, celui de la liste de prix de chaque client">➕ Article, prix et remises…</span></div>`);
    let cible = "message";
    d.fields_dict.message.$input.on("focus", () => { cible = "message"; });
    d.fields_dict.sujet.$input.on("focus", () => { cible = "sujet"; });
    const inserer = async (texte) => {
      const nom = cible === "sujet" && d.get_value("canal") !== "SMS" ? "sujet" : "message";
      const el = d.fields_dict[nom].$input[0];
      const debut = el.selectionStart == null ? el.value.length : el.selectionStart;
      const fin = el.selectionEnd == null ? debut : el.selectionEnd;
      await d.set_value(nom, el.value.slice(0, debut) + texte + el.value.slice(fin));
      el.focus();
      el.selectionStart = el.selectionEnd = debut + texte.length;
      compter();
      apercevoir();
    };
    d.fields_dict.balises.$wrapper.on("click", ".b2b-balise:not(.article)", (e) => inserer($(e.currentTarget).attr("data-b")));
    d.fields_dict.balises.$wrapper.on("click", ".b2b-balise.article", () => {
      const formes = bal.formes || [];
      if (!formes.length) return;
      const avec_quantite = formes.filter((f) => f.quantite).map((f) => f.libelle);
      const p = new frappe.ui.Dialog({
        title: "Insérer un article",
        fields: [
          { fieldname: "item", fieldtype: "Link", options: "Item", label: "Article", reqd: 1,
            get_query: () => ({ filters: { disabled: 0, is_sales_item: 1, has_variants: 0 } }), onchange: () => exemple() },
          { fieldname: "forme", fieldtype: "Select", label: "Ce qui s’écrit dans le message", reqd: 1,
            options: formes.map((f) => f.libelle).join("\n"), default: formes[0].libelle, onchange: () => exemple() },
          { fieldname: "quantite", fieldtype: "Int", label: "Quantité", default: 10,
            depends_on: "eval:" + JSON.stringify(avec_quantite) + ".includes(doc.forme)", onchange: () => exemple() },
          { fieldname: "exemple", fieldtype: "HTML" },
        ],
        primary_action_label: "Insérer",
        primary_action: (v) => {
          const f = formes.find((x) => x.libelle === v.forme);
          if (!f) return;
          if (f.quantite && !(v.quantite > 0)) { frappe.msgprint("Indiquez la quantité."); return; }
          p.hide();
          inserer(f.modele.split("__CODE__").join(JSON.stringify(v.item)).split("__QTE__").join(String(v.quantite || "")));
        },
      });
      // Exemple chiffré : ce que lira chaque groupe de clients, selon sa liste de prix (prix TTC, remises par quantité).
      let tour_exemple = 0;
      const exemple = async () => {
        const $e = p.fields_dict.exemple.$wrapper, article = p.get_value("item");
        if (!article) { $e.html(""); return; }
        const moi = ++tour_exemple;
        const quantite = avec_quantite.includes(p.get_value("forme")) ? p.get_value("quantite") : null;
        let r;
        try {
          r = (await frappe.call({ method: "customization_app.balises_message.exemple_article", args: { article, quantite } })).message;
        } catch (e) { return; }
        if (moi !== tour_exemple || !r) return;
        const v = (x) => (x == null ? '<span class="b2b-muted">—</span>' : b2b_esc(x));
        $e.html(`<div class="b2b-muted" style="font-weight:600;margin-bottom:4px;">Exemple — ${b2b_esc(r.nom)} : ce que lira chaque client, selon sa liste de prix</div>
          <table class="table table-bordered" style="font-size:12px;margin-bottom:4px;"><thead><tr><th>Liste de prix du client</th><th>Prix TTC</th><th>Remise sur le prix public</th><th>Remises par quantité</th>${r.quantite ? `<th>Prix pièce pour ${b2b_esc(r.quantite)}</th>` : ""}</tr></thead>
          <tbody>${r.lignes.map((l) => `<tr><td>${b2b_esc(l.liste)}</td><td>${v(l.prix)}</td><td>${l.remise ? "-" + b2b_esc(l.remise) + " %" : v(null)}</td><td>${v(l.remises_quantite)}</td>${r.quantite ? `<td>${v(l.prix_quantite)}</td>` : ""}</tr>`).join("")}</tbody></table>
          <div class="b2b-muted">Un tiret = pas de valeur : ces clients ne recevront pas un message qui l’utilise.</div>`);
      };
      p.show();
    });
    // Aperçu : le message tel que le liront les premiers clients, et combien n'auront rien faute de valeur.
    let minuteur = null, tour = 0, dernier = null;
    const apercevoir = () => {
      clearTimeout(minuteur);
      minuteur = setTimeout(async () => {
        const $a = d.fields_dict.apercu.$wrapper;
        const message = d.get_value("message") || "";
        if (!message.trim()) { dernier = null; $a.html(""); return; }
        const moi = ++tour;
        let r;
        try {
          r = (await frappe.call({ method: ENVOI_API + ".apercu_message", type: "POST",
            args: { clients, message, sujet: d.get_value("sujet") || "", canal: d.get_value("canal") } })).message || {};
        } catch (e) { return; }
        if (moi !== tour) return;
        dernier = r;
        if (r.erreur) { $a.html(`<div class="b2b-apercu-msg erreur">⚠️ ${b2b_esc(r.erreur)}</div>`); return; }
        const absents = [["sms", "le SMS"], ["email", "l’e-mail"]].filter(([k]) => r[k] && r[k].absents).map(([k, quoi]) =>
          `<div class="b2b-apercu-msg absent">⚠️ <b>${r[k].absents}</b> client(s) ne recevront pas ${quoi}, faute de valeur : `
          + `${b2b_esc(r[k].exemples_absents.join(" ; "))}${r[k].absents > r[k].exemples_absents.length ? "…" : ""}</div>`).join("");
        $a.html(`<div class="b2b-muted" style="font-weight:600;margin-top:6px;">Aperçu</div>`
          + ((r.apercus || []).map((x) => `<div class="b2b-apercu-msg"><b>${b2b_esc(x.nom)}</b> <span class="b2b-muted">· ${x.longueur} car.`
            + `${d.get_value("canal") !== "E-mail" ? ` · ${x.segments} SMS` : ""}</span>`
            + `${x.objet ? `<div class="b2b-muted">Objet : ${b2b_esc(x.objet)}</div>` : ""}<div class="texte">${b2b_esc(x.texte)}</div></div>`).join("")
            || '<div class="b2b-apercu-msg absent">Aucun client coché ne peut recevoir ce message.</div>')
          + absents);
      }, 600);
    };
    d.fields_dict.message.$input.on("input", () => { compter(); apercevoir(); });
    d.fields_dict.sujet.$input.on("input", apercevoir);
    d.fields_dict.canal.$input.on("change", () => { compter(); apercevoir(); });
    d.show();
    compter();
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
        this.repartition.donnees = null;
        frappe.show_alert({ message: v.sales_person ? `Rattaché à ${v.sales_person}.` : "Plus de commercial rattaché.", indicator: "green" });
        this.charger();
      },
    });
    d.show();
  }
}

const PLAFONDS_API = "customization_app.plafonds_b2b";
const REGLAGES_CLIENTS_API = "customization_app.reglages_clients_b2b";
const plafond_m = v => v == null || !Number.isFinite(Number(v)) ? "À vérifier" : format_currency(Number(v), "TND", 3);
const plafond_peut = (l, droit) => l?.[droit] === true;
const plafond_selectionnable = l => ["peut_modifier_plafond", "peut_modifier_accord", "peut_modifier_facturation", "peut_modifier_acces"].some(droit => plafond_peut(l, droit));
const plafond_oui = v => v === true || v === 1 || v === "Oui";
const plafond_binaire = v => v == null ? "À vérifier" : plafond_oui(v) ? "Oui" : "Non";
const plafond_situation = l => l.depasse ? "Dépassé" : l.atteint ? "Atteint" : l.a_rapprocher > .001 ? "À rapprocher" : Number(l.plafond_effectif) === 0 ? "Paiement avant livraison" : "Disponible";

function plafond_erreur(error) {
  try {
    const messages = JSON.parse(error?.responseJSON?._server_messages || "[]").map(message => {
      try { return JSON.parse(message).message; } catch { return message; }
    }).filter(message => typeof message === "string");
    if (messages.length) return messages.join(" ");
  } catch { /* Le message de secours ne dévoile pas les détails techniques. */ }
  return "Enregistrement non confirmé. Actualisez le tableau avant de réessayer si les réglages ont changé.";
}

function plafond_ligne_html(l, selectionne = false) {
  const e = b2b_esc, nom = l.nom || l.client;
  const etat = plafond_situation(l);
  const modifier = (droit, champ, label) => plafond_peut(l, droit) ? `<button type="button" class="btn btn-xs btn-default bp-modifier-reglages" data-champ="${champ}" aria-label="Modifier ${label} de ${e(nom)}">Modifier</button>` : "";
  return `<tr class="b2b-plafond-ligne" data-client="${e(l.client)}">
    <td class="bp-client" data-label="Client">
      <div class="bp-client-titre"><input type="checkbox" class="bp-selection" aria-label="Sélectionner ${e(nom)}" ${selectionne ? "checked" : ""} ${plafond_selectionnable(l) ? "" : 'disabled title="Consultation uniquement"'}>
        <a href="/app/customer/${encodeURIComponent(l.client)}"><b>${e(nom)}</b></a></div>
      <div class="b2b-muted">${e(l.groupe)}</div>
      <div class="bp-badge">${b2b_paiement_compact(l.paiement_calcule, nom)}</div>
      ${l.retour_aramex ? b2b_paiement_compact(l.retour_aramex, nom) : ""}
    </td>
    <td class="bp-accord" data-label="Accord de paiement"><div>${e(l.condition_paiement || "À vérifier")}</div><div class="b2b-muted">${e(l.source_condition)}</div>
      ${plafond_peut(l, "peut_modifier_accord") ? `<button type="button" class="btn btn-xs btn-default b2b-profil-client" data-client="${e(l.client)}">Modifier l’accord</button>` : ""}</td>
    <td class="num bp-plafond" data-label="Plafond autorisé"><strong>${e(plafond_m(l.plafond_effectif))}</strong><div class="b2b-muted">${l.manuel_actif ? "Manuel" : "Calculé"}</div>
      ${l.manuel_actif ? `<div class="b2b-muted">Calculé : ${e(plafond_m(l.plafond_calcule))}</div>` : ""}
      ${plafond_peut(l, "peut_modifier_plafond") ? `<button type="button" class="btn btn-xs btn-default bp-modifier-plafond" aria-label="Modifier le plafond de ${e(nom)}">Modifier</button>` : ""}
      <details class="bp-calcul"><summary>Détail du calcul</summary><div class="b2b-plafonds-calcul">
        <dl><dt>Encaissements sur 90 jours</dt><dd>${e(plafond_m(l.encaissements_90))}</dd><dt>Moyenne sur 3 mois</dt><dd>${e(plafond_m(l.mensuel_90))}</dd>
        <dt>Encaissements sur 180 jours</dt><dd>${e(plafond_m(l.encaissements_180))}</dd><dt>Moyenne sur 6 mois</dt><dd>${e(plafond_m(l.mensuel_180))}</dd>
        <dt>Base mensuelle retenue</dt><dd>${e(plafond_m(l.base_mensuelle))}</dd><dt>Jours de référence</dt><dd>${e(l.jours_dette)}</dd>
        <dt>Plafond brut</dt><dd>${e(plafond_m(l.plafond_brut))}</dd><dt>Palier</dt><dd>${e(plafond_m(l.palier))}</dd><dt>Plafond calculé</dt><dd>${e(plafond_m(l.plafond_calcule))}</dd></dl>
        ${l.remarque ? `<p>Motif : ${e(l.remarque)}</p>` : ""}${l.manuel_modifie_par ? `<p>Réglé par ${e(l.manuel_modifie_par)} · ${e(l.manuel_modifie_le)}</p>` : ""}</div></details></td>
    <td class="num" data-label="Dette livrée"><strong>${e(plafond_m(l.dette_livree))}</strong>${l.taux_utilisation != null ? `<div class="b2b-muted">${e(l.taux_utilisation)} % utilisé</div>` : ""}</td>
    <td class="num" data-label="Disponible"><strong>${e(plafond_m(l.marge))}</strong></td>
    <td class="bp-reglage" data-label="Facturation mensuelle"><span>${plafond_binaire(l.facture_mensuelle)}</span>${modifier("peut_modifier_facturation", "facture_mensuelle", "la facturation mensuelle")}
      ${plafond_oui(l.facture_mensuelle) ? `<button type="button" class="btn btn-xs btn-default bp-facturer" aria-label="Facturer maintenant pour ${e(nom)}">🧾 Facturer maintenant</button>` : ""}</td>
    <td class="bp-reglage" data-label="Accès B2B"><span>${plafond_binaire(l.acces_b2b)}</span>${modifier("peut_modifier_acces", "acces_b2b", "l’accès B2B")}</td>
    <td class="bp-situation" data-label="Situation"><span class="b2b-badge ${l.atteint ? "a3" : l.a_rapprocher > .001 ? "a2" : "ok"}">${e(etat)}</span>
      <div class="b2b-muted">Ristourne ${l.ristourne_suspendue ? "suspendue" : "utilisable si disponible"}</div>
      ${Number(l.a_rapprocher) > .001 ? `<div class="bp-attention">À rapprocher : ${e(plafond_m(l.a_rapprocher))}</div>` : ""}
      ${l.instruction || l.dette_non_livree || l.dette_livree_non_datee || (l.anomalies || []).length ? `<details><summary>Voir le détail</summary><div>${e(l.instruction || "")}
        ${l.dette_non_livree ? `<p>Non livré : ${e(plafond_m(l.dette_non_livree))}</p>` : ""}
        ${l.dette_livree_non_datee ? `<p>Dont affecté à la commande, sans BL daté : ${e(plafond_m(l.dette_livree_non_datee))}</p>` : ""}
        ${(l.anomalies || []).length ? `<ul>${l.anomalies.map(a => `<li>${e(a)}</li>`).join("")}</ul>` : ""}</div></details>` : ""}</td>
  </tr>`;
}

function facture_contacts(f) {
  const mobiles = f.mobiles?.length ? f.mobiles.join(", ") : "aucun mobile valide";
  return f.email ? `E-mail · ${b2b_esc(f.email)}<br>SMS · ${b2b_esc(mobiles)}` : "";
}

function facture_apercu(f) {
  const e = b2b_esc, montant = v => e(b2b_m3(v)), n = f.pris.length;
  const details = (libelle, lignes) => lignes.length ? `
    <details style="margin:10px 0"><summary style="cursor:pointer">${libelle} (${lignes.length})</summary>
      ${lignes.map(l => `<div style="padding:6px 0;border-bottom:1px solid var(--border-color)">
        <b>${e(l.bl)}</b> · ${e(b2b_date(l.date))}<br>${l.motif ? e(l.motif) : montant(l.montant)}</div>`).join("")}
    </details>` : "";
  return `<div style="overflow-wrap:anywhere">
    <p><strong>${n ? montant(f.ttc) + " TTC · " + n + " BL" : "Rien à facturer ce mois-ci"}</strong>
      <br>${e(f.client)} · au ${e(b2b_date(f.date))}</p>
    ${n ? `<p>Remise · ${montant(f.remise)}${f.mention ? "<br>" + e(f.mention) : ""}
      <br>Déjà payé · ${montant(f.paye)}${f.credit ? "<br>dont crédit antérieur · " + montant(f.credit) : ""}
      ${f.ajustements ? "<br>Autres règlements · " + montant(f.ajustements) : ""}
      <br><strong>Reste à payer · ${montant(f.reste)}</strong></p>` : ""}
    ${details("BL retenus", f.pris)}${details("BL écartés et motifs", f.ecartes)}
    ${n ? `<p>Les prochaines livraisons pourront faire l’objet d’une deuxième facture en fin de mois.</p>
      <p><b>La confirmation valide et numérote définitivement la facture.</b></p>
      ${f.email ? `<p>Si la case est cochée, la facture sera envoyée par e-mail avec son PDF.
        ${f.mobiles.length ? "Le client sera prévenu par SMS." : "Aucun SMS ne partira."}<br>${facture_contacts(f)}</p>`
        : "<p>Sans adresse e-mail valide, vous pouvez facturer sans envoi. Aucun SMS ne partira.</p>"}` : ""}
  </div>`;
}

async function facturer_client_pro(client) {
  const appel = async (methode, args) => (await frappe.call({
    method: B2B_API + "." + methode, args, type: "POST", freeze: true, silent: true
  })).message;
  const erreur = texte => frappe.msgprint({title: "Facturation mensuelle", indicator: "red", message: b2b_esc(texte)});
  let f;
  try {
    f = await appel("apercu_facture_mensuelle", {client});
    if (f.erreur) return erreur(f.erreur);
    if (f.client !== client || (f.pris.length && !f.empreinte)) throw new Error();
  } catch {
    return erreur("Aperçu indisponible. Vérifiez vos droits et réessayez.");
  }
  const champs = [{fieldtype: "HTML", fieldname: "apercu"}];
  if (f.pris.length && f.email) {
    champs.push({fieldtype: "Check", fieldname: "envoyer", default: 1, label: "Envoyer au client (e-mail et SMS)"});
  }
  const d = new frappe.ui.Dialog({title: "Facturation mensuelle", fields: champs});
  d.fields_dict.apercu.$wrapper.html(facture_apercu(f));
  d.fields_dict.envoyer?.$input.on("change", () => {
    d.get_primary_btn().text(d.get_value("envoyer") ? "Valider et envoyer" : "Valider sans envoi");
  });
  let confirme = false;
  if (f.pris.length) {
    d.set_primary_action(f.email ? "Valider et envoyer" : "Valider sans envoi", async valeurs => {
      if (confirme) return;
      confirme = true;
      d.get_primary_btn().prop("disabled", true);
      const envoyer = f.email && valeurs.envoyer ? 1 : 0;
      try {
        const r = await appel("facturer_maintenant", {client, empreinte: f.empreinte, envoyer});
        d.hide();
        if (r.erreur) return erreur(r.erreur);
        if (!r.facture || !r.numero) throw new Error();
        frappe.msgprint({title: "Facture validée", indicator: "green", message:
          `<div style="overflow-wrap:anywhere"><a href="/app/sales-invoice/${encodeURIComponent(r.facture)}"><b>${b2b_esc(r.numero)}</b></a>
          · ${b2b_esc(b2b_m3(r.ttc))} TTC<br>${b2b_esc(client)}<hr>
          ${r.email ? "Envoi en file d’attente<br>" + facture_contacts(r) : "Facture créée sans envoi."}</div>`});
      } catch {
        d.hide();
        erreur("Résultat non confirmé. Vérifiez les factures du client avant de réessayer.");
      }
    });
  }
  d.show();
}

class PlafondsB2B {
  constructor($root) {
    this.$root = $root; this.donnees = null; this.selection = new Set(); this.visibles = []; this.sequence = 0;
    this.page = 1; this.taille = 25; this.tri = "nom_asc"; this.chargement = false; this.ecriture = false;
    $root.find("#b2b-plafonds-rafraichir").on("click", () => this.charger(true));
    $root.find("#b2b-plafonds-groupe, #b2b-plafonds-etat, #b2b-filtre-mensuel, #b2b-filtre-badge, #b2b-filtre-acces, #b2b-filtre-mode").on("change", () => this.changer_vue("de filtre"));
    $root.find("#b2b-plafonds-recherche").on("input", () => this.changer_vue("de recherche"));
    $root.find("#b2b-plafonds-tri").on("change", e => { this.tri = e.target.value; this.changer_vue("de tri"); });
    $root.find("#b2b-plafonds-taille").on("change", e => { this.taille = Number(e.target.value) || 25; this.changer_vue("du nombre de lignes"); });
    $root.find("#b2b-page-precedente, #b2b-page-suivante").on("click", e => {
      this.vider_selection("Sélection effacée après changement de page.");
      this.page += e.currentTarget.id === "b2b-page-suivante" ? 1 : -1; this.rendre();
    });
    $root.on("click", ".bp-trier", e => {
      const cle = e.currentTarget.dataset.tri;
      this.tri = this.tri === cle + "_asc" ? cle + "_desc" : cle + "_asc";
      $root.find("#b2b-plafonds-tri").val(this.tri); this.changer_vue("de tri");
    });
    $root.on("change", ".bp-selection", e => {
      const client = e.target.closest("tr").dataset.client;
      if (e.target.checked && this.visibles.includes(client)) this.selection.add(client); else this.selection.delete(client);
      this.etat_selection();
    });
    $root.find("#b2b-cocher-tous").on("change", e => {
      this.selection = new Set(e.target.checked ? this.visibles : []);
      $root.find(".bp-selection:not(:disabled)").prop("checked", e.target.checked); this.etat_selection();
    });
    $root.find("#b2b-effacer-selection").on("click", () => { this.vider_selection("Sélection effacée."); this.rendre(); });
    $root.find("#b2b-affecter-selection").on("click", () => {
      if (this.selection_autorisee("peut_modifier_accord")) $root.trigger("choisir-profil-selection", [Array.from(this.selection)]);
    });
    $root.find("#b2b-plafond-selection").on("click", () => this.dialogue_plafond([...this.selection]));
    $root.find("#b2b-calcul-selection").on("click", () => this.dialogue_plafond([...this.selection], true));
    $root.find("#b2b-reglages-selection").on("click", () => this.dialogue_reglages([...this.selection]));
    $root.on("click", ".bp-modifier-plafond", e => this.dialogue_plafond([e.currentTarget.closest("tr").dataset.client]));
    $root.on("click", ".bp-modifier-reglages", e => this.dialogue_reglages([e.currentTarget.closest("tr").dataset.client], e.currentTarget.dataset.champ));
    $root.on("click", ".bp-facturer", e => facturer_client_pro(e.currentTarget.closest("tr").dataset.client));
  }
  ligne(client) { return this.donnees?.lignes.find(l => l.client === client); }
  selection_autorisee(droit, clients = [...this.selection]) {
    return !!clients.length && clients.every(client => plafond_peut(this.ligne(client), droit));
  }
  message(texte, erreur = false) {
    this.$root.find("#b2b-selection-message").text(texte).toggleClass("b2b-plafonds-erreur", erreur).attr("role", erreur ? "alert" : "status");
  }
  vider_selection(texte) { if (this.selection.size && texte) this.message(texte); this.selection.clear(); }
  changer_vue(raison) { this.vider_selection("Sélection effacée après changement " + raison + "."); this.page = 1; this.rendre(); }
  verrouiller() {
    const busy = this.chargement || this.ecriture;
    this.$root.find("#b2b-plafonds-rafraichir, #b2b-plafonds-pilotage select, #b2b-plafonds-recherche, .bp-trier, .bp-modifier-plafond, .bp-modifier-reglages, .bp-facturer, #b2b-plafonds-liste .b2b-profil-client").prop("disabled", busy);
    this.$root.find(".bp-selection").each((_i, el) => { el.disabled = busy || !plafond_selectionnable(this.ligne(el.closest("tr").dataset.client)); });
    if (busy) this.$root.find("#b2b-page-precedente, #b2b-page-suivante").prop("disabled", true);
    this.etat_selection();
  }
  async charger(actualiser_badges = false, conserver_selection = false) {
    if (this.ecriture) return;
    const seq = ++this.sequence; this.chargement = true;
    if (!conserver_selection) this.vider_selection("Sélection effacée après actualisation du tableau.");
    this.verrouiller();
    this.$root.find("#b2b-plafonds-liste").html('<div class="b2b-vide" role="status">Lecture des plafonds et des réglages des clients…</div>');
    try {
      const {message} = await frappe.call({method: PLAFONDS_API + ".tableau"});
      if (seq !== this.sequence) return;
      if (!message || !Array.isArray(message.lignes) || !Array.isArray(message.groupes)) throw new Error("Tableau indisponible");
      this.donnees = message;
      if (conserver_selection) this.selection = new Set(message.lignes.filter(l => this.selection.has(l.client) && plafond_selectionnable(l)).map(l => l.client));
      const $b = this.$root.find("#b2b-filtre-badge"), badge = $b.val();
      $b.html('<option value="">Tous les badges</option><option value="aucun">Badge à actualiser</option>' + (message.badges || []).map(x => `<option value="${b2b_esc(x)}">${b2b_esc(x)}</option>`).join("")).val(badge || "");
      if (message.guide_badges) this.$root.find("#b2b-legende-paiement").html(`<p>${b2b_esc(message.guide_badges.sous_titre)}</p>` + (message.guide_badges.badges || []).map(b => `<p><b>${b2b_esc(b.badge)}</b> · ${b2b_esc(b.phrase)}</p>`).join(""));
      const $g = this.$root.find("#b2b-plafonds-groupe"), choix = $g.val();
      $g.html('<option value="">Tous les groupes</option>' + message.groupes.map(g => `<option value="${b2b_esc(g)}">${b2b_esc(g)}</option>`).join("")).val(choix || "");
      this.$root.find("#b2b-plafonds-date").text("Calcul au " + b2b_date(message.date)); this.rendre();
      b2b_charger_badges(message.lignes, actualiser_badges, () => seq === this.sequence, lot => {
        if ($b.val()) { this.rendre(); return; }
        const lus = new Map(lot.map(l => [l.client, l]));
        this.$root.find("tr.b2b-plafond-ligne").each((_, tr) => {
          const l = lus.get(tr.dataset.client);
          if (l) $(tr).find(".bp-badge").html(b2b_paiement_compact(l.paiement_calcule, l.nom || l.client));
        });
      });
    } catch {
      if (seq !== this.sequence) return;
      this.donnees = null; this.visibles = []; this.selection.clear();
      this.$root.find("#b2b-plafonds-stats, #b2b-plafonds-pagination").empty();
      this.$root.find("#b2b-actions-selection, #b2b-defaut-groupe").prop("hidden", true);
      this.$root.find("#b2b-plafonds-liste").html('<div class="b2b-vide" role="alert">Le tableau est indisponible. Cliquez sur « Actualiser » pour réessayer.</div>');
    } finally { if (seq === this.sequence) { this.chargement = false; if (this.donnees) this.rendre(); this.verrouiller(); } }
  }
  rendre() {
    if (!this.donnees) return;
    const valeur = id => this.$root.find(id).val() || "";
    const groupe = valeur("#b2b-plafonds-groupe"), etat = valeur("#b2b-plafonds-etat"), mensuel = valeur("#b2b-filtre-mensuel"), badge = valeur("#b2b-filtre-badge"), acces = valeur("#b2b-filtre-acces"), mode = valeur("#b2b-filtre-mode");
    const recherche = String(valeur("#b2b-plafonds-recherche")).trim().toLocaleLowerCase();
    const rows = this.donnees.lignes.filter(l => (!groupe || groupe === l.groupe) && (!recherche || `${l.nom} ${l.client}`.toLocaleLowerCase().includes(recherche)) &&
      (!mensuel || l.facture_mensuelle != null && plafond_oui(l.facture_mensuelle) === (mensuel === "oui")) &&
      (!acces || l.acces_b2b != null && plafond_oui(l.acces_b2b) === (acces === "oui")) && (!mode || !!l.manuel_actif === (mode === "manuel")) &&
      (!badge || l.paiement_calcule?.badge === badge || l.retour_aramex?.badge === badge || badge === "aucun" && l.paiement_calcule === null) &&
      (!etat || (etat === "atteint" ? l.atteint : etat === "a_rapprocher" ? l.a_rapprocher > .001 : etat === "comptant" ? Number(l.plafond_effectif) === 0 : l.etat === etat)));
    const [cle, sens] = this.tri.split("_"), direction = sens === "desc" ? -1 : 1;
    const champs = {plafond: "plafond_effectif", dette: "dette_livree", disponible: "marge"};
    const ordreEtat = {depasse: 0, atteint: 1, a_rapprocher: 2, comptant: 3, disponible: 4};
    rows.sort((a, b) => {
      const resultat = cle === "nom" ? String(a.nom || a.client).localeCompare(String(b.nom || b.client), "fr", {numeric: true})
        : cle === "etat" ? (ordreEtat[a.etat] ?? 9) - (ordreEtat[b.etat] ?? 9) : Number(a[champs[cle]] || 0) - Number(b[champs[cle]] || 0);
      return resultat * direction || String(a.client).localeCompare(String(b.client), "fr", {numeric: true});
    });
    const pages = Math.max(1, Math.ceil(rows.length / this.taille)); this.page = Math.max(1, Math.min(this.page, pages));
    const debut = (this.page - 1) * this.taille, affichees = rows.slice(debut, debut + this.taille);
    this.visibles = affichees.filter(plafond_selectionnable).map(l => l.client);
    this.selection = new Set(this.visibles.filter(c => this.selection.has(c)));
    this.$root.find("#b2b-plafonds-stats").text(`${rows.length} client${rows.length === 1 ? "" : "s"} · ${rows.filter(l => l.atteint).length} plafond(s) atteint(s) · ${rows.filter(l => l.manuel_actif).length} manuel(s)`);
    const entete = (texte, key) => `<th aria-sort="${cle === key ? sens === "desc" ? "descending" : "ascending" : "none"}"><button type="button" class="bp-trier" data-tri="${key}">${texte}${cle === key ? sens === "desc" ? " ↓" : " ↑" : ""}</button></th>`;
    this.$root.find("#b2b-plafonds-liste").html(affichees.length ? `<table class="b2b-table b2b-plafonds-table"><thead><tr>${entete("Client", "nom")}<th>Accord de paiement</th>${entete("Plafond autorisé", "plafond")}${entete("Dette livrée", "dette")}${entete("Disponible", "disponible")}<th>Facturation mensuelle</th><th>Accès B2B</th>${entete("Situation", "etat")}</tr></thead><tbody>${affichees.map(l => plafond_ligne_html(l, this.selection.has(l.client))).join("")}</tbody></table>` : '<div class="b2b-vide">Aucun client pour ces filtres.</div>');
    this.$root.find("#b2b-plafonds-pagination").text(rows.length ? `${debut + 1}–${debut + affichees.length} sur ${rows.length} clients · page ${this.page}/${pages}` : "Aucun client affiché");
    this.$root.find("#b2b-page-precedente").prop("disabled", this.page <= 1 || this.ecriture || this.chargement);
    this.$root.find("#b2b-page-suivante").prop("disabled", this.page >= pages || this.ecriture || this.chargement);
    this.$root.find("#b2b-defaut-groupe").prop("hidden", !groupe || !this.donnees.lignes.some(l => l.groupe === groupe && plafond_peut(l, "peut_modifier_accord")));
    this.etat_selection();
  }
  etat_selection() {
    const n = this.selection.size, busy = this.ecriture || this.chargement;
    this.$root.find("#b2b-actions-selection").prop("hidden", !this.donnees || !this.visibles.length);
    this.$root.find("#b2b-cocher-tous").prop("disabled", busy || !this.visibles.length).prop("checked", n > 0 && n === this.visibles.length).prop("indeterminate", n > 0 && n < this.visibles.length);
    this.$root.find("#b2b-affecter-selection").prop("disabled", busy || !this.selection_autorisee("peut_modifier_accord"));
    this.$root.find("#b2b-plafond-selection, #b2b-calcul-selection").prop("disabled", busy || !this.selection_autorisee("peut_modifier_plafond"));
    this.$root.find("#b2b-reglages-selection").prop("disabled", busy || !(this.selection_autorisee("peut_modifier_facturation") || this.selection_autorisee("peut_modifier_acces")));
    this.$root.find("#b2b-effacer-selection").prop("disabled", busy || !n);
    this.$root.find("#b2b-total-selection").text(n === 1 ? "1 client sélectionné sur cette page" : `${n} clients sélectionnés sur cette page`);
  }
  apercu_clients(clients) {
    const liste = clients.map(c => `<li>${b2b_esc(this.ligne(c)?.nom || c)}</li>`).join("");
    return `<p><strong>${clients.length} client${clients.length === 1 ? "" : "s"} concerné${clients.length === 1 ? "" : "s"}</strong></p><details class="bp-dialog-clients"><summary>Voir les clients concernés</summary><ul>${liste}</ul></details>`;
  }
  dialogue_plafond(clients, automatique = false) {
    if (this.ecriture || this.chargement || !this.selection_autorisee("peut_modifier_plafond", clients)) return;
    const seules = clients.length === 1, ligne = this.ligne(clients[0]);
    const versions = Object.fromEntries(clients.map(c => [c, this.ligne(c).manuel_modifie_le || ""]));
    let d;
    const fields = [{fieldtype: "HTML", options: this.apercu_clients(clients) + (automatique ? "<p>Chaque client retrouvera son propre plafond calculé.</p>" : seules ? "<p>Choisissez le plafond calculé ou un montant manuel pour ce client.</p>" : "<p>Le même plafond autorisé sera appliqué à chaque client sélectionné.</p>")}];
    if (seules && !automatique) fields.push({fieldname: "mode", fieldtype: "Select", label: "Mode du plafond", options: [{label: "Montant manuel", value: "manuel"}, {label: "Plafond calculé", value: "calcul"}], default: ligne.manuel_actif ? "manuel" : "calcul", onchange: () => {
      if (!d) return;
      const manuel = d.get_value("mode") === "manuel";
      d.set_df_property("montant", "reqd", manuel ? 1 : 0); d.set_df_property("montant", "hidden", !manuel);
      d.set_df_property("remarque", "hidden", !manuel);
    }});
    if (!automatique) fields.push({fieldname: "montant", fieldtype: "Currency", label: "Plafond autorisé par client (DT)", reqd: 1, default: seules ? ligne.plafond_effectif : undefined, precision: 3, description: "Saisissez un montant positif ou zéro. Ce montant s’applique à chaque client."});
    if (!automatique) fields.push({fieldname: "remarque", fieldtype: "Small Text", label: "Motif (facultatif)", default: seules ? ligne.remarque || "" : "", description: seules ? "" : "Laisser vide conserve le motif existant de chaque client."});
    fields.push({fieldname: "message", fieldtype: "HTML"});
    d = new frappe.ui.Dialog({title: automatique ? "Revenir au plafond calculé" : "Modifier le plafond autorisé", fields,
      primary_action_label: automatique ? "Revenir au calcul" : "Enregistrer le plafond", secondary_action_label: "Annuler", secondary_action: () => d.hide(),
      primary_action: async valeurs => {
        if (this.ecriture) return;
        const calcul = automatique || seules && valeurs.mode === "calcul";
        const montant = calcul ? 0 : Number(valeurs.montant);
        if (!calcul && (valeurs.montant == null || valeurs.montant === "" || !Number.isFinite(montant) || montant < 0)) {
          d.fields_dict.message.$wrapper.text("Saisissez un montant positif ou zéro."); return;
        }
        const args = {clients, actif: calcul ? 0 : 1, montant, versions};
        if (!calcul && (seules || String(valeurs.remarque || "").trim())) args.remarque = String(valeurs.remarque || "").trim();
        await this.enregistrer_dialogue(d, PLAFONDS_API + ".enregistrer_manuels", args, clients, false);
      }});
    if (seules && !automatique) d.fields_dict.mode.df.onchange();
    d.show(); return d;
  }
  dialogue_reglages(clients, champ = "") {
    if (this.ecriture || this.chargement || !clients.length) return;
    const champs = [
      {nom: "facture_mensuelle", droit: "peut_modifier_facturation", label: "Facturation mensuelle du client"},
      {nom: "acces_b2b", droit: "peut_modifier_acces", label: "Accès à la plateforme B2B"},
    ].filter(c => (!champ || champ === c.nom) && this.selection_autorisee(c.droit, clients));
    if (!champs.length) return;
    const versions = Object.fromEntries(clients.map(c => [c, this.ligne(c).client_modifie_le]));
    const fields = [{fieldtype: "HTML", options: this.apercu_clients(clients) + "<p>Choisissez uniquement les paramètres à modifier. Les autres réglages seront conservés.</p>"}];
    champs.forEach(c => fields.push({fieldname: c.nom, fieldtype: "Select", label: c.label,
      options: [{label: "Ne pas modifier", value: ""}, {label: "Oui", value: "1"}, {label: "Non", value: "0"}], default: "",
      description: clients.length === 1 ? "Actuellement : " + plafond_binaire(this.ligne(clients[0])[c.nom]) : "La valeur choisie s’applique à chaque client sélectionné."}));
    fields.push({fieldname: "message", fieldtype: "HTML"});
    const d = new frappe.ui.Dialog({title: "Modifier les réglages clients", fields, primary_action_label: "Enregistrer les réglages", secondary_action_label: "Annuler", secondary_action: () => d.hide(),
      primary_action: async valeurs => {
        if (this.ecriture) return;
        const changements = {};
        champs.forEach(c => { if (["0", "1"].includes(valeurs[c.nom])) changements[c.nom] = valeurs[c.nom] === "1"; });
        if (!Object.keys(changements).length) { d.fields_dict.message.$wrapper.text("Choisissez au moins un réglage à modifier."); return; }
        await this.enregistrer_dialogue(d, REGLAGES_CLIENTS_API + ".enregistrer", {clients, valeurs: changements, versions}, clients, true);
      }});
    d.show(); return d;
  }
  async enregistrer_dialogue(dialogue, methode, args, clients, reglages) {
    this.ecriture = true; this.verrouiller(); dialogue.get_primary_btn().prop("disabled", true);
    dialogue.fields_dict.message.$wrapper.text("Enregistrement en cours…");
    try {
      const {message} = await frappe.call({method: methode, type: "POST", args});
      if (!message || !Array.isArray(message.lignes) || !Number.isInteger(message.modifies) || message.modifies < 0
          || message.modifies > clients.length || message.lignes.length !== clients.length
          || new Set(message.lignes.map(l => l.client)).size !== clients.length || message.lignes.some(l => !clients.includes(l.client))) throw new Error("Résultat non confirmé");
      message.lignes.forEach(nouvelle => { const i = this.donnees.lignes.findIndex(l => l.client === nouvelle.client); if (i >= 0) this.donnees.lignes[i] = {...this.donnees.lignes[i], ...nouvelle}; });
      this.selection.clear();
      if (reglages) await this.$root.triggerHandler("reglages-clients-modifies");
      dialogue.hide(); this.rendre();
      this.message(`${message.modifies} client${message.modifies === 1 ? "" : "s"} mis à jour.`, false);
    } catch (error) {
      const texte = plafond_erreur(error);
      dialogue.fields_dict.message.$wrapper.text(texte).attr("role", "alert"); this.message(texte, true);
      if (error?.responseJSON?.exc_type === "TimestampMismatchError") dialogue.__version_perimee = true;
    } finally {
      this.ecriture = false; dialogue.get_primary_btn().prop("disabled", !!dialogue.__version_perimee); this.verrouiller();
      if (this.donnees) this.rendre();
    }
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
    if (!this.donnees) this.$root.find("#b2b-conditions-groupes").text("Chargement des profils…");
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
      this.$root.find("#b2b-conditions-clients").empty();
      this.$root.find("#b2b-conditions-groupes").text("Impossible de charger les profils par groupe. Actualisez la page pour réessayer.");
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
    this.$root.find("#b2b-conditions-groupes").html('<table class="b2b-table b2b-conditions-table"><thead><tr><th>Groupe</th><th>Profil applicable</th><th>Action</th></tr></thead><tbody>' + d.groupes.map(g => `<tr><td data-label="Groupe"><b>${b2b_esc(g.customer_group || "Groupes B2B sans règle")}</b></td><td data-label="Profil"><div>${this.regle_html(g)}</div></td><td data-label="Action"><div>${g.comptant_par_defaut ? "Accord par client uniquement" : d.peut_modifier ? `<button type="button" class="btn btn-default btn-xs b2b-profil-groupe" data-groupe="${b2b_esc(g.customer_group || "")}">Choisir le profil</button>` : "Consultation"}</div></td></tr>`).join("") + '</tbody></table>');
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
    const titre = lot ? "Affecter un profil aux clients sélectionnés" : type === "groupe" ? "Profil du groupe — " + (nom || "Groupes B2B sans règle") : "Profil de paiement du client";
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
