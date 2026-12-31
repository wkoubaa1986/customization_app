// Historique client — panneau commun aux écrans d'appel (demande du 07/10/2026).
//
// Utilisé par « Liste Appelle Entretien », « Liste Appels Rattrapage » et « Commandes à traiter » :
//   - window.historique_bouton_html(client)      → bouton 📜 ; un seul gestionnaire de clic global ouvre le panneau ;
//   - window.historique_pieces_html(client)      → emplacement de la ligne « 🔧 À proposer » d'une carte ;
//   - window.historique_remplir_pieces($racine)  → remplit en UN appel serveur tous les emplacements d'un écran.
// Le serveur (customization_app.historique_client) ne fait que lire, sauf la note d'appel.
(function () {
  if (window.ouvrir_historique_client) return;
  const M = "customization_app.historique_client.";
  const esc = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
  const jour = (d) => (d ? frappe.datetime.str_to_user(String(d).slice(0, 10)) : "");
  const heure = (d) => (d && String(d).length > 10 ? " " + String(d).slice(11, 16) : "");
  const lien = (doctype, nom, libelle) => nom
    ? `<a href="/app/${frappe.router.slug(doctype)}/${encodeURIComponent(nom)}" target="_blank" rel="noopener noreferrer">${esc(libelle || nom)}</a>` : "";
  let numero_panneau = 0;
  // Le partenaire (rôle « Partenaire » seul) ne voit pas l'historique de nos clients.
  const ROLES_INTERNES = ["Sales User", "Sales Manager", "Maintenance Manager", "System Manager"];
  const partenaire_seul = () => frappe.user.has_role("Partenaire") && !ROLES_INTERNES.some((r) => frappe.user.has_role(r));
  const STATUT = { retard: ["hc-r", "En retard"], bientot: ["hc-b", "Bientôt"], ok: ["hc-ok", "À jour"],
                   ancien: ["hc-a", "Ancien"], controle: ["hc-b", "À mesurer"] };

  function style() {
    if (document.getElementById("hc-style")) return;
    const css = `
      .hc-btn{font-size:11px;padding:1px 7px;border-radius:10px;border:1px solid var(--border-color);
        background:var(--control-bg);color:var(--text-color);cursor:pointer;white-space:nowrap}
      .hc-btn:hover{background:var(--fg-hover-color,rgba(0,0,0,.05))}
      .hc-pieces{font-size:11.5px;margin-top:3px;line-height:1.45}
      .hc-pieces:empty{display:none}
      .hc-pieces .hc-tag{display:inline-block;padding:0 6px;border-radius:9px;margin:1px 3px 1px 0}
      .hc-r{background:rgba(192,57,43,.13);color:#a93226}.hc-b{background:rgba(230,126,34,.15);color:#a35a00}
      .hc-ok{background:rgba(40,167,69,.13);color:#1e7e34}.hc-a{background:rgba(154,160,166,.18);color:#5f6368}
      .hc-wrap{font-size:12.5px}
      .hc-wrap h5{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--text-muted);
        margin:16px 0 6px;font-weight:600}
      .hc-wrap table{width:100%;border-collapse:collapse}
      .hc-wrap td,.hc-wrap th{padding:4px 7px;border-bottom:1px solid var(--border-color);vertical-align:top;text-align:left}
      .hc-wrap th{font-size:10.5px;color:var(--text-muted);text-transform:uppercase;font-weight:600;white-space:nowrap}
      .hc-wrap .m{color:var(--text-muted)}.hc-wrap .nw{white-space:nowrap}
      .hc-wrap .hc-vide{color:var(--text-muted);font-style:italic;padding:4px 0}
      .hc-wrap .hc-tete{display:flex;flex-wrap:wrap;gap:8px 18px;padding:8px 10px;border:1px solid var(--border-color);
        border-radius:8px;background:var(--control-bg)}
      .hc-wrap .hc-note{display:flex;gap:6px;margin-top:6px}
      .hc-wrap .hc-note textarea{flex:1;min-height:38px;font-size:12.5px;border:1px solid var(--border-color);
        border-radius:6px;padding:4px 7px;background:var(--control-bg);color:var(--text-color)}
      .hc-wrap .hc-pill{display:inline-block;padding:0 6px;border-radius:9px;font-size:11px;white-space:nowrap}
      .hc-wrap .hc-scroll{max-height:320px;overflow:auto;border:1px solid var(--border-color);border-radius:6px}
      .hc-wrap details summary{cursor:pointer;color:var(--text-muted);font-size:11.5px;margin:4px 0}
      .hc-wrap .hc-x{overflow-x:auto}
      .hc-wrap .hc-pcs{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:6px}
      .hc-wrap .hc-pc{background:var(--card-bg,#fff);border:1px solid var(--border-color);border-left-width:3px;border-radius:8px;padding:7px 10px}
      .hc-wrap .hc-pc.hc-r-bord{border-left-color:#c0392b}.hc-wrap .hc-pc.hc-b-bord{border-left-color:#e67e22}
      .hc-wrap .hc-pc.hc-ok-bord{border-left-color:#28a745}.hc-wrap .hc-pc.hc-a-bord{border-left-color:#9aa0a6}
      .hc-wrap .hc-pc-t{display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:3px}
      .hc-wrap .hc-pc-t b{font-size:13px}
      .hc-wrap .hc-pc-l{display:flex;flex-direction:column;margin-top:3px}
      .hc-wrap .hc-pc-l .k{font-size:10.5px;text-transform:uppercase;color:var(--text-muted);font-weight:600}
      .hc-wrap .hc-pc-msg{margin-top:5px;padding-top:5px;border-top:1px dashed var(--border-color);font-size:11.5px;color:var(--text-muted)}
      .hc-wrap .hc-ints{max-height:440px;padding:6px;background:var(--control-bg);display:flex;flex-direction:column;gap:6px}
      .hc-wrap .hc-avenir{max-height:none;border:1px solid var(--border-color);border-radius:6px}
      .hc-wrap .hc-avenir .hc-int{border-left:3px solid #e67e22}
      .hc-wrap .hc-int{background:var(--card-bg,#fff);border:1px solid var(--border-color);border-radius:8px;padding:8px 10px}
      .hc-wrap .hc-int-t{display:flex;flex-wrap:wrap;align-items:center;gap:6px 10px}
      .hc-wrap .hc-int-t b{font-size:13px}
      .hc-wrap .hc-int-type{font-weight:600}
      .hc-wrap .hc-int-ref{margin-left:auto;font-size:12px;white-space:nowrap}
      .hc-wrap .hc-int-m{display:flex;flex-wrap:wrap;gap:4px 16px;margin-top:4px;color:var(--text-color)}
      .hc-wrap .hc-int-m:empty{display:none}
      .hc-wrap .hc-int-l{display:inline-flex;flex-wrap:wrap;align-items:center;gap:5px}
      .hc-wrap .hc-int-b{display:flex;gap:8px;margin-top:5px;padding-top:5px;border-top:1px dashed var(--border-color)}
      .hc-wrap .hc-int-b .k{flex:0 0 62px;font-size:10.5px;text-transform:uppercase;color:var(--text-muted);font-weight:600;padding-top:1px}
      .hc-wrap .hc-int-b .v{flex:1;white-space:pre-wrap;word-break:break-word}
      .hc-wrap .hc-int-r .v{color:#a35a00}
      .hc-wrap .hc-int a{font-weight:600}
      .hc-dossier{--hc-accent:#16718a;--hc-accent-bg:rgba(22,113,138,.08);font-size:13px;line-height:1.5;color:var(--text-color)}
      .hc-dossier *{box-sizing:border-box}
      .hc-dossier [hidden]{display:none!important}
      .hc-dossier button:focus-visible,.hc-dossier summary:focus-visible{outline:2px solid var(--hc-accent);outline-offset:3px}
      .hc-dossier .hc-identite{display:flex;gap:14px;align-items:flex-start;margin:4px 0 20px;min-width:0}
      .hc-dossier .hc-avatar{flex:0 0 44px;height:44px;display:grid;place-items:center;border-radius:12px;background:var(--hc-accent-bg);color:var(--hc-accent);font-weight:600;font-size:17px}
      .hc-dossier .hc-identite-corps{min-width:0;flex:1;overflow-wrap:anywhere}
      .hc-dossier .hc-nom{font-size:23px;font-weight:600;line-height:1.3;margin:0 0 5px}
      .hc-dossier .hc-coordonnees{display:flex;gap:5px 16px;flex-wrap:wrap;color:var(--text-muted);font-size:12px}
      .hc-dossier .hc-resume{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-bottom:20px}
      .hc-dossier .hc-resume-carte{background:var(--control-bg);border:1px solid var(--border-color);border-radius:11px;padding:14px;min-width:0;overflow-wrap:anywhere}
      .hc-dossier .hc-resume-carte.hc-prochain{background:var(--hc-accent-bg)}
      .hc-dossier .hc-resume-libelle{color:var(--text-muted);font-size:12px;margin-bottom:8px}
      .hc-dossier .hc-resume-valeur{font-size:17px;font-weight:600;margin-bottom:5px;font-variant-numeric:tabular-nums}
      .hc-dossier .hc-resume-detail{font-size:12px;color:var(--text-muted)}
      .hc-dossier .hc-suivi{border:1px solid var(--border-color);border-radius:11px;margin-bottom:20px;overflow:hidden}
      .hc-dossier .hc-suivi-titre{display:flex;align-items:center;gap:8px;padding:12px 15px;font-weight:600}
      .hc-dossier .hc-compte{font-size:11px;border-radius:6px;padding:1px 7px;background:var(--control-bg);color:var(--text-muted);font-weight:500}
      .hc-dossier .hc-suivi-ligne{display:flex;align-items:flex-start;flex-wrap:wrap;gap:10px;padding:12px 15px;border-top:1px solid var(--border-color)}
      .hc-dossier .hc-suivi-icone{flex:0 0 24px;color:var(--hc-accent);font-size:18px;text-align:center}
      .hc-dossier .hc-suivi-visuels{display:flex;flex-direction:column;gap:6px;flex:0 0 64px}
      .hc-dossier .hc-suivi-visuels .hc-photo{width:64px;height:64px;flex-basis:64px}
      .hc-dossier .hc-suivi-corps{flex:1;min-width:0;overflow-wrap:anywhere}
      .hc-dossier .hc-suivi-references{display:grid;gap:3px;margin-top:6px;font-size:11px;color:var(--text-muted)}
      .hc-dossier .hc-suivi-proposition{flex:0 0 100%;min-width:0;padding-left:74px}
      .hc-dossier .hc-entretien-propose{padding:10px 12px;border:1px solid var(--border-color);border-radius:8px;background:var(--control-bg);margin-top:8px}
      .hc-dossier .hc-suivi-proposition .hc-entretien-propose{margin-top:0}
      .hc-dossier .hc-proposition-titre{font-size:12px;font-weight:600;color:var(--hc-accent);margin-bottom:7px}
      .hc-dossier .hc-proposition-articles{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,220px),1fr));gap:10px}
      .hc-dossier .hc-proposition-article{display:flex;align-items:center;gap:10px;min-width:0}
      .hc-dossier .hc-proposition-code{display:block;color:var(--text-muted);font-size:11px;margin-top:2px}
      .hc-dossier .hc-entretien-propose .hc-proposition-message{font-size:11px;color:var(--text-muted);margin:7px 0 0}
      @media(max-width:600px){.hc-dossier .hc-suivi-proposition{padding-left:0}}
      .hc-dossier .hc-suivi-ligne>a{max-width:100%;overflow-wrap:anywhere;font-size:12px}
      .hc-dossier .hc-suivi-ligne p{margin:3px 0 0;color:var(--text-muted);font-size:12px}
      .hc-dossier .hc-suivi-plus{padding:0 15px 10px}
      .hc-dossier .hc-suivi-plus .hc-suivi-ligne{padding-left:0;padding-right:0}
      .hc-dossier .hc-onglets{display:flex;gap:8px 22px;flex-wrap:wrap;border-bottom:1px solid var(--border-color);margin-bottom:20px}
      .hc-dossier .hc-onglet{border:0;border-bottom:2px solid transparent;padding:10px 0;background:transparent;color:var(--text-muted);font-size:13px;font-weight:600;cursor:pointer}
      .hc-dossier .hc-onglet[aria-selected="true"]{border-bottom-color:var(--hc-accent);color:var(--hc-accent)}
      .hc-dossier .hc-section-titre{display:flex;justify-content:space-between;align-items:center;gap:8px 14px;flex-wrap:wrap;margin-bottom:12px}
      .hc-dossier .hc-section-titre h4{font-size:17px;font-weight:600;margin:0}
      .hc-dossier .hc-section-titre .m{font-size:12px}
      .hc-dossier .hc-filtres{display:flex;flex-wrap:wrap;gap:7px;margin-bottom:18px}
      .hc-dossier .hc-filtre{border:1px solid var(--border-color);background:var(--card-bg,var(--bg-color));color:var(--text-muted);border-radius:8px;padding:6px 12px;font-size:12px;cursor:pointer}
      .hc-dossier .hc-filtre[aria-pressed="true"]{background:var(--hc-accent);border-color:var(--hc-accent);color:#fff}
      .hc-dossier .hc-evenement{display:grid;grid-template-columns:32px minmax(0,1fr);gap:12px;position:relative}
      .hc-dossier .hc-evenement:not(:last-child)::before{content:"";position:absolute;left:15px;top:33px;bottom:0;width:1px;background:var(--border-color)}
      .hc-dossier .hc-evenement-icone{width:32px;height:32px;display:grid;place-items:center;border-radius:50%;background:var(--control-bg);color:var(--text-muted);font-size:16px}
      .hc-dossier .hc-evenement-icone.hc-bleu{color:var(--hc-accent);background:var(--hc-accent-bg)}
      .hc-dossier .hc-evenement-corps{min-width:0;padding:2px 0 20px;overflow-wrap:anywhere}
      .hc-dossier .hc-evenement-entete{display:flex;gap:6px 12px;align-items:center;flex-wrap:wrap;margin-bottom:5px;font-size:12px;color:var(--text-muted)}
      .hc-dossier .hc-evenement-titre{font-size:14px;font-weight:600;margin:0}
      .hc-dossier .hc-evenement-texte{font-size:12.5px;margin:5px 0 0;white-space:pre-wrap;overflow-wrap:anywhere}
      .hc-dossier .hc-evenement details{margin-top:7px}
      .hc-dossier details>summary{font-size:12px;color:var(--hc-accent);cursor:pointer}
      .hc-dossier .hc-detail{margin-top:8px;padding:12px;background:var(--control-bg);border-radius:8px;font-size:12px;overflow-wrap:anywhere}
      .hc-dossier .hc-detail p{margin:0 0 6px;white-space:pre-wrap}
      .hc-dossier .hc-detail p:last-child{margin-bottom:0}
      .hc-dossier .hc-plus{display:flex;justify-content:center;gap:10px;flex-wrap:wrap;padding:12px 0;border-top:1px solid var(--border-color)}
      .hc-dossier .hc-pagination{color:var(--text-muted);font-size:11.5px;margin-top:8px}
      .hc-dossier .hc-note{margin-top:18px;padding-top:15px;border-top:1px solid var(--border-color);display:block}
      .hc-dossier .hc-note label{font-size:12px;font-weight:600}
      .hc-dossier .hc-note textarea{display:block;width:100%;min-height:70px;margin:6px 0 8px}
      .hc-dossier .hc-note-actions{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
      .hc-dossier .hc-pcs{grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:12px}
      .hc-dossier .hc-pc{padding:14px}
      .hc-dossier .hc-pc-l{margin-top:10px}
      .hc-dossier .hc-estimation{padding:10px 12px;background:var(--control-bg);border-radius:8px;font-size:12px;color:var(--text-muted);margin-bottom:12px}
      .hc-dossier .hc-commandes{display:grid;gap:12px}
      .hc-dossier .hc-commande{border:1px solid var(--border-color);border-radius:10px;padding:14px;min-width:0;overflow-wrap:anywhere}
      .hc-dossier .hc-commande-tete{display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap}
      .hc-dossier .hc-commande-dates{display:flex;gap:8px 22px;flex-wrap:wrap;margin:10px 0;color:var(--text-muted);font-size:12px}
      .hc-dossier .hc-commande ul{margin:8px 0;padding-left:20px}
      .hc-dossier .hc-bons{margin-top:20px}
      .hc-dossier .hc-bon{border:1px solid var(--border-color);border-radius:10px;padding:14px;margin-bottom:10px;overflow-wrap:anywhere}
      .hc-dossier .hc-equipements{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}
      .hc-dossier .hc-article-ligne{display:flex;align-items:center;gap:12px;padding:10px 0;min-width:0}
      .hc-dossier .hc-article-ligne+.hc-article-ligne{border-top:1px solid var(--border-color)}
      .hc-dossier .hc-article-libelle{min-width:0;flex:1;overflow-wrap:anywhere;font-size:12px}
      .hc-dossier .hc-article-libelle>a{display:block;font-weight:600}
      .hc-dossier .hc-article-libelle .m{font-size:11px}
      .hc-photo{display:inline-flex;align-items:center;justify-content:center;flex:0 0 56px;width:56px;height:56px;padding:3px;border:1px solid var(--border-color);border-radius:8px;background:var(--card-bg,var(--bg-color));color:var(--text-muted);overflow:hidden;vertical-align:middle}
      button.hc-photo{cursor:zoom-in}
      .hc-photo img{display:block;width:100%;height:100%;object-fit:contain;background:#fff;border-radius:5px}
      .hc-photo .hc-photo-echec,.hc-photo-apercu .hc-photo-echec{display:none}
      .hc-photo .hc-photo-echec,.hc-photo.hc-sans-photo{font-size:10px;line-height:1.25;text-align:center;overflow-wrap:anywhere}
      .hc-photo.hc-photo-error img,.hc-photo-apercu.hc-photo-error img{display:none}
      .hc-photo.hc-photo-error .hc-photo-echec,.hc-photo-apercu.hc-photo-error .hc-photo-echec{display:block}
      button.hc-photo:disabled{cursor:default}
      .hc-photo-apercu{display:flex;flex-direction:column;align-items:center;gap:12px;text-align:center;overflow-wrap:anywhere}
      .hc-photo-apercu>img{display:block;width:auto;max-width:100%;height:auto;max-height:65vh;object-fit:contain;background:#fff;border-radius:8px}
      .hc-photo-apercu .hc-photo-echec{padding:35px 20px;color:var(--text-muted)}
      .hc-dialog-photo .modal-title{min-width:0;overflow-wrap:anywhere;white-space:normal}
      .hc-dialog-atelier .modal-title{min-width:0;overflow-wrap:anywhere;white-space:normal}
      .hc-dossier .hc-atelier-dossiers{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,260px),1fr));gap:10px;margin-bottom:18px}
      .hc-dossier .hc-atelier-carte{border:1px solid var(--border-color);border-radius:9px;padding:12px;min-width:0;overflow-wrap:anywhere}
      .hc-dossier .hc-atelier-carte-tete{display:flex;justify-content:space-between;align-items:flex-start;gap:8px;flex-wrap:wrap;margin-bottom:7px}
      .hc-dossier .hc-atelier-actions{display:flex;align-items:center;gap:8px 14px;flex-wrap:wrap;margin-top:8px;font-size:12px}
      .hc-dossier .hc-atelier-infos{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:12px;margin:16px 0}
      .hc-dossier .hc-atelier-info{min-width:0;overflow-wrap:anywhere}
      .hc-dossier .hc-atelier-info>span:first-child{display:block;color:var(--text-muted);font-size:11px;margin-bottom:3px}
      .hc-dossier .hc-atelier-texte{white-space:pre-wrap;overflow-wrap:anywhere}
      .hc-dossier .hc-atelier-photos{display:flex;gap:12px;flex-wrap:wrap;margin:10px 0}
      .hc-dossier .hc-atelier-photos figure{margin:0;max-width:130px;overflow-wrap:anywhere}
      .hc-dossier .hc-atelier-photos .hc-photo{width:96px;height:96px;flex-basis:96px}
      .hc-dossier .hc-atelier-photos figcaption{font-size:11px;color:var(--text-muted);margin-top:4px}
      .hc-dossier .hc-atelier-lien{font-size:12px;margin-top:7px;display:flex;gap:6px 12px;flex-wrap:wrap;align-items:center}
      .hc-dossier .hc-references{display:flex;gap:10px;flex-wrap:wrap;margin:10px 0 4px}
      .hc-dossier .hc-reference{display:flex;gap:8px;align-items:center;min-width:0;max-width:100%;flex:1 1 190px}
      .hc-dossier .hc-reference .hc-article-libelle{font-size:11px}
      .hc-dossier .hc-reference .hc-article-libelle>a{font-weight:500}
      .hc-dossier .hc-pc .hc-photo{width:68px;height:68px;flex-basis:68px}
      .hc-dossier .hc-evenement-photos{display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;align-items:center}
      .hc-dossier .hc-evenement-photos .hc-photo{width:48px;height:48px;flex-basis:48px}
      .hc-dossier .hc-evenement-photos>span{font-size:11px;color:var(--text-muted)}
      .hc-dossier .hc-equipement{display:flex;gap:10px;align-items:center;padding:10px;border:1px solid var(--border-color);border-radius:9px;min-width:0;max-width:100%;flex:1 1 230px}
      .hc-dossier .hc-ints{max-height:none;overflow:visible}
      .hc-dossier h5{font-size:13px;text-transform:none;letter-spacing:normal;color:var(--text-color);margin:18px 0 10px}
      .hc-dossier .hc-pill{white-space:normal;padding:2px 7px;font-size:11px}
      [data-theme="dark"] .hc-dossier{--hc-accent:#89ccdf;--hc-accent-bg:rgba(137,204,223,.12)}
      [data-theme="dark"] .hc-dossier .hc-filtre[aria-pressed="true"]{color:#17252c}
      [data-theme="dark"] .hc-dossier .hc-r{color:#f2a69f}
      [data-theme="dark"] .hc-dossier .hc-b{color:#edbd85}
      [data-theme="dark"] .hc-dossier .hc-ok{color:#8ed8ac}
      [data-theme="dark"] .hc-dossier .hc-a{color:#bdc6ce}
      @media(max-width:600px){.hc-dossier .hc-resume{grid-template-columns:1fr;gap:8px}.hc-dossier .hc-resume-carte{padding:12px}.hc-dossier .hc-nom{font-size:20px}.hc-dossier .hc-onglets{gap:4px 14px}.hc-dossier .hc-evenement{gap:8px}.hc-dossier .hc-suivi-ligne{flex-wrap:wrap}.hc-dossier .hc-int-ref{white-space:normal}.hc-dossier .hc-int-b{flex-direction:column;gap:3px}.hc-dossier .hc-int-b .k{flex:auto}.hc-dossier .hc-resume-valeur{font-size:16px}}
      @media(max-width:600px){.hc-dossier .hc-suivi-ligne>a{flex:0 0 100%;padding-left:34px}}
      @media(max-width:640px){.hc-dossier .hc-suivi-ligne[data-hc-atelier] .hc-suivi-corps{flex:1 0 calc(100% - 34px)}.hc-dossier .hc-suivi-ligne[data-hc-atelier]>button{margin-left:34px}}
      @media(pointer:coarse){.hc-dossier button,.hc-dossier details>summary{min-height:44px}.hc-dossier details>summary{padding-top:10px}}`;
    $("<style id='hc-style'>").text(css).appendTo("head");
  }

  // ── Bouton et ligne « pièces » sur les cartes ───────────────────────────────
  window.historique_bouton_html = function (client) {
    style();
    return client && !partenaire_seul() ? `<button type="button" class="hc-btn" data-hc-client="${esc(client)}"
      title="Historique du client : appels, commentaires, interventions, échéancier, pièces à proposer">📜 Historique</button>` : "";
  };
  window.historique_pieces_html = function (client) {
    style();
    return client && !partenaire_seul() ? `<div class="hc-pieces" data-hc-pieces="${esc(client)}"></div>` : "";
  };
  window.historique_remplir_pieces = async function ($racine) {
    const $places = $($racine || document).find("[data-hc-pieces]").filter((_, el) => !el.dataset.hcFait);
    const clients = [...new Set($places.map((_, el) => el.dataset.hcPieces).get())];
    if (!clients.length) return;
    $places.each((_, el) => { el.dataset.hcFait = "1"; });
    let res = {};
    try {
      res = (await frappe.call({ method: M + "get_pieces_lot", args: { clients: JSON.stringify(clients) } })).message || {};
    } catch (e) { return; }
    $places.each((_, el) => {
      const r = res[el.dataset.hcPieces];
      if (!r || r.revendeur || !(r.pieces || []).length) return;
      el.innerHTML = "🔧 <b>À proposer :</b> " + etiquettes(r.pieces);
    });
  };
  function etiquettes(pieces) {
    return pieces.map((p) => {
      if (membrane_conditionnelle(p)) {
        const ppm = controle_ppm(p);
        const action = ppm.valeur === null ? "PPM à mesurer"
          : `${String(ppm.valeur).replace(".", ",")} ppm · ${ppm.autorise ? "remplacement à proposer" : "à surveiller"}`;
        return `<span class="hc-tag ${ppm.classe}" title="${esc(ppm.texte)}">${esc(libelle_piece(p))} · ${esc(action)}</span>`;
      }
      const [cls] = STATUT[p.statut] || STATUT.ok;
      const quand = p.statut === "retard"
        ? (p.retard_jours >= 30 ? `retard ${Math.floor(p.retard_jours / 30)} mois` : "à changer")
        : `le ${jour(p.echeance)}`;
      return `<span class="hc-tag ${cls}" title="${esc(p.message || "")}">${esc(libelle_piece(p))} · ${esc(quand)}</span>`;
    }).join("");
  }

  // ── Fiche « Tache de travail » : pour le technicien chez le client (demande du 07/10/2026) ─────
  // Bouton dans la barre + bandeau sous l'en-tête. Le conseil (« test de dureté »…) est écrit en clair :
  // sur téléphone, une infobulle ne s'affiche pas.
  function bandeau_tache(frm) {
    $(frm.layout && frm.layout.wrapper).find(".hc-tache").remove();
    const client = frm.doc.custom_client;
    if (!client || frm.is_new() || partenaire_seul()) return;
    style();
    frm.add_custom_button("📜 Historique client", () => window.ouvrir_historique_client(client));
    const nom = frm.doc.name;
    frappe.call({ method: M + "get_pieces_lot", args: { clients: JSON.stringify([client]) } }).then((r) => {
      // Le Desk est une SPA : si on a changé de fiche pendant l'appel, on ne peint rien.
      if (frm.doc.name !== nom || frm.doc.custom_client !== client) return;
      const x = (r.message || {})[client];
      if (!x || x.revendeur || !(x.pieces || []).length) return;
      const conseils = [...new Set(x.pieces.map((p) => p.message).filter(Boolean))];
      const $b = $(`<div class="hc-tache hc-pieces" style="margin:8px 0 10px;padding:8px 12px;border:1px solid
          rgba(230,126,34,.45);border-radius:8px;background:rgba(230,126,34,.07);font-size:12.5px">
        🔧 <b>À proposer au client :</b> ${etiquettes(x.pieces)}
        ${conseils.map((c) => `<div class="m" style="margin-top:3px;font-size:11.5px">💡 ${esc(c)}</div>`).join("")}
      </div>`);
      const $w = $(frm.layout.wrapper);
      const $tabs = $w.find(".form-tabs-list").first();
      if ($tabs.length) $b.insertBefore($tabs); else $w.prepend($b);
    });
  }
  frappe.ui.form.on("Tache de travail", {
    refresh: bandeau_tache,
    custom_client: bandeau_tache,
  });

  // ── Commande client et fiche client : le même bouton (demande du 06/12/2026) ─────────────────
  // Sur la commande il apparaît dès que le client est choisi, commande pas encore enregistrée comprise ; il suit le
  // client si on le change. Sur la fiche client, dès que la fiche existe.
  const LIBELLE_BOUTON = "📜 Historique client";
  function bouton_fiche(frm, client) {
    frm.remove_custom_button(LIBELLE_BOUTON);
    if (!client || partenaire_seul()) return;
    frm.add_custom_button(LIBELLE_BOUTON, () => window.ouvrir_historique_client(client));
  }
  const bouton_commande = (frm) => bouton_fiche(frm, frm.doc.customer);
  frappe.ui.form.on("Sales Order", { refresh: bouton_commande, customer: bouton_commande });
  frappe.ui.form.on("Customer", { refresh: (frm) => bouton_fiche(frm, frm.is_new() ? null : frm.doc.name) });

  $(document).on("click", "[data-hc-client]", (e) => {
    e.preventDefault();
    e.stopPropagation();
    window.ouvrir_historique_client(e.currentTarget.dataset.hcClient);
  });

  // ── Le panneau ──────────────────────────────────────────────────────────────
  window.ouvrir_historique_client = async function (client) {
    style();
    const id = `hc-dossier-${++numero_panneau}`;
    const d = new frappe.ui.Dialog({ title: `Dossier client — ${esc(client)}`, size: "extra-large",
      fields: [{ fieldtype: "HTML", fieldname: "corps" }] });
    const $c = d.get_field("corps").$wrapper;
    surveiller_images($c);
    $c.html('<div class="hc-wrap"><div class="hc-vide">Chargement…</div></div>');
    d.show();
    let h;
    const etat = { onglet: "historique", filtre: "tout", visibles: 8, limite: 60, note: "", charge: false, enregistre: false };
    try {
      h = (await frappe.call({ method: M + "get_historique", args: { client, limite: etat.limite } })).message || {};
    } catch (e) {
      $c.html(`<div class="hc-wrap"><div class="hc-vide">Chargement impossible.</div></div>`);
      return;
    }

    function afficher_onglet(nom) {
      etat.onglet = nom;
      $c.find("[data-hc-tab]").each((_, el) => el.setAttribute("aria-selected", String(el.dataset.hcTab === nom)));
      $c.find("[data-hc-panel]").each((_, el) => { el.hidden = el.dataset.hcPanel !== nom; });
    }
    function afficher_historique() {
      $c.find("[data-hc-evenements]").html(chronologie(h, etat));
      $c.find("[data-hc-filtre]").each((_, el) => el.setAttribute("aria-pressed", String(el.dataset.hcFiltre === etat.filtre)));
    }
    function dessiner() {
      $c.html(`<div class="hc-wrap hc-dossier" id="${id}">
        ${tete(h)}${resume(h)}${a_suivre(h)}
        <div class="hc-onglets" role="tablist" aria-label="Rubriques du dossier client">
          ${[["historique", "Historique"], ["entretien", "Entretien & pièces"],
            ["commandes", (h.retours || []).length ? "Commandes, retours & bons" : "Commandes & bons"]].map(([nom, lib]) =>
            `<button type="button" class="hc-onglet" role="tab" id="${id}-tab-${nom}" aria-controls="${id}-${nom}"
              aria-selected="${etat.onglet === nom}" data-hc-tab="${nom}">${esc(lib)}</button>`).join("")}
        </div>
        <section role="tabpanel" id="${id}-historique" aria-labelledby="${id}-tab-historique" data-hc-panel="historique">
          <div class="hc-section-titre"><h4>Les derniers échanges</h4><span class="m">Du plus récent au plus ancien</span></div>
          <div class="hc-filtres" role="group" aria-label="Filtrer l’historique">
            ${[["tout", "Tout"], ["appels", "Appels"], ["interventions", "Interventions"], ["commandes", "Commandes"],
              ...((h.retours || []).length ? [["retours", "Retours"]] : []), ["notes", "Notes & relances"], ...((h.atelier || {}).autorise ? [["atelier", "Atelier"]] : [])].map(([nom, lib]) =>
              `<button type="button" class="hc-filtre" data-hc-filtre="${nom}" aria-pressed="${etat.filtre === nom}">${esc(lib)}</button>`).join("")}
          </div>
          ${h.retours_indisponibles ? '<div class="m">Les retours sont momentanément indisponibles.</div>' : ""}
          <div data-hc-evenements></div>
          <div class="hc-note"><label for="${id}-note">Ajouter une note d’appel</label>
            <textarea id="${id}-note" data-hc-note placeholder="Réponse du client, précision pour la prochaine visite…" maxlength="5000"></textarea>
            <div class="hc-note-actions"><button type="button" class="btn btn-sm btn-primary" data-hc-enregistrer>Enregistrer la note</button>
              <span class="m">Enregistrée sur la fiche client.</span></div>
          </div>
        </section>
        <section role="tabpanel" id="${id}-entretien" aria-labelledby="${id}-tab-entretien" data-hc-panel="entretien" hidden>
          ${a_venir(h)}${equipements(h)}${pieces(h)}${echeancier(h)}
        </section>
        <section role="tabpanel" id="${id}-commandes" aria-labelledby="${id}-tab-commandes" data-hc-panel="commandes" hidden>
          ${window.historique_retours_html(h.retours, h.total_retours, h.pagination)}
          ${achats(h)}<div class="hc-bons">${bons(h) || '<h5>Bons de réduction</h5><div class="hc-vide">Aucun bon enregistré.</div>'}</div>
          ${avis(h) ? `<div class="hc-bons">${avis(h)}</div>` : ""}
        </section>
      </div>`);
      $c.find("[data-hc-note]").val(etat.note);
      afficher_onglet(etat.onglet);
      afficher_historique();
    }
    dessiner();
    $c.on("click", "button[data-hc-photo]", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const code = e.currentTarget.dataset.hcArticle;
      const article = article_reference(h, code);
      const url = url_photo(e.currentTarget.dataset.hcPhoto);
      agrandir_photo(url, article.nom || code, `${lien("Item", code, article.nom || code)}<div class="text-muted">${esc(code)}</div>`);
    });
    $c.on("click", "[data-hc-dossier]", (e) => {
      e.preventDefault();
      const dossier = ((h.atelier || {}).dossiers || []).find((a) => a.name === e.currentTarget.dataset.hcDossier);
      if (dossier) ouvrir_dossier_atelier(dossier);
    });
    $c.on("input", "[data-hc-note]", (e) => { etat.note = e.currentTarget.value; });
    $c.on("click", "[data-hc-tab]", (e) => afficher_onglet(e.currentTarget.dataset.hcTab));
    $c.on("keydown", "[data-hc-tab]", (e) => {
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
      e.preventDefault();
      const boutons = $c.find("[data-hc-tab]").get();
      const index = boutons.indexOf(e.currentTarget);
      const suivant = e.key === "Home" ? 0 : e.key === "End" ? boutons.length - 1
        : (index + (e.key === "ArrowRight" ? 1 : -1) + boutons.length) % boutons.length;
      boutons[suivant].focus();
      afficher_onglet(boutons[suivant].dataset.hcTab);
    });
    $c.on("click", "[data-hc-filtre]", (e) => {
      etat.filtre = e.currentTarget.dataset.hcFiltre;
      etat.visibles = 8;
      afficher_historique();
    });
    $c.on("click", "[data-hc-voir]", (e) => {
      const cible = e.currentTarget.dataset.hcVoir;
      if (cible === "interventions" || cible === "appels") {
        etat.filtre = cible;
        etat.visibles = 8;
        afficher_historique();
        afficher_onglet("historique");
      } else afficher_onglet(cible);
      $c.find(`[data-hc-tab="${etat.onglet}"]`).trigger("focus");
    });
    $c.on("click", "[data-hc-plus]", async () => {
      if (etat.charge || etat.enregistre) return;
      const cible = etat.visibles + 20;
      const pag = h.pagination || {};
      const disponible = evenements(h).filter((x) => correspond_filtre(x, etat.filtre)).length;
      if (pag.has_more && etat.limite < (pag.maximum || 500) && (etat.onglet === "commandes" || cible > etat.limite || disponible <= etat.visibles)) {
        etat.charge = true;
        afficher_historique();
        try {
          const limite = Math.min(pag.maximum || 500, etat.limite + 60);
          h = (await frappe.call({ method: M + "get_historique", args: { client, limite } })).message || h;
          etat.limite = limite;
          etat.visibles = cible;
          dessiner();
        } catch (e) {
          frappe.show_alert({ message: "Impossible de charger la suite. Les événements affichés sont conservés.", indicator: "red" });
        } finally {
          etat.charge = false;
          afficher_historique();
        }
      } else {
        etat.visibles = cible;
        afficher_historique();
      }
    });
    $c.on("click", "[data-hc-enregistrer]", async () => {
      if (etat.enregistre || etat.charge) return;
      const note = (etat.note || "").trim();
      if (note.length < 2) {
        frappe.show_alert({ message: "Saisissez une note d’au moins deux caractères.", indicator: "orange" });
        $c.find("[data-hc-note]").trigger("focus");
        return;
      }
      etat.enregistre = true;
      $c.find("[data-hc-enregistrer]").prop("disabled", true).text("Enregistrement…");
      try {
        const r = (await frappe.call({ method: M + "ajouter_note", type: "POST", args: { client, note }, freeze: true })).message;
        h.appels = [{ date: r.date, par: r.par, titre: "Note d’appel", texte: note, genre: "note", source: "", name: r.name }, ...(h.appels || [])];
        if (h.pagination && h.pagination.sources && h.pagination.sources.appels) {
          h.pagination.sources.appels.total += 1;
          h.pagination.sources.appels.affiches += 1;
        }
        etat.note = "";
        etat.filtre = "notes";
        etat.visibles = 8;
        dessiner();
        frappe.show_alert({ message: "Note enregistrée sur la fiche client", indicator: "green" });
      } catch (e) { /* La note reste dans le champ ; le message serveur est affiché. */ }
      finally {
        etat.enregistre = false;
        $c.find("[data-hc-enregistrer]").prop("disabled", false).text("Enregistrer la note");
      }
    });
  };

  function tete(h) {
    const c = h.client || {};
    const nom = c.nom || c.name || "Client";
    const initiales = nom.trim().split(/\s+/).slice(0, 2).map((x) => x[0] || "").join("").toUpperCase();
    const bouts = [];
    if (c.telephone) bouts.push(`<span>📞 ${esc(c.telephone)}</span>`);
    if (c.groupe) bouts.push(`<span>${esc(c.groupe)}</span>`);
    if (c.statut_relance) bouts.push(`<span class="hc-pill hc-a">${esc(c.statut_relance)}</span>`);
    if (c.partenaire) bouts.push(`<span class="hc-pill hc-b">Géré par le partenaire</span>`);
    return `<header class="hc-identite"><div class="hc-avatar" aria-hidden="true">${esc(initiales)}</div>
      <div class="hc-identite-corps"><h3 class="hc-nom">${esc(nom)}</h3><div class="hc-coordonnees">${bouts.join("")}
        <span>${lien("Customer", c.name)}</span></div></div></header>`;
  }

  function url_photo(valeur) {
    if (typeof valeur !== "string") return "";
    const chemin = valeur.trim();
    if (!(chemin.startsWith("/") && !chemin.startsWith("//")) && !/^https?:\/\//i.test(chemin)) return "";
    if (/[\u0000-\u001f\\]/.test(chemin)) return "";
    try {
      const url = new URL(chemin, window.location.origin);
      return ["http:", "https:"].includes(url.protocol) ? url.href : "";
    } catch (e) { return ""; }
  }

  function article_reference(h, code, nom) {
    const article = (h.articles || {})[code] || {};
    return { code: code || "", nom: nom || article.nom || code || "Article", image: article.image || "" };
  }

  function photo_article(article) {
    const url = url_photo(article.image);
    if (!url) return `<span class="hc-photo hc-sans-photo" role="img" aria-label="${esc("Sans photo : " + article.nom)}">Sans photo</span>`;
    return `<button type="button" class="hc-photo" data-hc-photo="${esc(url)}" data-hc-article="${esc(article.code)}"
      data-hc-image-box aria-label="${esc("Agrandir la photo : " + article.nom)}">
      <img src="${esc(url)}" alt="" loading="lazy" data-hc-image referrerpolicy="no-referrer">
      <span class="hc-photo-echec">Photo indisponible</span></button>`;
  }

  function surveiller_images($zone) {
    $zone[0].addEventListener("error", (e) => {
      const img = e.target;
      if (!img.matches || !img.matches("img[data-hc-image]")) return;
      const cadre = img.closest("[data-hc-image-box]");
      if (!cadre) return;
      cadre.classList.add("hc-photo-error");
      if (cadre.tagName === "BUTTON") {
        cadre.disabled = true;
        cadre.setAttribute("aria-label", "Photo indisponible");
      }
    }, true);
  }

  function agrandir_photo(url, nom, pied) {
    url = url_photo(url);
    if (!url) return;
    const apercu = new frappe.ui.Dialog({ title: `Photo — ${esc(nom)}`, size: "large",
      fields: [{ fieldtype: "HTML", fieldname: "photo" }] });
    apercu.$wrapper.addClass("hc-dialog-photo");
    const $photo = apercu.get_field("photo").$wrapper;
    surveiller_images($photo);
    $photo.html(`<div class="hc-photo-apercu" data-hc-image-box>
      <img src="${esc(url)}" alt="${esc(nom)}" data-hc-image referrerpolicy="no-referrer">
      <span class="hc-photo-echec">Photo indisponible.</span><div>${pied || ""}</div></div>`);
    apercu.show();
  }

  function lien_atelier(nom, libelle) {
    return nom ? `<a href="/app/reparation-osmoseurs?dossier=${encodeURIComponent(nom)}" target="_blank" rel="noopener noreferrer">${esc(libelle || nom)}</a>` : "";
  }

  function bouton_dossier(nom, libelle) {
    return `<button type="button" class="btn btn-xs btn-default" data-hc-dossier="${esc(nom)}">${esc(libelle || "Voir le dossier")}</button>`;
  }

  function titre_atelier(dossier) {
    return ({ "Réception en cours": dossier.tache_origine ? "Machine reprise · réception à terminer" : "Réception à terminer",
      "Réceptionnée": "Réparation à affecter", "Planifiée": "Réparation planifiée", "Réparée": "Machine à rendre au client",
      "Prête au magasin": "Machine prête à récupérer", "Livraison planifiée": "Retour au client prévu",
      "À démonter": "Démontage prévu" })[dossier.statut] || dossier.statut_libelle || dossier.statut || "Dossier atelier";
  }

  function detail_atelier(dossier) {
    const bouts = [dossier.name];
    if (["Réparée", "Prête au magasin"].includes(dossier.statut)) bouts.push("Réparation terminée · restitution encore à confirmer");
    if (dossier.statut === "Livraison planifiée" && dossier.date_livraison_prevue) bouts.push(`Retour prévu le ${jour(dossier.date_livraison_prevue)}`);
    if (dossier.statut === "Planifiée" && dossier.date_prevue) bouts.push(`Prévue le ${jour(dossier.date_prevue)}`);
    if (dossier.nom_responsable) bouts.push(dossier.nom_responsable);
    return bouts.filter(Boolean).join(" · ");
  }

  function dossiers_atelier(h) {
    const dossiers = (h.atelier || {}).dossiers || [];
    if (!dossiers.length) return "";
    return `<h5>Dossiers atelier</h5><div class="hc-atelier-dossiers">${dossiers.map((dossier) =>
      `<div class="hc-atelier-carte"><div class="hc-atelier-carte-tete"><b>${esc(dossier.name)}</b>
        <span class="hc-pill ${dossier.statut === "Rendue au client" ? "hc-a" : "hc-b"}">${esc(dossier.statut_libelle || dossier.statut)}</span></div>
        <div>${esc(titre_atelier(dossier))}</div>${dossier.commentaire_suivi ? `<div class="m">${esc(dossier.commentaire_suivi)}</div>` : ""}
        <div class="hc-atelier-actions">${bouton_dossier(dossier.name)}${lien_atelier(dossier.name, "Ouvrir l’atelier")}</div></div>`).join("")}</div>`;
  }

  function ouvrir_dossier_atelier(dossier) {
    const dialogue = new frappe.ui.Dialog({ title: `Dossier atelier — ${esc(dossier.name)}`, size: "large",
      fields: [{ fieldtype: "HTML", fieldname: "atelier" }] });
    dialogue.$wrapper.addClass("hc-dialog-atelier");
    const $zone = dialogue.get_field("atelier").$wrapper;
    surveiller_images($zone);
    const info = (libelle, valeur) => valeur ? `<div class="hc-atelier-info"><span>${esc(libelle)}</span><div>${esc(valeur)}</div></div>` : "";
    const date = (libelle, valeur) => valeur ? info(libelle, jour(valeur) + heure(valeur)) : "";
    const bloc = (libelle, valeur) => valeur ? `<h5>${esc(libelle)}</h5><div class="hc-atelier-texte">${esc(valeur)}</div>` : "";
    const photos = (dossier.photos || []).filter((p) => p.url);
    $zone.html(`<div class="hc-wrap hc-dossier hc-atelier-detail">
      <div class="hc-atelier-carte-tete"><span class="hc-pill ${dossier.statut === "Rendue au client" ? "hc-a" : "hc-b"}">${esc(dossier.statut_libelle || dossier.statut)}</span>
        ${lien_atelier(dossier.name, "Ouvrir Réparation osmoseurs")}</div>
      <div class="hc-atelier-infos">${info("Responsable", dossier.nom_responsable)}${info("Garantie", dossier.garantie)}
        ${date(dossier.tache_origine ? "Reprise déclarée chez le client" : "Réception enregistrée", dossier.date_reception)}
        ${date("Réception magasin clôturée", dossier.date_cloture_reception)}${date("Réparation prévue", dossier.date_prevue)}
        ${date("Réparation enregistrée comme terminée", dossier.date_reparee)}${date("Retour prévu", dossier.date_livraison_prevue)}
        ${date(dossier.tache_demontage && dossier.reglement_sortie === "machine démontée" ? "Démontage enregistré" : "Sortie enregistrée", dossier.date_rendue)}
        ${info("Mode de restitution", dossier.mode_restitution)}${info("Remise à", dossier.rendu_a)}
        ${info("Sortie enregistrée par", dossier.rendue_par)}${info("Règlement constaté à la sortie", dossier.reglement_sortie)}</div>
      ${bloc("Panne déclarée et réception", dossier.note_reception)}${bloc("Dernier suivi", dossier.commentaire_suivi)}
      ${dossier.commentaire_suivi_le ? `<div class="m">${esc(jour(dossier.commentaire_suivi_le) + heure(dossier.commentaire_suivi_le))}${dossier.commentaire_suivi_par ? " · " + esc(dossier.commentaire_suivi_par) : ""}</div>` : ""}
      ${bloc("Motif de sortie", dossier.motif_sortie)}${bloc("Remarque de restitution", dossier.remarque_restitution)}
      <h5>Photos du dossier</h5><div class="hc-atelier-photos">${photos.map((p) => {
        const url = url_photo(p.url);
        return `<figure>${url ? `<button type="button" class="hc-photo" data-hc-image-box data-hc-photo-atelier="${esc(url)}" data-hc-photo-titre="${esc(p.libelle || "Photo du dossier")}" aria-label="${esc("Agrandir : " + (p.libelle || "Photo du dossier"))}">
          <img src="${esc(url)}" alt="" loading="lazy" data-hc-image referrerpolicy="no-referrer"><span class="hc-photo-echec">Photo indisponible</span></button>`
          : '<span class="hc-photo hc-sans-photo">Photo indisponible</span>'}<figcaption>${esc(p.libelle || "Photo du dossier")}</figcaption></figure>`;
      }).join("") || '<div class="hc-vide">Aucune photo enregistrée.</div>'}</div>
      ${(dossier.taches || []).length ? `<h5>Interventions liées</h5>${dossier.taches.map((t) => {
        const statut = t.statut || t.status || "";
        return `<div class="hc-atelier-lien">${lien("Tache de travail", t.name)}<span>${esc(({origine:"Reprise chez le client",reparation:"Réparation",livraison:"Retour au client",demontage:"Démontage"})[t.role] || t.role || "Intervention")} · ${esc(etat_intervention(statut)[1])}</span>
          ${t.date ? `<span class="m">Prévue le ${esc(jour(t.date) + heure(t.date))}</span>` : ""}</div>${t.rapport ? `<div class="hc-atelier-texte">${esc(t.rapport)}</div>` : ""}`;
      }).join("")}` : ""}
      ${dossier.commande_client || dossier.commande_garantie ? `<h5>Commandes liées</h5><div class="hc-atelier-actions">${lien("Sales Order", dossier.commande_client)}${dossier.commande_garantie && dossier.commande_garantie !== dossier.commande_client ? lien("Sales Order", dossier.commande_garantie, "Garantie · " + dossier.commande_garantie) : ""}</div>` : ""}
    </div>`);
    $zone.on("click", "[data-hc-photo-atelier]", (e) => {
      e.preventDefault();
      e.stopPropagation();
      agrandir_photo(e.currentTarget.dataset.hcPhotoAtelier, e.currentTarget.dataset.hcPhotoTitre,
        lien_atelier(dossier.name, dossier.name));
    });
    dialogue.show();
  }

  function references_piece(piece, h) {
    const cles = piece.membres || [piece.cle];
    const detail = ((h.pieces || {}).detail || []).filter((p) => cles.includes(p.cle));
    const references = new Map();
    (detail.length ? detail : [piece]).forEach((p) => {
      if (p.article_depart) references.set(p.article_depart, p.origine);
    });
    return Array.from(references.entries()).map(([code, origine]) => ({
      ...article_reference(h, code),
      libelle_reference: origine === "pose" ? "Équipement de référence" : "Article de référence"
    }));
  }

  function photos_piece(piece, h) {
    const references = references_piece(piece, h);
    if (!references.length) return "";
    return `<div class="hc-references">${references.map((article) => {
      return `<div class="hc-reference">${photo_article(article)}<div class="hc-article-libelle">
        <span class="m">${article.libelle_reference}</span>
        ${lien("Item", article.code, article.nom)}</div></div>`;
    }).join("")}</div>`;
  }

  function libelle_piece(piece) {
    const standards = { "Post-filtre T33": "T33 charbon actif", "Cartouche minérale": "T33 minéral", "Cartouche alcaline": "T33 alcalin" };
    if (standards[piece.libelle]) return standards[piece.libelle];
    return piece.libelle || ({ t33: "T33 charbon actif", mineral: "T33 minéral", alcalin: "T33 alcalin",
      membrane: "Membrane d’osmose" }[piece.cle]) || piece.cle || "Pièce";
  }

  function membrane_conditionnelle(piece) {
    return piece.cle === "membrane" || piece.changement_conditionnel === true || piece.type_suivi === "controle_ppm";
  }

  function controle_ppm(piece) {
    const mesure_source = piece.mesure_ppm;
    const brute = mesure_source && mesure_source.valeur;
    const conforme = mesure_source && mesure_source.unite === "ppm" && mesure_source.point === "eau_produite";
    const valeur = conforme && typeof brute === "number" && Number.isFinite(brute) ? brute : null;
    const autorise = piece.remplacement_autorise === true && valeur !== null && valeur > 200;
    const mesure = valeur === null ? "Aucune mesure PPM enregistrée." : `Mesure enregistrée : ${String(valeur).replace(".", ",")} ppm.`;
    const regle = "Remplacement de la membrane uniquement si le PPM de l’eau produite est strictement supérieur à 200 ppm.";
    return { valeur, autorise, mesure, regle,
      titre: autorise ? libelle_piece(piece) : "Contrôle PPM",
      badge: valeur === null ? "À mesurer" : autorise ? "Seuil dépassé" : valeur <= 200 ? "À surveiller" : "À confirmer",
      classe: valeur === null ? "hc-b" : autorise ? "hc-r" : valeur <= 200 ? "hc-ok" : "hc-b",
      texte: valeur === null ? `Mesurer le PPM de l’eau produite. ${regle}` : `${mesure} ${regle}` };
  }

  function entretien_propose(piece, h) {
    if (membrane_conditionnelle(piece) && !controle_ppm(piece).autorise) return "";
    const proposition = (h.entretien_propose || {})[piece.cle];
    if (!proposition) return "";
    const articles = (proposition.articles || []).filter((a) => a.code);
    if (!articles.length && !proposition.message) return "";
    return `<section class="hc-entretien-propose" aria-label="Entretien proposé">
      <div class="hc-proposition-titre">Entretien proposé</div>
      ${articles.length ? `<div class="hc-proposition-articles">${articles.map((a) => {
        const article = article_reference(h, a.code);
        return `<div class="hc-proposition-article">${photo_article(article)}<div class="hc-article-libelle">
          ${lien("Item", article.code, article.nom)}<span class="hc-proposition-code">${esc(article.code)}</span>
          ${a.libelle ? `<span class="m">${esc(a.libelle)}</span>` : ""}</div></div>`;
      }).join("")}</div>` : ""}
      ${proposition.message ? `<p class="hc-proposition-message">${esc(proposition.message)}</p>` : ""}
    </section>`;
  }

  function resume(h) {
    const r = h.resume || {};
    const appel = r.dernier_contact;
    const faite = r.derniere_intervention;
    const rdv = r.prochain_rdv;
    const carte = (libelle, valeur, detail, cls) => `<div class="hc-resume-carte ${cls || ""}"><div class="hc-resume-libelle">${libelle}</div>
      <div class="hc-resume-valeur">${esc(valeur)}</div><div class="hc-resume-detail">${esc(detail)}</div></div>`;
    return `<div class="hc-resume">
      ${carte("Dernier appel daté", appel ? jour(appel.date) + heure(appel.date) : "Aucun appel daté", appel ? [appel.par, appel.titre].filter(Boolean).join(" · ") : "Les notes restent dans l’historique.")}
      ${carte("Dernière intervention réalisée", faite ? jour(faite.date) : "Aucune enregistrée", faite ? [faite.type, faite.employe, "Terminée"].filter(Boolean).join(" · ") : "Aucune tâche terminée renseignée.")}
      ${carte("Prochain rendez-vous", rdv ? jour(rdv.date) + heure(rdv.date) : "Aucun planifié", rdv ? [rdv.type, rdv.employe, "Planifié"].filter(Boolean).join(" · ") : "Aucune intervention à venir.", "hc-prochain")}
    </div>`;
  }

  function a_suivre(h) {
    const lignes = [];
    const suivi = h.suivi || {};
    const ouverts = ((h.atelier || {}).dossiers || []).filter((d) => d.statut !== "Rendue au client");
    const dossiers_ouverts = new Set(ouverts.map((d) => d.name));
    ouverts.forEach((d) => lignes.push({ icone: "⚒", titre: titre_atelier(d), badge: d.statut_libelle || d.statut,
      texte: detail_atelier(d), conseil: d.commentaire_suivi || "", dossier: d.name }));
    (suivi.interventions || h.interventions || []).filter((t) => (t.status === "Non réalisée" || t.status === "Open")
      && !(t.atelier_dossiers || []).some((d) => dossiers_ouverts.has(d))).forEach((t) => {
      lignes.push({ icone: "◷", titre: `${t.type || "Intervention"}${t.date ? " du " + jour(t.date) : " sans date"}`, badge: "À vérifier",
        texte: "Tâche encore ouverte · réalisation non confirmée.", cible: "interventions", source: t.name, doctype: "Tache de travail" });
    });
    ((h.pieces || {}).pieces || []).filter((p) => ["retard", "bientot", "controle"].includes(p.statut)).forEach((p) => {
      const references = references_piece(p, h);
      const ppm = membrane_conditionnelle(p) ? controle_ppm(p) : null;
      lignes.push({ titre: ppm ? ppm.titre : libelle_piece(p), badge: ppm ? ppm.badge : "Estimation",
        texte: ppm ? ppm.texte : `Remplacement conseillé autour du ${jour(p.echeance)}. À confirmer avec le client.`, cible: "entretien",
        conseil: ppm ? "" : p.message || "",
        visuels: `<div class="hc-suivi-visuels">${(references.length ? references : [article_reference(h, "", p.libelle)]).map(photo_article).join("")}</div>`,
        references: references.length ? `<div class="hc-suivi-references">${references.map((article) =>
          `<span>${article.libelle_reference} : ${lien("Item", article.code, article.nom)}</span>`).join("")}</div>` : "",
        proposition: entretien_propose(p, h) });
    });
    (suivi.appels || h.appels || []).filter((a) => a.genre === "liste").forEach((a) => {
      lignes.push({ icone: "☎", titre: "Appel à effectuer", badge: "À appeler", texte: a.titre, cible: "appels", source: a.source });
    });
    (h.bons || []).filter((b) => b.statut === "Émis").forEach((b) => {
      lignes.push({ icone: "◇", titre: "Bon de réduction disponible", badge: "En cours", texte: `${b.reduction || ""} · valable jusqu’au ${jour(b.jusquau)}`, cible: "commandes" });
    });
    if (!lignes.length) return "";
    const ligne = (l) => `<div class="hc-suivi-ligne"${l.dossier ? ` data-hc-atelier="${esc(l.dossier)}"` : ""}>${l.visuels || `<span class="hc-suivi-icone" aria-hidden="true">${l.icone}</span>`}
      <div class="hc-suivi-corps"><b>${esc(l.titre)}</b> <span class="hc-pill hc-b">${esc(l.badge)}</span><p>${esc(l.texte)}</p>${l.conseil ? `<p>${esc(l.conseil)}</p>` : ""}${l.references || ""}</div>
      ${l.dossier ? bouton_dossier(l.dossier) : l.source ? lien(l.doctype || "Liste Appelle Entretien", l.source) : `<button type="button" class="btn btn-xs btn-default" data-hc-voir="${l.cible}">Voir</button>`}
      ${l.proposition ? `<div class="hc-suivi-proposition">${l.proposition}</div>` : ""}</div>`;
    return `<section class="hc-suivi" aria-label="Points à suivre"><div class="hc-suivi-titre">À suivre <span class="hc-compte">${lignes.length}</span></div>
      ${lignes.slice(0, 3).map(ligne).join("")}${lignes.length > 3 ? `<details class="hc-suivi-plus"><summary>${lignes.length - 3} autre(s) point(s) à suivre</summary>${lignes.slice(3).map(ligne).join("")}</details>` : ""}</section>`;
  }

  function etat_intervention(s) {
    return s === "Completed" ? ["hc-ok", "Terminée"] : s === "Cancelled" ? ["hc-a", "Annulée"]
      : s === "Non réalisée" || s === "Open" ? ["hc-b", "À vérifier"] : ["hc-a", s || "Statut non renseigné"];
  }

  function liens_dossiers(noms) {
    return (noms || []).length ? `<div class="hc-atelier-lien">${noms.map((nom) => `${bouton_dossier(nom, nom)}${lien_atelier(nom, "Ouvrir l’atelier")}`).join("")}</div>` : "";
  }

  function correspond_filtre(evenement, filtre) {
    return filtre === "tout" || evenement.categorie === filtre || (filtre === "atelier" && evenement.atelier)
      || (filtre === "appels" && evenement.appel_rdv);
  }

  function evenements(h) {
    const resultat = (h.appels || []).filter((a) => a.genre !== "liste").map((a, i) => ({
      cle: `appel-${i}`, date: a.date || "", categorie: a.genre === "appel" ? "appels" : "notes",
      appel_rdv: a.genre === "rdv" && a.moyen === "Appel",
      icone: a.genre === "rdv" ? "📅" : a.genre === "appel" ? "☎" : "≡", titre: a.titre || "Commentaire", texte: a.texte || "", auteur: a.par || "",
      badge: a.genre === "rdv" ? "Rendez-vous" : a.date_estimee ? "Date indicative" : a.genre === "appel" ? "Appel" : a.genre === "relance" ? "Relance" : "Note",
      couleur: a.date_estimee ? "hc-b" : "hc-a", date_libelle: a.date_estimee ? "Date de la liste" : "",
      details: `${a.detail ? `<p>${esc(a.detail)}</p>` : ""}${a.historique_partiel ? '<p class="m">Historique partiel : certaines tentatives ou modifications ne sont pas documentées.</p>' : ""}
        <p>Source : ${a.source ? lien(a.doctype || "Liste Appelle Entretien", a.source) : lien("Customer", (h.client || {}).name)}</p>`
    }));
    (h.interventions || []).forEach((t, i) => {
      const [couleur, badge] = etat_intervention(t.status);
      const atelier = (t.atelier_dossiers || []).length > 0;
      const jalon = t.atelier_evenement || {};
      resultat.push({ cle: `intervention-${t.name || i}`, date: t.date_historique || t.date || "", categorie: "interventions", atelier, icone: t.status === "Completed" ? "✓" : "◷",
        titre: jalon.titre || `${t.type || "Intervention"} · ${badge.toLowerCase()}`, auteur: t.employe || "", badge: badge + (atelier ? " · Atelier" : ""), couleur,
        date_libelle: t.date_historique ? "Enregistré le" : "Date planifiée",
        texte: t.status === "Completed" ? (t.rapport || "Aucun compte rendu enregistré.")
          : t.status === "Cancelled" ? (t.raison_annulation || "Intervention annulée.") : "Réalisation non confirmée · vérifier le suivi de la tâche.",
        liens: liens_dossiers(t.atelier_dossiers),
        details: carte_intervention(t, `<span class="hc-pill ${couleur}">${esc(badge)}</span>`, true)
          + (jalon.texte ? `<p>${esc(jalon.texte)}</p>` : "") });
    });
    ((h.atelier || {}).evenements || []).forEach((e) => resultat.push({ cle: `atelier-${e.id}`, date: e.date || "", categorie: "atelier", atelier: true,
      icone: ({sms:"☎",suivi:"≡",reception_cloturee:"▣",prise_en_charge:"▣",restitution:"✓",demontage:"⚒",reparation_terminee:"⚒"})[e.type] || "◷",
      titre: e.titre || "Événement atelier", texte: e.texte || "", auteur: e.par || "", badge: "Atelier", couleur: "hc-bleu",
      date_libelle: e.date ? "Enregistré le" : "", liens: liens_dossiers([e.dossier || e.source]),
      details: `<p>Dossier : ${lien_atelier(e.dossier || e.source)}</p>${e.texte ? `<p class="hc-atelier-texte">${esc(e.texte)}</p>` : ""}` }));
    (h.achats || []).forEach((c, i) => resultat.push({ cle: `commande-${i}`, date: c.date_commande || c.date || "", categorie: "commandes", icone: "▤",
      titre: `Commande ${c.name}`, auteur: "", badge: STATUTS_CMD[c.status] || c.status || "Validée", couleur: "hc-a", date_libelle: "Commandée le",
      texte: `${(c.articles || []).map((a) => `${a.qte || 0} × ${a.nom || a.code}`).join(" · ")} — ${monnaie(c.total, c.devise)}`,
      photos: `<div class="hc-evenement-photos">${(c.articles || []).slice(0, 3).map((a) => photo_article(article_reference(h, a.code, a.nom))).join("")}${(c.articles || []).length > 3 ? `<span>+ ${c.articles.length - 3} article(s) dans les détails</span>` : ""}</div>`,
      details: carte_commande(c, h) }));
    (h.retours || []).forEach((r, i) => resultat.push({ cle: `retour-${String(i).padStart(6, "0")}`, date: r.date,
      categorie: "retours", icone: "↩", titre: `Retour · ${monnaie(r.rendu)}`, badge: "Retour", couleur: "hc-bleu",
      texte: [r.articles, r.verdict].filter(Boolean).join("\n"), details: liens_retour(r) }));
    // L'avis après entretien (06/12/2026) : dans le fil, à la date de la réponse, sinon à celle du SMS d'avis.
    (h.avis || []).forEach((a, i) => {
      const [couleur, badge, icone] = a.reponse === "Content" ? ["hc-ok", "Content", "☺"]
        : a.reponse === "Pas content" ? ["hc-r", "Pas content", "☹"] : ["hc-a", "Sans réponse", "✉"];
      const suite = a.reponse !== "Pas content" ? "" : a.traite
        ? `Traité le ${jour(a.traite_le)}${a.traite_par ? " par " + a.traite_par : ""} : ${a.suite || ""}` : "À rappeler.";
      resultat.push({ cle: `avis-${a.avis || i}`, date: String(a.repondu_le || a.envoye_le || ""), categorie: "notes", icone,
        titre: `Avis après l’entretien du ${jour(a.entretien_le)}`, auteur: a.technicien || "", badge, couleur,
        date_libelle: a.repondu_le ? "Réponse du client" : "SMS d’avis envoyé",
        texte: [a.commentaire ? `« ${a.commentaire} »` : (a.reponse ? "" : "Le client n’a pas encore répondu."), suite].filter(Boolean).join(" — ")
          || (a.google ? "A ouvert la fiche Google." : "Sans commentaire."),
        details: `<p>SMS d’avis envoyé le ${esc(jour(a.envoye_le))}${a.bl ? " · " + lien("Delivery Note", a.bl) : ""}</p>` });
    });
    return resultat.sort((a, b) => b.date.localeCompare(a.date) || a.cle.localeCompare(b.cle));
  }

  function chronologie(h, etat) {
    const lignes = evenements(h).filter((x) => correspond_filtre(x, etat.filtre));
    const visibles = lignes.slice(0, etat.visibles);
    const pagination = h.pagination || {};
    const plus = lignes.length > visibles.length || (pagination.has_more && etat.limite < (pagination.maximum || 500));
    return `${etat.filtre === "atelier" ? dossiers_atelier(h) : ""}<div class="hc-chronologie">${visibles.map((x) => `<article class="hc-evenement" data-hc-event="${esc(x.cle)}">
      <div class="hc-evenement-icone ${x.categorie === "appels" ? "hc-bleu" : x.couleur}" aria-hidden="true">${x.icone}</div>
      <div class="hc-evenement-corps"><div class="hc-evenement-entete"><span>${x.date_libelle ? esc(x.date_libelle) + " · " : ""}${x.date ? esc(jour(x.date) + heure(x.date)) : "Date non renseignée"}</span>
        <span class="hc-pill ${x.couleur}">${esc(x.badge)}</span></div><h4 class="hc-evenement-titre">${esc(x.titre)}</h4>
        ${x.auteur ? `<div class="m">${esc(x.auteur)}</div>` : ""}${x.texte ? `<p class="hc-evenement-texte">${esc(x.texte)}</p>` : ""}${x.photos || ""}${x.liens || ""}
        <details><summary>Voir les détails</summary><div class="hc-detail">${x.details}</div></details></div></article>`).join("") || '<div class="hc-vide">Aucun événement dans cette catégorie parmi les données chargées.</div>'}</div>
      <div class="hc-pagination" role="status">${visibles.length} événement(s) affiché(s) sur ${lignes.length} chargé(s)${(h.pagination || {}).has_more ? " · des données plus anciennes restent disponibles" : ""}.</div>
      ${etat.filtre === "atelier" && (h.atelier || {}).note_historique ? '<div class="hc-pagination">Seules les étapes dont une trace est enregistrée sont affichées.</div>' : ""}
      ${plus ? `<div class="hc-plus"><button type="button" class="btn btn-sm btn-default" data-hc-plus ${etat.charge ? "disabled" : ""}>${etat.charge ? "Chargement…" : "Voir les événements plus anciens"}</button></div>` : ""}
      ${limites(h)}`;
  }

  function limites(h) {
    const p = h.pagination;
    if (!p || !p.sources) return "";
    const noms = { appels: "appels et notes", interventions: "interventions", achats: "commandes", retours: "retours", atelier: "événements atelier" };
    const partiels = Object.entries(p.sources).filter(([, v]) => v.has_more).map(([k, v]) => `${v.affiches} / ${v.total} ${noms[k] || k}`);
    if (!partiels.length) return "";
    return `<div class="hc-pagination">Données chargées : ${esc(partiels.join(" · "))}.${p.limite >= p.maximum ? " Limite d’affichage atteinte ; les documents restent accessibles depuis ERPNext." : ""}</div>`;
  }

  function equipements(h) {
    const machines = new Map();
    (((h.echeancier || {}).echeanciers) || []).filter((e) => !e.annule).forEach((e) => (e.machines || []).forEach((m) => {
      machines.set(`${m.item_code}-${m.depuis}`, m);
    }));
    if (!machines.size) return "";
    return `<h5>Équipements des échéanciers actifs</h5><div class="hc-equipements">${Array.from(machines.values()).map((m) =>
      `<div class="hc-equipement">${photo_article(article_reference(h, m.item_code, m.item_name))}<div class="hc-article-libelle">${lien("Item", m.item_code, m.item_name || m.item_code)}${m.depuis ? `<span class="m">Depuis le ${esc(jour(m.depuis))}</span>` : ""}</div></div>`).join("")}</div>`;
  }

  function pieces(h) {
    const p = h.pieces || {};
    if (p.revendeur) return `<h5>Pièces et renouvellement</h5><div class="hc-vide">Revendeur (${esc(p.groupe || "")}) : pas de calcul,
      il achète pour son stock.</div>`;
    const lignes = p.pieces || [];
    if (!lignes.length) return `<h5>Pièces et renouvellement</h5><div class="hc-vide">Aucune pièce suivie dans les données disponibles.</div>`;
    // Une carte par pièce (18/11/2026) : sur le téléphone, le tableau à six colonnes coupait l'échéance et le conseil.
    return `<h5>Pièces et renouvellement</h5><div class="hc-estimation">${lignes.some(membrane_conditionnelle)
      ? "La membrane est suivie par mesure du PPM. Les échéances des autres pièces sont estimées à partir des commandes et des équipements."
      : "Échéances estimées à partir des commandes et des équipements de l’échéancier."} Un achat ne confirme pas le remplacement : vérifier avec le client ou lors de la visite.</div>
      <div class="hc-pcs">${lignes.map((x) => {
        const ppm = membrane_conditionnelle(x) ? controle_ppm(x) : null;
        const cls = ppm ? ppm.classe : (STATUT[x.statut] || STATUT.ok)[0];
        const etat = ppm ? ppm.badge : ({ retard: "Échéance estimée dépassée", bientot: "À envisager bientôt", ok: "Échéance future", ancien: "Données anciennes · à confirmer" }[x.statut] || "Estimation");
        return `<div class="hc-pc ${cls}-bord">
          <div class="hc-pc-t"><b>${esc(libelle_piece(x))}</b><span class="hc-pill ${cls}">${esc(etat)}</span></div>
          ${photos_piece(x, h)}
          ${entretien_propose(x, h)}
          <div class="hc-pc-l"><span class="k">Date de référence</span><span>${esc(jour(x.depuis)) || "—"}
            <span class="m">· ${x.origine === "pose" ? "équipement de référence" : "commande de pièces"} ${esc(x.article_depart || "")}</span></span></div>
          ${ppm ? `<div class="hc-pc-l hc-controle-ppm"><span class="k">Contrôle PPM de l’eau produite</span><b>${esc(ppm.mesure)}</b>
            <span>${esc(ppm.regle)}</span></div>`
            : `<div class="hc-pc-l"><span class="k">Remplacement conseillé autour du</span><span><b>${esc(jour(x.echeance)) || "—"}</b>
              <span class="m">· intervalle ${esc(x.intervalle_mois)} mois${x.appris ? " (rythme d’achat observé)" : ""}</span></span></div>`}
          ${!ppm && x.message ? `<div class="hc-pc-msg">${esc(x.message)}</div>` : ""}
        </div>`;
      }).join("")}</div>`;
  }

  // Une carte par intervention, à venir comme passée (18/11/2026 — « plus beau, avec rapport, sujet, type,
  // technicien, commande, statut, et des liens », puis « à venir doit être mobile friendly »). Les tableaux
  // coupaient le sujet, le rapport et les liens à droite sur le téléphone.
  const TYPES_INT = { "Entretien": "🔧", "Installation": "🛠", "Réparation": "🧰", "Livraison": "📦", "Visite": "👁", "Autre": "📌" };
  const STATUTS_CMD = { "Draft": "Brouillon", "On Hold": "En attente", "To Deliver and Bill": "À livrer et facturer",
                        "To Bill": "À facturer", "To Deliver": "À livrer", "Completed": "Terminée", "Cancelled": "Annulée",
                        "Closed": "Clôturée" };
  const montant = (v) => Number(v).toLocaleString("fr-FR", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
  const monnaie = (v, devise) => `${Number(v || 0).toLocaleString("fr-FR", { minimumFractionDigits: devise && devise !== "TND" ? 2 : 3,
    maximumFractionDigits: devise && devise !== "TND" ? 2 : 3 })} ${devise || "TND"}`;

  function carte_intervention(t, pastille, passee) {
    const commande = () => {
      if (!t.commande) return "";
      const st = t.commande_statut;
      const cls = st === "Completed" ? "hc-ok" : st === "Cancelled" || st === "Closed" ? "hc-a" : "hc-b";
      return `<span class="hc-int-l">🧾 ${lien("Sales Order", t.commande)}
        ${st ? `<span class="hc-pill ${cls}">${esc(STATUTS_CMD[st] || st)}</span>` : ""}
        ${t.commande_total ? `<span class="m">${montant(t.commande_total)} DT</span>` : ""}</span>`;
    };
    const bloc = (titre, texte, cls) => texte
      ? `<div class="hc-int-b ${cls || ""}"><span class="k">${titre}</span><span class="v">${esc(texte)}</span></div>` : "";
    return `<div class="hc-int">
        <div class="hc-int-t">
          <b class="nw">${jour(t.date)}${heure(t.date)}</b>
          <span class="hc-int-type">${TYPES_INT[t.type] || "📌"} ${esc(t.type || "—")}</span>
          ${pastille}
          <span class="hc-int-ref">${lien("Tache de travail", t.name)}</span>
        </div>
        <div class="hc-int-m">
          ${t.employe ? `<span class="hc-int-l">👤 ${esc(t.employe)}</span>` : ""}
          ${commande()}
        </div>
        ${bloc("Sujet", t.sujet)}
        ${bloc("Rapport", t.rapport)}
        ${bloc("Raison de l’annulation", t.raison_annulation, "hc-int-r")}
        ${!passee ? liens_dossiers(t.atelier_dossiers) : ""}
        ${passee && !t.rapport && !t.raison_annulation && t.status === "Completed" ? `<div class="hc-int-b"><span class="k">Rapport</span><span class="v m">aucun rapport saisi</span></div>` : ""}
      </div>`;
  }

  function a_venir(h) {
    const l = h.a_venir || [];
    if (!l.length) return `<h5>Interventions à venir</h5><div class="hc-vide">Aucune intervention planifiée.</div>`;
    const pastille = `<span class="hc-pill hc-b">Planifiée</span>`;
    return `<h5>Interventions à venir <span class="m">— ${l.length}</span></h5>
      <div class="hc-ints hc-avenir">${l.map((t) => carte_intervention(t, pastille, false)).join("")}</div>`;
  }

  function echeancier(h) {
    const e = h.echeancier || {};
    const ms = e.echeanciers || [];
    if (!ms.length) return `<h5>🗓 Échéancier d’entretien</h5><div class="hc-vide">Aucun échéancier.</div>`;
    const sms = (d, s) => d ? `${jour(d)} <span class="hc-pill ${s === "Success" ? "hc-ok" : s === "Refus SMS" ? "hc-a" : "hc-r"}">${
      s === "Success" ? "✓" : s === "Refus SMS" ? "refus" : "✗"}</span>` : "";
    const etat = (v) => `<span class="hc-pill ${v.etat === "réalisée" ? "hc-ok" : v.etat === "à venir" ? "hc-a" : "hc-r"}">${esc(v.etat)}</span>`;
    const blocs = ms.map((m) => {
      const machines = (m.machines || []).map((x) => `${esc(x.item_code)} <span class="m">(${jour(x.depuis)})</span>`).join(", ");
      const vis = m.visites || [];
      const recentes = vis.slice(-6);
      const lignes = (arr) => arr.map((v) => `<tr><td class="nw">${jour(v.prevue)}</td><td class="nw">${esc(v.item_code)}</td>
        <td>${etat(v)}</td><td class="nw">${sms(v.sms1, v.sms1_statut)}</td><td class="nw">${sms(v.sms2, v.sms2_statut)}</td>
        <td class="nw">${jour(v.premier_appel)}</td><td class="nw">${jour(v.appele)}</td>
        <td class="nw">${v.faite_le ? jour(v.faite_le) + " " : ""}${lien("Sales Order", v.commande)}</td></tr>`).join("");
      const tete_t = `<thead><tr><th>Prévue</th><th>Machine</th><th>État</th><th>SMS 1</th><th>SMS 2</th><th>1er appel</th>
        <th>Appelé</th><th>Réalisée</th></tr></thead>`;
      const plus = vis.length > recentes.length
        ? `<details><summary>${vis.length - recentes.length} visite(s) plus ancienne(s)</summary><div class="hc-x"><table>${tete_t}<tbody>${
            lignes(vis.slice(0, vis.length - recentes.length))}</tbody></table></div></details>` : "";
      const corps = `${plus}<div class="hc-x"><table>${tete_t}<tbody>${lignes(recentes)}</tbody></table></div>`;
      // Échéancier ANNULÉ (26/11/2026 : plus supprimé) : replié, avec la raison de l'annulation.
      if (m.annule) {
        return `<details style="margin:6px 0 10px"><summary>${lien("Maintenance Schedule", m.name)}
          <span class="hc-pill hc-r">annulé</span> <span class="m">· ${machines}</span></summary>
          ${m.raison ? `<div class="m" style="margin:4px 0">${esc(m.raison)}</div>` : ""}${corps}</details>`;
      }
      return `<div style="margin:6px 0 10px"><div>${lien("Maintenance Schedule", m.name)} <span class="m">· ${machines}</span></div>
        ${corps}</div>`;
    }).join("");
    const journal = (e.journal || []).length
      ? `<details><summary>Journal de l’échéancier (${e.journal.length})</summary><table><tbody>${e.journal.map((j) =>
          `<tr><td class="nw">${jour(j.date)}</td><td>${esc(j.texte)}</td></tr>`).join("")}</tbody></table></details>` : "";
    return `<h5>🗓 Échéancier d’entretien</h5>${blocs}${journal}`;
  }

  function liens_retour(r) {
    return [lien("Delivery Note", r.name, `BL de retour ${r.name}`),
      ...r.commandes.map((nom) => lien("Sales Order", nom, `Commande ${nom}`))].join(" · ");
  }

  // Même section dans le tableau de bord Client et dans l’onglet des commandes.
  window.historique_retours_html = function (retours, total, pagination) {
    if (!retours || !retours.length) return "";
    const page = pagination && pagination.sources && pagination.sources.retours;
    const nombre = page ? page.total : retours.length;
    const ligne = (r) => `<div style="padding:8px 0;border-top:1px solid var(--border-color)">
      <div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:4px 12px">
        <span>${esc(jour(r.date))}</span><b>${esc(monnaie(r.rendu))}</b>
      </div>
      <div>${esc(r.articles)}</div>
      <div style="font-weight:600">${esc(r.verdict)}</div>
      <div style="font-size:12px">${liens_retour(r)}</div>
    </div>`;
    const suite = retours.length - 5;
    return `<section aria-label="Retours accordés" style="margin-bottom:12px;font-size:13px;line-height:1.5;white-space:normal;overflow-wrap:anywhere">
      <div style="display:flex;flex-wrap:wrap;justify-content:space-between;gap:4px 12px;margin:0 20px 6px 0">
        <b>Retours accordés (${esc(nombre)})</b><b>Total · ${esc(monnaie(total))}</b>
      </div>
      ${retours.slice(0, 5).map(ligne).join("")}
      ${suite > 0 ? `<details><summary style="cursor:pointer">Voir ${suite === 1 ? "le retour précédent" : `les ${suite} retours précédents`}</summary>
        ${retours.slice(5).map(ligne).join("")}</details>` : ""}
      ${page && page.has_more ? `<div>${retours.length} sur ${nombre} retours chargés</div>
        ${pagination.limite < pagination.maximum ? '<button type="button" class="btn btn-sm btn-default" data-hc-plus>Charger les retours plus anciens</button>' : ""}` : ""}
    </section>`;
  };

  function achats(h) {
    const l = h.achats || [];
    if (!l.length) return `<h5>Commandes</h5><div class="hc-vide">Aucune commande validée.</div>`;
    const p = ((h.pagination || {}).sources || {}).achats;
    return `<div class="hc-section-titre"><h4>Commandes</h4><span class="m">${l.length}${p ? " / " + p.total : ""} commande(s)</span></div>
      <div class="hc-commandes">${l.map((c) => carte_commande(c, h)).join("")}</div>${p && p.has_more ? `${h.pagination.limite < h.pagination.maximum ? '<div class="hc-plus"><button type="button" class="btn btn-sm btn-default" data-hc-plus>Charger les commandes plus anciennes</button></div>' : ""}${limites(h)}` : ""}`;
  }

  function carte_commande(c, h) {
    return `<article class="hc-commande"><div class="hc-commande-tete"><b>${lien("Sales Order", c.name)}</b>
      <span class="hc-pill ${c.status === "Completed" ? "hc-ok" : "hc-a"}">${esc(STATUTS_CMD[c.status] || c.status || "Validée")}</span></div>
      <div class="hc-commande-dates"><span>Commandée le : ${esc(jour(c.date_commande || c.date)) || "—"}</span><span>Livraison prévue le : ${esc(jour(c.livraison_prevue)) || "Non renseignée"}</span></div>
      <div>${(c.articles || []).map((a) => {
        const article = article_reference(h, a.code, a.nom);
        return `<div class="hc-article-ligne">${photo_article(article)}<div class="hc-article-libelle">${lien("Item", a.code, article.nom)}
          <span>${esc(a.qte)} unité(s)</span>${article.nom !== a.code ? ` <span class="m">· ${esc(a.code)}</span>` : ""}</div></div>`;
      }).join("")}</div>
      <div><b>${esc(monnaie(c.total, c.devise))} TTC</b></div></article>`;
  }

  // 🎁 Bons de réduction (04/12/2026) : celui en cours d'abord visible, les utilisés / expirés restent dans l'historique.
  function bons(h) {
    const l = h.bons || [];
    if (!l.length) return "";
    const n3 = (v) => Number(v || 0).toFixed(3).replace(".", ",");
    const etat = (b) => b.statut === "Émis"
      ? `<span class="hc-pill hc-ok">en cours</span> jusqu’au ${jour(b.jusquau)}`
      : b.statut === "Utilisé"
        ? `<span class="hc-pill hc-a">utilisé</span> le ${jour(b.utilise_le)}${b.commande ? " · " + lien("Sales Order", b.commande) : ""} · − ${n3(b.retire)} DT`
        : `<span class="hc-pill hc-r">${esc((b.statut || "").toLowerCase())}</span>${b.statut === "Expiré" ? " le " + jour(b.jusquau) : ""}`;
    return `<h5>Bons de réduction <span class="m">— ${l.length}</span></h5>${l.map((b) => `<article class="hc-bon">
      <div class="hc-commande-tete"><b>${lien("Bon de reduction", b.code)}</b><b>${esc(b.reduction)}</b></div>
      <div class="m">Offert le ${esc(jour(b.offert_le))} · ${esc(b.offert_par)}</div><p>${esc(b.motif)}${b.note ? " · " + esc(b.note) : ""}</p>
      <div>${etat(b)}</div></article>`).join("")}`;
  }

  // ⭐ Avis après entretien (06/12/2026) : la réponse du client, son mot, et la suite donnée à un « Pas content ».
  function avis(h) {
    const l = h.avis || [];
    if (!l.length) return "";
    const etat = (a) => a.reponse === "Content"
      ? `<span class="hc-pill hc-ok">😊 content</span> le ${jour(a.repondu_le)}${a.google ? " · a ouvert la fiche Google" : ""}`
      : a.reponse === "Pas content"
        ? `<span class="hc-pill hc-r">😟 pas content</span> le ${jour(a.repondu_le)}`
        : `<span class="hc-pill hc-a">sans réponse</span>`;
    const suite = (a) => a.reponse !== "Pas content" ? ""
      : a.traite ? `<div>✅ Traité le ${jour(a.traite_le)}${a.traite_par ? " par " + esc(a.traite_par) : ""} : ${esc(a.suite)}</div>`
        : `<div><span class="hc-pill hc-b">à rappeler</span></div>`;
    return `<h5>Avis après entretien <span class="m">— ${l.length}</span></h5>${l.map((a) => `<article class="hc-bon">
      <div class="hc-commande-tete"><b>Entretien du ${esc(jour(a.entretien_le))}</b><span>${esc(a.technicien)}</span></div>
      <div class="m">SMS d’avis envoyé le ${esc(jour(a.envoye_le))}${a.bl ? " · " + lien("Delivery Note", a.bl) : ""}</div>
      <div>${etat(a)}</div>${a.commentaire ? `<p>« ${esc(a.commentaire)} »</p>` : ""}${suite(a)}</article>`).join("")}`;
  }
})();
