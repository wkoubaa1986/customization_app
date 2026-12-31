/**
 * « Stock par entrepôt » — le stock vu du téléphone.
 *
 *  - Solde : le stock d'un entrepôt (ou de tous). L'employé qui a un entrepôt (son véhicule) le voit par défaut.
 *    Toucher un article ouvre ses mouvements (entrées / sorties).
 *  - Entrées / Sorties : sur une période, les mouvements par article, en deux sous-onglets. Chaque sortie dit
 *    sa pièce, sa commande, son client et les tâches de la commande ; chaque entrée dit son origine (transfert
 *    depuis tel entrepôt et qui l’a validé, achat et fournisseur, BL retour et sa commande, rapprochement).
 *  - Transfert (responsable magasin) : d'un entrepôt à un autre, sur les trajets du réglage ; un trajet qui
 *    touche un véhicule est en double validation (l'employé ↔ un responsable magasin, en va-et-vient).
 *  - À zéro (responsable magasin) : ramène un entrepôt à zéro par transferts avec le Magasin, pour que
 *    l'écart ne reste que sur le Magasin.
 *  - Inventaire du Magasin (rôle Inventaire Magasin, bouton du Solde) : tous les articles suivis au Magasin,
 *    une case par emplacement (manques négatifs possibles), enregistrement au fil de l'eau et ajustements de stock à la clôture.
 *  - Retours : réception par le magasin, puis le client réglé (dette, avoir) par un employé autre que le magasinier.
 */

frappe.pages["stock-entrepots"].on_page_load = function (wrapper) {
  frappe.ui.make_app_page({ parent: wrapper, title: "Stock", single_column: true });
  $(wrapper).find(".layout-main-section").html(frappe.render_template("stock_entrepots", {}));
  wrapper.se = new StockEntrepots(wrapper);
};
frappe.pages["stock-entrepots"].on_page_show = function (wrapper) {
  if (!(wrapper.se && wrapper.se.pret)) return;
  if (wrapper.se.appliquerRouteInventaire()) return;
  if (wrapper.se.appliquerRoutePilotage()) return;
  // Page déjà ouverte : un lien « ?verif=… » (Ma journée) mène quand même à la vérification.
  const verif = frappe.route_options && frappe.route_options.verif;
  if (verif) { frappe.route_options = null; wrapper.se.comptage = verif; wrapper.se.montrer("verif"); return; }
  // « ?verif_conteneur=VCONT-… » (fenêtre des commandes d'achat de la Liste Commande Import) : la feuille du conteneur.
  const vc = frappe.route_options && frappe.route_options.verif_conteneur;
  if (vc) { frappe.route_options = null; wrapper.se.conteneur = vc; wrapper.se.montrer("verif"); return; }
  // Idem pour « ?valider=… » (transfert à valider, bandeau de Ma journée) : seule l'ouverture initiale le lisait,
  // le bouton « Vérifier les quantités et valider » ne faisait rien si la page avait déjà été ouverte (24/11/2026).
  const valider = frappe.route_options && frappe.route_options.valider;
  if (valider) { frappe.route_options = null; wrapper.se.ouvrirValidation(valider); return; }
  // Bandeau du magasinier (BL, retours et sorties à vérifier) : même raison.
  const onglet = frappe.route_options && frappe.route_options.onglet;
  if (onglet && wrapper.se.$r.find(`.se-onglet[data-onglet="${onglet}"]`).length) { frappe.route_options = null; wrapper.se.montrer(onglet); return; }
  wrapper.se.rafraichir();
  if (wrapper.se.onglet !== "retours") wrapper.se.chargerSuivi(true);
};

const SE_API = "customization_app.stock_entrepots.";
const SE_INV = "customization_app.inventaire_magasin.";
const SE_PAGE = 80;
const se_esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
const se_q = (n) => (Math.round((+n || 0) * 1000) / 1000).toLocaleString("fr-FR", { maximumFractionDigits: 3 });
const se_q_stock = (n) => (Math.round((+n || 0) * 1e6) / 1e6).toLocaleString("fr-FR", { maximumFractionDigits: 6 });
const se_signe = (n) => (n > 0 ? "+" : "") + se_q(n);
const se_dt = (d) => (d ? `${d.slice(8, 10)}/${d.slice(5, 7)}` : "");
const se_court = (wh) => String(wh || "").replace(/ - [^-]+$/, "");
/** Verdict d'enquête d'une ligne en écart : 🤖 Explicable / Probable / Inexpliqué — explication (+ action). */
const se_verdict = (l) => l.verdict ? `<div class="se-note se-verdict ${l.verdict === "Explicable" ? "e" : l.verdict === "Probable" ? "p" : "i"}" style="margin-left:18px"><b>🤖 ${se_esc(l.verdict)}</b>${l.enquete ? ` — ${se_esc(l.enquete)}` : ""}</div>` : "";
/** Bloc « Enquête » d'une fiche terminée : conclusion, dossier (interventions, BL hors stock, brouillons, kits), bouton de (re)lancement. */
const se_enquete = (d, responsable) => {
  const q = d.enquete, f = d.fiche;
  if (f.statut !== "Terminée" || !f.nb_ecarts) return "";
  const bouton = responsable ? `<button type="button" class="btn btn-default btn-xs" data-enqueter="${se_esc(f.name)}">🔎 ${q ? "Relancer l’enquête" : "Enquêter"}</button>` : "";
  if (!q) return `<div class="se-note" style="margin-top:4px"><b>Enquête :</b> pas encore faite (lancée automatiquement à la clôture, ou à la demande). ${bouton}</div>`;
  const inter = (q.interventions || []).filter((t) => t.statut !== "Cancelled");
  const lig = (t) => `<li>${se_esc(t.date || "")} <b>${se_esc(t.type || "")}</b> ${se_esc(t.client || "")}${t.commande ? ` · ${se_lien("Sales Order", t.commande)}` : ""}${t.gps ? ` · ${se_esc(t.gps)}` : ""}${(t.articles || []).length ? ` · ${t.articles.map((a) => `${se_q(a.qty)} ${se_esc(a.item_code)}`).join(", ")}` : ""}</li>`;
  return `<div class="se-enquete"><div class="se-note" style="margin-top:4px"><b>Enquête${q.ia ? " (règles + IA)" : " (règles seules)"} :</b> ${se_esc(q.synthese || "")} · ${se_esc(q.le || "")}${q.par ? ` par ${se_esc(q.par)}` : ""} ${bouton}</div>
    ${q.conclusion ? `<div class="se-conclusion">🤖 ${se_esc(q.conclusion)}</div>` : ""}
    <details class="se-dossier"><summary>Dossier : période ${se_esc((q.periode || {}).depuis || "")} → ${se_esc((q.periode || {}).jusqu_a || "")} · ${inter.length} intervention(s) · ${(q.bls || []).length} BL · ${(q.mauvais_stock || []).length} ligne(s) sortie(s) d’un autre stock · ${(q.brouillons || []).length} brouillon(s) · ${(q.transferts || []).length} transfert(s) · ${(q.kits || []).length} kit(s) compensé(s)</summary>
      ${inter.length ? `<div class="t">Interventions de l’employé</div><ul>${inter.map(lig).join("")}</ul>` : ""}
      ${(q.mauvais_stock || []).length ? `<div class="t">Sorti d’un autre stock que le sien</div><ul>${q.mauvais_stock.map((m) => `<li>${se_lien("Delivery Note", m.bl)} ${se_esc(m.date || "")} ${se_esc(m.client || "")} : ${se_q(m.qty)} ${se_esc(m.item_code)} depuis <b>${se_esc(se_court(m.warehouse))}</b></li>`).join("")}</ul>` : ""}
      ${(q.brouillons || []).length ? `<div class="t">Brouillons jamais validés</div><ul>${q.brouillons.map((b) => `<li>${se_lien(b.type || "Delivery Note", b.name)} ${se_esc(b.date || "")}</li>`).join("")}</ul>` : ""}
      ${(q.kits || []).length ? `<div class="t">Balance des kits</div><ul>${q.kits.map((k) => `<li>${k.n > 0 ? "+" : ""}${k.n} ${se_esc(k.kit)} ⇄ ${Object.entries(k.composants).map(([c, n]) => `${n > 0 ? "+" : ""}${n} ${se_esc(c)}`).join(", ")}</li>`).join("")}</ul>` : ""}
      ${(q.transferts || []).length ? `<div class="t">Transferts</div><ul>${q.transferts.map((t) => `<li>${se_lien("Stock Entry", t.name)} ${se_esc(t.date || "")} : ${t.lignes.map((l) => `${l.qty > 0 ? "+" : ""}${se_q(l.qty)} ${se_esc(l.item_code)}`).join(", ")}</li>`).join("")}</ul>` : ""}
      ${(q.bls || []).length ? `<div class="t">BL de la période</div><ul>${q.bls.map((b) => `<li>${se_lien("Delivery Note", b.name)} ${se_esc(b.date || "")} ${se_esc(b.client || "")}${b.retour ? " (retour)" : ""} : ${b.lignes.map((l) => `${se_q(l.qty)} ${se_esc(l.item_code)}${l.warehouse && !b.retour ? ` <small>(${se_esc(se_court(l.warehouse))})</small>` : ""}`).join(", ")}</li>`).join("")}</ul>` : ""}
    </details></div>`;
};
const se_img = (url) => (url ? `<img class="se-img" src="${se_esc(url)}" loading="lazy">` : `<div class="se-img">📦</div>`);
const se_lien = (doctype, name, texte) => `<a class="se-lien" href="${frappe.utils.get_form_link(doctype, name)}">${se_esc(texte || name)}</a>`;
const se_argent = (v) => `${Math.round(+v || 0).toLocaleString("fr-FR")} DT`;
const SE_STATUTS = { Completed: "✅", Open: "🕒", Cancelled: "✖️" };
const se_hm = (dt) => (dt ? String(dt).slice(11, 16) : "");                 // « 2026-10-27 14:40:12 » → 14:40
const se_dthm = (dt) => (dt ? `${se_dt(dt)} ${se_hm(dt)}` : "");           // → 27/10 14:40
const SE_BL = "customization_app.sorties_magasin.";                            // onglet BL (sorties du Magasin)
const SE_RETOURS = "customization_app.retours_magasin.";
const se_montant = (n) => Number(n).toLocaleString("fr-FR", { minimumFractionDigits: 3, maximumFractionDigits: 3 }) + " DT";

class StockEntrepots {
  constructor(wrapper) {
    this.$r = $(wrapper).find(".se-page");
    this.onglet = "solde";
    this.negatifs = false;
    this.jamaisComptes = false;
    this.reappro = false;
    this.tri = "nom";           // vue Solde : nom | zone | qte | valeur | mvt
    this.triDesc = false;       // 2e clic sur la même puce : sens inversé
    this.selSolde = new Set();
    this.periode = "30j";
    this.sensMvt = "sorties";   // sous-onglet Entrées / Sorties (≠ sens(), le De → Vers du transfert)
    this.modeMvt = "article";   // Entrées / Sorties : « article » (totaux par article) ou « piece » (par document)
    this.panier = [];
    this.jetons = {};
    this.init();
  }

  async init() {
    this.ctx = (await frappe.call(SE_API + "get_context")).message;
    const r = this.$r, ctx = this.ctx;
    this.entrepot = ctx.defaut || "";
    // Ouverture directe sur un entrepôt (panneau d'administration des sous-traitants : route_options.entrepot).
    const voulu_wh = frappe.route_options && frappe.route_options.entrepot;
    if (voulu_wh && !frappe.route_options.pilotage) { delete frappe.route_options.entrepot; if ((ctx.entrepots || []).some((x) => x.name === voulu_wh)) this.entrepot = voulu_wh; }
    if (!ctx.responsable) r.find('[data-onglet="transfert"], [data-onglet="zero"]').remove();
    if (ctx.retours) this.initRetours();
    else r.find('[data-onglet="retours"], #se-retours').remove();
    if (!ctx.verification) r.find('[data-onglet="verif"]').remove();
    // Sous-traitant : son stock et rien d'autre — pas d'onglet BL (sorties du Magasin), pas de « Tous ».
    if (ctx.sous_traitant) r.find('[data-onglet="bl"]').remove();
    if (ctx.comptage_mensuel) {
      r.find("#se-inv-bouton").after('<a class="se-inv-bouton" href="/app/comptage-mensuel">Comptage du stock</a>');
    }
    if (!ctx.inventaire) r.find("#se-inv-bouton").remove();
    else r.find("#se-inv-bouton").on("click", () => this.montrer("inventaire"));
    r.find("#se-s-reappro").on("click", (e) => { this.reappro = !this.reappro; $(e.currentTarget).toggleClass("on", this.reappro); this.chargerSolde(); });
    r.find("#se-s-aucun").on("click", () => { this.selSolde.clear(); this.peindreSolde(); });
    r.find("#se-s-tout").on("click", () => { (this.solde ? this.triees() : []).forEach((a) => this.selSolde.add(a.item_code)); this.peindreSolde(); });
    r.find("#se-s-transferer").on("click", () => this.transfererSelection());
    r.find("#se-s-vers-cible").on("click", () => this.ajouterSelectionAuCible());
    r.find("#se-s-cible").on("click", () => this.ouvrirCible());
    r.find(".se-onglet").on("click", (e) => this.montrer($(e.currentTarget).attr("data-onglet")));
    r.find("#se-guide").on("click", () => this.ouvrirGuide());
    this.peindreEntrepots();

    let t1 = null, t2 = null;
    r.find("#se-s-recherche").on("input", () => { clearTimeout(t1); t1 = setTimeout(() => this.chargerSolde(), 300); });
    r.find("#se-s-negatifs").on("click", (e) => { this.negatifs = !this.negatifs; $(e.currentTarget).toggleClass("on", this.negatifs); this.chargerSolde(); });
    r.find("#se-s-jamais-comptes").on("click", (e) => {
      this.jamaisComptes = !this.jamaisComptes;
      $(e.currentTarget).toggleClass("on", this.jamaisComptes).attr("aria-pressed", String(this.jamaisComptes));
      this.chargerSolde();
    });
    r.find("#se-s-tris [data-tri]").on("click", (e) => {
      const t = $(e.currentTarget).attr("data-tri");
      // Même puce : on inverse le sens. Autre puce : sens naturel (nom A→Z, zone dans l’ordre, quantité /
      // valeur du plus grand au plus petit, dernier mouvement du plus récent au plus ancien).
      if (t === this.tri) this.triDesc = !this.triDesc; else { this.tri = t; this.triDesc = false; }
      this.nSolde = SE_PAGE;
      if (this.solde) this.peindreSolde();
    });
    r.find("#se-o-recherche").on("input", () => { clearTimeout(t2); t2 = setTimeout(() => this.chargerSorties(), 300); });
    r.find("#se-periodes .se-chip").on("click", (e) => {
      this.periode = $(e.currentTarget).attr("data-periode");
      r.find("#se-periodes .se-chip").each((_, el) => $(el).toggleClass("on", $(el).attr("data-periode") === this.periode));
      r.find("#se-dates").css("display", this.periode === "dates" ? "flex" : "none");
      if (this.periode === "dates" && !r.find("#se-debut").val()) {
        r.find("#se-debut").val(frappe.datetime.month_start());
        r.find("#se-fin").val(frappe.datetime.get_today());
      }
      this.chargerSorties();
    });
    r.find("#se-debut, #se-fin").on("change", () => this.chargerSorties());
    r.find("#se-sens .se-sous").on("click", (e) => {
      this.sensMvt = $(e.currentTarget).attr("data-sens");
      r.find("#se-sens .se-sous").each((_, el) => $(el).toggleClass("on", $(el).attr("data-sens") === this.sensMvt));
      this.chargerSorties();
    });
    r.find("#se-mode .se-sous").on("click", (e) => {
      this.modeMvt = $(e.currentTarget).attr("data-mode");
      r.find("#se-mode .se-sous").each((_, el) => $(el).toggleClass("on", $(el).attr("data-mode") === this.modeMvt));
      this.chargerSorties();
    });
    if (ctx.responsable) this.initTransfert();
    r.find("#se-s-attente").on("click", "[data-valider]", (e) => this.ouvrirValidation($(e.currentTarget).attr("data-valider")));
    r.find("#se-s-attente").on("click", "[data-verif]", (e) => { this.comptage = $(e.currentTarget).attr("data-verif"); this.montrer("verif"); });
    r.find("#se-s-attente").on("click", "[data-vc]", (e) => { this.conteneur = $(e.currentTarget).attr("data-vc"); this.montrer("verif"); });
    frappe.realtime.on("se_transferts_a_valider", () => { this.chargerAttente(); if (this.onglet === "transfert") this.chargerHistorique(); });
    frappe.realtime.on("sm_bl_magasin", () => { if (this.onglet === "bl") this.chargerBL(); else this.majBadgeBL(); });
    // Analyse de famille terminée en tâche de fond : message clair avec le lien, et la liste de l'inventaire rafraîchie.
    frappe.realtime.on("analyse_famille_terminee", (m) => {
      const ok = m.statut === "Terminée";
      frappe.msgprint({ title: ok ? "🤖 Analyse terminée" : "⚠️ Analyse en échec", indicator: ok ? "green" : "red",
        message: `${se_esc(m.sujet || "")}<br><br><button type="button" class="btn btn-primary btn-sm se-voir-analyse" data-name="${se_esc(m.name)}">${ok ? "📊 Voir l’analyse" : "Voir le détail"}</button>` });
      if (m.inventaire && this.feuilleInv === m.inventaire) this.peindreAnalyses(m.inventaire);
    });
    $(document).off("click.seAnalyse").on("click.seAnalyse", ".se-voir-analyse", (ev) => { const n = $(ev.currentTarget).attr("data-name"); $(ev.currentTarget).closest(".modal").modal("hide"); this.voirAnalyse(n); });
    this.pret = true;
    // Ouverture directe sur un onglet (bandeau du magasinier : frappe.route_options = { onglet: "bl" }).
    if (!this.appliquerRouteInventaire() && !this.appliquerRoutePilotage()) {
      const onglet = frappe.route_options && frappe.route_options.onglet;
      if (onglet) frappe.route_options = null;
      const autorise = r.find(".se-onglet").toArray().some((el) => el.getAttribute("data-onglet") === onglet);
      this.montrer(onglet && autorise ? onglet : "solde");
    }
    await this.chargerAttente();
    this.majBadgeBL();
    if (this.onglet !== "retours") this.chargerSuivi(true);
    const voulu = frappe.route_options && frappe.route_options.valider;
    if (voulu) { frappe.route_options = null; this.ouvrirValidation(voulu); }
    // Ouverture directe sur une vérification (Ma journée : la tâche du calendrier ne se clôture pas à la main).
    const verif = frappe.route_options && frappe.route_options.verif;
    if (verif) { frappe.route_options = null; this.comptage = verif; this.montrer("verif"); }
    const vc = frappe.route_options && frappe.route_options.verif_conteneur;
    if (vc && this.ctx.verification) { frappe.route_options = null; this.conteneur = vc; this.montrer("verif"); }
  }

  /** Depuis Pilotage stock & achats, à l'ouverture comme au retour sur une page déjà chargée.
   * Les options orientent seulement la lecture ; les opérations gardent leurs validations existantes. */
  appliquerRoutePilotage() {
    const options = frappe.route_options;
    if (!options || !options.pilotage) return false;
    frappe.route_options = null;
    const ctx = this.ctx, r = this.$r;
    const entrepots = ctx.entrepots || [];
    const entrepot = typeof options.entrepot === "string" ? options.entrepot : "";
    this.entrepot = entrepots.some((w) => w.name === entrepot) ? entrepot
      : (!entrepot && !ctx.sous_traitant && entrepots.length > 1 ? "" : ctx.defaut || "");
    this.negatifs = this.jamaisComptes = this.reappro = false;
    this.selSolde.clear();
    r.find("#se-s-negatifs, #se-s-reappro").removeClass("on");
    r.find("#se-s-jamais-comptes").removeClass("on").attr("aria-pressed", "false");
    r.find("#se-s-recherche").val(typeof options.item_code === "string" ? options.item_code : "");
    r.find("#se-o-recherche, #se-t-recherche").val("");
    this.jetons.recherche = (this.jetons.recherche || 0) + 1;
    this.trouves = [];
    if (ctx.responsable) this.peindreTrouves();
    this.peindreEntrepots();
    let onglet = ["solde", "bl", "transfert"].includes(options.onglet) ? options.onglet : "solde";
    if ((onglet === "transfert" && !ctx.responsable) || (onglet === "bl" && ctx.sous_traitant)) onglet = "solde";
    // Ne crée ni panier ni mouvement : le responsable choisit le trajet et les quantités dans Transfert.
    this.montrer(onglet);
    return true;
  }

  // ── Guide d'utilisation (lisible sur téléphone, selon le rôle) ─────────────
  ouvrirGuide() {
    const resp = !!this.ctx.responsable, mien = this.ctx.mien ? se_esc(this.libelle(this.ctx.mien)) : null;
    const d = new frappe.ui.Dialog({ title: "❓ Stock par entrepôt — guide", size: "large", fields: [{ fieldtype: "HTML", fieldname: "zone" }] });
    d.fields_dict.zone.$wrapper.html(`<div class="se-guide">
      <p class="se-note">Le <b>Magasin</b> est la référence ; chaque employé a le stock de son véhicule${mien ? ` (le vôtre : <b>${mien}</b>, affiché en premier)` : ""}. Un transfert qui touche un véhicule (avec le Magasin ou les Articles défectueux) est en <b>double validation</b> : l’employé du véhicule et un responsable magasin doivent être d’accord sur les quantités.</p>
      <div class="et"><div class="t">📦 Solde — ce qu’il y a dans un stock</div><ul>
        <li>Tri : <b>Nom</b> (A→Z), <b>📍 Zone</b> (groupé par emplacement, dans l’ordre des zones du Magasin puis du Hall, « Non rangé » à la fin), <b>Quantité</b> (du plus grand au plus petit), <b>Valeur</b> (responsable), <b>Dernier mouvement</b> (le plus récent d’abord ; sans mouvement en dernier). Un second clic sur la même puce inverse le sens (↑ / ↓).</li>
        <li>Choisissez un stock (pastilles) ou « Tous » ; cherchez un article ; « ⚠️ Négatifs » montre les quantités en dessous de zéro.</li>
        <li>« 📋 Jamais comptés » garde les articles sans comptage dans un inventaire clôturé pour ce dépôt. Il se combine avec la recherche et « Négatifs ». Dans « Tous », seuls les dépôts jamais comptés sont inclus.</li>
        <li>Toucher un article ouvre ses entrées / sorties.</li>
        ${resp ? `<li>Cochez des articles (Maj + clic = plage) → « 🔁 Transférer depuis le Magasin » vers un véhicule, ou « 🎯 Dans le stock cible ».</li>
        <li>« 🎯 Stock cible » : ce que le véhicule doit contenir ; « 🔻 À réappro. » liste ce qui manque ; « Réassort » prépare le transfert en un geste.</li>` : ""}
        <li>Un bandeau en haut vous signale ce qui attend votre geste : un transfert à valider, une vérification à valider ou à accepter.</li></ul></div>
      <div class="et"><div class="t">↕️ Entrées / Sorties — ce qui est arrivé, ce qui est parti</div><ul>
        <li>Par période (7 j, 30 j, mois, dates), deux sous-onglets : 📥 Entrées et 📤 Sorties.</li>
        <li>Deux façons de lire : <b>📦 Par article</b> (le total de chaque article, toucher pour voir ses mouvements) ou <b>📄 Par document</b> (chaque BL, facture, réception, transfert… avec ses articles en dessous).</li>
        <li>📤 Chaque sortie dit sa pièce (BL, facture, transfert), la commande et les tâches de cette commande.</li>
        <li>📥 Chaque entrée dit son origine : transfert depuis quel stock (demandé et validé par qui), achat (fournisseur, n° de facture), BL retour d’un client (commande et tâches), rapprochement d’une vérification.</li>
        <li>🔎 La recherche trouve l’article, mais aussi le fournisseur, le client, le n° de commande (achat ou client), de réception, de BL, de facture ou de transfert, et le stock d’origine d’un transfert. Plusieurs mots se combinent : « MH2C réduction ».</li></ul></div>
      ${resp ? `<div class="et"><div class="t">🔁 Transfert — d’un stock à un autre</div><ul>
        <li>Choisissez De / Vers (⇄ inverse). Cherchez un article, indiquez la quantité, touchez ＋ : il entre dans le panier. Corrigez les quantités, puis « Valider le transfert ».</li>
        <li><b>Plusieurs départs vers la même arrivée</b> (Magasin et Hall vers un véhicule, par exemple) : ajoutez les articles du premier départ, changez « De », ajoutez les autres. Le panier range les articles par départ ; « Valider le transfert » crée un transfert par départ, en un seul geste. Chacun se valide et s’annule séparément.</li>
        <li>« 🎯 Compléter selon le stock cible » remplit le panier avec ce qui manque au véhicule (sa cible, sinon le modèle générique des réglages).</li>
        <li><b>Trajets</b> : seuls ceux du réglage sont permis (Hall ↔ Magasin seulement, jamais un véhicule vers le Hall…). Sous De / Vers, la page dit si le trajet est immédiat, en double validation ou interdit.</li>
        <li><b>Double validation</b> (Magasin ↔ véhicule, véhicule ↔ Articles défectueux) : le stock ne bouge pas tant que l’employé du véhicule et un responsable magasin ne sont pas d’accord. Chacun, à son tour, accepte les quantités de l’autre (→ transfert validé) ou les corrige (→ la demande repart chez l’autre), jusqu’à l’accord. Pour votre propre véhicule, c’est un autre responsable qui valide.</li>
        <li>« Derniers transferts » : ⏳ au tour de qui (rouge après 24 h), « 🔍 Vérifier et valider » quand c’est à vous, « 🔍 Détail », « Annuler ».</li>
        <li><b>Employé parti ou absent</b> : « 👤 Valider à la place de … » — un responsable magasin répond pour lui. Le responsable principal du magasin et les administrateurs le font aussi sur leur propre demande ; les autres responsables seulement sur la demande d’un autre. C’est écrit sur le transfert. Même règle pour un comptage : onglet Vérif., « Voir et accepter à sa place ».</li></ul></div>
      <div class="et"><div class="t">0️⃣ À zéro — remettre un véhicule à zéro</div><ul>
        <li>Les quantités négatives sont apportées depuis le Magasin, les positives y retournent : l’écart ne reste que sur le Magasin. Aperçu avant validation, articles cochés seulement.</li></ul></div>` : `<div class="et"><div class="t">🔁 Transfert — à valider</div><ul>
        <li>Quand un transfert touche votre véhicule (chargement depuis le Magasin, retour au Magasin, articles défectueux), un bandeau « Transfert à valider » apparaît (aussi dans Ma journée).</li>
        <li>Vérifiez chaque quantité : d’accord → « Valider », le stock bouge ; pas d’accord → corrigez (0 = article retiré) et renvoyez : le responsable magasin accepte ou corrige à son tour, jusqu’à ce que vous soyez d’accord tous les deux.</li></ul></div>`}
      <div class="et"><div class="t">✅ Vérif. — compter son stock, chaque semaine</div><ul>
        <li>Le jour fixé, une fiche de comptage et deux tâches sont créées (l’employé et le responsable). « Commencer le comptage » photographie le stock système ; saisissez le compté, « 💾 Enregistrer » pour reprendre plus tard.</li>
        <li>« ✅ Terminer le comptage » = votre validation → <b>à valider</b> par un responsable magasin (autre que vous).</li>
        <li>Le responsable vérifie, corrige éventuellement, valide → <b>à accepter</b> par l’employé : d’accord → « ✅ Accepter », un <b>rapprochement de stock</b> aligne le véhicule ; pas d’accord → corrigez la quantité, la fiche repart chez le responsable, qui a le dernier mot.</li>
        <li>Un article qui a bougé entre le comptage et la validation perd son comptage : à recompter (ligne marquée).</li></ul></div>
      ${this.ctx.inventaire ? `<div class="et"><div class="t">📋 Inventaire du Magasin — compter tout le Magasin par emplacement</div><ul>
        <li>Bouton « 📋 Inventaire du Magasin » (Solde). Tous les articles suivis en stock au Magasin, photo et description, <b>une case par emplacement</b> (zones de l’article dans l’espace Magasin — pas le Hall ; « Non rangé » sans zone) : la somme des cases = compté, comparé au système. « ＋ » ajoute un emplacement où l’article a été trouvé : aussitôt ajouté à la fiche article (✕ pour le retirer).</li>
        <li><b>Onglet BL</b> : les BL contenant des articles du Magasin attendent l’approbation du <b>magasinier principal</b> (rôle « Magasinier principal » : lui seul approuve ou rejette ; bandeau rouge sur toutes ses pages tant qu’un BL attend). En son absence, « Sortie exceptionnelle » : l’employé valide lui-même, le stock sort, et la sortie est tracée pour vérification (Conforme / Écart) à son retour.</li>
        <li><b>Inventaire partiel</b> : à l’ouverture, cochez des zones ; seuls leurs articles sont sur la feuille (un article rangé à deux endroits garde toutes ses cases). Plusieurs inventaires partiels peuvent être ouverts en parallèle s’ils ne se recoupent pas ; un inventaire complet exclut les autres. La liste montre, zone par zone, la date du dernier inventaire clôturé.</li>
        <li>Puce « Négatifs » : seuls les articles dont le système est sous zéro (chiffre en rouge). « 📍 Par zone » : les articles groupés par emplacement dans l’ordre des zones, « Non rangé » en dernier — pour faire le tour du magasin rayon par rayon.</li>
        <li>Enregistrement automatique ligne par ligne : plusieurs personnes peuvent compter en même temps, et reprendre plus tard. Filtres : zone, à compter / comptés / écarts.</li>
        <li>« ✅ Clôturer » : aperçu, puis <b>une écriture de stock</b> (Stock Reconciliation) sur le Magasin pour les articles comptés en écart ; un article qui a bougé depuis son comptage reçoit son écart sur le stock du moment. Les non comptés ne bougent pas.</li></ul></div>` : ""}
      <p class="se-note"><b>Erreurs courantes</b> : transfert envoyé par erreur → « Annuler la demande » tant qu’il n’est pas validé · comptage terminé trop tôt → le responsable « Renvoie au comptage » · réglages (Magasin, trajets permis, seuils, cibles, jours de vérification) : <a href="/app/config-stock-entrepot">Config Stock Entrepot</a>.</p>
    </div>`);
    d.show();
  }

  // ── Transferts en double validation (un trajet qui touche un véhicule : l'employé ↔ le Magasin) ──
  /** Les demandes où c'est à MOI de répondre : en bandeau (Solde) et en badge de l'onglet Transfert. */
  async chargerAttente() {
    const liste = (await frappe.call({ method: SE_API + "transferts_a_valider" })).message || [];
    this.attente = liste;
    const verifs = this.ctx.verification ? ((await frappe.call({ method: SE_API + "verifications_a_traiter" })).message || []) : [];
    const conts = this.ctx.verification ? await this.conteneursATraiter() : [];
    this.$r.find("#se-v-badge").toggle(!!(verifs.length + conts.length)).text(verifs.length + conts.length);
    const miens = liste.filter((t) => t.a_moi);
    this.$r.find("#se-s-attente").html(conts.map((c) => this.bandeauConteneur(c)).join("") + verifs.map((v) => `<div class="se-bandeau">
        <div class="t">🧾 Vérification ${se_esc(v.libelle)} — ${v.geste === "valider" ? "à valider" : v.geste === "accepter_pour" ? "employé parti : à accepter ou annuler" : v.geste === "recompter" ? "à recompter" : "à accepter"}</div>
        <div class="d">${se_esc(v.texte)}</div>
        <button type="button" class="btn btn-primary btn-sm" data-verif="${se_esc(v.name)}">${v.geste === "valider" ? "🔍 Vérifier et valider" : v.geste === "accepter_pour" ? "🔍 Voir, accepter à sa place ou annuler" : v.geste === "recompter" ? "🔁 Recompter" : "🔍 Voir et accepter"}</button>
      </div>`).join("") + miens.map((t) => `<div class="se-bandeau">
        <div class="t">🔁 Transfert ${se_esc(t.name)} à valider — ${se_esc(this.libelle(t.de))} → ${se_esc(this.libelle(t.vers))}</div>
        <div class="d">${t.lignes.length} article(s) · ${se_esc(this.dernierTour(t))} · ${se_esc(t.quand)}${t.remarque ? ` · ${se_esc(t.remarque)}` : ""}</div>
        <button type="button" class="btn btn-primary btn-sm" data-valider="${se_esc(t.name)}">🔍 Vérifier les quantités et valider</button>
      </div>`).join(""));
    this.$r.find("#se-t-badge").toggle(!!miens.length).text(miens.length);
  }

