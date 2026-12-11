// Affichage partagé des badges Paiement et Entretien dans le Desk.
(function () {
  if (window.aw_badges?.afficher) return;
  const M = "customization_app.badges_client.";
  const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
  const STYLES = {
    "À surveiller · Retour Aramex": ["📦", "#fffbeb", "#fcd34d", "#92400e"],
    "Attention impayé": ["⛔", "#fecaca", "#ef4444", "#7f1d1d"],
    "Mauvais payeur": ["🔴", "#fee2e2", "#fca5a5", "#7f1d1d"],
    "Anomalie": ["⚠️", "#fecaca", "#ef4444", "#7f1d1d"],          // une dette posée sur un client de comptoir
    "En retard": ["⏱", "#ffedd5", "#f97316", "#7c2d12"],
    "À rapprocher": ["?", "#f1f5f9", "#94a3b8", "#334155"],
    "Dette en cours": ["🟠", "#ffedd5", "#fdba74", "#7c2d12"],
    "À surveiller": ["🟡", "#fef9c3", "#fde047", "#713f12"],
    "En règle": ["✓", "#dcfce7", "#86efac", "#14532d"],
    "Aucun achat": ["○", "#f1f5f9", "#cbd5e1", "#334155"],
    "Fiable": ["🟢", "#dcfce7", "#86efac", "#14532d"],
    "À relancer": ["🔵", "#dbeafe", "#93c5fd", "#1e3a8a"],
    "Coûteux": ["🟤", "#ffedd5", "#fdba74", "#7c2d12"],
    "Nouveau": ["⚪", "#f1f5f9", "#cbd5e1", "#334155"],
    "Fait lui-même": ["🔧", "#ede9fe", "#c4b5fd", "#4c1d95"],
    "Hors service": ["⚫", "#e5e7eb", "#9ca3af", "#1f2937"],
    "Suivi par le partenaire": ["🤝", "#f3f4f6", "#d1d5db", "#4b5563"],
  };
  // Une mention, pas un classement du client : elle s'écrit seule, sans « Entretien : » devant, et sans nom arabe.
  const MENTIONS = { "Suivi par le partenaire": 1 };
  // Le nom du badge en tunisien, écrit en arabe (décision du 05/12/2026) : c'est lui qu'on lit en premier sur la
  // pastille, le nom français reste en dessous, plus petit. Les valeurs enregistrées, les filtres et le journal
  // gardent le nom français : ici on ne change que l'affichage.
  const ARABE = {
    "Attention impayé": "انتباه: مبلغ غير مدفوع",
    "Mauvais payeur": "ما يخلّصش فيسع",          // « ne paie pas vite » : sa correction du 05/12/2026
    "Dette en cours": "عليه فلوس",
    "À surveiller": "ردّ بالك",
    "En règle": "أمورو منظّمة",
    "Aucun achat": "ما شرى شي",
    "Fiable": "مضمون",
    "À relancer": "فكّرو",
    "Coûteux": "يتعّب",
    "Nouveau": "جديد",
    "Hors service": "ما عادش معانا",
    "Fait lui-même": "يبدّل وحدو",                    // « il change tout seul » (06/12/2026, ma proposition)
  };
  const arabe = (badge) => ARABE[badge] || "";

  function pastille_compacte(badge) {
    const style = STYLES[badge];
    if (!style) return "";
    const ar = arabe(badge);
    return `<span class="aw-badge-compact" style="background:${style[1]};color:${style[3]}">
      ${ar ? `<bdi lang="ar" dir="rtl">${esc(ar)}</bdi>` : ""}<span>${esc(__(badge))}</span></span>`;
  }

  function puce_complete(badge, prefixe) {
    const s = STYLES[badge];
    if (!s) return "";
    const francais = `${prefixe && !MENTIONS[badge] ? esc(prefixe) + " : " : ""}${esc(__(badge))}`;
    const ar = arabe(badge);
    return `<span class="aw-badge-client" style="display:inline-flex;align-items:center;gap:6px;
      padding:2px 10px 3px;border-radius:10px;white-space:nowrap;vertical-align:middle;line-height:1.2;background:${s[1]};
      border:1px solid ${s[2]};color:${s[3]}"><span style="font-size:11px">${s[0]}</span><span style="display:inline-flex;
      flex-direction:column;align-items:center">${ar ? `<span dir="rtl" lang="ar" style="font-size:14px;font-weight:700">${esc(ar)}</span>
      <span style="font-size:10px;font-weight:600;opacity:.85">${francais}</span>`
      : `<span style="font-size:11px;font-weight:700">${francais}</span>`}</span></span>`;
  }

  const style = document.createElement("style");
  style.textContent = `
    .aw-badge-compact { display:inline-flex; flex-wrap:wrap; align-items:center; column-gap:4px;
      max-width:100%; padding:2px 5px; border-radius:5px; vertical-align:middle; font-size:10px; line-height:1.2; font-weight:600; }
    .aw-badge-compact > * { white-space:nowrap; }
    .aw-badge-compact bdi { font-size:11px; }
    .aw-info-ancre { display:inline-flex; vertical-align:middle; }
    .aw-info-bouton { display:inline-flex; border:0; background:transparent; color:inherit; padding:0;
      border-radius:5px; font:inherit; cursor:help; }
    .aw-info-bouton:focus-visible { outline:2px solid var(--primary,#2563eb); outline-offset:2px; }
    .aw-info-bulle { position:fixed; inset:auto; margin:0; width:min(340px,calc(100vw - 16px));
      max-height:calc(100dvh - 16px); overflow:auto; overscroll-behavior:contain; box-sizing:border-box;
      border:1px solid var(--border-color,#d1d5db); border-radius:10px; padding:14px 16px;
      background:var(--card-bg,#fff); color:var(--text-color,#1f2937); box-shadow:0 6px 24px rgba(0,0,0,.16);
      font-family:inherit; font-size:13px; font-weight:400; line-height:1.45;
      text-align:start; text-transform:none; white-space:normal; overflow-wrap:anywhere; cursor:default; }
    .aw-info-bulle:popover-open { display:grid; gap:9px; }
    .aw-info-titre { display:flex; align-items:center; justify-content:space-between; gap:8px; }
    .aw-info-titre > strong { font-size:15px; }
    .aw-info-etat { color:var(--text-muted,#475569); font-size:12px; font-weight:600; }
    .aw-info-motif { display:block; }
    .aw-info-chiffres { display:grid; grid-template-columns:repeat(auto-fit,minmax(80px,1fr)); gap:8px; padding:8px 10px;
      background:var(--subtle-fg,#f3f4f6); border-radius:6px; color:var(--text-muted,#475569); font-size:12px; }
    .aw-info-chiffres strong { display:block; color:var(--text-color,#1f2937); font-size:15px; font-variant-numeric:tabular-nums; }
    .aw-info-section { display:grid; gap:4px; padding-top:8px; border-top:1px solid var(--border-color,#d1d5db); }
    .aw-info-date::first-letter { text-transform:uppercase; }
    .aw-info-piece { display:flex; flex-wrap:wrap; justify-content:space-between; gap:0 8px; font-size:12px; }
    .aw-info-piece > span { color:var(--text-muted,#475569); }
    .aw-info-piece bdi { font-variant-numeric:tabular-nums; }
    .aw-info-contenu, .aw-info-repli[open] { display:grid; gap:9px; }
    .aw-info-repli summary { cursor:pointer; }
    .aw-info-etat { text-align:end; }
    .aw-fiche-verification { display:block; margin-top:4px; color:var(--text-muted,#475569); }
  `;
  document.head.append(style);

  function lien_piece(type, nom) {
    return `<a href="/app/${type}/${encodeURIComponent(nom)}"><bdi>${esc(nom)}</bdi></a>`;
  }

  function texte_fiche(badge) {
    const info = badge.infobulle || {}, remise = info.remise_a_verifier;
    const types = new Map([[info.echeance?.facture, "sales-invoice"], [remise?.facture, "sales-invoice"],
      [remise?.piece, "payment-entry"]].filter(([nom]) => nom));
    if (!types.size) return esc(badge.detail);
    const noms = [...types.keys()].sort((a, b) => b.length - a.length)
      .map(nom => nom.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
    const references = new RegExp("(" + noms.join("|") + ")", "g");
    const avec_liens = phrase => phrase.split(references)
      .map((texte, i) => i % 2 ? lien_piece(types.get(texte), texte) : esc(texte)).join("");
    const texte = badge.detail || "", debut = remise?.motif ? texte.indexOf(remise.motif) : -1;
    if (debut <= 0) return avec_liens(texte);
    return avec_liens(texte.slice(0, debut)) +
      `<span class="aw-fiche-verification">${avec_liens(texte.slice(debut))}</span>`;
  }

  function detail_paiement(paiement) {
    const info = paiement.infobulle || {}, echeance = info.echeance, remise = info.remise_a_verifier;
    const motifs = info.motifs?.length ? info.motifs : [paiement.detail].filter(Boolean);
    const dt = montant => Number(montant).toFixed(3) + " DT";
    const pieces = echeance ? [["Commande", echeance.commande], ["Bon de livraison", echeance.bl],
      ["Facture", echeance.facture]].filter(([, reference]) => reference) : [];
    return `${motifs.map(m => `<span class="aw-info-motif">${esc(m)}</span>`).join("")}
      ${info.solde_en_retard != null ? `<span class="aw-info-chiffres">
        <span>Solde en retard<strong>${dt(info.solde_en_retard)}</strong></span>
        <span>Retard maximal<strong>${Number(info.retard_max_jours)} jour${info.retard_max_jours > 1 ? "s" : ""}</strong></span></span>` : ""}
      ${echeance ? `<span class="aw-info-section"><strong class="aw-info-date">${esc(echeance.libelle)} ${esc(echeance.date)}</strong>
        ${echeance.profil || echeance.source ? `<span>${[echeance.source, echeance.profil].filter(Boolean).map(esc).join(" · ")}</span>` : ""}
        ${pieces.map(([type, ref]) => `<span class="aw-info-piece"><span>${type}</span><bdi>${esc(ref)}</bdi></span>`).join("")}</span>` : ""}
      ${remise ? `<span class="aw-info-section">${motifs.includes(remise.motif) ? "" : `<strong>${esc(remise.motif)}</strong>`}
        <span class="aw-info-piece"><span>Facture</span>${lien_piece("sales-invoice", remise.facture)}</span>
        <span class="aw-info-piece"><span>Règlement</span>${lien_piece("payment-entry", remise.piece)}</span>
        <span>Remise attendue le ${esc(remise.limite)}.</span><span>Date bancaire retenue le ${esc(remise.banque)}.</span></span>` : ""}
      ${info.montant_sans_bl_date || (info.a_rapprocher && !remise) ? `<span class="aw-info-section"><strong>À rapprocher</strong>
        <span>${info.montant_sans_bl_date ? `<b>${dt(info.montant_sans_bl_date)}</b> affectés à des commandes livrées. Le bon de livraison daté reste à identifier.`
          : "Certaines pièces restent à rapprocher."}</span></span>` : ""}`;
  }

  function detail_entretien(b) {
    const info = b.infobulle || {};
    const motifs = info.motifs || [b.detail].filter(Boolean);
    const chiffres = [["Entretiens payés", info.entretiens], ["Relances", info.relances],
      ["Annulations du client", info.annulations]].filter(([, n]) => n != null);
    const dates = [["Dernier entretien payé", info.dernier_le], ["Dernier achat de cartouches", info.cartouches_le]]
      .filter(([, date]) => date);
    return `${motifs.map(m => `<span class="aw-info-motif">${esc(m)}</span>`).join("")}
      ${chiffres.length ? `<span class="aw-info-section"><strong>Sur les 24 derniers mois</strong>
        <span class="aw-info-chiffres">${chiffres.map(([texte, n]) => `<span>${texte}<strong>${esc(n)}</strong></span>`).join("")}</span></span>` : ""}
      ${dates.length ? `<span class="aw-info-section">${dates.map(([texte, date]) =>
        `<span class="aw-info-piece"><span>${texte}</span><bdi>${esc(date)}</bdi></span>`).join("")}</span>` : ""}`;
  }

  const details_clients = new Map();
  let prochain_id = 0;

  async function enrichir(bulle, placer) {
    const {client, famille, badge} = bulle.dataset;
    if (!client) return;
    if (!details_clients.has(client)) {
      const lecture = lire(client, true);
      details_clients.set(client, lecture);
      setTimeout(() => {
        if (details_clients.get(client) === lecture) details_clients.delete(client);
      }, 60000);
    }
    const fiche = await details_clients.get(client);
    const b = fiche?.[famille];
    if (!bulle.isConnected || b?.badge !== badge || !b.detail) return;
    bulle.querySelector(".aw-info-contenu").innerHTML = famille === "entretien" ? detail_entretien(b) : detail_paiement(b);
    delete bulle.dataset.client;
    placer?.();
  }

  function afficher(b, {famille = "paiement", nom, client, compact = false, prefixe} = {}) {
    if (!b?.badge) return "";
    const puce = (compact ? pastille_compacte(b.badge) : puce_complete(b.badge, prefixe)) || esc(b.badge);
    const retour = b.badge === "À surveiller · Retour Aramex";
    const type = retour ? "Retour Aramex" : famille === "entretien" ? "Entretien" : "Paiement";
    const enrichissement = client && !retour && !b.infobulle
      ? `data-client="${esc(client)}" data-famille="${esc(famille)}" data-badge="${esc(b.badge)}"` : "";
    if (!b.detail && !b.infobulle && !enrichissement) return puce;
    const id = "aw-info-badge-" + ++prochain_id;
    const contenu = `<span class="aw-info-titre"><strong>${esc(nom || type)}</strong>
      <span class="aw-info-etat">${esc(nom ? type + " · " + b.badge : b.badge)}</span></span>
      <span class="aw-info-contenu">${b.detail || b.infobulle
        ? (famille === "entretien" ? detail_entretien(b) : detail_paiement(b)) : "Motif détaillé indisponible."}</span>`;
    if (!HTMLElement.prototype.showPopover) return `<details class="aw-info-repli" ${enrichissement}>
      <summary>${puce}</summary>${contenu}</details>`;
    return `<span class="aw-info-ancre"><button type="button" class="aw-info-bouton"
      popovertarget="${id}" popovertargetaction="show" aria-describedby="${id}">${puce}</button>
      <span id="${id}" class="aw-info-bulle" popover="auto" role="tooltip" ${enrichissement}>${contenu}</span></span>`;
  }

  function pastille(badge, detail, prefixe) {
    return afficher({badge, detail}, {prefixe, famille: prefixe === __("Entretien") ? "entretien" : "paiement"});
  }

  // Le journal conserve le motif du nouveau badge à la date du changement.
  function badge_journal(valeur, df, doc) {
    if (!valeur || !Object.hasOwn(STYLES, valeur)) return esc(valeur);
    const apres = df.fieldname === "apres";
    const jour = doc.jour ? frappe.datetime.str_to_user(doc.jour) : "";
    const titre = apres ? "Badge attribué" : "Badge précédent";
    const contexte = jour ? `Changement du ${jour}.` : "Changement enregistré dans le journal.";
    const detail = [contexte, apres && doc.detail].filter(Boolean).join(" ");
    return afficher({badge: valeur, detail}, {famille: (doc.famille || "").toLowerCase(),
      nom: [doc.nom_client || doc.client, titre].filter(Boolean).join(" · "), compact: true});
  }

  // Les lignes conservent aussi le motif visible pour la personne qui appelle le client.
  function badges_client(b, entretien, client, nom, avec_detail, prefixePaiement) {
    if (!b) return "";
    return ["paiement", "retour_aramex", ...(entretien === false ? [] : ["entretien"])].map(famille => {
      const info = b[famille];
      if (!info?.badge) return "";
      const pas = afficher(info, {famille, client: b.client ? null : client, nom: nom || client,
        prefixe: famille === "entretien" ? __("Entretien") : famille === "paiement" ? prefixePaiement : ""});
      return avec_detail ? `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">${pas}
        <span>${texte_fiche(info)}</span></div>` : pas;
    }).filter(Boolean).join(" ");
  }
  const pastilles = (b, entretien, client, nom, prefixePaiement) => badges_client(b, entretien, client, nom, false, prefixePaiement);
  const lignes = (b, entretien, client, nom) => badges_client(b, entretien, client, nom, true);

  function activer_infobulles() {

    let visible, minuterie;
    function placer() {
      if (!visible?.isConnected || !visible.matches(":popover-open")) return;
      const bouton = visible.previousElementSibling.getBoundingClientRect();
      const largeur = document.documentElement.clientWidth, hauteur = window.innerHeight;
      if (!bouton.width || bouton.right <= 0 || bouton.left >= largeur || bouton.bottom <= 0 || bouton.top >= hauteur) {
        visible.hidePopover();
        return;
      }
      const {width, height} = visible.getBoundingClientRect(), marge = 8;
      const aDroite = bouton.right + width + 2 * marge <= largeur;
      const aGauche = bouton.left >= width + 2 * marge;
      const x = aDroite ? bouton.right + marge : aGauche ? bouton.left - width - marge : bouton.left;
      const y = aDroite || aGauche ? bouton.top : bouton.bottom + height + 2 * marge <= hauteur
        ? bouton.bottom + marge : bouton.top - height - marge;
      visible.style.left = Math.max(marge, Math.min(x, largeur - width - marge)) + "px";
      visible.style.top = Math.max(marge, Math.min(y, hauteur - height - marge)) + "px";
    }
    document.addEventListener("toggle", e => {
      if (e.target.matches("details.aw-info-repli[open]")) enrichir(e.target);
      if (!e.target.classList.contains("aw-info-bulle")) return;
      if (e.newState === "open") {
        visible = e.target;
        placer();
        enrichir(visible, placer);
      } else if (visible === e.target) visible = null;
    }, true);
    if (!HTMLElement.prototype.showPopover) return;
    $(document).on("pointerenter focusin", ".aw-info-ancre", function(e) {
      clearTimeout(minuterie);
      if (e.pointerType === "touch") return;
      const aide = this.querySelector("[popover]");
      aide.showPopover();
      visible = aide;
      placer();
    }).on("pointerleave focusout", ".aw-info-ancre", function(e) {
      if (e.pointerType === "touch" || (e.relatedTarget instanceof Node && this.contains(e.relatedTarget))) return;
      const aide = this.querySelector("[popover]");
      clearTimeout(minuterie);
      minuterie = setTimeout(() => {
        if (aide.isConnected && !this.matches(":hover") && !this.querySelector(":focus-visible")) aide.hidePopover();
      }, 180);
    });
    document.addEventListener("scroll", placer, true);
    window.addEventListener("resize", placer);
  }

  // Les cartes et les lignes du Desk ont leur propre action au clic.
  document.addEventListener("click", e => {
    if (e.target.closest?.(".aw-info-ancre, .aw-info-repli")) e.stopPropagation();
  }, true);
  activer_infobulles();

  const journal = frappe.listview_settings["Badge Client Journal"] ||= {};
  journal.add_fields = [...new Set([...(journal.add_fields || []), "famille", "nom_client", "client", "jour", "detail"])];
  journal.formatters = {...journal.formatters, avant: badge_journal, apres: badge_journal};
  frappe.ui.form.on("Badge Client Journal", {
    refresh(frm) {
      for (const nom of ["avant", "apres"]) {
        const champ = frm.fields_dict[nom];
        champ.df.formatter = (value, df, options, doc) => badge_journal(value, df, doc);
        champ.refresh();
      }
    },
  });

  // ── Bandeau en haut d'une fiche (client, commande) ──
  function bandeau(frm, b, entretien) {
    const $zone = frm.$wrapper.find(".form-layout").first();
    $zone.find("> .aw-badges-fiche").remove();
    const contenu = lignes(b, entretien, b?.client, frm.doc.customer_name);
    if (!contenu) return;
    const p = b.paiement || {};
    const rouge = p.badge === "Mauvais payeur" || p.badge === "Attention impayé" || p.badge === "Anomalie";
    $zone.prepend(`<div class="aw-badges-fiche" style="margin:10px 15px 0;padding:8px 12px;border-radius:8px;font-size:13px;
      display:flex;flex-direction:column;gap:6px;background:${rouge ? "#fef2f2" : "var(--bg-light-gray,#f8fafc)"};
      border:1px solid ${rouge ? "#fca5a5" : "var(--border-color,#e2e8f0)"}">${contenu}</div>`);
  }

  async function lire(client, facultatif = false) {
    if (!client) return null;
    try {
      return (await frappe.call({ method: M + "pour_fiche", args: {client, facultatif: Number(facultatif)}, quiet: facultatif, silent: facultatif })).message || null;
    } catch (e) {
      return null;                                   // un badge ne doit jamais gêner la saisie
    }
  }

  frappe.ui.form.on("Customer", {
    async refresh(frm) {
      frm.$wrapper.find(".form-layout > .aw-badges-fiche").remove();
      if (frm.is_new()) return;
      const nom = frm.doc.name, b = await lire(nom);
      if (frm.doc.name !== nom) return;
      bandeau(frm, b, true);
      for (const famille of ["paiement", "entretien"]) {
        const champ = frm.fields_dict["custom_badge_" + famille];
        if (!champ?.df.read_only) continue;
        champ.df.formatter = (valeur, df, options, doc) => {
          if (!valeur || !doc) return esc(valeur);
          const direct = doc.name === b?.client && b[famille]?.badge === valeur;
          const info = direct ? b[famille] : {badge: valeur, detail: doc[df.fieldname + "_detail"]};
          return afficher(info, {famille, client: direct ? null : doc.name, nom: doc.customer_name || doc.name, compact: true});
        };
        champ.refresh();
      }
    },
  });

  // Commande client : « ce client doit X DT » dès qu'on choisit le client, et tant que la commande est ouverte.
  async function sur_commande(frm, alerte) {
    frm.$wrapper.find(".form-layout > .aw-badges-fiche").remove();
    const client = frm.doc.customer;
    if (!client) return;
    const b = await lire(client);
    if (frm.doc.customer !== client) return;
    frm.__badge_client_commande = {client, paiement:b?.paiement, retour_aramex:b?.retour_aramex};
    frm.layout.wrapper.trigger("badge-paiement-lu");
    if (!b) return;
    bandeau(frm, b, false);
    const p = b.paiement || {};
    if (alerte && (p.badge === "Attention impayé" || p.badge === "Mauvais payeur" || p.badge === "Dette en cours" || p.badge === "Anomalie"))
      frappe.show_alert({ message: `${afficher(p, {nom: frm.doc.customer_name || client})} — ${esc(p.detail)}`, indicator: p.badge === "Dette en cours" ? "orange" : "red" }, 12);
  }
  frappe.ui.form.on("Sales Order", {
    refresh(frm) { sur_commande(frm, false); },
    customer(frm) { sur_commande(frm, true); },
  });

  // ── Cartes (listes d'appel, rattrapage) : une place par client, remplie en un seul appel ──
  const connus = Object.create(null);                 // client → badges (mémoire de la page)
  let version_profils = 0;
  let minuterie = null;
  async function lire_liste(clients) {
    const badges = Object.create(null);
    for (let debut = 0; debut < clients.length; debut += 500) {
      const lot = clients.slice(debut, debut + 500);
      const r = await frappe.call({method: M + "pour_clients", args: {clients: lot}});
      Object.assign(badges, r.message);
    }
    return badges;
  }

  async function remplir() {
    const version = version_profils;
    minuterie = null;
    const places = Array.from(document.querySelectorAll(".aw-badge-place:not([data-fait])"));
    if (!places.length) return;
    const a_lire = [...new Set(places.map(p => p.dataset.badgeClient).filter(c => c && !Object.hasOwn(connus, c)))];
    try {
      const r = await lire_liste(a_lire);
      if (version !== version_profils) return;
      a_lire.forEach(c => { connus[c] = r[c] || null; });
    } catch (e) {
      return;
    }
    places.forEach((p) => {
      p.dataset.fait = "1";
      const client = p.dataset.badgeClient;
      p.innerHTML = (p.dataset.badgeDetail === "1" ? lignes : pastilles)(connus[client], p.dataset.badgeEntretien !== "0", client);
    });
  }
  function demander() {
    if (minuterie) clearTimeout(minuterie);
    minuterie = setTimeout(remplir, 250);
    setTimeout(remplir, 1500);                       // une carte dessinée un peu plus tard
  }
  // opts : { entretien: false } pour n'afficher que le paiement ; { detail: true } pour une ligne par badge, phrase comprise.
  window.badge_client_html = function (client, opts) {
    if (!client) return "";
    demander();
    const detail = !!(opts && opts.detail);
    return `<span class="aw-badge-place" data-badge-client="${esc(client)}" data-badge-entretien="${opts && opts.entretien === false ? "0" : "1"}"
      data-badge-detail="${detail ? "1" : "0"}"
      style="${detail ? "display:flex;flex-direction:column;gap:4px" : "display:inline-flex;gap:4px;flex-wrap:wrap"}"></span>`;
  };

  // ── « Que veulent dire les badges ? » : l'explication de chaque classification (écrans d'appel) ──
  // Le texte vient du serveur (legende) avec les seuils réellement réglés. opts.ouvert : dépliée la première fois.
  let texte_legende = null;
  async function legende($place, opts) {
    if (!$place || !$place.length) return;
    try {
      texte_legende = texte_legende || (await frappe.call({ method: M + "legende" })).message || [];
    } catch (e) {
      return;                                        // une explication ne doit jamais gêner l'écran
    }
    if (!texte_legende.length) return;
    const familles = texte_legende.map((f) => `<div style="flex:1 1 260px;min-width:0">
        <div style="font-weight:700;font-size:12px">${esc(__(f.famille))}
          <span style="font-weight:400;color:var(--text-muted,#6b7280)"> — ${esc(f.sous_titre)}</span></div>
        ${f.badges.map((b) => `<div style="display:flex;gap:8px;align-items:center;margin-top:6px">
          <span style="flex:0 0 auto">${afficher({badge: b.badge, detail: b.phrase}, {famille: f.famille.toLowerCase()})}</span><span>${esc(b.phrase)}</span></div>`).join("")}
      </div>`).join("");
    // Dépliée ou repliée : le choix de la personne est gardé sur son poste ; sans choix, opts.ouvert décide.
    const garde = localStorage.getItem("aw_badges_legende");
    const ouvert = garde === null ? !!(opts && opts.ouvert) : garde === "1";
    $place.html(`<details class="aw-badges-legende"${ouvert ? " open" : ""} style="border:1px solid var(--border-color,#e2e8f0);
      border-radius:8px;background:var(--bg-light-gray,#f8fafc);padding:8px 12px;font-size:12px;line-height:1.4">
      <summary style="cursor:pointer;font-weight:700;font-size:12px">🏷 ${esc(__("Que veulent dire les badges ?"))}</summary>
      <div style="display:flex;flex-wrap:wrap;gap:12px 24px;margin-top:8px">${familles}</div></details>`);
    $place.find("details").on("toggle", function () { localStorage.setItem("aw_badges_legende", this.open ? "1" : "0"); });
  }

  window.aw_badges = { afficher, pastille, pastille_compacte, pastilles, lignes, legende, arabe, lire, lire_liste, oublier() {
    version_profils++;
    details_clients.clear();
    Object.keys(connus).forEach(c => delete connus[c]);
  } };
  function profils_actualises() {
    window.aw_badges.oublier();
    document.querySelectorAll(".aw-badge-place[data-fait]").forEach(p => delete p.dataset.fait);
    demander();
    $(document).trigger("profils-paiement-actualises");
  }
  const ecouter_profils = () => frappe.realtime?.on("profils_paiement_actualises", profils_actualises);
  if (frappe.realtime?.socket) ecouter_profils();
  else $(document).one("app_ready", ecouter_profils);
})();
