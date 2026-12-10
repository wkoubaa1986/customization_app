// 🏷 Badges de comportement des clients (05/12/2026) — customization_app.badges_client.
// Deux badges : Paiement (Attention impayé / Mauvais payeur / Dette en cours / À surveiller ; rien = il paie bien) et Entretien (Fiable /
// À relancer / Coûteux / Nouveau / Hors service ; « Suivi par le partenaire » = une mention grise, pas un jugement).
// Toute la règle est côté serveur ; ici on ne fait qu'afficher — le nom
// en tunisien (écrit en arabe) d'abord, le nom français en dessous, plus petit :
//   - en haut de la fiche client (les deux, le paiement relu en direct) ;
//   - en haut d'une commande client (le paiement seulement, + une alerte quand on choisit le client) ;
//   - sur les cartes des listes d'appel : window.badge_client_html(client) pose une place, remplie en un seul appel.
(function () {
  const M = "customization_app.badges_client.";
  const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));
  const STYLES = {
    "À surveiller · Retour Aramex": ["📦", "#fffbeb", "#fcd34d", "#92400e"],
    "Attention impayé": ["⛔", "#fecaca", "#ef4444", "#7f1d1d"],
    "Mauvais payeur": ["🔴", "#fee2e2", "#fca5a5", "#7f1d1d"],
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

  function pastille_compacte(badge, detail) {
    const style = STYLES[badge];
    if (!style) return "";
    const ar = arabe(badge);
    return `<span class="aw-badge-compact" title="${esc(detail || "")}" style="background:${style[1]};color:${style[3]}">
      ${ar ? `<bdi lang="ar" dir="rtl">${esc(ar)}</bdi>` : ""}<span>${esc(__(badge))}</span></span>`;
  }

  function pastille(badge, detail, prefixe) {
    const s = STYLES[badge];
    if (!s) return "";
    const francais = `${prefixe && !MENTIONS[badge] ? esc(prefixe) + " : " : ""}${esc(__(badge))}`;
    const ar = arabe(badge);
    return `<span class="aw-badge-client" title="${esc(detail || "")}" style="display:inline-flex;align-items:center;gap:6px;
      padding:2px 10px 3px;border-radius:10px;white-space:nowrap;vertical-align:middle;line-height:1.2;background:${s[1]};
      border:1px solid ${s[2]};color:${s[3]}"><span style="font-size:11px">${s[0]}</span><span style="display:inline-flex;
      flex-direction:column;align-items:center">${ar ? `<span dir="rtl" lang="ar" style="font-size:14px;font-weight:700">${esc(ar)}</span>
      <span style="font-size:10px;font-weight:600;opacity:.85">${francais}</span>`
      : `<span style="font-size:11px;font-weight:700">${francais}</span>`}</span></span>`;
  }

  // Les pastilles d'un client (cartes). entretien = false : le paiement seulement.
  function pastilles(b, entretien) {
    if (!b) return "";
    return [pastille((b.paiement || {}).badge, (b.paiement || {}).detail),
            pastille((b.retour_aramex || {}).badge, (b.retour_aramex || {}).detail),
            entretien === false ? "" : pastille((b.entretien || {}).badge, (b.entretien || {}).detail, __("Entretien"))]
      .filter(Boolean).join(" ");
  }

  // Les mêmes, une ligne par badge avec sa phrase (« 1 entretien payé, 12 relances en 2 ans. ») : pour la carte d'appel,
  // où l'on doit savoir à qui l'on parle sans survoler une pastille (sur téléphone, une infobulle ne s'affiche pas).
  function lignes(b, entretien) {
    if (!b) return "";
    const p = b.paiement || {}, e = b.entretien || {}, r = b.retour_aramex || {};
    const ligne = (pas, detail) => `<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">${pas}
      <span>${esc(detail || "")}</span></div>`;
    return [p.badge ? ligne(pastille(p.badge, p.detail), p.detail) : "",
            r.badge ? ligne(pastille(r.badge, r.detail), r.detail) : "",
            entretien !== false && e.badge ? ligne(pastille(e.badge, e.detail, __("Entretien")), e.detail) : ""].join("");
  }

  // ── Bandeau en haut d'une fiche (client, commande) ──
  function bandeau(frm, b, entretien) {
    const $zone = frm.$wrapper.find(".form-layout").first();
    $zone.find("> .aw-badges-fiche").remove();
    const contenu = lignes(b, entretien);
    if (!contenu) return;
    const p = b.paiement || {};
    const rouge = p.badge === "Mauvais payeur" || p.badge === "Attention impayé";
    $zone.prepend(`<div class="aw-badges-fiche" style="margin:10px 15px 0;padding:8px 12px;border-radius:8px;font-size:13px;
      display:flex;flex-direction:column;gap:6px;background:${rouge ? "#fef2f2" : "var(--bg-light-gray,#f8fafc)"};
      border:1px solid ${rouge ? "#fca5a5" : "var(--border-color,#e2e8f0)"}">${contenu}</div>`);
  }

  async function lire(client) {
    if (!client) return null;
    try {
      return (await frappe.call({ method: M + "pour_fiche", args: { client } })).message || null;
    } catch (e) {
      return null;                                   // un badge ne doit jamais gêner la saisie
    }
  }

  frappe.ui.form.on("Customer", {
    async refresh(frm) {
      frm.$wrapper.find(".form-layout > .aw-badges-fiche").remove();
      if (frm.is_new()) return;
      const nom = frm.doc.name, b = await lire(nom);
      if (frm.doc.name === nom) bandeau(frm, b, true);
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
    if (alerte && (p.badge === "Attention impayé" || p.badge === "Mauvais payeur" || p.badge === "Dette en cours"))
      frappe.show_alert({ message: `<b>${esc(__(p.badge))}</b> — ${esc(p.detail)}`, indicator: p.badge === "Dette en cours" ? "orange" : "red" }, 12);
  }
  frappe.ui.form.on("Sales Order", {
    refresh(frm) { sur_commande(frm, false); },
    customer(frm) { sur_commande(frm, true); },
  });

  // ── Cartes (listes d'appel, rattrapage) : une place par client, remplie en un seul appel ──
  const connus = {};                                 // client → badges (mémoire de la page)
  let minuterie = null;
  async function remplir() {
    minuterie = null;
    const places = Array.from(document.querySelectorAll(".aw-badge-place:not([data-fait])"));
    if (!places.length) return;
    const a_lire = [...new Set(places.map((p) => p.dataset.badgeClient).filter((c) => c && !(c in connus)))];
    if (a_lire.length) {
      try {
        const r = (await frappe.call({ method: M + "pour_clients", args: { clients: a_lire } })).message || {};
        a_lire.forEach((c) => { connus[c] = r[c] || null; });
      } catch (e) {
        return;
      }
    }
    places.forEach((p) => {
      p.dataset.fait = "1";
      p.innerHTML = (p.dataset.badgeDetail === "1" ? lignes : pastilles)(connus[p.dataset.badgeClient], p.dataset.badgeEntretien !== "0");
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
          <span style="flex:0 0 auto">${pastille(b.badge, b.phrase)}</span><span>${esc(b.phrase)}</span></div>`).join("")}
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

  window.aw_badges = { pastille, pastille_compacte, pastilles, lignes, legende, arabe, lire, oublier: () => Object.keys(connus).forEach((c) => delete connus[c]) };
})();