  /** « demandé par Hedi » ou « Akram a changé 2 quantité(s) ». */
  dernierTour(t) {
    const h = (t.tours || [])[(t.tours || []).length - 1];
    if (!h) return `demandé par ${t.par}`;
    return h.changes == null ? `demandé par ${h.nom}` : `${h.nom} a changé ${h.changes} quantité(s)`;
  }

  /** Feuille de détail d'un transfert : photo, code, nom, quantité ; état de validation. */
  ouvrirDetail(t) {
    const lignes = (t.lignes || []).map((l) => `<div class="se-z-ligne">${se_img(l.image)}
        <div style="flex:1;min-width:0"><div class="se-nom">${se_esc(l.item_name || l.item_code)}</div><div class="se-code">${se_esc(l.item_code)}</div></div>
        <div class="mvt">${se_q(l.qte)}<small>${se_esc(l.uom || "")}</small></div></div>`).join("");
    const d = new frappe.ui.Dialog({ title: `🔁 ${t.name}`, size: "large", fields: [{ fieldtype: "HTML", fieldname: "corps" }] });
    d.fields_dict.corps.$wrapper.html(`<div class="se-note">${se_esc(this.libelle(t.de))} → <b>${se_esc(this.libelle(t.vers))}</b> · ${se_esc(t.par)} · ${se_esc(t.quand || `${se_dt(t.date)} ${t.heure || ""}`)}</div>
      ${this.etatTransfert(t)}${t.remarque ? `<div class="se-note">${se_esc(t.remarque)}</div>` : ""}
      ${t.attente ? `<div class="se-note">Quantités de la proposition en cours.</div>` : ""}
      <div style="margin-top:8px">${lignes}</div>
      <div class="se-note" style="margin-top:8px">${(t.lignes || []).length} article(s) · ${se_q((t.lignes || []).reduce((a, l) => a + l.qte, 0))} unité(s) · ${se_lien("Stock Entry", t.name, "ouvrir la fiche")}</div>`);
    d.show();
  }

  /** ⏳ au tour de qui / ✅ accord final, pour une carte ou une feuille de l'historique. */
  etatTransfert(t) {
    if (t.attente) {
      const vieux = t.attente.age_h > 24;
      return `<div class="se-attente ${vieux ? "vieux" : ""}">⏳ Au tour de ${se_esc(t.attente.attente_de)}${t.attente.propositions > 1 ? ` · ${t.attente.propositions} propositions` : ""}${vieux ? ` · depuis ${Math.round(t.attente.age_h / 24)} j` : ""}</div>`;
    }
    if (t.validation) {
      return `<div class="se-valide">✅ Accord final : ${se_esc(t.validation.par)} le ${se_esc(t.validation.le)}${t.validation.propositions > 1 ? ` · après ${t.validation.propositions} propositions` : ""}${t.validation.ecart ? `<div class="ecart">⚠️ ${se_esc(t.validation.ecart)}</div>` : ""}</div>`;
    }
    return t.docstatus === 2 ? `<span class="se-badge">annulé</span>` : "";
  }

  /** Double validation, à mon tour : mêmes quantités = accord (le stock bouge) ; une quantité changée = la
   *  demande repart chez l'autre côté, jusqu'à ce que l'un accepte les quantités de l'autre. */
  async ouvrirValidation(name, pourEmploye) {
    const liste = (await frappe.call({ method: SE_API + "transferts_a_valider" })).message || [];
    this.attente = liste;
    const t = liste.find((x) => x.name === name);
    if (!t) { frappe.show_alert({ message: `Le transfert ${se_esc(name)} n’est plus en attente.`, indicator: "orange" }, 5); this.chargerAttente(); return; }
    // À la place de l’employé (parti, absent) : un responsable magasin, sur une proposition qui n’est pas la sienne.
    const pour = !!pourEmploye && !t.a_moi;
    if (pour && !t.pour_employe) { frappe.msgprint({ title: `🔁 ${se_esc(t.name)}`, indicator: "orange", message: `Ces quantités sont les vôtres : le responsable principal du magasin, ou un <b>autre</b> responsable magasin, doit les valider à la place de <b>${se_esc(t.employe_nom)}</b>.` }); return; }
    if (!t.a_moi && !pour) { frappe.msgprint({ title: `🔁 ${se_esc(t.name)}`, indicator: "orange", message: `⏳ Au tour de <b>${se_esc(t.attente_de)}</b> : vous avez déjà donné vos quantités, ou ce transfert ne vous concerne pas.` }); return; }
    const autre = t.tour === "Employé" ? "un responsable magasin" : t.employe_nom;
    const dernier = t.tours[t.tours.length - 1];
    const aSaPlace = pour ? `<div class="se-attente" style="margin-bottom:8px">👤 Vous répondez <b>à la place de ${se_esc(t.employe_nom)}</b> : ce sera écrit sur le transfert, et il en sera prévenu.</div>` : "";
    const lire = () => t.lignes.map((l) => ({ item_code: l.item_code,
      qte: Math.max(0, +String(d.$wrapper.find(`input[data-recu="${CSS.escape(l.item_code)}"]`).val()).replace(",", ".") || 0) }));
    const nChanges = () => lire().filter((l, i) => l.qte !== t.lignes[i].qte).length;
    const d = new frappe.ui.Dialog({ title: pour ? `🔁 ${t.name} — à valider à la place de ${t.employe_nom}` : `🔁 ${t.name} — à valider`, size: "large", fields: [{ fieldtype: "HTML", fieldname: "corps" }],
      primary_action_label: "✅ D’accord : valider", primary_action: () => {
        const lignes = lire(), n = nChanges();
        const go = async () => {
          d.hide();
          const res = (await frappe.call({ method: SE_API + "valider_transfert", args: { name: t.name, lignes, pour_employe: pour ? 1 : 0 }, freeze: true, freeze_message: "Validation…" })).message;
          if (res.statut === "renvoye") frappe.show_alert({ message: `↩️ ${se_esc(t.name)} renvoyé à ${se_esc(res.attente_de)} avec vos quantités (${res.changes.length} changement(s)) — le stock ne bouge pas encore`, indicator: "orange" }, 8);
          else if (res.statut === "supprime") frappe.show_alert({ message: `Transfert ${se_esc(t.name)} abandonné : toutes les quantités à 0`, indicator: "orange" }, 6);
          else frappe.show_alert({ message: `✅ Accord : ${se_esc(t.name)} validé, ${res.lignes} article(s) transféré(s)${res.ecarts.length ? ` · ${res.ecarts.length} écart(s) avec la demande` : ""}`,
            indicator: res.ecarts.length ? "yellow" : "green" }, 7);
          this.chargerAttente(); this.rafraichir();
        };
        if (n) frappe.confirm(`<b>${n}</b> quantité(s) changée(s) : la demande repart chez <b>${se_esc(autre)}</b>, qui acceptera vos quantités ou les changera à son tour. Le stock ne bouge pas encore. Renvoyer ?`, go);
        else go();
      } });
    const tours = t.tours.length > 1 ? `<ul class="se-tours">${t.tours.map((h) => `<li>${se_esc(h.nom)} (${h.cote === "Employé" ? "employé" : "magasin"}) · ${se_dt((h.le || "").slice(0, 10))} ${se_esc((h.le || "").slice(11, 16))} : ${h.changes == null ? "demande" : `${h.changes} quantité(s) changée(s)`}</li>`).join("")}</ul>` : "";
    d.fields_dict.corps.$wrapper.html(`<div class="se-note">${se_esc(this.libelle(t.de))} → <b>${se_esc(this.libelle(t.vers))}</b> · demandé par ${se_esc(t.par)} · ${se_esc(t.quand)}${t.remarque ? ` · ${se_esc(t.remarque)}` : ""}</div>
      ${aSaPlace}${tours}
      <div class="se-note">Vérifiez chaque quantité. <b>D’accord</b> → validez : le stock bouge. <b>Pas d’accord</b> → corrigez (0 = article retiré) : la demande repart chez ${se_esc(autre)}, jusqu’à ce que vous soyez d’accord tous les deux.</div>
      <div style="margin-top:8px">${t.lignes.map((l) => {
        const change = l.qte_precedente != null && l.qte !== l.qte_precedente;
        return `<div class="se-cb-ligne ${change ? "change" : ""}">${se_img(l.image)}
        <div class="txt"><div class="se-nom" style="font-size:13.5px">${se_esc(l.item_name || l.item_code)}</div><div class="se-code">${se_esc(l.item_code)} · demandé <b>${se_q(l.qte_initiale)}</b> ${se_esc(l.uom || "")}</div>
          ${change ? `<div class="prev">${se_esc(dernier.nom)} : ${se_q(l.qte)} (avant : ${se_q(l.qte_precedente)})</div>` : ""}</div>
        <input type="number" inputmode="decimal" min="0" step="any" class="form-control c" data-recu="${se_esc(l.item_code)}" value="${se_esc(l.qte)}"></div>`;
      }).join("")}</div>`);
    d.$wrapper.on("input", "input[data-recu]", () => {
      const n = nChanges();
      d.get_primary_btn().text(n ? `↩️ Renvoyer avec mes quantités (${n})` : "✅ D’accord : valider");
    });
    d.show();
  }

  /** Transfert : complète le panier avec ce qui manque au stock cible de la destination (articles ciblés seulement). */
  async reassortCible() {
    const [source, cible] = this.sens();
    // Sans cible propre au véhicule, le modèle générique du réglage sert de cible.
    const d = (await frappe.call({ method: SE_API + "get_stock_cible", args: { entrepot: cible, avec_modele: 1 } })).message;
    if (!(d.lignes || []).length) {
      frappe.msgprint({ title: "Pas de stock cible", indicator: "orange", message: `Ni stock cible pour <b>${se_esc(this.libelle(cible))}</b>, ni modèle générique.<br>Remplissez le <b>stock cible générique</b> dans <a href="/app/config-stock-entrepot">les réglages</a>, ou définissez celui de ce stock depuis l’onglet <b>Solde</b> → <b>🎯 Stock cible</b>.` });
      return;
    }
    const base = d.modele ? "modèle générique (ce stock n’a pas de cible propre)" : "stock cible";
    const manque = (d.lignes || []).filter((l) => l.manque > 0);
    if (!manque.length) { frappe.show_alert({ message: `Rien à compléter : ${se_esc(this.libelle(cible))} est au niveau du ${base}.`, indicator: "green" }, 5); return; }
    let ajoutes = 0;
    manque.forEach((l) => {
      if (this.panier.some((x) => x.item_code === l.item_code)) return;
      this.panier.push({ item_code: l.item_code, item_name: l.item_name, image: l.image, uom: l.uom, qte: l.manque, qte_source: l.qte_source, qte_cible: l.qte, source });
      ajoutes += 1;
    });
    await this.majQuantitesPanier();
    this.peindreTrouves();
    frappe.show_alert({ message: `🎯 ${ajoutes} article(s) ajouté(s) selon le ${base} de ${se_esc(this.libelle(cible))}${manque.length - ajoutes ? ` (${manque.length - ajoutes} déjà dans le panier)` : ""} — vérifiez puis validez`, indicator: "blue" }, 6);
  }

  majBoutonReassort() {
    const [, cible] = this.sens();
    const w = this.ctx.entrepots.find((x) => x.name === cible);
    // Visible pour tout stock d'employé, cible définie ou non : sans cible, le bouton dit où la définir.
    this.$r.find("#se-t-reassort").toggle(!!(w && !w.magasin)).toggleClass("on", (this.ctx.cibles || []).includes(cible));
  }

  appliquerRouteInventaire() {
    const nom = frappe.route_options?.inventaire;
    if (!nom) return false;
    delete frappe.route_options.inventaire;
    this.feuilleInv = nom;
    this.montrer("inventaire");
    return true;
  }

  montrer(onglet) {
    this.onglet = onglet;
    if (onglet !== "verif") { this.comptage = null; this.conteneur = null; }
    if (onglet !== "inventaire") this.feuilleInv = null;
    const r = this.$r;
    r.find(".se-onglet").each((_, el) => $(el).toggleClass("on", $(el).attr("data-onglet") === onglet));
    r.find(".se-vue").each((_, el) => $(el).toggle($(el).attr("data-vue") === onglet));
    r.find("#se-entrepots").toggle(onglet === "solde" || onglet === "sorties");
    this.rafraichir();
  }

  rafraichir() {
    ({ solde: () => this.chargerSolde(), sorties: () => this.chargerSorties(),
       transfert: () => { this.chargerHistorique(); this.majQuantitesPanier(); this.majRegle(); },
       zero: () => (this.zeroEntrepot ? this.ouvrirZero(this.zeroEntrepot) : this.chargerZero()),
       verif: () => (this.conteneur ? this.ouvrirConteneur(this.conteneur) : this.comptage ? this.ouvrirComptage(this.comptage) : this.chargerVerif()),
       bl: () => this.chargerBL(),
       retours: () => this.ouvrirRetours(),
       inventaire: () => (this.feuilleInv ? this.ouvrirInventaire(this.feuilleInv) : this.chargerInventaire()) })[this.onglet]();
    this.majBarreSolde();
  }

  /** Appel serveur dont seule la DERNIÈRE réponse compte (frappe rapide au clavier, changement d'onglet). */
  async appel(cle, method, args) {
    const jeton = (this.jetons[cle] = (this.jetons[cle] || 0) + 1);
    const r = await frappe.call({ method: SE_API + method, args });
    return jeton === this.jetons[cle] ? r.message : undefined;
  }

  // ── Choix de l'entrepôt (Solde et Sorties) ───────────────────────────────
  peindreEntrepots() {
    const ctx = this.ctx;
    const rang = (w) => (w.name === ctx.mien ? 0 : w.magasin ? 1 : 2);
    const liste = ctx.entrepots.slice().sort((a, b) => rang(a) - rang(b));
    this.$r.find("#se-entrepots").html(liste.map((w) => `<span class="se-chip ${w.name === this.entrepot ? "on" : ""}" data-wh="${se_esc(w.name)}">`
        + `${w.name === ctx.mien ? "👤 " : w.magasin ? "🏬 " : ""}${se_esc(w.libelle)}</span>`).join("")
      + (liste.length > 1 ? `<span class="se-chip ${this.entrepot ? "" : "on"}" data-wh="">Tous</span>` : ""));
    this.$r.find("#se-entrepots .se-chip").on("click", (e) => {
      this.entrepot = $(e.currentTarget).attr("data-wh");
      this.peindreEntrepots();
      this.rafraichir();
    });
  }

  libelle(wh) {
    const w = this.ctx.entrepots.find((x) => x.name === wh);
    return w ? w.libelle : se_court(wh);
  }

  // ── Solde ──────────────────────────────────────────────────────────────
  async chargerSolde() {
    const r = this.$r;
    const seuil = this.entrepot && this.ctx.seuils[this.entrepot];
    const cibleOk = !!(this.ctx.responsable && this.entrepot && this.entrepot !== this.ctx.magasin);
    r.find("#se-s-reappro").toggle(!!((seuil || (this.ctx.cibles || []).includes(this.entrepot)) && this.ctx.responsable));
    r.find("#se-s-cible").toggle(cibleOk).toggleClass("on", (this.ctx.cibles || []).includes(this.entrepot));
    r.find("#se-s-cible-vue").hide(); r.find("#se-s-solde").show();
    if (!seuil) this.reappro = false;
    r.find("#se-s-reappro").toggleClass("on", this.reappro);
    const res = await this.appel("solde", "get_solde", { entrepot: this.entrepot || null,
      recherche: r.find("#se-s-recherche").val() || null, negatifs: this.negatifs ? 1 : 0,
      a_reappro: this.reappro ? 1 : 0, jamais_comptes: this.jamaisComptes ? 1 : 0 });
    if (!res) return;
    this.solde = res;
    this.nSolde = SE_PAGE;
    this.selSolde.clear();
    this.peindreSolde();
  }

  /** Les articles du solde dans l’ordre de la puce de tri (copie : la réponse du serveur reste par nom). */
  triees() {
    const res = this.solde, t = this.tri, desc = this.triDesc;
    const nom = (a) => (a.item_name || a.item_code).toLocaleLowerCase("fr");
    const cmpNom = (a, b) => nom(a).localeCompare(nom(b), "fr");
    const cles = {
      nom: cmpNom,
      zone: (a, b) => (a.zone_rang - b.zone_rang) || cmpNom(a, b),
      qte: (a, b) => (b.qte - a.qte) || cmpNom(a, b),
      valeur: (a, b) => ((b.valeur || 0) - (a.valeur || 0)) || cmpNom(a, b),
      // Sans mouvement = le plus ancien : en bas de « récent d’abord », en haut du sens inverse.
      mvt: (a, b) => ((b.dernier_mvt || "") < (a.dernier_mvt || "") ? -1 : (b.dernier_mvt || "") > (a.dernier_mvt || "") ? 1 : 0) || cmpNom(a, b),
    };
    const cmp = cles[t] || cmpNom;
    return res.articles.slice().sort(desc ? (a, b) => cmp(b, a) : cmp);
  }

  peindreTris() {
    const r = this.$r, res = this.solde;
    r.find("#se-s-tris [data-tri]").each((_, el) => {
      const $el = $(el), t = $el.attr("data-tri"), on = t === this.tri;
      $el.toggleClass("on", on).find(".sens").text(on ? (this.triDesc ? " ↑" : " ↓") : "");
    });
    r.find('#se-s-tris [data-tri="valeur"]').toggle(!!(res && res.valeur != null));
  }

  comptagesZones(a, tous) {
    const blocs = a.entrepots.filter((e) => e.comptage_zones).map((e) => {
      const c = e.comptage_zones, premiere = c.zones[0];
      const date = c.compte_le ? `${se_dt(c.compte_le)}/${c.compte_le.slice(0, 4)} ${se_hm(c.compte_le)}` : "date inconnue";
      return `<div class="se-z-comptage" title="${se_esc(c.inventaire)}">
        <div class="se-code">Répartition calculée${tous ? ` · ${se_esc(e.libelle)}` : ""} · base comptée le ${se_esc(date)}</div>
        <div class="se-z-quantites">${c.zones.map((z, i) => `<span title="${i === 0 ? "Première zone : reçoit les mouvements" : z.qte_comptee == null ? "Zone non comptée : zéro retenu pour le calcul" : "Quantité du dernier comptage"}">${se_esc(z.libelle)} : <b class="${z.qte < 0 ? "neg" : ""}">${se_q_stock(z.qte)}</b>${i > 0 && z.qte_comptee == null ? " (non comptée)" : ""}</span>`).join("")}</div>
        <div class="se-z-calcul">${se_esc(premiere.libelle)} = stock ${se_q_stock(e.qte)} − autres zones (${se_q_stock(c.total_autres_zones)}) = <b>${se_q_stock(premiere.qte)}</b></div>
      </div>`;
    });
    return blocs.join("") || (a.zones ? `<div class="se-code">Quantités par zone : aucun comptage clôturé disponible.</div>` : "");
  }

  peindreSolde() {
    const r = this.$r, res = this.solde, tous = !this.entrepot;
    const coches = !!(this.ctx.responsable && this.entrepot);
    this.peindreTris();
    const liste = this.triees(), parZone = this.tri === "zone";
    let derniereZone;
    r.find("#se-s-info").html(`${res.articles.length} article(s)`
      + (res.negatifs ? ` · <span class="neg">${res.negatifs} négatif(s)</span>` : "")
      + (res.a_reappro ? ` · <span style="color:#c2410c">${res.a_reappro} à réapprovisionner</span>` : "")
      + (res.valeur != null ? ` · valeur ${se_esc(se_argent(res.valeur))}` : "")
      + ` · ${tous ? "tous les entrepôts" : se_esc(this.libelle(this.entrepot))}`
      + (this.jamaisComptes ? `<div class="se-note">Sans comptage dans un inventaire clôturé${tous ? " : seuls les dépôts jamais comptés sont inclus." : " pour ce dépôt."}</div>` : "")
      + (res.articles.some((a) => a.entrepots.some((e) => e.comptage_zones))
        ? `<div class="se-note">Les mouvements sont affectés à la première zone de l’article dans ce dépôt. Les autres gardent leur dernier comptage (0 si non comptées).</div>` : ""));
    const cartes = liste.slice(0, this.nSolde).map((a) => {
      let tete = "";
      if (parZone) {
        const z = a.zone_cle || "Non rangé";
        if (z !== derniereZone) { tete = `<div class="se-i-groupe">📍 ${se_esc(z)}</div>`; derniereZone = z; }
      }
      return tete + `<div class="se-art ${this.selSolde.has(a.item_code) ? "sel" : ""}" data-item="${se_esc(a.item_code)}">
        ${coches ? `<span class="se-coche ${this.selSolde.has(a.item_code) ? "on" : ""}" data-coche>${this.selSolde.has(a.item_code) ? "✓" : ""}</span>` : ""}
        ${se_img(a.image)}
        <div class="txt"><div class="se-nom">${se_esc(a.item_name || a.item_code)}</div>
          <div class="se-code">${se_esc(a.item_code)}${a.zones ? ` · 📍 ${se_esc(a.zones)}` : ""}</div>
          ${this.comptagesZones(a, tous)}
          ${a.a_reappro ? `<span class="se-reappro">🔻 à réapprovisionner · ${a.cible != null ? `cible ${se_q(a.cible)}` : `seuil ${se_q(a.seuil)}`} · manque ${se_q(a.a_transferer)}</span>` : ""}
          ${tous ? `<div class="se-wh">${a.entrepots.map((e) => `<span class="${e.qte < 0 ? "neg" : ""}">${se_esc(e.libelle)} <b>${se_q_stock(e.qte)}</b></span>`).join("")}</div>` : ""}
          ${this.tri === "mvt" ? `<div class="se-code">🕓 dernier mouvement : ${a.dernier_mvt ? se_dt(a.dernier_mvt) + "/" + a.dernier_mvt.slice(0, 4) : "aucun"}</div>` : ""}
          ${this.tri === "valeur" && a.valeur != null ? `<div class="se-code">💰 ${se_esc(se_argent(a.valeur))}</div>` : ""}
        </div>
        <div class="se-qte ${a.qte < 0 ? "neg" : ""}">${se_q_stock(a.qte)}<small>${se_esc(a.uom || "")}</small></div>
      </div>`; }).join("");
    r.find("#se-s-liste").html((cartes || `<div class="se-vide">Aucun stock pour ces filtres.</div>`)
      + (liste.length > this.nSolde ? `<button type="button" class="btn btn-default se-plus">Afficher plus (${liste.length - this.nSolde})</button>` : ""));
    r.find("#se-s-liste .se-plus").on("click", () => { this.nSolde += SE_PAGE; this.peindreSolde(); });
    r.find("#se-s-liste .se-art").on("click", (e) => this.voirSorties($(e.currentTarget).attr("data-item")));
    r.find("#se-s-liste [data-coche]").on("click", (e) => {
      e.stopPropagation();
      const c = $(e.currentTarget).closest(".se-art").attr("data-item");
      const visibles = liste.slice(0, this.nSolde).map((a) => a.item_code);
      const idx = visibles.indexOf(c);
      if (e.shiftKey && this.dernierCoche != null && this.dernierCoche !== idx) {
        // Maj + clic : toute la plage entre la dernière case cliquée et celle-ci prend l'état de celle-ci.
        const coche = !this.selSolde.has(c);
        const [d, f] = [Math.min(this.dernierCoche, idx), Math.max(this.dernierCoche, idx)];
        visibles.slice(d, f + 1).forEach((code) => (coche ? this.selSolde.add(code) : this.selSolde.delete(code)));
        window.getSelection && window.getSelection().removeAllRanges();
        this.dernierCoche = idx;
        this.peindreSolde();
        return;
      }
      this.dernierCoche = idx;
      this.selSolde.has(c) ? this.selSolde.delete(c) : this.selSolde.add(c);
      $(e.currentTarget).toggleClass("on", this.selSolde.has(c)).text(this.selSolde.has(c) ? "✓" : "");
      $(e.currentTarget).closest(".se-art").toggleClass("sel", this.selSolde.has(c));
      this.majBarreSolde();
    });
    this.majBarreSolde();
  }

  majBarreSolde() {
    const n = this.selSolde.size, $b = this.$r.find("#se-s-barre");
    this.$r.find("#se-s-compte").text(`${n} article(s) coché(s)`);
    const feuilleCible = this.$r.find("#se-s-cible-vue").is(":visible");
    n && this.onglet === "solde" && this.ctx.responsable && !feuilleCible ? $b.show() : $b.hide();
  }

  /** Le véhicule visé : celui affiché, ou, depuis le Magasin / « Tous », un choix dans un dialogue. */
  choisirVehicule(titre) {
    if (this.entrepot && this.entrepot !== this.ctx.magasin) return Promise.resolve(this.entrepot);
    const choix = this.ctx.entrepots.filter((w) => w.name !== this.ctx.magasin);
    if (!choix.length) return Promise.resolve(null);
    return new Promise((resolve) => {
      const d = new frappe.ui.Dialog({ title: titre, fields: [{ fieldtype: "Select", fieldname: "vehicule", label: "Vers quel stock ?", reqd: 1,
          options: choix.map((w) => ({ value: w.name, label: w.libelle + (w.employes.length ? ` (${w.employes.join(", ")})` : "") })),
          default: this.ctx.mien && this.ctx.mien !== this.ctx.magasin ? this.ctx.mien : choix[0].name }],
        primary_action_label: "Continuer", primary_action: (v) => { choisi = v.vehicule; d.hide(); } });
      let choisi = null;
      d.onhide = () => resolve(choisi);           // hide() déclenche onhide : le choix est posé AVANT
      d.show();
    });
  }

  async ajouterSelectionAuCible() {
    const items = Array.from(this.selSolde);
    if (!items.length) return;
    const cible = await this.choisirVehicule("🎯 Dans le stock cible de…");
    if (!cible) return;
    const r = (await frappe.call({ method: SE_API + "ajouter_au_stock_cible", args: { entrepot: cible, items }, freeze: true })).message;
    if (!(this.ctx.cibles || []).includes(cible)) (this.ctx.cibles = this.ctx.cibles || []).push(cible);
    frappe.show_alert({ message: `🎯 ${r.ajoutes} article(s) ajouté(s) au stock cible de ${se_esc(this.libelle(cible))} (${r.total} au total) — réglez les quantités`, indicator: "green" }, 5);
    this.selSolde.clear();
    if (this.entrepot !== cible) { this.entrepot = cible; this.peindreEntrepots(); }
    this.ouvrirCible();
  }

  /** Feuille « Stock cible » de l'entrepôt : quantité cible par article, manque, réassort en un geste. */
  async ouvrirCible() {
    const entrepot = this.entrepot, r = this.$r;
    const d = (await frappe.call({ method: SE_API + "get_stock_cible", args: { entrepot } })).message;
    const modele = (await frappe.call({ method: SE_API + "get_modele_stock_cible" })).message || { articles: 0 };
    const $v = r.find("#se-s-cible-vue");
    r.find("#se-s-solde").hide(); $v.show();
    this.selSolde.clear(); this.majBarreSolde();
    const lignes = d.lignes.map((l) => Object.assign({}, l));
    const ligne = (l) => `<div class="se-cb-ligne" data-item="${se_esc(l.item_code)}">${se_img(l.image)}
        <div class="txt"><div class="se-nom" style="font-size:13.5px">${se_esc(l.item_name || l.item_code)}</div>
          <div class="se-code">${se_esc(l.item_code)} · ici <b class="${l.qte < 0 ? "neg" : ""}">${se_q(l.qte)}</b> · ${se_esc(this.libelle(d.source))} ${se_q(l.qte_source)}</div></div>
        <input type="number" inputmode="decimal" min="0" step="any" class="form-control c" value="${se_esc(l.qte_cible)}">
        <div class="m ${l.manque > 0 ? "neg" : "pos"}">${l.manque > 0 ? `manque ${se_q(l.manque)}` : "✓"}</div>
        <span class="x" data-enlever title="Retirer">✕</span></div>`;
    const peindre = () => {
      const n = lignes.filter((l) => l.manque > 0).length, u = lignes.reduce((s, l) => s + l.manque, 0);
      $v.html(`<span class="se-retour" data-retour>← Solde</span>
        <div class="se-card">
          <div class="se-v-stock"><div class="t">🎯 Stock cible — ${se_esc(this.libelle(entrepot))}</div>
            <div class="plan">Ce que ce stock doit contenir. Réassort depuis <b>${se_esc(this.libelle(d.source))}</b> : cible − stock actuel.
              · <a class="se-lien" href="/app/config-stock-entrepot">⚙️ Réglages</a></div>
            ${modele.articles ? `<button type="button" class="btn btn-default btn-sm" data-modele style="margin-top:6px">📋 Appliquer le modèle générique (${modele.articles} articles)</button>`
              : `<div class="se-note">Pas de modèle générique : définissez-le dans les réglages pour l’appliquer à chaque véhicule.</div>`}</div>
          <input type="search" class="form-control se-saisie" id="se-cb-recherche" style="margin-top:8px" placeholder="➕ Ajouter un article (nom ou code)…">
          <div id="se-cb-trouves"></div>
          <div id="se-cb-lignes" style="margin-top:6px">${lignes.map(ligne).join("") || `<div class="se-note" style="padding:10px 0">Aucun article : cherchez ci-dessus, ou cochez des articles dans le solde puis « Dans le stock cible ».</div>`}</div>
          <div class="se-c-barre"><button type="button" class="btn btn-default" data-enregistrer>💾 Enregistrer</button>
            <button type="button" class="btn btn-primary" data-reassort ${n ? "" : "disabled"}>🔁 Réassort (${n} art. · ${se_q(u)} u.)</button></div>
        </div>`);
      let t = null;
      $v.find("#se-cb-recherche").on("input", (e) => { clearTimeout(t); const txt = e.currentTarget.value.trim(); t = setTimeout(async () => {
        const tr = txt.length < 2 ? [] : (await frappe.call({ method: SE_API + "rechercher_articles", args: { txt, source: d.source, cible: entrepot } })).message;
        const dans = new Set(lignes.map((l) => l.item_code));
        $v.find("#se-cb-trouves").html(tr.map((a) => `<div class="se-z-ligne">${se_img(a.image)}<div style="flex:1;min-width:0"><div class="se-nom">${se_esc(a.item_name || a.item_code)}</div>
            <div class="se-code">${se_esc(a.item_code)} · ici ${se_q(a.qte_cible)} · ${se_esc(this.libelle(d.source))} ${se_q(a.qte_source)}</div></div>
            <span class="se-bt ${dans.has(a.item_code) ? "fait" : ""}" data-ajouter="${se_esc(a.item_code)}">${dans.has(a.item_code) ? "✓" : "＋"}</span></div>`).join(""));
        $v.find("[data-ajouter]").on("click", (ev) => {
          const a = tr.find((x) => x.item_code === $(ev.currentTarget).attr("data-ajouter"));
          if (!a || dans.has(a.item_code)) return;
          lignes.push({ item_code: a.item_code, item_name: a.item_name, image: a.image, uom: a.uom, qte_cible: Math.max(a.qte_cible, 1), qte: a.qte_cible, qte_source: a.qte_source, manque: 0 });
          lignes.forEach((l) => { l.manque = Math.max(l.qte_cible - l.qte, 0); });
          peindre(); $v.find("#se-cb-recherche").val(txt);
        });
      }, 250); });
      $v.find("input.c").on("change", (e) => {
        const l = lignes.find((x) => x.item_code === $(e.currentTarget).closest(".se-cb-ligne").attr("data-item"));
        l.qte_cible = Math.max(0, +String(e.currentTarget.value).replace(",", ".") || 0); l.manque = Math.max(l.qte_cible - l.qte, 0); peindre();
      });
      $v.find("[data-enlever]").on("click", (e) => { const c = $(e.currentTarget).closest(".se-cb-ligne").attr("data-item"); lignes.splice(lignes.findIndex((x) => x.item_code === c), 1); peindre(); });
      $v.find("[data-retour]").on("click", () => { $v.hide(); r.find("#se-s-solde").show(); this.chargerSolde(); });
      $v.find("[data-modele]").on("click", () => {
        const dlg = new frappe.ui.Dialog({ title: "📋 Appliquer le modèle générique", fields: [
            { fieldtype: "HTML", options: `<div class="se-note">Les ${modele.articles} articles du modèle sont ajoutés au stock cible de <b>${se_esc(this.libelle(entrepot))}</b>. Les quantités déjà saisies ici (non enregistrées) seront perdues : enregistrez d’abord si besoin.</div>` },
            { fieldtype: "Check", fieldname: "remplacer", label: "Remplacer les quantités déjà définies par celles du modèle" }],
          primary_action_label: "Appliquer", primary_action: async (v) => {
            dlg.hide();
            const res = (await frappe.call({ method: SE_API + "appliquer_modele_cible", args: { entrepot, remplacer: v.remplacer ? 1 : 0 }, freeze: true })).message;
            if (!(this.ctx.cibles || []).includes(entrepot)) (this.ctx.cibles = this.ctx.cibles || []).push(entrepot);
            frappe.show_alert({ message: `📋 Modèle appliqué : ${res.lignes.length} article(s) dans le stock cible`, indicator: "green" }, 4);
            this.ouvrirCible();
          } });
        dlg.show();
      });
      const sauver = async () => {
        const res = (await frappe.call({ method: SE_API + "definir_stock_cible", args: { entrepot, lignes: lignes.map((l) => ({ item_code: l.item_code, qte_cible: l.qte_cible })) }, freeze: true })).message;
        if (!(this.ctx.cibles || []).includes(entrepot) && res.lignes.length) (this.ctx.cibles = this.ctx.cibles || []).push(entrepot);
        return res;
      };
      $v.find("[data-enregistrer]").on("click", async () => { await sauver(); frappe.show_alert({ message: "Stock cible enregistré", indicator: "green" }, 3); });
      $v.find("[data-reassort]").on("click", async () => {
        const res = await sauver();
        const aFaire = res.lignes.filter((l) => l.manque > 0);
        if (!aFaire.length) return;
        this.$r.find("#se-t-de").val(res.source); this.$r.find("#se-t-vers").val(entrepot);
        this.panier = aFaire.map((l) => ({ item_code: l.item_code, item_name: l.item_name, image: l.image, uom: l.uom, qte: l.manque, qte_source: l.qte_source, qte_cible: l.qte, source: res.source }));
        this.trouves = []; this.$r.find("#se-t-recherche").val("");
        $v.hide(); r.find("#se-s-solde").show();
        this.montrer("transfert"); this.peindreTrouves(); this.peindrePanier();
        frappe.show_alert({ message: `🔁 Réassort préparé : ${aFaire.length} article(s) — vérifiez puis validez`, indicator: "blue" }, 5);
      });
    };
    peindre();
  }

