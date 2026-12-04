// 📇 Carte d'appel commune (05/12/2026) : le style et les petites aides partagés par les deux écrans où l'on appelle
// un client — la « Liste Appelle Entretien » (Client Script « Liste Appelle Entretien UI ») et le rapport « Liste
// Appels Rattrapage ». Un seul endroit pour que les deux restent alignés. Tout est préfixé « lae- ».
(function () {
  const esc = (v) => frappe.utils.escape_html(v == null ? "" : String(v));

  function style() {
    if (document.getElementById("lae-style")) return;
    $("<style id='lae-style'>").text(`
        .lae-grille .form-grid{min-width:0 !important}
        .lae-entete{display:flex;gap:8px 20px;align-items:flex-start;margin-bottom:8px}
        .lae-entete-champs,.lae-entete .lae-legende{flex:1 1 0;min-width:0}
        .lae-entete-champs .frappe-control{max-width:none !important}
        @media(max-width:991px){.lae-entete{flex-direction:column;align-items:stretch}}
        .lae-legende-ratt{margin:0 0 10px}
        .lae-card{border-left:5px solid var(--lae-left);background:var(--lae-bg);border-radius:8px;padding:12px 14px;
            margin-bottom:12px;box-shadow:0 1px 4px rgba(0,0,0,.08);color:#1f2937}
        .lae-top{display:flex;gap:8px 14px;align-items:flex-start;flex-wrap:wrap}
        .lae-who{flex:1 1 230px;min-width:0}
        .lae-nom{font-size:16px;font-weight:700;color:var(--lae-text) !important;text-decoration:none}
        .lae-nom:hover{text-decoration:underline}
        .lae-nomligne{display:flex;gap:6px 10px;align-items:center;flex-wrap:wrap}
        .lae-lieu{font-size:12px;color:#4b5563;margin-top:2px}
        .lae-tels{display:flex;gap:6px;flex-wrap:wrap}
        .lae-tel{display:inline-flex;align-items:center;gap:6px;padding:5px 12px;border-radius:8px;background:#fff;
            border:1px solid #cbd5e1;font-size:17px;font-weight:700;color:#0f172a !important;letter-spacing:.4px;
            white-space:nowrap;text-decoration:none !important}
        .lae-tel:hover{border-color:#2490ef}
        .lae-etat{display:inline-flex;align-items:center;gap:6px;padding:6px 10px;border-radius:999px;background:#fff;
            border:1px solid #e2e8f0;font-size:12px;font-weight:700;cursor:pointer;margin:0;white-space:nowrap}
        .lae-etat input{margin:0 !important}
        .lae-sec{margin-top:10px}
        .lae-lab{font-size:10px;font-weight:700;letter-spacing:.6px;text-transform:uppercase;color:#6b7280;margin-bottom:4px}
        .lae-ligne{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;margin-top:8px}
        .lae-ligne .lae-badges{flex:1 1 260px;min-width:0}
        .lae-ligne .lae-actions{margin-top:0}
        .lae-badges{font-size:12px}
        .lae-badges .aw-badge-place:empty{display:none !important}
        .lae-faits{display:flex;flex-wrap:wrap;gap:6px}
        .lae-fait{display:inline-flex;gap:6px;align-items:baseline;padding:3px 9px;border-radius:6px;background:#fff;
            border:1px solid #e2e8f0;font-size:12px}
        .lae-fait b{font-weight:700}
        .lae-fait.retard{border-color:#fdba74;background:#fff7ed}
        .lae-fait.retard span{color:#9a3412}
        .lae-fait span{color:#4b5563}
        .lae-card .hc-pieces{margin:6px 0 0}
        .lae-dire{margin-top:8px;padding:7px 10px;background:rgba(255,255,255,.75);border-radius:6px;font-size:12.5px;
            line-height:1.45;border-left:3px solid var(--lae-left)}
        .lae-dire .lae-mo{display:inline-block;margin-top:3px;font-weight:700}
        .lae-choix{display:flex;flex-wrap:wrap;gap:6px}
        .lae-choix-btn{padding:6px 12px;border-radius:8px;border:1px solid #cbd5e1;background:#fff;font-size:13px;
            font-weight:600;color:#1f2937;cursor:pointer;min-height:34px;line-height:1.2}
        .lae-choix-btn:hover{border-color:#64748b}
        .lae-choix-btn.on{background:var(--lae-on,#334155);border-color:var(--lae-on,#334155);color:#fff}
        .lae-choix-btn[disabled]{cursor:default;opacity:.5}
        .lae-choix-btn.on[disabled]{opacity:1}
        .lae-fige{margin:0 0 8px;padding:6px 10px;border-radius:6px;background:#f1f5f9;font-size:12px;color:#475569}
        .lae-veut{margin-top:8px;display:flex;flex-wrap:wrap;gap:6px 18px;font-size:12px;color:#4b5563;align-items:center}
        .lae-veut>span{display:inline-flex;gap:5px;align-items:center}
        .lae-veut .lae-choix-btn{padding:2px 10px;min-height:24px;font-size:12px;border-radius:999px}
        .lae-veut .lae-choix-btn.on[data-val='Oui']{background:#16a34a;border-color:#16a34a}
        .lae-veut .lae-choix-btn.on[data-val='Non']{background:#dc2626;border-color:#dc2626}
        .lae-actions{margin-top:12px;display:flex;flex-wrap:wrap;gap:8px;align-items:center}
        .lae-actions .lae-rdv{font-weight:700;border:none;color:#fff;padding:7px 14px;border-radius:8px;font-size:13px}
        .lae-rdv-pris{display:inline-flex;gap:6px;align-items:baseline;padding:6px 10px;border-radius:8px;background:#fff;
            border:1px solid #86efac;font-size:13px;font-weight:600;color:#14532d !important}
        .lae-rdv-pris.annule{border-color:#fca5a5;color:#7f1d1d !important}
        .lae-pied{margin-top:8px;font-size:11px;color:#6b7280}
        .lae-pied a{color:#1565c0;text-decoration:underline dotted}
        @media(max-width:600px){
            .lae-card{padding:12px 10px}
            .lae-tels{flex:1 1 100%}
            .lae-tel{flex:1 1 auto;justify-content:center;font-size:19px;padding:10px 12px}
            .lae-choix:not(.lae-mini) .lae-choix-btn{flex:1 1 calc(50% - 6px);min-height:44px}
            .lae-actions .lae-rdv{flex:1 1 100%;min-height:44px}
            .lae-ligne .lae-actions{flex:1 1 100%}
        }
        /* — rattrapage : le rendez-vous manqué — */
        .lae-rdvm{padding:6px 10px;border-radius:6px;background:#fff;border:1px solid #e2e8f0;font-size:12.5px;line-height:1.5;margin-bottom:4px}
        .lae-rdvm .lae-quoi{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:baseline}
        .lae-rdvm .lae-st{padding:1px 8px;border-radius:10px;font-size:11px;font-weight:700;white-space:nowrap}
        .lae-rdvm .lae-st.annule{background:#fee2e2;color:#b91c1c}
        .lae-rdvm .lae-st.ouvert{background:#fef3c7;color:#b45309}
        .lae-rdvm .lae-gris{color:#6b7280}
        .lae-rdvm a{color:#1565c0;text-decoration:underline dotted}
        .lae-rdvm .lae-txt{margin-top:3px;white-space:pre-wrap;color:#374151}
        .lae-faute{margin-top:8px;padding:6px 10px;border-radius:6px;background:#fee2e2;border:1px solid #f87171;font-size:12.5px;color:#991b1b;font-weight:700}
        .lae-prevenu{margin-top:6px;font-size:12.5px;font-weight:600;color:#5b21b6}
        .lae-passage{margin-top:4px;padding:6px 10px;border-radius:6px;background:#ecfdf5;border:1px solid #6ee7b7;font-size:12.5px;line-height:1.5;color:#064e3b}
        .lae-passage a{color:#1565c0;text-decoration:underline dotted}
        .lae-passage .lae-ici{margin-top:3px;color:#7c2d12}
        .lae-aide{margin-top:6px;font-size:11px;color:#6b7280}
        .lae-comptes{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:8px}
        .lae-compte{flex:1 1 120px;padding:10px 12px;border-radius:10px;background:#f8fafc;border:1px solid #e2e8f0;text-align:center}
        .lae-compte b{display:block;font-size:24px;line-height:1.1;color:#1f2937}
        .lae-compte span{font-size:11px;color:#6b7280}
        .lae-filtres{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:10px 12px;margin:0 0 10px;background:#f8f9fa;
            border-radius:8px;border:1px solid #e4e7ea}
        .lae-filtres select,.lae-filtres input{width:auto;font-size:12px;height:30px;padding:0 8px}
        @media(max-width:600px){.lae-filtres select,.lae-filtres input{flex:1 1 100%;height:38px;font-size:14px}}
    `).appendTo("head");
  }

  // « 22739190 » → « 22 739 190 » ; plusieurs numéros (un par ligne dans la fiche) → un bouton d'appel chacun.
  function tels(txt) {
    return String(txt || "").split(/[\n,;\/]+/).map((t) => t.trim()).filter(Boolean).map(function (t) {
      const chiffres = t.replace(/[^\d+]/g, "");
      const lisible = /^\d{8}$/.test(chiffres) ? chiffres.replace(/^(\d{2})(\d{3})(\d{3})$/, "$1 $2 $3") : t;
      return chiffres.length >= 8
        ? `<a class="lae-tel" href="tel:${esc(chiffres)}" title="Appeler">📞 ${esc(lisible)}</a>`
        : `<span class="lae-tel">${esc(t)}</span>`;
    }).join("");
  }

  // « 2026-12-04 13:30:00 » → « ven. 04/12 à 13:30 » (en français quel que soit le réglage de langue du compte).
  const JOURS = ["dim.", "lun.", "mar.", "mer.", "jeu.", "ven.", "sam."];
  function quand(dt) {
    const m = /^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}):(\d{2}))?/.exec(String(dt || ""));
    if (!m) return "";
    const j = new Date(+m[1], +m[2] - 1, +m[3]);
    return `${JOURS[j.getDay()]} ${m[3]}/${m[2]}` + (m[4] ? ` à ${m[4]}:${m[5]}` : "");
  }
  // Nombre de jours écoulés depuis une date (0 = aujourd'hui).
  function jours_depuis(dt) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(dt || ""));
    if (!m) return null;
    const a = new Date(+m[1], +m[2] - 1, +m[3]), n = new Date();
    return Math.round((new Date(n.getFullYear(), n.getMonth(), n.getDate()) - a) / 86400000);
  }
  function il_y_a(dt) {
    const n = jours_depuis(dt);
    if (n === null || n < 0) return "";
    return n === 0 ? "aujourd’hui" : n === 1 ? "hier" : `il y a ${n} jours`;
  }

  window.carte_appel = { esc, style, tels, quand, jours_depuis, il_y_a };
})();
