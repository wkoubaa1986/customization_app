/** Caisse de la session, indépendante du filtre des commandes et du planning consulté. */
(() => {
    const format = new Intl.NumberFormat("fr-FR", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
    const montant = (n) => format.format(n) + " DT";
    const esc = (v) => frappe.utils.escape_html(String(v || ""));
    const date = (iso) => iso.slice(0, 10).split("-").reverse().join("/");
    const papiers = [["cheques", "Chèques"], ["traites", "Traites"]];
    let enCours;

    function style() {
        if (document.getElementById("aw-mc-style")) return;
        const css = document.createElement("style");
        css.id = "aw-mc-style";
        css.textContent = `
          .aw-mc-btn, .aw-mc-modes {font-size:13px; line-height:1.65; font-variant-numeric:tabular-nums}
          .aw-mc-btn {display:block; background:var(--control-bg); color:var(--text-color); border:1px solid var(--border-color);
              padding:7px 12px; margin:0 0 9px; border-radius:12px; max-width:100%; text-align:left; white-space:normal}
          .aw-mc-btn:hover, .aw-mc-btn:focus-visible {border-color:var(--primary)}
          .aw-mc-btn > b, .aw-mc-modes span {display:inline-block; white-space:nowrap; margin-right:12px}
          .aw-mc-modes span:last-child {margin-right:0}
          .aw-mc-modes b {font-weight:650}
          .aw-mc-card {border:1px solid var(--border-color); border-radius:12px; margin:0 0 8px; overflow-wrap:anywhere}
          .aw-mc-card summary {cursor:pointer; padding:11px 14px; font-size:14px}
          .aw-mc-card summary .aw-mc-modes {display:block; margin-top:5px}
          .aw-mc-card[open] summary {border-bottom:1px solid var(--border-color)}
          .aw-mc-detail {padding:14px}
          .aw-mc-detail small {display:block; font-size:13px; color:var(--text-muted)}
          .aw-mc-detail h5 {font-size:15px; margin:0 0 4px}
          .aw-mc-montant {display:table; width:100%; margin:13px 0 3px; font-size:14px}
          .aw-mc-montant b {display:table-cell; padding-left:6px; text-align:right;
              white-space:nowrap; font-variant-numeric:tabular-nums}
          .aw-mc-detail .btn {margin-top:15px}
          .aw-mc-alerte {padding:10px 12px; margin:9px 0; background:var(--alert-bg-warning, #fff4d6);
              color:var(--alert-text-warning, #794509); font-size:13px; border-radius:9px; overflow-wrap:anywhere}
          @media (max-width:767px) {
            .aw-mc-btn, .aw-mc-detail .btn {width:100%; min-height:44px}
          }`;
        document.head.appendChild(css);
    }

    function modes(caisses) {
        const lignes = [];
        const somme = (valeur) => caisses.reduce((s, c) => s + valeur(c), 0);
        const especes = Math.round(somme(c => c.especes) * 1000) / 1000;
        if (caisses.some(c => c.especes)) lignes.push(`Espèces <b>${montant(especes)}</b>`);
        for (const [cle, libelle] of papiers) {
            const nb = somme(c => c[cle].nb);
            if (nb) lignes.push(`${libelle} ${nb} = <b>${montant(somme(c => c[cle].total))}</b>`);
        }
        if (!lignes.length) return '<span class="aw-mc-modes text-muted">rien en main</span>';
        return `<span class="aw-mc-modes">${lignes.map(l => `<span>${l}</span>`).join(" ")}</span>`;
    }

    function detail(c, i, seule) {
        const ligne = (texte, valeur) =>
            `<div class="aw-mc-montant"><span>${texte}</span><b>${montant(valeur)}</b></div>`;
        const depuis = c.collecte_le
            ? `Depuis la remise du ${date(c.collecte_le)} à ${esc(c.collecte_le.slice(11))}${c.collecteur ? " à " + esc(c.collecteur) : ""}`
            : `Depuis le ${date(c.du)} · Aucune remise enregistrée`;
        const mouvements = [`Reçu ${montant(c.recu)}`, `dépenses ${montant(c.depenses)}`];
        if (c.apports) mouvements.push(`apports ${montant(c.apports)}`);
        if (!c.tiroir) mouvements.push(`fond gardé ${montant(c.fond)}`);
        if (c.attente) mouvements.push(`remise antérieure en attente ${montant(c.attente)}`);
        const contenu = `<div class="aw-mc-detail">
            ${seule ? `<h5>${esc(c.caisse)}</h5>` : ""}
            <small>${depuis}</small>
            ${ligne(c.tiroir ? "Espèces du tiroir principal" : "Espèces en main", c.especes)}
            ${c.tiroir ? "<small>Solde du tiroir après collectes et versements. Activité propre de la caisse depuis la remise</small>" : ""}
            <small>${mouvements.join(" · ")}</small>
            ${!c.tiroir && c.ecarts ? '<div class="aw-mc-alerte">Un comptage diffère du solde théorique. Vérifiez la caisse journalière.</div>' : ""}
            ${papiers.map(([cle, libelle]) => c[cle].nb ? ligne(`${libelle} en main (${c[cle].nb})`, c[cle].total) : "").join("")}
            <a class="btn btn-primary" href="/app/caisse-journaliere" data-ouvrir-mc="${i}">${seule ? "Ouvrir ma caisse" : "Ouvrir cette caisse"}</a>
        </div>`;
        return seule ? contenu : `<details class="aw-mc-card">
            <summary><b>${esc(c.caisse)}</b>${c.tiroir ? " · Tiroir principal" : ""}${modes([c])}</summary>${contenu}</details>`;
    }

    function ouvrir(data, journee) {
        const d = new frappe.ui.Dialog({
            title: data.restreint ? "Ma caisse" : "Toutes les caisses",
            fields: [{ fieldtype: "HTML", fieldname: "contenu" }],
        });
        const alertes = data.a_verifier.map(p =>
            `<div>${esc(p.name)} · ${esc(p.mode)} · <b>${montant(p.amount)}</b> · ${esc(p.motif)}</div>`).join("");
        d.fields_dict.contenu.$wrapper.html(`
            <p class="text-muted">Solde théorique en main · ${date(data.caisses[0].au)}</p>
            ${alertes ? `<div class="aw-mc-alerte"><b>À vérifier · hors des caisses</b>${alertes}</div>` : ""}
            ${data.caisses.map((c, i) => detail(c, i, data.restreint)).join("")}
        `).on("click", "[data-ouvrir-mc]", (e) => {
            e.preventDefault();
            const c = data.caisses[e.currentTarget.getAttribute("data-ouvrir-mc")];
            d.hide();
            journee?.hide();
            frappe.route_options = { voir_caisse: c.caisse, du: c.du, au: c.au };
            const page = frappe.pages["caisse-journaliere"];
            if (frappe.get_route()[0] === "caisse-journaliere" && page?.rcj) page.rcj._depuis_rappel();
            else frappe.set_route("caisse-journaliere");
        });
        d.show();
    }

    async function afficher($zone, journee) {
        const user = frappe.session.user;
        try {
            // Le serveur garde le résultat 60 s. Partager aussi une requête déjà en vol.
            if (enCours?.user !== user) {
                const appel = frappe.call({ method: "customization_app.ma_caisse.resume", silent: true });
                enCours = { user, appel };
            }
            const { appel } = enCours;
            let reponse;
            try {
                reponse = await appel;
            } finally {
                if (enCours?.appel === appel) enCours = null;
            }
            const data = reponse?.message;
            if (frappe.session.user !== user || !$zone[0]?.isConnected) return;
            $zone.empty();
            if (!data?.caisses?.length) return;
            style();
            const titre = data.restreint ? "Ma caisse" : `${data.caisses.length} caisses`;
            const alerte = data.a_verifier.length ? ` <span>⚠ ${data.a_verifier.length} à vérifier</span>` : "";
            const $bouton = $('<button type="button" class="aw-mc-btn" aria-haspopup="dialog">')
                .html(`<b>💰 ${titre}</b> ${modes(data.caisses)}${alerte}`)
                .on("click", () => { if (frappe.session.user === user) ouvrir(data, journee); })
                .appendTo($zone);
            if ($bouton.find(".aw-mc-modes.text-muted").length) $bouton.addClass("text-muted");
        } catch {
            // Le serveur journalise l'erreur. Aucune interruption de la liste ou de la tournée.
            $zone.empty();
        }
    }

    window.aw_ma_caisse = { journee: afficher };
    // Le script WooCommerce remplace listview_settings. La barre inner_toolbar
    // est masquée sur téléphone, d'où cette ligne dans le même en-tête.
    const liste = frappe.views.ListView.prototype;
    const precedent = liste.after_render;
    liste.after_render = function () {
        const resultat = precedent.apply(this, arguments);
        if (this.doctype === "Sales Order" && this.page?.inner_toolbar) {
            const $barre = this.page.inner_toolbar.closest(".page-head-content");
            let $zone = $barre.siblings(".aw-mc-liste");
            if (!$zone.length) $zone = $('<div class="aw-mc-liste">').insertAfter($barre);
            if ($zone.length) afficher($zone);
        }
        return resultat;
    };
})();