  /** Les articles cochés du solde partent dans le panier de l'onglet Transfert : Magasin → cet entrepôt,
   *  quantité proposée = ce qui manque pour revenir à la cible (sinon 1). */
  async transfererSelection() {
    const source = this.ctx.magasin;
    const items = (this.solde ? this.solde.articles : []).filter((a) => this.selSolde.has(a.item_code));
    if (!items.length) return;
    const cible = await this.choisirVehicule("🔁 Transférer depuis le Magasin vers…");
    if (!cible || cible === source) return;
    const qtes = (await frappe.call({ method: SE_API + "get_quantites", args: { items: items.map((a) => a.item_code), source, cible } })).message || {};
    this.$r.find("#se-t-de").val(source);
    this.$r.find("#se-t-vers").val(cible);
    this.panier = items.map((a) => ({ item_code: a.item_code, item_name: a.item_name, image: a.image, uom: a.uom,
      qte: a.a_transferer && a.a_transferer > 0 ? a.a_transferer : 1,
      qte_source: (qtes[a.item_code] || [0, 0])[0], qte_cible: (qtes[a.item_code] || [0, 0])[1], source }));
    this.selSolde.clear();
    this.trouves = [];
    this.$r.find("#se-t-recherche").val("");
    this.montrer("transfert");
    this.peindreTrouves();
    this.peindrePanier();
    frappe.show_alert({ message: `${items.length} article(s) dans le panier — vérifiez les quantités puis validez`, indicator: "blue" }, 5);
  }

  /** Depuis le solde : les mouvements de cet article (sous-onglet en cours), détail déjà ouvert. */
  voirSorties(item) {
    this.$r.find("#se-o-recherche").val(item);
    this.modeMvt = "article";
    this.$r.find("#se-mode .se-sous").each((_, el) => $(el).toggleClass("on", $(el).attr("data-mode") === "article"));
    this.ouvrirApres = item;
    this.montrer("sorties");
  }

  // ── Entrées / Sorties ──────────────────────────────────────────────────
  periodeDates() {
    const auj = frappe.datetime.get_today(), debutMois = frappe.datetime.month_start();
    switch (this.periode) {
      case "jour": return [auj, auj];
      case "7j": return [frappe.datetime.add_days(auj, -6), auj];
      case "30j": return [frappe.datetime.add_days(auj, -29), auj];
      case "mois": return [debutMois, auj];
      case "mois_prec": return [frappe.datetime.add_months(debutMois, -1), frappe.datetime.add_days(debutMois, -1)];
      case "dates": return [this.$r.find("#se-debut").val() || auj, this.$r.find("#se-fin").val() || auj];
      default: return [frappe.datetime.add_days(auj, -29), auj];
    }
  }

  async chargerSorties() {
    const r = this.$r, [debut, fin] = this.periodeDates();
    if (this.modeMvt === "piece") {
      const pieces = await this.appel("sorties", "get_mouvements_pieces", { sens: this.sensMvt, entrepot: this.entrepot || null, debut, fin,
        recherche: r.find("#se-o-recherche").val() || null });
      if (!pieces) return;
      this.pieces = pieces;
      this.sorties = { sens: pieces.sens, debut: pieces.debut, fin: pieces.fin, recherche: pieces.recherche, articles: [] };
      this.nSorties = SE_PAGE;
      this.peindrePieces();
      return;
    }
    const res = await this.appel("sorties", "get_mouvements", { sens: this.sensMvt, entrepot: this.entrepot || null, debut, fin,
      recherche: r.find("#se-o-recherche").val() || null });
    if (!res) return;
    this.sorties = res;
    this.details = {};
    this.nSorties = SE_PAGE;
    this.peindreSorties();
    const cible = this.ouvrirApres;
    this.ouvrirApres = null;
    if (cible && res.articles.some((a) => a.item_code === cible)) this.basculerSortie(cible);
  }

  peindreSorties() {
    const r = this.$r, res = this.sorties, entree = res.sens === "entrees";
    const mot = entree ? "entrée(s)" : "sortie(s)", signe = entree ? "+" : "−", classe = entree ? "pos" : "neg";
    const qte = res.articles.reduce((s, a) => s + a.qte, 0);
    r.find("#se-o-info").html(`${res.articles.length} article(s) · ${res.mouvements} ${mot} · ${se_q(qte)} unité(s)`
      + ` · du ${se_dt(res.debut)} au ${se_dt(res.fin)} · ${this.entrepot ? se_esc(this.libelle(this.entrepot)) : "tous les entrepôts"}`);
    const cartes = res.articles.slice(0, this.nSorties).map((a) => `<div class="se-sortie" data-item="${se_esc(a.item_code)}">
        <div class="se-art">${se_img(a.image)}
          <div class="txt"><div class="se-nom">${se_esc(a.item_name || a.item_code)}</div>
            <div class="se-code">${se_esc(a.item_code)} · ${a.mouvements} ${mot} · dernière le ${se_dt(a.derniere)}</div></div>
          <div class="se-qte ${classe}">${signe}${se_q(a.qte)}<small>${se_esc(a.uom || "")}</small></div>
          <span class="fleche">▶</span>
        </div>
        <div class="se-lignes" style="display:none"></div>
      </div>`).join("");
    r.find("#se-o-liste").html((cartes || `<div class="se-vide">Aucune ${entree ? "entrée" : "sortie"} sur cette période.</div>`)
      + (res.articles.length > this.nSorties ? `<button type="button" class="btn btn-default se-plus">Afficher plus (${res.articles.length - this.nSorties})</button>` : ""));
    r.find("#se-o-liste .se-plus").on("click", () => { this.nSorties += SE_PAGE; this.peindreSorties(); });
    r.find("#se-o-liste .se-sortie > .se-art").on("click", (e) => this.basculerSortie($(e.currentTarget).closest(".se-sortie").attr("data-item")));
  }

  /** Entrées / Sorties PAR DOCUMENT : un BL, une facture d’achat, un transfert… et ses articles en dessous. */
  peindrePieces() {
    const r = this.$r, res = this.pieces, entree = res.sens === "entrees";
    const mot = entree ? "entrée(s)" : "sortie(s)", signe = entree ? "+" : "−", classe = entree ? "pos" : "neg";
    r.find("#se-o-info").html(`${res.pieces.length} document(s) · ${res.articles} article(s) · ${res.mouvements} ${mot} · ${se_q(res.qte)} unité(s)`
      + ` · du ${se_dt(res.debut)} au ${se_dt(res.fin)} · ${this.entrepot ? se_esc(this.libelle(this.entrepot)) : "tous les entrepôts"}`
      + (res.tronque ? ` · <b>les ${res.limite} mouvements les plus récents seulement : resserrez la période</b>` : ""));
    const cartes = res.pieces.slice(0, this.nSorties).map((p) => {
      const autre = entree ? (p.de ? ` ← depuis <b>${se_esc(this.libelle(p.de))}</b>` : "") : (p.vers ? ` → <b>${se_esc(this.libelle(p.vers))}</b>` : "");
      const articles = p.articles.map((a) => `<div class="se-z-ligne">${se_img(a.image)}
          <div style="flex:1;min-width:0"><div class="se-nom">${se_esc(a.item_name || a.item_code)}</div>
            <div class="se-code">${se_esc(a.item_code)}${this.entrepot ? "" : ` <span class="se-badge">${se_esc(this.libelle(a.entrepot))}</span>`}</div></div>
          <div class="mvt ${classe}">${signe}${se_q(a.qte)}<small> ${se_esc(a.uom || "")}</small></div></div>`).join("");
      return `<div class="se-sortie se-piece">
        <div class="se-art">
          <div class="txt"><div class="se-nom">${se_lien(p.type, p.piece, `${p.libelle} ${p.piece}`)}${autre}</div>
            <div class="se-code"><b>${se_dt(p.date)}</b> ${se_esc(p.heure || "")} · ${p.nb_articles} article(s)</div></div>
          <div class="se-qte ${classe}">${signe}${se_q(p.qte)}<small>unité(s)</small></div>
        </div>
        <div class="se-lignes">${this.infosPiece(p).length ? `<div class="se-mvt">${this.infosPiece(p).join("")}</div>` : ""}${articles}</div>
      </div>`;
    }).join("");
    r.find("#se-o-liste").html((cartes || `<div class="se-vide">Aucune ${entree ? "entrée" : "sortie"} sur cette période.</div>`)
      + (res.pieces.length > this.nSorties ? `<button type="button" class="btn btn-default se-plus">Afficher plus (${res.pieces.length - this.nSorties})</button>` : ""));
    r.find("#se-o-liste .se-plus").on("click", () => { this.nSorties += SE_PAGE; this.peindrePieces(); });
  }

  async basculerSortie(item) {
    const $c = this.$r.find(`#se-o-liste .se-sortie[data-item="${CSS.escape(item)}"]`);
    if (!$c.length) return;
    const $l = $c.find(".se-lignes");
    if ($c.hasClass("ouvert")) { $c.removeClass("ouvert"); $l.hide(); return; }
    $c.addClass("ouvert");
    $l.show().html(`<div class="se-note" style="padding:8px 0">Chargement…</div>`);
    if (!this.details[item]) {
      const [debut, fin, sens] = [this.sorties.debut, this.sorties.fin, this.sorties.sens];
      const res = (await frappe.call({ method: SE_API + "get_mouvements_article",
        args: { item_code: item, sens, entrepot: this.entrepot || null, debut, fin, recherche: this.sorties.recherche || null } })).message;
      this.details[item] = res;
    }
    const d = this.details[item];
    $l.html(d.lignes.map((l) => this.ligneSortie(l)).join("")
      + (d.lignes.length >= d.limite ? `<div class="se-note">Les ${d.limite} plus récentes seulement : resserrez la période.</div>` : ""));
  }

  ligneSortie(l) {
    const entree = this.sorties.sens === "entrees";
    const p = [`<div><b>${se_dt(l.date)}</b> ${se_esc(l.heure)} · `
      + (entree ? `<b class="pos">+${se_q(l.qte)}</b>` : `<b class="neg">−${se_q(l.qte)}</b>`)
      + (this.entrepot ? "" : ` <span class="se-badge">${se_esc(this.libelle(l.entrepot))}</span>`) + `</div>`];
    // Une entrée dit d’où elle vient, une sortie où elle va.
    const autre = entree ? (l.de ? ` ← depuis <b>${se_esc(this.libelle(l.de))}</b>` : "") : (l.vers ? ` → <b>${se_esc(this.libelle(l.vers))}</b>` : "");
    p.push(`<div>${se_lien(l.type, l.piece, `${l.libelle} ${l.piece}`)}${autre}</div>`);
    return `<div class="se-mvt">${p.concat(this.infosPiece(l)).join("")}</div>`;
  }

  /** Ce qui explique une pièce (fournisseur, commande, client, tâches, auteurs…) : sous un mouvement de la vue par
   *  article comme en tête d’une pièce de la vue par document. */
  infosPiece(l) {
    const p = [];
    if (l.retour_de) p.push(`<div class="l3">↩️ retour de ${se_lien(l.type, l.retour_de)}</div>`);
    if (l.fournisseur) p.push(`<div>🏭 ${se_esc(l.fournisseur)}${l.facture_fournisseur ? ` <span class="l3">· facture n° ${se_esc(l.facture_fournisseur)}</span>` : ""}</div>`);
    if (l.commande_achat) p.push(`<div class="l3">📋 commande d’achat ${se_lien("Purchase Order", l.commande_achat)}</div>`);
    if (l.verification) p.push(`<div>✅ ${se_lien("Verification Stock", l.verification, `Vérification ${l.verification}`)}</div>`);
    if (l.demande_par || l.valide_par) p.push(`<div class="l3">✍️ ${l.demande_par ? `demandé par ${se_esc(l.demande_par)}` : ""}`
      + `${l.demande_par && l.valide_par ? " · " : ""}${l.valide_par ? `validé par ${se_esc(l.valide_par)}` : ""}</div>`);
    if (l.commande) p.push(`<div>🧾 ${se_lien("Sales Order", l.commande)}${l.client ? ` · ${se_esc(l.client)}` : ""}</div>`);
    else if (l.client) p.push(`<div>👤 ${se_esc(l.client)} <span class="l3">· sans commande</span></div>`);
    if (l.par) p.push(`<div class="l3">🚚 livré par ${se_esc(l.par)}</div>`);
    (l.taches || []).forEach((t) => p.push(`<div class="tache">🛠️ ${se_lien("Tache de travail", t.name, t.type || "Tâche")}`
      + `${t.employe ? ` · ${se_esc(t.employe)}` : ""}${t.date ? ` · ${se_dt(t.date)}` : ""} ${SE_STATUTS[t.statut] || se_esc(t.statut || "")}`
      + ` <span class="l3">${se_esc(t.name)}</span></div>`));
    if (l.commande && !(l.taches || []).length) p.push(`<div class="l3">Aucune tâche liée à cette commande</div>`);
    if (l.remarque && !l.commande) p.push(`<div class="l3">${se_esc(l.remarque)}</div>`);
    return p;
  }

  // ── Transfert (responsable magasin) ──────────────────────────────────────
  initTransfert() {
    const r = this.$r, ctx = this.ctx;
    const options = ctx.entrepots.map((w) => `<option value="${se_esc(w.name)}">${se_esc(w.libelle)}${w.employes.length ? ` (${se_esc(w.employes.join(", "))})` : ""}</option>`).join("");
    r.find("#se-t-de, #se-t-vers").html(options);
    const autre = ctx.entrepots.find((w) => w.name !== ctx.magasin && w.employes.length) || ctx.entrepots.find((w) => w.name !== ctx.magasin);
    r.find("#se-t-de").val(ctx.magasin);
    r.find("#se-t-vers").val(ctx.mien && ctx.mien !== ctx.magasin ? ctx.mien : autre ? autre.name : ctx.magasin);
    // Plusieurs départs vers une même arrivée (30/11/2026) : chaque ligne du panier garde le départ d'où elle a été
    // ajoutée. Changer « De » ne déplace donc plus le panier : on continue d'y ajouter, depuis un autre stock.
    r.find("#se-t-de, #se-t-vers").on("change", () => { this.chercherArticles(); this.majQuantitesPanier(); this.majBoutonReassort(); this.majRegle(); });
    r.find("#se-t-reassort").on("click", () => this.reassortCible());
    r.find("#se-t-inverser").on("click", () => {
      const de = r.find("#se-t-de").val();
      r.find("#se-t-de").val(r.find("#se-t-vers").val());
      r.find("#se-t-vers").val(de);
      // ⇄ retourne le trajet : ce qui partait de l'ancien départ repart maintenant du nouveau.
      this.panier.forEach((l) => { if (this.depart(l) === de) l.source = r.find("#se-t-de").val(); });
      this.chercherArticles();
      this.majQuantitesPanier();
      this.majBoutonReassort();
      this.majRegle();
    });
    let t = null;
    r.find("#se-t-recherche").on("input", () => { clearTimeout(t); t = setTimeout(() => this.chercherArticles(), 250); });
    r.find("#se-t-recherche").on("keydown", (e) => { if (e.key === "Enter") e.preventDefault(); });
    r.find("#se-t-trouves").on("click", "[data-ajouter]", (e) => {
      const $b = $(e.currentTarget), $q = $b.closest(".se-z-ligne").find("input[data-qte-trouve]");
      this.ajouterAuPanier($b.attr("data-ajouter"), +String($q.val()).replace(",", ".") || 1);
    });
    r.find("#se-t-trouves").on("keydown", "input[data-qte-trouve]", (e) => {
      if (e.key === "Enter") { e.preventDefault(); $(e.currentTarget).closest(".se-z-ligne").find("[data-ajouter]").trigger("click"); }
    });
    r.find("#se-t-panier").on("click", "[data-pas]", (e) => {
      const $b = $(e.currentTarget), l = this.panier.find((x) => this.cleLigne(x) === $b.attr("data-item"));
      if (!l) return;
      l.qte = Math.max(1, Math.round(((+l.qte || 0) + (+$b.attr("data-pas"))) * 1000) / 1000);
      this.peindrePanier();
    });
    r.find("#se-t-panier").on("click", "[data-enlever]", (e) => {
      this.panier = this.panier.filter((x) => this.cleLigne(x) !== $(e.currentTarget).attr("data-enlever"));
      this.peindrePanier();
      this.peindreTrouves();
    });
    r.find("#se-t-panier").on("change", "input[data-qte]", (e) => {
      const l = this.panier.find((x) => this.cleLigne(x) === $(e.currentTarget).attr("data-qte"));
      if (l) { l.qte = Math.max(0, +String($(e.currentTarget).val()).replace(",", ".") || 0); this.peindrePanier(); }
    });
    r.find("#se-t-valider").on("click", () => this.validerTransfert());
    r.find("#se-t-historique").on("click", "[data-annuler]", (e) => this.annulerTransfert($(e.currentTarget).attr("data-annuler")));
    r.find("#se-t-historique").on("click", "[data-detail]", (e) => {
      const t = (this.historique || []).find((x) => x.name === $(e.currentTarget).attr("data-detail"));
      if (t) this.ouvrirDetail(t);
    });
    r.find("#se-t-historique").on("click", "[data-valider]", (e) => this.ouvrirValidation($(e.currentTarget).attr("data-valider")));
    r.find("#se-t-historique").on("click", "[data-valider-pour]", (e) => this.ouvrirValidation($(e.currentTarget).attr("data-valider-pour"), true));
    this.trouves = [];
    this.peindrePanier();
    this.majBoutonReassort();
    this.majRegle();
  }

  /** Ce que le réglage dit du trajet (même règle que le serveur, qui tranche) : permis ? double validation ? */
  regle(de, vers) {
    const cat = (w) => (this.ctx.categories || {})[w] || "Autre entrepôt";
    const c1 = cat(de), c2 = cat(vers), t = this.ctx.trajets;
    if (!t) return { permis: true, double: c1 === "Magasin" && c2 === "Stock véhicule", de: c1, vers: c2 };
    const r = t.find((x) => x[0] === c1 && x[1] === c2);
    return { permis: !!r, double: !!(r && r[2]), de: c1, vers: c2 };
  }

  majRegle() {
    const [de, vers] = this.sens(), $g = this.$r.find("#se-t-regle");
    if (!de || !vers || de === vers) { $g.hide(); return; }
    const g = this.regle(de, vers);
    const veh = this.ctx.entrepots.find((w) => w.name === (g.de === "Stock véhicule" ? de : vers));
    const emp = veh && veh.employes.length ? veh.employes.join(", ") : "l’employé du véhicule";
    $g.removeClass("double direct interdit").addClass(!g.permis ? "interdit" : g.double ? "double" : "direct").show()
      .html(!g.permis ? `⛔ Trajet interdit par le réglage : ${se_esc(g.de)} → ${se_esc(g.vers)}.`
        : g.double ? `🤝 Double validation : ${se_esc(emp)} et un responsable magasin valident les quantités ; le stock bouge à l’accord des deux.`
        : "⚡ Immédiat : le stock bouge dès la validation.");
    this.peindrePanier();
  }

  sens() {
    return [this.$r.find("#se-t-de").val(), this.$r.find("#se-t-vers").val()];
  }

  /** Le départ d'une ligne du panier : celui d'où elle a été ajoutée (à défaut, le « De » affiché). */
  depart(l) {
    return l.source || this.sens()[0];
  }

  cleLigne(l) {
    return l.item_code + "|" + this.depart(l);
  }

  /** Le panier rangé par départ : [[entrepôt de départ, ses lignes]], dans l'ordre où les départs sont apparus. */
  departsDuPanier() {
    const groupes = new Map();
    this.panier.forEach((l) => { const d = this.depart(l); if (!groupes.has(d)) groupes.set(d, []); groupes.get(d).push(l); });
    return [...groupes.entries()];
  }

  async chercherArticles() {
    const txt = (this.$r.find("#se-t-recherche").val() || "").trim();
    if (txt.length < 2) { this.trouves = []; this.peindreTrouves(); return; }
    const [source, cible] = this.sens();
    const res = await this.appel("recherche", "rechercher_articles", { txt, source, cible });
    if (!res) return;
    this.trouves = res;
    this.peindreTrouves();
  }

  peindreTrouves() {
    const [de, vers] = this.sens(), dans = new Set(this.panier.filter((l) => this.depart(l) === de).map((l) => l.item_code));
    this.$r.find("#se-t-trouves").html(this.trouves.map((a) => `<div class="se-z-ligne">${se_img(a.image)}
        <div class="txt" style="flex:1;min-width:0"><div class="se-nom">${se_esc(a.item_name || a.item_code)}</div>
          <div class="se-code">${se_esc(a.item_code)} · ${se_esc(this.libelle(de))} <b class="${a.qte_source < 0 ? "neg" : ""}">${se_q(a.qte_source)}</b>
            · ${se_esc(this.libelle(vers))} <b class="${a.qte_cible < 0 ? "neg" : ""}">${se_q(a.qte_cible)}</b></div></div>
        <input type="number" inputmode="decimal" min="0" step="any" class="form-control se-qte-trouve" data-qte-trouve value="1" title="Quantité à ajouter">
        <span class="se-bt ${dans.has(a.item_code) ? "fait" : ""}" data-ajouter="${se_esc(a.item_code)}" title="Ajouter">${dans.has(a.item_code) ? "✓" : "＋"}</span>
      </div>`).join("") || ((this.$r.find("#se-t-recherche").val() || "").trim().length >= 2 ? `<div class="se-vide">Aucun article suivi en stock ne correspond.</div>` : ""));
  }

  ajouterAuPanier(item, qte) {
    const a = this.trouves.find((x) => x.item_code === item);
    if (!a) return;
    const n = Math.max(qte > 0 ? qte : 1, 0.001), source = this.sens()[0];
    const l = this.panier.find((x) => x.item_code === item && this.depart(x) === source);
    if (l) l.qte = (+l.qte || 0) + n;
    else this.panier.push(Object.assign({}, a, { qte: n, source }));
    this.peindrePanier();
    this.peindreTrouves();
  }

  async majQuantitesPanier() {
    if (!this.panier.length) return;
    const cible = this.sens()[1], jeton = (this.jetons.qtes = (this.jetons.qtes || 0) + 1);
    const reponses = await Promise.all(this.departsDuPanier().map(async ([source, lignes]) =>
      [source, (await frappe.call({ method: SE_API + "get_quantites", args: { items: lignes.map((l) => l.item_code), source, cible } })).message || {}]));
    if (jeton !== this.jetons.qtes) return;
    const par = new Map(reponses);
    this.panier.forEach((l) => { const q = (par.get(this.depart(l)) || {})[l.item_code]; if (q) [l.qte_source, l.qte_cible] = q; });
    this.peindrePanier();
  }

  peindrePanier() {
    const r = this.$r, vers = this.sens()[1], groupes = this.departsDuPanier();
    const ligne = (l, de) => `<div class="se-panier-ligne">
        <div class="haut">${se_img(l.image)}<div style="flex:1;min-width:0"><div class="se-nom">${se_esc(l.item_name || l.item_code)}</div>
          <div class="se-code">${se_esc(l.item_code)} · ${se_esc(this.libelle(de))} ${se_q(l.qte_source)} → ${se_esc(this.libelle(vers))} ${se_q(l.qte_cible)}</div></div></div>
        <div class="se-pas">
          <span class="b" data-pas="-1" data-item="${se_esc(this.cleLigne(l))}">−</span>
          <input type="number" inputmode="decimal" min="0" step="any" class="form-control" data-qte="${se_esc(this.cleLigne(l))}" value="${se_esc(l.qte)}">
          <span class="b" data-pas="1" data-item="${se_esc(this.cleLigne(l))}">＋</span>
          <span style="font-size:12px;color:#64748b">${se_esc(l.uom || "")}</span>
          <span class="b x" data-enlever="${se_esc(this.cleLigne(l))}" title="Retirer">✕</span>
        </div>
        ${l.qte > l.qte_source ? `<div class="se-alerte">⚠️ Plus que le stock de ${se_esc(this.libelle(de))} (${se_q(l.qte_source)}) : il passera en négatif.</div>` : ""}
      </div>`;
    // Un bandeau par départ dès qu'il y en a plusieurs : d'où part chaque groupe, et comment il sera validé.
    const entete = (de, lignes) => {
      const g = de === vers ? null : this.regle(de, vers);
      const etat = !g ? "⛔ c’est aussi l’arrivée : retirez ces articles ou changez « Vers »" : !g.permis ? `⛔ trajet interdit par le réglage (${se_esc(g.de)} → ${se_esc(g.vers)})`
        : g.double ? "🤝 double validation" : "⚡ immédiat";
      return `<div class="se-regle ${!g || !g.permis ? "interdit" : g.double ? "double" : "direct"}" style="margin-top:10px">📤 <b>Depuis ${se_esc(this.libelle(de))}</b> — ${lignes.length} article${lignes.length > 1 ? "s" : ""} · ${etat}</div>`;
    };
    // … ou quand le seul départ du panier n'est plus celui affiché dans « De ».
    const plusieurs = groupes.length > 1 || (groupes.length === 1 && groupes[0][0] !== this.sens()[0]);
    r.find("#se-t-panier").html(groupes.map(([de, lignes]) => (plusieurs ? entete(de, lignes) : "") + lignes.map((l) => ligne(l, de)).join("")).join("")
      || `<div class="se-note">Cherchez un article ci-dessus puis touchez ＋.<br>Plusieurs départs vers la même arrivée (Magasin puis Hall, par exemple) : ajoutez les articles du premier, changez « De », ajoutez les autres.</div>`);
    const actifs = groupes.map(([de, lignes]) => [de, lignes.filter((l) => l.qte > 0)]).filter(([, lignes]) => lignes.length);
    const n = actifs.reduce((t, [, lignes]) => t + lignes.length, 0);
    const meme = actifs.some(([de]) => de === vers) || (!n && this.sens()[0] === vers);
    const interdit = !meme && (n ? actifs.some(([de]) => !this.regle(de, vers).permis) : !this.regle(this.sens()[0], vers).permis);
    r.find("#se-t-valider").prop("disabled", !n || meme || interdit)
      .text(meme ? (n ? "Un départ est aussi l’arrivée" : "Choisissez deux entrepôts différents") : interdit ? "Trajet interdit (réglage)"
        : n ? `Valider le transfert (${n} article${n > 1 ? "s" : ""}${actifs.length > 1 ? ` · ${actifs.length} départs` : ""})` : "Valider le transfert");
  }

  validerTransfert() {
    const cible = this.sens()[1];
    const groupes = this.departsDuPanier().map(([de, lignes]) => [de, lignes.filter((l) => l.qte > 0)]).filter(([, lignes]) => lignes.length);
    const lignes = groupes.flatMap(([de, liste]) => liste.map((l) => ({ item_code: l.item_code, qte: l.qte, source: de })));
    if (!lignes.length || groupes.some(([de]) => de === cible)) return;
    const mode = (de) => (this.regle(de, cible).double ? "double validation" : "immédiat");
    const question = groupes.length === 1
      ? `Transférer <b>${lignes.length}</b> article(s) de <b>${se_esc(this.libelle(groupes[0][0]))}</b> vers <b>${se_esc(this.libelle(cible))}</b> ?`
      : `Transférer vers <b>${se_esc(this.libelle(cible))}</b>, depuis ${groupes.length} départs ?<br>`
        + groupes.map(([de, liste]) => `• <b>${se_esc(this.libelle(de))}</b> : ${liste.length} article(s) — ${mode(de)}`).join("<br>")
        + `<br><span style="color:#64748b">Un transfert est créé par départ ; chacun se valide et s’annule séparément.</span>`;
    frappe.confirm(question, async () => {
      const $b = this.$r.find("#se-t-valider").prop("disabled", true);
      try {
        const res = (await frappe.call({ method: SE_API + "creer_transferts", freeze: true, freeze_message: "Transfert…",
          args: { cible, lignes, remarque: this.$r.find("#se-t-remarque").val() || null } })).message;
        const faits = res.transferts || [], attente = faits.filter((t) => t.en_attente);
        frappe.show_alert({ message: faits.map((t) => t.en_attente
            ? `⏳ ${se_esc(t.name)} · ${se_esc(this.libelle(t.source))} : ${t.lignes} article(s) — au tour de ${se_esc(t.attente_de)}`
            : `✅ ${se_esc(t.name)} · ${se_esc(this.libelle(t.source))} : ${t.lignes} article(s)`).join("<br>")
            + (attente.length ? "<br>Le stock bougera à l’accord des deux côtés." : ""), indicator: attente.length ? "yellow" : "green" }, 10);
        this.panier = [];
        this.chargerAttente();
        this.$r.find("#se-t-remarque").val("");
        this.chercherArticles();
        this.chargerHistorique();
      } finally {
        $b.prop("disabled", false);
        this.peindrePanier();
      }
    });
  }

  async chargerHistorique() {
    const res = await this.appel("historique", "transferts_recents", { limite: 15 });
    if (!res) return;
    this.historique = res;
    this.$r.find("#se-t-historique").html(res.map((t) => `<div class="se-card se-tr ${t.docstatus === 2 ? "annule" : ""} ${t.attente ? `attente ${t.attente.age_h > 24 ? "vieux" : ""}` : ""}">
        <div class="tete"><span>${se_lien("Stock Entry", t.name)} ${t.docstatus === 2 ? `<span class="se-badge">annulé</span>` : ""}</span>
          <span class="se-note">${se_dt(t.date)} ${se_esc(t.heure)} · ${se_esc(t.par)}</span></div>
        <div class="sens">${se_esc(this.libelle(t.de || (t.lignes[0] || {}).de))} → ${se_esc(this.libelle(t.vers || (t.lignes[0] || {}).vers))}</div>
        ${t.docstatus === 2 ? "" : this.etatTransfert(t)}
        <div class="det">${t.lignes.slice(0, 6).map((l) => `${se_esc(l.item_name || l.item_code)} <b>${se_q(l.qte)}</b>`).join(" · ")}${t.lignes.length > 6 ? ` · … +${t.lignes.length - 6}` : ""}</div>
        ${t.remarque ? `<div class="se-note">${se_esc(t.remarque)}</div>` : ""}
        <div class="actions"><button type="button" class="btn btn-xs btn-default" data-detail="${se_esc(t.name)}">🔍 Détail</button>
          ${t.attente && t.attente.a_moi ? `<button type="button" class="btn btn-xs btn-primary" data-valider="${se_esc(t.name)}">🔍 Vérifier et valider</button>` : ""}
          ${t.attente && !t.attente.a_moi && t.attente.pour_employe ? `<button type="button" class="btn btn-xs btn-primary" data-valider-pour="${se_esc(t.name)}">👤 Valider à la place de ${se_esc(t.attente.employe_nom)}</button>` : ""}
          ${t.docstatus === 1 ? `<button type="button" class="btn btn-xs btn-default" data-annuler="${se_esc(t.name)}">Annuler ce transfert</button>` : ""}
          ${t.attente ? `<button type="button" class="btn btn-xs btn-default" data-annuler="${se_esc(t.name)}">Annuler la demande</button>` : ""}</div>
      </div>`).join("") || `<div class="se-vide">Aucun transfert.</div>`);
  }

