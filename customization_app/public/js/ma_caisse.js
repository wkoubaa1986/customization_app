/** Caisse de la session, indépendante du filtre des commandes et du planning consulté. */
(() => {
    const format = new Intl.NumberFormat("fr-FR", { minimumFractionDigits: 3, maximumFractionDigits: 3 });
    const montant = (n) => format.format(n) + " DT";
    const esc = (v) => frappe.utils.escape_html(String(v || ""));
    const date = (iso) => iso.slice(0, 10).split("-").reverse().join("/");
    const papiers = [["cheques", "Chèques"], ["traites", "Traites"]];
    let cache;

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
          .aw-mc-active #navbar-breadcrumbs {flex:1 1 160px; width:0; min-width:0; overflow:hidden; flex-wrap:nowrap; white-space:nowrap}
          .aw-mc-active #navbar-breadcrumbs li {overflow:hidden; text-overflow:ellipsis}
          .aw-mc-active .navbar-collapse {flex:1 0 auto; min-width:0; max-width:calc(100% - 48px)}
          .aw-mc-active .nav-link {white-space:nowrap}
          .aw-mc-active form[role=search] {flex:1 1 180px; width:180px; min-width:135px; flex-wrap:nowrap}
          .aw-mc-active .search-bar, .aw-mc-active .awesomplete {min-width:0}
          .aw-mc-entete {align-self:center; flex:none}
          .aw-mc-entete button {position:relative; border:1px solid var(--border-color); border-radius:16px;
              background:var(--control-bg); color:var(--text-color); padding:4px 10px; white-space:nowrap;
              font-size:12px; line-height:20px; letter-spacing:normal; max-width:min(55vw, 780px);
              overflow:hidden; text-overflow:ellipsis; vertical-align:middle}
          .aw-mc-entete button:hover, .aw-mc-entete button:focus-visible {border-color:var(--primary)}
          .aw-mc-entete .aw-mc-modes {font-size:inherit; margin-left:8px}
          .aw-mc-entete .aw-mc-modes span:not(:last-child) {margin-right:8px}
          @media (min-width:992px) and (max-width:1199px) {
            .aw-mc-entete button {font-size:11px; padding:4px 6px}
            .aw-mc-active .nav-item, .aw-mc-active .vertical-bar {margin-left:9px}
            .aw-mc-active .search-bar {margin:0 10px}
          }
          @media (max-width:575px) {
            .aw-mc-active .navbar-collapse {max-width:none}
            .aw-mc-active form[role=search] {width:0; flex-basis:0; min-width:0}
          }
          @media (max-width:991px) {
            .aw-mc-entete button {width:44px; height:44px; padding:0; border-radius:50%; font-size:18px;
                background:transparent; border-color:transparent}
            .aw-mc-entete .aw-mc-libelle {display:none}
            .aw-mc-entete button::after {content:""; position:absolute; top:6px; right:5px; width:8px; height:8px;
                background:var(--green-500, #168652); border:1px solid var(--navbar-bg); border-radius:50%}
            .aw-mc-entete button.text-muted::after {background:var(--text-muted)}
            .aw-mc-entete button.aw-mc-verifier::after {background:var(--orange-500, #d97706)}
          }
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
        const depuis = c.comptage ? `Dernier comptage du ${date(c.comptage)}` : `Depuis le ${date(c.du)} · Aucun comptage`;
        const remise = c.collecte_le
            ? `Dernière remise le ${date(c.collecte_le)} à ${esc(c.collecte_le.slice(11))}${c.collecteur ? " à " + esc(c.collecteur) : ""}`
            : "Aucune remise enregistrée";
        const mouvements = [];
        if (!c.tiroir && c.comptage) {
            mouvements.push(c.compte == null ? `Fond gardé ${montant(c.fond)}` : `Compté ${montant(c.compte)}`);
        }
        if (c.attente) mouvements.push(`remises antérieures en attente ${montant(c.attente)}`);
        if (c.comptage !== c.au) {
            mouvements.push(`Reçu ${montant(c.recu)}`, `dépenses ${montant(c.depenses)}`);
            if (c.apports) mouvements.push(`apports ${montant(c.apports)}`);
        }
        const ecarts = !c.tiroir && Array.isArray(c.ecarts) ? c.ecarts.map(e =>
            `<div>Écart ${e.montant < 0 ? "−" : "+"}${montant(Math.abs(e.montant))} au comptage du ${date(e.date)}</div>`
        ).join("") : "";
        const contenu = `<div class="aw-mc-detail">
            ${seule ? `<h5>${esc(c.caisse)}</h5>` : ""}
            <small>${depuis}</small>
            <small>${remise}</small>
            ${ligne(c.tiroir ? "Espèces du tiroir principal" : "Espèces en main", c.especes)}
            ${c.tiroir ? "<small>Solde du tiroir après collectes et versements.</small>" : ""}
            ${mouvements.length ? `<small>${c.tiroir ? "Activité propre de la caisse · " : ""}${mouvements.join(" · ")}</small>` : ""}
            ${ecarts ? `<div class="aw-mc-alerte">${ecarts}</div>` : ""}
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
            <p class="text-muted">En main au ${date(data.caisses[0].au)}</p>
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

    function autorise(user) {
        return user && user !== "Guest" && user === frappe.session.user
            && user === frappe.boot?.user?.name && frappe.boot.ma_caisse_visible;
    }

    async function lire() {
        // Hors du compteur global de Frappe : même frappe.after_ajax n’attend pas le solde.
        const reponse = await $.ajax({
            url: "/api/method/customization_app.ma_caisse.resume",
            type: "POST", dataType: "json", global: false, timeout: 30000,
            headers: { "X-Frappe-CSRF-Token": frappe.csrf_token },
        });
        return reponse.message?.caisses?.length ? reponse.message : null;
    }

    function bouton(data, user, journee) {
        const titre = data.restreint ? "Ma caisse" : `${data.caisses.length} caisses`;
        const nb = data.a_verifier.length;
        const resume = modes(data.caisses) + (nb ? ` <span>⚠ ${nb} à vérifier</span>` : "");
        const $bouton = $('<button type="button" aria-haspopup="dialog">')
            .on("click", () => { if (autorise(user)) ouvrir(data, journee); });
        if (journee) {
            $bouton.addClass("aw-mc-btn").html(`<b>💰 ${titre}</b> ${resume}`);
        } else {
            const $libelle = $('<span class="aw-mc-libelle">').html(`<b>${titre}</b> ${resume}`);
            $bouton.append("💰 ", $libelle).attr({ "aria-label": $libelle.text(), title: $libelle.text() })
                .toggleClass("aw-mc-verifier", !!nb);
        }
        if ($bouton.find(".aw-mc-modes.text-muted").length) $bouton.addClass("text-muted");
        return $bouton;
    }

    function entete(data, user) {
        const $cloche = $("header.navbar .navbar-nav > .dropdown-notifications").first();
        const $barre = $cloche.closest("header.navbar");
        $barre.find(".aw-mc-entete").remove();
        $barre.toggleClass("aw-mc-active", !!data);
        if (!data || !$cloche.length) return;
        return $('<li class="aw-mc-entete">').append(bouton(data, user)).insertBefore($cloche)[0];
    }

    async function afficher($zone, journee) {
        const user = frappe.session.user;
        if (!autorise(user)) {
            cache = null;
            entete(null);
            $zone?.empty();
            return;
        }
        if (cache && cache.user !== user) entete(null);
        // Une seule promesse pour la barre et Ma journée, y compris pendant le chargement.
        if (cache?.user !== user || Date.now() >= cache.expire) {
            const entree = { user, expire: Infinity };
            entree.appel = lire().catch(() => null).finally(() => { entree.expire = Date.now() + 60000; });
            cache = entree;
        }
        const courant = cache;
        const data = await courant.appel;
        if (cache !== courant || !autorise(user)) return;
        try {
            if (data) style();
            if (!courant.element?.isConnected) courant.element = entete(data, user);
            const zone = $zone?.[0];
            if (data && zone && !zone.isConnected) {
                // Le cache peut répondre avant que Bootstrap rattache Ma journée au document.
                await new Promise(requestAnimationFrame);
                // Si la transition dure encore, attendre l’ouverture uniquement pour la zone en cours.
                if (!zone.isConnected && journee?.$wrapper?.[0]?.contains(zone)) {
                    await new Promise(resolve => journee.$wrapper.one("shown.bs.modal", resolve));
                }
                if (cache !== courant || !autorise(user)) return;
            }
            if (zone?.isConnected) {
                $zone.empty();
                if (data) $zone.append(bouton(data, user, journee));
            }
        } catch {
            // Le serveur journalise les erreurs de calcul. Le bureau reste utilisable.
            entete(null);
            $zone?.empty();
        }
    }

    window.aw_ma_caisse = { journee: afficher };
    $(document).one("app_ready", () => {
        if (window.frameElement) return;
        const actualiser = () => afficher();
        requestAnimationFrame(() => {
            setTimeout(actualiser, 0);
            frappe.router.on("change", actualiser);
            $(document).on("toolbar_setup", actualiser);
        });
    });
})();