  annulerTransfert(name) {
    const t = (this.historique || []).find((x) => x.name === name);
    const texte = t && t.attente ? `Retirer la demande <b>${se_esc(name)}</b> (au tour de ${se_esc(t.attente.attente_de)}) ? Rien n’a bougé en stock.`
      : `Annuler le transfert <b>${se_esc(name)}</b> ? Les quantités reviennent à leur place.`;
    frappe.confirm(texte, async () => {
      await frappe.call({ method: SE_API + "annuler_transfert", args: { name }, freeze: true });
      frappe.show_alert({ message: `Transfert ${se_esc(name)} annulé`, indicator: "orange" }, 5);
      this.chargerHistorique();
      this.chargerAttente();
      this.majQuantitesPanier();
    });
  }

  // ── Remise à zéro (responsable magasin) ──────────────────────────────────
  async chargerZero() {
    this.zeroEntrepot = null;
    const res = await this.appel("zero", "entrepots_a_zero", {});
    if (!res) return;
    const $c = this.$r.find("#se-z-contenu");
    $c.html(`<div class="se-note" style="margin:0 2px 10px">L’écart d’inventaire reste sur <b>${se_esc(this.libelle(res.magasin))}</b> :
        les quantités négatives sont apportées depuis lui, les positives y retournent.
        ${res.exclus.length ? `Jamais remis à zéro : ${res.exclus.map((e) => se_esc(this.libelle(e))).join(", ")}.` : ""}
        <a class="se-lien" href="/app/config-stock-entrepot">⚙️ Réglages</a></div>`
      + (res.entrepots.map((w) => `<div class="se-card se-wz">
          <div class="t">🏬 ${se_esc(w.libelle)}</div>
          ${w.employes.length ? `<div class="emp">👤 ${se_esc(w.employes.join(", "))}</div>` : ""}
          ${w.negatifs || w.positifs ? `<div class="stats">
              ${w.negatifs ? `<span class="neg">${w.negatifs} article(s) négatif(s) · ${se_signe(-w.qte_neg)}</span>` : ""}
              ${w.positifs ? `<span class="pos">${w.positifs} article(s) en stock · +${se_q(w.qte_pos)}</span>` : ""}
              <span class="se-note">valeur ${se_esc(se_argent(w.valeur))}</span></div>
            <button type="button" class="btn btn-sm btn-default" data-zero="${se_esc(w.name)}" style="width:100%">Voir et remettre à zéro</button>`
            : `<div class="ok">✓ Déjà à zéro</div>`}
        </div>`).join("") || `<div class="se-vide">Aucun entrepôt à remettre à zéro.</div>`));
    $c.find("[data-zero]").on("click", (e) => this.ouvrirZero($(e.currentTarget).attr("data-zero")));
  }

  async ouvrirZero(entrepot) {
    this.zeroEntrepot = entrepot;
    const res = await this.appel("zero", "apercu_zero", { entrepot });
    if (!res) return;
    this.zero = res;
    this.zeroCoches = new Set(res.lignes.filter((l) => !l.bloque).map((l) => l.item_code));
    this.peindreZero();
    window.scrollTo({ top: 0 });
  }

  peindreZero() {
    const res = this.zero, m = this.libelle(res.magasin), $c = this.$r.find("#se-z-contenu");
    const choisies = res.lignes.filter((l) => !l.bloque && this.zeroCoches.has(l.item_code));
    const apports = choisies.filter((l) => l.sens === "apport"), retours = choisies.filter((l) => l.sens === "retour");
    const ajust = apports.reduce((s, l) => s + (l.ajustement || 0), 0);
    const toutes = res.lignes.filter((l) => !l.bloque);
    $c.html(`<span class="se-retour" data-retour>← Tous les entrepôts</span>
      <div class="se-card">
        <div class="se-wz"><div class="t">🏬 ${se_esc(this.libelle(res.entrepot))}</div></div>
        ${res.lignes.length ? `<div class="se-resume">
            ${apports.length ? `<div>⬅️ <b>${apports.length}</b> apport(s) depuis ${se_esc(m)} : ${se_signe(apports.reduce((s, l) => s - l.qte, 0))} unité(s)</div>` : ""}
            ${retours.length ? `<div>➡️ <b>${retours.length}</b> retour(s) vers ${se_esc(m)} : ${se_q(retours.reduce((s, l) => s + l.qte, 0))} unité(s)</div>` : ""}
            ${Math.abs(ajust) >= 1 ? `<div class="se-note">Ajustement de valorisation estimé : <b>${se_esc(se_argent(ajust))}</b>
              (le stock négatif garde une valeur calculée à ses propres taux ; l’apport entre au taux de ${se_esc(m)}).</div>` : ""}
          </div>
          <div style="margin-top:8px"><span class="se-chip" data-tout>${choisies.length === toutes.length ? "Tout décocher" : "Tout cocher"}</span></div>`
          : `<div class="ok" style="color:#15803d;font-weight:600;margin-top:6px">✓ Cet entrepôt est à zéro.</div>`}
      </div>
      ${res.lignes.length ? `<div class="se-card">${res.lignes.map((l) => `<div class="se-z-ligne ${l.bloque ? "bloque" : ""}" data-item="${se_esc(l.item_code)}">
          ${l.bloque ? `<span class="se-coche" style="cursor:default">–</span>` : `<span class="se-coche ${this.zeroCoches.has(l.item_code) ? "on" : ""}">${this.zeroCoches.has(l.item_code) ? "✓" : ""}</span>`}
          ${se_img(l.image)}
          <div style="flex:1;min-width:0"><div class="se-nom">${se_esc(l.item_name || l.item_code)}</div>
            <div class="se-code">${se_esc(l.item_code)} · stock <b class="${l.qte < 0 ? "neg" : "pos"}">${se_q(l.qte)}</b> ${se_esc(l.uom || "")}</div>
            ${l.bloque ? `<div class="se-alerte">Non transférable : ${se_esc(l.bloque)}</div>` : ""}</div>
          <div class="mvt ${l.sens === "apport" ? "pos" : ""}">${l.sens === "apport" ? `+${se_q(-l.qte)}<small>depuis ${se_esc(m)}</small>` : `−${se_q(l.qte)}<small>vers ${se_esc(m)}</small>`}</div>
        </div>`).join("")}
        <div class="se-barre"><button type="button" class="btn btn-danger" data-valider ${choisies.length ? "" : "disabled"}>
          Remettre à zéro (${choisies.length} article${choisies.length > 1 ? "s" : ""})</button></div></div>` : ""}`);
    $c.find("[data-retour]").on("click", () => this.chargerZero());
    $c.find("[data-tout]").on("click", () => {
      this.zeroCoches = choisies.length === toutes.length ? new Set() : new Set(toutes.map((l) => l.item_code));
      this.peindreZero();
    });
    $c.find(".se-z-ligne:not(.bloque)").on("click", (e) => {
      const c = $(e.currentTarget).attr("data-item");
      this.zeroCoches.has(c) ? this.zeroCoches.delete(c) : this.zeroCoches.add(c);
      this.peindreZero();
    });
    $c.find("[data-valider]").on("click", () => this.validerZero(choisies, apports.length, retours.length));
  }

  // ── Vérification des stocks des employés ─────────────────────────────────
  async chargerVerif() {
    this.comptage = null;
    this.conteneur = null;
    this.$r.find("#se-v-contenu").show();
    this.chargerConteneurs();
    const res = await this.appel("verif", "verifications_etat", {});
    if (!res) return;
    const $c = this.$r.find("#se-v-contenu");
    const hist = (s) => s.dernieres.map((v) => v.statut === "Annulée" ? `<div class="se-v-h" style="cursor:default">
        <span class="d">${se_dt(v.termine_le)}</span>
        <span class="n">✖️ annulée par ${se_esc(v.annule_par || "?")}${v.motif_annulation ? ` · ${se_esc(v.motif_annulation)}` : ""}</span><span class="v"></span><span class="fleche"></span></div>` : `<div class="se-v-h" data-detail="${se_esc(v.name)}">
        <span class="d">${se_dt(v.termine_le)}</span>
        <span class="n">${v.nb_comptes}/${v.nb_lignes} comptés · <b class="${v.nb_ecarts ? "neg" : "pos"}">${v.nb_ecarts} écart(s)</b>${v.pour_employe ? ` · <span class="se-badge">accepté pour l’employé par ${se_esc(v.valide_employe_par || "?")}</span>` : ""}</span>
        <span class="v ${v.valeur_ecarts < 0 ? "neg" : v.valeur_ecarts > 0 ? "pos" : ""}">${v.nb_ecarts ? `${se_argent(v.valeur_ecarts)}<small class="se-vente">vente ${se_argent(v.valeur_ecarts_vente)}</small>` : "✓"}</span>
        <span class="fleche">▶</span></div><div class="se-v-det" style="display:none" data-det="${se_esc(v.name)}"></div>`).join("");
    $c.html(`<div class="se-note" style="margin:0 2px 10px">Chaque semaine, le jour fixé, une fiche de comptage est ouverte et deux tâches créées :
        l’employé du stock et ${res.responsable_nom ? `<b>${se_esc(res.responsable_nom)}</b>` : "le responsable magasin"}.
        L’employé compte et termine ; un <b>autre responsable magasin</b> vérifie et valide ses quantités ; l’employé les accepte
        (s’il en change une, le responsable revalide — il a le dernier mot) ; un <b>rapprochement de stock</b> aligne alors le véhicule.
        ${res.peut_planifier ? `<a class="se-lien" href="/app/config-stock-entrepot">⚙️ Réglages</a> · <span class="se-lien" data-planifier>▶ Ouvrir les vérifications du jour</span>` : ""}</div>`
      + (() => { const att = res.stocks.filter((s) => s.en_cours && s.en_cours.statut !== "En cours" && s.en_cours.actions.some((a) => ["valider", "confirmer"].includes(a) || (a === "confirmer_pour_employe" && !s.employe_actif)));
          return att.length ? `<div class="se-bandeau"><div class="t">🧾 ${att.length} vérification(s) ${att.some((s) => s.en_cours.actions.includes("valider")) ? "à valider (comptage d’un employé)" : "à accepter (quantités validées par le responsable)"}</div>
            <div class="d">${att.map((s) => se_esc(s.libelle)).join(" · ")}</div></div>` : ""; })()
      + (res.stocks.map((s) => `<div class="se-card se-v-stock">
          <div class="t">🚐 ${se_esc(s.libelle)}</div>
          <div class="plan">👤 ${se_esc(s.employe)}${s.employe_actif === false ? ` <b style="color:#b91c1c">(employé parti)</b>` : ""} · ${s.actif ? `chaque <b>${se_esc(s.jour)}</b> à ${se_esc(s.heure)} · prochaine le ${se_dt(s.prochaine)}` : `<span style="color:#c2410c">pas de jour fixé</span>`}</div>
          ${s.bilan_mois && s.bilan_mois.fiches ? `<div class="se-bilan">📊 Bilan du mois (${s.bilan_mois.fiches} fiche${s.bilan_mois.fiches > 1 ? "s" : ""}, ${s.bilan_mois.ecarts} écart${s.bilan_mois.ecarts > 1 ? "s" : ""}) · prix de revient : net <b class="${s.bilan_mois.revient.net < 0 ? "neg" : "pos"}">${se_argent(s.bilan_mois.revient.net)}</b>, manquants <b class="neg">${se_argent(-s.bilan_mois.revient.manquants)}</b>, surplus <b class="pos">${se_argent(s.bilan_mois.revient.surplus)}</b> · prix de vente : net <b class="${s.bilan_mois.vente.net < 0 ? "neg" : "pos"}">${se_argent(s.bilan_mois.vente.net)}</b>, manquants <b class="neg">${se_argent(-s.bilan_mois.vente.manquants)}</b>, surplus <b class="pos">${se_argent(s.bilan_mois.vente.surplus)}</b></div>` : ""}
          ${s.employe_actif === false ? `<div class="se-alerte">⚠️ Cet employé n’est plus actif : acceptez ou annulez sa fiche ci-dessous${s.actif ? `, et décochez « actif » sur son stock dans <a href="/app/config-stock-entrepot">⚙️ Réglages</a> pour arrêter les vérifications` : ""}.</div>` : ""}
          ${s.en_cours ? this.blocVerif(s) : `<button type="button" class="btn btn-default" data-commencer="${se_esc(s.entrepot)}">Compter maintenant</button>`}
          <div class="se-v-hist">${hist(s) || `<div class="se-note">Aucune vérification terminée.</div>`}</div>
        </div>`).join("") || `<div class="se-vide">Aucun stock d’employé.</div>`));
    $c.find("[data-planifier]").on("click", async () => {
      const r = (await frappe.call({ method: SE_API + "planifier_maintenant", freeze: true })).message || [];
      frappe.show_alert({ message: r.length ? `${r.length} vérification(s) ouverte(s) : ${r.map(se_esc).join(", ")}` : "Rien à ouvrir aujourd’hui (jour non prévu, ou déjà ouverte)", indicator: r.length ? "green" : "orange" }, 6);
      this.chargerVerif();
    });
    $c.find("[data-commencer]").on("click", async (e) => {
      const name = (await frappe.call({ method: SE_API + "commencer_verification", args: { entrepot: $(e.currentTarget).attr("data-commencer") }, freeze: true })).message;
      this.ouvrirComptage(name);
    });
    $c.find("[data-reprendre]").on("click", (e) => this.ouvrirComptage($(e.currentTarget).attr("data-reprendre")));
    $c.find("[data-annuler-carte]").on("click", (e) => {
      const name = $(e.currentTarget).attr("data-annuler-carte");
      frappe.prompt({ fieldtype: "Small Text", fieldname: "motif", label: "Motif (employé parti, fiche en double…)", reqd: 1 }, async (v) => {
        await frappe.call({ method: SE_API + "annuler_verification", args: { name, motif: v.motif }, freeze: true });
        frappe.show_alert({ message: `${name} annulée`, indicator: "orange" }, 4);
        this.chargerVerif(); this.chargerAttente();
      }, `✖️ Annuler ${name}`, "Annuler la fiche");
    });
    $c.on("click", "[data-enqueter]", async (e) => {
      e.stopPropagation();
      const name = $(e.currentTarget).attr("data-enqueter");
      try { await frappe.call({ method: "customization_app.enquete_ecarts.enqueter", args: { name }, freeze: true, freeze_message: "Enquête en cours (actions de l’employé, BL, brouillons, kits, relecture IA)…" }); }
      catch (err) { return; }
      frappe.show_alert({ message: "Enquête terminée", indicator: "green" }, 4);
      $c.find(`[data-det="${CSS.escape(name)}"]`).hide(); $c.find(`[data-detail="${CSS.escape(name)}"]`).trigger("click");
    });
    $c.find("[data-detail]").on("click", async (e) => {
      const name = $(e.currentTarget).attr("data-detail"), $d = $c.find(`[data-det="${CSS.escape(name)}"]`);
      if ($d.is(":visible")) { $d.hide(); return; }
      const d = (await frappe.call({ method: SE_API + "detail_verification", args: { name } })).message;
      const ec = d.lignes.filter((l) => l.ecart != null && Math.abs(l.ecart) > 1e-6);
      $d.html((ec.map((l) => `<div><b class="${l.ecart < 0 ? "neg" : "pos"}">${se_signe(l.ecart)}</b> ${se_esc(l.item_name || l.item_code)}
          <span class="se-note">(système ${se_q(l.qte_systeme)}, compté ${se_q(l.qte_comptee)}, revient ${se_argent(l.valeur_ecart)}, vente ${se_argent(l.valeur_vente)})${l.commentaire ? ` — ${se_esc(l.commentaire)}` : ""}</span>${l.analyse ? `<div class="se-note" style="margin-left:18px">🔎 ${se_esc(l.analyse)}</div>` : ""}${se_verdict(l)}</div>`).join("")
        || `<div class="pos">Aucun écart.</div>`) + (d.fiche.nb_ecarts ? `<div class="se-note" style="margin-top:4px"><b>Valeur des écarts :</b> prix de revient net ${se_esc(se_argent(d.fiche.valeur_ecarts))} (manquants ${se_esc(se_argent(-d.fiche.valeur_manquants))}) · prix de vente net ${se_esc(se_argent(d.fiche.valeur_ecarts_vente))} (manquants ${se_esc(se_argent(-d.fiche.valeur_manquants_vente))})</div>` : "") + (d.fiche.analyse ? `<div class="se-note" style="margin-top:4px"><b>Analyse :</b> ${se_esc(d.fiche.analyse)}</div>` : "") + se_enquete(d, res.peut_planifier) + `<div class="se-note">${se_lien("Verification Stock", d.fiche.name)}${d.fiche.tache_employe ? ` · ${se_lien("Tache de travail", d.fiche.tache_employe, "tâche employé")}` : ""}
          ${d.fiche.valide_employe_par ? ` · comptage ${se_esc(d.fiche.valide_employe_par)}` : ""}${d.fiche.valide_responsable_par ? ` · validé ${se_esc(d.fiche.valide_responsable_par)}` : ""}
          ${d.fiche.rapprochement ? ` · ${se_lien("Stock Reconciliation", d.fiche.rapprochement, "rapprochement " + d.fiche.rapprochement)}` : " · sans rapprochement (aucun écart)"}</div>`).show();
    });
  }

  /** La fiche ouverte d'un stock, selon son statut et ce que l'utilisateur peut y faire. */
  blocVerif(s) {
    const v = s.en_cours, a = v.actions || [];
    if (v.statut === "En cours") return v.photo
      ? `<div class="plan">📝 Comptage en cours du ${se_dt(v.date)} : ${v.nb_comptes}/${v.nb_lignes} comptés${v.renvois ? ` · renvoyé ${v.renvois}×` : ""}${v.nb_a_recompter ? ` · <b class="neg">${v.nb_a_recompter} à recompter</b>` : ""}</div>
         <button type="button" class="btn btn-primary" data-reprendre="${se_esc(v.name)}">${v.nb_a_recompter ? `🔁 Recompter ${v.nb_a_recompter} article(s)` : "Reprendre le comptage"}</button>`
      : `<div class="plan">📅 Vérification ${v.prevue ? "prévue le" : "du"} <b>${se_dt(v.date)}</b>${v.tache_employe ? " · tâches créées" : ""}</div>
         <button type="button" class="btn btn-primary" data-reprendre="${se_esc(v.name)}">Commencer le comptage</button>
         ${a.includes("annuler") ? `<button type="button" class="btn btn-default btn-sm" data-annuler-carte="${se_esc(v.name)}" title="Fiche jamais commencée : l’abandonner sans ouvrir le comptage">✖️ Annuler cette vérification</button>` : ""}`;
    if (v.statut === "À valider") return `<div class="plan">📝 Comptage du ${se_dt(v.date)} ${v.renvois ? "revu" : "terminé"} par ${se_esc(v.valide_employe_par)} : <b class="${v.nb_ecarts ? "neg" : "pos"}">${v.nb_ecarts} écart(s)</b>${v.nb_ecarts ? ` · ${se_argent(v.valeur_ecarts)}` : ""}</div>
         ${a.includes("valider") ? `<button type="button" class="btn btn-primary" data-reprendre="${se_esc(v.name)}">🔍 Vérifier et valider</button>`
           : `<div class="se-attente">⏳ À valider par un responsable magasin (autre que l’employé du stock)</div>`}`;
    if (v.statut === "À confirmer") return `<div class="plan">📝 Validé par ${se_esc(v.valide_responsable_par)}${v.nb_ajustes ? ` · <b class="neg">${v.nb_ajustes} quantité(s) ajustée(s)</b>` : " · sans changement"}</div>
         ${a.includes("confirmer") ? `<button type="button" class="btn btn-primary" data-reprendre="${se_esc(v.name)}">🔍 Voir et accepter</button>`
           : `<div class="se-attente">⏳ À accepter par ${se_esc(s.employe)} (employé du stock)</div>
              ${a.includes("confirmer_pour_employe") ? `<button type="button" class="btn btn-primary" data-reprendre="${se_esc(v.name)}">🔍 Voir et accepter à sa place</button>` : ""}`}`;
    return "";
  }

  /** Feuille d'une vérification : comptage (employé), validation / ajustement (responsable), confirmation (employé). */
  async ouvrirComptage(name) {
    this.comptage = name;
    this.$r.find("#se-vc-contenu").empty();
    this.$r.find("#se-v-contenu").show();
    const d = (await frappe.call({ method: SE_API + "detail_verification", args: { name } })).message;
    const $c = this.$r.find("#se-v-contenu"), statut = d.fiche.statut, a = d.fiche.actions || [];
    const mode = statut === "En cours" ? "comptage" : statut === "À valider" && a.includes("valider") ? "validation"
      : statut === "À confirmer" && a.includes("confirmer") ? "confirmation"
      : statut === "À confirmer" && a.includes("confirmer_pour_employe") ? "confirmation_pour" : "lecture";
    const fini = mode === "lecture" || mode === "confirmation_pour";
    const annuler = a.includes("annuler") ? `<button type="button" class="btn btn-default" data-annuler-verif title="Abandonner cette fiche : rien n’est rapproché">✖️ Annuler la fiche</button>` : "";
    const etat = { "À valider": "⏳ à valider par un responsable", "À confirmer": "⏳ à accepter par l’employé", "Terminée": "terminée" }[statut];
    const saisies = {};
    d.lignes.forEach((l) => { saisies[l.item_code] = { qte_comptee: l.qte_comptee, commentaire: l.commentaire || "" }; });
    const ligne = (l) => `<div class="se-c-ligne ${l.qte_comptee != null ? "fait" : ""}" data-item="${se_esc(l.item_code)}" data-cle="${se_esc(((l.item_name || "") + " " + l.item_code).toLowerCase())}">
        ${se_img(l.image)}
        <div class="txt"><div class="se-nom" style="font-size:13.5px">${se_esc(l.item_name || l.item_code)}</div>
          <div class="se-code">${se_esc(l.item_code)}${l.zones ? ` · 📍 ${se_esc(l.zones)}` : ""}</div>${l.a_recompter ? `<div class="se-alerte">⚠️ à recompter — ${se_esc(l.commentaire || "stock modifié")}</div>` : ""}${fini && l.verdict ? se_verdict(l) : ""}</div>
        <div class="sys">${se_q(l.qte_systeme)}${l.ajuste ? `<small style="display:block;color:#b45309;font-size:10.5px">employé : ${se_q(l.qte_employe)}</small>` : ""}</div>
        <input type="number" inputmode="decimal" step="any" class="form-control q" ${fini ? "disabled" : ""} style="${l.ajuste ? "border-color:#f59e0b;background:#fffbeb" : ""}" value="${l.qte_comptee == null ? "" : se_esc(l.qte_comptee)}" placeholder="?">
        <div class="ec ${l.ecart ? (l.ecart < 0 ? "neg" : "pos") : ""}">${l.ecart == null ? "" : se_signe(l.ecart)}</div>
      </div>`;
    $c.html(`<span class="se-retour" data-retour>← Vérifications</span>
      <div class="se-card">
        <div class="se-v-stock"><div class="t">📝 ${se_esc(this.libelle(d.fiche.entrepot))} — ${se_dt(d.fiche.date)} ${etat ? `<span class="se-badge">${etat}</span>` : ""}</div>
          ${mode === "comptage" ? `<div class="se-note">Quantités système photographiées à la première ouverture de cette feuille.</div>`
            : mode === "validation" ? `<div class="se-note">Comptage de <b>${se_esc(d.fiche.valide_employe_par)}</b> (${se_esc(d.fiche.valide_employe_le)}). Validez tel quel, corrigez une quantité (l’employé devra confirmer), ou renvoyez au comptage.<br>Quantités système actualisées à l’instant : un article qui a bougé depuis le comptage serait à recompter.</div>`
            : mode === "confirmation_pour" ? `<div class="se-note">Quantités validées par <b>${se_esc(d.fiche.valide_responsable_par)}</b>${d.fiche.nb_ajustes ? " (ajustées : surlignées, le comptage de l’employé en dessous)" : ""}. L’employé du stock n’a pas accepté : en tant que responsable magasin vous pouvez <b>accepter à sa place</b> (le rapprochement passe sur son stock, la fiche garde votre nom) ou <b>annuler la fiche</b> (rien n’est rapproché).</div>`
            : mode === "confirmation" ? `<div class="se-note">Quantités validées par <b>${se_esc(d.fiche.valide_responsable_par)}</b>${d.fiche.nb_ajustes ? " (ajustées : surlignées, votre comptage en dessous)" : ""}. D’accord : <b>acceptez</b>. Sinon corrigez la quantité : la fiche repart chez le responsable, qui a le dernier mot.</div>`
            : `<div class="se-note">${d.fiche.valide_employe_par ? `Comptage ${se_esc(d.fiche.valide_employe_par)}` : ""}${d.fiche.valide_responsable_par ? ` · validé par ${se_esc(d.fiche.valide_responsable_par)}` : ""}${d.fiche.rapprochement ? ` · ${se_lien("Stock Reconciliation", d.fiche.rapprochement, "rapprochement " + d.fiche.rapprochement)}` : ""}</div>`}
          ${d.fiche.nb_a_recompter ? `<div class="se-alerte">⚠️ ${d.fiche.nb_a_recompter} article(s) ont bougé depuis le comptage : leur comptage est effacé. Recomptez-les (en tête de liste), puis <b>Terminer le comptage</b> : ${se_esc(d.lignes.filter((l) => l.a_recompter).map((l) => l.item_name || l.item_code).join(", "))}</div>` : ""}
          ${d.fiche.note ? `<div class="se-note">${se_esc(d.fiche.note)}</div>` : ""}
          <div class="plan" id="se-c-bilan"></div></div>
        <input type="search" class="form-control se-saisie" id="se-c-filtre" placeholder="🔎 Filtrer un article…" style="margin-top:8px">
        <div class="se-c-tete"><span class="txt">Article</span><span class="sys">Système</span><span class="q">Compté</span><span class="ec">Écart</span></div>
        <div id="se-c-lignes">${[...d.lignes.filter((l) => l.a_recompter), ...d.lignes.filter((l) => !l.a_recompter)].map(ligne).join("")}</div>
        ${mode === "comptage" ? `<div class="se-c-barre">${annuler}<button type="button" class="btn btn-default" data-enregistrer>💾 Enregistrer</button>
          <button type="button" class="btn btn-primary" data-terminer>✅ Terminer le comptage</button></div>`
          : mode === "validation" ? `<div class="se-c-barre">${annuler}<button type="button" class="btn btn-default" data-renvoyer>↩ Renvoyer au comptage</button>
          <button type="button" class="btn btn-primary" data-valider>✅ Valider et rapprocher</button></div>`
          : mode === "confirmation" ? `<div class="se-c-barre">${annuler}<button type="button" class="btn btn-default" data-renvoyer>🔁 Tout recompter</button>
          <button type="button" class="btn btn-primary" data-confirmer>✅ Accepter</button></div>`
          : mode === "confirmation_pour" ? `<div class="se-c-barre">${annuler}<button type="button" class="btn btn-primary" data-accepter-pour>✅ Accepter pour l’employé</button></div>`
          : annuler ? `<div class="se-c-barre">${annuler}</div>` : ""}
      </div>`);
    const bilan = () => {
      let n = 0, e = 0, v = 0, pv = 0;
      d.lignes.forEach((l) => { const s = saisies[l.item_code]; if (s.qte_comptee == null || s.qte_comptee === "") return; n++;
        const ec = Math.round((+s.qte_comptee - l.qte_systeme) * 1e6) / 1e6; if (ec) { e++; v += ec * l.taux; pv += ec * (l.prix_vente || 0); } });
      $c.find("#se-c-bilan").html(`${n}/${d.lignes.length} comptés · <b class="${e ? "neg" : "pos"}">${e} écart(s)</b>${e ? ` · revient ${se_argent(v)} · vente ${se_argent(pv)}` : ""}`);
    };
    bilan();
    $c.find("[data-retour]").on("click", () => this.chargerVerif());
    $c.find("#se-c-filtre").on("input", (e) => { const q = (e.currentTarget.value || "").toLowerCase().trim();
      $c.find(".se-c-ligne").each((_, el) => $(el).toggle(!q || ($(el).attr("data-cle") || "").includes(q))); });
    $c.find("input.q").on("input", (e) => {
      const $l = $(e.currentTarget).closest(".se-c-ligne"), code = $l.attr("data-item"), l = d.lignes.find((x) => x.item_code === code);
      const v = String(e.currentTarget.value).replace(",", ".");
      saisies[code].qte_comptee = v === "" ? null : +v;
      const ec = v === "" ? null : Math.round((+v - l.qte_systeme) * 1e6) / 1e6;
      $l.toggleClass("fait", v !== "").find(".ec").text(ec == null ? "" : se_signe(ec)).attr("class", "ec " + (ec ? (ec < 0 ? "neg" : "pos") : ""));
      bilan();
    });
    const comptes = () => JSON.stringify(saisies);
    $c.find("[data-enregistrer]").on("click", async () => {
      await frappe.call({ method: SE_API + "enregistrer_verification", args: { name, comptes: comptes() }, freeze: true });
      frappe.show_alert({ message: "Comptage enregistré — vous pourrez reprendre", indicator: "green" }, 3);
    });
    const retour = () => { this.comptage = null; this.chargerVerif(); this.chargerAttente(); };
    $c.find("[data-terminer]").on("click", () => {
      const n = Object.values(saisies).filter((s) => s.qte_comptee != null && s.qte_comptee !== "").length;
      frappe.confirm(`Terminer le comptage avec <b>${n}</b> article(s) compté(s) sur ${d.lignes.length} ?<br>Les écarts seront figés et soumis à la validation d’un responsable magasin ; le rapprochement de stock se fera à sa validation.`, async () => {
        const r = (await frappe.call({ method: SE_API + "terminer_verification", args: { name, comptes: comptes() }, freeze: true })).message;
        frappe.msgprint({ title: "Comptage terminé — à valider", indicator: r.nb_ecarts ? "orange" : "green",
          message: `${r.nb_comptes} article(s) comptés, <b>${r.nb_ecarts} écart(s)</b>${r.nb_ecarts ? ` · valeur nette ${se_esc(se_argent(r.valeur_ecarts))} · manquants ${se_esc(se_argent(r.valeur_manquants))}` : ""}<br>Un responsable magasin doit maintenant valider.` });
        retour();
      });
    });
    $c.find("[data-valider]").on("click", () => {
      const changes = d.lignes.filter((l) => { const s = saisies[l.item_code]; const q = s.qte_comptee === "" ? null : s.qte_comptee; return (q == null) !== (l.qte_comptee == null) || (q != null && Math.abs(q - l.qte_comptee) > 1e-6); }).length;
      const e = Object.values(saisies).filter((s) => s.qte_comptee != null && s.qte_comptee !== "").length;
      const ecarts = d.lignes.filter((l) => { const s = saisies[l.item_code]; return s.qte_comptee != null && s.qte_comptee !== "" && Math.abs(+s.qte_comptee - l.qte_systeme) > 1e-6; }).length;
      frappe.confirm(`Valider ${changes ? `avec <b>${changes}</b> quantité(s) corrigée(s)` : `le comptage (${e} article(s))`} ?<br>L’employé devra accepter ces quantités ; ${ecarts ? `un <b>rapprochement de stock</b> alignera alors ${ecarts} article(s).` : "aucun écart : pas de rapprochement."}`, async () => {
        const r = (await frappe.call({ method: SE_API + "valider_verification", args: changes ? { name, comptes: comptes() } : { name }, freeze: true })).message;
        if (r.renvoye) { frappe.msgprint({ title: "À recompter", indicator: "orange", message: `${r.a_recompter.length} article(s) ont bougé depuis le comptage : leur comptage est effacé et la fiche repart chez l’employé.<br>${r.a_recompter.map(se_esc).join(", ")}` }); retour(); return; }
        frappe.msgprint({ title: "Validé — à accepter par l’employé", indicator: "green",
          message: `${r.ajustes.length ? r.ajustes.map(se_esc).join("<br>") + "<br>" : "Aucune quantité changée.<br>"}L’employé du stock doit maintenant accepter ces quantités ; le rapprochement sera passé à son accord.` });
        retour();
      });
    });
    $c.find("[data-confirmer]").on("click", () => {
      const changes = d.lignes.filter((l) => { const s = saisies[l.item_code]; const q = s.qte_comptee === "" ? null : s.qte_comptee; return (q == null) !== (l.qte_comptee == null) || (q != null && Math.abs(q - l.qte_comptee) > 1e-6); }).length;
      frappe.confirm(changes
        ? `Vous avez changé <b>${changes}</b> quantité(s) : la fiche repart chez le responsable magasin pour revalidation. Continuer ?`
        : `D’accord avec les quantités validées ? Le rapprochement de stock sera passé sur votre stock.`, async () => {
        const r = (await frappe.call({ method: SE_API + "confirmer_verification", args: changes ? { name, comptes: comptes() } : { name }, freeze: true })).message;
        if (r.renvoye) { frappe.msgprint({ title: "À recompter", indicator: "orange", message: `${r.a_recompter.length} article(s) ont bougé depuis votre comptage : recomptez-les (lignes marquées) puis terminez à nouveau.` }); retour(); return; }
        if (r.statut === "À valider") { frappe.msgprint({ title: "Renvoyé au responsable — à valider", indicator: "orange", message: `${r.changes.map(se_esc).join("<br>")}<br>Le responsable magasin doit revalider, puis vous accepterez.` }); retour(); return; }
        frappe.msgprint({ title: "Vérification terminée", indicator: "green", message: r.rapprochement ? `Validation mutuelle acquise. Rapprochement ${se_lien("Stock Reconciliation", r.rapprochement)} passé.` : "Validation mutuelle acquise. Aucun écart : pas de rapprochement." });
        retour();
      });
    });
    $c.find("[data-accepter-pour]").on("click", () => {
      frappe.confirm(`Accepter les quantités validées <b>à la place de l’employé du stock</b> ?<br>Le rapprochement de stock sera passé sur son stock et la fiche gardera la trace de votre acceptation.`, async () => {
        const r = (await frappe.call({ method: SE_API + "confirmer_verification", args: { name, pour_employe: 1 }, freeze: true })).message;
        if (r.renvoye) { frappe.msgprint({ title: "À recompter", indicator: "orange", message: `${r.a_recompter.length} article(s) ont bougé depuis le comptage : leur comptage est effacé et la fiche repasse en comptage.<br>${r.a_recompter.map(se_esc).join(", ")}` }); retour(); return; }
        frappe.msgprint({ title: "Vérification terminée", indicator: "green", message: r.rapprochement ? `Acceptée pour l’employé. Rapprochement ${se_lien("Stock Reconciliation", r.rapprochement)} passé.` : "Acceptée pour l’employé. Aucun écart : pas de rapprochement." });
        retour();
      });
    });
    $c.find("[data-annuler-verif]").on("click", () => {
      frappe.prompt({ fieldtype: "Small Text", fieldname: "motif", label: "Motif (employé parti, fiche en double…)", reqd: 1 }, async (v) => {
        await frappe.call({ method: SE_API + "annuler_verification", args: { name, motif: v.motif }, freeze: true });
        frappe.show_alert({ message: `${name} annulée`, indicator: "orange" }, 4);
        retour();
      }, `✖️ Annuler ${name}`, "Annuler la fiche");
    });
    $c.find("[data-renvoyer]").on("click", () => {
      frappe.prompt({ fieldtype: "Small Text", fieldname: "motif", label: "Motif (facultatif)" }, async (v) => {
        await frappe.call({ method: SE_API + "renvoyer_verification", args: { name, motif: v.motif || null }, freeze: true });
        frappe.show_alert({ message: "Fiche renvoyée au comptage", indicator: "orange" }, 4);
        retour();
      }, mode === "confirmation" ? "Recompter" : "Renvoyer au comptage", "Confirmer");
    });
  }

  validerZero(choisies, nApports, nRetours) {
    const res = this.zero, m = se_esc(this.libelle(res.magasin)), cible = se_esc(this.libelle(res.entrepot));
    frappe.confirm(`Remettre <b>${cible}</b> à zéro sur ${choisies.length} article(s) ?<br>`
      + (nApports ? `• un transfert ${m} → ${cible} (${nApports} article(s))<br>` : "")
      + (nRetours ? `• un transfert ${cible} → ${m} (${nRetours} article(s))<br>` : "")
      + `L’écart restera sur ${m}.`, async () => {
      const r = (await frappe.call({ method: SE_API + "remettre_a_zero", freeze: true, freeze_message: "Remise à zéro…",
        args: { entrepot: res.entrepot, items: choisies.map((l) => l.item_code) } })).message;
      frappe.msgprint({ title: "Remise à zéro faite", indicator: "green",
        message: `${r.ecritures.map((n) => se_lien("Stock Entry", n)).join("<br>")}`
          + (r.restant.length ? `<br><br>⚠️ Encore non nul (a bougé pendant l’opération ?) : ${r.restant.map(se_esc).join(", ")}` : "") });
      this.ouvrirZero(res.entrepot);
    });
  }

  // ── Retours du magasin ──────────────────────────────────────────────────
  initRetours() {
    this.$r.find(".se-onglets").addClass("se-avec-retours");
    this.$r.find('[data-onglet="retours"]').show();
    this.modeRetour = this.ctx.bureau ? "suivi" : "nouveau";
    const r = this.$r.find("#se-retours");
    if (!this.ctx.recevoir) r.find(".se-sous-onglets").remove();   // l'avoir sans la réception : le suivi seul
    r.on("click", "[data-mode]", (e) => {
      this.modeRetour = e.currentTarget.dataset.mode;
      this.ouvrirRetours();
    });
    let attente;
    r.find("#se-r-chercher").on("input", () => {
      clearTimeout(attente);
      this.jetons.livraisons++;
      r.find("#se-r-bls").empty();
      attente = setTimeout(() => this.chercherLivraisons(), 300);
    });
    r.find("#se-r-filtre, #se-r-etat").on("input change", () => this.peindreSuivi());
    r.find("#se-r-periode").on("change", () => this.chargerSuivi());
    this.jetons.livraisons = this.jetons.suivi = 0;
  }

  ouvrirRetours() {
    if (!this.ctx.retours) return;
    const r = this.$r.find("#se-retours"), suivi = this.modeRetour === "suivi";
    r.find("[data-mode]").each((_, el) => {
      const actif = el.dataset.mode === this.modeRetour;
      $(el).toggleClass("on", actif).attr("aria-pressed", String(actif));
    });
    r.find("#se-r-nouveau").toggle(!suivi);
    r.find("#se-r-suivi").toggle(suivi);
    const charge = this.chargerSuivi(!suivi);
    if (!suivi && !r.find("#se-r-choix").children().length) this.chercherLivraisons();
    return charge;
  }

  async chercherLivraisons() {
    const jeton = ++this.jetons.livraisons;
    const $zone = this.$r.find("#se-r-bls"), texte = this.$r.find("#se-r-chercher").val().trim();
    if (!texte) {
      $zone.html('<div class="se-info">Cherchez la livraison d’origine. Un retour concerne un seul BL.</div>');
      return;
    }
    $zone.html('<div class="se-info">Recherche…</div>');
    try {
      const { message } = await frappe.call({ method: SE_RETOURS + "rechercher", args: { texte } });
      if (jeton !== this.jetons.livraisons) return;
      $zone.html(message.map((b, i) => this.carteLivraison(b, i)).join("") ||
        '<div class="se-vide">Aucun BL avec des articles à rendre.</div>');
      $zone.find("[data-livraison]").on("click", (e) => this.choisirLivraison(message[e.currentTarget.dataset.livraison]));
    } catch (err) {
      if (jeton === this.jetons.livraisons) $zone.text("Recherche interrompue. Relancez la recherche.");
    }
  }

  carteLivraison(b, i) {
    const lien = se_lien("Delivery Note", b.name);
    const action = b.brouillon ? `Retour en brouillon · ${se_lien("Delivery Note", b.brouillon)}`
      : b.echange ? `Échange · ${se_lien("Delivery Note", b.name, "Ouvrir la fiche du BL")}`
      : b.colis ? 'Colis Aramex · <a class="se-lien" href="/app/livraison-aramex">Retour reçu avec photo</a>'
      : `<button type="button" class="btn btn-default btn-block" data-livraison="${i}">Choisir les articles</button>`;
    return `<div class="se-card"><b>${se_esc(b.client)}</b> · ${se_esc(frappe.datetime.str_to_user(b.date))}
      <div class="se-info">${lien} · ${se_esc(b.commandes.join(", ") || "Sans commande")}</div>
      <details><summary>${b.lignes.length} ligne(s) à rendre</summary>
      ${b.lignes.map((l) => `<div class="se-z-ligne">${se_img(l.image)}<div style="flex:1;min-width:0">
        <b>${se_q_stock(l.maximum)} ×</b> ${se_esc(l.item_name || l.item_code)}
        <div class="se-code">${se_esc(l.item_code)}</div></div></div>`).join("")}</details>
      ${action}</div>`;
  }

  choisirLivraison(b) {
    const $zone = this.$r.find("#se-r-choix");
    this.$r.find("#se-r-chercher, #se-r-bls").hide();
    const libres = b.lignes.some((l) => !l.impose);
    const impose = b.lignes.find((l) => l.impose);
    const options = this.ctx.entrepots.map((w) =>
      `<option value="${se_esc(w.name)}" ${w.name === this.ctx.magasin ? "selected" : ""}>${se_esc(w.libelle)}</option>`);
    $zone.html(`<div class="se-card">
      <button type="button" class="btn btn-default btn-sm" data-changer>← Changer de BL</button>
      <p><b>${se_esc(b.client)}</b> · ${se_esc([b.name, ...b.commandes].join(" · "))}</p>
      ${b.lignes.map((l, i) => `<div class="se-r-ligne">
        <label><input type="checkbox" data-index="${i}">${se_img(l.image)}<span><b>${se_esc(l.item_name || l.item_code)}</b>
        <div class="se-note">${se_esc(l.item_code)}${b.commandes.length > 1 || !l.against_sales_order ? " · " + se_esc(l.against_sales_order || "Sans commande") : ""}</div>
        <div class="se-note">Reste ${se_q_stock(l.maximum)} ${se_esc(l.uom)}${l.ensemble ? " · Ensemble entier" : ""}
        ${l.impose ? " · " + se_esc(l.impose) : ""}</div></span></label>
        <input aria-label="Quantité de ${se_esc(l.item_code)}" class="form-control se-r-qte" inputmode="decimal"
          disabled value="${String(l.maximum).replace(".", ",")}"></div>`).join("")}
      ${impose ? `<p>Commande Aramex · le retour rentre au Magasin
        <b>${se_esc(impose.impose)}</b>. Pour un article défectueux, utilisez ensuite « Transfert ».</p>` : ""}
      ${libres ? `<label for="se-r-arrivee">Entrepôt d’arrivée${impose ? " hors Aramex" : ""}</label>
        <select class="form-control se-saisie" id="se-r-arrivee">${options.join("")}</select>` : ""}
      <label for="se-r-note">Note facultative</label>
      <textarea class="form-control se-saisie" id="se-r-note" rows="2"></textarea>
      <button type="button" class="btn btn-primary btn-block" data-resumer disabled>Voir le récapitulatif</button></div>`);
    $zone.find("[data-changer]").on("click", () => this.quitterLivraison());
    $zone.find("[data-index]").on("change", (e) => {
      $(e.currentTarget).closest(".se-r-ligne").find(".se-r-qte").prop("disabled", !e.currentTarget.checked);
      $zone.find("[data-resumer]").prop("disabled", !$zone.find(":checked[data-index]").length);
    });
    $zone.find("[data-resumer]").on("click", () => {
      const selection = $zone.find(":checked[data-index]").toArray().map((el) => ({
        article: b.lignes[el.dataset.index],
        qty: Number($(el).closest(".se-r-ligne").find(".se-r-qte").val().trim().replace(",", ".")),
      }));
      this.resumerRetour(b, selection, $zone.find("#se-r-arrivee").val(), $zone.find("#se-r-note").val().trim());
    });
  }

  quitterLivraison() {
    this.$r.find("#se-r-choix").empty();
    this.$r.find("#se-r-chercher, #se-r-bls").show();
    this.chercherLivraisons();
  }

  resumerRetour(b, selection, entrepot, note) {
    const lignes = [], detail = [];
    for (const { article: l, qty } of selection) {
      if (!(qty > 0 && qty <= l.maximum) || (l.ensemble && !Number.isInteger(qty))) {
        frappe.msgprint(`${se_esc(l.item_code)} · quantité attendue ${l.ensemble ? "entière " : ""}entre 0 et ${se_q_stock(l.maximum)}, hors zéro.`);
        return;
      }
      lignes.push({ dn_detail: l.name, qty });
      detail.push(`<div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">${se_img(l.image)}<div style="min-width:0">
        <b>${se_q_stock(qty)} ${se_esc(l.uom)}</b> · ${se_esc(l.item_name || l.item_code)} → ${se_esc(l.impose || entrepot)}</div></div>`);
    }
    const args = { bl: b.name, version: b.version, lignes, entrepot, note };
    frappe.confirm(`<b>${se_esc(b.client)}</b> · ${se_esc(b.name)}<br><br>${detail.join("")}
      ${note ? "<br>" + se_esc(note) : ""}<br><br>Un BL de retour sera validé. ${this.ctx.bureau ? "Vous réglez le client juste après." : "Le client est réglé ensuite, par un autre employé."}`,
      async () => {
        if (this.validationRetour) return;
        this.validationRetour = true;
        try {
          const { message } = await frappe.call({ method: SE_RETOURS + "valider", args, freeze: true });
          if (!message) return;
          this.$r.find("#se-r-chercher, #se-r-filtre, #se-r-etat").val("");
          this.quitterLivraison();
          this.modeRetour = "suivi";
          frappe.show_alert({ indicator: "green", message: `Retour validé · ${se_esc(message.name)}` });
          await this.ouvrirRetours();
          // Qui a les deux droits enchaîne ; un BL de plusieurs commandes se règle commande par commande, dans la liste.
          const parts = (this.retours || []).filter((r) => r.name === message.name);
          if (parts.length === 1) this.reglerRetour(parts[0]);
        } finally { this.validationRetour = false; }
      }, null, "Valider le retour", "Modifier");
  }

  async chargerSuivi(compteur = false) {
    if (!this.ctx.retours || (compteur && !this.ctx.bureau)) return;
    const jeton = ++this.jetons.suivi, $liste = this.$r.find("#se-r-liste");
    if (!compteur) {
      this.retours = [];
      $liste.text("Chargement…");
    }
    try {
      const { message } = await frappe.call({ method: SE_RETOURS + "suivi",
        args: { historique: this.$r.find("#se-r-periode").val(), compteur: Number(compteur) } });
      if (jeton !== this.jetons.suivi) return;
      this.$r.find("#se-r-badge").text(message.a_faire || "").toggle(this.ctx.bureau && !!message.a_faire);
      if (compteur) return;
      this.retours = message.retours;
      this.peindreSuivi();
    } catch (err) {
      if (!compteur && jeton === this.jetons.suivi) $liste.text("Impossible de charger le suivi. Rouvrez l’onglet.");
    }
  }

  peindreSuivi() {
    const etat = this.$r.find("#se-r-etat").val();
    const texte = this.$r.find("#se-r-filtre").val().trim().toLowerCase();
    const resultat = (this.retours || []).filter((r) => {
      if (etat && etat !== r.etat) return false;
      return [r.client, r.commande, r.name, r.bl_rendu, r.articles,
        ...r.avoirs.map((a) => a.journal_entry)].join(" ").toLowerCase().includes(texte);
    });
    const $liste = this.$r.find("#se-r-liste");
    $liste.html(resultat.map((r, i) => this.carteRetour(r, i)).join("") ||
      '<div class="se-vide">Aucun retour pour cette recherche et cette période.</div>');
    $liste.find("[data-defaire]").on("click", (e) => this.defaireReglement(resultat[e.currentTarget.dataset.defaire]));
    $liste.find("[data-regler]").on("click", (e) => this.reglerRetour(resultat[e.currentTarget.dataset.regler]));
  }

  carteRetour(r, i) {
    const aRegler = r.etat === "À régler";
    // L'écriture ne s'ouvre qu'avec un droit comptable : sinon son numéro, sans lien vers un refus.
    const ecriture = (nom) => (frappe.model.can_read("Journal Entry") ? se_lien("Journal Entry", nom) : se_esc(nom));
    const journal = (a) => `${ecriture(a.journal_entry)} · ${se_montant(a.montant)}`;
    return `<div class="se-card ${aRegler ? "se-r-action" : ""}">
      <b>${se_esc(r.client)}</b> · ${se_esc(frappe.datetime.str_to_user(r.date))}
      <div class="se-info">${se_lien("Delivery Note", r.name)}${r.commande ? " · " + se_lien("Sales Order", r.commande) : ""}</div>
      <div class="se-r-etat">${se_esc(r.etat)}${aRegler ? ` · ${se_montant(r.a_regler)}` : r.attend ? ` · ${se_montant(r.attend)}` : ""}</div>
      ${r.attend ? `<div>⏳ ${aRegler ? `Puis <b>${se_montant(r.attend)}</b> à l’encaissement du chèque ou de la traite.` : "Vente payée par un chèque ou une traite : à régler dès l’encaissement."}</div>` : ""}
      ${r.raison ? `<div>${se_esc(r.raison)}</div>` : ""}
      ${r.dette_diminuee ? `<div>Dette diminuée de <b>${se_montant(r.dette_diminuee)}</b></div>` : ""}
      ${r.avoir ? `<div>Avoir de <b>${se_montant(r.avoir)}</b></div>` : ""}
      ${r.verification ? `<div>${{ "À vérifier": "⏳ Articles à vérifier par le magasinier", Conforme: `✅ Articles vérifiés par ${se_esc(r.verification.par)}`,
        "Écart": `<b class="neg">⚠️ Écart relevé par ${se_esc(r.verification.par)}</b> · ${se_esc(r.verification.note)}` }[r.verification.etat] || ""}</div>` : ""}
      ${(r.factures || []).length ? `<div class="se-note">⚠ Facture ${r.factures.map((f) => se_esc(f.numero || f.name)).join(", ")} : à signaler au comptable</div>` : ""}
      <details><summary>Articles rendus · ${se_montant(r.rendu)}</summary>
        ${se_esc(r.articles)}
        ${r.bl_rendu ? `<div>BL livré · ${se_lien("Delivery Note", r.bl_rendu)}</div>` : ""}
        ${r.avoirs.map((a) => `<div>Écriture · ${journal(a)}</div>`).join("")}
        ${this.reglementDefaisable(r) ? `<button type="button" class="btn btn-default btn-sm" data-defaire="${i}">Annuler ce règlement</button>` : ""}
      </details>
      ${r.libres.length ? `<div class="se-note">Avoirs sans retour lié à vérifier · ${r.libres.map(journal).join(", ")}</div>` : ""}
      ${aRegler && this.ctx.bureau ? `<button type="button" class="btn btn-primary btn-block" data-regler="${i}">Régler le retour</button>` : ""}
    </div>`;
  }

  /** Direction seule, et seulement un règlement fait par cette fenêtre : le serveur sait alors quoi remettre. */
  reglementDefaisable(r) {
    return frappe.user.has_role("Accounts Manager") && r.avoirs.find((a) => a.dette_diminuee !== undefined);
  }

  defaireReglement(r) {
    const a = this.reglementDefaisable(r);
    if (!a) return;
    aqua.annuler_reglement(a.journal_entry, `<b>${se_esc(r.client)}</b> · ${se_esc(r.name)}<br>
      ${r.dette_diminuee ? `Sa dette remonte de ${se_montant(r.dette_diminuee)}.<br>` : ""}
      ${r.avoir ? `Son avoir de ${se_montant(r.avoir)} disparaît.<br>` : ""}`, () => this.chargerSuivi());
  }

  /** Dette du client d'abord, avoir pour le reste : la même fenêtre que sur la commande (reglement_retour.js). */
  reglerRetour(r) {
    if (!this.ctx.bureau || !r || r.etat !== "À régler") return;
    aqua.regler_retour({ commande: r.commande, bl_retour: r.name, apres: () => this.chargerSuivi() });
  }

  // ── BL du Magasin : approbation par le magasinier principal, sorties exceptionnelles ───────
  /** Pastille de l'onglet : BL à approuver (+ sorties à vérifier et écarts pour le magasinier principal). */
  async majBadgeBL() {
    if (this.ctx.sous_traitant) return;
    try {
      const e = (await frappe.call({ method: SE_BL + "etat" })).message;
      const n = e.a_approuver.length + e.a_verifier.length + e.ecarts.length;
      this.$r.find("#se-b-badge").toggle(!!n).text(n);
    } catch (err) { /* champs absents (patch non joué) : pas de pastille */ }
  }

  async chargerBL() {
    const jeton = (this.jetons.bl = (this.jetons.bl || 0) + 1);
    let e;
    try { e = (await frappe.call({ method: SE_BL + "etat" })).message; }
    catch (err) { this.$r.find("#se-b-contenu").html(`<div class="se-vide">Onglet indisponible : lancer la migration (patch ensure_sorties_magasin).</div>`); return; }
    if (jeton !== this.jetons.bl || this.onglet !== "bl") return;
    const $c = this.$r.find("#se-b-contenu"), P = e.principal;
    const n = e.a_approuver.length + e.a_verifier.length + e.ecarts.length;
    this.$r.find("#se-b-badge").toggle(!!n).text(n);
    // Stock de l'entrepôt de sortie par article suivi : BL en attente = « stock N → N−q » ; BL validé = « stock après : N ».
    const stock = (b, l) => !l.suivi || l.stock == null ? "" : b.docstatus === 1
      ? `<small class="st ${l.stock < 0 ? "neg" : ""}">stock après : <b>${se_q(l.stock)}</b></small>`
      : `<small class="st ${l.stock - l.qte < 0 ? "neg" : ""}">stock ${se_q(l.stock)} → <b>${se_q(l.stock - l.qte)}</b></small>`;
    const lignes = (b) => b.lignes.map((l) => `<div class="se-b-ligne">${se_img(l.image)}<div style="min-width:0"><div class="se-nom">${se_esc(l.item_name || l.item_code)}</div><div class="se-code">${se_esc(l.item_code)}</div></div>
        <span class="q">${b.retour ? "+" : ""}${se_q(l.qte)}<small> ${se_esc(l.uom || "")}</small></span><span class="w">${se_esc(se_court(l.entrepot || ""))}${stock(b, l)}</span></div>`).join("");
    // Échange : la pièce reprise RENTRE en stock (BL retour créé à l'approbation) — affichée sous les lignes, en vert.
    const reprises = (b) => (b.reprises || []).map((r) => `<div class="se-b-ligne reprise">${se_img(r.image)}<div style="min-width:0"><div class="se-nom">↩️ ${se_esc(r.item_name || r.item_code)}</div><div class="se-code">${se_esc(r.item_code)} · pièce reprise, rentre en stock</div></div>
        <span class="q">+${se_q(r.qte)}<small> ${se_esc(r.uom || "")}</small></span><span class="w">${se_esc(se_court(r.entrepot || ""))}${r.suivi && r.stock != null ? `<small class="st">stock ${se_q(r.stock)} → <b>${se_q(r.stock + r.qte)}</b></small>` : ""}</span></div>`).join("");
    const entete = (b, extra) => `<div class="t">${b.retour ? "↩️ Retour" : "🧾"} ${se_lien("Delivery Note", b.name)} — ${se_esc(b.client)}</div>
        <div class="d">${b.commande ? `${se_lien("Sales Order", b.commande, "commande " + b.commande)} · ` : ""}${b.retour ? "enregistré" : "créé"} par ${se_esc(b.par || "")} le ${se_esc(b.creation || "")}${b.livre_par ? ` · livré par ${se_esc(b.livre_par)}` : ""}${b.remarque ? ` · ${se_esc(b.remarque)}` : ""}${extra || ""}</div>`;
    const tag = (b) => b.verification === "À vérifier" ? `<span class="se-b-tag v">⏳ à vérifier</span>` : b.verification === "Conforme" ? `<span class="se-b-tag c">✅ conforme</span>` : b.verification === "Écart" ? `<span class="se-b-tag e">⚠️ écart</span>` : "";
    const vieux = (b) => (b.age_h != null && b.age_h > 24 ? ` · <b class="neg">depuis ${Math.round(b.age_h / 24)} j</b>` : "");
    // Jaune = la commande a encore une tâche ouverte à venir (pas urgent) ; rouge = rien de prévu ou tâche passée.
    const futur = (b) => b.tache_future ? ` · <b style="color:#b45309">📅 tâche ${se_esc(b.tache_future.type || "")} le ${se_esc(b.tache_future.quand)}${b.tache_future.employe ? ` (${se_esc(b.tache_future.employe)})` : ""}</b>` : "";
    const approuver = e.a_approuver.map((b) => `<div class="se-b-carte attente ${b.tache_future ? "futur" : ""}" data-bl="${se_esc(b.name)}">${entete(b, (b.tache_future ? futur(b) : vieux(b)))}${lignes(b)}${reprises(b)}
        <div class="se-b-actions">${P ? `<button type="button" class="btn btn-primary btn-sm" data-approuver="${se_esc(b.name)}">✅ Approuver la sortie</button>
          <button type="button" class="btn btn-default btn-sm" data-rejeter="${se_esc(b.name)}">✖️ Rejeter</button>`
          : `<button type="button" class="btn btn-warning btn-sm" data-exceptionnelle="${se_esc(b.name)}">⚠️ Sortie exceptionnelle (magasinier absent)</button>`}</div></div>`).join("");
    // Retour fait par un autre : le stock est déjà rentré, le magasinier compte. Personne ne vérifie son propre retour.
    const sien = (b) => b.retour && !e.titulaire && b.sorti_par_user === frappe.session.user;
    const verifier = e.a_verifier.map((b) => sien(b) ? `<div class="se-b-carte verif">${entete(b, ` · <b>votre retour</b>${vieux(b)}`)}${lignes(b)}
        <div class="se-note">⏳ ${se_esc(e.titulaires.join(", "))} doit compter ces articles.</div></div>` : `<div class="se-b-carte verif">${entete(b, `${b.retour ? "" : ` · <b>sorti par ${se_esc(b.sorti_par || "")} le ${se_esc(b.sorti_le || "")}</b>`}${vieux(b)}${b.note ? `<br>📝 ${se_esc(b.note)}` : ""}`)}${lignes(b)}
        ${b.retour ? `<div class="se-note">Comptez les articles reçus. Il en manque, ou un article est abîmé ? Appuyez sur « Écart ».</div>` : ""}
        <div class="se-b-actions"><button type="button" class="btn btn-primary btn-sm" data-conforme="${se_esc(b.name)}">✅ Conforme</button>
          <button type="button" class="btn btn-danger btn-sm" data-ecart="${se_esc(b.name)}">⚠️ Écart constaté</button></div></div>`).join("");
    const ecarts = e.ecarts.map((b) => `<div class="se-b-carte ecart">${entete(b, `${b.retour ? "" : ` · sorti par ${se_esc(b.sorti_par || "")} le ${se_esc(b.sorti_le || "")}`} · écart relevé par ${se_esc(b.verifie_par || "")} le ${se_esc(b.verifie_le || "")}<br>📝 ${se_esc(b.note || "")}`)}${lignes(b)}
        ${b.retour ? `<div class="se-note">Pour corriger : « Annuler ce règlement » dans le suivi des retours, annuler le BL de retour, puis refaire le retour avec la bonne quantité.</div>` : ""}
        <div class="se-b-actions"><button type="button" class="btn btn-default btn-sm" data-regle="${se_esc(b.name)}">✅ Écart réglé</button></div></div>`).join("");
    const histo = (liste) => liste.map((b) => `<div class="se-v-h" style="cursor:default"><span class="d">${se_esc(b.sorti_le || b.creation || "")}</span>
        <span class="n">${tag(b) || `<span class="se-b-tag c">✅ approuvé</span>`} ${b.retour ? "↩️ " : ""}${se_lien("Delivery Note", b.name)} · ${se_esc(b.client)} · ${b.nb} art.${b.sorti_par ? ` · ${se_esc(b.sorti_par)}` : ""}${b.verifie_par ? ` · vérifié par ${se_esc(b.verifie_par)}` : ""}${b.note ? `<div class="se-note">📝 ${se_esc(b.note)}</div>` : ""}</span></div>`).join("");
    $c.html(`<div class="se-card se-v-stock"><div class="t">🧾 BL du Magasin</div>
        <div class="plan">${P ? `Vous êtes <b>magasinier principal</b> : vous seul approuvez les sorties du Magasin. En votre absence, un employé peut faire une <b>sortie exceptionnelle</b> : elle est tracée ici pour votre vérification.`
          : `Les BL contenant des articles du Magasin attendent l’approbation du magasinier principal (${se_esc((e.principaux || []).join(", "))}). S’il est absent, vous pouvez faire une <b>sortie exceptionnelle</b> : le stock sort, et la sortie sera vérifiée à son retour.`}</div></div>
      <div class="se-titre">📥 À approuver (${e.a_approuver.length})</div>
      ${approuver || `<div class="se-vide">Aucun BL en attente.</div>`}
      ${P ? `<div class="se-titre">⚠️ Sorties exceptionnelles et retours à vérifier (${e.a_verifier.length})</div>${verifier || `<div class="se-vide">Rien à vérifier.</div>`}
        ${e.ecarts.length ? `<div class="se-titre">❗ Écarts à régler (${e.ecarts.length})</div>${ecarts}` : ""}
        <div class="se-titre">🕘 Dernières sorties et retours vérifiés</div><div class="se-card">${histo(e.historique) || `<div class="se-note">Aucune.</div>`}</div>`
        : `<div class="se-titre">🕘 Mes sorties exceptionnelles et mes retours</div><div class="se-card">${histo(e.miennes) || `<div class="se-note">Aucune.</div>`}</div>`}`);
    const geste = async (method, args, confirmation, apres) => {
      const faire = async () => { try { await frappe.call({ method: SE_BL + method, args, freeze: true }); frappe.show_alert({ message: apres, indicator: "green" }, 4); } finally { this.chargerBL(); } };
      confirmation ? frappe.confirm(confirmation, faire) : faire();
    };
    $c.find("[data-approuver]").on("click", (ev) => { const name = $(ev.currentTarget).attr("data-approuver"); const b = e.a_approuver.find((x) => x.name === name);
      if (b && (b.reprises || []).length) return this.confirmerEchange(b, (choix) => geste("approuver", { name, confirme_echange: 1, ...choix }, null, `${name} approuvé — pièce reprise en stock`));
      geste("approuver", { name }, `Approuver la sortie du Magasin pour <b>${se_esc(name)}</b> ? Le stock sort.`, `${name} approuvé`); });
    $c.find("[data-rejeter]").on("click", (ev) => { const name = $(ev.currentTarget).attr("data-rejeter");
      frappe.prompt({ fieldtype: "Small Text", fieldname: "motif", label: "Motif du rejet", reqd: 1 }, (v) => geste("rejeter", { name, motif: v.motif }, null, `${name} rejeté`), `Rejeter ${name}`, "Rejeter"); });
    $c.find("[data-exceptionnelle]").on("click", (ev) => { const name = $(ev.currentTarget).attr("data-exceptionnelle");
      frappe.prompt({ fieldtype: "Small Text", fieldname: "motif", label: "Pourquoi sans le magasinier ? (facultatif)" },
        (v) => geste("sortie_exceptionnelle", { name, motif: v.motif || null }, null, `${name} validé — sortie à vérifier par le magasinier`),
        `⚠️ Sortie exceptionnelle ${name}`, "Valider et faire sortir le stock"); });
    $c.find("[data-conforme]").on("click", (ev) => { const name = $(ev.currentTarget).attr("data-conforme"); geste("verifier", { name, resultat: "Conforme" }, null, `${name} : conforme`); });
    $c.find("[data-ecart]").on("click", (ev) => { const name = $(ev.currentTarget).attr("data-ecart");
      frappe.prompt({ fieldtype: "Small Text", fieldname: "note", label: "Écart constaté (quantités, articles…)", reqd: 1 }, (v) => geste("verifier", { name, resultat: "Écart", note: v.note }, null, `${name} : écart consigné, l’employé est prévenu`), `⚠️ Écart sur ${name}`, "Consigner l’écart"); });
    $c.find("[data-regle]").on("click", (ev) => { const name = $(ev.currentTarget).attr("data-regle");
      frappe.prompt({ fieldtype: "Small Text", fieldname: "note", label: "Comment l’écart a été réglé" }, (v) => geste("verifier", { name, resultat: "Conforme", note: v.note || null }, null, `${name} : écart réglé`), `Écart réglé — ${name}`, "Marquer réglé"); });
  }

  /** Échange : avant d'approuver, le magasinier voit la pièce qui SORT (et de quel entrepôt) et la pièce
   *  REPRISE (et dans quel entrepôt elle rentre, par le BL retour créé automatiquement), et confirme les deux.
   *  Sans les deux cases, pas d'approbation — le serveur refuse aussi sans `confirme_echange`. */
  async confirmerEchange(b, faire) {
    const sorties = (b.lignes || []).filter((l) => l.suivi), echanges = (b.lignes || []).filter((l) => !l.suivi), reprises = b.reprises || [];
    // Stock par entrepôt des pièces concernées : le magasinier choisit où ça sort et où ça rentre, le stock suit.
    let stocks = {};
    try { stocks = (await frappe.call({ method: SE_BL + "stocks_par_entrepot", args: { codes: [...sorties, ...reprises].map((l) => l.item_code) } })).message || {}; } catch (err) { /* sans stock, le choix reste possible */ }
    const entrepots = this.ctx.entrepots || [];
    const options = (choisi) => entrepots.map((w) => `<option value="${se_esc(w.name)}" ${w.name === choisi ? "selected" : ""}>${se_esc(w.libelle || w.name)}${w.employes && w.employes.length ? ` (${se_esc(w.employes.join(", "))})` : ""}</option>`).join("");
    const defSortie = (sorties[0] || {}).entrepot || this.ctx.magasin, defReprise = (reprises[0] || {}).entrepot || this.ctx.magasin;
    const ligne = (l, signe, wh) => { const st = (stocks[l.item_code] || {})[wh]; const av = st == null ? 0 : st;
      return `<div class="se-b-ligne">${se_img(l.image)}<div style="min-width:0"><div class="se-nom">${se_esc(l.item_name || l.item_code)}</div><div class="se-code">${se_esc(l.item_code)}</div></div>
        <span class="q">${signe}${se_q(l.qte)}<small> ${se_esc(l.uom || "")}</small></span><span class="w">${se_esc(se_court(wh || ""))}${l.suivi ? `<small class="st ${(signe === "+" ? av + l.qte : av - l.qte) < 0 ? "neg" : ""}">stock ${se_q(av)} → <b>${se_q(signe === "+" ? av + l.qte : av - l.qte)}</b></small>` : ""}</span></div>`; };
    const d = new frappe.ui.Dialog({ title: `🔁 Échange — ${b.name} — ${b.client}`, size: "large",
      fields: [{ fieldtype: "HTML", fieldname: "corps" },
        { fieldtype: "Check", fieldname: "ok_sortie", label: "Je remets la pièce au client : elle SORT de l’entrepôt choisi" },
        { fieldtype: "Check", fieldname: "ok_reprise", label: "J’ai récupéré la pièce reprise : elle RENTRE dans l’entrepôt choisi" }],
      primary_action_label: "✅ Approuver l’échange", primary_action: (v) => {
        if (!v.ok_sortie || !v.ok_reprise) { frappe.msgprint({ title: "Confirmation incomplète", indicator: "orange", message: "Cochez la pièce sortie ET la pièce reprise." }); return; }
        const entrepot_sortie = $w.find("[data-sortie]").val(), entrepot_reprise = $w.find("[data-reprise]").val();
        d.hide(); faire({ entrepot_sortie, entrepot_reprise }); } });
    const $w = d.fields_dict.corps.$wrapper;
    $w.html(`<div class="se-ech">
      ${echanges.length ? `<div class="se-note">Article(s) d’échange : ${echanges.map((l) => `<b>${se_esc(l.item_name || l.item_code)}</b> (${se_esc(l.item_code)})`).join(", ")} — ne bouge pas le stock, il porte la différence de prix.</div>` : ""}
      <div class="bloc sortie"><div class="t">📤 Sort du stock <small>— pièce remise au client</small><span class="choix">Sort de <select class="form-control" data-sortie>${options(defSortie)}</select></span></div><div data-l-sortie></div></div>
      <div class="bloc entree"><div class="t">📥 Rentre en stock <small>— pièce reprise, par un BL retour créé automatiquement</small><span class="choix">Rentre dans <select class="form-control" data-reprise>${options(defReprise)}</select></span></div><div data-l-reprise></div></div>
      <div class="se-note">Vérifiez l’entrepôt de chaque mouvement avant de cocher (une pièce reprise usagée va aux Articles défectueux). Une fois approuvé, le BL d’échange est validé et le BL retour est créé et validé dans la foulée ; le choix des entrepôts est tracé sur le BL.</div></div>`);
    const rendre = () => { const ws = $w.find("[data-sortie]").val(), wr = $w.find("[data-reprise]").val();
      $w.find("[data-l-sortie]").html(sorties.map((l) => ligne(l, "−", ws)).join("") || `<div class="se-note">Aucune pièce suivie en stock ne sort.</div>`);
      $w.find("[data-l-reprise]").html(reprises.map((r) => ligne(r, "+", wr)).join("")); };
    $w.find("[data-sortie], [data-reprise]").on("change", rendre); rendre();
    const btn = d.get_primary_btn().prop("disabled", true);
    const maj = () => btn.prop("disabled", !(d.get_value("ok_sortie") && d.get_value("ok_reprise")));
    ["ok_sortie", "ok_reprise"].forEach((f) => d.fields_dict[f].$input.on("change", maj));
    d.show();
  }

  // ── Inventaire du Magasin (rôle Inventaire Magasin) ───────────────────────
  /** L'inventaire ouvert et les derniers terminés. */
  async chargerInventaire() {
    this.feuilleInv = null;
    const jeton = (this.jetons.inv = (this.jetons.inv || 0) + 1);
    const res = (await frappe.call({ method: SE_INV + "inventaires_etat" })).message;
    if (jeton !== this.jetons.inv || this.onglet !== "inventaire") return;
    const $c = this.$r.find("#se-i-contenu"), ouverts = res.ouverts || [], SANS = res.sans_zone;
    const etat = (v) => (v.statut === "Terminé" ? "✅" : v.statut === "Annulé" ? "✖️" : "📝");
    const peri = (v) => `<span class="se-badge">📍 ${v.controle_stock ? se_esc(v.entrepot) + " · Recomptage · " : ""}${se_esc(v.perimetre_libelle || "Tout le Magasin")}</span>`;
    // Historique par zone : en cours / dernier inventaire clôturé / jamais inventoriée.
    const zh = (res.zones_historique || []).map((z) => `<span class="se-zh ${z.en_cours ? "ec" : z.dernier ? "" : "jamais"}" title="${z.en_cours ? `En cours : ${se_esc(z.en_cours)}` : z.dernier ? `Dernier inventaire clôturé ${se_esc(se_dt(z.dernier))} (${se_esc(z.dernier_inventaire)})` : "Jamais inventoriée"}">${se_esc(z.libelle)}<small>${z.en_cours ? "en cours" : z.dernier ? se_dt(z.dernier) : "jamais"}</small></span>`).join("");
    // Tous les inventaires depuis `historique_depuis` (01/10/2026), groupés par jour : les annulés sont repliés
    // derrière un chip (ils n'apprennent rien), le compte du jour cumule écarts et valeur des terminés.
    const ligneHist = (v) => `<div class="se-v-h ${v.statut === "Annulé" ? "se-annule" : ""}" style="cursor:default">
        <span class="d">${se_hm(v.termine_le || v.date) || se_dt(v.date)}</span>
        <span class="n">${etat(v)} ${peri(v)} ${v.nb_comptes}/${v.nb_lignes} comptés · <b class="${v.nb_ecarts ? "neg" : "pos"}">${v.nb_ecarts} écart(s)</b>${v.termine_par ? ` · ${se_esc(v.termine_par)}` : ""}
          <span class="se-note">${se_lien("Inventaire Magasin", v.name)}${(v.ecritures || []).length ? v.ecritures.map((e) => ` · ${se_lien(e.doctype, e.name, "écriture " + e.name)}`).join("") : v.statut === "Terminé" ? " · sans écriture (aucun écart)" : ""}</span></span>
        <span class="v ${v.valeur_ecarts < 0 ? "neg" : v.valeur_ecarts > 0 ? "pos" : ""}">${v.nb_ecarts ? se_argent(v.valeur_ecarts) : v.statut === "Terminé" ? "✓" : ""}</span>
        <span class="se-lien" data-voir="${se_esc(v.name)}" style="cursor:pointer">🔍</span></div>`;
    const jours = {};
    res.dernieres.forEach((v) => { const j = (v.termine_le || v.date || "").slice(0, 10); (jours[j] = jours[j] || []).push(v); });
    const nbTermines = res.dernieres.filter((v) => v.statut === "Terminé").length, nbAnnules = res.dernieres.length - nbTermines;
    const hist = Object.keys(jours).sort().reverse().map((j) => {
      const vs = jours[j], t = vs.filter((v) => v.statut === "Terminé"), ec = t.reduce((a, v) => a + (v.nb_ecarts || 0), 0), val = t.reduce((a, v) => a + (v.valeur_ecarts || 0), 0);
      return `<div class="se-i-groupe">📅 ${se_esc(frappe.datetime.str_to_user(j))} · ${t.length} inventaire${t.length > 1 ? "s" : ""}${vs.length - t.length ? ` (+${vs.length - t.length} annulé${vs.length - t.length > 1 ? "s" : ""})` : ""} · <b class="${ec ? "neg" : "pos"}">${ec} écart(s)</b>${ec ? ` · <span class="${val < 0 ? "neg" : "pos"}">${se_argent(val)}</span>` : ""}</div>` + vs.map(ligneHist).join("");
    }).join("");
    $c.html(`<span class="se-retour" data-retour>← Solde</span>
      <div class="se-card se-v-stock"><div class="t">📋 Inventaire du ${se_esc(res.libelle)}</div>
        <div class="plan">Tous les articles suivis en stock au Magasin, avec photo et description, <b>une case par emplacement</b> (zones de l’article) : la somme des cases est la quantité comptée, comparée au stock système. Le comptage s’enregistre au fil de l’eau ; à la clôture, <b>les écritures de stock</b> alignent le Magasin sur le compté. Les articles non comptés ne bougent pas.</div>
        <div class="plan">Inventaire <b>complet</b> ou <b>partiel</b> (quelques zones à la fois, plusieurs en parallèle tant qu’ils ne se recoupent pas) : seuls les articles rangés dans les zones choisies sont sur la feuille.</div>
        ${ouverts.map((ec) => `<div class="plan">📝 ${peri(ec)} en cours depuis le <b>${se_dt(ec.date)}</b>${ec.ouvert_par ? ` (${se_esc(ec.ouvert_par)})` : ""} : <b>${ec.nb_comptes}/${ec.nb_lignes}</b> comptés · <b class="${ec.nb_ecarts ? "neg" : "pos"}">${ec.nb_ecarts} écart(s)</b>${ec.nb_ecarts ? ` · ${se_argent(ec.valeur_ecarts)}` : ""}
            <button type="button" class="btn btn-primary btn-sm" data-reprendre="${se_esc(ec.name)}" style="margin-left:8px">Reprendre</button></div>`).join("")}
        ${ouverts.some((v) => v.complet) ? "" : `<button type="button" class="btn btn-primary" data-ouvrir>▶ Ouvrir un inventaire${ouverts.length ? " partiel" : ""}</button>`}
        ${res.responsable ? `<button type="button" class="btn btn-default" data-famille style="margin-left:6px" title="Une famille d’articles sur une période : entrées, sorties, achats, rapprochements, erreurs de saisie probables, relecture IA">📊 Analyser une famille</button>` : ""}
      </div>
      <div class="se-titre">📍 Zones : dernier inventaire</div>
      <div class="se-card"><div class="se-zh-grille">${zh || `<span class="se-note">Aucune zone dans l’espace du Magasin.</span>`}</div></div>
      <div class="se-titre">🕘 Inventaires depuis le ${se_esc(frappe.datetime.str_to_user(res.historique_depuis || ""))} <span class="se-note">(${nbTermines} terminé${nbTermines > 1 ? "s" : ""}${nbAnnules ? `, ${nbAnnules} annulé${nbAnnules > 1 ? "s" : ""}` : ""})</span>
        ${nbAnnules ? `<span class="se-chip" data-annules style="margin-left:8px">Voir les annulés</span>` : ""}</div>
      <div class="se-card se-hist-inv">${hist || `<div class="se-note">Aucun inventaire depuis cette date.</div>`}</div>`);
    $c.find("[data-annules]").on("click", (ev) => { const on = $c.find(".se-hist-inv").toggleClass("voir-annules").hasClass("voir-annules"); $(ev.currentTarget).toggleClass("on", on).text(on ? "Masquer les annulés" : "Voir les annulés"); });
    $c.find("[data-retour]").on("click", () => this.montrer("solde"));
    $c.find("[data-famille]").on("click", () => this.analyserFamille());
    $c.find("[data-ouvrir]").on("click", () => this.dialogueOuvrirInventaire(res, ouverts));
    $c.find("[data-reprendre], [data-voir]").on("click", (e) => this.ouvrirInventaire($(e.currentTarget).attr("data-reprendre") || $(e.currentTarget).attr("data-voir")));
  }

  /**
   * « ▶ Ouvrir un inventaire » : deux façons de choisir ce qu'on compte (demande du 19/11/2026).
   *  - PAR ZONES : une ligne par zone, avec le nombre d'articles et leur liste dépliable — on voit ce qu'on va compter
   *    avant d'ouvrir. Rien de coché = tout le Magasin.
   *  - PAR ARTICLES : on cherche des articles, chacun montre les zones où il est rangé ; la feuille ne contient qu'eux.
   * Un article déjà sur une feuille ouverte est signalé : il ne peut pas être compté deux fois en même temps.
   */
  async dialogueOuvrirInventaire(res, ouverts) {
    const SANS = res.sans_zone;
    const ap = (await frappe.call({ method: SE_INV + "apercu_ouverture", freeze: true, freeze_message: "Lecture du Magasin…" })).message || {};
    const articles = ap.articles || [];
    const prises = {}; ouverts.forEach((v) => (v.perimetre || []).forEach((z) => { prises[z] = v.name; }));
    const hist = {}; (res.zones_historique || []).forEach((z) => { hist[z.name] = z; });
    const codeZone = {}; (res.zones || []).forEach((z) => { codeZone[z.name] = z.est_espace ? z.name : z.code; });
    const libZone = (n) => (n === SANS ? "Non rangé" : codeZone[n] || n);
    const parZone = {};
    articles.forEach((a) => (a.zones.length ? a.zones : [SANS]).forEach((z) => (parZone[z] = parZone[z] || []).push(a)));
    const zones = (res.zones || []).filter((z) => !z.est_espace).map((z) => z.name).concat([SANS]);
    const choisies = new Set(), arts = new Set();
    let onglet = "zones";
    const pluriel = (n, mot) => `${n} ${mot}${n > 1 ? "s" : ""}`;

    const dlg = new frappe.ui.Dialog({ title: "▶ Ouvrir un inventaire", size: "large",
      fields: [{ fieldtype: "HTML", fieldname: "corps" }],
      primary_action_label: "Ouvrir",
      primary_action: async () => {
        const args = {};
        if (onglet === "articles") {
          if (!arts.size) { frappe.msgprint("Choisissez au moins un article à inventorier."); return; }
          args.articles = JSON.stringify([...arts]);
        } else {
          if (!choisies.size && ouverts.length) { frappe.msgprint("Un inventaire est en cours : clôturez-le avant d’ouvrir un inventaire de tout le Magasin, ou cochez des zones."); return; }
          args.zones = JSON.stringify([...choisies]);
        }
        const name = (await frappe.call({ method: SE_INV + "ouvrir_inventaire", args, freeze: true, freeze_message: "Photographie du stock du Magasin…" })).message;
        dlg.hide();
        this.ouvrirInventaire(name);
      } });
    const $b = dlg.fields_dict.corps.$wrapper;
    // La photo de l'article (chargée seulement quand elle arrive à l'écran) ; sans photo, un cadre vide de même taille.
    const photo = (a) => (a.image ? `<img class="se-oi-photo" loading="lazy" src="${se_esc(a.image)}" alt="">` : `<span class="se-oi-photo vide">📦</span>`);
    const ligneArticle = (a) => `<div class="se-oi-art">${photo(a)}<b>${se_esc(a.code)}</b> <span>${se_esc(a.nom || "")}</span><span class="q">${se_q(a.qte)}</span></div>`;
    const ligneZone = (z) => {
      const liste = parZone[z] || [], h = hist[z] || {}, prise = prises[z];
      const quand = prise ? `<span class="se-oi-prise">en cours (${se_esc(prise)})</span>` : h.dernier ? `dernier inventaire ${se_esc(se_dt(h.dernier))}` : `<span class="se-oi-jamais">jamais inventoriée</span>`;
      return `<div class="se-oi-zone ${prise ? "prise" : ""}" data-zone="${se_esc(z)}">
        <div class="tete">
          <label><input type="checkbox" data-coche ${prise ? "disabled" : ""}> <b>${se_esc(libZone(z))}</b></label>
          <span class="se-note">${pluriel(liste.length, "article")} · ${quand}</span>
          ${liste.length ? `<span class="se-oi-voir" data-deplier>▾ voir les articles</span>` : ""}
        </div><div class="se-oi-liste" style="display:none"></div></div>`;
    };
    $b.html(`<style>
        .se-oi-onglets{display:flex;gap:6px;margin-bottom:10px}
        .se-oi-onglets button{flex:1;padding:8px 6px;font-weight:600;font-size:13px;border:1.5px solid var(--border-color);border-radius:8px;background:var(--card-bg);cursor:pointer;color:var(--text-muted)}
        .se-oi-onglets button.on{border-color:var(--primary);color:var(--primary);background:var(--subtle-accent,var(--subtle-fg))}
        .se-oi-zones,.se-oi-resultats{max-height:52vh;overflow:auto;border:1px solid var(--border-color);border-radius:8px}
        .se-oi-zone{border-bottom:1px solid var(--border-color);padding:7px 10px}
        .se-oi-zone:last-child{border-bottom:0} .se-oi-zone.prise{opacity:.6}
        .se-oi-zone .tete{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
        .se-oi-zone label{margin:0;min-width:120px;cursor:pointer;display:flex;align-items:center;gap:8px}
        .se-oi-voir{margin-left:auto;font-size:12px;color:var(--primary);cursor:pointer;white-space:nowrap}
        .se-oi-liste{margin:6px 0 2px 26px;border-left:2px solid var(--border-color);padding-left:10px}
        .se-oi-art{display:flex;gap:8px;font-size:12.5px;padding:3px 0;align-items:center}
        .se-oi-photo{width:40px;height:40px;flex:none;object-fit:contain;border-radius:6px;border:1px solid var(--border-color);background:#fff;display:inline-flex;align-items:center;justify-content:center;font-size:18px}
        .se-oi-photo.vide{opacity:.35}
        .se-oi-art span{color:var(--text-muted);flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
        .se-oi-art .q{flex:none;font-weight:600;color:var(--text-color)}
        .se-oi-prise{color:var(--orange-600,#c2410c);font-weight:600} .se-oi-jamais{color:var(--red-500,#dc2626)}
        .se-oi-choisis{display:flex;flex-wrap:wrap;gap:5px;margin:8px 0}
        .se-oi-choisis span{background:var(--subtle-accent,var(--subtle-fg));border:1px solid var(--primary);border-radius:14px;padding:2px 9px;font-size:12px;cursor:pointer}
        .se-oi-res{display:flex;gap:9px;align-items:flex-start;padding:7px 10px;border-bottom:1px solid var(--border-color);cursor:pointer;margin:0;font-weight:400}
        .se-oi-res:last-child{border-bottom:0} .se-oi-res.pris{opacity:.55;cursor:not-allowed}
        .se-oi-res .t{flex:1;min-width:0} .se-oi-res .n{font-size:12.5px;color:var(--text-muted)}
        .se-oi-res .z{font-size:12px;margin-top:2px} .se-oi-res .z b{background:var(--subtle-fg);border-radius:10px;padding:1px 8px;margin-right:4px;font-weight:600}
        .se-oi-res .q{font-weight:600;white-space:nowrap}
      </style>
      <div class="se-oi-onglets"><button type="button" data-onglet="zones" class="on">📍 Par zones</button><button type="button" data-onglet="articles">📦 Par articles</button></div>
      <div data-panneau="zones">
        <div class="se-note" style="margin-bottom:8px">Cochez les zones à inventorier (<b>inventaire partiel</b>) ; rien de coché = <b>tout le Magasin</b>. « Voir les articles » montre ce que la zone contient.</div>
        <div class="se-oi-zones">${zones.map(ligneZone).join("")}</div>
      </div>
      <div data-panneau="articles" style="display:none">
        <div class="se-note" style="margin-bottom:8px">Cherchez les articles à compter : chacun montre <b>les zones où il est rangé</b>. La feuille ne contiendra que ces articles, avec toutes leurs cases.</div>
        <input type="text" class="form-control" data-recherche placeholder="Chercher un article : code ou nom…">
        <div class="se-oi-choisis"></div>
        <div class="se-oi-resultats"></div>
      </div>`);

    const majBouton = () => dlg.get_primary_btn().text(onglet === "articles"
      ? (arts.size ? `Ouvrir — ${pluriel(arts.size, "article")}` : "Ouvrir")
      : (choisies.size ? `Ouvrir — ${pluriel(choisies.size, "zone")}` : "Ouvrir — tout le Magasin"));

    // ── Par zones ──
    $b.on("change", "[data-coche]", (e) => {
      const z = $(e.currentTarget).closest("[data-zone]").attr("data-zone");
      e.currentTarget.checked ? choisies.add(z) : choisies.delete(z);
      majBouton();
    });
    $b.on("click", "[data-deplier]", (e) => {
      const $z = $(e.currentTarget).closest("[data-zone]"), $l = $z.find(".se-oi-liste");
      if (!$l.children().length) $l.html((parZone[$z.attr("data-zone")] || []).map(ligneArticle).join(""));   // rendu au premier dépliage
      const ouvert = $l.toggle().is(":visible");
      $(e.currentTarget).text(ouvert ? "▴ masquer" : "▾ voir les articles");
    });

    // ── Par articles ──
    const norm = (t) => (t || "").toString().toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "");
    const index = articles.map((a) => ({ a, t: norm(a.code + " " + (a.nom || "")) }));
    const MAX = 40;
    const rendreArticles = () => {
      const mots = norm($b.find("[data-recherche]").val()).split(/\s+/).filter(Boolean);
      $b.find(".se-oi-choisis").html([...arts].map((c) => `<span data-retirer="${se_esc(c)}" title="Retirer">${se_esc(c)} ✕</span>`).join(""));
      const trouves = mots.length ? index.filter((x) => mots.every((m) => x.t.includes(m))).map((x) => x.a)
                                  : articles.filter((a) => arts.has(a.code));
      const $r = $b.find(".se-oi-resultats");
      if (!trouves.length) { $r.html(`<div class="se-note" style="padding:14px;text-align:center">${mots.length ? "Aucun article ne correspond." : `Tapez un code ou un nom pour chercher parmi ${articles.length} articles.`}</div>`); return; }
      $r.html(trouves.slice(0, MAX).map((a) => `<label class="se-oi-res ${a.en_cours ? "pris" : ""}">
          <input type="checkbox" data-article="${se_esc(a.code)}" ${arts.has(a.code) ? "checked" : ""} ${a.en_cours ? "disabled" : ""}>
          ${photo(a)}
          <span class="t"><b>${se_esc(a.code)}</b> <span class="n">${se_esc(a.nom || "")}</span>
            <div class="z">📍 ${a.zones.length ? a.zones.map((z) => `<b>${se_esc(libZone(z))}</b>`).join("") : `<span class="se-oi-jamais">Non rangé</span>`}
              ${a.en_cours ? `<span class="se-oi-prise">· déjà en cours dans ${se_esc(a.en_cours)}</span>` : ""}</div></span>
          <span class="q">${se_q(a.qte)}</span></label>`).join("")
        + (trouves.length > MAX ? `<div class="se-note" style="padding:8px 10px">… ${trouves.length - MAX} autres : précisez la recherche.</div>` : ""));
    };
    $b.on("input", "[data-recherche]", rendreArticles);
    $b.on("change", "[data-article]", (e) => {
      const c = $(e.currentTarget).attr("data-article");
      e.currentTarget.checked ? arts.add(c) : arts.delete(c);
      $b.find(".se-oi-choisis").html([...arts].map((x) => `<span data-retirer="${se_esc(x)}" title="Retirer">${se_esc(x)} ✕</span>`).join(""));
      majBouton();
    });
    $b.on("click", "[data-retirer]", (e) => { arts.delete($(e.currentTarget).attr("data-retirer")); rendreArticles(); majBouton(); });

    $b.on("click", "[data-onglet]", (e) => {
      onglet = $(e.currentTarget).attr("data-onglet");
      $b.find("[data-onglet]").removeClass("on"); $(e.currentTarget).addClass("on");
      $b.find("[data-panneau]").hide(); $b.find(`[data-panneau="${onglet}"]`).show();
      if (onglet === "articles") { rendreArticles(); $b.find("[data-recherche]").trigger("focus"); }
      majBouton();
    });
    dlg.show();
    majBouton();
  }

  /** Feuille d'inventaire : une ligne par article, une case par emplacement ; enregistrement au fil de l'eau. */
  async analyserEcart(name, item_code) {
    const r = (await frappe.call({ method: "customization_app.inventaire_analyse.analyser_ligne", args: { name, item_code }, freeze: true, freeze_message: "Analyse de l’écart…" })).message;
    const v = r.verdict === "Expliqué" ? "pos" : r.verdict === "Probable" ? "" : "neg";
    const mvt = (m) => `<tr><td>${se_esc(se_dt(m.date))} ${se_esc(m.heure || "")}</td><td>${se_lien(m.type, m.piece, m.libelle + " " + m.piece)}${m.kit ? ` <span class="se-badge">kit ${se_esc(m.kit)}</span>` : ""}</td>
        <td>${se_esc([m.client, m.commande ? "cde " + m.commande : "", m.de && m.vers ? `${m.de} → ${m.vers}` : (m.vers ? "→ " + m.vers : m.de ? "de " + m.de : ""), m.fournisseur, m.par ? "par " + m.par : "", m.demande_par ? "demandé par " + m.demande_par : "", m.valide_par ? "validé par " + m.valide_par : "", m.verification ? "vérif. " + m.verification : "", m.remarque].filter(Boolean).join(" · "))}</td>
        <td class="${m.qte < 0 ? "neg" : "pos"}" style="text-align:right"><b>${se_signe(m.qte)}</b></td><td style="text-align:right">${se_q(m.apres)}</td></tr>`;
    const brouillon = (b) => `<li>${se_lien(b.type, b.name)} · ${se_esc(b.etat)} · <b>${se_q(b.qte)}</b>${b.client ? ` · ${se_esc(b.client)}` : ""}${b.vers ? ` · vers ${se_esc(b.vers)}` : ""}${b.par ? ` · ${se_esc(b.par)}` : ""} · ${se_esc(se_dthm(b.le))}</li>`;
    const html = `<div class="se-analyse">
      <div class="se-v-stock"><div class="t">${se_img(r.image)} ${se_esc(r.item_name || r.item_code)} <span class="se-code">${se_esc(r.item_code)}</span></div>
        <div>Système <b>${se_q(r.qte_systeme)}</b> · compté <b>${se_q(r.qte_comptee)}</b> → écart <b class="${r.ecart < 0 ? "neg" : "pos"}">${se_signe(r.ecart)}</b>${r.compte_par ? ` · compté par ${se_esc(r.compte_par)} le ${se_esc(se_dthm(r.compte_le))}` : ""}${Object.keys(r.cases || {}).length ? ` · cases : ${se_esc(Object.keys(r.cases).map((z) => `${z.split(" - ").pop()} = ${se_q(r.cases[z])}`).join(", "))}` : ""}${r.commentaire ? `<br>📝 ${se_esc(r.commentaire)}` : ""}</div></div>
      <div class="se-card"><div class="se-titre">Verdict : <b class="${v}">${se_esc(r.verdict)}</b></div><ul class="se-tours">${r.phrases.map((p) => `<li>${se_esc(p)}</li>`).join("")}</ul></div>
      ${r.brouillons.length ? `<div class="se-titre">⏳ Sorti sans écriture validée</div><ul class="se-tours">${r.brouillons.map(brouillon).join("")}</ul>` : ""}
      ${r.a_livrer.length ? `<div class="se-titre">📦 À livrer (commandes validées sans BL)</div><ul class="se-tours">${r.a_livrer.map((c) => `<li>${se_lien("Sales Order", c.commande)}${c.client ? ` · ${se_esc(c.client)}` : ""} · reste <b>${se_q(c.reste)}</b></li>`).join("")}</ul>` : ""}
      ${r.ailleurs.length ? `<div class="se-titre">📍 Ailleurs</div><ul class="se-tours">${r.ailleurs.map((a) => `<li>${se_esc(a.entrepot)} : <b>${se_q(a.qte)}</b></li>`).join("")}</ul>` : ""}
      <div class="se-titre">🔁 Mouvements au Magasin du ${se_esc(se_dthm(r.periode.debut))} au ${se_esc(se_dthm(r.periode.fin))} <span class="se-note">(${r.bilan.n} · +${se_q(r.bilan.entrees)} / −${se_q(r.bilan.sorties)})</span></div>
      ${r.mouvements.length ? `<div style="max-height:260px;overflow:auto"><table class="table table-sm se-tbl"><thead><tr><th>Date</th><th>Pièce</th><th>Détail</th><th style="text-align:right">Qté</th><th style="text-align:right">Stock après</th></tr></thead><tbody>${r.mouvements.map(mvt).join("")}</tbody></table></div>` : `<div class="se-note">Aucun mouvement enregistré sur la période.</div>`}
      ${r.historique.length > 1 ? `<div class="se-titre">🕘 Comptages précédents</div><ul class="se-tours">${r.historique.map((h) => `<li>${se_esc(se_dthm(h.date))} · ${se_lien("Inventaire Magasin", h.name)} · système ${se_q(h.qte_systeme)}, compté ${se_q(h.qte_comptee)} → <b class="${h.ecart < 0 ? "neg" : h.ecart > 0 ? "pos" : ""}">${h.ecart ? se_signe(h.ecart) : "sans écart"}</b>${h.par ? ` · ${se_esc(h.par)}` : ""}</li>`).join("")}</ul>` : ""}
    </div>`;
    const d = new frappe.ui.Dialog({ title: `🔎 Écart sur ${r.item_code}`, size: "large", fields: [{ fieldtype: "HTML", fieldname: "corps" }],
      primary_action_label: "📊 Sa famille sur un an (IA)", primary_action: () => { d.hide(); this.analyserFamille({ item_code: r.item_code, inventaire: name }); } });
    d.fields_dict.corps.$wrapper.html(html);
    d.show();
  }

  // ── Analyse d'une famille d'articles sur une période, en bloc, avec relecture IA (02/11/2026) ──
  analyserFamille(opts = {}) {
    const moisOpts = ["6", "12", "24"].map((m) => ({ label: `${m} mois`, value: m }));
    const f = new frappe.ui.Dialog({ title: "📊 Analyser une famille d’articles", fields: [
      { fieldtype: "Link", options: "Item", fieldname: "item_code", label: "Un article de la famille", default: opts.item_code || "",
        description: "La famille = son groupe d’articles. Ou choisissez directement un groupe ci-dessous." },
      { fieldtype: "Link", options: "Item Group", fieldname: "groupe", label: "Groupe d’articles", default: opts.groupe || "", get_query: () => ({ filters: { is_group: 0 } }) },
      { fieldtype: "Select", fieldname: "mois", label: "Période", options: moisOpts, default: "12" },
      { fieldtype: "Select", fieldname: "entrepot", label: "Entrepôt", options: [{ label: "Magasin", value: "" }, { label: "Tous les entrepôts", value: "*" }], default: "" },
      { fieldtype: "Check", fieldname: "ia", label: "Relecture par l’IA (quelques centimes)", default: 1 },
    ], primary_action_label: "Analyser", primary_action: async (v) => {
      if (!v.item_code && !v.groupe) { frappe.msgprint("Indiquez un article ou un groupe."); return; }
      v.inventaire = opts.inventaire || null;
      f.hide(); await this.montrerFamille(v);
    } });
    f.show();
  }

  async montrerFamille(v) {
    const r = (await frappe.call({ method: "customization_app.analyse_famille.analyser_famille",
      args: { item_code: v.item_code || null, groupe: v.groupe || null, mois: v.mois || 12, entrepot: v.entrepot || null, ia: v.ia ? 1 : 0, inventaire: v.inventaire || null },
      freeze: true, freeze_message: v.ia ? "Lancement de l’analyse en tâche de fond…" : "Lecture des mouvements, achats, ventes et rapprochements…" })).message;
    if (r.en_fond) {
      frappe.msgprint({ title: "🤖 Analyse lancée en tâche de fond", indicator: "blue",
        message: `L’analyse de la famille <b>${se_esc(r.famille)}</b> (${se_esc(r.analyse)}) tourne en arrière-plan avec la relecture IA : une à trois minutes.<br>Vous serez prévenu ici dès qu’elle est prête, et dans vos notifications 🔔. ${v.inventaire ? "Elle restera consultable depuis l’inventaire " + se_esc(v.inventaire) + "." : ""}` });
      if (v.inventaire && this.feuilleInv === v.inventaire) this.peindreAnalyses(v.inventaire);
      return;
    }
    this.afficherFamille(r, v);
  }

  async voirAnalyse(name) {
    const r = (await frappe.call({ method: "customization_app.analyse_famille.lire_analyse", args: { name }, freeze: true })).message;
    if (r.statut !== "Terminée") { frappe.msgprint({ title: r.statut, indicator: r.statut === "Échec" ? "red" : "blue", message: r.statut === "Échec" ? `<pre style="white-space:pre-wrap;font-size:11px">${se_esc(r.erreur || "")}</pre>` : "L’analyse est encore en cours." }); return; }
    this.afficherFamille(r, { item_code: r.articles && r.articles.length ? null : null, groupe: r.groupe, mois: r.periode && r.periode.mois, entrepot: r.entrepot === "Tous les entrepôts" ? "*" : "", ia: r.avec_ia, inventaire: r.inventaire });
  }

  async peindreAnalyses(inventaire) {
    const $z = this.$r.find("#se-i-analyses");
    if (!$z.length) return;
    const rows = (await frappe.call({ method: "customization_app.analyse_famille.analyses_de", args: { inventaire } })).message || [];
    $z.html(rows.length ? `<div class="se-titre" style="margin-top:6px">🤖 Analyses de famille lancées depuis cet inventaire</div><ul class="se-tours">${rows.map((a) => `<li>${a.statut === "Terminée" ? "✅" : a.statut === "Échec" ? "❌" : "⏳"} <b>${se_esc(a.famille || "")}</b>${a.item_code ? ` (depuis ${se_esc(a.item_code)})` : ""} · ${a.mois} mois${a.avec_ia ? " · IA" : ""} · ${se_esc(a.lancee_par || "")} le ${se_esc(se_dthm(a.lancee_le))}${a.statut === "En cours" ? " · <i>en cours…</i>" : ` · <button type="button" class="btn btn-xs btn-default se-voir-analyse" data-name="${se_esc(a.name)}">Voir</button>`}${a.conclusion && a.statut === "Terminée" ? `<div class="se-note">${se_esc(a.conclusion.slice(0, 220))}${a.conclusion.length > 220 ? "…" : ""}</div>` : ""}</li>`).join("")}</ul>` : "");
  }

  afficherFamille(r, v) {
    const q = (n) => (n ? se_q(n) : "·"), sg = (n) => (n ? `<span class="${n < 0 ? "neg" : "pos"}">${se_signe(n)}</span>` : "·");
    const nomsIA = {}; ((r.ia && r.ia.articles) || []).forEach((a) => { nomsIA[a.item_code] = a; });
    const lignes = r.articles.filter((b) => b.mouvements || b.debut || b.fin).map((b) => `<tr>
        <td><b>${se_esc(b.item_code)}</b><br><small class="se-note">${se_esc(b.item_name || "")}</small></td>
        <td style="text-align:right">${se_q(b.debut)}</td><td style="text-align:right" class="pos">${q(b.achat)}</td>
        <td style="text-align:right" class="neg">${q(b.vente)}${b.retour_vente ? `<br><small class="pos">+${se_q(b.retour_vente)} retours</small>` : ""}</td>
        <td style="text-align:right">${b.transfert_in || b.transfert_out ? `<span class="pos">+${se_q(b.transfert_in)}</span> / <span class="neg">−${se_q(b.transfert_out)}</span>` : "·"}</td>
        <td style="text-align:right">${sg(b.rapprochement)}</td><td style="text-align:right"><b>${se_q(b.fin)}</b></td>
        <td style="text-align:right">${b.mouvements}</td></tr>`).join("");
    const lien = (s) => (s.piece && s.piece_type ? se_lien(s.piece_type, s.piece) : "");
    const susp = r.suspicions.map((s) => `<li class="se-susp g${s.gravite}">${s.gravite === 3 ? "🔴" : s.gravite === 2 ? "🟠" : "🟡"} ${se_esc(s.texte)} ${lien(s)}</li>`).join("");
    const neg = r.negatifs.map((n) => `<li>${se_esc(n.item_code)} : minimum <b class="neg">${se_q(n.apres)}</b> le ${se_esc(se_dt(n.date))} (${se_lien(n.piece_type, n.piece)})${r.entrepot && !n.entrepot ? "" : ` · ${se_esc(n.entrepot || "")}`}</li>`).join("");
    const kits = r.kits.map((k) => `<li>${se_esc(k.kit)} = ${se_esc(k.composition)}</li>`).join("");
    const ia = r.ia ? `<div class="se-card se-ia"><div class="se-titre">🤖 Lecture de l’IA</div><div class="plan">${se_esc(r.ia.conclusion)}</div>
        ${r.ia.articles.map((a) => `<div class="se-ia-art"><b>${se_esc(a.item_code)}</b> <span class="se-badge">${se_esc(a.confiance || "")}</span> ${se_esc(a.diagnostic)}
          ${a.hypotheses.length ? `<ul class="se-tours">${a.hypotheses.map((h) => `<li><b>${se_esc(h.type || "")}</b>${h.piece ? ` · ${se_esc(h.piece)}` : ""} — ${se_esc(h.detail)}</li>`).join("")}</ul>` : ""}
          ${a.action ? `<div class="se-note">👉 ${se_esc(a.action)}</div>` : ""}</div>`).join("")}</div>`
      : (v.ia ? `<div class="se-alerte">L’IA n’a pas répondu (clé, plafond ou réponse inutilisable) : l’analyse reste sur les règles.</div>` : "");
    const html = `<div class="se-analyse">
      <div class="se-note">Famille <b>${se_esc(r.famille)}</b> · ${se_esc(r.entrepot)} · du ${se_esc(frappe.datetime.str_to_user(r.periode.debut))} au ${se_esc(frappe.datetime.str_to_user(r.periode.fin))} · ${r.nb_ventes} ligne(s) de vente, ${r.achats.length} ligne(s) d’achat, ${r.rapprochements.length} rapprochement(s)${r.lancee_le ? ` · lancée par ${se_esc(r.lancee_par || "")} le ${se_esc(se_dthm(r.lancee_le))}` : ""}${r.inventaire ? ` · inventaire ${se_lien("Inventaire Magasin", r.inventaire)}` : ""}</div>
      <table class="table table-sm se-tbl"><thead><tr><th>Article</th><th style="text-align:right">Début</th><th style="text-align:right">Achats</th><th style="text-align:right">Ventes</th><th style="text-align:right">Transferts</th><th style="text-align:right">Rapproch.</th><th style="text-align:right">Fin</th><th style="text-align:right">Mvts</th></tr></thead><tbody>${lignes || `<tr><td colspan="8" class="se-note">Aucun mouvement sur la période.</td></tr>`}</tbody></table>
      ${ia}
      <div class="se-titre">⚠️ Points à vérifier (règles)</div>${susp ? `<ul class="se-tours">${susp}</ul>` : `<div class="se-note">Rien d’anormal relevé par les règles.</div>`}
      ${neg ? `<div class="se-titre">📉 Stock passé en négatif</div><ul class="se-tours">${neg}</ul>` : ""}
      ${kits ? `<div class="se-titre">🧩 Kits qui touchent la famille</div><ul class="se-tours">${kits}</ul>` : ""}
      ${r.achats.length ? `<div class="se-titre">🛒 Achats</div><div style="max-height:200px;overflow:auto"><table class="table table-sm se-tbl"><thead><tr><th>Date</th><th>Pièce</th><th>Article</th><th style="text-align:right">Qté</th><th>Unité</th><th style="text-align:right">Prix</th><th>Fournisseur</th></tr></thead><tbody>
        ${r.achats.map((a) => `<tr><td>${se_esc(se_dt(a.date))}</td><td>${se_lien(a.piece_type, a.piece)}</td><td>${se_esc(a.item_code)}</td><td style="text-align:right">${se_q(a.qte)}</td><td>${se_esc(a.uom || "")}${a.conversion && a.conversion !== 1 ? ` ×${se_q(a.conversion)}` : ""}</td><td style="text-align:right">${se_q(a.rate)}</td><td>${se_esc(a.fournisseur || "")}</td></tr>`).join("")}</tbody></table></div>` : ""}
      ${r.rapprochements.length ? `<div class="se-titre">🧮 Rapprochements d’inventaire</div><div style="max-height:200px;overflow:auto"><table class="table table-sm se-tbl"><thead><tr><th>Date</th><th>Pièce</th><th>Article</th><th style="text-align:right">Système</th><th style="text-align:right">Compté</th><th style="text-align:right">Écart</th></tr></thead><tbody>
        ${r.rapprochements.map((x) => `<tr><td>${se_esc(se_dt(x.date))}</td><td>${se_lien("Stock Reconciliation", x.piece)}</td><td>${se_esc(x.item_code)}</td><td style="text-align:right">${se_q(x.avant)}</td><td style="text-align:right">${se_q(x.apres)}</td><td style="text-align:right">${sg(x.diff)}</td></tr>`).join("")}</tbody></table></div>` : ""}
      ${r.ventes_remarquables.length ? `<div class="se-titre">🧾 Ventes remarquables (quantité ou prix inhabituels, kits)</div><div style="max-height:220px;overflow:auto"><table class="table table-sm se-tbl"><thead><tr><th>Date</th><th>BL</th><th>Article</th><th style="text-align:right">Qté</th><th style="text-align:right">Prix</th><th>Client</th></tr></thead><tbody>
        ${r.ventes_remarquables.map((x) => `<tr><td>${se_esc(se_dt(x.date))}</td><td>${se_lien("Delivery Note", x.piece)}</td><td>${se_esc(x.item_code)}${x.kit ? ` <span class="se-badge">kit ${se_esc(x.kit)}</span>` : ""}${x.retour ? ` <span class="se-badge">retour</span>` : ""}</td><td style="text-align:right">${se_q(x.qte)}</td><td style="text-align:right">${se_q(x.rate)}${r.prix_typiques[x.item_code] ? `<br><small class="se-note">hab. ${se_q(r.prix_typiques[x.item_code])}</small>` : ""}</td><td>${se_esc(x.client || "")}</td></tr>`).join("")}</tbody></table></div>` : ""}
    </div>`;
    const d = new frappe.ui.Dialog({ title: `📊 ${r.famille}${r.analyse ? ` · ${r.analyse}` : ""}`, size: "extra-large", fields: [{ fieldtype: "HTML", fieldname: "corps" }],
      primary_action_label: "↻ Relancer", primary_action: () => { d.hide(); this.analyserFamille({ groupe: r.groupe || v.groupe, item_code: v.item_code, inventaire: v.inventaire }); } });
    d.fields_dict.corps.$wrapper.html(html);
    d.show();
  }

  async ouvrirInventaire(name) {
    this.feuilleInv = name;
    const d = (await frappe.call({ method: SE_INV + "detail_inventaire", args: { name } })).message;
    const $c = this.$r.find("#se-i-contenu"), fini = d.fiche.statut !== "En cours", SANS = d.sans_zone;
    const zinfo = {}; d.zones.forEach((z) => { zinfo[z.name] = z; });
    const libZone = (z) => (z === SANS ? "Non rangé" : !zinfo[z] ? z : zinfo[z].est_espace ? z : zinfo[z].espace === d.espace ? zinfo[z].code : `${zinfo[z].espace} ${zinfo[z].code}`);
    const r6 = (n) => Math.round(n * 1e6) / 1e6;
    // État de saisie par article : colonnes (zones de l'article, puis celles ajoutées) et valeur de chaque case.
    const etat = {};
    d.lignes.forEach((l) => {
      const colonnes = l.zones.slice();
      Object.keys(l.cases).forEach((z) => { if (!colonnes.includes(z)) colonnes.push(z); });
      if (!colonnes.length) colonnes.push(SANS);
      const cases = {}; colonnes.forEach((z) => { cases[z] = l.cases[z] == null ? null : l.cases[z]; });
      etat[l.item_code] = { colonnes, cases, commentaire: l.commentaire || "", ajoutees: l.zones_ajoutees || [] };
    });
    const totalDe = (e) => { let t = null; Object.values(e.cases).forEach((v) => { if (v != null && v !== "") t = (t || 0) + (+v || 0); }); return t == null ? null : r6(t); };
    const ligne = (l) => {
      const e = etat[l.item_code], total = totalDe(e), compte = total != null, ecart = compte ? r6(total - l.qte_systeme) : null;
      return `<div class="se-i-ligne ${compte ? "fait" : ""}" data-item="${se_esc(l.item_code)}" data-cle="${se_esc(((l.item_name || "") + " " + l.item_code + " " + (l.description || "")).toLowerCase())}">
        <div class="haut">${se_img(l.image)}
          <div class="txt"><div class="se-nom">${se_esc(l.item_name || l.item_code)}</div>
            <div class="se-code">${se_esc(l.item_code)}${l.groupe ? ` · ${se_esc(l.groupe)}` : ""}${l.uom ? ` · ${se_esc(l.uom)}` : ""}</div>
            ${l.description ? `<div class="se-desc" title="${se_esc(l.description)}">${se_esc(l.description)}</div>` : ""}</div>
          <div class="sys ${l.qte_systeme < 0 ? "negatif" : ""}">système<b>${se_q(l.qte_systeme)}</b>${l.bouge ? `<small class="neg">maintenant ${se_q(l.qte_actuelle)}</small>` : ""}</div></div>
        ${d.voir_valeur ? `<div class="se-i-valo ${l.taux_hors_plafond ? "hors" : ""} ${l.taux_saisi && Math.abs(l.taux_saisi - l.taux_actuel) > 1e-6 ? "modifie" : ""}">
          <label class="se-i-taux"><span>taux</span><input type="number" inputmode="decimal" min="0" step="any" class="form-control" data-taux-item="${se_esc(l.item_code)}" value="${l.taux_saisi ? se_esc(l.taux_saisi) : ""}" placeholder="${l.taux_actuel ? se_esc(se_q(l.taux_actuel)) : "à saisir"}" ${fini ? "disabled" : ""} title="Taux de valorisation (DT HT) dans cet entrepôt : vide = celui du système"></label>
          ${l.taux_saisi && Math.abs(l.taux_saisi - l.taux_actuel) > 1e-6 ? `<span class="se-i-chg">✏️ valorisation modifiée : ${se_q(l.taux_actuel)} → <b>${se_q(l.taux_saisi)}</b> DT${l.taux_actuel ? ` (${l.taux_saisi > l.taux_actuel ? "+" : ""}${Math.round((l.taux_saisi - l.taux_actuel) / l.taux_actuel * 100)} %)` : ""}${l.compte_par ? ` · l’écart sera valorisé à ce taux` : ""}</span>` : l.taux_saisi ? `<span class="se-note">✏️ saisi = taux système</span>` : ""}
          ${l.plafond != null ? `<span class="se-note plafond" title="Prix de vente le plus bas ${se_q(l.prix_bas)} DT TTC (${se_esc(l.liste_bas)}) hors TVA ${se_q(l.tva)} %, moins la marge minimale ${se_q(l.marge_min)} %">plafond <b>${se_q(l.plafond)}</b>${l.taux_hors_plafond ? ` · <span class="neg">⚠️ taux au-dessus : marge &lt; ${se_q(l.marge_min)} % au prix ${se_esc(l.liste_bas)}</span>` : ""}</span>` : `<span class="se-note">sans prix de vente : pas de plafond</span>`}
        </div>` : ""}
        <div class="cases">${e.colonnes.map((z) => `<label class="case ${e.ajoutees.includes(z) ? "ajoutee" : ""}"><span class="z">${se_esc(libZone(z))}${e.ajoutees.includes(z) && !fini ? `<span class="x" data-retirer-zone="${se_esc(z)}" title="Retirer cet emplacement de l’article">✕</span>` : ""}</span>
            <input type="number" inputmode="text" step="any" class="form-control" data-zone="${se_esc(z)}" value="${e.cases[z] == null ? "" : se_esc(e.cases[z])}" ${fini ? "disabled" : ""} placeholder="–"></label>`).join("")}
          ${fini ? "" : `<span class="se-bt" data-ajouter-zone title="Ajouter un emplacement">＋</span>`}
          <div class="total">= <b class="tot">${compte ? se_q(total) : "?"}</b><span class="ec ${ecart ? (ecart < 0 ? "neg" : "pos") : ""}">${ecart == null ? "" : se_signe(ecart)}</span>${ecart && l.compte ? `<span class="se-bt" data-analyser="${se_esc(l.item_code)}" title="Analyser cet écart : mouvements, pièces non validées, comptages précédents">🔎</span>` : ""}</div></div>
        ${l.compte_par ? `<div class="se-note qui">compté par ${se_esc(l.compte_par)} le ${se_dthm(l.compte_le)}${l.qte_rapprochee != null && fini ? ` · rapproché à <b>${se_q(l.qte_rapprochee)}</b>` : ""}${l.sans_taux ? ` · <span class="neg">sans taux : exclu</span>` : ""}${(l.zones_ajoutees || []).length ? ` · 📍 ajouté à l’article : ${se_esc(l.zones_ajoutees.join(", "))}` : ""}</div>` : ""}
      </div>`;
    };
    const optZones = () => { const g = {}; d.zones.forEach((z) => { (g[z.est_espace ? z.name : z.espace] = g[z.est_espace ? z.name : z.espace] || []).push(z); });
      return `<option value="">📍 Toutes les zones</option><option value="${SANS}">Non rangé (sans zone)</option>` + Object.keys(g).map((esp) => `<optgroup label="${se_esc(esp)}">${g[esp].map((z) => `<option value="${se_esc(z.name)}">${se_esc(z.est_espace ? `${z.name} (sans rayon)` : z.name)}</option>`).join("")}</optgroup>`).join(""); };
    $c.html(`<span class="se-retour" data-retour>← Inventaires</span>
      <div class="se-card">
        <div class="se-v-stock"><div class="t">📋 Inventaire ${se_esc(d.fiche.name)} — ${se_dt(d.fiche.date)} <span class="se-badge">📍 ${se_esc(d.fiche.perimetre_libelle || "Tout le Magasin")}</span> ${fini ? `<span class="se-badge">${se_esc(d.fiche.statut)}</span>` : ""}</div>
          ${fini ? `<div class="se-note">${d.fiche.termine_par ? `${d.fiche.statut === "Terminé" ? "Clôturé" : "Annulé"} par ${se_esc(d.fiche.termine_par)} le ${se_dthm(d.fiche.termine_le)}` : ""}${(d.fiche.ecritures || []).map((e) => ` · ${se_lien(e.doctype, e.name, "écriture " + e.name)}`).join("")}${d.fiche.note ? `<br>${se_esc(d.fiche.note)}` : ""}</div>`
            : `<div class="se-note">Une case par emplacement : tapez ce que vous trouvez à chaque endroit, la somme fait le compté. <b>Un nombre négatif indique des pièces manquantes dans cette zone</b> (ex. 3 disponibles et −7 manquantes = −4 au total). « ＋ » ajoute un emplacement où l’article a été trouvé : il est <b>aussitôt ajouté aux emplacements de l’article</b> (✕ pour le retirer). Enregistrement automatique.</div>`}
          <div class="plan" id="se-i-bilan"></div><div class="se-i-etat" id="se-i-etat"></div><div id="se-i-analyses"></div></div>
        ${d.fiche.controle_stock ? `<div class="se-note">Recomptage confié à ${se_esc(d.fiche.compteur_designe)} · ${se_esc(d.fiche.entrepot)} · <a href="/app/comptage-mensuel?fiche=${encodeURIComponent(d.fiche.controle_stock)}">Voir le comptage validé</a></div>` : ""}
        <div class="se-i-filtres"><input type="search" class="form-control se-saisie" id="se-i-filtre" placeholder="🔎 Article (nom, code, description)…">
          <select class="form-control" id="se-i-zone">${optZones()}</select></div>
        <div class="se-chips" id="se-i-vues" style="margin-top:6px"><span class="se-chip on" data-vue="tous">Tous</span><span class="se-chip" data-vue="non">À compter</span><span class="se-chip" data-vue="faits">Comptés</span><span class="se-chip" data-vue="ecarts">Écarts</span><span class="se-chip alerte" data-vue="negatifs">Négatifs</span><span class="se-chip tri" data-tri title="Grouper les articles par emplacement, dans l’ordre des zones">📍 Par zone</span></div>
        ${fini || d.fiche.controle_stock ? "" : `<button type="button" class="btn btn-default" data-ajouter-article style="margin:8px 0">＋ Ajouter un article</button>`}
        <div id="se-i-lignes"></div>
        <button type="button" class="btn btn-default se-plus" id="se-i-plus" style="display:none">Afficher plus</button>
        ${fini ? "" : `<div class="se-c-barre"><button type="button" class="btn btn-default" data-annuler>✖️ Annuler l’inventaire</button>
          <button type="button" class="btn btn-primary" data-cloturer>✅ Clôturer et passer l’écriture</button></div>`}
      </div>`);
    $c.find("#se-i-lignes").on("click", "[data-analyser]", (ev) => this.analyserEcart(name, $(ev.currentTarget).attr("data-analyser")));
    if (d.voir_valeur) this.peindreAnalyses(name);
    // Taux de valorisation saisi sur une ligne : enregistré au changement (refusé au-dessus du plafond), ligne repeinte.
    $c.find("#se-i-lignes").on("change", "[data-taux-item]", async (ev) => {
      const code = $(ev.currentTarget).attr("data-taux-item"), val = ev.currentTarget.value, l = d.lignes.find((x) => x.item_code === code);
      try {
        const r = (await frappe.call({ method: SE_INV + "definir_taux", args: { name, item_code: code, taux: val === "" ? null : +val }, freeze: true })).message;
        l.taux_saisi = r.taux_saisi; l.taux = r.taux; l.taux_hors_plafond = l.plafond != null && r.taux > l.plafond + 1e-6;
        if (l.valeur_ecart != null) l.valeur_ecart = r.valeur_ecart;
        frappe.show_alert({ message: `Taux de ${se_esc(code)} : ${se_q(r.taux)} DT${r.taux_saisi ? " (saisi)" : " (système)"}`, indicator: "green" }, 4);
      } catch (e) { ev.currentTarget.value = l.taux_saisi || ""; }
      peindre(); bilan();
    });
    // ── Filtres et rendu paresseux ──
    let vue = "tous", zone = "", texte = "", nAff = 100, parZone = false;
    // Tri par zone : rang = ordre des zones (espace, puis code) ; « Non rangé » en dernier. Un article rangé à
    // plusieurs endroits est classé sous sa première zone (ou sous la zone filtrée).
    const rangZone = {}; d.zones.forEach((z, i) => { rangZone[z.name] = i; });
    const rang = (z) => (z === SANS || rangZone[z] == null ? 1e9 : rangZone[z]);
    const cleZone = (l) => { const e = etat[l.item_code]; if (zone && e.colonnes.includes(zone)) return zone; return e.colonnes.slice().sort((a, b) => rang(a) - rang(b))[0] || SANS; };
    const visibles = () => {
      const v = d.lignes.filter((l) => {
        const e = etat[l.item_code], t = totalDe(e);
        if (vue === "non" && t != null) return false;
        if (vue === "faits" && t == null) return false;
        if (vue === "ecarts" && (t == null || Math.abs(t - l.qte_systeme) < 1e-6)) return false;
        if (vue === "negatifs" && l.qte_systeme >= 0 && !Object.values(e.cases).some((q) => q < 0)) return false;
        if (zone && !e.colonnes.includes(zone)) return false;
        if (texte && !((l.item_name || "") + " " + l.item_code + " " + (l.description || "")).toLowerCase().includes(texte)) return false;
        return true;
      });
      if (!parZone) return v;
      const nom = (l) => ((l.item_name || l.item_code) + "").toLowerCase();
      return v.map((l) => ({ l, r: rang(cleZone(l)), n: nom(l) })).sort((a, b) => a.r - b.r || (a.n < b.n ? -1 : a.n > b.n ? 1 : 0)).map((x) => x.l);
    };
    const peindre = () => {
      const v = visibles();
      let derniere = null;
      const html = v.slice(0, nAff).map((l) => {
        if (!parZone) return ligne(l);
        const z = cleZone(l), tete = z !== derniere ? `<div class="se-i-groupe">📍 ${se_esc(libZone(z))}</div>` : "";
        derniere = z; return tete + ligne(l);
      }).join("");
      $c.find("#se-i-lignes").html(html || `<div class="se-vide">Aucun article pour ce filtre.</div>`);
      $c.find("#se-i-plus").toggle(v.length > nAff).text(`Afficher plus (${Math.max(v.length - nAff, 0)} restants)`);
    };
    const bilan = () => {
      let n = 0, e = 0, val = 0;
      d.lignes.forEach((l) => { const t = totalDe(etat[l.item_code]); if (t == null) return; n++; const ec = r6(t - l.qte_systeme); if (ec) { e++; val += ec * l.taux; } });
      const neg = d.lignes.filter((l) => l.qte_systeme < 0).length;
      $c.find("#se-i-bilan").html(`<b>${n}/${d.lignes.length}</b> comptés · <b class="${e ? "neg" : "pos"}">${e} écart(s)</b>${e && d.voir_valeur ? ` · ${se_argent(val)}` : ""}${neg ? ` · <span class="neg">${neg} en stock négatif</span>` : ""}`);
    };
    // ── Enregistrement au fil de l'eau : seules les lignes modifiées partent, regroupées ──
    let sale = {}, minuterie = null, enCours = null;
    const marquer = (code) => { sale[code] = { cases: etat[code].cases, commentaire: etat[code].commentaire }; $c.find("#se-i-etat").text("✏️ modifications non enregistrées…"); clearTimeout(minuterie); minuterie = setTimeout(envoyer, 1500); };
    const envoyer = async () => {
      if (enCours) return enCours;
      if (!Object.keys(sale).length) return;
      const envoi = sale; sale = {};
      $c.find("#se-i-etat").text("⏳ enregistrement…");
      enCours = frappe.call({ method: SE_INV + "enregistrer_inventaire", args: { name, comptes: JSON.stringify(envoi) } })
        .then((r) => { $c.find("#se-i-etat").text(`💾 enregistré à ${se_hm((r.message || {}).enregistre_le)}`); })
        .fail(() => { Object.keys(envoi).forEach((k) => { if (!sale[k]) sale[k] = envoi[k]; }); $c.find("#se-i-etat").html(`<span class="neg">⚠️ non enregistré — réessai dans 5 s</span>`); clearTimeout(minuterie); minuterie = setTimeout(envoyer, 5000); })
        .always(() => { enCours = null; if (Object.keys(sale).length && !minuterie) minuterie = setTimeout(envoyer, 1500); });
      return enCours;
    };
    const vider = async () => { clearTimeout(minuterie); minuterie = null; await envoyer(); if (Object.keys(sale).length) await envoyer(); };
    $c.find("[data-ajouter-article]").on("click", () => {
      const perimetre = d.fiche.perimetre || [];
      const choix = d.zones.filter((z) => !perimetre.length || perimetre.includes(z.name))
        .map((z) => ({ label: libZone(z.name), value: z.name }));
      if (!perimetre.length || perimetre.includes(SANS)) choix.push({ label: "Non rangé", value: SANS });
      const dlg = new frappe.ui.Dialog({ title: "Ajouter un article à l’inventaire", fields: [
        { fieldtype: "Link", fieldname: "item_code", label: "Article existant", options: "Item", reqd: 1,
          only_select: 1, get_query: () => ({ query: SE_INV + "rechercher_articles", filters: { inventaire: name } }) },
        { fieldtype: "Select", fieldname: "zone", label: "Zone où compter l’article", options: choix, reqd: 1,
          default: choix.some((z) => z.value === zone) ? zone : choix[0]?.value },
        { fieldtype: "HTML", options: "L’article sera ajouté à cette zone et à la feuille, sans modifier les quantités déjà comptées." }
      ], primary_action_label: "Ajouter", primary_action: async (v) => {
        dlg.get_primary_btn().prop("disabled", true);
        try {
          await vider();
          if (Object.keys(sale).length) frappe.throw("Le comptage doit être enregistré avant d’ajouter un article.");
          await frappe.call({ method: SE_INV + "ajouter_article", args: { name, ...v }, freeze: true });
          dlg.hide();
          await this.ouvrirInventaire(name);
          this.$r.find("#se-i-filtre").val(v.item_code).trigger("input");
        } finally { dlg.get_primary_btn().prop("disabled", false); }
      } });
      dlg.show();
    });
    window.onbeforeunload = () => (Object.keys(sale).length || enCours ? "Comptage non enregistré" : undefined);
    // Gestionnaires DÉLÉGUÉS (posés une fois : les lignes sont repeintes à chaque filtre).
    const brancher = () => {
      $c.find("#se-i-lignes").on("input", ".se-i-ligne input[data-zone]", (ev) => {
        const $l = $(ev.currentTarget).closest(".se-i-ligne"), code = $l.attr("data-item"), e = etat[code], l = d.lignes.find((x) => x.item_code === code);
        const v = String(ev.currentTarget.value).replace(",", ".");
        if (ev.currentTarget.validity.badInput || (v !== "" && !Number.isFinite(+v))) return;
        e.cases[$(ev.currentTarget).attr("data-zone")] = v === "" ? null : +v;
        const t = totalDe(e), ec = t == null ? null : r6(t - l.qte_systeme);
        $l.toggleClass("fait", t != null).find(".tot").text(t == null ? "?" : se_q(t));
        $l.find(".ec").text(ec == null ? "" : se_signe(ec)).attr("class", "ec " + (ec ? (ec < 0 ? "neg" : "pos") : ""));
        bilan(); marquer(code);
      });
      $c.find("#se-i-lignes").on("keydown", ".se-i-ligne input[data-zone]", (ev) => {   // Entrée = case suivante
        if (ev.key !== "Enter") return;
        ev.preventDefault();
        const tous = $c.find(".se-i-ligne input[data-zone]:enabled").toArray(), i = tous.indexOf(ev.currentTarget);
        if (i >= 0 && i + 1 < tous.length) { tous[i + 1].focus(); tous[i + 1].select(); }
      });
      $c.find("#se-i-lignes").on("click", "[data-ajouter-zone]", (ev) => {
        const $l = $(ev.currentTarget).closest(".se-i-ligne"), code = $l.attr("data-item"), e = etat[code];
        const dlg = new frappe.ui.Dialog({ title: `📍 ${se_esc(code)} — trouvé à…`, fields: [{ fieldtype: "HTML", fieldname: "z" }],
          primary_action_label: "Ajouter l’emplacement", primary_action: async () => {
            const z = dlg.fields_dict.z.$wrapper.find("[data-choix]").val();
            dlg.hide();
            if (!z || e.colonnes.includes(z)) return;
            const r = (await frappe.call({ method: SE_INV + "ajouter_emplacement", args: { name, item_code: code, zone: z }, freeze: true })).message;
            const l = d.lignes.find((x) => x.item_code === code);
            l.zones = r.zones; l.zones_ajoutees = r.zones_ajoutees; e.ajoutees = r.zones_ajoutees;
            if (e.colonnes.length === 1 && e.colonnes[0] === SANS && e.cases[SANS] == null) { e.colonnes = []; delete e.cases[SANS]; }
            e.colonnes.push(z); e.cases[z] = null;
            frappe.show_alert({ message: `📍 ${se_esc(libZone(z))} ajouté aux emplacements de ${se_esc(code)}`, indicator: "green" }, 3);
            $c.find(`.se-i-ligne[data-item="${CSS.escape(code)}"]`).replaceWith(ligne(l));
            const inp = $c.find(`.se-i-ligne[data-item="${CSS.escape(code)}"] input[data-zone="${CSS.escape(z)}"]`)[0];
            if (inp) inp.focus();
          } });
        dlg.fields_dict.z.$wrapper.html(`<div class="se-note" style="margin-bottom:8px">Choisissez l’emplacement où vous avez trouvé cet article : il est <b>aussitôt ajouté aux emplacements de l’article</b> et une case s’ajoute pour y compter. Un ✕ sur la case permet de le retirer en cas d’erreur.</div>
          <select class="form-control" style="height:40px" data-choix>${optZones().replace(/<option value="">[^<]*<\/option>/, `<option value="">— choisir —</option>`)}</select>`);
        dlg.show();
      });
      $c.find("#se-i-lignes").on("click", "[data-retirer-zone]", (ev) => {
        ev.preventDefault();
        const $l = $(ev.currentTarget).closest(".se-i-ligne"), code = $l.attr("data-item"), e = etat[code], z = $(ev.currentTarget).attr("data-retirer-zone");
        const q = e.cases[z];
        frappe.confirm(`Retirer <b>${se_esc(libZone(z))}</b> des emplacements de <b>${se_esc(code)}</b> ?${q != null && q !== "" ? `<br>La quantité ${se_esc(q)} comptée dans cette case sera effacée.` : ""}`, async () => {
          await vider();
          const r = (await frappe.call({ method: SE_INV + "retirer_emplacement", args: { name, item_code: code, zone: z }, freeze: true })).message;
          const l = d.lignes.find((x) => x.item_code === code);
          l.zones = r.zones; l.zones_ajoutees = r.zones_ajoutees; e.ajoutees = r.zones_ajoutees;
          e.colonnes = e.colonnes.filter((c) => c !== z); delete e.cases[z];
          if (!e.colonnes.length) { e.colonnes = [SANS]; e.cases[SANS] = null; }
          $c.find(`.se-i-ligne[data-item="${CSS.escape(code)}"]`).replaceWith(ligne(l));
          bilan();
        });
      });
    };
    brancher(); bilan(); peindre();
    let t = null;
    $c.find("#se-i-filtre").on("input", (ev) => { clearTimeout(t); t = setTimeout(() => { texte = (ev.target.value || "").toLowerCase().trim(); nAff = 100; peindre(); }, 250); });
    $c.find("#se-i-zone").on("change", (ev) => { zone = ev.currentTarget.value; nAff = 100; peindre(); });
    $c.find("#se-i-vues .se-chip[data-vue]").on("click", (ev) => { vue = $(ev.currentTarget).attr("data-vue"); $c.find("#se-i-vues .se-chip[data-vue]").each((_, el) => $(el).toggleClass("on", $(el).attr("data-vue") === vue)); nAff = 100; peindre(); });
    $c.find("#se-i-vues [data-tri]").on("click", (ev) => { parZone = !parZone; $(ev.currentTarget).toggleClass("on", parZone); nAff = 100; peindre(); });
    $c.find("#se-i-plus").on("click", () => { nAff += 100; peindre(); });
    $c.find("[data-retour]").on("click", async () => { await vider(); window.onbeforeunload = null; this.chargerInventaire(); });
    $c.find("[data-annuler]").on("click", () => {
      frappe.prompt({ fieldtype: "Small Text", fieldname: "motif", label: "Motif (facultatif)" }, async (v) => {
        await vider();
        await frappe.call({ method: SE_INV + "annuler_inventaire", args: { name, motif: v.motif || null }, freeze: true });
        window.onbeforeunload = null;
        frappe.show_alert({ message: "Inventaire annulé — aucun mouvement de stock", indicator: "orange" }, 4);
        this.chargerInventaire();
      }, "Annuler l’inventaire (le comptage est conservé, rien ne bouge)", "Confirmer");
    });
    $c.find("[data-cloturer]").on("click", async () => {
      await vider();
      let b = (await frappe.call({ method: SE_INV + "bilan_cloture", args: { name }, freeze: true })).message;
      const libelle = (b) => b.a_rapprocher.length ? `Passer l’écriture (${b.a_rapprocher.length} article${b.a_rapprocher.length > 1 ? "s" : ""})` : "Clôturer sans écriture";
      const dlg = new frappe.ui.Dialog({ title: "✅ Clôturer l’inventaire", size: "large", fields: [{ fieldtype: "HTML", fieldname: "b" }, { fieldtype: "Small Text", fieldname: "note", label: "Note (facultatif)" }],
        primary_action_label: libelle(b),
        primary_action: async (v) => {
          dlg.hide();
          const r = (await frappe.call({ method: SE_INV + "cloturer_inventaire", args: { name, note: v.note || null }, freeze: true, freeze_message: "Rapprochement du Magasin…" })).message;
          window.onbeforeunload = null;
          frappe.msgprint({ title: "Inventaire clôturé", indicator: r.nb_ecarts ? "orange" : "green",
            message: `${r.nb_comptes} article(s) comptés, ${r.nb_non_comptes} non comptés (inchangés), <b>${r.nb_ecarts} écart(s)</b>${r.nb_ecarts ? ` · valeur nette ${se_esc(se_argent(r.valeur_ecarts))} · manquants ${se_esc(se_argent(r.valeur_manquants))}` : ""}<br>`
              + ((r.ecritures || []).length ? `Écritures de stock : ${r.ecritures.map((e) => se_lien(e.doctype, e.name)).join(" · ")} (${r.nb_rapproches} article(s)).` : "Aucune écriture : rien à rapprocher.")
              + (r.nb_zones_ajoutees ? `<br>📍 ${r.nb_zones_ajoutees} emplacement(s) ajouté(s) aux articles pendant l’inventaire.` : "") + (r.nb_sans_taux ? `<br>⚠️ ${r.nb_sans_taux} article(s) sans taux de valorisation : exclus, à régler sur la fiche article puis à rapprocher à la main.` : "") });
          this.chargerInventaire();
        } });
      const li = (x, txt) => `<li>${se_esc(x.item_name || x.item_code)} <span class="se-note">(${se_esc(x.item_code)})</span> ${txt}</li>`;
      // Taux de valorisation : affiché et modifiable par les responsables (ceux qui voient les valeurs). Un taux saisi
      // prime sur l'automatique et sort l'article de « sans taux » ; vide = retour à l'automatique.
      const taux = (x) => !d.voir_valeur ? "" : `<label class="se-i-taux"><span>taux</span><input type="number" inputmode="decimal" min="0" step="any" class="form-control" data-taux-item="${se_esc(x.item_code)}" value="${x.taux_saisi ? se_esc(x.taux_saisi) : ""}" placeholder="${x.taux ? se_esc(se_q(x.taux)) : "à saisir"}" title="Taux de valorisation (DT) : vide = automatique"></label>${x.taux_saisi ? `<span class="se-note">✏️ saisi</span>` : ""}`;
      const rendre = (b) => dlg.fields_dict.b.$wrapper.html(`<div class="se-resume">
        <div><b>${b.nb_comptes}</b> article(s) comptés sur ${b.nb_lignes} · <b>${b.nb_non_comptes}</b> non comptés : <b>ils ne bougent pas</b>.</div>
        <div><b class="${b.nb_ecarts ? "neg" : "pos"}">${b.nb_ecarts} écart(s)</b>${b.nb_ecarts && d.voir_valeur ? ` · valeur nette ${se_esc(se_argent(b.valeur_ecarts))} · manquants ${se_esc(se_argent(b.valeur_manquants))}` : ""}</div>
        ${b.nb_negatifs ? `<div class="se-alerte">${b.nb_negatifs} article(s) resteront en stock négatif après clôture pour suivre les pièces manquantes.${b.nb_ajustements_negatifs ? " Leurs écarts seront enregistrés par des mouvements de stock." : ""}</div>` : ""}
        <div>${b.a_rapprocher.length ? `Les écritures de stock sur le Magasin vont ajuster <b>${b.a_rapprocher.length}</b> article(s) :` : "Aucun article à rapprocher : la clôture ne passe pas d’écriture."}</div>
        ${b.a_rapprocher.length ? `<ul class="se-tours" style="max-height:220px;overflow:auto">${b.a_rapprocher.map((x) => li(x, x.taux_seul ? `quantité inchangée (${se_q(x.qte_actuelle)}) · <span class="neg">taux ${se_q(x.taux_actuel)} → <b>${se_q(x.taux)}</b> DT</span> ${taux(x)}` : `${se_q(x.qte_actuelle)} → <b>${se_q(x.qte_rapprochee)}</b> <span class="${x.ecart < 0 ? "neg" : "pos"}">(${se_signe(x.ecart)})</span>${d.voir_valeur ? ` · ${se_argent(x.valeur_ecart)}` : ""}${x.taux_saisi && Math.abs(x.taux_saisi - x.taux_actuel) > 1e-6 ? ` · <span class="neg">taux ${se_q(x.taux_actuel)} → ${se_q(x.taux)}</span>` : ""} ${taux(x)}`)).join("")}</ul>` : ""}
        ${b.nb_taux_seuls ? `<div class="se-note">${b.nb_taux_seuls} article(s) sans écart de quantité entrent dans l’écriture pour leur <b>nouveau taux de valorisation</b> seulement.</div>` : ""}
        ${b.bouges.length ? `<div class="se-alerte" style="margin-top:6px">⚠️ ${b.bouges.length} article(s) ont bougé entre leur comptage et maintenant : l’écart mesuré au comptage est appliqué au stock du moment (système actuel + écart).</div>
          <ul class="se-tours" style="max-height:160px;overflow:auto">${b.bouges.map((x) => li(x, `compté ${se_q(x.qte_comptee)} quand le système disait ${se_q(x.qte_systeme)} ; maintenant ${se_q(x.qte_actuelle)} → <b>${se_q(x.qte_rapprochee)}</b>`)).join("")}</ul>` : ""}
        ${b.sans_taux.length ? `<div class="se-alerte">⚠️ ${b.sans_taux.length} article(s) sans taux de valorisation : <b>exclus</b> de l’écriture${d.voir_valeur ? " — saisissez un taux pour les inclure" : " (à régler sur la fiche article)"}.</div><ul class="se-tours">${b.sans_taux.map((x) => li(x, `→ <b>${se_q(x.qte_rapprochee)}</b> ${taux(x)}`)).join("")}</ul>` : ""}
        ${b.zones_nouvelles.length ? `<div class="se-note" style="margin-top:6px">📍 ${b.zones_nouvelles.length} article(s) ont reçu un nouvel emplacement pendant cet inventaire (déjà sur la fiche article) : ${b.zones_nouvelles.slice(0, 5).map((x) => `${se_esc(x.item_code)} → ${se_esc(x.zones.join(", "))}`).join(" · ")}${b.zones_nouvelles.length > 5 ? " …" : ""}.</div>` : ""}
      </div>`);
      rendre(b);
      // Saisie d'un taux : enregistrée au changement, puis l'aperçu est recalculé (listes, valeurs, bouton).
      // Les saisies sont SÉRIALISÉES : deux « change » rapprochés feraient deux sauvegardes concurrentes de la
      // même fiche (TimestampMismatch 417 constaté sous Playwright).
      let file = Promise.resolve();
      dlg.fields_dict.b.$wrapper.on("change", "[data-taux-item]", (ev) => {
        const code = $(ev.currentTarget).attr("data-taux-item"), val = ev.currentTarget.value;
        file = file.then(async () => {
          try {
            await frappe.call({ method: SE_INV + "definir_taux", args: { name, item_code: code, taux: val === "" ? null : +val }, freeze: true });
            b = (await frappe.call({ method: SE_INV + "bilan_cloture", args: { name } })).message;
            rendre(b); dlg.get_primary_btn().text(libelle(b));
          } catch (e) { frappe.show_alert({ message: "Taux non enregistré", indicator: "red" }); }
        });
      });
      dlg.show();
    });
    window.scrollTo({ top: 0 });
  }
}

// ── 🚢 Conteneurs : réception d'un conteneur d'import (09/12/2026, reception_conteneur.py) ─────────────────────────
// La direction pose la date d'entrée en magasin d'une commande d'achat d'import validée ; celui qui range (Hedi) compte
// PAR CARTON : cartons pleins reçus × pièces trouvées dans un carton ouvert + pièces en plus, puis la zone où c'est
// rangé ; « Tout est compté et rangé » ; la direction valide (réception d'achat en brouillon) ou renvoie.
const SE_VC = "customization_app.reception_conteneur.";
const se_jour = (d) => (d ? frappe.datetime.str_to_user(String(d).slice(0, 10)) : "");

Object.assign(StockEntrepots.prototype, {
  /** Fiches qui attendent MON geste : la direction valide ; les autres comptent (à partir du jour d'entrée). */
  async conteneursATraiter() {
    try {
      const e = (await frappe.call({ method: SE_VC + "etat" })).message || {};
      this.etatVC = e;
      if (!e.autorise) return [];
      return (e.ouvertes || []).filter((v) => (e.valideur ? v.statut === "À valider" : v.statut === "En cours" && !v.pas_commence));
    } catch (err) { return []; }
  },

  bandeauConteneur(v) {
    const pleine = (v.echeances || [])[0];
    return `<div class="se-bandeau"><div class="t">🚢 Conteneur ${se_esc(v.fournisseur || v.purchase_order)} — ${v.statut === "À valider" ? "terminé, à valider" : "à compter et ranger"}</div>
      <div class="d">Entré le ${se_jour(v.entree_magasin)} · ${v.nb_comptees}/${v.nb_lignes} lignes comptées${pleine && v.statut === "En cours" ? ` · prime pleine jusqu’au ${se_jour(pleine.jusqu_au)}` : ""}</div>
      <button type="button" class="btn btn-primary btn-sm" data-vc="${se_esc(v.name)}">${v.statut === "À valider" ? "🔍 Vérifier et valider" : "📦 Compter"}</button></div>`;
  },

  /** Les échéances de la prime : 100 % jusqu'au…, 50 %…, 20 %… ; celle qui court en vert. */
  echeancesVC(v) {
    const ref = v.termine_le && v.statut !== "En cours" ? String(v.termine_le).slice(0, 10) : frappe.datetime.get_today();
    let courante = false;
    return `<div class="se-vc-ech">${(v.echeances || []).map((e) => {
      const passe = ref > e.jusqu_au, on = !passe && !courante;
      if (on) courante = true;
      return `<span class="${on ? "on" : passe ? "passe" : ""}">${Math.round(e.part * 100)} % (${se_argent(e.prime)}) jusqu’au ${se_jour(e.jusqu_au)}</span>`;
    }).join("")}${!courante && (v.echeances || []).length ? `<span class="passe">au-delà : rien</span>` : ""}</div>`;
  },

  async chargerConteneurs() {
    const $c = this.$r.find("#se-vc-contenu");
    const e = (await frappe.call({ method: SE_VC + "etat" })).message || {};
    if (this.conteneur || this.comptage || this.onglet !== "verif") return;
    if (!e.autorise) { $c.empty(); return; }
    const carte = (v) => `<div class="se-card"><div class="t">🚢 ${se_esc(v.fournisseur || "")} · ${se_lien("Purchase Order", v.purchase_order)}${v.conteneur_no ? ` · conteneur ${v.conteneur_no}` : ""}</div>
        <div class="plan">Entré en magasin le <b>${se_jour(v.entree_magasin)}</b>${v.pas_commence ? " (à venir)" : ""} · 👤 ${se_esc(v.responsable_nom || "personne")} · ${v.nb_comptees}/${v.nb_lignes} lignes comptées${v.nb_ecarts ? ` · <b class="neg">${v.nb_ecarts} écart(s)</b>` : ""}${v.renvois ? ` · renvoyé ${v.renvois}×` : ""}</div>
        ${v.motif_renvoi && v.statut === "En cours" ? `<div class="se-alerte">↩️ ${se_esc(v.motif_renvoi)}</div>` : ""}
        ${this.echeancesVC(v)}
        ${v.statut === "À valider" ? `<div class="plan">✅ Tout compté et rangé le ${se_jour(v.termine_le)} : ${v.jours} j → ${Math.round((v.part_delai || 0) * 100)} %${e.valideur ? "" : ` — <span class="se-attente">à valider par Wassim ou Nejib</span>`}</div>` : ""}
        <button type="button" class="btn btn-primary" data-vc="${se_esc(v.name)}">${v.statut === "À valider" ? (e.valideur ? "🔍 Vérifier et valider" : "Voir") : v.nb_comptees ? "📦 Reprendre le comptage" : "📦 Compter"}</button></div>`;
    const fermee = (v) => `<div class="se-v-h" data-vc="${se_esc(v.name)}"><span class="d">${se_jour(v.valide_le || v.entree_magasin)}</span>
        <span class="n">${v.statut === "Validée" ? `✅ ${se_esc(v.fournisseur || "")} · ${v.jours} j → ${Math.round((v.part_delai || 0) * 100)} % · prime ${se_argent(v.prime)}${v.purchase_receipt ? ` · réception ${se_esc(v.purchase_receipt)}` : ""}` : `✖️ ${se_esc(v.fournisseur || "")} annulée${v.motif_annulation ? ` · ${se_esc(v.motif_annulation)}` : ""}`}</span><span class="v"></span><span class="fleche">▶</span></div>`;
    const ouvertes = e.ouvertes || [];
    $c.html(`<div class="se-titre">🚢 Conteneurs</div>
      ${e.direction ? `<div class="se-note" style="margin:0 2px 8px">Posez la date d’entrée en magasin d’une commande d’achat d’import validée : la fiche s’ouvre pour ${se_esc((e.responsable_defaut || {}).nom || "le responsable du stock")}, le compte à rebours de sa prime part de ce jour.
        <div style="margin-top:6px"><button type="button" class="btn btn-default btn-sm" data-vc-lancer>🚢 Conteneur entré en magasin${e.a_lancer ? ` (${e.a_lancer} commande${e.a_lancer > 1 ? "s" : ""})` : ""}</button></div></div>` : ""}
      ${ouvertes.map(carte).join("") || `<div class="se-note" style="margin:0 2px 10px">Aucun conteneur en cours.</div>`}
      ${(e.fermees || []).length ? `<div class="se-v-hist" style="margin-bottom:12px">${e.fermees.map(fermee).join("")}</div>` : ""}
      <div class="se-titre">🚐 Stocks des employés</div>`);
    $c.find("[data-vc]").on("click", (ev) => { this.conteneur = $(ev.currentTarget).attr("data-vc"); this.ouvrirConteneur(this.conteneur); });
    $c.find("[data-vc-lancer]").on("click", () => this.lancerConteneur(e));
  },

  async lancerConteneur(e) {
    const cdes = (await frappe.call({ method: SE_VC + "commandes_a_recevoir" })).message || [];
    if (!cdes.length) {
      frappe.msgprint("Aucune commande d’achat d’import validée à recevoir. Créez-la depuis la Liste Commande Import (🧾 Commandes d’achat), puis validez-la.");
      return;
    }
    const libelle = (c) => `${c.name} · ${c.supplier}${c.custom_lci_conteneur ? ` · conteneur ${c.custom_lci_conteneur}` : ""} · ${c.nb_lignes} lignes`;
    const d = new frappe.ui.Dialog({
      title: "🚢 Conteneur entré en magasin",
      fields: [
        { fieldtype: "Select", fieldname: "commande", label: "Commande d’achat", reqd: 1, options: cdes.map((c) => ({ value: c.name, label: libelle(c) })), default: cdes[0].name },
        { fieldtype: "Date", fieldname: "entree", label: "Entrée en magasin", reqd: 1, default: frappe.datetime.get_today(),
          description: "Le jour où le conteneur est déchargé chez nous : le compte à rebours de la prime part de ce jour." },
        { fieldtype: "Link", fieldname: "responsable", label: "Compte et range", options: "Employee", default: (e.responsable_defaut || {}).name,
          description: "Il reçoit la tâche et la prime du conteneur." },
      ],
      primary_action_label: "Ouvrir la vérification",
      primary_action: async (v) => {
        const name = (await frappe.call({ method: SE_VC + "lancer", args: v, freeze: true, freeze_message: "Ouverture de la vérification…" })).message;
        d.hide();
        frappe.show_alert({ message: `${name} ouverte`, indicator: "green" }, 5);
        this.conteneur = name;
        this.ouvrirConteneur(name);
        this.chargerAttente();
      },
    });
    d.show();
  },

  /** La feuille du conteneur : une carte par ligne, regroupées par marque d'expédition (ce qui est écrit sur les cartons). */
  async ouvrirConteneur(name, filtre) {
    this.conteneur = name;
    this.filtreVC = filtre || this.filtreVC || "a_faire";
    const d = (await frappe.call({ method: SE_VC + "detail", args: { name } })).message;
    if (this.conteneur !== name || this.onglet !== "verif") return;
    this.$r.find("#se-v-contenu").hide();
    const $c = this.$r.find("#se-vc-contenu");
    const f = d.fiche, peutCompter = f.actions.includes("compter"), dir = d.valideur;
    const zonesOpt = (l) => {
      const siennes = l.zones_article || [];
      const autres = d.zones.filter((z) => !siennes.includes(z.name));
      const code = (n) => (d.zones.find((z) => z.name === n) || {}).code || n;
      return `<option value="">— zone —</option>` + siennes.map((z) => `<option value="${se_esc(z)}">★ ${se_esc(code(z))}</option>`).join("")
        + autres.map((z) => `<option value="${se_esc(z.name)}">${se_esc(z.code)}</option>`).join("");
    };
    const visibles = d.lignes.filter((l) => this.filtreVC === "tout" || (this.filtreVC === "ecarts" ? l.compte && (l.ecart || l.abimees) : !l.compte));
    const carte = (l) => {
      const ec = l.compte && ((l.ecart != null && Math.abs(l.ecart) > 1e-6) || l.abimees > 0);
      const attendu = l.cartons_attendus
        ? `📦 <b>${l.cartons_attendus} carton${l.cartons_attendus > 1 ? "s" : ""}</b> attendu${l.cartons_attendus > 1 ? "s" : ""} · ouvrez-en <b>${l.a_ouvrir}</b> au hasard et comptez leurs pièces`
        : "📦 Nombre de cartons inconnu : comptez les cartons, ouvrez-en un sur dix";
      const res = l.compte ? `<div class="se-vc-res">Compté <b>${se_q(l.qte_comptee)}</b>${l.qte_attendue != null ? ` · attendu ${se_q(l.qte_attendue)}${l.qte_par_carton ? ` (${se_q(l.qte_par_carton)} par carton)` : ""} · <b class="${l.ecart < 0 ? "neg" : l.ecart > 0 ? "pos" : ""}">${l.ecart ? `écart ${se_signe(l.ecart)}` : "✓ conforme"}</b>` : ""}${l.abimees ? ` · <b class="neg">${se_q(l.abimees)} abîmée(s)</b>` : ""}${l.zone ? ` · rangé en ${se_esc((d.zones.find((z) => z.name === l.zone) || {}).code || l.zone)}` : ""}${l.compte_par ? ` <span class="se-note">— ${se_esc(l.compte_par)}</span>` : ""}</div>` : "";
      const saisie = peutCompter ? `<div class="se-vc-grille">
          <div><label>Cartons pleins reçus</label><input type="number" min="0" step="1" inputmode="numeric" data-k="cartons_recus" value="${l.compte || l.cartons_recus ? l.cartons_recus : ""}"></div>
          <div><label>Pièces dans un carton ouvert</label><input type="number" min="0" step="any" inputmode="decimal" data-k="pieces_par_carton" value="${l.compte || l.pieces_par_carton ? l.pieces_par_carton : ""}"></div>
          <div><label>Pièces en plus (carton entamé, vrac)</label><input type="number" min="0" step="any" inputmode="decimal" data-k="pieces_en_plus" value="${l.pieces_en_plus || ""}"></div>
          <div><label>Dont abîmées</label><input type="number" min="0" step="any" inputmode="decimal" data-k="abimees" value="${l.abimees || ""}"></div>
          <div><label>Rangé en</label><select data-k="zone">${zonesOpt(l)}</select></div>
          <div><label>Commentaire</label><input type="text" data-k="commentaire" value="${se_esc(l.commentaire || "")}"></div>
        </div>
        <div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap">
          ${l.cartons_attendus ? `<button type="button" class="btn btn-default btn-sm" data-tous="${se_esc(l.name)}">📦 Les ${l.cartons_attendus} cartons sont là</button>` : ""}
          <button type="button" class="btn btn-default btn-sm" data-photo="${se_esc(l.name)}">📷 Photo${l.photo ? " ✓" : ""}</button>
          <button type="button" class="btn btn-primary btn-sm" data-enr="${se_esc(l.name)}">💾 Enregistrer</button>
        </div>` : (l.commentaire ? `<div class="se-note">💬 ${se_esc(l.commentaire)}</div>` : "");
      return `<div class="se-vc-carte ${l.compte ? (ec ? "ecart" : "fait") : ""}" data-l="${se_esc(l.name)}">
        <div class="se-vc-marque">🏷️ ${se_esc(l.marque || l.item_code)}${l.compte ? " ✅" : ""}${l.hors_commande ? ` <span class="se-badge">hors commande</span>` : ""}</div>
        <div class="se-vc-art">${se_esc(l.item_code)} · ${se_esc(l.item_name || "")}</div>
        ${l.hors_commande ? "" : `<div class="se-vc-attendu">${attendu}</div>`}
        ${res}${saisie}${l.photo ? `<div style="margin-top:6px"><a href="${se_esc(l.photo)}" target="_blank">📷 photo</a></div>` : ""}</div>`;
    };
    const b = d.bilan, n = (k) => d.lignes.filter(k).length;
    $c.html(`<div class="se-note" style="margin:0 2px 8px"><span class="se-lien" data-vc-retour>← Conteneurs</span></div>
      <div class="se-card"><div class="t">🚢 ${se_esc(f.fournisseur || "")} · ${se_lien("Purchase Order", f.purchase_order)}${f.conteneur_no ? ` · conteneur ${f.conteneur_no}` : ""} · <span class="se-badge">${se_esc(f.statut)}</span></div>
        <div class="plan">Entré en magasin le <b>${se_jour(f.entree_magasin)}</b> · 👤 ${se_esc(f.responsable_nom || "")} · <b>${b.nb_comptees}/${b.nb_lignes}</b> comptées · ${b.nb_rangees} rangées${dir && b.nb_ecarts ? ` · <b class="neg">${b.nb_ecarts} écart(s) : −${se_q(b.manquants)} / +${se_q(b.surplus)} pièces, ${se_q(b.abimees)} abîmée(s)</b>` : ""}</div>
        ${this.echeancesVC(f)}
        ${f.motif_renvoi && f.statut === "En cours" ? `<div class="se-alerte">↩️ Renvoyé : ${se_esc(f.motif_renvoi)}</div>` : ""}
        ${f.statut === "À valider" ? `<div class="plan">✅ Tout compté et rangé le ${se_jour(f.termine_le)} par ${se_esc(f.termine_par || "")} : ${f.jours} j → ${Math.round((f.part_delai || 0) * 100)} %</div>` : ""}
        ${f.purchase_receipt ? `<div class="plan">🧾 Réception ${se_lien("Purchase Receipt", f.purchase_receipt)} (brouillon : ajoutez TVA, douane et transport, puis validez)</div>` : ""}
        ${peutCompter ? `<div class="se-note">Pour chaque marque : comptez les cartons pleins, ouvrez les cartons indiqués et comptez leurs pièces, ajoutez les pièces d’un carton entamé, choisissez la zone où vous rangez (★ = déjà rangé là), puis 💾.</div>` : ""}
      </div>
      <div class="se-sous-onglets">
        <span class="se-chip ${this.filtreVC === "a_faire" ? "on" : ""}" data-vc-f="a_faire">À compter (${n((l) => !l.compte)})</span>
        <span class="se-chip ${this.filtreVC === "tout" ? "on" : ""}" data-vc-f="tout">Tout (${d.lignes.length})</span>
        ${dir || f.statut !== "En cours" ? `<span class="se-chip ${this.filtreVC === "ecarts" ? "on" : ""}" data-vc-f="ecarts">Écarts (${n((l) => l.compte && (l.ecart || l.abimees))})</span>` : ""}
      </div>
      ${visibles.map(carte).join("") || `<div class="se-vide">${this.filtreVC === "a_faire" ? "Tout est compté." : "Rien ici."}</div>`}
      <div class="se-vc-barre">
        ${peutCompter ? `<button type="button" class="btn btn-default btn-sm" data-vc-ajout>＋ Article trouvé hors commande</button>
          <button type="button" class="btn btn-success" data-vc-fin>✅ Tout est compté et rangé</button>` : ""}
        ${f.actions.includes("valider") ? `<button type="button" class="btn btn-success" data-vc-valider>✅ Valider (réception en brouillon)</button>
          <button type="button" class="btn btn-default" data-vc-renvoyer>↩️ Renvoyer</button>` : ""}
        ${f.actions.includes("annuler") ? `<button type="button" class="btn btn-default btn-sm" data-vc-annuler>✖️ Annuler la fiche</button>` : ""}
      </div>`);
    d.lignes.forEach((l) => $c.find(`[data-l="${CSS.escape(l.name)}"] select[data-k="zone"]`).val(l.zone || (l.zones_article || [])[0] || ""));
    const lire = (nom) => {
      const $l = $c.find(`[data-l="${CSS.escape(nom)}"]`), v = (k) => $l.find(`[data-k="${k}"]`).val();
      return { name: nom, cartons_recus: v("cartons_recus") || 0, pieces_par_carton: v("pieces_par_carton") || 0,
               pieces_en_plus: v("pieces_en_plus") || 0, abimees: v("abimees") || 0, zone: v("zone") || null, commentaire: v("commentaire") || null };
    };
    const enregistrer = async (lignes) => {
      await frappe.call({ method: SE_VC + "enregistrer", args: { name, lignes: JSON.stringify(lignes) }, freeze: true });
      frappe.show_alert({ message: "Enregistré", indicator: "green" }, 2);
      this.ouvrirConteneur(name);
    };
    $c.find("[data-vc-retour]").on("click", () => { this.conteneur = null; this.chargerVerif(); });
    $c.find("[data-vc-f]").on("click", (ev) => this.ouvrirConteneur(name, $(ev.currentTarget).attr("data-vc-f")));
    $c.find("[data-tous]").on("click", (ev) => {
      const nom = $(ev.currentTarget).attr("data-tous"), l = d.lignes.find((x) => x.name === nom);
      $c.find(`[data-l="${CSS.escape(nom)}"] [data-k="cartons_recus"]`).val(l.cartons_attendus);
      $c.find(`[data-l="${CSS.escape(nom)}"] [data-k="pieces_par_carton"]`).focus();
    });
    $c.find("[data-enr]").on("click", (ev) => {
      const s = lire($(ev.currentTarget).attr("data-enr"));
      if (+s.cartons_recus > 0 && !(+s.pieces_par_carton > 0)) { frappe.msgprint("Ouvrez un carton et comptez ses pièces."); return; }
      enregistrer([s]);
    });
    $c.find("[data-photo]").on("click", (ev) => {
      const nom = $(ev.currentTarget).attr("data-photo");
      new frappe.ui.FileUploader({ doctype: "Verification Conteneur", docname: name, folder: "Home/Attachments", restrictions: { allowed_file_types: ["image/*"] },
        on_success: (file) => enregistrer([{ ...lire(nom), photo: file.file_url }]) });
    });
    $c.find("[data-vc-ajout]").on("click", () => {
      frappe.prompt({ fieldtype: "Link", fieldname: "item_code", options: "Item", label: "Article trouvé", reqd: 1 }, async (v) => {
        await frappe.call({ method: SE_VC + "ajouter_article", args: { name, item_code: v.item_code }, freeze: true });
        this.ouvrirConteneur(name, "a_faire");
      }, "＋ Article trouvé hors commande", "Ajouter");
    });
    $c.find("[data-vc-fin]").on("click", () => {
      frappe.confirm("Tout est compté et rangé ? Wassim ou Nejib valide ensuite, et c’est cette date qui compte pour la prime.", async () => {
        await frappe.call({ method: SE_VC + "terminer", args: { name }, freeze: true });
        frappe.show_alert({ message: "Terminé : à valider par Wassim ou Nejib", indicator: "green" }, 5);
        this.ouvrirConteneur(name, "tout");
        this.chargerAttente();
      });
    });
    $c.find("[data-vc-valider]").on("click", () => {
      frappe.confirm(`Valider ? Une réception d’achat en brouillon est créée aux quantités comptées${b.abimees ? " (abîmées déduites)" : ""}, les zones sont posées sur les articles. Rien ne bouge dans le stock avant que vous validiez la réception.`, async () => {
        const r = (await frappe.call({ method: SE_VC + "valider", args: { name }, freeze: true, freeze_message: "Création de la réception…" })).message;
        frappe.show_alert({ message: r.purchase_receipt ? `Réception ${r.purchase_receipt} créée (brouillon)` : "Validée (rien reçu)", indicator: "green" }, 6);
        this.ouvrirConteneur(name, "tout");
        this.chargerAttente();
      });
    });
    $c.find("[data-vc-renvoyer]").on("click", () => {
      frappe.prompt({ fieldtype: "Small Text", fieldname: "motif", label: "Ce qui manque (zone pas rangée, ligne à recompter…)", reqd: 1 }, async (v) => {
        await frappe.call({ method: SE_VC + "renvoyer", args: { name, motif: v.motif }, freeze: true });
        this.ouvrirConteneur(name, "tout");
        this.chargerAttente();
      }, "↩️ Renvoyer", "Renvoyer");
    });
    $c.find("[data-vc-annuler]").on("click", () => {
      frappe.prompt({ fieldtype: "Small Text", fieldname: "motif", label: "Motif", reqd: 1 }, async (v) => {
        await frappe.call({ method: SE_VC + "annuler", args: { name, motif: v.motif }, freeze: true });
        this.conteneur = null;
        this.chargerVerif();
        this.chargerAttente();
      }, "✖️ Annuler la fiche", "Annuler la fiche");
    });
  },
});
